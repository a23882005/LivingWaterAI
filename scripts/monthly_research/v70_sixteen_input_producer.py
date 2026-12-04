"""Build V70's private input bundle in memory from licensed source manifests."""
import hashlib
import io
import json
import os
from datetime import date, timedelta
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

QUARTERLY_FROM_REPO = "experiments/macro-safety-monthly-research/quarterly_12charts_consensus_20261020/十二圖與共識統計_逐季資料.csv"
SOURCES = ("monthly.csv","closes.csv")
SOURCE_FORMAT = "v70-sixteen-licensed-source-v1"
BUNDLE_FORMAT = "v70-sixteen-approved-input-v1"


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
    data["quarterly.csv"]=(root/QUARTERLY_FROM_REPO).read_bytes()
    record={"schema":BUNDLE_FORMAT,"series":manifest["series"],"as_of":stamp.isoformat(), **evidence,
            "frequency":{"MSAFE":"monthly","banks":"quarterly"},
            "sha256":{name:hashlib.sha256(body).hexdigest() for name,body in data.items()}}
    data["provenance.json"]=json.dumps(record,ensure_ascii=False).encode()
    if sum(map(len,data.values()))>35_000_000:
        raise ValueError("Licensed bundle is too large")
    buffer=io.BytesIO()
    with ZipFile(buffer,"w",ZIP_DEFLATED) as archive:
        for n,b in data.items():archive.writestr(n,b)
    return buffer.getvalue()
