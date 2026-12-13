"""Menu 03 family-only historical preview. All weights are inside the equity sleeve."""
from collections import defaultdict
import csv
from datetime import date
import hashlib
from importlib import import_module
from io import StringIO
import json
from math import isfinite, sqrt
from pathlib import Path
from statistics import mean, stdev
import sys

ENGINE = Path(__file__).resolve().parents[2] / "C-配置決策引擎＋Mentor整合" / "正式Runtime"
HISTORY = Path(__file__).resolve().parents[3] / "data/market_history"
BOOK_ID = "1vbaPznrzrDwZ17AeLXSLJErMrXwxPl1-"
# These are listing identities, not inferred aliases for other exchanges.
USD_SERIES = {"VT":"VT", "VOO":"VOO", "QQQ":"QQQ", "VWRA":"VWRA.L",
              "GOOG":"GOOG", "DRAM":"DRAM","IBKR":"IBKR","ZTS":"ZTS","PPH":"PPH", "SMH":"SMH", "SOXX":"SOXX","NVDA":"NVDA","MSFT":"MSFT"}


def reader_module():
    sys.path.insert(0, str(ENGINE))
    try:
        reader = import_module("work2.benchmark_reader")
    finally:
        sys.path.pop(0)
    return reader


def _benchmark_sheets(path):
    reader = reader_module()
    if hashlib.sha256(path.read_bytes()).hexdigest() not in (reader.CURRENT_CLOSEOUT_SHA256, "b2459c875e35e2226add3d40d01104fab7840495400578f98fe335d62220332a"):
        raise ValueError("請核對更新後的 B 基準檔版本")
    return reader.read_xlsx(path).sheets


def workbook(path):
    sheets = _benchmark_sheets(path)
    return ({r["Ticker"]: r for r in sheets["Sheet1_標的績效基準資料"].rows},
            sheets["Sheet4_標的曝險基準資料"].rows)


def target_workbook(path):
    sheets = _benchmark_sheets(path)
    return ({row["Ticker"]: row for row in sheets["Sheet1_標的績效基準資料"].rows},
            sheets["Sheet3_曝險度項目定義"].rows, sheets["Sheet4_標的曝險基準資料"].rows)


# Approved Sheet4 holding units. Keep different denominators in separate groups.
HOLDING_BASES = {
    "% of fund": "% of fund",
    "% of fund (issuer 商品權重)": "% of fund",
    "% of market value": "% of market value",
    "% of net assets": "% of net assets",
    "% of portfolio": "% of portfolio",
    "% of portfolio market value": "% of portfolio market value",
}


ALPHABET_CLASSES = {"GOOG": "C", "GOOGL": "A"}
ALPHABET_FACTORS = {"HOLDING." + symbol for symbol in ALPHABET_CLASSES}


def alphabet_companies(by_id):
    groups = defaultdict(dict)
    for (item, basis), sources in by_id.items():
        if item not in ALPHABET_FACTORS:
            continue
        ticker = item.split(".")[1]
        for source, proof in sources.items():
            parts = groups[basis].setdefault(source, [])
            parts.append({**proof, "股別": ALPHABET_CLASSES[ticker], "交易代碼": ticker,
                          "持有方式": "直接" if proof["資料日期"] == "直接持股" else "間接"})
    result = []
    for basis, sources in sorted(groups.items()):
        if not sources:
            continue
        contributions = {
            source: {"股票桶占比百分點": round(sum(p["股票桶占比百分點"] for p in parts), 4),
                     "股別明細": sorted(parts, key=lambda p: p["股別"])}
            for source, parts in sorted(sources.items())
        }
        result.append({"項目": "HOLDING.GOOGL", "名稱": "Alphabet", "基準": basis,
                       "來自": contributions, "已知合計百分點": round(sum(
                           part["股票桶占比百分點"] for part in contributions.values()), 4)})
    return result


def exposure(weights, rows):
    by_id = defaultdict(dict)
    holding_sources = defaultdict(set)
    holding_names = defaultdict(set)
    historical = defaultdict(list)
    direct_holdings = []
    pending = []
    for row in rows:
        symbol, item = row["Ticker"], row["Exposure_ID"]
        unit, weight = row["Weight_Unit"], row["Exposure_Weight"]
        if (not weights.get(symbol) or row["Data_Status"] != "KNOWN"
                or not item.startswith(("HOLDING.", "SECTOR."))
                or item.endswith((".OTHER", ".UNKNOWN"))
                or row["Proxy_Status"] not in ("NOT_USED", "SELF")
                or isinstance(weight, bool) or not isinstance(weight, (int, float))
                or not isfinite(weight)):
            continue
        observed = str(row["As_of_Date"])[:10]
        quality = {flag.strip().upper() for flag in str(row.get("Quality_Flag") or "").split("|")}
        if "STALE" in quality:
            basis = HOLDING_BASES.get(unit, unit) if item.startswith("HOLDING.") else unit
            historical[item, basis].append({
                "標的": symbol, "資料日期": observed, "原權重": weight, "原單位": unit,
                "來源": row.get("Source_URL"), "資料品質": row.get("Quality_Flag"),
            })
            continue
        part = {"股票桶占比百分點": round(weights[symbol] * weight, 4), "資料日期": observed}
        if item.startswith("SECTOR."):
            by_id[item, unit][symbol] = part
            continue

        basis = HOLDING_BASES.get(unit)
        if basis is None or not 0 <= weight <= 1 or row.get("Proxy_Ticker"):
            continue
        if row["Proxy_Status"] == "SELF":
            if weight == 1 and observed == "直接持股":
                direct_holdings.append((item, basis, symbol))
            continue
        url = str(row.get("Source_URL") or "").strip()
        if not url or "FALLBACK_USED" in quality:
            continue
        try:
            date.fromisoformat(observed)
        except ValueError:
            continue
        holding_sources[item, symbol].add((basis, weight, observed, unit, url))
        if name := str(row.get("Exposure_Name") or "").strip():
            holding_names[item].add(name)

    for (item, symbol), sources in sorted(holding_sources.items()):
        ordered = sorted(sources, key=lambda source: (source[2], source[3], source[4], source[0], source[1]))
        evidence = [{"資料日期": observed, "原單位": unit, "來源": url, "原權重": weight}
                    for _, weight, observed, unit, url in ordered]
        if len({(basis, weight) for basis, weight, *_ in sources}) != 1:
            pending.append({"項目": item, "標的": symbol, "原因": "同一標的成分股權重或分母證據衝突",
                            "證據": evidence})
            continue
        basis, weight, observed, unit, url = ordered[-1]
        by_id[item, basis][symbol] = {
            "股票桶占比百分點": round(weights[symbol] * weight, 4), "資料日期": observed,
            "原單位": unit, "來源": url, "證據": evidence,
        }

    for item, basis, symbol in direct_holdings:
        parts = by_id.get((item, basis))
        if parts is None and ((item, basis) in historical or item in ALPHABET_FACTORS):
            parts = by_id[item, basis]
        if parts is not None and symbol not in parts and (item, symbol) not in holding_sources:
            parts[symbol] = {"股票桶占比百分點": round(weights[symbol], 4), "資料日期": "直接持股",
                             "原單位": "% of direct security", "來源": "方案直接持股"}
    labels = {item: min(names, key=lambda name: (
        not any("\u4e00" <= char <= "\u9fff" for char in name), len(name), name))
              for item, names in holding_names.items()}
    items = [{"項目": item, **({"名稱": labels[item]} if item in labels else {}),
              "基準": unit, "來自": parts,
              "已知合計百分點": round(sum(v["股票桶占比百分點"] for v in parts.values()), 4)}
             for (item, unit), parts in by_id.items() if len(parts) >= 2 and item not in ALPHABET_FACTORS]
    references = []
    for (item, basis), proofs in sorted(historical.items()):
        parts = by_id.get((item, basis), {})
        missing = sorted({proof["標的"] for proof in proofs} - parts.keys())
        references.append({"項目": item, "基準": basis, "歷史參考": proofs})
        if missing:
            pending.append({"項目": item, "基準": basis, "過期待補標的": missing, "來自": parts,
                            "已知合計百分點": round(sum(p["股票桶占比百分點"] for p in parts.values()), 4)
                            if parts else None, "原因": "部分成分已標過期，當輪待補"})
    companies = alphabet_companies(by_id)
    items.extend(row for row in companies if len(row["來自"]) >= 2)
    single_source = [row for row in companies if len(row["來自"]) == 1]
    return {**({"單一來源公司曝險": single_source} if single_source else {}),
            **({"歷史參考": references} if references else {}),
            "共同曝險": sorted(items, key=lambda r: -r["已知合計百分點"]),
            "範圍": "只列股票部位的已知共同曝險。各基金資料日可能不同，未列項目仍可能重疊。",
            **({"共同曝險待核": pending} if pending else {})}


def series(symbol, meta, *, with_basis=False):
    if symbol == "AVGV":
        path = Path(__file__).with_name("avgv_adjusted_close.csv")
        proof = path.with_name("avgv_history_source.json")
        if not path.is_file() or not proof.is_file():
            return (None, None) if with_basis else None
        data = path.read_bytes()
        origin = json.loads(proof.read_text(encoding="utf-8"))
        if hashlib.sha256(data).hexdigest() != origin["history_sha256"]:
            return (None, None) if with_basis else None
        values = {row["Date"]: float(row[origin["field"]])
                  for row in csv.DictReader(StringIO(data.decode("utf-8")))}
        result = (origin["currency"], values)
        basis = (origin["listing"], origin["currency"], origin["field"], origin.get("source"))
        return (result, basis) if with_basis else result
    if symbol == "0050":
        group, name, currency = "taiwan", "0050.TW", "TWD"
    elif symbol in ("2454","2330","00956"):
        group, name, currency = "taiwan", symbol+".TW", "TWD"
    elif symbol in USD_SERIES:
        group, name, currency = "global", USD_SERIES[symbol], "USD"
    else:
        return (None, None) if with_basis else None
    folder = HISTORY / group
    manifest = folder / "manifest.json"
    daily_file = folder / (name + ".csv")
    if not manifest.is_file() or not daily_file.is_file():
        return (None, None) if with_basis else None
    inventory = json.loads(manifest.read_text())
    entry = inventory["items"].get(name, {})
    if entry.get("status") != "OK":
        return (None, None) if with_basis else None
    inception = str(meta.get("成立日", ""))[:10]
    values = {}
    with daily_file.open() as stream:
        for row in csv.DictReader(stream):
            when = row["Date"]
            if when < inception or when > entry["latest_observation"]:
                continue
            try:
                value = float(row["Adj Close"])
            except (ValueError, TypeError):
                continue
            if value <= 0 or not isfinite(value) or when in values:
                return (None, None) if with_basis else None
            values[when] = value
    result = (currency, values) if values else None
    if not with_basis:
        return result
    source = inventory.get("data_source")
    basis = (name, currency, "Adj Close", source) if result and source else None
    return result, basis


def simulate(weights, series_by_asset):
    missing = [s for s in weights if not series_by_asset.get(s)]
    if missing:
        return {"狀態":"待補同一掛牌的還原行情", "標的":missing}
    if len({series_by_asset[s][0] for s in weights}) != 1:
        return {"狀態":"待換算相同幣別", "標的":list(weights)}
    prices = {s:series_by_asset[s][1] for s in weights}
    dates = sorted(set.intersection(*(set(v) for v in prices.values())))
    if len(dates) < 2:
        return {"狀態":"共同日期不足"}
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    if len(dates) < days / 365.25 * 200 or any(
            (date.fromisoformat(b)-date.fromisoformat(a)).days > 14 for a,b in zip(dates,dates[1:])):
        return {"狀態":"共同日資料不足以估算年化績效", "起日":dates[0], "迄日":dates[-1]}
    wealth = [sum(weights[s]/100 * prices[s][d]/prices[s][dates[0]] for s in weights) for d in dates]
    growth = wealth[-1] / wealth[0]
    ret = [b/a-1 for a,b in zip(wealth,wealth[1:])]
    peak = peak_at = bottom = 0
    dd = 0.0
    for i,val in enumerate(wealth):
        if val >= wealth[peak]:
            peak = i
        loss = 1-val/wealth[peak]
        if loss > dd:
            dd, peak_at, bottom = loss, peak, i
    recovery = next((dates[i] for i in range(bottom, len(dates)) if wealth[i]>=wealth[peak_at]), None)
    if days<365:
        return {"狀態":"共同紀錄未滿一年","起日":dates[0],"迄日":dates[-1],"共同觀察筆數":len(dates),
                "期間報酬率":growth-1,"最大回撤幅度":dd,"幣別":series_by_asset[next(iter(weights))][0]}
    cagr = growth**(365.25/days)-1
    vol = stdev(ret)
    downside = sqrt(mean(min(0, v)**2 for v in ret))
    return {"狀態":"歷史粗估", "起日":dates[0], "迄日":dates[-1], "共同觀察筆數":len(dates),
            "幣別":series_by_asset[next(iter(weights))][0],"期間報酬率":growth-1,
            "年化波動率":vol*sqrt(252), "年化報酬率":cagr,
            "最大回撤幅度":dd, "Sharpe":mean(ret)*sqrt(252)/vol if vol else None,
            "Sortino":mean(ret)*sqrt(252)/downside if downside else None,
            "Calmar":cagr/dd if dd else None, "回撤前高點":dates[peak_at] if dd else None,
            "回撤最低點":dates[bottom] if dd else None, "回到前高日期":recovery if dd else None,
            "回復天數":(date.fromisoformat(recovery)-date.fromisoformat(dates[peak_at])).days if dd and recovery else None,
            "口徑":"還原收盤價、期初配置後持有、未扣個人稅費。用共同交易日；Sharpe 無風險利率及 Sortino 門檻暫設零，年化按 252 日。"}


def common_currency(prices, verified_reader):
    """Normalize mixed USD and TWD prices using a verified comparison quote."""
    series = [data for data in prices.values() if data]
    if {currency for currency, _ in series} != {"USD", "TWD"}:
        return prices, None

    quote = verified_reader(("USDTWD",)).get("USDTWD") if verified_reader else None
    if not quote:
        return prices, {"狀態": "美元兌台幣匯率待補", "原因": "行情檔內缺少 USDTWD 日線"}

    fx = quote.get("series")
    reason = quote.get("error")
    if not reason and (not fx or fx[0] != "TWD_PER_USD"):
        reason = "匯率幣別或內容不符"
    if not reason and not quote.get("basis"):
        reason = "匯率行情來源未核對"
    if reason:
        return prices, {"狀態": "美元兌台幣匯率未通過核對", "原因": reason}

    rates = fx[1]
    common_days = set.intersection(*(set(values) for _, values in series))
    missing_days = sorted(common_days - rates.keys())
    if missing_days:
        return prices, {
            "狀態": "美元兌台幣匯率待補",
            "原因": "共同觀察日缺少 USDTWD 日線",
            "缺漏日期": missing_days,
        }

    normalized = prices.copy()
    for symbol, data in prices.items():
        if data and data[0] == "TWD":
            converted = {day: data[1][day] / rates[day] for day in common_days}
            if any(not isfinite(value) or value <= 0 for value in converted.values()):
                return prices, {"狀態": "美元兌台幣匯率未通過核對", "原因": "匯率換算後價格超出有效範圍"}
            normalized[symbol] = ("USD", converted)
    return normalized, None


def direct_exposures(symbols, individual, rows):
    rows=list(rows)
    if "PAWZ" in symbols:
        rows.append({"Ticker":"PAWZ","Exposure_ID":"HOLDING.ZTS","Data_Status":"KNOWN",
                     "Proxy_Status":"NOT_USED","Exposure_Weight":.0999,"Weight_Unit":"% of fund",
                     "As_of_Date":"2026-11-18","Source_URL":"https://www.proshares.com/our-etfs/strategic/pawz"})
    aliases={"2330":"TSMC","2454":"MEDIATEK"}
    for symbol in symbols & individual:
        if symbol in ALPHABET_CLASSES:
            rows.append({"Ticker": symbol, "Exposure_ID": "HOLDING." + symbol,
                         "Data_Status": "KNOWN", "Proxy_Status": "SELF", "Exposure_Weight": 1.0,
                         "Weight_Unit": "% of fund", "As_of_Date": "直接持股"})
            continue
        possible={"HOLDING."+symbol,"HOLDING."+aliases.get(symbol,symbol)}
        for item,unit in {(r["Exposure_ID"],r["Weight_Unit"]) for r in rows
                          if r["Ticker"] in symbols and r["Exposure_ID"] in possible}:
            rows.append({"Ticker":symbol,"Exposure_ID":item,"Data_Status":"KNOWN","Proxy_Status":"SELF",
                         "Exposure_Weight":1.0,"Weight_Unit":unit,"As_of_Date":"直接持股"})
    return rows
