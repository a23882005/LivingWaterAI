"""Translate confirmed sleeve percentages and register target-only catalogue instruments."""
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import json
import re


def whole_account_weights(equity_units, sleeve_percent, retained_units):
    """Units are millionths of the account. Retain every confirmed non-equity line."""
    if (type(equity_units) is not int or not 0 < equity_units <= 1_000_000
            or any(type(v) is not int or v <= 0 for v in retained_units.values())
            or sum(retained_units.values()) + equity_units != 1_000_000):
        raise ValueError("請核對原股票比例與要保留的非股票配置")
    if (not sleeve_percent or any(type(v) is not int or v <= 0 for v in sleeve_percent.values())
            or sum(sleeve_percent.values()) != 100 or set(sleeve_percent) & set(retained_units)):
        raise ValueError("請核對本人指定方案內的標的及比例")
    stock_units = {}
    remainders = {}
    for ticker, percent in sleeve_percent.items():
        stock_units[ticker], remainders[ticker] = divmod(equity_units * percent, 100)

    # Stable sorting keeps the original plan order for equal remainders.
    remaining = equity_units - sum(stock_units.values())
    by_remainder = sorted(remainders, key=remainders.get, reverse=True)
    for ticker in by_remainder[:remaining]:
        stock_units[ticker] += 1

    # Work6 validation and the ledger represent only positive target rows.
    return {**retained_units, **{ticker: units for ticker, units in stock_units.items() if units}}


ROLE_SOURCE = "Family03 role: "
VALU_IDENTITY = json.loads(Path(__file__).with_name("VALU_product_identity.json").read_text(encoding="utf-8"))
RETIRED_TICKERS = frozenset(VALU_IDENTITY["active_selection"]["retired_tickers"])


def retired_ticker(symbol):
    return symbol.upper().partition(".")[0] in RETIRED_TICKERS


def approved_framework(source, client, approved_reader):
    """Replay the member's registered document and immutable role mapping."""
    raw = Path(source["mapping_path"]).read_bytes()
    if sha256(raw).hexdigest() != source["mapping_sha256"]:
        raise ValueError("已登錄的配置對照檔有更新，請核對版本")
    config = json.loads(raw)
    doc = config["document_target"]
    if config["client_id"] != client or doc["client_id"] != client:
        raise ValueError("核准文件的戶別與登入戶別不一致")
    args = {k: doc[k] for k in ("client_id", "allocation_version", "mappings", "rows",
                                "source_available_at", "source_reference", "target_version")}
    pack = approved_reader(source_path=source["document_path"], **args)
    proof = pack["trusted_approved_target_source"]
    if proof["source_sha256"] != doc["sha256"]:
        raise ValueError("核准配置原件有新版本，請重新核對")
    return pack


def document_preview(final, stock_weights, revision, snapshot, pack, *, target_key):
    target = pack["target"]
    draft = target["payload"]["draft"]
    proof = pack["trusted_approved_target_source"]
    equity = 0
    roles = {}
    retained = {}
    for line in draft["target_lines"]:
        units = Decimal(str(line["weight"]["value"])) * 1_000_000
        if units != units.to_integral_value() or units < 0:
            raise ValueError("核准權重超出帳本精度")
        if not units:
            continue
        if line["asset_type"] in ("股票ETF", "股票", "STOCK", "EQUITY"):
            equity += int(units)
            continue
        kind = {"債券ETF":"BOND", "債券":"BOND", "BOND":"BOND", "現金":"CASH", "cash":"CASH", "CASH":"CASH"}.get(line["asset_type"])
        role = line.get("instrument_id")
        if not kind or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,90}", role):
            raise ValueError("請核對保留部位的角色與資產類別")
        retained[role] = int(units)
        roles[role] = {"id":role, "ticker":line["ticker"], "kind":kind,
                       "reference":proof["source_reference"] + " " + proof["source_sha256"]}
    units = whole_account_weights(equity, stock_weights, retained)
    rows = []
    for key, value in units.items():
        row = {"approved_role":roles[key]} if key in roles else {"candidate_ticker":key}
        rows.append({**row, "weight":format(Decimal(value)/1_000_000, "f")})
    version = sha256((revision + target["target_hash"]).encode()).hexdigest()
    return {"status":"FAMILY03_ACCOUNT_PREVIEW", "唯讀":True, "股票方案":final["方案"],
            "原全帳戶目標":target_key, "原全帳戶版本":target["target_version"],
            "原股票占比單位":equity, "每百萬單位":units, "保留部位":retained,
            "角色對照":{k:engine_role(k,r["ticker"],r["kind"]) for k,r in roles.items()},
            "核准來源":proof["source_reference"], "配置版本":draft["original_allocation_version"],
            "allocations":rows, "revision":version, "進度檔摘要":revision,
            "帳本摘要":snapshot["source_sha256"]}


def engine_role(role, ticker, kind):
    """The C engine uses a native cash identifier and no tradable ticker."""
    native = re.fullmatch(r"(?:CASH_([A-Z]{3})|([A-Z]{3})_CASH)", role)
    if native and kind == "CASH" and ticker == role:
        currency = native[1] or native[2]
        return {"instrument_id":"CASH_" + currency, "ticker":None, "currency":currency}
    return {"instrument_id":role, "ticker":ticker}


def register_role(db, client, role, stamp):
    # Keep the approved role as the target identity and the listing as its ticker.
    binding = engine_role(role["id"], role["ticker"], role["kind"])
    key = binding["instrument_id"]
    label = role["id"] + " / " + role["ticker"]
    expected = (role["kind"], binding["ticker"], label, ROLE_SOURCE + role["reference"])
    existing = db.execute("""SELECT instrument_type,ticker,instrument_label,source_reference,quote_currency
        FROM portfolio_instrument WHERE client_id=? AND instrument_key=?""", (client, key)).fetchone()
    if existing is None:
        db.execute("""INSERT INTO portfolio_instrument
            (client_id,instrument_key,instrument_type,ticker,instrument_label,source_reference,quote_currency,
             identity_state,source_kind,as_of_utc,created_at_utc)
            VALUES (?,?,?,?,?,?,?,'KNOWN','DOCUMENT',?,?)""",
            (client,key,*expected,binding.get("currency"),stamp,stamp))
    elif "currency" in binding:
        # An ordinary cash catalogue entry need not carry this document's label.
        kind, ticker, _, _, currency = existing
        if (kind != "CASH" or ticker not in (None, key)
                or currency not in (None, "", binding["currency"])):
            raise ValueError("既有現金商品的幣別或類別與正式目標不同")
    elif tuple(existing[:4]) != expected:
        raise ValueError("既有角色與本次核准文件不同")
    return key


def resolve_target_rows(db, client, record, folder, calc, planner, stamp, *, prices):
    """Resolve only rows requesting catalogue lookup, inside the original target transaction."""
    catalogue = planner.pool_rows(Path(folder) / planner.POOL_NAME)
    equities = set().union(*(group.keys() for group in catalogue.values()))
    meta, _ = calc.workbook(Path(folder) / "標的績效基準資料.xlsx")
    resolved = []
    for row in record["allocations"]:
        if "approved_role" in row:
            key = register_role(db, client, row["approved_role"], stamp)
            resolved.append({"instrument_key":key, "weight":row["weight"]})
            continue
        if "candidate_ticker" not in row:
            resolved.append(row)
            continue
        if set(row) != {"candidate_ticker", "weight"}:
            raise ValueError("請使用單一候選標的識別")
        symbol = row["candidate_ticker"]
        if retired_ticker(symbol):
            raise ValueError(f"{symbol} 為歷史掛牌。現行候選請使用倫敦美元 VALU。")
        if symbol not in equities or symbol not in meta:
            raise ValueError("請先核實候選標的的正式身分")
        details = meta[symbol]
        currency = details.get("基礎幣別")
        exchange = details.get("主要掛牌/市場")
        name = details.get("正式名稱")
        instrument = {"ticker":symbol, "exchange_code":exchange,
                      "quote_currency":currency, "instrument_type":"UNKNOWN"}
        if (not name or not re.fullmatch(r"[A-Z]{3}", currency or "")
                or benchmark_kind(instrument, meta) != "STOCK"):
            raise ValueError("候選標的缺少核實的掛牌或交易幣別")
        venues = benchmark_venues(symbol, details, currency)
        if len(venues) != 1:
            raise ValueError("候選標的的正式掛牌須唯一")
        # Keep the existing full B-table market label valid for older target-only rows.
        venues.add(market_key(exchange))
        listing = prices.LISTINGS.get(symbol)
        alias = (listing[0] if listing and listing[1] == currency
                 and prices.lookup_symbol(listing[0]) == symbol else symbol)
        found = db.execute("""SELECT instrument_key,exchange_code,quote_currency,identity_state
            FROM portfolio_instrument WHERE client_id=? AND UPPER(TRIM(ticker)) IN (?,?)""",
            (client, symbol, alias))
        # Older records can lack a state field value even with an exact venue/currency match.
        matches = [key for key, exch, cur, state in found
                   if state in (None, "KNOWN") and market_key(exch) in venues and cur == currency]
        if len(matches) == 1:
            key = matches[0]
        elif len(matches) > 1:
            raise ValueError("既有代碼須核對掛牌，請使用已核實的本人商品識別")
        else:
            key = "TARGET03-" + sha256(f"{client}:{symbol}:{exchange}:{currency}".encode()).hexdigest()[:24]
            kind = "ETF" if "ETF" in str(details.get("資產類型")) else "UNKNOWN"
            db.execute("""INSERT INTO portfolio_instrument
                (client_id,instrument_key,instrument_type,ticker,exchange_code,instrument_label,
                 quote_currency,identity_state,source_kind,source_reference,as_of_utc,created_at_utc)
                VALUES (?,?,?,?,?,?,?,'KNOWN','DOCUMENT',?,?,?)""",
                (client,key,kind,symbol,exchange,name,currency,calc.BOOK_ID,stamp,stamp))
        resolved.append({"instrument_key":key,"weight":row["weight"]})
    return {**record, "allocations":resolved}


MARKET_ALIASES = {
    **{re.sub(r"\s+", "", alias.casefold()): "lse" for alias in VALU_IDENTITY["listing_aliases"]},
    "sixswissexchange": "six", "xswx": "six",
    "taiwanstockexchange": "twse", "xtai": "twse",
    "taipeiexchange": "tpex", "roco": "tpex",
    "xnys": "nyse", "arcx": "nysearca", "xnas": "nasdaq",
    "xbzx": "cboebzx", "bats": "cboebzx",
}


def market_key(value):
    key = re.sub(r"\s+", "", (value or "").casefold())
    if key in ("unknown", "待查"):
        return ""
    return MARKET_ALIASES.get(key, key)


def is_bond_label(row):
    return any(label in (row.get("資產類型") or "") for label in ("債券", "公債", "公司債"))


def benchmark_venues(ticker, row, currency):
    """Return the approved venues that actually quote this ticker in the given currency."""
    venues = set()
    for listing in (row["主要掛牌/市場"] or "").split("/"):
        venue, _, details = listing.replace("（", "(").partition("(")
        venue = market_key(venue)
        if not venue or venue == "多市場":
            continue
        if details:
            # Multiple lines of one fund can have different tickers and quote currencies.
            quotes = re.findall(r"([A-Z]{3})\s*:\s*([A-Z0-9.\-]+)", details)
            currencies = {quote for quote, symbol in quotes if symbol == ticker}
        else:
            currencies = {row["基礎幣別"]}
        if currencies and (not currency or currency in currencies):
            venues.add(venue)
    return venues


def benchmark_kind(instrument, metadata):
    """Classify the exact ticker using compatible listing details from the approved B table."""
    ticker = instrument.get("ticker")
    if not ticker or ticker not in metadata:
        return None
    row = metadata[ticker]
    market = market_key(instrument.get("exchange_code"))
    if market == market_key(row["主要掛牌/市場"]):
        # The existing target writer may have stored the B table's full listing field.
        market = ""
    currency = (instrument.get("quote_currency") or "").strip().upper()
    venues = benchmark_venues(ticker, row, "" if currency == "UNKNOWN" else currency)
    if not venues or (market and market not in venues):
        return None

    label = row["資產類型"] or ""
    if is_bond_label(row):
        return "BOND"
    if "股票ETF" in label or label in {"美國大型股ETF", "國防主題UCITS ETF"}:
        return "STOCK"
    if label == "個股" and instrument["instrument_type"] == "UNKNOWN":
        return "STOCK"
    return None


def target_date(value):
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if when.utcoffset() is None:
        raise ValueError("FAMILY03_TARGET_TIMEZONE_REQUIRED")
    return when


def target_times(row):
    """Use confirmation time for legacy and immediately effective targets."""
    confirmed = row.get("confirmed_at_utc") or row.get("created_at_utc")
    effective = row.get("effective_at_utc") or confirmed
    undated = datetime.min.replace(tzinfo=timezone.utc)
    return (target_date(confirmed) if confirmed else undated,
            target_date(effective) if effective else undated)


def selectable_target(row, cutoff):
    if row["lifecycle_state"] != "CONFIRMED" or row["completeness_state"] != "COMPLETE":
        return False
    confirmed, effective = target_times(row)
    return confirmed <= cutoff and effective <= cutoff


def target_order(row):
    confirmed, effective = target_times(row)
    # At the same instant, an explicitly scheduled activation takes precedence
    # over an immediate revision that happens to have the same timestamp.
    return effective, effective > confirmed, confirmed, row["version_no"]


def effective_target(snapshot, target_key, cutoff):
    eligible = [
        row for row in snapshot["tables"]["final_target_version"]
        if row["target_key"] == target_key and row.get("client_id") == snapshot.get("client_id")
        and selectable_target(row, cutoff)
    ]
    return max(eligible, key=target_order, default=None)


def target_lines(snapshot, target_key, version):
    client = snapshot.get("client_id")
    return (line for line in snapshot["tables"]["final_target_allocation"]
            if line["target_key"] == target_key and line["version_no"] == version
            and line.get("client_id", client) == client)


def target_instruments(snapshot):
    client = snapshot.get("client_id")
    return {row["instrument_key"]: row for row in snapshot["tables"]["portfolio_instrument"]
            if row.get("client_id", client) == client}


# Only the public classification columns of the approved 41-row B workbook, SHA-256
# b2459c875e35e2226add3d40d01104fab7840495400578f98fe335d62220332a.
# This keeps a read-only target lookup independent of benchmark and price downloads.
OFFICIAL_TARGET_CLASSES = {
    '0050': ('TWSE', 'TWD', '股票ETF'),
    'VT': ('NYSE Arca', 'USD', '全球股票ETF'),
    'VOO': ('NYSE Arca', 'USD', '美國大型股ETF'),
    'QQQ': ('NASDAQ', 'USD', 'NASDAQ-100股票ETF'),
    'VWRA': ('LSE（USD: VWRA）/ 多市場', 'USD', '愛爾蘭UCITS全球股票ETF'),
    'VALL': ('LSE（GBP: VALL）/ SIX（USD: VALL）/ Euronext（EUR: VALL）/ Borsa Italiana（EUR: VALL）', 'USD', '愛爾蘭UCITS全球股票ETF'),
    'PPH': ('NASDAQ', 'USD', '產業/醫藥股票ETF'),
    'NATO': ('LSE / 多市場', 'USD', '國防主題UCITS ETF'),
    'SGOV': ('NYSE', 'USD', '超短期美國公債ETF'),
    'SPSB': ('NYSE Arca', 'USD', '短期投資級公司債ETF'),
    'BNDW': ('NASDAQ', 'USD', '全球投資級債券ETF'),
    'VDC': ('NYSE Arca', 'USD', '股票ETF'),
    'VALU': ('London Stock Exchange', 'USD', '股票ETF'),
    'VTI': ('NYSE Arca', 'USD', '股票ETF'),
    'VXUS': ('Nasdaq', 'USD', '股票ETF'),
    '00956': ('Taiwan Stock Exchange', 'TWD', '股票ETF'),
    'SOXX': ('Nasdaq', 'USD', '股票ETF'),
    'SMH': ('Nasdaq', 'USD', '股票ETF'),
    'DYNF': ('NYSE Arca', 'USD', '股票ETF'),
    'CPAI': ('NYSE', 'USD', '股票ETF'),
    'XLV': ('NYSE Arca', 'USD', '股票ETF'),
    'XLI': ('NYSE Arca', 'USD', '股票ETF'),
    'ZTS': ('NYSE', 'USD', '個股'),
    'PAWZ': ('Cboe BZX', 'USD', '股票ETF'),
    'XLF': ('NYSE Arca', 'USD', '股票ETF'),
    '2454': ('Taiwan Stock Exchange', 'TWD', '個股'),
    'ADBE': ('Nasdaq', 'USD', '個股'),
    'AVGO': ('Nasdaq', 'USD', '個股'),
    'GOOG': ('Nasdaq', 'USD', '個股'),
    'IBKR': ('Nasdaq', 'USD', '個股'),
    'MDT': ('NYSE', 'USD', '個股'),
    'MSFT': ('Nasdaq', 'USD', '個股'),
    'NVDA': ('Nasdaq', 'USD', '個股'),
    'DRAM': ('Cboe BZX', 'USD', '股票ETF'),
    'BRK.B': ('NYSE', 'USD', '個股'),
    '2330': ('Taiwan Stock Exchange', 'TWD', '個股'),
    '00679B': ('Taipei Exchange', 'TWD', '債券ETF'),
    '00719B': ('Taipei Exchange', 'TWD', '債券ETF'),
    '00859B': ('Taipei Exchange', 'TWD', '債券ETF'),
    '00860B': ('Taipei Exchange', 'TWD', '債券ETF'),
    'AVGV': ('NYSE Arca', 'USD', '全球價值股票ETF（主動基金組合）'),
}


def official_target_kind(item):
    original = item.get("asset_class") or item.get("instrument_type")
    if original not in ("STOCK", "ETF", "UNKNOWN") or item.get("identity_state") not in (None, "", "KNOWN"):
        return original
    ticker = item.get("ticker")
    if ticker not in OFFICIAL_TARGET_CLASSES:
        return original
    listing, currency, label = OFFICIAL_TARGET_CLASSES[ticker]
    quote = item.get("quote_currency")
    if not quote or quote == "UNKNOWN":
        return original
    venue = market_key(item.get("exchange_code")).replace("_", "")
    venue = "nysearca" if venue == "arca" else venue
    # MIAX Regulatory Circular 2026-23 confirms SGOV transferred from Arca to NYSE.
    # This identifies its asset class only. Keep the ledger's original listing and weights.
    if (ticker, venue, quote, listing) == ("SGOV", "nysearca", "USD", "NYSE"):
        venue = "nyse"
    row = {"主要掛牌/市場": listing, "基礎幣別": currency, "資產類型": label}
    venues = benchmark_venues(ticker, row, quote)
    if not venue and len(venues) != 1:
        return original
    return benchmark_kind({**item, "exchange_code": venue}, {ticker: row}) or original


def view_official_target(snapshot, target_key, cutoff, document_source=None, *, document_expected=False):
    base = {"status": "FAMILY03_OFFICIAL_VIEW", "唯讀": True, "目標組": target_key,
            "返回": {"action": "home"}}
    categories = {"STOCK": "股票", "EQUITY": "股票", "股票ETF": "股票", "股票": "股票",
                  "BOND": "債券", "債券ETF": "債券", "債券": "債券", "CASH": "現金",
                  "cash": "現金", "現金": "現金"}
    rows = []
    try:
        current = effective_target(snapshot, target_key, cutoff)
        if current:
            version = current["version_no"]
            instruments = target_instruments(snapshot)
            base.update(版號=version, 生效時間=current.get("effective_at_utc") or
                        current.get("confirmed_at_utc") or current.get("created_at_utc"), 來源="本戶正式帳本")
            for line in target_lines(snapshot, target_key, version):
                key = line["instrument_key"]
                item = instruments.get(key, {})
                kind = official_target_kind(item)
                rows.append((key, item.get("ticker"), item.get("exchange_code"), item.get("quote_currency"),
                             kind, line["weight_units"]))
        elif document_source:
            pack = document_source()
            proof = pack["trusted_approved_target_source"]
            if proof["client_id"] != snapshot["client_id"]:
                raise ValueError("核准文件戶別待核")
            when = proof["source_available_at"]
            if target_date(when) > cutoff:
                return {**base, "狀態": "尚未生效", "文件可用時間": when}
            record = pack["target"]
            draft = record["payload"]["draft"]
            base.update(版號=record["target_version"], 配置版本=draft["original_allocation_version"],
                        文件可用時間=when, 來源=proof["source_reference"])
            for line in draft["target_lines"]:
                value = Decimal(str(line["weight"]["value"])) * 1_000_000
                if value != value.to_integral_value():
                    raise ValueError("原比例精度待核")
                rows.append((line["instrument_id"], line["ticker"], line.get("exchange_code"),
                             line.get("currency"), line["asset_type"], int(value)))
        else:
            candidates = [r for r in snapshot["tables"]["final_target_version"]
                          if r["target_key"] == target_key and r.get("client_id") == snapshot["client_id"]]
            pending = any(r["lifecycle_state"] == "CONFIRMED" and r["completeness_state"] == "COMPLETE"
                          and max(target_times(r)) > cutoff for r in candidates)
            state = "原配置資料待核" if document_expected or (candidates and not pending) else (
                "尚未生效" if pending else "首次設定")
            return {**base, "狀態": state}
        totals = {}
        details = []
        for key, ticker, market, currency, kind, units in rows:
            if type(units) is not int or units < 0:
                raise ValueError("原比例待核")
            group = categories.get(kind, "分類待核")
            totals[group] = totals.get(group, 0) + units
            details.append({"角色": key, "標的": ticker or key, "掛牌": market, "幣別": currency,
                            "分類": group, "每百萬單位": units, "比例": f"{Decimal(units)/10000:f}%"})
        verified = sum(totals.values()) == 1_000_000 and "分類待核" not in totals
        return {**base, "狀態": "已生效" if verified else "原配置明細待核",
                "原配置": details, "分類每百萬單位": totals}
    except (OSError, KeyError, ValueError, TypeError, ArithmeticError):
        return {**base, "狀態": "原配置資料待核"}


def exposure_identity(item, metadata, lookup_symbol):
    """Use B evidence only for the listed product held in the official target."""
    ticker = item.get("ticker")
    if not ticker:
        return None
    market = market_key(item.get("exchange_code"))
    currency = (item.get("quote_currency") or "").strip().upper()
    symbol = ticker
    if symbol not in metadata:
        if (not lookup_symbol or item.get("identity_state") not in (None, "KNOWN")
                or not market or not currency or currency == "UNKNOWN"):
            return None
        symbol = lookup_symbol(ticker.strip().upper())
    row = metadata.get(symbol)
    if not row:
        return None
    venues = benchmark_venues(symbol, row, "" if currency == "UNKNOWN" else currency)
    if not venues or (market and market not in venues and market != market_key(row["主要掛牌/市場"])):
        return None
    return symbol


def target_exposure_baseline(snapshot, target_key, cutoff, metadata, lookup_symbol):
    """Capture the immutable allocation used for display in this draft round."""
    stamp = cutoff.astimezone(timezone.utc).isoformat()
    chosen = effective_target(snapshot, target_key, cutoff)
    if chosen is None:
        return {"截止UTC": stamp, "狀態": "首次設定"}
    version = chosen["version_no"]
    _, effective = target_times(chosen)
    base = {"截止UTC": stamp, "狀態": "可比較", "版次": version,
            "生效UTC": effective.astimezone(timezone.utc).isoformat()
            if chosen.get("effective_at_utc") or chosen.get("confirmed_at_utc") or chosen.get("created_at_utc")
            else None}
    instruments = target_instruments(snapshot)
    units, stocks = {}, {}
    for line in target_lines(snapshot, target_key, version):
        key, amount = line["instrument_key"], line["weight_units"]
        item = instruments.get(key)
        if not item or type(amount) is not int or amount <= 0:
            return {**base, "狀態": "原配置資料待核"}
        identity = exposure_identity(item, metadata, lookup_symbol)
        kind = item["instrument_type"]
        known_bond = identity and is_bond_label(metadata[identity])
        if kind in ("BOND", "CASH") or known_bond:
            symbol = key
        else:
            # A different/unverified listing is a distinct, uncovered source.
            symbol = identity or (item.get("ticker") or key) + "〔掛牌或成分待核〕"
            stocks[symbol] = True
        units[symbol] = units.get(symbol, 0) + amount
    if sum(units.values()) != 1_000_000:
        return {**base, "狀態": "原配置資料待核"}
    stock_units = {symbol: units[symbol] for symbol in stocks}
    return {**base, "每百萬單位": units, "股票部位": stock_units}


def stock_listings(stock_weights, metadata):
    return {symbol: (market_key(metadata.get(symbol, {}).get("主要掛牌/市場")),
                     metadata.get(symbol, {}).get("基礎幣別"))
            for symbol in stock_weights}


def account_preview(snapshot, final, stock_weights, revision, document_source=None, *,
                    target_key, benchmark_metadata, evaluated_at=None, lookup_symbol=None, exposure=None):
    """Use the member’s established account target for both preview and confirmation."""
    if not final:
        raise ValueError("請先指定本人的股票方案")
    if any(retired_ticker(symbol) for symbol in stock_weights):
        return {"status":"FAMILY03_RETIRED_LISTING", "text":"此舊方案含歷史掛牌。現行採用倫敦美元 VALU，舊方案與本戶原目標保留。"}
    cutoff = target_date(evaluated_at) if isinstance(evaluated_at, str) else (
        evaluated_at or datetime.now(timezone.utc))
    if cutoff.utcoffset() is None:
        raise ValueError("FAMILY03_TARGET_TIMEZONE_REQUIRED")
    def show(preview):
        if exposure is None:
            return preview
        return {**preview, "目標重複曝險": exposure(preview, stock_weights, cutoff.date().isoformat())}

    latest = effective_target(snapshot, target_key, cutoff)
    if latest is None:
        if document_source is not None:
            approved = document_source()
            available_at = approved["trusted_approved_target_source"].get("source_available_at")
            if available_at and target_date(available_at) > cutoff:
                raise ValueError("尚缺本輪已生效的完整正式配置")
            preview = document_preview(final, stock_weights, revision, snapshot, approved, target_key=target_key)
            return show({**preview, "股票掛牌": stock_listings(stock_weights, benchmark_metadata())})
        raise ValueError("尚缺本輪已生效的完整正式配置")
    version = latest["version_no"]
    instruments = target_instruments(snapshot)
    metadata = benchmark_metadata()
    equity_units, retained, existing = 0, {}, {}
    roles = {}
    for line in target_lines(snapshot, target_key, version):
        key = line["instrument_key"]
        item = instruments[key]
        symbol = item["ticker"] or key
        if (item.get("source_reference") or "").startswith(ROLE_SOURCE):
            role, sep, ticker = item["instrument_label"].partition(" / ")
            binding = engine_role(role, ticker, item["instrument_type"])
            saved_tickers = (None, key) if "currency" in binding else (binding["ticker"],)
            if not sep or not ticker or binding["instrument_id"] != key or item["ticker"] not in saved_tickers:
                raise ValueError("請核對已保存的保留角色")
            roles[role] = binding
            symbol = role
        kind = item["instrument_type"]
        if kind in ("ETF", "UNKNOWN", "STOCK"):
            # Some legacy holdings imports labelled listed bond ETFs STOCK.
            if kind != "STOCK" or is_bond_label(metadata.get(item.get("ticker"), {})):
                listing = item
                if (lookup_symbol and item.get("ticker") and symbol not in metadata
                        and item.get("identity_state") in (None, "KNOWN")
                        and market_key(item.get("exchange_code")) and item.get("quote_currency")):
                    # A saved alias remains the ledger ticker; use the approved spelling only to classify it.
                    listing = {**item, "ticker":lookup_symbol(symbol.strip().upper())}
                kind = benchmark_kind(listing, metadata)
        if kind in ("BOND", "CASH"):
            cash = roles.get(symbol) or engine_role(symbol, symbol, kind)
            if "currency" in cash:
                if item.get("quote_currency") not in (None, "", cash["currency"]):
                    raise ValueError("既有現金商品的幣別與正式目標不同")
                roles[symbol] = cash
            if symbol in retained:
                raise ValueError("原配置有相同代碼的保留商品，請核對掛牌")
            retained[symbol] = line["weight_units"]
            existing[symbol] = key
        elif kind == "STOCK":
            equity_units += line["weight_units"]
            # Resolve every approved stock through the current catalogue inside the write transaction.
        else:
            raise ValueError("請核對原配置的資產類別：" + symbol)
    units = whole_account_weights(equity_units, stock_weights, retained)
    rows = []
    for symbol, value in units.items():
        key = {"instrument_key":existing[symbol]} if symbol in existing else {"candidate_ticker":symbol}
        rows.append({**key, "weight":format(Decimal(value) / 1_000_000, "f")})
    return show({"status":"FAMILY03_ACCOUNT_PREVIEW", "唯讀":True, "股票方案":final["方案"],
            "原全帳戶目標":target_key, "原全帳戶版本":version, "原股票占比單位":equity_units, "每百萬單位":units,
            "保留部位":retained, "角色對照":roles, "allocations":rows, "revision":revision, "進度檔摘要":revision,
            "股票掛牌": stock_listings(stock_weights, metadata),
            "帳本摘要":snapshot["source_sha256"]})


def confirmed_request(preview, payload, client):
    """Accept the trusted executor's C result for the exact preview the member confirmed."""
    if (set(payload) != {"action", "owner_confirmed", "revision", "source_sha256", "mentor_result"}
            or payload["owner_confirmed"] is not True):
        raise ValueError("需要本人確認看過的全帳戶配置")
    if (payload["revision"], payload["source_sha256"]) != (preview["revision"], preview["帳本摘要"]):
        raise ValueError("方案或帳本已有更新，請重新讀取全帳戶目標")
    result = payload["mentor_result"]
    engine_gate = (result.get("final_target_engine_result") or {}).get("formal_output_eligibility", {})
    if engine_gate.get("eligible") is not True or engine_gate.get("scope") == "NONE":
        raise ValueError("本次 C 引擎結果尚未具備正式輸出資格")
    if (result.get("loop_status") != "FINAL_TARGET_CONFIRMED"
            or result.get("identity", {}).get("client_id") != client
            or result.get("route", {}).get("decision") != "C_ONLY"
            or result.get("final_target", {}).get("value_state") != "KNOWN"):
        raise ValueError("請核對本人 C／Mentor 正式確認結果")
    snapshot = result["final_target"]["snapshot"]
    verified = {}
    roles = {v["instrument_id"]:(k,v) for k,v in preview.get("角色對照", {}).items()}
    for line in snapshot["positions"]:
        role = line.get("instrument_id")
        symbol = line["ticker"] or role
        if role in roles:
            symbol, binding = roles[role]
            if (line["ticker"] != binding["ticker"]
                    or ("currency" in binding and line.get("base_currency") != binding["currency"])):
                raise ValueError("確認結果與已核准角色的商品身分不同")
        elif symbol in preview.get("角色對照", {}):
            raise ValueError("缺少已核准的角色識別")
        listing = preview.get("股票掛牌", {}).get(symbol)
        if listing is not None and (
                not all(listing) or (market_key(line.get("market")), line.get("base_currency")) != tuple(listing)):
            raise ValueError("正式確認結果與預覽的商品掛牌或幣別不同")
        weight = line["weight"]
        if symbol in verified or weight["value_state"] != "KNOWN":
            raise ValueError("全帳戶確認有重複標的或未知比例")
        units = Decimal(str(weight["value"])) * 1_000_000
        # C uses float math; allow only a sub-nanounit numerical residue.
        if abs(units - units.to_integral_value()) > Decimal("0.000000001"):
            raise ValueError("確認結果超過帳本精度")
        if units < 0:
            raise ValueError("全帳戶比例須為非負數")
        if units:
            verified[symbol] = int(units.to_integral_value())
    if verified != preview["每百萬單位"] or snapshot["confirmation_status"] != "CONFIRMED":
        raise ValueError("正式確認結果與本人看過的全帳戶配置不同")
    token = result["work6_snapshot_id"]
    return {"request_id":token, "owner_confirmed":True,
            "record":{"confirmed":True, "target_key":preview["原全帳戶目標"], "allocations":preview["allocations"],
                      "source_reference":f"Family03 {token} / Excel {preview['revision']}"}}


STRESS_CALENDARS = {"nyse": "US", "nysearca": "US", "arca": "US", "pcx": "US",
                    "nasdaq": "US", "nasdaqgs": "US", "nasdaqgm": "US",
                    "cboebzx": "US", "bats": "US", "amex": "US", "nyseamerican": "US",
                    "twse": "TWSE", "tpex": "TPEX", "lse": "LSE"}


def stress_position(item, units, metadata, listings, lookup_symbol=None):
    """Keep exact official venue and quote currency, even if prices are unavailable."""
    ticker = item.get("ticker") or item.get("instrument_key") or "未識別部位"
    raw_kind = item.get("instrument_type")
    currency = (item.get("quote_currency") or "").strip().upper()
    venue = market_key(item.get("exchange_code"))
    verified = item.get("identity_state") in (None, "", "KNOWN")
    if raw_kind == "CASH":
        cash = engine_role(ticker, ticker, "CASH").get("currency")
        verified = verified and (not cash or not currency or currency == cash)
        currency = currency or cash or ""
        return {"ticker": ticker, "listing": ticker, "venue": "", "calendar": None,
                "currency": currency, "kind": "CASH", "units": units,
                "verified": verified and bool(re.fullmatch(r"[A-Z]{3}", currency))}
    symbol = ticker if ticker in metadata else (lookup_symbol(ticker) if lookup_symbol else None)
    row = metadata.get(symbol) or {}
    if row:
        venues = benchmark_venues(symbol, row, currency if re.fullmatch(r"[A-Z]{3}", currency) else "")
        if venue == market_key(row["主要掛牌/市場"]) and venue not in venues:
            venue = ""
        if not venue and len(venues) == 1:
            venue = next(iter(venues))
        verified = verified and venue in venues
    listing, approved_currency = listings.get(symbol, (ticker, None))
    if venue == "tpex":
        # Yahoo-format keys distinguish Taipei Exchange from TWSE in the archive.
        if symbol not in listings and re.fullmatch(r"[0-9]{4,6}[A-Z]?", ticker):
            listing = ticker + ".TWO"
        if listing.endswith(".TW"):
            verified = False
    currency = currency or approved_currency or row.get("基礎幣別") or ""
    if approved_currency and currency != approved_currency:
        verified = False
    if not row:
        # A catalogue role with no citation of its listing cannot borrow a similarly named price.
        verified = verified and bool(item.get("exchange_code") and item.get("quote_currency"))
    if not venue or not re.fullmatch(r"[A-Z]{3}", currency):
        verified = False
    if raw_kind == "BOND" or is_bond_label(row):
        kind = "BOND"
    elif raw_kind == "STOCK" or benchmark_kind({**item, "ticker": symbol}, metadata) == "STOCK":
        kind = "STOCK"
    else:
        kind = "UNKNOWN"
    inception = row.get("成立日")
    return {"ticker": ticker, "listing": listing, "venue": venue, "calendar": STRESS_CALENDARS.get(venue),
            "currency": currency, "kind": kind, "units": units,
            "verified": verified and kind != "UNKNOWN", "listed_from": str(inception)[:10] if inception else None}


def stress_official_target(snapshot, target_key, cutoff, metadata, listings, lookup_symbol):
    official = effective_target(snapshot, target_key, cutoff)
    if official is None:
        return {"id": "official", "name": "原正式配置", "status": "無原配置",
                "reason": "首次設定，無原配置可比較"}
    version = official["version_no"]
    result = {"id": "official", "name": "原正式配置", "version": version}
    instruments = target_instruments(snapshot)
    parts = []
    for line in target_lines(snapshot, target_key, version):
        amount = line["weight_units"]
        if type(amount) is not int or amount <= 0:
            return {**result, "status": "缺資料", "reason": "原配置資料不足，正式比重待核"}
        key = line["instrument_key"]
        item = instruments.get(key, {"instrument_key": key, "identity_state": "UNKNOWN"})
        parts.append(stress_position(item, amount, metadata, listings, lookup_symbol))
    if sum(p["units"] for p in parts) != 1_000_000:
        return {**result, "status": "缺資料", "reason": "原配置資料不足，正式整戶比重未達 100%"}
    return {**result, "positions": stress_combine(parts)}


def stress_combine(parts):
    grouped = {}
    for j, p in enumerate(parts):
        key = (p["listing"], p["venue"], p["currency"], p["kind"]) if p["verified"] else (j,)
        if key in grouped:
            grouped[key]["units"] += p["units"]
        else:
            grouped[key] = dict(p)
    return list(grouped.values())


def stress_group(name, code, stock_weights, revision, retained_parts, positions_for):
    """All six candidate groups use exactly the same established retained positions."""
    result = {"id": code, "name": name, "version": revision}
    if retained_parts is None:
        return {**result, "status": "缺資料", "reason": "本輪整戶股票比例或保留部位待核對"}
    retained = {str(i): p["units"] for i, p in enumerate(retained_parts)}
    equity = 1_000_000 - sum(retained.values())
    try:
        units = whole_account_weights(equity, stock_weights, retained)
    except ValueError as error:
        return {**result, "status": "缺資料", "reason": str(error)}
    stocks = [positions_for(ticker, amount) for ticker, amount in units.items() if ticker not in retained]
    return {**result, "positions": stress_combine([*retained_parts, *stocks])}


def stress_retained_document(pack, client, cutoff, positions_for):
    proof = pack["trusted_approved_target_source"]
    if proof.get("source_available_at") and target_date(proof["source_available_at"]) > cutoff:
        return None
    draft = pack["target"]["payload"]["draft"]
    if draft.get("client_id", client) != client:
        return None
    retained = []
    equity, total = 0, 0
    for line in draft["target_lines"]:
        units = Decimal(str(line["weight"]["value"])) * 1_000_000
        if not units.is_finite() or units < 0 or units != units.to_integral_value():
            return None
        total += int(units)
        if not units:
            continue
        kind = line["asset_type"]
        if kind in ("股票ETF", "股票", "STOCK", "EQUITY"):
            equity += int(units)
            continue
        kind = {"債券ETF": "BOND", "債券": "BOND", "BOND": "BOND",
                "現金": "CASH", "cash": "CASH", "CASH": "CASH"}.get(kind, "UNKNOWN")
        ticker = line["ticker"]
        retained.append(positions_for(ticker, int(units), kind))
    return retained if total == 1_000_000 and equity else None
