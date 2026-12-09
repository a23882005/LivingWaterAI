"""Qualify one broker account's cash after a confirmed buy, using the W1 ledger."""
from hashlib import sha256
import json
import sqlite3


_LATEST = " ORDER BY v.as_of_utc DESC,v.version DESC,v.cash_snapshot_id DESC LIMIT 1"
_READBACK = """SELECT as_of_utc,available_state,available_minor,pending_payable_minor
               FROM cash_available_view WHERE cash_snapshot_id=?"""
_SCOPE = "client_id=? AND account_key=? AND currency_code=?"
_TIME_LIMIT = "9999-12-31T23:59:59Z"


def _output(db, identity, *, changed=False, reason=None):
    if identity is None:
        return {"status":"NEEDS_REVIEW", "available_minor":None, "reason":reason}, [], changed
    row = db.execute(_READBACK, (identity,)).fetchone()
    if row is None:
        raise RuntimeError("MENU11_BUY_CASH_READBACK_MISSING")
    measured_at, state, available, payable = row
    return (dict(status=state, cash_snapshot_id=identity, as_of_utc=measured_at,
                 available_minor=available, pending_payable_minor=payable, reason=reason),
            [(_READBACK, (identity,), [tuple(row)])], changed)


def _proof_amounts(db, proof, scope, when, cutoff, own_review, digits, cash):
    values = proof.get("kind")
    if values == "POST_BALANCE":
        fields = ("reported_cash", "pending_receivable", "pending_payable", "reserved")
        amounts = tuple(cash._minor(proof.get(field), digits) for field in fields)
        reported, incoming, payable, reserved = amounts
        if min(incoming, payable, reserved) < 0:
            raise ValueError("MENU11_BUY_CASH_OBLIGATIONS_INVALID")
        basis = proof.get("reported_cash_basis")
        if basis == "NET_OF_PENDING_PAYABLE":
            # Convert to the existing W1 gross basis, which deducts payable once.
            return reported + payable, incoming, payable, reserved
        if basis == "GROSS_BEFORE_PAYABLE":
            return amounts
        raise ValueError("MENU11_BUY_CASH_BASIS_REQUIRED")
    if values == "PENDING_PAYABLE":
        opening = db.execute(cash._CASH_SELECT + " AND v.cash_snapshot_id<>?" + _LATEST,
                             (*scope, cutoff, cutoff, own_review)).fetchone()
        if (opening is None or opening[0] != proof.get("opening_cash_snapshot_id")
                or opening[3] != "VERIFIED" or opening[1] >= when):
            raise ValueError("MENU11_BUY_PAYABLE_NEEDS_VERIFIED_OPENING")
        obligation = cash._minor(proof.get("payable_for_trade"), digits)
        if obligation <= 0:
            raise ValueError("MENU11_BUY_PAYABLE_REQUIRED")
        gross, incoming, payable, reserved = opening[5:9]
        return gross, incoming, payable + obligation, reserved
    raise ValueError("MENU11_BUY_CASH_PROOF_KIND_REQUIRED")


def _apply_proof(db, proof, scope, ref, when, prefix, latest, cash):
    if not isinstance(proof, dict) or (
            proof.get("account_key"), proof.get("currency"), proof.get("includes_trade_reference")
            ) != (*scope[1:], ref):
        raise ValueError("MENU11_BUY_CASH_SCOPE_MISMATCH")
    observed = cash._time(proof.get("as_of_utc"))
    cutoff = cash._time(proof.get("evaluation_at_utc"))
    if not when <= observed <= cutoff:
        raise ValueError("MENU11_BUY_CASH_TIME_MISMATCH")
    source = cash._text(proof.get("source_reference"), "BUY_CASH_SOURCE_REFERENCE", 240)
    evidence = cash._text(proof.get("nonoverlap_evidence"), "NONOVERLAP_EVIDENCE", 240)
    # The same immutable broker observation must never reserve or deduct twice.
    canonical = json.dumps({k: v for k, v in proof.items() if k != "evaluation_at_utc"},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    body = sha256(canonical.encode()).hexdigest()[:32]
    token = sha256(source.encode()).hexdigest()[:20]
    identity = prefix + token + "-" + body
    earlier = db.execute("""SELECT cash_snapshot_id FROM cash_balance_snapshot
        WHERE """ + _SCOPE + " AND source_snapshot_id LIKE ?",
        (*scope, prefix + token + "-%")).fetchall()
    if earlier:
        if len(earlier) != 1 or earlier[0][0] != identity:
            raise ValueError("MENU11_BUY_CASH_PROOF_CONFLICT")
        return identity, False
    is_own_review = latest is not None and latest[0] == prefix + "REVIEW"
    if latest is not None and observed < latest[1]:
        raise ValueError("MENU11_BUY_CASH_OLDER_THAN_CURRENT")
    digits = db.execute("SELECT minor_digits FROM currency_registry WHERE currency_code=?",
                        (scope[2],)).fetchone()[0]
    amounts = _proof_amounts(db, proof, scope, when, cutoff, prefix + "REVIEW", digits, cash)
    if any(abs(a) > cash._MAX_MINOR for a in amounts):
        raise ValueError("MENU11_BUY_CASH_AMOUNT_OUT_OF_RANGE")
    effective = observed
    if latest is not None and observed == latest[1]:
        if not is_own_review:
            basis = db.execute("""SELECT reported_cash_basis FROM cash_balance_snapshot
                                  WHERE cash_snapshot_id=?""", (latest[0],)).fetchone()[0]
            if latest[3] != "VERIFIED" or tuple(latest[5:9]) != amounts:
                raise ValueError("MENU11_BUY_CASH_CONFLICTING_CURRENT")
            if basis == "GROSS_BEFORE_PAYABLE":
                cash._append_cash(db, scope, identity, effective, cutoff, source, amounts, evidence)
                return identity, True
        # W1 rejects different observations sharing one timestamp.
        if cutoff <= observed:
            raise ValueError("MENU11_BUY_CASH_RECONCILIATION_TIME_REQUIRED")
        effective = cutoff
        evidence = f"Observed {observed}; {evidence}"
    cash._append_cash(db, scope, identity, effective, cutoff, source, amounts, evidence)
    return identity, True


def reconcile(db, client, purchase, *, trade, cash):
    event, ref, account, currency, side, when, _, _ = trade._trade(db, client, purchase)
    if side != "BUY":
        raise ValueError("MENU11_BUY_CASH_REQUIRES_BUY")
    scope = (client, account, currency)
    if not db.execute("SELECT 1 FROM cash_account_scope WHERE " + _SCOPE, scope).fetchone():
        return _output(db, None, reason="MENU11_BUY_CASH_SCOPE_UNAVAILABLE")

    prefix = "MENU11-BUY-" + sha256(json.dumps([*scope, event]).encode()).hexdigest()[:32] + "-"
    existing = db.execute("""SELECT cash_snapshot_id FROM cash_balance_snapshot
        WHERE """ + _SCOPE + """ AND source_snapshot_id LIKE ?
        ORDER BY as_of_utc DESC,version DESC LIMIT 1""", (*scope, prefix + "%")).fetchone()
    proof = purchase.get("buy_cash")
    latest = db.execute(cash._CASH_SELECT + _LATEST, (*scope, _TIME_LIMIT, _TIME_LIMIT)).fetchone()
    reason = "MENU11_BUY_CASH_EVIDENCE_REQUIRED"
    if proof is not None:
        db.execute("SAVEPOINT menu11_buy_cash_proof")
        try:
            identity, changed = _apply_proof(db, proof, scope, ref, when, prefix, latest, cash)
        except (sqlite3.IntegrityError, ValueError) as exc:
            db.execute("ROLLBACK TO menu11_buy_cash_proof")
            reason = str(exc)
        else:
            return _output(db, identity, changed=changed)
        finally:
            db.execute("RELEASE menu11_buy_cash_proof")
    if existing:
        return _output(db, existing[0], reason=reason)
    effective = max(when, latest[1]) if latest is not None else when
    identity = prefix + "REVIEW"
    cash._append_cash(db, scope, identity, effective, effective, ref, None, None)
    return _output(db, identity, changed=True, reason=reason)
