#!/usr/bin/env bash
set -euo pipefail
candidate="$(python - <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
from scripts.v703_release_catchup import utc, FIELDS
core = json.loads(Path("data/18_macro_verification.json").read_text())["items"]
cal = json.loads(Path("data/v703_official_monthly_release_calendar.json").read_text())["items"]
now = datetime.now(timezone.utc)
for key in FIELDS:
    row = cal.get(key,{})
    period = row.get("observation_month")
    cur = str(core.get(key,{}).get("observation_date", ""))[:7]
    release = utc(row.get("next_release_at_utc"))
    if period and row.get("source_evidence") and row.get("last_verified_at_utc") and release and release <= now and cur <= period:
        print("due")
        break
PY
)"
if [ "$candidate" != due ]; then
  echo 'Official core release check: no known due elapsed observation.'
  exit 0
fi
python -u '系統工程/總經V70/總經爬蟲18項.py' --out build/core18 --cache data/18_macro_verification.json
python scripts/validate_macro18_outputs.py build/core18
cp build/core18/18_macro_verification.json data/18_macro_verification.json
