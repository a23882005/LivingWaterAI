"""On-demand public adjusted-price archive, independent of all family accounts."""
from bisect import bisect_right
from datetime import date, datetime, time as wall_time, timezone, timedelta
from functools import lru_cache
import argparse
import json
import math
import os
from pathlib import Path
import random
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
from zoneinfo import ZoneInfo

ARCHIVE="家人03_行情.zip"
PROVIDER = "Yahoo Finance via yfinance"
VALU_IDENTITY=json.loads(Path(__file__).with_name("VALU_product_identity.json").read_text(encoding="utf-8"))
AVGV_HISTORY = json.loads(Path(__file__).with_name("avgv_history_source.json").read_text(encoding="utf-8"))
AVGV_OVERNIGHT_FIRST_DAY = date(2026, 12, 7)
AVGV_FIRST_OVERNIGHT_START = AVGV_OVERNIGHT_FIRST_DAY - timedelta(days=1)
AVGV_CALENDAR = AVGV_HISTORY["trading_calendar"]
AVGV_CLOSED_DATES = frozenset(map(date.fromisoformat, AVGV_CALENDAR["closed_dates"]))
AVGV_CALENDAR_FIRST = date.fromisoformat(AVGV_CALENDAR["first_date"])
AVGV_CALENDAR_LAST = date.fromisoformat(AVGV_CALENDAR["verified_through"])
AVGV_BAD_TIME = "AVGV 日線時間格式不符合 Massive 規格"
AVGV_CLOSED = "AVGV 日線落在非交易日"
AVGV_UNVERIFIED_CALENDAR = "AVGV 交易日超出已核交易所日曆"
AVGV_DUPLICATE_DAY = "AVGV 日線交易日重複"
AVGV_NO_TIMESTAMPS = "AVGV 更新缺原始時點，須按交易日重建"
AVGV_MISMATCHED_DATE = "AVGV 行情日期與原始日線時點不符"
AVGV_TRADE_DATE_ERRORS = frozenset((
    AVGV_BAD_TIME, AVGV_CLOSED, AVGV_UNVERIFIED_CALENDAR,
    AVGV_DUPLICATE_DAY, AVGV_NO_TIMESTAMPS, AVGV_MISMATCHED_DATE,
))
US="VT VOO VTI VXUS QQQ SOXX SMH PPH DYNF AVGV CPAI VDC XLV XLI XLF PAWZ ZTS ADBE AVGO GOOG IBKR MDT MSFT NVDA DRAM BRK.B".split()
LISTINGS={s:(s.replace(".","-"),"USD") for s in US}
LISTINGS.update({s:(s+".TW","TWD") for s in ("0050","00956","2454","2330")})
LISTINGS.update({s:(s+".L","USD") for s in ("VWRA","NATO")})
LISTINGS[VALU_IDENTITY["symbol"]]=(VALU_IDENTITY["market_data"]["yahoo_symbol"],VALU_IDENTITY["listing"]["currency"])
LISTINGS["USDTWD"]=("TWD=X","TWD_PER_USD")


@lru_cache(maxsize=1)
def _comparison_calendars():
    data = json.loads(Path(__file__).with_name("family03_exchange_sessions.json").read_text(encoding="utf-8"))
    calendars = {}
    for market, info in data["markets"].items():
        first, last = map(date.fromisoformat, (info["first_date"], info["through_date"]))
        closed = set(info["closed_weekdays"])
        days = (first + timedelta(days=offset) for offset in range((last - first).days + 1))
        sessions = {day.isoformat() for day in days if day.weekday() < 5} - closed
        sessions.update(info["weekend_sessions"])
        calendars[market] = (first.isoformat(), last.isoformat(), sessions)
    return calendars


def _listing_calendar(symbol):
    if symbol in US:
        return "US"
    listing, _ = LISTINGS.get(symbol, ("", ""))
    if listing.endswith(".TW"):
        return "TWSE"
    if listing.endswith(".L"):
        return "LSE"
    return None


def comparison_session_issue(prices):
    """Find missing closes from the adopted series before alignment or FX conversion."""
    first = max(min(points) for _, points in prices.values())
    last = min(max(points) for _, points in prices.values())
    if first > last:
        return None
    missing, unverified = {}, []
    calendars = _comparison_calendars()
    for symbol, (_, points) in sorted(prices.items()):
        schedule = calendars.get(_listing_calendar(symbol))
        if schedule is None:
            unverified.append(symbol)
            continue
        valid_from, valid_through, sessions = schedule
        if first < valid_from or last > valid_through:
            unverified.append(symbol)
        gaps = sorted(day for day in sessions - points.keys() if first <= day <= last)
        if gaps:
            missing[symbol] = gaps
    if missing:
        return {"狀態": "交易日行情待補", "原因": "標的在下列交易日缺收盤價。補齊後再試算六組績效及排名。",
                "缺漏交易日": missing, **({"日曆待核標的": unverified} if unverified else {})}
    if unverified:
        return {"狀態": "交易日待核", "原因": "請核對下列標的掛牌或共同期間的交易日曆，再試算六組。",
                "日曆待核標的": unverified}
    return None


def lookup_symbol(requested):
    """Only map an exact provider listing to its registered product key."""
    if requested in VALU_IDENTITY["active_selection"]["retired_tickers"]:
        return None
    if requested in LISTINGS:
        return requested
    matches = [symbol for symbol, (listing, _) in LISTINGS.items()
               if symbol != "USDTWD" and requested == listing]
    if len(matches) == 1:
        return matches[0]
    if matches or "." in requested:
        return None
    return requested


def unverified_fallback_allowed(symbol):
    ticker=symbol.upper().partition(".")[0]
    return ticker != VALU_IDENTITY["symbol"] and ticker not in VALU_IDENTITY["active_selection"]["retired_tickers"]


def checked(currency, rows):
    vals={}
    previous=""
    for d,value in rows:
        date.fromisoformat(d)
        if (d <= previous or d > date.today().isoformat() or not math.isfinite(value) or value <= 0
                or (currency == "TWD_PER_USD" and isinstance(value, bool))):
            raise ValueError("異常行情日期或價格")
        vals[d]=float(value)
        previous=d
    if len(vals)<2:
        raise ValueError("歷史樣本不足")
    return currency,vals


class AVGVTradeDateError(ValueError):
    pass


def _check_avgv_session(day):
    if not AVGV_CALENDAR_FIRST <= day <= AVGV_CALENDAR_LAST:
        raise AVGVTradeDateError(AVGV_UNVERIFIED_CALENDAR)
    if day.weekday() >= 5 or day in AVGV_CLOSED_DATES:
        raise AVGVTradeDateError(AVGV_CLOSED)


def _massive_trade_date(start_ms):
    """Map Massive's epoch-millisecond daily window start to its trading date."""
    if type(start_ms) is not int or start_ms % 1000:
        raise AVGVTradeDateError(AVGV_BAD_TIME)
    try:
        eastern = datetime.fromtimestamp(start_ms // 1000, ZoneInfo("America/New_York"))
    except (OSError, ValueError, OverflowError) as exc:
        raise AVGVTradeDateError(AVGV_BAD_TIME) from exc
    day = eastern.date()
    # https://massive.com/docs/rest/stocks/overview
    if day >= AVGV_FIRST_OVERNIGHT_START and eastern.time() == wall_time(21):
        day += timedelta(days=1)
    elif day >= AVGV_OVERNIGHT_FIRST_DAY or eastern.time() != wall_time(0):
        raise AVGVTradeDateError(AVGV_BAD_TIME)
    _check_avgv_session(day)
    return day.isoformat()


def _avgv_archive_rows(obj):
    rows = obj["rows"]
    dates = [row[0] for row in rows]
    if len(set(dates)) != len(dates):
        raise AVGVTradeDateError(AVGV_DUPLICATE_DAY)
    starts = obj.get("bar_starts_ms")
    if starts is None:
        # Earlier archives without timestamps remain valid for the old rule.
        for day in map(date.fromisoformat, dates):
            if day >= AVGV_FIRST_OVERNIGHT_START:
                raise AVGVTradeDateError(AVGV_NO_TIMESTAMPS)
            _check_avgv_session(day)
    elif (not isinstance(starts, list) or len(starts) != len(dates)
          or any(_massive_trade_date(t) != day for t, day in zip(starts, dates))):
        raise AVGVTradeDateError(AVGV_MISMATCHED_DATE)
    return checked("USD", rows)


def reader(path):
    @lru_cache(maxsize=64)
    def load(symbol, mtime, with_evidence):
        with ZipFile(path) as z:
            listing=LISTINGS.get(symbol)
            avgv = symbol == "AVGV"
            manifest = (json.loads(z.read("manifest.json")) if avgv and "manifest.json" in z.namelist()
                        else {})
            item = manifest.get("items", {}).get(symbol, {}) if avgv else {}
            if not isinstance(item, dict):
                item = {}
            source = item.get("source", manifest.get("source"))
            evidence = {"source": path.name}
            if isinstance(source, str) and source.strip():
                evidence["declared_source"] = source.strip()
            if not listing or symbol+".json" not in z.namelist():
                if avgv and with_evidence and item.get("error"):
                    reason = item["error"]
                    if not isinstance(reason, str) or reason not in AVGV_TRADE_DATE_ERRORS:
                        reason = "本輪未取得 AVGV 同來源行情"
                    return {**evidence, "error": reason}
                return None
            obj=json.loads(z.read(symbol+".json"))
            if (obj.get("symbol"),obj.get("listing"),obj.get("currency"),obj.get("field"))!=(
                    symbol,*listing,"Adj Close" if symbol!="USDTWD" else "Close"):
                if with_evidence:
                    return {**evidence, "error": "商品掛牌、幣別或價格欄位不符"}
                if avgv or symbol == VALU_IDENTITY["symbol"]:
                    return None
                raise ValueError("行情商品或幣別不符")
            if avgv and source != AVGV_HISTORY["source"]:
                if with_evidence:
                    return {**evidence, "error": "AVGV 還原行情來源不符"}
                return None
            if avgv:
                try:
                    data = _avgv_archive_rows(obj)
                except AVGVTradeDateError as exc:
                    return {**evidence, "error": str(exc)} if with_evidence else None
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                    return {**evidence, "error": "日期、行情或檔案格式未核對"} if with_evidence else None
                if with_evidence:
                    return {**evidence, "series": data,
                            "basis": (*listing, obj["field"], AVGV_HISTORY["source"])}
                return data
            if with_evidence:
                data = checked(listing[1], obj["rows"])
                source = json.loads(z.read("manifest.json")).get("source") if "manifest.json" in z.namelist() else None
                basis = (*listing, obj["field"], source) if source == PROVIDER else None
                if isinstance(source, str) and source.strip():
                    evidence["declared_source"] = source.strip()
                return {**evidence, "series": data, "basis": basis}
            if symbol == VALU_IDENTITY["symbol"]:
                try:
                    return checked(listing[1], obj["rows"])
                except (KeyError, TypeError, ValueError):
                    return None
            return checked(listing[1],obj["rows"])
    def read(symbols, *, with_evidence=False):
        try:
            if not path.is_file():
                return {}
            mtime = path.stat().st_mtime_ns
        except OSError:
            if not with_evidence:
                raise
            return {symbol: {"source": path.name, "error": "行情檔無法讀取"} for symbol in symbols}
        if not with_evidence:
            return {s:v for s in symbols if (v:=load(s, mtime, False))}
        result = {}
        for symbol in symbols:
            try:
                record = load(symbol, mtime, True)
            except (BadZipFile, OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
                reason = "日期、行情或檔案格式未核對"
                if symbol == "USDTWD":
                    if isinstance(exc, (BadZipFile, OSError, EOFError)):
                        reason = "匯率行情檔無法讀取"
                    elif str(exc) in {"異常行情日期或價格", "歷史樣本不足"}:
                        reason = str(exc)
                record = {"source": path.name, "error": reason}
            if record:
                result[symbol] = record
        return result
    return read


def fetch_avgv_market(end):
    """Fetch only the recent overlap and any applicable Massive dividend factors."""
    key = os.environ.get("MASSIVE_API_KEY")
    if not key:
        raise ValueError("Massive 行情未提供")
    old_cutoff = date.fromisoformat(AVGV_HISTORY["last_observation"])
    start = min(end, old_cutoff) - timedelta(days=30)

    def fetch(path, **params):
        request = Request(f"https://api.massive.com{path}?{urlencode(params)}",
                          headers={"Authorization": f"Bearer {key}"})
        with urlopen(request, timeout=12) as response:
            result = json.load(response)
        if result.get("status") not in ("OK", "DELAYED") or result.get("next_url"):
            raise ValueError("Massive 行情讀取未完成")
        return result.get("results", [])

    listing = fetch("/v3/reference/tickers/AVGV", date=end.isoformat())
    bars = fetch(f"/v2/aggs/ticker/AVGV/range/1/day/{start}/{end}", adjusted="true", limit=5000)
    dividends = fetch("/stocks/v1/dividends", ticker="AVGV", limit=100,
                      **{"ex_dividend_date.gte": str(start), "ex_dividend_date.lte": str(end)})
    return {"listing": listing, "bars": bars, "dividends": dividends}


def avgv_quote(market):
    """Use the first later ex-date's cumulative factor, matching the certified AVGV history."""
    identity = market["listing"]
    if (identity.get("ticker"), identity.get("primary_exchange"), identity.get("currency_name", "").upper()) != (
            "AVGV", AVGV_HISTORY["exchange"], AVGV_HISTORY["currency"]):
        raise ValueError("AVGV 掛牌或幣別不符")
    factors = {}
    for item in market["dividends"]:
        day = date.fromisoformat(item["ex_dividend_date"]).isoformat()
        factor = float(item["historical_adjustment_factor"])
        if (item["ticker"], item["currency"]) != ("AVGV", "USD") or not 0 < factor <= 1:
            raise ValueError("AVGV 配息資料未通過核對")
        if factors.setdefault(day, factor) != factor:
            raise ValueError("AVGV 同日配息因子不一致")
    ex_dates = sorted(factors)
    rows, starts, seen = [], [], set()
    for bar in market["bars"]:
        start = bar.get("t")
        day = _massive_trade_date(start)
        if day in seen:
            raise AVGVTradeDateError(AVGV_DUPLICATE_DAY)
        seen.add(day)
        following = bisect_right(ex_dates, day)
        factor = factors[ex_dates[following]] if following < len(ex_dates) else 1
        rows.append((day, float(bar["c"]) * factor))
        starts.append(start)
    checked("USD", rows)
    return {"symbol": "AVGV", "listing": "AVGV", "currency": "USD", "field": "Adj Close",
            "rows": rows, "bar_starts_ms": starts}


def download(out, *, avgv_market=None, avgv_only=False):
    if not avgv_only:
        import yfinance as yf
    # One small batch at a time. Verify reported listing currency independently.
    report={}
    end=datetime.now(timezone.utc).date()
    start=end-timedelta(days=365*10+3)
    symbols=[] if avgv_only else [symbol for symbol in LISTINGS if symbol != "AVGV"]
    try:
        obj = avgv_quote(avgv_market if avgv_market is not None else fetch_avgv_market(end))
    except AVGVTradeDateError as exc:
        obj = None
        report["AVGV"] = {"source": AVGV_HISTORY["source"], "error": str(exc)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        obj = None
        report["AVGV"] = {"source": AVGV_HISTORY["source"], "error": "本輪未取得 AVGV 同來源行情"}
    if obj is None and avgv_only and isinstance(out, (str, os.PathLike)) and Path(out).is_file():
        print(json.dumps(report, ensure_ascii=False))
        raise RuntimeError(report["AVGV"]["error"])
    with ZipFile(out,"w",ZIP_DEFLATED) as z:
        if obj is not None:
            rows = obj["rows"]
            z.writestr("AVGV.json", json.dumps(obj, separators=(",", ":")))
            report["AVGV"] = {"source": AVGV_HISTORY["source"], "rows": len(rows),
                              "start": rows[0][0], "end": rows[-1][0]}
        for j in range(0,len(symbols),4):
            group=symbols[j:j+4]
            tickers=[LISTINGS[s][0] for s in group]
            unresolved=set(group)
            for attempt in range(3):
                try:
                    frame=yf.download([LISTINGS[s][0] for s in sorted(unresolved)],start=start,end=end,
                                      interval="1d",auto_adjust=False,threads=False,group_by="ticker",
                                      progress=False,timeout=12,multi_level_index=True)
                except Exception as exc:
                    for s in unresolved: report[s]=type(exc).__name__
                    frame=None
                for s in sorted(unresolved):
                    code,cur=LISTINGS[s]
                    field="Close" if s=="USDTWD" else "Adj Close"
                    try:
                        if frame is None or code not in frame.columns.get_level_values(0):
                            raise ValueError("無此掛牌行情")
                        fx=s=="USDTWD"
                        ticker=yf.Ticker(code)
                        metadata=ticker.get_history_metadata() or {}
                        if metadata.get("currency")!=("TWD" if fx else cur):
                            raise ValueError("供應商掛牌幣別待核")
                        if s == VALU_IDENTITY["symbol"] and (
                                metadata.get("symbol") != code or not any(
                                    metadata.get(key) in VALU_IDENTITY["listing_aliases"]
                                    for key in ("exchangeName", "fullExchangeName", "exchange"))):
                            raise ValueError("倫敦美元掛牌待核")
                        data=frame[code][field].dropna()
                        series=[(str(d.date()),float(v)) for d,v in data.items()]
                        checked(cur,series)
                        obj=dict(symbol=s,listing=code,currency=cur,field=field,rows=series)
                        z.writestr(s+".json",json.dumps(obj,separators=(",",":")))
                        report[s]=dict(rows=len(series),start=series[0][0],end=series[-1][0])
                        unresolved.remove(s)
                    except Exception as exc:
                        report[s]=str(exc)[:150]
                if not unresolved: break
                if attempt<2: time.sleep(3*2**attempt+random.random())
            time.sleep(1.5+random.random())
        z.writestr("manifest.json",json.dumps({"source":PROVIDER,"generated":end.isoformat(),
                                               "items":report},ensure_ascii=False))
    print(json.dumps(report,ensure_ascii=False))
    if not any(isinstance(v, dict) and "rows" in v for v in report.values()):
        raise RuntimeError("供應端沒有回傳已驗證行情")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",default=ARCHIVE)
    p.add_argument("--avgv-input", type=Path, help="use AVGV listing, bars and dividends from Massive")
    p.add_argument("--avgv-only", action="store_true", help="prepare only the AVGV update")
    args = p.parse_args()
    market = json.loads(args.avgv_input.read_text(encoding="utf-8")) if args.avgv_input else None
    download(Path(args.output), avgv_market=market, avgv_only=args.avgv_only)
