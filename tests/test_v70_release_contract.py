import subprocess
import unittest
from unittest.mock import Mock
from scripts.v70_release_contract import ENGINE_LABEL, TITLE, carry, refresh, validate


def page(mode):
    edu = mode == "education"
    out = ['<section id="' + ("v703-research-charts" if edu else "v70-family-spy-approved") + '">']
    for i, title in enumerate(TITLE, 1):
        label = title.replace("五家", "<br>五家")
        path = f"approved/chart-{i:02d}.png"
        alt = title + ("" if edu else ENGINE_LABEL)
        prefix = "v70-edu-chart-" if edu else "v70-chart-"
        out.append(f'<figure id="{prefix}{i:02d}"><figcaption>{i:02d}｜{label}</figcaption>'
                   f'<a href="{path}"><img src="{path}" alt="{alt}"></a></figure>')
    if not edu:
        out.append('<div id="v70-sixteen-reading-guide">微分 三個月之後 實際收盤價 政策 戰爭 黑天鵝</div>')
    return "".join(out) + "</section>"


class Publication(unittest.TestCase):
    def test_approved_pair(self):
        for mode in ("education", "engineering"):
            validate(page(mode), mode)

    def test_daily_keeps_approved_gallery_not_legacy_widget(self):
        old = '<section id="v703-research-charts"><iframe>legacy</iframe></section>'
        for mode in ("education", "engineering"):
            source = page(mode)
            self.assertEqual(carry("<main>new scores" + old + "</main>", source, mode),
                             "<main>new scores" + source + "</main>")
            with self.assertRaises(ValueError):
                carry(old, old, mode)

    def test_reject_fallbacks_and_mixed_frequency(self):
        for mode, old, new in [
            ("education", "</section>", "<iframe>TradingView</iframe></section>"),
            ("education", "MSAFE季變化", "MSAFE月變化"),
            ("education", "chart-16.png", "chart-15.png"),
            ("education", "alt=", 'alt="SPY" data-alt='),
            ("engineering", ENGINE_LABEL, "DEMO"),
            ("engineering", "v70-sixteen-reading-guide", "old-guide"),
        ]:
            with self.subTest(mode=mode, former=old):
                with self.assertRaises(ValueError):
                    validate(page(mode).replace(old, new), mode)

    def test_transient_recovers(self):
        run = Mock(side_effect=[subprocess.CompletedProcess([], 1, "ReadTimeout"),
                                subprocess.CompletedProcess([], 1, "HTTP 503"),
                                subprocess.CompletedProcess([], 0, "OK")])
        wait = Mock()
        refresh(run, wait)
        self.assertEqual([c.args[0] for c in wait.call_args_list], [20, 40])

    def test_schema_error_not_retried(self):
        run = Mock(return_value=subprocess.CompletedProcess([], 1, "22/22 schema invalid"))
        wait = Mock()
        with self.assertRaises(SystemExit):
            refresh(run, wait)
        run.assert_called_once()
        wait.assert_not_called()

    def test_missing_stays_failed(self):
        run = Mock(return_value=subprocess.CompletedProcess([], 1, "HTTP 429"))
        with self.assertRaises(SystemExit):
            refresh(run, Mock())
        self.assertEqual(run.call_count, 3)
