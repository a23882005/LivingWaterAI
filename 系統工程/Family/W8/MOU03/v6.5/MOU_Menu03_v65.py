"""03 · MOU. Read-only view adapter for the authenticated v1.0.42 Work.

Run inside the approved W8 environment. render_work() receives the existing
bound menu and its own progress history, never a member ID or data from a
browser. The generic HTML source never contains an account. Avoid sharing a
rendered Work response, which may contain the member's private target.
"""
from pathlib import Path
import json
from decimal import Decimal

from hashlib import sha256
import family03_plans as plans
import family03_guide as guide
import family03_prices as prices
import family03_household_stress as stress
import family03_target as target
import equity_sleeve as calc

BASE = Path(__file__).parent
HTML = "MOU-Menu03-Front-v6.5.html"
SLOT = '<script id="work" type="application/json">{}</script>'
VERSION = "MOU.Menu03.6.5"
ROLES = list(plans.ROLES)

def safe_json(v):
    return json.dumps(v, ensure_ascii=False, separators=(",",":"), allow_nan=False).replace("<","\\u003c")

# A fixed common close from the verified 03 price pack. This is a
# different interval from W8's full autumn/winter replay.
CUTOFF = "2026-11-20"
RECENT = "drawdown-2026"
def display_cases():
    for original in stress.cases()["cases"]:
        if original["id"] != RECENT:
            yield original
        else:
            yield dict(original, end=CUTOFF, name="2026 秋季回檔", background={})

def with_history(supplemental, parts):
    out=dict(supplemental)
    if any(part["ticker"]=="AVGV" for part in parts.values()) and "AVGV" not in out:
        # W8's built-in, digest-verified series. Never replace a rejected feed.
        series,basis=calc.series("AVGV", {}, with_basis=True)
        if series and basis==("AVGV","USD","Adj Close",prices.AVGV_HISTORY["source"]):
            out["AVGV"]=dict(series=series,basis=basis)
    return out

def inputs(pool, bench, archive=None):
    catalog = plans.pool_rows(Path(pool))
    meta = calc.target_workbook(Path(bench))[0]
    by_ticker = {k: {"name":v["名稱"],"why":v["理由"],"risk":v["注意"],"role":r}
                 for r in ROLES for k,v in catalog[r].items()}
    def stock(k):
        return target.stress_position(dict(ticker=k,instrument_type="STOCK"),10**6,
                                      meta,prices.LISTINGS,prices.lookup_symbol)
    parts = {k:stock(k) for k in by_ticker}
    supplemental = prices.reader(Path(archive))(list(parts),with_evidence=True) if archive else {}
    return by_ticker, meta, parts, with_history(supplemental,parts)

def case_data(case, parts, supplemental):
    packaged = stress.public_history()["cases"][case["id"]]
    calendars = dict(prices._comparison_calendars())
    for k,v in packaged["calendars"].items():
        calendars[k]=(v["from"],v["through"],set(v["sessions"]))
    dates = stress.days_for(case, calendars)
    data = {"assets": dict(packaged["assets"]), "fx":dict(packaged["fx"])}
    extras = {}
    for k,part in parts.items():
        record = supplemental.get(part["ticker"],{})
        if not part["verified"] or not record.get("series") or part["calendar"] not in calendars:
            continue
        listing, currency = part["listing"],part["currency"]
        source=prices.AVGV_HISTORY["source"] if part["ticker"]=="AVGV" else prices.PROVIDER
        if record.get("basis") != (listing, currency, "Adj Close", source):
            continue
        rows={d:p for d,p in record["series"][1].items() if packaged["from"]<=d<=case["end"]}
        if rows:
            extras[stress.asset_key(part)] = dict(rows=rows,calendar=part["calendar"],
                listing=listing,currency=currency,basis="total_return",source=source)
    stress.merge_asset_history(data["assets"],extras,calendars,case)
    return dates, calendars, data

def curves(parts, supplemental):
    """Build the USD/TWD and session-aligned legs with the published Python.
    Each leg starts at one. The UI weights these same daily values at selection.
    """
    out=[]
    for case in display_cases():
        dates,calendars,data=case_data(case,parts,supplemental)
        row=dict(id=case["id"],name=case["name"],start=dates[0],end=dates[-1],dates=dates,legs={})
        cache={}
        for k,part in parts.items():
            values,details,gaps,basis=stress.leg_value(dict(part,units=1000000),dates,case,calendars,data,cache)
            leg={"basis":basis,"source":details.get("價源")}
            if gaps:
                leg["issue"]=str(gaps[0].get("日期",""))+" "+gaps[0]["原因"]
            if values and dates[-1] in values:
                leg["v"]=[round(values[d]*Decimal(10**5)) if d in values else None for d in dates]
            row["legs"][k]=leg
        out.append(row)
    return out

# Keep the sealed W8 code and MAIN identical. Its target display calls ARCA
# nysearca, while stress_position only recognises ARCX. Canonicalise at this
# read-only boundary, solely for the approved dollar listing of that symbol.
def _verified_exchange(ticker, exchange, currency, meta):
    if target.market_key(exchange)!='arca' or (currency or '').strip().upper()!='USD':
        return exchange
    symbol=prices.lookup_symbol(ticker) or ticker
    row=meta.get(symbol)
    if row and 'nysearca' in target.benchmark_venues(symbol,row,'USD'):
        return 'NYSE Arca'
    return exchange

def year(supp,archive,parts):
    a,b='2025-11-20',CUTOFF
    common=set.intersection(*(set(supp[k]["series"][1]) for k in ('VT','0050','VWRA')))
    days=sorted(d for d in common if a<=d<=b)
    fx=prices.reader(Path(archive))(['USDTWD'],with_evidence=True)['USDTWD']
    if (not days or days[0]!=a or days[-1]!=b or len(days)<200 or not fx.get('basis') or
            fx['series'][0]!='TWD_PER_USD' or not set(days)<=fx['series'][1].keys()):
        raise ValueError("共同比較日或匯率待核")
    def usable(n):return isinstance(n,(float,int)) and math.isfinite(n) and n>0
    data={}
    for k,d in supp.items():
        part=parts.get(k)
        if not part or not part["verified"] or not d or not d.get('series'):continue
        currency,series=d['series']
        src=prices.AVGV_HISTORY["source"] if k=='AVGV' else prices.PROVIDER
        if d.get('basis')!=(part["listing"],part["currency"],"Adj Close",src) or currency!=part["currency"]:continue
        if currency not in ('USD','TWD'):continue
        # Align at the first joint close on or after inception. Never treat
        # a missing interior observation as a holiday or carry a price back.
        start=next((i for i,t in enumerate(days) if t>=(part.get("listed_from") or a)),len(days))
        if len(days)-start<3:continue
        prices_twd=[series.get(t,0)*(fx["series"][1][t] if currency=='USD' else 1)
                    if usable(series.get(t)) and (currency=='TWD' or usable(fx["series"][1][t])) else 0 for t in days[start:]]
        if not all(usable(n) for n in prices_twd):continue
        data[k]=(start,prices_twd,src)
    def view(i):
        legs={}
        for k in parts:
            if k not in data or data[k][0]>i:
                legs[k]={'issue':'不在本段共同期間'};continue
            start,price,src=data[k]
            vals=price[i-start:]
            legs[k]={'source':src,'basis':'total_return','v':[round(10**11*n/vals[0]) for n in vals]}
        return dict(year=True,short=i>0,id='year-20261120',
                    name='共同期間績效與風險' if i else '一年績效與風險',
                    dates=days[i:],start=days[i],end=b,legs=legs)
    result=view(0)
    result['windows']=[view(i) for i in sorted({d[0] for d in data.values() if d[0]})]
    return result

def _common(c, symbols):
    if not c.get('year'):return c
    available=[c,*c.get('windows',[])]
    return next((w for w in available if all(w["legs"].get(k,{}).get('v') for k in symbols)),None)

def build(template, pool, bench, archive, output):
    catalog,meta,parts,supp=inputs(pool,bench,archive)
    data=dict(version=VERSION,questions={k:v[:2] for k,v in guide.QUESTIONS.items() if k in ("goal","returns","loss","fund","amount","replace")},
              roles=ROLES,slots=plans.SLOTS,bands=plans.BANDS,themes=plans.THEMES,catalog=catalog,
              cases=curves(parts,supp)+[year(supp,archive,parts)],scale=10**11,caption=stress.CAPTION)
    doc=Path(template).read_text()
    assert doc.count("__MARKET__")==1 and doc.count(SLOT)==1
    Path(output).write_text(doc.replace("__MARKET__",safe_json(data)),encoding="utf-8")

def _select(menu, payload):
    if getattr(menu,"login_account","").upper()!="MOU":
        raise PermissionError("MOU 原對話限定")
    wrapper=menu.select(3,payload=payload)
    if not isinstance(wrapper,dict) or wrapper.get("status")=="LOGIN_REQUIRED":
        raise PermissionError("請沿本戶現行已登入對話")
    result=wrapper.get("result",wrapper)
    if not isinstance(result,dict) or result.get("status")!=wrapper.get("status"):
        raise ValueError("03 回件格式不符")
    if not isinstance(result,dict) or not result.get("status","").startswith("FAMILY03_"):
        raise ValueError("請沿本戶的原 03 登入入口取得已核回件")
    return result

def compare_saved(menu):
    """Read-only exact seven-group response from the original saved plans."""
    cases=_select(menu,{"action":"household_stress"})
    if cases["status"]!="FAMILY03_STRESS_CASES":
        return cases
    results=[]
    for c in cases["案例"]:
        r=_select(menu,{"action":"household_stress","case":c["id"]})
        if r["status"]!="FAMILY03_STRESS_RESULT" or r.get("唯讀") is not True:
            return r
        if [x["代碼"] for x in r["七組"]]!=["official","plan1","plan2","plan3","QQQ","VT","VOO"]:
            raise ValueError("整戶七案回件待核")
        results.append(r)
    return results

def _view_plan(p):
    return {"prefs":{k:v for k,v in p["prefs"].items() if k in ("goal","returns","loss","fund","amount","replace")},
            "layers":p["layers"],"targets":p["targets"]}

def _original(menu):
    o=_select(menu,{"action":"view_official_target"})
    if (o.get("status")!="FAMILY03_OFFICIAL_VIEW" or o.get("唯讀") is not True
        or o.get("目標組","MAIN")!="MAIN"):
        raise ValueError("本輪 03 未取得 MAIN 正式配置")
    return o

def bind_target(o, bench, archive=None):
    """Return only this Work's verified target lines and time-aligned history."""
    bound={"status":o["狀態"],"date":o.get("生效時間") or o.get("文件可用時間") or "",
           "version":o.get("版號")}
    if o["狀態"]!="已生效":
        return bound
    meta=calc.target_workbook(Path(bench))[0]
    kinds={"股票":"STOCK","債券":"BOND","現金":"CASH"}
    parts={}
    lines=[]
    for line in o["原配置"]:
        u=line["每百萬單位"]
        if type(u)!=int or u<0: raise ValueError("目標比例待核")
        if not u: continue
        key="@"+str(len(parts))
        kind=kinds[line["分類"]]
        ticker=line["標的"]
        part=target.stress_position(dict(ticker=ticker,instrument_type=kind,
                exchange_code=_verified_exchange(ticker,line["掛牌"],line["幣別"],meta),quote_currency=line["幣別"]),u,meta,prices.LISTINGS,prices.lookup_symbol)
        if part["kind"]!=kind:
            return {**bound,"status":"正式目標分類待核"}
        parts[key]=part
        line_data=dict(key=key,symbol=ticker,kind=kind,units=u)
        # Match the original security to the same approved exchange, currency
        # and symbol used in the stock-only annual comparison.
        if part["verified"] and kind=="STOCK":
            sym=prices.lookup_symbol(ticker) or ticker
            ref=target.stress_position(dict(ticker=sym,instrument_type="STOCK"),10**6,
                                       meta,prices.LISTINGS,prices.lookup_symbol)
            if ref["verified"] and all(part[x]==ref[x] for x in ("listing","venue","currency","calendar","kind")):
                line_data["annual_key"]=sym
        lines.append(line_data)
    if sum(v["units"] for v in lines)!=10**6:
        raise ValueError("目標配置合計待核")
    symbols=[p["ticker"] for p in parts.values() if p["ticker"] in prices.LISTINGS]
    quotes=prices.reader(Path(archive))(symbols,with_evidence=True) if archive else {}
    bound.update(lines=lines,legs={c["id"]:c["legs"] for c in curves(parts,with_history(quotes,parts))})
    return bound

def render_work(menu, progress_path=None, bench=None, *, template=None, archive=None):
    """MOU original logged-in Work only. Embed return value in the same reply.
    Supply the MOU progress workbook, approved benchmark and public price archive
    in the private Work. Never replace the source template with a bound copy.
    """
    official=_original(menu)
    if bench is None and progress_path is not None:
        bench=Path(progress_path).with_name("標的績效基準資料.xlsx")
    bound=bind_target(official,bench,archive)
    bound["target_ref"]=_main_ref(official)
    bound["revision"]=plans.digest([bound["date"],bound["version"],bound.get("lines")])
    if progress_path and Path(progress_path).is_file():
        home=_select(menu,{})
        rev,history=plans.read_progress(Path(progress_path),"mou",calc.reader_module())
        if home.get("revision")!=rev or home.get("key")!="home":
            raise ValueError("本輪 03 進度版本已更動")
        state=plans.initial(history)
        # These exact keys are for the authenticated MOU view only, including
        # the progress workbook revision immediately preceding the 12/16 trial.
        bound["legacyKeys"]=[bound["revision"],plans.digest(["PRIVATE_HISTORY",bound["revision"]]),rev,"source"]
        bound["revision"]=plans.digest([rev,bound["revision"]])
        bound["excel"]=from_book(progress_path,rev)
        bound["plans"]=[_view_plan(p) for p in state["plans"]]
        bound["history"]=[dict(id=v["版本"],label=v["當時方案"],date=v["時間"],status=v["狀態"],plan=_view_plan(v["配置"]))
                         for v in plans.old_versions(history)]
        if state.get("final"):
            bound["previousChoice"]={"label":state["final"]["方案"],"plan":_view_plan(state["final"]["配置"])}
        if state.get("step")=="replace":
            rq=_select(menu,{"action":"start_plans"})
            if rq.get("key")=="replace" and rq.get("revision")==rev:
                bound["holdings"]=list(dict.fromkeys([*rq.get("已勾選",[]),
                    *(x for x in rq["選項"] if x not in ("保留全部","完成換出選擇","暫存並回 03 首頁"))]))
        if all(plans.complete(p) for p in state["plans"]):
            results=compare_saved(menu)
            if isinstance(results,list):
                bound["saved"]={r["代碼"]:[{k:v for k,v in row.items() if k in (
                    "代碼","名稱","期末報酬百分比","最大回撤百分比","期末金額","高點日期","低點日期",
                    "狀態","報酬口徑","主要缺項")} for row in r["七組"]] for r in results if r["代碼"]!=RECENT}
        if _select(menu,{}).get("revision")!=rev:
            raise ValueError("本輪 03 進度更新，請重新取得原件")
    if _original(menu)!=official:
        raise ValueError("正式配置更新，請重新讀取")
    text=Path(template or BASE/HTML).read_text(encoding="utf-8")
    if text.count(SLOT)!=1 or VERSION not in text:
        raise ValueError("請使用未帶入任何戶別資料的 v6.5 原始頁面")
    return text.replace(SLOT,SLOT.replace("{}",safe_json(bound)))

def formal_preview(menu):
    """Forward the original verified preview, including its native adoption
    option and exposure breakdown. Never accept an adoption command here."""
    return _select(menu,{"action":"account_preview"})

# Dedicated append-only archive inside the single original progress workbook.
# Never run a broker / adoption operation or write an interactive answer to MAIN.
import os, re, uuid, subprocess, tempfile, math, statistics
from datetime import datetime,date,timezone,timedelta
from copy import deepcopy
TW=timezone(timedelta(hours=8))
FILE_ID=""
TABLE='方案紀錄'
WRITER='import fs from \'node:fs/promises\';\nimport {createRequire} from \'node:module\';\nimport path from \'node:path\';\nimport {pathToFileURL} from \'node:url\';\nconst require=createRequire(path.join(process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES,\'../package.json\'));\nconst {FileBlob,SpreadsheetFile}=await import(pathToFileURL(require.resolve(\'@oai/artifact-tool\')).href);\nconst a=JSON.parse(await fs.readFile(process.argv[2],\'utf8\'));\nconst wb=await SpreadsheetFile.importXlsx(await FileBlob.load(a.input));\nif(wb.worksheets.getItem(\'選擇進度\').getRange(\'B1\').values[0][0]!==\'mou\')throw Error(\'非本戶原簿\');\nconst def={\n \'方案紀錄\':[[\'台灣日期\',\'方案\',\'紀錄性質\',\'投資目標\',\'期望年化報酬\',\'能承受的跌幅\',\'資金來源\',\'新增金額\',\'擬換出\',\'主軸\',\'衛星\',\'繁星\',\'已配置比例\',\'本次指定草稿\',\'資料來源\',\'保存時間（台灣）\',\'版本識別\',\'叫回內容\',\'原紀錄識別\'],[130,105,235,365,180,165,245,195,290,370,370,370,140,160,325,235,245,400,255]],\n \'作答明細\':[[\'臺灣時間\',\'方案\',\'當時步驟\',\'本次選擇\',\'紀錄識別\'],[236,110,180,422,260]],\n \'比較紀錄\':[[\'保存時間（台灣）\',\'方案\',\'情境\',\'起日\',\'迄日\',\'範圍\',\'期末報酬\',\'最大跌幅\',\'日波動\',\'最差單日\',\'回本漲幅\',\'年化波動\',\'夏普\',\'索提諾\',\'卡瑪\',\'資料狀態\',\'版本識別\'],[230,126,222,130,130,230,135,130,130,136,137,122,95,95,95,340,250]]\n};\nfor(const [name,vals] of Object.entries(a.tables)){\n if(!vals.length)continue;\n const [heads,width]=def[name];\n let t=wb.worksheets.items.find(s=>s.name===name);\n if(!t){\n t=wb.worksheets.add(name);t.showGridLines=false;\n let r=t.getRangeByIndexes(0,0,1,heads.length);r.values=[heads];\n r.format.fill=\'#175950\';r.format.font={bold:true,color:\'#FFFFFF\',size:11};r.format.rowHeight=25;\n r.format.verticalAlignment=\'center\';r.format.horizontalAlignment=\'center\';\n width.forEach((w,i)=>t.getCell(0,i).format.columnWidthPx=w);\n t.freezePanes.freezeRows(1);\n }else if(JSON.stringify(t.getRangeByIndexes(0,0,1,heads.length).values[0])!==JSON.stringify(heads))throw Error(\'表頭不同，保留原檔\');\n const pos=t.getUsedRange().rowCount;\n const r=t.getRangeByIndexes(pos,0,vals.length,heads.length);\n if(vals.some(v=>v.length!==heads.length||v.some(c=>typeof c===\'string\'&&(c.length>32000||c.startsWith(\'=\')))))throw Error(\'紀錄內容不符\');\n r.values=vals;r.format.rowHeight=30;r.format.verticalAlignment=\'center\';r.format.font.size=11;\n if(name===\'方案紀錄\'){\n  t.getRangeByIndexes(pos,0,vals.length,1).setNumberFormat(\'yyyy-mm-dd\');\n  t.getRangeByIndexes(pos,12,vals.length,1).setNumberFormat(\'0%\');\n  for(let j=0;j<vals.length;j++){\n   const v=vals[j],k=Math.max(...[8,9,10,11].map(i=>Math.ceil((v[i]||\'\').length/25)));\n   const row=t.getRangeByIndexes(pos+j,0,1,heads.length);\n   if((pos+j)%2===1)row.format.fill=\'#E6F4EF\';\n   t.getRangeByIndexes(pos+j,8,1,4).format.wrapText=true;\n   row.format.rowHeight=Math.max(34,19*k+8)\n  }\n }\n if(name===\'比較紀錄\'){\n  t.getRangeByIndexes(pos,6,vals.length,6).setNumberFormat(\'0.00%\');t.getRangeByIndexes(pos,12,vals.length,3).setNumberFormat(\'0.00\');\n }\n}\nwb.recalculate();\nconst errors=await wb.inspect({kind:\'match\',searchTerm:\'#REF!|#DIV/0!|#VALUE!|#NAME\\\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!\',options:{useRegex:true,maxResults:10}});\nif(errors.ndjson.includes(\'"kind":"match"\'))throw Error(\'活頁簿有計算錯誤\');\nawait (await SpreadsheetFile.exportXlsx(wb)).save(a.output);\n'
def _bookpath(p):
    return Path(p).resolve()
def _digest(p):
    return sha256(Path(p).read_bytes()).hexdigest()
def _json(d):
    return json.dumps(d,ensure_ascii=False,allow_nan=False,separators=(',',':'))
def _rows(book,name):
    return book.sheets[name].rows if name in book.sheets else []
def from_book(path,revision):
    path=_bookpath(path)
    if _digest(path)!=revision: raise ValueError('進度簿已更新')
    reader=calc.reader_module()
    plans.read_progress(path,'mou',reader)
    wb=reader.read_xlsx(path)
    result={'revision':revision,'records':[],'plans':[None,None,None],'draft':None}
    for r in _rows(wb,TABLE):
        v=json.loads(r['叫回內容'])
        if v['label'] not in plans.SLOTS or v['id']!=r['版本識別']:raise ValueError('歷史方案待核對')
        result['records'].append(v)
        if not v.get('partial') and not v.get('past'):
            idx=plans.SLOTS.index(v['label'])
            result['plans'][idx]=v['plan']
            if v.get('target') is not None:result['draft']=v['target'] if v['target']!=-1 else None
    result['records'].reverse()
    return _rounds(wb,result)

# Keep the full plan in each existing "叫回內容" cell. Exact version IDs link
# the three rows. Lookup never borrows a more recent plan from another save.
def _case_id(i,ts):
    t=datetime.fromisoformat(ts)
    if t.utcoffset()!=timedelta(hours=8) or t.isoformat(timespec='seconds')!=ts:raise ValueError('請用台灣時間到秒')
    return '案'+str(i+1)+'_'+t.strftime('%Y%m%d%H%M%S')

def _round_key(items, selected, period, target_ref, compared=None):
    if compared:return plans.digest(['MOU03.compare.64',items,selected,period,target_ref,compared])
    return plans.digest(['MOU03.round.62', items, selected, period, target_ref])

def _rounds(book, result):
    raw=_rows(book,TABLE)
    by_id={r["id"]:r for r in result["records"]}
    groups={}
    legacy={}
    for row in raw:
        v=by_id[row["版本識別"]]
        if v.get("partial") or (v.get("past") and not v.get("batch")):continue
        tag=v.get("batch")
        if not tag:
            # A pre-6.2 batch has no transaction ID. Do not mix sessions
            # by guessing from a calendar day or from neighboring slots.
            stamp=row.get("保存時間（台灣）")
            if stamp and row.get('資料來源')=='MOU 原對話 03':
                legacy.setdefault(stamp,[]).append(v)
            continue
        groups.setdefault(tag,[]).append(v)
    output=[]
    for tag,rows in groups.items():
        if len(rows)!=3 or {r['label'] for r in rows}!=set(plans.SLOTS):continue
        ordered=sorted(rows,key=lambda r:plans.SLOTS.index(r["label"]))
        r0=ordered[0]
        if not all((r['period'],r.get('official_ref'),r.get('target'))==
                   (r0['period'],r0.get('official_ref'),r0.get('target')) for r in ordered):continue
        if tag!=_round_key([r['plan'] for r in ordered],r0['target'],r0['period'],r0.get('official_ref'),r0.get('compared')):continue
        if any(r.get("compared")!=r0.get("compared") or r["id"]!=(_case_id(i,r["compared"]) if r.get("compared") else plans.digest([tag,i,r["plan"]])) for i,r in enumerate(ordered)):continue
        output.append(dict(id=tag,ids=[r['id'] for r in ordered],date=r0['saved_at'],period=r0['period'],
                           target=r0['target'],official_ref=r0.get('official_ref'),metrics=[]))
    for stamp,rows in legacy.items():
        if len(rows)!=3 or {r["label"] for r in rows}!=set(plans.SLOTS):continue
        ordered=sorted(rows,key=lambda r:plans.SLOTS.index(r["label"]))
        if len({r.get("target") for r in rows})!=1:continue
        if not all(r['id']==plans.digest(['mou',i,r['plan'],None if r.get('target',-1)==-1 else r['target']])
                   for i,r in enumerate(ordered)):continue
        ids=[r['id'] for r in ordered]
        output.append(dict(id=plans.digest(ids),ids=ids,date=stamp,target=ordered[0]['target'],metrics=[]))
    columns=('方案','情境','起日','迄日','範圍','期末報酬','最大跌幅','日波動','最差單日','回本漲幅','年化波動','夏普','索提諾','卡瑪','資料狀態')
    index={b['id']:b for b in output}
    for row in _rows(book,'比較紀錄'):
        owner=index.get(row.get('版本識別')) or by_id.get(row.get('版本識別'))
        if owner is None:continue
        owner.setdefault('metrics',[]).append({k:row.get(k) for k in columns if row.get(k) is not None})
    order={v['id']:i for i,v in enumerate(result['records'])}
    result['rounds']=sorted(output,key=lambda r:order[r['ids'][0]])
    return result

def _main_ref(official):
    return plans.digest([official.get('狀態'),official.get('版號'),official.get('生效時間'),official.get('原配置')])

def _main_batch(menu, doc, market):
    items={}
    for i,q,prior in doc["plans"]:
        _int(i,0,2)
        if type(prior)!=bool or (not prior and i in items):raise ValueError('方案編號重複')
        _checked(q,market)
        if not prior:items[i]=q
    if len(items)!=3:return None
    target=doc['draft'] if doc['draft'] is not None else -1
    if target!=-1 and items[target]['step']!='result':raise ValueError("指定草稿尚未完成")
    original=_original(menu)
    ref=_main_ref(original)
    if doc.get("target_ref") and doc["target_ref"]!=ref:
        return {'changed':True}
    ordered=[items[i] for i in range(3)]
    return dict(id=_round_key(ordered,target,doc['period'],ref,doc.get('compared')),items=ordered,
                ref=ref,original=original,selected=target)


def _plain(x,n=150):
    if type(x)!=str or not x or x[0] in '=+@-' or len(x)>n or any(ord(c)<32 for c in x):
        raise ValueError("欄位格式待核對")
    return x
def _int(x,a,b):
    if type(x)!=int or not a<=x<=b:raise ValueError('數值超出範圍')
    return x
def _checked(q,m):
    if type(q)!=dict or set(q)-set('prefs targets layers step role symbol range theme n round_id restored stamp prefsFromPhoto'.split()): raise ValueError('只接受本案條件')
    layers=q['layers'];prefs=q['prefs'];targets=q['targets']
    if q['step'] not in ('goal','returns','loss','band','exact','theme','symbol','weightBand','weight','fund','amount','replace','result'):raise ValueError('步驟不符')
    if any(type(v)!=dict for v in (layers,prefs,targets)) or set(layers)!=set(ROLES) or set(targets)-set(ROLES):raise ValueError('方案欄位不符')
    if sum(_int(n,0,100) for n in targets.values())>100:raise ValueError('超出100%')
    for r in ROLES:
        if type(layers[r])!=dict or sum(_int(n,1,100) for n in layers[r].values())>targets.get(r,0):raise ValueError('標的比重錯誤')
        if any(m['catalog'].get(k,{}).get('role')!=r for k in layers[r]):raise ValueError('候選標的不符')
    for k,v in prefs.items():
        if k=='replace':
            if type(v)!=list or len(v)>120 or len(set(v))!=len(v):raise ValueError('換出資料待核')
            for line in v:_plain(line,200)
        elif k not in ('goal','returns','loss','fund','amount') or v not in m['questions'][k][1]: raise ValueError('答案不在選項中')
    if q['step']=='result':
        if not plans.complete(q) or set(('goal','returns','loss','fund'))-set(prefs):raise ValueError('完成條件不足')
        f=m['questions']['fund'][1].index(prefs['fund'])
        if ('replace' in prefs)!=(f in (2,3)) or ('amount' in prefs)!=(f in (1,3)):raise ValueError('資金安排缺漏')
    if q.get('role',ROLES[0]) not in ROLES or q.get('symbol') and m['catalog'].get(q['symbol'],{}).get('role')!=q.get('role'):raise ValueError('層級或標的不符')
    if 'theme' in q and q['theme']!='看全部' and q['theme'] not in m['themes']:raise ValueError('主題不符')
    if 'range' in q:
        a,b=q['range'];_int(a,0,100);_int(b,a,100)
    if q['step'] in ('weight','weightBand','exact') and ('range' not in q or (q['step']!='exact' and not q.get('symbol'))):raise ValueError('分配範圍缺漏')
    if q['step'] in ('band','exact','theme','symbol','weight','weightBand') and q.get('role') not in ROLES:raise ValueError('缺層級')
    if 'n' in q:_int(q['n'],0,99999)
    for k in ('round_id','restored','stamp'):
        if k in q:_plain(q[k])
    if 'stamp' in q:
        ts=datetime.fromisoformat(q['stamp'])
        if ts.utcoffset()!=timedelta(hours=8):raise ValueError('作答時間應為台灣時間')
    if 'prefsFromPhoto' in q and type(q['prefsFromPhoto'])!=bool:raise ValueError('條件來源錯誤')
    return q

def _local_text(iso):
    return datetime.fromisoformat(iso).astimezone(TW).strftime('%Y年%m月%d日 %H:%M:%S')
def _metrics(stamp,title,q,record,m):
    w=plans.weights(q)
    if not plans.complete(q):return []
    out=[]
    for c in m['cases']:
        base=[_local_text(stamp),title,c['name'],c['start'],c['end'],'股票部位（新台幣）']
        legs={k:c['legs'].get(k,{}) for k in w}
        gaps=[k for k,l in legs.items() if l.get('issue') or not l.get('v') or None in l['v']]
        if gaps:continue
        vv=[sum(w[k]/100*l['v'][j]/m['scale'] for k,l in legs.items()) for j in range(len(c['dates']))]
        out.append(_stats_row(c,base,vv,legs,record))
    return out

def _stats_row(c,base,vv,legs,record):
    r=[b/a-1 for a,b in zip(vv,vv[1:])]
    high=0;dd=0
    for x in vv:
        high=max(x,high);dd=min(dd,x/high-1)
    annual=[None]*4
    if c.get('year') and not c.get('short'):
        ans=calc.simulate({'mix':100},{'mix':('TWD',dict(zip(c['dates'],vv)))})
        annual=[ans.get(s) for s in ('年化波動率','Sharpe','Sortino','Calmar')]
    basis='、'.join(sorted(set('價格報酬' if l.get('basis')=='price' else '還原行情' for l in legs.values() if l.get('basis')!='cash')))
    return base+[vv[-1]/vv[0]-1,dd,statistics.stdev(r),min(r),1/(1+dd)-1]+annual+[basis,record]

# Use verified MAIN for the same comparison shown on the screen. Only
# calculated statistics and a digest are archived, never the ledger.
def _weighted_rows(parts,scale,total):
    raw=[(k,w*total//scale,w*total%scale) for k,w in parts]
    extra=total-sum(v for k,v,_ in raw)
    if not raw or not 0<=extra<len(raw):raise ValueError('配置加總待核對')
    winner=set(sorted(range(len(raw)),key=lambda i:-raw[i][2])[:extra])
    return [(k,v+int(i in winner)) for i,(k,v,_) in enumerate(raw) if v or i in winner]

def _seven_metrics(stamp,batch,m,bench,archive):
    if (not bench or batch['original'].get('狀態')!='已生效'
            or not all(plans.complete(q) for q in batch['items'])):return []
    target=bind_target(batch['original'],bench,archive)
    lines=target.get('lines',[])
    stock=[l for l in lines if l['kind']=='STOCK']
    fixed=[(l['key'],l['units']) for l in lines if l['kind']!='STOCK']
    equity=sum(l['units'] for l in stock)
    if not equity:return []
    others=[plans.weights(q) for q in batch['items']]+[{s:100} for s in ['QQQ','VT','VOO']]
    labels=['原正式目標',*plans.SLOTS,'QQQ','VT','VOO']
    result=[]
    for c in m['cases']:
        need={item.get('annual_key') for item in stock}.union(*(w.keys() for w in others))
        c=_common(c,need)
        if c is None:continue
        legs={**c['legs'],**target.get('legs',{}).get(c['id'],{})}
        def valid(k):
            l=legs.get(k) or {}
            v=l.get('v') or []
            return not l.get('issue') and len(v)==len(c['dates']) and len(v)>2 and v[0]==m['scale'] and all(isinstance(n,(int,float)) and math.isfinite(n) and n>0 for n in v)
        whole=not c.get('year') and all(valid(k) for k,v in fixed)
        if whole:
            original=[(l['key'],l['units']) for l in lines]
        else:
            key='annual_key' if c.get('year') else 'key'
            if not all(l.get(key) for l in stock):continue
            original=_weighted_rows([(l[key],l['units']) for l in stock],equity,10**6)
        sets=[original]+[_weighted_rows(w.items(),100,equity if whole else 10**6)+(fixed if whole else []) for w in others]
        if not all(valid(k) for parts in sets for k,u in parts):continue
        for name,parts in zip(labels,sets):
            assert sum(u for _,u in parts)==10**6
            vv=[sum(u*(legs[k]['v'][j]/m['scale']) for k,u in parts)/10**6 for j in range(len(c['dates']))]
            base=[_local_text(stamp),name,c['name'],c['start'],c['end'],'整戶（新台幣）' if whole else '股票部位（新台幣）']
            result.append(_stats_row(c,base,vv,{k:legs[k] for k,u in parts},batch['id']))
    return result

def _record(v,stamp,origin):
    p=v['plan'];pref=p['prefs']
    parts=['、'.join(k+' '+str(n)+'%' for k,n in p['layers'][r].items()) or ('尚待補齊' if v.get('partial') else '0%' if r in p['targets'] and not p['targets'][r] else '待選') for r in ROLES]
    d=(date.fromisoformat(v['date'][:10])-date(1899,12,30)).days
    return [d,v['label'],v['status'],*[pref.get(k) for k in ('goal','returns','loss','fund','amount')],('、'.join(pref['replace']) or '保留全部') if 'replace' in pref else None,*parts,None if v.get('partial') else sum(plans.weights(p).values())/100,'是' if v.get('target')==plans.SLOTS.index(v['label']) else None,origin,_local_text(stamp),v['id'],_json(v),p.get('restored')]
def _append(path,rows,changes,metrics,folder):
    path=Path(path).resolve()
    expected=_digest(path)
    reader=calc.reader_module()
    plans.read_progress(path,'mou',reader)
    src=reader.read_xlsx(path)
    dest=Path(folder).resolve()/('mou03-'+uuid.uuid4().hex+'.xlsx')
    tables={TABLE:rows,'作答明細':changes,'比較紀錄':metrics}
    with tempfile.TemporaryDirectory() as tmp:
        script=Path(tmp)/'append.mjs';script.write_text(WRITER,encoding='utf-8')
        cfg=Path(tmp)/'batch.json';cfg.write_text(_json(dict(input=str(path),output=str(dest),tables=tables)),encoding='utf-8')
        sub=subprocess.run([os.environ.get('CODEX_PRIMARY_RUNTIME_NODE','node'),str(script),str(cfg)],capture_output=True)
        if sub.returncode:raise RuntimeError(sub.stderr.decode(errors='replace')[-560:])
    if expected!=_digest(path):raise ValueError('來源已變更，請重讀')
    check=reader.read_xlsx(dest)
    for name,t in src.sheets.items():
        rr=check.sheets[name]
        if (t.headers!=rr.headers or t.rows!=rr.rows[:len(t.rows)]):raise ValueError('既有內容待核 '+name)
    for name,content in tables.items():
        if len(_rows(check,name))!=len(_rows(src,name))+len(content):raise ValueError('筆數待核 '+name)
    verified=from_book(dest,_digest(dest))
    if [r['id'] for r in verified['records'][:len(rows)]]!=[r[16] for r in rows[::-1]]:raise ValueError('版本讀回不一致')
    return dict(status='BACKUP_REQUIRED',file_id=FILE_ID,source=expected,output=str(dest),sha256=_digest(dest),ids=[r[16] for r in rows],changes=len(changes),comparisons=len(metrics))
def _authorized(menu,path,file_id):
    if file_id!=FILE_ID:raise PermissionError('請取 MOU 原進度簿')
    h=_select(menu,{})
    if h.get('key')!='home' or h.get('revision')!=_digest(path):raise ValueError('原串進度與檔案不一致')
    return from_book(path,h['revision'])
def prepare_excel(menu,path,file_id,message,*,template=None,folder=None,bench=None,archive=None):
    prev=_authorized(menu,path,file_id)
    if not message.startswith('03 存入Excel ') or len(message)>500000:raise ValueError('請用 03 完整存檔內容')
    doc=json.loads(message.split(' ',2)[2])
    if set(doc)-{'target_ref','compared'}!={'v','base','plans','log','draft','period'} or doc['v']!=6:raise ValueError('版本不符')
    if doc['draft'] is not None:_int(doc['draft'],0,2)
    html=Path(template or BASE/HTML).read_text()
    m=json.loads(html.split('<script id="market" type="application/json">')[1].split('</script>')[0])
    if m['version']!=VERSION or doc['period'] not in [c['id'] for c in m['cases']]:raise ValueError('試算來源錯誤')
    stamp=datetime.now(TW).isoformat(timespec='seconds')
    batch=_main_batch(menu,doc,m)
    if batch and batch.get('changed'):return dict(status='REFRESH_REQUIRED',revision=prev['revision'])
    compared=doc.get('compared')
    if 'compared' in doc:
        if not compared or not batch or any(q['step']!='result' for q in batch['items']):raise ValueError('三案尚未完成')
        keys=[_case_id(i,compared) for i in range(3)]
        if any(r['id']==batch['id'] and r['ids']==keys for r in prev['rounds']):
            return dict(status='ALREADY_IN_EXCEL',revision=prev['revision'],receipts=keys)
        if any(r['id'] in keys for r in prev['records']):raise ValueError('同秒另有不同方案，保留原案並重新取時')
        stamp=compared
    existing={r['id'] for r in prev['records']}
    rows=[];metrics=[];changes=[];current=[]
    for i,q,prior in doc['plans']:
        grouped=batch and not prior
        idx=plans.digest([batch['id'],i,q]) if grouped else plans.digest(['mou',i,q,doc['draft'] if not prior else None])
        if compared and grouped:idx=keys[i]
        if idx in existing:continue
        existing.add(idx)
        v=dict(id=idx,label=plans.SLOTS[i],date=q.get('stamp') or stamp,status=('已完成' if q['step']=='result' else '續做中'),past=prior,plan=q,target=-1 if prior or doc['draft'] is None else doc['draft'])
        if grouped:
            v.update(batch=batch['id'],official_ref=batch['ref'],saved_at=stamp,period=doc['period'])
            if compared:v.update(compared=compared,date=compared)
            current.append(v)
        if prior:v['status']='歷史草稿'
        rows.append(_record(v,stamp,'MOU 原對話 03'))
        metrics.extend(_metrics(stamp,v['label'],q,idx,m))
    if current:
        if len(current)!=3:raise ValueError('整輪資料不一致，請先讀回原簿')
        seven=_seven_metrics(stamp,batch,m,bench,archive)
        if seven:
            # One row per group in the common comparison, never three
            # extra stock-only duplicates next to seven household rows.
            ids={r['id'] for r in current}
            metrics=[r for r in metrics if r[-1] not in ids]+seven
        if _main_ref(_original(menu))!=batch['ref']:return dict(status='REFRESH_REQUIRED',revision=prev['revision'])
    if not doc['plans']:raise ValueError('尚無作答')
    if not rows:return dict(status='ALREADY_IN_EXCEL',revision=prev['revision'])
    if doc['base'] and doc['base']!=prev['revision']:return dict(status='REFRESH_REQUIRED',revision=prev['revision'])
    if not doc['base'] and any(prev['plans']):
        for row in rows:
            v=json.loads(row[17]);v['past']=True;v['status']='匯入留存（可叫回）';row[2]=v['status'];row[17]=_json(v)
    if _digest(path)!=prev['revision']:raise ValueError('請重新讀取')
    ids={r['紀錄識別'] for r in _rows(calc.reader_module().read_xlsx(path),'作答明細')}
    for j,(d,i,k,v) in enumerate(doc['log']):
        _int(i,0,2);_plain(k);_plain(v,160)
        if datetime.fromisoformat(d).utcoffset()!=timedelta(hours=8):raise ValueError('時間待核')
        idx=plans.digest([d,i,k,v,j])
        if idx in ids:continue
        changes.append([_local_text(d),plans.SLOTS[i],dict(goal='目標',returns='年化期望',loss='可承受跌幅',band='配置比例範圍',exact='配置比例',symbol='標的',theme='衛星方向',weightBand='單檔比例範圍',weight='單檔比例',fund='資金來源',amount='新增金額',replace='換出選擇').get(k,k),v,idx])
    saved=_append(path,rows,changes,metrics,folder or Path(path).parent)
    if current:
        saved["batch"]=batch["id"]
        check=from_book(saved["output"],saved["sha256"])
        _confirm_batch(check, saved, current, metrics)
    return saved

def _confirm_batch(book, saved, current=None, metrics=None):
    if not saved.get('batch'):return
    package=next((r for r in book['rounds'] if r['id']==saved['batch']),None)
    if not package:raise ValueError('本輪三案尚未全部讀回')
    if current:
        got={r['id']:r for r in book['records']}
        if any(got[r['id']]['plan']!=r['plan'] for r in current):raise ValueError('三案條件或標的不同')
        written=[r for r in metrics if r[-1]==saved['batch']]
        if len(written)!=len(package['metrics']):raise ValueError('歷史比較數目不同')
        for a,b in zip(written,package['metrics']):
            if a[1]!=b['方案'] or a[2]!=b['情境'] or any(abs(a[i]-b[k])>1e-9 for i,k in [(6,'期末報酬'),(7,'最大跌幅')]):
                raise ValueError('七案結果讀回不一致')
        saved['seven_rows']=len(written)
        saved['batch_signature']=plans.digest(package)
    elif plans.digest(package)!=saved.get('batch_signature'):raise ValueError('整輪比較讀回不一致')

def authorize_excel(menu,staged,live,live_id,backup,backup_id):
    current=_authorized(menu,live,live_id)
    if staged.get('status')!='BACKUP_REQUIRED' or staged['file_id']!=FILE_ID or not staged['ids']:raise ValueError('待存內容無效')
    if set(staged['ids'])<={r['id'] for r in current['records']}:
        _confirm_batch(current,staged)
        return {'status':'ALREADY_IN_EXCEL'}
    if current['revision']!=staged['source'] or not backup_id or backup_id==FILE_ID or _digest(backup)!=staged['source'] or _digest(staged['output'])!=staged['sha256']:raise ValueError('來源、備份或待存內容不符')
    return {'fileId':FILE_ID,'file_uri':staged['output'],'mime_type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}
def verify_excel(menu,staged,path,file_id):
    found=_authorized(menu,path,file_id)
    if not set(staged['ids'])<={r['id'] for r in found['records']}:raise ValueError('進度檔未讀到本次紀錄')
    _confirm_batch(found,staged)
    return dict(status='EXCEL_VERIFIED',revision=found['revision'],receipts=staged['ids'],file_id=FILE_ID)


def render_archive(menu,path,file_id,*,template=None):
    # Only the existing authenticated Work may supply a bound workbook.
    book=_authorized(menu,path,file_id)
    origin=Path(template or BASE/HTML).read_text(encoding="utf8")
    if origin.count(SLOT)!=1 or VERSION not in origin:raise ValueError('需原版 03 畫面')
    bound=dict(revision=book['revision'],excel=book,status='僅帶入原進度簿')
    return origin.replace(SLOT,SLOT.replace("{}",safe_json(bound)))


if __name__=="__main__":
    import sys
    build(*sys.argv[1:])

def compare_native(menu,path,file_id,*,template=None,bench=None,archive=None,period='drawdown-2026',compared=None,folder=None):
    """Read the same authenticated 03 answer history used by start_plans."""
    prev=_authorized(menu,path,file_id)
    rev,hist=plans.read_progress(Path(path),'mou',calc.reader_module())
    if rev!=prev['revision']:return dict(status='REFRESH_REQUIRED')
    state=plans.initial(hist)
    qs=[_view_plan(p) for p in state['plans']]
    missing=[plans.SLOTS[i] for i,q in enumerate(qs) if not plans.complete(q) or not {'goal','returns','loss','fund'}<=q['prefs'].keys()]
    if missing:return dict(status='INCOMPLETE',missing=missing)
    ts=compared or datetime.now(TW).isoformat(timespec='seconds')
    doc=dict(v=6,compared=ts,base=rev,target_ref=_main_ref(_original(menu)),period=period,log=[],draft=None,
             plans=[[i,dict(q,step='result'),False] for i,q in enumerate(qs)])
    return prepare_excel(menu,path,file_id,'03 存入Excel '+_json(doc),template=template,bench=bench,archive=archive,folder=folder)

def comparison_view(menu,path,bench,*,template=None,archive=None):
    page=render_work(menu,path,bench,template=template,archive=archive)
    start=SLOT.split('{}')[0]
    left,tail=page.split(start,1)
    body,right=tail.split('</script>',1)
    data=json.loads(body)
    data.update(showComparison=True,plans=data['excel']['plans'])
    return left+start+safe_json(data)+'</script>'+right
