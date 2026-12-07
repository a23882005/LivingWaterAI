"""Replay both target-currency directions through the packaged Menu 04 entry."""

import argparse
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import verify_menu04_order_receipt_entry as sample

RATE = Decimal(32)
FX = {'base_currency': 'USD', 'quote_currency': 'TWD', 'quote_per_base': str(RATE),
      'as_of': sample.EVALUATED.date().isoformat(), 'source_url': 'https://example.invalid/approved-fx'}

CASES = (
    ('USD-to-TWD', '0050', 'TWD', 'USD', '1000', FX, '32000', '22000', '15000'),
    ('TWD-to-USD', 'VOO', 'USD', 'TWD', '32000', FX, '1000', '500', '400'),
    ('same-TWD', '0050', 'TWD', 'TWD', '32000', None, '32000', '22000', '15000'),
    ('missing-FX', '0050', 'TWD', 'USD', '1000', None, None, None, None),
)


def configure(root, directory, value, account):
    from family_input import TABLES, read_snapshot
    from approved_target_input import build_approved_target_view

    _, symbol, units, target_units, target_amount, fx, *_ = value
    client = 'fam_' + sha256(account.encode()).hexdigest()[:32]
    owner = dict(client_id=client, account='SYNTHETIC-' + account,
                 broker='IBKR', currency=units, funding_domain='INVESTMENT')
    quantity, cash = ('100', '15000') if units == 'TWD' else ('5', '400')
    database = sample.make_database(directory, client, sample.ALIASES[account], owner, TABLES)
    with sqlite3.connect(database) as db:
        for table, column in (
            ('portfolio_account', 'account_currency'), ('portfolio_instrument', 'quote_currency'),
            ('funding_account_domain_link', 'currency_code'), ('cash_balance_snapshot', 'currency_code'),
            ('currency_registry', 'currency_code')
        ):
            db.execute(f'UPDATE {table} SET {column}=?', (units,))
        db.execute('UPDATE portfolio_instrument SET instrument_key=?, ticker=?', (symbol, symbol))
        db.execute('UPDATE portfolio_position SET instrument_key=?, quantity_decimal=?', (symbol, quantity))
        db.execute('UPDATE cash_balance_snapshot SET reported_cash_minor=?', (int(cash) * 100,))
    snapshot = read_snapshot(database, expected_client_id=client)
    broker = sample.broker_receipt(directory, owner, snapshot, sample.TODAY, [], quantity=quantity)
    manifest = sample.json.loads(Path(broker['local_path']).read_text())
    for role, name in (('positions', 'get_account_positions'), ('balances', 'get_account_balances')):
        desc = manifest[role]
        payload = sample.json.loads(Path(desc['local_path']).read_text())
        observed = payload['value']['structuredContent']
        if role == 'positions':
            observed['positions'][0].update(contract_description=symbol, currency=units)
        else:
            observed['balances'][0].update(currency=units, cash_balance=cash, settled_cash=cash)
        manifest[role] = {**desc, **sample.descriptor(directory, name + '.json', payload)}
    broker = sample.descriptor(directory, 'broker.json', manifest)
    config = sample.native_configuration(root, directory, snapshot, owner, broker)
    code = '美元' if target_units == 'USD' else '台幣'
    source_line = f'| {symbol} | 100% | {target_amount} |'
    origin = sample.descriptor(directory, 'target.md',
        f'| 標的 | 比例 | 目標金額 {target_units} {code} |\n| --- | --- | --- |\n{source_line}\n')
    approved = build_approved_target_view(client_id=client, source_path=origin['local_path'],
        source_reference='SYNTHETIC-TARGET', source_available_at=sample.APPROVED,
        target_version=1, allocation_version='1', rows=[dict(source_line=source_line, weight='1')],
        mappings=[dict(instrument_id=symbol, ticker=symbol, asset_type='BROAD_ETF')])
    config['request_seed']['confirmed_target'] = approved['target']
    config['context_seed'].update(target_hash=approved['target']['target_hash'],
        approved_document_target_source=approved['trusted_approved_target_source'])
    config['focus_symbol'] = symbol
    if fx:
        config['fx_observation'] = fx
    approval = sample.json.loads(Path(config['approved_account_planning_source']['local_path']).read_text())
    approval['available_cash'] = cash
    config['approved_account_planning_source'] = sample.descriptor(directory, 'approval.json', approval)
    if symbol in ('0050', 'VOO'):
        cls = Path(config['classification_source']['local_path']).read_text()
        cls += '\n# 第五十章｜0050型\n# 第四十八章｜S&P 500／VOO型\n廣泛分散核心市場結構 → `A`\n'
        cls += "中度集中／成長或大型權值集中，但仍屬Broad核心曝險 → `B`\n"
        config['classification_source'].update(sample.descriptor(directory, 'classification.md', cls))
    return database, client, owner, quantity, cash, config


def run_case(root, directory, account, value, baseline):
    import formal_mode_analysis
    import holdings_analysis
    from livingwater_v82_runtime import approved_decision
    from menu04_release import RELEASE_VERSION, select04
    from member_v82_advice import deliver
    from family_input import digest

    label, symbol, units, target_units, _, fx, expected_target, expected_gap, expected_cash_amount = value
    database, client, owner, quantity, cash, config = configure(root, directory, value, account)
    work = sample.SyntheticWork(account, client, database)
    original = database.read_bytes()
    real_gap = formal_mode_analysis.build_formal_conclusion
    real_evaluate = approved_decision.evaluate

    def fixed_stage(context, core):
        calculated = real_evaluate(context, core)
        calculated.update(selected_mode='TREND', formal_stage='STAGE_9', canonical_target_rate='1')
        return calculated

    def with_qualified_sources(repo, row, request, **kwargs):
        # Isolate the same-round quote qualification and agreed deployment stage.
        # The packaged currency arithmetic and order calculation remain real.
        verified = deepcopy(row)
        verified['position_valuation_allowed'] = True
        verified['market']['market_identity'] = {'currency': units}
        verified['owner_order_confirmation'] = {
            'schema_version': 'Family.W8.OwnerNoOpenOrders.v1', 'client_id': client, 'owner': owner,
            'no_open_orders': True, 'source_reference': 'SYNTHETIC-NO-ORDERS'}
        verified.pop('broker_order_source', None)
        if fx:
            verified['same_run_gap_price'] = {'currency': units, 'fx_observation': fx}
        return real_gap(repo, verified, request, **kwargs)

    with patch.object(approved_decision, 'evaluate', fixed_stage), patch.object(
            holdings_analysis, 'build_formal_conclusion', with_qualified_sources):
        response = select04(work, work_dir=directory / 'run', fetch_drive=work.fetch,
                            menu04={'native_source_config': config})
    result = response['result']
    assert response['menu04_release_version'] == RELEASE_VERSION
    assert result['trade_action'] == 'NO_TRADE' and result['trade_authorization'] == 'NONE'
    assert result['canonical_result'] is None and work.reads == [work.files.ledger_id]
    assert database.read_bytes() == original
    assert Decimal(result['cash_trial']['decimal_values']['available']) == Decimal(cash)
    row, = result['analysis_result']['positions']
    assert row['symbol'] == symbol and Decimal(row['holding']['quantity']) == Decimal(quantity)
    rec = row['current_analysis']['recommendation']
    formal = row['formal_conclusion']
    report = {'positions': [row], 'client_id': client,
              'current_portfolio_reference': {'positions': [{'symbol': symbol, 'quantity': quantity,
                  'currency': units, 'observed_close': '100', 'observed_market_date': sample.TODAY[:10]}],
                  'reporting_FX': fx},
              'accepted_owner_financial_facts': {'accepted_net_available_by_currency': {units: cash}},
              'report_digest': digest(row)}
    advice = deliver(report, root)['positions'][0]['allocation_advice']
    assert advice['estimate_cash'] == cash
    if baseline and label == 'USD-to-TWD':
        assert rec['calculation_target'] is None and advice['selected_estimate'] is None
        assert formal['deployment_gap']['status'] != 'COMPUTED'
    elif expected_target is None:
        assert rec['calculation_target'] is None and advice['selected_estimate'] is None
        assert formal['deployment_gap']['status'] != 'COMPUTED'
        assert 'verified_same_run_target_FX' in formal['deployment_gap']['missing_fields']
        assert 'allocation_reference_amount' in advice['missing_estimate_inputs']
    else:
        assert Decimal(rec['calculation_target']['amount']) == Decimal(expected_target)
        assert rec['calculation_target']['currency'] == units
        computed = formal['deployment_gap']
        if not baseline:
            assert computed['status'] == 'COMPUTED', computed
            assert computed['currency'] == units and rec['buy_gap_currency'] == units
            assert Decimal(computed['value']['positive_deployment_gap']) == Decimal(expected_gap)
            assert Decimal(rec['buy_gap_amount']) == Decimal(expected_gap)
        assert Decimal(advice['selected_estimate']['gap_amount']) == Decimal(expected_gap)
        assert Decimal(advice['selected_estimate']['estimate_amount']) == Decimal(expected_cash_amount)
    selected = advice['selected_estimate'] or {}
    print(f'{account} {RELEASE_VERSION} {label} cash={cash} {units} '
          f'formal={formal["deployment_gap"]["status"]} target={advice["reference_amount"]} '
          f'gap={selected.get("gap_amount")} trial={selected.get("estimate_amount")}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('--account', choices=sample.ALIASES, default='AR')
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        root = folder / 'distribution'
        shutil.copytree(args.runtime / '系統工程', root / '系統工程',
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(args.runtime / 'menu04_release.py', root / 'menu04_release.py')
        history = root / 'data/market_history/global'
        history.mkdir(parents=True)
        dates = [(sample.EVALUATED.date() - sample.timedelta(days=i)).isoformat() for i in range(21,0,-1)]
        for symbol in ('VOO', '0050.TW'):
            sample.descriptor(history, f'{symbol}.csv', 'Date,Open,High,Low,Close,Volume\n' +
                              ''.join(f'{day},100,101,99,100,100000\n' for day in dates))
        sample.descriptor(history, 'manifest.json', {'items': {symbol: dict(status='OK',
            rows=len(dates), latest_observation=dates[-1], last_verified_utc=sample.TODAY)
            for symbol in ('VOO', '0050.TW')}})
        sys.path[:0] = [str(root), str(root / '系統工程/Family/W5'), str(root / '系統工程/Family/W8')]
        from formal_mode_analysis import native
        native(root)
        for value in (CASES[:1] if args.baseline else CASES):
            case = folder / value[0]
            case.mkdir()
            run_case(root, case, args.account, value, args.baseline)


if __name__ == '__main__':
    main()
