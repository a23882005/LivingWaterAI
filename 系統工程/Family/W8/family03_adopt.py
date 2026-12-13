"""Adopt one exact account preview from the existing authenticated project."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import sqlite3


VERSION = "Family.Menu03.AdoptAndSave.v1.0.15"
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
    binding = {"client_id": client_id, "file_id": file_id, "preview": comparable_preview(preview)}
    return {**preview, "採用並儲存": {"action": "adopt_account", "preview_key": bridge.digest(binding)}}


def comparable_preview(preview):
    # The displayed official-target comparison is advisory. Keep existing
    # proposal validation and receipt identity independent of that view.
    return {k: v for k, v in preview.items()
            if k not in ("帳本摘要", "採用並儲存", "和目前正式目標相比")}


def changed_preview(stager, before, after):
    old, new = comparable_preview(before), comparable_preview(after)
    return {"status": "FAMILY03_ADOPTION_PREVIEW_STALE",
            "preview": option(after, stager.client_id, stager.file_id),
            "差異": {key: {"原預覽": old.get(key), "新預覽": new.get(key)}
                   for key in old.keys() | new.keys() if old.get(key) != new.get(key)
                   and key not in ("revision", "進度檔摘要")},
            "text": "原預覽的配置或來源已有更新，請查看新版預覽。"}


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
    with closing(sqlite3.connect(stager.original.as_uri() + "?mode=ro", uri=True)) as db:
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
        target_key, contents = target_contents(db, stager.client_id, version, key)
        if not validate_contents(target_key, contents, receipt["business_result"], receipt_key):
            return {"status": "FAMILY03_ADOPTION_RECEIPT_PENDING", "request_id": key,
                    "reason": "FAMILY03_ADOPTION_RECEIPT_TARGET_UNVERIFIED",
                    "text": "原收據已找到，仍須核對當時保存的逐項配置。"}
        return {**receipt, "target_key": target_key, "target_version": version, "version": VERSION}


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
        request = {**verified, "request_id": key, "record": record}
        result = stager.stage("adjust_target", request)
        if result["status"] == "STAGED_NOT_PERSISTED":
            result = {**result, "confirmed_request": request, "confirmed_preview": preview}
        return result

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


def restage(staged, fresh_stager):
    replacement = fresh_stager.stage("adjust_target", staged["confirmed_request"])
    if replacement["receipt_key"] != staged["receipt_key"]:
        raise ValueError("FAMILY03_ADOPTION_REPLAY_BINDING_MISMATCH")
    return {**staged, **replacement}


class SharedAdoptionWriteback:
    """One 03 attempt using the 06/11 Docs lease for this ledger."""

    def __init__(self, stager, staged, document_id, progress_file_id):
        if not progress_file_id or progress_file_id == stager.file_id:
            raise ValueError("DOCS03_DISTINCT_SOURCE_IDS_REQUIRED")
        self.stager = stager
        self.staged = staged
        self.progress_file_id = progress_file_id
        self.lease = stager.writer.docs_writeback(staged, document_id)
        self.checked = None

    def acquire_args(self, document):
        return self.lease.acquire_args(document)

    def check_current(self, document, *, fresh_ledger, fresh_progress, refresh_preview):
        self.lease._owned(document)
        stager, staged = self.stager, self.staged
        fresh_stager = stager.for_fresh_download(*fresh_ledger)
        saved = recover(fresh_stager, staged["request_id"])
        if saved is not None:
            return saved
        work_id, work_path = fresh_progress
        if work_id != self.progress_file_id or Path(work_path).name != (
                stager.family_alias + "_03_股票配置選擇進度.xlsx"):
            raise PermissionError("FAMILY03_ADOPTION_FILE_BINDING_MISMATCH")
        before = staged["confirmed_preview"]
        current = refresh_preview(fresh_stager, work_path)
        if current["status"] == "FAMILY03_ACCOUNT_PREVIEW" and (
                current["帳本摘要"] != fresh_stager.source_sha
                or current["進度檔摘要"] != sha256(Path(work_path).read_bytes()).hexdigest()):
            raise ValueError("FAMILY03_ADOPTION_FRESH_PREVIEW_BINDING_MISMATCH")
        if comparable_preview(current) != comparable_preview(before):
            return changed_preview(stager, before, current)
        if fresh_stager.source_sha != staged["writeback_plan"]["source"]["sha256"]:
            return {"status": "FAMILY03_SHARED_RESTAGED", "staged": restage(staged, fresh_stager)}
        self.checked = (fresh_stager.original, Path(work_path), current["進度檔摘要"])
        return {"status": "FAMILY03_SHARED_SOURCE_CHECKED"}

    def authorize(self, document, *, backup_ledger):
        if self.checked is None:
            raise PermissionError("FAMILY03_ADOPTION_FRESH_CHECK_REQUIRED")
        source, progress, expected = self.checked
        if sha256(progress.read_bytes()).hexdigest() != expected:
            return {"status": "FAMILY03_ADOPTION_PREVIEW_STALE",
                    "request_id": self.staged["request_id"],
                    "text": "股票方案已有更新，請顯示新版預覽。"}
        backup_id, backup_path = backup_ledger
        return self.lease.authorize(
            document, source, backup_path, backup_id,
            candidate_file_uri=self.staged["writeback_plan"]["candidate"]["path"],
            local_upload_supported=True)

    def verify(self, document, fresh_ledger):
        file_id, path = fresh_ledger
        return self.lease.verify(document, path, file_id, verify_operation=lambda remote, actual_id:
                                 verify_write(self.stager, self.staged, (actual_id, remote)))

    def release_args(self, document):
        return self.lease.release_args(document)



def authorize(stager, staged, *, fresh_ledger, backup_ledger, fresh_progress, progress_file_id):
    """Legacy direct upload is no longer a valid path for this operation."""
    return {"status": "SHARED_DOCS_WRITER_REQUIRED", "request_id": staged["request_id"]}


def target_contents(db, client_id, version, request):
    targets = db.execute(
        "SELECT target_key FROM final_target_version WHERE client_id=? AND version_no=? "
        "AND origin_source_ref=? AND lifecycle_state='CONFIRMED' AND completeness_state='COMPLETE'",
        (client_id, version, _reference(request)),
    ).fetchall()
    if len(targets) != 1:
        raise ValueError("FAMILY03_ADOPTION_RECEIPT_TARGET_MISMATCH")
    key = targets[0][0]
    rows = db.execute(
        "SELECT a.instrument_key, a.weight_units, a.allocation_state, "
        "i.ticker, i.exchange_code, i.quote_currency, i.instrument_type, i.instrument_key "
        "FROM final_target_allocation AS a LEFT JOIN portfolio_instrument AS i "
        "ON a.client_id=i.client_id AND a.instrument_key=i.instrument_key "
        "WHERE a.client_id=? AND a.target_key=? AND a.version_no=? ORDER BY a.instrument_key",
        (client_id, key, version),
    ).fetchall()
    if any(row[-1] is None for row in rows):
        raise ValueError("FAMILY03_ADOPTION_RECEIPT_TARGET_MISMATCH")
    return key, [row[:-1] for row in rows]


def _validate_target_shape(target_key, rows, result):
    if (result.get("family03_target_key", target_key) != target_key
            or len(rows) != result["allocations"] or any(row[2] != "ACCEPTED" for row in rows)
            or len({row[0] for row in rows}) != len(rows)
            or sum(row[1] for row in rows) != result["weight_units"]):
        raise ValueError("FAMILY03_ADOPTION_RECEIPT_TARGET_MISMATCH")


def _usd_cash(row):
    return (row[0] == "CASH_USD" and row[6] == "CASH"
            and row[3] in (None, "", "CASH_USD", "USD_CASH")
            and row[4] in (None, ""))


def _matches_snapshot(saved, current):
    if len(saved) != len(current):
        return False
    for original, row in zip(saved, current):
        original = tuple(original)
        if original == row:
            continue
        # Only a documented USD-cash identity may complete this one missing field.
        if not (_usd_cash(row) and original[5] in (None, "") and row[5] == "USD"
                and original[:5] == row[:5] and original[6:] == row[6:]):
            return False
    return True


def _snapshot_digest(target_key, rows, result, receipt_key):
    binding = {field: receipt_key[field] for field in
               ("request_id", "fingerprint", "operation", "file_id", "client_id")}
    return _load("family03_confirmation").digest({
        "binding": binding, "target_key": target_key, "version": result["version"], "rows": rows,
    })


def seal_contents(target_key, rows, result, receipt_key):
    _validate_target_shape(target_key, rows, result)
    return {**result, "family03_target_key": target_key,
            # Retain the legacy seal so an earlier runtime can still read an untouched receipt.
            "family03_target_sha256": _load("family03_confirmation").digest([row[:6] for row in rows]),
            "family03_target_snapshot": [list(row) for row in rows],
            "family03_target_snapshot_sha256": _snapshot_digest(target_key, rows, result, receipt_key)}


def validate_contents(target_key, rows, result, receipt_key):
    _validate_target_shape(target_key, rows, result)
    if "family03_target_snapshot" in result or "family03_target_snapshot_sha256" in result:
        saved = result.get("family03_target_snapshot")
        if (not isinstance(saved, list) or any(not isinstance(row, list) or len(row) != 7 for row in saved)
                or _snapshot_digest(target_key, saved, result, receipt_key)
                != result.get("family03_target_snapshot_sha256")
                or not _matches_snapshot(saved, rows)):
            raise ValueError("FAMILY03_ADOPTION_RECEIPT_TARGET_MISMATCH")
        return True

    expected = result.get("family03_target_sha256")
    if expected is None:
        return False
    digest = _load("family03_confirmation").digest
    legacy = [row[:6] for row in rows]
    if digest(legacy) == expected:
        return True

    # Reconstruct only historically blank USD cash metadata, then require the entire
    # original digest. Everything else, including weights and other listings, stays exact.
    for index, row in enumerate(rows):
        if _usd_cash(row) and row[5] == "USD":
            for blank in (None, ""):
                legacy[index] = (*row[:5], blank)
                if digest(legacy) == expected:
                    return True
            break
    raise ValueError("FAMILY03_ADOPTION_RECEIPT_TARGET_MISMATCH")


def verify_write(stager, staged, fresh_ledger):
    file_id, remote = fresh_ledger
    key = staged["receipt_key"]
    paths = staged["writeback_plan"]
    if Path(remote).resolve() in {Path(paths[name]["path"]).resolve() for name in ("source", "candidate")}:
        raise PermissionError("FAMILY03_ADOPTION_FRESH_REMOTE_READBACK_REQUIRED")
    result = stager.recover_receipt(key, remote, file_id)
    if result is None:
        return {"status": "FAMILY03_ADOPTION_RECEIPT_PENDING", "request_id": key["request_id"]}
    expected = staged["business_result"]
    if result["business_result"] != expected:
        raise ValueError("FAMILY03_ADOPTION_RECEIPT_TARGET_MISMATCH")
    version = expected["version"]
    with closing(sqlite3.connect(Path(remote).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        target_key, rows = target_contents(db, stager.client_id, version, key["request_id"])
    if not validate_contents(target_key, rows, expected, key):
        candidate = paths["candidate"]
        if sha256(Path(candidate["path"]).read_bytes()).hexdigest() != candidate["sha256"]:
            raise ValueError("FAMILY03_ADOPTION_CANDIDATE_CHANGED")
        with closing(sqlite3.connect(Path(candidate["path"]).resolve().as_uri() + "?mode=ro", uri=True)) as db:
            saved_key, saved_rows = target_contents(db, stager.client_id, version, key["request_id"])
            if saved_key != target_key or not _matches_snapshot(saved_rows, rows):
                raise ValueError("FAMILY03_ADOPTION_RECEIPT_TARGET_MISMATCH")
    return {**result, "target_key": target_key, "target_version": version, "version": VERSION}
