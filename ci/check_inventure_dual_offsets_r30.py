#!/usr/bin/env python3
"""Recompute an Inventure tool-frame candidate from saved pad measurements.

Read-only. Standard output is a diagnostic JSON, not a Klipper configuration.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from zipfile import ZipFile

PAD_FILE = 'config/inventure_nozzle_pad.json'
AXES = ('X', 'Y')
CANDIDATE_KEYS = ('t1_offset_mm', 't1_carriage_shift_mm', 't1_lower_by_mm', 't0_reseat_mm')

def read_pad(source):
    if source.suffix.lower() == '.zip':
        with ZipFile(source) as backup:
            return backup.read(PAD_FILE)
    return source.read_bytes()

def compare(saved, computed):
    if isinstance(computed, dict):
        if not isinstance(saved, dict) or set(saved) != set(computed):
            raise ValueError('Unexpected offset fields in pad candidate')
        for name, value in computed.items():
            compare(saved[name], value)
    elif type(saved) not in (int, float) or not math.isclose(saved, computed, abs_tol=1e-6, rel_tol=0):
        raise ValueError('Saved pad candidate differs from recorded measurements')

def inspect(runtime, source):
    sys.path.insert(0, str(runtime / 'klippy'))
    from extras.inventure_nozzle_xyz import pad_xyz_candidate
    from extras.inventure_calibration_core import Calibration

    raw = read_pad(source)
    record = json.loads(raw)
    if record.get('schema') != 1 or not record.get('run_id'):
        raise ValueError('Unversioned Inventure pad record')
    measurements = record['measurements']
    if record.get('measurement_settings'):
        settings = record['measurement_settings']
    else:
        settings = {}
    thresholds = {key: settings.get(key, default) for key, default in (
        ('xy_repeat_mm', .08), ('z_repeat_mm', .05))}
    for key in ('T0', 'T1', 'T0_RETURN'):
        measurement = measurements[key]
        numbers = (*measurement['center_xy_mm'], measurement['z_release_mm_from_pe12'])
        if len(numbers) != 3 or any(type(v) not in (int, float) or not math.isfinite(v) for v in numbers):
            raise ValueError('Invalid nozzle pad measurement for ' + key)
        if measurement['xy_center_repeat_mm'] > thresholds['xy_repeat_mm'] or measurement['z_release_spread_mm'] > thresholds['z_repeat_mm']:
            raise ValueError('Pad measurement exceeded repeatability for ' + key)
    candidate = pad_xyz_candidate(measurements, thresholds)
    compare({key: record['candidate'][key] for key in CANDIDATE_KEYS}, candidate)

    xy = candidate['t1_offset_mm']
    # Legacy toolframe adds nominal dimensions once, then changes the G-code
    # base by the negative XY rebase. Positive Z moves the platform away.
    legacy = Calibration(ox=xy['X']-10.8, oy=xy['Y'],
                         oz=candidate['t1_lower_by_mm']-1., established=True)
    totals = legacy.totals()
    target = (xy['X'], xy['Y'], candidate['t1_lower_by_mm'])
    if not all(math.isclose(totals[axis], v, abs_tol=1e-6, rel_tol=0)
               for axis, v in zip('xyz', target)):
        raise ValueError('Conversion did not preserve pad totals')
    forward = legacy.tool_transition(0, 1, (32000, 32000, 8020))
    # The stock transition truncates coordinates in the absolute STEP frame.
    # Each movement must agree with the measured offset within one motor step.
    checks = 0
    for x in (0, 6400, 32000, 81920):
        for y in (0, 6400, 32000, 81920):
            for z in (4010, 8020, 40100):
                point = (x, y, z)
                for current, tool in ((0, 1), (1, 0)):
                    row = legacy.tool_transition(current, tool, point)
                    movements = (*row['logical_xy_rebase'], row['physical_z_delta'])
                    for measured, requested, steps_per_mm in zip(movements, target, (640, 640, 802)):
                        if abs(measured - (tool-current)*requested) > 1./steps_per_mm + 1e-6:
                            raise ValueError('Unsafe sign or double application of nozzle offset')
                    checks += 1
    return dict(source_sha256=hashlib.sha256(raw).hexdigest(), run_id=record['run_id'],
                measurement_target_c=record['measurement_target_c'], candidate=candidate,
                legacy_residual_mm=dict(OX=round(legacy.ox, 6), OY=round(legacy.oy, 6), OZ=round(legacy.oz, 6)),
                sample_forward_steps=forward['step_deltas_xyz'], sign_and_step_cases=checks,
                installed_on_printer=False, physical_print_qualified=False)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=lambda p: Path(p).resolve())
    parser.add_argument('backup_or_pad_json', type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect(args.runtime, args.backup_or_pad_json), indent=2, allow_nan=False))
