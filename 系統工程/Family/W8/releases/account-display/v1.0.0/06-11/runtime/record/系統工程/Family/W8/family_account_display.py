"""Names for display after the original account and provenance checks."""

OVERSEAS = '海外證券帳戶'
BANK = '國內交割銀行'
DOMESTIC = '國內證券戶'
UNKNOWN = '帳戶類型待核'

KINDS = {
    'OVERSEAS_SECURITIES': OVERSEAS, 'US_BROKER': OVERSEAS,
    'FOREIGN_BROKER': OVERSEAS, 'FOREIGN_SECURITIES': OVERSEAS,
    'DOMESTIC_SETTLEMENT_BANK': BANK, 'TW_SETTLEMENT_BANK': BANK,
    'DOMESTIC_SECURITIES': DOMESTIC, 'TW_LOCAL_BROKER': DOMESTIC,
    'TW_SUB_BROKERAGE': DOMESTIC,
}

# Read-only compatibility with labels in existing account metadata. No alias is
# used as a source identifier, a connector selector, or an account lookup key.
LEGACY_LABELS = {
    'ib': OVERSEAS, 'ibkr': OVERSEAS, 'interactive brokers': OVERSEAS,
    '國泰銀行': BANK, '國泰世華銀行': BANK, '國泰世華交割戶': BANK,
    '國泰證券': DOMESTIC, 'cathay securities': DOMESTIC,
    'taiwan broker': DOMESTIC, '台股持倉帳戶': DOMESTIC,
    OVERSEAS: OVERSEAS, BANK: BANK, DOMESTIC: DOMESTIC,
}


def account_title(kind=None, label=None):
    kind = kind if isinstance(kind, str) else None
    if label in (OVERSEAS, BANK, DOMESTIC, UNKNOWN):
        return KINDS.get(kind, label)
    label = label.strip().casefold() if isinstance(label, str) else None
    return KINDS.get(kind) or LEGACY_LABELS.get(label, UNKNOWN)


def snapshot_account_labels(snapshot):
    """Index display labels by original account keys, never by bank name."""
    tables = snapshot.get('tables', {})
    client = snapshot.get('client_id')
    domains = {}
    for row in tables.get('funding_account_domain_link', []):
        if row.get('client_id', client) != client or row.get('link_state') != 'VERIFIED':
            continue
        label = KINDS.get(row.get('funding_domain_key'))
        if label:
            domains.setdefault(row['account_key'], set()).add(label)
    result = {}
    for row in tables.get('portfolio_account', []):
        if row.get('client_id', client) != client:
            continue
        key = row['account_key']
        kind = (row.get('account_channel') or row.get('account_kind')
                or row.get('account_type') or row.get('funding_domain'))
        qualified = domains.get(key, set())
        if len(qualified) == 1:
            result[key] = next(iter(qualified))
        elif qualified:
            result[key] = UNKNOWN
        else:
            result[key] = account_title(kind, row.get('account_label'))
    return result


def position_labels(labels):
    """Give two accounts of the same type distinct, report-local display names."""
    totals = {label: tuple(sorted(key for key, value in labels.items() if value == label))
              for label in set(labels.values())}
    return {key: label if len(totals[label]) == 1 else f'{label} {totals[label].index(key) + 1}'
            for key, label in labels.items()}
