"""Four original Menu 12 bindings with a private, isolated history workbook."""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import sqlite3

from openpyxl import load_workbook

import household_exposure as exposure
import menu12_history as history
from menu12_excel_writeback import ExcelWriteback
from test_holdings_review import DATE, member_db
from test_household_exposure import blob, case, fixture
from test_menu12_excel_writeback import setup_writer
from test_on_demand_project import M, FakeFamilyLogin


OLDER = "2026-11-28T00:00:00Z"
NEWER = "2026-11-29T00:00:00Z"


def frozen(result, client, rid="older", at=OLDER, *, missing=False, raw=None):
    view = deepcopy(result["overview"])
    for row in view["positions"] + view["cash"]:
        row["market_value_base"] = str(exposure.D(row["market_value_base"]) * 1000)
        for key in ("price_amount", "comparable_amount"):
            if key in row:
                row[key] = str(exposure.D(row[key]) * 1000)
    view["valuation"].update(total="100000", known_subtotal="100000")
    if missing:
        view["valuation"].update(status="PENDING", total=None, missing=["缺同輪已核現金"])
    rows = exposure.calculate(client, rid, datetime.fromisoformat(at), result["target"],
                              view, {}, raw or fixture())
    for row in rows:
        row[4] = "Family.Menu12.R7.3"
    return rows


def open_case(case, tmp_path, *, prior=True, price=5000, new_cash=None,
              new_shares=None, old_benchmark=None, benchmark=None, additional=(),
              metadata_update=None, fills=False):
    _, original, store = case
    writer, blank, doc, metadata = setup_writer(original, store)
    old = frozen(original, store.client, raw=old_benchmark) if prior else []
    saved = exposure.merge(blank, old) if old else blank
    for rows in additional:
        saved = exposure.merge(saved, rows)
    account = next(a for a in M.FAMILY_NAMES if store.client == "fam_" + sha256(a.encode()).hexdigest()[:32])
    db_path = tmp_path / "account.db"
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE cash_balance_snapshot SET reported_cash_minor=1250000,"
                   " normalized_settled_minor=1250000")
        if new_cash is not None:
            db.execute("UPDATE cash_balance_snapshot SET reported_cash_minor=?,"
                       " normalized_settled_minor=? WHERE account_key='TW'", (new_cash, new_cash))
        if new_shares is not None:
            db.execute("UPDATE portfolio_position SET quantity_decimal=? WHERE instrument_key='STOCK'",
                       (str(new_shares),))
        if fills:
            db.executescript("""
                CREATE TABLE portfolio_event (
                    client_id,event_id,account_key,instrument_key,event_kind,event_occurred_at_utc,
                    received_at_utc,source_reference,source_kind,event_state,correction_of_event_id
                );
                CREATE TABLE portfolio_event_change (
                    client_id,event_id,entity_kind,entity_key,field_name,after_value,after_state
                );
            """)
            # Only the matching two-share BUY lies in the period and was already in the ledger.
            for event, when, received, quantity in (("fill", NEWER, NEWER, "2"),
                    ("before", DATE, DATE, "6"), ("future", NEWER, "2099-01-01T00:00:00Z", "8")):
                db.execute("INSERT INTO portfolio_event VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
                           (store.client, event, "TW", "STOCK", "BUY", when, received,
                            "isolated-execution-confirmation", "OWNER_VERIFIED", "DRAFT"))
                db.executemany("INSERT INTO portfolio_event_change VALUES (?,?,'POSITION','STOCK',?,?,'KNOWN')",
                               [(store.client, event, k, v) for k, v in
                                (("account_key", "TW"), ("side", "BUY"),
                                 ("filled_quantity", quantity), ("filled_price", str(price)))])
    before_db = sha256(db_path.read_bytes()).hexdigest()

    def quotes(snapshot):
        return dict(client_id=store.client, source_db_sha256=snapshot["source_sha256"],
                    as_of_utc=DATE, source_reference="isolated-prices", base_currency="TWD", fx={"USD": 1},
                    prices={key: dict(amount=str(value), currency=currency) for key, value, currency in
                            [("STOCK", price, "TWD"), ("EXTRA", 20000, "USD"), ("UNKNOWN", 20000, "USD")]})

    alias = M.FAMILY_NAMES[account]
    menu = M.build_project_menu(
        family_login=FakeFamilyLogin(account, store.client), project_name=alias,
        login_account=account, client_id=store.client, family_alias=alias, downloaded_db_path=db_path,
        verified_drive_sha256=before_db, official_drive_file_id="fixture",
        family12_downloaded_file_id="fixture", family12_valuation_provider=quotes,
        family12_draft_dir=tmp_path / "draft",
        family12_exposure={"benchmark": benchmark or fixture(), "workbook": asdict(writer.binding)},
        family12_workbook_snapshot={"data": saved, "metadata": {**metadata(saved), **(metadata_update or {})}},
    )
    menu.login("synthetic-secret")
    result = menu.select(12)["result"]
    assert sha256(db_path.read_bytes()).hexdigest() == before_db
    assert result["exposure"]["status"] == "EXCEL_WRITEBACK_REQUIRED"
    return result, saved, doc, metadata


def nvidia(comparison):
    return next(row for row in comparison["items"] if row["factor"] == "HOLDING.NVDA")


def test_market_change_screen_and_original_save(case, tmp_path):
    result, saved, doc, metadata = open_case(case, tmp_path)
    comparison = result["exposure"]["history_comparison"]
    line = nvidia(comparison)
    assert (line["before"], line["after"], line["difference_pp"]) == ("22.00%", "29.09%", "7.09")
    assert "股數沒變，市值變動使占比上升" in result["text"]
    assert "買入成交" not in comparison["detail_text"] and "賣出成交" not in comparison["detail_text"]
    assert {"公司", "產業", "國家", "地區"} <= {k["kind"] for k in comparison["items"]}
    assert line["largest_sources"][0] == "NVDA"
    writer = ExcelWriteback(result["exposure"]["writeback_plan"])
    previous = exposure.read(saved, writer.binding.client_id)
    held = doc(writer.held)
    prepared, candidate = writer.prepare(held, metadata(saved), saved)
    path = tmp_path / "candidate.xlsx"
    path.write_bytes(candidate)
    pending = writer.arm_args(held, prepared, metadata(saved), saved, metadata(saved, backup=True),
                              saved, candidate, path)["requests"][0]["replaceAllText"]["replaceText"]
    assert writer.update_args(doc(pending), prepared, metadata(saved), saved, path)["fileId"] == writer.binding.file_id
    receipt = writer.verify(doc(pending), prepared, metadata(candidate), candidate, backup_id="backup-xlsx")
    assert receipt["status"] == "EXCEL_READBACK_VERIFIED"
    writer.release_args(doc(pending), prepared=prepared, receipt=receipt)
    repeated, _ = writer.prepare(held, metadata(candidate), candidate)
    assert repeated["unchanged"]
    readback = exposure.read(candidate, writer.binding.client_id)
    assert [row for row in readback if row[1] == "older"] == previous
    assert {row[1] for row in readback} == {"older", writer.review_id}
    quantities = {(r[8], r[9]): r[11] for r in writer.rows if r[14] == "部位" and r[13] != "CASH"}
    assert exposure.latest(candidate, writer.binding.client_id, writer.checked_at,
                           writer.rows[0][3], quantities)["用途"] == "沿用"
    checked = history.compare(writer.rows, readback, columns=exposure.COLUMNS,
                              basis=exposure.BASIS, versions=exposure.READABLE_VERSIONS)
    assert checked["prior_id"] == "older"


def test_shares_with_and_without_actual_fill(case, tmp_path):
    result, *_ = open_case(case, tmp_path, price=3000, new_shares=7, fills=True)
    comp = result["exposure"]["history_comparison"]
    assert nvidia(comp)["difference_pp"] == "4.42"
    assert comp["shares"] == ["TW/NVDA 股數增加 2，5 → 7（有買入成交）"]
    with sqlite3.connect(tmp_path / "account.db") as db:
        db.execute("DELETE FROM portfolio_event")
        db.execute("DELETE FROM portfolio_event_change")
    result, *_ = open_case(case, tmp_path, price=3000, new_shares=7)
    assert "股數增加 2" in result["text"] and "有買入成交" not in result["text"]


def test_cash_explains_denominator_only(case, tmp_path):
    result, *_ = open_case(case, tmp_path, price=3000, new_cash=2250000)
    comp = result["exposure"]["history_comparison"]
    assert nvidia(comp)["difference_pp"] == "-2.00"
    assert "現金餘額變動影響整戶分母" in result["text"]
    assert not comp["shares"] and not comp["market"]
    assert "買入成交" not in comp["detail_text"] and "出金" not in comp["detail_text"]


def update_constituent(*, omitted=False):
    book = load_workbook(BytesIO(fixture()))
    sheet = book["Sheet4_標的曝險基準資料"]
    for row in sheet.iter_rows(min_row=2):
        if (row[0].value, row[1].value, row[5].value) == ("A", "HOLDING.NVDA", "2026-11-20"):
            row[3].value = None if omitted else .12
            if omitted:
                row[11].value = "UNKNOWN"
    return blob(book)


def test_etf_weight_and_coverage(case, tmp_path):
    new_base = update_constituent()
    result, *_ = open_case(case, tmp_path, price=3000, benchmark=new_base)
    line = nvidia(result["exposure"]["history_comparison"])
    assert line["difference_pp"] == "0.80" and line["components"] == ["A 10.00% → 12.00%"]
    assert "ETF 成分權重有變動" in result["text"]
    result, *_ = open_case(case, tmp_path, price=3000, benchmark=new_base,
                          old_benchmark=update_constituent(omitted=True))
    line = nvidia(result["exposure"]["history_comparison"])
    assert line["before"] == "18.00%" and line["after"] == "22.80%"
    assert line["difference_pp"] is None and "資料涵蓋不同" in line["reasons"]


def test_latest_incomplete_and_first_review(case, tmp_path):
    _, original, store = case
    missing = frozen(original, store.client, "incomplete", NEWER, missing=True)
    future = frozen(original, store.client, "future", "2099-01-01T00:00:00Z")
    result, *_ = open_case(case, tmp_path, additional=[missing, future])
    comp = result["exposure"]["history_comparison"]
    assert comp["prior_id"] == "older" and comp["skipped"] == [{"at": missing[0][2], "reason": "整戶市值待核"}]
    assert "略過 2026/11/29" in result["text"]
    result, *_ = open_case(case, tmp_path, prior=False, additional=[missing, future])
    comp = result["exposure"]["history_comparison"]
    assert comp["prior_id"] == "incomplete" and nvidia(comp)["difference_pp"] is None
    assert nvidia(comp)["before_known"] == "TWD 22,000.00" and "缺同輪已核現金" in comp["detail_text"]
    result, *_ = open_case(case, tmp_path, prior=False, additional=[future])
    assert result["exposure"]["history_comparison"]["status"] == "FIRST_REVIEW"
    assert "這是第一份紀錄，下次可比較" in result["text"]
    # A complete old round cannot supply today's missing denominator.
    pending_now = frozen(original, store.client, "now", "2026-11-30T00:00:00Z", missing=True)
    comp = history.compare(pending_now, frozen(original, store.client) + missing,
                           columns=exposure.COLUMNS, basis=exposure.BASIS,
                           versions=exposure.READABLE_VERSIONS)
    assert comp["prior_id"] == "incomplete" and nvidia(comp)["after_known"] == "TWD 22,000.00"
    assert nvidia(comp)["difference_pp"] is None


def test_reject_other_member_keep_current_review(case, tmp_path):
    _, original, store = case
    result, *_ = open_case(case, tmp_path, metadata_update={"id": "another-household"})
    assert result["exposure"]["history_comparison"]["status"] == "HISTORY_UNAVAILABLE"
    assert "正在寫入並核對本戶 Excel" in result["text"]
    old = frozen(original, store.client)
    current = result["exposure"]["rows"]
    other = frozen(original, "fam_" + "0" * 32, "newer-foreign", NEWER)
    same_id = deepcopy(current)
    same_id_cutoff = "2026-11-30T00:00:00+00:00"
    for row in same_id:
        row[2] = same_id_cutoff
    same_cutoff = [list(r) for r in old]
    for row in same_cutoff:
        row[1:3] = ["other-run-same-cutoff", current[0][2]]
    checked = history.compare(current, other + same_id + same_cutoff + old, columns=exposure.COLUMNS,
                              basis=exposure.BASIS, versions=exposure.READABLE_VERSIONS)
    assert checked["prior_id"] == "older" and checked["prior_at"] != same_id_cutoff
