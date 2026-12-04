"""End-to-end release rehearsal. Synthetic fixtures only; never contacts a provider."""
import csv
from datetime import date
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import build_daily_v703_site as builder
from scripts.monthly_research import v70_sixteen_input_producer as source
from scripts.monthly_research import v70_sixteen_publication as publication
from scripts.monthly_research.spy_tradingview_widget import education_layout
from scripts.monthly_research.v70_spy_forward_close import first_session, session_calendar


def csv_bytes(rows):
    f = io.StringIO(newline="")
    writer = csv.DictWriter(f, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return f.getvalue().encode()


def month(i):
    return date(2020 + i // 12, 1 + i % 12, 5).isoformat()


@unittest.skipUnless(os.environ.get("V70_CHART_E2E") == "1", "run explicitly with renderer and CJK font")
class RendererRelease(unittest.TestCase):
    def test_synthetic_release_end_to_end(self):
        fixture_date = date(2026, 12, 4)
        policy = {"spy_evidence": "synthetic-spy", "msafe_derived_evidence": "synthetic-msafe",
                  "msafe_method": "synthetic-method", "source_hosts": ["fixture.invalid"]}
        scores = [49 + i % 17 for i in range(82)]
        monthly = [{"snapshot_date": month(i), "health_score_neutral5_candidate": scores[i],
                    "slope_points_per_month": scores[i] - scores[i-1] if i else ""}
                   for i in range(82)]
        targets = [date.fromisoformat(month((i+1)*3)) for i in range(28)]
        calendar = session_calendar(targets)
        quarterly = []
        closes = []
        for i in range(28):
            matured = i < 27
            target = targets[i]
            session = first_session(calendar, target).isoformat()
            row = {"季度觀察交易日": month(i*3), "三個月目標日": target.isoformat(),
                   "後三個月取價交易日": session if matured else "",
                   "Macro-SaFe原始體質分_0至100": scores[i*3],
                   "Macro-SaFe季度微分_分數點每季": scores[i*3] - scores[(i-1)*3] if i else ""}
            for bank in ("高盛", "摩根大通", "摩根士丹利", "美國銀行", "瑞銀"):
                row[bank + "_原始隱含報酬_pct"] = i % 8 - 2
                row[bank + "_季度微分_百分點每季"] = (i % 8 - (i-1) % 8) if i else ""
            quarterly.append(row)
            if matured:
                closes.append({"date": session, "close": 310 + 9*i})
        base = "https://fixture.invalid/"
        data = {"monthly.csv": csv_bytes(monthly), "closes.csv": csv_bytes(closes)}
        mock_transport = {base + k: v for k, v in data.items()}
        mock_transport[base + "manifest"] = json.dumps({
            "schema": source.SOURCE_FORMAT, "as_of": fixture_date.isoformat(),
            "series": "SPY USD unadjusted close", "msafe_frequency": "monthly",
            **{k: policy[k] for k in ("spy_evidence", "msafe_derived_evidence", "msafe_method")},
            "files": {k: {"url": base+k, "sha256": sha256(v).hexdigest()} for k, v in data.items()},
        }).encode()
        from PIL import Image
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            q = root / source.QUARTERLY_FROM_REPO
            q.parent.mkdir(parents=True)
            q.write_bytes(csv_bytes(quarterly))
            out = root / "rendered"
            with (patch.object(publication, "rights", return_value=policy),
                  patch.object(publication, "ROOT", root),
                  patch.object(publication, "read_input", side_effect=lambda url, *_: mock_transport[url]) as fetch,
                  patch.dict(os.environ, {"V70_SIXTEEN_PRIVATE_MANIFEST_URL": base + "manifest"})):
                self.assertTrue(publication.prepare(
                    out, Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"), fixture_date))
                self.assertEqual(fetch.call_count, 3)
                bundle = publication.selected(out, fixture_date)
                self.assertEqual([p.name for p in sorted(out.glob("*.png"))], list(publication.NAMES))
                for name in publication.NAMES:
                    with Image.open(out / name) as image:
                        self.assertGreater(image.width, 2000)
                        image.verify()
                page = Path("系統工程/總經V70/V70-3-27_工程版_瀏覽統計候選版.html").read_text()
                with patch.object(publication, "selected", return_value=bundle):
                    engineering = builder._quarterly_chart_markup(page, include_sixteen=True)
                    education = education_layout(builder._quarterly_chart_markup(page))
                self.assertLess(engineering.index('id="v70-chart-16"'),
                                engineering.index('id="v70-sixteen-reading-guide"'))
                self.assertIn('id="v70-spy-education-comparison"', education)
                self.assertNotIn('id="v70-sixteen-gallery"', education)
                self.assertNotIn('v70-research-charts/chart-01.png', education)
