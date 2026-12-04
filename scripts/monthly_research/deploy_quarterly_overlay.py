"""Update only the research section of the two already-live V70 pages."""
import argparse
import base64
import hashlib
import os
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scripts.build_daily_v703_site import (
    QUARTERLY_MONTHLY_OVERLAY, RESEARCH_CHARTS, QUARTERLY_CONSENSUS, QUARTERLY_DATA,
    QUARTERLY_RESEARCH_DIR, _quarterly_chart_markup, copy_research_charts, show_latest_wallstreet_forecasts,
)

from scripts.monthly_research.v70_month_end import MONTHLY_PUBLIC

ROOTS = {"education": "", "engineering": "/v70-engineering"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def pull(root, path, protected=False, denied=False):
    base = os.environ.get("SITE_BASE_URL") or "https://www.happihelp.com"
    origin = urlsplit(base)
    if origin.scheme != "https" or origin.hostname not in {"happihelp.com", "www.happihelp.com"} or origin.port not in {None, 443} or origin.username or origin.password or origin.path not in {"", "/"} or origin.query or origin.fragment:
        raise ValueError("Unexpected V70 base")
    headers = {"Cache-Control": "no-cache"}
    if protected and not denied:
        login = os.environ["ENGINEERING_USER"] + ":" + os.environ["ENGINEERING_PASSWORD"]
        headers["Authorization"] = "Basic " + base64.b64encode(login.encode()).decode()
    url = base.rstrip("/") + root + "/" + quote(path, safe="/") + "?qrelease=" + str(time.time_ns())
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=30) as r:
            if denied:
                raise ValueError(f"Engineering resource not protected: {path}")
            if r.status != 200:
                raise ValueError(f"HTTP {r.status}: {path}")
            raw = r.read(10_000_001)
            if len(raw) > 10_000_000:
                raise ValueError("Unexpected resource size")
            return raw
    except HTTPError as err:
        if denied and err.code == 401:
            return None
        raise


def preserve_other_sections(original, replacement):
    marker = '<section id="v703-research-charts"'
    def split(page):
        wall = '<section id="v703-wallstreet-latest"'
        if wall in page:
            start = page.index(wall)
            end = page.index("</section>", start) + len("</section>")
            page = page[:start] + page[end:]
        start = page.index(marker)
        end = page.index("</section>", start) + len("</section>")
        return page[:start], page[end:]
    if split(original) != split(replacement):
        raise ValueError("Quarterly patch touched content outside its section")


def stage(out):
    if not (QUARTERLY_RESEARCH_DIR / QUARTERLY_MONTHLY_OVERLAY).is_file():
        raise ValueError("No verified monthly overlay in the quarterly assets")
    education_only = os.environ.get("V70_EDUCATION_WIDGET_ONLY") == "true"
    engineering_only = os.environ.get("V70_ENGINEERING_ONLY") == "true"
    if education_only and engineering_only:
        raise ValueError("Conflicting V70 publication scope")
    copy_research_charts(out / "shared", QUARTERLY_RESEARCH_DIR, include_sixteen=not education_only)
    if engineering_only:
        from scripts.monthly_research.v70_sixteen_publication import NAMES
        if not all((out / "shared/v70-research-charts" / n).is_file() for n in NAMES):
            raise ValueError("Engineering-only publish requires all 16 approved charts")
    for name, prefix in ROOTS.items():
        protected = bool(prefix)
        if protected:
            pull(prefix, "index.html", denied=True)
            pull(prefix, "V70_macro_latest.json", denied=True)
        original = pull(prefix, "index.html", protected)
        feed = pull(prefix, "V70_macro_latest.json", protected)
        page = original.decode("utf-8")
        if (name == "education" and engineering_only) or (protected and education_only):
            replacement = page
        else:
            replacement = show_latest_wallstreet_forecasts(
                _quarterly_chart_markup(page, QUARTERLY_RESEARCH_DIR, include_sixteen=protected),
                QUARTERLY_RESEARCH_DIR)
            if name == "education":
                from scripts.monthly_research.spy_tradingview_widget import education_layout
                replacement = education_layout(replacement)
        preserve_other_sections(page, replacement)
        if not (engineering_only and name == "education") and not all(marker in replacement for marker in ('id="v70-quarterly-monthly"', 'id="v703-wallstreet-latest"', 'id="v70-month-end-comparison"')):
            raise ValueError(f"No monthly overlay in {name}")
        site = out / name
        site.mkdir(parents=True, exist_ok=True)
        (site / "index.html").write_bytes(replacement.encode("utf-8"))
        (site / "original.sha").write_text(hashlib.sha256(original).hexdigest() + "\n")
        (site / "daily-feed.sha").write_text(hashlib.sha256(feed).hexdigest() + "\n")
        print(name, "quarterly section staged; daily feed excluded")


def verify_once(out):
    assets = out / "shared/v70-research-charts"
    filenames = sorted(set(RESEARCH_CHARTS) | {QUARTERLY_CONSENSUS, QUARTERLY_DATA})
    monthly = [f for f in MONTHLY_PUBLIC if (assets / f).is_file()]
    if monthly and len(monthly) != len(MONTHLY_PUBLIC):
        raise ValueError("Partial month-end release staged")
    filenames += monthly
    from scripts.monthly_research.v70_sixteen_publication import NAMES
    extra=[n for n in NAMES if (assets/n).is_file()]
    if extra and len(extra)!=len(NAMES):
        raise ValueError("Partial 16-chart release staged")
    for name, prefix in ROOTS.items():
        protected = bool(prefix)
        if protected:
            pull(prefix, "index.html", denied=True)
            pull(prefix, "V70_macro_latest.json", denied=True)
        site = out / name
        page = pull(prefix, "index.html", protected)
        if name == "education" and pull("", "") != page:
            raise ValueError("Education homepage does not match published index.html")
        if page != (site / "index.html").read_bytes():
            raise ValueError(f"{name} quarterly page does not match")
        current_feed = hashlib.sha256(pull(prefix, "V70_macro_latest.json", protected)).hexdigest()
        if current_feed != (site / "daily-feed.sha").read_text().strip():
            raise ValueError(f"{name} daily feed changed unexpectedly")
        if name == "education" and os.environ.get("V70_ENGINEERING_ONLY") == "true":
            print("education live page and daily feed unchanged")
            continue
        version_files = filenames + (extra if protected else [])
        for f in version_files:
            path = "v70-research-charts/" + f
            if protected:
                pull(prefix, path, denied=True)
            if pull(prefix, path, protected) != (assets/f).read_bytes():
                raise ValueError(f"{name} quarterly asset differs: {f}")
        print(name, f"live page, {len(version_files)} chart/data files verified; daily feed unchanged")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("stage", "verify"))
    p.add_argument("path", type=Path)
    a = p.parse_args()
    if a.mode == "stage":
        stage(a.path)
        return
    for attempt in range(4):
        try:
            verify_once(a.path)
            return
        except (ValueError, OSError):
            if attempt == 3:
                raise
            time.sleep(12)


if __name__ == "__main__":
    main()
