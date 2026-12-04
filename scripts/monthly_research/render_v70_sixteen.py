"""Render the 16 V70 images from explicit, independently checked source files."""
from argparse import ArgumentParser
import csv, math
from datetime import date
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt, dates as md
from matplotlib.font_manager import fontManager
from matplotlib.ticker import MaxNLocator
from fontTools.ttLib import TTCollection
from tempfile import gettempdir
from scripts.monthly_research.v70_spy_forward_close import forward_closes

p=ArgumentParser()
for flag in ('monthly','quarterly','font','out'):
 p.add_argument('--'+flag,type=Path,required=True)
p.add_argument('--closes',type=Path)
p.add_argument('--education',action='store_true',help='Public educational aggregate charts; no SPY overlay or price input')
p.add_argument('--as-of',type=date.fromisoformat,required=True)
args=p.parse_args()
if args.education == bool(args.closes):
 p.error('Pass --closes for Engineering, or --education without a price file')
def read(path):
 with path.open(encoding='utf-8-sig',newline='') as f:
  return list(csv.DictReader(f))
def numeric(value):
 try:return float(value)
 except (ValueError,TypeError):return math.nan
m=read(args.monthly);q=read(args.quarterly)
mx=[date.fromisoformat(r['snapshot_date']) for r in m]
qx=[date.fromisoformat(r['季度觀察交易日']) for r in q]
def serial(d):return 12*d.year+d.month
assert len(mx)>=82 and len(qx)>=28
assert all(serial(b)-serial(a)==1 for a,b in zip(mx,mx[1:]))
assert all(serial(b)-serial(a)==3 for a,b in zip(qx,qx[1:]))
assert max(mx[-1],qx[-1])<=args.as_of
if not args.education:
 closes={}
 for row in read(args.closes):
  day=date.fromisoformat(row['date']);value=float(row['close'])
  if not math.isfinite(value) or value<=0 or day in closes:
   raise ValueError('Invalid or duplicate licensed closing quote')
  if day<=args.as_of:closes[day]=value
 spot=forward_closes(q, closes, args.as_of)
 last=max(i for i,v in enumerate(spot) if math.isfinite(v))
font=args.font
if font.suffix.lower()=='.ttc':
 fontpath=args.out.parent/'noto-v70-tc.otf'
 fontpath.parent.mkdir(parents=True,exist_ok=True)
 next(f for f in TTCollection(font).fonts if f['name'].getDebugName(1)=='Noto Sans CJK TC').save(fontpath)
 font=fontpath
fontManager.addfont(font)
plt.rcParams.update({'font.family':'Noto Sans CJK TC','axes.unicode_minus':False})
styles=[('高盛','#315faa','--','s'),('摩根大通','#111318','-.','D'),('摩根士丹利','#9b7208',':','^'),('美國銀行','#8438bf','--','v'),('瑞銀','#378544','-.','P')]
from matplotlib.ticker import StrMethodFormatter
from PIL import Image
import json
out=args.out
out.mkdir(parents=True,exist_ok=True)
if any(out.iterdir()): raise ValueError('Output directory must be empty')
PAL={'MSAFE':'#087a8a','高盛':'#315faa','摩根大通':'#111318','摩根士丹利':'#9b7208','美國銀行':'#8438bf','瑞銀':'#378544','SPY':'#c81e32'}
assert len(set(PAL.values()))==7
styles={n:(ls,mark) for n,_,ls,mark in styles}
ref='SPY'
manifest=[]
def advance(dataset,key):return [numeric(row[key]) for row in dataset]
def save(no, label, series, leftlabel, midlabel=None, diff=False, short=None):
    overlay=midlabel is not None
    main=series[0][0]
    f,a=plt.subplots(figsize=(15.8,9.0) if overlay else (13.5,7.1))
    f.patch.set_facecolor('#f8fafc')
    f.subplots_adjust(left=.10,right=.775 if overlay else .875,bottom=.205,top=.67 if overlay else .76)
    m_ax=a.twinx() if overlay else None
    b=None if args.education else a.twinx()
    if overlay and b is not None:b.spines['right'].set_position(('axes',1.14))
    for axis in [a]+([b] if b is not None else [])+([m_ax] if overlay else []):
        axis.spines['top'].set_visible(False)
        axis.set_xlim(min(mx[0],qx[0]),max(mx[-1],qx[-1]))
    for axis,lab,col in [(a,leftlabel,PAL[main])]+([(b,'SPY 實際收盤（美元）',PAL[ref])] if b is not None else [])+([(m_ax,midlabel,'#4b5563')] if overlay else []):
       side='left' if axis is a else 'right'
       axis.spines[side].set_color(col)
       axis.tick_params(axis='y',colors=col,labelsize=11)
       axis.set_ylabel(lab,fontsize=13,color=col,rotation=90 if side=='left' else 270,labelpad=10 if side=='left' else 23)
    a.xaxis.set_major_locator(md.YearLocator())
    a.xaxis.set_major_formatter(md.DateFormatter('%Y/%m'));a.tick_params(axis='x',labelsize=11)
    a.grid(axis='y',alpha=.20);a.set_axisbelow(True)
    if b is not None:
     b.yaxis.set_major_formatter(StrMethodFormatter('{x:,.0f}'))
     b.set_ylim(min(v for v in spot if math.isfinite(v))*.9,max(v for v in spot if math.isfinite(v))*1.12)
    if main=='MSAFE' and not diff:a.set_ylim(0,100)
    elif diff or not main=='MSAFE':a.axhline(0,color='#64748b',lw=.85,ls=':')
    if diff and not overlay:
       radius=max(1.0,1.08*max((abs(v) for v in series[0][2] if math.isfinite(v)), default=0.0))
       a.set_ylim(-radius,radius)
       a.yaxis.set_major_locator(MaxNLocator(nbins=6,symmetric=True))
    if overlay:
       if diff:
          for ax,vals in [(a,series[0][2]),(m_ax,[v for _,_,y in series[1:] for v in y])]:
             lim=max(1.0,max((abs(v) for v in vals if math.isfinite(v)),default=0.0)*1.08)
             ax.set_ylim(-lim,lim)
             ax.yaxis.set_major_locator(MaxNLocator(nbins=6,symmetric=True))
       else:m_ax.axhline(0,color='#64748b',lw=.85,ls=':')
    a.set_zorder(10);a.patch.set_visible(False)
    handles=[]
    for j,(n,x,y) in enumerate(series):
        ax=a if j==0 else m_ax
        ls,mark=styles.get(n,('-','o')) if overlay else ('-','o')
        line,=ax.plot(x,y,label=(n+'（季）') if overlay else label,color=PAL[n],lw=2.35 if j==0 else 1.75,ls=ls,marker=mark,markersize=3.2 if len(x)==82 else 4)
        assert line.get_color()==PAL[n];handles.append(line)
    if b is not None:
     line,=b.plot(qx,spot,label='SPY｜三個月之後的實際收盤價',color=PAL[ref],lw=2.2,marker='D',markersize=3.6)
     handles.append(line)
     b.annotate('SPY 三個月之後的實際收盤價',xy=(qx[last],spot[last]),
                xytext=(.965,.985),textcoords='axes fraction',ha='right',va='bottom',
                color=PAL[ref],fontsize=12,fontweight='bold',
                bbox={'facecolor':'#f8fafc','edgecolor':'none','pad':1.7})
     assert sum(h.get_color()==PAL[ref] for h in handles)==1
     assert len(line.get_ydata())==len(qx) and sum(map(math.isfinite,line.get_ydata()))>=1
    else:
        assert all(h.get_color()!=PAL[ref] for h in handles)
    if overlay:
       for yy,title,col in zip((.936,.868),label.split('\n'),(PAL['MSAFE'],'#142139')):
          f.text(.10,yy,title,fontsize=29,fontweight='bold',color=col,va='top')
       if not args.education: f.text(.10,.779,'MSAFE 與五家機構均採原季度資料計算季變化。' if no==16 else 'MSAFE 與五家機構均保留原季度觀察日期。',fontsize=12,color='#46536c')
    else:
       f.text(.10,.921,label,fontsize=27,fontweight='bold',color='#142139')
       if not args.education: f.text(.10,.858,short,fontsize=13,color='#46536c')
    f.legend(handles,[h.get_label() for h in handles],loc='upper left',bbox_to_anchor=(.094,.759 if overlay else .831),ncol=4 if overlay else 2,fontsize=11,frameon=False)
    if args.education and no >= 5:
     names='、'.join(styles) if overlay else main
     f.text(.10,.108,'機構數值來源：'+names+'（展望資料，本專案彙整）',fontsize=12,color='#41566f')
    if b is not None:
     f.text(.10,.116,'紅線的點數畫在原季度觀察日，對應該日三個月之後的實際收盤；最右邊紅色刻度是指美元。',fontsize=11,color='#4a5568')
     f.text(.10,.076,'研究預覽｜未滿三個月或來源缺值不補；紅線是 SPY 收盤價，不是報酬率。',fontsize=10.5,color='#80502d')
    f.canvas.draw();renderer=f.canvas.get_renderer()
    for t in f.texts:
       bb=t.get_window_extent(renderer)
       assert 0<=bb.x0 and bb.x1<=f.bbox.width and 0<=bb.y0 and bb.y1<=f.bbox.height,(no,t.get_text(),bb)
    fn=out/f'chart-{no:02d}.png'
    f.savefig(fn,dpi=190,facecolor=f.get_facecolor())
    plt.close(f)
    with Image.open(fn) as im:im.verify()
    manifest.append([fn.name,fn.stat().st_size,label.replace('\n','／')])
for i,diff in enumerate((False,True),1):
 label='MSAFE｜'+('月變化' if diff else '月線')
 y=advance(m,'slope_points_per_month' if diff else 'health_score_neutral5_candidate')
 assert sum(map(math.isfinite,y))==(len(m)-1 if diff else len(m))
 save(i,label,[('MSAFE',mx,y)],'體質分月變化（分數點／月）' if diff else '體質分（0–100）',diff=diff,short=f'{mx[0]:%Y/%m} 至 {mx[-1]:%Y/%m}｜'+(f'{len(mx)-1} 筆月變化；首月沒有前月資料。' if diff else (f'{len(mx)} 個月歷史回建分數。' if args.education else f'{len(mx)} 個月體質分。')))
for i,diff in enumerate((False,True),3):
 label='MSAFE｜'+('季變化' if diff else '季線')
 y=advance(q,'Macro-SaFe季度微分_分數點每季' if diff else 'Macro-SaFe原始體質分_0至100')
 assert sum(map(math.isfinite,y))==(len(q)-1 if diff else len(q))
 save(i,label,[('MSAFE',qx,y)],'體質分季變化（分數點／季）' if diff else '體質分（0–100）',diff=diff,short='原季度資料｜'+(f'{len(qx)-1} 筆季變化，不以月線替代。' if diff else f'{len(qx)} 個季度體質分，不以月線替代。'))
for n in styles:
 for diff in (False,True):
    col=n+('_季度微分_百分點每季' if diff else '_原始隱含報酬_pct')
    save(len(manifest)+1,n+'｜'+('季變化' if diff else '季線'),[(n,qx,advance(q,col))],'隱含報酬季變化（百分點／季）' if diff else '目標隱含報酬（%）',diff=diff,short='沿用原季度展望。缺值留白，不拆成月。')
for no,diff in [(15,False),(16,True)]:
 msafe_changes=advance(q,'Macro-SaFe季度微分_分數點每季')
 data=[('MSAFE',qx,msafe_changes)] if diff else [('MSAFE',qx,advance(q,'Macro-SaFe原始體質分_0至100'))]
 if diff:
    assert not math.isfinite(msafe_changes[0]) and sum(map(math.isfinite,msafe_changes)) == len(qx)-1
 for n in styles:
    data.append((n,qx,advance(q,n+('_季度微分_百分點每季' if diff else '_原始隱含報酬_pct'))))
 save(no,'MSAFE季變化\n五家機構季變化' if diff else 'MSAFE季線\n五家機構季線',data,'MSAFE 季變化（分數點／季）' if diff else 'MSAFE 體質分（0–100）','五家機構季變化（百分點／季）' if diff else '五家機構目標隱含報酬（%）',diff=diff)
assert [int(f[6:8]) for f,_,_ in manifest]==list(range(1,17))
(out/'manifest.json').write_text(json.dumps({'charts':[{'name':n,'title':t,'sha256':sha256((out/n).read_bytes()).hexdigest()} for n,_,t in manifest]},ensure_ascii=False))
print(json.dumps(manifest,ensure_ascii=False))
