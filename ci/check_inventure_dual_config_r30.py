#!/usr/bin/env python3
"""Validate detached dual-extrusion topology on the installed R30 Klippy.

Only load a temporary copy of the R30 field config. Do not start the reactor,
connect to a serial port, install files, arm the MCU or issue G-code.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

SHARED_E = """
# One physical motor. Keep its queue empty until a verified selector binds it.
[extruder_stepper shared_e]
extruder:
step_pin: PB9
dir_pin: !PE8
enable_pin: PE10
microsteps: 16
full_steps_per_rotation: 200
rotation_distance: 3.333333333333
step_pulse_duration: 0.000004
"""

def change_once(path, old, new):
    content = path.read_text()
    if content.count(old) != 1:
        raise ValueError(f'{path.name}: unexpected R30 configuration')
    path.write_text(content.replace(old, new, 1))

def inspect(runtime, field_config):
    sys.path.insert(0, str(runtime / 'klippy'))
    import klippy
    import reactor

    with TemporaryDirectory(prefix='inventure-dual-offline-') as work:
        copy = Path(work) / 'config'
        shutil.copytree(field_config, copy)
        change_once(copy / 'printer.cfg', '[heater_generic inventure_t1]', '[extruder1]')
        change_once(copy / 'inventure_heaters.cfg', '[heater_generic inventure_t1]', '[extruder1]')
        base = copy / 'inventure_base.cfg'
        base.write_text(base.read_text() + SHARED_E + """
[extruder1]
nozzle_diameter: 0.4
filament_diameter: 1.75
max_extrude_only_distance: 0
""")
        loop = reactor.Reactor()
        try:
            printer = klippy.Printer(loop, None, dict(
                config_file=str(copy / 'printer.cfg'), debuginput=True,
                start_reason='startup', software_version='offline-dual-R30'))
            printer._read_config()
            t0, t1 = (printer.lookup_object(name) for name in ('extruder', 'extruder1'))
            shared = printer.lookup_object('extruder_stepper shared_e').extruder_stepper
            assert t0.extruder_stepper is None and t1.extruder_stepper is None
            assert shared.motion_queue is None and not shared.stepper.get_trapq()
            assert shared.stepper.get_dir_inverted()[0]
            steps_per_mm = 1. / shared.stepper.get_step_dist()
            assert abs(steps_per_mm - 960.) < 1e-6
            heaters = printer.lookup_object('heaters')
            assert heaters.lookup_heater('extruder') is t0.get_heater()
            assert heaters.lookup_heater('extruder1') is t1.get_heater()
            cfg = printer.lookup_object('configfile').get_status(0.)['settings']
            assert cfg['extruder']['sensor_channel'] == 0
            assert cfg['extruder1']['sensor_channel'] == 1
            assert cfg['extruder']['heater_pin'] == 'inventure_r5:HEATER_T0'
            assert cfg['extruder1']['heater_pin'] == 'inventure_r5:HEATER_T1'
            assert 'heater_generic inventure_t1' not in cfg
            return dict(logical_tools=['extruder', 'extruder1'], physical_e_count=1,
                        step='PB9', direction='PE8', shared_enable='PE10',
                        steps_per_mm=round(steps_per_mm, 6), queue_at_load=shared.motion_queue,
                        usb_or_serial_opened=False, tool_selection_exercised=False)
        finally:
            executor = printer.lookup_object('aio_executor', None)
            if executor is not None:
                executor._handle_disconnect()
            loop.finalize()

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=lambda value: Path(value).resolve())
    parser.add_argument('field_config', type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    print(json.dumps(inspect(args.runtime, args.field_config), indent=2))
