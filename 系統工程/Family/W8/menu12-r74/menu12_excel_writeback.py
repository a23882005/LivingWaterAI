"""Authenticated Menu 12 Excel writeback through the existing Docs coordinator.

Only the trusted project executor supplies the fixed IDs and invokes the
connector operations. A plan, lock, or successful upload is not a readback.
"""
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
from secrets import token_hex
from zoneinfo import ZoneInfo

_spec = spec_from_file_location('family12_excel_exposure', Path(__file__).with_name('household_exposure.py'))
exposure = module_from_spec(_spec)
_spec.loader.exec_module(exposure)

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class Binding:
    client_id: str
    file_id: str
    parent_id: str
    backup_folder_id: str
    coordination_id: str

    def __post_init__(self):
        if not re.fullmatch(r"fam_[0-9a-f]{32}", self.client_id):
            raise ValueError("健檢簿的戶別登記不符")
        ids = [self.file_id, self.parent_id, self.backup_folder_id, self.coordination_id]
        if any(not re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in ids) or len(set(ids)) != len(ids):
            raise ValueError("原件、報告夾、備份夾及協調文件的登記不符")


def digest(raw):
    return sha256(raw).hexdigest()


def verified_workbook_sha256(binding, metadata, raw, *, backup_id=None):
    file_id = backup_id or binding.file_id
    folder = binding.backup_folder_id if backup_id else binding.parent_id
    if (metadata.get("id") != file_id or metadata.get("parent_ids") != [folder]
            or metadata.get("mime_type") != MIME or metadata.get("shared") is not False):
        raise PermissionError("Excel 原件、私人位置或備份識別不符")
    actual = digest(raw)
    if metadata.get("sha256_checksum") and metadata["sha256_checksum"] != actual:
        raise ValueError("工作簿中繼資料與下載內容不一致")
    exposure.check_workbook_owner(raw, binding.client_id)
    return actual


def plan(binding, client_id, rows):
    binding = Binding(**binding)
    if client_id != binding.client_id or not rows or any(row[0] != client_id for row in rows):
        raise PermissionError("本戶工作簿登記不符")
    return {"binding": asdict(binding), "review_id": rows[0][1], "checked_at_utc": rows[0][2], "rows": rows}


class ExcelWriteback:
    def __init__(self, staged, token=None):
        self.binding = Binding(**staged["binding"])
        self.rows = staged["rows"]
        self.review_id = staged["review_id"]
        self.checked_at = staged["checked_at_utc"]
        if not self.rows or any(list(row[:3]) != [
            self.binding.client_id, self.review_id, self.checked_at
        ] for row in self.rows):
            raise ValueError("戶別或輪次不符")
        self.token = token or token_hex(16)
        if not re.fullmatch(r"[0-9a-f]{32}", self.token):
            raise ValueError("原寫入作業識別不符")
        self.marker = f"LW_WRITEBACK_V1:{digest(self.binding.file_id.encode())}:"
        self.free = self.marker + "FREE"
        self.held = self.marker + "HELD:" + self.token

    def _state(self, document):
        if document.get("documentId") != self.binding.coordination_id or not document.get("revisionId"):
            raise PermissionError("本戶寫入協調文件不符")
        tabs = document.get("tabs", [])
        if len(tabs) != 1:
            raise ValueError("協調文件須為原單一分頁")
        tab = tabs[0]
        body = tab.get("documentTab", tab)["body"]["content"]
        paragraphs = [part["paragraph"] for part in body if "paragraph" in part]
        tab_id = tab.get("tabId") or tab.get("tabProperties", {}).get("tabId")
        if len(paragraphs) != 1 or not tab_id:
            raise ValueError("協調文件原格式不符")
        line = "".join(item["textRun"]["content"] for item in paragraphs[0]["elements"])
        if not line.endswith("\n") or "\n" in line[:-1] or not line.startswith(self.marker):
            raise ValueError("協調文件的工作簿識別不符")
        return document["revisionId"], tab_id, line[:-1]

    def _replace(self, document, before, after):
        revision, tab, line = self._state(document)
        if line != before:
            raise RuntimeError("同一工作簿正由另一輪處理，請等該輪寫完再取最新原件")
        return {"document_id": self.binding.coordination_id,
                "write_control": {"requiredRevisionId": revision},
                "requests": [{"replaceAllText": {"containsText": {"text": before, "matchCase": True},
                              "replaceText": after, "tabsCriteria": {"tabIds": [tab]}}}]}

    def acquire_args(self, document):
        return self._replace(document, self.free, self.held)

    def _owned(self, document, expected):
        if self._state(document)[2] != expected:
            raise PermissionError("本輪寫入權尚待讀回")

    def _original(self, metadata, raw, *, backup_id=None):
        return verified_workbook_sha256(self.binding, metadata, raw, backup_id=backup_id)

    def prepare(self, document, metadata, raw):
        self._owned(document, self.held)
        before = self._original(metadata, raw)
        candidate = exposure.merge(raw, self.rows)
        readback = exposure.read(candidate, self.binding.client_id)
        unchanged = exposure.read(raw, self.binding.client_id) == readback
        return {
            "before": before, "after": before if unchanged else digest(candidate),
            "unchanged": unchanged, "rows": sum(row[1] == self.review_id for row in readback),
        }, raw if unchanged else candidate

    def backup_args(self, document, prepared, file_name):
        self._owned(document, self.held)
        if prepared["unchanged"] or not file_name.endswith(".xlsx"):
            raise ValueError("本輪沒有改檔內容或原檔名不符")
        at = datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d_%H%M%S")
        return {"url": f"https://drive.google.com/file/d/{self.binding.file_id}/view",
                "parent_folder": self.binding.backup_folder_id,
                "new_title": f"{file_name[:-5]}_{at}_{self.token[:6]}_Backup.xlsx"}

    def _pending(self, prepared):
        return (self.marker + "UPLOADING:" + self.token + ":" +
                prepared["before"] + ":" + prepared["after"])

    def arm_args(self, document, prepared, metadata, original, backup_meta, backup,
                 candidate, candidate_file):
        self._owned(document, self.held)
        if self._original(metadata, original) != prepared["before"]:
            raise ValueError("正本已更新，請重新讀取及合併本輪")
        backup_id = backup_meta.get("id")
        if (not backup_id or backup_id == self.binding.file_id
                or self._original(backup_meta, backup, backup_id=backup_id) != prepared["before"]):
            raise ValueError("改前備份尚未核對")
        if (prepared["unchanged"] or digest(candidate) != prepared["after"]
                or candidate != Path(candidate_file).read_bytes() or not Path(candidate_file).is_absolute()):
            raise ValueError("待寫入檔案不符")
        pending = self._pending(prepared)
        return self._replace(document, self.held, pending)

    def update_args(self, document, prepared, metadata, original, candidate_file):
        self._owned(document, self._pending(prepared))
        if self._original(metadata, original) != prepared["before"]:
            raise ValueError("正本已有更新，請取消這次候選並取得最新原件")
        path = Path(candidate_file)
        if not path.is_absolute() or digest(path.read_bytes()) != prepared["after"]:
            raise ValueError("待寫入檔案已變更")
        return {"fileId": self.binding.file_id, "file_uri": str(path), "mime_type": MIME}

    def verify(self, document, prepared, metadata, raw, *, backup_id=None):
        self._owned(document, self.held if prepared["unchanged"] else self._pending(prepared))
        if self._original(metadata, raw) != prepared["after"]:
            raise ValueError("從原 ID 讀回的內容仍未與本輪結果相符")
        rows = [row for row in exposure.read(raw, self.binding.client_id) if row[1] == self.review_id]
        if (len(rows) != prepared["rows"] or not rows
                or any(row[2] != self.checked_at or row[4] != exposure.VERSION for row in rows)):
            raise ValueError("原工作簿尚未讀回同輪內容")
        return {"status": "EXCEL_READBACK_VERIFIED", "file_id": self.binding.file_id,
                "review_id": self.review_id, "checked_at_utc": self.checked_at,
                "rows": len(rows), "sha256": prepared["after"], "backup_file_id": backup_id,
                "unchanged": prepared["unchanged"]}

    def release_args(self, document, *, receipt=None, prepared=None, upload_not_started=False):
        _, _, state = self._state(document)
        if state == self.held:
            return self._replace(document, self.held, self.free)
        if not prepared:
            raise ValueError("原作業尚待讀回")
        if not upload_not_started and (
            not receipt or (receipt.get("status"), receipt.get("file_id"), receipt.get("sha256")) != (
                "EXCEL_READBACK_VERIFIED", self.binding.file_id, prepared["after"]
            )
        ):
            raise ValueError("原 ID 尚待讀回，不要重送原寫入")
        return self._replace(document, self._pending(prepared), self.free)
