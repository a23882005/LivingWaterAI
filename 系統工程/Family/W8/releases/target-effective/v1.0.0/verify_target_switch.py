"""Run the same synthetic effective-target cases against the three release bundles."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


ALIASES = {"AR": "Arthur", "JO": "Joseph", "MOU": "mou", "LI": "Lilian"}
CREATED = "2026-10-14T11:00:00Z"
IMMEDIATE = "2026-10-15T10:00:00Z"
JUST_BEFORE = "2026-10-15T11:59:59Z"
SCHEDULED = "2026-10-15T20:00:00+08:00"
LATER = "2026-10-15T12:01:00Z"
AFTER = "2026-10-15T12:02:00Z"
OLD = (2, CREATED, None, 20, "CONFIRMED")
FUTURE = (3, IMMEDIATE, SCHEDULED, 40, "CONFIRMED")
LATE_OLD = (2, CREATED, SCHEDULED, 20, "CONFIRMED")
NEW = (3, IMMEDIATE, None, 40, "CONFIRMED")
CASES = {
    "before-higher-activation": ([OLD, FUTURE], JUST_BEFORE, 2, 20),
    "at-higher-activation": ([OLD, FUTURE], SCHEDULED, 3, 40),
    "before-lower-activation": ([LATE_OLD, NEW], JUST_BEFORE, 3, 40),
    "at-lower-activation": ([LATE_OLD, NEW], SCHEDULED, 2, 20),
    "after-lower-activation": ([LATE_OLD, NEW], AFTER, 2, 20),
    "scheduled-beats-same-second-immediate": (
        [LATE_OLD, (3, "2026-10-15T12:00:00Z", None, 40, "CONFIRMED")], SCHEDULED, 2, 20),
    "later-immediate-takes-over": (
        [LATE_OLD, NEW, (4, LATER, None, 30, "CONFIRMED")], AFTER, 4, 30),
    "inactive-and-draft-remain-historical": (
        [OLD, (3, IMMEDIATE, SCHEDULED, 40, "SUPERSEDED"),
         (4, LATER, None, 30, "DRAFT")], AFTER, 2, 20),
}


def load(name, path):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SyntheticLogin:
    def __init__(self, account, client_id):
        self.user_id = account
        self.client_id = client_id

    def require_login(self):
        return self.user_id


def database(path, account, client, target, versions, names):
    rows = {name: [] for name in names}
    rows["portfolio_instrument"] = [
        dict(instrument_key="VT", ticker="VT", instrument_type="STOCK", instrument_label="Synthetic VT",
             identity_state="KNOWN", quote_currency="USD", exchange_code="TEST"),
        dict(instrument_key="CASH_USD", ticker=None, instrument_type="CASH", instrument_label="Synthetic cash",
             identity_state="KNOWN", quote_currency="USD", exchange_code=None),
    ]
    rows["portfolio_account"] = [dict(account_key="test", account_currency="USD", account_label="Synthetic")]
    rows["currency_registry"] = [dict(currency_code=code, minor_digits=2, data_state="VERIFIED")
                                 for code in ("USD", "TWD")]
    rows["portfolio_position"] = [dict(account_key="test", instrument_key="VT", as_of_utc=CREATED,
                                        quantity_decimal="5", position_source_reference="Synthetic holding")]
    rows["final_target_version"] = [
        dict(target_key=target, version_no=version, lifecycle_state=state, completeness_state="COMPLETE",
             created_at_utc=confirmed, confirmed_at_utc=confirmed, effective_at_utc=effective,
             confirmed_by="SYNTHETIC", confirmation_source_ref="Synthetic approval")
        for version, confirmed, effective, cash, state in versions
    ]
    rows["final_target_allocation"] = [
        dict(target_key=target, version_no=version, instrument_key=key,
             weight_units=percent * 10000, allocation_state="ACCEPTED", created_at_utc=confirmed,
             allocation_source_ref="Synthetic allocation")
        for version, confirmed, effective, cash, state in versions
        for key, percent in (("VT", 100-cash), ("CASH_USD", cash))
    ]
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE family_member_identity (client_id TEXT, family_alias TEXT)")
        connection.execute("INSERT INTO family_member_identity VALUES (?, ?)", (client, ALIASES[account]))
        for table, entries in rows.items():
            fields = list(entries[0]) if entries else []
            columns = [f"{key} {'INTEGER' if type(entries[0][key]) is int else 'TEXT'}" for key in fields]
            connection.execute(f"CREATE TABLE {table} ({', '.join(['client_id TEXT', *columns])})")
            sql = f"INSERT INTO {table} VALUES ({', '.join('?' for _ in range(len(fields)+1))})"
            connection.executemany(sql, [[client, *(row[key] for key in fields)] for row in entries])


def menu04(snapshot, cutoff, directory):
    from member_v82_analysis import target_source
    from official_target_input import build, validate

    source = target_source(snapshot, {}, cutoff)
    line = next(line for line in source["payload"]["draft"]["target_lines"] if line["instrument_id"] == "CASH_USD")
    approved_base = directory / "approved-base.txt"
    label = "投資池 US$10,000"
    approved_base.write_text(label + "\n", encoding="utf-8")
    descriptor = dict(local_source_path=str(approved_base), source_sha256=sha256(approved_base.read_bytes()).hexdigest(),
                      source_line=label, source_available_at=CREATED, currency="USD", amount="10000",
                      source_reference="Synthetic approved pool")
    native, proof = build(snapshot, evaluation_at=cutoff, base_source=descriptor)
    assert validate(native, proof, snapshot, cutoff) == native
    assert native["target_version"] == source["target_version"]
    return native["target_version"], int(Decimal(line["weight"]["value"]) * 100)


def menu12(family, path, client, account, digest, cutoff):
    project = load("test_current12_project", family / "W8/on_demand_project.py")
    instant = datetime.fromisoformat(cutoff.replace("Z", "+00:00"))
    original_load = project._load

    class TestClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz is not None else instant.replace(tzinfo=None)

    def with_clock(module_path, name):
        module = original_load(module_path, name)
        if module_path.name == "holdings_review.py":
            module.datetime = TestClock
        return module

    alias = ALIASES[account]
    with patch.object(project, "_load", with_clock):
        menu = project.build_project_menu(
            family_login=SyntheticLogin(account, client), project_name="MOU" if account == "MOU" else alias,
            login_account=account, client_id=client, family_alias=alias, downloaded_db_path=path,
            verified_drive_sha256=digest, official_drive_file_id="synthetic-ledger",
            family12_downloaded_file_id="synthetic-ledger")
        result = menu.select(12)
    assert result["status"] == "REVIEW_TARGET_READY", result
    selection = result["result"]["target"]
    line = next(line for line in selection["lines"] if line["instrument_key"] == "CASH_USD")
    return selection["version"], line["weight_units"] // 10000


def menu14(snapshot, account, client, cutoff):
    from formal_report_source import build_report_source
    from menu14_current_analysis import build_current_report_inputs
    from w6_current_data import build_w6_current_data

    formal = build_report_source(snapshot, account=account, expected_client_id=client, position_cutoff=cutoff)
    observations = dict(client_id=client, source_db_sha256=snapshot["source_sha256"], evaluation_at=cutoff,
                        quotes=[dict(ticker="VT", market="TEST", currency="USD", price="100",
                                     observed_at=CREATED, source_reference="Synthetic close", verified=True)],
                        fx_to_twd={"USD": dict(rate="30", as_of=CREATED, source_reference="Synthetic FX", verified=True)})
    analysis = build_current_report_inputs(snapshot, observations, expected_client_id=client,
                                           account=account, source=formal)
    report = build_w6_current_data(formal, analysis["market"], analysis["engine"])
    version = analysis["engine"]["analysis_results"]["existing_approved_target_version"]
    target, = formal["current_confirmed_target_details"]
    cash = next(line["weight_units"] for line in target["allocations"] if line["instrument_key"] == "CASH_USD")
    assert target["version_no"] == version and report["trade_authorization"] == "NONE"
    return version, cash // 10000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("menu", choices=("04", "12", "14"))
    parser.add_argument("runtime", type=Path)
    parser.add_argument("--account", choices=ALIASES)
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    if args.menu == "14":
        runtime = runtime / "standalone14"
    family = runtime / "系統工程/Family"
    sys.path[:0] = [str(family / "W8"), str(family / "W5")]
    from family_input import TABLES, read_snapshot

    for account in (args.account,) if args.account else ALIASES:
        client = "fam_" + sha256(account.encode()).hexdigest()[:32]
        target = "MAIN" if account == "MOU" else "LONG_TERM"
        for label, (versions, cutoff, expected_version, expected_cash) in CASES.items():
            with TemporaryDirectory() as temporary:
                directory = Path(temporary)
                path = directory / "synthetic.db"
                database(path, account, client, target, versions, TABLES)
                digest = sha256(path.read_bytes()).hexdigest()
                if args.menu == "12":
                    actual = menu12(family, path, client, account, digest, cutoff)
                else:
                    snapshot = read_snapshot(path, expected_client_id=client)
                    if args.menu == "04":
                        actual = menu04(snapshot, cutoff, directory)
                    else:
                        actual = menu14(snapshot, account, client, cutoff)
                assert actual == (expected_version, expected_cash), (args.menu, account, label, actual)
                assert sha256(path.read_bytes()).hexdigest() == digest
            print(json.dumps(dict(menu=args.menu, account=account, case=label, cutoff=cutoff,
                                  version=actual[0], cash_percent=actual[1], source_writes=0), sort_keys=True))


if __name__ == "__main__":
    main()
