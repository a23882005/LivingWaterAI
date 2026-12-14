"""Build the private release ZIP using only the approved R5.5.1 entry sources."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from apply_entry import ORIGINAL, build

ROOT = Path(__file__).resolve().parent
RELEASE = "Family.Menu10.v1.0.0"
RUNTIME = Path("runtime/core/系統工程/Family")


def package(baseline, output):
    members = {"apply_entry.py": (ROOT / "apply_entry.py").read_bytes(),
               "menu10-life-stage-readback.md": (ROOT.parents[2] / "menu10-life-stage-readback.md").read_bytes()}
    members["verify_households.py"] = (ROOT / "verify_households.py").read_bytes()
    with TemporaryDirectory() as temporary:
        for name in ORIGINAL:
            build(baseline / name, Path(temporary))
            members["entries/" + name] = (Path(temporary) / name).read_bytes()
    for name in ["W7/family_menu.py", "W8/on_demand_mutations.py", "W8/official_mutations.py", "W8/on_demand_drive_io.py"]:
        path = RUNTIME / name
        members[str(path)] = (ROOT / path).read_bytes()
    hashes = {path: sha256(data).hexdigest() for path, data in sorted(members.items())}
    manifest = {"release": RELEASE, "menu": 10, "base_entries": ORIGINAL, "files": hashes}
    members["RELEASE.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    members["SHA256SUMS.txt"] = "".join(
        f"{sha256(data).hexdigest()}  {name}\n" for name, data in sorted(members.items())
    ).encode()
    with ZipFile(output, "w") as archive:
        for name, data in sorted(members.items()):
            info = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, data)
    return sha256(output.read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(package(args.baseline, args.output))
