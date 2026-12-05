"""Menu 14: chapter workbook, saved-cell CSV export, and verified render input."""
import csv
from hashlib import sha256
from io import BytesIO
import json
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
DRIFT = ("標的", "實際金額TWD", "目標金額TWD", "實際權重", "目標權重", "差異百分點", "差異TWD")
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
                      "source_reference": "Arthur 本輪分析輸入狀態",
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
    effective_digest = _digest({k: v for k, v in data.items() if k != "digest"})
    data["digest"] = effective_digest
    rows = {
        SHEETS[0]: [["步驟", "規則"], ["資料", "同戶、同輪帳本、正式目標、已核對行情及分析"],
                    ["產報", "Excel 重開、逐章匯出 CSV、核准 W6 v16 母版"],
                    ["選單 04", "正式金額未提供時保留缺項"]],
        SHEETS[1]: [["欄位", "原值（JSON）"]] + [[k, canonical(v)] for k, v in sorted(data.items()) if k not in PARTS],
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
        SHEETS[17]: [["券商帳戶", "標的", "數量", "估值TWD", "行情來源", "持倉來源"]],
    }
    quotes = {(r["account_key"], r["instrument_key"]): r for r in market.get("position_values_twd", [])}
    for r in source.get("actual_position_records", []):
        quote = quotes.get((r["account_key"], r["instrument_key"]))
        if quote is None and not partial:
            raise ValueError("W6_WORKBOOK_POSITION_PRICE_REQUIRED")
        rows[SHEETS[17]].append([r["account_key"], r["ticker"], r["quantity"],
                                str(quote["market_value_twd"]) if quote else "",
                                quote["source_reference"] if quote else "",
                                r.get("source_reference")])
    for key, sheet in SECTIONS.items():
        rows[sheet] = [["項目", "內容", "來源", "其他欄位（JSON）"]] + [
            [x["heading"], x["body"], x["source_reference"],
             canonical({k: v for k, v in x.items() if k not in ("heading", "body", "source_reference")})]
            for x in report_sections[key]
        ]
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
        return [dict(zip(columns, row[:-1], strict=True)) for row in _csv_rows(directory, i)]

    result = {key: json.loads(value) for key, value in _csv_rows(directory, 1)}
    result.update(current_total_twd=_csv_rows(directory, 3)[0][1],
                  actual=fields(4, ALLOC), target=fields(6, ALLOC), drift=fields(7, DRIFT))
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


def _write_and_reopen(rows, folder):
    node = os.environ.get("CODEX_PRIMARY_RUNTIME_NODE") or shutil.which("node")
    if not node:
        raise RuntimeError("W6_WORKBOOK_NODE_UNAVAILABLE")
    destination = folder / "write_workbook.mjs"
    shutil.copyfile(Path(__file__).with_name("w6_report_workbook.mjs"), destination)
    for modules in (os.environ.get("CODEX_PRIMARY_RUNTIME_NODE_MODULES"), os.environ.get("NODE_PATH"),
                    "/mnt/data/node_modules"):
        if modules and (Path(modules) / "@oai" / "artifact-tool").is_dir():
            (folder / "node_modules").symlink_to(Path(modules).resolve(), target_is_directory=True)
            break
    input_file = folder / "chapters.json"
    input_file.write_text(canonical([[name, rows[name]] for name in SHEETS]), encoding="utf-8")
    process = subprocess.run([node, str(destination), str(input_file)], cwd=folder,
                             capture_output=True, text=True, timeout=120)
    if process.returncode:
        detail = process.stderr
        # Do not include workbook values from a dependency traceback.
        code = next((x for x in ("W6_XLSX_FORMULA_READBACK", "W6_XLSX_CELL_READBACK",
                                "W6_XLSX_SHEETS_READBACK") if x in detail), None)
        if code is None and "ERR_MODULE_NOT_FOUND" in detail:
            code = "W6_WORKBOOK_ARTIFACT_TOOL_UNAVAILABLE"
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
