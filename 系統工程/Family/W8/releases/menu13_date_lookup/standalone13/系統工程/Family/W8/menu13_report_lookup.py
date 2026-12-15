"""Read completed report manifests, then verify only the chosen report."""
from datetime import date as calendar_date, datetime
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import json
import re


ROOT = Path(__file__).resolve().parent
FILE_ID = re.compile(r"[A-Za-z0-9_-]+")


def _load(path, name):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


delivery = _load(ROOT / "on_demand_report_delivery.py", "menu13_w8_report_delivery")
archive = _load(ROOT.parent / "W6/runtime/report_archive.py", "menu13_w6_report_archive")


def _name(row):
    return row.get("title", row.get("name"))


def _valid_artifact(row, manifest_id, stem, legacy):
    if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
            or not FILE_ID.fullmatch(row["id"]) or row["id"] == manifest_id
            or not re.fullmatch(r"[0-9a-f]{64}", str(row.get("sha256", "")))):
        return False
    name = row.get("name")
    if not isinstance(name, str):
        return False
    if legacy:
        suffix = r"(?:_[a-z][a-z0-9_-]*)?\.(?:html|pdf|xlsx|zip|png|json)"
        return re.fullmatch(re.escape(stem) + suffix, name) is not None
    return (name in {stem + suffix for suffix in delivery.ARTIFACT_SUFFIX.values()}
            and type(row.get("bytes")) is int and row["bytes"] > 0)


def _inspect(ident, raw, *, account, client_id, folder_id, metadata):
    manifest = json.loads(raw)
    legacy = manifest["schema"] == "Family.ReportArchive.v1"
    if legacy:
        manifest = archive.read_completion_manifest(raw, client_id)
        sequence = manifest["sequence"]
        if type(sequence) is not int or sequence < 1:
            raise ValueError("REPORT_MANIFEST_INVALID_SEQUENCE")
        when = datetime.fromisoformat(manifest["created_at"])
        stem = archive.report_basename(when, archive.PROJECT_REPORT_NAMES[account])
        if sequence > 1:
            stem += f"_{sequence:02}"
        delivery.require_lookup_metadata(ident, stem + ".manifest.json", folder_id, metadata)
    else:
        manifest = delivery.inspect_lookup_manifest(ident, raw, account=account,
            client_id=client_id, folder_id=folder_id, file_metadata=metadata)
        sequence = 1
        when = datetime.fromisoformat(manifest["created_at"])
        stem = _name(metadata[ident]).removesuffix(".manifest.json")
    files = manifest["files"]
    if (not isinstance(files, list) or not all(_valid_artifact(row, ident, stem, legacy) for row in files)
            or len({row["id"] for row in files}) != len(files)
            or len({row["name"] for row in files}) != len(files)):
        raise ValueError("REPORT_LOOKUP_ARTIFACTS_REQUIRED")
    return when, sequence, manifest


def report_lookup_stage(*, account, client_id, folder_id, date=None,
                        folder_results=None, file_metadata=None, manifest_readbacks=None,
                        selection=None, catalog_sha256=None, attachment_readbacks=None):
    """Return only the next needed Drive operations from trusted connector evidence.

    The project entry checks its existing member login. The executor retains
    one listing and its raw JSON manifests in the same work until selection.
    No user input can provide a Drive ID or a different report directory.
    """
    if (account not in delivery.ALIASES or not re.fullmatch(r"fam_[0-9a-f]{32}", str(client_id))
            or not isinstance(folder_id, str) or not FILE_ID.fullmatch(folder_id)):
        raise PermissionError("REPORT_LOOKUP_MEMBER_REQUIRED")
    if date is not None and (not isinstance(date, str) or calendar_date.fromisoformat(date).isoformat() != date):
        raise ValueError("INVALID_REPORT_LOOKUP_DATE")
    aliases = {delivery.ALIASES[account], archive.PROJECT_REPORT_NAMES[account]}
    prefix = "(?:" + "|".join(re.escape(alias) for alias in sorted(aliases)) + ")"
    filename = re.compile(prefix + r"_配置報告_\d{8}_\d{6}_TW(?:_\d{2,})?\.manifest\.json")
    base = {"folder_id": folder_id, "member_alias": delivery.ALIASES[account], "date": date,
            "trade_authorization": "NONE"}

    def pending(phase, ids):
        return {**base, "status": "DRIVE_LOOKUP_REQUIRED", "phase": phase,
                "file_ids": ids}

    if folder_results is None:
        return {**base, "status": "DRIVE_LOOKUP_REQUIRED", "phase": "LIST_COMPLETION_MANIFESTS",
                "filename_pattern": filename.pattern,
                "folder_listing": "LIST_ALL_CHILDREN_AND_PAGES_IN_FIXED_FOLDER",
                "metadata_only": True}
    metadata = file_metadata or {}
    manifests = manifest_readbacks or {}
    attachments = attachment_readbacks or {}
    candidates = {}
    for row in folder_results:
        name, ident = _name(row), row.get("id")
        if (isinstance(name, str) and filename.fullmatch(name) and row.get("trashed") is not True
                and isinstance(ident, str) and FILE_ID.fullmatch(ident)):
            if ident in candidates and candidates[ident] != name:
                raise ValueError("REPORT_LOOKUP_DUPLICATE_METADATA")
            candidates[ident] = name
    if date is not None:
        # Both manifest formats verify the canonical filename against the Taipei timestamp.
        requested_day = date.replace("-", "") + "_"
        candidates = {
            ident: name for ident, name in candidates.items()
            if name.split("_配置報告_", 1)[1].startswith(requested_day)
        }
    missing_metadata = [ident for ident in candidates if ident not in metadata]
    if missing_metadata:
        return pending("READ_MANIFEST_METADATA", missing_metadata)
    eligible = []
    rejected = []
    for ident, name in candidates.items():
        try:
            delivery.require_lookup_metadata(ident, name, folder_id, metadata)
        except PermissionError as error:
            rejected.append({"manifest_file_id": ident, "reason": str(error)})
        else:
            eligible.append(ident)
    missing_manifests = [ident for ident in eligible if ident not in manifests]
    if missing_manifests:
        return pending("READ_COMPLETION_MANIFESTS", missing_manifests)

    reports = []
    for ident in eligible:
        try:
            if not isinstance(manifests[ident], bytes):
                raise ValueError("REPORT_MANIFEST_BYTES_REQUIRED")
            when, sequence, manifest = _inspect(ident, manifests[ident], account=account,
                client_id=client_id, folder_id=folder_id, metadata=metadata)
        except (KeyError, TypeError, AttributeError, ValueError, PermissionError) as error:
            rejected.append({"manifest_file_id": ident, "reason": str(error) or "REPORT_MANIFEST_INVALID"})
            continue
        if date is None or when.astimezone(delivery.TAIPEI).date().isoformat() == date:
            reports.append((when, sequence, ident, manifest))
    reports.sort(key=lambda item: item[:3], reverse=True)
    catalog = [(ident, sha256(manifests[ident]).hexdigest()) for _, _, ident, _ in reports]
    digest = sha256(json.dumps(catalog, separators=(",", ":")).encode()).hexdigest()
    if selection is None:
        choices = [{"selection": number, "title": _name(metadata[ident]).removesuffix(".manifest.json"),
                    "created_at": when.astimezone(delivery.TAIPEI).isoformat(),
                    **{key: manifest[key] for key in ("data_as_of", "report_scope", "content_state") if key in manifest}}
                   for number, (when, _, ident, manifest) in enumerate(reports, 1)]
        return {**base, "status": "REPORT_SELECTION_REQUIRED" if choices else "NO_COMPLETED_REPORTS",
                "choices": choices, "catalog_sha256": digest, "rejected_manifests": rejected}
    if catalog_sha256 != digest:
        raise PermissionError("REPORT_LOOKUP_CATALOG_CHANGED")
    if type(selection) is not int or not 1 <= selection <= len(reports):
        raise ValueError("REPORT_LOOKUP_SELECTION_INVALID")
    _, _, ident, manifest = reports[selection - 1]
    files = manifest["files"]
    missing_metadata = [row["id"] for row in files if row["id"] not in metadata]
    if missing_metadata:
        return pending("READ_SELECTED_ATTACHMENT_METADATA", missing_metadata)
    for row in files:
        delivery.require_lookup_metadata(row["id"], row["name"], folder_id, metadata)
    missing_bytes = [row["id"] for row in files if row["id"] not in attachments]
    if missing_bytes:
        return pending("READ_SELECTED_ATTACHMENTS", missing_bytes)

    if manifest["schema"] == "Family.ReportArchive.v1":
        verified = archive.verify_completion_manifest(manifests[ident], client_id, attachments.__getitem__)
        result = {**base, "status": "REPORT_LOOKUP_REMOTE_VERIFIED", "manifest_file_id": ident,
                  "manifest_sha256": catalog[selection - 1][1], "account": account,
                  "client_id": client_id, "run_id": verified["run_id"], "files": verified["files"],
                  "financial_acceptance": "NOT_ASSERTED"}
    else:
        result = delivery.verify_report_lookup(ident, manifests[ident], account=account,
            client_id=client_id, folder_id=folder_id, file_metadata=metadata, readbacks=attachments, date=date)
    result.update({key: manifest[key] for key in ("created_at", "data_as_of", "report_scope", "content_state")
                   if key in manifest})
    return result
