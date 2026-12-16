import importlib.util, tempfile, pathlib, unittest
from types import SimpleNamespace
spec=importlib.util.spec_from_file_location("live05",pathlib.Path(__file__).parent.parent / "on_demand_public.py")
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
def no_query(*args, **kwargs):
    raise AssertionError("opening, retry and selection must not start research")
class Preserve(unittest.TestCase):
    def test_android_retry_keeps_round_durable(self):
        for member in ("MOU","Arthur","Joseph","Lilian"):
            with self.subTest(member=member), tempfile.TemporaryDirectory() as temp:
                folder=pathlib.Path(temp)
                def run(payload):
                    work=SimpleNamespace(menu05_session_key=member)
                    return m._resume_opening(work,payload,no_query,no_query,folder)
                page=run({})
                clicked=run({"menu05_action":"text","text":page["groups"][0]["items"][0]["message"]})
                self.assertEqual(clicked["selected"],["跨地區分散"])
                retry=run({"menu05_action":"text","text":"05"})
                self.assertEqual((retry["round"],retry["revision"],retry["selected"]),(page["round"],1,["跨地區分散"]))
                retry=run({"menu05_action":"open"})
                self.assertEqual((retry["round"],retry["revision"],retry["selected"]),(page["round"],1,["跨地區分散"]))
    def test_confirmed_reset_and_exit_still_allow_new_round(self):
        w=SimpleNamespace()
        def run(payload): return m._opening(w,payload,no_query,no_query)
        first=run({})
        second=run({"menu05_action":"new_round"})
        self.assertNotEqual(first["round"],second["round"])
        run({"menu05_action":"text","text":"Menu"})
        self.assertNotEqual(run({})["round"],second["round"])
    def test_completed_round_allows_next_round(self):
        w=SimpleNamespace()
        page=m._opening(w,{},no_query,no_query)
        w._menu05_round["submitted"]={"status":"MENU05_RESEARCH_REQUEST"}
        self.assertNotEqual(m._opening(w,{},no_query,no_query)["round"],page["round"])
if __name__=="__main__": unittest.main(verbosity=2)
