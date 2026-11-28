# SPDX-License-Identifier: GPL-3.0-or-later
"""M300 light modes on the Inventure chamber RGB owner."""
import json
import logging

from .inventure_menu_core import MenuError, SettingsStore
from .inventure_oled import BACKGROUND_PRIORITY_CLOCK

MODES = ('DYNAMIC', 'WHITE', 'DISABLED', 'MANUAL')
RGB_STATE = ('inventure_rgb_state mask=%c level=%c applied_mask=%c '
             'applied_level=%c sleep=%c fault=%c')
READY, HEATING, WORKING, PAUSE = 2, 1, 7, 5


class LightingSettings(SettingsStore):
    DEFAULTS = {'light_mode': 'DYNAMIC', 'led_level': 16, 'light_mask': 7}

    @classmethod
    def _validate(cls, value):
        if value.keys() != cls.DEFAULTS.keys() or value['light_mode'] not in MODES:
            raise MenuError('Invalid Inventure lighting settings')
        for option, low, high in (('led_level', 1, 16), ('light_mask', 0, 7)):
            if type(value[option]) is not int or not low <= value[option] <= high:
                raise MenuError('Invalid Inventure lighting setting ' + option)


class InventureLighting:
    def __init__(self, panel):
        self.panel = panel
        self.board = panel.board
        self.printer = panel.printer
        self.reactor = panel.reactor
        self.command = self.query = None
        self.requested = None
        self.state = 'ready'
        self.error_since = None
        menu_path = self.board.zortrax.settings.path
        path = menu_path.with_suffix('.lighting.json') if menu_path is not None else None
        self.persistence_error = None
        try:
            self.settings = LightingSettings(path)
        except (ValueError, OSError) as exc:
            logging.warning('Inventure lighting preferences could not be read: %s', exc)
            self.persistence_error = str(exc)
            self.settings = LightingSettings(None)
        self.timer = self.reactor.register_timer(self._tick)
        self.board.operator_lighting = self
        panel.mcu.register_config_callback(self._build_config)
        for name, handler in (('klippy:ready', self.wake), ('klippy:shutdown', self._stop),
                              ('klippy:disconnect', self._stop)):
            self.printer.register_event_handler(name, handler)
        panel.gcode.register_command('INVENTURE_LED_BRIGHTNESS', self.cmd_brightness,
                                     desc='Open or set the chamber light brightness (1..16)')
        panel.gcode.register_command('INVENTURE_LIGHT_STATUS', self.cmd_status,
                                     desc='Read chamber lighting settings and MCU state')

    def _build_config(self):
        mcu = self.panel.mcu
        if int(mcu.get_constants().get('INVENTURE_RGB_PWM_ABI', 0)) != 1:
            return
        cq = mcu.alloc_command_queue()
        self.command = mcu.lookup_command('inventure_rgb_pwm mask=%c level=%c', cq=cq)
        self.query = mcu.lookup_query_command('inventure_rgb_query', RGB_STATE)

    def wake(self):
        if self.command is not None:
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _stop(self, *args):
        self.reactor.update_timer(self.timer, self.reactor.NEVER)
        self.requested = None

    def manual(self, mask):
        self.settings.set(light_mode='MANUAL', light_mask=mask)
        self.panel._display_activity(self.reactor.monotonic())
        self.wake()

    def _dynamic(self, now, state):
        if state == 'error':
            if self.error_since is None:
                self.error_since = now
            return 'error', (1, 2, 4)[int((now - self.error_since) / 5.) % 3]
        self.error_since = None
        if state == 'paused':
            return 'paused', PAUSE
        tools = self.printer.lookup_object('inventure_tools', None)
        start = getattr(tools, 'print_start', None)
        if state == 'printing' and (not getattr(start, 'file', None) or start.started):
            return 'working', WORKING
        heaters = self.printer.lookup_object('heaters', None)
        if heaters is not None:
            for heater in heaters.heaters.values():
                actual, target = heater.get_temp(now)
                if target > 0. and actual < target - 2.:
                    return 'heating', HEATING
        if self.panel._display_working(now):
            return 'working', WORKING
        return 'ready', READY

    def _tick(self, now):
        if self.command is None or self.panel.shutdown_latched:
            return self.reactor.NEVER
        if not self.panel._base_live(now):
            self.requested = None
            return now + .25
        if getattr(self.panel, '_home_pixels_paused', lambda: False)():
            return now + .25
        try:
            settings = self.settings.value
            mode = settings['light_mode']
            stats = self.printer.lookup_object('print_stats', None)
            state = stats.get_status(now)['state'] if stats is not None else 'standby'
            if mode == 'DYNAMIC' or state == 'error':
                self.state, mask = self._dynamic(now, state)
            else:
                self.state = mode.lower()
                self.error_since = None
                mask = {'MANUAL': settings['light_mask'], 'WHITE': 7, 'DISABLED': 0}[mode]
            desired = mask, settings['led_level']
            if desired != self.requested:
                self.command.send(list(desired), reqclock=BACKGROUND_PRIORITY_CLOCK)
                self.requested = desired
        except Exception:
            logging.exception('Inventure chamber light update failed')
            return now + 2.
        return now + .25

    def cmd_brightness(self, gcmd):
        if self.command is None:
            raise gcmd.error('Chamber light brightness requires the R30 panel MCU')
        level = gcmd.get_int('LEVEL', None, minval=1, maxval=16)
        if level is None:
            self.panel.gcode.run_script_from_command(
                'INVENTURE_ZORTRAX OP=OPEN ACTION=led_brightness PROMPT=1')
        else:
            self.panel.gcode.run_script_from_command('INVENTURE_DISPLAY_CONTROL LED_LEVEL=%d' % level)

    def get_status(self):
        settings = self.settings.value
        return {'pwm': self.command is not None,
                'mode': settings['light_mode'] if self.command is not None else 'LEGACY',
                'level': settings['led_level'], 'state': self.state,
                'requested_mask': self.requested[0] if self.requested is not None else None,
                'persistence_error': self.persistence_error}

    def cmd_status(self, gcmd):
        status = self.get_status()
        now = self.reactor.monotonic()
        if (self.query is not None and self.panel._base_live(now)
                and not getattr(self.panel, '_home_pixels_paused', lambda: False)()):
            status['mcu'] = {k: v for k, v in self.query.send([]).items() if not k.startswith('#')}
        gcmd.respond_info('INVENTURE_LIGHT ' + json.dumps(status, sort_keys=True))
