"""Stage and verify the exact owner-reviewed 16 PNGs; no market feeds or raw data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from io import BytesIO
from zipfile import ZipFile

from scripts.monthly_research.deploy_quarterly_overlay import pull
from scripts.monthly_research.v70_sixteen_publication import NAMES, gallery, reading_guide

DRIVE_FILE = "1NidHsuUz1O9IEild68mQ9X-ld_3gEk9y"
ZIP_HASH = "02a8a872b1ded8c7d8f4bda93ac553c8dca02f5797370cf5eecb45794e6eb0ba"
NAMESPACE = "v70-family-spy-16-" + ZIP_HASH[:12]
PROTECTED = "/v70-engineering"
TITLES = ("MSAFE｜月線", "MSAFE｜月變化", "MSAFE｜季線", "MSAFE｜季變化",
          "高盛｜季線", "高盛｜季變化", "摩根大通｜季線", "摩根大通｜季變化",
          "摩根士丹利｜季線", "摩根士丹利｜季變化", "美國銀行｜季線", "美國銀行｜季變化",
          "瑞銀｜季線", "瑞銀｜季變化", "MSAFE月線／五家機構季線", "MSAFE月變化／五家機構季變化")


def digest(data):
    return sha256(data).hexdigest()


def fetch_snapshot():
    user = {k: os.environ["FAMILY_DRIVE_" + k.upper()]
            for k in ("client_id", "client_secret", "refresh_token")}
    token_req = Request("https://oauth2.googleapis.com/token",
                        data=urlencode(dict(user, grant_type="refresh_token")).encode())
    with urlopen(token_req, timeout=35) as response:
        bearer = json.load(response)["access_token"]
    req = Request("https://www.googleapis.com/drive/v3/files/" + DRIVE_FILE + "?alt=media",
                  headers={"Authorization": "Bearer " + bearer})
    with urlopen(req, timeout=45) as response:
        data = response.read(5_000_001)
    if digest(data) != ZIP_HASH:
        raise ValueError("The private review archive does not match the approved snapshot")
    return data


def stage(out):
    data = fetch_snapshot()
    with ThreadPoolExecutor() as pool:
        futures = [pool.submit(pull, root, f, **kwargs) for root, f, kwargs in (
            ("", "index.html", {}), (PROTECTED, "index.html", {"protected":True}),
            (PROTECTED, "V70_macro_latest.json", {"protected":True}),
            (PROTECTED, NAMESPACE + "/chart-01.png", {"denied":True}),
            (PROTECTED, "index.html", {"denied":True}))]
        edu, current, daily, _, _ = [f.result() for f in futures]
    original = current.decode("utf-8")
    anchor = '<section id="v703-research-charts"'
    if original.count(anchor) != 1 or 'id="v70-family-spy-approved"' in original or 'id="v70-sixteen-gallery"' in original:
        raise ValueError("Unexpected current Engineering layout; did not stage")
    dest = out / NAMESPACE
    dest.mkdir(parents=True, exist_ok=False)
    with ZipFile(BytesIO(data)) as archive:
        for name in NAMES:
            info = archive.getinfo(name)
            if not 1000 < info.file_size <= 2_000_000:
                raise ValueError("Unexpected chart size")
            png = archive.read(info)
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Unexpected chart format")
            (dest / name).write_bytes(png)
    pictures = gallery([{"name":name, "title":title} for name,title in zip(NAMES,TITLES)])
    content = ('<section id="v70-family-spy-approved" style="margin:20px 0">'
               '<h2>家人工程版｜SPY 三個月後實際收盤價</h2>' +
               pictures.replace("v70-research-charts/", NAMESPACE+"/") + reading_guide() + "</section>")
    patch = original.replace(anchor, content + anchor, 1).encode("utf-8")
    (out/"index.html").write_bytes(patch)
    for name, payload in (("original",current), ("education",edu), ("daily",daily)):
        (out/(name+".sha")).write_text(digest(payload)+"\n")
    print("16 approved PNGs staged; Engineer-only; Education and daily feed excluded.")


def verify(out):
    def check_png(name):
        target = NAMESPACE + "/" + name
        pull(PROTECTED, target, denied=True)
        if pull(PROTECTED,target,protected=True) != (out/target).read_bytes():
            raise ValueError(f"Readback mismatch for {name}")
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(check_png, NAMES))
    if pull(PROTECTED, "index.html", protected=True) != (out/"index.html").read_bytes():
        raise ValueError("Engineering page did not match")
    pull(PROTECTED, "index.html", denied=True)
    if digest(pull("", "index.html")) != (out/"education.sha").read_text().strip():
        raise ValueError("Education changed during this publication")
    if digest(pull(PROTECTED, "V70_macro_latest.json", protected=True)) != (out/"daily.sha").read_text().strip():
        raise ValueError("Daily data changed during this publication")
    print("Engineering verified: 16 PNGs protected and byte-identical; Education unchanged.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=("stage","verify"))
    cli.add_argument("out", type=Path)
    arg = cli.parse_args()
    {"stage":stage,"verify":verify}[arg.mode](arg.out)
