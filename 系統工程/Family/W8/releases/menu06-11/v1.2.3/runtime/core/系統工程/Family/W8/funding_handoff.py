"""Open Menu 03 after a saved contribution and offer Menu 04 when 03 completes."""
from importlib.util import module_from_spec, spec_from_file_location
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
    """Redirect legacy preparatory buttons to the current Menu 06."""
    path = Path(__file__).with_name("menu06_11_entry.py")
    spec = spec_from_file_location("family_menu06_intake", path)
    entry = module_from_spec(spec)
    spec.loader.exec_module(entry)
    return dict(entry.RETIRED_REPLY)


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
