"""Fixture tests for independent bank and brokerage account presentation."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory

from apply_account_display import assemble


def load(path):
    spec = spec_from_file_location(path.stem, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture(name):
    rows = [{"account_key": key, "client_id": name, "account_label": brand, "account_channel": kind}
            for key, brand, kind in (
                ('BANK-A', '合成 A 銀行', 'DOMESTIC_SETTLEMENT_BANK'),
                ('BANK-B', '合成 B 銀行', 'DOMESTIC_SETTLEMENT_BANK'),
                ('SEC-A', '合成 A 證券', 'DOMESTIC_SECURITIES'),
                ('SEC-B', '合成 B 證券', 'DOMESTIC_SECURITIES'),
                ('GLOBAL', 'Another broker', 'OVERSEAS_SECURITIES'),
                ('PENDING', '無可靠分類', None),
            )]
    rows.append({'account_key': 'UNRELATED', 'client_id': 'other', 'account_channel': 'OVERSEAS_SECURITIES'})
    return {'client_id': name, 'tables': {'portfolio_account': rows}}


if __name__ == '__main__':
    release = Path(__file__).resolve().parent
    helper = load(release / '02/family_account_display.py')
    for household in ('Arthur', 'Joseph', 'MOU', 'Lilian'):
        data = fixture(household)
        before = repr(data)
        labels = helper.position_labels(helper.snapshot_account_labels(data))
        assert len(labels) == 6 and 'UNRELATED' not in labels
        assert labels['BANK-A'] == '國內交割銀行 1' and labels['BANK-B'] == '國內交割銀行 2'
        assert labels['SEC-A'] == '國內證券戶 1' and labels['SEC-B'] == '國內證券戶 2'
        assert labels['GLOBAL'] == '海外證券帳戶' and labels['PENDING'] == '帳戶類型待核'
        assert repr(data) == before
        print(household, 'account classification and isolation OK')
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / 'family_menu02.py'
        path.write_text('unexpected base')
        try:
            assemble('02', path.parent)
        except ValueError as exc:
            assert str(exc).startswith('ACCOUNT_DISPLAY_BASE_MISMATCH:') and path.read_text() == 'unexpected base'
        else:
            raise AssertionError('unverified base accepted')
