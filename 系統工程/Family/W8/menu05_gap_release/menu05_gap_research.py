"""Menu 05 public facts and portfolio comparison. No write or trade path."""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

RELEASE = "Family.Menu05.GapResearch.v1.1.1"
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


def _fraction(value):
    try:
        value = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() and ZERO <= value <= ONE else None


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
    return {
        "listing": listing, "ticker": ticker, "aliases": aliases, "kind": kind,
        "venue": venue, "currency": currency, "identity_source": identity, "isin": _text(row.get("isin")),
        "method_source": method if verified_method else None,
        "index_id": _text(row.get("index_id")) if verified_method else "",
        "strategy": _text(row.get("strategy")) if verified_method else "",
        "market_scope": _text(row.get("market_scope")) if verified_method else "",
        "universe": universe if verified_method and universe in {"broad", "region", "sector", "theme", "factor"} else None,
        "constituents": constituents, "exposures": exposures,
        "product_terms": _terms(row.get("product_terms"), today),
        "performance": _performance(row.get("performance"), today),
    }


def _terms(raw, today):
    if (not isinstance(raw, dict)
            or not _source(raw.get("source"), {"issuer", "exchange", "regulator"}, today)):
        return {}
    return {key: raw[key] for key in (
        "annual_fee", "structure", "liquidity", "tracking_difference", "trading_cost",
        "tax_consideration", "concentration", "currency_risk", "facts", "source",
    ) if raw.get(key) is not None}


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


def _resolve(products, ticker, *, venue=None, currency=None):
    found = {p["listing"]: p for p in products if ticker in p["aliases"]
             and (not venue or venue == p["venue"]) and (not currency or currency == p["currency"])}
    return next(iter(found.values())) if len(found) == 1 else None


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
        target.update(version=approved["version"], as_of=approved["confirmed_at_utc"], missing=[],
                      positions=[{
                          "ticker": _qualified_symbol({"ticker": row["ticker"], "exchange_code": row["exchange"]}),
                          "venue": _venue(row["exchange"], venues), "currency": row["currency"],
                          "weight": str(Decimal(row["weight_units"]) / 1_000_000),
                      } for row in approved["lines"]])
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
            and a["source"]["as_of"] == b["source"]["as_of"])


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
    exact = left["coverage"] == right["coverage"] == "complete"
    return {"state": "EXACT" if exact else "LOWER_BOUND",
            "fraction": str(value), "known_company_count": len(shared),
            "left_source": left["source"], "right_source": right["source"],
            "precision_limit": None if exact else "僅為已知下界，未披露成分仍未知"}


def _known(metric, code):
    if code in metric["weights"]:
        return metric["weights"][code]
    return ZERO if metric["coverage"] == "complete" else None


def _scenario(basis, peers, candidate, dimension, code, scenario):
    if not scenario or scenario.get("weight") is None:
        return None, None
    if basis["scope"] not in BASES or not peers or len(peers) != len(basis["positions"]):
        return None, "完整同分母的基準成分與權重"
    weights = [_fraction(row.get("weight")) for row, _ in peers]
    if None in weights or sum(weights, ZERO) != ONE:
        return None, "同一分母且合計 100% 的基準權重"
    cp = _profile(candidate, dimension)
    bp = [_profile(product, dimension) for _, product in peers]
    if not cp or not all(_like(cp, p) for p in bp):
        return None, "同日期、同分類的候選與基準曝險"
    if any(p["coverage"] != "complete" for p in [cp, *bp]):
        return None, "完整成分或完整比較維度的權重"
    existing = [_known(p, code) for p in bp]
    level = _known(cp, code)
    before = sum((w * existing[i] for i, w in enumerate(weights)), ZERO)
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
            "as_of": cp["source"]["as_of"], "scheme": cp["scheme"]}, None


def _role(candidate, requested, bases, products):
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


def _assessment(candidate, basis, products, gap, scenario, role):
    peers = []
    for row in basis["positions"]:
        product = _resolve(products, row.get("ticker"), venue=row.get("venue"), currency=row.get("currency"))
        if product:
            peers.append((row, product))
    pairs = []
    for _, peer in peers:
        relation = ("SAME_LISTING" if candidate["listing"] == peer["listing"] else
                    "SAME_INDEX" if candidate["index_id"] and candidate["index_id"] == peer["index_id"]
                    else "DIFFERENT_OR_UNVERIFIED_INDEX")
        pairs.append({"ticker": peer["ticker"], "relation": relation,
                      "overlap": _overlap(candidate, peer),
                      "product_comparison": {"candidate": candidate["product_terms"],
                                             "benchmark": peer["product_terms"]} if relation == "SAME_INDEX" else None,
                      "historical_return": _performance_comparison(candidate, peer)})
    dim, code = gap.get("dimension"), gap.get("key")
    quantitative, needed = _scenario(basis, peers, candidate, dim, code, scenario) if dim and code else (None, None)
    cp = _profile(candidate, dim)
    own = [_profile(p, dim) for _, p in peers]
    comparable = bool(cp and own and len(own) == len(basis["positions"]) and all(_like(cp, p) for p in own))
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
    if "SAME_LISTING" in comparisons:
        state, added, next_step = "NO_ADDITION", "同一掛牌，既有曝險；也可單純研究這檔。", None
    elif "SAME_INDEX" in comparisons:
        state, added = "NO_ADDITION", "相同指數曝險；如有成本、追蹤、流動性或結構優勢，可作替換候選。"
        next_step = None
    elif role == "core" and (candidate["kind"] == "stock" or candidate["universe"] in {"sector", "theme", "factor"}):
        state, added, next_step = "NO_ADDITION", "單一公司、產業或主題無法提供此處要求的大盤核心曝險。", None
    elif direction in {"UNCHANGED", "DECREASE" if requested == "INCREASE" else "INCREASE"}:
        state, added, next_step = "NO_ADDITION", "已核對的曝險沒有往所需方向改變。", None
    elif direction == requested and qualitative_gap:
        already_exposed = any(value > ZERO for value in base_levels if value is not None)
        purposeful_tilt = gap.get("purpose") == "tilt" or (role == "satellite" and dim == "sector" and already_exposed)
        state = "INTENTIONAL_TILT" if purposeful_tilt else "WORTH_COMPARING"
        added = ("已存在的曝險增加，須說明集中代價。" if purposeful_tilt else
                 "已知曝險朝指定缺口方向改變；同類候選仍須比較各自成本和集中。")
    else:
        state = "INSUFFICIENT"
        if not qualitative_gap:
            next_step = "先說希望改善的曝險或功能"
        elif not next_step:
            next_step = "說明權重或資金來源，確定曝險變化方向"
    return {"basis": basis["origin"], "basis_label": basis["label"], "scope": basis["scope"],
            "overlap": pairs, "adds": added, "replacement_candidate": "SAME_INDEX" in comparisons, "conclusion": state,
            "conclusion_text": CONCLUSIONS[state], "next_evidence": next_step,
            "qualitative_exposure": direction, "calculation": quantitative}


def _basis(raw):
    if not isinstance(raw, dict) or raw.get("scope") not in BASES or raw.get("origin") not in {"user_specified", "general_market"}:
        raise ValueError("INVALID_MENU05_BASELINE")
    members = raw.get("positions")
    if not isinstance(members, list) or not 1 <= len(members) <= 30:
        raise ValueError("INVALID_MENU05_BASELINE_POSITIONS")
    symbols = set()
    clean = []
    for row in members:
        if not isinstance(row, dict) or not _symbol(row.get("ticker")) or row["ticker"] in symbols:
            raise ValueError("INVALID_MENU05_BASELINE_TICKER")
        symbols.add(row["ticker"])
        weight = row.get("weight")
        if weight is not None and _fraction(weight) is None:
            raise ValueError("INVALID_MENU05_BASELINE_WEIGHT")
        clean.append({"ticker": row["ticker"], "weight": weight})
    return {"origin": raw["origin"], "scope": raw["scope"], "positions": clean,
            "label": ("使用者指定的假設組合" if raw["origin"] == "user_specified" else "一般大盤對照"),
            "missing": []}


def _request(payload):
    allowed = {"intent", "tickers", "gap", "baseline", "scenario", "research_reason", "change_evidence"}
    if not isinstance(payload, dict) or payload.keys() - allowed or payload.get("intent") not in INTENTS:
        raise ValueError("INVALID_MENU05_REQUEST")
    tickers = payload.get("tickers", [])
    if (not isinstance(tickers, list) or len(tickers) > 8 or any(not _symbol(t) for t in tickers)
            or len(set(tickers)) != len(tickers)):
        raise ValueError("INVALID_CANDIDATE_TICKERS")
    gap = payload.get("gap") or {}
    if (not isinstance(gap, dict) or gap.keys() - {"description", "dimension", "key", "direction", "purpose", "role"}
            or gap.get("dimension") not in {None, "country", "sector", "issuer", "factor"}
            or gap.get("direction", "increase") not in {"increase", "decrease"}
            or gap.get("purpose") not in {None, "expand", "tilt"}
            or gap.get("role") not in {None, *ROLES}
            or any(not isinstance(gap[k], str) or len(gap[k]) > 200 for k in ("description", "key") if k in gap)):
        raise ValueError("INVALID_MENU05_GAP")
    scenario = payload.get("scenario")
    if scenario is not None:
        if (not isinstance(scenario, dict) or scenario.keys() - {"kind", "weight", "from_ticker"}
                or scenario.get("kind") not in {"new_money", "from_holding"}
                or (scenario.get("weight") is not None and _fraction(scenario["weight"]) is None)
                or (scenario.get("kind") == "from_holding" and scenario.get("weight") is not None
                    and not _symbol(scenario.get("from_ticker")))):
            raise ValueError("INVALID_MENU05_SCENARIO")
        scenario = scenario | {"weight": _fraction(scenario.get("weight"))}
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
    if not tickers and intent == "fill_gap" and not (gap.get("dimension") and gap.get("key")):
        return dict(output, status="NEEDS_CRITERIA", question="這個缺口要用哪一項地區、產業、公司或因子曝險來比較？")
    if not tickers and intent != "fill_gap":
        if output.get("route"):
            return dict(output, status="RESEARCH_SCOPE", message="05 提供標的研究。長期權重請用 03，本輪投入節奏請用 04。")
        return dict(output, status="NEEDS_CRITERIA", question="你想研究哪個標的？")
    request = {"tickers": tickers, "discover": not tickers,
               "dimension": gap.get("dimension"), "exposure_key": gap.get("key"),
               "role": gap.get("role"),
               "baseline_tickers": research_tickers([x["ticker"] for x in baseline["positions"]], policy)[0]
               if baseline else []}
    if fetcher is None:
        return dict(output, status="TOOL_FETCH_REQUIRED", operation="research_facts",
                    public_query=request, next_evidence="發行人、交易所或指數公司資料")
    today = datetime.now(timezone.utc).date()
    venues = VENUES | {_venue(alias): policy["listing"]["exchange"] for alias in policy["listing_aliases"]}
    products = _get_facts(fetcher, request, today, venues, policy, limit=16)
    snapshot = read_snapshot() if read_snapshot else None
    bases = _private_bases(snapshot, identity, target_reader, venues) if snapshot is not None else []
    if baseline:
        bases.append(baseline)
    retired_symbols = set(policy["active_selection"]["retired_tickers"])
    supplied_candidates = [product for product in products
                           if product["ticker"].split(".", 1)[0] not in retired_symbols]
    # Look up each authorized listing individually without sending quantities,
    # weights, household identity, or a portfolio description to search.
    lookups = set()
    for basis in bases:
        for row in basis["positions"]:
            symbol = row.get("ticker")
            if (symbol and symbol.split(".", 1)[0] not in retired_symbols
                    and symbol not in lookups and not _resolve(
                products, symbol, venue=row.get("venue"), currency=row.get("currency")
            )):
                lookups.add(symbol)
                products.extend(_get_facts(fetcher, {"tickers": [symbol]}, today, venues, policy, limit=4))
    candidate_requests = tickers or [p["ticker"] for p in supplied_candidates
                                    if p["ticker"] not in request["baseline_tickers"]]
    seen = set()
    for ticker in candidate_requests[:8]:
        candidate = _resolve(supplied_candidates, ticker)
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
            "index_id": candidate["index_id"], "strategy": candidate["strategy"],
            "market_scope": candidate["market_scope"],
            "exposures": {axis: {"source": profile["source"], "coverage": profile["coverage"],
                                 "scheme": profile["scheme"],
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
    output["bases"] = [{key: basis.get(key) for key in ("origin", "label", "scope", "version", "as_of", "missing", "positions")}
                       for basis in bases]
    if not output["candidate_instruments"]:
        output.update(conclusion="INSUFFICIENT", conclusion_text=CONCLUSIONS["INSUFFICIENT"],
                      next_evidence="有官方來源、能對應指定缺口的候選")
    elif all(x["conclusion"] == "NO_ADDITION" for x in output["candidate_instruments"]):
        output.update(conclusion="NO_ADDITION", conclusion_text=CONCLUSIONS["NO_ADDITION"])
    return dict(output, status="RESEARCH_EVIDENCE")
