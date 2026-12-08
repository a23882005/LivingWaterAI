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
VALU_LISTING = {"symbol": VALU_SYMBOL, "market": "XLON", "currency": "USD"}
LONDON_MARKET_NAMES = {"LSE", "XLON", "LONDONSTOCKEXCHANGE"}

def symbols(path):
    ordered = dict.fromkeys(
        line.partition("#")[0].strip()
        for line in Path(path).read_text(encoding="utf-8").splitlines()
    )
    return [symbol for symbol in ordered if symbol and symbol.upper() not in RETIRED_LONDON_SYMBOLS]


def verified_valu_csv(path, item):
    if item.get("listing") != VALU_LISTING:
        return False
    try:
        return sha256(path.read_bytes()).hexdigest() == item.get("csv_sha256")
    except OSError:
        return False


def verify_valu_provider_listing():
    import yfinance as yf

    meta = yf.Ticker(VALU_SYMBOL).get_history_metadata() or {}
    markets = {
        "".join(meta[field].upper().split())
        for field in ("exchangeName", "fullExchangeName")
        if isinstance(meta.get(field), str) and meta[field].strip()
    }
    if (meta.get("symbol") != VALU_SYMBOL or meta.get("currency") != "USD"
            or not markets or not markets.issubset(LONDON_MARKET_NAMES)):
        raise ValueError("VALU.L listing unverified: expected exact London USD line")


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
def run(region, batch_size):
    import pandas as pd

    config=Path("config")/f"ib_{region}_symbols.txt"
    names=symbols(config); out=ROOT/region;out.mkdir(parents=True,exist_ok=True)
    prior=out/"manifest.json"
    previous=json.loads(prior.read_text(encoding="utf-8")) if prior.exists() else {}
    prior_items = previous.get("items", {})
    trusted_valu_cache = verified_valu_csv(out / f"{VALU_SYMBOL}.csv", prior_items.get(VALU_SYMBOL, {}))
    report={"region":region,"generated_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"universe_source":str(config),"data_source":"Yahoo Finance via yfinance","items":{}}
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
            if listed_valu and not incoming.empty:
                try:
                    verify_valu_provider_listing()
                    if "Close" not in incoming or not all(
                        isfinite(close) and close > 0
                        for close in incoming["Close"].dropna()
                    ):
                        raise ValueError("VALU.L contains an invalid close")
                except Exception as exc:
                    incoming = pd.DataFrame()
                    error_for_symbol = f"VALU.L London USD pending verification: {type(exc).__name__}: {str(exc)[:120]}"
            if not incoming.empty:
                incoming.index=pd.to_datetime(incoming.index).tz_localize(None) if getattr(incoming.index,"tz",None) else pd.to_datetime(incoming.index)
                incoming=incoming.dropna(subset=["Close"])
            combined=pd.concat([olddata,incoming]) if olddata is not None else incoming
            combined=combined[~combined.index.duplicated(keep="last")].sort_index() if not combined.empty else combined
            prior_item=prior_items.get(sym,{}) if not listed_valu or trusted_valu_cache else {}
            if valid(combined) and not incoming.empty:
                combined.to_csv(dest)
                item = {"status":"OK","latest_observation":combined.index[-1].strftime("%Y-%m-%d"),
                        "rows":len(combined),"last_verified_utc":report["generated_utc"]}
                if listed_valu:
                    item.update(listing=VALU_LISTING, csv_sha256=sha256(dest.read_bytes()).hexdigest())
                report["items"][sym] = item
            else:
                cache_available = dest.exists() and (not listed_valu or trusted_valu_cache)
                report["items"][sym]={**prior_item,"status":"STALE" if cache_available else "MISSING",
                                      "error":error_for_symbol or "invalid/empty download"}
        time.sleep(1.5+random.random()*2.0)
    prior.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"region":region,"count":len(names),"ok":sum(x["status"]=="OK" for x in report["items"].values()),"stale_or_missing":[s for s,x in report["items"].items() if x["status"]!="OK"]},ensure_ascii=False))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--region",choices=["global","taiwan"],required=True);p.add_argument("--batch-size",type=int,default=5);a=p.parse_args();run(a.region,max(1,min(10,a.batch_size)))
