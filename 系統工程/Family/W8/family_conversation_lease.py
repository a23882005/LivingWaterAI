"""Family conversation registration. Private resource access stays with its provider."""

from base64 import b64decode
from binascii import Error as Base64Error
from dataclasses import dataclass, replace
from datetime import timedelta, timezone
import re
from urllib.parse import unquote, urlsplit


RELEASE = "R5.5.5"
RECEIPT_HEADER = "登入成功｜本次登入編號："
V70_URL = "https://www.happihelp.com/v70-engineering/index.html"
LOGIN_REPOSITORY = "a23882005/livingwaterai-family-login-public"
HOUSEHOLDS = frozenset({"Arthur", "Joseph", "MOU", "Lilian"})
_TAIPEI = timezone(timedelta(hours=8))
_STATUSES = frozenset({"登入", "登出", "未啟用", "逾時"})


def _key_pattern(household, *, allow_legacy=False):
    if household not in HOUSEHOLDS:
        raise ValueError("登入戶別不符")
    timestamp = r"[0-9]{14}"
    prefix = re.escape(household)
    if allow_legacy and household != "Arthur":
        # Existing registrations keep their exact stored key until the next
        # confirmed login or switch. Do not translate either side of a check.
        prefix = rf"(?:{prefix})?"
    return prefix + timestamp


def receipt_key(household, original_receipt):
    """Read the identifier field of an already authenticated original receipt."""
    if not isinstance(original_receipt, str):
        return None
    # Ordinary assistant answers are common. Avoid splitting whole reports.
    if not original_receipt.lstrip().removeprefix("**").startswith("登入成功"):
        return None
    lines = original_receipt.splitlines()
    if not lines or lines[0].startswith(("    ", "\t")):
        return None
    heading = lines[0].strip().removeprefix("**")
    label = re.match(r"登入成功\s*[｜|]\s*本次登入編號\s*[：:]", heading)
    if label is None:
        return None
    value = heading[label.end():].lstrip(" *`\t")
    if not value and len(lines) > 1:
        index = 1
        # Some older renderers inserted one empty line after the title.
        if not lines[index].strip() and len(lines) > 2:
            index += 1
        value = lines[index].lstrip(" *`\t")
    # A closing Markdown marker, punctuation, or citation can follow the
    # number. A longer word or number must never match by prefix.
    token = re.match(r"\w+", value)
    if token and re.fullmatch(_key_pattern(household, allow_legacy=True), token.group()):
        return token.group()
    return None


def find_receipt(household, prior_turns):
    """Use trusted turns in this conversation up to the pending selection.

    The host supplies message roles and selects genuine registration receipts.
    Pasted transcripts and text quoted in a message are never host turns.
    """
    for turn in reversed(prior_turns):
        if turn["role"] != "assistant":
            continue
        content = turn.get("content")
        if receipt_key(household, content):
            return content
    return None


@dataclass(frozen=True)
class LoginRecord:
    key: str
    status: str
    legacy_metadata: tuple[str, ...] = ()

    @classmethod
    def parse(cls, household, markdown):
        lines = markdown.removeprefix("\ufeff").splitlines()
        if len(lines) not in (2, 4) or not lines[0].startswith("Key "):
            raise ValueError("GitHub 登入檔的 Key／Status 格式不符")
        if not lines[-1].startswith("Status "):
            raise ValueError("GitHub 登入檔缺少 Status")
        if len(lines) == 4 and not (
            lines[1].startswith("起始時間 ") and lines[2].startswith("結束時間 ")
        ):
            raise ValueError("GitHub 登入檔的欄位格式不符")
        key = lines[0].removeprefix("Key ")
        status = lines[-1].removeprefix("Status ")
        if status not in _STATUSES:
            raise ValueError("GitHub 登入檔的 Status 不符")
        if not (status == "未啟用" and not key) and not re.fullmatch(
            _key_pattern(household, allow_legacy=True), key
        ):
            raise ValueError("GitHub 登入檔的 Key 格式不符")
        return cls(key, status, tuple(lines[1:-1]))

    def markdown(self):
        return "\n".join((f"Key {self.key}", *self.legacy_metadata, f"Status {self.status}", ""))


@dataclass(frozen=True)
class Snapshot:
    household: str
    version: str
    record: LoginRecord


def read_login_snapshot(household, payload):
    """Decode the response to the one read of the household's GitHub file."""
    _key_pattern(household)
    if not isinstance(payload, dict) or payload.get("isError"):
        raise ValueError("GitHub 登入檔未讀取成功")
    result = payload.get("structuredContent", payload)
    if not isinstance(result, dict):
        raise ValueError("GitHub 登入檔未讀取成功")
    source = result.get("display_url") or result.get("html_url")
    if source:
        url = urlsplit(source)
        path = unquote(url.path)
        if (url.scheme, url.hostname) != ("https", "github.com") or not (
            path.startswith(f"/{LOGIN_REPOSITORY}/blob/")
            and path.endswith(f"/login/{household}登入檔.md")
        ):
            raise PermissionError("GitHub 登入檔的戶別或來源不符")
    version, encoding, markdown = result.get("sha"), result.get("encoding"), result.get("content")
    if not isinstance(version, str) or not version or not isinstance(markdown, str):
        raise ValueError("GitHub 登入檔未讀取成功")
    if encoding == "base64":
        try:
            markdown = b64decode("".join(markdown.split()), validate=True).decode("utf-8")
        except (Base64Error, UnicodeError, ValueError):
            raise ValueError("GitHub 登入檔內容無法讀取") from None
    elif encoding != "utf-8":
        raise ValueError("GitHub 登入檔編碼不符")
    return Snapshot(household, version, LoginRecord.parse(household, markdown))


@dataclass(frozen=True)
class LoginChange:
    household: str
    version: str
    record: LoginRecord

    def markdown(self):
        return self.record.markdown()

    def verify(self, readback):
        actual = read_login_snapshot(self.household, readback)
        if actual.record != self.record:
            raise ValueError("GitHub 登記寫入與讀回不一致")
        return actual.record


def prompt_to_login(snapshot):
    if snapshot.record.status == "登入":
        return "已有對話登入。要把登入切換到這個對話嗎？"
    return "要在這個對話登入嗎？"


def prepare_login(prompted, current, *, confirmed, now):
    """Prepare a new registration after explicit confirmation in this conversation."""
    if confirmed is not True:
        return None
    if prompted != current:
        raise PermissionError("GitHub 登入登記在確認期間已變更")
    if now.utcoffset() is None:
        raise ValueError("新登入編號的時間須含時區")
    moment = now.astimezone(_TAIPEI)
    prefix = current.household
    key = prefix + moment.strftime("%Y%m%d%H%M%S")
    if key == current.record.key:
        key = prefix + (moment + timedelta(seconds=1)).strftime("%Y%m%d%H%M%S")
    return LoginChange(current.household, current.version, LoginRecord(key, "登入"))


def complete_login(change, readback):
    record = change.verify(readback)
    if record.status != "登入":
        raise PermissionError("GitHub 登記狀態不是登入")
    if not re.fullmatch(_key_pattern(change.household), record.key):
        raise ValueError("新登入編號須以本戶姓名開頭")
    return f"{RECEIPT_HEADER}\n{record.key}"


def finish_switch(change, readback, *, selection, show_receipt, resume):
    """Publish the verified receipt before starting the saved menu selection.

    readback is the result of the conditional write's subsequent fresh read.
    The caller retains selection on failure. No menu is loaded for login only.
    """
    if selection is not None and (type(selection) is not int or not 1 <= selection <= 15):
        raise ValueError("原選號超出 01–15")
    receipt = complete_login(change, readback)
    show_receipt(receipt)
    if selection is not None:
        return resume(selection, receipt, readback)
    return None


def check_menu_login(household, latest_receipt, github_login, *, logout=False, now=None):
    """Check the supplied genuine receipt and connector result without doing I/O."""
    key = receipt_key(household, latest_receipt)
    if key is None:
        raise PermissionError("本對話找不到原登入成功回件")
    snapshot = read_login_snapshot(household, github_login)
    if snapshot.record.key != key:
        raise PermissionError("本對話登入編號與 GitHub 登記不符")
    if snapshot.record.status != "登入":
        raise PermissionError(f"GitHub 登記狀態為「{snapshot.record.status}」")
    if logout:
        return LoginChange(household, snapshot.version, replace(snapshot.record, status="登出"))
    return None


@dataclass(frozen=True)
class VerifiedWork:
    """Receipt for the current work only. The host must start a fresh check for a new selection."""

    household: str
    number: int


def verify_new_work(household, number, latest_receipt, github_login):
    if type(number) is not int or not 1 <= number <= 14:
        raise ValueError("原選號超出 01–14")
    check_menu_login(household, latest_receipt, github_login)
    return VerifiedWork(household, number)


def run_menu07(household, latest_receipt, github_login):
    verify_new_work(household, 7, latest_receipt, github_login)
    return V70_URL
