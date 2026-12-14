"""Dispatch the coupon in R30 Klippy with modeled Home/IO. No hardware connection."""
from contextlib import nullcontext
from functools import reduce
from itertools import groupby
from operator import xor
from pathlib import Path
import fcntl
import os
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from validate import model_print_fan, read_config
runtime, config = map(Path, sys.argv[1:3])
sys.path.insert(0,str(runtime/'klippy'))
import reactor
from toolhead import Move
from extras.inventure_cartridge_rfid import cassette_reader
from extras.inventure_cartridge_stock import CartridgeStock, Stock
from extras.inventure_factory_core import E_STEPS_PER_MM, FactoryError
from extras.inventure_fluidd import bind_operator_heaters
from extras.inventure_hotend_maintenance import FRONT_XY, SERVICE_CLEARANCE
from extras.inventure_jam_monitor import JamMonitor, classify
from extras.inventure_operator_settings import ControlSettings
from extras.inventure_info_store import InfoStore
from extras.inventure_print_start import (starts_with_low_z, CHAMBER_HEAT_TIMEOUT, PRIME_LANES, PRIME_Y, prime_route,
                                         prepare_file, schedule_dual_heat, stock_requirements)
from extras.inventure_pad_mesh import DEFAULT, build_mesh
from extras.inventure_nozzle_offsets import FIELDS
from extras.inventure_power import HOLD_TIME
from extras.inventure_rfid_core import Tag, counter_block


class CassetteIO:
    """Model the MCU end of the established request, reply and AUTO protocol."""
    def __init__(self, loop, inputs, failure, inlet_case=None, keep_buffer=False):
        self.loop, self.inputs, self.failure = loop, inputs, failure
        self.selected = None
        self.lease = 0.
        self.now = 8318.
        self.dropped = False
        self.first_purge_seen = False
        self.blocked_tool = None
        self.inlet_case = inlet_case
        self.forward_windows = []
        self.reported_forward = 0
        self.portion_ms = [None, None]
        self.retract_release_steps = 4800
        self.buffer = [96000, 96000] if keep_buffer else None
        self.rows = [dict(mode=0, fault=0, budget=0, starts=0, pulses=0, forward=0, reverse=0)
                     for _ in range(2)]
        self.actions = dict(select=self.select, mode=self.mode, profile=self.profile,
                            lease=self.renew, query=self.query)

    def connect(self, monitor):
        self.monitor = monitor
        self.commands = {key: SimpleNamespace(send=handler, send_wait_ack=handler)
                         for key, handler in self.actions.items()}
        monitor.commands = self.commands
        monitor.clock_hz = 120_000_000
        self.loop.register_async_callback = lambda cb: cb(self.now - .001)

    def select(self, args):
        self.selected = args[0]

    def mode(self, args):
        tool, mode, _ = args
        assert not mode or not self.rows[tool]['fault']
        self.rows[tool]['mode'] = mode
        if self.inlet_case and mode == 2:
            forward = self.rows[tool]['forward']
            self.forward_windows.append((tool, self.now, forward))
            self.reported_forward = forward

    def profile(self, args):
        tool, _, duration, budget = args
        self.portion_ms[tool] = duration
        self.rows[tool].update(budget=budget, fault=0)

    def renew(self, args):
        assert args == [0x5031334c]
        self.lease = self.now + .5

    def extrude(self, delta):
        if self.selected is None:
            return
        row = self.rows[self.selected]
        steps = round(delta * 960.)
        row['budget'] -= steps
        if self.buffer is not None:
            self.buffer[self.selected] -= steps
        if steps >= 0:
            row['forward'] += steps
        else:
            row['reverse'] -= steps
            if (self.monitor.recovery and row['mode'] == 4 and self.retract_release_steps is not None
                    and row['reverse'] >= self.retract_release_steps):
                self.inputs['t%d_a' % self.selected] = 0
                if self.blocked_tool == self.selected:
                    self.blocked_tool = None

    def query(self, _):
        selected = self.rows[self.selected]
        before_first_wipe = self.selected == 0 and selected['forward'] >= 19693 and not selected['starts']
        if (before_first_wipe and self.first_purge_seen
                and (not self.dropped or self.failure == 'lost_reports')):
            # The first query during T0 wipe loses both replies. For the
            # recovered case the next query delivers while the reactor still
            # carries the previous eventtime. The sustained case never replies.
            self.dropped = True
            return
        for tool, row in enumerate(self.rows):
            inlet = 't%d_a' % tool
            if self.inlet_case and row['mode'] == 2 and self.now < self.lease:
                passed = self.now - self.forward_windows[-1][1]
                if passed >= .5 and len(self.forward_windows) >= 4 and self.inlet_case in ('ok', 'changed_after_feed'):
                    self.inputs[inlet] = 1
                    if row['forward'] > self.reported_forward:
                        row['pulses'] += 3
                        self.reported_forward = row['forward']
                if passed >= .5 and self.inlet_case == 'lid_during_feed':
                    self.inputs['lid'] = 0
            a = self.inputs[inlet]
            auto = row['mode'] == 1 and self.now < self.lease and self.blocked_tool != tool
            first_demand = self.dropped if tool == 0 else row['forward'] >= 5000
            # Reinstalling the MCU profile resets its report counter. The
            # material in the physical cassette buffer stays where it was.
            supply = self.buffer[tool] if self.buffer is not None else row['budget']
            demand = bool(auto and (self.monitor.recovery
                                    or (first_demand if not row['starts'] else supply < 3000)))
            if a and demand:
                row['starts'] += 1
                row['pulses'] += 3
                row['budget'] = 20160
                if self.buffer is not None:
                    self.buffer[tool] = row['budget']
            clock = int(self.now * self.monitor.clock_hz) & 0xffffffff
            fault = 3 if self.failure == 'cassette_fault' and tool == 0 and before_first_wipe else row['fault']
            self.monitor._receive(dict(row, channel=tool, clock=clock, live=int(self.now < self.lease),
                                       a=a, b=int(demand or fault == 3), running=int(demand and a), fault=fault,
                                       last_pulse_clock=clock if row['pulses'] else 0,
                                       **{'#receive_time':self.now}))
        self.first_purge_seen |= before_first_wipe


def sd_closed(tools):
    return (tools.sd.current_file is None and tools.file is None and tools.print_start.file is None
            and tools.bound_tool is None and tools.shared.motion_queue is None
            and not tools.jam.monitor.owned_tool and tools.gm.homing_position[:3] == [0., 0., 0.])


def numbered_file(program):
    lines = []
    for number, line in enumerate(program.splitlines(), 1):
        code, separator, comment = line.partition(';')
        command = f'N{number} {code.rstrip()}'
        checksum = reduce(xor, command.encode('ascii'), 0)
        lines.append(f'{command}*{checksum}{separator}{comment}\n')
    return ''.join(lines)


def pick_panel(menu, run, label):
    menu.view.selected = [text for text, _ in menu.view.options].index(label)
    run(menu.panel_select_command(True))


def exercise_hotend(case, t, raw, io, moves, messages, callbacks):
    if case.startswith('oem_'):
        return exercise_oem_hotend(case, t, raw, io, moves, messages, callbacks)
    hotend, menu = t.hotend_maintenance, t.board.zortrax
    run = t.gcode.run_script_from_command
    ctx = t.print_pause.context
    replace = case in ('idle_replace', 'paused_replace', 'cancel_refit')
    second = case in ('idle_replace', 'paused_other')
    tool = int(second)
    if ctx is not None:
        callbacks.pop()(io.now)
        assert ctx.entered and ctx.phase == 'paused'
        original_state = ctx.saved_state.copy()
        original_file = t.sd.current_file
        original_cursor = t.sd.file_position
        original_mesh = t.gm.move_transform
        run('INVENTURE_HOTEND_TOOLS')
    elif second:
        run('INVENTURE_HOTEND_TOOLS TOOL=T1')
    else:
        run('INVENTURE_HOTEND_TOOLS TOOL=T0')
    prepare_index = len(moves)

    def pick(label):
        if second:
            return pick_panel(menu, run, label)
        prefix = '// action:prompt_button %s|' % label
        return run(next(row[len(prefix):] for row in reversed(messages) if row.startswith(prefix)))

    if ctx is not None:
        pick('Right hotend (T1)' if second else 'Left hotend (T0)')
    mode = 'Replace nozzle' if replace else ('Clean nozzle' if ctx is not None else 'Clean hotend')
    custom_target = case in ('idle_bore', 'idle_replace', 'paused_clean')
    heater_name = hotend.heaters[tool].get_name()
    if custom_target:
        run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=247' % heater_name)
    pick(mode)
    if custom_target:
        assert 'Start at 247 C' in dict(menu.view.options), menu.view.options
        run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=249' % heater_name)
        pick('Start at 247 C')
        assert hotend.run is None and not callbacks
        assert 'Start at 249 C' in dict(menu.view.options), menu.view.options
    start = next(label for label, _ in menu.view.options if label.startswith('Start at '))
    if case == 'open_front':
        raw['front_door'] = 0
        oled = t.printer.lookup_object('inventure_oled')
        menu.view.selected = [label for label, _ in menu.view.options].index(start)
        with patch.object(t.gcode, 'run_script', run), patch('logging.exception') as unexpected:
            oled._script(menu.panel_select_command(True))
        unexpected.assert_not_called()
        assert menu.view.title == 'Operation unavailable'
        assert 'Close the front door and lid' in oled.message[1]
        assert not hotend.run and not moves and not callbacks
        assert not any(h.target_temp for h in hotend.heaters)
        print('PASS OLED hotend start refused at the open front door before heat or motion')
        return
    if case == 'door_interlock':
        try:
            pick(start)
        except t.printer.command_error as exc:
            assert 'Door lock disabled' in str(exc)
        else:
            raise AssertionError('The wizard moved with the front door lock enabled')
        assert not moves and not hotend.run and not callbacks
        assert not any(h.target_temp for h in hotend.heaters)
        print('PASS hotend admission refuses enabled Door lock before heating or moving')
        return
    pick(start)
    callbacks.pop()(io.now)
    assert hotend.run is not None and hotend.run.phase == 'gloves', hotend.last
    assert hotend.run.tool == t.bound_tool == tool
    assert hotend.heaters[tool].target_temp == hotend.run.target
    assert not hotend.heaters[1-tool].target_temp
    assert tuple(t.head.get_position()[:2]) == FRONT_XY
    native_bottom = t.head.get_kinematics().limits[2][1]
    assert t.head.get_position()[2] == native_bottom
    assert all(a[2] == b[2] == native_bottom for a, b in moves[prepare_index:]
               if a[:2] != b[:2]), moves[prepare_index:]
    service_index = len(moves)
    for command in ('G1 X82 F600', 'M104 S230', 'SDCARD_PRINT_FILE FILENAME=other.gcode'):
        try:
            run(command)
        except t.printer.command_error as exc:
            assert 'Hotend maintenance is active' in str(exc)
        else:
            raise AssertionError('Unexpected command during nozzle maintenance: '+command)
    raw['front_door'] = 0
    if case == 'lid_open':
        raw['lid'] = 0
        hotend.check_waiting(io.now)
        assert hotend.run is None and hotend.last['phase'] == 'failed' and not hotend.heaters[tool].target_temp
        assert len(moves) == service_index
        print('PASS hotend lid interlock ends the front access without movement')
        return
    pick('Ready to purge')
    callbacks.pop()(io.now)
    if case == 'cancel_refit':
        assert hotend.refit_needed == 'T0'
        pick('Cancel maintenance')
        assert hotend.last['phase'] == 'cancelled' and hotend.heaters[tool].target_temp == 0.
        try:
            run('G1 X82 F600')
        except t.printer.command_error as exc:
            assert 'Refit the nozzle' in str(exc)
        else:
            raise AssertionError('Lost the nozzle removal confirmation guard')
        run('INVENTURE_HOTEND_MAINTENANCE')
        pick('Nozzle and cover fitted')
        assert hotend.refit_needed is None
        try:
            run('G1 X82 F600')
        except t.printer.command_error as exc:
            assert 'Close the front door and lid' in str(exc)
        else:
            raise AssertionError('The front door was not checked after cancelling maintenance')
        assert all(a[:3] == b[:3] for a, b in moves[service_index:])
        print('PASS hotend cancellation stops heat and fences motion until refit is confirmed')
        return
    if mode == 'Clean nozzle':
        pick('Nozzle cleaned')
    else:
        assert hotend.refit_needed == 'T%d' % tool
        before = t.head.get_position()[3]
        pick('Nozzle removed')
        callbacks.pop()(io.now)
        if case == 'idle_bore':
            assert .9 <= t.head.get_position()[3]-before <= 1.1
        pick('Material removed')
        pick('Nozzle fitted')
    callbacks.pop()(io.now)
    assert hotend.run is not None and hotend.run.test_mm > 0.
    pick('Filament is flowing')
    assert all(a[:3] == b[:3] for a, b in moves[service_index:])
    pick('Close confirmed / Finish')
    assert hotend.run.phase == 'close' and not callbacks
    assert any('Close the front door and lid before moving' == label for label, _ in menu.view.options)
    raw['front_door'] = 1
    pick('Close confirmed / Finish')
    callbacks.pop()(io.now)
    assert hotend.run is None and hotend.last['phase'] == 'done' and hotend.last['flow']
    assert not any(h.target_temp for h in hotend.heaters)
    assert hotend.refit_needed is None
    if ctx is not None:
        assert t.sd.current_file is original_file and t.sd.file_position == original_cursor
        assert ctx.saved_state == original_state and t.gm.saved_states['PAUSE_STATE'] == original_state
        assert t.gm.move_transform is original_mesh
        assert ctx.nozzle_reference_changed == replace
        if replace:
            try:
                run('RESUME')
            except t.printer.command_error as exc:
                assert 'Nozzle removal invalidated' in str(exc)
            else:
                raise AssertionError('The original print resumed with an unverified nozzle height')
            run('CANCEL_PRINT')
            assert t.sd.print_stats.state == 'cancelled'
        else:
            run('RESUME')
            callbacks.pop()(io.now)
            assert t.sd.is_active() and t.bound_tool == ctx.print_tool
    else:
        assert t.shared.motion_queue is None
    print('PASS guided hotend', case, 'T%d' % tool, 'front XY, bounded native E, prompts and safe exit')


def exercise_oem_hotend(case, t, raw, io, moves, messages, callbacks):
    hotend, menu = t.hotend_maintenance, t.board.zortrax
    run = t.gcode.run_script_from_command
    ctx = t.print_pause.context
    tool = int(case in ('oem_t1_oled', 'oem_paused_t0_to_t1'))
    panel = case == 'oem_t1_oled'
    if ctx is not None:
        callbacks.pop()(io.now)
        assert ctx.entered and ctx.phase == 'paused'
        saved = (t.sd.current_file, t.sd.file_position, ctx.saved_state.copy(), t.gm.move_transform)
    prepare_index = len(moves)
    # The five-millimetre nozzle retract does not unload the long inlet path.
    io.retract_release_steps = None
    manual_targets = case != 'oem_t0_fluidd'
    if manual_targets:
        for index, heater in enumerate(hotend.heaters):
            run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=%d' % (heater.get_name(), 247 if index == tool else 236))
    else:
        t.board.material_service.profiles['T0']['load_temp'] = 231.
        t.board.material_service.profiles['T1']['load_temp'] = 232.

    def command(label):
        prefix = '// action:prompt_button %s|' % label
        return next(row[len(prefix):] for row in reversed(messages) if row.startswith(prefix))

    def pick(label):
        if panel:
            return pick_panel(menu, run, label)
        return run(command(label))

    if ctx is None:
        run('INVENTURE_MAIN_MENU' if panel else 'INVENTURE_MAINTENANCE')
        if panel:
            pick('Maintenance')
        pick('Hotend maintenance')
    else:
        menu.open('job_info')
        pick_panel(menu, run, 'Hotend maintenance')
    assert not any(label in ('Clean nozzle', 'Clean hotend', 'Replace nozzle', 'Set temperature')
                   for label, _ in menu.view.options)
    # A menu opened at 247 C must use the live manual target at activation.
    if manual_targets:
        run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=249' % hotend.heaters[tool].get_name())
    saved_targets = tuple(heater.target_temp for heater in hotend.heaters)
    heat_targets = saved_targets if manual_targets else (231., 232.)
    pick('Right hotend maintenance (support)' if tool else 'Left hotend maintenance (model)')
    assert hotend.run is not None and hotend.run.mode == 'OEM' and hotend.run.target == heat_targets[tool]
    assert len(callbacks) == 1
    callbacks.pop()(io.now)
    if case in ('oem_z_failure', 'oem_no_clearance', 'oem_bottom_outside'):
        assert hotend.run is None and hotend.last['phase'] == 'failed', hotend.last
        assert not hotend.refit_needed and not any(heater.target_temp for heater in hotend.heaters)
        assert not any(a[:2] != b[:2] or a[3] != b[3] for a, b in moves[prepare_index:])
        assert not any('Wear safety gloves' in message for message in messages)
        print('PASS OEM hotend preparation failure does not offer nozzle removal or heat:', case)
        return
    service = hotend.run
    assert service is not None and service.phase == 'gloves', hotend.last
    native_bottom = t.head.get_kinematics().limits[2][1]
    assert tuple(t.head.get_position()[:2]) == FRONT_XY
    assert t.head.get_position()[2] == service.access_z == native_bottom
    preparation = moves[prepare_index:]
    assert all(a[2] == b[2] == native_bottom for a, b in preparation if a[:2] != b[:2]), preparation
    assert not any(a[3] != b[3] for a, b in preparation), preparation
    assert tuple(heater.target_temp for heater in hotend.heaters) == heat_targets
    if ctx is None:
        assert service.service_reference is not None and not t.reference_valid()
        assert t.reference is None
    else:
        assert service.service_reference is None and t.reference_valid()
        assert t.bound_tool == tool
    if case == 'oem_already_bottom':
        assert not any(a[2] != b[2] for a, b in preparation), preparation
    service_index = len(moves)
    raw['front_door'] = 0
    if case == 'oem_cancel_before_remove':
        pick('Cancel maintenance')
        assert hotend.run is None and hotend.refit_needed is None
        assert not any(heater.target_temp for heater in hotend.heaters)
        assert len(moves) == service_index and not t.reference_valid()
        print('PASS OEM hotend cancel before the removal prompt leaves no false refit requirement')
        return
    old_continue = command('Continue')
    pick('Continue')
    assert hotend.refit_needed == 'T%d' % tool and hotend.run.phase == 'remove'
    assert len(moves) == service_index  # No invented purge before nozzle removal.
    if case == 'oem_stale_choice':
        try:
            run(old_continue)
        except t.printer.command_error as exc:
            assert 'expired' in str(exc).lower(), str(exc)
        else:
            raise AssertionError('The previous OEM prompt was accepted twice')
        assert hotend.run.phase == 'remove' and len(moves) == service_index
        run('INVENTURE_HOTEND_MAINTENANCE')
    if case in ('oem_reference_lost', 'oem_motor_off'):
        if case == 'oem_reference_lost':
            t.home.xy_references['X'] = dict(t.home.xy_references['X'])
            hotend.check_waiting(io.now)
        else:
            t.printer.send_event('inventure:native_motion_lost')
        assert hotend.run is None and hotend.last['phase'] == 'failed'
        assert hotend.refit_needed == 'T%d' % tool
        assert not any(heater.target_temp for heater in hotend.heaters)
        assert len(moves) == service_index and not t.reference_valid()
        print('PASS OEM hotend reference loss retains refit and shuts down service heat:', case)
        return
    if case != 'oem_cancel_not_removed':
        first_feed = len(moves)
        pick('Nozzle removed')
        callbacks.pop()(io.now)
        assert hotend.run is service and service.phase == 'debris', hotend.last
        first_moves = moves[first_feed:]
        forward = sum(b[3]-a[3] for a, b in first_moves if b[3] > a[3])
        reverse = sum(a[3]-b[3] for a, b in first_moves if b[3] < a[3])
        assert abs(forward - (1. if case == 'oem_stop_feed' else 100.)) < 1.e-6, forward
        assert abs(reverse-5.) < 1.e-6, reverse
        assert all(abs(b[3]-a[3]) <= 1.000001 for a, b in first_moves)
        negative = next(i for i, (a, b) in enumerate(first_moves) if b[3] < a[3])
        assert all(b[3] <= a[3] for a, b in first_moves[negative:])
    if case in ('oem_cancel_not_removed', 'oem_cancel_removed'):
        pick('Cancel maintenance')
        assert hotend.run is None and hotend.refit_needed == 'T%d' % tool
        assert not any(heater.target_temp for heater in hotend.heaters)
        try:
            run('G1 X82 F600')
        except t.printer.command_error as exc:
            assert 'Refit the nozzle' in str(exc)
        else:
            raise AssertionError('Cancellation discarded the nozzle assembly guard')
        run('INVENTURE_HOTEND_MAINTENANCE')
        assert menu.view.title == 'Nozzle refit required'
        if case == 'oem_cancel_removed':
            assert 'Nozzle and cover fitted' in dict(menu.view.options)
            assert not callbacks and hotend.refit_needed == 'T%d' % tool
            print('PASS removed-nozzle cancellation cannot restart or move without operator refit confirmation')
            return
        # This models a truthful explicit acknowledgement: the operator never
        # unscrewed the nozzle. Opening/cancelling alone must not clear it.
        count = len(moves)
        pick('Nozzle and cover fitted')
        assert hotend.refit_needed is None and len(moves) == count
        assert not any(heater.target_temp for heater in hotend.heaters)
        try:
            run('G1 X82 F600')
        except t.printer.command_error as exc:
            assert 'Close the front door and lid' in str(exc)
        else:
            raise AssertionError('Refit confirmation silently cleared the open-door guard')
        raw['front_door'] = 1
        pick('Left hotend maintenance (model)')
        callbacks.pop()(io.now)
        assert hotend.run is not None and hotend.run.phase == 'gloves' and hotend.refit_needed is None
        pick('Cancel maintenance')
        assert not t.reference_valid()
        print('PASS explicit still-assembled confirmation recovers a cancelled OEM service without false removal')
        return
    pick('Material removed')
    assert service.phase == 'install' and hotend.refit_needed == 'T%d' % tool
    second_feed = len(moves)
    pick('Nozzle fitted')
    assert hotend.refit_needed is None
    callbacks.pop()(io.now)
    assert hotend.run is service and service.phase == 'flow', hotend.last
    second_moves = moves[second_feed:]
    expected_feed = 1. if case == 'oem_stop_feed' else 100.
    assert abs(service.test_mm - expected_feed) < 1.e-6
    assert abs(sum(b[3]-a[3] for a, b in second_moves)-expected_feed) < 1.e-6
    assert all(0. <= b[3]-a[3] <= 1.000001 for a, b in second_moves)
    assert all(a[:3] == b[:3] for a, b in moves[service_index:])
    pick('Material removed / Finish')
    assert hotend.run is service and service.phase == 'flow' and not callbacks
    assert any('Close the front door and lid before moving' == label for label, _ in menu.view.options)
    raw['front_door'] = 1
    pick('Material removed / Finish')
    callbacks.pop()(io.now)
    assert hotend.run is None and hotend.last['phase'] == 'done' and hotend.refit_needed is None
    assert tuple(heater.target_temp for heater in hotend.heaters) == saved_targets
    assert t.head.get_position()[2] == native_bottom
    labels = dict(menu.view.options)
    assert 'Nozzle service finished' not in labels and 'Check nozzle alignment / offsets' not in labels
    if ctx is not None:
        assert (t.sd.current_file, t.sd.file_position, ctx.saved_state, t.gm.move_transform) == saved
        assert ctx.nozzle_reference_changed
        assert menu.view.kind == 'job' and menu.view.data['state'] == 'paused'
        assert menu.view.data['print_pause'] == ctx.token
        assert 'Nozzle changed - cancel print' in labels and 'Stop this print' in labels
        assert 'Resume this print' not in labels and menu.menu_dialog_token is None
        try:
            run('RESUME')
        except t.printer.command_error as exc:
            assert 'Nozzle removal invalidated' in str(exc)
        else:
            raise AssertionError('Nozzle replacement incorrectly retained the print-height datum')
        run('CANCEL_PRINT')
        assert t.sd.print_stats.state == 'cancelled'
    else:
        assert t.reference is None and not t.reference_valid() and t.shared.motion_queue is None
        assert menu.view.data['operator_page'] == 'heads'
        assert set(labels) == {'Back', 'Left hotend maintenance (model)', 'Right hotend maintenance (support)'}
        assert menu.operator_page_open and menu.menu_dialog_token == menu.view.token
        assert menu.printer.lookup_object('inventure_oled').oem_menu.page == 'heads'
    print('PASS OEM hotend', case, 'full native Z, original prompts, 100 mm feed caps / 5 mm retract, target restoration and menu return')


def replay(failure=None, source='EXTERNAL', print_file=None, expected_tools=(), expected_load=(), paused=None,
           filename='model.gcode', rejected=None, mesh_heights=None, oem=False, rfid_material=False,
           prime_lane=PRIME_LANES[0], entry='fluidd', stock_short=None, fan_speeds=(), fan_before=0,
           chamber_target=None, hotend_case=None, thermal_case=None, ignore_inlet=False,
           stock_interrupted=None, nozzle_heat_case=None, tool_changes=(), restore_loads=False,
           stock_mm=12000, expected_layers=None, prime_timing=False):
    loop = reactor.Reactor()
    printer = read_config(loop, config, 'offline-model-replay')
    rfid = cassette_reader(printer)
    inlet_case = paused.removeprefix('runout_reload_') if (paused or '').startswith('runout_reload_') else None
    if rfid is None and rfid_material:
        return
    if rfid is not None:
        rfid.enabled = rfid_material
    if rfid_material:
        def read_current(channel):
            if failure == 'rfid_missing':
                raise FactoryError('T%d cassette RFID: no tag' % channel)
            code = (5, 13)[channel]
            remaining = 1 if channel == stock_short else stock_mm
            ctx = t.print_pause.context
            changed = (inlet_case == 'changed' and ctx is not None
                       or inlet_case == 'changed_after_feed' and ctx is not None and ctx.material is not None)
            if failure == 'cassette_changed_during_load' and channel not in expected_load:
                changed = ('load', expected_load[0]) in stages
            prefix = b'NEW' if changed else b'TAG'
            tag = Tag(prefix + bytes([channel]), code, channel, 20000, remaining,
                      b'Black', bytes([code]), counter_block(remaining), b'Black')
            rfid._remember(channel, tag)
            return tag
        rfid.read_current = read_current
    t = printer.lookup_object('inventure_tools')
    t.connect()
    head, kin, gm, gc = t.head, t.head.get_kinematics(), t.gm, t.gcode
    gc._handle_ready()
    t.print_pause.klipper_pause.handle_connect()
    fan_outputs = model_print_fan(printer) if fan_speeds else []
    b = t.board
    thermal = t.print_thermal
    rear = []
    thermal.fan.set_speed = rear.append
    vector = (11 if oem else 5, -10950000, 451562, 1635287, 250000 if oem else 0, -800000 if oem else 0)
    t.offset_store.board = b
    t.offset_store.commands = dict(read=SimpleNamespace(send=lambda args, **kw:
        dict(token=args[0], status=0, board_id=1234, revision=3, **dict(zip(FIELDS, vector)))))
    raw = dict(tray=0,bin=0,nozzle_contact=1,t0_a=1,t0_b=0,t1_a=1,t1_b=0)
    io = CassetteIO(loop, raw, failure, inlet_case, keep_buffer=bool(tool_changes))
    loop.monotonic = lambda: io.now
    b.inputs, b.connected, b.status = {'raw':raw}, True, {'armed':1,'fault':0}
    b.procedure_profiles = ({},{},{})
    b.nozzle_service_target_max = 310.
    def refresh():
        b.inputs_received = b.status_received = loop.monotonic()
        return b.inputs
    refresh()
    b._fresh_inputs = refresh
    b._control_query = lambda: dict(mode='NATIVE', armed=1, fault=0, latched=0)
    bind_operator_heaters(b)
    b._door_policy_query = lambda: dict(enabled=False, front_door_closed=False,
                                       lid_closed=False, reject=None)
    if failure == 'tool_change_door':
        b._door_policy_query = lambda: dict(enabled=t.print_start.started, front_door_closed=False,
                                           lid_closed=True, reject=None)
    if thermal_case is not None:
        raw.update(front_door=1, lid=1)
    if inlet_case is not None:
        raw.update(front_door=1, lid=int(inlet_case != 'lid_open'))
    if hotend_case is not None:
        raw.update(front_door=1, lid=1)
        b._door_policy_query = lambda: dict(enabled=hotend_case == 'door_interlock',
            front_door_closed=bool(raw['front_door']), lid_closed=bool(raw['lid']),
            reject=None, lock_command_mask=3 if hotend_case == 'door_interlock' else 0)
        head.get_last_move_time = lambda: io.now
    if hotend_case is None or not hotend_case.startswith('oem_'):
        t.home._require_native = lambda: None
    t.home.kin = kin
    kin.limits = [(-2.,136.),(-3.,135.),(-.7,139.35)]
    limits = kin.limits[:]
    t.home.xy_references = dict(X={},Y={})
    shutdown = []
    printer.invoke_shutdown = shutdown.append
    printer.is_shutdown = lambda: bool(shutdown)
    # The accepted Home, serial IO and physical heater are modeled.
    stages = []
    def home(cmd):
        assert not t.sd.is_active()
        stages.append('home')
        head.commanded_pos[:3] = [80., 65., 5.]
        gm.reset_last_position()
        t.home.last_result = dict(coordinate_saved=True,terminal='done')
    gc.gcode_handlers['G28'] = home
    job = Path(__file__).with_name('Inventure_R30_PLA_Dual.gcode')
    positions = []
    primes = []
    timer_samples = set()
    moves = []
    messages = []
    gc.register_output_handler(messages.append)
    def check_print_entry(message):
        if prime_timing and 'PRINT_START | Ready' in message:
            handoff = [v + n for v, n in zip(t.entry, t.origin)]
            pos = head.get_position()
            assert all(abs(a - b) < 1.e-7 for a, b in zip(pos[:2], handoff))
            if t.print_start.direct_start_z:
                assert abs(gm.get_status(io.now)['gcode_position'][2] - 3.) < 1.e-7
            else:
                assert abs(pos[2] - handoff[2]) < 1.e-7
    gc.register_output_handler(check_print_entry)
    pending = io.now
    runout = paused is not None and paused.startswith('runout_')
    jam = paused in ('extruder_jam', 'cassette_jam')
    interrupted_at = None
    nozzle_waits = []
    heater_history = []
    head.commanded_pos[:] = [80.,65.,5.,0.]
    head.flush_step_generation = lambda: None
    def move(pos,speed):
        nonlocal pending, interrupted_at
        m = Move(head, head.get_position(), pos, speed)
        if m.move_d:
            moves.append((tuple(head.get_position()), tuple(pos)))
            kin.check_move(m)
            if m.axes_d[3]:
                head.get_extruder().check_move(m,3)
                head.get_extruder().last_position = pos[3]
                if t.phase.endswith(' prime line'):
                    primes.append((len(moves)-1, t.bound_tool))
                    if prime_timing:
                        refresh()
                        # UART updated the input 6 ms after this timer pass began.
                        assert mon.poll(io.now - .006) is None and not mon.latched
                        timer_samples.add(t.bound_tool)
                elif t.hotend_maintenance.run is None:
                    positions.append((t.bound_tool, list(pos), t.shared.stepper.get_dir_inverted()[0], m.axes_d[3]))
                if source == 'CASSETTE' or paused:
                    io.extrude(m.axes_d[3])
        if failure == 'supply' and pos[1] < 100 and t.bound_tool == 1:
            raw['t1_a'] = 0
        if failure == 'press' and pos[:2] == [0.,154.5]:
            raise ValueError('Injected failure during T1 press')
        head.commanded_pos[:] = pos
        refresh()
        pending = max(io.now, pending) + m.min_move_t
        if ((runout or failure == 'printing_monitor') and paused not in ('runout_end', 'runout_handoff')
                and interrupted_at is None and t.bound_tool in t.first_path and m.axes_d[3] > 0
                and pos[1] < 100 and any(m.axes_d[:2])):
            interrupted_at = t.sd.get_file_position()
            raw['t%d_a' % t.bound_tool] = 0
            if paused != 'runout_inlet':
                if failure == 'printing_monitor':
                    b.inputs_received = io.now - 2.
                t.jam.running = True
                t.jam._tick(io.now)
                assert mon.latched and (shutdown if failure == 'printing_monitor' else t.print_pause.pending_filament)
                if inlet_case == 'low_stock':
                    identity = rfid.print_identity(t.bound_tool)
                    record = rfid.stock.rows[identity]
                    record.steps += round((record.remaining - 1) * E_STEPS_PER_MM)
        if (jam and interrupted_at is None and t.bound_tool in t.first_path
                and t.phase.endswith(' printing') and m.axes_d[3] < 0 and pos[1] < 100):
            tool = t.bound_tool
            row = io.rows[tool]
            interrupted_at = t.sd.get_file_position()
            assert source == 'CASSETTE' and raw['t%d_a' % tool] == 1 and row['mode'] == 1
            io.blocked_tool = tool
            if paused == 'extruder_jam':
                # The field report was a negative allowance during a retract,
                # with the inlet present and no MCU transport fault.
                retract_steps = round(-m.axes_d[3] * 960.)
                mon.allowances[tool].update(starts=row['starts'], forward=row['forward'],
                                            reverse=row['reverse'] - retract_steps,
                                            budget=-82 - retract_steps)
                row['budget'] = -82
            else:
                row['fault'] = 3
            t.jam.running = True
            t.jam._tick(io.now)
            assert not shutdown and mon.latched and t.print_pause.pending_filament, shutdown
            assert row['mode'] == 0 and mon.owned_tool is None  # The feeder stopped before parking.
    head.move = move
    if hotend_case is not None and hotend_case.startswith('oem_') and paused is None:
        t.home.toolhead = head
        native_limits = list(limits)
        if hotend_case == 'oem_no_clearance':
            native_limits[2] = (-.7, 10.)
        t.home.last_result = None
        t.home.xy_references = {}
        t.home.xy_frame_release_mm = {}
        kin.limits = [(1., -1.)] * 3
        b._z_home_inputs = lambda expected: dict(raw)
        t.home.stepper = kin.rails[2].get_steppers()[0]
        def service_bottom():
            stages.append('service_bottom')
            assert not any(isinstance(stage, str) and stage == 'home' for stage in stages)
            if hotend_case == 'oem_z_failure':
                raise FactoryError('Injected PE12 bottom motion failure')
            kin.limits[2] = native_limits[2]
            dest = head.get_position()
            dest[2] = native_limits[2][1]
            head.move(dest, 3.)
            head.wait_moves()
            raw['z_bottom'] = 1
            if hotend_case in ('oem_t0_fluidd', 'oem_bottom_outside'):
                steps_after_trigger = 1 if hotend_case == 'oem_t0_fluidd' else 2
                head.commanded_pos[2] += steps_after_trigger * t.home.stepper.get_step_dist()
            t.home.last_result = None
        def service_clearance(distance):
            assert raw['z_bottom'] == 1 and head.get_position()[2] >= distance
        def service_xy(axis, factor):
            stages.append('service_' + axis)
            assert head.get_position()[2] == native_limits[2][1]
            index = 'XY'.index(axis)
            kin.limits[index] = native_limits[index]
            dest = head.get_position()
            dest[index] = 5.
            head.move(dest, 5.)
            head.wait_moves()
            t.home.xy_references[axis] = dict(release_mm=.125)
            t.home.xy_frame_release_mm[axis] = .125
        t.home._home_bottom = service_bottom
        t.home._operator_clearance = service_clearance
        t.home._home_limit = service_xy
        if hotend_case == 'oem_already_bottom':
            kin.limits = native_limits
            head.commanded_pos[2] = native_limits[2][1]
            t.home.last_result = dict(reference_established=True, terminal='done')
            t.home.xy_references = {axis: dict(release_mm=.125) for axis in 'XY'}
            t.home.xy_frame_release_mm = dict(X=.125, Y=.125)
            raw['z_bottom'] = 1
    gm._handle_ready()
    expected_mesh = None
    if mesh_heights is not None:
        mesh = t.mesh
        mesh.board = b
        mesh.bed.handle_connect()
        refs = dict(pad='a' * 64, level='b' * 64)
        mesh._references = lambda: refs
        center = [t.home.pad_x, t.home.pad_y]
        record = dict(center_xy=center, heights_steps=mesh_heights, references=refs)
        mesh.records = {DEFAULT: record}
        mesh.selected = DEFAULT
        mesh._update_profiles()
        mesh._show(DEFAULT)
        assert gm.move_transform is None
        expected_mesh = build_mesh(record, DEFAULT)
    mon = t.jam.monitor
    mon.source = lambda name: (source if name in ('T%d' % i for i in expected_tools)
                               or print_file is None else 'UNKNOWN')
    stats = printer.lookup_object('print_stats')
    chamber = t.print_start.chamber
    chamber.connect()
    chamber_samples = [24., 24., 25.]
    chamber_pwm = []
    chamber_started_at = None
    chamber_checks = 0
    pcb = [None if thermal_case == 'missing_at_start' else 24.]
    pcb_cases = ('layer', 'critical', 'sensor_lost', 'door', 'cancel', 'reheat_trip')
    reheat_tripped = False
    sample_in = b.panel_temperature

    def panel_temperature(channel, now):
        if channel == 7:
            return (pcb[0], 'valid') if pcb[0] is not None else (None, 'stale')
        if chamber_target is not None and channel in (2, 3, 4):
            sample = chamber_samples[channel-2]
            return (sample, 'valid') if sample is not None else (None, 'stale')
        return sample_in(channel, now)

    b.panel_temperature = panel_temperature
    if chamber_target is not None:
        b.mcu.estimated_print_time = lambda eventtime: eventtime
        # Keep the actual heater and PID owners. Model only ADC samples and
        # acknowledge duty updates at the chamber PWM boundary.
        for zone in chamber.zones:
            pin = zone.mcu_pwm
            pin.set_pwm = lambda when, value, name=pin.name: chamber_pwm.append((name, value))
            zone.temperature_callback(io.now, 24.)
            if chamber_target == 0.:
                zone.set_temp(32.)
        head.get_last_move_time = lambda: io.now

    def sample_chamber():
        for zone, temperature in zip(chamber.zones, chamber_samples):
            zone.stats(io.now)
            zone.temperature_callback(io.now, temperature)

    busy = False
    next_poll = io.now
    load_request = None

    def abort_load():
        nonlocal load_request
        assert b.load_test_context is t.print_start.active_load
        b.load_test_context = None
        load_request = None

    if failure == 'stop_loading':
        b._control_abort = abort_load

    def service_load(gcmd, operation, enter_service=False, **kwargs):
        nonlocal load_request
        assert operation == 'AUTO' and enter_service and not t.sd.is_active()
        assert gcmd.get('INTERACTIVE') == '0'
        tool = int(gcmd.get('TOOL')[-1])
        if rfid_material:
            assert gcmd.get('TEMP') is None
            options, tag = rfid.material_options(gcmd, operation)
            assert gcmd.get('RFID_IDENTITY') == tag.identity()
            params = b.material_service.parameters(options, operation)
            assert params['target'] == (245., 240.)[tool]
        stages.append(('load', tool))
        load_request = io.now + .3
        b.load_test_context = dict(tool=tool, factory=dict(operation=operation,
                                   total_deadline=io.now + 10., selection_commanded=True,
                                   e_steps_by_phase={'L1': 1920}, load_rfid_tag=tag if rfid_material else None))
        return b.load_test_context
    b._factory_start = service_load
    def tick(waketime):
        nonlocal busy, next_poll, load_request, chamber_checks
        io.now = max(io.now, waketime)
        if nozzle_heat_case and t.print_start.nozzle_wait_since is not None:
            assert not gc.get_mutex().test() and not t.sd.is_cmd_from_sd()
            cursor = t.sd.file_position
            assert t.print_start.nozzle_handoffs[cursor][0] != t.bound_tool
            nozzle_waits.append((cursor, len(moves)))
            if nozzle_heat_case == 'stop':
                # Set the worker stop flag as do_pause does, then allow the
                # modeled worker to retire before completing the command.
                t.sd.must_pause_work = True
        if hotend_case in ('idle_bore', 'oem_stop_feed') and t.hotend_maintenance.extrusion is not None:
            wizard = t.hotend_maintenance
            if ((wizard.refit_needed is not None or hotend_case == 'oem_stop_feed')
                    and not wizard.run.stop_e and not gc.get_mutex().test()):
                prefix = '// action:prompt_button Stop extrusion|'
                gc.run_script_from_command(next(row[len(prefix):] for row in reversed(messages) if row.startswith(prefix)))
        if t.print_start.chamber_heating:
            assert chamber_started_at is not None and stats.state == 'printing'
            assert not t.sd.is_active() and not moves and t.sd.file_position == 0
            chamber_checks += 1
            passed = io.now - chamber_started_at
            if failure == 'chamber_timeout':
                io.now = chamber_started_at + CHAMBER_HEAT_TIMEOUT + .5
            if failure == 'chamber_stale':
                chamber_samples[2] = None
            if failure == 'chamber_changed':
                chamber.zones[1].set_temp(0.)
            if passed >= 1.:
                chamber_samples[0] = chamber_target
            if passed >= 7. and failure != 'chamber_timeout':
                assert chamber.zones[0].get_temp(io.now)[0] >= chamber_target-1.
                chamber_samples[1] = chamber_target
            if chamber_checks == 1 and failure == 'chamber_cancel':
                for command in ('G1 X82 F600', 'M191 S40', 'M25'):
                    try:
                        gc.run_script_from_command(command)
                    except printer.command_error as exc:
                        assert 'cancel' in str(exc).lower(), str(exc)
                    else:
                        raise AssertionError('Command entered during chamber preheat: '+command)
                t.print_pause.klipper_pause._handle_cancel_request(None)
            if chamber_checks == 1 and entry == 'oled':
                menu = b.zortrax
                menu._tick(io.now)
                assert menu.view.title == 'Print: heating chamber'
                if failure == 'chamber_stop':
                    pick_panel(menu, gc.run_script_from_command, 'Stop this print')
                    pick_panel(menu, gc.run_script_from_command, 'Yes / Stop')
        if chamber_target is not None:
            sample_chamber()
        refresh()
        if failure == 'stop_loading' and load_request is not None:
            gc.run_script_from_command('INVENTURE_STOP')
        if load_request is not None and io.now >= load_request:
            tool = b.load_test_context['tool']
            factory = b.load_test_context['factory']
            success = failure != 'load_refused'
            factory['result'] = dict(success=success, terminal='L1' if success else 'failed')
            b.load_test_last = dict(phase='done' if success else 'failed', reason='load witness')
            b.load_test_context = None
            if rfid_material and success:
                rfid.confirm_load(tool, factory['load_rfid_tag'])
            load_request = None
        if mon.owned_tool is not None and mon.lease_time is not None and io.now-mon.lease_time >= .1:
            mon._renew(io.now)
        if not busy and io.now >= next_poll and not shutdown:
            next_poll = io.now + .25
            busy = True
            try:
                event = mon.poll(io.now)
                if event:
                    t.jam._start(event)
            finally:
                busy = False
        return io.now
    if source=='CASSETTE' or paused:
        io.connect(mon)
    loop.pause = tick

    def check_fan_speeds():
        if fan_speeds:
            expected = [('PB14', round(speed * 12000000 / 255.)) for speed in fan_speeds]
            assert fan_outputs == expected, (fan_outputs, expected)
            assert printer.lookup_object('fan').get_status(io.now)['speed'] == 0.
            print('PASS F1 native PWM over the SD job and final stop:', failure or paused or entry)

    def drain():
        nonlocal interrupted_at
        if (paused in ('runout_end', 'runout_handoff') and interrupted_at is None and t.first_path
                and t.phase == 'T0 printing' and t.sd.is_cmd_from_sd()):
            boundary = 'PRINT_END\n' if paused == 'runout_end' else '\nT1\n'
            cursor = (t.sd.current_file.buffer.getvalue().index(boundary.encode())
                      + int(paused == 'runout_handoff'))
            if t.sd.file_position == cursor:
                interrupted_at = cursor
                raw['t0_a'] = 0
                t.jam.running = True
                t.jam._tick(io.now)
                assert t.print_pause.pending_filament
        while io.now < pending and not shutdown:
            tick(min(pending, io.now + .05))
    head.wait_moves = drain
    dwell_calls = []

    def dwell(seconds):
        nonlocal pending
        dwell_calls.append(seconds)
        pending = max(pending, io.now) + seconds

    head.dwell = dwell
    if tool_changes:
        expected_changes = iter(tool_changes)
        original_change = t.change

        def check_change(gcmd, tool, mode=0, **kwargs):
            if not t.print_start.started:
                return original_change(gcmd, tool, mode, **kwargs)
            old = t.bound_tool
            saved_origin = tuple(t.origin)
            saved_position = tuple(head.get_position()[:3])
            saved_e = gm.get_status(io.now)['gcode_position'][3]
            i, j, k = len(moves), len(positions), len(dwell_calls)
            original_change(gcmd, tool, mode)
            assert t.bound_tool == tool
            assert abs(gm.get_status(io.now)['gcode_position'][3] - saved_e) < 1e-8
            new_position = [p + b - a for p, a, b in zip(saved_position, saved_origin, t.origin)]
            assert all(abs(a - b) < 1e-8 for a, b in zip(head.get_position(), new_position))
            if old == tool:
                assert len(moves) == i and len(dwell_calls) == k
                return
            expected_tool, expected_mode, retract, refill, finish = next(expected_changes)
            assert (tool, mode) == (expected_tool, expected_mode)
            old_e = [e for selected, pos, _, e in positions[j:] if selected == old]
            new_e = [e for selected, pos, _, e in positions[j:] if selected == tool]
            assert abs(sum(old_e) + retract) < 1e-8 and all(e < 0 for e in old_e)
            supplied = sum(e for e in new_e if e > 0)
            if mode == 2:
                assert refill+50 <= supplied < refill+53, (tool, supplied)
            elif mode == 0:
                assert refill+20 <= supplied < refill+23, (tool, supplied)
            else:
                assert abs(supplied-refill) < 1e-8, (tool, supplied)
            assert abs(sum(e for e in new_e if e < 0) + finish) < 1e-8
            assert dwell_calls[k:] == ([3.] if mode == 1 else [])
            assert all(pos[1] > 100 and pos[2] >= 20 for _, pos, _, _ in positions[j:])
            geometry = t.geometry(tool)
            press = (geometry['switch_x'], geometry['switch_y'])
            assert sum(b[:2] == press for a, b in moves[i:]) == 1

        t.change = check_change
    def heat(heater,temp,wait=False):
        nonlocal chamber_started_at, reheat_tripped
        if heater in chamber.zones:
            if temp > 0.:
                assert temp == chamber_target
                assert stages[-1] == 'home' or stages[-1][0] == 'chamber'
                stages.append(('chamber', heater.mcu_pwm.name))
                chamber_started_at = io.now
            heater.set_temp(temp)
            return
        if temp > 0 and print_file is not None:
            if chamber_target is not None:
                assert [zone.target_temp for zone in chamber.zones] == [chamber_target]*2
                assert not chamber.check_busy(io.now)
            stages.append(('heat', heater.get_name()))
        heater.target_temp = temp
        heater.can_extrude = bool(temp)
        if nozzle_heat_case:
            heater_history.append((heater.get_name(), temp, t.sd.file_position))
        if temp and thermal_case == 'reheat_trip' and thermal.hold is not None and thermal.hold.reheating and not reheat_tripped:
            reheat_tripped = True
            pcb[0] = thermal.profile[1]
    if paused or hotend_case is not None or thermal_case in pcb_cases:
        state = {name: source for name in ('T0', 'T1')}
        mon.source = state.__getitem__
        mon.sources = SimpleNamespace(set=state.__setitem__, error=None)
        for ex in t.tools:
            heater = ex.get_heater()
            heater.set_temp = lambda temp, h=heater: heat(h, temp)

    def nozzle_reading(now, heater):
        wait_since = t.print_start.nozzle_wait_since
        if nozzle_heat_case and t.sd.file_position in t.print_start.nozzle_handoffs:
            if wait_since is None or now - wait_since < .49:
                return heater.target_temp - 10., heater.target_temp
        return heater.target_temp, heater.target_temp

    for ex in t.tools:
        heater = ex.get_heater()
        heater.get_temp = lambda now, h=heater: nozzle_reading(now, h)

    def command_heat(heater, target, wait=False):
        if thermal_case in pcb_cases and heater not in chamber.zones:
            heater.set_temp(target)
        else:
            heat(heater, target, wait)

    printer.lookup_object('heaters').set_temperature = command_heat
    def wait_moves(gcmd):
        drain()
        if gcmd.get_commandline() == 'M400 ; simulated panel change':
            gc.run_script_from_command('REPLAY_OLED_JOB_ACTION')
        if gcmd.get_commandline() == 'M400 ; simulated PCB sample':
            inject_pcb()
    gc.gcode_handlers['M400'] = wait_moves
    def outputs_off(cmd):
        for ex in t.tools:
            heat(ex.heater, 0)
        chamber.off()
    gc.gcode_handlers['TURN_OFF_HEATERS'] = outputs_off
    if thermal_case in pcb_cases or thermal_case == 'cooldown_heaters_off':
        thermal.ready()
    def inject_pcb():
        if thermal_case == 'layer':
            pcb[0] = thermal.profile[1]
        elif thermal_case == 'sensor_lost':
            pcb[0] = None
        else:
            pcb[0] = thermal.profile[0]
            thermal.tick(io.now)
    if paused in ('cassette', 'oled_change') or failure == 'oled_stop':
        def act_on_panel(gcmd):
            menu = b.zortrax
            menu.open('job_info')
            if rfid_material:
                token = menu.view.token
                assert any(row.startswith('T0 ') and row.endswith(' m remaining')
                           for row in menu.view_status()['labels'])
                assert menu.view.token == token
            if paused == 'oled_change':
                buttons = ('Change material',)
            elif failure == 'oled_stop':
                buttons = ('Stop this print', 'Yes / Stop')
            else:
                buttons = ('Pause current print', 'Yes / Start')
            for caption in buttons:
                pick_panel(menu, gc.run_script_from_command, caption)
        gc.register_command('REPLAY_OLED_JOB_ACTION', act_on_panel)
    if paused == 'front_power':
        def request_pause_from_power(gcmd):
            oled = printer.lookup_object('inventure_oled')
            oled.connected = True
            previous = oled.power.sample
            offset = previous[0] if previous is not None else 0
            expected = 'paused_material' if t.print_pause.context is not None else 'pause'
            with patch.object(oled.power, 'hold_time', HOLD_TIME):
                for sequence, mask, delay in ((offset, 0, 0.), (offset + 1, 8, .01), (offset + 2, 0, .31)):
                    tick(io.now + delay)
                    oled._buttons(io.now, mask, sequence)
            assert len(background) == 1
            # At this SD line boundary the fixture owns the G-code mutex.
            # Execute the scheduled panel callback here in the modeled reactor.
            with patch.object(gc, 'get_mutex', nullcontext):
                background.pop()(io.now)
            assert oled.power.last_action == expected
        gc.register_command('REPLAY_FRONT_POWER', request_pause_from_power)
    try:
        if hotend_case is not None and print_file is None:
            background = []
            loop.register_callback = lambda cb, **kw: background.append(cb)
            exercise_hotend(hotend_case, t, raw, io, moves, messages, background)
            assert not shutdown, shutdown
            return
        if print_file is not None:
            with TemporaryDirectory(prefix='inventure-start-replay-') as temp:
                test_file = Path(temp)/filename
                test_file.parent.mkdir(parents=True, exist_ok=True)
                test_file.write_text(print_file)
                t.sd.sdcard_dirname = temp
                gcode_checks = []

                def submit(func, *args, **kwargs):
                    result = func(*args, **kwargs)
                    if func in (prepare_file, prime_route):
                        gcode_checks.append(func)
                    if func is prime_route and failure == 'prime_scan_shutdown':
                        shutdown.append('MCU stopped while scanning the prime lane')
                    return result

                t.sd.executor = SimpleNamespace(submit=submit, wrap_obj=lambda stream: stream)
                if rfid_material:
                    rfid.stock = CartridgeStock(Path(temp)/'stock.json')
                    rfid.executor = t.sd.executor
                    if failure not in ('rfid_missing', 'unconfirmed_stock'):
                        for tool in expected_tools:
                            if tool not in expected_load:
                                rfid.confirm_load(tool, rfid.read_current(tool))
                    if restore_loads:
                        assert rfid._checkpoint()
                        rfid.stock, rfid.loaded = CartridgeStock(rfid.stock.path), [None, None]
                background = []
                loop.register_callback = lambda cb, **kw: background.append(cb)
                if ignore_inlet:
                    b.operator_settings.store = ControlSettings(Path(temp)/'operator.json')
                    gc.run_script_from_command('INVENTURE_IGNORE_MATERIAL_ENDSTOPS ENABLE=1')
                    if source == 'EXTERNAL':
                        for tool in expected_tools:
                            raw['t%d_a' % tool] = 0
                if failure == 'missing_filament':
                    raw['t%d_a' % expected_tools[0]] = 0
                if failure == 'missing_tray':
                    raw['tray'] = 1
                menu = b.zortrax
                run = gc.run_script_from_command

                reconciled = {}
                if stock_interrupted is not None:
                    tag = rfid.loaded[stock_interrupted]
                    rfid.stock.rows[tag.identity()] = Stock(tag.counter.hex(), steps=1920, open=True)
                    rfid.stock.changed()
                    assert rfid._checkpoint()
                    rfid.stock, rfid.loaded = CartridgeStock(rfid.stock.path), [None, None]
                    run('SDCARD_PRINT_FILE FILENAME=' + filename)
                    background.pop()(io.now)
                    stats = t.sd.print_stats
                    assert stats.state == 'error' and sd_closed(t) and not stages and not moves
                    assert stats.error_message.startswith(
                        'T%d cassette stock unavailable (interrupted)' % stock_interrupted)
                    remaining = 11900
                    with gc.get_mutex():
                        run('INVENTURE_RFID_RECONCILE CHANNEL=%d EXPECTED_UID=%s REMAINING_MM=%d '
                            'ACK=CONFIRM_CASSETTE_STOCK' % (stock_interrupted, tag.uid.hex(), remaining))
                    reconciled[stock_interrupted] = (tag.remaining_mm - remaining) * E_STEPS_PER_MM
                    print('PASS dual print blocked by interrupted T%d inventory can be selected again after reconciliation'
                          % stock_interrupted)

                def pick(label):
                    if entry == 'models_macro':
                        prefix = '// action:prompt_button %s|' % label
                        run(next(row[len(prefix):] for row in reversed(messages) if row.startswith(prefix)))
                    else:
                        pick_panel(menu, run, label)

                if entry == 'oled':
                    run('INVENTURE_MAIN_MENU')
                    pick('Models')
                    pick('Browse SD card')
                elif entry == 'models_macro':
                    run('INVENTURE_MODELS')
                if entry != 'fluidd':
                    pick(filename)
                    pick('Start printing')
                    assert menu.view.kind == 'confirm' and not t.sd.current_file and not background
                    assert not stages and not moves
                    if failure == 'cancelled':
                        pick('No / Back')
                        assert menu.view.kind == 'preview' and menu.view.options[menu.view.selected][0] == 'Start printing'
                        assert not t.sd.current_file and not background and not moves
                        pick('Start printing')
                    if failure == 'changed_review':
                        test_file.write_text(print_file.replace('T0_TEMP=210', 'T0_TEMP=211'))

                def start():
                    if fan_before:
                        run('M106 S%d' % fan_before)
                    if entry == 'fluidd':
                        run('SDCARD_PRINT_FILE FILENAME='+filename)
                    else:
                        pick('Yes / Start')

                if rejected:
                    try:
                        start()
                    except printer.command_error as exc:
                        assert rejected in str(exc) and test_file.name in str(exc), str(exc)
                    else:
                        raise AssertionError('Invalid SD file started')
                    assert stats.state == 'error' and rejected in stats.error_message
                    assert not t.sd.is_active() and not background and not moves and not stages
                    if entry != 'fluidd':
                        assert sd_closed(t) and menu.view.title == 'Operation unavailable'
                    print('PASS', entry, 'SD file rejected before movement:', rejected)
                    return
                start()
                assert t.print_start.pending and not t.sd.is_active() and not stages
                if entry != 'fluidd':
                    assert stats.filename == filename and menu.view.title == 'Print: preparing'
                plan = t.print_start.plan
                if failure == 'cancelled':
                    if entry == 'oled':
                        pending = t.sd.current_file
                        try:
                            run('SDCARD_PRINT_FILE FILENAME=other.gcode')
                        except printer.command_error as exc:
                            assert 'already preparing a file' in str(exc)
                        else:
                            raise AssertionError('A second start replaced the pending OLED job')
                        assert pending is t.sd.current_file
                        pick('Stop this print')
                        pick('Yes / Stop')
                    else:
                        run('CANCEL_PRINT')
                    background.pop()(io.now)
                    assert not t.sd.is_active() and not t.print_start.pending and not stages
                    assert stats.state == 'cancelled' and sd_closed(t)
                    print('PASS', entry, 'PRINT_START cancelled before movement')
                    return
                background.pop()(io.now)
                if failure == 'prime_scan_shutdown':
                    assert gcode_checks == [prepare_file, prime_route] and shutdown
                    assert stages == ['home'] and not positions and sd_closed(t)
                    assert stats.state == 'error' and not t.sd.is_active()
                    assert stats.error_message == 'PRINT_START was interrupted'
                    print('PASS SD stays closed when shutdown occurs during the background prime scan')
                    return
                if thermal_case == 'missing_at_start':
                    assert not moves and not stages and not rear and sd_closed(t)
                    assert stats.state == 'error' and 'Head PCB sensor PC4 is stale (#194)' in stats.error_message
                    print('PASS stale PCB prevents PRINT_START before heat or movement')
                    return
                chamber_failure = {
                    'chamber_timeout': 'Both chamber zones did not reach',
                    'chamber_stale': 'Chamber sensor missing, stale, or out of range',
                    'chamber_changed': 'Chamber target changed during PRINT_START',
                }.get(failure)
                if chamber_failure or failure in ('chamber_cancel', 'chamber_stop'):
                    assert not shutdown and not moves and not t.sd.is_active() and sd_closed(t)
                    assert not t.print_start.pending and all(zone.target_temp == 0. for zone in chamber.zones)
                    assert not any(ex.heater.target_temp for ex in t.tools)
                    if chamber_failure:
                        assert stats.state == 'error' and chamber_failure in stats.error_message
                    else:
                        assert stats.state == 'cancelled'
                    print('PASS chamber preheat leaves both zones off before first motion in the file:', failure)
                    return
                if failure == 'stop_loading':
                    assert not t.sd.is_active() and not t.print_start.pending and sd_closed(t)
                    assert not b.load_test_context and not t.print_start.active_load
                    assert stats.state == 'cancelled' and stages == [('load', expected_load[0])]
                    assert all(ex.heater.target_temp == 0 for ex in t.tools)
                    print('PASS INVENTURE_STOP cancels the owned cassette loader before Home')
                    return
                if stock_short is not None or failure in ('missing_filament', 'load_refused', 'rfid_missing',
                                                          'missing_tray', 'unconfirmed_stock',
                                                          'cassette_changed_during_load'):
                    assert not t.sd.is_active() and stats.state == 'error' and not positions and not shutdown
                    expected = [('load', tool) for tool in expected_load] if failure in (
                        'load_refused', 'cassette_changed_during_load') else []
                    if failure == 'load_refused':
                        expected = expected[:1]
                    assert stages == expected
                    message = ('T%d cassette needs' % stock_short if stock_short is not None else {
                        'load_refused': 'T{tool} cassette load failed: load witness',
                        'missing_filament': 'Insert filament into T{tool}',
                        'rfid_missing': 'T{tool} cassette RFID: no tag',
                        'missing_tray': 'Seat the platform tray and waste bin',
                        'unconfirmed_stock': 'T{tool} cassette is not confirmed loaded',
                        'cassette_changed_during_load': 'T{tool} cassette changed while filament is still loaded',
                    }[failure].format(tool=expected_tools[0]))
                    assert stats.error_message.startswith(message), stats.error_message
                    if entry != 'fluidd':
                        menu._tick(io.now)
                        assert menu.view.data['reason'] == stats.error_message
                    print('PASS', entry, 'PRINT_START refuses', failure or 'short T%d stock' % stock_short)
                    return
                before_print = [('load', tool) for tool in expected_load] + ['home']
                if chamber_target:
                    before_print += [('chamber', zone.mcu_pwm.name) for zone in chamber.zones]
                    assert chamber_checks >= 14 and not moves
                    assert {name for name, value in chamber_pwm if value > 0} == {'HEATER_PC9', 'HEATER_PC8'}, chamber_pwm
                    assert chamber.get_status(io.now)['zone_targets'] == [chamber_target]*2
                    assert not chamber.check_busy(io.now)
                assert stages == before_print and t.sd.is_active()
                assert gcode_checks[-2:] == [prepare_file, prime_route]
                if failure == 'cancel_open_door':
                    b._door_policy_query = lambda: dict(enabled=True, front_door_closed=False,
                                                       lid_closed=True, reject=None)
                elif failure == 'finish_open_door':
                    b._door_policy_query = lambda: dict(enabled=t.phase == 'finishing',
                        front_door_closed=False, lid_closed=True, reject=None)
                handoffs = dict(t.print_start.nozzle_handoffs) if nozzle_heat_case else {}
                sd_failure = failure in ('sd_dispatch_error', 'sd_read_error', 'sd_initial_seek_error',
                                         'sd_cursor_seek_error')
                if sd_failure:
                    sd = t.sd
                    job = sd.current_file
                    before_line = sd.before_r30_line
                    original_seek, original_read = job.seek, job.read
                    calls = [0]
                    def broken_seek(*args):
                        calls[0] += 1
                        if failure == 'sd_initial_seek_error' or calls[0] > 1:
                            raise OSError('Injected SD seek failure')
                        return original_seek(*args)
                    def broken_read(size):
                        calls[0] += 1
                        if calls[0] > 1:
                            raise OSError('Injected SD read failure')
                        prefix = job.buffer.getvalue().decode('utf-8').index(';REPLAY_SD_FAILURE')
                        return original_read(prefix)
                    def broken_dispatch(line):
                        if line == ';REPLAY_SD_FAILURE':
                            if failure == 'sd_dispatch_error':
                                raise RuntimeError('Injected unexpected SD dispatch failure')
                            if failure == 'sd_cursor_seek_error':
                                sd.next_file_position = sd.file_position
                        return before_line(line)
                    if failure in ('sd_initial_seek_error', 'sd_cursor_seek_error'):
                        job.seek = broken_seek
                    elif failure == 'sd_read_error':
                        job.read = broken_read
                    sd.before_r30_line = broken_dispatch
                t.sd.work_handler(io.now)
                if sd_failure:
                    observed = dict(failure=failure, state=stats.state, shutdown=shutdown,
                                    targets=[ex.heater.target_temp for ex in t.tools],
                                    fan=printer.lookup_object('fan').get_status(io.now)['speed'])
                    assert not shutdown and stats.state == 'error', observed
                    assert 'Injected' in stats.error_message, stats.error_message
                    assert not t.sd.is_active() and not t.sd.cmd_from_sd
                    assert all(ex.heater.target_temp == 0. for ex in t.tools)
                    assert printer.lookup_object('fan').get_status(io.now)['speed'] == 0.
                    try:
                        run('M24')
                    except printer.command_error as exc:
                        assert 'Select the file again' in str(exc), exc
                    else:
                        raise AssertionError('M24 restarted a failed SD selection')
                    if rfid_material:
                        assert rfid.segment is None
                        assert all(not record.open for record in rfid.stock.rows.values())
                    run('CANCEL_PRINT')
                    assert stats.state == 'cancelled' and sd_closed(t)
                    assert not t.print_pause.context and t.shared.motion_queue is None
                    assert t.gm.move_transform is None and t.mesh.applied is None
                    assert t.bound_tool is t.reference is t.file is None
                    t.sd.before_r30_line = before_line
                    next_file = test_file.with_name('after-sd-error.gcode')
                    next_file.write_text(print_file.replace(';REPLAY_SD_FAILURE\n', ''))
                    run('SDCARD_PRINT_FILE FILENAME=after-sd-error.gcode')
                    assert t.print_start.pending
                    background.pop()(io.now)
                    t.sd.work_handler(io.now)
                    assert stats.state == 'complete' and sd_closed(t) and not shutdown
                    print('PASS SD failure switches heaters and fan off, reports error, cancels and prints again:', failure)
                    return
                if nozzle_heat_case:
                    assert nozzle_waits
                    for cursor in {pos for pos, _ in nozzle_waits}:
                        assert len({count for pos, count in nozzle_waits if pos == cursor}) == 1
                    if nozzle_heat_case == 'stop':
                        assert t.sd.file_position == nozzle_waits[0][0] and not shutdown
                        run('INVENTURE_STOP')
                        assert stats.state == 'cancelled' and sd_closed(t) and not t.print_start.nozzle_handoffs
                        assert all(ex.heater.target_temp == 0. for ex in t.tools)
                        print('PASS Stop at the Dual preheat boundary leaves the next tool unselected and switches heaters off')
                        return
                    assert stats.state == 'complete' and not shutdown and len(set(pos for pos, _ in nozzle_waits)) == 2
                    names = [ex.heater.get_name() for ex in t.tools]
                    for tool, target, standby in ((0, 210, 185), (1, 220, 163)):
                        settings = [(temp, pos) for name, temp, pos in heater_history if name == names[tool]]
                        lower = next(i for i, (temp, _) in enumerate(settings) if temp == standby)
                        preheat = next(pos for temp, pos in settings[lower+1:] if temp == target)
                        switch = next(pos for pos, handoff in handoffs.items() if handoff[0] == tool)
                        assert settings[lower][1] < preheat < switch, settings
                    print('PASS Dual changes issue standby and preheat on both tools and wait at the same SD line')
                if failure == 'print_fan_error':
                    assert not shutdown and stats.state == 'error', (stats.state, shutdown)
                    assert not rear and thermal.cooldown is None
                    check_fan_speeds()
                    return
                if failure == 'chamber_file_error':
                    sample_chamber()
                    assert not shutdown and stats.state == 'error' and 'Invalid speed' in stats.error_message
                    assert all(zone.target_temp == zone.last_pwm_value == 0. for zone in chamber.zones)
                    assert not rear and thermal.cooldown is None
                    print('PASS print-file error stops both chamber PWM outputs')
                    return
                if failure in ('cancel_running', 'oled_stop', 'stop_running', 'no_cancel_park', 'cancel_open_door'):
                    assert not shutdown and stats.state == 'cancelled' and sd_closed(t), (
                        failure, stats.state, shutdown, messages[-24:])
                    assert not t.print_pause.context and not t.sd.is_active()
                    assert (t.mesh is None or t.mesh.applied is None) and gm.move_transform is None
                    assert all(ex.heater.target_temp == 0 for ex in t.tools)
                    assert not rear and thermal.cooldown is None
                    check_fan_speeds()
                    if rfid_material:
                        assert rfid.segment is None
                        record = rfid.stock.rows[rfid.loaded[expected_tools[0]].identity()]
                        assert not record.open and not record.interrupted and record.steps > 0
                    blocker = {'no_cancel_park': 'Insufficient Z clearance',
                               'cancel_open_door': 'Close the front door'}.get(failure)
                    if blocker:
                        assert any('Park skipped or stopped: '+blocker in message for message in messages)
                        assert not any('Parked over the waste bin' in message for message in messages)
                        assert moves[-1][1][:3] == (80., 56., 138. if failure == 'no_cancel_park' else .35)
                    else:
                        assert any('Parked over the waste bin' in message for message in messages)
                        assert head.get_position()[2] == 20.
                    print('PASS cancel/stop retires the file, both heaters, E, offsets and cassette AUTO:', failure)
                    if failure == 'cancel_running':
                        next_file = test_file.with_name('after-cancel.gcode')
                        next_file.write_text(print_file.replace('CANCEL_PRINT\n', ''))
                        gc.run_script_from_command('SDCARD_PRINT_FILE FILENAME=after-cancel.gcode')
                        assert t.print_start.pending
                        background.pop()(io.now)
                        t.sd.work_handler(io.now)
                        assert stats.state == 'complete' and sd_closed(t) and not shutdown
                        assert stages.count('home') == 2, stages
                        print('PASS a new file homes and prints in the same session after Cancel')
                    return
                if failure == 'printing_monitor':
                    assert len(shutdown) == 1 and 'T1 MONITOR_ERROR' in shutdown[0], shutdown
                    assert not t.print_pause.context and not t.print_pause.pending_filament
                    print('PASS stale MCU input during deposition stops the job without recovery motion')
                    return
                if failure == 'tool_change_door':
                    assert len(shutdown) == 1 and 'Close the front door and top cover' in shutdown[0]
                    assert moves[-1][1][:3] == (80., 56., .35)
                    print('PASS a P1 change refuses an open door before Z, E or selector moves')
                    return
                print_heaters = {x[1] for x in stages[len(before_print):]}
                if thermal_case in pcb_cases:
                    from replay_pause import exercise_pcb
                    if rfid_material:
                        assert thermal.material_ids[1] == 13 and thermal.profile == (100, 90, 80, 70)
                    exercise_pcb(thermal_case, t, raw, io, messages, background, pcb, rear)
                    if thermal_case == 'cancel':
                        assert not shutdown and sd_closed(t)
                        print('PASS PCB cooldown cancel switches off the rear fan and does not resume')
                        return
                    t.sd.work_handler(io.now)
                if paused:
                    from replay_pause import exercise, exercise_cassette_inlet
                    if runout or jam:
                        assert not shutdown and t.sd.file_position == interrupted_at
                    assert t.print_pause.context is not None, (paused, stats.state, shutdown, messages[-8:])
                    if fan_speeds:
                        assert printer.lookup_object('fan').get_status(io.now)['speed'] == fan_speeds[0] / 255.
                    if inlet_case is not None:
                        exercise_cassette_inlet(inlet_case, t, io, messages, background)
                    elif hotend_case is not None:
                        exercise_hotend(hotend_case, t, raw, io, moves, messages, background)
                        if hotend_case == 'paused_replace' or hotend_case.startswith('oem_paused_'):
                            assert not shutdown and sd_closed(t)
                            return
                    else:
                        exercise(paused, t, raw, io, moves, messages, background, rfid_material)
                    if ((inlet_case is not None and inlet_case != 'ok')
                            or paused in ('cancel', 'runout_cancel', 'stop_parked')):
                        assert stats.state == 'cancelled' and sd_closed(t) and not shutdown
                        assert t.mesh is None or t.mesh.applied is None and gm.move_transform is None
                        return
                    t.sd.work_handler(io.now)
                assert not shutdown and stats.state == 'complete'
                if expected_layers is not None:
                    assert stats.get_status(io.now)['info'] == dict(
                        total_layer=expected_layers, current_layer=expected_layers)
                if failure == 'finish_open_door':
                    assert moves[-1][1][:3] == (80., 56., .35)
                    assert any('Park skipped or stopped: Close the front door' in m for m in messages)
                    assert not any('Platform at Z max' in m for m in messages)
                else:
                    z_max = limits[2][1]
                    assert head.get_position()[2] == z_max
                    assert any('Platform at Z max %.3f mm' % z_max in m for m in messages)
                    if failure == 'finish_near_limit':
                        assert moves[-1][0][:3] == (80., 56., 138.)
                        assert moves[-1][1][:3] == (80., 56., z_max)
                        assert any('Park skipped or stopped: Insufficient Z clearance' in m for m in messages)
                assert thermal.cooldown is not None and rear[-1:] == [1.]
                if menu.view is not None and menu.view.kind == 'job':
                    assert menu.view.title == 'Cooling chamber'
                if chamber_target:
                    ramp = thermal.cooldown
                    assert ramp.targets == tuple(min(chamber_target, sample) for sample in chamber_samples[:2])
                    io.now = ramp.started + thermal.duration / 2.
                    thermal.tick_end(io.now)
                    assert tuple(zone.target_temp for zone in chamber.zones) == tuple(int(v / 2.) for v in ramp.targets)
                if thermal_case == 'cooldown_oled_stop':
                    pick_panel(menu, run, 'Cancel cooling')
                    assert thermal.last_cooldown == 'operator_cancel'
                elif thermal_case == 'cooldown_heaters_off':
                    run('TURN_OFF_HEATERS')
                    assert thermal.last_cooldown == 'heaters_off'
                elif thermal_case == 'cooldown_bad_chamber_sensor':
                    chamber_samples[2] = None
                    thermal.tick_end(io.now)
                    assert thermal.last_cooldown == 'chamber_sensor_unavailable'
                if thermal_case in ('cooldown_oled_stop', 'cooldown_heaters_off', 'cooldown_bad_chamber_sensor'):
                    assert all(zone.target_temp == 0. for zone in chamber.zones) and not thermal.cooldown
                    assert rear == [1., 0.] and not shutdown and sd_closed(t)
                    print('PASS no heat or F4 restart after ending the chamber ramp:', thermal_case)
                    return
                io.now = thermal.cooldown.started + thermal.duration
                thermal.tick_end(io.now)
                assert thermal.last_cooldown == 'completed' and not thermal.cooldown and rear[-2:] == [1., 0.]
                if chamber_target is not None:
                    sample_chamber()
                    assert all(zone.target_temp == zone.last_pwm_value == 0. for zone in chamber.zones)
                    print('PASS chamber target %g, both zone gates and shutdown, tools %s via %s' %
                          (chamber_target, expected_tools, entry))
                check_fan_speeds()
                if rfid_material:
                    assert rfid.segment is None
                    for tool in expected_tools:
                        tag = rfid.loaded[tool]
                        record = rfid.stock.rows[tag.identity()]
                        assert not record.open and not record.interrupted and record.steps > 0, record
                        assert record.remaining < tag.remaining_mm
                        if not paused:
                            expected = io.rows[tool]['forward'] - io.rows[tool]['reverse']
                            expected += reconciled.get(tool, 0) + (1920 if tool in expected_load else 0)
                            assert record.steps - record.retracted == expected, (tool, record, expected)
                if tool_changes:
                    assert next(expected_changes, None) is None
                    print('PASS Orca T0/T1 P1/P2, duplicate selection, mixed cycles, E, offsets and cassette stock')
                if entry != 'fluidd' and not paused:
                    menu._tick(io.now)
                    assert menu.view.title == 'Print: complete'
                assert t.bound_tool is None and t.shared.motion_queue is None and kin.limits == limits
                assert all(not ex.heater.can_extrude for ex in t.tools)
                assert print_heaters == {t.tools[i].heater.get_name() for i in expected_tools}
                emitted = {tool for tool, pos, _, e in positions if pos[1] < 100 and e > 0}
                assert emitted == set(expected_tools)
                assert t.first_path == emitted
                first = plan.first
                order = [tool for tool in expected_tools if tool != first] + [first]
                prime_runs = [(tool, list(run)) for tool, run in groupby(primes, key=lambda row: row[1])]
                assert [tool for tool, run in prime_runs] == (order if prime_lane is not None else [])
                if prime_timing:
                    assert timer_samples == set(expected_tools)
                    for key, value in (('inputs_received', io.now - .751), ('inputs_received', io.now + .001),
                                       ('status_received', io.now - .751), ('connected', False),
                                       ('status', {'fault': 1})):
                        refresh()
                        with patch.object(b, key, value):
                            try:
                                mon.inlet_present('T0')
                            except ValueError as exc:
                                assert 'input_age=' in str(exc)
                            else:
                                raise AssertionError('Filament monitor accepted %s=%s' % (key, value))
                for tool, run in prime_runs:
                    a, b = moves[run[0][0]][0], moves[run[-1][0]][1]
                    dx, dy, dz = t.offsets[tool]
                    assert abs(a[0] - dx - prime_lane[0]) < 1e-7
                    assert abs(b[0] - dx - prime_lane[1]) < 1e-7
                    assert abs(a[1] - dy - PRIME_Y[tool]) < 1e-7 and a[1] == b[1]
                    report = '// PRINT_START | T%d prime line X%g to %g at Y%g' % (
                        tool, a[0] - dx, b[0] - dx, a[1] - dy)
                    assert report in messages, report
                    for point in (a, b):
                        adjust = (expected_mesh.calc_z(point[0]-dx, point[1]-dy)
                                  if expected_mesh is not None and 'MESH=NONE' not in print_file else 0.)
                        assert abs(point[2] - dz - adjust - .30) < 1e-7, (point, tool)
                    assert 0. < b[3]-a[3] < 5.
                if expected_mesh is not None:
                    correction = 'MESH=NONE' not in print_file
                    paths = [(tool, pos) for tool, pos, _, delta in positions if pos[1] < 100 and delta > 0]
                    expected_t1 = (-11.05, .8, 1.635287) if oem else (-10.95, .451562, 1.635287)
                    assert t.offsets[1] == expected_t1 and t.offset_snapshot['revision'] == 3
                    for tool, pos in paths:
                        dx, dy, dz = expected_t1 if tool else (0., 0., 0.)
                        adjust = expected_mesh.calc_z(pos[0] - dx, pos[1] - dy) if correction else 0.
                        assert abs(pos[2] - (.35 + dz + adjust)) < .000001, (tool, pos, adjust)
                    assert gm.move_transform is None and t.mesh.applied is None
                    assert ('// PRINT_START | Ready T%d | Mesh %s' %
                            (first, DEFAULT if correction else 'NONE')) in messages
                    print('PASS native print mesh %s through T%s' % (DEFAULT if correction else 'NONE',
                                                                    '/T'.join(map(str, expected_tools))))
                if filename.startswith('R30/'):
                    prime_indices = {index for index, tool in primes}
                    paths = [(b[:3], round(b[3]-a[3], 5)) for index, (a, b) in enumerate(moves)
                             if index not in prime_indices and b[1] < 100 and b[3] > a[3] and b[:2] != a[:2]]
                    assert len(paths) == 3586 and len({xyz[2] for xyz, e in paths}) == 100
                    assert all(inverted == (tool == 0) for tool, pos, inverted, e in positions)
                    return paths
                print('PASS PRINT_START %s file, selected tools %s, full cassette load %s' %
                      (entry, expected_tools, expected_load), 'with RFID' if rfid_material else '',
                      'with both external inlet checks bypassed' if ignore_inlet else '')
            return
        gc.run_script_from_command('INVENTURE_MODEL_PREPARE')
        t.sd.current_file = SimpleNamespace(name=str(job))
        t.sd.work_timer, t.sd.cmd_from_sd = True, True
        stats.state = 'printing'
        for line in job.read_text().splitlines():
            if failure == 'missing_home' and line=='INVENTURE_MODEL_BIN':
                t.home.last_result = None
            if source == 'CASSETTE' and not failure and line == 'INVENTURE_MODEL_FINISH':
                # Cancel the old channel with a read outstanding. A normal
                # ownership handoff must not abort the file or latch a fault.
                query = mon.commands['query']
                mon.commands['query'] = SimpleNamespace(send=lambda _: mon.stop_recovery())
                assert mon.poll(loop.monotonic()) is None and not mon.latched and mon.owned_tool is None
                mon.commands['query'] = query
            gc.run_script_from_command(line)
        assert failure is None
        assert not shutdown and t.bound_tool is None and t.shared.motion_queue is None
        assert kin.limits == limits
        deposited = [(tool,pos) for tool,pos,direction,e in positions if pos[1] < 100]
        assert [tool for j,(tool,pos) in enumerate(deposited) if j==0 or deposited[j-1][0]!=tool] == [0,1,0]
        assert len(deposited)==72 and all(direction==(tool==0) for tool,pos,direction,e in positions)
        assert all(round(pos[2]-(1.635287 if tool else 0),3) in (.2,.4,.6,.8,1.,1.2) for tool,pos in deposited)
        assert all(not ex.heater.can_extrude for ex in t.tools)
        print(source, 'PASS 6 layers, 72 depositing moves, T0/T1/T0, direction, heights, heaters off')
        if source == 'CASSETTE':
            assert io.dropped and not mon.latched
            reports = t.feed_status()['tools']
            for report in reports.values():
                assert report['seen_auto'] and report['demand_seen'] and report['starts'] > 0
                assert report['pulses'] == 3 * report['starts']
                assert report['forward'] >= 19693 and not report['fault']
            print('PASS real JamMonitor with a lost query during T0 wipe and modeled AUTO top-up on both cassettes')
    except printer.command_error as error:
        if failure=='press':
            assert shutdown and t.bound_tool is None and t.shared.motion_queue is None and kin.limits==limits
            assert 'Injected failure during T1 press' in shutdown[0], shutdown
        elif failure=='supply':
            assert raw['t1_a'] == 0 and shutdown and 'Filament monitor T1 RUNOUT' in shutdown[0], shutdown
        elif failure=='missing_home':
            assert not positions and not any(ex.heater.can_extrude for ex in t.tools)
            assert 'Run INVENTURE_MODEL_PREPARE' in str(error), str(error)
        elif failure=='lost_reports':
            assert io.dropped and len(shutdown)==1
            assert 'T0 purge and wipe: Filament monitor T0 MONITOR_ERROR' in shutdown[0]
            assert 'after 3 queries in 400 ms' in shutdown[0]
            assert all(pos[1] > 100 for _,pos,_,_ in positions)
        elif failure=='cassette_fault':
            assert len(shutdown) == 1 and 'Filament monitor T0 CASSETTE_JAM' in shutdown[0]
            assert t.feed_status()['tools']['T0']['fault'] == 3
            assert all(pos[1] > 100 for _,pos,_,_ in positions)
        else:
            raise
        print('PASS injected',failure)
    finally:
        printer.lookup_object('aio_executor')._handle_disconnect()
        loop.finalize()


for prefix, direct in (('M83\nG1 E-1 F2100\nG1 Z.7', True),
                       ('G90\nG1 Z3', True), ('G91\nG1 Z.7', False),
                       ('PAUSE\nG1 Z.7', False), ('T1\nG1 Z.7', False),
                       ('G1 X40 Z.7', False), ('G1 E.2\nG1 Z.7', False),
                       ('M114\nG1 Z.7', False), ('G1 Z12', False)):
    assert starts_with_low_z(prefix.splitlines(), 0, 0) is direct, prefix

replay(source='CASSETTE')
replay('lost_reports', source='CASSETTE')
replay('cassette_fault', source='CASSETTE')
for fault in (None,'press','missing_home','supply'):
    replay(fault)

first_layer = Path(__file__).with_name('Inventure_R30_Pierwsza_Warstwa_T0.gcode').read_text()
replay(print_file=first_layer, expected_tools=(0,), filename='Part.GCODE')
for sd_failure in ('sd_dispatch_error', 'sd_read_error', 'sd_initial_seek_error', 'sd_cursor_seek_error'):
    replay(sd_failure, print_file=first_layer.replace('PRINT_END', 'M106 S128\n;REPLAY_SD_FAILURE\nPRINT_END'),
           expected_tools=(0,), fan_speeds=(128, 0))
    t1_sd_error = first_layer.replace('TOOL=0 T0_TEMP', 'TOOL=1 T1_TEMP').replace(
        'PRINT_END', 'M106 S128\n;REPLAY_SD_FAILURE\nPRINT_END')
    replay(sd_failure, print_file=t1_sd_error, expected_tools=(1,), source='CASSETTE',
           rfid_material=True, fan_speeds=(128, 0), mesh_heights=[181, -121, 0, 281, 85])
replay('missing_filament', print_file=first_layer, expected_tools=(0,))
replay('cancelled', print_file=first_layer, expected_tools=(0,))
for hotend_case in ('idle_bore', 'idle_replace', 'cancel_refit', 'door_interlock', 'open_front', 'lid_open'):
    replay(source='CASSETTE' if hotend_case == 'idle_replace' else 'EXTERNAL', hotend_case=hotend_case)
for hotend_case in ('oem_t0_fluidd', 'oem_t1_oled', 'oem_stop_feed', 'oem_cancel_before_remove',
                    'oem_cancel_not_removed', 'oem_cancel_removed', 'oem_reference_lost', 'oem_motor_off',
                    'oem_z_failure', 'oem_no_clearance', 'oem_bottom_outside', 'oem_already_bottom', 'oem_stale_choice'):
    replay(source='CASSETTE' if hotend_case == 'oem_t1_oled' else 'EXTERNAL', hotend_case=hotend_case)
for hotend_case in ('paused_clean', 'paused_replace'):
    replay(print_file=first_layer.replace('PRINT_END', 'PAUSE\nG1 X82 E.2 F600\nPRINT_END'),
           expected_tools=(0,), paused='hotend', hotend_case=hotend_case)
for print_tool in (0, 1):
    hotend_case = 'oem_paused_t%d_to_t%d' % (print_tool, 1-print_tool)
    single = first_layer.replace('TOOL=0 T0_TEMP', 'TOOL=%d T%d_TEMP' % (print_tool, print_tool))
    replay(print_file=single.replace('PRINT_END', 'PAUSE\nG1 X82 E.2 F600\nPRINT_END'),
           expected_tools=(print_tool,), paused='hotend', hotend_case=hotend_case)
dual_external = Path(__file__).with_name('Inventure_R30_PLA_Dual_PrintStart.gcode').read_text()
replay(print_file=dual_external, expected_tools=(0, 1))
test_pass = ('G90\nM83\nG1 Z5 F240\nG1 X56 Y56 F1200\nG1 Z0.35 F180\n'
             'G92 E0\nG1 X80 E1.57 F600\nG1 E-0.8 F1200\nG1 E0.8 F1200\n')
fan_start = 'PRINT_START TOOL=0 T0_TEMP=210\n'
# Actual compensated carriage Z at the layer-75 pause of dual job 00002E.
for height, scenario in (('15.800983637261014', 'plain'), ('134.350001', 'low_clearance')):
    replay(print_file=fan_start + test_pass.replace('Z0.35', 'Z' + height)
           + 'PAUSE\nG1 Y57 E0.05 F600\nM400\nPRINT_END\n', expected_tools=(0,), paused=scenario)
replay(print_file=fan_start+'M106 P0 S64\nM106 P2 S255\n'+test_pass
       +'M106 S192\nM107 P3\nM107\nM106 S128\nPRINT_END\n', expected_tools=(0,), entry='oled',
       fan_before=255, fan_speeds=(255, 0, 64, 192, 0, 128, 0))
replay(print_file=fan_start+'M106 S32\n'+test_pass+'PAUSE\nG1 Y60 E.2 F600\nPRINT_END\n',
       expected_tools=(0,), paused='plain', fan_speeds=(32, 0))
replay('cancel_running', print_file=fan_start+'M106 S128\n'+test_pass+'CANCEL_PRINT\nPRINT_END\n',
       expected_tools=(0,), fan_speeds=(128, 0))
replay('print_fan_error', print_file=fan_start+'M106 S128\nG1 F0\nPRINT_END\n',
       expected_tools=(0,), fan_speeds=(128, 0))
replay(print_file='T1\nM104 T1 S201\nM107\nPRINT_START TOOL=1 T1_TEMP=210\n'+test_pass+'PRINT_END\n',
       expected_tools=(1,))
replay(print_file=dual_external.replace('PRINT_END', 'PAUSE\nG1 X82 E.2 F600\nPRINT_END'),
       expected_tools=(0, 1), paused='plain', ignore_inlet=True)
replay('missing_filament', source='CASSETTE', print_file=first_layer, expected_tools=(0,),
       rfid_material=True, ignore_inlet=True)
jam_report = dict(a=0, b=1, fault=3, forward=100, reverse=0, budget=0)
assert classify('CASSETTE', jam_report, 0, ignore_inlet=True) == 'CASSETTE_JAM'
assert classify('CASSETTE', dict(jam_report, fault=0, budget=-1), 0, ignore_inlet=True) == 'EXTRUDER_JAM'
assert classify('CASSETTE', dict(jam_report, fault=5), 0, ignore_inlet=True) == 'MONITOR_ERROR'
print('PASS ignoring presence preserves cassette admission, hardware jam, exhausted feed and transport faults')


def replay_cassette_motion(tool):
    sd = SimpleNamespace(current_file=object())
    objects = {'virtual_sdcard': sd}
    printer = SimpleNamespace(lookup_object=objects.get, register_event_handler=lambda *_: None)
    loop = SimpleNamespace(register_timer=lambda callback: callback)
    monitor = JamMonitor(SimpleNamespace(printer=printer, reactor=loop))
    # Reconstruct the reported T0 trip at -92 steps with 132 edges after Home
    # and no new feeder starts. The intervening pulse times are modeled.
    initial = 374041 - 100 * E_STEPS_PER_MM - 92
    end = 374041 - initial
    wire = dict(a=1, b=0, running=0, mode=0, fault=0, starts=13, pulses=410,
                forward=initial, reverse=100746, budget=20160)
    monitor._print_sample(tool, wire, before_auto=True)

    def report(**changes):
        wire.update(changes)
        row, previous = monitor._print_sample(tool, wire)
        reason = classify('CASSETTE', row, previous['forward'], previous_reverse=previous['reverse'])
        return row, reason

    for advance in (*range(E_STEPS_PER_MM, end, E_STEPS_PER_MM), end):
        row, reason = report(mode=1, forward=initial + advance, pulses=410 + 132 * advance // end)
        assert reason is None
    assert row['budget'] == -92 and row['filament_motion'] and row['starts'] == 13
    assert classify('CASSETTE', dict(row, fault=3), row['forward']) == 'CASSETTE_JAM'
    assert classify('CASSETTE', dict(row, a=0), row['forward']) == 'MATERIAL_MISSING'
    assert classify('CASSETTE', dict(row, fault=4), row['forward']) == 'MONITOR_ERROR'

    # A pause, retract, and return can turn P without advancing new material.
    # Their edges must not renew the travel allowed without transport evidence.
    forward = wire['forward'] + E_STEPS_PER_MM
    row, reason = report(forward=forward)
    assert reason is None and row['unverified_e_steps'] == E_STEPS_PER_MM
    report(mode=0, reverse=wire['reverse'] + E_STEPS_PER_MM, pulses=543)
    row, _ = monitor._print_sample(tool, wire, before_auto=True)
    assert row['filament_motion']
    report(mode=1)
    row, reason = report(forward=forward + E_STEPS_PER_MM, pulses=544)
    assert reason is None and row['unverified_e_steps'] == E_STEPS_PER_MM
    row, reason = report(forward=forward + 2 * E_STEPS_PER_MM)
    assert reason is None and row['unverified_e_steps'] == 2 * E_STEPS_PER_MM
    row, reason = report(forward=forward + 3 * E_STEPS_PER_MM)
    assert reason == 'EXTRUDER_JAM' and row['unverified_e_steps'] == 3 * E_STEPS_PER_MM

    # A new print or portion must acquire its own P evidence.
    row, _ = report(starts=14)
    assert row['budget'] == 20160 and not row.get('filament_motion')
    sd.current_file = object()
    row, _ = monitor._print_sample(tool, wire, before_auto=True)
    assert row['budget'] == 100 * E_STEPS_PER_MM and not row.get('filament_motion')


def verify_print_counter_lock():
    with TemporaryDirectory() as directory:
        path = Path(directory)/'info.json'
        store = InfoStore(path)
        def advance(doc):
            doc['counters']['print_seconds'] += 15
        store.update(advance)
        flock = fcntl.flock
        def lock_existing(fd, mode):
            flags = fcntl.fcntl(fd, fcntl.F_GETFL)
            assert flags & os.O_ACCMODE == os.O_RDONLY and flags & os.O_NONBLOCK
            assert mode == fcntl.LOCK_EX
            return flock(fd, mode)
        with patch.object(fcntl, 'flock', side_effect=lock_existing) as locked:
            store.update(advance)
        locked.assert_called_once()
        assert InfoStore(path).snapshot()['counters']['print_seconds'] == 30
        assert store._read(store.path) == store._read(store.checkpoint)
        lock_path = Path(str(path) + '.lock')
        lock_path.unlink()
        os.mkfifo(lock_path)
        try:
            store.update(advance)
        except ValueError as exc:
            assert 'regular file' in str(exc)
        else:
            raise AssertionError('Accepted a non-regular counter lock')


verify_print_counter_lock()
print('PASS durable print counter, quiet exclusive lock and non-regular lock refusal')

for tool in ('T0', 'T1'):
    replay_cassette_motion(tool)
print('PASS both cassette tools use P for continued extrusion with no top-up and pause on loss of motion')

dual = ('PRINT_START TOOL=1 T0_TEMP=215 T1_TEMP=210 LOAD=1\n'+test_pass+'T0\n'
        +test_pass+'PRINT_END\n')
thermal_line = ('G90\nM83\nG1 Z5 F240\nG1 X50 Y50 F1200\nG1 Z0.35 F180\n'
                'G1 X70 E.08 F120\nG1 X90 E.08 F120\nG1 X100 E.08 F120\nG1 Y60 E.08 F120\n')
dual_heat = ('PRINT_START TOOL=0 T0_TEMP=210 T1_TEMP=220 T0_STANDBY=185 T1_STANDBY=163 PRIME=0\n'
             '; tor oczekujący\n'+thermal_line+'T1\n'+thermal_line+'T0\n'+test_pass+'PRINT_END\n')
replay(print_file=dual_heat, expected_tools=(0, 1), prime_lane=None, nozzle_heat_case='ready', entry='oled')
replay(print_file=dual_heat, expected_tools=(0, 1), prime_lane=None, nozzle_heat_case='stop')
replay(print_file=dual_heat.replace('T1\n', 'T1 P1\n').replace('T0\n', 'T0 P2\n'),
       expected_tools=(0, 1), prime_lane=None, nozzle_heat_case='ready')

switch_gcode = ('PRINT_START TOOL=0 T0_TEMP=210 T1_TEMP=220\nM106 S128\nT0 P1\n'+test_pass
                +'T1 P1\nT1 P2\n'+test_pass+'T0 P2\n'+test_pass+'T1 P2\n'+test_pass
                +'T0 P1\n'+test_pass+'T1\n'+test_pass+'PRINT_END\n')
switch_amounts = ((1, 1, 20., 4.04, 2.), (0, 2, 25., 13., 1.5),
                  (1, 2, 25., 21., 4.), (0, 1, 20., 27., 1.), (1, 0, 0., 20., 0.))
replay(print_file=numbered_file(switch_gcode), expected_tools=(0, 1), source='CASSETTE', rfid_material=True,
       fan_speeds=(128, 0, 128, 0, 128, 0), tool_changes=switch_amounts)
replay(print_file=switch_gcode.replace('T1 P1', 'T1 P3', 1), expected_tools=(0, 1),
       rejected='use T0 or T1 with optional P1 or P2')
replay('tool_change_door', print_file=switch_gcode.replace('M106 S128\n', '', 1), expected_tools=(0, 1))

limits = [(0., 170., 310.)] * 2
active_heat = dual_heat.replace('T1\n', 'M104 S214\nT1\n', 1)
plan, checked = prepare_file(active_heat.encode())
scheduled, switch_targets, standby_ranges = schedule_dual_heat(checked, plan, limits)
assert list(switch_targets.values()) == [(1, 220.), (0, 214.)]
assert all(scheduled.encode()[pos:].startswith(('T%d\n' % t).encode())
           for pos, (t, _) in switch_targets.items())
assert standby_ranges[1][2:] == (0, 185., 214.)
assert 'M104 T0 S185 ; Inventure standby' in scheduled
manual_heat = dual_heat.replace('T1\n', 'M104 T1 S170\nT1\n', 1)
plan, checked = prepare_file(manual_heat.encode())
assert schedule_dual_heat(checked, plan, limits) == (checked, {}, ())
quick_heat = ('PRINT_START TOOL=0 T0_TEMP=210 T1_TEMP=210\n'
              'G1 X56 Y56 F1200\nG1 X60 Y56 E.1\nT1\nG1 X56 Y56 E.1\nPRINT_END\n')
plan, checked = prepare_file(quick_heat.encode())
scheduled, switch_targets, _ = schedule_dual_heat(checked, plan, limits)
assert not switch_targets and 'Inventure tool preheat' not in scheduled
assert 'Inventure standby' not in scheduled.partition('\nT1\n')[0]
assert 'M104 T0 S190 ; Inventure standby' in scheduled
print('PASS Dual thermal schedule respects material temperature changes, short intervals and slicer thermal commands')

chamber_t0 = 'PRINT_START TOOL=0 T0_TEMP=210 CHAMBER_TEMP=40\n'+test_pass+'PRINT_END\n'
replay(print_file=chamber_t0, expected_tools=(0,), chamber_target=40.)
replay(print_file=chamber_t0, expected_tools=(0,), thermal_case='missing_at_start')
for case in ('layer', 'sensor_lost', 'door', 'cancel', 'reheat_trip'):
    print_text = chamber_t0.replace('PRINT_END', 'M400 ; simulated PCB sample\n' + (
        ';LAYER_CHANGE\n' if case == 'layer' else '') + 'G1 Y60 E.2 F600\nPRINT_END')
    replay(print_file=print_text, expected_tools=(0,), chamber_target=40., thermal_case=case)
replay(source='CASSETTE', rfid_material=True, expected_tools=(0, 1), thermal_case='critical',
       print_file='PRINT_START TOOL=1 T0_TEMP=215 T1_TEMP=210\n'+test_pass
       +'M400 ; simulated PCB sample\nG1 Y60 E.2 F600\nT0\n'+test_pass+'PRINT_END\n')
for case in ('cooldown_oled_stop', 'cooldown_heaters_off', 'cooldown_bad_chamber_sensor'):
    replay(print_file=chamber_t0, expected_tools=(0,), chamber_target=40., thermal_case=case)
replay(print_file='M141 S34\nM191S38\nPRINT_START TOOL=1 T1_TEMP=210\n'+test_pass+'PRINT_END\n',
       expected_tools=(1,), chamber_target=38.)
replay(source='CASSETTE', print_file=numbered_file('M106 P2 S255\nM191 S42\nM106 P2 S0\n'+dual+'M141 S0\n'),
       expected_tools=(0, 1), expected_load=(0, 1), entry='oled', chamber_target=42.)
replay(print_file='M191 S40\n'+chamber_t0.replace('CHAMBER_TEMP=40', 'CHAMBER_TEMP=0')+'M141 S0\n',
       expected_tools=(0,), chamber_target=0.)
for cause in ('chamber_timeout', 'chamber_stale', 'chamber_changed', 'chamber_cancel', 'chamber_stop'):
    replay(cause, print_file=chamber_t0, expected_tools=(0,), chamber_target=40.,
           entry='oled' if cause == 'chamber_stop' else 'fluidd')
replay('chamber_file_error', print_file=chamber_t0.replace('PRINT_END', 'G1 F0\nPRINT_END'),
       expected_tools=(0,), chamber_target=40.)
replay(print_file=chamber_t0.replace('CHAMBER_TEMP=40', 'CHAMBER_TEMP=91'), expected_tools=(0,),
       rejected='Chamber target is outside the configured range')
for invalid in (chamber_t0.replace('CHAMBER_TEMP=40', 'CHAMBER_TEMP=nan'),
                'M191 S-4\n'+first_layer, 'M141 R40\n'+first_layer, chamber_t0+'M141 S40\n'):
    try:
        prepare_file(invalid.encode())
    except ValueError:
        continue
    raise AssertionError('PRINT_START accepted an invalid chamber target or trailing heat')
replay(source='CASSETTE', print_file=dual, expected_tools=(0, 1), expected_load=(0, 1))
for source in ('EXTERNAL', 'CASSETTE'):
    replay(source=source, print_file=first_layer.replace('PRINT_END', 'PAUSE\nG1 X82 E.2 F600\nPRINT_END'),
           expected_tools=(0,), paused='manual_e')
replay('stop_loading', source='CASSETTE', print_file=dual, expected_tools=(0, 1), expected_load=(0, 1))
replay('prime_scan_shutdown', print_file=first_layer, expected_tools=(0,))
replay('load_refused', source='CASSETTE', print_file=dual, expected_tools=(0, 1), expected_load=(0, 1))
replay(source='CASSETTE', print_file=dual, expected_tools=(0, 1), expected_load=(0, 1), rfid_material=True)
replay(source='CASSETTE', print_file=dual, expected_tools=(0, 1), rfid_material=True,
       restore_loads=True, stock_mm=60)
replay(source='CASSETTE', print_file=dual, expected_tools=(0, 1), expected_load=(1,), rfid_material=True,
       entry='oled')
replay('cassette_changed_during_load', source='CASSETTE', print_file=dual, expected_tools=(0, 1),
       expected_load=(1,), rfid_material=True)
replay(print_file=dual, expected_tools=(0, 1))
replay('rfid_missing', source='CASSETTE', print_file=first_layer, expected_tools=(0,), rfid_material=True)
replay('unconfirmed_stock', source='CASSETTE', print_file=first_layer, expected_tools=(0,), rfid_material=True)
replay(source='CASSETTE', print_file=first_layer, expected_tools=(0,), rfid_material=True, stock_short=0)
replay(source='CASSETTE', print_file=dual, expected_tools=(0, 1), expected_load=(0, 1),
       entry='oled', rfid_material=True, stock_short=1)
for slot in (0, 1):
    replay(source='CASSETTE', print_file=dual.replace('LOAD=1', 'LOAD=0'),
           expected_tools=(0, 1), rfid_material=True, stock_interrupted=slot)
replay(print_file=first_layer, expected_tools=(0,), entry='oled', filename="Próby PLA/Model #2; Jan's.GCODE")
replay(source='CASSETTE', print_file=dual, expected_tools=(0, 1), expected_load=(0, 1),
       entry='models_macro', filename='Dual.GcO', rfid_material=True)
replay('cancelled', print_file=first_layer, expected_tools=(0,), entry='oled')
replay('missing_tray', print_file=first_layer, expected_tools=(0,), entry='oled')
replay('changed_review', print_file=first_layer, expected_tools=(0,), entry='oled',
       rejected='Model changed after preview')
replay(print_file='G1 X50\nPRINT_END\n', entry='oled', rejected='Put PRINT_START before the first motion')

for invalid in ('G1 X50\n'+first_layer, first_layer.replace('G90', 'T1\nG90'),
                first_layer.replace('G90', 'M104 T1 S210\nG90'),
                first_layer.replace('G90', 'G92 Z5\nG90'), first_layer.replace('PRINT_END','M400')):
    try:
        prepare_file(invalid.encode('utf-8'))
    except ValueError:
        continue
    raise AssertionError('PRINT_START accepted an invalid job')
print('PASS PRINT_START rejects leading motion, undeclared tool, changed origin and missing end')

stock_job = ('M82\nPRINT_START TOOL=0 T0_TEMP=220 T1_TEMP=240 PRIME=0\nG1 X10 E6\nG1 E5\nG1 E6\n'
             'M221S150\nG91\nG1 E2\nG90\nG92 E0\nT1\nG1 E4\nM83\nG1 E-1\nG1 E1\n'
             'M600\nT0\nG1 E2\nPRINT_END\n')
plan, text = prepare_file(stock_job.encode())
assert stock_requirements(text, plan, [(20, 20), (1, 2.02), (50, 50)], [0, 0], True) == (52, 46)
# Orca's standalone markers are inside the executable block. Ignore header,
# footer and inline comments, and preserve explicit slicer layer commands.
layer_job = (';LAYER_CHANGE\n' + stock_job.replace('G1 X10 E6', ';LAYER_CHANGE\nG1 X10 E6')
             .replace('T1\n', 'T1 ;LAYER_CHANGE\n;LAYER_CHANGE\n') + ';LAYER_CHANGE\n')
plan, counted = prepare_file(layer_job.encode())
layer_commands = [line for line in counted.splitlines() if line.startswith('SET_PRINT_STATS_INFO')]
assert layer_commands == ['SET_PRINT_STATS_INFO TOTAL_LAYER=2 CURRENT_LAYER=1',
                          'SET_PRINT_STATS_INFO CURRENT_LAYER=2']
assert stock_requirements(counted, plan, [(20, 20), (1, 2.02), (50, 50)], [0, 0], True) == (52, 46)
explicit = layer_job.replace('G1 X10 E6', 'SET_PRINT_STATS_INFO TOTAL_LAYER=10 CURRENT_LAYER=4\nG1 X10 E6')
assert prepare_file(explicit.encode())[1] == explicit
layer_dual = dual.replace(test_pass, ';LAYER_CHANGE\n' + test_pass)
replay(print_file=layer_dual, expected_tools=(0, 1), expected_layers=2)
print('PASS Orca layer counts through VirtualSD, explicit slicer ownership and cassette stock planning')
record = Stock(counter_block(15000).hex())
reports = [dict(forward=0xffffff00, reverse=0), dict(forward=704, reverse=0),
           dict(forward=704, reverse=1152), dict(forward=1856, reverse=1152)]
for before, after in zip(reports, reports[1:]):
    record.observe(before, after)
assert record.steps == 960 and record.retracted == 0
print('PASS stock estimate honors E modes, flow and tool purge; observed rollover and retrace charged once')

for pause_case, selected, filament_source in (
        ('plain', 0, 'EXTERNAL'), ('external', 1, 'EXTERNAL'), ('cassette', 0, 'CASSETTE'),
        ('macro_cassette', 0, 'CASSETTE'), ('macro_cassette', 1, 'CASSETTE'),
        ('macro_external', 0, 'EXTERNAL'), ('macro_external', 1, 'EXTERNAL'),
        ('other_tool', 0, 'EXTERNAL'), ('low_clearance', 0, 'EXTERNAL'),
        ('cancel', 0, 'EXTERNAL'), ('stop_parked', 0, 'EXTERNAL'), ('front_power', 1, 'EXTERNAL'),
        ('m600', 0, 'EXTERNAL'), ('m600_t1', 0, 'EXTERNAL'), ('oled_change', 0, 'EXTERNAL'),
        ('fluidd_change', 0, 'EXTERNAL'), ('pause_then_change', 0, 'EXTERNAL')):
    middle = test_pass.replace('Z0.35', 'Z138') if pause_case == 'low_clearance' else test_pass
    pause_command = {'cassette': 'REPLAY_OLED_JOB_ACTION', 'front_power': 'REPLAY_FRONT_POWER',
                     'm600': 'M600', 'm600_t1': 'M600 T1', 'oled_change': 'REPLAY_OLED_JOB_ACTION',
                     'fluidd_change': 'INVENTURE_CHANGE'}.get(pause_case, 'PAUSE')
    start = 'PRINT_START TOOL=%d T%d_TEMP=210 LOAD=0' % (selected, selected)
    tail = 'G1 Y57 E0.05 F600\nM400\nPRINT_END\n'
    required = (selected,)
    if pause_case == 'm600_t1':
        start += ' T1_TEMP=210'
        tail = 'T1\n' + test_pass + tail
        required = (0, 1)
    job = start+'\n'+middle+pause_command+'\n'+tail
    replay(source=filament_source, print_file=job, expected_tools=required, paused=pause_case)
    if pause_case == 'cassette':
        replay(source=filament_source, print_file=job.replace(pause_command, 'M400 ; simulated panel change'),
               expected_tools=(selected,), paused=pause_case,
               rfid_material=True)

replay('cancel_running', source='CASSETTE', print_file='PRINT_START TOOL=0 T0_TEMP=210\n'
       +test_pass+'CANCEL_PRINT\nPRINT_END\n', expected_tools=(0,), rfid_material=True)

for scenario, command in (('cancel_running', 'CANCEL_PRINT'), ('oled_stop', 'REPLAY_OLED_JOB_ACTION'),
                          ('stop_running', 'INVENTURE_STOP'), ('no_cancel_park', 'CANCEL_PRINT'),
                          ('cancel_open_door', 'CANCEL_PRINT')):
    layer = test_pass if scenario != 'no_cancel_park' else test_pass.replace('Z0.35', 'Z138')
    replay(scenario, source='CASSETTE', print_file='PRINT_START TOOL=0 T0_TEMP=210\n'
           +layer+command+'\nPRINT_END\n', expected_tools=(0,))

replay('finish_near_limit', print_file=fan_start + test_pass.replace('Z0.35', 'Z138') + 'PRINT_END\n',
       expected_tools=(0,))
replay('finish_open_door', print_file=fan_start + test_pass + 'PRINT_END\n', expected_tools=(0,))
print('PASS PRINT_END lowers to the native Z limit even when XY cannot park and honors the door interlock')

front_move = 'G90\nM83\nG1 Z5 F240\nG1 X23 Y6 F1200\nG1 Z0.3 F180\nG1 X31 E.25 F600\n'
start = 'PRINT_START TOOL=0 T0_TEMP=210\n'
replay(print_file=start+front_move+test_pass+'PRINT_END\n', expected_tools=(0,), prime_lane=PRIME_LANES[1])
replay(print_file=start+front_move+front_move.replace('X23', 'X83').replace('X31', 'X91')
       +test_pass+'PRINT_END\n', expected_tools=(0,), prime_lane=None)
replay(print_file=start.replace('210', '210 PRIME=0')+test_pass+'PRINT_END\n',
       expected_tools=(0,), prime_lane=None)
replay(print_file='PRINT_START TOOL=1 T0_TEMP=210 T1_TEMP=210\n'+test_pass+'T0\n'+test_pass+'PRINT_END\n',
       expected_tools=(1, 0), mesh_heights=[181, -121, 0, 281, 85])
print('PASS one native prime line per declared nozzle, mesh and tool offsets, both orders, alternate or blocked lanes')

relative_front = ('G90\nM83\nG1 Z5 F240\nG1 X23 Y6 F1200\nG91\nG1 Z-4.7 F180\n'
                  'G1 X8 E.25 F600 ; skirt\nG90\n')
replay(print_file=numbered_file('M109 T0 S210\n'+start+relative_front+test_pass+'M600\n'
                               +test_pass+'PRINT_END\n'),
       expected_tools=(0,), paused='m600', prime_lane=PRIME_LANES[1])
replay(print_file=numbered_file(start+'G28 X\n'+test_pass+'PRINT_END\n'),
       expected_tools=(0,), rejected='Remove homing and coordinate offsets')
print('PASS numbered absolute and relative moves protect the prime lane and keep preflight and M600 active')

for selected, scenario, source in ((0, 'runout_inlet', 'EXTERNAL'), (1, 'runout_monitor', 'EXTERNAL'),
                                   (0, 'runout_cassette', 'CASSETTE')):
    name = 'Inventure_R30_Kostka20_PLA_T%d.gcode' % selected
    args = dict(print_file=Path(__file__).with_name(name).read_text(), filename='R30/'+name,
                expected_tools=(selected,), source=source)
    baseline = replay(**args)
    assert replay(paused=scenario, **args) == baseline
    print('PASS', name, scenario, '100 layers and all 3586 depositing moves match the uninterrupted file')
for selected in (0, 1):
    name = 'Inventure_R30_Kostka20_PLA_T%d.gcode' % selected
    args = dict(print_file=Path(__file__).with_name(name).read_text(), filename='R30/'+name,
                expected_tools=(selected,), source='CASSETTE', rfid_material=True)
    baseline = replay(**args)
    for scenario in ('extruder_jam', 'cassette_jam', 'runout_reload_ok'):
        assert replay(paused=scenario, **args) == baseline
        print('PASS', name, scenario, 'same paused cursor and all 3586 depositing moves after recovery')
    for case in ('timeout', 'changed', 'changed_after_feed', 'low_stock', 'lid_open', 'lid_during_feed'):
        start = 'PRINT_START TOOL=%d T%d_TEMP=220\n' % (selected, selected)
        replay(print_file=start+test_pass+'PRINT_END\n', expected_tools=(selected,),
               source='CASSETTE', rfid_material=True, paused='runout_reload_'+case)
replay(print_file=first_layer, expected_tools=(0,), paused='runout_cancel')
replay(print_file='PRINT_START TOOL=0 T0_TEMP=210\n'+test_pass+'PRINT_END\n',
       expected_tools=(0,), paused='runout_end')
replay(print_file='PRINT_START TOOL=0 T0_TEMP=210 T1_TEMP=210\n'+test_pass+'T1\n'+test_pass+'PRINT_END\n',
       expected_tools=(0, 1), paused='runout_handoff')
replay('printing_monitor', print_file='PRINT_START TOOL=1 T1_TEMP=210\n'+test_pass+'PRINT_END\n', expected_tools=(1,))

for data, error in (('', 'No complete G-code'), ('; only a preview\n', 'No complete G-code'),
                    ('G1 X50', 'No complete G-code'), ('404: Not Found', 'web response'),
                    ('<html>GitHub</html>\n', 'web response'), ('G1 X50\n', 'missing PRINT_START'),
                    (first_layer.replace('TOOL=0 T0_TEMP', 'TOOL=1 T1_TEMP'), 'different nozzle')):
    replay(print_file=data, filename='Inventure_R30_Kostka20_PLA_T0.gcode', rejected=error)

mesh_test = 'START_PRINT TOOL=0 T0_TEMP=210 T1_TEMP=210 MESH=AUTO\n' + test_pass
mesh_test += 'T1\n' + test_pass + 'T0\n' + test_pass + 'PRINT_END\n'
mesh_heights = [181, -121, 0, 281, 85]
replay(print_file=mesh_test, expected_tools=(0, 1), mesh_heights=mesh_heights, prime_timing=True)
replay(print_file=mesh_test.replace('MESH=AUTO\n', 'MESH=AUTO\nG90\nG1 Z.7\n', 1),
       expected_tools=(0, 1), mesh_heights=mesh_heights, prime_timing=True)
replay(print_file=mesh_test.replace('\nT1\n', '\nPAUSE\nT1\n', 1), expected_tools=(0, 1),
       mesh_heights=mesh_heights, paused='hotend', hotend_case='paused_other')
replay(print_file=mesh_test, expected_tools=(0, 1), mesh_heights=mesh_heights, oem=True)
replay(print_file=mesh_test.replace('MESH=AUTO', 'MESH=NONE'), expected_tools=(0, 1), mesh_heights=mesh_heights)
replay(print_file=mesh_test.replace('MESH=AUTO', 'MESH=MISSING'), expected_tools=(0, 1),
       mesh_heights=mesh_heights, rejected='Mesh profile missing is unavailable')
paused_mesh_test = 'PRINT_START TOOL=1 T1_TEMP=210\n' + test_pass + 'PAUSE\nG1 Y57 E0.05 F600\nM400\nPRINT_END\n'
replay(print_file=paused_mesh_test, expected_tools=(1,), paused='plain', mesh_heights=mesh_heights)
replay(print_file=paused_mesh_test, expected_tools=(1,), paused='plain', mesh_heights=mesh_heights, oem=True)
replay(print_file=paused_mesh_test, expected_tools=(1,), paused='cancel', mesh_heights=mesh_heights)
