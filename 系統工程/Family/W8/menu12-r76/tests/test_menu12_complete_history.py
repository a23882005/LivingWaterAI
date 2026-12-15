"""Explicit complete lists in round-by-round Menu 12 history."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from unittest.mock import patch
import sqlite3
import pytest
from test_household_exposure import Store
from test_holdings_review import member_db
from test_on_demand_project import M, FakeFamilyLogin
from io import BytesIO
from openpyxl import Workbook
import household_exposure as h
import menu12_history as hist

TECH, HEALTH, FIN = 'SECTOR.TECH','SECTOR.HEALTH','SECTOR.FIN'
NAMES = {TECH:"科技", HEALTH:"醫療", FIN:"金融"}
DAYS = ["2026-12-12", "2026-12-13", "2026-12-14"]
CASES = [(DAYS[0], {TECH: .20,HEALTH: .80}), (DAYS[1], {TECH: .80,FIN: .20}), (DAYS[2], {TECH: .60,HEALTH: .40})]
def raw(book):
    out = BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()
def bench(complete=True, stable=False):
    wb=Workbook()
    defs=wb.active; defs.title="Sheet3_曝險度項目定義"
    defs.append(["因子"]*8)
    for key,name in NAMES.items(): defs.append([key,"SECTOR",name,None,None,None,None,None])
    sheet=wb.create_sheet("Sheet4_標的曝險基準資料")
    sheet.append(["ticker","id","name","value","unit","date","url","_","status","conflict","aux","quality","Complete_Snapshot_Factors"])
    for day,weights in CASES:
        if stable and day==DAYS[1]: weights={TECH:.8,HEALTH:.2}
        partial_current=not complete and day==DAYS[2]
        if partial_current: weights={TECH:.6}
        for key, weight in weights.items():
            sheet.append(["SYNTHETF",key,NAMES[key],weight,"% of net assets",day,
                          "https://example.invalid/synthetic-complete-sector-disclosure",None,
                          "VERIFIED",None,"NOT_USED","KNOWN",None if partial_current else "|".join(weights)])
    return raw(wb)
def workbook(client):
    wb=Workbook()
    ws=wb.active; ws.title="本戶健檢"
    ws.append(["合成工作簿"]); ws.append(["本戶識別",client])
    return raw(wb)
def calculate(client, index, bench):
    day=DAYS[index]; cutoff=datetime.fromisoformat(day+"T12:00:00+00:00")
    ts=cutoff.isoformat()
    p=dict(client_id=client,account_key="BROKER-A",instrument_key="E-ONE",ticker="SYNTHETF",
           asset_type="ETF",status="HELD",currency="TWD",as_of_utc=ts,quantity=1000,
           market_value_base="100000",price_amount="100",fx_rate="1")
    view=dict(valuation=dict(status="VERIFIED",total="100000",known_subtotal="100000",
                             currency="TWD",as_of_utc=ts),positions=[p],cash=[])
    return h.calculate(client, "review-"+str(index+1), cutoff, {"version":1}, view, {}, bench)
def compare(rows, past):
    return hist.compare(rows,past,columns=h.COLUMNS,basis=h.BASIS,versions=h.READABLE_VERSIONS)

def test_complete_history_and_guardrails():
    client="isolated"
    b=bench()
    old, previous, current=[calculate(client,i,b) for i in range(3)]
    def deltas(rows,past):
        outcome=compare(rows,past)
        return outcome["prior_id"], {r["factor"]:r["difference_pp"] for r in outcome["items"]}
    expected={TECH:"-20.00",HEALTH:"40.00",FIN:"-20.00"}
    for past in (previous,old+previous):
        assert deltas(current,past)==("review-2",expected)
    for col,value in ((19,"% of fund"),(26,"單一標的"),(24,"歷史參考"),(25,"跨日補件")):
        altered=deepcopy(current)
        for row in altered:
            if row[14]=="產業":
                row[col]=value
        assert all(v is None for v in deltas(altered,previous)[1].values())
    partial=calculate(client,2,bench(complete=False))
    assert all(v is None for v in deltas(partial,previous)[1].values())
    stable=bench(stable=True)
    assert deltas(calculate(client,2,stable),calculate(client,1,stable))[1][TECH]=="-20.00"
    # Equivalent saved rows for a second ETF with country classifications.
    for group in (previous,current):
        for row in group:
            if row[10]=="SYNTHETF":
                row[10]="OTHERETF"
            if row[14]=="產業":
                row[14]="國家"
                row[15]=row[15].replace("SECTOR.","GEO.COUNTRY.")
                row[17]="OTHERETF"
    assert sorted(deltas(current,previous)[1].values())==sorted(expected.values())

@pytest.mark.parametrize("account", ["AR","JO","MOU","LI"])
def test_latest_complete_should_not_be_skipped(member_db,tmp_path,account):
    client="fam_"+sha256(account.encode()).hexdigest()[:32]
    alias=M.FAMILY_NAMES[account]
    with sqlite3.connect(member_db) as db:
        for name, in db.execute("select name from sqlite_master where type='table'").fetchall():
            db.execute(f'update "{name}" set client_id=?',(client,))
        db.execute('update family_member_identity set family_alias=?',(alias,))
        if account=="MOU":
            for table in ("final_target_version","final_target_allocation"):
                db.execute('update '+table+' set target_key="MAIN"')
        db.execute("delete from portfolio_position where instrument_key!='EXTRA'")
        db.execute("update portfolio_position set quantity_decimal='1000'")
        db.execute("update portfolio_instrument set ticker='SYNTHETF' where instrument_key='EXTRA'")
        db.execute('update cash_balance_snapshot set reported_cash_minor=0, normalized_settled_minor=0')
    store=Store(client)
    original_load=M._load
    def run(n):
        day=DAYS[n]
        utc=f"{day}T08:00:00Z"
        class FixedDate(datetime):
            @classmethod
            def now(cls,tz=None):
                hit=datetime.fromisoformat(day+"T12:00:00+00:00")
                return hit.replace(tzinfo=None) if tz is None else hit.astimezone(tz)
        def load(path,name):
            module=original_load(path,name)
            if path.name=="holdings_review.py":
                module.datetime=FixedDate
            return module
        with sqlite3.connect(member_db) as db:
            db.execute("update cash_balance_snapshot set as_of_utc=?",(utc,))
        before=sha256(member_db.read_bytes()).hexdigest()
        def quote(snapshot):
            return dict(client_id=client,source_db_sha256=snapshot["source_sha256"],as_of_utc=utc,
                source_reference="synthetic-close",base_currency="TWD",fx={"USD":1},
                prices={"EXTRA":dict(amount="100",currency="USD")})
        with patch.object(M,"_load",load):
            menu=M.build_project_menu(family_login=FakeFamilyLogin(account,client),project_name=alias,
               login_account=account,client_id=client,family_alias=alias,downloaded_db_path=member_db,
               verified_drive_sha256=before,official_drive_file_id="fixture",
               family12_downloaded_file_id="fixture",family12_valuation_provider=quote,
               family12_exposure={"benchmark":bench(),"store":store,"review_id":"review-"+str(n+1)})
            menu.login("synthetic-secret")
            r=menu.select(12)["result"]
        assert sha256(member_db.read_bytes()).hexdigest()==before
        assert r["exposure"]["status"]=="VERIFIED", r["exposure"].get("reason")
        assert r["exposure"]["rows"][0][6]==100000
        return r
    first=run(0)
    prev=run(1)
    previous_rows=h.read(store.raw,client)
    last=run(2)
    saved=h.read(store.raw,client)
    assert [row for row in saved if row[1]!="review-3"]==previous_rows
    run(2)
    assert h.read(store.raw,client)==saved
    groups=[[row for row in h.read(store.raw,client) if row[1]==f"review-{i}"] for i in (1,2,3)]
    import menu12_history
    assert all(menu12_history.Round(group,h.COLUMNS,h.BASIS).closed_scope("產業") for group in groups)
    history=last["exposure"]["history_comparison"]
    tech=next(row for row in history["items"] if row["factor"]==TECH)
    expected={TECH:"-20.00",FIN:"-20.00",HEALTH:"40.00"}
    assert history["prior_id"]=="review-2"
    assert {r["factor"]:r["difference_pp"] for r in history["items"]}==expected
    assert compare(groups[2],groups[1])["prior_id"]=="review-2"
    assert {r["factor"]:r["difference_pp"] for r in compare(groups[2],groups[1])["items"]}==expected
    assert "成分" in last["text"]

