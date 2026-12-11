"""Menu 06 distinguishes a completed transfer from a bank investment total."""

from pathlib import Path

from importlib.util import module_from_spec as _display_module, spec_from_file_location as _display_spec


def _account_display():
    spec = _display_spec('family_account_display', Path(__file__).with_name('family_account_display.py'))
    module = _display_module(spec)
    spec.loader.exec_module(module)
    return module


DOMESTIC_TOTAL = "UPDATE_DOMESTIC_INVESTMENT_TOTAL"
DOMESTIC_BANK = "DOMESTIC_SETTLEMENT_BANK"
OVERSEAS_ACCOUNT = "OVERSEAS_SECURITIES"
MENU06_LABEL = "投資資金進出"
DOMESTIC_QUESTION = "你現在放在國內交割銀行內，準備拿來投資的錢，總共有多少？"
RETIRED_REPLY = {"status": "USE_CURRENT_MENU06",
                 "text": "請用「06｜投資資金進出」，登記已完成的入出金，或更新國內交割銀行目前的投資款總額。",
                 "trade_authorization": "NONE"}


def interface(entry, command, guide):
    """Use the member's original interface, with the current name on its 06 button."""
    result = entry.interface(command, guide)
    if command != "Menu":
        return result
    items = [dict(item, label=MENU06_LABEL) if item.get("number") == "06" else item
             for item in result["items"]]
    return {**result, "items": items}


def legacy_planned(record):
    return (record.get("deposit_type") == "PLANNED" or record.get("transfer_status") == "PLANNED"
            or record.get("direction") == "PLANNED"
            or record.get("already_posted") is False)


def menu06_intake(payload):
    record = payload.get("record", payload)
    if isinstance(record, dict) and legacy_planned(record):
        return dict(RETIRED_REPLY)
    if not isinstance(record, dict):
        raise ValueError("MENU06_STRUCTURED_INPUT_REQUIRED")
    direction = record.get("direction")
    channel = record.get("account_channel")
    if channel == DOMESTIC_BANK and direction != "WITHDRAWAL":
        if "record" in payload and "investment_total" in record:
            return None
        return {"status": "NEEDS_INPUT", "text": DOMESTIC_QUESTION}
    if direction in ("DEPOSIT", "WITHDRAWAL"):
        if record.get("transfer_status", "CONFIRMED") != "CONFIRMED":
            return {"status": "CASH_MOVEMENT_PENDING", "text": "轉帳完成後再登記這筆實際進出。"}
        labels = {"amount": "金額", "currency": "幣別", "account_key": "帳別", "as_of_utc": "完成時間"}
        missing = [label for key, label in labels.items() if record.get(key) in (None, "")]
        if missing:
            return {"status": "NEEDS_INPUT", "text": "請補充這筆實際異動的" + "、".join(missing) + "。"}
        if "record" in payload:
            return None
    if channel == OVERSEAS_ACCOUNT:
        return {"status": "NEEDS_INPUT", "text": "這筆是已完成入金，還是已完成出金？",
                "choices": ["已完成入金", "已完成出金"]}
    return {"status": "NEEDS_INPUT", "text": "這次是海外證券帳戶，還是國內交割銀行？",
            "choices": ["海外證券帳戶", "國內交割銀行"]}


def run(work, *, payload=None, display_scope=None, **options):
    if work.number not in (6, 11):
        raise ValueError("MENU06_11_ENTRY_SCOPE")
    work.require_login()
    if work.number == 6:
        response = menu06_intake(payload or {})
        if response is not None:
            return response
        record = payload["record"]
        if (record.get("account_channel") == DOMESTIC_BANK
                and record.get("direction") != "WITHDRAWAL"
                and "investment_total" in record):
            record = {k: v for k, v in record.items() if k != "direction"}
            payload = {**payload, "record": {**record, "command": DOMESTIC_TOTAL}}
    result = work.run(payload=payload, **options)
    record = payload.get('record', {}) if isinstance(payload, dict) else {}
    if not isinstance(result, dict) or not isinstance(record, dict):
        return result
    scoped = display_scope if isinstance(display_scope, dict) else {}
    valid_scope = (record.get('account_key') is not None
                   and record['account_key'] == scoped.get('account_key')
                   and record.get('currency') == scoped.get('currency'))
    display = _account_display()
    if work.number == 6 and record.get('account_channel') in (DOMESTIC_BANK, OVERSEAS_ACCOUNT):
        title = display.account_title(record['account_channel'])
    elif work.number == 11 and valid_scope:
        title = display.account_title(scoped.get('account_channel'))
        if title == display.BANK:
            title = display.UNKNOWN
    else:
        title = display.UNKNOWN
    return {**result, 'account_display': title}
