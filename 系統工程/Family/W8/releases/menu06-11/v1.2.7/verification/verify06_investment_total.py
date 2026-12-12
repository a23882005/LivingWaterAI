"""Verify Menu 06's real staging bridge and the Menu 04 cash input."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from verify06_11 import NOW, case_fixture, disposition, fill, load, settlement

MEMBERS = (("AR", "Arthur"), ("JO", "Joseph"), ("MOU", "mou"), ("LI", "Lilian"))
FAMILY = Path("系統工程/Family")
DAY = "2026-12-04T"


def check_member(folder, runtime, approval, account, alias):
    client = "fam_" + sha256(account.encode()).hexdigest()[:32]
    ledger = folder / "synthetic.db"
    case_fixture(ledger, client, alias)
    mutation = load(runtime, "on_demand_mutations")
    entry = load(runtime, "menu06_11_entry")
    flow = load(runtime, "menu06_11_flow")
    cash = load(runtime, "cash_movements")
    owner = {"client_id": client, "account": "K", "broker": "SYNTHETIC",
             "currency": "TWD", "funding_domain": "INVESTMENT"}
    scope = (client, "K", "TWD")
    opens, progress = [], {}
    serial = 0

    def seed(bank_amount, hour, label, *, posted=None, bank_scope=scope):
        when = DAY + hour + ":00:00Z"
        with sqlite3.connect(ledger) as db:
            checked = DAY + (posted or hour) + ":00:00Z"
            cash._append_cash(db, bank_scope, label, when, checked, label,
                              (bank_amount * 100, 0, 0, 0), "synthetic bank statement")

    def stage(record, operation="new_funding"):
        nonlocal serial
        serial += 1
        sealed = folder / f"sealed-{serial}.db"
        shutil.copyfile(ledger, sealed)
        stager = mutation.OnDemandMutationStager(
            auth=SimpleNamespace(require_login=lambda: account),
            login_account=account, client_id=client, family_alias=alias,
            official_drive_file_id="synthetic-" + account, downloaded_db_path=sealed,
            verified_drive_sha256=sha256(sealed.read_bytes()).hexdigest(), staging_dir=folder,
            writeback_document_id="synthetic-coordination",
        )
        result = stager.stage(operation, {
            "request_id": f"synthetic-{serial}", "owner_confirmed": True, "record": record,
        })
        if "writeback_plan" in result:
            shutil.copyfile(result["writeback_plan"]["candidate"]["path"], ledger)
            stager.writer.verify_readback(result["writeback_plan"], ledger, "synthetic-" + account,
                                          result["readback_checks"])
        return result, stager.writer

    def open_menu(path):
        def select(n):
            assert n == 3
            opens.append(n)
            return {"menu": n, "step": "保留原配置"}
        return SimpleNamespace(select=select)

    def resume(result, writer):
        return flow.continue_target(writer, result, ledger, "synthetic-" + account,
                                    build_target_menu=open_menu,
                                    find_target_progress=lambda c: progress.get(c["handoff_key"]))

    def total(amount, hour, label, received=None):
        return {"account_channel": entry.DOMESTIC_BANK, "command": entry.DOMESTIC_TOTAL,
                "account_key": "K", "currency": "TWD", "investment_total": str(amount),
                "source_reference": label, "as_of_utc": DAY + hour + ":00:00Z",
                "evaluation_at_utc": DAY + (received or hour) + ":00:00Z"}

    def read04(expected, hour, bank_amount, label):
        with sqlite3.connect(ledger) as db:
            db.row_factory = sqlite3.Row
            names = ("cash_balance_snapshot", "portfolio_account", "currency_registry")
            tables = {name: [dict(row) for row in db.execute("SELECT * FROM " + name)] for name in names}
            tables["family_domestic_investment_total"] = cash._observation.investment_total_rows(db, client)
        cutoff = DAY + hour + ":00:00Z"
        source_sha = sha256(ledger.read_bytes()).hexdigest()
        snapshot = {"client_id": client, "tables": tables, "source_sha256": source_sha,
                    "payload_digest": approval.digest(tables)}
        source = folder / "04-approved.json"
        source.write_text(json.dumps({
            "schema_version": "Family.W8.Menu04AccountApproval.v1", "owner": owner,
            "source_db_sha256": source_sha, "source_reference": "synthetic-04",
            "effective_at": cutoff, "cash_snapshot_id": label, "available_cash": str(bank_amount),
        }))
        result = approval.read({"local_path": source, "sha256": sha256(source.read_bytes()).hexdigest()},
                               {"client_snapshot": {"payload": snapshot}, "client_id": client,
                                "owner": owner, "trade_authorization": "NONE",
                                "evaluation_at": cutoff, "run_id": "isolated"}, db_path=ledger)
        assert float(result["available_cash"]) == expected, result
        return result

    def apply_total(amount, hour, label, received=None):
        result, writer = stage(total(amount, hour, label, received))
        return result, resume(result, writer)

    def fresh_totals():
        ledger.unlink()
        case_fixture(ledger, client, alias)
        opens.clear()
        progress.clear()

    def pending04(hour):
        with sqlite3.connect(ledger) as db:
            table = cash._observation.investment_total_rows(db, client)
        snapshot = {"tables": {"family_domestic_investment_total": table, "cash_balance_snapshot": []}}
        details = approval.domestic_cash_details(snapshot, owner, cash.clock(DAY + hour + ":00:00Z"))
        assert details["investment_total_minor"] == 4000000
        assert details["usable_investment_minor"] is None

    def assert_total_only(count):
        with sqlite3.connect(ledger) as db:
            assert db.execute("SELECT COUNT(*) FROM family_domestic_investment_total").fetchone() == (count,)
            assert db.execute("SELECT COUNT(*) FROM funding_source").fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM portfolio_position").fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM portfolio_event").fetchone() == (0,)
            assert not db.execute("SELECT 1 FROM sqlite_schema WHERE name='family_cash_movement'").fetchone()

    assert entry.menu06_intake({"account_channel": entry.DOMESTIC_BANK})["text"] == entry.DOMESTIC_QUESTION
    assert entry.menu06_intake({"account_channel": entry.OVERSEAS_ACCOUNT})["choices"] == [
        "已完成入金", "已完成出金"]
    seed(200000, "08", "bank-200k")
    for amount, hour, label in [(30000, "09", "first"), (40000, "10", "second")]:
        staged, writer = stage(total(amount, hour, label))
        result = resume(staged, writer)
        assert result["status"] == "TARGET_OPENED", result
        progress[result["handoff_key"]] = result
        read04(amount, hour, 200000, "bank-200k")
    staged, writer = stage(total(40000, "10", "second"))
    assert not staged.get("writeback_plan") and resume(staged, writer)["status"] == "TARGET_RESUMED"
    staged, writer = stage(total(40000, "11", "same-total"))
    assert resume(staged, writer)["status"] == "NO_TARGET_HANDOFF" and opens == [3, 3]
    staged, writer = stage(total(30000, "07", "late-backfill", "12"))
    assert resume(staged, writer)["status"] == "NO_TARGET_HANDOFF"
    read04(40000, "12", 200000, "bank-200k")
    read04(30000, "09", 200000, "bank-200k")
    read04(200000, "08", 200000, "bank-200k")

    staged, writer = stage(total(0, "13", "zero"))
    assert resume(staged, writer)["status"] == "NO_TARGET_HANDOFF"
    read04(0, "13", 200000, "bank-200k")
    staged, writer = stage(total(50000, "14", "only-50k"))
    assert resume(staged, writer)["status"] == "TARGET_OPENED"
    read04(50000, "14", 200000, "bank-200k")
    seed(30000, "15", "bank-30k")
    assert read04(30000, "15", 30000, "bank-30k")["domestic_investment"]["investment_shortfall_minor"] == 2000000
    staged, writer = stage(total(35000, "16", "owner-reduced"))
    assert resume(staged, writer)["status"] == "NO_TARGET_HANDOFF"
    read04(30000, "16", 30000, "bank-30k")
    seed(35000, "17", "post-buy-already-deducted")
    read04(35000, "17", 35000, "post-buy-already-deducted")
    with sqlite3.connect(ledger) as db:
        assert not db.execute("SELECT 1 FROM sqlite_schema WHERE name='family_cash_movement'").fetchone()
        assert db.execute("SELECT COUNT(*) FROM portfolio_event").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM funding_source").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM family_domestic_investment_total").fetchone()[0] == 7
    for legacy in ({"direction": "DEPOSIT", "deposit_type": "PLANNED"},
                   {"already_posted": False}, {"direction": "WITHDRAWAL", "transfer_status": "PLANNED"}):
        old = ledger.read_bytes()
        assert stage(legacy)[0]["status"] == "USE_CURRENT_MENU06"
        assert ledger.read_bytes() == old
    with sqlite3.connect(ledger) as db:
        writer = load(runtime, "official_mutations").make_writer("new_funding", client)
        assert writer(db, {"client_id": client, "record": {"deposit_type": "PLANNED"}})["status"] == "USE_CURRENT_MENU06"
        assert db.execute("SELECT COUNT(*) FROM funding_source").fetchone()[0] == 0
    assert stage({**total(100, "18", "wrong-currency"), "currency": "JPY"})[0]["status"] == "INVESTMENT_TOTAL_NEEDS_REVIEW"
    assert stage({**total(100, "18", "wrong-account"), "account_key": "UNKNOWN"})[0]["status"] == "INVESTMENT_TOTAL_NEEDS_REVIEW"

    foreign = (client, "OTHER-K", "TWD")
    with sqlite3.connect(ledger) as db:
        cash._append_cash(db, foreign, "foreign-initial", DAY+"07:00:00Z", DAY+"07:00:00Z",
                          "foreign-initial", (10000000, 0, 0, 0), "synthetic proof")
    def transfer(direction, reference, measured, bank, hour, *, key=foreign[1]):
        when = DAY + hour + ":00:00Z"
        return dict(account_channel=entry.OVERSEAS_ACCOUNT, account_key=key, currency=foreign[2],
                    direction=direction, transfer_status="CONFIRMED", amount="30000",
                    source_reference=reference, as_of_utc=when, evaluation_at_utc=when,
                    verified_post_balance={
                        "account_key": key, "currency": foreign[2], "source_reference": measured,
                        "includes_movement_reference": reference, "as_of_utc": when,
                        "settled_cash_before_payable": str(bank), "pending_receivable": "0",
                        "pending_payable": "0", "reserved": "0", "nonoverlap_evidence": "synthetic proof"})
    deposit = transfer("DEPOSIT", "deposit", "bank-confirmed-deposit", 130000, "18")
    assert stage({**deposit, "transfer_status": "IN_TRANSIT"})[0]["status"] == "CASH_MOVEMENT_PENDING"
    staged, writer = stage(deposit)
    assert staged["business_result"]["available_minor"] == 13000000
    event = resume(staged, writer)
    progress[event["handoff_key"]] = event
    staged, writer = stage(deposit)
    assert "writeback_plan" not in staged and resume(staged, writer)["status"] == "TARGET_RESUMED"
    staged, writer = stage(transfer("WITHDRAWAL", "withdrawal", "bank-confirmed-withdrawal", 100000, "19"))
    assert staged["business_result"]["available_minor"] == 10000000
    assert resume(staged, writer)["status"] == "NO_TARGET_HANDOFF"
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT COUNT(*) FROM family_cash_movement").fetchone()[0] == 2
        db.execute("INSERT INTO portfolio_account VALUES (?, 'OUT-K')", (client,))
        db.execute("""INSERT INTO cash_account_scope
                    VALUES (?, 'OUT-K', 'TWD', 'MATCHED', 'DOCUMENT', 'synthetic account', ?)""",
                   (client, DAY+"07:00:00Z"))
        cash._append_cash(db, (client, "OUT-K", "TWD"), "out-initial", DAY+"07:00:00Z",
                          DAY+"07:00:00Z", "out-initial", (10000000, 0, 0, 0), "synthetic proof")
    actual_out = transfer("WITHDRAWAL", "actual-outbound", "confirmed-outbound", 70000, "19", key="OUT-K")
    staged, writer = stage(actual_out)
    assert staged["business_result"]["available_minor"] == 7000000
    assert resume(staged, writer)["status"] == "NO_TARGET_HANDOFF"
    assert "writeback_plan" not in stage(actual_out)[0]

    ledger.unlink()
    case_fixture(ledger, client, alias)
    original = fill(sale={"settlement": settlement(client),
                          "disposition": disposition("0", "100000", None), "evaluation_at_utc": NOW})
    staged, writer = stage(original, "record_event")
    original_target = resume(staged, writer)
    assert original_target["status"] == "TARGET_OPENED", original_target
    key = original_target["handoff_key"]
    progress[key] = {"handoff_key": key, "target_menu": {"menu": 3, "step": "原步數"}}
    original_cash = staged["disposition"]["cash_snapshot_id"]
    late = {"event_kind": "SALE_PROCEEDS", "trade_event_id": "sell-1",
            "trade_source_reference": "trade-1", "account_key": "K", "currency": "TWD",
            "disposition": {"status": "CONFIRMED", "withdrawn": "30000", "retained": "70000",
                            "withdrawal": {"source_reference": "late-withdrawal",
                                           "as_of_utc": DAY+"10:00:00Z",
                                           "verified_cash_snapshot_id": original_cash,
                                           "snapshot_relation": "BEFORE"}},
            "evaluation_at_utc": DAY+"11:00:00Z"}
    staged, writer = stage(late, "record_event")
    assert staged["disposition"]["current_usable_minor"] == 7000000
    assert resume(staged, writer)["target_menu"] == {"menu": 3, "step": "原步數"}
    staged, writer = stage(late, "record_event")
    assert "writeback_plan" not in staged and resume(staged, writer)["handoff_key"] == key
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT amount_minor FROM family_cash_movement").fetchall() == [(3000000,)]
        assert db.execute("SELECT COUNT(*) FROM funding_source").fetchone()[0] == 0

    fresh_totals()
    initial, pending = apply_total(40000, "09", "pending-total")
    original_total = initial["business_result"]["total_id"]
    assert pending["status"] == "NO_TARGET_HANDOFF"
    pending04("09")
    seed(200000, "08", "wrong-account", bank_scope=(client, "OTHER-K", "TWD"))
    seed(200000, "08", "wrong-currency", bank_scope=(client, "K", "USD"))
    assert apply_total(40000, "09", "pending-total", "10")[1]["status"] == "NO_TARGET_HANDOFF"
    seed(0, "08", "verified-zero", posted="10")
    assert apply_total(40000, "09", "pending-total", "10")[1]["status"] == "NO_TARGET_HANDOFF"
    assert read04(0, "10", 0, "verified-zero")["domestic_investment"]["usable_investment_minor"] == 0
    seed(200000, "10", "valid-bank-proof", posted="11")
    assert apply_total(40000, "09", "pending-total", "10")[1]["status"] == "NO_TARGET_HANDOFF"
    assert read04(40000, "11", 200000, "valid-bank-proof")["domestic_investment"]["usable_investment_minor"] == 4000000
    saved, target = apply_total(40000, "09", "pending-total", "11")
    assert target["status"] == "TARGET_OPENED", target
    assert opens == [3] and saved["writeback_plan"]
    receipt = saved["business_result"]
    assert receipt["total_id"] == original_total and receipt["confirmed_at_utc"] == DAY + "11:00:00Z"
    assert receipt["confirmation_cash_snapshot_id"] == "valid-bank-proof"
    key = target["handoff_key"]
    progress[key] = {**target, "target_menu": {"menu": 3, "step": "原 03 進度"}}
    replayed, target = apply_total(40000, "12", "same-amount-report")
    assert "writeback_plan" not in replayed
    assert replayed["business_result"]["total_id"] == original_total
    assert target == {"status": "TARGET_RESUMED", "handoff_key": key, "target_menu": progress[key]["target_menu"]}
    assert apply_total(40000, "09", "pending-total", "11")[1] == target and opens == [3]
    assert apply_total(40000, "09", "pending-total")[1]["status"] == "NO_TARGET_HANDOFF"
    pending04("09")
    with sqlite3.connect(ledger) as db:
        assert db.execute("""SELECT effective_at_utc,received_at_utc,increase_confirmed
                              FROM family_domestic_investment_total""").fetchall() == [
            (DAY + "09:00:00Z", DAY + "09:00:00Z", 0)]
        assert db.execute("""SELECT confirmed_at_utc,cash_snapshot_id,usable_minor
                              FROM family_domestic_investment_confirmation""").fetchall() == [
            (DAY + "11:00:00Z", "valid-bank-proof", 4000000)]
    assert_total_only(1)

    fresh_totals()
    initial, _ = apply_total(40000, "09", "legacy-pending")
    with sqlite3.connect(ledger) as db:
        # A same-amount entry written again by v1.2.2 while reconciling.
        db.execute("INSERT INTO family_domestic_investment_total VALUES (?,?,?,?,?,?,?,?)",
                   (*scope, DAY + "10:00:00Z", DAY + "10:00:00Z", 4000000, "legacy-repeat", 0))
    seed(200000, "10", "reentry-proof", posted="11")
    replayed, target = apply_total(40000, "11", "first-retry")
    assert target["status"] == "TARGET_OPENED" and opens == [3]
    assert replayed["business_result"]["total_id"] == initial["business_result"]["total_id"]
    progress[target["handoff_key"]] = target
    assert apply_total(40000, "10", "legacy-repeat", "11")[1]["status"] == "TARGET_RESUMED"
    assert_total_only(2)

    fresh_totals()
    seed(200000, "08", "bank-first")
    _, target = apply_total(40000, "09", "total-after-proof")
    assert target["status"] == "TARGET_OPENED"
    progress[target["handoff_key"]] = target
    seed(180000, "10", "later-proof")
    replayed, target = apply_total(40000, "09", "total-after-proof", "10")
    assert target["status"] == "TARGET_RESUMED" and opens == [3]
    assert "writeback_plan" not in replayed
    assert apply_total(40000, "11", "new-same-amount")[1]["status"] == "NO_TARGET_HANDOFF"
    assert_total_only(2)

    fresh_totals()
    assert apply_total(40000, "09", "old-pending")[1]["status"] == "NO_TARGET_HANDOFF"
    assert apply_total(0, "10", "newer-effective-total")[1]["status"] == "NO_TARGET_HANDOFF"
    seed(200000, "10", "late-proof", posted="11")
    superseded, target = apply_total(40000, "09", "old-pending", "11")
    assert target["status"] == "NO_TARGET_HANDOFF" and not superseded["business_result"]["is_current"]
    assert read04(0, "11", 200000, "late-proof")["domestic_investment"]["investment_total_minor"] == 0
    assert opens == []
    assert_total_only(2)
    print(f"{alias}: late domestic proof, historical cutoff, same-ID resume, wrong scope, zero and superseded total PASS")
    print(f"{alias}: Menu 06 writer, original 11 and 03 continuity, Menu 04 bank cash PASS")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--menu04", type=Path, required=True)
    parser.add_argument("--account", choices=[account for account, _ in MEMBERS])
    args = parser.parse_args()
    sys.path[:0] = [str(args.menu04 / "W5"), str(args.menu04 / "W8")]
    import menu04_account_approval
    with TemporaryDirectory(prefix="menu06-investment-") as temp:
        for account, alias in MEMBERS:
            if args.account and account != args.account:
                continue
            folder = Path(temp, account)
            folder.mkdir()
            check_member(folder, args.runtime, menu04_account_approval, account, alias)
