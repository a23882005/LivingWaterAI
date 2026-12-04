"""Pilot backend. Run behind a TLS reverse proxy; bind to loopback only."""
import hashlib, hmac, json, os, re, sqlite3, subprocess, sys, time, urllib.error, urllib.request, uuid
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

MEMBERS=('Arthur','Joseph','MOU','Lilian')
NAMES={'01':'初始資料','02':'查看持倉','03':'長期配置'}
LIMIT=24000
rate={}
rate_lock=Lock()
CONFIG={}
DB=None
class Failure(Exception):
 def __init__(self, status, message): self.status=status; self.message=message

def configure(path):
 global CONFIG, DB
 cfg=json.loads(Path(path).read_text())
 m=cfg['members']
 if set(m)!=set(MEMBERS): raise ValueError('Define four separate member grants')
 hashes=[m[n]['token_sha256'] for n in MEMBERS]
 if len(set(hashes))!=4 or not all(re.fullmatch('[0-9a-f]{64}',x) and x!='0'*64 for x in hashes):
  raise ValueError('Member credentials must be independent')
 CONFIG=cfg; DB=Path(cfg['state_db']).expanduser().resolve()
 DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
 with db() as c: c.executescript('''
 CREATE TABLE IF NOT EXISTS thread (id TEXT PRIMARY KEY, member TEXT NOT NULL, title TEXT NOT NULL, created REAL NOT NULL);
 CREATE TABLE IF NOT EXISTS message (seq INTEGER PRIMARY KEY, thread_id TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL,
 FOREIGN KEY(thread_id) REFERENCES thread(id));
 ''')
 DB.chmod(0o600)

def db():
 connection=sqlite3.connect(DB,timeout=10)
 connection.execute('PRAGMA foreign_keys=ON')
 return connection

def who(header):
 if not header.startswith('Bearer ') or not 40<=len(header[7:])<=240: raise Failure(401,'請用本戶的登入碼。')
 actual=hashlib.sha256(header[7:].encode()).hexdigest()
 member=next((n for n in MEMBERS if hmac.compare_digest(actual,CONFIG['members'][n]['token_sha256'])),None)
 if not member: raise Failure(401,'本戶登入碼無效。')
 return member

def throttle(member,kind,window,cap):
 now=time.monotonic()
 with rate_lock:
  k=(member,kind)
  values=[x for x in rate.get(k,[]) if now-x<window]
  if len(values)>=cap: raise Failure(429,'使用較頻繁，請稍後再試。')
  rate[k]=values+[now]

def read(c,member,tid):
 root=c.execute('SELECT id,title FROM thread WHERE id=? AND member=?',(tid,member)).fetchone()
 if not root: raise Failure(404,'找不到本戶這串對話。')
 rows=c.execute('SELECT role,text FROM message WHERE thread_id=? ORDER BY seq DESC LIMIT 50',(tid,)).fetchall()
 return {'id':root[0], 'title':root[1], 'messages':[{'role':r,'text':t} for r,t in rows[::-1]]}

def listing(c,member):
 return [{'id':k,'title':v} for k,v in c.execute('SELECT id,title FROM thread WHERE member=? ORDER BY created DESC LIMIT 100',(member,))]

def formal(member,menu,tid):
 # Adapters are installed by the operator; client cannot select files, client ID or command.
 argv=CONFIG['members'][member].get('menu_adapters',{}).get(menu)
 if not argv: raise Failure(409,f'{menu} 的正式程式尚未接上本戶。沒有讀寫正式帳本。')
 if not isinstance(argv,list) or not argv or not all(isinstance(t,str) for t in argv) or not Path(argv[0]).is_absolute():
  raise Failure(503,'本戶程式設定無效。')
 try:
  data=json.dumps({'member':member,'menu':menu,'thread_id':tid},ensure_ascii=False)
  p=subprocess.run(argv,input=data,text=True,capture_output=True,timeout=35,check=True,
    env={k:v for k,v in os.environ.items() if k not in ('OPENAI_API_KEY',)})
  res=json.loads(p.stdout)
  if res.get('member')!=member or res.get('menu')!=menu or not isinstance(res.get('text'),str) or not res['text'].strip() or len(res['text'])>7500:
   raise ValueError('adapter binding')
  return res['text']
 except Exception:
  raise Failure(503,'本戶正式程式未回傳可核對的結果；請系統管理者查該步，請勿重複確認寫入。')

def openai(text, history):
 key=os.environ.get('OPENAI_API_KEY'); model=os.environ.get('OPENAI_MODEL')
 if not key or not model: raise Failure(409,'雲端尚未設定 OpenAI API；沒有扣額度。')
 # No automatic uploads of statements, tool output or other members' history.
 # Only recent manually entered questions plus API answers are sent.
 instructions=('你是活水 AI 的一般問答助手，使用繁體中文。不能查帳本、不能執行選單、不能寫入或交易，不猜個人持倉。'
               '需要正式資料請請使用者點選對應功能。只有使用者自己在本串輸入的文字可供一般問答。')
 recent=[{'role':m['role'],'content':m['text']} for m in history if m['role'] in ('user','assistant')][-12:]
 body={'model':model,'store':False,'instructions':instructions,'input':recent+[{'role':'user','content':text}],'max_output_tokens':450}
 req=urllib.request.Request('https://api.openai.com/v1/responses',data=json.dumps(body).encode(),
    headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'}, method='POST')
 try:
  with urllib.request.urlopen(req,timeout=30) as r: data=json.load(r)
  out='\n'.join(part['text'] for m in data.get('output',[]) if m.get('type')=='message'
       for part in m.get('content',[]) if part.get('type')=='output_text' and isinstance(part.get('text'),str)).strip()
  if not out: raise ValueError('empty response')
  return out[:6000]
 except urllib.error.HTTPError as e:
  if e.code==429: raise Failure(429,'OpenAI 額度或速率暫時受限。')
  raise Failure(502,'OpenAI 未接受這次請求，請管理者核對金鑰或模型。')
 except Exception: raise Failure(502,'OpenAI 暫時無法完成這次回覆。')

def execute(member,p):
 op=p.get('op')
 allowed={'login':{'op','member'},'new':{'op'},'read':{'op','id'},'menu':{'op','id','menu'},'chat':{'op','id','text'}}
 if not isinstance(op,str) or op not in allowed or set(p)!=allowed[op]: raise Failure(400,'操作格式不正確。')
 with closing(db()) as c:
  if op=='login':
   if p['member']!=member: raise Failure(403,'這個登入碼不屬於選取的戶別。')
   return {'member':member,'threads':listing(c,member)}
  if op=='new':
   tid=str(uuid.uuid4())
   if c.execute('SELECT count(*) FROM thread WHERE member=?',(member,)).fetchone()[0]>=100: raise Failure(409,'試用版已達 100 串上限。')
   c.execute('INSERT INTO thread VALUES (?,?,?,?)',(tid,member,'新對話',time.time())); c.commit()
   return {'thread':read(c,member,tid)}
  tid=p['id']
  if not isinstance(tid,str) or not re.fullmatch('[0-9a-f-]{36}',tid): raise Failure(404,'找不到本戶這串對話。')
  current=read(c,member,tid)
  if op=='read': return {'thread':current}
  if op=='menu':
   num=p['menu']
   if not isinstance(num,str) or num not in NAMES: raise Failure(400,'只提供 01、02、03。')
   reply=formal(member,num,tid)
   if current['title']=='新對話': c.execute('UPDATE thread SET title=? WHERE id=? AND member=?',(NAMES[num],tid,member))
   pair=(('menu','選單 '+num+' '+NAMES[num]),('result',reply))
  else:
   msg=p['text']
   if not isinstance(msg,str) or not msg.strip() or len(msg)>3000: raise Failure(400,'請輸入 1–3000 字。')
   throttle(member,'api',60,8)
   reply=openai(msg,current['messages'])
   pair=(('user',msg),('assistant',reply))
  c.executemany('INSERT INTO message (thread_id,role,text) VALUES (?,?,?)',[(tid,r,t) for r,t in pair]);c.commit()
  return {'thread':read(c,member,tid),'threads':listing(c,member)}

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*_): pass
 def json(self,code,obj):
  s=json.dumps(obj,ensure_ascii=False).encode()
  self.send_response(code)
  self.send_header('Content-Type','application/json; charset=utf-8')
  self.send_header('Cache-Control','no-store')
  self.send_header('Content-Length',str(len(s)))
  self.end_headers();self.wfile.write(s)
 def do_POST(self):
  try:
   if self.path!='/v1/app': raise Failure(404,'沒有這個入口。')
   member=who(self.headers.get('Authorization',''))
   throttle(member,'all',60,60)
   n=int(self.headers.get('Content-Length','0'))
   if not 1<=n<=LIMIT: raise Failure(400,'請求太大或空白。')
   p=json.loads(self.rfile.read(n))
   if not isinstance(p,dict): raise ValueError()
   self.json(200,execute(member,p))
  except Failure as e: self.json(e.status,{'error':e.message})
  except (ValueError,UnicodeError): self.json(400,{'error':'請求格式不正確。'})
  except Exception: self.json(500,{'error':'雲端執行失敗。'})

if __name__=='__main__':
 os.umask(0o077)
 configure(sys.argv[1]); ThreadingHTTPServer(('127.0.0.1',int(os.getenv('PORT','8017'))),Handler).serve_forever()
