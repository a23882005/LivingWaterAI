"""MOU 03 display 6.8. Private Work only. No writes to Drive or login.
Pass the actual conversation ID, current receipt and login snapshot. Supply
four parallel Drive metadata results, and the original verified local files.
Never use a cached result for adoption or saving.
"""
import json, os, tempfile, hashlib, secrets
from pathlib import Path
from time import perf_counter
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

def sha(b):
    return hashlib.sha256(b).hexdigest()

def index(key):
    return sha(json.dumps(key,sort_keys=True).encode())

def put(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(raw)
    os.replace(f.name,path)

def display03(chat,receipt,login,meta,folder,M,H,*,root='/workspace'):
    t=perf_counter()
    from mou_menu_entry import MOUWork
    from mou_project_bindings import MOU
    from family_conversation_lease import receipt_key
    w=MOUWork(3,latest_receipt=receipt,github_login=login,files=MOU)
    if not isinstance(chat,str) or not chat.strip():
        raise ValueError('缺本串識別')
    auth=perf_counter()
    root=Path(root).resolve(strict=True)
    folder=Path(folder).resolve(strict=True)
    ids=[MOU.ledger_id,MOU.progress_id,MOU.benchmark_id,MOU.history_zip_id]
    names=['mou.db','mou_03_股票配置選擇進度.xlsx','標的績效基準資料.xlsx','家人03_行情.zip']
    files=[folder/n for n in names]
    rows={m['id']:m for m in meta}
    if len(meta)!=4 or set(rows)!=set(ids):
        raise ValueError('原件 ID 不符')
    revisions=[]
    for ident,path in zip(ids,files):
        row=rows[ident]
        version=row.get('version') or row.get('modified_time')
        if not version or row['title']!=path.name or path.is_symlink() or sha(path.read_bytes())!=row['sha256_checksum']:
            raise ValueError('重新取件 '+path.name)
        revisions.append((ident,version,row['sha256_checksum']))
    from importlib.util import find_spec
    codes=[sha(Path(p).read_bytes()) for p in [find_spec("MOU03_start_v67").origin,M,H]]
    if codes!=['d802e1628232a6b58cfb194204f5b1545b9cbb8f62999e0cd1e98bc81895c7cb',
               '2ccc9279dc151b1d3d0e9fb8148b7776c56e311d9ce7a6d624135e809c8bad83',
               '717bbb4f5e7040e5d21f2fc39879da9b599e85d58deeff5b9a5e5247372bd7ca']:
        raise ValueError('03 原碼指紋不符')
    session=index(['MOU',chat,str(receipt_key('MOU',receipt)),str(folder),str(root)])
    record=folder/('.mou-display-'+session)
    revision=index([codes,revisions,str(datetime.now(timezone(timedelta(hours=8))).date()),'6.8'])
    checked=perf_counter()
    def result(path,raw,hit,built):
        return SimpleNamespace(path=path,checksum=sha(raw),hit=hit,
            seconds=dict(login=auth-t,verify=checked-auth,open03=built,total=perf_counter()-t))
    try:
        item=json.loads(record.read_bytes())
        if item['version']==revision:
            path=root/item['name']
            if path.parent==root and path.name.startswith('mou-plans-') and not path.is_symlink():
                raw=path.read_bytes()
                if sha(raw)==item['sha']:
                    return result(path,raw,True,0)
    except (OSError,ValueError,KeyError,TypeError):
        pass
    from MOU03_start_v67 import open03
    db,P,B,A=files
    x=open03(w,db,revisions[0][-1],P,B,A,M,H)
    built=perf_counter()-checked
    raw=x.fragment.encode('utf-8')
    if any(sha(p.read_bytes())!=r[-1] for p,r in zip(files,revisions)):
        raise ValueError('原件已變動')
    path=root/('mou-plans-'+secrets.token_hex(12)+'.html')
    put(path,raw)
    if path.read_bytes()!=raw:
        raise IOError('03 原頁讀回不符')
    put(record,json.dumps(dict(name=path.name,version=revision,sha=sha(raw))).encode())
    return result(path,raw,False,built)
