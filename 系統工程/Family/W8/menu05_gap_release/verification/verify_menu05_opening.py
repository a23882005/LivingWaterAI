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


def verify(member):
    cls = getattr(importlib.import_module(member.lower() + "_menu_entry"), member + "Work")
    key = member + "20001208110000"
    work = cls(5, latest_receipt=RECEIPT_HEADER + "\n" + key,
               github_login=dict(encoding="utf-8", sha="fixture", content=f"Key {key}\nStatus 登入\n"),
               files=SimpleNamespace(client_id="fam_" + "1"*32, ledger_id="isolated"))
    def reject(*args):
        raise AssertionError("unexpected data access")
    def run(value):
        return work.run(work_dir=ROOT, load_runtime=lambda _: ROOT/"runtime/core/系統工程/Family",
                        fetch_drive=reject, public_search=reject, payload=value)
    def tap(page, index):
        return run((page["items"] + page["actions"])[index]["message"])

    for index in range(20):
        page = run({"menu05_action":"new_round"})
        assert [len(group["items"]) for group in page["groups"]] == [5]*4
        assert page["selected"] == []
        labels = [item["label"] for item in page["items"]]
        assert all(label.startswith("☐ ") for label in labels)
        assert len({label.split()[1] for label in labels}) == 20
        assert page["text"].split("\n\n")[1] == page["groups"][0]["title"]
        assert all(label in page["text"].split("\n\n") for label in labels)
        selected = tap(page, index)
        assert len(selected["selected"]) == 1 and selected["items"][index]["checked"]
        assert selected["items"][index]["label"] == "☑" + labels[index][1:]
        result = tap(selected, 20)
        if index == 19:
            assert result["status"] == "NEEDS_INPUT" and "看市場" in result["text"]
        else:
            assert result["questions"][0]["topic"] == selected["selected"][0]
        if index != 19:
            assert result["requires_research_context"]
            assert tap(selected, 20)["requires_research_context"]
        else:
            assert tap(selected, 20)["status"] == "MENU05_ALREADY_SUBMITTED"

    page = run({"menu05_action":"new_round"})
    args = page["widget_args"]
    assert "widget_tool" not in page  # opening is native first; never auto-launch a failing iframe
    assert args == {key:page[key] for key in ("round", "revision", "selected", "groups", "actions")} | {"member": member}
    assert "原生 pressable" in page["instructions"]
    wrong = f"05｜{page['round']}｜0｜f"
    invalid = run(wrong)["widget_args"]
    assert invalid.pop("notice") and invalid == args
    first, market = page["items"][0], page["items"][11]
    one = run(first["message"])
    replay = run(first["message"])["widget_args"]
    assert replay.pop("notice") and replay == one["widget_args"]
    assert run(market["message"])["selected"] == one["selected"]
    two = run(one["items"][11]["message"])
    assert two["selected"] == ["跨地區分散","市場環境"]
    only_market = run(two["items"][0]["message"])
    assert only_market["selected"] == ["市場環境"]
    assert run({"menu05_action":"resume"})["widget_args"] == only_market["widget_args"]
    assert run(only_market["actions"][1]["message"])["selected"] == []
    page = run("05")
    args = page["widget_args"]
    assert run({"menu05_action":"resume"})["widget_args"] == args
    message = page["actions"][0]["message"] + "：市場環境、跨地區分散"
    calls = []
    def submit_widget():
        return work.run(work_dir=ROOT, load_runtime=lambda _: ROOT/"runtime/core/系統工程/Family",
                        fetch_drive=reject, public_search=reject, payload=message,
                        menu05_sources=lambda w, r, topics: calls.append(tuple(topics)) or {})
    assert [q["topic"] for q in submit_widget()["questions"]] == ["市場環境", "跨地區分散"]
    assert run({"menu05_action":"resume"})["selected"] == ["市場環境","跨地區分散"]
    assert calls == [("市場環境", "跨地區分散")]
    run({"menu05_action":"new_round"})
    assert run(message)["status"] == "MENU05_EXPIRED"
    page = run({})
    empty = tap(page, 20)
    assert "請先勾選" in empty["text"]
    two = tap(tap(page, 0), 6)
    assert len(two["selected"]) == 2
    one = tap(two, 0)
    assert one["selected"] == ["分散風險"]
    cleared = tap(one, 21)
    assert cleared["round"] == page["round"] and not cleared["selected"]
    two = run("跨地區分散、分散風險")
    assert len(two["selected"]) == 2
    result = tap(two, 20)
    assert len(result["questions"]) == 2
    assert result["requires_research_context"]
    assert run("補充地區")["status"] == "MENU05_DIRECT_REQUEST"
    assert run("Menu")["status"] == "MENU05_EXIT"
    assert tap(two, 20)["status"] == "MENU05_EXPIRED"
    fresh = run("05")
    assert fresh["round"] != page["round"] and not fresh["selected"]
    assert tap(two, 0)["status"] == "MENU05_EXPIRED"
    assert run("不知道")["status"] == "NEEDS_INPUT"
    assert run("比較我指定的兩檔 ETF")["status"] == "MENU05_DIRECT_REQUEST"
    # Synthetic portfolio: 80% A at 50% tech, 20% C at 0%; B at 20%.
    for symbols in (("ALPHA", "BETA", "GAMMA"), ("FA", "FB", "FC")):
        original, candidate, other = symbols
        rows = {key: fund(key, share, key) for key, share in
                ((original, ".5"), (candidate, ".2"), (other, "0"))}
        queries = []
        def fetch(operation, query, limit):
            assert operation == "research_facts"
            queries.append(query)
            return [rows[key] for key in query["tickers"]]
        page = run("05")
        selected = tap(tap(page, 0), 6)
        message = selected["actions"][0]["message"]
        basis = {"origin": "general_market", "scope": "equity",
                 "positions": [{"ticker": original, "weight": ".8"}, {"ticker": other, "weight": ".2"}]}
        request = {"intent": "fill_gap", "tickers": [candidate], "baseline": basis,
                   "gap": {"description": "降低科技集中", "dimension": "sector", "key": "TECH",
                           "direction": "decrease"}}
        cases = [{"kind": "new_money", "weight": ".1"},
                 {"kind": "from_holding", "weight": ".1", "from_ticker": original}]
        payload = {"menu05_action": "text", "text": message,
                   "context": {"requests": [dict(request, scenario=case) for case in cases]}}
        def submit():
            return work.run(work_dir=ROOT, load_runtime=lambda _: ROOT/"runtime/core/系統工程/Family",
                            fetch_drive=reject, public_search=fetch, payload=payload)
        result = submit()
        for row, after in zip(result["results"], (".38", ".37"), strict=True):
            calc = row["candidate_instruments"][0]["comparisons"][0]["calculation"]
            assert Decimal(calc["before"]) == Decimal(".4") and Decimal(calc["after"]) == Decimal(after)
        assert queries and submit()["status"] == "MENU05_ALREADY_SUBMITTED"
    # Test assembly of dated analyst findings and already-issued 04 receipts.
    for mismatch in (None, "household", "round", "listing", "basis", "missing"):
        page = run("05")
        selected = run("可能低估、市場環境、進攻防禦、產業優先順序")
        def verified(bound_work, round_id, topics):
            assert bound_work is work and round_id == page["round"] and len(topics) == 4
            binding = dict(household=member, round=round_id, listing="TEST@TEST", basis="新增資金")
            if mismatch in binding:
                binding[mismatch] = "other"
            return {
                "valuations": [
                    {"instrument": "甲", "priority_reason": "先觀察，獲利預估下修",
                     "as_of": "2026-12-01", "metric": "預估本益比", "observation": "12 倍",
                     "basis": "同業", "comparison": "15 倍", "counterevidence": "獲利預估止跌才重看",
                     "source": "https://example.invalid/issuer-a"},
                    {"instrument": "乙", "priority_reason": "優先研究，獲利穩定且較同業折價",
                     "as_of": "2026-12-01", "metric": "預估本益比", "observation": "11 倍",
                     "basis": "同業", "comparison": "15 倍", "counterevidence": "獲利轉弱即重看",
                     "source": "https://example.invalid/issuer-b"},
                    {"instrument": "丙"}],
                "market": {"as_of": "2026-12-01", "direction": "先研究分散型產品，暫緩單一循環產業",
                           "basis": "合成 07 景氣指標回升", "contrary": "信用利差仍擴大",
                           "reversal": "利差收窄且訂單持續改善時再提高循環產業研究順序",
                           "source": "https://example.invalid/macro"},
                "menu04": {} if mismatch == "missing" else {
                    "binding": binding, "run_id": "fixture-run", "response": {"menu04_release_version":"04-隔離版",
                        "result":{"owner":{"client_id": work.client_id}, "run_id":"fixture-run", "trade_action":"NO_TRADE",
                        "approved_account_planning":{"evaluation_at":"2026-12-01"},
                        "work9_result":{"items":[{"asset_id":"TEST@TEST","new_external_funding_buy_amount":
                        {"status":"KNOWN","amount":"1200","currency":"TWD"}}]}}},
                    
                    "source": "isolated://04/fixture"}}
        res = work.run(work_dir=ROOT, load_runtime=lambda _: ROOT/"runtime/core/系統工程/Family",
                       fetch_drive=reject, public_search=reject, menu05_sources=verified,
                       payload={"menu05_action": "text", "text": selected["actions"][0]["message"],
                                "context": {"include_menu04": True, "listing": "TEST@TEST", "basis": "新增資金"}})
        answer = res["answer"]
        assert all(word in answer for word in ("甲：先觀察", "乙：優先研究", "丙 先觀察", "信用利差仍擴大",
                                                "利差收窄", "2026-12-01", "暫緩單一循環產業"))
        assert ("TWD 1200" in answer) == (mismatch is None)
        assert ("04-隔離版" in answer) == (mismatch is None)
    # Recreate the Work between clicks just as the chat host can do.
    original = run("05")
    selected = tap(tap(original, 0), 6)
    work = cls(5, latest_receipt=RECEIPT_HEADER + "\n" + key,
               github_login=dict(encoding="utf-8", sha="fixture", content=f"Key {key}\nStatus 登入\n"),
               files=SimpleNamespace(client_id="fam_" + "1"*32, ledger_id="isolated"))
    resumed = run({"menu05_action":"resume"})
    assert resumed == selected
    remaining = tap(resumed, 6)
    assert remaining["selected"] == ["跨地區分散"]
    cleared = tap(remaining, 21)
    assert not cleared["selected"] and len(cleared["items"]) == 20
    assert run("Menu")["status"] == "MENU05_EXIT"
    assert run({"menu05_action":"resume"})["status"] == "MENU05_EXPIRED"
    assert tap(selected, 20)["status"] == "MENU05_EXPIRED"
    print(member, "跨 Work 原輪讀回、精確取消、清空、退出、舊鍵失效通過")
    page = run("05")
    assert page["presentation"] == "pressable"
    messages = [item["message"] for group in page["groups"] for item in group["items"]]
    messages.extend(item["message"] for item in page["actions"])
    assert messages == [item["message"] for item in page["items"] + page["actions"]]
    assert len(set(messages)) == 22 and page["title"] == "🎇 尋找新標的物"
    assert not any(c.isdigit() for c in page["text"]) and "已選" not in page["text"]
    assert run("選 11、14")["status"] == "MENU05_OPENING"
    test_video = {"verified_original":True, "promotional":False, "topic":"市場環境", "title":"合成市況解說",
                  "publisher":"隔離發行者","url":"https://example.invalid/watch/market",
                  "reason":"說明信用利差擴大如何影響本輪的市況判讀。"}
    for offered, expected in [([test_video], True), ([], False), ([dict(test_video, verified_original=False)], False),
                              ([dict(test_video, url="https://example.invalid/results?q=test")], False)]:
        page = run({"menu05_action":"new_round"})
        selected = tap(page, 11)
        res = work.run(work_dir=ROOT, load_runtime=lambda _: ROOT/"runtime/core/系統工程/Family",
                       fetch_drive=reject, public_search=reject, menu05_sources=lambda *_: {"videos":offered},
                       payload=selected["actions"][0]["message"])
        assert (test_video["reason"] in res["answer"]) == expected
        assert ("延伸觀看" in res["answer"]) == expected
    print(member, "6/6 專業研究文字與 04 回件配對")
    print(member, "20/20 選項分流；複選、取消、清除、空送出、重送、續答、退出與文字備援通過")


if __name__ == "__main__":
    for household in ("Arthur", "Joseph", "MOU", "Lilian"):
        verify(household)
