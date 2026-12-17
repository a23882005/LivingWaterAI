"""Menu 12 isolated two-round checks via the original project and workbook."""
import os
from pathlib import Path
from hashlib import sha256
from datetime import datetime
from unittest.mock import patch
from io import BytesIO
import sqlite3
import pytest
from openpyxl import load_workbook
from test_holdings_review import member_db
from test_menu12_complete_history import (Store, M, FakeFamilyLogin, DAYS, TECH, bench,
                                           raw, h, compare, hist)


@pytest.mark.parametrize("account", ["AR","JO","LI","MOU"])
@pytest.mark.parametrize("case", ["classified","explicit","alternate","exit","unknown","stock","fixed","fi","stale","legacy"])
def test_bond_history(member_db,tmp_path,account,case):
    symbol="00679B" if case in ("alternate","exit") else "00719B"
    if case=="stock":
        symbol="EQUITY2"
    book=load_workbook(BytesIO(bench(stable=True)))
    for row in list(book.worksheets[1].rows)[1:]:
        if row[5].value==DAYS[0]: row[3].value=.8 if row[1].value==TECH else .2
    if case in ("fi","stale"):
        book.worksheets[0].append(["FI.TEST","FI","債券"])
        book.worksheets[1].append([symbol,"FI.TEST","債券",1,"% of net assets",DAYS[0],
                  "https://example.invalid/fixed",None,"STALE" if case=="stale" else "VERIFIED",
                  None,"NOT_USED","KNOWN",None])
    evidence=raw(book)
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
            db.execute("delete from portfolio_position where instrument_key='UNKNOWN'")
            db.execute("update portfolio_instrument set ticker=?,instrument_type=? where instrument_key='UNKNOWN'",
                       (symbol,"BOND_ETF" if case=="explicit" else "ETF"))
            included=(n==0) if case in ("exit","legacy") else (n==1)
            db.execute("update portfolio_position set quantity_decimal=?",("500" if included else "1000",))
            if included:
                db.execute("INSERT INTO portfolio_position VALUES (?, 'US','UNKNOWN','500',?, 'fixture')",(client,utc))
        before=sha256(member_db.read_bytes()).hexdigest()
        def quote(snapshot):
            return dict(client_id=client,source_db_sha256=snapshot["source_sha256"],as_of_utc=utc,
                source_reference="synthetic-close",base_currency="TWD",fx={"USD":1},
                prices={k:dict(amount="100",currency="USD") for k in ("EXTRA","UNKNOWN")},
                asset_classes={"UNKNOWN":"BOND"} if case in ("classified","alternate","exit","legacy") else
                              {"UNKNOWN":"EQUITY"} if case=="stock" else {},
                verified_asset_groups={"UNKNOWN":"FIXED_INCOME"} if case=="fixed" else {})
        with patch.object(M,"_load",load):
            menu=M.build_project_menu(family_login=FakeFamilyLogin(account,client),project_name=alias,
               login_account=account,client_id=client,family_alias=alias,downloaded_db_path=member_db,
               verified_drive_sha256=before,official_drive_file_id="fixture",
               family12_downloaded_file_id="fixture",family12_valuation_provider=quote,
               family12_exposure={"benchmark":evidence,"store":store,"review_id":"review-"+str(n+1)})
            menu.login("synthetic-secret")
            r=menu.select(12)["result"]
        assert sha256(member_db.read_bytes()).hexdigest()==before
        assert r["exposure"]["status"]=="VERIFIED", r["exposure"].get("reason")
        assert r["exposure"]["rows"][0][6]==100000
        return r

    first=run(0)
    path=tmp_path/"history.xlsx"
    if case=="legacy":
        rows=list(map(list,h.read(store.raw,client)))
        for row in rows:
            row[4]="Family.Menu12.R7.6"
            if row[9]=="UNKNOWN": row[13]="ETF"
        from test_menu12_complete_history import workbook
        store.raw=h.merge(workbook(client),rows)
    path.write_bytes(store.raw)
    store.raw=path.read_bytes()
    before=h.read(store.raw,client)
    second=run(1)
    path.write_bytes(store.raw)
    saved=h.read(path.read_bytes(),client)
    assert [r for r in saved if r[1]=="review-1"]==before
    current=[r for r in saved if r[1]=="review-2"]
    screen=second["exposure"]["history_comparison"]
    readback=compare(current,before)
    def tech(c):
        assert c["prior_id"]=="review-1"
        assert [c[k][:10] for k in ("prior_at","current_at")]==DAYS[:2]
        return next(i for i in c["items"] if i["factor"]==TECH)
    item=tech(readback)
    assert tech(screen)==item
    assert hist.render(readback) in second["text"]
    pos=next(r for r in saved if r[14]=="部位" and r[9]=="UNKNOWN")
    assert (pos[10],pos[12],pos[28])==(symbol,50000,"USD")
    assert all(r[6]==100000 for r in saved)
    values=(item["before"],item["after"],item["difference_pp"])
    print(account,case,h.VERSION,screen["prior_at"],screen["current_at"],pos[13],
          values,item["reasons"],"Excel",sha256(store.raw).hexdigest())
    if os.environ.get("REPORT_DIR") and case=="classified":
        dest=Path(os.environ["REPORT_DIR"])
        dest.mkdir(exist_ok=True,parents=True)
        (dest/(account+".xlsx")).write_bytes(store.raw)
        (dest/(account+".txt")).write_text(second["text"])
    if case in ("unknown","stock","stale","legacy"):
        assert pos[13]=="ETF" and values[-1] is None and "資料涵蓋不同" in item["reasons"]
    else:
        assert pos[13]=="BOND_ETF"
        assert values==(("40.00%","80.00%","40.00") if case=="exit" else ("80.00%","40.00%","-40.00"))
        assert ("+40.00 個百分點" if case=="exit" else "-40.00 個百分點") in second["text"]
