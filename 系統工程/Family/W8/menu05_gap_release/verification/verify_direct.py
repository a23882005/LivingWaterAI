"""Exercise the four original 05 entries without any family data."""
from decimal import Decimal
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from family_conversation_lease import RECEIPT_HEADER
from verify_source_conflicts import fund


def verify(member, folder, failure):
    cls = getattr(importlib.import_module(member.lower() + "_menu_entry"), member + "Work")
    key = member + "20001208110000"
    work = cls(5, latest_receipt=RECEIPT_HEADER + "\n" + key,
               github_login=dict(encoding="utf-8", sha="fixture", content=f"Key {key}\nStatus 登入\n"),
               files=SimpleNamespace(client_id="fam_" + "1"*32, ledger_id="isolated"))
    def reject(*args):
        raise AssertionError("unexpected data access")
    def run(value):
        return work.run(work_dir=folder, load_runtime=lambda _: ROOT/"runtime/core/系統工程/Family",
                        fetch_drive=reject, public_search=reject, payload=value)
    def tap(page, index):
        return run((page["items"] + page["actions"])[index]["message"])


    initial=run("05")
    assert len(initial["items"])==20 and "widget_tool" not in initial
    selected=tap(initial,0)
    assert run("05")["widget_args"]==selected["widget_args"]
    assert tap(selected,0)["selected"]==[]
    selected=tap(run("05"),0)
    message=selected["actions"][0]["message"]
    waiting=run(message)
    assert waiting["requires_research_context"] and not waiting["results"] and not waiting["answer"]
    assert run("05")["widget_args"]==selected["widget_args"]
    calls=[]
    offline = failure
    def fetch(operation, query, limit):
        calls.append(query)
        if offline: raise RuntimeError("offline")
        return [fund(key, ".2", key) for key in query["tickers"]]
    payload={"menu05_action":"text","text":message,"context":{"requests":[{"intent":"understand","tickers":["BETA"]}]}}
    def submit():
        return work.run(work_dir=folder,load_runtime=lambda _: ROOT/"runtime/core/系統工程/Family",fetch_drive=reject,public_search=fetch,payload=payload)
    first=submit()
    if failure:
        assert first["results"][0]["status"] == "SOURCE_UNAVAILABLE"
        assert first["requires_research_context"] and first["notice"]
        assert first["retry_action"] == selected["actions"][0]
        assert len(calls) == 1
        assert run("05")["widget_args"] == selected["widget_args"]
        offline = False
        first = submit()
        assert first["results"][0]["candidate_instruments"] and not first["requires_research_context"]
        assert submit()["status"] == "MENU05_ALREADY_SUBMITTED" and len(calls) == 2
        print(member, "outage retains same round and choices; explicit retry succeeds once PASS")
        return
    second=submit()
    assert first["results"][0]["candidate_instruments"] and len(calls)==1 and not first["requires_research_context"]
    assert second["status"]=="MENU05_ALREADY_SUBMITTED"
    print(member,"05, retry, deselect, empty context, same action + context, one lookup PASS")
from tempfile import TemporaryDirectory
for member in ("MOU","Arthur","Joseph","Lilian"):
    for failure in [False,True]:
        with TemporaryDirectory() as folder: verify(member,Path(folder),failure)
