"""Replace the old percentage charts in place on the protected Engineering page."""
import argparse
from html.parser import HTMLParser
from pathlib import Path
from scripts.monthly_research.publish_v70_family_snapshot import PROTECTED, NAMESPACE, digest, pull

OLD = '<section id="v703-research-charts"'
NEW = '<section id="v70-family-spy-approved"'
RULE = '<style id="v70-engineering-retire-old">#v703-research-charts{display:none!important}</style>'


def section_span(page, target):
    starts = [0]
    for line in page.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    stack, matches = [], []

    class Sections(HTMLParser):
        def absolute_position(self):
            line, col = self.getpos()
            return starts[line - 1] + col

        def handle_starttag(self, tag, attrs):
            if tag == "section":
                stack.append((dict(attrs).get("id"), self.absolute_position()))

        def handle_endtag(self, tag):
            if tag == "section" and stack:
                name, start = stack.pop()
                if name == target:
                    matches.append((start, page.index(">", self.absolute_position()) + 1))

    Sections().feed(page)
    if len(matches) != 1:
        raise ValueError(f"Expected one complete section: {target}")
    return matches[0]


def refine(old):
    page = old.decode()
    new_start, new_end = section_span(page, "v70-family-spy-approved")
    old_start, old_end = section_span(page, "v703-research-charts")
    if new_end > old_start or page[new_end:old_start].strip():
        raise ValueError("Unexpected separation between reviewed gallery and old section")
    reviewed = page[new_start:new_end]
    if reviewed.count('id="v70-chart-') != 16 or NAMESPACE + '/chart-16.png' not in reviewed:
        raise ValueError("Missing part of the approved gallery")
    updated = (page[:new_start] + reviewed + page[old_end:]).replace(RULE, "", 1)
    if OLD in updated:
        raise ValueError("Old gallery survived replacement")
    return updated.encode()


def stage(out):
    pull(PROTECTED, "index.html", denied=True)
    pull(PROTECTED, NAMESPACE + "/chart-01.png", denied=True)
    current = pull(PROTECTED, "index.html", protected=True)
    patched = refine(current)
    out.mkdir(parents=True)
    (out/"index.html").write_bytes(patched)
    for k,v in (("original",current),("education",pull("", "index.html")),
                ("daily",pull(PROTECTED,"V70_macro_latest.json",protected=True))):
        (out/(k+".sha")).write_text(digest(v)+"\n")
    print("Old gallery removed from live page source; only the approved 16 remain in the research slot.")


def verify(out):
    pull(PROTECTED, "index.html", denied=True)
    pull(PROTECTED, NAMESPACE + "/chart-16.png", denied=True)
    if pull(PROTECTED,"index.html",protected=True)!=(out/"index.html").read_bytes():
        raise ValueError("Engineering readback differs")
    if digest(pull("", "index.html"))!=(out/"education.sha").read_text().strip():
        raise ValueError("Education changed")
    if digest(pull(PROTECTED,"V70_macro_latest.json",protected=True))!=(out/"daily.sha").read_text().strip():
        raise ValueError("Engineering daily feed changed")
    print("Engineering live: old gallery absent; approved 16 visible; Education unchanged.")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("stage","verify"))
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    {"stage":stage,"verify":verify}[args.mode](args.out)
