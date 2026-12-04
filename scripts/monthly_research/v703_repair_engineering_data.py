"""Apply a verified macro feed and the canonical archive, without replacing site templates."""
from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import os

from scripts.monthly_research.deploy_quarterly_overlay import pull
PROTECTED = '/v70-engineering'
from scripts.capture_v703_daily_snapshot import validate_feed
from scripts.validate_v703_publication import validate_current_contract
from scripts.v703_rolling_history import embed_history

OUT = Path("build/na-release")
CANDIDATE = Path("build/candidate")
FILES = ("index.html", "V70_macro_latest.json")
HISTORY = re.compile(r'(<script id="v703-daily-history" type="application/json">)(.*?)(</script>)', re.S)


def digest(raw):
    return sha256(raw).hexdigest()


def hist(markup):
    match = HISTORY.search(markup)
    if not match:
        raise ValueError("No current daily history")
    return json.loads(match[2])


def stage():
    new_raw = (CANDIDATE / FILES[1]).read_bytes()
    new = json.loads(new_raw)
    validate_feed(new)
    validate_current_contract(new, datetime.now(timezone.utc))
    if new['publication']['mode'] != 'FORMAL' or new['publication']['scoringAllowed'] is not True:
        raise ValueError("Not a verified formal batch")
    for key in ('m18', 'm19', 'm20'):
        row = new['indicators'][key]
        if not row['dataDate'].startswith('2026-11-'):
            raise ValueError(f"{key}: fresh November official source not available")
        print(f"{key}: {row['dataDate']} {row['value']}")
    prior = {name: pull(PROTECTED, name, protected=True) for name in FILES}
    public = pull("", "index.html")
    if b'id="v70-family-spy-approved"' not in prior[FILES[0]] or b'id="v70-education-chart-set"' not in public:
        raise ValueError("Approved chart galleries were not found")
    if datetime.fromisoformat(new['asOf'].replace('Z','+00:00')) <= datetime.fromisoformat(json.loads(prior[FILES[1]])['asOf'].replace('Z','+00:00')):
        raise ValueError("Candidate is not newer than current Engineering")
    markup = prior[FILES[0]].decode()
    old_history = hist(markup)
    canonical = hist((CANDIDATE / FILES[0]).read_text())
    combined = {**canonical, 'rows': list({(r['date'],r['feedAsOf'],r['version']):r for r in old_history['rows']+canonical['rows']}.values())}
    next_page = embed_history(markup, combined)
    if HISTORY.sub(r'\1\3', markup) != HISTORY.sub(r'\1\3', next_page):
        raise ValueError("The patch would alter the page outside the history payload")
    OUT.mkdir(parents=True, exist_ok=False)
    for name,raw in zip(FILES,(next_page.encode(),new_raw)):
        (OUT/name).write_bytes(raw)
        (OUT/(name+'.before.sha')).write_text(digest(prior[name])+'\n')
    (OUT/'public.sha').write_text(digest(public)+'\n')
    print('Prepared formal Engineering feed and archive; charts and layout unchanged')


def verify():
    for name in FILES:
        pull(PROTECTED,name,denied=True)
        if pull(PROTECTED,name,protected=True)!=(OUT/name).read_bytes():
            raise ValueError(f"Protected readback mismatch: {name}")
    if digest(pull("", "index.html"))!=(OUT/'public.sha').read_text().strip():
        raise ValueError("Public Education changed unexpectedly")
    print('Engineering files match; still protected; Education unchanged')


if __name__ == '__main__':
    p=ArgumentParser()
    p.add_argument('mode',choices=['stage','verify'])
    {'stage':stage,'verify':verify}[p.parse_args().mode]()
