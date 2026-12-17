"""W8 authenticated, real four-member SQLite mutations.

Called only through B06 Coordinator.update(), which takes a verified session,
backs up the original Drive file, locks the resource, writes same ID and
reads back exact bytes. No raw SQL, file IDs or client IDs from caller.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_POST_TRADE = Path(__file__).with_name("post_trade_state.py")
_SPEC = spec_from_file_location("family_w8_post_trade_state", _POST_TRADE)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("POST_TRADE_MODULE_MISSING")
_MODULE = module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
append_post_trade = _MODULE.append_post_trade

TIME = "%Y-%m-%dT%H:%M:%SZ"


def now():
    return datetime.now(timezone.utc).strftime(TIME)


def require_text(value, name, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("INVALID_" + name)
    return value.strip()


def timestamp(value):
    value = require_text(value, "TIMESTAMP", 20)
    if len(value) != 20 or datetime.strptime(value, TIME).strftime(TIME) != value:
        raise ValueError("INVALID_TIMESTAMP")
    return value


def positive(value, name, *, allow_zero=False):
    try:
        x = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("INVALID_" + name) from None
    if not x.is_finite() or (x < 0 if allow_zero else x <= 0):
        raise ValueError("INVALID_" + name)
    return x


def minor_units(value):
    v = positive(value, "AMOUNT", allow_zero=True) * 100
    if v != v.to_integral_value() or v > 9_000_000_000_000_000_000:
        raise ValueError("AMOUNT_MINOR_PRECISION")
    return int(v)


def identity(db, client_id):
    row = db.execute("SELECT client_id FROM family_member_identity").fetchall()
    if len(row) != 1 or row[0][0] != client_id:
        raise PermissionError("FAMILY_IDENTITY_MISMATCH")


def existing(db, table, client, field, key):
    return db.execute("SELECT 1 FROM " + table + " WHERE client_id=? AND " + field + "=?", (client, key)).fetchone() is not None


def target(db, client, data, *, previous_version="AUTO"):
    if data.get("confirmed") is not True:
        raise ValueError("TARGET_OWNER_CONFIRMATION_REQUIRED")
    ref = require_text(data.get("source_reference"), "SOURCE_REFERENCE", 240)
    rows = data.get("allocations")
    if not isinstance(rows, list) or not rows or len(rows) > 100:
        raise ValueError("INVALID_ALLOCATION_ROWS")
    parsed = []
    used = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("INVALID_ALLOCATION_ROW")
        key = require_text(row.get("instrument_key"), "INSTRUMENT_KEY", 100)
        if key in used or not existing(db, "portfolio_instrument", client, "instrument_key", key):
            raise ValueError("INVALID_ALLOCATION_INSTRUMENT")
        used.add(key)
        weight = positive(row.get("weight"), "WEIGHT", allow_zero=True) * 1000000
        if weight != weight.to_integral_value():
            raise ValueError("WEIGHT_PRECISION")
        if weight > 0:
            parsed.append((key, int(weight)))
    if sum(w for _, w in parsed) != 1000000:
        raise ValueError("TARGET_TOTAL_MUST_EQUAL_ONE")
    target_key = require_text(data.get("target_key", "MAIN"), "TARGET_KEY", 80)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", target_key):
        raise ValueError("INVALID_TARGET_KEY")
    version = db.execute("SELECT MAX(version_no) FROM final_target_version WHERE client_id=? AND target_key=?",
                         (client, target_key)).fetchone()[0]
    version = (version or 0) + 1
    previous = (version - 1 or None) if previous_version == "AUTO" else previous_version
    stamp = now()
    db.execute("""INSERT INTO final_target_version
        (client_id,target_key,version_no,previous_version_no,lifecycle_state,completeness_state,
        origin_kind,origin_source_kind,origin_source_ref,created_at_utc)
        VALUES(?,?,?,?,'DRAFT','COMPLETE','CLIENT_INPUT','OWNER_VERIFIED',?,?)""",
        (client,target_key,version,previous,ref,stamp))
    for key,weight in parsed:
        db.execute("""INSERT INTO final_target_allocation
          (client_id,target_key,version_no,instrument_key,weight_units,allocation_state,
           allocation_source_kind,allocation_source_ref,created_at_utc)
          VALUES(?,?,?,?,?,'ACCEPTED','OWNER_VERIFIED',?,?)""",
          (client,target_key,version,key,weight,ref,stamp))
    # Formal schema requires draft -> allocation rows -> atomic confirmation.
    db.execute("""UPDATE final_target_version
       SET lifecycle_state='CONFIRMED',confirmed_by='AUTHORIZED_REPRESENTATIVE',
           confirmation_source_kind='OWNER_VERIFIED',confirmation_source_ref=?,
           confirmed_at_utc=?
       WHERE client_id=? AND target_key=? AND version_no=? AND lifecycle_state='DRAFT'""",
       (ref,stamp,client,target_key,version))
    return {"status":"STORED","operation":"adjust_target","version":version,
            "allocations":len(parsed),"weight_units":1000000,"client_id":client,
            "trade_authorization":"NONE"}


def funding_record(data):
    posted = data.get("already_posted", False)
    if not isinstance(posted, bool):
        raise ValueError("INVALID_FUNDING_POSTED_STATUS")
    currency = require_text(data.get("currency"), "CURRENCY", 3)
    if not re.fullmatch("[A-Z]{3}", currency):
        raise ValueError("INVALID_CURRENCY")
    return {
        "source_id": require_text(data.get("source_id"), "SOURCE_ID", 120),
        "source_reference": require_text(data.get("source_reference"), "SOURCE_REFERENCE", 240),
        "account_key": require_text(data.get("account_key"), "ACCOUNT_KEY", 80),
        "currency": currency,
        "amount_minor": minor_units(data.get("amount")),
        "as_of_utc": timestamp(data.get("as_of_utc")),
        "already_posted": posted,
    }


def funding(db, client, data):
    identity(db, client)
    return {"status": "USE_CURRENT_MENU06",
            "text": "請在原對話使用「06｜投資資金進出」。",
            "trade_authorization": "NONE"}


def store_funding(db, client, record, *, require_existing=False):
    source_id, ref = record["source_id"], record["source_reference"]
    account, currency = record["account_key"], record["currency"]
    amount = record["amount_minor"]
    identity(db, client)
    if not existing(db, "cash_account_scope", client, "account_key", account):
        raise ValueError("CASH_ACCOUNT_SCOPE_NOT_CONFIRMED")
    scope = (client, account, currency)
    if db.execute("SELECT 1 FROM cash_account_scope WHERE client_id=? AND account_key=? AND currency_code=?",
                  scope).fetchone() is None:
        raise ValueError("CASH_CURRENCY_SCOPE_NOT_CONFIRMED")

    result = {"operation": "new_funding", "amount_minor": amount, "currency": currency,
              "account_key": account, "source_reference": ref, "trade_authorization": "NONE"}
    if not amount:
        return {**result, "status": "FUNDING_ZERO"}

    rows = db.execute(
        """SELECT source_id,source_reference,account_key,currency_code,amount_minor,
                  source_kind,source_state,evidence_state
             FROM funding_source WHERE client_id=? AND
               (source_id=? OR (account_key=? AND currency_code=? AND source_reference=?))""",
        (client, source_id, account, currency, ref),
    ).fetchall()
    if any(row[1:5] != (ref, account, currency, amount) for row in rows):
        raise ValueError("FUNDING_SOURCE_CONFLICT")
    if len(rows) > 1:
        return {**result, "status": "FUNDING_SOURCE_NEEDS_RECONCILIATION"}
    posted = db.execute(
        """SELECT 1 FROM cash_balance_snapshot WHERE client_id=? AND account_key=?
               AND currency_code=? AND source_reference=? AND data_state='VERIFIED'
               AND normalized_settled_minor IS NOT NULL AND as_of_utc<=? LIMIT 1""",
        (*scope, ref, record["as_of_utc"]),
    ).fetchone()
    if record["already_posted"] or posted:
        return {**result, "status": "FUNDING_ALREADY_POSTED"}

    if rows:
        known_id, *_details, kind, state, evidence = rows[0]
        if (kind, state, evidence) == ("PLANNED_CONTRIBUTION", "PLANNED", "VERIFIED"):
            return {**result, "status": "FUNDING_ALREADY_RECORDED", "source_id": known_id}
        return {**result, "status": "FUNDING_SOURCE_NEEDS_RECONCILIATION", "source_id": known_id}

    if require_existing:
        raise RuntimeError("FUNDING_RECEIPT_SOURCE_CHANGED")
    return funding(db, client, record)


def profile(db,client,data):
    key=require_text(data.get("field_key"),"PROFILE_FIELD",120)
    ref=require_text(data.get("source_reference"),"SOURCE_REFERENCE",240)
    value=require_text(data.get("value"),"PROFILE_VALUE",1000)
    meta=db.execute("SELECT value_type,allowed_values FROM personal_profile_field_catalog WHERE field_key=?",
                   (key,)).fetchone()
    if meta is None:
        raise ValueError("UNKNOWN_PROFILE_FIELD")
    kind,values=meta
    if kind=="ENUM" and value not in json.loads(values):
        raise ValueError("PROFILE_ENUM_INVALID")
    col={"TEXT":"value_text","ENUM":"value_text","INTEGER":"value_integer",
         "DECIMAL":"value_real","BOOLEAN":"value_boolean","DATE":"value_date"}[kind]
    if kind=="INTEGER": value=int(value)
    if kind=="DECIMAL": value=float(positive(value,"PROFILE_DECIMAL",allow_zero=True))
    if kind=="BOOLEAN" and value not in ("0","1"):
        raise ValueError("PROFILE_BOOLEAN_INVALID")
    if kind=="BOOLEAN": value=int(value)
    if kind=="DATE" and len(value)!=10:raise ValueError("PROFILE_DATE_INVALID")
    cols={"value_text":None,"value_integer":None,"value_real":None,"value_boolean":None,"value_date":None}
    cols[col]=value
    old=db.execute("SELECT recorded_at_utc FROM personal_profile_attribute WHERE client_id=? AND field_key=?",
                   (client,key)).fetchone()
    stamp=now()
    db.execute("""INSERT INTO personal_profile_attribute
       (client_id,field_key,value_state,value_text,value_integer,value_real,value_boolean,value_date,
        source_kind,source_reference,recorded_at_utc,updated_at_utc)
       VALUES(?,?,'KNOWN',?,?,?,?,?,'OWNER_VERIFIED',?, ?,?)
       ON CONFLICT(client_id,field_key) DO UPDATE SET
         value_state=excluded.value_state,value_text=excluded.value_text,
         value_integer=excluded.value_integer,value_real=excluded.value_real,
         value_boolean=excluded.value_boolean,value_date=excluded.value_date,
         source_kind=excluded.source_kind,source_reference=excluded.source_reference,
         updated_at_utc=excluded.updated_at_utc""",
        (client,key,cols["value_text"],cols["value_integer"],cols["value_real"],
         cols["value_boolean"],cols["value_date"],ref,old[0] if old else stamp,stamp))
    return {"status":"STORED","operation":"update_profile","field_key":key,
            "trade_authorization":"NONE"}


def record_current_holdings(db, client, data):
    """Save current holdings supplied as text or transcribed by ChatGPT from an image."""
    if set(data) != {"event_kind", "source_reference", "as_of_utc",
                     "account_key", "positions"}:
        raise ValueError("HOLDINGS_SCREENSHOT_FIELDS_INVALID")
    account = require_text(data["account_key"], "ACCOUNT_KEY", 80)
    if not existing(db, "portfolio_account", client, "account_key", account):
        raise ValueError("EVENT_ACCOUNT_UNKNOWN")
    ref = require_text(data["source_reference"], "SOURCE_REFERENCE", 240)
    as_of = timestamp(data["as_of_utc"])
    rows = data["positions"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise ValueError("HOLDINGS_SCREENSHOT_POSITIONS_REQUIRED")

    positions = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"ticker", "quantity", "exchange_code", "currency"}:
            raise ValueError("HOLDINGS_SCREENSHOT_ROW_INVALID")
        ticker = require_text(row.get("ticker"), "TICKER", 40).upper()
        exchange = row.get("exchange_code")
        if exchange is not None:
            exchange = require_text(exchange, "EXCHANGE", 30).upper()
        currency = row.get("currency")
        if currency is not None and (not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency)):
            raise ValueError("INVALID_CURRENCY")
        raw_quantity = str(row.get("quantity"))
        if not re.fullmatch(r"[0-9]{1,38}(?:\.[0-9]{1,18})?", raw_quantity):
            raise ValueError("HOLDINGS_SCREENSHOT_QUANTITY_INVALID:" + ticker)
        quantity = format(Decimal(raw_quantity), "f")
        if "." in quantity:
            quantity = quantity.rstrip("0").rstrip(".")
        matches = db.execute("""SELECT instrument_key, exchange_code, quote_currency
            FROM portfolio_instrument WHERE client_id=? AND upper(ticker)=?""", (client, ticker)).fetchall()
        matching = [key for key, venue, quote in matches
                    if (not exchange or not venue or venue.upper() == exchange)
                    and (not currency or not quote or quote == currency)]
        if len(matching) > 1 or (matches and not matching):
            raise ValueError("HOLDINGS_SCREENSHOT_INSTRUMENT_AMBIGUOUS:" + ticker)
        if matching:
            key = matching[0]
        else:
            if not exchange or not currency or Decimal(quantity) == 0:
                raise ValueError("HOLDINGS_SCREENSHOT_INSTRUMENT_DETAILS_REQUIRED:" + ticker)
            key = "POST11-" + sha256((ticker + "|" + exchange + "|" + currency).encode()).hexdigest()[:32]
            db.execute("""INSERT INTO portfolio_instrument
                (client_id,instrument_key,instrument_type,ticker,exchange_code,quote_currency,
                 identity_state,source_kind,source_reference,as_of_utc,created_at_utc)
                VALUES (?,?,'UNKNOWN',?,?,?,'KNOWN','OWNER_VERIFIED',?,?,?)""",
                       (client, key, ticker, exchange, currency, ref, as_of, now()))
        if key in seen:
            raise ValueError("HOLDINGS_SCREENSHOT_DUPLICATE_INSTRUMENT:" + ticker)
        seen.add(key)
        positions.append({"account_key": account, "instrument_key": key, "quantity": quantity})
    positions.sort(key=lambda position: position["instrument_key"])
    fingerprint = sha256(json.dumps([account, ref, as_of, positions], sort_keys=True).encode()).hexdigest()
    event_id = "HOLDINGS-SCREEN-" + fingerprint[:40]
    if db.execute("SELECT 1 FROM portfolio_event WHERE client_id=? AND event_id=?",
                  (client, event_id)).fetchone():
        return menu11_saved_receipt(db, client, event_id, position_updated=True)

    summary = {"entity_kind": "POSITION", "entity_key": account, "field_name": "snapshot_position_count",
               "after_value": str(len(positions)), "value_type": "DECIMAL_TEXT"}
    return record_event(db, client, {
        "event_id": event_id, "event_kind": "POSITION_CORRECTION",
        "event_occurred_at_utc": as_of, "source_reference": ref, "account_key": account,
        "changes": [summary],
        "post_trade_state": {"owner_confirmed": True, "evidence_reference": ref,
                             "as_of_utc": as_of, "positions": positions},
    })


def menu11_decimal(value, field, *, allow_zero=False):
    raw = str(value)
    if not re.fullmatch(r"[0-9]{1,38}(?:\.[0-9]{1,18})?", raw):
        raise ValueError("MENU11_INVALID_" + field)
    amount = positive(raw, field, allow_zero=allow_zero)
    text = format(amount, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


_EXECUTION_PREFIX = "BROKER_EXECUTION:"


def _execution_id(data, reference):
    tagged = (require_text(reference[len(_EXECUTION_PREFIX):], "BROKER_EXECUTION_ID", 160)
              if reference.startswith(_EXECUTION_PREFIX) else None)
    supplied = data.get("broker_execution_id")
    if supplied is None:
        return tagged
    supplied = require_text(supplied, "BROKER_EXECUTION_ID", 160)
    if tagged is not None and tagged != supplied:
        raise ValueError("MENU11_BROKER_EXECUTION_ID_CONFLICT")
    return supplied


def _execution_event(db, client, account, execution):
    rows = db.execute("""SELECT event_id FROM _family_menu11_execution
        WHERE client_id=? AND account_key=? AND broker_execution_id=?
        UNION
        SELECT event_id FROM portfolio_event
        WHERE client_id=? AND account_key=? AND source_reference=? AND event_kind IN ('BUY','SELL')""",
        (client, account, execution, client, account, _EXECUTION_PREFIX + execution)).fetchall()
    if len(rows) > 1:
        raise ValueError("MENU11_BROKER_EXECUTION_ALREADY_AMBIGUOUS")
    return rows[0][0] if rows else None


def _buy_line_reference(reference):
    # Require a document plus a specific line locator. A filename, order
    # number, date or an unqualified document reference alone is not a fill.
    return re.search(
        r"(?<=\S)[:/#|@;._\s-]+(?:row|line|detail|明細列|列|行)[:/#|@;._=\s-]*[\w-]+$",
        reference, re.IGNORECASE) is not None


def _trade_row_event(db, client, account, currency, reference, event_id, side):
    rows = [saved_id for (saved_id,) in db.execute(
        """SELECT e.event_id FROM portfolio_event e
           WHERE e.client_id=? AND e.account_key=? AND e.event_kind=?
             AND e.source_reference=? AND EXISTS (
                 SELECT 1 FROM portfolio_event_change c
                 WHERE c.client_id=e.client_id AND c.event_id=e.event_id
                   AND c.field_name='filled_price' AND c.currency_code=?
             )""", (client, account, side, reference, currency))]
    if event_id in rows:
        return event_id
    if len(rows) > 1:
        raise ValueError("MENU11_SOURCE_ROW_AMBIGUOUS")
    return rows[0] if rows else None


def _execution_receipt(db, client, event_id, account, side, when, instrument, execution, changes, *,
                       conflict="MENU11_BROKER_EXECUTION_FACTS_CONFLICT"):
    saved = db.execute("""SELECT account_key,event_kind,event_occurred_at_utc,instrument_key,source_reference
        FROM portfolio_event WHERE client_id=? AND event_id=?""", (client, event_id)).fetchone()
    if (saved is None or tuple(saved[:3]) != (account, side, when)
            or (saved[3] and instrument and saved[3] != instrument)
            or _execution_id({"broker_execution_id": execution}, saved[4]) != execution):
        raise ValueError(conflict)
    fields = {key: (value, currency) for key, value, currency in db.execute(
        """SELECT field_name,after_value,currency_code FROM portfolio_event_change
           WHERE client_id=? AND event_id=?""", (client, event_id))}
    if any(fields.get(row["field_name"]) != (row["after_value"], row["currency_code"])
           for row in changes[:5]):
        raise ValueError(conflict)
    return menu11_saved_receipt(db, client, event_id, position_updated="position_after" in fields)


def record_filled_trade(db, client, data):
    """Record a confirmed execution and, when supplied, its resulting position."""
    required = {"event_kind", "event_id", "source_reference", "event_occurred_at_utc",
                "account_key", "ticker", "side", "quantity", "price", "currency"}
    optional = {"instrument_key", "position_after", "position_as_of_utc", "broker_execution_id"}
    if required - data.keys() or data.keys() - (required | optional):
        raise ValueError("MENU11_FILLED_TRADE_FIELDS_INVALID")
    event_id = require_text(data["event_id"], "EVENT_ID", 120)
    ref = require_text(data["source_reference"], "SOURCE_REFERENCE", 240)
    execution = _execution_id(data, ref)
    when = timestamp(data["event_occurred_at_utc"])
    account = require_text(data["account_key"], "ACCOUNT_KEY", 80)
    if not existing(db, "portfolio_account", client, "account_key", account):
        raise ValueError("EVENT_ACCOUNT_UNKNOWN")
    ticker = require_text(data["ticker"], "TICKER", 40).upper()
    side = data["side"]
    currency = data["currency"]
    if side not in ("BUY", "SELL"):
        raise ValueError("MENU11_INVALID_SIDE")
    if not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency):
        raise ValueError("INVALID_CURRENCY")
    quantity = menu11_decimal(data["quantity"], "QUANTITY")
    price = menu11_decimal(data["price"], "PRICE")
    has_position = "position_after" in data
    if "position_as_of_utc" in data and not has_position:
        raise ValueError("MENU11_RESULTING_POSITION_REQUIRED")
    instrument = data.get("instrument_key")
    if instrument is not None:
        instrument = require_text(instrument, "INSTRUMENT_KEY", 100)
    if instrument is not None or has_position:
        keys = [key for (key,) in db.execute("""SELECT instrument_key
            FROM portfolio_instrument WHERE client_id=? AND upper(ticker)=?
              AND (quote_currency=? OR quote_currency IS NULL)""", (client, ticker, currency))]
        if instrument is None and len(keys) == 1:
            instrument = keys[0]
        if instrument is None or instrument not in keys:
            raise ValueError("MENU11_TRADE_INSTRUMENT_UNRESOLVED")

    def field(name, value, value_type="TEXT", currency_code=None):
        return {"entity_kind": "POSITION", "entity_key": instrument,
                "field_name": name, "after_value": value, "value_type": value_type,
                "currency_code": currency_code}

    changes = [field("account_key", account), field("ticker", ticker),
               field("side", side), field("filled_quantity", quantity, "DECIMAL_TEXT"),
               field("filled_price", price, "DECIMAL_TEXT", currency)]
    post = None
    if has_position:
        after = menu11_decimal(data["position_after"], "RESULTING_QUANTITY", allow_zero=True)
        observed = timestamp(data.get("position_as_of_utc", when))
        if observed < when:
            raise ValueError("MENU11_RESULTING_POSITION_BEFORE_TRADE")
        changes += [field("position_after", after, "DECIMAL_TEXT"), field("position_as_of_utc", observed)]
        post = {"owner_confirmed": True, "evidence_reference": ref, "as_of_utc": observed,
                "positions": [{"account_key": account, "instrument_key": instrument, "quantity": after}]}

    old = db.execute("""SELECT payload_hash,account_key,instrument_key,source_reference
        FROM portfolio_event WHERE client_id=? AND event_id=?""", (client, event_id)).fetchone()
    if execution is not None:
        db.execute("""CREATE TABLE IF NOT EXISTS _family_menu11_execution (
            client_id TEXT NOT NULL, account_key TEXT NOT NULL, broker_execution_id TEXT NOT NULL,
            event_id TEXT NOT NULL, PRIMARY KEY (client_id, account_key, broker_execution_id),
            UNIQUE (client_id,event_id),
            FOREIGN KEY (client_id,event_id) REFERENCES portfolio_event(client_id,event_id))""")
        canonical = _execution_event(db, client, account, execution)
        if canonical is not None and old is not None and canonical != event_id:
            raise ValueError("MENU11_EVENT_ID_CONFLICT")
        if canonical is None and old is not None and old[3] != ref:
            raise ValueError("MENU11_ORIGINAL_EXECUTION_REFERENCE_REQUIRED")
        if canonical is not None or old is not None:
            event_id = canonical or event_id
            receipt = _execution_receipt(db, client, event_id, account, side, when, instrument, execution, changes)
            _link_execution(db, client, account, execution, event_id)
            return receipt
    elif side == "SELL" or _buy_line_reference(ref):
        # The reference identifies the original evidence and its individual line.
        canonical = _trade_row_event(db, client, account, currency, ref, event_id, side)
        if canonical is not None:
            if old is not None and canonical != event_id:
                raise ValueError("MENU11_EVENT_ID_CONFLICT")
            receipt = _execution_receipt(db, client, canonical, account, side, when, instrument, None, changes,
                                         conflict="MENU11_SOURCE_ROW_FACTS_CONFLICT")
            return {**receipt, "source_row_replay": True}
    if old:
        fingerprint = event_payload_hash(side, when, changes)
        if tuple(old[:3]) == (fingerprint, account, instrument):
            return menu11_saved_receipt(db, client, event_id, position_updated=has_position)
        if old[3] != ref or "position_as_of_utc" not in data:
            raise ValueError("MENU11_EVENT_ID_CONFLICT")
        return _execution_receipt(db, client, event_id, account, side, when, instrument, None, changes)

    receipt = record_event(db, client, dict(event_id=event_id, event_kind=side,
        source_reference=ref, event_occurred_at_utc=when, account_key=account,
        instrument_key=instrument, changes=changes, post_trade_state=post))
    if execution is not None:
        _link_execution(db, client, account, execution, event_id)
    return receipt


def replayed_position_evidence(db, client, data, event_id):
    """Separate later inline holdings evidence from the already recorded fill."""
    if "position_after" not in data or "position_as_of_utc" not in data:
        return None
    quantity = menu11_decimal(data["position_after"], "RESULTING_QUANTITY", allow_zero=True)
    observed = timestamp(data.get("position_as_of_utc", data["event_occurred_at_utc"]))
    original = dict(db.execute("""SELECT field_name,after_value FROM portfolio_event_change
        WHERE client_id=? AND event_id=? AND field_name IN ('position_after','position_as_of_utc')""",
                               (client, event_id)))
    if (quantity, observed) == (original.get("position_after"), original.get("position_as_of_utc")):
        return None
    return {"source_reference": data["source_reference"], "as_of_utc": observed,
            "positions": [{"ticker": data["ticker"], "quantity": quantity}]}


def _link_execution(db, client, account, execution, event_id):
    saved = db.execute("""SELECT account_key,broker_execution_id FROM _family_menu11_execution
        WHERE client_id=? AND event_id=?""", (client, event_id)).fetchone()
    if saved is None:
        db.execute("INSERT INTO _family_menu11_execution VALUES (?,?,?,?)",
                   (client, account, execution, event_id))
    elif tuple(saved) != (account, execution):
        raise ValueError("MENU11_BROKER_EXECUTION_ID_CONFLICT")


def menu11_saved_receipt(db, client, event_id, *, position_updated):
    """Reconstruct the original position result when a saved request is retried."""
    sync = None
    if position_updated:
        run = "W8-POST11-" + sha256((client + ":" + event_id).encode()).hexdigest()[:32]
        rows = db.execute("""SELECT i.value_text FROM portfolio_snapshot_item i
            JOIN portfolio_snapshot_run r ON r.client_id=i.client_id AND r.run_id=i.run_id
            WHERE i.client_id=? AND i.run_id=? AND r.run_state='SEALED'
              AND i.domain_code=? AND i.field_key='quantity_decimal' AND i.value_state='KNOWN'""",
                          (client, run, _MODULE.DOMAIN)).fetchall()
        if not rows:
            raise RuntimeError("MENU11_SAVED_POSITION_RECEIPT_MISSING")
        sync = {"status": "POST_TRADE_SYNC_SAVED", "positions": len(rows),
                "closed_positions": sum(Decimal(quantity) == 0 for (quantity,) in rows),
                "cash_accounts": 0, "trade_authorization": "NONE"}
    changes = db.execute("SELECT count(*) FROM portfolio_event_change WHERE client_id=? AND event_id=?",
                         (client, event_id)).fetchone()[0]
    return {"status": "STORED", "operation": "record_event", "event_id": event_id,
            "already_recorded": True, "changes": changes, "position_updated": position_updated,
            "post_trade_sync": sync, "trade_authorization": "NONE"}


def event_payload_hash(kind, when, changes):
    canonical = json.dumps({"kind": kind, "at": when, "changes": changes},
                           sort_keys=True, ensure_ascii=False, allow_nan=False)
    return sha256(canonical.encode()).hexdigest()


def record_event(db,client,data):
    if data.get("event_kind") in ("CURRENT_HOLDINGS", "HOLDINGS_SCREENSHOT"):
        return record_current_holdings(db, client, data)
    if data.get("event_kind") == "FILLED_TRADE":
        return record_filled_trade(db, client, data)
    event_id=require_text(data.get("event_id"),"EVENT_ID",120)
    event_kind=require_text(data.get("event_kind"),"EVENT_KIND",70)
    source_ref=require_text(data.get("source_reference"),"SOURCE_REFERENCE",240)
    when=timestamp(data.get("event_occurred_at_utc"))
    changes=data.get("changes")
    if not isinstance(changes,list) or not 1<=len(changes)<=50:
        raise ValueError("EVENT_CHANGES_REQUIRED")
    account=data.get("account_key")
    instrument=data.get("instrument_key")
    if account is not None and not existing(db,"portfolio_account",client,"account_key",account):
        raise ValueError("EVENT_ACCOUNT_UNKNOWN")
    if instrument is not None and not existing(db,"portfolio_instrument",client,"instrument_key",instrument):
        raise ValueError("EVENT_INSTRUMENT_UNKNOWN")
    stamp=now()
    db.execute("""INSERT INTO portfolio_event
      (client_id,event_id,event_kind,event_occurred_at_utc,received_at_utc,
       source_kind,source_namespace,source_reference,evidence_state,event_state,
       payload_hash,account_key,instrument_key,created_at_utc)
      VALUES(?,?,?,?,?,'OWNER_VERIFIED','FAMILY','?','NEEDS_REVIEW','DRAFT',?,?,?,?)""".replace("'?'","?"),
      (client,event_id,event_kind,when,stamp,source_ref,event_payload_hash(event_kind, when, changes),
       account,instrument,stamp))
    kinds={"POSITION","CASH","ACCOUNT","INSTRUMENT","FUNDING","TARGET","SGOV_ROLE","OTHER"}
    for i,row in enumerate(changes,1):
        if not isinstance(row,dict) or row.get("entity_kind") not in kinds:
            raise ValueError("EVENT_CHANGE_INVALID")
        field=require_text(row.get("field_name"),"CHANGE_FIELD",120)
        val=require_text(row.get("after_value"),"AFTER_VALUE",240)
        ccy=row.get("currency_code")
        typ=row.get("value_type","TEXT")
        if typ not in ("TEXT","DECIMAL_TEXT","INTEGER_MINOR","BOOLEAN"):
            raise ValueError("CHANGE_TYPE_INVALID")
        db.execute("""INSERT INTO portfolio_event_change
            (client_id,event_id,change_no,entity_kind,entity_key,field_name,
             before_state,before_value,after_state,after_value,value_type,currency_code,
             source_reference,recorded_at_utc)
            VALUES(?,?,?,?,?,?,'UNKNOWN',NULL,'KNOWN',?,?,?,?,?)""",
            (client,event_id,i,row["entity_kind"],row.get("entity_key"),field,val,typ,ccy,source_ref,stamp))
    # This records the actual, evidenced transaction/correction for review.
    # It does not invent settled cash, filled shares or change positions.
    # If the owner also supplies the actual post-trade positions/cash, append
    # the exact resulting snapshot in this same B06 write transaction.
    # Otherwise keep the event only, with no fabricated cash or filled shares.
    synced = append_post_trade(db, client, event_id,
                               data.get("post_trade_state"), stamp)
    return {"status":"STORED","operation":"record_event","event_id":event_id,
            "changes":len(changes),"position_updated":bool(synced and synced["positions"]),
            "post_trade_sync":synced,"trade_authorization":"NONE"}


def save_holdings_review(db, client, record):
    review_id = require_text(record.get("review_id"), "REVIEW_ID", 32)
    file_id = require_text(record.get("file_id"), "OFFICIAL_FILE_ID")
    if (not re.fullmatch(r"[0-9a-f]{32}", review_id)
            or record.get("adoption_status") != "NOT_ADOPTED"
            or record.get("suggestion", {}).get("review_id") != review_id
            or record.get("suggestion", {}).get("adoption_status") != "NOT_ADOPTED"):
        raise ValueError("INVALID_HOLDINGS_REVIEW_RECORD")
    scope = json.dumps([client, file_id, review_id], ensure_ascii=False, separators=(",", ":"))
    operation_id = sha256(("holdings-review:" + scope).encode()).hexdigest()
    receipt_id = sha256(("holdings-review-receipt:" + scope).encode()).hexdigest()
    db.execute("""CREATE TABLE IF NOT EXISTS holdings_review_record (
        client_id TEXT NOT NULL, review_id TEXT NOT NULL,
        operation_id TEXT NOT NULL UNIQUE, receipt_id TEXT NOT NULL UNIQUE,
        saved_at_utc TEXT NOT NULL, record_json TEXT NOT NULL,
        PRIMARY KEY (client_id, review_id))""")
    sql = """SELECT operation_id, receipt_id, saved_at_utc, record_json FROM holdings_review_record
             WHERE client_id=? AND review_id=?"""
    key = (client, review_id)
    row = db.execute(sql, key).fetchone()
    if row is None:
        encoded = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        row = (operation_id, receipt_id, now(), encoded)
        db.execute("INSERT INTO holdings_review_record VALUES (?,?,?,?,?,?)", (*key, *row))
    if row[:2] != (operation_id, receipt_id) or db.execute(sql, key).fetchall() != [row]:
        raise ValueError("HOLDINGS_REVIEW_RECEIPT_MISMATCH")
    return {
        "status": "STORED", "review_id": review_id, "operation_id": row[0],
        "receipt_id": row[1], "saved_at_utc": row[2], "adoption_status": "NOT_ADOPTED",
        "readback_checks": [(sql, key, [row])],
    }


def adopt_holdings_review(db, client, data):
    review, event = data["review"], data["event"]
    preview, old = review["suggestion"], review["checked_target"]
    file_id, review_id = review["file_id"], review["review_id"]
    key = old["target_key"]
    binding = {name: preview[name] for name in (
        "review_id", "suggestion_version", "content_fingerprint", "snapshot_sha256",
    )} | {"target_fingerprint": preview["current_target"]["fingerprint"]}
    def canonical(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)

    preview_content = {name: value for name, value in preview.items()
                       if name not in ("suggestion_version", "content_fingerprint")}
    if (preview["kind"] != "COMPLETE_PREVIEW" or event.get("event") != "ADOPT_PREVIEW"
            or review_id != binding["review_id"] or review["snapshot_sha256"] != binding["snapshot_sha256"]
            or sha256(canonical(preview_content).encode()).hexdigest() != binding["content_fingerprint"]
            or any(event.get(name) != value for name, value in binding.items())
            or not re.fullmatch(r"[0-9a-f]{32}", event.get("confirmation_id", ""))):
        raise ValueError("HOLDINGS_ADOPTION_CONFIRMATION_MISMATCH")
    db.execute("""CREATE TABLE IF NOT EXISTS holdings_review_adoption (
        client_id TEXT NOT NULL, review_id TEXT NOT NULL, receipt_json TEXT NOT NULL,
        PRIMARY KEY(client_id, review_id))""")
    params = (client, review_id)
    receipt_sql = "SELECT receipt_json FROM holdings_review_adoption WHERE client_id=? AND review_id=?"
    existing_receipt = db.execute(receipt_sql, params).fetchone()
    if existing_receipt:
        receipt = json.loads(existing_receipt[0])
        if receipt["binding"] != binding or receipt["file_id"] != file_id:
            raise ValueError("HOLDINGS_REVIEW_ALREADY_ADOPTED")
        return {"status": "STORED", "receipt": receipt, "readback_checks": [(receipt_sql, params, [existing_receipt])]}

    previous = db.execute("""SELECT MAX(version_no) FROM final_target_version
        WHERE client_id=? AND target_key=? AND lifecycle_state='CONFIRMED'
        AND julianday(confirmed_at_utc)<=julianday(?)""", (client, key, now())).fetchone()[0]
    if (old["source"] == "SQLITE" and previous != old["version"]
            or old["source"] == "DOCUMENT" and previous is not None
            or old["source"] not in ("SQLITE", "DOCUMENT")):
        raise ValueError("HOLDINGS_ADOPTION_TARGET_CHANGED")
    units = preview["weight_units"]
    if (not isinstance(units, dict) or not units
            or any(type(value) is not int or value < 0 for value in units.values())
            or sum(units.values()) != 1_000_000):
        raise ValueError("INVALID_ADOPTION_WEIGHTS")
    roles = {role["instrument_key"]: role for role in old.get("document_roles", ())}
    if old["source"] == "DOCUMENT":
        missing_roles = [instrument for instrument in roles.keys() & units.keys()
                         if units[instrument] and not existing(db, "portfolio_instrument", client,
                                                              "instrument_key", instrument)]
        if missing_roles:
            registry = Path(__file__).with_name("family03_target.py")
            spec = spec_from_file_location("family12_original_03_role_writer", registry)
            if spec is None or spec.loader is None or not registry.is_file():
                raise ValueError("APPROVED_ROLE_WRITER_REQUIRED")
            module = module_from_spec(spec)
            spec.loader.exec_module(module)
            for instrument in sorted(missing_roles):
                role = {name: value for name, value in roles[instrument].items() if name != "instrument_key"}
                if module.register_role(db, client, role, now()) != instrument:
                    raise ValueError("APPROVED_ROLE_WRITER_MISMATCH")
    allocations = [{"instrument_key": instrument, "weight": str(Decimal(weight).scaleb(-6))}
                   for instrument, weight in sorted(units.items()) if weight]

    tables = ("final_target_version", "final_target_allocation")
    order = ("client_id,target_key,version_no", "client_id,target_key,version_no,instrument_key")
    prior = [db.execute(f"SELECT * FROM {table} ORDER BY {sort}").fetchall()
             for table, sort in zip(tables, order, strict=True)]
    saved = save_holdings_review(db, client, review)
    updated = target(db, client, {"confirmed": True, "source_reference": "MENU12-" + event["confirmation_id"],
                                  "target_key": key, "allocations": allocations}, previous_version=previous)
    new_key = (client, key, updated["version"])
    new_scope = "client_id=? AND target_key=? AND version_no=?"
    receipt = {"file_id": file_id, "binding": binding, "confirmation": event,
               "target_key": key, "previous_version": previous, "version": updated["version"],
               "previous_target": preview["current_target"], "adopted_weight_units": units,
               "adoption_status": "ADOPTED",
               "receipt_id": sha256(("adoption-receipt:" + saved["operation_id"]).encode()).hexdigest(),
               "operation_id": sha256(("adoption:" + saved["operation_id"]).encode()).hexdigest()}
    receipt_row = (canonical(receipt),)
    db.execute("INSERT INTO holdings_review_adoption VALUES (?,?,?)", (*params, *receipt_row))
    checks = [*saved["readback_checks"], (receipt_sql, params, [receipt_row])]
    for table, sort, before in zip(tables, order, prior, strict=True):
        historical = f"SELECT * FROM {table} WHERE NOT ({new_scope}) ORDER BY {sort}"
        current = f"SELECT * FROM {table} WHERE {new_scope} ORDER BY {sort}"
        new_rows = db.execute(current, new_key).fetchall()
        if db.execute(historical, new_key).fetchall() != before:
            raise RuntimeError("HOLDINGS_ADOPTION_MODIFIED_HISTORY")
        checks.extend(((historical, new_key, before), (current, new_key, new_rows)))
    version_sql = ("SELECT previous_version_no,lifecycle_state,confirmation_source_ref FROM final_target_version WHERE "
                   + new_scope)
    version_rows = [(previous, "CONFIRMED", "MENU12-" + event["confirmation_id"])]
    if db.execute(version_sql, new_key).fetchall() != version_rows:
        raise RuntimeError("HOLDINGS_ADOPTION_VERSION_MISMATCH")
    checks.append((version_sql, new_key, version_rows))
    allocations_sql = ("SELECT instrument_key,weight_units FROM final_target_allocation WHERE "
                       + new_scope + " ORDER BY instrument_key")
    expected = [(instrument, weight) for instrument, weight in sorted(units.items()) if weight]
    if db.execute(allocations_sql, new_key).fetchall() != expected:
        raise RuntimeError("HOLDINGS_ADOPTION_ALLOCATION_MISMATCH")
    checks.append((allocations_sql, new_key, expected))
    return {"status": "STORED", "receipt": receipt, "readback_checks": checks}


WRITERS={"adopt_holdings_review":adopt_holdings_review,"save_holdings_review":save_holdings_review,"adjust_target":target,"new_funding":funding,"update_profile":profile,
         "record_event":record_event}


def make_writer(operation, client_id):
    if operation not in WRITERS:
        raise ValueError("UNKNOWN_OFFICIAL_MUTATION")
    def write(db,payload):
        if not isinstance(payload,dict) or payload.get("client_id") != client_id:
            raise PermissionError("CLIENT_MISMATCH")
        identity(db,client_id)
        return WRITERS[operation](db,client_id,payload.get("record",{}))
    return write


def first_allocation(db, client, record):
    """Real-source initial positions/cash with a durable history snapshot.

    User-confirmed market value never turns into a fabricated share quantity.
    Account currency is inferred only from explicitly confirmed owner input.
    """
    if record.get("interview_confirmed") is not True:
        raise ValueError("CONFIRMED_INTERVIEW_REQUIRED")
    ref=require_text(record.get("confirmation_reference"),"CONFIRMATION_REFERENCE",240)
    as_of=timestamp(record.get("as_of_utc"))
    answers=record.get("mentor_answers")
    if not isinstance(answers,dict) or not answers:
        raise ValueError("MENTOR_ANSWERS_REQUIRED")
    holdings,cash=record.get("holdings"),record.get("cash")
    if not isinstance(holdings,list) or not isinstance(cash,list) or not (holdings or cash):
        raise ValueError("ASSETS_REQUIRED")
    account=require_text(record.get("account_key","INITIAL"),"ACCOUNT_KEY",80)
    if not re.fullmatch(r"[A-Za-z0-9_-]+",account):
        raise ValueError("INVALID_ACCOUNT_KEY")
    currency=(cash[0].get("currency") if cash else holdings[0].get("currency"))
    currency=require_text(currency,"CURRENCY",3).upper()
    if not re.fullmatch(r"[A-Z]{3}",currency):
        raise ValueError("INVALID_CURRENCY")
    if db.execute("SELECT 1 FROM currency_registry WHERE currency_code=?",(currency,)).fetchone() is None:
        raise ValueError("CURRENCY_NOT_REGISTERED")
    if not existing(db,"portfolio_account",client,"account_key",account):
        db.execute("""INSERT INTO portfolio_account
            (client_id,account_key,account_label,account_currency,account_state,source_kind,
             source_reference,as_of_utc,created_at_utc)
            VALUES(?,?,?,?,'KNOWN','OWNER_VERIFIED',?, ?, ?)""",
            (client,account,require_text(record.get("account_label","本人投資帳戶"),"ACCOUNT_LABEL",120),
             currency,ref,as_of,now()))
    run_id="FIRST01-"+sha256((client+":"+require_text(record.get("request_id"),"REQUEST_ID",120)).encode()).hexdigest()[:32]
    db.execute("""INSERT INTO portfolio_snapshot_run
      (client_id,run_id,as_of_utc,version_no,run_state,data_state,source_kind,source_reference,created_at_utc)
      VALUES(?,?,?,1,'DRAFT','PARTIAL','OWNER_VERIFIED',?,?)""",
       (client,run_id,as_of,ref,now()))
    items=[("PROFILE","MENTOR","interview_answers_json",json.dumps(answers,ensure_ascii=False,sort_keys=True),"TEXT",None)]
    seen=set()
    saved=0
    for h in holdings:
        if not isinstance(h,dict):raise ValueError("INVALID_HOLDING")
        ticker=require_text(h.get("ticker"),"TICKER",40).upper()
        hcur=require_text(h.get("currency"),"CURRENCY",3).upper()
        exchange=require_text(h.get("exchange","UNKNOWN"),"EXCHANGE",30).upper()
        label=require_text(h.get("display_name"),"DISPLAY_NAME",160)
        if not re.fullmatch("[A-Z0-9.^_-]+",ticker) or not re.fullmatch("[A-Z]{3}",hcur):
            raise ValueError("INVALID_HOLDING_IDENTITY")
        key=(ticker,exchange,hcur)
        if key in seen:raise ValueError("DUPLICATE_HOLDING")
        seen.add(key)
        existing_keys=db.execute("""SELECT instrument_key FROM portfolio_instrument
             WHERE client_id=? AND ticker=? AND exchange_code=? AND quote_currency=?""",
             (client,ticker,exchange,hcur)).fetchall()
        if len(existing_keys)>1: raise ValueError("AMBIGUOUS_INSTRUMENT")
        instrument=existing_keys[0][0] if existing_keys else "USER01-"+sha256(
            (client+":"+ticker+":"+exchange+":"+hcur).encode()).hexdigest()[:24]
        if not existing_keys:
            db.execute("""INSERT INTO portfolio_instrument
               (client_id,instrument_key,instrument_type,ticker,exchange_code,instrument_label,
                quote_currency,identity_state,source_kind,source_reference,as_of_utc,created_at_utc)
               VALUES(?,?,'STOCK',?,?,?,?,'KNOWN','OWNER_VERIFIED',?,?,?)""",
              (client,instrument,ticker,exchange,label,hcur,ref,as_of,now()))
        quantity=h.get("confirmed_quantity")
        if quantity is not None:
            qty=positive(quantity,"QUANTITY")
            qty=format(qty,'f')
            db.execute("""INSERT INTO portfolio_position
               (client_id,account_key,instrument_key,as_of_utc,quantity_decimal,cost_state,
                cost_source_kind,position_source_kind,position_source_reference,recorded_at_utc)
               VALUES(?,?,?,?,?,'UNKNOWN','NOT_PROVIDED','OWNER_VERIFIED',?,?)""",
              (client,account,instrument,as_of,qty,ref,now()))
            saved+=1
        if h.get("reported_market_value") is not None:
            mv=str(positive(h["reported_market_value"],"MARKET_VALUE",allow_zero=True))
            items.append(("HOLDING",instrument,"reported_market_value",mv,"DECIMAL_TEXT",hcur))
    for entry in cash:
        if not isinstance(entry,dict):raise ValueError("INVALID_CASH")
        cur=require_text(entry.get("currency"),"CURRENCY",3).upper()
        if not re.fullmatch("[A-Z]{3}",cur):raise ValueError("INVALID_CURRENCY")
        if not db.execute("SELECT 1 FROM currency_registry WHERE currency_code=?",(cur,)).fetchone():
            raise ValueError("CURRENCY_NOT_REGISTERED")
        if not db.execute("""SELECT 1 FROM cash_account_scope
          WHERE client_id=? AND account_key=? AND currency_code=?""",(client,account,cur)).fetchone():
            db.execute("""INSERT INTO cash_account_scope
              (client_id,account_key,currency_code,account_currency_state,source_kind,
               source_reference,created_at_utc) VALUES(?,?,?,?,'OWNER_VERIFIED',?,?)""",
              (client,account,cur,"MATCHED" if cur==currency else "ADDITIONAL_CURRENCY_VERIFIED",ref,now()))
        amount=minor_units(entry.get("reported_amount"))
        db.execute("""INSERT INTO cash_balance_snapshot
          (cash_snapshot_id,client_id,account_key,currency_code,as_of_utc,version,source_snapshot_id,
           reported_cash_minor,reported_cash_basis,data_state,source_kind,source_reference)
          VALUES(?,?,?,?,?,1,?,?,'UNKNOWN','NEEDS_REVIEW','OWNER_VERIFIED',?)""",
          (run_id+"-CASH-"+cur,client,account,cur,as_of,run_id,amount,ref))
        items.append(("CASH",account,"reported_amount_minor",str(amount),"INTEGER_MINOR",cur))
    for i,(domain,entity,field,value,kind,cur) in enumerate(items,1):
        db.execute("""INSERT INTO portfolio_snapshot_item
          (client_id,run_id,item_no,domain_code,entity_key,field_key,value_state,value_type,
           value_text,value_integer_minor,currency_code,source_kind,source_reference,recorded_at_utc)
          VALUES(?,?,?,?,?,?,'KNOWN',?,?,?,?, 'OWNER_VERIFIED',?,?)""",
          (client,run_id,i,domain,entity,field,kind,
           None if kind=="INTEGER_MINOR" else value,
           int(value) if kind=="INTEGER_MINOR" else None,cur,ref,now()))
    return {"status":"STORED","operation":"first_allocation","account_key":account,
            "run_id":run_id,"position_rows_added":saved,"cash_currencies":len(cash),
            "unconfirmed_quantities_retained_in_history":len(holdings)-saved,"trade_authorization":"NONE"}

WRITERS["first_allocation"]=first_allocation
