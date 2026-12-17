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
    return (movement["source_reference"], movement["amount"], disposition["retained_minor"])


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


_WITHDRAWAL_RECEIPT_SQL = """SELECT amount_minor,occurred_at_utc FROM family_cash_movement
    WHERE client_id=? AND account_key=? AND currency_code=? AND source_reference=?
      AND direction='WITHDRAWAL'"""
_WITHDRAWAL_AT_SQL = """SELECT amount_minor,occurred_at_utc,recorded_at_utc FROM family_cash_movement
    WHERE movement_id=? AND client_id=? AND account_key=? AND currency_code=?
      AND direction='WITHDRAWAL' AND occurred_at_utc<=? AND recorded_at_utc<=?"""
_WITHDRAWAL_CLAIMS_SQL = """SELECT w.event_id,w.amount FROM _family_menu11_sale_withdrawal w
    JOIN portfolio_event e ON e.client_id=w.client_id AND e.event_id=w.event_id
    WHERE w.client_id=? AND e.account_key=? AND w.source_reference=? AND e.event_kind='SELL'
      AND EXISTS (SELECT 1 FROM portfolio_event_change c WHERE c.client_id=e.client_id
                  AND c.event_id=e.event_id AND c.field_name='filled_price' AND c.currency_code=?)
    ORDER BY w.rowid"""


def _has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _withdrawal_at(db, client, sale, reference, cutoff):
    """Project the movement and its separate balance proof at the round cutoff."""
    if not _has_table(db, "family_cash_movement"):
        return None, []
    scope = (client, sale["account_key"], sale["currency"])
    cash = _load("cash_movements")
    movement_id = cash._id("MENU06-MOVEMENT", *scope, reference)
    params = (movement_id, *scope, cutoff, cutoff)
    visible = db.execute(_WITHDRAWAL_AT_SQL, params).fetchone()
    if visible is None:
        return None, []
    amount, occurred, recorded = visible
    key = (movement_id, client)
    receipt = db.execute(cash._RECEIPT_SELECT, key).fetchone()
    rows, balance_check = cash._cash_rows(db, scope, cutoff)
    proof = next((row for observed, row in cash.dated_cash_rows(
        rows, cash.clock(cutoff), include_blocked=True)
        if row["cash_snapshot_id"] == receipt[6] and row["reconciled_at_utc"]
        and cash.clock(occurred) <= observed <= cash.clock(row["reconciled_at_utc"])
        and row["available_state"] == "VERIFIED" and row["available_minor"] == receipt[7]), None)
    checks = [(_WITHDRAWAL_AT_SQL, params, [tuple(visible)])]
    verified = proof is not None and receipt[5] in ("APPLIED", "ALREADY_REFLECTED")
    if verified:
        checks.extend(((cash._RECEIPT_SELECT, key, [tuple(receipt)]), balance_check))
    return dict(status="CASH_MOVEMENT_ALREADY_RECORDED", operation="cash_movement",
                direction="WITHDRAWAL", movement_recorded=True, movement_id=movement_id,
                source_reference=reference, account_key=scope[1], currency=scope[2],
                amount_minor=amount, occurred_at_utc=occurred, recorded_at_utc=recorded,
                balance_state=receipt[5] if verified else "NEEDS_REVIEW",
                cash_snapshot_id=receipt[6] if verified else None,
                available_minor=receipt[7] if verified else None, trade_authorization="NONE"), checks


def _withdrawal_claim(db, client, disposition, linked, trade):
    """Validate a sale's share against the single receipt owned by 06."""
    movement = disposition["withdrawal"]
    reference, account, currency = (movement[key] for key in ("source_reference", "account_key", "currency"))
    receipt_scope = (client, account, currency, reference)
    existing = (db.execute(_WITHDRAWAL_RECEIPT_SQL, receipt_scope).fetchone()
                if _has_table(db, "family_cash_movement") else None)
    provided = disposition["receipt_total_minor"]
    requested = disposition["withdrawn_minor"]
    if existing is not None and (existing[1] != movement["as_of_utc"]
                                  or provided is not None and provided != existing[0]):
        return None, {"status": "WAIT_WITHDRAWAL_ALLOCATION", "reason": "MENU11_WITHDRAWAL_RECEIPT_MISMATCH"}
    if linked and existing is None:
        return None, {"status": "WAIT_WITHDRAWAL_ALLOCATION", "reason": "MENU11_WITHDRAWAL_RECEIPT_MISSING"}
    total = existing[0] if existing is not None else provided if provided is not None else requested
    used = 0
    if _has_table(db, "_family_menu11_sale_withdrawal"):
        params = (client, account, reference, currency)
        for event_id, amount in db.execute(_WITHDRAWAL_CLAIMS_SQL, params):
            # A legacy over-claim must not invalidate an earlier valid claim's replay.
            if event_id == disposition["trade_event_id"]:
                break
            used += trade._minor(amount, disposition["currency_minor_digits"])
    if used + requested > total:
        return None, {"status": "WAIT_WITHDRAWAL_ALLOCATION", "reason": "MENU11_WITHDRAWAL_RECEIPT_OVERALLOCATED",
                      "receipt_total_minor": total, "already_allocated_minor": used,
                      "requested_withdrawal_minor": requested}
    return {**movement, "amount": trade._major(total, disposition["currency_minor_digits"])}, None


def _apply_position_after_fill(db, mutations, trade, client, fill, evidence, *, inline=False):
    db.execute("SAVEPOINT menu11_independent_position")
    before = db.total_changes
    try:
        position = trade.position_after_fill(db, client, fill, evidence, inline=inline)
        receipt = mutations.record_event(db, client, position)
        checks = _event_checks(db, client, receipt["event_id"])
        return receipt, checks, db.total_changes > before, None
    except (ValueError, PermissionError, sqlite3.IntegrityError) as exc:
        db.execute("ROLLBACK TO menu11_independent_position")
        return None, [], False, str(exc)
    finally:
        db.execute("RELEASE menu11_independent_position")


def _cash_snapshot_check(db, snapshot_id):
    return _readback(db, """SELECT available_state,available_minor FROM cash_available_view
                            WHERE cash_snapshot_id=?""", (snapshot_id,))


def process(db, mutations, operation, client, record):
    """Trusted stager owns the transaction and decides if anything needs saving."""
    if operation == "cash_movement":
        return _cash(db, client, record)
    if operation == "domestic_investment_total":
        result = _load("cash_movements").store_domestic_investment_total(db, client, record)
        checks = result.pop("readback_checks", [])
        confirmed_now = result.pop("confirmation_written", False)
        return _result(result["status"], result, checks, changed=result["status"] == "STORED" or confirmed_now)
    trade = _load("trade_flow")
    item = trade.classify(record, db=db, client=client)
    action = item["action"]
    if action == "IGNORE_ORDER":
        return _result("ORDER_NOT_FILLED", {"status": "ORDER_NOT_FILLED"})
    if action == "STAGE_CASH":
        if item["record"]["direction"] == "DEPOSIT":
            retired = _load("menu06_11_entry").RETIRED_REPLY
            return _result(retired["status"], dict(retired))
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
            inline_position = (mutations.replayed_position_evidence(db, client, event_record, result["event_id"])
                               if result.get("already_recorded") else None)
            trade.rebind_fill_evidence(item, result["event_id"], checks[0][2][0][2])
            sale = item.get("sale")
            event_record = item["record"]
            if _has_table(db, "_family_menu11_execution"):
                checks.append(_readback(db, """SELECT x.account_key,x.broker_execution_id
                    FROM portfolio_event e LEFT JOIN _family_menu11_execution x USING (client_id,event_id)
                    WHERE e.client_id=? AND e.event_id=?""",
                    (client, result["event_id"])))
            result["holdings_state"] = "VERIFIED" if result["position_updated"] else "NEEDS_REVIEW"
            if "position_evidence" in item or inline_position is not None:
                receipt, position_checks, position_changed, reason = _apply_position_after_fill(
                    db, mutations, trade, client, event_record, item.get("position_evidence", inline_position),
                    inline="position_evidence" not in item)
                changed = changed or position_changed
                checks.extend(position_checks)
                if receipt is not None:
                    result.update(position_updated=True, holdings_state="VERIFIED",
                                  position_receipt=receipt)
                else:
                    result.update(holdings_state="NEEDS_REVIEW", holdings_reason=reason)
    elif action == "BUY_CASH":
        event_id = item["purchase"].get("trade_event_id")
        checks = _event_checks(db, client, event_id)
        result = {"status": "TRADE_ALREADY_RECORDED", "event_id": event_id}
    elif action == "SALE_PROCEEDS":
        result = {"status": "TRADE_ALREADY_RECORDED", "event_id": sale["trade_event_id"]}
    else:
        raise ValueError("MENU11_UNRECOGNIZED_ACTION")
    if item.get("purchase") is not None:
        buy = _load("buy_cash")
        cash_result, cash_checks, cash_changed = buy.reconcile(
            db, client, item["purchase"], trade=trade, cash=_load("cash_movements"),
            checked_at=mutations.now())
        result["cash_after_buy"] = cash_result
        checks.extend(cash_checks)
        changed = changed or cash_changed
    if sale is None:
        return _result(result["status"], result, checks, changed=changed)
    retained_receipt = trade.saved_retained(db, client, sale["trade_event_id"])
    attached_replay = (retained_receipt is not None and sale.get("settlement") is not None
                       and sale.get("disposition") is None)
    lookup_only = (action == "SALE_PROCEEDS" and sale.get("disposition") is None
                   and (sale.get("settlement") is None or attached_replay))
    requested_cutoff = sale.get("evaluation_at_utc")
    trade_record = None
    if lookup_only:
        lookup_cutoff = trade._utc(requested_cutoff if requested_cutoff is not None else mutations.now())
        trade_record = trade._trade(db, client, sale, visible_at=lookup_cutoff)
        if trade_record is None:
            status = "TRADE_NOT_RECORDED_AS_OF"
            return _result(status, {"status": status, "text": "截至這一輪，尚無這筆成交紀錄。"})
    if not checks:
        checks = _event_checks(db, client, sale["trade_event_id"])
    # A cleared receipt determines net proceeds. Publish its cash observation only
    # after the owner confirms the proceeds are retained or actually withdrawn.
    db.execute("SAVEPOINT menu11_proceeds_cash")
    if lookup_only and requested_cutoff is not None and retained_receipt and trade._snapshot(
            db, client, sale["account_key"], sale["currency"], retained_receipt[0],
            lookup_cutoff) is None:
        if attached_replay:
            db.execute("RELEASE menu11_proceeds_cash")
            return _result(result["status"], result, checks, changed=changed,
                           disposition={"status": "WAIT_SETTLEMENT"})
        retained_receipt = None
    observation = None if retained_receipt else trade.store_settlement_observation(
        db, client, sale, append_post_trade=mutations.append_post_trade)
    disposition = trade.sale_disposition(db, client, sale, retained_receipt=retained_receipt,
                                         observation=observation, trade_record=trade_record)
    stored = bool(observation and observation.get("status") == "CASH_OBSERVATION_STORED")
    linked = _sale_withdrawal(db, client, sale["trade_event_id"])
    movement_record = None
    confirmed_replay = attached_replay and disposition.get("all_retained")
    resume_linked = linked and (sale.get("settlement") is None or confirmed_replay) and (
        disposition["status"] == "WAIT_SETTLEMENT" or retained_receipt and sale.get("disposition") is None)
    if resume_linked:
        reference, _, retained = linked
        cutoff = trade._utc(requested_cutoff) if requested_cutoff is not None else mutations.now()
        movement, receipt_checks = _withdrawal_at(db, client, sale, reference, cutoff)
        if movement is not None:
            checks.append(_readback(db, _SALE_LINK_SQL, (client, sale["trade_event_id"])))
            checks.extend(receipt_checks)
            verified = movement["balance_state"] in ("APPLIED", "ALREADY_REFLECTED")
            status = "READY_REINVEST" if retained else "WITHDRAWAL_RECORDED"
            if not verified:
                status = "WAIT_CASH_VERIFICATION"
            disposition.update(status=status, all_retained=False, retained_minor=retained,
                               cash_snapshot_id=movement["cash_snapshot_id"],
                               currency_minor_digits=trade._digits(db, sale["currency"]),
                               withdrawal_cash_verified=verified, withdrawal_result=movement)
            disposition.pop("next_menu", None)
    elif linked and not disposition.get("all_retained") and (disposition["status"] != "NEED_WITHDRAWAL"
                                or _withdrawal_identity(disposition) != tuple(linked)):
        disposition = {"status": "WAIT_ORIGINAL_WITHDRAWAL", "trade_event_id": sale["trade_event_id"]}
    elif disposition["status"] == "NEED_WITHDRAWAL":
        movement_record, wait = _withdrawal_claim(db, client, disposition, linked, trade)
        if wait is not None:
            disposition = {**wait, "trade_event_id": sale["trade_event_id"]}
    accepted = disposition["status"] in ("READY_REINVEST", "NEED_WITHDRAWAL")
    if stored and not accepted:
        db.execute("ROLLBACK TO menu11_proceeds_cash")
    db.execute("RELEASE menu11_proceeds_cash")
    proceeds_changed = False
    if accepted and disposition.get("cash_snapshot_id"):
        checks.append(_cash_snapshot_check(db, disposition["cash_snapshot_id"]))
        proceeds_changed = stored
    if movement_record is not None:
        cash = _cash(db, client, movement_record)
        checks.extend(cash["checks"])
        proceeds_changed = proceeds_changed or cash["changed"]
        movement = cash["business_result"]
        # Keep the original verified withdrawal and reuse its receipt.
        disposition = {**disposition, "withdrawal_result": movement}
        if movement.get("movement_recorded"):
            if not linked:
                _save_sale_withdrawal(db, client, sale["trade_event_id"], disposition)
                proceeds_changed = True
            checks.append(_readback(db, _SALE_LINK_SQL, (client, sale["trade_event_id"])))
        verified = movement.get("balance_state") in ("APPLIED", "ALREADY_REFLECTED")
        if retained_receipt and movement.get("movement_recorded"):
            disposition["cash_snapshot_id"] = movement["cash_snapshot_id"]
        if (movement.get("movement_recorded") and disposition.get("retained_minor")
                and (verified or not retained_receipt)):
            disposition.update(status="READY_REINVEST", withdrawal_cash_verified=verified)
        else:
            disposition["status"] = "WITHDRAWAL_RECORDED" if verified else "WAIT_CASH_VERIFICATION"
    if disposition["status"] == "READY_REINVEST":
        # The authenticated writer must verify the exact persisted trade/cash values
        # before handing its already-approved plan to the existing 03 menu.
        disposition = {**disposition, "handoff_type": "RETAINED_PROCEEDS"}
        if disposition.get("all_retained"):
            if not retained_receipt:
                trade.save_retained(db, client, disposition)
                proceeds_changed = True
            checks.append(_readback(db, trade._RETAINED_SQL, (client, sale["trade_event_id"])))
        cutoff = (requested_cutoff if lookup_only or resume_linked or retained_receipt and linked
                  or not (disposition.get("all_retained") or linked) else None)
        checks.append(trade.retained_cash_checks(db, client, disposition, cash=_load("cash_movements"),
                                                cutoff=cutoff))
        if lookup_only and requested_cutoff is not None:
            disposition["historical_read"] = True
            disposition.pop("next_menu", None)
        if result.get("source_row_replay") and not proceeds_changed:
            disposition["resume_only"] = True
            disposition.pop("next_menu", None)
    return _result(result["status"], result, checks, changed=changed or proceeds_changed, disposition=disposition)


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
    elif result.get("operation") == "domestic_investment_total" and result.get("increase_confirmed"):
        context = {name: result[name] for name in
                   ("account_key", "currency", "source_reference", "usable_investment_minor")}
        context.update(handoff_type="DOMESTIC_INVESTMENT_INCREASE", movement_id=result["total_id"])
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
    if progress is not None and (progress.get("handoff_key") != key or not progress.get("target_menu")):
        raise ValueError("MENU06_11_PROGRESS_SCOPE_MISMATCH")

    cash_result = {}
    if context["handoff_type"] == "RETAINED_PROCEEDS":
        status = context["current_cash_state"]
        usable = context["current_usable_minor"]
        shortfall = context["cash_shortfall_minor"]
        all_retained = context.get("all_retained")
        withdrawal_verified = context.get("withdrawal_cash_verified", True)
        # A partially withdrawn sale may start the original allocation review
        # with a verified positive remainder even when it is below the plan.
        verified_remainder = (status == "INSUFFICIENT" and not all_retained
                              and context.get("withdrawal_cash_verified") is True and (usable or 0) > 0)
        if progress is None and (not withdrawal_verified or (status != "SUFFICIENT" and not verified_remainder)):
            wait = "WAIT_CASH_INSUFFICIENT" if status == "INSUFFICIENT" and not all_retained else "WAIT_CASH_VERIFICATION"
            return {"status": wait, "handoff_key": key, "cash_state": status,
                    "current_usable_minor": usable, "cash_shortfall_minor": shortfall}
        if progress is not None or verified_remainder:
            cash_result = {"cash_state": status, "current_usable_minor": usable}
        if shortfall:
            currency = context["currency"]
            digits = context["currency_minor_digits"]
            amount = format(Decimal(shortfall).scaleb(-digits).normalize(), ",f")
            shown = f"NT${amount}" if currency == "TWD" else f"{currency} {amount}"
            cash_result.update(cash_shortfall_minor=shortfall, currency=currency,
                               currency_minor_digits=digits, cash_message=f"比原留款少 {shown}")

    if progress is not None:
        return {"status": "TARGET_RESUMED", "handoff_key": key,
                "target_menu": progress["target_menu"], **cash_result}
    if context.get("historical_read") or context.get("resume_only"):
        return {"status": "NO_TARGET_HANDOFF", "disposition": disposition}
    if context["handoff_type"] == "DOMESTIC_INVESTMENT_INCREASE" and not (
            (context["usable_investment_minor"] or 0) > 0):
        return {"status": "NO_TARGET_HANDOFF", "business_result": result}
    return {"status": "TARGET_OPENED", "handoff_key": key,
            "target_menu": build_target_menu(Path(remote_db)).select(3), **cash_result}
