"""Resolve an exact listing against the approved, pinned public benchmark."""
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

_BOOK = json.loads(Path(__file__).with_name("menu01_products.json").read_text(encoding="utf-8"))
_PRODUCTS = {(r["ticker"], r["exchange"], r["currency"]): r for r in _BOOK["rows"]}
_EXCHANGES = {"XTAI": "TWSE", "TAIWAN STOCK EXCHANGE": "TWSE",
              "ROCO": "TPEX", "TAIPEI EXCHANGE": "TPEX", "OTC": "TPEX",
              "ARCX": "NYSE ARCA", "XNAS": "NASDAQ", "XNYS": "NYSE"}


def identity(ticker, exchange, currency):
    ticker = ticker.strip().upper()
    market = venue(exchange.strip().upper())
    currency = currency.strip().upper()
    suffix = {"TWSE": ".TW", "TPEX": ".TWO"}.get(market)
    if currency == "TWD" and suffix and ticker.endswith(suffix):
        base = ticker[:-len(suffix)]
        if re.fullmatch(r"[0-9]{4,6}[A-Z]?", base):
            ticker = base
    return ticker, market, currency


def receipt_holdings(rows):
    """Join alternative spellings only inside this account and receipt."""
    grouped = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("INVALID_HOLDING")
        symbol = str(row.get("ticker", "")).strip().upper()
        key = identity(symbol, str(row.get("exchange", "UNKNOWN")), str(row.get("currency", "")))
        previous = grouped.get(key)
        if previous is None:
            grouped[key] = (row, [symbol])
            continue
        first, symbols = previous
        if symbol in symbols:
            raise ValueError("DUPLICATE_HOLDING")
        for field in ("confirmed_quantity", "reported_market_value"):
            left, right = first.get(field), row.get(field)
            try:
                matches = left is right if left is None or right is None else Decimal(str(left)) == Decimal(str(right))
            except InvalidOperation:
                matches = False
            if not matches:
                raise ValueError("DUPLICATE_HOLDING")
        if bool(first.get("value_is_estimate")) != bool(row.get("value_is_estimate")):
            raise ValueError("DUPLICATE_HOLDING")
        symbols.append(symbol)
    return grouped.values()


def listing(ticker, exchange, currency):
    key = identity(ticker, exchange, currency)
    base = _PRODUCTS.get(key)
    additional = Path(__file__).with_name("menu01_verified_listings.json")
    if additional.exists():
        for fact in json.loads(additional.read_text()):
            if identity(fact["ticker"], fact["exchange"], fact["currency"]) == key:
                if base and (base["form"] != fact["form"] or base["asset_class"] not in ("PENDING",fact["asset_class"])):
                    return {**base,"asset_class":"PENDING","evidence_reference":"CONFLICT:"+fact["evidence_reference"]}
                return fact
    return base


def classification(db, client, key, ticker, exchange, currency):
    """Prefer an established instrument. Only enrich from the same listing."""
    existing = db.execute("SELECT instrument_type FROM portfolio_instrument "
                          "WHERE client_id=? AND instrument_key=?", (client, key)).fetchone()
    entry = listing(ticker, exchange, currency)
    form = existing[0] if existing else (entry["form"] if entry else "UNKNOWN")
    if existing:
        previous = db.execute("""SELECT c.value_text, s.value_text
            FROM portfolio_snapshot_item c JOIN portfolio_snapshot_run r
              ON r.client_id=c.client_id AND r.run_id=c.run_id
            JOIN portfolio_snapshot_item s ON s.client_id=c.client_id AND s.run_id=c.run_id
              AND s.entity_key=c.entity_key AND s.domain_code=c.domain_code
              AND s.field_key='classification_source'
            WHERE c.client_id=? AND c.domain_code='HOLDING' AND c.entity_key=?
              AND c.field_key='asset_class' AND c.value_text IN ('EQUITY','BOND')
            ORDER BY r.as_of_utc DESC, r.version_no DESC LIMIT 1""",(client,key)).fetchone()
        if previous and (entry is None or (entry["form"]==form and entry["asset_class"] in ("PENDING",previous[0]))):
            return form, previous[0], previous[1]
    if entry and form == entry["form"]:
        reference = entry.get("evidence_reference") or f"B:{_BOOK['sha256']}#row={entry['row']}"
        return form, entry["asset_class"], reference
    if entry and entry["form"] != form:
        return form, "PENDING", "CONFLICT:" + key
    if existing and form in ("STOCK", "BOND"):
        return form, ("EQUITY" if form == "STOCK" else "BOND"), "portfolio_instrument:" + key
    return form, "PENDING", "portfolio_instrument:" + key if existing else "PENDING"


def venue(exchange):
    return _EXCHANGES.get(exchange, exchange)


def existing_listings(db, client, ticker, exchange, currency):
    wanted = identity(ticker, exchange, currency)
    base, market, quote = wanted
    spellings = [base]
    if quote == "TWD" and market in {"TWSE", "TPEX"} and re.fullmatch(r"[0-9]{4,6}[A-Z]?", base):
        spellings.append(base + (".TW" if market == "TWSE" else ".TWO"))
    marks = ",".join("?" for _ in spellings)
    candidates = db.execute(f"""SELECT instrument_key, ticker, exchange_code FROM portfolio_instrument
        WHERE client_id=? AND upper(quote_currency)=? AND upper(ticker) IN ({marks})""",
        (client, quote, *spellings))
    return [(key,) for key, symbol, previous in candidates
            if previous and identity(symbol, previous, quote) == wanted]
