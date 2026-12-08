"""Use reference materials from the already approved W6 mother package."""
import csv
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
from zipfile import ZipFile


W6_ZIP_SHA256 = "b9b8d6eb1718b510f82e41e925f7a9145880caa8d3fe0a2dec4320ada515796e"
MOTHER_SOURCE = "W6 v16 核准母版"
FUND = json.loads(Path(__file__).with_name("VALU_product_identity.json").read_text(encoding="utf-8"))
FUND_LISTING = FUND["listing"]
FUND_TICKERS = {FUND_LISTING["ticker"], *FUND["active_selection"]["retired_tickers"]}
LONDON_VENUES = {alias.casefold() for alias in FUND["listing_aliases"]}
VENUE_BY_SYMBOL = {"NATO": "LSEETF", "VWRA": "LSEETF", FUND["symbol"]: FUND["market_data"]["ibkr"]["exchange"]}


def quote_key(ticker, market, currency):
    if (ticker in FUND_TICKERS and isinstance(market, str)
            and market.strip().casefold() in LONDON_VENUES):
        market = FUND_LISTING["exchange"]
    return ticker, market, currency


def approved_fund_quote(key, row):
    """Keep observed historical listings separate from the active USD listing."""
    if key[0] != FUND_LISTING["ticker"]:
        return True
    if key != (FUND_LISTING["ticker"], FUND_LISTING["exchange"], FUND_LISTING["currency"]):
        return False
    market_data = FUND["market_data"]
    provider = str(row.get("provider") or "").strip().casefold()
    provider_symbol = row.get("provider_symbol")
    if provider_symbol is not None and provider_symbol not in (
            FUND_LISTING["ticker"], market_data["yahoo_symbol"], FUND_LISTING["reuters"]):
        return False
    if provider in ("ib", "ibkr", "ib_london_usd", "interactive brokers") or row.get("contract_id") is not None:
        if str(row.get("contract_id")) != str(market_data["ibkr"]["contract_id"]):
            return False
        venue = row.get("provider_exchange", row.get("market"))
        if quote_key(key[0], venue, key[2]) != key:
            return False
    if provider in ("yahoo", "yahoo_finance", "yfinance") and provider_symbol != market_data["yahoo_symbol"]:
        return False
    return True


def load_w6_resources(path):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != W6_ZIP_SHA256:
        raise ValueError("MENU14_W6_APPROVED_MOTHER_HASH_MISMATCH")
    with ZipFile(BytesIO(raw)) as archive:
        classes_csv = archive.read("data/radar_mapping.csv").decode("utf-8-sig")
        valuation_csv = archive.read("data/10_股票與股票ETF估值與部署建議.csv").decode("utf-8-sig")

    classes = {}
    for row in csv.DictReader(StringIO(classes_csv)):
        symbol, basis = row["代碼"], row["依據"]
        entry = {
            "class_id": row["分類"],
            "tenor": row["天期修正"],
            "source_reference": f"{MOTHER_SOURCE}／資產分類表。{basis}",
        }
        if "暫" in basis or "PM股性映射" in basis:
            entry["status"] = "REFERENCE"
        if symbol in VENUE_BY_SYMBOL:
            entry["market"] = VENUE_BY_SYMBOL[symbol]
        previous = classes.setdefault(symbol, entry)
        if (previous["class_id"], previous["tenor"]) != (entry["class_id"], entry["tenor"]):
            raise ValueError("MENU14_W6_CLASSIFICATION_CONFLICT")

    methods = []
    for row in csv.reader(StringIO(valuation_csv)):
        if len(row) < 8 or not (row[2] == "估值方法" or row[0] == "VALU 商品識別"):
            continue
        label, method, _, as_of, source, _, status, detail = row[:8]
        symbol = detail.removeprefix("內部代碼=") if detail.startswith("內部代碼=") else "VALU"
        methods.append({
            "ticker": symbol,
            "symbol": label,
            "method": method,
            "as_of": as_of,
            "source_reference": source,
            "status": status,
            "market": VENUE_BY_SYMBOL.get(symbol),
        })
    return {"classifications": classes, "valuation_methods": methods}
