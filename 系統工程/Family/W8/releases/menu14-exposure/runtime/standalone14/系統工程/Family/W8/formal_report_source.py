"""Four-member W6 current-report intake from authenticated official W5 snapshots.

Keeps confirmed holdings, reported evidence and hypothetical scenarios separate.
Never converts historical prices or provisional values into live NAV or executable
funding. This is an input to approved W6 rendering, not a new 30-page renderer.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import importlib.util
import json
from pathlib import Path


def _digest(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
                    separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest()


def latest_review_summary(snapshot, *, file_id):
    """Select a saved review independently of the archived report date or target."""
    records = [row for row in snapshot.get("holdings_reviews", {}).values()
               if row["record"].get("file_id") == file_id]
    if not records:
        return None

    def dated(value):
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            raise ValueError("REVIEW_TIMEZONE_REQUIRED")
        return stamp

    saved = max(records, key=lambda row: (dated(row["record"]["checked_at_utc"]),
                                         dated(row["saved_at_utc"]), row["review_id"]))
    record = saved["record"]
    target = record["original_target"]
    moment = dated(record["checked_at_utc"]).astimezone(timezone(timedelta(hours=8)))
    adoption = snapshot.get("holdings_review_adoptions", {}).get(saved["review_id"])
    if adoption and (adoption["file_id"] != file_id or adoption["adoption_status"] != "ADOPTED"):
        raise ValueError("REVIEW_ADOPTION_RECEIPT_MISMATCH")
    target_label = {
        "SQLITE": f"帳本第 {target['version']} 版",
        "DOCUMENT": f"核准文件 {target['version']}",
    }[target["source"]]
    status = "已採用" if adoption else "未採用"
    return {
        "review_id": saved["review_id"], "checked_at_taipei": moment.isoformat(),
        "original_target": {name: target[name] for name in ("source", "target_key", "version")},
        "adoption_status": "ADOPTED" if adoption else "NOT_ADOPTED",
        "adopted_target_version": adoption["version"] if adoption else None,
        "text": (f"最近一次健檢（{moment:%Y-%m-%d}，台灣時間）｜"
                 f"當輪目標依據為{target_label}｜{status}"
                 + (f"，寫入帳本第 {adoption['version']} 版" if adoption else "")),
    }


def _known(row):
    return row.get("value_state")=="KNOWN"


def _qty(value):
    if value is None:
        return None
    try:
        d=Decimal(str(value))
    except (InvalidOperation,TypeError,ValueError):
        return None
    if not d.is_finite() or d<0:
        return None
    return format(d,"f")


def _position_time(value):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None
    return stamp.astimezone(timezone.utc) if stamp.utcoffset() is not None else None


_EQUITY_W6_CLASSES = {f"S{i:02}" for i in range(1, 12)}


def _is_equity_position(instrument, classes):
    kind = instrument.get("instrument_type")
    ticker = instrument.get("ticker")
    if kind in {"BOND", "CASH", "債券", "債券ETF", "現金"} or ticker == "SGOV":
        return False
    if kind in {"STOCK", "EQUITY", "股票", "股票ETF"}:
        return True
    # A generic ETF or legacy unclassified row uses the approved W6 asset class.
    symbol = ticker or instrument["instrument_key"]
    classification = classes.get(symbol, {})
    if not isinstance(classification, dict) or classification.get("class_id") not in _EQUITY_W6_CLASSES:
        return False
    venue = classification.get("market")
    held_market = instrument.get("exchange_code")
    if symbol == "VALU" and venue is not None:
        spec = importlib.util.spec_from_file_location(
            "menu14_position_listing", Path(__file__).with_name("menu14_w6_resources.py"))
        identity = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(identity)
        currency = instrument.get("quote_currency")
        key = identity.quote_key(symbol, held_market, currency)
        return key == identity.quote_key(symbol, venue, currency) and identity.approved_fund_quote(key, {})
    return venue in (None, held_market)


def _report_position_rows(tables, history, equities):
    positions = tables.get("portfolio_position", [])
    if history is None:
        yield from ((row, 0) for row in positions)
        return
    # Use the original history only for the scoped securities. Preserve the
    # normal projection for every other asset, including the existing bond roles.
    yield from ((row, 0) for row in positions if row["instrument_key"] not in equities)
    yield from ((row, 0) for row in history if row["instrument_key"] in equities)

    # Reuse the sealed-owner event contract used by the existing read projection.
    spec = importlib.util.spec_from_file_location("menu14_post_trade_contract",
                                                 Path(__file__).with_name("post_trade_state.py"))
    post_trade = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(post_trade)
    sealed = {row["run_id"] for row in tables.get("portfolio_snapshot_run", [])
              if row.get("run_state") == "SEALED"}
    for row in tables.get("portfolio_snapshot_item", []):
        if (row.get("domain_code") != post_trade.DOMAIN or row.get("field_key") != "quantity_decimal"
                or row.get("value_state") != "KNOWN" or row.get("run_id") not in sealed):
            continue
        account, key = row["entity_key"].split("|", 1)
        if key in equities:
            yield {
                "account_key": account, "instrument_key": key,
                "as_of_utc": row["source_observed_at_utc"], "recorded_at_utc": row.get("recorded_at_utc"),
                "quantity_decimal": row["value_text"], "position_source_reference": row.get("source_reference"),
            }, 1


def _latest_current_positions(tables, cutoff=None, *, position_classes=None, position_history=None):
    instruments = {row["instrument_key"]: row for row in tables.get("portfolio_instrument", [])}
    accounts = {row["account_key"] for row in tables.get("portfolio_account", [])}
    classes = position_classes or {}
    equities = ({key for key, instrument in instruments.items() if _is_equity_position(instrument, classes)}
                if cutoff is not None else set())
    latest, candidates = {}, {}
    for row, priority in _report_position_rows(tables, position_history, equities):
        account, key = identity = row["account_key"], row["instrument_key"]
        if account not in accounts or key not in instruments:
            raise ValueError("W6_POSITION_IDENTITY_INCONSISTENT")
        if key in equities:
            candidates[identity] = {"account_key": account, "instrument_key": key,
                                    "ticker": instruments[key].get("ticker")}
            stamp = _position_time(row.get("as_of_utc"))
            reference = row.get("position_source_reference")
            if (stamp is None or stamp > cutoff or _qty(row.get("quantity_decimal")) is None
                    or not isinstance(reference, str) or not reference.strip()):
                continue
            recorded = _position_time(row.get("recorded_at_utc")) if row.get("recorded_at_utc") else stamp
            if recorded is None or recorded > cutoff:
                continue
            rank = stamp, priority, recorded, row["as_of_utc"]
        else:
            rank = (row["as_of_utc"],)
        if identity not in latest or rank > latest[identity][0]:
            latest[identity] = rank, row
    missing = [candidates[key] for key in sorted(candidates.keys() - latest.keys())]
    result = []
    for (account, key), (_, row) in sorted(latest.items()):
        if cutoff is not None and "quantity_decimal" in row and row["quantity_decimal"] is None:
            missing.append({"account_key": account, "instrument_key": key,
                            "ticker": instruments[key].get("ticker"), "reason": "本輪股數未填"})
            continue
        amount = _qty(row.get("quantity_decimal"))
        if amount is None:
            raise ValueError("W6_POSITION_QUANTITY_INVALID")
        if key in equities and position_history is not None and Decimal(amount) == 0:
            continue
        item = {
            "account_key": account, "instrument_key": key,
            "ticker": instruments[key].get("ticker"), "label": instruments[key].get("instrument_label"),
            "quantity": amount, "as_of_utc": row["as_of_utc"],
            "source_reference": row.get("position_source_reference"),
            "cost_basis_state": row.get("cost_state", "UNKNOWN"),
            "market_value_state": "UNKNOWN", "market_value_twd": None}
        if cutoff is not None:
            item["cost"] = {field: row.get(field) for field in
                            ("cost_state", "cost_currency", "cost_basis_total_decimal",
                             "cost_per_unit_decimal", "cost_source_reference")}
        result.append(item)
    confirmed_zero = bool(cutoff and latest and not missing and all(
        _qty(row.get("quantity_decimal")) is not None
        and Decimal(row["quantity_decimal"]) == 0
        and (stamp := _position_time(row.get("as_of_utc"))) is not None and stamp <= cutoff
        and isinstance(row.get("position_source_reference"), str)
        and row["position_source_reference"].strip()
        for _, row in latest.values()))
    return result, missing, confirmed_zero


def _broker_supplements(tables, positions, cutoff):
    """Reconcile sealed owner totals with the ledger, for report valuation only."""
    sealed = {r["run_id"]: _position_time(r.get("sealed_at_utc"))
              for r in tables.get("portfolio_snapshot_run", []) if r.get("run_state") == "SEALED"}
    sources = defaultdict(dict)
    required = {"owner_correction_json", "accepted_W6_broker_holdings_json"}
    for r in tables.get("portfolio_snapshot_item", []):
        stamp = sealed.get(r.get("run_id"))
        if (stamp and stamp <= cutoff and r.get("domain_code") == "W6_ACCEPTED_SOURCE"
                and r.get("entity_key") == "SOURCE" and r.get("field_key") in required
                and _known(r) and r.get("source_reference")):
            sources[r["run_id"]][r["field_key"]] = r
    if not sources:
        return [], []
    # Use a single sealed intake. An identical correction copied into a later
    # intake retains its earliest known date, so it cannot undo newer trades.
    latest = sources[max(sources, key=lambda run: (sealed[run], run))]
    if required - latest.keys():
        return [], []
    correction = json.loads(latest["owner_correction_json"]["value_text"])
    brokers = json.loads(latest["accepted_W6_broker_holdings_json"]["value_text"])
    extra, unresolved = [], []
    for symbol, total in correction.get("taiwan_quantities", {}).items():
        detail_key = symbol + "_correction"
        detail = correction.get(detail_key, {})
        if not detail or detail.get("total_quantity") != total:
            continue
        held = [p for p in positions if p.get("ticker") == symbol]
        if not held:
            continue
        total = Decimal(str(total))
        if sum(Decimal(p["quantity"]) for p in held) == total:
            continue
        first = min(sealed[run] for run, fields in sources.items()
                    if "owner_correction_json" in fields and
                    json.loads(fields["owner_correction_json"]["value_text"]).get(detail_key) == detail)
        if any(_position_time(p["as_of_utc"]) > first for p in held):
            unresolved.append({k: held[0][k] for k in ("account_key", "instrument_key", "ticker")})
            continue
        rows = [b for b in brokers if b.get("symbol") == symbol and b.get("currency") == "TWD"]
        primary = Decimal(str(detail.get("screenshot_broker_quantity", "-1")))
        other = Decimal(str(detail.get("other_broker_quantity", "-1")))
        labels = {b.get("broker_label") for b in rows}
        others = [b for b in rows if Decimal(str(b["quantity"])) == other]
        if (len(held) != 1 or len(rows) != 2 or len(labels) != 2 or not all(labels)
                or len(others) != 1 or primary <= 0 or other <= 0 or primary + other != total
                or Decimal(held[0]["quantity"]) != primary
                or sorted(Decimal(str(b["quantity"])) for b in rows) != sorted((primary, other))):
            unresolved.append({k: held[0][k] for k in ("account_key", "instrument_key", "ticker")})
            continue
        label = others[0]["broker_label"]
        p = held[0]
        extra.append(dict(account_key="W6:" + label, instrument_key=p["instrument_key"],
                          ticker=symbol, label=p.get("label"), quantity=format(other, "f"),
                          as_of_utc=first.isoformat(),
                          source_reference=latest["owner_correction_json"]["source_reference"],
                          cost={}, cost_basis_state="UNKNOWN", market_value_state="UNKNOWN",
                          market_value_twd=None, report_broker_label=label))
    return extra, unresolved


def _actual_user_evidence(tables):
    """Explicitly group true statements and hypothetical rows into two ledgers."""
    allrows=tables.get("portfolio_snapshot_item",[])
    source_labels={
        "OWNER_SCREENSHOT_SOURCE":"SCREENSHOT_AS_DISPLAYED",
        "W6_ACCEPTED_SOURCE":"ACCEPTED_HISTORICAL_W6",
        "USER_CONFIRMED_REAL_HOLDING_VALUE":"OWNER_CONFIRMED_REAL",
        "HOLDING":"REPORTED_HOLDING",
        "HYPOTHETICAL_ALLOCATION":"HYPOTHETICAL_ONLY",
    }
    result=defaultdict(dict)
    latest_at={}
    for row in allrows:
        source=source_labels.get(row.get("domain_code"))
        if source is None or not _known(row):
            continue
        ent=row.get("entity_key")
        field=row.get("field_key")
        if not ent or not field:
            continue
        key=(source,ent,field)
        asof=row.get("source_observed_at_utc") or row.get("recorded_at_utc") or ""
        if key in latest_at and asof<latest_at[key]:
            continue
        latest_at[key]=asof
        result[(source,ent)][field]={
            "value":row.get("value_text") if row.get("value_text") is not None
                    else row.get("value_integer_minor"),
            "unit":row.get("unit"),
            "currency":row.get("currency_code"),
            "as_of_utc":asof,
            "source_reference":row.get("source_reference")}
    actual=[]
    hypothetical=[]
    for (source,ent),values in sorted(result.items()):
        r={"evidence_tier":source,"entity":ent,"fields":values}
        if source=="HYPOTHETICAL_ONLY":
            hypothetical.append(r)
        else:
            actual.append(r)
    return actual,hypothetical


def _cash_history(tables):
    digits = {row["currency_code"]: row["minor_digits"]
              for row in tables.get("currency_registry", [])
              if row.get("data_state") == "VERIFIED"
              and type(row.get("minor_digits")) is int and row["minor_digits"] >= 0}
    fields = ("as_of_utc", "version", "cash_snapshot_id", "reported_cash_minor",
              "reported_cash_basis", "normalized_settled_minor", "pending_payable_minor",
              "reserved_minor", "data_state", "source_reference")
    return [{**{key: row.get(key) for key in fields}, "account_key": row["account_key"],
             "currency": row["currency_code"], "minor_digits": digits.get(row["currency_code"])}
            for row in tables.get("cash_balance_snapshot", [])]


def cash_at(source, cutoff=None):
    """Select by actual timestamp within the report round, before taking the latest row."""
    history = source.get("cash_reports", source.get("current_cash_by_account_currency", []))
    keys, latest = set(), {}
    for row in history:
        key = row["account_key"], row["currency"]
        keys.add(key)
        try:
            stamp = datetime.fromisoformat(row["as_of_utc"].replace("Z", "+00:00"))
            if stamp.utcoffset() is None or (cutoff is not None and stamp > cutoff):
                continue
        except (AttributeError, TypeError, ValueError):
            continue
        rank = stamp, int(row.get("version") or 0), row.get("cash_snapshot_id") or ""
        if key not in latest or rank > latest[key][0]:
            latest[key] = rank, row
    return [pair[1] for _, pair in sorted(latest.items())], sorted(keys - latest.keys())


def _active_targets(tables, evaluation_at):
    spec = importlib.util.spec_from_file_location("family14_target_effective", Path(__file__).with_name("target_effective.py"))
    clock = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(clock)
    return clock.active_target_versions(tables.get("final_target_version", []), evaluation_at)


def _confirmed_target_details(tables, *, evaluation_at=None, active=None):
    """Only active, fully accepted million-unit confirmed targets enter W6."""
    allocations=tables.get("final_target_allocation", [])
    instruments={row["instrument_key"]:row for row in tables.get("portfolio_instrument", [])}
    # Resolve the effective revision before checking its allocation completeness.
    if active is None:
        active = _active_targets(tables, evaluation_at or datetime.now(timezone.utc))
    latest={}
    for version in active.values():
        if version.get("completeness_state")!="COMPLETE":
            continue
        key=(version["target_key"],version["version_no"])
        rows=[row for row in allocations if (row.get("target_key"),row.get("version_no"))==key]
        if (not rows or any(row.get("allocation_state")!="ACCEPTED"
                            or type(row.get("weight_units")) is not int
                            or row["weight_units"]<=0 for row in rows)
                or sum(row["weight_units"] for row in rows)!=1000000):
            continue
        identities=[row["instrument_key"] for row in rows]
        if len(identities)!=len(set(identities)) or any(k not in instruments for k in identities):
            raise ValueError("W6_TARGET_INSTRUMENT_INCONSISTENT")
        candidate={"target_key":key[0],"version_no":key[1],
                   "confirmed_at_utc":version.get("confirmed_at_utc"),
                   "effective_at_utc":version.get("effective_at_utc"),
                   "confirmation_source_reference":version.get("confirmation_source_ref"),
                   "allocations":[_allocation(row, instruments[row["instrument_key"]])
                                  for row in sorted(rows,key=lambda r:r["instrument_key"])]}
        latest[key[0]]=candidate
    return [latest[key] for key in sorted(latest)]


def _allocation(row, instrument):
    key = row["instrument_key"]
    ticker = instrument.get("ticker")
    return {
        "instrument_key": key, "ticker": ticker,
        "label": instrument.get("instrument_label"),
        "weight_units": row["weight_units"],
        "weight_fraction": str(Decimal(row["weight_units"])/Decimal(1000000)),
    }


def _document_details(target):
    return {
        "target_key": target["target_key"], "version_no": target["version"],
        "target_source": "DOCUMENT", "confirmed_at_utc": target["confirmed_at_utc"],
        "source_available_at_utc": target["effective_at_utc"],
        "confirmation_source_reference": target["source_reference"],
        "target_hash": target["target_hash"],
        "allocations": [_allocation(row, {"ticker": row["ticker"], "instrument_label": row["label"]})
                        for row in target["lines"]],
    }


def build_report_source(snapshot, *, account, expected_client_id, file_id=None,
                        approved_document_target=None, position_cutoff=None, position_classes=None):
    if not isinstance(snapshot,dict) or snapshot.get("schema_version")!="Family.W5.W1Snapshot.v1":
        raise ValueError("VERIFIED_W5_SNAPSHOT_REQUIRED")
    if snapshot.get("client_id")!=expected_client_id or not isinstance(expected_client_id,str):
        raise PermissionError("REPORT_CLIENT_MISMATCH")
    family={"MOU":"mou","JO":"Joseph","AR":"Arthur","LI":"Lilian"}
    if account not in family:
        raise PermissionError("REPORT_ACCOUNT_UNKNOWN")
    identity=snapshot.get("identity",{})
    if (identity.get("client_id")!=expected_client_id
        or identity.get("family_alias")!=family[account]):
        raise PermissionError("REPORT_IDENTITY_MISMATCH")
    tables=snapshot.get("tables")
    if not isinstance(tables,dict):
        raise ValueError("REPORT_TABLES_MISSING")
    for name,rows in tables.items():
        if not isinstance(rows,list) or any(
            x.get("client_id",expected_client_id)!=expected_client_id
            for x in rows if isinstance(x,dict)):
            raise PermissionError("REPORT_CROSS_CLIENT_RECORD")
    actual,hypothetical=_actual_user_evidence(tables)
    cutoff = _position_time(position_cutoff)
    if position_cutoff is not None and cutoff is None:
        raise ValueError("W6_POSITION_CUTOFF_INVALID")
    position_history = snapshot.get("position_history") if cutoff is not None else None
    if position_history is not None:
        history_tables = {**tables, "portfolio_position": position_history}
        if (_digest(history_tables) != snapshot.get("historical_payload_digest")
                or any(row.get("client_id", expected_client_id) != expected_client_id
                       for row in position_history)):
            raise PermissionError("REPORT_POSITION_HISTORY_BINDING_MISMATCH")
    positions, pending_positions, confirmed_zero = _latest_current_positions(
        tables, cutoff, position_classes=position_classes, position_history=position_history)
    if account == "JO" and cutoff is not None:
        additions, unresolved = _broker_supplements(tables, positions, cutoff)
        positions.extend(additions)
        pending_positions.extend(unresolved)
    versions=[x for x in tables.get("final_target_version",[])
              if x.get("lifecycle_state")=="CONFIRMED"]
    versions.sort(key=lambda x:(str(x.get("target_key","")),int(x.get("version_no",0))))
    confirmations={}
    for row in versions:
        key=(row["target_key"],row["version_no"])
        weights=[r for r in tables.get("final_target_allocation",[])
                 if r.get("target_key")==key[0] and r.get("version_no")==key[1]]
        if weights and sum(int(x["weight_units"]) for x in weights)==1000000:
            confirmations[key]={"target_key":key[0],"version_no":key[1],
                                "confirmed_at_utc":row.get("confirmed_at_utc"),
                                "allocation_count":len(weights)}
    target_cutoff = cutoff or datetime.now(timezone.utc)
    active_targets = _active_targets(tables, target_cutoff)
    target_details=_confirmed_target_details(tables, active=active_targets)
    if (account == "JO" and approved_document_target is not None
            and "LONG_TERM" not in active_targets):
        document = _document_details(approved_document_target(snapshot))
        available_at = _position_time(document["source_available_at_utc"])
        confirmed_at = _position_time(document["confirmed_at_utc"]) or available_at
        if available_at is not None and max(available_at, confirmed_at) <= target_cutoff:
            target_details.append(document)
    available=bool(target_details)
    # The analysis selects the round's cash from this readonly history.
    cash=_cash_history(tables)
    latest_cash, _ = cash_at({"cash_reports": cash})
    source={"schema_version":"Family.W8.FormalReportSource.v1",
            "client_id":expected_client_id,"member_alias":family[account],
            "source_db_sha256":snapshot.get("source_sha256"),
            "snapshot_payload_sha256":snapshot.get("payload_digest"),
            "report_scope":"AUTHENTICATED_HISTORICAL_OR_REPORTED_INPUT",
            "actual_position_records":positions,
            "portfolio_account_keys":sorted({row["account_key"] for row in tables.get("portfolio_account", [])}),
            "actual_user_evidence":actual,
            "hypothetical_evidence_separate":hypothetical,
            "cash_reports":cash,
            "formal_confirmed_targets":list(confirmations.values()),
            "current_confirmed_target_details":target_details,
            "current_cash_by_account_currency":latest_cash,
            "reporting_flags":{
                "current_live_market_valuation_verified":False,
                "confirmed_target_available":available,
                "deployable_cash_certified":False,
                "w6_v16_renderer_data_complete":False},
            "trade_authorization":"NONE"}
    if cutoff is not None:
        source["position_cutoff_utc"] = cutoff.isoformat()
        source["pending_position_records"] = pending_positions
        if confirmed_zero:
            source["confirmed_zero_positions"] = True
    if file_id:
        try:
            summary = latest_review_summary(snapshot, file_id=file_id)
        except (ValueError, KeyError, TypeError, AttributeError):
            summary = None
            source["review_summary_status"] = "UNAVAILABLE"
        if summary is not None:
            source["latest_review_summary"] = summary
        elif snapshot.get("holdings_review_read_status") == "UNAVAILABLE":
            source["review_summary_status"] = "UNAVAILABLE"
    source["digest"]=_digest(source)
    return source
