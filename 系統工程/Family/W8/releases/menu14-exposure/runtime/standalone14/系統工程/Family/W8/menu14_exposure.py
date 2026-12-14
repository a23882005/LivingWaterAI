"""Compare the approved household target with a read-only, household-bound review."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
from functools import lru_cache
from zipfile import BadZipFile
import importlib.util
from pathlib import Path

from openpyxl import load_workbook

TITLE = '重複曝險｜長期目標與實際持倉'
COLUMNS = ['曝險項目', '03 正式目標', '12 實際持倉', '實際與目標差距', '來源與集中情形']
DETAIL = ['類別／因子', '配置／來源', '來源貢獻', '成分日期', '依據／缺項']


@lru_cache(maxsize=2)
def dependency(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def number(value):
    return format(Decimal(str(value)).quantize(Decimal('.000001')), 'f').rstrip('0').rstrip('.') or '0'


def target_items(target, binding, day):
    if target.get('version_no') is None:
        return {}, '本輪截止前無已生效的正式目標'
    raw = binding.get('benchmark')
    metadata = binding.get('benchmark_metadata') or {}
    if (not raw or metadata.get('id') != '1vbaPznrzrDwZ17AeLXSLJErMrXwxPl1-'
            or metadata.get('sha256_checksum') != sha256(raw).hexdigest()):
        return {}, '未取得可核對的正式基準表'
    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        tables = []
        for name in ['Sheet1_標的績效基準資料', 'Sheet3_曝險度項目定義', 'Sheet4_標的曝險基準資料']:
            rows = iter(workbook[name].values)
            header = next(rows)
            tables.append([dict(zip(header, row)) for row in rows if any(row)])
    finally:
        workbook.close()
    meta = {r['Ticker']: r for r in tables[0]}
    units = {}
    unknown = []
    for row in target['allocations']:
        if not row['weight_units']:
            continue
        ticker = row.get('ticker') or row['instrument_key']
        asset = str(meta.get(ticker, {}).get('資產類型') or '')
        if asset == '個股' or '股票ETF' in asset or asset in ('美國大型股ETF', '國防主題UCITS ETF'):
            units[ticker] = units.get(ticker, 0) + row['weight_units']
        elif '債' not in asset and not ticker.startswith('CASH'):
            unknown.append(ticker)
    items = dependency('family03_target_exposure').calculate(
        {'每百萬單位': units}, units, (meta, tables[1], tables[2]), day)['項目']
    if unknown:
        for item in items:
            item['未涵蓋標的'].extend(unknown)
            if item['涵蓋'] == '已知':
                item['涵蓋'] = '已知至少'
    return {r['因子']: r for r in items}, '、'.join(unknown)


def actual_snapshot(binding, client, cutoff, target, quantities, values, total):
    api = dependency('household_exposure')
    reg = binding.get('workbook') or {}
    snap = binding.get('snapshot') or {}
    meta = snap.get('metadata') or {}
    raw = snap.get('data')
    if not (raw and reg.get('client_id') == client and reg.get('file_id') and reg.get('parent_id')
            and meta.get('id') == reg['file_id'] and reg['parent_id'] in (meta.get('parent_ids') or [])
            and meta.get('shared') is False and meta.get('sha256_checksum') == sha256(raw).hexdigest()):
        return None
    api.check_workbook_owner(raw, client)
    args = raw, client, cutoff, target['version_no'], quantities
    if target['version_no'] is None:
        eligible = sorted((r for r in api.read(raw, client) if r[4] in api.READABLE_VERSIONS
                           and api.stamp(r[2]) <= api.stamp(cutoff)), key=lambda r: api.stamp(r[2]), reverse=True)
        for version in dict.fromkeys(r[3] for r in eligible):
            candidate = (raw, client, cutoff, version, quantities)
            previous = api.latest(*candidate)
            if previous and previous['用途'] != '舊快照僅供參考':
                args = candidate
                break
    snapshot = api.latest(*args)
    if snapshot and snapshot['用途'] != '舊快照僅供參考' and values is not None and total is not None:
        if snapshot['rows'][0][5] == 'TWD':
            try:
                snapshot = api.latest(*args, values=values, total=total)
            except ValueError:
                # The original, dated review remains useful when current valuation is incomplete.
                pass
    if snapshot and snapshot['用途'] not in ('當輪重新加權', '舊快照僅供參考'):
        snapshot = {**snapshot, '用途': '舊快照僅供參考'}
    return snapshot


def compare(binding, client, cutoff, target, quantities, values=None, total=None, *, household_scope=True, current_positions=None):
    binding = binding or {}
    errors = (ValueError, KeyError, OSError, BadZipFile, PermissionError, InvalidOperation, TypeError, IndexError)
    try:
        left, target_note = target_items(target, binding, cutoff[:10])
    except errors:
        left, target_note = {}, '正式基準表無法核對'
    try:
        snap = actual_snapshot(binding, client, cutoff, target, quantities, values, total)
    except errors:
        snap = None
    if snap:
        clock = dependency('household_exposure').stamp
        try:
            future = any(clock(str(r[col])) > clock(cutoff) for r in snap['rows']
                         for col in (7, 27, 31, 33) if r[col])
        except ValueError:
            future = True
        if future:
            snap = None
    if (snap and snap['用途'] == '舊快照僅供參考' and household_scope and current_positions
            and total is not None and values is not None and target.get('version_no') is not None):
        raw = binding.get('benchmark')
        meta = binding.get('benchmark_metadata') or {}
        if (raw and meta.get('id') == '1vbaPznrzrDwZ17AeLXSLJErMrXwxPl1-'
                and meta.get('sha256_checksum') == sha256(raw).hexdigest()
                and all(p.get('asset_type') for p in current_positions)
                and {(p['account_key'], p['instrument_key']) for p in current_positions} == quantities.keys()
                and sum((Decimal(str(v)) for v in values.values()), Decimal(0)) == Decimal(str(total))):
            api = dependency('household_exposure')
            try:
                valuation = dict(status='VERIFIED', total=str(total), currency='TWD',
                                 as_of_utc=cutoff, known_subtotal=str(total))
                fresh = api.calculate(client, '14 唯讀重算', api.stamp(cutoff),
                                      {'version': target['version_no']},
                                      dict(valuation=valuation, positions=current_positions, cash=[]), {}, raw)
                snap = {'用途': '當輪完整資料重算', 'rows': fresh, '12 健檢日期': snap['12 健檢日期']}
            except errors:
                pass
    if snap and not household_scope:
        snap = {**snap, '用途': '舊快照僅供參考'}
    rows = snap['rows'] if snap else []
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        if row[15]:
            record = tuple(row)
            if record in seen:
                continue
            seen.add(record)
            groups[row[15]].append(row)
    summary, details = [], []
    mode = snap['用途'] if snap else '本戶適用健檢未取得'
    historical = mode == '舊快照僅供參考'
    reweighted = mode == '當輪重新加權'
    priced = {(p['account_key'], p['instrument_key']): Decimal(str(p['market_value_base']))
              for p in (current_positions or [])}
    for key in sorted(left.keys() | groups.keys()):
        item = left.get(key, {})
        group = groups[key]
        label = item.get('名稱') or group[0][16] or key
        kind = item.get('類別') or group[0][14]
        title = f'{kind}／{label}'
        a = item.get('整戶已知百分比')
        atext = '未涵蓋' if a is None else ('已知至少 ' if item['涵蓋'] != '已知' else '') + number(a) + '%'
        for part in item.get('貢獻', []):
            details.append([title, '目標／'+part['標的'], number(part['整戶百分比'])+'%', part['資料日期'], part['來源']])
        for part in item.get('歷史參考', []) + item.get('其他分母', []):
            details.append([title, '目標／'+part['標的'], '歷史或另列口徑', part['資料日期'], part['來源']])
        if item.get('未涵蓋標的'):
            details.append([title, '目標待補', '', '', '、'.join(item['未涵蓋標的'])])
        ready = [r for r in group if r[18] is not None and r[19] in dependency_basis
                 and r[24] in ('已涵蓋','已知至少','跨日已知','整戶比例待核','估值待核')]
        ratios = {r[21] for r in ready if r[21] is not None}
        if reweighted:
            ratio = (sum((Decimal(str(values[r[8], r[9]])) * Decimal(str(r[18]))
                          for r in ready), Decimal(0)) / Decimal(str(total)) if ready else None)
        else:
            ratio = Decimal(str(ratios.pop())) if len(ratios) == 1 else None
        complete = bool(ready) and all(r[24] == '已涵蓋' and not r[25] for r in group)
        b = ratio * 100 if ratio is not None and not historical else None
        btext = ('歷史參考' if historical else '未涵蓋') if b is None else (
            '' if complete else '已知至少 ') + number(b) + '%'
        if historical and household_scope and total is None:
            # Dated fund weights can only value matching shares with a verified current price.
            known = [priced[r[8], r[9]] * Decimal(str(r[18])) for r in ready
                     if (r[8], r[9]) in priced and quantities.get((r[8], r[9])) is not None
                     and r[11] is not None and Decimal(str(quantities[r[8], r[9]])) == Decimal(str(r[11]))]
            if known:
                btext = '已核 ' + number(sum(known)) + ' TWD，整戶比例待核'
        if b is None and not historical:
            amounts = {r[36] for r in ready if r[36] is not None}
            if len(amounts) == 1:
                btext = '已核 '+number(amounts.pop())+' '+str(ready[0][5] or '')+'，整戶比例待核'
        delta = ''
        if a is not None and item['涵蓋'] == '已知' and complete and b is not None:
            diff = b - Decimal(str(a))
            delta = ('高 ' if diff > 0 else '低 ') + number(abs(diff))+' 個百分點' if diff else '相同'
        sources = sorted({r[10] for r in ready if r[18] and r[10]})
        summary.append([title, atext, btext, delta, ('多檔重疊' if len(sources)>1 else '單一標的' if sources else '')+' '+ '、'.join(sources)])
        by_source = defaultdict(Decimal)
        for r in group:
            contribution = r[20]
            if reweighted and r in ready:
                contribution = Decimal(str(values[r[8],r[9]])) * Decimal(str(r[18])) / Decimal(str(total))
            if r in ready and contribution is not None and not historical:
                by_source[str(r[10])] += Decimal(str(contribution))*100
            value = number(Decimal(str(contribution))*100)+'%' if contribution is not None else (
                number(r[35])+' '+str(r[5]) if r[35] is not None else str(r[24] or '待核'))
            details.append([title, ('歷史參考／' if historical else '實際／')+str(r[17] or r[10]), value, str(r[22] or ''), '；'.join(str(x) for x in [r[23],r[24],r[25]] if x)])
        if by_source:
            label = '多檔重疊' if len(sources) > 1 else '單一標的'
            summary[-1][4] = label + '：' + '、'.join(f'{src} {number(val)}%' for src, val in sorted(
                by_source.items(), key=lambda pair: (-pair[1], pair[0])))
    present = {row[0].split('／')[0] for row in summary}
    missing_kinds = '、'.join(k for k in ('公司','產業','國家','地區') if k not in present)
    summary.sort(key=lambda row: (
        row[0].split('／')[0], not bool(row[3]), '多檔重疊' not in row[4],
        -Decimal(row[2].removesuffix('%')) if row[3] else Decimal(0), row[0]))
    note = '；'.join(filter(None,[mode, '健檢 '+str(snap.get('12 健檢日期',rows[0][2])) if rows else '', '估值 '+str(cutoff if reweighted else rows[0][7]) if rows else '', target_note, '未涵蓋：'+missing_kinds if missing_kinds else '', '債券與跨資產因子：原資料未提供可比口徑']))
    return {'title':TITLE,'note':note,'columns':COLUMNS,'rows':summary,'detail_columns':DETAIL,'details':details}


dependency_basis = dependency('household_exposure').BASIS
