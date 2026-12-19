"""Family03 public daily observations. No family files or credentials."""
import datetime as dt
import json, time, random, math, os
from pathlib import Path
from zoneinfo import ZoneInfo
import yfinance as yf

TICKERS = """00860B.TWO 0050.TW 00956.TW 00859B.TWO 2330.TW ADBE 2454.TW AVGO AVGV BNDW BRK-B CPAI DRAM DYNF GOOG IBKR MDT MSFT NATO.L PAWZ PPH NVDA QQQ SGOV SMH SOXX SPSB TWD=X VALU.L VDC VOO VT VTI VWRA.L VXUS XLF XLI XLV ZTS 00679B.TWO 00719B.TWO""".split()
today = dt.datetime.now(ZoneInfo("Asia/Taipei")).date()
cut = (today-dt.timedelta(days=1)).isoformat()
target = Path("data/family03/latest.json")
target.parent.mkdir(exist_ok=True, parents=True)
previous = json.loads(target.read_text()) if target.exists() else {}
out = dict(asof=cut, fetched=dt.datetime.now(dt.timezone.utc).isoformat(),
           run=os.getenv("GITHUB_RUN_ID"), quotes={}, errors={})
def spec(s):
    if s=="TWD=X":return "TWD", "Asia/Taipei", "Close"
    if s.endswith((".TW",".TWO")):return "TWD", "Asia/Taipei", "Adj Close"
    if s.endswith(".L"):return "USD", "Europe/London", "Adj Close"
    return "USD","America/New_York","Adj Close"

def retrieve(s):
    cur,tz,f=spec(s)
    ticker=yf.Ticker(s)
    df=ticker.history(period="3mo",auto_adjust=False,actions=True,raise_errors=True,timeout=12)
    m=ticker.history_metadata
    actual=m.get("exchangeTimezoneName")
    assert m["symbol"]==s and m["currency"]==cur, (s,m.get("symbol"),m.get("currency"))
    if s=="TWD=X":
        assert actual in ("Asia/Taipei","Europe/London","UTC","Etc/GMT","Asia/Hong_Kong","Asia/Singapore"),actual
    else:
        assert actual==tz and str(df.index.tz)==tz,actual
        if s.endswith((".TWO",".TW",".L")):
            assert m["exchangeName"]=={"TWO":"TWO","TW":"TAI","L":"LSE"}[s.split(".")[-1]]
    assert df.index.is_unique and df.index.is_monotonic_increasing
    vals=[]
    for day,row in df.iterrows():
        d=day.date().isoformat()
        if d>cut or (s=="TWD=X" and day.weekday()>=5):continue
        v=float(row[f])
        if not math.isfinite(v) or v<=0:continue
        vals.append([d,v])
    assert len(vals)>=12
    return dict(field=f,currency=cur,zone=actual,rows=vals)

stop=False
for start in range(0,len(TICKERS),5):
    batch=TICKERS[start:start+5]
    for s in batch:
        for i in range(3):
            if stop:break
            try:
                time.sleep(random.uniform(.45,1.05)+([0,2,5][i]))
                q=retrieve(s)
                out["quotes"][s]=q
                print(s,q["rows"][-1],flush=True)
                break
            except Exception as e:
                kind=type(e).__name__
                print(s,kind,str(e)[:90],flush=True)
                if i==2 and ("RateLimit" in kind or "429" in str(e)):stop=True
        if s not in out["quotes"]:
            out["errors"][s]="not refreshed"
            if s in previous.get("quotes",{}):out["quotes"][s]=previous["quotes"][s]
    time.sleep(random.uniform(1,2))

# Fallback only for missing TWSE closes. Require two matching prices,
# matching prior close and no ex-rights/ex-dividend adjustment.
import requests
for s,record in out["quotes"].items():
    if not s.endswith(".TW") or record["rows"][-1][0]>=cut:continue
    sym=s.split('.')[0]
    try:
        time.sleep(2)
        u="https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
        month=cut.replace('-','')[:6]+"01"
        raw=requests.get(u,params={"date":month,"stockNo":sym,"response":"json"},timeout=15).json()
        if raw.get("stat")!="OK" or sym not in raw["title"]:continue
        time.sleep(2)
        data=requests.get("https://api.finmindtrade.com/api/v4/data",params=dict(dataset="TaiwanStockPrice",data_id=sym,start_date=cut[:8]+"01",end_date=cut),timeout=15).json()
        fm={x["date"]:x for x in data["data"] if x["stock_id"]==sym}
        for row in raw["data"]:
            d=str(int(row[0][:3])+1911)+row[0][3:].replace("/","-")
            if d<=record["rows"][-1][0] or d>cut:continue
            price=float(row[6].replace(",",""))
            delta=float(row[7].replace(",",""))
            assert fm[d]["close"]==price and abs(fm[d]["spread"]-delta)<.001
            assert abs(price-delta-record["rows"][-1][1])<.005 and price>0
            record["rows"].append([d,price])
            record.setdefault("exchange",[]).append(d)
    except Exception as exc:print(s,"TWSE pending",type(exc).__name__)

# Fetch independently. Only sync.py may select these rows for missing SGOV sessions.
try:
    import sgov
    out['sgov_backup']=sgov.collect(cut)
    print('SGOV backup', {k:max(out['sgov_backup'][k]) for k in ('ft','naver','div')})
except Exception as exc:
    out['sgov_backup_error']=type(exc).__name__+': '+str(exc)[:120]
    print('SGOV backup pending',out['sgov_backup_error'])

target.write_text(json.dumps(out,separators=(',',':'),allow_nan=False))
