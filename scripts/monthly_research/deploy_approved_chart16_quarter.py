"""Replace only Engineering chart 16 with the confirmed quarter/quarter version."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from scripts.monthly_research.publish_v70_family_snapshot import PROTECTED, NAMESPACE, digest, pull

FILE = "1KiRx_OLDUaYodgAB1ZChJiGDpZJhDclA"
HASH = "5a4642a0042f36ce4d3ec99621e542b2c3448cea5c4fb035e5a467005842c1c6"
IMAGE = "chart-16-quarter.png"
OLD = 'MSAFE月變化'
NEW = 'MSAFE季變化'
OLD_GUIDE = '最後兩張圖把 MSAFE 的月資料和五家機構的季資料放在同一條時間軸上，各自保留原本的觀察日期，不把季度資料拆成月資料。'
NEW_GUIDE = '第 15 張是 MSAFE 月線與五家機構季線；第 16 張的 MSAFE 和五家機構都使用季變化。'


def fetch():
    auth = {name: os.environ["FAMILY_DRIVE_" + name.upper()]
            for name in ("client_id", "client_secret", "refresh_token")}
    req = Request("https://oauth2.googleapis.com/token",
                  data=urlencode(dict(auth,grant_type="refresh_token")).encode())
    with urlopen(req, timeout=30) as response:
        token=json.load(response)["access_token"]
    req=Request("https://www.googleapis.com/drive/v3/files/"+FILE+"?alt=media",
                headers={"Authorization":"Bearer "+token})
    with urlopen(req,timeout=45) as response:
        data=response.read(2_000_001)
    if sha256(data).hexdigest()!=HASH or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Unexpected chart 16 bytes")
    return data


def refine(original):
    s=original.decode()
    fig=re.compile(r'<figure id="v70-chart-16"[^>]*>.*?</figure>',re.S)
    found=list(fig.finditer(s))
    if len(found)!=1 or s.count(OLD_GUIDE)!=1 or 'id="v70-chart-15"' not in s:
        raise ValueError("Unexpected live chart layout")
    text=found[0].group()
    if text.count(NAMESPACE+"/chart-16.png")!=2 or OLD not in text:
        raise ValueError("Existing chart 16 does not match reviewed layout")
    text=text.replace(OLD,NEW).replace(NAMESPACE+"/chart-16.png",NAMESPACE+"/"+IMAGE)
    revised=(s[:found[0].start()]+text+s[found[0].end():]).replace(OLD_GUIDE,NEW_GUIDE,1)
    return revised.replace('用本月減上月、本季減上季，找出趨勢可能轉折的位置。','比較前後兩期，找出趨勢可能轉折的位置。第 16 張的季微分按兩個季度觀察日的實際間隔換算為每季變化。',1).encode()


def stage(out):
    pull(PROTECTED,"index.html",denied=True)
    pull(PROTECTED,NAMESPACE+"/"+IMAGE,denied=True)
    orig=pull(PROTECTED,"index.html",protected=True)
    out.mkdir(parents=True)
    (out/IMAGE).write_bytes(fetch())
    (out/"index.html").write_bytes(refine(orig))
    for k,data in (("original",orig),("education",pull("","index.html")),
                   ("daily",pull(PROTECTED,"V70_macro_latest.json",protected=True))):
        (out/(k+".sha")).write_text(digest(data)+"\n")
    print("Chart 16 only: MSAFE and five banks quarterly; approved SPY basis retained.")


def verify(out):
    pull(PROTECTED,NAMESPACE+"/"+IMAGE,denied=True)
    if digest(pull(PROTECTED,NAMESPACE+"/"+IMAGE,protected=True))!=HASH:
        raise ValueError("New chart 16 readback differs")
    if pull(PROTECTED,"index.html",protected=True)!=(out/"index.html").read_bytes():
        raise ValueError("Protected page readback differs")
    if digest(pull("","index.html"))!=(out/"education.sha").read_text().strip():
        raise ValueError("Education changed")
    if digest(pull(PROTECTED,"V70_macro_latest.json",protected=True))!=(out/"daily.sha").read_text().strip():
        raise ValueError("Engineering daily feed changed")
    print("Quarterly chart 16 is live and protected; 01–15 and Education unchanged.")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=("stage","verify"))
    p.add_argument("out",type=Path)
    a=p.parse_args()
    {"stage":stage,"verify":verify}[a.mode](a.out)
