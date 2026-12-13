"""The original Menu 12 result can be saved and checked on the original workbook."""
import copy
import hashlib
from pathlib import Path

import pytest
from openpyxl import Workbook

import household_exposure as h
from menu12_excel_writeback import ExcelWriteback, MIME, plan
from menu12_market_input import build
from test_household_exposure import blob, case, fixture, member_db


def setup_writer(result, store):
    member = store.client
    workbook_id = "official-workbook"
    lock_id = "official-writer"
    binding = dict(client_id=member, file_id=workbook_id, parent_id="member-folder",
                   backup_folder_id="member-backups", coordination_id=lock_id)
    writer = ExcelWriteback(plan(binding, member, result["exposure"]["rows"]))
    book = Workbook()
    sheet = book.active
    sheet.title = "本戶健檢"
    sheet.append(["戶別", "隔離案例"])
    sheet.append(["本戶識別", member])
    raw = blob(book)
    def doc(state, rev="controlled-revision"):
        return {"documentId": lock_id, "revisionId": rev, "tabs": [{
            "tabId": "tab", "body": {"content": [{"paragraph": {"elements": [
                {"textRun": {"content": state + "\n"}}]}}]}}]}
    def meta(data, backup=False):
        return dict(id="backup-xlsx" if backup else workbook_id, mime_type=MIME,
                    parent_ids=["member-backups" if backup else "member-folder"],
                    shared=False, sha256_checksum=hashlib.sha256(data).hexdigest())
    return writer, raw, doc, meta


def test_original_id_save_retry_and_release(case, tmp_path):
    _, result, store = case
    writer, raw, doc, meta = setup_writer(result, store)
    request = writer.acquire_args(doc(writer.free, "revision-before"))
    assert request["write_control"] == {"requiredRevisionId": "revision-before"}
    with pytest.raises(RuntimeError):
        writer.acquire_args(doc(writer.held))
    held = doc(writer.held)
    staged, candidate = writer.prepare(held, meta(raw), raw)
    destination = tmp_path / "candidate.xlsx"
    destination.write_bytes(candidate)
    pending = writer.arm_args(held, staged, meta(raw), raw, meta(raw, backup=True), raw,
                              candidate, destination)["requests"][0]["replaceAllText"]["replaceText"]
    uploading = doc(pending)
    args = writer.update_args(uploading, staged, meta(raw), raw, destination)
    assert args["fileId"] == writer.binding.file_id
    with pytest.raises(ValueError):
        writer.release_args(uploading, prepared=staged)
    receipt = writer.verify(uploading, staged, meta(candidate), candidate, backup_id="backup-xlsx")
    assert receipt["status"] == "EXCEL_READBACK_VERIFIED"
    assert writer.release_args(uploading, prepared=staged, receipt=receipt)
    repeat, _ = writer.prepare(held, meta(candidate), candidate)
    assert repeat["unchanged"]
    assert writer.verify(held, repeat, meta(candidate), candidate)["unchanged"]
    assert len({row[1] for row in h.read(candidate, store.client)}) == 1


def test_original_update_conflict_and_history_preservation(case, tmp_path):
    _, result, store = case
    writer, raw, doc, meta = setup_writer(result, store)
    held = doc(writer.held)
    staged, candidate = writer.prepare(held, meta(raw), raw)
    p = tmp_path / "candidate.xlsx"
    p.write_bytes(candidate)
    another_round = copy.deepcopy(writer.rows)
    for row in another_round:
        row[1] = "other-round"
    changed = h.merge(raw, another_round)
    with pytest.raises(ValueError, match="已更新"):
        writer.arm_args(held, staged, meta(changed), changed, meta(raw, backup=True), raw, candidate, p)
    _, combined = writer.prepare(held, meta(changed), changed)
    assert {row[1] for row in h.read(combined, store.client)} == {writer.review_id, "other-round"}
    with pytest.raises(PermissionError):
        writer.prepare(held, dict(meta(changed), id="wrong-workbook"), changed)


def test_same_symbol_and_future_market_source():
    snapshot = {
        "client_id": "fixture", "source_sha256": "hash",
        "tables": {"portfolio_instrument": [
            {"instrument_key": "london", "ticker": "VALU", "identity_state": "KNOWN",
             "quote_currency": "USD", "exchange_code": "LSEETF"},
            {"instrument_key": "unscoped", "ticker": "VALU", "quote_currency": "USD",
             "identity_state": "KNOWN", "exchange_code": None},
        ]},
    }
    now = "2026-12-12T02:00:00Z"
    price = dict(ticker="VALU", currency="USD", observed_at="2026-12-11T16:30:00Z",
                 session_date="2026-12-11", source_reference="fixture", amount="4.6065", venue="XLON")
    market = dict(as_of_utc=now, price_basis="UNADJUSTED_SESSION_CLOSE",
                  quotes=[price, dict(price, venue="US", amount="38.50")],
                  fx_to_twd={}, session_dates={v: "2026-12-11" for v in ["US", "XLON"]})
    quotes = build(snapshot, market, checked_at=now)["prices"]
    assert set(quotes) == {"london"}
    assert quotes["london"]["amount"] == "4.6065"
    with pytest.raises(ValueError):
        build(snapshot, market, checked_at="2026-12-11T21:00:00Z")


def test_actual_entry_returns_fixed_workbook_plan(case, tmp_path):
    menu, result, store = case
    from test_on_demand_project import FakeFamilyLogin, M

    account = {f'fam_{hashlib.sha256(a.encode()).hexdigest()[:32]}': a for a in M.FAMILY_NAMES}[store.client]
    alias = M.FAMILY_NAMES[account]
    binding = dict(client_id=store.client, file_id="official-workbook", parent_id="member-folder",
                   backup_folder_id="member-backups", coordination_id="member-writer")
    db_path = tmp_path / "account.db"
    actual = M.build_project_menu(
        family_login=FakeFamilyLogin(account, store.client), project_name=alias,
        login_account=account, client_id=store.client, family_alias=alias,
        downloaded_db_path=db_path, official_drive_file_id="fixture",
        verified_drive_sha256=hashlib.sha256(db_path.read_bytes()).hexdigest(),
        family12_downloaded_file_id="fixture", family12_draft_dir=tmp_path / "draft",
        family12_exposure={"workbook": binding, "benchmark": fixture()},
    )
    actual.login("synthetic-secret")
    entry = actual.select(12)["result"]["exposure"]
    assert entry["status"] == "EXCEL_WRITEBACK_REQUIRED"
    assert entry["writeback_plan"]["binding"] == binding
    assert entry["writeback_plan"]["rows"] == entry["rows"]
    assert all(row[0] == store.client for row in entry["rows"])


def test_report_can_use_verified_cash_added_in_report_round(case):
    _, result, store = case
    rows = h.read(store.raw, store.client)
    quantities = {(r[8],r[9]):r[11] for r in rows if r[14]=='部位' and r[13]!='CASH'}
    values = {(r[8],r[9]):r[12] for r in rows if r[14]=='部位'}
    values["bank", "CASH.TWD"] = 10
    readback = h.latest(store.raw, store.client, rows[0][2], rows[0][3], quantities, values, 110)
    assert readback["用途"] == "當輪重新加權"
    assert readback["當輪比例"]["HOLDING.NVDA"] == h.D(22) / 110
