"""Four-household login-file check, called before every protected operation."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import re
from typing import Protocol


_TAIPEI = timezone(timedelta(hours=8))
_STATUSES = frozenset(("登入", "登出", "逾時", "未啟用"))
_HOUSEHOLDS = frozenset(("Arthur", "Joseph", "MOU", "Lilian"))
_FIELDS = ("Key ", "起始時間 ", "結束時間 ", "Status ")


def _parse_time(value, digits):
    if not re.fullmatch(f"[0-9]{{{digits}}}", value):
        raise ValueError("登入檔時間格式不符")
    form = "%Y%m%d%H%M%S" if digits == 14 else "%Y%m%d%H%M"
    return datetime.strptime(value, form).replace(tzinfo=_TAIPEI)


@dataclass(frozen=True)
class LoginRecord:
    key: str
    start: str
    end: str
    status: str

    @classmethod
    def parse(cls, markdown):
        lines = markdown.splitlines()
        if len(lines) != len(_FIELDS):
            raise ValueError("登入檔必須是指定四行")
        if not all(line.startswith(field) for line, field in zip(lines, _FIELDS)):
            raise ValueError("登入檔欄位或順序不符")
        record = cls(*(line[len(field):] for line, field in zip(lines, _FIELDS)))
        if record.status not in _STATUSES:
            raise ValueError("登入檔 Status 不符")
        if record.status == "未啟用" and not any((record.key, record.start, record.end)):
            return record
        _parse_time(record.key, 14)
        start = _parse_time(record.start, 12)
        end = _parse_time(record.end, 12)
        if record.key[:12] != record.start or end <= start:
            raise ValueError("登入檔 Key 或起訖時間不一致")
        return record

    def render(self):
        return (
            f"Key {self.key}\n起始時間 {self.start}\n"
            f"結束時間 {self.end}\nStatus {self.status}\n"
        )


class LoginStore(Protocol):
    def read(self, household: str) -> tuple[str, str]:
        """Read the household's exact file text and authoritative version."""

    def compare_and_set(self, household: str, version: str, markdown: str) -> bool:
        """Write and verify the original file only if it still has that version."""


class ConversationVerifier(Protocol):
    def login_key(self, household: str) -> str | None:
        """Return the previously authenticated Key of this household and conversation.

        The caller must supply a trusted binding. Neither a Key typed into chat
        nor a Key read from the shared login file establishes this binding.
        """


@dataclass(frozen=True)
class CheckResult:
    allowed: bool
    status: str
    changed: bool = False


def check_before_work(
    household: str,
    *,
    verifier: ConversationVerifier,
    store: LoginStore,
    now: datetime | None = None,
) -> CheckResult:
    """Validate one request. Only the matching active record may time out."""
    if household not in _HOUSEHOLDS:
        raise ValueError("戶別不符")
    if now is None:
        now = datetime.now(_TAIPEI)
    if now.utcoffset() is None:
        raise ValueError("檢查時間須包含時區")

    verified_key = verifier.login_key(household)
    if not verified_key:
        return CheckResult(False, "需要登入")

    markdown, version = store.read(household)
    record = LoginRecord.parse(markdown)
    if record.key != verified_key:
        return CheckResult(False, "Key 不符")
    if record.status != "登入":
        return CheckResult(False, record.status)
    if now < _parse_time(record.end, 12):
        return CheckResult(True, record.status)

    expired = replace(record, status="逾時")
    if not store.compare_and_set(household, version, expired.render()):
        return CheckResult(False, "登入紀錄已更新")
    return CheckResult(False, expired.status, changed=True)
