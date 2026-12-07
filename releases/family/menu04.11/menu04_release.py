"""Launch the pinned menu 04 through the existing household login and W8 menu."""

from importlib.util import module_from_spec, spec_from_file_location
from inspect import signature
from pathlib import Path
import re
import sys


RELEASE = "93433e9a7dd39e3f3ccc8e46e13e92e3b8aa2c28"
RELEASE_VERSION = "93433e9-menu04.11"
ROOT = Path(__file__).resolve().parent
FAMILY = ROOT / "系統工程" / "Family"
MENU_HEADING = "【正式選單】"
MENU_ROW = re.compile(r".+ (?P<number>[0-9]{2})｜.+")


def _project_menu(instructions, project_name):
    """Read the menu already registered in the caller's approved Instructions."""
    if not isinstance(instructions, str):
        raise TypeError("MENU04_PROJECT_INSTRUCTIONS_MUST_BE_TEXT")
    lines = [line.strip() for line in instructions.lstrip("\ufeff").splitlines()]
    if lines.count(MENU_HEADING) != 1:
        raise ValueError("MENU04_PROJECT_MENU_SECTION_REQUIRED")
    block = []
    for line in lines[lines.index(MENU_HEADING) + 1:]:
        if line.startswith("【"):
            break
        if line:
            block.append(line)
    if not block or block[0] != f"🌿 {project_name} 的活水 AI":
        raise PermissionError("MENU04_PROJECT_MENU_OWNER_MISMATCH")
    rows = [MENU_ROW.fullmatch(row) for row in block[1:]]
    if len(rows) != 15 or any(
        row is None or int(row["number"]) != number
        for number, row in enumerate(rows, 1)
    ):
        raise ValueError("MENU04_PROJECT_MENU_NUMBERING_INVALID")
    return "\n".join(block)


def select04(work, *, work_dir, fetch_drive, menu04=None, payload=None,
             project_instructions=None):
    """Run the pinned 04 engine with the authenticated project's menu source."""
    if work.number != 4:
        raise ValueError("MENU04_RELEASE_REQUIRES_OPTION_04")
    account = work.require_login()

    configuration = dict(menu04 or {})
    if "approved_account_planning_source" in configuration:
        raise ValueError(
            "MENU04_APPROVED_ACCOUNT_PLANNING_SOURCE_WRONG_LEVEL: "
            "use menu04['member_v82_source_config']['approved_account_planning_source'] "
            "on the member route or the corresponding key inside native_source_config "
            "on the existing native route"
        )
    path = FAMILY / "W8" / "on_demand_project.py"
    spec = spec_from_file_location("family_menu04_93433e9_entry", path)
    entry = module_from_spec(spec)
    spec.loader.exec_module(entry)
    alias = entry.FAMILY_NAMES[account]
    project_name = "MOU" if alias == "mou" else alias
    shared_menu = None
    if project_instructions is not None:
        shared_menu = _project_menu(project_instructions, project_name)

    work_dir = Path(work_dir)
    work_dir.mkdir(exist_ok=True, parents=True)
    db_path = work_dir / "menu04-official.db"
    source_digest = work._read_file(fetch_drive, work.files.ledger_id, db_path)

    for route in ("member_v82_source_config", "native_source_config"):
        if route in configuration and configuration[route] is not None:
            source_config = dict(configuration[route])
            source_config.setdefault("repo_root", str(ROOT))
            if route == "member_v82_source_config":
                source_config.update(client_id=work.client_id, source_db_sha256=source_digest)
            configuration[route] = source_config

    # A fresh worker reaches member analysis directly, before W8's other
    # entry points install these paths. Use the modules from this pinned ZIP.
    for directory in (FAMILY / "W5", FAMILY / "W8"):
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))

    configuration.update(
        family_login=work,
        project_name=project_name,
        login_account=account,
        client_id=work.client_id,
        family_alias=alias,
        downloaded_db_path=db_path,
        official_drive_file_id=work.files.ledger_id,
        verified_drive_sha256=source_digest,
    )
    accepted = signature(entry.build_project_menu).parameters
    options = {key: value for key, value in configuration.items() if key in accepted}
    result = dict(entry.build_project_menu(**options).select(4, payload=payload or {}))
    # Preserve the original decision of whether a menu belongs in this reply.
    if "menu" in result:
        if shared_menu is None:
            result.pop("menu")
        else:
            result["menu"] = shared_menu
    return dict(result, menu04_release_commit=RELEASE, menu04_release_version=RELEASE_VERSION)
