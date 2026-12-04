"""Select a bounded NA recovery run after an evidenced official release."""
import argparse
import datetime as dt
import json
from pathlib import Path
from urllib.request import urlopen

FIELDS = ("m18", "m19", "m20")
SITE = "https://www.happihelp.com/V70_macro_latest.json"
WINDOW = dt.timedelta(hours=6)


def utc(s):
    if not s:
        return None
    value = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise ValueError("official release time must include a timezone")
    return value.astimezone(dt.timezone.utc)


def targets(calendar, now):
    if calendar["schema"] != "V70.3/monthly-official-release-calendar-v1":
        raise ValueError("calendar schema is not official V70")
    out = {}
    for key in FIELDS:
        row = calendar["items"][key]
        if not (row.get("source_evidence") and row.get("last_verified_at_utc")):
            continue
        month = dt.date.fromisoformat(row["observation_month"] + "-01")
        following = (month.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        for field, expected in (("publication_at_utc", month), ("next_release_at_utc", following)):
            when = utc(row.get(field))
            if when and when <= now <= when + WINDOW:
                value = (when, expected.strftime("%Y-%m"))
                out[key] = max(value, out.get(key, value))
    return out


def pending(feed, due):
    if feed.get("schema") != "V70.3/family-macro-feed-v3":
        raise ValueError("not the hosted V70 feed")
    result = {}
    for key, (release, month) in due.items():
        actual = feed["indicators"][key]
        date = actual.get("dataDate")
        if (not date or dt.date.fromisoformat(date).strftime("%Y-%m") < month or
                actual.get("status") not in {"OK", "USABLE"} or actual.get("value") is None):
            result[key] = {"expectedMonth": month, "releaseAtUtc": release.isoformat(), "liveObservation": date}
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--calendar", type=Path, default=Path("data/v703_official_monthly_release_calendar.json"))
    a = p.parse_args()
    time = dt.datetime.now(dt.timezone.utc)
    due = targets(json.loads(a.calendar.read_text(encoding="utf-8")), time)
    missing = {}
    if due:
        with urlopen(SITE + "?releasecheck=" + str(int(time.timestamp())), timeout=20) as r:
            missing = pending(json.load(r), due)
    print(json.dumps(missing, ensure_ascii=False))
