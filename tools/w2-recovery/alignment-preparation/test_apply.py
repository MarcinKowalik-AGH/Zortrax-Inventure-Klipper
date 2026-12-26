"""Filesystem-only transaction tests using the exact W2 snapshot."""
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import apply as mod

class ApplyTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.host=self.root/'model-runtime'
        self.paths={name:self.host/'klippy/extras'/name for name in mod.NEW}
        next(iter(self.paths.values())).parent.mkdir(parents=True)
        _,files,_=mod.recovery.capsule()
        self.original={name:files['runtime/klippy/extras/'+name] for name in mod.NEW}
        for name,path in self.paths.items():path.write_bytes(self.original[name])
        self.config=self.root/'printer.cfg'
        self.config.write_bytes(b'preserve me')
        self.live=dict(host=self.host,config=self.config,pid=1)
        self.offsets=dict(revision=4,source='OEM')
        real_run=subprocess.run
        def run(args,*a,**kw):
            if args[0]=='sudo':return subprocess.CompletedProcess(args,0)
            return real_run(args,*a,**kw)
        for obj,target,kwargs in [
            (mod,'preflight',dict(return_value=(self.live,self.offsets))),
            (mod,'calibration',dict(return_value=self.offsets)),
            (mod,'service',{}),(mod,'ready',dict(return_value={'pid':2})),
            (mod.Path,'home',dict(return_value=self.root)),
            (mod.subprocess,'run',dict(side_effect=run)),
        ]:
            p=patch.object(obj,target,**kwargs); mock=p.start()
            self.addCleanup(p.stop)
            setattr(self,target,mock)
    def contents(self):return {name:path.read_bytes() for name,path in self.paths.items()}
    def test_apply_only_runtime(self):
        mod.apply(True)
        self.assertEqual({name:mod.digest(data) for name,data in self.contents().items()},mod.NEW)
        self.assertEqual(self.config.read_bytes(),b'preserve me')
        self.assertEqual([x.args[0] for x in self.service.call_args_list],['stop','start'])
        self.assertEqual(len(list(self.root.rglob('*.original'))),2)
        mod.apply(True)
        self.assertEqual(self.service.call_count,2)
    def test_previous_prewipe(self):
        self.paths[mod.XY].write_bytes((mod.HERE.parent/'alignment-prewipe'/mod.XY).read_bytes())
        mod.apply(True)
        self.assertEqual({name:mod.digest(data) for name,data in self.contents().items()},mod.NEW)
    def check_previous_update(self, expected, reverse_patches):
        new=mod.candidates(self.original)
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/mod.HOST
            path.write_bytes(new[mod.HOST])
            for filename in reverse_patches:
                subprocess.run(['git','apply','--no-index','-R',
                    str(mod.HERE/filename)],cwd=work,check=True)
            previous={mod.HOST:path.read_bytes(),mod.XY:new[mod.XY]}
        self.assertEqual({name:mod.digest(data) for name,data in previous.items()},expected)
        for name,path in self.paths.items():path.write_bytes(previous[name])
        xy_stat=self.paths[mod.XY].stat()
        mod.apply(True)
        self.assertEqual({name:mod.digest(data) for name,data in self.contents().items()},mod.NEW)
        self.assertEqual(self.paths[mod.XY].stat().st_ino,xy_stat.st_ino)
        self.assertEqual(self.paths[mod.XY].stat().st_mtime_ns,xy_stat.st_mtime_ns)
    def test_update_previous_hot_preparation_only_one_file(self):
        self.check_previous_update(mod.PREVIOUS,('alignment_adc_clock.patch','alignment_service_resume.patch'))
    def test_update_previous_service_resume_only_one_file(self):
        self.check_previous_update(mod.PREVIOUS_RESUME,('alignment_adc_clock.patch',))
    def test_rollback(self):
        self.ready.side_effect=RuntimeError('test startup failure')
        with self.assertRaisesRegex(RuntimeError,'test startup failure'):
            mod.apply(True)
        self.assertEqual(self.contents(),self.original)
        self.assertEqual(self.config.read_bytes(),b'preserve me')
        self.assertEqual([x.args[0] for x in self.service.call_args_list],['stop','start','stop','start'])
    def test_unmatched_no_write(self):
        self.paths[mod.HOST].write_bytes(b'other version')
        before=self.contents()
        with self.assertRaisesRegex(ValueError,'differs'):
            mod.apply(True)
        self.service.assert_not_called()
        self.assertEqual(self.contents(),before)
    def test_dry_run(self):
        mod.apply(False)
        self.service.assert_not_called()
        self.assertEqual(self.contents(),self.original)

if __name__=='__main__':unittest.main(verbosity=2)
