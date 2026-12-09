# 最後修改日期時間（台灣時間）：2026/10/20 10:12｜版本：V70-3-27 build adapter v4.0（逐季表凍結前兩欄、移除重複表與欄位、放大圖表）｜檔案名稱：build_daily_v703_site.py
"""Build the V70-3-27 feed from 18 core records and 8 supplement inputs."""
import argparse
import csv
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
import gzip
import html
import json
import math
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse

try:
    from v70_chart_viewer import VIEWER_MARKUP, add_viewer_script
except ModuleNotFoundError:
    from scripts.v70_chart_viewer import VIEWER_MARKUP, add_viewer_script

try:
    from v703_rolling_history import embed_history, history_payload, observation_summary
except ModuleNotFoundError:
    from scripts.v703_rolling_history import embed_history, history_payload, observation_summary
try:
    from v703_cpi_availability import previous_valid_cpi, valid_cpi_carry, CARRY_POLICY, valid_official_gap, REASON as CPI_REASON, NOTICE as CPI_NOTICE, CALCULATION_POLICY as CPI_CALCULATION_POLICY
except ModuleNotFoundError:
    from scripts.v703_cpi_availability import previous_valid_cpi, valid_cpi_carry, CARRY_POLICY, valid_official_gap, REASON as CPI_REASON, NOTICE as CPI_NOTICE, CALCULATION_POLICY as CPI_CALCULATION_POLICY
try:
    from v703_hlw_carry import mark_hlw_carry, valid_hlw_carry, NOTICE as HLW_NOTICE
except ModuleNotFoundError:
    from scripts.v703_hlw_carry import mark_hlw_carry, valid_hlw_carry, NOTICE as HLW_NOTICE

SUPPLEMENT_IDS = frozenset((
    "s05", "m06_rate", "m06_inf", "m06_rstar",
    "m06_output_gap", "m03_qqq", "m03_spy", "m03_vt",
))
DUPLICATE_ID = "s03"
MACRO_CONFIG_IDS = (
    "m07", "m01", "m06", "m06_rate", "m06_inf", "m06_rstar",
    "m06_output_gap", "m08", "m03_qqq", "m03_spy",
    "m03_vt", "m02", "m04", "m05", "m09", "m10", "s05", "m12",
    "m13", "m17", "m14", "m15", "m16", "m18", "m19", "m20",
)
M06_COMPONENTS = ("m06_rate", "m06_inf", "m06_rstar", "m06_output_gap")
M06_SUPPORT_ONLY = frozenset(M06_COMPONENTS)
SCORING_IDS = frozenset(set(MACRO_CONFIG_IDS) - M06_SUPPORT_ONLY)
MONTHLY = frozenset(("m04", "m05", "m15", "m18", "m19", "m20", "m06_inf"))
QUARTERLY = frozenset(("m06_rstar", "m06_output_gap", "m06"))
SLOW_MONTHLY = frozenset(("m16",))
WEEKLY = frozenset(("m14",))
VALUATION_REFERENCE = frozenset(("m03_qqq", "m03_spy", "m03_vt"))
OFFICIAL_RELEASE_CALENDAR_PATH = "data/v703_official_monthly_release_calendar.json"
OFFICIAL_CALENDAR_DOMAINS = frozenset(("www.bls.gov", "www.ismworld.org", "fred.stlouisfed.org"))
ACCEPTED_STATUS = frozenset(("OK", "USABLE"))
CANDIDATE_STATUSES = frozenset(("FOUND", "NOT_FOUND", "BLOCKED", "METRIC_MISMATCH"))
QUARTERLY_RESEARCH_DIR = Path(__file__).resolve().parents[1] / "experiments" / "macro-safety-monthly-research" / "quarterly_12charts_consensus_20261020"
try:
    from monthly_research.v70_month_end import BANKS as MONTH_END_BANKS, MONTHLY_PUBLIC, MONTHLY_CSV
except ModuleNotFoundError:
    from scripts.monthly_research.v70_month_end import BANKS as MONTH_END_BANKS, MONTHLY_PUBLIC, MONTHLY_CSV

try:
    from monthly_research.spy_tradingview_widget import education_layout, widget_markup as spy_widget_markup
except ModuleNotFoundError:
    from scripts.monthly_research.spy_tradingview_widget import education_layout, widget_markup as spy_widget_markup

RESEARCH_CHARTS = {
    "macro_raw.png": "Macro-SaFe_原始值_SP500後3M.png",
    "macro_diff.png": "Macro-SaFe_季度微分_SP500後3M.png",
    "goldman_raw.png": "高盛_原始值_SP500後3M.png",
    "goldman_diff.png": "高盛_季度微分_SP500後3M.png",
    "bofa_raw.png": "美國銀行_原始值_SP500後3M.png",
    "bofa_diff.png": "美國銀行_季度微分_SP500後3M.png",
    "morgan_stanley_raw.png": "摩根士丹利_原始值_SP500後3M.png",
    "morgan_stanley_diff.png": "摩根士丹利_季度微分_SP500後3M.png",
    "ubs_raw.png": "瑞銀_原始值_SP500後3M.png",
    "ubs_diff.png": "瑞銀_季度微分_SP500後3M.png",
    "jpm_raw.png": "摩根大通_原始值_SP500後3M.png",
    "jpm_diff.png": "摩根大通_季度微分_SP500後3M.png",
    "overview.png": "總覽_左原始值右季度微分_含共識統計.png",
}
QUARTERLY_DATA = "十二圖與共識統計_逐季資料.csv"
QUARTERLY_CONSENSUS = "季度偏多偏空共識統計.csv"
QUARTERLY_MONTHLY_OVERLAY = "季度月更快照.json"


def _valid_png(path):
    return path.is_file() and path.stat().st_size >= 8 and path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def copy_research_charts(dest, source_dir=None):
    """Copy the fixed 12 quarterly charts, overview, and source tables."""
    source_dir = Path(source_dir) if source_dir else QUARTERLY_RESEARCH_DIR
    output_dir = Path(dest) / "v70-research-charts"
    missing = [name for name in RESEARCH_CHARTS.values() if not _valid_png(source_dir / name)]
    missing += [name for name in (QUARTERLY_DATA, QUARTERLY_CONSENSUS) if not (source_dir / name).is_file()]
    if missing:
        raise ValueError("Quarterly research chart assets missing or invalid: " + ", ".join(missing))
    output_dir.mkdir(parents=True, exist_ok=True)
    for output_name, source_name in RESEARCH_CHARTS.items():
        shutil.copyfile(source_dir / source_name, output_dir / output_name)
    for name in (QUARTERLY_DATA, QUARTERLY_CONSENSUS):
        shutil.copyfile(source_dir / name, output_dir / name)
    monthly = [source_dir / name for name in MONTHLY_PUBLIC]
    if any(p.exists() for p in monthly):
        if not (all(p.is_file() for p in monthly) and all(_valid_png(p) for p in monthly[:2])):
            raise ValueError("Incomplete monthly research assets")
        for path in monthly:
            shutil.copyfile(path, output_dir / path.name)
    return output_dir, False


def _month_end_markup(source_dir):
    path = source_dir / MONTHLY_CSV
    if not path.exists():
        return ""
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError("Empty month-end comparison")
    esc = html.escape
    label = {
        "no_published_target": "未見可用預估", "horizon_change": "目標年度換檔",
        "updated_same_horizon": "本月同期限修正", "reconfirmed_same_horizon": "本月重申，點位不變",
        "new_source_no_prior_month_comparison": "本月發布，無上月可比值",
        "carried_forward_no_new_release": "沿用，無新版",
    }
    scores = sum(bool(row["macro_score"]) for row in rows)
    changes = sum(bool(row["macro_change_points"]) for row in rows)
    gap = (f'缺 {len(rows) - scores} 個月，歷史尚未補齊。缺月不補值、不跨月連線；不可視為完整趨勢。'
           if scores < len(rows) else '期間分數已齊。')
    figures = []
    for name, caption in (("macro_monthly.png", "Macro-SaFe｜月底體質分與逐月微分"),
                          ("five_banks_month_end.png", "月底對照｜Macro-SaFe 與五家已發布目標")):
        figures.append(f'<figure><figcaption>{caption}</figcaption>'
                       f'<a class="v70-zoom-chart" href="v70-research-charts/{name}" target="_blank" rel="noopener noreferrer">'
                       f'<img src="v70-research-charts/{name}" alt="{caption}" loading="lazy" class="w-full h-auto rounded-lg"></a></figure>')
    cells = []
    for row in reversed(rows):
        for bank, bank_name in MONTH_END_BANKS.items():
            if not row[bank + "_target"]:
                continue
            status = esc(label[row[bank + "_status"]])
            target = esc(row[bank + "_target"] or "NA")
            end = esc(row[bank + "_target_date"] or "NA")
            source_date = esc(row[bank + "_source_date"] or "NA")
            delta = esc(row[bank + "_target_revision_points"] or "NA")
            url = row[bank + "_source_url"]
            source = (f'<a class="underline text-cyan-200" href="{esc(url, quote=True)}">{source_date}</a>'
                      if urlparse(url).scheme == "https" else source_date)
            vals = (esc(row["month_end"]), esc(bank_name), target, end, source, status, delta)
            cells.append("<tr>" + "".join(f'<td class="px-2 py-1 whitespace-nowrap">{v}</td>' for v in vals) + "</tr>")
    last = rows[-1]
    last_month, score, change = (esc(last[k] or "NA") for k in ("month_end", "macro_score", "macro_change_points"))
    observation = esc(last["macro_observation_date"] or "NA")
    headings = ("月底", "機構", "目標點位", "目標日", "發布日／來源", "狀態", "同期限修正點數")
    return (
        '<div id="v70-month-end-comparison" class="my-6 p-4 rounded-xl border border-cyan-700">'
        '<h3 class="text-lg font-bold text-cyan-200">M‑SaFe 月度資料與五家機構月底對照</h3>'
        f'<p>{esc(rows[0]["month_end"][:7])} 至 {esc(last_month[:7])}：'
        f'已核實 {scores}／{len(rows)} 個月底分數，共 {changes} 筆逐月微分。{gap}</p>'
        f'<p>最新已結月底：{last_month}。正式月分數：{score}（紐約觀察日 {observation}）；較前月變化：{change} 分。</p>'
        '<p>以紐約月底為共同截點，取同月最後可核實的正式分數，缺月留空；不混用季度研究分數。'
        '五家只使用當時已發布的目標，沒新版標沿用，不當修正；換目標年度斷線。</p>'
        '<p>逐月微分＝本月體質分減前一個月體質分（分數點／月）；兩月皆有同口徑分數才計算。季度圖獨立保留。</p>'
        '<p>圖上採雙軸：M‑SaFe 分數與各家公開目標點位。新月圖未使用尚未取得公開展示授權的'
        '標普月末現價，故不算月度隱含報酬；也不將股價變動誤認為機構修正。</p>'
        f'<div class="grid grid-cols-1 2xl:grid-cols-2 gap-5">{"".join(figures)}</div>'
        f'<p><a class="underline text-cyan-200" href="v70-research-charts/{MONTHLY_CSV}" download>下載月度分數與機構原始資料 CSV</a></p>'
        '<details><summary>展開五家來源、目標及修正紀錄</summary>'
        '<div class="overflow-x-auto"><table class="min-w-full text-xs"><thead><tr>'
        + "".join(f'<th class="px-2 py-1 whitespace-nowrap">{h}</th>' for h in headings)
        + f'</tr></thead><tbody>{"".join(cells)}</tbody></table></div></details></div>')


def _quarterly_chart_markup(template, source_dir=None):
    """Render the fixed quarterly chart set, consensus, and complete value table."""
    section_start = template.find('<section id="v703-research-charts"')
    section_end = template.find("</section>", section_start)
    if section_start < 0 or section_end < 0:
        raise ValueError("Canonical HTML is missing the quarterly research section")
    source_dir = Path(source_dir) if source_dir else QUARTERLY_RESEARCH_DIR
    with (source_dir / QUARTERLY_DATA).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    with (source_dir / QUARTERLY_CONSENSUS).open(encoding="utf-8-sig", newline="") as f:
        consensus = list(csv.DictReader(f))
    date_key = "季度觀察交易日"
    dated = [dt.date.fromisoformat(r[date_key]) for r in rows]
    if len(rows) < 28 or dated != sorted(set(dated)) or [r[date_key] for r in consensus] != [r[date_key] for r in rows]:
        raise ValueError("Quarterly tables must contain aligned, ordered and unique dated rows")
    pending = [r[date_key] for r in rows if r.get("報酬成熟狀態") == "未成熟"]
    maturity_note = (
        f"最近一筆尚無可刊登的後三個月報酬：{html.escape(pending[-1])}，保留 NA。"
        if pending else "目前各列均有後三個月報酬。"
    )

    def cell(value):
        value = (value or "").strip()
        if value in ("", "NA", "N/A"):
            return "NA"
        try:
            number = float(value)
        except ValueError:
            return html.escape(value)
        return f"{number:,.2f}" if math.isfinite(number) else "NA"

    overlay = ""
    live_path = source_dir / QUARTERLY_MONTHLY_OVERLAY
    if live_path.is_file():
        live = json.loads(live_path.read_text(encoding="utf-8"))
        if live.get("schema") != "v70-quarterly-monthly-overlay-v1":
            raise ValueError("Invalid quarterly live overlay")
        labels = {"goldman": "高盛", "jpm": "摩根大通", "morgan_stanley": "摩根士丹利",
                  "bofa": "美銀", "ubs": "瑞銀"}
        banks = live["banks"]
        if not set(banks) <= set(labels):
            raise ValueError("Unexpected institution in live overlay")
        def escape(s):
            return html.escape(str(s), quote=True)
        bullets = []
        for key, label in labels.items():
            if key not in banks:
                continue
            row = banks[key]
            if urlparse(row["source_url"]).scheme != "https":
                raise ValueError("Live overlay source must be HTTPS")
            pts = f'{float(row["points"]):,.0f}'
            label_source = "路透彙整" if key == "jpm" and urlparse(row["source_url"]).hostname == "finance.yahoo.com" else "來源"
            bullets.append(f'<li>{label}：{pts} 點（目標日 {escape(row["target_date"])}；'
                           f'來源日期 {escape(row["source_date"])}，<a class="underline" href="{escape(row["source_url"])}">{label_source}</a>）</li>')
        macro = live["macro"]
        kind = "本月更新，沿原季度公式" if macro["kind"] == "monthly_original_method" else "沿用最後核實季度值，未以舊值冒充本月新值"
        macro_line = (f'Macro-SaFe：{cell(macro["score"])} 分；季度微分 {cell(macro["slope"])} 分／季'
                      f'（資料日 {escape(macro["date"])}；{kind}）')
        if macro["kind"] == "monthly_original_method" and macro.get("neutral_slots"):
            fields = "、".join(escape(slot) for slot in macro["neutral_slots"])
            macro_line += (f'。實測 {int(macro["measured_count"])}/{int(macro["indicator_count"])} 欄；'
                           f'{fields} 無正式測值，僅在計分時按原公式以中性 5 分處理。')
        overlay = ('<div id="v70-quarterly-monthly" class="my-4 p-4 rounded-lg border border-emerald-800">'
                   '<h3 class="font-bold text-emerald-200">月更追蹤｜不覆寫歷史季度</h3>'
                   f'<p>{macro_line}</p><ul class="mt-2 text-sm">{"".join(bullets)}</ul></div>')

    source_headings = list(rows[0])
    frozen_headings = ("季度觀察交易日", "SP500後3個月價格報酬_pct")
    omitted_headings = {"三個月目標日", "後三個月取價交易日", "報酬成熟狀態"}
    if not set(frozen_headings).issubset(source_headings):
        raise ValueError("Quarterly value table is missing its two frozen columns")
    headings = [*frozen_headings, *(h for h in source_headings if h not in frozen_headings and h not in omitted_headings)]
    # Fixed widths make the second sticky column start exactly at the first
    # column's right edge, including on narrow phone screens.
    sticky_widths = {headings[0]: "8rem", headings[1]: "6rem"}
    def sticky_style(heading, header=False):
        if heading not in sticky_widths:
            return ""
        index = headings.index(heading)
        left = "0" if index == 0 else sticky_widths[headings[0]]
        z = 30 if header else 20
        background = "#1e293b" if header else "#0f172a"
        width = sticky_widths[heading]
        wrap = ";white-space:normal;overflow-wrap:anywhere;vertical-align:top" if header else ""
        return f' style="position:sticky;left:{left};z-index:{z};box-sizing:border-box;width:{width};min-width:{width};max-width:{width};background-color:{background}{wrap}"'
    head = "".join(
        f'<th class="border border-slate-600 px-2 py-1 whitespace-nowrap"{sticky_style(h, True)}>{html.escape(h)}</th>'
        for h in headings
    )
    body = "\n".join('<tr>' + ''.join(
        f'<td class="border border-slate-700 px-2 py-1 whitespace-nowrap"{sticky_style(h)}>{cell(row.get(h))}</td>'
        for h in headings
    ) + '</tr>' for row in rows)
    plot_order = [
        ("Macro-SaFe", "macro_raw.png", "macro_diff.png"),
        ("高盛", "goldman_raw.png", "goldman_diff.png"),
        ("美國銀行", "bofa_raw.png", "bofa_diff.png"),
        ("摩根士丹利", "morgan_stanley_raw.png", "morgan_stanley_diff.png"),
        ("瑞銀", "ubs_raw.png", "ubs_diff.png"),
        ("摩根大通", "jpm_raw.png", "jpm_diff.png"),
    ]
    figures = []
    for label, raw, diff in plot_order:
        for kind, name, caption in (("原始值", raw, f"{label}｜原始值"), ("季度微分", diff, f"{label}｜季度微分")):
            figures.append(f'''<figure class="rounded-xl border border-slate-700 bg-slate-950/70 p-2"><figcaption class="text-sm font-semibold text-slate-100 mb-2">{caption}</figcaption><a class="v70-zoom-chart" href="v70-research-charts/{name}" target="_blank" rel="noopener noreferrer"><img src="v70-research-charts/{name}" alt="{label}{kind}與 S&amp;P 500 後三個月實際報酬季度研究圖" loading="lazy" decoding="async" class="w-full h-auto rounded-lg"></a></figure>''')
    overview = '<figure class="rounded-xl border border-slate-700 bg-slate-950/70 p-2"><figcaption class="text-sm font-semibold text-slate-100 mb-2">六組訊號總覽｜原始值與季度微分</figcaption><a class="v70-zoom-chart" href="v70-research-charts/overview.png" target="_blank" rel="noopener noreferrer"><img src="v70-research-charts/overview.png" alt="Macro-SaFe 與五大機構原始值和季度微分總覽，均搭配標普後三個月實際報酬" loading="lazy" decoding="async" class="w-full h-auto rounded-lg"></a></figure>'
    section = f'''<section id="v703-research-charts" class="max-w-6xl mx-auto px-3 py-6 mt-6 rounded-2xl border border-emerald-800 bg-slate-900/70" aria-labelledby="v703-research-charts-title">
<h2 id="v703-research-charts-title" class="text-xl font-bold text-emerald-200 mb-2">📈 Macro-SaFe 與五大機構季度研究圖表及數值</h2>
<p class="text-sm leading-7 text-slate-300 mb-2">六組訊號各含原始值及季度微分，共 12 張圖；每張僅搭配同一口徑的 S&amp;P 500 後三個月實際價格報酬，另附總覽圖。機構年底目標隱含報酬與三個月實際報酬期間不同，僅供研究觀察，不代表預測命中率或投資指示。</p>
<p class="text-xs leading-6 text-amber-200 mb-5">最後季度觀察為 {dated[-1].isoformat()}，不代表最新月度走勢。季度序列為研究候選資料，Macro-SaFe 歷史分數並非正式月度分數；正式月資料只保留真實驗證分數，缺值維持 NA，季度資料不插值成月資料。{maturity_note}五家機構共識家數不包含 Macro-SaFe；原始缺值及無前季值的微分不補值。</p>
{spy_widget_markup()}
{_month_end_markup(source_dir)}
{overlay}
{VIEWER_MARKUP}
<div class="grid grid-cols-1 2xl:grid-cols-2 gap-5">{''.join(figures)}{overview}</div>
<h3 class="text-lg font-bold text-emerald-200 mt-8 mb-2">完整逐季數值表（{len(rows)} 季）</h3>
<p class="text-xs text-slate-300 mb-2">水平滑動可檢視全部欄位。原始 CSV：<a class="underline text-cyan-200" href="v70-research-charts/{QUARTERLY_DATA}" download>下載逐季數值資料</a>；<a class="underline text-cyan-200" href="v70-research-charts/{QUARTERLY_CONSENSUS}" download>下載共識統計</a>。</p>
<div class="overflow-x-auto rounded-lg max-w-full" style="overflow-x:auto;position:relative;max-width:100%;-webkit-overflow-scrolling:touch"><table class="w-max min-w-full text-xs text-slate-200" style="width:max-content;min-width:100%;border-collapse:separate;border-spacing:0"><thead class="bg-slate-800"><tr>{head}</tr></thead><tbody>{body}</tbody></table></div></section>'''
    return add_viewer_script(template[:section_start] + section + template[section_end + len("</section>"):])


def show_latest_wallstreet_forecasts(page, source_dir=None):
    """Place the latest like-for-like targets above the unchanged archive table."""
    src = Path(source_dir) if source_dir else QUARTERLY_RESEARCH_DIR
    overlay = src / QUARTERLY_MONTHLY_OVERLAY
    if not overlay.is_file():
        return page
    live = json.loads(overlay.read_text(encoding="utf-8"))
    if live.get("schema") != "v70-quarterly-monthly-overlay-v1":
        raise ValueError("Invalid Wall Street forecast source")
    banks = live["banks"]
    labels = {"goldman": "高盛", "jpm": "摩根大通", "morgan_stanley": "摩根士丹利",
              "bofa": "美國銀行", "ubs": "瑞銀財管"}
    if not banks or not set(banks) <= set(labels):
        return page
    year = max(dt.date.fromisoformat(row["target_date"]).year for row in banks.values())
    cells = []
    for key, label in labels.items():
        row = banks.get(key)
        if not row or dt.date.fromisoformat(row["target_date"]) != dt.date(year, 12, 31):
            cells.append(f'<tr><th scope="row" class="p-2 text-left">{label}</th>'
                         '<td colspan="2" class="p-2">本年正式點位待核</td></tr>')
            continue
        points = float(row["points"])
        if not math.isfinite(points) or points <= 0:
            raise ValueError("Invalid Wall Street target")
        date = dt.date.fromisoformat(row["source_date"]).isoformat()
        source = urlparse(row["source_url"])
        if source.scheme != "https" or not source.hostname or source.username or source.password:
            raise ValueError("Invalid Wall Street source URL")
        source_label = "路透彙整" if key == "jpm" and source.hostname == "finance.yahoo.com" else "來源"
        link = html.escape(row["source_url"], quote=True)
        cells.append(f'<tr class="border-b border-slate-600"><th scope="row" class="p-2 text-left">{label}</th>'
                     f'<td class="p-2 text-right tabular-nums whitespace-nowrap">{points:,.0f}</td>'
                     f'<td class="p-2"><time datetime="{date}">{date}</time> '
                     f'<a class="underline" href="{link}" rel="noopener noreferrer">{source_label}</a></td></tr>')
    old_asof = re.search(r'<div id="v703-wallstreet-asof"[^>]*>(.*?)</div>', page, re.S)
    old_year = re.search(r"統一比較\s*(\d{4})\s*年底", old_asof.group(1)) if old_asof else None
    archive_label = f"{old_year.group(1)} 年底預測" if old_year else "先前預測"
    section = (f'<section id="v703-wallstreet-latest" class="my-3 text-sm" aria-label="{year} 年底標普 500 目標">'
               f'<h4 class="font-bold text-cyan-200">{year} 年底｜最新五家預測</h4>'
               '<p class="text-xs text-slate-300">標普 500 指數點位。日期為各家採用的來源日期。</p>'
               '<table class="w-full text-left"><thead><tr><th class="p-2">機構</th>'
               '<th class="p-2 text-right">目標點位</th><th class="p-2">來源日期</th></tr></thead>'
               f'<tbody>{"".join(cells)}</tbody></table>'
               f'<h4 class="font-bold text-slate-300 mt-5 mb-1">{archive_label}｜歷史對照</h4></section>')
    marker = '<section id="v703-wallstreet-latest"'
    start = page.find(marker)
    if start >= 0:
        end = page.index("</section>", start) + len("</section>")
        if page.find(marker, end) >= 0:
            raise ValueError("Duplicate latest forecast section")
        return page[:start] + section + page[end:]
    old = '<div id="v703-wallstreet-asof"'
    at = page.find(old)
    if at < 0:
        raise ValueError("Wall Street archive anchor missing")
    return page[:at] + section + page[at:]


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _days_old(observation, today):
    d = dt.date.fromisoformat(observation)
    return (today - d).days, d


def _official_release_calendar(path, today):
    """Check source-backed next-release timestamps; reject stale or invented calendar overrides."""
    raw = _read(path)
    if raw.get("schema") != "V70.3/monthly-official-release-calendar-v1":
        raise ValueError("Monthly release calendar: wrong schema")
    checked = dt.datetime.fromisoformat(raw["checked_at_utc"].replace("Z", "+00:00"))
    # Historical verified calendars remain auditable, but may only certify the
    # exact observation month while now < the official next-release timestamp.
    # An old calendar must never block a *newer* current observation month.
    if checked.tzinfo is None or checked.date() > today:
        raise ValueError("Monthly release calendar: verification date outside valid window")
    result = {}
    for key, info in raw.get("items", {}).items():
        if key not in MONTHLY - {"m06_inf"}:
            raise ValueError(f"Monthly release calendar: unexpected key {key}")
        month = info["observation_month"]
        if not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])", month):
            raise ValueError(f"{key}: invalid observation month")
        observed = dt.date.fromisoformat(month + "-01")
        published = dt.date.fromisoformat(info["publication_date"])
        upcoming = dt.datetime.fromisoformat(info["next_release_at_utc"].replace("Z", "+00:00"))
        if (upcoming.tzinfo is None or not observed <= published <= today
                or not published < upcoming.date() <= observed + dt.timedelta(days=105)):
            raise ValueError(f"{key}: implausible release schedule")
        parsed = urlparse(info["calendar_source_url"])
        if parsed.scheme != "https" or parsed.hostname not in OFFICIAL_CALENDAR_DOMAINS:
            raise ValueError(f"{key}: untrusted release calendar source")
        result[key] = dict(info)
    return result


def _published_release_calendar(releases):
    """Keep the existing browser expiry field bounded by the source reread."""
    result = dict(releases)
    row = releases.get("m18")
    if row and row.get("release_time_basis") == "FRED_LIVE_SAME_OBSERVATION_WITH_UPSTREAM_BLS_CUTOFF":
        try:
            upstream = _aware_time(row["next_release_at_utc"])
            reread_expiry = _aware_time(row["fred_series_verified_at_utc"]) + dt.timedelta(hours=26)
        except (KeyError, TypeError, ValueError):
            result.pop("m18")  # malformed evidence must not extend the browser's validity
        else:
            result["m18"] = dict(row, upstream_bls_cutoff_utc=row["next_release_at_utc"],
                 next_release_at_utc=min(upstream, reread_expiry).isoformat().replace("+00:00", "Z"),
                 browser_deadline_is_publication_time=False)
    return result


POLICY_VERIFICATION_HOURS = 26
POLICY_SCHEMA = "fed-target-evidence-v1"


def _aware_time(value):
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timezone required")
    return parsed.astimezone(dt.timezone.utc)


def _validate_policy(item, today, now_utc):
    """Validate an effective policy using bounded, value-bound current evidence."""
    try:
        if now_utc is None or now_utc.tzinfo is None:
            raise ValueError("aware verification clock required")
        if item.get("policy_schema") != POLICY_SCHEMA:
            raise ValueError("policy schema required")
        effective = dt.date.fromisoformat(item["effective_date"])
        published = dt.date.fromisoformat(item["publication_date"])
        if effective > today or published > today or published > effective:
            raise ValueError("future/inconsistent policy dates")
        if item["observation_date"] != item["effective_date"]:
            raise ValueError("observation must preserve policy effective date")
        retrieved = _aware_time(item["retrieval_time"])
        verified = _aware_time(item["last_verified_at"])
        if not retrieved <= verified <= now_utc:
            raise ValueError("retrieval/verification clock order")
        if max((now_utc - verified).total_seconds(), (now_utc - retrieved).total_seconds()) >= POLICY_VERIFICATION_HOURS * 3600:
            raise ValueError("policy verification expired")
        if published > retrieved.astimezone(dt.timezone(dt.timedelta(hours=8))).date():
            raise ValueError("retrieval precedes publication")
        if item.get("unit") != "%":
            raise ValueError("target rate unit must be percent")
        bounds = []
        for name in ("lower_bound", "upper_bound"):
            bound = item[name]
            value = bound["value"]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("numeric target bound required")
            if bound["effective_date"] != item["effective_date"]:
                raise ValueError("target bounds effective dates differ")
            bounds.append(value)
        if not 0 <= bounds[0] <= bounds[1] <= 100:
            raise ValueError("invalid target interval")
        if abs(float(item["value"]) - sum(bounds) / 2) > 1e-9:
            raise ValueError("target midpoint mismatch")
        ev = item["source_evidence"]
        parsed = urlparse(ev["url"])
        if (parsed.scheme != "https" or parsed.hostname not in
                {"www.federalreserve.gov", "fred.stlouisfed.org", "alfred.stlouisfed.org"}
                or parsed.username or parsed.password):
            raise ValueError("official policy source required")
        if ev["url"] != item["source_url"] or ev["checked_at"] != item["last_verified_at"]:
            raise ValueError("evidence source/time mismatch")
        if ev.get("result") != "CURRENT_CONFIRMED" or not str(ev.get("excerpt", "")).strip():
            raise ValueError("current-policy evidence required")
        if not re.fullmatch(r"[0-9a-f]{64}", ev.get("response_sha256", "")):
            raise ValueError("retrieved evidence digest required")
        for field in ("effective_date", "publication_date", "lower_bound", "upper_bound", "value"):
            if ev[field] != item[field]:
                raise ValueError("evidence binding mismatch: " + field)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        return ["m06_rate: " + str(exc)]
    return []


def _m06_component_issues(inputs, today, releases, now_utc):
    issues = []
    for key in M06_COMPONENTS:
        issues.extend(_validate(key, inputs.get(key), today, releases, now_utc))
        issues.extend(_validate_candidate_checks(key, inputs.get(key)))
    return issues


def _scoring_source_diagnostics(inputs, scoring_valid):
    """Explain failed scoring inputs without changing validation or source values."""
    diagnostics = []
    for key in sorted(SCORING_IDS - scoring_valid):
        item = inputs.get(key) or {}
        diagnostic = {"id": key, "label": item.get("label", key),
                      "status": item.get("status", "MISSING"),
                      "observationDate": item.get("observation_date"),
                      "code": "SCORING_INPUT_INVALID"}
        # A provider can respond successfully while lacking the exact YoY base.
        # Do not infer an official publication outage or substitute another month.
        errors = [str(item.get("retrieval_error", "")), str(item.get("error", ""))]
        attempts = item.get("source_attempts") or {}
        if isinstance(attempts, dict):
            for attempt in attempts.get("CPILFESL", []):
                if isinstance(attempt, dict) and attempt.get("result") == "FAILED":
                    errors.append(str(attempt.get("error", "")))
        if key == "m05":
            periods = sorted(set(re.findall(
                r"Insufficient CPILFESL history; missing (\d{4}-(?:0[1-9]|1[0-2]))\b",
                "\n".join(errors))))
            if periods:
                diagnostic.update(code="CPI_YOY_BASE_PERIOD_MISSING", missingBasePeriods=periods,
                    sourceUrl="https://fred.stlouisfed.org/series/CPILFESL",
                    message="Core CPI 年增率缺少去年同月基期 " + "、".join(periods)
                    + "；無法計算本期年增率，禁止以月增率、其他月份或舊值替代。")
        diagnostics.append(diagnostic)
    return diagnostics


def _cpi_data_only_eligible(missing, valid_config, scoring_valid, problems, evidence, now):
    return (not missing and set(MACRO_CONFIG_IDS)-valid_config == {'m05'}
            and SCORING_IDS-scoring_valid == {'m05'}
            and bool(problems) and all(problem.startswith('m05:') for problem in problems)
            and valid_official_gap(evidence, now))


def _validate(key, item, today, releases=None, now_utc=None):
    problems = []
    if not isinstance(item, dict):
        return [f"{key}: record not object"]
    if key == "m14":
        try:
            try:
                from m14_holiday_rrp import validate_item
            except ModuleNotFoundError:
                from scripts.m14_holiday_rrp import validate_item
            validate_item(item, now_utc)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            problems.append("m14: invalid holiday evidence: " + str(exc))
    if item.get("status") not in ACCEPTED_STATUS:
        problems.append(f"{key}: status {item.get('status')}")
    if key == "m05" and "carryForward" in item and not valid_cpi_carry(item, now_utc):
        problems.append("m05: invalid approved carry-forward evidence")
    hlw_carry = key == "m06_rstar" and valid_hlw_carry(item, now_utc)
    if key == "m06_rstar" and "carryForward" in item and not hlw_carry:
        problems.append("m06_rstar: invalid approved carry-forward evidence")
    value = item.get("value")
    if isinstance(value, bool) or value is None:
        problems.append(f"{key}: no numeric value")
    else:
        try:
            if not math.isfinite(float(value)):
                problems.append(f"{key}: nonfinite value")
        except (TypeError, ValueError):
            problems.append(f"{key}: invalid numeric value")
    date = item.get("observation_date")
    if not isinstance(date, str):
        problems.append(f"{key}: missing observation_date")
    else:
        try:
            age, obs = _days_old(date, today)
            if age < 0:
                problems.append(f"{key}: future observation")
            elif key == "m06_rate":
                problems.extend(_validate_policy(item, today, now_utc))
            elif key in QUARTERLY:
                if obs.month not in (3, 6, 9, 12) or obs != dt.date(obs.year, obs.month, (dt.date(obs.year + (obs.month == 12), obs.month % 12 + 1, 1) - dt.timedelta(days=1)).day):
                    problems.append(f"{key}: quarterly observation must use quarter-end date")
                # The derived row keeps the older component date for display.
                # The four constituent rows are validated independently.
                if age > 150 and key != "m06" and not hlw_carry:
                    problems.append(f"{key}: quarterly data over 150 days")
            elif key in MONTHLY:
                # Observation dates denote the reference month, not the report date.
                # Permit >46 days only when a verified official calendar confirms
                # that the NEXT release has not yet occurred.
                if age > 46 and not (key == "m05" and valid_cpi_carry(item, now_utc)):
                    release = (releases or {}).get(key)
                    next_at = (dt.datetime.fromisoformat(release["next_release_at_utc"].replace("Z", "+00:00"))
                               if release else None)
                    if (release is None or release["observation_month"] != obs.strftime("%Y-%m")
                            or now_utc is None or now_utc >= next_at):
                        problems.append(f"{key}: monthly data stale; no valid upcoming official release")
                    elif key == "m18" and release.get("release_time_basis") == "FRED_LIVE_SAME_OBSERVATION_WITH_UPSTREAM_BLS_CUTOFF":
                        try:
                            verified = _aware_time(release["fred_series_verified_at_utc"])
                            if (not dt.timedelta(0) <= now_utc - verified <= dt.timedelta(hours=26)
                                    or Decimal(str(item["value"])) != Decimal(release["fred_series_verified_value"])):
                                raise ValueError("expired or mismatched FRED evidence")
                        except (ValueError, TypeError, KeyError, InvalidOperation):
                            problems.append(f"{key}: monthly data stale; daily FRED reread missing or outdated")
            elif key in SLOW_MONTHLY:
                if age > 90:
                    problems.append(f"{key}: slow monthly data over 90 days")
            elif key in WEEKLY:
                if age > 12:
                    problems.append(f"{key}: weekly data over 12 days")
            elif key in VALUATION_REFERENCE:
                if age > 90:
                    problems.append(f"{key}: valuation reference over 90 days")
            else:
                workdays = sum((obs + dt.timedelta(days=n)).weekday() < 5 for n in range(1, age + 1))
                if workdays > 4:
                    problems.append(f"{key}: market data over 4 weekdays")
        except ValueError:
            problems.append(f"{key}: invalid observation_date")
    if not str(item.get("source_url") or "").startswith("https://"):
        problems.append(f"{key}: missing HTTPS source")
    if not str(item.get("method") or "").strip():
        problems.append(f"{key}: missing method")
    if item.get("status") == "USABLE" and not str(item.get("detail") or "").strip():
        problems.append(f"{key}: USABLE requires methodology detail")
    return problems


def _validate_candidate_checks(key, item):
    """Require four completed candidate-source checks on every 10:00 supplement row."""
    problems = []
    checks = item.get("candidate_checks") if isinstance(item, dict) else None
    if not isinstance(checks, list) or len(checks) != 4:
        return [f"{key}: candidate_checks must contain exactly four source checks"]
    for index, check in enumerate(checks, start=1):
        prefix = f"{key}: candidate_checks[{index}]"
        if not isinstance(check, dict):
            problems.append(f"{prefix} must be an object")
            continue
        if not str(check.get("site") or "").strip():
            problems.append(f"{prefix} missing site")
        if not str(check.get("url") or "").startswith("https://"):
            problems.append(f"{prefix} missing HTTPS URL")
        if not str(check.get("metric_or_horizon") or "").strip():
            problems.append(f"{prefix} missing metric_or_horizon")
        if check.get("status") not in CANDIDATE_STATUSES:
            problems.append(f"{prefix} status must be a completed candidate check")
        if not str(check.get("checked_at") or "").strip():
            problems.append(f"{prefix} missing checked_at")
    return problems


def _lei_history(src, latest):
    records = src.get("lei_history", [])
    if not isinstance(records, list) or len(records) != 3:
        raise ValueError("LEI_HISTORY_BLOCKED: need three explicitly sourced monthly YoY observations")
    records = sorted(records, key=lambda row: row.get("observation_date", ""))
    periods = []
    for row in records:
        date = dt.date.fromisoformat(row["observation_date"])
        if (date.day != 1 or row.get("status") not in ACCEPTED_STATUS
                or isinstance(row.get("value"), bool) or not isinstance(row.get("value"), (int, float))
                or not math.isfinite(row["value"]) or not -50 <= row["value"] <= 50
                or not str(row.get("source_url", "")).startswith("https://") or not row.get("method")):
            raise ValueError("LEI_HISTORY_BLOCKED: invalid date/value/source/method/status")
        periods.append(date.year * 12 + date.month)
    if periods[1] != periods[0] + 1 or periods[2] != periods[1] + 1:
        raise ValueError("LEI_HISTORY_BLOCKED: months must be consecutive and unique")
    if records[-1]["observation_date"] != latest["observation_date"] or abs(records[-1]["value"] - float(latest["value"])) > 1e-6:
        raise ValueError("LEI_HISTORY_BLOCKED: latest history must agree with m16")
    return records


def _git_blob_sha(path):
    data = Path(path).read_bytes()
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def _normalize(item, indicator_id=None):
    normalized = {
        "value": item.get("value"), "dataDate": item.get("observation_date"),
        "source": item.get("source_url", ""), "unit": item.get("unit", ""),
        "method": item.get("method", ""), "status": item.get("status", "MISSING"),
        "detail": item.get("detail", ""),
    }
    # Make the Sahm unit explicit without changing values or existing units.
    if indicator_id == "m18" and not normalized["unit"]:
        normalized["unit"] = "pp"
    for source, target in (("policy_schema", "policySchema"), ("effective_date", "effectiveDate"),
                           ("lower_bound", "lowerBound"), ("upper_bound", "upperBound"),
                           ("last_verified_at", "lastVerifiedAt"), ("source_evidence", "sourceEvidence")):
        if source in item:
            normalized[target] = item[source]
    if isinstance(item.get("candidate_checks"), list):
        normalized["candidateChecks"] = [dict(check) if isinstance(check, dict) else check
                                         for check in item["candidate_checks"]]
    if indicator_id in VALUATION_REFERENCE:
        # Carry independently checked quoted Forward/FY1 evidence from the eight-item
        # audit into the public feed. Keep the original check timestamp; do not
        # invent a new "verified now" time merely because a page was rebuilt.
        hits = []
        for check in item.get("candidate_checks", []):
            if (not isinstance(check, dict) or check.get("status") != "FOUND"
                    or check.get("url") != item.get("source_url")):
                continue
            label = str(check.get("metric_or_horizon") or "")
            if not re.search(r"forward|fy\s?1|next\s?12\s?months|未來12m|預估本益比", label, re.I):
                continue
            if re.search(r"\bTTM\b", label, re.I):
                continue
            try:
                same_value = math.isfinite(float(check["value"])) and abs(
                    float(check["value"]) - float(item["value"])) < 1e-9
                dt.datetime.fromisoformat(str(check["checked_at"]))
            except (KeyError, ValueError, TypeError):
                continue
            if same_value:
                hits.append(check)
        if hits:
            selected = max(hits, key=lambda r: r["checked_at"])
            normalized["lastVerifiedAt"] = selected["checked_at"]
            normalized["sourceEvidence"] = {
                "label": selected["metric_or_horizon"],
                "value": selected["value"],
                "source_url": selected["url"],
            }
    if "carryForward" in item:
        normalized["carryForward"] = item["carryForward"]
    if item.get("retrieval_time") is not None:
        normalized["retrievalTime"] = item["retrieval_time"]
    if item.get("publication_date") is not None:
        normalized["publicationDate"] = item["publication_date"]
    if item.get("vintage") is not None:
        normalized["vintage"] = item["vintage"]
    return normalized



def _wallstreet_five_verified(path, today):
    """Validate same-horizon, source-traced factual forecasts; not a scoring input."""
    forecast = _read(path)
    if forecast.get("schema") != "V70.3/wallstreet-five-forecast-v1":
        raise ValueError("WALLSTREET5: wrong source schema")
    ids = ("goldman", "jpm", "morgan", "bofa", "ubs")
    rows = forecast.get("forecasts")
    if not isinstance(rows, list) or [r.get("firm_id") for r in rows] != list(ids):
        raise ValueError("WALLSTREET5: must have exactly five fixed, ordered firms")
    checked = dt.date.fromisoformat(forecast["as_of_date"])
    if checked > today or checked < dt.date(2026, 1, 1):
        raise ValueError("WALLSTREET5: invalid verification date")
    cross = dt.date.fromisoformat(forecast["cross_check_date"])
    if cross > checked or not str(forecast.get("cross_check_source", "")).startswith("https://"):
        raise ValueError("WALLSTREET5: cross-check source/date invalid")
    for row in rows:
        if not isinstance(row.get("target"), int) or isinstance(row["target"], bool) or not 1000 <= row["target"] <= 20000:
            raise ValueError("WALLSTREET5: nonnumeric or implausible target " + row["firm_id"])
        when = dt.date.fromisoformat(row["publication_date"])
        horizon = dt.date.fromisoformat(row["horizon_end_date"])
        if when > checked or horizon < when or row["horizon_end_date"] != forecast["horizon_end_date"]:
            raise ValueError("WALLSTREET5: date/horizon mismatch " + row["firm_id"])
        if not str(row.get("source_url", "")).startswith("https://"):
            raise ValueError("WALLSTREET5: missing public source " + row["firm_id"])
        if not 10 <= len(str(row.get("summary") or "")) <= 280:
            raise ValueError("WALLSTREET5: requires original concise summary " + row["firm_id"])
    return forecast


def build(macro_path, supplement_path, html_path, dest, batch_time=None):
    src = _read(macro_path)
    base = src.get("items")
    if not isinstance(base, dict) or len(base) != 19 or DUPLICATE_ID not in base:
        raise ValueError("09h contract requires exactly 18 core indicators plus duplicate s03 = 19 fields")
    if set(base).intersection(SUPPLEMENT_IDS) or "m06" in base:
        raise ValueError("09h core data contains a supplement/derived key")
    extra = _read(supplement_path)
    records = extra.get("items", extra)
    if not isinstance(records, dict) or set(records) != SUPPLEMENT_IDS:
        raise ValueError("10h contract requires precisely eight raw supplement keys: " + ",".join(sorted(SUPPLEMENT_IDS)))
    if base["s03"].get("value") != base["m07"].get("value") or base["s03"].get("observation_date") != base["m07"].get("observation_date"):
        raise ValueError("s03 and m07 VIX value/date mismatch")

    now = batch_time or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Batch timestamp requires a time zone")
    now = now.astimezone(dt.timezone.utc)
    taipei = dt.timezone(dt.timedelta(hours=8))
    today = now.astimezone(taipei).date()
    official_releases = _official_release_calendar(OFFICIAL_RELEASE_CALENDAR_PATH, today)
    inputs = dict(base)
    inputs.update(records)
    if isinstance(inputs["m06_rstar"], dict) and "carryForward" not in inputs["m06_rstar"]:
        inputs["m06_rstar"] = mark_hlw_carry(inputs["m06_rstar"], now)
    # The raw October YoY remains unavailable; the scoring row explicitly carries September.
    evidence = inputs['m05'].get('official_unavailable')
    if valid_official_gap(evidence, now):
        archive = Path('data/audit/cpi_unavailable_20261110_series.csv.gz')
        inputs['m05'] = previous_valid_cpi(gzip.decompress(archive.read_bytes()), evidence, now)
    m06_children = [inputs[key] for key in M06_COMPONENTS]
    m06_issues = _m06_component_issues(inputs, today, official_releases, now)
    m06_ready = not m06_issues
    if m06_ready:
        fed, inflation, rstar, output_gap = (float(row["value"]) for row in m06_children)
        actual_gap = (fed - inflation) - rstar
        taylor_gap = 0.5 * (inflation - 2.0) + 0.5 * output_gap
        m06_value = actual_gap - taylor_gap
        m06_status = "USABLE" if any(row.get("status") == "USABLE" for row in m06_children) else "OK"
        m06_date = min(inputs[key]["observation_date"] for key in ("m06_rstar", "m06_output_gap"))
        m06_source = " | ".join(dict.fromkeys(row["source_url"] for row in m06_children))
        m06_detail = "V3=(Fed中點−未來12M通膨預期−HLW r*)−[0.5×(同一未來12M通膨預期−2)+0.5×實際GDP/潛在GDP缺口]；" + "; ".join(
            f"{key}={inputs[key]['value']}@{inputs[key]['observation_date']}" for key in M06_COMPONENTS
        )
    else:
        m06_value, m06_status, m06_date = None, "MISSING", None
        m06_source = " | ".join(dict.fromkeys(str(row.get("source_url", "")) for row in m06_children if isinstance(row, dict)))
        m06_detail = "m06 requires all four verified raw inputs; missing/invalid component"
    inputs["m06"] = {
        "value": m06_value, "observation_date": m06_date, "source_url": m06_source,
        "unit": "%pt", "method": "V70-3-27 m06 V3 derived from four dated inputs",
        "status": m06_status, "detail": m06_detail,
    }

    if inputs["m16"].get("status") not in ACCEPTED_STATUS:
        raise ValueError("LEI_HISTORY_BLOCKED: m16 must be verified before deriving m21")
    lei_history = _lei_history(src, inputs["m16"])
    calc_problems = list(m06_issues)
    for key in SUPPLEMENT_IDS:
        calc_problems.extend(_validate_candidate_checks(key, inputs[key]))
    missing = []
    valid_config = set()
    scoring_valid = set()
    for key in MACRO_CONFIG_IDS:
        row = inputs.get(key)
        if key in VALUATION_REFERENCE and isinstance(row, dict) and row.get("status") == "MISSING" and row.get("value") is None:
            missing.append(key)
            continue
        issues = _validate(key, row, today, official_releases, now)
        if issues:
            calc_problems.extend(issues)
            continue
        valid_config.add(key)
        if key in SCORING_IDS:
            scoring_valid.add(key)
    # The non-scoring transport rows still need provenance and freshness QA.
    for key, row in inputs.items():
        if key in MACRO_CONFIG_IDS:
            continue
        issues = _validate(key, row, today, official_releases, now)
        if issues:
            calc_problems.extend(issues)
    s05_value = inputs["s05"].get("value")
    if s05_value is None or not 0 <= float(s05_value) <= 100:
        calc_problems.append("s05: outside 0-100 or missing percentage")

    indicators = {key: _normalize(row, key) for key, row in inputs.items()}
    for key in VALUATION_REFERENCE:
        row = indicators.get(key, {})
        if not row.get("lastVerifiedAt") or not row.get("sourceEvidence"):
            calc_problems.append(key + ": Forward/FY1 evidence does not match verified candidate source/value")
    scoring_ready = not calc_problems and not missing and len(valid_config) == 26 and len(scoring_valid) == 22
    cpi_evidence = inputs['m05'].get('official_unavailable')
    data_only = not scoring_ready and _cpi_data_only_eligible(
        missing, valid_config, scoring_valid, calc_problems, cpi_evidence, now)
    if data_only:
        # Public data must never expose the old cached YoY as the new observation.
        indicators['m05'] = {'value':None, 'dataDate':'2026-10-01', 'unit':'%',
            'source':cpi_evidence['sourceUrl'], 'method':'BLS/FRED 官方同比基期缺失驗證',
            'status':'OFFICIAL_UNAVAILABLE', 'detail':CPI_NOTICE,
            'lastVerifiedAt':cpi_evidence['verifiedAtUtc'], 'officialUnavailable':cpi_evidence}
    carried = [key for key in ("m05", "m06_rstar") if "carryForward" in indicators[key]]
    notices = []
    if data_only:
        notices.append(CPI_NOTICE)
    elif scoring_ready and "m05" in carried:
        notices.append(inputs["m05"]["detail"])
    if (scoring_ready or data_only) and "m06_rstar" in carried:
        notices.append(HLW_NOTICE)
    feed = {
        "schema": "V70.3/family-macro-feed-v3",
        "asOf": now.isoformat().replace("+00:00", "Z"),
        "verification": {
            "ready": scoring_ready, "publicationReady": scoring_ready or data_only,
            "valid": len(valid_config), "totalRequired": 26,
            "independentIndicators": 25,
            "sources": ["09:00/18", "10:00/8"],
            "usableWithCaveat": sorted(key for key, row in inputs.items() if row.get("status") == "USABLE"),
            "transportFields": 26, "requiredScoringIndicators": 22,
            "requiredScoringIndicatorsValidated": len(scoring_valid),
            "missing": sorted(missing), "problems": calc_problems,
            "transportIndicators": len(indicators),
        },
        "publication": {"schema":"V70.3/publication-state-v1",
            "mode":"FORMAL" if scoring_ready else ("DATA_ONLY" if data_only else "BLOCKED"),
            "scoringAllowed":scoring_ready,
            "provisionalScoringAllowed":data_only,
            "calculationPolicy":CPI_CALCULATION_POLICY if data_only else (CARRY_POLICY if "carryForward" in inputs["m05"] else None),
            "carriedIndicators":carried,
            "excludedIndicators":["m05"] if data_only else [],
            "reason":CPI_REASON if data_only else (None if scoring_ready else "QUALITY_GATE_FAILED"),
            "notice":" ".join(notices) or ("資料完整，可正式計分。" if scoring_ready else "資料未通過品質檢查。")},
        "indicators": indicators, "news": [], "leiHistory": lei_history,
        "monthlyReleaseCalendar": {
            "schema": "V70.3/monthly-official-release-calendar-v1",
            "items": _published_release_calendar(official_releases),
        },
        "wallStreetFive": _wallstreet_five_verified("data/wallstreet5_forecasts.json", today),
        "derived": {"m21": {
            "value": int(all(row["value"] < 0 for row in lei_history)),
            "method": "All three consecutive published monthly LEI YoY values < 0",
            "independentIndicator": False,
        }},
        "dataUpdatedAt": now.astimezone(taipei).isoformat(timespec="seconds"),
        "sourceSnapshot": {
            "macro18": _git_blob_sha(macro_path), "macro8": _git_blob_sha(supplement_path),
            "officialReleaseCalendar": _git_blob_sha(OFFICIAL_RELEASE_CALENDAR_PATH),
            "wallstreet5": _git_blob_sha("data/wallstreet5_forecasts.json"),
            "macro18GeneratedAt": src.get("generated_at"), "macro8GeneratedAt": extra.get("generated_at"),
        },
    }
    if len(feed["wallStreetFive"]["forecasts"]) != 5:
        raise ValueError("WALLSTREET5: five firms absent before HTML build")
    template = Path(html_path).read_text(encoding="utf-8")
    if "V70-3-27" not in template or "v70-embedded-feed" not in template:
        raise ValueError("HTML is not the canonical V70-3-27 template")
    embedded = json.dumps(feed, ensure_ascii=False, indent=2)
    updated_html, count = re.subn(
        r'(<script id="v70-embedded-feed" type="application/json">\s*)\{.*?\}(\s*</script>)',
        lambda match: match.group(1) + embedded + match.group(2), template, count=1, flags=re.S,
    )
    if count != 1:
        raise ValueError("Could not replace the embedded feed")
    # Render forecast facts server-side so even mobile browsers with no JavaScript
    # show the same five audited year-end values as the JSON build artifact.
    bank_rows = feed["wallStreetFive"]["forecasts"]
    lines = []
    for row in bank_rows:
        def cell(value):
            return '<td class="border border-slate-600 p-2 align-top">' + html.escape(str(value)) + '</td>'
        source_url = html.escape(row["source_url"], quote=True)
        source = (
            '<td class="border border-slate-600 p-2 align-top"><a rel="noopener noreferrer" '
            'target="_blank" class="text-cyan-200 underline" href="' + source_url + '">'
            + html.escape(row["source_type"]) + '</a></td>'
        )
        lines.append('<tr>' + ''.join([
            cell(row["firm_name"]), cell(row["publication_date"]),
            cell(row["horizon"]), cell(f'{row["target"]:,}'),
            cell(row["summary"]), source,
            cell('公開數字／自寫摘要／來源連結；全文未授權'),
        ]) + '</tr>')
    updated_html, bank_count = re.subn(
        r'(<tbody id="v703-wallstreet-rows">).*?(</tbody>)',
        lambda m: m.group(1) + '\n' + '\n'.join(lines) + '\n' + m.group(2),
        updated_html, count=1, flags=re.S,
    )
    if bank_count != 1 or updated_html.count('公開數字／自寫摘要／來源連結；全文未授權') != 5:
        raise ValueError("WALLSTREET5: HTML table render failed")
    asof_text = ("資料查核日：" + html.escape(feed["wallStreetFive"]["as_of_date"])
                 + "｜路透社彙整交叉核對：" + html.escape(feed["wallStreetFive"]["cross_check_date"])
                 + "｜統一比較 2026 年底目標（不同機構原始發布日不同）。")
    updated_html, asof_count = re.subn(
        r'(<div id="v703-wallstreet-asof"[^>]*>).*?(</div>)',
        lambda match: match.group(1)+asof_text+match.group(2), updated_html, count=1, flags=re.S)
    if asof_count != 1:
        raise ValueError("WALLSTREET5: dated status node missing")
    if "資料查核日：等待建置" in updated_html or 'id="v703-wallstreet-rows"' not in updated_html:
        raise ValueError("WALLSTREET5: placeholder still present after build")
    out = Path(dest)
    out.mkdir(parents=True, exist_ok=True)
    copy_research_charts(out)
    updated_html = show_latest_wallstreet_forecasts(_quarterly_chart_markup(updated_html))
    if Path(html_path).name.endswith("-education-candidate.html"):
        updated_html = education_layout(updated_html)
    rolling_history = history_payload()
    updated_html = embed_history(updated_html, rolling_history)
    (out / "V70_macro_latest.json").write_text(json.dumps(feed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "index.html").write_text(updated_html, encoding="utf-8")
    qa = {"ready": feed["verification"]["ready"], "independent": 25, "transport": 28,
          "publicationReady": feed["verification"]["publicationReady"], "publication":feed['publication'],
          "requiredScoring": 22, "requiredScoringValidated": len(scoring_valid),
          "asOf": feed["asOf"], "missing": sorted(missing), "problems": calc_problems,
          "failureStage": None if feed["verification"]["publicationReady"] else "V70_SCORING_QUALITY_GATE",
          "scoringSourceDiagnostics": _scoring_source_diagnostics(inputs, scoring_valid),
          "rolling15": observation_summary(rolling_history)}
    (out / "QA.json").write_text(json.dumps(qa, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("QUALITY_GATE_" + ("PASS" if qa["ready"] else "BLOCKED") + ": " + json.dumps(qa, ensure_ascii=False))
    return qa["publicationReady"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--macro", default="data/18_macro_verification.json")
    parser.add_argument("--supplement", default="data/8_macro_supplement_verified.json")
    parser.add_argument("--html", default="系統工程/總經V70/V70-3-27.html")
    parser.add_argument("--out", default="build/site")
    parser.add_argument("--batch-time", type=dt.datetime.fromisoformat)
    args = parser.parse_args()
    try:
        build(args.macro, args.supplement, args.html, args.out, args.batch_time)
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise SystemExit(str(exc) + " | preserve existing published site")
