"""Arthur's existing Family menu, bound to the current Project connectors."""

from base64 import b64decode
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from inspect import signature
from pathlib import Path
import json
import subprocess
import sys

from family_conversation_lease import check_menu_login, receipt_key


MENU_LABELS = (
    ("🌱", "已有持倉登記"), ("📋", "查看我的資料與持倉"),
    ("🧭", "檢視與調整目標配置"), ("⚖️", "評估現在各標的物投入速度"),
    ("🎇", "尋找新標的物"), ("💰", "安排新增投資資金"),
    ("🌐", "查看目前總體經濟情況"), ("📰", "查看今日重大財經新聞"),
    ("🔎", "查看我的投資標的相關新聞"), ("🌿", "更新生活狀況與投資需求"),
    ("📝", "更新持倉或記錄已成交交易"), ("🍎", "持倉健檢"),
    ("📑", "查看上次我的配置報告"), ("📑", "產生我的最新配置報告"),
    ("👋", "登出"),
)

FOOTER = (
    {"label": "☰ Menu", "message": "Menu"},
    {"label": "💡 操作小幫手", "message": "操作小幫手"},
)
START_PROMPTS = {
    1: "請提供目前的持倉、現金和投資需求，文字或截圖都好。",
    6: "請問是臺灣券商還是美國券商？這次想增加多少資金？",
    10: "請告訴我這次有哪一項生活狀況或投資需求需要更新。",
    11: "請提供目前持倉或已成交明細，文字或截圖都好。",
}
MENU04_BASE = "8ac9e19fb9510f9dd5847f009db675ad8f7d50b8"
MENU04_TIP = "4c7f68aa68324704905abe20575685fcb7d41e35"


@dataclass(frozen=True)
class ArthurFiles:
    client_id: str
    ledger_id: str
    report_folder_id: str
    writeback_document_id: str
    benchmark_id: str
    progress_id: str
    candidate_pool_id: str
    history_zip_id: str


class RuntimeKit:
    """Use the packaged original releases. Menu 04 is an exact Git worktree."""

    def __init__(self, package, *, menu04_checkout=None):
        self.package = Path(package)
        self.menu04_checkout = menu04_checkout

    def __call__(self, number):
        if number == 4:
            if self.menu04_checkout is None:
                raise FileNotFoundError("MENU04_4C7F68_SOURCE_WORKTREE_REQUIRED")
            root = Path(self.menu04_checkout)
            tip = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            if tip != MENU04_TIP:
                raise ValueError("MENU04_RELEASE_MISMATCH")
        else:
            release = {3: "target", 11: "record"}.get(number, "core")
            root = self.package / "runtime" / release
        return root / "系統工程" / "Family"

    def restore_menu04(self, original_repository, worktree):
        """Apply the approved Menu 04 bundle to its original PR59 commit."""
        original_repository = Path(original_repository).resolve(strict=True)
        worktree = Path(worktree).resolve()
        bundle = (self.package / "menu04.bundle").resolve(strict=True)
        if sha256(bundle.read_bytes()).hexdigest() != "e3980a13133dfe77093950976f62351e5895c15927af9d14e6fae62097aea766":
            raise ValueError("MENU04_BUNDLE_MISMATCH")
        subprocess.run(["git", "init", "-q", str(worktree)], check=True)
        git = ["git", "-C", str(worktree)]
        subprocess.run([*git, "fetch", "--no-tags", str(original_repository), MENU04_BASE], check=True)
        subprocess.run([*git, "bundle", "verify", str(bundle)], check=True)
        subprocess.run([*git, "fetch", "--no-tags", str(bundle), "refs/heads/family-menu04-avgv-b"], check=True)
        subprocess.run([*git, "checkout", "--detach", MENU04_TIP], check=True)
        self.menu04_checkout = worktree
        return self(4)


def load_file(path, name):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(str(path))
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def drive_bytes(payload):
    """Read the connector's binary result, never its text preview."""
    raw = payload.get("bytes")
    if isinstance(raw, bytes):
        return raw
    local_path = payload.get("local_path")
    if local_path is not None:
        return Path(local_path).read_bytes()
    encoded = payload.get("b64_string")
    if not encoded:
        raise ValueError("DRIVE_ORIGINAL_BYTES_UNAVAILABLE")
    return b64decode("".join(encoded.split()), validate=True)


class ToolInputRequired(Exception):
    """The project executor forwards these exact arguments to its existing tool."""

    def __init__(self, operation, arguments):
        super().__init__(operation)
        self.operation = operation
        self.arguments = arguments


class ConnectorInputs:
    """Materialized results from the ChatGPT project's existing connectors."""

    def __init__(self, *, raw_files=None, folders=None):
        self.raw_files = dict(raw_files or {})
        self.folders = dict(folders or {})

    def fetch_drive(self, file_id):
        if file_id not in self.raw_files:
            raise ToolInputRequired("google_drive.fetch", {
                "url": f"https://drive.google.com/file/d/{file_id}/view",
                "download_raw_file": True,
            })
        return self.raw_files[file_id]

    def list_reports(self, folder_id):
        if folder_id not in self.folders:
            raise ToolInputRequired("google_drive.list_folder_page", {
                "url": f"https://drive.google.com/drive/folders/{folder_id}",
            })
        return self.folders[folder_id]


class LegacyReportReader:
    """The original W6 readback, using the same Arthur folder connector."""

    def __init__(self, client_id, manifests, contents):
        self.client_id = client_id
        self.manifests = manifests
        self.contents = contents

    def locked(self, auth):
        auth.require_login()
        return nullcontext()

    def list(self, kind):
        return self.manifests if kind == "manifest" else []

    def read(self, file_id):
        return self.contents[file_id]


def interface(command, guide):
    """Host actions submit the value of message in the same conversation."""
    if command == "Menu":
        return {
            "title": "🌿 Arthur 的活水 AI",
            "items": [
                {"icon": icon, "number": f"{n:02}", "label": label, "message": f"{n:02}"}
                for n, (icon, label) in enumerate(MENU_LABELS, 1)
            ],
            "actions": [FOOTER[1]],
        }
    if command == "操作小幫手":
        return {"text": guide, "actions": [FOOTER[0]]}
    raise ValueError("UNKNOWN_INTERFACE_COMMAND")


class ArthurWork:
    """One check at entry. Follow-ups reuse the work and the same login receipt."""

    household = "Arthur"
    user_id = "AR"

    def __init__(self, number, *, latest_receipt, github_login, files):
        text = str(number)
        if text not in {str(n) for n in range(1, 16)} | {f"{n:02}" for n in range(1, 16)}:
            raise ValueError("INVALID_MENU_SELECTION")
        self.number = int(text)
        self.files = files
        self.client_id = files.client_id
        self.logout_change = check_menu_login(
            self.household, latest_receipt, github_login, logout=self.number == 15,
        )

        if self.number == 5:
            receipt = receipt_key(self.household, latest_receipt)
            self.menu05_session_key = sha256((self.client_id + "|" + receipt).encode()).hexdigest()

    def require_login(self):
        return self.user_id

    def enable_menu05_messages(self, *, load_runtime, private_directory, thread,
                               latest_receipt, read_login):
        """Install only on this authenticated Work. Never accept these from payload."""
        self._check_menu05_owner(latest_receipt, read_login)
        if getattr(self, "_menu05_messages", None) is not None:
            raise ValueError("MENU05_ALREADY_BOUND")
        path = Path(load_runtime(5)) / "W8" / "menu05_work_bridge.py"
        bridge = load_file(path, "arthur_menu05_work_bridge")
        self._menu05_messages = bridge.WorkMessageTrial(self, private_directory, thread)
        return self._menu05_messages.component()

    def _check_menu05_owner(self, latest_receipt, read_login):
        if self.number != 5 or self.household != "Arthur" or not callable(read_login):
            raise PermissionError("MENU05_CURRENT_LOGIN_REQUIRED")
        check_menu_login(self.household, latest_receipt, read_login())
        key = receipt_key(self.household, latest_receipt)
        if not key or sha256((self.client_id + "|" + key).encode()).hexdigest() != self.menu05_session_key:
            raise PermissionError("MENU05_WORK_CHANGED")

    def disable_menu05_messages(self):
        trial = getattr(self, "_menu05_messages", None)
        if trial is not None:
            trial.close()
            del self._menu05_messages

    def _read_file(self, fetch, file_id, path):
        payload = fetch(file_id)
        if payload.get("id") != file_id:
            raise ValueError("DRIVE_RESPONSE_FILE_ID_MISMATCH")
        raw = drive_bytes(payload)
        path.write_bytes(raw)
        return sha256(raw).hexdigest()

    def _target_sources(self, fetch, work_dir):
        for file_id, name in (
            (self.files.benchmark_id, "標的績效基準資料.xlsx"),
            (self.files.progress_id, "Arthur_03_股票配置選擇進度.xlsx"),
            (self.files.candidate_pool_id, "家人版03_股票配置候選池_主軸衛星繁星_20261122.xlsx"),
            (self.files.history_zip_id, "家人03_行情.zip"),
        ):
            self._read_file(fetch, file_id, work_dir / name)

    def _previous_report(self, runtime, fetch, list_reports, options, legacy_report_store):
        wanted = options.get("date")
        if wanted is not None:
            date.fromisoformat(wanted)
        assets = list_reports(self.files.report_folder_id)
        manifests = [
            item for item in assets
            if item.get("title", item.get("name", "")).endswith(".manifest.json")
            and item.get("title", item.get("name", "")).startswith("Arthur_配置報告_")
        ]
        manifests.sort(key=lambda row: row.get("title", row.get("name")), reverse=True)
        by_id = {entry["id"]: entry for entry in assets}
        verifier = load_file(runtime / "W8" / "on_demand_report_delivery.py", "arthur_w8_report")
        for item in manifests:
            file_id = item["id"]
            response = fetch(file_id)
            raw = drive_bytes(response)
            manifest = json.loads(raw)
            if wanted and manifest.get("created_at", "")[:10] != wanted:
                continue
            if manifest.get("schema") == "Family.ReportArchive.v1":
                if legacy_report_store is None:
                    if manifest.get("client_id") != self.client_id:
                        continue
                    contents = {file_id: raw}
                    for attachment in manifest["files"]:
                        ref = attachment["id"]
                        if ref not in by_id:
                            raise ValueError("REPORT_ATTACHMENT_OUTSIDE_AUTHORIZED_FOLDER")
                        contents[ref] = drive_bytes(fetch(ref))
                    legacy_report_store = LegacyReportReader(self.client_id, [item], contents)
                archive = load_file(runtime / "W6" / "runtime" / "report_archive.py", "arthur_w6_report")
                return archive.previous_report(legacy_report_store, self, date=wanted)
            if manifest.get("schema") != "Family.W8.ReportArchive.v1":
                continue
            if (manifest.get("account") != "AR" or manifest.get("client_id") != self.client_id
                    or manifest.get("folder_id") != self.files.report_folder_id
                    or manifest.get("state") != "COMPLETE"):
                continue
            attached_ids = [attachment["id"] for attachment in manifest["files"]]
            readbacks = {ref: drive_bytes(fetch(ref)) for ref in attached_ids if ref in by_id}
            result = verifier.verify_report_lookup(
                file_id, raw, account="AR", client_id=self.client_id,
                folder_id=self.files.report_folder_id, file_metadata=by_id,
                readbacks=readbacks, date=wanted,
            )
            result.update({key: manifest.get(key) for key in ("report_scope", "content_state")})
            return result
        return {"status": "REPORT_NOT_FOUND"}

    def writeback(self, result, writer_path):
        """Bind a real staged result to the approved Docs/Drive coordinator."""
        staged = result.get("result", result)
        io = load_file(writer_path, "arthur_approved_writeback")
        writer = io.for_project(
            self, login_account=self.user_id, client_id=self.client_id,
            file_id=self.files.ledger_id, family_alias="Arthur",
        )
        return writer.docs_writeback(staged, self.files.writeback_document_id)

    def run(self, *, work_dir, load_runtime, fetch_drive, payload=None,
            public_search=None, list_reports=None, legacy_report_store=None,
            read_login=None, update_login=None, menu04=None, report=None,
            review=None, market03=None, menu05_sources=None,
            menu05_thread=None, menu05_receipt=None, menu05_received=None):
        """Run the selected original operation using actual connector results."""
        payload = {} if payload is None else payload
        number = self.number
        if number == 15:
            change = self.logout_change
            if not (callable(update_login) and callable(read_login)):
                return {"status": "LOGOUT_WRITEBACK_REQUIRED", "sha": change.version,
                        "markdown": change.markdown()}
            update_login(change.version, change.markdown())
            change.verify(read_login())
            return {"status": "LOGGED_OUT", "text": "已登出。"}
        if number == 7:
            return {"status": "COMPLETED", "url": "https://www.happihelp.com/v70-engineering/index.html"}
        if not payload and number in START_PROMPTS:
            return {"status": "NEEDS_INPUT", "text": START_PROMPTS[number]}
        runtime = Path(load_runtime(number))
        compare_holdings = False
        if number == 5:
            trial = getattr(self, "_menu05_messages", None)
            if trial is not None:
                if menu05_thread != trial.thread or not isinstance(payload, str):
                    raise PermissionError("MENU05_WRONG_THREAD_OR_PAYLOAD")
                self._check_menu05_owner(menu05_receipt, read_login)
                legacy = Path(work_dir) / ".menu05" / (self.menu05_session_key + ".json")
                if legacy.exists() or legacy.is_symlink() or getattr(self, "_menu05_round", None):
                    raise PermissionError("MENU05_EXISTING_PROGRESS")
                public = load_file(runtime / "W8" / "on_demand_public.py", "arthur_public")
                handlers = public.public_handlers(self, self, menu05_message=(trial, menu05_received))
                return handlers["research_candidates"]({"menu05_action": "text", "text": payload})
            if isinstance(payload, str):
                payload = {"menu05_action": "text", "text": payload}
            payload = dict(payload)
            if str(payload.get("text", "")).strip().startswith("05｜W1｜"):
                raise PermissionError("MENU05_INACTIVE_MARKER")
            compare_holdings = payload.pop("compare_holdings", False)
            if not isinstance(compare_holdings, bool):
                raise ValueError("INVALID_RESEARCH_COMPARE_OPTION")
        if number == 5 and (not payload or "menu05_action" in payload):
            compare_holdings = False
        research_preflight = number == 5 and "intent" in payload and public_search is None
        if number == 8 or (number == 5 and (not compare_holdings or research_preflight)):
            public = load_file(runtime / "W8" / "on_demand_public.py", "arthur_public")
            handlers = public.public_handlers(
                self, self, trusted_public_fetcher=public_search, compare_holdings=False, menu05_sources=menu05_sources,
                menu05_folder=Path(work_dir) / ".menu05" if number == 5 else None
            )
            handler = "market_news" if number == 8 else "research_candidates"
            return handlers[handler](payload)
        if number == 13:
            return self._previous_report(runtime, fetch_drive, list_reports, payload, legacy_report_store)

        work_dir = Path(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        db_path = work_dir / "Arthur.db"
        digest = self._read_file(fetch_drive, self.files.ledger_id, db_path)
        options = {
            "family_login": self, "project_name": "Arthur", "login_account": "AR",
            "client_id": self.client_id, "family_alias": "Arthur",
            "downloaded_db_path": db_path, "official_drive_file_id": self.files.ledger_id,
            "verified_drive_sha256": digest, "trusted_public_fetcher": public_search,
        }
        if number == 5:
            options["research_compare_holdings"] = compare_holdings
        if number in (1, 3, 6, 10, 11) or (number == 12 and payload):
            staging = work_dir / "staging"
            staging.mkdir(exist_ok=True)
            options["mutation_staging_dir"] = staging
            options["writeback_document_id"] = self.files.writeback_document_id
        if number == 3:
            self._target_sources(fetch_drive, work_dir)
            options["family03_market_reader"] = market03
        if number == 4:
            configuration = dict(menu04 or {})
            benchmark = fetch_drive(self.files.benchmark_id)
            if benchmark.get("id") != self.files.benchmark_id:
                raise ValueError("DRIVE_RESPONSE_FILE_ID_MISMATCH")
            benchmark_file = work_dir / "標的績效基準資料.xlsx"
            raw = drive_bytes(benchmark)
            benchmark_file.write_bytes(raw)
            benchmark_source = {
                "local_path": str(benchmark_file.resolve()),
                "drive_file_id": self.files.benchmark_id,
                "sha256": sha256(raw).hexdigest(),
                "drive_modified_utc": benchmark.get("modified_time"),
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
            }
            if "native_source_config" in configuration:
                native = dict(configuration["native_source_config"])
                native["context_seed"] = dict(
                    native["context_seed"], configuration_benchmark_source=benchmark_source,
                )
                configuration["native_source_config"] = native
            if "member_v82_source_config" in configuration:
                v82 = dict(configuration["member_v82_source_config"])
                v82.update(client_id=self.client_id, source_db_sha256=digest)
                configuration["member_v82_source_config"] = v82
            options.update(configuration)
        if number == 12:
            options["family12_downloaded_file_id"] = self.files.ledger_id
            options.update(review or {})
        if number == 14:
            options["official_report_folder_id"] = self.files.report_folder_id
            if report:
                staging = work_dir / "report"
                staging.mkdir(exist_ok=True)
                options["report_staging_dir"] = staging
                options.update(report)
        entry = load_file(runtime / "W8" / "on_demand_project.py", f"arthur_original_menu_{number}")
        # These optional parameters differ across accepted legacy releases.
        # The pinned runtime supplies the actual signature for each option.
        accepted = signature(entry.build_project_menu).parameters
        return entry.build_project_menu(
            **{key: value for key, value in options.items() if key in accepted}
        ).select(number, payload=payload)

    def current_snapshot(self):
        # The public criteria prompt and general news use no account data.
        raise RuntimeError("THIS_OPERATION_DOES_NOT_READ_A_LEDGER")
