"""W8 trusted local mutation staging for the four Family ChatGPT Projects.

Call only for an authenticated Owner-confirmed 01/03/06/10/11 command.
This applies the EXISTING W8/official_mutations.py writer to a new SQLite
working copy. It never directly alters Google Drive or claims a local file was
saved. The separate on_demand_drive_io + authenticated Drive tool must back up,
persist to the SAME Drive ID, then verify remote bytes and edited fields.
"""
from pathlib import Path
from hashlib import sha256
import importlib.util
import json
import os
import re
import secrets
import sqlite3
import sys

_FUNDING_TEXT = {
    "FUNDING_ALREADY_RECORDED": "已找到同一筆預定款，沿用原資金紀錄。",
    "FUNDING_ALREADY_POSTED": "這筆資金已入帳，沿用已入帳現金。",
    "FUNDING_SOURCE_NEEDS_RECONCILIATION": "這筆資金已有來源紀錄，請先核對入帳狀態。",
    "FUNDING_ZERO": "本輪新增金額為零。",
}

OPERATIONS=("first_allocation","adjust_target","new_funding",
            "update_profile","record_event")

# The staged image is checked byte for byte. These queries additionally
# confirm the business record identified by the trusted mutation result.
_READBACK_QUERY = {
    "first_allocation": ("SELECT * FROM portfolio_snapshot_run WHERE client_id=? AND run_id=?", "run_id"),
    "adjust_target": ("SELECT * FROM final_target_version WHERE client_id=? AND version_no=? AND target_key=?", "version"),
    "new_funding": ("SELECT * FROM funding_source WHERE client_id=? AND source_id=?", "source_id"),
    "update_profile": ("SELECT * FROM personal_profile_attribute WHERE client_id=? AND field_key=?", "field_key"),
    "record_event": ("SELECT * FROM portfolio_event WHERE client_id=? AND event_id=?", "event_id"),
}

def _load(name, filename):
    path=Path(__file__).parent / filename
    spec=importlib.util.spec_from_file_location(name,path)
    if spec is None or spec.loader is None:
        raise RuntimeError("W8_MUTATION_DEPENDENCY_MISSING")
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class OnDemandMutationStager:
    def __init__(self, *, auth, login_account, client_id, family_alias,
                 official_drive_file_id, downloaded_db_path, verified_drive_sha256,
                 staging_dir, review_writeback_backend=None, review_writeback_lock_dir=None,
                 writeback_document_id=None):
        if (not hasattr(auth,"require_login") or not callable(auth.require_login)
                or not isinstance(staging_dir,(str,Path))
                or not re.fullmatch(r"[0-9a-f]{64}",str(verified_drive_sha256))):
            raise ValueError("W8_VERIFIED_MUTATION_BINDING_REQUIRED")
        self.auth=auth
        self.login_account=login_account
        self.client_id=client_id
        self.family_alias=family_alias
        self.file_id=official_drive_file_id
        self.original=Path(downloaded_db_path).resolve(strict=True)
        self.source_sha=verified_drive_sha256
        self.staging_dir=Path(staging_dir).resolve(strict=True)
        if not self.staging_dir.is_dir() or self.staging_dir.is_symlink():
            raise ValueError("W8_SECURE_STAGING_DIRECTORY_REQUIRED")
        self.drive=_load("family_w8_mutation_writeback","on_demand_drive_io.py")
        self.binding=self.drive.Binding(
            login_account,client_id,official_drive_file_id,family_alias)
        self.writer=self.drive.OnDemandWriteback(self.binding,auth.require_login)
        if (review_writeback_backend is None) != (review_writeback_lock_dir is None):
            raise ValueError("SHARED_REVIEW_WRITER_BINDING_REQUIRED")
        if writeback_document_id is not None and (
            review_writeback_backend is not None
            or not isinstance(writeback_document_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]+", writeback_document_id)
        ):
            raise ValueError("INVALID_DOCS_WRITEBACK_BINDING")
        self.review_backend = review_writeback_backend
        self.review_lock_dir = review_writeback_lock_dir
        self.writeback_document_id = writeback_document_id

    def stage_holdings_review(self, record):
        """Receive the same-round record built by the authenticated review handler."""
        if (record["file_id"] != self.file_id
                or record["snapshot_sha256"] != self.source_sha):
            raise ValueError("HOLDINGS_REVIEW_SOURCE_MISMATCH")
        return self._stage("save_holdings_review", record["review_id"], record)

    def stage_holdings_adoption(self, review, event):
        owner = json.dumps([self.client_id, self.login_account, self.file_id],
                           ensure_ascii=False, separators=(",", ":"))
        if (review["file_id"] != self.file_id or review["snapshot_sha256"] != self.source_sha
                or event.get("owner_fingerprint") != sha256(owner.encode()).hexdigest()):
            raise ValueError("HOLDINGS_ADOPTION_SOURCE_MISMATCH")
        return self._stage("adopt_holdings_review", event["confirmation_id"], {"review": review, "event": event})

    def stage(self,operation,payload):
        if operation not in OPERATIONS:
            raise ValueError("W8_UNSUPPORTED_MUTATION")
        if self.auth.require_login()!=self.login_account:
            raise PermissionError("FAMILY_PROJECT_ACCOUNT_MISMATCH")
        if (not isinstance(payload,dict)
                or set(payload)!={"request_id","record","owner_confirmed"}
                or payload["owner_confirmed"] is not True
                or not isinstance(payload["record"],dict)
                or not isinstance(payload["request_id"],str)
                or not 1 <= len(payload["request_id"]) <= 128):
            raise ValueError("OWNER_CONFIRMED_MUTATION_REQUIRED")
        record = payload["record"]
        request_id = payload["request_id"]
        if operation == "record_event" and record.get("deposit_type") == "PLANNED":
            kind = record.get("event_kind")
            if kind in ("DEPOSIT", "CASH_MOVEMENT", None) and record.get("direction", kind) == "DEPOSIT":
                record = {key: value for key, value in record.items() if key != "event_kind"}
                record["direction"] = "DEPOSIT"
                operation = "new_funding"
        if operation == "new_funding" and "direction" in record:
            if record["direction"] == "DEPOSIT" and record.get("deposit_type") == "PLANNED":
                record = {key: value for key, value in record.items()
                          if key not in ("direction", "deposit_type")}
                record["already_posted"] = False
            else:
                if (record["direction"] == "DEPOSIT" and record.get("deposit_type") != "ACTUAL"
                        or record.get("deposit_type") not in (None, "ACTUAL")
                        or record.get("transfer_status", "CONFIRMED") != "CONFIRMED"):
                    return {"status": "CASH_MOVEMENT_PENDING",
                            "trade_authorization": "NONE"}
                record = {key: value for key, value in record.items()
                          if key not in ("deposit_type", "transfer_status")}
                operation = "cash_movement"
        return self._stage(operation, request_id, record)

    def _stage(self, operation, request_id, record):
        if self.auth.require_login() != self.login_account:
            raise PermissionError("FAMILY_PROJECT_ACCOUNT_MISMATCH")
        original=self.drive.inspect(self.original,self.binding)
        if original["sha256"]!=self.source_sha:
            raise RuntimeError("OFFICIAL_DB_SOURCE_CHANGED")
        if operation == "new_funding":
            return self._stage_funding(request_id, record)
        nonce=secrets.token_hex(16)
        working=self.staging_dir/("w8-working-"+nonce+".db")
        sealed=self.staging_dir/("w8-candidate-"+nonce+".db")
        if self.original in (working,sealed):
            raise PermissionError("OFFICIAL_ORIGINAL_IMMUTABLE")
        is_review = operation in ("save_holdings_review", "adopt_holdings_review")
        checks = None
        try:
            # SQLite backup is read-only on source, so no WAL data are lost.
            with sqlite3.connect(self.original.as_uri()+"?mode=ro",uri=True) as src:
                with sqlite3.connect(working) as dst:
                    src.backup(dst)
            os.chmod(working,0o600)
            mutation=_load("family_w8_mutation_writer","official_mutations.py")
            record=dict(record)
            if operation=="first_allocation":
                record["request_id"]=request_id
            with sqlite3.connect(working) as db:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE")
                combined = None
                if operation in ("cash_movement", "record_event"):
                    flow = _load("family_w8_menu06_11_flow", "menu06_11_flow.py")
                    combined = flow.process(
                        db, mutation, operation, self.client_id, record)
                    if not combined["changed"]:
                        return self._combined_result(operation, request_id, combined)
                protected = []
                if operation == "save_holdings_review":
                    for sql in (
                        "SELECT * FROM final_target_version ORDER BY client_id,target_key,version_no",
                        "SELECT * FROM final_target_allocation ORDER BY client_id,target_key,version_no,instrument_key",
                    ):
                        protected.append((sql, (), db.execute(sql).fetchall()))
                if combined is not None:
                    result = combined["business_result"]
                    checks = combined["checks"]
                else:
                    handler=mutation.make_writer(operation,self.client_id)
                    result=handler(db,{"client_id":self.client_id,"record":record})
                    if not isinstance(result,dict) or result.get("status")!="STORED":
                        raise RuntimeError("OFFICIAL_MUTATION_NOT_STORED_IN_CANDIDATE")
                if any(db.execute(sql, args).fetchall() != expected for sql, args, expected in protected):
                    raise RuntimeError("HOLDINGS_REVIEW_CHANGED_FORMAL_TARGET")
                if protected:
                    result["readback_checks"].extend(protected)
                if combined is None and (self.review_backend is not None
                                         or self.writeback_document_id is not None):
                    if is_review:
                        checks = result["readback_checks"]
                    else:
                        sql, result_key = _READBACK_QUERY[operation]
                        params = (self.client_id, result[result_key])
                        if operation == "adjust_target":
                            params += (record.get("target_key", "MAIN").strip(),)
                        rows = db.execute(sql, params).fetchall()
                        if len(rows) != 1:
                            raise RuntimeError("MUTATION_READBACK_ROW_REQUIRED")
                        checks = [(sql, params, rows)]
                db.commit()
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("CANDIDATE_FOREIGN_KEY_INVALID")
            self.drive.seal_working_copy(working,sealed)
            os.chmod(sealed,0o600)
            plan=self.writer.prepare(self.original,sealed)
            staged = {"status":"STAGED_NOT_PERSISTED",
                      "operation":operation,"request_id":request_id,
                      "client_id":self.client_id,"source_sha256":self.source_sha,
                      "business_result":result,"writeback_plan":plan,
                      "trade_authorization":"NONE"}
            if combined is not None:
                staged.update(self._combined_result(operation, request_id, combined))
                staged["status"] = "STAGED_NOT_PERSISTED"
            if self.writeback_document_id is not None:
                plan["writeback_mode"] = "DOCS_SERIALIZED"
                plan["writeback_document_id"] = self.writeback_document_id
                staged["readback_checks"] = checks
            elif is_review:
                plan["writeback_mode"] = "SERIALIZED_REVIEW"
            elif self.review_backend is not None:
                plan["writeback_mode"] = "SERIALIZED_MUTATION"
            if self.review_backend is not None:
                staged["readback_checks"] = checks
                staged["writeback_result"] = self.writer.commit_shared(
                    plan, self.review_backend, self.review_lock_dir, checks)
            return staged
        except Exception:
            if sealed.exists():
                sealed.unlink()
            raise
        finally:
            if working.exists():
                working.unlink()

    def _combined_result(self, operation, request_id, combined):
        return {
            "status": combined["status"],
            "operation": operation,
            "request_id": request_id,
            "client_id": self.client_id,
            "source_sha256": self.source_sha,
            "business_result": combined["business_result"],
            "readback_checks": combined["checks"],
            "disposition": combined.get("disposition"),
            "trade_authorization": "NONE",
        }

    def _converted_deposit(self, db, plan):
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='family_cash_movement'").fetchone():
            return None
        rows = db.execute("""SELECT m.source_reference, m.occurred_at_utc, m.recorded_at_utc,
                                    m.amount_minor, m.account_key, m.currency_code, c.minor_digits
            FROM family_cash_movement m JOIN currency_registry c ON m.currency_code=c.currency_code
            WHERE m.client_id=? AND m.account_key=? AND m.currency_code=? AND m.planned_reference=?
              AND m.funding_source_id IS NOT NULL AND m.direction='DEPOSIT'""",
            (self.client_id, plan["account_key"], plan["currency"], plan["source_reference"])).fetchall()
        if len(rows) > 1:
            raise ValueError("FUNDING_CONVERTED_SOURCE_AMBIGUOUS")
        return rows[0] if rows else None

    def _stage_funding(self, request_id, record):
        operation = "new_funding"
        w7 = Path(__file__).resolve().parents[1] / "W7"
        sys.path.insert(0, str(w7))
        try:
            receipts = _load("family_w8_funding_receipts", w7 / "資料存取管理.py")
        finally:
            sys.path.pop(0)
        mutation = _load("family_w8_mutation_writer", "official_mutations.py")
        raw = self.original.read_bytes()
        if sha256(raw).hexdigest() != self.source_sha:
            raise RuntimeError("OFFICIAL_DB_SOURCE_CHANGED")

        normalized = mutation.funding_record(record)
        # A retried prompt may propose a different local ID for the same request.
        proposed_id = normalized.pop("source_id")
        request = {"client_id": self.client_id, "record": normalized}

        def write(db, payload):
            return mutation.store_funding(
                db, self.client_id, dict(payload["record"], source_id=proposed_id)
            )

        key = {
            "request_id": request_id, "operation": operation,
            "client_id": self.client_id, "file_id": self.file_id,
            "fingerprint": receipts.digest(receipts.canonical([operation, request]).encode()),
        }
        subject = "account:" + self.login_account
        # Resolve converted provenance before a new request can insert another plan.
        with sqlite3.connect(self.original.as_uri() + "?mode=ro", uri=True) as db:
            converted = self._converted_deposit(db, normalized)
            if converted is not None:
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name='_family_io_receipts'").fetchone():
                    previous = db.execute(
                        "SELECT fingerprint FROM _family_io_receipts WHERE subject=? AND request_id=?",
                        (subject, request_id)).fetchone()
                    if previous is not None and previous[0] != key["fingerprint"]:
                        raise ValueError("REQUEST_COLLISION")
                flow = _load("family_w8_menu06_11_flow", "menu06_11_flow.py")
                resumed = flow.read_converted_deposit(db, self.client_id, converted)
                return {**self._combined_result("cash_movement", request_id, resumed),
                        "status": "FUNDING_PLAN_CONVERTED"}
        data, result, duplicate = receipts.transaction(raw, subject, request_id, operation, request, write)
        staged = {"operation": operation, "request_id": request_id, "client_id": self.client_id,
                  "source_sha256": self.source_sha, "business_result": result,
                  "trade_authorization": "NONE"}
        if duplicate:
            # A receipt is usable only while its source still matches the downloaded ledger.
            with sqlite3.connect(self.original.as_uri() + "?mode=ro", uri=True) as db:
                refreshed = mutation.store_funding(
                    db, self.client_id, dict(normalized, source_id=result["source_id"]),
                    require_existing=True,
                )
            status = refreshed["status"]
            if status == "FUNDING_ALREADY_RECORDED":
                return {**staged, "status": status, "text": _FUNDING_TEXT[status], "receipt_key": key}
            return {**staged, "status": status, "text": _FUNDING_TEXT[status],
                    "business_result": refreshed}
        if result["status"] != "STORED":
            status = result["status"]
            return {**staged, "status": status, "text": _FUNDING_TEXT[status]}

        sealed = self.staging_dir / ("w8-candidate-" + secrets.token_hex(16) + ".db")
        try:
            with os.fdopen(os.open(sealed, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                stream.write(data)
            plan = self.writer.prepare(self.original, sealed)
            if plan["source"]["sha256"] != self.source_sha:
                raise RuntimeError("OFFICIAL_DB_SOURCE_CHANGED")
            sql, _ = _READBACK_QUERY[operation]
            params = (self.client_id, result["source_id"])
            with sqlite3.connect(sealed.as_uri() + "?mode=ro", uri=True) as db:
                rows = db.execute(sql, params).fetchall()
            if len(rows) != 1:
                raise RuntimeError("MUTATION_READBACK_ROW_REQUIRED")
            checks = [(sql, params, rows)]
            staged.update(status="STAGED_NOT_PERSISTED", receipt_key=key,
                          writeback_plan=plan, readback_checks=checks)
            if self.writeback_document_id is not None:
                plan.update(writeback_mode="DOCS_SERIALIZED",
                            writeback_document_id=self.writeback_document_id)
            elif self.review_backend is not None:
                plan["writeback_mode"] = "SERIALIZED_MUTATION"
                staged["writeback_result"] = self.writer.commit_shared(
                    plan, self.review_backend, self.review_lock_dir, checks,
                )
            return staged
        except BaseException:
            sealed.unlink(missing_ok=True)
            raise


def mutation_handlers(stager):
    if not isinstance(stager,OnDemandMutationStager):
        raise ValueError("W8_MUTATION_STAGER_REQUIRED")
    return {op:lambda payload,operation=op:stager.stage(operation,payload)
            for op in OPERATIONS}
