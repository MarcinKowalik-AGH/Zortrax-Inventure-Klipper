# SPDX-License-Identifier: GPL-3.0-or-later
"""Guided front-door nozzle service using the R30 native tool and E owners."""
from dataclasses import dataclass
import json
import logging
import math
from uuid import uuid4

from greenlet import getcurrent

from .inventure_cartridge_rfid import cassette_reader
from .inventure_factory_core import E_STEPS_PER_MM, FactoryProgram, FactoryError
from .inventure_filament_core import SPOOL_SPEED
from .inventure_fluidd import native_control_state, require_idle, select_native_control
from .inventure_material_service import WAIT_SECONDS
from .inventure_spool_load import main_temperature
from .inventure_travel import xy_travel_speed, z_lift_speed
from .inventure_tools_core import LOGICAL_EXTRUDERS, e_inverted


# r0323 0x08016600 calls the fixed carriage point 11 (56000, 21120 XY steps).
FRONT_XY = (87.5, 33.)
SERVICE_CLEARANCE = 20.
PURGE_MM = 5.
BORE_PURGE_MM = 20.
OEM_FEED_MM = 100.
OEM_RETRACT_MM = 5.
HEAT_TIMEOUT = 300.
PROCEDURES = dict(CLEAN='Clean nozzle', BORE='Clean hotend', REPLACE='Replace nozzle')
INSTRUCTIONS = {
    'prepare': ('Moving to front', ('Keep front door and lid closed',), ()),
    'heat': ('Heating nozzle', ('Keep clear of the hotend',), ()),
    'gloves': ('Hot nozzles', ('Use heat-resistant gloves', 'Open the front door', 'Catch filament under the tip',
                              'Keep hands clear during feed'), (('Ready to purge', 'PRIME'),)),
    'exterior': ('Clean nozzle', ('Remove residue with a tool', 'Keep the nozzle installed'),
                 (('Nozzle cleaned', 'TEST'),)),
    'remove': ('Remove hot nozzle', ('Remove the PTFE cover', 'Use the nozzle key',
                                    'Clear tools before confirming'), (('Nozzle removed', 'BORE'),)),
    'feed': ('Feeding filament', ('Keep hands clear of the hotend',), (('Stop extrusion', 'STOP_E'),)),
    'debris': ('Clear hotend', ('Remove extruded material with a tool',),
               (('Material removed', 'INSTALL'),)),
    'install': ('Fit nozzle', ('Fit the nozzle with the nozzle key', 'Refit the PTFE cover', 'Clear your tools'),
                (('Nozzle fitted', 'TEST'),)),
    'flow': ('Check extrusion', ('Check flow from the fitted nozzle', 'Remove extruded material'),
             (('Filament is flowing', 'FLOW'), ('Finish without flow', 'NO_FLOW'))),
    'close': ('Close front door', ('Remove tools and the purge catcher', 'Close the front door and lid'),
              (('Close confirmed / Finish', 'PARK'),)),
    'park': ('Returning to bin', ('Keep front door and lid closed',), ()),
}
# r0323 screen records 0x08036824, 0x08036818, 0x080367F4,
# 0x08036800 and 0x0803680C. The middle-button action is also the
# corresponding Fluidd prompt button; the same owner dispatches both.
OEM_INSTRUCTIONS = {
    'prepare': ('Please wait', ('Keep front door and lid closed',), ()),
    'heat': ('Please wait', ('WARNING – the nozzle is hot.', 'Please wait.'), ()),
    'gloves': ('Hotend maintenance', ('WARNING – the nozzle is hot.', 'Wear safety gloves',
                                    'and press the middle button.'), (('Continue', 'REMOVE'),)),
    'remove': ('Hotend maintenance', ('WARNING – the hotend is hot.',
                                    'Remove the nozzle (teflon) cover.', 'Using a key, unscrew',
                                    'the nozzle and press the middle button.'),
               (('Nozzle removed', 'BORE'),)),
    'feed': ('Hotend maintenance', ('WARNING – the hotend is hot.', 'Press the middle button',
                                  'to stop extruding.'), (('Stop extrusion', 'STOP_E'),)),
    'debris': ('Hotend maintenance', ('WARNING – the nozzle is hot.', 'Remove the extruded material',
                                    'and press the middle button.'), (('Material removed', 'INSTALL'),)),
    'install': ('Hotend maintenance', ('WARNING – the nozzle is hot.', 'Use a key to',
                                     'screw in a new nozzle,', 'put the teflon cover on',
                                     'and press the middle button.'), (('Nozzle fitted', 'TEST'),)),
    'flow': ('Hotend maintenance', ('WARNING – the nozzle is hot.', 'Remove the extruded material',
                                  'and press the middle button.', 'Close front door and lid before moving'),
             (('Material removed / Finish', 'PARK'),)),
    'park': ('Please wait', ('Keep front door and lid closed',), ()),
}
OEM_ICONS = dict(prepare='activity:wait', heat='activity:wait', gloves='activity:warning',
                 remove='project:oem_remove_nozzle', feed='activity:wait', debris='activity:warning',
                 install='project:oem_fit_nozzle', flow='activity:warning', park='activity:wait')


@dataclass
class HotendRun:
    id: str
    tool: int
    mode: str
    target: float
    pause: object
    deadline: float
    phase: str = 'prepare'
    expected: tuple | None = None
    homing: bool = False
    hot: bool = False
    stop_e: bool = False
    test_mm: float = 0.
    flow: bool = False
    saved_targets: tuple = ()
    heat_targets: tuple = ()
    access_z: float | None = None
    service_reference: tuple | None = None


class HotendMaintenance:
    def __init__(self, tools):
        self.tools, self.board = tools, tools.board
        self.printer, self.gcode = tools.printer, tools.gcode
        self.head, self.pause = tools.head, tools.print_pause
        self.reactor = self.printer.get_reactor()
        self.heaters = tuple(extruder.get_heater() for extruder in tools.tools)
        self.run = self.worker = self.extrusion = None
        self.refit_needed = None
        self.awaiting_door_close = False
        self.last = dict(phase='idle')
        self.board.hotend_maintenance = self
        self.timer = self.reactor.register_timer(self.check_waiting, self.reactor.NEVER)
        self.gcode.register_command('INVENTURE_HOTEND_MAINTENANCE', self.command,
                                    desc='Open the original Inventure hotend maintenance procedure')
        self.gcode.register_command('INVENTURE_HOTEND_TOOLS', self.command_tools,
                                    desc='Open the additional Klipper hotend tools')
        for event in ('klippy:shutdown', 'klippy:disconnect', 'virtual_sdcard:reset_file'):
            self.printer.register_event_handler(event, self.interrupted)
        for event in ('inventure:native_motion_lost', 'stepper_enable:motor_off'):
            self.printer.register_event_handler(event, self.motion_lost)

    def owns_worker(self):
        return self.worker is not None and self.worker is getcurrent()

    def owns_extrusion(self, tool, move):
        return (self.run is not None and self.extrusion is self.run and self.run.tool == tool
                and self.tools.bound_tool == tool and self.owns_worker() and not any(move.axes_d[:3]))

    def private_reference_valid(self, run):
        if self.run is not run or run.service_reference is None or run.pause is not None:
            return False
        xy, limits, datum = run.service_reference
        home, kin = self.tools.home, self.head.get_kinematics()
        return (run.mode == 'OEM' and self.tools.file is None and not self.tools.sd.is_active()
                and not self.tools.print_start.pending and self.tools.gm.move_transform is None
                and home.last_result is datum and tuple(kin.limits[2]) == limits
                and all(home.xy_references.get(axis) is ref
                        and home.xy_frame_release_mm.get(axis) == ref['release_mm']
                        for axis, ref in zip('XY', xy))
                and kin.get_status(0.)['homed_axes'] == 'xyz' and not self.printer.is_shutdown())

    def require_binding(self, run):
        if run.service_reference is None:
            return self.tools.require_binding()
        tool = run.tool
        self.tools.check(self.private_reference_valid(run) and self.tools.bound_tool == tool
                         and self.head.get_extruder() is self.tools.tools[tool]
                         and self.tools.shared.motion_queue == LOGICAL_EXTRUDERS[tool]
                         and self.tools.shared.stepper.get_dir_inverted()[0] == e_inverted(tool)
                         and list(self.tools.gm.homing_position[:3]) == self.tools.origin,
                         'Hotend service reference or nozzle binding lost')

    def transport_tool(self):
        run = self.run
        if run is None or self.extrusion is not run or self.worker is None:
            return None
        try:
            self.require_binding(run)
        except self.printer.command_error:
            return None
        return 'T%d' % run.tool

    def status(self):
        run = self.run
        return dict(self.last, refit_needed=self.refit_needed) if run is None else dict(
            id=run.id, phase=run.phase, tool='T%d' % run.tool, procedure=run.mode, target=run.target,
            paused=run.pause is not None, test_mm=run.test_mm, flow=run.flow, refit_needed=self.refit_needed,
            access_z_mm=run.access_z, heat_targets_c=list(run.heat_targets),
            saved_targets_c=list(run.saved_targets))

    def command_tools(self, gcmd):
        self.command(gcmd, custom=True)

    def command(self, gcmd, *, custom=False):
        action = gcmd.get('ACTION', 'MENU').upper()
        tool = gcmd.get('TOOL', None)
        try:
            if action == 'STATUS' and tool is None:
                gcmd.respond_info('INVENTURE_HOTEND_MAINTENANCE '+json.dumps(self.status(), sort_keys=True))
            elif action == 'CANCEL' and tool is None and self.run is not None:
                self.cancel()
            elif action == 'MENU' and tool in (None, 'T0', 'T1'):
                self.open(None if tool is None else int(tool[1]), custom=custom)
            else:
                raise FactoryError('Use ACTION=MENU, STATUS or CANCEL and optional TOOL=T0/T1 for MENU')
        except (ValueError, OSError) as exc:
            raise gcmd.error(str(exc)) from exc

    def view(self, title, rows, *, icon='maintenance', ctx=None):
        menu = self.board.zortrax
        data = dict(hotend_maintenance=True)
        if ctx is not None:
            data['print_pause'] = ctx.token
        view = menu._set_view('choice', title, rows, data=data, icon=icon,
                              animated=icon in ('project:heat_nozzle', 'activity:wait'))
        menu.operator_page_open = False
        menu.menu_dialog_requested = True
        menu._sync_menu_dialog()
        return view

    @staticmethod
    def option(label, action, **args):
        return label, ('hotend_maintenance', dict(action=action, **args))

    def back(self, *, custom=False):
        return ('request', dict(action='job_info')) if self.pause.context is not None else (
            'operator_page', dict(page='klipper_heads' if custom else 'heads'))

    def open_tools(self, tool=None):
        return self.open(tool, custom=True)

    def open(self, tool=None, *, custom=False):
        if self.run is not None:
            return self.show(self.run)
        if self.refit_needed is not None:
            return self.view('Nozzle refit required', [
                ('Confirm tool %s is fully assembled' % self.refit_needed, None),
                self.option('Nozzle and cover fitted', 'REFIT'),
                ('Back', self.back(custom=custom))], icon='activity:warning', ctx=self.pause.context)
        if tool is None:
            action = 'TOOLS' if custom else 'MENU'
            labels = ('Left hotend (T0)', 'Right hotend (T1)') if custom else (
                'Left hotend maintenance (model)', 'Right hotend maintenance (support)')
            return self.view('Hotend tools' if custom else 'Hotend maintenance',
                [('Back', self.back(custom=custom)), self.option(labels[0], action, tool=0),
                 self.option(labels[1], action, tool=1)], ctx=self.pause.context)
        if not custom:
            return self.start(tool, 'OEM', self.default_target(tool))
        rows = [self.option('Back', 'TOOLS')]
        rows.extend(self.option(label, 'SETUP', tool=tool, mode=mode) for mode, label in PROCEDURES.items())
        if self.pause.context is None:
            rows.extend((label, ('request', dict(action='%s_t%d' % (action, tool)))) for label, action in (
                ('Select nozzle', 'select'), ('Heat / hold', 'heat'), ('Purge and clean', 'purge'),
                ('Wipe nozzle over bin', 'clean'), ('Feed 20mm', 'manual_load'), ('Retract 20mm', 'manual_unload')))
        return self.view('T%d Hotend tools' % tool, rows, ctx=self.pause.context)

    def default_target(self, tool):
        target = main_temperature(self.board, tool)
        if target is None and self.pause.context is not None:
            target = self.tools.print_start.service_target(tool, self.pause.context.targets[tool])
        return target or self.board.material_service.profiles['T%d' % tool].get(
            'load_temp', self.tools.geometry(tool)['target'])

    def setup(self, tool, mode, edit=False):
        heater = self.heaters[tool]
        ctx = self.pause.context
        main_target = main_temperature(self.board, tool)
        default = self.default_target(tool)
        minimum = math.ceil(max(180., heater.min_extrude_temp))
        maximum = math.floor(min(heater.max_temp, self.board.nozzle_service_target_max))
        rows = [self.option('Back', 'SETUP' if edit else 'TOOLS',
                            **(dict(tool=tool, mode=mode) if edit else dict(tool=tool)))]
        if edit:
            rows.extend(self.option('Start at %g C' % temp, 'START', tool=tool, mode=mode, target=temp,
                                    reviewed_main=main_target)
                        for temp in range(minimum, maximum+1, 5))
        else:
            if minimum <= default <= maximum:
                rows.append(self.option('Start at %g C' % default, 'START', tool=tool, mode=mode,
                                        target=default, reviewed_main=main_target))
            rows.append(self.option('Set temperature', 'SETUP', tool=tool, mode=mode, edit=True))
            rows.append(('Close front door and lid first', None))
        return self.view('T%d %s' % (tool, PROCEDURES[mode]), rows, ctx=ctx)

    @staticmethod
    def instructions(run):
        return (OEM_INSTRUCTIONS if run.mode == 'OEM' else INSTRUCTIONS)[run.phase]

    def show(self, run, notice=None):
        title, lines, actions = self.instructions(run)
        if run.phase == 'install' and run.mode == 'REPLACE':
            title = 'Fit new nozzle'
        if run.phase == 'heat':
            lines += ('Target %g C' % run.target,)
        if notice is not None:
            lines += (notice,)
        rows = [(line, None) for line in lines]
        rows.extend(self.option(label, action, id=run.id) for label, action in actions
                    if action != 'FLOW' or run.test_mm > 0.)
        rows.append(self.option('Cancel maintenance', 'CANCEL', id=run.id))
        icon = OEM_ICONS[run.phase] if run.mode == 'OEM' else (
            'project:heat_nozzle' if run.phase == 'heat' else 'activity:warning')
        return self.view('T%d %s' % (run.tool, title), rows, ctx=run.pause, icon=icon)

    def phase(self, run, phase):
        run.phase = phase
        run.deadline = self.reactor.monotonic() + (HEAT_TIMEOUT if phase in ('prepare', 'heat') else WAIT_SECONDS)
        self.tools.phase = 'hotend_' + phase
        self.gcode.respond_info('Hotend maintenance | T%d %s' % (run.tool, self.instructions(run)[0]))
        self.show(run)

    def select(self, action, **args):
        if action == 'MENU':
            return self.open(args.get('tool'))
        if action == 'TOOLS':
            return self.open_tools(args.get('tool'))
        if action == 'SETUP':
            return self.setup(**args)
        if action == 'START':
            if main_temperature(self.board, args['tool']) != args.pop('reviewed_main'):
                return self.setup(args['tool'], args['mode'])
            return self.start(**args)
        if action == 'REFIT' and self.run is None and self.refit_needed is not None:
            self.refit_needed = None
            return self.open()
        run = self.run
        if run is None or run.id != args.get('id'):
            raise FactoryError('The hotend service prompt expired')
        if action == 'CANCEL':
            return self.cancel()
        if not any(action == verb for _, verb in self.instructions(run)[2]):
            raise FactoryError('Wait for the current hotend service step')
        if action == 'STOP_E':
            run.stop_e = True
            return
        try:
            self.guard(run, closed=action == 'PARK', position=True)
        except (self.printer.command_error, ValueError, OSError) as exc:
            self.gcode.respond_info('Hotend maintenance | '+str(exc))
            return self.show(run, notice=str(exc))
        if action == 'REMOVE':
            self.removal_prompt(run)
        elif action == 'PRIME':
            self.queue(run, 'feed', lambda: self.prime(run))
        elif action == 'BORE':
            self.queue(run, 'feed', lambda: self.purge_bore(run))
        elif action == 'INSTALL':
            self.phase(run, 'install')
        elif action == 'TEST':
            if run.phase == 'install':
                self.refit_needed = None
            self.queue(run, 'feed', lambda: self.test_flow(run))
        elif action in ('FLOW', 'NO_FLOW'):
            if action == 'FLOW':
                self.tools.check(run.test_mm > 0 and self.inlet(run), 'Check filament presence and flow')
                run.flow = True
            self.phase(run, 'close')
        elif action == 'PARK':
            self.queue(run, 'park', lambda: self.park(run))

    def door(self, *, closed):
        state = self.board._door_policy_query()
        self.tools.check(not state['reject'] and not state['enabled'] and not state['lock_command_mask'],
                         'Hotend access requires Door lock disabled and both locks released')
        self.tools.check(state['lid_closed'] and (not closed or state['front_door_closed']),
                         'Close the front door and lid before moving' if closed else 'Keep the lid closed')

    def covers_reclosed(self):
        if self.awaiting_door_close:
            state = self.board._door_policy_query()
            self.awaiting_door_close = bool(state['reject'] or not state['front_door_closed']
                                            or not state['lid_closed'])
        return not self.awaiting_door_close

    def guard(self, run, *, closed=False, position=False):
        self.tools.check(self.run is run and not self.printer.is_shutdown(), 'Hotend maintenance was interrupted')
        self.tools.check(self.reactor.monotonic() < run.deadline, 'Hotend maintenance timed out')
        if run.pause is not None:
            self.pause._guard(run.pause)
        valid = self.private_reference_valid(run) if run.service_reference is not None else self.tools.reference_valid()
        self.tools.check(valid, 'Hotend maintenance lost the XYZ reference')
        if run.service_reference is not None:
            self.tools.home._require_native()
        if position:
            self.tools.check(tuple(self.head.get_position()) == run.expected, 'Hotend maintenance position changed')
            self.door(closed=closed)
        raw = self.tools.inputs()
        self.tools.check(raw.get('lid') == 1 and (not closed or raw.get('front_door') == 1),
                         'Front door or lid opened during hotend service')
        if run.hot:
            expected = run.heat_targets if run.mode == 'OEM' else (run.target,)
            heaters = self.heaters if run.mode == 'OEM' else (self.heaters[run.tool],)
            self.tools.check(all(heater.target_temp == target for heater, target in zip(heaters, expected)),
                             'Hotend maintenance temperature changed')
        return raw

    def start(self, tool, mode, target):
        self.tools.check(self.run is None and self.worker is None and self.refit_needed is None,
                         'Finish the existing hotend service')
        self.tools.check(tool in (0, 1) and mode in (*PROCEDURES, 'OEM'), 'Choose a tool and hotend procedure')
        menu = self.board.zortrax
        self.tools.check(menu.active is None and menu.fan_session is None and not self.tools.print_start.pending,
                         'Finish the active printer procedure first')
        heater = self.heaters[tool]
        self.tools.check(math.isfinite(target) and max(180., heater.min_extrude_temp) <= target <=
                         min(heater.max_temp, self.board.nozzle_service_target_max),
                         'Choose a nozzle service temperature within the configured limits')
        ctx = self.pause.context
        if ctx is None:
            require_idle(self.board)
            self.tools.check(self.tools.file is None and self.tools.jam.monitor.owned_tool is None,
                             'Release the current print and material service first')
        else:
            self.tools.check(ctx.phase == 'paused' and ctx.entered and not self.pause.busy and ctx.material is None,
                             'Wait for the print to park and finish any filament service')
            self.tools.check(not self.tools.print_thermal.holds(ctx), 'Finish head PCB cooling before hotend service')
            self.tools.check(self.tools.offsets[tool] is not None, 'The paused job has no offset for that nozzle')
            self.pause.validate(ctx)
        self.door(closed=True)
        raw = self.board._fresh_inputs()['raw']
        self.tools.check(raw.get('front_door') == raw.get('lid') == 1 and raw.get('tray') == raw.get('bin') == 0,
                         'Close both covers and seat the platform tray and waste bin')
        run = HotendRun(uuid4().hex, tool, mode, target, ctx, 0.)
        if mode == 'OEM':
            run.saved_targets = tuple(heater.target_temp for heater in self.heaters)
            run.heat_targets = tuple(target if index == tool else self.default_target(index)
                                     for index in range(2))
            self.tools.check(all(math.isfinite(value) and max(180., heater.min_extrude_temp) <= value <=
                                 min(heater.max_temp, self.board.nozzle_service_target_max)
                                 for heater, value in zip(self.heaters, run.heat_targets)),
                             'Choose nozzle service temperatures within the configured limits')
        self.run = run
        if mode != 'OEM':
            self.heaters[1-tool].set_temp(0.)
        self.reactor.update_timer(self.timer, self.reactor.NOW)
        self.queue(run, 'prepare', lambda: self.prepare(run))

    def queue(self, run, phase, action):
        run.stop_e = False
        self.phase(run, phase)

        def execute(eventtime):
            if self.run is not run:
                return
            self.worker = getcurrent()
            try:
                action()
            except Exception as exc:
                logging.warning('Inventure hotend maintenance failed at %s: %s', run.phase, exc, exc_info=True)
                self.finish(run, 'failed', str(exc))
            finally:
                self.worker = None

        self.reactor.register_callback(execute)

    def remember(self, run):
        run.expected = tuple(self.head.get_position())
        if run.pause is not None:
            run.pause.expected = run.expected

    def move(self, run, *, xy=None, z=None, e=0., speed=20., service=False):
        self.guard(run, closed=not e, position=True)
        x, y = xy if xy is not None else (None, None)
        self.tools.move((x, y, z), speed, e, service=service,
                        guard=lambda: self.guard(run, closed=not e))
        self.remember(run)

    def prepare(self, run):
        with self.gcode.get_mutex():
            self.door(closed=True)
            if run.pause is None:
                run.homing = True
                try:
                    if run.mode == 'OEM':
                        self.prepare_idle_reference(run)
                    else:
                        self.tools.home_for_print()
                finally:
                    run.homing = False
            self.remember(run)
            # OEM 0x0801657A calls the calibrated-bottom helper before
            # offering nozzle access. Twenty millimetres is only selector
            # clearance, not room for the operator's hand and nozzle key.
            # Native toolhead coordinates do not change with MOVE=0 offsets.
            low, height = self.head.get_kinematics().limits[2]
            current_z = run.expected[2]
            self.tools.check(all(math.isfinite(value) for value in (low, height, current_z))
                             and low <= current_z <= height,
                             'Current Z is outside native travel limits: Z=%.6f mm, limits=[%.6f, %.6f] mm'
                             % (current_z, low, height))
            clearance = SERVICE_CLEARANCE
            if run.pause is not None:
                clearance = max(clearance, run.pause.position[2] + SERVICE_CLEARANCE)
            self.tools.check(clearance <= height,
                             'Platform has insufficient clearance for front-door hotend service')
            self.move(run, z=height, speed=z_lift_speed(self.printer))
            run.access_z = height
            self.gcode.respond_info('Hotend maintenance | Platform at native Z maximum %.3f mm' % height)
            if run.mode == 'OEM':
                parked_tool = self.tools.bound_tool if run.pause is not None else 0
                program = FactoryProgram(self.tools.geometry(parked_tool), 'CLEAN')
                program.xy = run.expected[:2]
                self.follow(run, self.tools.route(program.park()), 20.)
                for heater, target in zip(self.heaters, run.heat_targets):
                    heater.set_temp(target)
            else:
                self.position_front(run)
                self.heaters[run.tool].set_temp(run.target)
            run.hot = True
            self.phase(run, 'heat')
        while True:
            self.guard(run, position=True)
            now = self.reactor.monotonic()
            tools = range(2) if run.mode == 'OEM' else (run.tool,)
            if all(self.hot_enough(run, now, tool) for tool in tools):
                break
            self.head.get_last_move_time()
            self.reactor.pause(now + .25)
        if run.mode == 'OEM':
            with self.gcode.get_mutex():
                self.guard(run, closed=True, position=True)
                self.phase(run, 'prepare')
                self.position_front(run)
        self.awaiting_door_close = True
        self.phase(run, 'gloves')

    def position_front(self, run):
        program = FactoryProgram(self.tools.geometry(run.tool), 'CLEAN')
        self.tools.select_tool(run.tool, program, apply_offset=run.pause is not None,
                               follow=lambda legs, speed, allow_e: self.follow(run, legs, speed))
        self.remember(run)
        if run.pause is not None:
            run.pause.tool, run.pause.params = run.tool, program.p
        self.move(run, xy=FRONT_XY, speed=xy_travel_speed(self.printer))
        self.require_binding(run)

    def prepare_idle_reference(self, run):
        """Use the established cold bottom/XY helpers without creating a print datum."""
        tools, home = self.tools, self.tools.home
        self.tools.check(tools.gm.move_transform is None and tools.file is None
                         and all(value == 0. for value in tools.gm.homing_position[:3]),
                         'Hotend service requires the native coordinate frame')
        self.tools.check(not home.running and not home.sequence_running,
                         'Wait for the current homing operation')
        select_native_control(self.board, native_control_state(self.board))
        tools.shared.sync_to_extruder(None)
        tools.bound_tool = tools.reference = None
        home.sequence_running = True

        def check():
            self.tools.check(self.run is run and not self.printer.is_shutdown(),
                             'Hotend maintenance was interrupted')
            home._require_native()
            self.door(closed=True)
            raw = self.board._fresh_inputs()['raw']
            self.tools.check(raw.get('front_door') == raw.get('lid') == 1
                             and raw.get('tray') == raw.get('bin') == 0,
                             'Close both covers and seat the platform tray and waste bin')

        try:
            check()
            kin = self.head.get_kinematics()
            known = ('z' in kin.get_status(self.reactor.monotonic())['homed_axes']
                     and home.last_result is not None and home.last_result.get('reference_established'))
            if not known:
                # This same PE12-only helper is used by manual nozzle selection.
                # It does not heat T0 or invoke the nozzle-contact engine.
                home._home_bottom()
                # Klipper reports the halt position after the PE12 trigger. On
                # R30 that can be one Z microstep beyond position_endstop.
                # Return to the configured endpoint before the first XY leg.
                low, high = kin.limits[2]
                halt = self.head.get_position()[2]
                if halt > high:
                    limit = math.nextafter(high + home.stepper.get_step_dist(), math.inf)
                    self.tools.check(halt <= limit and self.board._fresh_inputs()['raw'].get('z_bottom') == 1,
                                     'Current Z is outside native travel limits: Z=%.6f mm, limits=[%.6f, %.6f] mm'
                                     % (halt, low, high))
                    check()
                    home._move_to([None, None, high], z_lift_speed(self.printer))
            else:
                low, high = kin.limits[2]
                position = self.head.get_position()[2]
                self.tools.check(all(math.isfinite(value) for value in (low, high, position))
                                 and low <= position <= high,
                                 'Current Z is outside native travel limits: Z=%.6f mm, limits=[%.6f, %.6f] mm'
                                 % (position, low, high))
                home._move_to([None, None, high], z_lift_speed(self.printer))
            check()
            self.tools.check(self.head.get_position()[2] >= SERVICE_CLEARANCE,
                             'Platform has insufficient clearance for front-door hotend service')
            home._operator_clearance(SERVICE_CLEARANCE)
            for axis in 'YX':
                check()
                if not home._xy_valid(axis):
                    home._home_limit(axis, home.xy_speed_factor)
            check()
            run.service_reference = (tuple(home.xy_references[axis] for axis in 'XY'),
                                     tuple(kin.limits[2]), home.last_result)
            self.tools.check(self.private_reference_valid(run), 'Cold hotend service reference is unavailable')
        finally:
            home.sequence_running = False

    def follow(self, run, legs, speed):
        for leg in legs:
            self.tools.check(not leg['e'], 'Unexpected filament movement on the service route')
            self.move(run, xy=(leg['x'], leg['y']), speed=min(speed, leg['speed']), service=True)

    def hot_enough(self, run, now, tool=None):
        tool = run.tool if tool is None else tool
        heater = self.heaters[tool]
        target = run.heat_targets[tool] if run.mode == 'OEM' else run.target
        measured, _ = heater.get_temp(now)
        return heater.can_extrude and math.isfinite(measured) and measured >= target-2.

    def inlet(self, run):
        return self.board._fresh_inputs()['raw'].get('t%d_a' % run.tool) == 1

    def feed(self, run, distance):
        self.tools.check(run.expected[:2] == FRONT_XY, 'Filament service must be at the front point')
        name = 'T%d' % run.tool
        monitor = self.tools.jam.monitor
        source = monitor.source(name)
        if not self.inlet(run) or source not in ('CASSETTE', 'EXTERNAL'):
            return 0.
        reader = cassette_reader(self.printer)
        tag = reader.loaded_tag(run.tool) if reader is not None and source == 'CASSETTE' else None
        sent = 0.
        self.extrusion = run
        try:
            if source == 'CASSETTE':
                # The same selected native transport lease as the existing
                # manual jog. No RFID scan or automatic reload here.
                monitor._start(name, True, manual=True)
                monitor.set_mode(name, 1)
            while sent < distance and not run.stop_e:
                with self.gcode.get_mutex():
                    self.guard(run, position=True)
                    self.require_binding(run)
                    self.tools.check(self.hot_enough(run, self.reactor.monotonic()), 'Nozzle is below service temperature')
                    if not self.inlet(run):
                        break
                    if source == 'CASSETTE':
                        row = monitor.sample(name)
                        self.tools.check(row['a'] and row['mode'] == 1 and not row['fault'],
                                         'Cassette transport stopped')
                    portion = min(1., distance-sent)
                    if run.pause is not None:
                        run.pause.needs_flow.add(run.tool)
                    self.move(run, e=portion, speed=SPOOL_SPEED)
                    sent += portion
                    if tag is not None:
                        reader.account_load_purge(tag, round(portion * E_STEPS_PER_MM))
                self.reactor.pause(self.reactor.monotonic() + .01)
        finally:
            self.extrusion = None
            if monitor.owned_tool == name:
                monitor.stop_recovery()
        return sent

    def prime(self, run):
        self.feed(run, PURGE_MM)
        self.guard(run, position=True)
        if run.mode == 'CLEAN':
            self.phase(run, 'exterior')
        else:
            self.removal_prompt(run)

    def removal_prompt(self, run):
        # Latch before displaying the instruction: cancellation cannot prove
        # that the operator has not already unscrewed the nozzle.
        self.refit_needed = 'T%d' % run.tool
        if run.pause is not None:
            run.pause.nozzle_reference_changed = True
        self.phase(run, 'remove')

    def purge_bore(self, run):
        sent = self.feed(run, OEM_FEED_MM if run.mode == 'OEM' else BORE_PURGE_MM)
        if run.mode == 'OEM' and sent:
            # r0323 0x080166AC..0x080166CE retracts five millimetres after
            # the first feed, including when the middle button stopped it.
            self.retract(run, OEM_RETRACT_MM)
        self.guard(run, position=True)
        self.phase(run, 'debris')

    def retract(self, run, distance):
        name = 'T%d' % run.tool
        monitor = self.tools.jam.monitor
        source = monitor.source(name)
        if not self.inlet(run) or source not in ('CASSETTE', 'EXTERNAL'):
            return
        self.extrusion = run
        try:
            if source == 'CASSETTE':
                # The existing paused/manual negative-E contract is mode 4.
                monitor._start(name, True, manual=True)
                row = monitor.set_mode(name, 4)
                self.tools.check(row['a'] and not row['fault'], 'Cassette transport is unavailable')
            remaining = distance
            while remaining:
                with self.gcode.get_mutex():
                    self.guard(run, position=True)
                    self.require_binding(run)
                    self.tools.check(run.expected[:2] == FRONT_XY and
                                     self.hot_enough(run, self.reactor.monotonic()),
                                     'Hotend retract requires the heated front service position')
                    if not self.inlet(run):
                        break
                    if source == 'CASSETTE':
                        row = monitor.sample(name)
                        self.tools.check(row['a'] and row['mode'] == 4 and not row['fault'],
                                         'Cassette transport stopped')
                    part = min(1., remaining)
                    self.move(run, e=-part, speed=SPOOL_SPEED)
                    remaining -= part
                self.reactor.pause(self.reactor.monotonic() + .01)
        finally:
            self.extrusion = None
            if monitor.owned_tool == name:
                monitor.stop_recovery()

    def test_flow(self, run):
        run.test_mm = self.feed(run, OEM_FEED_MM if run.mode == 'OEM' else PURGE_MM)
        self.guard(run, position=True)
        self.phase(run, 'flow')

    def park(self, run):
        with self.gcode.get_mutex():
            self.guard(run, closed=True, position=True)
            if run.mode == 'OEM':
                # Restore only on the successful, operator-confirmed exit.
                # Cancellation, timeout and interlock failures turn heat off.
                run.hot = False
                for heater, target in zip(self.heaters, run.saved_targets):
                    heater.set_temp(target)
            # Recreate the pause retraction after pushing fresh material.
            if run.flow and run.pause is not None and run.tool == run.pause.print_tool:
                self.extrusion = run
                try:
                    self.move(run, e=-1., speed=5.)
                    run.pause.retracted = 1.
                finally:
                    self.extrusion = None
            program = FactoryProgram(self.tools.geometry(run.tool), 'CLEAN')
            program.xy = run.expected[:2]
            self.follow(run, self.tools.route(program.park()), 20.)
            self.awaiting_door_close = False
            if run.flow and run.pause is not None:
                run.pause.needs_flow.discard(run.tool)
            self.finish(run, 'done', 'Nozzle service finished')

    def check_waiting(self, eventtime):
        run = self.run
        if run is None:
            return self.reactor.NEVER
        try:
            if run.phase in ('prepare', 'park'):
                raw = self.board.inputs.get('raw', {})
                if self.worker is not None and 0 in (raw.get('front_door'), raw.get('lid')):
                    self.printer.invoke_shutdown('Cover opened while positioning for hotend maintenance')
                    self.finish(run, 'failed', 'Cover opened while positioning')
                    return self.reactor.NEVER
            elif self.worker is None:
                self.guard(run)
                self.tools.check(tuple(self.head.get_position()) == run.expected, 'Hotend maintenance position changed')
                self.head.get_last_move_time()
        except (self.printer.command_error, ValueError, OSError) as exc:
            self.finish(run, 'failed', str(exc))
            return self.reactor.NEVER
        return eventtime + .25

    def motion_lost(self, *args):
        if self.run is not None and not self.run.homing:
            self.interrupted()

    def interrupted(self, *args):
        if self.run is not None:
            self.finish(self.run, 'failed', 'Printer or print reference changed')

    def cancel(self):
        if self.run is not None:
            self.finish(self.run, 'cancelled', 'Hotend maintenance cancelled')

    def finish(self, run, phase, reason):
        if self.run is not run:
            return
        self.run = None
        self.reactor.update_timer(self.timer, self.reactor.NEVER)
        if run.mode == 'OEM':
            if phase != 'done':
                for heater in self.heaters:
                    heater.set_temp(0.)
        else:
            self.heaters[run.tool].set_temp(0.)
        ctx = run.pause
        ready = self.board.connected and not self.printer.is_shutdown()
        try:
            self.tools.jam.monitor.stop_recovery()
            if ctx is None and ready:
                self.tools.close_job('hotend_'+phase)
            elif ctx is not None and self.pause.context is ctx and ready:
                self.pause._show_state(ctx, 'paused', reason)
        finally:
            self.last = dict(phase=phase, tool='T%d' % run.tool, procedure=run.mode,
                             reason=reason, test_mm=run.test_mm, flow=run.flow)
            rows = [(reason, None), ('The nozzles may still be hot', None)]
            if self.awaiting_door_close:
                rows.append(('Close front door and lid before any move', None))
            if self.refit_needed is not None:
                rows.append(('Fit the nozzle and cover before moving', None))
                rows.append(self.option('Refit confirmation', 'MENU'))
            elif run.mode != 'CLEAN':
                rows.append(('Check nozzle alignment / offsets', None))
            if ctx is not None and ctx.nozzle_reference_changed:
                rows.append(('Cancel this print after nozzle removal', None))
            rows.append(('Back', self.back(custom=run.mode != 'OEM')))
            if ready:
                if run.mode == 'OEM' and phase == 'done' and self.refit_needed is None:
                    # The stock wizard returns directly to its parent menu.
                    # During a print, the existing Back route shows the paused
                    # job (including the invalidated nozzle-reference guard).
                    menu = self.board.zortrax
                    menu._dispatch_choice(*self.back())
                    menu._sync_menu_dialog()
                else:
                    self.view('T%d Hotend maintenance' % run.tool, rows, ctx=ctx)
