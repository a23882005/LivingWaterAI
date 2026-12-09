"""Original Work entry with the new Menu 06 navigation prompts."""


def run(work, *, payload=None, **options):
    if work.number not in (6, 11):
        raise ValueError("MENU06_11_ENTRY_SCOPE")
    work.require_login()
    if work.number == 6:
        if not payload:
            return {"status": "NEEDS_INPUT", "text": "這次要記入金還是出金？",
                    "choices": ["入金", "出金"]}
        if set(payload) == {"direction"}:
            if payload["direction"] == "DEPOSIT":
                return {"status": "NEEDS_INPUT", "text": "這筆是預定入金，還是已實際入帳？",
                        "choices": ["預定入金", "實際入金"]}
            if payload["direction"] == "WITHDRAWAL":
                return {"status": "NEEDS_INPUT", "text": "請提供已領回的券商帳別、幣別、金額、時間及證明。"}
    return work.run(payload=payload, **options)
