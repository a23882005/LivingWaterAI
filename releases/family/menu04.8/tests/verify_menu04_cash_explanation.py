"""Exercise menu 04's real cash calculation, Markdown, and HTML with synthetic receipts."""
import argparse
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import verify_menu04_order_receipt_entry as fixture


def run_cases(root, workspace, account, baseline):
    from family_input import TABLES, read_snapshot
    from menu04_release import RELEASE_VERSION, select04

    client_id = 'fam_' + sha256(account.encode()).hexdigest()[:32]
    owner = dict(client_id=client_id, account='SYNTHETIC-' + account,
                 broker='IBKR', currency='USD', funding_domain='INVESTMENT')
    cases = (
        ('owner-approved-800', 800, True, True, 800,
         '券商未提供獨立可用現金欄，本輪採本人核准 USD 800.00'),
        ('owner-confirmed-zero', 0, True, True, 0,
         '本輪可用現金已確認為 0（本人核准 USD 0.00）'),
        ('missing-availability', 800, False, True, 0,
         '可用現金資料缺漏，本輪按 USD 0.00 試算'),
        ('confirmed-ledger-800', 800, False, False, 800,
         '本輪採本戶帳本確認的可用現金 USD 800.00'),
    )
    for label, ledger_cash, approved, broker, effective, statement in cases:
        folder = workspace / label
        folder.mkdir()
        database = fixture.make_database(folder, client_id, fixture.ALIASES[account], owner, TABLES)
        with sqlite3.connect(database) as db:
            db.execute('UPDATE cash_balance_snapshot SET reported_cash_minor = ?', (ledger_cash * 100,))
        initial = database.read_bytes()
        snapshot = read_snapshot(database, expected_client_id=client_id)
        receipt = fixture.broker_receipt(folder, owner, snapshot, fixture.TODAY, []) if broker else None
        config = fixture.native_configuration(root, folder, snapshot, owner, receipt)
        if approved:
            data = json.loads(Path(config['approved_account_planning_source']['local_path']).read_bytes())
            data['available_cash'] = str(ledger_cash)
            config['approved_account_planning_source'] = fixture.descriptor(folder, 'approval.json', data)
        else:
            config.pop('approved_account_planning_source')

        work = fixture.SyntheticWork(account, client_id, database)
        # Hold the stage input constant; the cash derivation and output run unpatched.
        with patch('current_analysis_delivery.current_judgment', return_value=deepcopy(fixture.FIXED_JUDGMENT)):
            result = select04(work, work_dir=folder / 'run', fetch_drive=work.fetch,
                              menu04={'native_source_config': config})
        assert work.reads == [work.files.ledger_id] and database.read_bytes() == initial
        assert result['menu04_release_version'] == RELEASE_VERSION
        report = result['result']
        trial = report['cash_trial']
        assert report['trade_action'] == 'NO_TRADE'
        assert Decimal(trial['decimal_values']['available']) == effective
        source = trial['formal_sources'].get('available')
        assumed = [item for item in trial['assumptions'] if item['field_path'] == 'cash_state.available']
        if approved:
            assert source['source_kind'] == 'MEMBER_CONFIRMED_NET_AVAILABLE'
            assert report['approved_account_planning']['available_cash'] == str(ledger_cash)
            assert Decimal(trial['confirmed_net_settlement']['net_available']) == effective
            assert not assumed
        elif broker:
            assert source is None and trial['scenario']['raw_cash']['available'] is None
            assert len(assumed) == 1 and Decimal(assumed[0]['assumed_value']) == 0
        else:
            assert source['available_state'] == 'VERIFIED' and not assumed
        if broker:
            assert report['broker_readonly_source']['cash']['available'] is None
            assert Decimal(report['broker_readonly_source']['cash']['total']) == 800

        rendered = report['recommendation_report']
        if baseline:
            if broker:
                erroneous = '未提供獨立可用現金欄位，沿用缺值0試算'
                assert erroneous in rendered['markdown'] and erroneous in rendered['html']
                print(f'{account} {RELEASE_VERSION} {label}: 試算 USD {effective}，舊報告仍寫「{erroneous}」')
        else:
            assert statement in rendered['markdown'], (label, rendered['markdown'][:950])
            assert escape(statement) in rendered['html'], label
            assert '未提供獨立可用現金欄位，沿用缺值0試算' not in rendered['markdown']
            assert '未提供獨立可用現金欄位，沿用缺值0試算' not in rendered['html']
            analysis = report['analysis_result']['positions'][0]['current_analysis']['readable_analysis']
            if label == 'owner-confirmed-zero':
                assert '可用現金已確認為 0' in analysis and '缺漏可用現金' not in analysis
            elif label == 'missing-availability':
                assert '缺漏可用現金按0試算' in analysis
            print(f'{account} {RELEASE_VERSION} {label}: 試算與 Markdown／HTML 相符，{statement}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', nargs='?', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--baseline-cash-text', action='store_true')
    parser.add_argument('--account', choices=fixture.ALIASES, default='AR')
    args = parser.parse_args()
    with TemporaryDirectory() as temporary:
        workspace = Path(temporary)
        root = workspace / 'distribution'
        shutil.copytree(args.runtime.resolve() / '系統工程', root / '系統工程',
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(args.runtime.resolve() / 'menu04_release.py', root / 'menu04_release.py')
        history = root / 'data/market_history/global'
        history.mkdir(parents=True)
        dates = [(fixture.EVALUATED.date() - timedelta(days=i)).isoformat() for i in range(21, 0, -1)]
        fixture.descriptor(history, 'VT.csv', 'Date,Open,High,Low,Close,Volume\n' + ''.join(
            f'{day},100,101,99,100,100000\n' for day in dates))
        fixture.descriptor(history, 'manifest.json', {'items': {'VT': dict(status='OK',
            rows=len(dates), latest_observation=dates[-1], last_verified_utc=fixture.TODAY)}})
        sys.path[:0] = [str(root), str(root / '系統工程/Family/W5'), str(root / '系統工程/Family/W8')]
        run_cases(root, workspace, args.account, args.baseline_cash_text)


if __name__ == '__main__':
    main()
