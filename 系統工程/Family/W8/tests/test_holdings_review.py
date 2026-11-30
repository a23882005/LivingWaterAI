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
