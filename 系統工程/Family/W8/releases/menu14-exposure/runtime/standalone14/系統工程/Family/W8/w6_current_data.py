"""W8 -> accepted W6 v16: canonical, member-scoped current/target/drift data.

This is a DATA adapter, not a replacement for W6 v16's accepted 14-chapter
HTML/PDF/XLSX renderer. It requires current source-backed valuations and a
verified W5/Mentor same-run output. It never reads old Joseph report_data.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

ARTHUR_ANALYSIS = "Family.W8.ArthurCurrentReportAnalysis.v1"
MEMBER_ANALYSIS = "Family.W8.CurrentReportAnalysis.v1"
MEMBER_ALIASES = {"Joseph", "mou", "Lilian", "Arthur"}

def _number(value, code):
    if value is None or isinstance(value,bool):
        raise ValueError(code)
    try:
        number=Decimal(str(value))
    except (InvalidOperation,TypeError,ValueError):
        raise ValueError(code) from None
    if not number.is_finite() or number<0:
        raise ValueError(code)
    return number

def _utc(value):
    if not isinstance(value,str):
        raise ValueError("W6_ASOF_REQUIRED")
    try: moment=datetime.fromisoformat(value.replace("Z","+00:00"))
    except ValueError: raise ValueError("W6_ASOF_INVALID") from None
    if moment.tzinfo is None:
        raise ValueError("W6_ASOF_UNZONED")
    return moment.astimezone(timezone.utc)

def _sha(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
                             separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _display_key(row):
    instrument, ticker = row["instrument_key"], row.get("ticker")
    if instrument in ("SGOV_BOND", "SGOV_DRY") and ticker == "SGOV":
        return instrument
    if ticker is None and instrument.startswith("CASH_") and len(instrument) == 8:
        return instrument[5:] + "_CASH"
    return ticker


def _load_sibling(name):
    spec = importlib.util.spec_from_file_location("family_w8_" + name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cash_values(scopes, cash, fx, evaluated, *, verified_amount):
    helpers = _load_sibling("menu14_report_inputs")
    rows, values, pending = {(r["account_key"], r["currency"]): r for r in cash}, {}, []
    for account, currency in sorted(scopes):
        row = rows.get((account, currency))
        try:
            if not row or (verified_amount and row.get("data_state") != "VERIFIED"):
                raise ValueError("本輪餘額待核")
            _, amount, as_of, _ = helpers._cash_observation(row, {account}, set(), evaluated)
            rate, _, _ = helpers._cash_rate(currency, as_of, fx, evaluated)
            if amount < 0:
                raise ValueError("現金淨值口徑待核")
        except (ValueError, TypeError, OverflowError, InvalidOperation) as error:
            code = str(error)
            why = ("缺正式幣別小數位" if code == "MENU14_CASH_CURRENCY_DIGITS_REQUIRED"
                   else "缺截點內可核匯率" if code.startswith("MENU14_CASH_FX_") else "本輪有效餘額待核")
            pending.append(f"{currency} {why}")
            continue
        code = currency + "_CASH"
        values[code] = values.get(code, Decimal(0)) + amount * rate
    return values, sorted(set(pending))


def _confirmed_pool(proof, source, target, evaluated):
    if not isinstance(proof, dict) or proof.get("owner_confirmed") is not True:
        return None
    accounts = proof.get("account_keys")
    cash = proof.get("cash_accounts")
    reference = proof.get("source_reference")
    if (proof.get("target_key") != target["target_key"] or proof.get("target_version") != target["version_no"]
            or not isinstance(reference, str) or not reference.strip()
            or not isinstance(accounts, list) or not accounts
            or any(not isinstance(account, str) for account in accounts)
            or len(set(accounts)) != len(accounts)
            or not set(accounts) <= set(source.get("portfolio_account_keys", []))
            or not isinstance(cash, list)):
        return None
    scope = set()
    for row in cash:
        if (not isinstance(row, dict) or row.get("account_key") not in accounts
                or not isinstance(row.get("currency"), str) or len(row["currency"]) != 3
                or not row["currency"].isascii() or not row["currency"].isalpha()
                or not row["currency"].isupper()):
            return None
        scope.add((row["account_key"], row["currency"]))
    if len(scope) != len(cash):
        return None
    try:
        if _utc(proof.get("confirmed_at")) > evaluated:
            return None
    except ValueError:
        return None
    return set(accounts), scope, reference


_SGOV_ROLES = {"SGOV_BOND", "SGOV_DRY"}


def _drift_rows(amounts, targets, total, comparable, unpriced, excluded):
    """Use one comparison row set for Excel, CSV, HTML and PDF."""
    roles = _SGOV_ROLES & (amounts.keys() | targets.keys() | unpriced)
    combined = bool(roles and ("SGOV" in amounts or "SGOV" in targets or "SGOV" in unpriced))
    symbols = set(amounts) | set(targets) | unpriced
    if combined:
        symbols -= _SGOV_ROLES
    rows = []
    excluded_text = "、".join(excluded)
    display_total = str(total) if total > 0 else ""

    def append(code, keys, kind):
        value = sum((amounts[k] for k in keys if k in amounts), Decimal(0))
        exact = not keys & unpriced
        stated = any(k in amounts for k in keys)
        goal = sum((targets[k] for k in keys if k in targets), Decimal(0))
        detail = kind == "角色明細"
        known_current = exact and (stated or (comparable and not detail))
        weight = value / total if known_current and total > 0 else None
        comparable_row = comparable and exact and not detail
        status = ("尚有未分配" if detail and stated else "未分配" if detail
                  else "同口徑" if comparable_row else "待估值" if not exact else "整戶漂移待核")
        target_amount = total * goal if comparable_row else None
        difference = ""
        if comparable_row:
            displayed = [(ratio * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                         for ratio in (weight, goal)]
            difference = str(displayed[0] - displayed[1])
        rows.append({
            "標的": code, "實際金額TWD": str(value) if known_current else "",
            "目標金額TWD": str(target_amount) if target_amount is not None else "",
            "實際權重": str(weight) if weight is not None else "",
            "目標權重": (str(goal) if not detail or any(k in targets for k in keys) else ""),
            "差異百分點": difference,
            "差異TWD": str(value - target_amount) if target_amount is not None else "",
            "比較狀態": status, "列型": kind, "實際比例分母TWD": display_total, "排除項": excluded_text,
        })

    for code in sorted(symbols):
        if combined and code == "SGOV":
            append(code, _SGOV_ROLES | {"SGOV"}, "合計")
            for role in sorted(roles):
                append(role, {role}, "角色明細")
        else:
            append(code, {code}, "部位")
    return rows


def build_w6_current_data(source, market, engine):
    """Input from official_family_entry.checked_renderer's authorized source.

    market: operator-verified quotes/FX for the very same DB and analysis run.
    engine: original W5 FamilyRunner successful result, not an LLM estimate.
    Missing facts raise explicit errors instead of filling old report figures.
    """
    if (not isinstance(source,dict)
            or source.get("schema_version")!="Family.W8.FormalReportSource.v1"
            or not isinstance(source.get("digest"),str)
            or source["digest"]!=_sha({k:v for k,v in source.items() if k!="digest"})
            or not isinstance(source.get("source_db_sha256"),str)):
        raise ValueError("W6_VERIFIED_REPORT_SOURCE_REQUIRED")
    if not isinstance(market,dict) or not isinstance(engine,dict):
        raise ValueError("W6_VERIFIED_MARKET_AND_ENGINE_REQUIRED")
    client=source["client_id"]
    analysis_contract=engine.get("analysis_contract")
    alias=source.get("member_alias")
    member_partial=(analysis_contract==MEMBER_ANALYSIS and alias in MEMBER_ALIASES
                    and market.get("member_alias")==engine.get("member_alias")==alias
                    and market.get("formal_source_sha256")==engine.get("formal_source_sha256")==source["digest"]
                    and engine.get("trade_action")=="NO_TRADE")
    arthur_partial=analysis_contract==ARTHUR_ANALYSIS and alias=="Arthur"
    partial=(engine.get("status")=="PARTIAL" and (member_partial or arthur_partial)
             and engine.get("comparison_basis")=="PRICED_RECORDED_SECURITIES_ONLY")
    usable_market=(market.get("verified") is True or (
        partial and market.get("verified") is False and market.get("position_values_twd")==[]
        and market.get("market_as_of_kind")=="NO_VERIFIED_QUOTE"))
    same=(market.get("client_id")==engine.get("client_id")==client
          and market.get("source_db_sha256")==engine.get("source_db_sha256")==source["source_db_sha256"]
          and market.get("run_id")==engine.get("run_id")
          and (engine.get("status")=="OK" or partial)
          and engine.get("data_provenance")=="SOURCE_BACKED"
          and market.get("data_provenance")=="SOURCE_BACKED"
          and usable_market
          and engine.get("trade_authorization","NONE")=="NONE")
    if not same:
        raise PermissionError("W6_SAME_CLIENT_DB_AND_ENGINE_REQUIRED")
    evaluated=_utc(engine.get("evaluation_at"))
    observed=_utc(market.get("market_as_of"))
    if observed>evaluated:
        raise ValueError("W6_FUTURE_MARKET")
    # Formal targets are keyed by the member's approved W1 target_key.
    # Lilian, for example, uses LONG_TERM, not the provisional MAIN name.
    # Never silently take the first or an older confirmed target when there
    # are multiple distinct confirmed target purposes.
    targets=source.get("current_confirmed_target_details",[])
    if not isinstance(targets,list):
        raise ValueError("W6_FINAL_TARGET_NOT_CONFIRMED")
    key=market.get("confirmed_target_key")
    if key is not None and (not isinstance(key,str) or not key.strip()):
        raise ValueError("W6_TARGET_KEY_INVALID")
    target=[x for x in targets if isinstance(x,dict)
            and (key is None or x.get("target_key")==key)]
    missing_target = not target and member_partial and "exposure" in market
    if not target:
        if not missing_target:
            raise ValueError("W6_FINAL_TARGET_NOT_CONFIRMED")
        target = [{"target_key": key, "version_no": None, "target_source": "UNAVAILABLE"}]
    if len(target)!=1:
        raise ValueError("W6_MULTIPLE_CONFIRMED_TARGETS_REQUIRE_KEY")
    allocations=target[0].get("allocations",[])
    if not missing_target and (not allocations or sum(int(x["weight_units"]) for x in allocations)!=1000000):
        raise ValueError("W6_FINAL_TARGET_NOT_COMPLETE")
    positions=source.get("actual_position_records",[])
    valuations=market.get("position_values_twd")
    if not isinstance(valuations,list):
        raise ValueError("W6_POSITION_VALUATIONS_REQUIRED")
    lookup={}
    for row in valuations:
        if (not isinstance(row,dict)
                or row.get("source_reference") in (None,"")
                or row.get("data_provenance")!="SOURCE_BACKED"):
            raise ValueError("W6_UNVERIFIED_PRICE")
        key=(row.get("account_key"),row.get("instrument_key"))
        if key in lookup:
            raise ValueError("W6_DUPLICATE_PRICE")
        lookup[key]=_number(row.get("market_value_twd"),"W6_INVALID_VALUE")
    keys={(p["account_key"],p["instrument_key"]) for p in positions}
    if len(keys)!=len(positions) or not set(lookup).issubset(keys) or (not partial and keys!=set(lookup)):
        raise ValueError("W6_POSITION_VALUATION_COVERAGE")
    current={}
    for row in positions:
        key=(row["account_key"],row["instrument_key"])
        if key not in lookup:
            continue
        code=_display_key(row)
        if not isinstance(code,str) or not code:
            raise ValueError("W6_INSTRUMENT_IDENTITY_REQUIRED")
        label=row.get("label") or code
        if code not in current:
            current[code]={"代碼":code,"顯示名稱":label,"市值TWD":Decimal(0)}
        elif current[code]["顯示名稱"]!=label:
            raise ValueError("W6_AMBIGUOUS_SYMBOL_LABEL")
        current[code]["市值TWD"]+=lookup[key]

    # The existing pie keeps its original basis. Drift has a separate pool.
    cash, cash_outside_cutoff = _load_sibling("formal_report_source").cash_at(source, evaluated)
    cash_aliases = {tuple(key) for key in market.get("excluded_report_cash_aliases", [])}
    cash = [row for row in cash if (row["account_key"], row["currency"]) not in cash_aliases]
    scoped=market.get("included_cash_accounts")
    fx=market.get("fx_to_twd")
    if not isinstance(scoped,list) or not isinstance(fx,dict):
        raise ValueError("W6_INVESTMENT_POOL_OR_FX_REQUIRED")
    scopes={(row.get("account_key"),row.get("currency")) for row in scoped
            if isinstance(row,dict) and row.get("included") is True}
    if partial and scopes:
        raise ValueError("W6_PARTIAL_SECURITIES_BASIS_REQUIRED")
    if len(scopes)!=sum(bool(x.get("included") is True) for x in scoped if isinstance(x,dict)):
        raise ValueError("W6_DUPLICATE_CASH_SCOPE")
    full_cash, full_cash_missing = _cash_values(scopes, cash, fx, evaluated, verified_amount=True)
    for code, amount in full_cash.items():
        if code not in current:
            current[code]={"代碼":code,"顯示名稱":code.split("_")[0]+"現金","市值TWD":Decimal(0)}
        current[code]["市值TWD"]+=amount

    total=sum((row["市值TWD"] for row in current.values()),Decimal(0))
    if total<=0 and not partial and not full_cash_missing:
        raise ValueError("W6_INVESTMENT_POOL_EMPTY")
    actual=[{"代碼":code,"顯示名稱":row["顯示名稱"],
             "市值TWD":str(row["市值TWD"]),
             "權重":str(row["市值TWD"]/total) if total else ""}
            for code,row in sorted(current.items(),
                                   key=lambda kv:(-kv[1]["市值TWD"],kv[0]))]
    target_rows=[]
    for row in allocations:
        units=row["weight_units"]
        if type(units) is not int or units<=0:
            raise ValueError("W6_TARGET_WEIGHT_INVALID")
        code=_display_key(row)
        if not isinstance(code,str) or not code:
            raise ValueError("W6_TARGET_IDENTITY_MISSING")
        target_rows.append({"代碼":code,"顯示名稱":row.get("label") or code,
                            "權重":str(Decimal(units)/Decimal(1000000)),
                            "市值TWD":"" if partial or full_cash_missing else str(total*Decimal(units)/Decimal(1000000))})
    if len({x["代碼"] for x in target_rows})!=len(target_rows):
        raise ValueError("W6_DUPLICATE_TARGET_SYMBOL")
    targets = {row["代碼"]: Decimal(row["權重"]) for row in target_rows}
    pool = _confirmed_pool(market.get("confirmed_report_pool"), source, target[0], evaluated) if partial else None
    account_scope, relevant_cash, pool_reference = pool or (None, scopes, "")
    amounts, unpriced, excluded = {}, set(), []
    for row in positions:
        code = _display_key(row) or row["instrument_key"]
        key = row["account_key"], row["instrument_key"]
        if account_scope is not None and key[0] not in account_scope:
            excluded.append(f"{code}（目標池之外）")
        elif key in lookup:
            amounts[code] = amounts.get(code, Decimal(0)) + lookup[key]
        elif _number(row["quantity"], "W6_INVALID_QUANTITY") > 0:
            unpriced.add(code)
    pending_positions = source.get("pending_position_records", [])
    for row in pending_positions:
        code = _display_key(row) or row["instrument_key"]
        if account_scope is not None and row["account_key"] not in account_scope:
            excluded.append(f"{code}（目標池之外）")
        else:
            unpriced.add(code)
            excluded.append(f"{code}（本輪持倉待核）")
    unpriced.update(row["label"] for row in engine.get("menu14_report_details", {}).get("reported_unpriced", []))

    cash_seen = {(row["account_key"], row["currency"]) for row in cash
                 if type(row.get("reported_cash_minor")) is not int or row["reported_cash_minor"] != 0}
    cash_seen.update(cash_outside_cutoff)
    target_has_cash = any(code.endswith("_CASH") for code in targets)
    if partial and pool:
        drift_cash, pending_cash = _cash_values(relevant_cash, cash, fx, evaluated, verified_amount=False)
    else:
        drift_cash, pending_cash = full_cash, full_cash_missing
    for code, amount in drift_cash.items():
        amounts[code] = amounts.get(code, Decimal(0)) + amount

    outside_cash = cash_seen - relevant_cash
    aligned = not outside_cash and bool(pool or scopes or not target_has_cash)
    if outside_cash:
        excluded.extend(f"{currency} 現金（池外或待核）" for currency in sorted({c for _, c in outside_cash}))
    if target_has_cash and not aligned:
        excluded.append("正式目標含現金，當輪同池現金範圍待核")
    excluded.extend(f"{symbol}（未估值）" for symbol in sorted(unpriced))
    excluded.extend(pending_cash)
    drift_total = sum(amounts.values(), Decimal(0))
    comparable = not missing_target and aligned and not unpriced and not pending_cash and drift_total > 0
    excluded = sorted(set(excluded))
    drift = [] if missing_target else _drift_rows(amounts, targets, drift_total, comparable, unpriced, excluded)
    drift_scope = {
        "comparable": comparable,
        "basis": "已核同一目標投資池" if aligned else "目前僅列可核範圍",
        "total_twd": str(drift_total) if drift_total else "",
        "excluded": excluded, "source_reference": pool_reference,
    }
    approved_radar = engine.get("approved_report_radar")
    if approved_radar is None and not partial and "report_asset_classifications" in engine:
        spec = importlib.util.spec_from_file_location("family_w8_w6_report_radar",
            Path(__file__).with_name("w6_report_radar.py"))
        radar = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(radar)
        approved_radar = radar.build_report_radar(actual, target_rows, engine)
    out={
        "schema_version":"Family.W8.W6CurrentData.v1",
        "client_id":client,"member_alias":source["member_alias"],
        "source_db_sha256":source["source_db_sha256"],
        "source_digest":source["digest"],
        "run_id":engine["run_id"],"market_as_of":market["market_as_of"],
        "evaluation_at":engine["evaluation_at"],
        "current_total_twd":str(total) if not partial or lookup else "","actual":actual,
        "target":target_rows,"drift":drift,"drift_scope":drift_scope,
        "engine_result_sha256":_sha(engine),
        "approved_radar":approved_radar,
        "verified_sections":engine.get("approved_w6_section_content"),
        "target_key":target[0]["target_key"],
        "target_version":target[0]["version_no"],
        "target_source":target[0].get("target_source", "SQLITE"),
        "data_provenance":"SOURCE_BACKED",
        "report_content_state":"CALCULATION_READY__W6_RENDER_AND_QA_REQUIRED",
        "trade_authorization":"NONE"}
    if partial:
        missing=engine.get("missing_inputs")
        if (not isinstance(missing,list) or not missing
                or not all(isinstance(item,str) and item.strip() for item in missing)):
            raise ValueError("W6_PARTIAL_MISSING_INPUTS_REQUIRED")
        out.update(analysis_contract=analysis_contract,
                   comparison_basis=engine["comparison_basis"],
                   missing_inputs=missing, market_as_of_kind=market.get("market_as_of_kind", "VERIFIED_QUOTE"),
                   positions_unvalued_count=len(keys-set(lookup))+len(pending_positions),
                   report_content_state="CURRENT_ANALYSIS_PARTIAL",
                   formal_output_eligible=False)
    if member_partial and "menu14_report_details" in engine:
        details = engine["menu14_report_details"]
        if not isinstance(details, dict):
            raise ValueError("W6_MEMBER_REPORT_DETAILS_INVALID")
        out["menu14_report_details"] = details
    if full_cash_missing:
        out["cash_issues"] = full_cash_missing
    out["digest"]=_sha(out)
    return out
