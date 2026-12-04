"""Fail closed before V70 publish; retry only recognized refresh failures."""
import argparse
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time

BANKS = ("高盛", "摩根大通", "摩根士丹利", "美國銀行", "瑞銀")
TITLE = ("MSAFE｜月線", "MSAFE｜月變化", "MSAFE｜季線", "MSAFE｜季變化",
         *(f"{b}｜{kind}" for b in BANKS for kind in ("季線", "季變化")),
         "MSAFE季線五家機構季線", "MSAFE季變化五家機構季變化")
ENGINE_LABEL = "SPY 三個月之後的實際收盤價"
POLICY = "scripts/monthly_research/V70_OPERATIONS.md"


class Gallery(HTMLParser):
    def __init__(self, mode):
        super().__init__()
        self.prefix = "v70-edu-chart-" if mode == "education" else "v70-chart-"
        self.section_id = "v703-research-charts" if mode == "education" else "v70-family-spy-approved"
        self.section_depth = 0
        self.sections = 0
        self.cards = []
        self.card = None
        self.caption = False
        self.section_text = []
        self.media = []
        self.ids = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        ident = a.get("id", "")
        self.ids.append(ident)
        if tag == "section" and (self.section_depth or ident == self.section_id):
            if ident == self.section_id:
                self.sections += 1
            self.section_depth += 1
        if not self.section_depth:
            return
        if tag in {"iframe", "script", "object", "embed", "video"}:
            self.media.append(tag)
        if tag == "figure":
            if self.card is not None:
                raise ValueError("nested chart figure")
            self.card = [ident, [], [], [], False]
            self.cards.append(self.card)
        if self.card is not None:
            if tag == "img":
                self.card[1].append(a.get("src", ""))
                self.card[2].append(a.get("alt", ""))
            elif tag == "a":
                self.card[3].append(a.get("href", ""))
            elif tag == "figcaption":
                self.caption = True
            elif tag == "br" and self.caption:
                self.card[4] = True

    def handle_endtag(self, tag):
        if self.section_depth:
            if tag == "section":
                self.section_depth -= 1
            elif tag == "figcaption":
                self.caption = False
            elif tag == "figure":
                self.card = None

    def handle_data(self, data):
        if self.section_depth:
            self.section_text.append(data)
        if self.caption and self.card is not None:
            # captions are collected separately below
            self.captions[-1] += data


class Page(Gallery):
    def __init__(self, mode):
        super().__init__(mode)
        self.captions = []

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.section_depth and self.card is not None and tag == "figcaption":
            self.captions.append("")


def validate(html, mode):
    page = Page(mode)
    page.feed(html)
    page.close()
    if page.sections != 1 or page.section_depth or len(page.cards) != 16 or len(page.captions) != 16:
        raise ValueError(f"{mode}: expected one approved gallery with exactly 16 figures")
    if page.media:
        raise ValueError(f"{mode}: embeds are not the approved 16 standalone figures")
    namespace = set()
    for n, (card, caption, title) in enumerate(zip(page.cards, page.captions, TITLE), 1):
        ident, images, alts, links, split = card
        if ident != f"{page.prefix}{n:02d}" or page.ids.count(ident) != 1 or len(images) != 1 or links != images:
            raise ValueError(f"{mode}: chart {n:02d} missing, duplicated or not linked to the full image")
        path = PurePosixPath(images[0])
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/chart-[0-9]{2}\.png", images[0]) or path.parts[0].startswith(".") or path.name != f"chart-{n:02d}.png":
            raise ValueError(f"{mode}: unsafe or incorrect asset path for chart {n:02d}")
        namespace.add(path.parts[0])
        normalized = re.sub(r"\s+", "", caption).removeprefix(f"{n:02d}｜").replace("／", "")
        if normalized != title or (n >= 15 and not split):
            raise ValueError(f"{mode}: chart {n:02d} caption/frequency wrong")
        if mode == "engineering" and (len(alts) != 1 or ENGINE_LABEL not in alts[0]):
            raise ValueError(f"{mode}: chart {n:02d} lacks the exact forward-close label")
        if mode == "education" and re.search(r"\b(?:SPY|DEMO|TradingView)\b|實際收盤價|隱含報酬", " ".join(alts), re.I):
            raise ValueError("education: stale benchmark or intermediate caption")
    if len(namespace) != 1:
        raise ValueError(f"{mode}: mixed gallery release assets")
    whole = " ".join(page.section_text)
    if mode == "education":
        if re.search(r"\b(?:SPY|DEMO|TradingView)\b|實際收盤價|隱含報酬", whole, re.I) or "v70-family-spy-approved" in page.ids or "v70-sixteen-reading-guide" in page.ids:
            raise ValueError("education: benchmark, private gallery or old guide is present")
    elif page.ids.count("v70-sixteen-reading-guide") != 1 or not all(w in whole for w in ("微分", "三個月之後", "實際收盤價", "政策", "戰爭", "黑天鵝")):
        raise ValueError("engineering: missing single reading guide or required explanation")


TRANSIENT = re.compile(
    r"(?im)\b(?:TimeoutError|ReadTimeout|ConnectTimeout|ConnectionResetError|RemoteDisconnected|"
    r"HTTP(?: status)?\s*(?:429|502|503|504)|(?:429|502|503|504) (?:Client|Server) Error)\b|"
    r"^\s*m(?:18|19|20):[^\r\n]*(?:總經觀測日已過期|monthly observation expired)"
)


def refresh(run=subprocess.run, wait=time.sleep):
    for attempt in range(1, 4):
        result = run([sys.executable, "scripts/refresh_v703_predeploy.py"],
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(result.stdout, end="", flush=True)
        if result.returncode == 0:
            return
        if attempt == 3 or not TRANSIENT.search(result.stdout):
            raise SystemExit("V703_PREDEPLOY_SOURCE_REFRESH: no validated new batch; do not publish")
        delay = attempt * 20
        print(f"Transient source refresh failure; retry {attempt + 1}/3 in {delay}s", flush=True)
        wait(delay)


if __name__ == "__main__":
    p = argparse.ArgumentParser(epilog=POLICY)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("refresh")
    both = sub.add_parser("charts")
    both.add_argument("education", type=Path)
    both.add_argument("engineering", type=Path)
    a = p.parse_args()
    if a.command == "refresh":
        refresh()
    else:
        validate(a.education.read_text(encoding="utf-8"), "education")
        validate(a.engineering.read_text(encoding="utf-8"), "engineering")
        print("V70_DUAL_GALLERY_CONTRACT_PASS (structure and labels; still require image/browser checks)")
