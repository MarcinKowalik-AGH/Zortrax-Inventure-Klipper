"""Replay the installed manual platform controls with a modeled PE12 edge."""
from pathlib import Path
from tempfile import TemporaryDirectory

from replay_spool import SpoolReplay
from test_orange_pi_factory_host import support
from extras.inventure_z_home import Z_STEPS_PER_MM
from toolhead import Move


def exercise(replay):
    printer, board = replay.printer, replay.board
    model = printer.lookup_object('inventure_tools')
    model.connect()
    native = model.home
    board.mcu.get_constants = lambda: {'INVENTURE_NATIVE_HELD_SERVICE_ABI': 1}
    native._identify()
    head, kin, endstop = native.toolhead, native.kin, native.bottom
    stats = printer.lookup_object('print_stats')
    assert endstop._pin == 'PE12' and not endstop._invert
    assert endstop.get_steppers() == [native.stepper]
    model.gm._handle_ready()
    head.wait_moves = head.flush_step_generation = lambda: None
    head.dwell = lambda delay: None
    head.get_last_move_time = lambda: 1.
    head.set_position([15., 32., 0., 0.])
    native.stepper.get_past_mcu_position = lambda _: physical_steps
    get_position = native.stepper.get_mcu_position
    native.stepper.get_mcu_position = lambda pos=None: physical_steps if pos is None else get_position(pos)
    native.stepper._mcu_position_offset = 0.
    physical_steps = 0
    bottom_step = 7 * Z_STEPS_PER_MM
    raw = board.inputs['raw']
    raw.update(z_bottom=0, nozzle_contact=1)
    replay.doors = replay.enabled = 0
    current_guard = None
    starts = []
    communication_error = False

    def guard(args):
        nonlocal current_guard
        action, token = args
        if action == 1:
            assert current_guard is None
            current_guard = token
        else:
            assert action == 2 and current_guard == token
            current_guard = None
        return dict(active=int(current_guard is not None), owner=token, reject=0)

    def arm(time, interval, count, rest_time, triggered):
        assert current_guard is not None and triggered and count > 0 and interval > 0
        starts.append(current_guard)
        return replay.loop.completion()

    def travel(target, speed, completion):
        nonlocal physical_steps
        start = head.get_position()
        delta = target[2] - start[2]
        assert start[:2] == target[:2] and start[3:] == target[3:] and delta != 0
        before = tuple(kin.limits)
        leg = Move(head, start, target, speed)
        kin.check_move(leg)
        assert tuple(kin.limits) == before
        if before[2][0] > before[2][1]:
            for axis, signed in ((0, 1.), (2, -1.), (2, 1.)):
                another = start.copy()
                another[axis] += signed
                try:
                    kin.check_move(Move(head, start, another, speed))
                except printer.command_error:
                    pass
                else:
                    raise AssertionError('Another unreferenced move was authorized')
        if hasattr(completion, 'test') and type(completion).__name__ == 'PressOrEndstop':
            assert not completion.test()
            # Release during one uninterrupted long move, after four mm.
            assert abs(delta) == 150.
            sample(0)
            assert completion.test()
            delta = 4. if delta > 0 else -4.
        physical_steps = max(0, min(bottom_step, physical_steps + round(delta * Z_STEPS_PER_MM)))
        raw['nozzle_contact'] = int(physical_steps > 0)
        raw['z_bottom'] = int(physical_steps >= bottom_step)

    def finish(time):
        if communication_error:
            raise printer.command_error('Injected endstop communication timeout')
        return time if raw['z_bottom'] else 0.

    native.guard = support.Wire(guard)
    endstop.home_start, endstop.home_wait = arm, finish
    native.endstop.home_start = arm
    native.endstop.home_wait = lambda t: t if not raw["nozzle_contact"] else 0.
    head.drip_move = travel

    def lower(distance):
        replay.run('INVENTURE_PLATFORM_DOWN DISTANCE=%s SPEED=3' % distance)
        replay.run(replay.button('Yes / Start'))

    def refuse(reason):
        replay.run('INVENTURE_PLATFORM_DOWN')
        replay.reject(replay.button('Yes / Start'), reason)

    original_limits = list(kin.limits)
    assert original_limits[2][0] > original_limits[2][1]
    assert board._control_query()['mode'] == 'OFF'
    replay.run('INVENTURE_PLATFORM_DOWN DISTANCE=20 SPEED=3')
    replay.run(replay.button('No / Back'))
    assert not starts
    lower(2.)
    assert physical_steps == 2*Z_STEPS_PER_MM and raw['z_bottom'] == 0
    assert board._control_query()['mode'] == 'NATIVE' and current_guard is None
    assert abs(head.get_position()[2]-2.) < .0001 and kin.limits == original_limits
    stats.state = 'error'
    replay.run('INVENTURE_MOVE_PLATFORM')
    oled = replay.oled
    callbacks = []
    def frame():
        oled._render(replay.now)
        oled.stream.enabled = True
        oled.stream.generation_frames = 1
        oled.stream.last_frame_bytes = oled._render_wire
    def sample(mask):
        replay.sequence += 1
        oled._buttons(replay.now, mask, replay.sequence)
    from unittest.mock import patch
    with patch.object(replay.loop, 'register_callback', side_effect=callbacks.append):
        frame()
        sample(2)
        sample(0)
        callbacks.pop()(replay.now)
        assert len(starts) == 1
        replay.now += .35
        sample(2)
        callbacks.pop()(replay.now)
        assert physical_steps == 6 * Z_STEPS_PER_MM and len(starts) == 2
        frame()
        replay.now += .35
        sample(1)
        callbacks.pop()(replay.now)
        assert physical_steps == 2 * Z_STEPS_PER_MM and len(starts) == 3
        assert replay.menu.view_status()['icon'] == 'project:move_platform'
        assert replay.menu.view_status()['animated']
        oled._held_keys(replay.now + 1.)
        assert not callbacks
    for _ in range(4):
        replay.run(replay.button('Down'))
    replay.run(replay.button('Down'))
    assert raw['z_bottom'] == 1 and head.get_position()[:2] == [15., 32.]
    assert abs(head.get_position()[2]-7.) < .0001 and native.last_result is None
    assert len(starts) == 8 and kin.limits == original_limits
    assert any('to Z max (PE12)' in label for label, _ in replay.menu.view.options)
    lower(20.)
    assert len(starts) == 8 and replay.menu.view.data['reason'] == 'Platform at Z max (PE12)'
    print('PASS Ready after restart and print error, Fluidd and OLED, unhomed Z, PE12 mid-move and repeat at bottom')

    for state in ('printing', 'paused'):
        stats.state = state
        refuse('idle printer')
    stats.state = 'standby'
    raw['z_bottom'] = 0
    replay.enabled = 1
    refuse('Close the front door')
    replay.enabled = 0
    raw['tray'] = 1
    refuse('seated tray')
    raw['tray'] = 0
    model.print_start.pending = True
    refuse('finish the current procedure')
    model.print_start.pending = False
    board.control_reply.update(fault=1, armed=0, mode=0, latched=1)
    refuse('MCU blocked')
    board.control_reply.update(fault=0, latched=0)
    replay.run('INVENTURE_PLATFORM_UP')
    raw['nozzle_contact'] = 0
    replay.run(replay.button('Yes / Start'))
    assert 'PC14' in replay.menu.view.data['reason']
    raw['nozzle_contact'] = 1
    replay.reject('INVENTURE_PLATFORM_DOWN DISTANCE=151', 'DISTANCE')
    assert len(starts) == 8

    kin.limits[2] = (0., 10.)
    bottom_step = 12 * Z_STEPS_PER_MM
    lower(20.)
    assert abs(head.get_position()[2]-10.) < .0001 and not raw['z_bottom']
    assert model.gm.last_position == head.get_position()
    lower(1.)
    assert len(starts) == 9 and 'configured Z maximum' in replay.menu.view.data['reason']
    kin.clear_homing_state('z')
    bottom_step = physical_steps + 160 * Z_STEPS_PER_MM
    replay.run('INVENTURE_MOVE_PLATFORM')
    replay.run('INVENTURE_PLATFORM_DOWN DISTANCE=150 SPEED=3')
    replay.reject('INVENTURE_ZORTRAX OP=CHOOSE TOKEN=%s INDEX=1' % replay.menu.view.token,
                  'PE12 did not trigger')
    assert kin.limits == original_limits and head.get_position()[2] > 159.
    current_guard = None  # The modeled control STOP releases the MCU guard.
    communication_error = True
    refuse('Injected endstop communication timeout')
    assert kin.limits == original_limits, (kin.limits, original_limits)
    assert ('control', 2, 0) in replay.device.packets
    assert model.home.last_result is None
    print('PASS pause and fault refusal, door policy, tray, range, Z-only permission and endstop communication failure')


with TemporaryDirectory(prefix='inventure-platform-') as directory:
    replay = SpoolReplay(Path(directory)/'sources.json')
    try:
        exercise(replay)
    finally:
        replay.printer.lookup_object('aio_executor')._handle_disconnect()
        replay.loop.finalize()
