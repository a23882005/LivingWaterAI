"""Exercise the real readonly SQLite intake and all stock position cutoff cases."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from test_menu14_drift_cash import (
    CLIENT, CUTOFF, EXACT_LOCAL, PREVIOUS, by_symbol, inputs, planning, snapshot,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '系統工程' / 'Family' / 'W5'))
from family_input import TABLES
from official_family_entry import OfficialFamilyEntry
from post_trade_state import DOMAIN
from w6_member_render import _comparison_blocks
from w6_report_workbook import SHEETS, _rows

OLDER_LOCAL = '2026-10-15T19:50:00+08:00'
FUTURE_UTC = '2026-10-15T12:00:01+00:00'
APPROVED_CLASSES = {'VT': {'class_id': 'S01'}, 'SPY': {'class_id': 'S02'}}


def synthetic_snapshot(positions, *, bond=False, closure=None, account='MOU', db_copy=None, balances=(),
                       goals=None):
    alias = {'AR': 'Arthur', 'JO': 'Joseph', 'MOU': 'mou', 'LI': 'Lilian'}[account]
    if goals is None:
        goals = {'VT': 40, 'SPY': 40, 'SGOV': 20} if bond else {'VT': 50, 'SPY': 50}
    seed = snapshot({}, goals, balances)
    tables = seed['tables']
    for row in tables['portfolio_instrument']:
        row['instrument_type'] = 'ETF' if row['ticker'] not in {'SGOV', 'BND'} else 'BOND'
    for row in tables['final_target_version'] + tables['final_target_allocation']:
        row['target_key'] = 'MAIN' if account == 'MOU' else 'LONG_TERM'
    tables['portfolio_position'] = [
        dict(account_key=broker, instrument_key=key, as_of_utc=stamp, quantity_decimal=None if quantity is None else str(quantity),
             position_source_reference='Synthetic confirmed position')
        for broker, key, stamp, quantity in positions
    ]
    if closure is not None:
        tables['portfolio_snapshot_run'] = [dict(run_id='synthetic-closure', run_state='SEALED')]
        tables['portfolio_snapshot_item'] = [
            dict(run_id='synthetic-closure', domain_code=DOMAIN, entity_key='a|VT',
                 field_key='quantity_decimal', value_state='KNOWN', value_text='0',
                 source_observed_at_utc=closure, source_reference='Synthetic sealed closure')
        ]

    with TemporaryDirectory() as directory:
        path = Path(directory) / 'synthetic.db'
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE family_member_identity(client_id TEXT, family_alias TEXT)')
            db.execute('INSERT INTO family_member_identity VALUES(?, ?)', (CLIENT, alias))
            for name in TABLES:
                rows = tables.get(name, [])
                columns = sorted({'client_id'} | {column for row in rows for column in row})
                db.execute(f'CREATE TABLE {name} ({", ".join(columns)})')
                db.executemany(f'INSERT INTO {name} VALUES ({", ".join("?" for _ in columns)})',
                               [[CLIENT if c == 'client_id' else row.get(c) for c in columns] for row in rows])
            db.commit()
        raw = path.read_bytes()
        if db_copy is not None:
            Path(db_copy).write_bytes(raw)
        key = {'AR': 'family.arthur', 'JO': 'family.joseph', 'MOU': 'family.mou', 'LI': 'family.lilian'}[account]
        coordinator = SimpleNamespace(headers={key: {}},
                                      snapshot=lambda *_: dict(data=raw, sha256=sha256(raw).hexdigest()))
        auth = SimpleNamespace(require_login=lambda: account)
        entry = OfficialFamilyEntry(auth=auth, login_account=account, client_id=CLIENT,
                                    coordinator=coordinator,
                                    principal_provider=lambda: SimpleNamespace(subject='account:'+account))
        result = entry.current_snapshot(reviews_optional=True)
        assert raw == path.read_bytes()
    return result


def report(positions, **kwargs):
    account = kwargs.get('account', 'MOU')
    names = ('bond', 'closure', 'account')
    options = {name: kwargs.pop(name) for name in names if name in kwargs}
    return inputs(synthetic_snapshot(positions, **options), account=account,
                  position_classes=APPROVED_CLASSES, quote_at=CUTOFF, **kwargs)


class Menu14PositionCutoffTests(unittest.TestCase):
    baseline = [('a', 'VT', PREVIOUS, 100000), ('a', 'SPY', PREVIOUS, 100000)]

    def assert_balanced(self, result):
        formal, market_engine, composition = result
        self.assertEqual(composition['current_total_twd'], '200000')
        self.assertEqual(planning(composition)['total_twd'], '200000.00')
        for item in by_symbol(composition).values():
            self.assertEqual((item['實際權重'], item['差異百分點'], item['比較狀態']), ('0.5', '0.00', '同口徑'))
        html = ''.join(_comparison_blocks(composition))
        self.assertEqual(html.count('持平（0.00 個百分點）'), 2)
        rows, _ = _rows(composition, market_engine['market'], formal)
        self.assertEqual(sorted([line[1:4] for line in rows[SHEETS[17]][1:]]),
                         [['SPY', '100000', '100000'], ['VT', '100000', '100000']])

    def test_older_offset_timestamp_does_not_replace_valid_position(self):
        self.assert_balanced(report(self.baseline + [('a', 'VT', OLDER_LOCAL, 20000)]))

    def test_future_utc_timestamp_does_not_discard_last_valid_position(self):
        self.assert_balanced(report(self.baseline + [('a', 'VT', FUTURE_UTC, 20000)]))

    def test_at_cutoff_is_included(self):
        formal, _, result = report(self.baseline + [('a', 'VT', EXACT_LOCAL, 20000)])
        self.assertEqual(result['current_total_twd'], '120000')
        self.assertEqual(by_symbol(result)['VT']['差異百分點'], '-33.33')
        self.assertEqual(next(r['as_of_utc'] for r in formal['actual_position_records']
                              if r['ticker'] == 'VT'), EXACT_LOCAL)

    def test_same_symbol_other_broker_has_its_own_cutoff_choice(self):
        formal, _, result = report(self.baseline + [('b', 'VT', PREVIOUS, 20000),
                                                      ('b', 'VT', FUTURE_UTC, 90000)])
        self.assertEqual({r['account_key']: r['quantity'] for r in formal['actual_position_records']
                          if r['ticker'] == 'VT'}, {'a': '100000', 'b': '20000'})
        self.assertEqual(by_symbol(result)['VT']['實際金額TWD'], '120000')
        self.assertEqual(planning(result)['total_twd'], '220000.00')

    def test_only_future_record_remains_pending_without_zero_or_drift(self):
        formal, data, result = report(self.baseline[1:] + [('a', 'VT', FUTURE_UTC, 20000)])
        self.assertEqual([row['ticker'] for row in formal['pending_position_records']], ['VT'])
        self.assertEqual([row['ticker'] for row in formal['actual_position_records']], ['SPY'])
        self.assertEqual(result['current_total_twd'], '100000')
        self.assertEqual(planning(result)['unpriced_symbols'], ['VT'])
        self.assertIn('本輪有效持倉待核（VT／a）', result['missing_inputs'])
        self.assertFalse(result['drift_scope']['comparable'])
        self.assertEqual((by_symbol(result)['VT']['實際金額TWD'], by_symbol(result)['VT']['差異百分點'],
                          by_symbol(result)['VT']['比較狀態']), ('', '', '待估值'))
        rows, _ = _rows(result, data['market'], formal)
        self.assertIn(['a', 'VT', '本輪持倉待核', '', '', '本輪截止前無有效持股紀錄'], [row[:6] for row in rows[SHEETS[17]]])

    def test_sealed_closure_only_affects_rounds_from_its_effective_time(self):
        self.assert_balanced(report(self.baseline, closure='2026-10-15T12:00:01Z'))
        formal, _, result = report(self.baseline, closure='2026-10-15T12:00:00Z')
        self.assertEqual([r['ticker'] for r in formal['actual_position_records']], ['SPY'])
        self.assertFalse(formal['pending_position_records'])
        self.assertEqual(by_symbol(result)['VT']['實際金額TWD'], '0')

    def test_existing_bond_selection_is_outside_equity_cutoff_change(self):
        formal, _, _ = report(self.baseline + [('a', 'SGOV', PREVIOUS, 1000),
                                              ('a', 'SGOV', FUTURE_UTC, 2000)], bond=True)
        self.assertEqual(next(r['quantity'] for r in formal['actual_position_records']
                              if r['ticker'] == 'SGOV'), '2000')


class Menu14PendingQuantityTests(unittest.TestCase):
    def test_bond_quantity_rounds(self):
        for account in ('AR', 'JO', 'MOU', 'LI'):
            for bond in ('SGOV', 'BND'):
                base = [('a', 'VT', PREVIOUS, 100), ('a', 'SPY', PREVIOUS, 100)]
                def run(holdings):
                    snap = synthetic_snapshot(base + holdings, account=account,
                                              goals={'VT': 40, 'SPY': 40, bond: 20})
                    return inputs(snap, account=account, position_classes=APPROVED_CLASSES,
                                  quote_at=CUTOFF)
                for qty, subtotal in ((50, '250'), (0, '200'), (None, '200')):
                    with self.subTest(account=account, bond=bond, qty=qty):
                        holdings = [('a', bond, '2026-10-01T00:00:00Z', 90), ('a', bond, PREVIOUS, qty)]
                        source, market, data = run(holdings)
                        self.assertEqual(data['current_total_twd'], subtotal)
                        pending = source['pending_position_records']
                        self.assertEqual([r['ticker'] for r in pending], [bond] if qty is None else [])
                        if qty is None:
                            self.assertIsNone(planning(data)['total_twd'])
                            self.assertFalse(data['drift_scope']['comparable'])
                            rows, _ = _rows(data, market['market'], source)
                            self.assertIn(['a', bond, '本輪持倉待核', '', '', '本輪股數未填'],
                                          [r[:6] for r in rows[SHEETS[17]]])
                            _, _, corrected = run(holdings + [('a', bond, CUTOFF, 50)])
                            self.assertEqual(corrected['current_total_twd'], '250')
                            self.assertIsNone(planning(data)['total_twd'])
                bound = synthetic_snapshot(base + [('a', bond, PREVIOUS, None)], account=account,
                                           goals={'VT': 40, 'SPY': 40, bond: 20})
                bound['tables']['portfolio_position'][0]['client_id'] = 'different-synthetic-client'
                with self.assertRaisesRegex(PermissionError, 'REPORT_CROSS_CLIENT_RECORD'):
                    inputs(bound, account=account, position_classes=APPROVED_CLASSES)
                with self.assertRaisesRegex(ValueError, "W6_POSITION_QUANTITY_INVALID"):
                    run([('a', bond, PREVIOUS, 'invalid')])

if __name__ == '__main__':
    unittest.main()
