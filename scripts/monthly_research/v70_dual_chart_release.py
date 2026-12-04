"""Prepare both sixteen-chart editions from the same validated series.
Production inputs stay outside the public repository and website.
"""
from datetime import date
import hashlib
import html
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from scripts.v70_release_contract import ENGINE_LABEL, section_span, validate
from scripts.monthly_research.deploy_quarterly_overlay import pull
from scripts.monthly_research.v70_sixteen_input_producer import source_bundle
from scripts.monthly_research.v70_sixteen_publication import (
    ROOT, checked_charts, read_input, reading_guide, rights, source_today, unpack_checked,
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


ROOTS = {"education": "", "engineering": "/v70-engineering"}
FONT = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")


def render_pair(src, output, stamp, font):
    editions = {}
    for name in ROOTS:
        path = output / name
        part = ["--education"] if name == "education" else ["--closes", str(src / "closes.csv")]
        subprocess.run([sys.executable, "-m", "scripts.monthly_research.render_v70_sixteen",
                        "--monthly", str(src / "monthly.csv"), "--quarterly", str(src / "quarterly.csv"),
                        "--out", str(path), "--as-of", stamp.isoformat(), "--font", str(font), *part],
                       check=True)
        editions[name] = checked_charts(path)
    if [c["title"] for c in editions["education"]] != [c["title"] for c in editions["engineering"]]:
        raise ValueError("Both editions must preserve the same 16 titles and order")
    return editions


def gallery(mode, assets, charts):
    eng = mode == "engineering"
    ident = "v70-family-spy-approved" if eng else "v703-research-charts"
    prefix = "v70-chart-" if eng else "v70-edu-chart-"
    out = [f'<section id="{ident}" class="max-w-6xl mx-auto px-3 py-6">'
           '<h2 class="text-xl font-bold mb-4">MSAFE 與五家機構｜16 組研究圖</h2>']
    for i, row in enumerate(charts, 1):
        path = f'{assets}/{row["name"]}'
        title = html.escape(row["title"])
        alt = title + ("，" + ENGINE_LABEL if eng else "")
        caption = title.replace("／", "<br>") if i >= 15 else title
        out.append(f'<figure id="{prefix}{i:02d}" style="display:block;width:100%;margin:0 0 clamp(24px,6vw,60px)">'
                   f'<figcaption class="font-bold mb-3">{i:02d}｜{caption}</figcaption>'
                   f'<a href="{path}" target="_blank" rel="noopener noreferrer">'
                   f'<img src="{path}" alt="{alt}" style="display:block;width:100%;height:auto" '
                   'loading="lazy" decoding="async"></a></figure>')
    if eng:
        out.append(reading_guide())
    return "\n".join(out) + "\n</section>"


def stage_pages(out, rendered, editions):
    for name, prefix in ROOTS.items():
        protected = bool(prefix)
        if protected:
            pull(prefix, "index.html", denied=True)
        old = pull(prefix, "index.html", protected)
        feed = pull(prefix, "V70_macro_latest.json", protected)
        text = old.decode("utf-8")
        validate(text, name)
        charts = editions[name]
        stamp = digest("".join(c["sha256"] for c in charts).encode())[:20]
        assets = "v70-sixteen-" + name + "-" + stamp
        old_section = "v70-family-spy-approved" if protected else "v703-research-charts"
        a, b = section_span(text, old_section)
        if protected:
            pull(prefix, assets + '/chart-01.png', denied=True)
        new = text[:a] + gallery(name, assets, charts) + text[b:]
        required = validate(new, name)
        release = out / name
        folder = release / assets
        folder.mkdir(parents=True)
        for row in charts:
            shutil.copyfile(rendered / name / row["name"], folder / row["name"])
        if set(required) != {f'{assets}/{r["name"]}' for r in charts}:
            raise ValueError("HTML references outside the prepared chart edition")
        (release / "index.html").write_text(new, encoding="utf-8")
        (release / "assets.txt").write_text(assets, encoding="ascii")
        (release / "original.sha").write_text(digest(old), encoding="ascii")
        (release / "feed.sha").write_text(digest(feed), encoding="ascii")


def stage(out):
    now = source_today()
    policy = rights(now)
    if not policy:
        raise ValueError("V70_SIXTEEN_SOURCE_POLICY_PENDING: retain both approved live galleries")
    if not os.environ.get("V70_SIXTEEN_PRIVATE_MANIFEST_URL"):
        raise ValueError("V70_SIXTEEN_PRIVATE_SOURCE_UNAVAILABLE: retain both approved live galleries")
    access = os.environ.get("V70_SIXTEEN_PRIVATE_INPUT_TOKEN")
    raw = source_bundle(ROOT, now, policy, lambda url: read_input(url, policy["source_hosts"], access))
    with TemporaryDirectory() as d:
        work = Path(d)
        stamp = unpack_checked(raw, work, now, policy)
        editions = render_pair(work, work / "rendered", stamp, FONT)
        stage_pages(out, work / "rendered", editions)


def verify(out):
    for name, prefix in ROOTS.items():
        protected = bool(prefix)
        release = out / name
        page = pull(prefix, "index.html", protected)
        if page != (release / "index.html").read_bytes():
            raise ValueError(f"{name} readback page does not match")
        if digest(pull(prefix, "V70_macro_latest.json", protected)) != (release / "feed.sha").read_text():
            raise ValueError(f"{name} daily feed changed in chart-only release")
        for path in validate(page.decode("utf-8"), name):
            if protected:
                pull(prefix, path, denied=True)
            if pull(prefix, path, protected) != (release / path).read_bytes():
                raise ValueError(f"{name} readback image does not match")
        print(f"{name}: 16 charts read back; daily feed unchanged")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("stage", "verify"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    globals()[args.action](args.directory)
