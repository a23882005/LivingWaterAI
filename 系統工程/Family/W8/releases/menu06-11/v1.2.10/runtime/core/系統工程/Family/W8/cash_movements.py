"""Menu 06 actual cash movements in the household's advice ledger.

The authenticated Drive writer supplies its working SQLite copy and the trusted
cutoff. The movement receipt and any W1 cash/funding changes commit together.
"""
from datetime import datetime
from decimal import Decimal, DecimalException, localcontext
import re
from sqlite3 import IntegrityError
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_spec = spec_from_file_location("family_cash_observation", Path(__file__).with_name("cash_observation.py"))
_observation = module_from_spec(_spec)
_spec.loader.exec_module(_observation)
RESOLVES, RESOLVES_MANY, clock = _observation.RESOLVES, _observation.RESOLVES_MANY, _observation.clock
dated_cash_rows, _id = _observation.dated_cash_rows, _observation.identity

_TIME = "%Y-%m-%dT%H:%M:%SZ"
_MAX_MINOR = 9_000_000_000_000_000_000
_SCOPE = "client_id=? AND account_key=? AND currency_code=?"
_RECEIPT_SELECT = """SELECT direction, amount_minor, occurred_at_utc, planned_reference,
    funding_source_id, balance_state, cash_snapshot_id, available_minor
    FROM family_cash_movement WHERE movement_id=? AND client_id=?"""
_RECEIPT_TABLE = """CREATE TABLE IF NOT EXISTS family_cash_movement (
    movement_id TEXT PRIMARY KEY, client_id TEXT NOT NULL,
    account_key TEXT NOT NULL, currency_code TEXT NOT NULL, source_reference TEXT NOT NULL,
    direction TEXT NOT NULL CHECK(direction IN ('DEPOSIT','WITHDRAWAL')),
    amount_minor INTEGER NOT NULL CHECK(amount_minor > 0), occurred_at_utc TEXT NOT NULL,
    planned_reference TEXT, funding_source_id TEXT,
    balance_state TEXT NOT NULL CHECK(balance_state IN ('APPLIED','ALREADY_REFLECTED','NEEDS_REVIEW')),
    cash_snapshot_id TEXT, available_minor INTEGER, recorded_at_utc TEXT NOT NULL,
    UNIQUE(client_id,account_key,currency_code,source_reference),
    FOREIGN KEY(client_id,account_key,currency_code)
        REFERENCES cash_account_scope(client_id,account_key,currency_code),
    FOREIGN KEY(client_id,funding_source_id) REFERENCES funding_source(client_id,source_id),
    FOREIGN KEY(cash_snapshot_id) REFERENCES cash_balance_snapshot(cash_snapshot_id))"""
_CASH_SELECT = """SELECT s.*,v.available_state,v.available_minor
    FROM cash_available_view v JOIN cash_balance_snapshot s ON s.cash_snapshot_id=v.cash_snapshot_id
    WHERE s.client_id=? AND s.account_key=? AND s.currency_code=?
    AND s.as_of_utc<=? AND (s.reconciled_at_utc IS NULL OR s.reconciled_at_utc<=?)
    ORDER BY s.version,s.cash_snapshot_id"""
_CASH_FIELDS = ("version", "available_state", "available_minor", "normalized_settled_minor",
                "pending_receivable_minor", "pending_payable_minor", "reserved_minor",
                "source_reference", "nonoverlap_evidence", "reconciled_at_utc")
_FUNDING_SELECT = """SELECT source_id,source_kind,source_state,amount_minor,source_reference,
    as_of_utc,evidence_state FROM funding_source WHERE """ + _SCOPE
_INVESTMENT_TOTAL = """CREATE TABLE IF NOT EXISTS family_domestic_investment_total (
    client_id TEXT NOT NULL, account_key TEXT NOT NULL, currency_code TEXT NOT NULL,
    effective_at_utc TEXT NOT NULL, received_at_utc TEXT NOT NULL,
    total_minor INTEGER NOT NULL CHECK(typeof(total_minor)='integer' AND total_minor>=0),
    source_reference TEXT NOT NULL, increase_confirmed INTEGER NOT NULL CHECK(increase_confirmed IN (0,1)),
    PRIMARY KEY(client_id,account_key,currency_code,effective_at_utc),
    UNIQUE(client_id,account_key,currency_code,source_reference),
    FOREIGN KEY(client_id,account_key,currency_code)
        REFERENCES cash_account_scope(client_id,account_key,currency_code))"""
_INVESTMENT_ROW = """SELECT total_minor,source_reference,received_at_utc,increase_confirmed
    FROM family_domestic_investment_total WHERE """ + _SCOPE + " AND effective_at_utc=?"
_INVESTMENT_CONFIRMATION_TABLE = "family_domestic_investment_confirmation"
_INVESTMENT_CONFIRMATION = f"""CREATE TABLE IF NOT EXISTS {_INVESTMENT_CONFIRMATION_TABLE} (
    client_id TEXT NOT NULL, account_key TEXT NOT NULL, currency_code TEXT NOT NULL,
    effective_at_utc TEXT NOT NULL, confirmed_at_utc TEXT NOT NULL,
    cash_snapshot_id TEXT NOT NULL REFERENCES cash_balance_snapshot(cash_snapshot_id),
    usable_minor INTEGER NOT NULL CHECK(usable_minor>0),
    PRIMARY KEY(client_id,account_key,currency_code,effective_at_utc),
    FOREIGN KEY(client_id,account_key,currency_code,effective_at_utc)
        REFERENCES family_domestic_investment_total(client_id,account_key,currency_code,effective_at_utc))"""
_INVESTMENT_CONFIRMATION_ROW = f"""SELECT confirmed_at_utc,cash_snapshot_id,usable_minor
    FROM {_INVESTMENT_CONFIRMATION_TABLE} WHERE """ + _SCOPE + " AND effective_at_utc=?"


class _NeedsReview(ValueError):
    pass


def _text(value, field, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise _NeedsReview("INVALID_" + field)
    return value.strip()


def _time(value):
    value = _text(value, "MOVEMENT_TIME", 20)
    try:
        valid = len(value) == 20 and datetime.strptime(value, _TIME).strftime(_TIME) == value
    except ValueError:
        valid = False
    if not valid:
        raise _NeedsReview("INVALID_MOVEMENT_TIME")
    return value


def _minor(value, digits):
    raw = str(value)
    if isinstance(value, bool) or len(raw) > 64:
        raise _NeedsReview("INVALID_CASH_AMOUNT")
    try:
        with localcontext() as ctx:
            ctx.prec = 80
            units = Decimal(raw).scaleb(digits)
            if not units.is_finite() or units != units.to_integral_value() or abs(units) > _MAX_MINOR:
                raise _NeedsReview("INVALID_CASH_AMOUNT")
            return int(units)
    except DecimalException:
        raise _NeedsReview("INVALID_CASH_AMOUNT") from None


def _cash_rows(db, scope, cutoff):
    params = (*scope, cutoff, cutoff)
    cursor = db.execute(_CASH_SELECT, params)
    raw = [tuple(row) for row in cursor.fetchall()]
    names = [column[0] for column in cursor.description]
    rows = [dict(zip(names, row)) for row in raw]
    _observation.restore_buy_clocks(db, rows)
    return rows, (_CASH_SELECT, params, raw)


def _latest_cash(rows, cutoff, *, exclude=None, observation_only=False):
    candidates = [(stamp, row) for stamp, row in dated_cash_rows(
        rows, clock(cutoff), include_blocked=observation_only, ignore_review=exclude)
        if row["cash_snapshot_id"] != exclude
        and (not observation_only or not _observation.review_marker(row))]
    if not candidates:
        return None
    stamp, row = max(candidates, key=lambda pair: (pair[0], pair[1]["version"], pair[1]["cash_snapshot_id"]))
    return (row["cash_snapshot_id"], stamp.strftime(_TIME), *(row[field] for field in _CASH_FIELDS))


def _investment_bank(db, scope, cutoff):
    rows, _ = _cash_rows(db, scope, cutoff)
    latest = _latest_cash(rows, cutoff)
    return dict(zip(("cash_snapshot_id", "as_of_utc", *_CASH_FIELDS), latest)) if latest else None


def _late_investment_confirmation(db, scope, current, earlier, bank, cutoff):
    """Qualify a formerly pending total once, without revising the original row."""
    params = (*scope, current["effective_at_utc"])
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?",
                  (_INVESTMENT_CONFIRMATION_TABLE,)).fetchone():
        saved = db.execute(_INVESTMENT_CONFIRMATION_ROW, params).fetchone()
        if saved is not None:
            return (params, saved, False) if saved[0] <= cutoff else None
    if current["increase_confirmed"] or cutoff <= current["received_at_utc"]:
        return None
    usable = _observation.investment_availability(current, bank)["usable_investment_minor"]
    previous = _observation.investment_availability(earlier, bank)
    previous_usable = previous["usable_investment_minor"] if previous else 0
    if usable is None or usable <= previous_usable:
        return None
    original_bank = _investment_bank(db, scope, current["received_at_utc"])
    if _observation.investment_availability(current, original_bank)["usable_investment_minor"] is not None:
        return None
    saved = (cutoff, bank["cash_snapshot_id"], usable)
    db.execute(_INVESTMENT_CONFIRMATION)
    db.execute(f"INSERT INTO {_INVESTMENT_CONFIRMATION_TABLE} VALUES (?,?,?,?,?,?,?)",
               (*params, *saved))
    return params, saved, True


def store_domestic_investment_total(db, client, record):
    """Store a member's bank investment total without asserting a cash balance."""
    if [row[0] for row in db.execute("SELECT client_id FROM family_member_identity")] != [client]:
        raise PermissionError("FAMILY_IDENTITY_MISMATCH")
    result = {"operation": "domestic_investment_total", "trade_authorization": "NONE"}
    try:
        account = _text(record.get("account_key"), "ACCOUNT_KEY", 80)
        currency = _text(record.get("currency"), "CURRENCY", 3)
        reference = _text(record.get("source_reference"), "INVESTMENT_TOTAL_SOURCE_REFERENCE", 240)
        effective, received = _time(record.get("as_of_utc")), _time(record.get("evaluation_at_utc"))
        if effective > received:
            raise _NeedsReview("INVESTMENT_TOTAL_IS_IN_FUTURE")
        scope = (client, account, currency)
        registered = db.execute("""SELECT r.minor_digits FROM cash_account_scope s JOIN currency_registry r
            USING(currency_code) WHERE s.client_id=? AND s.account_key=? AND s.currency_code=?
            AND s.account_currency_state IN ('MATCHED','ADDITIONAL_CURRENCY_VERIFIED')""", scope).fetchone()
        if not registered:
            raise _NeedsReview("CASH_ACCOUNT_SCOPE_NOT_CONFIRMED")
        amount = _minor(record.get("investment_total"), registered[0])
        if amount < 0:
            raise _NeedsReview("INVESTMENT_TOTAL_NEGATIVE")
        rows = _observation.investment_total_rows(db, client)
        prior = _observation.latest_investment_total(rows, scope, clock(received))
        by_reference = next((row for row in rows if _observation._scope(row) == scope
                             and row["source_reference"] == reference), None)
        if by_reference and (by_reference["effective_at_utc"], by_reference["total_minor"]) != (effective, amount):
            raise _NeedsReview("INVESTMENT_TOTAL_REFERENCE_CONFLICT")
        existing = next((row for row in rows if _observation._scope(row) == scope
                         and row["effective_at_utc"] == effective), None)
        if existing and (existing["total_minor"] != amount or existing["received_at_utc"] > received):
            raise _NeedsReview("INVESTMENT_TOTAL_TIME_CONFLICT")
        bank = _investment_bank(db, scope, received)
        confirmation = None
        if prior and prior["total_minor"] == amount and (existing or effective >= prior["effective_at_utc"]):
            # The v1.2.2 writer could save same-amount reentries as newer totals
            # while leaving the original pending. Keep their first total ID.
            older = sorted((row for row in rows if _observation._scope(row) == scope
                            and row["effective_at_utc"] < prior["effective_at_utc"]
                            and row["received_at_utc"] <= received),
                           key=lambda row: row["effective_at_utc"], reverse=True)
            original, previous = prior, None
            for row in older:
                if row["total_minor"] != amount:
                    previous = row
                    break
                original = row
            if effective >= original["effective_at_utc"]:
                confirmation = _late_investment_confirmation(db, scope, original, previous, bank, received)
                if confirmation:
                    existing = original
                    effective = original["effective_at_utc"]
        active = existing or {"total_minor": amount, "source_reference": reference,
                              "effective_at_utc": effective, "received_at_utc": received}
        is_current = confirmation is not None or prior is None or prior["effective_at_utc"] <= effective
        availability = _observation.investment_availability(active if is_current else prior, bank)
        old_amount = _observation.investment_availability(prior, bank)
        usable = availability["usable_investment_minor"]
        previous_usable = old_amount["usable_investment_minor"] if old_amount else 0
        increased = (is_current and usable is not None and previous_usable is not None
                     and usable > previous_usable)
        if not existing:
            db.execute(_INVESTMENT_TOTAL)
            db.execute("INSERT INTO family_domestic_investment_total VALUES (?,?,?,?,?,?,?,?)",
                       (*scope, effective, received, amount, reference, int(increased)))
        params = (*scope, effective)
        saved = [tuple(row) for row in db.execute(_INVESTMENT_ROW, params)]
        checks = [(_INVESTMENT_ROW, params, saved)]
        if confirmation:
            proof_params, proof, proof_written = confirmation
            checks.append((_INVESTMENT_CONFIRMATION_ROW, proof_params, [proof]))
            result.update(confirmed_at_utc=proof[0], confirmation_cash_snapshot_id=proof[1],
                          confirmed_usable_investment_minor=proof[2], confirmation_written=proof_written)
        return {**result, **availability, "status": "INVESTMENT_TOTAL_ALREADY_RECORDED" if existing else "STORED",
                "is_current": is_current, "increase_confirmed": is_current and bool(confirmation or saved[0][3]),
                "total_id": _id("MENU06-INVESTMENT-TOTAL", *scope, effective),
                "account_key": account, "currency": currency, "currency_minor_digits": registered[0],
                "source_reference": saved[0][1], "recorded_total_minor": amount,
                "readback_checks": checks}
    except _NeedsReview as exc:
        return {**result, "status": "INVESTMENT_TOTAL_NEEDS_REVIEW", "reason": str(exc)}


def _separate_cash_observations(db):
    # Pending intake markers and a verified broker balance can share a second.
    # A separately reverified legacy buy also compares at its proven clock.
    definition = db.execute("SELECT sql FROM sqlite_schema WHERE type='view' AND name='cash_available_view'").fetchone()
    if not definition:
        raise _NeedsReview("CASH_AVAILABILITY_VIEW_REQUIRED")
    ddl = definition[0]
    previous = " AND NOT (x.data_state='NEEDS_REVIEW' AND x.cash_snapshot_id LIKE 'MENU06-CASH-REVIEW-%')"
    guard = (" AND NOT (x.data_state='NEEDS_REVIEW' AND (x.cash_snapshot_id LIKE 'MENU06-CASH-REVIEW-%'"
             " OR x.cash_snapshot_id GLOB 'MENU11-BUY-*-REVIEW'))")
    if guard in ddl:
        return
    def observed(alias):
        return (f"COALESCE((SELECT c.observed_at_utc FROM {_observation.BUY_CLOCK_TABLE} c "
                f"WHERE c.cash_snapshot_id={alias}.cash_snapshot_id), {alias}.as_of_utc)")
    revised, count = re.subn(r"\bx\.as_of_utc\s*=\s*s\.as_of_utc\b",
                             lambda _: f"({observed('x')})=({observed('s')})" + guard,
                             ddl.replace(previous, ""))
    if count != 2:
        raise _NeedsReview("CASH_REVIEW_MARKER_VIEW_UNRECOGNIZED")
    db.execute(f"""CREATE TABLE IF NOT EXISTS {_observation.BUY_CLOCK_TABLE} (
        cash_snapshot_id TEXT PRIMARY KEY REFERENCES cash_balance_snapshot(cash_snapshot_id),
        observed_at_utc TEXT NOT NULL CHECK(length(observed_at_utc)=20 AND
            strftime('%Y-%m-%dT%H:%M:%SZ',observed_at_utc)=observed_at_utc))""")
    db.execute("DROP VIEW cash_available_view")
    db.execute(revised)


def _append_cash(db, scope, identity, at, cutoff, source_reference, amounts, evidence, *,
                 resolution=None, same_observation=None):
    """Write the native W1 cash row and its cash_available_view qualification."""
    gross, incoming, payable, reserved = amounts if amounts is not None else (None,) * 4
    version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM cash_balance_snapshot WHERE " + _SCOPE,
                         scope).fetchone()[0]
    basis = "GROSS_BEFORE_PAYABLE" if amounts is not None else "UNKNOWN"
    state = "VERIFIED" if amounts is not None else "NEEDS_REVIEW"
    reported, netting = gross, None
    if amounts is not None:
        _separate_cash_observations(db)
    if same_observation is not None:
        reported = same_observation["reported_cash_minor"]
        basis = same_observation["reported_cash_basis"]
        netting = same_observation["payable_netting_evidence"]
    db.execute("""INSERT INTO cash_balance_snapshot(
        cash_snapshot_id,client_id,account_key,currency_code,as_of_utc,version,source_snapshot_id,
        reported_cash_minor,reported_cash_basis,normalized_settled_minor,pending_receivable_minor,
        pending_payable_minor,reserved_minor,payable_netting_evidence,nonoverlap_evidence,data_state,
        source_kind,source_reference,reconciled_at_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'OWNER_VERIFIED',?,?)""",
               (identity, *scope, at, version, resolution or identity,
                reported, basis, gross, incoming, payable,
                reserved, netting, evidence, state, source_reference, cutoff))
    if amounts is not None:
        available = db.execute("SELECT available_state,available_minor FROM cash_available_view "
                               "WHERE cash_snapshot_id=?", (identity,)).fetchone()
        if available is None or available[0] not in {"VERIFIED", "NEGATIVE_BALANCE_REVIEW"}:
            raise _NeedsReview("CONFLICTING_CASH_AT_SAME_TIME")
        # Keep the existing planning bridge consistent with the W1 cash view.
        if available[0] == "VERIFIED":
            db.execute("""INSERT INTO funding_evaluation(client_id,evaluation_id,account_key,currency_code,
                cash_snapshot_id,cash_as_of_utc,evaluation_state,created_at_utc)
                VALUES (?,?,?,?,?,?,'VERIFIED',?)""",
                       (scope[0], _id("MENU06-EVALUATION", identity), *scope[1:], identity, at, cutoff))
            return available[1]
    return None


def _link_after_snapshot(db, scope, movement, rows, snapshot_id, occurred, cutoff):
    # Scoped rows were already cut at this run's clock. Inspect evidence even
    # when a different withdrawal still prevents using that account's cash.
    receipt = db.execute("SELECT recorded_at_utc FROM family_cash_movement WHERE movement_id=?",
                         (movement,)).fetchone()
    if receipt is not None and receipt[0] > cutoff:
        raise _NeedsReview("CASH_SNAPSHOT_TIME_MISMATCH")
    candidate = next(((stamp, row) for stamp, row in dated_cash_rows(rows, clock(cutoff), include_blocked=True)
                      if row["cash_snapshot_id"] == snapshot_id), None)
    if candidate is None:
        raise _NeedsReview("VERIFIED_CASH_SNAPSHOT_UNAVAILABLE")
    observed, statement = candidate
    if statement["available_state"] != "VERIFIED" or not statement.get("source_reference"):
        raise _NeedsReview("VERIFIED_CASH_SNAPSHOT_REQUIRED")
    reconciled = _time(statement["reconciled_at_utc"])
    if not clock(occurred) <= observed <= clock(reconciled) <= clock(cutoff):
        raise _NeedsReview("CASH_SNAPSHOT_TIME_MISMATCH")
    marker = _id("MENU06-CASH-REVIEW", movement)
    if not any(row["cash_snapshot_id"] == marker for row in rows):
        return "ALREADY_REFLECTED", snapshot_id, statement["available_minor"]
    amounts = tuple(statement[key] for key in _CASH_FIELDS[3:7])
    link = _id("MENU06-CASH-LINK", movement, snapshot_id)
    evidence = f"Confirmed movement {movement} included in verified statement {snapshot_id}"
    available = _append_cash(db, scope, link, observed.strftime(_TIME), cutoff,
                             statement["source_reference"], amounts, evidence,
                             resolution=RESOLVES + marker, same_observation=statement)
    return "ALREADY_REFLECTED", link, available


def _cash_proof(db, scope, movement, record, at, cutoff, amount, digits, rows):
    snapshot_id = record.get("verified_cash_snapshot_id")
    relation = record.get("snapshot_relation")
    post = record.get("verified_post_balance")
    ref = record["source_reference"].strip()
    if post is not None:
        if snapshot_id is not None or relation is not None or not isinstance(post, dict):
            raise _NeedsReview("CONFLICTING_CASH_PROOF")
        if post.get("client_id", scope[0]) != scope[0]:
            raise _NeedsReview("POST_BALANCE_SCOPE_MISMATCH")
        if (post.get("account_key"), post.get("currency"), post.get("includes_movement_reference")) != (*scope[1:], ref):
            raise _NeedsReview("POST_BALANCE_SCOPE_MISMATCH")
        measured_at = _time(post.get("as_of_utc"))
        marker_id = _id("MENU06-CASH-REVIEW", movement)
        current = db.execute("SELECT recorded_at_utc FROM family_cash_movement WHERE movement_id=?",
                             (movement,)).fetchone()
        if current and current[0] > cutoff:
            raise _NeedsReview("POST_BALANCE_MOVEMENT_NOT_COVERED")
        review_ids = {row["cash_snapshot_id"] for row in rows}
        resolves = {marker_id} & review_ids
        other_movements = []
        references = post.get("includes_movement_references", [])
        if not isinstance(references, list) or len(references) > 64:
            raise _NeedsReview("INVALID_POST_BALANCE_MOVEMENT_REFERENCES")
        for reference in set(_text(value, "MOVEMENT_SOURCE_REFERENCE", 240) for value in references) - {ref}:
            other_id = _id("MENU06-MOVEMENT", *scope, reference)
            covered = db.execute("""SELECT direction,occurred_at_utc,balance_state
                FROM family_cash_movement WHERE movement_id=? AND client_id=? AND account_key=? AND currency_code=? AND recorded_at_utc<=?""",
                                 (other_id, *scope, cutoff)).fetchone()
            if covered is None or covered[0] != "WITHDRAWAL" or covered[1] > measured_at:
                raise _NeedsReview("POST_BALANCE_MOVEMENT_NOT_COVERED")
            other_marker = _id("MENU06-CASH-REVIEW", other_id)
            if other_marker in review_ids and covered[2] == "NEEDS_REVIEW":
                resolves.add(other_marker)
            if covered[2] == "NEEDS_REVIEW":
                other_movements.append(other_id)
        previous = _latest_cash(rows, cutoff, observation_only=True)
        if not at <= measured_at <= cutoff or previous and measured_at < previous[1]:
            raise _NeedsReview("POST_BALANCE_TIME_MISMATCH")
        evidence = _text(post.get("nonoverlap_evidence"), "NONOVERLAP_EVIDENCE", 240)
        proof_ref = _text(post.get("source_reference"), "BALANCE_SOURCE_REFERENCE", 240)
        amounts = tuple(_minor(post.get(key), digits) for key in
                        ("settled_cash_before_payable", "pending_receivable", "pending_payable", "reserved"))
        if any(units < 0 for units in amounts[1:]):
            raise _NeedsReview("INVALID_CASH_OBLIGATIONS")
        # A repeated observation should reuse the immutable W1 row, including
        # the case where two proven cash movements appear on one statement.
        if previous and previous[1] == measured_at and previous[3] == "VERIFIED":
            if tuple(previous[5:9]) != amounts:
                raise _NeedsReview("CONFLICTING_CASH_AT_SAME_TIME")
            if not resolves and not other_movements:
                return "ALREADY_REFLECTED", previous[0], previous[4]
        cash_id = _id("MENU06-CASH-OBSERVED", movement, proof_ref, measured_at)
        if len(resolves) == 1:
            resolution = RESOLVES + next(iter(resolves))
        elif resolves:
            packed = ",".join(sorted(marker.rsplit("-", 1)[1] for marker in resolves))
            resolution = RESOLVES_MANY + packed
            if len(resolution) > 240:
                resolution = _observation.group_id(scope, cash_id, resolves)
        else:
            resolution = None
        available = _append_cash(db, scope, cash_id, measured_at, cutoff, proof_ref, amounts, evidence,
                                 resolution=resolution)
        if available is None:
            if resolution and resolution.startswith(_observation.GROUP):
                raise _NeedsReview("POST_BALANCE_GROUP_UNAVAILABLE")
            return "NEEDS_REVIEW", cash_id, None
        if resolution and resolution.startswith(_observation.GROUP):
            db.execute("""CREATE TABLE IF NOT EXISTS family_cash_proof_link (
                cash_snapshot_id TEXT NOT NULL REFERENCES cash_balance_snapshot(cash_snapshot_id),
                marker_id TEXT NOT NULL REFERENCES cash_balance_snapshot(cash_snapshot_id),
                PRIMARY KEY(cash_snapshot_id,marker_id))""")
            db.executemany("INSERT INTO family_cash_proof_link VALUES (?,?)",
                           [(cash_id, marker) for marker in sorted(resolves)])
        db.executemany("""UPDATE family_cash_movement
            SET balance_state='ALREADY_REFLECTED',cash_snapshot_id=?,available_minor=?
            WHERE movement_id=? AND client_id=?""",
            [(cash_id, available, other_id, scope[0]) for other_id in other_movements])
        return "ALREADY_REFLECTED", cash_id, available

    # Review whether a statement qualifies independently of whether this
    # account currently has other pending movements or fills.
    latest = _latest_cash(rows, cutoff, observation_only=True)
    if snapshot_id is None and relation is None and latest and latest[9] == ref and latest[1] >= at:
        # A verified W1 row already bearing this exact movement reference is
        # positive linkage. A timestamp alone is not proof of inclusion.
        snapshot_id, relation = latest[0], "AFTER"
    if snapshot_id is None and relation is None:
        return "NEEDS_REVIEW", None, None
    snapshot_id = _text(snapshot_id, "VERIFIED_CASH_SNAPSHOT_ID", 120)
    if relation not in ("BEFORE", "AFTER"):
        raise _NeedsReview("CASH_SNAPSHOT_RELATION_REQUIRED")
    if relation == "AFTER":
        # Explicit AFTER is the confirmed inclusion assertion for this exact
        # receipt and statement. The implicit path above requires the exact ref.
        return _link_after_snapshot(db, scope, movement, rows, snapshot_id, at, cutoff)
    if latest is None or latest[0] != snapshot_id or latest[3] != "VERIFIED":
        raise _NeedsReview("LATEST_VERIFIED_CASH_REQUIRED")
    if latest[1] >= at:
        raise _NeedsReview("CASH_SNAPSHOT_TIME_MISMATCH")
    if latest[9] == ref:
        raise _NeedsReview("CASH_SNAPSHOT_ALREADY_REFERENCES_MOVEMENT")
    gross = latest[5] + (amount if record["direction"] == "DEPOSIT" else -amount)
    if not -_MAX_MINOR <= gross <= _MAX_MINOR:
        raise _NeedsReview("CASH_AMOUNT_OUT_OF_RANGE")
    amounts = (gross, *latest[6:9])
    derived = _id("MENU06-CASH-APPLIED", movement, snapshot_id)
    evidence = f"Verified opening cash {snapshot_id}; obligations preserved; actual movement {movement}"
    marker = _id(_observation.REVIEW, movement)
    resolution = RESOLVES + marker if any(row["cash_snapshot_id"] == marker for row in rows) else None
    available = _append_cash(db, scope, derived, at, cutoff, ref, amounts, evidence, resolution=resolution)
    if available is None:
        return "NEEDS_REVIEW", derived, None
    return "APPLIED", derived, available


def _funding(db, scope, movement, record, amount, at, cutoff, ref, planned):
    if record["direction"] == "WITHDRAWAL":
        if planned is not None:
            raise _NeedsReview("WITHDRAWAL_HAS_NO_DEPOSIT_PLAN")
        return None, None
    rows = db.execute(_FUNDING_SELECT + " AND source_reference=? AND source_kind<>'PLANNED_CONTRIBUTION'",
                      (*scope, ref)).fetchall()
    if len(rows) > 1:
        raise _NeedsReview("DEPOSIT_SOURCE_CONFLICT")
    if not rows:
        source_id = _id("MENU06-DEPOSIT", movement)
        db.execute("""INSERT INTO funding_source(client_id,source_id,source_kind,source_state,
            account_key,currency_code,amount_minor,source_reference,as_of_utc,evidence_state,created_at_utc)
            VALUES (?,?,'CASH_DEPOSIT','CONFIRMED_IN_ACCOUNT',?,?,?,?,?,'VERIFIED',?)""",
                   (scope[0], source_id, *scope[1:], amount, ref, at, cutoff))
        return source_id, None
    source_id, kind, state, known_amount, known_ref, known_at, evidence = rows[0]
    if (kind in {"CASH_DEPOSIT", "TRANSFER_IN"} and state == "CONFIRMED_IN_ACCOUNT"
            and evidence == "VERIFIED" and (known_amount, known_at, known_ref) == (amount, at, ref)):
        return source_id, None
    raise _NeedsReview("DEPOSIT_SOURCE_CONFLICT")


def _result(db, result, key, row, *, replay, reason=None):
    sql = """SELECT v.available_state,v.available_minor,s.as_of_utc,s.reconciled_at_utc,s.source_snapshot_id,
                   s.nonoverlap_evidence
        FROM cash_available_view v JOIN cash_balance_snapshot s USING (cash_snapshot_id)
        WHERE v.cash_snapshot_id=?"""
    checks = [(_RECEIPT_SELECT, key, [tuple(row)])]
    if row[4] is not None:
        funding_sql = """SELECT source_kind,source_state,account_key,currency_code,amount_minor,
            source_reference,as_of_utc,evidence_state FROM funding_source WHERE client_id=? AND source_id=?"""
        params = (key[1], row[4])
        checks.append((funding_sql, params, [tuple(r) for r in db.execute(funding_sql, params)]))
    if row[6] is not None:
        checks.append((sql, (row[6],), [tuple(r) for r in db.execute(sql, (row[6],))]))
        if checks[-1][2] and (checks[-1][2][0][4] or "").startswith(_observation.GROUP):
            links = "SELECT marker_id FROM family_cash_proof_link WHERE cash_snapshot_id=? ORDER BY marker_id"
            checks.append((links, (row[6],), [tuple(r) for r in db.execute(links, (row[6],))]))
    return {**result, "status": "CASH_MOVEMENT_ALREADY_RECORDED" if replay else "STORED",
            "balance_state": row[5], "cash_snapshot_id": row[6], "available_minor": row[7],
            "source_id": row[4], "planned_source_reference": row[3], "movement_recorded": True,
            "reason": reason, "readback_checks": checks}


def store_cash_movement(db, client, record, *, require_existing=False):
    """Record proven movement; a missing balance keeps cash pending verification.

    Upstream must only place a completed, sourced movement on this entry point.
    Verified cash proofs optionally link a current existing snapshot (explicit
    BEFORE/AFTER) or a scoped, complete post-movement balance observation.
    """
    if [r[0] for r in db.execute("SELECT client_id FROM family_member_identity")] != [client]:
        raise PermissionError("FAMILY_IDENTITY_MISMATCH")
    result = {"operation": "cash_movement", "trade_authorization": "NONE"}
    try:
        if not isinstance(record, dict) or record.get("direction") not in ("DEPOSIT", "WITHDRAWAL"):
            raise _NeedsReview("INVALID_CASH_MOVEMENT_DIRECTION")
        direction = record["direction"]
        account = _text(record.get("account_key"), "ACCOUNT_KEY", 80)
        currency = _text(record.get("currency"), "CURRENCY", 3)
        ref = _text(record.get("source_reference"), "MOVEMENT_SOURCE_REFERENCE", 240)
        at, cutoff = _time(record.get("as_of_utc")), _time(record.get("evaluation_at_utc"))
        if at > cutoff:
            raise _NeedsReview("ACTUAL_MOVEMENT_IS_IN_FUTURE")
        scope = (client, account, currency)
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise _NeedsReview("INVALID_CURRENCY")
        registered = db.execute("""SELECT r.minor_digits FROM cash_account_scope s JOIN currency_registry r
            ON r.currency_code=s.currency_code WHERE s.client_id=? AND s.account_key=? AND s.currency_code=?
            AND s.account_currency_state IN ('MATCHED','ADDITIONAL_CURRENCY_VERIFIED')""", scope).fetchone()
        if registered is None:
            raise _NeedsReview("CASH_ACCOUNT_SCOPE_NOT_CONFIRMED")
        digits = registered[0]
        amount = _minor(record.get("amount"), digits)
        if amount <= 0:
            raise _NeedsReview("ACTUAL_MOVEMENT_AMOUNT_NOT_POSITIVE")
        planned = record.get("planned_source_reference")
        if planned is not None:
            planned = _text(planned, "PLANNED_SOURCE_REFERENCE", 240)
        movement = _id("MENU06-MOVEMENT", *scope, ref)
        result.update(movement_id=movement, amount_minor=amount, currency=currency, account_key=account,
                      source_reference=ref, direction=direction)
        key = (movement, client)
        db.execute("SAVEPOINT menu06_cash_movement")
        try:
            if not require_existing:
                db.execute(_RECEIPT_TABLE)
            table_exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='family_cash_movement'")
            prior = db.execute(_RECEIPT_SELECT, key).fetchone() if table_exists.fetchone() else None
            if prior and (tuple(prior[:3]) != (direction, amount, at)
                          or planned is not None and prior[3] is not None and planned != prior[3]):
                raise _NeedsReview("MOVEMENT_REFERENCE_CONFLICT")
            if require_existing and prior is None:
                raise RuntimeError("CASH_MOVEMENT_RECEIPT_SOURCE_CHANGED")
            has_new_proof = any(record.get(k) is not None for k in ("verified_cash_snapshot_id", "verified_post_balance"))
            if prior and (require_existing or prior[5] != "NEEDS_REVIEW" or not has_new_proof):
                return _result(db, result, key, prior, replay=True)

            # Older versions could omit a second marker when one already existed.
            # Rebuild only from persisted pending withdrawal receipts at their
            # original intake times, so a later proof cannot change old rounds.
            pending = db.execute("""SELECT movement_id, source_reference, recorded_at_utc
                FROM family_cash_movement WHERE """ + _SCOPE + """
                AND direction='WITHDRAWAL' AND balance_state='NEEDS_REVIEW'
                AND cash_snapshot_id IS NULL AND recorded_at_utc<=?""", (*scope, cutoff)).fetchall()
            for pending_id, pending_ref, recorded in pending:
                marker = _id("MENU06-CASH-REVIEW", pending_id)
                _append_cash(db, scope, marker, recorded, recorded, pending_ref, None, None)
                db.execute("UPDATE family_cash_movement SET cash_snapshot_id=? WHERE movement_id=?",
                           (marker, pending_id))
                if pending_id == movement:
                    prior = db.execute(_RECEIPT_SELECT, key).fetchone()
            cash_rows, _ = _cash_rows(db, scope, cutoff)
            # Save the verified event even if the separate balance evidence is
            # absent or inconsistent. Roll back only that attempted cash proof.
            db.execute("SAVEPOINT menu06_cash_proof")
            reason = None
            try:
                cash = _cash_proof(db, scope, movement, record, at, cutoff, amount, digits, cash_rows)
            except _NeedsReview as exc:
                db.execute("ROLLBACK TO menu06_cash_proof")
                cash = ("NEEDS_REVIEW", None, None)
                reason = str(exc)
            finally:
                db.execute("RELEASE menu06_cash_proof")
            if prior and (cash[0] == "NEEDS_REVIEW" and not cash[1] or tuple(prior[5:8]) == cash):
                return _result(db, result, key, prior, replay=not pending, reason=reason)
            if not prior and cash[1] is None and direction == "WITHDRAWAL":
                # Until the current balance is reconciled, 04 must not reuse a
                # possibly stale pre-withdrawal amount as available to invest.
                marker = _id("MENU06-CASH-REVIEW", movement)
                _append_cash(db, scope, marker, cutoff, cutoff, ref, None, None)
                cash = ("NEEDS_REVIEW", marker, None)
            if prior is None:
                source_id, matched_plan = _funding(db, scope, movement, record, amount, at, cutoff, ref, planned)
                db.execute("""INSERT INTO family_cash_movement(movement_id,client_id,account_key,currency_code,
                    source_reference,direction,amount_minor,occurred_at_utc,planned_reference,funding_source_id,
                    balance_state,cash_snapshot_id,available_minor,recorded_at_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (movement, *scope, ref, direction, amount, at, matched_plan, source_id, *cash, cutoff))
            else:
                db.execute("""UPDATE family_cash_movement SET balance_state=?,cash_snapshot_id=?,available_minor=?
                    WHERE movement_id=? AND client_id=?""", (*cash, *key))
            return _result(db, result, key, db.execute(_RECEIPT_SELECT, key).fetchone(), replay=False, reason=reason)
        except (IntegrityError, _NeedsReview) as exc:
            db.execute("ROLLBACK TO menu06_cash_movement")
            raise _NeedsReview(str(exc) if isinstance(exc, _NeedsReview) else "NATIVE_CASH_RECORD_CONFLICT") from exc
        except BaseException:
            db.execute("ROLLBACK TO menu06_cash_movement")
            raise
        finally:
            db.execute("RELEASE menu06_cash_movement")
    except _NeedsReview as exc:
        return {**result, "status": "CASH_MOVEMENT_NEEDS_RECONCILIATION", "balance_state": "NEEDS_REVIEW",
                "movement_recorded": False, "reason": str(exc)}
