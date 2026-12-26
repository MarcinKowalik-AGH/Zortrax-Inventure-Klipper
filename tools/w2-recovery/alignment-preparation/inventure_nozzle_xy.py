# SPDX-License-Identifier: GPL-3.0-or-later
"""Inventure r0323 two-nozzle alignment pattern and guarded service plan."""
import math
import struct

from .inventure_factory_core import (
    E_STEPS_PER_MM, OEM_T0_TO_T1_X_MM, XY_STEPS_PER_MM, FactoryError,
)
from .inventure_nozzle_xyz import NozzleXYZProgram, pad_xyz_e_budget
from .inventure_z_home import (
    NOZZLE_CONTACT, NOZZLE_Z_CLEARANCE_STEPS, NOZZLE_Z_SAMPLES, Z_BOTTOM, Z_STEPS_PER_MM, ZHomeProgram,
)


MIN_LINE = -6
MAX_LINE = 6
NEUTRAL_LINE = 0
NOMINAL_SPACING_MM = -OEM_T0_TO_T1_X_MM
PATTERN_COUNT = 2 * (MAX_LINE - MIN_LINE + 2)
PATTERN_E_CAP_STEPS = 960000
_BUILD_AREA = 135.
# 0x08012318 and the per-tool records populated by 0x08011F9C.
_OEM_REFILL = (18., 21.)
_OEM_WIPE_RETRACT = (1.5, 4.)
_OEM_PURGE_MM = 50.
_OEM_PURGE_E_STEPS = 2073
# Recovered W2 FULL hot preparation: run 3347e1e3efc5440381b6ab11fbe4c23e.
# The separate PAD session retracts this amount before the printed-pattern
# session. Debit it from the original 25 mm OEM material-preparation retract.
PREP_RETRACT_MM = (5., 5.)
PREP_RETRACT_SPEED = 1.6
_OEM_RETRACT_MM = 25.


def alignment_hot_preparation():
    return dict(prep='RETRACT', retract_mm=PREP_RETRACT_MM,
                retract_speed=PREP_RETRACT_SPEED)


def alignment_hot_budget():
    return pad_xyz_e_budget(alignment_hot_preparation())


_FRAME_ORIGINS = ((15.3, 2.5), (4.5, 2.5))
_PROFILES = {
    'STANDARD': dict(e_per_mm=.3, retract_mm=1., draw_speed=10.,
                     retract_speed=40., unretract_speed=40.),
    'MATERIAL14': dict(e_per_mm=.3, retract_mm=3.5, draw_speed=500. / 60.,
                       retract_speed=25., unretract_speed=1000. / 60.),
    'T1': dict(e_per_mm=.1, retract_mm=3., draw_speed=700. / 60.,
               retract_speed=25., unretract_speed=800. / 60.),
}


def _number(value, name, minimum, maximum):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        number = math.nan
    if isinstance(value, bool) or not math.isfinite(number) or not minimum <= number <= maximum:
        raise FactoryError('%s must be %g..%g' % (name, minimum, maximum))
    return number


def xy_alignment_parameters(gcmd, residual=None):
    """Snapshot geometry used for both printing and line selection."""
    def num(name, default, minimum, maximum):
        return _number(gcmd.get(name, default), name, minimum, maximum)

    x_mode = str(gcmd.get('X_MODE', 'DIFFERENTIAL_X')).strip().upper()
    if x_mode not in ('DIFFERENTIAL_X', 'STOCK_REFERENCE', 'OEM_R0323'):
        raise FactoryError('X_MODE must be DIFFERENTIAL_X, STOCK_REFERENCE or OEM_R0323')
    t0_profile = str(gcmd.get('T0_PROFILE', 'STANDARD')).strip().upper()
    if t0_profile not in ('STANDARD', 'MATERIAL14'):
        raise FactoryError('T0_PROFILE must be STANDARD or MATERIAL14')
    prime_lines = str(gcmd.get('PRIME_LINES', 0)).strip()
    if prime_lines not in ('0', '1'):
        raise FactoryError('PRIME_LINES must be 0 or 1')
    if gcmd.get('TOOL', None) is not None:
        raise FactoryError('Use ACTION=OVERLAY_T1 for a retained T0 pattern')
    overlay = str(gcmd.get('ACTION', 'START')).upper() == 'OVERLAY_T1'
    reference = gcmd.get('T0_REFERENCE_MM', None)
    gaps = (num('T0_GAP_MM', .8, .4, 2.), num('T1_GAP_MM', 1.1, .4, 2.))
    if overlay:
        if gaps[1] <= gaps[0]:
            raise FactoryError('T1 overlay requires a larger gap than the retained T0 first pass')
        if x_mode != 'OEM_R0323':
            raise FactoryError('T1 overlay requires the OEM_R0323 pattern')
        reference = _number(reference, 'T0_REFERENCE_MM', 1., 150.)
    elif reference is not None:
        raise FactoryError('T0_REFERENCE_MM requires ACTION=OVERLAY_T1')
    baseline = {} if residual is None else residual
    wizard = str(gcmd.get('OEM_WIZARD', 0)) == '1'
    if wizard and (x_mode != 'OEM_R0323' or overlay or prime_lines != '0' or
                   any(gcmd.get(k, None) is not None for k in (
                       'XY_STEP_MM', 'PATTERN_SHIFT_X', 'PATTERN_SHIFT_Y', 'T0_GAP_MM',
                       'T1_GAP_MM', 'PATTERN_LIFT_MM', 'T0_FLOW', 'T1_FLOW'))):
        raise FactoryError('Maintenance requires the original r0323 pattern')
    return dict(retained_t0_mm=reference, oem_wizard=wizard,
        x_mode=x_mode, t0_profile=t0_profile, prime_lines=prime_lines == '1',
        residual_mm={axis: _number(baseline.get(axis, 0.), 'XY residual ' + axis, -5., 5.)
                     for axis in ('X', 'Y')},
        step_mm=num('XY_STEP_MM', .05, .025, .15),
        shift_mm=(num('PATTERN_SHIFT_X', 0., -10., 10.), num('PATTERN_SHIFT_Y', 0., -10., 10.)),
        gap_mm=gaps,
        lift_mm=num('PATTERN_LIFT_MM', .2, .1, 2.),
        travel_speed=num('PATTERN_TRAVEL_SPEED', 30., 1., 30.),
        z_speed=num('PATTERN_Z_SPEED', 2., .2, 4.),
        e_speed=num('PATTERN_E_SPEED', 10., .5, 10.),
        flow=(num('T0_FLOW', 100., 25., 150.) / 100., num('T1_FLOW', 100., 25., 150.) / 100.),
        z_max_spread_mm=num('Z_MAX_SPREAD_MM', .15, .005, .5),
    )


def xy_alignment_candidate(lines, xy):
    """Return the OEM residual change and its inverse carriage adjustment."""
    residual = dict(xy['residual_mm'])
    for axis, line in lines.items():
        if axis not in residual:
            raise FactoryError('Alignment axis must be X or Y')
        if line is None:
            continue
        if type(line) is not int or not MIN_LINE <= line <= MAX_LINE:
            raise FactoryError('Alignment line must be -6..+6')
        if axis == 'X' and xy['x_mode'] == 'STOCK_REFERENCE' and line != NEUTRAL_LINE:
            raise FactoryError('Stock X is a reference pattern. Choose X line 0')
        candidate = residual[axis] - line * xy['step_mm']
        # Round the displayed and persisted decimal while preserving sign.
        residual[axis] = round(_number(candidate, 'XY residual ' + axis, -5., 5.), 6)
    return dict(residual_mm=residual,
                t1_carriage_adjust_mm={axis: -value if value else 0. for axis, value in residual.items()},
                nominal_spacing_mm=NOMINAL_SPACING_MM,
                t1_total_nozzle_offset_mm={'X': round(NOMINAL_SPACING_MM + residual['X'], 6), 'Y': residual['Y']})


def _f32(value):
    return struct.unpack('<f', struct.pack('<f', value))[0]


def xy_pattern_segments(tool, xy):
    """Build the left Y comb then the right X comb in the released-switch frame."""
    if type(tool) is not int or tool not in (0, 1):
        raise FactoryError('An alignment pattern needs T0 or T1')
    profile = _PROFILES['T1' if tool else xy['t0_profile']]
    origin = _FRAME_ORIGINS[tool]
    frame = tuple(origin[i] - tool * xy['residual_mm'][axis] for i, axis in enumerate(('X', 'Y')))

    def point(p):
        logical = tuple(p[i] + xy['shift_mm'][i] for i in range(2))
        if any(not 0. <= value <= _BUILD_AREA for value in logical):
            raise FactoryError('Alignment pattern leaves the 135 mm build area')
        # The logic at 0x08018420 truncates float32 logical positions to steps.
        raw = tuple(math.trunc(_f32(_f32(value) * XY_STEPS_PER_MM)) / XY_STEPS_PER_MM
                    + frame[i] for i, value in enumerate(logical))
        return raw

    def segment(axis, start, end, line=None, draw_profile=profile):
        extension = tuple(b + 2. * ((b > a) - (b < a)) for a, b in zip(start, end))
        e_steps = math.trunc(math.dist(start, end) * _f32(draw_profile['e_per_mm'])
                             * xy['flow'][tool] * E_STEPS_PER_MM)
        return dict(axis=axis, line=line, start=point(start), end=point(end), exit=point(extension),
                    e=e_steps / E_STEPS_PER_MM, speed=draw_profile['draw_speed'])

    left = [segment('Y', (10., 95.5), (10., 35.5))]
    right = [segment('X', (132.5, 43.), (72.5, 43.))]
    for line in range(MIN_LINE, MAX_LINE + 1):
        bias = _f32(line * _f32(xy['step_mm'])) if tool else 0.
        y = _f32(65.5 + 5. * line + bias)
        x = _f32(102.5 + 5. * line + (bias if xy['x_mode'] == 'DIFFERENTIAL_X' else 0.))
        left.append(segment('Y', (10., y), (55., y), line))
        right.append(segment('X', (x, 43.), (x, 88.), line))
    if xy['prime_lines']:
        # Separate bare-tray lanes ahead of both combs, in the same tool frame.
        y = 17. if tool == 0 else 26.
        prime = segment('prime', (15., y), (50., y), draw_profile=_PROFILES[xy['t0_profile']])
        return [prime] + left + right
    return left + right


def xy_pattern_e_budget(xy):
    """Absolute E pulses for each signed, independently quantized leg."""
    return _pattern_e_budget(xy, [xy_pattern_segments(tool, xy) for tool in (0, 1)])


def _pattern_e_budget(xy, patterns):
    steps = 0
    for tool, lines in enumerate(patterns):
        if tool == 0 and xy.get('retained_t0_mm') is not None:
            continue
        profile = _PROFILES['T1' if tool else xy['t0_profile']]
        # One extra retract per tool, plus one unretract and one retract per line.
        retract_steps = round(profile['retract_mm'] * E_STEPS_PER_MM)
        steps += (1 + 2 * len(lines)) * retract_steps
        if xy['oem_wizard']:
            first = _OEM_PURGE_E_STEPS // 2
            remaining = round(_OEM_PURGE_MM * E_STEPS_PER_MM) - first
            strokes = (remaining + _OEM_PURGE_E_STEPS - 1) // _OEM_PURGE_E_STEPS
            steps += first + strokes * _OEM_PURGE_E_STEPS
            steps += round((_OEM_RETRACT_MM - PREP_RETRACT_MM[tool] + _OEM_REFILL[tool] + _OEM_WIPE_RETRACT[tool]) * E_STEPS_PER_MM)
        steps += sum(round(line['e'] * E_STEPS_PER_MM) for line in lines)
    if steps > PATTERN_E_CAP_STEPS:
        raise FactoryError('XY pattern exceeds the MCU extrusion budget', e_steps=steps)
    return steps


class _AlignmentWipeTrace:
    """Add receipt labels to the existing brush moves, without changing motion."""
    def clean(self, next_direction=None):
        self._wipe_seq = getattr(self, '_wipe_seq', 0) + 1
        self._wipe_leg = 0
        try:
            return (yield from super().clean(next_direction))
        finally:
            self._wipe_leg = None

    def _move(self, x, y, e=0., speed=None, leg=None):
        if getattr(self, '_wipe_leg', None) is not None:
            self._wipe_leg += 1
            leg = 'alignment_wipe_t%d_%d_%d' % (self.p['tool'], self._wipe_seq, self._wipe_leg)
        return (yield from super()._move(x, y, e=e, speed=speed, leg=leg))


class NozzleXYPreparation(_AlignmentWipeTrace, NozzleXYZProgram):
    """The original FULL hot-preparation prefix, without any pad scan/save."""
    def run_alignment_hot_preparation(self, t1_p, t1_settings):
        plans = (self._pad_plan(self.p, self.settings), self._pad_plan(t1_p, t1_settings))
        if tuple(plan.p['tool'] for plan in plans) != (0, 1):
            raise FactoryError('Alignment preparation requires ordered T0 and T1')
        xyz = alignment_hot_preparation()
        yield from self._home_pad(plans)
        yield from self._phase('XYZ_HEAT')
        yield dict(kind='xyz_heat_start')
        yield dict(kind='xyz_heat_wait')
        yield from self._prepare_hot(xyz)
        yield from self._pick(1, plans)
        yield dict(kind='xyz_heat_wait')
        yield from self._prepare_hot(xyz)
        yield dict(kind='z_inputs', expected=dict(z_bottom=1, nozzle_contact=1))
        yield from self._phase('DONE')
        yield dict(kind='done', success=True, terminal='NOZZLE_XY_PREPARE',
                   table_at_bottom=True, cleaning_done=True)


class NozzleXYProgram(_AlignmentWipeTrace, ZHomeProgram):
    """Use one owned PE12 reference for both probe and print planes."""

    def _pattern_height(self, target, speed):
        if target <= NOZZLE_Z_CLEARANCE_STEPS:
            raise FactoryError('Alignment pattern leaves no Z clearance for the tool change')
        if target == self.z_steps:
            return
        _, hit, raw = yield from self._z_move(target - self.z_steps, speed,
                                             Z_BOTTOM | NOZZLE_CONTACT, Z_BOTTOM, 1, 0)
        if hit or raw['z_bottom'] or not raw['nozzle_contact'] or self.z_steps != target:
            raise FactoryError('Z stopped before the alignment print height', hit=hit)

    def _print_comb(self, segments, xy, draw_height, travel_height, profile):
        e_speed = xy['e_speed']
        retract = profile['retract_mm']
        retract_speed = min(e_speed, profile['retract_speed'])
        unretract_speed = min(e_speed, profile['unretract_speed'])
        for line in segments:
            yield from self._pattern_height(travel_height, xy['z_speed'])
            yield from self._move(*line['start'], speed=xy['travel_speed'])
            yield from self._pattern_height(draw_height, xy['z_speed'])
            yield from self._move(*self.xy, e=retract, speed=unretract_speed)
            yield from self._move(*line['end'], e=line['e'], speed=line['speed'])
            yield from self._move(*self.xy, e=-retract, speed=retract_speed)
            yield from self._move(*line['exit'], speed=line['speed'])

    def _prepare_alignment_material(self, tool, xy):
        # The fixed entry points are 5,10,0 for T0 and 6,9,0 for T1.
        # All are relative to the same tool's waste-bin center in the raw frame.
        cx, cy = self.p['center_x'], self.p['center_y']
        side = 1 if tool == 0 else -1
        yield from self._move(cx + side * 30., cy - 10., leg='transit')
        yield from self._move(cx + side * 50., cy, leg='transit')
        yield from self.position_bin()
        # The R30 extrusion guard applies to the first retract as well.
        yield dict(kind='dual_heat_wait')
        yield from self._move(cx, cy, e=-(_OEM_RETRACT_MM - PREP_RETRACT_MM[tool]), speed=200./60.)
        yield from self.select_tool()
        yield from self._move(cx, cy, e=_OEM_REFILL[tool], speed=200./60.)
        yield from self.purge(_OEM_PURGE_MM, clean=True)
        yield from self._move(*self.xy, e=-_OEM_WIPE_RETRACT[tool], speed=xy['e_speed'])

    def _print_pattern(self, tool, segments, ref, xy):
        profile = _PROFILES['T1' if tool else xy['t0_profile']]
        draw_height = ref - round(xy['gap_mm'][tool] * Z_STEPS_PER_MM)
        travel_height = draw_height - round(xy['lift_mm'] * Z_STEPS_PER_MM)
        yield from self._pattern_height(travel_height, xy['z_speed'])
        if not xy['oem_wizard']:
            yield from self._move(*self.xy, e=-profile['retract_mm'],
                                  speed=min(xy['e_speed'], profile['retract_speed']))
        if xy['prime_lines']:
            # Use this nozzle's own pad release, at the T0 first-pass gap.
            prime_height = ref - round(xy['gap_mm'][0] * Z_STEPS_PER_MM)
            prime_travel = min(draw_height, prime_height) - round(xy['lift_mm'] * Z_STEPS_PER_MM)
            yield from self._module('prime_t%d' % tool, self._print_comb(
                segments[:1], xy, prime_height, prime_travel, profile))
        for axis in ('Y', 'X'):
            if xy['oem_wizard'] and tool == 0 and axis == 'X':
                yield dict(kind='xy_set_temperature', tool=1, stage='approach')
            name = 'print_t%d_%s' % (tool, axis.lower())
            yield from self._phase(name.upper())
            yield from self._module(name, self._print_comb(
                (line for line in segments if line['axis'] == axis), xy, draw_height, travel_height, profile))

        if xy['oem_wizard']:
            # 0x08018816 / 0x08018948 retract once more after the last comb.
            yield from self._move(*self.xy, e=-profile['retract_mm'],
                                  speed=min(xy['e_speed'], profile['retract_speed']))

    def run_nozzle_xy(self, t1_p, t1_settings, xy):
        t1 = NozzleXYProgram(t1_p, t1_settings)
        if self.p['tool'] != 0 or t1.p['tool'] != 1:
            raise FactoryError('XY alignment requires ordered T0 and T1 plans')
        start = round(self.settings['z_approach_mm'] * Z_STEPS_PER_MM)
        if round(t1_settings['z_approach_mm'] * Z_STEPS_PER_MM) != start:
            raise FactoryError('XY alignment needs a shared probe approach position')
        retained_t0 = xy.get('retained_t0_mm')
        patterns = [xy_pattern_segments(tool, xy) for tool in (0, 1)]
        _pattern_e_budget(xy, patterns)
        for plan, segments in zip((self.p, t1.p), patterns):
            if xy['oem_wizard'] and (plan['purge_e_steps'] != _OEM_PURGE_E_STEPS or plan['purge_span'] != 36.
                    or not plan['min_y'] <= plan['center_y'] - 10. <= plan['max_y']):
                raise FactoryError('The r0323 purge requires its 36 mm stroke and bin approach')
            for line in segments:
                for x, y in (line['start'], line['end'], line['exit']):
                    if not (plan['min_x'] <= x <= plan['max_x'] and plan['min_y'] <= y <= plan['max_y']):
                        raise FactoryError('Raw alignment pattern exceeds the XY service envelope')

        if xy['oem_wizard']:
            yield dict(kind='dual_heat_start')
        yield from self._phase('Z_INITIAL_CLEARANCE')
        yield from self._module('z_initial_clearance', self._nozzle_pre_xy_clearance())
        yield from self._module('home_xy', self._home_steps(y_first=True, include_z=False))
        yield from self.select_tool()
        yield from self._position_contact_pad()
        if not xy['oem_wizard']:
            yield dict(kind='dual_heat_start')
        yield from self._module('home_z', self._nozzle_dual_bottom())

        references = {}
        printed = {}
        for tool, samples in enumerate(NOZZLE_Z_SAMPLES):
            span = round(self.settings['z_probe_mm'] * Z_STEPS_PER_MM)
            if start - span <= 0 or (tool == 0 and start - span <= self.z_steps):
                raise FactoryError('XY alignment probe window reaches the lower clearance')
            if xy['oem_wizard']:
                # Wait at the waste bin, at the existing Z clearance, then wipe
                # at the probe temperature. Do not dwell at the contact pad
                # after cleaning, or extrude before the last Z sample.
                yield dict(kind='z_inputs', expected=dict(z_bottom=0, nozzle_contact=1))
                yield from self.position_bin()
                yield from self._phase('HEAT_WAIT')
                yield dict(kind='dual_heat_wait', oem_probe=True)
                yield from self._module('preprobe_wipe_t%d' % tool, self.clean())
                yield from self.return_to_bin()
                yield from self._position_contact_pad()
                yield from self._z_approach(start, self.z_steps, stage='coarse')
            else:
                yield from self._z_approach(start, self.z_steps, stage='coarse')
                yield from self._phase('HEAT_WAIT')
                yield dict(kind='dual_heat_wait', oem_probe=False)
            readings = yield from self._module('measure_nozzle', self._measure_nozzle_samples(samples, start, span))
            releases = [row['release_steps_from_bottom'] for row in readings]
            spread = (max(releases) - min(releases)) / Z_STEPS_PER_MM
            if spread > xy['z_max_spread_mm']:
                raise FactoryError('XY alignment Z reference is not repeatable', tool=tool, spread_mm=spread)
            name = 'T%d' % tool
            references[name] = readings
            if tool == 0 and retained_t0 is not None:
                if abs(readings[-1]['release_mm_from_bottom'] - retained_t0) > xy['z_max_spread_mm']:
                    raise FactoryError('Fresh T0 height differs from the retained pattern', readings=readings)
            else:
                if xy['oem_wizard']:
                    # 0x08018786 and 0x080188C8 move to Z=5 mm after reference.
                    yield from self._pattern_height(releases[-1] - 5 * Z_STEPS_PER_MM, xy['z_speed'])
                    yield dict(kind='xy_set_temperature', tool=tool, stage='print')
                    yield from self._module('prepare_material_t%d' % tool,
                                            self._prepare_alignment_material(tool, xy))
                yield from self._module('print_' + name.lower(), self._print_pattern(tool, patterns[tool], releases[-1], xy))
                printed[name] = sum(line['axis'] in ('X', 'Y') for line in patterns[tool])
            yield from self._phase('Z_TOOL_CLEARANCE' if tool == 0 else 'Z_PARK_CLEARANCE')
            yield from self._module('z_nozzle_clearance', self._nozzle_dual_retreat())
            if tool == 0:
                yield dict(kind='dual_switch_tool')
                if xy['oem_wizard']:
                    yield dict(kind='xy_set_temperature', tool=0, stage='restore')
                self.p, self.settings, self.stock_sequence = t1.p, t1.settings, t1.stock_sequence
                yield from self.select_tool()
                if not xy['oem_wizard']:
                    yield from self._position_contact_pad()

        yield from self._phase('PARK')
        yield from self.park()
        tray_access = xy['x_mode'] == 'OEM_R0323'
        if tray_access:
            # r0323 0x080189D8 returns to the bottom before line selection.
            # The SERVICE frame already has the measured PE12 reference.
            yield from self._module('z_return_bottom', self._return_nozzle_bottom())
        yield from self._phase('DONE')
        yield dict(kind='done', success=True, terminal='NOZZLE_XY_PRINT', cleaning_done=xy['oem_wizard'],
                   table_at_bottom=tray_access, printed_segments=printed, references=references)
