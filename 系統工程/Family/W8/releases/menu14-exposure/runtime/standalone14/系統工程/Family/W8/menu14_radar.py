"""Select independently scorable Menu 14 portfolios from verified report data."""
from collections import defaultdict
from decimal import Decimal
import importlib.util
from pathlib import Path
import re


SGOV_ROLES = {"SGOV_BOND", "SGOV_DRY"}
REFERENCE_STATUSES = {"REFERENCE", "PROVISIONAL", "ASSUMED"}


def _load_radar():
    spec = importlib.util.spec_from_file_location(
        "menu14_w6_radar", Path(__file__).with_name("w6_report_radar.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _position_identity(row):
    return row.get("account_key"), row.get("instrument_key")


def _display_symbol(row):
    ticker = row.get("ticker")
    instrument = row.get("instrument_key")
    if ticker == "SGOV" and instrument in SGOV_ROLES:
        return instrument
    if not ticker and instrument and re.fullmatch(r"CASH_[A-Z]{3}", instrument):
        return instrument[5:] + "_CASH"
    return ticker or instrument


def _known_classes(classes, symbols, radar):
    valid_classes = radar.valid_asset_classes()
    result = {}
    for symbol in symbols:
        # Document-approved allocation roles still point to the same fund.
        # Use an explicitly supplied role classification first and never
        # attribute holdings of the fund to either role.
        row = classes.get(symbol, classes.get("SGOV") if symbol in SGOV_ROLES else None)
        if not isinstance(row, dict):
            continue
        class_id = row.get("class_id")
        tenor = row.get("tenor", "none")
        source = row.get("source_reference")
        if (isinstance(class_id, str) and class_id in valid_classes
                and isinstance(tenor, str) and tenor in radar.TENORS
                and isinstance(source, str) and source.strip()):
            result[symbol] = row
    return result


def _classifier_scope(symbols, classified):
    assumed, sources = [], set()
    for symbol in sorted(symbols & classified.keys()):
        row = classified[symbol]
        sources.add(row["source_reference"])
        basis = row.get("basis")
        status = row.get("status")
        if (isinstance(status, str) and status in REFERENCE_STATUSES) or basis:
            entry = {key: row[key] for key in ("class_id", "source_reference")}
            entry["symbol"] = symbol
            if isinstance(basis, str) and basis.strip():
                entry["basis"] = basis
            assumed.append(entry)
    return assumed, sorted(sources)


def _reported_cash(planning, amounts):
    cash = defaultdict(Decimal)
    excluded, sources = set(), set()
    for currency, _, _, _, converted, source in planning.get("cash_rows", []):
        symbol = f"{currency}_CASH"
        value = Decimal(converted)
        # The score uses long-only weights. A cash-valued ledger position
        # also precludes adding reported cash for the same currency twice.
        if (value < 0 or symbol in amounts or not isinstance(source, str)
                or not source.strip() or not re.fullmatch(r"[A-Z]{3}", currency)):
            excluded.add(currency)
            continue
        if value > 0:
            cash[symbol] += value
            sources.add(source)
    return dict(cash), sorted(excluded), sorted(sources)


def build_menu14_radar(valuations, positions, amounts, weights, classes, binding, *, planning=None):
    """Score eligible present holdings and approved targets with separate scopes.

    Current scores are normalized over classified, priced positions and
    eligible reported cash. Target scores use every positive approved weight.
    Neither side borrows values or classifications from the other portfolio.
    """
    radar = _load_radar()
    planning = planning or {}
    priced = {symbol: value for symbol, value in amounts.items() if value > 0}
    targets = {symbol: weight for symbol, weight in weights.items() if weight > 0}
    symbols = priced.keys() | targets.keys()
    assessed_classes = _known_classes(classes, symbols, radar)
    classifiable = assessed_classes.keys() | {symbol for symbol in symbols if radar.CASH_SYMBOL.fullmatch(symbol)}
    unknown_current = sorted(priced.keys() - classifiable)
    unknown_target = sorted(targets.keys() - classifiable)
    selected = {symbol: value for symbol, value in priced.items() if symbol in classifiable}
    cash, excluded_cash, cash_sources = _reported_cash(planning, priced)
    current = {**selected, **cash}
    current_basis = sum(current.values(), Decimal())
    can_score_current, can_score_target = bool(current), bool(targets and not unknown_target)
    if not (can_score_current or can_score_target):
        return None

    priced_positions = [row for row in valuations if Decimal(row["market_value_twd"]) > 0]
    observed = {_position_identity(row) for row in valuations}
    unpriced = sorted({_display_symbol(row) for row in positions
                       if _position_identity(row) not in observed and Decimal(row.get("quantity", "1")) > 0})
    current_assumptions, current_sources = _classifier_scope(set(selected), assessed_classes)
    target_assumptions, target_sources = _classifier_scope(set(targets), assessed_classes)
    current_reference = bool(unpriced or unknown_current or current_assumptions or excluded_cash
                             or planning.get("cash_unavailable"))
    scope = {
        "current": {
            "status": ("REFERENCE" if current_reference else "COMPLETE") if can_score_current else "UNAVAILABLE",
            "priced_position_count": len(priced_positions),
            "assessed_position_count": sum(_display_symbol(row) in selected for row in priced_positions),
            "basis_twd": format(current_basis, "f"),
            "priced_holdings_twd": format(sum(priced.values(), Decimal()), "f"),
            "assessed_holdings_twd": format(sum(selected.values(), Decimal()), "f"),
            "cash_twd": format(sum(cash.values(), Decimal()), "f") if cash or planning.get("cash_twd") is not None else None,
            "cash_unavailable": bool(planning.get("cash_unavailable")),
            "excluded_cash_currencies": excluded_cash,
            "unpriced_symbols": unpriced,
            "unclassified_symbols": unknown_current,
            "assumed_classes": current_assumptions,
            "classification_sources": current_sources,
            "cash_sources": cash_sources,
        },
        "target": {
            "status": ("REFERENCE" if target_assumptions else "COMPLETE") if can_score_target else "UNAVAILABLE",
            "unclassified_symbols": unknown_target,
            "assumed_classes": target_assumptions,
            "classification_sources": target_sources,
        },
    }
    source = "W6 十七類六情境評等 v1.0；本戶已核估值及核准目標，分類來源見各側範圍。"
    actual = [{"代碼": symbol, "權重": str(value / current_basis)} for symbol, value in current.items()]
    target = [{"代碼": symbol, "權重": str(value)} for symbol, value in targets.items()]
    calculated = radar.build_report_radar(actual, target, {
        **binding,
        "report_asset_classifications": {
            **binding, "assets": assessed_classes,
            "data_provenance": "SOURCE_BACKED", "source_reference": source,
        },
    }, target_only=not can_score_current, current_only=not can_score_target)
    return {**calculated, "scope": scope}
