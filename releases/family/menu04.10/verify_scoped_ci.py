"""Check the published .10 files and both trade time windows on broker receipts."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


RELEASE = Path(__file__).resolve().parent
REPO = RELEASE.parents[2]
FAMILY = Path('系統工程/Family')


def main():
    manifest = json.loads((RELEASE / 'RELEASE.json').read_text())
    assert manifest['release_version'] == '93433e9-menu04.10'
    changed = ('menu04_release.py', 'tests/verify_menu04_disappeared_fill_entry.py',
               (FAMILY / 'W5/broker_snapshot_source.py').as_posix())
    for name in changed:
        assert sha256((RELEASE / name).read_bytes()).hexdigest() == manifest['files'][name], name

    sys.path[:0] = [str(RELEASE / FAMILY / 'W5'), str(REPO / FAMILY / 'W5'),
                    str(RELEASE / 'tests'), str(RELEASE.parent / 'menu04.8/tests')]
    import verify_menu04_order_receipt_entry as fixture
    from verify_menu04_disappeared_fill_entry import broker_receipt, time_window_cases
    from broker_snapshot_source import read

    at = datetime(2026, 12, 7, 0, 25, tzinfo=fixture.TW)
    order_receipt = (at - timedelta(minutes=10)).isoformat()
    trade_receipt = (at - timedelta(minutes=5)).isoformat()
    owner = {'client_id': 'CI-FILL-WINDOWS', 'account': 'CI-USD', 'currency': 'USD'}
    snapshot = {'source_sha256': 'b' * 64}
    request = {'client_id': owner['client_id'], 'run_id': 'CI-FILL-WINDOWS', 'owner': owner,
               'evaluation_at': at.isoformat(), 'client_snapshot': {'payload': snapshot}}
    fill = {'trade_id': 'CI-FULL-FILL', 'order_id': 1, 'contract_id': 1002, 'symbol': 'VT',
            'account': owner['account'], 'side': 'SELL', 'currency': 'USD', 'size': '5'}

    with patch.multiple(fixture, TODAY=order_receipt, AFTER_FILL=trade_receipt,
                        YESTERDAY=(at - timedelta(days=1)).isoformat()), TemporaryDirectory() as root:
        for name, inputs, quantity, gap in time_window_cases(fill, baseline=False):
            directory = Path(root) / name
            directory.mkdir()
            view = read(request, broker_receipt(directory, owner, snapshot, **inputs))
            assert view['order_source']['unresolved_order_symbols'] == (['VT'] if gap is None else []), name
            assert view['order_source']['active_orders'] == [], name
            assert {row['symbol']: row['quantity'] for row in view['positions']} == {'VT': str(quantity), 'SPY': '5'}, name
            assert view['cash']['total'] == '800' and view['cash']['available'] is None, name
            assert view['database_written'] is False and view['trade_action'] == 'NO_TRADE', name
            print(f'{name}: PASS')


if __name__ == '__main__':
    main()
