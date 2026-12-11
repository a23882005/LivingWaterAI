"""Build the Menu 04 .18 distribution from verified inputs without reaching any live service."""
import argparse
from hashlib import sha1, sha256
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

VERSION = '93433e9-menu04.18'
PREVIOUS = '93433e9-menu04.17'
PREVIOUS_COMMIT = 'fc6ad0c8880330398474cd392b32a1b3f3075ebd'
INPUTS = {
    'runtime': '068a4420447451969160527717be0cc04425a3962ec6374a321941a4e1ea98bf',
    'cash': 'cf8da8498f52f7b307685cec1491993e15d1746115b658a861a6402498e1babe',
    'display': 'c4a2a092d904fb5a5411e7dfb368f99bb15f2e94900b4a7fd6883130654d0c42',
}
MACRO_PATHS = (
    'scripts/validate_v703_publication.py',
    'scripts/build_daily_v703_site.py',
    'scripts/v70_chart_viewer.py',
    'scripts/v703_rolling_history.py',
    'scripts/v703_cpi_availability.py',
    'scripts/v703_hlw_carry.py',
    'scripts/monthly_research/v70_month_end.py',
    'scripts/monthly_research/spy_tradingview_widget.py',
)
FAMILY = Path('系統工程/Family')
VERIFIER = 'verify_menu04_macro_runtime.py'


def digest(body):
    return sha256(body).hexdigest()


def run_local_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replace_once(body, original, replacement):
    if body.count(original) != 1:
        raise ValueError(f'Unexpected release source: {original[:100]!r}')
    return body.replace(original, replacement, 1)


def fix_funding_cutoff(runtime):
    path = runtime / FAMILY / 'W8/native_funding_advice.py'
    old = path.read_bytes()
    new = replace_once(old,
        b'contexts,_=producer.funding_contexts(snapshot,native_owner,trial,run,ref)',
        b'contexts,_=producer.funding_contexts(snapshot,native_owner,trial,run,ref,\n'
        b'                                             evaluation_at=when)')
    lock = runtime / FAMILY / 'W5/dependency_lock.json'
    body = lock.read_bytes()
    for hash_file in (digest, lambda data: sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()):
        body = replace_once(body, hash_file(old).encode(), hash_file(new).encode())
    path.write_bytes(new)
    lock.write_bytes(body)


def build(*, runtime_zip, cash_zip, display_zip, repo, release_commit, output):
    if not re.fullmatch('[0-9a-f]{40}', release_commit):
        raise ValueError('Provide the fixed GitHub release commit')
    archives = dict(runtime=runtime_zip, cash=cash_zip, display=display_zip)
    for name, path in archives.items():
        if digest(path.read_bytes()) != INPUTS[name]:
            raise ValueError(f'Input package does not match official {name}')
    with TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        for name in ('cash', 'display'):
            with ZipFile(archives[name]) as package:
                package.extractall(scratch / name)  # The entire input ZIP was verified above.
        sys.dont_write_bytecode = True
        cash = run_local_module(scratch / 'cash/apply_menu04_cash.py', 'menu04_verified_cash_122')
        display = run_local_module(scratch / 'display/apply_account_display.py', 'menu04_verified_display_101')
        runtime = scratch / 'runtime'
        cash.assemble(runtime_zip, runtime)
        display.assemble('04', runtime)
        fix_funding_cutoff(runtime)
        macro = {}
        for name in MACRO_PATHS:
            body = subprocess.check_output(['git', '-C', str(repo), 'show', f'{PREVIOUS_COMMIT}:{name}'])
            destination = runtime / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(body)
            macro[name] = digest(body)
        entry = runtime / 'menu04_release.py'
        body = replace_once(entry.read_bytes(), PREVIOUS_COMMIT.encode(), release_commit.encode())
        entry.write_bytes(replace_once(body, PREVIOUS.encode(), VERSION.encode()))
        (runtime / 'tests' / VERIFIER).write_bytes(Path(__file__).with_name(VERIFIER).read_bytes())
        manifest_path = runtime / 'RELEASE.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        inventory = {str(path.relative_to(runtime)): digest(path.read_bytes())
                     for path in sorted(runtime.rglob('*')) if path.is_file() and path != manifest_path}
        manifest.update(release_version=VERSION, release_commit=release_commit,
                        predecessor_commit=PREVIOUS_COMMIT, predecessor_release_sha256=INPUTS['runtime'],
                        rollback_archive_sha256=INPUTS['runtime'], files=inventory,
                        integrated_cash='v1.2.2', integrated_display='Family.AccountDisplay.v1.0.1',
                        input_package_sha256=INPUTS,
                        macro_validation={'source_commit': PREVIOUS_COMMIT, 'files': macro})
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        with ZipFile(output, 'w', compression=ZIP_DEFLATED, compresslevel=9) as package:
            for name in ['RELEASE.json', *inventory]:
                entry = ZipInfo(name)
                entry.external_attr = 0o100644 << 16
                package.writestr(entry, (runtime / name).read_bytes(), compress_type=ZIP_DEFLATED)
    print(json.dumps({'release': VERSION, 'files': len(inventory), 'sha256': digest(output.read_bytes()),
                      'macro_files': len(macro)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('runtime-zip', 'cash-zip', 'display-zip', 'repo', 'output'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--release-commit', required=True)
    build(**vars(parser.parse_args()))


if __name__ == '__main__':
    main()
