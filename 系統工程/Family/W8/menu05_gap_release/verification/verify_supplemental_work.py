"""Exercise the six supplemental Menu 05 cases through four original Work entries.

Use the verified overlay's household entry files, the assembled Family runtime,
and the official lease module. No external fetches or real ledger are used.
"""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument("--entries-dir", required=True, type=Path)
cli.add_argument("--runtime-dir", required=True, type=Path)
cli.add_argument("--lease-dir", required=True, type=Path)
args = cli.parse_args()
sys.path[:0] = [str(args.entries_dir.resolve()), str(args.lease_dir.resolve())]
from family_conversation_lease import RECEIPT_HEADER as receipt_header
from arthur_menu_entry import ArthurWork
from joseph_menu_entry import JosephWork
from lilian_menu_entry import LilianWork
from mou_menu_entry import MOUWork

members = [ArthurWork, JosephWork, MOUWork, LilianWork]
runtime = args.runtime_dir.resolve()
exact = {}
counts = {}

def fixture(entries):
    instruments=[]
    positions=[]
    for i, (code, market, currency, observations) in enumerate(entries):
        instruments.append({'instrument_key':str(i),'ticker':code,
                            'exchange_code':market,'quote_currency':currency})
        positions.extend({'instrument_key':str(i),'account_key':account,
                          'quantity_decimal':qty,'as_of_utc':when}
                         for account, qty, when in observations)
    return {'tables':{'portfolio_instrument':instruments,'portfolio_position':positions}}

def source(kind, as_of="2026-12-07", scope="synthetic full issuer schedule"):
    return {"kind": kind, "name": "Synthetic evidence", "as_of": as_of,
            "scope": scope, "url": "https://example.invalid/research"}


def profile(weights, *, as_of="2026-12-07", coverage="complete", scheme="fixture"):
    return {"source": source("issuer", as_of), "coverage": coverage,
            "weights": weights, "scheme": scheme}


def fund(ticker, index, technology, *, venue="ARCX", currency="USD", universe="broad"):
    return {
        "ticker": ticker, "venue": venue, "currency": currency, "kind": "etf",
        "universe": universe, "index_id": index, "strategy": "Synthetic index tracker",
        "identity_source": source("exchange"), "method_source": source("index_provider"),
        "product_terms": {"source": source("issuer"), "annual_fee": 0.001,
                          "liquidity": "synthetic", "tracking_difference": 0.0003},
        "constituents": profile({"AAA": "0.15", "BBB": "0.85"}),
        "exposures": {"sector": profile({"TECH": technology, "OTHER": str(Decimal(1) - Decimal(technology))})},
    }



gap = {"description": "有意增加科技曝險", "dimension": "sector", "key": "TECH",
       "purpose": "tilt", "role": "satellite"}
opened = [("A", "10", "2026-12-08T01:00:00Z")]
snap = fixture([("0050", "TWSE", "TWD", opened), ("WORLD", "ARCX", "USD", opened)])

snap["tables"]["final_target_version"] = [
    {"target_key": "LONG_TERM", "lifecycle_state": "CONFIRMED", "version_no": 1,
     "completeness_state": "COMPLETE", "confirmed_at_utc": "2026-12-07T00:00:00Z"},
    {"target_key": "MAIN", "lifecycle_state": "CONFIRMED", "version_no": 2,
     "completeness_state": "COMPLETE", "confirmed_at_utc": "2026-12-07T00:00:00Z"},
]
snap["tables"]["final_target_allocation"] = [
    {"target_key": target, "version_no": version, "instrument_key": "1",
     "weight_units": 1000000, "allocation_state": "ACCEPTED"}
    for target, version in (("LONG_TERM", 1), ("MAIN", 2))
]


def execute(cls, payload, *, use_facts=True, discovered=None):
    counts[cls.household] = counts.get(cls.household, 0) + 1
    member = cls.household
    key = member + "20001208110000"
    owner = "synthetic-" + member
    files = SimpleNamespace(client_id="fam_" + str(members.index(cls) + 1) * 32, ledger_id=owner)
    work = cls(5, latest_receipt=f"{receipt_header}\n{key}",
               github_login={"encoding": "utf-8", "sha": "isolation",
                             "content": f"Key {key}\nStatus 登入\n"}, files=files)
    observations = {"drive": 0, "snapshot": 0, "public": []}
    module = sys.modules[cls.__module__]
    loader = module.load_file

    def load(path, name):
        child = loader(path, name)
        if path.name == "on_demand_project.py":
            load_child = child._load

            def child_loader(path, name):
                module = load_child(path, name)
                if path.name == "official_family_entry.py":
                    def read(entry):
                        assert entry._principal().subject == "account:" + cls.user_id
                        assert entry.coordinator.file_id == owner
                        assert entry.coordinator.db_path.read_bytes() == b"synthetic bytes"
                        observations["snapshot"] += 1
                        return snap
                    module.OfficialFamilyEntry.current_snapshot = read
                return module
            child._load = child_loader
        return child

    def drive(file_id):
        assert file_id == owner
        observations["drive"] += 1
        return {"id": owner, "bytes": b"synthetic bytes"}

    def public(operation, query, maximum):
        assert operation == "research_facts"
        assert not set(query) - {"tickers", "discover", "dimension", "exposure_key", "role", "baseline_tickers", "asset_class", "market", "breadth", "single_fund", "purpose", "direction"}
        observations["public"].append(query)
        wanted = list(dict.fromkeys(query["tickers"] + query.get("baseline_tickers", [])))
        assert "VALL" not in wanted
        if "VALU" in wanted:
            # A provider can return the historic listing along with the active
            # fund listing, without the application requesting a VALL quote.
            wanted.append("VALL")
        if discovered is not None and query.get("discover"):
            return discovered[:maximum]
        if query.get("discover"):
            wanted.extend(["TECH", "FLAT"])
        return [exact[t] for t in wanted if t in exact][:maximum]

    with TemporaryDirectory() as folder, patch.object(module, "load_file", load):
        result = work.run(work_dir=Path(folder), load_runtime=lambda _: runtime,
                          fetch_drive=drive, payload=payload,
                          public_search=public if use_facts else None)
        result = result.get("result", result)
        assert result["trade_authorization"] == "NONE" and result["allocation_change"] is False
    assert observations["drive"] == observations["snapshot"]
    return result, observations

def etf(ticker, index, tech="0.15", **kwargs):
    row = fund(ticker, index, tech, **kwargs)
    row["product_terms"]["exposure_objective"] = {
        "multiple": "1", "reset": "none",
    }
    return row

fifty = etf("0050", "TAIWAN50", venue="TWSE", currency="TWD")
peer = etf("006208", "TAIWAN50", venue="TWSE", currency="TWD")
lever = etf("00631L", "TAIWAN50-DAILY-2X", venue="TWSE", currency="TWD")
lever["benchmark_index_id"] = "TAIWAN50"
lever["product_terms"]["exposure_objective"] = {"multiple": "2", "reset": "daily"}
lever["product_terms"]["structure"] = "單日正向兩倍"
glob = etf("WORLD", "GLOBAL", "0.15")
glob["constituents"] = profile({"AAA": "0.05", "BBB": "0.95"})
tech = etf("TECH", "TECH", "0.45", universe="sector")
share = {**etf("AAA", ""), "kind": "stock", "universe": None, "issuer_id": "AAA",
         "issuer_scheme": "fixture", "strategy": "Synthetic company"}
share["identity_source"] = source("exchange", "2026-12-06")
dev = etf("DEV", "DEV")
em = etf("EM", "EM", universe="region")
high = etf("HIGH", "HIGH")
for f, em_weight in [(dev,"0"),(em,"1"),(high,"0")]:
    f["exposures"]["country"] = profile({"EM": em_weight, "DM": str(1-int(em_weight))})
high["performance"] = {
    "source": source("issuer"), "start": "2026-08-01", "end": "2026-12-07",
    "currency": "USD", "basis": "total_return_net", "return_fraction": "0.6",
}
partial_funds = [etf(t, t) for t in ("TOPA", "TOPB", "TOPOLD")]
for row, weight, day in zip(partial_funds, ("0.07","0.05","0.05"), ("2026-12-07","2026-12-07","2026-11-30")):
    row["constituents"] = profile({"AAA": weight}, as_of=day, coverage="partial")
valu = etf("VALU", "FTSE-GLOBAL", venue="XLON", currency="USD")
vall = etf("VALL", "FTSE-GLOBAL", venue="XLON", currency="GBP")
for listing in (valu, vall):
    listing["fund_id"] = "IE000VAHT5T0"  # Same official share-class identifier.
vall["quote"] = {"ticker":"VALL","venue":"XLON","currency":"GBP","price":"85",
                 "source":source("exchange")}
# Intentionally feed the foreign listing's quote as an untrusted cross-listing fallback.
valu["quote"] = dict(vall["quote"])
for row in (fifty,peer,lever,glob,tech,share,dev,em,high,*partial_funds,valu,vall):
    exact[row["ticker"]] = row
exact["0050.TW"] = fifty

def base(ticker):
    return {"origin":"user_specified","scope":"equity","positions":[{"ticker":ticker,"weight":"1"}]}

def run(cls, **payload):
    return execute(cls, payload)

def item(result, ticker):
    return next(x for x in result["candidate_instruments"] if x["requested_ticker"] == ticker)

def same_index_different_risk(cls):
    r,o = run(cls,intent="compare",tickers=["006208","00631L"],baseline=base("0050"))
    standard, leveraged = (item(r,t)["comparisons"][0] for t in ("006208","00631L"))
    result = [standard["overlap"][0]["relation"],standard["replacement_candidate"],
              leveraged["overlap"][0]["relation"],leveraged["replacement_candidate"]]
    assert o["drive"] == 0 and result == ["SAME_INDEX",True,"SAME_BENCHMARK_DIFFERENT_EXPOSURE",False], result
    assert item(r,"00631L")["exposure_objective"] == {"multiple":"2","reset":"daily"}
    assert item(r,"00631L")["role"] is None
    return result

def denominator(cls):
    req = dict(intent="compare",tickers=["TECH"],baseline=base("WORLD"),gap=gap)
    r,o = run(cls,**req,scenario={"kind":"from_holding","weight":"0.10","from_ticker":"WORLD"})
    a = item(r,"TECH")["comparisons"][0]
    assert Decimal(a["calculation"]["after"]) == Decimal("0.18") and a["conclusion"] == "INTENTIONAL_TILT"
    r,o = run(cls,**req,scenario={"kind":"new_money","amount":"10","baseline_amount":"100"})
    b = item(r,"TECH")["comparisons"][0]
    assert Decimal(b["calculation"]["after"]).quantize(Decimal(".0001")) == Decimal(".1773"), b
    assert b["conclusion"] == "INTENTIONAL_TILT" and o["drive"] == 0
    r,_ = run(cls,**req)
    c = item(r,"TECH")["comparisons"][0]
    assert c["calculation"] is None and c["qualitative_exposure"] == "INCREASE"
    return [a["calculation"]["after"],b["calculation"]["after"],c["qualitative_exposure"]]

def stated_holdings(cls):
    position = [{"ticker":"WORLD","amount":"80"},{"ticker":"AAA","amount":"10"},
                {"kind":"cash","amount":"10"}]
    issuer_gap = {"description":"核對這家公司的直接與間接曝險","dimension":"issuer","key":"AAA",
                  "purpose":"tilt","role":"small"}
    r,o = run(cls,intent="compare",tickers=["AAA"],compare_holdings=True,gap=issuer_gap,
              baseline={"origin":"user_specified","scope":"household","positions":position},
              research_reason="合成集中度測試",change_evidence="同口徑基金成分")
    assert o["drive"] == o["snapshot"] == 1
    assert [b["origin"] for b in r["bases"]] == ["current_holdings","formal_target","user_specified"]
    c = next(e for e in item(r,"AAA")["comparisons"] if e["basis"]=="user_specified")
    assert Decimal(c["baseline_exposure"]["fraction"]) == Decimal(".14"), c
    r,o = run(cls,intent="compare",tickers=["AAA"],gap=issuer_gap,
              baseline={"origin":"user_specified","scope":"equity","positions":position},
              research_reason="合成集中度測試",change_evidence="同口徑基金成分")
    e = next(e for e in item(r,"AAA")["comparisons"] if e["basis"]=="user_specified")
    assert Decimal(e["baseline_exposure"]["fraction"]).quantize(Decimal(".0001")) == Decimal(".1556")
    assert o["drive"]==0
    return [c["baseline_exposure"]["fraction"],e["baseline_exposure"]["fraction"],"one_read"]

def genuine_gap(cls):
    r,o = run(cls,intent="fill_gap",tickers=["EM","HIGH"],baseline=base("DEV"),
              gap={"description":"補新興市場","dimension":"country","key":"EM","purpose":"expand"})
    a,b = [item(r,x) for x in ("EM","HIGH")]
    assert a["conclusion"]=="WORTH_COMPARING" and b["conclusion"]=="NO_ADDITION"
    assert all(x["comparisons"][0]["calculation"] is None for x in (a,b)) and o["drive"]==0
    return [a["conclusion"],b["conclusion"]]

def partial_overlap(cls):
    r,o = run(cls,intent="compare",tickers=["TOPB","TOPOLD"],baseline=base("TOPA"))
    a,b = [item(r,x)["comparisons"][0]["overlap"][0]["overlap"] for x in ("TOPB","TOPOLD")]
    assert a["state"]=="LOWER_BOUND" and Decimal(a["fraction"])==Decimal(".05")
    assert b["state"]=="INCOMPARABLE" and "fraction" not in b and o["drive"]==0
    return [a["state"],a["fraction"],b["state"]]

def listing_price(cls):
    # Only the listing selected in the shared decision is requested. Test a provider
    # returning both listings and attaching the GBP quote to the USD research row.
    previous = exact["VALU"]
    exact["VALU"] = previous | {"aliases":["VALL"]}
    try:
        # Include the historical basis and challenge the exact quote guard.
        r,o = run(cls,intent="compare",tickers=["VALU"],baseline=base("VALL"))
        assert [x["ticker"] for x in r["candidate_instruments"]] == ["VALU"] and o["drive"]==0
        a = item(r,"VALU")
        assert a["venue"]=="XLON" and a["currency"]=="USD" and a["market_quote"]["state"]=="MISSING", a
        assert "price" not in a["market_quote"]
        assert a["comparisons"][0]["overlap"][0]["relation"] == "SAME_FUND_DIFFERENT_LISTING"
        exact["VALU"] = previous | {"quote": {"ticker":"VALU","venue":"XLON","currency":"USD",
                            "price":"105","source":source("exchange")}}
        good,_ = run(cls,intent="understand",tickers=["VALU"])
        assert item(good,"VALU")["market_quote"]["state"] == "VERIFIED"
        exact["VALU"] = previous | {"isin":"IE0000000000"}
        conflicting,_ = run(cls,intent="understand",tickers=["VALU"])
        assert conflicting["candidate_instruments"][0]["conclusion"] == "INSUFFICIENT"
        return [a["ticker"],a["market_quote"]["state"],"different_listing",
                "exact_listing_positive_control","conflicting_ids_withheld"]
    finally:
        exact["VALU"] = previous

def discovery(cls):
    def row(symbol, scope):
        return dict(etf(symbol, scope), market_scope=scope)

    def check(rows, market, compare=False):
        payload = {"intent": "fill_gap", "compare_holdings": compare,
                   "gap": {"description": "私人話語及金額四萬元", "market": market,
                           "single_fund": True, "purpose": "expand"}}
        result, events = execute(cls, payload, discovered=rows)
        assert len(events["public"]) == 1
        query = events["public"][0]
        assert query == {"tickers": [], "discover": True, "dimension": "country",
                         "exposure_key": market, "role": None, "baseline_tickers": [],
                         "asset_class": "equity_etf", "market": market, "single_fund": True,
                         "breadth": "across_markets", "purpose": "expand"}
        assert len(result["candidate_instruments"]) <= 8
        assert result["verified_candidate_count"] == len(rows)
        return result

    rows = [row("REG" + str(i), "developed_ex_us") for i in range(7)]
    rows += [row("EMX", "emerging"), row("BROAD", "ex_us")]
    ordinary = check(rows, "ex_us", True)
    assert ordinary["research_first"] == ["BROAD"]
    assert "尚未確認" in ordinary["candidate_instruments"][0]["holding_comparison_message"]
    focused = check(rows, "emerging")
    assert focused["research_first"] == ["EMX"]
    renamed = [dict(r, ticker="X" + str(i)) for i,r in enumerate(rows)]
    assert check(renamed[::-1], "ex_us")["research_first"] == ["X8"]
    missing = [dict(rows[-1], method_source=None), rows[7]]
    assert not check(missing, "ex_us")["research_first"]
    assert "正式投資範圍" in check(missing, "ex_us")["candidate_instruments"][-1]["next_evidence"]
    assert not check(rows[:8], "ex_us")["research_first"]
    tie = check([rows[-1],dict(rows[-1],ticker="EQUAL")], "ex_us")
    assert set(tie["research_first"]) == {"BROAD", "EQUAL"}
    return {"ninth": ordinary["research_summary"], "focused": focused["research_summary"],
            "renamed": "X8", "missing_scope": True, "private_query_count": 0,
            "returned_eight_only": True, "tie": tie["research_first"]}

def market_breadth(cls):
    broad = dict(etf("SYNB", "B", universe="region"), market_scope="emerging")
    tech = dict(etf("SYNT", "T", "1", universe="sector"), market_scope="emerging")
    narrow = [dict(tech, ticker="R" + str(i)) for i in range(8)]
    cases = [
        ([broad], ["SYNB"]), ([tech, broad], ["SYNB"]), ([tech], []),
        (narrow + [dict(broad, ticker="NEWB")], ["NEWB"]),
        ([dict(broad, ticker="NEWB")] + narrow[::-1], ["NEWB"]),
    ]
    summaries = []
    for rows, expected in cases + [([broad, tech], ["SYNT"])]:
        satellite = expected == ["SYNT"]
        description = "我想加一檔新興市場科技衛星" if satellite else "想用一檔補新興市場大盤，不要單一產業"
        result, events = execute(cls, {"intent": "fill_gap", "gap": {"description": description}}, discovered=rows)
        assert result["research_first"] == expected
        summary = result["research_summary"]
        if expected:
            assert summary.startswith("先研究" + expected[0] + "，")
        else:
            assert summary == "這次找到的候選裡，沒有符合你要求的新興市場大盤 ETF。"
        if not satellite:
            for item in result["candidate_instruments"]:
                if item["ticker"] not in expected:
                    assert "單一產業" in item["research_use"] and item["conclusion"] == "NO_ADDITION"
        assert not events["drive"] and not events["snapshot"]
        summaries.append(summary)
    return summaries


def exposure_direction(cls):
    def product(symbol, level, axis, key):
        p = etf(symbol, symbol)
        p["market_scope"] = "emerging" if level == "1" else "developed_ex_us"
        p["exposures"][axis] = profile({key: level, "OTHER": str(1 - Decimal(level))})
        return p

    passed = []
    for axis, key, codes in (("country", "EM", ("SYNEM", "SYNDEV")),
                             ("sector", "TECH", ("NEWUP", "NEWDOWN"))):
        high, low = [product(code, level, axis, key) for code, level in zip(codes, ("1", "0"))]
        peer = product("BASIS", ".4", axis, key)
        def check(direction, rows, *, baseline=True, funding=True, personal=False):
            gap = {"dimension": axis, "key": key, "direction": direction,
                   "description": "新興市場" if axis == "country" else "產業曝險"}
            payload = {"intent": "fill_gap", "gap": gap, "compare_holdings": personal}
            if baseline:
                payload["baseline"] = base("BASIS")
                if personal:
                    payload["baseline"]["origin"] = "general_market"
            if funding:
                payload["scenario"] = {"kind": "new_money", "weight": ".10"}
            result, events = execute(cls, payload, discovered=rows)
            query = events["public"][0]
            assert query["baseline_tickers"] == [] and query["direction"] == direction
            assert direction != "decrease" or "market" not in query
            return result

        rows = [high, low, peer]
        for direction, expected, after in (("increase", high, "46"), ("decrease", low, "36")):
            for order in (rows, rows[::-1]):
                r = check(direction, order)
                assert r["research_first"] == [expected["ticker"]], r["research_summary"]
                calc = item(r, expected["ticker"])["comparisons"][0]["calculation"]
                assert Decimal(calc["after"]) * 100 == Decimal(after)
                assert expected["ticker"] in r["research_summary"] and after + "%" in r["research_summary"]
            passed.append([axis, direction, expected["ticker"], after])
        r = check("decrease", [peer, high])
        assert not r["research_first"] and "沒有一檔" in r["research_summary"]
        for options in ({"baseline":False}, {"funding":False}, {"personal":True}):
            r = check("decrease", rows, **options)
            assert not r["research_first"] and "只能比較商品" in r["research_summary"]
    return passed


def public_benchmark(cls):
    passed = []
    for axis, key, tickers in (("country", "EM", ("EMBASE", "EMLOW", "EMHIGH")),
                               ("sector", "TECH", ("SECTBASE", "SECTLOW", "SECTHIGH"))):
        symbol, low, high = tickers
        rows = {}
        for ticker, ratio in zip(tickers, (".4", "0", "1")):
            row = etf(ticker, ticker)
            row["exposures"][axis] = profile({key: ratio, "OTHER": str(1 - Decimal(ratio))})
            rows[ticker] = row
        request = {"intent": "fill_gap", "baseline": base(symbol) | {"origin": "general_market"},
                   "scenario": {"kind": "new_money", "weight": ".10"},
                   "gap": {"description": "合成的私人原話", "dimension": axis,
                           "key": key, "direction": "decrease"}}
        pair = [rows[high], rows[low]]
        for case in ("separate", "already_present", "missing", "scheme", "date",
                     "partial_then_complete", "named"):
            peer = dict(rows[symbol], exposures=dict(rows[symbol]["exposures"]))
            found = pair.copy()
            if case == "already_present":
                found.append(peer)
            if case == "scheme":
                peer["exposures"][axis] = dict(peer["exposures"][axis], scheme="other")
                found.append(peer)
            if case == "date":
                metric = peer["exposures"][axis]
                peer["exposures"][axis] = dict(metric, source=dict(metric["source"], as_of="2026-12-06"))
            if case == "partial_then_complete":
                found.append(dict(peer, exposures={}))
            payload = request | {"tickers": [low]} if case == "named" else request
            facts = {low: rows[low], high: rows[high]}
            if case != "missing":
                facts[symbol] = peer
            with patch.dict(exact, facts):
                result, events = execute(cls, payload, discovered=found)
            queries = events["public"]
            assert not events["drive"] and not events["snapshot"]
            assert queries[0]["tickers"] == ([low] if case == "named" else [])
            assert queries[0]["baseline_tickers"] == []
            assert queries[1:] == ([] if case == "already_present" else [{"tickers": [symbol]}])
            assert set(queries[0]) == {"tickers", "discover", "role", "dimension", "exposure_key", "baseline_tickers"} | (
                set() if case == "named" else {"direction"})
            candidates = {i["ticker"] for i in result["candidate_instruments"]}
            assert candidates == ({low} if case == "named" else {low, high})
            assessment = item(result, low)["comparisons"][0]
            if case in {"missing", "scheme", "date"}:
                field = {"missing": "官方商品資料", "scheme": "分類口徑", "date": "資料日期"}[case]
                assert symbol in result["research_summary"] and field in result["research_summary"]
                assert not result["research_first"] and "%" not in result["research_summary"]
                assert all(i["comparisons"][0]["calculation"] is None for i in result["candidate_instruments"])
            else:
                calc = assessment["calculation"]
                assert [Decimal(calc[k]) for k in ("before", "after", "percentage_point_change")] == [
                    Decimal(".4"), Decimal(".36"), Decimal("-4")]
                if case != "named":
                    assert result["research_first"] == [low] and "減少 4 個百分點" in result["research_summary"]
                    other = item(result, high)["comparisons"][0]["calculation"]
                    assert Decimal(other["after"]) == Decimal(".46") and Decimal(other["percentage_point_change"]) == 6
            passed.append({"axis": axis, "case": case, "public_queries": queries,
                           "summary": result.get("research_summary"), "comparison": assessment["calculation"]})
    return passed


cases = [public_benchmark,exposure_direction,market_breadth,same_index_different_risk,denominator,stated_holdings,genuine_gap,partial_overlap,listing_price,discovery]
report = {}
for cls in members:
    result = []
    for n,case in enumerate(cases,1):
        try:
            result.append({"case":n,"state":"PASS","actual":case(cls)})
        except (ValueError,KeyError,AssertionError,TypeError) as exc:
            result.append({"case":n,"state":"FAIL","actual":str(exc)[:430]})
    report[cls.household] = result
print(json.dumps(report,ensure_ascii=False,indent=2))
if any(case["state"] == "FAIL" for group in report.values() for case in group):
    sys.exit(1)
