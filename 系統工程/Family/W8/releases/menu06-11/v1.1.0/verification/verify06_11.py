"""Exercise all four original Work classes using independent synthetic ledgers."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from verify06_resume import load

TRADE = "2026-12-01T09:00:00Z"
SETTLE = "2026-12-03T09:00:00Z"
TRANSFER = "2026-12-03T10:00:00Z"
AFTER = "2026-12-03T11:00:00Z"
NOW = "2026-12-03T12:00:00Z"
SCOPE = dict(account_key="K", currency="TWD")
BASE = dict(source_reference="cash-baseline", account_key="K", currency="TWD")
MEMBERS = [("Arthur", "Arthur"), ("Joseph", "Joseph"), ("MOU", "mou"), ("Lilian", "Lilian")]
HERE = Path(__file__).resolve().parent


def case_fixture(path, client, alias):
    with sqlite3.connect(path) as db:
        for schema in ("portfolio-schema.sql", "cash-schema.sql"):
            db.executescript((HERE / schema).read_text())
        db.execute("INSERT INTO family_member_identity VALUES (?,?)", (client, alias))
        db.execute("INSERT INTO portfolio_account VALUES (?,?)", (client, "K"))
        db.executemany("INSERT INTO portfolio_instrument VALUES (?,?,?,?,?)",
                       [(client, "mock", "MOCK", "TEST", "TWD"),
                        (client, "other", "OTHER", "TEST", "TWD")])
        db.execute("INSERT INTO currency_registry VALUES ('TWD',2,'fixture-currency',?,'VERIFIED')", (TRADE,))
        db.execute("INSERT INTO cash_account_scope VALUES (?,'K','TWD','MATCHED','DOCUMENT','fixture-account',?)",
                   (client, TRADE))
    return path.read_bytes()


def balance_proof(ref, amount):
    return {**SCOPE, "as_of_utc": AFTER, "source_reference": "proof:" + ref,
            "includes_movement_reference": ref, "settled_cash_before_payable": amount,
            "pending_receivable": "0", "pending_payable": "0", "reserved": "0",
            "nonoverlap_evidence": "synthetic source"}


def fill(**extra):
    return {"event_kind": "FILLED_TRADE", "event_id": "sell-1", "source_reference": "trade-1",
            "event_occurred_at_utc": TRADE, **SCOPE, "ticker": "MOCK", "side": "SELL",
            "quantity": "100", "price": "1002", **extra}


def settlement(client, amount="100000", *, when=SETTLE, status="AVAILABLE"):
    return {**SCOPE, "trade_event_id": "sell-1", "trade_source_reference": "trade-1",
            "source_reference": "settle-1", "client_id": client, "status": status, "amount": "100000",
            "as_of_utc": SETTLE, "cash_observation": {
                "as_of_utc": when, "source_reference": "broker-cash-1", "reported_cash": amount,
                "reported_cash_basis": "GROSS_BEFORE_PAYABLE", "pending_receivable": "0",
                "pending_payable": "0", "reserved": "0", "nonoverlap_evidence": "synthetic settlement"}}


def disposition(withdrawn, retained, relation):
    data = dict(status="CONFIRMED", withdrawn=withdrawn, retained=retained)
    if withdrawn != "0":
        data["withdrawal"] = dict(source_reference="transfer-1", as_of_utc=TRANSFER, snapshot_relation=relation)
    return data


def _progress(folder):
    progress = {}
    opened = []

    class Target:
        def select(self, number):
            assert number == 3
            opened.append(number)
            return {"step": "現行配置沿用", "menu": 3}

    return opened, progress, lambda context: progress.get(context["handoff_key"]), lambda path: Target()


def exercise(cls, alias, index, folder, runtime, header, approval):
    client, file_id = "fam_" + f"{index:032x}", f"sealed-synthetic-{index}"
    lease = cls.household + "20000101000000"
    flow = load(runtime[6], "menu06_11_flow")
    prompts = load(runtime[6], "menu06_11_entry")
    writer_mod = load(runtime[6], "on_demand_drive_io")
    planned_handoff = load(runtime[6], "funding_handoff")
    live = folder / "initial.db"
    initial = case_fixture(live, client, alias)
    remote = folder / "readback.db"
    raw = initial
    seq = 0

    def write(number, record=None, *, request=None, stage=True):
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

    def go(response, writer):
        return flow.continue_target(writer, response, remote, file_id, build_target_menu=build,
                                    find_target_progress=lookup)

    def store(route, body):
        return write(11, fill(position_after="20", sale=dict(settlement=route,
                     disposition=body, evaluation_at_utc=NOW)))

    passed = []
    assert write(6)[0]["choices"] == ["入金", "出金"]
    assert write(6, {"direction":"DEPOSIT"}, request="PROMPT")[0]["choices"] == ["預定入金","實際入金"]
    passed.append("選單06入口")

    actual = {**BASE, "direction":"DEPOSIT", "deposit_type":"ACTUAL", "amount":"100000",
              "as_of_utc": TRANSFER,"evaluation_at_utc":NOW,
              "verified_post_balance": balance_proof(BASE["source_reference"], "100000")}
    opened, saved, lookup, build = _progress(folder)
    direct, d, writer = write(6, actual)
    assert d["business_result"]["balance_state"] == "ALREADY_REFLECTED", d
    assert go(direct, writer)["status"] == "TARGET_OPENED"
    assert sql("SELECT COUNT(*) FROM funding_source") == [(1,)]
    passed.append("直接實際入金")

    fresh()
    opened, saved, lookup, build = _progress(folder)
    planned = {**BASE, "source_id":"original-plan", "direction":"DEPOSIT", "deposit_type":"PLANNED",
               "as_of_utc":TRADE, "amount":"100000"}
    response, _, writer = write(6, planned, request="original-plan-request")
    old = planned_handoff.start_target_after_funding(writer, response, remote, file_id, account_key="K",
                find_target_progress=lookup, build_target_menu=build)
    saved[old["handoff_key"]] = dict(handoff_key=old["handoff_key"], target_menu={"step":"原進度"})
    converted = {**actual, "source_reference":"actual-confirmation", "planned_source_reference":BASE["source_reference"],
                 "verified_post_balance":balance_proof("actual-confirmation","100000")}
    response, d, writer = write(6, converted)
    resumed = go(response, writer)
    assert resumed["target_menu"]["step"] == "原進度" and opened == [3], (resumed,d)
    r, d, writer = write(6, planned, request="original-plan-request")
    assert d["status"] == "FUNDING_PLAN_CONVERTED" and go(r, writer)["target_menu"]["step"] == "原進度", d
    assert sql("SELECT source_id,source_state FROM funding_source") == [("original-plan","CONFIRMED_IN_ACCOUNT")]
    passed.append("預定轉實際續原03")

    withdraw = {**SCOPE, "direction":"WITHDRAWAL", "amount":"30000", "as_of_utc":TRANSFER,
                "evaluation_at_utc":NOW, "source_reference":"direct-out",
                "verified_post_balance":balance_proof("direct-out","70000")}
    _, d, _ = write(6, {**withdraw,"transfer_status":"PLANNED"})
    assert not d.get("writeback_plan") and d["status"] == "CASH_MOVEMENT_PENDING"
    r, d, writer = write(6, withdraw)
    assert go(r, writer)["status"] == "NO_TARGET_HANDOFF"
    assert write(11,{**withdraw,"event_kind":"CASH_MOVEMENT"})[1]["business_result"]["movement_id"] == d["business_result"]["movement_id"]
    assert sql("SELECT COUNT(*) FROM family_cash_movement") == [(2,)]
    passed.append("直接出金與11重送")

    fresh()
    def positions(reference, ticker, count, when):
        return dict(event_kind="CURRENT_HOLDINGS", source_reference=reference, as_of_utc=when,
                    account_key="K", positions=[dict(ticker=ticker,quantity=count)])
    write(11, positions("other","OTHER","8",TRADE))
    write(11, positions("partial","MOCK","25",SETTLE))
    assert sql("SELECT instrument_key,quantity_decimal FROM portfolio_position ORDER BY instrument_key") == [("mock","25"),("other","8")]
    passed.append("部分持倉保留他項")
    assert write(11, {"event_kind":"UNFILLED_ORDER"})[1]["status"] == "ORDER_NOT_FILLED"
    passed.append("未成交不記")
    r, d, writer = write(11, fill(event_id="buy-1",source_reference="buy-1",side="BUY"))
    assert d["business_result"]["holdings_state"] == "NEEDS_REVIEW" and go(r, writer)["status"] == "NO_TARGET_HANDOFF"
    assert sql("SELECT COUNT(*) FROM portfolio_position") == [(2,)]
    passed.append("僅成交未核股數與買入")

    fresh()
    sale = dict(settlement=settlement(client,status="PENDING"), evaluation_at_utc=NOW)
    _, d, _ = write(11, fill(sale=sale))
    assert d["disposition"]["status"] == "WAIT_SETTLEMENT" and sql("SELECT COUNT(*) FROM portfolio_event") == [(1,)]
    assert sql("SELECT COUNT(*) FROM cash_balance_snapshot") == [(0,)]
    passed.append("賣出未交割先記成交")

    fresh()
    opened, saved, lookup, build = _progress(folder)
    r,d,writer = store(settlement(client),None)
    assert d["disposition"]["status"] == "WAIT_DISPOSITION"
    assert sql("SELECT COUNT(*) FROM cash_balance_snapshot") == [(0,)]
    planned_only = dict(status="PLANNED",withdrawn="30000",retained="70000")
    _,d,_ = store(settlement(client),planned_only)
    assert d["disposition"]["status"] == "WAIT_WITHDRAWAL" and not d.get("writeback_plan")
    r,d,writer = store(settlement(client),disposition("0","100000",None))
    assert go(r,writer)["status"] == "TARGET_OPENED"
    assert not sql("SELECT name FROM sqlite_schema WHERE name='family_cash_movement'")
    passed.append("未知與計畫去向及全留")

    fresh()
    r,d,writer = store(settlement(client,"0",when=AFTER),disposition("100000","0","AFTER"))
    assert d["disposition"]["withdrawal_result"]["balance_state"] == "ALREADY_REFLECTED",d
    assert go(r,writer)["status"] == "WITHDRAWAL_RECORDED"
    assert sql("SELECT COUNT(*) FROM cash_balance_snapshot") == [(1,)]
    passed.append("全領與已扣過")

    fresh()
    opened, saved, lookup, build = _progress(folder)
    r,d,writer = store(settlement(client),disposition("30000","70000","BEFORE"))
    assert d["disposition"]["withdrawal_result"]["balance_state"] == "APPLIED", d
    first_key = go(r,writer)["handoff_key"]
    saved[first_key] = dict(handoff_key=first_key,target_menu={"step":"原比例，未存新版"})
    r,d,writer = store(settlement(client),disposition("30000","70000","BEFORE"))
    assert not d.get("writeback_plan") and go(r,writer)["target_menu"]["step"] == "原比例，未存新版",d
    assert opened == [3] and sql("SELECT COUNT(*) FROM family_cash_movement") == [(1,)]
    assert sql("SELECT COUNT(*) FROM portfolio_event") == [(1,)]
    assert sql("SELECT quantity_decimal FROM portfolio_position WHERE instrument_key='mock'") == [("20",)]
    altered = disposition("10000","90000","BEFORE")
    altered["withdrawal"]["source_reference"] = "different"
    r,d,writer = store(settlement(client),altered)
    assert go(r,writer)["status"] == "WAIT_ORIGINAL_WITHDRAWAL" and not d.get("writeback_plan")
    snapshot = sql("SELECT cash_snapshot_id FROM cash_balance_snapshot ORDER BY as_of_utc DESC, version DESC LIMIT 1")[0][0]
    observed = approval.account_cash_view(remote, {"source_sha256":sha256(raw).hexdigest(),"client_id":client},
                                         {"client_id":client,"account":"K","currency":"TWD"}, snapshot)
    assert observed["available_minor"] == 7_000_000, observed
    passed.append("部分領回重送與原04讀70000")
    return passed


def main():
    args = argparse.ArgumentParser(description=__doc__)
    for name in ("entries", "lease", "archive", "menu04"):
        args.add_argument(f"--{name}", type=Path, required=True)
    args = args.parse_args()
    root = args.archive
    family = Path("系統工程/Family")
    runtime = {6: root / "runtime/core" / family, 11: root / "runtime/record" / family}
    sys.path[:0] = [str(args.entries), str(args.lease), str(args.menu04 / "W5"), str(args.menu04 / "W7"), str(args.menu04 / "W8")]
    from family_conversation_lease import RECEIPT_HEADER
    from menu04_account_approval import account_cash_view
    approval = SimpleNamespace(account_cash_view=account_cash_view)
    results = {}
    with TemporaryDirectory(prefix="menu06-11-isolated-") as temp:
        for index,(member,alias) in enumerate(MEMBERS,1):
            path = Path(temp) / member
            path.mkdir()
            cls = getattr(__import__(member.lower() + "_menu_entry"), member + "Work")
            results[member] = exercise(cls,alias,index,path,runtime,RECEIPT_HEADER,approval)
    print(json.dumps(results,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
