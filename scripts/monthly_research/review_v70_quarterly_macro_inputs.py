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
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfo

from scripts.monthly_research.refresh_v70_quarterly import last_closed_observation, quarter_start
from scripts.monthly_research.v70_quarterly_research_score import ITEMS, METHOD

NY = ZoneInfo("America/New_York")
TW = ZoneInfo("Asia/Taipei")
ANCHOR = "m07"  # VIX market date; reject a prior-day market snapshot for this review.
DELIBERATELY_UNMAPPED = {"m06"}  # Neutral in the frozen original method.

def inspect_day(rows, observation, *, cutoff=None, allow_taipei_row_label=False):
    observed = observation.isoformat()
    accepted = []
    seen = 0
    for row in rows:
        if row.get("score_status") != "FORMAL_VALID":
            continue
        try:
            feed = datetime.fromisoformat(row["feed_asof_utc"].replace("Z", "+00:00"))
            captured = datetime.fromisoformat(row["run_timestamp_utc"].replace("Z", "+00:00"))
            if feed.tzinfo is None or captured.tzinfo is None or captured < feed:
                continue
            if cutoff is not None and (feed > cutoff or captured > cutoff):
                continue
            labels = {observed}
            if allow_taipei_row_label:
                labels.add(captured.astimezone(TW).date().isoformat())
            if row.get("observation_date") not in labels:
                continue
            if feed.astimezone(NY).date() > observation or captured.astimezone(NY).date() > observation:
                continue
            raw = json.loads(row["raw_indicator_values_json"])
            prov = json.loads(row["indicator_provenance_json"])
            if prov.get(ANCHOR, {}).get("dataDate") != observed:
                continue
            seen += 1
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
            accepted.append((feed, captured, row, dated, missing, prov))
    base = {"method": METHOD, "observation_date": observed, "archive_rows_at_anchor": seen,
            "publication_allowed": False}
    if not accepted:
        return {**base, "status": "NO_VERIFIED_SAME_SESSION_ARCHIVE"}
    feed, captured, row, dated, missing, prov = max(accepted, key=lambda x: x[:2])
    return {**base, "status": "REVIEW_REQUIRED_SOURCE_AND_METRIC_MAPPING",
            "daily_record_id": row.get("daily_record_id"),
            "archive_row_label": row.get("observation_date"), "feed_sha256": row.get("feed_sha256"),
            "feed_asof_utc": feed.isoformat(), "captured_at": captured.isoformat(),
            "candidate_indicator_dates": dated, "unavailable": missing,
            "compatibility": compatibility(dated, prov)}

def compatibility(dated, provenance):
    """Identify known source matches and unresolved proxy definitions, not approval."""
    matches = []
    alternate = []
    pending = {}
    fred = {"m01": "T10Y2Y", "m02": "BAMLH0A0HYM2"}
    for slot in dated:
        url = urlsplit(str(provenance[slot].get("source", "")))
        path = unquote(url.path)
        if slot in fred and url.hostname == "fred.stlouisfed.org" and (
                f"/{fred[slot]}" in path or ("id=" + fred[slot]) in url.query):
            matches.append(slot)
        elif slot == "m07" and (
                url.hostname in {"query1.finance.yahoo.com", "query2.finance.yahoo.com"} and path.endswith("/^VIX")
                or url.hostname == "finance.yahoo.com" and path.startswith("/quote/^VIX/history/")):
            matches.append(slot)
        elif slot == "m01" and url.hostname == "home.treasury.gov" and "/daily-treasury-rates.csv/" in path and "nominal 10Y minus 2Y" in str(provenance[slot].get("detail", "")):
            alternate.append(slot)
        elif slot in {"m03_qqq", "m03_spy"}:
            pending[slot] = "daily_ETF_forward_PE_differs_from_historical_index_proxy_with_use_limits"
        elif slot == "m03_vt":
            pending[slot] = "daily_VT_forward_PE_differs_from_historical_MSCI_ACWI_proxy"
        elif slot == "s05":
            # The original v12 source review identifies StockCharts $NYA50R.
            # A generic 50-day breadth label on EODData does not establish that universe.
            if url.hostname in {"stockcharts.com", "www.stockcharts.com"} and (
                any(v.upper() == "$NYA50R" for v in parse_qs(url.query).get("s", ()))
            ):
                matches.append(slot)
            else:
                pending[slot] = "original_NYA50R_not_verified_daily_MMFI_universe_unconfirmed"
        else:
            pending[slot] = "match_original_source_definition_and_units"
    return {"same_source_series_candidates": sorted(matches),
            "same_metric_alternate_source_candidates": sorted(alternate),
            "not_certified_for_research_score": pending}


def month_cutoff(now):
    taipei = now.astimezone(TW)
    boundary = taipei.replace(day=1, hour=16, minute=0, second=0, microsecond=0)
    if now < boundary:
        boundary = (boundary - timedelta(days=1)).replace(day=1)
    return boundary


def review_monthly_anchor(rows, now, cal):
    cutoff = month_cutoff(now)
    closed = last_closed_observation(cutoff, cal)
    anchor = cal.date_to_session(closed.isoformat(), direction="previous").date()
    return {**inspect_day(rows, anchor, cutoff=cutoff, allow_taipei_row_label=True),
            "review_kind": "monthly_update", "cutoff_taipei": cutoff.isoformat(),
            "review_month_taipei": cutoff.strftime("%Y-%m")}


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
