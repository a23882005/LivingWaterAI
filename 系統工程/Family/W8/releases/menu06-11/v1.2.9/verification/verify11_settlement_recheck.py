"""Replay the original settlement against the effective sale withdrawal in an isolated ledger."""
import argparse
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify06_11 import MEMBERS, NOW, SCOPE, SETTLE, TRADE, TRANSFER, case_fixture, disposition, fill, load, settlement


def check_member(runtime, folder, member, alias, index, baseline, fixtures):
    flow = load(runtime, "menu06_11_flow")
    mutations = load(runtime, "official_mutations")
    client = f"fam_{index:032x}"
    sale = dict(event_kind="SALE_PROCEEDS", trade_event_id="sell-1", trade_source_reference="trade-1", **SCOPE)
    results = []
    for starting_cash in (1000, 5000):
        path = folder / f"{member}-{starting_cash}.db"
        case_fixture(path, client, alias)

        def run(record, clock):
            with sqlite3.connect(path) as db, patch.object(mutations, "now", return_value=clock):
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE")
                return flow.process(db, mutations, "record_event", client, record)

        slip = settlement(client, str(starting_cash + 9980))
        slip["amount"] = "9980"
        run(fill(price="100", position_after="300", position_as_of_utc=TRADE), TRADE)
        run(dict(sale, settlement=slip, disposition=disposition("0", "9980", None),
                 evaluation_at_utc=SETTLE), SETTLE)
        run(dict(sale, settlement=slip, disposition=disposition("3000", "6980", "BEFORE"),
                 evaluation_at_utc=TRANSFER), TRANSFER)
        before = path.read_bytes()
        wrong = dict(slip, trade_event_id="different-sale")
        for label, attachment, cutoff in [
                ("direct", None, NOW), ("attached", slip, NOW), ("direct_again", None, NOW),
                ("reattached", slip, NOW), ("before_withdrawal", slip, SETTLE),
                ("foreign_slip", wrong, NOW)]:
            record = dict(sale, evaluation_at_utc=cutoff)
            if attachment:
                record["settlement"] = attachment
            response = run(record, cutoff)
            decision = response["disposition"]
            assert not response["changed"] and before == path.read_bytes()
            if label == "foreign_slip":
                if not baseline:
                    assert decision["status"] != "READY_REINVEST"
                continue
            historical = cutoff == SETTLE
            retained = 9980 if historical or (baseline and attachment) else 6980
            available = starting_cash + (9980 if historical else 6980)
            assert decision["retained_minor"] == 100 * retained, (member, label, decision)
            assert decision["current_usable_minor"] == 100 * available
            with sqlite3.connect(path) as db:
                db.row_factory = sqlite3.Row
                shares = db.execute("SELECT quantity_decimal FROM portfolio_position ORDER BY as_of_utc DESC LIMIT 1").fetchone()[0]
                assert shares == "300"
                cash_rows = [dict(r) for r in db.execute("SELECT * FROM cash_balance_snapshot WHERE account_key='K' AND currency_code='TWD'")]
            results.append(dict(case=label, retained=retained, available=available, shares=shares,
                                cash_state=decision["current_cash_state"], unchanged=True))
            if fixtures and starting_cash == 1000 and label in ("direct", "attached", "direct_again"):
                fixture = dict(household=alias, evaluation_at=NOW, expected=str(available),
                               snapshot_id=decision["current_cash_snapshot_id"], cash_rows=cash_rows,
                               position_quantity=shares)
                (fixtures / f"{member}-{label}.json").write_text(json.dumps(fixture))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--member", choices=[m for m, _ in MEMBERS])
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--fixtures", type=Path)
    args = parser.parse_args()
    if args.fixtures:
        args.fixtures.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        result = {m: check_member(args.runtime.resolve(), Path(tmp), m, a, i, args.baseline, args.fixtures)
                  for i, (m, a) in enumerate(MEMBERS, 1) if not args.member or args.member == m}
    print(json.dumps(result, ensure_ascii=False, indent=2))
