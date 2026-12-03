"""Advance the public V70 quarterly research bundle from approved dated inputs."""
import argparse
import calendar
import csv
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from decimal import Decimal, InvalidOperation
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from scripts.build_daily_v703_site import (
    QUARTERLY_CONSENSUS, QUARTERLY_DATA, QUARTERLY_RESEARCH_DIR, RESEARCH_CHARTS,
    _quarterly_chart_markup, copy_research_charts,
)

from scripts.monthly_research import v70_quarterly_research_score as score_method

OBS = "季度觀察交易日"
TARGET = "三個月目標日"
CLOSE = "後三個月取價交易日"
RET = "SP500後3個月價格報酬_pct"
STATE = "報酬成熟狀態"
MACRO = "Macro-SaFe原始體質分_0至100"
MACRO_DIFF = "Macro-SaFe季度微分_分數點每季"
BANKS = {"goldman": "高盛", "jpm": "摩根大通", "morgan_stanley": "摩根士丹利",
         "bofa": "美國銀行", "ubs": "瑞銀"}

def quarter(d):
    return d.year * 4 + (d.month - 1) // 3

def quarter_start(d):
    return date(d.year, ((d.month - 1) // 3) * 3 + 1, 1)

def add_months(d, months):
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))

def number(value, positive=False):
    try:
        n = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Non-numeric research input") from exc
    if not n.is_finite() or (positive and n <= 0):
        raise ValueError("Invalid research input")
    return n

def value(value):
    return None if value in ("", "NA", None) else number(value)

def fmt(n):
    return "" if n is None else f"{n:.6f}"

def quarterly_slope(current, previous, when, previous_when):
    return (current - previous) * Decimal("91.3125") / (when - previous_when).days

def evidence(entry, earliest, latest):
    u = urlsplit(entry["source_url"])
    when = date.fromisoformat(entry["source_date"])
    if not (u.scheme == "https" and u.hostname and not u.username and not u.password
            and not u.query and not u.fragment and earliest <= when <= latest
            and isinstance(entry.get("approval_ref"), str) and entry["approval_ref"].strip()):
        raise ValueError("Missing dated evidence or public-use approval reference")

def first_session(cal, d):
    return cal.date_to_session(d.isoformat(), direction="next").date()

def bank_forecasts_by_quarter(snapshots):
    """Pre-stage reviewed targets without creating an observation or backfilling history."""
    approved = {}
    for snapshot in snapshots:
        key = snapshot["observation_quarter"]
        if not re.fullmatch(r"[0-9]{4}-Q[1-4]", key) or key in approved:
            raise ValueError("Invalid or duplicate approved bank forecast quarter")
        expected_target = date(int(key[:4]), 12, 31)
        banks = snapshot["banks"]
        if set(banks) != set(BANKS):
            raise ValueError("Approved bank forecast snapshot must contain exactly the five fixed banks")
        for src in banks.values():
            if src is None:
                raise ValueError("Approved bank forecast snapshot still has a missing institution")
            evidence(src, date.min, expected_target)
            if date.fromisoformat(src["target_date"]) != expected_target:
                raise ValueError("Approved bank snapshot has the wrong year-end target")
            number(src["target"], positive=True)
        approved[key] = banks
    return approved


def apply(rows, manifest, cutoff, cal):
    required = {"observations", "realized_returns"}
    if not required <= set(manifest) <= required | {"bank_forecasts"}:
        raise ValueError("Unexpected approved-input schema")
    bank_snapshots = bank_forecasts_by_quarter(manifest.get("bank_forecasts", ()))
    result = [dict(r) for r in rows]
    original = {r[OBS]: r for r in result}
    filled = 0
    added = 0
    rows_added = set()
    for entry in sorted(manifest["observations"], key=lambda r: r["observation_date"]):
        when = date.fromisoformat(entry["observation_date"])
        if when > cutoff:
            continue
        if when != first_session(cal, quarter_start(when)):
            raise ValueError("Observation must be the first exchange session of the quarter")
        key = when.isoformat()
        if key in original:
            if key in rows_added:
                raise ValueError("Duplicate observation")
            continue
        if result and when <= date.fromisoformat(result[-1][OBS]):
            raise ValueError("Cannot insert or rewrite a historical observation")
        evidence(entry["baseline"], when, cutoff)
        baseline = number(entry["baseline"]["sp500_close"], positive=True)
        targets = entry["banks"]
        if set(targets) != set(BANKS):
            raise ValueError("Provide five bank fields, null where unverified")
        snapshot = bank_snapshots.get(f"{when.year:04d}-Q{(when.month - 1)//3 + 1}", {})
        evidence(entry["macro_safe"], date.min, when)
        raw_macro = entry["macro_safe"]
        if raw_macro.get("method") != score_method.METHOD:
            raise ValueError("Quarterly Macro-SaFe method not recognized; do not substitute daily score")
        slots = raw_macro["indicators"]
        if set(slots) != set(score_method.ITEMS) or all(x is None for x in slots.values()):
            raise ValueError("Provide all original indicator slots, with null for missing and at least one measured")
        inputs = {}
        for name, src in slots.items():
            if src is None:
                inputs[name] = None
            else:
                evidence(src, date.min, when)
                inputs[name] = number(src["value"])
        # Historical bitmap: m06 remained neutral even if other components were available.
        macro = number(round(score_method.calculate(inputs)[0], 12))
        prev = result[-1] if result and quarter(when) == quarter(date.fromisoformat(result[-1][OBS])) + 1 else {}
        row = dict.fromkeys(rows[0], "")
        row.update({OBS: key, TARGET: add_months(when, 3).isoformat(), STATE: "未成熟"})
        raw, changes = [], []
        for bank, label in BANKS.items():
            src = targets[bank] if targets[bank] is not None else snapshot.get(bank)
            x = None
            if src is not None:
                evidence(src, date.min, when)
                if date.fromisoformat(src["target_date"]) != date(when.year, 12, 31):
                    raise ValueError("Bank target must refer to the observation year's December 31")
                x = (number(src["target"], positive=True) / baseline - 1) * 100
            col = label + "_原始隱含報酬_pct"
            before = value(prev.get(col))
            delta = x - before if x is not None and before is not None else None
            row[col], row[label + "_季度微分_百分點每季"] = fmt(x), fmt(delta)
            raw.append(x)
            changes.append(delta)
        before = value(prev.get(MACRO))
        delta = quarterly_slope(macro, before, when, date.fromisoformat(prev[OBS])) if before is not None else None
        row.update({MACRO: fmt(macro), MACRO_DIFF: fmt(delta),
                    "Macro-SaFe原始狀態_50為中性線": "偏上/高於中性線" if macro > 50 else "偏下/低於中性線" if macro < 50 else "中性",
                    "Macro-SaFe微分方向": "NA" if delta is None else "改善" if delta > 0 else "轉弱" if delta < 0 else "持平"})
        for prefix, vals, names in [
            ("五家機構原始", raw, ("偏多數", "偏空數", "持平數", "缺值數")),
            ("五家機構微分", changes, ("上修數", "下修數", "持平數", "不可計算數")),
        ]:
            counts = [sum(v is not None and v > 0 for v in vals), sum(v is not None and v < 0 for v in vals),
                      sum(v == 0 for v in vals), vals.count(None)]
            row.update({prefix + n: str(c) for n, c in zip(names, counts)})
        result.append(row)
        original[key] = row
        rows_added.add(key)
        added += 1
    seen = set()
    for entry in manifest["realized_returns"]:
        key = entry["observation_date"]
        if key in seen:
            raise ValueError("Duplicate realized return")
        seen.add(key)
        if key not in original:
            raise ValueError("Return references unknown observation")
        row = original[key]
        when = date.fromisoformat(entry["closing_date"])
        if when > cutoff:
            continue
        if when != first_session(cal, date.fromisoformat(row[TARGET])):
            raise ValueError("Return must use first exchange session on or after target")
        evidence(entry, when, cutoff)
        if not isinstance(entry.get("publication_rights_ref"), str) or not entry["publication_rights_ref"].strip():
            raise ValueError("Missing S&P 500 redistribution approval reference")
        x = (number(entry["end_close"], positive=True) / number(entry["start_close"], positive=True) - 1) * 100
        if row[RET]:
            if (row[CLOSE], row[RET]) != (when.isoformat(), fmt(x)):
                raise ValueError("Cannot silently revise a published realized return")
            continue
        row.update({CLOSE: when.isoformat(), RET: fmt(x), STATE: "已成熟"})
        filled += 1
    return result, added, filled

def write_table(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

def charts(rows, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    xs = [date.fromisoformat(r[OBS]) for r in rows]
    def vals(key):
        return [float(v) if (v := value(r[key])) is not None else float("nan") for r in rows]
    colors = {"macro": "#1559b2", "goldman": "#b21e35", "bofa": "#bd4730",
              "morgan_stanley": "#7554aa", "ubs": "#9b264d", "jpm": "#227065"}
    names = {"macro": "Macro-SaFe", "goldman": "Goldman Sachs", "bofa": "Bank of America",
             "morgan_stanley": "Morgan Stanley", "ubs": "UBS", "jpm": "J.P. Morgan"}
    def field(k, diff):
        return (MACRO_DIFF if diff else MACRO) if k == "macro" else BANKS[k] + (
            "_季度微分_百分點每季" if diff else "_原始隱含報酬_pct")
    def plot(ax, keys, diff):
        for k in keys:
            ax.plot(xs, vals(field(k, diff)), marker=".", label=names[k], color=colors[k])
        ax.axhline(0, color="#d2d6df", lw=0.7)
        ax.set_ylabel("points / quarter" if diff else ("score" if keys == ["macro"] else "score or implied %"))
        twin = ax.twinx()
        twin.plot(xs, vals(RET), "--", color="#151515", lw=0.8, label="S&P 500 forward 3M")
        twin.set_ylabel("S&P 500 forward 3M (%)")
        lines, labels = ax.get_legend_handles_labels()
        ln, lb = twin.get_legend_handles_labels()
        ax.legend(lines + ln, labels + lb, fontsize=7, loc="best")
        ax.grid(alpha=0.19)
    for key in names:
        for diff in (False, True):
            kind = "diff" if diff else "raw"
            fig, ax = plt.subplots(figsize=(10.5, 4.3), constrained_layout=True)
            plot(ax, [key], diff)
            ax.set_title(names[key] + (" | Quarter-over-quarter change" if diff else " | Raw"))
            fig.savefig(out / RESEARCH_CHARTS[f"{key}_{kind}.png"], dpi=140)
            plt.close(fig)
    fig, axes = plt.subplots(1, 2, figsize=(15, 5), constrained_layout=True)
    for ax, diff in zip(axes, (False, True)):
        plot(ax, list(names), diff)
        ax.set_title("Quarter-over-quarter change" if diff else "Raw")
    last = rows[-1]
    fig.suptitle(f"V70 quarterly research | {last[OBS]} | bank revisions: "
                 f"{last['五家機構微分上修數']} up / {last['五家機構微分下修數']} down")
    fig.savefig(out / RESEARCH_CHARTS["overview.png"], dpi=140)
    plt.close(fig)

def last_closed_observation(now, cal):
    now = now.astimezone(ZoneInfo("America/New_York"))
    today = now.date()
    if cal.is_session(today.isoformat()) and now >= cal.session_close(today.isoformat()) + timedelta(minutes=30):
        return today
    return today - timedelta(days=1)

def main():
    from tempfile import TemporaryDirectory
    import exchange_calendars as xc
    p = argparse.ArgumentParser()
    p.add_argument("--input", type=Path, default=Path("data/v70_quarterly_approved_inputs.json"))
    p.add_argument("--as-of", type=date.fromisoformat)
    p.add_argument("--assets", type=Path, default=QUARTERLY_RESEARCH_DIR)
    args = p.parse_args()
    cal = xc.get_calendar("XNYS")
    cutoff = last_closed_observation(datetime.now(ZoneInfo("America/New_York")), cal)
    if args.as_of:
        cutoff = min(cutoff, args.as_of)
    manifest = json.loads(args.input.read_text(encoding="utf-8"))
    with (args.assets / QUARTERLY_DATA).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    with (args.assets / QUARTERLY_CONSENSUS).open(encoding="utf-8-sig", newline="") as f:
        fields = list(csv.DictReader(f).fieldnames)
    new, added, filled = apply(rows, manifest, cutoff, cal)
    if not (added or filled):
        prepared = len(manifest.get("bank_forecasts", ()))
        print(f"NO_NEW_APPROVED_INPUT | last={rows[-1][OBS]} | prepared bank quarters={prepared} | No render or publication")
        return
    with TemporaryDirectory() as tmp:
        stage = Path(tmp) / "quarterly"
        stage.mkdir()
        write_table(stage / QUARTERLY_DATA, list(rows[0]), new)
        write_table(stage / QUARTERLY_CONSENSUS, fields, new)
        charts(new, stage)
        copy_research_charts(Path(tmp) / "checked", stage)
        _quarterly_chart_markup('<section id="v703-research-charts"></section>', stage)
        for item in stage.iterdir():
            (args.assets / item.name).write_bytes(item.read_bytes())
    print(f"UPDATED | latest={new[-1][OBS]} | rows added={added} | new realized returns={filled} | PNG=13")

if __name__ == "__main__":
    main()
