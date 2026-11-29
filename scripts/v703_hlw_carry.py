"""Owner-approved carry of the last verified US HLW real-time observation."""
import datetime as dt
import re

POLICY = "HLW_PREVIOUS_VERIFIED_OWNER_20261129"
OBSERVATION = "2026-06-30"
VALUE = 1.00864835850403
SOURCE = (
    "https://www.newyorkfed.org/medialibrary/media/research/economists/"
    "williams/data/Holston_Laubach_Williams_real_time_estimates.xlsx"
)
WORKBOOK_SHA256 = "189dd5b5198047754cd6766ef59cb6f190b210d0e7008efeb1ee566fad1cb4b9"
CALENDAR = "https://www.newyorkfed.org/research/policy/rstar"
NEXT_RELEASE = "2026-12-11T19:00:00Z"
START = "2026-11-27T16:00:00Z"
NOTICE = "美國實質自然利率沿用 2026 年第二季已核實值（觀測日 6/30），等待紐約聯準銀行發布下一期。"


def _evidence(row, now):
    if not isinstance(row, dict) or now is None or now.tzinfo is None:
        return None
    if not dt.datetime.fromisoformat(START) <= now < dt.datetime.fromisoformat(NEXT_RELEASE):
        return None
    if (row.get("status") not in {"OK", "USABLE"}
            or row.get("observation_date") != OBSERVATION
            or row.get("value") != VALUE or row.get("unit") != "%"
            or row.get("source_url") != SOURCE or row.get("publication_date") != "2026-08-28"
            or not re.search(r"2026Q2.*real.time", str(row.get("vintage")), re.I)
            or WORKBOOK_SHA256 not in str(row.get("method"))):
        return None
    for check in row.get("candidate_checks") or []:
        if (isinstance(check, dict) and check.get("status") == "FOUND"
                and check.get("url") == SOURCE and check.get("value") == VALUE
                and check.get("unit") == "%" and check.get("observation_date") == OBSERVATION
                and WORKBOOK_SHA256 in str(check.get("notes"))):
            try:
                checked = dt.datetime.fromisoformat(check["checked_at"])
                if checked.tzinfo is None or checked > now:
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            return {
                "policy": POLICY, "observationDate": OBSERVATION, "value": VALUE,
                "officialCalendarUrl": CALENDAR, "nextReleaseAtUtc": NEXT_RELEASE,
                "sourceSha256": WORKBOOK_SHA256, "lastVerifiedAt": check["checked_at"],
            }
    return None


def mark_hlw_carry(row, now):
    evidence = _evidence(row, now)
    if evidence is None:
        return row
    return {**row, "status": "USABLE", "carryForward": evidence,
            "detail": NOTICE, "last_verified_at": evidence["lastVerifiedAt"]}


def valid_hlw_carry(row, now):
    evidence = _evidence(row, now)
    return bool(evidence and row.get("status") == "USABLE"
                and row.get("carryForward") == evidence
                and row.get("last_verified_at") == evidence["lastVerifiedAt"])
