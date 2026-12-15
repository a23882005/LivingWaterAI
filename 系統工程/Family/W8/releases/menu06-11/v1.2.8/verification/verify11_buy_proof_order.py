"""Replay both proof orders through Menu 11 and the unmodified Menu 04 account reader."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify06_11 import MEMBERS, SCOPE, case_fixture, fill, load


def at(hm):
    return f"2026-12-03T{hm}:00Z"


def exercise(runtime, reader, client, alias, path, order, baseline):
    case_fixture(path, client, alias)
    flow = load(runtime, "menu06_11_flow")
    mutation = load(runtime, "official_mutations")
    cash = load(runtime, "cash_movements")
    checks = {}

    def check(label, actual, expected):
        assert actual == expected, (alias, order, label, actual, expected)
        checks[label] = actual

    def send(record, intake):
        with sqlite3.connect(path) as db, patch.object(mutation, "now", return_value=at(intake)):
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            return flow.process(db, mutation, "record_event", client, record)

    def balance(cutoff, account="K", currency="TWD"):
        with sqlite3.connect(path) as db:
            rows, _ = cash._cash_rows(db, (client, account, currency), at("23:59"))
        owner = dict(client_id=client, account=account, currency=currency)
        matches = reader.latest_account_cash_rows(rows, owner, cash.clock(at(cutoff)))
        assert len(matches) == 1
        row = matches[0]
        return row["available_minor"] if row["available_state"] == "VERIFIED" else None

    with sqlite3.connect(path) as db:
        for account, currency, initial in (("K", "TWD", 100000), ("K", "USD", 210),
                                           ("OTHER-K", "TWD", 320)):
            cash._append_cash(db, (client, account, currency), account+currency,
                              at("08:00"), at("08:00"), "opening-"+account+currency,
                              (initial*100, 0, 0, 0), "isolated opening balance")
    proofs = {}
    for key, occurred, observed, price, remaining in (("A","09:00","09:15","400","60000"),
                                                       ("B","10:00","10:15","150","45000")):
        trade = fill(event_id="buy-"+key, source_reference="fill-"+key, side="BUY",
                     event_occurred_at_utc=at(occurred), price=price, position_after="100" if key=="A" else "200")
        send(trade, occurred)
        proofs[key] = dict(**SCOPE, includes_trade_reference="fill-"+key,
                           source_reference="statement-"+key, as_of_utc=at(observed),
                           reported_cash=remaining, reported_cash_basis="GROSS_BEFORE_PAYABLE",
                           pending_receivable="0", pending_payable="0", reserved="0",
                           kind="POST_BALANCE", nonoverlap_evidence="synthetic bank evidence")

    def submit(key, intake, **changes):
        proof = dict(proofs[key], evaluation_at_utc=at(intake))
        proof.update(changes)
        return send(dict(**SCOPE, event_kind="BUY_CASH", trade_event_id="buy-"+key,
                         trade_source_reference="fill-"+key, buy_cash=proof), intake)

    first, second = order
    check("first_proof", submit(first, "11:00")["business_result"]["cash_after_buy"]["status"], "VERIFIED")
    check("one_proof", balance("11:00"), None)
    if not baseline:
        for field, wrong in (("account_key","OTHER-K"), ("currency","USD"),
                             ("includes_trade_reference","fill-"+first), ("client_id","other-family"),
                             ("as_of_utc",at("08:59"))):
            rejected = submit(second, "11:15", **{field:wrong})
            check("reject_"+field, rejected["changed"], False)
            check("pending_"+field, balance("11:15"), None)
    result = submit(second, "12:00")["business_result"]["cash_after_buy"]
    if baseline and order == "BA":
        check("old_refusal", result["reason"], "MENU11_BUY_CASH_OLDER_THAN_CURRENT")
        check("old_balance", balance("12:00"), None)
        return checks
    check("second_proof", result["status"], "VERIFIED")
    check("second_observed", result["as_of_utc"], proofs[second]["as_of_utc"])
    check("second_received", result["reconciled_at_utc"], at("12:00"))
    check("before_second", balance("11:59"), None)
    check("after_second", balance("12:00"), 4500000)
    for key in order:
        prior = path.read_bytes()
        check("replay_"+key, submit(key, "13:00")["changed"], False)
        assert prior == path.read_bytes()
    check("after_replays", balance("13:00"), 4500000)
    if not baseline:
        conflict = submit("A","13:10",source_reference="different-statement",reported_cash="59999")
        check("conflicting_historical_amount",conflict["business_result"]["cash_after_buy"]["reason"],
              "MENU11_BUY_CASH_CONFLICTING_CURRENT")
        check("conflict_changes",conflict["changed"],False)
    check("other_account", balance("13:15","OTHER-K","TWD"),32000)
    check("other_currency",balance("13:15","K","USD"),21000)
    with sqlite3.connect(path) as db:
        check("buy_count", db.execute("SELECT count(*) FROM portfolio_event WHERE event_kind='BUY'").fetchone()[0],2)
        check("shares", db.execute("SELECT quantity_decimal FROM portfolio_position WHERE instrument_key='mock' ORDER BY as_of_utc DESC LIMIT 1").fetchone()[0],"200")
    return checks


if __name__ == "__main__":
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--runtime", type=Path, required=True)
    command.add_argument("--menu04", type=Path, required=True)
    command.add_argument("--baseline", action="store_true")
    args = command.parse_args()
    sys.path[:0] = [str(folder.resolve()) for folder in (args.menu04/"W8", args.menu04/"W5")]
    reader = load(args.menu04, "menu04_account_approval")
    with TemporaryDirectory() as tmp:
        result = {member: {order: exercise(args.runtime,reader,f"fam_{idx:032x}",alias,
                  Path(tmp)/f"{member}-{order}.db", order,args.baseline) for order in ("AB","BA")}
                  for idx,(member,alias) in enumerate(MEMBERS,1)}
    print(json.dumps(result,ensure_ascii=False,indent=2))
