"""Menu 12 first-screen contract, through the authenticated project menu."""
from decimal import Decimal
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
            {"account_key": account, "instrument_key": key, "quantity_decimal": quantity, "as_of_utc": DATE,
             "position_source_reference": f"帳本-{account}"}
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
        db.execute("INSERT INTO portfolio_position VALUES (?, 'US', 'UNKNOWN', NULL, ?, '帳本-US')", (CLIENT, DATE))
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


def draft_menu(db, draft_dir, *, client_id=CLIENT, file_id="fixture-file", valuation=None,
               framework_producer=None, staging_dir=None, review_backend=None, lock_dir=None):
    login = FakeFamilyLogin("AR", client_id)
    menu = M.build_project_menu(
        family_login=login, project_name="Arthur", family_alias="Arthur",
        login_account="AR", client_id=client_id, downloaded_db_path=db,
        verified_drive_sha256=sha256(db.read_bytes()).hexdigest(),
        official_drive_file_id=file_id, family12_downloaded_file_id=file_id,
        family12_draft_dir=draft_dir, family12_valuation_provider=valuation,
        family12_framework_source_producer=framework_producer, mutation_staging_dir=staging_dir,
        review_writeback_backend=review_backend, review_writeback_lock_dir=lock_dir,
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


def round_evidence(snapshot, **extras):
    return dict(
        client_id=CLIENT, source_db_sha256=snapshot["source_sha256"],
        source_reference="同輪行情與核准股債分類", as_of_utc=DATE,
        base_currency="TWD", fx={"USD": "30"},
        prices={"STOCK": {"amount": "200", "currency": "TWD"},
                "EXTRA": {"amount": "50", "currency": "USD"}},
        **extras,
    )


def test_t10_reports_discrepancies_with_both_dated_sources(member_db):
    def evidence(snapshot):
        return round_evidence(snapshot, holdings_comparison={
            "source_reference": "截圖-01", "as_of_utc": "2026-11-26T08:00:00Z",
            "positions": [{"account_key": "TW", "instrument_key": "STOCK", "quantity": "8"},
                          {"account_key": "US", "instrument_key": "EXTRA", "quantity": "2"}],
        })

    result = entry(member_db, evidence)
    check = result["checks"]["holdings"]
    assert check["status"] == "DIFFERENT"
    different, consistent = check["items"]
    assert different["ledger"] == {"quantity": "5", "as_of_utc": DATE, "source_reference": "帳本-TW"}
    assert different["screenshot"] == {
        "quantity": "8", "as_of_utc": "2026-11-26T08:00:00Z", "source_reference": "截圖-01"}
    assert consistent["status"] == "MATCH"
    assert all(text in result["text"] for text in ("截圖-01", "帳本-TW", "台灣帳戶"))
    assert "成交、轉倉" in check["question"]


@pytest.mark.parametrize("uncertain", ["wrong_owner", "duplicate", "unknown_book_row"])
def test_t10_missing_or_untrusted_proof_does_not_invent_positions(member_db, uncertain):
    def evidence(snapshot):
        row = {"account_key": "TW", "instrument_key": "STOCK", "quantity": "8"}
        if uncertain == "unknown_book_row":
            row["instrument_key"] = "UNKNOWN"
        result = round_evidence(snapshot, holdings_comparison={
            "source_reference": "截圖證據", "as_of_utc": DATE,
            "positions": [row, row] if uncertain == "duplicate" else [row],
        })
        if uncertain == "wrong_owner":
            result["client_id"] = "other-household"
        return result

    result = entry(member_db, evidence)
    check = result["checks"]["holdings"]
    assert check["status"] == "PENDING"
    if uncertain == "unknown_book_row":
        assert check["items"][0]["ledger"]["quantity"] is None
    else:
        assert check["items"] == []


def test_t11_whole_account_and_equity_use_different_denominators(member_db):
    result = entry(member_db, lambda source: round_evidence(source, asset_classes={"EXTRA": "EQUITY"}))
    gap = result["checks"]["gap"]
    assert gap["whole"]["basis"] == "整戶（含現金）"
    assert gap["whole"]["denominator"] == "8000.00"
    assert gap["equity"]["basis"] == "股票桶（各自按股票合計）"
    assert gap["equity"]["current_denominator"] == "4000"
    assert gap["equity"]["target_denominator_units"] == 600000
    assert next(row for row in gap["whole"]["items"] if row["label"] == "ST")["difference_pp"] == "-47.50"
    assert next(row for row in gap["equity"]["items"] if row["label"] == "ST") == {
        "label": "ST", "current_percent": "25.00", "target_percent": "100.00", "difference_pp": "-75.00"}
    assert "各自股票桶為分母" in result["text"]
    assert gap["equity"]["classification_reference"] == "同輪行情與核准股債分類"


@pytest.mark.parametrize("classes", [{}, {"EXTRA": {"invalid": "EQUITY"}}])
def test_t11_an_etf_wrapper_does_not_imply_equity(member_db, classes):
    result = entry(member_db, lambda source: round_evidence(source, asset_classes=classes))
    gap = result["checks"]["gap"]
    assert gap["whole"]["denominator"] == "8000.00"
    assert gap["equity"]["items"] == [] and gap["equity"]["target_denominator_units"] is None
    assert "股債分類" in gap["question"]


@pytest.mark.parametrize("with_valuation", [True, False])
def test_t12_combines_different_accounts_once_and_keeps_trace(member_db, with_valuation):
    with sqlite3.connect(member_db) as db:
        db.executemany("INSERT INTO portfolio_position VALUES (?, ?, 'STOCK', ?, ?, ?)", [
            (CLIENT, "TW", "99", "2026-11-26T08:00:00Z", "歷史帳本"),
            (CLIENT, "US", "2", DATE, "帳本-US"),
        ])
    result = entry(member_db, round_evidence if with_valuation else None)
    check = result["checks"]["concentration"]
    positions = [row for row in check["positions"] if row["instrument_key"] == "STOCK"]
    assert len(positions) == 1
    item = positions[0]
    assert item["quantity"] == "7"
    assert [(row["account_key"], row["source_reference"]) for row in item["accounts"]] == [
        ("TW", "帳本-TW"), ("US", "帳本-US")]
    assert all(row["as_of_utc"] == DATE for row in item["accounts"])
    if with_valuation:
        assert item["market_value"] == "1400" and item["portfolio_percent"] == "16.67"
        assert check["denominator"] == "8400.00"
        assert [row["label"] for row in check["largest"]] == ["EX", "ST"]
        assert "ST 合計 7 股（台灣帳戶 5 股、美元帳戶 2 股）" in result["text"]
    else:
        assert check["largest"] == [] and item["portfolio_percent"] is None
        assert "匯率" in check["question"]


@pytest.mark.parametrize("available", [True, False])
def test_t13_reports_known_overlap_and_unknown_etf_coverage(member_db, available):
    with sqlite3.connect(member_db) as db:
        for key in ("FUND2", "FUND3"):
            db.execute("INSERT INTO portfolio_instrument VALUES (?,?,?,?,'USD','ETF')",
                       (CLIENT, key, key, key))
            db.execute("INSERT INTO portfolio_position VALUES (?,'US',?,'2',?,'帳本-US')",
                       (CLIENT, key, DATE))

    def evidence(snapshot):
        result = round_evidence(snapshot, etf_holdings={
            "EXTRA": {"holdings_date": "2026-11-25", "source_reference": "issuer-a",
                      "weights": {"ABC": "0.20", "DEF": "0.50"}},
            "FUND2": {"holdings_date": "2026-11-26", "source_reference": "issuer-b",
                      "weights": {"ABC": "0.40", "QRS": "0.60"}},
            "FUND3": {"holdings_date": "2999-01-01", "source_reference": "invalid",
                      "weights": {"ABC": "1"}},
        })
        result["prices"]["FUND2"] = {"amount": "25", "currency": "USD"}
        if available:
            result["prices"]["FUND3"] = {"amount": "5", "currency": "USD"}
        return result

    result = entry(member_db, evidence)
    check = result["checks"]["overlap"]
    assert check["status"] == "PARTIAL"
    overlap, = check["items"]
    assert overlap["constituent"] == "ABC"
    assert overlap["known_portfolio_percent"] == ("12.24" if available else None)
    assert [row["holdings_date"] for row in overlap["funds"]] == ["2026-11-25", "2026-11-26"]
    assert [row["status"] for row in check["funds"]] == ["PARTIAL", "KNOWN" if available else "PARTIAL", "PENDING"]
    assert "FUND3 的成分持股資料待核對" in result["text"]


def test_t14_document_roles_keep_one_physical_valuation():
    check = M._load(M.ROOT / "holdings_review.py", "work08_test_review")
    target = {
        "source": "DOCUMENT", "source_reference": "核准文件",
        "document_role_reasons": {"SGOV_BOND": "正式債券桶", "SGOV_DRY": "短期停泊"},
        "lines": [{"instrument_key": "SGOV_BOND", "ticker": "SGOV", "label": "債券用途",
                   "asset_type": "債券ETF", "currency": "USD", "weight_units": 32200},
                  {"instrument_key": "SGOV_DRY", "ticker": "SGOV", "label": "機動現金用途",
                   "asset_type": "cash", "currency": "USD", "weight_units": 100000}],
    }
    book = {"registered-sgov": {"ticker": "SGOV"}}
    positions = [{"instrument_key": "registered-sgov", "status": "HELD"}]
    comparison = check._comparison(target, book, positions, [])
    assert len(comparison) == 1 and comparison[0]["current"] == positions
    comparison[0]["current_value"] = "100"
    result = check._role_check(target, comparison, {"currency": "USD", "as_of_utc": DATE}, {})
    row, = result["items"]
    assert row["label"] == "SGOV" and row["current_value"] == "100"
    assert row["status"] == "KNOWN"
    assert [r["reason"] for r in row["roles"]] == ["正式債券桶", "短期停泊"]
    assert [r["target_weight_units"] for r in row["roles"]] == [32200, 100000]
    assert all("current_value" not in role for role in row["roles"])


def test_t14_unverified_role_is_marked_pending(member_db):
    result = entry(member_db, lambda s: round_evidence(s, position_roles={
        "STOCK": {"role": "長期股票", "reason": "符合核准用途", "source_reference": "用途原件"},
        "BOND": {"role": "穩定", "reason": "未提供來源"},
        "EXTRA": {"role": "衛星", "reason": "核准的持倉用途", "source_reference": "角色原件"},
    }))
    roles = result["checks"]["roles"]["items"]
    held = next(row for row in roles if row["label"] == "EX")
    assert held["roles"][0]["target_weight_units"] is None and held["status"] == "KNOWN"
    assert any(row["status"] == "KNOWN" and row["roles"][0]["source_reference"] == "用途原件" for row in roles)
    assert any(row["status"] == "PENDING" and row["roles"][0]["reason"] is None for row in roles)


@pytest.mark.parametrize("missing", [None, "gap", "window", "external_flow", "invalid_return"])
def test_t15_requires_exact_eligible_period_and_cash_flow_adjusted_data(member_db, missing):
    def evidence(snapshot):
        observed = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"]
        daily = dict(zip(observed, ["0", "0.20", "-0.25", "0.05"], strict=True))
        if missing == "gap":
            daily.pop(observed[2])
        elif missing == "invalid_return":
            daily[observed[2]] = "-1"
        return round_evidence(snapshot, portfolio_risk_series={
            "start_date": observed[0], "end_date": observed[-1] if missing != "window" else "2026-11-27",
            "currency": "TWD", "source_reference": "隔離測試報酬資料",
            "basis": "CASH_FLOW_ADJUSTED" if missing != "external_flow" else "RAW_BALANCE",
            "expected_dates": observed, "daily_returns": daily,
        })

    result = entry(member_db, evidence)
    risk = result["checks"]["portfolio_risk"]
    assert risk["source_reference"] == "隔離測試報酬資料"
    if missing is None:
        assert risk["status"] == "KNOWN" and risk["drawdown_percent"] == "-25.00"
        assert risk["daily_volatility_percent"] == "18.71" and risk["observations"] == 4
        assert "2026-11-23 至 2026-11-26" in result["text"]
        assert "每日波動 18.71%" in result["text"]
    else:
        assert risk["status"] == "PENDING"
        assert risk["drawdown_percent"] is None and risk["daily_volatility_percent"] is None
        assert "待核對" in result["text"]


def insert_fixture_rows(db, table, rows):
    fields = list(rows[0])
    for field in fields:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {field}")
    placeholders = ",".join("?" for _ in range(len(fields) + 1))
    db.executemany(f"INSERT INTO {table} VALUES ({placeholders})",
                   [(CLIENT, *(row[field] for field in fields)) for row in rows])


def test_t16_separates_settled_planned_and_confirmed_cash_reserves(member_db):
    with sqlite3.connect(member_db) as db:
        db.execute("UPDATE cash_balance_snapshot SET pending_payable_minor=5000 WHERE account_key='TW'")
        insert_fixture_rows(db, "funding_source", [
            {"source_id": key, "source_kind": "PLANNED_CONTRIBUTION",
             "source_state": "PLANNED" if key == "pending" else "CONFIRMED_IN_ACCOUNT",
             "account_key": "TW", "currency_code": "TWD", "amount_minor": 50000,
             "as_of_utc": DATE, "source_reference": key, "evidence_state": "VERIFIED"}
            for key in ("pending", "already-counted")
        ])
        insert_fixture_rows(db, "protected_funding_claim", [
            {"protection_key": key, "version_no": 1, "account_key": "TW", "currency_code": "TWD",
             "cash_as_of_utc": DATE, "effective_at_utc": DATE, "claim_action": "LOCK",
             "protection_kind": "LIVING_EXPENSE", "evidence_state": "VERIFIED",
             "overlap_mode": "ALREADY_IN_RESERVED", "amount_minor": 30000}
            for key in ("reserve", "unconfirmed")
        ])
        insert_fixture_rows(db, "protected_funding_confirmation", [
            {"protection_key": "reserve", "version_no": 1, "confirmed_at_utc": DATE,
             "confirmation_source_reference": "本人保留確認"}
        ])
    result = entry(member_db, round_evidence)
    cash = result["checks"]["cash_review"]
    twd, = [row for row in cash["settled"] if row["currency"] == "TWD"]
    assert twd["settled_amount"] == "1000.00" and twd["pending_payable"] == "50.00"
    assert twd["comparable_amount"] == "950.00"
    planned, = cash["planned"]
    protected, = cash["protected"]
    assert planned["amount"] == "500.00" and planned["source_reference"] == "pending"
    assert protected["amount"] == "300.00" and protected["source_reference"] == "本人保留確認"
    assert result["overview"]["valuation"]["total"] == "7950.00"
    assert "預定投入" in result["text"] and "保留給生活費" in cash["question"]


@pytest.mark.parametrize("condition", ["verified", "missing", "stocks_only"])
def test_t17_distinguishes_bond_evidence_and_not_applicable(member_db, condition):
    if condition == "stocks_only":
        with sqlite3.connect(member_db) as db:
            db.execute("DELETE FROM final_target_allocation WHERE instrument_key IN ('BOND','CASH_TWD')")
            db.execute("UPDATE final_target_allocation SET weight_units=1000000")

    def evidence(snapshot):
        facts = {"as_of_date": "2026-11-27", "source_reference": "債券說明",
                 "duration_years": "2.5", "credit_rating": "AAA",
                 "maturity_date": "2028-11-27", "currency": "USD"}
        if condition == "missing":
            facts.pop("credit_rating")
        return round_evidence(snapshot, asset_classes={"EXTRA": "EQUITY"}, bond_facts={"BOND": facts})

    checks = entry(member_db, evidence)["checks"]["bond_review"]
    if condition == "stocks_only":
        assert checks["status"] == "NOT_APPLICABLE" and checks["items"] == []
    else:
        row, = checks["items"]
        assert (row["duration_years"], row["currency"], row["maturity"], row["source_reference"]) == (
            "2.5", "USD", "2028-11-27", "債券說明")
        assert row["credit"] == ("AAA" if condition == "verified" else None)
        assert row["missing"] == ([] if condition == "verified" else ["credit"])
        assert checks["status"] == ("KNOWN" if condition == "verified" else "PENDING")


@pytest.mark.parametrize("condition", ["valid", "retention_conflict", "scope_mismatch", "incorrect_total"])
def test_t18_compares_all_three_allocations_and_rechecks_retained_weights(member_db, tmp_path, condition):
    candidate = {}

    def evidence(snapshot):
        return round_evidence(snapshot, adjusted_allocation=candidate)
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    menu, start = draft_menu(member_db, folder, valuation=evidence)
    first = start["result"]["draft"]
    second = menu.select(12, payload=answer(first, "更改股票與現金"))["result"]["draft"]
    ready = menu.select(12, payload=answer(second, "保留債券權重"))["result"]["draft"]
    weights = {"STOCK": 550000, "BOND": 300000, "CASH_TWD": 150000}
    if condition == "retention_conflict":
        weights.update(BOND=250000, CASH_TWD=200000)
    if condition == "incorrect_total":
        weights["STOCK"] += 1
    candidate.update(
        weights=weights, target_fingerprint=ready["original_target"]["fingerprint"],
        as_of_utc=DATE, source_reference="候選配置",
        retention={"review_id": ready["review_id"], "answer": ready["retained"],
                   "keep_keys": ["BOND"], "source_reference": "本人保留事項對照"},
    )
    if condition == "scope_mismatch":
        candidate["retention"]["review_id"] = first["review_id"] + "-wrong"
    output = menu.select(12)["result"]
    whole = output["checks"]["whole_allocation"]
    expected = {"valid": "VERIFIED", "retention_conflict": "RETENTION_CONFLICT",
                "scope_mismatch": "RETENTION_PENDING", "incorrect_total": "PENDING"}
    assert whole["status"] == expected[condition]
    assert whole["current_total_percent"] == "100%" and whole["original_total_units"] == 1000000
    assert whole["adjusted_total_units"] == (None if condition == "incorrect_total" else 1000000)
    if condition in ("valid", "retention_conflict"):
        bond, = whole["retention"]
        assert bond["unchanged"] is (condition == "valid")
        assert ("目前 | 原目標 | 調整後" in output["text"]) == (condition == "valid")


def completed_suggestion_round(member_db, tmp_path, proposal, *, quotes=True, stage=False):
    def evidence(snapshot):
        if quotes:
            return round_evidence(snapshot, suggestion_intent=proposal)
        return {"client_id": CLIENT, "source_db_sha256": snapshot["source_sha256"],
                "source_reference": "本戶已核輸入", "as_of_utc": DATE,
                "suggestion_intent": proposal}

    folder = tmp_path / "suggestion"
    folder.mkdir(mode=0o700, exist_ok=True)
    menu, start = draft_menu(member_db, folder, valuation=evidence, staging_dir=folder if stage else None)
    first = start["result"]["draft"]
    second = menu.select(12, payload=answer(first, "核對本輪目標"))["result"]["draft"]
    final = menu.select(12, payload=answer(second, "保留債券權重"))["result"]["draft"]
    proposal.update(review_id=final["review_id"], revision=final["revision"],
                    target_fingerprint=final["original_target"]["fingerprint"],
                    as_of_utc=DATE, source_reference="本輪確認的建議來源",
                    retention={"review_id": final["review_id"], "answer": final["retained"],
                               "keep_keys": ["BOND"], "source_reference": "本人保留事項對照"})
    return menu, folder, evidence, final


def test_t19_review_complete_keeps_the_original_confirmed_target(member_db, tmp_path):
    before = sha256(member_db.read_bytes()).hexdigest()
    proposal = {"mode": "KEEP"}
    menu, folder, evidence, draft = completed_suggestion_round(member_db, tmp_path, proposal)
    output = menu.select(12)["result"]
    suggestion = output["suggestion"]
    assert suggestion["kind"] == "KEEP_TARGET" and suggestion["missing"] == []
    assert suggestion["original_target"] == draft["original_target"]
    assert suggestion["review_id"] == draft["review_id"] and suggestion["adoption_status"] == "NOT_ADOPTED"
    assert "沿用原正式目標" in output["text"]
    _, reopened = draft_menu(member_db, folder, valuation=evidence)
    assert reopened["result"]["suggestion"] == suggestion
    assert sha256(member_db.read_bytes()).hexdigest() == before


def test_t20_changes_one_target_and_named_balance_preserves_every_other_weight(member_db, tmp_path):
    before = sha256(member_db.read_bytes()).hexdigest()
    proposal = {"mode": "SINGLE_CHANGE", "instrument_key": "STOCK",
                "balancing_key": "CASH_TWD", "weight_units": 550001}
    menu, _, _, draft = completed_suggestion_round(member_db, tmp_path, proposal)
    output = menu.select(12)["result"]
    suggestion = output["suggestion"]
    assert suggestion["kind"] == "COMPLETE_PREVIEW"
    assert suggestion["weight_units"] == {"STOCK": 550001, "CASH_TWD": 149999, "BOND": 300000}
    assert sum(suggestion["weight_units"].values()) == 1000000
    assert suggestion["retention"] == [{"instrument_key": "BOND", "original_weight_units": 300000,
                                        "adjusted_weight_units": 300000, "unchanged": True}]
    assert "目前 | 原目標 | 調整後" in output["text"] and "與原目標差距" in output["text"]
    assert suggestion["review_id"] == draft["review_id"]
    assert suggestion["valuation_source_reference"] == "同輪行情與核准股債分類"

    proposal["weight_units"] = 549999
    newer = menu.select(12)["result"]["suggestion"]
    assert newer["suggestion_version"] == suggestion["suggestion_version"] + 1
    assert newer["content_fingerprint"] != suggestion["content_fingerprint"]
    assert newer["weight_units"] == {"STOCK": 549999, "CASH_TWD": 150001, "BOND": 300000}
    assert sha256(member_db.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("missing", ["valuation", "balance", "retention", "round"])
def test_t21_direction_only_saves_missing_evidence_without_adoption(member_db, tmp_path, missing):
    proposal = {"mode": "SINGLE_CHANGE", "instrument_key": "STOCK",
                "balancing_key": "CASH_TWD", "weight_units": 550000}
    menu, folder, evidence, draft = completed_suggestion_round(
        member_db, tmp_path, proposal, quotes=missing != "valuation")
    if missing == "balance":
        proposal.pop("balancing_key")
    elif missing == "retention":
        proposal.update(weight_units=650000, balancing_key="BOND")
    elif missing == "round":
        proposal["review_id"] = "wrong-review"
    output = menu.select(12)["result"]
    suggestion = output["suggestion"]
    assert suggestion["kind"] == "DIRECTION_ONLY" and suggestion["adoption_status"] == "NOT_ADOPTED"
    assert suggestion["review_id"] == draft["review_id"]
    assert not {"weight_units", "comparison", "adopt_action"} & suggestion.keys()
    assert "目前 | 原目標 | 調整後" not in output["text"]
    expected = {"valuation": "缺同輪價格與匯率", "balance": "用來平衡",
                "retention": "保留事項衝突", "round": "合計 100%"}
    assert any(expected[missing] in value for value in suggestion["missing"])
    _, reopened = draft_menu(member_db, folder, valuation=evidence)
    assert reopened["result"]["suggestion"] == suggestion
    single_db, = folder.glob("*.sqlite3")
    with sqlite3.connect(single_db) as stored:
        record = stored.execute(
            "SELECT fingerprint FROM suggestions WHERE review_id=? AND version=?",
            (draft["review_id"], suggestion["suggestion_version"]),
        ).fetchone()
    assert record == (suggestion["content_fingerprint"],)


def framework_case():
    import json
    from pathlib import Path

    fixture = Path(__file__).resolve().parents[2] / "W5/tests/fixtures/c7"
    def read(pattern):
        path, = fixture.glob(pattern)
        return json.loads(path.read_text().replace("qa-client", CLIENT))

    canonical = read("*CANONICAL_INPUT*")
    work6 = read("*WORK6_SOURCE*")
    # Synthetic holdings in member_db are worth 8,000 TWD at the same timestamp.
    capital = canonical["capital_context"]["total_investment_amount"]
    basis = {"amount": 8000, "currency": "TWD", "as_of": DATE}
    capital.update(basis)
    work6["drift_snapshot"]["denominator"].update(basis)
    work6["final_target"]["snapshot"]["denominator"].update(basis)
    canonical["v70_asset_framework"]["source_reference_ids"].append("SRC_CLIENT")
    canonical["source_references"][0]["source_reference"] = "confirmed-requirement-fixture"
    return {"canonical_input": canonical, "work6_result": work6,
            "funding_context": read("*FUNDING_CONTEXT*"), "evaluated_at": DATE}


def start_framework_round(member_db, tmp_path, change):
    inputs = {}
    folder = tmp_path / "framework"
    folder.mkdir(mode=0o700)
    def evidence(snapshot):
        return round_evidence(snapshot, **inputs)

    menu, opened = draft_menu(member_db, folder, valuation=evidence)
    draft = opened["result"]["draft"]
    second = menu.select(12, payload=answer(draft, change))["result"]["draft"]
    final = menu.select(12, payload=answer(second, "保留債券權重"))["result"]["draft"]
    binding = {"review_id": final["review_id"], "revision": final["revision"],
               "target_fingerprint": final["original_target"]["fingerprint"]}
    inputs["suggestion_intent"] = {**binding, "mode": "KEEP", "source_reference": "prior-intent"}
    inputs["framework_recheck"] = {
        **binding, "framework_run_id": "qa-run-3", "change_types": [change],
        "source_reference": "confirmed-requirement-fixture", "c7_source": framework_case(),
    }
    return menu, folder, evidence, inputs, final


@pytest.mark.parametrize("change", ["investment_horizon", "withdrawal", "risk_tolerance"])
def test_t22_original_engine_rejoins_same_round(member_db, tmp_path, change):
    before = sha256(member_db.read_bytes()).hexdigest()
    menu, folder, _, inputs, draft = start_framework_round(member_db, tmp_path, change)
    result = menu.select(12)["result"]
    completed = result["framework_recheck"]
    assert completed["status"] == "RECHECKED", completed
    assert completed["work7_snapshot_id"] and len(completed["result_fingerprint"]) == 64
    assert completed["integrated_asset_framework"]["value_state"] == "KNOWN"
    basis = completed["account_valuation"]
    assert Decimal(basis["total"]) == 8000
    assert basis["currency"] == "TWD" and basis["as_of_utc"] == DATE
    assert completed["change_types"] == [change] and completed["review_id"] == draft["review_id"]
    assert result["draft"] == draft and result["target"]["version"] == 4
    assert result["suggestion"]["kind"] == "DIRECTION_ONLY"  # Prior intent was for the old inputs.
    inputs["suggestion_intent"]["framework_result_fingerprint"] = completed["result_fingerprint"]
    fresh = menu.select(12)["result"]
    assert fresh["suggestion"]["kind"] == "KEEP_TARGET"
    assert fresh["suggestion"]["framework_recheck"] == completed
    assert menu.select(12)["result"]["suggestion"] == fresh["suggestion"]
    _, reopened = draft_menu(member_db, folder)
    assert reopened["result"]["framework_recheck"] == completed
    assert reopened["result"]["draft"] == draft
    assert sha256(member_db.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("problem", ["missing", "amount", "owner", "requirement", "engine", "stale_round"])
def test_t22_pending_rejects_unbound_or_incomplete_recheck(member_db, tmp_path, problem):
    menu, folder, evidence, inputs, draft = start_framework_round(member_db, tmp_path, "withdrawal")
    notice = inputs["framework_recheck"]
    source = notice["c7_source"]
    if problem == "missing":
        notice.pop("c7_source")
    elif problem == "amount":
        source["canonical_input"]["capital_context"]["total_investment_amount"]["amount"] = 4_000_000
    elif problem == "owner":
        source["canonical_input"]["identity"]["client_id"] = "another-client"
    elif problem == "requirement":
        notice["source_reference"] = "unbound-requirement"
    elif problem == "engine":
        source["canonical_input"]["v70_asset_framework"]["freshness"] = "STALE"
    else:
        notice["review_id"] = "different-review"

    result = menu.select(12)["result"]
    assert result["draft"] == draft
    if problem == "stale_round":
        assert "framework_recheck" not in result
        assert result["suggestion"]["kind"] == "KEEP_TARGET"
    else:
        recheck = result["framework_recheck"]
        assert recheck["status"] == "PENDING" and recheck["missing"]
        assert "result_fingerprint" not in recheck
        assert result["suggestion"]["kind"] == "DIRECTION_ONLY"
        _, reopened = draft_menu(member_db, folder)
        assert reopened["result"]["framework_recheck"] == recheck

        notice.update(c7_source=framework_case(), source_reference="confirmed-requirement-fixture")
        _, repaired = draft_menu(member_db, folder, valuation=evidence)
        assert repaired["result"]["framework_recheck"]["status"] == "RECHECKED"
        assert repaired["result"]["draft"] == draft


def test_t22_trusted_executor_receives_same_round_inputs(member_db, tmp_path):
    folder = tmp_path / "framework"
    folder.mkdir(mode=0o700)
    seen = []

    def produce(snapshot, draft, valuation):
        assert snapshot["client_id"] == CLIENT
        assert Decimal(valuation["total"]) == 8000
        seen.append(draft["review_id"])
        return {
            "review_id": draft["review_id"], "revision": draft["revision"],
            "target_fingerprint": draft["original_target"]["fingerprint"],
            "framework_run_id": "qa-run-3", "change_types": ["withdrawal"],
            "source_reference": "confirmed-requirement-fixture", "c7_source": framework_case(),
        }

    menu, opened = draft_menu(member_db, folder, valuation=round_evidence, framework_producer=produce)
    draft = opened["result"]["draft"]
    second = menu.select(12, payload=answer(draft, "提前一年開始提領"))["result"]["draft"]
    result = menu.select(12, payload=answer(second, "保留原債券比例"))["result"]
    assert seen == [draft["review_id"]]
    assert result["framework_recheck"]["status"] == "RECHECKED"
    assert result["draft"]["review_id"] == draft["review_id"]


def confirmation_round(member_db, tmp_path):
    proposal = {"mode": "SINGLE_CHANGE", "instrument_key": "STOCK",
                "balancing_key": "CASH_TWD", "weight_units": 550000}
    menu, folder, evidence, draft = completed_suggestion_round(member_db, tmp_path, proposal)
    prepared = menu.select(12)["result"]
    assert prepared["confirmation"]["status"] == "REVIEW_CONFIRMATION_AVAILABLE"
    return menu, folder, evidence, draft, proposal, prepared["confirmation"]["action"]


def test_t23_exact_preview_can_be_confirmed_once_and_replayed(member_db, tmp_path):
    before = member_db.read_bytes()
    menu, folder, evidence, _, _, action = confirmation_round(member_db, tmp_path)
    checked = menu.select(12, payload=action)
    assert checked["status"] == "REVIEW_PREVIEW_CONFIRMED"
    event = checked["result"]["confirmation"]["event"]
    assert event["review_id"] == action["review_id"]
    assert event["suggestion_version"] == action["suggestion_version"]
    assert event["content_fingerprint"] == action["content_fingerprint"]
    assert event["target_fingerprint"] == action["target_fingerprint"]
    assert event["snapshot_sha256"] == sha256(before).hexdigest()
    reopened, _ = draft_menu(member_db, folder, valuation=evidence)
    assert reopened.select(12, payload=action)["result"]["confirmation"]["event"] == event
    assert member_db.read_bytes() == before
    stored, = folder.glob("*.sqlite3")
    with sqlite3.connect(stored) as db:
        assert db.execute("SELECT COUNT(*) FROM preview_confirmations").fetchone() == (1,)


def test_t23_new_suggestion_displays_differences_and_requires_fresh_confirmation(member_db, tmp_path):
    menu, _, _, _, proposal, old_action = confirmation_round(member_db, tmp_path)
    proposal["weight_units"] = 540000
    refreshed = menu.select(12)["result"]
    assert refreshed["confirmation"]["status"] == "REVIEW_RECONFIRM_REQUIRED"
    rejected = menu.select(12, payload=old_action)
    assert rejected["status"] == "REVIEW_RECONFIRM_REQUIRED"
    confirmation = rejected["result"]["confirmation"]
    assert confirmation == refreshed["confirmation"] and "event" not in confirmation
    changes = confirmation["differences"]
    stock, = [row for row in changes["weights"] if row["instrument_key"] == "STOCK"]
    assert (stock["kind"], stock["previous_units"], stock["current_units"]) == ("建議", 550000, 540000)
    assert changes["previous_target"] == changes["current_target"]
    assert "重新確認這一版建議" in rejected["result"]["text"]
    assert menu.select(12, payload=confirmation["action"])["status"] == "REVIEW_PREVIEW_CONFIRMED"


def test_t23_new_official_target_reviews_updated_weights_in_same_round(member_db, tmp_path):
    _, folder, evidence, draft, proposal, old_action = confirmation_round(member_db, tmp_path)
    with sqlite3.connect(member_db) as db:
        db.execute("INSERT INTO final_target_version SELECT client_id, target_key, 5, lifecycle_state, "
                   "completeness_state, confirmed_at_utc, 'history-5' FROM final_target_version")
        db.execute("INSERT INTO final_target_allocation SELECT client_id, target_key, 5, instrument_key, "
                   "CASE instrument_key WHEN 'STOCK' THEN 580000 WHEN 'CASH_TWD' THEN 120000 ELSE weight_units END, "
                   "allocation_state FROM final_target_allocation")
    before = member_db.read_bytes()
    new_menu, opened = draft_menu(member_db, folder, valuation=evidence)
    stale = new_menu.select(12, payload=old_action)
    assert stale["status"] == "REVIEW_RECONFIRM_REQUIRED" and stale["result"]["confirmation"]["action"] is None
    assert stale["result"]["suggestion"]["kind"] == "DIRECTION_ONLY"
    proposal["target_fingerprint"] = opened["result"]["draft"]["current_target"]["fingerprint"]
    refreshed = new_menu.select(12, payload=old_action)
    assert refreshed["status"] == "REVIEW_RECONFIRM_REQUIRED"
    result = refreshed["result"]
    assert result["draft"]["review_id"] == draft["review_id"]
    assert result["draft"]["answers"] == draft["answers"]
    assert result["draft"]["original_target"] == draft["original_target"]
    assert result["suggestion"]["kind"] == "COMPLETE_PREVIEW"
    changes = result["confirmation"]["differences"]
    assert changes["snapshot_changed"]
    assert (changes["previous_target"]["version"], changes["current_target"]["version"]) == (4, 5)
    stock, = [row for row in changes["weights"] if row["instrument_key"] == "STOCK"]
    assert (stock["kind"], stock["previous_units"], stock["current_units"]) == ("正式目標", 600000, 580000)
    assert "正式目標版本 4 → 5" in result["text"]
    assert new_menu.select(12, payload=result["confirmation"]["action"])["status"] == "REVIEW_PREVIEW_CONFIRMED"
    assert member_db.read_bytes() == before


@pytest.mark.parametrize("field", ["target_fingerprint", "content_fingerprint", "snapshot_sha256", "suggestion_version"])
def test_t23_mismatched_confirmation_cannot_create_event(member_db, tmp_path, field):
    menu, _, _, _, _, action = confirmation_round(member_db, tmp_path)
    tampered = dict(action)
    tampered[field] = action[field] + 1 if field == "suggestion_version" else "f" * 64
    result = menu.select(12, payload=tampered)
    assert result["status"] == "REVIEW_CONFIRMATION_MISMATCH"
    assert "event" not in result["result"]["confirmation"]


def test_t23_login_is_required_for_preview_confirmation(member_db, tmp_path):
    menu, _, _, _, _, action = confirmation_round(member_db, tmp_path)
    menu.select(15)
    assert menu.select(12, payload=action)["status"] == "LOGIN_REQUIRED"


def test_t23_book_revision_alone_requires_fresh_confirmation(member_db, tmp_path):
    menu, folder, evidence, draft, _, action = confirmation_round(member_db, tmp_path)
    assert menu.select(12, payload=action)["status"] == "REVIEW_PREVIEW_CONFIRMED"
    with sqlite3.connect(member_db) as db:
        db.execute("PRAGMA user_version=7")

    refreshed, _ = draft_menu(member_db, folder, valuation=evidence)
    response = refreshed.select(12, payload=action)
    assert response["status"] == "REVIEW_RECONFIRM_REQUIRED"
    assert response["result"]["draft"]["review_id"] == draft["review_id"]
    confirmation = response["result"]["confirmation"]
    assert "event" not in confirmation
    changes = confirmation["differences"]
    assert changes["snapshot_changed"] and changes["previous_target"] == changes["current_target"]
    assert changes["weights"] == []
    assert refreshed.select(12, payload=confirmation["action"])["status"] == "REVIEW_PREVIEW_CONFIRMED"



def stage_review_to_save(member_db, tmp_path):
    folder = tmp_path / "review-draft"
    folder.mkdir(mode=0o700)
    menu, first = draft_menu(member_db, folder, staging_dir=folder)
    draft = first["result"]["draft"]
    save = {"action": "save_review", "review_id": draft["review_id"]}
    assert menu.select(12, payload=save)["status"] == "REVIEW_SAVE_UNAVAILABLE"
    second = menu.select(12, payload=answer(draft, "核對整戶配置"))["result"]["draft"]
    completed = menu.select(12, payload=answer(second, "保留債券"))["result"]
    assert completed["save_action"] == save
    return menu, folder, save


@pytest.mark.parametrize("complete_preview", [False, True])
def test_t24_save_review_preserves_all_formal_targets(member_db, tmp_path, complete_preview):
    from pathlib import Path
    from shutil import copyfile

    before = member_db.read_bytes()
    if complete_preview:
        menu, _, _, _ = completed_suggestion_round(member_db, tmp_path, {
            "mode": "SINGLE_CHANGE", "instrument_key": "STOCK",
            "balancing_key": "CASH_TWD", "weight_units": 550000,
        }, stage=True)
        preview = menu.select(12)["result"]
        assert preview["confirmation"]["status"] == "REVIEW_CONFIRMATION_AVAILABLE"
        save = preview["save_action"]
    else:
        menu, _, save = stage_review_to_save(member_db, tmp_path)
    response = menu.select(12, payload=save)
    assert response["status"] == "DB_WRITEBACK_REQUIRED"
    staged = response["result"]
    plan, record = staged["writeback_plan"], staged["business_result"]
    bridge = M._load(M.ROOT / "on_demand_drive_io.py", "test_review_writeback")
    writer = bridge.OnDemandWriteback(bridge.Binding("AR", CLIENT, "fixture-file", "Arthur"), lambda: "AR")
    backup = copyfile(member_db, tmp_path / "separate_backup.db")
    fresh = copyfile(member_db, tmp_path / "separate_fresh_read.db")
    allowed = writer.authorize_update(plan, fresh, backup, "distinct-backup-id",
                                      candidate_file_uri=plan["candidate"]["path"], local_upload_supported=True)
    assert allowed == {"status": "SHARED_REVIEW_WRITER_REQUIRED"}
    downloaded = copyfile(Path(plan["candidate"]["path"]), tmp_path / "fresh_readback.db")
    verified = writer.verify_readback(plan, downloaded, "fixture-file", record["readback_checks"])
    assert verified["status"] == "PERSISTED_REMOTE_VERIFIED" and verified["field_checks"] == 3
    reader = M._load(M.ROOT.parent / "W5" / "family_input.py", "test_review_reader")
    before_view = reader.read_snapshot(member_db, expected_client_id=CLIENT)
    after_view = reader.read_snapshot(downloaded, expected_client_id=CLIENT)
    assert before_view["holdings_reviews"] == {}
    assert before_view["tables"] == after_view["tables"]
    saved = after_view["holdings_reviews"][save["review_id"]]
    assert saved["record"]["adoption_status"] == "NOT_ADOPTED"
    assert saved["record"]["checked_target"]["version"] == 4
    assert len(saved["record"]["original_target"]["lines"]) == 3
    expected = "COMPLETE_PREVIEW" if complete_preview else "DIRECTION_ONLY"
    assert saved["record"]["suggestion"]["kind"] == expected
    assert saved["record"]["answers"]["retained"].startswith("保留債券")
    assert member_db.read_bytes() == before


def test_t26_resend_reads_official_receipt_without_original_draft(member_db, tmp_path):
    from pathlib import Path
    from shutil import copyfile

    menu, _, save = stage_review_to_save(member_db, tmp_path)
    first = menu.select(12, payload=save)["result"]
    repeat = menu.select(12, payload=save)["result"]
    keys = ("review_id", "operation_id", "receipt_id")
    assert all(first["business_result"][key] == repeat["business_result"][key] for key in keys)
    assert repeat["status"] == "DB_WRITEBACK_REQUIRED"

    downloaded = copyfile(Path(first["writeback_plan"]["candidate"]["path"]), tmp_path / "fresh_readback.db")
    original_bytes = downloaded.read_bytes()
    bridge = M._load(M.ROOT / "on_demand_drive_io.py", "test_review_retry_writeback")
    writer = bridge.OnDemandWriteback(bridge.Binding("AR", CLIENT, "fixture-file", "Arthur"), lambda: "AR")
    backup = copyfile(member_db, tmp_path / "retry_backup.db")
    assert writer.authorize_update(repeat["writeback_plan"], downloaded, backup, "distinct-backup-id") == {
        "status": "SHARED_REVIEW_WRITER_REQUIRED",
    }
    # A reopened project has no old working files or even a staging directory.
    reopened, _ = draft_menu(downloaded, None)
    saved = reopened.select(12, payload=save)
    assert saved["status"] == "REVIEW_SAVED"
    again = reopened.select(12, payload=save)
    assert saved == again
    receipt = saved["result"]["receipt"]
    assert all(receipt[key] == first["business_result"][key] for key in keys)
    assert receipt["saved_at_utc"] == first["business_result"]["saved_at_utc"]
    with sqlite3.connect(downloaded) as db:
        assert db.execute("SELECT COUNT(*) FROM holdings_review_record").fetchone() == (1,)
    assert "writeback_plan" not in again["result"]
    assert downloaded.read_bytes() == original_bytes


def test_t26_different_file_cannot_replay_saved_receipt(member_db, tmp_path):
    from pathlib import Path
    from shutil import copyfile

    menu, folder, save = stage_review_to_save(member_db, tmp_path)
    first = menu.select(12, payload=save)["result"]
    downloaded = copyfile(Path(first["writeback_plan"]["candidate"]["path"]), tmp_path / "fresh_readback.db")
    assert menu.select(12, payload={"action": "save_review", "review_id": "a" * 32})["status"] == "REVIEW_ROUND_NOT_FOUND"
    other, _ = draft_menu(downloaded, folder, file_id="different-file")
    response = other.select(12, payload=save)
    assert response["status"] == "REVIEW_SOURCE_PENDING"
    assert "receipt" not in response["result"]


@pytest.fixture
def adoption_round(member_db, tmp_path):
    with sqlite3.connect(member_db) as db:
        for table, columns in {
            "final_target_version": ("previous_version_no", "origin_kind", "origin_source_kind",
                                     "origin_source_ref", "created_at_utc", "confirmed_by", "confirmation_source_kind"),
            "final_target_allocation": ("allocation_source_kind", "allocation_source_ref", "created_at_utc"),
        }.items():
            for column in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
    proposal = {"mode": "SINGLE_CHANGE", "instrument_key": "STOCK",
                "balancing_key": "CASH_TWD", "weight_units": 550000}
    menu, folder, evidence, _ = completed_suggestion_round(member_db, tmp_path, proposal, stage=True)
    screen = menu.select(12)["result"]
    return menu, folder, evidence, proposal, screen


def test_t25_explicit_adoption_adds_exactly_one_formal_target_version(member_db, tmp_path, adoption_round):
    from shutil import copyfile

    menu, _, _, _, screen = adoption_round
    before = member_db.read_bytes()
    confirmed = menu.select(12, payload=screen["confirmation"]["action"])
    assert confirmed["status"] == "REVIEW_PREVIEW_CONFIRMED"
    assert member_db.read_bytes() == before
    response = menu.select(12, payload=screen["adopt_action"])
    assert response["status"] == "DB_WRITEBACK_REQUIRED"
    stage = response["result"]
    plan = stage["writeback_plan"]
    business = stage["business_result"]
    receipt = business["receipt"]
    assert (receipt["previous_version"], receipt["version"], receipt["target_key"]) == (4, 5, "LONG_TERM")
    assert receipt["confirmation"]["event"] == "ADOPT_PREVIEW"
    assert receipt["confirmation"]["confirmation_id"] != confirmed["result"]["confirmation"]["event"]["confirmation_id"]
    bridge = M._load(M.ROOT / "on_demand_drive_io.py", "test_adoption_writeback")
    writer = bridge.OnDemandWriteback(bridge.Binding("AR", CLIENT, "fixture-file", "Arthur"), lambda: "AR")
    backup = copyfile(member_db, tmp_path / "distinct_backup.db")
    remote = copyfile(member_db, tmp_path / "fresh_remote.db")
    permitted = writer.authorize_update(plan, remote, backup, "backup-id", candidate_file_uri=plan["candidate"]["path"],
                                        local_upload_supported=True)
    assert permitted == {"status": "SHARED_REVIEW_WRITER_REQUIRED"}
    copyfile(plan["candidate"]["path"], remote)
    checked = writer.verify_readback(plan, remote, "fixture-file", business["readback_checks"])
    assert checked["status"] == "PERSISTED_REMOTE_VERIFIED" and checked["field_checks"] == 8
    with sqlite3.connect(remote) as db:
        assert db.execute("SELECT version_no, previous_version_no FROM final_target_version ORDER BY version_no").fetchall() == [
            (4, None), (5, 4)]
    assert member_db.read_bytes() == before
    fresh, _ = draft_menu(remote, None)
    assert fresh.select(12)["result"]["target"]["version"] == 5


def test_t25_stale_or_direction_only_adoption_never_stages_target(member_db, adoption_round):
    menu, folder, _, proposal, old = adoption_round
    proposal["weight_units"] = 530000
    newer = menu.select(12, payload=old["adopt_action"])
    assert newer["status"] == "REVIEW_RECONFIRM_REQUIRED"
    assert "adopt_action" in newer["result"]
    proposal.pop("balancing_key")
    incomplete = menu.select(12, payload=newer["result"]["adopt_action"])
    assert incomplete["status"] == "REVIEW_RECONFIRM_REQUIRED"
    assert "adopt_action" not in incomplete["result"]
    assert not list(folder.glob("w8-candidate-*.db"))


def test_t27_adoption_resend_reads_original_receipt_after_book_changed(member_db, tmp_path, adoption_round):
    from shutil import copyfile

    menu, _, _, _, preview = adoption_round
    action = preview["adopt_action"]
    first = menu.select(12, payload=action)["result"]
    second = menu.select(12, payload=action)["result"]
    receipt = first["business_result"]["receipt"]
    assert second["business_result"]["receipt"] == receipt
    remote = copyfile(first["writeback_plan"]["candidate"]["path"], tmp_path / "published.db")
    before = remote.read_bytes()
    fresh, _ = draft_menu(remote, None)
    replay = fresh.select(12, payload=action)
    assert replay["status"] == "REVIEW_ADOPTED"
    assert replay["result"]["receipt"] == receipt and "writeback_plan" not in replay["result"]
    saved = fresh.select(12, payload={"action": "save_review", "review_id": action["review_id"]})
    assert saved["result"]["receipt"]["adoption_status"] == "ADOPTED"
    mismatch = fresh.select(12, payload={**action, "content_fingerprint": "f" * 64})
    assert mismatch["status"] == "REVIEW_ALREADY_ADOPTED"
    with sqlite3.connect(remote) as db:
        assert db.execute("SELECT COUNT(*) FROM final_target_version").fetchone() == (2,)
        assert db.execute("SELECT COUNT(*) FROM holdings_review_adoption").fetchone() == (1,)
    assert remote.read_bytes() == before



def test_t27_receipt_requires_the_matching_formal_target(member_db, tmp_path, adoption_round):
    from shutil import copyfile

    menu, _, _, _, preview = adoption_round
    action = preview["adopt_action"]
    staged = menu.select(12, payload=action)["result"]
    remote = copyfile(staged["writeback_plan"]["candidate"]["path"], tmp_path / "invalid.db")
    with sqlite3.connect(remote) as db:
        db.execute("UPDATE final_target_allocation SET weight_units=1 WHERE version_no=5 AND instrument_key='STOCK'")
    fresh, _ = draft_menu(remote, None)
    result = fresh.select(12, payload=action)
    assert result["status"] == "REVIEW_SOURCE_PENDING"
    assert "receipt" not in result["result"]



def test_t28_menu_recovers_adoption_after_commit_response_lost(member_db, tmp_path, adoption_round):
    from test_on_demand_drive_io import ReviewBackend

    _, folder, evidence, _, screen = adoption_round
    lock_dir = tmp_path / "shared"
    lock_dir.mkdir(mode=0o700)
    backend = ReviewBackend("fixture-file", member_db.read_bytes())
    backend.fail_write_ack = True
    menu, _ = draft_menu(member_db, folder, valuation=evidence, staging_dir=folder,
                         review_backend=backend, lock_dir=lock_dir)
    action = screen["adopt_action"]
    first = menu.select(12, payload=action)
    assert first["status"] == "REVIEW_WRITEBACK_PENDING"
    assert first["result"]["resume_action"] == action
    assert "receipt" not in first["result"] and backend.writes == 1

    remote = tmp_path / "actual_drive_fetch.db"
    remote.write_bytes(backend.read("fixture-file"))
    reopened, _ = draft_menu(remote, None)
    replay = reopened.select(12, payload=action)
    assert replay["status"] == "REVIEW_ADOPTED"
    assert replay["result"]["receipt"]["version"] == 5
    with sqlite3.connect(remote) as db:
        assert db.execute("SELECT COUNT(*) FROM holdings_review_adoption").fetchone() == (1,)
    assert backend.writes == 1
