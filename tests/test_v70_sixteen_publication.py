from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import re

from scripts.monthly_research import v70_sixteen_publication as v
from scripts import build_daily_v703_site as builder
from scripts.build_v70_education_results import graft_education_research
from scripts.monthly_research.spy_tradingview_widget import education_layout


class SixteenTests(unittest.TestCase):
    def test_permission_pending_never_reads_source(self):
        with patch.object(v,'read_input') as fetch, tempfile.TemporaryDirectory() as t:
            self.assertFalse(v.prepare(Path(t)/'must-not-create',Path('no-font'),date.today()))
            fetch.assert_not_called()
            self.assertFalse((Path(t)/'must-not-create').exists())
            with self.assertRaisesRegex(ValueError,'unlicensed'):
                v.selected(Path(t))

    def test_bad_hash_fails_closed(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            charts=[]
            for n in v.NAMES:
                b=b'\x89PNG\r\n\x1a\n'+n.encode()
                (p/n).write_bytes(b)
                charts.append(dict(name=n,title=n,sha256=sha256(b).hexdigest()))
            (p/'manifest.json').write_text(json.dumps({'charts':charts}))
            self.assertEqual(len(v.checked_charts(p)),16)
            (p/v.NAMES[-1]).write_bytes(b'not png')
            with self.assertRaisesRegex(ValueError,'hash or format'):
                v.checked_charts(p)

    def test_two_pages_exact_count_order_and_tail(self):
        charts=[dict(name=n,title='MSAFE月線／五家機構季線' if i>=15 else n) for i,n in enumerate(v.NAMES,1)]
        bundle=(Path('.'),charts)
        for path in ('系統工程/總經V70/教育版/V70-3-27-education-candidate.html','系統工程/總經V70/V70-3-27_工程版_瀏覽統計候選版.html'):
            original=Path(path).read_text(encoding='utf-8')
            def section(page):
                return page.split('<section id="v703-research-charts"',1)[1].split('</section>',1)[0]
            old=section(builder._quarterly_chart_markup(original))
            self.assertEqual(old.count('class="v70-zoom-chart"'),15)
            with patch.object(v,'selected',return_value=bundle):
                educational=section(education_layout(builder._quarterly_chart_markup(original)))
                self.assertIn('id="v70-spy-education-comparison"',educational)
                self.assertNotIn('id="v70-sixteen-gallery"',educational)
                rendered=section(builder._quarterly_chart_markup(original,include_sixteen=True))
            self.assertEqual(rendered.count('class="v70-zoom-chart"'),16)
            self.assertEqual(re.findall(r'<img src="v70-research-charts/(chart-\d+\.png)"',rendered),list(v.NAMES))
            self.assertEqual(rendered.count('<br>'),2)
            self.assertLess(rendered.index('id="v70-chart-16"'),rendered.index('id="v70-sixteen-reading-guide"'))
            self.assertEqual(rendered.count('id="v70-sixteen-reading-guide"'),1)

    def test_private_producer_builds_verified_bundle_without_upload(self):
        from scripts.monthly_research.v70_sixteen_input_producer import source_bundle, QUARTERLY_FROM_REPO
        now=date(2026,12,4)
        policy={"spy_evidence":"fixture-a","msafe_derived_evidence":"fixture-b","msafe_method":"fixture-c"}
        payloads={"monthly.csv":b"date,score\n","closes.csv":b"date,close\n"}
        urls={k:"https://fixture.invalid/"+k for k in payloads}
        manifest={"schema":"v70-sixteen-licensed-source-v1","series":"SPY USD unadjusted close",
                  "as_of":now.isoformat(),"msafe_frequency":"monthly","msafe_method":policy["msafe_method"],
                  **{k:policy[k] for k in ("spy_evidence","msafe_derived_evidence")},
                  "files":{k:{"url":url,"sha256":sha256(payloads[k]).hexdigest()} for k,url in urls.items()}}
        mapped={urls[k]:val for k,val in payloads.items()}
        root_url="https://fixture.invalid/manifest"
        mapped[root_url]=json.dumps(manifest).encode()
        with tempfile.TemporaryDirectory() as temp, patch.dict("os.environ",{"V70_SIXTEEN_PRIVATE_MANIFEST_URL":root_url}):
            root=Path(temp)
            q=root/QUARTERLY_FROM_REPO
            q.parent.mkdir(parents=True);q.write_bytes(b"test-quarterly-data")
            release=source_bundle(root,now,policy,mapped.__getitem__)
            parsed=root/"parsed";parsed.mkdir()
            self.assertEqual(v.unpack_checked(release,parsed,now,policy),now)
            self.assertEqual((parsed/"quarterly.csv").read_bytes(),b"test-quarterly-data")
            mapped[urls["closes.csv"]]=b"tampered"
            with self.assertRaisesRegex(ValueError,"hash mismatch"):
                source_bundle(root,now,policy,mapped.__getitem__)

    def test_education_projection_uses_only_education_section(self):
        public='<section id="v703-research-charts"><div id="v70-spy-education-comparison"></div></section>'
        engineering='<section id="v703-research-charts"><div id="v70-sixteen-gallery"></div></section>'
        self.assertEqual(graft_education_research('before'+engineering+'after', public),'before'+public+'after')
        with self.assertRaises(ValueError):
            graft_education_research(public,engineering)
