"""LivingWaterAI menu 02, generated from the verified R5.5 read-only sources."""


from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from family_conversation_lease import VerifiedWork, check_menu_login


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

def effective_positions(tables, *, include_zero=False):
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
        if not include_zero and qty is not None and Decimal(qty) == 0:
            continue
        data=dict(row)
        data.update(account_key=acct,instrument_key=inst,as_of_utc=when,quantity_decimal=qty)
        if qty is None:
            data["quantity_note"] = "股數待核"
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
                db_path, drive_sha256, latest_receipt=None, github_login=None,
                payload=None, now=None, verified_work=None, cash_aliases=None):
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
    if verified_work is None:
        check_menu_login(household, latest_receipt, github_login, now=now)
    elif verified_work != VerifiedWork(household, 2):
        raise PermissionError("FAMILY_MENU02_WORK_MISMATCH")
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
    # Match against the original history before projection drops closed positions.
    subtotals = {}
    accounts, screen = account_view(snapshot["tables"],
        cash_aliases=(cash_aliases or {}).get(client_id, {}), subtotals=subtotals)
    snapshot = _project_positions(snapshot)
    return {"version": RELEASE, "cash_subtotals": subtotals, "accounts": accounts, "screen": screen,
            "account_display": {k: a["label"] for k,a in accounts.items()},
            "button": {"label": "☰ Menu", "send": "Menu"},
            "status": "OK", "data_provenance": "SOURCE_BACKED",
            "source_sha256": snapshot["source_sha256"], "client_id": snapshot["client_id"],
            "snapshot": snapshot, "trade_authorization": "NONE"}

RELEASE = "Family.Menu02.v1.0.4"


def account_view(tables, *, cash_aliases=None, subtotals=None):
    """Build the complete screen from one household snapshot, without writes."""
    accounts = {}
    for row in tables["portfolio_account"]:
        key = row["account_key"]
        label = (row.get("account_label") or key).split(" (source category)")[0]
        accounts[key] = dict(label=label, positions=[], cash={})
    instruments = {r["instrument_key"]: r for r in tables["portfolio_instrument"]}
    by_symbol = {}
    for inst, info in instruments.items():
        by_symbol.setdefault(info.get("ticker") or inst, set()).add(inst)
    occupied = set()
    for row in effective_positions(tables, include_zero=True):
        key, inst = row["account_key"], row["instrument_key"]
        occupied.add((key, inst))
        if row["quantity_decimal"] is not None and Decimal(row["quantity_decimal"]) == 0:
            continue
        info = instruments.get(inst, {})
        symbol = info.get("ticker") or info.get("instrument_label") or inst
        accounts.setdefault(key, dict(label=key, positions=[], cash={}))["positions"].append(
            (symbol, row["quantity_decimal"]))

    # Older imports can have a second broker only in the accepted breakdown.
    # Take one sealed run, never append every historical copy or the total.
    runs = {r["run_id"]: (r["as_of_utc"], r["version_no"], r["run_id"])
            for r in tables["portfolio_snapshot_run"] if r["run_state"] == "SEALED"}
    records = {}
    for row in tables["portfolio_snapshot_item"]:
        run = row["run_id"]
        if (run in runs and row["domain_code"] == "W6_ACCEPTED_SOURCE"
                and row["field_key"] in ("accepted_W6_broker_holdings_json", "owner_correction_json")
                and row.get("value_text")):
            records.setdefault(run, {})[row["field_key"]] = json.loads(row["value_text"])
    latest = max((k for k in records if "accepted_W6_broker_holdings_json" in records[k]),
                 key=runs.get, default=None)
    detail = records.get(latest, {})
    corrections = detail.get("owner_correction_json", {})
    for item in detail.get("accepted_W6_broker_holdings_json", []):
        label = item.get("broker_label")
        key = item.get("account_key")
        inst = item.get("instrument_key")
        symbol = item.get("symbol") or instruments.get(inst, {}).get("ticker") or inst
        qty = item.get("quantity", item.get("quantity_decimal"))
        if not symbol or qty is None or symbol.endswith("_CASH"):
            continue
        if not key:
            if not label:
                continue
            matches = [k for k, a in accounts.items() if a["label"] == label]
            if len(matches) > 1:
                continue
            if matches:
                key = matches[0]
            elif label in accounts:
                key = label
            else:
                # Legacy imports use named broker roles without account IDs.
                # Never use a quantity to infer which account owns a holding.
                split = corrections.get(symbol + "_correction", {})
                if not (item.get("broker_role") == "other" or
                        (label.startswith("另一") and "other_broker_quantity" in split)):
                    continue
                key = label
        if not inst:
            candidates = by_symbol.get(symbol, set())
            if len(candidates) > 1:
                continue
            inst = next(iter(candidates), symbol)
        pair = (key, inst)
        if pair in occupied:
            continue
        occupied.add(pair)
        bucket = accounts.setdefault(key, dict(label=label or key, positions=[], cash={}, supplement=True))
        if Decimal(str(qty)) != 0:
            bucket["positions"].append((symbol, qty))

    digits = {r["currency_code"]: r["minor_digits"] for r in tables["currency_registry"]}
    # Only trusted, tenant-scoped Sources supply currency -> old key -> official key.
    # Retain the most recent recorded amount per raw key before choosing a source.
    raw = {(r["account_key"], r["currency_code"]): None for r in tables["cash_account_scope"]}
    for row in sorted(tables["cash_balance_snapshot"], key=lambda r:(r["as_of_utc"], r["version"])):
        minor = row.get("reported_cash_minor")
        if minor is None:
            minor = row.get("normalized_settled_minor")
        if minor is not None:
            raw[row["account_key"], row["currency_code"]] = (minor, row["as_of_utc"], row["version"])

    selected = {}
    hidden = set()
    for (key, currency), balance in raw.items():
        target = (cash_aliases or {}).get(currency, {}).get(key, key)
        if target not in accounts:
            target = key
        if target != key:
            hidden.add(key)
        pair = target, currency
        # A recorded canonical amount always wins, including zero. Among fallback
        # sources use the newest record, preserving its original date.
        rank = (balance is not None, key == target, balance[1:] if balance else (), key)
        if pair not in selected or rank > selected[pair][0]:
            selected[pair] = rank, balance

    totals = {}
    for (key, currency), (_, balance) in selected.items():
        cash = accounts[key]["cash"]
        if balance is None:
            cash[currency] = None
            continue
        minor, when, _ = balance
        value = Decimal(minor).scaleb(-digits[currency])
        cash[currency] = (format(value, ",f") if value else "0", when[:10])
        totals[currency] = totals.get(currency, 0) + minor
    # Hide only an alias-only section. Preserve securities and other currencies.
    broker_keys = {r["account_key"] for r in tables.get("account_broker_link", [])
                   if r.get("link_state") == "ACTIVE"}
    for key in hidden - broker_keys:
        if not accounts[key]["positions"] and not accounts[key]["cash"]:
            del accounts[key]
    if subtotals is not None:
        subtotals.update({c: format(Decimal(n).scaleb(-digits[c]), "f") if n else "0"
                          for c, n in totals.items()})
    lines = []
    for key, a in accounts.items():
        title = a["label"] if key == a["label"] else f'{a["label"]}（{key}）'
        lines.append("### " + title)
        for symbol, quantity in a["positions"]:
            value = "未記錄" if quantity is None else f"{Decimal(str(quantity)):,f} 股"
            lines.append(f"- {symbol}　{value}")
        if not a["positions"]:
            lines.append("- 無持倉")
        for currency, balance in a["cash"].items():
            lines.append(f"- 現金 {currency} " + (f"{balance[0]}（{balance[1]}）" if balance else "未記錄"))
        if not a["cash"]:
            lines.append("- 現金 未記錄")
    return accounts, "\n".join(lines)
