#!/usr/bin/env python3
"""Pair the active recovered W3 runtime with the already booted 261eadb32c53 MCU."""
import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from pair import ABI2_ORIGINAL, AFTER, HOST, XY, VERSION, prep, update

r, base = prep.recovery, prep.base
PORT = '/dev/ttyS2'
PENDING = 'inventure_nozzle_offsets_pending.json'
SAVED = ('inventure_nozzle_pad.json', 'inventure_nozzle_xy.json',
         'inventure_platform_level.json', 'inventure_pad_mesh.json',
         'inventure_menu_settings.operator.json')
STORE = {'backend': 'factory_AB', 'dev_id': '0x411', 'flash_kib': 256}


def board(status):
    constants = status['mcu_constants']
    if (status['mcu_version'] != VERSION[2] or
            str(constants.get('INVENTURE_ALIGNMENT_STAGES_ABI')) != '2' or
            constants.get('INVENTURE_MCU_RELEASE') != base.MCU_XY_STEP_R30_DIR_RELEASE):
        raise ValueError('Wymagany STM32 261eadb32c53, alignment ABI 2. Odczytano '+str(status['mcu_version']))
    base.require_mcu(status)
    r.r30.require_temperature_mcu(status)
    r.r30.require_nozzle_offset_mcu(status)


def recorded(root, manifest):
    # This file was captured from the physical P4 link during W2 recovery,
    # before the first start on W3. Never restore calibration from a template.
    path = root.parent/'mcu-calibration-before.json'
    blob = base.regular_bytes(path)
    if not blob:
        raise ValueError('Brak kopii z odzyskania W2: '+str(path))
    old = json.loads(blob)
    raw = old['raw']
    canonical = r.checked_calibration(dict(raw, status=0), manifest)
    if canonical != old:
        raise ValueError('Niespójna kopia kalibracji W2')
    return old


def live_reference(old, offsets, manifest):
    # A user may already have confirmed another line pair since the move
    # to W3. Keep the current calibration, not the initial recovery values.
    if offsets['revision'] < old['revision']:
        raise ValueError('Rewizja w MCU jest starsza od odczytu W2')
    if offsets['revision'] == old['revision']:
        r.check_calibration_status(old, offsets)
        return old, manifest
    px, py, pz = [round(x*1e6) for x in offsets['pad_xyz_mm']]
    ox, oy = [round(x*1e6) for x in offsets['oem_xy_residual_mm']]
    current = dict(manifest, expected_mcu_pad_nm=[px,py,pz], expected_mcu_oem_nm=[ox,oy])
    raw = dict(board_id=old['raw']['board_id'], revision=offsets['revision'],
               status=0, flags={'PAD':7,'OEM':11}[offsets['source']],
               px=px, py=py, pz=pz, ox=ox, oy=oy)
    expected = r.checked_calibration(raw, current)
    r.check_calibration_status(expected, offsets)
    return expected, current


def paths(live):
    return {name: live['host']/'klippy/extras'/name for name in (HOST, XY)}


def snapshot(config, manifest):
    items = {}
    for name in [*manifest['active_configs'], *SAVED]:
        path = config.with_name(name)
        data = base.regular_bytes(path)
        if data is None and name in manifest['active_configs']:
            raise ValueError('Brak pliku konfiguracji '+str(path))
        items[name] = data
    if base.regular_bytes(config.with_name(PENDING)) is not None:
        raise ValueError('Niezakończony zapis kalibracji MCU')
    return items


def status(live, expected):
    board(base.idle_mcu())
    base.api('/printer/gcode/script', {'script': 'INVENTURE_NOZZLE_OFFSET_CONTROL ACTION=STATUS'})
    values = base.api('/printer/objects/query?configfile&extruder&extruder1&inventure_mcu&inventure_nozzle_offsets')['status']
    port = values['configfile']['config']['mcu']
    if port['serial'] != PORT or int(port['baud']) != 750000:
        raise ValueError('Aktywny port nie jest portem W3 ttyS2 750000')
    if Path(values['inventure_mcu']['host_module']).resolve() != paths(live)[HOST]:
        raise ValueError('Aktywny moduł Klippera różni się od ścieżki usługi')
    for tool in ('extruder', 'extruder1'):
        temp = values[tool]['temperature']
        if values[tool]['target'] or not math.isfinite(temp) or temp >= 50:
            raise ValueError('Wyłącz grzanie i poczekaj na temperaturę obu dysz poniżej 50 C')
    offsets = values['inventure_nozzle_offsets']
    r.check_calibration_status(expected or offsets, offsets)
    if offsets['calibration']['xy']['phase'] == 'select':
        raise ValueError('Zakończ poprzedni wybór linii. Stop / cancel → Yes / stop.')
    if (offsets.get('storage') != STORE or offsets.get('waiting') is not None
            or offsets['calibration']['busy'] or offsets['calibration']['pad']['phase']
            in ('candidate', 'awaiting_t0_confirmation')):
        raise ValueError('Sprawdź pamięć i zakończ poprzednią operację kalibracji')
    return offsets


def check_serial(live, expected, manifest, directory):
    # This is the existing read-only probe, with the exact ABI 2 ID.
    process = subprocess.run([live['argv'][0], str(r.r30.HERE/'r30_mcu_probe.py'),
        str(live['host']), PORT, '750000', VERSION[2], '--read-pad'],
        capture_output=True, text=True, timeout=45)
    (directory/'p4.log').write_text(process.stdout+process.stderr)
    if process.returncode:
        raise ValueError(process.stderr.strip() or 'Brak odpowiedzi P4')
    data = json.loads(process.stdout)
    board(data)
    if (data.get('config', {}).get('is_shutdown') != 0
            or any(data.get('board', {}).get(k) != 0 for k in ('armed', 'fault'))
            or any(data.get('control', {}).get(k) != 0 for k in
                   ('mode', 'active', 'armed', 'latched', 'fault', 'reject'))):
        raise ValueError('MCU nie jest bezczynne lub zgłasza błąd')
    raw = r.checked_calibration(data['pad'], manifest)
    base.json_write(directory/'p4-calibration.json', raw)
    if raw != expected:
        raise ValueError('Identyfikator płyty lub kalibracja różni się od kopii W2')


def prepared_source(active):
    if prep.digest(active[XY]) != prep.NEW[XY]:
        raise ValueError('Brak aktywnego modułu W3 z przygotowaniem obu głowic')
    if prep.digest(active[HOST]) in (ABI2_ORIGINAL, AFTER):
        return update(active[HOST])
    # The earlier SERVICE/ADC revisions share the identical XY generator.
    corrected = prep.candidates(active) or active
    return update(corrected[HOST])


def ready(live, expected):
    end = time.monotonic()+120
    last = 'waiting'
    while time.monotonic() < end:
        try:
            now = base.discover()
            if (now['host'] != live['host'] or now['config'] != live['config']
                    or now['pid'] == live['pid'] or now['info']['state'] != 'ready'):
                raise ValueError(now['info'].get('state_message', 'Oczekiwanie na Ready'))
            return status(now, expected)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            last = str(exc)
            time.sleep(.8)
    raise RuntimeError('Brak Ready z potwierdzoną kalibracją: '+last)


def install(apply):
    manifest, _, _ = r.capsule()
    live = base.discover()
    original_w2 = recorded(live['host'], manifest)
    before = status(live, None)
    expected, manifest = live_reference(original_w2, before, manifest)
    files = paths(live)
    def read():
        return {key: base.regular_bytes(path) for key, path in files.items()}
    active = read()
    new = prepared_source(active)
    originals = snapshot(live['config'], manifest)
    print('PASS STM32 261eadb32c53 · ABI 2 · ttyS2 750000 · %s rev. %d' %
          (expected['source'], expected['revision']), flush=True)
    if active[HOST] == new:
        print('PASS W3_XY_ZERO_READY — moduł jest już zainstalowany, kalibracja zgodna.')
        return
    if not apply:
        print('Kontrola bez zmian. Użyj --apply, aby przełączyć moduł W3.')
        return

    subprocess.run(['sudo', '-v'], check=True)
    directory = Path.home()/'inventure-installations'/('w3-xy-zero-'+str(time.time_ns()))
    directory.mkdir(mode=0o700, parents=True)
    print('Kopia lokalna '+str(directory), flush=True)
    (directory/HOST).write_bytes(active[HOST])
    (directory/XY).write_bytes(active[XY])
    base.json_write(directory/'from-w2.json', original_w2)
    base.json_write(directory/'before.json', before)
    (directory/'config').mkdir()
    for name, data in originals.items():
        if data is not None:
            (directory/'config'/name).write_bytes(data)
    if (base.discover()['pid'] != live['pid'] or status(live, expected) != before
            or read() != active or snapshot(live['config'], manifest) != originals):
        raise ValueError('Zmiana stanu podczas przygotowywania kopii')
    path = files[HOST]
    mode = path.stat().st_mode & 0o777
    prep.service('stop')
    changed = False
    try:
        check_serial(live, expected, manifest, directory)
        if read() != active or snapshot(live['config'], manifest) != originals:
            raise ValueError('Zmiana plików podczas odczytu P4')
        changed = True
        prep.replace(path, new, mode)
        prep.clear_bytecode(path)
        prep.service('start')
        result = ready(live, expected)
        if read() != {HOST:new, XY:active[XY]} or snapshot(live['config'], manifest) != originals:
            raise ValueError('Po restarcie zmieniły się pliki procedur lub konfiguracji')
        base.json_write(directory/'after.json', result)
    except BaseException:
        if changed:
            prep.service('stop')
            if base.regular_bytes(path) == new:
                prep.replace(path, active[HOST], mode)
                prep.clear_bytecode(path)
        # No writes to offsets, no motion and no firmware restart.
        if (base.regular_bytes(path) == active[HOST]
                and base.regular_bytes(live['config'].with_name(PENDING)) is None):
            prep.service('start')
            print('Ponownie uruchomiono usługę z wcześniejszym modułem. Sprawdź Ready.', file=sys.stderr)
        raise
    print('PASS W3_XY_ZERO_READY — Klipper Ready, P4 i kalibracja zgodne, konfiguracja bez zmian.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error('Uruchom jako klipper bez sudo przed python3.')
    os.umask(0o077)
    try:
        with (Path.home()/'.inventure-model-install.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            install(args.apply)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit('STOP — '+str(exc))
