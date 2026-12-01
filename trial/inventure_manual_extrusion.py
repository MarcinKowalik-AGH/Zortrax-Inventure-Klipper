# SPDX-License-Identifier: GPL-3.0-or-later
"""Use the native E planner for Fluidd jogs after a verified material load."""
import math

from greenlet import getcurrent

from .inventure_fluidd import native_control_state, require_idle, select_native_control
from .inventure_tools_core import LOGICAL_EXTRUDERS, e_inverted


MANUAL_DISTANCE = 100.
PRINT_DISTANCE = 5.
MAX_SPEED = 10.


class ManualExtrusion:
    def __init__(self, tools):
        self.tools = tools
        self.board = tools.board
        self.head = tools.head
        self.monitor = tools.jam.monitor
        self.printer = tools.printer
        self.reactor = self.printer.get_reactor()
        self.selection = None
        self.owner = None
        for event in ('inventure:factory_start', 'inventure:native_motion_lost',
                      'stepper_enable:motor_off', 'klippy:shutdown', 'klippy:disconnect'):
            self.printer.register_event_handler(event, self.invalidate)
        self.printer.register_event_handler('inventure:factory_selected', self.selected)
        self.printer.register_event_handler('inventure:before_home', self.before_home)
        for name in ('G0', 'G1'):
            previous = tools.gcode.register_command(name, None)
            tools.gcode.register_command(name, self.wrap_g1(previous))
        for tool, extruder in enumerate(tools.tools):
            extruder.get_status = self.wrap_status(tool, extruder.get_status)

    def _activate(self, tool):
        extruder = self.tools.tools[tool]
        if self.head.get_extruder() is not extruder:
            self.head.flush_step_generation()
            self.head.set_extruder(extruder, extruder.last_position)
            self.printer.send_event('extruder:activate_extruder')

    def invalidate(self, *args):
        self.selection = None

    def before_home(self, *args):
        self.invalidate()
        # Native Home validates the logical T0 heater before running its
        # existing mechanical T0 selection. No E queue is attached here.
        if self.tools.file is None and self.owner is None:
            self._activate(0)

    def selected(self, tool):
        if (self.tools.file is not None or self.tools.print_start.pending or self.owner is not None
                or self.tools.shared.motion_queue is not None or self.printer.is_shutdown()):
            return
        name = 'T%d' % tool
        source = self.monitor.source(name)
        if source in ('CASSETTE', 'EXTERNAL'):
            self._activate(tool)
            self.selection = (tool, source)

    def hot(self, tool, now):
        heater = self.tools.tools[tool].get_heater()
        actual, _ = heater.get_temp(now)
        return heater.can_extrude and math.isfinite(actual) and actual >= heater.min_extrude_temp

    def available(self, tool, now):
        b = self.board
        slot = self.selection
        name = 'T%d' % tool
        pause = self.tools.print_pause
        return bool(slot and slot[0] == tool and slot[1] == self.monitor.source(name)
                    and self.head.get_extruder() is self.tools.tools[tool]
                    and self.owner is None and self.tools.file is None
                    and not self.tools.running and not self.tools.print_start.pending
                    and not pause.busy and pause.context is None
                    and not getattr(self.tools.home, 'sequence_running', False)
                    and not self.printer.is_shutdown() and b.connected
                    and b.load_test_context is None and b.feeder_run_context is None
                    and b.status_received is not None and 0 <= now-b.status_received < .75
                    and not b.status.get('fault') and b.inputs_received is not None
                    and 0 <= now-b.inputs_received < .75
                    and b.inputs['raw'].get(name.lower()+'_a') == 1
                    and self.hot(tool, now))

    def wrap_status(self, tool, previous):
        def status(now):
            state = previous(now)
            if not self.tools.sd.is_active():
                state['can_extrude'] = self.available(tool, now)
            return state
        return status

    def wrap_g1(self, previous):
        def move(gcmd):
            params = gcmd.get_command_parameters()
            if ('E' not in params or set(params) - {'G', 'E', 'F'} or self.tools.sd.is_cmd_from_sd()
                    or self.tools.print_pause.context is not None):
                return previous(gcmd)
            if 'F' not in params or (self.tools.gm.absolute_coord and self.tools.gm.allow_absolute_extrude):
                raise gcmd.error('Use a relative E-only move with an explicit feed rate')
            distance, speed = gcmd.get_float('E'), gcmd.get_float('F') / 60.
            if not (math.isfinite(distance) and .1 <= abs(distance) <= MANUAL_DISTANCE
                    and math.isfinite(speed) and speed >= .1):
                raise gcmd.error('Set Extrude Length from 0.1 to 100 mm and speed of at least 0.1 mm/s')
            try:
                self.jog(distance, speed)
            except (ValueError, OSError) as exc:
                raise gcmd.error(str(exc)) from exc
        return move

    def transport_tool(self):
        if self.owner is None or self.selection is None:
            return None
        tool, source = self.selection
        if (self.head.get_extruder() is self.tools.tools[tool]
                and self.tools.shared.motion_queue == LOGICAL_EXTRUDERS[tool]
                and self.tools.shared.stepper.get_dir_inverted()[0] == e_inverted(tool)
                and not self.printer.is_shutdown()
                and self.monitor.source('T%d' % tool) == source):
            return 'T%d' % tool
        return None

    def owns_move(self, tool, move):
        return (self.owner is getcurrent() and self.transport_tool() == 'T%d' % tool
                and not any(move.axes_d[:3]))

    def _check(self, slot):
        tool, source = slot
        name = 'T%d' % tool
        self.tools.check(self.selection is slot and self.monitor.source(name) == source
                         and self.head.get_extruder() is self.tools.tools[tool],
                         'The confirmed nozzle or its filament source changed')
        self.tools.check(self.hot(tool, self.reactor.monotonic()), 'Heat the selected nozzle above its extrusion threshold')
        raw = self.tools.inputs()
        self.tools.check(raw.get(name.lower()+'_a') == 1, 'Load filament in '+name)

    def jog(self, distance, speed):
        require_idle(self.board)
        slot = self.selection
        self.tools.check(slot is not None and self.owner is None and self.tools.file is None
                         and self.tools.shared.motion_queue is None and not self.tools.print_start.pending
                         and not self.tools.print_pause.busy and not self.tools.home.sequence_running,
                         'Finish loading filament on the selected nozzle before manual extrusion')
        tool, source = slot
        name = 'T%d' % tool
        self.tools.check(not self.monitor.owned_tool, 'Finish the current filament transport first')
        self.tools.check(self.head.get_extruder() is self.tools.tools[tool],
                         'Choose the nozzle identified by the last load or selection')
        self.tools.check(self.hot(tool, self.reactor.monotonic()),
                         'Heat the selected nozzle above its extrusion threshold')
        self.head.wait_moves()
        door = self.board._door_policy_query()
        self.tools.check(not door['reject'] and (not door['enabled']
                         or door['front_door_closed'] and door['lid_closed']),
                         'Close the front door and top cover while Door lock is enabled')
        select_native_control(self.board, native_control_state(self.board))
        self.board._fresh_board_status()
        self.board._fresh_inputs()
        self._check(slot)

        self.owner = getcurrent()
        try:
            self.tools.shared.stepper.set_dir_inverted(e_inverted(tool))
            self.tools.shared.sync_to_extruder(LOGICAL_EXTRUDERS[tool])
            mode = None
            if source == 'CASSETTE':
                mode = 1 if distance > 0. else 4
                self.monitor.begin_manual_jog(name)
                row = self.monitor.set_mode(name, mode)
                self.tools.check(row['a'] and not row['fault'], 'Cassette transport is unavailable')
            self._move(slot, distance, speed, mode)
        finally:
            try:
                if self.monitor.owned_tool == name:
                    self.monitor.stop_recovery()
            finally:
                self.owner = None
                if not self.printer.is_shutdown():
                    self.tools.shared.sync_to_extruder(None)

    def _move(self, slot, distance, speed, mode):
        extruder = self.tools.tools[slot[0]]
        speed = min(speed, MAX_SPEED, extruder.max_e_velocity)
        name = 'T%d' % slot[0]
        start = self.head.get_position()[3]
        length = abs(distance)
        segments = math.ceil(length / min(20., speed * 2.))
        for index in range(1, segments+1):
            self._check(slot)
            if mode is not None:
                row = self.monitor.sample(name)
                self.tools.check(row['a'] and row['mode'] == mode and not row['fault'],
                                 'Cassette transport stopped')
            endpoint = start + distance * index / segments
            self.head.manual_move([None, None, None, endpoint], speed)
            self.head.wait_moves()
