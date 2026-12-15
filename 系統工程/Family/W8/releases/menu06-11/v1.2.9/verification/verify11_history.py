"""Verify original Menu 11 cutoff, original receipts and Menu 03 continuity."""
import argparse
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from verify06_11 import MEMBERS, SCOPE, TRADE, case_fixture, disposition, fill, load, settlement


EARLY = "2026-12-03T09:30:00Z"
OCCURRED = "2026-12-03T10:00:00Z"
RECORDED = "2026-12-03T10:10:00Z"
PENDING = "2026-12-03T10:20:00Z"
OBSERVED = "2026-12-03T11:00:00Z"
SEEN_NOT_CHECKED = "2026-12-03T11:30:00Z"
VERIFIED = "2026-12-03T12:00:00Z"
AFTER = "2026-12-03T12:01:00Z"
SALE = dict(event_kind="SALE_PROCEEDS", trade_event_id="sell-1", trade_source_reference="trade-1", **SCOPE)


def run_cases(folder, runtime, member, alias, index, baseline):
    client = "fam_" + f"{index:032x}"
    flow = load(runtime, "menu06_11_flow")
    mutation = load(runtime, "official_mutations")
    paths = iter([folder / f"ledger-{number}.db" for number in range(4)])
    outcomes = []

    def run(path, record, *, writing=False, operation="record_event"):
        before_bytes = path.read_bytes()
        with sqlite3.connect(path) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            before = db.total_changes
            result = flow.process(db, mutation, operation, client, record)
            if not writing:
                assert db.total_changes == before and not result["changed"]
            else:
                assert result["changed"]
        if not writing:
            assert path.read_bytes() == before_bytes
        return result

    def historical(path, cutoff):
        return run(path, {**SALE, "evaluation_at_utc": cutoff})

    def new_case(withdrawn, retained):
        path = next(paths)
        case_fixture(path, client, alias)
        with patch.object(mutation, "now", return_value=TRADE):
            run(path, fill(), writing=True)
        early = historical(path, EARLY)["disposition"]
        assert early["status"] == "WAIT_SETTLEMENT"
        if withdrawn == "0":
            run(path, {**SALE, "settlement": settlement(client),
                "disposition": disposition("0", retained, None), "evaluation_at_utc": EARLY}, writing=True)
            early = historical(path, EARLY)["disposition"]
            assert early["status"] == "READY_REINVEST"
        terms = disposition(withdrawn if withdrawn != "0" else "30000", "70000" if withdrawn == "0" else retained, None)
        terms["withdrawal"] = dict(source_reference="verified-transfer-1", as_of_utc=OCCURRED)
        registered = run(path, {**SALE, "settlement": settlement(client), "disposition": terms,
                                "evaluation_at_utc": RECORDED}, writing=True)["disposition"]
        direct = registered["withdrawal_result"]
        assert direct["balance_state"] == "NEEDS_REVIEW"
        pending_before = historical(path, PENDING)["disposition"]
        proof = dict(**SCOPE, as_of_utc=OBSERVED, source_reference="verified-broker-balance",
                     includes_movement_reference="verified-transfer-1", settled_cash_before_payable=terms["retained"],
                     pending_receivable="0", pending_payable="0", reserved="0", nonoverlap_evidence="synthetic statement")
        movement = dict(direction="WITHDRAWAL", **SCOPE, amount=terms["withdrawn"], source_reference="verified-transfer-1",
                        as_of_utc=OCCURRED, evaluation_at_utc=VERIFIED, verified_post_balance=proof)
        direct_after = run(path, movement, writing=True, operation="cash_movement")["business_result"]
        assert direct_after["movement_id"] == direct["movement_id"]
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT occurred_at_utc, recorded_at_utc FROM family_cash_movement").fetchall() == [(OCCURRED, RECORDED)]
        return path, early, pending_before, direct_after

    def check(label, actual, expected, *, reproducer=False):
        passed = actual == expected
        if not baseline or not reproducer:
            assert passed, (member, label, actual, expected)
        if baseline and reproducer:
            assert not passed, (member, "expected baseline failure", label)
        outcomes.append({"case":label, "actual":actual, "expected":expected, "passed":passed})

    def summary(decision):
        return [decision["status"], decision.get("withdrawal_cash_verified", False),
                decision.get("cash_snapshot_id"), decision.get("current_usable_minor")]

    full, _, _, full_after = new_case("100000", "0")
    check("before_withdrawal_full", summary(historical(full, EARLY)["disposition"]),
          ["WAIT_SETTLEMENT", False, None, None], reproducer=True)
    part, _, pending_before, part_after = new_case("30000", "70000")
    check("before_withdrawal_partial", summary(historical(part, EARLY)["disposition"]),
          ["WAIT_SETTLEMENT", False, None, None], reproducer=True)
    replay_pending = historical(part, PENDING)["disposition"]
    if baseline:
        check("recorded_pending_proof", replay_pending.get("withdrawal_cash_verified"), False, reproducer=True)
        return outcomes
    assert pending_before["withdrawal_result"]["movement_id"] == part_after["movement_id"]
    check("recorded_pending_proof", [*summary(replay_pending), replay_pending["withdrawal_result"]["movement_id"]],
          ["WAIT_CASH_VERIFICATION", False, None, None, part_after["movement_id"]])
    check("occurred_not_yet_recorded", summary(historical(part, "2026-12-03T10:05:00Z")["disposition"]),
          ["WAIT_SETTLEMENT", False, None, None])
    check("seen_not_checked", summary(historical(part, SEEN_NOT_CHECKED)["disposition"]),
          ["WAIT_CASH_VERIFICATION", False, None, None])
    check("verified_full", summary(historical(full, AFTER)["disposition"]),
          ["WITHDRAWAL_RECORDED", True, full_after["cash_snapshot_id"], None])
    checked = historical(part, VERIFIED)
    check("verified_partial", summary(checked["disposition"]),
          ["READY_REINVEST", True, part_after["cash_snapshot_id"], 7_000_000])
    latest = run(part, SALE)
    check("latest_partial", summary(latest["disposition"]), summary(checked["disposition"]))
    seen = []
    writer = SimpleNamespace(binding=SimpleNamespace(client_id=client, file_id="synthetic"),
                             verify_existing_readback=lambda *_: None)
    def handoff(record, progress):
        stage = {**record, "client_id":client, "source_sha256":"synthetic", "readback_checks":record["checks"]}
        return flow.continue_target(writer, stage, part, "synthetic",
            build_target_menu=lambda p: SimpleNamespace(select=lambda menu: seen.append(menu)),
            find_target_progress=lambda context: dict(handoff_key=context["handoff_key"], target_menu="原03步數") if progress else None)
    check("historical_no_new_03", [handoff(checked, False)["status"], seen], ["NO_TARGET_HANDOFF", []])
    check("current_resumes_original_03", [handoff(latest, True)["status"], seen], ["TARGET_RESUMED", []])
    legacy, legacy_early, _, _ = new_case("0", "100000")
    check("all_retained_before_withdrawal", summary(historical(legacy, EARLY)["disposition"]),
          summary(legacy_early))
    for path, receipt in ((full,full_after),(part,part_after)):
        result = run(path, dict(direction="WITHDRAWAL", **SCOPE, amount=str(receipt["amount_minor"] // 100),
                     source_reference=receipt["source_reference"], as_of_utc=OCCURRED, evaluation_at_utc=AFTER),
                     operation="cash_movement")
        check("menu06_reuse_single_receipt", result["business_result"]["movement_id"], receipt["movement_id"])
    return outcomes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path, help="Family directory in the assembled 06 core")
    parser.add_argument("--household", choices=[name for name, _ in MEMBERS])
    parser.add_argument("--baseline", action="store_true", help="Reproduce the three defects on the old runtime")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="menu11-history-") as work:
        for index, (member, alias) in enumerate(MEMBERS, 1):
            if args.household and member != args.household:
                continue
            path = Path(work) / member
            path.mkdir()
            print(json.dumps({"household":member, "cases":run_cases(path, args.runtime, member, alias, index, args.baseline)}, ensure_ascii=False))
