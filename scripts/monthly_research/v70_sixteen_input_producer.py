"""Build V70's private input bundle in memory from licensed source manifests."""
import csv
import hashlib
import io
import json
import os
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

QUARTERLY_FROM_REPO = "experiments/macro-safety-monthly-research/quarterly_12charts_consensus_20261020/十二圖與共識統計_逐季資料.csv"
SOURCES = ("monthly.csv","closes.csv")
SOURCE_FORMAT = "v70-sixteen-licensed-source-v1"
BUNDLE_FORMAT = "v70-sixteen-approved-input-v1"


def audit_monthly(raw, stamp: date, now: date, method: str):
    """Check the observations, not only the private manifest's declared date."""
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    if len(rows) < 82:
        raise ValueError("MSAFE monthly history is incomplete")
    prev_score = None
    prev_month = None
    for row in rows:
        if row.get("scoring_version") != method:
            raise ValueError("MSAFE monthly row scoring version differs from the approved method")
        day = date.fromisoformat(row["snapshot_date"])
        month = day.year * 12 + day.month
        if day.day != 5 or day > stamp or (prev_month is not None and month != prev_month + 1):
            raise ValueError("MSAFE monthly observations must be ordered fifth-day snapshots without gaps")
        try:
            score = Decimal(row["health_score_neutral5_candidate"])
            if not score.is_finite() or not 0 <= score <= 100:
                raise ValueError("MSAFE monthly score is not in [0,100]")
            change = row.get("slope_points_per_month", "")
            if prev_score is None:
                if change not in ("", "NA"):
                    raise ValueError("MSAFE first-month slope has no previous observation")
            else:
                value = Decimal(change)
                if not value.is_finite() or abs(value - (score - prev_score)) > Decimal("0.000002"):
                    raise ValueError("MSAFE monthly slope does not match the original month-to-month rule")
        except (InvalidOperation, KeyError) as exc:
            raise ValueError("Invalid MSAFE monthly observation") from exc
        prev_month, prev_score = month, score
    # Fifth-day observations cannot be treated as completed on that same NY day.
    expected = now.year * 12 + now.month - (now.day <= 5)
    if prev_month < expected:
        raise ValueError("MSAFE actual last monthly observation is stale; refreshing manifest metadata is not a data update")
    return rows[-1]["snapshot_date"]


def source_bundle(root: Path, now: date, policy: dict, fetch) -> bytes:
    """Combine qualified SPY/monthly data with the quarterly table of this release."""
    url = os.environ.get("V70_SIXTEEN_PRIVATE_MANIFEST_URL")
    if not url:
        raise ValueError("Missing the authorized SPY/MSAFE source manifest URL")
    manifest = json.loads(fetch(url))
    if manifest.get("schema") != SOURCE_FORMAT or manifest.get("series") != "SPY USD unadjusted close":
        raise ValueError("Unrecognized licensed SPY data series")
    if manifest.get("msafe_frequency") != "monthly" or manifest.get("msafe_method") != policy.get("msafe_method"):
        raise ValueError("MSAFE input is not the approved monthly method")
    evidence = {k: policy[k] for k in ("spy_evidence","msafe_derived_evidence")}
    if any(manifest.get(k) != v for k,v in evidence.items()):
        raise ValueError("Licensed feed and display evidence disagree")
    stamp=date.fromisoformat(manifest["as_of"])
    if not now - timedelta(days=40) <= stamp <= now:
        raise ValueError("Private data snapshot is stale or future")
    files=manifest.get("files",{})
    if set(files) != set(SOURCES):
        raise ValueError("Expected monthly MSAFE and daily SPY source entries only")
    data={}
    for name in SOURCES:
        src=files[name]
        body=fetch(src["url"])
        if hashlib.sha256(body).hexdigest()!=src["sha256"]:
            raise ValueError(f"Approved source hash mismatch for {name}")
        data[name]=body
    observation_end = audit_monthly(data["monthly.csv"], stamp, now, policy["msafe_method"])
    data["quarterly.csv"]=(root/QUARTERLY_FROM_REPO).read_bytes()
    record={"schema":BUNDLE_FORMAT,"series":manifest["series"],"as_of":stamp.isoformat(), **evidence,
            "frequency":{"MSAFE":"monthly","banks":"quarterly"}, "msafe_observation_end":observation_end,
            "sha256":{name:hashlib.sha256(body).hexdigest() for name,body in data.items()}}
    data["provenance.json"]=json.dumps(record,ensure_ascii=False).encode()
    if sum(map(len,data.values()))>35_000_000:
        raise ValueError("Licensed bundle is too large")
    buffer=io.BytesIO()
    with ZipFile(buffer,"w",ZIP_DEFLATED) as archive:
        for n,b in data.items():archive.writestr(n,b)
    return buffer.getvalue()
