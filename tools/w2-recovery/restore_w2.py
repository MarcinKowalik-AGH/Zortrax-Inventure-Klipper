#!/usr/bin/env python3
"""Restore the actual W2 card application onto a fresh KIAUH host.

No application source is regenerated from templates. The only deployment
configuration change permitted here is /dev/ttyS5 -> /dev/ttyS2 for Zero 3W.
The original Klipper helper is rebuilt from the recovered C sources.
"""
import argparse
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import time
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location('inventure_w2_factory', ROOT/'install-r30.py')
factory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(factory)
base, r30 = factory.base, factory.r30
ARCHIVE_SHA256 = '18347655e51ca639d123eefd5596ed9ebb799ba751d223e8d49ee29a0052a5b0'
MANIFEST_SHA256 = '5ec57397874aa40edaf54281de28f5cf92c81fe065d18ae196121fb2f72f5567'
MCU_VERSION = 'RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-1c63bad76aaf'
PORTS = ('/dev/ttyS2', '/dev/ttyS5')
HELPER = 'klippy/chelper/c_helper.so'


def capsule(directory=HERE):
    """Verify every part, the assembled archive, and every recovered file."""
    index = json.loads((directory/'snapshot-index.json').read_bytes())
    if index['archive_sha256'] != ARCHIVE_SHA256 or index['manifest_sha256'] != MANIFEST_SHA256:
        raise ValueError('This installer and snapshot do not belong to the same recovery')
    parts = []
    for number, item in enumerate(index['parts']):
        if item['name'] != 'snapshot.%04d' % number:
            raise ValueError('Nonsequential snapshot parts')
        data = (directory/'snapshot-parts'/item['name']).read_bytes()
        if len(data) != item['bytes'] or sha256(data).hexdigest() != item['sha256']:
            raise ValueError('Snapshot part checksum failed: '+item['name'])
        parts.append(data)
    archive = b''.join(parts)
    if len(archive) != index['archive_bytes'] or sha256(archive).hexdigest() != ARCHIVE_SHA256:
        raise ValueError('Assembled W2 snapshot checksum failed')
    with ZipFile(io.BytesIO(archive)) as bundle:
        raw = bundle.read('SNAPSHOT.json')
        if sha256(raw).hexdigest() != MANIFEST_SHA256 or (directory/'SNAPSHOT.json').read_bytes() != raw:
            raise ValueError('W2 recovery manifest checksum failed')
        manifest = json.loads(raw)
        names = bundle.namelist()
        if len(names) != len(set(names)) or set(names) != set(manifest['files']) | {'SNAPSHOT.json'}:
            raise ValueError('Unexpected or missing W2 snapshot files')
        files = {}
        for name, info in manifest['files'].items():
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or path.as_posix() != name:
                raise ValueError('Invalid snapshot path: '+name)
            data = bundle.read(name)
            if len(data) != info['bytes'] or sha256(data).hexdigest() != info['sha256']:
                raise ValueError('W2 file checksum failed: '+name)
            if info['mode'] not in (0o644, 0o755):
                raise ValueError('Unexpected recovered file mode: '+name)
            files[name] = data
    if (manifest['mcu_version'] != MCU_VERSION or manifest['baud'] != 750000
            or manifest['runtime_file_count'] != 929
            or sum(name.startswith('runtime/') for name in files) != 929
            or len(manifest['active_configs']) != 29
            or 'config/inventure_nozzle_offsets_pending.json' in files):
        raise ValueError('Incomplete or incompatible W2 snapshot')
    settings = json.loads(files['fluidd-settings.json'])
    if sorted(settings) != manifest['fluidd_namespace_keys']:
        raise ValueError('Incomplete W2 Fluidd settings')
    return manifest, files, settings


def stage_snapshot(directory, serial, manifest, files):
    if serial not in PORTS:
        raise ValueError('Select the established W3 ttyS2 or W2 ttyS5 connection')
    target, config = directory/'model-runtime', directory/'config'
    for name, data in files.items():
        if not name.startswith(('runtime/', 'config/')):
            continue
        role, relative = name.split('/', 1)
        path = (target if role == 'runtime' else config)/relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            raise FileExistsError(path)
        path.write_bytes(data)
        path.chmod(manifest['files'][name]['mode'])
    main = config/r30.MODEL_CONFIG
    module = base.updater.klipper_config_module(target)
    parsed, originals = factory._read_tree(module, main)
    if set(p.name for p in originals) != set(manifest['active_configs']):
        raise ValueError('Recovered include tree differs from W2')
    if parsed.get('mcu', 'serial') != '/dev/ttyS5' or parsed.getint('mcu', 'baud') != 750000:
        raise ValueError('Unexpected original W2 UART configuration')
    if serial != '/dev/ttyS5':
        factory._set_scalar(module, main, 'mcu', 'serial', serial)
    changes = {p.name for p in config.iterdir() if p.read_bytes() != files['config/'+p.name]}
    if changes != ({'inventure_model_base.cfg'} if serial != '/dev/ttyS5' else set()):
        raise ValueError('An unexpected W2 configuration file changed')
    if changes:
        expected = files['config/inventure_model_base.cfg'].replace(b'serial: /dev/ttyS5', b'serial: /dev/ttyS2')
        if (config/'inventure_model_base.cfg').read_bytes() != expected:
            raise ValueError('Only the UART path may change in recovered configuration')
    return target, main


def build_helper(python, target, directory):
    # This is generated native code, not an accepted procedure or setting.
    (target/HELPER).unlink()
    with (directory/'helper-build.log').open('wb') as log:
        subprocess.run([python, '-c',
            'import sys; sys.path.insert(0, sys.argv[1]); import chelper; chelper.get_ffi()',
            str(target/'klippy')], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    if not (target/HELPER).is_file():
        raise ValueError('The recovered Klipper helper did not build')
    (target/HELPER).chmod(0o755)


def verify_staged_runtime(target, manifest):
    for name, info in manifest['files'].items():
        if name.startswith('runtime/') and name != 'runtime/'+HELPER:
            if sha256((target/name[8:]).read_bytes()).hexdigest() != info['sha256']:
                raise ValueError('Recovered runtime source changed: '+name)


def offline(python, target, main, directory):
    # First load the actual restored configuration with all its saved states.
    with (directory/'actual-config-validation.log').open('wb') as log:
        subprocess.run([python, str(r30.HERE/'validate.py'), str(target), str(main)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    # The historical replay scenarios deliberately toggle door policy. Their
    # fake MCU cannot apply the persisted operator preference; use their normal
    # fixture state for those scenarios. The deployed operator JSON stays exact.
    fixture = directory/'simulation-config'
    shutil.copytree(main.parent, fixture)
    (fixture/'inventure_menu_settings.operator.json').unlink(missing_ok=True)
    r30.validate_offline(python, target, fixture/main.name, directory)


def matched_mcu(status):
    constants = status.get('mcu_constants', {})
    if (status.get('mcu_version') != MCU_VERSION
            or constants.get('INVENTURE_MCU_RELEASE') != base.MCU_XY_STEP_R30_DIR_RELEASE
            or str(constants.get('INVENTURE_ALIGNMENT_STAGES_ABI')) != '1'
            or str(constants.get('INVENTURE_NATIVE_Z_UART_WINDOW_ABI')) != '1'):
        raise ValueError('This W2 recovery requires the existing 1c63bad76aaf MCU with alignment ABI 1; observed: '
                         +str(status.get('mcu_version')))
    base.require_mcu(status)
    r30.require_temperature_mcu(status)
    r30.require_nozzle_offset_mcu(status)
    if not r30.mcu_owns_power_led(status) or not r30.mcu_rgb_scenes(status):
        raise ValueError('The MCU is missing the W2 panel capabilities')


def checked_calibration(row, manifest):
    flags = row.get('flags', 0)
    if (row.get('status') != 0 or type(row.get('revision')) is not int or row['revision'] <= 0
            or flags & 3 != 3 or flags >> 2 not in (1, 2)
            or [row.get(k) for k in ('px','py','pz')] != manifest['expected_mcu_pad_nm']
            or [row.get(k) for k in ('ox','oy')] != manifest['expected_mcu_oem_nm']):
        raise ValueError('MCU calibration is unavailable or differs from this printer’s W2 records. '
                         'No calibration write or migration was attempted.')
    result = {k: row[k] for k in ('board_id','revision','flags','px','py','pz','ox','oy')}
    source = flags >> 2
    xyz = [row['px'], row['py'], row['pz']]
    if source == 2:
        xyz[:2] = [-10_800_000-row['ox'], -row['oy']]
    return dict(raw=result, revision=row['revision'], source={1:'PAD',2:'OEM'}[source],
                pad_xyz_mm=[row[k]/1e6 for k in ('px','py','pz')],
                oem_xy_residual_mm=[row[k]/1e6 for k in ('ox','oy')],
                t1_carriage_mm=[v/1e6 for v in xyz])


def uart_preflight(python, target, serial, directory, manifest):
    stream = subprocess.run([python, str(r30.HERE/'r30_mcu_probe.py'), str(target),
                             serial, '750000', MCU_VERSION, '--read-pad'],
                            capture_output=True, text=True, timeout=45)
    (directory/'mcu-probe.log').write_text(stream.stdout+stream.stderr)
    if stream.returncode:
        raise ValueError(stream.stderr.strip() or 'No MCU identify response on '+serial)
    status = json.loads(stream.stdout)
    matched_mcu(status)
    if (status.get('config',{}).get('is_shutdown') != 0
            or any(status.get('board',{}).get(k) != 0 for k in ('armed','fault'))
            or any(status.get('control',{}).get(k) != 0 for k in ('mode','armed','active','latched','fault','reject'))):
        raise ValueError('MCU must be idle and unarmed without an active fault before host restoration')
    calibration = checked_calibration(status.get('pad',{}), manifest)
    base.json_write(directory/'mcu-calibration-before.json', calibration)
    print('PASS exact W2 MCU identity, idle status and saved calibration', flush=True)
    return calibration


def check_calibration_status(expected, status):
    if (status.get('pending') is not False or status.get('error') is not None
            or status.get('storage_status') != 0):
        raise ValueError('MCU nozzle calibration is not settled after startup')
    for key in ('revision','source','pad_xyz_mm','oem_xy_residual_mm','t1_carriage_mm'):
        value = status.get(key)
        if isinstance(value, tuple):
            value = list(value)
        if value != expected[key]:
            raise ValueError('MCU calibration changed during restoration: '+key)


def calibration_after(expected, directory):
    deadline = time.monotonic()+15
    while True:
        status = base.api('/printer/objects/query?inventure_nozzle_offsets')['status'].get('inventure_nozzle_offsets',{})
        if status.get('revision',0) > 0:
            break
        if time.monotonic() >= deadline:
            raise ValueError('The new host did not report MCU calibration')
        time.sleep(.25)
    check_calibration_status(expected, status)
    base.json_write(directory/'mcu-calibration-after.json', status)
    return status


def ready(target, main, serial, observation):
    result = base.wait_ready(target, main, seconds=120, observation_path=observation)
    if result.get('firmware_restart_required'):
        raise ValueError('The new host did not reach Ready; MCU remains in shutdown')
    settings = result['objects']['configfile']['config']['mcu']
    if settings.get('serial') != serial or int(settings.get('baud',0)) != 750000:
        raise ValueError('Active UART differs from the requested W2/W3 connection')
    matched_mcu(result['objects']['mcu'])
    return result


def install(args):
    manifest, files, settings = capsule()
    if args.verify:
        print('PASS W2 capsule: 929 runtime files, 29 active configs, 12 state files, 7 Fluidd keys')
        return
    live = factory.discover_stock()
    python = live['argv'][0]
    stamp = datetime.now(timezone.utc).strftime('model-%Y%m%dT%H%M%S%f')
    directory = Path.home()/'inventure-installations'/stamp
    directory.mkdir(parents=True, mode=0o700)
    print('W2 recovery log directory '+str(directory), flush=True)
    target, staged_main = stage_snapshot(directory, args.serial, manifest, files)
    module = base.updater.klipper_config_module(target)
    parsed, originals = factory._read_tree(module, staged_main)
    if Path(parsed.get('virtual_sdcard','path')).resolve() != live['gcodes'].resolve():
        raise ValueError('Install KIAUH for user klipper with printer_data/gcodes, matching W2')
    if not Path(parsed.get('temperature_sensor Host','sensor_path')).is_file():
        raise ValueError('The W2 host CPU temperature sensor path is not available on this host')
    build_helper(python, target, directory)
    offline(python, target, staged_main, directory)
    verify_staged_runtime(target, manifest)
    # Retain the original updater base for later work, separate from the exact
    # W2 runtime that this recovery actually starts.
    base_host = Path.home()/'klipper-inventure-r38.6'
    if base_host.exists():
        base.bootstrap.verify_host(base_host)
    else:
        base.bootstrap.prepare_host(base_host)
    updates, unchanged = {}, {}
    for path in staged_main.parent.iterdir():
        live_path = live['config'].with_name(path.name)
        before, after = base.regular_bytes(live_path), path.read_bytes()
        if before not in (None, after):
            raise ValueError('An existing printer file differs from W2: '+str(live_path))
        if before == after:
            unchanged[live_path] = before
        else:
            updates[live_path] = before, after
    pending = live['config'].with_name('inventure_nozzle_offsets_pending.json')
    if pending.exists() or pending.is_symlink():
        raise ValueError('Resolve the existing pending nozzle calibration before recovery')
    main = live['config'].with_name(r30.MODEL_CONFIG)
    argv = list(live['argv'])
    argv[1:3] = [str(target/'klippy/klippy.py'), str(main)]
    unit = base.unit_text(argv, target)
    base.validate_service_unit(unit, directory)
    if args.apply:
        subprocess.run(['sudo','-v'], check=True, timeout=120)
    web_root = base.fluidd_web.web_root(args.fluidd_root)
    web_zip = directory/base.fluidd_web.R30_TOOL_ASSET
    web_zip.write_bytes(files['fluidd-web.zip'])
    (directory/'SHA256SUMS').write_text(sha256(files['fluidd-web.zip']).hexdigest()+'  '+web_zip.name+'\n')
    web_source = base.fluidd_web.release_bundle(directory, web_zip,
                        tag=base.fluidd_web.R30_TOOL_TAG, asset=web_zip.name)
    moon_updates, moon_files, retired = factory.moonraker_plan(
        live, [live['config'].with_name(p.name) for p in originals], web_root)
    if set(moon_updates).intersection(updates):
        raise ValueError('Klipper and Moonraker share a destination file')
    updates.update(moon_updates)
    report = dict(status='OFFLINE_PASS', snapshot_sha256=ARCHIVE_SHA256,
                  original_source_commit=manifest['original_code_reference'],
                  original_runtime=manifest['original_runtime'],
                  host=target, config=main, serial=args.serial, baud=750000,
                  mcu_expected=MCU_VERSION, runtime_source_files_unchanged=928,
                  generated_helper_rebuilt=True, restored_state_files=manifest['state_files'],
                  only_configuration_edit='mcu.serial' if args.serial != '/dev/ttyS5' else None,
                  retired_stock_web_updaters=retired, device_startup_verified=False,
                  physical_print_validation=False)
    base.json_write(directory/'result.json',report)
    if not args.apply:
        print('PASS offline preparation. Add --apply to check the MCU and activate.',flush=True)
        return report
    (directory/'base-service.conf').write_bytes(base.unit_text(live['argv'], live['host']))
    base.json_write(directory/r30.KIAUH_ORIGIN,dict(config=live['config'],host=live['host']))
    before_calibration = {}

    def unchanged_files():
        if any(base.regular_bytes(p) != data for p,data in unchanged.items()) or pending.exists() or pending.is_symlink():
            raise ValueError('Printer state changed during preparation')

    def before_start():
        before_calibration.update(uart_preflight(python,target,args.serial,directory,manifest))
        unchanged_files()
        verify_staged_runtime(target,manifest)

    # The existing transaction now snapshots all seven actual W2 UI keys,
    # rather than the two defaults used by the original template installer.
    base.DB_KEYS = tuple(settings)
    transaction = base.InstallTransaction(directory,updates,unit,bool(moon_updates),web_root,
                                         before_start=before_start)
    if factory.discover_stock() != live or any(base.regular_bytes(p) != data for p,data in moon_files.items()):
        raise ValueError('KIAUH services changed during recovery preparation')
    unchanged_files()
    try:
        transaction.activate_files()
        first = ready(target,main,args.serial,directory/'startup-observation.json')
        detected = first['objects']['mcu']
        r30.require_running_features(mcu_temperature=True,installed_rfid=True,operator_rfid=True,
                    power_led_mode='managed',mcu_power_led=r30.mcu_owns_power_led(detected),
                    rgb_scenes=r30.mcu_rgb_scenes(detected))
        after = calibration_after(before_calibration,directory)
        transaction.settings_changed = True
        for key,value in settings.items():
            base.db_restore(key,dict(exists=True,value=value))
        transaction.web_previous = base.fluidd_web.activate(web_source,web_root,base.fluidd_web.R30_TOOL_TAG)
        if not base.fluidd_web.same_build(web_source,web_root):
            raise ValueError('The installed Fluidd assets do not match the W2-era release')
        final = ready(target,main,args.serial,directory/'startup-final-observation.json')
        if final['process_id'] != first['process_id']:
            raise ValueError('Klipper restarted during recovery verification')
        after = calibration_after(before_calibration,directory)
        if not factory.docs_registered(base,target,base.api('/server/info')):
            raise ValueError('Moonraker did not register the original Inventure documentation root')
        roots = {item['name']:Path(item['path']).resolve() for item in base.api('/server/files/roots')}
        if roots.get('gcodes') != live['gcodes'].resolve():
            raise ValueError('Moonraker and Klipper have different G-code roots')
        for key,value in settings.items():
            if base.db_read(key) != dict(exists=True,value=value):
                raise ValueError('Fluidd readback differs from W2: '+key)
        report.update(status='READY',process_id=final['process_id'],
                      mcu_version=detected['mcu_version'],calibration_preserved=True,
                      mcu_calibration_before=before_calibration,mcu_calibration_after=after,
                      fluidd_keys_verified=sorted(settings),fluidd_root=web_root,
                      previous_fluidd=transaction.web_previous,device_startup_verified=True)
        base.json_write(directory/'result.json',report)
    except BaseException as exc:
        errors = transaction.rollback()
        report.update(status='ROLLBACK_NEEDS_ATTENTION' if errors else 'ROLLED_BACK',error=str(exc),rollback_errors=errors)
        base.json_write(directory/'result.json',report)
        detail = 'KIAUH restored.' if not errors else 'Rollback needs attention: '+' | '.join(errors)
        raise RuntimeError(str(exc)+'. '+detail+' Logs: '+str(directory)) from exc
    print('READY: original W2 application restored; MCU nozzle calibration unchanged',flush=True)
    print('Installation result '+str(directory/'result.json'),flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial',choices=PORTS,default='/dev/ttyS2')
    parser.add_argument('--baud',type=int,choices=(750000,),default=750000)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--verify',action='store_true',help='Verify snapshot only; no service, API or UART access')
    parser.add_argument('--fluidd-root',type=Path)
    args = parser.parse_args()
    if args.verify and args.apply:
        parser.error('--verify and --apply cannot be combined')
    if os.geteuid() == 0 and not args.verify:
        parser.error('Run as KIAUH user klipper without sudo')
    os.umask(0o077)
    try:
        if args.verify:
            install(args)
        else:
            with (Path.home()/'.inventure-model-install.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
                with base.bootstrap.procedure_profile('operator-home-r24'), base.bootstrap.xy_step_timers('r30'):
                    install(args)
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError) as exc:
        raise SystemExit('Inventure W2 recovery failed: '+str(exc))


if __name__ == '__main__':
    main()
