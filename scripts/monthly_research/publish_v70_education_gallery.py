"""Put only 16 research PNGs and one TradingView widget on the Education edition."""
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
from scripts.monthly_research.spy_tradingview_widget import MINI_RANGE, MINI_SCRIPT_URL, SYMBOL, SYMBOL_URL

FILE = "1YFFQ8xc7nBCnQWXpZyHHH4YeUKP9K5S0"
HASH = "9d7fc224919a7782ae2725cb67645179d8f7bd099b22a9dcf0e89d369f642fa6"
ASSETS = "v70-education-charts-" + HASH[:12]
TITLES = TITLES[:-2] + ("MSAFE季線／五家機構季線", "MSAFE季變化／五家機構季變化")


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
    if page.count(MINI_SCRIPT_URL)!=1 or MINI_SCRIPT_URL not in page[lo:hi]:
        raise ValueError("Existing Education widget not in expected research section")
    research = ['<section id="v703-research-charts" class="max-w-6xl mx-auto px-3 py-6 mt-6 rounded-2xl border border-emerald-800 bg-slate-900/70" aria-labelledby="v70-edu-title">',
                '<h2 id="v70-edu-title" class="text-xl font-bold mb-4">總經教育版｜MSAFE 與五家機構 16 組研究圖</h2>',
                '<div id="v70-education-chart-set">']
    for i,(fn,title) in enumerate(zip(NAMES,TITLES),1):
        path=ASSETS+"/"+fn
        label="<br>".join(html.escape(t) for t in title.split("／"))
        research.append(f'<figure id="v70-edu-chart-{i:02d}" style="display:block;width:100%;margin:0 0 clamp(24px,6vw,60px)"><figcaption class="font-bold mb-3">{i:02d}｜{label}</figcaption><a href="{path}" target="_blank" rel="noopener noreferrer"><img src="{path}" alt="{html.escape(title)}" style="display:block;width:100%;height:auto" loading="lazy" decoding="async"></a></figure>')
    settings=json.dumps({"symbol":SYMBOL,"width":"100%","height":310,"locale":"zh_TW","dateRange":MINI_RANGE,"colorTheme":"dark","isTransparent":False,"autosize":True,"largeChartUrl":""},separators=(",",":"))
    research.append(f'''</div>
<div id="v70-spy-education-comparison" style="display:block;width:100%;margin:28px 0">
<h3 class="text-lg font-bold">SPY 走勢｜過去 12 個月</h3>
<div class="tradingview-widget-container" style="width:100%;height:342px">
<div class="tradingview-widget-container__widget" style="width:100%;height:310px"></div>
<div class="tradingview-widget-copyright"><a href="{SYMBOL_URL}" rel="noopener nofollow" target="_blank">SPY 走勢圖</a><span>&nbsp;by TradingView</span></div>
<script type="text/javascript" src="{MINI_SCRIPT_URL}" async>{settings}</script>
</div></div>
<div id="v70-edu-reading-guide" class="mt-8 space-y-3">
<h3 class="text-lg font-bold">這組圖怎麼讀</h3>
<p>MSAFE 月線與季線是歷史研究序列，歷史回建不等於當時發布的正式分數。五家機構線是各自公布目標所換算的隱含報酬，不是已實現報酬。第 15 張同用季線，第 16 張同用季變化；變化圖用微分概念觀察可能的轉折。</p>
<p>SPY 由 TradingView 獨立顯示，沿用實際交易日期，不平移、不疊到這 16 組圖上。各圖時間範圍與刻度不同，不宜直接拿高度比較。突發政策、戰爭或黑天鵝事件都可能讓走勢偏離，不能把這些圖當成確定預測。</p>
</div></section>''')
    next_page=page[:lo]+"\n".join(research)+page[hi:]
    if next_page.count(MINI_SCRIPT_URL)!=1 or next_page.count('id="v70-edu-chart-')!=16 or 'id="v70-family-spy-approved"' in next_page:
        raise ValueError("Mixed or incomplete Education projection")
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
    print("Staged 16 Education PNGs and one 12-month SPY widget. No Engineering pages or price files included.")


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
    print("Education 16/16 + one widget verified; protected Engineering unchanged.")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=("stage","verify"))
    p.add_argument("out",type=Path)
    a=p.parse_args()
    {"stage":stage,"verify":verify}[a.mode](a.out)
