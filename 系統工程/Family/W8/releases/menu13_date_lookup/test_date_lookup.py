"""Verify the Menu 13 date optimization against both supported manifest formats."""
from datetime import datetime
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import unittest


WORK = Path(__file__).resolve().parent
LOOKUP = Path("standalone13/系統工程/Family/W8/menu13_report_lookup.py")
DAY = "2026-12-06"
CLIENT = "fam_" + "a" * 32
FOLDER = "fixture_report_folder"
MODERN_CONTENT = {
    "report.pdf": b"%PDF-1.4\nFixture",
    "index.html": b"<html>Fixture report</html>",
    "report.html": b"<html>Fixture body</html>",
    "report.zip": b"Fixture report ZIP",
    "report_data.xlsx": b"Fixture workbook",
    "report_chapters.zip": b"Fixture chapters ZIP",
}
LEGACY_CONTENT = {
    ".pdf": MODERN_CONTENT["report.pdf"],
    ".html": MODERN_CONTENT["index.html"],
    "_report.html": MODERN_CONTENT["report.html"],
    ".zip": MODERN_CONTENT["report.zip"],
}


def load_lookup():
    path = WORK / LOOKUP
    spec = spec_from_file_location("menu13_date_lookup", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LOOKUP_MODULE = load_lookup()


def file_metadata(ident, name):
    return {"id": ident, "name": name, "parent_ids": [FOLDER], "shared": False, "trashed": False}


def build_fixture(account):
    fixture = {"folder": [], "details": {}, "manifest": {}, "artifacts": {}}
    report_times = [
        "2026-12-01T11:00:00+08:00", "2026-12-02T11:00:00+08:00",
        "2026-12-03T11:00:00+08:00", "2026-12-04T11:00:00+08:00",
        "2026-12-05T15:59:59+00:00", "2026-12-05T16:00:00+00:00",
        "2026-12-06T07:30:00+08:00", "2026-12-06T07:30:00+08:00",
        "2026-12-07T11:00:00+08:00", "2026-12-08T11:00:00+08:00",
    ]
    for number, iso in enumerate(report_times):
        when = datetime.fromisoformat(iso)
        manifest_id = f"manifest_{number}"
        legacy = number in {5, 6}
        sequence = 2 if number == 6 else 1
        if legacy:
            stem = LOOKUP_MODULE.archive.report_basename(when, LOOKUP_MODULE.archive.PROJECT_REPORT_NAMES[account])
            if sequence > 1:
                stem += f"_{sequence:02}"
            contents = LEGACY_CONTENT
            schema = "Family.ReportArchive.v1"
        else:
            stem = LOOKUP_MODULE.delivery.ALIASES[account] + "_配置報告_" + when.astimezone(LOOKUP_MODULE.delivery.TAIPEI).strftime("%Y%m%d_%H%M%S_TW")
            contents = {LOOKUP_MODULE.delivery.ARTIFACT_SUFFIX[kind]: raw for kind, raw in MODERN_CONTENT.items()}
            schema = "Family.W8.ReportArchive.v1"
        files = []
        for index, (suffix, raw) in enumerate(contents.items()):
            ident = f"artifact_{number}_{index}"
            name = stem + suffix
            files.append({"id": ident, "name": name, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)})
            fixture["details"][ident] = file_metadata(ident, name)
            fixture["artifacts"][ident] = raw
        filename = stem + ".manifest.json"
        fixture["folder"].append({"id": manifest_id, "title": filename})
        fixture["details"][manifest_id] = file_metadata(manifest_id, filename)
        manifest = {"schema": schema, "state": "COMPLETE", "account": account, "client_id": CLIENT,
                    "folder_id": FOLDER, "run_id": f"run_{number}", "created_at": iso, "sequence": sequence,
                    "files": files}
        fixture["manifest"][manifest_id] = json.dumps(manifest, ensure_ascii=False).encode()
    return fixture


class ReadbackReplay:
    def __init__(self, revision, account, fixture):
        self.lookup = revision.report_lookup_stage
        self.account = account
        self.fixture = fixture
        self.operations = {}
        self.args = {"date": DAY, "account": account, "client_id": CLIENT, "folder_id": FOLDER,
                     "file_metadata": {}, "manifest_readbacks": {}, "attachment_readbacks": {}}

    def run(self, **update):
        self.args.update(update)
        destinations = {
            "READ_MANIFEST_METADATA": ("file_metadata", "details"),
            "READ_COMPLETION_MANIFESTS": ("manifest_readbacks", "manifest"),
            "READ_SELECTED_ATTACHMENT_METADATA": ("file_metadata", "details"),
            "READ_SELECTED_ATTACHMENTS": ("attachment_readbacks", "artifacts"),
        }
        for _ in range(6):
            result = self.lookup(**self.args)
            if result["status"] != "DRIVE_LOOKUP_REQUIRED":
                return result
            phase = result["phase"]
            if phase == "LIST_COMPLETION_MANIFESTS":
                self.args["folder_results"] = self.fixture["folder"]
                self.operations[phase] = self.operations.get(phase, 0) + 1
                continue
            destination, source = destinations[phase]
            ids = result["file_ids"]
            self.operations[phase] = self.operations.get(phase, 0) + len(ids)
            self.args[destination].update({ident: self.fixture[source][ident] for ident in ids})
        raise AssertionError("Readback did not terminate")


class DateLookupTests(unittest.TestCase):
    def test_dated_catalog_and_artifacts_for_four_households(self):
        for account in ("AR", "JO", "MOU", "LI"):
            with self.subTest(account=account):
                fixture = build_fixture(account)
                dated = ReadbackReplay(LOOKUP_MODULE, account, fixture)
                full = ReadbackReplay(LOOKUP_MODULE, account, fixture)
                dated_catalog = dated.run()
                full_catalog = full.run(date=None)
                self.assertEqual(dated_catalog["status"], "REPORT_SELECTION_REQUIRED")
                self.assertEqual(len(dated_catalog["choices"]), 3)
                self.assertEqual(len(full_catalog["choices"]), 10)
                self.assertEqual(
                    [row["created_at"] for row in dated_catalog["choices"]],
                    ["2026-12-06T07:30:00+08:00"] * 2 + ["2026-12-06T00:00:00+08:00"],
                )
                for phase in ("READ_MANIFEST_METADATA", "READ_COMPLETION_MANIFESTS"):
                    self.assertEqual(dated.operations[phase], 3)
                    self.assertEqual(full.operations[phase], 10)
                self.assertEqual(dated.operations["LIST_COMPLETION_MANIFESTS"], 1)
                self.assertEqual(full.operations["LIST_COMPLETION_MANIFESTS"], 1)
                for choice, count in ((1, 4), (2, 6), (3, 4)):
                    result = dated.run(selection=choice, catalog_sha256=dated_catalog["catalog_sha256"])
                    self.assertEqual(result["status"], "REPORT_LOOKUP_REMOTE_VERIFIED")
                    self.assertEqual(result["trade_authorization"], "NONE")
                    self.assertEqual(len(result["files"]), count)

    def test_undated_catalog_retains_all_history(self):
        replay = ReadbackReplay(LOOKUP_MODULE, "AR", build_fixture("AR"))
        self.assertEqual(len(replay.run(date=None)["choices"]), 10)
        self.assertEqual(replay.operations["READ_COMPLETION_MANIFESTS"], 10)

    def test_empty_date_needs_no_manifest_reads(self):
        new = ReadbackReplay(LOOKUP_MODULE, "AR", build_fixture("AR"))
        self.assertEqual(new.run(date="2026-11-30")["status"], "NO_COMPLETED_REPORTS")
        self.assertEqual(new.operations, {"LIST_COMPLETION_MANIFESTS": 1})

    def test_duplicate_folder_id_cannot_hide_on_another_day(self):
        fixture = build_fixture("AR")
        wrong_day_name = fixture["folder"][0]["title"]
        fixture["folder"].append({"id": "manifest_6", "title": wrong_day_name})
        with self.assertRaisesRegex(ValueError, "REPORT_LOOKUP_DUPLICATE_METADATA"):
            ReadbackReplay(LOOKUP_MODULE, "AR", fixture).run()

    def test_target_day_shared_folder_entry_rejected(self):
        fixture = build_fixture("AR")
        fixture["details"]["manifest_6"]["shared"] = True
        with self.assertRaisesRegex(PermissionError, "REPORT_LOOKUP_PRIVATE_PARENT_MISMATCH"):
            ReadbackReplay(LOOKUP_MODULE, "AR", fixture).run()

    def test_target_day_wrong_household_and_wrong_canonical_date_rejected(self):
        fixture = build_fixture("MOU")
        wrong_household = json.loads(fixture["manifest"]["manifest_7"])
        wrong_household["account"] = "JO"
        fixture["manifest"]["manifest_7"] = json.dumps(wrong_household).encode()
        wrong_day = json.loads(fixture["manifest"]["manifest_6"])
        wrong_day["created_at"] = "2026-12-05T00:00:00+08:00"
        fixture["manifest"]["manifest_6"] = json.dumps(wrong_day).encode()
        catalog = ReadbackReplay(LOOKUP_MODULE, "MOU", fixture).run()
        self.assertEqual(len(catalog["choices"]), 1)
        self.assertEqual({row["manifest_file_id"] for row in catalog["rejected_manifests"]},
                         {"manifest_6", "manifest_7"})

    def test_target_day_manifest_change_requires_reselection(self):
        fixture = build_fixture("AR")
        replay = ReadbackReplay(LOOKUP_MODULE, "AR", fixture)
        previous = replay.run()["catalog_sha256"]
        changed_manifest = json.loads(fixture["manifest"]["manifest_7"])
        changed_manifest["report_scope"] = "different fixture scope"
        replay.args["manifest_readbacks"]["manifest_7"] = json.dumps(changed_manifest).encode()
        with self.assertRaisesRegex(PermissionError, "REPORT_LOOKUP_CATALOG_CHANGED"):
            replay.run(selection=2, catalog_sha256=previous)

    def test_changed_attachment_rejected_for_both_formats(self):
        for choice, artifact_name, message in (
            (1, "artifact_6_0", "REPORT_MANIFEST_INVALID"),
            (2, "artifact_7_4", "REPORT_LOOKUP_ARTIFACT_READBACK_FAILED"),
        ):
            fixture = build_fixture("AR")
            fixture["artifacts"][artifact_name] = b"modified"
            replay = ReadbackReplay(LOOKUP_MODULE, "AR", fixture)
            catalog = replay.run()
            with self.assertRaisesRegex(RuntimeError, message):
                replay.run(selection=choice, catalog_sha256=catalog["catalog_sha256"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
