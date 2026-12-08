"""Register independently dated completed closes for position valuation only."""
import csv
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

from member_market_source import read_json, time, valu_product_identity


def _official_rows(raw, provider):
    doc = json.loads(raw)
    field = '證券代號' if provider == 'TWSE' else None
    table = next(t for t in doc['tables'] if (field in t.get('fields', []) if field else
                 any(v.strip() in ('收盤', '收盤價') for v in t.get('fields', []))))
    idx = next(i for i, name in enumerate(table['fields']) if name.strip() in ('收盤', '收盤價'))
    day = datetime.strptime(doc['date'], '%Y%m%d').date().isoformat()
    return [(row[0].strip(), day, row[idx].replace(',', '')) for row in table['data']]


def _closing_rows(descriptor, raw):
    provider = descriptor['provider']
    if provider in ('TWSE', 'TPEX'):
        return 'XTAI', 'TWD', _official_rows(raw, provider)
    if provider == 'MASSIVE_GROUPED_US':
        from zoneinfo import ZoneInfo
        eastern = ZoneInfo('America/New_York')
        return 'XNYS', 'USD', [(row['T'], datetime.fromtimestamp(int(row['t']) / 1000, eastern).date().isoformat(),
                                row['c']) for row in csv.DictReader(StringIO(raw.decode()))]
    if provider == 'IB_LONDON_USD':
        doc = json.loads(raw)
        req = doc.get('request', doc.get('args'))
        feed = doc.get('structuredContent', doc.get('response'))
        symbol = descriptor['symbol']
        expected_id = {'NATO': 640541820, 'VWRA': 375855577}.get(symbol)
        if symbol == 'VALU':
            identity = valu_product_identity()
            ibkr = identity['market_data']['ibkr']
            expected_id = ibkr['contract_id']
            if (req.get('exchange') != ibkr['exchange']
                    or any(item.get('currency', identity['listing']['currency']) != identity['listing']['currency']
                           for item in (req, descriptor, feed))):
                raise ValueError('PORTFOLIO_LONDON_CONTRACT_OR_DAILY_BARS')
        if (expected_id is None or descriptor['contract_id'] != expected_id
                or req['contract_id'] != descriptor['contract_id'] or req['step'] != 'ONE_DAY'
                or req['outside_rth'] is not False or feed['source'] != 'Last'
                or len(feed['time']) != len(feed['close'])):
            raise ValueError('PORTFOLIO_LONDON_CONTRACT_OR_DAILY_BARS')
        return 'XLON', 'USD', [(descriptor['symbol'], at[:10], value) for at, value in zip(feed['time'], feed['close'])]
    raise ValueError('PORTFOLIO_CLOSE_PROVIDER')


def read_batches(sources, request, original, target_version, *, missing_closes=None):
    import exchange_calendars as xc
    evaluated = time(request['evaluation_at'])
    observations = {}
    declared_symbols = set()
    for registration in sources:
        batch = read_json(registration)
        available = time(batch['available_at'])
        if (not registration.get('source_reference') or available > evaluated or not batch['closes']
                or batch['scope'] != 'PORTFOLIO_VALUATION_ONLY' or batch['client_id'] != request['client_id']
                or batch['source_db_sha256'] != request['client_snapshot']['payload']['source_sha256']
                or batch['target_version'] != target_version):
            raise PermissionError('PORTFOLIO_CLOSE_BATCH_SCOPE')
        indexed = {}
        for source in registration['original_sources']:
            raw = Path(source['local_path']).read_bytes()
            fingerprint = sha256(raw).hexdigest()
            if fingerprint != source['sha256'] or fingerprint in indexed:
                raise PermissionError('PORTFOLIO_CLOSE_ORIGINAL_HASH')
            market, currency, rows = _closing_rows(source, raw)
            cal = xc.get_calendar(market)
            session = cal.date_to_session(evaluated.astimezone(cal.tz).date(), direction='previous')
            if cal.session_close(session) > evaluated:
                session = cal.previous_session(session)
            latest = session.date().isoformat()
            captured = time(source['retrieved_at'])
            if not cal.session_close(session) <= captured <= available or batch['session_date'] != latest:
                raise ValueError('PORTFOLIO_CLOSE_SESSION_OR_AVAILABILITY')
            values = {}
            for symbol, day, value in rows:
                if day == latest and symbol in batch['closes']:
                    if symbol in values:
                        raise ValueError('PORTFOLIO_CLOSE_AMBIGUOUS_PRICE')
                    values[symbol] = value
            indexed[fingerprint] = (values, market, currency, latest)
        for symbol, quote in batch['closes'].items():
            values, market, currency, latest = indexed[quote['source_sha256']]
            if (symbol in declared_symbols or symbol not in original or original[symbol]['currency'] != currency
                    or quote['currency'] != currency or quote['session_date'] != latest):
                raise ValueError('PORTFOLIO_CLOSE_VALUE_OR_IDENTITY')
            declared_symbols.add(symbol)
            if symbol not in values or values[symbol] is None or str(values[symbol]).strip() in ('', '--', '---'):
                if missing_closes is None:
                    raise ValueError('PORTFOLIO_REGISTERED_CLOSE_MISSING')
                missing_closes[symbol] = {'exchange': market, 'currency': currency, 'session_date': latest,
                                          'source_sha256': quote['source_sha256']}
                continue
            price = Decimal(str(quote['price']))
            if not price.is_finite() or price <= 0 or price != Decimal(str(values[symbol])):
                raise ValueError('PORTFOLIO_CLOSE_VALUE_OR_IDENTITY')
            observations[symbol] = {'market_identity': {'currency': currency, 'exchange': market}, 'observed_date': latest,
                'latest_expected_completed_session': latest, 'observed_close': quote['price'],
                'source_sha256': quote['source_sha256'], 'history_quality': {'price_basis': 'REGISTERED_UNADJUSTED_CLOSE'},
                'registration_sha256': registration['sha256']}
    return observations
