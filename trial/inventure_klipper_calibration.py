# SPDX-License-Identifier: GPL-3.0-or-later
"""OLED/Fluidd presentation for the existing Klipper PAD and offset owners.

This module sends the same public commands as the Fluidd Nozzle offsets card.
It does not measure, move, derive calibration geometry or write calibration
files. The geometry below is the card's qualified reference tray, shown for
explicit operator review before its acknowledgement is sent to the owner.
"""
import json
import math
import re

from .inventure_fluidd import require_idle
from .inventure_menu_core import MenuError
from .inventure_spool_load import main_temperature


FULL = 'INVENTURE_PAD_CALIBRATE ACTION=START MODE=FULL SCAN=SWEEP'
REFERENCE_TRAY = ('ACK=PAD_GEOMETRY_MEASURED T0_PAD_X=81.70 T0_PAD_Y=68.20 '
                  'T1_PAD_X=70.80 T1_PAD_Y=68.70 T0_Z_MAX=139.50 T1_Z_MAX=137.95 '
                  'Z_CLEARANCE_MM=1 EDGE_TOLERANCE_MM=0.1 PROCEDURE_TIMEOUT=3600')
BACK = ('operator_page', {'page': 'klipper_control'})
PHASES = dict(idle='No measurement running', running='Measuring nozzles',
              awaiting_t0_confirmation='Check selected nozzle', candidate='Review PAD result',
              saved='PAD result saved', stopped='Measurement stopped', failed='Measurement failed')


def _option(label, op, **args):
    return label, ('klipper_calibration', dict(op=op, **args))


def _state(menu):
    owner = menu._obj('inventure_nozzle_offsets')
    if owner is None:
        raise MenuError('Nozzle offset owner is unavailable')
    return owner.get_status(menu.reactor.monotonic())


def _pad(state):
    return state.get('calibration', {}).get('pad') or {}


def _view(menu, title, rows, *, confirm=False, progress=None, animated=False):
    data = dict(klipper_calibration=True)
    if progress is not None:
        data['klipper_calibration_progress'] = progress
    result = menu._set_view('confirm' if confirm else 'choice', title, rows, data=data,
                            icon='project:bed_mesh', animated=animated)
    if progress is not None:
        menu._sync_menu_dialog()
    return result


def _xyz(label, values):
    if values is None:
        return [(label + ': unavailable', None)]
    return [(label + ' (mm)', None)] + [('%s %+.4f' % (axis, value), None)
                                     for axis, value in zip('XYZ', values)]


def _offset_rows(state):
    rows = [('Source: %s / rev %s' % (state.get('source') or 'None', state.get('revision', 0)), None)]
    rows += _xyz('Current T1 carriage', state.get('t1_carriage_mm'))
    if state.get('pending'):
        rows.append(('MCU save pending', None))
    for key in ('waiting', 'error'):
        if state.get(key):
            rows.append((str(state[key]), None))
    return rows


def _snapshot(state):
    """Bind confirmations to the offsets and candidate that were reviewed."""
    return json.dumps({key: state.get(key) for key in
                       ('revision', 'source', 't1_carriage_mm', 'pad_xyz_mm',
                        'oem_xy_residual_mm', 'pending', 'calibration')}, sort_keys=True)


def _review_current(menu, expected):
    state = _state(menu)
    if _snapshot(state) != expected:
        raise MenuError('Nozzle calibration changed; review it again')
    return state


def _guard(menu):
    require_idle(menu.board)
    hotend = getattr(menu.board, 'hotend_maintenance', None)
    if hotend is not None and (hotend.refit_needed or hotend.run is not None or hotend.worker is not None):
        raise MenuError('Finish hotend service and confirm the nozzle is fitted first')
    tools = menu._obj('inventure_tools')
    if tools is not None and tools.print_start.pending:
        raise MenuError('PRINT_START is preparing a file')
    state = _state(menu)
    if not state.get('mcu_abi'):
        raise MenuError('Read the MCU nozzle offsets before calibration')
    if state.get('pending'):
        raise MenuError('Wait for the pending MCU nozzle offset save')
    if _busy(state):
        raise MenuError('Finish the current nozzle calibration first')


def _busy(state):
    return state.get('calibration', {}).get('busy', False)


def _progress(menu, state):
    pad = _pad(state)
    key = (_snapshot(state), pad.get('stage'), pad.get('tool'), state.get('waiting'), state.get('error'))
    now = menu.reactor.monotonic()
    old = menu.view
    if (old is not None and not old.used and old.data.get('klipper_calibration_progress') == key
            and old.binding == menu._binding() and old.deadline > now):
        # A long measurement must not invalidate an unchanged Stop button every
        # 250 ms or expire it while the operator watches the running procedure.
        if _busy(state):
            old.deadline = now + 120.
        return old
    rows = [('Back', BACK)]
    if pad.get('can_stop'):
        rows.append(_option('Stop measurement', 'stop', run_id=pad['run_id']))
    if pad.get('phase') == 'awaiting_t0_confirmation':
        rows.extend([('Physically check T0', None),
                     _option('T0 is selected', 'confirm_t0', run_id=pad['run_id'])])
    if pad.get('phase') == 'candidate' and pad.get('mode') == 'FULL' and not state.get('pending'):
        rows.append(_option('Review / save PAD', 'candidate'))
    if pad.get('tool'):
        rows.append(('Nozzle: ' + pad['tool'], None))
    if pad.get('stage'):
        rows.append((str(pad['stage']).replace('_', ' ').capitalize(), None))
    if pad.get('error'):
        rows.append((str(pad['error']), None))
    rows += _offset_rows(state)
    view = _view(menu, PHASES.get(pad.get('phase'), 'Nozzle calibration'), rows,
                 progress=key, animated=_busy(state))
    if old is not None and old.data.get('klipper_calibration_progress'):
        selected = old.options[old.selected] if old.options else None
        if selected in view.options:
            view.selected = view.options.index(selected)
    return view


def open_menu(menu, progress=False):
    state = _state(menu)
    if progress or _busy(state):
        return _progress(menu, state)
    rows = [('Back', BACK), _option('Read source / XYZ', 'read'),
            _option('FULL / empty nozzles', 'review', prep='EMPTY'),
            _option('FULL / hot retract', 'hot')]
    pad = _pad(state)
    if pad.get('phase') == 'candidate' and pad.get('mode') == 'FULL' and not state.get('pending'):
        rows.append(_option('Review / save PAD', 'candidate'))
    if state.get('pad_xyz_mm') is not None:
        rows.append(_option('Use PAD offsets', 'source_review', source='PAD'))
    if state.get('oem_xy_residual_mm') is not None:
        rows.append(_option('Use OEM offsets', 'source_review', source='OEM'))
    return _view(menu, 'Nozzle offsets / PAD', rows + _offset_rows(state))


def _hot_setup(menu, setup=None):
    if setup is None:
        main = [main_temperature(menu.board, tool) for tool in (0, 1)]
        setup = dict(targets=main[:], retract=[None, None], main=main)
    rows = [_option('Back', 'menu')]
    ready = True
    for tool in (0, 1):
        target, distance, main = setup['targets'][tool], setup['retract'][tool], setup['main'][tool]
        label = 'T%d target: %s' % (tool, 'choose' if target is None else '%g C' % target)
        rows.append((label + ' (main)', None) if main is not None else
                    _option(label, 'field', setup=setup, tool=tool, field='targets'))
        rows.append(_option('T%d retract: %s' % (tool, 'choose' if distance is None else '%g mm' % distance),
                            'field', setup=setup, tool=tool, field='retract'))
        if target is None or not 190. <= target <= 310. or distance is None:
            ready = False
        if main is not None and not 190. <= main <= 310.:
            rows.append(('Set main T%d to 190..310 C' % tool, None))
    if ready:
        rows.append(_option('Review FULL calibration', 'review', prep='RETRACT', setup=setup))
    return _view(menu, 'Hot retract setup', rows)


def _hot_values(menu, setup):
    for tool in (0, 1):
        if main_temperature(menu.board, tool) != setup['main'][tool]:
            raise MenuError('Main T%d target changed; reopen hot preparation' % tool)
        target, distance = setup['targets'][tool], setup['retract'][tool]
        if (target is None or distance is None or not math.isfinite(target) or not math.isfinite(distance)
                or not 190. <= target <= 310. or not .1 <= distance <= 100.):
            raise MenuError('Choose both nozzle temperatures (190..310 C) and retract distances (0.1..100 mm)')
        if setup['main'][tool] is not None and target != setup['main'][tool]:
            raise MenuError('Keep the reviewed main nozzle target')


def dispatch(menu, op='menu', **args):
    if op == 'menu':
        return open_menu(menu)
    if op == 'read':
        menu.gcode.run_script_from_command('INVENTURE_NOZZLE_OFFSETS ACTION=STATUS')
        state = _state(menu)
        return _view(menu, 'Saved nozzle offsets', [_option('Back', 'menu')] + _offset_rows(state)
                     + _xyz('PAD difference', state.get('pad_xyz_mm'))
                     + _xyz('OEM XY residual', state.get('oem_xy_residual_mm')))
    if op == 'hot':
        return _hot_setup(menu, args.get('setup'))
    if op == 'field':
        field, tool, setup = args['field'], args['tool'], args['setup']
        if field not in ('targets', 'retract') or tool not in (0, 1):
            raise MenuError('Unknown hot preparation field')
        if field == 'targets' and setup['main'][tool] is not None:
            raise MenuError('Use the main temperature control to change this target')
        values = range(190, 311, 5) if field == 'targets' else range(1, 101)
        unit = 'C' if field == 'targets' else 'mm'
        return _view(menu, 'T%d %s' % (tool, 'temperature' if field == 'targets' else 'retract'),
                     [_option('Back', 'hot', setup=setup)] +
                     [_option('%d %s' % (value, unit), 'set', **args, value=value) for value in values])
    if op == 'set':
        field, tool, value = args['field'], args['tool'], args['value']
        if (field not in ('targets', 'retract') or tool not in (0, 1) or
                value not in (range(190, 311, 5) if field == 'targets' else range(1, 101))):
            raise MenuError('Invalid hot preparation selection')
        setup = {key: list(values) for key, values in args['setup'].items()}
        if field == 'targets' and setup['main'][tool] is not None:
            raise MenuError('Keep the main nozzle target')
        setup[field][tool] = value
        return _hot_setup(menu, setup)
    if op == 'review':
        _guard(menu)
        prep, setup = args['prep'], args.get('setup')
        if prep not in ('EMPTY', 'RETRACT'):
            raise MenuError('Choose empty nozzles or hot retract preparation')
        if prep == 'RETRACT':
            _hot_values(menu, setup)
        rows = [_option('No / Back', 'menu'),
                ('Tray seated; pad clean', None), ('Measured geometry matches:', None),
                ('T0 X81.70 Y68.20 mm', None), ('T1 X70.80 Y68.70 mm', None),
                ('Z max T0 139.50 mm', None), ('Z max T1 137.95 mm', None),
                ('Clearance 1; edge 0.1 mm', None), ('Timeout 3600 seconds', None)]
        if prep == 'EMPTY':
            rows.append(('Both nozzles are empty', None))
        else:
            rows += [('T%d %g C / retract %g mm' % (tool, setup['targets'][tool], setup['retract'][tool]), None)
                     for tool in (0, 1)]
        state = _state(menu)
        if _pad(state).get('phase') == 'candidate':
            rows.append(('Replaces unsaved result', None))
        rows.append(('Close front door and lid', None))
        rows.insert(1, _option('Checked / Start FULL', 'start', prep=prep, setup=setup, expected=_snapshot(state)))
        return _view(menu, 'Review FULL calibration', rows, confirm=True)
    if op == 'start':
        _guard(menu)
        _review_current(menu, args['expected'])
        prep, setup = args['prep'], args.get('setup')
        if prep not in ('EMPTY', 'RETRACT'):
            raise MenuError('Unknown calibration preparation')
        command = '%s PREP=%s %s' % (FULL, prep, REFERENCE_TRAY)
        if prep == 'RETRACT':
            _hot_values(menu, setup)
            for tool in (0, 1):
                command += ' T%d_TARGET=%g T%d_RETRACT_MM=%g' % (
                    tool, setup['targets'][tool], tool, setup['retract'][tool])
        menu.gcode.run_script_from_command(command)
        return open_menu(menu, progress=True)
    if op in ('stop', 'confirm_t0'):
        pad = _pad(_state(menu))
        if pad.get('run_id') != args['run_id']:
            raise MenuError('Nozzle measurement changed; open its controls again')
        action = 'STOP' if op == 'stop' else 'CONFIRM_T0'
        menu.gcode.run_script_from_command('INVENTURE_PAD_CALIBRATE ACTION=' + action)
        return open_menu(menu, progress=True)
    if op == 'candidate':
        state = _state(menu)
        pad = _pad(state)
        if (pad.get('mode') != 'FULL' or pad.get('phase') != 'candidate' or state.get('pending')
                or not re.fullmatch('[a-f0-9]{32}', pad.get('run_id') or '')):
            raise MenuError('No complete FULL result is available for review')
        rows = [_option('No / Back', 'menu')]
        rows += _xyz('Current T1 carriage', state.get('t1_carriage_mm'))
        rows += _xyz('Candidate T1 carriage', pad.get('carriage_mm'))
        repeat = pad.get('t0_repeat_mm')
        rows += _xyz('T0 reseat difference', None if repeat is None else [repeat[axis] for axis in 'XYZ'])
        rows.append(('Save to MCU after review', None))
        rows.insert(1, _option('Reviewed / Save PAD', 'save', run_id=pad['run_id'], expected=_snapshot(state)))
        return _view(menu, 'Review PAD result', rows, confirm=True)
    if op == 'save':
        _guard(menu)
        state = _review_current(menu, args['expected'])
        pad = _pad(state)
        if pad.get('run_id') != args['run_id'] or pad.get('phase') != 'candidate':
            raise MenuError('The reviewed PAD result is no longer current')
        menu.gcode.run_script_from_command('INVENTURE_PAD_CALIBRATE ACTION=SAVE RUN_ID=%s ACK=PAD_RESULT_REVIEWED'
                                           % args['run_id'])
        return open_menu(menu, progress=True)
    if op == 'source_review':
        state = _state(menu)
        source = args['source']
        if source not in ('PAD', 'OEM'):
            raise MenuError('Choose PAD or OEM offsets')
        rows = [_option('No / Back', 'menu')] + _offset_rows(state)
        rows += _xyz('Stored PAD difference', state.get('pad_xyz_mm')) if source == 'PAD' else (
            _xyz('Stored OEM XY residual', state.get('oem_xy_residual_mm')) + [('Z keeps the PAD result', None)])
        rows.insert(1, _option('Yes / Use ' + source, 'source', source=source, expected=_snapshot(state)))
        return _view(menu, 'Use %s offsets?' % source, rows, confirm=True)
    if op == 'source':
        _guard(menu)
        _review_current(menu, args['expected'])
        if args['source'] not in ('PAD', 'OEM'):
            raise MenuError('Choose PAD or OEM offsets')
        menu.gcode.run_script_from_command('INVENTURE_NOZZLE_OFFSETS ACTION=SELECT SOURCE=' + args['source'])
        return open_menu(menu)
    raise MenuError('Unknown Klipper calibration action')
