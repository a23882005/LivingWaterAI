"""Publish the 16 approved original-method Education charts without a benchmark overlay."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import html
from io import BytesIO
import json
import os
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zipfile import ZipFile
from scripts.monthly_research.hide_old_engineering_charts import section_span
from scripts.monthly_research.publish_v70_family_snapshot import PROTECTED, TITLES, NAMES, digest, pull

FILE = "1C2dxTi-LbMLq2XbKZ1l-3-E44N022RD5"
HASH = "71e8ae01fded91f6c6e7dfdfae48119004b5d4021eb8d36c91ac327517c3b5ab"
ASSETS = "v70-education-charts-" + HASH[:12]
TITLES = (
    "MSAFE｜月線",
    "MSAFE｜月變化",
    "MSAFE｜季線",
    "MSAFE｜季變化",
    "高盛｜季線",
    "高盛｜季變化",
    "摩根大通｜季線",
    "摩根大通｜季變化",
    "摩根士丹利｜季線",
    "摩根士丹利｜季變化",
    "美國銀行｜季線",
    "美國銀行｜季變化",
    "瑞銀｜季線",
    "瑞銀｜季變化",
    "MSAFE季線／五家機構季線",
    "MSAFE季變化／五家機構季變化",
)


def fetch():
    auth = {k:os.environ["FAMILY_DRIVE_"+k.upper()] for k in ("client_id","client_secret","refresh_token")}
    req = Request("https://oauth2.googleapis.com/token", data=urlencode(dict(auth,grant_type="refresh_token")).encode())
    with urlopen(req,timeout=30) as r:
        token=json.load(r)["access_token"]
    req=Request("https://www.googleapis.com/drive/v3/files/"+FILE+"?alt=media",headers={"Authorization":"Bearer "+token})
    with urlopen(req,timeout=45) as r:
        archive=r.read(8_000_001)
    if digest(archive)!=HASH:
        raise ValueError("Mismatched educational gallery archive")
    return archive


def replace(page):
    lo,hi=section_span(page,"v703-research-charts")
    research = ['<section id="v703-research-charts" class="max-w-6xl mx-auto px-3 py-6 mt-6 rounded-2xl border border-emerald-800 bg-slate-900/70" aria-labelledby="v70-edu-title">',
                '<h2 id="v70-edu-title" class="text-xl font-bold mb-4">總經教育版｜MSAFE 與五家機構 16 組研究圖</h2>',
                '<div id="v70-education-chart-set">']
    for i,(fn,title) in enumerate(zip(NAMES,TITLES),1):
        path=ASSETS+"/"+fn
        label="<br>".join(html.escape(t) for t in title.split("／"))
        research.append(f'<figure id="v70-edu-chart-{i:02d}" style="display:block;width:100%;margin:0 0 clamp(24px,6vw,60px)"><figcaption class="font-bold mb-3">{i:02d}｜{label}</figcaption><a href="{path}" target="_blank" rel="noopener noreferrer"><img src="{path}" alt="{html.escape(title)}" style="display:block;width:100%;height:auto" loading="lazy" decoding="async"></a></figure>')
    research.append('</div></section>')
    block="\n".join(research)
    if block.count('id="v70-edu-chart-')!=16 or any(x in block for x in ("TradingView", "SPY", "DEMO", "隱含報酬")):
        raise ValueError("Mixed or incomplete Education projection")
    next_page=page[:lo]+block+page[hi:]
    if 'id="v70-family-spy-approved"' in next_page or next_page.count('id="v70-edu-chart-') != 16:
        raise ValueError("Unexpected duplicate or protected content")
    return next_page


def stage(out):
    home=pull("","index.html")
    engine=pull(PROTECTED,"index.html",protected=True)
    feed=pull("","V70_macro_latest.json")
    if "v70-family-spy-approved" not in engine.decode() or "chart-15-quarter.png" not in engine.decode() or "chart-16-quarter.png" not in engine.decode():
        raise ValueError("Protected engineering publication does not match the verified edition")
    dest=out/ASSETS
    dest.mkdir(parents=True,exist_ok=False)
    with ZipFile(BytesIO(fetch())) as z:
        if sorted(z.namelist())!=sorted(NAMES):
            raise ValueError("Education archive must have 16 PNGs and no data files")
        for n in NAMES:
            if not 1000<z.getinfo(n).file_size<2_000_000:
                raise ValueError("Invalid educational PNG size")
            b=z.read(n)
            if not b.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Invalid PNG data")
            (dest/n).write_bytes(b)
    (out/"index.html").write_text(replace(home.decode()),encoding="utf-8")
    for k,v in (("original",home),("engineering",engine),("daily",feed)):
        (out/(k+".sha")).write_text(digest(v)+"\n")
    print("Staged 16 Education-only PNGs. No widgets, price files, or Engineering pages.")


def verify(out):
    def check(n):
        path=ASSETS+"/"+n
        if pull("",path)!=(out/path).read_bytes():
            raise ValueError("Education PNG readback mismatch")
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(check,NAMES))
    if pull("","index.html")!=(out/"index.html").read_bytes() or pull("","")!=(out/"index.html").read_bytes():
        raise ValueError("Education homepage readback mismatch")
    pull(PROTECTED,"index.html",denied=True)
    if digest(pull(PROTECTED,"index.html",protected=True))!=(out/"engineering.sha").read_text().strip():
        raise ValueError("Engineering changed")
    if digest(pull("","V70_macro_latest.json"))!=(out/"daily.sha").read_text().strip():
        raise ValueError("Daily feed changed")
    print("Education 16/16 verified; protected Engineering and the daily feed are unchanged.")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=("stage","verify"))
    p.add_argument("out",type=Path)
    a=p.parse_args()
    {"stage":stage,"verify":verify}[a.mode](a.out)
