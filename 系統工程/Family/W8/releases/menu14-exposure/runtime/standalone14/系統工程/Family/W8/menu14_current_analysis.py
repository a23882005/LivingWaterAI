"""Build a member-bound Menu 14 review from verified current observations."""
from collections import defaultdict
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


CONTRACT = 'Family.W8.CurrentReportAnalysis.v1'
SCOPE = 'PRICED_RECORDED_SECURITIES_ONLY'
MEMBERS = {'JO': ('Joseph', 'LONG_TERM'), 'MOU': ('mou', 'MAIN'),
           'AR': ('Arthur', 'LONG_TERM'), 'LI': ('Lilian', 'LONG_TERM')}
MEDIATEK_HISTORY_SOURCES = ['https://stockanalysis.com/quote/tpe/2454/history/',
                           'https://www.investing.com/equities/mediatek-historical-data']
SGOV_ISSUER_SOURCE = 'https://www.ishares.com/us/products/314116/ishares-0-3-month-treasury-bond-etf'
VT_PRICE_SOURCES = ['https://stockanalysis.com/etf/vt/history/', 'https://finance.yahoo.com/quote/VT/history/?p=VT']
TWSE_VALUATION_SOURCE = "https://www.twse.com.tw/exchangeReport/BWIBBU_d?date=&response=html"
W8 = Path(__file__).resolve().parent
W5 = W8.parent / 'W5'


def _load(name):
    spec = importlib.util.spec_from_file_location('family_menu14_' + name, W8 / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _moment(value):
    if not isinstance(value, str):
        raise ValueError('MENU14_TIME_REQUIRED')
    try:
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('MENU14_TIME_INVALID') from None
    if moment.utcoffset() is None:
        raise ValueError('MENU14_TIMEZONE_REQUIRED')
    return moment.astimezone(timezone.utc)


def _number(value):
    if isinstance(value, bool) or value is None:
        raise ValueError('MENU14_NUMBER_REQUIRED')
    try:
        number = Decimal(str(value))
    except (ValueError, InvalidOperation):
        raise ValueError('MENU14_NUMBER_INVALID') from None
    if not number.is_finite():
        raise ValueError('MENU14_NUMBER_INVALID')
    return number


def _reference(value):
    return isinstance(value, str) and bool(value.strip())


def _card(heading, body, source, *, state='CALCULATED'):
    return dict(heading=heading, body=body, source_reference=source, data_state=state)


def _unavailable(label, detail, source):
    return _card(label, detail, source, state='NOT_CALCULATED')


def _money(value):
    return f'{value:,.2f}'


def _percent(value):
    return f'{value * 100:.2f}%'


def _s(value):
    return format(value, 'f')


def _verify(snapshot, observations, expected_client_id):
    """Bind the same trusted request to the official current snapshot bytes."""
    if (not isinstance(expected_client_id, str) or not re.fullmatch('fam_[0-9a-f]{32}', expected_client_id)
            or not isinstance(snapshot, dict) or snapshot.get('schema_version') != 'Family.W5.W1Snapshot.v1'
            or snapshot.get('client_id') != expected_client_id
            or snapshot.get('data_provenance') != 'SOURCE_BACKED'
            or snapshot.get('trade_authorization') != 'NONE'
            or not re.fullmatch('[0-9a-f]{64}', str(snapshot.get('source_sha256', '')))
            or not isinstance(snapshot.get('tables'), dict)
            or snapshot.get('payload_digest') != _digest(snapshot['tables'])):
        raise PermissionError('MENU14_VERIFIED_SNAPSHOT_REQUIRED')
    if (not isinstance(observations, dict) or observations.get('client_id') != expected_client_id
            or observations.get('source_db_sha256') != snapshot['source_sha256']
            or observations.get('trade_authorization', 'NONE') != 'NONE'):
        raise PermissionError('MENU14_OBSERVATION_BINDING_MISMATCH')
    return _moment(observations.get('evaluation_at'))


def _quotes(observations, instruments, evaluated, identity):
    rows = observations.get('quotes', [])
    if not isinstance(rows, list):
        raise ValueError('MENU14_QUOTE_ROWS_REQUIRED')
    by_key = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('MENU14_QUOTE_ROW_INVALID')
        key = identity.quote_key(row.get('ticker'), row.get('market'), row.get('currency'))
        if key[0] in identity.FUND_TICKERS and (
                key not in instruments or not identity.approved_fund_quote(key, row)
                or row.get('price') is None):
            continue
        if key not in instruments:
            raise PermissionError('MENU14_QUOTE_SECURITY_OR_CURRENCY_MISMATCH')
        if key in by_key:
            raise ValueError('MENU14_AMBIGUOUS_QUOTE')
        if row.get('verified') is not True or not _reference(row.get('source_reference')):
            continue
        if _moment(row.get('observed_at')) > evaluated:
            raise ValueError('MENU14_FUTURE_QUOTE')
        if _number(row.get('price')) <= 0:
            raise ValueError('MENU14_NONPOSITIVE_QUOTE')
        by_key[key] = row
    return by_key


def _fx(quote, rates, evaluated):
    currency = quote['currency']
    if currency == 'TWD':
        return None
    row = rates.get(currency)
    if not isinstance(row, dict) or row.get('verified') is not True or not _reference(row.get('source_reference')):
        return None
    if _moment(row.get('as_of')) > evaluated or _number(row.get('rate')) <= 0:
        raise ValueError('MENU14_FX_SOURCE_INVALID')
    return dict(state='KNOWN', from_currency=currency, to_currency='TWD',
                value=row['rate'], as_of=row['as_of'], source_reference=row['source_reference'])


def _valuations(source, tables, quotes, instruments, rates, evaluated):
    # Call the same exact arithmetic and currency conversion as W5, while
    # keeping the scope of the stored account and the quote date explicit.
    if str(W5) not in sys.path:
        sys.path.insert(0, str(W5))
    from valuation import value_position

    valuations, profit, missing, awaiting_fx = [], [], [], []
    records = {(r['account_key'], r['instrument_key'], r['as_of_utc']): r
               for r in tables.get('portfolio_position', [])}
    for position in source['actual_position_records']:
        key = position['instrument_key']
        account = position['account_key']
        if key not in instruments:
            missing.append(f'交易所或幣別身分（{position.get("ticker") or key}）')
            continue
        ticker, market, currency = instruments[key]
        quote = quotes.get((ticker, market, currency))
        if quote is None:
            missing.append(f'已核對收盤價（{ticker}）')
            continue
        observed = quote['observed_at']
        reference = position.get('source_reference')
        quantity_as_of = _moment(position['as_of_utc'])
        latest_close_mark = quote.get('valuation_basis') == 'LATEST_CLOSED_SESSION_MARK'
        if (not _reference(reference) or quantity_as_of > evaluated
                or (quantity_as_of > _moment(observed) and not latest_close_mark)):
            missing.append(f'本輪有來源可核對的持股紀錄（{ticker}）')
            continue
        fx = _fx(quote, rates, evaluated)
        if currency != 'TWD' and fx is None:
            reason = f'待換算：缺{currency}兌台幣匯率'
            awaiting_fx.append(dict(account_key=account, instrument_key=key, ticker=ticker,
                                    price=str(quote['price']), currency=currency, observed_at=observed,
                                    native_value=_s(_number(position['quantity']) * _number(quote['price'])),
                                    source=quote['source_reference'], reason=reason))
            missing.append(f'{ticker} {reason}')
            continue
        quantity = dict(state='KNOWN', value=position['quantity'], instrument_key=key,
                        as_of=position['as_of_utc'], source_reference=reference)
        price = dict(state='KNOWN', value=quote['price'], instrument_key=key,
                     currency=currency, as_of=observed, source_reference=quote['source_reference'])
        value = value_position(quantity=quantity, price=price, fx=fx, target_currency='TWD',
                               evaluation_at=evaluated.isoformat())
        assert value['state'] == 'KNOWN'
        valuations.append(dict(account_key=account, instrument_key=key, ticker=ticker,
                               market_value_twd=value['value'], data_provenance='SOURCE_BACKED',
                               source_reference=quote['source_reference'], price=_s(_number(quote['price'])),
                               price_currency=currency, price_observed_at=observed,
                               quantity_as_of=position['as_of_utc'],
                               valuation_basis=quote.get('valuation_basis')))
        cost = position.get('cost')
        if cost is None:
            cost = records[account, key, position['as_of_utc']]
        cost_currency = cost.get('cost_currency')
        share_count = _number(position['quantity'])
        basis = cost.get('cost_basis_total_decimal')
        if basis is None and cost.get('cost_per_unit_decimal') is not None:
            basis = _number(cost['cost_per_unit_decimal']) * share_count
        if (cost.get('cost_state') == 'KNOWN' and cost_currency in ('TWD', currency)
                and basis is not None and _reference(cost.get('cost_source_reference')) and _number(basis) > 0):
            basis = _number(basis)
            proceeds = (_number(value['value']) if cost_currency == 'TWD' else
                        share_count * _number(quote['price']))
            difference = proceeds - basis
            profit.append(dict(ticker=ticker, cost_currency=cost_currency, cost=_s(basis), pnl=_s(difference),
                               pnl_fraction=_s(difference / basis), price_observed_at=observed,
                               source_reference=cost['cost_source_reference'],
                               quote_reference=quote['source_reference']))
        elif share_count > 0:
            missing.append(f'確認成本與未實現損益（{ticker}）')
    return valuations, profit, missing, awaiting_fx


def _macro_sections(observations, evaluated):
    cards, findings = [], []
    envelope = observations.get('macro')
    if envelope is not None:
        if not isinstance(envelope, dict):
            raise ValueError('MENU14_MACRO_ENVELOPE_INVALID')
        feed = envelope.get('payload', {})
        if (not isinstance(feed, dict) or feed.get('schema') != 'V70.3/family-macro-feed-v3'
                or envelope.get('digest') != _digest(feed)
                or envelope.get('data_provenance') != 'SOURCE_BACKED'
                or _moment(feed.get('asOf')) > evaluated):
            raise ValueError('MENU14_MACRO_ENVELOPE_INVALID')
        for key, label in (('m01', '美國 10 年與 2 年公債殖利率差'),
                           ('m02', '高收益債利差'), ('m12', 'MOVE 公債波動指數')):
            row = feed.get('indicators', {}).get(key)
            if (not isinstance(row, dict) or row.get('status') != 'OK'
                    or not _reference(row.get('source')) or row.get('value') is None):
                continue
            if date.fromisoformat(row['dataDate']) > _moment(feed['asOf']).date():
                raise ValueError('MENU14_FUTURE_MACRO_OBSERVATION')
            if row.get('lastVerifiedAt') and _moment(row['lastVerifiedAt']) > evaluated:
                raise ValueError('MENU14_FUTURE_MACRO_VERIFICATION')
            value = _number(row['value'])
            cards.append(_card(label, f"{row['dataDate']} 觀測：{_s(value)}{row.get('unit') or ''}。",
                               row['source'], state='OBSERVED'))
    v70 = observations.get('v70')
    if v70 is not None and isinstance(v70, dict) and v70.get('status') == 'V70_DATA_READY':
        if (envelope is None or v70.get('schema_version') != 'Family.W8.OriginalV70.v1'
                or v70.get('source_feed_sha256') != envelope.get('source_sha256')
                or v70.get('feed_as_of') != feed['asOf']
                or _moment(v70.get('evaluation_at')) != evaluated
                or v70.get('trade_authorization') != 'NONE'):
            raise PermissionError('MENU14_V70_BINDING_MISMATCH')
        values = v70.get('tactical_percentages', {})
        weights = {key: _number(values.get(key)) for key in ('stock', 'bond', 'dry_powder')}
        if any(w < 0 or w > 100 for w in weights.values()) or abs(sum(weights.values()) - 100) > Decimal('0.05'):
            raise ValueError('MENU14_V70_ALLOCATION_INVALID')
        cards.append(_card('原 V70 同輪戰術比例', f"股票 {_s(weights['stock'])}%，債券 {_s(weights['bond'])}%，"
                           f"預備資金 {_s(weights['dry_powder'])}%。保留比例口徑，投入金額尚待帳戶資料。",
                           envelope['source_path']))
    else:
        findings.append('V70 同輪正式戰術比例')
    return cards, findings


def _confirmed_target(source, target_key, evaluated):
    targets = [row for row in source['current_confirmed_target_details']
               if row['target_key'] == target_key]
    if len(targets) != 1:
        raise ValueError('MENU14_ACTIVE_CONFIRMED_TARGET_REQUIRED')
    target = targets[0]
    confirmed = target.get('confirmed_at_utc')
    effective = target.get('effective_at_utc')
    if target.get('target_source') == 'DOCUMENT':
        if not _reference(target.get('target_hash')):
            raise ValueError('MENU14_APPROVED_DOCUMENT_HASH_REQUIRED')
        confirmed = confirmed or target.get('source_available_at_utc')
        effective = target.get('source_available_at_utc')
    if (not _reference(target.get('confirmation_source_reference'))
            or max(_moment(confirmed), _moment(effective or confirmed)) > evaluated):
        raise ValueError('MENU14_ACTIVE_CONFIRMED_TARGET_REQUIRED')
    return target


def _weight_map(target, display_key):
    weights = {}
    for row in target['allocations']:
        code = display_key(row)
        units = row.get('weight_units')
        if not _reference(code) or code in weights or type(units) is not int or units < 0:
            raise ValueError('MENU14_CONFIRMED_TARGET_LINE_INVALID')
        weights[code] = Decimal(units) / 1_000_000
    if sum(weights.values()) != 1:
        raise ValueError('MENU14_TARGET_WEIGHT_NOT_ONE')
    return weights


def _known_classes(observations):
    values = observations.get('classifications', {})
    if not isinstance(values, dict):
        raise ValueError('MENU14_CLASSIFICATIONS_INVALID')
    matrix_file = W8.parent / 'W6/runtime/W6_17類六情境攻防評等_v1.0.json'
    valid = {row['id'] for row in json.loads(matrix_file.read_bytes())['rows']}
    return {ticker: row for ticker, row in values.items()
            if isinstance(row, dict) and row.get('class_id') in valid
            and _reference(row.get('source_reference'))}


def _w6_reference_data(resources, observations, instruments, quotes, allocations, identity):
    if resources is None:
        return _known_classes(observations), []
    if not isinstance(resources, dict):
        raise ValueError('MENU14_W6_RESOURCES_INVALID')
    markets = defaultdict(set)
    for ticker, market, currency in instruments.values():
        if not identity.approved_fund_quote((ticker, market, currency), {}):
            continue
        markets[ticker].add(market)
    for row in allocations:
        if row['instrument_key'] not in instruments and _reference(row.get('ticker')):
            markets[row['ticker']].add(None)
    verified_lse = set()
    for (ticker, market, _), quote in quotes.items():
        if market is not None:
            continue
        for source in re.split(r'[；;]', quote['source_reference']):
            source = source.strip()
            if not source.startswith('https://www.londonstockexchange.com/'):
                continue
            url = urlsplit(source)
            path = url.path.casefold()
            if (url.scheme == 'https' and url.hostname == 'www.londonstockexchange.com'
                    and path.startswith(f'/en/quote/etps/{ticker.casefold()}/')):
                verified_lse.add(ticker)

    def applies(ticker, row):
        venue = row.get('market')
        venue = identity.quote_key(ticker, venue, None)[1]
        return ticker in markets and (not venue or markets[ticker] == {venue}
                                      or (venue == 'LSEETF' and markets[ticker] == {None}
                                          and ticker in verified_lse))

    classes = {ticker: row for ticker, row in resources['classifications'].items() if applies(ticker, row)}
    classes.update(_known_classes(observations))
    methods = [{key: row[key] for key in ('symbol', 'method', 'as_of', 'source_reference', 'status')}
               for row in resources['valuation_methods']
               if applies(row['ticker'], row)]
    return classes, methods


def _market_day(row):
    zone = 'Asia/Taipei' if row['price_currency'] == 'TWD' else 'America/New_York'
    return _moment(row['price_observed_at']).astimezone(ZoneInfo(zone)).date()


def _observation_day(value):
    if isinstance(value, str):
        try:
            day = date.fromisoformat(value)
        except ValueError:
            return None
        if day.isoformat() == value:
            return day
    return None


def _public_decimal(value):
    if isinstance(value, str) and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value):
        return Decimal(value)
    return None


def _us_close_day(value, evaluated):
    day = _observation_day(value)
    if day and datetime.combine(day, time(16), ZoneInfo('America/New_York')) <= evaluated:
        return day
    return None


def _mediatek_history_card(history, quote, valuations):
    if (not isinstance(history, dict) or not quote or not any(row['ticker'] == '2454' for row in valuations)
            or history.get('price_sources') != MEDIATEK_HISTORY_SOURCES):
        return None
    price_day = _moment(quote['observed_at']).astimezone(ZoneInfo('Asia/Taipei')).date()
    raw_closes = history.get('close_twd')
    if price_day != _observation_day(history.get('price_date')) or not isinstance(raw_closes, list) or len(raw_closes) != 20:
        return None
    closes = [_public_decimal(value) for value in raw_closes]
    if any(value is None or value <= 0 for value in closes) or closes[-1] != _number(quote['price']):
        return None
    mean = sum(closes) / len(closes)
    deviation = (closes[-1] / mean - 1) * 100
    return _card('2454 近 20 個交易日收盤觀測',
                 f'{price_day} 收盤新臺幣 {_money(closes[-1])} 元。近 20 個交易日未還原收盤均價 '
                 f'{_money(mean)} 元，收盤相對均價 {deviation:+.2f}%。', '；'.join(MEDIATEK_HISTORY_SOURCES))


def _sgov_issuer_card(observation, evaluated):
    if not isinstance(observation, dict) or observation.get('source_reference') != SGOV_ISSUER_SOURCE:
        return None
    price_day = _us_close_day(observation.get('price_date'), evaluated)
    yield_day = _observation_day(observation.get('sec_yield_date'))
    close = _public_decimal(observation.get('close_usd'))
    nav = _public_decimal(observation.get('nav_usd'))
    sec_yield = _public_decimal(observation.get('sec_yield_percent'))
    if (not price_day or not yield_day or yield_day > price_day or close is None or close <= 0
            or nav is None or nav <= 0 or sec_yield is None or sec_yield > 100):
        return None
    return _card('SGOV 發行商行情與收益率',
                 f'{price_day} 美股收盤 {_money(close)} 美元，每股淨值 {_money(nav)} 美元。'
                 f'{yield_day} 的 30 日 SEC 收益率為 {sec_yield:.2f}%，反映近期收益的年化口徑。',
                 SGOV_ISSUER_SOURCE, state='OBSERVED')


def _vt_close_card(observation, evaluated):
    if not isinstance(observation, dict) or observation.get('price_sources') != VT_PRICE_SOURCES:
        return None
    price_day = _us_close_day(observation.get('price_date'), evaluated)
    close = _public_decimal(observation.get('close_usd'))
    if not price_day or close is None or close <= 0:
        return None
    return _card('VT 目標標的行情', f'{price_day} 美股收盤 {_money(close)} 美元。',
                 '；'.join(VT_PRICE_SOURCES), state='OBSERVED')


def _public_market_details(observations, quotes, valuations, weights, evaluated):
    # Legacy provider field is an alias of the generic market supplement.
    detail = observations.get('market_detail', observations.get('arthur_market_detail', {}))
    twse_quote = quotes.get(('2454', 'TWSE', 'TWD'))
    twse = observations.get('twse_market_valuation')
    cards = [
        _mediatek_history_card(detail.get('mediatek_closes'), twse_quote, valuations),
        _vt_close_card(detail.get('vt'), evaluated) if 'VT' in weights else None,
    ]
    if (isinstance(twse, dict) and twse_quote and twse.get('ticker') == '2454'
            and twse.get('market') == 'TWSE' and twse.get('source_reference') == TWSE_VALUATION_SOURCE
            and _observation_day(twse.get('price_date')) ==
                _moment(twse_quote['observed_at']).astimezone(ZoneInfo('Asia/Taipei')).date()):
        metrics = [(label, _public_decimal(twse.get(key))) for label, key in
                   [('本益比', 'pe_ratio'), ('股價淨值比', 'pb_ratio'), ('股息殖利率（%）', 'dividend_yield_percent')]]
        available = [f'{label} {value}' for label, value in metrics if value is not None]
        if available:
            cards.append(_card('2454 證交所當日估值',
                               f"{twse['price_date']}，" + '、'.join(available) + '。',
                               TWSE_VALUATION_SOURCE, state='OBSERVED'))
    bond = _sgov_issuer_card(detail.get('sgov'), evaluated) if any(key.startswith('SGOV') for key in weights) else None
    return [row for row in cards if row], [bond] if bond else []


def build_current_report_inputs(snapshot, observations, *, expected_client_id, account, source, w6_resources=None, exposure_binding=None):
    """Compute read-only analysis on the exact official DB and confirmed target."""
    evaluated = _verify(snapshot, observations, expected_client_id)
    if account not in MEMBERS:
        raise PermissionError('MENU14_ACCOUNT_REQUIRED')
    alias, target_key = MEMBERS[account]
    if (not isinstance(source, dict) or source.get('client_id') != expected_client_id
            or source.get('member_alias') != alias or source.get('trade_authorization') != 'NONE'
            or source.get('source_db_sha256') != snapshot['source_sha256']
            or source.get('snapshot_payload_sha256') != snapshot['payload_digest']
            or source.get('digest') != _digest({k: v for k, v in source.items() if k != 'digest'})):
        raise PermissionError('MENU14_FORMAL_SOURCE_BINDING_MISMATCH')
    cutoff = source.get('position_cutoff_utc')
    if cutoff is not None and _moment(cutoff) != evaluated:
        raise ValueError('MENU14_POSITION_CUTOFF_MISMATCH')
    has_target = any(row['target_key'] == target_key for row in source['current_confirmed_target_details'])
    target = (_confirmed_target(source, target_key, evaluated) if has_target else
              {'target_key': target_key, 'version_no': None, 'allocations': [],
               'confirmation_source_reference': '本輪截止前無已生效目標'})
    target_reference = target['confirmation_source_reference']
    tables = snapshot['tables']
    positions = source['actual_position_records']
    pending_positions = source.get('pending_position_records', [])
    relevant_keys = {row['instrument_key'] for row in target['allocations'] + positions + pending_positions}
    identity = _load('menu14_w6_resources')
    known_instruments = {
        row['instrument_key']: identity.quote_key(row.get('ticker'), row.get('exchange_code'), row.get('quote_currency'))
        for row in tables.get('portfolio_instrument', []) if row['instrument_key'] in relevant_keys
        and row.get('identity_state') == 'KNOWN' and _reference(row.get('ticker'))
    }
    instruments = {key: row for key, row in known_instruments.items() if _reference(row[2])}
    quotes = _quotes(observations, set(instruments.values()), evaluated, identity)
    rates = observations.get('fx_to_twd', {})
    if not isinstance(rates, dict):
        raise ValueError('MENU14_FX_MAP_REQUIRED')
    valuations, profit, missing, awaiting_fx = _valuations(source, tables, quotes, instruments, rates, evaluated)
    classes, methods = _w6_reference_data(
        w6_resources, observations, known_instruments, quotes, target['allocations'], identity)
    report_inputs = _load('menu14_report_inputs')
    sp500_task, market_issue = report_inputs.verified_sp500_task(observations.get('sp500_task'), evaluated)
    report_observations = {**observations, 'sp500_task': sp500_task}
    binding = dict(client_id=expected_client_id, source_db_sha256=snapshot['source_sha256'],
                   formal_source_sha256=source['digest'], member_alias=alias,
                   run_id=account.lower() + '-menu14-' + _digest([
                       'Family.W8.Menu14ReportDetails.v2', source['digest'], report_observations,
                       market_issue, classes, methods])[:28])
    latest = max((row['price_observed_at'] for row in valuations), key=_moment, default=None)
    market = {**binding, 'data_provenance': 'SOURCE_BACKED', 'verified': bool(valuations),
              'market_as_of': latest or observations['evaluation_at'],
              'market_as_of_kind': 'VERIFIED_QUOTE_TIME' if latest else 'NO_VERIFIED_QUOTE',
              'confirmed_target_key': target_key, 'position_values_twd': valuations,
              'included_cash_accounts': [], 'fx_to_twd': rates}

    w6 = _load('w6_current_data')
    amounts = defaultdict(Decimal)
    for row in valuations:
        amounts[w6._display_key(row)] += _number(row['market_value_twd'])
    subtotal = sum(amounts.values(), Decimal(0))
    weights = _weight_map(target, w6._display_key) if has_target else {}
    account_keys = {row['account_key'] for row in tables.get('portfolio_account', [])
                    if row.get('client_id', expected_client_id) == expected_client_id}
    cash_rows, no_round_balance = _load('formal_report_source').cash_at(source, evaluated)
    report_cash, cash_alias_evidence = report_inputs.resolve_report_cash(
        cash_rows, observations.get('confirmed_report_cash_scopes'))
    excluded_aliases = ({(r['account_key'], r['currency']) for r in cash_rows}
                        - {(r['account_key'], r['currency']) for r in report_cash})
    market['excluded_report_cash_aliases'] = [list(key) for key in sorted(excluded_aliases)]
    market['confirmed_report_pool'] = observations.get('confirmed_report_pool')
    reported_unpriced, presentation, execution = report_inputs.member_reporting_details(
        source, observations, evaluated=evaluated)
    confirmed_pool = w6._confirmed_pool(market['confirmed_report_pool'], source, target, evaluated)
    cash_accounts = {(r['account_key'], r['currency']) for r in report_cash
                     if r.get('reported_cash_minor') != 0}
    # A confirmed cash pool also covers a newly opened ledger with no position history.
    cash_pool_verified = bool(confirmed_pool and cash_accounts and cash_accounts <= confirmed_pool[1])
    confirmed_cash_only = (
        not pending_positions and not reported_unpriced and not no_round_balance
        and not any(_number(row['quantity']) > 0 for row in positions)
        and (source.get('confirmed_zero_positions') is True or cash_pool_verified))
    planning, reported_cash = report_inputs.planning_details(
        cash_reports=report_cash, account_keys=account_keys, rates=rates,
        evaluated=evaluated, positions=positions, valuations=valuations, subtotal=subtotal, weights=weights,
        confirmed_cash_only=confirmed_cash_only)
    if no_round_balance:
        planning['cash_unavailable'] = True
        planning['cash_issues'] = sorted(set(planning['cash_issues']) | {
            f'{currency} 本輪有效餘額待核' for _, currency in no_round_balance})
    values = {(row['account_key'], row['instrument_key']): row['market_value_twd'] for row in valuations}
    holdings_rows = [[row.get('ticker') or row['instrument_key'], str(row['quantity']),
                      values.get((row['account_key'], row['instrument_key']), '')] for row in positions]
    holdings_rows.extend([row.get('ticker') or row['instrument_key'],
                          ('本輪持倉待核（' + row['reason'] + '）') if row.get('reason') else '本輪持倉待核', '']
                         for row in pending_positions)
    pending_symbols = {w6._display_key(row) or row['instrument_key'] for row in pending_positions}
    if pending_positions:
        planning['unpriced_symbols'] = sorted(set(planning['unpriced_symbols']) | pending_symbols)
        missing.extend(f"本輪有效持倉待核（{row.get('ticker') or row['instrument_key']}／{row['account_key']}）"
                       for row in pending_positions)
    display = _load('family_account_display')
    by_account = display.position_labels(display.snapshot_account_labels(snapshot))
    by_account.update({p["account_key"]: p["report_broker_label"] for p in positions
                       if p.get("report_broker_label")})
    booking_accounts = [by_account.get(row['account_key'], display.UNKNOWN)
                        for row in (*positions, *pending_positions)]
    education = report_inputs.valuation_classroom()
    report_details = {'market': sp500_task, 'market_issue': market_issue, 'planning': planning,
                      'pending_fx': awaiting_fx, 'holdings_rows': holdings_rows, 'account_labels': by_account,
                      'holdings_account_labels': booking_accounts, 'valuation_methods': methods, 'education': education}
    report_details.update(reported_unpriced=reported_unpriced, presentation=presentation,
                          execution=execution,
                          holding_marks=[{key: row[key] for key in
                                          ('ticker', 'quantity_as_of', 'price_observed_at', 'price',
                                           'price_currency', 'valuation_basis', 'source_reference')}
                                         for row in valuations])
    if reported_unpriced:
        planning['unpriced_symbols'] = sorted(set(planning['unpriced_symbols'])
                                              | {row['label'] for row in reported_unpriced})
        missing.extend(f"{row['label']}的券商及逐檔部位" for row in reported_unpriced)
    if planning['unpriced_symbols'] or planning['cash_issues']:
        planning.update(total_twd=None, budget_rows=[])
    quantities = {(r['account_key'], r['instrument_key']): r['quantity'] for r in positions}
    current_values = None
    total = None
    if not (planning['cash_unavailable'] or planning['cash_issues'] or planning['unpriced_symbols']
            or reported_unpriced or pending_positions) and planning['total_twd']:
        current_values = dict(values)
        current_values[('REPORT', 'CASH.TWD')] = planning['exposure_cash_twd']
        total = sum((Decimal(str(amount)) for amount in current_values.values()), Decimal(0))
    if not has_target:
        missing.append('本輪截止前無已生效目標')
    household_scope = not confirmed_pool or (
        {r['account_key'] for r in positions} <= confirmed_pool[0]
        and cash_accounts <= confirmed_pool[1])
    asset_types = {r['instrument_key']: r.get('instrument_type')
                   for r in tables.get('portfolio_instrument', []) if r.get('identity_state') == 'KNOWN'}
    current_exposure_positions = []
    for row in valuations:
        account, key = row['account_key'], row['instrument_key']
        rate = rates.get(row['price_currency'], {}) if row['price_currency'] != 'TWD' else {}
        current_exposure_positions.append(dict(
            account_key=account, instrument_key=key, ticker=row['ticker'], asset_type=asset_types.get(key),
            status='HELD', currency=row['price_currency'], quantity=quantities[account, key],
            as_of_utc=row['quantity_as_of'], market_value_base=str(row['market_value_twd']),
            price_amount=row['price'], price_observed_at=row['price_observed_at'],
            price_source_reference=row['source_reference'], source_reference=row['source_reference'],
            fx_rate=rate.get('rate', 1), fx_observed_at=rate.get('as_of'),
            fx_source_reference=rate.get('source_reference')))
    market['exposure'] = _load('menu14_exposure').compare(
        exposure_binding, expected_client_id, observations['evaluation_at'], target,
        quantities, current_values, total, household_scope=household_scope and not pending_positions,
        current_positions=current_exposure_positions)
    if planning['total_twd'] is None:
        report_details['planning_issue'] = '本輪可核對的證券估值及規劃參考基數不足。'
    radar = _load('menu14_radar').build_menu14_radar(
        valuations, positions, amounts, weights, classes, binding, planning=planning)
    for side, title in (('current', '目前'), ('target', '目標')):
        if radar is None or radar['scope'][side]['status'] == 'UNAVAILABLE':
            missing.append(f'可計算{title}攻防的 W6 分類或估值')
    if radar and (reported_unpriced or pending_symbols) and radar['scope']['current']['status'] != 'UNAVAILABLE':
        radar['scope']['current']['status'] = 'REFERENCE'
        radar['scope']['current']['unpriced_symbols'] = sorted(
            set(radar['scope']['current']['unpriced_symbols'])
            | pending_symbols | {row['label'] for row in reported_unpriced})
    macro, macro_missing = _macro_sections(observations, evaluated)
    comparison = [_card('已估紀錄持倉集中度',
                        f'{code} 占已估持股小計 {_percent(amount / subtotal)}。'
                        '與核准配置的差異列於配置漂移表。',
                        target_reference)
                  for code, amount in sorted(amounts.items(), key=lambda row: -row[1])] if subtotal else []
    holdings_cards = [_card(f'{row["ticker"]} 持股估值',
        f'{_market_day(row)} 收盤 {row["price_currency"]} {row["price"]}。'
        f'帳本持股依原 W5 估值公式折合新臺幣 {_money(_number(row["market_value_twd"]))} 元。',
        row['source_reference']) for row in valuations]
    holdings_cards.extend(_card(f'{row["ticker"]} 帳列未實現損益',
        f'帳列成本 {row["cost_currency"]} {_money(_number(row["cost"]))}，未實現損益 '
        f'{row["cost_currency"]} {_money(_number(row["pnl"]))}（{_percent(_number(row["pnl_fraction"]))}，未扣交易費）。',
        f'{row["source_reference"]}；{row["quote_reference"]}') for row in profit)
    bond_targets = [row for row in target['allocations']
                    if str(classes.get(w6._display_key(row), {}).get('class_id', '')).startswith('B')]
    bond = [_card(f'{w6._display_key(row)} 已核准債券目標',
                  f'本戶核准目標比例 {_percent(weights[w6._display_key(row)])}。',
                  f'{target_reference}；{classes[w6._display_key(row)]["source_reference"]}')
            for row in bond_targets]
    cash = [_card('帳列申報現金', f'{currency} {_money(amount)}，'
                  '帳列現金分開觀察，可動用券商餘額仍待核對。', reference, state='OBSERVED')
            for currency, amount, reference in reported_cash]
    scenarios, institutions = [], []
    if sp500_task:
        task_link = sp500_task['source_url']
        scenarios.append({**_card('S&P 500 情境', f"{sp500_task['index_date']} 指數基準 {sp500_task['index_close']} 點。",
                                  task_link, state='OBSERVED'),
                          'published_at': sp500_task['published_at'], 'table_columns': sp500_task['scenario_columns'],
                          'table_rows': sp500_task['scenario_rows'], 'central_notes': sp500_task['central_notes'],
                          'up_conditions': sp500_task['up_conditions'], 'down_conditions': sp500_task['down_conditions']})
        institutions.append({**_card('五大機構目標', sp500_task['institution_intro'] or '原回件未列季度 Macro-SaFe 文字。',
                                     task_link, state='OBSERVED'),
                             'published_at': sp500_task['published_at'], 'table_columns': sp500_task['institution_columns'],
                             'table_rows': sp500_task['institution_rows'], 'supplement': sp500_task['institution_note']})
    if market_issue:
        macro_missing.append(market_issue)
    budget = []
    if planning['total_twd'] is not None:
        budget = [{**_card('規劃參考基數及各標的金額',
                           f"已估證券 {_money(Decimal(planning['priced_total_twd']))} 元，參考基數 "
                           f"{_money(Decimal(planning['total_twd']))} 元。",
                           '本戶正式帳本及核准目標'), 'planning': planning}]
    cash.extend(_card('同筆現金只計一次', f"{row['currency']} 採較新核准來源，"
                      f"現金日期 {row['kept_at']}，較早同筆日期 {row['excluded_at']}。",
                      row['source_reference'], state='OBSERVED') for row in cash_alias_evidence)
    market_unavailable = _unavailable('本輪可驗市場觀測', '缺附同輪原件的市場觀測，未評定市場情境。', '本輪來源紀錄')
    valuation_methods = [{**_card(row['symbol'], row['method'], row['source_reference'], state='OBSERVED'),
                          'as_of': row['as_of'], 'method_status': row['status'], 'section_kind': 'valuation_method'}
                         for row in methods]
    public_valuation, public_bond = _public_market_details(observations, quotes, valuations, weights, evaluated)
    execution_pending = sorted(
        set(weights) - {row['symbol'] for row in execution
                        if row['amount'] is not None and row['schedule'] is not None})
    execution_missing = (['04 正式投入／時程（' + '、'.join(execution_pending) + '）']
                         if execution_pending else [])
    sections = {
        'bond': bond + public_bond or [_unavailable('債券分類', '缺可核對的債券分類，保留已核准目標比例。', target_reference)],
        'market': scenarios + macro or [market_unavailable],
        'radar': [_card('比較口徑', '攻防評等沿用 W6 既有六情境規則，現況限已估的帳列持股。',
                        radar['source_reference'])] if radar else [
            _unavailable('攻防評等', '尚缺同輪資產分類或持股估值，攻防評等暫留未計算。', 'W6 評等與本輪行情')],
        'valuation': valuation_methods + public_valuation + (holdings_cards or [
            _unavailable('持有標的估值', '缺正式同輪價格或換匯來源。', '本輪行情核對紀錄')]),
        'actions': cash + budget + [
            _card(f"{row['symbol']} 04 正式回件",
                  f"正式投入 {row['currency'] + ' ' + row['amount'] if row['amount'] is not None else '待正式回件'}。"
                  f"時程 {row['schedule'] or '待正式回件'}。", row['source_reference'], state='OBSERVED')
            for row in execution] + ([
                _unavailable('投入金額與時程', execution_missing[0],
                             '本戶正式帳本及核准目標')] if execution_missing else []),
        'risks': comparison or [_unavailable('持股集中度', '缺已估持股市值分母。', '本戶正式帳本及本輪行情')],
        'education': [{**_card('估值小教室', education['intro'], education['source_reference'], state='OBSERVED'),
                       'as_of': education['as_of'], 'source_url': education['source_url'],
                       'table_columns': ['指標', '怎麼算', '怎麼讀'], 'table_rows': education['indicators'],
                       'example': education['example']},
                      _card('比例、金額與帳戶範圍', '現況權重以本次已估持股小計為分母。核准目標比例沿用現行版本。',
                            '本次報告計算基礎')],
        'institutions': institutions or macro[:3] or [market_unavailable],
    }
    engine = {**binding, 'schema_version': CONTRACT, 'analysis_contract': CONTRACT,
              'status': 'PARTIAL', 'data_provenance': 'SOURCE_BACKED', 'trade_authorization': 'NONE',
              'trade_action': 'NO_TRADE', 'evaluation_at': observations['evaluation_at'],
              'comparison_basis': SCOPE, 'approved_w6_section_content': sections,
              'menu14_report_details': report_details,
              'missing_inputs': list(dict.fromkeys(missing + planning['cash_issues'] + macro_missing + execution_missing + [
                  '完整投資帳戶範圍及券商可動用資金', '完整 W5／Mentor 原生分析輸入'])),
              'missing_sections': [name for name, rows in sections.items()
                                   if all(row['data_state'] == 'NOT_CALCULATED' for row in rows)],
              'analysis_results': {'priced_recorded_holdings_subtotal_twd': _s(subtotal) if valuations else None,
                                   'priced_position_count': len(valuations), 'recorded_position_count': len(positions),
                                   'position_cost_reconciliation': profit,
                                   'existing_approved_target_key': target_key,
                                   'existing_approved_target_version': target['version_no']}}
    if radar:
        engine['approved_report_radar'] = radar
    return {'market': market, 'engine': engine}
