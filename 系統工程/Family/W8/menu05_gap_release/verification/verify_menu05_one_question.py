"""Four original Work entries with isolated session keys and only mocked public research."""
import importlib, json, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from family_conversation_lease import RECEIPT_HEADER

def verify(member, number):
    cls = getattr(importlib.import_module(member.lower() + "_menu_entry"), member + "Work")
    key = member + "20001208110000"
    def create():
        return cls(5, latest_receipt=RECEIPT_HEADER + "\n" + key,
                   github_login=dict(encoding="utf-8", sha="fixture", content=f"Key {key}\nStatus 登入\n"),
                   files=SimpleNamespace(client_id="fam_" + str(number)*32, ledger_id="isolated"))
    def reject(*args):
        raise AssertionError("unexpected data access")
    with TemporaryDirectory() as tmp:
        work = create()
        calls = []
        def evidence(_work, _round, topics):
            calls.append(topics)
            return {"market":{"direction":"測試市場方向","as_of":"2026-12-01",
                              "basis":"測試來源","source":"https://example.invalid/macro"}}
        def run(value):
            return work.run(work_dir=Path(tmp), load_runtime=lambda _: ROOT/"runtime/core/系統工程/Family",
                            fetch_drive=reject, public_search=reject, payload=value, menu05_sources=evidence)
        assert run("要")["status"] == "MENU05_EXPIRED"
        original = run("05")
        assert original["question_id"] == 0 and original["revision"] == 0
        assert original["presentation"] == "one_question"
        assert not ({"groups","items","actions","widget_args","widget_tool"} & original.keys())
        first_token = original["reply_tokens"]["要"]
        selected = run(first_token)
        assert (selected["question_id"], selected["selected"]) == (1, ["跨地區分散"])
        work = create()
        shown = run("05")
        assert (shown["round"], shown["revision"], shown["question_id"]) == (original["round"],1,1)
        stale = run(first_token)
        assert stale["question_id"] == 1 and stale["selected"] == ["跨地區分散"]
        assert run("不要")["question_id"] == 2
        raw = run("要")
        assert raw["question_id"] == 3 and raw["selected"] == ["跨地區分散","產業主題"]
        assert "找能補足指定資產類別或地區的標的" in raw["text"]
        assert not calls
        submitted = run("開始研究")
        assert not submitted["requires_research_context"]
        assert calls == [("跨地區分散","產業主題")], calls
        work = create()
        assert run("開始研究")["status"] == "MENU05_ALREADY_SUBMITTED"
        assert calls == [("跨地區分散","產業主題")]
        fresh = run("05")
        assert fresh["round"] != original["round"]
        seen = []
        for i in range(20):
            assert fresh["question_id"] == i
            seen.append(fresh["text"].splitlines()[0])
            fresh = run(fresh["reply_tokens"]["不要"])
        assert len(set(seen)) == 20 and "question_id" not in fresh
        assert "沒有選" in fresh["text"]
        assert len(calls) == 1
        assert run("比較 VT 和 VOO")["status"] == "MENU05_DIRECT_REQUEST"
        other = run({"menu05_action":"new_round"})
        assert other["question_id"] == 0 and other["round"] != fresh["round"]
        data_file = Path(tmp) / ".menu05" / (work.menu05_session_key + ".json")
        data_file.write_text(json.dumps({"round":"1717171717171717","revision":3,
                                         "selected":[6,11],"consumed":False}))
        work = create()
        migrated = run({"menu05_action":"resume"})
        assert (migrated["round"], migrated["revision"], migrated["selected"]) == (
            "1717171717171717",3,["分散風險","市場環境"])
        cleared = run("清除選擇")
        assert cleared["round"] == migrated["round"] and cleared["question_id"] == 0 and not cleared["selected"]
        print(member, "PASS: 20 distinct questions, resume, stale reply, early Start once, migration, direct text")

for n, member in enumerate(("Arthur","Joseph","MOU","Lilian"),1):
    verify(member,n)
