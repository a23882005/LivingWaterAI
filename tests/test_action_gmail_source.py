import unittest
from scripts.action_gmail_source import DEPLOY_NAME, DEPLOY_PATH, select_source


class GmailSourceTests(unittest.TestCase):
    def test_incident_title_for_skipped_deploy(self):
        self.assertEqual(select_source("V70.3 verified site deploy", DEPLOY_PATH, "47288833015"),
                         (DEPLOY_NAME, "v70-3-27-qa-47288833015"))

    def test_renamed_and_tagged_deploy(self):
        self.assertEqual(select_source("future display title", DEPLOY_PATH + "@refs/heads/main", "24"),
                         (DEPLOY_NAME, "v70-3-27-qa-24"))

    def test_preserve_known_sources(self):
        self.assertEqual(select_source("LivingWaterAI V70.3 09h Preflight 18 Macro", "", "24")[1],
                         "macro18-09h-24")

    def test_unrecognized_title_or_spoofed_path_rejected(self):
        with self.assertRaises(ValueError):
            select_source("V70.3 verified site deploy", ".github/workflows/other.yml", "24")
        with self.assertRaises(ValueError):
            select_source(DEPLOY_NAME, ".github/workflows/other.yml", "24")
        with self.assertRaises(ValueError):
            select_source(DEPLOY_NAME, DEPLOY_PATH, "24\nname=injected")

    def test_legacy_event_without_path_can_use_the_observed_alias(self):
        self.assertEqual(select_source("V70.3 verified site deploy", "", "24")[1], "v70-3-27-qa-24")

    def test_legacy_event_without_path_can_still_use_declared_name(self):
        self.assertEqual(select_source(DEPLOY_NAME, "", "24")[1], "v70-3-27-qa-24")
