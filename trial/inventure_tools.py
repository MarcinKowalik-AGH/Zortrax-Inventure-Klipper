# SPDX-License-Identifier: GPL-3.0-or-later
"""One-model R30 trial. Retain the operator Home and the native E planner."""
import json
import logging
from pathlib import Path
from hashlib import sha256
from .inventure_factory_core import FactoryProgram, delta32, parameters
from .inventure_hotend_maintenance import HotendMaintenance
from .inventure_manual_extrusion import ManualExtrusion, PRINT_DISTANCE
from .inventure_print_pause import PrintPause
from .inventure_print_start import FULL_CHANGE, SHORT_CHANGE, TOOL_CHANGE_PROFILES, PrintStart
from .inventure_tools_core import LOGICAL_EXTRUDERS, e_inverted
from .inventure_travel import xy_travel_speed, z_lift_speed

MODEL_SHA256 = '2a1abdfb72a5aaf5190f5e7565eaef7b80d0c5ef7346832c36f28284953852f1'
T0_ORIGIN = (0., 0., 0.)


class ModelTools:
    enabled = True

    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.reference = self.bound_tool = self.file = None
        self.running = False
        self.xy_reference = ()
        self.origin = list(T0_ORIGIN)
        self.offsets = (T0_ORIGIN, None)
        self.offset_snapshot = None
        self.phase = 'idle'
        self.feed = {}
        self.first_path = set()
        self.parked_retraction = [0., 0.]
        self.print_start = PrintStart(self)
        self.printer.register_event_handler('klippy:connect', self.connect)
        self.printer.register_event_handler('inventure:print_transport_report', self.feed_report)
        self.gcode.register_command('INVENTURE_MODEL_FEED_STATUS', self.cmd_feed_status,
                                    when_not_ready=True, desc='Show PLA model cassette top-up results')
        for name, func in [('INVENTURE_MODEL_PREPARE', self.prepare),
                           ('INVENTURE_MODEL_BIN', self.bin), ('INVENTURE_MODEL_FINISH', self.finish),
                           ('T0', self.t0), ('T1', self.t1)]:
            self.gcode.register_command(name, func, desc='Inventure dual PLA model trial')

    def connect(self):
        obj = self.printer.lookup_object
        self.home = obj('inventure_native_z')
        self.board = obj('inventure_mcu')
        self.operator_settings = self.board.operator_settings
        self.jam = self.board.filament_jam
        # R30 keeps its native coordinates and the binding of the print nozzle.
        previous_start = self.jam._start
        def on_filament_event(event):
            if self.file is not None and self.sd.current_file is self.file:
                if event['reason'] == 'REPLACE_FILAMENT':
                    self.gcode.run_script_from_command('M600')
                    return
                if self.print_pause.filament_event(event):
                    return
                detail = event.get('detail') or event.get('evidence') or event.get('trigger')
                self.abort('Filament monitor %s %s %s' %
                           (event['tool'], event['reason'], detail or ''))
                return
            return previous_start(event)
        self.jam._start = on_filament_event
        self.sd = obj('virtual_sdcard')
        self.head = obj('toolhead')
        self.gm = obj('gcode_move')
        self.mesh = obj('inventure_pad_mesh', None)
        self.offset_store = obj('inventure_nozzle_offsets')
        self.shared = obj('extruder_stepper shared_e').extruder_stepper
        self.tools = [obj(name) for name in LOGICAL_EXTRUDERS]
        self.print_start.connect()
        self.print_pause = PrintPause(self)
        self.manual_extrusion = ManualExtrusion(self)
        self.hotend_maintenance = HotendMaintenance(self)
        self.print_thermal = obj('inventure_print_thermal')
        self.print_thermal.bind(self)
        for tool, ex in enumerate(self.tools):
            original = ex.check_move
            def guarded(move, idx, original=original, tool=tool):
                if (self.manual_extrusion.owns_move(tool, move)
                        or self.hotend_maintenance.owns_extrusion(tool, move)):
                    return original(move, idx)
                if ((not any(move.axes_d[:2]) or move.axes_r[idx] < 0.)
                        and abs(move.axes_d[idx]) > PRINT_DISTANCE):
                    raise self.printer.command_error('R30 print extrusion or retract exceeds 5 mm')
                self.require_binding()
                if self.print_pause.owns_extrusion(tool):
                    original(move, idx)
                    move.limit_speed(10. / abs(move.axes_r[idx]), move.accel)
                    return
                self.check(self.bound_tool == tool and self.sd.is_cmd_from_sd()
                           and self.sd.is_active() and not self.sd.must_pause_work
                           and self.sd.current_file is self.file, 'E outside the selected model')
                raw = self.inputs()
                name = 'T%d' % tool
                self.check(self.print_inlet_allowed(raw, tool) and self.jam.monitor.source(name)
                           in ('EXTERNAL','CASSETTE'), 'Filament source or presence lost')
                if self.jam.monitor.source(name) == 'CASSETTE':
                    row = self.jam.monitor.reports[tool]
                    self.check(self.jam.monitor.owned_tool == name and row and row['mode'] == 1
                               and row['live'] and not row['fault'] and
                               0 <= self.printer.get_reactor().monotonic()-row['received'] < .75,
                               'Cassette demand feed unavailable')
                self.check(self.jam.monitor.print_tool == 'T%d' % tool
                           and not self.jam.active and not self.jam.monitor.latched,
                           'Filament supervision is unavailable')
                original(move, idx)
                # Limit E to the 9600 step/s of this R30 configuration,
                # including when Orca combines E with a faster XY move.
                move.limit_speed(10. / abs(move.axes_r[idx]), move.accel)
                if (tool not in self.first_path and move.axes_d[idx] > 0
                        and self.phase == 'T%d printing' % tool and any(move.axes_d[:2])):
                    self.first_path.add(tool)
                    logging.info('Inventure T%d first depositing move: XYZ=%s E=%.5f, feed=%s',
                                 tool, move.end_pos[:3], move.axes_d[idx], self.feed_status()['tools']['T%d' % tool])
            ex.check_move = guarded

    def feed_report(self, tool, row):
        if (self.file is None or self.sd.current_file is not self.file
                or self.bound_tool != tool or self.jam.monitor.owned_tool != 'T%d' % tool
                or not row['live'] or row['mode'] not in (0, 1)):
            return
        counters = ('starts', 'pulses', 'forward', 'reverse')
        sample = self.feed.setdefault(tool, dict(
            baseline={key: row[key] for key in counters}, seen_auto=False, demand_seen=False))
        try:
            counts = {key: delta32(row[key], sample['baseline'][key]) for key in counters}
        except ValueError:
            # The monitor owns validation of the running job. A discontinuous
            # diagnostic counter must never be reported as successful feeding.
            sample['counter_error'] = True
            return
        previous_starts = sample.get('starts', 0)
        sample.update(counts, a=row['a'], b=row['b'], mode=row['mode'],
                      running=row['running'], fault=row['fault'], received=row['received'])
        if row['mode'] == 1:
            sample['seen_auto'] = True
            sample['demand_seen'] |= bool(row['b'] or counts['starts'])
        if counts['starts'] > previous_starts:
            logging.info('Inventure model cassette T%d top-up: starts=%d B=%d pulses=%d E_steps=%d fault=%d',
                         tool, counts['starts'], row['b'], counts['pulses'], counts['forward'], row['fault'])

    def feed_status(self):
        now = self.printer.get_reactor().monotonic()
        result = {}
        for tool in (0, 1):
            name = 'T%d' % tool
            source = self.jam.monitor.source(name) if hasattr(self, 'jam') else None
            sample = self.feed.get(tool, {})
            report = {key: sample[key] for key in ('a', 'b', 'mode', 'running', 'fault',
                      'seen_auto', 'demand_seen', 'starts', 'pulses', 'forward', 'reverse',
                      'counter_error') if key in sample}
            if 'received' in sample:
                report['age_s'] = round(now - sample['received'], 3)
            result[name] = dict(report, source=source)
        return dict(phase=self.phase, tools=result)

    def cmd_feed_status(self, gcmd):
        gcmd.respond_info('INVENTURE_MODEL_FEED ' + json.dumps(self.feed_status(), sort_keys=True))

    def check(self, ok, reason):
        if not ok:
            raise self.printer.command_error(reason)

    def cmd_select(self, gcmd):
        self.manual_extrusion.select(gcmd.get_int('TOOL', minval=0, maxval=1))

    def inputs(self):
        b = self.board
        received, status_received = b.inputs_received, b.status_received
        raw = b.inputs.get('raw', {})
        now = self.printer.get_reactor().monotonic()
        self.check(b.connected and received is not None and 0 <= now-received < .75
                   and status_received is not None and 0 <= now-status_received < .75
                   and b.status.get('armed') and not b.status.get('fault'), 'Stale or unarmed MCU')
        self.check(raw.get('tray') == raw.get('bin') == 0 and raw.get('nozzle_contact') == 1,
                   'Check tray, waste bin and nozzle contact')
        return raw

    def print_inlet_allowed(self, raw, tool, *, confirm_cassette=False):
        name = 'T%d' % tool
        cassette = confirm_cassette and self.jam.monitor.source(name) == 'CASSETTE'
        return self.operator_settings.inlet_allowed(raw.get(name.lower() + '_a'), confirm_cassette=cassette)

    def reference_valid(self):
        transform = self.gm.move_transform
        mesh = self.mesh
        return (self.reference is not None and self.home.last_result is self.reference
                and self.reference.get('coordinate_saved') and self.reference.get('terminal') == 'done'
                and len(self.xy_reference) == 2 and all(self.home.xy_references.get(a) is ref
                    for a,ref in zip('XY',self.xy_reference))
                and self.head.get_kinematics().get_status(0.)['homed_axes'] == 'xyz'
                and (transform is None or (mesh is not None and transform is mesh.bed and mesh.applied is not None
                      and self.file is not None and self.file is self.sd.current_file))
                and not self.printer.is_shutdown())

    def require_binding(self):
        t = self.bound_tool
        self.check(t in (0, 1) and self.reference_valid() and self.head.get_extruder() is self.tools[t]
                   and self.shared.motion_queue == LOGICAL_EXTRUDERS[t]
                   and self.shared.stepper.get_dir_inverted()[0] == e_inverted(t)
                   and list(self.gm.homing_position[:3]) == self.origin, 'Home or tool binding lost')

    def input_sources(self):
        return {t:self.jam.monitor.source(t) for t in ('T0','T1')}

    def validate_sources(self, required):
        shift, source, revision = self.offset_store.for_print(required)
        self.offsets = (T0_ORIGIN, shift)
        self.offset_snapshot = dict(source=source, revision=revision, t1_carriage_mm=shift)
        sources = self.input_sources()
        for tool in required:
            name = 'T%d' % tool
            self.check(sources[name] in ('CASSETTE', 'EXTERNAL'),
                       'Set INVENTURE_JAM_SOURCE TOOL=%s SOURCE=CASSETTE or EXTERNAL' % name)

    def prepare(self, gcmd):
        try:
            self.validate_sources((0, 1))
            self.print_thermal.require_sensor()
            self.print_thermal.cancel_end('new_print')
            self.print_thermal.select_materials((0, 1))
        except (OSError, ValueError) as exc:
            raise gcmd.error(str(exc)) from exc
        self.home_for_print()
        gcmd.respond_info('Home confirmed T0. Start the dual PLA coupon in Fluidd.')

    def home_for_print(self):
        from .inventure_fluidd import require_idle
        require_idle(self.board)
        self.check(self.gm.move_transform is None, 'Model requires the native coordinate frame')
        if self.file is not None:
            self.head.wait_moves()
            self.shared.sync_to_extruder(None)
            self.jam.monitor.reset()
            self.check(self.gm.homing_position[:3] == self.origin, 'Unexpected tool offset after cancel')
            self.gcode.run_script_from_command('SET_GCODE_OFFSET X=0 Y=0 Z=0 MOVE=0')
            self.file = self.bound_tool = self.reference = None
            self.origin = list(T0_ORIGIN)
        self.check(all(v == 0 for v in self.gm.homing_position[:3]), 'Reset tool offsets before Home')
        self.bound_tool = self.reference = None
        self.shared.sync_to_extruder(None)
        self.gcode.run_script_from_command('G28')
        self.reference = self.home.last_result
        self.xy_reference = tuple(self.home.xy_references[a] for a in 'XY' if a in self.home.xy_references)
        self.check(self.reference_valid(), 'Operator Home did not finish T0 and XYZ')
        self.home._require_native()
        self.origin = list(T0_ORIGIN)
        self.feed.clear()
        self.first_path.clear()
        self.phase = 'prepared'

    def bind(self, t):
        status = self.gm.get_status(self.printer.get_reactor().monotonic())
        logical_e, factor = status['gcode_position'][3], status['extrude_factor']
        self.shared.stepper.set_dir_inverted(e_inverted(t))
        self.head.set_extruder(self.tools[t], self.tools[t].last_position)
        self.printer.send_event('extruder:activate_extruder')
        self.shared.sync_to_extruder(LOGICAL_EXTRUDERS[t])
        self.gm.extrude_factor = factor
        if self.mesh is not None:
            self.mesh.tool_offset(self.origin)
        self.gm.reset_last_position()
        self.gm.base_position[3] = self.head.get_position()[3] - logical_e * factor
        self.bound_tool = t

    def live(self):
        self.check(self.reference_valid() and self.sd.current_file is self.file and self.sd.is_active()
                   and not self.sd.must_pause_work and not self.jam.active, 'Model interrupted')
        self.inputs()

    def move(self, xyz, speed, extra=0., service=False, *, guard=None):
        check = self.live if guard is None else guard
        check()
        kin = self.head.get_kinematics()
        pos = self.head.get_position()
        for i, val in enumerate(xyz):
            if val is not None:
                pos[i] = val
        pos[3] += extra
        if service:
            self.check(0 <= pos[0] <= 155 and 0 <= pos[1] <= 155 and pos[2] >= 19.,
                       'Outside selector service path')
            # Change limits only inside the synchronous kinematic check. The
            # planner may yield after that check with ordinary limits restored.
            original = kin.check_move
            def check_leg(move):
                if tuple(pos) != move.end_pos:
                    return original(move)
                kin.check_move = original
                low_x, low_y = kin.limits[:2]
                self.check(all(lo <= hi for lo,hi in (low_x,low_y)), 'Lost XY reference')
                try:
                    for i,(lo,hi) in enumerate((low_x,low_y)):
                        kin.limits[i] = min(lo,pos[i]), max(hi,pos[i])
                    return original(move)
                finally:
                    kin.limits[:2] = [low_x,low_y]
            kin.check_move = check_leg
            try:
                self.head.move(pos,speed)
            finally:
                kin.check_move = original
        else:
            self.head.move(pos,speed)
        self.head.wait_moves()
        self.gm.reset_last_position()
        check()

    def geometry(self, t):
        return parameters({'TOOL':'T%d' % t, 'SPEED_PROFILE':'OEM'},
                          self.board.procedure_profiles, 'CLEAN', max_target=310.)

    def route(self, actions):
        # Interpret the existing factory subprogram solely as a route builder.
        # These placeholders are for geometry calculation, never hardware evidence.
        # Only unconditional selector and purge/clean programs are supported.
        unused_snapshot = dict(a=0,b=0,pulses=0,starts=0,pulse_age_ms=0,fault=0)
        reply = None
        moves = []
        while True:
            try:
                action = actions.send(reply)
            except StopIteration:
                return moves
            kind = action['kind']
            if kind == 'move':
                moves.append(action)
            elif kind == 'mode':
                self.check(action['mode'] == 0, 'Unexpected selector feeder demand')
            elif kind not in ('module','phase'):
                raise self.printer.command_error('Unsupported factory action '+kind)
            reply = unused_snapshot

    def follow(self, legs, max_speed, allow_e, *, guard=None):
        for leg in legs:
            self.check(not leg['e'] or allow_e, 'Unexpected extrusion during selection')
            self.move((leg['x'],leg['y']),min(max_speed,leg['speed']),leg['e'],service=True,guard=guard)

    def select_tool(self, tool, program, *, bin_only=False, follow=None, apply_offset=True):
        offset = self.offsets[tool] if apply_offset else self.origin
        self.check(offset is not None, 'T1 nozzle offset is unavailable from the MCU')
        self.jam.monitor.stop_recovery()
        self.running = True
        self.bound_tool = None
        try:
            self.shared.sync_to_extruder(None)
            route = program.position_bin() if bin_only else program.select_tool()
            follow = self.follow if follow is None else follow
            follow(self.route(route), 20., False)
            self.origin = list(offset)
            self.gcode.run_script_from_command('SET_GCODE_OFFSET X=%s Y=%s Z=%s MOVE=0' % tuple(self.origin))
            self.bind(tool)
        finally:
            self.running = False

    def bin(self, gcmd):
        self.check(self.reference_valid() and self.file is None and self.sd.is_cmd_from_sd(),
                   'Run INVENTURE_MODEL_PREPARE before starting the coupon')
        job = self.sd.current_file
        self.check(job is not None and Path(job.name).name == 'Inventure_R30_PLA_Dual.gcode',
                   'Unexpected model file')
        self.check(sha256(Path(job.name).read_bytes()).hexdigest() == MODEL_SHA256,
                   'Expected the released PLA coupon')
        try:
            self.begin_at_bin(job)
        except Exception as exc:
            self.abort(str(exc))
            raise gcmd.error(str(exc)) from exc

    def begin_at_bin(self, job):
        self.check(self.file is None, 'Another model already owns the toolhead')
        self.file = job
        self.phase = 'position_bin'
        self.live()
        self.entry = self.head.get_position()[:3]
        self.check(self.gm.base_position[:3] == self.origin == self.gm.homing_position[:3],
                   'Unexpected XYZ origin')
        p = self.geometry(0)
        self.move((None,None,max(20.,self.entry[2])),z_lift_speed(self.printer))
        self.move((p['center_x'],p['center_y']),xy_travel_speed(self.printer),service=True)

    def _extrude_at_bin(self, distance, speed):
        # All parts still go through the ordinary selected-tool extrusion
        # guard, including the native cassette reports and its 5 mm limit.
        remaining = abs(distance)
        while remaining:
            part = min(PRINT_DISTANCE - 1., remaining)
            self.move((None, None), speed, part if distance > 0. else -part, service=True)
            remaining -= part

    def change(self, gcmd, t, mode=0, *, prime_xy=None):
        self.check(self.sd.is_cmd_from_sd() and self.sd.current_file is not None,
                   'Start the model from Fluidd')
        self.check(self.reference_valid(), 'Run INVENTURE_MODEL_PREPARE first')
        self.check(self.file is self.sd.current_file, 'Start with PRINT_START or the model bin')
        if self.print_start.file is self.file and self.print_start.plan is not None:
            self.check(t in self.print_start.plan.tools, 'T%d was not declared by PRINT_START' % t)
        else:
            self.check(mode == 0, 'Use PRINT_START before a P1 or P2 tool change')
            self.check(self.bound_tool is not None or t == 0, 'Start the dual coupon with T0')
        try:
            self.live()
            if self.bound_tool != t:
                self.phase = 'T%d select' % t
            self.head.wait_moves()
            self.home._require_native()
            self.board._fresh_inputs()
            self.live()
            self.check(self.gm.homing_position[:3] == self.origin and self.gm.base_position[:3] == self.origin,
                       'Trial requires the original work coordinate system')
            p = self.geometry(t)
            self.check(all(abs(r.get_homing_info().position_endstop) < 1e-6
                           for r in self.home.kin.rails[:2]), 'Unexpected R30 XY endstop frame')
            last = self.bound_tool
            profile = TOOL_CHANGE_PROFILES[mode]
            if last is not None:
                self.require_binding()
                if last == t:
                    return
                if not profile.retract:
                    self.print_start.end_inventory()
            current = self.entry if last is None else self.head.get_position()[:3]
            offset = self.offsets[t]
            self.check(offset is not None, 'T1 nozzle offset is unavailable from the MCU')
            dest = [v + n - o for v,n,o in zip(current, offset, self.origin)]
            if prime_xy is not None:
                # Exit the bin at selector clearance directly above the verified line.
                handoff = [v + n for v, n in zip(self.entry, offset)]
                self.check(all(lo <= v <= hi for v, (lo, hi) in zip(handoff, self.home.kin.limits)),
                           'Print entry outside print area')
                dest = [prime_xy[0] + offset[0], prime_xy[1] + offset[1], handoff[2]]
            limits = self.home.kin.limits
            self.check(all(lo <= v <= hi for v,(lo,hi) in zip(dest, limits)), 'Return outside print area')
            self.check(self.tools[t].get_heater().can_extrude, 'Heat T%d before tool change' % t)
            if profile.retract:
                self.check(last is not None and self.tools[last].get_heater().can_extrude,
                           'Keep the printing nozzle hot for tool-change retraction')
                door = self.board._door_policy_query()
                self.check(not door['reject'] and (not door['enabled']
                             or door['front_door_closed'] and door['lid_closed']),
                           'Close the front door and top cover while Door lock is enabled')
                gcmd.respond_info('Tool change | T%d to T%d | %s' %
                                  (last, t, 'short' if mode == SHORT_CHANGE else 'full'))
            logical_e = self.gm.get_status(self.printer.get_reactor().monotonic())['gcode_position'][3]
            self.move((None,None,max(20., current[2]+3.,dest[2]+3.)), z_lift_speed(self.printer))
            fan = self.printer.lookup_object('inventure_print_fan', None) if mode == FULL_CHANGE else None
            fan_speed = fan.requested if fan is not None else 0.
            if fan_speed:
                fan.stop()
            if profile.retract:
                outgoing = FactoryProgram(self.geometry(last), 'CLEAN')
                self.follow(self.route(outgoing.position_bin()),20.,False)
                self._extrude_at_bin(-profile.retract, profile.speed)
                self.print_start.end_inventory()
                self.parked_retraction[last] = profile.retract
            program = FactoryProgram(p, 'CLEAN')
            self.select_tool(t, program, bin_only=last is None and t == 0)
            self.phase = 'T%d cassette supervision' % t
            # Wait for the existing R30 print supervisor to select the MCU channel.
            reactor = self.printer.get_reactor()
            deadline = reactor.monotonic() + 4.
            name = 'T%d' % t
            while (self.jam.monitor.print_tool != name or
                   (self.jam.monitor.source(name)=='CASSETTE' and
                    (self.jam.monitor.owned_tool != name or not self.jam.monitor.reports[t]
                     or self.jam.monitor.reports[t]['mode'] != 1))):
                self.live()
                self.check(reactor.monotonic() < deadline, 'Filament supervision did not start')
                reactor.pause(reactor.monotonic()+.05)
            self.phase = 'T%d purge and wipe' % t
            self.print_start.begin_inventory(t, self.jam.monitor.reports[t])
            self._extrude_at_bin(profile.refill(t, self.parked_retraction[t]), profile.speed)
            if mode == SHORT_CHANGE:
                self._extrude_at_bin(profile.purge[t], 10.)
                self.head.dwell(profile.settle)
                self.head.wait_moves()
                self.follow(self.route(program.clean()),15.,False)
            else:
                self.follow(self.route(program.purge(profile.purge[t],clean=True)),15.,True)
            self.follow(self.route(program.return_to_bin()),20.,False)
            self._extrude_at_bin(-profile.final_retract[t], 10.)
            self.parked_retraction[t] = 0.
            self.move(dest[:2],xy_travel_speed(self.printer))
            if prime_xy is None:
                self.move((None,None,dest[2]),z_lift_speed(self.printer))
            self.gm.base_position[3] = self.head.get_position()[3] - logical_e * self.gm.extrude_factor
            if fan_speed:
                self.gcode.run_script_from_command('M106 S%g' % (fan_speed * 255.))
            self.phase = 'T%d printing' % t
        except Exception as exc:
            self.abort(str(exc))
            raise gcmd.error(str(exc)) from exc

    def abort(self, reason):
        if self.printer.is_shutdown():
            return
        logging.error('Inventure model stopped at %s: %s; filament data %s',
                      self.phase, reason, self.feed_status())
        self.bound_tool = self.reference = None
        self.running = False
        self.printer.invoke_shutdown('Inventure model aborted at %s: %s' % (self.phase, reason))

    def t0(self, gcmd):
        self.change(gcmd, 0, gcmd.get_int('P', 0, minval=0, maxval=2))

    def t1(self, gcmd):
        self.change(gcmd, 1, gcmd.get_int('P', 0, minval=0, maxval=2))

    def outputs_off(self):
        self.gcode.run_script_from_command('TURN_OFF_HEATERS')
        print_fan = self.printer.lookup_object('inventure_print_fan', None)
        if print_fan is not None:
            print_fan.stop()
        elif self.printer.lookup_object('fan', None) is not None:
            self.gcode.run_script_from_command('M107')

    def park_finished_job(self, *, lower_to_z_max=False):
        """Lower the platform before using the accepted bin route."""
        try:
            def guard():
                self.require_binding()
                self.inputs()

            self.home._require_native()
            self.board._fresh_inputs()
            guard()
            door = self.board._door_policy_query()
            self.check(not door['reject'] and (not door['enabled']
                         or door['front_door_closed'] and door['lid_closed']),
                       'Close the front door and top cover while Door lock is enabled')
            x, y, z = self.head.get_position()[:3]
            low, high = self.head.get_kinematics().limits[2]
            clearance = max(20., z + 5.)
            if lower_to_z_max:
                self.check(low <= z <= high, 'Current Z is outside native travel limits')
                self.move((None, None, high), z_lift_speed(self.printer), guard=guard)
                self.gcode.respond_info('Inventure | Platform at Z max %.3f mm' % high)
            self.check(low <= clearance <= high, 'Insufficient Z clearance to park')
            program = FactoryProgram(self.geometry(self.bound_tool), 'CLEAN')
            program.xy = (x, y)
            if not lower_to_z_max:
                self.move((None, None, clearance), z_lift_speed(self.printer), guard=guard)
            self.follow(self.route(program.park()), 20., False, guard=guard)
        except (ValueError, self.printer.command_error) as exc:
            self.gcode.respond_info('Inventure | Park skipped or stopped: '+str(exc))
        else:
            self.gcode.respond_info('Inventure | Parked over the waste bin')

    def close_job(self, phase):
        self.phase = phase
        self.print_thermal.clear_hold()
        self.print_start.reset()
        try:
            self.jam.monitor.reset()
        finally:
            self.bound_tool = self.reference = self.file = None
            self.running = False
            if not self.printer.is_shutdown():
                self.shared.sync_to_extruder(None)
                self.gm.reset_last_position()
                if self.origin != list(T0_ORIGIN):
                    self.gcode.run_script_from_command('SET_GCODE_OFFSET X=0 Y=0 Z=0 MOVE=0')
            self.origin = list(T0_ORIGIN)

    def finish(self, gcmd):
        self.require_binding()
        self.check(self.sd.current_file is self.file and self.sd.is_cmd_from_sd(), 'No active trial')
        job = self.file
        targets = self.print_thermal.chamber_targets()
        self.phase = 'finishing'
        try:
            self.head.wait_moves()
            self.outputs_off()
            self.print_start.end_inventory()
            self.jam.monitor.stop_recovery()
            self.park_finished_job(lower_to_z_max=True)
        finally:
            self.close_job('finished')
        self.print_thermal.arm_end(job, targets)
        self.cmd_feed_status(gcmd)

    def get_status(self, now):
        return dict(bound_tool=self.bound_tool, running=self.running, prepared=self.reference_valid()
                    if self.reference is not None else False, phase=self.phase,
                    pause=self.print_pause.status() if hasattr(self, 'print_pause') else {'phase': 'idle'},
                    hotend_maintenance=self.hotend_maintenance.status() if hasattr(self, 'hotend_maintenance') else None,
                    nozzle_offsets=self.offset_snapshot, cassette_feed=self.feed_status()['tools'])

def load_config(config):
    return ModelTools(config)
