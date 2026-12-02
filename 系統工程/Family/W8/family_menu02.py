"""LivingWaterAI menu 02, generated from the verified R5.5 read-only sources."""


from __future__ import annotations

from base64 import b64decode
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import unquote, urlsplit


@dataclass(frozen=True)
class ArthurLoginRecord:
    key: str
    status: str

    @classmethod
    def parse(cls, markdown):
        match = re.fullmatch(r"Key (Arthur[0-9]{14})\nStatus (登入|登出)\n?", markdown)
        if match is None:
            raise ValueError("ARTHUR_RECORD_FORMAT")
        return cls(*match.groups())

    def markdown(self):
        return f"Key {self.key}\nStatus {self.status}\n"


_TAIPEI = timezone(timedelta(hours=8))

LOGIN_VALIDITY = timedelta(hours=24)

_STATUSES = frozenset(("登入", "登出", "逾時", "未啟用"))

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
    def from_verified_at(cls, verified_at: datetime):
        """Create a login after the caller has verified the current person."""
        if verified_at.utcoffset() is None:
            raise ValueError("驗證時間須包含時區")
        start = verified_at.astimezone(_TAIPEI)
        return cls(
            start.strftime("%Y%m%d%H%M%S"),
            start.strftime("%Y%m%d%H%M"),
            (start + LOGIN_VALIDITY).strftime("%Y%m%d%H%M"),
            "登入",
        )

    def has_standard_duration(self):
        return _parse_time(self.end, 12) - _parse_time(self.start, 12) == LOGIN_VALIDITY

    def effective_deadline(self):
        return _parse_time(self.end, 12)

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


_RECEIPT_HEADER = "登入成功｜本次登入編號："

_LOGIN_REPO = "/a23882005/livingwaterai-family-login-public/"

def _record(household, payload):
    """Read the supplied GitHub connector result. This makes no network call."""
    if not isinstance(payload, dict):
        raise ValueError("GitHub 登入檔未讀取成功")
    payload = payload.get("structuredContent", payload)
    source = payload.get("display_url")
    if source:
        url = urlsplit(source)
        path = unquote(url.path)
        if (url.hostname != "github.com" or not path.startswith(_LOGIN_REPO)
                or not path.endswith(f"/login/{household}登入檔.md")):
            raise PermissionError("登入檔的戶別不符")
    version = payload.get("sha")
    encoding = payload.get("encoding")
    markdown = payload.get("content")
    if not version or not isinstance(markdown, str) or encoding not in ("utf-8", "base64"):
        raise ValueError("GitHub 登入檔未讀取成功")
    if encoding == "base64":
        markdown = b64decode("".join(markdown.split()), validate=True).decode("utf-8")
    record_type = ArthurLoginRecord if household == "Arthur" else LoginRecord
    return version, record_type.parse(markdown)

def check_menu_login(household, latest_receipt, github_login, *, now=None):
    """The caller supplies the genuine successful receipt from this conversation.

    The GitHub record compares the conversation's existing registration. The
    project's existing connectors independently enforce private file permissions.
    """
    lines = latest_receipt.splitlines() if isinstance(latest_receipt, str) else []
    key_format = r"Arthur[0-9]{14}" if household == "Arthur" else r"[0-9]{14}"
    if (len(lines) < 2 or lines[0].rstrip() != _RECEIPT_HEADER
            or not re.fullmatch(key_format, lines[1])):
        raise PermissionError("本對話尚無已驗證的登入回件")
    version, record = _record(household, github_login)
    if record.key != lines[1]:
        raise PermissionError("本對話的登入編號與 GitHub 不符")
    if record.status != "登入":
        raise PermissionError(f"本對話的登入狀態為{record.status}")
    if household != "Arthur":
        moment = now if now is not None else datetime.now(timezone.utc)
        if moment.utcoffset() is None:
            raise ValueError("登入核對時間須含時區")
        if moment >= record.effective_deadline():
            raise PermissionError("本對話的登入已到期")
    return None


FAMILY_NAMES={"MOU":"mou","JO":"Joseph","AR":"Arthur","LI":"Lilian"}

HOUSEHOLD_NAMES = {"AR": "Arthur", "JO": "Joseph", "MOU": "MOU", "LI": "Lilian"}


class InputError(ValueError):
    pass

TABLES = (
    'portfolio_account', 'portfolio_instrument', 'portfolio_position',
    'account_broker_link', 'account_ownership', 'broker_registry',
    'cash_account_scope', 'cash_balance_snapshot', 'currency_registry',
    'funding_domain', 'funding_account_domain_link', 'funding_evaluation',
    'funding_assignment', 'final_target_version', 'final_target_allocation',
    'universe_membership', 'universe_confirmation',
    'protected_funding_claim', 'protected_funding_confirmation',
    'sgov_role_proposal', 'sgov_role_confirmation',
    'portfolio_snapshot_run', 'portfolio_snapshot_item', 'portfolio_snapshot_lineage',
    'permission_policy', 'permission_confirmation',
    'holding_policy_proposal', 'holding_policy_confirmation', 'funding_source',
)

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()

def _read_reviews(conn, expected_client_id, payload):
    review_records, review_adoptions = {}, {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='holdings_review_record'").fetchone():
        rows = conn.execute("""SELECT client_id, review_id, operation_id, receipt_id,
            saved_at_utc, record_json FROM holdings_review_record""")
        for row in rows:
            if row['client_id'] != expected_client_id:
                raise InputError('CROSS_CLIENT_ROWS:holdings_review_record')
            record = json.loads(row['record_json'])
            if record['review_id'] != row['review_id'] or row['review_id'] in review_records:
                raise InputError('INVALID_HOLDINGS_REVIEW_RECORD')
            review_records[row['review_id']] = {key: row[key] for key in (
                'review_id', 'operation_id', 'receipt_id', 'saved_at_utc',
            )} | {'record': record}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='holdings_review_adoption'").fetchone():
        for row in conn.execute("SELECT client_id,review_id,receipt_json FROM holdings_review_adoption"):
            receipt = json.loads(row['receipt_json'])
            if (row['client_id'] != expected_client_id or receipt['binding']['review_id'] != row['review_id']
                    or row['review_id'] not in review_records):
                raise InputError('INVALID_HOLDINGS_ADOPTION_RECEIPT')
            key, version = receipt['target_key'], receipt['version']
            prior = receipt['previous_version']
            versions = {item['version_no']: item for item in payload['final_target_version']
                        if item['target_key'] == key and item['lifecycle_state'] == 'CONFIRMED'}
            weights = {item['instrument_key']: item['weight_units']
                       for item in payload['final_target_allocation']
                       if item['target_key'] == key and item['version_no'] == version
                       and item['allocation_state'] == 'ACCEPTED'}
            if (version not in versions or versions[version]['previous_version_no'] != prior
                    or (prior is not None and prior not in versions)
                    or weights != {key: value for key, value in receipt['adopted_weight_units'].items() if value}):
                raise InputError('INVALID_HOLDINGS_ADOPTION_TARGET')
            review_adoptions[row['review_id']] = receipt
    return review_records, review_adoptions

def read_snapshot(db_path, *, expected_client_id, include_reviews=True, reviews_optional=False):
    if not isinstance(expected_client_id, str) or not expected_client_id.strip():
        raise InputError('CLIENT_REQUIRED')
    path = Path(db_path).resolve(strict=True)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        conn.execute('BEGIN')
        identities = [dict(r) for r in conn.execute('SELECT * FROM family_member_identity')]
        if len(identities) != 1 or identities[0]['client_id'] != expected_client_id:
            raise InputError('CLIENT_MISMATCH')
        payload = {}
        for table in TABLES:
            columns = [r[1] for r in conn.execute('PRAGMA table_info(' + table + ')')]
            if not columns:
                raise InputError('SCHEMA_MISSING:' + table)
            if 'client_id' in columns:
                if conn.execute('SELECT 1 FROM ' + table + ' WHERE client_id IS NULL OR client_id <> ? LIMIT 1',
                                (expected_client_id,)).fetchone():
                    raise InputError('CROSS_CLIENT_ROWS:' + table)
                rows = conn.execute('SELECT * FROM ' + table + ' WHERE client_id=?',
                                    (expected_client_id,))
            else:
                rows = conn.execute('SELECT * FROM ' + table)
            payload[table] = sorted((dict(r) for r in rows), key=lambda r: json.dumps(r, sort_keys=True))
        review_records, review_adoptions = {}, {}
        review_status = 'AVAILABLE' if include_reviews else 'NOT_REQUESTED'
        if include_reviews:
            try:
                review_records, review_adoptions = _read_reviews(conn, expected_client_id, payload)
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, sqlite3.Error):
                if not reviews_optional:
                    raise
                review_status = 'UNAVAILABLE'
        conn.rollback()
    if hashlib.sha256(path.read_bytes()).hexdigest() != before:
        raise InputError('SNAPSHOT_CHANGED_DURING_READ')
    # Preserve the full histories and original integer/decimal fields. Selecting
    # an evaluation instant and normalizing owner budgets belong to later seams.
    return {'schema_version': 'Family.W5.W1Snapshot.v1', 'client_id': expected_client_id,
            'source_sha256': before, 'data_provenance': 'SOURCE_BACKED',
            'identity': identities[0], 'tables': payload, 'payload_digest': digest(payload),
            'holdings_reviews': review_records, 'holdings_review_adoptions': review_adoptions,
            'holdings_review_read_status': review_status,
            'trade_authorization': 'NONE', 'trade_action': 'NO_TRADE'}


DOMAIN = "W8_POST_TRADE_POSITION"

def effective_positions(tables):
    """Zero-inclusive sealed owner snapshots overlay immutable position history."""
    current={}
    for row in tables.get("portfolio_position",[]):
        key=(row["account_key"],row["instrument_key"])
        prev=current.get(key)
        if prev is None or row["as_of_utc"]>prev[0]:
            current[key]=(row["as_of_utc"],0,row["quantity_decimal"],dict(row))
    sealed={x["run_id"] for x in tables.get("portfolio_snapshot_run",[]) if x.get("run_state")=="SEALED"}
    for x in tables.get("portfolio_snapshot_item",[]):
        if x.get("domain_code")!=DOMAIN or x.get("field_key")!="quantity_decimal" or x.get("value_state")!="KNOWN" or x.get("run_id") not in sealed:
            continue
        key=x["entity_key"].split("|",1)
        if len(key)!=2:raise ValueError("POST_TRADE_POSITION_KEY_INVALID")
        key=tuple(key)
        when=x["source_observed_at_utc"];prior=current.get(key)
        if prior is None or (when,1)>=(prior[0],prior[1]):
            current[key]=(when,1,x["value_text"],dict(x))
    result=[]
    for (acct,inst),(when,priority,qty,row) in sorted(current.items()):
        if Decimal(qty)==0:continue
        data=dict(row)
        data.update(account_key=acct,instrument_key=inst,as_of_utc=when,quantity_decimal=qty)
        data.setdefault("cost_state","UNKNOWN")
        data.setdefault("cost_source_kind","NOT_PROVIDED")
        data.setdefault("position_source_kind","OWNER_VERIFIED")
        data.setdefault("position_source_reference",row.get("source_reference"))
        result.append(data)
    return result


ACCOUNTS = frozenset(('MOU', 'JO', 'AR', 'LI'))

LIMIT = 64 * 1024 * 1024

@dataclass(frozen=True)
class Binding:
    account: str
    client_id: str
    file_id: str
    family_alias: str

    def __post_init__(self):
        if self.account not in ACCOUNTS or not self.client_id.startswith('fam_') or len(self.client_id) != 36:
            raise ValueError('INVALID_FAMILY_BINDING')
        if not self.file_id or not self.family_alias:
            raise ValueError('INCOMPLETE_FAMILY_BINDING')

def inspect(path, binding):
    p = Path(path).resolve(strict=True)
    if not p.is_file() or p.stat().st_size > LIMIT:
        raise ValueError('INVALID_DATABASE_FILE')
    # Never upload only the main DB while committed data remains in WAL.
    for suffix in ('-wal', '-journal'):
        sidecar = Path(str(p) + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError('UNSEALED_SQLITE_SIDECAR')
    with p.open('rb') as stream:
        header = stream.read(16)
    if header != b'SQLite format 3\0':
        raise ValueError('INVALID_SQLITE_HEADER')
    with sqlite3.connect(p.as_uri() + '?mode=ro', uri=True) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('INTEGRITY_FAILED')
        if db.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('FOREIGN_KEYS_FAILED')
        rows = db.execute('SELECT client_id,family_alias FROM family_member_identity').fetchall()
        if rows != [(binding.client_id, binding.family_alias)]:
            raise PermissionError('FAMILY_IDENTITY_MISMATCH')
    return {'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest(), 'size': p.stat().st_size}


def _project_positions(snapshot):
    tables = snapshot["tables"]
    if any(x.get("domain_code") == DOMAIN for x in tables.get("portfolio_snapshot_item", [])):
        from copy import deepcopy
        snapshot = deepcopy(snapshot)
        before = snapshot["payload_digest"]
        snapshot["position_history"] = snapshot["tables"]["portfolio_position"]
        snapshot["tables"]["portfolio_position"] = effective_positions(snapshot["tables"])
        snapshot["historical_payload_digest"] = before
        snapshot["payload_digest"] = hashlib.sha256(json.dumps(
            snapshot["tables"], ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        snapshot["position_projection"] = "W8_POST_TRADE_CURRENT_V1"
    return snapshot


def read_menu02(*, account, client_id, official_file_id, downloaded_file_id,
                db_path, drive_sha256, latest_receipt, github_login, payload=None, now=None):
    """Read the materialized official file after the conversation's current login check.

    Binding parameters and the receipt come from the project's private trusted
    executor context. The menu payload may never select the resource identity.
    Only the original read-only snapshot and sealed post-trade projection run.
    """
    payload = {} if payload is None else payload
    if not isinstance(payload, dict):
        raise ValueError("INVALID_OFFICIAL_INPUT")
    if any(key in payload for key in ("db_path", "file_id", "client_id", "source_db")):
        raise PermissionError("CALLER_RESOURCE_OVERRIDE_REJECTED")
    household = HOUSEHOLD_NAMES.get(account)
    if household is None or not re.fullmatch(r"fam_[0-9a-f]{32}", client_id or ""):
        raise ValueError("FAMILY_VERIFIED_DRIVE_BINDING_REQUIRED")
    check_menu_login(household, latest_receipt, github_login, now=now)
    if not official_file_id or official_file_id != downloaded_file_id:
        raise PermissionError("FAMILY_WRONG_MEMBER_RESOURCE")
    if not isinstance(drive_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", drive_sha256):
        raise ValueError("FAMILY_VERIFIED_DRIVE_BINDING_REQUIRED")
    binding = Binding(account, client_id, official_file_id, FAMILY_NAMES[account])
    original = inspect(db_path, binding)
    if original["sha256"] != drive_sha256:
        raise RuntimeError("FAMILY_DRIVE_SOURCE_CHANGED")
    snapshot = read_snapshot(original["path"], expected_client_id=client_id)
    if snapshot["source_sha256"] != drive_sha256 or snapshot["client_id"] != client_id:
        raise PermissionError("OFFICIAL_CLIENT_SNAPSHOT_MISMATCH")
    snapshot = _project_positions(snapshot)
    return {"status": "OK", "data_provenance": "SOURCE_BACKED",
            "source_sha256": snapshot["source_sha256"], "client_id": snapshot["client_id"],
            "snapshot": snapshot, "trade_authorization": "NONE"}
