"""Real on-demand public news headlines for the four Family members.

News feeds are external information, not investment engine signals.
No background monitoring, broker connection, trading, or DB mutation.
"""
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import re
import xml.etree.ElementTree as ET


def feed(query, *, max_items=10, timeout=8):
    if not isinstance(query,str) or not 1<=len(query)<=220:
        raise ValueError("INVALID_NEWS_QUERY")
    url="https://news.google.com/rss/search?"+urlencode({
        "q":query+" when:3d", "hl":"zh-TW", "gl":"TW", "ceid":"TW:zh-Hant"})
    request=Request(url,headers={
        "User-Agent":"LivingWaterAI-Family-ReadOnly/1.0",
        "Accept":"application/rss+xml,application/xml,text/xml"})
    with urlopen(request,timeout=timeout) as response:
        if response.status!=200:
            raise ValueError("NEWS_SOURCE_UNAVAILABLE")
        xml=response.read(900001)
        if len(xml)>900000:
            raise ValueError("NEWS_TOO_LARGE")
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("UNSAFE_NEWS_XML")
    root=ET.fromstring(xml)
    now=datetime.now(timezone.utc)
    entries=[]
    for node in root.findall("./channel/item"):
        title=(node.findtext("title") or "").strip()
        link=(node.findtext("link") or "").strip()
        pub=node.findtext("pubDate")
        try:
            date=parsedate_to_datetime(pub).astimezone(timezone.utc)
        except (ValueError,TypeError,AttributeError):
            continue
        # Do not present old feed items as current market headlines.
        if not title or not link.startswith("https://") or not now-timedelta(days=3)<=date<=now+timedelta(hours=1):
            continue
        source=node.find("source")
        entries.append({"title":title[:260],"url":link,"published_at_utc":date.isoformat(),
                        "source":((source.text or "").strip() if source is not None else "")[:100]})
        if len(entries)>=max_items:
            break
    return entries


# The exact TWSE listing is confirmed by the exchange and the approved Family
# price mapping. Other numeric listings need an explicit suffix or ledger venue.
_TAIWAN_TICKER = re.compile(r"([0-9]{4,6}[A-Z]?)(?:\.(TW|TWO))?\Z")
_SUFFIX_VENUES = {"TW": "TWSE", "TWO": "TPEX"}
_CONFIRMED_TAIWAN = {"0050": "TWSE"}  # https://www.twse.com.tw/zh/ETFortune/etfInfo/0050
_VENUE_ALIASES = {
    "TWSE": "TWSE", "XTAI": "TWSE", "TAIWANSTOCKEXCHANGE": "TWSE", "臺灣證券交易所": "TWSE",
    "TPEX": "TPEX", "ROCO": "TPEX", "TAIPEIEXCHANGE": "TPEX", "證券櫃檯買賣中心": "TPEX",
}
_UNKNOWN_VALUES = {"", "UNKNOWN", "待查", "未確認", "N/A"}


def _latest_positions(tables):
    latest = {}
    for row in tables.get("portfolio_position", []):
        key = (row.get("account_key"), row.get("instrument_key"))
        asof = row.get("as_of_utc", "")
        if not key[1] or (key in latest and asof <= latest[key].get("as_of_utc", "")):
            continue
        latest[key] = row
    return latest.values()


def _positive_quantity(value):
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return quantity > 0 if quantity.is_finite() else None


def _venue(instrument):
    venue = re.sub(r"\s+", "", str(instrument.get("exchange_code") or "").upper())
    return None if venue in _UNKNOWN_VALUES else _VENUE_ALIASES.get(venue, venue)


def _taiwan_listing(instrument, suffix, known):
    venue = _venue(instrument)
    qualified = _SUFFIX_VENUES.get(suffix)
    currency = str(instrument.get("quote_currency") or "").strip().upper()
    if (qualified and venue and qualified != venue) or (
        (qualified or venue in _SUFFIX_VENUES.values()) and currency not in _UNKNOWN_VALUES | {"TWD"}
    ):
        return None, True
    if not (qualified or venue) and known and currency not in _UNKNOWN_VALUES | {"TWD"}:
        return None, True
    return qualified or venue or known, False


def _holding_state(tables, keys):
    """Use the latest evidence per account even if two keys describe one listing."""
    by_account = {}
    for row in _latest_positions(tables):
        if row["instrument_key"] not in keys:
            continue
        account = row.get("account_key")
        asof = row.get("as_of_utc", "")
        quantity = _positive_quantity(row.get("quantity_decimal"))
        if account not in by_account or asof > by_account[account][0]:
            by_account[account] = (asof, {quantity})
        elif asof == by_account[account][0]:
            by_account[account][1].add(quantity)
    states = [values for _, values in by_account.values()]
    if {True} in states:
        return True
    return None if any(values != {False} for values in states) else False


def holding_match(snapshot, ticker):
    """Return True, False, or None if one listing cannot be established."""
    tables = snapshot.get("tables", {})
    instruments = tables.get("portfolio_instrument", [])
    tw = _TAIWAN_TICKER.fullmatch(ticker)
    if not tw:
        exact = [row for row in instruments if row.get("ticker") == ticker]
        if len({_venue(row) for row in exact if _venue(row)}) > 1:
            return None
        return _holding_state(tables, {row["instrument_key"] for row in exact})

    base, suffix = tw.groups()
    known = _CONFIRMED_TAIWAN.get(base)
    wanted = _SUFFIX_VENUES.get(suffix) if suffix else known
    listings = []
    for row in instruments:
        symbol = _TAIWAN_TICKER.fullmatch(str(row.get("ticker") or ""))
        if symbol and symbol[1] == base:
            venue, conflict = _taiwan_listing(row, symbol[2], known)
            if conflict:
                return None
            listings.append((venue, row["instrument_key"]))
    if not wanted:
        venues = {venue for venue, _ in listings if venue}
        if len(venues) > 1 or (venues and any(venue is None for venue, _ in listings)):
            return None
        wanted = next(iter(venues), None)
    if wanted and any(venue is None for venue, _ in listings):
        return None
    if not listings and not known:
        return None
    return _holding_state(tables, {key for venue, key in listings if venue == wanted})


def selected_holding_ticker(snapshot, ticker):
    if not isinstance(ticker, str):
        raise ValueError("TICKER_NOT_IN_CURRENT_HOLDINGS")
    symbol = ticker.upper()
    state = holding_match(snapshot, symbol)
    if state is None:
        raise ValueError("TICKER_IDENTITY_UNVERIFIED")
    if not state:
        raise ValueError("TICKER_NOT_IN_CURRENT_HOLDINGS")
    return symbol


def holdings_tickers(snapshot, *, limit=8):
    """Latest per-account positions; do not resurrect historical closed holdings."""
    tables = snapshot.get("tables", {})
    instruments = {x.get("instrument_key"): x for x in tables.get("portfolio_instrument", [])}
    tickers = []
    seen_listings = set()
    for row in _latest_positions(tables):
        if _positive_quantity(row.get("quantity_decimal")) is not True:
            continue
        instrument = instruments.get(row["instrument_key"], {})
        ticker = instrument.get("ticker")
        if not isinstance(ticker, str) or not ticker or ticker in tickers:
            continue
        tw = _TAIWAN_TICKER.fullmatch(ticker)
        if tw:
            base, suffix = tw.groups()
            venue, conflict = _taiwan_listing(instrument, suffix, _CONFIRMED_TAIWAN.get(base))
            listing = (base, venue)
            if conflict or listing in seen_listings or holding_match(snapshot, ticker) is False:
                continue
            seen_listings.add(listing)
        tickers.append(ticker)
    return tickers if limit is None else tickers[:limit]


def market_news():
    headlines=feed("台灣 美國 股市 聯準會 經濟 半導體 財經",max_items=10)
    return {"status":"OK" if headlines else "DATA_UNAVAILABLE",
            "as_of_utc":datetime.now(timezone.utc).isoformat(),
            "source":"GOOGLE_NEWS_RSS_PUBLIC",
            "headlines":headlines,"trade_authorization":"NONE"}


def holding_news(snapshot, *, ticker=None):
    if ticker is not None:
        names=[selected_holding_ticker(snapshot, ticker)]
    else:
        names=holdings_tickers(snapshot, limit=None)
    if not names:
        return {"status":"DATA_UNAVAILABLE","code":"CONFIRMED_CURRENT_HOLDINGS_UNAVAILABLE",
                "headlines":[],"trade_authorization":"NONE"}
    headlines=[]
    for name in names:
        for item in feed(name+" stock 股票",max_items=3,timeout=7):
            headlines.append(dict(item,ticker=name))
    return {"status":"OK" if headlines else "DATA_UNAVAILABLE",
            "as_of_utc":datetime.now(timezone.utc).isoformat(),
            "source":"GOOGLE_NEWS_RSS_PUBLIC","tickers_checked":names,
            "headlines":headlines,"trade_authorization":"NONE"}
