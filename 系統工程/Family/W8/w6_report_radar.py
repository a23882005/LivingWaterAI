"""Produce Menu 14's four radar charts using the approved W6 rules."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re


RULES = Path(__file__).resolve().parents[1] / "W6" / "runtime"
MATRIX_NAME = "W6_17類六情境攻防評等_v1.0.json"
MATRIX_SHA256 = "82cb6087226f669f0ef5b13d1284ee1ebec36cf4497f5af3772a48befce7f11b"
CASH_SYMBOL = re.compile(r"[A-Z]{3}_CASH")
TENORS = {"none", "short", "medium", "long"}


def _load_matrix():
    matrix_bytes = (RULES / MATRIX_NAME).read_bytes()
    if sha256(matrix_bytes).hexdigest() != MATRIX_SHA256:
        raise ValueError("W6_REPORT_RADAR_RULE_TABLE_CHANGED")
    return json.loads(matrix_bytes)


def valid_asset_classes():
    return {row["id"] for row in _load_matrix()["rows"]}


def build_report_radar(actual, target, engine, *, target_only=False, current_only=False):
    """Calculate the full report by default, or one explicitly selected side."""
    if target_only and current_only:
        raise ValueError("W6_REPORT_RADAR_SIDE_CONFLICT")
    classifications = engine.get("report_asset_classifications")
    binding = ("client_id", "source_db_sha256", "run_id")
    if not isinstance(classifications, dict):
        raise ValueError("W6_REPORT_RADAR_CLASSIFICATION_SOURCE_INVALID")
    reference = classifications.get("source_reference")
    class_rows = classifications.get("assets")
    if (any(classifications.get(key) != engine.get(key) for key in binding)
            or classifications.get("data_provenance") != "SOURCE_BACKED"
            or not isinstance(reference, str) or not reference.strip()
            or not isinstance(class_rows, dict)):
        raise ValueError("W6_REPORT_RADAR_CLASSIFICATION_SOURCE_INVALID")

    matrix = _load_matrix()
    valid_classes = {row["id"] for row in matrix["rows"]}
    holdings = {}
    sides = (("current", actual), ("target", target))
    if current_only:
        sides = sides[:1]
    elif target_only:
        sides = sides[1:]
    for name, rows in sides:
        holdings[name] = []
        for row in rows:
            symbol = row["代碼"]
            if CASH_SYMBOL.fullmatch(symbol):
                asset_class, tenor = "CASH", "none"
            else:
                classification = class_rows.get(symbol)
                if not isinstance(classification, dict):
                    raise ValueError(f"W6_REPORT_RADAR_MISSING_ASSET_CLASS: {symbol}")
                asset_class = classification.get("class_id")
                tenor = classification.get("tenor", "none")
                source = classification.get("source_reference")
                if (not isinstance(asset_class, str) or asset_class not in valid_classes
                        or not isinstance(source, str) or not source.strip()):
                    raise ValueError(f"W6_REPORT_RADAR_INVALID_ASSET_CLASS: {symbol}")
            holdings[name].append({"asset_id": symbol, "weight": float(row["權重"]),
                                   "class_id": asset_class, "tenor": tenor})

    spec = importlib.util.spec_from_file_location("family_w6_ordinal_report_rules",
                                                  RULES / "ordinal_reference.py")
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    views = {}
    for name, portfolio in holdings.items():
        for direction in ("defense", "attack"):
            results = [rules.portfolio_grade(portfolio, matrix, scenario, direction)
                       for scenario in matrix["scenario_order"]]
            views[f"{name}_{direction}"] = {"levels": [item["level"] for item in results],
                                           "raw": [item["raw"] for item in results]}
    return {"source_reference": reference, "data_provenance": "SOURCE_BACKED",
            "method": matrix["version"], "rule_table_sha256": MATRIX_SHA256,
            "scenario_order": matrix["scenario_order"], "views": views}
