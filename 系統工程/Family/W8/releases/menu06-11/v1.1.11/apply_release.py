"""Verify and apply the release to the two original menu runtimes only."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

R55_SHA256 = "f24b395b1022ade2562802abca1085c6b52e64bfc21498307b71c9205bd65184"
FAMILY = Path("系統工程/Family")
OVERLAY = Path("runtime/core") / FAMILY / "W8"


def prepare(base_zip, release, destination):
    base_zip, release, destination = map(Path, (base_zip, release, destination))
    if sha256(base_zip.read_bytes()).hexdigest() != R55_SHA256:
        raise ValueError("WRONG_R55_BASELINE")
    manifest = json.loads((release / "RELEASE.json").read_text())
    if manifest["release"] != "Family.Menu06-11.CashSettlement.v1.1.11" or manifest["menus"] != [6, 11]:
        raise ValueError("WRONG_MENU06_11_RELEASE")
    copies = []
    for name, digest in manifest["overlay"].items():
        if not name.isidentifier() or name.startswith("_"):
            raise ValueError("INVALID_OVERLAY_FILE")
        data = (release / OVERLAY / (name + ".py")).read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError("BAD_OVERLAY_FILE")
        copies.append((name, data))
    destination.mkdir(parents=True, exist_ok=False)
    with ZipFile(base_zip) as original:
        original.extractall(destination)  # pinned, byte-verified original
    for route in ("core", "record"):
        base = destination / "runtime" / route / FAMILY / "W8"
        for name, data in copies:
            (base / (name + ".py")).write_bytes(data)
    # The original Work writes through the archive-root bridge.
    (destination / "approved_drive_io.py").write_bytes(dict(copies)["on_demand_drive_io"])
    return {6: destination / "runtime/core" / FAMILY,
            11: destination / "runtime/record" / FAMILY}


if __name__ == "__main__":
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("baseline_zip")
    command.add_argument("destination")
    args = command.parse_args()
    print(prepare(args.baseline_zip, Path(__file__).resolve().parent, args.destination))
