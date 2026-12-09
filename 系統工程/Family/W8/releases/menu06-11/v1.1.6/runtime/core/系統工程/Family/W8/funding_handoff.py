"""Open Menu 03 after a saved contribution and offer Menu 04 when 03 completes."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

MENU04_REMINDER = (
    "目標配置已確認。也請記得常回來做 04，"
    "04會依持倉、總經、行情、技術分析和可用資金調整下一批買入節奏。"
)


def _business_result(staged, operation):
    """Accept the staged result directly or the envelope returned by FamilyMenu."""
    if staged.get("status") in ("DB_WRITEBACK_REQUIRED", "DB_WRITEBACK_VERIFIED"):
        staged = staged["result"]
    if staged.get("operation") != operation or staged.get("status") != "STAGED_NOT_PERSISTED":
        raise ValueError("FAMILY_HANDOFF_WRONG_OPERATION")
    result = staged["business_result"]
    if result.get("status") != "STORED" or result.get("operation") != operation:
        raise ValueError("FAMILY_HANDOFF_WRITE_RESULT_REQUIRED")
    return result, staged["writeback_plan"]


def start_target_after_funding(writer, staged, remote_db, file_id, *, account_key,
                               build_target_menu, find_target_progress=None):
    """Verify the original receipt and resume or open this round's original 03.

    The 06 caller looks up progress in the original conversation and existing
    03 sources using the supplied round identity. Return its handoff_key and
    target_menu, or None after checking the round and finding no progress. A read error must
    propagate so it cannot be interpreted as permission to start a second 03.
    """
    envelope = staged
    if staged.get("status") in ("COMPLETED", "DB_WRITEBACK_REQUIRED", "DB_WRITEBACK_VERIFIED"):
        staged = staged["result"]
    replay = staged.get("status") == "FUNDING_ALREADY_RECORDED"
    if replay and staged.get("operation") == "new_funding":
        result = staged.get("business_result", {})
        if result.get("status") != "STORED" or result.get("operation") != "new_funding":
            raise ValueError("FAMILY_HANDOFF_RECEIPT_REQUIRED")
    else:
        result, plan = _business_result(envelope, "new_funding")

    receipt = staged.get("receipt_key") or {}
    binding = writer.binding
    if not receipt.get("request_id") or not receipt.get("fingerprint"):
        raise ValueError("FAMILY_HANDOFF_RECEIPT_REQUIRED")
    if (receipt.get("file_id"), receipt.get("client_id"), receipt.get("operation"),
        receipt["request_id"], staged.get("client_id"), file_id) != (
            binding.file_id, binding.client_id, "new_funding", staged.get("request_id"),
            binding.client_id, binding.file_id):
        raise PermissionError("FAMILY_HANDOFF_RECEIPT_SCOPE_MISMATCH")

    source_id, currency, minor = result["source_id"], result["currency"], result["amount_minor"]
    if type(minor) is not int or minor <= 0 or account_key != result["account_key"]:
        raise ValueError("FAMILY_HANDOFF_FUNDING_SCOPE_MISMATCH")
    encoded = json.dumps(result, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    checks = [
        ("""SELECT source_kind,source_state,amount_minor,source_reference,evidence_state
            FROM funding_source
            WHERE client_id=? AND source_id=? AND account_key=? AND currency_code=?""",
         (binding.client_id, source_id, account_key, currency),
         [("PLANNED_CONTRIBUTION", "PLANNED", minor, result["source_reference"], "VERIFIED")]),
        ("""SELECT fingerprint,result FROM _family_io_receipts
            WHERE subject=? AND request_id=?""",
         (f"account:{binding.account}", receipt["request_id"]), [(receipt["fingerprint"], encoded)]),
    ]
    if replay:
        writer.verify_existing_readback(remote_db, file_id, staged["source_sha256"], checks)
    else:
        writer.verify_readback(plan, remote_db, file_id, checks)

    funding = {"source_id": source_id, "account_key": account_key, "currency": currency,
               "amount_minor": minor, "amount": format(Decimal(minor) / 100, ".2f"),
               "status": "PLANNED"}
    identity = {key: receipt[key] for key in ("file_id", "client_id", "request_id", "fingerprint")}
    handoff_key = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    round_identity = {**identity, "handoff_key": handoff_key,
                      "source_reference": result["source_reference"], **funding}

    if replay and find_target_progress is None:
        raise ValueError("FAMILY_HANDOFF_TARGET_PROGRESS_LOOKUP_REQUIRED")
    progress = None if find_target_progress is None else find_target_progress(round_identity)
    if progress is not None:
        if progress.get("handoff_key") != handoff_key or not progress.get("target_menu"):
            raise ValueError("FAMILY_HANDOFF_TARGET_PROGRESS_SCOPE_MISMATCH")
        return {"status": "FUNDING_SAVED_TARGET_RESUMED", "funding": funding,
                "receipt_key": receipt, "handoff_key": handoff_key,
                "text": "已找到原資金收據，接續本輪原有的 03 目標配置。",
                "target_menu": progress["target_menu"]}

    return {"status": "FUNDING_SAVED_TARGET_OPENED", "funding": funding,
            "receipt_key": receipt, "handoff_key": handoff_key,
            "text": f"已記下 {currency} {funding['amount']} 的準備新增資金，接著做 03 目標配置。",
            "target_menu": build_target_menu(Path(remote_db)).select(3)}


def remind_deployment_after_target(writer, staged, remote_db, file_id, *, target_key, funding=None):
    """Offer 04 after direct Menu 03 or Menu 03 reached through Menu 06."""
    result, plan = _business_result(staged, "adjust_target")
    if result.get("weight_units") != 1_000_000:
        raise ValueError("FAMILY_HANDOFF_COMPLETE_TARGET_REQUIRED")
    version = result["version"]
    checks = [
        ("""SELECT lifecycle_state,completeness_state FROM final_target_version
            WHERE client_id=? AND target_key=? AND version_no=?""",
         (plan["client_id"], target_key, version), [("CONFIRMED", "COMPLETE")]),
        ("""SELECT COALESCE(sum(weight_units),0) FROM final_target_allocation
            WHERE client_id=? AND target_key=? AND version_no=? AND allocation_state='ACCEPTED'""",
         (plan["client_id"], target_key, version), [(1_000_000,)]),
    ]
    response = {"status": "TARGET_CONFIRMED", "target_version": version,
                "text": MENU04_REMINDER, "next_menu": "04", "action_label": "前往 04"}
    if funding is not None:
        checks.append(
            ("""SELECT amount_minor FROM funding_source WHERE client_id=? AND source_id=?
                AND account_key=? AND currency_code=? AND source_kind='PLANNED_CONTRIBUTION'""",
             (plan["client_id"], funding["source_id"], funding["account_key"], funding["currency"]),
             [(funding["amount_minor"],)]),
        )
        response["funding"] = funding
    writer.verify_readback(plan, remote_db, file_id, checks)
    return response
