"""Select the verified target at the authenticated menu 12 entry."""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sqlite3


TARGET_KEYS = {"JO": "LONG_TERM", "AR": "LONG_TERM", "MOU": "MAIN", "LI": "LONG_TERM"}


def _date(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("TARGET_DATE_REQUIRES_TIMEZONE")
    return result


def _confirmed_target(snapshot, target_key, as_of):
    tables = snapshot["tables"]
    eligible = [
        row for row in tables["final_target_version"]
        if row["target_key"] == target_key and row["lifecycle_state"] == "CONFIRMED"
        and _date(row["confirmed_at_utc"]) <= as_of
    ]
    if not eligible:
        return None

    latest = max(eligible, key=lambda row: row["version_no"])
    version = latest["version_no"]
    allocations = [
        row for row in tables["final_target_allocation"]
        if row["target_key"] == target_key and row["version_no"] == version
    ]
    available = {row["instrument_key"] for row in tables["portfolio_instrument"]}
    keys = {row["instrument_key"] for row in allocations}
    if (
        latest["completeness_state"] != "COMPLETE"
        or type(version) is not int
        or version < 1
        or not allocations
        or len(keys) != len(allocations)
        or not keys <= available
        or any(row["allocation_state"] != "ACCEPTED"
               or type(row["weight_units"]) is not int or row["weight_units"] <= 0
               for row in allocations)
        or sum(row["weight_units"] for row in allocations) != 1_000_000
    ):
        raise ValueError("CONFIRMED_TARGET_INVALID")
    return {
        "source": "SQLITE",
        "target_key": target_key,
        "version": version,
        "rows": len(allocations),
    }


def _document_target(source, client_id, as_of, load_module):
    root = Path(__file__).resolve().parent
    roles = load_module(root / "family03_target.py", "family12_approved_roles")
    reader = load_module(root / "approved_target_input.py", "family12_approved_input")
    pack = roles.approved_framework(source, client_id, reader.build_approved_target_view)
    payload = pack["target"]["payload"]
    if _date(payload["confirmation_evidence"]["confirmed_at"]) > as_of:
        raise ValueError("APPROVED_DOCUMENT_NOT_EFFECTIVE")
    lines = payload["draft"]["target_lines"]
    if sum(Decimal(str(row["weight"]["value"])) for row in lines) != 1:
        raise ValueError("APPROVED_DOCUMENT_WEIGHT_INVALID")
    kinds = {"現金": "CASH", "cash": "CASH", "CASH": "CASH", "債券ETF": "BOND"}
    role_bindings = [
        roles.engine_role(row["instrument_id"], row["ticker"],
                          kinds.get(row["asset_type"], row["asset_type"]))
        for row in lines
    ]
    if len({role["instrument_id"] for role in role_bindings}) != len(lines):
        raise ValueError("APPROVED_DOCUMENT_ROLE_COLLISION")
    return {
        "source": "DOCUMENT",
        "target_key": "LONG_TERM",
        "version": payload["draft"]["original_allocation_version"],
        "target_hash": pack["target"]["target_hash"],
        "rows": len(lines),
        "role_bindings": role_bindings,
    }


def entry_handler(entry, *, login_account, official_file_id, downloaded_file_id,
                  approved_target_source, load_module):
    """Bind to trusted source parameters. The chat payload cannot choose a file."""
    target_key = TARGET_KEYS[login_account]

    def review(payload):
        if payload:
            return {"status": "REVIEW_INPUT_NOT_SUPPORTED",
                    "text": "請先開啟選單 12。"}
        try:
            if not downloaded_file_id or downloaded_file_id != official_file_id:
                raise ValueError("DRIVE_FILE_ID_MISMATCH")
            snapshot = entry.current_snapshot()
            as_of = datetime.now(timezone.utc)
            selection = _confirmed_target(snapshot, target_key, as_of)
            if selection is None and login_account == "JO":
                if approved_target_source is None:
                    raise ValueError("APPROVED_DOCUMENT_SOURCE_REQUIRED")
                selection = _document_target(
                    approved_target_source, snapshot["client_id"], as_of, load_module
                )
        except (PermissionError, OSError, ValueError, TypeError, KeyError, AttributeError,
                RuntimeError, sqlite3.Error):
            return {"status": "REVIEW_SOURCE_PENDING", "text": "本戶資料來源待核對。"}
        if selection is None:
            return {"status": "INITIAL_03_REQUIRED",
                    "text": "請先用選單 03 建立並確認您的第一份全戶配置。",
                    "next_menu": 3}
        return {"status": "REVIEW_TARGET_READY", "target": selection}

    return review
