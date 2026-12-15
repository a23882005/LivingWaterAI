"""Menu 14: chapter workbook, saved-cell CSV export, and verified render input."""
import csv
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from hashlib import sha256
from io import BytesIO
import json
from math import isfinite
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


VERSION = "W6-v16-Excel-v1"
SHEETS = (
    "報表工作步驟", "總覽", "01_目錄", "02_重點摘要", "03_目前實際配置詳細餅圖",
    "04_目前實際配置條狀圖與三組統計", "05_目標配置詳細餅圖",
    "06_目前實際配置vs目標配置漂移比較", "07_債券四分類與配置說明",
    "08_現在、未來半年與3年市場情境及機構依據", "09_市場情境與攻防定位",
    "10_股票與股票ETF估值與部署建議", "11_建議執行順序", "12_重要風險提醒與定期檢視頻率",
    "13_附錄A估值小教室", "14_附錄B總經與機構研究", "攻防評等計算", "券商持股核對",
)
SECTIONS = dict(zip(("bond", "market", "radar", "valuation", "actions", "risks",
                    "education", "institutions"), SHEETS[8:16]))
ALLOC = ("代碼", "顯示名稱", "權重", "市值TWD")
DRIFT = ("標的", "實際金額TWD", "目標金額TWD", "實際權重", "目標權重", "差異百分點", "差異TWD",
         "比較狀態", "列型", "實際比例分母TWD", "排除項")
PARTS = {"current_total_twd", "actual", "target", "drift", "approved_radar", "verified_sections"}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def _rows(data, market, source):
    sections = data.get("verified_sections") or {}
    partial = data.get("report_content_state") == "CURRENT_ANALYSIS_PARTIAL"
    absent = []
    report_sections = {}
    for key, sheet in SECTIONS.items():
        items = sections.get(key)
        if not items and key == "actions":
            # Menu 04 orders/amounts are conditional source values, never filled with zero.
            items = [{"heading": "本輪執行金額",
                      "body": "缺少正式 04 金額，本報告未列金額或交易指令。",
                      "source_reference": "Menu 14 同輪分析回件：04 金額未提供",
                      "data_state": "NOT_PROVIDED"}]
        if not items and partial:
            items = [{"heading": sheet, "body": "同輪資料不足，本章未計算。",
                      "source_reference": "本戶本輪分析輸入狀態",
                      "data_state": "NOT_CALCULATED"}]
        if not isinstance(items, list) or not items:
            absent.append(sheet)
            continue
        for index, item in enumerate(items, 1):
            for field in ("heading", "body", "source_reference"):
                if (not isinstance(item, dict) or not isinstance(item.get(field), str)
                        or not item[field].strip()):
                    absent.append(f"{sheet}／第 {index} 列 {field}")
        report_sections[key] = items
    radar = data.get("approved_radar")
    if ((radar is not None or not partial)
            and (not isinstance(radar, dict) or not radar.get("source_reference") or not radar.get("views"))):
        absent.append("09_市場情境與攻防定位／四組六軸評等及來源")
    if absent:
        raise ValueError("W6_WORKBOOK_REQUIRED_FIELDS: " + "、".join(absent))

    data = {**data, "verified_sections": report_sections}
    if 'exposure' in market:
        data['exposure'] = market['exposure']
    effective_digest = _digest({k: v for k, v in data.items() if k != "digest"})
    data["digest"] = effective_digest
    rows = {
        SHEETS[0]: [["步驟", "規則"], ["資料", "同戶、同輪帳本、正式目標、已核對行情及分析"],
                    ["產報", "Excel 重開、逐章匯出 CSV、核准 W6 v16 母版"],
                    ["選單 04", "正式金額未提供時保留缺項"]],
        SHEETS[1]: [["欄位", "原值（JSON）"]] + [[k, canonical(v)] for k, v in sorted(data.items()) if k not in PARTS and k != "exposure"],
        SHEETS[2]: [["章", "工作表"]] + [[i, s] for i, s in enumerate(SHEETS[2:16], 1)],
        SHEETS[3]: [["摘要項目", "值", "幣別", "來源"],
                    ["current_total_twd", data["current_total_twd"], "TWD",
                     "已估值帳本證券小計" if partial else "03_目前實際配置詳細餅圖"]],
        SHEETS[4]: [list(ALLOC)] + [[r[k] for k in ALLOC] for r in data["actual"]],
        SHEETS[5]: [["統計組", "來源", "筆數"], ["目前實際配置", SHEETS[4], len(data["actual"])]],
        SHEETS[6]: [list(ALLOC)] + [[r[k] for k in ALLOC] for r in data["target"]],
        SHEETS[7]: [list(DRIFT)] + [[r[k] for k in DRIFT] for r in data["drift"]],
        SHEETS[16]: [["評等項目", "值（JSON）"]] + (
            [["未計算", "null"]] if radar is None else
            [[k, canonical(v)] for k, v in radar.items() if k != "views"]
            + [[f"views:{k}", canonical(v)] for k, v in radar["views"].items()]),
        SHEETS[17]: [["帳戶識別碼", "標的", "數量", "估值TWD", "行情來源", "持倉來源"]],
    }
    details = data.get("menu14_report_details") or {}
    planning = details.get("planning")
    if data.get("cash_issues"):
        rows[SHEETS[3]].append(["本輪現金待核原因", "、".join(data["cash_issues"]), "", "本輪分析回件"])
    if planning:
        rows[SHEETS[3]].extend([
            ["申報現金折合", planning["cash_twd"], "TWD", "本輪可換算的帳列申報現金"],
            ["規劃參考合計", planning["total_twd"], "TWD", "已估證券與可換算申報現金"],
            ["主要待核項目", "、".join(data["missing_inputs"]), "", "本輪分析回件"],
        ])
        if planning["total_twd"] is None:
            rows[SHEETS[3]].append(["已知小計", planning.get("known_subtotal_twd"), "TWD",
                                    "、".join(planning.get("cash_issues", [])) or "尚有待核部位"])
        for currency, amount, reason, cash_source in planning.get("pending_cash", []):
            rows[SHEETS[3]].extend([["原幣現金", amount, currency, cash_source], ["現金待換算", None, "TWD", reason]])
        if planning["budget_rows"]:
            rows[SHEETS[3]].extend(
                [f"規劃參考｜{symbol}", amount, "TWD", "完整估值及核准目標"]
                for symbol, _, amount in planning["budget_rows"])
    if details.get("holding_marks"):
        rows[SHEETS[17]][0].extend(["股數日期", "收盤日期", "收盤價", "報價幣別"])
    quotes = {(r["account_key"], r["instrument_key"]): r for r in market.get("position_values_twd", [])}
    account_labels = details.get('account_labels', {})
    rows[SHEETS[17]][0].append('帳戶分類')
    for r in source.get("actual_position_records", []):
        quote = quotes.get((r["account_key"], r["instrument_key"]))
        if quote is None and not partial:
            raise ValueError("W6_WORKBOOK_POSITION_PRICE_REQUIRED")
        row = [r["account_key"], r["ticker"], r["quantity"],
               str(quote["market_value_twd"]) if quote else "",
               quote["source_reference"] if quote else "", r.get("source_reference")]
        if details.get("holding_marks"):
            taipei = timezone(timedelta(hours=8))
            quantity_at = datetime.fromisoformat(r["as_of_utc"]).astimezone(taipei)
            price_at = datetime.fromisoformat(quote["price_observed_at"]).astimezone(taipei) if quote else None
            row.extend([quantity_at.strftime("%Y/%m/%d %H:%M:%S（台灣）"),
                        price_at.strftime("%Y/%m/%d %H:%M:%S（台灣）") if price_at else "",
                        quote["price"] if quote else "", quote["price_currency"] if quote else ""])
        rows[SHEETS[17]].append(row + [account_labels.get(r["account_key"], "帳戶類型待核")])
    if details.get('pending_fx'):
        pending_fx = {(r['account_key'], r['instrument_key']): r for r in details['pending_fx']}
        rows[SHEETS[17]][0].extend(['原幣市值', '原幣', '收盤價來源與時點', '台幣估值說明'])
        for position, item in zip(source['actual_position_records'], rows[SHEETS[17]][1:]):
            mark = pending_fx.get((position['account_key'], position['instrument_key']))
            item.extend([mark['native_value'], mark['currency'], mark['source']+' '+mark['observed_at'], mark['reason']]
                        if mark else ['', '', '', ''])
    for row in source.get("pending_position_records", []):
        values = [row["account_key"], row.get("ticker") or row["instrument_key"],
                  "本輪持倉待核", "", "", row.get("reason", "本輪截止前無有效持股紀錄")]
        missing_columns = len(rows[SHEETS[17]][0]) - len(values) - 1
        rows[SHEETS[17]].append(values + [""] * missing_columns +
                                [account_labels.get(row["account_key"], "帳戶類型待核")])
    for key, sheet in SECTIONS.items():
        rows[sheet] = [["項目", "內容", "來源", "其他欄位（JSON）"]] + [
            [x["heading"], x["body"], x["source_reference"],
             canonical({k: v for k, v in x.items() if k not in ("heading", "body", "source_reference")})]
            for x in report_sections[key]
        ]
    if details:
        for row in details.get("reported_unpriced", []):
            rows[SHEETS[5]].append([row["label"], row["source_reference"], "本人申報，待估"])
        prefs = details.get("presentation", {}).get("preferences", {})
        if prefs:
            rows[SHEETS[6]][0].extend(["本輪確認需求", "需求比例"])
            for row in rows[SHEETS[6]][1:]:
                pref = prefs.get(row[0], {})
                row.extend([pref.get("label", ""), pref.get("weight", "")])
            supplemental = [[symbol, "", "", "", pref["label"], pref["weight"]]
                            for symbol, pref in prefs.items()
                            if not any(row[0] == symbol for row in rows[SHEETS[6]][1:])]
            for row in supplemental:
                # Supplemental preferences are a separate display column and
                # cannot become formal allocation rows.
                rows[SHEETS[3]].append([row[0] + "本輪確認需求", row[-1], "比例", row[-2]])
    if 'exposure' in data:
        exp = data['exposure']
        rows[SHEETS[2]].append(['配置總覽後', exp['title']])
        section = rows[SHEETS[5]]
        for field in ('title', 'note', 'columns', 'rows', 'detail_columns', 'details'):
            contents = exp[field] if field in ('rows','details') else [exp[field]]
            for entry in contents:
                section.append(['重複曝險', field, *(entry if isinstance(entry,list) else [entry])])
        width = max(map(len, section))
        for row in section:
            row.extend([''] * (width - len(row)))
    for sheet, matrix in rows.items():
        for row in matrix:
            if any(isinstance(v, str) and len(v.encode("utf-16-le")) // 2 > 32767 for v in row):
                raise ValueError(f"W6_WORKBOOK_CELL_TOO_LONG: {sheet}")
    return rows, effective_digest


def _csv_rows(directory, i):
    with (directory / f"{i:02d}.csv").open(encoding="utf-8-sig", newline="") as saved:
        return list(csv.reader(saved))[1:]


def _read_chapters(directory, expected_digest):
    def fields(i, columns):
        return [dict(zip(columns, row[:len(columns)], strict=True)) for row in _csv_rows(directory, i)]

    result = {key: json.loads(value) for key, value in _csv_rows(directory, 1)}
    result.update(current_total_twd=_csv_rows(directory, 3)[0][1],
                  actual=fields(4, ALLOC), target=fields(6, ALLOC), drift=fields(7, DRIFT))
    exposure = {'rows': [], 'details': []}
    for row in _csv_rows(directory, 5):
        if row[0] != '重複曝險':
            continue
        field = row[1]
        if field in ('rows', 'details'):
            exposure[field].append((row[2:7] + ['']*5)[:5])
        elif field in ('columns','detail_columns'):
            exposure[field] = row[2:7]
        else:
            exposure[field] = row[2]
    if 'title' in exposure:
        result['exposure'] = exposure
    sections = {}
    for key, sheet in SECTIONS.items():
        sections[key] = [
            {**json.loads(other), "heading": heading, "body": body, "source_reference": source}
            for heading, body, source, other in _csv_rows(directory, SHEETS.index(sheet))
        ]
    result["verified_sections"] = sections
    radar_rows = _csv_rows(directory, 16)
    radar = None
    if radar_rows != [["未計算", "null"]]:
        radar = {key: json.loads(value) for key, value in radar_rows}
        radar["views"] = {key.removeprefix("views:"): radar.pop(key)
                          for key in tuple(radar) if key.startswith("views:")}
    result["approved_radar"] = radar
    if result.get("digest") != expected_digest or _digest({k: v for k, v in result.items() if k != "digest"}) != expected_digest:
        raise ValueError("W6_WORKBOOK_CSV_SOURCE_MISMATCH")
    return result


def _python_formula_controls(rows):
    """The same Excel formulas and tolerances as the Node workbook writer."""
    total_ref = f"'{SHEETS[3]}'!B2"
    controls = {
        SHEETS[4]: (5, "實際試算權重", 2, Decimal("0.00000001"),
                    f"=VALUE(D{{row}})/VALUE({total_ref})"),
        SHEETS[6]: (max(5, len(rows[SHEETS[6]][0])), "目標試算金額TWD", 3, Decimal("0.005"),
                    f"=VALUE(C{{row}})*VALUE({total_ref})"),
        SHEETS[7]: (max(8, len(rows[SHEETS[7]][0])), "漂移試算TWD", 6, Decimal("0.005"),
                    "=VALUE(B{row})-VALUE(C{row})"),
    }
    result = {}
    for name, (column, label, source_col, tolerance, expression) in controls.items():
        cells = {}
        for r, values in enumerate(rows[name][1:], 1):
            source = values[source_col]
            if source in (None, ""):
                continue
            try:
                if name == SHEETS[4]:
                    computed = Decimal(values[3]) / Decimal(rows[SHEETS[3]][1][1])
                elif name == SHEETS[6]:
                    computed = Decimal(values[2]) * Decimal(rows[SHEETS[3]][1][1])
                else:
                    computed = Decimal(values[1]) - Decimal(values[2])
                if not computed.is_finite() or abs(computed - Decimal(source)) > tolerance:
                    raise ValueError("W6_XLSX_FORMULA_READBACK")
            except (DecimalException, TypeError, ValueError):
                raise ValueError(f"W6_XLSX_FORMULA_READBACK {name}") from None
            cells[r] = (expression.format(row=r + 1), float(computed))
        result[name] = (column, label, source_col, tolerance, cells)
    return result


def _write_and_reopen_python(rows, folder):
    """Use installed Python XLSX libraries when the Node dependency is absent."""
    try:
        from openpyxl import load_workbook
        from xlsxwriter import Workbook
    except ImportError:
        raise RuntimeError("W6_WORKBOOK_PYTHON_DEPENDENCIES_UNAVAILABLE") from None

    controls = _python_formula_controls(rows)
    path = folder / "report_data.xlsx"
    with Workbook(path, {"strings_to_formulas": False, "strings_to_urls": False}) as written:
        body = written.add_format({"font_name": "Noto Sans CJK TC", "font_size": 10})
        header = written.add_format({"font_name": "Noto Sans CJK TC", "font_size": 10,
                                     "bg_color": "#245C50", "font_color": "#FFFFFF"})
        for name in SHEETS:
            sheet = written.add_worksheet(name)
            values = rows[name]
            sheet.set_row(0, 26)
            for c in range(len(values[0])):
                longest = max(len(str(row[c] or "")) for row in values)
                sheet.set_column_pixels(c, c, min(420, max(100, longest * 9)))
            for r, row in enumerate(values):
                sheet.write_row(r, 0, row, header if r == 0 else body)
            if name in controls:
                column, label, _, _, cells = controls[name]
                sheet.write_string(0, column, label, header)
                for r, (formula, computed) in cells.items():
                    sheet.write_formula(r, column, formula, body, value=computed)

    with (closing(load_workbook(path, read_only=True, data_only=True)) as reopened,
          closing(load_workbook(path, read_only=True, data_only=False)) as formulas):
        if tuple(reopened.sheetnames) != SHEETS or tuple(formulas.sheetnames) != SHEETS:
            raise ValueError("W6_XLSX_SHEETS_READBACK")
        for i, name in enumerate(SHEETS):
            source = rows[name]
            width = len(source[0])
            control = controls.get(name)
            extent = control[0] + 1 if control else width
            restored = list(reopened[name].iter_rows(max_row=len(source), max_col=extent, values_only=True))
            contents = [tuple("" if v is None else v for v in row[:width]) for row in restored]
            expected = [tuple("" if v is None else v for v in row) for row in source]
            if contents != expected:
                raise ValueError(f"W6_XLSX_CELL_READBACK {name}")
            if control:
                column, label, source_col, tolerance, cells = control
                saved = [row[0] for row in formulas[name].iter_rows(
                    min_col=column + 1, max_col=column + 1, max_row=len(source), values_only=True)]
                if saved[0] != label or restored[0][column] != label:
                    raise ValueError(f"W6_XLSX_FORMULA_READBACK {name}")
                cache = [row[column] for row in restored]
                for r in range(1, len(source)):
                    if r not in cells:
                        valid = saved[r] is None and cache[r] is None
                    else:
                        formula, _ = cells[r]
                        valid = (saved[r] == formula and type(cache[r]) in (int, float)
                                 and isfinite(cache[r])
                                 and abs(Decimal(str(cache[r])) - Decimal(contents[r][source_col])) <= tolerance)
                    if not valid:
                        raise ValueError(f"W6_XLSX_FORMULA_READBACK {name}")
                contents = [(*row, value) for row, value in zip(contents, cache, strict=True)]
            with (folder / f"{i:02d}.csv").open("w", encoding="utf-8-sig", newline="") as output:
                csv.writer(output, quoting=csv.QUOTE_ALL).writerows(contents)


def _write_and_reopen(rows, folder):
    node = os.environ.get("CODEX_PRIMARY_RUNTIME_NODE") or shutil.which("node")
    if not node:
        return _write_and_reopen_python(rows, folder)
    destination = folder / "write_workbook.mjs"
    shutil.copyfile(Path(__file__).with_name("w6_report_workbook.mjs"), destination)
    for modules in (os.environ.get("CODEX_PRIMARY_RUNTIME_NODE_MODULES"), os.environ.get("NODE_PATH"),
                    "/mnt/data/node_modules"):
        if modules and (Path(modules) / "@oai" / "artifact-tool").is_dir():
            (folder / "node_modules").symlink_to(Path(modules).resolve(), target_is_directory=True)
            break
    input_file = folder / "chapters.json"
    input_file.write_text(canonical([[name, rows[name]] for name in SHEETS]), encoding="utf-8")
    try:
        process = subprocess.run([node, str(destination), str(input_file)], cwd=folder,
                                 capture_output=True, text=True, timeout=120)
    except FileNotFoundError:
        return _write_and_reopen_python(rows, folder)
    if process.returncode:
        detail = process.stderr
        # Do not include workbook values from a dependency traceback.
        code = next((x for x in ("W6_XLSX_FORMULA_READBACK", "W6_XLSX_CELL_READBACK",
                                "W6_XLSX_SHEETS_READBACK") if x in detail), None)
        if code is None and "ERR_MODULE_NOT_FOUND" in detail and "@oai/artifact-tool" in detail:
            return _write_and_reopen_python(rows, folder)
        if code == "W6_XLSX_CELL_READBACK":
            return _write_and_reopen_python(rows, folder)
        raise RuntimeError(code or "W6_WORKBOOK_WRITE_OR_REOPEN_FAILED")


def make_render_inputs(current, formal_source, market):
    """Build the workbook from verified input; return a payload read only from its CSV."""
    if current.get("digest") != _digest({k: v for k, v in current.items() if k != "digest"}):
        raise ValueError("W6_WORKBOOK_UNVERIFIED_SOURCE")
    rows, expected = _rows(current, market, formal_source)
    with tempfile.TemporaryDirectory(prefix="w6-excel-") as work:
        folder = Path(work)
        _write_and_reopen(rows, folder)
        workbook = (folder / "report_data.xlsx").read_bytes()
        reopened = _read_chapters(folder, expected)
        bundle = BytesIO()
        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
            hashes = {}
            for i, sheet in enumerate(SHEETS):
                name = f"{i:02d}_{sheet}.csv"
                raw = (folder / f"{i:02d}.csv").read_bytes()
                archive.writestr(name, raw)
                hashes[name] = sha256(raw).hexdigest()
            archive.writestr("source.json", canonical({
                "workbook_sha256": sha256(workbook).hexdigest(), "chapter_csv_sha256": hashes,
                "run_id": reopened["run_id"], "source_db_sha256": reopened["source_db_sha256"],
                "current_digest": expected, "pipeline_version": VERSION,
            }))
    return reopened, {"report_data.xlsx": workbook, "report_chapters.zip": bundle.getvalue()}
