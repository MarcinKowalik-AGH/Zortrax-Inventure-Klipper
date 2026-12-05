# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared transit settings for the native and factory motion owners."""
import json
import math

from .inventure_factory_core import MAX_MASTER_RATE
from .inventure_z_home import Z_STEPS_PER_MM


MAX_XY_TRAVEL_SPEED = 60.
MAX_Z_TRAVEL_SPEED = min(20., MAX_MASTER_RATE / Z_STEPS_PER_MM)


def z_lift_speed(printer, legacy=4.):
    motion = printer.lookup_object('inventure_travel', None)
    return legacy if motion is None else motion.speed()


def xy_travel_speed(printer, legacy=20.):
    motion = printer.lookup_object('inventure_travel', None)
    return legacy if motion is None else motion.xy_speed()


class InventureTravel:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.xy_requested = config.getfloat('xy_travel_speed', MAX_XY_TRAVEL_SPEED,
                                            minval=.1, maxval=MAX_XY_TRAVEL_SPEED)
        if not math.isfinite(self.xy_requested):
            raise config.error('xy_travel_speed must be finite')
        self.requested = str(config.get('z_lift_speed', 'auto')).strip().lower()
        self.configured_speed = None
        if self.requested != 'auto':
            self.configured_speed = config.getfloat('z_lift_speed', minval=.1,
                                                    maxval=MAX_Z_TRAVEL_SPEED)
            if not math.isfinite(self.configured_speed):
                raise config.error('z_lift_speed must be auto or a finite speed')
        self.home_speed = config.getsection('stepper_z').getfloat('homing_speed', 5., above=0.)
        self.printer.lookup_object('gcode').register_command(
            'INVENTURE_MOTION_STATUS', self.cmd_status,
            desc='Show procedural XY and Z travel speeds and limits')

    def xy_speed(self):
        return min(self.xy_requested, self.printer.lookup_object('toolhead').get_max_velocity()[0])

    def limit(self):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        return min(MAX_Z_TRAVEL_SPEED, kin.max_z_velocity)

    def speed(self, requested=None):
        if requested is None:
            requested = self.configured_speed
        if requested is None:
            native = self.printer.lookup_object('inventure_native_z', None)
            requested = min(self.home_speed, getattr(native, 'coarse_speed', self.home_speed))
        return min(requested, self.limit())

    def service_parameters(self, gcmd, parameters, operation, profiles):
        # Preserve the accepted contact/calibration engines, including their
        # preparation. Factory home() in material service still seeks PE12.
        if operation.startswith(('HOME', 'NOZZLE', 'PLATFORM')):
            return parameters
        explicit = gcmd.get('Z_SPEED', None) is not None
        if profiles is not None:
            explicit |= any('z_speed' in profiles[i] for i in (0, parameters['tool'] + 1))
        parameters['z_speed'] = self.speed(parameters['z_speed'] if explicit else None)
        return parameters

    def get_status(self, eventtime):
        return dict(xy_travel_speed=self.xy_speed(), xy_travel_speed_setting=self.xy_requested,
                    factory_xy_travel_speed=self.xy_requested, z_lift_speed=self.speed(), z_lift_speed_setting=self.requested,
                    z_travel_limit=self.limit(), homing_speed=self.home_speed,
                    contact_profile='inventure_native_z (unchanged)')

    def cmd_status(self, gcmd):
        gcmd.respond_info('INVENTURE_MOTION ' + json.dumps(self.get_status(0.), sort_keys=True))


def load_config(config):
    return InventureTravel(config)
