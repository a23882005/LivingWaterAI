"""Exercise all four original Work classes using independent synthetic ledgers."""
import argparse
from copy import deepcopy
from datetime import datetime
from unittest.mock import patch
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
        db.executemany("INSERT INTO portfolio_account VALUES (?,?)",
                       [(client, "K"), (client, "OTHER-K")])
        db.executemany("INSERT INTO portfolio_instrument VALUES (?,?,?,?,?)",
                       [(client, "mock", "MOCK", "TEST", "TWD"),
                        (client, "other", "OTHER", "TEST", "TWD")])
        db.executemany("INSERT INTO currency_registry VALUES (?,2,'fixture-currency',?,'VERIFIED')",
                       [("TWD", TRADE), ("USD", TRADE)])
        db.executemany("INSERT INTO cash_account_scope VALUES (?,?,?,'MATCHED','DOCUMENT','fixture-account',?)",
                       [(client, "K", "TWD", TRADE), (client, "K", "USD", TRADE),
                        (client, "OTHER-K", "TWD", TRADE)])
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


def exercise(cls, alias, index, folder, runtime, header, approval, *, legacy_cash_clock=False,
             cash_fixtures=None, shared_sale_baseline=False, five_case_baseline=False,
             first_handoff_only=False, first_handoff_baseline=False,
             late_withdrawal_only=False, late_withdrawal_baseline=False):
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
        if clock is None and (record or {}).get("side") == "BUY":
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
    r, d, writer = write(6, {**planned, "source_id":"another-local-id"}, request="new-request-same-proof")
    assert d["status"] == "FUNDING_PLAN_CONVERTED" and not d.get("writeback_plan"), d
    assert go(r, writer)["target_menu"]["step"] == "原進度" and opened == [3]
    assert sql("SELECT COUNT(*) FROM _family_io_receipts") == [(1,)]
    assert sql("SELECT COUNT(*) FROM funding_source WHERE source_state='PLANNED'") == [(0,)]
    assert sql("SELECT amount_minor FROM family_cash_movement WHERE direction='DEPOSIT'") == [(10_000_000,)]
    fresh_plan = {**planned, "source_id":"new-plan", "source_reference":"separate-planning-proof"}
    r, d, writer = write(6, fresh_plan, request="new-request-new-proof")
    assert d.get("writeback_plan") and sql("SELECT source_id FROM funding_source WHERE source_state='PLANNED'") == [("new-plan",)]
    other_scope = {**planned, "source_id":"other-account-plan", "account_key":"OTHER-K"}
    r, d, writer = write(6, other_scope, request="other-account-same-proof")
    assert d.get("writeback_plan") and sql("SELECT account_key FROM funding_source WHERE source_id='other-account-plan'") == [("OTHER-K",)]
    passed.append("原憑證換請求號仍只續原03，真新計畫及他帳獨立")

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
    fresh()
    write(11, positions("other","OTHER","8",TRADE))
    independent = {**SCOPE, "client_id": client, "source_reference": "broker-holdings-1",
                   "as_of_utc": SETTLE, "positions": [{"ticker": "MOCK", "quantity": "100"}]}
    buy = fill(event_id="same-round-buy", source_reference="broker-buy-1", side="BUY",
               position_evidence=independent)
    response, result, writer = write(11, buy)
    assert result["business_result"]["holdings_state"] == "VERIFIED", result
    assert result["business_result"]["event_id"] == "same-round-buy"
    assert go(response, writer)["status"] == "NO_TARGET_HANDOFF"
    assert sql("SELECT instrument_key,quantity_decimal FROM portfolio_position ORDER BY instrument_key") == [("mock","100"),("other","8")]
    replay = write(11, buy)[1]
    assert not replay.get("writeback_plan") and replay["business_result"]["already_recorded"]
    assert replay["business_result"]["position_receipt"]["already_recorded"]
    assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(1,)]
    passed.append("成交與獨立持倉同輪存入且重送不重記")

    bad_evidence = (None, {"account_key":"WRONG"}, {"client_id":"OTHER"},
                    {"as_of_utc":"2026-11-30T09:00:00Z"},
                    {"positions":[{"ticker":"OTHER","quantity":"100"}]},
                    {"positions":[{"ticker":"MOCK","quantity":"invalid"}]})
    for change in bad_evidence:
        fresh()
        missing_or_wrong = None if change is None else {**independent, **change}
        _, result, _ = write(11, {**buy, "position_evidence":missing_or_wrong})
        assert result["business_result"]["holdings_state"] == "NEEDS_REVIEW", result
        assert sql("SELECT event_kind FROM portfolio_event") == [("BUY",)]
        assert sql("SELECT COUNT(*) FROM portfolio_position") == [(0,)]
        _, result, _ = write(11, buy)
        assert result["business_result"]["holdings_state"] == "VERIFIED"
        assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(1,)]
        assert sql("SELECT quantity_decimal FROM portfolio_position") == [("100",)]
    passed.append("缺漏或不符股數待核而成交保留，可補件")

    def sale_for(index, amount, retained, *, receipt_total=None):
        scoped = settlement(client, "200000")
        event_id, reference = f"sell-{index}", f"trade-{index}"
        scoped.update(trade_event_id=event_id, trade_source_reference=reference,
                      source_reference=f"settle-{index}")
        body = disposition(amount, retained, "BEFORE")
        if receipt_total is not None:
            body["withdrawal"]["receipt_amount"] = receipt_total
        if index > 1:
            scoped.pop("cash_observation")
            scoped["verified_cash_snapshot_id"] = sql("SELECT cash_snapshot_id FROM cash_balance_snapshot WHERE source_reference='broker-cash-1'")[0][0]
        return fill(event_id=event_id, source_reference=reference,
                    sale=dict(settlement=scoped, disposition=body, evaluation_at_utc=NOW))

    def latest_cash():
        return sql("""SELECT available_minor FROM cash_available_view
                      ORDER BY as_of_utc DESC, version DESC LIMIT 1""")[0][0]

    fresh()
    opened, saved, lookup, build = _progress(folder)
    first = sale_for(1,"30000","70000")
    response, result, writer = write(11, first)
    assert result["disposition"]["withdrawal_result"]["balance_state"] == "APPLIED", result
    original = go(response, writer)
    saved[original["handoff_key"]] = {**original, "target_menu": {"step":"原03"}}
    second = sale_for(2,"30000","70000")
    response, result, writer = write(11, second)
    rejected = result["disposition"]
    assert rejected["status"] == "WAIT_WITHDRAWAL_ALLOCATION", result
    assert rejected["already_allocated_minor"] == 3_000_000
    assert go(response, writer)["status"] == "WAIT_WITHDRAWAL_ALLOCATION"
    assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='SELL'") == [(2,)]
    assert sql("SELECT COUNT(*) FROM _family_menu11_sale_withdrawal") == [(1,)]
    response, result, writer = write(11, first)
    assert go(response, writer)["status"] == "TARGET_RESUMED" and opened == [3]
    assert not result.get("writeback_plan") and latest_cash() == 17_000_000
    assert sql("SELECT amount_minor FROM family_cash_movement") == [(3_000_000,)]
    passed.append("同一出金收據全額認領只接受一次，原結果可重送")

    fresh()
    opened, saved, lookup, build = _progress(folder)
    first = sale_for(1,"10000","90000",receipt_total="30000")
    response, result, writer = write(11, first)
    assert result["disposition"]["withdrawn_minor"] == 1_000_000
    assert result["disposition"]["withdrawal_result"]["amount_minor"] == 3_000_000
    first_progress = go(response, writer)
    saved[first_progress["handoff_key"]] = first_progress
    mismatched = sale_for(2,"20000","80000",receipt_total="31000")
    response, result, writer = write(11, mismatched)
    assert go(response, writer)["status"] == "WAIT_WITHDRAWAL_ALLOCATION"
    second = sale_for(2,"20000","80000")
    response, result, writer = write(11, second)
    assert result["disposition"]["withdrawn_minor"] == 2_000_000
    assert result["disposition"]["withdrawal_result"]["status"] == "CASH_MOVEMENT_ALREADY_RECORDED"
    second_progress = go(response, writer)
    assert first_progress["handoff_key"] != second_progress["handoff_key"] and opened == [3,3]
    saved[second_progress["handoff_key"]] = second_progress
    third = sale_for(3,"1","99999")
    response, result, writer = write(11, third)
    assert go(response, writer)["status"] == "WAIT_WITHDRAWAL_ALLOCATION"
    response, result, writer = write(11, second)
    assert go(response, writer)["status"] == "TARGET_RESUMED" and opened == [3,3]
    assert not result.get("writeback_plan")
    assert sql("SELECT amount FROM _family_menu11_sale_withdrawal ORDER BY event_id") == [("10000.00",),("20000.00",)]
    assert sql("SELECT amount_minor FROM family_cash_movement") == [(3_000_000,)] and latest_cash() == 17_000_000
    passed.append("同一收據可明確分攤且總額守恆")
    # Exercise the v1.1.2 buy-to-cash handoff through the unmodified .16 approval reader.
    def start_buy_cash():
        fresh()
        write(6, actual)
        return sql("SELECT cash_snapshot_id FROM cash_balance_snapshot WHERE account_key='K' AND currency_code='TWD'")[0][0]

    buy_at = "2026-12-03T11:20:00Z"
    cash_at = "2026-12-03T11:50:00Z"
    purchase = fill(event_id="purchase-1",source_reference="broker-buy-1",event_occurred_at_utc=buy_at,
                    side="BUY",price="400",position_after="100")
    purchase_details = {"event_kind": "BUY_CASH", "trade_event_id": purchase["event_id"],
                        "trade_source_reference": purchase["source_reference"], **SCOPE}

    def approval04(snapshot_id, available, *, evaluated=NOW):
        # Build the already-approved funding input on the exact isolated ledger version.
        with sqlite3.connect(remote) as db:
            db.row_factory = sqlite3.Row
            tables = {table: [dict(row) for row in db.execute("SELECT * FROM " + table)]
                      for table in ("cash_balance_snapshot","portfolio_account","currency_registry")}
        owner = {"client_id":client,"account":"K","currency":"TWD","funding_domain":"SYNTHETIC",
                 "broker":"CATHAY"}
        database_sha = sha256(raw).hexdigest()
        snapshot = {"client_id":client,"tables":tables,"source_sha256":database_sha,
                    "payload_digest":approval.digest(tables)}
        declared = {"schema_version":"Family.W8.Menu04AccountApproval.v1","owner":owner,
                    "source_db_sha256":database_sha,"source_reference":"isolated-owner-approval",
                    "effective_at":evaluated,"cash_snapshot_id":snapshot_id,"available_cash":available}
        path = folder/"isolated-04-approval.json"
        path.write_text(json.dumps(declared))
        source = {"local_path":path,"sha256":sha256(path.read_bytes()).hexdigest()}
        request = {"client_snapshot":{"payload":snapshot},"client_id":client,"owner":owner,
                   "trade_authorization":"NONE","evaluation_at":evaluated,"run_id":"synthetic-after-buy"}
        return approval.read(source, request, db_path=remote)

    def expect_04_error(snapshot_id, available, error):
        try:
            approval04(snapshot_id,available)
        except (ValueError, PermissionError) as exc:
            assert str(exc) == error, exc
        else:
            raise AssertionError(f"04 unexpectedly accepted {available}")

    def capture(label, cutoff, expected, snapshot_id=None):
        if cash_fixtures is None:
            return
        with sqlite3.connect(remote) as db:
            db.row_factory = sqlite3.Row
            rows = [dict(row) for row in db.execute(
                "SELECT * FROM cash_balance_snapshot WHERE account_key='K' AND currency_code='TWD'")]
            from cash_observation import verified_buy_clocks
            clocks = verified_buy_clocks(db)
        (cash_fixtures / f"{alias}-{label}.json").write_text(json.dumps(
            dict(household=alias, evaluation_at=cutoff, expected=expected,
                 snapshot_id=snapshot_id, cash_rows=rows, buy_clocks=clocks), ensure_ascii=False))

    def late_withdrawal_cases():
        nonlocal opened, saved, lookup, build
        outcomes = []
        occurred = "2026-12-04T10:00:00Z"
        cutoff = "2026-12-04T11:00:00Z"
        proof_at = "2026-12-04T10:30:00Z"
        reference = "late-withdrawal-1"
        original = fill(sale=dict(settlement=settlement(client), disposition=disposition("0", "100000", None),
                                  evaluation_at_utc=NOW))
        short_sale = dict(event_kind="SALE_PROCEEDS", trade_event_id="sell-1", trade_source_reference="trade-1", **SCOPE)

        def check(label, actual, expected):
            outcome = dict(case=label, actual=actual, expected=expected, passed=actual == expected)
            outcomes.append(outcome)
            if not late_withdrawal_baseline:
                assert outcome["passed"], outcome

        def receipts():
            if not sql("SELECT name FROM sqlite_schema WHERE type='table' AND name='family_cash_movement'"):
                return []
            return sql("SELECT source_reference, amount_minor, balance_state FROM family_cash_movement WHERE direction='WITHDRAWAL'")

        def open_retained():
            nonlocal opened, saved, lookup, build
            fresh()
            opened, saved, lookup, build = _progress(folder)
            response, result, writer = write(11, original)
            target = go(response, writer)
            assert target["status"] == "TARGET_OPENED" and opened == [3]
            key = target["handoff_key"]
            saved[key] = {"handoff_key":key, "target_menu":{"step":"原03第4步"}}
            prior = result["disposition"]["cash_snapshot_id"]
            assert approval04(prior, "100000")["available_cash"] == "100000"
            return prior, key

        def supplemental(evidence, *, when=occurred, replenishment=None):
            terms = disposition("30000", "70000", None)
            terms["withdrawal"] = {"source_reference":reference, "as_of_utc":when, **evidence}
            return {**short_sale, "disposition":terms, "evaluation_at_utc":cutoff,
                    **({"settlement":replenishment} if replenishment is not None else {})}

        def verified_summary(result):
            d = result["disposition"]
            movement = d.get("withdrawal_result", {})
            return (d["status"], d.get("retained_minor"), d.get("current_usable_minor"),
                    movement.get("balance_state"), receipts())

        expected = ("READY_REINVEST", 7_000_000, 7_000_000, "APPLIED", [(reference, 3_000_000, "APPLIED")])
        prior, key = open_retained()
        proof = {"verified_cash_snapshot_id":prior, "snapshot_relation":"BEFORE"}
        follow_up = supplemental(proof)
        response, result, writer = write(11, follow_up)
        check("11補實領走06且只扣一次", verified_summary(result), expected)
        if not late_withdrawal_baseline:
            snap = result["disposition"]["withdrawal_result"]["cash_snapshot_id"]
            assert approval04(snap, "70000", evaluated=cutoff)["available_cash"] == "70000"
            assert approval04(prior, "100000", evaluated=NOW)["available_cash"] == "100000"
            capture("late-withdrawal-current", cutoff, "70000", snap)
            capture("late-withdrawal-historical", NOW, "100000", prior)
            target = go(response, writer)
            assert (target["status"], target["handoff_key"], target["target_menu"]) == (
                "TARGET_RESUMED", key, {"step":"原03第4步"})
        unchanged = raw
        response, replay, writer = write(11, follow_up)
        assert raw == unchanged and not replay.get("writeback_plan") and opened == [3]
        check("同出金重送讀回原交易與原收據", verified_summary(replay), expected)
        assert sql("SELECT count(*) FROM portfolio_event WHERE event_kind='SELL'") == [(1,)]
        _, old, _ = write(11, original)
        check("原全留收據保留供舊輪重送", (old["disposition"]["status"], old["disposition"]["retained_minor"],
              old["disposition"]["cash_snapshot_id"], raw == unchanged), ("READY_REINVEST", 10_000_000, prior, True))
        assert sql("SELECT settled_minor,cash_snapshot_id FROM _family_menu11_all_retained") == [(10_000_000,prior)]
        _, current, _ = write(11, {**short_sale, "evaluation_at_utc":cutoff})
        check("現在沿已連結出金，舊輪仍全留",
              (current["disposition"].get("retained_minor"), current["disposition"].get("current_usable_minor")),
              (7_000_000,7_000_000))
        _, historical, _ = write(11, {**short_sale, "evaluation_at_utc":NOW})
        check("提款前11歷史輪仍保留100000",
              (historical["disposition"].get("retained_minor"), historical["disposition"].get("cash_snapshot_id")),
              (10_000_000,prior))

        prior, key = open_retained()
        proof = {"verified_cash_snapshot_id":prior, "snapshot_relation":"BEFORE"}
        outbound = dict(**SCOPE, direction="WITHDRAWAL", amount="30000", source_reference=reference,
                        as_of_utc=occurred, evaluation_at_utc=cutoff, **proof)
        _, direct, _ = write(6, outbound)
        direct_receipt = direct["business_result"]
        assert approval04(direct_receipt["cash_snapshot_id"], "70000", evaluated=cutoff)["available_cash"] == "70000"
        response, linked, writer = write(11, supplemental(proof, replenishment=settlement(client)))
        check("06先登，11補件只連回已核原收據", verified_summary(linked), expected)
        if not late_withdrawal_baseline:
            receipt = linked["disposition"]["withdrawal_result"]
            assert receipt["status"] == "CASH_MOVEMENT_ALREADY_RECORDED"
            assert receipt["movement_id"] == direct_receipt["movement_id"]
            assert go(response, writer)["handoff_key"] == key
            assert approval04(direct_receipt["cash_snapshot_id"], "70000", evaluated=cutoff)["available_cash"] == "70000"
            assert approval04(prior, "100000", evaluated=NOW)["available_cash"] == "100000"
            capture("late-withdrawal-already-in-06", cutoff, "70000", direct_receipt["cash_snapshot_id"])

        prior, _ = open_retained()
        settlement_after = balance_proof(reference, "70000")
        settlement_after["as_of_utc"] = proof_at
        _, result, _ = write(11, supplemental({"verified_post_balance":settlement_after}))
        verified = result["disposition"].get("withdrawal_result", {})
        check("已扣款後證據不二次扣減", (verified.get("balance_state"), verified.get("available_minor"), len(receipts())),
              ("ALREADY_REFLECTED", 7_000_000, 1))
        if not late_withdrawal_baseline:
            assert approval04(verified["cash_snapshot_id"], "70000", evaluated=cutoff)["available_cash"] == "70000"
            capture("late-withdrawal-after-proof", cutoff, "70000", verified["cash_snapshot_id"])

        prior, _ = open_retained()
        response, pending, writer = write(11, supplemental({}))
        check("缺餘額證明保留出金待核而不回全留", (pending["disposition"]["status"], receipts()),
              ("WAIT_CASH_VERIFICATION", [(reference, 3_000_000, "NEEDS_REVIEW")]))
        if not late_withdrawal_baseline:
            assert go(response, writer)["status"] == "WAIT_CASH_VERIFICATION"
            assert approval04(prior, "100000", evaluated=NOW)["available_cash"] == "100000"
            capture("late-withdrawal-pending", cutoff, None)
        _, reviewed, _ = write(11, supplemental({"verified_cash_snapshot_id":prior, "snapshot_relation":"BEFORE"}))
        check("同一待核出金補齊後才讀70000", verified_summary(reviewed), expected)

        for field, wrong in (("account_key", "other-account"), ("currency", "USD")):
            prior, _ = open_retained()
            invalid = {**balance_proof(reference, "70000"), "as_of_utc":proof_at, field:wrong}
            _, failed, _ = write(11, supplemental({"verified_post_balance":invalid}))
            stage = failed["disposition"]
            check(f"錯{field}不冒認本戶出金", (stage["status"], stage.get("reason"), receipts()),
                  ("WAIT_DISPOSITION", "MENU11_WITHDRAWAL_CASH_SCOPE_MISMATCH", []))
            assert approval04(prior, "100000", evaluated=cutoff)["available_cash"] == "100000"
        prior, _ = open_retained()
        _, invalid, _ = write(11, supplemental({"verified_cash_snapshot_id":prior, "snapshot_relation":"BEFORE"}, when=SETTLE))
        d = invalid["disposition"]
        check("早於或等於全留觀測的出金不改舊輪", (d["status"], d.get("reason"), receipts()),
              ("WAIT_DISPOSITION", "MENU11_WITHDRAWAL_NOT_AFTER_RETAINED_OBSERVATION", []))
        return outcomes

    if late_withdrawal_only:
        return late_withdrawal_cases()

    def first_partial_target_cases():
        nonlocal opened, saved, lookup, build
        outcomes = []

        def check(case, actual, expected, **evidence):
            result = dict(case=case, actual=actual, expected=expected, passed=actual == expected, **evidence)
            outcomes.append(result)
            if not first_handoff_baseline:
                assert result["passed"], result

        def stage_sale(relation, *, balance="50000", case="confirmed"):
            fresh()
            amount_before = str(int(balance) + 30000)
            observed = (amount_before, SETTLE) if relation == "BEFORE" else (balance, AFTER)
            statement = settlement(client, observed[0], when=observed[1])
            terms = disposition("30000", "70000", relation)
            if case == "pending":
                terms["withdrawal"].pop("snapshot_relation")
            elif case in ("account", "currency"):
                bad_scope = dict(account_key="OTHER-K", currency="TWD") if case == "account" else dict(account_key="K", currency="USD")
                proof = {**balance_proof("different-scope", observed[0]), **bad_scope, "as_of_utc":observed[1]}
                _, other, _ = write(6, dict(direction="DEPOSIT", deposit_type="ACTUAL",
                    amount=observed[0], source_reference="different-scope", as_of_utc=TRADE,
                    evaluation_at_utc=NOW, verified_post_balance=proof, **bad_scope))
                terms["withdrawal"]["verified_cash_snapshot_id"] = other["business_result"]["cash_snapshot_id"]
            sale = fill(sale=dict(settlement=statement, disposition=terms, evaluation_at_utc=NOW))
            return sale, *write(11, sale)

        for relation in ("BEFORE", "AFTER"):
            opened, saved, lookup, build = _progress(folder)
            sale, response, result, writer = stage_sale(relation)
            receipt = result["disposition"]["withdrawal_result"]
            assert receipt["amount_minor"] == 3_000_000 and receipt["available_minor"] == 5_000_000
            assert approval04(receipt["cash_snapshot_id"], "50000")["available_cash"] == "50000"
            capture("first-partial-50-" + relation, NOW, "50000", receipt["cash_snapshot_id"])
            first = go(response, writer)
            key = first["handoff_key"]
            check(f"{relation} 首次有已核50000開03並提示差額",
                  (first["status"], first.get("current_usable_minor"), first.get("cash_shortfall_minor"),
                   first.get("cash_message"), list(opened)),
                  ("TARGET_OPENED", 5_000_000, 2_000_000, "比原留款少 NT$20,000", [3]),
                  verified_cash="50000", withdrawals=1, handoff_key=key)
            if not first_handoff_baseline:
                assert first["target_menu"] == {"step":"現行配置沿用", "menu":3}
            saved[key] = {"handoff_key":key, "target_menu":{"step":"原03第4步"}}
            opens_before = list(opened)
            unchanged = raw
            response, replay, writer = write(11, sale)
            resumed = go(response, writer)
            assert raw == unchanged and not replay.get("writeback_plan")
            assert sql("SELECT amount_minor FROM family_cash_movement WHERE direction='WITHDRAWAL'") == [(3_000_000,)]
            assert sql("SELECT count(*) FROM portfolio_event WHERE event_kind='SELL'") == [(1,)]
            check(f"{relation} 重送沿原03且不重扣",
                  (resumed["status"], resumed["handoff_key"], resumed["target_menu"],
                   resumed.get("cash_message"), list(opened)),
                  ("TARGET_RESUMED", key, {"step":"原03第4步"}, "比原留款少 NT$20,000", opens_before),
                  verified_cash="50000", withdrawals=1)
            assert approval04(receipt["cash_snapshot_id"], "50000")["available_cash"] == "50000"

            opened, saved, lookup, build = _progress(folder)
            _, response, result, writer = stage_sale(relation, balance="70000")
            receipt = result["disposition"]["withdrawal_result"]
            assert receipt["available_minor"] == 7_000_000
            assert approval04(receipt["cash_snapshot_id"], "70000")["available_cash"] == "70000"
            capture("first-partial-70-" + relation, NOW, "70000", receipt["cash_snapshot_id"])
            target = go(response, writer)
            check(f"{relation} 已核70000照常開03", (target["status"], list(opened)), ("TARGET_OPENED", [3]))
            assert sql("SELECT amount_minor FROM family_cash_movement WHERE direction='WITHDRAWAL'") == [(3_000_000,)]

            for case, label in (("pending", "證明待核"), ("account", "錯帳"), ("currency", "錯幣")):
                opened, saved, lookup, build = _progress(folder)
                _, response, result, writer = stage_sale(relation, case=case)
                target = go(response, writer)
                expect = "WAIT_CASH_VERIFICATION" if case == "pending" else "WAIT_DISPOSITION"
                check(f"{relation} {label}且未有原03", (target["status"], list(opened)), (expect, []))
                if case == "pending":
                    assert sql("SELECT balance_state FROM family_cash_movement WHERE direction='WITHDRAWAL'") == [("NEEDS_REVIEW",)]
                    capture("first-partial-pending-" + relation, NOW, None)
                else:
                    assert result["disposition"]["reason"] == "MENU11_WITHDRAWAL_CASH_EVIDENCE_MISMATCH"

            opened, saved, lookup, build = _progress(folder)
            _, response, result, writer = stage_sale(relation, balance="0")
            receipt = result["disposition"]["withdrawal_result"]
            assert receipt["available_minor"] == 0
            target = go(response, writer)
            check(f"{relation} 已核0元且未有原03",
                  (target["status"], list(opened)), ("WAIT_CASH_INSUFFICIENT", []))

        return outcomes

    if first_handoff_only:
        return first_partial_target_cases()

    def five_cash_cases():
        nonlocal opened, saved, lookup, build
        outcomes = []

        def at(hm):
            return f"2026-12-03T{hm}:00Z"

        def movement(ref, amount, direction, occurred, received, **proof):
            return dict(**SCOPE, source_reference=ref, amount=amount, direction=direction,
                        as_of_utc=at(occurred), evaluation_at_utc=at(received), **proof)

        def statement(ref, amount, occurred, observed, received):
            proof = dict(balance_proof(ref, amount), as_of_utc=at(observed))
            return write(6, movement(ref, amount, "DEPOSIT", occurred, received,
                                     deposit_type="ACTUAL", verified_post_balance=proof))[1]["business_result"]

        def seed():
            fresh()
            return statement("five-opening", "100000", "10:00", "10:00", "10:01")["cash_snapshot_id"]

        def purchase_order(label, price):
            return fill(event_id=f"five-buy-{label}", source_reference=f"five-trade-{label}",
                        event_occurred_at_utc=at("11:15"), side="BUY", quantity="1", price=price)

        def prove(order, balance, observed, cutoff):
            reference = order["source_reference"]
            buy_cash = dict(**SCOPE, includes_trade_reference=reference, source_reference=f"cash-{reference}",
                            as_of_utc=at(observed), evaluation_at_utc=at(cutoff), kind="POST_BALANCE",
                            reported_cash_basis="GROSS_BEFORE_PAYABLE", reported_cash=balance,
                            pending_receivable="0", pending_payable="0", reserved="0",
                            nonoverlap_evidence=f"synthetic statement explicitly covers {reference}")
            return write(11, dict(event_kind="BUY_CASH", trade_event_id=order["event_id"],
                                  trade_source_reference=reference, **SCOPE,
                                  buy_cash=buy_cash))[1]["business_result"]["cash_after_buy"]

        def picked(cutoff, account="K", currency="TWD"):
            from cash_observation import restore_buy_clocks
            with sqlite3.connect(remote) as db:
                db.row_factory = sqlite3.Row
                rows = [dict(row) for row in db.execute("SELECT * FROM cash_balance_snapshot")]
                restore_buy_clocks(db, rows)
            found = approval.latest_account_cash_rows(
                rows, {"client_id":client, "account":account, "currency":currency}, approval.time(at(cutoff)))
            assert len(found) == 1, found
            row = found[0]
            state, amount = sql("SELECT available_state,available_minor FROM cash_available_view WHERE "
                                "cash_snapshot_id=" + repr(row["cash_snapshot_id"]))[0]
            if account == "K" and currency == "TWD":
                if state == "VERIFIED":
                    assert approval04(row["cash_snapshot_id"], str(amount // 100),
                                      evaluated=at(cutoff))["available_cash"] == str(amount // 100)
                else:
                    try:
                        approval04(row["cash_snapshot_id"], "1", evaluated=at(cutoff))
                    except PermissionError as exc:
                        assert str(exc) == "MENU04_APPROVED_CASH_AVAILABLE_UNVERIFIED", exc
                    else:
                        raise AssertionError("04 accepted unverified cash")
            return state, amount, row["cash_snapshot_id"]

        def check(label, actual, expected):
            outcomes.append(dict(case=label, actual=actual, expected=expected, passed=actual == expected))
            if not five_case_baseline:
                assert actual == expected, outcomes[-1]

        a, b = purchase_order("A", "15000"), purchase_order("B", "40000")
        for sequence, cases in (("A→B", (a, b)), ("B→A", (b, a))):
            seed()
            other = dict(balance_proof("other-scope", "900"), account_key="OTHER-K", as_of_utc=at("10:00"))
            write(6, {**movement("other-scope", "900", "DEPOSIT", "10:00", "10:01"),
                      "account_key":"OTHER-K", "deposit_type":"ACTUAL", "verified_post_balance":other})
            for order in cases:
                write(11, order, intake=at("11:16"))
            assert prove(b, "60000", "11:15", "12:00")["available_minor"] == 6_000_000
            check("⑤同秒只核B " + sequence, picked("12:00")[:2], ("NEEDS_REVIEW", None))
            capture("five-same-second-pending-" + sequence[0], at("12:00"), None)
            assert picked("12:00", "OTHER-K")[:2] == ("VERIFIED", 90_000)
            assert prove(a, "45000", "11:30", "13:00")["available_minor"] == 4_500_000
            final = picked("13:00")
            check("⑤兩筆都核 " + sequence, final[:2], ("VERIFIED", 4_500_000))
            capture("five-same-second-confirmed-" + sequence[0], at("13:00"), "45000", final[2])
            unchanged = raw
            prove(b, "60000", "11:15", "12:00")
            prove(a, "45000", "11:30", "13:00")
            assert unchanged == raw
            assert sql("SELECT count(*) FROM portfolio_event WHERE event_kind='BUY'") == [(2,)]

        for relation in ("BEFORE", "AFTER"):
            fresh()
            opened, saved, lookup, build = _progress(folder)
            sale = fill(sale=dict(settlement=settlement(client), disposition=disposition("30000","70000", None),
                                  evaluation_at_utc=at("10:01")))
            sale["sale"]["disposition"]["withdrawal"].pop("snapshot_relation")
            _, staged, _ = write(11, sale)
            assert staged["disposition"]["withdrawal_result"]["movement_recorded"]
            # A prior 03 may already exist on this handoff. Resume through its original key.
            def find_original(context):
                return {"handoff_key": context["handoff_key"], "target_menu":{"step":"原03第4步"}}
            lookup = find_original
            value, observed = ("80000", "09:55") if relation == "BEFORE" else ("50000", "11:30")
            statement_id = statement("five-other-cash", value, "09:20", observed, "11:35")["cash_snapshot_id"]
            supplement = deepcopy(sale)
            supplement["sale"]["evaluation_at_utc"] = at("12:00")
            supplement["sale"]["disposition"]["withdrawal"].update(
                verified_cash_snapshot_id=statement_id, snapshot_relation=relation)
            response, result, writer = write(11, supplement)
            receipt = result["disposition"].get("withdrawal_result", {})
            target = go(response, writer)
            check("④原收據補正 " + relation, (receipt.get("available_minor"), target["status"],
                  target.get("current_usable_minor"), target.get("cash_shortfall_minor")),
                  (5_000_000, "TARGET_RESUMED", 5_000_000, 2_000_000))
            assert sql("SELECT count(*) FROM family_cash_movement WHERE direction='WITHDRAWAL'") == [(1,)]
            if not five_case_baseline:
                assert target["target_menu"] == {"step":"原03第4步"} and not opened
                assert target["cash_message"] == "比原留款少 NT$20,000"
                final = picked("12:00")
                capture("five-sale-actual-" + relation, at("12:00"), "50000", final[2])
                unchanged = raw
                response, _, writer = write(11, supplement)
                assert go(response, writer)["handoff_key"] == target["handoff_key"] and raw == unchanged

        for supplement in (False, True):
            original = seed()
            outbound = movement("five-one-out", "30000", "WITHDRAWAL", "11:10", "11:20")
            proof = dict(verified_cash_snapshot_id=original, snapshot_relation="BEFORE")
            if supplement:
                first = write(6, outbound)[1]["business_result"]
                assert first["balance_state"] == "NEEDS_REVIEW"
                assert picked("11:20")[:2] == ("NEEDS_REVIEW", None)
                after = dict(outbound, evaluation_at_utc=at("12:00"), **proof)
            else:
                after = dict(outbound, **proof)
            receipt = write(6, after)[1]["business_result"]
            check("①扣前證明" + ("後補" if supplement else "首登"),
                  receipt["available_minor"], 7_000_000)
            assert sql("SELECT count(*) FROM family_cash_movement WHERE direction='WITHDRAWAL'") == [(1,)]
            unchanged = raw
            write(6, after)
            assert raw == unchanged
            if not five_case_baseline:
                final = picked("12:00")
                capture("five-before-proof-" + ("late" if supplement else "first"), at("12:00"), "70000", final[2])

        opening = seed()
        outbound = movement("five-one-out", "30000", "WITHDRAWAL", "11:10", "11:20")
        write(6, outbound)
        write(6, movement("five-two-out", "10000", "WITHDRAWAL", "11:30", "11:40"))
        after = dict(outbound, evaluation_at_utc=at("12:00"),
                     verified_cash_snapshot_id=opening, snapshot_relation="BEFORE")
        receipt = write(6, after)[1]["business_result"]
        check("①只解除原出金", (receipt["balance_state"], picked("12:00")[:2]),
              ("APPLIED", ("NEEDS_REVIEW", None)))
        if not five_case_baseline:
            capture("five-before-proof-other-pending", at("12:00"), None)

        fresh()
        original = fill(broker_execution_id="five-original-sale")
        write(11, original)
        update = dict(original, event_id="five-reposted-sell", source_reference="five-holdings-image",
                      position_after="20", position_as_of_utc=at("13:00"))
        write(11, update)
        check("③重貼賣出補20股", sql("SELECT quantity_decimal FROM portfolio_position"),
              [("20",)])
        assert sql("SELECT count(*) FROM portfolio_event WHERE event_kind='SELL'") == [(1,)]
        unchanged = raw
        write(11, update)
        assert raw == unchanged
        if not five_case_baseline:
            stale = dict(update, source_reference="different-image", position_after="40", position_as_of_utc=at("12:00"))
            result = write(11, stale)[1]["business_result"]
            assert result.get("holdings_reason") == "POST_TRADE_STALE_POSITION" and raw == unchanged
            cross = dict(original, position_evidence={"account_key":"OTHER-K", "source_reference":"wrong-account",
                         "as_of_utc":at("13:59"), "positions":[{"ticker":"MOCK","quantity":"40"}]})
            result = write(11, cross)[1]["business_result"]
            assert result.get("holdings_reason") == "MENU11_LATER_HOLDINGS_EVIDENCE_MISMATCH" and raw == unchanged

        seed()
        order = purchase_order("late", "40000")
        write(11, order, intake=at("12:00"))
        cash = prove(order, "60000", "11:30", "13:00")
        prior, waiting, final = [picked(when) for when in ("11:50", "12:59", "13:00")]
        check("②晚報保留舊輪現金", [x[:2] for x in (prior, waiting, final)],
              [("VERIFIED", 10_000_000), ("NEEDS_REVIEW", None), ("VERIFIED", 6_000_000)])
        if not five_case_baseline:
            capture("five-late-buy-historical", at("11:50"), "100000", prior[2])
            capture("five-late-buy-pending", at("12:59"), None)
            capture("five-late-buy-verified", at("13:00"), "60000", cash["cash_snapshot_id"])
            unchanged = raw
            write(11, order, intake=at("14:00"))
            assert prove(order, "60000", "11:30", "13:00") == cash and raw == unchanged

        if five_case_baseline:
            return outcomes
        return [row["case"] for row in outcomes]

    if five_case_baseline:
        return five_cash_cases()

    def shared_statement_cases():
        nonlocal opened, saved, lookup, build

        def sale(letter, *, account="K", currency="TWD"):
            event_id, reference = f"sell-shared-{letter}", f"trade-shared-{letter}"
            proof = settlement(client, "200000")
            proof.update(trade_event_id=event_id, trade_source_reference=reference,
                         source_reference=f"settlement-{letter}", account_key=account, currency=currency)
            proof["cash_observation"].update(account_key="K", currency="TWD")
            choice = disposition("0", "100000", None) if letter == "A" else disposition("30000", "70000", "BEFORE")
            return fill(event_id=event_id, source_reference=reference, broker_execution_id=f"EXEC-{letter}",
                        ticker="MOCK" if letter == "A" else "OTHER", account_key=account, currency=currency,
                        sale=dict(settlement=proof, disposition=choice, evaluation_at_utc=NOW))

        def start():
            nonlocal opened, saved, lookup, build
            fresh()
            opened, saved, lookup, build = _progress(folder)

        def statement_rows():
            return sql("SELECT cash_snapshot_id,as_of_utc,reported_cash_minor FROM cash_balance_snapshot "
                       "WHERE source_reference='broker-cash-1'")

        a, b = sale("A"), sale("B")
        if shared_sale_baseline:
            start()
            _, accepted, _ = write(11, a)
            original_id = accepted["disposition"]["cash_snapshot_id"]
            _, waiting, _ = write(11, b)
            assert waiting["disposition"]["reason"] == "MENU11_CLEARED_CASH_SNAPSHOT_REQUIRED", waiting
            assert approval04(original_id,"200000")["available_cash"] == "200000"
            assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='SELL'") == [(2,)]
            assert sql("SELECT COUNT(*) FROM sqlite_master WHERE name='family_cash_movement'") == [(0,)]
            control = deepcopy(b)
            route = control["sale"]["settlement"]
            del route["cash_observation"]
            route["verified_cash_snapshot_id"] = original_id
            _, accepted, _ = write(11, control)
            assert accepted["disposition"]["withdrawal_result"]["available_minor"] == 17_000_000
            return ["舊版重貼共用原件時只存成交，04 仍讀200000；直接指定原件則讀170000"]

        for first, second in ((a,b),(b,a)):
            start()
            progress = {}
            for record in (first,second):
                response, result, writer = write(11, record)
                decision = result["disposition"]
                assert decision["status"] == "READY_REINVEST", decision
                assert statement_rows() == [(decision["cash_snapshot_id"],SETTLE,20_000_000)]
                event = record["event_id"]
                step = go(response, writer)
                assert step["status"] == "TARGET_OPENED", step
                progress[event] = step
                saved[step["handoff_key"]] = {**step,"target_menu":{"step":event}}
                if event == b["event_id"]:
                    assert decision["retained_minor"] == 7_000_000
                    assert decision["withdrawal_result"]["balance_state"] == "APPLIED"
                    withdrawal_balance = decision["withdrawal_result"]["cash_snapshot_id"]
            assert len({p["handoff_key"] for p in progress.values()}) == 2
            assert sql("SELECT event_id FROM portfolio_event WHERE event_kind='SELL' ORDER BY event_id") == [
                (a["event_id"],),(b["event_id"],)]
            assert sql("SELECT amount_minor FROM family_cash_movement") == [(3_000_000,)]
            assert sql("SELECT event_id,retained_minor FROM _family_menu11_sale_withdrawal") == [(b["event_id"],7_000_000)]
            snapshot = statement_rows()[0][0]
            assert sql("SELECT event_id,cash_snapshot_id FROM _family_menu11_all_retained") == [(a["event_id"],snapshot)]
            assert approval04(withdrawal_balance,"170000")["available_cash"] == "170000"
            capture("shared-statement-"+first["event_id"][-1]+"-first",NOW,"170000",withdrawal_balance)
            before = raw
            repost = deepcopy(b)
            repost["sale"]["settlement"]["verified_cash_snapshot_id"] = snapshot
            for repeated in (b,repost,a):
                response, result, writer = write(11, repeated)
                resumed = go(response, writer)
                expected_step = repeated["event_id"]
                assert (resumed["status"],resumed["handoff_key"],resumed["target_menu"]["step"]) == (
                    "TARGET_RESUMED",progress[expected_step]["handoff_key"],expected_step), resumed
                assert not result.get("writeback_plan") and raw == before
            assert opened == [3,3]

        for changed_proof in ({"reported_cash":"190000"},{"source_reference":"different-statement"},
                              {"pending_receivable":"1"}):
            start()
            write(11,a)
            different = deepcopy(b)
            different["sale"]["settlement"]["cash_observation"].update(changed_proof)
            response, result, writer = write(11,different)
            assert result["disposition"]["reason"] == "MENU11_CASH_OBSERVATION_REPLAY_CONFLICT", result
            assert go(response,writer)["status"] == "WAIT_SETTLEMENT"
            assert latest_cash() == 20_000_000
            assert sql("SELECT COUNT(*) FROM sqlite_master WHERE name='family_cash_movement'") == [(0,)]
            _, corrected, _ = write(11,b)
            assert corrected["disposition"]["withdrawal_result"]["available_minor"] == 17_000_000
            assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='SELL'") == [(2,)]

        for scope in ({"account":"OTHER-K"},{"currency":"USD"}):
            start()
            write(11,a)
            foreign = sale("B", **scope)
            _, result, _ = write(11,foreign)
            assert result["disposition"]["reason"] == "MENU11_CASH_OBSERVATION_SCOPE_MISMATCH", result
            route = foreign["sale"]["settlement"]
            del route["cash_observation"]
            route["verified_cash_snapshot_id"] = statement_rows()[0][0]
            _, result, _ = write(11,foreign)
            assert result["disposition"]["reason"] == "MENU11_CLEARED_CASH_SNAPSHOT_REQUIRED", result
            assert len(statement_rows()) == 1 and latest_cash() == 20_000_000
            assert sql("SELECT COUNT(*) FROM sqlite_master WHERE name='family_cash_movement'") == [(0,)]
        return ["A先／B先各存兩筆成交、一張原對帳單與一筆30000出金；04讀170000",
                "貼同張對帳單或明示原對帳單ID重送，B只續原03，兩筆交接碼不同",
                "同秒金額、原件或待收不符先待核，補正沿原成交，只存一次出金",
                "不同券商帳戶或幣別不能共用原對帳單，包括直接指定ID"]

    if shared_sale_baseline:
        return shared_statement_cases()

    def reconciliation_cases():
        nonlocal raw

        def stamp(value):
            return f"2026-12-09T{value}:00Z"

        def movement(ref, direction, amount, occurred, received, observed=None, balance=None, **scope):
            record = dict(SCOPE, **scope)
            record.update(direction=direction, deposit_type="ACTUAL", amount=amount,
                          source_reference=ref, as_of_utc=stamp(occurred), evaluation_at_utc=stamp(received))
            if observed:
                record["verified_post_balance"] = dict(balance_proof(ref, balance), **scope)
                record["verified_post_balance"]["as_of_utc"] = stamp(observed)
            return record

        def save(record):
            return write(6, record)[1]["business_result"]

        opening = movement("initial", "DEPOSIT", "100000", "09:00", "09:30", "09:15", "100000")
        withdrawal = movement("withdraw-40", "WITHDRAWAL", "40000", "11:15", "11:20")
        statement = movement("deposit-10", "DEPOSIT", "10000", "11:40", "12:00", "11:50", "70000")
        checks = []
        for independent_pending in (False, True):
            fresh()
            old_id = save(opening)["cash_snapshot_id"]
            marker = save(withdrawal)["cash_snapshot_id"]
            if independent_pending:
                save(movement("withdraw-20", "WITHDRAWAL", "20000", "11:55", "11:56"))
            stored = save(statement)["cash_snapshot_id"]
            for wrong_scope in ({"account_key":"OTHER-K"}, {"currency":"USD"}):
                copy = movement("scope-only", "DEPOSIT", "10000", "11:40", "12:00",
                                "11:50", "70000", **wrong_scope)
                other = save(copy)["cash_snapshot_id"]
                wrong = save(dict(withdrawal, evaluation_at_utc=stamp("12:05"),
                                  verified_cash_snapshot_id=other, snapshot_relation="AFTER"))
                assert wrong["balance_state"] == "NEEDS_REVIEW" and wrong["reason"], wrong
            premature = save(dict(withdrawal, evaluation_at_utc=stamp("12:05"),
                                  verified_cash_snapshot_id=old_id, snapshot_relation="AFTER"))
            assert premature["reason"] == "CASH_SNAPSHOT_TIME_MISMATCH", premature
            supplement = dict(withdrawal, evaluation_at_utc=stamp("12:10"),
                              verified_cash_snapshot_id=stored, snapshot_relation="AFTER")
            result = save(supplement)
            assert result["balance_state"] == "ALREADY_REFLECTED" and result["available_minor"] == 7_000_000, result
            before_replay = raw
            assert save(supplement)["cash_snapshot_id"] == result["cash_snapshot_id"] and raw == before_replay
            assert sql("SELECT amount_minor,balance_state FROM family_cash_movement WHERE source_reference='withdraw-40'") == [(4_000_000,"ALREADY_REFLECTED")]
            assert sql("SELECT cash_snapshot_id,as_of_utc,reconciled_at_utc FROM cash_balance_snapshot "
                       "WHERE source_reference='proof:deposit-10' ORDER BY version") == [
                           (stored,stamp("11:50"),stamp("12:00")),
                           (result["cash_snapshot_id"],stamp("11:50"),stamp("12:10"))]
            if independent_pending:
                assert sql("SELECT balance_state FROM family_cash_movement WHERE source_reference='withdraw-20'") == [("NEEDS_REVIEW",)]
                capture("stored-other-pending", stamp("12:10"), None)
            else:
                try:
                    approval04(marker, "70000", evaluated=stamp("12:09"))
                except PermissionError as exc:
                    assert str(exc) == "MENU04_APPROVED_CASH_AVAILABLE_UNVERIFIED", exc
                else:
                    raise AssertionError("04 accepted a statement before it was linked")
                assert approval04(result["cash_snapshot_id"], "70000", evaluated=stamp("12:10"))["available_cash"] == "70000"
                capture("stored-before-link", stamp("12:09"), None)
                capture("stored-after-link", stamp("12:10"), "70000", result["cash_snapshot_id"])
        checks.extend(["06 既存對帳單補原收據，12:10 起 04 才讀 70000，重送不改帳本",
                       "06 錯帳、錯幣、較早證明拒收，另一待核出金維持待核"])

        later = movement("deposit-20", "DEPOSIT", "20000", "12:10", "14:00", "12:30", "80000")
        for observed in ("11:15", "11:16"):
            fresh()
            save(opening)
            buy = dict(purchase, event_occurred_at_utc=stamp("11:15"))
            pending_buy = write(11, buy)[1]["business_result"]["cash_after_buy"]
            assert pending_buy["status"] == "NEEDS_REVIEW", pending_buy
            statement_buy = dict(proof, as_of_utc=stamp(observed), evaluation_at_utc=stamp("13:00"))
            payload = {**purchase_details, "buy_cash": statement_buy}
            verified = write(11, payload)[1]["business_result"]["cash_after_buy"]
            snap = verified["cash_snapshot_id"]
            assert (verified["as_of_utc"], verified["reconciled_at_utc"], verified["available_minor"]) == (
                stamp(observed),stamp("13:00"),6_000_000), verified
            if observed == "11:15":
                conflict = {**statement_buy,"source_reference":"other-statement-same-second","reported_cash":"59000"}
                old_raw = raw
                refused = write(11,{**purchase_details,"buy_cash":conflict})[1]["business_result"]["cash_after_buy"]
                assert refused["reason"] == "MENU11_BUY_CASH_CONFLICTING_CURRENT" and raw == old_raw, refused
            accepted = save(later)
            assert accepted["available_minor"] == 8_000_000, accepted
            new_id = accepted["cash_snapshot_id"]
            assert approval04(snap,"60000",evaluated=stamp("13:00"))["available_cash"] == "60000"
            assert approval04(new_id,"80000",evaluated=stamp("14:00"))["available_cash"] == "80000"
            if observed == "11:15":
                capture("buy-before-proof",stamp("12:59"),None)
                capture("buy-at-proof",stamp("13:00"),"60000",snap)
            capture("buy-newer-" + observed.replace(":",""),stamp("14:00"),"80000",new_id)
            before_replay = raw
            assert write(11, payload)[1]["business_result"]["cash_after_buy"]["cash_snapshot_id"] == snap
            assert save(later)["cash_snapshot_id"] == new_id and raw == before_replay
            assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(1,)]
            assert sql("SELECT COUNT(*) FROM family_cash_movement WHERE source_reference='deposit-20'") == [(1,)]
            assert sql("SELECT COUNT(*),SUM(pending_payable_minor) FROM cash_balance_snapshot WHERE "
                       "source_reference='broker-paid-after-buy'") == [(1,4_000_000)]
        checks.extend(["11 同秒及差一分鐘均原樣保留觀測時間，13:00 讀 60000，14:00 讀 80000",
                       "11 原成交、入金、餘額及待付款各只存一次，真實同秒金額衝突不覆蓋"])

        fresh()
        save(opening)
        write(11, dict(purchase, event_occurred_at_utc=stamp("11:15")))
        legacy_proof = dict(proof, as_of_utc=stamp("11:15"), evaluation_at_utc=stamp("13:00"))
        payload = {**purchase_details, "buy_cash":legacy_proof}
        identity = write(11, payload)[1]["business_result"]["cash_after_buy"]["cash_snapshot_id"]
        with sqlite3.connect(remote) as db:
            immutable = db.execute("SELECT sql FROM sqlite_schema WHERE name='cash_snapshot_no_update'").fetchone()[0]
            db.execute("DROP TRIGGER cash_snapshot_no_update")
            db.execute("UPDATE cash_balance_snapshot SET as_of_utc=?,nonoverlap_evidence=? WHERE cash_snapshot_id=?",
                       (stamp("13:00"),f"Observed {stamp('11:15')}; {legacy_proof['nonoverlap_evidence']}",identity))
            db.execute("UPDATE funding_evaluation SET cash_as_of_utc=? WHERE cash_snapshot_id=?",(stamp("13:00"),identity))
            db.execute(immutable)
        raw = remote.read_bytes()
        old_raw = raw
        wrong_proof = dict(legacy_proof, reported_cash="50000")
        assert write(11,{**purchase_details,"buy_cash":wrong_proof})[1]["business_result"]["cash_after_buy"]["reason"] == "MENU11_BUY_CASH_PROOF_CONFLICT"
        assert raw == old_raw
        corrected = write(11,payload)[1]["business_result"]["cash_after_buy"]
        assert corrected["as_of_utc"] == stamp("11:15") and corrected["reconciled_at_utc"] == stamp("13:00"), corrected
        assert corrected["cash_snapshot_id"] == identity
        corrected_bytes = raw
        assert write(11,payload)[1]["business_result"]["cash_after_buy"]["cash_snapshot_id"] == identity
        assert raw == corrected_bytes
        assert sql("SELECT as_of_utc FROM cash_balance_snapshot WHERE cash_snapshot_id=" + repr(identity)) == [(stamp("13:00"),)]
        final_legacy = save(later)
        assert final_legacy["available_minor"] == 8_000_000
        capture("buy-confirmed-legacy-clock",stamp("14:00"),"80000",final_legacy["cash_snapshot_id"])
        assert sql("SELECT COUNT(*) FROM cash_balance_snapshot WHERE source_reference='broker-paid-after-buy'") == [(1,)]
        checks.append("11 舊列憑原成交與原對帳單指紋重新核對，保留原列與資金收據")
        return checks

    def clock_cases():
        nonlocal raw
        day = "2026-12-08T"

        def stamp(hhmm):
            return day + hhmm + ":00Z"

        def transfer(ref, direction, amount, occurred, received, observed=None, balance=None):
            record = {**SCOPE, "direction":direction, "deposit_type":"ACTUAL",
                      "amount":amount, "source_reference":ref, "as_of_utc":stamp(occurred),
                      "evaluation_at_utc":stamp(received)}
            if observed is not None:
                record["verified_post_balance"] = {
                    **balance_proof(ref,balance), "as_of_utc":stamp(observed),
                }
            return record

        def submit(item):
            return write(6,item)[1]["business_result"]

        opening = transfer("open-clock","DEPOSIT","100000","09:00","10:00","09:30","100000")
        pending = transfer("clock-out","WITHDRAWAL","40000","11:15","12:00")
        clarified = transfer("clock-out","WITHDRAWAL","40000","11:15","13:00","11:30","60000")
        deposited = transfer("clock-in","DEPOSIT","20000","12:10","14:00","12:30","80000")

        fresh()
        opener = submit(opening)
        assert opener["available_minor"] == 10_000_000
        waiting = submit(pending)
        assert waiting["balance_state"] == "NEEDS_REVIEW" and waiting["available_minor"] is None
        marker = waiting["cash_snapshot_id"]
        accepted = submit(clarified)
        assert accepted["available_minor"] == 6_000_000
        actual = submit(deposited)
        proof60 = accepted["cash_snapshot_id"]
        times = sql("SELECT as_of_utc,reconciled_at_utc FROM cash_balance_snapshot WHERE source_reference='proof:clock-out'")
        if legacy_cash_clock:
            assert times == [(stamp("13:00"),stamp("13:00"))], times
            assert actual["movement_recorded"] and actual["reason"] == "POST_BALANCE_TIME_MISMATCH"
            assert submit(deposited)["reason"] == "POST_BALANCE_TIME_MISMATCH"
            assert latest_cash() == 6_000_000
            fresh()
            submit(opening)
            submit({**clarified, "evaluation_at_utc":stamp("12:00")})
            assert submit(deposited)["available_minor"] == 8_000_000
            return ["舊版：後補路徑卡在60000，第一次文件齊則到80000"]

        # The ledger stores the two clocks separately for each statement.
        assert times == [(stamp("11:30"),stamp("13:00"))], times
        assert actual["available_minor"] == 8_000_000 and actual["cash_snapshot_id"] != proof60
        proof80 = actual["cash_snapshot_id"]
        assert sql("SELECT as_of_utc,reconciled_at_utc FROM cash_balance_snapshot WHERE source_reference='proof:clock-in'") == [
            (stamp("12:30"),stamp("14:00"))]
        assert sql("SELECT cash_as_of_utc,created_at_utc FROM funding_evaluation WHERE cash_snapshot_id=" + repr(proof80)) == [
            (stamp("12:30"),stamp("14:00"))]
        assert approval04(proof80,"80000",evaluated=stamp("14:00"))["available_cash"] == "80000"
        checks = ["後補路徑：11:30 與13:00分列，完整證明14:00後原04讀80000"]
        capture("deposit-supplement",stamp("14:00"),"80000",proof80)

        # All calls read the same final file, so a historical pass proves the
        # two time limits independently from the physical order of writes.
        assert approval04(opener["cash_snapshot_id"],"100000",evaluated=stamp("11:59"))["available_cash"] == "100000"
        for cutoff in ("12:00","12:59"):
            try:
                approval04(marker,"60000",evaluated=stamp(cutoff))
            except PermissionError as exc:
                assert str(exc) == "MENU04_APPROVED_CASH_AVAILABLE_UNVERIFIED", exc
            else:
                raise AssertionError("待核期讀到可用現金")
        for cutoff in ("13:00","13:59"):
            assert approval04(proof60,"60000",evaluated=stamp(cutoff))["available_cash"] == "60000"
            try:
                approval04(proof80,"80000",evaluated=stamp(cutoff))
            except PermissionError as exc:
                assert str(exc) == "MENU04_APPROVED_CASH_SNAPSHOT_MISMATCH", exc
            else:
                raise AssertionError("歷史本輪偷收到晚補證明")
        checks.append("歷史04：登記前100000、待核封舊款、13時60000，14時才80000")

        unchanged = raw
        assert submit(clarified)["cash_snapshot_id"] == proof60
        assert submit(deposited)["cash_snapshot_id"] == proof80
        assert raw == unchanged
        assert sql("SELECT direction,amount_minor,COUNT(*) FROM family_cash_movement WHERE source_reference LIKE 'clock-%' GROUP BY direction,amount_minor ORDER BY direction") == [
            ("DEPOSIT",2_000_000,1),("WITHDRAWAL",4_000_000,1)]
        checks.append("同一入金與出金重送：仍各一筆，帳本逐位元未變")

        older = transfer("older-clock-in","DEPOSIT","10","11:10","14:20","11:20","99999")
        rejected = submit(older)
        assert rejected["movement_recorded"] and rejected["reason"] == "POST_BALANCE_TIME_MISMATCH"
        assert approval04(proof80,"80000",evaluated=stamp("14:20"))["available_cash"] == "80000"
        checks.append("比11:30更舊的11:20餘額拒做可用款，04維持80000")

        fresh()
        submit(opening)
        assert submit({**clarified,"evaluation_at_utc":stamp("12:00")})["available_minor"] == 6_000_000
        one_pass = submit(deposited)
        assert one_pass["available_minor"] == 8_000_000
        assert approval04(one_pass["cash_snapshot_id"],"80000",evaluated=stamp("14:00"))["available_cash"] == "80000"
        checks.append("首登即附證明路徑：原04同樣讀到80000")
        capture("deposit-first-proof",stamp("14:00"),"80000",one_pass["cash_snapshot_id"])

        fresh()
        submit(opening)
        submit(pending)
        legacy_data = {**clarified, "verified_post_balance":{
            **clarified["verified_post_balance"], "as_of_utc":stamp("13:00"),
        }}
        legacy = submit(legacy_data)
        # Transform only this synthetic fixture to the exact immutable row shape v1.1.3 wrote.
        parts = (legacy["movement_id"], "proof:clock-out", stamp("13:00"))
        digest = sha256(json.dumps(parts,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
        old_id = "MENU06-CASH-OBSERVED-" + digest
        assert legacy["cash_snapshot_id"] == old_id
        with sqlite3.connect(remote) as isolated:
            isolated.execute("DROP TRIGGER cash_snapshot_no_update")
            isolated.execute("""UPDATE cash_balance_snapshot
                SET source_snapshot_id=?, nonoverlap_evidence='Observed ' || ? || '; ' || nonoverlap_evidence
                WHERE cash_snapshot_id=?""", (old_id,stamp("11:30"),old_id))
        raw = remote.read_bytes()
        restored = submit(deposited)
        assert restored["available_minor"] == 8_000_000
        assert approval04(old_id,"60000",evaluated=stamp("13:59"))["available_cash"] == "60000"
        assert approval04(restored["cash_snapshot_id"],"80000",evaluated=stamp("14:00"))["available_cash"] == "80000"
        assert sql("SELECT as_of_utc FROM cash_balance_snapshot WHERE cash_snapshot_id=" + repr(old_id)) == [(stamp("13:00"),)]
        checks.append("舊資料按原指紋及來源辨認觀測時間，原列保留，補登可讀80000")

        fresh()
        submit(opening)
        submit(pending)
        same_second = {**clarified, "verified_post_balance":{
            **clarified["verified_post_balance"], "as_of_utc":stamp("12:00"),
        }}
        result = submit(same_second)
        assert result["available_minor"] == 6_000_000
        assert approval04(result["cash_snapshot_id"],"60000",evaluated=stamp("13:00"))["available_cash"] == "60000"
        checks.append("同秒待核標記與券商原件不互相抵觸，觀測時間照原件")
        fresh()
        submit(opening)
        submit(pending)
        second = transfer("clock-out-2","WITHDRAWAL","20000","12:10","12:20")
        mark2 = submit(second)["cash_snapshot_id"]
        one = submit({**clarified, "evaluation_at_utc":stamp("14:00")})
        try:
            approval04(one["cash_snapshot_id"],"60000",evaluated=stamp("14:00"))
        except PermissionError as exc:
            assert str(exc) == "MENU04_APPROVED_CASH_SNAPSHOT_MISMATCH", exc
        else:
            raise AssertionError("04 accepted the first statement while the second withdrawal is pending")
        try:
            approval04(mark2,"60000",evaluated=stamp("14:00"))
        except PermissionError as exc:
            assert str(exc) == "MENU04_APPROVED_CASH_AVAILABLE_UNVERIFIED", exc
        else:
            raise AssertionError("04 accepted an unresolved marker")
        capture("two-withdrawals-pending",stamp("14:00"),None,mark2)
        both = transfer("clock-out-2","WITHDRAWAL","20000","12:10","14:20","12:30","40000")
        both["verified_post_balance"]["includes_movement_references"] = ["clock-out"]
        final = submit(both)
        assert approval04(final["cash_snapshot_id"],"40000",evaluated=stamp("14:20"))["available_cash"] == "40000"
        capture("two-withdrawals-resolved",stamp("14:20"),"40000",final["cash_snapshot_id"])
        unchanged = raw
        submit(both)
        submit(clarified)
        assert raw == unchanged
        assert sql("SELECT amount_minor,COUNT(*) FROM family_cash_movement WHERE direction='WITHDRAWAL' GROUP BY amount_minor") == [(2_000_000,1),(4_000_000,1)]
        checks.append("兩筆已出金：只補第一筆時04待核，證明涵蓋兩筆後讀40000，重送不重扣")
        fresh()
        submit(opening)
        submit(pending)
        submit(second)
        too_early = {**clarified, "evaluation_at_utc":stamp("14:00"),
                     "verified_post_balance":{**clarified["verified_post_balance"],
                                               "includes_movement_references":["clock-out-2"]}}
        assert submit(too_early)["reason"] == "POST_BALANCE_MOVEMENT_NOT_COVERED"
        both_result = submit(both)
        assert both_result["available_minor"] == 4_000_000
        assert approval04(both_result["cash_snapshot_id"],"40000",evaluated=stamp("14:20"))["available_cash"] == "40000"
        assert sql("SELECT balance_state,COUNT(*) FROM family_cash_movement WHERE direction='WITHDRAWAL' GROUP BY balance_state") == [("ALREADY_REFLECTED",2)]
        checks.append("同一份較新明確涵蓋兩筆；較早對帳單聲稱包含尚未發生的出金時拒收")

        return checks

    if legacy_cash_clock:
        return clock_cases()

    beginning = start_buy_cash()
    # Other accounts and currencies stay on their independently verified balances.
    for account, currency in (("K","USD"),("OTHER-K","TWD")):
        reference = f"other-{account}-{currency}"
        proof = {**balance_proof(reference,"900"),"account_key":account,"currency":currency}
        write(6, {**actual, "account_key":account,"currency":currency,"source_reference":reference,
                  "amount":"900","verified_post_balance":proof})
    assert approval04(beginning,"100000")["available_cash"] == "100000"
    _, result, _ = write(11, purchase)
    cash_after_buy = result["business_result"]["cash_after_buy"]
    marked = cash_after_buy["cash_snapshot_id"]
    assert cash_after_buy["status"] == "NEEDS_REVIEW" and cash_after_buy["available_minor"] is None
    assert sql("SELECT quantity_decimal FROM portfolio_position WHERE instrument_key='mock'") == [("100",)]
    assert sql("SELECT DISTINCT account_key,currency_code,available_minor FROM cash_available_view WHERE available_minor=90000 ORDER BY account_key") == [("K","USD",90000),("OTHER-K","TWD",90000)]
    expect_04_error(beginning,"100000","MENU04_APPROVED_CASH_SNAPSHOT_MISMATCH")
    expect_04_error(marked,"60000","MENU04_APPROVED_CASH_AVAILABLE_UNVERIFIED")
    _, repeated_buy, _ = write(11, purchase)
    assert not repeated_buy.get("writeback_plan") and repeated_buy["business_result"]["cash_after_buy"]["cash_snapshot_id"] == marked
    assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(1,)]
    passed.append("買入無現金證明只封同帳同幣舊款，持倉照存")

    # Supplements must match the original fill and be idempotent.
    proof = {**SCOPE, "includes_trade_reference":purchase["source_reference"],
             "source_reference":"broker-paid-after-buy","as_of_utc":cash_at,"evaluation_at_utc":NOW,
             "nonoverlap_evidence":"synthetic verified broker cash impact",
             "kind":"POST_BALANCE","reported_cash_basis":"NET_OF_PENDING_PAYABLE",
             "reported_cash":"60000","pending_receivable":"0","pending_payable":"40000","reserved":"0"}
    _, mismatch, _ = write(11,{**purchase_details,"buy_cash":{**proof,"account_key":"OTHER-K"}})
    assert mismatch["business_result"]["cash_after_buy"]["status"] == "NEEDS_REVIEW"
    assert not mismatch.get("writeback_plan")
    _, result, _ = write(11,{**purchase_details,"buy_cash":proof})
    post = result["business_result"]["cash_after_buy"]
    assert post["status"] == "VERIFIED" and post["available_minor"] == 6_000_000
    assert approval04(post["cash_snapshot_id"],"60000")["available_cash"] == "60000"
    expect_04_error(post["cash_snapshot_id"],"20000","MENU04_APPROVED_CASH_AMOUNT_MISMATCH")
    _, duplicated_proof, _ = write(11,{**purchase_details,"buy_cash":{**proof,"evaluation_at_utc":"2026-12-03T12:30:00Z"}})
    assert not duplicated_proof.get("writeback_plan")
    assert duplicated_proof["business_result"]["cash_after_buy"]["cash_snapshot_id"] == post["cash_snapshot_id"]
    _, repeated_buy, _ = write(11,purchase)
    assert not repeated_buy.get("writeback_plan") and repeated_buy["business_result"]["cash_after_buy"]["status"] == "VERIFIED"
    passed.append("補已反映成交的淨額，原04讀60000不重扣")

    opening_id = start_buy_cash()
    payable = {**SCOPE, "includes_trade_reference":purchase["source_reference"],
               "source_reference":"broker-unpaid-buy","as_of_utc":cash_at,"evaluation_at_utc":NOW,
               "nonoverlap_evidence":"same-account broker notice, incremental payable",
               "kind":"PENDING_PAYABLE","opening_cash_snapshot_id":opening_id,"payable_for_trade":"40000"}
    _, result, _ = write(11,{**purchase,"buy_cash":payable})
    remaining = result["business_result"]["cash_after_buy"]
    assert remaining["status"] == "VERIFIED" and remaining["pending_payable_minor"] == 4_000_000
    assert approval04(remaining["cash_snapshot_id"],"60000")["available_cash"] == "60000"
    _, result, _ = write(11,{**purchase_details,"buy_cash":payable})
    assert not result.get("writeback_plan") and result["business_result"]["cash_after_buy"]["available_minor"] == 6_000_000
    assert sql("SELECT COUNT(*) FROM family_cash_movement") == [(1,)]
    passed.append("券商待付款以已核期初計一次，原04讀60000")

    # Keep the original disposition and handoff even when 06 replaces its cash view.
    fresh()
    opened, saved, lookup, build = _progress(folder)
    full = fill(sale=dict(settlement=settlement(client),
                          disposition=disposition("0", "100000", None), evaluation_at_utc=NOW))
    response, _, writer = write(11, full)
    first_progress = go(response, writer)
    key = first_progress["handoff_key"]
    saved[key] = {"handoff_key": key, "target_menu": {"step": "保留的原 03 步數"}}
    resale = {"event_kind":"SALE_PROCEEDS", "trade_event_id":"sell-1",
              "trade_source_reference":"trade-1", **SCOPE}

    def check_original(record, cash_state, amount):
        response, result, writer = write(11, record)
        target = go(response, writer)
        assert target["status"] == "TARGET_RESUMED" and target["handoff_key"] == key, target
        assert target["target_menu"] == saved[key]["target_menu"] and opened == [3]
        assert target["cash_state"] == cash_state and target["current_usable_minor"] == amount
        assert result["disposition"]["retained_minor"] == 10_000_000
        assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='SELL'") == [(1,)]
        assert sql("SELECT COUNT(*) FROM _family_menu11_all_retained") == [(1,)]
        return result

    assert not check_original(resale, "SUFFICIENT", 10_000_000).get("writeback_plan")
    passed.append("全留重送沿原03步數和已保存去向，成交與接線各一筆")

    def moved(direction, amount, balance, proof_at, ref):
        proof = {**balance_proof(ref, balance), "as_of_utc": proof_at}
        write(6, {**SCOPE, "direction": direction, "deposit_type":"ACTUAL", "amount":amount,
                  "source_reference":ref, "verified_post_balance":proof,
                  "as_of_utc":proof_at, "evaluation_at_utc":proof_at})

    moved("DEPOSIT","20000","120000","2026-12-04T10:00:00Z","later-deposit")
    assert not check_original(full, "SUFFICIENT", 12_000_000).get("writeback_plan")
    # Emulate an older ledger, whose confirmed retention had no separate receipt table.
    with sqlite3.connect(remote) as isolated:
        isolated.execute("DROP TABLE _family_menu11_all_retained")
    raw = remote.read_bytes()
    assert check_original(full, "SUFFICIENT", 12_000_000).get("writeback_plan")
    passed.append("另入金後120000沿原03，並能從舊版原交割與確認重建去向")

    moved("WITHDRAWAL","30000","90000","2026-12-04T11:00:00Z","later-withdrawal")
    response, result, writer = write(11, resale)
    assert go(response, writer)["cash_state"] == "INSUFFICIENT"
    assert not check_original(resale, "INSUFFICIENT", 9_000_000).get("writeback_plan")
    held = saved.pop(key)
    blocked = go(response, writer)
    assert blocked["status"] == "WAIT_CASH_VERIFICATION" and opened == [3]
    saved[key] = held
    write(11, {**purchase, "event_occurred_at_utc":"2026-12-04T12:00:00Z"})
    assert not check_original(resale, "NEEDS_REVIEW", None).get("writeback_plan")
    passed.append("最新款不足或待核保留原03步數與去向，不另開或沿用舊款")

    fresh()
    opened, saved, lookup, build = _progress(folder)
    response, _, writer = store(settlement(client), disposition("30000","70000","BEFORE"))
    opened_target = go(response, writer)
    assert opened_target["status"] == "TARGET_OPENED"
    partial_key = opened_target["handoff_key"]
    saved[partial_key] = {"handoff_key": partial_key, "target_menu": {"step": "保留的部分領回原步"}}

    def partial_replay(expected, amount, shortfall=None):
        response, result, writer = write(11, resale)
        target = go(response, writer)
        assert target["status"] == "TARGET_RESUMED" and target["handoff_key"] == partial_key, target
        assert target["target_menu"] == saved[partial_key]["target_menu"] and opened == [3]
        assert (target["cash_state"], target["current_usable_minor"], target.get("cash_shortfall_minor")) == (expected, amount, shortfall), target
        if shortfall:
            assert target["cash_message"] == "比原留款少 NT$20,000", target
        assert not result.get("writeback_plan")
        assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='SELL'") == [(1,)]
        assert sql("SELECT COUNT(*) FROM family_cash_movement WHERE source_reference='transfer-1'") == [(1,)]
        return response, writer

    moved("DEPOSIT","20000","90000","2026-12-04T10:00:00Z","partial-added")
    partial_replay("SUFFICIENT",9_000_000)
    moved("WITHDRAWAL","40000","50000","2026-12-04T11:00:00Z","partial-later-out")
    response, writer = partial_replay("INSUFFICIENT",5_000_000,2_000_000)
    snapshot50, = sql("SELECT cash_snapshot_id FROM cash_balance_snapshot WHERE source_reference='proof:partial-later-out'")[0]
    capture("partial-withdrawal-current-cash","2026-12-04T11:00:00Z","50000",snapshot50)

    write(6,{**withdraw,"source_reference":"partial-unverified","as_of_utc":"2026-12-04T12:00:00Z",
             "evaluation_at_utc":"2026-12-04T12:00:00Z","verified_post_balance":None})
    response, writer = partial_replay("NEEDS_REVIEW",None)
    def failed_lookup(_context):
        raise RuntimeError("LOOKUP_UNAVAILABLE")
    try:
        flow.continue_target(writer,response,remote,file_id,build_target_menu=build,find_target_progress=failed_lookup)
    except RuntimeError as exc:
        assert str(exc) == "LOOKUP_UNAVAILABLE"
    else:
        raise AssertionError("Failed lookup treated as absent 03")
    assert opened == [3]
    write(6,{**withdraw,"source_reference":"partial-unverified","as_of_utc":"2026-12-04T12:00:00Z",
             "evaluation_at_utc":"2026-12-04T12:10:00Z",
             "verified_post_balance":{**balance_proof("partial-unverified","20000"),"as_of_utc":"2026-12-04T12:10:00Z"}})
    moved("DEPOSIT","65000","85000","2026-12-04T13:00:00Z","partial-refill")
    partial_replay("SUFFICIENT",8_500_000)
    passed.append("部分領回原03：90000、50000短20000、待核、補到85000均續原步；查進度失敗不新開")

    fresh()
    original_fill = fill(event_id="original-buy", source_reference="statement-first",
                         side="BUY", broker_execution_id="EXEC-001", position_after="100")
    _, first_fill, _ = write(11, original_fill)
    replayed_fill = {**original_fill, "event_id":"generated-again", "source_reference":"statement-reposted"}
    _, repeated, _ = write(11, replayed_fill)
    assert repeated["business_result"]["event_id"] == first_fill["business_result"]["event_id"] == "original-buy"
    assert repeated["business_result"]["already_recorded"] and not repeated.get("writeback_plan")
    assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(1,)]
    assert sql("SELECT quantity_decimal FROM portfolio_position") == [("100",)]
    assert sql("SELECT COUNT(*) FROM cash_balance_snapshot") == [(1,)]
    passed.append("同帳同券商成交號換內部編號和來源仍一筆，原股數和現金回件保留")

    distinct = {**replayed_fill, "broker_execution_id":"EXEC-002", "event_id":"another-fill"}
    distinct.pop("position_after")
    write(11, distinct)
    assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(2,)]
    try:
        write(11, {**replayed_fill, "price":"9999"})
    except ValueError as exc:
        assert str(exc) == "MENU11_BROKER_EXECUTION_FACTS_CONFLICT"
    else:
        raise AssertionError("同一券商成交號接受不同成交價")
    assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(2,)]
    write(11, {**replayed_fill, "event_id":"same-id-other-account", "account_key":"OTHER-K",
               "position_after":"100"})
    assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(3,)]
    passed.append("同時同價的不同券商成交號各一筆，帳別隔離，同識別矛盾留待核")

    fresh()
    tagged = {**original_fill, "source_reference":"BROKER_EXECUTION:EXEC-001"}
    write(11, tagged)
    with sqlite3.connect(remote) as isolated:
        isolated.execute("DROP TABLE _family_menu11_execution")
    raw = remote.read_bytes()
    _, recovered, _ = write(11, replayed_fill)
    assert recovered.get("writeback_plan") and recovered["business_result"]["event_id"] == "original-buy"
    assert sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='BUY'") == [(1,)]
    assert sql("SELECT broker_execution_id,event_id FROM _family_menu11_execution") == [
        ("EXEC-001", "original-buy")]
    passed.append("舊帳已有明示的券商成交號時補接原紀錄，不重記成交")

    fresh()
    settled_sale = {**full, "broker_execution_id":"SELL-001"}
    opened, saved, lookup, build = _progress(folder)
    response, _, writer = write(11, settled_sale)
    target = go(response, writer)
    saved[target["handoff_key"]] = target
    second_receipt = deepcopy(settled_sale)
    second_receipt.update(event_id="another-local-sell", source_reference="another-receipt")
    second_receipt["sale"]["settlement"].update(trade_event_id="another-local-sell",
                                                trade_source_reference="another-receipt")
    response, result, writer = write(11, second_receipt)
    assert not result.get("writeback_plan") and go(response, writer)["status"] == "TARGET_RESUMED"
    assert opened == [3] and sql("SELECT COUNT(*) FROM portfolio_event WHERE event_kind='SELL'") == [(1,)]
    passed.append("同一賣出改內部編號時沿原交割與原03回件")
    return (passed + clock_cases() + reconciliation_cases() + shared_statement_cases() + five_cash_cases()
            + [result["case"] for result in first_partial_target_cases()]
            + [result["case"] for result in late_withdrawal_cases()])


def main():
    args = argparse.ArgumentParser(description=__doc__)
    for name in ("entries", "lease", "archive", "menu04"):
        args.add_argument(f"--{name}", type=Path, required=True)
    args.add_argument("--household", choices=[member for member, _ in MEMBERS])
    args.add_argument("--legacy-cash-clock", action="store_true")
    args.add_argument("--shared-sale-baseline", action="store_true")
    args.add_argument("--five-case-baseline", action="store_true")
    args.add_argument("--first-handoff-only", action="store_true")
    args.add_argument("--first-handoff-baseline", action="store_true")
    args.add_argument("--late-withdrawal-only", action="store_true")
    args.add_argument("--late-withdrawal-baseline", action="store_true")
    args.add_argument("--cash-fixtures", type=Path)
    args = args.parse_args()
    if args.cash_fixtures is not None:
        args.cash_fixtures.mkdir(parents=True, exist_ok=True)
    root = args.archive
    family = Path("系統工程/Family")
    runtime = {6: root / "runtime/core" / family, 11: root / "runtime/record" / family}
    sys.path[:0] = [str(args.entries), str(args.lease), str(args.menu04 / "W5"), str(args.menu04 / "W7"), str(args.menu04 / "W8")]
    from family_conversation_lease import RECEIPT_HEADER
    import menu04_account_approval as approval
    results = {}
    with TemporaryDirectory(prefix="menu06-11-isolated-") as temp:
        for index,(member,alias) in enumerate(MEMBERS,1):
            if args.household and member != args.household:
                continue
            path = Path(temp) / member
            path.mkdir()
            cls = getattr(__import__(member.lower() + "_menu_entry"), member + "Work")
            results[member] = exercise(cls,alias,index,path,runtime,RECEIPT_HEADER,approval,
                                       legacy_cash_clock=args.legacy_cash_clock, cash_fixtures=args.cash_fixtures,
                                       shared_sale_baseline=args.shared_sale_baseline,
                                       five_case_baseline=args.five_case_baseline,
                                       first_handoff_only=args.first_handoff_only,
                                       first_handoff_baseline=args.first_handoff_baseline,
                                       late_withdrawal_only=args.late_withdrawal_only,
                                       late_withdrawal_baseline=args.late_withdrawal_baseline)
    print(json.dumps(results,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
