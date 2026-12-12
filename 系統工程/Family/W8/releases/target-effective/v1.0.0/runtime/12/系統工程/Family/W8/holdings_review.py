"""Select the verified target at the authenticated menu 12 entry."""
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal, DecimalException, InvalidOperation
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sqlite3
from stat import S_ISREG
from statistics import stdev
from uuid import uuid4


TARGET_KEYS = {"JO": "LONG_TERM", "AR": "LONG_TERM", "MOU": "MAIN", "LI": "LONG_TERM"}


def _date(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("TARGET_DATE_REQUIRES_TIMEZONE")
    return result


def _confirmed_target(snapshot, target_key, as_of):
    tables = snapshot["tables"]
    spec = spec_from_file_location("family12_target_effective", Path(__file__).with_name("target_effective.py"))
    clock = module_from_spec(spec)
    spec.loader.exec_module(clock)
    latest = clock.active_target_versions(tables["final_target_version"], as_of,
                                           client_id=snapshot["client_id"], target_key=target_key).get(target_key)
    if latest is None:
        return None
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
        "effective_at_utc": latest.get("effective_at_utc"),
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
    kinds = {"現金": "CASH", "cash": "CASH", "CASH": "CASH", "債券ETF": "BOND",
             "債券": "BOND", "股票ETF": "ETF", "股票": "STOCK", "EQUITY": "STOCK"}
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
        "document_roles": [
            {"instrument_key": binding["instrument_id"], "id": row["instrument_id"], "ticker": row["ticker"],
             "kind": kinds.get(row["asset_type"], row["asset_type"]),
             "reference": pack["trusted_approved_target_source"]["source_reference"] + " "
             + pack["trusted_approved_target_source"]["source_sha256"]}
            for binding, row in zip(role_bindings, lines, strict=True)
        ],
        "document_role_reasons": {
            role["instrument_id"]: row["original_document_row"].strip().rstrip("|").rsplit("|", 1)[-1].strip()
            for role, row in zip(role_bindings, lines, strict=True)
        },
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
                  draft_dir=None, framework_runner=None, framework_source_producer=None,
                  review_stager=None, adoption_stager=None):
    """Bind to trusted source parameters. The chat payload cannot choose a file."""
    target_key = TARGET_KEYS[login_account]

    def review(payload):
        confirmation = payload if _confirmation_request(payload) else None
        save = _review_save_request(payload)
        adopt = confirmation is not None and payload["action"] == "adopt_preview"
        if payload and confirmation is None and not save and not _answer_request(payload):
            return {"status": "REVIEW_INPUT_NOT_SUPPORTED",
                    "text": "請沿選單 12 的當前題目作答。"}
        if payload and not save and not adopt and draft_dir is None:
            return {"status": "REVIEW_DRAFT_UNAVAILABLE",
                    "text": "目前無法保存這一輪，請稍後重新開啟選單 12。"}
        try:
            if not downloaded_file_id or downloaded_file_id != official_file_id:
                raise ValueError("DRIVE_FILE_ID_MISMATCH")
            snapshot = entry.current_snapshot()
            if adopt:
                adopted = snapshot.get("holdings_review_adoptions", {}).get(payload["review_id"])
                if adopted:
                    if adopted["file_id"] != official_file_id:
                        raise ValueError("HOLDINGS_ADOPTION_RECEIPT_SOURCE_MISMATCH")
                    if adopted["binding"] != {name: payload[name] for name in CONFIRMATION_FIELDS}:
                        return {"status": "REVIEW_ALREADY_ADOPTED", "text": "這一輪已有採用紀錄，請核對原收據。"}
                    return {"status": "REVIEW_ADOPTED", "receipt": adopted,
                            "text": f"已從本戶帳本讀回正式目標第 {adopted['version']} 版與採用收據。"}
                if draft_dir is None or adoption_stager is None:
                    return {"status": "REVIEW_ADOPTION_UNAVAILABLE", "text": "請重新開啟本戶健檢以續辦採用。"}
            if save:
                receipt = snapshot.get("holdings_reviews", {}).get(payload["review_id"])
                if receipt is not None:
                    if receipt["record"]["file_id"] != official_file_id:
                        raise ValueError("HOLDINGS_REVIEW_RECEIPT_SOURCE_MISMATCH")
                    adoption = snapshot.get("holdings_review_adoptions", {}).get(payload["review_id"])
                    return _saved_review_result(receipt, adoption if adoption and adoption["file_id"] == official_file_id else None)
                if draft_dir is None or review_stager is None:
                    return {"status": "REVIEW_SAVE_UNAVAILABLE", "text": "目前缺少本戶健檢保存資料。"}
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
            if draft is None or (confirmation and confirmation["review_id"] != draft["review_id"]):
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
        evidence = _review_evidence(snapshot, valuation, as_of)
        if (framework_source_producer is not None and draft
                and draft["stage"] == "READY_FOR_REVIEW"):
            # The trusted executor maps the member's answers to confirmed changes
            # and supplies the newly reviewed V70 and Work6 inputs, if available.
            try:
                notice = framework_source_producer(snapshot, draft, overview["valuation"])
            except (OSError, RuntimeError, ValueError):
                notice = None
            if notice is not None:
                evidence = {**evidence, "framework_recheck": notice}
        try:
            recheck = _framework_recheck(draft_dir, snapshot, login_account, official_file_id,
                                         draft, evidence, overview["valuation"], as_of, framework_runner)
        except (OSError, TypeError, ValueError, sqlite3.Error):
            return {"status": "REVIEW_DRAFT_UNAVAILABLE",
                    "text": "目前無法保存資產框架重核，請稍後重新開啟選單 12。"}
        intent = _suggestion_intent(evidence, draft, selection)
        issue = None
        if recheck:
            fingerprint = recheck.get("result_fingerprint")
            if not fingerprint or not intent or intent.get("framework_result_fingerprint") != fingerprint:
                intent = None
            candidate = evidence.get("adjusted_allocation")
            if (not fingerprint or not isinstance(candidate, dict)
                    or candidate.get("framework_result_fingerprint") != fingerprint):
                evidence = {k: v for k, v in evidence.items() if k != "adjusted_allocation"}
            issue = recheck.get("missing") or "請依重核結果核對本輪調整與保留事項。"

        if intent and intent["mode"] == "SINGLE_CHANGE":
            candidate = _single_change(selection, intent)
            evidence = {**evidence, "adjusted_allocation": candidate}
            if candidate is None:
                issue = "須核對調整標的、目標比例及用來平衡的原目標項目。"
        checks = _holdings_checks(snapshot, selection, overview, evidence, as_of, draft)
        suggestion = _suggestion(snapshot, selection, overview, checks, evidence, intent, issue, draft)
        confirmation_result = None
        if suggestion is not None:
            if recheck:
                suggestion["framework_recheck"] = recheck
            try:
                suggestion, confirmation_result = _remember_suggestion(
                    draft_dir, snapshot, login_account, official_file_id, draft, suggestion, confirmation, as_of)
            except (OSError, ValueError, sqlite3.Error):
                return {"status": "REVIEW_DRAFT_UNAVAILABLE",
                        "text": "目前無法保存建議，請稍後重新開啟選單 12。"}
        result = {"status": "REVIEW_TARGET_READY", "target": selection,
                  "overview": overview, "checks": checks,
                  "text": _render_overview(selection, overview) + "\n\n"
                  + _render_checks(checks, suggestion)}
        if suggestion is not None:
            result["suggestion"] = suggestion
            result["text"] += "\n\n" + _render_suggestion(suggestion)
        adopted = adopt and confirmation_result and confirmation_result["status"] == "REVIEW_PREVIEW_CONFIRMED"
        if save or adopted:
            if suggestion is None:
                return {"status": "REVIEW_SAVE_UNAVAILABLE", "draft": draft,
                        "text": "請先完成本輪作答，再保存健檢。"}
            record = {
                "review_id": draft["review_id"], "file_id": official_file_id,
                "snapshot_sha256": snapshot["source_sha256"],
                "adoption_status": "NOT_ADOPTED", "answers": draft["answers"],
                "started_at_utc": draft["started_at_utc"], "checked_at_utc": as_of.isoformat(timespec="seconds"),
                "original_target": draft["original_target"], "checked_target": selection,
                "checks": checks, "suggestion": suggestion,
            }
            try:
                staged = adoption_stager(record, confirmation_result["event"]) if adopted else review_stager(record)
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                return {"status": "REVIEW_ADOPTION_UNAVAILABLE" if adopted else "REVIEW_SAVE_UNAVAILABLE",
                        "text": "請重新讀取本戶帳本後續辦。"}
            writeback = staged.get("writeback_result")
            if writeback is not None:
                status = writeback["status"]
                if status == "PERSISTED_REMOTE_VERIFIED":
                    receipt = staged["business_result"].get("receipt", staged["business_result"])
                    if not adopted:
                        receipt = {key: receipt[key] for key in (
                            "review_id", "operation_id", "receipt_id", "saved_at_utc", "adoption_status",
                        )}
                    return {"status": "REVIEW_ADOPTED" if adopted else "REVIEW_SAVED",
                            "receipt": receipt, "writeback_result": writeback,
                            "text": "已寫回本戶帳本並核對收據。"}
                detail = {
                    "BACKUP": "備份尚未核對完成，這一輪已保留。",
                    "WRITE": "寫入回覆中斷，請先從原帳本查收據。",
                    "VERIFY_READBACK": "帳本讀回尚未核對完成，請從原帳本查收據及目標版本。",
                }.get(writeback["stage"], "本輪已保留，請先重讀原帳本。")
                text = ("帳本已有更新，請從本輪重開並讀取最新版本。"
                        if status == "REVIEW_WRITEBACK_CONFLICT" else detail)
                return {"status": status, "writeback_result": writeback,
                        "resume_action": payload, "text": text}
            return {**staged, "status": "DB_WRITEBACK_REQUIRED",
                    "text": ("正式目標新版已備妥，交由共用寫入流程備份並核對收據。" if adopted
                             else "健檢已備妥，交由共用寫入流程備份並核對收據。")}
        if suggestion is not None and review_stager is not None:
            result["save_action"] = {"action": "save_review", "review_id": draft["review_id"]}
        if confirmation_result:
            result["confirmation"] = confirmation_result
            if adoption_stager is not None and confirmation_result.get("action"):
                result["adopt_action"] = {**confirmation_result["action"], "action": "adopt_preview"}
                result["text"] += "\n\n您也可選擇「採用為我的正式目標」。"
            result["text"] += "\n\n" + _render_confirmation(confirmation_result)
            if confirmation:
                result["status"] = confirmation_result["status"]
        elif confirmation:
            result["status"] = "REVIEW_CONFIRMATION_UNAVAILABLE"
            result["text"] += "\n\n請完成本輪作答並查看完整建議。"
        if recheck:
            result["framework_recheck"] = recheck
            result["text"] += "\n\n" + (
                "已沿原資產框架重核，接回這一輪健檢。" if recheck["status"] == "RECHECKED"
                else recheck["missing"])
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
            "settled_amount": _minor_display(settled, scale) if valid else None,
            "pending_payable": _minor_display(payable, scale) if valid else None,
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
    prices by instrument key and FX by source currency. The same bound
    source can include asset_classes by key and dated holdings_comparison
    data with a screenshot reference and normalized account/position rows.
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
            or when > as_of or not source.get("source_reference")):
        return pending({"估值來源或期間未核對"})
    prices, fx = source.get("prices"), source.get("fx")
    if not isinstance(prices, dict) or not isinstance(fx, dict):
        return pending({"缺同輪價格與匯率資料"}, stamp)
    if not isinstance(base, str) or len(base) != 3 or not base.isupper() or not base.isascii() or not base.isalpha():
        return pending({"估值基準幣別未核對"}, stamp)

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
    for row in positions:
        row["market_value_base"] = str(values[id(row)])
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
            "total": str(total), "missing": [], "source_reference": source["source_reference"]}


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


def _review_save_request(payload):
    return (payload.keys() == {"action", "review_id"} and payload["action"] == "save_review"
            and isinstance(payload["review_id"], str) and len(payload["review_id"]) == 32
            and all(c in "0123456789abcdef" for c in payload["review_id"]))


def _saved_review_result(saved, adoption):
    status = adoption["adoption_status"] if adoption else saved["record"]["adoption_status"]
    return {"status": "REVIEW_SAVED",
            "receipt": {key: saved[key] for key in ("review_id", "operation_id", "receipt_id", "saved_at_utc")}
            | {"adoption_status": status},
            "text": "已從本戶帳本讀回健檢收據。這筆保存只記錄健檢。"}


CONFIRMATION_FIELDS = ("review_id", "target_fingerprint", "suggestion_version",
                       "content_fingerprint", "snapshot_sha256")


def _confirmation_request(payload):
    return (
        payload.keys() == {"action", *CONFIRMATION_FIELDS}
        and payload["action"] in ("confirm_preview", "adopt_preview")
        and type(payload["suggestion_version"]) is int and payload["suggestion_version"] > 0
        and all(isinstance(payload[key], str)
                and len(payload[key]) == (32 if key == "review_id" else 64)
                and all(c in "0123456789abcdef" for c in payload[key])
                for key in CONFIRMATION_FIELDS if key != "suggestion_version")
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


def _draft_location(folder, client_id, account, file_id):
    # Business draft only. The executor supplies a persistent private scope;
    # the official portfolio DB and login state are never opened for writing.
    directory = Path(folder).resolve(strict=True)
    if not directory.is_dir() or directory.stat().st_mode & 0o077:
        raise ValueError("PRIVATE_REVIEW_DIRECTORY_REQUIRED")
    owner = _digest([client_id, account, file_id])
    path = directory / ("menu12-" + owner + ".sqlite3")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        mode = os.fstat(fd).st_mode
        if not S_ISREG(mode) or mode & 0o077:
            raise ValueError("PRIVATE_REVIEW_FILE_REQUIRED")
    finally:
        os.close(fd)

    return path, owner


def _draft_progress(folder, snapshot, account, file_id, target, as_of, payload):
    path, owner = _draft_location(folder, snapshot["client_id"], account, file_id)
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
            row = (owner, uuid4().hex, 0, _canonical({**current_target, "lines": target["lines"]}), snapshot["source_sha256"],
                   "{}", timestamp, timestamp)
            db.execute("INSERT INTO draft VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row)
        _, review_id, revision, original, original_snapshot, stored_answers, created, updated = row
        if payload and payload["review_id"] != review_id:
            return None

        original_target = json.loads(original)
        if "lines" not in original_target and original_target["fingerprint"] == current_target["fingerprint"]:
            original_target["lines"] = target["lines"]
            db.execute("UPDATE draft SET original_target=? WHERE owner=?", (_canonical(original_target), owner))
        answers = json.loads(stored_answers)
        next_question = next((key for key in QUESTIONS if key not in answers), None)
        conflict = False
        if "question" in payload:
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
            "current_target": current_target,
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


def _review_evidence(snapshot, source, as_of):
    if (not isinstance(source, dict) or source.get("client_id") != snapshot["client_id"]
            or source.get("source_db_sha256") != snapshot["source_sha256"]
            or not isinstance(source.get("source_reference"), str) or not source["source_reference"].strip()):
        return {}
    try:
        return source if _date(source.get("as_of_utc")) <= as_of else {}
    except (TypeError, AttributeError, ValueError):
        return {}


def _position_check(positions, evidence, as_of):
    screenshot = evidence.get("holdings_comparison")
    if not isinstance(screenshot, dict):
        return {"status": "PENDING", "items": [],
                "question": "若要核對帳本差異，請提供含日期、帳戶及股數的持倉截圖。"}
    reference = screenshot.get("source_reference")
    stamp = screenshot.get("as_of_utc")
    rows = screenshot.get("positions")
    try:
        if not isinstance(reference, str) or not reference.strip() or _date(stamp) > as_of:
            raise ValueError("SCREENSHOT_EVIDENCE_NOT_READY")
    except (TypeError, AttributeError, ValueError):
        rows = None
    if not isinstance(rows, list) or not rows:
        return {"status": "PENDING", "items": [],
                "question": "請補齊截圖的日期、來源、帳戶和持倉明細。"}

    by_key = {(row["account_key"], row["instrument_key"]): row for row in positions}
    used, results = set(), []
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = row.get("account_key"), row.get("instrument_key")
        quantity = _decimal(row.get("quantity"))
        if (not all(isinstance(part, str) and part for part in key)
                or key in used or quantity is None):
            return {"status": "PENDING", "items": [],
                    "question": "請先核對截圖上的帳戶、標的與股數是否唯一且完整。"}
        used.add(key)
        official = by_key.get(key, {})
        expected = _decimal(official.get("quantity")) if official.get("status") == "HELD" else None
        status = "PENDING" if expected is None else "MATCH" if expected == quantity else "DIFFERENT"
        results.append({
            "status": status, "account_key": key[0], "instrument_key": key[1],
            "label": official.get("ticker") or official.get("label") or key[1],
            "ledger": {"quantity": str(expected) if expected is not None else None,
                       "as_of_utc": official.get("as_of_utc"), "source_reference": official.get("source_reference")},
            "screenshot": {"quantity": str(quantity), "as_of_utc": stamp, "source_reference": reference},
        })
    if len(results) != len(rows):
        return {"status": "PENDING", "items": [], "question": "請補齊截圖持倉明細。"}
    status = ("DIFFERENT" if any(row["status"] == "DIFFERENT" for row in results)
              else "PENDING" if any(row["status"] == "PENDING" for row in results) else "MATCH")
    return {"status": status, "items": results, "question":
            "請確認兩個時間點間是否有成交、轉倉或其他股數變動。" if status != "MATCH" else None}


_EQUITY_TYPES = {"STOCK", "EQUITY", "股票", "股票ETF"}
_OTHER_TYPES = {"BOND", "CASH", "債券", "債券ETF", "現金", "cash"}


def _equity_group(group, classes):
    if group["kind"] in {"CASH", "CASH_HOLDING"}:
        return False

    def classification(row):
        kind = row["asset_type"]
        if kind in _EQUITY_TYPES:
            return True
        if kind in _OTHER_TYPES:
            return False
        # An ETF wrapper alone does not establish its underlying asset class.
        trusted = classes.get(row["instrument_key"])
        return True if trusted == "EQUITY" else False if trusted in ("BOND", "CASH", "OTHER") else None

    # Document roles govern its target weight, while booked positions govern
    # the current bucket. Preserve the SGOV cash/bond split outside equities.
    target = {classification(row) for row in group["roles"]}
    current = {classification(row) for row in group["current"]}
    return (next(iter(target)) if len(target) == 1 else False if not target else None,
            next(iter(current)) if len(current) == 1 else False if not current else None)


def _percent_of(numerator, denominator):
    return (numerator / denominator * 100).quantize(Decimal("0.01"))


def _gap_check(comparison, valuation, evidence, target):
    rows = [{
        "label": group["ticker"] or group["label"] or group["key"],
        "current_percent": group.get("current_percent"),
        "target_percent": _percent(group["weight_units"]),
        "difference_pp": group.get("difference_pp"),
    } for group in comparison]
    whole = {"basis": "整戶（含現金）", "as_of_utc": valuation.get("as_of_utc"), "items": rows,
             "source_reference": valuation.get("source_reference"), "denominator": valuation.get("total")}
    source = evidence.get("asset_classes")
    classes = source if isinstance(source, dict) else {}
    candidates = []
    question = None
    for group in comparison:
        if group["kind"] in {"CASH", "CASH_HOLDING"}:
            continue
        asset_target, asset_now = _equity_group(group, classes)
        if (asset_target is None or asset_now is None or group["status"] == "PENDING"
                or (group["roles"] and group["current"] and asset_target != asset_now)):
            question = "請補齊標的的股債分類或持倉對應，再核對股票桶比例。"
            break
        if asset_target or asset_now:
            candidates.append((group, asset_target, asset_now))
    if any(asset_now and group.get("current_value") is None for group, _, asset_now in candidates):
        question = question or "請補同輪價格、匯率與現金餘額，以核對股票桶比例。"

    equity = {"basis": "股票桶（各自按股票合計）", "items": [], "current_denominator": None,
              "target_denominator_units": None, "source_reference": valuation.get("source_reference"),
              "classification_reference": evidence.get("source_reference") if classes else None}
    if question is None:
        current_total = sum((Decimal(g["current_value"]) for g, _, now in candidates if now), Decimal(0))
        target_total = sum(g["weight_units"] for g, t, _ in candidates if t)
        if current_total <= 0 or target_total <= 0:
            question = "目前或目標沒有可比較的股票桶分母。"
        else:
            equity.update(current_denominator=str(current_total), target_denominator_units=target_total)
            for group, t, now in candidates:
                current = (Decimal(group["current_value"]) / current_total) if now else Decimal(0)
                desired = Decimal(group["weight_units"] if t else 0) / Decimal(target_total)
                equity["items"].append({"label": group["ticker"] or group["label"] or group["key"],
                                        "current_percent": str(_percent_of(current, 1)),
                                        "target_percent": str(_percent_of(desired, 1)),
                                        "difference_pp": str(_percent_of(current - desired, 1))})
    return {"whole": whole, "equity": equity, "question": question,
            "target_reference": target.get("source_reference")}


def _concentration(positions, valuation):
    combined = {}
    for row in positions:
        key = row["instrument_key"]
        entry = combined.setdefault(key, {"instrument_key": key, "label": row["ticker"] or row["label"] or key,
                                          "accounts": [], "quantity": None, "market_value": None,
                                          "portfolio_percent": None})
        entry["accounts"].append({
            "account_key": row["account_key"], "quantity": row["quantity"], "as_of_utc": row["as_of_utc"],
            "source_reference": row["source_reference"], "currency": row["currency"],
            "market_value": row.get("market_value_base"),
        })
    total = _decimal(valuation.get("total"))
    ranked = []
    for entry in combined.values():
        accounts = entry["accounts"]
        if all(row["quantity"] is not None for row in accounts):
            entry["quantity"] = str(sum(Decimal(row["quantity"]) for row in accounts))
        if total is not None and total > 0 and all(row["market_value"] is not None for row in accounts):
            amount = sum(Decimal(row["market_value"]) for row in accounts)
            entry["market_value"] = str(amount)
            entry["portfolio_percent"] = str(_percent_of(amount, total))
            ranked.append(entry)
    ranked.sort(key=lambda row: (-Decimal(row["market_value"]), row["instrument_key"]))
    return {"basis": "整戶（含現金）", "currency": valuation.get("currency"),
            "denominator": valuation.get("total"), "as_of_utc": valuation.get("as_of_utc"),
            "source_reference": valuation.get("source_reference"),
            "positions": list(combined.values()), "largest": ranked[:3],
            "question": "前三大持倉的比例符合您的安排嗎？" if ranked else
                        "請補同輪市值與匯率，再比較跨帳戶集中度。"}


def _holdings_checks(snapshot, target, overview, evidence, as_of, draft=None):
    positions, valuation = overview["positions"], overview["valuation"]
    checks = {
        "holdings": _position_check(positions, evidence, as_of),
        "gap": _gap_check(overview["comparison"], valuation, evidence, target),
        "concentration": _concentration(positions, valuation),
        "overlap": _etf_overlap(positions, valuation, evidence, as_of.date()),
        "roles": _role_check(target, overview["comparison"], valuation, evidence),
        "portfolio_risk": _risk_check(evidence, as_of.date()),
        "cash_review": _cash_review(snapshot["tables"], overview["cash"], as_of),
        "bond_review": _bond_review(overview["comparison"], evidence, as_of.date()),
        "whole_allocation": _whole_allocation(snapshot["tables"], target, overview, evidence, draft, as_of),
    }
    labels = {row["account_key"]: row["label"] for row in overview["accounts"]}
    for row in checks["holdings"]["items"]:
        row["account_label"] = labels.get(row["account_key"]) or row["account_key"]
    for position in checks["concentration"]["positions"]:
        for account in position["accounts"]:
            account["account_label"] = labels.get(account["account_key"]) or account["account_key"]
    return checks


def _render_checks(checks, suggestion=None):
    holding, gap, concentration = (checks[key] for key in ("holdings", "gap", "concentration"))
    text = ["#### 持倉、差距與集中度"]
    for item in holding["items"]:
        if item["status"] == "MATCH":
            continue
        ledger, incoming = item["ledger"], item["screenshot"]
        text.append(
            f"- {_cell(item['label'])}（{_cell(item['account_label'])}）｜帳本 {_cell(ledger['quantity'])} 股"
            f"（{_cell(ledger['as_of_utc'])}，{_cell(ledger['source_reference'])}），"
            f"截圖 {_cell(incoming['quantity'])} 股（{_cell(incoming['as_of_utc'])}，{_cell(incoming['source_reference'])}）。"
        )
    if holding["question"]:
        text.append("- 持倉：" + holding["question"])
    elif holding["items"]:
        text.append("- 已核對的截圖股數與帳本一致。")
    equity = gap["equity"]
    if equity["items"]:
        text.extend(["", "**股票桶（目前及目標各以各自股票桶為分母）**",
                     "", "| 標的 | 目前 | 目標 | 差距（百分點） |", "| --- | ---: | ---: | ---: |"])
        text.extend(f"| {_cell(row['label'])} | {row['current_percent']}% | {row['target_percent']}% | {row['difference_pp']} |"
                    for row in equity["items"])
    elif gap["question"]:
        text.append("- 股票桶：" + gap["question"])
    if concentration["largest"]:
        listing = "、".join(f"{_cell(x['label'])} {x['portfolio_percent']}%" for x in concentration["largest"])
        text.append(f"- 整戶持倉集中度（含現金作分母）：{listing}。")
        for item in concentration["largest"]:
            if len(item["accounts"]) > 1:
                account_shares = "、".join(
                    f"{_cell(row['account_label'])} {_cell(row['quantity'])} 股"
                    for row in item["accounts"]
                )
                text.append(f"  - {_cell(item['label'])} 合計 {_cell(item['quantity'])} 股（{account_shares}）。")
    if concentration["question"]:
        text.append("- 集中度：" + concentration["question"])
    return "\n".join(text + _render_risk_checks(checks, suggestion))


def _day(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _reference(value):
    return isinstance(value, str) and bool(value.strip())


def _validated_components(record, cutoff):
    if not isinstance(record, dict) or not _reference(record.get("source_reference")):
        return None
    observed = _day(record.get("holdings_date"))
    weights = record.get("weights")
    if observed is None or observed > cutoff or not isinstance(weights, dict) or not weights:
        return None
    parsed = {key: _decimal(value) for key, value in weights.items()}
    if (any(not _reference(key) or value is None or not 0 < value <= 1
            for key, value in parsed.items()) or sum(parsed.values()) > 1):
        return None
    return parsed


def _etf_overlap(positions, valuation, evidence, cutoff):
    """Use issuer holdings keyed by canonical constituent identity."""
    funds = {}
    for row in positions:
        if row["asset_type"] not in ("ETF", "股票ETF", "債券ETF"):
            continue
        funds.setdefault(row["instrument_key"], []).append(row)
    payload = evidence.get("etf_holdings")
    payload = payload if isinstance(payload, dict) else {}
    total = _decimal(valuation.get("total"))
    coverage, combined = [], {}
    for key, rows in sorted(funds.items()):
        label = rows[0]["ticker"] or rows[0]["label"] or key
        record = payload.get(key)
        weights = _validated_components(record, cutoff)
        fund_values = [_decimal(row.get("market_value_base")) for row in rows]
        comparable = (total is not None and total > 0
                      and all(value is not None and value >= 0 for value in fund_values))
        amount = sum(fund_values) if comparable else None
        coverage.append({
            "instrument_key": key, "label": label,
            "holdings_date": record["holdings_date"] if weights else None,
            "source_reference": record["source_reference"] if weights else None,
            "reported_weight_percent": str(_percent_of(sum(weights.values()), 1)) if weights else None,
            "status": ("PENDING" if weights is None else
                       "PARTIAL" if sum(weights.values()) < 1 or amount is None else "KNOWN"),
        })
        if weights is None:
            continue
        for component, weight in weights.items():
            item = combined.setdefault(component, [])
            item.append({
                "instrument_key": key, "fund": label,
                "holdings_date": record["holdings_date"], "source_reference": record["source_reference"],
                "fund_weight_percent": str(_percent_of(weight, 1)),
                "value": amount * weight if amount is not None else None,
            })

    overlaps = []
    for component, entries in sorted(combined.items()):
        if len(entries) < 2:
            continue
        known_values = [entry["value"] for entry in entries if entry["value"] is not None]
        overlaps.append({
            "constituent": component, "funds": [
                {**entry, "value": str(entry["value"]) if entry["value"] is not None else None}
                for entry in entries
            ],
            "known_portfolio_percent": str(_percent_of(sum(known_values), total)) if known_values else None,
        })
    status = ("NOT_APPLICABLE" if not funds else "PENDING" if not combined else
              "PARTIAL" if any(row["status"] != "KNOWN" for row in coverage) else "KNOWN")
    return {"status": status, "basis": "整戶（含現金）的已知 ETF 成分曝險",
            "valuation_as_of_utc": valuation.get("as_of_utc"), "funds": coverage, "items": overlaps}


def _role_check(target, comparison, valuation, evidence):
    registered = evidence.get("position_roles")
    registered = registered if isinstance(registered, dict) else {}
    document_reasons = target.get("document_role_reasons", {})
    items = []
    for group in comparison:
        roles = []
        role_lines = group["roles"]
        if not role_lines and group["kind"] == "HOLDING":
            role_lines = [{"instrument_key": group["key"], "label": group["label"], "weight_units": None}]
        for line in role_lines:
            key = line["instrument_key"]
            reason = document_reasons.get(key)
            if reason and target.get("source_reference"):
                role = {"role": line["label"], "reason": reason, "source_reference": target["source_reference"]}
            else:
                role = registered.get(key)
            complete = isinstance(role, dict) and all(
                _reference(role.get(field)) for field in ("role", "reason", "source_reference"))
            roles.append({
                "role": role["role"] if complete else line["label"] or key,
                "reason": role["reason"] if complete else None,
                "source_reference": role["source_reference"] if complete else None,
                "target_weight_units": line["weight_units"],
            })
        if not roles:
            continue
        items.append({
            "label": group["ticker"] or group["label"] or group["key"], "roles": roles,
            "status": "KNOWN" if all(role["reason"] for role in roles) else "PENDING",
            "current_value": group.get("current_value"), "currency": valuation.get("currency"),
            "as_of_utc": valuation.get("as_of_utc"),
        })
    return {"items": items}


def _risk_check(evidence, cutoff):
    series = evidence.get("portfolio_risk_series")
    series = series if isinstance(series, dict) else {}
    start, end = _day(series.get("start_date")), _day(series.get("end_date"))
    expected, daily = series.get("expected_dates"), series.get("daily_returns")
    currency = series.get("currency")
    result = {"status": "PENDING", "start_date": start.isoformat() if start else None,
              "end_date": end.isoformat() if end else None, "currency": currency,
              "source_reference": series.get("source_reference"), "observations": 0,
              "drawdown_percent": None, "daily_volatility_percent": None}
    if (start is None or end is None or not start < end <= cutoff
            or not _reference(series.get("source_reference"))
            or not isinstance(currency, str) or len(currency) != 3 or not currency.isupper()
            or not currency.isascii() or not currency.isalpha()
            or series.get("basis") != "CASH_FLOW_ADJUSTED"
            or not isinstance(expected, list) or not isinstance(daily, dict)):
        return {**result, "reason": "缺核准期間、交易日、基準幣別或扣除外部資金流的每日報酬。"}
    dates = [_day(day) for day in expected]
    if (len(dates) < 2 or any(day is None for day in dates)
            or dates != sorted(set(dates)) or dates[0] != start or dates[-1] != end):
        return {**result, "reason": "交易日或有效觀測期間不足。"}
    result["observations"] = len(set(expected) & daily.keys())
    if set(expected) != daily.keys():
        return {**result, "reason": "實際日報酬和核准交易日不一致，無法計算完整期間。"}
    returns = [_decimal(daily[day]) for day in expected]
    if any(value is None or value <= -1 for value in returns):
        return {**result, "reason": "有無法驗證的日報酬。"}

    # Consistent with W12's running-peak drawdown. Start at unit wealth so
    # a loss on the first return is included. Report daily sample volatility.
    wealth = peak = Decimal(1)
    drawdown = Decimal(0)
    try:
        for value in returns:
            wealth *= 1 + value
            if wealth <= 0:
                raise ValueError("UNREPRESENTABLE_WEALTH")
            peak = max(wealth, peak)
            drawdown = min(drawdown, wealth / peak - 1)
        return {**result, "status": "KNOWN", "reason": None,
                "drawdown_percent": str(_percent_of(drawdown, 1)),
                "daily_volatility_percent": str(_percent_of(stdev(returns), 1))}
    except (DecimalException, ValueError, OverflowError):
        return {**result, "reason": "報酬數值超出可核算範圍。"}


def _render_risk_checks(checks, suggestion):
    overlap, roles, risk = (checks[key] for key in ("overlap", "roles", "portfolio_risk"))
    text = ["", "#### 重疊曝險、標的角色與組合風險"]
    if overlap["status"] == "NOT_APPLICABLE":
        text.append("- 重疊曝險：目前持倉無 ETF。")
    for item in overlap["items"]:
        references = "、".join(
            f"{_cell(row['fund'])}（{_cell(row['holdings_date'])}，{_cell(row['source_reference'])}）"
            for row in item["funds"]
        )
        percent = item["known_portfolio_percent"]
        known = f"已知整戶曝險 {percent}%" if percent is not None else "整戶曝險待核對"
        text.append(f"- {_cell(item['constituent'])} 由 {references} 重疊持有，{known}。")
    for fund in overlap["funds"]:
        if fund["status"] == "PENDING":
            text.append(f"- {_cell(fund['label'])} 的成分持股資料待核對。")
        elif fund["status"] == "PARTIAL":
            text.append(f"- {_cell(fund['label'])} 已核成分覆蓋 {fund['reported_weight_percent']}%"
                        f"（{_cell(fund['holdings_date'])}，{_cell(fund['source_reference'])}），其餘成分或整戶估值待核對。")
    if overlap["status"] == "KNOWN" and not overlap["items"]:
        text.append("- 已核成分未見多檔 ETF 持有同一成分。")
    for item in roles["items"]:
        known = [role for role in item["roles"] if role["reason"]]
        if known:
            descriptions = []
            for role in known:
                weight = role["target_weight_units"]
                scope = f"（目標 {_percent(weight)}）" if weight is not None else "（現有持倉）"
                descriptions.append(f"{_cell(role['role'])}{scope}｜"
                                    f"{_cell(role['reason'])}（{_cell(role['source_reference'])}）")
            summary = "、".join(descriptions)
            current = item["current_value"]
            shown = "實際估值待核對" if current is None else f"實際估值 {_cell(item['currency'])} {_cell(current)}"
            text.append(f"- {_cell(item['label'])} 的角色為 {summary}。{shown}。")
    pending_roles = sum(item["status"] == "PENDING" for item in roles["items"])
    if pending_roles:
        text.append(f"- 另有 {pending_roles} 組標的用途待核對。")
    if risk["status"] == "KNOWN":
        text.append(f"- 組合風險（{risk['start_date']} 至 {risk['end_date']}，"
                    f"{risk['currency']}，{risk['observations']} 個交易日，{_cell(risk['source_reference'])}）："
                    f"最大回撤 {risk['drawdown_percent']}%，每日波動 {risk['daily_volatility_percent']}%。")
    else:
        period = (f"（{risk['start_date']} 至 {risk['end_date']}）"
                  if risk["start_date"] and risk["end_date"] else "")
        text.append(f"- 組合風險{period}待核對。{risk['reason']}")
    return text + _render_whole_checks(checks, suggestion)


def _minor_display(amount, digits):
    return str(Decimal(amount).scaleb(-digits)) if type(amount) is int and digits is not None else None


def _cash_review(tables, cash, as_of):
    """Display each ledger independently; planned funds are never cash."""
    digits = {row["currency_code"]: row["minor_digits"] for row in tables["currency_registry"]
              if row["data_state"] == "VERIFIED"}
    settled = cash
    planned = [{
        "account_key": row["account_key"], "currency": row["currency_code"],
        "amount": _minor_display(row["amount_minor"], digits.get(row["currency_code"])),
        "as_of_utc": row["as_of_utc"], "source_reference": row["source_reference"],
    } for row in tables.get("funding_source", [])
        if row["source_kind"] == "PLANNED_CONTRIBUTION" and row["source_state"] == "PLANNED"
        and row["evidence_state"] == "VERIFIED" and row["as_of_utc"]
        and _date(row["as_of_utc"]) <= as_of]

    confirmations = {
        (row["protection_key"], row["version_no"]): row
        for row in tables.get("protected_funding_confirmation", [])
        if _date(row["confirmed_at_utc"]) <= as_of
    }
    latest = {}
    for row in tables.get("protected_funding_claim", []):
        key = row["protection_key"]
        if ((key, row["version_no"]) in confirmations and _date(row["effective_at_utc"]) <= as_of
                and (key not in latest or row["version_no"] > latest[key]["version_no"])):
            latest[key] = row
    protected = [{
        "account_key": row["account_key"], "currency": row["currency_code"],
        "amount": _minor_display(row["amount_minor"], digits.get(row["currency_code"]))
        if row["evidence_state"] == "VERIFIED" and row["claim_action"] == "LOCK" else None,
        "as_of_utc": row["effective_at_utc"], "cash_as_of_utc": row["cash_as_of_utc"],
        "kind": row["protection_kind"], "overlap_mode": row["overlap_mode"],
        "source_reference": confirmations[(key, row["version_no"])]["confirmation_source_reference"],
    } for key, row in sorted(latest.items()) if row["claim_action"] != "RELEASE"]
    return {"settled": settled, "planned": planned, "protected": protected,
            "question": "近期有哪筆預定投入已入帳，或有哪筆現金要保留給生活費及其他用途？"}


def _bond_review(comparison, evidence, cutoff):
    raw_classes = evidence.get("asset_classes")
    classes = raw_classes if isinstance(raw_classes, dict) else {}
    metadata = evidence.get("bond_facts")
    metadata = metadata if isinstance(metadata, dict) else {}
    items, unclassified = [], set()
    for group in comparison:
        if group["kind"] in {"CASH", "CASH_HOLDING"}:
            continue
        rows = group["roles"] + group["current"]
        bond_keys = set()
        for row in rows:
            key, kind = row["instrument_key"], row["asset_type"]
            trusted = classes.get(key)
            if kind in ("BOND", "債券", "債券ETF") or trusted == "BOND":
                bond_keys.add(key)
            elif kind not in _EQUITY_TYPES and kind not in _OTHER_TYPES and trusted not in (
                    "EQUITY", "CASH", "OTHER"):
                unclassified.add(key)
        if not bond_keys:
            continue
        names = bond_keys | {row["instrument_key"] for row in group["current"]}
        # If multiple records are offered, require the same approved facts.
        facts = [metadata[key] for key in sorted(names) if isinstance(metadata.get(key), dict)]
        fact = facts[0] if facts and all(row == facts[0] for row in facts) else {}
        observed = _day(fact.get("as_of_date"))
        if observed is None or observed > cutoff or not _reference(fact.get("source_reference")):
            fact = {}
        duration = _decimal(fact.get("duration_years"))
        maturity = _day(fact.get("maturity_date"))
        no_fixed_maturity = fact.get("maturity_kind") == "FUND_NO_FIXED_MATURITY"
        reference = fact.get("source_reference")
        currencies = {row["currency"] for row in rows if row.get("currency")}
        known_currency = next(iter(currencies)) if len(currencies) == 1 else None
        currency = fact.get("currency") or known_currency
        if (not isinstance(currency, str) or len(currency) != 3 or not currency.isupper()
                or not currency.isascii() or not currency.isalpha()
                or len(currencies) > 1 or (known_currency and currency != known_currency)):
            currency = None
        values = {
            "duration_years": str(duration) if duration is not None and duration >= 0 else None,
            "credit": fact.get("credit_rating") if _reference(fact.get("credit_rating")) else None,
            "maturity": maturity.isoformat() if maturity else "基金無固定到期日" if no_fixed_maturity else None,
            "currency": currency,
        }
        items.append({"label": group["ticker"] or group["label"] or group["key"], **values,
                      "missing": [key for key, value in values.items() if value is None],
                      "source_reference": reference, "as_of_date": fact.get("as_of_date"),
                      "currency_source": reference if fact.get("currency") else "本戶持倉或目標登錄"})
    status = ("PENDING" if unclassified or any(row["missing"] for row in items) else
              "KNOWN" if items else "NOT_APPLICABLE")
    return {"status": status, "items": items, "unclassified": sorted(unclassified)}


def _whole_allocation(tables, target, overview, evidence, draft, as_of):
    candidate = evidence.get("adjusted_allocation")
    weights = candidate.get("weights") if isinstance(candidate, dict) else None
    original = {row["instrument_key"]: row["weight_units"] for row in target["lines"]}
    names = {row["instrument_key"]: row for row in tables["portfolio_instrument"]}
    options = original.keys() | names.keys()
    stamp = None
    if isinstance(candidate, dict):
        try:
            stamp = _date(candidate.get("as_of_utc"))
        except (TypeError, ValueError, AttributeError):
            pass
    qualified = (stamp is not None and stamp <= as_of
                 and _reference(candidate.get("source_reference"))
                 and candidate.get("target_fingerprint") == _target_binding(target)["fingerprint"]
                 and isinstance(weights, dict) and weights.keys() <= options
                 and all(type(w) is int and 0 <= w <= 1_000_000 for w in weights.values())
                 and sum(weights.values()) == 1_000_000)
    retention = candidate.get("retention") if qualified else None
    keys = retention.get("keep_keys") if isinstance(retention, dict) else None
    retention_ready = (
        bool(draft and draft.get("retained") and draft["stage"] == "READY_FOR_REVIEW")
        and isinstance(keys, list) and all(isinstance(k, str) and k in original for k in keys)
        and len(set(keys)) == len(keys)
        and (keys or retention.get("no_constraints") is True)
        and retention.get("review_id") == draft["review_id"]
        and retention.get("answer") == draft["retained"]
        and _reference(retention.get("source_reference"))
    )
    keep = [{"instrument_key": key, "original_weight_units": original[key],
             "adjusted_weight_units": weights.get(key, 0),
             "unchanged": original[key] == weights.get(key, 0)} for key in keys] if retention_ready else []
    status = ("VERIFIED" if retention_ready and all(row["unchanged"] for row in keep)
              else "RETENTION_CONFLICT" if retention_ready
              else "RETENTION_PENDING" if qualified else "PENDING")
    rows, accounted = [], set()
    for group in overview["comparison"]:
        keys = {row["instrument_key"] for row in group["roles"]}
        if group["kind"] == "HOLDING":
            keys.add(group["key"])
        accounted.update(keys)
        rows.append({"label": group["ticker"] or group["label"] or group["key"],
                     "current_percent": group.get("current_percent"),
                     "original_weight_units": group["weight_units"],
                     "adjusted_weight_units": sum(weights.get(k, 0) for k in keys) if qualified else None})
    if qualified:
        for key in sorted(weights.keys() - accounted):
            row = names[key]
            rows.append({"label": row.get("ticker") or row.get("instrument_label") or key,
                         "current_percent": None, "original_weight_units": 0,
                         "adjusted_weight_units": weights[key]})
    current = _decimal(overview["valuation"].get("total"))
    return {"status": status, "basis": "整戶（含現金）", "rows": rows,
            "current_total_percent": "100%" if current is not None and current > 0 else None,
            "original_total_units": sum(original.values()),
            "adjusted_total_units": sum(weights.values()) if qualified else None,
            "source_reference": candidate.get("source_reference") if qualified else None,
            "retention": keep, "retained_answer": draft.get("retained") if draft else None}


def _render_whole_checks(checks, suggestion):
    cash, bond, whole = (checks[k] for k in ("cash_review", "bond_review", "whole_allocation"))
    text = ["", "#### 現金、債券與調整後整戶"]
    for category, label, value_key in (("settled", "帳本結算餘額", "settled_amount"),
                                       ("planned", "預定投入", "amount"),
                                       ("protected", "已確認保留現金", "amount")):
        for row in cash[category]:
            detail = f"，待付款 {_cell(row['pending_payable'])}" if row.get("pending_payable") is not None else ""
            text.append(f"- {label}｜{_cell(row['account_key'])} {_cell(row['currency'])} "
                        f"{_cell(row[value_key])}（{_cell(row['as_of_utc'])}，{_cell(row['source_reference'])}{detail}）。")
    text.append("- " + cash["question"])
    if bond["status"] == "NOT_APPLICABLE":
        text.append("- 債券檢查：不適用。")
    for row in bond["items"]:
        text.append(f"- {_cell(row['label'])}｜期限 {_cell(row['duration_years'])} 年｜信用 {_cell(row['credit'])}"
                    f"｜到期 {_cell(row['maturity'])}｜幣別 {_cell(row['currency'])}"
                    f"（{_cell(row['as_of_date'])}，{_cell(row['source_reference'])}）。")
    if bond["unclassified"]:
        text.append("- 部分標的股債分類待核對。")
    show_full = (suggestion is not None and suggestion["kind"] == "COMPLETE_PREVIEW")
    if show_full:
        text.extend(["", f"**整戶目前、原目標與調整後（{_cell(whole['source_reference'])}）**",
                     "", "| 標的 | 目前 | 原目標 | 調整後 | 與原目標差距（百分點） |",
                     "| --- | ---: | ---: | ---: | ---: |"])
        for row in whole["rows"]:
            current = row["current_percent"]
            present = f"{current}%" if current is not None else "待核對"
            original, adjusted = row["original_weight_units"], row["adjusted_weight_units"]
            difference = (format(Decimal(adjusted - original).scaleb(-4).normalize(), "f")
                          if original is not None else "待核對")
            text.append(f"| {_cell(row['label'])} | {present} | {_percent(original)} "
                        f"| {_percent(adjusted)} | {difference} |")
        text.append(f"| 整戶合計 | {_cell(whole['current_total_percent'])} | "
                    f"{_percent(whole['original_total_units'])} | {_percent(whole['adjusted_total_units'])} | 0 |")
    elif not suggestion or suggestion["kind"] != "KEEP_TARGET":
        text.append("- 調整後整戶比例待核對。")
    if whole["retained_answer"] is not None:
        text.append("- 本輪保留事項：" + _cell(whole["retained_answer"]))
    for row in whole["retention"] if show_full else ():
        text.append(f"  - {_cell(row['instrument_key'])}：原目標 {_percent(row['original_weight_units'])}，"
                    f"調整後 {_percent(row['adjusted_weight_units'])}。")
    messages = {"VERIFIED": "已核對本輪保留事項。",
                "RETENTION_CONFLICT": "調整後比例與保留事項衝突，須重新核對。",
                "RETENTION_PENDING": "保留事項與標的的對應待核對。"}
    if whole["status"] in messages:
        text.append("- " + messages[whole["status"]])
    return text


FRAMEWORK_CHANGES = {"investment_horizon", "withdrawal", "risk_tolerance"}


def _run_framework_recheck(source, notice, snapshot, valuation, as_of, runner):
    if not isinstance(source, dict) or runner is None:
        return {"missing": "請補齊本輪重核所需的原資產框架資料。"}
    if valuation["status"] != "VERIFIED":
        return {"missing": "請先核對本輪證券帳戶的實際持倉與現金估值。"}
    try:
        canonical = source["canonical_input"]
        work6 = source["work6_result"]
        identity = canonical["identity"]
        capital = canonical["capital_context"]["total_investment_amount"]
        drift = work6["drift_snapshot"]["denominator"]
        as_at = _date(valuation["as_of_utc"])
        requirement_ref = notice["source_reference"]
        v70_refs = canonical["v70_asset_framework"]["source_reference_ids"]
        if (identity["client_id"] != snapshot["client_id"]
                or work6["identity"] != identity
                or identity["run_id"] != notice["framework_run_id"]
                or not as_at <= _date(source["evaluated_at"]) <= as_of
                or not any(ref["source_id"] in v70_refs and ref["source_reference"] == requirement_ref
                           for ref in canonical["source_references"])):
            return {"missing": "請核對原資產框架的戶別、重核批次及本人需求來源。"}
        for amount in (capital, drift):
            if (amount["value_state"] != "KNOWN"
                    or _decimal(amount["amount"]) != _decimal(valuation["total"])
                    or amount["currency"] != valuation["currency"]
                    or _date(amount["as_of"]) != as_at):
                return {"missing": "請以本輪已核對的證券帳戶實際資產重算原資產框架。"}
        output = runner(source)["result"]
        if (output["status"] == "READY_FOR_PM_GATE" and output["identity"] == identity
                and _reference(output["work7_snapshot_id"])):
            return {"work7_snapshot_id": output["work7_snapshot_id"],
                    "result_fingerprint": _digest(output),
                    "account_valuation": {key: valuation[key] for key in ("total", "currency", "as_of_utc")},
                    "integrated_asset_framework": output["integrated_asset_framework"]}
    except (OSError, RuntimeError, ImportError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {"missing": "請核對原資產框架的輸入與結果，重核完成後接續本輪。"}


def _framework_recheck(folder, snapshot, account, file_id, draft, evidence, valuation, as_of, runner):
    """Keep the current round's recheck when its trusted producer is temporarily absent."""
    if not draft or draft["stage"] != "READY_FOR_REVIEW":
        return None
    notice = evidence.get("framework_recheck")
    review_id, revision = draft["review_id"], draft["revision"]
    fingerprint = draft["current_target"]["fingerprint"]
    current_notice = (isinstance(notice, dict) and notice.get("review_id") == review_id
                      and notice.get("revision") == revision
                      and notice.get("target_fingerprint") == fingerprint)
    path, owner = _draft_location(folder, snapshot["client_id"], account, file_id)
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS framework_rechecks (
            owner TEXT NOT NULL, review_id TEXT NOT NULL, revision INTEGER NOT NULL,
            snapshot_sha256 TEXT NOT NULL, content TEXT NOT NULL,
            PRIMARY KEY (owner, review_id, revision))""")
        key = (owner, review_id, revision)
        saved = db.execute("""SELECT snapshot_sha256, content FROM framework_rechecks
                             WHERE owner=? AND review_id=? AND revision=?""", key).fetchone()
        if not current_notice and not saved:
            return None
        same_snapshot = saved and saved[0] == snapshot["source_sha256"]
        previous = json.loads(saved[1]) if saved else {}
        prior_valuation = previous.get("account_valuation")
        new_valuation = (prior_valuation and valuation["status"] == "VERIFIED"
                         and any(valuation[key] != value for key, value in prior_valuation.items()))
        previous_target = previous.get("target_fingerprint", draft["original_target"]["fingerprint"])
        same_target = previous_target == fingerprint
        if not current_notice and same_snapshot and same_target and not new_valuation:
            return previous

        result = {"status": "PENDING", "review_id": review_id, "draft_revision": revision,
                  "change_types": previous.get("change_types", []), "target_fingerprint": fingerprint,
                  "missing": "請按目前帳本及目標版本重新核對本輪資產框架資料。"}
        if current_notice:
            changes = notice.get("change_types")
            if (isinstance(changes, list) and changes
                    and all(isinstance(change, str) and change in FRAMEWORK_CHANGES for change in changes)
                    and _reference(notice.get("source_reference"))
                    and _reference(notice.get("framework_run_id"))):
                source = notice.get("c7_source")
                change_types = sorted(set(changes))
                bound_input = [notice["source_reference"], notice["framework_run_id"], change_types]
                input_fingerprint = _digest([bound_input, source, valuation])
                if (same_snapshot and same_target and previous["status"] == "RECHECKED"
                        and previous["input_fingerprint"] == input_fingerprint):
                    return previous
                outcome = _run_framework_recheck(source, notice, snapshot, valuation, as_of, runner)
                result = {"status": "PENDING" if "missing" in outcome else "RECHECKED",
                          "review_id": review_id, "draft_revision": revision,
                          "change_types": change_types, "input_fingerprint": input_fingerprint,
                          "target_fingerprint": fingerprint,
                          **outcome}

        db.execute("INSERT OR REPLACE INTO framework_rechecks VALUES (?, ?, ?, ?, ?)",
                   (*key, snapshot["source_sha256"], _canonical(result)))
        return result


def _suggestion_intent(evidence, draft, target):
    intent = evidence.get("suggestion_intent")
    if not isinstance(intent, dict) or not draft:
        return None
    if (intent.get("review_id") != draft["review_id"]
            or intent.get("revision") != draft["revision"]
            or intent.get("target_fingerprint") != _target_binding(target)["fingerprint"]
            or intent.get("mode") not in ("KEEP", "SINGLE_CHANGE")
            or not _reference(intent.get("source_reference"))):
        return None
    return intent


def _single_change(target, intent):
    weights = {line["instrument_key"]: line["weight_units"] for line in target["lines"]}
    key, balance = intent.get("instrument_key"), intent.get("balancing_key")
    amount = intent.get("weight_units")
    if (not isinstance(key, str) or not isinstance(balance, str) or key == balance
            or key not in weights or balance not in weights or type(amount) is not int
            or not 0 <= amount <= 1_000_000):
        return None
    remaining = weights[balance] + weights[key] - amount
    if remaining < 0:
        return None
    weights[key], weights[balance] = amount, remaining
    return {key: intent.get(key) for key in ("as_of_utc", "source_reference", "target_fingerprint", "retention")} | {
        "weights": weights,
    }


def _suggestion(snapshot, target, overview, checks, evidence, intent, issue, draft):
    if not draft or draft["stage"] != "READY_FOR_REVIEW":
        return None
    base = {"review_id": draft["review_id"], "draft_revision": draft["revision"],
            "original_target": draft["original_target"], "recorded_answers": draft["answers"],
            "current_target": draft["current_target"],
            "target_weights": {row["instrument_key"]: row["weight_units"] for row in target["lines"]},
            "instrument_labels": {row["instrument_key"]: row.get("ticker") or row.get("instrument_label")
                                  for row in snapshot["tables"]["portfolio_instrument"]},
            "snapshot_sha256": snapshot["source_sha256"], "adoption_status": "NOT_ADOPTED"}
    if intent and intent["mode"] == "KEEP":
        return {**base, "kind": "KEEP_TARGET", "reason": "本輪評估沿用原正式目標。",
                "source_reference": intent["source_reference"], "missing": []}

    whole = checks["whole_allocation"]
    valuation = overview["valuation"]
    missing = []
    if whole["status"] == "PENDING":
        missing.append(issue or "缺經核對、合計 100% 的調整權重。")
    elif whole["status"] == "RETENTION_CONFLICT":
        missing.append("調整後權重與本輪保留事項衝突。")
    elif whole["status"] == "RETENTION_PENDING":
        missing.append("保留事項與標的的對應尚待核對。")
    if valuation["status"] != "VERIFIED" or whole["current_total_percent"] is None:
        missing.extend(valuation["missing"] or ["缺可核對的整戶現況比例。"])
    elif any(group["status"] == "PENDING" for group in overview["comparison"]):
        missing.append("部分標的現況與目標的對應尚待核對。")

    if missing:
        return {**base, "kind": "DIRECTION_ONLY",
                "reason": "先依本輪調整和保留事項核對缺項，再確認具體比例。",
                "missing": missing}
    candidate = evidence["adjusted_allocation"]
    return {**base, "kind": "COMPLETE_PREVIEW", "missing": [],
            "source_reference": whole["source_reference"],
            "valuation_as_of_utc": valuation["as_of_utc"],
            "valuation_source_reference": valuation["source_reference"],
            "comparison": whole["rows"], "retention": whole["retention"],
            "weight_units": candidate["weights"]}


def _remember_suggestion(folder, snapshot, account, file_id, draft, suggestion, request, as_of):
    path, owner = _draft_location(folder, snapshot["client_id"], account, file_id)
    content = _canonical(suggestion)
    fingerprint = _digest(suggestion)
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT review_id, revision FROM draft WHERE owner=?", (owner,)).fetchone()
        if row != (draft["review_id"], draft["revision"]):
            raise ValueError("REVIEW_CHANGED_DURING_PREVIEW")
        db.execute("""CREATE TABLE IF NOT EXISTS suggestions (
            owner TEXT NOT NULL, review_id TEXT NOT NULL, version INTEGER NOT NULL,
            fingerprint TEXT NOT NULL, content TEXT NOT NULL,
            PRIMARY KEY (owner, review_id, version))""")
        last = db.execute(
            """SELECT version, fingerprint, content FROM suggestions
                WHERE owner=? AND review_id=? ORDER BY version DESC LIMIT 1""",
            (owner, draft["review_id"]),
        ).fetchone()
        requested = db.execute(
            "SELECT version, fingerprint, content FROM suggestions WHERE owner=? AND review_id=? AND version=?",
            (owner, draft["review_id"], request["suggestion_version"]),
        ).fetchone() if request else None
        if last and last[1] == fingerprint and last[2] == content:
            version = last[0]
        else:
            version = last[0] + 1 if last else 1
            db.execute("INSERT INTO suggestions VALUES (?, ?, ?, ?, ?)",
                       (owner, draft["review_id"], version, fingerprint, content))
        saved = db.execute(
            "SELECT fingerprint, content FROM suggestions WHERE owner=? AND review_id=? AND version=?",
            (owner, draft["review_id"], version),
        ).fetchone()
        if saved != (fingerprint, content):
            raise ValueError("SUGGESTION_READBACK_MISMATCH")
        current = (version, *saved)
        confirmation = _preview_confirmation(db, owner, last, requested, current, request, as_of)
    return _saved_preview(current), confirmation


def _saved_preview(row):
    version, fingerprint, content = row
    return {**json.loads(content), "suggestion_version": version, "content_fingerprint": fingerprint}


def _preview_binding(preview):
    target = preview.get("current_target", preview["original_target"])
    return {key: preview[key] for key in CONFIRMATION_FIELDS if key != "target_fingerprint"} | {
        "target_fingerprint": target["fingerprint"],
    }


def _preview_confirmation(db, owner, last, requested, current, request, as_of):
    preview = _saved_preview(current)
    action = ({"action": "confirm_preview", **_preview_binding(preview)}
              if preview["kind"] == "COMPLETE_PREVIEW" else None)
    if request:
        if not requested or request != {"action": request["action"], **_preview_binding(_saved_preview(requested))}:
            return {"status": "REVIEW_CONFIRMATION_MISMATCH", "action": action}
        if requested != current:
            return {"status": "REVIEW_RECONFIRM_REQUIRED", "action": action,
                    "differences": _preview_differences(_saved_preview(requested), preview)}
        if action is None:
            return {"status": "REVIEW_CONFIRMATION_UNAVAILABLE"}
        adopting = request["action"] == "adopt_preview"
        table = "preview_adoption_confirmations" if adopting else "preview_confirmations"
        db.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
            owner TEXT NOT NULL, review_id TEXT NOT NULL, version INTEGER NOT NULL,
            content TEXT NOT NULL, PRIMARY KEY (owner, review_id, version))""")
        key = (owner, preview["review_id"], preview["suggestion_version"])
        existing = db.execute(
            f"SELECT content FROM {table} WHERE owner=? AND review_id=? AND version=?", key,
        ).fetchone()
        if existing:
            receipt = json.loads(existing[0])
        else:
            receipt = {**_preview_binding(preview), "confirmation_id": uuid4().hex,
                       "owner_fingerprint": owner, "draft_revision": preview["draft_revision"],
                       "confirmed_at_utc": as_of.isoformat(timespec="seconds"),
                       "event": "ADOPT_PREVIEW" if adopting else "CONFIRM_PREVIEW"}
            db.execute(f"INSERT INTO {table} VALUES (?, ?, ?, ?)", (*key, _canonical(receipt)))
        return {"status": "REVIEW_PREVIEW_CONFIRMED", "event": receipt}

    if last and last != current and _saved_preview(last)["kind"] == "COMPLETE_PREVIEW":
        return {"status": "REVIEW_RECONFIRM_REQUIRED", "action": action,
                "differences": _preview_differences(_saved_preview(last), preview)}
    return {"status": "REVIEW_CONFIRMATION_AVAILABLE", "action": action} if action else None


def _preview_differences(previous, current):
    result = {
        "previous_target": previous.get("current_target", {
            key: value for key, value in previous["original_target"].items() if key != "lines"
        }),
        "current_target": current["current_target"],
        "previous_suggestion_version": previous["suggestion_version"],
        "current_suggestion_version": current["suggestion_version"],
        "previous_kind": previous["kind"], "current_kind": current["kind"],
        "snapshot_changed": previous["snapshot_sha256"] != current["snapshot_sha256"],
        "weights": [],
    }
    labels = {**previous.get("instrument_labels", {}), **current["instrument_labels"]}
    for field, name in (("target_weights", "正式目標"), ("weight_units", "建議")):
        before, after = previous.get(field), current.get(field)
        if before is None or after is None:
            continue
        for key in sorted(before.keys() | after.keys()):
            old, new = before.get(key, 0), after.get(key, 0)
            if old != new:
                result["weights"].append({"kind": name, "instrument_key": key, "label": labels.get(key) or key,
                                          "previous_units": old, "current_units": new})
    return result


def _render_confirmation(confirmation):
    status = confirmation["status"]
    if status == "REVIEW_PREVIEW_CONFIRMED":
        return "已記下您對這版建議的確認。正式目標仍以帳本所列為準。"
    if status == "REVIEW_CONFIRMATION_MISMATCH":
        return "請以本輪顯示的建議版本重新核對。"
    if status == "REVIEW_CONFIRMATION_UNAVAILABLE":
        return "請先核對上方缺項，取得完整建議後再確認。"
    if status == "REVIEW_CONFIRMATION_AVAILABLE":
        return "請核對這一版完整建議後，明確回覆是否確認。"
    changes = confirmation["differences"]
    old, new = changes["previous_target"], changes["current_target"]
    text = ["#### 與上次預覽的差異",
            f"正式目標版本 {_cell(old['version'])} → {_cell(new['version'])}，"
            f"建議版本 {changes['previous_suggestion_version']} → {changes['current_suggestion_version']}。"]
    if changes["snapshot_changed"]:
        text.append("正式帳本已更新。")
    for row in changes["weights"]:
        text.append(f"- {row['kind']} {_cell(row['label'])} "
                    f"{_percent(row['previous_units'])} → {_percent(row['current_units'])}")
    if changes["current_kind"] != "COMPLETE_PREVIEW":
        text.append("本輪待補完整建議，補齊後再確認。")
    elif not changes["weights"]:
        text.append("請重看上方最新預覽及其資料依據。")
    if confirmation["action"]:
        text.append("請核對差異後，重新確認這一版建議。")
    return "\n".join(text)


def _render_suggestion(suggestion):
    label = {"KEEP_TARGET": "沿用原正式目標", "COMPLETE_PREVIEW": "完整建議預覽",
             "DIRECTION_ONLY": "方向性建議"}
    text = [f"#### {label[suggestion['kind']]}｜第 {suggestion['suggestion_version']} 版"]
    if suggestion["kind"] == "COMPLETE_PREVIEW":
        text.append("整戶建議合計 100%，保留事項已逐筆比對。此版本等候本人確認。")
    else:
        text.append(suggestion["reason"])
    text.extend("- " + item for item in suggestion["missing"])
    return "\n".join(text)
