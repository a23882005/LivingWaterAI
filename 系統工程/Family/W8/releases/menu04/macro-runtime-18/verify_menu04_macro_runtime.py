"""Replay the real Menu 04 entry with an isolated ledger and a pinned macro policy."""
import argparse
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from shutil import copytree, ignore_patterns
import sqlite3
import sys
from tempfile import TemporaryDirectory


def synthetic_macro(clock):
    """A dated, internally consistent test feed. These are not market observations."""
    checked = (clock - timedelta(hours=1)).isoformat()
    fetched = (clock - timedelta(hours=2)).isoformat()
    source = 'https://www.federalreserve.gov/monetarypolicy/openmarket.htm'
    candidates = [dict(site=str(n), url=source, metric_or_horizon='Fed target',
                       status='FOUND', checked_at=checked) for n in range(4)]
    rates = dict(value=4.125, status='OK', unit='%', method='synthetic target midpoint',
                 dataDate='2026-07-30', effectiveDate='2026-07-30', publicationDate='2026-07-29',
                 source=source, policySchema='fed-target-evidence-v1', retrievalTime=fetched,
                 lastVerifiedAt=checked, lowerBound=dict(value=4.0,effective_date='2026-07-30'),
                 upperBound=dict(value=4.25,effective_date='2026-07-30'), candidateChecks=candidates)
    rates['sourceEvidence'] = dict(url=source, checked_at=checked, value=rates['value'],
        effective_date=rates['effectiveDate'], publication_date=rates['publicationDate'],
        lower_bound=rates['lowerBound'], upper_bound=rates['upperBound'], result='CURRENT_CONFIRMED',
        excerpt='Synthetic fixture only: current target interval', response_sha256='a'*64)
    indicators = {'m06_rate':rates}
    for name, day in [('m06_inf','2026-10-31'),('m06_rstar','2026-09-30'),('m06_output_gap','2026-09-30')]:
        indicators[name] = dict(value=2.0,status='OK',dataDate=day,method='synthetic fixture',
                                source='https://example.com/synthetic',candidateChecks=candidates)
    indicators['m06'] = dict(value=-0.875,dataDate='2026-09-30',status='OK')
    return dict(schema='V70.3/family-macro-feed-v3',asOf=checked,
                verification=dict(ready=True),indicators=indicators)


def set_mixed_ledger(path, client, owner, fixture):
    """Represent one verified overseas contribution and a separate domestic cash account."""
    with sqlite3.connect(path) as db:
        db.execute('DROP TABLE funding_source')
        db.execute('''CREATE TABLE funding_source (client_id TEXT, source_id TEXT, source_state TEXT,
                   evidence_state TEXT, source_kind TEXT, currency_code TEXT, amount_minor INTEGER,
                   account_key TEXT)''')
        db.execute('INSERT INTO funding_source VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (client, 'SYNTHETIC-DEPOSIT', 'CONFIRMED_IN_ACCOUNT', 'VERIFIED', 'CASH_DEPOSIT', 'USD',
             30000, owner['account']))
        db.execute('INSERT INTO portfolio_account VALUES (?, ?, ?, ?, ?)',
            (client, 'DOMESTIC-TEST', 'TWD', 'KNOWN', fixture.OLDER))
        db.execute('INSERT INTO currency_registry VALUES (?, ?, ?)', (client, 'TWD', 2))
        db.execute('INSERT INTO cash_balance_snapshot VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (client, 'DOMESTIC-TEST','TWD','DOMESTIC-BALANCE',fixture.APPROVED,1,4000000,'VERIFIED'))


def seed_prices(root, fixture):
    history = root / 'data/market_history/global'
    history.mkdir(parents=True)
    dates = [fixture.EVALUATED.date() - timedelta(days=i) for i in range(400,0,-1)]
    dates = [str(day) for day in dates if day.weekday()<5]
    csv = 'Date,Open,High,Low,Close,Volume\n' + ''.join(f'{day},100,101,99,100,100000\n' for day in dates)
    fixture.descriptor(history,'VT.csv',csv)
    fixture.descriptor(history,'manifest.json',{'items':{'VT':dict(status='OK',rows=len(dates),
        latest_observation=dates[-1],last_verified_utc=fixture.TODAY)}})


def run_case(root, folder, account, case, fixture, baseline, instructions):
    from family_input import TABLES, read_snapshot
    from market_bridge import read_macro_snapshot
    from menu04_release import select04

    client = 'fam_' + sha256(account.encode()).hexdigest()[:32]
    owner = dict(client_id=client,account='SYNTHETIC-'+account,broker='IBKR',
                 currency='USD',funding_domain='INVESTMENT')
    db = fixture.make_database(folder,client,fixture.ALIASES[account],owner,TABLES)
    set_mixed_ledger(db,client,owner,fixture)
    original_sha = sha256(db.read_bytes()).hexdigest()
    snapshot = read_snapshot(db,expected_client_id=client)
    work = fixture.SyntheticWork(account,client,db)
    broker = fixture.broker_receipt(folder,owner,snapshot,fixture.TODAY,[])
    config = fixture.native_configuration(root,folder,snapshot,owner,broker)
    feed = synthetic_macro(fixture.EVALUATED)
    if case=='stale':
        feed['asOf']=(fixture.EVALUATED-timedelta(hours=26)).isoformat()
    if case=='invalid':
        feed['indicators']['m06']['value'] += 1
    descriptor = fixture.descriptor(folder,'macro-tested.json',feed)
    descriptor['schema_version']='Family.W5.VerifiedMacroFeedSource.v1'
    macro = read_macro_snapshot(root,source_commit='SYNTHETIC-INPUT',source=descriptor)
    config['run_binding']['macro_snapshot']=macro
    for seed in ('request_seed','context_seed'):
        config[seed]['expected_versions']['market']=macro['digest']
    try:
        response=select04(work,work_dir=folder/'run',fetch_drive=work.fetch,
                          menu04={'native_source_config':config}, project_instructions=instructions)
    except FileNotFoundError as exc:
        if not baseline or Path(exc.filename)!=root/'scripts/validate_v703_publication.py':
            raise
        assert sha256(db.read_bytes()).hexdigest()==original_sha
        return dict(account=account,case=case,status='REPRODUCED',missing='scripts/validate_v703_publication.py')
    assert not baseline
    report=response['result']
    expected={'fresh':'FRESH','stale':'STALE','invalid':'UNKNOWN'}[case]
    v70=report['native_source_freshness']['v70']
    assert v70['state']==expected,v70
    assert v70['policy_sha256']==sha256((root/v70['policy_source']).read_bytes()).hexdigest()
    assert report['trade_action']=='NO_TRADE' and report['trade_authorization']=='NONE'
    assert (folder/'run/menu04-official.db').read_bytes() == db.read_bytes()
    assert work.reads==[work.files.ledger_id] and sha256(db.read_bytes()).hexdigest()==original_sha
    assert report['new_investment_scenario']['total_new_investment_amount']=='300'
    assert Decimal(report['cash_trial']['decimal_values']['available'])==800
    rows=report['analysis_result']['positions']
    assert len(rows)==1 and rows[0]['symbol']=='VT' and Decimal(rows[0]['holding']['quantity'])==5
    reco=rows[0]['current_analysis']['recommendation']
    assert Decimal(reco['confirmed_position_amount'])==500,reco
    return dict(account=account,case=case,status='PASS',macro=v70['state'],reason=v70['reason'],
                cash=report['cash_trial']['decimal_values']['available'],hold='5',market_value='500',deposit='300',
                funding=report['deployment_status']['native_funding_components'],release=response['menu04_release_version'],
                trade=report['trade_action'],source_db_unchanged=True,
                recommendation_status=reco['status'], missing_fields=reco['missing_fields'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime',type=Path)
    parser.add_argument('--account',required=True,choices=['AR','JO','MOU','LI'])
    parser.add_argument('--baseline',action='store_true')
    parser.add_argument('--instructions',type=Path)
    args=parser.parse_args()
    instructions = args.instructions.read_text(encoding='utf-8') if args.instructions else None
    with TemporaryDirectory() as temp:
        root=Path(temp)/'runtime'
        copytree(args.runtime.resolve(),root,ignore=ignore_patterns('__pycache__'))
        family=root/'系統工程/Family'
        sys.path[:0]=[str(root),str(root/'tests'),str(family/'W5'),str(family/'W8')]
        import verify_menu04_order_receipt_entry as fixture

        seed_prices(root,fixture)
        for case in (('fresh',) if args.baseline else ('fresh','stale','invalid')):
            folder=Path(temp)/case
            folder.mkdir()
            result=run_case(root,folder,args.account,case,fixture,args.baseline,instructions)
            print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
