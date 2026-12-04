# SPDX-License-Identifier: GPL-3.0-or-later
"""Orca's print fan uses Klipper's native queue for the Inventure F1 output."""

import math

from .inventure_fluidd import native_control_state, select_native_control


class PrintFan:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.board = printer.load_object(config, 'inventure_mcu')
        self.fan = printer.load_object(config, 'fan').fan
        pwm = self.fan.mcu_fan
        pin = getattr(pwm, 'physical', pwm)
        if (pwm.get_mcu() is not self.board.mcu or getattr(pin, '_pin', None) != 'PB14'
                or pin._invert or pin._hardware_pwm or pin._shutdown_value):
            raise config.error('The R30 [fan] requires F1 on PB14 with software PWM and shutdown_speed 0')
        self.requested = 0.
        gcode = printer.lookup_object('gcode')
        gcode.register_command('M106', None)
        gcode.register_command('M107', None)
        gcode.register_command('M106', self.cmd_speed, desc='Set Inventure part cooling (F1)')
        gcode.register_command('M107', self.cmd_off, desc='Turn off Inventure part cooling (F1)')
        printer.register_event_handler('inventure:native_motion_lost', self.stop)
        printer.register_event_handler('virtual_sdcard:r30_error', self.stop)

    def _service_test(self, gcmd):
        board = self.board
        if getattr(board, 'manual_fan_starting', False):
            return True
        if board.fan_manual_last.get('phase') in ('on', 'off'):
            status = board._fan_manual(gcmd, 'STATUS', report=False)
            return status['phase'] in ('on', 'off')
        return False

    def _request(self, speed):
        self.fan.set_speed_from_command(speed)
        self.requested = speed

    def _command(self, gcmd, off=False):
        # Klipper has one model fan. Ignore Orca's optional auxiliary slots.
        if gcmd.get_int('P', 0, minval=0) != 0:
            return
        if self._service_test(gcmd):
            raise gcmd.error('Finish or cancel the fan test first')
        speed = 0. if off else gcmd.get_float('S', 255., minval=0., maxval=255.) / 255.
        if not math.isfinite(speed):
            raise gcmd.error('Fan speed S must be a finite number from 0 to 255')
        if not speed:
            self.stop()
            return
        board = self.board
        if not board.connected or not board.allow_actuators:
            raise gcmd.error('Inventure native part cooling is unavailable')
        received = board.status_received
        fresh = received is not None and 0 <= board.reactor.monotonic()-received < .75
        # A running print has already armed NATIVE. Fluidd can also request
        # cooling at idle through the same interlocks as heater controls.
        if not (board.control_last.get('armed') and fresh
                and board.status.get('armed') and not board.status.get('fault')):
            try:
                select_native_control(board, native_control_state(board))
            except ValueError as exc:
                raise gcmd.error(str(exc)) from exc
        self._request(speed)

    def cmd_speed(self, gcmd):
        self._command(gcmd)

    def cmd_off(self, gcmd):
        self._command(gcmd, off=True)

    def stop(self, *args):
        if self.requested and not self.printer.is_shutdown():
            self._request(0.)


def load_config(config):
    return PrintFan(config)
