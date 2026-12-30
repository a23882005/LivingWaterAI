"""Verify actual email subjects/bodies without connecting to Gmail."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch, MagicMock

SOURCE = Path(__file__).resolve().parents[1] / "scripts/send_action_gmail_report.py"
spec = importlib.util.spec_from_file_location("gmail_report", SOURCE)
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


class ConclusionTests(unittest.TestCase):
    def test_removed_market_symbol_is_never_collected_or_reported(self):
        from scripts import ib_market_history_update as updater
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "symbols.txt"
            config.write_text("VT\nNATO.CN\nnato.cn\nNATO.L\n")
            self.assertEqual(updater.symbols(config), ["VT", "NATO.L"])
            config.unlink()
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"items": {
                "NATO.CN": {}, "VT": {}, "NATO.L": {}}}))
            for symbol in ("NATO.CN", "VT", "NATO.L"):
                (root / f"{symbol}.csv").write_text("Date,Close\n")
            summary = "\n".join(report.history_lines(root, "全球"))
            self.assertNotIn("NATO.CN", summary)
            self.assertIn("NATO.L", summary)
            self.assertNotIn("NATO.CN", "\n".join(report.family_market_lines(root)))
            archive = root.parent / (root.name + ".zip")
            self.addCleanup(archive.unlink, missing_ok=True)
            self.assertTrue(report.write_report_artifact(root, archive))
            with zipfile.ZipFile(archive) as zf:
                self.assertEqual(set(zf.namelist()), {"manifest.json", "VT.csv", "NATO.L.csv"})
                self.assertEqual(set(json.loads(zf.read("manifest.json"))["items"]), {"VT", "NATO.L"})

    def test_macro_audit_counts_a_duplicate_transport_field_only_once_as_an_indicator(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "18_macro_verification.json").write_text(json.dumps({
                "independent_indicators": {
                    "total": 2, "excluded_duplicate": "s03 (same VIX as m07)",
                    "summary": {"OK": 1, "STALE": 1, "MISSING": 0},
                },
                "items": {"m07": {"status": "OK"}, "s03": {"status": "OK"},
                          "m05": {"status": "STALE"}},
            }), encoding="utf-8")
            summary = "\n".join(report.make_summary(root, "V70 preflight"))
        self.assertIn("2 項獨立指標，3 個資料欄", summary)
        self.assertIn("s03 與 m07 使用同一筆 VIX", summary)
        self.assertIn("獨立指標狀態：OK=1, STALE=1", summary)
        self.assertIn("資料欄狀態：OK=2, STALE=1", summary)

    def test_rolling15_summary_reports_archive_coverage_without_claiming_deployment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'QA.json').write_text(json.dumps({'rolling15': {
                'windowStart':'2026-10-15', 'windowEnd':'2026-11-04', 'tradingDays':15,
                'validArchivedDays':13, 'missingDates':['2026-10-15','2026-10-22']}}))
            summary = '\n'.join(report.rolling15_lines(root))
            self.assertIn('13/15交易日', summary)
            self.assertIn('2026-10-22', summary)
            self.assertIn('美股休市自動跳過', summary)
            self.assertIn('研究參考', summary)
            self.assertNotIn('部署成功', summary)

    def render_email(self, conclusion, branch="family/example", event="workflow_dispatch", jobs=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "artifact"
            artifact.mkdir()
            env = {
                "SOURCE_RUN_NAME": "LivingWaterAI 11h Verified V70.3 Site Deploy",
                "SOURCE_RUN_ID": "test-run",
                "SOURCE_RUN_CREATED_AT": "2026-10-30T02:18:06Z",
                "SOURCE_RUN_UPDATED_AT": "2026-10-30T02:18:07Z",
                "SOURCE_RUN_EVENT": event,
                "SOURCE_RUN_HEAD_BRANCH": branch,
                "GMAIL_APP_PASSWORD": "test-only",
                "GITHUB_STEP_SUMMARY": str(root / "summary.md"),
            }
            if conclusion is not None:
                env["SOURCE_RUN_CONCLUSION"] = conclusion
            argv = ["report", "--artifact-dir", str(artifact)]
            if jobs is not None:
                source_jobs = root / "source-jobs.json"
                source_jobs.write_text(json.dumps(jobs), encoding="utf-8")
                argv.extend(["--source-jobs", str(source_jobs)])
            smtp = MagicMock()
            old_cwd = Path.cwd()
            try:
                os.chdir(root)
                with patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", argv), patch.object(report.smtplib, "SMTP_SSL", return_value=smtp) as connect, patch("builtins.print"):
                    report.main()
                if not connect.called:
                    return None
                message = smtp.__enter__.return_value.send_message.call_args.args[0]
                body = message.get_body(preferencelist=("plain",)).get_content()
                self.assertIn(body.strip(), (root / "summary.md").read_text())
                return str(message["Subject"]), body
            finally:
                os.chdir(old_cwd)

    def test_all_conclusions(self):
        cases = [("success", "成功摘要"), ("failure", "失敗警報"),
                 ("timed_out", "逾時警報"), ("skipped", "略過通知"),
                 ("cancelled", "取消通知"), ("neutral", "中性結果通知"),
                 ("action_required", "需要處理"), ("stale", "執行狀態過期"),
                 ("unexpected", "狀態待確認"), (None, "狀態待確認"),
                 ("", "狀態待確認")]
        for conclusion, label in cases:
            with self.subTest(conclusion=conclusion):
                subject, body = self.render_email(conclusion)
                self.assertIn(label, subject)
                self.assertIn("2026/10/30", subject)
                if conclusion != "failure":
                    self.assertNotIn("失敗警報", subject)
                if conclusion != "success":
                    self.assertNotIn("全步驟成功", body)
                    self.assertNotIn("實際資料與答案", body)
                if conclusion not in {"failure", "timed_out"}:
                    self.assertNotIn("修復方向", body)

    def test_skipped_development_branch_explains_guard(self):
        _, body = self.render_email("skipped")
        self.assertIn("符合部署保護條件", body)
        self.assertIn("family/example", body)
        self.assertNotIn("未取得 QA.json", body)

    def test_skipped_main_does_not_guess_branch_reason(self):
        _, body = self.render_email("skipped", "main")
        self.assertNotIn("符合部署保護條件", body)

    def test_expected_push_skip_does_not_send_but_scheduled_skip_does(self):
        self.assertIsNone(self.render_email("skipped", "main", event="push"))
        subject, _ = self.render_email("skipped", "main", event="schedule")
        self.assertIn("略過通知", subject)

    def test_failure_keeps_diagnostics(self):
        _, body = self.render_email("failure")
        self.assertIn("未取得 QA.json", body)
        self.assertIn("修復方向", body)

    def test_failure_lists_source_steps_even_when_qa_was_not_written(self):
        failed_step = "Validate 18 core plus 8 supplement inputs; build V70-3-27"
        jobs = [{"name": "build-and-deploy", "conclusion": "failure", "steps": [
            {"name": failed_step, "conclusion": "failure"},
            {"name": report.LIVE_READBACK_STEP, "conclusion": "skipped"},
        ]}]
        subject, body = self.render_email("failure", "main", event="push", jobs=jobs)
        self.assertIn("失敗警報", subject)
        self.assertIn("失敗步驟：" + failed_step, body)
        self.assertNotIn(report.LIVE_READBACK_STEP, body)

    def test_success_requires_actual_readback_evidence(self):
        _, body = self.render_email("success", "main", jobs=[
            {"name": "build-and-deploy", "conclusion": "skipped", "steps": []},
        ])
        self.assertIn("網站讀回：待核實", body)
        _, body = self.render_email("success", "main", jobs=[
            {"name": "build-and-deploy", "conclusion": "success", "steps": [
                {"name": report.LIVE_READBACK_STEP, "conclusion": "success"},
            ]},
        ])
        self.assertIn("Hostinger 首頁與 JSON 已通過線上驗證", body)


if __name__ == "__main__":
    unittest.main()
