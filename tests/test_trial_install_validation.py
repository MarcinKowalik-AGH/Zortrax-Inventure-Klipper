"""Verify the installer transcript for simulated rejections and real test failures."""
from contextlib import redirect_stderr, redirect_stdout
from configparser import ConfigParser
import importlib.util
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('trial_installer', ROOT/'trial/install.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
from trial import maintenance, panel_config


class NozzleFirmwareTests(unittest.TestCase):
    def test_requires_flash_timer_resume_before_installing(self):
        constants = dict(INVENTURE_NOZZLE_OFFSETS_ABI=1, INVENTURE_NOZZLE_OFFSETS_BANKS_ABI=1)
        detected = dict(mcu_constants=constants)
        with self.assertRaisesRegex(ValueError, 'INVENTURE_NVM_TIMER_RESUME_ABI=1'):
            installer.require_nozzle_offset_mcu(detected)
        constants['INVENTURE_NVM_TIMER_RESUME_ABI'] = 1
        installer.require_nozzle_offset_mcu(detected)


class PowerLedActivationTests(unittest.TestCase):
    def test_existing_stock_high_migration_and_persistent_opt_out(self):
        body = (ROOT/'releases/rc-1.0/field-config'/panel_config.POWER_LED).read_text()
        main = Path('/config/inventure_model_trial.cfg')
        path = main.with_name(panel_config.POWER_LED)

        def update(previous, probe=None):
            staged = {}
            panel_config.update_power_led(main, staged, {path: previous.encode()}, probe)
            return staged.get(path.name, previous)

        enabled = update(body)
        self.assertIn('_INVENTURE_POWER_LED ACTION=', enabled)
        self.assertTrue(enabled.endswith(panel_config.LED_CONTROL_CONFIG))
        self.assertEqual(update(enabled), enabled)
        migrated = update(body + '\n' + panel_config.LED_PROBE_CONFIG)
        self.assertEqual(migrated, enabled)

        disabled = update(enabled, 'off')
        self.assertNotIn('[' + panel_config.LED_CONTROL + ']', disabled)
        self.assertEqual(update(disabled), disabled)
        self.assertEqual(update(disabled, 'on'), enabled)

    def test_preserves_an_operator_bound_output_and_edited_macro(self):
        body = ('[output_pin inventure_power_led]\npin: !PG13\nvalue: 0\n\n'
                '[gcode_macro INVENTURE_POWER_LED]\ngcode:\n    M117 Custom\n')
        main = Path('/config/inventure_model_trial.cfg')
        staged = {}
        panel_config.update_power_led(main, staged, {
            main.with_name(panel_config.POWER_LED): body.encode()})
        self.assertEqual(staged, {})

    def test_mcu_migrates_only_named_power_led_gpio_on_pg13(self):
        main = Path('/config/inventure_model_trial.cfg')
        path = main.with_name(panel_config.POWER_LED)
        template = (ROOT/'trial'/path.name).read_text()
        macro = template.removesuffix(panel_config.LED_CONTROL_CONFIG)
        for owner in ('[output_pin inventure_power_led]\npin: !mcu:PG13\nvalue: 0\n',
                      '[static_digital_output inventure_power_led_probe]\npins: PG13 # operator comment\n'):
            with self.subTest(owner=owner):
                staged = {}
                previous = macro + '\n' + owner
                panel_config.update_power_led(main, staged, {path: previous.encode()}, mcu_power_led=True)
                self.assertEqual(staged[path.name], template)
        previous = macro + '\n[output_pin inventure_power_led]\npin: PG4\nvalue: 1\n'
        staged = {}
        panel_config.update_power_led(main, staged, {path: previous.encode()}, mcu_power_led=True)
        self.assertEqual(staged, {})


class PowerLedRecoveryTests(unittest.TestCase):
    error = {'state': 'error', 'state_message': 'pin PG13 is reserved for inventure_power_led\nPrinter is halted'}

    def test_recognizes_only_the_pg13_startup_configuration_error(self):
        self.assertTrue(installer.power_led_startup_error(self.error))
        for other in (dict(self.error, state='shutdown'), dict(self.error, state='ready'),
                      dict(self.error, state_message='pin PG13 is reserved for something_else'),
                      dict(self.error, state_message='MCU error during connect'), {}):
            with self.subTest(info=other):
                self.assertFalse(installer.power_led_startup_error(other))

    def test_requires_mcu_identity_while_halted(self):
        mcu = {'mcu_version': 'R30 test', 'mcu_constants': {
            'INVENTURE_POWER_LED_ABI': 1, 'RESERVE_PINS_inventure_power_led': 'PG13'}}
        with patch.object(installer.base, 'api', return_value={'status': {'mcu': mcu}}) as api:
            self.assertIs(installer.power_led_recovery_mcu(self.error), mcu)
            api.assert_called_once_with('/printer/objects/query?mcu')
            with self.assertRaisesRegex(ValueError, 'state changed'):
                installer.power_led_recovery_mcu(dict(self.error, state='shutdown'))
            api.assert_called_once()
            mcu['mcu_constants'].pop('INVENTURE_POWER_LED_ABI')
            with self.assertRaisesRegex(ValueError, 'requires identification'):
                installer.power_led_recovery_mcu(self.error)


class CleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.installations = self.home/'inventure-installations'
        self.old = self.runtime(1)
        self.previous = self.runtime(2)
        self.current = self.runtime(3)
        self.referenced = self.runtime(4)
        self.other = self.runtime(5, managed=False)
        self.config = self.home/'inventure_model_trial.cfg'
        self.config.write_text('configured path: %s\n#*# SAVE_CONFIG retained\n' % self.referenced)
        self.dropin = self.home/'service.conf'
        self.dropin.write_text(installer.base.UNIT_MARKER+str(self.current/'klippy/klippy.py'))
        (self.current.parent/'previous-service.conf').write_text(
            installer.base.UNIT_MARKER+str(self.previous/'klippy/klippy.py'))
        self.warnings = ['Supplied path (%s/docs) for (docs) is invalid.' % path
                         for path in (self.old, self.previous, self.current)]
        self.warnings.append('unrelated warning')
        self.docs = None
        self.restarts = 0
        self.state = 'standby'
        self.live = dict(pid=19, argv=['python', str(self.current/'klippy/klippy.py'), str(self.config)],
                         host=self.current, config=self.config, info=dict(state='ready'))
        self.enterContext(patch.object(Path, 'home', return_value=self.home))
        self.enterContext(patch.object(installer.base, 'DROPIN', self.dropin))
        self.enterContext(patch.object(installer.base, 'discover', return_value=self.live))
        self.enterContext(patch.object(installer.base, 'api', side_effect=self.api))
        self.enterContext(patch.object(installer.base.updater, 'klipper_config_module'))
        self.enterContext(patch.object(installer.base.updater, 'running_moonraker_config', return_value=None))
        self.enterContext(patch.object(installer.base.layout, 'active_klipper', return_value=(None, [self.config])))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def runtime(self, stamp, managed=True):
        parent = self.installations/f'model-20261201T{stamp:012d}'
        runtime = parent/'model-runtime'
        (runtime/'klippy').mkdir(parents=True)
        (runtime/'klippy/klippy.py').write_text('Klippy of this trial\n')
        (parent/'offline-validation.log').write_text('Keep this validation record\n')
        (parent/'base-service.conf').write_text(installer.base.UNIT_MARKER+'base host\n')
        if managed:
            (runtime/installer.base.bootstrap.MANIFEST_NAME).write_text(json.dumps({
                'baseline_archive_sha256': installer.base.bootstrap.BASELINE_SHA256}))
        return runtime

    def api(self, endpoint, data=None):
        if endpoint == '/server/info':
            return dict(klippy_state='ready', warnings=self.warnings)
        if endpoint == '/server/files/roots':
            return [dict(name='docs', path=str(self.docs), permissions='r')] if self.docs else []
        if endpoint == '/server/restart':
            assert data == {} and (self.current/'docs/Inventure_Display.md').is_file()
            self.warnings = [warning for warning in self.warnings if maintenance.DOCS_WARNING not in warning]
            self.docs = self.current/'docs'
            self.restarts += 1
            return 'ok'
        if endpoint == '/printer/objects/query?print_stats=state&idle_timeout=state':
            return dict(status=dict(print_stats=dict(state=self.state), idle_timeout=dict(state='Ready')))
        raise AssertionError(endpoint)

    def test_repairs_root_and_archives_only_obsolete_runtime(self):
        before = self.config.read_bytes(), self.dropin.read_bytes()
        maintenance.clean_installation(installer.base, False)
        self.assertIn(str(self.old), self.output.getvalue())
        self.assertFalse((self.current/'docs').exists())
        self.assertTrue(self.old.is_dir())
        maintenance.clean_installation(installer.base, True)
        self.assertFalse(self.old.exists())
        self.assertTrue((self.old.parent/'offline-validation.log').is_file())
        with tarfile.open(self.old.with_suffix('.tar.gz')) as package:
            self.assertEqual(package.extractfile('model-runtime/klippy/klippy.py').read(),
                             b'Klippy of this trial\n')
        for path in (self.current, self.previous, self.referenced, self.other):
            self.assertTrue((path/'klippy/klippy.py').is_file())
        self.assertEqual((self.config.read_bytes(), self.dropin.read_bytes()), before)
        self.assertEqual(self.warnings, ['unrelated warning'])
        maintenance.clean_installation(installer.base, True)
        self.assertEqual(self.restarts, 1)

    def test_paused_print_leaves_disk_and_moonraker_intact(self):
        self.state = 'paused'
        with self.assertRaisesRegex(ValueError, 'printer idle'):
            maintenance.clean_installation(installer.base, True)
        self.assertFalse((self.current/'docs').exists())
        self.assertTrue(self.old.is_dir())
        self.assertEqual(self.restarts, 0)

    def test_purge_only_removes_archived_unreferenced_runtime(self):
        deletable = maintenance.archive_runtime(self.old, lambda: None)
        previous = maintenance.archive_runtime(self.previous, lambda: None)
        unrelated = maintenance.archive_runtime(self.other, lambda: None)
        before = self.config.read_bytes(), self.dropin.read_bytes()
        maintenance.clean_installation(installer.base, False, purge_archives=True)
        self.assertIn(str(deletable), self.output.getvalue())
        self.assertTrue(deletable.exists())
        self.state = 'paused'
        with self.assertRaisesRegex(ValueError, 'printer idle'):
            maintenance.clean_installation(installer.base, True, purge_archives=True)
        self.assertTrue(deletable.exists())
        self.state = 'standby'
        maintenance.clean_installation(installer.base, True, purge_archives=True)
        self.assertFalse(deletable.exists())
        for path in (previous, unrelated, self.current, self.referenced,
                     self.old.parent/'offline-validation.log'):
            self.assertTrue(path.exists())
        self.assertEqual((self.config.read_bytes(), self.dropin.read_bytes()), before)
        self.assertEqual(self.restarts, 0)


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
        (self.directory/'replay_nozzle_offsets.py').write_text("print('nozzle offsets replay executed')\n")
        (self.directory/'replay_mesh.py').write_text("print('mesh replay executed')\n")
        (self.directory/'replay_spool.py').write_text("print('spool replay executed')\n")
        (self.directory/'replay_motion.py').write_text("print('motion replay executed')\n")
        (self.directory/'replay_oled.py').write_text("print('OLED replay executed')\n")
        (self.directory/'replay_platform.py').write_text("print('platform replay executed')\n")
        (self.directory/'replay_panel.py').write_text("print('panel replay executed')\n")
        (self.directory/'replay_menu_partition.py').write_text("print('OEM/Klipper menu replay executed')\n")
        (self.directory/'replay_oem_maintenance.py').write_text("print('OEM maintenance replay executed')\n")

    def run_validation(self):
        installer.validate_offline(sys.executable, self.directory/'runtime',
                                   self.directory/'printer.cfg', self.directory)

    def test_simulated_rejection_is_recorded_with_a_pass_summary(self):
        (self.directory/'replay.py').write_text(
            "import logging\nlogging.error('injected cassette fault')\nprint('PASS injected fault')\n")
        self.run_validation()
        self.assertEqual(self.stdout.getvalue().count('PASS '), 11)
        self.assertIn('OEM/Klipper menu replay executed', self.log.read_text())
        self.assertIn('OEM maintenance replay executed', self.log.read_text())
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


class MotionConfigTests(unittest.TestCase):
    def test_installs_before_autosave_and_preserves_a_disconnected_custom_file(self):
        with tempfile.TemporaryDirectory() as temp:
            main = Path(temp)/'inventure_model_trial.cfg'
            tail = '#*# <---------------------- SAVE_CONFIG ---------------------->\n#*# [extruder]\n'
            body = '[printer]\nkinematics: corexy\n' + tail
            files = {main.name: body}
            parsed = ConfigParser()
            installer.motion_config_files(main, parsed, files)
            self.assertTrue(files[main.name].endswith(tail))
            self.assertEqual(files[main.name].count('[include inventure_motion.cfg]'), 1)
            self.assertIn('z_lift_speed: 20', files['inventure_motion.cfg'])
            self.assertIn('xy_travel_speed: 60', files['inventure_motion.cfg'])
            custom = '# Operator settings\n[inventure_travel]\nz_lift_speed: 6.25\n'
            main.with_name('inventure_motion.cfg').write_text(custom)
            files = {main.name: body}
            installer.motion_config_files(main, parsed, files)
            self.assertEqual(files['inventure_motion.cfg'], custom)

    def test_active_inline_or_included_settings_have_one_owner_on_upgrade(self):
        main = Path('/config/inventure_model_trial.cfg')
        parsed = ConfigParser()
        parsed.read_string('[inventure_travel]\nz_lift_speed: 6.25\n')
        for body in ('[include operator_motion.cfg]\n#*# SAVE_CONFIG retained\n',
                     '[inventure_travel]\nz_lift_speed: 6.25\n#*# SAVE_CONFIG retained\n'):
            files = {main.name: body}
            installer.motion_config_files(main, parsed, files)
            self.assertEqual(files, {main.name: body})


if __name__ == '__main__':
    unittest.main()
