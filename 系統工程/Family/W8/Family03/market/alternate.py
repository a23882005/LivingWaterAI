"""Public observations independent of Yahoo. No private data."""
import datetime as dt, time, random, re
from sgov import get

def num(x):
    return float(str(x).replace(',','').strip())

def taiwan(s,cut):
    code,market=s.split('.')
    start=dt.date.fromisoformat(cut)-dt.timedelta(days=15)
    fm=get('https://api.finmindtrade.com/api/v4/data',dataset='TaiwanStockPrice',data_id=code,start_date=start.isoformat(),end_date=cut).json()
    rows={}
    for r in fm['data']:
        if r['stock_id']==code and start.isoformat()<=r['date']<=cut and r['Trading_Volume']>0:
            if r['date'] in rows:raise ValueError('duplicate')
            rows[r['date']]=[num(r['close']),num(r['spread'])]
    if not rows:raise ValueError('FinMind unavailable')
    days={}
    for m in sorted({d[:7] for d in rows}):
        time.sleep(.6+random.random())
        if market=='TW':
            a=get('https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY',date=m.replace('-','')+'01',stockNo=code,response='json').json()
            title=a['title']
        else:
            a=get('https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock',date=m.replace('-','/')+'/01',code=code,response='json').json()['tables'][0]
            title=a['subtitle']
        if code not in title:raise ValueError('listing')
        for row in a['data']:
            d=str(int(row[0][:3])+1911)+row[0][3:].replace('/','-')
            if d not in rows:continue
            try:
                if num(row[1])<=0:continue
                c=num(row[6])
                try:delta=num(row[7])
                except ValueError:delta=None
                if d in days:raise RuntimeError('duplicate')
                days[d]=[c,delta,*rows[d]]
            except ValueError:continue
    if not days:raise ValueError('no matched dates')
    return days

def fx(cut):
    import html
    page=get('https://www.taifex.com.tw/cht/3/dailyFXRate').content.decode('utf8')
    if '美元／新台幣' not in page:raise ValueError('FX columns')
    rows={}
    for tr in re.findall(r'<tr\b.*?</tr>',page,re.S|re.I):
        line=' '.join(html.unescape(re.sub('<[^>]*>',' ',tr)).split())
        m=re.match(r'(\d{4}/\d\d/\d\d)\s+([\d.]+)\s',line)
        if m and m[1].replace('/','-')<=cut:rows[m[1].replace('/','-')]=float(m[2])
    if not rows:raise ValueError('FX unavailable')
    return rows

def collect(symbols,cut):
    data={'asof':cut,'rows':{},'errors':{}}
    for s in symbols:
        if s.endswith(('.TW','.TWO')) or s=='TWD=X':
            try:data['rows'][s]=fx(cut) if s=='TWD=X' else taiwan(s,cut)
            except Exception as e:data['errors'][s]=str(e)[:120]
            time.sleep(1+random.random())
    return data
