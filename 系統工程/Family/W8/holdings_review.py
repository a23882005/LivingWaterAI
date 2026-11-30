"""Menu 12 draft review history for the authenticated member database."""
from datetime import datetime, timezone
import json
import re

MAX_ITEMS = 30


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("INVALID_HOLDINGS_REVIEW_TEXT")
    return value.strip()


def _items(value):
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_ITEMS:
        raise ValueError("INVALID_HOLDINGS_REVIEW_ITEMS")
    return [_text(item, 1000) for item in value]


def save_review(db, client, data):
    fields = {"request_id", "source_db_sha256", "questions",
              "allocation_suggestions", "source_references"}
    if not isinstance(data, dict) or set(data) != fields:
        raise ValueError("INVALID_HOLDINGS_REVIEW_RECORD")
    review_id = _text(data["request_id"], 128)
    source_sha = _text(data["source_db_sha256"], 64)
    if not re.fullmatch(r"[a-f0-9]{64}", source_sha):
        raise ValueError("INVALID_HOLDINGS_REVIEW_SOURCE")
    review = {
        "questions": _items(data["questions"]),
        "allocation_suggestions": _items(data["allocation_suggestions"]),
        "source_references": _items(data["source_references"]),
    }
    content = json.dumps(review, ensure_ascii=False, sort_keys=True)
    db.execute("""
        CREATE TABLE IF NOT EXISTS holdings_review(
            client_id TEXT NOT NULL, review_id TEXT NOT NULL,
            created_at_utc TEXT NOT NULL, source_db_sha256 TEXT NOT NULL,
            content_json TEXT NOT NULL, PRIMARY KEY (client_id, review_id)
        )
    """)
    query = """SELECT created_at_utc, source_db_sha256, content_json
               FROM holdings_review WHERE client_id=? AND review_id=?"""
    args = (client, review_id)
    old = db.execute(query, args).fetchone()
    if old is not None:
        created_at, old_sha, old_content = tuple(old)
        if (old_sha, old_content) != (source_sha, content):
            raise ValueError("HOLDINGS_REVIEW_REQUEST_CONFLICT")
    else:
        created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        db.execute("INSERT INTO holdings_review VALUES (?, ?, ?, ?, ?)",
                   (*args, created_at, source_sha, content))
    return {"status": "STORED", "operation": "holdings_review",
            "review_id": review_id, "created_at_utc": created_at,
            "review": review, "formal_target_changed": False, "existing": old is not None,
            "readback_checks": [(query, args, [(created_at, source_sha, content)])]}


def latest_review(snapshot):
    rows = snapshot["tables"].get("holdings_review", [])
    client = snapshot["client_id"]
    if any(row["client_id"] != client for row in rows):
        raise PermissionError("HOLDINGS_REVIEW_CLIENT_MISMATCH")
    if not rows:
        return None
    row = max(rows, key=lambda item: (item["created_at_utc"], item["review_id"]))
    return {"review_id": row["review_id"], "created_at_utc": row["created_at_utc"],
            "source_db_sha256": row["source_db_sha256"],
            **json.loads(row["content_json"]), "state": "ADVISORY"}


def project_handler(entry, formal_source, stager):
    def review(payload):
        if set(payload) == {"request_id", "record"}:
            if stager is None:
                return {"status": "REVIEW_WRITEBACK_UNAVAILABLE"}
            return stager.stage("holdings_review", payload)
        if payload:
            raise ValueError("INVALID_HOLDINGS_REVIEW_OPTIONS")
        snapshot = entry.current_snapshot()
        source = formal_source.build_report_source(
            snapshot, account=entry.login_account, expected_client_id=entry.client_id)
        return {
            "status": "REVIEW_ANALYSIS_REQUIRED",
            "questions_to_resolve": [
                "帳本是否反映最新持股？若有變動，可提供持倉或已成交明細截圖。",
                "目前的配置有哪些集中或偏離目標的問題？是否有需要先向本人確認的限制？",
            ],
            "source_db_sha256": snapshot["source_sha256"],
            "positions": source["actual_position_records"],
            "confirmed_targets": source["current_confirmed_target_details"],
            "reported_cash": source["current_cash_by_account_currency"],
            "guidance": (
                "按本戶正式帳本與本人補充資料做健檢。先指出具體問題與缺項，"
                "必要時提問；提出目標配置建議時標明範圍、理由及來源。"
                "涉及股票或股票 ETF，先讀 Google Drive 根目錄最新版 V82.md，"
                "核對版本與修改時間，並查證當前市場資料；缺資料時先釐清，勿補造建議。"
                "每次完成後，用同一 request_id 提交問題、配置建議、來源及原帳本摘要。"
            ),
            "trade_authorization": "NONE",
        }
    return review
