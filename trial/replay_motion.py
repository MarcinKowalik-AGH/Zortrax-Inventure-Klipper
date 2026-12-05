"""Exercise configured Z speeds through installed Klippy and its MCU requests."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from replay_spool import SpoolReplay, config


def close(replay):
    executor = replay.printer.lookup_object('aio_executor', None)
    if executor is not None:
        executor._handle_disconnect()
    replay.loop.finalize()


with TemporaryDirectory() as temp:
    root = Path(temp)
    replay = SpoolReplay(root / 'sources.json')
    try:
        board = replay.board
        motion = replay.printer.lookup_object('inventure_travel')
        native = replay.printer.lookup_object('inventure_native_z')
        initial = motion.speed()
        reference = (min(native.coarse_speed, motion.home_speed)
                     if motion.configured_speed is None else motion.configured_speed)
        assert initial == min(reference, motion.limit())
        rates = {math.ceil(board._factory_parameters(
            {'TOOL': 'T%d' % tool, 'TARGET': '210'}, 'UNLOAD')['z_speed'] * 802)
                 for tool in (0, 1)}
        head = replay.printer.lookup_object('toolhead')
        assert motion.xy_speed() == min(motion.xy_requested, head.get_max_velocity()[0])
        events = []
        begin_move = board._factory_begin_move

        def record_move(context, action):
            result = begin_move(context, action)
            leg = action.get('leg')
            if leg and result is None:
                factory = context['factory']
                events.append((factory['operation'], leg, action['speed'],
                               factory['motion_legs'][leg]['requested_speed']))
            return result

        board._factory_begin_move = record_move
        # Both entry points perform actual factory Home and emit MCU motion
        # packets; this covers T0/T1, cassette/spool, cancel and interlocks.
        replay.exercise()
        replay.verify_tool_buttons()
        homes = [row for row in replay.device.packets if row[:2] == ('motion', 1) and row[5]]
        assert homes and all(row[3:5] == (0, 0) and row[6] == 0 for row in homes)
        assert all(not row[2] & 4 and row[10:12] == (4, 4) for row in homes)
        assert all(row[7] in rates for row in homes), homes
        print('PASS T0/T1 material Z seeks use shared speed, original direction and PE12 stop mask')
        assert any(leg == 'spool_front' and actual == motion.xy_requested
                   for _, leg, _, actual in events), events
        assert any(leg == 'transit' and actual == motion.xy_requested
                   for op, leg, _, actual in events if op in ('AUTO', 'UNLOAD')), events
        assert all(original == actual for _, leg, original, actual in events
                   if leg.startswith('selector_')), events
        print('PASS material XY transit speed and unchanged selector speeds')

        # Live kinematic limit changes affect the next service request too.
        kin = replay.printer.lookup_object('toolhead').get_kinematics()
        maximum = kin.max_z_velocity
        coarse, fine, park = native.coarse_speed, native.fine_speed, native.park_speed
        profiles = board.procedure_profiles
        for requested, limit, explicit, expected in (
                (6., 8.3, None, 6.), (12., 4.5, None, 4.5),
                (12., 4.5, 3., 3.), (6., 4.5, 8., 4.5), (20., 20., None, 20.)):
            motion.configured_speed = requested
            kin.max_z_velocity = limit
            args = {'TOOL': 'T1', 'TARGET': '210', 'SPEED_PROFILE': 'OEM'}
            if explicit is not None:
                args['Z_SPEED'] = str(explicit)
            params = board._factory_parameters(args, 'UNLOAD')
            assert params['z_speed'] == expected
            from extras.inventure_factory_core import FactoryProgram
            actions = FactoryProgram(params, 'UNLOAD').home()
            assert next(actions)['kind'] == 'module'
            assert next(actions)['kind'] == 'phase'
            action = next(actions)
            assert action['kind'] == 'home' and action['axis'] == 'Z' and action['speed'] == expected
        board.procedure_profiles = ({'z_speed': 2.4}, {}, {'z_speed': 2.8})
        assert board._factory_parameters({'TOOL': 'T1', 'TARGET': '210'}, 'UNLOAD')['z_speed'] == 2.8
        assert board._factory_parameters({'TOOL': 'T0', 'TARGET': '210'}, 'AUTO')['z_speed'] == 2.4
        board.procedure_profiles = profiles
        kin.max_z_velocity = maximum
        assert (native.coarse_speed, native.fine_speed, native.park_speed) == (coarse, fine, park)
        replay.run('INVENTURE_MOTION_STATUS')
        assert any('INVENTURE_MOTION ' in line for line in replay.messages)
        print('PASS configured speed, Klipper Z cap, explicit and saved overrides, unchanged contact profile')
    finally:
        close(replay)
