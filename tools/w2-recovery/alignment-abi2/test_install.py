"""Filesystem test with a recovered W2 install, simulated Moonraker, systemd and P4."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import install as w


class InstallTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest, cls.files, _ = w.r.capsule()
        cls.old = w.prep.candidates({k:cls.files['runtime/klippy/extras/'+k] for k in w.prep.NEW})

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        host = home/'model-runtime'
        config = home/'config'/w.r.r30.MODEL_CONFIG
        config.parent.mkdir()
        for key,data in self.files.items():
            if key.startswith('config/'):
                (home/key).write_bytes(data)
        self.live = dict(host=host, config=config, pid=1, argv=['python'], info={'state':'ready'})
        self.paths = w.paths(self.live)
        self.paths[w.HOST].parent.mkdir(parents=True)
        for k,path in self.paths.items():
            path.write_bytes(self.old[k])
        row = dict(status=0, board_id=1234, revision=4, flags=11, px=-11030469, py=-990625,
                   pz=476621, ox=230469, oy=790625)
        old = w.r.checked_calibration(row, self.manifest)
        w.base.json_write(home/'mcu-calibration-before.json',old)
        self.pad = dict(old, pending=False, storage_status=0, error=None, storage=w.STORE,
                        calibration=dict(busy=False, pad=dict(phase='idle'),xy=dict(phase='idle')))
        self.mcu = dict(mcu_version=w.VERSION[2],mcu_constants=dict(
            INVENTURE_ALIGNMENT_STAGES_ABI=2, INVENTURE_MCU_RELEASE=w.base.MCU_XY_STEP_R30_DIR_RELEASE))
        self.raw = dict(self.mcu, pad=row, config=dict(is_shutdown=0), board=dict(armed=0,fault=0),
                        control=dict(mode=0,armed=0,active=0,latched=0,fault=0,reject=0))
        self.actions = []
        def service(action):
            self.actions.append(action)
            if action=='start':
                self.live = dict(self.live,pid=self.live['pid']+1)
        def api(endpoint, data=None):
            if data is not None:
                self.assertEqual(endpoint, '/printer/gcode/script')
                self.assertEqual(data, {'script':'INVENTURE_NOZZLE_OFFSET_CONTROL ACTION=STATUS'})
                return 'ok'
            return dict(status=dict(configfile=dict(config=dict(mcu=dict(serial=w.PORT,baud=750000))),
                extruder=dict(target=0,temperature=25),extruder1=dict(target=0,temperature=26),
                inventure_mcu=dict(host_module=str(self.paths[w.HOST])),inventure_nozzle_offsets=self.pad))
        execute = subprocess.run
        def call(cmd,*args,**kw):
            if cmd == ['sudo','-v']:
                return subprocess.CompletedProcess(cmd,0)
            if cmd[0]=='python':
                self.assertEqual(cmd[-4:], [w.PORT,'750000',w.VERSION[2],'--read-pad'])
                return subprocess.CompletedProcess(cmd,0,json.dumps(self.raw),'')
            self.assertEqual(cmd[0], 'git')
            return execute(cmd,*args,**kw)
        for obj,name,fn in [(w.base,'discover',lambda:self.live),(w.base,'idle_mcu',lambda:self.mcu),
            (w.base,'api',api),(w.prep,'service',service),(w.base,'require_mcu',lambda s:None),
            (w.r.r30,'require_nozzle_offset_mcu',lambda s:None),(w.r.r30,'require_temperature_mcu',lambda s:None),
            (Path,'home',lambda:home),(subprocess,'run',call)]:
            p = patch.object(obj,name,fn)
            p.start()
            self.addCleanup(p.stop)

    def test_apply_and_repeat(self):
        before = w.snapshot(self.live['config'], self.manifest)
        xy = self.paths[w.XY].stat().st_ino
        w.install(False)
        self.assertEqual(self.actions,[])
        w.install(True)
        self.assertEqual(w.prep.digest(self.paths[w.HOST].read_bytes()),w.AFTER)
        self.assertEqual(self.paths[w.XY].stat().st_ino,xy)
        self.assertEqual(w.snapshot(self.live['config'],self.manifest),before)
        w.install(True)
        self.assertEqual(self.actions,['stop','start'])

    def test_active_abi2_and_newer_user_calibration(self):
        path = self.paths[w.HOST]
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/w.HOST
            src.write_bytes(path.read_bytes())
            subprocess.run(['git','apply','--no-index',str(Path(__file__).parent.resolve()/'host.patch')],
                           cwd=tmp,check=True)
            path.write_bytes(src.read_bytes())
        self.assertEqual(w.prep.digest(path.read_bytes()),w.ABI2_ORIGINAL)
        self.pad.update(revision=5, oem_xy_residual_mm=[.15,-.2],t1_carriage_mm=[-10.95,.2,.476621])
        self.raw['pad'].update(revision=5,ox=150000,oy=-200000)
        w.install(True)
        self.assertEqual(self.actions,['stop','start'])
        self.assertEqual(w.prep.digest(path.read_bytes()),w.AFTER)
        self.assertEqual(self.pad['revision'],5)

    def test_unfinished_wizard_not_interrupted(self):
        self.pad['calibration']['xy']['phase']='select'
        with self.assertRaisesRegex(ValueError,'Stop / cancel'):
            w.install(True)
        self.assertEqual(self.actions,[])

    def test_wrong_board_or_raw_revision(self):
        for field in ('board_id','revision','pz','oy','flags'):
            with self.subTest(field=field):
                self.raw['pad'][field] += 1
                with self.assertRaises(ValueError):
                    w.install(True)
                self.raw['pad'][field] -= 1
                self.assertEqual(self.paths[w.HOST].read_bytes(), self.old[w.HOST])

    def test_rollback(self):
        with patch.object(w,'ready',side_effect=RuntimeError('test startup')):
            with self.assertRaisesRegex(RuntimeError,'test startup'):
                w.install(True)
        self.assertEqual(self.actions,['stop','start','stop','start'])
        self.assertEqual(self.paths[w.HOST].read_bytes(), self.old[w.HOST])

    def test_wrong_version_pending_or_changed(self):
        for target,key,value in ((self.mcu,'mcu_version',w.VERSION[1]),
                (self.mcu['mcu_constants'],'INVENTURE_ALIGNMENT_STAGES_ABI',1),
                (self.pad,'revision',3),(self.pad,'pending',True),(self.pad,'storage_status',4)):
            with patch.dict(target,{key:value}),self.assertRaises(ValueError):
                w.install(True)
        self.paths[w.HOST].write_bytes(b'modified by operator')
        with self.assertRaises(ValueError):
            w.install(True)
        self.assertEqual(self.actions,[])


if __name__ == '__main__':
    unittest.main(verbosity=2)
