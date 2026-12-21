#!/usr/bin/env python3
"""Refresh V70.3 official evidence before deployment; preserve stale rows' real dates."""
import datetime as dt
import argparse
import base64
import copy
import csv
import gzip
import hashlib
import html
import json
import re
import sys
import time
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
TPE = dt.timezone(dt.timedelta(hours=8))
P8 = ROOT/'data/8_macro_supplement_verified.json'
P18 = ROOT/'data/18_macro_verification.json'
PCAL = ROOT/'data/v703_official_monthly_release_calendar.json'
FED = 'https://www.federalreserve.gov/monetarypolicy/openmarket.htm'
ISM = 'https://www.ismworld.org/supply-management-news-and-reports/reports/ism-pmi-reports/pmi/october/'
ISM_CAL = 'https://www.ismworld.org/supply-management-news-and-reports/reports/rob-report-calendar/'
ISM_MANUFACTURING_PDF = 'https://www.ismworld.org/globalassets/pub/research-and-surveys/rob/pmi/r4in202610pmi.pdf'
BLS_EMP_CAL = 'https://www.bls.gov/schedule/news_release/empsit.htm'
CALENDAR_TARGETS = ('m15', 'm18', 'm19', 'm20')
# ISM's own named release on its existing public distribution channel. The
# canonical ISM calendar remains the schedule reference; the evidence records
# the actual delivery URL, without representing it as an ISM HTTP response.
ISM_SERVICES_RELEASES = {
    '2026-11': 'https://www.prnewswire.com/news-releases/services-pmi-at-55-8-november-2026-ism-services-pmi-report-302955892.html',
    '2026-10': 'https://www.prnewswire.com/news-releases/services-pmi-at-54-5-october-2026-ism-services-pmi-report-302928112.html',
}


def _next_month(month):
    day = dt.date.fromisoformat(month + '-01')
    return (day.replace(day=28) + dt.timedelta(days=4)).strftime('%Y-%m')


def _utc_time(value):
    stamp = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('calendar verification time requires a timezone')
    return stamp.astimezone(dt.timezone.utc)


def _eastern_time(value):
    return value.replace(tzinfo=ZoneInfo('America/New_York')).astimezone(dt.timezone.utc)


def parse_employment_schedule(raw):
    """Bind each reference month to its BLS release date and local clock."""
    text = clean(raw)
    if 'Schedule of Releases for the Employment Situation' not in text:
        raise ValueError('BLS Employment Situation calendar identity missing')
    rows = {}
    for row in re.findall(rb'<tr\b[^>]*>(.*?)</tr>', raw, re.S | re.I):
        cells = [clean(cell) for cell in re.findall(rb'<td\b[^>]*>(.*?)</td>', row, re.S | re.I)]
        if len(cells) != 3:
            continue
        try:
            period = dt.datetime.strptime(cells[0], '%B %Y').strftime('%Y-%m')
            release = dt.datetime.strptime(cells[1].replace('.', '') + ' ' + cells[2], '%b %d, %Y %I:%M %p')
        except ValueError:
            continue
        if period in rows:
            raise ValueError('duplicate BLS reference month')
        rows[period] = _eastern_time(release)
    if not rows:
        raise ValueError('BLS reference month/date/time rows missing')
    return rows


def _bls_month_url(month):
    year, number = month.split('-')
    return f'https://www.bls.gov/schedule/{year}/{number}_sched.htm'


def parse_bls_month_employment(raw, month):
    # The monthly grid names the reference period separately from the date.
    year, number = map(int, month.split('-'))
    title = dt.date(year, number, 1).strftime('%B %Y')
    body = clean(raw)
    if (f'Schedule of Selected Releases for {title}' not in body
            or 'All times on calendar are Eastern Time' not in body):
        raise ValueError('BLS monthly calendar identity/timezone mismatch')
    rows = {}
    for match in re.finditer(rb'<td\b[^>]*\bid="d(\d{2})(\d{2})"[^>]*>(.*?)</td>', raw, re.S | re.I):
        if int(match[1]) != number:
            continue
        for paragraph in re.findall(rb'<p\b[^>]*>(.*?)</p>', match[3], re.S | re.I):
            event = re.fullmatch(r'Employment Situation ([A-Z][a-z]+ 20\d{2}) (\d{1,2}:\d{2} [AP]M)', clean(paragraph).strip())
            if not event:
                continue
            period = dt.datetime.strptime(event[1], '%B %Y').strftime('%Y-%m')
            stamp = dt.datetime.strptime(event[2], '%I:%M %p').replace(year=year, month=number, day=int(match[2]))
            if period in rows:
                raise ValueError('duplicate BLS monthly Employment Situation reference month')
            rows[period] = _eastern_time(stamp)
    if not rows:
        raise ValueError('BLS monthly Employment Situation missing')
    return rows


def employment_calendar_pair(sources, period, now):
    following = _next_month(period)
    try:
        bls = sources['bls']
        evidence = [_calendar_evidence(bls, BLS_EMP_CAL, now)]
        rows = parse_employment_schedule(bls['raw'])
        published, upcoming = rows[period], rows[following]
        zone_url = _bls_month_url(upcoming.astimezone(ZoneInfo('America/New_York')).strftime('%Y-%m'))
        zone = sources.get('bls_timezones', {}).get(zone_url) or sources['bls_timezone']
        evidence.append(_calendar_evidence(zone, zone_url, now))
        if 'All times on calendar are Eastern Time' not in clean(zone['raw']):
            raise ValueError('BLS official timezone evidence missing')
        return published, upcoming, evidence, 'BLS_EMPLOYMENT_SITUATION_EASTERN_TIME'
    except (KeyError, ValueError):
        if not sources.get('bls_months'):
            raise
    release_months = (_next_month(period), _next_month(following))
    rows, evidence = {}, []
    for month in release_months:
        url = _bls_month_url(month)
        page = sources['bls_months'][url]
        evidence.append(_calendar_evidence(page, url, now))
        for ref, when in parse_bls_month_employment(page['raw'], month).items():
            if ref in rows:
                raise ValueError('BLS monthly pages disagree on reference period')
            rows[ref] = when
    return rows[period], rows[following], evidence, 'BLS_OFFICIAL_MONTHLY_PAGES_EASTERN_TIME'


FRED_SAHM_CSV = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=SAHMREALTIME'
SAHM_LIVE_BASIS = 'FRED_LIVE_SAME_OBSERVATION_WITH_UPSTREAM_BLS_CUTOFF'


def verify_fred_sahm_series(source, item, now):
    evidence = _calendar_evidence(source, FRED_SAHM_CSV, now)
    latest = None
    reader = csv.DictReader(StringIO(source['raw'].decode('utf-8-sig')))
    if reader.fieldnames not in (['observation_date', 'SAHMREALTIME'], ['DATE', 'SAHMREALTIME']):
        raise ValueError('FRED SAHMREALTIME CSV identity missing')
    for row in reader:
        stamp = dt.date.fromisoformat(row[reader.fieldnames[0]])
        if latest and stamp <= latest[0]:
            raise ValueError('FRED SAHMREALTIME CSV dates not strictly increasing')
        latest = (stamp, row['SAHMREALTIME'])
    if (latest is None or latest[0].isoformat() != item['observation_date']
            or latest[1] in ('', '.') or item.get('status') != 'OK'
            or Decimal(latest[1]) != Decimal(str(item['value']))):
        raise ValueError('FRED latest Sahm date/value differs from the verified observation')
    return evidence


def parse_ism_services_schedule(raw, period):
    """Read dated ISM release prose, or the actual Services calendar column."""
    text = clean(raw)
    observed = dt.datetime.strptime(period, '%Y-%m')
    following = dt.datetime.strptime(_next_month(period), '%Y-%m')
    if ('News provided by Institute for Supply Management' in text
            and 'SOURCE Institute for Supply Management' in text):
        if not re.search(re.escape(observed.strftime('%B %Y')) + r' ISM\s*®? Services PMI', text):
            raise ValueError('ISM Services reference month/report identity mismatch')
        pub = re.search(r'News provided by Institute for Supply Management\s+([A-Z][a-z]{2} \d{1,2}, \d{4}),\s*(\d{1,2}:\d{2}) ET', text)
        upcoming = re.search(r'The next ISM\s*®? Services PMI\s*®? Report featuring '
            + re.escape(following.strftime('%B %Y'))
            + r' data will be released at (\d{1,2}:\d{2})\s*(a\.m\.|p\.m\.) ET on [A-Z][a-z]+, ([A-Z][a-z]+ \d{1,2}, \d{4})', text)
        if not pub or not upcoming:
            raise ValueError('ISM published release or next-report timestamp missing')
        published = dt.datetime.strptime(pub[1] + ' ' + pub[2], '%b %d, %Y %H:%M')
        next_at = dt.datetime.strptime(upcoming[3] + ' ' + upcoming[1] + ' ' + upcoming[2].replace('.', ''), '%B %d, %Y %I:%M %p')
        return _eastern_time(published), _eastern_time(next_at), 'ISM_PUBLISHER_DISTRIBUTED_RELEASE'
    if 'Release Dates for the ISM Manufacturing and Services' not in text:
        raise ValueError('ISM calendar identity missing or login/challenge response')
    if not re.search(r'Services.*?10:00\s*a\.m\..*?\(EST\)', text):
        raise ValueError('ISM Services official release clock missing')
    schedule = {}
    for row in re.findall(rb'<tr\b[^>]*>(.*?)</tr>', raw, re.S | re.I):
        cells = [clean(c) for c in re.findall(rb'<td\b[^>]*>(.*?)</td>', row, re.S | re.I)]
        if len(cells) == 3 and re.fullmatch(r'[A-Z][a-z]+ 20\d{2}', cells[0]):
            match = re.fullmatch(r'(\d{1,2})(?:\*+)?', cells[2])
            if match:
                month = dt.datetime.strptime(cells[0], '%B %Y')
                schedule[month.strftime('%Y-%m')] = _eastern_time(month.replace(day=int(match[1]), hour=10))
    current_month, next_month = _next_month(period), _next_month(_next_month(period))
    if current_month not in schedule or next_month not in schedule:
        raise ValueError('ISM Services current/next calendar row missing')
    return schedule[current_month], schedule[next_month], 'ISM_OFFICIAL_CALENDAR'


def parse_sahm_release_dates(raw):
    if 'Sahm Rule Recession Indicator' not in clean(raw):
        raise ValueError('FRED Sahm release identity missing')
    dates = set()
    for row in re.finditer(rb'<tr\b[^>]*>\s*<td[^>]*>\s*<span[^>]*>(.*?)</span>.*?</tr>\s*<tr[^>]*>(.*?)</tr>', raw, re.S | re.I):
        if not re.search(rb'href=[\"\']/release\?rid=456[\"\']', row[2]):
            continue
        dates.add(dt.datetime.strptime(clean(row[1]), '%A %B %d, %Y').date())
    if not dates:
        raise ValueError('FRED release 456 dated rows missing')
    return dates


def _calendar_evidence(source, expected_url, now):
    if source['url'] != expected_url or source.get('final_url') != expected_url:
        raise ValueError('calendar evidence URL/redirect mismatch')
    raw = source['raw']
    if (source.get('http_status') != 200 or len(raw) != source['response_bytes']
            or hashlib.sha256(raw).hexdigest() != source['response_sha256']):
        raise ValueError('calendar evidence HTTP/hash/size mismatch')
    if _utc_time(source['fetched_at_utc']) > now:
        raise ValueError('calendar evidence verification time is in the future')
    return {key: value for key, value in source.items() if key != 'raw'}


def refresh_release_windows(session, core, calendar, now):
    """Use published schedules only. Never roll an observation past its successor."""
    import os
    import requests
    schedules = {
        'm04': (ISM_CAL, 10, 0, [1, 5, 1, 1, 1, 3, 1, 1, 2, 1, 1, 1, 1]),
        'm05': ('https://www.bls.gov/schedule/news_release/cpi.htm',
                8, 30, [10, 13, 11, 10, 13, 12, 10, 14, 11, 14, 14, 10, 10]),
    }
    for key, (url, hour, minute, days) in schedules.items():
        item = core['items'][key]
        month = item['observation_date'][:7]
        # December 2026 through December 2027, in US Eastern local time.
        dates = [_eastern_time(dt.datetime(2026 if i == 0 else 2027, i or 12, day, hour, minute))
                 for i, day in enumerate(days)]
        for published, upcoming in zip(dates, dates[1:]):
            period = (published.date().replace(day=1) - dt.timedelta(days=1)).isoformat()[:7]
            if period == month and published <= now < upcoming:
                calendar['items'][key] = dict(observation_month=month,
                    publication_date=published.date().isoformat(),
                    publication_at_utc=published.isoformat().replace('+00:00','Z'),
                    next_release_at_utc=upcoming.isoformat().replace('+00:00','Z'),
                    release_timezone='America/New_York', calendar_source_url=url,
                    release_time_basis='PUBLISHED_SCHEDULE_2026_12_21')
                print('SCHEDULE_MATCH', key, month, upcoming)
                break

    item = core['items']['m18']
    row = calendar['items'].get('m18', {})
    if (row.get('release_time_basis') != SAHM_LIVE_BASIS or item.get('status') != 'OK'
            or row['observation_month'] != item['observation_date'][:7]
            or not _utc_time(row['publication_at_utc']) <= now < _utc_time(row['next_release_at_utc'])):
        return
    url = 'https://api.stlouisfed.org/fred/series/observations'
    key = os.environ.get('FRED_API_KEY')
    proof = None
    if key:
        try:
            response = session.get(url, params=dict(series_id='SAHMREALTIME', api_key=key,
                file_type='json', sort_order='desc', limit=1), timeout=(6,18), allow_redirects=False)
            if response.status_code == 200:
                latest = response.json()['observations'][0]
                if (latest['date'] != item['observation_date']
                        or Decimal(latest['value']) != Decimal(str(item['value']))):
                    raise RuntimeError('Sahm changed: refresh core before publishing')
                proof = dict(url=url, series_id='SAHMREALTIME', http_status=200,
                    fetched_at_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                    response_sha256=hashlib.sha256(response.content).hexdigest())
        except (requests.RequestException, ValueError, TypeError, KeyError, IndexError, InvalidOperation):
            print('SAHM_API_UNAVAILABLE')
    if proof is None and (item.get('cache_used') is False and item.get('attempt_result') == 'SUCCESS'
                          and item.get('source_url') == url):
        for attempt in item.get('source_evidence', {}).get('series', {}).get('SAHMREALTIME', []):
            if (attempt.get('provider') == 'FRED_OFFICIAL_API' and attempt.get('result') == 'OK'
                    and attempt.get('observation_date') == item['observation_date']
                    and attempt.get('verified_at') == item.get('last_verified_at')
                    and dt.timedelta(0) <= now - _utc_time(attempt['verified_at']) < dt.timedelta(hours=26)):
                proof = dict(url=url, series_id='SAHMREALTIME', fetched_at_utc=attempt['verified_at'],
                             source='18_macro_verification.json')
    if proof and _utc_time(proof['fetched_at_utc']) > _utc_time(row['fred_series_verified_at_utc']):
        row.update(fred_series_verified_at_utc=proof['fetched_at_utc'],
                   fred_series_verified_value=str(item['value']), fred_series_evidence=proof)
        print('SAHM_SAME_OBSERVATION_VERIFIED', item['observation_date'], proof['fetched_at_utc'])


def apply_monthly_calendar_updates(calendar, core, sources, now):
    """Update independently evidenced rows; a failed row retains its full state."""
    if not isinstance(now, str) and now.tzinfo is None:
        raise ValueError('calendar verification clock requires a timezone')
    now = _utc_time(now) if isinstance(now, str) else now.astimezone(dt.timezone.utc)
    result = copy.deepcopy(calendar)
    outcomes = {}
    for key in CALENDAR_TARGETS:
        try:
            period = core['items'][key]['observation_date'][:7]
            dt.date.fromisoformat(period + '-01')
            if key == 'm15':
                source = sources['ism']
                expected = ISM_SERVICES_RELEASES.get(period, ISM_CAL)
                evidence = [_calendar_evidence(source, expected, now)]
                published, upcoming, basis = parse_ism_services_schedule(source['raw'], period)
                canonical = ISM_CAL
            else:
                published, upcoming, evidence, basis = employment_calendar_pair(sources, period, now)
                canonical = BLS_EMP_CAL if basis == 'BLS_EMPLOYMENT_SITUATION_EASTERN_TIME' else evidence[0]['url']
                if key == 'm18':
                    canonical = f'https://fred.stlouisfed.org/releases/calendar?rid=456&y={published.year}'
                    fred = sources.get('fred_years', {}).get(published.year) or sources['fred']
                    evidence.append(_calendar_evidence(fred, canonical, now))
                    dates = parse_sahm_release_dates(fred['raw'])
                    if published.date() not in dates:
                        raise ValueError('FRED Sahm current release date not independently confirmed')
                    if upcoming.year != published.year and upcoming.year in sources.get('fred_years', {}):
                        next_fred = sources['fred_years'][upcoming.year]
                        next_url = f'https://fred.stlouisfed.org/releases/calendar?rid=456&y={upcoming.year}'
                        evidence.append(_calendar_evidence(next_fred, next_url, now))
                        try:
                            dates |= parse_sahm_release_dates(next_fred['raw'])
                        except ValueError:
                            pass  # no announcement yet; require verified live series
                    if upcoming.date() in dates:
                        basis = 'FRED_RELEASE_DATE_WITH_CONSERVATIVE_UPSTREAM_BLS_CUTOFF'
                    elif upcoming.year != published.year and 'fred_series' in sources:
                        evidence.append(verify_fred_sahm_series(sources['fred_series'], core['items'][key], now))
                        basis = SAHM_LIVE_BASIS
                    else:
                        raise ValueError('FRED Sahm next release date not independently confirmed')
            if not dt.date.fromisoformat(period + '-01') <= published.date() or not published <= now < upcoming:
                raise ValueError('observation not yet released or next release already reached')
            row = {'observation_month':period, 'publication_date':published.date().isoformat(),
                'publication_at_utc':published.isoformat().replace('+00:00','Z'),
                'next_release_at_utc':upcoming.isoformat().replace('+00:00','Z'),
                'release_timezone':'America/New_York', 'calendar_source_url':canonical,
                'release_time_basis':basis, 'source_evidence':evidence,
                'last_verified_at_utc':max(e['fetched_at_utc'] for e in evidence)}
            if key == 'm18':
                row['fred_posting_time_claimed'] = False
                if basis == SAHM_LIVE_BASIS:
                    row['fred_next_release_confirmed'] = False
                    row['fred_series_verified_at_utc'] = evidence[-1]['fetched_at_utc']
                    row['fred_series_verified_value'] = str(core['items'][key]['value'])
            result['items'][key] = row
            outcomes[key] = {'status':'VERIFIED','observation_month':period,'next_release_at_utc':row['next_release_at_utc']}
        except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
            outcomes[key] = {'status':'RETAINED_UNVERIFIED','error':type(exc).__name__+': '+str(exc)}
    verified = [row['last_verified_at_utc'] for key,row in result['items'].items()
                if key in CALENDAR_TARGETS and outcomes[key]['status']=='VERIFIED']
    if verified:
        result['checked_at_utc'] = max(verified)
    result['target_refresh_results'] = outcomes
    return result, outcomes


def ism_services_headline(raw, period):
    """Cross-check the named publisher release headline against the report body."""
    published, upcoming, basis = parse_ism_services_schedule(raw, period)
    text = clean(raw)
    month = dt.datetime.strptime(period, '%Y-%m').strftime('%B %Y')
    heading = re.search(r'Services PMI\s*®?\s*at\s*(\d{1,3}(?:\.\d+)?)\s*%;\s*'
                        + re.escape(month) + r'\s+ISM\s*®?\s*Services PMI', text, re.I)
    body = set(re.findall(r'The Services PMI\s*®?\s*registered\s+(\d{1,3}(?:\.\d+)?)\s*percent', text, re.I))
    if (basis != 'ISM_PUBLISHER_DISTRIBUTED_RELEASE' or not heading
            or body != {heading[1]} or not 0 <= float(heading[1]) <= 100):
        raise ValueError('ISM Services headline/body mismatch')
    return float(heading[1]), published, upcoming


def refresh_monthly_release_calendars(session, core, calendar, *, advance_services=True):
    """Fetch each source once; archive evidence and continue other targets on failure."""
    sources = {}
    def obtain(name, url):
        try:
            response = session.get(url, timeout=(6,18))
            response.raise_for_status()
            raw = response.content
            if len(raw) < 100:
                raise ValueError('short calendar response')
            digest = hashlib.sha256(raw).hexdigest()
            fetched = dt.datetime.now(dt.timezone.utc).isoformat()
            path = ROOT/'data/audit'/('monthly_calendar_'+digest+'.html.gz')
            path.parent.mkdir(parents=True, exist_ok=True)
            archive_kind = 'ORIGINAL_HTTP_GZIP'
            if name == 'ism':
                # Keep the calendar facts and full-response fingerprint, not a
                # republication of the publisher's entire PMI news report.
                published, upcoming, basis = parse_ism_services_schedule(raw, period)
                facts = {'schema':'V703_ISM_CALENDAR_FACTS_1','url':url,
                    'publisher':'Institute for Supply Management','observation_month':period,
                    'publication_at_utc':published.isoformat().replace('+00:00','Z'),
                    'next_release_at_utc':upcoming.isoformat().replace('+00:00','Z'),
                    'release_time_basis':basis,'fetched_at_utc':fetched,
                    'original_response_sha256':digest,'original_response_bytes':len(raw)}
                fact_bytes = (json.dumps(facts,ensure_ascii=False,indent=2)+'\n').encode('utf8')
                # The acquisition clock changes even when the HTTP body does
                # not. Address these facts by their own bytes so another refresh
                # cannot overwrite the original used by a frozen acceptance test.
                path = path.parent/('monthly_calendar_facts_'+hashlib.sha256(fact_bytes).hexdigest()+'.json')
                path.write_bytes(fact_bytes)
                archive_kind = 'EXTRACTED_CALENDAR_FACTS_JSON'
            else:
                path.write_bytes(gzip.compress(raw, mtime=0))
            sources[name] = {'url':url,'final_url':response.url,'http_status':response.status_code,
                'fetched_at_utc':fetched,
                'response_sha256':digest,'response_bytes':len(raw),
                'archive_path':str(path.relative_to(ROOT)), 'archive_kind':archive_kind,
                'archive_sha256':hashlib.sha256(path.read_bytes()).hexdigest(), 'raw':raw}
        except (OSError, ValueError) as exc:
            print('CALENDAR_SOURCE_UNAVAILABLE', name, url, type(exc).__name__, flush=True)
    prior = core['items']['m15']
    period = prior['observation_date'][:7]
    next_period = _next_month(period)
    candidate = None
    now = dt.datetime.now(dt.timezone.utc)
    old_schedule = calendar.get('items', {}).get('m15', {})
    old_deadline = old_schedule.get('next_release_at_utc')
    if (advance_services and next_period in ISM_SERVICES_RELEASES and old_schedule.get('observation_month') == period
            and old_deadline and now >= _utc_time(old_deadline)):
        candidate_url = ISM_SERVICES_RELEASES[next_period]
        period = next_period
        obtain('ism', candidate_url)
        try:
            item = sources['ism']
            _calendar_evidence(item, candidate_url, now=dt.datetime.now(dt.timezone.utc))
            value, published, upcoming = ism_services_headline(item['raw'], period)
            if not published <= now < upcoming:
                raise ValueError('ISM Services outside the official publication window')
            candidate = dict(prior, value=value, observation_date=period+'-01',
                publication_date=published.date().isoformat(), source_url=candidate_url,
                status='OK', method='ISM issuer-distributed services headline and schedule',
                detail=f'{period} ISM 官方服務業 PMI {value}；標題與內文一致',
                attempted_at=item['fetched_at_utc'], last_verified_at=item['fetched_at_utc'],
                attempt_result='SUCCESS', cache_used=False, error='', retrieval_error='',
                source_attempts={'ISM_m15':[dict(provider='ISM_PUBLISHER_DISTRIBUTED_RELEASE',
                    result='OK', verified_at=item['fetched_at_utc'], observation_date=period+'-01',
                    response_sha256=item['response_sha256'], source_url=candidate_url)]},
                source_evidence={'provider':'ISM_PUBLISHER_DISTRIBUTED_RELEASE',
                    'url':candidate_url, 'response_sha256':item['response_sha256'],
                    'publication_at_utc':published.isoformat()})
        except (KeyError, ValueError) as exc:
            print('ISM_SERVICES_HEADLINE_NOT_UPDATED',str(exc)[:150],flush=True)
            period = prior['observation_date'][:7]
            sources.pop('ism', None)
    if 'ism' not in sources:
        obtain('ism', ISM_SERVICES_RELEASES.get(period, ISM_CAL))
    calendar_core = {**core, 'items':{**core['items'], 'm15':candidate}} if candidate else core
    obtain('bls', BLS_EMP_CAL)
    if 'bls' not in sources:
        obtain('bls', BLS_EMP_CAL)  # one bounded retry; fallback only to another official BLS source
    try:
        rows = parse_employment_schedule(sources['bls']['raw'])
    except (ValueError, KeyError):
        rows = {}
    sources['bls_timezones'] = {}
    for key in ('m18','m19','m20'):
        try:
            upcoming = rows[_next_month(core['items'][key]['observation_date'][:7])]
            url = f'https://www.bls.gov/schedule/{upcoming.year}/{upcoming.month:02d}_sched.htm'
            if url in sources['bls_timezones']:
                continue
            obtain('bls_timezone',url)
            if 'bls_timezone' in sources:
                sources['bls_timezones'][url] = sources.pop('bls_timezone')
        except (ValueError, KeyError):
            continue
    sources['bls_months'] = dict(sources['bls_timezones'])
    attempted_months = set(sources['bls_months'])
    for key in ('m18','m19','m20'):
        try:
            period = core['items'][key]['observation_date'][:7]
            employment_calendar_pair(sources, period, dt.datetime.now(dt.timezone.utc))
            continue
        except (KeyError, ValueError):
            pass
        for month in (_next_month(period), _next_month(_next_month(period))):
            url = _bls_month_url(month)
            if url not in attempted_months:
                attempted_months.add(url)
                obtain('bls_month', url)
                if 'bls_month' in sources:
                    sources['bls_months'][url] = sources.pop('bls_month')
    try:
        period = core['items']['m18']['observation_date'][:7]
        published, upcoming, _, _ = employment_calendar_pair(sources, period, dt.datetime.now(dt.timezone.utc))
        sources['fred_years'] = {}
        for year in sorted({published.year, upcoming.year}):
            url = f'https://fred.stlouisfed.org/releases/calendar?rid=456&y={year}'
            obtain('fred', url)
            if 'fred' not in sources:
                obtain('fred', url)
            if 'fred' in sources:
                sources['fred_years'][year] = sources.pop('fred')
        if upcoming.year != published.year:
            obtain('fred_series', FRED_SAHM_CSV)
            if 'fred_series' not in sources:
                obtain('fred_series', FRED_SAHM_CSV)
    except (ValueError, KeyError):
        pass
    result, outcomes = apply_monthly_calendar_updates(calendar, calendar_core, sources, dt.datetime.now(dt.timezone.utc))
    for key in ('m18', 'm19', 'm20'):
        outcome = outcomes[key]
        saved = result['items'].get(key, {})
        observation = dt.date.fromisoformat(calendar_core['items'][key]['observation_date'])
        cutoff_day = observation + dt.timedelta(days=47)
        today = dt.datetime.now(TPE).date()
        if outcome['status'] != 'VERIFIED' and (cutoff_day - today).days <= 10:
            print(f'::warning title=V70 employment calendar::{key} '
                  f'{observation:%Y-%m} calendar not verified this run; '
                  f'46-day check starts {cutoff_day}. See the V70 employment calendar runbook.', flush=True)
        elif saved.get('release_time_basis') == SAHM_LIVE_BASIS:
            print('V70_SAHM_LIVE_REREAD_OK FRED latest value verified; '
                  'BLS timestamp is a conservative cutoff, not a FRED schedule.', flush=True)
    # The original deployment workflow already commits PCAL. Carry the small
    # referenced archives inside that file too, so a future HTTP-body change
    # cannot leave a committed calendar pointing only at an untracked CI file.
    archives = dict(calendar.get('source_archives', {}))
    for row in result['items'].values():
        for evidence in row.get('source_evidence', []):
            digest = evidence['archive_sha256']
            if digest in archives:
                continue
            raw = (ROOT/evidence['archive_path']).read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError('calendar archive fingerprint mismatch')
            archives[digest] = {'kind':evidence['archive_kind'],'bytes':len(raw),
                'base64':base64.b64encode(raw).decode('ascii')}
    needed = {e['archive_sha256'] for row in result['items'].values() for e in row.get('source_evidence', [])}
    result['source_archives'] = {key:archives[key] for key in sorted(needed)}
    print('MONTHLY_CALENDAR_RESULTS',json.dumps(outcomes,ensure_ascii=False),flush=True)
    if candidate and outcomes['m15']['status'] == 'VERIFIED':
        core['items']['m15'] = candidate
        print('ISM_SERVICES_HEADLINE_PASS', period, candidate['value'], flush=True)
    return result


def clean(b):
    s=b.decode('utf8','replace')
    s=re.sub(r'<(?:script|style)\b[^>]*>.*?</(?:script|style)>',' ',s,flags=re.I|re.S)
    return re.sub(r'\s+',' ',html.unescape(re.sub(r'<[^>]*>',' ',s)))


def fetch(session,url):
    r=session.get(url,timeout=(6,18))
    r.raise_for_status()
    if len(r.content)<100: raise ValueError('short response '+url)
    return r.content


def refresh_bond_yield_evidence(session, curve):
    """Attach the Treasury's same-date nominal legs to a verified m01 spread."""
    import requests

    if curve.get('status') not in ('OK', 'USABLE'):
        return
    observed = dt.date.fromisoformat(curve['observation_date'])
    spread = Decimal(str(curve['value']))
    base = 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
    paths = (
        'current-month/par-yield-curve/csv/current-month.csv',
        f'daily-treasury-rate-archives/par-yield-curve-rates-{observed.year}.csv',
    )
    for path in paths:
        url = base + path
        try:
            raw = fetch(session, url)
            csv_rows = csv.DictReader(StringIO(raw.decode('utf-8-sig')))
            headers = csv_rows.fieldnames or []
            if any(headers.count(name) != 1 for name in ('Date', '10 Yr', '2 Yr')):
                raise ValueError('Treasury CSV does not identify both nominal maturities')
            date_keys = {observed.isoformat(), observed.strftime('%m/%d/%Y')}
            same_date = [entry for entry in csv_rows if (entry.get('Date') or '').strip() in date_keys]
            if len(same_date) != 1:
                raise ValueError('Treasury CSV must contain exactly one matching date')
            y10 = Decimal(same_date[0]['10 Yr'])
            y2 = Decimal(same_date[0]['2 Yr'])
            if not (y10.is_finite() and y2.is_finite() and
                    abs(y10 - y2 - spread) < Decimal('0.000001')):
                raise ValueError('Treasury nominal legs do not reconcile to m01')
        except (requests.RequestException, csv.Error, ValueError, InvalidOperation, TypeError) as exc:
            print('BOND_YIELD_SOURCE_UNAVAILABLE', path, type(exc).__name__, str(exc)[:150], flush=True)
            continue
        evidence = dict(curve.get('source_evidence') or {})
        evidence['nominal_yield'] = {
            'provider': 'US_TREASURY_DIRECT', 'date': observed.isoformat(), 'url': url,
            'nominal_10y': float(y10), 'nominal_2y': float(y2),
            'response_sha256': hashlib.sha256(raw).hexdigest(),
        }
        curve['source_evidence'] = evidence
        print('BOND_YIELD_EVIDENCE_PASS', observed, y10, y2, flush=True)
        return


# Match the existing official macro collector's successful transport settings.
CPI_OFFICIAL_HEADERS = {
    'User-Agent':'LivingWaterAI-MacroCollector/1.3 (+GitHub Actions; official data research)',
    'Accept':'application/json,text/csv,text/plain,*/*',
    'Accept-Language':'zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7',
    'Accept-Encoding':'gzip, deflate',
    'Connection':'keep-alive',
}


def fetch_cpi_official_evidence(session, url):
    """Retry transient official-source failures only; never substitute cached evidence."""
    import requests

    for attempt in range(3):
        try:
            response = session.get(url, timeout=(10, 60), headers=CPI_OFFICIAL_HEADERS)
            response.raise_for_status()
            raw = response.content
            if len(raw) < 100:
                raise ValueError('short response ' + url)
            return raw
        except requests.RequestException as exc:
            status = exc.response.status_code if exc.response is not None else None
            transient = (isinstance(exc, (requests.Timeout, requests.ConnectionError))
                         or status == 429 or (status is not None and 500 <= status <= 599))
            # Certificate/access failures are not transient availability failures.
            if isinstance(exc, requests.exceptions.SSLError) or not transient or attempt == 2:
                raise
            time.sleep(attempt + 1)


CANDIDATE_HOSTS = {
    'newyorkfed.org': 'newyorkfed.org',
    'Federal Reserve': 'federalreserve.gov',
    'Macroaxis': 'macroaxis.com',
    'EODData': 'eoddata.com',
    'StockAnalysis': 'stockanalysis.com',
}


def revise_candidate(row, site, stamp, value, date, note, *, url, row_updates):
    """Validate the provider match before updating its evidence and observation."""
    host = CANDIDATE_HOSTS[site]
    matches = [c for c in row['candidate_checks'] if c['site'] in (site, host)]
    if len(matches) != 1:
        raise ValueError(f'candidate site {site}: expected one match, found {len(matches)}')
    candidate = matches[0]
    for source in (candidate['url'], url):
        parsed = urlsplit(source)
        if parsed.scheme != 'https' or parsed.hostname not in (host, 'www.' + host):
            raise ValueError('candidate source host mismatch: ' + site)
    candidate.update(url=url, status='FOUND', checked_at=stamp, value=value,
                     observation_date=date, notes=note)
    row.update(row_updates)



def parse_mmfi_eod(raw, today, market_now=None):
    """Pick the last completed NYSE daily close; ignore current US intraday rows."""
    page=clean(raw)
    if not re.search(r'INDEX\s*,\s*MMFI\s*:\s*Percent of Stocks Above 50-Day Average',page,re.I):
        raise ValueError('EOD source is not exact INDEX/MMFI 50-day breadth')
    if 'RECENT END OF DAY PRICES' not in page:
        raise ValueError('EOD latest daily table missing')
    rows=page.split('RECENT END OF DAY PRICES',1)[1].split('SYMBOL HISTORY',1)[0][:1300]
    dated=list(re.finditer(r'\b\d{1,2}\s+[A-Za-z]{3}\s+\d{2}\b',rows))
    if not dated:
        raise ValueError('EOD dated table has no observation dates')
    market_now=market_now or dt.datetime.now(ZoneInfo('America/New_York'))
    if market_now.tzinfo is None:
        raise ValueError('market clock must be timezone aware')
    local=market_now.astimezone(ZoneInfo('America/New_York'))
    first_date=dt.datetime.strptime(dated[0].group(0),'%d %b %y').date()
    # EODData can populate "daily" rows during an active NY session.
    # Keep the last *completed* session: require 17:00 ET for same-day close.
    is_intraday=first_date==local.date() and local.time()<dt.time(17,0)
    chosen=1 if is_intraday else 0
    if chosen>=len(dated):
        raise ValueError('EOD latest NY session still open and last closed row missing')
    fragment=rows[dated[chosen].start():(dated[chosen+1].start() if chosen+1<len(dated) else len(rows))]
    found=re.match(
        r'\s*(\d{1,2}\s+[A-Za-z]{3}\s+\d{2})\s+'
        r'(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+'
        r'(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+\d+\b',
        fragment)
    if not found:
        raise ValueError('EOD latest closed row lacks complete OHLC close')
    observed=dt.datetime.strptime(found.group(1),'%d %b %y').date()
    if observed>today or observed>local.date():
        raise ValueError('EOD quote has future date')
    value=float(found.group(5))
    if not 0<=value<=100:
        raise ValueError('EOD MMFI close must be percent in 0..100')
    if not (float(found.group(4))<=value<=float(found.group(3))):
        raise ValueError('EOD close outside daily high/low')
    return value,observed.isoformat()



def manufacturing_headline_from_official_pdf(raw):
    """Read only the dated headline table, not a same-valued component index."""
    import io,logging
    from pypdf import PdfReader
    if not raw.startswith(b'%PDF-') or len(raw)>2*1024*1024:raise ValueError('ISM official PDF format/size invalid')
    reader=PdfReader(io.BytesIO(raw))
    if not 1<=len(reader.pages)<=6:raise ValueError('ISM official PDF page limit exceeded')
    logger=logging.getLogger('pypdf');level=logger.level
    try:
        logger.setLevel(logging.ERROR)
        content=re.sub(r'\s+',' ',' '.join(page.extract_text() or '' for page in reader.pages))
    finally:logger.setLevel(level)
    if not re.search(r'October\s+2026',content,re.I) or 'Institute for Supply Management' not in content:raise ValueError('ISM official PDF period/publisher missing')
    headline=re.search(r'\bManufacturing\s+PMI[®\s]*(\d{1,2}(?:\.\d+)?)\s+(\d{1,2}(?:\.\d+)?)\s+[+-]\d',content)
    if not headline or tuple(map(float,headline.groups()))!=(55.5,54.5):raise ValueError('ISM official PDF headline table mismatch')
    return float(headline[1])

def refresh_manufacturing_headline(session):
    """Use the publisher release, then its public PDF on distributor HTTP failure.

    Exact October headline and source identity remain mandatory. No login bypass,
    cached success, freshness extension or new indicator definition is introduced.
    A fetched distributor content mismatch still blocks; it is not masked by PDF.
    """
    import requests
    distributed='https://www.prnewswire.com/news-releases/manufacturing-pmi-at-55-5-october-2026-ism-manufacturing-pmi-report-302925617.html'
    def verified_headline(content):
        if 'October 2026' not in content:return None
        for pattern in (r'Manufacturing\s+PMI\s*®?\s*(?:at|registered)\s+(\d{1,2}(?:\.\d+)?)\s*(?:%|percent)',
                        r'Manufacturing\s+PMI.{0,30}?(?:at|registered)\s+(\d{1,2}(?:\.\d+)?)\s*(?:%|percent)'):
            hit=re.search(pattern,content,re.I)
            if hit and float(hit.group(1))==55.5:return 55.5
        return None
    try:
        raw=fetch(session,ISM)
    except requests.RequestException as exc:
        print('ISM_PRIMARY_HTTP_UNAVAILABLE',type(exc).__name__,flush=True)
        raw=b''
    value=verified_headline(clean(raw))
    if value is not None:return value,ISM
    print('ISM_OFFICIAL_DIRECT_NOT_PARSED_OR_HTTP_FAILED',flush=True)
    try:raw=fetch(session,distributed)
    except requests.RequestException as exc:
        print('ISM_DISTRIBUTED_HTTP_UNAVAILABLE',type(exc).__name__,flush=True)
        raw=fetch(session,ISM_MANUFACTURING_PDF)
        value=manufacturing_headline_from_official_pdf(raw)
        print('ISM_OFFICIAL_PDF_HEADLINE_PASS',hashlib.sha256(raw).hexdigest(),flush=True)
        return value,ISM_MANUFACTURING_PDF
    content=clean(raw)
    if ('News provided by Institute for Supply Management' not in content
            or 'SOURCE Institute for Supply Management' not in content):
        raise ValueError('ISM distributed publisher identity missing')
    value=verified_headline(content)
    if value is None:raise ValueError('ISM October headline not independently verified')
    print('ISM_DISTRIBUTED_HEADLINE_PASS',hashlib.sha256(raw).hexdigest(),flush=True)
    return value,distributed


def refresh_hlw_for_publication(supplement, now):
    try:
        from v703_hlw_carry import mark_hlw_carry
        from update_hlw_rstar import apply_verified_value, download_official, get_real_time_us_rstar
    except ModuleNotFoundError:
        from scripts.v703_hlw_carry import mark_hlw_carry
        from scripts.update_hlw_rstar import apply_verified_value, download_official, get_real_time_us_rstar
    row = supplement["items"]["m06_rstar"]
    observed = dt.date.fromisoformat(row["observation_date"])
    if (now.astimezone(TPE).date() - observed).days <= 150:
        return
    verified = None
    try:
        verified = get_real_time_us_rstar(download_official())
    except OSError as exc:
        print("HLW_OFFICIAL_WORKBOOK_UNAVAILABLE", type(exc).__name__, flush=True)
    else:
        if verified["observation_date"] > row["observation_date"]:
            apply_verified_value(supplement, verified, now)
            print("HLW_OFFICIAL_NEW_OBSERVATION", verified["observation_date"], flush=True)
            return
        if verified["observation_date"] == row["observation_date"] and verified["value"] != row["value"]:
            raise ValueError("HLW official observation was revised; require a newly verified record")
    carried = mark_hlw_carry(row, now)
    if carried is not row:
        print("HLW_PREVIOUS_VERIFIED_OBSERVATION", observed, carried["carryForward"]["nextReleaseAtUtc"], flush=True)
        return
    if verified and verified["observation_date"] == row["observation_date"]:
        # The release time is approximate. A successful HTTP response can
        # still contain yesterday's workbook after the approved carry expires.
        raise ValueError(f"V703_HLW_RELEASE_PENDING: NY Fed workbook still ends at {observed}")


def refresh_sce(session, row, now):
    """Follow the NY Fed's SCE press release, matching the survey and horizon."""
    import requests
    base = 'https://www.newyorkfed.org'
    paths = []
    try:
        index = fetch(session, base + '/microeconomics/sce').decode('utf8', 'replace')
        paths = re.findall(r'''href\s*=\s*["'](?:https://www\.newyorkfed\.org)?(/newsevents/news/research/\d{4}/\d{8})(?:[?#][^"']*)?["']''', index, re.I)
    except (requests.RequestException, ValueError) as exc:
        print('SCE_INDEX_UNAVAILABLE', type(exc).__name__, flush=True)
    # Dated primary release for the initial recovery if the index is unavailable.
    paths.append('/newsevents/news/research/2026/20261207')
    today = now.astimezone(ZoneInfo('America/New_York')).date()
    old = dt.date.fromisoformat(row['observation_date'])
    for path in sorted(set(paths), reverse=True)[:3]:
        try:
            pub = dt.datetime.strptime(path[-8:], '%Y%m%d').date()
            obs = pub.replace(day=1) - dt.timedelta(days=1)
            if pub > today or obs < old or path.split('/')[-2] != str(pub.year):
                continue
            url = base + path
            raw = fetch(session, url)
            page = clean(raw).replace('‑', '-').replace('–', '-')
            month = obs.strftime('%B %Y')
            if not re.search(r'\b' + month + r'\s+Survey of Consumer Expectations\b', page, re.I):
                continue
            values = re.findall(r'Median inflation expectations[^%]{0,135}?(?:to|at|of)\s+(\d+(?:\.\d+)?)\s*(?:%|percent)\s+at the one-year-ahead horizon\b', page, re.I)
            if len(set(values)) != 1:
                continue
            value = float(values[0])
            if not 0 < value < 100:
                continue
            stamp = now.isoformat(timespec='seconds')
            digest = hashlib.sha256(raw).hexdigest()
            note = f'NY Fed SCE {month}, median one-year-ahead, SHA256={digest}'
            revise_candidate(row, 'newyorkfed.org', stamp, value, obs.isoformat(), note,
                url=url, row_updates=dict(value=value, observation_date=obs.isoformat(),
                    publication_date=pub.isoformat(), retrieval_time=stamp,
                    last_verified_at=stamp, source_url=url, status='OK', detail=note,
                    vintage=month + ' NY Fed SCE release'))
            print('NYFED_SCE_PASS', obs, value, digest, flush=True)
            return
        except (requests.RequestException, ValueError) as exc:
            print('SCE_RELEASE_UNAVAILABLE', type(exc).__name__, flush=True)
    print('SCE_RETAIN_ORIGINAL_DATED_VALUE', old, flush=True)


def current_cpi_after_gap(item, now):
    """Only a verified post-gap observation can retire the October-only probe."""
    if item.get('status') != 'OK' or item.get('cache_used') is not False:
        return False
    try:
        day = dt.date.fromisoformat(item['observation_date'])
        value = item['value']
        checked = dt.datetime.fromisoformat(item['last_verified_at'].replace('Z', '+00:00'))
        return (day.day == 1 and dt.date(2026, 10, 1) < day <= now.date()
                and type(value) in (float, int) and Decimal(str(value)).is_finite()
                and day <= checked.date() and checked <= now + dt.timedelta(minutes=5)
                and item.get('attempt_result') == 'SUCCESS'
                and any(src.get('result') == 'OK'
                        and src.get('observation_date') == day.isoformat()
                        and src.get('source_url') == item.get('source_url')
                        and re.fullmatch(r'[0-9a-f]{64}', src.get('response_sha256', ''))
                        for src in item['source_evidence']['series']['CPILFESL']))
    except (TypeError, ValueError, KeyError, AttributeError):
        return False


def refresh_cpi_gap_evidence(session, b):
    # Normal freshness, calendar and score gates still run downstream.
    item = b['items']['m05']
    if current_cpi_after_gap(item, dt.datetime.now(dt.timezone.utc)):
        item.pop('official_unavailable', None)
        print('CPI_VERIFIED_AFTER_OCTOBER_GAP', item['observation_date'], flush=True)
        return
    from v703_cpi_availability import FRED_CPI, verify_official_gap, load_archived_official_release, add_archived_notice_provenance
    cpi_csv = fetch_cpi_official_evidence(session, FRED_CPI)
    # The BLS notice is immutable dated evidence already obtained before HTTP 403.
    # Never retry or bypass that denial; re-fetch only the FRED observations.
    notice_manifest = json.loads((ROOT/'data/cpi_official_release_20261110.json').read_text())
    cpi_now = dt.datetime.now(dt.timezone.utc)
    cpi_release = load_archived_official_release(
        (ROOT/'data/audit/cpi_official_release_20261110.html.gz').read_bytes(), notice_manifest, cpi_now)
    cpi_evidence = add_archived_notice_provenance(
        verify_official_gap(cpi_csv, cpi_release, cpi_now), notice_manifest)
    print('CPI_DATED_BLS_EVIDENCE',notice_manifest['publicationDate'],notice_manifest['sourceVerifiedAtUtc'],notice_manifest['sourceSha256'],flush=True)
    b['items']['m05'].pop('official_unavailable', None)
    if cpi_evidence:
        b['items']['m05']['official_unavailable'] = cpi_evidence
        for suffix, raw in (('series.csv.gz', cpi_csv), ('release.html.gz', cpi_release)):
            (ROOT/'data/audit'/('cpi_unavailable_20261110_'+suffix)).write_bytes(gzip.compress(raw,mtime=0))
        print('CPI_OFFICIAL_GAP_PREVIOUS_YOY_AUTHORIZED', cpi_evidence['observationMonth'], flush=True)


def main(calendar_only=False):
    import requests

    session=requests.Session()
    session.headers.update({'User-Agent':'Mozilla/5.0 (compatible; LivingWaterAI-V703/1.0)',
                            'Accept':'text/html,text/csv,*/*'})
    a=json.loads(P8.read_text(encoding='utf8'))
    b=json.loads(P18.read_text(encoding='utf8'))
    cal=json.loads(PCAL.read_text(encoding='utf8'))
    if calendar_only:
        refreshed=refresh_monthly_release_calendars(session,b,cal,advance_services=False)
        PCAL.write_text(json.dumps(refreshed,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        if any(row['status']!='VERIFIED' for row in refreshed['target_refresh_results'].values()):
            raise ValueError('MONTHLY_CALENDAR_INCOMPLETE: original dates retained for failed targets')
        return
    now_local=dt.datetime.now(TPE)
    refresh_sce(session, a['items']['m06_inf'], now_local)
    refresh_hlw_for_publication(a, now_local)
    refresh_bond_yield_evidence(session, b['items']['m01'])
    stamp=now_local.isoformat(timespec='seconds')
    fed=fetch(session,FED)
    content=clean(fed)
    m=re.search(r'\b2026\s+Date\s+Increase\s+Decrease\s+Level\s*\(?%\)?\s+'
                r'([A-Z][a-z]+)\s+(\d{1,2})\s+\d+\s+\d+\s+'
                r'(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)',content)
    if not m: raise ValueError('Fed current-year target row not found')
    month,day,lo,hi=m.groups()
    lower,upper=float(lo),float(hi)
    effective=dt.datetime.strptime(f'{month} {day} 2026','%B %d %Y').date().isoformat()
    row=a['items']['m06_rate']
    if (effective!=row['effective_date'] or lower!=row['lower_bound']['value'] or
            upper!=row['upper_bound']['value']):
        raise ValueError('Fed policy changed; require new dated official publication evidence')
    now=dt.datetime.now(TPE).isoformat(timespec='seconds')
    audit=ROOT/'data/audit'/('fed_target_evidence_'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.html.gz')
    audit.parent.mkdir(parents=True,exist_ok=True)
    audit.write_bytes(gzip.compress(fed,mtime=0))
    sha=hashlib.sha256(fed).hexdigest()
    midpoint=(lower+upper)/2
    evidence=dict(row['source_evidence'],url=FED,checked_at=now,result='CURRENT_CONFIRMED',
        excerpt=f'2026 official current target: {month} {day} {lo}-{hi}; original response archived',
        response_sha256=sha,effective_date=effective,publication_date=row['publication_date'],
        lower_bound=row['lower_bound'],upper_bound=row['upper_bound'],value=midpoint)
    revise_candidate(row,'Federal Reserve',now,f'{lo}-{hi}',effective,'原始官方HTTP已保存並實算SHA256',
        url=FED,row_updates=dict(value=midpoint,retrieval_time=now,last_verified_at=now,source_evidence=evidence,
        detail=f'Fed官方當期目標{lo}–{hi}%，真實HTTP原文SHA256={sha}，稽核檔{audit.relative_to(ROOT)}'))
    print('FED_SOURCE_PASS',sha,flush=True)

    # Newly released October PMI is necessary after the Nov 2 official publication.
    if dt.datetime.now(TPE).date()>=dt.date(2026,11,3) and dt.datetime.now(TPE).date()<dt.date(2026,12,1):
        pmi,report_url=refresh_manufacturing_headline(session)
        cal_text=clean(fetch(session,ISM_CAL))
        if pmi!=55.5:
            raise ValueError('ISM October headline not independently verified at both official and distributed releases')
        if not re.search(r'December\s+2026\s+1\s+3',cal_text):
            raise ValueError('Official December ISM release calendar cannot be verified')
        b['items']['m04'].update(value=55.5,observation_date='2026-10-01',source_url=report_url,
            method='2026-11-02公布ISM官方10月製造業PMI',status='OK',
            detail='2026-10官方製造業PMI 55.5；前月54.5',attempted_at=now,
            last_verified_at=now,attempt_result='SUCCESS',cache_used=False,error='',retrieval_error='')
        b['items']['m04'].setdefault('source_attempts',{}).setdefault('ISM_m04',[]).append({
            'provider':'ISM_OFFICIAL','result':'OK','verified_at':now,'observation_date':'2026-10-01'})
        cal['items']['m04'].update(observation_month='2026-10',publication_date='2026-11-02',
                                  next_release_at_utc='2026-12-01T15:00:00Z')
        cal['checked_at_utc']=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
        print('ISM_OCTOBER_PASS',flush=True)

    # Refresh NYSE MMFI only with actual dated source evidence.
    try:
        url='https://www.macroaxis.com/index/MMFI.INDX/Percent-Of-Stocks'
        source=clean(fetch(session,url))
        m=re.search(r'MMFI\s+Index\s+Updated\s+([A-Za-z]+)\s+(\d{1,2}),?\s+(20\d{2})\s+([0-9]+(?:\.[0-9]+)?)',source)
        if not m: raise ValueError('MMFI value/date missing')
        mon,day,year,num=m.groups()
        try: observed=dt.datetime.strptime(f'{mon} {day} {year}','%b %d %Y').date().isoformat()
        except ValueError: observed=dt.datetime.strptime(f'{mon} {day} {year}','%B %d %Y').date().isoformat()
        value=float(num)
        if not 0<=value<=100: raise ValueError('MMFI outside 0-100')
        row=a['items']['s05']
        revise_candidate(row,'Macroaxis',now,value,observed,'頁面明示NYSE市場50日廣度',
            url=url,row_updates=dict(value=value,observation_date=observed,status='USABLE',source_url=url,
            retrieval_time=now,publication_date=observed,
            detail=f'NYSE MMFI {value}%：Macroaxis頁面直接驗證觀測日{observed}'))
        print('MMFI_PASS',value,observed,flush=True)
    except (requests.RequestException,ValueError) as exc:
        # Exact INDEX/MMFI EOD table is an authorized same-symbol fallback;
        # all-US or S&P500 breadth would be a different population.
        print('MMFI_MACROAXIS_UNAVAILABLE',str(exc)[:100],flush=True)
        try:
            url='https://www.eoddata.com/stockquote/INDEX/MMFI.htm'
            raw=fetch(session,url)
            ny_now=dt.datetime.now(ZoneInfo('America/New_York'))
            value,observed=parse_mmfi_eod(raw,dt.datetime.now(TPE).date(),ny_now)
            original=a['items']['s05']
            prior_date=dt.date.fromisoformat(original['observation_date'])
            # Correct any prematurely marked current-day close written before NY 17:00.
            provisional=(prior_date==ny_now.date() and ny_now.time()<dt.time(17,0)
                         and original.get('source_url','').startswith('https://www.eoddata.com/'))
            if dt.date.fromisoformat(observed)<prior_date and not provisional:
                raise ValueError('EOD observation predates last verified MMFI')
            raw_sha=hashlib.sha256(raw).hexdigest()
            row=a['items']['s05']
            revise_candidate(row,'EODData',now,value,observed,
                'INDEX/MMFI End-of-Day OHLC 的 Close，非盤中Last；SHA256='+raw_sha,
                url=url,row_updates=dict(value=value,observation_date=observed,status='USABLE',
                source_url=url,method='EODData INDEX/MMFI：NYSE 50日廣度之最近完整交易日收盤',
                retrieval_time=now,publication_date=observed,
                detail=f'INDEX/MMFI 日期{observed}收盤{value}%，採EOD收盤非盤中LAST；來源SHA256={raw_sha}'))
            print('MMFI_EOD_FALLBACK_PASS',value,observed,raw_sha,flush=True)
        except (requests.RequestException,ValueError) as second:
            print('MMFI_RETAIN_ORIGINAL_DATED_VALUE',str(second)[:150],flush=True)

    # Update direct, explicitly Forward (not TTM) multiples where accessible.
    for ticker in ('qqq','spy','vt'):
        item=a['items']['m03_'+ticker]
        url=f'https://stockanalysis.com/etf/{ticker}/'
        try:
            source=clean(fetch(session,url))
            val=re.search(r'Forward\s+PE\s+([0-9]+(?:\.[0-9]+)?)',source,re.I)
            date=re.search(r'((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},\s+20\d{2})',source)
            if not val or not date: raise ValueError('Forward PE/date missing')
            date=dt.datetime.strptime(date.group(1),'%b %d, %Y').date().isoformat()
            value=float(val.group(1))
            if not 0<value<200: raise ValueError('out of bound')
            revise_candidate(item,'StockAnalysis',now,value,date,'真實網頁明示Forward PE；TTM未採用',
                url=url,row_updates=dict(value=value,observation_date=date,source_url=url,status='OK',
                publication_date=date,retrieval_time=now,
                method='StockAnalysis明示Forward PE，採未來預估口徑',detail=f'{ticker.upper()} Forward PE {value}，頁面資料日{date}'))
            print('FORWARD_PASS',ticker,value,date,flush=True)
        except (requests.RequestException,ValueError) as exc:
            print('FORWARD_RETAIN_ORIGINAL_DATED_VALUE',ticker,str(exc)[:100],flush=True)

    # Retain original observation/check dates for any source unavailable this run.
    # Owner 2026-11-16: builder uses the prior complete YoY with its original date; raw October remains missing.
    refresh_cpi_gap_evidence(session, b)

    cal=refresh_monthly_release_calendars(session,b,cal)
    refresh_release_windows(session,b,cal,dt.datetime.now(dt.timezone.utc))
    a['generated_at']=now
    a['as_of_taipei']=now
    a['refresh_method']='Official Fed full raw HTTP reverified; other values retain dated observations unless independently refreshed'
    sys.path.insert(0,str(ROOT/'scripts'))
    from validate_macro_supplement import validate
    issues=validate(a,dt.datetime.now(dt.timezone.utc))
    if issues: raise ValueError('V703_REFRESH_QA_BLOCKED: '+'; '.join(issues))
    P8.write_text(json.dumps(a,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    P18.write_text(json.dumps(b,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    PCAL.write_text(json.dumps(cal,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print('V703_EVIDENCE_REFRESH_PASS',now,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--calendar-only',action='store_true',help='Refresh the four monthly calendars without changing observations or other sources')
    main(parser.parse_args().calendar_only)
