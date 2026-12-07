"""Bind an approved available amount to the W1 view through select04."""
import argparse
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import sqlite3
from unittest.mock import patch

import verify_menu04_disappeared_fill_entry as existing

fixture = existing.fixture


def run_cases(root, folder, account, baseline, windows=None, working_fills=None):
    from family_input import TABLES, read_snapshot
    from menu04_release import RELEASE_VERSION, select04

    client = 'fam_' + sha256(account.encode()).hexdigest()[:32]
    owner = dict(client_id=client, account='SYNTHETIC-' + account,
                 broker='IBKR', currency='USD', funding_domain='INVESTMENT')
    cases = [
        ('reserved-approved-net', 100, 0, 700,
         'MENU04_APPROVED_CASH_AMOUNT_MISMATCH' if baseline else None),
        ('reserved-without-approval', 100, 0, None, None),
        ('reserved-gross-is-not-net', 100, 0, 800,
         'MEMBER_NET_CASH_AVAILABLE_CONFLICT' if baseline else 'MENU04_APPROVED_CASH_AMOUNT_MISMATCH'),
        ('unreserved-approved-net', 0, 0, 800, None),
        ('availability-includes-another-debit', 100, 50, 650,
         'MENU04_APPROVED_CASH_AMOUNT_MISMATCH' if baseline else None),
    ]
    for label, reserved, payable, approved, expected_error in cases:
        case = folder / label
        case.mkdir()
        db = fixture.make_database(case, client, fixture.ALIASES[account], owner, TABLES,
                                   another_symbol=True)
        with sqlite3.connect(db) as conn:
            conn.execute('ALTER TABLE cash_balance_snapshot ADD COLUMN reserved_minor INTEGER')
            conn.execute('ALTER TABLE cash_balance_snapshot ADD COLUMN pending_payable_minor INTEGER')
            conn.execute('UPDATE cash_balance_snapshot SET reserved_minor=?, pending_payable_minor=?',
                         (reserved * 100, payable * 100))
            conn.execute('DROP VIEW cash_available_view')
            conn.execute("CREATE VIEW cash_available_view AS SELECT *, 'VERIFIED' AS available_state, "
                         'reported_cash_minor - reserved_minor - pending_payable_minor AS available_minor '
                         'FROM cash_balance_snapshot')
        original = db.read_bytes()
        snapshot = read_snapshot(db, expected_client_id=client)
        work = fixture.SyntheticWork(account, client, db)
        config = fixture.native_configuration(root, case, snapshot, owner, None, another_symbol=True)
        if approved is None:
            config.pop('approved_account_planning_source')
        else:
            document = existing.read_json(config['approved_account_planning_source'])
            document['available_cash'] = str(approved)
            config['approved_account_planning_source'] = fixture.descriptor(case, 'approval.json', document)

        try:
            with patch('current_analysis_delivery.current_judgment',
                       return_value=deepcopy(fixture.FIXED_JUDGMENT)):
                response = select04(work, work_dir=case / 'run', fetch_drive=work.fetch,
                                    menu04={'native_source_config': config})
        except (ValueError, PermissionError) as error:
            assert expected_error is not None and str(error) == expected_error, (label, str(error))
            print(account, RELEASE_VERSION, label, str(error), 'READ_ONLY NO_TRADE')
        else:
            assert expected_error is None, label
            report = response['result']
            assert response['menu04_release_version'] == RELEASE_VERSION
            assert report['trade_authorization'] == 'NONE' and report['trade_action'] == 'NO_TRADE'
            assert report['canonical_result'] is None
            assert {r['symbol'] for r in report['analysis_result']['positions']} == {'VT', 'SPY'}
            cash = report['cash_trial']
            values = cash['decimal_values']
            available = 800 - reserved - payable
            assert tuple(Decimal(values[k]) for k in ('total', 'reserved', 'available')) == (800, reserved, available)
            assert cash['formal_sources']['total']['cash_snapshot_id'] == 'TEST-APPROVED'
            if not baseline and approved is not None:
                assert cash['verified_cash_state']['total'] == 800
                assert cash['verified_cash_state']['reserved'] == reserved
                assert cash['verified_cash_state']['available'] == available
                for fmt in ('markdown', 'html'):
                    text = report['recommendation_report'][fmt]
                    assert '總額 USD 800.00' in text and f'保留款 USD {reserved:,.2f}' in text, label
                    assert f'本人核准 USD {available:,.2f}' in text, label
            print(account, RELEASE_VERSION, label,
                  f'total=800 reserved={reserved} available={available} VT,SPY READ_ONLY NO_TRADE')
        assert work.reads == [work.files.ledger_id] and db.read_bytes() == original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', nargs='?', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--account', required=True, choices=fixture.ALIASES)
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    with patch.object(existing, 'run_cases', run_cases):
        existing.run(argparse.Namespace(runtime=args.runtime, account=args.account,
                                        baseline=args.baseline, time_windows=None, working_fills=None))


if __name__ == '__main__':
    main()
