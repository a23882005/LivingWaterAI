"""W8 01/03/06/10/11 one-shot stage integration tests; all SQLite synthetic."""
import hashlib
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

FAMILY=Path(__file__).resolve().parents[2]
W8=FAMILY/"W8"
def load(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

MUT=load(W8/"on_demand_mutations.py","w8_stage_mutation_test")
MENU=load(FAMILY/"W7"/"family_menu.py","w8_stage_menu_test")
CLIENT="fam_"+"a"*32

class Auth:
    def require_login(self):return "JO"

def seed(path):
    with sqlite3.connect(path) as db:
        db.executescript("""
        CREATE TABLE family_member_identity(client_id TEXT, family_alias TEXT);
        CREATE TABLE portfolio_instrument(client_id TEXT,instrument_key TEXT);
        CREATE TABLE final_target_version(
          client_id TEXT,target_key TEXT,version_no INTEGER,previous_version_no INTEGER,
          lifecycle_state TEXT,completeness_state TEXT,origin_kind TEXT,
          origin_source_kind TEXT,origin_source_ref TEXT,created_at_utc TEXT,
          confirmed_by TEXT,confirmation_source_kind TEXT,
          confirmation_source_ref TEXT,confirmed_at_utc TEXT);
        CREATE TABLE final_target_allocation(
          client_id TEXT,target_key TEXT,version_no INTEGER,instrument_key TEXT,
          weight_units INTEGER,allocation_state TEXT,
          allocation_source_kind TEXT,allocation_source_ref TEXT,created_at_utc TEXT);
        """)
        db.execute("INSERT INTO family_member_identity VALUES(?,?)",(CLIENT,"Joseph"))
        db.execute("INSERT INTO portfolio_instrument VALUES(?,?)",(CLIENT,"VT"))

class MutationStageTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.source=root/"official_download.db"
        seed(self.source)
        self.original_sha=hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.stager=MUT.OnDemandMutationStager(
            auth=Auth(),login_account="JO",client_id=CLIENT,
            family_alias="Joseph",official_drive_file_id="synthetic_joseph_file",
            downloaded_db_path=self.source,verified_drive_sha256=self.original_sha,
            staging_dir=root)

    def payload(self, confirmed=True):
        return {
            "request_id":"case_1","owner_confirmed":confirmed,
            "record":{
                "confirmed":True,
                "source_reference":"OWNER_CONFIRM_20261027",
                "allocations":[{"instrument_key":"VT","weight":"1"}]
            }
        }

    def test_staged_target_is_not_officially_saved(self):
        p=self.stager.stage("adjust_target",self.payload())
        self.assertEqual(p["status"],"STAGED_NOT_PERSISTED")
        self.assertEqual(p["business_result"]["version"],1)
        self.assertEqual(p["writeback_plan"]["source"]["sha256"],self.original_sha)
        candidate=p["writeback_plan"]["candidate"]["path"]
        with sqlite3.connect(candidate) as db:
            v=db.execute("SELECT lifecycle_state FROM final_target_version").fetchone()
            self.assertEqual(v,("CONFIRMED",))
        with sqlite3.connect(self.source) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM final_target_version").fetchone(),(0,))
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(),self.original_sha)

    def test_no_owner_confirmation_means_no_staged_files(self):
        with self.assertRaisesRegex(ValueError,"OWNER_CONFIRMED_MUTATION_REQUIRED"):
            self.stager.stage("adjust_target",self.payload(confirmed=False))
        with sqlite3.connect(self.source) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM final_target_version").fetchone(),(0,))

    def test_foreign_family_denied(self):
        stager=MUT.OnDemandMutationStager(
            auth=Auth(),login_account="AR",client_id=CLIENT,
            family_alias="Arthur",official_drive_file_id="synthetic_other",
            downloaded_db_path=self.source,verified_drive_sha256=self.original_sha,
            staging_dir=self.temp.name)
        with self.assertRaisesRegex(PermissionError,"FAMILY_PROJECT_ACCOUNT_MISMATCH"):
            stager.stage("adjust_target",self.payload())

    def test_unknown_source_sha_refused(self):
        self.stager.source_sha="0"*64
        with self.assertRaisesRegex(RuntimeError,"OFFICIAL_DB_SOURCE_CHANGED"):
            self.stager.stage("adjust_target",self.payload())

    def test_existing_w7_menu_returns_writeback_required(self):
        handlers=MUT.mutation_handlers(self.stager)
        menu=MENU.FamilyMenu(Auth(),project_name="Joseph",login_account="JO",
                              handlers=handlers)
        result=menu.select(3,payload=self.payload())
        self.assertEqual(result["status"],"DB_WRITEBACK_REQUIRED")
        self.assertEqual(result["pending_operation"],"adjust_target")
        self.assertEqual(result["result"]["status"],"STAGED_NOT_PERSISTED")

    def test_all_five_mutation_routes_are_bound(self):
        self.assertEqual(set(MUT.mutation_handlers(self.stager)),set(MUT.OPERATIONS))

class LifeStageTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "original.db"
        seed(self.path)
        with sqlite3.connect(self.path) as db:
            db.executescript("""
                CREATE TABLE personal_profile_field_catalog(field_key PRIMARY KEY,value_type,allowed_values);
                INSERT INTO personal_profile_field_catalog VALUES
                  ('life_stage','ENUM','PRECAREER|EARLY_CAREER|MID_CAREER|LATE_CAREER|PRE_RETIREMENT|RETIRED|OTHER');
                CREATE TABLE personal_profile_attribute(client_id,field_key,value_state,value_text,
                    value_integer,value_real,value_boolean,value_date,source_kind,source_reference,
                    recorded_at_utc,updated_at_utc,PRIMARY KEY(client_id,field_key));
            """)
        self.bind()

    def bind(self):
        self.stager = MUT.OnDemandMutationStager(
            auth=Auth(),login_account="JO",client_id=CLIENT,family_alias="Joseph",
            official_drive_file_id="isolated_file",downloaded_db_path=self.path,
            verified_drive_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(),
            staging_dir=self.root)

    def stage(self, record, confirmed=False):
        return self.stager.stage("update_life_stage",
            {"request_id":"isolated","record":record,"owner_confirmed":confirmed})

    def test_clear_and_ambiguous_answers(self):
        for answer in ("從求學轉為就業", "我剛開始工作"):
            self.assertEqual(self.stage({"value":answer})["value"],"EARLY_CAREER")
        self.assertEqual(self.stage({"value":"就業"})["status"],"STAGE_REQUIRED")
        self.assertEqual(self.stage({"value":"從在職轉為退休"})["value"],"RETIRED")

    def test_source_changed_after_preview(self):
        self.stage({"value":"我已退休"})
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO portfolio_instrument VALUES(?,?)",(CLIENT,"DEMO"))
        with self.assertRaisesRegex(RuntimeError,"OFFICIAL_DB_SOURCE_CHANGED"):
            self.stage({"value":"我已退休"},True)

    def test_full_lifecycle(self):
        self.assertEqual(self.stage({})["status"], "STAGE_REQUIRED")
        self.assertEqual(self.stage({"field_key":"income","value":"1"}, True)["status"],"STAGE_ONLY")
        for value, expected in [("求學","首次登記：就業前"),("剛開始就業","就業前 → 職涯初期"),("我已退休","職涯初期 → 已退休")]:
            preview = self.stage({"value":value})
            self.assertEqual(preview["change"],expected)
            pending = self.stage({"value":value},True)
            self.assertEqual(pending["status"],"STAGED_NOT_PERSISTED")
            with self.assertRaises((ValueError, RuntimeError)):
                self.stager.verify_stage_readback(pending,self.path,"isolated_file")
            remote = self.root / "redownload.db"
            remote.write_bytes(Path(pending["writeback_plan"]["candidate"]["path"]).read_bytes())
            receipt = self.stager.verify_stage_readback(pending,remote,"isolated_file")
            self.assertEqual(receipt["text"],"人生階段已更新："+expected)
            self.path.write_bytes(remote.read_bytes())
            self.bind()
            self.assertEqual(self.stage({"value":value},True)["status"],"UNCHANGED")
        with sqlite3.connect(self.path) as db:
            rows=db.execute("SELECT client_id,field_key,value_text FROM personal_profile_attribute").fetchall()
            self.assertEqual(rows,[(CLIENT,"life_stage","RETIRED")])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM final_target_version").fetchone(),(0,))


if __name__ == "__main__":
    unittest.main()
