import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from scripts.monthly_research import deploy_quarterly_overlay as d


class QuarterlyReleaseTests(unittest.TestCase):
    def test_only_existing_quarterly_section_may_change(self):
        page = 'before<section id="v703-research-charts">old</section>after'
        d.preserve_other_sections(page, page.replace("old", "new"))
        with self.assertRaisesRegex(ValueError, "outside"):
            d.preserve_other_sections(page, page.replace("before", "outside"))

    def test_latest_year_is_first_and_dated_archive_is_unchanged(self):
        import json
        old = ('<section id="v703-research-charts">quarter</section>'
               '<div id="v703-wallstreet-asof">統一比較 2026 年底目標</div><table><tbody id="v703-wallstreet-rows">'
               '<tr><td>摩根大通</td><td>8,000</td></tr></tbody></table>')
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            source = {"schema": "v70-quarterly-monthly-overlay-v1", "banks": {"jpm": {
                "target_date": "2027-12-31", "source_url": "https://finance.yahoo.com/source",
                "source_date": "2026-12-02", "points": "8200"
            }}}
            (directory/d.QUARTERLY_MONTHLY_OVERLAY).write_text(json.dumps(source))
            page = d.show_latest_wallstreet_forecasts(old, directory)
            self.assertLess(page.index("8,200"), page.index("8,000"))
            self.assertIn("2026 年底預測｜歷史對照", page)
            self.assertIn("2026-12-02", page)
            self.assertEqual(d.show_latest_wallstreet_forecasts(page, directory), page)
            d.preserve_other_sections(old, page)

    def test_readback_checks_both_and_never_changes_daily_feeds(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            assets = out / "shared/v70-research-charts"
            assets.mkdir(parents=True)
            for name in set(d.RESEARCH_CHARTS) | {d.QUARTERLY_CONSENSUS,d.QUARTERLY_DATA} | set(d.MONTHLY_PUBLIC):
                (assets/name).write_bytes(name.encode())
            for name in d.ROOTS:
                (out/name).mkdir()
                (out/name/"index.html").write_bytes(name.encode())
                (out/name/"daily-feed.sha").write_text(hashlib.sha256(b"live daily data").hexdigest())
            def pull(prefix, path, protected=False, denied=False):
                if denied:
                    return None
                if path in ("", "index.html"):
                    return b"engineering" if prefix else b"education"
                if path == "V70_macro_latest.json":
                    return b"live daily data"
                return path.split("/", 1)[1].encode()
            with patch.object(d, "pull", side_effect=pull) as get:
                d.verify_once(out)
                self.assertIn((("/v70-engineering", "index.html"), {"denied": True}),
                              [(c.args,c.kwargs) for c in get.call_args_list])
            with patch.object(d, "pull", side_effect=pull) as get:
                d.verify_once(out)
                self.assertIn((("", "v70-research-charts/v70_month_end.csv", False), {}), [(c.args,c.kwargs) for c in get.call_args_list])
            def corrupted(prefix, path, protected=False, denied=False):
                if path == "v70-research-charts/macro_raw.png" and prefix and not denied:
                    return b"old chart"
                return pull(prefix,path,protected,denied)
            with patch.object(d,"pull",side_effect=corrupted):
                with self.assertRaisesRegex(ValueError,"engineering quarterly asset differs"):
                    d.verify_once(out)


if __name__ == "__main__":
    unittest.main()
