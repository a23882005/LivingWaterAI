"""Select confirmed ledger targets using the effective-time rule from menu 03."""
from datetime import datetime


def target_moment(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("TARGET_TIME_REQUIRES_TIMEZONE")
    return value


def active_target_versions(rows, evaluated_at, *, client_id=None, target_key=None):
    """Choose each purpose's effective revision before checking its allocations."""
    cutoff = target_moment(evaluated_at)
    by_key = {}
    seen = set()
    for row in rows:
        key = row.get("target_key")
        if (row.get("lifecycle_state") != "CONFIRMED"
                or (target_key is not None and key != target_key)
                or (client_id is not None and row.get("client_id", client_id) != client_id)):
            continue
        confirmed = target_moment(row.get("confirmed_at_utc") or row.get("created_at_utc"))
        effective = target_moment(row.get("effective_at_utc") or confirmed)
        if confirmed > cutoff or effective > cutoff:
            continue
        version = row.get("version_no")
        if not isinstance(key, str) or not key or type(version) is not int or version < 1:
            raise ValueError("CONFIRMED_TARGET_VERSION_INVALID")
        if (key, version) in seen:
            raise ValueError("CONFIRMED_TARGET_VERSION_AMBIGUOUS")
        seen.add((key, version))
        # A scheduled activation takes precedence over an immediate update at the same instant.
        rank = effective, effective > confirmed, confirmed, version
        if key not in by_key or rank > by_key[key][0]:
            by_key[key] = rank, row
    return {key: entry[1] for key, entry in by_key.items()}
