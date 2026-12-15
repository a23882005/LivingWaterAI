"""Replay one household through the released 01, original 02 and official 04 in isolation."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent


def unpack(path,expected,dest):
    if sha256(path.read_bytes()).hexdigest()!=expected:
        raise ValueError('Release checksum differs: '+str(path))
    with ZipFile(path) as z:
        z.extractall(dest)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('base',type=Path);p.add_argument('menu04',type=Path);p.add_argument('member',choices=['Arthur','Joseph','MOU','Lilian'])
    a=p.parse_args()
    with TemporaryDirectory() as d:
        root=Path(d)
        pins=json.loads((HERE/'replay-pins.json').read_text())
        unpack(a.base,pins['base'],root/'base');unpack(a.menu04,pins['menu04'],root/'menu04')
        family=root/'base/runtime/core/系統工程/Family'
        subprocess.run([sys.executable,str(HERE/'apply_menu01.py'),str(family)],check=True)
        subprocess.run([sys.executable,str(HERE/'verify_menu01.py'),str(family),str(root/'menu04'),'--member',a.member],check=True)
