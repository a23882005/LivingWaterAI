"""Menu 12. Ratios are fractions throughout, including Excel numeric cells."""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal as D
from io import BytesIO
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

VERSION = 'Family.Menu12.R7.7'
READABLE_VERSIONS = {VERSION, 'Family.Menu12.R7.6', 'Family.Menu12.R7.5', 'Family.Menu12.R7.4', 'Family.Menu12.R7.3', 'Family.Menu12.R7.2'}
SHEET = '12 重複曝險'
KINDS = {'HOLDING':'公司','SECTOR':'產業','GEO.COUNTRY':'國家','GEO.REGION':'地區'}
BASIS = {'% of fund','% of market value','% of net assets','% of portfolio',
         '% of portfolio market value', '% of direct security',
         '% of fund (issuer 商品權重)', '直接持股'}
PREVIOUS_COLUMNS = '戶別 健檢輪次 截止UTC 配置版本 程式版號 基準幣 整戶市值 估值UTC 帳戶 部位識別 代號 股數 市值 資產類型 類別 因子 名稱 路徑 成分權重 分母口徑 來源貢獻 合計 來源日期 資料來源 涵蓋 缺項 判讀 部位時間 幣別 匯率 價格'.split()
COLUMNS = PREVIOUS_COLUMNS + '收盤觀測UTC 收盤來源 匯率觀測UTC 匯率來源 來源曝險金額 已知曝險金額 已估資產小計'.split()


def stamp(x):
    t = datetime.fromisoformat(x)
    if t.tzinfo is None:
        raise ValueError('缺時區')
    return t.astimezone(timezone.utc)


def benchmark(raw, cutoff, complete_lists=None):
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    definitions = {r[0]:r for r in list(book['Sheet3_曝險度項目定義'].values)[1:]}
    # A provider may attest the complete member list for a particular snapshot.
    # Legacy sheets and rows without this metadata are individual observations.
    sheet = iter(book['Sheet4_標的曝險基準資料'].values)
    header = next(sheet)
    manifest_col = header.index('Complete_Snapshot_Factors') if 'Complete_Snapshot_Factors' in header else None
    batches = defaultdict(lambda: defaultdict(dict))
    claims = defaultdict(set)
    for row in sheet:
        ticker, key, name, weight, unit, day, url = row[:7]
        if key not in definitions or not ticker:
            continue
        try:
            date = datetime.fromisoformat(str(day)).date()
        except ValueError:
            continue
        if date > cutoff:
            continue
        kind = key.rsplit('.', 1)[0]
        group = (str(ticker), kind)
        valid = (row[11] == 'KNOWN' and url and unit and not row[9] and row[10] in (None, 'NOT_USED')
                 and type(weight) in (int, float) and 0 <= weight <= 1)
        stale = 'STALE' in str(row[8] or '').upper()
        state = '過期' if stale else ('可用' if valid else '待補')
        item = (D(str(weight)) if valid else None, unit, date.isoformat(), url, state)
        batch = batches[group][date]
        if key in batch and batch[key] != item:
            item = (None, None, date.isoformat(), None, '待補')
        batch[key] = item
        if manifest_col is not None and row[manifest_col]:
            members = frozenset(str(row[manifest_col]).split('|'))
            claims[group, date].add((members, url, unit))
    book.close()
    index = defaultdict(dict)
    for group, snapshots in batches.items():
        ticker, kind = group
        retained = {}
        for date, batch in sorted(snapshots.items()):
            declarations = claims.get((group, date), set())
            if len(declarations) == 1:
                members, source, basis = next(iter(declarations))
                if (members == batch.keys() and source and basis in BASIS
                        and all(v[3] == source and v[1] == basis and v[4] == '可用'
                                for v in batch.values())):
                    retained.clear()
                    if complete_lists is not None and date == max(snapshots):
                        complete_lists.add(group)
            retained.update(batch)
        last = max(snapshots).isoformat()
        for key, (weight, unit, date, url, state) in retained.items():
            if date != last and state == '可用':
                state = '上次已知'
            index[ticker][key] = (weight, unit, date, url, state)
    return definitions, index


def calculate(client, rid, cutoff, target, view, evidence, raw):
    val = view['valuation']
    total = D(val['total']) if val.get('status')=='VERIFIED' else None
    if total is not None and total <= 0:
        total = None
    day = min(cutoff.date(), stamp(val['as_of_utc']).date()) if val.get('as_of_utc') else cutoff.date()
    complete_lists = set()
    defs, data = benchmark(raw, day, complete_lists)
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
            yield key,scale,'直接持股',path,dates,refs,True,'可用'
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
        for key,(w,unit,date,url,state) in data.get(ticker,{}).items():
            if direct and key.startswith('HOLDING.'):
                continue
            if key.rsplit('.',1)[0] not in KINDS:
                continue
            if any(defs[sub][7] == key and entry[4] in ('可用', '上次已知') for sub, entry in data[ticker].items()):
                continue
            if key.startswith('HOLDING.'):
                code = key.split('.',1)[1]
                key = 'HOLDING.'+aliases.get(code,code)
            # An explicitly stale constituent is a dated reference only.
            yield key, scale*w if w is not None else None, unit, path, dates+[date], refs+[str(url or "來源待補")], unit in BASIS and state in ("可用", "上次已知"), state

    for p in view['positions'] + view['cash']:
        if p.get('client_id',client)!=client or stamp(p['as_of_utc']) > cutoff:
            continue
        acct = p['account_key']
        key = p.get('instrument_key','CASH.'+str(p.get('currency')))
        if (acct,key) in seen:
            continue
        seen.add((acct,key))
        ticker = p.get('ticker') or key
        asset = p.get('asset_type','CASH')
        price = p.get('price_amount')
        rate = p.get('fx_rate')
        mv = p.get('market_value_base')
        if mv is None and asset == 'CASH' and total and p.get('comparable_amount') is not None:
            rate = 1 if p['currency'] == val.get('currency') else evidence.get('fx', {}).get(p['currency'])
            if rate is not None:
                mv = D(p['comparable_amount']) * D(str(rate))
        # Persist only classification supported by this round's bound evidence.
        # A fund wrapper, ticker suffix or missing constituents prove nothing.
        groups_by_key = evidence.get('verified_asset_groups')
        asset_group = groups_by_key.get(key) if isinstance(groups_by_key, dict) else None
        classes = evidence.get('asset_classes')
        classification = classes.get(key) if isinstance(classes, dict) else None
        factors = data.get(ticker, {})
        fixed_only = bool(factors) and all(k.startswith('FI.') for k in factors)
        if asset == 'ETF' and classification in (None, 'BOND') and asset_group in (None, 'FIXED_INCOME'):
            if (classification == 'BOND' or asset_group == 'FIXED_INCOME'
                    or (fixed_only and any(v[4] == '可用' for v in factors.values()))):
                asset = 'BOND_ETF'
        base = common+[acct,key,ticker,p.get('quantity',p.get('comparable_amount')),float(mv) if mv is not None else None,asset]
        tail = [p['as_of_utc'],p['currency'],str(rate) if rate else None,str(price) if price else None,
                p.get('price_observed_at'), p.get('price_source_reference'),
                p.get('fx_observed_at'), p.get('fx_source_reference'), None, None,
                float(val['known_subtotal']) if val.get('known_subtotal') is not None else None]
        position = base+['部位']+[None]*12+tail
        rows.append(position)
        if asset == 'CASH' and mv is None:
            position[24:26] = ['估值待核', '現金餘額尚待同時點核對']
        if (asset in ('CASH','BOND','BOND_ETF','債券','債券ETF') or asset_group == 'FIXED_INCOME'
                or fixed_only):
            continue
        direct = asset in ('STOCK','股票','EQUITY','個股')
        amounts = defaultdict(D)
        src = acct+'/'+ticker
        if p.get('status')=='HELD' and p.get('ticker') and stamp(p['as_of_utc'])<=cutoff:
            for factor,w,unit,path,dates,refs,ok,state in expand(ticker,direct,D(1),[],[],[]):
                kind = KINDS[factor.rsplit('.',1)[0]]
                label = defs[factor][2] if factor in defs else factor.split('.',1)[1]
                if state != "可用":
                    gaps[kind].add(src)
                if ok:
                    amounts[kind] += w
                money = D(mv)*w if ok and mv is not None else None
                ratio = money/total if money is not None and total else None
                row = base+[kind,factor,label,' / '.join(path),float(w) if w is not None else None,unit,
                            float(ratio) if ratio is not None else None,None,
                            ' / '.join(dates) or p['as_of_utc'],' / '.join(refs) or p.get('source_reference') or key,
                            None,None,None]+tail
                row[35] = float(money) if money is not None else None
                groups[kind,factor].append((row,ratio,money,ok,state))
                rows.append(row)
        if not any(amounts.values()) and not data.get(ticker):
            position[24:26] = ['未涵蓋', '缺可核對的成分資料']
        for kind in KINDS.values():
            if amounts[kind]>1:
                rounding[kind].add(src+' 權重合計超過 100%，待核')
            elif amounts[kind]<1:
                gaps[kind].add(src)
    for kind in KINDS.values():
        if not any(k==kind for k,f in groups):
            rows.append(common+[None]*6+[kind]+[None]*9+['未涵蓋','、'.join(sorted(gaps[kind])) or '無適用部位']+[None]*(len(COLUMNS)-26))
    for (kind, factor), items in groups.items():
        values = [ratio for _, ratio, _, _, _ in items if ratio is not None]
        known_values = [money for _, _, money, _, _ in items if money is not None]
        sources = {row[9] for row, _, _, comparable, _ in items if comparable and row[18] > 0}
        for row, ratio, money, comparable, state in items:
            row[26] = '多標的重疊' if comparable and len(sources) > 1 else '單一標的'
            if (state == '可用' and (row[17], factor.rsplit('.', 1)[0]) in complete_lists
                    and row[17] == row[10]):
                row[26] += '（來源明示完整名單）'
            missing = sorted(gaps[kind] | rounding[kind])
            if state == '待補':
                row[24] = '本項待補'
                missing.append('本項缺有效數值或來源衝突')
            elif state == '過期':
                row[24] = '歷史參考'
                missing.append('基準表成分已標過期')
            elif not comparable:
                row[24] = '口徑另列'
                missing.append('缺基金總值換算')
            elif ratio is not None:
                row[21] = float(sum(values))
                row[24] = '來源合計待核' if rounding[kind] else ('已知至少' if gaps[kind] else '已涵蓋')
                if state == '上次已知' and not rounding[kind]:
                    row[24] = '跨日已知'
            elif money is not None:
                row[24] = '整戶比例待核'
            else:
                row[24] = '估值待核' if comparable else '未涵蓋'
            if money is not None:
                row[36] = float(sum(known_values))
            if state == '上次已知':
                missing.append('跨日補件，沿用該項原資料日')
            if not total:
                missing.extend(val.get('missing') or ['整戶總值待核'])
            row[25] = '、'.join(missing) or None
    return rows


def render(rows):
    out = ['整戶實際持倉重複曝險']
    if rows[0][37] is not None and rows[0][6] is None:
        out.append(f"已估資產小計 {rows[0][5]} {rows[0][37]:,.2f}，整戶市值與比例待核。")
    for row in rows:
        if row[14]=='部位':
            if row[24]:
                out.append(f'{row[10]} {row[24]}，{row[25]}')
            continue
        detail = row[24]
        if row[21] is not None:
            detail += f' {row[21]:.2%}（{row[26]}），{row[8]}/{row[17]} 貢獻 {row[20]:.2%}'
        elif row[35] is not None:
            detail += f'（{row[26]}），{row[8]}/{row[17]} 已知 {row[5]} {row[35]:,.2f}'
        elif row[18] is not None:
            detail += f'，{row[17]} 成分 {row[18]:.2%}（{row[19]}）'
        if row[15] and row[22]:
            detail += f"（資料日 {row[22]}）"
        out.append(f"{row[14]} {row[16] or ''} {detail}"+('，待補 '+row[25] if row[25] else ''))
    return '\n'.join(out)


def check_workbook_owner(raw, client):
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        if ('本戶健檢' not in book.sheetnames or book['本戶健檢']['A2'].value != '本戶識別'
                or book['本戶健檢']['B2'].value != client):
            raise PermissionError('工作簿戶別與正式登記不符')
    finally:
        book.close()


def read(raw,client):
    book = load_workbook(BytesIO(raw),read_only=True)
    try:
        if SHEET not in book.sheetnames:
            return []
        header,*rows = book[SHEET].values
        if list(header) not in (PREVIOUS_COLUMNS, COLUMNS) or any(r[0]!=client for r in rows):
            raise ValueError('工作表格式或戶別不符')
        return [row[:len(COLUMNS)] + (None,)*max(0,len(COLUMNS)-len(row)) for row in rows]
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
            elif c.column in (7, 13, 36, 37, 38):
                c.number_format = '#,##0.00'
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
    eligible = [r for r in read(raw,client) if stamp(r[2])<=stamp(asof) and r[4] in READABLE_VERSIONS]
    if not eligible:
        return None
    rounds = defaultdict(list)
    for row in eligible:
        rounds[row[1]].append(row)
    candidates = sorted(rounds.values(), key=lambda rows: stamp(rows[0][2]), reverse=True)
    for rows in candidates:
        last = rows[0]
        holdings = {(r[8], r[9]): r[11] for r in rows if r[14] == '部位' and r[13] != 'CASH'}
        current = (
            str(version or '') == (last[3] or '') and quantities.keys() == holdings.keys()
            and all(q is not None and quantities[k] is not None and D(str(q)) == D(str(quantities[k]))
                    for k, q in holdings.items())
        )
        if current:
            break
    else:
        rows = candidates[0]
        return {'12 健檢日期': rows[0][2], '用途': '舊快照僅供參考', 'rows': rows}

    result = {'12 健檢日期': last[2], '用途': '沿用' if last[6] else '估值待補', 'rows': rows}
    if values is not None:
        denominator = D(str(total)) if total is not None else D(0)
        if not denominator.is_finite() or denominator <= 0 or not holdings.keys() <= values.keys():
            raise ValueError('當輪整戶市值未核齊')
        converted = {k: D(str(value)) for k, value in values.items()}
        if (any(not amount.is_finite() for amount in converted.values())
                or any(k not in holdings and not k[1].startswith('CASH.') for k in values)
                or sum(converted.values()) != denominator):
            raise ValueError('當輪整戶市值未核齊')
        sums = defaultdict(D)
        for row in rows:
            if row[18] is not None and row[19] in BASIS and row[24] not in ('歷史參考', '口徑另列'):
                sums[row[15]] += converted[row[8],row[9]] * D(str(row[18]))
        result.update(用途='當輪重新加權', 當輪比例={key:amount/denominator for key,amount in sums.items()})
    return result
