#!/usr/bin/env python3
"""Replay the exact recovered runtime, before and after the single-file fix."""
import hashlib
import importlib
import sys
import tempfile
import types
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT/'tests'))
sys.path.insert(0, str(HERE.parent))
import restore_w2 as recovery

_, files, _ = recovery.capsule()
temp = tempfile.TemporaryDirectory()
path = Path(temp.name)
for name, data in files.items():
    if name.startswith('runtime/klippy/extras/inventure_') and name.endswith('.py'):
        (path/Path(name).name).write_bytes(data)
package = types.ModuleType('orange_pi')
package.__path__ = [str(path)]
sys.modules['orange_pi'] = package
old = importlib.import_module('orange_pi.inventure_nozzle_xy')
spec = importlib.util.spec_from_file_location('orange_pi.nozzle_xy_prewipe', HERE/'inventure_nozzle_xy.py')
new = importlib.util.module_from_spec(spec)
spec.loader.exec_module(new)
from test_orange_pi_nozzle_xy_core import XYPlan
from orange_pi.inventure_factory_core import E_STEPS_PER_MM, FactoryError
from orange_pi.inventure_z_home import NOZZLE_Z_CLEARANCE_STEPS

def run(module, oem=True):
    xy = module.xy_alignment_parameters({'OEM_WIZARD': 1, 'X_MODE': 'OEM_R0323'} if oem else {})
    model = XYPlan(xy)
    model.program = module.NozzleXYProgram(model.p, model.settings)
    result = model.run()
    return model, result

class PrewipeTest(unittest.TestCase):
    def test_oem_sequence_and_unchanged_pattern(self):
        before, previous = run(old)
        after, result = run(new)
        self.assertEqual(previous, result)
        self.assertEqual(result['printed_segments'], {'T0':28, 'T1':28})
        self.assertEqual([len(x) for x in result['references'].values()], [2,3])
        self.assertEqual([a for _,_,_,a in before.timeline if a.get('e')],
                         [a for _,_,_,a in after.timeline if a.get('e')])
        self.assertEqual([a for _,_,_,a in before.timeline if a['kind']=='z_contact_move'],
                         [a for _,_,_,a in after.timeline if a['kind']=='z_contact_move'])
        self.assertEqual([a for _,_,_,a in before.timeline if a['kind']=='xy_set_temperature'],
                         [a for _,_,_,a in after.timeline if a['kind']=='xy_set_temperature'])
        self.assertEqual([a['axis'] for k,_,_,a in after.timeline if k=='home'], ['Y','X','Z'])
        self.assertEqual(sum(round(abs(a.get('e',0))*E_STEPS_PER_MM) for _,_,_,a in after.timeline),
                         new.xy_pattern_e_budget(after.xy))
        self.assertEqual(after.position, 0)
        for t in (0,1):
            trace=[(k,z,a) for k,tool,z,a in after.timeline if tool==t]
            probe=[i for i,(k,z,a) in enumerate(trace) if k=='nozzle_z_refine']
            ready,=[i for i,(k,z,a) in enumerate(trace) if k=='dual_heat_wait' and a.get('oem_probe')]
            wipe_start,=[i for i,(k,z,a) in enumerate(trace) if k=='module' and a['name']==f'preprobe_wipe_t{t}' and a['state']=='start']
            wipe_done,=[i for i,(k,z,a) in enumerate(trace) if k=='module' and a['name']==f'preprobe_wipe_t{t}' and a['state']=='done']
            pad=max(i for i,(k,z,a) in enumerate(trace[:probe[0]]) if a.get('leg')=='z_contact_pad')
            print_start=next(i for i,(k,z,a) in enumerate(trace) if k=='phase' and a['name'].startswith('PRINT'))
            self.assertTrue(ready<wipe_start<wipe_done<pad<probe[0]<=probe[-1]<print_start)
            self.assertEqual(len(probe), (2,3)[t])
            self.assertFalse(any(k=='dual_heat_wait' or a.get('e') for k,z,a in trace[wipe_start:probe[-1]+1]))
            self.assertLessEqual(trace[wipe_start][1],after.start-NOZZLE_Z_CLEARANCE_STEPS+1000)
            self.assertTrue(any(k=='move' for k,z,a in trace[wipe_start:wipe_done]))
        self.assertEqual([t for k,t,z,a in after.timeline if k=='nozzle_z_refine'],[0,0,1,1,1])
    def test_non_oem_identical(self):
        b,br=run(old,False)
        a,ar=run(new,False)
        self.assertEqual(b.timeline,a.timeline)
        self.assertEqual(br,ar)
    def test_failed_wipe_stops_before_probe(self):
        xy=new.xy_alignment_parameters({'OEM_WIZARD':1,'X_MODE':'OEM_R0323'})
        model=XYPlan(xy)
        class BrokenWipe(new.NozzleXYProgram):
            def clean(self,next_direction=None):
                raise FactoryError('wipe stopped')
                yield
        model.program=BrokenWipe(model.p,model.settings)
        with self.assertRaisesRegex(FactoryError,'wipe stopped'):
            model.run()
        self.assertFalse(any(k=='nozzle_z_refine' or a.get('e') for k,t,z,a in model.timeline))
    def test_failed_t1_wipe_never_probes_or_prints_t1(self):
        xy=new.xy_alignment_parameters({'OEM_WIZARD':1,'X_MODE':'OEM_R0323'})
        model=XYPlan(xy)
        class BrokenT1Wipe(new.NozzleXYProgram):
            def clean(self,next_direction=None):
                if self.p['tool']==1:
                    raise FactoryError('T1 wipe stopped')
                return (yield from super().clean(next_direction))
        model.program=BrokenT1Wipe(model.p,model.settings)
        with self.assertRaisesRegex(FactoryError,'T1 wipe stopped'):
            model.run()
        self.assertEqual([t for k,t,z,a in model.timeline if k=='nozzle_z_refine'],[0,0])
        self.assertFalse(any(t==1 and a.get('e') for k,t,z,a in model.timeline))
    def test_probe_limits_unchanged(self):
        b,_=run(old)
        a,_=run(new)
        self.assertEqual([x for k,t,z,x in b.timeline if k=='nozzle_z_refine'],
                         [x for k,t,z,x in a.timeline if k=='nozzle_z_refine'])

if __name__=='__main__':
    unittest.main(verbosity=2)
