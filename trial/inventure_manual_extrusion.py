# SPDX-License-Identifier: GPL-3.0-or-later
"""Jog the confirmed nozzle on the native E planner while idle."""
import math

from greenlet import getcurrent

from .inventure_factory_core import FactoryProgram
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
        self._activate(tool)
        self.selection = (tool, source)

    def hot(self, tool, now):
        heater = self.tools.tools[tool].get_heater()
        actual, _ = heater.get_temp(now)
        return heater.can_extrude and math.isfinite(actual) and actual >= heater.min_extrude_temp

    def available(self, tool, now):
        # Match Klipper's temperature readiness in Fluidd. Ownership and the
        # physical nozzle are checked when the requested movement starts.
        return self.hot(tool, now)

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
            if ('E' not in params or set(params) - {'G', 'E', 'F'} or self.tools.sd.is_cmd_from_sd()):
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
        status = self.board._fresh_board_status()
        self.tools.check(not status.get('fault') and status.get('armed'), 'MCU is not ready for extrusion')
        self.board._fresh_inputs()

    def _select_nozzle(self, tool):
        home = self.tools.home
        self.tools.check(self.tools.gm.move_transform is None, 'Clear the active mesh before selecting a nozzle')
        self.tools.check(not home.sequence_running, 'Wait for the current homing operation')
        self.selection = None
        home.sequence_running = True
        initial_extruder = self.head.get_extruder()
        try:
            self.tools.gcode.respond_info('T%d | Selecting nozzle' % tool)
            home._require_native()
            kin = self.head.get_kinematics()
            homed = kin.get_status(self.reactor.monotonic())['homed_axes']
            if ('z' not in homed or home.last_result is None
                    or not home.last_result.get('reference_established')):
                home._home_bottom()
            elif self.head.get_position()[2] < 19.:
                home._move_to([None, None, 19.], home.park_speed)
            home._operator_clearance(19.)
            for axis in 'YX':
                if not home._xy_valid(axis):
                    home._home_limit(axis, home.xy_speed_factor)

            def guard():
                require_idle(self.board)
                home._require_native()
                self.tools.check(self.head.get_extruder() is initial_extruder, 'The requested nozzle changed')
                self.tools.inputs()
                door = self.board._door_policy_query()
                self.tools.check(not door['reject'] and (not door['enabled']
                                 or door['front_door_closed'] and door['lid_closed']),
                                 'Close the front door and top cover while Door lock is enabled')

            program = FactoryProgram(self.tools.geometry(tool), 'SELECT')
            program.xy = self.head.get_position()[:2]
            self.tools.follow(self.tools.route(program.select_tool()), 20., False, guard=guard)
            guard()
            self._activate(tool)
            self.selection = (tool, self.monitor.source('T%d' % tool))
        finally:
            home.sequence_running = False

    def select(self, tool):
        require_idle(self.board)
        self.tools.check(tool in (0, 1) and self.owner is None and self.tools.file is None
                         and self.tools.shared.motion_queue is None and not self.tools.print_start.pending
                         and not self.tools.print_pause.busy and not self.tools.home.sequence_running,
                         'Wait for the current printer operation to finish')
        name = 'T%d' % tool
        source = self.monitor.source(name)
        self.tools.check(not self.monitor.owned_tool, 'Finish the current filament transport first')
        if self.selection is not None and self.selection[0] == tool:
            self._activate(tool)
            self.selection = (tool, source)
            return
        select_native_control(self.board, native_control_state(self.board))
        self.board._fresh_board_status()
        raw = self.board._fresh_inputs()['raw']
        self.tools.check(raw.get('tray') == raw.get('bin') == 0, 'Check tray and waste bin')
        door = self.board._door_policy_query()
        self.tools.check(not door['reject'] and (not door['enabled']
                         or door['front_door_closed'] and door['lid_closed']),
                         'Close the front door and top cover while Door lock is enabled')
        self.owner = getcurrent()
        try:
            self._select_nozzle(tool)
        finally:
            self.owner = None

    def jog(self, distance, speed):
        if self.tools.print_pause.context is not None:
            return self.jog_paused(distance, speed)
        require_idle(self.board)
        self.tools.check(self.owner is None and self.tools.file is None
                         and self.tools.shared.motion_queue is None and not self.tools.print_start.pending
                         and not self.tools.print_pause.busy and not self.tools.home.sequence_running,
                         'Wait for the current printer operation to finish')
        tool = self.tools.tools.index(self.head.get_extruder())
        name = 'T%d' % tool
        source = self.monitor.source(name)
        self.tools.check(not self.monitor.owned_tool, 'Finish the current filament transport first')
        self.tools.check(self.hot(tool, self.reactor.monotonic()),
                         'Heat the selected nozzle above its extrusion threshold')
        self.head.wait_moves()
        door = self.board._door_policy_query()
        self.tools.check(not door['reject'] and (not door['enabled']
                         or door['front_door_closed'] and door['lid_closed']),
                         'Close the front door and top cover while Door lock is enabled')
        select_native_control(self.board, native_control_state(self.board))
        self.board._fresh_board_status()
        raw = self.board._fresh_inputs()['raw']
        self.owner = getcurrent()
        try:
            self.tools.check(self.selection is not None and self.selection[0] == tool,
                             'Choose Select %s before moving filament' % name)
            self.selection = (tool, source)
            slot = self.selection
            self._check(slot)
            self.tools.shared.stepper.set_dir_inverted(e_inverted(tool))
            self.tools.shared.sync_to_extruder(LOGICAL_EXTRUDERS[tool])
            mode = None
            if source == 'CASSETTE' and raw.get(name.lower()+'_a') == 1:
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

    def jog_paused(self, distance, speed):
        pause = self.tools.print_pause
        ctx = pause.context
        self.tools.check(ctx.phase == 'paused' and ctx.entered and not pause.busy
                         and ctx.material is None and self.owner is None,
                         'Wait for the print to park and finish any filament operation')
        tool = ctx.tool
        self.tools.check(tool in (0, 1) and self.head.get_extruder() is self.tools.tools[tool],
                         'The parked nozzle is unavailable')
        self.tools.check(self.hot(tool, self.reactor.monotonic()), 'Heat the selected nozzle above its extrusion threshold')
        name = 'T%d' % tool
        source = self.monitor.source(name)
        raw = pause.validate(ctx)
        self.tools.check(self.monitor.owned_tool is None, 'Finish the current filament transport first')
        self.selection = (tool, source)
        self.owner = getcurrent()
        try:
            mode = None
            if source == 'CASSETTE' and raw.get(name.lower()+'_a') == 1:
                mode = 1 if distance > 0. else 4
                self.monitor._start(name, True, manual=True)
                row = self.monitor.set_mode(name, mode)
                self.tools.check(row['a'] and not row['fault'], 'Cassette transport is unavailable')
            remaining = abs(distance)
            while remaining:
                part = min(4., remaining)
                if mode is not None:
                    row = self.monitor.sample(name)
                    self.tools.check(row['a'] and row['mode'] == mode and not row['fault'],
                                     'Cassette transport stopped')
                pause._move_locked(ctx, e=part if distance > 0. else -part,
                                   speed=min(speed, MAX_SPEED))
                remaining -= part
            pause.manual_e_restore = ctx.token
        finally:
            try:
                if self.monitor.owned_tool == name:
                    self.monitor.stop_recovery()
            finally:
                self.owner = None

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
