"""Prove that one sale receipt row reuses its original event and readback."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from verify06_11 import MEMBERS, NOW, SCOPE, case_fixture, disposition, fill, load, settlement

ROW = "voucher:example-a:row:1"
OTHER_ROW = "voucher:example-a:row:2"
TRADE = "2026-12-01T09:00:00Z"


def exercise(runtime, household, alias, index, folder, baseline):
    flow = load(runtime, "menu06_11_flow")
    mutation = load(runtime, "official_mutations")
    client = "fam_" + f"{index:032x}"
    outcomes = []

    def check(case, actual, expected, *, reproducer=False):
        passed = actual == expected
        assert passed == (not (baseline and reproducer)), (household, case, actual, expected)
        outcomes.append({"case": case, "actual": actual, "expected": expected, "passed": passed})

    def ledger(name):
        path = folder / f"{name}.db"
        case_fixture(path, client, alias)
        return path

    def send(path, record, *, write=None, clock=TRADE):
        before = path.read_bytes()
        with sqlite3.connect(path) as db, patch.object(mutation, "now", return_value=clock):
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            changes = db.total_changes
            result = flow.process(db, mutation, "record_event", client, record)
            assert (db.total_changes > changes) is result["changed"]
        if write is not None:
            assert result["changed"] is write, (record["event_kind"], result)
        if not result["changed"]:
            assert before == path.read_bytes()
        return result

    def read(path, event, ref=ROW):
        request = dict(event_kind="SALE_PROCEEDS", trade_event_id=event, trade_source_reference=ref,
                       evaluation_at_utc=NOW, **SCOPE)
        response = send(path, request, write=False, clock=NOW)
        sale = response["disposition"] or {}
        return [response["status"], sale.get("gross_sale_amount")]

    def sales(path):
        with sqlite3.connect(path) as db:
            count = db.execute("SELECT count(*) FROM portfolio_event WHERE event_kind='SELL'").fetchone()[0]
            rows = db.execute("""SELECT q.after_value, p.after_value
                FROM portfolio_event e
                JOIN portfolio_event_change q USING (client_id,event_id)
                JOIN portfolio_event_change p USING (client_id,event_id)
                WHERE e.event_kind='SELL' AND q.field_name='filled_quantity' AND p.field_name='filled_price'""")
            return [count, str(sum((Decimal(q) * Decimal(p) for q, p in rows), Decimal(0)))]

    def snapshot_counts(path):
        with sqlite3.connect(path) as db:
            return [db.execute("SELECT COUNT(*) FROM portfolio_snapshot_run").fetchone()[0],
                    db.execute("SELECT COUNT(*) FROM portfolio_position").fetchone()[0]]

    def id_for(result):
        return result["business_result"]["event_id"]

    original = fill(event_id="sale-original", source_reference=ROW, event_occurred_at_utc=TRADE)
    alternate = dict(original, event_id="sale-regenerated")
    path = ledger("single")
    first = send(path, original, write=True)
    same = send(path, original, write=False)
    check("same_id_uses_original_receipt",
          [id_for(first), id_for(same), same["business_result"]["already_recorded"], *sales(path)],
          ["sale-original", "sale-original", True, 1, "100200"])

    saved = send(path, alternate)
    check("new_internal_id_same_row",
          [id_for(saved), saved["changed"], *sales(path)],
          ["sale-original", False, 1, "100200"], reproducer=True)
    if baseline:
        assert [id_for(saved), saved["changed"], *sales(path)] == ["sale-regenerated", True, 2, "200400"]
    check("original_event_readback", read(path, id_for(first)), ["TRADE_ALREADY_RECORDED", "100200"])
    check("no_second_readable_sale", read(path, "sale-regenerated"),
          ["TRADE_NOT_RECORDED_AS_OF", None], reproducer=True)

    two = ledger("two-rows")
    send(two, original, write=True)
    extra = dict(original, event_id="sale-row-2", source_reference=OTHER_ROW)
    send(two, extra, write=True)
    check("two_identical_values_different_rows_without_broker_id",
          [*sales(two), read(two, "sale-original"), read(two, "sale-row-2", OTHER_ROW)],
          [2, "200400", ["TRADE_ALREADY_RECORDED", "100200"], ["TRADE_ALREADY_RECORDED", "100200"]])

    broker = ledger("two-executions")
    send(broker, dict(original, broker_execution_id="EXEC-001"), write=True)
    send(broker, dict(extra, broker_execution_id="EXEC-002"), write=True)
    reprinted = send(broker, dict(alternate, broker_execution_id="EXEC-001",
                                   source_reference="voucher:second-copy:row:1"), write=False)
    check("broker_id_remains_authoritative", [id_for(reprinted), *sales(broker)], ["sale-original", 2, "200400"])
    if baseline:
        return outcomes

    scope = ledger("scope")
    send(scope, original, write=True)
    send(scope, dict(alternate, source_reference="voucher:example-b:row:1"), write=True)
    send(scope, dict(alternate, event_id="other-account-fill", account_key="OTHER-K"), write=True)
    send(scope, dict(alternate, event_id="other-currency-fill", currency="USD"), write=True)
    check("different_source_account_or_currency_remains_distinct", sales(scope), [4, "400800"])

    quoted = ledger("without-broker-id-on-repost")
    send(quoted, dict(original, broker_execution_id="EXEC-003"), write=True)
    check("same_row_without_broker_id_on_repost",
          [id_for(send(quoted, alternate, write=False)), *sales(quoted)], ["sale-original", 1, "100200"])

    for case, record, reason in (
            ("same_row_changed_facts_preserves_original", dict(alternate, price="1003"),
             "MENU11_SOURCE_ROW_FACTS_CONFLICT"),
            ("id_owned_by_another_row_preserves_both", dict(alternate, event_id="sale-row-2"),
             "MENU11_EVENT_ID_CONFLICT")):
        before = two.read_bytes()
        try:
            send(two, record)
        except ValueError as exc:
            check(case, [str(exc), two.read_bytes() == before, *sales(two)], [reason, True, 2, "200400"])
        else:
            raise AssertionError((household, case))

    combined = ledger("positions")
    original_position = dict(original, position_after="200", position_as_of_utc=TRADE)
    send(combined, original_position, write=True)
    response = send(combined, dict(original_position, event_id="position-replay"), write=False)
    check("same_row_no_repeated_holdings",
          [id_for(response), response["business_result"]["position_updated"], *snapshot_counts(combined), *sales(combined)],
          ["sale-original", True, 1, 1, 1, "100200"])

    settled_path = ledger("retained")
    cleared = settlement(client)
    cleared.update(trade_event_id="sale-original", trade_source_reference=ROW)
    settled = dict(original, sale=dict(settlement=cleared, disposition=disposition("0", "100000", None),
                                      evaluation_at_utc=NOW))
    first_done = send(settled_path, settled, write=True, clock=NOW)
    assert first_done["disposition"]["status"] == "READY_REINVEST"
    same = send(settled_path, original, write=False, clock=NOW)
    replay_cleared = dict(cleared, trade_event_id="sale-regenerated")
    retry = dict(alternate, sale=dict(settled["sale"], settlement=replay_cleared))
    full = send(settled_path, retry, write=False, clock=NOW)
    check("settlement_and_original_handoff_keys_preserved",
          [id_for(same), id_for(full), same["disposition"]["handoff_key"], full["disposition"]["handoff_key"]],
          ["sale-original", "sale-original", first_done["disposition"]["handoff_key"],
           first_done["disposition"]["handoff_key"]])

    writer = SimpleNamespace(binding=SimpleNamespace(file_id="fixture", client_id=client),
                             verify_existing_readback=lambda *_: None)
    opened = []

    def resume(reply, progress, *, path=settled_path):
        staged = dict(reply, client_id=client, source_sha256="fixture", readback_checks=reply["checks"])
        def select(menu):
            opened.append(menu)
            return "first-progress"

        return flow.continue_target(writer, staged, path, "fixture",
                                    build_target_menu=lambda _: SimpleNamespace(select=select),
                                    find_target_progress=lambda context: dict(handoff_key=context["handoff_key"],
                                        target_menu="original-progress") if progress else None)

    check("pure_replay_does_not_open_new_03",
          [resume(same, False)["status"], resume(full, False)["status"], opened],
          ["NO_TARGET_HANDOFF", "NO_TARGET_HANDOFF", []])
    old = resume(full, True)
    check("existing_03_progress_is_reused", [old["status"], old["target_menu"], opened],
          ["TARGET_RESUMED", "original-progress", []])

    later = ledger("new-settlement")
    send(later, original, write=True)
    accepted = send(later, retry, write=True, clock=NOW)
    handoff = resume(accepted, False, path=later)
    check("new_settlement_on_original_sale_can_start_03",
          [id_for(accepted), *sales(later), handoff["status"], handoff["target_menu"], opened[:]],
          ["sale-original", 1, "100200", "TARGET_OPENED", "first-progress", [3]])
    return outcomes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--household", choices=[name for name, _ in MEMBERS])
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="menu11-receipt-row-") as tmp:
        for index, (member, alias) in enumerate(MEMBERS, 1):
            if args.household and args.household != member:
                continue
            ledger_dir = Path(tmp) / member
            ledger_dir.mkdir()
            items = exercise(args.runtime.resolve(), member, alias, index, ledger_dir, args.baseline)
            print(json.dumps(dict(household=member, cases=items), ensure_ascii=False))
