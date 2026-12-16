"""Drive one isolated original Work step for the widget integration test."""
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from verify_menu05_opening import ROOT, RECEIPT_HEADER

def main():
    member, folder = sys.argv[1:3]
    work_dir = Path(folder)
    key = member + "20001208110000"
    cls = getattr(importlib.import_module(member.lower() + "_menu_entry"), member + "Work")
    work = cls(5, latest_receipt=RECEIPT_HEADER + "\n" + key,
               github_login={"encoding":"utf-8", "sha":"fixture", "content":f"Key {key}\nStatus 登入\n"},
               files=SimpleNamespace(client_id="fam_" + "1" * 32, ledger_id="isolated"))
    def reject(*_):
        raise AssertionError("unexpected data access")
    def checked(_work, _round, topics):
        with (work_dir / "queries").open("a") as log:
            print(json.dumps(topics, ensure_ascii=False), file=log)
        return {"market":{"direction":"合成案例先研究分散型產品", "as_of":"2026-12-01",
                          "basis":"合成景氣回升", "source":"https://example.invalid/fixture",
                          "contrary":"合成利差擴大", "reversal":"合成利差收窄後再評估"}}
    out = work.run(work_dir=work_dir, load_runtime=lambda _: ROOT / "runtime/core/系統工程/Family",
                   fetch_drive=reject, public_search=reject, menu05_sources=checked,
                   payload=json.load(sys.stdin))
    print(json.dumps(out, ensure_ascii=False))

if __name__ == "__main__":
    main()
