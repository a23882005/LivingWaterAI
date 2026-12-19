"""Rebuild 03-20261219.1 in a private directory, no Drive writes.
Inputs: y.zip = previous annual archive, ex/ = extracted market-history
from LivingWaterAI Actions run 50436055108, vwra.json = independently
verified London USD VWRA daily bar (contract, date, currency, close).
Output: rebuilt.zip. Keep the historical cutoff fixed for reproducibility.
"""
from hashlib import sha256
from pathlib import Path
if sha256(Path('y.zip').read_bytes()).hexdigest()!='88aa4d142e0448595f71c9eb748dc5f699ae7f0dfdd5c17d7b30b0822944900b':
 raise ValueError("Unexpected base version")
import json
bar=json.loads(Path('vwra.json').read_text())
assert (bar['contract'],bar['currency'],bar['date'])==(375855577,'USD','2025-10-24')
assert 0<bar['low']<=bar['close']<=bar['high'] and bar['volume']>0
import csv,json,zipfile,math,os
from pathlib import Path
def get(p):return json.loads(Path('ex/'+p).read_text())
def bars(p):return {x['Date'][:10]:x for x in csv.DictReader(open('ex/'+p+'.csv'))}
by='2026-12-17'
audit=dict(release='03-20261219.1',cutoff=by,actions=50436055108,repairs=[],extensions={})
def repair(n,r):
 k=n[:-5];sym=k.split('.')[0]
 q=dict(r['rows'])
 if k in ('2454.TW','00679B.TWO','00719B.TWO','VWRA.L'):
  b=bars(k)
  if k=='VWRA.L':
   assert '2025-10-24' not in q and abs(q['2025-10-23']-166.02)<.001
   assert all(float(x['Dividends'])==0 and float(x['Stock Splits'])==0 for x in b.values() if x['Close'])
   q['2025-10-24']=bar['close']
   audit['repairs'].append([k,'2025-10-24','IBKR LSEETF USD 375855577 RTH, accumulating',bar['close']])
  else:
   for d,prev,nxt in [('2021-04-06','2021-04-01','2021-04-07')]+([('2025-08-01','2025-07-31','2025-08-04')] if sym=='2454' else []):
    file=sym+'-'+d[:7].replace('-','')
    raw=get(file+'-0.txt')
    table=raw if sym=='2454' else raw['tables'][0]
    assert sym in str(table)
    t={str(int(x[0][:3])+1911)+x[0][3:].replace('/','-'):float(x[6].replace(',','')) for x in table['data']}
    fm={x['date']:x['close'] for x in get(file+'-1.txt')['data'] if x['stock_id']==sym}
    assert fm[d]==t[d] and d not in q
    f,g=[q[u]/float(b[u]['Close']) for u in (prev,nxt)]
    assert abs(f/g-1)<1e-6 and abs(t[nxt]-float(b[nxt]['Close']))<.001
    q[d]=t[d]*g
    audit['repairs'].append([k,d,'TWSE' if sym=='2454' else 'TPEx','FinMind',t[d],g,q[d]])
  q={d:v for d,v in q.items() if d<=by}
  q[by]=float(b[by]['Adj Close'])
 else:
  b=bars(k+'.tail')
  factors=[q[d]/float(x[r['field']]) for d,x in sorted(b.items()) if d in q and x[r['field']]]
  assert len(factors)>=10 and max(factors)/min(factors)<1.00001
  q[by]=float(b[by][r['field']])*factors[-1]
  audit['extensions'][k]=[by,factors[-1]]
 assert all(math.isfinite(v) and v>0 for v in q.values())
 r['rows']=sorted(q.items())
 r['supplemental_sources']=[x for x in audit['repairs'] if x[0]==k]
 return json.dumps(r).encode()
with zipfile.ZipFile('y.zip') as z,zipfile.ZipFile('rebuilt.zip','x',zipfile.ZIP_DEFLATED) as w:
 for n in z.namelist():
  data=z.read(n)
  if n.endswith('.json') and 'rows' in (r:=json.loads(data)):data=repair(n,r)
  w.writestr(n,data)
 for n in ['00679B.TWO.json','00719B.TWO.json']:w.writestr(n,repair(n,get(n)))
 w.writestr('03-market-provenance.json',json.dumps(audit))
print(audit['repairs'])
