"""Run the four original Work classes on temporary SQLite and simulated Docs/Drive."""
import argparse
import importlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

MEMBERS = ["Arthur", "Joseph", "MOU", "Lilian"]


def seed(path, client, alias):
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE family_member_identity(client_id, family_alias);
            CREATE TABLE personal_profile_field_catalog(field_key PRIMARY KEY,value_type,allowed_values);
            INSERT INTO personal_profile_field_catalog VALUES('life_stage','ENUM',
                'PRECAREER|EARLY_CAREER|MID_CAREER|LATE_CAREER|PRE_RETIREMENT|RETIRED|OTHER');
            CREATE TABLE personal_profile_attribute(client_id,field_key,value_state,value_text,
                value_integer,value_real,value_boolean,value_date,source_kind,source_reference,
                recorded_at_utc,updated_at_utc,PRIMARY KEY(client_id,field_key));
            CREATE TABLE final_target_version(version_no);
            INSERT INTO final_target_version VALUES (7);
            CREATE TABLE portfolio_event(event_id);
            INSERT INTO portfolio_event VALUES('original-event');
            CREATE TABLE funding_source(amount);
            INSERT INTO funding_source VALUES(2200);
            CREATE TABLE portfolio_instrument(shares);
            INSERT INTO portfolio_instrument VALUES(100);
        """)
        db.execute("INSERT INTO family_member_identity VALUES(?,?)", (client,alias))


def doc(document, line, revision):
    return {"documentId": document, "revisionId": revision, "tabs": [{"tabId": "t",
            "body": {"content": [{"paragraph": {"elements": [{"textRun": {"content": line + "\n"}}]}}]}}]}


def exercise(member, root, runtime, lease):
    entry = importlib.import_module(member.lower() + "_menu_entry")
    cls = getattr(entry, member + "Work")
    client = "fam_" + str(MEMBERS.index(member) + 1) * 32
    ledger = root / (member + ".sqlite")
    seed(ledger, client, "mou" if member == "MOU" else member)
    files = SimpleNamespace(client_id=client,ledger_id="isolated_" + member,
                            writeback_document_id="doc_" + member)
    key = member + "20001208110000"
    work = cls(10, latest_receipt=lease.RECEIPT_HEADER + "\n" + key,
               github_login={"encoding":"utf-8","sha":"isolation","content":f"Key {key}\nStatus 登入\n"},
               files=files)
    menu = entry.interface("Menu", "")["items"]
    assert len(menu) == 15 and menu[9]["label"] == "人生階段更新" and menu[9]["icon"] == "🌿"
    def run(payload):
        def fetch(file_id):
            assert file_id == files.ledger_id
            return {"id":file_id,"bytes":ledger.read_bytes()}
        return work.run(work_dir=root / "work", load_runtime=lambda number: runtime,
                        fetch_drive=fetch, payload=payload)
    def request(record, confirm=False):
        return run({"request_id":"isolated", "record":record, "owner_confirmed":confirm})
    before = ledger.read_bytes()
    assert run({})["text"] == "你現在進入了哪個人生階段？"
    assert request({"field_key":"investment_goal","value":"demo"},True)["status"] == "STAGE_ONLY"
    assert before == ledger.read_bytes()
    evidence = []
    for answer, code in [("求學","PRECAREER"),("從求學轉為就業","EARLY_CAREER"),("我已退休","RETIRED")]:
        assert request({"value":answer})["status"] == "CONFIRM_STAGE"
        pending = request({"value":answer},True)
        assert pending["status"] == "DB_WRITEBACK_REQUIRED"
        coordinator = work.writeback(pending,runtime / "W8/on_demand_drive_io.py")
        acquire = coordinator.acquire_args(doc(files.writeback_document_id,coordinator.free,"1"))
        held = acquire["requests"][0]["replaceAllText"]["replaceText"]
        locked = doc(files.writeback_document_id,held,"2")
        backup = root / "backup.db"
        shutil.copyfile(ledger,backup)
        candidate = coordinator.plan["candidate"]["path"]
        ready = coordinator.authorize(locked,ledger,backup,"backup",candidate_file_uri=candidate,
                                      local_upload_supported=True)
        assert ready["status"] == "READY_NOT_PERSISTED"
        try:
            early = coordinator.verify(locked,ledger,files.ledger_id)
        except RuntimeError:
            pass
        else:
            assert early["status"] != "PERSISTED_REMOTE_VERIFIED" and "已更新" not in early.get("text","")
        shutil.copyfile(candidate,ledger)
        verified = coordinator.verify(locked,ledger,files.ledger_id)
        assert verified["status"] == "PERSISTED_REMOTE_VERIFIED"
        expected_text = {"PRECAREER": "首次登記：就業前", "EARLY_CAREER": "人生階段已更新：就業前 → 職涯初期",
                         "RETIRED": "人生階段已更新：職涯初期 → 已退休"}
        assert verified["text"] == expected_text[code]
        assert coordinator.release_args(locked)["requests"][0]["replaceAllText"]["replaceText"] == coordinator.free
        assert request({"value":answer},True)["status"] == "UNCHANGED"
        with sqlite3.connect(ledger) as db:
            assert db.execute("SELECT client_id,field_key,value_text FROM personal_profile_attribute").fetchall() == [(client,"life_stage",code)]
            for table,expected in [("final_target_version",7),("portfolio_event","original-event"),
                                   ("funding_source",2200),("portfolio_instrument",100)]:
                assert db.execute("SELECT * FROM " + table).fetchall() == [(expected,)]
        evidence.append({"code":code, "status":verified["status"], "text":verified.get("text")})
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("baseline_family", type=Path)
    parser.add_argument("lease_dir", type=Path)
    args = parser.parse_args()
    sys.path[:0] = [str((args.release / "entries").resolve()),str(args.lease_dir.resolve())]
    import family_conversation_lease as lease
    with TemporaryDirectory() as work:
        root = Path(work)
        runtime = root / "Family"
        shutil.copytree(args.baseline_family, runtime)
        shutil.copytree(args.release / "runtime/core/系統工程/Family", runtime, dirs_exist_ok=True)
        result = {}
        for member in MEMBERS:
            folder = root / member
            folder.mkdir()
            existing = {p:p.read_bytes() for p in root.glob("*/*.sqlite")}
            result[member] = exercise(member, folder, runtime, lease)
            assert all(p.read_bytes() == data for p,data in existing.items())
        print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
