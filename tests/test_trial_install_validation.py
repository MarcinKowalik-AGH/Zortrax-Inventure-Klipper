"""Verify the installer transcript for simulated rejections and real test failures."""
from contextlib import redirect_stderr, redirect_stdout
from configparser import ConfigParser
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


class InstalledCubeTests(unittest.TestCase):
    def test_verified_cubes_have_separate_paths_and_install_idempotently(self):
        with tempfile.TemporaryDirectory() as temp:
            gcodes = Path(temp)
            name = 'Inventure_R30_Kostka20_PLA_T0.gcode'
            uploaded = gcodes/name
            uploaded.write_bytes(b'')
            updates = installer.model_files(gcodes)
            self.assertNotIn(uploaded, updates)
            for path, (old, data) in updates.items():
                self.assertIsNone(old)
                path.parent.mkdir(parents=True, exist_ok=True)
                installer.base.updater.atomic_config_write(path, data, create=True)
            for tool, expected in enumerate(installer.CUBE_HASHES):
                body = (gcodes/'R30'/name.replace('T0', 'T%d' % tool)).read_bytes()
                self.assertEqual(installer.sha256(body).hexdigest(), expected)
                self.assertEqual(len(body), 222670)
            self.assertEqual(installer.model_files(gcodes), {})
            self.assertEqual(uploaded.read_bytes(), b'')
            (gcodes/'R30'/name).write_bytes(b'changed by operator')
            with self.assertRaisesRegex(ValueError, 'Existing G-code differs'):
                installer.model_files(gcodes)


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
        (self.directory/'replay_platform.py').write_text("print('platform replay executed')\n")
        (self.directory/'replay_panel.py').write_text("print('panel replay executed')\n")

    def run_validation(self):
        installer.validate_offline(sys.executable, self.directory/'runtime',
                                   self.directory/'printer.cfg', self.directory)

    def test_simulated_rejection_is_recorded_with_a_pass_summary(self):
        (self.directory/'replay.py').write_text(
            "import logging\nlogging.error('injected cassette fault')\nprint('PASS injected fault')\n")
        self.run_validation()
        self.assertEqual(self.stdout.getvalue().count('PASS '), 6)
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


class TemperatureInstallTests(unittest.TestCase):
    def test_includes_preserve_existing_settings_and_autosave(self):
        parsed = ConfigParser()
        parsed.add_section('temperature_sensor Host')
        with tempfile.TemporaryDirectory() as temp:
            main = Path(temp)/'inventure_model_trial.cfg'
            host = main.with_name('inventure_host_temperature.cfg')
            host.write_text('[temperature_sensor Host]\nsensor_type: temperature_host\nsensor_path: /cpu/temp\n')
            save = '#*# <---------------------- SAVE_CONFIG ---------------------->\n#*#'
            body = '[include operator_host.cfg]\n\n'+save
            for enable in (False, True):
                files, originals = {main.name: body}, {}
                installer.temperature_config_files(main, parsed, originals, files, enable)
                self.assertEqual(originals, {host: host.read_bytes()})
                self.assertNotIn(host.name, files)
                self.assertIn('inventure_mcu_temperature.cfg', files)
                self.assertEqual('[include inventure_mcu_temperature.cfg]' in files[main.name], enable)
                self.assertNotIn('[include inventure_host_temperature.cfg]', files[main.name])
                self.assertTrue(files[main.name].endswith(save))

    def test_requires_matching_die_telemetry_abi(self):
        constants = {'MCU': 'stm32f207xx'}
        with self.assertRaisesRegex(ValueError, 'INVENTURE_MCU_TEMPERATURE_ABI=1'):
            installer.require_temperature_mcu({'mcu_constants': constants})
        constants['INVENTURE_MCU_TEMPERATURE_ABI'] = 1
        installer.require_temperature_mcu({'mcu_constants': constants})


if __name__ == '__main__':
    unittest.main()
