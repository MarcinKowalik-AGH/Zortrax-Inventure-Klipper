"""Filesystem-only tests of the selected-module deployment and rollback."""
import importlib.util
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('prewipe_apply',HERE/'apply.py')
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.host=self.root/'model-runtime'
        self.file=self.host/'klippy/extras'/mod.NAME
        self.file.parent.mkdir(parents=True)
        _,files,_=mod.recovery.capsule()
        self.original=files['runtime/klippy/extras/'+mod.NAME]
        self.file.write_bytes(self.original)
        self.config=self.root/'printer.cfg'
        self.config.write_bytes(b'preserve me')
        self.live=dict(host=self.host,config=self.config,pid=1)
        self.offsets=dict(revision=4,source='OEM')
        for target,kwargs in [
            ('preflight',dict(return_value=(self.live,self.offsets))),
            ('calibration',dict(return_value=self.offsets)),
            ('service',{}),('ready',dict(return_value={'pid':2})),
        ]:
            p=patch.object(mod,target,**kwargs); mock=p.start()
            self.addCleanup(p.stop)
            setattr(self,target,mock)
        for obj,target,kwargs in [(mod.Path,'home',dict(return_value=self.root)),
                                  (mod.subprocess,'run',{})]:
            p=patch.object(obj,target,**kwargs);p.start();self.addCleanup(p.stop)
    def test_apply_only_runtime(self):
        mod.apply(True)
        self.assertEqual(self.file.read_bytes(),(HERE/mod.NAME).read_bytes())
        self.assertEqual(self.config.read_bytes(),b'preserve me')
        self.assertEqual([x.args[0] for x in self.service.call_args_list],['stop','start'])
        self.assertEqual(len(list(self.root.rglob('*.original'))),1)
    def test_rollback(self):
        self.ready.side_effect=RuntimeError('test startup failure')
        with self.assertRaisesRegex(RuntimeError,'test startup failure'):
            mod.apply(True)
        self.assertEqual(self.file.read_bytes(),self.original)
        self.assertEqual(self.config.read_bytes(),b'preserve me')
        self.assertEqual([x.args[0] for x in self.service.call_args_list],['stop','start','stop','start'])
    def test_unmatched_no_write(self):
        self.file.write_bytes(b'other version')
        with self.assertRaisesRegex(ValueError,'differs'):
            mod.apply(True)
        self.service.assert_not_called()
        self.assertEqual(self.file.read_bytes(),b'other version')

if __name__=='__main__':
    unittest.main(verbosity=2)
