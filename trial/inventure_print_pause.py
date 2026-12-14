# SPDX-License-Identifier: GPL-3.0-or-later
"""Pause the R30 virtual SD job without releasing its native XYZ reference."""
from copy import deepcopy
from dataclasses import dataclass, field
import json
import logging
import math
from uuid import uuid4

from greenlet import getcurrent

from .inventure_cartridge_rfid import (ACCEPT_USED, HEAT_OPERATIONS, cassette_reader,
                                      load_stock_reserve, review_rows, tag_label)
from .inventure_factory_core import FactoryProgram, FactoryError
from .inventure_filament_core import SPOOL_SPEED
from .inventure_jam_motion import JamMotion
from .inventure_travel import xy_travel_speed, z_lift_speed
from .inventure_print_start import TOOLS, gcode_line
from .inventure_print_thermal import ReheatInterrupted
from .inventure_spool_load import (LOAD_MM, UNLOAD_MM, main_temperature,
                                   material_result_view, temperature_options)


MATERIAL_TIMEOUT = 600.
MATERIAL_EXPIRED = 'Filament service timed out'
CASSETTE_RELOAD_BLOCKED = 'Clear the filament path before retrying'
CASSETTE_LOAD_ERRORS = {
    'l1_budget_exhausted': 'Load reached the travel limit before confirming transport',
    'l2_a_timeout': 'No filament detected at the inlet',
    'l3_no_transport': 'No filament movement detected during load',
    'l4_starts_missing': 'Automatic cassette feeder did not confirm load',
    'l4_starts_missing_fallback_completed': 'Automatic feed failed and the unload cycle finished',
}


@dataclass
class MaterialOperation:
    tool: int
    source: str
    action: str
    temperature: float
    distance: float = 0.
    prompt: str = 'working'
    cancelled: bool = False
    deadline: float = 0.
    previous_source: str | None = None
    cassette_params: dict | None = None
    rfid_tag: object | None = None
    purge_steps: int = 0
    automatic: bool = False
    operator_target: float | None = None
    explicit_temperature: bool = False


@dataclass
class PausedPrint:
    file: object
    print_tool: int
    targets: tuple
    token: str = field(default_factory=lambda: uuid4().hex)
    phase: str = 'parking'
    message: str = 'Pausing and parking over the waste bin'
    saved_state: dict = field(default_factory=dict)
    file_position: int = 0
    position: tuple = ()
    expected: tuple = ()
    limits: tuple = ()
    tool: int = -1
    params: dict = field(default_factory=dict)
    entered: bool = False
    retracted: float = 0.
    filament_message: str = ''
    change_tool: int | None = None
    needs_flow: set = field(default_factory=set)
    failed_cassette_loads: set = field(default_factory=set)
    material: MaterialOperation | None = None
    nozzle_reference_changed: bool = False
    reload_identity: str | None = None
    automatic_return: bool = False


class MaterialCancelled(Exception):
    pass


class PrintPause(JamMotion):
    # The R30 frame replaces P04's coordinate adapter. Cassette reload(),
    # including its sensor windows and feeder modes, remains shared.
    def __init__(self, tools):
        super().__init__(tools.board)
        self.tools = tools
        self.sd, self.head, self.gm = tools.sd, tools.head, tools.gm
        self.gcode = tools.gcode
        self.klipper_pause = self._need('pause_resume')
        self.monitor = tools.jam.monitor
        self.heaters = tuple(extruder.get_heater() for extruder in tools.tools)
        self.material_timer = self.reactor.register_timer(self._material_timeout)
        self.busy = False
        self.worker = self.extrusion_caller = None
        self.manual_e_restore = None
        self.resuming_file = None
        self.pending_filament = None
        self.sd.before_r30_line = self.before_sd_line
        self.original_pause = self._replace('PAUSE', self.cmd_pause)
        self.original_resume = self._replace('RESUME', self.cmd_resume)
        self.original_cancel = self._replace('CANCEL_PRINT', self.cmd_cancel)
        self.original_clear = self._replace('CLEAR_PAUSE', self.cmd_clear)
        self.original_m25 = self._replace('M25', self.cmd_m25)
        self.original_m24 = self._replace('M24', self.cmd_m24)
        self.original_m600 = self._replace('M600', self.cmd_m600, add=True)
        self.original_stop = self._replace('INVENTURE_STOP', self.cmd_stop)
        self.original_filament_jam = self._replace('INVENTURE_FILAMENT_JAM', self.cmd_filament_jam)
        self._protect_motion()
        self.gcode.register_command('INVENTURE_PAUSE_MATERIAL', self.cmd_material,
                                    desc='Inspect paused print or open filament service')
        previous_resume = self.sd.do_resume
        previous_poll = self.monitor.poll

        def resume():
            if self.context is not None and self.resume_caller is not getcurrent():
                raise self.gcode.error('Use RESUME to restore the parked print')
            if self.context is None and self.busy:
                raise self.gcode.error('Wait for the cancelled print service to stop')
            return previous_resume()

        def poll(eventtime):
            if self.context is not None:
                return None
            if (self.resuming_file is self.sd.current_file and self.resuming_file is not None
                    and self.sd.is_active() and self.sd.print_stats.state == 'paused'):
                # do_resume has scheduled the SD worker. Only that worker may
                # advance print_stats to printing. Keep the prepared AUTO lease.
                return None
            self.resuming_file = None
            return previous_poll(eventtime)

        self.sd.do_resume = resume
        self.monitor.poll = poll
        for event in ('virtual_sdcard:reset_file', 'klippy:shutdown', 'klippy:disconnect'):
            self.printer.register_event_handler(event, self._clear)

    def _replace(self, name, command, *, add=False):
        when_not_ready = name in self.gcode.base_gcode_handlers
        previous = self.gcode.register_command(name, None)
        if previous is not None or add:
            def checked(gcmd):
                try:
                    return command(gcmd)
                except (ValueError, OSError) as exc:
                    raise gcmd.error(str(exc)) from exc
            self.gcode.register_command(name, checked, when_not_ready=when_not_ready,
                                        desc='Inventure R30 ' + name)
        return previous

    def _protect_motion(self):
        def protect(name, command, *, heat=False):
            def guarded(gcmd):
                hotend = self.tools.hotend_maintenance
                hotend_worker = hotend.owns_worker()
                if hotend.run is not None and not hotend_worker:
                    raise gcmd.error('Hotend maintenance is active')
                if not hotend_worker and name in ('G0', 'G1', 'G28', 'FORCE_MOVE',
                                                  'RESTORE_GCODE_STATE', 'M23', 'SDCARD_PRINT_FILE'):
                    if hotend.refit_needed is not None:
                        raise gcmd.error('Refit the nozzle and confirm before moving the printer')
                    try:
                        covers_closed = hotend.covers_reclosed()
                    except (ValueError, OSError) as exc:
                        raise gcmd.error(str(exc)) from exc
                    if not covers_closed:
                        raise gcmd.error('Close the front door and lid after hotend maintenance')
                if heat:
                    return command(gcmd)
                if (name == 'RESTORE_GCODE_STATE' and self.context is not None
                        and gcmd.get('NAME', '') == '_ui_retract'
                        and not gcmd.get_int('MOVE', 0)
                        and self.manual_e_restore == self.context.token):
                    self.manual_e_restore = None
                    return command(gcmd)
                if self.context is not None and self.worker is not getcurrent() and not hotend_worker:
                    raise gcmd.error('Print parked. Use filament service, RESUME or CANCEL_PRINT')
                if name == 'SDCARD_PRINT_FILE' and self.tools.print_start.pending:
                    raise gcmd.error('PRINT_START is already preparing a file')
                if self.tools.print_start.chamber_heating:
                    raise gcmd.error('Chamber preheat in progress. Cancel the file first.')
                return command(gcmd)
            return guarded

        for name in ('G0', 'G1', 'G28', 'G92', 'SET_GCODE_OFFSET', 'SET_KINEMATIC_POSITION',
                     'FORCE_MOVE', 'SET_STEPPER_ENABLE', 'RESTORE_GCODE_STATE', 'SYNC_EXTRUDER_MOTION',
                     'SET_EXTRUDER_ROTATION_DISTANCE', 'ACTIVATE_EXTRUDER',
                     'M23', 'M26', 'M191', 'SDCARD_PRINT_FILE', 'SDCARD_RESET_FILE'):
            previous = self.gcode.register_command(name, None)
            if previous is not None:
                self.gcode.register_command(name, protect(name, previous))
        for name in ('SET_HEATER_TEMPERATURE', 'M104', 'M109', 'M141'):
            previous = self.gcode.register_command(name, None)
            if previous is not None:
                self.gcode.register_command(name, protect(name, previous, heat=True))
        def hold_drives(command):
            def guarded(gcmd):
                if self.tools.hotend_maintenance.run is not None:
                    return gcmd.respond_info('Inventure | Holding hotend service position. Cancel maintenance first.')
                if self.context is not None:
                    return gcmd.respond_info('Inventure | Holding the paused position. Cancel the file to disable drives.')
                return command(gcmd)
            return guarded

        for name in ('M18', 'M84'):
            previous = self.gcode.register_command(name, None)
            if previous is not None:
                self.gcode.register_command(name, hold_drives(previous))

    def _show_state(self, ctx, phase, message):
        ctx.phase, ctx.message = phase, message
        self.gcode.respond_info('Inventure pause | ' + message)
        menu = self.board.zortrax
        if (self.tools.print_thermal.holds(ctx) and menu.active is None and menu._native_job()[2] == 'paused'
                and (menu.view is None or menu.view.kind == 'job' or menu.view.data.get('print_pause') == ctx.token)):
            menu._job_view()
            menu.menu_dialog_requested = phase != 'returning'
            menu._sync_menu_dialog()
        elif ctx.filament_message and (phase in ('parking', 'failed') or phase == 'paused' and not ctx.entered):
            title = 'T%d cassette recovery' % ctx.print_tool if ctx.reload_identity else ctx.filament_message
            self._view(menu, ctx, title, [(message, None),
                       ('Back to print', ('request', dict(action='job_info')))])
        elif (menu.active is None and (menu.view is None or menu.view.kind == 'job')
                and menu._native_job()[2] == 'paused'):
            menu._job_view()
        self.printer.send_event('inventure:procedure_display')

    def _close_view(self, ctx):
        menu = self.board.zortrax
        if menu.view is not None and menu.view.data.get('print_pause') == ctx.token:
            menu.view = None
            menu._close_menu_dialog()
            menu.menu_dialog_requested = False
            menu._wake()

    def _clear(self, *args):
        self.resuming_file = None
        self.pending_filament = None
        self.manual_e_restore = None
        ctx = self.context
        if ctx is None:
            return
        self.context = None
        self.reactor.update_timer(self.material_timer, self.reactor.NEVER)
        try:
            self._stop_transport(ctx.material)
        except Exception:
            logging.exception('Could not stop the paused print feeder')
        self._close_view(ctx)
        self.printer.send_event('inventure:procedure_display')

    def _guard(self, ctx):
        self.tools.check(self.context is ctx and self.sd.current_file is ctx.file
                         and self.tools.file is ctx.file and not self.sd.is_active()
                         and self.klipper_pause.is_paused and self.klipper_pause.sd_paused
                         and self.sd.file_position == ctx.file_position
                         and self.gm.saved_states.get('PAUSE_STATE') == ctx.saved_state
                         and self.tools.reference_valid()
                         and tuple(self.head.get_kinematics().limits) == ctx.limits,
                         'The original paused file, position reference or G-code state changed')
        if ctx.material is not None:
            if ctx.material.cancelled:
                raise MaterialCancelled()
            self.tools.check(self.reactor.monotonic() < ctx.material.deadline,
                             MATERIAL_EXPIRED)

    def validate(self, ctx):
        self._guard(ctx)
        hotend = self.tools.hotend_maintenance
        self.tools.check(hotend.owns_worker() or hotend.covers_reclosed(),
                         'Close the front door and lid after hotend maintenance')
        if not self.tools.running:
            self.tools.require_binding()
        self.tools.check(tuple(self.head.get_position()) == ctx.expected,
                         'The toolhead moved outside the paused print operation')
        self.tools.home._require_native()
        door = self.board._door_policy_query()
        self.tools.check(not door['reject'] and (not door['enabled']
                         or (door['front_door_closed'] and door['lid_closed'])),
                         'Close the front door and top cover while Door lock is enabled')
        self.board._fresh_inputs()
        self._guard(ctx)
        raw = self.tools.inputs()
        self.tools.print_thermal.check_automatic_covers(ctx, raw)
        if ctx.automatic_return or (ctx.material is not None and ctx.material.automatic):
            self._check_automatic_reload(ctx, raw)
        return raw

    def _check_automatic_reload(self, ctx, raw):
        self.tools.check(raw.get('front_door') == raw.get('lid') == 1,
                         'Close the front door and lid for automatic cassette loading')
        self.tools.print_thermal.before_resume(ctx)

    def owns_extrusion(self, tool):
        return (self.context is not None and self.tools.bound_tool == tool
                and self.extrusion_caller is getcurrent())

    def _point(self, ctx, identifier):
        if identifier != 0:
            raise ValueError('Use the R30 waste-bin service geometry')
        return ctx.params['center_x'], ctx.params['center_y']

    def _raw_xy(self, ctx, x, y):
        return x, y

    def _move(self, ctx, xy=None, z=None, e=0., speed=None, returning=False):
        with self.gcode.get_mutex():
            self._move_locked(ctx, xy, z, e, speed, returning)

    def _move_locked(self, ctx, xy=None, z=None, e=0., speed=None, returning=False):
        self.validate(ctx)
        self.tools.print_thermal.return_guard(ctx)
        if e and not self.heaters[ctx.tool].can_extrude:
            raise FactoryError('Heat the selected nozzle before moving filament')
        x, y = xy if xy is not None else (None, None)
        velocity = speed or 20.
        if xy is not None and not returning:
            velocity = min(20., velocity)
        self.extrusion_caller = getcurrent() if e else None
        try:
            self.tools.move((x, y, z), velocity, e, service=xy is not None and not returning,
                            guard=lambda: self._guard(ctx))
        finally:
            self.extrusion_caller = None
        ctx.expected = tuple(self.head.get_position())

    def _follow(self, ctx, legs, speed, allow_e=False, *, locked=False):
        move = self._move_locked if locked else self._move
        for leg in legs:
            if leg['e'] and not allow_e:
                raise FactoryError('Unexpected extrusion during tool selection')
            move(ctx, xy=(leg['x'], leg['y']), e=leg['e'], speed=min(speed, leg['speed']))

    def _select(self, ctx, tool, params):
        if ctx.tool != tool:
            with self.gcode.get_mutex():
                self.validate(ctx)
                program = FactoryProgram(params, 'CLEAN')
                self.tools.select_tool(tool, program, follow=lambda legs, speed, allow_e:
                                      self._follow(ctx, legs, speed, allow_e, locked=True))
                ctx.expected = tuple(self.head.get_position())
                ctx.tool = tool
        ctx.params = params

    def _park_at_bin(self, ctx):
        program = FactoryProgram(ctx.params, 'CLEAN')
        program.xy = ctx.expected[:2]
        self._follow(ctx, self.tools.route(program.park()), 20.)

    def _enqueue(self, ctx, action):
        self.busy = True

        def run(eventtime):
            self.worker = getcurrent()
            try:
                if self.context is ctx:
                    action(ctx)
            except MaterialCancelled:
                if self.context is ctx:
                    self._end_material(ctx, 'Filament service cancelled', 'stopped')
            except ReheatInterrupted as exc:
                if self.context is ctx:
                    self._show_state(ctx, 'paused', str(exc))
            except Exception as exc:
                if self.context is ctx:
                    logging.exception('Inventure R30 pause')
                    if ctx.material is not None:
                        self._end_material(ctx, str(exc), 'failed')
                    else:
                        self.tools.print_thermal.reheat_failed()
                        try:
                            self._stop_transport(None)
                        except Exception:
                            logging.exception('Could not stop the paused print feeder')
                        for heater in self.heaters:
                            heater.set_temp(0.)
                        self._show_state(ctx, 'failed', str(exc) + '. Cancel this print.')
            finally:
                self.worker = None
                self.busy = False
                self.printer.send_event('inventure:procedure_display')

        self.reactor.register_callback(run)

    def cmd_m25(self, gcmd):
        if self.owns_job():
            return self.cmd_pause(gcmd)
        return self.original_m25(gcmd)

    def cmd_m24(self, gcmd):
        if self.context is not None:
            return self.cmd_resume(gcmd)
        return self.original_m24(gcmd)

    def owns_job(self):
        job = self.sd.current_file
        return job is not None and (job is self.tools.file or job is self.tools.print_start.file)

    def required_tools(self):
        plan = self.tools.print_start.plan
        return plan.tools if plan is not None else (0, 1)

    def can_resume(self, ctx):
        thermal = self.tools.print_thermal
        return (ctx.phase == 'paused' and ctx.material is None
                and self.tools.hotend_maintenance.run is None and not ctx.nozzle_reference_changed
                and (not thermal.holds(ctx) or thermal.cooling_ready(self.reactor.monotonic()))
                and not ctx.needs_flow.intersection(self.required_tools()))

    def request_change(self, tool=None):
        ctx = self.context
        if tool is None:
            tool = ctx.print_tool if ctx is not None else self.tools.bound_tool
        if tool not in self.required_tools():
            raise FactoryError('Select a nozzle used by the current print')
        if ctx is None:
            command = self.gcode.create_gcode_command('PAUSE', 'PAUSE', {})
            return self.cmd_pause(command, change_tool=tool)
        self._material_context()
        if self.busy or ctx.material is not None:
            raise FactoryError('Finish or cancel the current filament operation first')
        ctx.change_tool = tool
        ctx.needs_flow.add(tool)
        return self.open_material(self.board.zortrax, tool=tool)

    def cmd_m600(self, gcmd):
        if not self.owns_job():
            if self.original_m600 is not None:
                return self.original_m600(gcmd)
            raise FactoryError('M600 requires an active Inventure print')
        params = gcmd.get_command_parameters()
        if params.keys() - {'M', 'T'} or params.get('T') not in (None, '0', '1'):
            raise FactoryError('Use M600, M600 T0 or M600 T1')
        tool = int(params['T']) if 'T' in params else None
        return self.request_change(tool)

    def cmd_filament_jam(self, gcmd):
        if (self.owns_job() and not self.tools.printer.is_shutdown()
                and gcmd.get('ACTION', '').upper() == 'EXCHANGE'):
            tool = gcmd.get('TOOL', '').upper()
            if tool not in ('', 'T0', 'T1'):
                raise FactoryError('Select TOOL=T0 or T1')
            return self.request_change(int(tool[1]) if tool else None)
        return self.original_filament_jam(gcmd)

    def filament_event(self, event):
        reason = {'RUNOUT': 'filament runout', 'MATERIAL_MISSING': 'filament missing',
                  'CARTRIDGE_ERROR': 'cartridge error', 'EXTRUDER_JAM': 'extruder jam',
                  'CASSETTE_JAM': 'cassette jam'}.get(event['reason'])
        tool = self.tools.bound_tool
        if (reason is None or tool is None or event['tool'] != 'T%d' % tool
                or self.tools.phase != event['tool']+' printing'
                or self.tools.file is None or self.tools.file is not self.sd.current_file):
            return False
        message = event['tool']+' '+reason
        if self.context is not None:
            if self.context.file is self.tools.file:
                self.context.filament_message = message
                self.context.needs_flow.add(tool)
                return True
            return False
        if self.pending_filament is None:
            identity = None
            evidence = event.get('evidence') or {}
            if (event['reason'] in ('MATERIAL_MISSING', 'CARTRIDGE_ERROR')
                    and event.get('source') == 'CASSETTE' and event.get('trigger') == 'inlet_clear'
                    and evidence.get('a') == evidence.get('fault') == 0):
                reader = cassette_reader(self.printer)
                if reader is not None:
                    identity = reader.print_identity(tool)
            self.pending_filament = (self.tools.file, tool, message, identity)
            logging.info('Inventure filament pause: %s %s', message, event.get('evidence') or event.get('detail'))
        return True

    def before_sd_line(self, line):
        # Called under the G-code mutex, before VirtualSD commits this line.
        # A poll can also report runout while the preceding move is draining.
        tool, job = self.tools.bound_tool, self.tools.file
        if (job is None or job is not self.sd.current_file or tool is None
                or self.tools.phase not in ('T0 printing', 'T1 printing')):
            return False
        code = gcode_line(line).upper()
        selection = TOOLS.fullmatch(code)
        if (self.pending_filament is None and (selection is not None
                or code in ('PRINT_END', 'INVENTURE_MODEL_FINISH'))):
            # A signal from the last queued move still belongs to the printing
            # tool. Settle that move before handing off or releasing the job.
            self.head.wait_moves()
        if self.pending_filament is None and self.board.inputs.get('raw', {}).get('t%d_a' % tool) == 0:
            # The cached inlet can drop one line before the periodic monitor.
            # Use the monitor's normal classification (including transport faults).
            now = self.reactor.monotonic()
            event = self.monitor.poll(now)
            if self.sd.current_file is not job or self.sd.must_pause_work:
                return True
            if event:
                self.tools.jam._start(event)
                if self.printer.is_shutdown():
                    raise self.gcode.error('Filament monitor: '+event['reason'])
            elif not self.tools.print_inlet_allowed(self.tools.inputs(), tool):
                name = 'T%d' % tool
                source = self.monitor.source(name)
                self.tools.check(source in ('CASSETTE', 'EXTERNAL'), 'Unknown filament source for '+name)
                self.filament_event(dict(tool=name, reason='RUNOUT' if source == 'EXTERNAL' else 'MATERIAL_MISSING'))
        now = self.reactor.monotonic()
        thermal_pause = self.tools.print_thermal.monitor_print(now, line)
        if self.pending_filament is None and not thermal_pause:
            if self.tools.print_start.wait_for_nozzle(now, selection):
                return 'wait_for_nozzle'
            return False
        self.cmd_pause(self.gcode.create_gcode_command('PAUSE', 'PAUSE', {}), from_sd=True)
        return True

    def cmd_pause(self, gcmd, change_tool=None, from_sd=False):
        if self.context is not None:
            gcmd.respond_info('The print is already paused')
            return
        if self.tools.file is None or self.tools.file is not self.sd.current_file:
            if self.tools.print_start.pending:
                raise gcmd.error('Wait for PRINT_START or cancel the file')
            return self.original_pause(gcmd)
        self.tools.live()
        self.tools.require_binding()
        thermal = self.tools.print_thermal
        hold = thermal.hold
        targets = hold.nozzles if hold is not None and hold.file is self.sd.current_file else tuple(
            h.target_temp for h in self.heaters)
        ctx = PausedPrint(self.sd.current_file, self.tools.bound_tool, targets)
        if self.pending_filament is not None:
            job, tool, message, identity = self.pending_filament
            self.tools.check(job is ctx.file and tool == ctx.print_tool, 'Filament pause belongs to another job or tool')
            ctx.filament_message = message
            ctx.reload_identity = identity
            ctx.message = ('T%d cassette recovery' % tool if identity else message) + ' - parking over the waste bin'
            ctx.needs_flow.add(tool)
        if thermal.holds(ctx):
            hold.automatic = hold.automatic and from_sd and not ctx.needs_flow and change_tool is None
            ctx.message = hold.reason + ' - parking over the waste bin'
        if change_tool is not None:
            ctx.change_tool = change_tool
            ctx.needs_flow.add(change_tool)
        self.original_pause(gcmd)
        self.tools.print_start.nozzle_wait_since = None
        ctx.saved_state = deepcopy(self.gm.saved_states['PAUSE_STATE'])
        self.context = ctx
        self.pending_filament = None
        self._show_state(ctx, 'parking', ctx.message)
        self._enqueue(ctx, self._park)

    def _park(self, ctx):
        if not self.klipper_pause.is_paused or not self.klipper_pause.sd_paused or self.sd.is_active():
            raise FactoryError('Klipper did not settle at a paused SD file')
        self.head.wait_moves()
        self.tools.print_start.end_inventory()
        saved = tuple(ctx.saved_state['last_position'])
        if self.tools.mesh is not None and self.tools.mesh.applied is not None:
            # PAUSE_STATE stores nominal G-code coordinates. Parking and the
            # selector operate on the actual, compensated carriage position.
            if any(abs(a - b) > .0001 for a, b in zip(self.gm.position_with_transform(), saved)):
                raise FactoryError('Compensated pause position does not match PAUSE_STATE')
            saved = tuple(self.head.get_position())
        ctx.position = ctx.expected = saved
        ctx.file_position = self.sd.file_position
        ctx.limits = tuple(self.head.get_kinematics().limits)
        ctx.tool = ctx.print_tool
        ctx.params = self.tools.geometry(ctx.tool)
        self.validate(ctx)
        self.monitor.stop_recovery()
        required_z = ctx.position[2] + 5.
        z = min(ctx.limits[2][1], max(20., required_z))
        # Compare absolute destinations. Subtracting a mesh-compensated
        # origin can round an available 5 mm lift down to 4.999999999999998.
        if z < max(19., required_z):
            message = 'Z clearance is insufficient for filament service'
            thermal = self.tools.print_thermal
            if thermal.holds(ctx):
                thermal.hold.automatic = False
                message = thermal.hold.reason + '. Insufficient Z clearance to park.'
            if ctx.filament_message:
                message = ctx.filament_message + '. ' + message + '. Cancel this print.'
            self._show_state(ctx, 'paused', message)
            return
        if not ctx.filament_message and self.heaters[ctx.tool].can_extrude:
            self._move(ctx, e=-1., speed=5.)
            ctx.retracted = 1.
        self._move(ctx, z=z, speed=z_lift_speed(self.printer))
        self._park_at_bin(ctx)
        ctx.entered = True
        thermal = self.tools.print_thermal
        if thermal.holds(ctx):
            self._show_state(ctx, 'paused', thermal.hold.reason)
            return
        if ctx.reload_identity is not None and self._recover_cassette_inlet(ctx):
            return
        self._show_state(ctx, 'paused', (ctx.filament_message + '. ' if ctx.filament_message else '')
                         + 'Parked over the waste bin')
        if ctx.filament_message:
            self.open_material(self.board.zortrax, tool=ctx.print_tool)
        elif ctx.change_tool is not None:
            self.open_material(self.board.zortrax, tool=ctx.change_tool)

    def _recover_cassette_inlet(self, ctx):
        identity, ctx.reload_identity = ctx.reload_identity, None
        tool = ctx.print_tool
        name = 'T%d' % tool
        reader = cassette_reader(self.printer)
        if reader is None or self.monitor.source(name) != 'CASSETTE':
            return False
        try:
            with self.gcode.get_mutex():
                self._check_automatic_reload(ctx, self.validate(ctx))
                options, tag = reader.material_options(dict(
                    TOOL=name, SPEED_PROFILE='OEM', RFID_IDENTITY=identity, TARGET=ctx.targets[tool]), 'AUTO')
                self._check_automatic_reload(ctx, self.validate(ctx))
                params = self.board.material_service.parameters(options, 'AUTO')
                reader.require_stock(tool, tag, load_stock_reserve(params))
        except (ValueError, OSError, self.printer.command_error) as exc:
            if self.context is not ctx:
                return True
            self.gcode.respond_info('Inventure pause | %s automatic cassette load not started. %s' % (name, exc))
            return False

        reader.forget_load(tool)
        if self.context is not ctx:
            return True
        material = MaterialOperation(tool, 'CASSETTE', 'LOAD', params['target'],
                                     deadline=self.reactor.monotonic() + MATERIAL_TIMEOUT,
                                     cassette_params=params, rfid_tag=tag, automatic=True)
        ctx.material = material
        self._show_state(ctx, 'paused', '%s automatic cassette load' % name)
        self._material_view(ctx, 'Automatic cassette load')
        try:
            loaded = self._prepare_material(ctx)
        finally:
            # Charge completed purge steps once, even if a later load step fails.
            reader.account_load_purge(tag, material.purge_steps)
            material.purge_steps = 0
        if not loaded:
            ctx.material = None
            ctx.filament_message = '%s cassette jam' % name
            self.gcode.respond_info('%s CASSETTE_JAM | Automatic cassette load did not confirm transport' % name)
            return False

        with self.gcode.get_mutex():
            fresh_tag = reader.read_current(tool)
            self.validate(ctx)
            self.tools.check(fresh_tag.identity() == identity, '%s cassette changed during automatic loading' % name)
            material.rfid_tag = fresh_tag
        self._confirm_loaded_material(ctx)
        ctx.material = None
        self._close_view(ctx)
        self._resume_after_reload(ctx, name)
        return True

    def _resume_after_reload(self, ctx, name):
        gcmd = self.gcode.create_gcode_command('RESUME', 'RESUME', {})
        ctx.automatic_return = True
        try:
            try:
                with self.gcode.get_mutex():
                    self._check_resume_inputs(ctx, gcmd)
            except (ValueError, OSError, self.printer.command_error) as exc:
                if self.context is ctx:
                    self._show_state(ctx, 'paused', '%s cassette loaded. %s' % (name, exc))
                return
            self._show_state(ctx, 'returning', '%s cassette loaded. Resuming print' % name)
            self._resume_print(ctx, gcmd)
        finally:
            ctx.automatic_return = False

    def _wait_heat(self, ctx, tool, target):
        heater = self.heaters[tool]
        self.tools.check(math.isfinite(target) and heater.min_extrude_temp <= target <= heater.max_temp,
                         'The saved or selected nozzle temperature is outside extrusion limits')
        self.validate(ctx)
        if heater.target_temp != target:
            heater.set_temp(target)
        deadline = self.reactor.monotonic() + 300.
        while True:
            self.validate(ctx)
            self.tools.print_thermal.return_guard(ctx)
            now = self.reactor.monotonic()
            actual, commanded = heater.get_temp(now)
            self.tools.check(commanded == target and now < deadline,
                             'Nozzle did not retain or reach the requested temperature')
            if heater.can_extrude and math.isfinite(actual) and actual >= target - 2.:
                return
            self.reactor.pause(now + .25)

    def cmd_resume(self, gcmd):
        ctx = self.context
        if ctx is None:
            return self.original_resume(gcmd)
        if self.tools.hotend_maintenance.run is not None:
            raise gcmd.error('Finish hotend maintenance before resuming')
        if ctx.nozzle_reference_changed:
            raise gcmd.error('Nozzle removal invalidated this print reference. Cancel the print and check nozzle alignment.')
        if self.busy or ctx.phase != 'paused' or ctx.material is not None:
            raise gcmd.error('Wait for parking or finish the filament operation first')
        self._check_resume_inputs(ctx, gcmd)
        self._show_state(ctx, 'returning', 'Restoring the print tool and temperature')
        self._enqueue(ctx, lambda state: self._resume_print(state, gcmd))

    def _check_resume_inputs(self, ctx, gcmd):
        required = self.required_tools()
        if ctx.needs_flow.intersection(required):
            raise gcmd.error('Load filament and confirm flow before resuming')
        self.tools.print_thermal.before_resume(ctx)
        raw = self.validate(ctx)
        for tool in required:
            if not self.tools.print_inlet_allowed(raw, tool, confirm_cassette=True):
                raise gcmd.error('Insert filament into T%d before resuming' % tool)

    def _resume_print(self, ctx, gcmd):
        thermal = self.tools.print_thermal
        if thermal.holds(ctx):
            try:
                thermal.before_resume(ctx)
            except self.printer.command_error as exc:
                raise ReheatInterrupted(str(exc)) from exc
        self._select(ctx, ctx.print_tool, self.tools.geometry(ctx.print_tool))
        thermal.restore_heat(ctx)
        for tool, target in enumerate(ctx.targets):
            if tool != ctx.print_tool:
                self.heaters[tool].set_temp(target)
        self._wait_heat(ctx, ctx.print_tool, ctx.targets[ctx.print_tool])
        thermal.wait_restored(ctx)
        tool = 'T%d' % ctx.print_tool
        # Admit cassette AUTO at the bin. Normal print polling stays suspended
        # until the same SD stream takes ownership again.
        self.monitor.prepare_resume(tool)
        if ctx.entered:
            self._move(ctx, xy=ctx.position[:2], speed=xy_travel_speed(self.printer), returning=True)
            self._move(ctx, z=ctx.position[2], speed=z_lift_speed(self.printer))
        if ctx.retracted:
            self._move(ctx, e=ctx.retracted, speed=5.)
        with self.gcode.get_mutex():
            raw = self.validate(ctx)
            thermal.return_guard(ctx)
            self.tools.check(self.tools.print_inlet_allowed(raw, ctx.print_tool, confirm_cassette=True),
                             'Filament disappeared before resume')
            self.tools.check(ctx.expected[:3] == ctx.position[:3], 'Failed to restore the saved XYZ')
            if self.monitor.source(tool) == 'CASSETTE':
                report = self.monitor.sample(tool)
                self.tools.check(report['a'] and report['live'] and report['mode'] == 1
                                 and not report['fault'] and report['budget'] >= 0,
                                 'Cassette AUTO is not ready at the end of the return')
                self.tools.print_start.begin_inventory(ctx.print_tool, report)
            self.resume_caller = getcurrent()
            try:
                self.original_resume(gcmd)
            finally:
                self.resume_caller = None
                if not self.sd.is_active():
                    self.tools.print_start.end_inventory()
            if not self.sd.is_active() or self.klipper_pause.is_paused:
                raise FactoryError('Klipper did not resume the same file')
            self.monitor.complete_resume(tool)
            self.tools.phase = tool+' printing'
            self.resuming_file = ctx.file
            self.context = None
            thermal.clear_hold(keep_heat=True)
            self._close_view(ctx)

    def cmd_clear(self, gcmd):
        if self.context is not None:
            raise gcmd.error('Use RESUME or CANCEL_PRINT for the parked print')
        return self.original_clear(gcmd)

    def cmd_cancel(self, gcmd):
        self.tools.print_thermal.cancel_end('operator_cancel')
        if self.tools.hotend_maintenance.run is not None:
            self.tools.hotend_maintenance.cancel()
        if not self.owns_job():
            self._clear()
            return self.original_cancel(gcmd)
        job = self.sd.current_file
        tools = self.tools
        park = (self.context is None and not self.busy
                and tools.phase in ('T0 printing', 'T1 printing'))
        self.sd.must_pause_work = True
        tools.phase = 'cancelling'
        try:
            tools.outputs_off()
            self._clear()
            tools.print_start.stop_loading()
            self.original_cancel(gcmd)
            if self.sd.current_file is job:
                # The stock Cancel skips the file while preparation is
                # pending and the SD worker has yet to start.
                self.sd.do_cancel()
                self.sd.print_stats.state = 'cancelled'
                self.sd.print_stats.error_message = ''
            if park and not self.tools.printer.is_shutdown():
                self.head.wait_moves()
                self.monitor.stop_recovery()
                tools.park_finished_job()
        finally:
            if self.sd.current_file is job:
                self.sd.do_cancel()
            tools.close_job('cancelled')

    def cmd_stop(self, gcmd):
        if self.tools.print_thermal.cancel_end('operator_stop'):
            return
        if self.tools.hotend_maintenance.run is not None:
            return self.tools.hotend_maintenance.cancel()
        if self.owns_job() and not self.tools.printer.is_shutdown():
            return self.gcode.run_script_from_command('CANCEL_PRINT')
        return self.original_stop(gcmd)

    def status(self):
        ctx = self.context
        if ctx is None:
            return {'phase': 'idle'}
        return dict(phase=ctx.phase, message=ctx.message, parked=ctx.entered,
                    print_tool='T%d' % ctx.print_tool, tool='T%d' % ctx.tool if ctx.tool >= 0 else None,
                    file_position=ctx.file_position, material=ctx.material.prompt if ctx.material else None,
                    filament_message=ctx.filament_message or None,
                    pcb_cooling=self.tools.print_thermal.holds(ctx),
                    can_resume=self.can_resume(ctx),
                    needs_flow=['T%d' % tool for tool in sorted(ctx.needs_flow)],
                    cassette_reload_blocked=['T%d' % tool for tool in sorted(ctx.failed_cassette_loads)])

    def cmd_material(self, gcmd):
        action = gcmd.get('ACTION', 'MENU').upper()
        if action == 'STATUS':
            gcmd.respond_info('INVENTURE_PAUSE '+json.dumps(self.status(), sort_keys=True))
            return
        if action != 'MENU':
            raise gcmd.error('Use ACTION=MENU or STATUS')
        try:
            self.open_material(self.board.zortrax)
        except ValueError as exc:
            raise gcmd.error(str(exc)) from exc

    def _material_context(self):
        ctx = self.context
        if self.tools.hotend_maintenance.run is not None or self.tools.hotend_maintenance.refit_needed is not None:
            raise FactoryError('Finish hotend maintenance before servicing filament')
        if ctx is None or ctx.phase != 'paused' or not ctx.entered:
            raise FactoryError('Wait for the nozzle to park over the waste bin')
        self.tools.print_thermal.before_material(ctx)
        return ctx

    def _view(self, menu, ctx, title, rows):
        view = menu._set_view('choice', title, rows, data={'print_pause': ctx.token})
        menu.operator_page_open = False
        menu.menu_dialog_requested = True
        menu._sync_menu_dialog()
        return view

    @staticmethod
    def _option(label, ctx, operation, **args):
        return label, ('paused_material', dict(operation=operation, pause=ctx.token, **args))

    def _cassette_retry_view(self, menu, ctx, tool, message, temperature=None, explicit_temperature=False):
        spec = dict(tool=tool, source='CASSETTE')
        return self._view(menu, ctx, 'T%d Cassette load' % tool, [
            ('Back to print', ('request', dict(action='job_info'))),
            (message, None),
            (CASSETTE_RELOAD_BLOCKED, None),
            self._option('Filament reinserted', ctx, 'MENU', **spec, action='LOAD', path_checked=True,
                         temperature=temperature, explicit_temperature=explicit_temperature),
            self._option('Cassette unload', ctx, 'MENU', **spec, action='UNLOAD')])

    def open_cassette_command(self, gcmd, action):
        from .inventure_material_service import number

        ctx = self._material_context()
        tool = gcmd.get('TOOL', '').upper()
        if tool not in ('', 'T0', 'T1'):
            raise FactoryError('Choose TOOL=T0 or T1')
        temperature = gcmd.get('TEMP', None)
        if temperature is not None:
            temperature = number(temperature, 'TEMP', 180., self.board.nozzle_service_target_max)
        options = dict(source='CASSETTE', action=action, temperature=temperature,
                       explicit_temperature=temperature is not None)
        menu = self.board.zortrax
        if tool:
            return self.open_material(menu, tool=int(tool[-1]), **options)
        rows = [('Back to print', ('request', dict(action='job_info')))]
        rows.extend(self._option('T%d' % index, ctx, 'MENU', tool=index, **options) for index in (0, 1))
        return self._view(menu, ctx, action.title()+' cassette', rows)

    def open_material(self, menu, tool=None, source=None, action=None, temperature=None,
                      rfid_identity=None, path_checked=False, explicit_temperature=False):
        ctx = self._material_context()
        if ctx.material is not None:
            return self._material_view(ctx)
        if (source is None and tool in ctx.needs_flow
                and (tool == ctx.change_tool or ctx.filament_message and tool == ctx.print_tool)):
            rows = [('Back to print', ('request', dict(action='job_info')))]
            for name, label in (('CASSETTE', 'Cassette'), ('EXTERNAL', 'Spool')):
                for act in ('LOAD', 'UNLOAD'):
                    rows.append(self._option(label+' '+act.lower(), ctx, 'MENU', tool=tool, source=name, action=act))
            title = ctx.filament_message if tool == ctx.print_tool and ctx.filament_message else 'T%d change filament' % tool
            return self._view(menu, ctx, title, rows)
        if source is None:
            page = 'material' if tool is None else ('support_material' if tool else 'model_material')
            menu._obj('inventure_oled').oem_menu.open_page(page)
            return menu.open_operator_page()
        if action == 'UNLOAD':
            source = self.board.spool_load.unload_source(tool, source)
        name = 'T%d' % tool
        if source == 'CASSETTE' and action == 'LOAD' and tool in ctx.failed_cassette_loads and not path_checked:
            return self._cassette_retry_view(menu, ctx, tool, 'Cassette transport not confirmed',
                                            temperature, explicit_temperature)
        main_target = main_temperature(self.board, tool)
        limit = min(self.heaters[tool].max_temp, self.board.nozzle_service_target_max)
        temp = temperature if explicit_temperature else (main_target if main_target is not None else temperature)
        spec = dict(tool=tool, source=source, action=action)
        if explicit_temperature:
            spec['explicit_temperature'] = True
        if path_checked:
            spec['path_checked'] = True
        tag = None
        if source == 'CASSETTE':
            operation = HEAT_OPERATIONS[action]
            options = dict(TOOL=name, SPEED_PROFILE='OEM', TARGET=temp, RFID_IDENTITY=rfid_identity)
            reader = cassette_reader(self.tools.printer)
            if reader is not None:
                options, tag = reader.material_options(options, operation, preview=True)
                if operation == 'AUTO':
                    spec['rfid_identity'] = tag.identity()
            params = self.board.material_service.parameters(options, operation)
            temp = None if params['target_requires_override'] else params['target']
        elif temp is None:
            if action == 'LOAD':
                temp = self.board.spool_load.load_temperature(tool, 127 if tool else 128)
            else:
                temp = self.board.material_service.parameters(dict(TOOL=name), 'UNLOAD')['target']
        title = '%s %s %s' % (name, 'Cassette' if source == 'CASSETTE' else 'Spool', action.lower())
        role = 'support' if tool else 'model'
        page = role+'_material'
        if action == 'LOAD':
            page = ('load_' if temperature is None else 'spool_')+role
        rows = [('Back', ('operator_page', dict(page=page)))]
        if temp is not None and 180. <= temp <= limit:
            rows.append(self._option('Start at %g C' % temp, ctx, 'START', temp=temp,
                                     reviewed_main=main_target, fallback_temp=temperature, **spec))
        if main_target is None:
            rows.append(self._option('Set temperature', ctx, 'TEMP', temperature=temperature, **spec))
        elif not 180. <= main_target <= limit:
            rows.append(('Use 180-%g C in Fluidd' % limit, None))
        if tag is not None:
            reviews = review_rows(tag) if action == 'LOAD' else ['Loaded material: '+tag_label(tag)]
            rows.extend((label, None) for label in reviews)
        return self._view(menu, ctx, title, rows)

    def _material_view(self, ctx, message=None):
        menu = self.board.zortrax
        m = ctx.material
        rows = []
        if m.prompt == 'confirm':
            self.reactor.update_timer(self.material_timer, m.deadline)
        if m.prompt == 'working':
            rows.append((message or 'Heating or moving filament', None))
        elif m.action == 'LOAD':
            if m.source == 'EXTERNAL' and m.distance < LOAD_MM:
                if not m.distance:
                    rows.append(('Insert filament', None))
                rows.append(self._option('Feed filament', ctx, 'MORE'))
            if m.source == 'CASSETTE' or m.distance:
                rows.append(self._option('Filament is flowing', ctx, 'FINISH'))
        else:
            if m.distance < UNLOAD_MM:
                rows.append(self._option('Retract filament', ctx, 'MORE'))
            if m.source == 'CASSETTE' or m.distance:
                rows.append(self._option('Filament removed', ctx, 'FINISH'))
        rows.append(self._option('Cancel filament service', ctx, 'CANCEL'))
        return self._view(menu, ctx, 'T%d %s' % (m.tool, m.action.lower()), rows)

    def menu_choice(self, menu, operation, pause, **args):
        ctx = self._material_context()
        if ctx.token != pause:
            raise FactoryError('The paused filament prompt has expired')
        if operation == 'MENU':
            return self.open_material(menu, **args)
        if operation == 'CANCEL' and ctx.material is not None:
            if self.busy:
                ctx.material.cancelled = True
            else:
                self._end_material(ctx, 'Filament service cancelled', 'stopped')
            return
        if self.busy:
            raise FactoryError('Wait for the current filament movement')
        if operation == 'TEMP':
            page = args.pop('temperature_page', 0)
            tool = args['tool']
            if main_temperature(self.board, tool) is not None:
                return self.open_material(menu, **args)
            limit = min(self.heaters[tool].max_temp, self.board.nozzle_service_target_max)
            back = self._option('Back', ctx, 'MENU', **args)[1]
            start = {key: value for key, value in args.items() if key != 'temperature'}
            rows = temperature_options(
                limit, page, back,
                lambda temp: self._option('', ctx, 'START', temp=temp, fallback_temp=temp, **start)[1],
                lambda next_page: self._option('', ctx, 'TEMP', temperature_page=next_page, **args)[1])
            return self._view(menu, ctx, 'Filament temperature', rows)
        if operation == 'START' and ctx.material is None:
            reviewed_main = args.pop('reviewed_main', None)
            fallback_temp = args.pop('fallback_temp', None)
            explicit_temperature = args.pop('explicit_temperature', False)
            if main_temperature(self.board, args['tool']) != reviewed_main:
                return self.open_material(menu, temperature=fallback_temp, explicit_temperature=explicit_temperature,
                                          **{key: value for key, value in args.items() if key != 'temp'})
            self._start_material(ctx, explicit_temperature=explicit_temperature, **args)
        elif operation in ('MORE', 'FINISH') and ctx.material is not None:
            self._continue_material(ctx, operation)
        else:
            raise FactoryError('The paused filament prompt has expired')

    def _start_material(self, ctx, tool, source, action, temp, rfid_identity=None, path_checked=False,
                        explicit_temperature=False):
        retry = source == 'CASSETTE' and action == 'LOAD' and tool in ctx.failed_cassette_loads
        if retry and not path_checked:
            raise FactoryError(CASSETTE_RELOAD_BLOCKED)
        raw = self.validate(ctx)
        name = 'T%d' % tool
        if retry and not raw[name.lower()+'_a']:
            raise FactoryError('Insert filament at the cassette inlet before retrying')
        current_source = self.monitor.source(name)
        if current_source not in (source, 'UNKNOWN') and (action == 'UNLOAD' or raw[name.lower()+'_a']):
            raise FactoryError('Unload from the selected filament source before changing sources')
        params = None
        tag = None
        reader = cassette_reader(self.tools.printer)
        if reader is not None and source == 'CASSETTE':
            operation = HEAT_OPERATIONS[action]
            options, tag = reader.material_options(dict(TOOL=name, TARGET=temp, SPEED_PROFILE='OEM',
                RFID_IDENTITY=rfid_identity, RFID_ACK=ACCEPT_USED), operation)
            params = self.board.material_service.parameters(options, operation)
            self.validate(ctx)
        if reader is not None:
            reader.forget_load(tool)
        ctx.material = MaterialOperation(tool, source, action, temp,
                                         deadline=self.reactor.monotonic()+MATERIAL_TIMEOUT, cassette_params=params,
                                         rfid_tag=tag, operator_target=main_temperature(self.board, tool),
                                         explicit_temperature=explicit_temperature)
        ctx.needs_flow.add(tool)
        self._material_view(ctx)
        self._enqueue(ctx, self._prepare_material)

    def _prepare_material(self, ctx):
        m = ctx.material
        name = 'T%d' % m.tool
        self._select(ctx, m.tool, self.tools.geometry(m.tool))
        self._park_at_bin(ctx)
        if not m.automatic and main_temperature(self.board, m.tool) != m.operator_target:
            # Honor a new main setpoint (including Off) entered while parking.
            self._end_material(ctx, 'Nozzle temperature changed. Open filament service again.', 'failed',
                               keep_target=True)
            return
        self._wait_heat(ctx, m.tool, m.temperature)
        if m.source == 'CASSETTE':
            op = 'UNLOAD' if m.action == 'UNLOAD' else 'AUTO'
            ctx.params = m.cassette_params or self.board.material_service.parameters(
                dict(TOOL=name, TARGET=m.temperature, SPEED_PROFILE='OEM'), op)
            previous = self.monitor.source(name)
            if previous != 'CASSETTE':
                self.monitor.set_source(name, 'CASSETTE')
                m.previous_source = previous
            try:
                duration_ms = self.monitor.begin_recovery(name)
                def account(steps):
                    m.purge_steps += steps
                result = self.reload(ctx, self.monitor, lambda: self._guard(ctx),
                                     lambda stage: self._material_view(ctx, stage), unload=op == 'UNLOAD',
                                     inlet_retry_s=duration_ms * .001 if m.automatic else None,
                                     account_purge=account if op == 'AUTO' and m.rfid_tag is not None else None,
                                     raise_load_error=not m.automatic)
                if op == 'AUTO' and not result:
                    return False
            except FactoryError as exc:
                message = CASSETTE_LOAD_ERRORS.get(exc.code)
                if m.automatic or op == 'UNLOAD' or message is None:
                    raise
                ctx.failed_cassette_loads.add(m.tool)
                raise FactoryError(message, **exc.details) from exc
            finally:
                if self.context is ctx:
                    self._stop_transport(m)
            self._park_at_bin(ctx)
        if m.automatic:
            return True
        m.prompt = 'confirm'
        self._material_view(ctx)

    def _continue_material(self, ctx, operation):
        m = ctx.material
        if m.prompt != 'confirm':
            raise FactoryError('Wait for the current filament movement')
        raw = self.validate(ctx)
        present = raw['t%d_a' % m.tool]
        if operation == 'MORE':
            limit = LOAD_MM if m.action == 'LOAD' else UNLOAD_MM
            if (m.source == 'CASSETTE' and m.action == 'LOAD') or m.distance >= limit:
                raise FactoryError('Manual filament travel limit reached')
        else:
            if (m.source == 'EXTERNAL' and not m.distance) or present != int(m.action == 'LOAD'):
                raise FactoryError('Check the filament at the inlet before confirming')
        m.prompt = 'working'
        self._material_view(ctx)
        self._enqueue(ctx, self._feed_material if operation == 'MORE' else self._finish_material)

    def _feed_material(self, ctx):
        m = ctx.material
        direction = 1 if m.action == 'LOAD' else -1
        limit = LOAD_MM if direction > 0 else UNLOAD_MM
        remaining = min(20., limit - m.distance)
        while remaining > 0.:
            part = min(5., remaining)
            self._move(ctx, e=direction*part, speed=SPOOL_SPEED)
            m.distance += part
            remaining -= part
        m.prompt = 'confirm'
        self._material_view(ctx)

    def _confirm_loaded_material(self, ctx):
        m = ctx.material
        program = FactoryProgram(ctx.params, 'CLEAN')
        program.xy = ctx.expected[:2]
        self._follow(ctx, self.tools.route(program.clean()), 15.)
        self._follow(ctx, self.tools.route(program.return_to_bin()), 20.)
        raw = self.validate(ctx)
        self.tools.check(raw['t%d_a' % m.tool] == 1, 'Filament disappeared during cleaning')
        self.monitor.set_source('T%d' % m.tool, m.source)
        reader = cassette_reader(self.tools.printer)
        if reader is not None:
            reader.confirm_load(m.tool, m.rfid_tag)
            reader.account_load_purge(m.rfid_tag, m.purge_steps)
        self.tools.parked_retraction[m.tool] = 0.
        ctx.needs_flow.discard(m.tool)
        if m.source == 'CASSETTE':
            ctx.failed_cassette_loads.discard(m.tool)
        if m.tool == ctx.print_tool:
            # The original print retraction was removed with the filament.
            self._move(ctx, e=-1., speed=5.)
            ctx.retracted = 1.

    def _finish_material(self, ctx):
        m = ctx.material
        if m.action == 'LOAD':
            self._confirm_loaded_material(ctx)
        elif m.tool in ctx.failed_cassette_loads and m.source == 'CASSETTE':
            if self.validate(ctx)['t%d_a' % m.tool]:
                raise FactoryError('Cassette inlet is not empty; remove the filament before confirming')
            ctx.failed_cassette_loads.discard(m.tool)
        self._end_material(ctx, 'Filament service finished', 'done')

    def _material_timeout(self, eventtime):
        ctx = self.context
        m = ctx.material if ctx is not None else None
        if m is None or m.prompt != 'confirm':
            return self.reactor.NEVER
        if eventtime < m.deadline:
            return m.deadline
        self._end_material(ctx, MATERIAL_EXPIRED, 'failed')
        return self.reactor.NEVER

    def _stop_transport(self, material):
        try:
            self.monitor.stop_recovery()
        finally:
            if material is not None and material.previous_source is not None:
                self.monitor.set_source('T%d' % material.tool, material.previous_source)
                material.previous_source = None

    def _end_material(self, ctx, message, phase, *, keep_target=False):
        m = ctx.material
        ctx.material = None
        self.reactor.update_timer(self.material_timer, self.reactor.NEVER)
        heater = self.heaters[m.tool]
        if phase != 'done' and not keep_target:
            heater.set_temp(0.)
        elif phase == 'done' and m.operator_target is None and heater.target_temp == m.temperature:
            heater.set_temp(ctx.targets[m.tool])
        self._show_state(ctx, 'paused', message)
        menu = self.board.zortrax
        if phase == 'failed' and m.action == 'LOAD' and m.tool in ctx.failed_cassette_loads:
            self._cassette_retry_view(menu, ctx, m.tool, message,
                                     m.temperature if m.explicit_temperature else None, m.explicit_temperature)
        else:
            material_result_view(menu, m.tool, m.action, phase, message, pause=ctx.token)
