"""Read-only, buy-and-hold replay of whole-account targets at U.S. closes."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo
import json

MILLION = 1_000_000
STARTING_VALUE = Decimal(MILLION)
ONE = Decimal(1)
CAPTION = "以新台幣 100 萬作比較。把今天選的配置放回歷史，這是歷史試算，並非你當時的績效或未來預測。"
CLOSES = {"US": ("America/New_York", "16:00"), "LSE": ("Europe/London", "16:35"),
          "TPEX": ("Asia/Taipei", "13:30"), "TWSE": ("Asia/Taipei", "13:30"), "FX_TW": ("Asia/Taipei", "17:00")}
BASES = {"total_return": "含息與分割調整", "price": "價格報酬（未含息）", "fx": "匯率",
         "cash": "名目本金"}


@lru_cache(maxsize=1)
def cases():
    return json.loads(Path(__file__).with_name("family03_household_stress_cases.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def public_history():
    return json.loads(Path(__file__).with_name("family03_household_stress_history.json").read_text(encoding="utf-8"))


def close_at(market, day, case):
    tz, hour = CLOSES[market]
    hour = case.get("early_closes", {}).get(market, {}).get(day, hour)
    return datetime.combine(date.fromisoformat(day), time.fromisoformat(hour), tzinfo=ZoneInfo(tz))


def days_for(case, calendars):
    first, last = case["start"], case["end"]
    supported_from, supported_to, sessions = calendars[case["calendar"]]
    if not supported_from <= first <= last <= supported_to or first not in sessions or last not in sessions:
        raise ValueError("案例起訖與正式美股交易日曆不符")
    return sorted(day for day in sessions if first <= day <= last)


def observed(bar, expected, cutoff, case):
    raw = bar["rows"].get(expected)
    if raw is None:
        return None
    available = close_at(bar["calendar"], expected, case)
    if isinstance(raw, list):
        try:
            raw, quote_time = raw
            quote_at = datetime.fromisoformat(quote_time)
            if quote_at.utcoffset() is None:
                return None
            available = max(available, quote_at)
        except (TypeError, ValueError):
            return None
    if available > cutoff or isinstance(raw, bool):
        return None
    try:
        value = Decimal(str(raw))
    except (ArithmeticError, ValueError):
        return None
    if not value.is_finite() or value <= 0:
        return None
    return expected, value, available.isoformat()


def merge_asset_history(assets, supplements, calendars, case):
    """Merge verified quotes by session without mutating the packaged history."""
    for key, supplement in supplements.items():
        if not isinstance(supplement, dict) or not isinstance(key, str):
            continue
        parts = key.split("|")
        if len(parts) != 3:
            continue
        listing, market, currency = parts
        original = assets.get(key)
        if (market not in calendars or market not in CLOSES or supplement.get("calendar") != market
                or supplement.get("listing", listing) != listing or supplement.get("currency", currency) != currency
                or not supplement.get("source") or not isinstance(supplement.get("rows"), dict)
                or supplement.get("basis") not in ("price", "total_return")):
            continue
        if original and (original["basis"] != supplement["basis"] or original["calendar"] != market):
            continue
        # Price-only bars can be raw or split-adjusted. The same source contract
        # may be reused; different sources must declare the same adjustment.
        if original and original["basis"] == "price":
            adjustment = original.get("price_adjustment")
            supplied = supplement.get("price_adjustment")
            if supplied != adjustment and (supplied or supplement["source"] != original["source"]):
                continue
            if not adjustment and supplement["source"] != original["source"]:
                continue
        merged = dict(original or supplement)
        rows = dict(original["rows"]) if original else {}
        audit = dict(merged.get("supplement_audit", {}))
        for day in supplement["rows"]:
            if day not in calendars[market][2]:
                continue
            cutoff = close_at(case["calendar"], day, case)
            point = observed(supplement, day, cutoff, case)
            if not point:
                continue
            prior = observed(original, day, cutoff, case) if original else None
            evidence = {"來源": supplement["source"], "可用時間": point[2], "補件價格": str(point[1])}
            if prior:
                if prior[1] != point[1]:
                    audit[day] = {**evidence, "處理": "價格衝突，保留原價", "原價": str(prior[1]),
                                  "原來源": original["source"]}
                continue
            rows[day] = supplement["rows"][day]
            audit[day] = {**evidence, "處理": "補缺"}
        merged["rows"] = rows
        if audit:
            merged["supplement_audit"] = audit
        assets[key] = merged


def series_for(bar, dates, case, calendars, *, absent, cache, cache_key):
    if cache_key in cache:
        return cache[cache_key]
    points, gaps = {}, []
    if (not bar or bar.get("calendar") not in calendars or bar["calendar"] not in CLOSES
            or not isinstance(bar.get("rows"), dict) or not bar.get("source")):
        return points, [{"日期": dates[0], "迄日": dates[-1], "原因": absent}]
    market = bar["calendar"]
    first, through, sessions = calendars[market]
    for day in dates:
        cutoff = close_at(case["calendar"], day, case)
        if not first <= day <= through:
            gaps.append({"日期": day, "原因": "交易或匯率發布日曆待核"})
            continue
        candidates = (date.fromisoformat(day) - timedelta(days=offset) for offset in range(15))
        expected = next((d for point in candidates if (d := point.isoformat()) in sessions
                         and close_at(market, d, case) <= cutoff), None)
        if not expected:
            gaps.append({"日期": day, "原因": "無可用的已完成交易或匯率發布日"})
            continue
        if bar.get("listed_from") and expected < bar["listed_from"]:
            gaps.append({"日期": day, "來源日期": expected, "原因": "當時尚未上市"})
            continue
        record = observed(bar, expected, cutoff, case)
        if record is None:
            gaps.append({"日期": day, "來源日期": expected,
                         "原因": "應公布匯率缺漏或觀測時間未核" if bar["basis"] == "fx" else "開市缺正式收盤或收盤時間未核"})
        else:
            points[day] = record
    cache[cache_key] = points, gaps
    return points, gaps


def scalar_points(dates):
    return {day: (day, ONE, None) for day in dates}


def money(value):
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def pct(value):
    return float((value * 100).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def describe(point):
    if point is None:
        return None
    day, value, available = point
    return {"觀測日": day, "數值": float(value), "可用時間": available}


def asset_key(part):
    return f"{part['listing']}|{part['calendar']}|{part['currency']}"


def leg_value(part, dates, case, calendars, data, cache):
    ticker, listing, currency, kind = (part[k] for k in ("ticker", "listing", "currency", "kind"))
    key = asset_key(part)
    holding = data.get("assets", {}).get(key)
    if not part["verified"]:
        price, missing = {}, [{"日期": dates[0], "原因": "標的、掛牌、幣別或資產類別待核"}]
    elif part["calendar"] == "TPEX" and holding and (
            holding.get("calendar") != "TPEX" or holding.get("currency", currency) != currency
            or holding.get("listing", listing) != listing or holding.get("ticker", ticker) != ticker):
        price, missing = {}, [{"日期": dates[0], "原因": "上櫃行情的掛牌、市場、標的或幣別與部位不符"}]
    elif part.get("listed_from") and dates[-1] < part["listed_from"] and kind != "CASH":
        price, missing = {}, [{"日期": dates[0], "原因": "當時尚未上市",
                               "上市起日": part["listed_from"]}]
    elif kind == "CASH":
        price, missing = scalar_points(dates), []
    elif part["calendar"] == "TPEX" and "TPEX" not in calendars:
        price, missing = {}, [{"日期": dates[0], "迄日": dates[-1], "原因": "缺台灣上櫃交易日曆"}]
    else:
        if holding and (holding.get("basis") not in ("total_return", "price")
                        or holding.get("calendar") != part["calendar"]):
            holding = None
        if holding and part.get("listed_from"):
            holding = {**holding, "listed_from": max(
                holding.get("listed_from", ""), part["listed_from"])}
        price, missing = series_for(holding, dates, case, calendars,
                                    absent="無此掛牌的已核歷史價格",
                                    cache=cache, cache_key=key)
    fx = data.get("fx", {}).get(currency)
    if currency == "TWD":
        rates, fx_gaps = scalar_points(dates), []
    elif currency and part["verified"]:
        if fx and fx.get("basis") != "fx":
            fx = None
        rates, fx_gaps = series_for(fx, dates, case, calendars,
                                    absent=f"無 {currency} 對台幣的已核匯率或發布日曆",
                                    cache=cache, cache_key=("fx", currency))
    else:
        rates, fx_gaps = {}, []
    first, last = dates[0], dates[-1]
    initial = Decimal(part["units"])
    basis = "cash" if kind == "CASH" else holding["basis"] if holding and price else None
    details = {
        "標的": ticker, "掛牌": listing, "市場": part["calendar"], "幣別": currency,
        "資產": kind, "整戶比重百分比": pct(initial / MILLION),
        "期初台幣": money(initial), "報酬口徑": BASES.get(basis),
        "價源": holding.get("source") if holding else None,
        "匯率來源": fx.get("source") if fx else "台幣比率固定為 1" if currency == "TWD" else None,
        "期初原幣價格": describe(price.get(first)), "期末原幣價格": describe(price.get(last)),
        "期初匯率": describe(rates.get(first)), "期末匯率": describe(rates.get(last)),
    }
    if holding and holding.get("supplement_audit"):
        details["行情補件明細"] = holding["supplement_audit"]
    gaps = [{**gap, "標的": ticker, "掛牌": listing, "幣別": currency}
            for gap in (*missing, *fx_gaps)]
    if first not in price or first not in rates:
        return {}, details, gaps, basis
    divisor = price[first][1] * rates[first][1]
    values = {day: initial * price[day][1] * rates[day][1] / divisor
              for day in dates if day in price and day in rates}
    if last in values:
        details["期末台幣"] = money(values[last])
        details["期末損益貢獻"] = money(values[last] - initial)
    return values, details, gaps, basis


def drawdown(values):
    peak_day, peak = next(iter(values.items()))
    high, low, loss = peak_day, peak_day, Decimal(0)
    for day, value in values.items():
        if value > peak:
            peak_day, peak = day, value
        decline = value / peak - ONE
        if decline < loss:
            high, low, loss = peak_day, day, decline
    return high, low, loss


def replay(group, dates, case, calendars, data, cache):
    row = {"代碼": group["id"], "名稱": group["name"], "配置識別": group.get("version"),
           "狀態": group.get("status", "缺資料")}
    positions = group.get("positions", ())
    if not positions:
        row["缺項"] = [{"原因": group["reason"]}] if group.get("reason") else []
        return row
    if (any(type(p["units"]) is not int or p["units"] <= 0 for p in positions)
            or sum(p["units"] for p in positions) != MILLION):
        return {**row, "狀態": "缺資料", "缺項": [{"原因": "整戶比重未達 100% 或格式不符"}]}
    row["整戶配置百分比"] = {
        label: pct(Decimal(sum(p["units"] for p in positions if p["kind"] == kind)) / MILLION)
        for kind, label in (("STOCK", "股票"), ("BOND", "債券"), ("CASH", "現金"), ("UNKNOWN", "待核"))
    }
    legs = [leg_value(p, dates, case, calendars, data, cache) for p in positions]
    row["部位"] = [leg[1] for leg in legs]
    row["缺項"] = [g for leg in legs for g in leg[2]]
    kinds = {leg[3] for leg in legs if leg[3] not in (None, "cash")}
    if len(kinds) == 1:
        row["報酬口徑"] = BASES[next(iter(kinds))]
    elif kinds:
        row["報酬口徑"] = "混合口徑，分開閱讀"
    else:
        row["報酬口徑"] = BASES["cash"] if all(p["kind"] == "CASH" for p in positions) else None
    values = {
        day: sum(leg[0][day] for leg in legs)
        for day in dates if all(day in leg[0] for leg in legs)
    }
    last = dates[-1]
    if last not in values:
        return row
    final_pnl = values[last] - STARTING_VALUE
    detail_sum = sum(Decimal(str(p["期末損益貢獻"])) for p in row["部位"])
    residual = money(Decimal(str(money(final_pnl))) - detail_sum)
    row.update({"期末金額": money(values[last]), "期末損益金額": money(final_pnl),
                "期末報酬百分比": pct(final_pnl / STARTING_VALUE)})
    if residual:
        row["期末部位四捨五入差額"] = residual
    if len(values) != len(dates):
        row.update({"狀態": "只有期末可算", "回撤狀態": "最大回撤資料不足"})
        return row
    high, low, loss = drawdown(values)
    row.update({"狀態": "完整可比較", "最大回撤百分比": pct(loss), "高點日期": high, "低點日期": low,
                "高點金額": money(values[high]), "低點金額": money(values[low]),
                "每日整戶估值": [{"日期": day, "美股收盤": close_at(case["calendar"], day, case).isoformat(),
                                  "台幣": money(value)} for day, value in values.items()]})
    return row


def present(case, rows):
    return {"代碼": case["id"], "案例": case["name"], "起日": case["start"], "迄日": case["end"],
            "基準交易日": case["calendar"], "市場背景": case["background"], "市場來源": case["sources"],
            "七組": rows, "結果統計": {s: sum(row["狀態"] == s for row in rows)
                                     for s in ("完整可比較", "只有期末可算", "缺資料", "無原配置")},
            "對照說明": "各組分列期末與途中回撤。報酬口徑不同時分開讀取，無直接差距或綜合排名。"}
