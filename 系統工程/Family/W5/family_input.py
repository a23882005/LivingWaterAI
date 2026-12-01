"""W5 read-only W1 snapshot seam. No database migration or inferred cash."""
from __future__ import annotations
from pathlib import Path
import hashlib
import json
import sqlite3
from contextlib import closing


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
