"""Load the field configuration, including sensors that use asynchronous I/O."""
import math
from pathlib import Path
import sys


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
    loop.run()
    if errors:
        printer.send_event('klippy:disconnect')
        loop.finalize()
        raise errors[0]
    return printer


def check_config(printer):
    for _, fan in printer.lookup_objects('heater_fan'):
        fan.handle_ready()
        assert printer.lookup_object('extruder1').heater in fan.heaters
    tools = printer.lookup_object('inventure_tools')
    tools.connect()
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


if __name__ == '__main__':
    runtime, cfg = map(Path, sys.argv[1:])
    sys.path.insert(0, str(runtime/'klippy'))
    import reactor
    loop = reactor.Reactor()
    printer = read_config(loop, cfg, 'trial', check_config)
    try:
        printer.send_event('klippy:disconnect')
    finally:
        loop.finalize()
