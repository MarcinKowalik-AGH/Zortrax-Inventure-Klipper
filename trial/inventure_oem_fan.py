# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the r0323 four-fan test on R30 SERVICE outputs and MCU tach windows."""
import logging

from .inventure_fans_core import fan_test_result
from .inventure_menu_core import MenuError


# Lower of the two cold R30 field runs on 2026-12-12, F0 through F3.
FULL_REFERENCE = (131, 99, 48, 47)


def full_speed_result(samples, channel):
    # The normalized reading is integral. Accept the first count >= 90%.
    floor = (9 * FULL_REFERENCE[channel] + 9) // 10
    return fan_test_result(samples, channel, minimum_value=floor)


def low_speed_rotation(counters):
    """Check for continued rotation across twenty settled raw counter snapshots."""
    if len(counters) != 20:
        raise MenuError('Incomplete low-speed tachometer measurement')
    deltas = [(b - a) & 0xffffffff for a, b in zip(counters, counters[1:])]
    if any(delta >= 0x80000000 for delta in deltas):
        raise MenuError('Raw fan tachometer counter moved backwards')
    # One or more rising edges in each quarter distinguishes continued rotation
    # from coasting during startup or an isolated electrical pulse.
    quarters = [sum(deltas[start:start+5]) for start in range(0, len(deltas), 5)]
    return sum(quarters), sum(count > 0 for count in quarters)


def available(board):
    return (board.connected and board.allow_actuators
            and all(key in board.commands for key in ('control', 'output', 'fans_batch', 'fan_manual')))


class R30FanTest:
    def __init__(self, board):
        self.board = board
        self.phase = 'starting'
        self.previous = None
        self.interrupted = False
        self.claimed = False
        self.outputs_requested = False
        self.full = []
        self.low = []
        self.low_counters = []
        self.last_counter_receipt = None
        self.counter_error = False

    def authorize(self, command, data, start, owner):
        # Called under the board query mutex, including after a queued request
        # wakes. STOP/OFF always work and prevent an interrupted phase restarting.
        if owner is self:
            if start and (self.interrupted or self.phase == 'closed'):
                raise MenuError('Fan test was stopped')
            return
        if start:
            raise MenuError('Automatic fan test owns the SERVICE outputs')
        if ((command is self.board.commands['control'] and (data[0] == 2 or data == [1, 0]))
                or (command is self.board.commands['output'] and data[0] == 2 and data[1] < 4)):
            self.interrupted = True

    def check_cold(self, command):
        with self.board.oem_maintenance.owned():
            self.board._require_cold_idle_fan_test(command, manual=True)

    def start(self, command):
        board = self.board
        self.check_cold(command)
        self.previous = board._operator_service_preflight()['mode']
        manual = board._fan_manual(command, 'STATUS', report=False)
        if manual['phase'] in ('on', 'off') or manual['on']:
            raise MenuError('Manual fan test or protective cooling is active')
        board._enter_operator_service()
        self.claimed = True
        self.check_cold(command)
        state = board._operator_service_preflight()
        if state['mode'] != 'SERVICE' or state['active']:
            raise MenuError('Automatic fan test requires idle SERVICE control')
        board.oem_fan_session = self
        self._drive('full', 256)

    def _drive(self, phase, duty):
        self.phase = 'switching'
        self.outputs_requested = True
        for channel in range(4):
            state = self.board._output_query(channel, 1 if duty else 2, duty,
                                             28000 if duty else 0, owner=self)
            if state['reject'] or state['duty'] != duty:
                raise MenuError('Fan F%d did not accept the requested output' % channel)
        now = self.board.reactor.monotonic()
        self.phase = phase
        self.frames = {}
        self.sequence = None
        self.deadline = now + (27. if duty else 2.)
        if duty:
            # One full one-second MCU window must start after the 2 s settle.
            mcu = self.board.mcu
            self.first_end = mcu.print_time_to_clock(mcu.estimated_print_time(now) + 3.)

    def _record_low_counters(self):
        board = self.board
        received = board.status_received
        counters = tuple(board.status.get('p%d' % i) for i in range(4))
        if (received is None or not 0 <= board.reactor.monotonic() - received <= .75
                or (self.last_counter_receipt is not None and received <= self.last_counter_receipt)
                or any(type(n) is not int or not 0 <= n <= 0xffffffff for n in counters)):
            self.counter_error = True
            return
        self.last_counter_receipt = received
        self.low_counters.append(counters)

    def sample(self, channel, row):
        if self.phase not in ('full', 'low') or channel >= 4 or self.interrupted:
            return
        if self.board.mcu.clock32_to_clock64(row['window_clock']) < self.first_end:
            return
        duty = 255 if self.phase == 'full' else 96
        if (row['window_duty'] != duty or row['duty'] != duty or row['mixed'] & (1 << channel)
                or row['required_mask']):
            self.interrupted = True
            return
        seq = row['sequence']
        if self.sequence is not None:
            delta = (seq - self.sequence) & 0xffffffff
            if delta == 0 or delta >= 0x80000000:
                return
            if delta > 2:
                self.interrupted = True
                return
        # Two groups of two arrive at different times on the shared UART.
        clock, frame = self.frames.setdefault(seq, (row['window_clock'], {}))
        if clock != row['window_clock']:
            self.interrupted = True
            return
        frame[channel] = row['normalized']
        if len(self.frames) > 2:
            self.interrupted = True
        elif len(frame) == 4:
            if self.sequence is not None and ((seq - self.sequence) & 0xffffffff) != 1:
                self.interrupted = True
                return
            samples = self.full if self.phase == 'full' else self.low
            if len(samples) < 20:
                samples.append(tuple(frame[i] for i in range(4)))
                if self.phase == 'low':
                    self._record_low_counters()
            self.sequence = seq
            self.frames = {n: v for n, v in self.frames.items() if 0 < ((n-seq) & 0xffffffff) < 0x80000000}

    def tick(self, command):
        if self.counter_error:
            raise MenuError('Missing fresh raw fan tachometer counters')
        if self.interrupted:
            raise MenuError('Fan test stopped or lost a complete tachometer window')
        if self.phase in ('starting', 'switching', 'closed'):
            return
        self.check_cold(command)
        state = self.board._control_query()
        if state['mode'] != 'SERVICE' or state['fault'] or state['latched'] or state['reject']:
            raise MenuError('Fan test lost SERVICE control')
        now = self.board.reactor.monotonic()
        if self.phase == 'off':
            if now >= self.deadline:
                self._drive('low', 96)
        elif now >= self.deadline:
            raise MenuError('Timed out waiting for twenty complete fan windows')
        elif self.phase == 'full' and len(self.full) == 20:
            self._drive('off', 0)
        elif self.phase == 'low' and len(self.low) == 20:
            results = []
            for channel in range(4):
                full = full_speed_result([frame[channel] for frame in self.full], channel)
                low = fan_test_result([frame[channel] for frame in self.low], channel, minimum=True)
                pulses, quarters = low_speed_rotation([row[channel] for row in self.low_counters])
                results.append(dict(channel=channel, full=full['value'], low=low['value'],
                                    low_raw_edges=pulses, low_active_quarters=quarters,
                                    functional=full['pass'] and quarters == 4))
            self.close()
            logging.info('OEM Fan Test 20+20 MCU windows: %s', results)
            return results

    def close(self, restore=True):
        if self.phase == 'closed':
            return
        self.phase = 'closed'
        board = self.board
        try:
            if self.outputs_requested and board.connected:
                errors = []
                for i in range(4):
                    try:
                        state = board._output_query(i, 2, owner=self)
                        if state['reject'] or state['duty']:
                            raise MenuError('Fan F%d still requested' % i)
                    except Exception as exc:
                        errors.append(str(exc))
                if errors:
                    raise MenuError('Could not confirm fan stop: ' + ', '.join(errors))
        finally:
            if getattr(board, 'oem_fan_session', None) is self:
                board.oem_fan_session = None
        if (self.claimed and self.previous != 'SERVICE' and board.connected and not self.interrupted
                and (restore or self.previous == 'OFF')):
            state = board._control_query()
            if state['mode'] == 'SERVICE' and not any(state[k] for k in ('active', 'fault', 'latched', 'reject')):
                restored = board._control_query(1, 1 if self.previous == 'NATIVE' else 0)
                if restored['reject'] or restored['mode'] != self.previous:
                    raise MenuError('Could not restore the previous fan control mode')
