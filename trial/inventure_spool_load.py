# SPDX-License-Identifier: GPL-3.0-or-later
"""r0323 external-spool service and Tool card entry points."""
import json
import secrets
import textwrap

from .inventure_factory_core import E_STEPS_PER_MM, FactoryError
from .inventure_filament_core import SPOOL_SPEED
from .inventure_fluidd import require_idle
from .inventure_material_service import CommandOptions, WAIT_SECONDS
from .inventure_menu_core import MODEL_MATERIALS, SUPPORT_MATERIALS
from .inventure_materials_core import lookup


LOAD_MM = 250.
UNLOAD_MM = 100.
TEMPERATURES_PER_PAGE = 8
PHASE_TITLES = {
    'HOME': 'Homing for spool', 'PARK': 'Moving to waste bin',
    'SWITCH': 'Selecting nozzle', 'HEAT': 'Heating nozzle', 'Cooling nozzle': 'Cooling nozzle',
    'SPOOL_FRONT': 'Moving to front', 'SPOOL_FEED': 'Loading material',
    'SPOOL_CLEANUP': 'Hot nozzle', 'SPOOL_RETURN': 'Returning to bin',
    'SPOOL_RETRACT': 'Retracting filament', 'SPOOL_REMOVE': 'Remove spool filament',
}
PROMPTS = {
    'FLOW': ('Guide filament through the tube to the extruder. Confirm when you see it flow.',
             ('Guide filament to extruder', 'Watch for flow'), 'Filament is flowing'),
    'RETRACTED': ('When the filament retracts far enough, stop the extruder before pulling it out.',
                  ('Wait for filament to retract', 'Stop before pulling'), 'Stop retracting'),
}
CLEANUP_PROMPT = ('The nozzle is hot. Remove the extruded material.',
                  ('Remove extruded material',), 'Material removed')
REMOVE_PROMPT = ('Pull the filament out of the guide tube.',
                 ('Pull filament from the tube',), 'Filament removed')


def main_temperature(board, tool):
    """Return a target entered through the main temperature control."""
    from .inventure_tools_core import LOGICAL_EXTRUDERS
    nozzle = board.printer.lookup_object(LOGICAL_EXTRUDERS[tool], None)
    if nozzle is None:
        return None
    heater = nozzle.get_heater()
    target = getattr(heater, 'inventure_operator_target', None)
    return target if target and target == heater.target_temp else None


def temperature_options(maximum, page, back, select, navigate):
    values = range(180, int(maximum) + 1, 5)
    start = page * TEMPERATURES_PER_PAGE
    end = start + TEMPERATURES_PER_PAGE
    options = [('Back', back)]
    if page > 0:
        options.append(('Lower temperatures', navigate(page - 1)))
    options.extend(('%d C' % value, select(value)) for value in values[start:end])
    if end < len(values):
        options.append(('Higher temperatures', navigate(page + 1)))
    return options


def material_result_view(menu, tool, action, phase, detail, *, pause=None, dialog=True):
    title = {'done': 'Done', 'stopped': 'Cancelled', 'failed': 'Failed'}[phase]
    role = 'Support' if tool else 'Model'
    verb = 'loaded' if action == 'LOAD' else 'unloaded'
    message = ('T%d %s material %s' % (tool, role, verb) if phase == 'done'
               else 'T%d %s %s' % (tool, action.lower(), detail or title))
    if phase == 'failed' and detail == 'unload_sensor_still_present':
        message = 'T%d filament still detected at the inlet' % tool
    back = (('request', dict(action='job_info')) if pause is not None else
            ('operator_page', dict(page=role.lower()+'_material')))
    icon = {'done': 'oem:0x0802DC10', 'failed': 'activity:error', 'stopped': 'information'}[phase]
    rows = [(title, None)] + [(line, None) for line in textwrap.wrap(message, 24)] + [('OK', back)]
    data = dict(material_terminal=True,
                result=dict(phase=phase, tool='T%d' % tool, operation=action, reason=detail))
    if pause is not None:
        data['print_pause'] = pause
    view = menu._set_view('info', title, rows, data=data, icon=icon, binding=False)
    # Acknowledging a result only navigates. Keep it readable after panel sleep
    # while expiring it on the next job or a new service owner.
    view.binding = menu.material_ack_binding()
    view.deadline = menu.reactor.NEVER
    view.selected = len(rows)-1
    menu.operator_page_open = False
    menu.menu_dialog_requested = dialog
    menu.gcode.respond_info('%s | %s' % (title, message))
    menu._sync_menu_dialog()
    return view


def program(plan, unload=False):
    p = plan.p
    # OEM return point 10 for T0 or 9 for T1, then waste-bin point 0.
    side = 1 if p['tool'] == 0 else -1
    return_x = p['center_x'] + side*p['park_span']/2.
    if not p['min_x'] <= return_x <= p['max_x']:
        raise FactoryError('Spool return point is outside the service envelope')
    yield from plan.home(y_first=True)
    yield from plan._phase('PARK')
    yield from plan.park()
    yield from plan.select_tool()
    yield from plan.heat()
    # OEM points 12/13, translated by the same per-tool SERVICE frame
    # that the cassette loader uses for its front positions.
    yield from plan._phase('SPOOL_FRONT')
    yield from plan._move(p['service_x'], p['service_y'], leg='spool_front')
    yield from plan._phase('SPOOL_RETRACT' if unload else 'SPOOL_FEED')
    result = yield dict(kind='spool_feed', e=-UNLOAD_MM if unload else LOAD_MM,
                        speed=p['e_speed'], leg='spool_retract' if unload else 'spool_feed')
    if unload and not result['sent_steps']:
        raise FactoryError('Spool retraction ended before the extruder moved')
    if not unload and (not result['ok'] or not result['sent_steps']):
        raise FactoryError('Spool feed reached 250 mm without confirmed flow')
    yield from plan._phase('SPOOL_REMOVE' if unload else 'SPOOL_CLEANUP')
    resume = yield dict(kind='spool_cleanup')
    if resume['rehome']:
        # A door-access pause releases holding torque. Recover the reference
        # before the OEM side approach to the waste bin.
        yield from plan.home(y_first=True)
    yield from plan._phase('SPOOL_RETURN')
    yield from plan._move(return_x, p['center_y'], leg='spool_return')
    yield from plan.position_bin()
    yield from plan._phase('DONE')
    yield dict(kind='done', success=True, terminal='SPOOL_UNLOAD' if unload else 'SPOOL_LOAD',
               flow_confirmed_by_operator=not unload, cleaning_done=False)


class SpoolLoad:
    terminals = {'AUTO': ('L1', 'L4'), 'UNLOAD': ('UNLOAD',),
                 'SPOOL_LOAD': ('SPOOL_LOAD',), 'SPOOL_UNLOAD': ('SPOOL_UNLOAD',)}

    def __init__(self, config):
        self.printer = config.get_printer()
        self.board = self.printer.lookup_object('inventure_mcu')
        self.last = {'phase': 'idle'}
        self.dialog = None
        self.board.spool_load = self
        self.board.gcode.register_command('INVENTURE_SPOOL_LOAD', self.command,
                                         desc='Control manual external spool load and unload')
        self.board.gcode.register_command('INVENTURE_UNLOAD_SPOOL', self.cmd_unload,
                                         desc='Retract and manually remove an external spool')
        self.board.gcode.register_command('INVENTURE_TOOL_MATERIAL', self.tool_material,
                                         desc='Open filament service for a selected tool and source')

    def cmd_unload(self, gcmd):
        self.command(CommandOptions(gcmd, ACTION='UNLOAD'))

    def unload_source(self, tool, requested):
        if requested not in ('CASSETTE', 'EXTERNAL', 'UNKNOWN'):
            raise FactoryError('Unknown filament source')
        current = self.board.filament_jam.monitor.source('T%d' % tool)
        return requested if current == 'UNKNOWN' else current

    def tool_material(self, gcmd):
        tool = gcmd.get('TOOL', '').upper()
        source = gcmd.get('SOURCE', '').upper()
        action = gcmd.get('ACTION', '').upper()
        if (set(gcmd.get_command_parameters()) != {'TOOL', 'SOURCE', 'ACTION'}
                or tool not in ('T0', 'T1') or source not in ('CASSETTE', 'EXTERNAL')
                or action not in ('LOAD', 'UNLOAD')):
            raise gcmd.error('Choose TOOL=T0 or T1, SOURCE=CASSETTE or EXTERNAL and ACTION=LOAD or UNLOAD')
        menu = self.board.zortrax
        try:
            tools = self.printer.lookup_object('inventure_tools', None)
            pause = getattr(tools, 'print_pause', None)
            parked = pause is not None and pause.context is not None
            if parked and action == 'LOAD':
                pause.open_material(menu, tool=int(tool[1]), source=source, action=action)
                return
            if not parked:
                require_idle(self.board)
                if menu.stopped or menu.active is not None or menu.executing or menu.fan_session is not None:
                    raise FactoryError('Finish the current procedure before changing filament')
            options = {}
            if action == 'UNLOAD':
                entry = 'unload_' + tool.lower()
                options['SOURCE'] = source
            elif source == 'CASSETTE':
                entry = 'load_cartridge_' + tool.lower()
            else:
                entry = 'spool_catalog_support' if tool == 'T1' else 'spool_catalog_model'
            menu.operator_page_open = False
            menu.open(entry, **options)
            menu.menu_dialog_requested = True
            menu._sync_menu_dialog()
        except (ValueError, OSError) as exc:
            raise gcmd.error(str(exc)) from exc

    def _interlocks(self):
        door = self.board._door_policy_query()
        if door['reject']:
            raise FactoryError('Door policy readback failed')
        if door['enabled'] and not (door['front_door_closed'] and door['lid_closed']):
            raise FactoryError('Close the front door and top cover')
        raw = self.board._fresh_inputs()['raw']
        if raw.get('tray') != 0 or raw.get('bin') != 0:
            raise FactoryError('Seat the platform tray and waste bin')
        return door

    def start(self, gcmd, unload=False):
        board = self.board
        tool = gcmd.get('TOOL', '').upper()
        if tool not in ('T0', 'T1'):
            raise FactoryError('Choose TOOL=T0 or T1')
        require_idle(board)
        tools = self.printer.lookup_object('inventure_tools', None)
        if getattr(getattr(tools, 'print_start', None), 'pending', False):
            raise FactoryError('Wait for PRINT_START to finish')
        monitor = board.filament_jam.monitor
        if monitor.owned_tool is not None or monitor._materials() is not None:
            raise FactoryError('Finish the current material session before servicing the spool')
        if not board.allow_actuators or not board.door_policy_global or not board._factory_motion_available(int(tool[1])):
            raise FactoryError('Spool service requires the R30 factory motion and door policy ABI')
        if unload and monitor.source(tool) == 'CASSETTE':
            raise FactoryError('The selected source is a cassette. Use Cassette Unload for this tool.')
        target = gcmd.get_float('TEMP', minval=180., maxval=board.nozzle_service_target_max)
        self._interlocks()
        run = dict(id=secrets.token_hex(8), prompt=None, flow=False, retracted=False, finish=False,
                   paused=False, unload=unload)
        options = CommandOptions(gcmd, TOOL=tool, TARGET=target, SPEED_PROFILE='OEM',
                                 E_SPEED=SPOOL_SPEED, FEEDER=0, MONITOR=0)
        board._factory_start(options, enter_service=True,
                             operation='SPOOL_UNLOAD' if unload else 'SPOOL_LOAD', spool_run=run)

    def command(self, gcmd):
        action = gcmd.get('ACTION', 'STATUS').upper()
        keys = set(gcmd.get_command_parameters()) - {'ACTION'}
        board = self.board
        try:
            context = board.load_test_context
            run = ((context or {}).get('factory') or {}).get('spool_run')
            if action == 'STATUS' and not keys:
                gcmd.respond_info('INVENTURE_SPOOL_LOAD '+json.dumps(
                    self.status(context) if run else self.last, sort_keys=True))
                return
            if action in ('START', 'UNLOAD') and keys == {'TOOL', 'TEMP'}:
                self.start(gcmd, unload=action == 'UNLOAD')
                return
            if action not in ('FLOW', 'RETRACTED', 'FINISH', 'CANCEL') or keys != {'RUN'}:
                raise FactoryError('Use START or UNLOAD with TOOL and TEMP, STATUS, or answer the current RUN prompt')
            if not run or run['id'] != gcmd.get('RUN'):
                raise FactoryError('This spool loading prompt expired')
            if action == 'CANCEL':
                board.cmd_control_stop(gcmd)
                return
            if run['prompt'] != action or (action == 'FINISH' and board.reactor.monotonic() >= run['until']):
                raise FactoryError('Wait for the current spool loading prompt')
            if action in ('FLOW', 'RETRACTED'):
                run.update(flow=action == 'FLOW', retracted=action == 'RETRACTED', prompt=None)
            else:
                self._interlocks()
                if board.load_test_context is not context or run['prompt'] != 'FINISH':
                    raise FactoryError('This spool loading prompt expired')
                run.update(finish=True, prompt=None)
            self.printer.send_event('inventure:procedure_display')
        except (ValueError, OSError) as exc:
            raise gcmd.error(str(exc)) from exc

    @staticmethod
    def status(context, phase='running', reason=None):
        f = context['factory']
        run = f['spool_run']
        prompt = run['prompt'] if phase == 'running' else None
        return dict(run=run['id'], tool='T%d' % context['tool'], phase=phase,
                    operation='UNLOAD' if run['unload'] else 'LOAD',
                    stage=f['phase'], reason=reason, prompt=prompt,
                    close_doors=prompt == 'FINISH' and run['paused'],
                    target_c=context['target'], nominal_e_mm=round(f['e_sent_steps']/E_STEPS_PER_MM, 3),
                    flow_confirmed_by_operator=run['flow'], source_saved=phase == 'done' and not run['unload'],
                    removal_confirmed_by_operator=run['unload'] and run['finish'])

    @staticmethod
    def prompt(run):
        if run['prompt'] != 'FINISH':
            return PROMPTS[run['prompt']]
        message, lines, label = REMOVE_PROMPT if run['operation'] == 'UNLOAD' else CLEANUP_PROMPT
        if run['close_doors']:
            message += ' Close the front door and lid.'
            lines += ('Close front door and lid',)
        return message + ' Then confirm.', lines, label

    def factory_action(self, context, action):
        board = self.board
        f = context['factory']
        run = f['spool_run']
        if action['kind'] == 'spool_feed':
            if f['move'] is not None:
                return board._factory_poll_move(context)
            p = f['parameters']
            press = f['motion_legs'].get('selector_press', {})
            if (f['mode'] or f['snapshot'].get('running') or not f['selection_commanded']
                    or press.get('reason') != 'completed' or not context['ready_latched']
                    or tuple(f['position'][:2]) != (p['service_x'], p['service_y'])):
                raise FactoryError('Spool feed requires the hot selected nozzle at the front point and stopped feeders')
            self._interlocks()
            if board.load_test_context is not context:
                return None
            board._factory_begin_move(context, action)
            if f['move'] is None:
                raise FactoryError('The MCU did not start the bounded extruder move')
            run['prompt'] = 'RETRACTED' if run['unload'] else 'FLOW'
            self.printer.send_event('inventure:procedure_display')
            board.gcode.respond_info('%s  RUN=%s' % (PROMPTS[run['prompt']][0], run['id']))
            return None
        now = board.reactor.monotonic()
        if 'until' not in run:
            door = self._interlocks()
            if board.load_test_context is not context:
                return None
            f['heat_started'] = False
            board._load_test_output(context, 0)
            context.update(ready_latched=False, deadline=f['total_deadline'])
            if door['enabled']:
                self._stop_outputs(context)
                door = board._door_policy_query()
                if board.load_test_context is not context:
                    return None
                if door['reject'] or door['motor_busy'] or door['lock_command_mask']:
                    raise FactoryError('The MCU did not confirm that the door locks released')
                f.update(session=False, reference_valid=False, homed=[], snapshot={}, position=[0., 0., 0.])
                context['output_token'] = None
                run['paused'] = True
            run.update(until=min(now + WAIT_SECONDS, f['total_deadline']), prompt='FINISH')
            self.printer.send_event('inventure:procedure_display')
            board.gcode.respond_info('%s  RUN=%s' % (self.prompt(self.status(context))[0], run['id']))
        if now >= run['until']:
            raise FactoryError('Spool cleanup was not confirmed in time')
        if not run['finish']:
            return None
        self._interlocks()
        return dict(rehome=False) if board.load_test_context is context else None

    def paused_tick(self, context):
        board = self.board
        f = context['factory']
        run = f['spool_run']
        board._load_test_safety(context)
        if board.reactor.monotonic() >= run['until']:
            raise FactoryError('Spool cleanup was not confirmed in time')
        if not run['finish']:
            return
        self._interlocks()
        if board.load_test_context is context:
            f.update(token=board._control_next_token(), sequence=-1, action=None, resume=dict(rehome=True))
            run['paused'] = False

    def _stop_outputs(self, context):
        state = self.board._control_query(2)
        if (self.board.load_test_context is not context or state['mode'] != 'SERVICE'
                or any(state[key] for key in ('reject', 'armed', 'active', 'fault', 'latched'))):
            raise FactoryError('The MCU did not confirm that service outputs stopped')

    def complete(self, context):
        self._stop_outputs(context)
        if not context['factory']['spool_run']['unload']:
            self.board.filament_jam.monitor.set_source('T%d' % context['tool'], 'EXTERNAL')

    def load_temperature(self, tool, material):
        catalog = SUPPORT_MATERIALS if tool else MODEL_MATERIALS
        if type(tool) is not int or tool not in (0, 1) or material not in dict(catalog):
            raise FactoryError('Choose a material from the current spool catalogue')
        preset = lookup(material).load_unload_temperature_c
        if material in (127, 128):
            preset = self.board.material_service.profiles['T%d' % tool].get('load_temp', 210.)
        return preset

    def menu_material(self, menu, tool, material):
        name = 'T%d' % tool
        main_target = main_temperature(self.board, tool)
        preset = self.load_temperature(tool, material)
        target = main_target if main_target is not None else preset
        parent = 'spool_catalog_support' if tool else 'spool_catalog_model'
        options = [('Back', ('request', dict(action=parent)))]
        if 180. <= target <= self.board.nozzle_service_target_max:
            options.append(('Load at %g C' % target, ('spool_start', dict(
                TOOL=name, TEMP=target, material=material, main_target=main_target))))
        if main_target is None:
            options.append(('Set temperature', ('spool_temperature', dict(TOOL=name, tool=tool, material=material))))
        elif len(options) == 1:
            options.append(('Use 180-%g C in Fluidd' % self.board.nozzle_service_target_max, None))
        return menu._set_view('choice', name+' Load from spool', options, data=dict(action='spool_load'))

    def menu_unload(self, menu, tool):
        name = 'T%d' % tool
        main_target = main_temperature(self.board, tool)
        preset = main_target
        if preset is None:
            params = self.board.material_service.parameters(dict(TOOL=name), 'UNLOAD')
            preset = None if params['target_requires_override'] else params['target']
        page = 'support_material' if tool else 'model_material'
        options = [('Back', ('operator_page', dict(page=page)))]
        if preset is not None and 180. <= preset <= self.board.nozzle_service_target_max:
            options.append(('Unload at %g C' % preset, ('spool_start', dict(
                TOOL=name, TEMP=preset, unload=True, main_target=main_target))))
        if main_target is None:
            options.append(('Set temperature', ('spool_temperature', dict(TOOL=name, tool=tool, unload=True))))
        elif len(options) == 1:
            options.append(('Use 180-%g C in Fluidd' % self.board.nozzle_service_target_max, None))
        return menu._set_view('choice', name+' Unload from spool', options, data=dict(action='spool_unload'))

    def menu_temperature(self, menu, tool, unload=False, material=None, page=0):
        name = 'T%d' % tool
        if unload and self.unload_source(tool, 'EXTERNAL') == 'CASSETTE':
            return menu.open('unload_' + name.lower())
        if main_temperature(self.board, tool) is not None:
            return self.menu_unload(menu, tool) if unload else self.menu_material(menu, tool, material)
        parent = (dict(action='spool_unload_'+name.lower()) if unload
                  else dict(action='spool_load', tool=tool, material_id=material))
        options = temperature_options(
            self.board.nozzle_service_target_max, page, ('request', parent),
            lambda temp: ('spool_start', dict(TOOL=name, TEMP=temp, unload=unload,
                                              material=material, main_target=None)),
            lambda next_page: ('spool_temperature',
                               dict(tool=tool, unload=unload, material=material, page=next_page)))
        title = name+(' Unload temperature' if unload else ' Spool temperature')
        return menu._set_view('choice', title, options, data=dict(action='spool_unload' if unload else 'spool_load'))

    def result_view(self, menu, context):
        factory = context['factory']
        operation = factory['operation']
        report = context.get('material_result') or {}
        terminal = (report.get('factory') or {}).get('result') or {}
        phase = report.get('phase')
        reason = report.get('reason')
        if phase not in ('stopped', 'failed') and not (
                phase == 'done' and terminal.get('success') is True
                and terminal.get('terminal') in self.terminals[operation]):
            phase, reason = 'failed', 'Missing confirmation of material operation'
        menu.last = report
        tools = self.printer.lookup_object('inventure_tools', None)
        if getattr(getattr(tools, 'print_start', None), 'pending', False):
            menu.view = None
            menu._wake()
            return
        action = 'UNLOAD' if operation in ('UNLOAD', 'SPOOL_UNLOAD') else 'LOAD'
        return material_result_view(menu, context['tool'], action, phase, reason,
                                    dialog=bool(factory.get('interactive_material') or factory.get('spool_run')))

    def menu_view(self, menu, context):
        run = self.status(context)
        stage, prompt = run['stage'], run['prompt']
        key = (run['run'], stage, prompt, menu._binding())
        if menu.view is not None and not menu.view.used and menu.last_native_key == key:
            return menu.view
        menu.last_native_key = key
        title = PHASE_TITLES.get(stage, 'Load from spool')
        options = [(title, None)]
        if prompt:
            _, lines, button = self.prompt(run)
            options.extend((line, None) for line in lines)
            options.append((button, ('spool_command', dict(ACTION=prompt, RUN=run['run']))))
        else:
            options.append(('%s / %g C' % (run['tool'], run['target_c']), None))
        options.append(('Cancel', ('cancel_request', {})))
        icons = {'HEAT': 'project:heat_nozzle', 'SPOOL_CLEANUP': 'activity:warning'}
        view = menu._set_view('running', title, options,
                              data=dict(action='spool_load', phase=stage, tool=run['tool']),
                              icon=icons.get(stage), animated=stage == 'HEAT')
        if prompt:
            view.selected = len(lines) + 1
        return view

    def fluidd(self, menu, context=None):
        f = (context or {}).get('factory') or {}
        run = self.status(context) if f.get('spool_run') else None
        key = None
        if run and run['prompt']:
            key = ('spool', run['run'], run['prompt'])
            title = '%s - %s' % (PHASE_TITLES[run['stage']], run['tool'])
            message, _, label = self.prompt(run)
            command = 'INVENTURE_SPOOL_LOAD ACTION=%s RUN='+run['run']
            buttons = [(label, command % run['prompt']), ('Cancel', command % 'CANCEL')]
        elif f.get('material_prompt') is not None:
            cassette = self.board.material_service.status()
            if cassette['prompt'] is not None:
                key = ('cassette', cassette['session'], cassette['prompt'])
                title = '%s Cassette - Waste bin' % cassette['tool']
                message = 'The nozzle is hot. Feed or retract a portion, or finish and turn off the heater.'
                suffix = ' TOOL={tool} SESSION={session} PROMPT={prompt}'.format(**cassette)
                buttons = [
                    ('Feed 5 mm', 'INVENTURE_MATERIAL ACTION=MORE DIR=LOAD MM=5'+suffix),
                    ('Retract 5 mm', 'INVENTURE_MATERIAL ACTION=MORE DIR=UNLOAD MM=5'+suffix),
                    ('Finish / heaters off', 'INVENTURE_MATERIAL ACTION=FINISH'+suffix),
                ]
        if key == self.dialog:
            return
        emit = menu.gcode.respond_raw
        if self.dialog is not None:
            emit('// action:prompt_end')
        self.dialog = key
        if key is None:
            return
        menu._close_menu_dialog()
        emit('// action:prompt_begin '+title)
        emit('// action:prompt_text '+message)
        for label, command in buttons:
            emit('// action:prompt_button %s|%s' % (label, command))
        emit('// action:prompt_show')


def load_config(config):
    return SpoolLoad(config)
