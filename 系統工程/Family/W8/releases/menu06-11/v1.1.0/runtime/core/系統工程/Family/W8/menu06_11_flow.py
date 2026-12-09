"""Run 06/11 inside the existing authenticated candidate and Drive writer."""
from decimal import Decimal
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sqlite3


def _load(name):
    spec = spec_from_file_location("family_06_11_" + name, Path(__file__).with_name(name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _result(status, result, checks=(), *, changed=False, disposition=None):
    return dict(status=status, business_result=result, changed=changed,
                checks=list(checks), disposition=disposition)


def _readback(db, sql, params):
    rows = db.execute(sql, params).fetchall()
    if not rows:
        raise RuntimeError("MENU06_11_READBACK_ROW_REQUIRED")
    return sql, params, [tuple(row) for row in rows]


def _event_checks(db, client, event_id):
    return [_readback(db, """SELECT event_kind, event_state, source_reference, payload_hash
                        FROM portfolio_event WHERE client_id=? AND event_id=?""", (client, event_id))]


def _cash(db, client, record):
    if record.get("transfer_status", "CONFIRMED") != "CONFIRMED" or record.get("deposit_type") == "PLANNED":
        return _result("CASH_MOVEMENT_PENDING", {"status": "CASH_MOVEMENT_PENDING"})
    record = {key: value for key, value in record.items() if key not in ("transfer_status", "deposit_type")}
    result = _load("cash_movements").store_cash_movement(db, client, record)
    checks = result.pop("readback_checks", [])
    changed = result["status"] == "STORED"
    if changed and not checks:
        raise RuntimeError("MENU06_11_CASH_READBACK_REQUIRED")
    return _result(result["status"], result, checks, changed=changed)


def read_converted_deposit(db, client, row):
    reference, occurred, recorded, minor, account, currency, digits = row
    record = dict(direction="DEPOSIT", account_key=account, currency=currency,
                  amount=format(Decimal(minor).scaleb(-digits), "f"), source_reference=reference,
                  as_of_utc=occurred, evaluation_at_utc=recorded)
    result = _load("cash_movements").store_cash_movement(db, client, record, require_existing=True)
    checks = result.pop("readback_checks", [])
    if not result.get("movement_recorded") or not checks:
        raise RuntimeError("MENU06_ORIGINAL_CONVERTED_RECEIPT_REQUIRED")
    return _result(result["status"], result, checks)


_SALE_LINK_SQL = """SELECT source_reference, amount, retained_minor FROM _family_menu11_sale_withdrawal
                     WHERE client_id=? AND event_id=?"""


def _withdrawal_identity(disposition):
    movement = disposition["withdrawal"]
    return movement["source_reference"], movement["amount"], disposition["retained_minor"]


def _sale_withdrawal(db, client, event):
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='_family_menu11_sale_withdrawal'").fetchone():
        return None
    return db.execute(_SALE_LINK_SQL, (client, event)).fetchone()


def _save_sale_withdrawal(db, client, event, disposition):
    db.execute("""CREATE TABLE IF NOT EXISTS _family_menu11_sale_withdrawal (
        client_id TEXT NOT NULL, event_id TEXT NOT NULL, source_reference TEXT NOT NULL,
        amount TEXT NOT NULL, retained_minor INTEGER NOT NULL, PRIMARY KEY (client_id, event_id),
        FOREIGN KEY (client_id, event_id) REFERENCES portfolio_event(client_id, event_id))""")
    db.execute("INSERT INTO _family_menu11_sale_withdrawal VALUES (?,?,?,?,?)",
               (client, event, *_withdrawal_identity(disposition)))


def _cash_snapshot_check(db, snapshot_id):
    return _readback(db, """SELECT available_state,available_minor FROM cash_available_view
                            WHERE cash_snapshot_id=?""", (snapshot_id,))


def _check_latest_cash(db, client, sale, disposition, checks):
    query = """SELECT s.cash_snapshot_id, v.available_state, v.available_minor
        FROM cash_balance_snapshot s JOIN cash_available_view v USING (cash_snapshot_id)
        WHERE s.client_id=? AND s.account_key=? AND s.currency_code=? AND s.as_of_utc<=?
          AND (s.reconciled_at_utc IS NULL OR s.reconciled_at_utc<=?)
        ORDER BY s.as_of_utc DESC, s.version DESC, s.cash_snapshot_id DESC LIMIT 1"""
    cutoff = sale["evaluation_at_utc"]
    readback = _readback(db, query, (client, sale["account_key"], sale["currency"], cutoff, cutoff))
    checks.append(readback)
    _, state, amount = readback[2][0]
    return state == "VERIFIED" and amount is not None and amount >= disposition["retained_minor"]


def process(db, mutations, operation, client, record):
    """Trusted stager owns the transaction and decides if anything needs saving."""
    if operation == "cash_movement":
        return _cash(db, client, record)
    trade = _load("trade_flow")
    item = trade.classify(record, db=db, client=client)
    action = item["action"]
    if action == "IGNORE_ORDER":
        return _result("ORDER_NOT_FILLED", {"status": "ORDER_NOT_FILLED"})
    if action == "STAGE_CASH":
        return _cash(db, client, item["record"])
    sale = item.get("sale")
    changed = False
    checks = []
    if action == "STAGE_EVENT":
        before = db.total_changes
        event_record = item["record"]
        result = mutations.record_event(db, client, event_record)
        checks = _event_checks(db, client, result["event_id"])
        changed = db.total_changes > before
        if event_record.get("event_kind") == "FILLED_TRADE":
            result["holdings_state"] = "VERIFIED" if result["position_updated"] else "NEEDS_REVIEW"
    elif action == "SALE_PROCEEDS":
        result = {"status": "TRADE_ALREADY_RECORDED", "event_id": sale["trade_event_id"]}
    else:
        raise ValueError("MENU11_UNRECOGNIZED_ACTION")
    if sale is None:
        return _result(result["status"], result, checks, changed=changed)
    if not checks:
        checks = _event_checks(db, client, sale["trade_event_id"])
    # A cleared receipt determines net proceeds. Publish its cash observation only
    # after the owner confirms the proceeds are retained or actually withdrawn.
    db.execute("SAVEPOINT menu11_proceeds_cash")
    observation = trade.store_settlement_observation(
        db, client, sale, append_post_trade=mutations.append_post_trade)
    disposition = trade.sale_disposition(db, client, sale)
    stored = bool(observation and observation.get("status") == "CASH_OBSERVATION_STORED")
    accepted = disposition["status"] in ("READY_REINVEST", "NEED_WITHDRAWAL")
    if stored and not accepted:
        db.execute("ROLLBACK TO menu11_proceeds_cash")
    db.execute("RELEASE menu11_proceeds_cash")
    if accepted:
        checks.append(_cash_snapshot_check(db, disposition["cash_snapshot_id"]))
        changed = changed or stored
    linked = _sale_withdrawal(db, client, sale["trade_event_id"])
    if linked and (disposition["status"] != "NEED_WITHDRAWAL"
                   or _withdrawal_identity(disposition) != tuple(linked)):
        return _result(result["status"], result, checks, changed=changed,
                       disposition={"status": "WAIT_ORIGINAL_WITHDRAWAL", "trade_event_id": sale["trade_event_id"]})
    if disposition["status"] == "NEED_WITHDRAWAL":
        cash = _cash(db, client, disposition["withdrawal"])
        checks.extend(cash["checks"])
        changed = changed or cash["changed"]
        movement = cash["business_result"]
        # Keep the original verified withdrawal and reuse its receipt.
        disposition = {**disposition, "withdrawal_result": movement}
        if movement.get("movement_recorded"):
            if not linked:
                _save_sale_withdrawal(db, client, sale["trade_event_id"], disposition)
                changed = True
            checks.append(_readback(db, _SALE_LINK_SQL, (client, sale["trade_event_id"])))
        ready = movement.get("balance_state") in ("APPLIED", "ALREADY_REFLECTED")
        if ready and disposition.get("retained_minor"):
            ready = _check_latest_cash(db, client, sale, disposition, checks)
        if ready:
            disposition["status"] = ("READY_REINVEST" if disposition.get("retained_minor", 0)
                                     else "WITHDRAWAL_RECORDED")
        else:
            disposition["status"] = "WAIT_CASH_VERIFICATION"
    if disposition["status"] == "READY_REINVEST":
        # The authenticated writer must verify the exact persisted trade/cash values
        # before handing its already-approved plan to the existing 03 menu.
        disposition = {**disposition, "handoff_type": "RETAINED_PROCEEDS"}
    return _result(result["status"], result, checks, changed=changed, disposition=disposition)


def continue_target(writer, response, remote_db, file_id, *,
                    build_target_menu, find_target_progress):
    """Run existing 03 only after a fresh, matching analysis-ledger readback."""
    staged = response.get("result", response)
    result = staged["business_result"]
    disposition = staged.get("disposition")
    if disposition is not None:
        if disposition["status"] != "READY_REINVEST":
            return {"status": disposition["status"], "disposition": disposition}
        context = {key: value for key, value in disposition.items() if key != "withdrawal"}
    elif result.get("direction") == "DEPOSIT" and result.get("movement_recorded"):
        context = {key: result.get(key) for key in ("account_key", "currency", "amount_minor",
                                                     "source_reference", "movement_id")}
        context["handoff_type"] = "ACTUAL_DEPOSIT"
    else:
        return {"status": "NO_TARGET_HANDOFF", "business_result": result}
    if file_id != writer.binding.file_id or staged["client_id"] != writer.binding.client_id:
        raise PermissionError("MENU06_11_HANDOFF_SCOPE_MISMATCH")
    checks = staged["readback_checks"]
    if "writeback_plan" in staged:
        writer.verify_readback(staged["writeback_plan"], remote_db, file_id, checks)
    else:
        writer.verify_existing_readback(remote_db, file_id, staged["source_sha256"], checks)
    if not callable(find_target_progress):
        raise ValueError("MENU06_11_ORIGINAL_PROGRESS_LOOKUP_REQUIRED")
    base_key = (context.get("handoff_key") or context.get("movement_id"))
    identity = {"file_id": file_id, "client_id": writer.binding.client_id,
                "handoff_type": context["handoff_type"], "reference": base_key}
    key = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    context.update(identity, handoff_key=key)
    if context["handoff_type"] == "ACTUAL_DEPOSIT":
        planned = result.get("source_id") if result.get("planned_source_reference") else None
        if planned:
            with sqlite3.connect(Path(remote_db).resolve().as_uri() + "?mode=ro", uri=True) as db:
                rows = []
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name='_family_io_receipts'").fetchone():
                    rows = db.execute("""SELECT request_id, fingerprint, result
                        FROM _family_io_receipts WHERE subject=?""",
                        ("account:" + writer.binding.account,)).fetchall()
            for request_id, fingerprint, raw in rows:
                prior = json.loads(raw)
                if prior.get("source_id") != planned or prior.get("operation") != "new_funding":
                    continue
                legacy = {"file_id": file_id, "client_id": writer.binding.client_id,
                          "request_id": request_id, "fingerprint": fingerprint}
                key = sha256(json.dumps(legacy, sort_keys=True).encode()).hexdigest()
                context.update(legacy, handoff_key=key, source_reference=prior["source_reference"])
                break
    progress = find_target_progress(context)
    if progress is not None:
        if progress.get("handoff_key") != key or not progress.get("target_menu"):
            raise ValueError("MENU06_11_PROGRESS_SCOPE_MISMATCH")
        return {"status": "TARGET_RESUMED", "handoff_key": key,
                "target_menu": progress["target_menu"]}
    return {"status": "TARGET_OPENED", "handoff_key": key,
            "target_menu": build_target_menu(Path(remote_db)).select(3)}
