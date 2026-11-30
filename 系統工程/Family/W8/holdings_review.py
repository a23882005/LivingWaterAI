"""Select the verified target at the authenticated menu 12 entry."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from stat import S_ISREG
from uuid import uuid4


TARGET_KEYS = {"JO": "LONG_TERM", "AR": "LONG_TERM", "MOU": "MAIN", "LI": "LONG_TERM"}


def _date(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("TARGET_DATE_REQUIRES_TIMEZONE")
    return result


def _confirmed_target(snapshot, target_key, as_of):
    tables = snapshot["tables"]
    eligible = [
        row for row in tables["final_target_version"]
        if row["target_key"] == target_key and row["lifecycle_state"] == "CONFIRMED"
        and _date(row["confirmed_at_utc"]) <= as_of
    ]
    if not eligible:
        return None

    latest = max(eligible, key=lambda row: row["version_no"])
    version = latest["version_no"]
    allocations = [
        row for row in tables["final_target_allocation"]
        if row["target_key"] == target_key and row["version_no"] == version
    ]
    instruments = {row["instrument_key"]: row for row in tables["portfolio_instrument"]}
    keys = {row["instrument_key"] for row in allocations}
    if (
        latest["completeness_state"] != "COMPLETE"
        or type(version) is not int
        or version < 1
        or not allocations
        or len(keys) != len(allocations)
        or not keys <= instruments.keys()
        or any(row["allocation_state"] != "ACCEPTED"
               or type(row["weight_units"]) is not int or row["weight_units"] <= 0
               for row in allocations)
        or sum(row["weight_units"] for row in allocations) != 1_000_000
    ):
        raise ValueError("CONFIRMED_TARGET_INVALID")
    return {
        "source": "SQLITE",
        "target_key": target_key,
        "version": version,
        "rows": len(allocations),
        "confirmed_at_utc": latest["confirmed_at_utc"],
        "source_reference": latest.get("confirmation_source_ref"),
        "lines": [_target_line(row, instruments[row["instrument_key"]])
                  for row in sorted(allocations, key=lambda r: r["instrument_key"])],
    }


def _document_target(source, client_id, as_of, load_module):
    root = Path(__file__).resolve().parent
    roles = load_module(root / "family03_target.py", "family12_approved_roles")
    reader = load_module(root / "approved_target_input.py", "family12_approved_input")
    pack = roles.approved_framework(source, client_id, reader.build_approved_target_view)
    payload = pack["target"]["payload"]
    if _date(payload["confirmation_evidence"]["confirmed_at"]) > as_of:
        raise ValueError("APPROVED_DOCUMENT_NOT_EFFECTIVE")
    lines = payload["draft"]["target_lines"]
    if sum(Decimal(str(row["weight"]["value"])) for row in lines) != 1:
        raise ValueError("APPROVED_DOCUMENT_WEIGHT_INVALID")
    kinds = {"現金": "CASH", "cash": "CASH", "CASH": "CASH", "債券ETF": "BOND"}
    role_bindings = [
        roles.engine_role(row["instrument_id"], row["ticker"],
                          kinds.get(row["asset_type"], row["asset_type"]))
        for row in lines
    ]
    if len({role["instrument_id"] for role in role_bindings}) != len(lines):
        raise ValueError("APPROVED_DOCUMENT_ROLE_COLLISION")
    return {
        "source": "DOCUMENT",
        "target_key": "LONG_TERM",
        "version": payload["draft"]["original_allocation_version"],
        "target_hash": pack["target"]["target_hash"],
        "rows": len(lines),
        "role_bindings": role_bindings,
        "confirmed_at_utc": payload["confirmation_evidence"]["original_confirmed_at"],
        "effective_at_utc": payload["confirmation_evidence"]["confirmed_at"],
        "source_reference": pack["trusted_approved_target_source"]["source_reference"],
        "lines": [
            {
                "instrument_key": role["instrument_id"], "ticker": role["ticker"],
                "label": row["original_document_row"].split("|")[1].strip().replace("**", ""),
                "asset_type": row["asset_type"], "currency": role.get("currency"),
                "exchange": None, "weight_units": int(Decimal(str(row["weight"]["value"])) * 1_000_000),
                "account_key": None,
            }
            for role, row in zip(role_bindings, lines, strict=True)
        ],
    }


def entry_handler(entry, *, login_account, official_file_id, downloaded_file_id,
                  approved_target_source, load_module, valuation_provider=None,
                  draft_dir=None):
    """Bind to trusted source parameters. The chat payload cannot choose a file."""
    target_key = TARGET_KEYS[login_account]

    def review(payload):
        if payload and not _answer_request(payload):
            return {"status": "REVIEW_INPUT_NOT_SUPPORTED",
                    "text": "請沿選單 12 的當前題目作答。"}
        if payload and draft_dir is None:
            return {"status": "REVIEW_DRAFT_UNAVAILABLE",
                    "text": "目前無法保存這一輪，請稍後重新開啟選單 12。"}
        try:
            if not downloaded_file_id or downloaded_file_id != official_file_id:
                raise ValueError("DRIVE_FILE_ID_MISMATCH")
            snapshot = entry.current_snapshot()
            as_of = datetime.now(timezone.utc)
            selection = _confirmed_target(snapshot, target_key, as_of)
            if selection is None and login_account == "JO":
                if approved_target_source is None:
                    raise ValueError("APPROVED_DOCUMENT_SOURCE_REQUIRED")
                selection = _document_target(
                    approved_target_source, snapshot["client_id"], as_of, load_module
                )
        except (PermissionError, OSError, ValueError, TypeError, KeyError, AttributeError,
                RuntimeError, sqlite3.Error):
            return {"status": "REVIEW_SOURCE_PENDING", "text": "本戶資料來源待核對。"}
        if selection is None:
            return {"status": "INITIAL_03_REQUIRED",
                    "text": "請先用選單 03 建立並確認您的第一份全戶配置。",
                    "next_menu": 3}
        draft = None
        if draft_dir is not None:
            try:
                draft = _draft_progress(draft_dir, snapshot, login_account, official_file_id,
                                        selection, as_of, payload)
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                return {"status": "REVIEW_DRAFT_UNAVAILABLE",
                        "text": "目前無法讀回或保存這一輪，請稍後重新開啟選單 12。"}
            if draft is None:
                return {"status": "REVIEW_ROUND_NOT_FOUND",
                        "text": "找不到指定的健檢輪次。請重新開啟選單 12。"}
            if draft["conflict"]:
                return {"status": "REVIEW_ANSWER_CONFLICT", "draft": draft,
                        "text": "這一輪的內容已更新。請依目前題目作答。\n" + _render_draft(draft)}
        valuation = None
        if valuation_provider is not None:
            try:
                valuation = valuation_provider(snapshot)
            except (OSError, RuntimeError, ValueError):
                # Quotes are optional at entry. A provider failure must not hide targets.
                pass
        overview = _overview(snapshot, selection, as_of, valuation)
        result = {"status": "REVIEW_TARGET_READY", "target": selection,
                  "overview": overview, "text": _render_overview(selection, overview)}
        if draft is not None:
            result["draft"] = draft
            result["text"] += "\n\n" + _render_draft(draft)
        return result

    return review


def _target_line(row, instrument):
    return {
        "instrument_key": row["instrument_key"], "ticker": instrument.get("ticker"),
        "label": instrument.get("instrument_label"), "asset_type": instrument.get("instrument_type"),
        "currency": instrument.get("quote_currency"), "exchange": instrument.get("exchange_code"),
        "weight_units": row["weight_units"], "account_key": None,
    }


def _decimal(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return amount if amount.is_finite() else None


def _positions(tables, instruments):
    # current_snapshot already overlays sealed post-trade corrections and
    # explicit closures. Prefer its newest row per account and instrument.
    latest = {}
    for row in tables["portfolio_position"]:
        key = row["account_key"], row["instrument_key"]
        if key not in latest or row["as_of_utc"] > latest[key]["as_of_utc"]:
            latest[key] = row
    positions = []
    for (account, key), row in sorted(latest.items()):
        quantity = _decimal(row.get("quantity_decimal"))
        if quantity == 0:
            continue
        instrument = instruments.get(key, {})
        positions.append({
            "account_key": account, "instrument_key": key, "ticker": instrument.get("ticker"),
            "label": instrument.get("instrument_label"), "asset_type": instrument.get("instrument_type"),
            "currency": instrument.get("quote_currency"), "as_of_utc": row["as_of_utc"],
            "quantity": str(quantity) if quantity is not None else None,
            "source_reference": row.get("position_source_reference"),
            "status": "PENDING" if quantity is None or not instrument
            or instrument.get("identity_state", "KNOWN") != "KNOWN" else "HELD",
        })
    return positions


def _cash(tables):
    digits = {row["currency_code"]: row["minor_digits"] for row in tables["currency_registry"]
              if row["data_state"] == "VERIFIED"}
    latest = {}
    for row in tables["cash_balance_snapshot"]:
        key = row["account_key"], row["currency_code"]
        rank = row["as_of_utc"], row["version"], row["cash_snapshot_id"]
        if key not in latest or rank > latest[key][0]:
            latest[key] = rank, row
    cash = []
    for (account, currency), (_, row) in sorted(latest.items()):
        scale = digits.get(currency)
        amount = row.get("reported_cash_minor")
        settled, payable = row.get("normalized_settled_minor"), row.get("pending_payable_minor")
        valid = (row["data_state"] == "VERIFIED" and scale is not None
                 and all(type(value) is int for value in (amount, settled, payable)))
        reported = str(Decimal(amount).scaleb(-scale)) if amount is not None and scale is not None else None
        comparable = (Decimal(settled - payable).scaleb(-scale)
                      if valid else None)
        cash.append({
            "account_key": account, "currency": currency, "as_of_utc": row["as_of_utc"],
            "reported_amount": reported, "comparable_amount": str(comparable) if comparable is not None else None, "reported_basis": row["reported_cash_basis"],
            "status": "VERIFIED" if valid else "PENDING",
            "source_reference": row.get("source_reference"),
        })
    return cash


def _comparison(target, instruments, positions, cash):
    groups = {}
    document = target["source"] == "DOCUMENT"
    for line in target["lines"]:
        ticker = line["ticker"]
        is_cash = line["asset_type"] in {"CASH", "cash", "現金"} and (not ticker or not document)
        if is_cash:
            kind, key = "CASH", line["currency"]
        elif document:
            kind, key = "TICKER", ticker
        else:
            kind, key = "SECURITY", line["instrument_key"]
        group = groups.setdefault((kind, key), {
            "kind": kind, "key": key, "label": line["label"], "ticker": ticker,
            "weight_units": 0, "roles": [],
        })
        group["weight_units"] += line["weight_units"]
        group["roles"].append(line)

    for group in groups.values():
        kind, key = group["kind"], group["key"]
        if kind == "CASH":
            members = [row for row in cash if row["currency"] == key]
        elif kind == "SECURITY":
            members = [row for row in positions if row["instrument_key"] == key]
        else:
            matches = [instrument_key for instrument_key, row in instruments.items()
                       if row.get("ticker") == key]
            members = [row for row in positions if row["instrument_key"] in matches]
        group["current"] = members
        if (kind == "CASH" and not members) or (kind == "TICKER" and len(matches) > 1):
            group["status"] = "PENDING"
        elif any(row["status"] == "PENDING" for row in members):
            group["status"] = "PENDING"
        elif kind == "CASH":
            group["status"] = ("HELD_AND_TARGET" if any(Decimal(r["comparable_amount"]) != 0 for r in members)
                               else "TARGET_ONLY")
        else:
            group["status"] = "HELD_AND_TARGET" if members else "TARGET_ONLY"

    for row in positions:
        if any(row in group["current"] for group in groups.values()):
            continue
        if row["asset_type"] == "CASH" and ("CASH", row["currency"]) in groups:
            continue
        pending = row["status"] == "PENDING" or (document and not row["ticker"])
        group = groups.setdefault(("HOLDING", row["instrument_key"]), {
            "kind": "HOLDING", "key": row["instrument_key"], "label": row["label"], "ticker": row["ticker"],
            "weight_units": 0, "roles": [], "current": [],
            "status": "HOLDING_ONLY",
        })
        group["current"].append(row)
        if pending:
            group.update(status="PENDING", weight_units=None)
    for row in cash:
        if ("CASH", row["currency"]) in groups or _decimal(row["comparable_amount"]) == 0:
            continue
        group = groups.setdefault(("CASH_HOLDING", row["currency"]), {
            "kind": "CASH_HOLDING", "key": row["currency"], "label": f"{row['currency']} 現金",
            "ticker": None, "weight_units": 0, "roles": [], "current": [], "status": "HOLDING_ONLY",
        })
        group["current"].append(row)
        if row["status"] == "PENDING":
            group.update(status="PENDING", weight_units=None)
    return list(groups.values())


def _valuation(snapshot, positions, cash, accounts, source, as_of, groups):
    """Use optional trusted quotes and direct-to-base FX for a single dated run.

    The provider binds the run to the exact account snapshot and supplies
    prices by instrument key and FX by source currency.
    """
    def pending(reasons, stamp=None):
        return {"status": "PENDING", "as_of_utc": stamp, "currency": None,
                "total": None, "missing": sorted(reasons)}

    if not isinstance(source, dict) or not source:
        return pending({"缺同輪價格與匯率資料"})
    stamp = source.get("as_of_utc")
    try:
        when = _date(stamp)
    except (ValueError, TypeError, AttributeError):
        return pending({"估值日期未核對"})
    base = source.get("base_currency")
    if (source.get("client_id") != snapshot["client_id"]
            or source.get("source_db_sha256") != snapshot["source_sha256"]
            or when > as_of or not isinstance(base, str) or len(base) != 3
            or not base.isupper() or not base.isascii() or not base.isalpha()
            or not source.get("source_reference")):
        return pending({"估值來源或期間未核對"})
    prices, fx = source.get("prices"), source.get("fx")
    if not isinstance(prices, dict) or not isinstance(fx, dict):
        return pending({"缺同輪價格與匯率資料"}, stamp)

    missing = set()
    values = {}
    cash_accounts = {row["account_key"] for row in cash}
    if any(row["account_key"] not in cash_accounts for row in accounts
           if row.get("account_state") != "CLOSED"):
        missing.add("部分帳戶缺現金資料")

    def rate_for(currency, amount):
        if currency == base or amount == 0:
            return Decimal(1)
        rate = _decimal(fx.get(currency))
        if rate is None or rate <= 0:
            missing.add("缺同輪匯率")
            return None
        return rate

    for row in positions:
        if row["asset_type"] == "CASH":
            missing.add("帳本現金部位與現金餘額待對帳")
            continue
        price = prices.get(row["instrument_key"], {})
        amount = _decimal(price.get("amount")) if isinstance(price, dict) else None
        quantity = _decimal(row["quantity"])
        if (row["status"] != "HELD" or amount is None or amount <= 0 or quantity is None or not row["currency"]
                or price.get("currency") != row["currency"] or _date(row["as_of_utc"]) > when):
            missing.add("部分持倉缺同輪價格、股數或幣別")
            continue
        value = amount * quantity
        rate = rate_for(row["currency"], value)
        if rate is not None:
            values[id(row)] = value * rate

    for row in cash:
        # Reported net cash is usable as-is. Verified gross cash must first
        # exclude unsettled payables before it enters the comparable total.
        amount = _decimal(row.get("comparable_amount"))
        if row["status"] != "VERIFIED" or amount is None or _date(row["as_of_utc"]) != when:
            missing.add("部分現金缺同時點已核對餘額")
            continue
        rate = rate_for(row["currency"], amount)
        if rate is not None:
            values[id(row)] = amount * rate
    if missing or not values:
        return pending(missing or {"缺估值部位"}, stamp)
    total = sum(values.values())
    if total > 0:
        for group in groups:
            if group["status"] == "PENDING" or group["weight_units"] is None:
                continue
            current = sum((values[id(row)] for row in group["current"]), Decimal(0))
            ratio = current / total
            target_ratio = Decimal(group["weight_units"]).scaleb(-6)
            group["current_value"] = str(current)
            group["value_difference"] = str(current - total * target_ratio)
            group["current_percent"] = str((ratio * 100).quantize(Decimal("0.01")))
            group["difference_pp"] = str(((ratio - target_ratio) * 100).quantize(Decimal("0.01")))
    return {"status": "VERIFIED", "as_of_utc": stamp, "currency": base,
            "total": str(total), "missing": []}


def _overview(snapshot, target, as_of, valuation):
    tables = snapshot["tables"]
    instruments = {row["instrument_key"]: row for row in tables["portfolio_instrument"]}
    positions, cash = _positions(tables, instruments), _cash(tables)
    accounts = sorted(tables["portfolio_account"], key=lambda row: row["account_key"])
    holdings = _comparison(target, instruments, positions, cash)
    return {
        "target_denominator": "整戶目標（含現金）100%",
        "comparison": holdings,
        "accounts": [{"account_key": row["account_key"], "label": row.get("account_label"),
                      "currency": row.get("account_currency"), "as_of_utc": row.get("as_of_utc")}
                     for row in accounts],
        "positions": positions, "cash": cash, "valuation": _valuation(snapshot, positions, cash, accounts, valuation, as_of, holdings),
    }


STATUS_TEXT = {"PENDING": "待核對", "TARGET_ONLY": "有目標未持有",
               "HOLDING_ONLY": "有持有無目標", "HELD_AND_TARGET": "有持有、有目標"}


def _cell(value):
    if value is None:
        return "待核對"
    return str(value).replace("\n", " ").replace("|", "\\|")


def _percent(units):
    return f"{format(Decimal(units).scaleb(-4).normalize(), 'f')}%" if units is not None else "待核對"


def _render_overview(target, overview):
    confirmed = target.get("confirmed_at_utc")
    date_line = f"確認日 {_cell(confirmed)}" if confirmed else f"文件可查證自 {_cell(target.get('effective_at_utc'))}"
    text = [
        "### 持倉健檢｜整戶首屏",
        f"已確認目標：{_cell(target['version'])}（{_cell(target['target_key'])}）｜{date_line}",
        f"目標來源：{_cell(target.get('source_reference'))}｜目標比例分母：{overview['target_denominator']}",
        "",
        "| 標的／現金 | 目標比例 | 現況 | 目前比例 | 差距（百分點） | 目標帳戶 |",
        "| --- | ---: | --- | ---: | ---: | --- |",
    ]
    for group in overview["comparison"]:
        roles = group["roles"]
        name = group["ticker"] or group["label"] or group["key"]
        if group["ticker"] and group["label"] and group["label"] != group["ticker"] and len(roles) < 2:
            name = f"{group['ticker']}・{group['label']}"
        label = _cell(name)
        if len(roles) > 1:
            label += "（" + "、".join(f"{_cell(r['label'])} {_percent(r['weight_units'])}" for r in roles) + "）"
        if len(roles) == 1 and roles[0]["asset_type"] not in (None, "UNKNOWN"):
            label += f"（{_cell(roles[0]['asset_type'])}）"
        scope = "整戶目標，帳戶未指定" if roles else "—"
        current = group.get("current_percent")
        ratio = f"{current}%" if current is not None else "待核對"
        gap = _cell(group.get("difference_pp"))
        text.append(f"| {label} | {_percent(group['weight_units'])} | {STATUS_TEXT[group['status']]} | {ratio} | {gap} | {scope} |")

    text.extend(["", "| 帳戶／幣別 | 持倉或現金 | 股數／原幣金額 | 資料時間 |",
                 "| --- | --- | ---: | --- |"])
    accounts = {r["account_key"]: r for r in overview["accounts"]}
    cash_accounts = {row["account_key"] for row in overview["cash"]}
    for row in overview["positions"] + overview["cash"]:
        account = accounts.get(row["account_key"], {})
        account_name = account.get("label") or row["account_key"]
        item = row.get("ticker") or row.get("label") or ("現金" if "reported_amount" in row else row["instrument_key"])
        if "reported_amount" in row:
            basis = {"GROSS_BEFORE_PAYABLE": "未扣待付款", "NET_OF_PENDING_PAYABLE": "已扣待付款"}
            item = "現金（" + basis.get(row["reported_basis"], "口徑待核對") + "）"
        amount = row.get("quantity", row.get("reported_amount"))
        shown = _cell(amount)
        if row["status"] == "PENDING" and amount is not None:
            shown += "（待核對）"
        text.append(f"| {_cell(account_name)}／{_cell(row['currency'])} | {_cell(item)} | {shown} | {_cell(row['as_of_utc'])} |")
    for key, row in accounts.items():
        if key not in cash_accounts:
            text.append(f"| {_cell(row['label'] or key)}／{_cell(row['currency'])} | 缺現金紀錄 | 待核對 | — |")
    valuation = overview["valuation"]
    if valuation["status"] == "VERIFIED":
        text.extend(["", f"目前比例分母：整戶同幣估值 {_cell(valuation['currency'])} {_cell(valuation['total'])}（{_cell(valuation['as_of_utc'])}）。差距為目前比例減目標比例。"])
    else:
        text.extend(["", "整戶估值與金額差距待核對。原因為" + "、".join(valuation["missing"]) + "。"])
    return "\n".join(text)


QUESTIONS = {
    "changes": "這一輪，您想調整哪些標的、現金安排或比例？",
    "retained": "有哪些標的、帳戶安排或比例希望保留？",
}


def _answer_request(payload):
    return (
        set(payload) == {"review_id", "revision", "question", "answer"}
        and isinstance(payload["review_id"], str) and len(payload["review_id"]) == 32
        and type(payload["revision"]) is int and payload["revision"] >= 0
        and isinstance(payload["question"], str) and payload["question"] in QUESTIONS
        and isinstance(payload["answer"], str) and 0 < len(payload["answer"].strip()) <= 4000
    )


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _digest(value):
    return sha256(_canonical(value).encode()).hexdigest()


def _target_binding(target):
    facts = {key: target.get(key) for key in (
        "source", "target_key", "version", "target_hash", "confirmed_at_utc",
        "effective_at_utc", "source_reference",
    )}
    facts["fingerprint"] = _digest([facts, target["lines"]])
    return facts


def _draft_progress(folder, snapshot, account, file_id, target, as_of, payload):
    # Business draft only. The executor supplies a persistent private scope;
    # the official portfolio DB and login state are never opened for writing.
    directory = Path(folder).resolve(strict=True)
    if not directory.is_dir() or directory.stat().st_mode & 0o077:
        raise ValueError("PRIVATE_REVIEW_DIRECTORY_REQUIRED")
    owner = _digest([snapshot["client_id"], account, file_id])
    path = directory / ("menu12-" + owner + ".sqlite3")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        mode = os.fstat(fd).st_mode
        if not S_ISREG(mode) or mode & 0o077:
            raise ValueError("PRIVATE_REVIEW_FILE_REQUIRED")
    finally:
        os.close(fd)

    current_target = _target_binding(target)
    timestamp = as_of.isoformat(timespec="seconds")
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS draft (
            owner TEXT PRIMARY KEY, review_id TEXT NOT NULL, revision INTEGER NOT NULL,
            original_target TEXT NOT NULL, initial_db_sha256 TEXT NOT NULL, answers TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        row = db.execute("SELECT * FROM draft WHERE owner=?", (owner,)).fetchone()
        if row is None:
            if payload:
                return None
            row = (owner, uuid4().hex, 0, _canonical(current_target), snapshot["source_sha256"],
                   "{}", timestamp, timestamp)
            db.execute("INSERT INTO draft VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row)
        _, review_id, revision, original, original_snapshot, stored_answers, created, updated = row
        if payload and payload["review_id"] != review_id:
            return None

        original_target = json.loads(original)
        answers = json.loads(stored_answers)
        next_question = next((key for key in QUESTIONS if key not in answers), None)
        conflict = False
        if payload:
            key, answer = payload["question"], payload["answer"].strip()
            requested_revision = payload["revision"]
            replayed = (requested_revision < revision
                        and requested_revision == tuple(QUESTIONS).index(key)
                        and answers.get(key) == answer)
            if replayed:
                pass  # The previous reply already landed, so read back the same draft.
            elif payload["revision"] != revision or key != next_question:
                conflict = True
            else:
                answers[key] = answer
                revision += 1
                updated = timestamp
                db.execute("UPDATE draft SET revision=?, answers=?, updated_at=? WHERE owner=?",
                           (revision, _canonical(answers), updated, owner))
                next_question = next((key for key in QUESTIONS if key not in answers), None)
        return {
            "review_id": review_id, "revision": revision, "original_target": original_target,
            "original_snapshot_sha256": original_snapshot, "started_at_utc": created,
            "updated_at_utc": updated, "answers": answers, "retained": answers.get("retained"),
            "next_question": {"key": next_question, "text": QUESTIONS[next_question]} if next_question else None,
            "stage": "AWAITING_ANSWER" if next_question else "READY_FOR_REVIEW",
            "target_changed": original_target["fingerprint"] != current_target["fingerprint"],
            "conflict": conflict,
        }


def _render_draft(draft):
    text = ["#### 這一輪健檢"]
    if "changes" in draft["answers"]:
        text.append("已答的調整事項：" + _cell(draft["answers"]["changes"]))
    if draft["retained"] is not None:
        text.append("已答的保留事項：" + _cell(draft["retained"]))
    if draft["target_changed"]:
        text.append("正式目標已更新，已保留本輪原目標及作答。")
    question = draft["next_question"]
    text.append(question["text"] if question else "已收齊本輪作答。")
    return "\n".join(text)
