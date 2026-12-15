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

# Menu01.Listing.v1.0.0
from importlib.util import spec_from_file_location as _listing_spec, module_from_spec as _listing_module
_spec01 = _listing_spec("menu01_classification", Path(__file__).with_name("menu01_classification.py"))
_catalog01 = _listing_module(_spec01)
_spec01.loader.exec_module(_catalog01)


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


def target(db, client, data):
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
    stamp = now()
    db.execute("""INSERT INTO final_target_version
        (client_id,target_key,version_no,previous_version_no,lifecycle_state,completeness_state,
        origin_kind,origin_source_kind,origin_source_ref,created_at_utc)
        VALUES(?,?,?,?,'DRAFT','COMPLETE','CLIENT_INPUT','OWNER_VERIFIED',?,?)""",
        (client,target_key,version,version-1 if version>1 else None,ref,stamp))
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


def funding(db,client,data):
    source_id=require_text(data.get("source_id"),"SOURCE_ID",120)
    ref=require_text(data.get("source_reference"),"SOURCE_REFERENCE",240)
    account=require_text(data.get("account_key"),"ACCOUNT_KEY",80)
    currency=require_text(data.get("currency"),"CURRENCY",3)
    if not re.fullmatch("[A-Z]{3}", currency):
        raise ValueError("INVALID_CURRENCY")
    if not existing(db,"cash_account_scope",client,"account_key",account):
        raise ValueError("CASH_ACCOUNT_SCOPE_NOT_CONFIRMED")
    if db.execute("SELECT 1 FROM cash_account_scope WHERE client_id=? AND account_key=? AND currency_code=?",
                  (client,account,currency)).fetchone() is None:
        raise ValueError("CASH_CURRENCY_SCOPE_NOT_CONFIRMED")
    amount=minor_units(data.get("amount"))
    db.execute("""INSERT INTO funding_source
      (client_id,source_id,source_kind,source_state,account_key,currency_code,amount_minor,
       source_reference,as_of_utc,evidence_state,created_at_utc)
      VALUES(?,?,'PLANNED_CONTRIBUTION','PLANNED',?,?,?,?,?,'VERIFIED',?)""",
      (client,source_id,account,currency,amount,ref,timestamp(data.get("as_of_utc")),now()))
    return {"status":"STORED","operation":"new_funding","source_id":source_id,
            "amount_minor":amount,"currency":currency,"trade_authorization":"NONE"}


def profile(db,client,data):
    key=require_text(data.get("field_key"),"PROFILE_FIELD",120)
    ref=require_text(data.get("source_reference"),"SOURCE_REFERENCE",240)
    value=require_text(data.get("value"),"PROFILE_VALUE",1000)
    meta=db.execute("SELECT value_type,allowed_values FROM personal_profile_field_catalog WHERE field_key=?",
                   (key,)).fetchone()
    if meta is None:
        raise ValueError("UNKNOWN_PROFILE_FIELD")
    kind,values=meta
    if kind=="ENUM" and value not in (json.loads(values) if values.lstrip().startswith("[") else values.split("|")):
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


STAGE_LABELS = {
    "PRECAREER": "就業前", "EARLY_CAREER": "職涯初期", "MID_CAREER": "職涯中期",
    "LATE_CAREER": "職涯後期", "PRE_RETIREMENT": "退休前", "RETIRED": "已退休", "OTHER": "其他",
}
STAGE_INPUTS = {label: code for code, label in STAGE_LABELS.items()}
STAGE_INPUTS.update({"求學": "PRECAREER", "學生": "PRECAREER", "剛開始就業": "EARLY_CAREER",
                     "我剛開始工作": "EARLY_CAREER", "剛開始工作": "EARLY_CAREER",
                     "從求學轉為就業": "EARLY_CAREER", "從求學轉為剛就業": "EARLY_CAREER",
                     "從在職轉為退休": "RETIRED", "我從在職轉為退休": "RETIRED",
                     "退休": "RETIRED", "我已退休": "RETIRED"})


def life_stage_field(db):
    row = db.execute("""SELECT value_type, allowed_values FROM personal_profile_field_catalog
                        WHERE field_key='life_stage'""").fetchone()
    if row is None or row[0] != "ENUM":
        raise ValueError("LIFE_STAGE_FIELD_UNRESOLVED")
    return "life_stage", row[1].split("|")


def read_life_stage(db, client):
    """Read from this family's verified official database or isolated equivalent."""
    identity(db, client)
    key, allowed = life_stage_field(db)
    row = db.execute("""SELECT value_text, updated_at_utc FROM personal_profile_attribute
        WHERE client_id=? AND field_key=? AND value_state='KNOWN'""", (client, key)).fetchone()
    value = row[0] if row and row[0] in allowed else None
    return {"client_id": client, "field_key": key, "code": value,
            "label": STAGE_LABELS.get(STAGE_INPUTS.get(value, value)),
            "updated_at_utc": row[1] if value else None}


def stage_decision(db, client, record):
    current = read_life_stage(db, client)
    if (set(record) - {"field_key", "value", "source_reference"}
            or record.get("field_key", current["field_key"]) != current["field_key"]):
        return {"status": "STAGE_ONLY", "text": "選單 10 只更新本人的人生階段。"}
    raw = str(record.get("value", "")).strip().rstrip("。")
    code = STAGE_INPUTS.get(raw, raw)
    key, allowed = life_stage_field(db)
    stored = next((v for v in allowed if STAGE_INPUTS.get(v, v) == code), None)
    if code not in STAGE_LABELS or stored is None:
        question = "你目前是職涯初期、中期，還是後期？" if raw in ("就業", "在職", "已就業") else "你現在進入了哪個人生階段？"
        return {"status": "STAGE_REQUIRED", "text": question}
    label = STAGE_LABELS[code]
    if current["code"] == stored:
        return {"status": "UNCHANGED", "text": "目前已是這個階段：" + label}
    change = current["label"] + " → " + label if current["label"] else "首次登記：" + label
    return {"status": "CONFIRM_STAGE", "text": "請確認：" + change,
            "field_key": key, "value": stored, "change": change}


def update_life_stage(db, client, record):
    decision = stage_decision(db, client, record)
    if decision["status"] != "CONFIRM_STAGE":
        return decision
    profile(db, client, {"field_key": decision["field_key"], "value": decision["value"],
                        "source_reference": record["source_reference"]})
    return {"status": "STORED", "operation": "update_life_stage",
            "change": decision["change"], "stage": read_life_stage(db, client)}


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


def record_filled_trade(db, client, data):
    """Record a confirmed execution and, when supplied, its resulting position."""
    required = {"event_kind", "event_id", "source_reference", "event_occurred_at_utc",
                "account_key", "ticker", "side", "quantity", "price", "currency"}
    optional = {"instrument_key", "position_after", "position_as_of_utc"}
    if required - data.keys() or data.keys() - (required | optional):
        raise ValueError("MENU11_FILLED_TRADE_FIELDS_INVALID")
    event_id = require_text(data["event_id"], "EVENT_ID", 120)
    ref = require_text(data["source_reference"], "SOURCE_REFERENCE", 240)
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

    old = db.execute("""SELECT payload_hash,account_key,instrument_key
        FROM portfolio_event WHERE client_id=? AND event_id=?""", (client, event_id)).fetchone()
    if old:
        fingerprint = event_payload_hash(side, when, changes)
        if tuple(old) != (fingerprint, account, instrument):
            raise ValueError("MENU11_EVENT_ID_CONFLICT")
        return menu11_saved_receipt(db, client, event_id, position_updated=has_position)

    return record_event(db, client, dict(event_id=event_id, event_kind=side,
        source_reference=ref, event_occurred_at_utc=when, account_key=account,
        instrument_key=instrument, changes=changes, post_trade_state=post))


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


WRITERS={"adjust_target":target,"new_funding":funding,"update_profile":profile,
         "record_event":record_event, "update_life_stage":update_life_stage}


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
    fingerprint = sha256(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    # Menu01.Aliases.v1.0.1
    grouped = list(_catalog01.receipt_holdings(holdings))
    previous = db.execute("""SELECT value_text FROM portfolio_snapshot_item
        WHERE client_id=? AND run_id=? AND domain_code='PROFILE' AND entity_key='MENTOR'
          AND field_key='first_allocation_request'""", (client, run_id)).fetchone()
    if previous:
        if previous[0] != fingerprint:
            raise ValueError("INITIAL_SNAPSHOT_REQUEST_COLLISION")
        return {"status":"STORED","operation":"first_allocation","account_key":account,
                "run_id":run_id,"position_rows_added":sum(h.get("confirmed_quantity") is not None for h, _ in grouped),
                "cash_currencies":len(cash),"unconfirmed_quantities_retained_in_history":sum(h.get("confirmed_quantity") is None for h, _ in grouped),
                "trade_authorization":"NONE","duplicate":True}
    db.execute("""INSERT INTO portfolio_snapshot_run
      (client_id,run_id,as_of_utc,version_no,run_state,data_state,source_kind,source_reference,created_at_utc)
      VALUES(?,?,?,1,'DRAFT','PARTIAL','OWNER_VERIFIED',?,?)""",
       (client,run_id,as_of,ref,now()))
    items=[("PROFILE","MENTOR","interview_answers_json",json.dumps(answers,ensure_ascii=False,sort_keys=True),"TEXT",None)]
    items.append(("PROFILE","MENTOR","first_allocation_request",fingerprint,"TEXT",None))
    saved=0
    for h, symbols in grouped:
        if not isinstance(h,dict):raise ValueError("INVALID_HOLDING")
        ticker=require_text(h.get("ticker"),"TICKER",40).upper()
        hcur=require_text(h.get("currency"),"CURRENCY",3).upper()
        exchange=require_text(h.get("exchange","UNKNOWN"),"EXCHANGE",30).upper()
        label=require_text(h.get("display_name"),"DISPLAY_NAME",160)
        if not re.fullmatch("[A-Z0-9.^_-]+",ticker) or not re.fullmatch("[A-Z]{3}",hcur):
            raise ValueError("INVALID_HOLDING_IDENTITY")
        ticker,exchange,hcur = _catalog01.identity(ticker,exchange,hcur)
        existing_keys=_catalog01.existing_listings(db, client, ticker, exchange, hcur)
        if len(existing_keys)>1: raise ValueError("AMBIGUOUS_INSTRUMENT")
        instrument=existing_keys[0][0] if existing_keys else "USER01-"+sha256(
            (client+":"+ticker+":"+exchange+":"+hcur).encode()).hexdigest()[:24]
        form, asset, basis = _catalog01.classification(db, client, instrument, ticker, exchange, hcur)
        if not existing_keys:
            db.execute("""INSERT INTO portfolio_instrument
               (client_id,instrument_key,instrument_type,ticker,exchange_code,instrument_label,
                quote_currency,identity_state,source_kind,source_reference,as_of_utc,created_at_utc)
               VALUES(?,?,?,?,?,?,?,'KNOWN','OWNER_VERIFIED',?,?,?)""",
              (client,instrument,form,ticker,exchange,label,hcur,ref,as_of,now()))
        items.append(("HOLDING",instrument,"asset_class",asset,"TEXT",None))
        items.append(("HOLDING",instrument,"classification_source",basis,"TEXT",None))
        items.append(("HOLDING",instrument,"reported_tickers",json.dumps(symbols),"TEXT",None))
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
