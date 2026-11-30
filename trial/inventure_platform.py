# SPDX-License-Identifier: GPL-3.0-or-later
"""Manual Z motion with direction-specific MCU endstops and panel release."""
from contextlib import contextmanager
import math

from greenlet import getcurrent

from . import homing
from .inventure_fluidd import native_control_state, require_idle, select_native_control


@contextmanager
def _relative_leg(kin, start, target):
    """Admit only this endstop-monitored Z segment on an unhomed axis."""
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
            kin.limits[2] = tuple(sorted((start[2], target[2])))
            return original(move)
        finally:
            kin.limits[2] = old

    kin.check_move = check
    try:
        yield
    finally:
        kin.check_move = original


class HeldToolhead:
    """Stop generating drip segments when the press ends, retaining MCU endstop ownership."""
    def __init__(self, head, held):
        self.head = head
        self.held = held
        self.released = False

    def __getattr__(self, name):
        return getattr(self.head, name)

    def drip_move(self, target, speed, endstop):
        outer = self
        class PressOrEndstop:
            wait = staticmethod(endstop.wait)

            def test(self):
                if not outer.held():
                    outer.released = True
                return outer.released or endstop.test()
        self.head.drip_move(target, speed, PressOrEndstop())


def lower_platform(board, distance, speed):
    return platform_motion(board, distance, speed, 1)


def platform_motion(board, distance, speed, direction, held=None):
    if direction not in (-1, 1):
        raise ValueError('Invalid platform direction')
    down = direction == 1
    pin = 'PE12' if down else 'PC14'
    limit = 'Z max (PE12)' if down else 'nozzle contact (PC14)'
    def at_limit():
        value = board._z_home_inputs({}).get('z_bottom' if down else 'nozzle_contact')
        if type(value) is not int or value not in (0, 1):
            raise ValueError('Missing endstop reading: ' + pin)
        return value == int(down)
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
    if at_limit():
        return 'Platform at ' + limit
    door = board._door_policy_query()
    if door['reject'] or door['enabled'] and not (door['front_door_closed'] and door['lid_closed']):
        raise ValueError('Close the front door and top cover while Door lock is enabled')
    start = tuple(head.get_position())
    kin = head.get_kinematics()
    lo, hi = kin.limits[2]
    target = list(start)
    target[2] += direction * distance
    if lo <= hi:
        target[2] = min(target[2], hi) if down else max(target[2], max(0., lo))
    if direction * (target[2] - start[2]) < native.stepper.get_step_dist() * .5:
        return 'Platform at configured Z maximum' if down else 'Platform at configured Z minimum'
    select_native_control(board, control)
    token = board._control_next_token()
    driver = HeldToolhead(head, held) if held else head
    move = homing.HomingMove(printer, [(native.bottom if down else native.endstop, pin)], driver)
    try:
        native._verify_guard(1, token, True)
        if at_limit():
            result = 'Platform at ' + limit
        else:
            with _relative_leg(kin, start, tuple(target)):
                move.homing_move(target, speed, probe_pos=True, triggered=True, check_triggered=False)
            head.wait_moves()
            actual = direction * (head.get_position()[2] - start[2])
            travel = abs(target[2] - start[2])
            released = held and driver.released
            step = native.stepper.get_step_dist()
            limit_reached = at_limit()
            if (actual < -step or actual > travel + step
                    or not limit_reached and not released and abs(actual - travel) > step):
                raise ValueError('Platform travel disagrees with the ' + pin + ' endstop')
            if not limit_reached and not released and lo > hi and distance == 150.:
                raise ValueError(pin + ' did not trigger within 150 mm of travel')
            result = '%s %.2f mm%s' % ('Lowered' if down else 'Raised', max(0., actual),
                                        ' to ' + limit if limit_reached else '')
        native._verify_guard(2, token, False)
    except Exception:
        if not printer.is_shutdown():
            board._control_stop_outputs()
        native._native_motion_lost()
        raise
    finally:
        printer.lookup_object('gcode_move').reset_last_position()
    return result
