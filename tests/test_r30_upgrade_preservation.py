"""Exercise R30 upgrade staging with real Klipper includes and file snapshots.

Only hardware/service discovery and the runtime build/validation are replaced.
Configuration parsing, migrations, include isolation and update planning use the
public installer and the pinned Klipper parser.
"""
from contextlib import redirect_stdout
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from inventure_bootstrap_config import _read_tree
from trial import install as installer


ROOT = Path(__file__).resolve().parents[1]


class R30UpgradePreservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Use the authenticated production parser, without compiling Klipper or
        # depending on another test's runtime directory.
        _, files, _ = installer.base.bootstrap._plan(ROOT)
        cls.parser_source = files['klippy/configfile.py'][0]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.config = self.home/'printer_data/config'/installer.MODEL_CONFIG
        shutil.copytree(ROOT/'releases/rc-1.0/field-config', self.config.parent)
        (self.config.parent.parent/'gcodes').mkdir()
        self.base_host = self.home/'klipper-inventure-r38.6'
        (self.base_host/'klippy').mkdir(parents=True)
        (self.base_host/'klippy/configfile.py').write_bytes(self.parser_source)
        self.module = installer.base.updater.klipper_config_module(self.base_host)
        self.old = self.home/'inventure-installations/model-original/model-runtime'
        self.old.mkdir(parents=True)
        (self.old.parent/'base-service.conf').write_text(installer.base.UNIT_MARKER+'[Service]\n')
        self.live = dict(pid=97, argv=[sys.executable, str(self.old/'klippy/klippy.py'), str(self.config)],
                         script_index=1, host=self.old, config=self.config, info=dict(state='ready'))
        self.enterContext(patch.object(Path, 'home', return_value=self.home))
        self.enterContext(patch.object(installer.base, 'discover', return_value=self.live))
        self.enterContext(patch.object(installer.base, 'idle_mcu', return_value=dict(mcu_constants={
            'MCU': 'stm32f207xx', 'INVENTURE_NATIVE_Z_UART_WINDOW_ABI': 1,
            'INVENTURE_MCU_TEMPERATURE_ABI': 1, 'INVENTURE_NOZZLE_OFFSETS_ABI': 1,
            'INVENTURE_NOZZLE_OFFSETS_BANKS_ABI': 1, 'INVENTURE_NVM_TIMER_RESUME_ABI': 1})))
        self.enterContext(patch.object(installer.base, 'require_mcu', return_value={
            'mcu_release': installer.base.MCU_XY_STEP_R30_DIR_RELEASE}))
        self.enterContext(patch.object(installer.base, 'api', return_value={'status': {'extruder1': {'target': 0}}}))
        self.enterContext(patch.object(installer.base.bootstrap, 'verify_host'))
        self.enterContext(patch.object(installer, 'stage_model_runtime', side_effect=lambda source, dest:
                                       shutil.copytree(source, dest)))
        self.validation = self.enterContext(patch.object(installer, 'validate_offline', side_effect=self.validate))
        self.unit = self.enterContext(patch.object(installer.base, 'validate_service_unit'))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.staged = None

    def validate(self, python, runtime, config, directory):
        parsed, files = _read_tree(self.module, config)
        self.assertTrue(all(path.is_relative_to(config.parent) for path in files))
        self.staged = config

    def run_upgrade(self):
        installer.install(False, False)
        self.validation.assert_called_once()
        self.unit.assert_called_once()
        self.assertIsNotNone(self.staged)
        return _read_tree(self.module, self.staged)[0]

    def snapshot(self):
        return {p.relative_to(self.config.parent): p.read_bytes()
                for p in self.config.parent.rglob('*') if p.is_file()}

    def test_absolute_include_staging_never_changes_live_configuration(self):
        main = self.config.read_text()
        base = self.config.with_name('inventure_model_base.cfg')
        self.config.write_text(main.replace('[include inventure_model_base.cfg]', '[include %s]' % base))
        original = self.snapshot()
        try:
            staged = self.run_upgrade()
        finally:
            self.assertEqual(self.snapshot(), original, 'Offline staging modified the live configuration')
        self.assertEqual(staged.getfloat('printer', 'max_velocity'), 60.)
        self.assertEqual(staged.getfloat('printer', 'max_z_velocity'), 20.)
        self.assertNotIn(str(self.config.parent), self.staged.read_text())

    def test_nested_motion_owner_is_migrated_without_losing_custom_options(self):
        base = self.config.with_name('inventure_model_base.cfg')
        nested = self.config.parent/'machine/motion.cfg'
        nested.parent.mkdir()
        text = base.read_text()
        start, end = text.index('[printer]'), text.index('[idle_timeout]')
        nested.write_text(text[start:end].replace('max_accel = 200', 'max_accel = 177'))
        base.write_text(text[:start]+'[include machine/motion.cfg]\n\n'+text[end:])
        original = self.snapshot()
        staged = self.run_upgrade()
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(staged.getfloat('printer', 'max_velocity'), 60.)
        self.assertEqual(staged.getfloat('printer', 'max_accel'), 177.)
        self.assertEqual(staged.getfloat('printer', 'max_z_velocity'), 20.)

    def test_upgrade_preserves_tuned_mesh_and_existing_service_files(self):
        for name in ('inventure_spool_load.cfg', 'inventure_platform_keys.cfg',
                     'inventure_nozzle_offsets.cfg'):
            path = self.config.with_name(name)
            path.write_text(path.read_text()+'\n# Operator annotation retained\n')
        mesh = self.config.with_name('inventure_pad_mesh.cfg')
        mesh.write_text(mesh.read_text().replace('max_bed_span: 0.8', 'max_bed_span: 0.6'))
        original = self.snapshot()
        staged = self.run_upgrade()
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(staged.getfloat('inventure_pad_mesh', 'max_bed_span'), .6)
        for name in ('inventure_spool_load.cfg', 'inventure_platform_keys.cfg',
                     'inventure_pad_mesh.cfg', 'inventure_nozzle_offsets.cfg'):
            self.assertEqual(self.staged.with_name(name).read_bytes(), original[Path(name)])
        marker = '#*# <---------------------- SAVE_CONFIG'
        self.assertEqual(self.staged.read_text().partition(marker)[2],
                         self.config.read_text().partition(marker)[2])

    def test_existing_service_files_keep_windows_newlines(self):
        service = self.config.with_name('inventure_spool_load.cfg')
        service.write_bytes(service.read_bytes().replace(b'\n', b'\r\n'))
        original = self.snapshot()
        self.run_upgrade()
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(self.staged.with_name(service.name).read_bytes(), original[Path(service.name)])

    def test_existing_absolute_service_include_is_not_added_a_second_time(self):
        service = self.config.with_name('inventure_spool_load.cfg')
        body = self.config.read_text().replace('[include inventure_spool_load.cfg]', '[include %s]' % service)
        self.config.write_text(body)
        original = self.snapshot()
        self.run_upgrade()
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(self.staged.read_text().count('[include inventure_spool_load.cfg]'), 1)
        report = installer.panel_config.audit(self.module, self.staged)
        self.assertEqual(report['repeated_includes'], [])

    def test_relocated_service_owners_keep_settings_and_macros_without_stock_duplicates(self):
        nested = self.config.parent/'services'
        nested.mkdir()
        moved = {}
        for index, name in enumerate(('inventure_spool_load.cfg', 'inventure_platform_keys.cfg',
                                      'inventure_pad_mesh.cfg', 'inventure_nozzle_offsets.cfg')):
            source = self.config.with_name(name)
            target = nested/('operator_%d.cfg' % index)
            text = source.read_text().replace('max_bed_span: 0.8', 'max_bed_span: 0.42')
            text = text.replace('PRINT_START {rawparams}', 'PRINT_START MESH=NONE {rawparams}')
            target.write_bytes(text.replace('\n', '\r\n').encode())
            source.unlink()
            self.config.write_text(self.config.read_text().replace(
                '[include %s]' % name, '[include services/%s]' % target.name))
            moved[name] = target.relative_to(self.config.parent)
        original = self.snapshot()
        staged = self.run_upgrade()
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(staged.getfloat('inventure_pad_mesh', 'max_bed_span'), .42)
        self.assertEqual(staged.get('gcode_macro START_PRINT', 'gcode').strip(),
                         'PRINT_START MESH=NONE {rawparams}')
        for name, relative in moved.items():
            self.assertFalse((self.staged.parent/name).exists(), name)
            self.assertNotIn('[include %s]' % name, self.staged.read_text())
            self.assertEqual((self.staged.parent/relative).read_bytes(), original[relative])
        report = installer.panel_config.audit(self.module, self.staged)
        self.assertFalse(any(row['section'] == 'inventure_pad_mesh'
                             for row in report['repeated_options']))
        marker = '#*# <---------------------- SAVE_CONFIG'
        self.assertEqual(self.staged.read_text().partition(marker)[2],
                         self.config.read_text().partition(marker)[2])

    def test_split_service_owners_add_only_missing_sections(self):
        source = self.config.with_name('inventure_pad_mesh.cfg')
        text = source.read_text().replace('max_bed_span: 0.8', 'max_bed_span: 0.42')
        macros_at = text.index('[gcode_macro BED_MESH]')
        nested = self.config.parent/'services'
        nested.mkdir()
        settings = nested/'mesh_settings.cfg'
        settings.write_text(text[:macros_at])
        macros = nested/'mesh_actions.cfg'
        macros.write_text('[gcode_macro START_PRINT]\ngcode:\n    PRINT_START MESH=NONE {rawparams}\n')
        source.unlink()
        self.config.write_text(self.config.read_text().replace(
            '[include inventure_pad_mesh.cfg]', '[include services/*.cfg]'))
        original = self.snapshot()
        staged = self.run_upgrade()
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(staged.getfloat('inventure_pad_mesh', 'max_bed_span'), .42)
        self.assertEqual(staged.get('gcode_macro START_PRINT', 'gcode').strip(),
                         'PRINT_START MESH=NONE {rawparams}')
        self.assertEqual(staged.get('gcode_macro BED_MESH', 'gcode').strip(),
                         'BED_MESH_CALIBRATE {rawparams}')
        added = self.module.ConfigFileReader().build_fileconfig(
            self.staged.with_name(source.name).read_text(), source.name)
        self.assertEqual(added.sections(), ['gcode_macro BED_MESH'])
        for path in (settings, macros):
            relative = path.relative_to(self.config.parent)
            self.assertEqual((self.staged.parent/relative).read_bytes(), original[relative])

    def install_boundaries(self, *, failure=False):
        """Use the real transaction and backups, replacing service/MCU edges."""
        dropin = self.home/'klipper.service.d/50-inventure-release.conf'
        dropin.parent.mkdir()
        before_unit = installer.base.UNIT_MARKER.encode()+b'[Service]\n# previous R30\n'
        dropin.write_bytes(before_unit)
        transaction = installer.base.InstallTransaction
        self.enterContext(patch.object(installer.base, 'InstallTransaction', side_effect=lambda *args, **kwargs:
                                       transaction(*args, dropin=dropin, **kwargs)))
        self.enterContext(patch.object(installer.base, 'db_read', return_value=dict(exists=False)))
        service = self.enterContext(patch.object(installer.base.updater, 'service'))
        self.enterContext(patch.object(installer.base, 'write_unit', side_effect=lambda data, directory, path:
                                       path.write_bytes(data)))
        self.enterContext(patch.object(installer.base, 'reload_units'))
        self.enterContext(patch.object(installer.base, 'wait_ready',
                                       side_effect=RuntimeError('injected startup failure') if failure else None,
                                       return_value={}))
        self.enterContext(patch.object(installer, 'require_running_features'))
        real_run = subprocess.run

        def commands(argv, **kwargs):
            if argv == ['sudo', '-v']:
                return subprocess.CompletedProcess(argv, 0)
            return real_run(argv, **kwargs)

        self.enterContext(patch.object(installer.subprocess, 'run', side_effect=commands))
        return dropin, before_unit, service

    def test_upgrade_activates_nested_migration_and_retains_operator_settings(self):
        base = self.config.with_name('inventure_model_base.cfg')
        nested = self.config.parent/'machine/motion.cfg'
        nested.parent.mkdir()
        body = base.read_text()
        start, end = body.index('[printer]'), body.index('[idle_timeout]')
        nested.write_text(body[start:end].replace('max_accel = 200', 'max_accel = 177'))
        base.write_text(body[:start]+'[include %s]\n\n' % nested+body[end:])
        dropin, old_unit, services = self.install_boundaries()
        original = self.snapshot()
        installer.install(True, False)
        active, _ = _read_tree(self.module, self.config)
        self.assertEqual(active.getfloat('printer', 'max_velocity'), 60.)
        self.assertEqual(active.getfloat('printer', 'max_accel'), 177.)
        self.assertEqual(active.getfloat('printer', 'max_z_velocity'), 20.)
        self.assertEqual(base.read_bytes(), original[Path(base.name)])
        self.assertNotEqual(dropin.read_bytes(), old_unit)
        self.assertEqual([call.args for call in services.call_args_list], [('stop',), ('start',)])

    def test_failed_upgrade_restores_previous_unit_and_every_live_config_byte(self):
        mesh = self.config.with_name('inventure_pad_mesh.cfg')
        mesh.write_text(mesh.read_text().replace('max_bed_span: 0.8', 'max_bed_span: 0.6'))
        original = self.snapshot()
        dropin, old_unit, services = self.install_boundaries(failure=True)
        with self.assertRaisesRegex(RuntimeError, 'injected startup failure'):
            installer.install(True, False)
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(dropin.read_bytes(), old_unit)
        self.assertEqual([call.args for call in services.call_args_list],
                         [('stop',), ('start',), ('stop',), ('start',)])
        self.assertFalse(any(path.is_file() for path in (self.config.parent.parent/'gcodes').rglob('*')))


if __name__ == '__main__':
    unittest.main()
