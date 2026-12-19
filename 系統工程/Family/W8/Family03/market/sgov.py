"""SGOV fallback market closes and issuer distributions. Never use NAV as a close."""
import datetime as dt
import html, math, random, re, time

FT='https://markets.ft.com/data/equities/ajax/get-historical-prices'
NAVER='https://api.stock.naver.com/chart/foreign/item/SGOV.K/day'
ISSUER='https://www.blackrock.com/varnish-api/blk-one01-product-data/product-data/api/v1/get-fund-document?appType=PRODUCT_PAGE&appSubType=ISHARES&targetSite=us-ishares&locale=en_US&portfolioId=314116&component=fundDownload&userType=individual'
def get(url, **params):
    import requests
    for i in range(3):
        try:
            r=requests.get(url,params=params,timeout=18,headers={'User-Agent':'Mozilla/5.0 (compatible; Family03 price validation)'})
            r.raise_for_status()
            return r
        except requests.RequestException as err:
            if i==2 or (err.response is not None and err.response.status_code not in (408,429,500,502,503,504)):raise
            time.sleep(2**(i+1)+random.random())

def put(data,key,value):
    if key in data:raise ValueError('duplicate date '+key)
    data[key]=value

def date(s):
    return dt.datetime.strptime(s,'%b %d, %Y').date().isoformat()

def distributions(xml,start,end):
    if 'iShares 0-3 Month Treasury Bond ETF' not in xml:raise ValueError('wrong issuer file')
    def rows(tab):
        sheet=xml.split('ss:Name="'+tab+'"',1)[1].split('</ss:Worksheet>',1)[0]
        for row in re.findall(r'<ss:Row[^>]*>(.*?)</ss:Row>',sheet,re.S):
            yield re.findall(r'<ss:Data[^>]*>(.*?)</ss:Data>',row,re.S)
    hist=rows('Historical')
    if next(hist)[:3]!=['As Of','NAV per Share','Ex-Dividends']:raise ValueError('issuer columns')
    div=rows('Distributions')
    if next(div)[1:4]!=['Ex-Date','Payable Date','Total Distribution']:raise ValueError('issuer ex-date')
    payments={}
    for row in div:
        if len(row)<4:continue
        d=date(row[1])
        if start<=d<=end:put(payments,d,float(row[3]))
    result={}
    for row in hist:
        if len(row)<3:continue
        d=date(row[0])
        if start<=d<=end:
            amount=0. if row[2]=='--' else float(row[2])
            if not math.isfinite(amount) or amount<0 or abs(amount-payments.get(d,0))>1e-6:continue
            put(result,d,amount)
    return result

def collect(cut):
    end=dt.date.fromisoformat(cut)
    begin=end-dt.timedelta(days=89)
    f=get(FT,symbol='597886577',startDate=begin.strftime('%Y/%m/%d'),endDate=end.strftime('%Y/%m/%d')).json()['html']
    table=' '.join(re.sub('<[^>]*>',' ',html.unescape(f)).split())
    ft={}
    for d,c,v in re.findall(r'\b\w{3}, (\w{3} \d{2}, \d{4}) [\d.]+ [\d.]+ [\d.]+ ([\d.]+) ([\d,]+) ',table+' '):
        put(ft,date(d),[float(c),int(v.replace(',',''))])
    nav={}
    for row in get(NAVER,startDateTime=begin.strftime('%Y%m%d0000'),endDateTime=(end+dt.timedelta(days=1)).strftime('%Y%m%d0000')).json():
        d=dt.datetime.strptime(row['localDate'],'%Y%m%d').date().isoformat()
        if begin.isoformat()<=d<=cut and row['lowPrice']<=row['closePrice']<=row['highPrice']:
            put(nav,d,[row['closePrice'],row['accumulatedTradingVolume']])
    div=distributions(get(ISSUER).text,begin.isoformat(),cut)
    if not ft or not nav or not div:raise ValueError('empty SGOV fallback')
    return dict(listing='SGOV',currency='USD',zone='America/New_York',asof=cut,ft=ft,naver=nav,div=div)
