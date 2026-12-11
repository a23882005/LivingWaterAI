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
        validate(page("engineering").replace("chart-15.png", "chart-15-quarter.png")
                 .replace("chart-16.png", "chart-16-quarter.png"), "engineering")
        with self.assertRaises(ValueError):
            validate(page("education").replace("chart-15.png", "chart-15-quarter.png"), "education")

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

    def test_waits_for_official_hlw_workbook_then_accepts_new_quarter(self):
        pending = "ValueError: V703_HLW_RELEASE_PENDING: NY Fed workbook still ends at 2026-06-30"
        cutoff = "ValueError: V703_REFRESH_QA_BLOCKED: m06_rstar: quarterly data over 150 days"
        run = Mock(side_effect=[subprocess.CompletedProcess([], 1, pending),
                                subprocess.CompletedProcess([], 1, cutoff),
                                subprocess.CompletedProcess([], 0, "HLW_OFFICIAL_NEW_OBSERVATION 2026-09-30")])
        wait = Mock()
        refresh(run, wait)
        self.assertEqual([c.args[0] for c in wait.call_args_list], [120, 240])

    def test_hlw_wait_stops_with_no_validated_batch(self):
        run = Mock(return_value=subprocess.CompletedProcess([], 1, "ValueError: V703_HLW_RELEASE_PENDING: prior quarter"))
        wait = Mock()
        with self.assertRaisesRegex(SystemExit, "no validated new batch"):
            refresh(run, wait)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(wait.call_count, 2)

    def test_missing_stays_failed(self):
        run = Mock(return_value=subprocess.CompletedProcess([], 1, "HTTP 429"))
        with self.assertRaises(SystemExit):
            refresh(run, Mock())
        self.assertEqual(run.call_count, 3)


class OfficialRelease(unittest.TestCase):
    def test_catchup_cutoff_timezone_and_already_released(self):
        from datetime import datetime
        from scripts.v703_release_catchup import pending, targets
        row = {"observation_month": "2026-10", "publication_at_utc": "2026-11-06T13:30Z",
               "next_release_at_utc": "2026-12-04T08:30:00-05:00",
               "source_evidence": [1], "last_verified_at_utc": "2026-11-30T00:00Z"}
        cal = {"schema": "V70.3/monthly-official-release-calendar-v1",
               "items": {k: dict(row) for k in ("m18", "m19", "m20")}}
        due = targets(cal, datetime.fromisoformat("2026-12-04T13:47+00:00"))
        self.assertEqual(due["m18"][1], "2026-11")
        self.assertEqual(targets(cal, datetime.fromisoformat("2026-12-04T13:00+00:00")), {})
        self.assertEqual(targets(cal, datetime.fromisoformat("2026-12-04T19:31+00:00")), {})
        feed = {"schema": "V70.3/family-macro-feed-v3", "indicators": {
            k: {"status": "OK", "dataDate": "2026-11-01", "value": 0} for k in due}}
        self.assertEqual(pending(feed, due), {})
        feed["indicators"]["m18"]["dataDate"] = "2026-10-01"
        self.assertEqual(set(pending(feed, due)), {"m18"})


class DualEdition(unittest.TestCase):
    def test_monthly_gallery_projection_complies_with_both_contracts(self):
        from scripts.monthly_research.v70_dual_chart_release import gallery
        rows = [{"name": f"chart-{n:02d}.png", "title": title.replace("五家", "／五家")}
                for n, title in enumerate(TITLE, 1)]
        edu = gallery("education", "v70-sixteen-education-a123", rows)
        eng = gallery("engineering", "v70-sixteen-engineering-b123", rows)
        self.assertEqual(len(validate(edu, "education")), 16)
        self.assertEqual(len(validate(eng, "engineering")), 16)
        self.assertNotIn("SPY", edu)
        self.assertNotIn("engineering", edu)
        self.assertEqual(eng.count("v70-sixteen-reading-guide"), 1)


class WorkflowRegressions(unittest.TestCase):
    def test_only_one_ordinary_ci_trigger_and_no_pr_secret_readback(self):
        from pathlib import Path
        ci = Path(".github/workflows/v70-operational-contract-ci.yml").read_text()
        self.assertIn("  pull_request:", ci)
        self.assertNotIn("  push:", ci)
        self.assertIn("github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'", ci)
        
    def test_monthly_hold_is_not_a_release_and_receipt_names_match(self):
        from pathlib import Path
        upstream = Path(".github/workflows/v70-quarterly-research-monthly.yml").read_text()
        deploy = Path(".github/workflows/v70-quarterly-live-patch.yml").read_text()
        self.assertIn("steps.source_gate.outputs.ready == 'true'", upstream)
        self.assertLess(upstream.index("id: source_gate"), upstream.index("gh workflow run"))
        name = "Record both original sites verified for this quarterly release"
        self.assertIn('select(.name == "' + name + '" and .conclusion == "success")', upstream)
        self.assertIn("- name: " + name, deploy)
        self.assertIn("v70_dual_chart_release verify", deploy)
        
    def test_mailer_only_reports_default_production_branch(self):
        from pathlib import Path
        mail = Path(".github/workflows/email-action-results.yml").read_text()
        events = mail.split("  workflow_run:", 1)[1].split("permissions:", 1)[0]
        self.assertIn("branches: [main]", events)
        self.assertIn("types: [completed]", events)
        self.assertIn("github.event.workflow_run.head_repository.full_name == github.repository", mail)
        self.assertIn("SOURCE_RUN_PATH:", mail)


class SourceObservationAudit(unittest.TestCase):
    @staticmethod
    def rows():
        dates = [(y, m) for y in range(2020, 2027) for m in range(1, 13) if (y, m) <= (2026, 11)]
        return [
            f"{y:04d}-{m:02d}-05,method-a,50,{('0' if i else 'NA')}"
            for i, (y, m) in enumerate(dates)
        ]

    @staticmethod
    def audit(rows):
        from datetime import date
        from scripts.monthly_research.v70_sixteen_input_producer import audit_monthly
        header = "snapshot_date,scoring_version,health_score_neutral5_candidate,slope_points_per_month\n"
        return audit_monthly((header + "\n".join(rows)).encode(),
                             date(2026, 12, 3), date(2026, 12, 4), "method-a")

    def test_november_snapshot_can_be_published_in_early_december(self):
        self.assertEqual(self.audit(self.rows()), "2026-11-05")

    def test_fresh_manifest_does_not_make_october_rows_current(self):
        with self.assertRaisesRegex(ValueError, "actual last monthly observation is stale"):
            self.audit(self.rows()[:-1])

    def test_same_frequency_does_not_make_a_different_method_or_fake_delta_valid(self):
        good = self.rows()
        for bad in ["2026-11-05,other,50,0", "2026-11-30,method-a,50,0", "2026-11-05,method-a,50,1"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.audit(good[:-1] + [bad])
