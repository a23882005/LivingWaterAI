"""03 v6.12 | yearly comparison view 1.1. No account, price or workbook access."""
import re
VERSION='03-Chart-1.1'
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

def render(page,plans=None):
    """Inline math is rendered by the chat, without a linked image or widget."""
    year,rows=data(page,plans)
    if not rows:return '本年尚無可比較區間'
    scale=max((abs(float(v)) for _,vs,_,_ in rows if vs for v in vs),default=1) or 1
    blocks=[f'**{year} 年七案比較**  \n上藍為含息總報酬，下紅為最大回撤。條長按幅度。']
    for label,values,part,reason in rows:
        lines=['**'+label+('（部分涵蓋試算）' if part else '')+'**']
        if not values:lines.append(reason+'，見下方說明')
        else:
            for v,color in zip(values,(BLUE,RED)):
                length=9*abs(float(v))/scale
                lines.append(rf'\(\color{{{color}}}\rule{{{length:.4f}em}}{{0.65em}}\) **{v}%**')
        blocks.append('  \n'.join(lines))
    return '\n\n'.join(blocks)
