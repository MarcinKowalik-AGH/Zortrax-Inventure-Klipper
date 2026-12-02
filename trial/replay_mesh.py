"""Exercise the installed Fluidd/OLED mesh entry points with modeled PC14 heights."""
import json
from math import isclose
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from validate import read_config

runtime, config = map(Path, sys.argv[1:3])
sys.path.insert(0, str(runtime/'klippy'))
import reactor
from extras.inventure_pad_mesh import DEFAULT, GRID_COUNT, POINTS, STEPS_PER_MM, raw_point, service_head_xy


def check_fan_feedback(board, now):
    heaters = [dict(duty=0), dict(duty=0)]
    context = dict(tool=0, target=200., limit=220., duty=0, fan_counter=10,
                   deadline=now+30., hold_started=None, reached_target=False,
                   factory_preparing=True, factory=dict(dual_heaters=heaters))
    with patch.multiple(board, _feeder_service_preflight=lambda **kwargs: None,
                        status_received=now, status=dict(cable=0, fault=0, p0=10),
                        load_test_context=context):
        for raw, duty, must_stop in ((249, 0, False), (254, 0, False), (255, 0, True), (249, 60, True)):
            # At raw 249–254 the host sees 40.x C, while the MCU sees 40 C.
            temperature = raw * 660. / 4095
            context['fan_deadline'] = now - 1.
            heaters[1]['duty'] = duty
            with patch.object(board, 'panel_temperature',
                              side_effect=lambda tool, _: (temperature if tool == 0 else 39., 'valid')):
                try:
                    board._load_test_safety(context)
                except ValueError as exc:
                    assert must_stop and 'No F0 hotend cooling fan pulses' in str(exc)
                else:
                    assert not must_stop and context['fan_deadline'] > now
    print('PASS SERVICE mesh fan demand matches ADC rounding and still stops on missing tachometer during heating')


def exercise(printer, loop, temporary):
    gc = printer.lookup_object('gcode')
    gm = printer.lookup_object('gcode_move')
    mesh = printer.lookup_object('inventure_pad_mesh')
    head = printer.lookup_object('toolhead')
    board = printer.lookup_object('inventure_mcu')
    menu = board.zortrax
    printer.get_start_args()['config_file'] = str(temporary/config.name)
    mesh.path = temporary/mesh.path.name
    shutil.copyfile(config.with_name('inventure_nozzle_pad.json'), temporary/'inventure_nozzle_pad.json')
    level = temporary/'inventure_platform_level.json'
    level.write_text(json.dumps(dict(schema=1, method='r0323_platform_level', source='T0_PC14', deformed=False)))
    mesh.bed.handle_connect()
    gc._handle_ready()
    gm._handle_ready()
    mesh._ready()
    run = gc.run_script_from_command

    def reject(line, reason):
        try:
            run(line)
        except printer.command_error as exc:
            assert reason in str(exc), str(exc)
        else:
            raise AssertionError('Expected refusal for '+line)

    actions, jobs = [], []
    raw = dict(tray=0, bin=0, nozzle_contact=1, z_bottom=1)
    board.connected = board.allow_actuators = board.door_policy_global = True
    check_fan_feedback(board, loop.monotonic())
    board.nozzle_z_dual_abi = 1
    board.commands['factory_session'] = object()
    board._z_home_mcu_available = lambda: True
    board._factory_motion_available = lambda tool: True
    board._fresh_inputs = lambda: dict(raw=raw)
    board._operator_service_preflight = lambda: None
    board._enter_operator_service = lambda: actions.append('SERVICE')
    board._nozzle_service_cutoff = lambda tool, target: 220.
    board._load_test_emit = lambda *args: None
    board._door_policy_query = lambda: dict(enabled=True, front_door_closed=False, lid_closed=True, reject=None)
    head.wait_moves = lambda: None
    stopped = True

    def control(action):
        assert action == 2
        actions.append('STOP')
        return dict(active=int(not stopped), armed=int(not stopped), reject=0)

    board._control_query = control
    heights = [-123, -87, 0, -2, 53]
    depth = 111816

    def operation(gcmd, operation, nozzle_parameters, platform):
        assert operation == 'PLATFORM_LEVEL'
        assert len(platform.dual_heaters) == 2
        assert all(heater['target'] == 200. for heater in platform.dual_heaters)
        ctx = dict(timer=loop.register_timer(lambda t: loop.NEVER), factory=dict(
            platform_level_run=platform.run, module_stack=[], operation=operation,
            z_home_settings=nozzle_parameters[1], selection_commanded=True,
            move=None, homed=[], heat_started=False, parameters=nozzle_parameters[0]))
        board.load_test_context = ctx

        def action(kind, **values):
            yield dict(kind=kind, **values)

        def position(target, stage=None):
            yield from action('move_z', steps=target)
            platform.z_steps = target

        def travel(xy):
            yield from action('move_xy', xy=xy)
            platform.xy = xy

        def center():
            yield from travel(platform.center)
            yield from action('contact', point=2, stable=platform.settings['z_stable_cycles'])
            return depth, 160

        def reference(span, stable):
            assert span == 15 and platform.z_steps == depth - 3 * STEPS_PER_MM
            coords = [raw_point(point, platform.center) for point in POINTS]
            index = coords.index(platform.xy)
            yield from action('contact', point=index, stable=stable)
            platform.z_steps = depth - heights[index]
            return platform.z_steps

        platform.prepare = lambda: action('prepare')
        platform.heat_and_select_t0 = lambda: action('level_heat')
        platform.center_reference = center
        platform._z_position = position
        platform._travel = travel
        platform._reference = reference
        jobs.append((ctx, platform.execute()))

    board._factory_start = operation

    def finish():
        ctx, program = jobs.pop()
        reply = None
        while True:
            action = program.send(reply)
            actions.append(action)
            reply = None
            if action['kind'] == 'home':
                assert action['axis'] == 'Z'
                reply = dict(ok=True)
            elif action['kind'] == 'done':
                try:
                    board._factory_action(ctx, action)
                except ValueError as exc:
                    board._load_test_cancel(str(exc), phase='failed')
                break
        mesh._complete(loop.monotonic())

    assert mesh.resolve('AUTO') is None and gm.move_transform is None
    assert mesh.get_status(loop.monotonic())['tune'] == dict(pads=[], next_pad=None, service=None)
    reject('BED_MESH_CALIBRATE', 'both doors closed')
    assert not actions and not jobs
    board._door_policy_query = lambda: dict(enabled=False, front_door_closed=False, lid_closed=False, reject=None)
    raw['tray'] = 1
    reject('BED_MESH_CALIBRATE', 'seated tray')
    assert not actions and not jobs
    raw['tray'] = 0
    macro = 'BED_MESH_CALIBRATE'
    run(macro)
    assert mesh.measuring and not mesh.path.exists() and gm.move_transform is None
    ctx = board.load_test_context
    factory = ctx['factory']
    factory.update(homed=['X', 'Y'], position=[10., 20., 80.], heat_started=True,
                   move=dict(home=False, counts=(1280, -640, 0, 0), identity=(4, 7)))
    ctx.update(tool=0, target=200., motion=dict(run=4, token=7, phase='running',
                                               drivers=dict(A=dict(sent=640), B=dict(sent=320))))
    board.panel_temperature = lambda tool, now: ((198., 176.)[tool], 'valid')
    status = mesh.get_status(loop.monotonic())['tune']
    assert status['service'] == dict(head_xy=[10.25, 20.75], limits_xy=[-5., 0., 155., 155.], nozzles=[
        dict(actual=198., target=200.), dict(actual=176., target=0.)])
    assert len(status['pads']) == 5 and all(p['height'] is None for p in status['pads'])
    assert service_head_xy(factory, dict(ctx['motion'], token=8)) == [10., 20.]
    factory['move'].update(home=True, action=dict(axis='X'))
    assert service_head_xy(factory, ctx['motion']) is None
    factory['move'] = None
    finish()
    contacts = [(a['point'], a['stable']) for a in actions if isinstance(a, dict) and a['kind'] == 'contact']
    assert contacts == [(2, 101), (0, 151), (1, 151), (4, 151), (3, 151)]
    assert [a['kind'] for a in actions[-5:-1]] == ['level_heaters_off', 'home', 'move_xy', 'done']
    assert actions[-1] == 'STOP' and mesh.run['phase'] == 'saved'
    payload = mesh.bed.get_status()
    assert payload['profile_name'] == DEFAULT and set(payload['profiles']) == {DEFAULT}
    assert len(payload['mesh_matrix']) == len(payload['mesh_matrix'][0]) == GRID_COUNT
    assert payload['mesh_matrix'][GRID_COUNT//2][GRID_COUNT//2] == 0.
    for (row, column), signed in zip(((0, -1), (0, 0), (10, 10), (-1, -1), (-1, 0)), heights):
        assert isclose(payload['mesh_matrix'][row][column], signed / STEPS_PER_MM, abs_tol=.000001)
    assert gm.move_transform is None
    assert mesh.get_status(loop.monotonic())['measured'] == len(POINTS) == 5
    tune = mesh.get_status(loop.monotonic())['tune']
    assert tune['service'] is None and tune['next_pad'] is None
    assert [pad['height'] for pad in tune['pads']] == [step / STEPS_PER_MM for step in heights]
    heaters = [dict(tool=0, target=230.), dict(tool=1, target=235.)]
    calibration = dict(heat_started=False, dual_heaters=heaters)
    board.load_test_context = dict(pad_run_id='nozzle-xyz', factory=calibration)
    for heating, targets in ((False, (0., 0.)), (True, (230., 235.)), (True, (100., 100.))):
        calibration['heat_started'] = heating
        if heating:
            for heater, target in zip(heaters, targets):
                heater['target'] = target
        tune = mesh.get_status(loop.monotonic())['tune']
        assert tune['service'] == dict(head_xy=None, limits_xy=None, nozzles=[
            dict(actual=198., target=targets[0]), dict(actual=176., target=targets[1])])
        assert tune['next_pad'] is None
    board.load_test_context = None
    board.platform_level_run = dict(run_id='separate-leveling', phase='candidate',
                                    heights_steps={2: 8, 4: 20}, t0_center_xy_mm=[81.7, 68.34375])
    tune = mesh.get_status(loop.monotonic())['tune']
    assert tune['next_pad'] is None
    assert [pad['height'] for pad in tune['pads']] == [None, None, 8 / STEPS_PER_MM, None, 20 / STEPS_PER_MM]
    board.platform_level_run = None
    print('PASS Tune live CoreXY SERVICE position, nozzle calibration heating and cooldown targets, saved pad heights')
    print('PASS Tune Calibrate, five signed PC14 measurements, T0, safe finish and native bed_mesh data')

    run('BED_MESH_PROFILE SAVE=pla')
    run('BED_MESH_CLEAR')
    assert not mesh.bed.get_status()['profile_name'] and mesh.resolve('AUTO') == 'pla'
    run('BED_MESH_PROFILE LOAD=inventure_pads')
    run('BED_MESH_PROFILE REMOVE=pla')
    mesh.records, mesh.selected = {}, None
    mesh._ready()
    assert mesh.resolve('AUTO') == DEFAULT and mesh.bed.get_status()['profile_name'] == DEFAULT
    print('PASS Tune LOAD/SAVE/CLEAR/REMOVE and profile reload from disk')

    def panel(caption):
        view = menu.view
        view.selected = [label for label, _ in view.options].index(caption)
        run(menu.panel_select_command(True))

    oled = printer.lookup_object('inventure_oled')
    oled.oem_menu.open_page('klipper_control')
    menu.open_operator_page()
    panel('Bed mesh (5 points)')
    assert menu.view.kind == 'confirm' and not jobs
    panel('Measure 5 pads')
    assert mesh.measuring and menu.view.animated and len(jobs) == 1
    original = mesh.path.read_bytes()
    panel('Cancel')
    jobs.clear()
    mesh._complete(loop.monotonic())
    assert mesh.run['phase'] == 'cancelled' and mesh.path.read_bytes() == original

    stopped = False
    run('BED_MESH')
    finish()
    assert mesh.run['phase'] == 'failed' and mesh.path.read_bytes() == original
    stopped = True
    heights[0] = 900
    run('BED_MESH')
    finish()
    assert 'span exceeds' in mesh.run['error'] and mesh.path.read_bytes() == original
    level.write_text(level.read_text()+'\n')
    reject('BED_MESH_PROFILE LOAD=inventure_pads', 'predates the saved platform')
    assert mesh.resolve('NONE') is None
    print('PASS OLED selection and cancel, enabled/disabled Door lock, PC13, STOP refusal, stale profile and out-of-range data')


if __name__ == '__main__':
    loop = reactor.Reactor()
    printer = read_config(loop, config, 'offline-pad-mesh-replay')
    try:
        with TemporaryDirectory(prefix='inventure-mesh-replay-') as name:
            exercise(printer, loop, Path(name))
    finally:
        printer.lookup_object('aio_executor')._handle_disconnect()
        loop.finalize()
