"""Read-only company, industry and geography exposure for a whole target."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from math import isfinite

# Verified company identities used in the existing Menu 03 exposure view.
COMPANY_IDS = {"2330": "TSMC", "2454": "MEDIATEK", "GOOG": "GOOGL"}
DIMENSIONS = {"HOLDING": "公司", "SECTOR": "產業", "GEO.COUNTRY": "國家", "GEO.REGION": "地區"}
FUND_BASES = {"% of fund", "% of fund (issuer 商品權重)", "% of net assets"}


def dimension(factor):
    return next((label for prefix, label in DIMENSIONS.items()
                 if factor.startswith(prefix + ".")), None)


def company_factor(symbol):
    return "HOLDING." + COMPANY_IDS.get(symbol, symbol)


def holding_id(factor):
    if not factor.startswith("HOLDING."):
        return factor
    return company_factor(factor.split(".", 1)[1])


def eligible(row):
    weight = row.get("Exposure_Weight")
    if (row.get("Data_Status") != "KNOWN" or row.get("Proxy_Status") != "NOT_USED"
            or row.get("Proxy_Ticker") or type(weight) not in (int, float)
            or not isfinite(weight) or not 0 <= weight <= 1 or not row.get("Source_URL")):
        return False
    try:
        date.fromisoformat(str(row.get("As_of_Date"))[:10])
    except ValueError:
        return False
    return True


def percent(value):
    return float(round(value, 6))


def calculate(preview, stock_weights, book, evaluated_at):
    metadata, definitions, rows = book
    defined = {holding_id(row["Exposure_ID"]): row for row in definitions}
    units = preview["每百萬單位"]
    stocks = {ticker: units[ticker] for ticker in stock_weights if ticker in units}
    evidence = defaultdict(list)
    issues = defaultdict(set)

    for row in rows:
        ticker, original = row["Ticker"], row["Exposure_ID"]
        factor = holding_id(original)
        category = dimension(factor)
        if (ticker not in stocks or factor not in defined or not category or factor.endswith(".UNKNOWN")):
            continue
        if not eligible(row) or str(row["As_of_Date"])[:10] > evaluated_at:
            issues[ticker, category].add("部分因子缺少可採用的日期、來源或權重")
            continue
        evidence[factor, ticker, original].append(row)

    totals = defaultdict(dict)
    holdings = defaultdict(list)
    separate = defaultdict(list)
    for (factor, ticker, original), candidates in sorted(evidence.items()):
        category = dimension(factor)
        direct = metadata.get(ticker, {}).get("資產類型") == "個股"
        accepted = defaultdict(list)
        for row in candidates:
            unit = row["Weight_Unit"]
            proof = {"標的": ticker, "原因子": original, "原權重": row["Exposure_Weight"], "原單位": unit,
                     "資料日期": str(row["As_of_Date"])[:10], "來源": row["Source_URL"],
                     "資料品質": row["Quality_Flag"]}
            quality = str(row.get("Quality_Flag") or "").split("|")
            if "FALLBACK_USED" in quality and not (direct and unit == "% of direct security"):
                issues[ticker, category].add("部分因子只有替代資料")
                continue
            if (unit in FUND_BASES and not direct) or (direct and unit == "% of direct security"):
                accepted[proof["資料日期"]].append(proof)
            else:
                separate[factor].append(proof)
                issues[ticker, category].add("另列無法換算為整戶比重的原始單位")
        if accepted:
            latest = accepted[max(accepted)]
            if len({row["原權重"] for row in latest}) != 1:
                issues[ticker, category].add("同日的權重證據不一致")
                separate[factor].extend(latest)
                continue
            holdings[factor, ticker].append((latest[0], latest))

    for (factor, ticker), components in sorted(holdings.items()):
        rate = sum(Decimal(str(proof["原權重"])) for proof, _ in components)
        if rate > 1:
            issues[ticker, dimension(factor)].add("同一因子的成分比例合計超出基金")
            continue
        proof = components[0][0]
        totals[factor][ticker] = {
            **proof, "原權重": float(rate),
            "整戶百分比": percent(Decimal(stocks[ticker]) * rate / 10_000),
            "來源明細": [row for _, sources in components for row in sources],
        }

    # Every verified individual stock contributes exactly once to its own company.
    for ticker, whole_units in sorted(stocks.items()):
        item = metadata.get(ticker, {})
        if item.get("資產類型") != "個股":
            continue
        factor = company_factor(ticker)
        totals[factor][ticker] = {"標的": ticker, "整戶百分比": percent(Decimal(whole_units)/10_000),
                                 "原權重": 1, "原單位": "% of direct security",
                                 "資料日期": evaluated_at, "來源": "本輪目標與 B 表個股識別",
                                 "識別來源": item.get("主要來源URL"),
                                 "名稱": item.get("正式名稱")}

    all_factors = sorted(totals.keys() | separate.keys())
    items = []
    covered = defaultdict(set)
    for factor in all_factors:
        contributions = list(totals[factor].values())
        category = dimension(factor)
        covered[category].update(totals[factor])
        if not contributions:
            status = "未涵蓋"
        elif set(totals[factor]) != set(stocks) or separate[factor] or any(
                issues[ticker, category] for ticker in totals[factor]):
            status = "已知至少"
        else:
            status = "已知"
        label = defined.get(factor, {}).get("曝險項目")
        if factor == "HOLDING.GOOGL":
            label = "Alphabet（GOOGL 與 GOOG）"
        if not label:
            label = next((part["名稱"] for part in contributions if part.get("名稱")), factor)
        items.append({"因子": factor, "類別": category, "名稱": label,
                      "整戶已知百分比": percent(sum(Decimal(str(row["整戶百分比"])) for row in contributions))
                      if contributions else None,
                      "涵蓋": status, "已知來源類型": "多標的重疊"
                      if sum(row["整戶百分比"] > 0 for row in contributions) > 1 else
                      "單一部位" if contributions else None,
                      "貢獻": contributions, "其他分母": separate[factor],
                      "未涵蓋標的": sorted(set(stocks) - totals[factor].keys())})
    return {
        "分母": "整戶目標，含保留現金及非股票部位",
        "涵蓋": [{"標的": ticker, "整戶目標百分比": percent(Decimal(value)/10_000),
                  "項目": {category: {"狀態": "有已知資料" if ticker in covered[category] else "未涵蓋",
                                    "說明": sorted(issues[ticker, category])}
                           for category in DIMENSIONS.values()}}
                 for ticker, value in sorted(stocks.items())],
        "項目": sorted(items, key=lambda item: (
            item["類別"], -(item["整戶已知百分比"] or 0), item["因子"])),
    }


def compare(before, after):
    original = {row["因子"]: row for row in before["項目"]}
    latest = {row["因子"]: row for row in after["項目"]}
    changes = []
    for factor in sorted(original.keys() | latest.keys()):
        old, new = original.get(factor, {}), latest.get(factor, {})
        old_weight = old.get("整戶已知百分比")
        new_weight = new.get("整戶已知百分比")
        if old == new:
            continue
        changes.append({"因子": factor, "名稱": (new or old)["名稱"],
                        "調整前": old or {"涵蓋": "未涵蓋"}, "調整後": new or {"涵蓋": "未涵蓋"},
                        "已知比重差百分點": percent(Decimal(str(new_weight)) - Decimal(str(old_weight)))
                        if old_weight is not None and new_weight is not None else None})
    return changes
