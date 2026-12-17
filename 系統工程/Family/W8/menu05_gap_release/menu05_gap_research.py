"""Menu 05 public facts and portfolio comparison. No write or trade path."""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

RELEASE = "Family.Menu05.GapResearch.v1.1.20"
ROLES = {"core": "主軸", "satellite": "衛星", "small": "零星"}
CONCLUSIONS = {
    "WORTH_COMPARING": "值得比較",
    "INTENTIONAL_TILT": "只是有意識地加重，並非分散",
    "NO_ADDITION": "目前不必新增",
    "INSUFFICIENT": "資料不足",
}
INTENTS = {"understand", "fill_gap", "compare", "allocation", "deployment"}
BASES = {"equity": "股票部位", "household": "整戶"}
SYMBOL = re.compile(r"(?:[A-Z][A-Z0-9.^_-]{0,14}|[0-9]{4,6}[A-Z]?(?:\.TWO?)?)\Z")
TAIWAN = re.compile(r"([0-9]{4,6}[A-Z]?)(?:\.(TW|TWO))?\Z")
VENUES = {"TW": "TWSE", "XTAI": "TWSE", "TWO": "TPEX", "ROCO": "TPEX",
          "NASDAQGS": "NASDAQ", "XNAS": "NASDAQ", "NYSEARCA": "ARCX", "XNYS": "NYSE"}
ONE = Decimal(1)
ZERO = Decimal(0)


def _number(value):
    try:
        value = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _fraction(value):
    number = _number(value)
    return number if number is not None and ZERO <= number <= ONE else None


def _date(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _symbol(value):
    return isinstance(value, str) and SYMBOL.fullmatch(value) is not None


def _venue(value, venues=VENUES):
    key = re.sub(r"[^A-Z0-9]", "", _text(value).upper())
    return venues.get(key, key)


def listing_policy():
    return json.loads(Path(__file__).with_name("VALU_product_identity.json").read_text(encoding="utf-8"))


def research_tickers(tickers, policy):
    retired = set(policy["active_selection"]["retired_tickers"])
    listing = policy["listing"]
    alias = policy["market_data"]["yahoo_symbol"].upper()
    current, history = [], []
    for ticker in tickers:
        if ticker.split(".", 1)[0] in retired:
            history.append(ticker)
        else:
            current.append(listing["ticker"] if ticker == alias else ticker)
    return list(dict.fromkeys(current)), history


def _matches_active_listing(product, policy):
    symbol = product["ticker"].split(".", 1)[0]
    listing = policy["listing"]
    if symbol != listing["ticker"]:
        return True
    return (
        product["listing"] == (listing["ticker"], _venue(listing["exchange"]), listing["currency"])
        and product["isin"] == policy["isin"]
    )


def listing_notice(policy, retired):
    listing = policy["listing"]
    return {
        "retired_requested_tickers": retired,
        "current_listing": {"ticker": listing["ticker"], "venue": listing["exchange"],
                            "currency": listing["currency"], "isin": policy["isin"]},
        "message": f"現行研究使用 {listing['ticker']} 倫敦美元掛牌。舊掛牌的持倉及成交依帳本原樣辨識。",
    }


def _source(value, kinds, today):
    if not isinstance(value, dict) or value.get("kind") not in kinds:
        return False
    as_of = _date(value.get("as_of"))
    url = _text(value.get("url"))
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return bool(as_of and as_of <= today and parsed.scheme == "https"
                and parsed.hostname and not parsed.username and not parsed.password
                and _text(value.get("name")) and _text(value.get("scope")))


def _listing(ticker, venue, currency):
    taiwan = TAIWAN.fullmatch(ticker)
    if taiwan:
        symbol, suffix = taiwan.groups()
        if suffix and (VENUES[suffix] != venue or currency != "TWD"):
            return None
        if venue in {"TWSE", "TPEX"} and currency != "TWD":
            return None
        ticker = symbol
    return ticker, venue, currency


_DENOM_GAP = "缺整檔基金占比，不能判斷整戶升降"


def _denominator(raw):
    # Legacy research_facts uses portfolio by default. Never infer a whole
    # fund from an explicit sleeve, even when its weights sum to one.
    value = _text(raw.get("denominator", "portfolio"))
    if value.casefold() in {"portfolio", "fund", "whole_fund", "total_fund", "total_portfolio",
                            "fund_total", "entire_fund", "full_fund", "整檔基金", "整檔", "全基金"}:
        return "portfolio"
    return value or "unknown"


def _whole(metric):
    return bool(metric) and metric.get("denominator", "portfolio") == "portfolio"


def _composition(raw, today, *, issuer):
    if not isinstance(raw, dict) or raw.get("coverage") not in {"complete", "partial"}:
        return None
    source = raw.get("source")
    kinds = {"issuer", "exchange"} if issuer else {"issuer", "index_provider", "exchange"}
    if not _source(source, kinds, today) or not _text(raw.get("scheme")):
        return None
    weights = raw.get("weights")
    if not isinstance(weights, dict) or not weights:
        return None
    values = {k: _fraction(v) for k, v in weights.items()}
    if any(not _text(k) or v is None for k, v in values.items()):
        return None
    total = sum(values.values(), ZERO)
    if total > ONE or (raw["coverage"] == "complete" and total != ONE):
        return None
    return {"source": source, "coverage": raw["coverage"],
            "denominator": _denominator(raw),
            "scheme": raw["scheme"], "weights": values}


def _product(row, today, venues):
    if not isinstance(row, dict):
        return None
    ticker, venue, currency = row.get("ticker"), _venue(row.get("venue"), venues), _text(row.get("currency"))
    kind, universe = row.get("kind"), row.get("universe")
    identity, method = row.get("identity_source"), row.get("method_source")
    if (not _symbol(ticker) or not venue or not re.fullmatch(r"[A-Z]{3}", currency)
            or kind not in {"etf", "stock", "index", "other"}
            or not _source(identity, {"issuer", "exchange", "regulator", "index_provider"}, today)
            or (kind == "index" and identity["kind"] != "index_provider")):
        return None
    listing = _listing(ticker, venue, currency)
    if not listing:
        return None
    verified_method = _source(method, {"issuer", "regulator", "index_provider"}, today)
    aliases = {ticker}
    if TAIWAN.fullmatch(ticker) and venue in {"TWSE", "TPEX"}:
        code = listing[0]
        aliases.update((code, code + (".TW" if venue == "TWSE" else ".TWO")))
    aliases.update(alias for alias in (row.get("aliases") or ())
                   if _symbol(alias) and _listing(alias, venue, currency) == listing)
    exposures = row.get("exposures") or {}
    if not isinstance(exposures, dict):
        exposures = {}
    constituents = _composition(row.get("constituents"), today, issuer=kind == "etf")
    exposures = {dim: profile for dim in ("country", "sector", "factor")
                 if (profile := _composition(exposures.get(dim), today, issuer=kind == "etf"))}
    # An independently identified directly held company counts as 100% of itself.
    issuer_id = _text(row.get("issuer_id"))
    if kind == "stock" and issuer_id and _text(row.get("issuer_scheme")):
        constituents = {"source": identity, "coverage": "complete",
                        "scheme": row["issuer_scheme"], "weights": {issuer_id: ONE}}
    fund_ids = {_text(row.get("fund_id")), _text(row.get("isin"))} - {""}
    fund_id = next(iter(fund_ids)) if len(fund_ids) == 1 else ""
    fund_id = fund_id if kind == "etf" and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{10}", fund_id) else None
    terms = _terms(row.get("product_terms"), today)
    return {
        "listing": listing, "ticker": ticker, "aliases": aliases, "kind": kind,
        "fund_id": fund_id, "isin": fund_id,
        "market_quote": _quote(row.get("quote"), listing, today, venues),
        "exposure_objective": _objective(terms.get("exposure_objective")),
        "venue": venue, "currency": currency, "identity_source": identity,
        "method_source": method if verified_method else None,
        "index_id": _text(row.get("index_id")) if verified_method else "",
        "benchmark_index_id": _text(row.get("benchmark_index_id")) if verified_method else "",
        "strategy": _text(row.get("strategy")) if verified_method else "",
        "market_scope": _text(row.get("market_scope")) if verified_method else "",
        "universe": universe if verified_method and universe in {"broad", "region", "sector", "theme", "factor"} else None,
        "constituents": constituents, "exposures": exposures,
        "product_terms": terms,
        "performance": _performance(row.get("performance"), today),
    }


def _terms(raw, today):
    if (not isinstance(raw, dict)
            or not _source(raw.get("source"), {"issuer", "exchange", "regulator"}, today)):
        return {}
    return {key: raw[key] for key in (
        "annual_fee", "structure", "liquidity", "tracking_difference", "trading_cost",
        "comparison_basis", "bid_ask_spread", "tax_consideration", "concentration", "currency_risk", "facts", "source",
        "exposure_objective",
    ) if raw.get(key) is not None}


def _objective(raw):
    if not isinstance(raw, dict) or raw.get("reset") not in {"none", "daily", "weekly", "monthly"}:
        return None
    multiple = _number(raw.get("multiple"))
    if multiple is None or multiple == ZERO:
        return None
    return {"multiple": format(multiple.normalize(), "f"), "reset": raw["reset"]}


def _quote(raw, listing, today, venues):
    missing = {"state": "MISSING", "reason": "缺指定掛牌及交易幣別行情"}
    if not isinstance(raw, dict) or not _source(raw.get("source"), {"issuer", "exchange"}, today):
        return missing
    ticker, currency = raw.get("ticker"), raw.get("currency")
    if not _symbol(ticker) or _listing(ticker, _venue(raw.get("venue"), venues), currency) != listing:
        return missing
    # This path accepts a primary listing quote only. Provider aliases and
    # broker contracts must be normalized by their shared identity adapter.
    if raw.get("provider") not in {None, "", "issuer", "exchange"}:
        return missing
    # FX-normalized quotes and pence-priced records cannot silently stand in
    # for the trading-currency price of the chosen listing.
    if raw.get("unit", currency) != currency:
        return missing
    price = _number(raw.get("price"))
    if price is None or price <= ZERO:
        return missing
    return {"state": "VERIFIED", "price": str(price), "currency": currency, "source": raw["source"]}


def _performance(raw, today):
    if not isinstance(raw, dict) or not _source(
        raw.get("source"), {"issuer", "exchange", "regulator", "index_provider"}, today
    ):
        return None
    start, end = _date(raw.get("start")), _date(raw.get("end"))
    if (not start or not end or start >= end or end > today
            or not re.fullmatch(r"[A-Z]{3}", _text(raw.get("currency")))
            or raw.get("basis") not in {"total_return_net", "total_return_gross", "price_return"}):
        return None
    try:
        value = Decimal(str(raw.get("return_fraction")))
    except InvalidOperation:
        return None
    if not value.is_finite() or value < -1:
        return None
    return {key: raw[key] for key in ("start", "end", "currency", "basis", "source")} | {
        "return_fraction": str(value)
    }


def _performance_comparison(candidate, peer):
    left, right = candidate["performance"], peer["performance"]
    if not left or not right:
        return None
    keys = ("start", "end", "currency", "basis")
    if any(left[key] != right[key] for key in keys):
        return {"state": "INCOMPARABLE", "missing": "同期間、同幣別、同報酬口徑"}
    return {"state": "COMPARABLE_HISTORICAL", "candidate": left, "benchmark": right}


def _reconcile(rows, preferred):
    """Reconcile comparable observations per exposure key before either entry scores it."""
    if len(rows) < 2:
        return preferred
    product = dict(preferred, exposures=dict(preferred["exposures"]))
    for axis in ("issuer", "sector", "country", "factor"):
        profiles = [profile for row in rows if (profile := _profile(row, axis))]
        if not profiles:
            continue
        selected = _profile(preferred, axis) or profiles[0]
        # Keep same-date whole-fund evidence when a second source reports a sleeve.
        if not _whole(selected):
            selected = next((m for m in profiles if _whole(m)
                             and m["scheme"] == selected["scheme"]
                             and m["source"]["as_of"] == selected["source"]["as_of"]
                             and m["coverage"] == "complete"), selected)
        comparable = [m for m in profiles if _like(m, selected)]
        complete = any(m["coverage"] == "complete" for m in comparable)
        comparable.sort(key=lambda m: (m["coverage"] != "complete", json.dumps(m["source"], sort_keys=True)))
        merged = dict(comparable[0], weights={}, conflicts={})
        for key in sorted(set().union(*(m["weights"] for m in comparable))):
            observations = []
            for metric in comparable:
                value = _known(metric, key)
                if value is not None:
                    evidence = {"source": metric["source"], "weight": format(value.normalize(), "f")}
                    if evidence not in observations:
                        observations.append(evidence)
            observations.sort(key=lambda e: (json.dumps(e["source"], sort_keys=True), e["weight"]))
            values = {Decimal(e["weight"]) for e in observations}
            if len(values) == 1:
                merged["weights"][key] = values.pop()
            elif values:
                merged["conflicts"][key] = {"observations": observations,
                    "difference_pp": format(((max(values) - min(values)) * 100).normalize(), "f")}
        merged["coverage"] = "complete" if complete else "partial"
        if axis == "issuer":
            product["constituents"] = merged
        else:
            product["exposures"][axis] = merged
    return product


def _resolve(products, ticker, *, venue=None, currency=None):
    rows = [p for p in products if ticker in p["aliases"]
            and (not venue or venue == p["venue"]) and (not currency or currency == p["currency"])]
    if len({p["listing"] for p in rows}) == 1:
        return _reconcile(rows, rows[-1])
    return None


def _qualified_symbol(row):
    ticker = row.get("ticker")
    if not _symbol(ticker):
        return None
    venue = _venue(row.get("exchange_code"))
    if TAIWAN.fullmatch(ticker) and "." not in ticker and venue in {"TWSE", "TPEX"}:
        ticker += ".TW" if venue == "TWSE" else ".TWO"
    return ticker


def _private_bases(snapshot, identity, target_reader, venues):
    tables = snapshot.get("tables", {})
    entries = tables.get("portfolio_instrument", [])
    current = []
    for ticker in identity.holdings_tickers(snapshot, limit=None):
        matching = [row for row in entries if row.get("ticker") == ticker]
        listings = {(_qualified_symbol(row), _venue(row.get("exchange_code"), venues),
                     _text(row.get("quote_currency"))) for row in matching}
        if len(listings) != 1 or not all(next(iter(listings))):
            current.append({"unresolved": True})
            continue
        symbol, venue, currency = next(iter(listings))
        if identity.holding_match(snapshot, symbol) is True:
            current.append({"ticker": symbol, "venue": venue, "currency": currency, "weight": None})
        else:
            current.append({"unresolved": True})
    approved = target_reader(snapshot) if target_reader else None
    target = {"origin": "formal_target", "label": "本戶正式目標", "scope": "household",
              "positions": [], "missing": ["已核准正式目標來源"]}
    if approved:
        positions = []
        for row in approved["lines"]:
            weight = str(Decimal(row["weight_units"]) / 1_000_000)
            if _text(row.get("asset_type")).upper() in {"CASH", "現金"}:
                positions.append({"kind": "cash", "weight": weight})
            else:
                positions.append({
                    "ticker": _qualified_symbol({"ticker": row["ticker"], "exchange_code": row["exchange"]}),
                    "venue": _venue(row["exchange"], venues), "currency": row["currency"], "weight": weight,
                })
        target.update(version=approved["version"], as_of=approved["confirmed_at_utc"],
                      missing=[], positions=positions)
    return [
        {"origin": "current_holdings", "label": "本戶現有持倉", "scope": "unknown",
         "positions": current, "missing": ["同一估值口徑的完整權重"] if current else ["本戶有效持倉"]},
        target,
    ]


def _profile(product, dimension):
    if dimension == "issuer":
        return product["constituents"]
    return product["exposures"].get(dimension)


def _like(a, b):
    return (a and b and a["scheme"] == b["scheme"]
            and a["source"]["as_of"] == b["source"]["as_of"]
            and a.get("denominator", "portfolio") == b.get("denominator", "portfolio"))


def _overlap(a, b):
    left, right = a["constituents"], b["constituents"]
    if not left or not right:
        return {"state": "MISSING", "need": "同口徑基金成分或官方公司識別"}
    # Direct equity identity is not a reporting-date-dependent fund composition.
    direct = a["kind"] == "stock" or b["kind"] == "stock"
    if left["scheme"] != right["scheme"] or (not direct and not _like(left, right)):
        return {"state": "INCOMPARABLE", "need": "同日期、同公司識別口徑的成分資料"}
    shared = left["weights"].keys() & right["weights"].keys()
    value = sum((min(left["weights"][company], right["weights"][company]) for company in shared), ZERO)
    exact = (left["coverage"] == right["coverage"] == "complete"
             and not left.get("conflicts") and not right.get("conflicts"))
    return {"state": "EXACT" if exact else "LOWER_BOUND",
            "fraction": str(value), "known_company_count": len(shared),
            "left_source": left["source"], "right_source": right["source"],
            "precision_limit": None if exact else "僅為已知下界，未披露成分仍未知"}


def _known(metric, code):
    if code in metric.get("conflicts", {}):
        return None
    if code in metric["weights"]:
        return metric["weights"][code]
    return ZERO if metric["coverage"] == "complete" else None


def _dated_profile(reference, metric, product, dimension):
    if dimension == "issuer" and product["kind"] == "stock":
        return metric and reference["scheme"] == metric["scheme"]
    return _like(reference, metric)


def _baseline_exposure(basis, peers, dimension, code):
    if basis["scope"] not in BASES or not peers:
        return None
    cash = [row for row in basis["positions"] if row.get("kind") == "cash"]
    if len(peers) + len(cash) != len(basis["positions"]):
        return None
    weights = [_fraction(row.get("weight")) for row, _ in peers]
    weights.extend(_fraction(row.get("weight")) for row in cash)
    if None in weights or sum(weights, ZERO) != ONE:
        return None
    by_listing = {product["listing"] for _, product in peers}
    if len(by_listing) != len(peers):
        return None  # An alias in a supplied basis is not a second holding.
    metrics = [_profile(product, dimension) for _, product in peers]
    if basis["scope"] == "household" and not all(map(_whole, metrics)):
        return None
    reference = next((metric for metric, (_, p) in zip(metrics, peers)
                      if metric and (dimension != "issuer" or p["kind"] != "stock")), metrics[0])
    if (not reference or not all(_dated_profile(reference, m, p, dimension)
                                and m["coverage"] == "complete" for m, (_, p) in zip(metrics, peers))):
        return None
    levels = [_known(metric, code) for metric in metrics]
    if None in levels:
        return None
    level = sum((weight * exposure for weight, exposure in zip(weights, levels)), ZERO)
    return {"fraction": str(level), "scope": basis["scope"], "scope_label": BASES[basis["scope"]],
            "as_of": reference["source"]["as_of"], "scheme": reference["scheme"]}, weights, levels, reference


def _scenario(basis, peers, candidate, dimension, code, scenario, baseline):
    if not scenario or scenario.get("weight") is None:
        return None, None
    if basis["scope"] == "household" and any(
            not _whole(_profile(p, dimension)) for p in [candidate, *(p for _, p in peers)]):
        return None, _DENOM_GAP
    if not baseline:
        return None, "完整同日期、同分類及同分母的基準成分與權重"
    before_info, weights, existing, reference = baseline
    cp = _profile(candidate, dimension)
    if not _dated_profile(reference, cp, candidate, dimension) or cp["coverage"] != "complete":
        return None, "同日期、同分類及完整的候選曝險"
    level = _known(cp, code)
    if level is None:
        return None, "候選曝險待核"
    before = Decimal(before_info["fraction"])
    size = scenario["weight"]
    if scenario["kind"] == "new_money":
        after = before * (ONE - size) + level * size
    else:
        source = [i for i, (row, p) in enumerate(peers)
                  if scenario.get("from_ticker") in (row["ticker"], p["ticker"])
                  or scenario.get("from_ticker") in p["aliases"]]
        if len(source) != 1 or weights[source[0]] < size:
            return None, "明確的挪用標的及足夠的原權重"
        after = before + size * (level - existing[source[0]])
    return {"scope": basis["scope"], "scope_label": BASES[basis["scope"]], "assumption": scenario["kind"],
            "assumed_weight": str(size), "from_ticker": scenario.get("from_ticker"),
            "before": str(before), "after": str(after),
            "percentage_point_change": format(((after - before) * 100).normalize(), "f"),
            "as_of": reference["source"]["as_of"], "scheme": reference["scheme"],
            **({"baseline_amount": str(scenario["baseline_amount"]),
                "contribution_amount": str(scenario["amount"])} if scenario.get("amount") is not None else {})}, None


def _relation(candidate, peer):
    if candidate["listing"] == peer["listing"]:
        return "SAME_LISTING"
    if candidate["fund_id"] and candidate["fund_id"] == peer["fund_id"]:
        return "SAME_FUND_DIFFERENT_LISTING"
    candidate_benchmark = candidate["benchmark_index_id"] or candidate["index_id"]
    peer_benchmark = peer["benchmark_index_id"] or peer["index_id"]
    if not candidate_benchmark or candidate_benchmark != peer_benchmark:
        return "DIFFERENT_OR_UNVERIFIED_INDEX"
    left, right = candidate["exposure_objective"], peer["exposure_objective"]
    if left != right and (_nonstandard_objective(left) or _nonstandard_objective(right)):
        return "SAME_BENCHMARK_DIFFERENT_EXPOSURE"
    if candidate["index_id"] and candidate["index_id"] == peer["index_id"]:
        return "SAME_INDEX"
    return "DIFFERENT_OR_UNVERIFIED_INDEX"


def _nonstandard_objective(objective):
    return bool(objective and (objective["multiple"] != "1" or objective["reset"] != "none"))


def _role(candidate, requested, bases, products):
    if _nonstandard_objective(candidate["exposure_objective"]):
        return requested if requested in {"satellite", "small"} else None
    if requested in ROLES:
        return requested
    if candidate["universe"] == "region":
        for basis in bases:
            for row in basis["positions"]:
                peer = _resolve(products, row.get("ticker"), venue=row.get("venue"), currency=row.get("currency"))
                if peer and peer["universe"] == "broad":
                    return "satellite"
    if candidate["universe"] in {"broad", "region"}:
        return "core"
    if candidate["kind"] == "stock" or candidate["universe"] == "theme":
        return "small"
    return "satellite" if candidate["universe"] in {"sector", "factor"} else None


def _requires_broad_market(gap):
    description = gap.get("description", "")
    return (gap.get("role") == "core"
            or any(term in description for term in ("大盤", "廣泛分散", "不要單一產業")))


def _sector_request(gap):
    if _requires_broad_market(gap):
        return None
    if gap.get("dimension") == "sector" and gap.get("key"):
        return gap["key"]
    words = gap.get("description", "")
    if "科技" in words and ("衛星" in words or gap.get("role") == "satellite"):
        return "TECH"
    return None


def _breadth_reason(product, gap):
    sector = _sector_request(gap)
    if sector and gap.get("direction") != "decrease" and _discovery_criteria(gap):
        profile = product["exposures"].get("sector")
        weights = profile["weights"] if profile else {}
        aliases = {"TECH", "TECHNOLOGY", "INFORMATION_TECHNOLOGY", "資訊科技", "科技"} if sector == "TECH" else {sector}
        if product["universe"] != "sector" or not any(weights.get(key, ZERO) > ZERO for key in aliases):
            return "官方範圍與曝險資料未確認為指定產業的 ETF。"
        return None
    if not _requires_broad_market(gap):
        return None
    if product["kind"] == "etf" and product["universe"] in {"broad", "region"}:
        return None
    if product["universe"] == "sector":
        return "官方投資範圍集中於單一產業，不能代替大盤。"
    if product["universe"] is None and product["kind"] == "etf":
        return "缺少可確認跨產業投資範圍的官方資料。"
    return "這項商品無法提供本次要求的大盤曝險。"


def _assessment(candidate, basis, products, gap, scenario, role):
    peers = []
    for row in basis["positions"]:
        product = _resolve(products, row.get("ticker"), venue=row.get("venue"), currency=row.get("currency"))
        if product:
            peers.append((row, product))
    pairs = []
    for _, peer in peers:
        relation = _relation(candidate, peer)
        pairs.append({"ticker": peer["ticker"], "relation": relation,
                      "overlap": _overlap(candidate, peer),
                      "product_comparison": {"candidate": candidate["product_terms"],
                                             "benchmark": peer["product_terms"]} if relation == "SAME_INDEX" else None,
                      "historical_return": _performance_comparison(candidate, peer)})
    dim, code = gap.get("dimension"), gap.get("key")
    baseline = _baseline_exposure(basis, peers, dim, code) if dim and code else None
    quantitative, needed = _scenario(basis, peers, candidate, dim, code, scenario, baseline) if dim and code else (None, None)
    cp = _profile(candidate, dim)
    own = [_profile(p, dim) for _, p in peers]
    pending = bool(dim and code and basis["scope"] == "household"
                   and not all(map(_whole, [cp, *own])))
    comparable = not pending and bool(cp and own and len(own) == len(basis["positions"]) and all(_like(cp, p) for p in own))
    base_levels = [_known(p, code) for p in own] if comparable else []
    if dim != "issuer" and comparable and any(p["coverage"] != "complete" for p in [cp, *own]):
        comparable = False
        base_levels = []
    level = _known(cp, code) if cp else None
    incomplete = not comparable or level is None or None in base_levels
    if incomplete:
        direction = "UNKNOWN"
    elif level > max(base_levels):
        direction = "INCREASE"
    elif level < min(base_levels):
        direction = "DECREASE"
    elif all(level == other for other in base_levels):
        direction = "UNCHANGED"
    else:
        direction = "DEPENDS_ON_WEIGHTS_OR_FUNDING_SOURCE"
    if quantitative:
        difference = Decimal(quantitative["percentage_point_change"])
        direction = "INCREASE" if difference > 0 else "DECREASE" if difference < 0 else "UNCHANGED"
    requested = gap.get("direction", "increase").upper()
    comparisons = {p["relation"] for p in pairs}
    qualitative_gap = bool(gap.get("description") and dim and code)
    added = "需要指定比較維度與基準" if not qualitative_gap else "待核候選及基準的同口徑曝險"
    next_step = needed or ("候選及比較基準同日期、同分類的實際曝險" if incomplete else None)
    conflicts = []
    for asset in [candidate, *(p for _, p in peers)]:
        metric = _profile(asset, dim)
        detail = (metric or {}).get("conflicts", {}).get(code)
        if detail:
            conflict = dict(detail, ticker=asset["ticker"], venue=asset["venue"], currency=asset["currency"],
                            dimension=dim, key=code, scheme=metric["scheme"], denominator=metric["denominator"])
            if conflict not in conflicts:
                conflicts.append(conflict)
    if conflicts:
        state = "INSUFFICIENT"
        reports = []
        for conflict in conflicts:
            observations = [
                f"{e['source']['name']}（{e['source']['as_of']}，{e['source']['url']}）"
                f"{format((Decimal(e['weight']) * 100).normalize(), 'f')}%"
                for e in conflict["observations"]]
            reports.append(f"{conflict['ticker']} {code} 權重待核：" + "、".join(observations)
                           + f"，相差 {conflict['difference_pp']} 個百分點")
        added = "；".join(reports)
        next_step = added
    elif pending:
        state, added, next_step = "INSUFFICIENT", _DENOM_GAP, _DENOM_GAP
    elif "SAME_LISTING" in comparisons:
        state, added, next_step = "NO_ADDITION", "同一掛牌，既有曝險；也可單純研究這檔。", None
    elif "SAME_FUND_DIFFERENT_LISTING" in comparisons:
        state, added, next_step = "NO_ADDITION", "基金級別相同，新增掛牌不增加底層分散；行情各用原掛牌與交易幣別。", None
    elif "SAME_BENCHMARK_DIFFERENT_EXPOSURE" in comparisons:
        state, added, next_step = "NO_ADDITION", "基準相同，倍數或重設週期不同，無法當成同等主軸替代；單日倍數不代表長期報酬倍數。", None
    elif "SAME_INDEX" in comparisons:
        state, added = "NO_ADDITION", "相同指數不增加底層分散；依成本、追蹤、流動性及結構比較替換。"
        next_step = None
    elif reason := _breadth_reason(candidate, gap):
        state = "INSUFFICIENT" if candidate["kind"] == "etf" and not candidate["universe"] else "NO_ADDITION"
        added, next_step = reason, reason if state == "INSUFFICIENT" else None
    elif role == "core" and (candidate["kind"] == "stock" or candidate["universe"] in {"sector", "theme", "factor"}):
        state, added, next_step = "NO_ADDITION", "單一公司、產業或主題無法提供此處要求的大盤核心曝險。", None
    elif direction in {"UNCHANGED", "DECREASE" if requested == "INCREASE" else "INCREASE"}:
        state, added, next_step = "NO_ADDITION", "已核對的曝險沒有往所需方向改變。", None
    elif direction == requested and qualitative_gap:
        already_exposed = any(value > ZERO for value in base_levels if value is not None)
        purposeful_tilt = gap.get("purpose") == "tilt" or (role == "satellite" and dim == "sector" and already_exposed)
        state = "INTENTIONAL_TILT" if purposeful_tilt and requested == "INCREASE" else "WORTH_COMPARING"
        added = ("已存在的曝險增加，須說明集中代價。" if purposeful_tilt and requested == "INCREASE" else
                 "已知曝險朝指定缺口方向改變；同類候選仍須比較各自成本和集中。")
    else:
        state = "INSUFFICIENT"
        if not qualitative_gap:
            next_step = "先說希望改善的曝險或功能"
        elif not next_step:
            next_step = "說明權重或資金來源，確定曝險變化方向"
    reported = []
    if pending:
        for asset, metric in zip([candidate, *(p for _, p in peers)], [cp, *own]):
            if metric and code in metric["weights"]:
                reported.append(dict(ticker=asset["ticker"], source=metric["source"],
                                     denominator=metric.get("denominator", "portfolio"),
                                     key=code, weight=str(metric["weights"][code])))
    return {**({"reported_exposures": reported} if pending else {}), "basis": basis["origin"], "basis_label": basis["label"], "scope": basis["scope"],
            "source_conflicts": conflicts, "overlap": pairs, "adds": added, "replacement_candidate": "SAME_INDEX" in comparisons, "conclusion": state,
            "conclusion_text": CONCLUSIONS[state], "next_evidence": next_step,
            "qualitative_exposure": direction, "calculation": quantitative,
            "baseline_exposure": baseline[0] if baseline else None}


def _basis(raw):
    if not isinstance(raw, dict) or raw.get("scope") not in BASES or raw.get("origin") not in {"user_specified", "general_market"}:
        raise ValueError("INVALID_MENU05_BASELINE")
    members = raw.get("positions")
    if not isinstance(members, list) or not 1 <= len(members) <= 30:
        raise ValueError("INVALID_MENU05_BASELINE_POSITIONS")
    symbols = set()
    clean = []
    by_amount = any(isinstance(row, dict) and row.get("amount") is not None for row in members)
    for row in members:
        if not isinstance(row, dict):
            raise ValueError("INVALID_MENU05_BASELINE_TICKER")
        cash = row.get("kind") == "cash"
        ticker = None if cash else row.get("ticker")
        if (not cash and not _symbol(ticker)) or ticker in symbols:
            raise ValueError("INVALID_MENU05_BASELINE_TICKER")
        symbols.add(ticker)
        if by_amount:
            value = _number(row.get("amount"))
            if value is None or value < ZERO or row.get("weight") is not None:
                raise ValueError("INVALID_MENU05_BASELINE_AMOUNT")
        else:
            value = _fraction(row.get("weight"))
            if row.get("weight") is not None and value is None:
                raise ValueError("INVALID_MENU05_BASELINE_WEIGHT")
        if cash and raw["scope"] == "equity":
            if not by_amount:
                raise ValueError("INVALID_MENU05_EQUITY_CASH_WEIGHT")
            continue
        clean.append({"kind": "cash", "weight": value} if cash else {"ticker": ticker, "weight": value})
    if by_amount:
        total = sum((row["weight"] for row in clean), ZERO)
        if total <= ZERO:
            raise ValueError("INVALID_MENU05_BASELINE_AMOUNT")
        # The inputs are amounts in one currency. Derive the final residual
        # from 1 so normalization of repeating fractions adds up exactly.
        for row in clean:
            row["weight"] /= total
        clean[-1]["weight"] = ONE - sum((row["weight"] for row in clean[:-1]), ZERO)
    for row in clean:
        if row["weight"] is not None:
            row["weight"] = str(row["weight"])
    return {"origin": raw["origin"], "scope": raw["scope"], "positions": clean,
            "label": ("使用者指定的假設組合" if raw["origin"] == "user_specified" else "一般大盤對照"),
            "missing": []}


# Public search vocabulary. Household text and arbitrary classification labels stay local.
MARKETS = {"ex_us": "非美已開發及新興市場", "developed_ex_us": "非美已開發市場",
           "emerging": "新興市場"}
PARTS = {"ex_us": {"developed_ex_us", "emerging"}, "developed_ex_us": {"developed_ex_us"},
         "emerging": {"emerging"}}


def _discovery_criteria(gap):
    market = gap.get("market")
    if not market:
        words = gap.get("description", "")
        market = next((code for term, code in (("美國以外", "ex_us"), ("非美", "ex_us"),
                      ("新興市場", "emerging"), ("已開發市場", "developed_ex_us")) if term in words), None)
        if market == "ex_us" and "已開發" in words and "新興" not in words:
            market = "developed_ex_us"
    if not market:
        return {}
    return {"asset_class": "equity_etf", "market": market,
            "breadth": "across_markets", "single_fund": gap.get("single_fund", "一檔" in gap.get("description", "")),
            "purpose": gap.get("purpose", "expand")}


def _exposure_label(gap, criteria):
    code = gap.get("key")
    if gap.get("dimension") == "sector":
        return {"TECH": "科技", "TECHNOLOGY": "科技", "INFORMATION_TECHNOLOGY": "資訊科技"}.get(code, code or "產業")
    if gap.get("dimension") == "country" or not code:
        return MARKETS.get((code or "").lower(), "新興市場" if code == "EM" else code or MARKETS.get(criteria.get("market"), "地區"))
    return code


def _scope_fit(product, criteria, holdings, gap):
    scope = product["market_scope"]
    wanted = criteria["market"]
    actual = PARTS.get(scope, set())
    target = PARTS[wanted]
    fit = 0
    if (product["kind"] == "etf" and not _breadth_reason(product, gap)
            and not _nonstandard_objective(product["exposure_objective"])):
        if gap.get("direction") == "decrease":
            profile = _profile(product, gap.get("dimension"))
            level = _known(profile, gap.get("key")) if profile else None
            return (int(level is not None), ONE - level if level is not None else ZERO)
        if actual == target:
            fit = 3
        elif actual & target:
            fit = 2 if target <= actual else 1
    held = any((row.get("ticker"), row.get("venue"), row.get("currency")) == product["listing"]
               for row in holdings)
    duplicate_index = any(row.get("index_id") == product["index_id"] for row in holdings if row.get("index_id"))
    return fit, int(criteria["purpose"] == "tilt" or not (held or duplicate_index))


def _discover(products, criteria, bases, gap):
    holdings = [row for b in bases if b["origin"] in {"current_holdings", "user_specified"} for row in b["positions"]]
    holdings = [dict(row, index_id=peer["index_id"] if peer else None)
                for row in holdings for peer in [_resolve(products, row.get("ticker"),
                                               venue=row.get("venue"), currency=row.get("currency"))]]
    groups = {}
    for product in products:
        groups.setdefault(product["listing"], []).append(product)
    ranked = []
    for listing, rows in groups.items():
        product = _reconcile(rows, rows[0])
        if len({(r["market_scope"], r["universe"], r["isin"], r["kind"], r["index_id"]) for r in rows}) > 1:
            product = dict(product, market_scope="", universe=None)
        if criteria and gap.get("key") and (gap.get("market") or gap.get("dimension") != "country"):
            actual = PARTS.get(product["market_scope"])
            if product["kind"] != "etf" or not actual or not actual <= PARTS[criteria["market"]]:
                continue
        if criteria:
            rank = _scope_fit(product, criteria, holdings, gap)
        else:
            profile = _profile(product, gap.get("dimension"))
            level = _known(profile, gap.get("key")) if profile else None
            benefit = (level if gap.get("direction") != "decrease" else ONE - level) if level is not None else ZERO
            rank = (int(level is not None), benefit)
        ranked.append((rank, listing, product))
    # Compare published costs only inside a like-for-like cohort. Missing
    # fields, different conventions and conflicting tradeoffs remain ties.
    for key in {entry[0] for entry in ranked}:
        cohort = [entry for entry in ranked if entry[0] == key]
        terms = [entry[2]["product_terms"] for entry in cohort]
        comparable = (len(cohort) > 1 and len({entry[2]["index_id"] for entry in cohort}) == 1
                      and bool(cohort[0][2]["index_id"]) and all(terms)
                      and all(t.get("comparison_basis") == terms[0].get("comparison_basis") for t in terms)
                      and bool(terms[0].get("comparison_basis"))
                      and len({entry[2]["market_scope"] for entry in cohort}) == 1)
        metrics = []
        if comparable:
            for t in terms:
                values = [_number(t.get(field)) for field in ("annual_fee", "tracking_difference", "bid_ask_spread")]
                if None in values or values[0] < 0 or values[2] < 0:
                    break
                metrics.append((values[0], abs(values[1]), values[2]))
        for n, entry in enumerate(cohort):
            dominated = (len(metrics) == len(cohort) and any(
                all(a <= b for a, b in zip(other, metrics[n])) and other != metrics[n] for other in metrics))
            ranked[ranked.index(entry)] = (key + (int(not dominated),), entry[1], entry[2])
    ranked.sort(key=lambda entry: (-entry[0][0], -entry[0][1], -entry[0][2], entry[1]))
    return ranked


def _request(payload):
    allowed = {"intent", "tickers", "gap", "baseline", "scenario", "research_reason", "change_evidence"}
    if not isinstance(payload, dict) or payload.keys() - allowed or payload.get("intent") not in INTENTS:
        raise ValueError("INVALID_MENU05_REQUEST")
    tickers = payload.get("tickers", [])
    if (not isinstance(tickers, list) or len(tickers) > 8 or any(not _symbol(t) for t in tickers)
            or len(set(tickers)) != len(tickers)):
        raise ValueError("INVALID_CANDIDATE_TICKERS")
    gap = payload.get("gap") or {}
    if (not isinstance(gap, dict) or gap.keys() - {"description", "dimension", "key", "direction", "purpose", "role", "market", "single_fund"}
            or gap.get("dimension") not in {None, "country", "sector", "issuer", "factor"}
            or gap.get("market") not in {None, *MARKETS}
            or ("single_fund" in gap and not isinstance(gap["single_fund"], bool))
            or gap.get("direction", "increase") not in {"increase", "decrease"}
            or gap.get("purpose") not in {None, "expand", "tilt"}
            or gap.get("role") not in {None, *ROLES}
            or any(not isinstance(gap[k], str) or len(gap[k]) > 200 for k in ("description", "key") if k in gap)):
        raise ValueError("INVALID_MENU05_GAP")
    scenario = payload.get("scenario")
    if scenario is not None:
        if (not isinstance(scenario, dict)
                or scenario.keys() - {"kind", "weight", "from_ticker", "amount", "baseline_amount"}
                or scenario.get("kind") not in {"new_money", "from_holding"}):
            raise ValueError("INVALID_MENU05_SCENARIO")
        weight = _fraction(scenario.get("weight"))
        if scenario.get("weight") is not None and weight is None:
            raise ValueError("INVALID_MENU05_SCENARIO")
        if scenario.get("amount") is not None or scenario.get("baseline_amount") is not None:
            amount, original = _number(scenario.get("amount")), _number(scenario.get("baseline_amount"))
            if weight is not None or amount is None or original is None or amount < ZERO or original <= ZERO:
                raise ValueError("INVALID_MENU05_SCENARIO_AMOUNT")
            total = original + amount if scenario["kind"] == "new_money" else original
            if amount > total:
                raise ValueError("INVALID_MENU05_SCENARIO_AMOUNT")
            weight = amount / total
            scenario = scenario | {"amount": amount, "baseline_amount": original}
        if scenario["kind"] == "from_holding" and weight is not None and not _symbol(scenario.get("from_ticker")):
            raise ValueError("INVALID_MENU05_SCENARIO")
        scenario = scenario | {"weight": weight}
    baseline = _basis(payload["baseline"]) if payload.get("baseline") is not None else None
    return tickers, gap, scenario, baseline


def _get_facts(fetcher, request, today, venues, policy, limit=8):
    result = fetcher("research_facts", request, limit)
    if not isinstance(result, list) or len(result) > limit:
        raise ValueError("TRUSTED_MENU05_FACTS_REQUIRED")
    products = []
    listing = policy["listing"]
    for row in result:
        product = _product(row, today, venues)
        if not product or not _matches_active_listing(product, policy):
            continue
        if (product["ticker"] == listing["ticker"] and product["performance"]
                and product["performance"]["currency"] != listing["currency"]):
            product["performance"] = None
        products.append(product)
    return products


def _benchmark_gap(symbol, peer, candidate, dimension, code):
    if not peer:
        return f"{symbol} 缺少可確認掛牌的官方商品資料"
    if not dimension or not code:
        return None
    label = {"country": "地區", "sector": "產業", "factor": "因子", "issuer": "公司"}[dimension]
    metric = _profile(peer, dimension)
    if not metric or metric["coverage"] != "complete":
        return f"{symbol} 缺少完整的{label}曝險（{code}）"
    other = _profile(candidate, dimension)
    if not other or other["coverage"] != "complete":
        return f"{candidate['ticker']} 缺少完整的{label}曝險（{code}）"
    if other["scheme"] != metric["scheme"]:
        return f"{symbol} 與 {candidate['ticker']} 的{label}分類口徑不同"
    if not _dated_profile(metric, other, candidate, dimension):
        return f"{symbol} 與 {candidate['ticker']} 的{label}資料日期不同"
    return None


def run(payload, *, fetcher, read_snapshot, identity, target_reader=None):
    tickers, gap, scenario, baseline = _request(payload)
    intent = payload["intent"]
    output = {"release": RELEASE, "allocation_change": False, "trade_authorization": "NONE",
              "candidate_instruments": [], "research_only": True}
    policy = listing_policy()
    tickers, retired = research_tickers(tickers, policy)
    if retired:
        output.update(listing_notice(policy, retired))
        if not tickers:
            return dict(output, status="RESEARCH_SCOPE")
    if intent in {"allocation", "deployment"}:
        output["route"] = "03" if intent == "allocation" else "04"
    if intent == "fill_gap" and not _text(gap.get("description")):
        return dict(output, status="NEEDS_CRITERIA", question="你希望核心或整個組合補上哪一個缺口？")
    discover = not tickers and intent == "fill_gap"
    criteria = _discovery_criteria(gap) if discover else {}
    if discover and not criteria and not (gap.get("dimension") and gap.get("key")):
        return dict(output, status="NEEDS_CRITERIA", question="這個缺口要用哪一項地區、產業、公司或因子曝險來比較？")
    if not tickers and intent != "fill_gap":
        if output.get("route"):
            return dict(output, status="RESEARCH_SCOPE", message="05 提供標的研究。長期權重請用 03，本輪投入節奏請用 04。")
        return dict(output, status="NEEDS_CRITERIA", question="你想研究哪個標的？")
    request = {"tickers": tickers, "discover": not tickers,
               "dimension": gap.get("dimension"), "exposure_key": gap.get("key"),
               "role": gap.get("role"),
               "baseline_tickers": []}
    directional = discover and ("direction" in gap or bool(gap.get("dimension") and gap.get("key")))
    if discover:
        if criteria:
            request.update(criteria)
            if not (gap.get("dimension") and gap.get("key")):
                request["dimension"], request["exposure_key"] = "country", criteria["market"]
        if request["exposure_key"] not in MARKETS and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,31}", str(request["exposure_key"])):
            request["exposure_key"] = None
    if directional:
        request["direction"] = gap.get("direction", "increase")
        if criteria and request["direction"] == "decrease" and not gap.get("market") and gap.get("dimension") in (None, "country"):
            request["breadth"] = "across_markets"
            request.pop("market", None)  # The exposure to reduce is not a search universe.
    if fetcher is None:
        return dict(output, status="TOOL_FETCH_REQUIRED", operation="research_facts",
                    public_query=request, next_evidence="發行人、交易所或指數公司資料")
    today = datetime.now(timezone.utc).date()
    venues = VENUES | {_venue(alias): policy["listing"]["exchange"] for alias in policy["listing_aliases"]}
    products = _get_facts(fetcher, request, today, venues, policy, limit=16)
    try:
        snapshot = read_snapshot() if read_snapshot else None
    except (FileNotFoundError, TimeoutError):
        if not discover:
            raise
        snapshot = None
    bases = _private_bases(snapshot, identity, target_reader, venues) if snapshot is not None else []
    if baseline:
        bases.append(baseline)
    retired_symbols = set(policy["active_selection"]["retired_tickers"])
    supplied_candidates = [product for product in products
                           if product["ticker"].split(".", 1)[0] not in retired_symbols]
    # Look up each authorized listing individually without sending quantities,
    # weights, household identity, or a portfolio description to search.
    lookups = set()
    public_symbols = {row["ticker"] for row in baseline["positions"] if row.get("ticker")} if baseline else set()
    if discover:
        supplied_candidates = [p for p in supplied_candidates if public_symbols.isdisjoint(p["aliases"])]
    lookup_bases = bases if not discover else [b for b in bases if b is baseline]
    for basis in lookup_bases:
        for row in basis["positions"]:
            symbol = row.get("ticker")
            if not symbol or symbol in lookups or symbol.split(".", 1)[0] in retired_symbols:
                continue
            peer = _resolve(products, symbol, venue=row.get("venue"), currency=row.get("currency"))
            if peer and (not discover or not supplied_candidates or any(
                    not _benchmark_gap(symbol, peer, p, gap.get("dimension"), gap.get("key"))
                    for p in supplied_candidates)):
                continue
            lookups.add(symbol)
            facts = _get_facts(fetcher, {"tickers": [symbol]}, today, venues, policy, limit=4)
            products.extend(p for p in facts if symbol in p["aliases"])
    candidate_requests = tickers or [p["ticker"] for p in supplied_candidates
                                    if p["ticker"] not in request["baseline_tickers"]]
    ranked = _discover(supplied_candidates, criteria, bases, gap) if discover else []
    if discover:
        candidates = [(p["ticker"], p) for _, _, p in (ranked if directional else ranked[:8])]
    else:
        candidates = [(symbol, _resolve(supplied_candidates, symbol)) for symbol in candidate_requests[:8]]
    seen = set()
    for ticker, candidate in candidates:
        if not candidate:
            output["candidate_instruments"].append({
                "ticker": ticker, "role": None, "conclusion": "INSUFFICIENT",
                "conclusion_text": CONCLUSIONS["INSUFFICIENT"],
                "next_evidence": "正式掛牌、幣別及商品身分；無法確認是否為同一檔",
            })
            continue
        if candidate["listing"] in seen:
            continue
        seen.add(candidate["listing"])
        role = _role(candidate, gap.get("role"), bases, products)
        assessments = [_assessment(candidate, b, products, gap, scenario, role)
                       for b in bases if b["positions"]]
        for assessment in assessments:
            if assessment.get("calculation"):
                assessment["calculation"]["exposure_label"] = _exposure_label(gap, criteria)
        if discover and baseline and baseline["positions"]:
            public_assessment = next(a for a in assessments if a["basis"] == baseline["origin"])
            if public_assessment["source_conflicts"]:
                public_assessment["benchmark_gap"] = public_assessment["adds"]
            elif public_assessment.get("next_evidence") == _DENOM_GAP:
                public_assessment["benchmark_gap"] = _DENOM_GAP
            elif not public_assessment["calculation"]:
                needs = [_benchmark_gap(symbol, _resolve(products, symbol), candidate,
                                        gap.get("dimension"), gap.get("key")) for symbol in sorted(public_symbols)]
                details = "、".join(need for need in needs if need)
                if details:
                    public_assessment.update(benchmark_gap=details, next_evidence=details)
        missing = []
        if not candidate["method_source"] or (not candidate["index_id"] and not candidate["strategy"]):
            missing.append("官方追蹤指數、研究策略或公開業務資料")
        if not candidate["product_terms"]:
            missing.append("成本、流動性、集中及與產品相關的風險")
        reason = _text(payload.get("research_reason"))
        invalidation = _text(payload.get("change_evidence"))
        if role == "small" and not (reason and invalidation):
            missing.append("研究理由及會改變判斷的證據")
        if assessments:
            outcomes = {evaluation["conclusion"] for evaluation in assessments}
            state = next(iter(outcomes)) if len(outcomes) == 1 else "INSUFFICIENT"
        elif intent == "understand" and candidate["method_source"]:
            state = "WORTH_COMPARING"
        else:
            state = "INSUFFICIENT"
        if missing and state in {"WORTH_COMPARING", "INTENTIONAL_TILT"} and intent != "understand":
            state = "INSUFFICIENT"
        evidence = [candidate["identity_source"]]
        if candidate["method_source"]:
            evidence.append(candidate["method_source"])
        for profile in [candidate["constituents"], *candidate["exposures"].values()]:
            if profile and profile["source"] not in evidence:
                evidence.append(profile["source"])
        term_source = candidate["product_terms"].get("source")
        if term_source and term_source not in evidence:
            evidence.append(term_source)
        item = {
            "ticker": candidate["ticker"], "requested_ticker": ticker,
            "venue": candidate["venue"], "currency": candidate["currency"],
            "fund_id": candidate["fund_id"], "market_quote": candidate["market_quote"],
            "exposure_objective": candidate["exposure_objective"],
            "index_id": candidate["index_id"], "benchmark_index_id": candidate["benchmark_index_id"],
            "strategy": candidate["strategy"],
            "market_scope": candidate["market_scope"],
            "exposures": {axis: {"source": profile["source"], "coverage": profile["coverage"],
                                 "scheme": profile["scheme"], "denominator": profile["denominator"], "source_conflicts": profile.get("conflicts", {}),
                                 "weights": {k: str(v) for k, v in profile["weights"].items()}}
                          for axis, profile in candidate["exposures"].items()},
            "role": ROLES.get(role), "role_is_contextual": True,
            "adds": [a["adds"] for a in assessments] or ["按公開資料研究用途；需要比較基準才能判定新增曝險。"],
            "comparisons": assessments, "tradeoffs": candidate["product_terms"],
            "research_reason": reason or None, "change_evidence": invalidation or None,
            "unknowns": missing, "conclusion": state, "conclusion_text": CONCLUSIONS[state],
            "next_evidence": (missing[0] if missing else next(
                (a["next_evidence"] for a in assessments if a["next_evidence"]), None
            ) or ("指定一個一般大盤或自己的比較基準" if not assessments else "分別核對兩種基準的用途"))
            if state == "INSUFFICIENT" else None,
            "evidence": evidence,
        }
        if snapshot is not None:
            if ticker == policy["listing"]["ticker"]:
                positions = bases[0]["positions"]
                held = any((p.get("ticker"), p.get("venue"), p.get("currency")) == candidate["listing"]
                           for p in positions)
                if not held and any(p.get("unresolved") for p in positions):
                    held = None
            else:
                held = identity.holding_match(snapshot, ticker)
            item["held_in_current_portfolio"] = held
            if held is None:
                item["holding_comparison_message"] = "無法確認是否為同一檔"
        output["candidate_instruments"].append(item)
    if discover and not directional and not criteria and ranked:
        best = ranked[0][0]
        leaders = [p["ticker"] for rank, _, p in ranked[:8] if rank == best and rank[0]]
        output.update(research_first=leaders, verified_candidate_count=len(ranked),
                      research_summary=("先研究" + "、".join(leaders) + "，官方曝險資料最符合本次方向。")
                      if leaders else "候選缺可比的官方曝險資料。")
    if criteria:
        market_name = MARKETS[criteria["market"]]
        broad_request = _requires_broad_market(gap)
        first = ranked[0][0] if ranked else None
        leaders = [p["ticker"] for score, _, p in ranked[:8] if score == first and score[0] == 3]
        output["verified_candidate_count"] = len(ranked)
        output["research_first"] = leaders
        output["research_summary"] = (
            "先研究" + "、".join(leaders) + "，因為官方範圍符合" + MARKETS[criteria["market"]]
            + "，一檔即可涵蓋。" if leaders else ("這次找到的候選裡，沒有符合你要求的" + market_name + "大盤 ETF。"
                                if broad_request else "目前已取得的官方資料尚無法確認有一檔完整符合。"))
        if leaders and _sector_request(gap):
            output["research_summary"] = "先研究" + "、".join(leaders) + "，官方範圍符合指定地區與產業衛星用途。"
        if leaders and first[1] == 0:
            output["research_summary"] += "本戶已有相同商品或指數，增加的是原有曝險。"
        for item, (_, _, product) in zip(output["candidate_instruments"], ranked):
            scope = product["market_scope"]
            if product["method_source"]:
                item["scope_evidence"] = product["method_source"]
            item["research_use"] = ("適合研究" + MARKETS[scope]) if scope in MARKETS else "待補官方投資範圍"
            if reason := _breadth_reason(product, gap):
                item["research_use"] = reason
                if not item["comparisons"]:
                    item["adds"] = [reason]
                    item["conclusion"] = "NO_ADDITION" if product["universe"] else "INSUFFICIENT"
                    item["conclusion_text"] = CONCLUSIONS[item["conclusion"]]
            if scope not in MARKETS:
                item["next_evidence"] = "發行人或指數公司的正式投資範圍"
            if item.get("held_in_current_portfolio"):
                item["holding_comparison_message"] = "本戶已持有；再增加會加重原部位。"
            elif not any(a["qualitative_exposure"] != "UNKNOWN" and a["basis"] == "current_holdings"
                         for a in item["comparisons"]):
                item["holding_comparison_message"] = "尚未確認與你現有持倉的重疊"
    output["bases"] = [{key: basis.get(key) for key in ("origin", "label", "scope", "version", "as_of", "missing", "positions")}
                       for basis in bases]
    if not output["candidate_instruments"]:
        output.update(conclusion="INSUFFICIENT", conclusion_text=CONCLUSIONS["INSUFFICIENT"],
                      next_evidence="有官方來源、能對應指定缺口的候選")
    elif all(x["conclusion"] == "NO_ADDITION" for x in output["candidate_instruments"]):
        output.update(conclusion="NO_ADDITION", conclusion_text=CONCLUSIONS["NO_ADDITION"])
    if directional:
        requested = gap.get("direction", "increase").upper()
        allowed = {"WORTH_COMPARING", "INTENTIONAL_TILT"}
        origin = "current_holdings" if read_snapshot else baseline["origin"] if baseline else None
        leaders, others = [], []
        uncertain = False
        benchmark_gaps = []
        for item in output["candidate_instruments"]:
            assessment = next((a for a in item["comparisons"] if a["basis"] == origin), {})
            if assessment.get("benchmark_gap"):
                benchmark_gaps.append(assessment["benchmark_gap"])
            calc = assessment.get("calculation")
            if (calc and assessment["qualitative_exposure"] == requested
                    and assessment["conclusion"] in allowed and not item["unknowns"]):
                leaders.append((item, calc))
            else:
                others.append(item)
                uncertain |= not calc or (assessment.get("qualitative_exposure") == requested and bool(item["unknowns"]))
        output["verified_candidate_count"] = len(ranked)
        output["candidate_instruments"] = ([i for i, _ in leaders] + others)[:8]
        output["research_first"] = []
        if leaders:
            winner, calc = leaders[0]
            output["research_first"] = [winner["ticker"]]
            label = _exposure_label(gap, criteria)
            subject = {"current_holdings": "依本戶本輪資料", "general_market": "依一般大盤對照"}.get(origin, "依本次假設")
            move = "降到" if requested == "DECREASE" else "升到"
            before, after = (format((Decimal(calc[k]) * 100).normalize(), "f") for k in ("before", "after"))
            change = format(abs(Decimal(calc["percentage_point_change"])).normalize(), "f")
            delta = "減少" if requested == "DECREASE" else "增加"
            message = f"可先研究{winner['ticker']}；{subject}，{label}比重由 {before}% {move} {after}%，{delta} {change} 個百分點。"
        elif benchmark_gaps:
            message = "目前只能比較商品本身的曝險。" + "。".join(dict.fromkeys(benchmark_gaps)) + "，組合變化待核。"
        elif uncertain:
            message = "目前只能比較商品本身的曝險，缺少同口徑的組合或資金資料，組合變化待核。"
        else:
            message = "這次找到的候選沒有一檔能達到你要的方向。"
        output["research_summary"] = message
        output["conclusion_text"] = message
    return dict(output, status="RESEARCH_EVIDENCE")
