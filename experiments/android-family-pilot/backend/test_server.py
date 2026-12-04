import hashlib,json,os,pathlib,tempfile,unittest
from unittest.mock import patch
import server
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
  p=pathlib.Path(self.tmp.name)
  self.tokens={m:(m*40)[:45] for m in server.MEMBERS}
  cfg={'state_db':str(p/'db.sqlite'),'members':{m:{'token_sha256':hashlib.sha256(t.encode()).hexdigest()} for m,t in self.tokens.items()}}
  (p/'cfg').write_text(json.dumps(cfg));server.configure(p/'cfg')
 def exec(self,actor,op,**args):return server.execute(actor,dict(op=op,**args))
 def test_isolation_and_roundtrip(self):
  for member in server.MEMBERS:
   assert server.who('Bearer '+self.tokens[member])==member
   a=self.exec(member,'new')['thread']['id']
   b=self.exec(member,'new')['thread']['id']
   self.assertNotEqual(a,b)
   self.assertEqual(len(self.exec(member,'login',member=member)['threads']),2)
   for other in set(server.MEMBERS)-{member}:
    with self.assertRaises(server.Failure) as err: self.exec(other,'read',id=a)
    self.assertEqual(err.exception.status,404)
   with self.assertRaises(server.Failure) as err:self.exec(member,'login',member=next(x for x in server.MEMBERS if x!=member))
   self.assertEqual(err.exception.status,403)
 def test_menus_fail_closed(self):
  a=self.exec('Arthur','new')['thread']['id']
  for m in server.NAMES:
   with self.assertRaises(server.Failure) as err:self.exec('Arthur','menu',id=a,menu=m)
   self.assertEqual(err.exception.status,409)
  self.assertEqual(self.exec('Arthur','read',id=a)['thread']['messages'],[])
 def test_menu_data_never_in_chat_context(self):
  a=self.exec('Arthur','new')['thread']['id']
  with patch('server.formal',return_value='PRIVATE_TEST_LEDGER'):
   self.exec('Arthur','menu',id=a,menu='02')
  class Fake:
   def __enter__(self): return self
   def __exit__(self,*_): pass
   def read(self):return b'{"output":[{"type":"message","content":[{"type":"output_text","text":"API OK"}]}]}'
  def capture(req,timeout):
   self.assertEqual(req.full_url,'https://api.openai.com/v1/responses')
   p=json.loads(req.data)
   self.assertFalse(p['store'])
   self.assertNotIn('PRIVATE_TEST_LEDGER',str(p['input']))
   return Fake()
  with patch.dict(os.environ,{'OPENAI_API_KEY':'test-only','OPENAI_MODEL':'test'}),patch('server.urllib.request.urlopen',side_effect=capture):
   self.assertEqual(self.exec('Arthur','chat',id=a,text='你好')['thread']['messages'][-1]['text'],'API OK')
 def test_client_cannot_override(self):
  with self.assertRaises(server.Failure):self.exec('Arthur','new',member='Joseph')
  with self.assertRaises(server.Failure):server.who('Bearer '+'x'*44)
if __name__=='__main__':unittest.main()
