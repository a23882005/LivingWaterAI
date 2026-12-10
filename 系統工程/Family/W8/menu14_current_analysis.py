"""Read-only analysis for Arthur's current Menu 14 report from approved W1 facts."""
from collections import defaultdict
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo


CONTRACT = 'Family.W8.ArthurCurrentReportAnalysis.v1'
SCOPE = 'PRICED_RECORDED_SECURITIES_ONLY'
OWNER_PLANNING_SOURCE = 'https://drive.google.com/file/d/1gRt5zFHvWzGLNeDFwf04Ara211iuOr6Z/view'
OWNER_PLANNING_APPROVAL = {
    'recorded_at': '2026-11-17T00:18:36.334Z',
    'currency': 'TWD',
    'additional_cash': '50000',
    'allocation_base_method': 'Existing security market values translated to TWD plus the single confirmed additional cash amount',
    'trade_authorization': 'NONE',
    'source_sha256': '02a5a399ef6914ccc8be4a6ae8827192f72d9bc18426e1cbf5bb2df67dc6c509',
}
TWSE_MARKET_VALUATION = {
    'ticker': '2454', 'market': 'TWSE', 'price_date': '2026-12-04',
    'pe_ratio': '61.93', 'pb_ratio': '13.21', 'dividend_yield_percent': '1.39',
    'source_reference': 'https://www.twse.com.tw/exchangeReport/BWIBBU_d?date=&response=html',
}
MEDIATEK_HISTORY_SOURCES = ['https://stockanalysis.com/quote/tpe/2454/history/',
                           'https://www.investing.com/equities/mediatek-historical-data']
SGOV_ISSUER_SOURCE = 'https://www.ishares.com/us/products/314116/ishares-0-3-month-treasury-bond-etf'
VT_PRICE_SOURCES = ['https://stockanalysis.com/etf/vt/history/', 'https://finance.yahoo.com/quote/VT/history/?p=VT']
W8 = Path(__file__).resolve().parent
W5 = W8.parent / 'W5'


def _load(name):
    spec = importlib.util.spec_from_file_location('arthur_menu14_' + name, W8 / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _moment(value):
    if not isinstance(value, str):
        raise ValueError('AR14_TIME_REQUIRED')
    try:
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('AR14_TIME_INVALID') from None
    if moment.utcoffset() is None:
        raise ValueError('AR14_TIMEZONE_REQUIRED')
    return moment.astimezone(timezone.utc)


def _number(value):
    if isinstance(value, bool) or value is None:
        raise ValueError('AR14_NUMBER_REQUIRED')
    try:
        number = Decimal(str(value))
    except (ValueError, InvalidOperation):
        raise ValueError('AR14_NUMBER_INVALID') from None
    if not number.is_finite():
        raise ValueError('AR14_NUMBER_INVALID')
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
    """Bind the same trusted request to the official Arthur snapshot bytes."""
    if (not isinstance(expected_client_id, str) or not re.fullmatch('fam_[0-9a-f]{32}', expected_client_id)
            or not isinstance(snapshot, dict) or snapshot.get('schema_version') != 'Family.W5.W1Snapshot.v1'
            or snapshot.get('client_id') != expected_client_id
            or snapshot.get('data_provenance') != 'SOURCE_BACKED'
            or snapshot.get('trade_authorization') != 'NONE'
            or not re.fullmatch('[0-9a-f]{64}', str(snapshot.get('source_sha256', '')))
            or not isinstance(snapshot.get('tables'), dict)
            or snapshot.get('payload_digest') != _digest(snapshot['tables'])):
        raise PermissionError('AR14_VERIFIED_ARTHUR_SNAPSHOT_REQUIRED')
    if (not isinstance(observations, dict) or observations.get('client_id') != expected_client_id
            or observations.get('source_db_sha256') != snapshot['source_sha256']
            or observations.get('trade_authorization', 'NONE') != 'NONE'):
        raise PermissionError('AR14_OBSERVATION_BINDING_MISMATCH')
    return _moment(observations.get('evaluation_at'))


def _quotes(observations, instruments, evaluated):
    rows = observations.get('quotes', [])
    if not isinstance(rows, list):
        raise ValueError('AR14_QUOTE_ROWS_REQUIRED')
    by_key = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('AR14_QUOTE_ROW_INVALID')
        key = (row.get('ticker'), row.get('market'), row.get('currency'))
        if key not in instruments:
            raise PermissionError('AR14_QUOTE_SECURITY_OR_CURRENCY_MISMATCH')
        if key in by_key:
            raise ValueError('AR14_AMBIGUOUS_QUOTE')
        if row.get('verified') is not True or not _reference(row.get('source_reference')):
            continue
        if _moment(row.get('observed_at')) > evaluated:
            raise ValueError('AR14_FUTURE_QUOTE')
        if _number(row.get('price')) <= 0:
            raise ValueError('AR14_NONPOSITIVE_QUOTE')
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
        raise ValueError('AR14_FX_SOURCE_INVALID')
    return dict(state='KNOWN', from_currency=currency, to_currency='TWD',
                value=row['rate'], as_of=row['as_of'], source_reference=row['source_reference'])


def _valuations(source, tables, quotes, instruments, rates, evaluated):
    # Call the same exact arithmetic and currency conversion as W5, while
    # keeping the scope of the stored account and the quote date explicit.
    if str(W5) not in sys.path:
        sys.path.insert(0, str(W5))
    from valuation import value_position

    valuations, profit, missing = [], [], []
    records = {(r['account_key'], r['instrument_key'], r['as_of_utc']): r
               for r in tables.get('portfolio_position', [])}
    for position in source['actual_position_records']:
        key = position['instrument_key']
        account = position['account_key']
        ticker, market, currency = instruments[key]
        quote = quotes.get((ticker, market, currency))
        if quote is None:
            missing.append(f'已核對收盤價（{ticker}）')
            continue
        observed = quote['observed_at']
        reference = position.get('source_reference')
        if not _reference(reference) or _moment(position['as_of_utc']) > _moment(observed):
            missing.append(f'收盤日有效持股紀錄（{ticker}）')
            continue
        fx = _fx(quote, rates, evaluated)
        if currency != 'TWD' and fx is None:
            missing.append(f'轉換新臺幣匯率（{ticker}）')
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
                               price_currency=currency, price_observed_at=observed))
        cost = records[account, key, position['as_of_utc']]
        basis = cost.get('cost_basis_total_decimal')
        if (cost.get('cost_state') == 'KNOWN' and cost.get('cost_currency') == 'TWD'
                and basis is not None and _reference(cost.get('cost_source_reference')) and _number(basis) > 0):
            basis = _number(basis)
            difference = _number(value['value']) - basis
            profit.append(dict(ticker=ticker, cost_twd=_s(basis), pnl_twd=_s(difference),
                               pnl_fraction=_s(difference / basis), price_observed_at=observed,
                               source_reference=cost['cost_source_reference'],
                               quote_reference=quote['source_reference']))
        elif _number(position['quantity']) > 0:
            missing.append(f'確認成本與未實現損益（{ticker}）')
    return valuations, profit, missing


def _macro_sections(observations, evaluated):
    cards, findings = [], []
    envelope = observations.get('macro')
    if envelope is not None:
        if not isinstance(envelope, dict):
            raise ValueError('AR14_MACRO_ENVELOPE_INVALID')
        feed = envelope.get('payload', {})
        if (not isinstance(feed, dict) or feed.get('schema') != 'V70.3/family-macro-feed-v3'
                or envelope.get('digest') != _digest(feed)
                or envelope.get('data_provenance') != 'SOURCE_BACKED'
                or _moment(feed.get('asOf')) > evaluated):
            raise ValueError('AR14_MACRO_ENVELOPE_INVALID')
        for key, label in (('m01', '美國 10 年與 2 年公債殖利率差'),
                           ('m02', '高收益債利差'), ('m12', 'MOVE 公債波動指數')):
            row = feed.get('indicators', {}).get(key)
            if (not isinstance(row, dict) or row.get('status') != 'OK'
                    or not _reference(row.get('source')) or row.get('value') is None):
                continue
            if date.fromisoformat(row['dataDate']) > _moment(feed['asOf']).date():
                raise ValueError('AR14_FUTURE_MACRO_OBSERVATION')
            if row.get('lastVerifiedAt') and _moment(row['lastVerifiedAt']) > evaluated:
                raise ValueError('AR14_FUTURE_MACRO_VERIFICATION')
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
            raise PermissionError('AR14_V70_BINDING_MISMATCH')
        values = v70.get('tactical_percentages', {})
        weights = {key: _number(values.get(key)) for key in ('stock', 'bond', 'dry_powder')}
        if any(w < 0 or w > 100 for w in weights.values()) or abs(sum(weights.values()) - 100) > Decimal('0.05'):
            raise ValueError('AR14_V70_ALLOCATION_INVALID')
        cards.append(_card('原 V70 同輪戰術比例', f"股票 {_s(weights['stock'])}%，債券 {_s(weights['bond'])}%，"
                           f"預備資金 {_s(weights['dry_powder'])}%。保留比例口徑，投入金額尚待帳戶資料。",
                           envelope['source_path']))
    else:
        findings.append('V70 同輪正式戰術比例')
    return cards, findings


def _owner_planning_reference(approval, source, valuations, subtotal, weights, evaluated):
    # This specific owner authorization covers a planning baseline, never
    # settled cash, an account-wide valuation or Menu 04 deployment.
    if (approval != OWNER_PLANNING_APPROVAL or _moment(approval['recorded_at']) > evaluated
            or subtotal <= 0 or len(valuations) != len(source['actual_position_records'])
            or sum(weights.values()) != 1 or any(weight < 0 for weight in weights.values())):
        return None
    approved_cash = Decimal(approval['additional_cash'])
    matching_cash = [row for row in source['current_cash_by_account_currency']
                     if row['currency'] == approval['currency']
                     and row.get('reported_cash_minor') is not None
                     and _number(row['reported_cash_minor']) == approved_cash * 100
                     and _reference(row.get('source_reference'))
                     and _moment(row['as_of_utc']) <= evaluated]
    if len(matching_cash) != 1:
        return None
    baseline = subtotal + approved_cash
    return {
        'priced_holdings_twd': _s(subtotal),
        'single_approved_cash_twd': _s(approved_cash),
        'planning_reference_twd': _s(baseline),
        'target_reference_twd': {ticker: _s(baseline * weight) for ticker, weight in sorted(weights.items())},
    }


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


def build_arthur_current_report_inputs(snapshot, observations, *, expected_client_id):
    """Compute current, non-executable analysis without manufacturing a W2 record.

    ``observations`` comes from the trusted Menu 14 producer, never menu text.
    The legacy canonical W5 path has its own independent inputs and approval.
    """
    evaluated = _verify(snapshot, observations, expected_client_id)
    source = _load('formal_report_source').build_report_source(
        snapshot, account='AR', expected_client_id=expected_client_id)
    tables = snapshot['tables']
    targets = [row for row in source['current_confirmed_target_details'] if row['target_key'] == 'LONG_TERM']
    if (len(targets) != 1 or not _reference(targets[0].get('confirmation_source_reference'))
            or _moment(targets[0].get('confirmed_at_utc')) > evaluated):
        raise ValueError('AR14_ACTIVE_CONFIRMED_TARGET_REQUIRED')
    target = targets[0]
    target_reference = target['confirmation_source_reference']
    relevant_keys = {r['instrument_key'] for r in target['allocations'] + source['actual_position_records']}
    instruments = {r['instrument_key']: (r.get('ticker'), r.get('exchange_code'), r.get('quote_currency'))
                   for r in tables.get('portfolio_instrument', []) if r['instrument_key'] in relevant_keys
                   and r.get('identity_state') == 'KNOWN'}
    if set(instruments) != relevant_keys:
        raise ValueError('AR14_EXACT_RECORDED_SECURITY_REQUIRED')
    quotes = _quotes(observations, set(instruments.values()), evaluated)
    rates = observations.get('fx_to_twd', {})
    if not isinstance(rates, dict):
        raise ValueError('AR14_FX_MAP_REQUIRED')
    valuations, profit, missing = _valuations(source, tables, quotes, instruments, rates, evaluated)
    binding = dict(client_id=expected_client_id, source_db_sha256=snapshot['source_sha256'],
                   run_id='ar-menu14-' + _digest([source['digest'], observations])[:28])
    valuation_time = max((v['price_observed_at'] for v in valuations), key=_moment,
                         default=None)
    market = {**binding, 'data_provenance': 'SOURCE_BACKED', 'verified': bool(valuations),
              'market_as_of': valuation_time or observations['evaluation_at'],
              'market_as_of_kind': 'VERIFIED_QUOTE_TIME' if valuation_time else 'NO_VERIFIED_QUOTE',
              'confirmed_target_key': target['target_key'], 'position_values_twd': valuations,
              'included_cash_accounts': [], 'fx_to_twd': rates}
    current = defaultdict(Decimal)
    for row in valuations:
        current[row['ticker']] += _number(row['market_value_twd'])
    subtotal = sum(current.values(), Decimal(0))
    weights = {row['ticker']: Decimal(row['weight_units']) / 1_000_000 for row in target['allocations']}
    if len(weights) != len(target['allocations']):
        raise ValueError('AR14_TARGET_SYMBOL_AMBIGUOUS')
    actual = [{'代碼': ticker, '權重': _s(value / subtotal)} for ticker, value in current.items() if value > 0]
    target_rows = [{'代碼': ticker, '權重': _s(weight)} for ticker, weight in weights.items()]
    classes = observations.get('classifications', {})
    if not isinstance(classes, dict):
        raise ValueError('AR14_CLASSIFICATIONS_INVALID')
    supported_classes = {ticker: row for ticker, row in classes.items()
                         if isinstance(row, dict) and _reference(row.get('source_reference'))}
    radar = None
    needed = set(weights) | {row['代碼'] for row in actual}
    if actual and len(valuations) == len(source['actual_position_records']) and needed <= supported_classes.keys():
        class_reference = '；'.join(sorted({supported_classes[x]['source_reference'] for x in needed}))
        radar = _load('w6_report_radar').build_report_radar(actual, target_rows, {
            **binding, 'report_asset_classifications': {**binding, 'assets': supported_classes,
                'data_provenance': 'SOURCE_BACKED', 'source_reference': class_reference}})
    else:
        missing.append('全部持有與目標標的的 W6 攻防分類')
    macro, macro_missing = _macro_sections(observations, evaluated)
    gap = {}
    if subtotal > 0:
        for ticker, amount in sorted(current.items()):
            weight = amount / subtotal
            goal = weights.get(ticker, Decimal(0))
            gap[ticker] = dict(actual_weight=_s(weight), target_weight=_s(goal),
                               gap_percentage_points=_s((weight - goal) * 100))
    comparison = [_card('已估紀錄持倉集中度',
        f'{ticker} 占已估持股小計 {_percent(_number(row["actual_weight"]))}，'
        f'核准目標 {_percent(_number(row["target_weight"]))}，'
        f'相差 {_number(row["gap_percentage_points"]):+.2f} 個百分點。比較範圍僅及已估持股。',
        f'Arthur 正式帳本；{target_reference}') for ticker, row in gap.items()]
    holdings_cards = [_card(f'{row["ticker"]} 持股估值',
        f'{_moment(row["price_observed_at"]).date()} 收盤 {row["price_currency"]} {row["price"]}；'
        f'帳本持股依原 W5 估值公式折合新臺幣 {_money(_number(row["market_value_twd"]))}。',
        row['source_reference']) for row in valuations]
    holdings_cards.extend(_card(f'{row["ticker"]} 帳列未實現損益',
        f'帳列成本新臺幣 {_money(_number(row["cost_twd"]))}；同筆持股未實現損益新臺幣 '
        f'{_money(_number(row["pnl_twd"]))}（{_percent(_number(row["pnl_fraction"]))}，未扣交易費）。',
        f'{row["source_reference"]}；{row["quote_reference"]}') for row in profit)
    twse_valuation = observations.get('twse_market_valuation')
    twse_quote = quotes.get(('2454', 'TWSE', 'TWD'))
    if (twse_valuation == TWSE_MARKET_VALUATION and twse_quote
            and _moment(twse_quote['observed_at']).astimezone(ZoneInfo('Asia/Taipei')).date().isoformat()
                == twse_valuation['price_date']
            and any(row['ticker'] == '2454' for row in valuations)):
        holdings_cards.append(_card('2454 證交所估值',
            f"{twse_valuation['price_date']} 本益比 {twse_valuation['pe_ratio']} 倍、"
            f"股價淨值比 {twse_valuation['pb_ratio']} 倍、殖利率 {twse_valuation['dividend_yield_percent']}%。",
            twse_valuation['source_reference'], state='OBSERVED'))
    bond_targets = {ticker: weights[ticker] for ticker in weights if ticker in supported_classes
                    and str(supported_classes[ticker].get('class_id', '')).startswith('B')}
    bond = [_card(f'{ticker} 已核准債券目標', f'目標比例 {_percent(weight)}。現行帳本與目標配置分開列示。',
                  f'{target_reference}；{supported_classes[ticker]["source_reference"]}')
            for ticker, weight in bond_targets.items()]
    detail = observations.get('arthur_market_detail')
    if isinstance(detail, dict):
        mediatek = _mediatek_history_card(detail.get('mediatek_closes'), twse_quote, valuations)
        if mediatek:
            holdings_cards.append(mediatek)
        if 'SGOV' in bond_targets:
            sgov = _sgov_issuer_card(detail.get('sgov'), evaluated)
            if sgov:
                bond.append(sgov)
        if 'VT' in weights:
            vt = _vt_close_card(detail.get('vt'), evaluated)
            if vt:
                holdings_cards.append(vt)
    if not bond:
        bond.append(_unavailable('債券分類', '缺可核對的債券分類，保留已核准目標比例。', target_reference))
    cash = [_card('帳列申報現金', f"{row['currency']} {_money(_number(row['reported_cash_minor']) / 100)}，"
                 '依正式帳本分開列示，當期可動用券商餘額仍待核對。', row['source_reference'], state='OBSERVED')
            for row in source['current_cash_by_account_currency'] if row.get('reported_cash_minor') is not None
            and _reference(row.get('source_reference')) and _moment(row['as_of_utc']) <= evaluated]
    planning = _owner_planning_reference(observations.get('owner_planning_approval'), source,
                                         valuations, subtotal, weights, evaluated)
    if planning:
        target_amounts = '、'.join(f'{ticker} {_money(_number(amount))} 元'
                                  for ticker, amount in planning['target_reference_twd'].items())
        cash.extend([
            _card('已核准配置規劃參考',
                  f'新臺幣 {_money(_number(planning["planning_reference_twd"]))} 元，'
                  f'由已估帳本持股 {_money(subtotal)} 元加 11/17 核准的同一筆現金 '
                  f'{_money(_number(planning["single_approved_cash_twd"]))} 元，計入一次。'
                  '金額僅供規劃，整戶資產及券商可用餘額另行核對。', OWNER_PLANNING_SOURCE),
            _card('依核准比例的規劃參考金額', target_amounts + '。原 04 正式投入金額另列。',
                  f'{OWNER_PLANNING_SOURCE}；{target_reference}'),
        ])
    unavailable = {
        'market': _unavailable('本輪可驗市場觀測', '缺附同輪原件的市場觀測，未評定市場情境。', '本輪來源紀錄'),
        'valuation': _unavailable('持有標的估值', '缺正式同輪價格或換匯來源。', '本輪行情核對紀錄'),
        'risks': _unavailable('持股集中度', '缺已估持股市值分母。', 'Arthur 正式帳本及本輪行情'),
    }
    sections = {
        'bond': bond,
        'market': macro or [unavailable['market']],
        'radar': [_card('比較口徑', '攻防評等沿用 W6 既有六情境規則。現況範圍為已估的帳列持股。' if radar else
                        '尚缺足夠已驗資產分類或持股估值，攻防評等暫留未計算。',
                        radar['source_reference'] if radar else '本輪行情與 W6 評等來源')],
        'valuation': holdings_cards or [unavailable['valuation']],
        'actions': cash + [_unavailable('投入金額與時程', '待核對券商可用資金與 04 正式資料，保留已核准配置。',
                                         'Arthur 正式帳本及核准目標')],
        'risks': comparison or [unavailable['risks']],
        'education': [_card('比例、金額與帳戶範圍', '已估持股集中度以本次可估持股小計為分母；'
                            '核准目標比例仍用原版。兩種比例的帳戶涵蓋範圍分開說明。', '本次報告計算基礎')],
        'institutions': macro[:3] or [unavailable['market']],
    }
    missing_sections = [name for name, rows in sections.items()
                        if all(row['data_state'] == 'NOT_CALCULATED' for row in rows)]
    if radar is None:
        sections['radar'][0]['data_state'] = 'NOT_CALCULATED'
        missing_sections.append('radar')
    engine = {**binding, 'schema_version': CONTRACT, 'analysis_contract': CONTRACT,
              'status': 'PARTIAL', 'data_provenance': 'SOURCE_BACKED', 'trade_authorization': 'NONE',
              'trade_action': 'NO_TRADE', 'evaluation_at': observations['evaluation_at'],
              'comparison_basis': SCOPE, 'approved_w6_section_content': sections,
              'missing_inputs': list(dict.fromkeys(missing + macro_missing + [
                  '完整投資帳戶範圍及券商可動用資金', '04 正式投入金額與執行資料', '完整 W5／Mentor 原生分析輸入'])),
              'missing_sections': missing_sections,
              'analysis_results': {'priced_recorded_holdings_subtotal_twd': _s(subtotal) if subtotal > 0 else None,
                                   'priced_position_count': len(valuations), 'recorded_position_count': len(source['actual_position_records']),
                                   'position_cost_reconciliation': profit, 'recorded_holdings_weight_comparison': gap,
                                   'existing_approved_target_key': target['target_key'], 'existing_approved_target_version': target['version_no']}}
    if planning:
        engine['analysis_results']['owner_planning_reference'] = planning
    if radar:
        engine['approved_report_radar'] = radar
    return {'market': market, 'engine': engine}
