import json
from pathlib import Path
import re
import unittest

from scripts.build_daily_v703_site import _quarterly_chart_markup
from scripts.monthly_research.spy_tradingview_widget import (
    START, END, SYMBOL, SCRIPT_URL, widget_markup, restore_widget_after_education_projection,
)


class SpyWidgetTests(unittest.TestCase):
    def test_official_single_symbol_with_attribution(self):
        markup = widget_markup()
        config=json.loads(re.search(r"<script[^>]+>(.*?)</script>",markup,re.S)[1])
        self.assertEqual(config["symbols"],[["SPY", SYMBOL+"|1D"]])
        self.assertEqual(config["width"] if "width" in config else "100%","100%")
        self.assertIn(SCRIPT_URL,markup)
        self.assertIn("by TradingView",markup)
        self.assertNotIn(".csv",markup)

    def test_one_widget_for_each_edition_and_safe_rebuild(self):
        for file in ("系統工程/總經V70/教育版/V70-3-27-education-candidate.html",
                     "系統工程/總經V70/V70-3-27_工程版_瀏覽統計候選版.html"):
            first=_quarterly_chart_markup(Path(file).read_text(encoding="utf-8"))
            self.assertEqual(first.count('id="v70-spy-tradingview"'),1)
            self.assertEqual(first.count(SCRIPT_URL),1)
            self.assertEqual(_quarterly_chart_markup(first),first)
            mutated=first[:first.index(START)+len(START)]+'old generated widget DOM'+first[first.index(END):]
            self.assertEqual(restore_widget_after_education_projection(mutated),first)

    def test_reject_multiple_or_partial_widget(self):
        with self.assertRaises(ValueError):
            restore_widget_after_education_projection(widget_markup()*2)
        with self.assertRaises(ValueError):
            restore_widget_after_education_projection('<div id="v70-spy-tradingview"></div>')

    def test_education_comparison_is_full_width_and_does_not_duplicate_monthly_series(self):
        from scripts.monthly_research.spy_tradingview_widget import education_layout, MINI_SCRIPT_URL
        template=Path("系統工程/總經V70/教育版/V70-3-27-education-candidate.html").read_text(encoding="utf-8")
        model=_quarterly_chart_markup(template)
        page=education_layout(model)
        self.assertIn(SCRIPT_URL,model)
        self.assertNotIn(MINI_SCRIPT_URL,model)
        self.assertNotIn(SCRIPT_URL,page)
        self.assertEqual(page.count(MINI_SCRIPT_URL),1)
        self.assertIn('"dateRange":"12M"',page)
        self.assertEqual(page.count('src="v70-research-charts/macro_monthly.png"'),1)
        self.assertLess(page.index('id="v70-education-msafe-chart"'),page.index(MINI_SCRIPT_URL))
        self.assertIn('<details id="v70-legacy-quarterly-plots"',page)
        self.assertEqual(education_layout(page),page)
