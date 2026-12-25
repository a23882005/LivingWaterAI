"""Build the Jan-specific modules from verified Family releases in an isolated staging directory."""
import ast,base64,hashlib,lzma,json,re,runpy,shutil,sys,zipfile
from pathlib import Path as P
def digest(b):return hashlib.sha256(b).hexdigest()
def member(t):
    return re.sub(r'\bAR\b','JA',t.replace('Arthur','Jan').replace('arthur','jan').replace('ARTHUR','JAN'))
def standard(t):
    return re.sub(r'\bLI\b','JA',t.replace('Lilian','Jan').replace('lilian','jan'))
def put(p,s):
    p=P(p);p.parent.mkdir(parents=True,exist_ok=True)
    if p.suffix=='.py':compile(s,str(p),'exec')
    p.write_text(s)
def tree(src,dst):
    for p in P(src).rglob('*'):
        if not p.is_file() or any(x in ('__pycache__','tests','probes','fixtures','.git') for x in p.parts):continue
        if p.suffix not in ('.py','.json','.csv','.mjs','.js','.html','.sql','.yaml','.txt','.md','.toml'):continue
        d=P(dst)/p.relative_to(src)
        if p.suffix=='.py':put(d,standard(p.read_text()))
        else:d.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,d)
def build():
    for n in ('01','4','6','10','12','13','14'):
        with zipfile.ZipFile(n+'.zip') as z:assert z.testzip() is None
    put('jan/family_conversation_lease.py',P('lease.py').read_text().replace('{"Arthur", "Joseph", "MOU", "Lilian"}','{"Jan"}').replace('household != "Arthur"','household != "Jan"'))
    put('jan/family_menu02.py',standard(P('02.py').read_text()).replace('    snapshot = _project_positions(snapshot)','    if not screen.strip(): screen = "Jan 尚未登記持倉與現金。請選 01｜已有持倉登記。"\n    snapshot = _project_positions(snapshot)'))
    for name,src in [('jan_menu_entry.py','arthur_menu_entry.py'),('jan_menu05_entry.py','05.py')]:
        t=member(P(src).read_text()).replace('安排新增投資資金','投資資金進出').replace('請問是臺灣券商還是美國券商？這次想增加多少資金？','請問是國內交割銀行或海外證券帳戶？')
        t=t[:t.index('class RuntimeKit:')]+'''class RuntimeKit:
    def __init__(self,package):
        self.package=Path(package)
    def __call__(self,number):
        sub={1:"01",4:"04/系統工程/Family",5:"05",6:"06",10:"10",11:"06",13:"13",14:"14"}.get(int(number),"12")
        return self.package/sub

'''+t[t.index('def load_file('):]
        put('jan/'+name,t)
    a=runpy.run_path('03.py');assets=a['ASSETS'].copy()
    rt=ast.literal_eval(a['asset']('runtime'))
    for n,(h,s) in rt.items():
        assert digest(s.encode())==h
        s=standard(s);rt[n]=(digest(s.encode()),s)
    for k,t in [('runtime',repr(rt)),('engine',member(a['asset']('engine')))]:
        assets[k]=base64.b85encode(lzma.compress(t.encode())).decode()
    put('jan/family03_jan_v6161.py',member(P('03.py').read_text().split('ASSETS=')[0])+'ASSETS='+repr(assets)+'\n')
    put('jan/on_demand_public.py',P('08.py').read_text())
    tree('F','jan/12')
    for n in ['01','06','10','05']:tree('F','jan/'+n)
    sys.path.insert(0,str(P("m1").resolve()))
    runpy.run_path('m1/apply_menu01.py')['install'](P('jan/01'))
    for n in ['6','10']:tree('m'+n+'/runtime/core/系統工程/Family','jan/'+n.zfill(2))
    tree('m4/系統工程','jan/04/系統工程')
    put('jan/04/menu04_release.py',standard(P('m4/menu04_release.py').read_text()))
    tree('five','jan/05/W8')
    tree('standalone13/系統工程/Family','jan/13')
    tree('m14/standalone14/系統工程/Family','jan/14')
if __name__=='__main__':build()

root=P("jan")
for p in root.rglob('report_archive.py'):
 put(p,re.sub("CLIENT_ID = 'fam_[a-f0-9]{32}'","CLIENT_ID = None",p.read_text()))
for p in root.rglob('member_project_price_map.py'):
 t=p.read_text()
 for k in ['SOURCE','VERSION_HASH','MEMBER']:t=re.sub('^'+k+' = .*',k+' = "__UNCONFIGURED_JAN__"',t,flags=re.M)
 t=t.replace("if (row.get('symbol') == '0050'", "if (MEMBER.startswith('fam_') and row.get('symbol') == '0050'")
 put(p,t)
for p in root.rglob('family_conversation_lease.py'):
 if p.parent!=root:shutil.copyfile(root/'family_conversation_lease.py',p)
for p in root.rglob('jan_menu*entry.py'):
 t=p.read_text().replace('("📑", "查看上次我的配置報告")','("📑", "查看上次我的配置報告")')
 put(p,t)
def files():
 for p in sorted(root.rglob('*')):
  if not p.is_file() or p.suffix not in ('.py','.json','.mjs','.js','.csv','.html','.sql','.yaml','.txt','.toml'):continue
  if p.name.startswith(('test_','joseph_login','account_login','Checkpoint','B03_ACCESS','B05_SOURCE','V70_macro_latest','V70-3-27','jan_project_bindings','family03_jan_')):continue
  if re.search(rb'fam_[0-9a-f]{32}',p.read_bytes()):raise ValueError(p)
  yield p
with zipfile.ZipFile('Jan_Family_Runtime_v1.0.0.zip','w',zipfile.ZIP_DEFLATED) as z:
 rows=[]
 for p in files():
  rel=p.relative_to(root).as_posix()
  z.writestr(rel,p.read_bytes());rows.append(digest(p.read_bytes())+'  '+rel)
 z.writestr('SHA256SUMS.txt','\n'.join(rows)+'\n')
print(len(rows))
