"""Select cash evidence by observation time after it was known to this run."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re

REVIEW = "MENU06-CASH-REVIEW"
OBSERVED = "MENU06-CASH-OBSERVED"
RESOLVES = "MENU06-RESOLVES:"
RESOLVES_MANY = "MENU06-LINKS:"
BUY_PROOF = re.compile(r"(MENU11-BUY-[0-9a-f]{32}-)[0-9a-f]{20}-[0-9a-f]{32}\Z")
BUY_REVIEW = re.compile(r"MENU11-BUY-[0-9a-f]{32}-REVIEW\Z")
BUY_PREFIX = "MENU11-BUY-"
BUY_CLOCK_TABLE = "family_buy_cash_clock"
INVESTMENT_TOTAL_TABLE = "family_domestic_investment_total"
TIME = "%Y-%m-%dT%H:%M:%SZ"


def identity(kind, *values):
    body = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return kind + "-" + sha256(body.encode()).hexdigest()


def buy_prefix(scope, event):
    return BUY_PREFIX + sha256(json.dumps([*scope, event]).encode()).hexdigest()[:32] + "-"


def clock(value):
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise ValueError("CASH_OBSERVATION_TIMEZONE_REQUIRED")
    return instant.astimezone(timezone.utc)


def _scope(row):
    return (row.get("client_id"), row["account_key"], row["currency_code"])


def latest_investment_total(rows, scope, cutoff):
    """Select the total known at cutoff, ordered by the member's effective time."""
    eligible = (row for row in rows if _scope(row) == scope
                and clock(row["effective_at_utc"]) <= cutoff
                and clock(row["received_at_utc"]) <= cutoff)
    return max(eligible, key=lambda row: row["effective_at_utc"], default=None)


def investment_total_rows(db, client):
    exists = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?",
                        (INVESTMENT_TOTAL_TABLE,)).fetchone()
    if not exists:
        return []
    cur = db.execute(f"SELECT * FROM {INVESTMENT_TOTAL_TABLE} WHERE client_id=?", (client,))
    names = [col[0] for col in cur.description]
    return [dict(zip(names, row)) for row in cur]


def investment_availability(total, cash):
    """Separate the member's intended total from verified account availability."""
    if total is None:
        return None
    available = cash["available_minor"] if cash and cash["available_state"] == "VERIFIED" else None
    intended = total["total_minor"]
    return {
        "investment_total_minor": intended,
        "account_available_minor": available,
        "usable_investment_minor": min(intended, available) if available is not None else None,
        "investment_shortfall_minor": max(0, intended - available) if available is not None else None,
        "investment_effective_at_utc": total["effective_at_utc"],
        "investment_source_reference": total["source_reference"],
    }


def review_marker(row):
    key = row["cash_snapshot_id"]
    return row.get("data_state") == "NEEDS_REVIEW" and (
        key.startswith(REVIEW + "-") or BUY_REVIEW.fullmatch(key) is not None)


def verified_buy_clocks(db):
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (BUY_CLOCK_TABLE,)).fetchone():
        return {}
    return dict(db.execute(f"SELECT cash_snapshot_id, observed_at_utc FROM {BUY_CLOCK_TABLE}"))


GROUP = "MENU06-GROUP-"


def group_id(scope, snapshot, markers):
    return identity("MENU06-GROUP", *scope, snapshot, sorted(markers))


def restore_groups(db, rows):
    groups = {row["cash_snapshot_id"]: row for row in rows
              if (row.get("source_snapshot_id") or "").startswith(GROUP)}
    if not groups or not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='family_cash_proof_link'").fetchone():
        return
    for snapshot, row in groups.items():
        scope = _scope(row)
        links = []
        for marker, movement, reference in db.execute("""
            SELECT l.marker_id,m.movement_id,m.source_reference
            FROM family_cash_proof_link l JOIN cash_balance_snapshot s ON s.cash_snapshot_id=l.marker_id
            JOIN family_cash_movement m ON m.source_reference=s.source_reference AND m.client_id=s.client_id
              AND m.account_key=s.account_key AND m.currency_code=s.currency_code
            WHERE l.cash_snapshot_id=? AND s.client_id=? AND s.account_key=? AND s.currency_code=?
              AND m.direction='WITHDRAWAL' AND m.balance_state='ALREADY_REFLECTED'
              AND m.cash_snapshot_id=l.cash_snapshot_id AND m.occurred_at_utc<=? AND m.recorded_at_utc<=?
            ORDER BY l.marker_id""", (snapshot, *scope, row["as_of_utc"], row["reconciled_at_utc"])):
            if identity("MENU06-MOVEMENT", *scope, reference) == movement and identity(REVIEW, movement) == marker:
                links.append(marker)
        if group_id(scope, snapshot, links) == row["source_snapshot_id"]:
            row["cash_proof_links"] = links


def restore_buy_clocks(db, rows):
    restore_groups(db, rows)
    verified = verified_buy_clocks(db)
    buy_rows = [row for row in rows if row["cash_snapshot_id"].startswith(BUY_PREFIX)]
    for row in buy_rows:
        key = row["cash_snapshot_id"]
        if key in verified:
            row["verified_observation_at_utc"] = verified[key]
    if not buy_rows or db.execute("""SELECT count(*) FROM sqlite_schema WHERE type='table'
        AND name IN ('portfolio_event','portfolio_event_change')""").fetchone()[0] != 2:
        return
    for client in {row["client_id"] for row in buy_rows}:
        # The immutable fill supplies the intake clock for older rows whose
        # review timestamps were based on the trade time instead.
        receipts = {buy_prefix((client, account, currency), event): received
                    for account, currency, event, received in db.execute("""
            SELECT e.account_key,c.currency_code,e.event_id,e.received_at_utc
            FROM portfolio_event e JOIN portfolio_event_change c USING (client_id,event_id)
            WHERE e.client_id=? AND e.event_kind='BUY' AND c.field_name='filled_price'""", (client,))}
        for row in buy_rows:
            if row["client_id"] != client:
                continue
            proof = BUY_PROOF.fullmatch(row["cash_snapshot_id"])
            key = proof[1] if proof else row["cash_snapshot_id"].removesuffix("REVIEW")
            if receipts.get(key):
                row["buy_received_at_utc"] = receipts[key]


def _historical_observation(row, markers):
    """Recognize only the old Menu 06 synthetic date, using its original IDs."""
    stored = row["as_of_utc"]
    if (row.get("source_kind") != "OWNER_VERIFIED"
            or not row["cash_snapshot_id"].startswith(OBSERVED + "-")
            or row.get("reconciled_at_utc") != stored):
        return stored, None
    evidence = row.get("nonoverlap_evidence") or ""
    match = re.match(r"Observed (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ); ", evidence)
    if match is None:
        return stored, None
    observed = match[1]
    for marker_id, marker in markers.items():
        if _scope(marker) != _scope(row) or not marker.get("source_reference"):
            continue
        movement = identity("MENU06-MOVEMENT", *_scope(marker), marker["source_reference"])
        if (identity(REVIEW, movement) == marker_id
                and identity(OBSERVED, movement, row.get("source_reference"), stored) == row["cash_snapshot_id"]
                and clock(observed) <= clock(marker["as_of_utc"])):
            return observed, marker_id
    return stored, None


def dated_cash_rows(rows, cutoff, *, include_blocked=False, ignore_review=None):
    """Return eligible original rows with their independent observation clocks."""
    eligible = [r for r in rows if r.get("as_of_utc") and clock(r["as_of_utc"]) <= cutoff
                and (not r.get("reconciled_at_utc") or clock(r["reconciled_at_utc"]) <= cutoff)
                and (not r.get("buy_received_at_utc") or clock(r["buy_received_at_utc"]) <= cutoff)]
    markers = {r["cash_snapshot_id"]: r for r in eligible if review_marker(r)}
    markers.pop(ignore_review, None)
    resolved = set()
    dated = []
    for row in eligible:
        observed, legacy_marker = _historical_observation(row, markers)
        token = row.get("source_snapshot_id") or ""
        buy = BUY_PROOF.fullmatch(token) if token == row["cash_snapshot_id"] else None
        if token.startswith(GROUP):
            links = row.get("cash_proof_links") or ()
            if not links or token != group_id(_scope(row), row["cash_snapshot_id"], links):
                continue
        elif token.startswith(RESOLVES_MANY):
            links = tuple(REVIEW + "-" + digest for digest in token[len(RESOLVES_MANY):].split(","))
        elif buy and row.get("source_kind") == "OWNER_VERIFIED":
            observed = row.get("verified_observation_at_utc") or observed
            links = (buy[1] + "REVIEW",)
        else:
            links = (token[len(RESOLVES):] if token.startswith(RESOLVES) else legacy_marker,)
        if (row.get("source_kind") == "OWNER_VERIFIED" and row.get("data_state") == "VERIFIED"
                and row.get("available_state", "VERIFIED") in {"VERIFIED", "NEGATIVE_BALANCE_REVIEW"}
                and row.get("reconciled_at_utc")):
            verified_at = clock(row["reconciled_at_utc"])
            resolved.update(link for link in links if link in markers
                            and _scope(markers[link]) == _scope(row)
                            and verified_at >= max(
                                clock(markers[link]["as_of_utc"]),
                                clock(markers[link].get("reconciled_at_utc") or markers[link]["as_of_utc"]),
                                clock(markers[link].get("buy_received_at_utc") or markers[link]["as_of_utc"])))
        dated.append((clock(observed), row))
    blocked_scopes = {_scope(markers[link]) for link in markers.keys() - resolved}
    return [(stamp, row) for stamp, row in dated
            if row["cash_snapshot_id"] not in resolved and
            (include_blocked or _scope(row) not in blocked_scopes
             or row.get("data_state") != "VERIFIED")]
