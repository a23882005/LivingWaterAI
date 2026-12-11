"""Apply account display files to one isolated, verified menu working copy."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


def digest(value):
    return sha256(value).hexdigest()


def assemble(menu, workspace):
    release = Path(__file__).resolve().parent
    workspace = Path(workspace).resolve(strict=True)
    registry = json.loads((release / 'RELEASE.json').read_text(encoding='utf-8'))
    if registry.get('release') != 'Family.AccountDisplay.v1.0.1' or menu not in registry['menus']:
        raise ValueError('ACCOUNT_DISPLAY_WRONG_RELEASE_OR_MENU')
    patches = []
    for filename, wanted in registry['menus'][menu].items():
        relative = Path(filename)
        target = (workspace / relative).resolve()
        if relative.is_absolute() or not target.is_relative_to(workspace):
            raise ValueError('ACCOUNT_DISPLAY_INVALID_TARGET')
        replacement = (release / menu / relative).read_bytes()
        if digest(replacement) != wanted['sha256']:
            raise ValueError('ACCOUNT_DISPLAY_BAD_PATCH:' + filename)
        actual = digest(target.read_bytes()) if target.exists() else None
        if actual != wanted['sha256']:
            if actual != wanted['original_sha256']:
                raise ValueError('ACCOUNT_DISPLAY_BASE_MISMATCH:' + filename)
            patches.append((target, replacement))
    for target, replacement in patches:
        target.write_bytes(replacement)
    return registry['release']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('menu', choices=('02', '03', '04', '06-11', '14'))
    parser.add_argument('workspace')
    args = parser.parse_args()
    print(assemble(args.menu, args.workspace))
