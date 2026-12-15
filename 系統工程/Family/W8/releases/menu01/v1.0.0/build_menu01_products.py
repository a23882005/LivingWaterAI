"""Build a listing index from the verified formal B workbook, never from security names."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from openpyxl import load_workbook

EQUITY = {'個股','股票ETF','全球股票ETF','美國大型股ETF','NASDAQ-100股票ETF','產業/醫藥股票ETF',
          '愛爾蘭UCITS全球股票ETF','國防主題UCITS ETF','全球價值股票ETF（主動基金組合）'}
BONDS = {'債券ETF','超短期美國公債ETF','短期投資級公司債ETF','全球投資級債券ETF'}
VENUES = {'TAIWAN STOCK EXCHANGE':'TWSE','TAIPEI EXCHANGE':'TPEX','LONDON STOCK EXCHANGE':'LSE'}


def listings(market, currency, ticker):
    for segment in market.split('/'):
        segment = segment.strip().upper()
        quote = re.fullmatch(r'([^（]+)（([A-Z]{3}):\s*([A-Z0-9.\-]+)）',segment)
        if quote:
            venue, denomination, listed_ticker = quote.groups()
            if listed_ticker == ticker:
                yield VENUES.get(venue,venue), denomination
        elif segment in {'TWSE','NASDAQ','NYSE','NYSE ARCA','CBOE BZX','LSE',*VENUES}:
            yield VENUES.get(segment, segment),currency


def build(book, expected, destination):
    fingerprint = sha256(book.read_bytes()).hexdigest()
    if fingerprint != expected:
        raise ValueError('Unverified formal benchmark')
    sheet = load_workbook(book,read_only=True,data_only=True).worksheets[0]
    lines=iter(sheet.values)
    header=next(lines)
    assert tuple(header[1:6])==('Ticker','正式名稱','資產類型','主要掛牌/市場','基礎幣別')
    rows=[]
    for number,row in enumerate(lines,2):
        ticker,category,market,currency=row[1],row[3],row[4],row[5]
        if not all(isinstance(v,str) and v for v in (ticker,category,market,currency)):continue
        form='STOCK' if category=='個股' else 'ETF' if 'ETF' in category.upper() else 'UNKNOWN'
        asset='EQUITY' if category in EQUITY else 'BOND' if category in BONDS else 'PENDING'
        for venue,denomination in listings(market,currency,ticker):
            rows.append(dict(ticker=ticker,exchange=venue,currency=denomination,form=form,
                             asset_class=asset,row=number,reference=row[23]))
    keys={(r['ticker'],r['exchange'],r['currency']) for r in rows}
    if len(keys)!=len(rows):raise ValueError('Duplicate listing in formal source')
    destination.write_text(json.dumps(dict(benchmark='1vbaPznrzrDwZ17AeLXSLJErMrXwxPl1-',
                           sha256=fingerprint,rows=rows),ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('workbook',type=Path);p.add_argument('verified_sha256')
    p.add_argument('destination',type=Path)
    args=p.parse_args()
    build(args.workbook,args.verified_sha256,args.destination)
