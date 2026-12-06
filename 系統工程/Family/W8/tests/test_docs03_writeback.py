"""Regression tests for the original Menu 03 confirmation journal."""
from concurrent.futures import ThreadPoolExecutor
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
from hashlib import sha256
from shutil import copyfile
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_on_demand_mutations as mutation_fixture


spec = spec_from_file_location(
    "family_docs03_writeback_test",
    Path(__file__).resolve().parents[1] / "docs03_receipt_entry.py",
)
docs03 = module_from_spec(spec)
spec.loader.exec_module(docs03)

READBACK_CASES = ("readback empty", "readback truncated", "readback unreadable",
                  "readback repeated", "readback preflight")


def incomplete_download_bytes(contents, case):
    if case == "readback truncated":
        return contents[:len(contents) // 2]
    if case in ("readback unreadable", "readback preflight"):
        return b"incomplete download"
    return b""


class TestLogin:
    user_id = "MOU"
    client_id = "fixture-client"

    def begin_request(self):
        pass

    def check_revision(self, revision):
        if revision != "fixture-revision":
            raise PermissionError("stale fixture login")

    def require_login(self):
        return self.user_id


class Docs03WritebackTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.workspace = Path(root.name)
        self.auth = TestLogin()
        self.payload = {"action": "confirm_account", "revision": "before"}
        self.key = {"file_id": "original-db", "client_id": self.auth.client_id,
                    "operation": "adjust_target", "request_id": "confirmation",
                    "fingerprint": "a" * 64}
        self.staged = {"status": "DB_WRITEBACK_REQUIRED",
                       "pending_operation": "adjust_target",
                       "result": {"receipt_key": self.key}}
        self.select = Mock(return_value=self.staged)
        self.prepare = Mock(return_value={"status": "DOCS03_BACKUP_REQUIRED"})
        self.recover = Mock(return_value=None)

    def turn(self, message, payload=None, **overrides):
        arguments = {
            "auth": self.auth, "document_id": "fixture-doc",
            "document": {"documentId": "fixture-doc", "revisionId": "fixture-revision"},
            "project_id": "fixture-project", "conversation_id": "original-chat",
            "workspace_dir": self.workspace, "message_id": message,
            "build_menu": lambda login: SimpleNamespace(
                auth=SimpleNamespace(family_login=login), select=self.select),
            "recover_receipt": self.recover, "prepare_writeback": self.prepare,
            "payload": payload,
        }
        return docs03.run_docs03(**(arguments | overrides))

    def allow_update(self):
        self.prepare.return_value = {
            "status": "DOCS03_DRIVE_UPDATE_REQUIRED",
            "update_file_args": {"fileId": self.key["file_id"], "file_uri": "/fixture/upload.db"},
        }

    def land_receipt(self):
        self.recover.return_value = {"status": "PERSISTED_REMOTE_VERIFIED", **self.key}

    def test_confirmation_waits_for_sources_then_recovers_one_receipt(self):
        self.select.side_effect = [
            {"status": "FAMILY03_CONFIRMATION_PENDING", "result": {"缺項": ["正式 B 表的核准綁定"]}},
            self.staged,
        ]
        self.assertEqual(self.turn("confirm", self.payload)["status"], "FAMILY03_CONFIRMATION_PENDING")
        self.prepare.assert_not_called()
        self.assertEqual(self.turn("confirm-again", self.payload)["status"], "DOCS03_BACKUP_REQUIRED")
        self.land_receipt()
        received = self.turn("check-receipt")
        self.assertEqual(received["status"], "PERSISTED_REMOTE_VERIFIED")
        self.assertEqual(received["result"]["request_id"], self.key["request_id"])
        self.assertEqual(self.turn("replay", self.payload), received)
        self.assertEqual(self.select.call_count, 2)
        self.prepare.assert_called_once()

    def test_concurrent_resumes_issue_only_one_update(self):
        self.assertEqual(self.turn("first", self.payload)["status"], "DOCS03_BACKUP_REQUIRED")
        self.allow_update()
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(self.turn, ("resume-a", "resume-b")))
        self.assertCountEqual([r["status"] for r in results],
                              ["DOCS03_DRIVE_UPDATE_REQUIRED", "AWAIT_DRIVE_CONFIRMATION"])
        self.assertEqual(self.turn("resume-again")["status"], "AWAIT_DRIVE_CONFIRMATION")
        self.assertEqual(self.prepare.call_count, 2)
        self.select.assert_called_once()

    def test_shared_workspace_authorizes_only_one_confirmation_until_receipt(self):
        landed = {}
        prepares = Mock(return_value={"status": "DOCS03_DRIVE_UPDATE_REQUIRED",
                                      "update_file_args": {"fileId": self.key["file_id"], "file_uri": "/fixture/upload.db"}})

        def send(chat, message, payload=None):
            key = {**self.key, "request_id": chat}
            return self.turn(message, payload=payload, conversation_id=chat,
                build_menu=lambda auth: SimpleNamespace(
                    auth=SimpleNamespace(family_login=auth),
                    select=lambda *_, **__: {**self.staged, "result": {"receipt_key": key}}),
                recover_receipt=lambda key: landed.get(key["request_id"]), prepare_writeback=prepares,
                write_slot=docs03._DriveWriteSlot(self.workspace, self.key["file_id"], "fixture-project", chat))

        chats = ("first-chat", "second-chat")
        with ThreadPoolExecutor(2) as workers:
            states = list(workers.map(lambda chat: send(chat, "confirm", self.payload)["status"], chats))
        self.assertCountEqual(states, ["DOCS03_DRIVE_UPDATE_REQUIRED", "DOCS03_DRIVE_WRITE_PENDING"])
        winner = chats[states.index("DOCS03_DRIVE_UPDATE_REQUIRED")]
        other = chats[states.index("DOCS03_DRIVE_WRITE_PENDING")]
        self.assertEqual(send(other, "still-pending")["status"], "DOCS03_DRIVE_WRITE_PENDING")
        self.assertEqual(send(winner, "waiting-for-drive")["status"], "AWAIT_DRIVE_CONFIRMATION")
        prepares.assert_called_once()
        landed[winner] = {"status": "PERSISTED_REMOTE_VERIFIED", **self.key, "request_id": winner}
        self.assertEqual(send(winner, "check-original")["status"], "PERSISTED_REMOTE_VERIFIED")
        self.assertEqual(send(other, "after-readback")["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
        self.assertEqual(prepares.call_count, 2)

    def test_preflight_failure_leaves_file_available(self):
        file_id = self.key["file_id"]
        first = docs03._DriveWriteSlot(self.workspace, file_id, "fixture-project", "original-chat")
        other = docs03._DriveWriteSlot(self.workspace, file_id, "fixture-project", "another-chat")
        different_file = docs03._DriveWriteSlot(self.workspace, "another-file", "fixture-project", "another-chat")
        self.prepare.side_effect = ValueError("backup mismatch")
        with self.assertRaisesRegex(ValueError, "backup mismatch"):
            self.turn("confirm", self.payload, write_slot=first)
        self.assertTrue(other.acquire(self.key))
        self.assertTrue(different_file.acquire({**self.key, "file_id": "another-file"}))
        self.assertFalse(first.acquire(self.key))
        other.release(self.key)
        self.assertTrue(first.acquire(self.key))

    def test_mismatched_receipt_keeps_authorization_and_prevents_reupload(self):
        slot = docs03._DriveWriteSlot(self.workspace, self.key["file_id"],
                                      "fixture-project", "original-chat")
        other = docs03._DriveWriteSlot(self.workspace, self.key["file_id"],
                                       "fixture-project", "another-chat")
        self.allow_update()
        update = self.turn("confirm", self.payload, write_slot=slot)
        self.assertEqual(update["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
        self.recover.return_value = {**self.key, "status": "PERSISTED_REMOTE_VERIFIED",
                                     "fingerprint": "another-receipt"}
        with self.assertRaisesRegex(ValueError, "REMOTE_RECEIPT_MISMATCH"):
            self.turn("invalid-receipt", write_slot=slot)
        self.assertFalse(other.acquire(self.key))
        self.recover.return_value = None
        self.assertEqual(self.turn("not-visible", write_slot=slot)["status"],
                         "AWAIT_DRIVE_CONFIRMATION")
        self.land_receipt()
        result = self.turn("valid-receipt", write_slot=slot)
        self.assertEqual(result["status"], "PERSISTED_REMOTE_VERIFIED")
        self.assertTrue(other.acquire(self.key))
        self.prepare.assert_called_once()

    def test_process_exit_during_preflight_does_not_hold_the_file(self):
        for kind in ("account", "progress"):
            with self.subTest(kind=kind), TemporaryDirectory(dir=self.workspace) as folder:
                workspace = Path(folder)
                slot = docs03._DriveWriteSlot(workspace, self.key["file_id"],
                                              "fixture-project", "original-chat")
                payload = self.payload if kind == "account" else {
                    "revision": "before", "question_id": "goal", "key": "goal", "reply": "成長",
                }
                options = dict(workspace_dir=workspace, progress_answers=kind == "progress")
                child = os.fork()
                if child == 0:
                    try:
                        self.turn("first", payload, **options, write_slot=slot,
                                  prepare_writeback=lambda _: os._exit(23))
                    finally:
                        os._exit(24)
                self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 23)

                competing = docs03._DriveWriteSlot(workspace, self.key["file_id"],
                                                   "fixture-project", "another-chat")
                self.allow_update()
                other_key = {**self.key, "request_id": "competing-request"}
                other_menu = lambda auth: SimpleNamespace(
                    auth=SimpleNamespace(family_login=auth),
                    select=lambda *_, **__: {**self.staged, "result": {"receipt_key": other_key}})
                other = self.turn("competing", payload, **options, conversation_id="another-chat",
                                  write_slot=competing, build_menu=other_menu)
                self.assertEqual(other["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
                self.assertEqual(self.turn("continue", **options, write_slot=slot)["status"],
                                 "DOCS03_DRIVE_WRITE_PENDING")
                other_receipt = {"status": "PERSISTED_REMOTE_VERIFIED", **other_key}
                recover_other = lambda key: other_receipt if key == other_key else None
                self.assertEqual(self.turn("check-original", **options, conversation_id="another-chat",
                                           write_slot=competing, recover_receipt=recover_other)["status"],
                                 "PERSISTED_REMOTE_VERIFIED")
                self.assertEqual(self.turn("continue-after-readback", **options, write_slot=slot)["status"],
                                 "DOCS03_DRIVE_UPDATE_REQUIRED")
                self.assertEqual(self.turn("continue-again", **options, write_slot=slot)["status"],
                                 "AWAIT_DRIVE_CONFIRMATION")

    def test_crash_at_authorization_commit_keeps_both_records_consistent(self):
        for kind in ("account", "progress"):
            for stop in ("before_update", "before_commit", "after_commit"):
                with self.subTest(kind=kind, stop=stop), \
                        TemporaryDirectory(dir=self.workspace) as folder:
                    workspace = Path(folder)
                    slot = docs03._DriveWriteSlot(workspace, self.key["file_id"],
                                                  "fixture-project", "original-chat")
                    other = docs03._DriveWriteSlot(workspace, self.key["file_id"],
                                                   "fixture-project", "another-chat")
                    payload = self.payload if kind == "account" else {
                        "revision": "before", "question_id": "goal", "key": "goal", "reply": "成長",
                    }
                    options = dict(workspace_dir=workspace, progress_answers=kind == "progress",
                                   write_slot=slot)
                    self.recover.return_value = None
                    self.allow_update()
                    connect = sqlite3.connect

                    def crash_on_attempt(*args, **kwargs):
                        db = connect(*args, **kwargs)

                        recording_attempt = False

                        def exit_at_stop(sql):
                            nonlocal recording_attempt
                            if sql.startswith("UPDATE ") and '"_managed_writeback":"attempted"' in sql:
                                if stop == "before_update":
                                    os._exit(23)
                                recording_attempt = True
                            if recording_attempt and sql == "COMMIT":
                                os._exit(23)

                        db.set_trace_callback(exit_at_stop)
                        return db

                    child = os.fork()
                    if child == 0:
                        try:
                            if stop == "after_commit":
                                result = self.turn("original", payload, **options)
                                os._exit(23 if result["status"] == "DOCS03_DRIVE_UPDATE_REQUIRED" else 24)
                            with patch.object(sqlite3, "connect", side_effect=crash_on_attempt):
                                self.turn("original", payload, **options)
                        finally:
                            os._exit(24)
                    self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 23)

                    if stop == "after_commit":
                        self.assertFalse(other.acquire(self.key))
                    else:
                        self.assertTrue(other.acquire(self.key))
                        other.release(self.key)
                        self.assertEqual(self.turn("continue-before-send", **options)["status"],
                                         "DOCS03_DRIVE_UPDATE_REQUIRED")
                    unknown = self.turn("continue-after-send", **options)
                    self.assertEqual(unknown["status"], "AWAIT_DRIVE_CONFIRMATION")
                    self.assertNotIn("update_file_args", unknown)
                    self.land_receipt()
                    result = self.turn("confirmed-readback", **options)
                    self.assertEqual(result["status"], "PERSISTED_REMOTE_VERIFIED")
                    self.assertEqual(self.turn("resend-original", payload, **options), result)
                    self.assertTrue(other.acquire(self.key))

    def test_receipt_completion_and_file_release_are_atomic(self):
        for kind in ("account", "progress"):
            for crash in ("before_update", "before_commit", "after_commit"):
                with self.subTest(kind=kind, crash=crash), \
                        TemporaryDirectory(dir=self.workspace) as folder:
                    workspace = Path(folder)
                    slot = docs03._DriveWriteSlot(workspace, self.key["file_id"],
                                                  "fixture-project", "original-chat")
                    other = docs03._DriveWriteSlot(workspace, self.key["file_id"],
                                                   "fixture-project", "another-chat")
                    payload = self.payload if kind == "account" else {
                        "revision": "before", "question_id": "goal", "key": "goal", "reply": "成長",
                    }
                    options = dict(workspace_dir=workspace, progress_answers=kind == "progress",
                                   write_slot=slot)
                    self.recover.return_value = None
                    self.allow_update()
                    self.assertEqual(self.turn("original", payload, **options)["status"],
                                     "DOCS03_DRIVE_UPDATE_REQUIRED")
                    self.land_receipt()
                    connect = sqlite3.connect

                    def crash_on_finish(*args, **kwargs):
                        db = connect(*args, **kwargs)
                        finishing = False

                        def exit_at_stop(sql):
                            nonlocal finishing
                            if sql.startswith("UPDATE ") and "SET phase='done'" in sql:
                                if crash == "before_update":
                                    os._exit(23)
                                finishing = True
                            if finishing and sql == "COMMIT":
                                os._exit(23)

                        db.set_trace_callback(exit_at_stop)
                        return db

                    child = os.fork()
                    if child == 0:
                        try:
                            if crash == "after_commit":
                                result = self.turn("readback", **options)
                                os._exit(23 if result["status"] == "PERSISTED_REMOTE_VERIFIED" else 24)
                            with patch.object(sqlite3, "connect", side_effect=crash_on_finish):
                                self.turn("readback", **options)
                        finally:
                            os._exit(24)
                    self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 23)
                    if crash == "after_commit":
                        self.assertTrue(other.acquire(self.key))
                        self.recover.return_value = None
                    else:
                        self.assertFalse(other.acquire(self.key))
                    result = self.turn("continue", **options)
                    self.assertEqual(result["status"], "PERSISTED_REMOTE_VERIFIED")
                    self.assertEqual(self.turn("resend", payload, **options), result)
                    self.assertTrue(other.acquire(self.key))

    def test_preflight_recovery_and_receipt_replay_matrix(self):
        interruptions = (
            ("backup required", {"status": "DOCS03_BACKUP_REQUIRED"}, None),
            ("invalid response", {}, ValueError),
            ("bad backup", ValueError("fixture backup mismatch"), ValueError),
            ("timed out", TimeoutError("fixture download timeout"), TimeoutError),
            ("cancelled locally", KeyboardInterrupt(), KeyboardInterrupt),
        )
        for kind in ("account", "progress"):
            payload = self.payload if kind == "account" else {
                "revision": "before", "question_id": "goal", "key": "goal", "reply": "成長",
            }
            for failure, result, error in interruptions:
                for delivery in ("original", "new_message", "continue"):
                    with self.subTest(kind=kind, failure=failure, delivery=delivery), \
                            TemporaryDirectory(dir=self.workspace) as folder:
                        workspace = Path(folder)
                        slot = docs03._DriveWriteSlot(workspace, self.key["file_id"],
                                                      "fixture-project", "original-chat")
                        competitor = docs03._DriveWriteSlot(workspace, self.key["file_id"],
                                                            "fixture-project", "another-chat")
                        options = dict(workspace_dir=workspace, progress_answers=kind == "progress",
                                       write_slot=slot)
                        self.select.reset_mock()
                        self.prepare.reset_mock(side_effect=True)
                        self.recover.return_value = None
                        if isinstance(result, BaseException):
                            self.prepare.side_effect = result
                        else:
                            self.prepare.return_value = result
                        if error is None:
                            self.assertEqual(self.turn("original", payload, **options)["status"],
                                             "DOCS03_BACKUP_REQUIRED")
                        else:
                            with self.assertRaises(error):
                                self.turn("original", payload, **options)
                        self.assertTrue(competitor.acquire(self.key))
                        competitor.release(self.key)

                        self.prepare.side_effect = None
                        self.allow_update()
                        data = None if delivery == "continue" else payload
                        update = self.turn(delivery, data, **options)
                        self.assertEqual(update["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
                        self.assertFalse(competitor.acquire(self.key))
                        waiting = self.turn("waiting", **options)
                        self.assertEqual(waiting["status"], "AWAIT_DRIVE_CONFIRMATION")
                        self.assertNotIn("update_file_args", waiting)
                        self.land_receipt()
                        receipt = self.turn("readback", **options)
                        self.assertEqual(receipt["status"], "PERSISTED_REMOTE_VERIFIED")
                        self.assertEqual(self.turn("resend", payload, **options), receipt)
                        self.assertTrue(competitor.acquire(self.key))
                        self.prepare.assert_has_calls([unittest.mock.call(self.staged["result"])] * 2)
                        self.assertEqual(self.prepare.call_count, 2)
                        self.select.assert_called_once()

    def test_unrecognized_preflight_response_does_not_consume_original_writeback(self):
        self.turn("first", self.payload)
        for response in ({}, {"status": "TEMPORARY_TOOL_RESULT"}, None,
                         {"status": "DOCS03_DRIVE_UPDATE_REQUIRED"},
                         {"status": "DOCS03_DRIVE_UPDATE_REQUIRED",
                          "update_file_args": {"fileId": self.key["file_id"]}},
                         {"status": "DOCS03_DRIVE_UPDATE_REQUIRED",
                          "update_file_args": {"fileId": "other", "file_uri": "/fixture/upload.db"}}):
            with self.subTest(response=response):
                self.prepare.return_value = response
                with self.assertRaisesRegex(ValueError, "DOCS03_INVALID_WRITEBACK_RESPONSE"):
                    self.turn("bad-preflight")
        self.allow_update()
        self.assertEqual(self.turn("retry")["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
        self.assertEqual(self.turn("wait")["status"], "AWAIT_DRIVE_CONFIRMATION")
        self.select.assert_called_once()

    def test_lost_update_response_and_new_message_replay(self):
        def submit():
            self.land_receipt()
            raise TimeoutError("fixture lost its response")

        self.prepare.return_value = Mock(side_effect=submit)
        result = self.turn("first", self.payload)
        self.assertEqual(result["status"], "PERSISTED_REMOTE_VERIFIED")
        self.assertEqual(self.turn("continue-after-restart"), result)
        self.assertEqual(self.turn("resent-as-new-message", self.payload), result)
        self.prepare.return_value.assert_called_once()
        self.select.assert_called_once()

    def test_unknown_update_remains_read_only_across_turns(self):
        submit = Mock(side_effect=TimeoutError("fixture has unknown outcome"))
        self.prepare.return_value = submit
        self.assertEqual(self.turn("first", self.payload)["status"], "AWAIT_DRIVE_CONFIRMATION")
        self.assertEqual(self.turn("resume")["status"], "AWAIT_DRIVE_CONFIRMATION")
        submit.assert_called_once()
        self.prepare.assert_called_once()
        self.select.assert_called_once()

    def test_backup_error_can_resume_without_restarting_confirmation(self):
        self.prepare.side_effect = ValueError("fixture backup mismatch")
        with self.assertRaisesRegex(ValueError, "backup mismatch"):
            self.turn("first", self.payload)
        self.prepare.side_effect = None
        self.allow_update()
        self.assertEqual(self.turn("retry-after-backup")["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
        self.select.assert_called_once()

    def test_stale_preview_releases_pending_for_new_confirmation(self):
        self.turn("first", self.payload)
        self.prepare.return_value = {"status": "DOCS03_PREVIEW_STALE", "request_id": "confirmation"}
        result = self.turn("discover-stale")
        self.assertEqual(result["status"], "DOCS03_PREVIEW_STALE")
        self.assertNotIn("update_file_args", result)
        self.assertEqual(self.turn("discover-stale"), result)
        self.prepare.return_value = {"status": "DOCS03_BACKUP_REQUIRED"}
        updated = {**self.payload, "revision": "latest"}
        self.assertEqual(self.turn("fresh-confirm", updated)["status"], "DOCS03_BACKUP_REQUIRED")
        self.assertEqual(self.select.call_count, 2)

    def test_exact_historical_replay_does_not_displace_new_confirmation(self):
        self.allow_update()
        self.turn("first", self.payload)
        self.land_receipt()
        saved = self.turn("landed")
        self.recover.return_value = None
        self.prepare.return_value = {"status": "DOCS03_BACKUP_REQUIRED"}
        latest = {**self.payload, "revision": "latest"}
        self.assertEqual(self.turn("later-confirmation", latest)["status"], "DOCS03_BACKUP_REQUIRED")
        self.assertEqual(self.turn("fresh-replay", self.payload), saved)
        self.assertEqual(self.turn("fresh-replay"), saved)
        changed = {**self.payload, "revision": "neither"}
        self.assertEqual(self.turn("different-confirmation", changed)["status"], "ANOTHER_REQUEST_PENDING")
        self.assertEqual(self.turn("continue-latest")["status"], "DOCS03_BACKUP_REQUIRED")
        self.assertEqual(self.select.call_count, 2)

    def test_different_confirmation_does_not_replace_pending(self):
        self.turn("first", self.payload)
        unrelated = {**self.payload, "revision": "different"}
        self.assertEqual(self.turn("different", unrelated)["status"], "ANOTHER_REQUEST_PENDING")
        self.select.assert_called_once()

    def test_session_binding_checked_before_returning_a_receipt(self):
        self.allow_update()
        self.turn("first", self.payload)
        self.land_receipt()
        self.assertEqual(self.turn("different-chat", conversation_id="other-chat")["status"],
                         "DOCS03_JOURNAL_MISSING")
        with self.assertRaisesRegex(PermissionError, "WRONG_LOGIN_DOCUMENT"):
            self.turn("wrong-doc", document={"documentId": "different", "revisionId": "fixture-revision"})
        with self.assertRaisesRegex(PermissionError, "stale fixture login"):
            self.turn("wrong-revision", document={"documentId": "fixture-doc", "revisionId": "different"})
        self.assertEqual(self.turn("correct-chat")["result"]["request_id"], "confirmation")

    def test_pinned_candidate_reuses_exact_bytes_and_leaves_damaged_path_intact(self):
        project, conversation = "fixture-project", "original-chat"
        journal, _ = docs03._journal_directory(self.workspace, project, conversation, create=True)
        source = self.workspace / "candidate.xlsx"
        source.write_bytes(b"approved candidate")
        revision = sha256(source.read_bytes()).hexdigest()

        def pin(digest):
            return Path(docs03._pin_candidate(
                self.workspace, project, conversation, source, digest, "xlsx"))

        with self.assertRaisesRegex(ValueError, "DOCS03_CANDIDATE_DIGEST_MISMATCH"):
            pin("0" * 64)
        self.assertEqual(list(journal.iterdir()), [])
        saved = pin(revision)
        self.assertEqual(saved.parent, journal)
        self.assertEqual(saved.stat().st_mode & 0o077, 0)
        self.assertEqual(revision, sha256(saved.read_bytes()).hexdigest())
        self.assertEqual(pin(revision), saved)
        self.assertEqual(list(journal.iterdir()), [saved])
        saved.write_bytes(b"changed candidate")
        rebuilt = pin(revision)
        self.assertNotEqual(saved, rebuilt)
        self.assertEqual(rebuilt.parent, journal)
        self.assertEqual(rebuilt.stat().st_mode & 0o077, 0)
        self.assertEqual(rebuilt.read_bytes(), source.read_bytes())
        self.assertEqual(saved.read_bytes(), b"changed candidate")

    def test_direct_account_entry_uses_the_registered_workbook_download(self):
        source = self.workspace / "ledger.db"
        source.write_bytes(b"fixture")
        workbook_folder = self.workspace / "separate-download"
        workbook_folder.mkdir()
        workbook = workbook_folder / "mou_03_股票配置選擇進度.xlsx"
        download = Mock(return_value=("wrong-id", workbook))
        select = Mock(return_value={"status": "FAMILY03_ACCOUNT_PREVIEW"})
        build = Mock(return_value=SimpleNamespace(
            auth=SimpleNamespace(family_login=self.auth), select=select))
        args = dict(auth=self.auth, document_id="fixture-doc",
                    document={"documentId": "fixture-doc", "revisionId": "fixture-revision"},
                    project_id="fixture-project", conversation_id="original-chat",
                    workspace_dir=self.workspace, message_id="confirm",
                    project_name="MOU", login_account="MOU", family_alias="mou",
                    client_id=self.auth.client_id, downloaded_db_path=source,
                    official_drive_file_id="ledger-id", verified_drive_sha256=sha256(source.read_bytes()).hexdigest(),
                    mutation_staging_dir=self.workspace, download_original=Mock(),
                    native_writeback=True, payload=self.payload, progress_file_id="workbook-id",
                    download_progress=download)
        original_load = docs03._load_module
        with patch.object(docs03, "_load_module", side_effect=lambda name:
                          SimpleNamespace(build_project_menu=build)
                          if name == "on_demand_project" else original_load(name)):
            with self.assertRaisesRegex(PermissionError, "DOCS03_PROGRESS_BINDING_MISMATCH"):
                docs03.run_project_docs03(**args)
            build.assert_not_called()
            download.return_value = ("workbook-id", workbook)
            self.assertEqual(docs03.run_project_docs03(**args)["status"], "FAMILY03_ACCOUNT_PREVIEW")
        build.assert_called_once()
        self.assertEqual(build.call_args.kwargs["family03_progress_path"], workbook)

    def test_account_preflight_uses_fresh_drive_bytes_and_prefers_original_receipt(self):
        import sqlite3

        cases = {
            "download moved": "DOCS03_DRIVE_UPDATE_REQUIRED",
            "receipt became visible": "PERSISTED_REMOTE_VERIFIED",
            "ledger changed": "DOCS03_PREVIEW_STALE",
            "workbook changed": "DOCS03_PREVIEW_STALE",
            "journal copy gone": "DOCS03_PREVIEW_STALE",
        }
        for case, expected in cases.items():
            with self.subTest(case=case), TemporaryDirectory(dir=self.workspace) as folder:
                root = Path(folder)
                source, backup, latest = (root / name for name in ("turn1.db", "backup.db", "turn2.db"))
                workbook = root / "progress.xlsx"
                mutation_fixture.seed(source)
                copyfile(source, backup)
                copyfile(source, latest)
                workbook.write_bytes(b"preview workbook")
                self.auth.user_id = "JO"
                self.auth.client_id = mutation_fixture.CLIENT
                binding = dict(auth=self.auth, login_account="JO", client_id=mutation_fixture.CLIENT,
                    family_alias="Joseph", official_drive_file_id="ledger-id", staging_dir=root)
                stager = mutation_fixture.MUT.OnDemandMutationStager(
                    **binding, downloaded_db_path=source, verified_drive_sha256=sha256(source.read_bytes()).hexdigest())
                stage = stager.stage("adjust_target", {
                    "request_id": "fixture-confirm", "owner_confirmed": True,
                    "record": {"confirmed": True, "source_reference": "fixture",
                               "allocations": [{"instrument_key": "VT", "weight": "1"}]},
                })
                select = Mock(return_value={"status": "DB_WRITEBACK_REQUIRED", "result": stage})
                menu = SimpleNamespace(auth=SimpleNamespace(family_login=self.auth), select=select)
                download = Mock(return_value=("ledger-id", source))
                payload = {**self.payload, "revision": sha256(workbook.read_bytes()).hexdigest()}
                context = dict(auth=self.auth, document_id="fixture-doc",
                    document={"documentId": "fixture-doc", "revisionId": "fixture-revision"},
                    project_id="fixture-project", conversation_id="original-chat", workspace_dir=root,
                    project_name="fixture", login_account="JO", client_id=self.auth.client_id,
                    family_alias="Joseph", official_drive_file_id="ledger-id", mutation_staging_dir=root,
                    download_original=download, native_writeback=True, progress_file_id="workbook-id",
                    download_progress=lambda _: ("workbook-id", workbook), build_original_menu=lambda _: menu)

                first = docs03.run_project_docs03(**context, message_id="first", payload=payload,
                    downloaded_db_path=source, verified_drive_sha256=sha256(source.read_bytes()).hexdigest())
                self.assertEqual(first["status"], "DOCS03_BACKUP_REQUIRED")
                if case in ("receipt became visible", "workbook changed"):
                    workbook.write_bytes(b"updated workbook")
                if case == "receipt became visible":
                    copyfile(stage["writeback_plan"]["candidate"]["path"], latest)
                if case == "ledger changed":
                    with sqlite3.connect(latest) as db:
                        db.execute("CREATE TABLE independent_change (flag TEXT)")
                source.unlink()
                Path(stage["writeback_plan"]["candidate"]["path"]).unlink()
                if case == "journal copy gone":
                    journal, _ = docs03._journal_directory(
                        root, context["project_id"], context["conversation_id"], create=False)
                    next(journal.glob("upload-*.db")).unlink()
                download.side_effect = [("ledger-id", backup), ("ledger-id", latest)]
                result = docs03.run_project_docs03(**context, message_id="continue",
                    downloaded_db_path=latest, verified_drive_sha256=sha256(latest.read_bytes()).hexdigest(),
                    verified_backup=("backup-id", backup))
                self.assertEqual(result["status"], expected)
                self.assertEqual("update_file_args" in result, case == "download moved")
                if case == "receipt became visible":
                    self.assertEqual(result["result"]["request_id"], "fixture-confirm")
                    self.assertEqual(result["result"]["sha256"], sha256(latest.read_bytes()).hexdigest())
                select.assert_called_once()

    def test_native_writeback_checks_backup_and_receipt_account(self):
        source = self.workspace / "downloaded.db"
        remote = self.workspace / "remote.db"
        backup = self.workspace / "backup.db"
        mutation_fixture.seed(source)
        copyfile(source, remote)
        copyfile(source, backup)
        self.auth.user_id = "JO"
        self.auth.client_id = mutation_fixture.CLIENT
        sources = {
            "login_account": "JO", "client_id": mutation_fixture.CLIENT,
            "family_alias": "Joseph", "official_drive_file_id": "original-db",
            "downloaded_db_path": source, "verified_drive_sha256": sha256(source.read_bytes()).hexdigest(),
        }
        stager = mutation_fixture.MUT.OnDemandMutationStager(
            auth=self.auth, staging_dir=self.workspace, **sources)

        def select(number, *, payload):
            self.assertEqual(number, 3)
            self.assertEqual(payload, self.payload)
            result = stager.stage("adjust_target", {
                "request_id": "confirmation", "owner_confirmed": True,
                "record": {"confirmed": True, "source_reference": "fixture",
                           "allocations": [{"instrument_key": "VT", "weight": "1"}]},
            })
            return {"status": "DB_WRITEBACK_REQUIRED", "result": result}

        def download(file_id):
            self.assertEqual(file_id, "original-db")
            return file_id, remote

        def turn(message_id, **overrides):
            args = {
                "auth": self.auth, "document_id": "fixture-doc",
                "document": {"documentId": "fixture-doc", "revisionId": "fixture-revision"},
                "project_id": "fixture-project", "conversation_id": "original-chat",
                "workspace_dir": self.workspace, "message_id": message_id,
                "project_name": "fixture", "mutation_staging_dir": self.workspace,
                "download_original": download, "native_writeback": True,
                **sources,
            }
            return docs03.run_project_docs03(**(args | overrides))

        original_load = docs03._load_module
        build = Mock(return_value=SimpleNamespace(
            auth=SimpleNamespace(family_login=self.auth), select=select))
        with patch.object(docs03, "_load_module", side_effect=lambda name:
                          SimpleNamespace(build_project_menu=build)
                          if name == "on_demand_project" else original_load(name)):
            self.assertEqual(turn("first", payload=self.payload)["status"], "DOCS03_BACKUP_REQUIRED")
            with self.assertRaisesRegex(ValueError, "DISTINCT_REMOTE_BACKUP_REQUIRED"):
                turn("wrong-backup", verified_backup=("original-db", backup))
            other = docs03._DriveWriteSlot(self.workspace, "original-db", "fixture-project", "other-chat")
            other_key = {**self.key, "request_id": "other-confirmation"}
            self.assertTrue(other.acquire(other_key))
            blocked = turn("while-other-is-writing", verified_backup=("backup-id", backup))
            self.assertEqual(blocked["status"], "DOCS03_DRIVE_WRITE_PENDING")
            self.assertNotIn("update_file_args", blocked)
            other.release(other_key)
            staged = turn("verified-backup", verified_backup=("backup-id", backup))
            self.assertEqual(staged["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
            self.assertEqual(staged["update_file_args"]["fileId"], "original-db")
            copyfile(staged["update_file_args"]["file_uri"], remote)
            saved = turn("after-write")
            self.assertEqual(saved["status"], "PERSISTED_REMOTE_VERIFIED")
            with self.assertRaisesRegex(PermissionError, "DOCS03_RECEIPT_BINDING_MISMATCH"):
                turn("after-write", official_drive_file_id="different-db")
            with self.assertRaisesRegex(PermissionError, "DOCS03_PROJECT_ACCOUNT_MISMATCH"):
                turn("after-write", login_account="AR")
            self.assertEqual(turn("new-message", payload=self.payload), saved)
            build.assert_called_once()


class Docs03NativeHostTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.auth = TestLogin()
        self.ledger = self.root / "ledger.db"
        self.ledger.write_bytes(b"fixture ledger")
        self.workbook = self.root / "mou_03_股票配置選擇進度.xlsx"
        self.download_ledger = Mock(return_value=("ledger-id", self.ledger))
        self.download_workbook = Mock(return_value=("progress-id", self.workbook))
        self.build_menu = Mock()

    def turn(self, payload=None, **overrides):
        opts = dict(auth=self.auth, document_id="fixture-doc",
                    document={"documentId": "fixture-doc", "revisionId": "fixture-revision"},
                    project_id="fixture-project", conversation_id="original-chat",
                    workspace_dir=self.root, message_id="fixture-message",
                    project_name="MOU", login_account="MOU", client_id=self.auth.client_id,
                    family_alias="mou", official_drive_file_id="ledger-id",
                    progress_file_id="progress-id", download_original=self.download_ledger,
                    download_progress=self.download_workbook, build_original_menu=self.build_menu,
                    mutation_staging_dir=self.root, payload=payload,
                    verified_account_backup=("ledger-backup", self.ledger),
                    verified_progress_backup=("progress-backup", self.workbook))
        return docs03.run_project_docs03_native_turn(**(opts | overrides))

    def test_missing_host_inputs_and_wrong_login_stop_before_downloading(self):
        for edits, error, message in (
                ({"conversation_id": None}, ValueError, "TRUSTED_CONVERSATION_BINDING_REQUIRED"),
                ({"message_id": None}, ValueError, "STABLE_MESSAGE_ID_REQUIRED"),
                ({"workspace_dir": None}, ValueError, "DOCS03_WORKSPACE_DIRECTORY_REQUIRED"),
                ({"progress_file_id": "ledger-id"}, ValueError, "DOCS03_DISTINCT_SOURCE_IDS_REQUIRED"),
                ({"login_account": "AR"}, PermissionError, "DOCS03_PROJECT_ACCOUNT_MISMATCH"),
                ({"document": {"documentId": "wrong"}}, PermissionError, "WRONG_LOGIN_DOCUMENT")):
            with self.subTest(edits=edits), self.assertRaisesRegex(error, message):
                self.turn(**edits)
        self.download_ledger.assert_not_called()
        self.download_workbook.assert_not_called()
        self.build_menu.assert_not_called()

    def test_host_binding_diagnostic_and_three_routes_stop_without_side_effects(self):
        private_missing = self.root / "unavailable-workspace"
        loop = self.root / "workspace-loop"
        loop.symlink_to(loop)
        cases = (
            ("project_id", None, "missing", "TRUSTED_CONVERSATION_BINDING_REQUIRED"),
            ("project_id", " ", "missing", "TRUSTED_CONVERSATION_BINDING_REQUIRED"),
            ("conversation_id", None, "missing", "TRUSTED_CONVERSATION_BINDING_REQUIRED"),
            ("conversation_id", 17, "invalid", "TRUSTED_CONVERSATION_BINDING_REQUIRED"),
            ("message_id", None, "missing", "STABLE_MESSAGE_ID_REQUIRED"),
            ("message_id", "x" * 257, "invalid", "STABLE_MESSAGE_ID_REQUIRED"),
            ("workspace_dir", None, "missing", "DOCS03_WORKSPACE_DIRECTORY_REQUIRED"),
            ("workspace_dir", private_missing, "unavailable", "DOCS03_WORKSPACE_DIRECTORY_REQUIRED"),
            ("workspace_dir", self.ledger, "unavailable", "DOCS03_WORKSPACE_DIRECTORY_REQUIRED"),
            ("workspace_dir", loop, "unavailable", "DOCS03_WORKSPACE_DIRECTORY_REQUIRED"),
        )
        context = dict(project_id="fixture-project", conversation_id="original-chat",
                       message_id="fixture-message", workspace_dir=self.root)
        before = set(self.root.iterdir())
        for payload in (None, {"action": "confirm_account", "revision": "before"},
                        {"revision": "before", "question_id": "goal", "key": "goal", "reply": "成長"}):
            for field, value, state, code in cases:
                with self.subTest(payload=payload, field=field, state=state, value=value):
                    problem = {field: value}
                    check = docs03.inspect_docs03_host_context(**(context | problem))
                    self.assertEqual(check["status"], "DOCS03_HOST_CONTEXT_UNAVAILABLE")
                    self.assertEqual(check["fields"][field], state)
                    self.assertEqual(check["error"], code)
                    self.assertNotIn("fixture-project", str(check))
                    self.assertNotIn(str(self.root), str(check))
                    with self.assertRaisesRegex(ValueError, code):
                        self.turn(payload, **problem)
        self.assertEqual(set(self.root.iterdir()), before)
        self.download_ledger.assert_not_called()
        self.download_workbook.assert_not_called()
        self.build_menu.assert_not_called()

    def test_host_binding_diagnostic_reports_available_fields_without_claiming_runtime_trust(self):
        before = set(self.root.iterdir())
        empty = docs03.inspect_docs03_host_context()
        self.assertEqual(set(empty["fields"].values()), {"missing"})
        result = docs03.inspect_docs03_host_context(
            project_id="fixture-project", conversation_id="original-chat",
            message_id="fixture-message", workspace_dir=self.root)
        self.assertEqual(result["status"], "DOCS03_HOST_CONTEXT_INPUTS_PRESENT")
        self.assertEqual(set(result["fields"].values()), {"present"})
        self.assertEqual(set(self.root.iterdir()), before)

    def test_host_probe_two_turn_matrix_across_processes(self):
        cases = (
            ("two messages", {}, "DOCS03_HOST_PROBE_VERIFIED"),
            ("same message", {"message_id": "first"}, "DOCS03_HOST_PROBE_SAME_MESSAGE"),
            ("wrong project", {"project_id": "other-project"}, "DOCS03_HOST_PROBE_NOT_FOUND"),
            ("wrong conversation", {"conversation_id": "other-chat"}, "DOCS03_HOST_PROBE_NOT_FOUND"),
            ("new workspace", {"different_workspace": True}, "DOCS03_HOST_PROBE_NOT_FOUND"),
            ("wrong check", {"check_id": "b" * 32}, "DOCS03_HOST_PROBE_NOT_FOUND"),
            ("verify before start", {"skip_start": True}, "DOCS03_HOST_PROBE_NOT_FOUND"),
            ("repeat first turn", {"repeat_start": True}, "DOCS03_HOST_PROBE_VERIFIED"),
            ("repeat second turn", {"repeat_verify": True}, "DOCS03_HOST_PROBE_VERIFIED"),
            ("different third turn", {"next_message": True}, "DOCS03_HOST_PROBE_ALREADY_VERIFIED"),
        )

        def call(separate, **kwargs):
            if not separate:
                return docs03.probe_docs03_host_roundtrip(**kwargs)
            read_fd, write_fd = os.pipe()
            child = os.fork()
            if child == 0:
                os.close(read_fd)
                with os.fdopen(write_fd, "w") as pipe:
                    json.dump(docs03.probe_docs03_host_roundtrip(**kwargs), pipe)
                os._exit(0)
            os.close(write_fd)
            with os.fdopen(read_fd) as pipe:
                output = pipe.read()
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 0)
            return json.loads(output)

        for start_separate, verify_separate in ((False, False), (True, False),
                                                 (False, True), (True, True)):
            for case, overrides, expected in cases:
                with self.subTest(case=case, start_process=start_separate, verify_process=verify_separate), \
                        TemporaryDirectory(dir=self.root) as folder:
                    workspace = Path(folder)
                    alternate = workspace / "another-workspace"
                    alternate.mkdir()
                    base = dict(project_id="fixture-project", conversation_id="original-chat",
                                workspace_dir=workspace, check_id="a" * 32)
                    start = {**base, "action": "start", "message_id": "first"}
                    verify = {**base, "action": "verify", "message_id": "second"}
                    if not overrides.get("skip_start"):
                        self.assertEqual(call(start_separate, **start)["status"], "DOCS03_HOST_PROBE_STARTED")
                    if overrides.get("repeat_start"):
                        self.assertEqual(call(start_separate, **start)["status"], "DOCS03_HOST_PROBE_STARTED")
                        self.assertEqual(call(start_separate, **{**start, "message_id": "wrong"})["status"],
                                         "DOCS03_HOST_PROBE_START_CONFLICT")
                    for field in ("project_id", "conversation_id", "message_id", "check_id"):
                        if field in overrides:
                            verify[field] = overrides[field]
                    if overrides.get("different_workspace"):
                        verify["workspace_dir"] = alternate
                    result = call(verify_separate, **verify)
                    if overrides.get("repeat_verify") or overrides.get("next_message"):
                        self.assertEqual(result["status"], "DOCS03_HOST_PROBE_VERIFIED")
                        if overrides.get("next_message"):
                            verify["message_id"] = "third"
                        result = call(verify_separate, **verify)
                    self.assertEqual(result["status"], expected)
                    if expected == "DOCS03_HOST_PROBE_NOT_FOUND":
                        self.assertEqual(list(alternate.iterdir()), [])
                    self.assertNotIn("original-chat", str(result))
                    self.assertNotIn("fixture-project", str(result))
                    self.assertNotIn(str(workspace), str(result))
        self.download_ledger.assert_not_called()
        self.download_workbook.assert_not_called()
        self.build_menu.assert_not_called()

    def test_native_first_dispatch_rejects_changed_sources_before_downloading(self):
        self.download_ledger.side_effect = TimeoutError("ledger could not be loaded")
        result = self.turn({"action": "confirm_account", "revision": "original"})
        self.assertEqual(result["status"], "DOCS03_READ_RETRY_REQUIRED")
        self.download_ledger.reset_mock(side_effect=True)
        for candidate in ({"official_drive_file_id": "other-ledger"}, {"progress_file_id": "other-excel"}):
            with self.subTest(changed=candidate), \
                    self.assertRaisesRegex(PermissionError, "DOCS03_ORIGINAL_SOURCE_BINDING_CHANGED"):
                self.turn(message_id="continue", **candidate)
        self.download_ledger.assert_not_called()
        self.download_workbook.assert_not_called()
        with patch.object(docs03, "run_project_docs03", return_value={"status": "DOCS03_BACKUP_REQUIRED"}) as account:
            self.assertEqual(self.turn(message_id="continue")["status"], "DOCS03_BACKUP_REQUIRED")
        self.assertEqual(account.call_args.kwargs["payload"],
                         {"action": "confirm_account", "revision": "original"})

    def test_excel_uses_same_host_menu_with_only_the_excel_backup(self):
        answer = dict(revision="original", question_id="choice", key="goal", reply="成長")

        def stage(**args):
            self.assertEqual(args["verified_backup"], ("progress-backup", self.workbook))
            self.assertEqual(args["payload"], answer)
            downloaded, path = args["download_progress"]("progress-id")
            self.assertEqual(downloaded, "progress-id")
            args["build_menu"](self.auth, path)
            return {"status": "DOCS03_BACKUP_REQUIRED"}

        with patch.object(docs03, "run_project_docs03_progress", side_effect=stage) as progress, \
                patch.object(docs03, "run_project_docs03") as account:
            self.assertEqual(self.turn(answer)["status"], "DOCS03_BACKUP_REQUIRED")
        progress.assert_called_once()
        account.assert_not_called()
        self.build_menu.assert_called_once_with(self.auth, self.workbook, self.ledger)

    def test_excel_receipt_can_be_recovered_after_relogin_without_ledger(self):
        from openpyxl import Workbook

        event = "a" * 64
        book = Workbook()
        book.active.title = "選擇進度"
        book.active.append(["股票配置・選擇進度", "mou"])
        history = book.create_sheet("選擇歷程")
        history.append(["事件識別", "家人"])
        book.save(self.workbook)
        revision = sha256(self.workbook.read_bytes()).hexdigest()
        candidate = self.root / "candidate.xlsx"
        history.append([event, "mou"])
        book.active.append(["續選位置", "偏好年報酬"])
        book.save(candidate)
        backup = self.root / "backup.xlsx"
        copyfile(self.workbook, backup)

        def select(number, *, payload):
            self.assertEqual(number, 3)
            self.assertEqual(set(payload), {"revision", "question_id", "key", "reply"})
            return {"status": "FAMILY03_PROGRESS_WRITEBACK_REQUIRED", "result": {
                "status": "FAMILY03_PROGRESS_WRITEBACK_REQUIRED", "本人": "mou",
                "檔名": self.workbook.name, "原檔摘要": revision, "新檔摘要": sha256(candidate.read_bytes()).hexdigest(),
                "候選檔": str(candidate), "事件識別": event,
                "讀回入口": {"event_id": event, "source_revision": revision}}}

        self.build_menu.return_value = SimpleNamespace(
            auth=SimpleNamespace(family_login=self.auth), select=select)
        answer = dict(revision=revision, question_id="choice", key="goal", reply="成長")
        self.assertEqual(self.turn(answer, verified_progress_backup=None)["status"], "DOCS03_BACKUP_REQUIRED")
        candidate.unlink()
        other = docs03._DriveWriteSlot(self.root, "progress-id", "fixture-project", "other-chat")
        other_key = {"file_id": "progress-id", "request_id": "other-excel-event"}
        self.assertTrue(other.acquire(other_key))
        direct = docs03.run_project_docs03_progress(
            auth=self.auth, document_id="fixture-doc",
            document={"documentId": "fixture-doc", "revisionId": "fixture-revision"},
            project_id="fixture-project", conversation_id="original-chat",
            workspace_dir=self.root, message_id="direct-while-other-is-writing",
            login_account="MOU", client_id=self.auth.client_id, family_alias="mou",
            progress_file_id="progress-id", download_progress=self.download_workbook,
            build_menu=lambda *_: self.fail("a staged answer must not re-open the menu"),
            verified_backup=("backup-id", backup))
        self.assertEqual(direct["status"], "DOCS03_DRIVE_WRITE_PENDING")
        self.assertNotIn("update_file_args", direct)
        other.release(other_key)
        update = self.turn(message_id="backup", verified_progress_backup=("backup-id", backup))
        self.assertEqual(update["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
        uploaded_artifact = Path(update["update_file_args"]["file_uri"])
        self.assertEqual(uploaded_artifact.stat().st_mode & 0o077, 0)
        self.assertNotEqual(uploaded_artifact, candidate)
        copyfile(uploaded_artifact, self.workbook)
        self.download_ledger.reset_mock(side_effect=True)
        self.download_ledger.side_effect = FileNotFoundError("ledger unavailable")
        self.download_workbook.reset_mock()
        with self.assertRaisesRegex(PermissionError, "stale fixture login"):
            self.turn(message_id="expired", document={"documentId": "fixture-doc", "revisionId": "expired"})
        self.download_workbook.assert_not_called()
        self.auth = TestLogin()
        self.download_workbook.return_value = ("another-id", self.workbook)
        with self.assertRaisesRegex(PermissionError, "DOCS03_PROGRESS_BINDING_MISMATCH"):
            self.turn(message_id="wrong-workbook-id")
        self.download_workbook.return_value = ("progress-id", self.workbook)
        book.active["B1"] = "someone-else"
        book.save(self.workbook)
        with self.assertRaisesRegex(PermissionError, "FAMILY03_PROGRESS_OWNER_MISMATCH"):
            self.turn(message_id="wrong-workbook-owner")
        book.active["B1"] = "mou"
        history.append([event, "mou"])
        book.save(self.workbook)
        with self.assertRaisesRegex(ValueError, "FAMILY03_DUPLICATE_PROGRESS_EVENT"):
            self.turn(message_id="duplicate-event")
        copyfile(uploaded_artifact, self.workbook)
        reply = self.turn(message_id="after-relogin")
        self.assertEqual(reply["status"], "PERSISTED_REMOTE_VERIFIED")
        self.assertEqual(reply["result"]["progress_receipt"]["事件序號"], 1)
        self.assertEqual(reply["result"]["progress_receipt"]["讀回時續選位置"], "偏好年報酬")
        self.assertTrue(reply["result"]["progress_receipt"]["讀回時為最新作答"])
        self.assertEqual(self.turn(message_id="answer-redelivered", payload=answer), reply)
        self.download_workbook.reset_mock()
        for changed in ({"progress_file_id": "other-workbook"},
                        {"official_drive_file_id": "other-ledger"}):
            with self.subTest(changed=changed), self.assertRaisesRegex(
                    PermissionError, "DOCS03_ORIGINAL_SOURCE_BINDING_CHANGED"):
                self.turn(message_id="after-relogin", **changed)
        self.download_workbook.assert_not_called()
        self.assertEqual(self.turn(message_id="after-relogin"), reply)
        self.download_ledger.assert_not_called()
        self.build_menu.assert_called_once()

    def test_native_account_resume_reads_one_fresh_ledger_without_reopening_menu(self):
        source = self.ledger
        source.unlink()
        mutation_fixture.seed(source)
        self.auth.user_id = "JO"
        self.auth.client_id = mutation_fixture.CLIENT
        member = dict(login_account="JO", family_alias="Joseph")
        self.workbook = self.root / "Joseph_03_股票配置選擇進度.xlsx"
        self.workbook.write_bytes(b"fixture preview")
        self.download_workbook.return_value = ("progress-id", self.workbook)
        stager = mutation_fixture.MUT.OnDemandMutationStager(
            auth=self.auth, **member, client_id=self.auth.client_id,
            official_drive_file_id="ledger-id", downloaded_db_path=source,
            verified_drive_sha256=sha256(source.read_bytes()).hexdigest(), staging_dir=self.root)
        staged = stager.stage("adjust_target", {
            "request_id": "fixture-confirm", "owner_confirmed": True,
            "record": {"confirmed": True, "source_reference": "fixture",
                       "allocations": [{"instrument_key": "VT", "weight": "1"}]},
        })
        self.build_menu.return_value = SimpleNamespace(
            auth=SimpleNamespace(family_login=self.auth),
            select=Mock(return_value={"status": "DB_WRITEBACK_REQUIRED", "result": staged}))
        payload = dict(action="confirm_account", revision=sha256(self.workbook.read_bytes()).hexdigest())
        self.assertEqual(self.turn(payload, verified_account_backup=None, **member)["status"],
                         "DOCS03_BACKUP_REQUIRED")
        backup = self.root / "original-backup.db"
        copyfile(source, backup)
        update = self.turn(message_id="backup", verified_account_backup=("backup-id", backup), **member)
        self.assertEqual(update["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
        copyfile(update["update_file_args"]["file_uri"], source)
        self.download_ledger.reset_mock()
        self.download_workbook.reset_mock()
        self.download_ledger.side_effect = [("ledger-id", source), TimeoutError("unexpected second download")]
        reply = self.turn(message_id="continue", **member)
        self.assertEqual(reply["status"], "PERSISTED_REMOTE_VERIFIED")
        self.assertEqual(reply["result"]["request_id"], "fixture-confirm")
        self.download_ledger.assert_called_once_with("ledger-id")
        self.download_workbook.assert_not_called()
        self.assertEqual(self.turn(payload, message_id="replay", **member), reply)
        self.download_ledger.assert_called_once_with("ledger-id")
        self.build_menu.assert_called_once()

    def test_account_uses_same_host_menu_and_rejects_mismatched_downloads(self):
        payload = dict(action="confirm_account", revision="original")

        def stage(**args):
            self.assertEqual(args["verified_backup"], ("ledger-backup", self.ledger))
            self.assertNotIn("verified_drive_sha256", args)
            args["build_original_menu"](self.auth)
            return {"status": "DOCS03_BACKUP_REQUIRED"}

        with patch.object(docs03, "run_project_docs03", side_effect=stage) as account, \
                patch.object(docs03, "run_project_docs03_progress") as progress:
            self.download_ledger.return_value = ("other-id", self.ledger)
            with self.assertRaisesRegex(PermissionError, "DOCS03_WRITEBACK_BINDING_MISMATCH"):
                self.turn(payload)
            self.build_menu.assert_not_called()
            self.download_workbook.assert_not_called()
            self.download_ledger.return_value = ("ledger-id", self.ledger)
            self.download_workbook.return_value = ("other-id", self.workbook)
            with self.assertRaisesRegex(PermissionError, "DOCS03_PROGRESS_BINDING_MISMATCH"):
                self.turn()
            self.build_menu.assert_not_called()
            self.download_workbook.return_value = ("progress-id", self.workbook)
            self.assertEqual(self.turn()["status"], "DOCS03_BACKUP_REQUIRED")
        progress.assert_not_called()
        self.build_menu.assert_called_once_with(self.auth, self.workbook, self.ledger)

    def test_account_preview_to_same_file_receipt_matrix(self):
        cases = ("normal", "delayed receipt", "download retry", "workbook changed",
                 "ledger changed", "candidate lost", "same backup ID", "different backup bytes",
                 "stale confirmation", "receipt during preflight")
        for from_document in (False, True):
            for combined in (False, True):
                for case in cases:
                    with self.subTest(from_document=from_document, combined=combined, case=case), \
                            TemporaryDirectory() as folder:
                        self.check_account_preview_receipt(Path(folder), from_document, combined, case)

    def test_account_candidate_recovery_matrix(self):
        cases = ("candidate lost", "candidate changed", "candidate empty",
                 "candidate changed after send", "candidate lost after save")
        for from_document in (False, True):
            for combined in (False, True):
                for case in cases:
                    with self.subTest(from_document=from_document, combined=combined, case=case), \
                            TemporaryDirectory() as folder:
                        self.check_account_preview_receipt(Path(folder), from_document, combined, case)

    def test_account_incomplete_download_recovers_original_receipt_matrix(self):
        for from_document in (False, True):
            for combined in (False, True):
                for case in READBACK_CASES:
                    with self.subTest(from_document=from_document, combined=combined, case=case), \
                            TemporaryDirectory() as folder:
                        self.check_account_preview_receipt(Path(folder), from_document, combined, case)

    def check_account_preview_receipt(self, root, from_document, combined, case):
        from openpyxl import Workbook

        source = root / "remote.db"
        backup = root / "backup.db"
        workbook = root / "Joseph_03_股票配置選擇進度.xlsx"
        mutation_fixture.seed(source)
        auth = TestLogin()
        auth.user_id, auth.client_id = "JO", mutation_fixture.CLIENT
        book = Workbook()
        book.active.title = "選擇進度"
        book.active["A1"] = "已指定方案一"
        book.save(workbook)
        workbook_revision = sha256(workbook.read_bytes()).hexdigest()
        target = docs03._load_module("family03_target")
        positions = [{"ticker": "VT", "weight": {"value_state": "KNOWN", "value": 1}}]
        if from_document:
            pack = {"target": {"target_hash": "approved-hash", "target_version": 1, "payload": {
                "draft": {"original_allocation_version": "approved", "target_lines": [
                    {"asset_type": "股票ETF", "weight": {"value": 1}}]}}},
                "trusted_approved_target_source": {"source_reference": "synthetic"}}
            preview = target.document_preview({"方案": "方案一"}, {"VT": 100},
                workbook_revision, {"source_sha256": sha256(source.read_bytes()).hexdigest()}, pack)
            # Use the fixture's registered instrument; catalogue mapping has its own tests.
            preview["allocations"] = [{"instrument_key": "VT", "weight": "1"}]
            self.assertNotEqual(preview["revision"], workbook_revision)
        else:
            with sqlite3.connect(source) as db:
                db.execute("INSERT INTO final_target_version VALUES "
                           "(?, 'LONG_TERM', 1, NULL, 'CONFIRMED', 'COMPLETE', "
                           "NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL)", (auth.client_id,))
                db.execute("INSERT INTO final_target_allocation VALUES "
                           "(?, 'LONG_TERM', 1, 'VT', 1000000, 'ACCEPTED', NULL, NULL, NULL)",
                           (auth.client_id,))
            snapshot = {"source_sha256": sha256(source.read_bytes()).hexdigest(), "tables": {
                "final_target_version": [{"target_key": "LONG_TERM", "version_no": 1,
                                          "lifecycle_state": "CONFIRMED", "completeness_state": "COMPLETE"}],
                "portfolio_instrument": [{"instrument_key": "VT", "ticker": "VT", "instrument_type": "STOCK"}],
                "final_target_allocation": [{"target_key": "LONG_TERM", "version_no": 1,
                                             "instrument_key": "VT", "weight_units": 1000000}],
            }}
            with patch.object(target, "bond_tickers", return_value=set()):
                preview = target.account_preview(snapshot, {"方案": "方案一"},
                                                 {"VT": 100}, {}, None, workbook_revision)
        original_count = 0 if from_document else 1
        copyfile(source, backup)
        payload = {"action": "confirm_account", "owner_confirmed": True,
                   "revision": preview["revision"], "source_sha256": preview["帳本摘要"]}
        project = docs03._load_module("on_demand_project")
        load = project._load

        def load_for_writeback_test(path, name):
            module = load(path, name)
            if path.name == "family03_plans.py":
                return SimpleNamespace(menu_handler=lambda *_a, **_kw: lambda _data: preview)
            if path.name != "family03_confirmation.py":
                return module

            # These tests isolate receipt delivery from the C engine. The
            # caller still supplies only the four public confirmation fields.
            def confirm(*, preview, payload, client_id, file_id, source_provider, validator, writer):
                if payload["revision"] != preview["revision"]:
                    raise ValueError("方案或帳本已有更新")
                result = {
                    "work6_snapshot_id": "fixture-confirmation", "loop_status": "FINAL_TARGET_CONFIRMED",
                    "identity": {"client_id": client_id}, "route": {"decision": "C_ONLY"},
                    "final_target_engine_result": {"formal_output_eligibility": {"eligible": True, "scope": "FULL"}},
                    "final_target": {"value_state": "KNOWN", "snapshot": {
                        "positions": positions, "confirmation_status": "CONFIRMED"}},
                }
                return writer(validator(preview, {**payload, "mentor_result": result}, client_id))

            return SimpleNamespace(confirm=confirm)

        with patch.object(project, "_load", side_effect=load_for_writeback_test):
            menu = project.build_project_menu(family_login=auth, project_name="Joseph",
                login_account="JO", client_id=auth.client_id, family_alias="Joseph",
                downloaded_db_path=source, official_drive_file_id="ledger-id",
                verified_drive_sha256=preview["帳本摘要"], mutation_staging_dir=root,
                family03_progress_path=workbook)

        download = Mock(return_value=("ledger-id", source))
        build = Mock(return_value=menu)
        args = dict(auth=auth, document_id="fixture-doc",
                    document={"documentId": "fixture-doc", "revisionId": "fixture-revision"},
                    project_id="fixture-project", conversation_id="original-chat", workspace_dir=root,
                    project_name="Joseph", login_account="JO", family_alias="Joseph", client_id=auth.client_id,
                    official_drive_file_id="ledger-id", progress_file_id="workbook-id",
                    download_original=download, download_progress=lambda _: ("workbook-id", workbook),
                    build_original_menu=build, mutation_staging_dir=root)

        def turn(message, data=None, saved_backup=None):
            with patch.object(project, "_load", side_effect=load_for_writeback_test):
                if combined:
                    return docs03.run_project_docs03_native_turn(**args, message_id=message, payload=data,
                                                                verified_account_backup=saved_backup)
                return docs03.run_project_docs03(**args, message_id=message, payload=data,
                                                 native_writeback=True, verified_backup=saved_backup)

        if case == "stale confirmation":
            with self.assertRaisesRegex(ValueError, "方案或帳本已有更新"):
                turn("stale", {**payload, "revision": "not-confirmed"})
        self.assertEqual(turn("confirm", payload)["status"], "DOCS03_BACKUP_REQUIRED")
        with sqlite3.connect(source) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM final_target_version").fetchone(), (original_count,))
        journal, _ = docs03._journal_directory(root, args["project_id"], args["conversation_id"], create=False)
        candidate = next(journal.glob("upload-*.db"))
        if case == "workbook changed":
            book.active["A1"] = "已指定方案二"
            book.save(workbook)
        elif case == "ledger changed":
            with sqlite3.connect(source) as db:
                db.execute("CREATE TABLE separate_update (note TEXT)")
        elif case == "candidate lost":
            candidate.unlink()
        elif case == "candidate changed":
            with candidate.open("ab") as artifact:
                artifact.write(b"altered candidate bytes")
        elif case == "candidate empty":
            candidate.write_bytes(b"")
        elif case == "same backup ID":
            with self.assertRaisesRegex(ValueError, "DISTINCT_REMOTE_BACKUP_REQUIRED"):
                turn("bad-backup", saved_backup=("ledger-id", backup))
        elif case == "different backup bytes":
            bad_backup = root / "bad-backup.db"
            copyfile(backup, bad_backup)
            with sqlite3.connect(bad_backup) as db:
                db.execute("CREATE TABLE separate_update (note TEXT)")
            with self.assertRaisesRegex(RuntimeError, "STALE_SOURCE_OR_BACKUP_MISMATCH"):
                turn("bad-backup", saved_backup=("bad-backup", bad_backup))
        elif case == "receipt during preflight":
            copyfile(candidate, source)
            download.side_effect = [("ledger-id", backup), ("ledger-id", source)]

        incomplete = root / "partial-download.db"
        if case == "readback preflight":
            incomplete.write_bytes(incomplete_download_bytes(source.read_bytes(), case))
            download.side_effect = [("ledger-id", source), ("ledger-id", incomplete)]
            retry = turn("partial-preflight", saved_backup=("backup-id", backup))
            self.assertEqual(retry["status"], "DOCS03_READ_RETRY_REQUIRED")
            self.assertNotIn("update_file_args", retry)
            download.side_effect = None

        update = turn("backup", saved_backup=("backup-id", backup))
        if case in ("workbook changed", "ledger changed", "candidate lost", "candidate changed", "candidate empty"):
            self.assertEqual(update["status"], "DOCS03_PREVIEW_STALE")
            self.assertNotIn("update_file_args", update)
            with sqlite3.connect(source) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM final_target_version").fetchone(), (original_count,))
            if case.startswith("candidate"):
                self.assertEqual(turn("continue-stale"), update)
                self.assertEqual(turn("fresh-confirmation", payload)["status"], "DOCS03_BACKUP_REQUIRED")
            return
        if case == "receipt during preflight":
            reply = update
            self.assertNotIn("update_file_args", reply)
            download.side_effect = None
        else:
            self.assertEqual(update["status"], "DOCS03_DRIVE_UPDATE_REQUIRED")
            self.assertEqual(update["update_file_args"]["fileId"], "ledger-id")
            if case == "delayed receipt":
                waiting = turn("waiting", saved_backup=("backup-id", backup))
                self.assertEqual(waiting["status"], "AWAIT_DRIVE_CONFIRMATION")
                self.assertNotIn("update_file_args", waiting)
            if case == "candidate changed after send":
                good_copy = root / "uploaded-by-connector.db"
                copyfile(candidate, good_copy)
                candidate.write_bytes(b"changed after send")
                pending = turn("candidate-no-longer-needed", saved_backup=("backup-id", backup))
                self.assertEqual(pending["status"], "AWAIT_DRIVE_CONFIRMATION")
                self.assertNotIn("update_file_args", pending)
                copyfile(good_copy, source)
            else:
                copyfile(update["update_file_args"]["file_uri"], source)
            if case == "candidate lost after save":
                candidate.unlink()
            if case == "download retry" and combined:
                download.side_effect = [TimeoutError("temporary read failure")]
                self.assertEqual(turn("retry")["status"], "DOCS03_READ_RETRY_REQUIRED")
                download.side_effect = None
            elif case == "download retry":
                download.side_effect = [TimeoutError("temporary read failure")]
                with self.assertRaises(TimeoutError):
                    turn("retry")
                download.side_effect = None
            if case in READBACK_CASES:
                incomplete.write_bytes(incomplete_download_bytes(source.read_bytes(), case))
                download.return_value = ("ledger-id", incomplete)
                messages = ("partial", "partial-again") if case == "readback repeated" else ("partial",)
                for message in messages:
                    retry = turn(message, saved_backup=("backup-id", backup))
                    self.assertEqual(retry["status"], "DOCS03_READ_RETRY_REQUIRED")
                    self.assertNotIn("update_file_args", retry)
                download.return_value = ("ledger-id", source)
            reply = turn("continue")
            if case in READBACK_CASES:
                self.assertEqual(turn("partial"), reply)
        self.assertEqual(reply["status"], "PERSISTED_REMOTE_VERIFIED")
        self.assertEqual(reply["result"]["request_id"], "fixture-confirmation")
        self.assertEqual(reply["result"]["business_result"]["version"], original_count + 1)
        self.assertEqual(turn("resend", payload), reply)
        self.assertEqual(turn("continue-again"), reply)
        with sqlite3.connect(source) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM final_target_version").fetchone(), (original_count + 1,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM _family_io_receipts").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT version_no, instrument_key, weight_units "
                                        "FROM final_target_allocation ORDER BY version_no").fetchall(),
                             [(version, "VT", 1000000) for version in range(1, original_count + 2)])
        self.assertEqual(sha256(backup.read_bytes()).hexdigest(), preview["帳本摘要"])


if __name__ == "__main__":
    unittest.main()
