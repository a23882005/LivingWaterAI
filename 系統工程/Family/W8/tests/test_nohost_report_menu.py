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
W6=load(W8/"w6_member_render.py","w6_report_block_test")
W6_FIXTURE=load(HERE/"test_on_demand_w6.py","w6_report_fixture")
DELIVERY = load(W8/"on_demand_report_delivery.py", "w8_report_delivery")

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
                        self_test.assertEqual(src["review_summary_status"],"UNAVAILABLE")
                        self_test.assertNotIn("latest_review_summary",src)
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
        self_test = self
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

    def current_report_with_reviews(self, adopted):
        self.create_reviews()
        with sqlite3.connect(self.db) as db:
            db.executescript("""
                DROP TABLE final_target_version;
                CREATE TABLE final_target_version(
                    target_key TEXT, version_no INT, lifecycle_state TEXT,
                    completeness_state TEXT, previous_version_no INT);
                INSERT INTO final_target_version VALUES ('LONG_TERM', 5, 'CONFIRMED', 'COMPLETE', 4);
                DROP TABLE final_target_allocation;
                CREATE TABLE final_target_allocation(
                    target_key TEXT, version_no INT, instrument_key TEXT,
                    weight_units INT, allocation_state TEXT);
                INSERT INTO final_target_allocation VALUES ('LONG_TERM', 5, 'VT', 1000000, 'ACCEPTED');
                DROP TABLE portfolio_instrument;
                CREATE TABLE portfolio_instrument(instrument_key TEXT, ticker TEXT, instrument_label TEXT);
                INSERT INTO portfolio_instrument VALUES ('VT', 'VT', 'VT');
                DROP TABLE portfolio_account;
                CREATE TABLE portfolio_account(account_key TEXT);
                INSERT INTO portfolio_account VALUES ('IB');
                DROP TABLE portfolio_position;
                CREATE TABLE portfolio_position(account_key TEXT, instrument_key TEXT, as_of_utc TEXT, quantity_decimal TEXT);
                INSERT INTO portfolio_position VALUES ('IB', 'VT', '2026-11-30T02:00:00Z', '1');
            """)
            # A suggestion is extra data; adoption is proved by its own receipt.
            record = json.loads(db.execute("SELECT record_json FROM holdings_review_record WHERE review_id='new'").fetchone()[0])
            record["suggestion"] = {"weight_units": {"VT": 1}, "adoption_status": "ADOPTED"}
            db.execute("UPDATE holdings_review_record SET record_json=? WHERE review_id='new'", (json.dumps(record),))
            if adopted:
                for version in (6, 7):
                    db.execute("INSERT INTO final_target_version VALUES ('LONG_TERM', ?, 'CONFIRMED', 'COMPLETE', ?)",
                               (version,version-1))
                    db.execute("INSERT INTO final_target_allocation VALUES ('LONG_TERM', ?, 'VT', 1000000, 'ACCEPTED')",
                               (version,))
                db.execute("CREATE TABLE holdings_review_adoption (client_id TEXT, review_id TEXT, receipt_json TEXT)")
                receipt = {"binding": {"review_id": "new"}, "file_id": "unit_approved_id",
                           "target_key": "LONG_TERM", "adoption_status": "ADOPTED", "version": 6,
                           "previous_version": 5, "adopted_weight_units": {"VT": 1000000}}
                db.execute("INSERT INTO holdings_review_adoption VALUES (?,?,?)", (CLIENT,"new",json.dumps(receipt)))
        original = self.db.read_bytes()
        self.sha = hashlib.sha256(original).hexdigest()
        rendered = []

        def produce(source, payload):
            _, market, engine = W6_FIXTURE.fixture.baseline()
            for item in (market,engine):
                item["source_db_sha256"] = self.sha
            market.update(market_as_of="2026-11-30T06:00:00Z", included_cash_accounts=[])
            engine["evaluation_at"] = "2026-11-30T07:00:00Z"
            engine["approved_w6_section_content"] = {
                k: [{"heading": "合成測試", "body": "測試章節", "source_reference": "unit"}]
                for k in W6.CONTENTS.values()
            }
            engine["approved_report_radar"] = {
                "source_reference": "unit", "data_provenance": "SOURCE_BACKED",
                "views": {k: {"levels": [1,2,3,4,5,6]} for k in (
                    "current_defense","current_attack","target_defense","target_attack")},
            }
            return {"market":market, "engine":engine}

        def render(current):
            overview = "".join(W6._build_blocks(current)[1]["parts"])
            rendered.append((current,overview))
            return W6_FIXTURE.output(current, artifacts={"report.pdf": b"%PDF-1.4 test",
                                                        "index.html": overview.encode()})

        menu = self.menu(trusted_w6_current_input_producer=produce, approved_w6_renderer=render,
                         report_staging_dir=self.temp.name)
        self.assertEqual(menu.select(14)["status"],"LOGIN_REQUIRED")
        outcome = menu.login("testpass")
        self.assertEqual(outcome["status"],"REPORT_UPLOAD_REQUIRED")
        self.assertEqual(self.db.read_bytes(),original)
        self.assertEqual(len(rendered),1)
        current, overview = rendered[0]
        return current, overview, outcome["result"]

    def test_t34_uses_formal_target_and_states_suggestion_not_adopted(self):
        data, html, _ = self.current_report_with_reviews(adopted=False)
        self.assertEqual(data["target_version"],5)
        self.assertEqual(data["target"][0]["權重"],"1")
        summary=data["latest_review_summary"]
        self.assertEqual(summary["adoption_status"],"NOT_ADOPTED")
        self.assertNotIn("suggestion",summary)
        self.assertIn("LONG_TERM｜帳本第 5 版",html)
        self.assertIn("2026-11-29，台灣時間",html)
        self.assertIn("未採用",html)

    def test_t35_displays_original_adopted_and_report_target_versions(self):
        data, html, _ = self.current_report_with_reviews(adopted=True)
        self.assertEqual(data["target_version"],7)
        summary=data["latest_review_summary"]
        self.assertEqual(summary["original_target"]["version"],5)
        self.assertEqual(summary["adopted_target_version"],6)
        self.assertEqual(summary["adoption_status"],"ADOPTED")
        self.assertIn("LONG_TERM｜帳本第 7 版",html)
        self.assertIn("當輪目標依據為帳本第 5 版｜已採用，寫入帳本第 6 版",html)

    def test_t36_pending_delivery_preserves_review_and_archived_report(self):
        _, _, plan = self.current_report_with_reviews(adopted=True)
        prior_store = OldReportStore()
        prior_files = dict(prior_store.contents)
        original_db = self.db.read_bytes()
        receipts = [
            {"success": True, "id": f"artifact-{i}", "file_name": row["name"],
             "parent_id": plan["receipt"]["folder_id"]}
            for i, row in enumerate(plan["uploads"])
        ]
        readbacks = {
            proof["id"]: Path(row["path"]).read_bytes()
            for proof, row in zip(receipts, plan["uploads"], strict=True)
        }
        first_id = receipts[0]["id"]
        manifest = DELIVERY.prepare_verified_manifest(plan, receipts, readbacks)
        receipt = {"success": True, "id": "new-manifest", "file_name": manifest["manifest_filename"],
                   "parent_id": manifest["folder_id"]}
        cases = (
            ("artifact-upload", lambda: DELIVERY.prepare_verified_manifest(
                plan, receipts[1:], readbacks), ValueError, "REPORT_UPLOAD_RECEIPTS_INCOMPLETE"),
            ("artifact-readback", lambda: DELIVERY.prepare_verified_manifest(
                plan, receipts, {**readbacks, first_id: None}), RuntimeError,
             "REPORT_REMOTE_ARTIFACT_READBACK_FAILED"),
            ("manifest-upload", lambda: DELIVERY.verify_published_manifest(
                manifest, {"success": False}, None), PermissionError,
             "REPORT_MANIFEST_REMOTE_RECEIPT_MISMATCH"),
            ("manifest-readback", lambda: DELIVERY.verify_published_manifest(
                manifest, receipt, b"{}"), RuntimeError, "REPORT_MANIFEST_REMOTE_READBACK_FAILED"),
        )
        menu = self.menu(report_store=prior_store)
        for name, attempt, error, expected in cases:
            with self.subTest(failed_stage=name):
                with self.assertRaisesRegex(error, expected):
                    attempt()
                self.assertEqual(plan["status"], "STAGED_NOT_PERSISTED")
                self.assertEqual(manifest["status"], "ARTIFACTS_REMOTE_VERIFIED__MANIFEST_PENDING")
                previous = menu.select(13, payload={"date": "2026-11-20"})
                self.assertEqual(previous["result"], prior_store.report)
                self.assertEqual(prior_store.contents, prior_files)
                self.assertEqual(self.db.read_bytes(), original_db)
                review = previous["latest_review_summary"]
                self.assertEqual(review["review_id"], "new")
                self.assertEqual(review["original_target"]["version"], 5)
                self.assertEqual(review["adopted_target_version"], 6)

        publication = DELIVERY.verify_published_manifest(
            manifest, receipt, manifest["manifest_bytes"])
        self.assertEqual(publication["status"], "PERSISTED_REMOTE_VERIFIED")
        self.assertEqual(publication["manifest_file_id"], receipt["id"])


if __name__=="__main__":
    unittest.main()
