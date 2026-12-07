"""Adopt one exact long-term preview from the existing authenticated project."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import sqlite3


VERSION = "Family.Menu03.AdoptAndSave.v1.0.5"
PREFIX = "FAMILY03-ADOPT:"


def _load(name):
    spec = spec_from_file_location("family03_adopt_" + name, Path(__file__).with_name(name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def option(preview, client_id, file_id):
    if preview.get("status") != "FAMILY03_ACCOUNT_PREVIEW":
        return preview
    bridge = _load("family03_confirmation")
    binding = bridge.preview_binding(preview, client_id=client_id, file_id=file_id)
    return {**preview, "採用並儲存": {"action": "adopt_account", "preview_key": bridge.digest(binding)}}


def request_id(payload):
    if (not isinstance(payload, dict) or set(payload) != {"action", "preview_key"}
            or payload["action"] != "adopt_account" or not isinstance(payload["preview_key"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", payload["preview_key"])):
        raise ValueError("FAMILY03_PREVIEW_SELECTION_REQUIRED")
    return PREFIX + payload["preview_key"]


def _reference(key):
    return "Family03 採用並儲存 " + key


def recover(stager, key):
    """Look up this exact operation in the already verified same-household download."""
    stager.writer._admit()
    actual = stager.drive.inspect(stager.original, stager.binding)
    if actual["sha256"] != stager.source_sha:
        raise RuntimeError("OFFICIAL_DB_SOURCE_CHANGED")
    with sqlite3.connect(stager.original.as_uri() + "?mode=ro", uri=True) as db:
        table = stager.receipts.RECEIPTS
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is None:
            return None
        row = db.execute(f"SELECT fingerprint FROM {table} WHERE subject=? AND request_id=?",
                         ("account:" + stager.login_account, key)).fetchone()
        if row is None:
            return None
        receipt_key = {"request_id": key, "fingerprint": row[0], "operation": "adjust_target",
                       "file_id": stager.file_id, "client_id": stager.client_id}
        receipt = stager.recover_receipt(receipt_key, stager.original, stager.file_id)
        version = receipt["business_result"]["version"]
        targets = db.execute("SELECT target_key FROM final_target_version WHERE client_id=? AND version_no=? "
                             "AND origin_source_ref=? AND lifecycle_state='CONFIRMED' AND completeness_state='COMPLETE'",
                             (stager.client_id, version, _reference(key))).fetchall()
        if len(targets) != 1:
            raise ValueError("FAMILY03_ADOPTION_RECEIPT_TARGET_MISMATCH")
        return {**receipt, "target_key": targets[0][0], "target_version": version, "version": VERSION}


def adopt(*, payload, get_preview, stager, read_original_inputs, benchmark):
    key = request_id(payload)
    existing = recover(stager, key)
    if existing is not None:
        return existing
    preview = get_preview()
    if preview.get("status") != "FAMILY03_ACCOUNT_PREVIEW":
        return preview
    current = option(preview, stager.client_id, stager.file_id)
    if current["採用並儲存"] != payload:
        return {"status": "FAMILY03_ADOPTION_PREVIEW_STALE", "preview": current,
                "text": "方案或帳本已有更新，請查看這份新版預覽。"}
    if not callable(read_original_inputs):
        return {"status": "FAMILY03_ADOPTION_SOURCES_REQUIRED", "缺項": ["本輪 Work6 原件"]}

    bridge = _load("family03_confirmation")
    live = _load("family03_live_sources")
    target = _load("family03_target")

    def provider(binding):
        inputs = read_original_inputs(deepcopy(binding))
        if inputs is None:
            return None
        original = live.work6_round_binding(binding, *inputs, file_id=stager.file_id)
        if original is None:
            return None
        at = datetime.now(timezone.utc).isoformat()
        # This operation itself is the authorized adoption. No earlier confirmation is queried.
        original.update(benchmark=benchmark, evaluated_at=at, confirmation={
            "event_id": key, "client_id": stager.client_id, "preview_sha256": binding["preview_sha256"],
            "accepted": True, "confirmed_by": stager.auth.require_login(), "confirmed_at": at,
            "reference": _reference(key),
        })
        bound = bridge.from_verified_round(binding, original)
        bound["target_instruments"] = live._target_catalogue(bridge, benchmark)
        return bound

    def save(verified):
        record = {**verified["record"], "source_reference": _reference(key)}
        return stager.stage("adjust_target", {**verified, "request_id": key, "record": record})

    # Work6 and the existing SQLite writer keep their original internal contract.
    engine_payload = {"action": "confirm_account", "owner_confirmed": True,
                      "revision": preview["revision"], "source_sha256": preview["帳本摘要"]}
    result = bridge.confirm(preview=preview, payload=engine_payload, client_id=stager.client_id,
                            file_id=stager.file_id, source_provider=provider,
                            validator=target.confirmed_request, writer=save)
    if result["status"] == "FAMILY03_CONFIRMATION_PENDING":
        result = {**result, "status": "FAMILY03_ADOPTION_SOURCES_REQUIRED"}
    if result["status"] == "STAGED_NOT_PERSISTED":
        result = {**result, "progress_sha256": preview["進度檔摘要"]}
    return {**result, "adoption_version": VERSION}


def authorize(stager, staged, *, fresh_ledger, backup_ledger, fresh_progress, progress_file_id):
    """Authorize the existing Drive write only after the live workbook and ledger match."""
    plan = staged["writeback_plan"]
    fresh_id, fresh_file = fresh_ledger
    backup_id, backup_file = backup_ledger
    progress_id, progress_file = fresh_progress
    if (fresh_id != stager.file_id or plan["file_id"] != stager.file_id
            or progress_id != progress_file_id or Path(progress_file).name !=
            stager.family_alias + "_03_股票配置選擇進度.xlsx"):
        raise PermissionError("FAMILY03_ADOPTION_FILE_BINDING_MISMATCH")
    if stager.drive.inspect(fresh_file, stager.binding)["sha256"] != plan["source"]["sha256"]:
        result = stager.recover_receipt(staged["receipt_key"], fresh_file, fresh_id)
        if result is not None:
            return {**result, "target_version": result["business_result"]["version"]}
        return {"status": "FAMILY03_ADOPTION_PREVIEW_STALE", "text": "帳本已有更新，請顯示新版預覽。"}
    if sha256(Path(progress_file).read_bytes()).hexdigest() != staged["progress_sha256"]:
        return {"status": "FAMILY03_ADOPTION_PREVIEW_STALE", "text": "股票方案已有更新，請顯示新版預覽。"}
    return stager.writer.authorize_update(plan, fresh_file, backup_file, backup_id,
                                          candidate_file_uri=plan["candidate"]["path"], local_upload_supported=True)


def verify_write(stager, staged, fresh_ledger):
    file_id, remote = fresh_ledger
    result = stager.recover_receipt(staged["receipt_key"], remote, file_id)
    if result is None:
        return {"status": "FAMILY03_ADOPTION_RECEIPT_PENDING"}
    if result["sha256"] != staged["writeback_plan"]["candidate"]["sha256"]:
        raise ValueError("FAMILY03_ADOPTION_REMOTE_BYTES_MISMATCH")
    return {**result, "target_version": result["business_result"]["version"], "version": VERSION}
