"""Validate the protected Menu 07 gallery snapshot for an on-demand report."""
import base64
import hashlib
import html
import json
import re
import struct
import zlib
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


SOURCE = "https://www.happihelp.com/v70-engineering/index.html"
TITLE = "附錄｜V70 工程版總經圖表與最後說明"
TAIPEI = timezone(timedelta(hours=8))
PNG = b"\x89PNG\r\n\x1a\n"
GALLERY = "v70-family-spy-approved"
GUIDE = "v70-sixteen-reading-guide"
DRIVE_SOURCE_FILE_ID = "1_4n-OsAbAtjSLq74ZT-yYVonp-iU82Hz"
DRIVE_SOURCE_SCHEMA = "Family.Menu14.V70DriveSource.v1"
DRIVE_LIMIT = 20 * 1024 * 1024
CHART_PATH = r"[a-zA-Z0-9_-]+/chart-(?:0[1-9]|1[0-6])(?:-quarter)?\.png"


def digest(value):
    return hashlib.sha256(value).hexdigest()


def _read(path, limit):
    with path.open("rb") as f:
        value = f.read(limit + 1)
    if not value or len(value) > limit:
        raise ValueError("檔案空白或超過大小限制")
    return value


def _check_png(data):
    if not data.startswith(PNG) or len(data) < 45 or data[8:16] != b"\x00\x00\x00\x0dIHDR":
        raise ValueError("不是完整 PNG")
    width, height = struct.unpack_from(">II", data, 16)
    if not 1 < width <= 12000 or not 1 < height <= 12000 or width * height > 40_000_000:
        raise ValueError("PNG 尺寸異常")
    start, image_data = len(PNG), False
    while start <= len(data) - 12:
        count = int.from_bytes(data[start:start + 4], "big")
        end = start + 12 + count
        kind = data[start + 4:start + 8]
        if end > len(data) or zlib.crc32(data[start + 4:end - 4]) != int.from_bytes(data[end - 4:end], "big"):
            break
        image_data |= kind == b"IDAT" and count > 0
        if kind == b"IEND" and count == 0 and end == len(data) and image_data:
            return
        start = end
    raise ValueError("PNG 資料不完整")


class _Gallery(HTMLParser):
    """Read the official figure order, original titles and complete guide text."""

    def __init__(self):
        super().__init__()
        self.sections = 0
        self.in_gallery = False
        self.figures = []
        self.figure = None
        self.caption = False
        self.guides = 0
        self.guide_depth = 0
        self.guide_start = self.guide_end = None
        self.guide_parts = []
        self.guide_tag = None
        self.unread_guide_text = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        ident = a.get("id")
        if tag == "section" and ident == GALLERY:
            self.sections += 1
            self.in_gallery = True
        if not self.in_gallery:
            return
        if tag == "figure":
            self.figure = {"id": ident, "image": [], "link": [], "title": "", "alt": ""}
            self.figures.append(self.figure)
        elif self.figure is not None:
            if tag == "figcaption":
                self.caption = True
            elif tag == "img":
                self.figure["image"].append(a.get("src", ""))
                self.figure["alt"] = a.get("alt", "")
            elif tag == "a":
                self.figure["link"].append(a.get("href", ""))
            elif tag == "br" and self.caption:
                self.figure["title"] += "\n"
        if tag == "div" and (self.guide_depth or ident == GUIDE):
            if ident == GUIDE:
                self.guides += 1
                self.guide_start = self.getpos()
            self.guide_depth += 1
        if self.guide_depth:
            if tag in ("h2", "h3", "h4", "p", "li"):
                self.guide_parts.append([tag, ""])
                self.guide_tag = tag
            elif tag == "br" and self.guide_tag:
                self.guide_parts[-1][1] += "\n"

    def handle_endtag(self, tag):
        if not self.in_gallery:
            return
        if tag == "section":
            self.in_gallery = False
        elif tag == "figure":
            self.figure = None
        elif tag == "figcaption":
            self.caption = False
        elif tag == "div" and self.guide_depth:
            self.guide_depth -= 1
            if self.guide_depth == 0:
                self.guide_end = self.getpos()
        if tag == self.guide_tag:
            self.guide_tag = None

    def handle_data(self, data):
        if self.caption and self.figure is not None:
            self.figure["title"] += data
        if self.guide_depth and self.guide_tag:
            self.guide_parts[-1][1] += data
        elif self.guide_depth and data.strip():
            self.unread_guide_text = True


def read_snapshot(path):
    """Accept only the current engineering release, supplied by the trusted caller.

    The caller obtains index.html, manifest.json and original PNGs using its
    existing access. The manifest must come from a verified release receipt,
    never from the member's prompt or current report/market timestamps.
    """
    summary = {"state": "INCOMPLETE", "source_url": SOURCE, "chart_count": 0,
               "expected_chart_count": 16, "missing": []}
    if path is None:
        summary["missing"] = ["未取得選單 07 工程版的原發布圖組及同輪發布憑證。"]
        return summary, [], [], {}
    files = {}
    try:
        root = Path(path)
        release_raw = _read(root / "manifest.json", 65536)
        release = json.loads(release_raw)
        page = _read(root / "index.html", 8_000_000)
        if (release["source_url"] != SOURCE or release["index_sha256"] != digest(page)
                or not release["version"].strip() or not release["release_reference"].strip()):
            raise ValueError("發布憑證與 07 工程版 HTML 的來源或指紋不符")
        published = datetime.fromisoformat(release["published_at"].replace("Z", "+00:00"))
        if published.utcoffset() is None:
            raise ValueError("發布日期缺少時區")
        if release.get("schema") == DRIVE_SOURCE_SCHEMA and release["observed_on"] == "BY_CHART":
            observed = "依各張原圖標示，月線與季線保留各自觀測日期"
        else:
            date_observed = date.fromisoformat(release["observed_on"])
            if date_observed > published.astimezone(TAIPEI).date():
                raise ValueError("觀測日期晚於發布日期")
            observed = date_observed.isoformat()
        summary.update(version=release["version"], release_reference=release["release_reference"],
                       published_at_taipei=published.astimezone(TAIPEI).isoformat(),
                       observed_on=observed, source_index_sha256=digest(page))
        decoded = page.decode("utf-8")
        gallery = _Gallery()
        gallery.feed(decoded)
        gallery.close()
        references = release["charts"]
        if gallery.sections != 1 or len(gallery.figures) != 16 or len(references) != 16:
            raise ValueError(f"原發布頁圖數 {len(gallery.figures)}、發布憑證圖數 {len(references)}，規格為 16")
        if (gallery.guides != 1 or not gallery.guide_end or not gallery.guide_parts
                or gallery.unread_guide_text):
            raise ValueError("缺少同輪最後完整說明")
        lines = decoded.splitlines(keepends=True)
        start_line, start_col = gallery.guide_start
        end_line, end_col = gallery.guide_end
        start = sum(map(len, lines[:start_line - 1])) + start_col
        end = sum(map(len, lines[:end_line - 1])) + end_col
        guide = decoded[start:decoded.index(">", end) + 1].encode("utf-8")
        if release.get("guide_sha256") != digest(guide):
            raise ValueError("最後說明指紋與同輪發布憑證不符")
        namespaces = set()
        charts = []
        for n, (figure, reference) in enumerate(zip(gallery.figures, references), 1):
            asset = reference["path"]
            number = f"{n:02d}"
            suffix = r"(?:-quarter)?" if n in (15, 16) else ""
            if (figure["id"] != f"v70-chart-{number}" or figure["link"] != [asset]
                    or figure["image"] != [asset] or not figure["title"].strip()
                    or "SPY 三個月之後的實際收盤價" not in figure["alt"]
                    or not re.fullmatch(rf"[a-zA-Z0-9_-]+/chart-{number}{suffix}\.png", asset)):
                summary["missing"].append(f"第 {n} 張原圖的來源、標題、順序或圖例不符。")
                continue
            namespaces.add(asset.split("/")[0])
            try:
                raw = _read(root / asset, 5_000_000)
                if reference["sha256"] != digest(raw):
                    raise ValueError("SHA-256 與同輪發布憑證不符")
                _check_png(raw)
            except (OSError, ValueError) as exc:
                issue = "原始圖檔不可讀" if isinstance(exc, OSError) else str(exc)
                summary["missing"].append(f"第 {n} 張：{issue}。")
                continue
            files[asset] = raw
            charts.append({**figure, "raw": raw, "path": asset,
                           "sha256": reference["sha256"]})
        summary["chart_count"] = len(charts)
        if len(namespaces) != 1:
            summary["missing"].append("原圖指向不同發布目錄。")
        if summary["missing"]:
            return summary, [], [], {}
        if sum(map(len, files.values())) > 18_000_000:
            raise ValueError("原圖組大小超過報告附件容量")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        summary["missing"].append(str(exc) if type(exc) is ValueError else
                                 "原發布頁、發布憑證或必要欄位不可讀。")
        return summary, [], [], {}
    summary.update(state="COMPLETE", manifest_sha256=digest(release_raw),
                   guide_sha256=digest(guide), charts=[{"path": c["path"], "sha256": c["sha256"]} for c in charts])
    files.update({"manifest.json": release_raw, "reading-guide.html": guide})
    return summary, charts, gallery.guide_parts, files


def read_drive_snapshot(fetch_drive):
    """Read the designated Drive original once for this report via the trusted connector."""
    unavailable, _, _, _ = read_snapshot(None)
    unavailable["drive_source_file_id"] = DRIVE_SOURCE_FILE_ID
    try:
        transport = fetch_drive(DRIVE_SOURCE_FILE_ID)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        unavailable["missing"] = ["本輪未取得 Google Drive 正式 V70 附錄原件。"]
        return unavailable, [], [], {}
    try:
        if transport["file_id"] != DRIVE_SOURCE_FILE_ID:
            raise ValueError("Drive 回件的原件 ID 不符")
        raw = _read(Path(transport["path"]), DRIVE_LIMIT)
        checksum = digest(raw)
        if transport["sha256"] != checksum:
            raise ValueError("Drive 原件指紋不符")
        with ZipFile(BytesIO(raw)) as archive, TemporaryDirectory(prefix="menu14-v70-drive-") as directory:
            root = Path(directory)
            members = archive.infolist()
            names = [part.filename for part in members]
            if (len(names) != len(set(names)) or len(names) > 18
                    or sum(part.file_size for part in members) > DRIVE_LIMIT):
                raise ValueError("Drive V70 原件內檔案數或容量不符")
            limits = {"manifest.json": 65536, "index.html": 8_000_000}
            for part in members:
                name = part.filename
                max_size = limits.get(name, 5_000_000 if re.fullmatch(CHART_PATH, name) else 0)
                if not 0 < part.file_size <= max_size:
                    raise ValueError("Drive V70 附錄含不符的檔案")
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(archive.read(part))
            if "manifest.json" not in names:
                raise ValueError("Drive V70 原件缺發布憑證")
            if "index.html" not in names:
                raise ValueError("Drive V70 原件缺圖組索引與最後說明")
            if json.loads(_read(root / "manifest.json", 65536)).get("schema") != DRIVE_SOURCE_SCHEMA:
                raise ValueError("Drive V70 發布憑證格式不符")
            summary, charts, guide, files = read_snapshot(root)
        summary.update(drive_source_file_id=DRIVE_SOURCE_FILE_ID, drive_source_sha256=checksum)
        return summary, charts, guide, files
    except (BadZipFile, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as error:
        known = {"Drive 回件的原件 ID 不符", "Drive 原件指紋不符", "Drive V70 原件內檔案數或容量不符",
                 "Drive V70 附錄含不符的檔案", "Drive V70 原件缺發布憑證", "Drive V70 原件缺圖組索引與最後說明",
                 "Drive V70 發布憑證格式不符"}
        unavailable["missing"] = [str(error) if str(error) in known else "Drive V70 附錄原件無法讀取。"]
        return unavailable, [], [], {}


def mark_unreadable(release, invalid):
    summary, _, _, _ = release
    summary = {key: value for key, value in summary.items()
               if key not in ("charts", "manifest_sha256", "guide_sha256")}
    return {**summary, "state": "INCOMPLETE", "chart_count": 16 - len(invalid),
            "missing": [f"第 {n} 張原圖無法解碼。" for n in invalid]}, [], [], {}


def appendix_blocks(chapter, release, report_at):
    summary, charts, guide, _ = release
    esc = html.escape
    def paragraph(text):
        return "<p>" + esc(text) + "</p>"
    metadata = [f"報告產生時間（台灣）　{report_at}", f"來源　{SOURCE}"]
    if "version" in summary:
        metadata.extend([f"V70 版號／識別　{summary['version']}",
                         f"V70 發布時間（台灣）　{summary['published_at_taipei']}",
                         f"V70 觀測資料日期　{summary['observed_on']}"])
    if not charts:
        metadata.extend([f"附錄未齊件｜已核對 {summary['chart_count']}／16 張原圖。", *summary["missing"]])
    out = [{"chapter": chapter, "title": TITLE, "parts": [paragraph(item) for item in metadata]}]
    for n, chart in enumerate(charts, 1):
        label = esc(chart["title"].strip()).replace("\n", "<br>")
        image = base64.b64encode(chart["raw"]).decode("ascii")
        width, height = struct.unpack_from(">II", chart["raw"], 16)
        part = (f'<figure class="v70-original"><figcaption>{label}</figcaption>'
                f'<img data-v70-chart="{n}" width="{width}" height="{height}" '
                f'src="data:image/png;base64,{image}" alt="{esc(chart["alt"])}">'
                '<button class="v70-zoom" type="button" onclick="openV70Image(this)">放大原圖</button></figure>')
        out.append({"chapter": chapter, "title": TITLE, "parts": [part]})
    if guide:
        parts = [f'<{tag if tag != "li" else "p"}>{esc(content).replace(chr(10), "<br>")}</{tag if tag != "li" else "p"}>'
                 for tag, content in guide]
        out.append({"chapter": chapter, "title": TITLE, "parts": parts})
    return out


CSS = """
.v70-original { margin:0; }
.v70-original img {display:block; width:100%; height:auto; max-height:970px; object-fit:contain;}
.v70-zoom {display:inline-block; margin-top:.5em;}
#v70-zoom-dialog {max-width:95vw; max-height:95vh;}
#v70-zoom-dialog img {display:block; max-width:none;}
@media print {.v70-zoom {display:none;} .v70-original img {max-height:970px;}}
"""

ZOOM_HTML = """<dialog id="v70-zoom-dialog">
<form method="dialog"><button>關閉原圖</button></form><img alt="">
</dialog><script>
function openV70Image(button) {
    const original = button.previousElementSibling;
    const dialog = document.getElementById('v70-zoom-dialog');
    const image = dialog.querySelector('img');
    image.src = original.src;
    image.alt = original.alt;
    dialog.showModal();
}
</script>"""
