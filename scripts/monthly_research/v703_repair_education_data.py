"""Regenerate only Education's public projection from the verified daily model."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from scripts.monthly_research.deploy_quarterly_overlay import pull
from html.parser import HTMLParser
from scripts.capture_v703_daily_snapshot import validate_feed
from scripts.validate_v703_publication import validate_current_contract

PROTECTED = '/v70-engineering'
GALLERY = 'v703-research-charts'
MODEL = Path('build/na-edu-model')
BUILT = Path('build/na-edu-built')
RELEASE = Path('build/na-edu-release')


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


def digest(data):
    return sha256(data).hexdigest()


def stage():
    engineering = pull(PROTECTED, 'index.html', protected=True)
    source = pull(PROTECTED, 'V70_macro_latest.json', protected=True)
    live = pull('', 'index.html')
    doc = json.loads(source)
    validate_feed(doc)
    validate_current_contract(doc, datetime.now(timezone.utc))
    assert doc['publication']['scoringAllowed'] is True
    assert doc['indicators']['m18']['dataDate'] >= '2026-11-01'
    MODEL.mkdir(parents=True, exist_ok=False)
    # The original gallery is only a source placeholder for the education builder.
    # Never allow any Engineering chart, its URLs or its benchmark to project.
    private = engineering.decode()
    left,right = section_span(private, 'v70-family-spy-approved')
    placeholder = '<section id="v703-research-charts"><h2>研究圖</h2><p>研究圖</p></section>'
    private = private[:left] + placeholder + private[right:]
    if 'id="v70-family-spy-approved"' in private:
        raise ValueError('Unexpected raw chart section')
    (MODEL/'index.html').write_text(private)
    (MODEL/'V70_macro_latest.json').write_bytes(source)
    RELEASE.mkdir(parents=True, exist_ok=False)
    for name,data in [('education',live),('engineering',engineering),('engineering-feed',source),('public-feed',pull('', 'V70_macro_latest.json'))]:
        (RELEASE/(name+'.sha')).write_text(digest(data)+'\n')
    Path('build/na-edu-original.html').write_bytes(live)


def merge():
    old = Path('build/na-edu-original.html').read_text()
    fresh = (BUILT/'index.html').read_text()
    left,right = section_span(old,GALLERY)
    gallery=old[left:right]
    assert len(re.findall(r'id="v70-edu-chart-\d{2}"',gallery))==16
    assert 'v70-education-charts-71e8ae01fded' in gallery
    a,b = section_span(fresh,GALLERY)
    next_page=fresh[:a]+gallery+fresh[b:]
    assert all(x not in next_page for x in ('v70-family-spy-approved','v70-family-spy-16-', 'Rule Owner=V70'))
    assert next_page.count(gallery)==1
    (RELEASE/'index.html').write_text(next_page)


def browser_check(url=None):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch()
        page=browser.new_page(viewport={'width':390,'height':844})
        if url:
            assert page.goto(url,wait_until='domcontentloaded',timeout=45000).status==200
        else:
            page.route('**/*', lambda route: route.abort())
            page.set_content((RELEASE/'index.html').read_text())
        assert page.locator('#v70-education-chart-set figure').count()==16
        assert page.locator('#edu-indicators tbody tr').count()==13
        assert page.locator('#total-stock,#allocation-list,#strategic-stock').count()==0
        stats=page.locator('#r15-stats strong').all_text_contents()
        bonds={k:page.locator('#'+k).text_content().strip() for k in ('bond-nominal-yield','bond-cpi-yoy','bond-real-yield','bond-score-display')}
        assert len(stats)==4 and all(re.fullmatch(r'[+-]?\d+\.\d+',x.strip()) for x in stats[:2]), stats
        assert all(x and not re.search(r'\bNA\b|待更新',x) for x in bonds.values()), bonds
        assert page.locator('#education-scenarios').evaluate("e=>Object.values(JSON.parse(e.textContent)).every(x=>x===true)")
        print('EDUCATION_LIVE' if url else 'EDUCATION_STAGE',json.dumps({'score':stats[0],'delta':stats[1],**bonds},ensure_ascii=False))
        browser.close()


def verify():
    pull(PROTECTED,'index.html',denied=True)
    for checksum,root,name,auth in (
        ('engineering',PROTECTED,'index.html',True),
        ('engineering-feed',PROTECTED,'V70_macro_latest.json',True),
        ('public-feed','','V70_macro_latest.json',False),
    ):
        assert digest(pull(root,name,protected=auth))==(RELEASE/(checksum+'.sha')).read_text().strip()
    assert pull('','index.html')==(RELEASE/'index.html').read_bytes()
    browser_check('https://www.happihelp.com/?check=edu-na-20261205')


{'stage':stage,'merge':merge,'preview':browser_check,'verify':verify}[sys.argv[1]]()
