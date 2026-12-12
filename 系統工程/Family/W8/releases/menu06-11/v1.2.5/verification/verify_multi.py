import sys,json,sqlite3,tempfile
from pathlib import Path
six,four=map(Path,sys.argv[1:3])
sys.path[:0]=[str(six/'verification')]+[str(four/'系統工程/Family'/x) for x in ['W8','W5','W7']]
from verify06_11 import case_fixture,balance_proof,MEMBERS,load
from menu04_account_approval import latest_account_cash_rows
from cash_observation import clock,restore_buy_clocks
m=load(six/'runtime/core/系統工程/Family','cash_movements')
def t(h):return f'2026-12-03T{h-8:02}:00:00Z'
def one(i,name,alias,n,mode='normal'):
 client=f'fam_{i:032x}'
 with tempfile.TemporaryDirectory() as tmp:
  path=Path(tmp)/'fixture.db'
  case_fixture(path,client,alias)
  db=sqlite3.connect(path)
  scope=(client,'K','TWD')
  m._append_cash(db,scope,'opening',t(8),t(8),'open',(10000000,0,0,0),'opening')
  refs=[f'w{j}' for j in range(n)]
  def write(rec):return m.store_cash_movement(db,client,rec)
  ids=[]
  for j,ref in enumerate(refs):
   r=dict(direction='WITHDRAWAL',amount='10000',account_key='K',currency='TWD',source_reference=ref,as_of_utc=t(9+j),evaluation_at_utc=t(9+j))
   ids.append(write(r)['movement_id'])
  proof=dict(balance_proof(ref,str(100000-n*10000)),as_of_utc=t(15),includes_movement_references=refs[:-1])
  if mode=='account':proof.update(account_key='OTHER-K')
  if mode=='currency':proof.update(currency='USD')
  if mode=='client':proof.update(client_id='wrong')
  if mode=='early':proof.update(as_of_utc=t(10))
  if mode=='omit':proof.update(includes_movement_references=refs[1:-1])
  if mode=='rollback':db.execute("CREATE TRIGGER fail BEFORE UPDATE ON family_cash_movement WHEN OLD.source_reference='w1' BEGIN SELECT RAISE(ABORT,'test'); END")
  r.update(verified_post_balance=proof,evaluation_at_utc=t(16))
  def counts():
   return [db.execute('select count(*) from family_cash_movement').fetchone()[0],db.execute("select count(*) from cash_balance_snapshot where data_state='VERIFIED' and source_reference!='open'").fetchone()[0]]
  a=write(r);before=counts();b=write(dict(r,evaluation_at_utc=t(17)));assert counts()==before
  db.commit();db.close();db=sqlite3.connect(path);db.row_factory=sqlite3.Row
  rows=[dict(x) for x in db.execute('select s.*,v.available_minor,v.available_state from cash_balance_snapshot s join cash_available_view v using(cash_snapshot_id)')]
  restore_buy_clocks(db,rows)
  def val(h):
   latest=latest_account_cash_rows(rows,dict(client_id=client,account='K',currency='TWD'),clock(t(h)))
   return [x['available_minor']//100 for x in latest if x['available_state']=='VERIFIED']
  amounts=[val(h) for h in (8,14,15,16,17)]
  receipts=[list(x) for x in db.execute('SELECT movement_id,balance_state,cash_snapshot_id FROM family_cash_movement ORDER BY source_reference')]
  assert [x[0] for x in receipts]==ids
  if len(sys.argv)>3:
   ok=mode=='normal'
   assert amounts==[[100000],[],[]]+([[100000-n*10000]] if ok else [[]])*2,(mode,amounts,a)
   assert before==[n,int(ok or mode=='omit')]
   assert sum(x[1]=='ALREADY_REFLECTED' for x in receipts)==(n if ok else n-1 if mode=='omit' else 0)
   if ok:assert len(set(x[2] for x in receipts))==1 and a['cash_snapshot_id']==b['cash_snapshot_id']
  print(json.dumps(dict(member=name,n=n,mode=mode,cutoffUTC=[t(h) for h in (8,14,15,16,17)],cash04=amounts,counts=before,receipts=receipts,first=a,replay=b)))
  db.close()
for i,(name,alias) in enumerate(MEMBERS,1):
 for n in (3,4,5):one(i,name,alias,n)
 if len(sys.argv)>3:
  for mode in ('account','currency','client','early','omit','rollback'):one(i,name,alias,5,mode)
