"""Short-lived Hostinger worker. Server source and configuration never enter public_html."""
import json, os, stat, sys, time
from contextlib import closing
from pathlib import Path
import server

ROOT=Path(__file__).resolve().parent.parent.parent
os.umask(0o077)

def persisted_rate(member,kind,window,cap):
    now=time.time()
    with closing(server.db()) as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('CREATE TABLE IF NOT EXISTS throttle (member TEXT, kind TEXT, happened REAL)')
        c.execute('DELETE FROM throttle WHERE happened<=?',(now-120,))
        count=c.execute('SELECT COUNT(*) FROM throttle WHERE member=? AND kind=? AND happened>?',(member,kind,now-window)).fetchone()[0]
        if count>=cap: raise server.Failure(429,'請求太頻繁，請稍後再試。')
        c.execute('INSERT INTO throttle VALUES (?,?,?)',(member,kind,now))
        c.commit()

def route(config_path, payload):
    if not isinstance(payload,dict) or set(payload)!={'authorization','request'}:
        return 400,{'error':'REQUEST_INVALID'}
    if not config_path.is_file() or config_path.is_symlink():
        return 503,{'error':'PILOT_NOT_CONFIGURED'}
    if stat.S_IMODE(config_path.stat().st_mode)&0o077:
        return 503,{'error':'PILOT_CONFIGURATION_PERMISSIONS_INVALID'}
    conf=json.loads(config_path.read_text())
    state=Path(conf['state_db']).resolve()
    if not state.is_relative_to(config_path.parent.resolve()): return 503,{'error':'PILOT_CONFIGURATION_INVALID'}
    server.configure(config_path)
    server.throttle=persisted_rate
    for key in ('OPENAI_API_KEY','OPENAI_MODEL'):
        os.environ.pop(key,None)
        value=conf.get(key.lower())
        if value: os.environ[key]=value
    try:
        member=server.who(payload['authorization'])
        server.throttle(member,'all',60,60)
        return 200,server.execute(member,payload['request'])
    except server.Failure as e:
        return e.status,{'error':e.message}

def main():
    try:
        raw=sys.stdin.buffer.read(30001)
        if len(raw)>30000: raise ValueError()
        status,body=route(ROOT/'host-settings.json',json.loads(raw))
    except (ValueError,TypeError,KeyError): status,body=400,{'error':'REQUEST_OR_CONFIGURATION_INVALID'}
    except Exception: status,body=503,{'error':'PILOT_UNAVAILABLE'}
    print(json.dumps({'status':status,'body':body},ensure_ascii=False))
if __name__=='__main__': main()
