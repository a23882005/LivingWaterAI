"""Exercise the four original 06 Work entries with synthetic SQLite and a 03 boundary."""
import argparse
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

CUTOFF = "2026-12-08T02:00:00Z"
REFERENCE = "synthetic:funding:resume"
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


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path / "W8" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def rejects(call, issue):
    try:
        call()
    except (ValueError, RuntimeError, PermissionError) as error:
        assert str(error) == issue, (issue, error)
    else:
        raise AssertionError(issue)


def verify_household(cls, alias, idx, folder, family, receipt_header, io, handoff, old):
    client, file_id = "fam_" + f"{idx:032x}", f"synthetic-resume-{idx}"
    lease = cls.household + "20000101000000"
    binding = io.Binding(cls.user_id, client, file_id, alias)
    live = folder / "fixture.db"
    with sqlite3.connect(live) as db:
        db.executescript(DDL)
        db.execute("INSERT INTO family_member_identity VALUES (?,?)", (client, alias))
        db.executemany("INSERT INTO cash_account_scope VALUES (?,?,?)",
                       [(client, "TW", "TWD"), (client, "OTHER", "TWD"), (client, "TW", "USD")])
    raw_initial = live.read_bytes()

    payload = {"request_id": "same-request", "owner_confirmed": True,
               "record": {"source_id": "planned", "source_reference": REFERENCE,
                          "account_key": "TW", "currency": "TWD", "amount": "30000",
                          "as_of_utc": CUTOFF, "already_posted": False}}

    def run(label, raw, request):
        work = cls(6, latest_receipt=f"{receipt_header}\n{lease}",
                   github_login={"encoding": "utf-8", "sha": "isolation", "content": f"Key {lease}\nStatus 登入\n"},
                   files=SimpleNamespace(client_id=client, ledger_id=file_id,
                                         writeback_document_id=f"synthetic-writer-{idx}"))

        def fetch(key):
            assert key == file_id
            return {"id": file_id, "bytes": raw}

        def price(*_args):
            raise AssertionError("unexpected quote")

        return work.run(work_dir=folder / label, load_runtime=lambda number: family if number == 6 else None,
                        fetch_drive=fetch, public_search=price, payload=request), work

    first, work = run("first", raw_initial, payload)
    assert first["status"] == "DB_WRITEBACK_REQUIRED"
    staged = first["result"]
    assert len(work.writeback(first, family / "W8" / "on_demand_drive_io.py").checks) > 1
    receipt = staged["receipt_key"]
    fresh = folder / "readback.db"
    fresh.write_bytes(Path(staged["writeback_plan"]["candidate"]["path"]).read_bytes())
    saved = fresh.read_bytes()
    resent = {**payload, "record": {**payload["record"], "source_id": "different-local-id"}}
    retry, retry_work = run("retry", saved, resent)
    assert retry["status"] == "COMPLETED"
    assert retry["result"]["status"] == "FUNDING_ALREADY_RECORDED"
    assert retry["result"]["receipt_key"] == receipt
    assert "writeback_plan" not in retry["result"]

    writer = io.OnDemandWriteback(binding, retry_work.require_login)
    starts = []
    progress_by_key = {}

    class TargetMenu:
        def select(self, number):
            assert number == 3
            starts.append(number)
            return {"status": "SYNTHETIC_03_BOUNDARY", "step": "initial", "client_id": client}

    def build(path):
        assert path == fresh
        return TargetMenu()

    def find(round_identity):
        assert (round_identity["client_id"], round_identity["file_id"],
                round_identity["request_id"], round_identity["source_reference"],
                round_identity["account_key"], round_identity["currency"],
                round_identity["amount_minor"]) == (client, file_id, payload["request_id"],
                                                    REFERENCE, "TW", "TWD", 3_000_000)
        key = round_identity["handoff_key"]
        if key in progress_by_key:
            return {"handoff_key": key, "target_menu": progress_by_key[key]}
        return None

    if old:
        initial = handoff.start_target_after_funding(writer, first, fresh, file_id,
                                                      account_key="TW", build_target_menu=build)
        assert initial["target_menu"]["client_id"] == client
        rejects(lambda: handoff.start_target_after_funding(
            writer, retry, fresh, file_id, account_key="TW", build_target_menu=build),
            "FAMILY_HANDOFF_WRONG_OPERATION")
        return {"first_opened": True, "retry_reproduced": True}

    def call(response, *, lookup=find, path=fresh, remote_id=file_id, account="TW"):
        return handoff.start_target_after_funding(
            writer, response, path, remote_id, account_key=account,
            build_target_menu=build, find_target_progress=lookup)

    initial = call(first)
    assert initial["status"] == "FUNDING_SAVED_TARGET_OPENED"
    assert initial["target_menu"]["client_id"] == client
    assert initial["receipt_key"] == receipt and starts == [3]
    # Independent interrupted response: the saved bytes exist, but 03 has no progress.
    starts.clear()
    recovered = call(retry)
    assert recovered["status"] == "FUNDING_SAVED_TARGET_OPENED"
    assert recovered["handoff_key"] == initial["handoff_key"]
    assert recovered["receipt_key"] == receipt and starts == [3]
    progress_by_key[recovered["handoff_key"]] = recovered["target_menu"]

    for attempt in (1, 2):
        repeated, _ = run(f"replay-{attempt}", saved, resent)
        result = call(repeated)
        assert result["status"] == "FUNDING_SAVED_TARGET_RESUMED"
        assert result["receipt_key"] == receipt and starts == [3]
        assert result["target_menu"] is recovered["target_menu"]

    advanced = {"status": "SYNTHETIC_03_BOUNDARY", "step": "question-4", "client_id": client}
    progress_by_key[recovered["handoff_key"]] = advanced
    assert call(retry)["target_menu"] is advanced and starts == [3]
    assert call(first)["target_menu"] is advanced and starts == [3]

    def unavailable(_):
        raise RuntimeError("PROGRESS_READ_FAILED")

    rejects(lambda: call(retry, lookup=unavailable), "PROGRESS_READ_FAILED")
    rejects(lambda: call(retry, lookup=None), "FAMILY_HANDOFF_TARGET_PROGRESS_LOOKUP_REQUIRED")
    rejects(lambda: call(retry, lookup=lambda _: {"handoff_key": "another-round", "target_menu": advanced}),
            "FAMILY_HANDOFF_TARGET_PROGRESS_SCOPE_MISMATCH")
    rejects(lambda: call(retry, remote_id="other"), "FAMILY_HANDOFF_RECEIPT_SCOPE_MISMATCH")
    rejects(lambda: call(retry, account="OTHER"), "FAMILY_HANDOFF_FUNDING_SCOPE_MISMATCH")
    wrong_key = deepcopy(retry)
    wrong_key["result"]["receipt_key"]["fingerprint"] = "a" * 64
    rejects(lambda: call(wrong_key), "REMOTE_FIELD_MISMATCH")
    wrong_money = deepcopy(retry)
    wrong_money["result"]["business_result"]["amount_minor"] += 1
    rejects(lambda: call(wrong_money), "REMOTE_FIELD_MISMATCH")

    changed = folder / "changed.db"
    changed.write_bytes(saved)
    with sqlite3.connect(changed) as db:
        db.execute("UPDATE funding_source SET evidence_state='PENDING'")
    rejects(lambda: call(retry, path=changed), "REMOTE_BYTES_MISMATCH")
    unverified, _ = run("unverified", changed.read_bytes(), resent)
    assert unverified["result"]["status"] == "FUNDING_SOURCE_NEEDS_RECONCILIATION"
    rejects(lambda: call(unverified), "FAMILY_HANDOFF_WRONG_OPERATION")

    with sqlite3.connect(changed) as db:
        db.execute("UPDATE funding_source SET evidence_state='VERIFIED'")
        db.execute("DELETE FROM _family_io_receipts")
    legacy, _ = run("legacy", changed.read_bytes(), resent)
    assert legacy["result"]["status"] == "FUNDING_ALREADY_RECORDED"
    assert "receipt_key" not in legacy["result"]
    rejects(lambda: call(legacy, path=changed), "FAMILY_HANDOFF_RECEIPT_REQUIRED")

    for name, adjustments, expected in [
        ("posted", {"already_posted": True}, "FUNDING_ALREADY_POSTED"),
        ("zero", {"amount": "0"}, "FUNDING_ZERO"),
    ]:
        response, _ = run(name, raw_initial, {**payload, "record": {**payload["record"], **adjustments}})
        assert response["result"]["status"] == expected
        assert "writeback_plan" not in response["result"]
        rejects(lambda: call(response), "FAMILY_HANDOFF_WRONG_OPERATION")

    conflict = {**payload, "request_id": "different-request",
                "record": {**payload["record"], "source_reference": "different-source"}}
    rejects(lambda: run("conflict", saved, conflict), "FUNDING_SOURCE_CONFLICT")
    assert fresh.read_bytes() == saved and live.read_bytes() == raw_initial
    with sqlite3.connect(fresh.resolve().as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT source_id,account_key,currency_code,amount_minor FROM funding_source").fetchall() == [
            ("planned", "TW", "TWD", 3_000_000)]
        assert db.execute("SELECT request_id,fingerprint FROM _family_io_receipts").fetchall() == [
            (receipt["request_id"], receipt["fingerprint"])]
        assert db.execute("SELECT COUNT(*) FROM cash_balance_snapshot").fetchone() == (0,)

    return {"first": "PASS", "interrupted": "PASS", "replays": "PASS", "existing_progress": "PASS",
            "posted": "PASS", "zero": "PASS", "wrong_or_unverified_source": "PASS",
            "missing_receipt": "PASS", "scope_and_snapshot": "PASS",
            "funding_rows": 1, "receipts": 1, "amount_minor": 3_000_000,
            "03_boundary": "synthetic", "same_database_sha256": sha256(saved).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("entries", "family", "lease"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    parser.add_argument("--household", choices=("Arthur", "Joseph", "MOU", "Lilian"))
    parser.add_argument("--old-handoff", type=Path, help="Reproduce the old failure against the same fixture.")
    args = parser.parse_args()
    sys.path[:0] = [str(args.entries), str(args.lease)]
    from family_conversation_lease import RECEIPT_HEADER

    members = [("Arthur", "arthur_menu_entry", "ArthurWork", "Arthur"),
               ("Joseph", "joseph_menu_entry", "JosephWork", "Joseph"),
               ("MOU", "mou_menu_entry", "MOUWork", "mou"),
               ("Lilian", "lilian_menu_entry", "LilianWork", "Lilian")]
    io = load(args.family, "on_demand_drive_io")
    handoff = load(args.old_handoff or args.family, "funding_handoff")
    results = {}
    with TemporaryDirectory(prefix="menu06-resume-") as temp:
        for idx, (name, entry, clazz, alias) in enumerate(members, 1):
            if args.household and name != args.household:
                continue
            cls = getattr(__import__(entry), clazz)
            folder = Path(temp) / name
            folder.mkdir()
            results[name] = verify_household(cls, alias, idx, folder, args.family, RECEIPT_HEADER,
                                             io, handoff, bool(args.old_handoff))
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
