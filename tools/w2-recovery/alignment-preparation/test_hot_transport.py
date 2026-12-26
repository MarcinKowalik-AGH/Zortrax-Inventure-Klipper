"""Run the W2 host executor and wire model through the real hot-prep session."""
import sys
import types
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import test_preparation as support

# Redirect the historical host fixtures to the exact recovered W2 package.
import test_orange_pi_door_policy as door
import test_orange_pi_nozzle_pad_host as pad
import apply as installer
(support.path/installer.HOST).write_bytes(installer.candidates({
    name:(support.path/name).read_bytes() for name in installer.NEW})[installer.HOST])
(support.path/installer.XY).write_bytes((installer.HERE/installer.XY).read_bytes())
sys.modules['orange_pi.inventure_nozzle_xy']=support.new
from orange_pi.inventure_mcu import InventureMCU
door.adapter.InventureMCU=InventureMCU

class TransportTest(unittest.TestCase):
    def test_hot_preparation_real_executor(self):
        fixture=pad.NozzlePadHostTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        host=fixture.host()
        device=host.device
        device.hot=(230.,230.)
        host.nozzle_xy_abi=host.alignment_stages_abi=1
        host.operator_settings=types.SimpleNamespace(require_door_restored=lambda:None)
        host.commands['nozzle_z_test']=pad.Wire(lambda args: self.fail('unexpected Z probe'))
        host.printer.objects['inventure_tools']=types.SimpleNamespace(print_inlet_allowed=lambda *a,**kw:True)
        for name in ('extruder','extruder1'):
            heater=object()
            host.printer.objects[name]=types.SimpleNamespace(get_heater=lambda h=heater:h)
        def inputs():
            sample=device.inputs()
            sample['raw'].update(tray=0,bin=0)
            return sample
        host._fresh_inputs=inputs
        # The historical fixture only supplies a fake SERVICE owner; the real
        # executor still sends and verifies all factory/motion/thermal packets.
        cmd=door.Command(ACTION='START',ACK='XY_PATTERN_SURFACE_READY',OEM_WIZARD=1,
                         X_MODE='OEM_R0323',T0_TARGET=230,T1_TARGET=230)
        host.cmd_nozzle_xy_test(cmd)
        first=host.load_test_context
        fixture.advance(host,lambda:host.nozzle_z_context is None or
                        host.load_test_context is not first)
        # Ensure the timer completes the actual child before the handoff.
        fixture.advance(host,lambda:host.nozzle_z_context is None or
                        host.load_test_context is not None and host.load_test_context is not first)
        assert host.nozzle_xy_run['phase']=='printing',host.nozzle_xy_run
        self.assertEqual(device.e_moves,[(0,4800),(1,4800)])
        self.assertEqual([x[0] for x in device.wipe_moves],[0,0,0,1,1,1])
        self.assertEqual([row[0] for row in device.calls if row[0]!=2],[8,9])
        self.assertEqual(host.load_test_context['factory']['operation'],'NOZZLE_XY_PRINT')
        self.assertEqual(host.nozzle_xy_run['preparation']['retract_e_steps'],
                         {'XYZ_T0_RETRACT':-4800,'XYZ_T1_RETRACT':-4800})
        self.assertFalse(fixture.saved.exists())
        host.cmd_nozzle_xy_test(door.Command(ACTION='STOP',RUN_ID=host.nozzle_xy_run['run_id']))
        self.assertIsNone(host.nozzle_z_context)

if __name__=='__main__':unittest.main(verbosity=2)
