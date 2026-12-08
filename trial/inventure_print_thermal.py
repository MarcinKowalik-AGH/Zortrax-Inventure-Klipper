# SPDX-License-Identifier: GPL-3.0-or-later
"""r0323 PCB cooling pause and successful-end chamber ramp for native R30 jobs."""

from dataclasses import dataclass
import json
import logging
from math import ceil, isfinite

from greenlet import getcurrent

from .fan import Fan
from .inventure_cartridge_rfid import cassette_reader
from .inventure_factory_core import FactoryError
from .inventure_print_start import CHAMBER_HEAT_TIMEOUT
from .inventure_thermal_core import PCB_PROFILES, pcb_class, pcb_profile


PCB_CHANNEL = 7
COOL_STABLE_S = 2.
LAYER_MARKERS = frozenset(('LAYER_CHANGE', 'CHANGE_LAYER', 'BEFORE_LAYER_CHANGE'))


class ReheatInterrupted(FactoryError):
    """The parked file can wait for cooling again before attempting a return."""


@dataclass
class PcbHold:
    file: object
    nozzles: tuple
    zones: tuple
    reason: str
    healthy_since: float | None = None
    cooled: bool = False
    automatic: bool = False
    automatic_return: bool = False
    reheating: bool = False
    returning: bool = False


@dataclass
class ChamberCooldown:
    started: float
    targets: tuple
    applied: tuple = (0., 0.)


class PrintThermal:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object('gcode')
        self.board = printer.load_object(config, 'inventure_mcu')
        self.fan = Fan(config)
        pin = self.fan.mcu_fan
        if (getattr(pin, 'board', None) is not self.board or pin.name != 'F4'
                or self.fan.max_power != 1. or self.fan.kick_start_time
                or pin.physical._shutdown_value):
            raise config.error('Inventure chamber exhaust requires native F4 with full power and shutdown OFF')
        self.duration = config.getfloat('cooldown_duration', 600., above=0., maxval=7200.)
        self.tools = self.chamber = None
        self.heaters = ()
        self.profile = PCB_PROFILES[7]
        self.material_ids = (None, None)
        self.hold = self.pending_end = self.cooldown = None
        self.last_cooldown = None
        self.applying_ramp = False
        self.rear_on = False
        self.timer = self.reactor.register_timer(self.tick)
        printer.register_event_handler('klippy:ready', self.ready)
        for event in ('klippy:shutdown', 'klippy:disconnect'):
            printer.register_event_handler(event, self.shutdown)
        for event in ('inventure:native_motion_lost', 'virtual_sdcard:r30_error'):
            printer.register_event_handler(event, self.interrupt)
        printer.register_event_handler('virtual_sdcard:reset_file', self.reset_file)
        printer.register_event_handler('virtual_sdcard:r30_complete', self.complete)
        self.gcode.register_command('INVENTURE_PRINT_THERMAL_STATUS', self.cmd_status,
                                    when_not_ready=True, desc='Show PCB cooling, chamber ramp and F4 status')
        self.gcode.register_command('INVENTURE_COOLDOWN_CANCEL', self.cmd_cancel,
                                    desc='Stop the end-of-print chamber cooling procedure')

    def bind(self, tools):
        self.tools = tools
        self.chamber = tools.print_start.chamber
        self.heaters = tools.print_pause.heaters

    def ready(self):
        for heater in self.heaters + self.chamber.zones:
            self.guard_heater(heater)
        turn_off = self.gcode.register_command('TURN_OFF_HEATERS', None)

        def off(gcmd):
            if self.hold is not None:
                self.hold.automatic = False
            self.cancel_end('heaters_off')
            return turn_off(gcmd)

        self.gcode.register_command('TURN_OFF_HEATERS', off, desc='Turn off all heaters')
        self.reactor.update_timer(self.timer, self.reactor.NOW)

    def guard_heater(self, heater):
        original = heater.set_temp

        def set_temp(target):
            pending = getattr(self.board, 'pending_selection_heating', None)
            if pending is None:
                context = getattr(self.board, 'load_test_context', None) or {}
                pending = (context.get('factory') or {}).get('restore_native_targets')
            if pending is not None:
                pending.pop(heater, None)
            hold = self.hold
            if target and hold is not None:
                pause = self.tools.print_pause
                ctx = pause.context
                material = ctx is not None and ctx.material is not None and self.cooling_ready(self.reactor.monotonic())
                if pause.worker is not getcurrent() or not (hold.reheating or material):
                    raise self.gcode.error('Head PCB cooling owns the heaters. Wait for cooling or cancel the print.')
            if not self.applying_ramp and (self.pending_end is not None or self.cooldown is not None):
                self.cancel_end('heater_command')
            original(target)
            heater.inventure_operator_target = None

        heater.set_temp = set_temp

    def sample(self, now):
        temperature, state = self.board.panel_temperature(PCB_CHANNEL, now)
        if state != 'valid':
            return None, state, None
        if temperature is None or not isfinite(temperature):
            return None, 'invalid', None
        return temperature, state, pcb_class(temperature, self.profile)

    def require_sensor(self):
        _, state, level = self.sample(self.reactor.monotonic())
        self.tools.check(level is not None, 'Head PCB sensor PC4 is %s (#194)' % state)

    def select_materials(self, tools):
        reader = cassette_reader(self.printer)
        tags = tuple(reader.loaded_tag(i) if reader is not None and i in tools else None for i in (0, 1))
        self.material_ids = tuple(tag.material_id if tag is not None else None for tag in tags)
        # A regular/unknown material has no portable OEM PCB table. Keep the
        # proven low-temperature support envelope unless RFID supplies one.
        self.profile = pcb_profile(*(i if i in PCB_PROFILES else 7 for i in self.material_ids))

    def chamber_targets(self):
        return tuple(zone.target_temp for zone in self.chamber.zones)

    def set_rear(self, on):
        if self.rear_on != on:
            if self.board.connected and not self.printer.is_shutdown():
                self.fan.set_speed(float(on))
            self.rear_on = on

    def monitor_print(self, now, line=''):
        job = self.tools.file
        pause = self.tools.print_pause
        if (self.printer.is_shutdown() or job is None or job is not self.tools.sd.current_file or not self.tools.sd.is_active()
                or pause.context is not None or self.tools.phase not in ('T0 printing', 'T1 printing')):
            return False
        if self.hold is not None:
            return self.hold.file is job
        temperature, state, level = self.sample(now)
        comment = line.lstrip()
        at_layer = comment.startswith(';') and comment[1:].strip().upper() in LAYER_MARKERS
        if level is not None and level < (3 if at_layer else 4):
            return False
        reason = 'Head PCB sensor PC4 is %s (#194)' % state if level is None else 'Cooling head PCB'
        self.hold = PcbHold(job, tuple(h.target_temp for h in self.heaters), self.chamber_targets(),
                            reason, automatic=level is not None)
        self.stop_heat()
        self.set_rear(True)
        logging.info('Inventure PCB pause P13: %s; temperature=%s level=%s thresholds=%s layer=%s',
                     reason, temperature, level, self.profile, at_layer)
        return True

    def stop_heat(self):
        for heater in self.heaters:
            heater.set_temp(0.)
        self.chamber.off()

    def holds(self, ctx):
        return self.hold is not None and self.hold.file is ctx.file

    def cooling_ready(self, now):
        start = self.hold.healthy_since
        return start is not None and now - start >= COOL_STABLE_S and self.sample(now)[2] == 0

    def before_resume(self, ctx):
        self.require_sensor()
        now = self.reactor.monotonic()
        if self.holds(ctx):
            self.tools.check(self.cooling_ready(now), 'Wait for the head PCB to cool below %g C' % self.profile[3])
        else:
            self.tools.check(self.sample(now)[2] < 3, 'Wait for the head PCB to cool below %g C' % self.profile[1])

    def before_material(self, ctx):
        if self.holds(ctx):
            self.before_resume(ctx)
            self.hold.automatic = False

    def check_automatic_covers(self, ctx, raw):
        if self.holds(ctx) and self.hold.automatic_return:
            self.tools.check(raw.get('front_door') == raw.get('lid') == 1,
                             'Close the front door and lid to continue')

    def return_guard(self, ctx):
        if not self.holds(ctx) or not self.hold.reheating:
            return
        hold = self.hold
        level = self.sample(self.reactor.monotonic())[2]
        if level is None or level >= 3:
            self.reheat_failed()
            if hold.returning:
                raise FactoryError('Head PCB sensor tripped during return')
            raise ReheatInterrupted('Head PCB heating interrupted. Waiting for cooling')

    def reheat_failed(self):
        hold = self.hold
        if hold is not None and hold.reheating:
            hold.reheating = hold.automatic = False
            hold.automatic_return = hold.cooled = False
            hold.healthy_since = None
            self.stop_heat()

    def restore_heat(self, ctx):
        hold = self.hold
        if not self.holds(ctx):
            return
        hold.automatic = False
        hold.reheating = True
        self.return_guard(ctx)
        if any(hold.zones):
            self.tools.check(None not in self.chamber.readings(self.reactor.monotonic()),
                             'Chamber sensor missing before PCB recovery')
        for zone, target in zip(self.chamber.zones, hold.zones):
            self.chamber.validate_target(target)
            zone.set_temp(target)

    def wait_restored(self, ctx):
        if not self.holds(ctx):
            return
        hold = self.hold
        deadline = self.reactor.monotonic() + (CHAMBER_HEAT_TIMEOUT if any(hold.zones) else 300.)
        while True:
            self.return_guard(ctx)
            self.tools.print_pause.validate(ctx)
            now = self.reactor.monotonic()
            if any(hold.zones):
                self.tools.check(None not in self.chamber.readings(now), 'Chamber sensor missing during PCB recovery')
            readings = [heater.get_temp(now) for heater in self.heaters + self.chamber.zones]
            targets = hold.nozzles + hold.zones
            self.tools.check(tuple(target for _, target in readings) == targets and now < deadline,
                             'Saved heater targets changed or timed out during PCB recovery')
            if all(not target or isfinite(temp) and temp >= target - 2. for temp, target in readings):
                break
            self.tools.head.get_last_move_time()
            self.reactor.pause(now + .25)
        hold.returning = True

    def wait_for_cooling(self, now):
        hold = self.hold
        if hold is None or hold.reheating:
            return
        pause = self.tools.print_pause
        ctx = pause.context
        if ctx is None or not self.holds(ctx) or pause.busy or ctx.phase != 'paused':
            return
        level = self.sample(now)[2]
        if level != 0:
            hold.healthy_since = None
            if level is None:
                hold.automatic = False
            if hold.cooled:
                hold.cooled = False
                pause._show_state(ctx, 'paused', hold.reason)
            return
        if hold.healthy_since is None:
            hold.healthy_since = now
        if hold.cooled or not self.cooling_ready(now):
            return
        hold.cooled = True
        pause._show_state(ctx, 'paused', 'Head PCB cooled. Ready for guarded resume')
        if hold.automatic and pause.can_resume(ctx):
            self.reactor.register_callback(lambda _: self.resume_automatically(hold, ctx))

    def resume_automatically(self, hold, ctx):
        with self.gcode.get_mutex():
            pause = self.tools.print_pause
            if self.hold is not hold or not hold.automatic or pause.context is not ctx or not pause.can_resume(ctx):
                return
            hold.automatic = False
            hold.automatic_return = True
            try:
                self.gcode.run_script_from_command('RESUME')
            except (ValueError, OSError, self.printer.command_error) as exc:
                hold.automatic_return = False
                if pause.context is ctx and self.hold is hold:
                    pause._show_state(ctx, 'paused', 'Head PCB cooled. ' + str(exc))

    def clear_hold(self, keep_heat=False):
        if self.hold is not None:
            if self.hold.reheating and not keep_heat:
                self.stop_heat()
            self.hold = None
            self.set_rear(False)

    def arm_end(self, job, targets):
        self.pending_end = job, targets

    def complete(self, job):
        pending = self.pending_end
        if pending is None or pending[0] is not job or self.printer.is_shutdown():
            return
        now = self.reactor.monotonic()
        try:
            self.tools.home._require_native()
        except (ValueError, OSError, self.printer.command_error) as exc:
            logging.warning('Inventure chamber cooldown requires native control: %s', exc)
            if self.pending_end is pending:
                self.pending_end = None
            return
        if self.pending_end is not pending or self.tools.sd.current_file is not None or self.printer.is_shutdown():
            return
        self.pending_end = None
        # Starting above the measured side temperature would heat a cold
        # chamber after PRINT_END. Limit the ramp to what each zone reached.
        sides = self.chamber.readings(now)
        targets = tuple(min(target, max(0., actual)) if None not in sides else 0.
                        for target, actual in zip(pending[1], sides))
        self.cooldown = ChamberCooldown(now, targets)
        self.set_rear(True)
        self.tick_end(now)
        self.gcode.respond_info('Inventure | Chamber cooling, rear F4 on (%g s)' % self.duration)
        menu = self.board.zortrax
        if menu.active is None and (menu.view is None or menu.view.kind == 'job'):
            menu._job_view()
        self.printer.send_event('inventure:procedure_display')

    def tick_end(self, now):
        ramp = self.cooldown
        if ramp is None:
            return
        left = self.duration - (now - ramp.started)
        if left <= 0.:
            self.cancel_end('completed')
            return
        if any(ramp.targets) and None in self.chamber.readings(now):
            self.cancel_end('chamber_sensor_unavailable')
            return
        desired = tuple(int(target * left / self.duration) for target in ramp.targets)
        if desired != ramp.applied:
            self.applying_ramp = True
            try:
                for zone, target in zip(self.chamber.zones, desired):
                    zone.set_temp(target if target >= zone.min_temp else 0.)
                ramp.applied = desired
            finally:
                self.applying_ramp = False

    def cancel_end(self, reason):
        self.pending_end = None
        if self.cooldown is None:
            return False
        self.cooldown = None
        self.last_cooldown = reason
        self.chamber.off()
        self.set_rear(False)
        self.gcode.respond_info('Inventure | Chamber cooling ended: ' + reason.replace('_', ' '))
        self.printer.send_event('inventure:procedure_display')
        return True

    def reset_file(self, *args):
        self.clear_hold()
        self.cancel_end('file_changed')

    def interrupt(self, *args):
        self.clear_hold()
        self.cancel_end('interrupted')

    def shutdown(self, *args):
        self.reactor.update_timer(self.timer, self.reactor.NEVER)
        if self.cooldown is not None:
            self.last_cooldown = 'shutdown'
        self.hold = self.pending_end = self.cooldown = None
        self.rear_on = False

    def tick(self, now):
        self.monitor_print(now)
        self.wait_for_cooling(now)
        self.tick_end(now)
        return now + .25

    def remaining(self, now):
        return max(0, ceil(self.duration - (now - self.cooldown.started))) if self.cooldown else 0

    def get_status(self, now):
        temperature, sensor, level = self.sample(now)
        hold = self.hold
        return dict(pcb_c=temperature, pcb_sensor=sensor, pcb_raw_adc=self.board.raw_adc[PCB_CHANNEL],
                    pcb_class=level, pcb_thresholds_c=self.profile,
                    material_ids=self.material_ids, pcb_hold=hold.reason if hold is not None else None,
                    pcb_ready=self.cooling_ready(now) if hold is not None else False,
                    pcb_reheating=bool(hold and hold.reheating), rear_f4_requested=self.rear_on,
                    rear_f4_duty=self.board.panel_fan_duty(4, now),
                    cooldown_active=self.cooldown is not None, cooldown_remaining_s=self.remaining(now),
                    cooldown_targets_c=self.chamber_targets() if self.cooldown is not None else None,
                    last_cooldown=self.last_cooldown)

    def cmd_status(self, gcmd):
        gcmd.respond_info('INVENTURE_PRINT_THERMAL ' + json.dumps(self.get_status(self.reactor.monotonic()), sort_keys=True))

    def cmd_cancel(self, gcmd):
        if not self.cancel_end('operator_cancel'):
            gcmd.respond_info('No end-of-print chamber cooling is active')


def load_config(config):
    return PrintThermal(config)
