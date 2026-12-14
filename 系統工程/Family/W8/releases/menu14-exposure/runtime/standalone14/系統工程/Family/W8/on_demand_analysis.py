"""Authenticated ChatGPT on-demand entry to approved W5 native FamilyRunner.

This binds a trusted, source-backed upstream request to the current official
Google Drive SQLite snapshot and then calls existing V70/V82/bond-V75/Mentor
through W5. No permanent host, guessed market inputs or trading permissions.

The upstream producer is invoked by the active ChatGPT request and supplies
the already validated W2/W3/C7/native bundle. It is never accepted from an
untrusted user request or substituted with historical/fictional numbers.
"""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import importlib.util
import re
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[3]
W5_DIR = Path(__file__).resolve().parents[1] / "W5"


def _iso(value):
    if not isinstance(value, str):
        raise ValueError("ON_DEMAND_TIMESTAMP_REQUIRED")
    try:
        out = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("ON_DEMAND_TIMESTAMP_INVALID") from None
    if out.utcoffset() is None:
        raise ValueError("ON_DEMAND_TIMESTAMP_UNZONED")
    return out.astimezone(timezone.utc)


class OnDemandAnalysisProvider:
    """Prepare one deterministic run without making up missing market context."""

    def __init__(self, trusted_source_producer, *,
                 repo_root=PROJECT_ROOT, runner_factory=None,
                 trusted_arthur_current_observations=None,
                 trusted_member_current_observations=None):
        if (trusted_arthur_current_observations is not None
                and trusted_member_current_observations is not None):
            raise ValueError("MENU14_OBSERVATION_PROVIDER_CONFLICT")
        observations = (trusted_member_current_observations
                        if trusted_member_current_observations is not None
                        else trusted_arthur_current_observations)
        if observations is not None and not callable(observations):
            raise TypeError("MENU14_TRUSTED_CURRENT_OBSERVATIONS_REQUIRED")
        if not callable(trusted_source_producer) and not (
                trusted_source_producer is None
                and observations is not None):
            raise ValueError("TRUSTED_W2_W3_PRODUCER_REQUIRED")
        self.producer = trusted_source_producer
        self.report_observations = observations
        self.repo_root = Path(repo_root)
        self.runner_factory = runner_factory

    def __call__(self, snapshot, payload):
        request, runner, _ = self._prepare(snapshot, payload)
        return request, runner

    @staticmethod
    def _check_snapshot(snapshot):
        if (not isinstance(snapshot, dict)
                or snapshot.get("schema_version") != "Family.W5.W1Snapshot.v1"
                or not re.fullmatch(r"fam_[0-9a-f]{32}",
                                    str(snapshot.get("client_id", "")))
                or not re.fullmatch(r"[0-9a-f]{64}",
                                    str(snapshot.get("source_sha256", "")))):
            raise ValueError("ON_DEMAND_VERIFIED_DB_SNAPSHOT_REQUIRED")

    def _prepare(self, snapshot, payload, *, report_options=None):
        self._check_snapshot(snapshot)
        if self.producer is None:
            raise ValueError("TRUSTED_W2_W3_PRODUCER_REQUIRED")
        if not isinstance(payload, dict) or set(payload) - {"question"}:
            raise ValueError("ON_DEMAND_QUESTION_REQUIRED")
        # Selecting the visible menu item "04" is itself a valid request.
        # Use its standard current-holdings question; never fabricate market
        # prices or budgets. Explicit malformed questions remain invalid.
        if not payload:
            question = "請評估我目前持有標的的投入速度"
        else:
            question = payload.get("question")
            if not isinstance(question, str) or not question.strip():
                raise ValueError("ON_DEMAND_QUESTION_REQUIRED")
            question = question.strip()
        # The ChatGPT/operator-bound provider gets the W5 source once for this
        # exact DB version. It cannot pick a different family or a different DB.
        asked = {"question": question}
        if report_options:
            asked["report_options"] = deepcopy(report_options)
        pack = self.producer(deepcopy(snapshot), asked)
        if not isinstance(pack, dict):
            raise ValueError("ON_DEMAND_SOURCE_PACK_REQUIRED")
        request = pack.get("request")
        context = pack.get("trusted_context")
        metadata = pack.get("source_metadata")
        if (not isinstance(request, dict)
                or not isinstance(context, dict)
                or not isinstance(metadata, dict)):
            raise ValueError("ON_DEMAND_PACK_INCOMPLETE")
        client = snapshot["client_id"]
        sha = snapshot["source_sha256"]
        req_sha = request.get("client_snapshot", {}).get("payload", {}).get("source_sha256")
        if (request.get("client_id") != client
                or context.get("client_id") != client
                or metadata.get("client_id") != client
                or metadata.get("source_db_sha256") != sha
                or req_sha != sha):
            raise PermissionError("ON_DEMAND_SOURCE_OR_CLIENT_MISMATCH")
        # Bind the actual data, not just the producer's repeated source SHA.
        # Otherwise a pack can carry stale holdings under the current DB label.
        if request["client_snapshot"]["payload"] != snapshot:
            raise PermissionError("ON_DEMAND_SNAPSHOT_CONTENT_MISMATCH")
        binding = context.get("native_binding", {})
        if (binding.get("schema_version") != "Family.W5.NativeBinding.v1"
                or binding.get("data_provenance") != "SOURCE_BACKED"
                or not binding.get("source_reference")
                or metadata.get("market_data_provenance") != "SOURCE_BACKED"
                or metadata.get("market_verification") is not True):
            raise ValueError("ON_DEMAND_REAL_SOURCES_REQUIRED")
        if (request.get("trade_authorization", "NONE") != "NONE"
                or context.get("trade_authorization", "NONE") != "NONE"):
            raise PermissionError("ON_DEMAND_TRADE_FORBIDDEN")
        run_id=request.get("run_id")
        if not isinstance(run_id, str) or not run_id or metadata.get("run_id") != run_id:
            raise ValueError("ON_DEMAND_RUN_BINDING_REQUIRED")
        latest=_iso(metadata.get("market_as_of"))
        evaluation=_iso(request.get("evaluation_at"))
        if latest > evaluation:
            raise ValueError("ON_DEMAND_FUTURE_MARKET_SOURCE")
        # Individual quote freshness and W2/W3/C7/stock/bond lineage are
        # validated again by the original approved FamilyRunner._validate().
        if self.runner_factory is not None:
            runner = self.runner_factory(self.repo_root, context_provider=lambda: deepcopy(context))
        else:
            path = W5_DIR / "family_runner.py"
            if not path.is_file():
                raise RuntimeError("ON_DEMAND_W5_RUNNER_MISSING")
            if str(W5_DIR) not in sys.path:
                sys.path.insert(0, str(W5_DIR))
            spec = importlib.util.spec_from_file_location("w8_on_demand_family_runner", path)
            if spec is None or spec.loader is None:
                raise RuntimeError("ON_DEMAND_W5_RUNNER_MISSING")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            runner = module.FamilyRunner(self.repo_root,
                                         context_provider=lambda: deepcopy(context))
        return deepcopy(request), runner, metadata

    def prepare_report_observations(self, snapshot, options, *, expected_client_id,
                                    approved_w6_archive=None):
        self._check_snapshot(snapshot)
        if snapshot["client_id"] != expected_client_id:
            raise PermissionError("MENU14_CLIENT_BINDING_REQUIRED")
        if options is not None and (
                not isinstance(options, dict) or set(options) - {"date", "language"}):
            raise ValueError("INVALID_W6_REPORT_OPTIONS")
        observations = self.report_observations(deepcopy(snapshot), deepcopy(options or {}))
        resources = None
        if approved_w6_archive is not None:
            path = Path(__file__).with_name("menu14_w6_resources.py")
            spec = importlib.util.spec_from_file_location("family_menu14_w6_resources", path)
            resources_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(resources_module)
            resources = resources_module.load_w6_resources(approved_w6_archive)
        return observations, resources

    def report_inputs(self, snapshot, options=None, *, expected_client_id=None,
                      account=None, formal_source=None, approved_w6_archive=None,
                      prepared_observations=None, exposure_binding=None):
        """Use approved same-run W5 evidence or bound present-data analysis."""
        if self.report_observations is not None:
            path = Path(__file__).with_name("menu14_current_analysis.py")
            spec = importlib.util.spec_from_file_location("family_menu14_current_analysis", path)
            if spec is None or spec.loader is None:
                raise RuntimeError("MENU14_ANALYSIS_MODULE_MISSING")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            observations, resources = (prepared_observations if prepared_observations is not None
                                       else self.prepare_report_observations(
                                           snapshot, options, expected_client_id=expected_client_id,
                                           approved_w6_archive=approved_w6_archive))
            return module.build_current_report_inputs(
                snapshot, observations, expected_client_id=expected_client_id,
                account=account, source=formal_source, w6_resources=resources, exposure_binding=exposure_binding)
        request, runner, metadata = self._prepare(
            snapshot, {"question": "產生最新配置報告"}, report_options=options)
        market = metadata.get("report_market")
        sections = metadata.get("report_sections")
        if not isinstance(market, dict) or not isinstance(sections, dict):
            raise ValueError("W6_CURRENT_INPUTS_MISSING: 同輪行情或各章正式來源")

        binding = {"client_id": request["client_id"], "run_id": request["run_id"],
                   "source_db_sha256": snapshot["source_sha256"]}
        if any(evidence.get(key) != value for evidence in (market, sections)
               for key, value in binding.items()):
            raise PermissionError("W6_REPORT_EVIDENCE_SOURCE_MISMATCH")
        if (_iso(market.get("market_as_of")) != _iso(metadata["market_as_of"])
                or market.get("data_provenance") != "SOURCE_BACKED"
                or market.get("verified") is not True
                or sections.get("data_provenance") != "SOURCE_BACKED"
                or not isinstance(sections.get("source_reference"), str)
                or not sections["source_reference"].strip()):
            raise ValueError("W6_REPORT_EVIDENCE_UNVERIFIED")

        result = runner.analyze(request)
        if not isinstance(result, dict) or result.get("status") != "OK":
            issues = result.get("issue_codes", []) if isinstance(result, dict) else []
            raise ValueError(f"W6_W5_ANALYSIS_INCOMPLETE: {', '.join(issues)}")
        if (result.get("client_id") != binding["client_id"]
                or result.get("run_id") != binding["run_id"]
                or _iso(result.get("evaluation_at")) != _iso(request["evaluation_at"])
                or result.get("data_provenance") != "SOURCE_BACKED"
                or result.get("trade_action") != "NO_TRADE"):
            raise PermissionError("W6_W5_RESULT_SOURCE_MISMATCH")
        result = {**result, "source_db_sha256": binding["source_db_sha256"]}
        for key in ("approved_w6_section_content", "approved_report_radar",
                    "report_asset_classifications"):
            if key in sections:
                result[key] = sections[key]
        return deepcopy({"market": market, "engine": result})
