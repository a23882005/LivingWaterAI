"""Advance the public V70 quarterly research bundle from approved dated inputs."""
import argparse
import calendar
import csv
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from decimal import Decimal, InvalidOperation
import json
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from scripts.build_daily_v703_site import (
    QUARTERLY_CONSENSUS, QUARTERLY_DATA, QUARTERLY_RESEARCH_DIR, RESEARCH_CHARTS,
    _quarterly_chart_markup, copy_research_charts,
)

from scripts.monthly_research import v70_quarterly_research_score as score_method
from scripts.monthly_research import v70_month_end as month_end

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
    if not required <= set(manifest) <= required | {"bank_forecasts", "monthly_revisions"}:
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

LIVE_QUARTERLY = "季度月更快照.json"


def monthly_snapshot(rows, manifest, cutoff):
    """Publish current facts separately from immutable first-session observations."""
    targets = {}
    def add(bank, src, latest):
        evidence(src, date.min, latest)
        end = date.fromisoformat(src["target_date"])
        if (end.month, end.day) != (12, 31):
            raise ValueError("Monthly bank revision must name the December 31 target")
        pts = number(src["target"], positive=True)
        item = {"points": fmt(pts), "target_date": end.isoformat(),
                "source_date": src["source_date"], "source_url": src["source_url"]}
        previous = targets.get(bank)
        if previous:
            old_key = (previous["target_date"], previous["source_date"])
            new_key = (item["target_date"], item["source_date"])
            if new_key < old_key:
                return
            if new_key == old_key and previous["points"] != item["points"]:
                raise ValueError("Conflicting dated target for one institution")
        targets[bank] = item

    for banks in bank_forecasts_by_quarter(manifest.get("bank_forecasts", ())).values():
        for bank, src in banks.items():
            if date.fromisoformat(src["source_date"]) <= cutoff:
                add(bank, src, cutoff)
    last = rows[-1]
    macro = {"date": last[OBS], "score": last[MACRO], "slope": last[MACRO_DIFF],
             "kind": "last_verified_quarter", "previous_date": rows[-2][OBS] if len(rows) > 1 else None}
    contains_update = bool(targets)
    seen = set()
    for revision in sorted(manifest.get("monthly_revisions", ()), key=lambda x: x["as_of"]):
        when = date.fromisoformat(revision["as_of"])
        if when in seen:
            raise ValueError("Duplicate monthly revision date; combine the affected institutions")
        seen.add(when)
        if when > cutoff:
            continue
        for bank, src in revision.get("banks", {}).items():
            if bank not in BANKS:
                raise ValueError("Monthly revisions only accept the original five institutions")
            add(bank, src, when)
            contains_update = True
        raw = revision.get("macro_safe")
        if raw is None or when < date.fromisoformat(macro["date"]):
            continue
        evidence(raw, date.min, when)
        if raw.get("method") != score_method.METHOD:
            raise ValueError("Do not substitute a daily composite for quarterly Macro-SaFe")
        slots = raw["indicators"]
        if set(slots) != set(score_method.ITEMS) or all(src is None for src in slots.values()):
            raise ValueError("Monthly Macro-SaFe needs the original slots and dated measured inputs")
        measured = {}
        for k, src in slots.items():
            if src is not None:
                evidence(src, date.min, when)
                measured[k] = number(src["value"])
            else:
                measured[k] = None
        score_value, neutral_slots = score_method.calculate(measured)
        score = number(round(score_value, 12))
        previous = next((row for row in reversed(rows)
                         if quarter(date.fromisoformat(row[OBS])) == quarter(when) - 1), None)
        slope = (quarterly_slope(score, value(previous[MACRO]), when, date.fromisoformat(previous[OBS]))
                 if previous and value(previous[MACRO]) is not None else None)
        macro = {"date": when.isoformat(), "score": fmt(score), "slope": fmt(slope),
                 "kind": "monthly_original_method", "previous_date": previous[OBS] if previous else None,
                 "neutral_slots": list(neutral_slots), "measured_count": len(slots) - len(neutral_slots),
                 "indicator_count": len(slots)}
        contains_update = True
    if not contains_update:
        return None
    return {"schema": "v70-quarterly-monthly-overlay-v1", "banks": targets, "macro": macro}


CHART_LAYOUT_VERSION = 2


def merge_source_targets(live, bank_payload, previous, cutoff, specs):
    """Keep verified observations when one bank is unavailable; update only valid newer rows."""
    from scripts.monthly_research.collect_v70_quarterly_bank_sources import ALLOWED, valid_url

    if live is None:
        return None
    banks = live["banks"]
    def key(row):
        return row["target_date"], row["source_date"]
    # Only previously merged automatic observations carry through fetch failure.
    for bank, row in (previous or {}).get("banks", {}).items():
        if bank not in BANKS or row.get("evidence_kind") != "automatic_verified_source":
            continue
        try:
            if date.fromisoformat(row["source_date"]) > cutoff or not valid_url(row["source_url"], ALLOWED[bank]):
                continue
            number(row["points"], positive=True)
            if bank not in banks or key(row) > key(banks[bank]):
                banks[bank] = row
        except (KeyError, TypeError, ValueError):
            continue

    by_bank = {row["bank"]: row for row in specs}
    skipped = []
    for item in (bank_payload or {}).get("forecasts", ()):
        bank = item.get("bank")
        try:
            spec = by_bank[bank]
            url = item["source_url"]
            explicit = (spec.get("alternate") or {})
            allowed_urls = {spec["url"], explicit.get("url")}
            verified = item["status"] in {"CANDIDATE_REVIEW_REQUIRED", "SECONDARY_REVIEW_REQUIRED"}
            stamp = date.fromisoformat(item["published_by"])
            horizon = date.fromisoformat(item["target_date"])
            vendor = {**spec, **explicit} if url == explicit.get("url") else spec
            if not (verified and item.get("publication_date_precision") == "day"
                    and stamp <= cutoff and horizon == date(int(spec["target_year"]), 12, 31)
                    and item.get("published_by") == vendor["published_by"]
                    and item.get("source_kind") == vendor.get("source_kind", "institution_website")
                    and (item["status"] != "SECONDARY_REVIEW_REQUIRED" or
                         vendor.get("source_kind") == "reuters_stock_strategy_review")
                    and re.fullmatch(r"[a-f0-9]{64}", item.get("source_sha256", ""))
                    and url in allowed_urls and valid_url(url, ALLOWED[bank])):
                continue
            pts = number(item["points"], positive=True)
            if not 1_000 <= pts <= 100_000:
                continue
            entry = {"points": fmt(pts), "target_date": horizon.isoformat(), "source_date": stamp.isoformat(),
                     "source_url": url, "source_sha256": item["source_sha256"],
                     "evidence_kind": "automatic_verified_source"}
            old = banks.get(bank)
            if old and key(entry) <= key(old):
                if key(entry) == key(old) and entry["points"] != old["points"]:
                    skipped.append(bank)
                continue
            banks[bank] = entry
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if skipped:
        print("Unchanged prior target; source conflict at same date: " + ", ".join(sorted(set(skipped))))
    live["chart_layout_version"] = CHART_LAYOUT_VERSION
    return live


def write_table(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

def charts(rows, out, monthly=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    xs = [date.fromisoformat(r[OBS]) for r in rows]
    bank_targets = (monthly or {}).get("banks", {})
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
        live = (monthly or {}).get("macro", {})
        if "macro" in keys and live.get("kind") == "monthly_original_method" and live.get("slope" if diff else "score"):
            ax.scatter([date.fromisoformat(live["date"])], [float(live["slope" if diff else "score"])],
                       color=colors["macro"], marker="D", label=("Macro-SaFe monthly review"
                           + (f' ({live["measured_count"]}/{live["indicator_count"]} measured)'
                              if "measured_count" in live and "indicator_count" in live else "")), zorder=4)
        ax.axhline(0, color="#d2d6df", lw=0.7)
        ax.set_ylabel("points / quarter" if diff else ("score" if keys == ["macro"] else "score or implied %"))
        twin = ax.twinx()
        twin.plot(xs, vals(RET), "--", color="#151515", lw=0.8, label="S&P 500 forward 3M")
        twin.set_ylabel("S&P 500 forward 3M (%)")
        lines, labels = ax.get_legend_handles_labels()
        ln, lb = twin.get_legend_handles_labels()
        ax.legend(lines + ln, labels + lb, fontsize=7, loc="best")
        ax.grid(alpha=0.19)
    def target_chart(ax, keys):
        kept = [k for k in keys if k in bank_targets]
        points = [float(bank_targets[k]["points"]) for k in kept]
        if not kept:
            ax.axis("off")
            return
        positions = range(len(kept))
        ax.scatter(points, positions, marker="D", color=[colors[k] for k in kept], zorder=4)
        ax.set_yticks(list(positions), [names[k] for k in kept])
        ax.invert_yaxis()
        minimum, maximum = min(points), max(points)
        margin = max(450, (maximum - minimum) * .28)
        ax.set_xlim(minimum - margin * .40, maximum + margin)
        for pos, point, key in zip(positions, points, kept):
            item = bank_targets[key]
            ax.annotate(f'{point:,.0f}  ({item["target_date"][:4]} YE; source {item["source_date"]})',
                        (point, pos), xytext=(8, 0), textcoords="offset points", va="center", fontsize=8)
        ax.set_xlabel("S&P 500 index target (points) | not forward return")
        ax.grid(axis="x", alpha=.22)

    for key in names:
        for diff in (False, True):
            kind = "diff" if diff else "raw"
            entry = bank_targets.get(key)
            if entry and not diff:
                fig, (ax, fwd) = plt.subplots(2, 1, figsize=(10.5, 6.1),
                                              gridspec_kw={"height_ratios": [3, 1]}, constrained_layout=True)
                target_chart(fwd, [key])
            else:
                fig, ax = plt.subplots(figsize=(10.5, 4.3), constrained_layout=True)
            plot(ax, [key], diff)
            title = names[key] + (" | Quarter-over-quarter change" if diff else " | Raw")
            if entry and diff:
                title += f'\nLatest YE target {float(entry["points"]):,.0f} ({entry["target_date"]}; source {entry["source_date"]}). Historical slope unchanged until a verified quarter.'
            ax.set_title(title, fontsize=10)
            fig.savefig(out / RESEARCH_CHARTS[f"{key}_{kind}.png"], dpi=140)
            plt.close(fig)
    if bank_targets:
        fig = plt.figure(figsize=(15, 8), layout="constrained")
        grid = fig.add_gridspec(2, 2, height_ratios=[2, 1])
        axes = [fig.add_subplot(grid[0, i]) for i in range(2)]
        target_chart(fig.add_subplot(grid[1, :]), [k for k in names if k != "macro"])
    else:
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
    p.add_argument("--bank-candidates", type=Path)
    p.add_argument("--bank-source-config", type=Path, default=Path("config/v70_quarterly_bank_sources.json"))
    p.add_argument("--as-of", type=date.fromisoformat)
    p.add_argument("--daily-archive", type=Path, default=Path("data/macro_safety_daily.csv"))
    p.add_argument("--original-forecasts", type=Path, default=Path("data/wallstreet5_forecasts.json"))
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
    live = monthly_snapshot(new, manifest, cutoff)
    live_path = args.assets / LIVE_QUARTERLY
    old_blob = live_path.read_text(encoding="utf-8") if live_path.is_file() else None
    bank_payload = json.loads(args.bank_candidates.read_text(encoding="utf-8")) if args.bank_candidates else None
    specs = json.loads(args.bank_source_config.read_text(encoding="utf-8")) if bank_payload else ()
    live = merge_source_targets(live, bank_payload, json.loads(old_blob) if old_blob else None, cutoff, specs)
    blob = json.dumps(live, ensure_ascii=False, sort_keys=True, indent=2) + "\n" if live else None
    quarter_changed = added or filled or blob != old_blob
    event_path = args.assets / month_end.FORECAST_EVENTS
    previous_events = []
    if event_path.is_file():
        archive = json.loads(event_path.read_text(encoding="utf-8"))
        if archive["schema"] != month_end.SCHEMA:
            raise ValueError("Unknown monthly forecast event schema")
        previous_events = archive["events"]
    approved = datetime.now(ZoneInfo("America/New_York")).date()
    closed_cutoff = min(cutoff, approved.replace(day=1) - timedelta(days=1))
    events = month_end.collect_events(
        manifest, json.loads(args.original_forecasts.read_text(encoding="utf-8")),
        live, previous_events, bank_forecasts_by_quarter(manifest.get("bank_forecasts", ())))
    monthly_rows = month_end.build_rows(month_end.csv_rows(args.daily_archive), events, closed_cutoff,
                                       window_months=month_end.DISPLAY_MONTHS)
    monthly_points, monthly_slopes = month_end.coverage(monthly_rows)
    event_blob = json.dumps({"schema": month_end.SCHEMA, "events": events},
                            ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with TemporaryDirectory() as tmp:
        stage = Path(tmp) / "quarterly"
        stage.mkdir()
        if quarter_changed:
            write_table(stage / QUARTERLY_DATA, list(rows[0]), new)
            write_table(stage / QUARTERLY_CONSENSUS, fields, new)
            charts(new, stage, monthly=live)
        else:
            for name in (*RESEARCH_CHARTS.values(), QUARTERLY_DATA, QUARTERLY_CONSENSUS):
                shutil.copyfile(args.assets / name, stage / name)
        if blob:
            (stage / LIVE_QUARTERLY).write_text(blob, encoding="utf-8")
        (stage / month_end.FORECAST_EVENTS).write_text(event_blob, encoding="utf-8")
        if monthly_rows:
            month_end.write_csv(stage / month_end.MONTHLY_CSV, monthly_rows)
            old_month = args.assets / month_end.MONTHLY_CSV
            same_month = (old_month.is_file()
                          and old_month.read_bytes() == (stage / month_end.MONTHLY_CSV).read_bytes()
                          and all((args.assets / name).is_file() for name in month_end.MONTHLY_PNGS))
            if same_month:
                for name in month_end.MONTHLY_PNGS:
                    shutil.copyfile(args.assets / name, stage / name)
            else:
                month_end.charts(monthly_rows, stage)
        copy_research_charts(Path(tmp) / "checked", stage)
        _quarterly_chart_markup('<section id="v703-research-charts"></section>', stage)
        changed = 0
        for item in stage.iterdir():
            dest = args.assets / item.name
            payload = item.read_bytes()
            if not dest.is_file() or dest.read_bytes() != payload:
                dest.write_bytes(payload)
                changed += 1
        if not blob and old_blob:
            live_path.unlink()
            changed += 1
    print(f"{'UPDATED' if changed else 'UNCHANGED'} | quarter={new[-1][OBS]} | "
          f"new quarter rows={added} | new realized returns={filled} | "
          f"month-end coverage={monthly_points}/{len(monthly_rows)} scores, {monthly_slopes} differences | changed assets={changed}")


if __name__ == "__main__":
    main()
