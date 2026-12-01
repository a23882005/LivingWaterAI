"""No-host W7/W8 report menu integration. All member data synthetic."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import importlib.util
import unittest
import hashlib
import json
import sqlite3

HERE=Path(__file__).resolve().parent
W8=HERE.parent
FAMILY=W8.parent

def load(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

MENU=load(FAMILY/"W7"/"family_menu.py","w7_no_host_menu")
PROJECT=load(W8/"on_demand_project.py","w8_no_host_project")
READER=load(FAMILY/"W5"/"family_input.py","w5_reader_no_host")

CLIENT="fam_"+"a"*32


class Auth:
    user_id="JO"
    client_id=CLIENT
    active=False
    def login(self,password):
        if password!="testpass":raise PermissionError()
        self.active=True
    def require_login(self):
        if not self.active:raise PermissionError()
        return self.user_id
    def logout(self):
        self.active=False


class OldReportStore:
    login_account = "JO"
    client_id = CLIENT

    def __init__(self):
        report = b"%PDF-1.4 synthetic archived report"
        self.report = {
            "schema": "Family.ReportArchive.v1", "client_id": CLIENT, "state": "COMPLETE",
            "sequence": 1, "created_at": "2026-11-20T10:00:00+08:00", "target_version": "old-3",
            "files": [{"id": "old-pdf", "sha256": hashlib.sha256(report).hexdigest()}],
        }
        self.contents = {"old-manifest": json.dumps(self.report).encode(), "old-pdf": report}
        self.reads = []

    @contextmanager
    def locked(self, auth):
        assert auth.require_login() == self.login_account
        yield

    def list(self, kind):
        assert kind == "manifest"
        return [{"id": "old-manifest"}]

    def read(self, file_id):
        self.reads.append(file_id)
        return self.contents[file_id]


class NoHostReportMenus(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.auth=Auth()
        self.db=Path(self.temp.name)/"source.db"
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TABLE family_member_identity (client_id TEXT,family_alias TEXT)")
            db.execute("INSERT INTO family_member_identity VALUES(?,?)",(CLIENT,"Joseph"))
            for table in READER.TABLES:
                db.execute('CREATE TABLE "'+table+'" (client_id TEXT)')
        self.sha=hashlib.sha256(self.db.read_bytes()).hexdigest()

    def menu(self,**options):
        return PROJECT.build_project_menu(
            family_login=self.auth,project_name="Joseph",
            login_account="JO",client_id=CLIENT,family_alias="Joseph",
            downloaded_db_path=self.db,
            official_drive_file_id="unit_approved_id",
            verified_drive_sha256=self.sha,
            official_report_folder_id="unit_approved_folder",
            **options
        )

    def create_reviews(self, malformed=False):
        with sqlite3.connect(self.db) as db:
            db.execute("""CREATE TABLE holdings_review_record (
                client_id TEXT, review_id TEXT, operation_id TEXT, receipt_id TEXT,
                saved_at_utc TEXT, record_json TEXT)""")
            if malformed:
                db.execute("INSERT INTO holdings_review_record VALUES (?,?,?,?,?,?)",
                           (CLIENT, "new", "operation-new", "receipt-new", "2026-11-29T01:00:00Z", "{bad"))
            else:
                rows = (
                    ("old", "2026-11-28T23:40:00+08:00", 4, "unit_approved_id"),
                    ("new", "2026-11-28T16:30:00Z", 5, "unit_approved_id"),
                    ("other-file", "2026-11-30T06:00:00Z", 99, "another-file"),
                )
                for review_id, checked_at, version, file_id in rows:
                    data = {"review_id": review_id, "file_id": file_id, "checked_at_utc": checked_at,
                            "original_target": {"source": "SQLITE", "target_key": "LONG_TERM", "version": version}}
                    db.execute("INSERT INTO holdings_review_record VALUES (?,?,?,?,?,?)",
                               (CLIENT, review_id, "operation-" + review_id, "receipt-" + review_id,
                                "2026-11-30T09:00:00Z", json.dumps(data)))
        self.sha=hashlib.sha256(self.db.read_bytes()).hexdigest()

    def test_t32_verified_old_report_is_unchanged_and_summary_is_separately_dated(self):
        self.create_reviews()
        store = OldReportStore()
        old_files = dict(store.contents)
        menu = self.menu(report_store=store)
        self.assertEqual(menu.select(13, payload={"date": "2026-11-20"})["status"], "LOGIN_REQUIRED")
        result = menu.login("testpass")
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["result"], store.report)
        self.assertEqual(store.reads, ["old-manifest", "old-pdf"])
        self.assertEqual(store.contents, old_files)
        summary = result["latest_review_summary"]
        self.assertEqual(summary["review_id"], "new")
        self.assertEqual(summary["checked_at_taipei"], "2026-11-29T00:30:00+08:00")
        self.assertEqual(summary["original_target"]["version"], 5)
        self.assertEqual(summary["adoption_status"], "NOT_ADOPTED")
        self.assertNotIn("latest_review_summary", menu.select(13, payload={"date": "2026-11-19"}))

    def test_t32_nohost_keeps_original_lookup_plan_and_has_separate_summary(self):
        self.create_reviews()
        menu=self.menu()
        menu.login("testpass")
        result = menu.select(13, payload={"date": "2026-11-20"})
        self.assertEqual(result["status"], "REPORT_LOOKUP_REQUIRED")
        self.assertEqual(result["result"], {
            "status": "DRIVE_LOOKUP_REQUIRED", "folder_id": "unit_approved_folder",
            "member_alias": "Joseph", "date": "2026-11-20", "trade_authorization": "NONE",
        })
        self.assertEqual(result["latest_review_summary"]["review_id"], "new")
        self.assertNotIn("latest_review_summary", result["result"])

    def test_t32_adoption_summary_uses_only_official_receipt(self):
        source = load(W8/"formal_report_source.py", "review_summary")
        record = {"review_id": "new", "file_id": "unit_approved_id", "checked_at_utc": "2026-11-29T01:00:00Z",
                  "original_target": {"source": "DOCUMENT", "target_key": "LONG_TERM", "version": "v2.1"}}
        saved = {"review_id": "new", "saved_at_utc": "2026-11-29T02:00:00Z", "record": record}
        snapshot = {"holdings_reviews": {"new": saved}, "holdings_review_adoptions": {
            "new": {"file_id": "unit_approved_id", "adoption_status": "ADOPTED", "version": 1},
        }}
        summary = source.latest_review_summary(snapshot, file_id="unit_approved_id")
        self.assertEqual(summary["original_target"]["version"], "v2.1")
        self.assertEqual(summary["adopted_target_version"], 1)
        self.assertIn("已採用", summary["text"])

    def test_t33_old_report_survives_missing_empty_or_unreadable_reviews(self):
        for case in ("legacy-book", "empty-table", "unreadable-summary"):
            with self.subTest(case=case):
                if case == "empty-table":
                    self.create_reviews()
                    with sqlite3.connect(self.db) as db:
                        db.execute("DELETE FROM holdings_review_record")
                    self.sha=hashlib.sha256(self.db.read_bytes()).hexdigest()
                elif case == "unreadable-summary":
                    with sqlite3.connect(self.db) as db:
                        db.execute("DROP TABLE holdings_review_record")
                    self.create_reviews(malformed=True)
                store = OldReportStore()
                menu = self.menu(report_store=store)
                menu.login("testpass")
                old = menu.select(13)
                self.assertEqual(old["result"], store.report)
                self.assertNotIn("latest_review_summary", old)
                nohost = self.menu()
                nohost.login("testpass")
                tool = nohost.select(13)
                self.assertEqual(tool["status"], "REPORT_LOOKUP_REQUIRED")
                self.assertNotIn("latest_review_summary", tool)

    def test_previous_report_triggers_tool_lookup(self):
        menu=self.menu()
        menu.login("testpass")
        out=menu.select(13)
        self.assertEqual(out["status"],"REPORT_LOOKUP_REQUIRED")
        self.assertEqual(out["result"]["folder_id"],"unit_approved_folder")
        self.assertEqual(out["result"]["trade_authorization"],"NONE")

    def test_report_not_connected_is_not_false_success(self):
        menu=self.menu()
        menu.login("testpass")
        self.assertEqual(menu.select(14)["status"],"HANDLER_PENDING")

    def test_t33_generator_prepares_not_publishes_with_unreadable_review(self):
        self.create_reviews(malformed=True)
        # Patch only the W6 renderer for a routing test. Real W6 rendering is
        # independently tested against the approved pinned ZIP.
        actual_load=PROJECT._load
        def fake_load(path,name):
            if path.name=="on_demand_w6.py":
                class MockW6:
                    def __init__(self,*a,**kw):pass
                    def __call__(self,src,payload):
                        return {"qa_passed":True,
                            "renderer_contract":"Family.W6.v16.parameterized",
                            "client_id":CLIENT,"run_id":"r001",
                            "source_db_sha256":src["source_db_sha256"],
                            "source_digest":src["digest"],"w6_current_digest":"a"*64,
                            "data_as_of":"2026-10-26T11:00:00Z",
                            "analysis_version":"W6-v16",
                            "artifacts":{"report.pdf":b"%PDF-1.4 test",
                                         "index.html":b"<!doctype html>test"}}
                return SimpleNamespace(OnDemandW6Renderer=MockW6)
            return actual_load(path,name)
        with patch.object(PROJECT,"_load",side_effect=fake_load):
            menu=self.menu(
                trusted_w6_current_input_producer=lambda *a: None,
                approved_w6_renderer=lambda *a: None,
                report_staging_dir=self.temp.name)
            menu.login("testpass")
            result=menu.select(14)
        self.assertEqual(result["status"],"REPORT_UPLOAD_REQUIRED")
        self.assertEqual(result["result"]["status"],"STAGED_NOT_PERSISTED")
        self.assertTrue(all(Path(item["path"]).exists()
                            for item in result["result"]["uploads"]))
        html_plan=result["result"]["html_imports"]["index.html"]
        self.assertEqual(html_plan["status"],"HTML_IMPORT_READY_NOT_PERSISTED")
        self.assertEqual(html_plan["tool"],"mcp__Google_Drive__import_document")
        self.assertEqual(html_plan["import_args"]["upload_mode"],"keep_source_file_type")
        self.assertEqual(html_plan["import_args"]["parent_folder_id"],
                         "unit_approved_folder")
        self.assertTrue(Path(html_plan["import_args"]["source_file"]).is_file())
        self.assertNotIn("report.pdf",result["result"]["html_imports"])
        self.assertNotEqual(result["result"]["status"],"PERSISTED_REMOTE_VERIFIED")


if __name__=="__main__":
    unittest.main()
