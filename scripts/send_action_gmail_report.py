# 最後修改日期（台灣時間）：2026/10/30｜版本：Gmail 通知 v1.8（依實際結論分類）｜檔案名稱：send_action_gmail_report.py
"""Email LivingWaterAI Action outcomes, including failures with QA diagnostics."""
import argparse
import csv
import json
import os
import smtplib
import zipfile
from datetime import datetime, timezone
from hashlib import sha256
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

if __name__ == "__main__" and not __package__:
    from ib_market_history_update import RETIRED_MARKET_SYMBOLS, REMOVED_MARKET_SYMBOLS, VALU_SYMBOL, verified_valu_csv
else:
    from scripts.ib_market_history_update import RETIRED_MARKET_SYMBOLS, REMOVED_MARKET_SYMBOLS, VALU_SYMBOL, verified_valu_csv

DEPLOY_NAME = "LivingWaterAI 11h Verified V70.3 Site Deploy"
LIVE_READBACK_STEP = "Verify Hostinger homepage and live JSON"

def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

def fmt(value):
    if value is None or value == "":
        return "NA"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)

def macro_lines(data, label):
    items = data.get("items") or data.get("indicators") or {}
    if not isinstance(items, dict):
        return [f"{label}：找不到可解析的指標清單。"]
    independent = data.get("independent_indicators")
    lines = [f"{label}：{len(items)} 個資料欄"]
    if isinstance(independent, dict) and isinstance(independent.get("total"), int):
        lines[0] = f"{label}：{independent['total']} 項獨立指標，{len(items)} 個資料欄"
        if independent.get("excluded_duplicate") == "s03 (same VIX as m07)":
            lines.append("s03 與 m07 使用同一筆 VIX，獨立指標計一次。")
        summary = independent.get("summary")
        if isinstance(summary, dict) and summary:
            status_text = ", ".join(f"{status}={count}" for status, count in sorted(summary.items()) if count)
            lines.append("獨立指標狀態：" + (status_text or "無"))
    counts = {}
    rows = []
    for key, row in items.items():
        if not isinstance(row, dict):
            rows.append(f"- {key}: {fmt(row)}")
            continue
        status = row.get("status", "未標示")
        counts[status] = counts.get(status, 0) + 1
        value = row.get("value", row.get("raw_value"))
        date = row.get("observation_date", row.get("dataDate", "日期未提供"))
        source = row.get("source_url", row.get("source", "來源未提供"))
        rows.append(f"- {key}: {fmt(value)} | 日期 {date} | 狀態 {status} | 來源 {source}")
    lines.append("資料欄狀態：" + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "無"))
    return lines + rows

FAMILY_WATCHLIST = {
    "Joseph": [VALU_SYMBOL, "VWRA.L", "VT", "SOXX", "QQQ", "NVDA", "PPH", "IBKR", "SGOV"],
    "MOU": ["SGOV", "VT", "NVDA", "QQQ", "SOXX", "DRAM", "GOOG", "SMH", "MSFT", "ZTS", "IBKR", "0050.TW"],
}

def read_latest_close(root, symbol, item=None):
    csv_path = next(iter(root.rglob(symbol.replace("/", "_") + ".csv")), None)
    if not csv_path:
        return None, None, None
    if not item or not item.get("expected_session") or not item.get("csv_sha256"):
        return None, None, None
    if symbol == VALU_SYMBOL and (
        not verified_valu_csv(csv_path, item)
    ):
        return None, None, None
    try:
        if sha256(csv_path.read_bytes()).hexdigest() != item["csv_sha256"]:
            return None, None, None
        with csv_path.open(newline="", encoding="utf-8-sig") as f:
            records = list(csv.DictReader(f))
        if not records:
            return None, None, None
        last = records[-1]
        prior = records[-2] if len(records) >= 2 else None
        date = last.get("Date") or last.get("date") or "日期未標示"
        if date != item.get("latest_observation") or date > item["expected_session"]:
            return None, None, None
        close = float(last.get("Close", ""))
        previous_close = float(prior.get("Close", "")) if prior and prior.get("Close") and (prior.get("Date") or prior.get("date")) == item.get("previous_session") else None
        pct = ((close / previous_close) - 1) * 100 if previous_close else None
        return date, close, pct
    except (OSError, csv.Error, ValueError, TypeError):
        return None, None, None

def fmt_close(value):
    return "NA" if value is None else f"{value:,.2f}"

def fmt_pct(value):
    return "NA" if value is None else f"{value:+.2f}%"

def close_status(row, close, as_of):
    if close is None:
        return "待查（無已核實收盤資料）"
    expected = row["expected_session"]
    if row.get("status") != "OK" or row.get("latest_observation") != expected:
        return f"待更新（應有交易日 {expected}）"
    try:
        if as_of < datetime.fromisoformat(row["next_close_utc"]):
            return f"OK（已完成交易日 {expected}）"
    except (KeyError, TypeError, ValueError):
        pass
    return "待更新（請核對下一個已完成交易日）"


def history_lines(root, region):
    manifests = list(root.rglob("manifest.json"))
    report = next((load_json(p) for p in manifests if load_json(p)), None)
    if not report:
        return [f"{region}歷史資料：artifact 中未找到 manifest.json。"]
    items = {symbol: item for symbol, item in report.get("items", {}).items()
             if symbol.upper() not in RETIRED_MARKET_SYMBOLS}
    counts = {}
    lines = [f"{region}歷史資料：{len(items)} 個標的；來源 {report.get('data_source','未標示')}；更新時間 UTC {report.get('generated_utc','未標示')}"]
    for symbol, row in items.items():
        date, close, pct = read_latest_close(root, symbol, row)
        as_of = datetime.fromisoformat(report["generated_utc"]) if report.get("generated_utc") else None
        status = close_status(row, close, as_of)
        counts[status] = counts.get(status, 0) + 1
        date = date or "待查"
        lines.append(f"- {symbol}: {status} | 收盤日期 {date} | 收盤 {fmt_close(close)} | 日漲跌幅 {fmt_pct(pct)} | 歷史筆數 {row.get('rows','NA')}")
    lines.insert(1, "狀態統計：" + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "無"))
    return lines

def family_market_lines(cache_root=Path("data/market_history")):
    owners = {}
    for client, symbols in FAMILY_WATCHLIST.items():
        for symbol in symbols:
            if symbol.upper() in REMOVED_MARKET_SYMBOLS:
                continue
            owners.setdefault(symbol, []).append(client)
    lines = ["Joseph／MOU 關注清單：已核實收盤價與相對前一交易日漲跌幅"]
    for symbol, clients in owners.items():
        region = "taiwan" if symbol.endswith((".TW", ".TWO")) else "global"
        root = cache_root / region
        report = load_json(root / "manifest.json") or {}
        row = (report.get("items") or {}).get(symbol, {})
        date, close, pct = read_latest_close(root, symbol, row)
        status = close_status(row, close, datetime.now(timezone.utc))
        date = date or "待查"
        lines.append(f"- {symbol}｜{'、'.join(clients)}｜資料日期 {date}｜收盤 {fmt_close(close)}｜日漲跌幅 {fmt_pct(pct)}｜狀態 {status}")
    return lines

def write_report_artifact(root, archive):
    """Preserve the source artifact except for explicitly removed symbol data."""
    removed = False
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            name = path.relative_to(root)
            if path.suffix.lower() == ".csv" and path.stem.upper() in REMOVED_MARKET_SYMBOLS:
                removed = True
                continue
            if path.name == "manifest.json":
                manifest = load_json(path)
                items = manifest.get("items") if isinstance(manifest, dict) else None
                if isinstance(items, dict):
                    excluded = [symbol for symbol in items if symbol.upper() in REMOVED_MARKET_SYMBOLS]
                    if excluded:
                        removed = True
                        for symbol in excluded:
                            del items[symbol]
                        zf.writestr(str(name), json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
                        continue
            zf.write(path, name)
    return removed


def rolling15_lines(root):
    for path in root.rglob("QA.json"):
        observation = (load_json(path) or {}).get("rolling15")
        if not isinstance(observation, dict):
            continue
        return [
            "15交易日觀察（美股休市自動跳過；本次建置存檔覆蓋）："
            + str(observation.get("windowStart", "NA")) + "～" + str(observation.get("windowEnd", "NA")),
            "合格存檔 " + str(observation.get("validArchivedDays", "NA")) + "/15交易日；開市但缺合格分數："
            + ("、".join(observation.get("missingDates") or []) or "無"),
            "圖線連接有效觀測；休市不列NA，開市缺分數不補值。前一交易日變化分級為研究參考，非V70正式門檻。",
        ]
    return []


def make_summary(root, name):
    files = list(root.rglob("*.json"))
    for p in files:
        data = load_json(p)
        if not isinstance(data, dict):
            continue
        if "18_macro_verification.json" in p.name:
            return macro_lines(data, "總經預檢")
        if "V70_macro_latest.json" in p.name:
            verification = data.get("verification", {})
            lines = [f"網站建置資料：schema={data.get('schema','未標示')}；asOf={data.get('asOf','未標示')}",
                     f"品質閘門：ready={verification.get('ready')}；獨立指標={verification.get('independentIndicators')}；傳輸欄={len(data.get('indicators',{}))}"]
            lines.extend(macro_lines({"indicators": data.get("indicators", {})}, "部署資料"))
            return lines
    if "IB global" in name:
        return history_lines(root, "全球 IB watchlist")
    if "IB Taiwan" in name:
        return history_lines(root, "台灣 IB watchlist")
    if files:
        return [f"artifact JSON 數量：{len(files)}"] + [str(p.relative_to(root)) for p in files]
    return ["成功的 Action 未提供可解析的 JSON 報告；請查看原始執行紀錄。"]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifact-dir", required=True)
    parser.add_argument("--source-jobs", type=Path)
    args = parser.parse_args()
    root = Path(args.artifact_dir)
    run_name = os.environ.get("SOURCE_RUN_NAME", "LivingWaterAI GitHub Actions")
    run_id = os.environ.get("SOURCE_RUN_ID", "unknown")
    run_url = os.environ.get("SOURCE_RUN_URL", "")
    conclusion = (os.environ.get("SOURCE_RUN_CONCLUSION") or "unknown").strip().lower()
    event = os.environ.get("SOURCE_RUN_EVENT", "未提供")
    if run_name == DEPLOY_NAME and event == "push" and conclusion == "skipped":
        print(f"GMAIL_REPORT_SKIPPED run_id={run_id} reason=expected_deploy_push_skip")
        return
    jobs = load_json(args.source_jobs) if args.source_jobs else None
    if not isinstance(jobs, list):
        jobs = []
    created = os.environ.get("SOURCE_RUN_CREATED_AT", "")
    updated = os.environ.get("SOURCE_RUN_UPDATED_AT", "")
    def taipei_stamp(value):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(ZoneInfo("Asia/Taipei")).strftime("%Y/%m/%d %H:%M:%S")
        except (ValueError, TypeError):
            return "未提供"
    start_time = taipei_stamp(created)
    end_time = taipei_stamp(updated)
    lines = [
        "LivingWaterAI GitHub Actions 實際執行摘要",
        f"任務：{run_name}",
        f"執行結果：{conclusion}",
        f"開始時間（台灣）：{start_time}",
        f"完成時間（台灣）：{end_time}",
        f"Run ID：{run_id}",
        f"執行紀錄：{run_url or '未提供'}",
    ]
    subject_label = {
        "success": "成功摘要",
        "failure": "🚨失敗警報",
        "timed_out": "🚨逾時警報",
        "skipped": "略過通知",
        "cancelled": "取消通知",
        "neutral": "中性結果通知",
        "action_required": "⚠️需要處理",
        "stale": "⚠️執行狀態過期",
    }.get(conclusion, "⚠️狀態待確認")
    qa_path = next(root.rglob("QA.json"), None)
    qa = (load_json(qa_path) or {}) if qa_path else {}
    failed = conclusion in {"failure", "timed_out"}
    if failed:
        lines.append("🚨 本次工作流程" + ("逾時。" if conclusion == "timed_out" else "失敗。"))
        for job in jobs:
            if job.get("conclusion") not in {"failure", "timed_out"}:
                continue
            failed_steps = [step["name"] for step in job.get("steps") or []
                            if step.get("conclusion") in {"failure", "timed_out"}]
            lines.append("失敗工作：" + job["name"])
            lines.extend("失敗步驟：" + name for name in failed_steps)
        if qa:
            lines.append("品質驗證：必要計分 "+str(qa.get("requiredScoringValidated","NA"))+"/22")
            lines.append("缺少欄位："+("、".join(map(str, qa.get("missing") or [])) or "無（不代表所有計分資料合格）"))
            if qa.get("failureStage") == "V70_SCORING_QUALITY_GATE":
                lines.append("停止階段：資料品質檢查未通過，本次尚未上傳網站；不是 Hostinger 上傳失敗。")
                lines.append("發布門檻維持 22/22；未發布本次分數，也未補造每日存檔。")
            for item in qa.get("scoringSourceDiagnostics") or []:
                if not isinstance(item, dict):
                    continue
                lines.append("未通過指標："+str(item.get("id", "NA"))+" "+str(item.get("label", ""))
                             +"；資料日期 "+str(item.get("observationDate") or "NA"))
                if item.get("message"):
                    lines.append("原因："+str(item["message"]))
            lines.extend(["錯誤："+str(x) for x in (qa.get("problems") or [])[:30]])
        else:
            lines.append("未取得 QA.json；請查看 GitHub Actions 執行連結及失敗步驟。")
        if qa.get("failureStage") == "V70_SCORING_QUALITY_GATE":
            lines.extend(["", "修復方向：核對未通過指標的原始資料與同期間基期；資料齊全前維持停止發布，不放寬門檻。"])
        else:
            lines.extend(["", "修復方向：查看本次執行紀錄中失敗步驟的詳細內容。"])
    elif conclusion == "success":
        live_readback = any(
            step.get("name") == LIVE_READBACK_STEP and step.get("conclusion") == "success"
            for job in jobs if job.get("name") == "build-and-deploy"
            for step in job.get("steps") or []
        )
        if run_name == DEPLOY_NAME:
            lines.append("網站讀回：Hostinger 首頁與 JSON 已通過線上驗證。" if live_readback
                         else "網站讀回：待核實，請查看本次執行紀錄。")
        data_only = qa.get("publication", {}).get("mode") == "DATA_ONLY"
        if data_only:
            subject_label = "資料更新成功・CPI 排除暫行計算" if live_readback else "CPI 暫行計算建置摘要"
            lines.append('CPI 官方缺同比基期，排除 m05 後沿群內有效值平均顯示暫行總分，非完整 22 項正式分數。')
            lines.append('通膨群由 m13 計算，其有效權重由 6.3% 變為 12.6%；其餘群、加速器及 CAP 不變。本次未產生正式配置或正式每日分數存檔，不得把暫行結果冒充正式。')
        lines.extend(["", "實際資料與答案：", *make_summary(root, run_name), "", *family_market_lines(), "",
                      "附件為該次 GitHub Actions 上傳的原始資料 artifact 壓縮檔；內容以本次實際執行輸出為準。"])
    else:
        branch = os.environ.get("SOURCE_RUN_HEAD_BRANCH", "未提供")
        lines.extend([f"觸發方式：{event}", f"來源分支：{branch}"])
        if conclusion == "skipped":
            lines.append("本次工作流程已略過；請由執行紀錄查看工作條件。")
            if run_name == DEPLOY_NAME and branch not in {"main", "未提供", ""}:
                lines.append("略過原因：網站部署僅允許 main 主分支執行，本次來源為開發分支，符合部署保護條件。")
        elif conclusion == "cancelled":
            lines.append("本次工作流程已取消；請由執行紀錄確認取消時的步驟與部署狀態。")
        else:
            lines.append("請由執行紀錄確認此結論及需要處理的事項。")
    lines.extend(rolling15_lines(root))
    archive = Path("action-result-artifact.zip")
    if write_report_artifact(root, archive):
        lines.append("附件已移除停用標的的資料列及行情檔，其餘原始資料保留。")
    report_text = "\n".join(lines)
    print(report_text)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary_file:
            summary_file.write("# LivingWaterAI 實際執行報告\n\n" + report_text + "\n")
    msg = EmailMessage()
    msg["From"] = "a23882005@gmail.com"
    msg["To"] = "a23882005@gmail.com"
    msg["Subject"] = f"[LivingWaterAI] {subject_label} {start_time[:10]} {run_name}"
    msg.set_content("\n".join(lines))
    if archive.stat().st_size <= 24 * 1024 * 1024:
        msg.add_attachment(archive.read_bytes(), maintype="application", subtype="zip", filename=f"LivingWaterAI-{run_id}-artifact.zip")
    else:
        msg.add_attachment("\n".join(lines).encode("utf-8"), maintype="text", subtype="plain", filename=f"LivingWaterAI-{run_id}-summary.txt")
        raise RuntimeError("Action artifact exceeds Gmail attachment limit; refusing to claim full data was emailed.")
    password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not password:
        raise RuntimeError("GitHub Actions secret GMAIL_APP_PASSWORD is missing.")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login("a23882005@gmail.com", password)
        smtp.send_message(msg)
    print(f"GMAIL_REPORT_SENT run_id={run_id} to=a23882005@gmail.com attachment_bytes={archive.stat().st_size}")

if __name__ == "__main__":
    main()
