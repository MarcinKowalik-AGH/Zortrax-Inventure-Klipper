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
    def prepare(self, cancel=False, fault=False):
        fixture=pad.NozzlePadHostTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        host=fixture.host()
        device=host.device
        device.hot=(230.,230.)
        # Match control_stop_all(): STOP while a PAD session is active
        # must switch the real MCU to OFF, not leave it in SERVICE.
        original_control=device.control
        def control(args):
            was_pad=(device.session and device.session['active']
                     and any(x[0]==8 for x in device.calls))
            if args==[1,2] and host.control_reply['latched']:
                return dict(host.control_reply,active=0,reject=4)
            reply=original_control(args)
            if args[0]==2 and was_pad:
                host.control_reply.update(mode=0,armed=0)
                reply.update(mode=0,armed=0)
            return reply
        host.commands['control']=pad.Wire(control)
        original_factory=device.query_factory
        def factory(args):
            if args[0]==11:
                self.assertEqual(host.control_reply['mode'],2)
                self.assertFalse(device.session['active'])
                device.calls.append(tuple(args))
                return pad.DualNozzleDevice.query_factory(device,[4,*args[1:]])
            return original_factory(args)
        host.commands['factory_session']=pad.Wire(factory)

        host.nozzle_xy_abi=host.alignment_stages_abi=1
        host.operator_settings=types.SimpleNamespace(require_door_restored=lambda:None)
        probes=[]
        def local_probe(args):
            action,owner,token,span,interval,repeats=args
            self.assertEqual(action,1)
            device._settle()
            self.assertEqual(device.session['token'],owner)
            self.assertEqual(device.session['tool'],0)
            self.assertEqual(device.z,137*pad.Z_STEPS_PER_MM)
            self.assertLessEqual(abs(host.temperatures[0]-200.),5.)
            self.assertEqual(device.e_moves,[(0,4800),(1,4800)])
            self.assertEqual([x[0] for x in device.wipe_moves],[0,0,0,1,1,1,0,0,0])
            probes.append(tuple(args))
            return dict(owner=owner,token=token,tool=0,active=1,status=0,reject=0,
                        net_steps=0,best_steps=0,cycles=0,non_improvements=0,
                        up_steps=0,down_steps=0)
        host.commands['nozzle_z_test']=pad.Wire(local_probe)
        host.printer.objects['inventure_tools']=types.SimpleNamespace(print_inlet_allowed=lambda *a,**kw:True)
        for name in ('extruder','extruder1'):
            heater=object()
            host.printer.objects[name]=types.SimpleNamespace(get_heater=lambda h=heater:h)
        def inputs():
            sample=device.inputs()
            sample['raw'].update(tray=0,bin=0)
            return sample
        host._fresh_inputs=inputs
        # Verify the only exemption is a single, owned SERVICE request.
        original_query=host._control_query
        checked=[]
        def query(action=0,mode=0,**kw):
            owner=kw.get('alignment_owner')
            if owner is not None:
                self.assertIs(host.nozzle_z_context,owner)
                self.assertEqual((action,mode),(1,2))
                self.assertEqual(host.control_reply['mode'],0)
                with self.assertRaisesRegex(ValueError,'Nozzle Z test owns'):
                    original_query(1,2)
                with self.assertRaisesRegex(ValueError,'Load test was stopped'):
                    host._thermal_query_send(host.commands['output'],[1,6,40,1500,240,1],
                                             start=True,owner=owner)
                with self.assertRaisesRegex(ValueError,'Load test was stopped'):
                    original_query(1,1,alignment_owner=owner)
                checked.append(True)
                if cancel:
                    host.cmd_nozzle_xy_test(door.Command(ACTION='STOP',RUN_ID=host.nozzle_xy_run['run_id']))
                if fault:
                    host.control_reply['latched']=1
            return original_query(action,mode,**kw)
        host._control_query=query

        cmd=door.Command(ACTION='START',ACK='XY_PATTERN_SURFACE_READY',OEM_WIZARD=1,
                         X_MODE='OEM_R0323',T0_TARGET=230,T1_TARGET=230)
        host.cmd_nozzle_xy_test(cmd)
        first=host.load_test_context
        fixture.advance(host,lambda:host.nozzle_z_context is None or
                        host.load_test_context is not first)
        # Ensure the timer completes the actual child before the handoff.
        fixture.advance(host,lambda:host.nozzle_z_context is None or
                        host.load_test_context is not None and host.load_test_context is not first)
        self.assertEqual(checked,[True])
        self.assertEqual(device.e_moves,[(0,4800),(1,4800)])
        self.assertEqual([x[0] for x in device.wipe_moves],[0,0,0,1,1,1])
        if cancel or fault:
            self.assertIsNone(host.nozzle_z_context)
            self.assertIsNone(host.load_test_context)
            self.assertEqual(host.nozzle_xy_run['phase'],'stopped' if cancel else 'failed')
            self.assertEqual(host.control_reply['mode'],0)
            self.assertTrue(all(not device.output(ch)['duty'] for ch in (6,7)))
            self.assertNotIn(('control',1,2),device.packets)
            return
        assert host.nozzle_xy_run['phase']=='printing',host.nozzle_xy_run
        self.assertIn(('control',1,2),device.packets)
        self.assertEqual(device.e_moves,[(0,4800),(1,4800)])
        self.assertEqual([x[0] for x in device.wipe_moves],[0,0,0,1,1,1])
        self.assertEqual([row[0] for row in device.calls if row[0]!=2],[8,9])
        self.assertEqual(host.load_test_context['factory']['operation'],'NOZZLE_XY_PRINT')
        self.assertEqual(host.nozzle_xy_run['preparation']['retract_e_steps'],
                         {'XYZ_T0_RETRACT':-4800,'XYZ_T1_RETRACT':-4800})
        self.assertFalse(fixture.saved.exists())
        # Do not stop at host child allocation: allow the new owner to issue
        # and receive the actual action-11 factory-session start packet.
        fixture.advance(host,lambda:host.nozzle_z_context is None or
                        any(row[0]==11 for row in device.calls))
        self.assertIsNotNone(host.nozzle_z_context,host.nozzle_xy_run)
        self.assertEqual([row[0] for row in device.calls if row[0]!=2],[8,9,11])
        self.assertTrue(device.session['active'])
        self.assertEqual(device.session['token'],host.load_test_context['factory']['token'])
        self.assertEqual(device.e_moves,[(0,4800),(1,4800)])
        fixture.advance(host,lambda:host.nozzle_z_context is None or probes)
        self.assertIsNotNone(host.nozzle_z_context,host.nozzle_xy_run)
        self.assertEqual(len(probes),1)
        host.cmd_nozzle_xy_test(door.Command(ACTION='STOP',RUN_ID=host.nozzle_xy_run['run_id']))
        self.assertIsNone(host.nozzle_z_context)

    def test_hot_preparation_real_executor(self):
        self.prepare()
    def test_stop_invalidates_queued_service_reacquisition(self):
        self.prepare(cancel=True)
    def test_mcu_refusal_prevents_xy_start(self):
        self.prepare(fault=True)

if __name__=='__main__':unittest.main(verbosity=2)
