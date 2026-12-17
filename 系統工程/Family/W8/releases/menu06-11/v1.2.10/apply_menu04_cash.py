"""Apply the cash-evidence reader to a verified, isolated Menu 04 .18 runtime."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

BASE_SHA256 = "7ef269f59f597d0947ef412991a8f1d4394d849ec3dded327842d0009069f5e7"
W8 = Path("系統工程/Family/W8")
REPLACEMENTS = {str(W8 / (name + ".py")) for name in
                ("menu04_account_approval", "on_demand_current_sources", "w1_portfolio_observations",
                 "native_asset_source", "member_settled_funding", "recommendation_report")}
REPLACEMENTS.update({
    "系統工程/Family/W5/dependency_lock.json",
    "系統工程/Family/W5/family_input.py",
    "系統工程/C-配置決策引擎＋Mentor整合/正式Runtime/contracts_c7/Family_LongTerm_V70Ceiling_v1.manifest.json",
})


def assemble(baseline_zip, destination):
    root = Path(__file__).resolve().parent
    baseline_zip, destination = map(Path, (baseline_zip, destination))
    if sha256(baseline_zip.read_bytes()).hexdigest() != BASE_SHA256:
        raise ValueError("WRONG_MENU04_18_BASELINE")
    release = json.loads((root / "RELEASE.json").read_text())
    if release.get("release") != "Family.Menu06-11.CashSettlement.v1.2.10":
        raise ValueError("WRONG_MENU04_CASH_COMPANION")
    manifest = release["menu04_cash_reader"]
    if manifest["baseline_sha256"] != BASE_SHA256 or set(manifest["files"]) != REPLACEMENTS:
        raise ValueError("WRONG_MENU04_CASH_OVERLAY")
    replacements = {name: (root / "runtime/menu04" / name, digest)
                    for name, digest in manifest["files"].items()}
    replacements[str(W8 / "cash_observation.py")] = (root / "runtime/core" / W8 / "cash_observation.py",
                                         release["overlay"]["cash_observation"])
    payload = {name: (path.read_bytes(), digest) for name, (path, digest) in replacements.items()}
    if any(sha256(body).hexdigest() != digest for body, digest in payload.values()):
        raise ValueError("BAD_MENU04_CASH_OVERLAY")
    destination.mkdir(parents=True, exist_ok=False)
    with ZipFile(baseline_zip) as original:
        original.extractall(destination)  # Pinned parent ZIP, verified before reading entries.
    for name, (body, _) in payload.items():
        (destination / name).write_bytes(body)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline_zip")
    parser.add_argument("destination")
    args = parser.parse_args()
    print(assemble(args.baseline_zip, args.destination))
