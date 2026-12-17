from decimal import Decimal
from verify06_11 import MEMBERS, case_fixture, fill, load, SETTLE
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from datetime import datetime
from unittest.mock import patch
from hashlib import sha256
import sqlite3,sys

def exercise(cls,alias,index,folder,runtime,header):
    client, file_id = "fam_" + f"{index:032x}", f"sealed-synthetic-{index}"
    lease = cls.household + "20000101000000"
    flow = load(runtime[6], "menu06_11_flow")
    prompts = load(runtime[6], "menu06_11_entry")
    entry = sys.modules[cls.__module__]
    if hasattr(entry, "interface"):
        old_menu = entry.interface("Menu", "")
        new_menu = prompts.interface(entry, "Menu", "")
        assert [item for item in new_menu["items"] if item["number"] == "06"][0]["label"] == prompts.MENU06_LABEL
        assert [item for item in new_menu["items"] if item["number"] != "06"] == [
            item for item in old_menu["items"] if item["number"] != "06"]
        guide = "06｜投資資金進出"
        assert prompts.interface(entry, "操作小幫手", guide) == entry.interface("操作小幫手", guide)
    writer_mod = load(runtime[6], "on_demand_drive_io")
    live = folder / "initial.db"
    initial = case_fixture(live, client, alias)
    remote = folder / "readback.db"
    raw = initial
    seq = 0

    def write(number, record=None, *, request=None, stage=True, intake=None):
        nonlocal raw, seq
        seq += 1
        work = cls(number, latest_receipt=f"{header}\n{lease}",
                   github_login={"encoding": "utf-8", "sha": "isolated", "content": f"Key {lease}\nStatus 登入\n"},
                   files=SimpleNamespace(client_id=client, ledger_id=file_id,
                                         writeback_document_id=f"synthetic-writer-{index}"))
        writer = writer_mod.for_project(work, login_account=cls.user_id, client_id=client,
                                        file_id=file_id, family_alias=alias)
        options = dict(work_dir=folder / str(seq), load_runtime=runtime.__getitem__,
                       fetch_drive=lambda key: {"id": file_id, "bytes": raw})
        payload = (None if record is None else record if request == "PROMPT" else
                   dict(request_id=request or f"req-{seq}", owner_confirmed=True, record=record))
        clock = intake or ((record or {}).get("buy_cash") or {}).get("evaluation_at_utc")
        if clock is None and (record or {}).get("event_kind") == "FILLED_TRADE":
            clock = record["event_occurred_at_utc"]

        class TestClock(datetime):
            @classmethod
            def now(cls, tz=None):
                value = datetime.fromisoformat(clock)
                return value.astimezone(tz) if tz else value.replace(tzinfo=None)

        if clock is None:
            response = prompts.run(work, payload=payload, **options)
        else:
            with patch("datetime.datetime", TestClock):
                response = prompts.run(work, payload=payload, **options)
        result = response.get("result", response)
        if "writeback_plan" in result:
            assert response["status"] == "DB_WRITEBACK_REQUIRED", response
            assert work.writeback(response, runtime[6] / "W8/on_demand_drive_io.py").checks
            candidate = Path(result["writeback_plan"]["candidate"]["path"]).read_bytes()
            if stage:
                raw = candidate
                remote.write_bytes(raw)
                writer.verify_readback(result["writeback_plan"], remote, file_id, result["readback_checks"])
        return response, result, writer

    def sql(query):
        with sqlite3.connect(remote) as db:
            return db.execute(query).fetchall()

    def fresh():
        nonlocal raw
        raw = initial
        remote.write_bytes(raw)

    def check(n):
        rows=sql("""SELECT e.event_id,q.after_value,p.after_value FROM portfolio_event e
          JOIN portfolio_event_change q USING(client_id,event_id)
          JOIN portfolio_event_change p USING(client_id,event_id)
          WHERE e.event_kind='BUY' AND q.field_name='filled_quantity' AND p.field_name='filled_price'""")
        total=sum(Decimal(q)*Decimal(p) for _,q,p in rows)
        marks=sql('SELECT count(*) FROM cash_balance_snapshot')[0][0]
        assert len(rows)==n and total==1000*n and marks==n,(rows,marks)
        return [len(rows),str(total),marks]
    def submit(rec,expect,stored=True):
        before=raw
        r,d,_=write(11,rec)
        b=d['business_result']
        assert b['event_id']==expect and bool(d.get('writeback_plan'))==stored,(b,d.get('status'))
        if not stored: assert b['already_recorded'] and raw==before
        return b
    fresh()
    if len(sys.argv)==6:
        # Two independently supplied copies of one synthetic receipt.
        def document(path):
            return 'sha256:'+sha256(Path(path).read_bytes()).hexdigest()+':page:1:row:01'
        ref=document(sys.argv[4])
        assert ref==document(sys.argv[5])
    else:
        ref='voucher:one-file:row:1'
    original=fill(side='BUY',event_id='first',source_reference=ref,quantity='10',price='100')
    again=dict(original,event_id='next')
    first=submit(original,'first')
    submit(original,'first',False)
    b=submit(again,'first',False)
    assert first['cash_after_buy']['cash_snapshot_id']==b['cash_after_buy']['cash_snapshot_id']
    replay=check(1)
    for edit in [dict(price='101'),dict(quantity='9'),dict(ticker='OTHER'),dict(event_occurred_at_utc=SETTLE)]:
        before=raw
        try: write(11,dict(again,**edit))
        except ValueError as e: assert str(e)=='MENU11_SOURCE_ROW_FACTS_CONFLICT',str(e)
        else: raise AssertionError('conflict accepted')
        assert raw==before
        check(1)
    late=dict(again,position_after='18',position_as_of_utc=SETTLE)
    pos=submit(late,'first')
    assert pos['position_updated'],pos
    submit(dict(late,event_id='third'),'first',False)
    assert sql('SELECT quantity_decimal FROM portfolio_position')==[('18',)]
    check(1)
    submit(dict(again,source_reference=ref.rsplit(':',1)[0]+':02'),'next')
    distinct=check(2)
    fresh()
    submit(dict(original,broker_execution_id='exec-a'),'first')
    submit(dict(again,broker_execution_id='exec-a',source_reference='new-image'),'first',False)
    check(1)
    submit(dict(again,broker_execution_id='exec-b'),'next')
    check(2)
    fresh()
    for rec in [original,again]:submit(dict(rec,source_reference='statement.png'),rec['event_id'])
    check(2)
    fresh()
    submit(original,'first')
    independent=dict(account_key='K',currency='TWD',client_id=client,source_reference='position-doc',
                     as_of_utc=SETTLE,positions=[dict(ticker='MOCK',quantity='18')])
    evidence=dict(again,position_evidence=independent)
    assert submit(evidence,'first')['holdings_state']=='VERIFIED'
    submit(dict(evidence,event_id='repost'),'first',False)
    assert sql('SELECT quantity_decimal FROM portfolio_position')==[('18',)]
    check(1)
    fresh()
    ref='proof/abc/page/4/line/8'
    submit(dict(original,source_reference=ref),'first')
    submit(dict(again,source_reference=ref),'first',False)
    check(1)
    submit(dict(again,source_reference=ref,account_key='OTHER-K'),'next')
    check(2)
    fresh()
    submit(original,'first')
    submit(dict(again,currency='USD'),'next')
    assert sql("SELECT count(*) FROM portfolio_event WHERE event_kind='BUY'")==[(2,)]
    print(cls.household,'PASS replay count/amount/marks',replay,'receipt',b['event_id'],'later position 18, conflicts 4 rejected, other rows',distinct,'broker, unqualified, account, currency OK')
if __name__=='__main__':
    rt=Path(sys.argv[1]).resolve()
    sys.path.insert(0,str(Path(sys.argv[2]).resolve()))
    from family_conversation_lease import RECEIPT_HEADER
    for i,(h,a) in enumerate(MEMBERS,1):
        if len(sys.argv)>3 and h!=sys.argv[3]:continue
        with TemporaryDirectory() as tmp:
            exercise(getattr(__import__(h.lower()+'_menu_entry'),h+'Work'),a,i,Path(tmp),{6:rt,11:rt},RECEIPT_HEADER)
