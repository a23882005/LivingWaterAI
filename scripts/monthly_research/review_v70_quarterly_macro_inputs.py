"""Review potentially usable quarterly vintages from the existing public V70 archive.

Outputs references and coverage only. It does not declare a daily series semantically
equivalent to the historical research series, or write an approved-publication input.
"""
import argparse
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.monthly_research.refresh_v70_quarterly import last_closed_observation, quarter_start
from scripts.monthly_research.v70_quarterly_research_score import ITEMS, METHOD

NY = ZoneInfo("America/New_York")
ANCHOR = "m07"  # VIX market date; reject a prior-day market snapshot for this review.
DELIBERATELY_UNMAPPED = {"m06"}  # Neutral in the frozen original method.

def inspect_day(rows, observation):
    observed = observation.isoformat()
    accepted = []
    seen = 0
    for row in rows:
        if row.get("observation_date") != observed:
            continue
        seen += 1
        if row.get("score_status") != "FORMAL_VALID":
            continue
        try:
            feed = datetime.fromisoformat(row["feed_asof_utc"].replace("Z", "+00:00"))
            captured = datetime.fromisoformat(row["run_timestamp_utc"].replace("Z", "+00:00"))
            if feed.tzinfo is None or captured.tzinfo is None or captured < feed:
                continue
            if feed.astimezone(NY).date() > observation or captured.astimezone(NY).date() > observation:
                continue
            raw = json.loads(row["raw_indicator_values_json"])
            prov = json.loads(row["indicator_provenance_json"])
            if prov.get(ANCHOR, {}).get("dataDate") != observed:
                continue
        except (KeyError, TypeError, AttributeError, ValueError):
            continue
        dated = {}
        missing = {}
        for lookup in ITEMS:
            if lookup in DELIBERATELY_UNMAPPED:
                missing[lookup] = "historical_method_neutral"
                continue
            entry = prov.get(lookup) or {}
            try:
                stamp = date.fromisoformat(entry["dataDate"])
                actual = Decimal(str(raw[lookup]))
                evidence_value = Decimal(str(entry["value"]))
                if (stamp > observation or not actual.is_finite() or actual != evidence_value
                    or entry.get("status") not in {"OK", "USABLE"}
                    or not str(entry.get("source", "")).startswith("https://")):
                    raise ValueError("unverified provenance")
            except (KeyError, AttributeError, InvalidOperation, TypeError, ValueError):
                missing[lookup] = "missing_or_unverified_same_vintage"
                continue
            # Keep a date and stable record reference; do not duplicate provider values or full URLs.
            dated[lookup] = stamp.isoformat()
        if ANCHOR in dated:
            accepted.append((feed, captured, row, dated, missing))
    base = {"method": METHOD, "observation_date": observed, "archive_rows_at_anchor": seen,
            "publication_allowed": False}
    if not accepted:
        return {**base, "status": "NO_VERIFIED_SAME_SESSION_ARCHIVE"}
    feed, captured, row, dated, missing = max(accepted, key=lambda x: x[:2])
    return {**base, "status": "REVIEW_REQUIRED_SOURCE_AND_METRIC_MAPPING",
            "daily_record_id": row.get("daily_record_id"), "feed_sha256": row.get("feed_sha256"),
            "feed_asof_utc": feed.isoformat(), "captured_at": captured.isoformat(),
            "candidate_indicator_dates": dated, "unavailable": missing}

def review_monthly_anchor(rows, now, cal):
    taipei = now.astimezone(ZoneInfo("Asia/Taipei"))
    closed = last_closed_observation(now, cal)
    anchor = cal.date_to_session(closed.isoformat(), direction="previous").date()
    return {**inspect_day(rows, anchor), "review_kind": "monthly_update",
            "review_month_taipei": taipei.strftime("%Y-%m")}


def main():
    import exchange_calendars as xc
    p = argparse.ArgumentParser()
    p.add_argument("--archive", type=Path, default=Path("data/macro_safety_daily.csv"))
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    now = datetime.now(NY)
    today = now.date()
    cal = xc.get_calendar("XNYS")
    anchors = {cal.date_to_session(quarter_start(d).isoformat(), direction="next").date()
               for d in (today, today + timedelta(days=1), quarter_start(today) - timedelta(days=1))}
    with args.archive.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    checks = [inspect_day(rows, anchor) if anchor < today else {
        "observation_date": anchor.isoformat(), "status": "QUARTER_SESSION_NOT_COMPLETE",
        "publication_allowed": False,
    } for anchor in sorted(anchors)]
    checks.append(review_monthly_anchor(rows, now, cal))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(checks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Quarterly Macro-SaFe source review: " + ", ".join(
        f"{result['observation_date']}={result['status']}" for result in checks))

if __name__ == "__main__":
    main()
