"""Opt-in Menu 05 MCP Apps handler. Only the authenticated host supplies a slot.

slot.read(name) returns None or (file_id, storage_version, JSON dict). The
slot must enforce unique membership in the verified directory and CAS on
both create and replace. Result storage and delivery are separate from JSON.
See 04_尋找新標的物.md for the host contract.
"""
from datetime import datetime, timezone, timedelta
import hmac
from hashlib import sha256
from secrets import token_hex
import re
from pathlib import Path
import json

MEMBERS = ("Arthur", "Joseph", "MOU", "Lilian")
TOPICS = tuple("""regions regional_index theme gap substitute growth risk balance
overlap simplify valuation market stance sectors industry single compare equity
bonds undecided""".split())
TAXONOMY = "05-v1.1.19"
ACTIONS = {
    "ANSWERING": ["ANSWER", "REVIEW"], "REVIEW": ["RESELECT", "START"],
    "QUEUED": ["GET_RESULT"], "RETRY": ["GET_RESULT"], "RUNNING": ["GET_RESULT"],
    "NEEDS_INPUT": ["SUPPLEMENT"], "READY": ["GET_RESULT"],
    "completed": [],
}
MESSAGES = {
    "ANSWERING": "要研究這個方向嗎？", "REVIEW": "請確認本輪方向。",
    "QUEUED": "已登記本輪研究。", "RETRY": "已確認尚未執行，可再次查看進度以重試。", "RUNNING": "研究中，請稍後查看。",
    "READY": "已有結果，等待確認原對話交付。",
    "completed": "已交付到原對話，本輪選擇已保留。",
}


RESOURCE = "ui://family/menu05-work.html"
TOOL = {
    "name": "menu05_work", "description": "接續本戶原對話的 05 選題與研究",
    "_meta": {"ui": {"resourceUri": RESOURCE, "visibility": ["app"]}},
    "inputSchema": {"type": "object", "required": ["action", "action_id"],
                    "additionalProperties": False, "properties": {
                        **{key: {"type": "string"} for key in (
                            "action", "action_id", "round_id", "taxonomy_version",
                            "topic_id", "key", "answer", "text", "choice_id", "preview")},
                        "set_selected": {"type": "boolean"},
                        "choice_ids": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
                        "revision": {"type": "integer", "minimum": 0}}},
}


OPEN_TOOL = {
    "name": "menu05_open", "description": "在原對話開啟本戶 05 選題",
    "_meta": {"ui": {"resourceUri": RESOURCE}},
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
}


def resource():
    html = Path(__file__).with_name("widget") / "menu05-work.html"
    return dict(uri=RESOURCE, mimeType="text/html;profile=mcp-app", text=html.read_text("utf-8"))


def call_tool(handlers, arguments, name="menu05_work"):
    _require(name == TOOL["name"] or name == OPEN_TOOL["name"] and arguments == {})
    payload = {} if name == OPEN_TOOL["name"] else {"menu05_event": arguments}
    view = handlers["research_candidates"](payload)
    return {"structuredContent": view, "content": [{"type": "text", "text": view["message"]}]}


def _require(ok):
    if not ok:
        raise ValueError("MENU05_BINDING_OR_EVENT_INVALID")


def _id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,128}", value)


DEFAULT = {"choices": {"yes": {"label": "要", "include": True},
                       "no": {"label": "不要", "include": False}}, "skip": True}


# Static, public question data only. Never load preview state or executable HTML.
_BANK_BYTES = (Path(__file__).with_name("widget") / "menu05-bank.json").read_bytes()
BANK_VERSION = "bank-" + sha256(_BANK_BYTES).hexdigest()[:16]
BANK = {t["id"]: t for t in json.loads(_BANK_BYTES)}
ROUTES = {
    "find": ("global_diversification", "regional_index", "sector_theme", "allocation_gap",
             "substitute", "valuation", "sector_analysis", "single_product", "compare_products",
             "equity_etf_types", "bond_etf_types"),
    "improve": ("allocation_gap", "substitute", "growth", "risk", "growth_defense", "overlap", "simplify"),
    "market": ("valuation", "market_environment", "offense_defense", "sector_priority", "sector_analysis"),
}


def _bank_current(s):
    topic = BANK[s["path"][s["cursor"]]]
    return topic, topic["steps"][s["sub"]]


def _bank_fields(s, options):
    """Reconstruct labels and normalized conditions exclusively from saved fields."""
    _require(set(s["answers"]) <= set(BANK) and set(s["path"]) <= set(BANK))
    result = []
    for topic, option in zip(BANK.values(), options, strict=True):
        name, _, intent, instructions = option
        _require(topic["official_key"] == name)
        values = s["answers"].get(topic["id"], {})
        _require(set(values) <= {step["key"] for step in topic["steps"]})
        labels, conditions = [], []
        for step in topic["steps"]:
            key = step["key"]
            if key not in values:
                continue
            ids = values[key]
            if step["kind"] == "input":
                _require(ids is None or isinstance(ids, str) and 0 < len(ids) <= 100)
                conditions.append(dict(key=key, value=ids))
                labels.append(ids or "待指定")
                continue
            allowed = {o["id"]: o["label"] for o in step["allowed"]}
            if step.get("min", 1) > 1 and ids == ["overview"]:
                allowed["overview"] = "先看全體差異"
            _require(isinstance(ids, list) and ids and ids == [k for k in allowed if k in ids]
                     and (step["kind"] == "multi" or len(ids) == 1)
                     and ("overview" not in ids or len(ids) == 1))
            cond = dict(key=key, choice_ids=ids)
            if key == "coverage" and ids[0] in ("world_ex_us", "developed_ex_us", "emerging"):
                cond["market"] = "ex_us" if ids[0] == "world_ex_us" else ids[0]
            conditions.append(cond)
            labels.extend(allowed[i] for i in ids)
        if conditions:
            result.append(dict(topic_id=topic["id"], official_key=name, topic=name, intent=intent,
                               instructions=instructions, conditions=conditions,
                               summary=topic["label"] + "（" + "、".join(labels) + "）"))
    return result


def _bank_question(s):
    topic, step = _bank_current(s)
    kind, key = step["kind"], step["key"]
    ids = s["answers"].get(topic["id"], {}).get(key, [])
    actions = ["SKIP", "REVIEW"]
    if kind == "multi":
        actions.append("SET_SELECTED")
        if len(ids) >= step["min"]:
            actions.append("NEXT")
        if step["min"] > 1:
            actions.append("OVERVIEW")
            if 0 < len(ids) < step["min"]:
                actions.remove("REVIEW")
    elif kind == "input":
        actions.extend(["INPUT", "DEFER"])
    else:
        actions.append("ANSWER")
    return dict(topic_id=topic["id"], official_key=topic["official_key"], key=key,
                number=list(BANK).index(topic["id"])+1, total=len(BANK), text=step["label"],
                multiple=kind == "multi", selected_ids=ids, hint=step.get("hint", ""),
                choices=[dict(choice_id=o["id"], label=o["label"]) for o in step.get("allowed", [])]), actions


def _bank_change(slot, s, event):
    topic, step = _bank_current(s)
    op, tid, key = event["action"], topic["id"], step["key"]
    _require((event["topic_id"], event["key"]) == (tid, key))
    data = dict(s["answers"].get(tid, {}))
    answers = s["answers"].copy()
    new = dict(s, answers=answers)
    index = s["sub"] + 1
    if op == "SKIP":
        answers.pop(tid, None)
    else:
        if op in ("SET_SELECTED", "ANSWER"):
            choices = {o["id"]: o for o in step["allowed"]}
            spec = dict(multiple=step["kind"] == "multi",
                        choices={k: {"include": True} for k in choices})
            ids = _answer(spec, event)
            if op == "SET_SELECTED":
                _require(type(event["set_selected"]) is bool)
                saved = set(data.get(key, []))
                saved = saved | set(ids) if event["set_selected"] else saved - set(ids)
                if saved:
                    data[key] = [i for i in choices if i in saved]
                else:
                    data.pop(key, None)
                if data:
                    answers[tid] = data
                else:
                    answers.pop(tid, None)
                return new
            if tid == "help_me_choose":
                path = [i for i in ROUTES[ids[0]] if i not in answers]
                return dict(new, path=path, cursor=0, sub=0, phase="ANSWERING" if path else "REVIEW")
            data[key] = ids
            route = choices[ids[0]].get("next")
            for following in topic["steps"][index:]:
                field = following["key"]
                if (field.endswith("_detail") and route != "custom") or (field == "gap" and route != "gap"):
                    index += 1
                else:
                    break
        elif op == "OVERVIEW":
            data[key] = ["overview"]
        elif op == "DEFER":
            data[key] = None
        elif op == "INPUT":
            text = event["text"]
            _require(isinstance(text, str) and 0 < len(text.strip()) <= 100)
            value = slot.validate_field(s["round_id"], tid, key, text.strip())
            _require(isinstance(value, str) and 0 < len(value.strip()) <= 100)
            data[key] = value.strip()
        else:
            _require(op == "NEXT")
        answers[tid] = data
        if index < len(topic["steps"]):
            return dict(new, sub=index)
    new.update(cursor=s["cursor"]+1, sub=0)
    if new["cursor"] == len(s["path"]):
        new["phase"] = "REVIEW"
    return new


def _taxonomy(slot):
    # Only the verified host can add approved choices. Custom data requires
    # a distinct immutable version, pinned for the lifetime of the round.
    config = getattr(slot, "taxonomy", None)
    if config is None:
        return (BANK_VERSION if getattr(slot, "use_menu05_bank", True) else TAXONOMY), {}
    _require(config["version"] and config["version"] not in (TAXONOMY, BANK_VERSION)
             and set(config["topics"]) <= set(TOPICS))
    return config["version"], config["topics"]


def _answer(spec, event):
    keys = set(event) & {"answer", "choice_id", "choice_ids"}
    if event["action"] == "SKIP":
        _require(not keys and spec.get("skip"))
        return []
    _require(len(keys) == 1)
    key = keys.pop()
    if key == "answer":
        _require(event[key] in ("yes", "no"))
    ids = event[key] if key == "choice_ids" else [event[key]]
    _require(isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids)
             and len(set(ids)) == len(ids) and set(ids) <= set(spec["choices"])
             and (len(ids) == 1 or spec.get("multiple") and
                  all(spec["choices"][i]["include"] for i in ids)))
    return [i for i in spec["choices"] if i in ids]


def _choices(config, topic, ids):
    spec = config.get(topic, DEFAULT)
    _require(isinstance(ids, list))
    checked = _answer(spec, {"action": "ANSWER", "choice_ids": ids} if ids else {"action": "SKIP"})
    _require(checked == ids)
    return [spec["choices"][i] for i in ids if spec["choices"][i]["include"]]


def _name(slot):
    _require(slot.household in MEMBERS and slot.conversation_binding and slot.directory_id)
    return slot.household + "_Menu05.json"


def _read(slot):
    name = _name(slot)
    record = slot.read(name)
    # Under the host slot lock only a single, pinned file may be present.
    expected = [(slot.directory_id, name, record[0])] if record else []
    _require(slot.inventory(name) == expected)
    if record is not None:
        fid, version, s = record
        _require(fid and version is not None and s["household"] == slot.household
                 and s["conversation_binding"] == slot.conversation_binding
                 and s["schema_version"] == 1 and s["taxonomy_version"] == _taxonomy(slot)[0]
                 and _id(s["round_id"]) and s["phase"] in ACTIONS
                 and type(s["revision"]) is int and s["revision"] >= 0
                 and 0 <= s["cursor"] <= len(TOPICS))
        if s["taxonomy_version"] == BANK_VERSION:
            _require(0 <= s["cursor"] <= len(s["path"]) and s["sub"] >= 0)
            return record
        _require(set(s["answers"]) == set(TOPICS[:s["cursor"]]))
        for t, ids in s["answers"].items():
            _choices(_taxonomy(slot)[1], t, ids)
        if s.get("draft"):
            t = TOPICS[s["cursor"]]
            _require(s["phase"] == "ANSWERING" and _taxonomy(slot)[1][t]["multiple"])
            _choices(_taxonomy(slot)[1], t, s["draft"])
    return record


def _save(slot, old, state, action):
    new = dict(state, revision=state["revision"] + 1 if old else 0,
               updated_at=datetime.now(timezone.utc).isoformat(), last_action_id=action)
    expected = old[:2] if old else None
    try:
        slot.cas(_name(slot), expected, new)
    except FileExistsError:
        return _read(slot), False
    except TimeoutError:
        # Read back the pinned slot before considering another write.
        pass
    current = _read(slot)
    if not current or current[2] != new or (old and old[0] != current[0]):
        raise TimeoutError("MENU05_WRITE_UNCONFIRMED")
    return current, True


def _selected(s, config):
    return [t for t in TOPICS if t in s["answers"] and _choices(config, t, s["answers"][t])]


def _view(slot, s, options):
    phase = s["phase"]
    version, config = _taxonomy(slot)
    bank = version == BANK_VERSION
    selected = [] if bank else _selected(s, config)
    summary = [t["summary"] for t in _bank_fields(s, options)] if bank else []
    answers = s["answers"].copy()
    if s.get("draft"):
        t = TOPICS[s["cursor"]]
        answers[t] = s["draft"]
        selected.append(t)
    for t in selected:
        labels = [c["label"] for c in _choices(config, t, answers[t])]
        suffix = "（" + "、".join(labels) + "）" if t in config else ""
        summary.append(options[TOPICS.index(t)][1] + suffix)
    actions = list(ACTIONS[phase])
    question = None
    message = MESSAGES.get(phase)
    if phase == "ANSWERING" and bank:
        question, actions = _bank_question(s)
        message = question["hint"] or "請選擇本題方向。"
        if "OVERVIEW" in actions:
            message = "選兩類以上，或按「先看全體差異」。"
    elif phase == "ANSWERING":
        i = s["cursor"]
        spec = config.get(TOPICS[i], DEFAULT)
        if spec.get("multiple"):
            actions.remove("ANSWER")
            actions.append("SET_SELECTED")
            if s.get("draft"):
                actions.append("NEXT")
        if spec.get("skip"):
            actions.append("SKIP")
        question = dict(topic_id=TOPICS[i], number=i+1, total=len(options), text=options[i][1],
                        multiple=bool(spec.get("multiple")), selected_ids=s.get("draft", []),
                        choices=[dict(choice_id=k, label=c["label"]) for k,c in spec["choices"].items()])
    if phase == "REVIEW" and not summary:
        actions.remove("START")
        message = "還沒選方向，請回去重選。"
    if phase == "NEEDS_INPUT":
        message = slot.question(s["job_id"], s["step"])
    result = slot.result_text(s["round_id"], s["result_id"]) if s.get("result_id") else ""
    return dict(status=phase, round_id=s["round_id"], revision=s["revision"],
                taxonomy_version=version, current_question=question,
                selected=summary,
                available_actions=actions, message=message, result=result)


def build_research_context(s, options, config):
    if s["taxonomy_version"] == BANK_VERSION:
        return _bank_fields(s, options)
    selected = _selected(s, config)
    return [dict(topic_id=t, topic=name, intent=intent, instructions=instructions,
                 choice_ids=s["answers"][t], conditions=[
                     c.get("parameters", {}) for c in _choices(config, t, s["answers"][t])])
            for t, (name, _, intent, instructions) in zip(TOPICS, options, strict=True)
            if t in selected and t != "undecided"]


def run_research_job(slot, record, options, submit, direction):
    """Claim one step by CAS. Recovery only reads the persisted step outcome."""
    s = record[2]
    key = (s["job_id"], s["step"])
    if s["phase"] in ("QUEUED", "RETRY"):
        record, won = _save(slot, record, dict(s, phase="RUNNING"), token_hex(16))
        if not won:
            return record
        s = record[2]
        topics = build_research_context(s, options, _taxonomy(slot)[1])
        if not topics and not s["step"]:
            response = dict(status="NEEDS_INPUT", text=direction)
        else:
            # The same trusted normalizer as direct research supplies only
            # outstanding requests. Never forward raw supplement text to search.
            context = dict(slot.normalize(key, topics, s.get("supplement_ref")), topics=topics)
            indices = [list(BANK).index(t["topic_id"]) if s["taxonomy_version"] == BANK_VERSION
                       else TOPICS.index(t["topic_id"]) for t in topics]
            if not indices:
                indices = [TOPICS.index(t) for t in context["resolved_topics"]]
                _require(indices and 19 not in indices)
            response = submit(dict(round=s["round_id"], revision=s["revision"],
                                   selected=indices), context)
        if response["status"] == "MENU05_RESEARCH_REQUEST":
            rows = response["results"]
            missing = next((r for r in rows if r["status"] in
                            ("NEEDS_INPUT", "NEEDS_CRITERIA")), None)
            if missing:
                response.update(status="MENU05_RESEARCH_PENDING",
                                text=missing.get("question") or missing.get("message"))
            elif any(r["status"] in ("SOURCE_UNAVAILABLE", "TOOL_FETCH_REQUIRED") for r in rows):
                response["status"] = "AWAITING_SOURCE"
            elif not response["requires_research_context"] and (
                    response["answer"] or any(r["status"] == "RESEARCH_EVIDENCE" for r in rows)):
                response["status"] = "RESEARCH_EVIDENCE"
        slot.store_outcome(key, s["round_id"], response)
    outcome = slot.outcome(key, s["round_id"])
    if not outcome:
        return record
    status = outcome["status"]
    if status == "NOT_EXECUTED":
        return _save(slot, record, dict(s, phase="RETRY"), token_hex(16))[0]
    if status in ("MENU05_RESEARCH_PENDING", "NEEDS_INPUT", "NEEDS_CRITERIA"):
        phase = "NEEDS_INPUT"
    elif status == "RESEARCH_EVIDENCE" and outcome.get("complete") is True:
        _require(outcome.get("result_id"))
        phase = "READY"
    else:
        return record
    return _save(slot, record, dict(s, phase=phase, result_id=outcome.get("result_id")),
                 token_hex(16))[0]


def confirm_delivery(slot, record):
    """Only verified readback completes the round. Keep its answers in place."""
    s = record[2]
    _require(s["phase"] == "READY")
    binding = {k: s[k] for k in ("household", "conversation_binding", "round_id",
                                "result_id", "job_id")}
    receipt = slot.deliver_once_and_read_back(binding)
    if not receipt or not receipt.get("message_id") or any(
            receipt.get(k) != v for k, v in binding.items()):
        return s
    completed = dict(s, phase="completed", message_id=receipt["message_id"],
                     completed_at=datetime.now(timezone.utc).isoformat(),
                     preview_nonce=token_hex(32))
    return _save(slot, record, completed, token_hex(16))[0][2]


def _fresh(slot):
    state = dict(schema_version=1, taxonomy_version=_taxonomy(slot)[0], household=slot.household,
                 conversation_binding=slot.conversation_binding, round_id=token_hex(16),
                 revision=0, cursor=0, answers={}, phase="ANSWERING", job_id=None, step=0)
    if state["taxonomy_version"] == BANK_VERSION:
        state.update(path=list(BANK), sub=0)
    return state


def _signature(record, body):
    # A private random nonce belongs only to this completion. Bind navigation to
    # the exact file version without putting file IDs or the nonce in the UI.
    fid, version, s = record
    payload = json.dumps([fid, version, s["round_id"], s["household"],
                          s["conversation_binding"], s["taxonomy_version"], body])
    return hmac.new(bytes.fromhex(s["preview_nonce"]), payload.encode(), sha256).hexdigest()


def _preview(slot, record, state, options):
    # A signed cursor lets a read-only preview survive stateless tool calls.
    # It never carries the previous answers or any new affirmative choice.
    completed = record[2]
    prior = _view(slot, dict(completed, result_id=None), options)
    body = json.dumps({k: state[k] for k in ("round_id", "revision", "cursor", "phase", "path")
                       if k in state}, separators=(",", ":"))
    token = _signature(record, body) + "." + body
    date = datetime.fromisoformat(completed["completed_at"]).astimezone(
        timezone(timedelta(hours=8))).date().isoformat()
    return dict(_view(slot, state, options), preview=token,
                previous=dict(date=date, selected=prior["selected"]))


def _resume_preview(slot, record, event):
    token = event["preview"]
    _require(isinstance(token, str) and len(token) < 2048)
    tag, _, body = token.partition(".")
    _require(hmac.compare_digest(_signature(record, body), tag))
    state = dict(_fresh(slot), **json.loads(body))
    _require(state["round_id"] == event["round_id"] and state["revision"] == event["revision"])
    if state["taxonomy_version"] != BANK_VERSION:
        state["answers"] = {t: [] for t in TOPICS[:state["cursor"]]}
    return state


def _persist_choice(slot, record, new, event, options):
    old = record[2]
    if old["phase"] == "completed":
        if not _view(slot, new, options)["selected"]:
            return _preview(slot, record, dict(new, revision=new["revision"]+1), options)
        # One CAS replaces the completed round with the first real choice.
        # No intermediate empty record, even if two windows race.
        new["previous_receipt"] = {k: old[k] for k in (
            "round_id", "revision", "job_id", "result_id", "message_id")}
    current, won = _save(slot, record, new, event["action_id"])
    if not won and current[2]["round_id"] != new["round_id"]:
        raise ValueError("MENU05_REOPEN_REQUIRED")
    return _view(slot, current[2], options)


def handle_action(slot, event, options, submit, direction):
    _require(isinstance(event, dict) and len(options) == len(TOPICS))
    op = event.get("action")
    record = _read(slot)
    if op == "OPEN_OR_RESUME":
        _require(set(event) == {"action", "action_id"} and _id(event["action_id"]))
        if not record:
            record, _ = _save(slot, None, _fresh(slot), event["action_id"])
        if record[2]["phase"] == "completed":
            return _preview(slot, record, _fresh(slot), options)
        return _view(slot, record[2], options)

    fields = {"action", "action_id", "round_id", "revision", "taxonomy_version"}
    bank = _taxonomy(slot)[0] == BANK_VERSION
    step_actions = ("ANSWER", "SKIP", "SET_SELECTED", "NEXT", "INPUT", "DEFER", "OVERVIEW")
    if "preview" in event:
        fields.add("preview")
    if op in step_actions:
        fields.add("topic_id")
        if bank:
            fields.add("key")
    if op == "SET_SELECTED":
        fields.add("set_selected")
    if op in ("ANSWER", "SET_SELECTED"):
        fields.update(set(event) & {"answer", "choice_id", "choice_ids"})
    if op in ("SUPPLEMENT", "INPUT"):
        fields.add("text")
    _require(set(event) == fields and _id(event["action_id"]) and _id(event["round_id"])
             and type(event["revision"]) is int and event["taxonomy_version"] == _taxonomy(slot)[0])
    _require(record)
    s = record[2]
    if s["phase"] == "completed" and "preview" in event and event["round_id"] != s["round_id"]:
        s = _resume_preview(slot, record, event)
    elif event["round_id"] != s["round_id"]:
        previous = s.get("previous_receipt", {})
        _require(previous.get("round_id") == event["round_id"])
        return _view(slot, dict(previous, phase="completed", answers={}, path=[]), options)
    elif "preview" in event:
        # A response to the first write may have been lost. Never reapply
        # a preview action once the new round has actually been committed.
        return _view(slot, s, options)
    view = _view(slot, s, options)
    if event["revision"] != s["revision"] or event["action_id"] == s.get("last_action_id"):
        return view
    _require(op in view["available_actions"])
    new = s.copy()
    if bank and op in step_actions:
        new = _bank_change(slot, s, event)
    elif op in ("ANSWER", "SKIP", "SET_SELECTED", "NEXT"):
        topic = TOPICS[s["cursor"]]
        _require(event["topic_id"] == topic)
        spec = _taxonomy(slot)[1].get(topic, DEFAULT)
        if op == "SET_SELECTED":
            _require(type(event["set_selected"]) is bool and "answer" not in event)
            change = set(_answer(spec, event))
            draft = set(s.get("draft", []))
            draft = draft | change if event["set_selected"] else draft - change
            new["draft"] = [i for i in spec["choices"] if i in draft]
            if new["draft"]:
                _choices(_taxonomy(slot)[1], topic, new["draft"])
            return _persist_choice(slot, record, new, event, options)
        saved = new.pop("draft", [])
        ids = saved if op == "NEXT" else _answer(spec, event)
        new["answers"] = {**s["answers"], topic: ids}
        new["cursor"] += 1
        if new["cursor"] == len(TOPICS):
            new["phase"] = "REVIEW"
    elif op == "REVIEW":
        if new.get("draft"):
            new["answers"] = {**s["answers"], TOPICS[s["cursor"]]: new.pop("draft")}
            new["cursor"] += 1
        new["phase"] = "REVIEW"
    elif op == "RESELECT":
        new.update(phase="ANSWERING", cursor=0, answers={})
        if bank:
            new.update(path=list(BANK), sub=0)
    elif op == "START":
        key = (slot.household, slot.conversation_binding, s["round_id"], s["revision"])
        new.update(phase="QUEUED", job_id=sha256(repr(key).encode()).hexdigest())
    elif op == "SUPPLEMENT":
        text = event["text"]
        _require(isinstance(text, str) and text.strip() and len(text) <= 500)
        ref = slot.stage_supplement(s["job_id"], event["action_id"], text)
        _require(_id(ref))
        new.update(phase="QUEUED", step=s["step"]+1, supplement_ref=ref)
    elif op == "GET_RESULT":
        if s["phase"] in ("QUEUED", "RUNNING", "RETRY"):
            record = run_research_job(slot, record, options, submit, direction)
            return _view(slot, record[2], options)
        return _view(slot, confirm_delivery(slot, record), options)
    return _persist_choice(slot, record, new, event, options)
