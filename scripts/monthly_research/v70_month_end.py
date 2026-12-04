"""Point-in-time month-end comparison. No quarterly interpolation or synthetic forecasts."""
import calendar
import csv
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

BANKS = {"goldman": "高盛", "jpm": "摩根大通", "morgan_stanley": "摩根士丹利",
         "bofa": "美國銀行", "ubs": "瑞銀"}
LABELS_EN = {"goldman": "Goldman Sachs", "jpm": "J.P. Morgan",
             "morgan_stanley": "Morgan Stanley", "bofa": "BofA", "ubs": "UBS"}
MONTHLY_PNGS = ("macro_monthly.png", "five_banks_month_end.png")
MONTHLY_CSV = "v70_month_end.csv"
MONTHLY_PUBLIC = (*MONTHLY_PNGS, MONTHLY_CSV)
FORECAST_EVENTS = "v70_verified_forecast_events.json"
SCHEMA = "v70-verified-forecast-events-v1"
NY = ZoneInfo("America/New_York")
DISPLAY_MONTHS = 60


def csv_rows(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def month_ends(first, cutoff):
    y, m = first.year, first.month
    while True:
        end = date(y, m, calendar.monthrange(y, m)[1])
        if end > cutoff:
            return
        yield end
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def month_window(cutoff, months):
    """Return a rolling window of completed New York calendar months."""
    if months < 1:
        raise ValueError("Month window must be positive")
    month_number = cutoff.year * 12 + cutoff.month - 1
    if cutoff.day != calendar.monthrange(cutoff.year, cutoff.month)[1]:
        month_number -= 1
    year, month = divmod(month_number - months + 1, 12)
    return list(month_ends(date(year, month + 1, 1), cutoff))


def coverage(rows):
    points = sum(r["macro_score"] != "" for r in rows)
    slopes = sum(r["macro_change_points"] != "" for r in rows)
    return points, slopes


def score_rows(raw):
    """Keep only formal, dated scores with enough provenance to reproduce them."""
    valid = []
    for row in raw:
        if row.get("score_status") != "FORMAL_VALID":
            continue
        day = date.fromisoformat(row["observation_date"])
        run = datetime.fromisoformat(row["run_timestamp_utc"])
        feed = datetime.fromisoformat(row["feed_asof_utc"])
        score = Decimal(row["health_score"])
        if (run.utcoffset() is None or feed.utcoffset() is None or feed > run
                or not score.is_finite() or not 0 <= score <= 100
                or row.get("neutral_imputed_items")
                or not all(row.get(k) for k in ("source_commit", "feed_sha256", "v70_version"))):
            raise ValueError("Invalid formal Macro-SaFe archive row")
        # The V70 observation date is the archive's Taipei reporting date. Avoid
        # choosing later replays even if they claim an earlier observation date.
        feed_day = feed.astimezone(NY).date()
        available = max(run.astimezone(NY).date(), feed_day)
        market_day = min(day, feed_day)
        valid.append((market_day, available, run, score, row))
    return sorted(valid, key=lambda x: (x[0], x[2]))


def collect_events(manifest, original, live, previous, bank_snapshots):
    """Merge dated approved releases, including prior validated automatic editions."""
    items = list(previous)
    bank_ids = {"morgan": "morgan_stanley"}
    for row in original["forecasts"]:
        items.append({"bank": bank_ids.get(row["firm_id"], row["firm_id"]),
                      "target_date": row["horizon_end_date"], "source_date": row["publication_date"],
                      "points": row["target"], "source_url": row["source_url"]})
    for group in [*bank_snapshots.values(), *(r.get("banks", {}) for r in manifest.get("monthly_revisions", ())),
                  (live or {}).get("banks", {})]:
        for bank, row in group.items():
            items.append({"bank": bank, "target_date": row["target_date"], "source_date": row["source_date"],
                          "points": row.get("points", row.get("target")), "source_url": row["source_url"]})
    events = {}
    for row in items:
        bank = row["bank"]
        target, source = (date.fromisoformat(row[k]) for k in ("target_date", "source_date"))
        point = Decimal(str(row["points"]))
        u = urlsplit(row["source_url"])
        if (bank not in BANKS or (target.month, target.day) != (12, 31) or source > target
                or not point.is_finite() or not 1000 <= point <= 100000
                or u.scheme != "https" or not u.hostname or u.username or u.password):
            raise ValueError("Invalid event in approved five-institution archive")
        key = (bank, target, source)
        canonical = {**{k: row[k] for k in ("bank", "target_date", "source_date", "source_url")},
                     "points": format(point.normalize(), "f")}
        if key in events and events[key]["points"] != canonical["points"]:
            raise ValueError(f"Conflicting approved forecasts: {key}")
        events.setdefault(key, canonical)
    return [events[k] for k in sorted(events)]


def build_rows(daily, events, cutoff, closes=None, *, window_months=None):
    """Month-end using only information then available; no return on an unlicensed feed.

    closes, when supplied, must be an already-approved mapping from exact month
    end to (final session date, public-display licensed close).
    """
    scores = score_rows(daily)
    if not scores:
        raise ValueError("No formal Macro-SaFe observations")
    table, previous = [], {}
    # Fetch one extra month where available, so the visible first month can have
    # a real month-on-month difference. No interpolation and no cross-version delta.
    ends = (month_window(cutoff, window_months + 1) if window_months is not None
            else month_ends(scores[0][0], cutoff))
    for end in ends:
        points = [x for x in scores if x[0].year == end.year and x[0].month == end.month
                  and x[0] <= end and x[1] <= end]
        record = points[-1] if points else None
        score = record[3] if record else None
        prev_score = previous.get("macro_score")
        row = {"month_end": end.isoformat(), "macro_observation_date": record[0].isoformat() if record else "",
               "macro_taipei_archive_date": record[4]["observation_date"] if record else "",
               "macro_score": format(score, "f") if score is not None else "",
               "macro_change_points": format(score - Decimal(prev_score), "f")
               if score is not None and prev_score and
               previous["macro_version"] == record[4]["v70_version"] else "",
               "macro_status": "formal_archived" if record else "no_verified_month_end_observation",
               "macro_version": record[4]["v70_version"] if record else "",
               "macro_source_commit": record[4]["source_commit"] if record else ""}
        if record and row["macro_observation_date"] > row["month_end"]:
            raise ValueError("Look-ahead observation")
        for bank in BANKS:
            choices = [e for e in events if e["bank"] == bank
                       and e["source_date"] <= end.isoformat() <= e["target_date"]]
            picked = max(choices, key=lambda e: (e["target_date"], e["source_date"]), default=None)
            old = previous.get(bank + "_target_date")
            status, revised = "no_published_target", ""
            if picked:
                newer = picked["source_date"][:7] == end.isoformat()[:7]
                if old and old != picked["target_date"]:
                    status = "horizon_change"
                elif newer and old:
                    revised = format(Decimal(picked["points"]) - Decimal(previous[bank + "_target"]), "f")
                    status = "updated_same_horizon" if Decimal(revised) else "reconfirmed_same_horizon"
                elif newer:
                    status = "new_source_no_prior_month_comparison"
                else:
                    status = "carried_forward_no_new_release"
            for k, field in (("target", "points"), ("target_date", "target_date"),
                             ("source_date", "source_date"), ("source_url", "source_url")):
                row[bank + "_" + k] = picked[field] if picked else ""
            row[bank + "_status"] = status
            row[bank + "_target_revision_points"] = revised
            row[bank + "_implied_return_pct"] = ""
            row[bank + "_benchmark_date"] = ""
            if picked and closes and end in closes:
                close_day, close = closes[end]
                close = Decimal(str(close))
                if close_day > end or (close_day.year, close_day.month) != (end.year, end.month) or not close.is_finite() or close <= 0:
                    raise ValueError("Invalid duly approved month-end benchmark")
                row[bank + "_implied_return_pct"] = f"{(Decimal(picked['points']) / close - 1) * 100:.4f}"
                row[bank + "_benchmark_date"] = close_day.isoformat()
        table.append(row)
        previous = row
    return table[-window_months:] if window_months is not None else table


def write_csv(path, rows):
    if not rows:
        raise ValueError("No completed month-end available")
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def charts(rows, out):
    """Static images use the existing two-site mobile zoom viewer."""
    from matplotlib import use
    use("Agg")
    from matplotlib import pyplot as plt
    values = lambda key: [float(r[key]) if r[key] != "" else float("nan") for r in rows]
    x = list(range(len(rows)))
    ticks = x[::max(1, (len(x) + 8) // 9)]
    if ticks[-1] != x[-1]:
        if x[-1] - ticks[-1] < max(2, len(x) // 20):
            ticks.pop()
        ticks.append(x[-1])
    dates = [rows[i]["month_end"][:7] for i in ticks]
    count, slopes = coverage(rows)
    full = count == len(rows)
    def macro_series(ax, key, color, label):
        ys = values(key)
        # NaN breaks any future gaps; don't depict the initial two points as a trend.
        ax.plot(x, ys, color=color, marker="o", markersize=3.3,
                linestyle="-" if count >= 3 else "None", linewidth=2, label=label)
        ax.set_xlim(-.5, len(x) - .5)

    def mark_missing(ax):
        for i, row in enumerate(rows):
            if row["macro_score"] == "":
                ax.axvspan(i - .5, i + .5, color="#94a3b8", alpha=.10, lw=0)

    fig, (top, bottom) = plt.subplots(2, 1, figsize=(12, 7), sharex=True, layout="constrained")
    macro_series(top, "macro_score", "#087e8b", "Formal month-end score")
    mark_missing(top)
    top.axhline(50, color="#64748b", linestyle="--", linewidth=1, label="Neutral 50")
    top.set_ylabel("Macro-SaFe (points)")
    top.set_ylim(0, 100)
    top.legend(loc="best")
    macro_series(bottom, "macro_change_points", "#0f766e", "First monthly difference")
    mark_missing(bottom)
    bottom.axhline(0, color="#64748b", linewidth=1)
    bottom.set_ylabel("Score points / month")
    bottom.set_xticks(ticks, dates, rotation=30)
    for ax in (top, bottom):
        ax.grid(axis="y", alpha=.2)
    title = "Monthly score and first difference" if full else "Historical coverage incomplete — do not read as a trend"
    fig.suptitle(f"Macro-SaFe | {title}\n"
                 f"{rows[0]['month_end'][:7]} to {rows[-1]['month_end'][:7]} | "
                 f"{count}/{len(rows)} scores, {slopes} verified monthly differences")
    if not full:
        top.text(.03, .12, "Shaded months have no verified month-end observation",
                 transform=top.transAxes, color="#475569", fontsize=9)
    fig.savefig(out / MONTHLY_PNGS[0], dpi=150)
    plt.close(fig)

    fig, macro = plt.subplots(figsize=(13, 6), layout="constrained")
    macro_series(macro, "macro_score", "#111827", "Macro-SaFe")
    macro.set_ylabel("Macro-SaFe score (0–100)")
    macro.set_ylim(0, 100)
    macro.grid(axis="y", alpha=.18)
    macro.set_xticks(ticks, dates, rotation=30)
    right = macro.twinx()
    for bank, color in zip(BANKS, ("#0072b2", "#d55e00", "#007d5c", "#7c3aed", "#b35a00")):
        horizons = sorted({r[bank + "_target_date"] for r in rows} - {""})
        for i, horizon in enumerate(horizons):
            key = bank + "_target"
            ys = [float(r[key]) if r[bank + "_target_date"] == horizon else float("nan") for r in rows]
            right.step(x, ys, where="post", color=color, linestyle=("-", "--", ":")[i % 3],
                       marker=".", label=LABELS_EN[bank] if i == 0 else "_nolegend_")
    right.set_ylabel("Published year-end targets (index points)")
    a, al = macro.get_legend_handles_labels()
    b, bl = right.get_legend_handles_labels()
    macro.legend(a + b, al + bl, loc="lower center", bbox_to_anchor=(.5, 1.02), ncol=3, fontsize=8)
    fig.suptitle(f"Month-end comparison | {count}/{len(rows)} Macro-SaFe scores available\n"
                 "Published targets, not returns; each target year plotted separately")
    fig.savefig(out / MONTHLY_PNGS[1], dpi=150)
    plt.close(fig)
