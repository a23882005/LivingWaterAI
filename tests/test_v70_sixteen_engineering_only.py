import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.monthly_research import deploy_quarterly_overlay as deploy
from scripts.monthly_research.v70_sixteen_publication import NAMES


class ProtectedEngineeringRelease(unittest.TestCase):
    def test_protected_only_does_not_transform_education(self):
        original = b'<section id="v703-research-charts">unchanged</section>'
        markers = '<i id="v70-quarterly-monthly"></i><i id="v70-month-end-comparison"></i>'
        def copy(root, *_args, **_kw):
            folder = root / 'v70-research-charts'
            folder.mkdir(parents=True)
            for name in NAMES:
                (folder / name).write_bytes(b'synthetic')
        def get(_prefix, path, protected=False, denied=False):
            if denied:
                return None
            return original if path == 'index.html' else b'feed'
        def add_wall(page, _directory):
            return '<section id="v703-wallstreet-latest"></section>' + page
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / deploy.QUARTERLY_MONTHLY_OVERLAY).touch()
            with (patch.dict(os.environ, {'V70_ENGINEERING_ONLY':'true', 'V70_EDUCATION_WIDGET_ONLY':'false'}),
                  patch.object(deploy, 'QUARTERLY_RESEARCH_DIR', root),
                  patch.object(deploy, 'copy_research_charts', side_effect=copy),
                  patch.object(deploy, 'pull', side_effect=get),
                  patch.object(deploy, '_quarterly_chart_markup', return_value='<section id="v703-research-charts">'+markers+'</section>') as markup,
                  patch.object(deploy, 'show_latest_wallstreet_forecasts', side_effect=add_wall)):
                deploy.stage(root / 'build')
                self.assertEqual((root / 'build/education/index.html').read_bytes(), original)
                self.assertIn(b'v70-quarterly-monthly', (root / 'build/engineering/index.html').read_bytes())
                markup.assert_called_once()
                self.assertTrue(markup.call_args.kwargs['include_sixteen'])

    def test_no_release_without_complete_approved_chart_set(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / deploy.QUARTERLY_MONTHLY_OVERLAY).touch()
            with (patch.dict(os.environ, {'V70_ENGINEERING_ONLY':'true', 'V70_EDUCATION_WIDGET_ONLY':'false'}),
                  patch.object(deploy, 'QUARTERLY_RESEARCH_DIR', root),
                  patch.object(deploy, 'copy_research_charts'),
                  patch.object(deploy, 'pull') as pull):
                with self.assertRaisesRegex(ValueError, 'requires all 16'):
                    deploy.stage(root / 'build')
                pull.assert_not_called()
