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
HTML = "MOU-Menu03-Front-v5.html"
SLOT = '<script id="work" type="application/json">{}</script>'
VERSION = "MOU.Menu03.5.0"
ROLES = list(plans.ROLES)

def safe_json(v):
    return json.dumps(v, ensure_ascii=False, separators=(",",":"), allow_nan=False).replace("<","\\u003c")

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
    return by_ticker, meta, parts, supplemental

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
        if record.get("basis") != (listing, currency, "Adj Close", prices.PROVIDER):
            continue
        rows={d:p for d,p in record["series"][1].items() if packaged["from"]<=d<=case["end"]}
        if rows:
            extras[stress.asset_key(part)] = dict(rows=rows,calendar=part["calendar"],
                listing=listing,currency=currency,basis="total_return",source=prices.PROVIDER)
    stress.merge_asset_history(data["assets"],extras,calendars,case)
    return dates, calendars, data

def curves(parts, supplemental):
    """Build the USD/TWD and session-aligned legs with the published Python.
    Each leg starts at one. The UI weights these same daily values at selection.
    """
    out=[]
    for case in stress.cases()["cases"]:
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

def build(template, pool, bench, archive, output):
    catalog,meta,parts,supp=inputs(pool,bench,archive)
    data=dict(version=VERSION,questions={k:v[:2] for k,v in guide.QUESTIONS.items() if k in ("goal","returns","loss","fund","amount","replace")},
              roles=ROLES,slots=plans.SLOTS,bands=plans.BANDS,themes=plans.THEMES,catalog=catalog,
              cases=curves(parts,supp),scale=10**11,caption=stress.CAPTION)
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
                exchange_code=line["掛牌"],quote_currency=line["幣別"]),u,meta,prices.LISTINGS,prices.lookup_symbol)
        if part["kind"]!=kind:
            return {**bound,"status":"正式目標分類待核"}
        parts[key]=part
        lines.append(dict(key=key,symbol=ticker,kind=kind,units=u))
    if sum(v["units"] for v in lines)!=10**6:
        raise ValueError("目標配置合計待核")
    symbols=[p["ticker"] for p in parts.values() if p["ticker"] in prices.LISTINGS]
    quotes=prices.reader(Path(archive))(symbols,with_evidence=True) if archive else {}
    bound.update(lines=lines,legs={c["id"]:c["legs"] for c in curves(parts,quotes)})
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
    bound["revision"]=plans.digest([bound["date"],bound["version"],bound.get("lines")])
    if progress_path and Path(progress_path).is_file():
        home=_select(menu,{})
        rev,history=plans.read_progress(Path(progress_path),"MOU",calc.reader_module())
        if home.get("revision")!=rev or home.get("key")!="home":
            raise ValueError("本輪 03 進度版本已更動")
        state=plans.initial(history)
        bound["revision"]=plans.digest([rev,bound["revision"]])
        bound["plans"]=[_view_plan(p) for p in state["plans"]]
        bound["history"]=[dict(label=v["當時方案"],date=v["時間"],plan=_view_plan(v["配置"]))
                         for v in plans.old_versions(history)[:20]]
        if state.get("final"):
            bound["previousChoice"]={"label":state["final"]["方案"],"plan":_view_plan(state["final"]["配置"])}
        if state.get("step")=="replace":
            rq=_select(menu,{"action":"start_plans"})
            if rq.get("key")=="replace" and rq.get("revision")==rev:
                bound["holdings"]=list(dict.fromkeys([*rq.get("已勾選",[]),
                    *(x for x in rq["選項"] if x not in ("保留全部","完成換出選擇","暫存並回三方案"))]))
        if all(plans.complete(p) for p in state["plans"]):
            results=compare_saved(menu)
            if isinstance(results,list):
                bound["saved"]={r["代碼"]:[{k:v for k,v in row.items() if k in (
                    "代碼","名稱","期末報酬百分比","最大回撤百分比","期末金額","高點日期","低點日期",
                    "狀態","報酬口徑","主要缺項")} for row in r["七組"]] for r in results}
        if _select(menu,{}).get("revision")!=rev:
            raise ValueError("本輪 03 進度更新，請重新取得原件")
    if _original(menu)!=official:
        raise ValueError("正式配置更新，請重新讀取")
    text=Path(template or BASE/HTML).read_text(encoding="utf-8")
    if text.count(SLOT)!=1 or VERSION not in text:
        raise ValueError("請使用未帶入任何戶別資料的 v5 原始頁面")
    return text.replace(SLOT,SLOT.replace("{}",safe_json(bound)))

def formal_preview(menu):
    """Forward the original verified preview, including its native adoption
    option and exposure breakdown. Never accept an adoption command here."""
    return _select(menu,{"action":"account_preview"})

if __name__=="__main__":
    import sys
    build(*sys.argv[1:])
