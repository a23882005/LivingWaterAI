"""Normalize the report-only Task and planning inputs before the workbook write."""
from calendar import monthrange
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal, DecimalException, ROUND_FLOOR, ROUND_HALF_UP
import re
from urllib.parse import urlsplit


SCENARIO_COLUMNS = ('期間', '上行情境', '基準情境', '下行情境', '危機情境', '機率加權中心')
TEXT_FIELDS = ('central_notes', 'up_conditions', 'down_conditions', 'institution_intro', 'institution_note')
NUMBER = r'[+-]?\d{1,12}(?:\.\d{1,6})?'
SCENARIO_CELL = re.compile(fr'({NUMBER})\s*%\s*[；;]\s*({NUMBER})\s*%\s*[～~]\s*({NUMBER})\s*%')
PERCENT = re.compile(fr'({NUMBER})\s*%')
INSTITUTION_HORIZON = re.compile(
    r'(?P<year>[1-9]\d{3})(?:年底|年末|年(?P<month_cn>\d{1,2})月(?:(?P<day_cn>\d{1,2})日)?|'
    r'[-/](?P<month_iso>\d{1,2})(?:[-/](?P<day_iso>\d{1,2}))?)\s*(?:點位)?目標')
CENT = Decimal('0.01')


def valuation_classroom():
    """Reference text shared by the workbook and the last report page."""
    return {
        'intro': '持股市值等於股數乘以報價，再按需要折成台幣。基本面估值會比較價格和獲利、資產或現金流。',
        'indicators': [
            ['本益比 P/E', '股價 ÷ 每股盈餘', '對照既有獲利。'],
            ['預估本益比 Forward P/E', '股價 ÷ 未來 12 個月預估每股盈餘', '留意獲利預估是否會修正。'],
            ['股價淨值比 P/B', '股價 ÷ 每股淨值', '搭配金融業與資產型公司的報表。'],
            ['企業價值倍數 EV/EBITDA', '企業價值 ÷ 利息、稅、折舊與攤銷前獲利', '比較同業時先核對口徑。'],
            ['自由現金流殖利率 FCF Yield', '自由現金流 ÷ 市值', '觀察每一元市值對應的自由現金流。'],
        ],
        'example': ('假設兩組股票市值各為 600 億及 400 億，對應預估獲利各為 30 億及 40 億。'
                    '合計市值 1,000 億 ÷ 合計預估獲利 70 億，約 14.3 倍。'
                    '實際比較時，先查發行商採用的獲利期間，以及虧損公司和缺資料的處理方式。'),
        'as_of': '原教材 v1.0.0，2026/09/15。',
        'source_reference': '活水書院｜股票與 ETF 估值完整教學',
        'source_url': 'https://drive.google.com/file/d/1gIc3o4OsjTM7LfKVwmeQqr-ZfpZUo4rz/view',
    }


def _text(value, limit=800):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('MENU14_TASK_TEXT_INVALID')
    return value.strip()


def _moment(value):
    moment = datetime.fromisoformat(_text(value, 60).replace('Z', '+00:00'))
    if moment.utcoffset() is None:
        raise ValueError('MENU14_REPORT_INPUT_TIMEZONE_REQUIRED')
    return moment.astimezone(timezone.utc)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError('MENU14_REPORT_INPUT_NUMBER_REQUIRED')
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError('MENU14_REPORT_INPUT_NUMBER_INVALID')
    return number


def _display_number(value):
    value = re.sub(r'(?<=\d),(?=\d{3}(?:\D|$))', '', str(value).strip())
    if not re.fullmatch(NUMBER, value):
        raise ValueError('MENU14_TASK_NUMBER_INVALID')
    return Decimal(value)


def _table_cells(rows, count, width):
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError('MENU14_TASK_TABLE_LENGTH_INVALID')
    result = []
    for row in rows:
        if not isinstance(row, list) or len(row) != width:
            raise ValueError('MENU14_TASK_TABLE_WIDTH_INVALID')
        result.append([_text(cell if not isinstance(cell, (int, float)) or isinstance(cell, bool)
                             else str(cell), 100) for cell in row])
    return result


def _matched(pattern, value):
    match = pattern.fullmatch(value.translate(str.maketrans({'−': '-', '－': '-', '＋': '+', '％': '%'})))
    if match is None:
        raise ValueError('MENU14_TASK_TABLE_VALUE_INVALID')
    return match


def _validate_scenario_rows(rows):
    for months, row in zip((3, 6, 12), rows, strict=True):
        if not re.fullmatch(fr'{months}\s*個月', row[0]):
            raise ValueError('MENU14_TASK_PERIOD_INVALID')
        probability = weighted = Decimal(0)
        for cell in row[1:-1]:
            weight, low, high = map(Decimal, _matched(SCENARIO_CELL, cell).groups())
            if not 0 <= weight <= 100 or low < -100 or high < low:
                raise ValueError('MENU14_TASK_SCENARIO_BOUNDS_INVALID')
            probability += weight
            weighted += weight * (low + high) / 200
        central = Decimal(_matched(PERCENT, row[-1].removeprefix('約').strip())[1])
        if probability != 100 or weighted.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP) != central:
            raise ValueError('MENU14_TASK_WEIGHT_OR_CENTER_INVALID')


def _validate_institution_table(columns, rows, index_close, index_date):
    if not isinstance(columns, list) or len(columns) != 3 or columns[0] != '機構' or columns[2] != '潛在變動':
        raise ValueError('MENU14_TASK_INSTITUTION_COLUMNS_INVALID')
    horizon = _matched(INSTITUTION_HORIZON, _text(columns[1], 60))
    month = horizon['month_cn'] or horizon['month_iso']
    day = horizon['day_cn'] or horizon['day_iso']
    if month:
        # An unspecified day refers to the end of the stated month.
        year, month = int(horizon['year']), int(month)
        target_date = date(year, month, int(day) if day else monthrange(year, month)[1])
    else:
        target_date = date(int(horizon['year']), 12, 31)
    if target_date < index_date or len({row[0].casefold() for row in rows}) != 5:
        raise ValueError('MENU14_TASK_INSTITUTION_HORIZON_OR_IDENTITY_INVALID')
    for _, target_raw, upside in rows:
        target = _display_number(target_raw)
        change = Decimal(_matched(PERCENT, upside)[1])
        if target <= 0 or ((target / index_close - 1) * 100).quantize(change, rounding=ROUND_HALF_UP) != change:
            raise ValueError('MENU14_TASK_INSTITUTION_TARGET_INVALID')


def verified_sp500_task(record, evaluated):
    """Return a display-ready original Task table, or its explicit issue label."""
    if record is None:
        return None, '本輪未取得已發布的 S&P 500 總經 Task 回件。'
    try:
        if not isinstance(record, dict):
            raise ValueError('MENU14_TASK_RECORD_INVALID')
        published = _moment(record.get('published_at'))
        index_day = date.fromisoformat(_text(record.get('index_date'), 10))
        index_close = _display_number(record.get('index_close'))
        if published > evaluated or index_day > published.date() or index_close <= 0:
            raise ValueError('MENU14_TASK_SOURCE_DATE_OR_BASELINE_INVALID')
        url = _text(record.get('source_url'), 500)
        address = urlsplit(url)
        if (address.scheme != 'https' or address.netloc != 'chatgpt.com'
                or not re.fullmatch(r'/(?:g/[A-Za-z0-9_-]+/)?c/[A-Za-z0-9-]+/?', address.path)):
            raise ValueError('MENU14_TASK_SOURCE_LINK_INVALID')
        columns = record.get('scenario_columns')
        if columns != list(SCENARIO_COLUMNS):
            raise ValueError('MENU14_TASK_SCENARIO_COLUMNS_INVALID')
        scenarios = _table_cells(record.get('scenario_rows'), 3, 6)
        _validate_scenario_rows(scenarios)
        institution_columns = record.get('institution_columns')
        institutions = _table_cells(record.get('institution_rows'), 5, 3)
        _validate_institution_table(institution_columns, institutions, index_close, index_day)
        return {
            'title': _text(record.get('title'), 150), 'published_at': published.isoformat(), 'source_url': url,
            'index_date': index_day.isoformat(), 'index_close': format(index_close, 'f'),
            'scenario_columns': columns.copy(), 'scenario_rows': scenarios,
            'institution_columns': institution_columns.copy(), 'institution_rows': institutions,
            **{field: _text(record.get(field)) for field in TEXT_FIELDS},
        }, None
    except (ValueError, TypeError, OverflowError, DecimalException):
        return None, '本輪 S&P 500 總經 Task 的發布資訊、時間或表格未通過核對。'


def _balanced_cents(amounts, rounded_total):
    floors = [amount.quantize(CENT, rounding=ROUND_FLOOR) for amount in amounts]
    pennies = int((rounded_total - sum(floors, Decimal(0))) / CENT)
    largest_remainders = sorted(range(len(amounts)), key=lambda i: amounts[i] - floors[i], reverse=True)
    for index in largest_remainders[:pennies]:
        floors[index] += CENT
    return floors


def _cash_observation(row, account_keys, duplicate_keys, evaluated):
    if not isinstance(row, dict):
        raise ValueError('MENU14_CASH_ROW_INVALID')
    account = _text(row.get('account_key'), 180)
    currency = _text(row.get('currency'), 3)
    cash_as_of = _moment(row.get('as_of_utc'))
    minor = row.get('reported_cash_minor')
    source = _text(row.get('source_reference'), 600)
    if (account not in account_keys or (account, currency) in duplicate_keys or not re.fullmatch(r'[A-Z]{3}', currency)
            or type(minor) is not int or cash_as_of > evaluated):
        raise ValueError('MENU14_CASH_SCOPE_OR_VALUE_INVALID')
    return currency, Decimal(minor) / 100, cash_as_of.isoformat(), source


def _cash_rate(currency, cash_as_of, rates, evaluated):
    if currency == 'TWD':
        return Decimal(1), cash_as_of, None
    row = rates.get(currency)
    if not isinstance(row, dict) or row.get('verified') is not True:
        raise ValueError('MENU14_CASH_FX_UNVERIFIED')
    rate = _number(row.get('rate'))
    as_of = _moment(row.get('as_of'))
    if rate <= 0 or as_of > evaluated:
        raise ValueError('MENU14_CASH_FX_INVALID')
    return rate, as_of.isoformat(), _text(row.get('source_reference'), 600)


def planning_details(*, cash_reports, account_keys, rates, evaluated, positions, valuations, subtotal, weights):
    """Calculate report-only allocation references, keeping both the cash and FX evidence."""
    if not isinstance(cash_reports, list):
        cash_reports = []
    cash_keys = [(row.get('account_key'), row.get('currency')) for row in cash_reports if isinstance(row, dict)
                 and isinstance(row.get('account_key'), str) and isinstance(row.get('currency'), str)]
    duplicate_keys = {key for key, count in Counter(cash_keys).items() if count > 1}
    observed, valid = [], []
    for row in cash_reports:
        try:
            currency, amount, cash_as_of, source = _cash_observation(row, account_keys, duplicate_keys, evaluated)
            observed.append((currency, amount, source))
            rate, as_of, fx_source = _cash_rate(currency, cash_as_of, rates, evaluated)
            source = '；'.join(ref for ref in (source, fx_source) if ref)
            converted = amount * rate
            converted.quantize(CENT, rounding=ROUND_HALF_UP)
            valid.append((currency, amount, rate, as_of, converted, source))
        except (ValueError, TypeError, OverflowError, DecimalException):
            continue

    cash_values = [row[4] for row in valid]
    exact_cash = sum(cash_values, Decimal(0))
    cash_total = exact_cash.quantize(CENT, rounding=ROUND_HALF_UP)
    priced_total = subtotal.quantize(CENT, rounding=ROUND_HALF_UP)
    total = (subtotal + exact_cash).quantize(CENT, rounding=ROUND_HALF_UP)
    show_plan = priced_total > 0 and total > 0
    # Make the displayed amounts in the cash and target tables reconcile to their totals.
    if valid and show_plan:
        cash_total = total - priced_total
    converted = _balanced_cents(cash_values, cash_total)
    budgets = _balanced_cents([total * weight for weight in weights.values()], total) if show_plan else []
    valued_keys = {(row['account_key'], row['instrument_key']) for row in valuations}
    unpriced = sorted({position.get('ticker') or position['instrument_key'] for position in positions
                       if (position['account_key'], position['instrument_key']) not in valued_keys})
    return {
        'priced_total_twd': format(priced_total, 'f'), 'cash_twd': format(cash_total, 'f'),
        'total_twd': format(total, 'f') if show_plan else None,
        'cash_rows': [[currency, format(amount, 'f'), format(rate, 'f'), as_of,
                       format(rounded, 'f'), source]
                      for (currency, amount, rate, as_of, _, source), rounded in zip(valid, converted, strict=True)],
        'budget_rows': [[symbol, format(weight, 'f'), format(amount, 'f')]
                        for (symbol, weight), amount in zip(weights.items(), budgets)] if show_plan else [],
        'unpriced_symbols': unpriced, 'priced_position_count': len(valuations),
        'cash_unavailable': not valid or len(valid) != len(cash_reports),
    }, observed
