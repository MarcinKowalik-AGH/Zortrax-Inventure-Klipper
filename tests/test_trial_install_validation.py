"""Verify the installer transcript for simulated rejections and real test failures."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('trial_installer', ROOT/'trial/install.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class OfflineValidationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.log = self.directory/'offline-validation.log'
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.enterContext(patch.object(installer, 'HERE', self.directory))
        self.enterContext(redirect_stdout(self.stdout))
        self.enterContext(redirect_stderr(self.stderr))
        (self.directory/'validate.py').write_text("print('configuration loaded')\n")
        (self.directory/'replay_spool.py').write_text("print('spool replay executed')\n")
        (self.directory/'replay_oled.py').write_text("print('OLED replay executed')\n")

    def run_validation(self):
        installer.validate_offline(sys.executable, self.directory/'runtime',
                                   self.directory/'printer.cfg', self.directory)

    def test_simulated_rejection_is_recorded_with_a_pass_summary(self):
        (self.directory/'replay.py').write_text(
            "import logging\nlogging.error('injected cassette fault')\nprint('PASS injected fault')\n")
        self.run_validation()
        self.assertEqual(self.stdout.getvalue().count('PASS '), 4)
        self.assertNotIn('injected cassette fault', self.stdout.getvalue())
        self.assertEqual(self.stderr.getvalue(), '')
        self.assertIn(str(self.log), self.stdout.getvalue())
        self.assertIn('ERROR:root:injected cassette fault', self.log.read_text())
        self.assertIn('PASS injected fault', self.log.read_text())

    def test_failed_replay_reports_trace_and_stops_validation(self):
        (self.directory/'replay.py').write_text("raise AssertionError('unexpected motion')\n")
        with self.assertRaisesRegex(RuntimeError, 'Offline validation failed'):
            self.run_validation()
        self.assertEqual(self.stdout.getvalue().count('PASS '), 1)
        self.assertIn('FAIL Print start', self.stderr.getvalue())
        self.assertIn('AssertionError: unexpected motion', self.stderr.getvalue())
        log = self.log.read_text()
        self.assertIn('configuration loaded', log)
        self.assertIn('AssertionError: unexpected motion', log)
        self.assertNotIn('spool replay executed', log)


if __name__ == '__main__':
    unittest.main()
