"""The layout review CI runs after the suite, run here on a short chat: its window is made, each session is run
through the engine and each view captured. Needs a display."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from gi.repository import Gdk

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class LayoutReviewTests(unittest.TestCase):
    def test_the_layout_review_runs_to_its_report(self):
        with tempfile.TemporaryDirectory(prefix='tureen-layout-review-') as temporary:
            resource, output = Path(temporary) / 'tureen.gresource', Path(temporary) / 'screens'
            subprocess.run(['glib-compile-resources', str(ROOT / 'src/tureen.gresource.xml'),
                            '--sourcedir=' + str(ROOT / 'src'), '--target=' + str(resource)], check=True)
            result = subprocess.run([sys.executable, str(ROOT / 'tools/review_layout.py'), '--resource', str(resource),
                                     '--output', str(output), '--turns', '0'],
                                    cwd=ROOT, capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr[-4000:])
            report = json.loads((output / 'layout-report.json').read_text())
            self.assertEqual(len(report['captures']), 13)
            self.assertEqual(report['stored_turns'], 2)
            self.assertEqual(sorted(path.stem for path in output.glob('*.png')),
                             sorted(capture['name'] for capture in report['captures']))


if __name__ == '__main__':
    unittest.main()
