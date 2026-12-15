"""Verify when a registered sale becomes visible to Menu 11's readonly lookup."""
import argparse
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from verify06_11 import MEMBERS, SCOPE, case_fixture, disposition, fill, load, settlement


OCCURRED = "2026-12-01T09:00:00Z"
RECORDED = "2026-12-02T09:00:00Z"
SETTLED_CHECKED = "2026-12-03T09:30:00Z"
WITHDRAWN = "2026-12-03T10:00:00Z"
WITHDRAWAL_RECORDED = "2026-12-03T10:10:00Z"
BALANCE_SEEN = "2026-12-03T11:00:00Z"
BALANCE_CHECKED = "2026-12-03T12:00:00Z"
NOW = "2026-12-04T09:00:00Z"
SALE = dict(event_kind="SALE_PROCEEDS", trade_event_id="sell-1", trade_source_reference="trade-1", **SCOPE)
HIDDEN = "TRADE_NOT_RECORDED_AS_OF"
WAITING = ["TRADE_ALREADY_RECORDED", "WAIT_SETTLEMENT", "100200", "sell-1"]


def exercise(runtime, member, alias, index, ledger, baseline):
    flow = load(runtime, "menu06_11_flow")
    mutation = load(runtime, "official_mutations")
    client = "fam_" + f"{index:032x}"
    case_fixture(ledger, client, alias)
    outcomes = []

    def run(record, *, at=NOW, operation="record_event", writing=False, owner=client):
        prior = ledger.read_bytes()
        with sqlite3.connect(ledger) as db, patch.object(mutation, "now", return_value=at):
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            changes = db.total_changes
            result = flow.process(db, mutation, operation, owner, record)
            assert result["changed"] is writing
            if not writing:
                assert db.total_changes == changes
        if not writing:
            assert ledger.read_bytes() == prior
        return result

    def lookup(cutoff=None):
        record = SALE if cutoff is None else dict(SALE, evaluation_at_utc=cutoff)
        return run(record)

    def check(label, value, expected, *, baseline_bug=False):
        passed = value == expected
        assert passed == (not (baseline and baseline_bug)), (member, label, value, expected)
        outcomes.append(dict(case=label, actual=value, expected=expected, passed=passed))

    def sale_info(response):
        proceeds = response["disposition"] or {}
        return [response["status"], proceeds.get("status"), proceeds.get("gross_sale_amount"),
                response["business_result"].get("event_id")]

    if not baseline:
        check("missing_sale", sale_info(lookup(RECORDED)), [HIDDEN, None, None, None])
    receipt = run(fill(event_occurred_at_utc=OCCURRED), at=RECORDED, writing=True)
    assert receipt["business_result"]["event_id"] == "sell-1"
    with sqlite3.connect(ledger) as db:
        assert db.execute("""SELECT event_occurred_at_utc,received_at_utc
            FROM portfolio_event WHERE client_id=? AND event_id=?""",
            (client,"sell-1")).fetchone() == (OCCURRED, RECORDED)

    early_cutoffs = {
        "before_execution": "2026-12-01T08:59:59Z",
        "executed_not_registered": "2026-12-01T09:00:01Z",
        "just_before_registration": "2026-12-02T08:59:59Z",
    }
    early_results = {}
    for label, cutoff in early_cutoffs.items():
        response = lookup(cutoff)
        check(label, sale_info(response), [HIDDEN, None, None, None], baseline_bug=True)
        if baseline:
            assert sale_info(response) == WAITING
        else:
            assert response["business_result"] == {
                "status": HIDDEN, "text": "截至這一輪，尚無這筆成交紀錄。"}
            assert response["checks"] == []
        early_results[label] = response

    at_registration = lookup(RECORDED)
    check("at_registration", sale_info(at_registration), WAITING)
    check("current_without_clearing_proof", sale_info(lookup()), WAITING)

    clear = settlement(client)
    run(dict(SALE, settlement=clear, disposition=disposition("0", "100000", None),
             evaluation_at_utc=SETTLED_CHECKED), at=SETTLED_CHECKED, writing=True)
    check("late_clearing_leaves_registration_round", lookup(RECORDED), at_registration)
    before_check = "2026-12-03T09:29:59Z"
    check("cleared_statement_before_verification", sale_info(lookup(before_check)), WAITING)
    settled = lookup(SETTLED_CHECKED)
    check("clearing_visible_at_verification", sale_info(settled),
          ["TRADE_ALREADY_RECORDED", "READY_REINVEST", "100200", "sell-1"])

    terms = disposition("30000", "70000", None)
    terms["withdrawal"] = dict(source_reference="late-proof-test", as_of_utc=WITHDRAWN)
    after_withdrawal = run(dict(SALE, settlement=clear, disposition=terms,
                                evaluation_at_utc=WITHDRAWAL_RECORDED),
                           at=WITHDRAWAL_RECORDED, writing=True)
    original_withdrawal = after_withdrawal["disposition"]["withdrawal_result"]["movement_id"]
    proof = dict(**SCOPE, as_of_utc=BALANCE_SEEN, source_reference="late-proof-balance",
                 includes_movement_reference="late-proof-test", settled_cash_before_payable="70000",
                 pending_receivable="0", pending_payable="0", reserved="0",
                 nonoverlap_evidence="synthetic statement")
    run(dict(**SCOPE, direction="WITHDRAWAL", amount="30000", source_reference="late-proof-test",
             as_of_utc=WITHDRAWN, evaluation_at_utc=BALANCE_CHECKED, verified_post_balance=proof),
        operation="cash_movement", at=BALANCE_CHECKED, writing=True)
    check("late_withdrawal_leaves_registration_round", lookup(RECORDED), at_registration)
    check("late_withdrawal_leaves_original_retention_round", lookup(SETTLED_CHECKED), settled)
    for label, cutoff in early_cutoffs.items():
        check("late_proofs_leave_" + label, lookup(cutoff), early_results[label])

    current = lookup()
    current_check = current["disposition"]
    check("current_keeps_original_sale_and_withdrawal",
          [current_check["trade_event_id"], current_check["withdrawal_result"]["movement_id"],
           current_check["current_usable_minor"]], ["sell-1", original_withdrawal, 7_000_000])

    writer = SimpleNamespace(binding=SimpleNamespace(client_id=client, file_id="synthetic"),
                             verify_existing_readback=lambda *_: None)
    opened = []
    staged = dict(lookup(BALANCE_CHECKED), client_id=client, source_sha256="synthetic")
    staged["readback_checks"] = staged["checks"]
    handoff = flow.continue_target(writer, staged, ledger, "synthetic",
                                   build_target_menu=lambda _: opened.append(3),
                                   find_target_progress=lambda _: None)
    check("history_has_no_new_03", [handoff["status"], opened], ["NO_TARGET_HANDOFF", []])

    for name, owner, override, expected in (
            ("wrong_family", "outside", {},
             "MENU06_11_READBACK_ROW_REQUIRED" if baseline else "MENU11_CLIENT_MISMATCH"),
            ("wrong_account", client, {"account_key": "OTHER-K"}, "MENU11_TRADE_SOURCE_MISMATCH"),
            ("wrong_currency", client, {"currency": "USD"}, "MENU11_TRADE_CURRENCY_OR_SIDE_MISMATCH")):
        prior = ledger.read_bytes()
        try:
            run(dict(SALE, **{"evaluation_at_utc": RECORDED, **override}), owner=owner)
        except (ValueError, PermissionError, RuntimeError) as exc:
            check(name, str(exc), expected)
        else:
            raise AssertionError((member, name))
        assert ledger.read_bytes() == prior
    return outcomes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True, help="Assembled record route's Family directory")
    parser.add_argument("--household", choices=[name for name, _ in MEMBERS])
    parser.add_argument("--baseline", action="store_true", help="Expect the three early-sale reproductions")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="menu11-registered-cutoff-") as root:
        for index, (member, alias) in enumerate(MEMBERS, 1):
            if args.household and args.household != member:
                continue
            cases = exercise(args.runtime, member, alias, index, Path(root) / f"fixture-{index}.db", args.baseline)
            print(json.dumps({"household": member, "cases": cases}, ensure_ascii=False))
