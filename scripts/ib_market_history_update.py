"""LivingWaterAI market history: batched, throttled, incremental, fail-safe.
Universe files: config/ib_global_symbols.txt or config/ib_taiwan_symbols.txt.
Only listed symbols are fetched. This is market data, not a direct IBKR account export.
"""
import argparse,csv,io,json,random,time,datetime as dt
from hashlib import sha256
from math import isfinite
from pathlib import Path

ROOT=Path("data/market_history")
REQUIRED=["Open","High","Low","Close","Volume"]
VALU_SYMBOL = "VALU.L"
RETIRED_LONDON_SYMBOLS = {"VALL", "VALL.L"}
# Do not fetch the explicitly removed Canadian mining symbol, even from stale lists.
REMOVED_MARKET_SYMBOLS = {"NATO.CN"}
RETIRED_MARKET_SYMBOLS = RETIRED_LONDON_SYMBOLS | REMOVED_MARKET_SYMBOLS
VALU_LISTING = {"symbol": VALU_SYMBOL, "market": "XLON", "currency": "USD"}
LONDON_MARKET_NAMES = {"LSE", "XLON", "LONDONSTOCKEXCHANGE"}

def symbols(path):
    ordered = dict.fromkeys(
        line.partition("#")[0].strip()
        for line in Path(path).read_text(encoding="utf-8").splitlines()
    )
    return [symbol for symbol in ordered if symbol and symbol.upper() not in RETIRED_MARKET_SYMBOLS]


def verified_valu_csv(path, item):
    if item.get("listing") != VALU_LISTING:
        return False
    try:
        return sha256(path.read_bytes()).hexdigest() == item.get("csv_sha256")
    except OSError:
        return False


# Yahoo exchange codes for equity daily bars. Calendar aliases follow the
# corresponding regular equity session. CSE-listed Canadian equities use the
# Canadian equity holiday/early-close schedule and a post-close EOP buffer.
VENUES = {
    "NYQ": ("XNYS", "America/New_York", 0), "PCX": ("ARCX", "America/New_York", 0),
    "ASE": ("XASE", "America/New_York", 0), "BTS": ("BATS", "America/New_York", 0),
    **dict.fromkeys(("NMS", "NGM", "NCM"), ("NASDAQ", "America/New_York", 0)),
    "LSE": ("XLON", "Europe/London", 20), "TAI": ("XTAI", "Asia/Taipei", 3),
    "TWO": ("XTAI", "Asia/Taipei", 3), "CNQ": ("XTSE", "America/Toronto", 30),
}


# Yahoo Finance exchanges and data delays (SLN2310): London and Taiwan
# publish on a 20-minute delay. Allow that lag even if quote metadata says 0.
def source_delay(venue, reported=None):
    minimum = 20 if venue in {"LSE", "TAI", "TWO"} else 0
    if reported is None:
        return minimum
    if not isinstance(reported, (int, float)) or not isfinite(reported) or reported < 0:
        raise ValueError("Unverified source delay")
    return max(minimum, reported)


def provider_session(symbol):
    import yfinance as yf

    meta = yf.Ticker(symbol).get_history_metadata() or {}
    venue = meta.get("exchangeName")
    if (meta.get("symbol") != symbol or venue not in VENUES
            or meta.get("exchangeTimezoneName") != VENUES[venue][1]):
        raise ValueError(f"{symbol}: exchange or time zone unverified")
    if symbol == VALU_SYMBOL:
        markets = {"".join(meta[field].upper().split())
                   for field in ("exchangeName", "fullExchangeName") if meta.get(field)}
        if meta.get("currency") != "USD" or not markets.issubset(LONDON_MARKET_NAMES):
            raise ValueError("VALU.L listing unverified: expected exact London USD line")
    return venue, source_delay(venue, meta.get("exchangeDataDelayedBy"))


def completed_window(venue, instant):
    import exchange_calendars as xcals
    import pandas as pd

    name, zone, minutes = VENUES[venue]
    instant = pd.Timestamp(instant)
    if instant.tzinfo is None:
        raise ValueError("Observation timestamp requires a time zone")
    calendar = xcals.get_calendar(name)
    local_day = instant.tz_convert(zone).date()
    session = calendar.date_to_session(local_day, direction="previous")
    # LSE ETP auctions can uncross as late as 16:49, TWSE can delay until
    # 13:33. Apply the same offset to the calendar's special close times.
    delay = pd.Timedelta(minutes=minutes)
    if instant < calendar.session_close(session) + delay:
        session = calendar.previous_session(session)
    expires = calendar.session_close(calendar.next_session(session)) + delay
    return calendar, session, expires


def update_symbol(symbol, dest, incoming, old, prior, now, source_error):
    import pandas as pd

    try:
        venue, delay = provider_session(symbol)
    except Exception as exc:
        # A prior identity is sufficient only to inspect an existing cache.
        venue = prior.get("exchange_code")
        # These two exact London lines predate exchange receipts; VALU cache
        # is independently gated by its existing USD listing and SHA-256.
        if not venue and symbol in (VALU_SYMBOL, "VWRA.L"):
            venue = "LSE"
        incoming = pd.DataFrame()
        source_error = f"exchange verification pending: {exc}"
        if venue not in VENUES:
            return {"status": "STALE" if dest.exists() else "MISSING", "error": source_error,
                    "last_verified_utc": prior.get("last_verified_utc")}

    calendar, expected, expires = completed_window(venue, now)
    item = {"exchange_code": venue, "expected_session": str(expected.date()),
            "next_close_utc": expires.isoformat()}
    old_count = 0 if old is None else len(old)
    if old_count:
        # Re-evaluate legacy cache at the time it was fetched. Time passing
        # cannot turn an intraday observation into a completed daily bar.
        try:
            captured_at = pd.Timestamp(prior["last_verified_utc"])
            if pd.isna(captured_at):
                raise ValueError("Missing cache capture time")
            _, captured, _ = completed_window(venue, captured_at - pd.Timedelta(minutes=source_delay(venue)))
            old = old.loc[old.index <= min(captured, expected)]
        except (KeyError, ValueError, TypeError):
            if incoming.empty:
                return {**item, "status": "STALE", "error": "cache capture time unverified"}
            old = old.iloc[:0]
    if not incoming.empty:
        incoming = incoming.copy()
        dates = pd.to_datetime(incoming.index)
        if dates.tz is not None:
            dates = dates.tz_convert(VENUES[venue][1]).tz_localize(None)
        incoming.index = dates.normalize()
        _, source_cutoff, _ = completed_window(venue, pd.Timestamp(now) - pd.Timedelta(minutes=delay))
        incoming = incoming.loc[incoming.index <= source_cutoff].dropna(subset=["Close"])
        # Only real exchange sessions may enter a dated cache.
        if not incoming.empty:
            import exchange_calendars as xcals
            history_calendar = xcals.get_calendar(
                VENUES[venue][0], start=min(incoming.index.min(), expected - pd.Timedelta(days=10)),
                end=expected + pd.Timedelta(days=10),
            )
            incoming = incoming.loc[incoming.index.isin(history_calendar.sessions)]
        if not valid(incoming) or not all(isfinite(v) and v > 0 for v in incoming["Close"]):
            incoming = incoming.iloc[:0]

    if incoming.empty:
        combined = old
    elif old is None or old.empty:
        combined = incoming
    else:
        combined = pd.concat([old, incoming])
    if combined is None or combined.empty:
        if old_count and old.empty:
            old.to_csv(dest)
        return {**item, "status": "MISSING", "error": source_error or "no verified completed bars"}
    combined = combined.loc[~combined.index.duplicated(keep="last")].sort_index()
    if not valid(combined):
        return {**item, "status": "STALE", "error": "invalid cached or downloaded bars"}
    if not incoming.empty or len(old) != old_count:
        combined.to_csv(dest)
    latest = combined.index[-1]
    fresh = not incoming.empty and incoming.index.max() == expected and latest == expected
    item.update(status="OK" if fresh else "STALE", latest_observation=str(latest.date()),
                rows=len(combined), last_verified_utc=now if not incoming.empty else prior.get("last_verified_utc"),
                csv_sha256=sha256(dest.read_bytes()).hexdigest())
    if latest > calendar.first_session and calendar.is_session(latest):
        item["previous_session"] = str(calendar.previous_session(latest).date())
    if symbol == VALU_SYMBOL:
        item["listing"] = VALU_LISTING
    if not fresh:
        item["error"] = source_error or "awaiting completed source bar"
    return item


def valid(frame):
    if frame is None or frame.empty or any(c not in frame for c in REQUIRED): return False
    a=frame[REQUIRED].copy()
    if a[["Open","High","Low","Close"]].isna().all(axis=1).any(): return False
    if (a["High"] < a["Low"]).any() or (a["Close"] <= 0).any(): return False
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates: return False
    return True
def get_batch(batch, start, tries=3):
    import yfinance as yf

    for attempt in range(tries):
        try:
            data=yf.download(batch,start=start,auto_adjust=False,actions=True,progress=False,threads=False,group_by="ticker",timeout=25)
            if data is not None and not data.empty: return data,None
            err="empty response"
        except Exception as exc:
            err=f"{type(exc).__name__}: {str(exc)[:120]}"
        if attempt<tries-1: time.sleep(min(18,2**attempt*3)+random.random()*2)
    return None,err
def one(data,sym,n):
    import pandas as pd

    if n==1 and not isinstance(data.columns,pd.MultiIndex): return data
    if isinstance(data.columns,pd.MultiIndex):
        if sym in data.columns.get_level_values(0): return data[sym]
        if sym in data.columns.get_level_values(1): return data.xs(sym,axis=1,level=1)
    return pd.DataFrame()
def run(region, batch_size, now=None):
    import pandas as pd

    config=Path("config")/f"ib_{region}_symbols.txt"
    names=symbols(config); out=ROOT/region;out.mkdir(parents=True,exist_ok=True)
    for symbol in REMOVED_MARKET_SYMBOLS:
        # Drop a stale cache from a reused checkout; no other symbol is affected.
        (out / f"{symbol}.csv").unlink(missing_ok=True)
    prior=out/"manifest.json"
    previous=json.loads(prior.read_text(encoding="utf-8")) if prior.exists() else {}
    prior_items = previous.get("items", {})
    trusted_valu_cache = verified_valu_csv(out / f"{VALU_SYMBOL}.csv", prior_items.get(VALU_SYMBOL, {}))
    report={"region":region,"generated_utc":(now or dt.datetime.now(dt.timezone.utc)).isoformat(),"universe_source":str(config),"data_source":"Yahoo Finance via yfinance","items":{}}
    for k in range(0,len(names),batch_size):
        group=names[k:k+batch_size]
        starts=[]
        for sym in group:
            old=out/f"{sym.replace('/','_')}.csv"
            if old.exists() and (sym != VALU_SYMBOL or trusted_valu_cache):
                try:
                    p=pd.read_csv(old,index_col=0,parse_dates=True)
                    starts.append((p.index.max()-pd.Timedelta(days=10)).strftime("%Y-%m-%d") if len(p)>0 else "2000-01-01")
                except Exception: starts.append("2000-01-01")
            else: starts.append("2000-01-01")
        start=min(starts)
        data,error=get_batch(group,start)
        for sym in group:
            dest=out/f"{sym.replace('/','_')}.csv"
            olddata=None
            listed_valu = sym == VALU_SYMBOL
            error_for_symbol = error
            if dest.exists() and (not listed_valu or trusted_valu_cache):
                try: olddata=pd.read_csv(dest,index_col=0,parse_dates=True)
                except Exception: pass
            incoming=one(data,sym,len(group)) if data is not None else pd.DataFrame()
            prior_item = prior_items.get(sym, {}) if not listed_valu or trusted_valu_cache else {}
            try:
                report["items"][sym] = update_symbol(sym, dest, incoming, olddata, prior_item,
                                                     report["generated_utc"], error_for_symbol)
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                report["items"][sym] = {"status": "STALE" if dest.exists() else "MISSING",
                                        "error": f"session verification pending: {exc}"}
        time.sleep(1.5+random.random()*2.0)
    prior.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"region":region,"count":len(names),"ok":sum(x["status"]=="OK" for x in report["items"].values()),"stale_or_missing":[s for s,x in report["items"].items() if x["status"]!="OK"]},ensure_ascii=False))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--region",choices=["global","taiwan"],required=True);p.add_argument("--batch-size",type=int,default=5);a=p.parse_args();run(a.region,max(1,min(10,a.batch_size)))
