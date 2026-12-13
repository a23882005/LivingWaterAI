"""Build a Menu 12 price input from verified, unadjusted public closing data."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation


def _time(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("行情時間須含時區")
    return dt


def _positive(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return str(number) if number.is_finite() and number > 0 else None


def build(snapshot, market, *, checked_at, approved_listings=None, uncovered_assets=()):
    """The trusted executor provides a fresh market cut and exact listings.

    Keys without an authoritative venue are only matched when the verified
    feed has a single USD/TWD listing and the bare symbol is unambiguous.
    The London lines require the trusted venue or the registered account
    mapping. All evidence remains bound to this authenticated snapshot.
    """
    cutoff = _time(market["as_of_utc"])
    if cutoff > _time(checked_at) or market.get("price_basis") != "UNADJUSTED_SESSION_CLOSE":
        raise ValueError("行情收盤口徑或截止時間不符")
    listing = {"LSEETF": "XLON", "LSE": "XLON", "US": "US",
               "NASDAQ": "US", "NYSE": "US", "ARCA": "US", "BATS": "US",
               "TW": "TWSE"}
    same_symbol = {"NATO", "VALU", "VWRA"}
    lookup = defaultdict(list)
    for row in market["quotes"]:
        if (row.get("source_reference") and _time(row["observed_at"]) <= cutoff
                and _positive(row["amount"]) and row["session_date"] == market["session_dates"].get(row["venue"])):
            lookup[row["ticker"], row["currency"]].append(row)
    prices = {}
    for instrument in snapshot["tables"]["portfolio_instrument"]:
        if instrument.get("identity_state") != "KNOWN":
            continue
        key = instrument["instrument_key"]
        ticker = instrument.get("ticker")
        venue = (approved_listings or {}).get(key) or instrument.get("exchange_code")
        venue = listing.get(venue, venue)
        if not venue and ticker in same_symbol:
            continue
        matches = [row for row in lookup[ticker, instrument.get("quote_currency")]
                   if venue is None or row["venue"] == venue]
        if len(matches) == 1:
            row = matches[0]
            prices[key] = {name: row[name] for name in (
                "amount", "currency", "observed_at", "source_reference")}
    rates, observations = {}, {}
    for currency, row in market["fx_to_twd"].items():
        rate = _positive(row.get("rate"))
        if (rate and row.get("source_reference") and _time(row["observed_at"]) <= cutoff
                and row["session_date"] == market["session_dates"].get("TWD_FX")):
            rates[currency] = rate
            observations[currency] = row
    return {"client_id": snapshot["client_id"], "source_db_sha256": snapshot["source_sha256"],
            "as_of_utc": cutoff.isoformat(), "base_currency": "TWD", "prices": prices,
            "fx": rates, "fx_observations": observations,
            "source_reference": "各掛牌地已完成收盤及央行匯率，逐筆見行情來源",
            "uncovered_assets": list(uncovered_assets)}
