"""Gate, build and install the same 16-chart section in both V70 editions."""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "data/v70_sixteen_release_rights.json"
BENCHMARK_POLICY = ROOT / "data/sp500_public_display_license.json"
REQUIRED_SCOPE = {"education-public", "engineering", "sp500-historical-index-points",
                  "msafe-derived-static-charts"}
NAMES = tuple(f"chart-{i:02d}.png" for i in range(1,17))
INPUTS = ("monthly.csv", "quarterly.csv", "closes.csv", "provenance.json")
GUIDE = Path(__file__).with_name("v70_sixteen_reading_guide.md")


def rights(now, policy=None, benchmark=None):
    p = json.loads((policy or POLICY).read_text(encoding="utf-8"))
    old = json.loads((benchmark or BENCHMARK_POLICY).read_text(encoding="utf-8"))
    if p.get("status") != "AUTHORIZED" or old.get("status") != "AUTHORIZED":
        return None
    if not all(p.get(k) for k in ("sp500_evidence", "msafe_derived_evidence", "valid_through", "source_hosts")):
        raise ValueError("Authorized policy lacks evidence, expiry or a source allowlist")
    if not old.get("license_id") or not old.get("license_evidence_url"):
        raise ValueError("Missing written benchmark license")
    if not REQUIRED_SCOPE.issubset(p.get("scope", [])):
        raise ValueError("Missing display scope")
    if date.fromisoformat(p["valid_through"]) < now or (
        old.get("valid_through") and date.fromisoformat(old["valid_through"]) < now
    ):
        raise ValueError("Public display license expired")
    return p


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_input(url, hosts, token):
    u = urlsplit(url)
    if u.scheme != "https" or u.hostname not in hosts or u.username or u.password or u.port not in (None,443) or u.fragment:
        raise ValueError("Wrong licensed input origin")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=30) as response:
            raw = response.read(20_000_001)
    except OSError:
        raise ValueError("Private licensed input could not be fetched") from None
    if len(raw)>20_000_000:
        raise ValueError("Input too large")
    return raw


def unpack_checked(raw, out, as_of, policy):
    with ZipFile(io.BytesIO(raw)) as z:
        infos = z.infolist()
        if sorted(i.filename for i in infos) != sorted(INPUTS) or sum(i.file_size for i in infos)>35_000_000:
            raise ValueError("Unexpected licensed bundle contents")
        meta = json.loads(z.read("provenance.json"))
        source_date=date.fromisoformat(meta["as_of"])
        if meta.get("schema") != "v70-sixteen-approved-input-v1" or not as_of-timedelta(days=40)<=source_date<=as_of:
            raise ValueError("Invalid or stale input provenance")
        if meta.get("sp500_evidence") != policy["sp500_evidence"] or meta.get("msafe_derived_evidence") != policy["msafe_derived_evidence"]:
            raise ValueError("Inputs not covered by the approved display evidence")
        if meta.get("series") != "S&P 500 price index close" or meta.get("frequency") != {"MSAFE":"monthly", "banks":"quarterly"}:
            raise ValueError("Wrong series type or frequency")
        for n in INPUTS[:3]:
            raw_file=z.read(n)
            if hashlib.sha256(raw_file).hexdigest()!=meta["sha256"][n]:
                raise ValueError(f"Licensed input hash mismatch: {n}")
            (out/n).write_bytes(raw_file)
        return source_date


def prepare(out, font, now):
    policy = rights(now)
    if policy is None:
        print("V70 chart16: HOLD, public display permission not recorded; keep current site")
        return False
    url=os.environ.get("V70_SIXTEEN_PRIVATE_INPUT_URL")
    if not url:
        raise ValueError("Missing private licensed input source")
    raw=read_input(url,policy["source_hosts"],os.environ.get("V70_SIXTEEN_PRIVATE_INPUT_TOKEN"))
    with TemporaryDirectory() as tmp:
        temp=Path(tmp)
        source_date=unpack_checked(raw,temp,now,policy)
        subprocess.run([sys.executable,"-m","scripts.monthly_research.render_v70_sixteen",
                        "--monthly",str(temp/"monthly.csv"),"--quarterly",str(temp/"quarterly.csv"),
                        "--closes",str(temp/"closes.csv"),"--font",str(font),"--as-of",source_date.isoformat(),
                        "--out",str(out)],check=True)
    checked_charts(out)
    return True


def checked_charts(root):
    payload=json.loads((root/"manifest.json").read_text(encoding="utf-8"))["charts"]
    if [c["name"] for c in payload] != list(NAMES):
        raise ValueError("Expected exactly 16 charts in numerical order")
    for c in payload:
        raw=(root/c["name"]).read_bytes()
        if raw[:8]!=b"\x89PNG\r\n\x1a\n" or hashlib.sha256(raw).hexdigest()!=c["sha256"]:
            raise ValueError(f"Chart hash or format mismatch: {c['name']}")
    return payload


def selected(root=None, now=None):
    root=root or os.environ.get("V70_SIXTEEN_DIR")
    if not root:
        return None
    if not rights(now or date.today()):
        raise ValueError("Refusing to install unlicensed V70 chart assets")
    p=Path(root)
    return (p,checked_charts(p))


def copy_into(dest, bundle):
    root, charts = bundle
    for c in charts:
        shutil.copyfile(root/c["name"], Path(dest)/c["name"])


def gallery(charts):
    assert len(charts)==16
    blocks=['<div id="v70-sixteen-gallery" style="display:block;width:100%">']
    for index,c in enumerate(charts,1):
        title=html.escape(c["title"])
        lines=title.split("／") if index in (15,16) else [title]
        heading="<br>".join(lines)
        path="v70-research-charts/"+c["name"]
        blocks.append(f'<figure id="v70-chart-{index:02d}" style="display:block;width:100%;margin:0 0 clamp(24px,6vw,64px);border-bottom:1px solid #334155;padding-bottom:18px"><figcaption style="margin-bottom:12px;font-weight:700">{index:02d}｜{heading}</figcaption><a class="v70-zoom-chart" href="{path}" target="_blank" rel="noopener noreferrer"><img src="{path}" alt="{title}，S&amp;P 500 三個月之後的實際收盤點數" style="display:block;width:100%;height:auto" loading="lazy" decoding="async"></a></figure>')
    return "".join(blocks)+"</div>"


def reading_guide():
    title,*paras=GUIDE.read_text(encoding="utf-8").strip().split("\n\n")
    body=[]
    for para in paras:
        text=html.escape(para)
        text=re.sub(r"\*\*(.+?)\*\*",r"<strong>\1</strong>",text)
        body.append(f'<p class="mb-3">{text}</p>')
    return '<div id="v70-sixteen-reading-guide" class="mt-8 space-y-4 text-sm leading-7"><h3 class="text-lg font-bold">'+html.escape(title.removeprefix("# "))+'</h3>'+''.join(body)+'</div>'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("prepare","enabled"))
    parser.add_argument("--out",type=Path,default=Path("build/v70-sixteen"))
    parser.add_argument("--font",type=Path,default=Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"))
    args=parser.parse_args()
    if args.mode=="enabled":
        print(str(bool(rights(date.today()))).lower())
    elif prepare(args.out,args.font,date.today()):
        env=os.environ.get("GITHUB_ENV")
        if env:
            with open(env,"a",encoding="utf-8") as f:f.write(f"V70_SIXTEEN_DIR={args.out.resolve()}\n")
        print("V70 chart16: prepared, tested and ready for both editions")


if __name__=="__main__":
    main()
