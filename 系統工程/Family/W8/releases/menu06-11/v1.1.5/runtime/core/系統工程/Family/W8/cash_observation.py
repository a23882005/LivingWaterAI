"""Select cash evidence by observation time after it was known to this run."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re

REVIEW = "MENU06-CASH-REVIEW"
OBSERVED = "MENU06-CASH-OBSERVED"
RESOLVES = "MENU06-RESOLVES:"
RESOLVES_MANY = "MENU06-LINKS:"
TIME = "%Y-%m-%dT%H:%M:%SZ"


def identity(kind, *values):
    body = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return kind + "-" + sha256(body.encode()).hexdigest()


def clock(value):
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise ValueError("CASH_OBSERVATION_TIMEZONE_REQUIRED")
    return instant.astimezone(timezone.utc)


def _scope(row):
    return (row.get("client_id"), row["account_key"], row["currency_code"])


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


def dated_cash_rows(rows, cutoff, *, include_blocked=False):
    """Return eligible original rows with their independent observation clocks."""
    eligible = [r for r in rows if r.get("as_of_utc") and clock(r["as_of_utc"]) <= cutoff
                and (not r.get("reconciled_at_utc") or clock(r["reconciled_at_utc"]) <= cutoff)]
    markers = {r["cash_snapshot_id"]: r for r in eligible
               if r["cash_snapshot_id"].startswith(REVIEW + "-") and r.get("data_state") == "NEEDS_REVIEW"}
    resolved = set()
    dated = []
    for row in eligible:
        observed, legacy_marker = _historical_observation(row, markers)
        token = row.get("source_snapshot_id") or ""
        if token.startswith(RESOLVES_MANY):
            links = tuple(REVIEW + "-" + digest for digest in token[len(RESOLVES_MANY):].split(","))
        else:
            links = (token[len(RESOLVES):] if token.startswith(RESOLVES) else legacy_marker,)
        if (row.get("source_kind") == "OWNER_VERIFIED" and row.get("data_state") == "VERIFIED"
                and row.get("reconciled_at_utc")):
            verified_at = clock(row["reconciled_at_utc"])
            resolved.update(link for link in links if link in markers
                            and _scope(markers[link]) == _scope(row)
                            and verified_at >= clock(markers[link]["as_of_utc"]))
        dated.append((clock(observed), row))
    blocked_scopes = {_scope(markers[link]) for link in markers.keys() - resolved}
    return [(stamp, row) for stamp, row in dated
            if row["cash_snapshot_id"] not in resolved and
            (include_blocked or _scope(row) not in blocked_scopes
             or row.get("data_state") != "VERIFIED")]
