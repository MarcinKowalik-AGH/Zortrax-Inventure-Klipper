# SPDX-License-Identifier: GPL-3.0-or-later
"""Persist R30 operator choices and reapply the MCU-owned door policy."""

import json
import logging

from .inventure_fluidd import require_idle
from .inventure_menu_core import MenuError, SettingsStore


class ControlSettings(SettingsStore):
    DEFAULTS = {'door_lock': None, 'ignore_material_endstops': False}

    @classmethod
    def _validate(cls, value):
        if (value.keys() != cls.DEFAULTS.keys()
                or value['door_lock'] is not None and type(value['door_lock']) is not bool
                or type(value['ignore_material_endstops']) is not bool):
            raise MenuError('Invalid Inventure control settings')


class OperatorSettings:
    def __init__(self, menu):
        self.menu = menu
        self.board = menu.board
        self.gcode = menu.gcode
        self.reactor = menu.reactor
        path = menu.settings.path
        self.store = ControlSettings(path.with_suffix('.operator.json') if path is not None else None)
        self.door_mutex = self.reactor.mutex()
        self.door_applied = None
        self.door_error = None
        self.door_recovery = None
        self.gcode.register_command('INVENTURE_IGNORE_MATERIAL_ENDSTOPS', self.cmd_material_endstops,
                                    desc='Read or change print-time filament presence checks')

    @property
    def ignore_material_endstops(self):
        return self.store.value.get('ignore_material_endstops', False)

    def inlet_allowed(self, value, *, confirm_cassette=False):
        return value == 1 or (value == 0 and self.ignore_material_endstops and not confirm_cassette)

    def cmd_material_endstops(self, gcmd):
        menu = gcmd.get_int('MENU', 0, minval=0, maxval=1)
        if gcmd.get('ENABLE', None) is not None:
            try:
                tools = self.menu.printer.lookup_object('inventure_tools', None)
                if tools is None:
                    raise ValueError('Native R30 print control is unavailable')
                require_idle(self.board)
                if tools.print_start.pending:
                    raise ValueError('Wait for the current print preparation to finish')
                enabled = bool(gcmd.get_int('ENABLE', minval=0, maxval=1))
                self.store.set(ignore_material_endstops=enabled)
            except (OSError, ValueError) as exc:
                raise gcmd.error(str(exc)) from exc
        gcmd.respond_info('INVENTURE_MATERIAL_ENDSTOPS ' + json.dumps(dict(
            ignore=self.ignore_material_endstops, tools=['T0', 'T1'], scope='native_print_presence')))
        if menu:
            self.menu.open('ignore_filament')
            self.menu.menu_dialog_requested = True
            self.menu._sync_menu_dialog()

    @property
    def saved_door(self):
        return self.store.value.get('door_lock')

    def door_target(self):
        saved = self.saved_door
        return self.door_recovery if saved is None else saved

    def connect(self):
        self.door_applied = None
        self.door_error = None
        self.door_recovery = None
        if self.saved_door is not None:
            self.reactor.register_callback(self.restore_at_startup)

    def restore_at_startup(self, eventtime):
        if not self.board.connected:
            return
        try:
            self.require_door_restored()
        except Exception as exc:
            logging.warning('Inventure door lock preference awaits MCU confirmation: %s', exc)

    @staticmethod
    def verified(state):
        if state['reject']:
            raise ValueError(state['reject'])
        return state

    def require_door_restored(self):
        target = self.door_target()
        if target is None or self.door_applied == target:
            return
        with self.door_mutex:
            target = self.door_target()
            if target is None or self.door_applied == target:
                return
            try:
                if not self.board.door_policy_global:
                    raise ValueError('The global Door lock MCU ABI is unavailable')
                current = self.verified(self.board._door_policy_query())
                if current['enabled'] != target:
                    self.verified(self.board._door_policy_query(int(target)))
                self.door_applied = target
                self.door_recovery = None
                self.door_error = None
            except Exception as exc:
                self.door_error = str(exc)
                raise ValueError('Restore saved Door lock before using printer controls: ' + str(exc)) from exc

    def door_policy(self, enabled=None):
        with self.door_mutex:
            previous = self.verified(self.board._door_policy_query())
            self.door_applied = previous['enabled']
            if enabled is None:
                return dict(previous, **self.door_status())
            if self.saved_door is None and self.door_recovery is None:
                self.door_recovery = self.door_applied
            self.door_applied = None
            try:
                state = self.board._door_policy_query(enabled)
            except Exception as exc:
                self.door_error = str(exc)
                raise
            self.door_applied = state['enabled']
            if state['reject']:
                return dict(state, **self.door_status())
            try:
                self.store.set(door_lock=state['enabled'])
            except (OSError, ValueError) as exc:
                rollback = self.door_target()
                try:
                    if self.door_applied != rollback:
                        self.verified(self.board._door_policy_query(int(rollback)))
                    self.door_applied = rollback
                    self.door_recovery = None
                except Exception:
                    self.door_applied = None
                    logging.exception('Inventure could not confirm the previous Door lock choice')
                self.door_error = str(exc)
                raise ValueError('Could not save Door lock: ' + str(exc)) from exc
            self.door_recovery = None
            self.door_error = None
            return dict(state, **self.door_status())

    def door_status(self):
        target = self.door_target()
        return dict(saved_enabled=self.saved_door, applied_enabled=self.door_applied,
                    host_restore_pending=target is not None and self.door_applied != target,
                    preference_error=self.door_error)
