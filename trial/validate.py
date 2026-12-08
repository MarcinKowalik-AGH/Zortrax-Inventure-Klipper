"""Load the field configuration, including sensors that use asynchronous I/O."""
import argparse
from contextlib import ExitStack
import math
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

PID_NAMES = ('pid_kp', 'pid_ki', 'pid_kd')
NOZZLES = ('extruder', 'extruder1')
PANEL_STATUS_FIELDS = {
    'inventure_lighting': ('pwm', 'mode', 'level'),
    'inventure_display': ('phase', 'lighting'),
    'inventure_panel_buttons': ('pins', 'power'),
    'inventure_print_thermal': ('pcb_sensor', 'cooldown_active', 'rear_f4_requested'),
}


def read_config(loop, config, version, check=None):
    """Run config reads on Klipper's reactor without connecting to the MCU."""
    import klippy
    errors = []

    class ConfigOnlyPrinter(klippy.Printer):
        def _connect(self, eventtime):
            try:
                self._read_config()
                if check is not None:
                    check(self)
            except Exception as exc:
                errors.append(exc)
            finally:
                loop.end()

    printer = ConfigOnlyPrinter(loop, None, dict(config_file=str(config), debuginput=True,
                                                 start_reason='startup', software_version=version))
    try:
        loop.run()
        if errors:
            raise errors[0]
    except BaseException:
        try:
            printer.send_event('klippy:disconnect')
        finally:
            loop.finalize()
        raise
    return printer


def check_cooling(printer):
    chamber = printer.lookup_object('inventure_chamber chamber')
    chamber.connect()
    fans = {}
    for _, owner in printer.lookup_objects('heater_fan'):
        owner.handle_ready()
        pin = owner.fan.mcu_fan
        if getattr(pin, 'board', None) is chamber.board and pin.name in ('F0', 'F2', 'F3'):
            assert printer.lookup_object('extruder1').heater in owner.heaters
            fans[pin.name] = owner
    assert set(fans) == {'F0', 'F2', 'F3'}
    readings = [34., 39.6, 34., 35., 34.]
    now = printer.get_reactor().monotonic()
    chamber.bind_cooling(now)

    def expect_cooling(active):
        for owner in fans.values():
            owner.callback(now)
            assert (owner.last_speed > 0) == active, owner.fan.mcu_fan.name

    with ExitStack() as stack:
        stack.enter_context(patch.object(chamber.board, 'panel_temperature',
                                         side_effect=lambda i, _: (readings[i], 'valid')))
        for owner in fans.values():
            stack.enter_context(patch.object(owner.fan, 'set_speed'))
        expect_cooling(False)
        for zone in chamber.zones:
            zone.set_temp(45.)
            expect_cooling(True)
            zone.set_temp(0.)
            expect_cooling(False)
        readings[3] = 45.
        expect_cooling(True)
        readings[3], readings[4] = 40., 43.
        expect_cooling(True)
        readings[4] = None
        expect_cooling(True)
        readings[4] = 40.
        expect_cooling(False)
    print('PASS: F0, F2 and F3 follow either chamber zone and cool until all five thermal channels are safe')

    board = chamber.board
    with ExitStack() as stack:
        stack.enter_context(patch.object(board, 'connected', True))
        stack.enter_context(patch.object(board, 'status', dict(armed=0, fault=0)))
        stack.enter_context(patch.object(board, 'status_received', now))
        duties = {0: 255, 2: 0, 3: 255}
        stack.enter_context(patch.object(board, 'panel_fan_duty', side_effect=lambda i, _: duties[i]))
        stack.enter_context(patch.object(board, 'panel_temperature',
                                         side_effect=lambda i, _: (readings[i], 'valid')))
        writes = {}
        for name, owner in fans.items():
            fan = owner.fan
            clock = SimpleNamespace(min_schedule_time=lambda: .01, estimated_print_time=lambda t: t)
            stack.enter_context(patch.object(fan.gcrq, 'mcu', clock))
            writes[name] = stack.enter_context(patch.object(fan.mcu_fan, 'set_pwm'))
        readings[0] = 229.
        expect_cooling(True)
        assert all(fan.fan.last_fan_value == 1. for fan in fans.values())
        for writer in writes.values():
            writer.reset_mock()
        chamber.monitor(now)
        assert all(not writer.called for writer in writes.values())
        # F2 was suppressed by local cooling before arming, although Klipper
        # cached all three 100% commands. The heater_fan callbacks see no change.
        board.status['armed'] = 1
        expect_cooling(True)
        chamber.monitor(now + 1.)
        assert all(not writer.called for writer in writes.values())  # stale status
        board.status_received = now + 2.
        chamber.monitor(now + 2.)
        writes['F2'].assert_called_once()
        assert writes['F2'].call_args.args[1] == 1.
        assert not writes['F0'].called and not writes['F3'].called
        duties[2] = 255
        board.status_received = now + 3.
        chamber.monitor(now + 3.)
        writes['F2'].assert_called_once()  # zero tach cannot overwrite applied PWM
        readings[0] = 40.
        expect_cooling(False)
        writes['F2'].reset_mock()
        duties[2] = 0
        board.status_received = now + 4.
        chamber.monitor(now + 4.)
        writes['F2'].assert_not_called()
    print('PASS: F2 at zero duty after NATIVE handoff is restored through the native PWM queue')


def model_print_fan(printer):
    """Record software PWM commands from the real Klipper fan queue."""
    fan = printer.lookup_object('fan').fan
    queue = fan.gcrq
    pin = getattr(fan.mcu_fan, 'physical', fan.mcu_fan)
    sent = []

    def lookahead(callback):
        when = max(printer.get_reactor().monotonic(), queue.next_min_flush_time)
        callback(when)
        queue._flush_notification(when, when)

    queue.toolhead = SimpleNamespace(register_lookahead_callback=lookahead)
    queue.motion_queuing = SimpleNamespace(note_mcu_movequeue_activity=lambda *args, **kwargs: None)
    queue.mcu = SimpleNamespace(min_schedule_time=lambda: .01)
    pin._mcu = SimpleNamespace(print_time_to_clock=lambda timestamp: round(120_000_000 * timestamp))
    pin._oid = 1
    pin._pwm_max = round(120_000_000 * pin._cycle_time)
    pin._set_cmd = SimpleNamespace(send=lambda args, **kwargs: sent.append((pin._pin, args[2])))
    return sent


def check_print_fan(printer):
    controller = printer.lookup_object('inventure_print_fan')
    fan = printer.lookup_object('fan')
    assert controller.fan is fan.fan and fan.get_status(0.)['speed'] == 0.
    pin = getattr(fan.fan.mcu_fan, 'physical', fan.fan.mcu_fan)
    assert (pin._pin, pin._hardware_pwm, pin._start_value, pin._shutdown_value) == ('PB14', False, 0., 0.)
    handlers = printer.lookup_object('gcode').ready_gcode_handlers
    assert handlers['M106'] == controller.cmd_speed and handlers['M107'] == controller.cmd_off
    print('PASS: Klipper native F1/PB14 PWM, part fan starts OFF and registers M106/M107')


def check_print_thermal(printer):
    thermal = printer.lookup_object('inventure_print_thermal')
    pwm = thermal.fan.mcu_fan
    assert thermal is printer.lookup_object('inventure_tools').print_thermal
    assert (pwm.name, pwm.physical._pin, pwm.hardware, pwm.ticks) == ('F4', 'PA1', True, 5632)
    assert pwm.physical._start_value == pwm.physical._shutdown_value == 0.
    gcode = printer.lookup_object('gcode')
    assert {'INVENTURE_PRINT_THERMAL_STATUS', 'INVENTURE_COOLDOWN_CANCEL'} <= gcode.get_command_help().keys()
    gcode.run_script_from_command('INVENTURE_PRINT_THERMAL_STATUS')
    print('PASS: Klipper native rear F4/PA1 hardware PWM, PCB and chamber cooling controls')


def require_panel_status(status):
    for name, fields in PANEL_STATUS_FIELDS.items():
        if not set(fields) <= status.get(name, {}).keys():
            raise ValueError('Klipper did not report complete status for ' + name)


def require_rfid_commands(status, operator_cassettes):
    required = {'INVENTURE_RFID_CLIENT_STATUS'}
    if operator_cassettes:
        required.update(('INVENTURE_CARTRIDGE_INFO', 'INVENTURE_RFID_SCAN', 'INVENTURE_RFID_WAIT',
                         'INVENTURE_RFID_RECONCILE'))
    missing = required - status.get('gcode', {}).get('commands', {}).keys()
    if missing:
        raise ValueError('Ready host is missing RFID commands: ' + ', '.join(sorted(missing)))


def check_startup_status_subscription(printer):
    # Moonraker subscribes to all advertised objects while the MCU is connecting.
    endpoints = printer.lookup_object('webhooks')._endpoints
    results = []
    endpoints['objects/list'](SimpleNamespace(send=results.append))
    objects = dict.fromkeys(results.pop()['objects'])
    client = Mock()
    client.is_closed.return_value = False
    request = SimpleNamespace(
        get_dict=lambda name, default=None: objects if name == 'objects' else default,
        get_client_connection=lambda: client,
        send=results.append,
    )
    endpoints['objects/subscribe'](request)
    status = results.pop()['status']
    require_panel_status(status)
    assert status['inventure_lighting'] == status['inventure_display']['lighting']
    assert status['fan']['speed'] == 0.
    client.is_closed.return_value = True
    print('PASS: Moonraker startup subscription to all Klipper status objects')


def check_rfid_startup(printer):
    if printer.lookup_object('inventure_rfid', None) is None:
        return
    gcode = printer.lookup_object('gcode')
    gcode._handle_ready()
    query = printer.lookup_object('webhooks')._endpoints['objects/query']
    results = []
    request = SimpleNamespace(
        get_dict=lambda name, default=None: {'gcode': ['commands']} if name == 'objects' else default,
        get_client_connection=lambda: None,
        send=results.append,
    )
    query(request)
    settings = printer.lookup_object('configfile').get_status(0.)['settings']
    operator_cassettes = settings['inventure_rfid'].get('operator_cassettes', False)
    require_rfid_commands(results[0]['status'], operator_cassettes)
    if operator_cassettes:
        gcode.run_script_from_command('INVENTURE_CARTRIDGE_INFO')
    print('PASS: RFID registration through the Ready Klipper objects/query endpoint')


def check_config(printer):
    check_startup_status_subscription(printer)
    check_rfid_startup(printer)
    check_cooling(printer)
    check_print_fan(printer)
    tools = printer.lookup_object('inventure_tools')
    tools.connect()
    check_print_thermal(printer)
    assert tools.home.board is tools.board and tools.shared.motion_queue is None
    assert len(set(ex.heater for ex in tools.tools)) == 2
    assert abs(1./tools.shared.stepper.get_step_dist()-960.) < 1e-6
    settings = printer.lookup_object('configfile').get_status(0.)['settings']
    for extruder in tools.tools:
        assert extruder.max_e_dist == settings[extruder.get_name()]['max_extrude_only_distance'] == 100.
    print('PASS: two native heaters, three cooling mappings, shared E, R30 Home owner')

    lookup = printer.lookup_object
    loop = printer.get_reactor()
    sensors = lookup('heaters').get_status(loop.monotonic())['available_sensors']
    host = lookup('temperature_host Host', None)
    if host is not None:
        now = loop.monotonic()
        assert host._sample_pi_temperature(now) != loop.NEVER, 'Host CPU temperature file could not be read'
        assert math.isfinite(host.temp), 'Host CPU temperature is not finite'
        assert 'temperature_sensor Host' in sensors
        assert lookup('temperature_sensor Host').get_status(now)['temperature'] == round(host.temp, 2)
        print('PASS: Host CPU temperature via Klipper temperature_host')
    die = lookup('inventure_mcu_temperature', None)
    if die is not None:
        assert die.mcu is lookup('mcu') and die.adc._pin == 'ADC_TEMPERATURE'
        assert die.adc._range_check_count == 0
        if die.show_on_graph:
            assert 'temperature_sensor MCU' in sensors
            assert lookup('temperature_sensor MCU').source is die
        print('PASS: STM32 temperature diagnostic uses one native ADC')


def restore_nozzle_pid(printer, values):
    config = printer.lookup_object('configfile')
    for heater, gains in zip(NOZZLES, (values[:3], values[3:])):
        config.set(heater, 'control', 'pid')
        for key, gain in zip(PID_NAMES, gains):
            config.set(heater, key, gain)
    gcode = printer.lookup_object('gcode')
    command = gcode.create_gcode_command('SAVE_CONFIG', 'SAVE_CONFIG', {})
    # Use Klipper's own SAVE_CONFIG formatting and conflict checks on the
    # staged config. The real restart happens when the installer activates it.
    with patch.object(gcode, 'request_restart'):
        config.autosave.cmd_SAVE_CONFIG(command)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('config', type=Path)
    parser.add_argument('--nozzle-pid', type=float, nargs=6, metavar='GAIN')
    args = parser.parse_args()
    sys.path.insert(0, str(args.runtime/'klippy'))
    import reactor
    if args.nozzle_pid is not None:
        gains = args.nozzle_pid
        if any(not math.isfinite(value) or value < 0 for value in gains) or not (gains[0] and gains[3]):
            parser.error('Nozzle PID gains must be finite and nonnegative, with both Kp values positive')
        loop = reactor.Reactor()
        printer = read_config(loop, args.config, 'trial-pid', lambda p: restore_nozzle_pid(p, gains))
        printer.send_event('klippy:disconnect')
        loop.finalize()
    loop = reactor.Reactor()
    printer = read_config(loop, args.config, 'trial', check_config)
    try:
        if args.nozzle_pid is not None:
            settings = printer.lookup_object('configfile').get_status(0.)['settings']
            for name, gains in zip(NOZZLES, (args.nozzle_pid[:3], args.nozzle_pid[3:])):
                assert settings[name]['control'] == 'pid'
                assert [settings[name][key] for key in PID_NAMES] == gains
            print('PASS: measured T0 and T1 PID gains reloaded from SAVE_CONFIG')
        printer.send_event('klippy:disconnect')
    finally:
        loop.finalize()
