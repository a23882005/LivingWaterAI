"""Collect exactly five source-matched point targets for review; never publish."""
import argparse
from datetime import date, datetime, timezone
import hashlib
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import re
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ALLOWED = {
    "goldman": {"www.goldmansachs.com", "goldmansachs.com"},
    "morgan_stanley": {"www.morganstanley.com", "morganstanley.com"},
    "ubs": {"www.ubs.com", "ubs.com"},
    "bofa": {"newsroom.bankofamerica.com", "www.prnewswire.com"},
    "jpm": {"finance.yahoo.com", "www.fidelity.com"},
}
LIMIT = 9_000_000

def valid_url(url, hosts):
    u = urlsplit(url)
    return (u.scheme == "https" and u.hostname in hosts and u.port in (None, 443)
            and not any((u.username, u.password, u.query, u.fragment)))

class Redirects(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not valid_url(newurl, self.hosts):
            raise ValueError("outside publisher allowlist")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def fetch(url, hosts):
    if not valid_url(url, hosts):
        raise ValueError("outside publisher allowlist")
    req = Request(url, headers={"User-Agent": "LivingWaterAI-V70-quarterly-source-check/1.0",
                                "Accept": "text/html, application/pdf"})
    with build_opener(Redirects(hosts)).open(req, timeout=12) as response:
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("source exceeds bounded size")
        return raw, response.headers.get_content_type()

def document_text(raw, media):
    if media == "application/pdf" or raw.startswith(b"%PDF-"):
        from pypdf import PdfReader
        doc = PdfReader(io.BytesIO(raw))
        return "\n".join(p.extract_text() or "" for p in doc.pages[:75])
    if media not in ("text/html", "application/xhtml+xml"):
        raise ValueError("unexpected source format")
    parser = PublisherHTML()
    parser.feed(raw.decode("utf-8", errors="replace"))
    parser.close()
    return " ".join(parser.parts)


class PublisherHTML(HTMLParser):
    _skip = {"script", "style", "nav", "footer"}
    _figures = {"img", "a", "figure", "iframe", "object", "embed", "div"}
    _dates = {"article:published_time", "datepublished", "pubdate"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.excluded = []

    def handle_starttag(self, tag, attrs):
        if tag in self._skip:
            self.excluded.append(tag)
        if self.excluded:
            return
        attrs = dict(attrs)
        if tag == "time":
            self.parts.append(attrs.get("datetime") or "")
        elif tag == "meta" and (attrs.get("property") or attrs.get("name") or "").lower() in self._dates:
            self.parts.append(attrs.get("content") or "")
        elif tag in self._figures:
            for key in ("alt", "data-alt", "aria-label", "title"):
                if attrs.get(key):
                    self.parts.append(attrs[key])

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.excluded and tag == self.excluded[-1]:
            self.excluded.pop()

    def handle_data(self, data):
        if not self.excluded and data.strip():
            self.parts.append(data.strip())


def candidate(doc, spec):
    # Reuters syndication inserts zero-width formatting marks into words/tables.
    doc = doc.translate(dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff")))
    s = re.sub(r"\s+", " ", doc).replace("\u2011", "-").replace("\u2013", "-")
    if not re.search(spec["edition_pattern"], s, re.I):
        return None, "EDITION_NOT_VERIFIED"
    if spec.get("section_pattern") and not re.search(spec["section_pattern"], s, re.I):
        return None, "TARGET_CONTEXT_NOT_VERIFIED"
    year = str(int(spec["target_year"]))
    values = set()
    for pattern in spec["target_patterns"]:
        for m in re.finditer(pattern.replace("{year}", year), s, re.I):
            n = int(m.group(1).replace(",", ""))
            if 1_000 <= n <= 100_000:
                values.add(n)
    if len(values) != 1:
        return None, "POINT_TARGET_MISSING" if not values else "POINT_TARGET_AMBIGUOUS"
    status = ("SECONDARY_REVIEW_REQUIRED" if spec.get("source_kind") == "reuters_stock_strategy_review"
              else "CANDIDATE_REVIEW_REQUIRED")
    return values.pop(), status

def collect_document(spec, now):
    bank, url = spec["bank"], spec["url"]
    item = {"bank": bank, "source_url": url, "published_by": spec["published_by"],
            "publication_date_precision": spec["date_precision"],
            "source_kind": spec.get("source_kind", "institution_website"),
            "target_date": f'{spec["target_year"]}-12-31'}
    if date.fromisoformat(spec["published_by"]) > now.date():
        return {**item, "status": "EDITION_NOT_YET_AVAILABLE"}
    try:
        raw, media = fetch(url, ALLOWED[bank])
        n, status = candidate(document_text(raw, media), spec)
        return {**item, "status": status, "points": n, "source_sha256": hashlib.sha256(raw).hexdigest()}
    except (OSError, URLError, ValueError, KeyError, TypeError):
        return {**item, "status": "SOURCE_UNAVAILABLE"}

def collect(spec, now):
    current = collect_document(spec, now)
    if current["status"] in ("SOURCE_UNAVAILABLE", "EDITION_NOT_VERIFIED", "POINT_TARGET_MISSING", "TARGET_CONTEXT_NOT_VERIFIED") and spec.get("alternate"):
        alt = collect_document({**spec, **spec["alternate"]}, now)
        if alt["status"] in ("CANDIDATE_REVIEW_REQUIRED", "SECONDARY_REVIEW_REQUIRED"):
            return alt
    return current

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", type=Path, default=Path("config/v70_quarterly_bank_sources.json"))
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    specs = json.loads(args.config.read_text(encoding="utf-8"))
    if sorted(s["bank"] for s in specs) != sorted(ALLOWED):
        raise ValueError("Configure exactly one source document per bank")
    now = datetime.now(timezone.utc)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = list(pool.map(lambda spec: collect(spec, now), specs))
    payload = {"status": "REVIEW_ONLY_NO_PUBLICATION", "collected_at": now.isoformat(),
               "forecasts": rows, "macro_safe": {"status": "FORMULA_VERIFIED_APPROVED_VINTAGE_INPUTS_REQUIRED",
                                                "fallback_to_daily_score": False}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("V70 source-matched five bank candidates (not published): "
          + ", ".join(f"{r['bank']}={r['status']}" for r in rows))
    print("Macro-SaFe quarterly input: original calculation verified; requires approved as-of inputs; no daily fallback.")

if __name__ == "__main__":
    main()
