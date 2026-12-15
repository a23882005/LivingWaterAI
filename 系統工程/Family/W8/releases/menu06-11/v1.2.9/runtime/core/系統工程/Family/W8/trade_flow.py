"""Menu 11 dispatch, confirmed sale reconciliation, and Menu 06/03 directives."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
import json
import re
import sqlite3

_TRADE_FIELDS = {
    "event_kind", "event_id", "source_reference", "event_occurred_at_utc",
    "account_key", "ticker", "side", "quantity", "price", "currency",
    "instrument_key", "position_after", "position_as_of_utc", "broker_execution_id",
}
_SALE_FIELDS = {"settlement", "disposition", "evaluation_at_utc"}
_TIME = "%Y-%m-%dT%H:%M:%SZ"
_RETAINED_SQL = """SELECT cash_snapshot_id, settled_minor FROM _family_menu11_all_retained
                   WHERE client_id=? AND event_id=?"""



def rebind_fill_evidence(item, event_id, reference):
    """Route a proven execution replay through the original persisted event."""
    record = item["record"]
    old_id, old_ref = record["event_id"], record["source_reference"]
    if (old_id, old_ref) == (event_id, reference):
        return
    item["record"] = {**record, "event_id": event_id, "source_reference": reference}
    for kind in ("sale", "purchase", "position_evidence"):
        evidence = item.get(kind)
        if not isinstance(evidence, dict):
            continue
        copy = _rebind(evidence, old_id, old_ref, event_id, reference)
        settlement = copy.get("settlement")
        if kind == "sale" and isinstance(settlement, dict):
            copy["settlement"] = _rebind(settlement, old_id, old_ref, event_id, reference)
        cash = copy.get("buy_cash")
        if kind == "purchase" and isinstance(cash, dict) and cash.get("includes_trade_reference") == old_ref:
            copy["buy_cash"] = {**cash, "includes_trade_reference": reference}
        item[kind] = copy


def _rebind(evidence, old_id, old_ref, event_id, reference):
    copy = dict(evidence)
    if copy.get("trade_event_id") == old_id:
        copy["trade_event_id"] = event_id
    if copy.get("trade_source_reference") == old_ref:
        copy["trade_source_reference"] = reference
    return copy


def _text(value, label, maximum=240):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"MENU11_INVALID_{label}")
    return value.strip()


def _utc(value):
    if not isinstance(value, str) or datetime.strptime(value, _TIME).strftime(_TIME) != value:
        raise ValueError("MENU11_EVIDENCE_UTC_REQUIRED")
    return value


def _decimal(value):
    if not re.fullmatch(r"[0-9]{1,38}(?:\.[0-9]{1,18})?", str(value)):
        raise ValueError("MENU11_INVALID_AMOUNT")
    return Decimal(str(value))


def _minor(value, digits):
    with localcontext() as ctx:
        ctx.prec = 64
        n = _decimal(value).scaleb(digits)
        if n != n.to_integral_value() or n > 9_000_000_000_000_000_000:
            raise ValueError("MENU11_CURRENCY_PRECISION_INVALID")
    return int(n)


def _major(value, digits):
    return format(Decimal(value).scaleb(-digits), "f")


def _trade(db, client, evidence, *, visible_at=None):
    event_id = _text(evidence.get("trade_event_id"), "TRADE_EVENT", 120)
    ref = _text(evidence.get("trade_source_reference"), "TRADE_REFERENCE")
    account = _text(evidence.get("account_key"), "ACCOUNT_KEY", 80)
    currency = _text(evidence.get("currency"), "CURRENCY", 3)
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("MENU11_INVALID_CURRENCY")
    rows = db.execute("SELECT client_id FROM family_member_identity").fetchall()
    if [row[0] for row in rows] != [client]:
        raise PermissionError("MENU11_CLIENT_MISMATCH")
    row = db.execute("""SELECT event_kind, account_key, source_reference, event_occurred_at_utc,
                               instrument_key, received_at_utc
                        FROM portfolio_event WHERE client_id=? AND event_id=?""",
                     (client, event_id)).fetchone()
    if row is None:
        if visible_at is not None:
            return None
        raise ValueError("MENU11_TRADE_SOURCE_MISMATCH")
    if tuple(row[1:3]) != (account, ref):
        raise ValueError("MENU11_TRADE_SOURCE_MISMATCH")
    traded_at = _utc(row[3])
    if visible_at is not None and (traded_at > visible_at or row[5] is None or _utc(row[5]) > visible_at):
        return None
    fields = {name: (value, code) for name, value, code in db.execute(
        """SELECT field_name, after_value, currency_code FROM portfolio_event_change
           WHERE client_id=? AND event_id=?""", (client, event_id))}
    if fields.get("filled_price", (None, None))[1] != currency or fields.get("side", (None,))[0] != row[0]:
        raise ValueError("MENU11_TRADE_CURRENCY_OR_SIDE_MISMATCH")
    return event_id, ref, account, currency, row[0], traded_at, fields, row[4]


def _later_position(db, client, evidence, *, inline=False):
    if db is None or client is None:
        raise ValueError("MENU11_ORIGINAL_TRADE_READ_REQUIRED")
    event_id, ref, account, currency, _, when, fields, instrument = _trade(db, client, evidence)
    observed = _utc(evidence.get("as_of_utc"))
    source = _text(evidence.get("source_reference"), "HOLDINGS_REFERENCE")
    rows = evidence.get("positions")
    if (observed < when or (source == ref and not inline) or not isinstance(rows, list) or len(rows) != 1
            or not isinstance(rows[0], dict) or str(rows[0].get("ticker", "")).upper() != fields["ticker"][0]
            or rows[0].get("currency", currency) != currency):
        raise ValueError("MENU11_LATER_HOLDINGS_EVIDENCE_MISMATCH")
    position = {**rows[0], "currency": currency}
    if instrument is not None:
        venue = db.execute("""SELECT exchange_code FROM portfolio_instrument
                              WHERE client_id=? AND instrument_key=?""", (client, instrument)).fetchone()
        if venue is None:
            raise ValueError("MENU11_LATER_HOLDINGS_EVIDENCE_MISMATCH")
        if venue[0]:
            evidence_venue = position.get("exchange_code", venue[0])
            if not isinstance(evidence_venue, str) or evidence_venue.strip().upper() != venue[0].upper():
                raise ValueError("MENU11_LATER_HOLDINGS_EVIDENCE_MISMATCH")
            position["exchange_code"] = venue[0]
    return {"action": "STAGE_EVENT", "original_trade_event_id": event_id,
            "record": {"event_kind": "CURRENT_HOLDINGS", "source_reference": source,
                       "as_of_utc": observed, "account_key": account, "positions": [position]}}


def position_after_fill(db, client, fill, evidence, *, inline=False):
    scope = {"client_id": client, "trade_event_id": fill["event_id"],
             "trade_source_reference": fill["source_reference"], "account_key": fill["account_key"],
             "currency": fill["currency"]}
    if (not isinstance(evidence, dict)
            or set(evidence) - (scope.keys() | {"source_reference", "as_of_utc", "positions"})
            or any(key in evidence and evidence[key] != value for key, value in scope.items())):
        raise ValueError("MENU11_LATER_HOLDINGS_EVIDENCE_MISMATCH")
    return _later_position(db, client, {**evidence, **scope}, inline=inline)["record"]


def classify(record, *, db=None, client=None):
    """Normalize an authenticated, owner-confirmed record without writing."""
    if not isinstance(record, dict):
        raise ValueError("MENU11_STRUCTURED_EVIDENCE_REQUIRED")
    kind = record.get("event_kind")
    if kind in ("PENDING_ORDER", "OPEN_ORDER", "UNFILLED_ORDER", "CANCELLED_ORDER"):
        return {"action": "IGNORE_ORDER", "status": "MENU11_ORDER_NOT_FILLED", "trade_authorization": "NONE"}
    if kind in ("CASH_MOVEMENT", "DEPOSIT", "WITHDRAWAL") or kind is None and record.get("direction") in ("DEPOSIT", "WITHDRAWAL"):
        cash = {k: v for k, v in record.items() if k != "event_kind"}
        if kind in ("DEPOSIT", "WITHDRAWAL") and cash.setdefault("direction", kind) != kind:
            raise ValueError("MENU11_CASH_DIRECTION_CONFLICT")
        return {"action": "STAGE_CASH", "record": cash}
    if kind == "POST_TRADE_POSITION":
        return _later_position(db, client, record)
    if kind == "BUY_CASH":
        return {"action": "BUY_CASH", "purchase": {k: v for k, v in record.items() if k != "event_kind"}}
    if kind == "SALE_PROCEEDS":
        return {"action": "SALE_PROCEEDS", "sale": {k: v for k, v in record.items() if k != "event_kind"}}
    if kind != "FILLED_TRADE":
        return {"action": "STAGE_EVENT", "record": record}

    if set(record) - _TRADE_FIELDS - {"sale", "position_evidence", "buy_cash"}:
        raise ValueError("MENU11_FILLED_TRADE_FIELDS_INVALID")
    fill = {key: value for key, value in record.items() if key in _TRADE_FIELDS}
    scope = {"trade_event_id": fill.get("event_id"), "trade_source_reference": fill.get("source_reference"),
             "account_key": fill.get("account_key"), "currency": fill.get("currency")}
    result = {"action": "STAGE_EVENT", "record": fill}
    if "position_evidence" in record:
        result["position_evidence"] = record["position_evidence"]
    if fill.get("side") == "SELL":
        details = record.get("sale", {})
        if not isinstance(details, dict) or set(details) - _SALE_FIELDS:
            raise ValueError("MENU11_SALE_FIELDS_INVALID")
        result["sale"] = {**details, **scope}
    elif "sale" in record:
        raise ValueError("MENU11_BUY_HAS_NO_SALE_PROCEEDS")
    if fill.get("side") == "BUY":
        result["purchase"] = {**scope, "buy_cash": record.get("buy_cash")}
    elif "buy_cash" in record:
        raise ValueError("MENU11_SELL_HAS_NO_BUY_CASH")
    return result


def _settlement(sale, client, event_id, ref, account, currency):
    settlement = sale.get("settlement")
    if not isinstance(settlement, dict):
        raise ValueError("MENU11_SETTLEMENT_EVIDENCE_REQUIRED")
    keys = ("client_id", "trade_event_id", "trade_source_reference", "account_key", "currency")
    if tuple(settlement.get(k) for k in keys) != (client, event_id, ref, account, currency):
        raise ValueError("MENU11_SETTLEMENT_SCOPE_MISMATCH")
    _text(settlement.get("source_reference"), "SETTLEMENT_REFERENCE")
    return settlement


def _snapshot_id(event_id, account, currency):
    return "W8POST-" + sha256(f"{event_id}:{account}:{currency}".encode()).hexdigest()[:26]


def _snapshot(db, client, account, currency, snapshot_id, cutoff):
    if not snapshot_id:
        return None
    rows = db.execute("""SELECT v.as_of_utc, v.available_minor, s.source_reference
                        FROM cash_available_view v
                        JOIN cash_balance_snapshot s ON s.cash_snapshot_id=v.cash_snapshot_id
                         AND s.client_id=v.client_id AND s.account_key=v.account_key
                         AND s.currency_code=v.currency_code
                        WHERE v.client_id=? AND v.account_key=? AND v.currency_code=?
                          AND v.cash_snapshot_id=? AND v.as_of_utc<=? AND v.available_state='VERIFIED'
                          AND v.available_minor>=0 AND s.data_state='VERIFIED'
                          AND (s.reconciled_at_utc IS NULL OR s.reconciled_at_utc<=?)""",
                      (client, account, currency, snapshot_id, cutoff, cutoff)).fetchall()
    return rows[0] if len(rows) == 1 else None


def _matching_statement(db, client, account, currency, when, cutoff, expected, explicit_id):
    """Reuse the original verified account statement independently of the sale."""
    rows = db.execute("""SELECT cash_snapshot_id, source_reference, reported_cash_basis,
                               reported_cash_minor, pending_receivable_minor, pending_payable_minor,
                               reserved_minor, nonoverlap_evidence, payable_netting_evidence
                        FROM cash_balance_snapshot
                        WHERE client_id=? AND account_key=? AND currency_code=? AND as_of_utc=?
                          AND data_state='VERIFIED' AND reconciled_at_utc<=?
                          AND cash_snapshot_id NOT LIKE 'MENU06-CASH-LINK-%'
                        ORDER BY reconciled_at_utc, version, cash_snapshot_id""",
                      (client, account, currency, when, cutoff)).fetchall()
    if any(tuple(row[1:]) != expected for row in rows):
        raise ValueError("MENU11_CASH_OBSERVATION_REPLAY_CONFLICT")
    if not rows:
        return None
    snapshot_id = explicit_id if explicit_id is not None else rows[0][0]
    if snapshot_id not in {row[0] for row in rows}:
        raise ValueError("MENU11_CASH_OBSERVATION_SNAPSHOT_CONFLICT")
    if _snapshot(db, client, account, currency, snapshot_id, cutoff) is None:
        raise ValueError("MENU11_CASH_OBSERVATION_NOT_AVAILABLE")
    return snapshot_id


def _digits(db, currency):
    row = db.execute("SELECT minor_digits FROM currency_registry WHERE currency_code=?", (currency,)).fetchone()
    if not row or type(row[0]) is not int or not 0 <= row[0] <= 8:
        raise ValueError("MENU11_CURRENCY_REGISTRY_REQUIRED")
    return row[0]


def _gross(fields):
    with localcontext() as ctx:
        ctx.prec = 120
        return _decimal(fields["filled_price"][0]) * _decimal(fields["filled_quantity"][0])


def saved_retained(db, client, event_id):
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='_family_menu11_all_retained'").fetchone():
        return db.execute(_RETAINED_SQL, (client, event_id)).fetchone()
    return None


def save_retained(db, client, disposition):
    db.execute("""CREATE TABLE IF NOT EXISTS _family_menu11_all_retained (
        client_id TEXT NOT NULL, event_id TEXT NOT NULL, cash_snapshot_id TEXT NOT NULL,
        settled_minor INTEGER NOT NULL CHECK (settled_minor>0),
        PRIMARY KEY (client_id,event_id),
        FOREIGN KEY (client_id,event_id) REFERENCES portfolio_event(client_id,event_id))""")
    db.execute("INSERT INTO _family_menu11_all_retained VALUES (?,?,?,?)",
               (client, disposition["trade_event_id"], disposition["cash_snapshot_id"],
                disposition["retained_minor"]))


def retained_cash_checks(db, client, disposition, *, cash, cutoff=None):
    cutoff = cutoff or datetime.now(timezone.utc).strftime(_TIME)
    rows, check = cash._cash_rows(db, (client, disposition["account_key"], disposition["currency"]), cutoff)
    latest = cash._latest_cash(rows, cutoff)
    snapshot_id, _, _, state, amount = latest[:5] if latest else (None,) * 5
    known = state == "VERIFIED" and amount is not None
    if known and amount >= disposition["retained_minor"]:
        cash_state = "SUFFICIENT"
    elif known:
        cash_state = "INSUFFICIENT"
    else:
        cash_state = "NEEDS_REVIEW"
    disposition.update(current_cash_state=cash_state, current_cash_snapshot_id=snapshot_id,
                       current_usable_minor=amount if known else None,
                       cash_shortfall_minor=max(0, disposition["retained_minor"] - amount) if known else None)
    return check


def store_settlement_observation(db, client, sale, *, append_post_trade):
    """Stage W1 observed cash through the existing writer; preserve a valid fill on missing evidence."""
    if not isinstance(sale, dict) or not isinstance(sale.get("settlement"), dict):
        return None
    supplied = sale["settlement"].get("cash_observation")
    if supplied is None:
        return None
    if not db.in_transaction:
        raise RuntimeError("MENU11_OUTER_WRITE_TRANSACTION_REQUIRED")
    try:
        event_id, ref, account, currency, side, traded_at, fields, _ = _trade(db, client, sale)
        settlement = _settlement(sale, client, event_id, ref, account, currency)
        if side != "SELL" or settlement.get("status") != "AVAILABLE" or not isinstance(supplied, dict):
            raise ValueError("MENU11_CLEARED_SETTLEMENT_REQUIRED")
        settled = _utc(settlement.get("as_of_utc"))
        cutoff = _utc(sale.get("evaluation_at_utc"))
        when = _utc(supplied.get("as_of_utc"))
        source = _text(supplied.get("source_reference"), "CASH_OBSERVATION_REFERENCE")
        if not traded_at <= settled <= when <= cutoff:
            raise ValueError("MENU11_CASH_OBSERVATION_TIME_MISMATCH")
        if any(supplied.get(k, v) != v for k, v in {"account_key": account, "currency": currency, "client_id": client}.items()):
            raise ValueError("MENU11_CASH_OBSERVATION_SCOPE_MISMATCH")
        digits = _digits(db, currency)
        net = _minor(settlement.get("amount"), digits)
        if Decimal(net).scaleb(-digits) > _gross(fields):
            raise ValueError("MENU11_SETTLEMENT_EXCEEDS_GROSS_SALE")
        basis = supplied.get("reported_cash_basis")
        if basis not in ("GROSS_BEFORE_PAYABLE", "NET_OF_PENDING_PAYABLE"):
            raise ValueError("MENU11_CASH_OBSERVATION_BASIS_REQUIRED")
        cash = {"account_key": account, "currency": currency, "reported_cash_basis": basis,
                "nonoverlap_evidence": _text(supplied.get("nonoverlap_evidence"), "NONOVERLAP_EVIDENCE")}
        if basis == "NET_OF_PENDING_PAYABLE":
            cash["payable_netting_evidence"] = _text(supplied.get("payable_netting_evidence"), "PAYABLE_NETTING_EVIDENCE")
        amounts = ("reported_cash", "pending_receivable", "pending_payable", "reserved")
        minors = [_minor(supplied.get(name), digits) for name in amounts]
        # The existing writer converts its major input by 100 regardless of currency.
        cash.update({name: _major(minor, 2) for name, minor in zip(amounts, minors)})
        expected = (source, basis, *minors, cash["nonoverlap_evidence"], cash.get("payable_netting_evidence"))
        explicit_id = settlement.get("verified_cash_snapshot_id")
        existing = _matching_statement(db, client, account, currency, when, cutoff, expected, explicit_id)
        if existing is not None:
            return {"status": "CASH_OBSERVATION_ALREADY_RECORDED", "cash_snapshot_id": existing}

        snapshot_id = _snapshot_id(event_id, account, currency)
        if explicit_id not in (None, snapshot_id):
            raise ValueError("MENU11_CASH_OBSERVATION_SNAPSHOT_CONFLICT")

        db.execute("SAVEPOINT menu11_cash_observation")
        try:
            append_post_trade(db, client, event_id, {
                "owner_confirmed": True, "evidence_reference": source, "as_of_utc": when, "cash": [cash],
            }, cutoff)
            if _snapshot(db, client, account, currency, snapshot_id, cutoff) is None:
                raise ValueError("MENU11_CASH_OBSERVATION_NOT_AVAILABLE")
        except BaseException:
            db.execute("ROLLBACK TO menu11_cash_observation")
            db.execute("RELEASE menu11_cash_observation")
            raise
        db.execute("RELEASE menu11_cash_observation")
        return {"status": "CASH_OBSERVATION_STORED", "cash_snapshot_id": snapshot_id}
    except (ValueError, InvalidOperation, TypeError, PermissionError, sqlite3.IntegrityError) as exc:
        return {"status": "WAIT_SETTLEMENT", "reason": str(exc)}


def _retained_follow_up(db, client, sale, result, receipt, traded_at):
    """Keep the original full-retention receipt and evaluate a later claim separately."""
    snapshot_id, net = receipt
    account, currency = result["account_key"], result["currency"]
    digits = _digits(db, currency)
    basis = {**result, "settled_usable_minor": net, "cash_snapshot_id": snapshot_id,
             "currency_minor_digits": digits}
    original = {**basis, "status": "READY_REINVEST", "retained_minor": net, "all_retained": True,
                "next_menu": "03", "intent": "REVIEW_WHOLE_ACCOUNT_KEEP_TARGET_BY_DEFAULT"}
    disposal = sale.get("disposition")
    if disposal is None:
        if sale.get("settlement") is not None:
            try:
                settled = _settlement(sale, client, result["trade_event_id"],
                                      result["trade_source_reference"], account, currency)
                cutoff = _utc(sale.get("evaluation_at_utc") or datetime.now(timezone.utc).strftime(_TIME))
                snapshot = _snapshot(db, client, account, currency, snapshot_id, cutoff)
                if (not snapshot or settled.get("status") != "AVAILABLE"
                        or _minor(settled.get("amount"), digits) != net
                        or not traded_at <= _utc(settled.get("as_of_utc")) <= snapshot[0]
                        or settled.get("verified_cash_snapshot_id", snapshot_id) != snapshot_id):
                    raise ValueError("MENU11_RETAINED_SETTLEMENT_MISMATCH")
            except (ValueError, InvalidOperation, TypeError) as exc:
                return {**basis, "status": "WAIT_SETTLEMENT", "reason": str(exc)}
        return original
    if not isinstance(disposal, dict) or disposal.get("status") not in ("PLANNED", "CONFIRMED"):
        return {**basis, "status": "WAIT_DISPOSITION", "prompt": "這筆已領回多少？留多少再投？"}
    if disposal["status"] == "PLANNED":
        return {**basis, "status": "WAIT_WITHDRAWAL"}
    try:
        withdrawn = _minor(disposal.get("withdrawn"), digits)
        retained = _minor(disposal.get("retained"), digits)
        if withdrawn + retained != net:
            raise ValueError("MENU11_ALLOCATION_MUST_EQUAL_SETTLED_PROCEEDS")
        withdrawal = disposal.get("withdrawal")
        if withdrawn == 0:
            if withdrawal is not None:
                raise ValueError("MENU11_REINVEST_CASH_EVIDENCE_MISMATCH")
            return original

        cutoff = _utc(sale.get("evaluation_at_utc"))
        snapshot = _snapshot(db, client, account, currency, snapshot_id, cutoff)
        if snapshot is None or not traded_at <= snapshot[0] <= cutoff:
            raise ValueError("MENU11_CLEARED_CASH_SNAPSHOT_REQUIRED")
        # An optional repeated settlement must agree with the retained sale.
        if sale.get("settlement") is not None:
            settled = _settlement(sale, client, result["trade_event_id"], result["trade_source_reference"],
                                  account, currency)
            if (settled.get("status") != "AVAILABLE" or _minor(settled.get("amount"), digits) != net
                    or not traded_at <= _utc(settled.get("as_of_utc")) <= snapshot[0]):
                raise ValueError("MENU11_RETAINED_SETTLEMENT_MISMATCH")
        if isinstance(withdrawal, dict) and _utc(withdrawal.get("as_of_utc")) <= snapshot[0]:
            raise ValueError("MENU11_WITHDRAWAL_NOT_AFTER_RETAINED_OBSERVATION")
        return _withdrawal(db, client, basis, withdrawal, snapshot[0], cutoff, withdrawn, retained)
    except (ValueError, InvalidOperation, TypeError) as exc:
        return {**basis, "status": "WAIT_DISPOSITION", "reason": str(exc)}


def sale_disposition(db, client, sale, *, retained_receipt=None, observation=None, trade_record=None):
    """Read a persisted sale. Only Menu 06 writes an actual withdrawal."""
    if trade_record is None:
        trade_record = _trade(db, client, sale)
    event_id, ref, account, currency, side, traded_at, fields, _ = trade_record
    if side != "SELL":
        raise ValueError("MENU11_BUY_HAS_NO_SALE_PROCEEDS")
    gross = _gross(fields)
    key = sha256(json.dumps([client, account, currency, ref, event_id], ensure_ascii=False,
                            separators=(",", ":")).encode()).hexdigest()
    result = {"trade_event_id": event_id, "trade_source_reference": ref, "account_key": account,
              "currency": currency, "gross_sale_amount": format(gross, "f"),
              "pending_minor": None, "settled_usable_minor": None,
              "handoff_key": key, "trade_authorization": "NONE"}
    if retained_receipt is not None:
        return _retained_follow_up(db, client, sale, result, retained_receipt, traded_at)
    if sale.get("settlement") is None:
        return {**result, "status": "WAIT_SETTLEMENT"}
    try:
        settlement = _settlement(sale, client, event_id, ref, account, currency)
        cutoff = _utc(sale.get("evaluation_at_utc"))
        if traded_at > cutoff:
            raise ValueError("MENU11_TRADE_OUTSIDE_ROUND")
        digits = _digits(db, currency)
        if settlement.get("status") == "PENDING":
            if settlement.get("amount") is not None:
                result["pending_minor"] = _minor(settlement["amount"], digits)
            return {**result, "status": "WAIT_SETTLEMENT"}
        if settlement.get("status") != "AVAILABLE":
            raise ValueError("MENU11_CLEARED_SETTLEMENT_REQUIRED")
        settled = _utc(settlement.get("as_of_utc"))
        if not traded_at <= settled <= cutoff:
            raise ValueError("MENU11_SETTLEMENT_OUTSIDE_ROUND")
        net = _minor(settlement.get("amount"), digits)
        if Decimal(net).scaleb(-digits) > gross:
            raise ValueError("MENU11_SETTLEMENT_EXCEEDS_GROSS_SALE")
        snapshot_id = settlement.get("verified_cash_snapshot_id")
        if settlement.get("cash_observation") is not None:
            if observation is not None and observation.get("status") == "WAIT_SETTLEMENT":
                raise ValueError(observation["reason"])
            snapshot_id = observation.get("cash_snapshot_id") if observation is not None else None
        snapshot = _snapshot(db, client, account, currency, snapshot_id, cutoff)
        if snapshot is None or not settled <= _utc(snapshot[0]) <= cutoff:
            raise ValueError("MENU11_CLEARED_CASH_SNAPSHOT_REQUIRED")
    except (ValueError, InvalidOperation, TypeError) as exc:
        return {**result, "status": "WAIT_SETTLEMENT", "reason": str(exc)}

    result.update(settled_usable_minor=net, cash_snapshot_id=snapshot_id, currency_minor_digits=digits)
    if not net:
        return {**result, "status": "NO_REINVESTABLE_PROCEEDS"}
    disposal = sale.get("disposition")
    if not isinstance(disposal, dict) or disposal.get("status") not in ("PLANNED", "CONFIRMED"):
        return {**result, "status": "WAIT_DISPOSITION", "prompt": "這筆已領回多少？留多少再投？"}
    if disposal["status"] == "PLANNED":
        return {**result, "status": "WAIT_WITHDRAWAL"}
    try:
        withdrawn = _minor(disposal.get("withdrawn"), digits)
        retained = _minor(disposal.get("retained"), digits)
        if withdrawn + retained != net:
            raise ValueError("MENU11_ALLOCATION_MUST_EQUAL_SETTLED_PROCEEDS")
        if withdrawn == 0:
            if disposal.get("withdrawal") is not None or snapshot[1] < retained:
                raise ValueError("MENU11_REINVEST_CASH_EVIDENCE_MISMATCH")
            return {**result, "status": "READY_REINVEST", "retained_minor": retained, "all_retained": True,
                    "next_menu": "03", "intent": "REVIEW_WHOLE_ACCOUNT_KEEP_TARGET_BY_DEFAULT"}
        return _withdrawal(db, client, result, disposal.get("withdrawal"), settled,
                           cutoff, withdrawn, retained)
    except (ValueError, InvalidOperation, TypeError) as exc:
        return {**result, "status": "WAIT_DISPOSITION", "reason": str(exc)}


def _withdrawal(db, client, result, withdrawal, settled, cutoff, withdrawn, retained):
    if not isinstance(withdrawal, dict):
        return {**result, "status": "WAIT_WITHDRAWAL"}
    if set(withdrawal) - {"source_reference", "as_of_utc", "verified_cash_snapshot_id",
                          "snapshot_relation", "verified_post_balance", "receipt_amount"}:
        raise ValueError("MENU11_WITHDRAWAL_FIELDS_INVALID")
    account, currency = result["account_key"], result["currency"]
    transfer = _text(withdrawal.get("source_reference"), "WITHDRAWAL_REFERENCE")
    when = _utc(withdrawal.get("as_of_utc"))
    if not settled <= when <= cutoff:
        raise ValueError("MENU11_WITHDRAWAL_OUTSIDE_ROUND")
    relation = withdrawal.get("snapshot_relation")
    matched = withdrawal.get("verified_cash_snapshot_id")
    proof = withdrawal.get("verified_post_balance")
    if proof is not None and (relation is not None or matched is not None):
        raise ValueError("MENU11_CONFLICTING_WITHDRAWAL_CASH_EVIDENCE")
    if proof is not None:
        if not isinstance(proof, dict) or (proof.get("account_key"), proof.get("currency"),
                proof.get("includes_movement_reference")) != (account, currency, transfer):
            raise ValueError("MENU11_WITHDRAWAL_CASH_SCOPE_MISMATCH")
        if not when <= _utc(proof.get("as_of_utc")) <= cutoff:
            raise ValueError("MENU11_WITHDRAWAL_CASH_OBSERVATION_TIME_MISMATCH")
    if relation is not None:
        if relation not in ("BEFORE", "AFTER"):
            raise ValueError("MENU11_WITHDRAWAL_SNAPSHOT_RELATION_REQUIRED")
        matched = matched or result["cash_snapshot_id"]
        observed = _snapshot(db, client, account, currency, matched, cutoff)
        if (observed is None or _utc(observed[0]) < settled
                or relation == "BEFORE" and not observed[0] < when
                or relation == "AFTER" and not when <= observed[0]):
            raise ValueError("MENU11_WITHDRAWAL_CASH_EVIDENCE_MISMATCH")
    elif matched is not None:
        raise ValueError("MENU11_WITHDRAWAL_SNAPSHOT_RELATION_REQUIRED")
    digits = result["currency_minor_digits"]
    receipt_total = _minor(withdrawal["receipt_amount"], digits) if "receipt_amount" in withdrawal else None
    movement = {"direction": "WITHDRAWAL", "account_key": account, "currency": currency,
                "amount": _major(withdrawn, result["currency_minor_digits"]), "source_reference": transfer,
                "as_of_utc": when, "evaluation_at_utc": cutoff}
    if proof is not None:
        movement["verified_post_balance"] = proof
    elif relation is not None:
        movement.update(verified_cash_snapshot_id=matched, snapshot_relation=relation)
    return {**result, "status": "NEED_WITHDRAWAL", "withdrawal": movement,
            "retained_minor": retained, "withdrawn_minor": withdrawn, "receipt_total_minor": receipt_total,
            "target_after_verified_withdrawal": retained > 0,
            "intent": "REVIEW_WHOLE_ACCOUNT_KEEP_TARGET_BY_DEFAULT" if retained else None}
