"""Recovery boundary tests: real card bytes, UART-only edits and calibration."""
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

subprocess_run = subprocess.run
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('restore_w2', HERE/'restore_w2.py')
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest, cls.files, cls.settings = recovery.capsule()

    def row(self):
        return dict(status=0,board_id=1234,revision=4,flags=11,
                    px=-11030469,py=-990625,pz=476621,ox=230469,oy=790625)

    def test_exact_w2_bytes_and_only_w3_uart_edit(self):
        for port in recovery.PORTS:
            with self.subTest(port=port), TemporaryDirectory() as temp:
                target, main = recovery.stage_snapshot(Path(temp),port,self.manifest,self.files)
                recovery.verify_staged_runtime(target,self.manifest)
                for path in main.parent.iterdir():
                    expected = self.files['config/'+path.name]
                    if port == '/dev/ttyS2' and path.name == 'inventure_model_base.cfg':
                        expected = expected.replace(b'serial: /dev/ttyS5',b'serial: /dev/ttyS2')
                    self.assertEqual(path.read_bytes(),expected,path.name)
                self.assertEqual(len(list(main.parent.glob('*.cfg'))),29)
                self.assertFalse((main.parent/'inventure_nozzle_offsets_pending.json').exists())
                # Specific W2 values distinguish this snapshot from older templates.
                self.assertIn(b'max_velocity: 60', (main.parent/'inventure_model_base.cfg').read_bytes())
                self.assertIn(b'7.554',main.read_bytes())

    def test_missing_and_corrupt_parts_rejected(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'snapshot-index.json').write_bytes((HERE/'snapshot-index.json').read_bytes())
            (root/'snapshot-parts').mkdir()
            with self.assertRaises(FileNotFoundError):
                recovery.capsule(root)
            (root/'snapshot-parts/snapshot.0000').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'checksum'):
                recovery.capsule(root)

    def test_exact_alignment_mcu_required(self):
        required = dict(INVENTURE_MCU_RELEASE=recovery.base.MCU_XY_STEP_R30_DIR_RELEASE,
                        INVENTURE_ALIGNMENT_STAGES_ABI=1,INVENTURE_NATIVE_Z_UART_WINDOW_ABI=1)
        with ExitStack() as stack:
            stack.enter_context(patch.object(recovery.base,'require_mcu'))
            stack.enter_context(patch.object(recovery.r30,'require_temperature_mcu'))
            stack.enter_context(patch.object(recovery.r30,'require_nozzle_offset_mcu'))
            stack.enter_context(patch.object(recovery.r30,'mcu_owns_power_led',return_value=True))
            stack.enter_context(patch.object(recovery.r30,'mcu_rgb_scenes',return_value=True))
            recovery.matched_mcu(dict(mcu_version=recovery.MCU_VERSION,mcu_constants=required))
            for version, abi in ((recovery.MCU_VERSION,2),('RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-261eadb32c53',1)):
                with self.assertRaises(ValueError):
                    recovery.matched_mcu(dict(mcu_version=version,mcu_constants=dict(required,INVENTURE_ALIGNMENT_STAGES_ABI=abi)))

    def test_calibration_readback_and_revision_are_preserved(self):
        expected = recovery.checked_calibration(self.row(),self.manifest)
        self.assertEqual(expected['source'],'OEM')
        self.assertEqual(expected['t1_carriage_mm'],[-11.030469,-0.790625,0.476621])
        observed = {k:v for k,v in expected.items() if k != 'raw'}
        observed.update(pending=False,error=None,storage_status=0)
        recovery.check_calibration_status(expected,observed)
        for key,value in (('revision',5),('source','PAD'),('pending',True),('storage_status',5),('pad_xyz_mm',[0,0,0])):
            with self.subTest(key=key),self.assertRaises(ValueError):
                recovery.check_calibration_status(expected,dict(observed,**{key:value}))
        for change in (dict(status=5),dict(revision=0),dict(px=-11_000_000),dict(ox=0),dict(flags=1)):
            with self.assertRaises(ValueError):
                recovery.checked_calibration(dict(self.row(),**change),self.manifest)

    def test_nozzle_auto_migration_returns_before_any_write(self):
        # Exercise the recovered implementation itself, not a reconstruction.
        with TemporaryDirectory() as temp:
            target, _ = recovery.stage_snapshot(Path(temp),'/dev/ttyS5',self.manifest,self.files)
            code = '''import sys
sys.path.insert(0,sys.argv[1])
from extras.inventure_nozzle_offsets import NozzleOffsets, Offsets
class Owner:
    def __getattr__(self,name):
        raise AssertionError('Migration touched '+name)
NozzleOffsets._migrate(Owner(),(1234,4,Offsets(11,(-11030469,-990625,476621),(230469,790625))))
'''
            subprocess.run([sys.executable,'-c',code,str(target/'klippy')],check=True)

    def test_all_seven_ui_keys_are_non_authentication_data(self):
        self.assertEqual(sorted(self.settings),['charts','console','layout','macros','sensors','uiSettings','webcams'])
        self.assertNotIn('authorized_users',json.dumps(self.settings))
        self.assertNotIn('password_hash',json.dumps(self.settings))
        self.assertFalse(any('database' in name or '.ssh' in name for name in self.files))

    def test_all_ui_keys_are_backed_up_and_rolled_back(self):
        # Use the actual original deployment transaction with an injected API.
        old = {k:dict(exists=True,value={'old':k}) for k in self.settings}
        current = dict(old)
        restored=[]
        def db_restore(key,value):
            current[key]=value
            restored.append(key)
        with TemporaryDirectory() as temp,ExitStack() as stack:
            root=Path(temp)
            stack.enter_context(patch.object(recovery.base,'DB_KEYS',tuple(self.settings)))
            stack.enter_context(patch.object(recovery.base,'db_read',side_effect=lambda key:current[key]))
            stack.enter_context(patch.object(recovery.base,'db_restore',side_effect=db_restore))
            transaction=recovery.base.InstallTransaction(root,{},b'',False,root/'web',dropin=root/'override')
            current.update({k:dict(exists=True,value=v) for k,v in self.settings.items()})
            transaction.settings_changed=True
            self.assertEqual(transaction.rollback(),[])
            self.assertEqual(current,old)
            self.assertEqual(set(restored),set(self.settings))

    def test_apply_and_failure_use_real_file_ui_and_web_transaction(self):
        # Replace hardware/HTTP/systemd boundaries, keeping real staged bytes,
        # transaction backups, atomic config writes and Fluidd exchanges.
        for fail in (False,True):
            with self.subTest(fail=fail),TemporaryDirectory() as temp,ExitStack() as stack:
                root=Path(temp)
                home=root/'home'
                config=home/'printer_data/config'
                config.mkdir(parents=True)
                stock=config/'printer.cfg'
                stock.write_text('[mcu]\nserial: /dev/serial/by-id/<your-mcu-id>\n')
                web=home/'fluidd'
                web.mkdir()
                old_page=b'<title>Fluidd</title><script src="assets/old.js"></script>'
                (web/'index.html').write_bytes(old_page)
                old_settings={k:dict(exists=True,value={'old':k}) for k in self.settings}
                db=dict(old_settings)
                expected=recovery.checked_calibration(self.row(),self.manifest)
                observed={k:v for k,v in expected.items() if k!='raw'}
                observed.update(pending=False,error=None,storage_status=0)
                gcodes=Path('/home/klipper/printer_data/gcodes')
                live=dict(argv=[sys.executable,'/old/klippy/klippy.py',str(stock),'-a','/tmp/klippy.sock'],
                          config=stock,host=Path('/old'),gcodes=gcodes)
                stack.enter_context(patch.object(Path,'home',return_value=home))
                original_is_file=Path.is_file
                stack.enter_context(patch.object(Path,'is_file',lambda p: True if str(p)=='/sys/class/thermal/thermal_zone0/temp' else original_is_file(p)))
                stack.enter_context(patch.object(recovery.factory,'discover_stock',return_value=live))
                stack.enter_context(patch.object(recovery,'build_helper'))
                stack.enter_context(patch.object(recovery,'offline'))
                stack.enter_context(patch.object(recovery.base.bootstrap,'prepare_host',side_effect=lambda p:p.mkdir()))
                stack.enter_context(patch.object(recovery.base,'validate_service_unit'))
                stack.enter_context(patch.object(recovery.base.fluidd_web,'web_root',return_value=web))
                stack.enter_context(patch.object(recovery.factory,'moonraker_plan',return_value=({}, {}, [])))
                stack.enter_context(patch.object(recovery.factory,'docs_registered',return_value=True))
                stack.enter_context(patch.object(recovery.r30,'require_running_features'))
                stack.enter_context(patch.object(recovery,'matched_mcu'))
                stack.enter_context(patch.object(recovery,'uart_preflight',return_value=expected))
                calls=[]
                stack.enter_context(patch.object(recovery.base.updater,'service',side_effect=lambda action,*args:calls.append(action)))
                stack.enter_context(patch.object(recovery.base,'reload_units'))
                stack.enter_context(patch.object(recovery.base,'DB_KEYS',tuple(self.settings)))
                stack.enter_context(patch.object(recovery.base,'db_read',side_effect=lambda k:db[k]))
                stack.enter_context(patch.object(recovery.base,'db_restore',side_effect=lambda k,v:db.update({k:v})))
                stack.enter_context(patch.object(recovery.base,'api',side_effect=lambda endpoint: (
                    {'status':{'inventure_nozzle_offsets':observed}} if 'inventure_nozzle_offsets' in endpoint else
                    [{'name':'gcodes','path':str(gcodes)}] if endpoint=='/server/files/roots' else {})))
                dropin=root/'override.conf'
                original_transaction=recovery.base.InstallTransaction
                def transaction(*args,**kwargs):
                    return original_transaction(*args,**kwargs,dropin=dropin)
                stack.enter_context(patch.object(recovery.base,'InstallTransaction',side_effect=transaction))
                def write_unit(data,directory,dropin=dropin):
                    if data is None:dropin.unlink(missing_ok=True)
                    else:dropin.write_bytes(data)
                stack.enter_context(patch.object(recovery.base,'write_unit',side_effect=write_unit))
                # sudo -v is the only run() call here: no offline subprocesses.
                stack.enter_context(patch.object(recovery.subprocess,'run',return_value=SimpleNamespace(returncode=0)))
                def activate(source,root,tag):
                    # deploy() uses cp; permit that real local copy in this test.
                    with patch.object(recovery.subprocess,'run',subprocess_run):
                        previous=recovery.base.fluidd_web.deploy(source,root,tag)
                    return str(previous) if previous else None
                stack.enter_context(patch.object(recovery.base.fluidd_web,'activate',side_effect=activate))
                stack.enter_context(patch.object(recovery.base,'restore_web',side_effect=lambda a,b:recovery.base.fluidd_web.exchange(a,Path(b))))
                count=[0]
                def ready(target,main,**kwargs):
                    count[0]+=1
                    if fail and count[0]==2:
                        raise RuntimeError('injected final startup failure')
                    return dict(process_id=77,firmware_restart_required=False,objects={
                        'mcu':{'mcu_version':recovery.MCU_VERSION},
                        'configfile':{'config':{'mcu':{'serial':'/dev/ttyS2','baud':'750000'}}}})
                stack.enter_context(patch.object(recovery.base,'wait_ready',side_effect=ready))
                args=SimpleNamespace(serial='/dev/ttyS2',apply=True,verify=False,fluidd_root=None)
                if fail:
                    with self.assertRaisesRegex(RuntimeError,'KIAUH restored'):
                        recovery.install(args)
                    self.assertEqual(list(config.iterdir()),[stock])
                    self.assertEqual(db,old_settings)
                    self.assertEqual((web/'index.html').read_bytes(),old_page)
                    self.assertFalse(dropin.exists())
                    self.assertEqual(calls,['stop','start','stop','start'])
                else:
                    report=recovery.install(args)
                    self.assertEqual(report['status'],'READY')
                    self.assertTrue(report['calibration_preserved'])
                    for key,value in self.settings.items():
                        self.assertEqual(db[key],dict(exists=True,value=value))
                    self.assertEqual((config/'inventure_nozzle_pad.json').read_bytes(),self.files['config/inventure_nozzle_pad.json'])
                    self.assertIn(b'/dev/ttyS2',(config/'inventure_model_base.cfg').read_bytes())
                    self.assertIn(b'inventure_model_trial.cfg',dropin.read_bytes())
                    self.assertEqual(calls,['stop','start'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
