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
    new = dict(state, revision=state["revision"] + 1 if old or state.get("trial_id") else 0,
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
    if getattr(slot, "selection_only", False):
        actions = ["ANSWER"] if phase == "ANSWERING" and not s["cursor"] and not s["answers"] else []
    if phase == "NEEDS_INPUT":
        message = slot.question(s["job_id"], s["step"])
    if phase == "RUNNING" and getattr(slot, "private_job_store", False):
        job = slot.outcome((s["job_id"], s["step"]), s["round_id"])
        if not job:
            message = "尚未確認來源是否執行，只回查本輪，不重送。"
        elif job["status"] == "AWAITING_SOURCE":
            message = "已建立研究工作，等待正式資料來源回件。"
        elif job and job["status"] in ("MENU05_RESEARCH_REQUEST", "RESEARCH_EVIDENCE"):
            message = "研究條件已保存，等待本輪完整證據與結論。"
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
            elif rows and all(r["status"] == "TOOL_FETCH_REQUIRED" for r in rows):
                # The engine explicitly returned before dispatching any public query.
                response["status"] = "NOT_EXECUTED"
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
        return _save(slot, record, dict(s, phase="RETRY", step=s["step"]+1), token_hex(16))[0]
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


def _trial_action(slot, record, event, options):
    """One real first selection only. Opening the pilot never creates a JSON."""
    op = event.get("action")
    _require(op in ("OPEN_OR_RESUME", "ANSWER") and _id(event.get("action_id")))
    if op == "OPEN_OR_RESUME":
        _require(set(event) == {"action", "action_id"})
    else:
        _require(set(event) == {"action", "action_id", "round_id", "revision",
                               "taxonomy_version", "topic_id", "key", "choice_id"})
    if record and record[2].get("trial_id") == slot.trial_id:
        saved = record[2]
        _require(op == "OPEN_OR_RESUME" or (
            saved["last_action_id"] == event["action_id"]
            and event["round_id"] == saved["round_id"]
            and event["taxonomy_version"] == BANK_VERSION
            and event["revision"] == saved["revision"] - 1
            and event["topic_id"] == "global_diversification" and event["key"] == "coverage"
            and saved["answers"] == {"global_diversification": {"coverage": [event["choice_id"]]}}))
        return _view(slot, saved, options)
    _require((record[:2] if record else None) == slot.trial_baseline)
    s = record[2] if record else dict(_fresh(slot), round_id=slot.trial_id)
    _require(s["phase"] == "ANSWERING" and s["cursor"] == s["sub"] == 0
             and not s["answers"] and not s.get("draft") and not s["job_id"])
    if op == "OPEN_OR_RESUME":
        return _view(slot, s, options)
    _require(event["round_id"] == s["round_id"] and event["taxonomy_version"] == BANK_VERSION
             and type(event["revision"]) is int and event["revision"] == s["revision"])
    new = _bank_change(slot, s, event)
    _require(new["cursor"] == 1 and new["phase"] == "ANSWERING")
    new["trial_id"] = slot.trial_id
    current, won = _save(slot, record, new, event["action_id"])
    _require(won and current[2]["last_action_id"] == event["action_id"])
    return _view(slot, current[2], options)


def handle_action(slot, event, options, submit, direction):
    _require(isinstance(event, dict) and len(options) == len(TOPICS))
    op = event.get("action")
    record = _read(slot)
    if getattr(slot, "selection_only", False):
        _require(slot.trial_enabled)
        return _trial_action(slot, record, event, options)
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


# Private POSIX deployment. Only use a dedicated, authenticated Work directory.
# Never mount a Library download or an unverified Sources copy as this store.
class PrivateWork:
    private_job_store = True

    def __init__(self, directory, household, binding, *, delivery=None, normalizer=None):
        import os
        import stat

        self.root = Path(directory)
        _require(self.root.is_absolute() and self.root.resolve() == self.root)
        info = self.root.stat()
        _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                 and not info.st_mode & 0o077 and household in MEMBERS and _id(binding))
        self.household = household
        self.conversation_binding = binding
        self.directory_id = f"{info.st_dev}-{info.st_ino}"
        self.delivery = delivery
        self.normalizer = normalizer
        self.filename = _name(self)

    def _path(self, name):
        import os
        info = self.root.lstat()
        _require(self.directory_id == f"{info.st_dev}-{info.st_ino}"
                 and info.st_uid == os.geteuid() and not info.st_mode & 0o077
                 and Path(name).name == name)
        return self.root / name

    def _load(self, name):
        import os
        import stat
        path = self._path(name)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            _require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                     and info.st_nlink == 1 and not info.st_mode & 0o077)
            return json.load(f)

    def _write(self, name, value, *, create):
        import os
        from tempfile import NamedTemporaryFile
        path = self._path(name)
        with NamedTemporaryFile(dir=self.root, delete=False) as f:
            temp = Path(f.name)
            try:
                f.write(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())
                f.flush()
                os.fsync(f.fileno())
                if create:
                    os.link(temp, path)
                else:
                    os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def read(self, name):
        _require(name == self.filename)
        try:
            data = self._load(name)
        except FileNotFoundError:
            return None
        meta = data.pop("_storage")
        _require(meta["directory_id"] == self.directory_id and _id(meta["file_id"])
                 and type(meta["version"]) is int and meta["version"] >= 0)
        return meta["file_id"], meta["version"], data

    def inventory(self, name):
        record = self.read(name)
        return [(self.directory_id, name, record[0])] if record else []

    def cas(self, name, expected, data):
        import os
        import fcntl
        _require(name == self.filename and data["household"] == self.household
                 and data["conversation_binding"] == self.conversation_binding)
        # All writers lock the directory inode, not the replaced JSON inode.
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if getattr(self, "selection_only", False):
                _require(self.trial_enabled and expected == self.trial_baseline and
                         data.get("trial_id") == self.trial_id and not data["job_id"])
            old = self.read(name)
            if (old[:2] if old else None) != expected:
                raise FileExistsError
            if old:
                prior = old[2]
                _require(prior["household"] == self.household and
                         prior["conversation_binding"] == self.conversation_binding)
                if prior["round_id"] != data["round_id"]:
                    _require(prior["phase"] == "completed" and
                             data["previous_receipt"]["round_id"] == prior["round_id"] and
                             (data["answers"] or data.get("draft")))
            meta = dict(directory_id=self.directory_id, file_id=old[0] if old else token_hex(16),
                        version=old[1]+1 if old else 0)
            self._write(name, dict(data, _storage=meta), create=not old)
        finally:
            os.close(fd)

    def validate_field(self, rid, tid, key, text):
        _require(key in {"market_detail", "sector_detail", "instrument", "instruments", "candidate"}
                 and re.fullmatch(r"[a-zA-Z0-9一-鿿、，, .&－-]{1,100}", text)
                 and not re.search(r"\d{7}|帳號|密碼|金額|持有數量", text))
        return text.strip()

    def stage_supplement(self, job, action, text):
        _require(self.normalizer is not None)
        ref = sha256((job + "|" + action).encode()).hexdigest()
        name = ref + ".input"
        try:
            self._write(name, dict(job=job, text=text), create=True)
        except FileExistsError:
            _require(self._load(name) == dict(job=job, text=text))
        return ref

    def normalize(self, key, topics, ref):
        if self.normalizer:
            return self.normalizer(key, topics, ref)
        # Safe public subset. Do not infer a ticker from a name or a personal allocation.
        requests, unresolved = [], []
        constraints = [t["summary"] for t in topics if t["topic_id"] in ("risk", "overlap")
                       and all("choice_ids" in c for c in t["conditions"])]
        for topic in topics:
            fields = {c["key"]: c for c in topic["conditions"]}
            market = fields.get("coverage", {}).get("market")
            if market:
                requests.append(dict(intent="fill_gap", gap=dict(
                    description="、".join([topic["summary"], *constraints])[:200], market=market, purpose="expand")))
            elif topic["topic_id"] in ("single_product", "compare_products"):
                raw = (fields.get("instrument") or fields.get("instruments") or {}).get("value")
                symbols = re.split(r"[、，, ]+", (raw or "").strip())
                if (all(re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", t) for t in symbols)
                        and len(symbols) == len(set(symbols)) <= 8
                        and (len(symbols) == 1) == (topic["intent"] == "understand")):
                    requests.append(dict(intent=topic["intent"], tickers=symbols))
                else:
                    unresolved.append(topic["topic_id"])
            else:
                unresolved.append(topic["topic_id"])
        return dict(requests=requests, unresolved=unresolved)

    def _job_name(self, key):
        job, step = key
        _require(re.fullmatch("[0-9a-f]{64}", job) and type(step) is int and step >= 0)
        return f"{job}.{step}.job"

    def store_outcome(self, key, rid, response):
        # Immutable dispatch receipt. Evidence synthesis/delivery is a separate
        # authenticated action; an engine response alone never means delivered.
        payload = dict(round_id=rid, status=response["status"], response=response)
        self._write(self._job_name(key), payload, create=True)

    def outcome(self, key, rid):
        try:
            stored = self._load(self._job_name(key))
        except FileNotFoundError:
            return None
        _require(stored["round_id"] == rid)
        try:
            result = self._load(self._job_name(key) + ".result")
        except FileNotFoundError:
            return stored
        _require(result["round_id"] == rid and result["job_id"] == key[0]
                 and result["step"] == key[1] and result["text"].strip())
        return dict(status="RESEARCH_EVIDENCE", complete=True,
                    result_id=self._job_name(key) + ".result")

    def question(self, job, step):
        return self._load(self._job_name((job, step)))["response"]["text"]

    def save_verified_result(self, job, step, rid, text):
        """Trusted Work only, after checking sources. Never exposed as an MCP tool."""
        key = (job, step)
        record = _read(self)
        _require(record and (record[2]["job_id"], record[2]["step"], record[2]["round_id"],
                             record[2]["phase"]) == (job, step, rid, "RUNNING"))
        stored = self._load(self._job_name(key))
        _require(stored["round_id"] == rid and stored["status"] != "NOT_EXECUTED"
                 and isinstance(text, str) and text.strip())
        name = self._job_name(key) + ".result"
        value = dict(job_id=job, step=step, round_id=rid, text=text)
        try:
            self._write(name, value, create=True)
        except FileExistsError:
            _require(self._load(name) == value)
        return name

    def result_text(self, rid, result):
        _require(re.fullmatch(r"[a-f0-9]{64}\.[0-9]+\.job\.result", result))
        saved = self._load(result)
        _require(saved["round_id"] == rid)
        return saved["text"]

    def deliver_once_and_read_back(self, binding):
        if self.delivery is None:
            return None
        return self.delivery(binding, self.result_text(binding["round_id"], binding["result_id"]))


def mcp_server(handlers):
    """Register real MCP resources and tools on the private per-Work transport."""
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.lowlevel.helper_types import ReadResourceContents

    server = Server("family-menu05")

    @server.list_resources()
    async def resources():
        return [types.Resource(uri=RESOURCE, name="05 尋找新標的物", mimeType=resource()["mimeType"])]

    @server.read_resource()
    async def read_resource(uri):
        _require(str(uri) == RESOURCE)
        ui = resource()
        return [ReadResourceContents(ui["text"], ui["mimeType"])]

    @server.list_tools()
    async def list_tools():
        return [types.Tool(**descriptor) for descriptor in (OPEN_TOOL, TOOL)]

    @server.call_tool()
    async def execute(name, arguments):
        try:
            return types.CallToolResult(**call_tool(handlers, arguments, name))
        except Exception:
            # Never return private paths, credentials or a raw provider exception.
            return types.CallToolResult(isError=True, content=[
                types.TextContent(type="text", text="未確認本戶本串回件，請重新開啟 05 核對進度。")])

    return server


async def serve_stdio(handlers):
    from mcp.server.stdio import stdio_server
    server = mcp_server(handlers)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def _work_slot(work, private_directory, conversation_binding, *, selection_only,
               delivery=None, normalizer=None):
    _require(work.number == 5 and work.household == "Arthur" and _id(conversation_binding))
    work.require_login()
    session = work.menu05_session_key
    binding = sha256((session + "|" + conversation_binding).encode()).hexdigest()
    slot = PrivateWork(private_directory, work.household, binding,
                       delivery=delivery, normalizer=normalizer)

    slot.selection_only = selection_only
    if selection_only:
        # This pilot has create-only authority, even an empty file belongs to the family.
        _require(not slot._path(slot.filename).exists() and not slot._path(slot.filename).is_symlink())
        slot.trial_baseline = None
        slot.trial_id = token_hex(16)
        slot.trial_enabled = True
    return slot


def bind_work(work, private_directory, conversation_binding, *, public_search=None,
              sources=None, normalizer=None, delivery=None, selection_only=True, attach=True):
    """Call inside one authenticated Work. Never accept these arguments from MCP."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("arthur_05_public",
                                                Path(__file__).with_name("on_demand_public.py"))
    public = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(public)

    slot = _work_slot(work, private_directory, conversation_binding,
                      selection_only=selection_only, delivery=delivery, normalizer=normalizer)
    session = work.menu05_session_key

    class BoundHost:
        storage = slot

        def verified_slot(self, entry, auth):
            _require(entry is work and auth is work and work.number == 5
                     and work.menu05_session_key == session and work.household == slot.household)
            return slot

    host = BoundHost()
    if attach:
        work.menu05_host = host
    handlers = public.public_handlers(work, work, trusted_public_fetcher=public_search,
                                      menu05_sources=sources, menu05_host=host)
    if not attach:
        return handlers, slot
    return handlers


class _TrialReadback:
    def receipt(self):
        """Read back from the authoritative directory. No trial click means no proof."""
        _require(self.enabled and self.work.number == 5 and self.work.household == "Arthur"
                 and self.work.menu05_session_key == self.session)
        self.work.require_login()
        slot = self.slot
        record = _read(slot)
        _require(record and record[2].get("trial_id") == slot.trial_id)
        fid, version, s = record
        _require(version == 0 and slot.trial_baseline is None)
        _require(s["cursor"] == 1 and s["phase"] == "ANSWERING" and not s["job_id"]
                 and set(s["answers"]) == {"global_diversification"})
        ids = s["answers"]["global_diversification"]["coverage"]
        _require(len(ids) == 1 and ids[0] in {
            item["id"] for item in BANK["global_diversification"]["steps"][0]["allowed"]})
        return dict(household="Arthur", filename=slot.filename, version=version,
                    revision=s["revision"], choice_id=ids[0], next_topic=_bank_current(s)[0]["id"],
                    same_file=False, research_started=False, saved_at=s["updated_at"],
                    event_digest=sha256(s["last_action_id"].encode()).hexdigest()[:16])

    def close(self):
        self.enabled = False
        self.slot.trial_enabled = False


class WorkMessageTrial(_TrialReadback):
    """A single live Work owns the marker table. No listener or process needed."""
    def __init__(self, work, directory, thread):
        self.work, self.thread = work, thread
        self.session = work.menu05_session_key
        self.slot = _work_slot(work, directory, thread, selection_only=True)
        self.enabled = True
        self.actions = {}

    def dispatch(self, work, text, received, options):
        _require(self.enabled and work is self.work and work.number == 5
                 and work.household == "Arthur" and work.menu05_session_key == self.session)
        if text == "05":
            _require(received is None)
            event = dict(action="OPEN_OR_RESUME", action_id=token_hex(16))
        else:
            # Only an exact, previously issued opaque marker can select a row.
            # Host evidence never comes from the prompt or the component.
            _require(isinstance(text, str) and re.fullmatch(r"05｜W1｜[a-f0-9]{32}", text)
                     and text in self.actions and isinstance(received, dict)
                     and received.get("transport") in ("ui/message", "sendFollowUpMessage")
                     and received.get("thread") == self.thread
                     and received.get("automatic") is True
                     and received.get("text") == text and _id(received.get("message_id")))
            event = self.actions[text]
        view = _trial_action(self.slot, _read(self.slot), event, options)
        view["transport"] = "work_message_v1"
        q = view["current_question"]
        if "ANSWER" in view["available_actions"]:
            if not self.actions:
                for choice in q["choices"]:
                    action_id = token_hex(16)
                    marker = "05｜W1｜" + action_id
                    self.actions[marker] = dict(
                        action="ANSWER", action_id=action_id, round_id=view["round_id"],
                        revision=view["revision"], taxonomy_version=view["taxonomy_version"],
                        topic_id=q["topic_id"], key=q["key"], choice_id=choice["choice_id"])
            by_choice = {a["choice_id"]: marker for marker, a in self.actions.items()}
            for choice in q["choices"]:
                choice["message"] = by_choice[choice["choice_id"]]
        elif event["action"] == "ANSWER":
            proof = self.receipt()
            _require(proof["event_digest"] == sha256(event["action_id"].encode()).hexdigest()[:16])
            view["receipt"] = dict(proof, transport=received["transport"],
                                   message_digest=sha256(received["message_id"].encode()).hexdigest()[:16])
        return view

    def component(self):
        """Private Work resource only. Disable tools/call fallback for this mode."""
        return resource()["text"].replace('lang="zh-Hant"', 'lang="zh-Hant" data-work-message', 1)

    def close(self):
        super().close()
        self.actions.clear()


class ArthurTrial(_TrialReadback):
    """Private ASGI adapter, created once inside an already authenticated Work.

    The caller must resolve Work and thread on every request from server-side
    context. There is no public listener or fallback to HTTP-supplied identity.
    """
    def __init__(self, work, directory, thread, *, host, origins=()):
        from mcp.server.transport_security import TransportSecuritySettings
        _require(host and "*" not in host and all("*" not in o for o in origins))
        self.security = TransportSecuritySettings(allowed_hosts=[host], allowed_origins=list(origins))
        self.work, self.thread = work, thread
        self.session = work.menu05_session_key
        self.handlers, self.slot = bind_work(work, directory, thread, selection_only=True, attach=False)
        self.enabled = True

    async def __call__(self, scope, receive, send):
        # Only trusted upstream Work middleware sets ASGI state. Never use
        # request headers, cookies, MCP _meta, query parameters or form data.
        state = scope.get("state") or {}
        await self.post(scope, receive, send, current_work=state.get("menu05_work"),
                        current_thread=state.get("menu05_thread"))

    async def post(self, scope, receive, send, *, current_work, current_thread):
        from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
        from starlette.responses import Response
        if (not self.enabled or current_work is not self.work or current_thread != self.thread
                or current_work.number != 5 or current_work.household != "Arthur"
                or current_work.menu05_session_key != self.session
                or scope["type"] != "http" or scope["method"] != "POST"):
            return await Response(status_code=403)(scope, receive, send)
        current_work.require_login()
        manager = StreamableHTTPSessionManager(
            mcp_server(self.handlers), stateless=True, json_response=True,
            security_settings=self.security, max_request_body_size=16384)
        async with manager.run():
            await manager.handle_request(scope, receive, send)

def isolated_handlers(directory):
    """Local process only. No Family authentication, external providers or delivery."""
    import on_demand_public as public

    root = Path(directory)
    root.mkdir(mode=0o700, exist_ok=False)
    slot = PrivateWork(root, "Arthur", token_hex(32))
    engine = public._load_menu05()

    def submit(state, context):
        def public_only(request):
            return engine.run(request, fetcher=None, read_snapshot=None, identity=None)
        return public._submit(state, context, public_only, None, None)

    def research(payload):
        event = payload.get("menu05_event", {"action": "OPEN_OR_RESUME", "action_id": token_hex(16)})
        return handle_action(slot, event, public.OPTIONS, submit, public.DIRECTION)

    return {"research_candidates": research}


if __name__ == "__main__":
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(description="Private, isolated Menu 05 MCP stdio")
    parser.add_argument("--isolated-new-directory", required=True, type=Path)
    args = parser.parse_args()
    asyncio.run(serve_stdio(isolated_handlers(args.isolated_new_directory)))
