# SPDX-License-Identifier: GPL-3.0-or-later
"""r0323 external-spool loading on the R30 factory transport."""
import json
import secrets

from .inventure_factory_core import E_STEPS_PER_MM, FactoryError
from .inventure_filament_core import SPOOL_SPEED
from .inventure_fluidd import require_idle
from .inventure_material_service import CommandOptions, WAIT_SECONDS
from .inventure_materials_core import lookup


LOAD_MM = 250.
PHASE_TITLES = {
    'HOME': 'Homing for spool', 'PARK': 'Moving to waste bin',
    'SWITCH': 'Selecting nozzle', 'HEAT': 'Heating nozzle',
    'SPOOL_FRONT': 'Moving to front', 'SPOOL_FEED': 'Loading material',
    'SPOOL_CLEANUP': 'Hot nozzle', 'SPOOL_RETURN': 'Returning to bin',
}
PROMPTS = {
    'FLOW': ('Guide filament through the tube to the extruder. Confirm when you see it flow.',
             ('Guide filament to extruder', 'Watch for flow'), 'Filament is flowing'),
    'FINISH': ('The nozzle is hot. Remove the extruded material, close the front door and lid, and confirm.',
               ('Remove extruded material', 'Close front door and lid'), 'Material removed'),
}


def program(plan):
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
    yield from plan._phase('SPOOL_FEED')
    result = yield dict(kind='spool_feed', e=LOAD_MM, speed=SPOOL_SPEED, leg='spool_feed')
    if not result['ok'] or not result['sent_steps']:
        raise FactoryError('Spool feed reached 250 mm without confirmed flow')
    yield from plan._phase('SPOOL_CLEANUP')
    resume = yield dict(kind='spool_cleanup')
    if resume['rehome']:
        # A door-access pause releases holding torque. Recover the reference
        # before the OEM side approach to the waste bin.
        yield from plan.home(y_first=True)
    yield from plan._phase('SPOOL_RETURN')
    yield from plan._move(return_x, p['center_y'], leg='spool_return')
    yield from plan.position_bin()
    yield from plan._phase('DONE')
    yield dict(kind='done', success=True, terminal='SPOOL_LOAD',
               flow_confirmed_by_operator=True, cleaning_done=False)


class SpoolLoad:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.board = self.printer.lookup_object('inventure_mcu')
        self.last = {'phase': 'idle'}
        self.dialog = None
        self.board.spool_load = self
        self.board.gcode.register_command('INVENTURE_SPOOL_LOAD', self.command,
                                         desc='Control manual external spool loading')

    def _interlocks(self, require_closed=False):
        door = self.board._door_policy_query()
        if door['reject']:
            raise FactoryError('Door policy readback failed')
        if (require_closed or door['enabled']) and not (door['front_door_closed'] and door['lid_closed']):
            raise FactoryError('Close the front door and top cover')
        raw = self.board._fresh_inputs()['raw']
        if raw.get('tray') != 0 or raw.get('bin') != 0:
            raise FactoryError('Seat the platform tray and waste bin')
        return door

    def start(self, gcmd):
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
            raise FactoryError('Finish the current material session before loading from spool')
        if not board.allow_actuators or not board.door_policy_global or not board._factory_motion_available(int(tool[1])):
            raise FactoryError('Spool loading requires the R30 factory motion and door policy ABI')
        target = gcmd.get_float('TEMP', minval=180., maxval=board.nozzle_service_target_max)
        self._interlocks()
        run = dict(id=secrets.token_hex(8), prompt=None, flow=False, finish=False, paused=False)
        options = CommandOptions(gcmd, TOOL=tool, TARGET=target, SPEED_PROFILE='OEM',
                                 E_SPEED=SPOOL_SPEED, FEEDER=0, MONITOR=0)
        board._factory_start(options, enter_service=True, operation='SPOOL_LOAD', spool_run=run)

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
            if action == 'START' and keys == {'TOOL', 'TEMP'}:
                self.start(gcmd)
                return
            if action not in ('FLOW', 'FINISH', 'CANCEL') or keys != {'RUN'}:
                raise FactoryError('Use START with TOOL and TEMP, STATUS, or FLOW, FINISH, CANCEL with RUN')
            if not run or run['id'] != gcmd.get('RUN'):
                raise FactoryError('This spool loading prompt expired')
            if action == 'CANCEL':
                board.cmd_control_stop(gcmd)
                return
            if run['prompt'] != action or (action == 'FINISH' and board.reactor.monotonic() >= run['until']):
                raise FactoryError('Wait for the current spool loading prompt')
            if action == 'FLOW':
                run.update(flow=True, prompt=None)
            else:
                self._interlocks(require_closed=True)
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
        return dict(run=run['id'], tool='T%d' % context['tool'], phase=phase,
                    stage=f['phase'], reason=reason, prompt=run['prompt'] if phase == 'running' else None,
                    target_c=context['target'], nominal_e_mm=round(f['e_sent_steps']/E_STEPS_PER_MM, 3),
                    flow_confirmed_by_operator=run['flow'], source_saved=phase == 'done')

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
            run['prompt'] = 'FLOW'
            self.printer.send_event('inventure:procedure_display')
            board.gcode.respond_info('%s  RUN=%s' % (PROMPTS['FLOW'][0], run['id']))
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
            board.gcode.respond_info('%s  RUN=%s' % (PROMPTS['FINISH'][0], run['id']))
        if now >= run['until']:
            raise FactoryError('Spool cleanup was not confirmed in time')
        if not run['finish']:
            return None
        self._interlocks(require_closed=True)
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
        self._interlocks(require_closed=True)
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
        self.board.filament_jam.monitor.set_source('T%d' % context['tool'], 'EXTERNAL')

    def menu_material(self, menu, tool, material):
        name = 'T%d' % tool
        preset = lookup(material).load_unload_temperature_c
        if material in (127, 128):
            preset = self.board.material_service.profiles[name].get('load_temp', 210.)
        parent = 'spool_catalog_support' if tool else 'spool_catalog_model'
        options = [('Back', ('request', dict(action=parent)))]
        if 180. <= preset <= self.board.nozzle_service_target_max:
            options.append(('Load at %g C' % preset, ('spool_start', dict(TOOL=name, TEMP=preset))))
        options.append(('Set temperature', ('spool_temperature', dict(TOOL=name, tool=tool, material=material))))
        return menu._set_view('choice', name+' Load from spool', options, data=dict(action='spool_load'))

    def menu_view(self, menu, context, active):
        if not active:
            menu.active = None
            if self.last.get('run') != context['factory']['spool_run']['id']:
                return menu._info('Spool load ended', 'The previous session ended')
            menu.last = self.last
            if self.last['phase'] == 'done':
                return menu._info('Spool loaded', self.last['tool']+' external spool ready', result=self.last)
            return menu._info('Spool load ended', self.last['reason'] or self.last['phase'], result=self.last)
        run = self.status(context)
        stage, prompt = run['stage'], run['prompt']
        key = (run['run'], stage, prompt, menu._binding())
        if menu.view is not None and not menu.view.used and menu.last_native_key == key:
            return menu.view
        menu.last_native_key = key
        title = PHASE_TITLES.get(stage, 'Load from spool')
        options = [(title, None)]
        if prompt:
            _, lines, button = PROMPTS[prompt]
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
            view.selected = 3
        return view

    def fluidd(self, menu, context=None):
        f = (context or {}).get('factory') or {}
        run = self.status(context) if f.get('spool_run') else None
        key = (run['run'], run['prompt']) if run and run['prompt'] else None
        if key == self.dialog:
            return
        emit = menu.gcode.respond_raw
        if self.dialog is not None:
            emit('// action:prompt_end')
        self.dialog = key
        if key is None:
            return
        menu._close_menu_dialog()
        message, _, label = PROMPTS[run['prompt']]
        emit('// action:prompt_begin %s - %s' % (PHASE_TITLES[run['stage']], run['tool']))
        emit('// action:prompt_text '+message)
        for button, action in ((label, run['prompt']), ('Cancel', 'CANCEL')):
            emit('// action:prompt_button %s|INVENTURE_SPOOL_LOAD ACTION=%s RUN=%s' %
                 (button, action, run['run']))
        emit('// action:prompt_show')


def load_config(config):
    return SpoolLoad(config)
