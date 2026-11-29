"""Run the Family Menu 11 routes against an isolated SQLite fixture."""
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest

FAMILY = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(FAMILY / 'W7'), str(FAMILY / 'W8')]
from family_menu import FamilyMenu
from official_mutations import make_writer

CLIENT = 'fixture'
AT = '2026-01-01T00:00:00Z'
SCHEMA = """
CREATE TABLE family_member_identity(client_id TEXT PRIMARY KEY);
CREATE TABLE portfolio_account(client_id,account_key, PRIMARY KEY(client_id,account_key));
CREATE TABLE portfolio_instrument(client_id,instrument_key,ticker,exchange_code,quote_currency,
    PRIMARY KEY(client_id,instrument_key));
CREATE TABLE portfolio_event(client_id,event_id,event_kind,event_occurred_at_utc,received_at_utc,
    source_kind,source_namespace,source_reference,evidence_state,event_state,payload_hash,account_key,
    instrument_key,created_at_utc,PRIMARY KEY(client_id,event_id));
CREATE TABLE portfolio_event_change(client_id,event_id,change_no,entity_kind,entity_key,field_name,
    before_state,before_value,after_state,after_value,value_type,currency_code,source_reference,recorded_at_utc,
    PRIMARY KEY(client_id,event_id,change_no));
CREATE TABLE portfolio_position(client_id,account_key,instrument_key,as_of_utc,quantity_decimal,
    cost_state,cost_source_kind,position_source_kind,position_source_reference,recorded_at_utc,
    PRIMARY KEY(client_id,account_key,instrument_key,as_of_utc));
CREATE TABLE portfolio_snapshot_run(client_id,run_id,as_of_utc,version_no,run_state,data_state,
    source_kind,source_reference,created_at_utc,sealed_at_utc,content_hash,PRIMARY KEY(client_id,run_id));
CREATE TABLE portfolio_snapshot_item(client_id,run_id,item_no,domain_code,entity_key,field_key,
    value_state,value_type,value_text,unit,source_observed_at_utc,source_kind,source_reference,
    recorded_at_utc,PRIMARY KEY(client_id,run_id,item_no));
CREATE TABLE portfolio_snapshot_lineage(client_id,run_id,item_no,origin_domain,origin_record_key,
    origin_effective_at_utc,origin_received_at_utc,origin_source_reference,origin_evidence_state,
    PRIMARY KEY(client_id,run_id,item_no));
INSERT INTO family_member_identity VALUES ('fixture');
INSERT INTO portfolio_account VALUES ('fixture','domestic'),('fixture','overseas');
INSERT INTO portfolio_instrument VALUES ('fixture','one','MOCK','TEST','USD');
"""


class Menu11Tests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.write = make_writer('record_event', CLIENT)
        self.base = dict(source_reference='synthetic', account_key='overseas')

    def save(self, record):
        return self.write(self.db, {'client_id': CLIENT, 'record': record})

    def test_prompt(self):
        menu = FamilyMenu(SimpleNamespace(require_login=lambda: 'TEST'),
                          login_account='TEST', project_name='Fixture')
        result = menu.select(11)
        self.assertEqual(result['status'], 'NEEDS_INPUT')
        self.assertEqual(result['text'], '若您已變更持倉，請提供最新持倉內容，或給我已成交的交易明細，證券持倉截圖或打成文字給我都行呦！❤️')

    def test_current_holdings_and_retry(self):
        record = dict(self.base, event_kind='CURRENT_HOLDINGS', as_of_utc=AT,
                      positions=[dict(ticker='MOCK', quantity='2.50')])
        saved = self.save(record)
        result = self.save(record)
        self.assertTrue(result['already_recorded'])
        self.assertEqual(result['event_id'], saved['event_id'])
        self.assertEqual(result['post_trade_sync'], saved['post_trade_sync'])
        self.assertEqual(self.db.execute('SELECT account_key,quantity_decimal FROM portfolio_position').fetchall(),
                         [('overseas', '2.5')])
        self.assertEqual(self.db.execute('SELECT count(*) FROM portfolio_event').fetchone()[0], 1)

    def test_filled_trade_does_not_guess_holdings(self):
        record = dict(self.base, event_kind='FILLED_TRADE', event_id='fill-1',
                      event_occurred_at_utc=AT, ticker='MOCK', side='SELL',
                      quantity='1.25', price='101.12', currency='USD')
        saved = self.save(record)
        self.assertFalse(saved['position_updated'])
        self.assertTrue(self.save(record)['already_recorded'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM portfolio_position').fetchone()[0], 0)
        self.assertEqual(self.db.execute("""SELECT after_value,currency_code FROM portfolio_event_change
            WHERE field_name='filled_price'""").fetchall(), [('101.12','USD')])


if __name__ == '__main__':
    unittest.main()
