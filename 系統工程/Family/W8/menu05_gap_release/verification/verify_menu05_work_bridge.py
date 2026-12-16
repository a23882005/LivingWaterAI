"""Short synthetic integration. No credentials, live Work, ledger or network."""
from copy import deepcopy
from pathlib import Path
from secrets import token_hex
from types import SimpleNamespace
import json
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import menu05_work_bridge as bridge
import on_demand_public as public


class Slot:
    use_menu05_bank = False
    household = "MOU"
    directory_id = "synthetic"
    conversation_binding = "thread-a"
    record = None
    receipt = None
    timeout = False
    delivered = False
    calls = 0

    def verified_slot(self, work, auth):
        return self

    def inventory(self, name):
        return [(self.directory_id, name, self.record[0])] if self.record else []

    def read(self, name):
        assert name == "MOU_Menu05.json"
        return deepcopy(self.record)

    def cas(self, name, expected, data):
        if expected != (self.record[:2] if self.record else None):
            raise FileExistsError
        fid, version = (expected[0], expected[1]+1) if expected else (token_hex(8), 0)
        self.record = (fid, version, json.loads(json.dumps(data)))
        if self.timeout:
            self.timeout = False
            raise TimeoutError

    def validate_field(self, rid, tid, key, text):
        assert rid == self.record[2]["round_id"] and text in ("台灣", "VT", "VT、VOO")
        return text

    def normalize(self, key, topics, ref):
        if self.use_menu05_bank:
            assert topics[0]["topic_id"] == "global_diversification"
            assert topics[0]["conditions"][0]["choice_ids"] == ["world_ex_us"]
            assert topics[1]["conditions"] == [{"key": "focus", "choice_ids": ["sector"]}]
            return dict(requests=[dict(intent="fill_gap", gap=dict(description="非美大盤",
                         market=topics[0]["conditions"][0]["market"]))])
        assert [t["topic_id"] for t in topics] == ["regions", "overlap"]
        gap = dict(description="廣泛非美大盤，降低重疊，不要單一產業",
                   **topics[0]["conditions"][0])
        return dict(requests=[dict(intent="fill_gap", gap=gap)])

    def store_outcome(self, key, rid, response):
        self.calls += 1
        self.response = response
        self.key = key, rid

    def outcome(self, key, rid):
        assert self.key == (key, rid)
        return dict(status=self.response["status"], complete=True, result_id="fixture-result")

    def question(self, job, step):
        return self.response["text"]

    def result_text(self, rid, result):
        return "合成回件"

    def deliver_once_and_read_back(self, binding):
        if self.delivered:
            return dict(binding, message_id="synthetic-message")

    def finish(self, name, expected, receipt):
        if expected != self.record[:2] or receipt["round_id"] != self.record[2]["round_id"]:
            raise FileExistsError
        self.receipt = receipt
        self.record = None

    def completed(self, rid):
        return self.receipt if self.receipt and self.receipt["round_id"] == rid else None


class Check(unittest.TestCase):
    def setUp(self):
        self.slot = Slot()
        self.work = SimpleNamespace(household="MOU", current_snapshot=self.fail)
        self.queries = []
        def fetch(op, query, limit):
            self.assertEqual(op, "research_facts")
            self.queries.append(query)
            return []
        self.handlers = public.public_handlers(
            self.work, SimpleNamespace(require_login=lambda: True),
            menu05_host=self.slot, trusted_public_fetcher=fetch)

    def tap(self, action, **extra):
        event = dict(action=action, action_id=token_hex(16), **extra)
        if action != "OPEN_OR_RESUME":
            for k in ("revision", "taxonomy_version", "round_id"):
                event[k] = self.view[k]
            if action in ("ANSWER", "SKIP", "SET_SELECTED", "NEXT", "INPUT", "DEFER", "OVERVIEW"):
                if "key" in self.view["current_question"]:
                    event.setdefault("key", self.view["current_question"]["key"])
                event["topic_id"] = self.view["current_question"]["topic_id"]
        self.event = event
        self.view = self.call(event)
        return self.view

    def call(self, event):
        return bridge.call_tool(self.handlers, event)["structuredContent"]

    def test_mou_entry_synthetic(self):
        sys.path.insert(0, str(ROOT / "entries"))
        sys.path.insert(0, str(ROOT.parent / "releases/menu01/v1.0.1"))
        from mou_menu_entry import MOUWork
        from family_conversation_lease import RECEIPT_HEADER
        key = "MOU20001208110000"
        work = MOUWork(5, latest_receipt=RECEIPT_HEADER + "\n" + key,
                       github_login=dict(encoding="utf-8", sha="fixture",
                                         content=f"Key {key}\nStatus 登入\n"),
                       files=SimpleNamespace(client_id="synthetic"))
        self.slot.use_menu05_bank = True
        work.menu05_host = self.slot
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder)
            (runtime / "W8").symlink_to(ROOT)
            def run(payload):
                return work.run(work_dir=runtime, load_runtime=lambda _: runtime,
                                fetch_drive=self.fail, payload=payload)
            self.view = run("05")
            self.handlers = {"research_candidates": run}
            self.tap("ANSWER", choice_id="world_ex_us")
            self.assertEqual((self.view["current_question"]["number"], self.slot.record[1]), (2, 1))
            self.assertEqual(run("05"), self.view)
            self.assertFalse((runtime / ".menu05").exists())

    def test_resume_and_twenty(self):
        self.tap("OPEN_OR_RESUME")
        self.slot.timeout = True
        self.tap("ANSWER", answer="yes")
        old = self.event
        self.assertEqual(self.call(old), self.view)
        self.tap("ANSWER", answer="no")
        self.tap("OPEN_OR_RESUME")
        self.assertEqual((self.view["revision"], self.view["current_question"]["number"]), (2, 3))
        self.assertEqual(self.call(old), self.view)
        for _ in range(18):
            self.tap("SKIP")
        self.assertEqual(self.view["selected"], [public.OPTIONS[0][1]])
        self.assertEqual(self.view["available_actions"][-1], "START")
        self.assertFalse(self.queries)
        from unittest.mock import patch
        with patch.object(self.slot, "inventory", return_value=[("other", "MOU_Menu05.json", "wrong")]):
            with self.assertRaises(ValueError):
                self.call(old)
        self.work.household = "Arthur"
        with self.assertRaises(ValueError):
            self.call(old)
        self.work.household = "MOU"
        self.slot.conversation_binding = "other"
        with self.assertRaises(ValueError):
            self.call(old)

    def test_direction_only(self):
        self.tap("OPEN_OR_RESUME")
        self.tap("REVIEW")
        self.assertNotIn("START", self.view["available_actions"])
        self.tap("RESELECT")
        for _ in range(19):
            self.tap("SKIP")
        self.tap("ANSWER", choice_id="yes")
        self.tap("START")
        self.tap("GET_RESULT")
        self.assertEqual(self.view["message"], public.DIRECTION)
        self.assertFalse(self.queries)

    def test_research_and_receipt(self):
        self.slot.taxonomy = dict(version="fixture-only", topics={
            "regions": dict(multiple=True, choices={
                "a": dict(label="測試 A", include=True),
                "ex_us": dict(label="全球不含美國", include=True, parameters={"market": "ex_us"})})})
        self.tap("OPEN_OR_RESUME")
        with self.assertRaises(ValueError):
            self.tap("SET_SELECTED", choice_id="not-approved", set_selected=True)
        self.tap("SET_SELECTED", choice_id="a", set_selected=True)
        self.tap("SET_SELECTED", choice_ids=["ex_us"], set_selected=True)
        self.tap("SET_SELECTED", choice_id="a", set_selected=False)
        cancel = self.event
        self.tap("OPEN_OR_RESUME")
        self.assertEqual(self.view["current_question"]["number"], 1)
        self.assertEqual(self.view["current_question"]["selected_ids"], ["ex_us"])
        self.assertEqual(self.call(cancel), self.view)
        self.assertEqual(self.view["revision"], 3)
        self.tap("NEXT")
        self.assertEqual(self.view["current_question"]["number"], 2)
        self.assertFalse(self.queries)
        for _ in range(7):
            self.tap("SKIP")
        self.tap("ANSWER", answer="yes")
        self.tap("REVIEW")
        self.assertIn("全球不含美國", self.view["selected"][0])
        self.tap("START")
        start = self.event
        self.assertEqual(self.call(start), self.view)
        self.run_job()
        self.assertEqual(self.queries[0]["market"], "ex_us")
        self.assertEqual(self.slot.response["context"]["topics"][1]["topic_id"], "overlap")
        self.assertEqual(self.view["status"], "READY")
        self.tap("GET_RESULT")
        self.assertIsNotNone(self.slot.record)
        saved = self.slot.record
        self.slot.delivered = True
        self.tap("GET_RESULT")
        self.assertEqual(self.view["status"], "CLEARED")
        self.assertIsNone(self.slot.record)
        self.tap("OPEN_OR_RESUME")
        new = self.slot.record
        self.assertEqual(self.call(start)["status"], "CLEARED")
        with self.assertRaises(FileExistsError):
            self.slot.finish("MOU_Menu05.json", saved[:2], self.slot.receipt)
        self.assertEqual(new, self.slot.record)
        self.assertEqual((self.slot.calls, len(self.queries)), (1, 1))

    def run_job(self):
        # Assemble the existing runtime dependencies in a temporary package.
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name in ("official_news.py", "VALU_product_identity.json"):
                shutil.copy(ROOT.parent / name, folder)
            (folder / "widget").symlink_to(ROOT / "widget")
            for name in ("menu05_gap_research.py", "menu05_work_bridge.py"):
                shutil.copy(ROOT / name, folder)
            from unittest.mock import patch
            with patch.object(public, "__file__", str(folder / "on_demand_public.py")), \
                 patch.object(public, "_STOCK", folder / "official_news.py"):
                self.tap("GET_RESULT")

    def test_bank_fields_and_research(self):
        self.slot.use_menu05_bank = True
        self.tap("OPEN_OR_RESUME")
        with self.assertRaises(ValueError):
            self.tap("ANSWER", key="market", choice_id="world_ex_us")
        self.tap("ANSWER", choice_id="world_ex_us")
        self.assertIn("全球不含美國", self.view["selected"][0])
        for _ in range(5):
            self.tap("SKIP")
        self.tap("SET_SELECTED", choice_id="issuer", set_selected=True)
        self.tap("SET_SELECTED", choice_id="sector", set_selected=True)
        self.tap("SET_SELECTED", choice_id="issuer", set_selected=False)
        cancel = self.event
        self.tap("OPEN_OR_RESUME")
        self.assertEqual(self.call(cancel), self.view)
        self.assertEqual(self.view["current_question"]["selected_ids"], ["sector"])
        self.tap("NEXT")
        self.tap("REVIEW")
        self.assertIn("產業集中", self.view["selected"][1])
        self.assertFalse(self.queries)
        self.tap("START")
        self.run_job()
        self.assertEqual(self.queries[0]["market"], "ex_us")
        self.assertEqual(self.slot.response["questions"][1]["topic"], "分散風險")
        self.assertEqual(self.view["status"], "READY")

    def test_bank_routes_and_minimum(self):
        self.slot.use_menu05_bank = True
        self.tap("OPEN_OR_RESUME")
        self.tap("SKIP")
        self.tap("ANSWER", choice_id="other")
        self.tap("OPEN_OR_RESUME")
        self.assertEqual(self.view["current_question"]["key"], "market_detail")
        self.tap("INPUT", text="台灣")
        self.tap("ANSWER", choice_id="tech")
        self.tap("ANSWER", choice_id="named")
        self.assertEqual(self.view["current_question"]["key"], "gap")
        self.tap("ANSWER", choice_id="bonds")
        self.tap("ANSWER", choice_id="same_index")
        self.tap("DEFER")
        for _ in range(5):
            self.tap("SKIP")
        self.tap("ANSWER", choice_id="us")
        self.assertEqual(self.view["current_question"]["key"], "products")
        self.tap("ANSWER", choice_id="both")
        for _ in range(6):
            self.tap("SKIP")
        self.tap("SET_SELECTED", choice_id="broad", set_selected=True)
        self.assertNotIn("NEXT", self.view["available_actions"])
        self.tap("SET_SELECTED", choice_id="growth", set_selected=True)
        self.tap("NEXT")
        self.tap("OVERVIEW")
        self.tap("ANSWER", choice_id="market")
        self.assertEqual(self.view["current_question"]["topic_id"], "market_environment")
        self.tap("REVIEW")
        self.assertIn("台灣", self.view["selected"][0])
        self.assertIn("先看全體差異", self.view["selected"][-1])
        self.assertFalse(self.queries)


if __name__ == "__main__":
    unittest.main()
