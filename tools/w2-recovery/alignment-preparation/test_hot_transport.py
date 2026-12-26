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
image=installer.candidates({name:(support.path/name).read_bytes() for name in installer.NEW})[installer.HOST]
abi2 = '--abi2' in sys.argv
if abi2:
    sys.argv.remove('--abi2')
    sys.path.insert(0,str(installer.HERE.parent/'alignment-abi2'))
    import pair
    image=pair.update(image)
(support.path/installer.HOST).write_bytes(image)
(support.path/installer.XY).write_bytes((installer.HERE/installer.XY).read_bytes())
sys.modules['orange_pi.inventure_nozzle_xy']=support.new
from orange_pi.inventure_mcu import InventureMCU
door.adapter.InventureMCU=InventureMCU

class TransportTest(unittest.TestCase):
    def prepare(self, cancel=False, fault=False, adc_race=False, truly_stale=False, full=False):
        fixture=pad.NozzlePadHostTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        host=fixture.host()
        device=host.device
        device.hot=(230.,230.)
        original_refresh=device.refresh_heaters
        def refresh_heaters(context):
            original_refresh(context)
            for i in (0,1):
                if host.temperatures[i]<25.:
                    host.temperatures[i]=25.
                    host.raw_adc[i]=round(25.*4095./660.)
        device.refresh_heaters=refresh_heaters
        device.touch_heights=(round(138.5*pad.Z_STEPS_PER_MM),round(137.95*pad.Z_STEPS_PER_MM))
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
            if args[0]==7:
                device.calls.append(tuple(args))
                return pad.DualNozzleDevice.query_factory(device,[5,*args[1:]])
            return original_factory(args)
        host.commands['factory_session']=pad.Wire(factory)

        host.nozzle_xy_abi=1
        host.alignment_stages_abi=2 if abi2 else 1
        host.operator_settings=types.SimpleNamespace(require_door_restored=lambda:None)
        probes=[]
        xy_extrusion=[]
        probe_state={}
        seen_512=[]
        def local_probe(args):
            action,owner,token,span,interval,repeats=args
            tool=device.session['tool']
            if action:
                device._settle()
                self.assertEqual(device.session['token'],owner)
                self.assertEqual(device.z,137*pad.Z_STEPS_PER_MM)
                self.assertLessEqual(abs(host.temperatures[tool]-200.),5.)
                self.assertEqual(device.e_moves,[(0,4800),(1,4800)])
                if not probes:
                    self.assertEqual([x[0] for x in device.wipe_moves],[0,0,0,1,1,1,0,0,0])
                probes.append((tool,tuple(args)))
                probe_state.clear()
                probe_state.update(owner=owner,token=token,tool=tool,active=1,status=0,reject=0,
                    net_steps=0,best_steps=0,cycles=0,non_improvements=0,up_steps=0,down_steps=0)
            elif full and probe_state['active']:
                self.assertEqual((owner,token),(probe_state['owner'],probe_state['token']))
                rise=(1476,534)[tool] if abi2 else (955,745)[tool]
                cycles,down=202,202
                if abi2:
                    # Exercise real host validation at, above, and just before
                    # the qualifying release count for each nozzle.
                    terminal=(677,645)[tool]
                    if probe_state['cycles']==0:
                        seen_512.append(tool)
                        net,down,stable=((1478,711,36),(535,512,68))[tool]
                        probe_state.update(cycles=512,net_steps=net,best_steps=rise,
                            up_steps=down+net,down_steps=down,non_improvements=stable)
                        return dict(probe_state)
                    if probe_state['cycles']==512:
                        down=probe_state['down_steps']+terminal-513
                        probe_state.update(cycles=terminal-1,non_improvements=200,
                            up_steps=down+probe_state['net_steps'],down_steps=down)
                        return dict(probe_state)
                    cycles=terminal
                    down=probe_state['down_steps']+1+probe_state['net_steps']-rise
                device.z+=rise
                device.motion=None
                device.contact=False
                probe_state.update(active=0,status=1,net_steps=rise,best_steps=rise,
                    cycles=cycles,non_improvements=201,up_steps=rise+down,down_steps=down)
            return dict(probe_state)
        original_move=device.move
        def move(args):
            if args[0]!=1 or not args[5] or host.load_test_context['factory']['operation']!='NOZZLE_XY_PRINT':
                return original_move(args)
            # Model the existing XY owner guard separately from the PAD
            # retract-only model. E requires the selected tool's Z samples.
            device._settle()
            _,directions,a,b,z,e,rate,_,_,mask,value,_,_=args
            tool=device.session['tool']
            self.assertEqual(sum(t==tool for t,_ in probes),(2,3)[tool])
            self.assertFalse(probe_state['active'] or device.contact or z)
            self.assertGreaterEqual(host.temperatures[tool],205.)
            self.assertLess(host.temperatures[tool],240.)
            self.assertTrue(device.tray)
            origin=device.xy
            xy_extrusion.append((tool,tuple(args)))
            if (a or b) and mask & (device.CONTACT | device.TRAY):
                args=[*args[:9],mask&3,value&3,*args[11:]]
            reply=pad.DualNozzleDevice.move(device,args)
            if a or b:
                ma=a if directions&1 else -a;mb=b if directions&2 else -b
                device.motion.update(xy_start=origin,xy_delta=((ma+mb)/1280.,(ma-mb)/1280.))
            return reply
        host.commands['motion']=pad.Wire(move)
        host.commands['nozzle_z_test']=pad.Wire(local_probe)
        host.printer.objects['inventure_tools']=types.SimpleNamespace(print_inlet_allowed=lambda *a,**kw:True)
        for name in ('extruder','extruder1'):
            heater=object()
            host.printer.objects[name]=types.SimpleNamespace(get_heater=lambda h=heater:h)
        adc_injections=[]
        def inputs():
            sample=device.inputs()
            sample['raw'].update(tray=0,bin=0)
            ctx=host.load_test_context
            action=((ctx or {}).get('factory',{}).get('action') or {})
            if action.get('kind') in ('xyz_heat_start','dual_heat_start') and (adc_race or truly_stale):
                # Serial query yields to an ADC callback whose receive clock
                # is newer than the _factory_action entry clock.
                host.reactor.now += .010
                host.adc_received[0]=host.reactor.monotonic() if not truly_stale else host.reactor.monotonic()-1.05
                host.adc_received[1]=host.reactor.monotonic()
                adc_injections.append(action['kind'])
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
        if abi2:
            for _, settings in host.nozzle_z_context['parameters'].values():
                self.assertEqual(settings['z_stable_cycles'],201)
                self.assertIsNone(settings['z_max_cycles'])
        first=host.load_test_context
        fixture.advance(host,lambda:host.nozzle_z_context is None or
                        host.load_test_context is not first)
        # Ensure the timer completes the actual child before the handoff.
        fixture.advance(host,lambda:host.nozzle_z_context is None or
                        host.load_test_context is not None and host.load_test_context is not first)
        if truly_stale:
            self.assertEqual(adc_injections,['xyz_heat_start'])
            self.assertEqual(host.nozzle_xy_run['phase'],'failed')
            self.assertEqual(host.nozzle_xy_run['error'],'T0 ADC is stale at dual nozzle heat start')
            self.assertFalse(any(row[:2]==('output',1) for row in device.packets))
            self.assertEqual(device.e_moves,[])
            self.assertEqual(device.wipe_moves,[])
            self.assertEqual(checked,[])
            return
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
        if adc_race:self.assertEqual(adc_injections,['xyz_heat_start','dual_heat_start'])
        if full:
            fixture.advance(host,lambda:host.nozzle_z_context is None,timeout=1800.)
            self.assertEqual(host.nozzle_xy_run['phase'],'select',host.nozzle_xy_run)
            self.assertEqual(host.nozzle_xy_run['printed_segments'],{'T0':28,'T1':28})
            self.assertEqual([t for t,_ in probes],[0,0,1,1,1])
            if abi2:self.assertEqual(seen_512,[0,0,1,1,1])
            self.assertEqual([r[0] for r in device.calls if r[0]!=2],[8,9,11,7])
            self.assertEqual(sum(args[5] for _,args in xy_extrusion),
                             host.nozzle_xy_run['budget'])
            self.assertEqual(device.z,0)
            self.assertFalse(fixture.saved.exists())
            return
        host.cmd_nozzle_xy_test(door.Command(ACTION='STOP',RUN_ID=host.nozzle_xy_run['run_id']))
        self.assertIsNone(host.nozzle_z_context)

    def test_adc_arrives_during_both_heat_start_queries(self):
        self.prepare(adc_race=True)
    def test_truly_stale_adc_still_stops_without_heating(self):
        self.prepare(truly_stale=True)
    def test_full_alignment_with_adc_arrival_race(self):
        self.prepare(adc_race=True,full=True)
    def test_hot_preparation_real_executor(self):
        self.prepare()
    def test_stop_invalidates_queued_service_reacquisition(self):
        self.prepare(cancel=True)
    def test_mcu_refusal_prevents_xy_start(self):
        self.prepare(fault=True)

if __name__=='__main__':unittest.main(verbosity=2)
