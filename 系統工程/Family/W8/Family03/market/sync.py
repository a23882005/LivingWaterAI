"""Family03 v1 daily supplement. Offline, standard library only.
python sync.py live.zip latest.json [ib.json]. Write candidate.zip only on
a verified improvement. Preserve every previously accepted observation.
"""
import datetime as dt
import base64, hashlib, json, math, sys, zipfile, zlib
from pathlib import Path
from zoneinfo import ZoneInfo

def require(ok,why):
    if not ok: raise ValueError(why)

# Trading sessions from the deployed v6.16.0 comparison engine.
CAL=json.loads(zlib.decompress(base64.b64decode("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")))
SYMBOLS=['0050.TW', '00679B.TWO', '00719B.TWO', '00859B.TWO', '00860B.TWO', '00956.TW', '2330.TW', '2454.TW', 'ADBE', 'AVGO', 'AVGV', 'BNDW', 'BRK-B', 'CPAI', 'DRAM', 'DYNF', 'GOOG', 'IBKR', 'MDT', 'MSFT', 'NATO.L', 'NVDA', 'PAWZ', 'PPH', 'QQQ', 'SGOV', 'SMH', 'SOXX', 'SPSB', 'TWD=X', 'VALU.L', 'VDC', 'VOO', 'VT', 'VTI', 'VWRA.L', 'VXUS', 'XLF', 'XLI', 'XLV', 'ZTS']
IB={"NATO.L":640541820,"VALU.L":911875679,"VWRA.L":375855577}
def market(s):
    if s.endswith((".TW",".TWO")):return "TWSE"
    return "LSE" if s.endswith(".L") else "US"
def series(rows):
    out={}
    for d,v in rows:
        require(dt.date.fromisoformat(d).isoformat()==d and d not in out and
                type(v) in (float,int) and math.isfinite(v) and v>0, "bad date/duplicate/price "+d)
        out[d]=v
    return out
def update(s,record,fresh,ib,required):
    field="Close" if s=="TWD=X" else "Adj Close"
    ccy="TWD" if s=="TWD=X" or market(s)=="TWSE" else "USD"
    require(record["listing"]==s and record["field"]==field and
            record["source"]=="Yahoo Finance via yfinance","base mismatch "+s)
    require(fresh["field"]==field and fresh["currency"]==ccy,"currency/field "+s)
    zone={"TWSE":"Asia/Taipei","LSE":"Europe/London","US":"America/New_York"}[market(s)]
    require(s=="TWD=X" or zone==fresh["zone"],"wrong timezone "+s)
    old=series(record["rows"])
    incoming=series(fresh["rows"])
    missing=sorted(required-old.keys())
    if not missing:return [],[]
    # Never anchor a new adjusted series to a secondary-source close.
    external={r[1] for r in record.get("supplemental_sources",[]) if len(r)>1}
    overlap=sorted((old.keys() & incoming.keys())-external)[-5:]
    require(len(overlap)==5,"no reliable overlap "+s)
    # Yahoo may back-adjust at a later time. Compare like-for-like segments,
    # keeping the five-date consistency test outside verified distributions.
    boundaries={r[1] for r in record.get("supplemental_sources",[])
                if len(r)>=4 and r[0]==s and r[1] in old and
                ("; dividend " in r[2] and "; dividend 0;" not in r[2] and "; dividend 0.0;" not in r[2]
                 or "iShares ex " in r[2] and not r[2].endswith((" ex 0"," ex 0.0")))}
    segments={}
    for day in overlap:
        segments.setdefault(sum(b<day for b in boundaries),[]).append(old[day]/incoming[day])
    for ratios in segments.values():
        require(max(ratios)/min(ratios)<1.0001,"changed series "+s)
    ratios=list(segments.values())[-1]
    factor=ratios[-1] if s!="TWD=X" else 1.
    added=[]
    for d in missing:
        prior=max(x for x in old if x<d)
        src="Yahoo Finance via yfinance"
        if d in incoming:
            value=incoming[d]*factor
            if s!="TWD=X" and prior in external:
                require(prior in incoming,"cannot bridge backup")
                value=old[prior]*incoming[d]/incoming[prior]
                factor=value/incoming[d]
            if d in fresh.get("exchange",[]):src="TWSE + FinMind"
        else:continue
        require(math.isfinite(value) and abs(value/old[prior]-1)<(.08 if s=="TWD=X" else .35),"outlier "+s+" "+d)
        old[d]=value
        added.append([s,d,src])
        if src!="Yahoo Finance via yfinance":
            record.setdefault("supplemental_sources",[]).append([s,d,src,value])
    record["rows"]=sorted(old.items())
    return added,sorted(required-old.keys())

def sgov_fallback(record,feed,gaps,added):
    """Fill only missing US sessions. Chain adjusted prices using the ex-date distribution."""
    if not gaps:return [],{}
    data=feed.get('sgov_backup') or {}
    old=series(record['rows'])
    failures={}
    for day in gaps:
        try:
            require(record['listing']=='SGOV' and record['field']=='Adj Close' and
                    record['source']=='Yahoo Finance via yfinance','wrong SGOV base')
            require(data.get('listing')=='SGOV' and data.get('currency')=='USD' and
                    data.get('zone')=='America/New_York' and day<=data['asof']==feed['asof'],
                    feed.get('sgov_backup_error','missing or stale SGOV backup'))
            prev=max(d for d in CAL['US'] if d<day)
            require(prev in old,'missing prior US session '+prev)
            def close(d):
                ft,v1=data['ft'][d]
                nv,v2=data['naver'][d]
                require(all(type(x) in (int,float) and math.isfinite(x) and x>0 for x in (ft,nv,v1,v2)),'invalid price or volume')
                require(abs(ft-nv)<=0.00500001,'FT and NAVER disagree '+d)
                return nv
            p,c=close(prev),close(day)
            div=data['div'][day]
            require(type(div) in (float,int) and 0<=div<p*.03,'invalid distribution')
            value=old[prev]*c/(p-div)
            require(math.isfinite(value) and abs(value/old[prev]-1)<.03,'SGOV return outlier')
            src=f'FT 597886577 + NAVER SGOV.K USD {c}; prior {prev} {p}; iShares ex {div}'
            old[day]=value
            record.setdefault('supplemental_sources',[]).append(['SGOV',day,src,value])
            added.append(['SGOV',day,src])
        except (KeyError,TypeError,ValueError,IndexError,ArithmeticError,AttributeError) as exc:
            failures[day]=str(exc)
    record['rows']=sorted(old.items())
    return sorted(failures),failures

def positive(x):
    return type(x) in (int,float) and x>0 and math.isfinite(x)

def daily(rows):
    prices={}
    for d,c,lo,hi,vol in rows:
        require(d not in prices and dt.date.fromisoformat(d).isoformat()==d and
                all(positive(x) for x in (c,lo,hi,vol)) and lo<=c<=hi,'invalid bar')
        prices[d]=c
    return prices

def secondary(s,d,prev,old,feed,extra):
    if s=='TWD=X':
        q=extra[s]
        require(q['pair']=='USDTWD','FX pair')
        a,b=q['Massive'][d],q['AlphaVantage'][d]
        require(positive(a) and positive(b) and abs(a/b-1)<.002,'FX conflict')
        return a,f'Massive C:USDTWD {a} + Alpha Vantage USD/TWD {b}'
    if s.endswith(('.TW','.TWO')):
        bank=feed['alternate']
        require(d<=bank['asof']==feed['asof'],'stale TW backup')
        rows=bank['rows'][s]
        c,delta,other,spread=rows[d]
        p,_,p2,_=rows[prev]
        require(all(positive(v) for v in (p,p2,c,other)) and abs(c-other)<.00001 and abs(p-p2)<.00001,'TW price conflict')
        require(type(delta) in (float,int) and abs(delta-spread)<.001 and abs(c-p-delta)<.0001,'TW corporate action or conflict')
        src='TWSE' if s.endswith('.TW') else 'TPEx'
        return old[prev]*c/p,f'{src} + FinMind {p} -> {c}'
    q=extra[s]
    require(q['currency']=='USD','currency')
    bars=daily(q['bars'])
    p,c=bars[prev],bars[d]
    if s in IB:
        require(q['contract']==IB[s] and q['exchange']=='LSEETF','IB contract')
        require(abs(p/old[prev]-1)<.002,'London previous mismatch')
        return c,'IBKR LSEETF USD '+str(IB[s])
    require(q['ticker']==s.replace('BRK-B','BRK.B') and q['source']=='Massive' and q['adjusted'] is False,'US listing or basis')
    div,split=q['events'][d]
    require(positive(split) and type(div) in (float,int) and 0<=div<.25*p/split and (not div or split==1),'US action conflict')
    return old[prev]*c/(p/split-div),f'Massive {q["ticker"]} USD {p} -> {c}; dividend {div}; split {split}'

def ordinary(s,rec,feed,extra,required):
    require(rec['listing']==s and rec['field']==('Close' if s=='TWD=X' else 'Adj Close') and
            rec['source']=='Yahoo Finance via yfinance','base mismatch '+s)
    old=series(rec['rows'])
    gaps=sorted(required-old.keys())
    added=[]; problems={}
    if not gaps:return added,[],problems
    if s in feed['quotes']:
        try:added,gaps=update(s,rec,feed['quotes'][s],{},required)
        except (KeyError,ValueError,TypeError,IndexError,ArithmeticError) as exc:
            feed['errors'][s]=str(exc)
    if s=='SGOV':
        gaps,problems=sgov_fallback(rec,feed,gaps,added)
        return added,gaps,problems
    if not gaps:return added,[],problems
    old=series(rec['rows'])
    sessions=sorted(set().union(*CAL.values())) if s=='TWD=X' else CAL[market(s)]
    for day in gaps:
        try:
            prev=max(x for x in sessions if x<day)
            require(prev in old,'previous session absent')
            v,src=secondary(s,day,prev,old,feed,extra)
            require(positive(v) and abs(v/old[prev]-1)<(.08 if s=='TWD=X' else .35),'outlier')
            old[day]=v
            rec.setdefault('supplemental_sources',[]).append([s,day,src,v])
            added.append([s,day,src])
        except (KeyError,ValueError,TypeError,ArithmeticError,IndexError,AttributeError) as e:
            problems[day]=str(e)
    if added:rec['rows']=sorted(old.items())
    return added,sorted(problems),problems

def supplement(s,rec,feed,extra,required):
    if market(s)!="US" or s=="TWD=X":
        return ordinary(s,rec,feed,extra,required)
    # Always process US sessions in chronological order, one event at a time.
    old=series(rec["rows"])
    gaps=sorted(required-old.keys())
    added=[]; problems={}
    for day in gaps:
        try:
            prev=max(k for k in CAL["US"] if k<day)
            require(prev in old,"previous US session absent")
            if s=="SGOV":
                action=feed.get("sgov_backup",{}).get("div",{}).get(day)
                if positive(action):
                    pending,why=sgov_fallback(rec,feed,[day],added)
                    if pending:raise ValueError(why[day])
                    old=series(rec["rows"])
                    continue
            else:
                q=extra.get(s,{})
                require(q.get("source")=="Massive" and q.get("ticker")==s.replace("BRK-B","BRK.B")
                        and q.get("currency")=="USD" and q.get("adjusted") is False
                        and day in q.get("events",{}),"check US distributions and splits")
                div,split=q["events"][day]
                require(type(div) in (float,int) and math.isfinite(div) and div>=0 and positive(split),"invalid event")
                if div or split!=1:
                    require(rec["listing"]==s and rec["field"]=="Adj Close" and rec["source"]=="Yahoo Finance via yfinance","base mismatch")
                    v,src=secondary(s,day,prev,old,feed,extra)
                    require(positive(v) and abs(v/old[prev]-1)<.35,"action outlier")
                    # One price link per event, even when Yahoo has already adjusted.
                    old[day]=v
                    rec["rows"]=sorted(old.items())
                    rec.setdefault("supplemental_sources",[]).append([s,day,src,v])
                    added.append([s,day,src])
                    continue
            new,missing,why=ordinary(s,rec,feed,extra,{day})
            added.extend(new)
            if missing:problems[day]=why.get(day,"market data missing")
            old=series(rec["rows"])
        except (KeyError,ValueError,TypeError,IndexError,ArithmeticError,AttributeError) as exc:
            problems[day]=str(exc)
    return added,sorted(problems),problems

def main(path,feed,ib,today):
    candidate=Path("candidate.zip")
    require(not candidate.exists(),"use a clean folder")
    end=(today-dt.timedelta(days=1)).isoformat()
    need=(today-dt.timedelta(days=2)).isoformat()
    require(need<=feed['asof']<=end,"stale or future feed")
    require(end<=min(x[-1] for x in CAL.values()),"renew official comparison calendar")
    require(set(feed['quotes'])<=set(SYMBOLS),"unexpected listing")
    with zipfile.ZipFile(path) as z:
        require(z.testzip() is None and len(z.namelist())==len(set(z.namelist())),"archive error")
        files={n:z.read(n) for n in z.namelist()}
    require({n[:-5] for n in files if n.endswith(".json") and "rows" in json.loads(files[n])}==set(SYMBOLS),"universe changed")
    changes=[]; issues={}; backup_issues={}
    for s in SYMBOLS:
        name=s+".json"
        required={d for k in (CAL if s=="TWD=X" else [market(s)]) for d in CAL[k] if "2026-12-17"<d<=end}
        try:
            rec=json.loads(files[name])
            before=len(rec.get("supplemental_sources",[]))
            more,gaps,problems=supplement(s,rec,feed,ib,required)
            if problems:backup_issues[s]=problems
            if more:
                # Only reconcile provenance for a price actually restored in this run.
                if "supplemental_sources" in rec:
                    rows=rec["supplemental_sources"]
                    restored={(ticker,date) for ticker,date,_ in more}
                    rec["supplemental_sources"]=[r for r in rows[:before] if tuple(r[:2]) not in restored]+rows[before:]
                files[name]=json.dumps(rec,allow_nan=False).encode()
                changes.extend(more)
            if gaps:issues[s]=gaps
        except (KeyError,ValueError,TypeError,IndexError) as exc:issues[s]=[str(exc)]
    report=dict(version="03-daily-1.3.0",today=str(today),target=end,comparison_cutoff=need,
                run=feed["run"],base=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                changes=changes,missing=issues,sgov_backup_issues=backup_issues.get("SGOV",{}),backup_issues=backup_issues,provider_errors=feed["errors"])
    if changes:
        files["03-daily.json"]=json.dumps(report).encode()
        with zipfile.ZipFile(candidate,"x",zipfile.ZIP_DEFLATED) as z:
            for name,data in files.items():z.writestr(name,data)
        with zipfile.ZipFile(candidate) as z:
            require(z.testzip() is None and all(z.read(n)==b for n,b in files.items()),"round trip")
        report["sha256"]=hashlib.sha256(candidate.read_bytes()).hexdigest()
    print(json.dumps(report))
if __name__=="__main__":
    main(sys.argv[1],json.loads(Path(sys.argv[2]).read_text()),
         json.loads(Path(sys.argv[3]).read_text()) if len(sys.argv)>3 else {},
         dt.datetime.now(ZoneInfo("Asia/Taipei")).date())
