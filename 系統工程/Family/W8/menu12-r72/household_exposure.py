"""Menu 12. Ratios are fractions throughout, including Excel numeric cells."""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal as D
from io import BytesIO
import json
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

VERSION = 'Family.Menu12.R7.2'
SHEET = '12 重複曝險'
KINDS = {'HOLDING':'公司','SECTOR':'產業','GEO.COUNTRY':'國家','GEO.REGION':'地區'}
BASIS = {'% of fund','% of market value','% of net assets','% of portfolio',
         '% of portfolio market value','% of direct security'}
COLUMNS = '戶別 健檢輪次 截止UTC 配置版本 程式版號 基準幣 整戶市值 估值UTC 帳戶 部位識別 代號 股數 市值 資產類型 類別 因子 名稱 路徑 成分權重 分母口徑 來源貢獻 合計 來源日期 資料來源 涵蓋 缺項 判讀 部位時間 幣別 匯率 價格'.split()


def stamp(x):
    t = datetime.fromisoformat(x)
    if t.tzinfo is None:
        raise ValueError('缺時區')
    return t.astimezone(timezone.utc)


def benchmark(raw, cutoff):
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    definitions = {r[0]:r for r in list(book['Sheet3_曝險度項目定義'].values)[1:]}
    newest = {}
    for row in list(book['Sheet4_標的曝險基準資料'].values)[1:]:
        ticker, key, name, weight, unit, day, url = row[:7]
        if key not in definitions or not ticker:
            continue
        try:
            date = datetime.fromisoformat(str(day)).date()
        except ValueError:
            continue
        if date > cutoff:
            continue
        k = str(ticker), key
        if k in newest and newest[k][0] > date:
            continue
        valid = (row[11]=='KNOWN' and url and unit and row[10] in (None,'NOT_USED')
                 and type(weight) in (int,float) and 0 <= weight <= 1)
        item = (D(str(weight)), unit, date.isoformat(), url) if valid else None
        if k in newest and newest[k][0]==date and newest[k][1]!=item:
            item = None
        newest[k] = date, item
    book.close()
    index = defaultdict(dict)
    for (ticker,key), (item_date,item) in newest.items():
        if item and not any(k[0]==ticker and k[1].rsplit('.',1)[0]==key.rsplit('.',1)[0]
                            and entry[0]>item_date for k,entry in newest.items()):
            index[ticker][key] = item
    return definitions, index


def calculate(client, rid, cutoff, target, view, evidence, raw):
    val = view['valuation']
    total = D(val['total']) if val.get('status')=='VERIFIED' else None
    if total is not None and total <= 0:
        total = None
    day = min(cutoff.date(),stamp(val['as_of_utc']).date()) if total else cutoff.date()
    defs, data = benchmark(raw, day)
    common = [client,rid,cutoff.astimezone(timezone.utc).isoformat(),str(target.get('version') or ''),
              VERSION,val.get('currency'),float(total) if total else None,val.get('as_of_utc')]
    rows, groups, gaps, seen = [], defaultdict(list), defaultdict(set), set()
    rounding = defaultdict(set)
    aliases = {'2330':'TSMC','2454':'MEDIATEK','GOOG':'GOOGL'}
    aliases.update(evidence.get('verified_issuer_ids',{}))
    nested = evidence.get('verified_funds',{})
    def expand(ticker, direct, scale, path, dates, refs):
        if ticker in path:
            return
        path = path + [ticker]
        if direct:
            key = 'HOLDING.'+aliases.get(ticker,ticker)
            yield key,scale,'直接持股',path,dates,refs,True
        fund = nested.get(ticker) if not direct else None
        if fund:
            parts = fund['weights']
            if (fund['source'] and datetime.fromisoformat(fund['date']).date() <= day
                and all(0 < D(str(v)) <= 1 for v in parts.values())
                and sum(D(str(v)) for v in parts.values()) <= 1):
                for child,w in parts.items():
                    yield from expand(child,child in fund['stocks'],scale*D(str(w)),path,
                                      dates+[fund['date']],refs+[fund['source']])
                return
        for key,(w,unit,date,url) in data.get(ticker,{}).items():
            if direct and key.startswith('HOLDING.'):
                continue
            if key.rsplit('.',1)[0] not in KINDS:
                continue
            if any(defs[sub][7]==key for sub in data[ticker]):
                continue
            if key.startswith('HOLDING.'):
                code = key.split('.',1)[1]
                key = 'HOLDING.'+aliases.get(code,code)
            yield key,scale*w,unit,path,dates+[date],refs+[url],unit in BASIS

    for p in view['positions'] + view['cash']:
        if p.get('client_id',client)!=client:
            continue
        acct = p['account_key']
        key = p.get('instrument_key','CASH.'+str(p.get('currency')))
        if (acct,key) in seen:
            continue
        seen.add((acct,key))
        ticker = p.get('ticker') or key
        asset = p.get('asset_type','CASH')
        price = evidence.get('prices',{}).get(key,{}).get('amount')
        rate = 1 if p['currency']==val.get('currency') else evidence.get('fx',{}).get(p['currency'])
        mv = p.get('market_value_base')
        if asset=='CASH' and total and p.get('comparable_amount') is not None:
            mv = D(p['comparable_amount'])*D(str(rate or 1))
        base = common+[acct,key,ticker,p.get('quantity',p.get('comparable_amount')),float(mv) if mv is not None else None,asset]
        tail = [p['as_of_utc'],p['currency'],str(rate) if rate else None,str(price) if price else None]
        rows.append(base+['部位']+[None]*12+tail)
        if asset in ('CASH','BOND','債券','債券ETF') or (data.get(ticker) and all(k.startswith('FI.') for k in data[ticker])):
            continue
        direct = asset in ('STOCK','股票','EQUITY','個股')
        amounts = defaultdict(D)
        src = acct+'/'+ticker
        if p.get('status')=='HELD' and p.get('ticker') and stamp(p['as_of_utc'])<=cutoff:
            for factor,w,unit,path,dates,refs,ok in expand(ticker,direct,D(1),[],[],[]):
                kind = KINDS[factor.rsplit('.',1)[0]]
                label = defs[factor][2] if factor in defs else factor.split('.',1)[1]
                if ok:
                    amounts[kind] += w
                ratio = D(mv)*w/total if ok and total and mv is not None else None
                row = base+[kind,factor,label,' / '.join(path),float(w),unit,
                            float(ratio) if ratio is not None else None,None,
                            ' / '.join(dates) or p['as_of_utc'],' / '.join(refs) or p.get('source_reference') or key,
                            None,None,None]+tail
                groups[kind,factor].append((row,ratio))
                rows.append(row)
        if not any(amounts.values()) and not data.get(ticker):
            rows[-1][24:26] = ['未涵蓋', '缺可核對的成分資料']
        for kind in KINDS.values():
            if amounts[kind]>1:
                rounding[kind].add(src+' 權重合計超過 100%，待核')
            elif amounts[kind]<1:
                gaps[kind].add(src)
    for kind in KINDS.values():
        if not any(k==kind for k,f in groups):
            rows.append(common+[None]*6+[kind]+[None]*9+['未涵蓋','、'.join(sorted(gaps[kind])) or '無適用部位']+[None]*5)
    for (kind,factor), items in groups.items():
        values = [v for r,v in items if v is not None]
        sources = {r[9] for r,v in items if r[18]>0}
        for r,v in items:
            if v is not None:
                r[21] = float(sum(values))
                r[24] = '來源合計待核' if rounding[kind] else ('已知至少' if gaps[kind] else '已涵蓋')
                r[26] = '多標的重疊' if len(sources)>1 else '單一標的'
            else:
                r[24] = '未涵蓋'
                r[26] = '多標的重疊' if len(sources)>1 else '單一標的'
            missing = sorted(gaps[kind] | rounding[kind])
            if r[19] not in BASIS | {'直接持股'}:
                missing.append('另列，缺分母換算')
            if not total:
                missing.extend(val.get('missing') or ['整戶總值待核'])
            r[25] = '、'.join(missing) or None
    return rows


def render(rows):
    out = ['整戶實際持倉重複曝險']
    for r in rows:
        if r[14]=='部位':
            if r[24]:
                out.append(f'{r[10]} 未涵蓋，{r[25]}')
            continue
        detail = r[24]
        if r[21] is not None:
            detail += f' {r[21]:.2%}（{r[26]}），{r[8]}/{r[17]} 貢獻 {r[20]:.2%}'
        elif r[18] is not None:
            detail += f'（{r[26]}），{r[17]} 成分 {r[18]:.2%}（{r[19]}）'
        out.append(f"{r[14]} {r[16] or ''} {detail}"+('，待補 '+r[25] if r[25] else ''))
    return '\n'.join(out)


def read(raw,client):
    book = load_workbook(BytesIO(raw),read_only=True)
    try:
        if SHEET not in book.sheetnames:
            return []
        header,*rows = book[SHEET].values
        if list(header)!=COLUMNS or any(r[0]!=client for r in rows):
            raise ValueError('工作表格式或戶別不符')
        return rows
    finally:
        book.close()


def merge(raw,rows):
    client,rid = rows[0][:2]
    prior = read(raw,client)
    if any(r[:2]!=[client,rid] or len(r)!=len(COLUMNS) for r in rows):
        raise ValueError('輪次或欄位不符')
    if any(r[1]==rid and stamp(r[2])>stamp(rows[0][2]) for r in prior):
        raise ValueError('原件已有較新結果')
    book = load_workbook(BytesIO(raw))
    if SHEET in book.sheetnames:
        s = book[SHEET]
        s.delete_rows(1,s.max_row)
    else:
        s = book.create_sheet(SHEET)
    s.append(COLUMNS)
    for c in s[1]:
        c.font = Font(bold=True,color='FFFFFF')
        c.fill = PatternFill('solid',fgColor='16535A')
        s.column_dimensions[get_column_letter(c.column)].width = 32 if c.column in (1,2,3,8,24,26,28) else 18
    for r in [r for r in prior if r[1]!=rid]+rows:
        s.append(r)
        for c in s[s.max_row]:
            if isinstance(c.value,str):
                c.data_type = 's'
            if c.column in (19,21,22):
                c.number_format = '0.0000%'
    s.freeze_panes = 'D2'
    s.auto_filter.ref = s.dimensions
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def persist(store,client,rows):
    if store.client!=client or rows[0][0]!=client or store.file_id!=store.registered_id or not store.file_id:
        raise ValueError('本戶原件不符')
    for _ in range(3):
        revision,raw = store.read()
        updated = merge(raw,rows)
        if not store.backup_verified(revision,raw):
            raise ValueError('備份待核')
        if store.replace_if_current(revision,updated):
            _,actual = store.read()
            if read(actual,client)!=read(updated,client):
                raise ValueError('原件讀回不符')
            return store.file_id
    raise ValueError('原件同時更新')


def latest(raw,client,asof,version,quantities,values=None,total=None):
    eligible = [r for r in read(raw,client) if stamp(r[2])<=stamp(asof) and r[4]==VERSION]
    if not eligible:
        return None
    last = max(eligible,key=lambda r:stamp(r[2]))
    rows = [list(r) for r in eligible if r[1]==last[1]]
    holdings = {(r[8],r[9]):r[11] for r in rows if r[14]=='部位' and r[13]!='CASH'}
    current = (str(version or '')==(last[3] or '') and quantities.keys()==holdings.keys()
               and all(v is not None and quantities[k] is not None and D(str(v))==D(str(quantities[k])) for k,v in holdings.items()))
    result = {'12 健檢日期':last[2],'用途':'沿用' if current else '舊快照僅供參考','rows':rows}
    if current and not last[6]:
        result['用途']='估值待補'
    if current and values is not None:
        if (not total or total<=0 or set(values)!={(r[8],r[9]) for r in rows if r[14]=='部位'}
                or sum(D(str(v)) for v in values.values())!=D(str(total))):
            raise ValueError('當輪整戶市值未核齊')
        sums = defaultdict(D)
        for r in rows:
            if r[18] is not None and r[19] in BASIS | {'直接持股'}:
                sums[r[15]] += D(str(values[r[8],r[9]]))*D(str(r[18]))
        result.update(用途='當輪重新加權',當輪比例={k:v/D(str(total)) for k,v in sums.items()})
    return result
