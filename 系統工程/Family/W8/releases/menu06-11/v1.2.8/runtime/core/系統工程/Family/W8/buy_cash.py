"""Qualify one broker account's cash after a confirmed buy, using the W1 ledger."""
from hashlib import sha256
import json
import sqlite3


_READBACK = """SELECT v.as_of_utc,v.available_state,v.available_minor,v.pending_payable_minor,s.reconciled_at_utc
               FROM cash_available_view v JOIN cash_balance_snapshot s USING (cash_snapshot_id)
               WHERE v.cash_snapshot_id=?"""
_SCOPE = "client_id=? AND account_key=? AND currency_code=?"
_TIME_LIMIT = "9999-12-31T23:59:59Z"


def _output(db, identity, cash, *, changed=False, reason=None):
    if identity is None:
        return {"status":"NEEDS_REVIEW", "available_minor":None, "reason":reason}, [], changed
    row = db.execute(_READBACK, (identity,)).fetchone()
    if row is None:
        raise RuntimeError("MENU11_BUY_CASH_READBACK_MISSING")
    stored, state, available, payable, reconciled = row
    corrected = cash._observation.verified_buy_clocks(db).get(identity)
    checks = [(_READBACK, (identity,), [tuple(row)])]
    if corrected:
        checks.append((f"SELECT observed_at_utc FROM {cash._observation.BUY_CLOCK_TABLE} WHERE cash_snapshot_id=?",
                       (identity,), [(corrected,)]))
    return (dict(status=state, cash_snapshot_id=identity, as_of_utc=corrected or stored,
                 reconciled_at_utc=reconciled, available_minor=available, pending_payable_minor=payable,
                 reason=reason),
            checks, changed)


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
        rows, _ = cash._cash_rows(db, scope, cutoff)
        opening = cash._latest_cash(rows, cutoff, exclude=own_review)
        if (opening is None or opening[0] != proof.get("opening_cash_snapshot_id")
                or opening[3] != "VERIFIED" or opening[1] >= when):
            raise ValueError("MENU11_BUY_PAYABLE_NEEDS_VERIFIED_OPENING")
        obligation = cash._minor(proof.get("payable_for_trade"), digits)
        if obligation <= 0:
            raise ValueError("MENU11_BUY_PAYABLE_REQUIRED")
        gross, incoming, payable, reserved = opening[5:9]
        return gross, incoming, payable + obligation, reserved
    raise ValueError("MENU11_BUY_CASH_PROOF_KIND_REQUIRED")


def _reverify_legacy_clock(db, scope, identity, marker, ref, observed, evidence, cutoff, cash):
    # Only the exact previously fingerprinted statement reaches this branch.
    stored = db.execute("""SELECT as_of_utc,reconciled_at_utc,nonoverlap_evidence
        FROM cash_balance_snapshot WHERE """ + _SCOPE + """
        AND cash_snapshot_id=? AND source_kind='OWNER_VERIFIED' AND data_state='VERIFIED'""",
                        (*scope, identity)).fetchone()
    if not stored or not observed < stored[0] == stored[1] <= cutoff or stored[2] != f"Observed {observed}; {evidence}":
        return False
    if not db.execute("""SELECT 1 FROM cash_balance_snapshot WHERE """ + _SCOPE + """
        AND cash_snapshot_id=? AND data_state='NEEDS_REVIEW' AND as_of_utc=? AND source_reference=?""",
                      (*scope, marker, observed, ref)).fetchone():
        return False
    cash._separate_cash_observations(db)
    if cash._observation.verified_buy_clocks(db).get(identity) == observed:
        return False
    db.execute(f"INSERT INTO {cash._observation.BUY_CLOCK_TABLE} VALUES (?,?)", (identity, observed))
    if db.execute(_READBACK, (identity,)).fetchone()[1] not in {"VERIFIED", "NEGATIVE_BALANCE_REVIEW"}:
        raise ValueError("MENU11_BUY_CASH_CONFLICTING_CURRENT")
    return True


def _apply_proof(db, proof, scope, ref, when, prefix, rows, cash, checked_at):
    if not isinstance(proof, dict) or proof.get("client_id", scope[0]) != scope[0] or (
            proof.get("account_key"), proof.get("currency"), proof.get("includes_trade_reference")
            ) != (*scope[1:], ref):
        raise ValueError("MENU11_BUY_CASH_SCOPE_MISMATCH")
    observed = cash._time(proof.get("as_of_utc"))
    declared = cash._time(proof.get("evaluation_at_utc"))
    if not when <= observed <= declared:
        raise ValueError("MENU11_BUY_CASH_TIME_MISMATCH")
    cutoff = max(declared, checked_at)
    source = cash._text(proof.get("source_reference"), "BUY_CASH_SOURCE_REFERENCE", 240)
    evidence = cash._text(proof.get("nonoverlap_evidence"), "NONOVERLAP_EVIDENCE", 240)
    # The same immutable broker observation must never reserve or deduct twice.
    canonical = json.dumps({k: v for k, v in proof.items() if k != "evaluation_at_utc"},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    body = sha256(canonical.encode()).hexdigest()[:32]
    token = sha256(source.encode()).hexdigest()[:20]
    identity = prefix + token + "-" + body
    marker = prefix + "REVIEW"
    earlier = db.execute("""SELECT cash_snapshot_id FROM cash_balance_snapshot
        WHERE """ + _SCOPE + " AND source_snapshot_id LIKE ?",
        (*scope, prefix + token + "-%")).fetchall()
    if earlier:
        if len(earlier) != 1 or earlier[0][0] != identity:
            raise ValueError("MENU11_BUY_CASH_PROOF_CONFLICT")
        return identity, _reverify_legacy_clock(db, scope, identity, marker, ref, observed, evidence, cutoff, cash)
    latest = cash._latest_cash(rows, _TIME_LIMIT, observation_only=True)
    if proof.get("kind") != "POST_BALANCE" and latest is not None and observed < latest[1]:
        raise ValueError("MENU11_BUY_CASH_OLDER_THAN_CURRENT")
    digits = db.execute("SELECT minor_digits FROM currency_registry WHERE currency_code=?",
                        (scope[2],)).fetchone()[0]
    amounts = _proof_amounts(db, proof, scope, when, cutoff, marker, digits, cash)
    if any(abs(a) > cash._MAX_MINOR for a in amounts):
        raise ValueError("MENU11_BUY_CASH_AMOUNT_OUT_OF_RANGE")
    same_observation = None
    # A late statement can clear its own fill. Also check peers at its original
    # observation time, including statements that were reconciled later.
    observed_time = cash.clock(observed)
    for stamp, row in cash.dated_cash_rows(rows, cash.clock(_TIME_LIMIT), include_blocked=True):
        if stamp != observed_time or cash._observation.review_marker(row):
            continue
        if (row["available_state"] != "VERIFIED" or
                tuple(row[key] for key in cash._CASH_FIELDS[3:7]) != amounts):
            raise ValueError("MENU11_BUY_CASH_CONFLICTING_CURRENT")
        same_observation = row
    cash._append_cash(db, scope, identity, observed, cutoff, source, amounts, evidence,
                      same_observation=same_observation)
    return identity, True


def reconcile(db, client, purchase, *, trade, cash, checked_at):
    event, ref, account, currency, side, when, _, _ = trade._trade(db, client, purchase)
    if side != "BUY":
        raise ValueError("MENU11_BUY_CASH_REQUIRES_BUY")
    scope = (client, account, currency)
    if not db.execute("SELECT 1 FROM cash_account_scope WHERE " + _SCOPE, scope).fetchone():
        return _output(db, None, cash, reason="MENU11_BUY_CASH_SCOPE_UNAVAILABLE")

    prefix = cash._observation.buy_prefix(scope, event)
    existing = db.execute("""SELECT cash_snapshot_id FROM cash_balance_snapshot
        WHERE """ + _SCOPE + """ AND source_snapshot_id LIKE ?
        ORDER BY data_state='VERIFIED' DESC,as_of_utc DESC,version DESC LIMIT 1""",
                          (*scope, prefix + "%")).fetchone()
    proof = purchase.get("buy_cash")
    rows, _ = cash._cash_rows(db, scope, _TIME_LIMIT)
    received = db.execute("""SELECT received_at_utc FROM portfolio_event
        WHERE client_id=? AND event_id=?""", (client, event)).fetchone()[0]
    reason = "MENU11_BUY_CASH_EVIDENCE_REQUIRED"
    if proof is not None:
        db.execute("SAVEPOINT menu11_buy_cash_proof")
        try:
            identity, changed = _apply_proof(db, proof, scope, ref, when, prefix, rows, cash,
                                             max(checked_at, received))
        except (sqlite3.IntegrityError, ValueError) as exc:
            db.execute("ROLLBACK TO menu11_buy_cash_proof")
            reason = str(exc)
        else:
            return _output(db, identity, cash, changed=changed)
        finally:
            db.execute("RELEASE menu11_buy_cash_proof")
    if existing:
        return _output(db, existing[0], cash, reason=reason)
    identity = prefix + "REVIEW"
    cash._append_cash(db, scope, identity, when, max(when, received), ref, None, None)
    return _output(db, identity, cash, changed=True, reason=reason)
