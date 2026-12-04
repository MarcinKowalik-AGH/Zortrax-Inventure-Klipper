import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from trial import r30_mcu_probe


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('r30_kiauh', ROOT/'install-r30.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class KiauhInstallTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.config = self.root/'printer_data/config/printer.cfg'
        self.config.parent.mkdir(parents=True)
        self.gcodes = self.config.parent.parent/'gcodes'
        self.gcodes.mkdir()

    def test_stock_config_can_be_disconnected_and_use_stock_fluidd_include(self):
        stock = b'''[mcu]
serial: /dev/serial/by-id/<your-mcu-id>

[printer]
kinematics: none
max_velocity: 1000
max_accel: 1000

[include fluidd.cfg]
'''
        self.assertEqual(installer.stock_gcode_path(self.config, stock), self.gcodes)
        self.assertEqual(installer.stock_gcode_path(self.config, None), self.gcodes)
        with self.assertRaisesRegex(ValueError, 'already configured'):
            installer.stock_gcode_path(self.config, stock.replace(b'<your-mcu-id>', b'actual-board'))
        with self.assertRaisesRegex(ValueError, 'include custom.cfg'):
            installer.stock_gcode_path(self.config, stock + b'[include custom.cfg]\n')

    def test_moonraker_plan_retires_only_stock_updaters_without_rewriting_access(self):
        web = self.root/'fluidd'
        moon = self.config.with_name('moonraker.conf')
        auth = b'[authorization]\ntrusted_clients:\n  127.0.0.1\n  127.0.0.1\n'
        addon = b'[spoolman]\nserver: http://spoolman.local:7912\n'
        stock = ('[update_manager fluidd]\ntype: web\nrepo: fluidd-core/fluidd\npath: %s\n'
                 '[update_manager fluidd-config]\ntype: git_repo\n'
                 'origin: https://github.com/fluidd-core/fluidd-config.git\n' % web).encode()
        moon.write_bytes(auth+addon+stock)
        base = installer.base
        live = {'config': self.config}
        active = {'update_manager fluidd': {'path': str(web), 'type': 'web'}}
        with patch.object(base.updater, 'running_moonraker_config', return_value=moon), \
                patch.object(base, 'api', return_value={'config': active}):
            updates, _, retired = installer.moonraker_plan(live, [self.config], web)
            self.assertEqual(updates[moon], (auth+addon+stock, auth+addon))
            self.assertCountEqual(retired, ['update_manager fluidd', 'update_manager fluidd-config'])
            active['update_manager another'] = {'path': str(web), 'type': 'web'}
            with self.assertRaisesRegex(ValueError, 'already owns the Fluidd root'):
                installer.moonraker_plan(live, [self.config], web)
        self.assertEqual(moon.read_bytes(), auth+addon+stock)

    def test_field_calibration_requires_the_active_matching_pad(self):
        record = installer.field_calibration()[installer.PAD]
        self.assertEqual(json.loads(record)['prep'], 'RETRACT')
        pad = dict(status=0, revision=2, flags=5, px=-10954688, py=330469, pz=1636534)
        installer.require_field_pad(pad, record)
        for change in (dict(py=451562), dict(revision=0), dict(flags=11), dict(status=5)):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'active MCU PAD'):
                installer.require_field_pad(dict(pad, **change), record)

    def test_uart_probe_only_reads_and_checks_the_token(self):
        reader = Mock()
        parser = reader.get_msgparser.return_value
        parser.get_version_info.return_value = ('different', '')
        parser.get_constants.return_value = {}
        self.assertEqual(r30_mcu_probe.read_board(reader, installer.MCU_VERSIONS, False)['mcu_version'],
                         'different')
        reader.send_with_response.assert_not_called()
        parser.get_version_info.return_value = (installer.MCU_VERSION, '')
        reader.send_with_response.return_value = {'is_shutdown': 1}
        self.assertNotIn('board', r30_mcu_probe.read_board(reader, installer.MCU_VERSIONS, True))
        reader.send_with_response.assert_called_once_with('get_config', 'config')
        reader.send_with_response.reset_mock()
        reader.send_with_response.side_effect = [{'is_shutdown': 0}, {}, {}, {'token': 57}]
        with patch.object(r30_mcu_probe, 'randbits', return_value=57):
            self.assertEqual(r30_mcu_probe.read_board(reader, installer.MCU_VERSIONS, True)['pad']['token'], 57)
        self.assertEqual([call.args[0] for call in reader.send_with_response.call_args_list],
                         ['get_config', 'inventure_query', 'inventure_control action=0 mode=0',
                          'inventure_nozzle_offsets_query token=57'])
        reader.send_with_response.side_effect = [{'is_shutdown': 0}, {}, {}, {'token': 56}]
        with patch.object(r30_mcu_probe, 'randbits', return_value=57), \
                self.assertRaisesRegex(ValueError, 'did not match'):
            r30_mcu_probe.read_board(reader, installer.MCU_VERSIONS, True)

    def test_fluidd_site_adds_readable_asset_directories_and_keeps_local_config(self):
        web = installer.base.fluidd_web
        original, package = self.root/'fluidd', self.root/'package'
        for site in (original, package):
            site.mkdir()
            (site/'index.html').write_text('<title>Fluidd</title><script src="assets/main.js"></script>')
        (original/'config.json').write_text('{"local":true}')
        (package/web.MARKER).write_text(web.R30_TOOL_TAG)
        (package/'assets/new').mkdir(parents=True)
        (package/'assets/new/site.js').write_text('site')
        umask = os.umask(0o077)
        try:
            previous = web.deploy(package, original, web.R30_TOOL_TAG)
        finally:
            os.umask(umask)
        self.assertEqual((original/'assets/new').stat().st_mode & 0o777, 0o755)
        self.assertEqual((original/'config.json').read_text(), '{"local":true}')
        self.assertFalse((previous/web.MARKER).exists())
        self.assertTrue(web.same_build(package, original))


if __name__ == '__main__':
    unittest.main()
