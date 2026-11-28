"""Dispatch the coupon in R30 Klippy with modeled Home/IO. No hardware connection."""
from pathlib import Path
from types import SimpleNamespace
import sys
runtime, config = map(Path, sys.argv[1:3])
sys.path.insert(0,str(runtime/'klippy'))
import klippy, reactor
from toolhead import Move

def replay(failure=None, source='EXTERNAL'):
    loop = reactor.Reactor()
    printer = klippy.Printer(loop,None,dict(config_file=str(config),debuginput=True,start_reason='startup',
                                            software_version='offline-model-replay'))
    printer._read_config()
    t = printer.lookup_object('inventure_tools')
    t.connect()
    head, kin, gm, gc = t.head, t.head.get_kinematics(), t.gm, t.gcode
    gc._handle_ready()
    b = t.board
    raw = dict(tray=0,bin=0,nozzle_contact=1,t0_a=1,t1_a=1)
    b.inputs, b.connected, b.status = {'raw':raw}, True, {'armed':1,'fault':0}
    b.procedure_profiles = ({},{},{})
    def refresh():
        b.inputs_received = b.status_received = loop.monotonic()
        return b.inputs
    refresh()
    b._fresh_inputs = refresh
    t.home._require_native = lambda: None
    t.home.kin = kin
    kin.limits = [(-2.,136.),(-3.,135.),(-.7,139.35)]
    limits = kin.limits[:]
    t.home.xy_references = dict(X={},Y={})
    shutdown = []
    printer.invoke_shutdown = shutdown.append
    # The accepted Home, serial IO and physical heater are modeled.
    gc.gcode_handlers['G28'] = lambda cmd: setattr(t.home,'last_result',dict(coordinate_saved=True,terminal='done'))
    job = Path(__file__).with_name('Inventure_R30_PLA_Dual.gcode')
    positions = []
    head.commanded_pos[:] = [80.,65.,5.,0.]
    head.wait_moves = lambda: None
    head.flush_step_generation = lambda: None
    def move(pos,speed):
        m = Move(head, head.get_position(), pos, speed)
        if m.move_d:
            kin.check_move(m)
            if m.axes_d[3]:
                head.get_extruder().check_move(m,3)
                head.get_extruder().last_position = pos[3]
                positions.append((t.bound_tool, list(pos), t.shared.stepper.get_dir_inverted()[0], m.axes_d[3]))
        if failure == 'supply' and pos[1] < 100 and t.bound_tool == 1:
            raw['t1_a'] = 0
        if failure == 'press' and pos[:2] == [0.,154.5]:
            raise ValueError('Injected failure during T1 press')
        head.commanded_pos[:] = pos
        refresh()
    head.move = move
    gm._handle_ready()
    mon = t.jam.monitor
    mon.source = lambda name:source
    def tick(_):
        refresh()
        mon.print_tool = mon.active_tool()
        if source=='CASSETTE' and mon.print_tool:
            tnum = int(mon.print_tool[-1])
            mon.owned_tool = mon.print_tool
            mon.reports[tnum] = dict(mode=1, live=1, fault=0, received=loop.monotonic())
        return loop.monotonic()
    if source=='CASSETTE':
        # Model the independent MCU lease and periodic channel readback.
        mon.commands = {'mode':SimpleNamespace(send=lambda args: None)}
    loop.pause = tick
    def heat(heater,temp,wait=False):
        heater.can_extrude = bool(temp)
    printer.lookup_object('heaters').set_temperature = heat
    gc.gcode_handlers['M400'] = lambda cmd: None
    gc.gcode_handlers['TURN_OFF_HEATERS'] = lambda cmd: [heat(ex.heater,0) for ex in t.tools]
    try:
        gc.run_script_from_command('INVENTURE_MODEL_PREPARE')
        t.sd.current_file = SimpleNamespace(name=str(job))
        t.sd.work_timer, t.sd.cmd_from_sd = True, True
        for line in job.read_text().splitlines():
            if failure == 'missing_home' and line=='INVENTURE_MODEL_BIN':
                t.home.last_result = None
            gc.run_script_from_command(line)
        assert failure is None
        assert not shutdown and t.bound_tool is None and t.shared.motion_queue is None
        assert kin.limits == limits
        deposited = [(tool,pos) for tool,pos,direction,e in positions if pos[1] < 100]
        assert [tool for j,(tool,pos) in enumerate(deposited) if j==0 or deposited[j-1][0]!=tool] == [0,1,0]
        assert len(deposited)==72 and all(direction==(tool==0) for tool,pos,direction,e in positions)
        assert all(round(pos[2]-(1.635287 if tool else 0),3) in (.2,.4,.6,.8,1.,1.2) for tool,pos in deposited)
        assert all(not ex.heater.can_extrude for ex in t.tools)
        print(source, 'PASS 6 layers, 72 depositing moves, T0/T1/T0, direction, heights, heaters off')
    except printer.command_error:
        if failure=='press':
            assert shutdown and t.bound_tool is None and t.shared.motion_queue is None and kin.limits==limits
        elif failure=='supply':
            assert raw['t1_a'] == 0
        elif failure=='missing_home':
            assert not positions and not any(ex.heater.can_extrude for ex in t.tools)
        else:
            raise
        print('PASS injected',failure)
    finally:
        printer.lookup_object('aio_executor')._handle_disconnect()
        loop.finalize()

replay(source='CASSETTE')
for fault in (None,'press','missing_home','supply'):
    replay(fault)
