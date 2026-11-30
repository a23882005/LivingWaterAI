"""Menu 12 first-screen contract, through the authenticated project menu."""
from hashlib import sha256
import sqlite3

import pytest

from test_on_demand_project import FakeFamilyLogin, M, sample_db

DATE = "2026-11-27T08:00:00Z"
CLIENT = "fam_" + "a" * 32


@pytest.fixture
def member_db(tmp_path):
    path = tmp_path / "account.db"
    sample_db(path, CLIENT, "Arthur")
    rows = {
        "portfolio_account": [
            {"account_key": "TW", "account_label": "台灣帳戶", "account_currency": "TWD", "as_of_utc": DATE},
            {"account_key": "US", "account_label": "美元帳戶", "account_currency": "USD", "as_of_utc": DATE},
        ],
        "portfolio_instrument": [
            {"instrument_key": key, "instrument_label": label, "ticker": ticker,
             "quote_currency": currency, "instrument_type": kind}
            for key, label, ticker, currency, kind in [
                ("STOCK", "股票占比", "ST", "TWD", "STOCK"),
                ("BOND", "債券占比", "BD", "USD", "BOND"),
                ("CASH_TWD", "台幣現金", None, "TWD", "CASH"),
                ("EXTRA", "僅持有標的", "EX", "USD", "ETF"),
                ("UNKNOWN", "缺股數標的", "UN", "USD", "ETF"),
            ]
        ],
        "portfolio_position": [
            {"account_key": account, "instrument_key": key, "quantity_decimal": quantity, "as_of_utc": DATE}
            for account, key, quantity in [("TW", "STOCK", "5"), ("US", "EXTRA", "2")]
        ],
        "currency_registry": [{"currency_code": key, "minor_digits": 2, "data_state": "VERIFIED"}
                              for key in ("USD", "TWD")],
        "cash_balance_snapshot": [
            {"account_key": account, "currency_code": currency, "reported_cash_minor": amount,
             "normalized_settled_minor": amount, "pending_payable_minor": 0,
             "reported_cash_basis": "GROSS_BEFORE_PAYABLE", "data_state": "VERIFIED",
             "cash_snapshot_id": account, "as_of_utc": DATE, "version": 1}
            for account, currency, amount in [("TW", "TWD", 100000), ("US", "USD", 10000)]
        ],
        "final_target_version": [{"target_key": "LONG_TERM", "version_no": 4, "lifecycle_state": "CONFIRMED",
                                  "completeness_state": "COMPLETE", "confirmed_at_utc": DATE,
                                  "confirmation_source_ref": "history-4"}],
        "final_target_allocation": [
            {"target_key": "LONG_TERM", "version_no": 4, "instrument_key": key,
             "weight_units": units, "allocation_state": "ACCEPTED"}
            for key, units in [("STOCK", 600_000), ("BOND", 300_000), ("CASH_TWD", 100_000)]
        ],
    }
    with sqlite3.connect(path) as db:
        for table, entries in rows.items():
            fields = list(entries[0])
            for field in fields:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {field}")
            placeholders = ",".join("?" for _ in range(len(fields) + 1))
            db.executemany(f"INSERT INTO {table} VALUES ({placeholders})",
                           [(CLIENT, *(row[field] for field in fields)) for row in entries])
    return path


def entry(path, valuation=None):
    before = sha256(path.read_bytes()).hexdigest()
    login = FakeFamilyLogin("AR", CLIENT)
    menu = M.build_project_menu(
        family_login=login, project_name="Arthur", family_alias="Arthur",
        login_account="AR", client_id=CLIENT, downloaded_db_path=path,
        verified_drive_sha256=before, official_drive_file_id="fixture-file",
        family12_downloaded_file_id="fixture-file", family12_valuation_provider=valuation,
    )
    menu.login("synthetic-secret")
    result = menu.select(12)
    assert result["status"] == "REVIEW_TARGET_READY"
    assert sha256(path.read_bytes()).hexdigest() == before
    return result["result"]


def test_t06_all_targets_denominator_scope_and_dates(member_db):
    result = entry(member_db)
    target = result["target"]
    assert target["rows"] == 3
    assert sum(row["weight_units"] for row in target["lines"]) == 1_000_000
    assert {row["asset_type"] for row in target["lines"]} == {"STOCK", "BOND", "CASH"}
    assert target["confirmed_at_utc"] == DATE and target["version"] == 4
    text = result["text"]
    assert all(value in text for value in ("history-4", DATE, "整戶目標（含現金）100%",
                                          "整戶目標，帳戶未指定", "台灣帳戶", "美元帳戶"))
    assert "整戶估值與金額差距待核對" in text


def test_t07_holdings_only_target_only_and_unknown(member_db):
    with sqlite3.connect(member_db) as db:
        db.execute("INSERT INTO portfolio_position VALUES (?, 'US', 'UNKNOWN', NULL, ?)", (CLIENT, DATE))
    result = entry(member_db)
    comparison = {row["ticker"]: row for row in result["overview"]["comparison"] if row["ticker"]}
    assert comparison["EX"]["status"] == "HOLDING_ONLY"
    assert comparison["BD"]["status"] == "TARGET_ONLY"
    assert comparison["UN"]["status"] == "PENDING"
    assert comparison["UN"]["current"][0]["quantity"] is None
    assert "有持有無目標" in result["text"] and "有目標未持有" in result["text"]


@pytest.mark.parametrize("missing", ["price", "fx", "time", "source", None])
def test_t08_multicurrency_requires_same_round_evidence(member_db, missing):
    def valuation(snapshot):
        return dict(
            client_id=CLIENT, source_db_sha256=snapshot["source_sha256"] if missing != "source" else "wrong",
            source_reference="same-round fixture", as_of_utc=DATE if missing != "time" else "2026-11-27T09:00:00Z",
            base_currency="TWD", fx={} if missing == "fx" else {"USD": "30"},
            prices={"STOCK": {"amount": "200", "currency": "TWD"},
                    **({} if missing == "price" else {"EXTRA": {"amount": "50", "currency": "USD"}})},
        )
    result = entry(member_db, valuation)
    screen = result["overview"]
    assert {row["currency"] for row in screen["cash"]} == {"TWD", "USD"}
    assert len(result["target"]["lines"]) == 3
    if missing is not None:
        assert screen["valuation"]["total"] is None
        assert all("difference_pp" not in row for row in screen["comparison"])
        assert "整戶估值與金額差距待核對" in result["text"]
    else:
        assert screen["valuation"]["currency"] == "TWD"
        assert screen["valuation"]["total"] == "8000.00"
        stock = next(row for row in screen["comparison"] if row["ticker"] == "ST")
        assert stock["current_percent"] == "12.50"
        assert stock["difference_pp"] == "-47.50"
        assert stock["value_difference"] == "-3800.00000000"


def draft_menu(db, draft_dir, *, client_id=CLIENT, file_id="fixture-file"):
    login = FakeFamilyLogin("AR", client_id)
    menu = M.build_project_menu(
        family_login=login, project_name="Arthur", family_alias="Arthur",
        login_account="AR", client_id=client_id, downloaded_db_path=db,
        verified_drive_sha256=sha256(db.read_bytes()).hexdigest(),
        official_drive_file_id=file_id, family12_downloaded_file_id=file_id,
        family12_draft_dir=draft_dir,
    )
    assert menu.select(12)["status"] == "LOGIN_REQUIRED"
    return menu, menu.login("synthetic-secret")


def answer(draft, text):
    return {"review_id": draft["review_id"], "revision": draft["revision"],
            "question": draft["next_question"]["key"], "answer": text}


def test_t09_reopen_and_keep_draft_without_writing_official_db(member_db, tmp_path):
    before = sha256(member_db.read_bytes()).hexdigest()
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    first_menu, first = draft_menu(member_db, folder)
    initial = first["result"]["draft"]
    change = answer(initial, "調整現金比例")
    updated = first_menu.select(12, payload=change)["result"]["draft"]
    assert updated["next_question"]["key"] == "retained"
    first_menu.select(15)

    resumed_menu, resumed = draft_menu(member_db, folder)
    assert resumed["result"]["draft"] == updated
    assert "已答的調整事項：調整現金比例\n有哪些" in resumed["result"]["text"]
    keep = answer(updated, "保留原債券")
    completed = resumed_menu.select(12, payload=keep)["result"]["draft"]
    assert completed["review_id"] == initial["review_id"]
    assert completed["retained"] == "保留原債券" and completed["stage"] == "READY_FOR_REVIEW"
    assert completed["next_question"] is None

    _, reopened = draft_menu(member_db, folder)
    assert reopened["result"]["draft"] == completed
    assert "已答的保留事項：保留原債券" in reopened["result"]["text"]
    assert sha256(member_db.read_bytes()).hexdigest() == before


def test_t09_duplicate_and_stale_answers_do_not_overwrite(member_db, tmp_path):
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    a_menu, a_open = draft_menu(member_db, folder)
    b_menu, b_open = draft_menu(member_db, folder)
    original = a_open["result"]["draft"]
    assert original == b_open["result"]["draft"]
    reply = answer(original, "只調整現金")
    saved = a_menu.select(12, payload=reply)["result"]["draft"]
    denied = b_menu.select(12, payload=dict(reply, answer="改股票"))
    assert denied["status"] == "REVIEW_ANSWER_CONFLICT"
    assert denied["result"]["draft"]["answers"] == saved["answers"]
    assert b_menu.select(12, payload=reply)["result"]["draft"] == saved

    retained = a_menu.select(12, payload=answer(saved, "保留債券"))["result"]["draft"]
    assert b_menu.select(12, payload=reply)["result"]["draft"] == retained


def test_t09_owner_binding_and_unknown_round(member_db, tmp_path):
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    a_menu, a_open = draft_menu(member_db, folder)
    original = a_open["result"]["draft"]
    reply = answer(original, "這是第一個來源的作答")
    a_menu.select(12, payload=reply)

    second = tmp_path / "other.db"
    second.write_bytes(member_db.read_bytes())
    other_id = "fam_" + "b" * 32
    with sqlite3.connect(second) as db:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
        for table in names:
            db.execute(f"UPDATE {table} SET client_id=?", (other_id,))
    b_menu, b_open = draft_menu(second, folder, client_id=other_id, file_id="other-file")
    assert b_open["result"]["draft"]["review_id"] != original["review_id"]
    out = b_menu.select(12, payload=reply)
    assert out["status"] == "REVIEW_ROUND_NOT_FOUND"
    assert "draft" not in out["result"] and "第一個來源" not in str(out)


def test_t09_preserves_original_target_after_update(member_db, tmp_path):
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    menu, first = draft_menu(member_db, folder)
    original = first["result"]["draft"]
    menu.select(12, payload=answer(original, "先保留這一輪"))

    with sqlite3.connect(member_db) as db:
        db.execute("UPDATE final_target_version SET version_no=5")
        db.execute("UPDATE final_target_allocation SET version_no=5")
    _, reopened = draft_menu(member_db, folder)
    resumed = reopened["result"]["draft"]
    assert resumed["review_id"] == original["review_id"]
    assert resumed["original_target"] == original["original_target"]
    assert resumed["target_changed"] is True
    assert resumed["answers"]["changes"] == "先保留這一輪"
    assert reopened["result"]["target"]["version"] == 5
