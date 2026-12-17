"""Compare saved Menu 12 rounds without revaluing historical holdings."""
from collections import defaultdict
from contextlib import closing
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
import sqlite3
from zoneinfo import ZoneInfo


KINDS = ("公司", "產業", "國家", "地區")
EXEMPT = frozenset({"CASH", "BOND", "BOND_ETF", "債券", "債券ETF"})
UNKNOWN = {"歷史參考", "口徑另列", "未涵蓋", "來源合計待核"}
TOLERANCE = Decimal("0.000000000001")
SHOW = 5


def amount(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def instant(value):
    try:
        time = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return time.astimezone(timezone.utc) if time.tzinfo is not None else None


def local_date(value):
    return instant(value).astimezone(ZoneInfo("Asia/Taipei")).strftime("%Y/%m/%d %H:%M:%S")


def same(left, right):
    return left is not None and right is not None and abs(left - right) <= TOLERANCE


class Round:
    """Use the stored denominator, contributions, holdings, and constituent scope."""

    def __init__(self, rows, columns, basis):
        first = rows[0]
        self.id, self.cutoff, self.currency = first[1], first[2], first[5]
        self.total = amount(first[6])
        self.positions = {}
        self.items = defaultdict(list)
        self.scope = defaultdict(lambda: defaultdict(dict))
        self.units = defaultdict(lambda: defaultdict(set))
        self.roster_evidence = defaultdict(lambda: defaultdict(set))
        self.notes = defaultdict(set)
        self.issues = set()
        for row in rows:
            part = dict(zip(columns, row))
            kind, factor = part["類別"], part["因子"]
            key = part["帳戶"], part["部位識別"]
            if kind == "部位":
                self.positions[key] = part
                if self.total is None and part["缺項"]:
                    self.issues.add(str(part["缺項"]))
                continue
            if kind not in KINDS:
                continue
            if part["缺項"]:
                self.notes[kind].update(str(part["缺項"]).split("、"))
            if not factor:
                continue
            weight = amount(part["成分權重"])
            known = part["分母口徑"] in basis and part["涵蓋"] not in UNKNOWN and weight is not None
            part["可比較成分"] = known
            self.items[kind, factor].append(part)
            # The same constituent paths with updated weights are comparable.
            # A new path, a stale observation or a different weight basis is coverage change.
            scope = self.scope[kind][key]
            path = (factor, part["路徑"], "基金或直接部位總值" if known else part["分母口徑"],
                    ("CARRIED" if "跨日補件" in str(part["缺項"]) else "KNOWN") if known else part["涵蓋"])
            self.units[kind][key].add(part["分母口徑"])
            evidence = None
            if (known and '（來源明示完整名單）' in str(part['判讀']) and path[-1] == 'KNOWN'
                    and part['來源日期'] and part['資料來源']):
                evidence = (part['路徑'], part['分母口徑'], factor.rsplit('.', 1)[0],
                            part['資料來源'])
            self.roster_evidence[kind][key].add(evidence)
            scope[path] = scope.get(path, Decimal(0)) + (weight or Decimal(0))
        # Freeze the applicable positions from this round only. Bond ETFs
        # remain in positions and in the original whole-household valuation.
        self._applicable = frozenset(key for key, row in self.positions.items()
                                     if row.get("資產類型") not in EXEMPT)
        if (self.total is None or self.total <= 0 or not self.currency
                or instant(first[7]) is None or instant(first[7]) > instant(self.cutoff)):
            self.total = None
            self.issues.add("整戶市值待核")
            self.issues.update(note for notes in self.notes.values() for note in notes)

    def applicable(self):
        return self._applicable

    def covered(self, kind, key):
        scope = self.scope[kind].get(key, {})
        return (bool(scope) and all(path[-1] == "KNOWN" for path in scope)
                and same(sum(scope.values()), Decimal(1)))

    def closed_scope(self, kind):
        return all(self.covered(kind, key) for key in self.applicable())

    def item(self, key):
        matches = self.items.get(key, ())
        if not matches:
            # Zero is justified only when every applicable holding was covered.
            zero = Decimal(0) if self.total is not None and self.closed_scope(key[0]) else None
            return zero, None, False
        known = [r for r in matches if r["可比較成分"]]
        ratio = amount(known[0]["合計"]) if known else None
        money = next((amount(r["已知曝險金額"]) for r in known if r["已知曝險金額"] is not None), None)
        lower_bound = not self.closed_scope(key[0])
        return ratio if self.total is not None else None, money, lower_bound


def coverage_changed(previous, current, kind):
    before = previous.applicable()
    after = current.applicable()
    for key in before & after:
        left = previous.scope[kind].get(key, {})
        right = current.scope[kind].get(key, {})
        if previous.units[kind][key] != current.units[kind][key]:
            return True
        left_complete = previous.covered(kind, key)
        right_complete = current.covered(kind, key)
        old_evidence = previous.roster_evidence[kind][key]
        new_evidence = current.roster_evidence[kind][key]
        if left_complete and right_complete and len(old_evidence) == 1 and None not in old_evidence:
            if old_evidence == new_evidence:
                continue
        if left.keys() != right.keys() or left_complete != right_complete:
            return True
    return (any(not previous.covered(kind, key) for key in before - after)
            or any(not current.covered(kind, key) for key in after - before))


def selected_history(current, saved, columns, basis, versions):
    groups = defaultdict(list)
    for row in saved:
        if row[0] == current[0] and row[1] and row[1] != current[1]:
            groups[row[1]].append(row)
    cutoff = instant(current[2])
    choices = []
    for rows in groups.values():
        first = rows[0]
        when = instant(first[2])
        if when is None or when >= cutoff:
            continue
        if first[4] not in versions or any(tuple(r[:8]) != tuple(first[:8]) for r in rows):
            choices.append((when, first[2], first[1], None))
        else:
            choices.append((when, first[2], first[1], Round(rows, columns, basis)))
    return sorted(choices, key=lambda item: (item[0], item[2]), reverse=True)


def read_fills(raw, client, start, end):
    """Read evidenced Menu 11 BUY/SELL rows from the same verified SQLite bytes."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(raw)
        db.execute("PRAGMA query_only=ON")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if not {"portfolio_event", "portfolio_event_change"} <= tables:
            return {}
        if db.execute("SELECT client_id FROM family_member_identity").fetchall() != [(client,)]:
            raise PermissionError("成交紀錄戶別不符")
        fields = defaultdict(list)
        for event, account, instrument, side, traded, received, ref, name, value in db.execute("""
            SELECT e.event_id,e.account_key,e.instrument_key,e.event_kind,
                   e.event_occurred_at_utc,e.received_at_utc,e.source_reference,
                   c.field_name,c.after_value
              FROM portfolio_event e JOIN portfolio_event_change c USING (client_id,event_id)
             WHERE e.client_id=? AND e.event_kind IN ('BUY','SELL')
               AND e.source_kind='OWNER_VERIFIED' AND e.correction_of_event_id IS NULL
               AND e.event_state NOT IN ('CANCELLED','VOID','REJECTED','SUPERSEDED')
               AND c.entity_kind='POSITION' AND c.entity_key=e.instrument_key
               AND c.after_state='KNOWN'
               AND c.field_name IN ('account_key','side','filled_quantity','filled_price')
        """, (client,)):
            when, filed = instant(traded), instant(received)
            if (account and instrument and ref and when and filed
                    and start < when <= filed <= end):
                fields[event, account, instrument, side].append((name, value))
    fills = defaultdict(list)
    for (event, account, instrument, side), pairs in fields.items():
        values = dict(pairs)
        quantity, price = amount(values.get("filled_quantity")), amount(values.get("filled_price"))
        if (len(pairs) == len(values) == 4 and values["account_key"] == account
                and values["side"] == side and quantity and quantity > 0 and price and price > 0):
            fills[account, instrument].append((side, quantity))
    return fills


def position_changes(previous, current, fills_reader):
    positions = previous.positions.keys() | current.positions.keys()
    quantities, cash, market = [], [], []
    complete = previous.total is not None and current.total is not None
    for key in sorted(positions):
        left, right = previous.positions.get(key), current.positions.get(key)
        row = right or left
        # A missing holding in a complete snapshot is absent. A blank quantity
        # in an existing row is unknown, including an unverified cash observation.
        before = amount(left["股數"]) if left else (Decimal(0) if complete else None)
        after = amount(right["股數"]) if right else (Decimal(0) if complete else None)
        name = str(row["代號"] or key[1])
        label = f"{key[0]}/{name}"
        if before is not None and after is not None and before != after:
            change = (key, label, before, after)
            if row["資產類型"] == "CASH":
                cash.append(change)
            else:
                quantities.append(change)
        if left and right:
            price_fx_moved = any(
                x is not None and y is not None and x != y
                for x, y in ((amount(left[field]), amount(right[field])) for field in ("價格", "匯率"))
            )
            if (price_fx_moved or (same(before, after) and amount(left["市值"]) is not None
                    and amount(right["市值"]) is not None and not same(amount(left["市值"]), amount(right["市值"])))):
                market.append(label)
    fills = {}
    if quantities and fills_reader:
        try:
            fills = fills_reader(instant(previous.cutoff), instant(current.cutoff))
        except (OSError, ValueError, sqlite3.Error, PermissionError, RuntimeError, AttributeError):
            pass
    shares_text = []
    for key, label, before, after in quantities:
        evidence = fills.get(key, ())
        net = sum((q if side == "BUY" else -q for side, q in evidence), Decimal(0))
        direction = "增加" if after > before else "減少"
        transaction = ""
        if evidence and same(after - before, net):
            sides = {side for side, _ in evidence}
            transaction = "（有買入成交）" if sides == {"BUY"} else (
                "（有賣出成交）" if sides == {"SELL"} else "（有買入、賣出成交）")
        shares_text.append(f"{label} 股數{direction} {abs(after-before):g}，{before:g} → {after:g}{transaction}")
    cash_text = [f"{label} {before:g} → {after:g}" for _, label, before, after in cash]
    return shares_text, cash_text, market


def contributions(previous, current, key):
    by_position = defaultdict(Decimal)
    for direction, snapshot in ((-1, previous), (1, current)):
        for row in snapshot.items.get(key, ()):
            value = amount(row["來源貢獻"])
            if row["可比較成分"] and value is not None:
                by_position[row["代號"] or row["部位識別"]] += value * direction
    return [ticker for ticker, delta in sorted(by_position.items(), key=lambda item: (-abs(item[1]), item[0]))
            if not same(delta, Decimal(0))][:3]


def component_changes(previous, current, key):
    def weights(round_):
        result = defaultdict(Decimal)
        for row in round_.items.get(key, ()):
            direct = (row["分母口徑"] in ("直接持股", "% of direct security")
                      and " / " not in (row["路徑"] or ""))
            if row["可比較成分"] and not direct:
                slot = row["帳戶"], row["部位識別"], row["代號"], row["路徑"]
                result[slot] += amount(row["成分權重"])
        return result
    before, after = weights(previous), weights(current)
    return sorted({f"{slot[2]} {before[slot]:.2%} → {after[slot]:.2%}"
                   for slot in before.keys() | after.keys()
                   if (slot[:2] in previous.positions and slot[:2] in current.positions
                       and not same(before[slot], after[slot]))})


def compare_items(previous, current):
    changes = {kind: coverage_changed(previous, current, kind) for kind in KINDS}
    result = []
    for key in sorted(previous.items.keys() | current.items.keys()):
        kind, factor = key
        before, old_money, old_partial = previous.item(key)
        after, new_money, new_partial = current.item(key)
        reasons = []
        if previous.total is None or current.total is None:
            reasons.append("整戶市值待核")
        elif previous.currency != current.currency:
            reasons.append("兩輪基準幣別不同")
        if changes[kind]:
            reasons.append("資料涵蓋不同")
        if before is None or after is None:
            reasons.append("至少一輪的比例待核")
        diff = (after - before) * 100 if not reasons else None
        sample = (current.items.get(key) or previous.items[key])[0]
        result.append({
            "kind": kind, "factor": factor, "label": sample["名稱"] or factor,
            "before": f"{before:.2%}" if before is not None else None,
            "after": f"{after:.2%}" if after is not None else None,
            "before_known": f"{previous.currency} {old_money:,.2f}" if old_money is not None else None,
            "after_known": f"{current.currency} {new_money:,.2f}" if new_money is not None else None,
            "before_partial": old_partial, "after_partial": new_partial,
            "difference_pp": str(diff.quantize(Decimal(".01"))) if diff is not None else None,
            "reasons": reasons,
            "missing": sorted(previous.notes[kind] | current.notes[kind]) if reasons else [],
            "largest_sources": contributions(previous, current, key) if diff is not None else [],
            "components": component_changes(previous, current, key) if not changes[kind] else [],
        })
    def rank(item):
        delta = amount(item["difference_pp"])
        return (0 if delta else (1 if delta is None else 2),
                -abs(delta or 0), item["kind"], item["label"])
    return sorted(result, key=rank)


def compare(rows, saved, *, columns, basis, versions, fills_reader=None):
    current = Round(rows, columns, basis)
    choices = selected_history(rows[0], saved, columns, basis, versions)
    if not choices:
        return {"status": "FIRST_REVIEW", "current_at": current.cutoff}
    candidate, skipped = None, []
    for _, date, _, previous in choices:
        if previous is None:
            skipped.append({"at": date, "reason": "輪次欄位或程式版號待核"})
            continue
        items = compare_items(previous, current)
        if candidate is None:
            candidate = previous, items
        if current.total is None or any(item["difference_pp"] is not None for item in items):
            candidate = previous, items
            break
        reason = "整戶市值待核" if previous.total is None else (
            "基準幣別不同" if previous.currency != current.currency else "可比較的曝險資料不足")
        skipped.append({"at": date, "reason": reason})
    if candidate is None:
        return {"status": "HISTORY_UNAVAILABLE", "current_at": current.cutoff, "skipped": skipped}
    previous, items = candidate
    shares, cash, market = position_changes(previous, current, fills_reader)
    return {
        "status": "COMPARED", "current_at": current.cutoff, "prior_at": previous.cutoff,
        "prior_id": previous.id,
        "skipped": [entry for entry in skipped if instant(entry["at"]) > instant(previous.cutoff)],
        "prior_missing": sorted(previous.issues), "current_missing": sorted(current.issues),
        "shares": shares, "cash": cash, "market": market, "items": items,
    }


def render(data, *, expanded=False):
    lines = ["和上次健檢相比"]
    if data["status"] == "FIRST_REVIEW":
        return "\n".join(lines + ["這是第一份紀錄，下次可比較。"])
    if data["status"] == "HISTORY_UNAVAILABLE":
        return "\n".join(lines + ["本次暫時無法讀取可比較的歷史紀錄，本輪健檢照常。"])
    lines.append(f"上次 {local_date(data['prior_at'])}，本次 {local_date(data['current_at'])}（台灣時間）。")
    for entry in data["skipped"]:
        lines.append(f"略過 {local_date(entry['at'])} 的健檢（{entry['reason']}）。")
    for key, name in (("prior_missing", "上次"), ("current_missing", "本次")):
        if data[key]:
            notes = data[key] if expanded else data[key][:4]
            lines.append(f"{name}待核項目為" + "、".join(notes) + "。")
    shares, cash, market = (data[k] for k in ("shares", "cash", "market"))
    changed = any(item["difference_pp"] not in (None, "0.00", "-0.00") for item in data["items"])
    weight_change = any(item["components"] for item in data["items"])
    groups = []
    if shares:
        groups.append("部位股數有變動。" + "、".join(shares if expanded else shares[:3]))
    if cash:
        groups.append("現金餘額變動影響整戶分母。" + "、".join(cash if expanded else cash[:3]))
    if weight_change:
        groups.append("ETF 成分權重有變動，對應標的列在各項下。")
    if market:
        if not (shares or cash or weight_change) and changed:
            groups.append("股數沒變，市值變動使下列占比改變。" + "、".join(market if expanded else market[:3]))
        else:
            groups.append("價格、匯率或已核市值有變動。" + "、".join(market if expanded else market[:3]))
    if len(groups) > 1:
        lines.append("多項同時變動。")
    lines.extend(groups)
    items = data["items"]
    visible = items if expanded else items[:SHOW]
    without_delta = sum(item["difference_pp"] is None for item in items)
    if without_delta:
        lines.append(f"{without_delta} 項只列兩輪各自已知資料。")
    if not items:
        lines.append("兩輪目前缺可對照的曝險項目。")
    elif not changed and all(item["difference_pp"] is not None for item in items):
        lines.append("可比較項目在小數點後兩位沒有占比變動。")
    for item in visible:
        def value(side):
            ratio = item[side]
            if ratio is None:
                known = item[side + "_known"]
                return f"已知金額 {known}，比例待核" if known else "比例未涵蓋或待核"
            return ("已知至少 " if item[side + "_partial"] else "") + ratio
        detail = f"－{item['kind']} {item['label']}，{value('before')} → {value('after')}"
        delta = amount(item["difference_pp"])
        if delta is not None:
            scope = "已知部分" if item["before_partial"] or item["after_partial"] else ""
            detail += f"，{scope}相差 {delta:+.2f} 個百分點" if delta else f"，{scope}相差 0.00 個百分點"
            if item["largest_sources"]:
                detail += "。主要差異來自" + "、".join(item["largest_sources"])
            if delta and market and not (shares or cash or weight_change):
                detail += "。股數沒變，市值變動使占比" + ("上升" if delta > 0 else "下降")
        else:
            detail += "。" + "、".join(item["reasons"])
            if item["missing"] and expanded:
                detail += "。待補" + "、".join(item["missing"])
        if item["components"]:
            detail += "。成分權重 " + "、".join(item["components"])
        lines.append(detail)
    if not expanded and (len(items) > SHOW or any(len(data[key]) > 3 for key in ("shares", "cash", "market"))
                         or any(item["missing"] for item in items)):
        lines.append("回覆「展開比較」可看同一輪的完整項目與待補資料。")
    return "\n".join(lines)
