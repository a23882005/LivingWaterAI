"""Synthetic regression cases for the one-click 14 release."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '系統工程' / 'Family' / 'W8'))

from menu14_radar import build_menu14_radar
from menu14_report_inputs import planning_details, verified_sp500_task


class OneClickReportTests(unittest.TestCase):
    def setUp(self):
        self.evaluated = datetime.fromisoformat('2026-10-15T12:00:00+00:00')

    def synthetic_task(self):
        return {
            'title': '總經測試資料',
            'published_at': '2026-10-15T10:00:00+00:00',
            'source_url': 'https://chatgpt.com/c/00000000-0000-4000-8000-000000000000',
            'index_date': '2026-10-14', 'index_close': '100',
            'scenario_columns': ['期間', '上行情境', '基準情境', '下行情境', '危機情境', '機率加權中心'],
            'scenario_rows': [[f'{months}個月', '25%；+10%～+10%', '25%；0%～0%',
                               '25%；-5%～-5%', '25%；-9%～-9%', '約-1.0%']
                              for months in (3, 6, 12)],
            'institution_columns': ['機構', '2027年底目標', '潛在變動'],
            'institution_rows': [[f'機構{i}', str(100 + i), f'+{i}.0%'] for i in range(1, 6)],
            'central_notes': '測試中心', 'up_conditions': '測試上行', 'down_conditions': '測試下行',
            'institution_intro': '測試機構', 'institution_note': '測試補充',
        }

    def test_market_rejects_bad_probability_or_future(self):
        task = self.synthetic_task()
        report, issue = verified_sp500_task(task, self.evaluated)
        self.assertIsNotNone(report)
        self.assertFalse(issue)
        task['scenario_rows'][0][1] = '24%；+10%～+10%'
        self.assertIsNone(verified_sp500_task(task, self.evaluated)[0])
        task = self.synthetic_task()
        task['published_at'] = '2026-10-17T10:00:00+00:00'
        self.assertIsNone(verified_sp500_task(task, self.evaluated)[0])
        self.assertIsNone(verified_sp500_task(None, self.evaluated)[0])

    def test_target_still_scores_when_current_quote_is_missing(self):
        classes = {'VT': {'class_id': 'S01', 'source_reference': '測試來源'}}
        positions = [{'account_key': 'test', 'instrument_key': 'unpriced', 'ticker': 'EXAMPLE', 'quantity': '1'}]
        binding = {'client_id': 'test', 'source_db_sha256': 'test', 'run_id': 'test'}
        result = build_menu14_radar([], positions, {}, {'VT': Decimal('1')}, classes, binding)
        self.assertEqual(set(result['views']), {'target_attack', 'target_defense'})
        self.assertEqual(result['scope']['current']['status'], 'UNAVAILABLE')
        self.assertEqual(result['scope']['current']['unpriced_symbols'], ['EXAMPLE'])

    def test_planning_amounts_reconcile_to_the_cent(self):
        plan, _ = planning_details(
            cash_reports=[], account_keys=set(), rates={}, evaluated=self.evaluated,
            positions=[], valuations=[], subtotal=Decimal('100.01'),
            weights={'A': Decimal('0.50'), 'B': Decimal('0.50')})
        self.assertEqual(Decimal(plan['total_twd']), Decimal('100.01'))
        self.assertEqual(sum(Decimal(row[2]) for row in plan['budget_rows']), Decimal('100.01'))


if __name__ == '__main__':
    unittest.main()
