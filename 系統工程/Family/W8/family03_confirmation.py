"""Shared Menu 03 confirmation bridge. The original C engine owns the result."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import importlib
import json
from pathlib import Path
import sys
from threading import RLock

RUNTIME = Path(__file__).resolve().parents[2] / "C-配置決策引擎＋Mentor整合" / "正式Runtime"
B_ID = "1vbaPznrzrDwZ17AeLXSLJErMrXwxPl1-"
B_SHA256 = "b2459c875e35e2226add3d40d01104fab7840495400578f98fe335d62220332a"
VERSION = "Family.Menu03.ConfirmWork6.v1.0.1"
_IMPORT_LOCK = RLock()
_ORIGINAL_PACKAGES = {"mentor_adjustment_loop", "work2", "work3", "work4", "work5", "work6"}


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def original_modules():
    with _IMPORT_LOCK:
        for name, module in tuple(sys.modules.items()):
            if name.split(".")[0] in _ORIGINAL_PACKAGES:
                origin = getattr(module, "__file__", None)
                if not origin or not Path(origin).resolve().is_relative_to(RUNTIME):
                    raise RuntimeError("FAMILY03_C_RUNTIME_ORIGIN_CONFLICT")
        sys.path.insert(0, str(RUNTIME))
        try:
            return tuple(importlib.import_module(name) for name in
                         ("mentor_adjustment_loop", "work2.benchmark_reader", "work5.core_engine"))
        finally:
            sys.path.remove(str(RUNTIME))


def from_verified_round(binding, round_sources):
    """Adapt the authenticated host's existing canonical source bundle for this preview."""
    if round_sources is None:
        return None
    if round_sources.get("binding") != binding:
        raise PermissionError("FAMILY03_CONFIRMATION_SOURCE_BINDING_MISMATCH")
    canonical = round_sources.get("canonical_input") or {}
    identity = canonical.get("identity", {})
    if canonical and identity.get("client_id") != binding["client_id"]:
        raise PermissionError("FAMILY03_CONFIRMATION_SOURCE_ACCOUNT_MISMATCH")
    return {
        **binding,
        "current_allocation": ((canonical.get("allocations") or {}).get("current_allocation") or {}).get("snapshot"),
        "run_id": identity.get("run_id"),
        "portfolio_id": identity.get("portfolio_id"),
        "v70_asset_framework": canonical.get("v70_asset_framework"),
        "fx_metadata": (canonical.get("capital_context") or {}).get("fx_metadata"),
        "original_source_references": [
            ref for ref in canonical["source_references"]
            if ref.get("source_kind") != "B_BENCHMARK_SOT"
        ] if canonical.get("source_references") else None,
        "evaluated_at": round_sources.get("evaluated_at"),
        "confirmation": round_sources.get("confirmation"),
        "benchmark": round_sources.get("benchmark"),
        "target_instruments": round_sources.get("target_instruments", {}),
        "preference_decisions": round_sources.get("preference_decisions"),
    }


def pending(code, missing=(), *, work6=None):
    response = {
        "status": "FAMILY03_CONFIRMATION_PENDING",
        "code": code,
        "缺項": list(missing),
        "confirmation_version": VERSION,
    }
    if work6 is not None:
        response["work6"] = work6
    return response


def source_reference(source_id, value, at, kind, reference):
    return {
        "source_id": source_id, "source_kind": kind, "owner": "CLIENT_PROJECT",
        "source_reference": reference, "source_fingerprint": digest(value),
        "source_fingerprint_algorithm": "SHA256", "source_version": VERSION,
        "as_of": at, "retrieved_at": None, "data_quality": "OK",
        "freshness": "UNKNOWN", "issue_codes": [], "source_native_status": None,
        "notes": None,
    }


def numeric(value):
    if isinstance(value, bool):
        raise ValueError("FAMILY03_INVALID_AMOUNT")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("FAMILY03_INVALID_AMOUNT") from None
    if not result.is_finite() or result < 0:
        raise ValueError("FAMILY03_INVALID_AMOUNT")
    return result


def at_time(value):
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if when.utcoffset() is None:
        raise ValueError("FAMILY03_TIMEZONE_REQUIRED")
    return when


def benchmark_inputs(reader, core, source, when):
    # The approved Drive ID and immutable 41-row workbook are release inputs.
    # Headers come from the approved binding; the workbook never approves itself.
    doc = source["benchmark"]
    path = Path(doc["path"]).resolve(strict=True)
    binding_path = Path(doc["binding_path"]).resolve(strict=True)
    binding_sha = sha256(binding_path.read_bytes()).hexdigest()
    if doc["binding_sha256"] != binding_sha:
        raise ValueError("FAMILY03_B_BINDING_SHA_MISMATCH")
    binding = reader.load_binding(binding_path)
    if (doc["drive_file_id"] != B_ID or path.name != reader.FORMAL_WORKBOOK_NAME
            or sha256(path.read_bytes()).hexdigest() != B_SHA256
            or binding.drive_file_id != B_ID or binding.expected_sha256 != B_SHA256):
        raise ValueError("FAMILY03_B_SOURCE_MISMATCH")
    if at_time(binding.retrieved_at) > when or at_time(binding.drive_modified_utc) > when:
        raise ValueError("FAMILY03_B_SOURCE_TIME_MISMATCH")
    data = reader.read_benchmark(path, binding, evaluation_date=when.date())
    eligible = data.get("formal_output_eligibility") or {}
    if eligible.get("eligible") is not True or eligible.get("scope") in (None, "NONE"):
        raise ValueError("FAMILY03_B_BINDING_NOT_ELIGIBLE")
    return path, binding_path, core._benchmark_reference_for_output(data), [
        core._normalize_work2_source_reference(ref) for ref in data["source_references"]
    ]


def proposal_from_preview(preview, current, source, at, confirmation_ref):
    # Only the displayed whole-portfolio weights enter the proposal.
    # The trusted producer supplies canonical metadata for target-only instruments.
    proposal = deepcopy(current)
    proposal.update(allocation_id="FAMILY03-PREVIEW:" + source["preview_sha256"],
                    stage="PROPOSED", as_of=at, confirmation_status="PENDING",
                    confirmed_at=None, confirmed_by=None)
    proposal["source_reference_ids"] = list(dict.fromkeys(
        [*current["source_reference_ids"], confirmation_ref]))
    positions = []
    current_by_symbol = {line["ticker"] or line["instrument_id"]: line
                         for line in current["positions"]}
    by_symbol = source.get("target_instruments", {})
    roles = preview.get("角色對照", {})
    denom = numeric(current["denominator"]["amount"])

    for symbol, units in preview["每百萬單位"].items():
        role = roles.get(symbol)
        template = by_symbol.get(symbol) or current_by_symbol.get(symbol)
        if role is not None:
            # A verified target cash role is a currency identity, even without a current balance.
            if role["ticker"] is None and role.get("currency"):
                template = {
                    "instrument_id": role["instrument_id"], "ticker": None,
                    "display_name": symbol, "asset_type": "CASH", "market": None,
                    "base_currency": role["currency"], "source_reference_ids": [confirmation_ref],
                }
            elif template is None and role["ticker"] in by_symbol:
                template = {**by_symbol[role["ticker"]], "instrument_id": role["instrument_id"]}
        if not template:
            raise KeyError("正式商品資料 " + symbol)
        position = {field: template[field] for field in
                    ("instrument_id", "ticker", "display_name", "asset_type",
                     "market", "base_currency", "source_reference_ids")}
        if role is not None:
            if (position["instrument_id"] != role["instrument_id"]
                    or position["ticker"] != role["ticker"]
                    or ("currency" in role and position["base_currency"] != role["currency"])):
                raise ValueError("FAMILY03_APPROVED_ROLE_MISMATCH")
        elif (position["ticker"] or position["instrument_id"]) != symbol:
            raise ValueError("FAMILY03_PROPOSAL_INSTRUMENT_MISMATCH")
        refs = list(dict.fromkeys([*position["source_reference_ids"], confirmation_ref]))
        weight = Decimal(units) / 1_000_000
        position.update(value_state="KNOWN", source_reference_ids=refs)
        position["weight"] = {**current["declared_total_weight"], "value": float(weight),
                              "as_of": at, "source_reference_ids": refs}
        position["portfolio_amount"] = {
            **current["denominator"], "amount": float(denom * weight),
            "as_of": at, "source_reference_ids": refs,
        }
        positions.append(position)
    proposal["positions"] = positions
    proposal["declared_total_weight"] = {
        **current["declared_total_weight"], "value": 1.0, "as_of": at,
        "source_reference_ids": proposal["source_reference_ids"],
    }
    return proposal


def preview_binding(preview, *, client_id, file_id):
    return {"client_id": client_id, "file_id": file_id, "revision": preview["revision"],
            "source_sha256": preview["帳本摘要"], "preview_sha256": digest(preview)}


def confirm(*, preview, payload, client_id, file_id, source_provider, validator, writer):
    """Resolve facts from the authenticated host, never from the confirmation payload."""
    fields = {"action", "owner_confirmed", "revision", "source_sha256"}
    if set(payload) != fields or payload["owner_confirmed"] is not True:
        raise ValueError("需要本人確認看過的全帳戶配置")
    if (payload["revision"], payload["source_sha256"]) != (preview["revision"], preview["帳本摘要"]):
        raise ValueError("方案或帳本已有更新，請重新讀取全帳戶目標")
    binding = preview_binding(preview, client_id=client_id, file_id=file_id)
    if source_provider is None:
        return pending("FAMILY03_ORIGINAL_SOURCES_REQUIRED",
                       ("本戶同輪整戶現況與來源", "原本人確認紀錄", "正式 B 表及核准綁定"))
    source = source_provider(deepcopy(binding))
    if not isinstance(source, dict):
        return pending("FAMILY03_ORIGINAL_SOURCES_REQUIRED", ("本戶同輪確認來源",))
    if any(source.get(k) != v for k, v in binding.items()):
        raise PermissionError("FAMILY03_CONFIRMATION_SOURCE_BINDING_MISMATCH")
    required = {
        "current_allocation": "本戶同輪整戶現況",
        "original_source_references": "本戶整戶現況與風險偏好的原件",
        "confirmation": "本人確認原回件",
        "evaluated_at": "本輪資料時點",
        "benchmark": "正式 B 表",
        "run_id": "原 Work6 輪次",
        "portfolio_id": "本戶組合識別",
        "fx_metadata": "本輪幣別基礎與換匯資料",
        "v70_asset_framework": "本輪大類配置狀態",
        "preference_decisions": "本戶同輪偏好與鎖定決定",
    }
    missing = [label for key, label in required.items() if key not in source or source[key] is None]
    benchmark = source.get("benchmark") or {}
    if not isinstance(benchmark, dict) or any(
            not benchmark.get(k) for k in ("binding_path", "binding_sha256")):
        missing.append("正式 B 表的核准綁定")
    if isinstance(benchmark, dict) and any(not benchmark.get(k) for k in ("path", "drive_file_id")):
        if "正式 B 表" not in missing:
            missing.append("正式 B 表")
    if missing:
        return pending("FAMILY03_ORIGINAL_SOURCES_REQUIRED", missing)
    proof = source["confirmation"]
    if not isinstance(proof, dict) or any(not proof.get(k) for k in
                                          ("event_id", "confirmed_at", "confirmed_by", "reference")):
        return pending("FAMILY03_CONFIRMATION_EVIDENCE_REQUIRED", ("本人確認原回件",))
    if (proof.get("client_id") != client_id or proof.get("preview_sha256") != binding["preview_sha256"]
            or proof.get("accepted") is not True):
        raise PermissionError("FAMILY03_CONFIRMATION_EVIDENCE_MISMATCH")
    at = source["evaluated_at"]
    when = at_time(at)
    if at_time(proof["confirmed_at"]) > when:
        raise ValueError("FAMILY03_CONFIRMATION_TIME_MISMATCH")
    current = deepcopy(source["current_allocation"])
    denominator = current.get("denominator") or {}
    if (current.get("stage") != "CURRENT" or denominator.get("value_state") != "KNOWN"
            or denominator.get("amount") is None or numeric(denominator["amount"]) <= 0
            or not current.get("as_of") or at_time(current["as_of"]) > when
            or not current.get("positions") or not current.get("declared_total_weight")
            or not current.get("source_reference_ids")):
        return pending("FAMILY03_CURRENT_ALLOCATION_REQUIRED", ("本戶同輪完整整戶現況",))
    event = "FAMILY03-CONFIRM:" + digest({"binding": binding, "event_id": proof["event_id"]})
    confirm_ref = "SRC_FAMILY03_CONFIRM"
    try:
        proposed = proposal_from_preview(preview, current, source, at, confirm_ref)
    except KeyError as error:
        return pending("FAMILY03_TARGET_INSTRUMENT_SOURCE_REQUIRED", (error.args[0],))
    engine, reader, core = original_modules()
    try:
        benchmark_path, binding_path, benchmark_reference, benchmark_sources = benchmark_inputs(
            reader, core, source, when)
    except (OSError, KeyError, ValueError) as error:
        return pending("FAMILY03_BENCHMARK_BINDING_REQUIRED",
                       ("正式 B 表／核准綁定", str(error) if isinstance(error, ValueError) else
                        type(error).__name__))
    refs = [*deepcopy(source["original_source_references"]), *benchmark_sources]
    refs.append(source_reference(confirm_ref, {"binding": binding, "confirmation": proof},
                                 proof["confirmed_at"], "CLIENT_PROJECT", proof["reference"]))
    canonical = {
        "contract_name": "LivingWaterAI.C.CanonicalInput", "contract_version": "C-W1-v1.0.1",
        "identity": {"client_id": client_id, "run_id": source["run_id"],
                     "portfolio_id": source["portfolio_id"], "request_id": event},
        "decision_phase": "PROPOSAL_REVIEW",
        "capital_context": {"total_investment_amount": deepcopy(current["denominator"]),
                            "base_currency": current["denominator"]["currency"],
                            "fx_metadata": deepcopy(source["fx_metadata"])},
        "allocations": {"current_allocation": {"value_state": "KNOWN", "snapshot": current, "reason": None},
                        "proposed_allocation": {"value_state": "KNOWN", "snapshot": proposed, "reason": None},
                        "final_target": {"value_state": "NONE", "snapshot": None, "reason": None}},
        "v70_asset_framework": deepcopy(source["v70_asset_framework"]),
        "benchmark_reference": benchmark_reference, "source_references": refs,
        "issues": [], "traceability": [],
    }
    adjustment = {
        "contract_name": "LivingWaterAI.C.Work6.AdjustmentRequest", "contract_version": "C-W6-v1.0.0",
        "adjustment_id": event, "requested_change_types": ["FINAL_TARGET_CONFIRMATION"],
        "weight_overrides": [], "preference_decisions": deepcopy(source["preference_decisions"]),
        "confirmation": {"action": "CONFIRM", "client_explicit_decision": "TRUE",
                         "confirmed_at": proof["confirmed_at"], "confirmed_by": proof["confirmed_by"],
                         "source_reference_ids": [confirm_ref]},
        "radar_scores": [], "source_references": [], "source_reference_ids": [confirm_ref],
    }
    schemas = RUNTIME / "contracts_c7"
    try:
        result = engine.run_mentor_adjustment_loop(
            canonical, adjustment_request=adjustment, benchmark_path=benchmark_path, binding_path=binding_path,
            input_schema_path=schemas / "05_C_Canonical_Input.schema.json",
            output_schema_path=schemas / "06_C_Canonical_Output.schema.json",
            work6_request_schema_path=schemas / "56_C_Work6_Adjustment_Request.schema.json",
            work6_output_schema_path=schemas / "57_C_Work6_Mentor_Adjustment_Result.schema.json",
            evaluated_at=at, previous_loop_result=source.get("previous_loop_result"))
    except (engine.AdjustmentLoopValidationError, core.ConfigurationEngineValidationError) as error:
        return pending("FAMILY03_WORK6_SOURCE_VALIDATION",
                       [row["code"] + " " + str(row.get("field_path") or "")
                        for row in error.issues], work6={"call_count": 1})
    gate = (result.get("final_target_engine_result") or {}).get("formal_output_eligibility", {})
    receipt = {"version": result["contract_version"], "status": result["loop_status"],
               "route": result["route"]["decision"], "snapshot_id": result["work6_snapshot_id"],
               "scope": gate.get("scope"), "call_count": 1, "benchmark_sha256": B_SHA256}
    try:
        verified = validator(preview, {**payload, "mentor_result": result}, client_id)
    except ValueError as error:
        issues = [*(result.get("issues") or []),
                  *((result.get("final_target_engine_result") or {}).get("issues") or [])]
        return pending("FAMILY03_WORK6_NOT_CONFIRMED",
                       list(dict.fromkeys([str(error), *(row["code"] + " " + str(row.get("field_path") or "")
                                                         for row in issues if row.get("blocking"))])), work6=receipt)
    return {**writer(verified), "family03_work6": receipt, "family03_confirmation_version": VERSION}
