# SPDX-License-Identifier: GPL-3.0-or-later
"""V9 Power LED using the MCU animation when the fitted firmware supports it."""

import logging

from .output_pin import GCodeRequestQueue


MODES = ('OFF', 'ON', 'BREATHE')
QUERY = 255
RESPONSE = 'inventure_power_led_state mode=%c reject=%c'


class PowerLed:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.mcu = self.printer.lookup_object('mcu')
        self.gpio = self.command = None
        self.connected = False
        self.sleeping = False
        self.control = 'AUTO'
        self.applied = None
        self.mutex = self.reactor.mutex()
        self.timer = self.reactor.register_timer(self.sync)
        self.queue = GCodeRequestQueue(config, self.mcu, self.write_gpio)
        self.mcu.register_config_callback(self.build_config)
        self.printer.register_event_handler('klippy:ready', self.ready)
        for event in ('klippy:shutdown', 'klippy:disconnect', 'gcode:request_restart'):
            self.printer.register_event_handler(event, self.stop)
        self.printer.lookup_object('gcode').register_command('_INVENTURE_POWER_LED', self.cmd)

    def build_config(self):
        abi = int(self.mcu.get_constants().get('INVENTURE_POWER_LED_ABI', 0))
        if abi == 1:
            self.command = self.mcu.lookup_query_command(
                'inventure_power_led mode=%c', RESPONSE, cq=self.mcu.alloc_command_queue())
        elif abi == 0:
            self.gpio = self.printer.lookup_object('pins').setup_pin('digital_out', 'PG13')
            self.gpio.setup_max_duration(0.)
            self.gpio.setup_start_value(1., 1.)
        else:
            raise self.printer.config_error('Unsupported Inventure Power LED MCU ABI')

    def ready(self):
        self.connected = True
        if self.command is not None:
            self.reactor.update_timer(self.timer, self.reactor.NOW)
        else:
            self.applied = 'ON'

    def stop(self, *args):
        self.connected = False
        self.reactor.update_timer(self.timer, self.reactor.NEVER)

    def write_gpio(self, print_time, value):
        self.gpio.set_digital(print_time, value)
        self.applied = 'ON' if value else 'OFF'

    def target(self, control):
        if control == 'AUTO':
            return 'BREATHE' if self.sleeping and self.command is not None else 'ON'
        return control

    def exchange(self, request):
        if self.mcu.is_fileoutput():
            return
        state = self.command.send([request])
        mode = state.get('mode')
        if type(mode) is not int or not 0 <= mode < len(MODES) or state.get('reject') != 0:
            raise ValueError('The MCU rejected the Power LED request')
        if request != QUERY and request != mode:
            raise ValueError('The MCU did not confirm the requested Power LED mode')
        self.applied = MODES[mode]

    def apply(self, target):
        if self.command is not None:
            if target != self.applied:
                self.exchange(MODES.index(target))
        else:
            if target == 'BREATHE':
                raise ValueError('Breathing requires the R30 Power LED MCU firmware')
            self.queue.queue_gcode_request(int(target == 'ON'))

    def display_sleep(self, sleeping):
        if self.sleeping == sleeping:
            return
        self.sleeping = sleeping
        if self.connected and self.command is not None and self.control == 'AUTO':
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def sync(self, eventtime):
        if self.connected:
            try:
                with self.mutex:
                    target = self.target(self.control)
                    self.apply(target)
                    if self.connected and target != self.target(self.control):
                        return self.reactor.NOW
            except Exception:
                logging.exception('Inventure could not update the MCU Power LED')
                return self.reactor.monotonic() + 1.
        return self.reactor.NEVER

    def get_status(self, eventtime):
        return dict(control=self.control, mode=self.applied if self.connected else None,
                    breathing_supported=self.command is not None, pin='PG13')

    def cmd(self, gcmd):
        action = gcmd.get('ACTION', 'STATUS').upper()
        if action not in (*MODES, 'AUTO', 'STATUS'):
            raise gcmd.error('Use ACTION=STATUS, ON, OFF, AUTO or BREATHE')
        try:
            with self.mutex:
                if action == 'STATUS':
                    if self.command is not None:
                        self.exchange(QUERY)
                    result = '%s (%s)' % (self.applied or 'pending', self.control)
                else:
                    self.apply(self.target(action))
                    self.control = action
                    result = '%s requested' % action
        except Exception as exc:
            raise gcmd.error(str(exc)) from exc
        gcmd.respond_info('Power button LED | ' + result)


def load_config(config):
    return PowerLed(config)
