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
STATE_MASKS = {'ready': 2, 'heating': 1, 'working': 7, 'paused': 5, 'finished': 4}
ERROR_MASKS = (1, 2, 4)
ERROR_SECONDS = 1.
STEADY, ERROR_CYCLE, BREATHE = range(3)
RGB_SCENE = 'inventure_rgb_scene mask=%c level=%c effect=%c'
HEAT_PHASES = frozenset(('HEAT', 'HEATING', 'REHEATING', 'WAIT_HEAT', 'XYZ_HEAT', 'CHECK_HEATING',
                         'Z_PREHEAT', 'PREHEAT', 'PLATFORM_SOAK', 'PID_RUNNING', 'HEATING_CHAMBER'))
HEAT_ACTIONS = frozenset(('heat', 'level_heat', 'dual_heat_wait', 'xyz_heat_wait'))
ERROR_PHASES = frozenset(('error', 'failed', 'fault', 'file_error'))
CANCEL_PHASES = frozenset(('cancelled', 'canceled', 'stopped'))
FINISH_PHASES = frozenset(('complete', 'completed', 'done', 'finished', 'saved'))
PRINT_OUTCOMES = ERROR_PHASES | FINISH_PHASES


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
        self.command = self.query = self.error_command = self.scene_command = None
        self.error_active = None
        self.requested = None
        self.state = 'ready'
        self.error_since = None
        self.activity = False
        self.operation_epoch = None
        self.observed_view = None
        self.retired_print = self.retired_view = None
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
        if int(mcu.get_constants().get('INVENTURE_RGB_SCENE_ABI', 0)) == 1:
            self.scene_command = mcu.lookup_command(RGB_SCENE, cq=cq)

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

    @staticmethod
    def _view_outcome(view):
        if view is None or view.kind != 'info':
            return None
        if view.title in ('Homing failed', 'Procedure interrupted'):
            return 'error'
        report = view.data.get('result')
        if isinstance(report, dict):
            outcomes = {str(report.get(key)).lower() for key in ('phase', 'state', 'result')}
            if outcomes & CANCEL_PHASES:
                return None
            if outcomes & ERROR_PHASES or report.get('error'):
                return 'error'
            if outcomes & FINISH_PHASES:
                return 'finished'
        return None

    def _indicator_state(self, now):
        lookup = self.printer.lookup_object
        stats = lookup('print_stats', None)
        print_status = stats.get_status(now) if stats is not None else {}
        state = print_status.get('state', 'standby')
        print_result = (state, print_status.get('filename'), print_status.get('total_duration'),
                        print_status.get('message')) if state in PRINT_OUTCOMES else None
        operations = lookup('inventure_operations', None)
        operation_state = getattr(operations, 'state', None)
        lease = getattr(operation_state, 'owner', None)
        last = getattr(operation_state, 'last_operation', None) or {}
        epoch = lease.epoch if lease is not None else last.get('epoch')
        operation = lease.kind if lease is not None else last.get('kind')
        new_service = epoch is not None and epoch != self.operation_epoch and operation != 'print'
        self.operation_epoch = epoch
        menu = self.board.zortrax
        view = menu.view
        outcome = self._view_outcome(view)
        view_result = (view.created, view.title, outcome) if outcome is not None else None
        jam = getattr(self.board, 'filament_jam', None)
        recovery = jam.state if jam is not None and jam.active else {}
        jam_reason = recovery.get('reason')
        jam_fault = recovery.get('stage') == 'fault' or jam_reason not in (None, 'REPLACE_FILAMENT')
        if getattr(operation_state, 'fatal', None) or jam_fault:
            return 'error'

        tools = lookup('inventure_tools', None)
        start = getattr(tools, 'print_start', None)
        preparing = bool(start is not None and (start.pending or start.file is not None and not start.started))
        pause = lookup('pause_resume', None)
        paused_print = getattr(getattr(tools, 'print_pause', None), 'context', None)
        if paused_print is not None and paused_print.phase == 'failed':
            return 'error'
        context = self.board.load_test_context or {}
        factory = context.get('factory') or {}
        leveling = factory.get('platform_level_run') or {}
        spool = factory.get('spool_run') or {}
        paused = (paused_print is not None or not preparing and (
            state == 'paused' or getattr(pause, 'is_paused', False)) or leveling.get('door_pause')
            or jam_reason == 'REPLACE_FILAMENT' or spool.get('paused') and spool.get('prompt') == 'FINISH')
        phase = factory.get('phase') or context.get('phase')
        if not phase and menu.active and view is not None and view.kind == 'running':
            phase = view.data.get('phase')
        action = (factory.get('action') or {}).get('kind')
        heat_test = self.board.t0_heat_last.get('phase')
        mesh = lookup('inventure_pad_mesh', None)
        measuring = getattr(mesh, 'measuring', False)
        maintenance = getattr(getattr(tools, 'hotend_maintenance', None), 'run', None)
        opening = getattr(tools, 'phase', None) if preparing else None
        heating = (action in HEAT_ACTIONS or str(phase).upper() in HEAT_PHASES or heat_test == 'heating'
                   or str(opening).upper() in HEAT_PHASES or getattr(maintenance, 'phase', None) == 'heat'
                   or measuring and mesh.run.get('phase') == 'heating')
        thermal = lookup('inventure_print_thermal', None)
        cooling_zones = thermal.chamber.zones if getattr(thermal, 'cooldown', None) is not None else ()
        heaters = lookup('heaters', None)
        targets = False
        if heaters is not None:
            for heater in heaters.heaters.values():
                if heater in cooling_zones:
                    continue  # OEM chamber ramp belongs to the completed print.
                actual, target = heater.get_temp(now)
                if not math.isfinite(actual) or not math.isfinite(target) or target < 0.:
                    return 'error'
                targets = targets or target > 0.
                if target > 0. and actual < target - 2.:
                    heating = True
        native = lookup('inventure_native_z', None)
        working = (context or menu.active or menu.fan_session or preparing or measuring or maintenance
                   or lease is not None and (lease.kind != 'print' or print_result is None)
                   or heat_test == 'cooling' or getattr(native, 'running', False)
                   or getattr(native, 'sequence_running', False)
                   or getattr(self.board, 'feeder_run_context', None) or self.board.motion_last.get('active'))
        printing = state == 'printing' and not preparing
        activity = bool(paused or printing or heating or targets or working)
        if print_result is None:
            self.retired_print = None
        if view_result is None:
            self.retired_view = None
        began = activity and not self.activity
        if new_service or began:
            # Keep the procedure and print history intact. Discard its light
            # only when another operation takes over, including a short lease
            # that already ended between two samples.
            self.retired_print = print_result
            if began or view_result == self.observed_view:
                self.retired_view = view_result
        self.observed_view = view_result
        self.activity = activity
        previous_print = state if print_result is not None and print_result != self.retired_print else None
        previous_view = outcome if view_result is not None and view_result != self.retired_view else None
        if previous_print in ERROR_PHASES or previous_view == 'error':
            return 'error'
        if paused:
            return 'paused'
        if printing:
            return 'working'
        if heating:
            return 'heating'
        if working:
            return 'working'
        if targets:
            return 'heating'
        if previous_print in FINISH_PHASES or previous_view == 'finished':
            return 'finished'
        return 'working' if self.panel._display_working(now) and not cooling_zones else 'ready'

    def _scene(self, mode, level):
        if self.state == 'error':
            return ERROR_MASKS[0], level, ERROR_CYCLE
        mask = (STATE_MASKS[self.state] if mode == 'DYNAMIC' else
                {'MANUAL': self.settings.value['light_mask'], 'WHITE': 7, 'DISABLED': 0}[mode])
        if self.state not in ('ready', 'finished') or self.panel.sleep_phase not in ('notice', 'off'):
            return mask, level, STEADY
        light = self.panel.sleep_light
        if mode == 'DISABLED' or light == 'off' or self.panel.power.standby and mode != 'DYNAMIC':
            self.state = 'standby'
            return 0, level, STEADY
        if light == 'white':
            self.state = 'standby'
            return 7, level, STEADY
        if self.panel.sleep_phase == 'off' and (light == 'dynamic' or mode == 'DYNAMIC'):
            self.state = 'standby'
            return STATE_MASKS['finished'], level, BREATHE
        return mask, level, STEADY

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
        try:
            settings = self.settings.value
            self.state = self._indicator_state(now)
            if getattr(self.panel, '_home_pixels_paused', lambda: False)():
                return now + .25
            mask, level, effect = self._scene(settings['light_mode'], settings['led_level'])
            if self.scene_command is not None:
                desired = mask, level, effect
                if desired != self.requested:
                    self.scene_command.send(list(desired), reqclock=BACKGROUND_PRIORITY_CLOCK)
                    self.requested = desired
                return now + .25

            if self.requested is None:
                old_sleep = self.board.commands.get('oled_sleep_light')
                if old_sleep is not None:
                    old_sleep.send([0], reqclock=BACKGROUND_PRIORITY_CLOCK)
            error = effect == ERROR_CYCLE
            if effect == BREATHE:
                level = max(1, level // 8)  # Static, dim sleep on previous IVBs.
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
                'mcu_error_cycle': self.scene_command is not None or self.error_command is not None,
                'mcu_rgb_scenes': self.scene_command is not None,
                'requested_effect': ('steady', 'error_cycle', 'breathe')[self.requested[2]]
                if self.requested is not None and len(self.requested) == 3 else None,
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
