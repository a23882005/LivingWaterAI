"""Replay exact three-action messages in four isolated original Work entries."""
import importlib,sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from family_conversation_lease import RECEIPT_HEADER
def verify(member,n):
    cls=getattr(importlib.import_module(member.lower()+"_menu_entry"),member+"Work")
    key=member+"20001208110000"
    def create():
        return cls(5,latest_receipt=RECEIPT_HEADER+"\n"+key,
          github_login=dict(encoding="utf-8",sha="fixture",content=f"Key {key}\nStatus 登入\n"),
          files=SimpleNamespace(client_id="fam_"+str(n)*32,ledger_id="isolated"))
    def deny(*args): raise AssertionError("unexpected access")
    with TemporaryDirectory() as tmp:
        work=create(); calls=[]; ready=False
        def evidence(_,rid,topics):
            calls.append((rid,topics))
            return {"market":{"direction":"合成市場方向","as_of":"2026-12-01"}} if ready else {}
        def run(payload):
            return work.run(work_dir=Path(tmp),load_runtime=lambda _:ROOT/"runtime/core/系統工程/Family",
                fetch_drive=deny,public_search=deny,payload=payload,menu05_sources=evidence)
        def choices(page):
            assert [c["label"] for c in page["choices"]]==["要","不要","不用再找，開始研究"]
            assert not {"widget_args","widget_tool","groups","items"}.intersection(page)
            assert all(c["message"].startswith(f"05｜{page['round']}｜{page['revision']}｜") for c in page["choices"])
            return [c["message"] for c in page["choices"]]
        page=run("05"); yes,no,start=choices(page)
        empty=run(start)
        assert empty["question_id"]==0 and empty["round"]==page["round"] and "沒有開始研究" in empty["text"]
        page=run(yes); assert page["selected"]==["跨地區分散"] and page["question_id"]==1
        assert run(no)["question_id"]==1
        _,no,_=choices(page)
        page=run(no); assert page["selected"]==["跨地區分散"] and page["question_id"]==2
        yes,_,start=choices(page); assert not calls
        pending=run(start); assert pending["requires_research_context"] and pending["resume_message"]==start
        work=create()
        resumed=run("05")
        assert resumed["status"]=="MENU05_RESEARCH_PENDING" and resumed["selected"]==["跨地區分散"]
        assert run(yes)["status"]=="MENU05_RESEARCH_PENDING"
        supplement=run("非美市場")
        assert supplement["status"]=="MENU05_RESEARCH_PENDING" and supplement["supplement"]=="非美市場"
        assert supplement["round"]==page["round"] and supplement["resume_message"]==start
        ready=True
        result=run({"menu05_action":"text","text":start,"context":{"requests":[]}})
        assert not result["requires_research_context"],result
        assert len(calls)==2 and all(c==(page["round"],("跨地區分散",)) for c in calls)
        work=create()
        assert run(start)["status"]=="MENU05_ALREADY_SUBMITTED" and len(calls)==2
        page=run("05"); assert page["question_id"]==0 and page["round"]!=resumed["round"]
        assert run("比較 VT 和 VOO")["status"]=="MENU05_DIRECT_REQUEST"
        print(member,"PASS: 3 exact controls, empty stop, stale tap, freeze/resume, scoped submit, replay")
for i,name in enumerate(("Arthur","Joseph","MOU","Lilian"),1): verify(name,i)
