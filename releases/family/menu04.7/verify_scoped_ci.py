"""Synthetic verification of the two order-receipt modules committed for .7."""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


RELEASE = Path(__file__).resolve().parent
REPOSITORY = RELEASE.parents[2]
FAMILY = Path("系統工程/Family")


def main():
    verified = json.loads((RELEASE / "RELEASE.json").read_text())["files"]
    for folder in ("W5", "W8"):
        sys.path.insert(0, str(REPOSITORY / FAMILY / folder))
        sys.path.insert(0, str(RELEASE / FAMILY / folder))
    sys.path.insert(0, str(RELEASE / "tests"))
    for path in RELEASE.rglob("*"):
        if not path.is_file() or path.suffix == ".pyc":
            continue
        name = path.relative_to(RELEASE).as_posix()
        if name in verified:
            assert hashlib.sha256(path.read_bytes()).hexdigest() == verified[name], name

    from broker_snapshot_source import read
    from owner_financial_confirmation import bind_buy_orders
    from verify_menu04_order_receipt_entry import (
        APPROVED, EVALUATED, FUTURE, TODAY, YESTERDAY, broker_receipt,
    )

    client = "CI-SYNTHETIC"
    owner = {"client_id": client, "account": "CI-USD", "currency": "USD"}
    snapshot = {"source_sha256": "a" * 64}
    request = {
        "client_id": client,
        "run_id": "CI-SYNTHETIC-01",
        "owner": owner,
        "client_snapshot": {"payload": snapshot},
        "evaluation_at": EVALUATED.isoformat(),
    }
    sale = {
        "order_id": 1, "symbol": "VT", "contract_id": 1002,
        "account": owner["account"], "side": "SELL", "total_shares_qty": 5,
        "cum_shares_qty": 0, "remaining_shares_qty": 5,
        "order_status": "SUBMITTED", "order_time": YESTERDAY,
    }
    cases = [
        ("today_empty", TODAY, [], {}, 0, None),
        ("today_open_yesterday_placed", TODAY, [sale], {}, 5, None),
        ("yesterday_retrieved", YESTERDAY, [sale], {}, None, "BROKER_ORDER_RECEIPT_STALE"),
        ("missing_retrieval", None, [sale], {}, None, "BROKER_ORDER_RECEIPT_TIME_MISSING"),
        ("future_retrieval", FUTURE, [sale], {}, None, "BROKER_ORDER_RECEIPT_AFTER_CUTOFF"),
        ("wrong_account", TODAY, [sale], {"account": "OTHER"}, None, "BROKER_ORDER_RECEIPT_SCOPE_MISMATCH"),
        ("wrong_currency", TODAY, [sale], {"currency": "TWD"}, None, "BROKER_ORDER_RECEIPT_SCOPE_MISMATCH"),
    ]
    with TemporaryDirectory() as base:
        for label, retrieval, orders, tags, remaining, issue in cases:
            path = Path(base) / label
            path.mkdir()
            source = broker_receipt(path, owner, snapshot, retrieval, orders, **tags)
            view = read(request, source)
            exposure = view["order_source"]
            assert view["cash"]["total"] == "800"
            assert view["positions"][0]["quantity"] == "5"
            assert view["database_written"] is False and view["trade_action"] == "NO_TRADE"
            if issue:
                assert not exposure["complete_for_open_order_exposure"]
                assert exposure["active_orders"] is None and issue in exposure["issues"]
            else:
                assert exposure["complete_for_open_order_exposure"]
                assert sum(int(order["remaining_qty"]) for order in exposure["active_orders"]) == remaining
                assert exposure["as_of"] == TODAY
                confirmation = {
                    "schema_version": "Family.W8.OwnerNoUnfilledBuys.v1",
                    "client_id": client,
                    "run_id": request["run_id"],
                    "evaluation_at": request["evaluation_at"],
                    "source_db_sha256": snapshot["source_sha256"],
                    "no_unfilled_buy_orders": True,
                    "available_at": APPROVED,
                }
                result = bind_buy_orders(exposure, confirmation, request)
                assert result["owner_buy_confirmation_resolution"] == "BROKER_OBSERVATION_NEWER"
                assert result["active_orders"] == exposure["active_orders"]
            print(f"{label} PASS")


if __name__ == "__main__":
    main()
