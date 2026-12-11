"""Run display checks using the staged original routes and synthetic data."""

import argparse
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile
from io import BytesIO

from test_account_display import load, fixture

W8 = Path('系統工程/Family/W8')
ALIASES = {'AR': 'Arthur', 'JO': 'Joseph', 'MOU': 'MOU', 'LI': 'Lilian'}


def check(staged, household, mother=None):
    label_module = load(staged / '02/family_account_display.py')
    plans = load(staged / '03' / W8 / 'family03_plans.py')
    cash = load(staged / '06-11/runtime/core' / W8 / 'menu06_11_entry.py')
    snap = fixture(ALIASES[household])
    labels = label_module.position_labels(label_module.snapshot_account_labels(snap))
    cutoff = '2026-12-02T10:00:00+00:00'
    rows = [dict(symbol='0050', instrument_key='local-0050', account_key=key,
                 quantity=str(quantity), observed_at=cutoff, currency='TWD',
                 source_row={'position_source_reference': 'synthetic-' + key})
            for key, quantity in [('SEC-A', 3), ('SEC-B', 5)]]
    view = plans.holding_choices({'ledger_positions': rows, 'analysis_security_positions': [],
                                  'source_layer_conflicts': []}, cutoff,
                                 listing=lambda _: (('0050', 'xtai', 'TWD', ''), '0050'), accounts=labels)
    details = view['details']['0050']['券商明細']
    assert view['details']['0050']['已核股數'] == '8'
    assert {(r['帳戶'], r['券商／帳戶'], r['股數']) for r in details} == {
        ('SEC-A', '國內證券戶 1', '3'), ('SEC-B', '國內證券戶 2', '5')}

    record = {'record': {'account_key': 'SEC-B', 'currency': 'TWD'}}
    replay = {'status': 'STAGED', 'business_result': {'event_key': 'individual-fill', 'quantity': '5'}}
    work = SimpleNamespace(number=11, require_login=lambda: household, run=lambda **_: deepcopy(replay))
    response = cash.run(work, payload=record, display_scope={
        'account_key': 'SEC-B', 'currency': 'TWD', 'account_channel': 'DOMESTIC_SECURITIES'})
    assert response.pop('account_display') == '國內證券戶' and response == replay
    assert cash.run(work, payload=record, display_scope={
        'account_key': 'SEC-A', 'currency': 'TWD', 'account_channel': 'DOMESTIC_SECURITIES'
    })['account_display'] == '帳戶類型待核'
    assert cash.menu06_intake({'account_channel':'DOMESTIC_SETTLEMENT_BANK'})['text'] == cash.DOMESTIC_QUESTION

    sys.path.insert(0, str(staged / '14/standalone14/tests'))
    from test_menu14_position_cutoff import PREVIOUS, synthetic_snapshot
    from test_menu14_drift_cash import _digest, inputs
    from w6_report_workbook import SHEETS, _rows, make_render_inputs
    from w6_member_render import _menu14_blocks, render_current_w6

    report_snapshot = synthetic_snapshot([('a', 'VT', PREVIOUS, 7), ('b', 'SPY', PREVIOUS, 11)], account=household)
    for row, channel in zip(report_snapshot['tables']['portfolio_account'], ('DOMESTIC_SECURITIES', 'OVERSEAS_SECURITIES')):
        row.update(account_channel=channel, account_label='合成不同券商')
    report_snapshot['payload_digest'] = _digest(report_snapshot['tables'])
    formal, result, data = inputs(report_snapshot, account=household)
    workbook_rows, _ = _rows(data, result['market'], formal)
    assert {(r[0], r[-1]) for r in workbook_rows[SHEETS[17]][1:]} == {('a', '國內證券戶'), ('b', '海外證券帳戶')}
    canonical, artifacts = make_render_inputs(data, formal, result['market'])
    with ZipFile(BytesIO(artifacts['report_chapters.zip'])) as z:
        cells = z.read(f'17_{SHEETS[17]}.csv').decode('utf-8-sig')
        assert '國內證券戶' in cells and '海外證券帳戶' in cells
    parts = str(_menu14_blocks(canonical, canonical['menu14_report_details']))
    assert '國內證券戶' in parts and '海外證券帳戶' in parts and '合成不同券商' not in parts
    if mother is not None:
        rendered = render_current_w6(canonical, mother)['artifacts']
        assert all(label in rendered['report.html'].decode() for label in ('國內證券戶', '海外證券帳戶'))
        with TemporaryDirectory() as tmp:
            pdf = Path(tmp) / 'report.pdf'
            pdf.write_bytes(rendered['report.pdf'])
            words = subprocess.check_output(['pdftotext', str(pdf), '-']).decode()
            assert all(label in words for label in ('國內證券戶', '海外證券帳戶'))
    print(ALIASES[household], '03 per-account holdings, 06/11 intake, 14 XLSX/CSV and report labels passed',
          'including original HTML/PDF' if mother is not None else '')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('staged', type=Path)
    p.add_argument('household', choices=ALIASES)
    p.add_argument('--w6', type=Path)
    args = p.parse_args()
    check(args.staged.resolve(), args.household, args.w6.resolve() if args.w6 else None)
