# SPDX-License-Identifier: GPL-3.0-or-later
"""Relative Z-only platform lowering with the physical PE12 endstop armed."""
from contextlib import contextmanager
import math

from greenlet import getcurrent

from . import homing
from .inventure_fluidd import native_control_state, require_idle, select_native_control


@contextmanager
def _relative_leg(kin, start, target):
    """Admit only this endstop-monitored downward segment on an unhomed axis."""
    original = kin.check_move
    owner = getcurrent()

    def check(move):
        if (getcurrent() is not owner or move.start_pos != start or move.end_pos != target
                or kin.limits[2][0] <= kin.limits[2][1]):
            return original(move)
        kin.check_move = original
        old = kin.limits[2]
        try:
            # CoreXY checks Z speed, acceleration and the exact relative travel.
            # Restore unhomed limits before Klipper yields to the reactor.
            kin.limits[2] = (start[2], target[2])
            return original(move)
        finally:
            kin.limits[2] = old

    kin.check_move = check
    try:
        yield
    finally:
        kin.check_move = original


def _at_bottom(board):
    value = board._z_home_inputs({}).get('z_bottom')
    if type(value) is not int or value not in (0, 1):
        raise ValueError('No valid PE12 bottom endstop reading')
    return bool(value)


def lower_platform(board, distance, speed):
    if not (math.isfinite(distance) and .1 <= distance <= 150.
            and math.isfinite(speed) and .1 <= speed <= 5.):
        raise ValueError('Use DISTANCE 0.1..150 mm and SPEED 0.1..5 mm/s')
    require_idle(board)
    printer = board.printer
    native = printer.lookup_object('inventure_native_z')
    model = printer.lookup_object('inventure_tools')
    if (printer.is_shutdown() or not board.connected or native.running or native.sequence_running
            or model.print_start.pending or model.print_pause.busy or model.print_pause.context is not None):
        raise ValueError('Wait for Ready and finish the current procedure before lowering the platform')
    head = native.toolhead
    head.wait_moves()
    control = native_control_state(board)
    if _at_bottom(board):
        return 'Platform at Z max (PE12)'
    door = board._door_policy_query()
    if door['reject'] or door['enabled'] and not (door['front_door_closed'] and door['lid_closed']):
        raise ValueError('Close the front door and top cover while Door lock is enabled')
    start = tuple(head.get_position())
    kin = head.get_kinematics()
    lo, hi = kin.limits[2]
    target = list(start)
    target[2] = min(start[2] + distance, hi) if lo <= hi else start[2] + distance
    if target[2] - start[2] < native.stepper.get_step_dist() * .5:
        return 'Platform at configured Z maximum'
    select_native_control(board, control)
    token = board._control_next_token()
    move = homing.HomingMove(printer, [(native.bottom, 'PE12')], head)
    try:
        native._verify_guard(1, token, True)
        if _at_bottom(board):
            result = 'Platform at Z max (PE12)'
        else:
            with _relative_leg(kin, start, tuple(target)):
                move.homing_move(target, speed, probe_pos=True, triggered=True, check_triggered=False)
            head.wait_moves()
            actual = head.get_position()[2] - start[2]
            step = native.stepper.get_step_dist()
            bottom = _at_bottom(board)
            if (actual < -step or actual > target[2] - start[2] + step
                    or not bottom and abs(actual - (target[2] - start[2])) > step):
                raise ValueError('Platform travel disagrees with the PE12 endstop')
            if not bottom and lo > hi and distance == 150.:
                raise ValueError('PE12 did not trigger within 150 mm of downward travel')
            result = 'Lowered %.2f mm%s' % (max(0., actual), ' to Z max (PE12)' if bottom else '')
        native._verify_guard(2, token, False)
    except Exception:
        if not printer.is_shutdown():
            board._control_stop_outputs()
        native._native_motion_lost()
        raise
    finally:
        printer.lookup_object('gcode_move').reset_last_position()
    return result
