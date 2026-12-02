# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure the five r0323 contact pads and supply the native Klipper mesh."""
from hashlib import sha256
import json
import logging
from pathlib import Path
import re

from .bed_mesh import ZMesh
from .inventure_factory_core import XY_STEPS_PER_MM
from .inventure_fluidd import require_idle
from .inventure_leveling_transport import PlatformLevelTransport, raw_point, start
from .inventure_platform_level import CORNERS, POINTS, STEPS_PER_MM, _measure, _new_run


DEFAULT = 'inventure_pads'
GRID_COUNT = 21
PROFILE_NAME = re.compile(r'[a-z0-9][a-z0-9_.-]{0,47}')


def profile_name(value):
    name = value.lower()
    if not PROFILE_NAME.fullmatch(name) or name in ('auto', 'none'):
        raise ValueError('Specify a mesh profile name using letters, digits, dot, dash or underscore')
    return name


def height_at(u, v, heights):
    # Interpolate within the four triangles that share the center pad. Each
    # ray from the center meets a rectangle edge between two measured pads.
    radius = max(abs(u), abs(v))
    if not radius:
        return heights[2]
    if abs(u) >= abs(v):
        low, high = (0, 3) if u > 0 else (1, 4)
        along = v
    else:
        low, high = (4, 3) if v > 0 else (1, 0)
        along = u
    fraction = (along / radius + 1.) / 2.
    return (1. - radius) * heights[2] + radius * (heights[low] + fraction * (heights[high] - heights[low]))


def build_mesh(record, name, center=None):
    center = record['center_xy'] if center is None else center
    min_x, min_y = raw_point(POINTS[1], center)
    max_x, max_y = raw_point(POINTS[3], center)
    params = dict(min_x=min_x, max_x=max_x, min_y=min_y, max_y=max_y,
                  x_count=GRID_COUNT, y_count=GRID_COUNT, mesh_x_pps=0, mesh_y_pps=0, algo='direct',
                  tension=.2)
    positions = [2. * i / (GRID_COUNT - 1) - 1. for i in range(GRID_COUNT)]
    heights = [steps / STEPS_PER_MM for steps in record['heights_steps']]
    mesh = ZMesh(params, name)
    mesh.build_mesh([[height_at(u, v, heights) for u in positions] for v in positions])
    return mesh


def service_head_xy(factory, motion):
    # Use the released-switch frame shared by the five contact coordinates.
    # While seeking a limit the old reference is no longer usable.
    move = factory['move']
    if not {'X', 'Y'}.issubset(factory['homed']) or (move and move['home'] and move['action']['axis'] in ('X', 'Y')):
        return None
    x, y = factory['position'][:2]
    if move and (motion.get('run'), motion.get('token')) == move['identity']:
        if motion.get('phase') in ('failed', 'stopped'):
            return None
        a, b = [motion['drivers'][axis]['sent'] * (1 if count > 0 else -1)
                for axis, count in zip(('A', 'B'), move['counts'][:2])]
        x += (a + b) / (2 * XY_STEPS_PER_MM)
        y += (a - b) / (2 * XY_STEPS_PER_MM)
    return [round(x, 3), round(y, 3)]


class MeshMeasurement(PlatformLevelTransport):
    def execute(self):
        run = self.run
        yield from self.prepare()
        run['phase'] = 'heating'
        yield from self.heat_and_select_t0()
        run['phase'] = 'reference'
        depth, datum = yield from self.center_reference()
        if type(depth) is not int or type(datum) is not int or not 0 <= datum < depth:
            raise ValueError('Invalid PE12/PC14 center reference')
        run['heights_steps'][2] = 0
        run['measurement_count'] = 1
        yield from self.prepare_sampling(depth)
        yield from _measure(self, run, CORNERS, depth)
        run.update(phase='finishing', next_point=None)
        yield from self.finish()
        # Published only after the factory owner verifies terminal motion,
        # heater cutoff, PC13/PC14/PE12 and STOP acknowledgment.
        run['_pending_result'] = {}
        yield dict(kind='done', success=True, terminal='PLATFORM_LEVEL')


class PadMesh:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.gcode = printer.lookup_object('gcode')
        self.reactor = printer.get_reactor()
        self.bed = printer.load_object(config, 'bed_mesh')
        self.gm = printer.lookup_object('gcode_move')
        if self.gm.move_transform is not self.bed or self.bed.fade_end != self.bed.FADE_DISABLE:
            raise config.error('Inventure pad mesh requires sole use of the bed_mesh transform with fade disabled')
        # Preview must never alter native Home, manual jogging or SERVICE moves.
        # gcode_move binds directly to toolhead when the printer becomes Ready.
        self.gm.move_transform = None
        self.max_span = config.getfloat('max_bed_span', .8, above=0., maxval=.8)
        self.path = Path(printer.get_start_args()['config_file']).absolute().with_name('inventure_pad_mesh.json')
        self.records = {}
        self.selected = self.preview = self.applied = self.error = None
        self.run = None
        self.measuring = False
        self.board = None
        self.timer = self.reactor.register_timer(self._complete)
        printer.register_event_handler('klippy:ready', self._ready)
        printer.register_event_handler('klippy:shutdown', self.release)
        for name, handler in (('BED_MESH_CALIBRATE', self.cmd_calibrate),
                              ('BED_MESH_PROFILE', self.cmd_profile),
                              ('BED_MESH_CLEAR', self.cmd_clear),
                              ('BED_MESH_OFFSET', self.cmd_offset),
                              ('INVENTURE_PAD_MESH_STATUS', self.cmd_status),
                              ('INVENTURE_PAD_MESH_CANCEL', self.cmd_cancel)):
            self.gcode.register_command(name, None)
            self.gcode.register_command(name, self._checked(handler), desc='Inventure PC14 pad mesh')

    def _checked(self, handler):
        def checked(gcmd):
            try:
                return handler(gcmd)
            except (OSError, ValueError) as exc:
                raise gcmd.error(str(exc)) from exc
        return checked

    def _references(self):
        run = getattr(self.board, 'platform_level_run', None)
        if run and run.get('phase') != 'saved' and run.get('prompt_id', 0):
            raise ValueError('Finish and save the current platform leveling before using the pad mesh')
        level = self.path.with_name('inventure_platform_level.json')
        pad = self.path.with_name('inventure_nozzle_pad.json')
        try:
            body = level.read_bytes()
            record = json.loads(body)
            if (not isinstance(record, dict) or record.get('schema') != 1
                    or record.get('method') != 'r0323_platform_level'
                    or record.get('source') != 'T0_PC14' or record.get('deformed') is not False):
                raise ValueError('Invalid saved platform leveling')
            return dict(level=sha256(body).hexdigest(), pad=sha256(pad.read_bytes()).hexdigest())
        except (OSError, ValueError) as exc:
            raise ValueError('Finish and save standard platform leveling with a valid tray and FULL nozzle pad calibration') from exc

    def _validate_record(self, record):
        if not isinstance(record, dict):
            raise ValueError('Invalid Inventure mesh profile')
        center = record.get('center_xy')
        heights = record.get('heights_steps')
        refs = record.get('references')
        if (not isinstance(center, list) or len(center) != 2 or
                any(type(x) not in (int, float) or not 0 <= x <= 155 for x in center)
                or not isinstance(heights, list) or len(heights) != len(POINTS)
                or heights[2] != 0 or any(type(h) is not int for h in heights)
                or not isinstance(refs, dict) or set(refs) != {'pad', 'level'}
                or any(not isinstance(h, str) or not re.fullmatch('[a-f0-9]{64}', h) for h in refs.values())):
            raise ValueError('Invalid Inventure mesh profile')
        if max(heights) - min(heights) > self.max_span * STEPS_PER_MM:
            raise ValueError('Pad height span exceeds %.2f mm. Repeat standard platform leveling.' % self.max_span)
        if abs(sum(heights[i] for i in CORNERS)) > 2 * STEPS_PER_MM:
            raise ValueError('Tray center exceeds the 0.50 mm r0323 limit. Check the tray and repeat leveling.')

    def _ready(self):
        self.board = self.printer.lookup_object('inventure_mcu')
        try:
            state = json.loads(self.path.read_bytes())
            if not isinstance(state, dict) or state.get('schema') != 1 or not isinstance(state.get('profiles'), dict):
                raise ValueError('Invalid Inventure mesh file')
            records = state['profiles']
            selected = state.get('selected')
            if selected is not None and (not isinstance(selected, str) or selected not in records):
                raise ValueError('Invalid Inventure mesh selection')
            for name, record in records.items():
                if profile_name(name) != name:
                    raise ValueError('Invalid Inventure mesh name')
                self._validate_record(record)
            self.records, self.selected = records, selected
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            self.error = str(exc)
            logging.warning('Cannot read the Inventure pad mesh: %s', exc)
        self._update_profiles()
        self._show(self.selected)

    def _update_profiles(self):
        profiles = {}
        for key, record in self.records.items():
            profile = build_mesh(record, key)
            profiles[key] = dict(points=profile.get_probed_matrix(), mesh_params=profile.get_mesh_params())
        self.bed.pmgr.profiles = profiles

    def _show(self, name):
        self.preview = name
        self.bed.set_mesh(build_mesh(self.records[name], name) if name else None)

    def _save(self, records, selected):
        self.board._write_calibration_file(self.path, dict(schema=1, selected=selected, profiles=records))
        self.records, self.selected, self.error = records, selected, None
        self._update_profiles()
        self._show(selected)

    def _idle(self):
        if self.measuring or self.applied is not None:
            raise ValueError('Finish or cancel the current pad mesh or print first')
        tools = self.printer.lookup_object('inventure_tools')
        if tools.print_start.pending:
            raise ValueError('PRINT_START is preparing a file')
        require_idle(self.board)

    def resolve(self, request):
        if request == 'NONE':
            return None
        if self.error:
            raise ValueError('Saved mesh is unreadable. Measure a new mesh or use MESH=NONE.')
        name = self.selected if request == 'AUTO' else profile_name(request)
        if name is None:
            return None
        if name not in self.records:
            raise ValueError('Mesh profile %s is unavailable. Measure it or use MESH=NONE.' % name)
        if self.records[name]['references'] != self._references():
            raise ValueError('Mesh %s predates the saved platform or nozzle calibration. Remeasure it or use MESH=NONE.' % name)
        return name

    def apply(self, name, tools):
        if name is None:
            return
        name = self.resolve(name)
        center = (tools.home.pad_x, tools.home.pad_y)
        mesh = build_mesh(self.records[name], name, center)
        self.bed.set_mesh(mesh)
        self.gm.set_move_transform(self.bed)
        self.applied = name
        self.tool_offset(tools.origin)

    def tool_offset(self, xyz):
        if self.applied is not None:
            self.bed.get_mesh().set_mesh_offsets((-xyz[0], -xyz[1]))
            self.gm.reset_last_position()

    def release(self, *args):
        if self.applied is None:
            return
        self.applied = None
        head = self.printer.lookup_object('toolhead')
        self.gm.move_transform = None
        self.gm.move_with_transform = head.move
        self.gm.position_with_transform = head.get_position
        self._show(self.preview)

    def cmd_calibrate(self, gcmd):
        args = gcmd.get_command_parameters()
        if args.keys() - {'PROFILE', 'PREVIEW'}:
            raise ValueError('Use BED_MESH_CALIBRATE [PROFILE=name] [PREVIEW=1]')
        name = profile_name(gcmd.get('PROFILE', DEFAULT))
        if gcmd.get_int('PREVIEW', 0, minval=0, maxval=1):
            return gcmd.respond_info('Inventure mesh | Four corner pads and center, PC14 on T0. Level the platform first.')
        self._idle()
        refs = self._references()
        run = self.run = _new_run()
        run.update(profile=name, references=refs, _mesh_capture=True)
        try:
            start(self.board, gcmd, run, transport=MeshMeasurement)
        except Exception as exc:
            run.update(phase='failed', error=str(exc))
            raise
        self.measuring = True
        self.reactor.update_timer(self.timer, self.reactor.NOW)
        gcmd.respond_info('Inventure mesh | Measuring five pads with T0')

    def _complete(self, now):
        run = self.run
        if self.printer.is_shutdown():
            run.update(phase='failed', error='Klipper shut down before the mesh was saved')
        if run['phase'] not in ('candidate', 'failed', 'cancelled'):
            return now + .25
        self.measuring = False
        if run['phase'] == 'candidate':
            try:
                if run['references'] != self._references():
                    raise ValueError('Platform or nozzle calibration changed during pad measurement')
                record = dict(center_xy=run['t0_center_xy_mm'], references=run['references'],
                              heights_steps=[run['heights_steps'][i] for i in range(len(POINTS))])
                self._validate_record(record)
                self._save(dict(self.records, **{run['profile']: record}), run['profile'])
                run['phase'] = 'saved'
            except (KeyError, OSError, ValueError) as exc:
                run.update(phase='failed', error=str(exc))
        message = {'saved': 'Saved ' + run['profile'], 'cancelled': 'Cancelled', 'failed': run['error']}
        self.gcode.respond_info('Inventure mesh | '+message[run['phase']])
        return self.reactor.NEVER

    def cmd_profile(self, gcmd):
        args = gcmd.get_command_parameters()
        if len(args) != 1 or args.keys() - {'LOAD', 'SAVE', 'REMOVE'}:
            raise ValueError('Use BED_MESH_PROFILE LOAD=name, SAVE=name or REMOVE=name')
        self._idle()
        operation, requested = next(iter(args.items()))
        name = profile_name(requested)
        records, selected = dict(self.records), self.selected
        if operation == 'REMOVE':
            if name not in records:
                raise ValueError('Unknown mesh profile '+name)
            del records[name]
            if selected == name:
                selected = None
        elif operation == 'SAVE':
            if self.preview is None:
                raise ValueError('Measure or load a mesh before saving a copy')
            records[name] = self.records[self.resolve(self.preview)]
            selected = name
        else:
            selected = self.resolve(name)
        self._save(records, selected)
        gcmd.respond_info('Inventure mesh | %s %s' % (operation.capitalize(), name))

    def cmd_clear(self, gcmd):
        self._idle()
        self._show(None)
        gcmd.respond_info('Inventure mesh | Preview cleared. Saved selection for PRINT_START is %s.'
                          % (self.selected or 'NONE'))

    def cmd_offset(self, gcmd):
        raise ValueError('The R30 tool owner applies the mesh offsets for T0 and T1')

    def cmd_cancel(self, gcmd):
        if not self.measuring or self.run['phase'] in ('candidate', 'failed', 'cancelled'):
            raise ValueError('No pad measurement to cancel')
        self.board._stop_platform_level(gcmd, self.run)

    def cmd_status(self, gcmd):
        gcmd.respond_info('INVENTURE_PAD_MESH '+json.dumps(self.get_status(self.reactor.monotonic()), sort_keys=True))

    def _tune_status(self, run, now):
        context = getattr(self.board, 'load_test_context', None) or {}
        factory = context.get('factory') or {}
        level_run = factory.get('platform_level_run')
        mechanical = getattr(self.board, 'platform_level_run', None) or {}
        reviewing = mechanical.get('phase') == 'candidate'
        run = level_run if level_run is not None else mechanical if reviewing else run
        preview = self.records.get(self.preview, {})
        measuring = self.measuring or level_run is not None
        live = bool(run) and (measuring or reviewing or run.get('phase') in ('failed', 'cancelled'))
        geometry = getattr(getattr(self.board, 'nozzle_offsets', None), 'pad_geometry', None)
        live_center = run.get('t0_center_xy_mm') if live else None
        center = live_center or preview.get('center_xy') or (geometry[0][:2] if geometry else None)
        heights = run.get('heights_steps', {}) if live_center is not None else dict(
            enumerate(preview.get('heights_steps', ())))
        pads = [] if center is None else [
            dict(xy=raw_point(point, center), height=heights[i] / STEPS_PER_MM if i in heights else None)
            for i, point in enumerate(POINTS)]
        point = (2 if run['phase'] == 'reference' else run.get('next_point')) if measuring else None
        service = None
        if factory:
            service = dict(head_xy=None, nozzles=None, limits_xy=None)
            reports_position = level_run is not None or 'native_homing' in factory
            if reports_position:
                service['limits_xy'] = [factory['parameters'][key] for key in ('min_x', 'min_y', 'max_x', 'max_y')]
                service['head_xy'] = service_head_xy(factory, context.get('motion') or {})
            if reports_position or 'pad_run_id' in context:
                targets = [0., 0.]
                if factory['heat_started']:
                    if 'dual_heaters' in factory:
                        for heater in factory['dual_heaters']:
                            targets[heater['tool']] = heater['target']
                    else:
                        targets[context['tool']] = context['target']
                service['nozzles'] = [dict(actual=self.board.panel_temperature(tool, now)[0], target=target)
                                      for tool, target in enumerate(targets)]
        return dict(pads=pads, next_pad=point, service=service)

    def get_status(self, now):
        run = self.run or {}
        record = self.records.get(self.selected) or {}
        points = [dict(xy=raw_point(point, record['center_xy']), height=sample / STEPS_PER_MM)
                  for point, sample in zip(POINTS, record.get('heights_steps', []))]
        return dict(phase=run.get('phase', 'idle'), busy=self.measuring, measured=run.get('measurement_count', 0),
                    total=len(POINTS), points=points, selected=self.selected, preview=self.preview,
                    tune=self._tune_status(run, now),
                    applied=self.applied, error=(run.get('error') if run.get('phase') == 'failed' else self.error))

    def menu_view(self, menu, progress=False):
        state = self.get_status(self.reactor.monotonic())
        # Update the OLED only on a stage or measurement change.
        key = (self.run['run_id'], state['phase'], state['measured'], state['error']) if progress else None
        if (progress and menu.view is not None and menu.view.data.get('pad_mesh_progress') == key
                and (not self.measuring or (menu.view.deadline > self.reactor.monotonic()
                                            and menu.view.binding == menu._binding()))):
            return menu.view
        if self.measuring:
            title = {'preparing': 'Prepare platform', 'heating': 'Heat T0', 'reference': 'Measure center',
                     'finishing': 'Park platform'}.get(state['phase'], 'Bed mesh %d/5' % state['measured'])
            choices = [('Cancel', ('pad_mesh', {'command': 'INVENTURE_PAD_MESH_CANCEL'}))]
        else:
            title = {'saved': 'Bed mesh saved', 'cancelled': 'Bed mesh cancelled'}.get(
                state['phase'], 'Bed mesh') if progress else 'Bed mesh'
            choices = [('Back', ('operator_page', {'page': 'klipper_control'})),
                       ('Measure 5 pads', ('pad_mesh', {'command': 'BED_MESH'}))]
            if state['error']:
                choices.append((state['error'], None))
            if self.selected:
                choices.append(('Profile: ' + self.selected, None))
        kind = 'choice' if self.measuring or progress else 'confirm'
        return menu._set_view(kind, title, choices, data={'pad_mesh_progress': key},
                              icon='leveling:0x0802A218', animated=self.measuring)


def load_config(config):
    return PadMesh(config)
