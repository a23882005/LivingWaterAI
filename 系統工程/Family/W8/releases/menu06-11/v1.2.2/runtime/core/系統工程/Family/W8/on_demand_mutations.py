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

OPERATIONS=("first_allocation","adjust_target","new_funding",
            "update_profile","record_event")

# The staged image is checked byte for byte. These queries additionally
# confirm the business record identified by the trusted mutation result.
_READBACK_QUERY = {
    "first_allocation": ("SELECT * FROM portfolio_snapshot_run WHERE client_id=? AND run_id=?", "run_id"),
    "adjust_target": ("SELECT * FROM final_target_version WHERE client_id=? AND version_no=? AND target_key=?", "version"),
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
        if operation in ("new_funding", "record_event"):
            intake = _load("family_w8_menu06_intake", "menu06_11_entry.py")
            if intake.legacy_planned(record):
                return dict(intake.RETIRED_REPLY)
            if operation == "new_funding":
                channel = record.get("account_channel")
                if (channel == intake.DOMESTIC_BANK
                        and record.get("command") == intake.DOMESTIC_TOTAL
                        and record.get("direction") not in ("DEPOSIT", "WITHDRAWAL")):
                    operation = "domestic_investment_total"
                elif record.get("direction") not in ("DEPOSIT", "WITHDRAWAL"):
                    return dict(intake.RETIRED_REPLY)
                elif channel == intake.DOMESTIC_BANK and record["direction"] != "WITHDRAWAL":
                    return {"status": "NEEDS_INPUT", "text": intake.DOMESTIC_QUESTION,
                            "trade_authorization": "NONE"}
                elif channel not in (None, intake.DOMESTIC_BANK, intake.OVERSEAS_ACCOUNT):
                    return {"status": "NEEDS_INPUT", "text": "請指出是哪一個投資帳戶。",
                            "trade_authorization": "NONE"}
                elif record.get("transfer_status", "CONFIRMED") != "CONFIRMED":
                    return {"status": "CASH_MOVEMENT_PENDING",
                            "text": "轉帳完成後再登記這筆實際進出。",
                            "trade_authorization": "NONE"}
                else:
                    operation = "cash_movement"
        return self._stage(operation, request_id, record)

    def _stage(self, operation, request_id, record):
        if self.auth.require_login() != self.login_account:
            raise PermissionError("FAMILY_PROJECT_ACCOUNT_MISMATCH")
        original=self.drive.inspect(self.original,self.binding)
        if original["sha256"]!=self.source_sha:
            raise RuntimeError("OFFICIAL_DB_SOURCE_CHANGED")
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
                if operation in ("cash_movement", "domestic_investment_total", "record_event"):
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


def mutation_handlers(stager):
    if not isinstance(stager,OnDemandMutationStager):
        raise ValueError("W8_MUTATION_STAGER_REQUIRED")
    return {op:lambda payload,operation=op:stager.stage(operation,payload)
            for op in OPERATIONS}
