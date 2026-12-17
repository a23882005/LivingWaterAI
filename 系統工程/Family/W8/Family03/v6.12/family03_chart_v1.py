"""03 v6.12 | yearly comparison view 1.0. No account, price or workbook access."""
from functools import lru_cache
import re
from PIL import Image, ImageDraw, ImageFont
VERSION='03-Chart-1.0'
BLUE, RED = '#236CC7', '#D13F45'
ORDER=('原正式目標','方案一','方案二','方案三','QQQ','VT','VOO')

def data(page,plans=None):
    year=re.fullmatch(r'七案比較 · (\d{4})',page['title'])
    if not year:raise ValueError('請傳入 03 年度七案頁')
    if '本年尚無可比較區間' in page['text']:return year[1],[]
    rows=[]
    for i,name in enumerate(ORDER):
        line=page['text'][i+3]
        if not line.startswith(name+'｜'):raise ValueError('七案順序待核')
        label=name
        if plans and 1<=i<=3 and plans[i-1]:
            w=[(k,v) for group in plans[i-1]['layers'].values() for k,v in group.items() if v]
            if len(w)==1 and w[0][1]==100 and len(w[0][0])<=7:label=w[0][0]
        match=re.search(r'｜([+-]?\d+\.\d+)%｜([+-]?\d+\.\d+)%(?:｜部分涵蓋試算)?$',line)
        rows.append((label,match.groups() if match else None,'部分涵蓋試算' in line,'無可比較結果' if '無可比較結果' in line else '待核'))
    return year[1],rows

@lru_cache(None)
def font(size):
    for f in ('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc','/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc','NotoSansCJK-Bold.ttc','/System/Library/Fonts/PingFang.ttc','msjhbd.ttc','/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'):
        try:return ImageFont.truetype(f,size,index=3 if 'CJK' in f else 0)
        except OSError:pass
    raise OSError('需中文字型，請改用原生雙條圖')

def render(page,plans=None):
    year,rows=data(page,plans)
    partial=any(r[2] for r in rows)
    height=190+len(rows)*137+(66 if partial else 0) if rows else 266
    im=Image.new('RGB',(1020,height),'white')
    d=ImageDraw.Draw(im)
    ink='#121D30'
    def txt(x,y,text,size,anchor='lm',color=ink,width=960):
        while d.textlength(text,font=font(size))>width and size>17:size-=1
        d.text((x,y),text,font=font(size),fill=color,anchor=anchor)
    txt(32,55,year+' 年  七案比較',51)
    if not rows:
        txt(32,170,'本年尚無可比較區間',44)
        return im
    for x,col,name in [(34,BLUE,'含息總報酬'),(415,RED,'最大回撤')]:
        d.rounded_rectangle((x,114,x+48,141),8,col)
        txt(x+65,124,name,38)
    txt(985,124,'條長按幅度',31,'rm','#475569')
    scale=max([abs(float(v)) for _,vs,_,_ in rows if vs for v in vs] or [1]) or 1
    for i,(label,values,part,missing) in enumerate(rows):
        y=172+i*137
        d.line((32,y,988,y),fill='#DCE3EC',width=2)
        txt(32,y+66,label+('＊' if part else ''),41,width=222)
        if not values:
            txt(275,y+66,missing+'，見下方說明',35,color='#475569')
            continue
        for j,(v,col) in enumerate(zip(values,(BLUE,RED))):
            cy=y+39+j*58
            d.rounded_rectangle((274,cy-16,755,cy+16),9,'#EEF2F7')
            length=round(481*abs(float(v))/scale)
            if length:d.rounded_rectangle((274,cy-16,274+length,cy+16),min(9,length//2),col)
            txt(988,cy-2,v+'%',42,'rm',ink,216)
    if partial:txt(32,height-44,'＊部分涵蓋試算，詳見下方說明',33,color='#475569')
    return im
