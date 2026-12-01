# SPDX-License-Identifier: GPL-3.0-or-later
"""M300 light modes on the Inventure chamber RGB owner."""
import json
import logging
import math

from .inventure_menu_core import MenuError, SettingsStore
from .inventure_oled import BACKGROUND_PRIORITY_CLOCK

MODES = ('DYNAMIC', 'WHITE', 'DISABLED', 'MANUAL')
RGB_STATE = ('inventure_rgb_state mask=%c level=%c applied_mask=%c '
             'applied_level=%c sleep=%c fault=%c')
STATE_MASKS = {'ready': 2, 'heating': 1, 'working': 7, 'paused': 5,
               'pausing': 5, 'pause_menu': 7, 'wake': 7}
ERROR_MASKS = (1, 2, 4)
ERROR_SECONDS = 1.
HEAT_PHASES = frozenset(('HEAT', 'HEATING', 'REHEATING', 'WAIT_HEAT', 'XYZ_HEAT', 'CHECK_HEATING',
                         'Z_PREHEAT', 'PREHEAT', 'PLATFORM_SOAK', 'PID_RUNNING'))
HEAT_ACTIONS = frozenset(('heat', 'level_heat', 'dual_heat_wait', 'xyz_heat_wait'))
ERROR_PHASES = frozenset(('error', 'failed', 'fault', 'file_error'))
CANCEL_PHASES = frozenset(('cancelled', 'canceled', 'stopped'))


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
        self.command = self.query = self.error_command = None
        self.error_active = None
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
        for name, handler in (('klippy:ready', self.wake), ('klippy:shutdown', self._shutdown),
                              ('klippy:disconnect', self._stop),
                              ('inventure:procedure_display', self.wake)):
            self.printer.register_event_handler(name, handler)
        panel.gcode.register_command('INVENTURE_LED_BRIGHTNESS', self.cmd_brightness,
                                     desc='Open or set the chamber light brightness (1..16)')
        panel.gcode.register_command('INVENTURE_LIGHT_STATUS', self.cmd_status,
                                     when_not_ready=True,
                                     desc='Read chamber lighting settings and MCU state')

    def _build_config(self):
        mcu = self.panel.mcu
        if int(mcu.get_constants().get('INVENTURE_RGB_PWM_ABI', 0)) != 1:
            return
        cq = mcu.alloc_command_queue()
        self.command = mcu.lookup_command('inventure_rgb_pwm mask=%c level=%c', cq=cq)
        self.query = mcu.lookup_query_command('inventure_rgb_query', RGB_STATE)
        if int(mcu.get_constants().get('INVENTURE_RGB_ERROR_CYCLE_MS', 0)) == 1000:
            self.error_command = mcu.lookup_command('inventure_rgb_error active=%c', cq=cq)

    def wake(self):
        if self.command is not None:
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _stop(self, *args):
        self.reactor.update_timer(self.timer, self.reactor.NEVER)
        self.requested = None
        self.error_active = None

    def _shutdown(self, *args):
        self.state = 'error'
        self._stop()

    def manual(self, mask):
        self.settings.set(light_mode='MANUAL', light_mask=mask)
        self.panel._display_activity(self.reactor.monotonic())
        self.wake()

    def _indicator_state(self, now):
        lookup = self.printer.lookup_object
        stats = lookup('print_stats', None)
        state = stats.get_status(now)['state'] if stats is not None else 'standby'
        operations = lookup('inventure_operations', None)
        operation_state = getattr(operations, 'state', None)
        menu = self.board.zortrax
        view = menu.view
        report = view.data.get('result') if view is not None else None
        failed = False
        if isinstance(report, dict):
            outcomes = {str(report.get(key)).lower() for key in ('phase', 'state', 'result')}
            failed = bool(outcomes & ERROR_PHASES) or (
                bool(report.get('error')) and outcomes.isdisjoint(CANCEL_PHASES))
        failure_notice = (view is not None and view.kind == 'info'
                          and (failed or view.title in ('Homing failed', 'Procedure interrupted')))
        jam = getattr(self.board, 'filament_jam', None)
        recovery = jam.state if jam is not None and jam.active else {}
        jam_reason = recovery.get('reason')
        jam_fault = recovery.get('stage') == 'fault' or jam_reason not in (None, 'REPLACE_FILAMENT')
        if (state in ERROR_PHASES or getattr(operation_state, 'fatal', None) or failure_notice
                or jam_fault):
            return 'error'

        tools = lookup('inventure_tools', None)
        start = getattr(tools, 'print_start', None)
        preparing = bool(start is not None and (start.pending or start.file is not None and not start.started))
        pause = lookup('pause_resume', None)
        paused_print = getattr(getattr(tools, 'print_pause', None), 'context', None)
        if paused_print is not None:
            if paused_print.phase == 'failed':
                return 'error'
            if not paused_print.filament_message:
                # r0323 signals parking in magenta, then shows the pause menu
                # in white. Filament and fault indications retain priority.
                return 'pausing' if paused_print.phase == 'parking' else 'pause_menu'
        context = self.board.load_test_context or {}
        factory = context.get('factory') or {}
        leveling = factory.get('platform_level_run') or {}
        spool = factory.get('spool_run') or {}
        if (not preparing and (state == 'paused' or getattr(pause, 'is_paused', False))
                or leveling.get('door_pause') or jam_reason == 'REPLACE_FILAMENT'
                or spool.get('paused') and spool.get('prompt') == 'FINISH'):
            return 'paused'
        if state == 'printing' and not preparing:
            return 'working'

        phase = factory.get('phase') or context.get('phase')
        if not phase and menu.active and view is not None and view.kind == 'running':
            phase = view.data.get('phase')
        action = (factory.get('action') or {}).get('kind')
        heat_test = self.board.t0_heat_last.get('phase')
        if action in HEAT_ACTIONS or str(phase).upper() in HEAT_PHASES or heat_test == 'heating':
            return 'heating'
        heaters = lookup('heaters', None)
        targets = False
        if heaters is not None:
            for heater in heaters.heaters.values():
                actual, target = heater.get_temp(now)
                if not math.isfinite(actual) or not math.isfinite(target) or target < 0.:
                    return 'error'
                targets = targets or target > 0.
                if target > 0. and actual < target - 2.:
                    return 'heating'
        native = lookup('inventure_native_z', None)
        if (context or menu.active or menu.fan_session or preparing
                or getattr(operation_state, 'owner', None) or heat_test == 'cooling'
                or getattr(native, 'running', False) or getattr(native, 'sequence_running', False)
                or getattr(self.board, 'feeder_run_context', None)
                or self.board.motion_last.get('active')):
            return 'working'
        toolhead = lookup('toolhead', None)
        if toolhead is not None:
            planned, estimated, empty = toolhead.check_busy(now)
            if not empty or planned > estimated:
                return 'working'
        if not targets and self.panel._display_working(now):
            return 'working'
        return 'heating' if targets else 'ready'

    def _request_error(self, active):
        if self.error_command is not None and active != self.error_active:
            self.error_command.send([int(active)], reqclock=BACKGROUND_PRIORITY_CLOCK)
            self.error_active = active

    def _tick(self, now):
        if self.command is None or self.panel.shutdown_latched:
            return self.reactor.NEVER
        if not self.panel._base_live(now):
            if self.board.status.get('fault'):
                self.state = 'error'
            self.requested = None
            self.error_active = None
            return now + .25
        if getattr(self.panel, '_home_pixels_paused', lambda: False)():
            return now + .25
        try:
            settings = self.settings.value
            mode = settings['light_mode']
            self.state = self._indicator_state(now)
            error = self.state == 'error'
            level = settings['led_level']
            power = self.panel.power
            if power.standby and not error:
                self.state = 'standby'
            elif self.state == 'ready' and power.woke:
                self.state = 'wake'
            elif self.state != 'ready':
                power.woke = False
            mask = (STATE_MASKS.get(self.state, STATE_MASKS['ready']) if mode == 'DYNAMIC' else
                    {'MANUAL': settings['light_mask'], 'WHITE': 7, 'DISABLED': 0}[mode])
            if self.state == 'standby':
                mask = 0
            if error and self.error_command is None:
                if self.error_since is None:
                    self.error_since = now
                elapsed = max(0., now - self.error_since)
                mask = ERROR_MASKS[int(elapsed // ERROR_SECONDS) % len(ERROR_MASKS)]
            else:
                self.error_since = None
            if error:
                self._request_error(True)
            desired = mask, level
            if desired != self.requested:
                self.command.send(list(desired), reqclock=BACKGROUND_PRIORITY_CLOCK)
                self.requested = desired
            if not error:
                self._request_error(False)
        except Exception:
            logging.exception('Inventure chamber light update failed')
            return now + 2.
        if self.error_since is not None:
            elapsed = max(0., now - self.error_since)
            return min(now + .25, self.error_since + (int(elapsed // ERROR_SECONDS) + 1) * ERROR_SECONDS)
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

    def get_status(self, eventtime=None):
        settings = self.settings.value
        return {'pwm': self.command is not None,
                'mode': settings['light_mode'] if self.command is not None else 'LEGACY',
                'level': settings['led_level'], 'state': self.state,
                'error_step_seconds': ERROR_SECONDS,
                'mcu_error_cycle': self.error_command is not None,
                'requested_mask': self.requested[0] if self.requested is not None else None,
                'persistence_error': self.persistence_error}

    def cmd_status(self, gcmd):
        now = self.reactor.monotonic()
        status = self.get_status(now)
        if (self.query is not None and self.panel._base_live(now)
                and not getattr(self.panel, '_home_pixels_paused', lambda: False)()):
            status['mcu'] = {k: v for k, v in self.query.send([]).items() if not k.startswith('#')}
        gcmd.respond_info('INVENTURE_LIGHT ' + json.dumps(status, sort_keys=True))


def load_config(config):
    panel = config.get_printer().load_object(config, 'inventure_oled')
    panel.lighting = InventureLighting(panel)
    return panel.lighting
