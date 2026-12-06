"""W8 -> accepted W6 v16: canonical, member-scoped current/target/drift data.

This is a DATA adapter, not a replacement for W6 v16's accepted 14-chapter
HTML/PDF/XLSX renderer. It requires current source-backed valuations and a
verified W5/Mentor same-run output. It never reads old Joseph report_data.
"""
from decimal import Decimal, InvalidOperation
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


def _unassigned_target_tickers(allocations):
    return {row["ticker"] for row in allocations
            if row.get("ticker") and _display_key(row) != row["ticker"]}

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
    if not target:
        raise ValueError("W6_FINAL_TARGET_NOT_CONFIRMED")
    if len(target)!=1:
        raise ValueError("W6_MULTIPLE_CONFIRMED_TARGETS_REQUIRE_KEY")
    allocations=target[0].get("allocations",[])
    if not allocations or sum(int(x["weight_units"]) for x in allocations)!=1000000:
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

    # Cash inside the explicitly included investment pool is valued, but its
    # reported amount does not establish deployable/settled funds.
    cash=source.get("current_cash_by_account_currency",[])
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
    source_cash={(row["account_key"],row["currency"]):row for row in cash}
    if not scopes.issubset(source_cash):
        raise ValueError("W6_CASH_SCOPE_MISSING")
    for account,currency in sorted(scopes):
        row=source_cash[(account,currency)]
        if row.get("data_state")!="VERIFIED":
            raise ValueError("W6_LATEST_CASH_NOT_VERIFIED")
        amount=_number(row.get("reported_cash_minor"),"W6_CASH_UNKNOWN")/Decimal(100)
        if currency=="TWD":
            rate=Decimal(1)
        else:
            evidence=fx.get(currency)
            if (not isinstance(evidence,dict) or not evidence.get("source_reference")
                    or evidence.get("verified") is not True):
                raise ValueError("W6_FX_UNVERIFIED")
            rate=_number(evidence.get("rate"),"W6_FX_INVALID")
            if _utc(evidence.get("as_of"))>evaluated:
                raise ValueError("W6_FUTURE_FX")
        code=currency+"_CASH"
        if code not in current:
            current[code]={"代碼":code,"顯示名稱":currency+"現金","市值TWD":Decimal(0)}
        current[code]["市值TWD"]+=amount*rate

    total=sum((row["市值TWD"] for row in current.values()),Decimal(0))
    if total<=0 and not partial:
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
                            "市值TWD":"" if partial else str(total*Decimal(units)/Decimal(1000000))})
    if len({x["代碼"] for x in target_rows})!=len(target_rows):
        raise ValueError("W6_DUPLICATE_TARGET_SYMBOL")
    target_map={x["代碼"]:x for x in target_rows}
    unassigned_role_symbols=_unassigned_target_tickers(allocations)
    drift=[]
    for code in sorted(set(current)|set(target_map)):
        if partial:
            priced=current.get(code)
            known_weight=priced["市值TWD"]/total if priced is not None and total else None
            target_weight=(None if code in unassigned_role_symbols else
                           Decimal(target_map[code]["權重"]) if code in target_map else Decimal(0))
            drift.append({"標的":code,"實際金額TWD":str(priced["市值TWD"]) if priced is not None else "",
                          "目標金額TWD":"","差異TWD":"",
                          "實際權重":str(known_weight) if known_weight is not None else "",
                          "目標權重":str(target_weight) if target_weight is not None else "",
                          "差異百分點":str((known_weight-target_weight)*100)
                          if known_weight is not None and target_weight is not None else ""})
            continue
        cv=current.get(code,{}).get("市值TWD",Decimal(0))
        tv=Decimal(target_map[code]["市值TWD"]) if code in target_map else Decimal(0)
        drift.append({"標的":code,"實際金額TWD":str(cv),"目標金額TWD":str(tv),
                      "差異TWD":str(cv-tv),
                      "實際權重":str(cv/total),
                      "目標權重":str(tv/total),
                      "差異百分點":str((cv-tv)*Decimal(100)/total)})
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
        "target":target_rows,"drift":drift,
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
                   positions_unvalued_count=len(keys-set(lookup)),
                   report_content_state="CURRENT_ANALYSIS_PARTIAL",
                   formal_output_eligible=False)
    if member_partial and "menu14_report_details" in engine:
        details = engine["menu14_report_details"]
        if not isinstance(details, dict):
            raise ValueError("W6_MEMBER_REPORT_DETAILS_INVALID")
        out["menu14_report_details"] = details
    out["digest"]=_sha(out)
    return out
