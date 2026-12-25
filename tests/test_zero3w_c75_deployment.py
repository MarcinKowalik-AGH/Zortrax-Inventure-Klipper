import copy
import importlib.util
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('zero3w_c75', ROOT/'scripts/deploy_zero3w_c75.py')
deployment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deployment)
spec = importlib.util.spec_from_file_location('original_c75', ROOT/'install-r30.py')
factory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(factory)


class Zero3WC75DeploymentTest(unittest.TestCase):
    def status(self):
        fixture = json.loads((ROOT/'tests/fixtures/r30_oem_alignment_20261216.json').read_text())
        result = {key: fixture[key] for key in ('mcu_version', 'mcu_constants')}
        result.update(config={'is_shutdown': 0}, board={'armed': 0, 'fault': 0},
                      control={key: 0 for key in ('mode', 'armed', 'active', 'latched', 'fault', 'reject')})
        return result

    def test_published_dictionary_is_accepted_without_changing_original_installer(self):
        status = self.status()
        self.assertNotIn(deployment.MCU, factory.MCU_VERSIONS)
        deployment.idle_mcu(factory, status)
        self.assertNotIn(deployment.MCU, factory.MCU_VERSIONS)

    def test_other_versions_and_missing_capabilities_are_rejected(self):
        status = self.status()
        status['mcu_version'] = deployment.MCU[:-12]+'261eadb32c53'
        with self.assertRaises(ValueError):
            deployment.matched_mcu(factory, status)
        for key, value in (('INVENTURE_ALIGNMENT_STAGES_ABI', 2),
                           ('INVENTURE_POWER_LED_ABI', 0), ('INVENTURE_RGB_SCENE_ABI', 0),
                           ('INVENTURE_NATIVE_Z_UART_WINDOW_ABI', 0),
                           ('INVENTURE_NOZZLE_OFFSETS_BANKS_ABI', 0),
                           ('INVENTURE_NVM_TIMER_RESUME_ABI', 0), ('CLOCK_FREQ', 24000000)):
            status = self.status()
            status['mcu_constants'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                deployment.matched_mcu(factory, status)

    def test_active_or_faulted_board_is_rejected(self):
        for section in ('config', 'board', 'control'):
            for key in self.status()[section]:
                status = self.status()
                status[section][key] = 1
                with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                    deployment.idle_mcu(factory, status)

    def test_probe_uses_original_read_only_probe_with_exact_version_and_uart(self):
        with TemporaryDirectory() as name:
            directory = Path(name)
            args = SimpleNamespace(serial='/dev/ttyS2', baud=750000)
            response = subprocess.CompletedProcess([], 0, json.dumps(self.status()), '')
            with patch.object(deployment.subprocess, 'run', return_value=response) as run:
                deployment.probe(factory, '/env/python', directory/'runtime', args, directory)
            self.assertEqual(run.call_args.args[0], [
                '/env/python', str(factory.r30.HERE/'r30_mcu_probe.py'),
                str(directory/'runtime'), '/dev/ttyS2', '750000', deployment.MCU])
            self.assertEqual(json.loads((directory/'mcu-probe.log').read_text())['mcu_version'],
                             deployment.MCU)

    def test_ready_checks_actual_uart_mcu_and_shutdown(self):
        args = SimpleNamespace(serial='/dev/ttyS2', baud=750000)
        result = dict(firmware_restart_required=False, objects={
            'mcu': self.status(),
            'configfile': {'config': {'mcu': {'serial': '/dev/ttyS2', 'baud': '750000'}}}})
        with patch.object(factory.base, 'wait_ready', return_value=result):
            self.assertIs(deployment.ready(factory, Path('/runtime'), Path('/config'),
                                           args, Path('/observation')), result)
        for section, key, value in (('mcu', 'serial', '/dev/ttyS0'),
                                    ('mcu', 'baud', '115200'),
                                    ('result', 'firmware_restart_required', True)):
            wrong = copy.deepcopy(result)
            target = wrong if section == 'result' else wrong['objects']['configfile']['config']['mcu']
            target[key] = value
            with self.subTest(key=key), patch.object(factory.base, 'wait_ready', return_value=wrong), \
                    self.assertRaises(ValueError):
                deployment.ready(factory, Path('/runtime'), Path('/config'), args, Path('/observation'))

    def test_source_pin_and_clean_tree_are_required(self):
        with TemporaryDirectory() as name:
            source = Path(name)/'source'
            subprocess.run(['git', 'clone', '--quiet', '--shared', '--no-checkout',
                            str(ROOT), str(source)], check=True)
            subprocess.run(['git', '-C', str(source), 'checkout', '--quiet', '--detach',
                            deployment.SOURCE], check=True)
            deployment.unchanged_source(source)
            changed = source/'unexpected.py'
            changed.write_text('local change\n')
            with self.assertRaises(ValueError):
                deployment.unchanged_source(source)
            changed.unlink()
            subprocess.run(['git', '-C', str(source), 'checkout', '--quiet', '--detach',
                            deployment.SOURCE+'^'], check=True)
            with self.assertRaises(ValueError):
                deployment.unchanged_source(source)


if __name__ == '__main__':
    unittest.main()
