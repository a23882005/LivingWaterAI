"""Regression for the optional W6 report classifications in an analysis result."""
import unittest

from test_w6_current_data import M, baseline


def classified_case():
    source, market, engine = baseline()
    binding = {key: engine[key] for key in ("client_id", "source_db_sha256", "run_id")}
    engine["report_asset_classifications"] = {**binding, "data_provenance": "SOURCE_BACKED",
        "source_reference": "isolation-fixture", "assets": {
            "VT": {"class_id": "S01", "source_reference": "fixture-vt"},
            "QQQ": {"class_id": "S02", "source_reference": "fixture-qqq"}}}
    return source, market, engine


class W6RadarTests(unittest.TestCase):
    def test_calculates_all_panels_before_digest(self):
        current = M.build_w6_current_data(*classified_case())
        radar = current["approved_radar"]
        self.assertEqual(radar["method"], "W6-GRADE-v1.0")
        self.assertEqual(set(radar["views"]), {"current_defense", "current_attack",
                                               "target_defense", "target_attack"})
        for view in radar["views"].values():
            self.assertEqual(len(view["levels"]), 6)
            self.assertTrue(all(type(level) is int and 1 <= level <= 6 for level in view["levels"]))
        self.assertEqual(M._sha({key: value for key, value in current.items() if key != "digest"}),
                         current["digest"])

    def test_requires_current_classifications(self):
        source, market, engine = classified_case()
        engine["report_asset_classifications"]["run_id"] = "earlier-run"
        with self.assertRaisesRegex(ValueError, "W6_REPORT_RADAR_CLASSIFICATION_SOURCE_INVALID"):
            M.build_w6_current_data(source, market, engine)

    def test_requires_classification_for_target_only_instrument(self):
        source, market, engine = classified_case()
        del engine["report_asset_classifications"]["assets"]["QQQ"]
        with self.assertRaisesRegex(ValueError, "W6_REPORT_RADAR_MISSING_ASSET_CLASS: QQQ"):
            M.build_w6_current_data(source, market, engine)
