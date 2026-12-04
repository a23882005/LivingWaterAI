import importlib.util
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_daily_v703_site", ROOT / "scripts" / "build_daily_v703_site.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class ResearchChartMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_section = False
        self.images = []
        self.alts = []
        self.figures = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section" and attrs.get("id") == "v703-research-charts":
            self.in_section = True
        elif self.in_section and tag == "figure":
            self.figures += 1
        elif self.in_section and tag == "img":
            self.images.append(attrs.get("src"))
            self.alts.append(attrs.get("alt", ""))

    def handle_endtag(self, tag):
        if tag == "section" and self.in_section:
            self.in_section = False


class V703ResearchChartsTests(unittest.TestCase):
    def test_html_references_twelve_plots_and_overview_in_requested_order(self):
        page = (ROOT / "系統工程" / "總經V70" / "V70-3-27.html").read_text(encoding="utf-8")
        parser = ResearchChartMarkup()
        parser.feed(page)
        self.assertTrue(page.lstrip().startswith("<!DOCTYPE html>"))
        self.assertNotIn("# 最後修改日期時間", page[:200])
        self.assertNotIn("最後程式更新（台灣時間）", page)
        expected = [f"v70-research-charts/{name}" for name in builder.RESEARCH_CHARTS]
        has_month_end = 'id="v70-month-end-comparison"' in page
        monthly_prefix = ["v70-research-charts/macro_monthly.png",
                          "v70-research-charts/five_banks_month_end.png"] if has_month_end else []
        self.assertEqual(parser.figures, 13 + len(monthly_prefix))
        self.assertEqual(parser.images, monthly_prefix + expected)
        # The checked-in page may lag newly committed assets until automated publication.
        self.assertRegex(page, r"完整逐季數值表（\d+ 季）")
        self.assertIn("2026-10-01", page)
        self.assertIn("季度資料不插值成月資料", page)
        self.assertIn("五家機構微分上修數", page)
        self.assertIn("五家機構微分下修數", page)
        self.assertTrue(all("後三個月實際報酬" in alt for alt in parser.alts[len(monthly_prefix):]))
        self.assertTrue(all("實際報酬" not in alt for alt in parser.alts[:len(monthly_prefix)]))
        names = ("Macro-SaFe｜原始值", "高盛｜原始值", "美國銀行｜原始值", "摩根士丹利｜原始值", "瑞銀｜原始值", "摩根大通｜原始值")
        positions = [page.index(f"<figcaption class=\"text-sm font-semibold text-slate-100 mb-2\">{name}") for name in names]
        self.assertEqual(positions, sorted(positions))

    def test_builder_copies_all_pngs_and_both_source_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            output, monthly_ready = builder.copy_research_charts(Path(tmp) / "out")
            self.assertFalse(monthly_ready)
            expected = set(builder.RESEARCH_CHARTS) | {builder.QUARTERLY_DATA, builder.QUARTERLY_CONSENSUS}
            if (builder.QUARTERLY_RESEARCH_DIR / builder.MONTHLY_CSV).is_file():
                expected.update(builder.MONTHLY_PUBLIC)
            self.assertEqual({p.name for p in output.iterdir()}, expected)
            for name in builder.RESEARCH_CHARTS:
                self.assertEqual((output / name).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_markup_builds_full_quarter_table_with_na_and_preserves_no_monthly_interpolation(self):
        template = (ROOT / "系統工程" / "總經V70" / "V70-3-27.html").read_text(encoding="utf-8")
        rendered = builder._quarterly_chart_markup(template)
        has_month_end = (builder.QUARTERLY_RESEARCH_DIR / builder.MONTHLY_CSV).is_file()
        chart_section = rendered.split('<section id="v703-research-charts"', 1)[1].split("</section>", 1)[0]
        self.assertEqual(chart_section.count("<tbody>"), 1 + has_month_end)
        self.assertIn(">NA</td>", rendered)
        self.assertIn("季度資料不插值成月資料", rendered)
        self.assertTrue("尚無可刊登的後三個月報酬" in rendered or "目前各列均有後三個月報酬" in rendered)
        self.assertNotIn("五家機構偏多／偏空與動能上修／下修家數</h3>", rendered)
        self.assertNotIn(">後三個月取價交易日</th>", rendered)
        self.assertNotIn(">三個月目標日</th>", rendered)
        self.assertNotIn(">報酬成熟狀態</th>", rendered)
        self.assertIn('position:sticky;left:0;z-index:30;box-sizing:border-box;width:8rem;min-width:8rem;max-width:8rem;background-color:#1e293b;white-space:normal', rendered)
        self.assertIn('position:sticky;left:8rem;z-index:30;box-sizing:border-box;width:6rem;min-width:6rem;max-width:6rem;background-color:#1e293b;white-space:normal', rendered)
        self.assertIn('position:sticky;left:0;z-index:20;box-sizing:border-box;width:8rem;min-width:8rem;max-width:8rem;background-color:#0f172a', rendered)
        self.assertIn('position:sticky;left:8rem;z-index:20;box-sizing:border-box;width:6rem;min-width:6rem;max-width:6rem;background-color:#0f172a', rendered)
        self.assertIn("grid-cols-1 2xl:grid-cols-2", rendered)

    def test_monthly_source_coverage_is_rendered_without_changing_quarterly_history(self):
        import json
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            for name in (builder.QUARTERLY_DATA, builder.QUARTERLY_CONSENSUS):
                shutil.copyfile(builder.QUARTERLY_RESEARCH_DIR / name, stage / name)
            overlay = stage / builder.QUARTERLY_MONTHLY_OVERLAY
            overlay.write_text(json.dumps({
                "schema": "v70-quarterly-monthly-overlay-v1", "banks": {},
                "macro": {"date": "2026-12-01", "score": "60", "slope": "-2",
                          "kind": "monthly_original_method", "measured_count": 20,
                          "indicator_count": 22, "neutral_slots": ["m06", "s05"]}
            }), encoding="utf-8")
            view = builder._quarterly_chart_markup('<section id="v703-research-charts"></section>', stage)
            self.assertIn("實測 20/22 欄", view)
            self.assertIn("m06、s05 無正式測值", view)
            self.assertIn("季度資料不插值成月資料", view)

    def test_shared_chart_viewer_is_present_for_all_links_and_survives_education_repack(self):
        import re
        view = builder._quarterly_chart_markup('<section id="v703-research-charts"></section>')
        self.assertEqual(view.count('class="v70-zoom-chart"'),
                         15 if (builder.QUARTERLY_RESEARCH_DIR / builder.MONTHLY_CSV).is_file() else 13)
        self.assertEqual(view.count('id="v70-chart-zoom-script"'), 1)
        self.assertIn('<dialog id="v70-chart-zoom"', view)
        without_scripts = re.sub(r'<script\b[^>]*>.*?</script>', '', view, flags=re.S)
        from scripts.monthly_research.spy_tradingview_widget import restore_widget_after_education_projection
        restored = restore_widget_after_education_projection(builder.add_viewer_script(without_scripts))
        self.assertEqual(restored, view)
        self.assertEqual(builder.add_viewer_script(restored), restored)

    def test_deployment_upload_and_live_verification_cover_full_set(self):
        workflow = (ROOT / ".github" / "workflows" / "v703-site-deploy-1100.yml").read_text(encoding="utf-8")
        self.assertNotIn("build/site/v70-research-charts/*", workflow)
        self.assertNotIn("build/engineering-cap/v70-research-charts/*", workflow)
        self.assertIn("v70_release_contract.py carry-live", workflow)
        self.assertIn("v70_release_contract.py charts", workflow)
        self.assertIn("assert charts.count() == 16", workflow)
        self.assertIn('--html "系統工程/總經V70/教育版/V70-3-27-education-candidate.html" --out build/site', workflow)
        self.assertIn('--html "系統工程/總經V70/V70-3-27_工程版_瀏覽統計候選版.html" --out build/engineering', workflow)
        self.assertNotIn('build/site/v70-engineering.html,', workflow)
        self.assertIn('Engineering page is publicly accessible', workflow)


if __name__ == "__main__":
    unittest.main()
