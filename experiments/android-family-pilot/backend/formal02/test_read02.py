from pathlib import Path
import hashlib,json,sqlite3,tempfile,unittest
from family_menu02 import TABLES
from read02 import run

class Read02(unittest.TestCase):
 def test_four_member_bindings(self):
  for i,(acct,member,alias) in enumerate([('AR','Arthur','Arthur'),('JO','Joseph','Joseph'),('MOU','MOU','mou'),('LI','Lilian','Lilian')],1):
   with tempfile.TemporaryDirectory() as d:
    root=Path(d); p=root/'snapshot.sqlite'; fid='fixture'+str(i); cid=f'fam_{i:032x}'
    with sqlite3.connect(p) as db:
     db.execute('CREATE TABLE family_member_identity(client_id,family_alias)')
     db.execute('INSERT INTO family_member_identity VALUES (?,?)',(cid,alias))
     for table in TABLES:
      add=',account_key,instrument_key,as_of_utc,quantity_decimal' if table=='portfolio_position' else ',instrument_key,ticker' if table=='portfolio_instrument' else ''
      db.execute('CREATE TABLE '+table+'(client_id'+add+')')
     db.execute('INSERT INTO portfolio_position VALUES (?,?,?,?,?)',(cid,'test-account','xyz','2026-01-01','5'))
     db.execute('INSERT INTO portfolio_position VALUES (?,?,?,?,?)',(cid,'test-account','xyz','2025-01-01','3'))
     db.execute('INSERT INTO portfolio_instrument VALUES (?,?,?)',(cid,'xyz','TEST-TICKER'))
    digest=hashlib.sha256(p.read_bytes()).hexdigest()
    conf={'member':member,'account':acct,'client_id':cid,'official_drive_file_id':fid,'trusted_snapshot_dir':d}
    request={'member':member,'menu':'02','thread_id':'test-thread'}
    (root/'source.json').write_text(json.dumps(dict(downloaded_file_id=fid,snapshot_filename=p.name,sha256=digest)))
    self.assertIn('TEST-TICKER：5',run(conf,request)['text'])
    with self.assertRaises(PermissionError): run(conf,{**request,'member':'different'})
    (root/'source.json').write_text(json.dumps(dict(downloaded_file_id='foreign',snapshot_filename=p.name,sha256=digest)))
    with self.assertRaises(PermissionError): run(conf,request)
    self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),digest)
if __name__=='__main__':unittest.main()
