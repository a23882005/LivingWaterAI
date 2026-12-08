"""06 first-round audit via original Work and SQLite, backed by isolated fixture bytes."""
import argparse
import importlib.util
import json
import sqlite3
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--entries", required=True, type=Path)
parser.add_argument("--family", required=True, type=Path)
parser.add_argument("--lease", required=True, type=Path)
opts = parser.parse_args()
sys.path[:0] = [str(opts.entries), str(opts.lease)]
from arthur_menu_entry import ArthurWork
from joseph_menu_entry import JosephWork
from lilian_menu_entry import LilianWork
from mou_menu_entry import MOUWork
from family_conversation_lease import RECEIPT_HEADER


def module(name):
    spec = importlib.util.spec_from_file_location(name, opts.family / "W8" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


handoff = module("funding_handoff")
drive = module("on_demand_drive_io")
members = [(ArthurWork, "Arthur"), (JosephWork, "Joseph"), (MOUWork, "mou"), (LilianWork, "Lilian")]
date = "2026-12-08T02:00:00Z"
fixture_ddl = """
CREATE TABLE family_member_identity (client_id TEXT PRIMARY KEY,family_alias TEXT NOT NULL);
CREATE TABLE cash_account_scope (client_id TEXT,account_key TEXT,currency_code TEXT,
    PRIMARY KEY(client_id,account_key,currency_code),
    FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id));
CREATE TABLE funding_source (client_id TEXT,source_id TEXT,source_kind TEXT,source_state TEXT,
    account_key TEXT,currency_code TEXT,amount_minor INTEGER,source_reference TEXT,as_of_utc TEXT,
    evidence_state TEXT,created_at_utc TEXT,PRIMARY KEY(client_id,source_id),
    FOREIGN KEY(client_id,account_key,currency_code) REFERENCES cash_account_scope(client_id,account_key,currency_code));
CREATE TABLE cash_balance_snapshot (client_id TEXT,account_key TEXT,currency_code TEXT,
    normalized_settled_minor INTEGER,source_reference TEXT,data_state TEXT);
"""


def audit(cls, alias, n, d):
    client = "fam_" + f"{n:032x}"
    file_id = f"synthetic-06-ledger-{n}"
    lease = cls.household + "20000101000000"
    files = SimpleNamespace(client_id=client, ledger_id=file_id,
                            writeback_document_id=f"synthetic-writer-{n}")
    work = cls(6, latest_receipt=f"{RECEIPT_HEADER}\n{lease}",
               github_login={"encoding":"utf-8","sha":"isolation","content":f"Key {lease}\nStatus 登入\n"}, files=files)
    live = d / "fixture.db"
    with sqlite3.connect(live) as db:
        db.executescript(fixture_ddl)
        db.execute("INSERT INTO family_member_identity VALUES(?,?)",(client,alias))
        db.executemany("INSERT INTO cash_account_scope VALUES(?,?,?)",
                       [(client,"TW","TWD"),(client,"US","USD")])
        db.execute("INSERT INTO cash_balance_snapshot VALUES(?,?,?,?,?,?)",
                   (client,"TW","TWD",5_000_000,"settled:balance","VERIFIED"))
    original = live.read_bytes()
    raw = original
    calls = {"read": 0, "quote": 0, "remote_writes": 0, "03_select": 0}
    evidence = {}
    step = 0

    def fetch(f):
        assert f == file_id
        calls["read"] += 1
        return {"id": f, "bytes": raw}

    def price(*_args):
        calls["quote"] += 1
        raise AssertionError("06 fetched a quote")

    def invoke(payload=None):
        nonlocal step
        step += 1
        try:
            v = work.run(work_dir=d / f"round-{step}", load_runtime=lambda n: opts.family if n == 6 else None,
                         fetch_drive=fetch, public_search=price, payload=payload)
        except (ValueError, sqlite3.Error, RuntimeError) as exc:
            return {"status":"ERROR","error":f"{type(exc).__name__}:{exc}"}
        return v

    def payload(req="request-1",sid="source-1",ref="bank:event-1",amount="30000",
                currency="TWD",account="TW", **record_options):
        return {"request_id":req, "owner_confirmed":True,
                "record":{"source_id":sid, "source_reference":ref, "account_key":account,
                          "currency":currency, "amount":amount, "as_of_utc":date, **record_options}}

    def read_candidate(v):
        if "result" not in v or "writeback_plan" not in v["result"]:
            return None
        return Path(v["result"]["writeback_plan"]["candidate"]["path"])

    def check_state(path):
        with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True) as db:
            return {
                "cash_minor":db.execute("SELECT SUM(normalized_settled_minor) FROM cash_balance_snapshot").fetchone()[0],
                "planned":db.execute("SELECT source_id,source_reference,amount_minor,currency_code FROM funding_source WHERE source_state='PLANNED' ORDER BY source_id").fetchall(),
                "rows":db.execute("SELECT COUNT(*) FROM funding_source").fetchone()[0],
            }

    blank = invoke()
    evidence["C_blank"] = {"status":blank["status"],"reads":calls["read"],"quotes":calls["quote"],
                            "text":blank.get("text")}
    insufficient = invoke({"record":{"amount":"30000"}})
    evidence["C_unconfirmed"] = insufficient
    first = invoke(payload())
    first_path = read_candidate(first)
    assert first_path is not None, first
    evidence["A_30000"] = {"envelope":first["status"],"db":check_state(first_path),
                            "business":first["result"]["business_result"]}
    writer = drive.OnDemandWriteback(drive.Binding(cls.user_id,client,file_id,alias),work.require_login)

    class NextMenu:
        def select(self, n):
            assert n == 3
            calls["03_select"] += 1
            return {"status":"BOUNDARY_STUB","menu":n}

    remote_readback = d / "fresh-fixture-readback.db"
    remote_readback.write_bytes(first_path.read_bytes())
    opened = handoff.start_target_after_funding(writer,first,remote_readback,file_id,account_key="TW",
                                               build_target_menu=lambda db: NextMenu())
    assert opened["funding"]["amount_minor"] == 3_000_000 and opened["funding"]["currency"] == "TWD"
    evidence["A_handoff"] = {"state":opened["status"],"funding":opened["funding"],"next":opened["target_menu"]}
    docs_receipt = work.writeback(first, opts.family / "W8" / "on_demand_drive_io.py")
    evidence["A_writer_verified"] = {
        "checks": len(docs_receipt.checks),
        "receipt": first["result"].get("receipt_key"),
    }
    raw = first_path.read_bytes()  # The isolated connector reads the simulated saved candidate.
    exact = invoke(payload())
    p = read_candidate(exact)
    evidence["B_exact_retry"] = {"out":exact.get("error",exact["status"]),"db":check_state(p) if p else None,
                                 "result":exact.get("result")}
    altered = invoke(payload(sid="source-accidentally-regenerated"))
    p = read_candidate(altered)
    evidence["B_same_request_new_id"] = {"out":altered.get("error",altered["status"]),"db":check_state(p) if p else None,
                                          "result":altered.get("result")}
    collision = invoke(payload(amount="30001"))
    evidence["B_changed_same_request"] = collision
    legacy = d / "legacy.db"
    legacy.write_bytes(raw)
    with sqlite3.connect(legacy) as db:
        db.execute("DROP TABLE IF EXISTS _family_io_receipts")
    saved = raw
    raw = legacy.read_bytes()
    evidence["B_legacy_receipt"] = invoke(payload(req="legacy-retry",sid="new-id-on-legacy"))
    raw = saved
    new = invoke(payload(req="request-2",sid="source-2",ref="bank:event-2"))
    p = read_candidate(new)
    evidence["B_new_round"] = {"out":new.get("error",new["status"]),"db":check_state(p) if p else None}

    raw = original
    posted = d / "posted.db"
    posted.write_bytes(raw)
    with sqlite3.connect(posted) as db:
        db.execute("UPDATE cash_balance_snapshot SET source_reference=? WHERE account_key='TW'",("bank:event-1",))
        db.execute("INSERT INTO funding_source VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (client,"posted-event","SETTLED_CASH","SETTLED","TW","TWD",3_000_000,"bank:event-1",date,"VERIFIED",date))
    raw = posted.read_bytes()
    received = invoke(payload(already_posted=True))
    p = read_candidate(received)
    evidence["A_settled_already"] = {"out":received.get("error",received["status"]),"db":check_state(p) if p else None,
                                      "result":received.get("result")}
    evidence["A_settled_snapshot_only"] = invoke(payload())
    snap = d / "settled-only.db"
    snap.write_bytes(raw)
    with sqlite3.connect(snap) as db:
        db.execute("DELETE FROM funding_source")
    raw = snap.read_bytes()
    evidence["A_settled_snapshot_only"] = invoke(payload())
    raw = original
    zero = invoke(payload(amount="0"))
    p = read_candidate(zero)
    evidence["B_zero"] = {"out":zero.get("error",zero["status"]),"db":check_state(p) if p else None,
                           "result":zero.get("result")}
    missing = payload()
    missing["record"].pop("amount")
    evidence["B_missing"] = invoke(missing)
    evidence["B_wrong_currency"] = invoke(payload(currency="USD",account="TW"))
    usd = invoke(payload(currency="USD",account="US"))
    p = read_candidate(usd)
    evidence["B_us_currency"] = {"out":usd.get("error", usd["status"]),"db":check_state(p) if p else None}
    evidence["isolation"] = {**calls,"fixture_unchanged":sha256(live.read_bytes()).hexdigest()==sha256(original).hexdigest()}
    return evidence


with TemporaryDirectory(prefix="menu06-isolated-") as t:
    base = Path(t)
    result = {}
    for i,(cls,alias) in enumerate(members,1):
        p = base / cls.household
        p.mkdir()
        result[cls.household] = audit(cls,alias,i,p)
    print(json.dumps(result,ensure_ascii=False,indent=2))
