"""Fail closed before V70 publish; retry only recognized refresh failures."""
import argparse
import base64
import hashlib
import os
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from http.client import IncompleteRead, RemoteDisconnected
import errno
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

BANKS = ("高盛", "摩根大通", "摩根士丹利", "美國銀行", "瑞銀")
TITLE = ("MSAFE｜月線", "MSAFE｜月變化", "MSAFE｜季線", "MSAFE｜季變化",
         *(f"{b}｜{kind}" for b in BANKS for kind in ("季線", "季變化")),
         "MSAFE季線五家機構季線", "MSAFE季變化五家機構季變化")
ENGINE_LABEL = "SPY 三個月之後的實際收盤價"
QUARTER_PATCHES = {
    "chart-15-quarter.png": "041cf553e7f09155f6696f7db2f6aaeea7d9f5920c0120bab3b1df574a869536",
    "chart-16-quarter.png": "5a4642a0042f36ce4d3ec99621e542b2c3448cea5c4fb035e5a467005842c1c6",
}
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
        allowed = {f"chart-{n:02d}.png"}
        if mode == "engineering" and n in (15, 16):
            allowed.add(f"chart-{n:02d}-quarter.png")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/chart-[0-9]{2}(?:-quarter)?\.png", images[0]) or path.parts[0].startswith(".") or path.name not in allowed:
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

    return [card[1][0] for card in page.cards]


def section_span(page, section_id):
    lines = [0]
    for line in page.splitlines(keepends=True):
        lines.append(lines[-1] + len(line))
    matches, stack = [], []

    class Sections(HTMLParser):
        def absolute_position(self):
            row, column = self.getpos()
            return lines[row - 1] + column

        def handle_starttag(self, tag, attrs):
            if tag == "section":
                stack.append((dict(attrs).get("id"), self.absolute_position()))

        def handle_endtag(self, tag):
            if tag == "section" and stack:
                ident, pos = stack.pop()
                if ident == section_id:
                    matches.append((pos, page.index(">", self.absolute_position()) + 1))

    Sections().feed(page)
    if len(matches) != 1:
        raise ValueError(f"expected one complete section {section_id}")
    return matches[0]


def carry(candidate, live, mode):
    validate(live, mode)
    section = "v703-research-charts" if mode == "education" else "v70-family-spy-approved"
    lo, hi = section_span(live, section)
    a, b = section_span(candidate, "v703-research-charts")
    result = candidate[:a] + live[lo:hi] + candidate[b:]
    validate(result, mode)
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_live_gallery():
    base = (os.environ.get("SITE_BASE_URL") or "https://www.happihelp.com").rstrip("/")
    origin = urlsplit(base)
    if (origin.scheme != "https" or origin.hostname != "www.happihelp.com" or origin.port not in (443, None) or origin.username or origin.password
            or origin.query or origin.fragment or origin.path):
        raise ValueError("expected the canonical HTTPS site origin")
    user, password = os.environ["ENGINEERING_USER"], os.environ["ENGINEERING_PASSWORD"]
    if not user or not password:
        raise ValueError("dedicated Engineering credential not configured")
    auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
    opener = build_opener(NoRedirect())
    stamp = str(time.time_ns())

    def get(prefix, path, secret=False):
        headers = {"Authorization": auth} if secret else {}
        for attempt in range(3):
            try:
                request = Request(base + prefix + "/" + path + "?v=" + stamp, headers=headers)
                with opener.open(request, timeout=20) as r:
                    data = r.read(8_000_001)
                break
            except HTTPError as exc:
                if attempt == 2 or exc.code not in (502, 503, 504):
                    raise
            except (URLError, OSError, IncompleteRead) as exc:
                cause = getattr(exc, "reason", exc)
                if attempt == 2 or not (
                    isinstance(cause, (TimeoutError, ConnectionResetError, RemoteDisconnected, IncompleteRead))
                    or getattr(cause, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ETIMEDOUT)
                ):
                    raise
            print("Retry gallery transport", attempt + 2, flush=True)
            time.sleep(10 * (attempt + 1))
        if len(data) > 8_000_000:
            raise ValueError("approved gallery resource exceeds size limit")
        return data

    def expect_protected(path):
        try:
            get("/v70-engineering", path)
        except HTTPError as exc:
            if exc.code == 401:
                return
            raise
        raise ValueError("Engineering gallery or image publicly accessible")

    old = {}
    for mode in ("education", "engineering"):
        private = mode == "engineering"
        prefix = "/v70-engineering" if private else ""
        if private:
            expect_protected("index.html")
        old[mode] = get(prefix, "index.html", private).decode("utf-8")
        for name in validate(old[mode], mode):
            if private:
                expect_protected(name)
            data = get(prefix, name, private)
            digest = QUARTER_PATCHES.get(PurePosixPath(name).name)
            if digest and hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"{mode}: approved quarter patch checksum changed")
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(f"{mode}: non-PNG chart asset")
    return old


def carry_live(education, engineering):
    old = fetch_live_gallery()
    paths = {"education": education, "engineering": engineering}
    texts = {mode: carry(path.read_text(encoding="utf-8"), old[mode], mode)
             for mode, path in paths.items()}
    for mode, path in paths.items():
        path.write_text(texts[mode], encoding="utf-8")


TRANSIENT = re.compile(
    r"(?im)\b(?:TimeoutError|ReadTimeout|ConnectTimeout|ConnectionResetError|RemoteDisconnected|"
    r"HTTP(?: status)?\s*(?:429|502|503|504)|(?:429|502|503|504) (?:Client|Server) Error)\b|"
    r"^\s*m(?:18|19|20):[^\r\n]*(?:總經觀測日已過期|monthly observation expired)"
)
HLW_RELEASE_PENDING = re.compile(
    r"(?m)^ValueError: (?:V703_HLW_RELEASE_PENDING:|"
    r"V703_REFRESH_QA_BLOCKED: m06_rstar: quarterly data over 150 days)"
)


def refresh(run=subprocess.run, wait=time.sleep):
    for attempt in range(1, 4):
        result = run([sys.executable, "scripts/refresh_v703_predeploy.py"],
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(result.stdout, end="", flush=True)
        if result.returncode == 0:
            return
        hlw_pending = HLW_RELEASE_PENDING.search(result.stdout)
        if attempt == 3 or not (hlw_pending or TRANSIENT.search(result.stdout)):
            raise SystemExit("V703_PREDEPLOY_SOURCE_REFRESH: no validated new batch; do not publish")
        delay = attempt * (120 if hlw_pending else 20)
        reason = "Waiting for a verified NY Fed HLW workbook" if hlw_pending else "Transient source refresh failure"
        print(f"{reason}; retry {attempt + 1}/3 in {delay}s", flush=True)
        wait(delay)


if __name__ == "__main__":
    p = argparse.ArgumentParser(epilog=POLICY)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("refresh")
    for command in ("charts", "carry-live"):
        both = sub.add_parser(command)
        both.add_argument("education", type=Path)
        both.add_argument("engineering", type=Path)
    a = p.parse_args()
    if a.command == "refresh":
        refresh()
    elif a.command == "carry-live":
        carry_live(a.education, a.engineering)
    else:
        validate(a.education.read_text(encoding="utf-8"), "education")
        validate(a.engineering.read_text(encoding="utf-8"), "engineering")
        print("V70_DUAL_GALLERY_CONTRACT_PASS (structure and labels; still require image/browser checks)")
