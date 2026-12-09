"""Exercise Menu 06 using the original household Work entries and synthetic SQLite only."""

import argparse
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace


CUTOFF = "2026-12-08T02:00:00Z"
BEFORE = "2026-12-08T01:59:59Z"
AFTER = "2026-12-08T02:00:01Z"
FUTURE = "2027-01-01T00:00:00Z"
REFERENCE = "synthetic:funding:cutoff"

DDL = """
CREATE TABLE family_member_identity (client_id TEXT PRIMARY KEY, family_alias TEXT NOT NULL);
CREATE TABLE cash_account_scope (client_id TEXT, account_key TEXT, currency_code TEXT,
    PRIMARY KEY(client_id, account_key, currency_code),
    FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id));
CREATE TABLE funding_source (client_id TEXT, source_id TEXT, source_kind TEXT, source_state TEXT,
    account_key TEXT, currency_code TEXT, amount_minor INTEGER, source_reference TEXT, as_of_utc TEXT,
    evidence_state TEXT, created_at_utc TEXT, PRIMARY KEY(client_id, source_id),
    FOREIGN KEY(client_id, account_key, currency_code) REFERENCES cash_account_scope(client_id, account_key, currency_code));
CREATE TABLE cash_balance_snapshot (client_id TEXT, account_key TEXT, currency_code TEXT,
    normalized_settled_minor INTEGER, source_reference TEXT, data_state TEXT, as_of_utc TEXT);
"""


def load_module(family, name):
    spec = importlib.util.spec_from_file_location(name, family / "W8" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def snapshot(path):
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        ledger = db.execute("SELECT * FROM cash_balance_snapshot ORDER BY rowid").fetchall()
        funding = db.execute("""SELECT source_id, account_key, currency_code, amount_minor, source_state, as_of_utc
                                FROM funding_source ORDER BY source_id""").fetchall()
    return ledger, funding


def check_case(cls, alias, idx, directory, family, receipt_header, writer_module, handoff, rows, explicit, should_post):
    client = "fam_" + f"{idx:032x}"
    file_id = f"synthetic-cutoff-{idx}"
    lease = cls.household + "20000101000000"
    work = cls(6, latest_receipt=f"{receipt_header}\n{lease}",
               github_login={"encoding": "utf-8", "sha": "isolation", "content": f"Key {lease}\nStatus 登入\n"},
               files=SimpleNamespace(client_id=client, ledger_id=file_id,
                                     writeback_document_id=f"synthetic-cutoff-writer-{idx}"))
    live = directory / "fixture.db"
    with sqlite3.connect(live) as db:
        db.executescript(DDL)
        db.execute("INSERT INTO family_member_identity VALUES (?,?)", (client, alias))
        db.executemany("INSERT INTO cash_account_scope VALUES (?,?,?)",
                       [(client, "TW", "TWD"), (client, "OTHER", "TWD"), (client, "TW", "USD")])
        db.executemany("INSERT INTO cash_balance_snapshot VALUES (?,?,?,?,?,?,?)", [
            (client, account, ccy, amount, ref, status, stamp)
            for account, ccy, amount, ref, status, stamp in rows
        ])

    original = live.read_bytes()
    ledger_before, _ = snapshot(live)
    payload = {"request_id": "same-request", "owner_confirmed": True,
               "record": {"source_id": "planned", "source_reference": REFERENCE,
                          "account_key": "TW", "currency": "TWD", "amount": "30000",
                          "as_of_utc": CUTOFF, "already_posted": explicit}}

    def invoke(data, label, request=payload):
        def fetch(key):
            assert key == file_id
            return {"id": file_id, "bytes": data}

        def price(*_args):
            raise AssertionError("unexpected quote")

        return work.run(work_dir=directory / label, load_runtime=lambda number: family if number == 6 else None,
                        fetch_drive=fetch, public_search=price, payload=request)

    first = invoke(original, "first")
    result = first["result"]
    status = result["business_result"]["status"]
    expected = "FUNDING_ALREADY_POSTED" if should_post else "STORED"
    evidence = {"expected": expected, "got": status, "pass": status == expected}
    if status == "FUNDING_ALREADY_POSTED":
        assert "writeback_plan" not in result
        assert snapshot(live)[1] == []
        evidence["funding_rows"] = 0
        evidence["handoff"] = False
    elif status == "STORED":
        assert first["status"] == "DB_WRITEBACK_REQUIRED"
        candidate = Path(result["writeback_plan"]["candidate"]["path"])
        ledger_after, funding = snapshot(candidate)
        assert ledger_after == ledger_before
        assert funding == [("planned", "TW", "TWD", 3_000_000, "PLANNED", CUTOFF)]
        receipt = result["receipt_key"]
        native_writer = work.writeback(first, family / "W8" / "on_demand_drive_io.py")
        assert len(native_writer.checks) > 1
        fresh = directory / "readback.db"
        fresh.write_bytes(candidate.read_bytes())

        class TargetMenu:
            def select(self, number):
                assert number == 3
                return {"status": "SYNTHETIC_03_BOUNDARY", "menu": number}

        writer = writer_module.OnDemandWriteback(
            writer_module.Binding(cls.user_id, client, file_id, alias), work.require_login)
        next_step = handoff.start_target_after_funding(
            writer, first, fresh, file_id, account_key="TW", build_target_menu=lambda _: TargetMenu())
        assert next_step["status"] == "FUNDING_SAVED_TARGET_OPENED"
        assert next_step["funding"]["amount_minor"] == 3_000_000
        assert next_step["target_menu"]["menu"] == 3
        resent = {**payload, "record": {**payload["record"], "source_id": "regenerated"}}
        replay = invoke(fresh.read_bytes(), "same-request", resent)["result"]
        assert replay["status"] == "FUNDING_ALREADY_RECORDED"
        assert replay["receipt_key"] == receipt
        assert "writeback_plan" not in replay
        assert snapshot(fresh)[1] == funding
        evidence.update(funding_rows=len(funding), currency="TWD", amount_minor=funding[0][3],
                        receipt=replay["status"], same_receipt=True, handoff=True)
    else:
        raise AssertionError(status)
    assert live.read_bytes() == original
    return evidence


def cash(stamp, account="TW", ccy="TWD", ref=REFERENCE, status="VERIFIED"):
    return account, ccy, 5_000_000, ref, status, stamp


CASES = (
    ("before_cutoff", [cash(BEFORE)], False, True),
    ("at_cutoff", [cash(CUTOFF)], False, True),
    ("one_second_after", [cash(AFTER), cash(BEFORE, ref="unrelated")], False, False),
    ("only_future_match", [cash(FUTURE)], False, False),
    ("current_and_future", [cash(CUTOFF), cash(FUTURE)], False, True),
    ("different_account", [cash(BEFORE, account="OTHER"), cash(FUTURE)], False, False),
    ("different_currency", [cash(BEFORE, ccy="USD"), cash(FUTURE)], False, False),
    ("explicitly_confirmed", [cash(FUTURE)], True, True),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("entries", "family", "lease"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    parser.add_argument("--allow-old-failures", action="store_true")
    opts = parser.parse_args()
    sys.path[:0] = [str(opts.entries), str(opts.lease)]
    from arthur_menu_entry import ArthurWork
    from family_conversation_lease import RECEIPT_HEADER
    from joseph_menu_entry import JosephWork
    from lilian_menu_entry import LilianWork
    from mou_menu_entry import MOUWork

    handoff = load_module(opts.family, "funding_handoff")
    writer_module = load_module(opts.family, "on_demand_drive_io")
    members = [(ArthurWork, "Arthur"), (JosephWork, "Joseph"), (MOUWork, "mou"), (LilianWork, "Lilian")]
    result = {}
    with TemporaryDirectory(prefix="menu06-cutoff-") as temp:
        for idx, (cls, alias) in enumerate(members, 1):
            result[cls.household] = {}
            for name, rows, explicit, should_post in CASES:
                directory = Path(temp) / f"{idx}-{name}"
                directory.mkdir()
                result[cls.household][name] = check_case(
                    cls, alias, idx, directory, opts.family, RECEIPT_HEADER,
                    writer_module, handoff, rows, explicit, should_post)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not opts.allow_old_failures and not all(row["pass"] for cases in result.values() for row in cases.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
