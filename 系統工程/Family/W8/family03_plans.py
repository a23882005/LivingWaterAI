"""Member-created equity plans. The common catalogue and personal workbook live in Drive."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json
from decimal import Decimal
from math import isclose
import os
import subprocess
import tempfile
import uuid

from importlib.util import module_from_spec, spec_from_file_location


@lru_cache(maxsize=6)
def _local_module(name):
    spec = spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _account_display():
    return _local_module("family_account_display")


ROLES = ("主軸", "衛星", "繁星")
SLOTS = ("方案一", "方案二", "方案三")
BENCH = ("VT", "VOO", "QQQ")
COMPARISON_VERSION = "Family.Menu03.AdoptAndSave.v1.0.29"
POOL_NAME = "家人版03_股票配置候選池_主軸衛星繁星_20261122.xlsx"
POOL_ID = "19iRgc-lwC_xp3lvYMqsq_b0zmA2E02Cn"
HISTORY = "查詢舊方案"
COMPARE = "三個方案與三組指數一起比較"
RESET = "重新設計這一案"
SAVE = "儲存這個版本"
THEMES = {"民生消費": ("VDC",), "醫療保健": ("XLV","PPH"), "半導體": ("SOXX","SMH"),
          "國防": ("NATO",), "工業": ("XLI",), "金融": ("XLF",), "日本高股息": ("00956",),
          "那斯達克大型股": ("QQQ",), "主動選股策略": ("DYNF","CPAI"), "寵物照護": ("PAWZ","ZTS")}
BANDS = ((0,0),(1,9),(10,20),(21,29),(30,40),(41,60),(61,80),(81,100))


def digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def pool_rows(path):
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=True)
    result, seen = {}, set()
    try:
        for role in ROLES:
            rows = book[role].iter_rows(min_col=1,max_col=7,values_only=True)
            for row in rows:
                if row[:3] == ("代碼","名稱或投資範圍","來源"):
                    break
            else:
                raise ValueError("候選表欄位已變更")
            cards = {}
            for row in rows:
                if len(row)<7:
                    continue
                symbol, name, origin, reason, risk, benchmark, url = row
                if not origin:
                    continue
                if not isinstance(symbol,str) or symbol in seen or not (name and reason and url):
                    raise ValueError("候選表內的代碼或資料需核對")
                seen.add(symbol)
                cards[symbol] = {"名稱":name,"理由":reason,"注意":risk,"資料來源":url}
            if not cards:
                raise ValueError("候選池空白")
            result[role] = cards
    finally:
        book.close()
    return result


def blank():
    return {"prefs":{}, "targets":{}, "layers":{r:{} for r in ROLES}}


def weights(plan):
    return {s:v for layer in plan["layers"].values() for s,v in layer.items()}


def complete(plan):
    return sum(weights(plan).values()) == 100 and all(
        sum(plan["layers"][r].values()) == plan["targets"].get(r) for r in ROLES)


def old_versions(history):
    versions=[]
    for e in history:
        raw=json.loads(e["作答後有效答案"])
        if raw.get("schema")==2:
            if e["題目代碼"] not in ("save","final"):
                continue
            i=raw["slot"]
            p=raw["plans"][i]
        elif e["題目代碼"]=="review" and e.get("方案識別"):
            result=json.loads(e["系統建議與結果"]).get("方案",{})
            if not result.get("股票桶百分比"):
                continue
            p=blank()
            p["prefs"]={k:raw[k] for k in ("goal","returns","loss","fund","amount","replace") if k in raw}
            for role,key,v in zip(ROLES,("core","sat","star"),result["主軸衛星繁星"]):
                p["targets"][role]=v
                if v:
                    p["layers"][role][raw[key]]=v
            i=0
        else:
            continue
        time_text = str(e["台灣時間"])
        try:
            when = datetime.fromisoformat(time_text.replace("Z", "+00:00"))
            if when.tzinfo is not None:
                time_text = when.astimezone(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
        except ValueError:
            pass  # Older workbooks may already contain a localized display string.
        versions.append({"版本":e["事件識別"],"時間":time_text,"當時方案":SLOTS[i],
                         "狀態":e["選擇狀態"],"配置":p})
    return versions[::-1]


def history_page(versions, catalog, payload, revision):
    if set(payload) - {"action", "search", "offset", "role", "stage"}:
        raise ValueError("歷史查詢只接受搜尋、篩選與翻頁")
    role = payload.get("role", "全部")
    stage = payload.get("stage", "全部")
    stages = ("全部", "本人已儲存版本", "本人指定最後方案")
    offset = payload.get("offset", 0)
    if role not in ("全部", *ROLES) or stage not in stages:
        raise ValueError("請從配置角色與版本狀態選項中選擇")
    if type(offset) != int or offset < 0:
        raise ValueError("查詢起點需為非負整數")
    terms = str(payload.get("search", "")).casefold().split()
    hits = []
    for version in versions:
        if stage != "全部" and version["狀態"] != stage:
            continue
        layers = version["配置"]["layers"]
        selected = ROLES if role == "全部" else (role,)
        parts = [str(version[k]) for k in ("時間", "當時方案", "狀態", "版本")]
        summary = []
        for layer in selected:
            items = layers.get(layer, {})
            if items:
                summary.append(layer + " " + "、".join(f"{s} {w}%" for s, w in items.items()))
                parts.extend(catalog[layer].get(s, {}).get("名稱", "") for s in items)
        if role != "全部" and not summary:
            continue
        parts.extend(summary)
        parts.extend(str(value) for value in version["配置"].get("prefs", {}).values())
        description = " ".join(parts).casefold()
        if all(word in description for word in terms):
            hits.append({**version, "配置摘要": "｜".join(summary)})
    page_size = 10
    page = hits[offset:offset + page_size]
    result = {"status": "FAMILY03_HISTORY", "唯讀": True, "共幾筆": len(hits), "起點": offset,
              "版本": page, "revision": revision, "角色選項": ["全部", *ROLES], "狀態選項": list(stages),
              "操作說明": "選角色或狀態縮小範圍，也能輸入代碼、名稱或日期。選好版本，再選要複製到哪一案。"}
    if offset:
        result["上一頁"] = {**payload, "offset": max(0, offset - page_size)}
    if offset + page_size < len(hits):
        result["下一頁"] = {**payload, "offset": offset + page_size}
    return result


def initial(history):
    if history:
        last=json.loads(history[-1]["作答後有效答案"])
        if last.get("schema")==2:
            return last
    return {"schema":2,"plans":[blank() for _ in SLOTS],"slot":0,"step":"home","saved":{},
            "final":None}


def holdings_time(value):
    when = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if when.utcoffset() is None:
        raise ValueError("FAMILY03_HOLDINGS_TIMEZONE_REQUIRED")
    return when.astimezone(timezone.utc)


def holdings_round_time(state, history, trusted, work_opened, new_round):
    saved = state.get("holdings_cutoff_utc")
    if not new_round and saved:
        return holdings_time(saved).isoformat()
    if trusted is None and history and not new_round:
        # Older progress logs did not store a separate cutoff. This column
        # is explicitly labelled 台灣時間, including older naive values.
        try:
            last = datetime.fromisoformat(str(history[-1].get("台灣時間")).replace("Z", "+00:00"))
        except ValueError:
            pass
        else:
            if last.utcoffset() is None:
                last = last.replace(tzinfo=timezone(timedelta(hours=8)))
            trusted = last
    return holdings_time(trusted if trusted is not None else work_opened).isoformat()


def _verified_holding_quantity(row):
    source = row["source_row"]
    reference = source.get("position_source_reference") or source.get("source_reference")
    quantity = row.get("quantity")
    if quantity is None or not reference or source.get("position_source_kind") in (
            "UNKNOWN", "NOT_PROVIDED", "USER_ESTIMATE"):
        return None
    return Decimal(quantity)


def _holding_observation_time(value):
    if not value:
        return None
    try:
        return holdings_time(value)
    except (AttributeError, ValueError, OverflowError):
        return None


def _holdings_projection_input(snapshot):
    # The shared reader parses every nonempty observation as a timestamp.
    # For 03 alone, treat unreadable screenshot times as absent in its copy.
    tables = snapshot["tables"]
    items = tables["portfolio_snapshot_item"]
    checked = []
    for item in items:
        value = item.get("source_observed_at_utc")
        if (item.get("domain_code") == "OWNER_SCREENSHOT_SOURCE" and value
                and _holding_observation_time(value) is None):
            item = {**item, "source_observed_at_utc": None}
        checked.append(item)
    if checked == items:
        return snapshot

    def fingerprint(payload):
        return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"), allow_nan=False).encode()).hexdigest()

    if fingerprint(tables) != snapshot["payload_digest"]:
        raise ValueError("HOLDINGS_SNAPSHOT_DIGEST_MISMATCH")
    tables = {**tables, "portfolio_snapshot_item": checked}
    return {**snapshot, "tables": tables, "payload_digest": fingerprint(tables)}


def _holding_listing(row, instruments, metadata, lookup_symbol, market_key, benchmark_kind):
    symbol = row["symbol"]
    instrument_key = row.get("instrument_key")
    instrument = instruments.get(instrument_key) or row.get("instrument") or {}
    market = market_key(instrument.get("exchange_code"))
    currency = (instrument.get("quote_currency") or row.get("currency") or "").strip().upper()
    currency = currency if len(currency) == 3 and currency.isascii() and currency.isalpha() else ""
    # A country or a multi-market label is not evidence of a particular venue.
    venue = "" if market in ("tw", "us", "多市場") else market
    verified = bool(venue and currency and instrument.get("identity_state") in (None, "KNOWN"))
    candidate = lookup_symbol(symbol.strip().upper())
    match = False
    if candidate and (verified or candidate == symbol):
        if candidate in metadata:
            match = bool(benchmark_kind({
                "ticker": candidate, "exchange_code": venue, "quote_currency": currency,
                "instrument_type": "UNKNOWN",
            }, metadata))
        else:
            match = candidate == symbol
    # Older literal codes may still be recognized without combining positions
    # across distinct instruments whose market or currency remains unknown.
    return ((candidate if match else symbol, market, currency,
             "" if verified else instrument_key or ""), candidate if match else None)


def holding_choices(projection, cutoff, *, listing, accounts):
    scoped, unscoped = defaultdict(list), defaultdict(list)
    aliases, candidates = defaultdict(set), {}
    missing_observation = set()
    for row in (*projection["ledger_positions"], *projection["analysis_security_positions"]):
        symbol = row.get("symbol")
        if not symbol or symbol in ("USD_CASH", "CASH_USD", "TWD_CASH"):
            continue
        key, candidate = listing(row)
        aliases[symbol].add(key)
        candidates[key] = candidate
        quantity = _verified_holding_quantity(row)
        observed = _holding_observation_time(row.get("observed_at"))
        if quantity is not None and observed is None:
            missing_observation.add(key)
        evidence = (observed, quantity, row)
        account = row.get("account_key")
        if account and row.get("instrument_key"):
            scoped[account, key].append(evidence)
        else:
            unscoped[key].append(evidence)

    verified_positions, zero, pending = defaultdict(list), set(), set(missing_observation)
    scoped_listings = {key for _, key in scoped}
    scoped_symbols = {row["symbol"] for rows in scoped.values() for _, _, row in rows}
    for (account, key), rows in scoped.items():
        evidence = [(observed, quantity, row) for observed, quantity, row in rows
                    if observed is not None and quantity is not None]
        if not evidence:
            pending.add(key)
            continue
        latest = max(observed for observed, _, _ in evidence)
        current = [(quantity, row) for observed, quantity, row in evidence if observed == latest]
        quantities = {quantity for quantity, _ in current}
        if len(quantities) > 1:
            pending.add(key)
        elif current[0][0] > 0:
            verified_positions[key].append(_holding_detail(current, accounts.get(account)))
        else:
            zero.add(key)

    for key, rows in unscoped.items():
        for observed, quantity, row in rows:
            if (key in scoped_listings or row["symbol"] in scoped_symbols
                    or observed is None or quantity is None):
                pending.add(key)
            elif quantity > 0:
                verified_positions[key].append(_holding_detail([(quantity, row)], _account_display().account_title(label=row.get("broker_label"))))
            else:
                zero.add(key)

    unknown = set(projection["source_layer_conflicts"])
    for symbol in unknown.intersection(aliases):
        pending.update(aliases[symbol])
        unknown.remove(symbol)
    pending_names = sorted(unknown | {key[0] for key in pending})
    owned_candidates = {candidates[key] for key in verified_positions} - {None}
    known_zero = ({candidates[key] for key in zero} - {candidates[key] for key in pending}
                  - unknown - owned_candidates - {None})
    status = ("已核持倉" if verified_positions else "已核實無正股數"
              if zero and not pending_names else "待核")

    by_symbol = defaultdict(list)
    for key in sorted(verified_positions):
        by_symbol[key[0]].append(key)
    labels, details = {}, {}
    for symbol, keys in by_symbol.items():
        primary = [key for key in keys if candidates[key] == symbol]
        for key in keys:
            _, market, currency, instrument_key = key
            label = symbol
            if len(keys) > 1 and primary != [key]:
                venue = "／".join(x for x in (market.upper(), currency, instrument_key) if x)
                label = f"{symbol}（{venue or '掛牌待核'}）"
            labels[key] = label
            positions = verified_positions[key]
            detail = {"掛牌": market.upper(), "交易幣別": currency, "券商明細": positions}
            # Separate account-scoped quantities may be combined. A historical
            # observation without an account must not be added to other records.
            if len(positions) == 1 or key in scoped_listings:
                detail["已核股數"] = format(sum(Decimal(p["股數"]) for p in positions), "f")
            details[label] = detail
    saved_labels = {symbol: labels[next(iter(keys))] for symbol, keys in aliases.items()
                    if len(keys) == 1 and next(iter(keys)) in labels}
    return dict(owned=sorted(details), candidate_owned=sorted(owned_candidates),
                known_zero=sorted(known_zero), pending=pending_names, cutoff=cutoff,
                status=status, details=details, saved_labels=saved_labels,
                **({"missing_observation": sorted({key[0] for key in missing_observation})}
                   if missing_observation else {}))


def _holding_detail(evidence, label):
    quantity, row = evidence[0]
    sources = [item["source_row"] for _, item in evidence]
    references = sorted({source.get("position_source_reference") or source["source_reference"]
                         for source in sources})
    return {"帳戶": row.get("account_key"), "券商／帳戶": label or _account_display().UNKNOWN,
            "股數": format(quantity, "f"), "帳本代碼": sorted({item["symbol"] for _, item in evidence}),
            "商品鍵": sorted({item["instrument_key"] for _, item in evidence if item.get("instrument_key")}),
            "來源": references}


def holding_question_context(view):
    return {"持倉截止時間": view["cutoff"], "持倉核對": view["status"], "持倉待核標的": view["pending"],
            **({"持倉待核原因": dict.fromkeys(view["missing_observation"], "股數時點待核")}
               if view.get("missing_observation") else {}),
            **({"持倉提示": "本輪缺已核實股數，可先略過換出評估。"} if view["status"] == "待核" else {})}


def available_bands(maximum):
    return {f"{lo}–{min(hi,maximum)}%" if lo!=min(hi,maximum) else f"{lo}%":
            (lo,min(hi,maximum)) for lo,hi in BANDS if lo<=maximum}


def next_layer(st):
    p=st["plans"][st["slot"]]
    for r in ROLES:
        if sum(p["layers"][r].values()) < p["targets"][r]:
            st.update(role=r,step="theme" if r=="衛星" else "symbol")
            return
    st["step"]="fund" if "fund" not in p["prefs"] else "review"


def explain_choices(plans, rows, guide):
    """Apply one member-selected preference set at a time to all six common-period rows."""
    if rows[0]["歷史試算"]["狀態"] in ("交易日行情待補", "交易日待核"):
        return []
    reports=[]
    questions=guide.QUESTIONS
    for slot,plan in zip(SLOTS,plans):
        prefs=plan["prefs"]
        goal=prefs.get("goal")
        returns=prefs.get("returns")
        loss=prefs.get("loss")
        if any(v not in questions[k][1] for k,v in (("goal",goal),("returns",returns),("loss",loss))):
            continue
        band=questions["returns"][1].index(returns)
        low,high=guide.comparison.RETURN_BANDS[band] if band<4 else (None,None)
        idx=questions["loss"][1].index(loss)
        cap=(.1,.2,.3,.4)[idx] if idx<4 else None
        details=[]
        eligible=[]
        for r in rows:
            h=r["歷史試算"]
            ret=h.get("年化報酬率")
            dd=h.get("最大回撤幅度")
            excess=max(0,dd-cap) if cap is not None and dd is not None else None
            risk=("未設硬上限" if cap is None else "待補共同歷史" if excess is None else
                  f"超出 {excess*100:.2f} 個百分點" if excess>1e-10 else "在上限內")
            match=("先看歷史結果" if low is None else "年化資料不足" if ret is None else
                   "低於區間" if ret<low else "高於區間" if ret>=high else "在區間內")
            details.append({"名稱":r["名稱"],"報酬對照":match,"回撤對照":risk})
            if (r["名稱"] in SLOTS and ret is not None and dd is not None and
                    (cap is None or dd<=cap+1e-10) and (low is None or low<=ret<high)):
                eligible.append(r)
        if not eligible:
            advice="先看各案與本人區間的差距，再選要微調哪一案。"
        elif goal==questions["goal"][1][2]:
            advice="先比較符合區間的方案："+ "、".join(r["名稱"] for r in eligible)+"。逐項看共同成分與已知比重，資料涵蓋不同時保留判斷。"
        else:
            index=questions["goal"][1].index(goal)
            metric,op={0:("最大回撤幅度",min),1:("年化報酬率",max),3:("Sharpe",max)}[index]
            measured=[r for r in eligible if r["歷史試算"].get(metric) is not None]
            advice="風險調整後報酬資料不足，先看原始報酬與跌幅。"
            if measured:
                best=op(r["歷史試算"][metric] for r in measured)
                names="、".join(r["名稱"] for r in measured if abs(r["歷史試算"][metric]-best)<1e-10)
                value=f"{best:.2f}" if metric=="Sharpe" else f"{best:.2%}"
                advice=f"依本人目標，符合所選區間的自選方案中，先比較{names}（歷史{metric} {value}）。"
        reports.append({"偏好來自":slot,"目標":goal,"年報區間":returns,"跌幅偏好":loss,
                        "六組對照":details,"家人版建議":advice})
    return reports


def price_period(days):
    return {"起日": min(days) if days else None, "迄日": max(days) if days else None,
            "共同觀察筆數": len(days)}


def comparison_prices(original, original_basis, update):
    """Keep verified observations unless a compatible update adds observations."""
    prices, adopted_basis = original, original_basis
    method = "原歷史" if original else "缺行情"
    decision = {}
    if update:
        candidate = update.get("series")
        basis = update.get("basis")
        reason = update.get("error")
        decision["更新來源"] = update["source"]
        if declared_source := update.get("declared_source"):
            decision["更新檔聲明來源"] = declared_source
        if candidate:
            window = price_period(candidate[1])
            decision["更新期間"] = {"起日": window["起日"], "迄日": window["迄日"], "筆數": len(candidate[1])}
        standalone = update.get("standalone") and not original
        if not reason and not standalone and (not basis or original and basis != original_basis):
            reason = "還原基準未核對"
        if not reason and not original:
            prices, adopted_basis = candidate, basis
            method = "既有單一來源" if standalone else "本輪已核行情"
        elif not reason:
            previous = original[1]
            incoming = candidate[1]
            overlap = previous.keys() & incoming.keys()
            if any(not isclose(previous[day], incoming[day], rel_tol=1e-9) for day in overlap):
                reason = "重疊價格不一致"
            elif not overlap:
                reason = "沒有重疊日期"
            elif incoming.keys() <= previous.keys():
                reason = "沒有新增交易日"
            elif previous.keys() <= incoming.keys():
                prices, adopted_basis, method = candidate, basis, "完整更新"
            else:
                # Keep the exact original values for the overlapping dates.
                prices, method = (original[0], {**incoming, **previous}), "原歷史加相容更新"
        if reason:
            decision["未採用原因"] = reason
    if prices:
        source = adopted_basis[3] if adopted_basis else None
        decision["採用來源"] = source.strip() if isinstance(source, str) and source.strip() else "來源待核"
    window = price_period(prices[1] if prices else ())
    return prices, {**decision, "採用": method, "起日": window["起日"], "迄日": window["迄日"],
                    "筆數": window["共同觀察筆數"]}


def with_price_sources(history, weights, decisions):
    sources = {symbol: source for symbol in weights
               if (source := decisions.get(symbol, {}).get("採用來源"))}
    return {**history, "行情來源": sources} if sources else history


def six(plans, prices, exposures, calc, single_stocks=(), *, fx_reader=None, fx_issue=None,
        price_decisions=None):
    allocation=[weights(p) for p in plans]+[{s:100} for s in BENCH]
    relevant=set().union(*allocation)
    present = {symbol: prices[symbol] for symbol in relevant if prices.get(symbol)}
    missing = sorted(relevant - present.keys())
    common={}
    dates=set()
    session_issue = None
    if not missing:
        session_issue = _local_module("family03_prices").comparison_session_issue(present)
        if not session_issue and not fx_issue:
            if {currency for currency, _ in present.values()} == {"USD", "TWD"}:
                present, fx_issue = calc.common_currency(present, fx_reader)
            if not fx_issue and len({currency for currency, _ in present.values()}) == 1:
                dates = set.intersection(*(set(points) for _, points in present.values()))
                common = {s: (currency, {day: points[day] for day in dates})
                          for s, (currency, points) in present.items()}
    history_issue = session_issue or {"狀態": "待補六組共同幣別與共同日線", "缺行情": missing,
                                      **(fx_issue or {})}
    period = price_period(dates)
    rows=[]
    for label,w in zip((*SLOTS,*BENCH),allocation):
        h = calc.simulate(w, common) if common else dict(history_issue)
        h.update(period)
        h = with_price_sources(h, w, price_decisions or {})
        look=calc.exposure(w,exposures)
        biggest=max(w,key=w.get)
        rows.append({"名稱":label,"股票桶百分比":w,"歷史試算":h,"共同曝險":look,
                     "最大直接部位":f"{biggest} {w[biggest]}%",
                     "取捨":"以單一指數作為全額對照" if label in BENCH else
                     f"分配於 {len(w)} 檔，直接持有個股合計 {sum(w.get(s,0) for s in single_stocks)}%。"})
    ready=all(r["歷史試算"].get("狀態")=="歷史粗估" for r in rows)
    if ready:
        for key,lab,op in (("年化報酬率","年化報酬最高",max),("最大回撤幅度","歷史跌幅最小",min),
                           ("年化波動率","年化波動最高",max)):
            extreme=op(r["歷史試算"][key] for r in rows)
            for r in rows:
                if r["歷史試算"][key]==extreme:
                    r.setdefault("六組相對特點",[]).append(lab)
    reference=rows[3]["歷史試算"]
    for r in rows:
        h=r["歷史試算"]
        pros,cons=[],[]
        for key,title,sign in (("年化報酬率","年化報酬",1),("期間報酬率","期間報酬",1),
                               ("最大回撤幅度","最大跌幅",-1),("年化波動率","年化波動",-1)):
            if key not in h or key not in reference:
                continue
            gap=h[key]-reference[key]
            if abs(gap)<.00005:
                continue
            note=f"比 VT {'高' if gap>0 else '低'} {abs(gap)*100:.2f} 個百分點（{title}）"
            (pros if sign*gap>0 else cons).append(note)
        r["相對優點"]=pros
        r["相對代價"]=cons
        r["比較基準"]="同期間全 VT；只描述歷史差異"
    return rows


def _progress_snapshot(path, member, reader):
    revision = sha256(path.read_bytes()).hexdigest()
    book = reader.read_xlsx(path)
    history = book.sheets["選擇歷程"].rows
    progress = book.sheets["選擇進度"]
    if progress.headers[:2] != ["股票配置・選擇進度", member] or any(
            row["家人"] != member for row in history):
        raise PermissionError("FAMILY03_PROGRESS_OWNER_MISMATCH")
    return revision, history, progress


def read_progress(path, member, reader):
    revision, history, _ = _progress_snapshot(path, member, reader)
    return revision, history


def progress_receipt(path, member, payload, reader):
    """Read the original event using only the already-bound XLSX."""
    event_id = payload.get("event_id")
    source_revision = payload.get("source_revision")
    if (set(payload) != {"action", "event_id", "source_revision"}
            or payload.get("action") != "progress_receipt" or not all(
            isinstance(value, str) and len(value) == 64
            and all(char in "0123456789abcdef" for char in value)
            for value in (event_id, source_revision))):
        raise ValueError("FAMILY03_INVALID_PROGRESS_RECEIPT_REQUEST")
    revision, history, progress = _progress_snapshot(path, member, reader)
    matches = [index for index, row in enumerate(history, 1) if row["事件識別"] == event_id]
    if len(matches) > 1:
        raise ValueError("FAMILY03_DUPLICATE_PROGRESS_EVENT")
    status = ("FAMILY03_PROGRESS_EVENT_FOUND" if matches else
              "FAMILY03_PROGRESS_NOT_SAVED" if revision == source_revision else
              "FAMILY03_PROGRESS_SOURCE_CHANGED")
    receipt = {"status": status, "本人": member, "檔名": path.name,
               "事件識別": event_id, "事件序號": matches[0] if matches else None,
               "歷程筆數": len(history), "revision": revision, "唯讀": True}
    if matches:
        receipt["讀回時為最新作答"] = matches[0] == len(history)
        # The official writers store this label on the progress sheet, even
        # for legacy interviews that do not store a schema-2 step in history.
        position = next((row.get(member) for row in progress.rows
                         if row.get("股票配置・選擇進度") == "續選位置"), None)
        if isinstance(position, str) and position.strip():
            receipt["讀回時續選位置"] = position.strip()
        if history[matches[0] - 1]["題目代碼"] == "edit_account_preview":
            receipt["預覽入口"] = {"action": "account_preview"}
    return receipt



def edit_account_selection(final, changes, catalog):
    """Apply a member's explicit edits to a copy of the displayed stock plan."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError("請填入要調整的股票標的及股票部位百分比")
    edited = deepcopy(final)
    plan = edited["配置"]
    layers = plan["layers"]
    roles = {ticker: role for role in ROLES for ticker in layers[role]}
    available = {ticker: role for role in ROLES for ticker in catalog[role]}
    for ticker, value in changes.items():
        role = roles.get(ticker) or available.get(ticker)
        if role is None or type(value) is not int or not 0 <= value <= 100:
            raise ValueError("請使用候選表的標的及股票部位整數百分比")
        if value:
            layers[role][ticker] = value
        else:
            layers[role].pop(ticker, None)
    plan["targets"] = {role: sum(layers[role].values()) for role in ROLES}
    if not complete(plan):
        raise ValueError("調整後的股票部位百分比應合計 100%")
    return edited


def menu_handler(entry, member, folder, calc, guide, project_holdings, *,
                 target_key, lookup_symbol, market_key, benchmark_kind,
                 market_reader=None, comparison_market_reader=None,
                 document_source=None, progress_path=None, holdings_evaluated_at=None,
                 new_holdings_round=False, stress_history_reader=None, stress_working_source=None):
    folder=Path(folder)
    progress_name = member + "_03_股票配置選擇進度.xlsx"
    progress = Path(progress_path) if progress_path is not None else folder / progress_name
    pool=folder/POOL_NAME
    bench=folder/"標的績效基準資料.xlsx"
    work_opened = datetime.now(timezone.utc)
    work_comparison = None
    stress_original = None
    stress_results = {}

    def cutoff(state, history):
        return holdings_round_time(state, history, holdings_evaluated_at, work_opened,
                                   new_holdings_round is True)

    def holdings_at(snapshot, stamp, metadata):
        tables = snapshot["tables"]
        instruments = {row["instrument_key"]: row for row in tables["portfolio_instrument"]}
        display = _account_display()
        accounts = display.position_labels(display.snapshot_account_labels(snapshot))
        def listing(row):
            return _holding_listing(row, instruments, metadata, lookup_symbol, market_key, benchmark_kind)
        return holding_choices(project_holdings(_holdings_projection_input(snapshot), evaluation_at=stamp), stamp,
                               listing=listing, accounts=accounts)

    legacy=guide.menu_handler(entry,member,folder,calc,market_reader=market_reader,
                              progress_path=progress, holdings_cutoff=cutoff,
                              holdings_at=holdings_at, holdings_context=holding_question_context)
    def run(payload, *, preview_snapshot=None, evaluated_at=None, preview_progress=None):
        nonlocal work_comparison
        action = payload.get("action")
        # Only target preview needs the usual current-position projection.
        # Questionnaire holdings apply their own cutoff to the original history.
        viewing = action in ("view_official_target", "查看目前正式配置", "整戶預覽")
        try:
            snapshot = (entry.current_snapshot(apply_current_position_projection=action in ("account_preview", "edit_account_preview"))
                        if preview_snapshot is None else preview_snapshot)
        except FileNotFoundError:
            if viewing:
                return {"status": "FAMILY03_OFFICIAL_VIEW", "唯讀": True, "狀態": "本戶原帳本暫缺，待核",
                        "返回": {"action": "home"}}
            raise
        selected_progress = progress if preview_progress is None else Path(preview_progress)
        view = {"action": "view_official_target"}
        if viewing:
            target = _local_module("family03_target")
            return target.view_official_target(snapshot, target_key,
                holdings_time(evaluated_at or holdings_evaluated_at or work_opened),
                document_source, document_expected=member == "Joseph",
                metadata_reader=lambda: calc.target_workbook(bench)[0] if bench.is_file() else {})
        home = not payload or action == "home"
        choosing = payload.get("key") == "home"
        if not selected_progress.is_file() and home:
            return {"status": "FAMILY03_HOME", "唯讀": True, "查看目前正式配置": view,
                    "三案進度": "進度簿待核", "查詢入口": {"action": "history"}}
        if not selected_progress.is_file():
            return {"status":"FAMILY03_SOURCE_REQUIRED","檔名":progress.name,"本人":member}
        if action == "progress_receipt":
            return progress_receipt(progress, member, payload, calc.reader_module())
        revision, history = read_progress(selected_progress, member, calc.reader_module())
        st=initial(history)
        if home or choosing:
            # Present the selector without persisting a navigation event. Preserve the active question.
            if st["step"] != "home":
                st.setdefault("resume", {})[str(st["slot"])] = {
                    k: st[k] for k in ("step","role","band","theme","symbol","weight_range","from","to") if k in st}
                st["step"] = "home"
        needs_catalog = st["step"] != "home" or action not in (None, "home", "start_plans")
        if needs_catalog:
            for f,file_id in ((pool,POOL_ID),(bench,calc.BOOK_ID)):
                if not f.is_file():
                    return {"status":"FAMILY03_SOURCE_REQUIRED","檔名":f.name,"file_id":file_id}
        catalog=pool_rows(pool) if needs_catalog else {}
        versions=old_versions(history)
        source_revision = snapshot["source_sha256"]
        if not (home or choosing) and history and json.loads(history[-1]["作答後有效答案"]).get("schema")!=2 and action not in ("history","start_plans","restore","lookup","account_preview","edit_account_preview"):
            # Preserve resumability of older partial interviews.
            if "review" not in json.loads(history[-1]["作答後有效答案"]):
                q=legacy({} if action == "resume_legacy" else payload, snapshot=snapshot)
                q["新版入口"]={"action":"start_plans"}
                q["查詢入口"]={"action":"history"}
                return q
        if action in ("account_preview", "edit_account_preview"):
            target = _local_module("family03_target")
            exposure = _local_module("family03_target_exposure")
            book = calc.target_workbook(bench)
            start = holdings_time(evaluated_at or holdings_evaluated_at or work_opened)
            saved = st.get("account_comparison_baseline")
            round_baseline = work_comparison
            if round_baseline is None and saved and (not new_holdings_round or saved["截止UTC"] == start.isoformat()):
                round_baseline = saved
            evidence_day = round_baseline["截止UTC"][:10] if round_baseline else start.date().isoformat()

            def preview_for(selection):
                return target.account_preview(
                    snapshot, selection, weights(selection["配置"]) if selection else {},
                    revision, document_source, target_key=target_key,
                    benchmark_metadata=lambda: book[0], evaluated_at=start,
                    lookup_symbol=lookup_symbol,
                    exposure=lambda view, stock, _: exposure.calculate(view, stock, book, evidence_day))

            final = st.get("final")
            active = st["plans"][st["slot"]]
            if st["step"] == "review" and complete(active):
                final = {"方案": SLOTS[st["slot"]], "配置": active}
            result = preview_for(final)
            if result["status"] != "FAMILY03_ACCOUNT_PREVIEW":
                return result
            if (previous := st.get("account_preview_previous")) and final == st.get("final"):
                before = preview_for(previous)
                if before["status"] == "FAMILY03_ACCOUNT_PREVIEW":
                    before_stocks = exposure.stock_exposure_units(before, weights(previous["配置"]))
                    after_stocks = exposure.stock_exposure_units(result, weights(final["配置"]))
                    result["目標曝險調整前後"] = exposure.compare(
                        before["目標重複曝險"], result["目標重複曝險"], before_stocks, after_stocks, book[0])
            if work_comparison is None:
                work_comparison = round_baseline or target.target_exposure_baseline(
                    snapshot, target_key, start, book[0], lookup_symbol)
            result["和目前正式目標相比"] = exposure.compare_to_official(
                work_comparison, result, weights(final["配置"]), book)
            result["調整配置"] = {"action": "edit_account_preview", "revision": revision}
            if action == "account_preview":
                if set(payload) != {"action"}:
                    raise ValueError("請從本人的最後指定方案讀取")
                return result
            if set(payload) != {"action", "revision", "changes"} or payload["revision"] != revision:
                raise ValueError("請重新讀取目前的整戶預覽")
            changes = payload["changes"]
            edited = edit_account_selection(final, changes, catalog)
            if edited == final:
                return result
            proposed = preview_for(edited)
            if proposed["status"] != "FAMILY03_ACCOUNT_PREVIEW":
                return proposed
            selected_slot = SLOTS.index(final["方案"])
            if st["plans"][selected_slot] == final["配置"]:
                st["plans"][selected_slot] = deepcopy(edited["配置"])
            st["account_preview_previous"] = final
            st["account_comparison_baseline"] = work_comparison
            st["final"] = edited
            draft = write(st, {"問題":"調整整戶預覽的股票方案", "選項":[]},
                          json.dumps(changes, sort_keys=True, ensure_ascii=False), action,
                          history, revision, source_revision, progress, folder, member, calc)
            return {**draft, "預覽入口": {"action":"account_preview"}}
        if action == "household_stress":
            if set(payload) - {"action", "case", "group"}:
                raise ValueError("請從整戶七組入口選擇歷史案例")
            if not all(complete(plan) for plan in st["plans"]):
                return {"status": "FAMILY03_STRESS_PLANS_REQUIRED", "唯讀": True,
                        "原因": "請沿原流程完成本人三個股票方案",
                        "作答入口": {"action": "start_plans"}}
            return household_stress(payload, st, history, snapshot, evaluated_at)
        if action=="lookup":
            requested=str(payload.get("symbol","")).strip().upper()
            if set(payload)!={"action","symbol"} or not 1<=len(requested)<=25 or any(
                    c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.=-^" for c in requested):
                raise ValueError("請使用核實掛牌的商品代碼")
            symbol = lookup_symbol(requested)
            if symbol is None:
                return {"status":"FAMILY03_RESEARCH", "代碼":requested, "唯讀":True,
                        "單檔歷史":calc.simulate({requested:100}, {}), "候選池":[],
                        "行情採用":{"採用":"缺行情", "未採用原因":"掛牌代碼未核對",
                                    "起日":None, "迄日":None, "筆數":0}}
            meta,_=calc.workbook(bench)
            prices, decisions = comparison_market_data([symbol], meta)
            w = {symbol: 100}
            history_result = with_price_sources(calc.simulate(w, prices), w, decisions)
            return {"status":"FAMILY03_RESEARCH","代碼":symbol,"唯讀":True,
                    **({"查詢代碼":requested} if requested != symbol else {}),
                    "單檔歷史":history_result, "行情採用":decisions[symbol],
                    "候選池":[r for r in ROLES if symbol in catalog[r]],
                    "補入方式":"想列入共用名單時，依核准分類更新 B 候選表，重新開啟 03 即會讀入。"}
        if action=="history":
            return history_page(versions, catalog, payload, revision)
        if action=="restore":
            if set(payload)!={"action","version","slot","revision"} or payload["revision"]!=revision:
                raise ValueError("請重新查詢最新版本")
            version=next((v for v in versions if v["版本"]==payload["version"]),None)
            if not version or payload["slot"] not in SLOTS:
                raise ValueError("請選本戶歷史與目的方案")
            i=SLOTS.index(payload["slot"])
            st["plans"][i]=deepcopy(version["配置"])
            st.get("resume",{}).pop(str(i),None)
            st.update(slot=i,step="review")
            key,choice="restore",version["版本"]
            prompt={"問題":"把選定歷史複製到"+SLOTS[i],"選項":[choice],"影片":{}}
        else:
            if set(payload)-{"key","reply","revision","question_id","action"} or action not in (None,"home","start_plans"):
                raise ValueError("未知的家人 03 操作")
            round_cutoff = cutoff(st, history)
            p=st["plans"][st["slot"]]
            key=st["step"]
            role=st.get("role","主軸")
            oldprefs=guide.QUESTIONS
            info={"方案":SLOTS[st["slot"]]}
            if key in ("replace", "symbol"):
                meta, _ = calc.workbook(bench)
                holding_view = holdings_at(snapshot, round_cutoff, meta)
                owned = set(holding_view["owned"])
                info.update(holding_question_context(holding_view))
                # Unrelated edits to the live database don't change this
                # round's verified holdings or invalidate the answer.
                source_revision = digest(holding_view)
            lesson="mix"
            if key=="home":
                title,options="查看目前正式配置，或選一案開始或續做。",["查看目前正式配置", *SLOTS]
                info.pop("方案")
                info["查看目前正式配置"] = view
                if all(st["saved"].get(str(i))==digest(a) for i,a in enumerate(st["plans"])):
                    options.append(COMPARE)
                options.append(HISTORY)
                info["三案進度"]={s:{"狀態":"有草稿" if a != blank() or str(i) in st.get("resume", {}) else "未開始","已配":sum(weights(a).values()),"已儲存":st["saved"].get(str(i))==digest(a)}
                                   for i,(s,a) in enumerate(zip(SLOTS,st["plans"]))}
                info["本人最後指定"]=st.get("final")
                info["操作"]="每次選擇後自動儲存；查詢支援代碼、角色或日期。找到版本後，選擇複製到哪一案。"
            elif key in ("goal","returns","loss","fund","amount","replace"):
                title,options,*_=oldprefs[key]
                if key=="replace":
                    picked=p["prefs"].get("replace",[])
                    if not isinstance(picked,list):picked=[picked]
                    picked = [holding_view["saved_labels"].get(s, s) for s in picked]
                    picked = list(dict.fromkeys(s for s in picked if s in owned))
                    options=["完成換出選擇" if picked else "保留全部"]+sorted(owned-set(picked))
                    info["已勾選"]=picked
                    info["換出持倉"] = holding_view["details"]
                lesson=key
            elif key=="band":
                limit=100 if role=="主軸" else 100-p["targets"]["主軸"]
                title=f"{role}想占股票部位的哪個範圍？"
                options=list(available_bands(limit))
            elif key=="exact":
                title=f"在選定範圍內，{role}確定要配多少？"
                options=[f"{v}%" for v in range(st["band"][0],st["band"][1]+1)]
            elif key=="theme":
                title="衛星這一筆想先看哪個方向？"
                options=[k for k,syms in THEMES.items() if any(s in catalog[role] and s not in p["layers"][role] for s in syms)]+["看全部"]
                lesson="sector"
            elif key=="symbol":
                allowed=THEMES.get(st.get("theme"),()) if role=="衛星" else ()
                opts=[s for s in catalog[role] if s not in p["layers"][role] and (not allowed or s in allowed)]
                owned_candidates = set(holding_view["candidate_owned"])
                options=sorted(opts,key=lambda s:s not in owned_candidates)
                title=f"{role}還有 {p['targets'][role]-sum(p['layers'][role].values())}% 可分配，想選哪一檔？"
                zeros = set(holding_view["known_zero"])
                info["候選資料"]={s:{**catalog[role][s],"本人現有":True if s in owned_candidates else False if s in zeros else None}
                                for s in options}
                prices, decisions = comparison_market_data(options, meta)
                for s,card in info["候選資料"].items():
                    card["B 基準資料"]={k:(v.isoformat() if hasattr(v,"isoformat") else v) for k in guide.FIELDS if (v:=meta[s].get(k)) is not None} if s in meta else {}
                    w = {s: 100}
                    card["單檔歷史"] = with_price_sources(calc.simulate(w, {s: prices[s]}), w, decisions)
                    card["行情採用"] = decisions[s]
                lesson={"主軸":"core","衛星":"sat","繁星":"star"}[role]
            elif key=="weight_band":
                left=p["targets"][role]-sum(p["layers"][role].values())
                title=f"{st['symbol']} 想占整個股票部位的哪個範圍？"
                options=[f"全數 {left}%"]+[f"{lo}–{min(lo+9,left-1)}%" for lo in range(1,left,10)]
            elif key=="weight":
                left=p["targets"][role]-sum(p["layers"][role].values())
                title=f"{st['symbol']} 要占整個股票部位多少？這層還有 {left}%。"
                more=len(catalog[role])>len(p["layers"][role])+1
                low,high=st.get("weight_range",(1 if more else left,left))
                options=[f"{v}%" for v in range(low,high+1)]
            elif key in ("reduce","increase","shift"):
                if key=="reduce":
                    title,options="想從哪一檔移出一些比例？",list(weights(p))
                elif key=="increase":
                    title,options="要把這些比重移到哪一檔？",[s for s in weights(p) if s!=st["from"]]
                else:
                    title=f"從 {st['from']} 移到 {st['to']} 多少個百分點？"
                    options=[f"{v}%" for v in range(1,weights(p)[st["from"]]+1)]
            elif key=="review":
                title,options="這個方案的標的與比例如下，你想怎麼做？",[SAVE,*["調整"+r for r in ROLES if p["targets"].get(r)],RESET,"回三方案"]
                if len(weights(p))>1:
                    options.insert(1,"微調兩檔比例")
                info["配置"]=p
                if complete(p):
                    info["查看全帳戶目標"] = {"action": "account_preview"}
                info["整組試算"]=evaluate([p],False)
                hist=info["整組試算"]["歷史試算"]
                if hist.get("狀態")=="歷史粗估" and all(k in p["prefs"] for k in ("returns","loss")):
                    band=oldprefs["returns"][1].index(p["prefs"]["returns"])
                    loss=oldprefs["loss"][1].index(p["prefs"]["loss"])
                    if band<4:
                        lo,hi=guide.comparison.RETURN_BANDS[band]
                        info["整組試算"]["年報是否在目標區間"]=lo<=hist["年化報酬率"]<hi
                    if loss<4:
                        cap=(.1,.2,.3,.4)[loss]
                        info["整組試算"]["超過跌幅上限百分點"]=round(100*max(0,hist["最大回撤幅度"]-cap),2)
                lesson="review"
            elif key=="compare":
                title="六組使用共同觀察日。看過結果後，你想修改哪一案，或指定最後方案？"
                options=["調整"+s for s in SLOTS]+["指定"+s for s in SLOTS]+["回三方案"]
                info.update(evaluate(st["plans"], True), 唯讀=True)
                info["本人偏好對照"]=explain_choices(st["plans"],info["六組比較"],guide)
                lesson="review"

            else:
                raise ValueError("進度步驟無法辨認")
            if key not in ("home","review","compare"):
                options=[*options,"暫存並回三方案"]
            video=guide.question(lesson)["影片"]
            prompt={"status":"FAMILY03_QUESTION","key":key,"問題":title,"選項":options,"影片":video,**info}
            stamp=digest([revision,source_revision,prompt])
            prompt.update(revision=revision,question_id=stamp,查詢入口={"action":"history"})
            if key == "compare":
                prompt["整戶七組｜三次歷史下跌"] = {"action": "household_stress"}
            if key == "home" and history and json.loads(history[-1]["作答後有效答案"]).get("schema") != 2:
                prompt["續做舊版暫存"] = {"action": "resume_legacy"}
            if "reply" not in payload:
                if action == "start_plans":
                    prompt["作答入口"] = {"action": "start_plans"}
                return prompt
            choice=payload["reply"]
            if (payload.get("revision"),payload.get("question_id"),payload.get("key"))!=(revision,stamp,key) or choice not in options:
                raise ValueError("FAMILY03_RELOAD_QUESTION")
            if choice=="查看目前正式配置":
                return run(view)
            if choice==HISTORY:
                return run({"action":"history"})
            st["holdings_cutoff_utc"] = round_cutoff
            if choice=="暫存並回三方案":
                st.setdefault("resume",{})[str(st["slot"])]={
                    k:st[k] for k in ("step","role","band","theme","symbol","weight_range","from","to") if k in st}
                st["step"]="home"
            elif key=="home":
                if choice==COMPARE:
                    st["step"]="compare"
                else:
                    st["slot"]=SLOTS.index(choice)
                    resumed=st.get("resume",{}).pop(str(st["slot"]),{})
                    if resumed:
                        st.pop("weight_range",None)
                        st.update(resumed)
                    else: st["step"]="review" if complete(st["plans"][st["slot"]]) else "goal"
            elif key in ("goal","returns","loss"):
                p["prefs"][key]=choice
                st["step"]={"goal":"returns","returns":"loss","loss":"band"}[key]
                if key=="loss":
                    st["role"]="主軸"
            elif key=="band":
                st["band"]=available_bands(limit)[choice]
                st["step"]="exact"
            elif key=="exact":
                p["targets"][role]=int(choice[:-1])
                if role=="主軸":
                    st.update(role="衛星",step="band")
                else:
                    p["targets"]["繁星"]=100-sum(p["targets"][r] for r in ROLES[:2])
                    next_layer(st)
            elif key=="theme":
                st.update(theme=choice,step="symbol")
            elif key=="symbol":
                st.pop("weight_range",None)
                left=p["targets"][role]-sum(p["layers"][role].values())
                more=len(catalog[role])>len(p["layers"][role])+1
                st.update(symbol=choice,step="weight_band" if left>10 and more else "weight")
            elif key=="weight_band":
                if choice.startswith("全數"):
                    p["layers"][role][st["symbol"]]=int(choice.split()[1][:-1])
                    next_layer(st)
                else:
                    st.update(weight_range=list(map(int,choice[:-1].split("–"))),step="weight")
            elif key=="weight":
                p["layers"][role][st["symbol"]]=int(choice[:-1])
                next_layer(st)
            elif key in ("fund","amount","replace"):
                if key=="replace":
                    p["prefs"]["replace"] = picked
                    if choice not in ("完成換出選擇","保留全部"):
                        p["prefs"]["replace"].append(choice)
                else:
                    p["prefs"][key]=choice
                funding=oldprefs["fund"][1].index(p["prefs"]["fund"])
                if key=="replace" and choice not in ("完成換出選擇","保留全部"):
                    st["step"]="replace"
                elif key=="fund" and funding in (1,3):
                    st["step"]="amount"
                elif key!="replace" and funding in (2,3):
                    st["step"]="replace"
                else:
                    st["step"]="review"
            elif choice=="回三方案":
                st["step"]="home"
            elif choice==RESET:
                st["plans"][st["slot"]]=blank()
                st["step"]="goal"
            elif key=="reduce":
                st.update(step="increase", **{"from":choice})
            elif key=="increase":
                st.update(step="shift",to=choice)
            elif key=="shift":
                amount=int(choice[:-1])
                for symbol,delta in ((st["from"],-amount),(st["to"],amount)):
                    r=next(r for r in ROLES if symbol in p["layers"][r])
                    p["layers"][r][symbol]+=delta
                    p["targets"][r]+=delta
                    if not p["layers"][r][symbol]: del p["layers"][r][symbol]
                st["step"]="review"
            elif key=="review":
                if choice=="微調兩檔比例":
                    st["step"]="reduce"
                elif choice==SAVE:
                    key="save"
                    st["saved"][str(st["slot"])]=digest(p)
                    st["step"]="home"
                else:
                    role=choice[2:]
                    p["layers"][role]={}
                    next_layer(st)
            elif key=="compare":
                st["slot"]=SLOTS.index(choice[2:])
                if choice.startswith("指定"):
                    key="final"
                    st.pop("account_preview_previous", None)
                    st["final"]={"方案":SLOTS[st["slot"]],"配置":deepcopy(st["plans"][st["slot"]])}
                    st["step"]="home"
                else:
                    st["step"]="review"
        response = write(st,prompt,choice,key,history,revision,source_revision,progress,folder,member,calc)
        response["保存後續答入口"] = {"action": "start_plans"}
        return response

    def household_stress(payload, state, history, snapshot, evaluated_at):
        nonlocal stress_original
        stress = _local_module("family03_household_stress")
        case_set = stress.cases()
        cases_by_id = {item["id"]: item for item in case_set["cases"]}
        case_id, selected_group = payload.get("case"), payload.get("group")
        if case_id is None:
            if selected_group is not None:
                raise ValueError("請先選一段歷史案例")
            return {"status": "FAMILY03_STRESS_CASES", "唯讀": True, "說明": stress.CAPTION,
                    "歷史比較版": case_set["version"],
                    "案例": [{**case, "入口": {"action": "household_stress", "case": case["id"]}}
                             for case in case_set["cases"]]}
        if not isinstance(case_id, str) or case_id not in cases_by_id:
            raise ValueError("請選正式歷史案例")
        case = cases_by_id[case_id]
        target = _local_module("family03_target")
        archive = _local_module("family03_prices")
        meta = calc.target_workbook(bench)[0]
        start = holdings_time(evaluated_at or holdings_evaluated_at or cutoff(state, history))
        saved = work_comparison or state.get("account_comparison_baseline")
        if stress_original is None:
            reference = start
            if saved and (not new_holdings_round or saved["截止UTC"] == start.isoformat()):
                reference = holdings_time(saved["截止UTC"])
            stress_original = (reference, target.stress_official_target(
                snapshot, target_key, reference, meta, archive.LISTINGS, lookup_symbol))
        original_cutoff, original = stress_original

        def position_for(ticker, units, kind="STOCK"):
            return target.stress_position({"ticker": ticker, "instrument_type": kind},
                                          units, meta, archive.LISTINGS, lookup_symbol)

        live = target.stress_official_target(snapshot, target_key, start, meta, archive.LISTINGS, lookup_symbol)
        retained = None
        proposed = stress_working_source or (document_source if live.get("status") == "無原配置" else None)
        if proposed is not None:
            try:
                retained = target.stress_retained_document(proposed(), snapshot["client_id"], start, position_for)
            except (KeyError, OSError, TypeError, ValueError):
                pass
        elif (parts := live.get("positions")) and all(p["kind"] != "UNKNOWN" for p in parts):
            retained = [part for part in parts if part["kind"] != "STOCK"]
        source_groups = [(name, f"plan{i + 1}", weights(plan), digest(weights(plan)))
                         for i, (name, plan) in enumerate(zip(SLOTS, state["plans"]))]
        source_groups.extend((s, s, {s: 100}, s) for s in ("QQQ", "VT", "VOO"))
        groups = [original] + [target.stress_group(name, code, stock_weights, rev, retained, position_for)
                               for name, code, stock_weights, rev in source_groups]
        if selected_group is not None and selected_group not in {row["id"] for row in groups}:
            raise ValueError("請選畫面列出的配置")
        calendars = dict(archive._comparison_calendars())
        packaged = stress.public_history()["cases"][case_id]
        for name, schedule in packaged["calendars"].items():
            calendars[name] = (schedule["from"], schedule["through"], set(schedule["sessions"]))
        dates = stress.days_for(case, calendars)
        data = {"assets": dict(packaged["assets"]), "fx": dict(packaged["fx"])}
        request = [part for group in groups for part in group.get("positions", ()) if part["verified"]]
        if stress_history_reader:
            # The Work may provide separately verified history; menu input can only select the case.
            extra = stress_history_reader(case_id, deepcopy(request))
            if extra:
                stress.merge_asset_history(data["assets"], extra.get("assets", {}), calendars, case)
                for key, value in extra.get("fx", {}).items():
                    if key not in data["fx"] and isinstance(value, dict):
                        data["fx"][key] = value
        checked = set()
        for part in request:
            symbol, listing, currency = (part[k] for k in ("ticker", "listing", "currency"))
            if part["kind"] == "CASH" or part["calendar"] not in calendars:
                continue
            key = stress.asset_key(part)
            if key in data["assets"] or key in checked:
                continue
            checked.add(key)
            old_price, basis = calc.series(symbol, meta.get(symbol, {}), with_basis=True)
            if old_price and basis == (listing, currency, "Adj Close", archive.PROVIDER):
                points = {day: value for day, value in old_price[1].items()
                          if packaged["from"] <= day <= case["end"]}
                if points:
                    data["assets"][key] = {"calendar": part["calendar"], "basis": "total_return",
                                           "source": basis[3], "rows": points}
        working = {}
        rows = []
        for group in groups:
            positions = group.get("positions", ())
            pricing = {stress.asset_key(part): data["assets"].get(stress.asset_key(part))
                       for part in positions if part["verified"] and part["kind"] != "CASH"}
            rates = {part["currency"]: data["fx"].get(part["currency"])
                     for part in positions if part["verified"] and part["currency"] != "TWD"}
            key = (case_id, group["id"], digest([group, pricing, rates]))
            if key not in stress_results:
                stress_results[key] = stress.replay(group, dates, case, calendars, data, working)
            row = stress_results[key]
            if group["id"] == selected_group:
                rows.append(deepcopy(row))
            else:
                summary = {k: v for k, v in row.items() if k not in ("部位", "每日整戶估值", "缺項")}
                if row.get("缺項"):
                    summary["缺項數"] = len(row["缺項"])
                    summary["主要缺項"] = row["缺項"][0]["原因"]
                rows.append({**deepcopy(summary), "展開": {"action": "household_stress", "case": case_id, "group": group["id"]}})
        if len(stress_results) > 63:
            for key in list(stress_results)[:-42]:
                del stress_results[key]
        return {"status": "FAMILY03_STRESS_RESULT", "唯讀": True, "說明": stress.CAPTION,
                "歷史比較版": case_set["version"], "原配置截止UTC": original_cutoff.isoformat(),
                **stress.present(case, rows)}

    def evaluate(plans, all_six):
        meta,exposures=calc.workbook(bench)
        symbols=set().union(*(weights(p) for p in plans))
        if all_six:
            symbols.update(BENCH)
        prices, price_decisions = comparison_market_data(symbols, meta)
        catalog=pool_rows(pool)
        stocks={s for s in catalog["繁星"] if "ETF" not in catalog["繁星"][s]["名稱"]} | {"ZTS"}
        exposures=calc.direct_exposures(symbols,stocks,exposures)
        if all_six:
            rows = six(plans, prices, exposures, calc, stocks, fx_reader=comparison_market_reader,
                       price_decisions=price_decisions)
            common = rows[0]["歷史試算"]
            return {"比較版號": COMPARISON_VERSION, "六組比較": rows, "六組行情採用": price_decisions,
                    "六組共同期間": {field: common[field] for field in ("起日", "迄日", "共同觀察筆數")}}
        w=weights(plans[0])
        session_issue = None
        if prices and all(series and series[1] for series in prices.values()):
            session_issue = _local_module("family03_prices").comparison_session_issue(prices)
        if session_issue and session_issue.get("缺漏交易日"):
            history_result = {**session_issue, "原因": "標的在下列開市日缺收盤價，這次暫停顯示本方案績效。"}
        else:
            prices, fx_issue = calc.common_currency(prices, comparison_market_reader)
            history_result = fx_issue or calc.simulate(w, prices)
        return {"歷史試算":with_price_sources(history_result, w, price_decisions), "共同曝險":calc.exposure(w,exposures),
                "行情採用":price_decisions}

    def comparison_market_data(symbols, meta):
        names = tuple(sorted(symbols))
        updates = comparison_market_reader(names) if comparison_market_reader else {}
        missing = tuple(s for s in names if s not in updates)
        supplied = market_reader(missing) if missing and market_reader else {}
        selected, decisions = {}, {}
        for symbol in names:
            original, basis = calc.series(symbol, meta.get(symbol, {}), with_basis=True)
            update = updates.get(symbol)
            if update is None and (standalone := supplied.get(symbol)) and standalone[1]:
                update = {"source": "既有行情讀取", "series": standalone, "standalone": True}
            selected[symbol], decisions[symbol] = comparison_prices(original, basis, update)
        return selected, decisions

    return run


def prepare_progress_update(staged, observed, *, file_id, downloaded_id,
                            downloaded_path, backup_id=None, backup_path=None):
    """Authorize the original XLSX update using trusted host downloads.

    The host obtains observed by running progress_receipt on downloaded_path.
    A successful lookup suppresses a repeat upload, even after later answers.
    """
    if not file_id or downloaded_id != file_id:
        raise PermissionError("FAMILY03_PROGRESS_FILE_MISMATCH")
    downloaded_sha = sha256(Path(downloaded_path).read_bytes()).hexdigest()
    if (staged.get("status") != "FAMILY03_PROGRESS_WRITEBACK_REQUIRED"
            or observed.get("唯讀") is not True
            or (observed.get("本人"), observed.get("檔名"), observed.get("事件識別"))
            != (staged.get("本人"), staged.get("檔名"), staged.get("事件識別"))
            or observed.get("revision") != downloaded_sha):
        raise ValueError("FAMILY03_PROGRESS_READBACK_MISMATCH")
    if observed["status"] in ("FAMILY03_PROGRESS_EVENT_FOUND", "FAMILY03_PROGRESS_SOURCE_CHANGED"):
        return observed
    if (observed["status"] != "FAMILY03_PROGRESS_NOT_SAVED"
            or downloaded_sha != staged["原檔摘要"]):
        raise ValueError("FAMILY03_PROGRESS_READBACK_MISMATCH")
    if backup_id is None and backup_path is None:
        return {"status": "FAMILY03_PROGRESS_BACKUP_REQUIRED", "file_id": file_id}
    if not backup_id or backup_id == file_id or backup_path is None:
        raise ValueError("FAMILY03_PROGRESS_DISTINCT_BACKUP_REQUIRED")
    if sha256(Path(backup_path).read_bytes()).hexdigest() != downloaded_sha:
        raise ValueError("FAMILY03_PROGRESS_BACKUP_MISMATCH")
    candidate = Path(staged["候選檔"])
    if not candidate.is_absolute():
        raise ValueError("FAMILY03_PROGRESS_CANDIDATE_MISMATCH")
    try:
        candidate_sha = sha256(candidate.read_bytes()).hexdigest()
    except FileNotFoundError:
        return {"status": "FAMILY03_PROGRESS_CANDIDATE_MISSING"}
    except IsADirectoryError:
        return {"status": "FAMILY03_PROGRESS_CANDIDATE_CHANGED"}
    if candidate_sha != staged["新檔摘要"]:
        return {"status": "FAMILY03_PROGRESS_CANDIDATE_CHANGED"}
    return {"status": "FAMILY03_PROGRESS_UPDATE_REQUIRED",
            "update_file_args": {
                "fileId": file_id, "file_uri": str(candidate),
                "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            }}


def write(st,q,choice,key,history,revision,source_revision,progress,folder,member,calc):
    event_id=digest([revision,source_revision,key,choice,st])
    stage={"save":"本人已儲存版本","final":"本人指定最後方案","restore":"從歷史複製"}.get(key,"本人暫選")
    now=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    event={"id":event_id,"time":now,"key":key,"title":q["問題"],"options":q["選項"],
           "advice":{k:q[k] for k in ("整組試算","六組比較","本人偏好對照") if k in q},
           "choice":choice,"url":q.get("影片",{}).get("網址",""),"stage":stage,"answers":st,
           "next":st["step"],"previous":len(history),"token":digest(st["plans"][st["slot"]])}
    candidate=folder/("03-"+uuid.uuid4().hex+".xlsx")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        arg=Path(tmp)/"event.json"
        arg.write_text(json.dumps(dict(member=member,input=str(progress),output=str(candidate),event=event),
                                  ensure_ascii=False,default=str))
        subprocess.run([os.environ.get("CODEX_PRIMARY_RUNTIME_NODE","node"),
                        str(Path(__file__).with_name("family03_book.mjs")),str(arg)],check=True,capture_output=True)
    log=calc.reader_module().read_xlsx(candidate).sheets["選擇歷程"].rows
    if len(log)!=len(history)+1 or log[-1]["事件識別"]!=event_id:
        raise ValueError("進度回讀與本次選擇不符")
    return {"status":"FAMILY03_PROGRESS_WRITEBACK_REQUIRED","本人":member,"檔名":progress.name,
            "原檔摘要":revision,"新檔摘要":sha256(candidate.read_bytes()).hexdigest(),"候選檔":str(candidate),
            "事件識別":event_id,
            "讀回入口":{"action":"progress_receipt","event_id":event_id,"source_revision":revision},
            "保存步驟":"核對本人雲端原檔摘要，備份、原 ID 更新，下載核對後再呼叫選單 03 續答。"}

