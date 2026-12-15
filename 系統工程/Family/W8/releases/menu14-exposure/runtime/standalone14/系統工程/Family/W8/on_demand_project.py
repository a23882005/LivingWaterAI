"""Family W8 one-shot ChatGPT Project runtime; GitHub program + Drive SQLite.

The ChatGPT executor must obtain the exact user's official Drive DB first.
This adapter provides W7's 14-option menu with a local, read-only equivalent
of the B06 snapshot interface. It never deploys Python to a website, handles
no API credentials and never persists anything by itself. For menu writes,
reuse the separately approved on_demand_drive_io staged/backup/readback flow.
"""
from hashlib import sha256
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace
import importlib.util
import re
import sqlite3
import sys


ROOT=Path(__file__).resolve().parent
FAMILY_NAMES={"MOU":"mou","JO":"Joseph","AR":"Arthur","LI":"Lilian"}
RESOURCE_KEYS={"MOU":"family.mou","JO":"family.joseph",
               "AR":"family.arthur","LI":"family.lilian"}
FAMILY_MENU14_RELEASE_VERSION = "R5.5.4-Family14-v1.3.8"


def _load(path, name):
    spec=importlib.util.spec_from_file_location(name,path)
    if spec is None or spec.loader is None:
        raise RuntimeError("FAMILY_ON_DEMAND_DEPENDENCY_MISSING")
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FamilyLoginAdapter:
    """Use the approved Sources FamilyLogin, adapting W7's two-arg login API."""
    def __init__(self, family_login, login_account, client_id):
        if (login_account not in FAMILY_NAMES
                or getattr(family_login,"user_id",None)!=login_account
                or getattr(family_login,"client_id",None)!=client_id):
            raise PermissionError("FAMILY_LOGIN_OWNER_MISMATCH")
        self.family_login=family_login
        self.account=login_account

    def require_login(self):
        authenticated=self.family_login.require_login()
        if authenticated!=self.account:
            raise PermissionError("FAMILY_ACCOUNT_MISMATCH")
        return authenticated

    def login(self, login_account, password):
        if login_account!=self.account:
            raise PermissionError("FAMILY_ACCOUNT_MISMATCH")
        return self.family_login.login(password)

    def logout(self):
        self.require_login()
        self.family_login.logout()
        return {"status":"LOGGED_OUT"}


class OnDemandReadCoordinator:
    """Read only the separately verified original Drive bytes for this user."""
    def __init__(self, auth, *, login_account, client_id, family_alias,
                 db_path, verified_drive_sha256, official_file_id):
        if (login_account not in FAMILY_NAMES
                or family_alias!=FAMILY_NAMES[login_account]
                or not isinstance(client_id,str)
                or not re.fullmatch(r"fam_[0-9a-f]{32}",client_id)
                or not isinstance(verified_drive_sha256,str)
                or not re.fullmatch(r"[0-9a-f]{64}",verified_drive_sha256)
                or not isinstance(official_file_id,str) or not official_file_id):
            raise ValueError("FAMILY_VERIFIED_DRIVE_BINDING_REQUIRED")
        self.auth=auth
        self.account=login_account
        self.client_id=client_id
        self.family_alias=family_alias
        self.file_id=official_file_id
        self.db_path=Path(db_path)
        self.source_sha256=verified_drive_sha256
        self.key=RESOURCE_KEYS[login_account]
        self.headers={self.key:{"resource_key":self.key}}

    def principal(self):
        self.auth.require_login()
        return SimpleNamespace(subject="account:"+self.account)

    def snapshot(self, key, principal):
        if (key!=self.key or getattr(principal,"subject",None)!="account:"+self.account
                or self.auth.require_login()!=self.account):
            raise PermissionError("FAMILY_WRONG_MEMBER_RESOURCE")
        io=_load(ROOT/"on_demand_drive_io.py","family_w8_on_demand_io")
        binding=io.Binding(self.account,self.client_id,self.file_id,self.family_alias)
        # No query about a member is permitted to fetch another member's DB.
        result=io.inspect(self.db_path,binding)
        if result["sha256"]!=self.source_sha256:
            raise RuntimeError("FAMILY_DRIVE_SOURCE_CHANGED")
        raw=self.db_path.read_bytes()
        if sha256(raw).hexdigest()!=self.source_sha256:
            raise RuntimeError("FAMILY_DRIVE_SOURCE_CHANGED_DURING_READ")
        return {"data":raw,"sha256":self.source_sha256,
                "source":"OFFICIAL_GOOGLE_DRIVE_DOWNLOADED_ON_DEMAND"}


def build_project_menu(*, family_login, project_name, login_account,
                       client_id, family_alias, downloaded_db_path,
                       official_drive_file_id, verified_drive_sha256,
                       trusted_analysis_source_producer=None,
                       trusted_arthur_current_observations=None,
                       trusted_member_current_observations=None,
                       trusted_w6_current_input_producer=None,
                       approved_w6_archive=None, approved_w6_renderer=None,
                       report_store=None, other_handlers=None,
                       completion_checks=None, official_report_folder_id=None,
                       report_staging_dir=None, mutation_staging_dir=None,
                       trusted_public_fetcher=None, trusted_account_change=None,
                       family12_downloaded_file_id=None, family12_approved_target_source=None,
                       family12_valuation_provider=None, family12_draft_dir=None,
                       family12_framework_source_producer=None,
                       review_writeback_backend=None, review_writeback_lock_dir=None,
                       writeback_document_id=None, trusted_v70_appendix_path=None,
                       trusted_v70_drive_fetcher=None, trusted_exposure_binding=None):
    """Return the existing W7 menu without using a permanent Python host.

    For menu 12 confirmation, the trusted executor supplies a freshly read
    Drive copy and its verified hash, as with the initial preview.
    """
    auth=FamilyLoginAdapter(family_login,login_account,client_id)
    if trusted_arthur_current_observations is not None and login_account != "AR":
        raise PermissionError("ARTHUR_MENU14_ACCOUNT_REQUIRED")
    if (trusted_arthur_current_observations is not None
            and trusted_member_current_observations is not None):
        raise ValueError("MENU14_OBSERVATION_PROVIDER_CONFLICT")
    coordinator=OnDemandReadCoordinator(
        auth,login_account=login_account,client_id=client_id,
        family_alias=family_alias,db_path=downloaded_db_path,
        official_file_id=official_drive_file_id,
        verified_drive_sha256=verified_drive_sha256)
    official=_load(ROOT/"official_family_entry.py","family_w8_on_demand_entry")
    source_module=_load(ROOT/"on_demand_current_sources.py","family_w8_current_sources")
    def current_source_provider(snapshot):
        try:
            return source_module.build_current_sources(snapshot,downloaded_db_path)
        except sqlite3.OperationalError:
            return {"status":"CURRENT_SOURCE_SCHEMA_UNAVAILABLE",
                    "client_id":snapshot["client_id"],
                    "source_db_sha256":snapshot["source_sha256"],
                    "missing":["official_target_funding_views_and_snapshot_schema"],
                    "trade_authorization":"NONE"}
    handlers=dict(other_handlers or {})
    # The on-demand runtime owns the public research/news tool handoff as
    # well as the authenticated current-holdings-only source for menu 09.
    public_module=_load(ROOT/"on_demand_public.py","family_w8_public_menu")
    public_entry=official.OfficialFamilyEntry(
        auth=auth,login_account=login_account,client_id=client_id,
        coordinator=coordinator,principal_provider=coordinator.principal)
    public=public_module.public_handlers(
        public_entry,auth,trusted_public_fetcher=trusted_public_fetcher,
        trusted_account_change=trusted_account_change)
    if set(public)&set(handlers):
        raise ValueError("CONFLICTING_FAMILY_PUBLIC_HANDLERS")
    handlers.update(public)
    if "holdings_review" in handlers:
        raise ValueError("CONFLICTING_FAMILY_REVIEW_HANDLER")
    review = _load(ROOT/"holdings_review.py", "family_w8_holdings_review")
    approved_review_source = (family12_approved_target_source
                              if family12_approved_target_source is not None
                              else None)
    approved_document_target = None
    if login_account == "JO" and approved_review_source is not None:
        def approved_document_target(snapshot):
            return review._document_target(
                approved_review_source, snapshot["client_id"], datetime.now(timezone.utc), _load)

    def run_original_framework(source):
        w5 = ROOT.parent / "W5"
        if str(w5) not in sys.path:
            sys.path.insert(0, str(w5))
        engine = _load(w5 / "c7_engine.py", "family_w8_review_c7")
        return engine.run_c7_engine(ROOT.parents[2], source)

    if writeback_document_id is not None and mutation_staging_dir is None:
        raise ValueError("DOCS_WRITEBACK_REQUIRES_MUTATION_STAGING")
    stager = None
    if mutation_staging_dir is not None:
        mutations=_load(ROOT/"on_demand_mutations.py",
                        "family_w8_on_demand_mutations")
        stager=mutations.OnDemandMutationStager(
            auth=auth,login_account=login_account,client_id=client_id,
            family_alias=family_alias,official_drive_file_id=official_drive_file_id,
            downloaded_db_path=downloaded_db_path,
            verified_drive_sha256=verified_drive_sha256,
            staging_dir=mutation_staging_dir, review_writeback_backend=review_writeback_backend,
            review_writeback_lock_dir=review_writeback_lock_dir,
            writeback_document_id=writeback_document_id)
        writes=mutations.mutation_handlers(stager)
        if set(writes)&set(handlers):
            raise ValueError("CONFLICTING_FAMILY_MUTATION_HANDLERS")
        handlers.update(writes)
    handlers["holdings_review"] = review.entry_handler(
        public_entry, login_account=login_account,
        official_file_id=official_drive_file_id,
        downloaded_file_id=family12_downloaded_file_id,
        approved_target_source=approved_review_source,
        load_module=_load, valuation_provider=family12_valuation_provider,
        draft_dir=family12_draft_dir, framework_runner=run_original_framework,
        framework_source_producer=family12_framework_source_producer,
        review_stager=stager.stage_holdings_review if stager is not None else None,
        adoption_stager=stager.stage_holdings_adoption if stager is not None else None,
    )
    # The legacy W6 report store uses a direct REST transport. Under the
    # Owner-approved ChatGPT execution model, hand verified upload receipts
    # back to the tool executor instead of pretending Python uploaded files.
    if report_store is None and official_report_folder_id is not None:
        def previous_report_lookup(payload):
            if not isinstance(payload,dict) or set(payload)-{"date"}:
                raise ValueError("INVALID_REPORT_LOOKUP_OPTIONS")
            date=payload.get("date")
            if date is not None:
                from datetime import date as date_type
                if not isinstance(date,str) or date_type.fromisoformat(date).isoformat()!=date:
                    raise ValueError("INVALID_REPORT_LOOKUP_DATE")
            auth.require_login()
            return {"status":"DRIVE_LOOKUP_REQUIRED",
                    "folder_id":official_report_folder_id,
                    "member_alias":family_alias,
                    "date":date,"trade_authorization":"NONE"}
        handlers["previous_report"]=previous_report_lookup

        bound_report_analysis = (
            trusted_member_current_observations is not None
            or trusted_arthur_current_observations is not None
            or (login_account == "AR" and trusted_analysis_source_producer is not None)
        )
        if ((trusted_w6_current_input_producer is not None or bound_report_analysis)
                and (approved_w6_archive is not None
                     or approved_w6_renderer is not None)
                and report_staging_dir is not None):
            entry=official.OfficialFamilyEntry(
                auth=auth, login_account=login_account, client_id=client_id,
                coordinator=coordinator, principal_provider=coordinator.principal)
            report_module=_load(ROOT/"on_demand_w6.py",
                                "family_w8_nohost_current_report")
            delivery_module=_load(ROOT/"on_demand_report_delivery.py",
                                  "family_w8_nohost_report_delivery")
            if bound_report_analysis:
                analysis_module = _load(ROOT / "on_demand_analysis.py", "family_w8_report_analysis")
                report_source_module = _load(
                    ROOT / "formal_report_source.py", "family_w8_nohost_formal_source")
                report_analysis = analysis_module.OnDemandAnalysisProvider(
                    trusted_analysis_source_producer,
                    trusted_arthur_current_observations=trusted_arthur_current_observations,
                    trusted_member_current_observations=trusted_member_current_observations)
                report_w6_archive = approved_w6_archive
                report_w6_renderer = approved_w6_renderer
                renderer = None
            else:
                renderer = report_module.OnDemandW6Renderer(
                    trusted_w6_current_input_producer, approved_w6_renderer,
                    approved_w6_archive=approved_w6_archive,
                    workbook_required=login_account == "AR",
                    trusted_v70_appendix_path=trusted_v70_appendix_path,
                    trusted_v70_drive_fetcher=trusted_v70_drive_fetcher)

            def stage_latest_report(payload):
                if bound_report_analysis:
                    snapshot = entry.current_snapshot(reviews_optional=True)
                    position_options = {}
                    prepared = None
                    if report_analysis.report_observations is not None:
                        prepared = report_analysis.prepare_report_observations(
                            snapshot, payload, expected_client_id=client_id,
                            approved_w6_archive=report_w6_archive)
                        observations, resources = prepared
                        if not isinstance(observations, dict) or not observations.get("evaluation_at"):
                            raise ValueError("MENU14_TIME_REQUIRED")
                        position_options = {
                            "position_cutoff": observations["evaluation_at"],
                            "position_classes": (resources or observations).get("classifications"),
                        }
                    source = report_source_module.build_report_source(
                        snapshot, account=login_account, expected_client_id=client_id,
                        file_id=official_drive_file_id,
                        approved_document_target=approved_document_target, **position_options)

                    def same_snapshot_report_inputs(formal_source, options):
                        return report_analysis.report_inputs(
                            snapshot, options, expected_client_id=client_id,
                            account=login_account, formal_source=formal_source,
                            approved_w6_archive=report_w6_archive, prepared_observations=prepared, exposure_binding=trusted_exposure_binding)

                    active_renderer = report_module.OnDemandW6Renderer(
                        same_snapshot_report_inputs, report_w6_renderer,
                        approved_w6_archive=report_w6_archive, workbook_required=True,
                        trusted_v70_appendix_path=trusted_v70_appendix_path,
                        trusted_v70_drive_fetcher=trusted_v70_drive_fetcher)
                else:
                    source = entry.current_report_source(
                        approved_document_target=approved_document_target)
                    active_renderer = renderer
                rendered = active_renderer(source, payload)
                rendered = {**rendered, "analysis_version":
                            rendered["analysis_version"] + "+" + FAMILY_MENU14_RELEASE_VERSION}
                plan=delivery_module.prepare_report_delivery(
                    rendered,account=login_account,client_id=client_id,
                    folder_id=official_report_folder_id,
                    output_dir=report_staging_dir)
                plan["menu14_release"] = FAMILY_MENU14_RELEASE_VERSION
                if bound_report_analysis:
                    plan["menu14_analysis_sha256"] = sha256(
                        (ROOT / "on_demand_analysis.py").read_bytes()).hexdigest()
                # Google Drive import_document supports the exact generated
                # HTML bytes. Give ChatGPT concrete per-artifact tool arguments
                # in the same menu 13 response, without inventing upload URI.
                html_available={row["artifact"] for row in plan["uploads"]}
                plan["html_imports"]={
                    item:delivery_module.prepare_verified_html_import(plan,item)
                    for item in ("index.html","report.html")
                    if item in html_available}
                # PDF/ZIP + manifest remain independently pending; never
                # elevate these partial HTML transfer plans to report PASS.
                return plan
            handlers["generate_report"]=stage_latest_report
        # Menu handlers here stage reports only; the upstream no-host W6
        # injection must not also attempt the legacy synchronous Drive store.
        trusted_w6_current_input_producer=None
        approved_w6_archive=None
        approved_w6_renderer=None
    return official.build_official_family_menu(
        auth=auth,project_name=project_name,login_account=login_account,
        client_id=client_id,coordinator=coordinator,
        principal_provider=coordinator.principal,
        trusted_analysis_source_producer=trusted_analysis_source_producer,
        trusted_w6_current_input_producer=trusted_w6_current_input_producer,
        approved_w6_archive=approved_w6_archive,
        approved_w6_renderer=approved_w6_renderer,
        report_store=report_store,
        current_source_provider=current_source_provider,
        approved_document_target=approved_document_target,
        other_handlers=handlers,
        completion_checks=completion_checks)
