"""Menu 14 reconciles an owner-confirmed household total once, before valuation."""
import json
import unittest
from decimal import Decimal
from test_menu14_drift_cash import CLIENT, CUTOFF, PREVIOUS, inputs, snapshot
from formal_report_source import _digest, build_report_source
from menu14_current_analysis import build_current_report_inputs
from w6_current_data import build_w6_current_data


def fixture():
    snap = snapshot({'TESTB': 12000}, {'TESTB': 100})
    snap['identity']['family_alias'] = 'Joseph'
    tables = snap['tables']
    tables['portfolio_snapshot_run'] = []
    tables['portfolio_snapshot_item'] = []
    detail = dict(total_quantity=16000, screenshot_broker_quantity=12000, other_broker_quantity=4000)
    correction = dict(taiwan_quantities={'TESTB': 16000}, TESTB_correction=detail)
    brokers = [dict(symbol='TESTB', currency='TWD', quantity=n, broker_label=b)
               for n, b in [(12000, 'first'), (4000, 'second')]]
    for run in ['saved', 'copied']:
        tables['portfolio_snapshot_run'].append(dict(run_id=run, run_state='SEALED', sealed_at_utc=PREVIOUS))
        for field, value in [('accepted_W6_broker_holdings_json', brokers), ('owner_correction_json', correction)]:
            tables['portfolio_snapshot_item'].append(dict(run_id=run, domain_code='W6_ACCEPTED_SOURCE',
                entity_key='SOURCE', field_key=field, value_state='KNOWN', value_text=json.dumps(value),
                recorded_at_utc=PREVIOUS, source_reference='fixture'))
    snap['payload_digest'] = _digest(tables)
    return snap


class BrokerSupplement(unittest.TestCase):
    def test_full_report_valuation_and_cost_scope(self):
        snap = fixture()
        source = build_report_source(snap, account='JO', expected_client_id=CLIENT, position_cutoff=CUTOFF)
        obs = dict(client_id=CLIENT, source_db_sha256=snap['source_sha256'], evaluation_at=CUTOFF,
                   quotes=[dict(ticker='TESTB', market='TEST', currency='TWD', price='10.25',
                                observed_at=CUTOFF, source_reference='synthetic close', verified=True)])
        result = build_current_report_inputs(snap, obs, expected_client_id=CLIENT, account='JO', source=source)
        values = result['market']['position_values_twd']
        self.assertEqual(sorted(Decimal(v['market_value_twd']) for v in values), [41000, 123000])
        self.assertEqual(sum(Decimal(v['market_value_twd']) for v in values), 164000)
        self.assertEqual(source['actual_position_records'][-1]['cost'], {})
        build_w6_current_data(source, result['market'], result['engine'])

    def test_two_ledger_rows_are_already_complete(self):
        snap = fixture()
        positions = snap['tables']['portfolio_position']
        positions.append(dict(positions[0], account_key='b', quantity_decimal='4000'))
        snap['payload_digest'] = _digest(snap['tables'])
        src, _, _ = inputs(snap, account='JO')
        self.assertEqual(len(src['actual_position_records']), 2)
        self.assertFalse(any(p.get('report_broker_label') for p in src['actual_position_records']))
