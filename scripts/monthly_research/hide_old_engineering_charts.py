"""Remove the old percentage-overlay gallery from normal Engineering display."""
import argparse
from pathlib import Path
from scripts.monthly_research.publish_v70_family_snapshot import PROTECTED, NAMESPACE, digest, pull

OLD = '<section id="v703-research-charts"'
NEW = '<section id="v70-family-spy-approved"'
RULE = '<style id="v70-engineering-retire-old">#v703-research-charts{display:none!important}</style>'


def refine(old):
    s = old.decode()
    if s.count(OLD) != 1 or s.count(NEW) != 1 or NAMESPACE + '/chart-16.png' not in s:
        raise ValueError("Versions are not in the expected protected layout; refusing to write")
    if RULE in s:
        raise ValueError("Engineering layout has already been corrected")
    s = s.replace(OLD, OLD + ' hidden aria-hidden="true"', 1)
    return s.replace(NEW, RULE + NEW, 1).encode()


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
    print("Old overlay hidden on Engineering only; approved gallery and 16 image references retained.")


def verify(out):
    pull(PROTECTED, "index.html", denied=True)
    pull(PROTECTED, NAMESPACE + "/chart-16.png", denied=True)
    if pull(PROTECTED,"index.html",protected=True)!=(out/"index.html").read_bytes():
        raise ValueError("Engineering readback differs")
    if digest(pull("", "index.html"))!=(out/"education.sha").read_text().strip():
        raise ValueError("Education changed")
    if digest(pull(PROTECTED,"V70_macro_latest.json",protected=True))!=(out/"daily.sha").read_text().strip():
        raise ValueError("Engineering daily feed changed")
    print("Engineering live: old overlays hidden; approved 16 visible; Education unchanged.")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("stage","verify"))
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    {"stage":stage,"verify":verify}[args.mode](args.out)
