"""W8 parameterization layer for the Owner-accepted W6 v16 visual source.

Read only original W6 CSS, cover/header images and reader master from its
verified ZIP. Render only source-backed canonical W6CurrentData plus vetted
content sections; no Joseph-specific values or old report_data ever load.
"""
from __future__ import annotations
import base64
import hashlib
import html
import io
import importlib.util
import json
import math
import re
import shutil
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlsplit

W6_ZIP_SHA256 = "b9b8d6eb1718b510f82e41e925f7a9145880caa8d3fe0a2dec4320ada515796e"
CHAPTERS = ["目錄", "重點摘要", "目前實際配置詳細餅圖", "目前實際配置條狀圖與統計",
            "目標配置詳細餅圖", "目前配置與目標配置漂移比較", "債券配置與風險",
            "現在、未來半年與三年市場情境", "六情境攻防定位", "股票與股票ETF估值研究",
            "建議執行順序", "重要風險及定期檢視頻率", "估值小教室", "總經與機構研究"]
COLORS = ("#245C50", "#D9AD55", "#446F7D", "#C98A57", "#617B56", "#8A7DA7", "#8BA5BB", "#B56958")
CONTENTS = {7:"bond", 8:"market", 9:"radar", 10:"valuation", 11:"actions",
            12:"risks", 13:"education", 14:"institutions"}
TAIPEI = timezone(timedelta(hours=8))
RADAR_KEYS = ("current_defense", "current_attack", "target_defense", "target_attack")
RADAR_NAMES = ("目前防禦", "目前攻擊", "目標防禦", "目標攻擊")
RADAR_AXES = ("牛市初期", "牛市中期", "牛市末期", "正常修正", "景氣衰退", "金融危機")
COMPACT_TABLE = '<div class="review-compact">'


def _safe(text):
    return html.escape(str(text if text is not None else "未提供"), quote=True)


def _format_money(value):
    from decimal import Decimal
    if value in (None, ""):
        return "未計算"
    return f"{Decimal(str(value)):,.2f}"


def _format_pct(value):
    from decimal import Decimal
    if value in (None, ""):
        return "未計算"
    return f"{Decimal(str(value))*100:.2f}%"


def _table(columns, rows):
    return ("<table><thead><tr>" + "".join("<th>"+_safe(x)+"</th>" for x in columns)
            + "</tr></thead><tbody>" + "".join("<tr>"+"".join("<td>"+_safe(x)+"</td>" for x in row)+"</tr>" for row in rows)
            + "</tbody></table>")


def _card(title, text):
    return "<article><h3>"+_safe(title)+"</h3><p>"+_safe(text)+"</p></article>"


def _pie(rows):
    cx,cy,r=265,270,185
    angle=-math.pi/2
    chunks=[]
    for i,item in enumerate(rows):
        w=float(item["權重"])
        if not 0<=w<=1: raise ValueError("W6_PIE_WEIGHT")
        end=angle+w*2*math.pi
        x,y=cx+r*math.cos(angle),cy+r*math.sin(angle)
        x2,y2=cx+r*math.cos(end),cy+r*math.sin(end)
        if w>=1-1e-12:
            chunks.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{COLORS[i%len(COLORS)]}" />')
        elif w>0:
            path=(f'<path d="M{cx},{cy} L{x:.2f},{y:.2f} A{r},{r} 0 '
                  f'{1 if w>0.5 else 0},1 {x2:.2f},{y2:.2f} Z" '
                  f'fill="{COLORS[i%len(COLORS)]}" stroke="#fbfaf5" stroke-width="2"/>')
            chunks.append(path)
            if w>=.032:
                mid=(angle+end)/2
                tx,ty=cx+r*.70*math.cos(mid),cy+r*.70*math.sin(mid)
                chunks.append(f'<text x="{tx:.1f}" y="{ty:.1f}" font-size="16" '
                              f'fill="white" text-anchor="middle">{i+1}</text>')
        angle=end
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 530 540">'+''.join(chunks)+'</svg>'


def _radar_panels(radar, *, paginate=False, allow_partial=False):
    """Existing W6 ordinal 1-6 scores, never impute missing C output."""
    if (not isinstance(radar,dict) or not radar.get("source_reference")
            or radar.get("data_provenance")!="SOURCE_BACKED"):
        raise ValueError("W6_CANONICAL_FOUR_RADAR_REQUIRED")
    views=radar.get("views",{})
    allowed_views = (set(RADAR_KEYS), set(RADAR_KEYS[:2]), set(RADAR_KEYS[2:]), set()) if allow_partial else (set(RADAR_KEYS),)
    if set(views) not in allowed_views or tuple(radar.get("scenario_order", RADAR_AXES)) != RADAR_AXES:
        raise ValueError("W6_FOUR_RADAR_INCOMPLETE")
    result=[]
    for key,label in zip(RADAR_KEYS,RADAR_NAMES):
        if key not in views:
            result.append(_card(label,"本輪未取得可計算評等。"))
            continue
        vals=views[key].get("levels")
        if not isinstance(vals,list) or len(vals)!=6 or any(type(n)!=int or n<1 or n>6 for n in vals):
            raise ValueError("W6_RADAR_SCORES_INVALID")
        color="#245C50" if "defense" in key else "#AB843A"
        cx,cy,R=225,185,110
        a=[i*math.pi/3-math.pi/2 for i in range(6)]
        pts=[(cx+R*v/6*math.cos(ang),cy+R*v/6*math.sin(ang)) for ang,v in zip(a,vals)]
        outline=' '.join(f"{x:.1f},{y:.1f}" for x,y in pts)
        pieces=[f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="none" stroke="#bfcfc3" />',
                f'<polygon points="{outline}" fill="{color}" fill-opacity="0.22" stroke="{color}" stroke-width="3"/>']
        for ang,axis in zip(a,RADAR_AXES):
            x,y=cx+(R+36)*math.cos(ang),cy+(R+36)*math.sin(ang)
            pieces.append(f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="middle" font-size="14">{axis}</text>')
        caption = ("六級評等，評估資產攻防。" if allow_partial
                   else "六級評等，非報酬預測；來源：" + _safe(radar["source_reference"]))
        result.append('<article><h3>'+_safe(label)+'</h3><svg viewBox="0 0 450 380">'+''.join(pieces)+'</svg>'+
                      '<small>'+caption+"</small></article>")
    def grid(cards):
        return '<div class="grid radar">'+''.join(cards)+'</div>'
    return [grid(result[:2]), grid(result[2:])] if paginate else grid(result)


def _section_items(items):
    output=[]
    for item in items:
        title=_safe(item.get("heading"))
        body=_safe(item.get("body"))
        source = item.get("source_reference")
        src = _link(source, item["source_url"]) if item.get("source_url") else _safe(source)
        output.append("<article><h3>"+title+"</h3><p>"+body+"</p><small>來源："+src+"</small></article>")
    return output


def _link(label, url):
    if isinstance(url, str):
        try:
            parts = urlsplit(url)
        except ValueError:
            return _safe(label)
        if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password:
            return f'<a href="{_safe(url)}">{_safe(label)}</a>'
    return _safe(label)


def _source_table(columns, rows, source_column):
    """Render text cells with an optional clickable HTTPS source cell."""
    table = _table(columns, rows)
    for source in set(row[source_column] for row in rows if row[source_column]):
        link = _link("查看來源", source)
        if link.startswith("<a "):
            table = table.replace(f"<td>{_safe(source)}</td>", f"<td>{link}</td>")
    return COMPACT_TABLE + table + "</div>"


def _table_groups(columns, rows, limit=10):
    return [COMPACT_TABLE + _table(columns, rows[i:i + limit]) + "</div>" for i in range(0, len(rows), limit)]


def _verified_sections(current):
    sections=current.get("verified_sections")
    if not isinstance(sections,dict) or set(sections)!=set(CONTENTS.values()):
        raise ValueError("W6_VERIFIED_CHAPTER_CONTENT_MISSING")
    for name,rows in sections.items():
        if (not isinstance(rows,list) or not rows
                or any(not isinstance(x,dict) or not x.get("heading") or not x.get("body")
                       or not x.get("source_reference") for x in rows)):
            raise ValueError("W6_VERIFIED_SECTION_MISSING:"+name)
    return sections


def _build_blocks(data, *, omit_radar=False):
    sections=_verified_sections(data)
    actual=data["actual"];target=data["target"]
    partial=data.get("report_content_state")=="CURRENT_ANALYSIS_PARTIAL"
    if len(CHAPTERS)!=14 or len(actual)>100 or len(target)>100:
        raise ValueError("W6_UNSUPPORTED_REPORT_SIZE")
    parts={i:[] for i in range(1,15)}
    parts[1]=['<div id="toc"></div>']
    value=_format_money(data["current_total_twd"])
    parts[2]=[_card("已估值帳本證券小計（新台幣）" if partial else "投資池目前已確認市值（新台幣）",
                    "NT$"+value if data["current_total_twd"] else value),
              _card("長期目標配置", "依本人正式確認的 Final Target v"+_safe(data.get("target_version","待核對"))),
              _card("本次投資分析", "已完成本戶可核資料的計算，整戶投資池及未具備來源的欄位保留未計算。"
                    if partial else "同輪 W5／V70／V82／債券V75／Mentor 結果；僅供投資教育，交易由本人決定。"),
              _card("行情資料日期", "未取得同輪可核行情" if data.get("market_as_of_kind")=="NO_VERIFIED_QUOTE"
                    else data["market_as_of"]),
              _card("本人正式來源", "客戶別"+data["member_alias"]+"；DB摘要已綁定，完整來源存本輪檔案紀錄。")]
    if data.get("cash_issues"):
        parts[2].append(_card("本輪現金待核原因", "、".join(data["cash_issues"])))
    charted=[row for row in actual if row["權重"] != ""]
    parts[3]=['<div class="piegrid"><div>'+_pie(charted)+'</div><div>'+_table(
        ["編號","代碼／標的","目前比例","新台幣市值"],[[i+1,row["代碼"],_format_pct(row["權重"]),_format_money(row["市值TWD"])] for i,row in enumerate(actual)])+'</div></div>']
    parts[4]=['<div class="bars">'+''.join(
        '<div class="barrow"><span>'+_safe(row["代碼"])+
        '</span><div><i style="width:'+str(min(100.,float(row["權重"])*100))+
        '%"></i></div><b>'+_format_pct(row["權重"])+"</b></div>" for row in charted)+'</div>']
    if partial and not charted:
        parts[3]=parts[4]=[_card("帳本證券配置", "本輪無可用的市值權重。")]
    parts[5]=['<div class="piegrid"><div>'+_pie(target)+'</div><div>'+_table(
        ["編號","代碼／標的","目標比例","目標金額（新台幣）"],[[i+1,row["代碼"],_format_pct(row["權重"]),_format_money(row["市值TWD"])] for i,row in enumerate(target)])+'</div></div>']
    parts[6] = _comparison_blocks(data)
    for number,name in CONTENTS.items():
        parts[number]=_section_items(sections[name])
    if not omit_radar and (data.get("approved_radar") is not None or not partial):
        panels=_radar_panels(data.get("approved_radar"),paginate=partial)
        parts[9][:0]=panels if partial else [panels]
    return [{"chapter":i,"title":CHAPTERS[i-1],"parts":parts[i]} for i in range(1,15)]


def _report_block(chapter, title, parts, *, toc_title=None):
    return {"chapter": chapter, "title": title, "parts": parts, "toc_title": toc_title or title}


def _optional_cards(rows):
    return [_card(title, body) for title, body in rows if body]


def _market_blocks(details):
    title = "S&P 500 市場情境"
    task = details.get("market")
    if not task:
        reason = details.get("market_issue") or "本輪未取得可驗證的已發布總經 Task。"
        return [_report_block(8, title, [_card("原 Task 來源", reason)]),
                _report_block(8, title, [_card("季度 Macro-SaFe 與五大機構", reason)])]
    published = datetime.fromisoformat(task["published_at"]).astimezone(TAIPEI).strftime("%Y/%m/%d %H:%M")
    baseline = (f'{task["title"]}，{published}（台灣時間）。'
                f'S&P 500 於 {task["index_date"]} 收 {_format_money(task["index_close"])} 點。')
    original = _section_items([{"heading": "Task 發布時間與市場基準", "body": baseline,
                                "source_reference": "開啟原 Task 回件", "source_url": task["source_url"]}])
    scenario_rows = [[str(cell).replace("；", "\n") for cell in row] for row in task["scenario_rows"]]
    missing = task.get("missing_by_page", {})
    simulation_table = ('<div class="forecast-grid">' + _table(task["scenario_columns"], scenario_rows)
                        + '</div>') if scenario_rows else None
    simulations = [*original,
                   *([simulation_table] if simulation_table else []),
                   *_optional_cards([("中心情境", task["central_notes"]),
                                     ("向上改判條件", task["up_conditions"]),
                                     ("向下改判條件", task["down_conditions"])])]
    if missing.get("scenario"):
        simulations.append(_card("原 Task 未列", "、".join(missing["scenario"])))
    if scenario_rows and not any(re.search(r'三年|3年|36個月', row[0]) for row in scenario_rows):
        simulations.append(_card("未來三年", "原 Task 未發布三年情境，保留原表已發布的各項期間。"))
    institutions = [*original,
                    *_optional_cards([("季度 Macro-SaFe 與五大機構", task["institution_intro"])]),
                    *([COMPACT_TABLE + _table(task["institution_columns"], task["institution_rows"]) + '</div>']
                      if task["institution_rows"] else []),
                    *_optional_cards([("原 Task 補充", task["institution_note"])])]
    if missing.get("institution"):
        institutions.append(_card("原 Task 未列", "、".join(missing["institution"])))
    return [_report_block(8, title, simulations), _report_block(8, title, institutions)]


def _scope_text(scope, *, initial):
    if scope.get("status") in (None, "UNAVAILABLE"):
        text = "本輪資料不足，評等未計算。"
    elif initial:
        text = (f'本輪納入 {scope["assessed_position_count"]} 筆已評估持倉。'
                f'已核估值持倉共 {scope["priced_position_count"]} 筆。評等計算基數為 TWD {_format_money(scope["basis_twd"])}。')
        if scope.get("cash_twd") is not None:
            text += f'計算基數含已換算的申報現金 TWD {_format_money(scope["cash_twd"])}。'
    else:
        text = "本輪按本戶核准目標權重計算。"
    if scope.get("status") == "REFERENCE":
        text += "本頁分數為參考評等，涵蓋範圍及分類來源如下。"
    if initial and scope.get("cash_unavailable"):
        text += "部分申報現金仍待核對。"
        if currencies := scope.get("excluded_cash_currencies"):
            text += f'待核現金幣別為 {"、".join(currencies)}。'
    for field, label in (("unpriced_symbols", "待估部位"), ("unclassified_symbols", "待確認分類")):
        if scope.get(field):
            text += f'{label}為 {"、".join(scope[field])}。'
    return text


def _radar_blocks(data):
    radar = data.get("approved_radar") or {"views": {}, "source_reference": "本輪攻防評等狀態", "data_provenance": "SOURCE_BACKED"}
    views = radar["views"]
    current_grid, target_grid = _radar_panels(radar, paginate=True, allow_partial=True)
    scope = radar.get("scope", {})
    current_scope = scope.get("current", {})
    target_scope = scope.get("target", {})
    current_basis = {"heading": "目前攻防計算範圍", "body": _scope_text(current_scope, initial=True),
                     "source_reference": radar["source_reference"]}
    current_parts = [current_grid, *_section_items([current_basis]),
                     _card("讀圖方式", "圖由內到外為 1 至 6 級，按部位權重加總。資產攻防評等與匯率風險分開看。")]
    levels = [[f'{level} 級' for level in views[key]["levels"]] if key in views else ["未計算"] * len(RADAR_AXES)
              for key in RADAR_KEYS]
    comparison = _table(["市場情境", *RADAR_NAMES],
                        [[axis, *scores] for axis, scores in zip(RADAR_AXES, zip(*levels))])
    target_parts = [target_grid, _card("核准目標評等範圍", _scope_text(target_scope, initial=False)),
                    COMPACT_TABLE + comparison + '</div>']
    assumptions = {}
    for entry in [*current_scope.get("assumed_classes", []), *target_scope.get("assumed_classes", [])]:
        assumptions[(entry["symbol"], entry["class_id"], entry["source_reference"])] = entry.get("basis") or "商品或公司分類"
    if assumptions:
        rows = [[symbol, class_id, basis, source] for (symbol, class_id, source), basis in sorted(assumptions.items())]
        columns = ["標的", "W6 類別", "對應依據", "來源"]
        target_parts.extend('<div class="radar-classifications"><h3>暫列的資產分類及依據</h3>' +
                            _source_table(columns, rows[i:i + 7], 3) + '</div>' for i in range(0, len(rows), 7))
    return [_report_block(9, "目前攻防", current_parts, toc_title="目前與目標攻防"),
            _report_block(9, "目標攻防", target_parts)]


def _target_label(symbol):
    labels = {"SGOV_BOND": "SGOV｜正式債券桶", "SGOV_DRY": "SGOV｜股票買點彈藥", "TWD_CASH": "台幣現金"}
    return labels.get(symbol, symbol)


def _drift_status(row):
    raw = row["差異百分點"]
    if raw == "":
        return row["比較狀態"]
    difference = Decimal(raw)
    if not difference:
        return "持平（0.00 個百分點）"
    return f'{"多配" if difference > 0 else "少配"} {abs(difference):.2f} 個百分點'


def _comparison_blocks(data):
    scope = data["drift_scope"]
    basis = ("已核同一目標投資池，百分點為本輪差異。"
             if scope["comparable"] else "比例分開列示，不可直接比較。整戶漂移待核。")
    if scope["total_twd"]:
        basis += f'目前比例分母 TWD {_format_money(scope["total_twd"])}。'
    if scope["excluded"]:
        basis += "本輪排除 " + "、".join(scope["excluded"]) + "。"
    if scope["source_reference"]:
        basis += f'同池依據為 {scope["source_reference"]}。'
    def drift_percent(value):
        if value == "":
            return "—"
        percentage = (Decimal(value) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"{percentage}%"

    rows = []
    for row in data["drift"]:
        code = row["標的"]
        label = "SGOV（兩用途合計）" if row["列型"] == "合計" else _target_label(code)
        rows.append([label, drift_percent(row["實際權重"]), drift_percent(row["目標權重"]), _drift_status(row)])
    return [_card("配置漂移比較口徑", basis),
            *_table_groups(["標的", "本輪目前比例", "正式目標比例", "差異"], rows)]


def _valuation_blocks(sections, methods, holdings):
    parts = []
    if methods:
        parts.append(_card("原 W6 逐檔基本面估值方法", "以下沿用原報告的估值檢查項目。持股市值按同輪已核收盤價、數量及匯率列示。"))
        rows = [[row["symbol"], row["method"], row["as_of"], row["source_reference"], row["status"]] for row in methods]
        columns = ["標的", "估值方法與關注項目", "日期／版本", "來源", "原資料狀態"]
        parts.extend(_source_table(columns, rows[i:i + 6], 3) for i in range(0, len(rows), 6))
    # The analyzer records the valuation and book P&L separately. Keep the
    # evidence from both entries when placing them under the same holding.
    grouped = {}
    for index, row in enumerate(sections):
        if methods and row.get("section_kind") == "valuation_method":
            continue
        match = re.fullmatch(r"(\S+) (持股估值|帳列未實現損益)", row["heading"])
        key = (match[1], row.get("source_url")) if match else index
        if key not in grouped:
            grouped[key] = dict(row)
            continue
        previous = grouped[key]
        previous["body"] += ' ' + row["body"]
        previous["source_reference"] = '；'.join(dict.fromkeys(
            value.strip() for entry in (previous["source_reference"], row["source_reference"])
            for value in entry.split('；') if value.strip()))
    parts.extend(_section_items(grouped.values()))
    pending = [[symbol, quantity, "待核對"] for symbol, quantity, value in holdings if value in (None, "")]
    return [*parts, *_table_groups(["待估標的", "帳列數量", "行情日期及估值"], pending)]


def _planning_blocks(sections, details):
    plan = details.get("planning")
    if not plan:
        note = details.get("planning_issue")
        return [*_section_items(sections), *_optional_cards([("規劃參考金額", note)])]
    if plan["total_twd"] is None:
        summary = details.get("planning_issue") or "本輪資料不足，規劃參考金額未計算。"
    else:
        summary = (f'已估證券 TWD {_format_money(plan["priced_total_twd"])} ＋ '
                   f'已換算申報現金 TWD {_format_money(plan["cash_twd"])} ＝ TWD {_format_money(plan["total_twd"])}。'
                   f'涵蓋 {plan["priced_position_count"]} 筆已估部位及表列申報現金。')
        if plan["cash_twd"] is None:
            summary = f'依本輪已估證券計算規劃參考金額 TWD {_format_money(plan["total_twd"])}。'
        if plan.get("cash_only"):
            summary = f'本輪已確認零持倉，表列現金構成規劃參考基數 TWD {_format_money(plan["total_twd"])}。'
    if plan.get("unpriced_symbols"):
        summary += '待估部位為 ' + '、'.join(plan["unpriced_symbols"]) + '。'
    if plan.get("cash_unavailable"):
        reasons = plan.get("cash_issues")
        summary += ("本輪現金待核原因為 " + "、".join(reasons) + "。"
                    if reasons else "本輪申報現金待核對。")
    cash_rows = [[currency, _format_money(amount), rate,
                  datetime.fromisoformat(as_of).astimezone(TAIPEI).strftime("%Y/%m/%d %H:%M") if as_of else "台幣原幣",
                  _format_money(converted), reference]
                 for currency, amount, rate, as_of, converted, reference in plan["cash_rows"]]
    columns = ["現金幣別", "申報現金", "折台幣匯率", "匯率日期（台灣）", "現金折台幣", "來源"]
    budget_rows = [[_target_label(symbol), _format_pct(weight), _format_money(value)] for symbol, weight, value in plan["budget_rows"]]
    if budget_rows:
        budget_rows.append(["合計", "100.00%", _format_money(plan["total_twd"])])
    execution = details.get("execution", [])
    executed = {row["symbol"]: row for row in execution}
    symbols = list(dict.fromkeys([row[0] for row in plan["budget_rows"]] + list(executed)))
    execution_rows = []
    for symbol in symbols:
        row = executed.get(symbol, {})
        amount = (f'{row["currency"]} {_format_money(row["amount"])}'
                  if row.get("amount") is not None else "待正式回件")
        execution_rows.append([_target_label(symbol), amount, row.get("schedule") or "待正式回件",
                               row.get("source_reference", "同戶同輪 04 回件")])
    if not execution_rows:
        execution_rows.append(["本輪", "待正式回件", "待正式回件", "同戶同輪 04 回件"])
    annotations = [row for row in sections if "planning" not in row and row["heading"] != "投入金額與時程"
                   and not row["heading"].endswith(" 04 正式回件")]
    execution_columns = ["標的／核准用途", "04 正式投入金額", "04 正式時程", "來源"]
    return [*(_source_table(execution_columns, execution_rows[i:i + 7], 3)
              for i in range(0, len(execution_rows), 7)),
            *_section_items(annotations), _card("規劃參考基數", summary),
            *(_source_table(columns, cash_rows[i:i + 7], 5) for i in range(0, len(cash_rows), 7)),
            *_table_groups(["標的／核准用途", "核准比例", "規劃參考（TWD）"], budget_rows)]


def _education_blocks(data, unpriced, education):
    covered = "同輪已核估值的帳列持股。"
    if unpriced:
        covered += '待估部位為 ' + '、'.join(sorted(unpriced)) + '。'
    denominators = [
        ["目前持股比例", f'已估證券小計 TWD {_format_money(data["current_total_twd"])}', covered],
        ["核准目標比例", "正式目標權重合計 100%", f'核准目標 {data["target_version"]} 的全部標的'],
    ]
    parts = []
    if education:
        parts = [f'<p>{_safe(education["intro"])}</p>',
                 COMPACT_TABLE + _table(["指標", "怎麼算", "怎麼讀"], education["indicators"]) + '</div>',
                 _card("ETF 預估本益比怎麼算", education["example"])]
    parts.append('<h3>這份報告的兩種配置比例</h3>' + _table(["比例", "分母", "涵蓋範圍"], denominators))
    if education:
        parts.extend(_section_items([{"heading": "延伸閱讀", "body": education["as_of"],
                                     "source_reference": education["source_reference"], "source_url": education.get("source_url")}]))
    return parts


def _risk_blocks(data, rows):
    frequency = {row["symbol"]: row["review_frequency"] for row in rows if row.get("symbol") and row.get("review_frequency")}
    concentration = [[row["代碼"], _format_pct(row["權重"]), frequency.get(row["代碼"], "待確認")]
                     for row in data["actual"] if row["權重"] != ""]
    if not concentration:
        return _section_items(rows)
    notes = [row for row in rows if row["heading"] != "已估紀錄持倉集中度"]
    return [_card("持倉集中度", "以下比例以已估證券小計為分母。"),
            *_table_groups(["標的", "占已估部位比例", "檢視頻率"], concentration, 19),
            *_section_items(notes)]


def _menu14_blocks(data, details):
    """Assemble the approved report from the chapter workbook's readback data."""
    blocks = _build_blocks(data, omit_radar=True)
    sections = data["verified_sections"]
    holdings = details.get("holdings_rows", [])
    unpriced = {row[0] for row in holdings if row[2] in (None, "")}
    unpriced.update((details.get("planning") or {}).get("unpriced_symbols", []))
    account_labels = details.get('holdings_account_labels')
    if not isinstance(account_labels, list) or len(account_labels) != len(holdings):
        account_labels = ['帳戶類型待核'] * len(holdings)
    details_priced = [[label, symbol, quantity, _format_money(value)]
                      for label, (symbol, quantity, value) in zip(account_labels, holdings)
                      if value not in (None, '')]
    if details.get("pending_fx"):
        blocks[3]["parts"].extend(_table_groups(["標的", "原幣收盤價", "原幣市值", "台幣估值"],
            [[row["ticker"], row["currency"] + " " + row["price"],
              row["currency"] + " " + row["native_value"], row["reason"]] for row in details["pending_fx"]], 8))
    reported = details.get("reported_unpriced", [])
    marks = details.get("holding_marks", [])
    dates = lambda key: "、".join(dict.fromkeys(
        datetime.fromisoformat(row[key]).astimezone(TAIPEI).strftime("%Y/%m/%d %H:%M") for row in marks))
    if marks and data["current_total_twd"] is not None:
        mark_values = f'股數日期（台灣）{dates("quantity_as_of")}；收盤價日期（台灣）{dates("price_observed_at")}。'
        blocks[2]["parts"].insert(0, _card(
            "僅含已估部位",
            f'以已估證券小計 TWD {_format_money(data["current_total_twd"])} 為 100% 分母。'
            f'依帳列股數乘以核對過的收盤價，外幣另按已核匯率折算。{mark_values}'
            '申報現金和待估部位各自列示。'))
    for row in reported:
        short_date = datetime.fromisoformat(row["as_of"]).astimezone(TAIPEI).strftime("%Y/%m/%d")
        item = {"heading": row["label"],
                "body": f'{short_date} 本人申報約 {row["currency"]} {_format_money(row["amount"])}。'
                        '券商和逐檔部位待核，列於估值、餅圖及規劃基數之外。',
                "source_reference": row["source_reference"]}
        blocks[3]["parts"].extend(_section_items([item]))
    if unpriced:
        blocks[3]["parts"].append(_card("待估部位", "、".join(sorted(unpriced))))
    preferences = details.get("presentation", {}).get("preferences", {})
    blocks[3]["parts"].extend(_table_groups(["帳戶分類", "標的", "帳列數量", "估值（TWD）"], details_priced, 16))
    if unpriced:
        coverage = _card("未納入的部位", "、".join(sorted(unpriced)))
        blocks[2]["parts"].append(coverage)
    target_rows = [[i, _target_label(row["代碼"]), _format_pct(row["權重"])]
                   for i, row in enumerate(data["target"], 1)]
    target_columns = ["圖例", "標的／用途", "正式目標"]
    if preferences:
        target_columns.append("本輪確認需求")
        for item, row in zip(target_rows, data["target"]):
            preference = preferences.get(row["代碼"])
            item.append((_format_pct(preference["weight"]) + " " + preference["label"]) if preference else "—")
        target_symbols = {row["代碼"] for row in data["target"]}
        target_rows.extend(["—", _target_label(symbol), "—", _format_pct(pref["weight"]) + " " + pref["label"]]
                           for symbol, pref in preferences.items() if symbol not in target_symbols)
    blocks[4]["parts"] = [_card("核准目標版本", data["target_version"]),
                          '<div class="piegrid"><div>' + _pie(data["target"]) + '</div><div>' +
                          _table(target_columns, target_rows) + '</div></div>']
    if preferences:
        blocks[4]["parts"].extend(_section_items([{
            "heading": "本輪確認需求", "body": "沿已核准目標計算正式比例。本輪確認需求在同表獨立列示。",
            "source_reference": details["presentation"]["source_reference"],
        }]))
    normalized_weights = {row["代碼"]: row["權重"] for row in data["target"]}
    if "SGOV" in normalized_weights and "SGOV" in preferences:
        pref = preferences["SGOV"]
        blocks[6]["parts"].insert(0, _table(["SGOV 口徑", "比例"], [
            ["正式目標", _format_pct(normalized_weights["SGOV"])],
            [pref["label"], _format_pct(pref["weight"])],
        ]))
    if {"SGOV_BOND", "SGOV_DRY"} <= normalized_weights.keys():
        blocks[6]["parts"].insert(0, _table(["SGOV 核准用途", "正式目標比例"],
                                   [[_target_label(key), _format_pct(normalized_weights[key])]
                                    for key in ("SGOV_BOND", "SGOV_DRY")]))
    blocks[9]["parts"] = _valuation_blocks(sections["valuation"], details.get("valuation_methods", []), holdings)
    blocks[10]["parts"] = _planning_blocks(sections["actions"], details)
    blocks[11]["parts"] = _risk_blocks(data, sections["risks"])
    blocks[12]["parts"] = _education_blocks(data, unpriced, details.get("education"))
    if plan := details.get("planning"):
        blocks[1]["parts"] = [
            _card(label, f"TWD {_format_money(plan[key])}" if plan[key] is not None else "待核對")
            for key, label in (
                ("priced_total_twd", "已估證券小計"), ("cash_twd", "申報現金折合"),
                ("total_twd", "規劃參考合計"))
        ]
        if plan["total_twd"] is None and plan.get("known_subtotal_twd") is not None:
            blocks[1]["parts"].append(_card("已知小計", "TWD " + _format_money(plan["known_subtotal_twd"])))
        for currency, amount, reason, source in plan.get("pending_cash", []):
            blocks[1]["parts"].append(_card(reason, currency + " " + _format_money(amount)))
        blocks[1]["parts"].append(_card("資料日期與核准目標",
            f'行情截止 {data["market_as_of"]}，核准目標版 {data["target_version"]}。'))
        issues = [*sorted(unpriced), *data.get("uncomputed_inputs", [])]
        if issues:
            blocks[1]["parts"].insert(3, _card("主要待核項目", "、".join(dict.fromkeys(issues[:7]))))
    return [*blocks[:7], *_market_blocks(details), *_radar_blocks(data), *blocks[9:13]]


def _extract_approved(w6_zip):
    if hashlib.sha256(Path(w6_zip).read_bytes()).hexdigest()!=W6_ZIP_SHA256:
        raise ValueError("W6_APPROVED_V16_ZIP_SHA_MISMATCH")
    with zipfile.ZipFile(w6_zip) as z:
        source=z.read("sources/rebuild/src_v16/report.mjs").decode("utf-8")
        css=re.search(r"const css=\s*`([\s\S]*?)`;",source)
        if not css: raise ValueError("W6_APPROVED_CSS_MISSING")
        return (css.group(1),
                z.read("sources/rebuild/mother.html").decode("utf-8"),
                {name:z.read("assets/"+name) for name in
                 ("cover_reference.jpg","header_reference.jpg")})


def _source_html(data,css,images,blocks):
    # Exact approved W6 visual styles with only asset URIs inlined.
    for name,byte in images.items():
        mime="image/jpeg"
        css=css.replace("assets/"+name, "data:"+mime+";base64,"+base64.b64encode(byte).decode())
    css=re.sub(r"@font-face\{[^}]+\}","",css)  # do not redistribute fonts
    css=css.replace("font:21px Report,", "font:21px ")
    if "menu14_report_details" in data:
        css += (".forecast-grid table{font-size:15px;table-layout:fixed}"
                ".forecast-grid th,.forecast-grid td{padding:9px 6px;white-space:pre-line}"
                ".review-compact th,.review-compact td{padding:6px 9px;overflow-wrap:anywhere}"
                ".radar-classifications th:first-child,.radar-classifications td:first-child{white-space:nowrap}"
                ".grid.radar{grid-template-columns:repeat(2,minmax(0,1fr))}"
                ".grid.radar article{min-width:0;overflow-wrap:anywhere}"
                ".grid.radar svg{display:block;width:100%;height:auto}")
    person=_safe(data["member_alias"])
    identity=_safe(data["run_id"])
    partial=data.get("report_content_state")=="CURRENT_ANALYSIS_PARTIAL"
    report_title="客戶資產配置分析報告（已計算項目）" if partial else "客戶資產配置訪談交付報告"
    market_date=("未取得同輪可核行情" if data.get("market_as_of_kind")=="NO_VERIFIED_QUOTE"
                 else data["market_as_of"])
    embedded=json.dumps(blocks,ensure_ascii=False).replace("<","\\u003c")
    cover=('<section class="page cover" id="cover"><div class="hero"></div><div class="body">'
           '<div class="name">'+person+'</div><h1>'+report_title+'</h1>'
           '<p style="text-align:center">Portfolio Review & Allocation Report</p>'
           '<div class="note">一脈活水，流過歲月；讓資產在歲月裡生長。</div>'
           '<dl>報告版本　Family W6 v16　四戶動態資料版<br>分析時間　'+_safe(data["evaluation_at"])+
           '<br>資料日期　'+_safe(market_date)+
           ('｜證券市值限已估部位，日期分列股數與收盤。' if partial else '')+
           '<br>目的　　教育、風險與資產配置分析；由客戶自己決定是否交易</dl></div>'
           '<div class="foot"><span>活水AI理財教練・Confidential</span><span>交易授權 NONE</span></div></section>')
    return ('<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">'
            '<title>'+person+' 配置報告</title><style>'+css+'</style></head><body>'+cover+
            '<main id="pages"></main><script type="application/json" id="blocks">'+embedded+
            '</script><script type="application/json" id="lineage">'+
            json.dumps({"source_digest":data["source_digest"],"current_digest":data["digest"],
                        "engine_sha":data["engine_result_sha256"],"run_id":data["run_id"]})+
            '</script></body></html>')

# Page assembly is the same W6 v16 dynamic block-paginator, with the member
# title passed from the authenticated caller rather than hard-coded Joseph.
PAGINATION_SCRIPT="""({client}) => {
 const blocks=JSON.parse(document.getElementById('blocks').textContent),root=document.getElementById('pages');let pages=[];
 function make(b){let p=document.createElement('section');p.className='page';p.dataset.chapter=b.chapter;p.dataset.title=b.title;p.innerHTML='<div class="mast"></div><div class="content"><h1></h1><div class="parts"></div></div><div class="foot"><span></span><span class="num"></span></div>';p.querySelector('h1').textContent=b.title;p.querySelector('.foot span').textContent=client+'・活水AI理財教練・W6 v16';root.append(p);pages.push(p);return p;}
 for(const b of blocks){let p=make(b);for(const part of b.parts){let el=document.createElement('div');el.className='part';el.innerHTML=part;p.querySelector('.parts').append(el);if(el.getBoundingClientRect().bottom>p.getBoundingClientRect().top+1390&&p.querySelector('.parts').children.length>1){el.remove();p=make(b);p.querySelector('.parts').append(el);}}}
 const chapters=[];for(let i=0;i<pages.length;i++){let p=pages[i];p.id='page-'+(i+1);p.querySelector('.num').textContent=(i+1)+' / '+pages.length;let ch=chapters.find(x=>x.chapter===Number(p.dataset.chapter));if(!ch){const first=blocks.find(x=>x.chapter===Number(p.dataset.chapter));ch={chapter:Number(p.dataset.chapter),start:i+1,end:i+1,title:first.toc_title||first.title};chapters.push(ch);}ch.end=i+1;}
 document.querySelector('#toc').innerHTML=chapters.filter(c=>c.chapter!==1).map(c=>'<div class="tocrow"><a href="#page-'+c.start+'">'+(c.title.startsWith('附錄｜')?'':String(c.chapter).padStart(2,'0')+'　')+c.title+'</a><span>'+c.start+(c.end===c.start?'':'–'+c.end)+'</span></div>').join('');
 document.getElementById('blocks').remove();return {chapters,page_titles:pages.map(p=>p.dataset.title),numbered_pages:pages.length,physical_pages:pages.length+1};
}"""


def _reader(mother,client,result,pngs):
    s=mother.replace("{{CLIENT_NAME}}",client).replace("{{REPORT_TITLE}}","正式配置報告・W6 v16")
    physical=result["physical_pages"]
    titles=["封面", *result["page_titles"]]
    filenames = list(pngs)
    if len(filenames) != physical:
        raise ValueError("W6_READER_PAGES_INCOMPLETE")
    s=re.sub(r"const FILES=.*?;",lambda _: "const FILES="+json.dumps(filenames)+";",s,count=1)
    s=re.sub(r"const PAGE_TITLES=\[[\s\S]*?\];",lambda _:"const PAGE_TITLES="+json.dumps(titles,ensure_ascii=False)+";",s,count=1)
    s=s.replace("const BODY_TOTAL=19;",f"const BODY_TOTAL={result['numbered_pages']};")
    s=s.replace("return i>=2?i-1:null","return i>=1?i:null")
    toc=[{"label":x["title"],"file":filenames[x["start"]],
          "top":18.1+i*4.85} for i,x in enumerate(result["chapters"]) if x["chapter"]!=1]
    s=re.sub(r"const TOC_LINKS=.*?;",lambda _:"const TOC_LINKS="+json.dumps(toc,ensure_ascii=False)+";",s,count=1)
    inline={name:("data:image/jpeg;base64," if name.endswith(".jpg") else "data:image/png;base64,")
            +base64.b64encode(raw).decode() for name,raw in pngs.items()}
    s=s.replace("/*__INLINE_PAGES_JSON__*/{}",json.dumps(inline))
    if "{{CLIENT_NAME}}" in s or "/*__INLINE_PAGES_JSON__*/{}" in s:
        raise ValueError("W6_READER_MASTER_NOT_BOUND")
    return s.encode("utf-8")


def render_current_w6(data, w6_zip, *, executable=None, trusted_v70_appendix_path=None,
                      trusted_v70_drive_fetcher=None):
    """Approved W6 v16 brand + page layout; run in active ChatGPT sandbox only.

    Only canonical, source-backed, fully vetted section data can be rendered.
    Return the unchanged output contract for W8 report_archive.publish_report.
    """
    if (not isinstance(data,dict) or data.get("schema_version")!="Family.W8.W6CurrentData.v1"
            or data.get("data_provenance")!="SOURCE_BACKED"
            or data.get("trade_authorization")!="NONE"
            or data.get("digest")!=hashlib.sha256(json.dumps({k:v for k,v in data.items() if k!="digest"},
                   ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()):
        raise ValueError("W6_CURRENT_CANONICAL_DATA_REQUIRED")
    if data.get("member_alias") not in ("mou","Joseph","Arthur","Lilian"):
        raise PermissionError("W6_MEMBER_REQUIRED")
    css,mother,images=_extract_approved(w6_zip)
    details = data.get("menu14_report_details")
    blocks = _menu14_blocks(data, details) if details is not None else _build_blocks(data)
    exposure = data.get('exposure')
    if exposure:
        parts = [_card('資料日期與涵蓋', exposure['note'])]
        highlights = []
        for kind in ('公司','產業','國家','地區'):
            category = [row for row in exposure['rows'] if row[0].startswith(kind + '／')]
            for classification in ('多檔重疊', '單一標的'):
                first = next((row for row in category if classification in row[4] and row[3]), None)
                if first:
                    highlights.append(first)
        if highlights:
            parts.append('<h3>主要重疊與集中項目</h3>')
            parts.extend(_table_groups(exposure['columns'], highlights, 4))
        parts.append('<h3>各類曝險完整對照</h3>')
        parts.extend(_table_groups(exposure['columns'], exposure['rows'], 5))
        parts.extend(_table_groups(exposure['detail_columns'], exposure['details'], 4))
        position = next(i for i, block in enumerate(blocks) if block['chapter'] == 7) + 1
        for block in blocks[position:]:
            block['chapter'] += 1
        blocks.insert(position, _report_block(8, exposure['title'], parts))
    appendix = None
    appendix_files = {}
    extra_pages = 0
    body_blocks = blocks
    if details is not None:
        spec = importlib.util.spec_from_file_location("family_menu14_v70_appendix",
                                                     Path(__file__).with_name("menu14_v70_appendix.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        release = (module.read_drive_snapshot(trusted_v70_drive_fetcher)
                   if trusted_v70_drive_fetcher is not None else module.read_snapshot(trusted_v70_appendix_path))
        appendix, _, _, appendix_files = release
        chapter = max(block["chapter"] for block in blocks) + 1
        generated_at = datetime.now(TAIPEI).isoformat(timespec="seconds")
        appendix["report_generated_at_taipei"] = generated_at
        appendix_blocks = module.appendix_blocks(chapter, release, generated_at)
        extra_pages = len(appendix_blocks) + 3
        blocks = body_blocks + appendix_blocks
        css += module.CSS
    try: from playwright.sync_api import sync_playwright
    except ImportError:raise RuntimeError("W6_ON_DEMAND_PLAYWRIGHT_MISSING") from None
    executable=(executable or shutil.which("chrome-headless-shell") or shutil.which("chromium")
                or shutil.which("google-chrome"))
    if not executable: raise RuntimeError("W6_ON_DEMAND_CHROMIUM_MISSING")
    with tempfile.TemporaryDirectory(prefix="w6-on-demand-") as folder:
        out=Path(folder)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=str(executable),headless=True,args=["--no-sandbox"])
            page=browser.new_page(viewport={"width":1135,"height":1600},device_scale_factor=1)
            def paginate():
                page.set_content(_source_html(data,css,images,blocks),wait_until="load")
                page.evaluate("document.fonts.ready")
                return page.evaluate(PAGINATION_SCRIPT,{"client":data["member_alias"]})

            result = paginate()
            if appendix_files:
                bad = page.evaluate("""async () => (await Promise.all(
                    [...document.querySelectorAll('[data-v70-chart]')].map(img =>
                        img.decode().then(() => null, () => Number(img.dataset.v70Chart)))))
                    .filter(n => n !== null)""")
                if bad:
                    release = module.mark_unreadable(release, bad)
                    appendix, _, _, appendix_files = release
                    blocks = body_blocks + module.appendix_blocks(chapter, release, generated_at)
                    extra_pages = 1
                    result = paginate()
            expected = list(dict.fromkeys(block["chapter"] for block in blocks))
            actual = [chapter["chapter"] for chapter in result["chapters"]]
            exposure_pages = result['page_titles'].count(exposure['title']) if exposure else 0
            if result["physical_pages"] > 45 + extra_pages + exposure_pages or actual != expected:
                raise ValueError("W6_PAGE_MAP_INVALID")
            if details is not None and result["page_titles"].count("S&P 500 市場情境") != 2:
                raise ValueError("W6_MARKET_TWO_PAGE_LAYOUT_REQUIRED")
            page.evaluate("() => Promise.all([...document.images].map(x => x.decode().catch(() => null)))")
            qa=page.evaluate("""() => ({broken:[...document.images].filter(x=>!x.complete||!x.naturalWidth).length,
               overflow:[...document.querySelectorAll('.page')].flatMap(p=>[...p.querySelectorAll('.part')]
                 .map((x,index)=>({chapter:p.dataset.chapter,index,
                      bottom:Math.round(x.getBoundingClientRect().bottom-p.getBoundingClientRect().top)}))
                 .filter(x=>x.bottom>1400))})""")
            if qa["broken"] or qa["overflow"]:
                raise ValueError(f"W6_VISUAL_CONTENT_QA_FAILED: {qa}")
            page_content = page.content()
            if appendix_files:
                head, tail = page_content.rsplit("</body>", 1)
                page_content = head + module.ZOOM_HTML + "</body>" + tail
            (out/"report.html").write_text(page_content,encoding="utf-8")
            page.pdf(path=str(out/"report.pdf"),print_background=True,prefer_css_page_size=True)
            pngs={}
            appendix_start = result["chapters"][-1]["start"] if appendix is not None else result["physical_pages"]
            for i in range(result["physical_pages"]):
                preview = page.locator(".page").nth(i)
                prefix = f"pages/CR-IMG-{i+1:03d}"
                if i >= appendix_start:
                    pngs[prefix + ".jpg"] = preview.screenshot(type="jpeg", quality=86)
                else:
                    pngs[prefix + ".png"] = preview.screenshot()
            browser.close()
        reader=_reader(mother,data["member_alias"],result,pngs)
        pdf=(out/"report.pdf").read_bytes()
        if not pdf.startswith(b"%PDF-") or not pdf:
            raise ValueError("W6_PDF_INVALID")
        html_bytes=(out/"report.html").read_bytes()
        if data["member_alias"]!="Joseph" and b"Joseph" in html_bytes:
            raise ValueError("W6_OTHER_FAMILY_CONTENT_LEAK")
        zipmem=io.BytesIO()
        with zipfile.ZipFile(zipmem,"w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("index.html",reader)
            z.writestr("README.txt","活水AI W6 v16・先解壓縮，再開啟 index.html。")
            for name,raw in pngs.items():z.writestr(name,raw)
            z.writestr("report.pdf",pdf)
            if appendix_files:
                z.writestr("report.html", html_bytes)
                for name, raw in appendix_files.items():
                    z.writestr("v70-appendix/" + name, raw)
        artifacts={"report.pdf":pdf,"index.html":reader,"report.html":html_bytes,
                   "report.zip":zipmem.getvalue()}
        return {"qa_passed":True,"renderer_contract":"Family.W6.v16.parameterized",
                "client_id":data["client_id"],"source_db_sha256":data["source_db_sha256"],
                "source_digest":data["source_digest"],"w6_current_digest":data["digest"],
                "run_id":data["run_id"],"data_as_of":data["market_as_of"],
                "analysis_version":"W6-v16-parameterized", "page_count":result["physical_pages"],
                "artifacts":artifacts, **({"v70_appendix": appendix} if appendix is not None else {})}
