"""Exercise the real installation transaction without contacting a printer.

Configuration backups, atomic writes and Fluidd directory exchanges use real
temporary files.  Only service/process introspection and HTTP boundaries are
replaced; the dashboard and readiness checks execute their production code.
"""
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import urllib.error


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('test_new_host_installer', ROOT/'install-new-host.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def mcu_identity():
    return dict(mcu_version='test-R16', mcu_constants={
        'INVENTURE_MCU_RELEASE': installer.MCU_RELEASE,
        'INVENTURE_NATIVE_XY_HANDOFF_ABI': 1,
        'INVENTURE_NATIVE_Z_CLEARANCE_ABI': 1,
    })


def r24_mcu_identity():
    constants=mcu_identity()['mcu_constants']
    constants.update(INVENTURE_MCU_RELEASE='RC8-CONTROL-R7-HOME-R24-OLED',
        INVENTURE_NATIVE_HELD_SERVICE_ABI=1,INVENTURE_NATIVE_SERVICE_HANDOFF_ABI=1,
        INVENTURE_NATIVE_THERMAL_PROFILE_ABI=1,INVENTURE_FAULT_REASON_ABI=1,
        INVENTURE_SCHEDULER_ABI=1,INVENTURE_SCHEDULER_NATIVE_HZ=10000,
        INVENTURE_SCHEDULER_SERVICE_HZ=20000,INVENTURE_SCHEDULER_GUARD_MS=10,
        INVENTURE_SERVICE_NATIVE_SPLIT_ABI=1,INVENTURE_POLICY_STATUS_ABI=1,
        INVENTURE_DISPLAY_ERROR_ABI=1,INVENTURE_LOCAL_OLED_ANIMATION_ABI=1,
        INVENTURE_LOCAL_OLED_NATIVE_GRAY4=1,INVENTURE_LOCAL_SPLASH_ABI=1,
        INVENTURE_OLED_HOSTLINK_TIMEOUT_MS=1500)
    return dict(mcu_version='r24',mcu_constants=constants)


class PureGuardsTests(unittest.TestCase):
    def test_hotend_preflight_refuses_pending_refit_and_active_service(self):
        for state, reason in (({'refit_needed': 'T0'}, 'T0 nozzle and cover'),
                              ({'id': 'run', 'refit_needed': None}, 'active hotend')):
            with self.subTest(state=state), self.assertRaisesRegex(ValueError, reason):
                installer.check_hotend_service({'hotend_maintenance': state})
        installer.check_hotend_service({'hotend_maintenance': {'phase': 'cancelled', 'refit_needed': None}})

    def test_previous_host_refit_check_requires_the_current_response(self):
        prefix = '// INVENTURE_HOTEND_MAINTENANCE '
        for reply, reason in ((None, 'Unable to verify'), ('T1', 'T1 nozzle and cover')):
            with self.subTest(reply=reply):
                rows = [{'type': 'response', 'message': prefix + '{"refit_needed": null}'}]

                def api(endpoint, data=None):
                    if data is not None:
                        rows.append({'type': 'command', 'message': data['script']})
                        if reply:
                            rows.append({'type': 'response', 'message': prefix + json.dumps({'refit_needed': reply})})
                        return 'ok'
                    return {'gcode_store': rows}

                with patch.object(installer, 'api', api), patch.object(installer.time, 'sleep'), self.assertRaisesRegex(
                        ValueError, reason):
                    installer.check_hotend_service({'phase': 'hotend_cancelled'})

    def test_reuse_compiled_helper_requires_identical_verified_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            old,new=Path(temp)/'old',Path(temp)/'new'
            entries={'klippy/chelper/a.c':b'void a(void){}',
                     'klippy/chelper/__init__.py':b'# compiler inputs\n'}
            metadata={'files':{n:dict(sha256=sha256(data).hexdigest(),mode=0o644) for n,data in entries.items()}}
            for root in (old,new):
                for path,data in entries.items():
                    (root/path).parent.mkdir(parents=True,exist_ok=True);(root/path).write_bytes(data)
                (root/installer.bootstrap.MANIFEST_NAME).write_text(json.dumps(metadata))
            source=old/'klippy/chelper/c_helper.so';source.write_bytes(b'\x7fELFfixture never loaded')
            receipt=installer.reuse_generated_helper(old,new)
            target=new/'klippy/chelper/c_helper.so'
            self.assertEqual(target.read_bytes(),source.read_bytes())
            self.assertGreaterEqual(target.stat().st_mtime_ns,(new/'klippy/chelper/a.c').stat().st_mtime_ns)
            self.assertEqual(receipt['sha256'],sha256(source.read_bytes()).hexdigest())
            target.unlink();(new/'klippy/chelper/a.c').write_text('changed')
            with self.assertRaisesRegex(ValueError,'source changed'):
                installer.reuse_generated_helper(old,new)
            self.assertFalse(target.exists())
            (new/'klippy/chelper/a.c').write_bytes(entries['klippy/chelper/a.c'])
            altered=deepcopy(metadata);altered['files']['klippy/chelper/a.c']['sha256']='0'*64
            (new/installer.bootstrap.MANIFEST_NAME).write_text(json.dumps(altered))
            self.assertIsNone(installer.reuse_generated_helper(old,new))
            self.assertFalse(target.exists())

    def test_systemd_arguments_preserve_spaces_quotes_expansions_and_empty_args(self):
        data = installer.unit_text([
            '/home/klipper/python env/bin/python', '-B', '/host%R/klippy.py',
            '/config/printer "lab".cfg', r'/tmp/l\og$HOME.log', '',
        ]).decode()
        self.assertEqual(data, installer.UNIT_MARKER + '[Service]\nExecStart=\n'
            'ExecStart="/home/klipper/python env/bin/python" "-B" "/host%%R/klippy.py" '
            '"/config/printer \\"lab\\".cfg" "/tmp/l\\\\og$$HOME.log" ""\n')
        for argv in ([], ['python3'], ['/python', 'bad\narg'], ['/python', 'bad\x00arg'],
                     ['/python', 'bad\targ'], ['/python', 'bad\x7farg']):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                installer.unit_text(argv)

    def test_working_directory_refuses_ambiguous_paths_before_service_changes(self):
        for value in ('relative/host', '/host\nextra', '/host\t', '/host ', '/host\\name'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                installer.unit_text([sys.executable], working_directory=value)

    def test_missing_systemd_parser_refuses_activation(self):
        with patch.object(installer.shutil, 'which', return_value=None), \
             self.assertRaisesRegex(ValueError, 'systemd-analyze is required'):
            installer.validate_service_unit(b'', Path('/unused'))

    def test_daemon_reload_requires_systemd_readback(self):
        for state in ('no', 'yes', ''):
            result = subprocess.CompletedProcess([], 0, stdout=state+'\n')
            with self.subTest(state=state), patch.object(installer.subprocess, 'run', return_value=result) as run:
                if state == 'no':
                    installer.reload_units()
                else:
                    with self.assertRaisesRegex(ValueError, 'not accepted'):
                        installer.reload_units()
                self.assertEqual(run.call_args_list[0].args[0], ['sudo', '--', 'systemctl', 'daemon-reload'])
                self.assertEqual(run.call_args_list[1].args[0],
                    ['systemctl', 'show', 'klipper.service', '--property=NeedDaemonReload', '--value'])

    def test_r17_native_service_handoff_capability_checked_without_disabling_r16(self):
        legacy = mcu_identity()
        self.assertEqual(installer.require_mcu(legacy)['native_service_handoff_abi'], 0)
        modern = deepcopy(legacy)
        modern['mcu_constants']['INVENTURE_MCU_RELEASE'] = installer.MCU_SERVICE_HANDOFF_RELEASE
        modern['mcu_constants']['INVENTURE_NATIVE_SERVICE_HANDOFF_ABI'] = 1
        self.assertEqual(installer.require_mcu(modern)['native_service_handoff_abi'], 1)
        modern['mcu_constants']['INVENTURE_NATIVE_SERVICE_HANDOFF_ABI'] = 0
        with self.assertRaisesRegex(ValueError, 'R17'):
            installer.require_mcu(modern)

    def test_r18_requires_independent_native_thermal_profile_and_fault_reason(self):
        modern = mcu_identity()
        modern['mcu_constants']['INVENTURE_MCU_RELEASE'] = installer.MCU_NATIVE_PROFILE_RELEASE
        modern['mcu_constants']['INVENTURE_NATIVE_SERVICE_HANDOFF_ABI'] = 1
        modern['mcu_constants']['INVENTURE_NATIVE_THERMAL_PROFILE_ABI'] = 1
        modern['mcu_constants']['INVENTURE_FAULT_REASON_ABI'] = 1
        self.assertEqual(installer.require_mcu(modern)['native_thermal_profile_abi'], 1)
        for key in ('INVENTURE_NATIVE_THERMAL_PROFILE_ABI', 'INVENTURE_FAULT_REASON_ABI'):
            broken = deepcopy(modern)
            broken['mcu_constants'].pop(key)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                installer.require_mcu(broken)

    def test_r23_display_requires_its_caps_and_all_r22_safety_caps(self):
        modern=mcu_identity()
        modern['mcu_constants'].update(
            INVENTURE_MCU_RELEASE=installer.MCU_DISPLAY_RELEASE,
            INVENTURE_NATIVE_SERVICE_HANDOFF_ABI=1,
            INVENTURE_NATIVE_THERMAL_PROFILE_ABI=1,INVENTURE_FAULT_REASON_ABI=1,
            INVENTURE_SCHEDULER_ABI=1,INVENTURE_SCHEDULER_NATIVE_HZ=10000,
            INVENTURE_SCHEDULER_SERVICE_HZ=20000,INVENTURE_SCHEDULER_GUARD_MS=10,
            INVENTURE_SERVICE_NATIVE_SPLIT_ABI=1,INVENTURE_POLICY_STATUS_ABI=1,
            INVENTURE_DISPLAY_ERROR_ABI=1,INVENTURE_LOCAL_OLED_ANIMATION_ABI=1,
            INVENTURE_LOCAL_OLED_NATIVE_GRAY4=1,INVENTURE_LOCAL_SPLASH_ABI=1,
            INVENTURE_OLED_HOSTLINK_TIMEOUT_MS=1500)
        self.assertEqual(installer.require_mcu(modern)['mcu_release'],installer.MCU_DISPLAY_RELEASE)
        for key in ('INVENTURE_SERVICE_NATIVE_SPLIT_ABI','INVENTURE_POLICY_STATUS_ABI',
                    'INVENTURE_NATIVE_SERVICE_HANDOFF_ABI','INVENTURE_DISPLAY_ERROR_ABI',
                    'INVENTURE_LOCAL_OLED_ANIMATION_ABI','INVENTURE_LOCAL_OLED_NATIVE_GRAY4',
                    'INVENTURE_LOCAL_SPLASH_ABI','INVENTURE_OLED_HOSTLINK_TIMEOUT_MS'):
            broken=deepcopy(modern);broken['mcu_constants'].pop(key)
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,key):
                installer.require_mcu(broken)

    def test_r22_service_native_policy_abi_required_and_r21_remains_compatible(self):
        modern = mcu_identity()
        modern['mcu_constants']['INVENTURE_MCU_RELEASE'] = installer.MCU_SAFETY_POLICY_RELEASE
        modern['mcu_constants'].update(
            INVENTURE_NATIVE_SERVICE_HANDOFF_ABI=1,
            INVENTURE_NATIVE_THERMAL_PROFILE_ABI=1,
            INVENTURE_FAULT_REASON_ABI=1,
            INVENTURE_SCHEDULER_ABI=1,
            INVENTURE_SCHEDULER_NATIVE_HZ=10000,
            INVENTURE_SCHEDULER_SERVICE_HZ=20000,
            INVENTURE_SCHEDULER_GUARD_MS=10,
            INVENTURE_SERVICE_NATIVE_SPLIT_ABI=1,
            INVENTURE_POLICY_STATUS_ABI=1)
        profile=installer.require_mcu(modern)
        self.assertEqual(profile['service_native_split_abi'],1)
        self.assertEqual(profile['policy_status_abi'],1)
        for key in ('INVENTURE_SERVICE_NATIVE_SPLIT_ABI','INVENTURE_POLICY_STATUS_ABI'):
            broken = deepcopy(modern)
            broken['mcu_constants'].pop(key)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,key):
                installer.require_mcu(broken)
        predecessor=deepcopy(modern)
        predecessor['mcu_constants']['INVENTURE_MCU_RELEASE']=installer.MCU_SCHEDULER_RELEASE
        predecessor['mcu_constants'].pop('INVENTURE_SERVICE_NATIVE_SPLIT_ABI')
        predecessor['mcu_constants'].pop('INVENTURE_POLICY_STATUS_ABI')
        self.assertEqual(installer.require_mcu(predecessor)['policy_status_abi'],0)

    def test_r21_scheduler_release_requires_scheduler_abi_and_clock_profiles(self):
        modern = mcu_identity()
        modern['mcu_constants']['INVENTURE_MCU_RELEASE'] = installer.MCU_SCHEDULER_RELEASE
        modern['mcu_constants'].update(
            INVENTURE_NATIVE_SERVICE_HANDOFF_ABI=1,
            INVENTURE_NATIVE_THERMAL_PROFILE_ABI=1,
            INVENTURE_FAULT_REASON_ABI=1,
            INVENTURE_SCHEDULER_ABI=1,
            INVENTURE_SCHEDULER_NATIVE_HZ=10000,
            INVENTURE_SCHEDULER_SERVICE_HZ=20000,
            INVENTURE_SCHEDULER_GUARD_MS=10)
        self.assertEqual(installer.require_mcu(modern)['scheduler_abi'],1)
        for field in ('INVENTURE_SCHEDULER_ABI', 'INVENTURE_SCHEDULER_NATIVE_HZ',
                      'INVENTURE_SCHEDULER_SERVICE_HZ','INVENTURE_SCHEDULER_GUARD_MS'):
            damaged = deepcopy(modern)
            damaged['mcu_constants'][field] = 0
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,field):
                installer.require_mcu(damaged)

    def test_mcu_release_and_both_abis_are_required(self):
        good = mcu_identity()
        self.assertEqual(installer.require_mcu(good)['native_z_clearance_abi'], 1)
        for key in good['mcu_constants']:
            for value in (None, 'R15', 0):
                broken = deepcopy(good)
                broken['mcu_constants'][key] = value
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, 'R16'):
                    installer.require_mcu(broken)
        strings = deepcopy(good)
        strings['mcu_constants']['INVENTURE_NATIVE_Z_CLEARANCE_ABI'] = '1'
        strings['mcu_constants']['INVENTURE_NATIVE_XY_HANDOFF_ABI'] = '1'
        installer.require_mcu(strings)

    def test_snapshot_detects_changes_creation_removal_and_symlinks_without_writes(self):
        with tempfile.TemporaryDirectory(prefix='inventure-snapshot-') as temporary:
            root = Path(temporary)
            existing, missing = root/'printer.cfg', root/'settings.json'
            existing.write_bytes(b'operator calibration\n')
            snapshot = {str(existing): sha256(existing.read_bytes()).hexdigest(), str(missing): None}
            installer.verify_snapshot(snapshot)
            existing.write_bytes(b'changed by operator\n')
            with self.assertRaisesRegex(ValueError, 'changed during preparation'):
                installer.verify_snapshot(snapshot)
            self.assertEqual(existing.read_bytes(), b'changed by operator\n')
            existing.write_bytes(b'operator calibration\n')
            missing.write_bytes(b'new state')
            with self.assertRaises(ValueError):
                installer.verify_snapshot(snapshot)
            self.assertEqual(missing.read_bytes(), b'new state')
            missing.unlink()
            existing.unlink()
            with self.assertRaises(ValueError):
                installer.verify_snapshot(snapshot)
            existing.symlink_to(root/'absent')
            with self.assertRaisesRegex(ValueError, 'symlink'):
                installer.verify_snapshot(snapshot)
            self.assertTrue(existing.is_symlink())


@unittest.skipUnless(shutil.which('systemd-analyze'), 'Requires the real systemd unit parser')
class SystemdParserTests(unittest.TestCase):
    def test_actual_parser_accepts_absolute_working_directory_with_spaces_and_percent(self):
        with tempfile.TemporaryDirectory(prefix='inventure-systemd-') as temporary:
            root = Path(temporary)
            host = root/'host with spaces %R'
            host.mkdir()
            script = host/'klippy.py'
            script.write_text('# Not executed by systemd-analyze\n')
            unit = installer.unit_text([sys.executable, str(script)], working_directory=host)
            self.assertIn(('WorkingDirectory='+str(host).replace('%', '%%')+'\n').encode(), unit)
            candidate = installer.validate_service_unit(unit, root)
            self.assertTrue(candidate.is_file())
            self.assertEqual((candidate.parent/'verification.log').read_text(), '')

    def test_actual_parser_rejects_the_rc6_quoted_working_directory(self):
        with tempfile.TemporaryDirectory(prefix='inventure-systemd-') as temporary:
            root = Path(temporary)
            unit = installer.unit_text([sys.executable], working_directory=root)
            old_unit = unit.replace(('WorkingDirectory='+str(root)+'\n').encode(),
                                   ('WorkingDirectory="'+str(root)+'"\n').encode())
            with self.assertRaisesRegex(ValueError, 'failed systemd validation'):
                installer.validate_service_unit(old_unit, root)
            log = (root/'systemd-validation/verification.log').read_text()
            self.assertIn('WorkingDirectory=', log)
            self.assertIn('not absolute', log)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='inventure-transaction-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.report = self.root/'report'
        self.report.mkdir()
        self.config = self.root/'config/printer.cfg'
        self.config.parent.mkdir()
        self.before_config = b'[printer]\nkinematics: none\n# local original\n'
        self.config.write_bytes(self.before_config)
        self.config.chmod(0o640)
        self.moon = self.config.parent/'moonraker.conf'
        self.moon.write_bytes(b'[server]\n# previous Moonraker\n')
        self.before_moon = self.moon.read_bytes()
        self.include = self.config.parent/'inventure_services.cfg'
        self.dropin = self.root/'systemd/50-inventure-release.conf'
        self.dropin.parent.mkdir()
        self.host = self.root/'new-host'
        (self.host/'klippy').mkdir(parents=True)
        self.script = self.host/'klippy/klippy.py'
        self.script.write_bytes(b'# No code is executed by this process fixture.\n')
        self.argv = [sys.executable, str(self.script), str(self.config)]
        self.unit = installer.unit_text(self.argv)
        self.web = self.root/'web'
        self.source = self.root/'web-source'
        for directory, version in ((self.web, 'old'), (self.source, 'new')):
            (directory/'assets').mkdir(parents=True)
            (directory/'index.html').write_text('<title>Fluidd</title><script src="assets/'+version+'.js"></script>')
            (directory/'assets'/f'{version}.js').write_text(version)
        (self.web/'config.json').write_bytes(b'{"operator": "retained"}')
        (self.source/installer.fluidd_web.MARKER).write_text(installer.fluidd_web.TAG+'\n')
        self.before_web = self.web_files()
        self.db = {'macros': {'categories': [], 'stored': []}, 'uiSettings.general.locale': 'pl'}
        self.before_db = deepcopy(self.db)
        self.http_calls, self.service_calls, self.start_snapshots = [], [], []
        self.state, self.message = 'ready', 'Printer is ready'
        self.mcu = mcu_identity()
        self.board = {'host_revision': installer.bootstrap.HOST_REVISION, 'armed': 0, 'fault': 0,
                      'connected': True, 'status_age': 0.1,
                      'host_module':str(self.host/'klippy/extras/inventure_mcu.py')}
        self.native_z, self.oled = {'running': False,
            'host_module':str(self.host/'klippy/extras/inventure_native_z.py'),
            'homing_safety_release':installer.accepted_home.RELEASE,
            'procedure_restore_release':installer.accepted_home.RELEASE,
            'procedure_baseline_blob':installer.accepted_home.BASELINE_BLOB}, {
            'ui_transport': {'active_work': False},
            'procedure_ui_release': installer.LEVELING_UI_RELEASE,
            'communication_guard_release':installer.COMMUNICATION_RELEASE,
            'operator_menu_root':'launcher','operator_menu_roots':['Klipper','Zortrax Inventure']}
        self.information=dict(information_release=installer.INFORMATION_RELEASE,
            communication_guard_release=installer.COMMUNICATION_RELEASE,
            host_module=str(self.host/'klippy/extras/inventure_information.py'),factory_counter_sync='CURRENT')
        self.command_help={'INVENTURE_INFO':'Read Inventure factory identity and printing time'}
        self.serial, self.baud = '/dev/ttyS5', 750000
        self.macros = {'INVENTURE_DIAGNOSTICS', 'INVENTURE_HOME_ALL', 'PAUSE'}
        self.fail_locale_once = self.fail_web = self.fail_after_web = False
        self.fail_stop_once = self.break_restore = False
        self.unit_write_failure_once = False
        self.process = SimpleNamespace(name='81', stat=lambda: SimpleNamespace(st_uid=1000))
        self.enterContext(patch.object(installer.dashboard, 'request', side_effect=self.request))
        self.enterContext(patch.object(installer.updater, 'service', side_effect=self.service))
        self.enterContext(patch.object(installer, 'write_unit', side_effect=self.write_unit))
        self.enterContext(patch.object(installer, 'reload_units'))
        self.enterContext(patch.object(installer.fluidd_web, 'activate', side_effect=self.deploy_web))
        self.enterContext(patch.object(installer, 'restore_web', side_effect=lambda root, before:
            installer.fluidd_web.exchange(root, Path(before))))
        self.enterContext(patch.object(installer.core, 'running_service_script',
            return_value=(self.process, self.argv, 1, self.script)))
        self.enterContext(patch.object(installer.core, 'running_printer_config', return_value=self.config))

    def web_files(self):
        return {str(p.relative_to(self.web)): p.read_bytes() for p in self.web.rglob('*') if p.is_file()}

    def info(self):
        return dict(process_id=81, klipper_path=str(self.host), config_file=str(self.config),
                    software_version=installer.bootstrap.VERSION,
                    state=self.state, state_message=self.message)

    def request(self, base, endpoint, data=None):
        self.http_calls.append((endpoint, deepcopy(data)))
        path, query = urlsplit(endpoint).path, parse_qs(urlsplit(endpoint).query, keep_blank_values=True)
        if path == '/printer/info':
            return self.info()
        if path == '/server/info':
            return {'klippy_connected': True}
        if path == '/machine/update/status':
            return {'version_info': {}}
        if path == '/printer/objects/list':
            return {'objects': ['mcu', 'inventure_mcu', 'print_stats', 'idle_timeout', 'extruder',
                                'inventure_native_z', 'inventure_oled']}
        if path == '/printer/objects/query':
            values = {
                'webhooks': {'state': self.state, 'state_message': self.message},
                'configfile': {'config': dict(
                    [('gcode_macro '+name, {}) for name in self.macros]
                    + [('mcu', {'serial': self.serial, 'baud': str(self.baud)}),('inventure_information',{})])},
                'inventure_mcu': self.board,
                'inventure_native_z': self.native_z, 'inventure_oled': self.oled,
                'inventure_information':self.information,
                'mcu': self.mcu, 'print_stats': {'state': 'complete'},
                'idle_timeout': {'state': 'Ready'}, 'extruder': {'target': 0},
            }
            return {'status': deepcopy({name: values[name] for name in query})}
        if path == '/printer/gcode/help':
            return deepcopy(self.command_help)
        if path == '/server/database/item':
            key = data['key'] if data else query['key'][0]
            if data:
                if key == 'uiSettings.general.locale' and self.fail_locale_once:
                    self.fail_locale_once = False
                    raise urllib.error.HTTPError(endpoint, 503, 'Injected locale write failure', {}, None)
                self.db[key] = deepcopy(data['value'])
            return {'value': deepcopy(self.db[key])}
        raise AssertionError('Unexpected HTTP request: '+endpoint)

    def service(self, action, name='klipper'):
        self.service_calls.append((action, name))
        if action == 'stop' and self.fail_stop_once:
            self.fail_stop_once = False
            raise subprocess.TimeoutExpired(['systemctl', 'stop', name], 45)
        if action == 'stop' and self.break_restore and self.include.exists():
            self.break_restore = False
            self.config.unlink()
            self.config.mkdir()  # Actual filesystem collision during rollback.
        if action == 'start':
            self.start_snapshots.append((installer.regular_bytes(self.dropin), self.config.read_bytes()))

    def write_unit(self, data, directory, dropin):
        if self.unit_write_failure_once:
            self.unit_write_failure_once = False
            dropin.write_bytes(b'partially replaced unit')
            raise OSError('Injected privileged installation failure')
        if data is None:
            dropin.unlink(missing_ok=True)
        else:
            dropin.write_bytes(data)

    def deploy_web(self, source, root):
        if self.fail_web:
            raise OSError('Injected web deployment failure')
        previous = installer.fluidd_web.deploy(source, root)
        if self.fail_after_web:
            self.state, self.message = 'error', 'Injected final configuration failure'
        return str(previous) if previous else None

    def transaction(self, moon_changed=True, runtime_updates=None, before_start=None):
        updates = {
            self.config: (self.before_config, b'[include inventure_services.cfg]\n[printer]\nkinematics: corexy\n'),
            self.include: (None, b'[gcode_macro INVENTURE_DIAGNOSTICS]\ngcode: INVENTURE_VERSION\n'),
        }
        if moon_changed:
            updates[self.moon] = self.before_moon, b'[server]\n# selected Inventure web\n'
        updates.update(runtime_updates or {})
        return installer.InstallTransaction(self.report, updates, self.unit, moon_changed,
                                             self.web, dropin=self.dropin, before_start=before_start)

    def activate(self, transaction, **kwargs):
        return installer.activate(transaction, self.host, self.config, self.source, self.macros, **kwargs)

    def assert_restored(self, previous_unit=None):
        self.assertEqual(self.config.read_bytes(), self.before_config)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.moon.read_bytes(), self.before_moon)
        self.assertFalse(self.include.exists())
        self.assertEqual(installer.regular_bytes(self.dropin), previous_unit)
        self.assertEqual(self.db, self.before_db)
        self.assertEqual(self.web_files(), self.before_web)
        self.assertEqual(self.start_snapshots[-1], (previous_unit, self.before_config))
        self.assertEqual(json.loads((self.report/'rollback.json').read_text())['status'], 'ROLLED_BACK')

    def test_invalid_mcu_apply_exits_before_creating_any_installation_or_stopping_service(self):
        self.mcu['mcu_constants']['INVENTURE_MCU_RELEASE'] = 'RC8-CONTROL-R7-HOMING-R15'
        before = {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        old_umask = os.umask(0o077)
        self.addCleanup(os.umask, old_umask)
        with patch.object(installer.os, 'geteuid', return_value=1000), \
             patch.object(Path, 'home', side_effect=AssertionError('No staging before the MCU gate')), \
             self.assertRaisesRegex(ValueError, 'R16'):
            installer.run(SimpleNamespace(apply=True))
        after = {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(after, before)
        self.assertEqual(self.service_calls, [])
        self.assertFalse(any(data for _, data in self.http_calls))

    def test_complete_activation_uses_real_dashboard_web_and_file_writes(self):
        transaction = self.transaction()
        final, groups = self.activate(transaction, serial=self.serial, baud=self.baud)
        self.assertFalse(final['firmware_restart_required'])
        self.assertEqual(groups['status'], 'GROUPS_INSTALLED')
        self.assertEqual(self.dropin.read_bytes(), self.unit)
        self.assertEqual(self.config.read_bytes(), transaction.updates[self.config][1])
        self.assertEqual(self.db['uiSettings.general.locale'], 'en')
        self.assertTrue(installer.fluidd_web.same_build(self.source, self.web))
        self.assertEqual((self.web/'config.json').read_bytes(), b'{"operator": "retained"}')
        self.assertFalse((self.report/'rollback.json').exists())
        self.assertEqual(self.service_calls.count(('start', 'klipper')), 1)
        for name in ('startup-observation.json', 'startup-final-observation.json'):
            observation = json.loads((self.report/name).read_text())
            self.assertEqual(observation['mismatches'], {})
            self.assertEqual(observation['observed']['process_id'], 81)

    def test_r25_live_ready_requires_info_command_and_completed_startup_check(self):
        self.mcu=r24_mcu_identity()
        self.native_z.update(homing_safety_release=installer.operator_home.RELEASE,
            procedure_restore_release=installer.operator_home.RELEASE,
            procedure_baseline_blob=installer.operator_home.BASELINE_BLOB,
            home_procedure_profile=installer.operator_home.PROFILE)
        with installer.bootstrap.procedure_profile(installer.operator_home.PROFILE):
            installer.wait_ready(self.host,self.config,seconds=0)
            for status in (self.oled, self.information):
                status['communication_guard_release']='old'
                with self.assertRaisesRegex(RuntimeError,'communication guard'):
                    installer.wait_ready(self.host,self.config,seconds=0)
                status['communication_guard_release']=installer.COMMUNICATION_RELEASE
            self.mcu['mcu_constants']['INVENTURE_OLED_COEXISTENCE_ABI']=1
            self.mcu['mcu_constants']['INVENTURE_UART_TIMER_WINDOW_ABI']=1
            with self.assertRaisesRegex(RuntimeError,'paired cooperative DMA'):
                installer.wait_ready(self.host,self.config,seconds=0)
            self.oled['oled_transport_mode']='cooperative_dma'
            installer.wait_ready(self.host,self.config,seconds=0)
            del self.mcu['mcu_constants']['INVENTURE_OLED_COEXISTENCE_ABI']
            del self.mcu['mcu_constants']['INVENTURE_UART_TIMER_WINDOW_ABI']
            self.information['information_release']='old'
            with self.assertRaisesRegex(RuntimeError,'Information service'):
                installer.wait_ready(self.host,self.config,seconds=0)
            self.information['information_release']=installer.INFORMATION_RELEASE
            self.command_help={}
            with self.assertRaisesRegex(RuntimeError,'register INVENTURE_INFO'):
                installer.wait_ready(self.host,self.config,seconds=0)
            self.command_help={'INVENTURE_INFO':'read'}
            self.information['factory_counter_sync']='DISABLED'
            with self.assertRaisesRegex(ValueError,'first Inventure Information startup check'):
                installer.wait_ready(self.host,self.config,seconds=0)
            self.information['factory_counter_sync']='MCU_INFO_UPDATE_REQUIRED'
            installer.wait_ready(self.host,self.config,seconds=0)

    def test_complete_r24_apply_authenticates_backup_stages_and_activates_the_real_runtime(self):
        """Run the public installer, not just its individual stage/activate helpers.

        Files, backup audit, config parsing, offline Klipper validation, unit
        parsing, atomic updates and dashboard groups are real. HTTP/process
        introspection, privileged service calls and web downloading are simulated.
        """
        from inventure_bootstrap_config import stage_config,_set_scalar
        bootstrap=installer.bootstrap
        shutil.rmtree(self.host)
        _,files,metadata=bootstrap._plan(ROOT,procedure_profile='operator-home-r24',operator_home_revision='rc1')
        bootstrap._write_files(self.host,files)
        marker=self.host/bootstrap.MANIFEST_NAME
        marker.write_bytes(bootstrap._metadata_bytes(metadata));marker.chmod(0o644)
        # Real failed/rolled-back upgrades can leave a 3.13 overlay cache even
        # when this authenticated RC1 manifest has no corresponding source.
        cache=self.host/'klippy/extras/__pycache__/inventure_home_ui.cpython-313.pyc'
        cache.parent.mkdir(exist_ok=True)
        cache.write_bytes(b'previous interpreter cache; not executable without source')
        gcodes=self.root/'gcodes';gcodes.mkdir()
        source=self.root/'field-source'
        shutil.copytree(ROOT/'tests/fixtures/field_config_20261125',source)
        module=installer.updater.klipper_config_module(self.host)
        _set_scalar(module,source/'printer.cfg','virtual_sdcard','path',str(gcodes))
        initial=stage_config(self.host,self.root/'initial-config',source/'printer.cfg',
                             serial=self.serial,baud=self.baud,gcodes_path=gcodes)
        shutil.copytree(Path(initial['config_path']).parent,self.config.parent,dirs_exist_ok=True)
        compiled=subprocess.run([sys.executable,str(ROOT/'ci/validate_bootstrap_config.py'),
            '--klipper',str(self.host),'--config',str(self.config)],capture_output=True,text=True)
        self.assertEqual(compiled.returncode,0,compiled.stdout+compiled.stderr)
        helper_before=(self.host/'klippy/chelper/c_helper.so').read_bytes()
        self.before_config=self.config.read_bytes()
        active,_=installer.layout.active_klipper(module,self.config,{})
        self.macros={s.removeprefix('gcode_macro ') for s in active.sections() if s.startswith('gcode_macro ')}
        before_active={s:dict(active.items(s)) for s in active.sections()}
        unrelated=self.config.parent/'old-config-archive.zip'
        unrelated.write_bytes(b'unrelated historical archive; leave in place')
        backup=self.root/'inventure-installations/20261124T142803.217006Z'
        (backup/'before').mkdir(parents=True)
        saved=backup/'before/0'
        saved.write_bytes((ROOT/'orange_pi/inventure_native_z.py').read_bytes())
        (backup/'backup.json').write_text(json.dumps({'files':{
            str(self.host/'klippy/extras/inventure_native_z.py'):str(saved)}}))
        self.mcu=r24_mcu_identity()
        self.native_z.update(homing_safety_release=installer.operator_home.RELEASE,
            procedure_restore_release=installer.operator_home.RELEASE,
            procedure_baseline_blob=installer.operator_home.BASELINE_BLOB,
            home_procedure_profile=installer.operator_home.PROFILE)
        real_run=subprocess.run
        real_transaction=installer.InstallTransaction
        def process_boundary(argv,**kwargs):
            if argv==['sudo','-v']:
                return subprocess.CompletedProcess(argv,0,stdout='',stderr='')
            return real_run(argv,**kwargs)
        def transaction_boundary(*args,**kwargs):
            return real_transaction(*args,dropin=self.dropin,**kwargs)
        old_umask=os.umask(0o077)
        self.addCleanup(os.umask,old_umask)
        args=SimpleNamespace(apply=True,repair_home_procedures=True,destination=self.host,
            serial=self.serial,baud=self.baud,restore_field_profile=False,fluidd_root=self.web,fluidd_zip=None)
        with patch.object(installer.os,'geteuid',return_value=1000), \
             patch.object(Path,'home',return_value=self.root), \
             patch.object(installer.subprocess,'run',side_effect=process_boundary), \
             patch.object(installer.fluidd_web,'web_root',return_value=self.web), \
             patch.object(installer.fluidd_web,'release_bundle',return_value=self.source), \
             patch.object(installer.updater,'running_moonraker_config',return_value=self.moon), \
             patch.object(installer,'InstallTransaction',side_effect=transaction_boundary):
            result=installer.run(args)
        self.assertEqual(result['status'],'INSTALLED_INVENTURE_R38_6')
        self.assertEqual(result['installer_release'],installer.INSTALLER_RELEASE)
        self.assertEqual(result['home_procedure_profile'],'operator-home-r24')
        self.assertEqual(result['procedure_restore_release'],installer.operator_home.RELEASE)
        self.assertEqual(result['accepted_home_backup']['saved_file'],str(saved))
        report=Path(result['report_directory'])
        self.assertFalse((report/'before-config').exists())
        self.assertEqual(unrelated.read_bytes(), b'unrelated historical archive; leave in place')
        receipt=json.loads((report/'backup.json').read_text())
        self.assertNotIn(str(unrelated), receipt['files'])
        for path,saved_path in receipt['files'].items():
            if saved_path is not None:
                self.assertTrue(Path(saved_path).is_file(), path)
        self.assertEqual(cache.read_bytes(), b'previous interpreter cache; not executable without source')
        plan=json.loads((report/'plan.json').read_text())
        self.assertEqual(plan['runtime']['generated_helper_reuse']['sha256'],sha256(helper_before).hexdigest())
        self.assertEqual((report/'validated-runtime/klippy/chelper/c_helper.so').read_bytes(),helper_before)
        self.assertEqual(plan['config']['source_snapshot'][str(saved)],sha256(saved.read_bytes()).hexdigest())
        self.assertTrue((report/'offline-validation.log').is_file())
        self.assertTrue((report/'systemd-validation/verification.log').is_file())
        self.assertEqual(self.service_calls.count(('start','klipper')),1)
        self.assertFalse(result['mcu_flashed'])
        self.assertFalse(result['automatic_motion_or_heating'])
        self.assertFalse(any('gcode' in endpoint and endpoint!='/printer/gcode/help'
                             for endpoint,_ in self.http_calls))
        after_active,_=installer.layout.active_klipper(module,self.config,{})
        effective={s:dict(after_active.items(s)) for s in after_active.sections()}
        self.assertEqual(effective.pop('inventure_information'),{})
        self.assertEqual(effective,before_active)
        with bootstrap.procedure_profile('operator-home-r24'):
            self.assertEqual(bootstrap.verify_host(self.host)['status'],'VERIFIED_HOST')
        # The preceding RC2/RC3 runtime remains an authenticated upgrade input.
        _,_,previous=bootstrap._plan(ROOT,procedure_profile='operator-home-r24',operator_home_revision='rc2')
        self.assertEqual(sha256(bootstrap._metadata_bytes(previous)).hexdigest(),
                         'f78fcb822c91c1111f181655ad205722b42e373b8220739ae3e3b15b52ee9ca0')
        self.assertEqual(set(result['restored_runtime_files']),
                         {str(marker)}|{str(self.host/'klippy/extras'/name) for name in
                             ('inventure_operator_home.py','inventure_menu_service.py','inventure_oled_graphics.py',
                              'inventure_oem_menu.py','inventure_menu_core.py','inventure_oled.py',
                              'inventure_home_ui.py','inventure_home_sprites.json',
                              'inventure_menu_presentation.py','inventure_oem_menu_sprites.json',
                              'inventure_information.py','inventure_information_ui.py','inventure_info_store.py',
                              'inventure_runtime.py','inventure_counter_sync.py','inventure_information_errors.py',
                              'inventure_communication_guard.py')})

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'Requires the real systemd unit parser')
    def test_invalid_service_unit_is_rejected_by_real_parser_before_any_service_stop(self):
        previous = installer.UNIT_MARKER.encode()+b'[Service]\n# Previous verified runtime\n'
        self.dropin.write_bytes(previous)
        (self.root/'gcodes').mkdir()
        staged = self.root/'staged/printer.cfg'
        staged.parent.mkdir()
        staged.write_bytes(self.before_config)
        bad_unit = self.unit.replace(b'[Service]\n', b'[Service]\nWorkingDirectory="'+str(self.host).encode()+b'"\n')
        real_run = subprocess.run
        def subprocess_boundary(argv, **kwargs):
            if str(ROOT/'ci/validate_bootstrap_config.py') in argv:
                return subprocess.CompletedProcess(argv, 0, stdout='offline fixture accepted\n', stderr='')
            return real_run(argv, **kwargs)
        old_umask = os.umask(0o077)
        self.addCleanup(os.umask, old_umask)
        args = SimpleNamespace(apply=True, destination=self.host, serial=self.serial,
                               baud=self.baud, restore_field_profile=True)
        with patch.object(installer.os, 'geteuid', return_value=1000), \
             patch.object(Path, 'home', return_value=self.root), \
             patch.object(installer, 'stage_runtime', return_value=(self.host, {}, {}, {})), \
             patch.object(installer, 'stage_config', return_value={'config_path': str(staged)}), \
             patch.object(installer, 'unit_text', return_value=bad_unit), \
             patch.object(installer.subprocess, 'run', side_effect=subprocess_boundary), \
             self.assertRaisesRegex(ValueError, 'failed systemd validation'):
            installer.run(args)
        self.assertEqual(self.service_calls, [])
        self.assertEqual(self.config.read_bytes(), self.before_config)
        self.assertEqual(self.dropin.read_bytes(), previous)
        self.assertEqual(self.db, self.before_db)
        self.assertFalse(self.include.exists())

    def test_startup_identity_failure_records_actual_runtime_pid_and_version(self):
        info = self.info()
        info.update(process_id=17, klipper_path='/home/klipper/klipper', software_version='v0.14.0')
        observation = self.report/'identity.json'
        wrong_script = Path('/home/klipper/klipper/klippy/klippy.py')
        with patch.object(installer.core, 'running_service_script',
                          return_value=(self.process, self.argv, 1, wrong_script)), \
             patch.object(installer, 'api', return_value=info), \
             self.assertRaisesRegex(ValueError, 'Startup identity mismatch') as failure:
            installer.wait_ready(self.host, self.config, seconds=0, observation_path=observation)
        details = json.loads(observation.read_text())
        self.assertEqual(set(details['mismatches']), {'service_script', 'process_id', 'klipper_path', 'software_version'})
        self.assertEqual(details['mismatches']['process_id'], {'expected': 81, 'observed': 17})
        self.assertIn('v0.14.0', str(failure.exception))
        self.assertIn('/home/klipper/klipper/klippy/klippy.py', str(failure.exception))

    def test_ready_paths_keep_resolving_equivalent_moonraker_paths(self):
        info = self.info()
        info['klipper_path'] = str(self.host/'klippy/..')
        info['config_file'] = str(self.config.parent/'../config/printer.cfg')
        original_api = installer.api
        with patch.object(installer, 'api', side_effect=lambda endpoint:
                          info if endpoint == '/printer/info' else original_api(endpoint)):
            self.assertEqual(installer.wait_ready(self.host, self.config, seconds=0)['state'], 'ready')

    def test_oem_home_readback_requires_the_selected_full_reference(self):
        with installer.bootstrap.procedure_profile(installer.oem_home.PROFILE):
            with self.assertRaisesRegex(RuntimeError, 'different Inventure MCU or Home module'):
                installer.wait_ready(self.host,self.config,seconds=0)
            self.native_z.update(homing_safety_release=installer.oem_home.RELEASE,
                procedure_restore_release=installer.oem_home.RELEASE,
                procedure_baseline_blob=installer.oem_home.BASELINE_BLOB,
                home_procedure_profile=installer.oem_home.PROFILE)
            self.assertEqual(installer.wait_ready(self.host,self.config,seconds=0)['state'],'ready')

    def test_armed_controller_is_rejected_before_staging_and_service_stop(self):
        self.board['armed'] = 1
        with patch.object(installer.os, 'geteuid', return_value=1000), \
             patch.object(Path, 'home', side_effect=AssertionError('No staging while armed')), \
             self.assertRaisesRegex(ValueError, 'remains armed'):
            installer.run(SimpleNamespace(apply=True))
        self.assertEqual(self.service_calls, [])
        self.assertEqual(self.config.read_bytes(), self.before_config)
        self.assertFalse(any(data for _, data in self.http_calls))

    def test_active_safety_fault_is_not_treated_as_a_restart_instruction(self):
        self.board.update(armed=1, fault=1)
        with self.assertRaisesRegex(ValueError, 'Inspect its cause'):
            installer.idle_mcu()
        self.assertEqual(self.service_calls, [])
        self.assertFalse(any('gcode' in endpoint for endpoint, _ in self.http_calls))

    def test_missing_or_stale_board_status_does_not_permit_a_service_stop(self):
        healthy = dict(self.board)
        cases = [{}, dict(healthy, connected=False), dict(healthy, status_age=2),
                 dict(healthy, status_age=-1), dict(healthy, status_age=float('nan')),
                 dict(healthy, status_age=float('inf')), dict(healthy, armed=None),
                 dict(healthy, fault=None)]
        for state in cases:
            with self.subTest(state=state):
                self.board = state
                with patch.object(installer.os, 'geteuid', return_value=1000), \
                     patch.object(Path, 'home', side_effect=AssertionError('No staging before MCU check')), \
                     self.assertRaisesRegex(ValueError, 'fresh Inventure MCU status'):
                    installer.run(SimpleNamespace(apply=True))
        self.assertEqual(self.service_calls, [])
        self.assertEqual(self.config.read_bytes(), self.before_config)

    def test_service_home_or_clean_is_blocked_even_with_native_targets_off_and_unarmed(self):
        for native, oled in ((True, False), (False, True)):
            with self.subTest(native_z=native, oled_service=oled):
                self.native_z['running'] = native
                self.oled['ui_transport']['active_work'] = oled
                with self.assertRaisesRegex(ValueError, 'active Inventure service procedure'):
                    installer.idle_mcu()
        self.assertEqual(self.service_calls, [])

    def runtime_update_files(self):
        renderer = self.host/'klippy/extras/inventure_oled_render.py'
        renderer.parent.mkdir()
        marker = self.host/installer.bootstrap.MANIFEST_NAME
        before = {renderer: b'# original generic renderer\n', marker: b'{"original": true}\n'}
        after = {renderer: b'# authenticated dual thermal renderer\n', marker: b'{"restored": true}\n'}
        for path, data in before.items():
            path.write_bytes(data)
            path.chmod(0o644)
        return before, after, {path: (before[path], after[path]) for path in before}

    def test_runtime_files_are_verified_after_stop_and_before_new_process_starts(self):
        before, after, changes = self.runtime_update_files()
        verified = []
        def verify_runtime():
            self.assertIn(('stop', 'klipper'), self.service_calls)
            self.assertNotIn(('start', 'klipper'), self.service_calls)
            self.assertEqual({path: path.read_bytes() for path in after}, after)
            verified.append(True)
        transaction = self.transaction(runtime_updates=changes, before_start=verify_runtime)
        self.activate(transaction)
        self.assertEqual(verified, [True])
        self.assertEqual({path: transaction.backups[path].read_bytes() for path in before}, before)
        self.assertEqual({path: path.read_bytes() for path in after}, after)

    def test_failed_runtime_verification_restores_renderer_manifest_and_configuration(self):
        before, _, changes = self.runtime_update_files()
        def reject_runtime():
            raise ValueError('Injected complete runtime verification failure')
        transaction = self.transaction(runtime_updates=changes, before_start=reject_runtime)
        with self.assertRaisesRegex(RuntimeError, 'complete runtime verification failure'):
            self.activate(transaction)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assert_restored()
        self.assertEqual(self.service_calls.count(('start', 'klipper')), 1)  # Restored host only.

    def test_unclassified_mcu_safety_fault_rolls_back_the_renderer_as_well(self):
        before, _, changes = self.runtime_update_files()
        transaction = self.transaction(runtime_updates=changes)
        self.state, self.message = 'shutdown', "MCU 'mcu' shutdown: Inventure V9 local safety fault"
        with self.assertRaisesRegex(RuntimeError, 'local safety fault'):
            self.activate(transaction)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assert_restored()

    def test_first_ready_failure_restores_real_config_and_removes_new_service_override(self):
        transaction = self.transaction()
        self.state, self.message = 'error', 'Invalid new configuration'
        with self.assertRaisesRegex(RuntimeError, 'previous host/configuration restored'):
            self.activate(transaction)
        self.assert_restored()
        self.assertFalse(transaction.settings_changed)

    def test_ready_process_with_old_oled_ui_is_refused_and_rolled_back(self):
        transaction=self.transaction()
        self.oled.pop('procedure_ui_release')
        with self.assertRaisesRegex(RuntimeError,'did not load the matching OLED procedure UI'):
            self.activate(transaction)
        self.assert_restored()
        self.assertFalse(transaction.settings_changed)

    def test_ready_ui_with_wrong_launcher_is_refused_and_rolled_back(self):
        transaction=self.transaction()
        self.oled['operator_menu_root']='root'
        with self.assertRaisesRegex(RuntimeError,'requested Klipper / Zortrax Inventure menu'):
            self.activate(transaction)
        self.assert_restored()

    def test_ready_with_a_home_module_from_candidate_runtime_is_rolled_back(self):
        self.native_z['host_module']='/home/klipper/klipper-inventure-candidate/klippy/extras/inventure_native_z.py'
        with self.assertRaisesRegex(RuntimeError,'different Inventure MCU or Home module'):
            self.activate(self.transaction())
        self.assert_restored()

    def test_ready_without_the_restored_procedure_identity_is_rolled_back(self):
        self.native_z.pop('procedure_restore_release')
        with self.assertRaisesRegex(RuntimeError, 'selected recorded Home procedure'):
            self.activate(self.transaction())
        self.assert_restored()

    def test_missing_driver_recovery_validates_ready_mcu_inside_transaction(self):
        result,_=self.activate(self.transaction(),recover_startup=True)
        self.assertIn('recovered_mcu',result)
        self.assertEqual(result['recovered_mcu']['mcu_release'],installer.MCU_RELEASE)

    def test_startup_recovery_rejects_a_stale_mcu_status_and_rolls_back(self):
        self.board['status_age']=2.0
        with self.assertRaisesRegex(RuntimeError,'fresh Inventure MCU status'):
            self.activate(self.transaction(),recover_startup=True)
        self.assert_restored()

    def test_dashboard_http_failure_restores_settings_and_existing_service_override(self):
        previous_unit = installer.UNIT_MARKER.encode()+b'[Service]\n# previous managed override\n'
        self.dropin.write_bytes(previous_unit)
        transaction = self.transaction()
        self.fail_locale_once = True
        with self.assertRaisesRegex(RuntimeError, 'locale write failure'):
            self.activate(transaction)
        self.assert_restored(previous_unit)

    def test_web_deployment_failure_restores_config_and_dashboard_changes(self):
        transaction = self.transaction()
        self.fail_web = True
        with self.assertRaisesRegex(RuntimeError, 'web deployment failure'):
            self.activate(transaction)
        self.assert_restored()

    def test_final_ready_failure_exchanges_the_actual_web_backup_back(self):
        transaction = self.transaction()
        self.fail_after_web = True
        with self.assertRaisesRegex(RuntimeError, 'final configuration failure'):
            self.activate(transaction)
        self.assertIsNotNone(transaction.web_previous)
        self.assert_restored()

    def test_active_uart_mismatch_is_inside_the_rollback_boundary(self):
        transaction = self.transaction()
        with self.assertRaisesRegex(RuntimeError, 'Active UART differs'):
            self.activate(transaction, serial='/dev/ttyS2', baud=750000)
        self.assert_restored()

    def test_known_mcu_shutdown_latch_keeps_the_valid_installation_without_reset(self):
        installer.require_mcu(self.mcu)
        transaction = self.transaction()
        self.state, self.message = 'shutdown', installer.SHUTDOWN_LATCH+'\nReview the original cause.'
        final, groups = self.activate(transaction, serial=self.serial, baud=self.baud)
        self.assertTrue(final['firmware_restart_required'])
        self.assertTrue(groups['firmware_restart_required'])
        self.assertEqual(groups['macro_source'], 'installed_klipper_config')
        self.assertEqual(self.dropin.read_bytes(), self.unit)
        self.assertTrue(self.include.exists())
        self.assertEqual(self.service_calls.count(('start', 'klipper')), 1)
        self.assertFalse((self.report/'rollback.json').exists())
        self.assertFalse(any('gcode' in endpoint or 'restart' in endpoint for endpoint, _ in self.http_calls))

    def test_config_change_after_backup_is_preserved_without_service_or_database_mutation(self):
        transaction = self.transaction()
        self.config.write_bytes(b'new operator configuration')
        self.db['uiSettings.general.locale'] = 'de'  # A concurrent UI preference is not ours to undo.
        with self.assertRaisesRegex(RuntimeError, 'File changed immediately before activation'):
            self.activate(transaction)
        self.assertEqual(self.config.read_bytes(), b'new operator configuration')
        self.assertEqual(self.db['uiSettings.general.locale'], 'de')
        self.assertFalse(self.include.exists())
        self.assertFalse(self.dropin.exists())
        self.assertEqual(self.service_calls, [])
        self.assertFalse(any(data for _, data in self.http_calls))

    def test_database_change_during_preparation_is_not_rolled_back_over_operator_edit(self):
        transaction = self.transaction()
        self.db['uiSettings.general.locale'] = 'de'
        with self.assertRaisesRegex(RuntimeError, 'Fluidd settings changed during preparation'):
            self.activate(transaction)
        self.assertEqual(self.db['uiSettings.general.locale'], 'de')
        self.assertEqual(self.config.read_bytes(), self.before_config)
        self.assertEqual(self.service_calls, [])
        self.assertFalse(any(data for _, data in self.http_calls))

    def test_create_collision_during_atomic_link_preserves_the_other_writers_file(self):
        transaction = self.transaction()
        original_write = installer.updater.atomic_config_write
        concurrent_data = b'# Created concurrently by the operator, not this installation.\n'

        def competing_write(path, data, *, create=False):
            if path == self.include and create:
                path.write_bytes(concurrent_data)
            return original_write(path, data, create=create)

        with patch.object(installer.updater, 'atomic_config_write', side_effect=competing_write), \
             self.assertRaisesRegex(RuntimeError, 'File exists'):
            self.activate(transaction)
        self.assertEqual(self.include.read_bytes(), concurrent_data)
        self.assertNotIn(self.include, transaction.written)
        self.assertEqual(self.config.read_bytes(), self.before_config)
        self.assertEqual(self.moon.read_bytes(), self.before_moon)
        self.assertFalse(self.dropin.exists())
        self.assertEqual(self.db, self.before_db)
        self.assertEqual(self.start_snapshots[-1], (None, self.before_config))
        self.assertEqual(json.loads((self.report/'rollback.json').read_text())['status'], 'ROLLED_BACK')

    def test_stop_timeout_still_attempts_to_restart_the_unchanged_previous_host(self):
        transaction = self.transaction()
        self.fail_stop_once = True
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            self.activate(transaction)
        self.assert_restored()
        self.assertEqual(self.service_calls.count(('stop', 'klipper')), 2)
        self.assertEqual(self.service_calls.count(('start', 'klipper')), 1)

    def test_rollback_stop_timeout_continues_only_after_systemd_confirms_no_process(self):
        transaction = self.transaction()
        self.activate(transaction)
        self.fail_stop_once = True
        with patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(
                stdout='MainPID=0\nActiveState=failed\n')) as systemctl:
            self.assertEqual(transaction.rollback(), [])
        self.assertEqual(systemctl.call_args.args[0], [
            'systemctl', 'show', 'klipper', '--property=MainPID', '--property=ActiveState'])
        self.assert_restored()

    def test_rollback_stop_timeout_with_live_process_leaves_all_installed_files_intact(self):
        transaction = self.transaction()
        self.activate(transaction)
        installed = {path: path.read_bytes() for path in (
            self.config, self.moon, self.include, self.dropin)}
        installed_web, installed_db = self.web_files(), deepcopy(self.db)
        calls_before = len(self.service_calls)
        self.fail_stop_once = True
        with patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(
                stdout='MainPID=81\nActiveState=active\n')):
            errors = transaction.rollback()
        self.assertTrue(any('Could not confirm that Klipper stopped' in error for error in errors))
        self.assertEqual({path: path.read_bytes() for path in installed}, installed)
        self.assertEqual(self.web_files(), installed_web)
        self.assertEqual(self.db, installed_db)
        self.assertEqual(self.service_calls[calls_before:], [('stop', 'klipper')])
        report = json.loads((self.report/'rollback.json').read_text())
        self.assertEqual(report['status'], 'ROLLBACK_NEEDS_ATTENTION')
        self.assertFalse(report['service_restart_attempted'])

    def test_partial_unit_install_failure_restores_previous_unit_and_configuration(self):
        previous_unit = installer.UNIT_MARKER.encode()+b'[Service]\n# saved override\n'
        self.dropin.write_bytes(previous_unit)
        transaction = self.transaction()
        self.unit_write_failure_once = True
        with self.assertRaisesRegex(RuntimeError, 'privileged installation failure'):
            self.activate(transaction)
        self.assert_restored(previous_unit)

    def test_filesystem_restore_failure_does_not_start_a_mixed_configuration(self):
        transaction = self.transaction()
        self.state, self.message = 'error', 'Bad new configuration'
        self.break_restore = True
        with self.assertRaisesRegex(RuntimeError, 'rollback needs attention'):
            self.activate(transaction)
        report = json.loads((self.report/'rollback.json').read_text())
        self.assertEqual(report['status'], 'ROLLBACK_NEEDS_ATTENTION')
        self.assertTrue(any(str(self.config) in error for error in report['errors']))
        self.assertFalse(report['service_restart_attempted'])
        self.assertEqual(self.service_calls.count(('start', 'klipper')), 1)  # Initial new-host start only.
        self.assertEqual(transaction.backups[self.config].read_bytes(), self.before_config)
        self.assertFalse(self.include.exists())
        self.assertFalse(self.dropin.exists())
        self.assertEqual(self.moon.read_bytes(), self.before_moon)


if __name__ == '__main__':
    unittest.main()
