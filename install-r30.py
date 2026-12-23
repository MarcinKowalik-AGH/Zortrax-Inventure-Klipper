#!/usr/bin/env python3
"""Install Inventure R30 Dual on a single, fresh KIAUH printer instance."""
import argparse
import configparser
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

from inventure_bootstrap_config import _published_nozzle_pad_record, _read_tree, _set_scalar
from trial import install as r30
from trial.maintenance import docs_registered


ROOT = Path(__file__).resolve().parent
FIELD = ROOT/'releases/rc-1.0/field-config'
base = r30.base
MCU_RELEASE = base.MCU_XY_STEP_R30_DIR_RELEASE
MCU_VERSION = MCU_RELEASE + '-710d47cd5819'
MCU_POWER_LED_VERSION = MCU_RELEASE + '-bd8f7a7b09fd'
MCU_RGB_SCENE_VERSION = MCU_RELEASE + '-bea330f4a73c'
MCU_OEM_PROBE_VERSION = MCU_RELEASE + '-261eadb32c53'
MCU_VERSIONS = (MCU_VERSION, MCU_POWER_LED_VERSION, MCU_RGB_SCENE_VERSION,
                MCU_OEM_PROBE_VERSION)
PAD = 'inventure_nozzle_pad.json'
LEVEL = 'inventure_platform_level.json'
MESH = 'inventure_pad_mesh.json'
CALIBRATION_FILES = (PAD, LEVEL, MESH, 'inventure_nozzle_xy.json', 'inventure_nozzle_offsets_pending.json')


def stock_gcode_path(path, data):
    """Recognize the KIAUH starter config without following its client includes."""
    data_root = path.parent.parent
    reader = configparser.RawConfigParser(inline_comment_prefixes=('#', ';'))
    text = (data or b'').decode('utf-8-sig')
    reader.read_string(text, str(path))
    stock = {
        'mcu': {'serial'},
        'printer': {'kinematics', 'max_velocity', 'max_accel'},
        'virtual_sdcard': {'path', 'on_error_gcode'},
        'include fluidd.cfg': set(), 'include mainsail.cfg': set(),
        'display_status': set(), 'pause_resume': set(), 'respond': set(),
    }
    for section in reader.sections():
        if section not in stock or set(reader.options(section)) - stock[section]:
            raise ValueError('Expected a fresh KIAUH printer.cfg. Existing section: ['+section+']')
    if ('#*# <---------------------- SAVE_CONFIG' in text
            or reader.get('printer', 'kinematics', fallback='none') != 'none'
            or reader.get('mcu', 'serial', fallback='') not in ('', '/dev/serial/by-id/<your-mcu-id>')):
        raise ValueError('The running printer.cfg is already configured for a printer. Use its upgrade procedure.')
    gcodes = Path(reader.get('virtual_sdcard', 'path', fallback=str(data_root/'gcodes'))).expanduser()
    if not gcodes.is_absolute() or not gcodes.is_dir():
        raise ValueError('Expected an existing absolute KIAUH G-code directory: '+str(gcodes))
    return gcodes.resolve()


def discover_stock():
    process, argv, index, script = base.core.running_service_script()
    if process.stat().st_uid != os.geteuid():
        raise ValueError('Run the installer as the user running klipper.service')
    if index != 1 or not Path(argv[0]).is_absolute() or not Path(argv[0]).is_file():
        raise ValueError('Cannot preserve the standard KIAUH Klipper Python interpreter')
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument('config', type=Path)
    parser.add_argument('-I', '--input-tty', type=Path, default=Path('/tmp/printer'))
    parser.add_argument('-l', '--logfile', type=Path)
    parser.add_argument('-a', '--api-server', type=Path, required=True)
    parser.add_argument('-v', action='store_true')
    options, extra = parser.parse_known_args(argv[index+1:])
    config = options.config
    if extra or any(not p.is_absolute() for p in (config, options.input_tty, options.api_server,
                                                 options.logfile or config)):
        raise ValueError('Expected the standard KIAUH Klipper command and absolute config/socket/log paths')
    if config.name != 'printer.cfg' or config.parent.name != 'config':
        raise ValueError('Expected KIAUH config/printer.cfg. An installed R30 uses trial/install.py for updates.')
    if base.regular_bytes(base.DROPIN) is not None:
        raise ValueError('A previous Inventure service override exists. Use the existing installation upgrade.')
    body = base.regular_bytes(config)
    gcodes = stock_gcode_path(config, body)
    server = base.api('/server/info')
    moon = base.api('/server/config')['config']
    raw_socket = moon['server'].get('klippy_uds_address', '/tmp/klippy_uds')
    socket = Path(raw_socket.replace('{data_path}', str(config.parent.parent))).expanduser()
    if not socket.is_absolute() or socket.resolve() != options.api_server.resolve():
        raise ValueError('Moonraker on port 7125 points to a different Klipper socket')
    pid = int(process.name)
    host = script.parent.parent
    if server.get('klippy_state') not in ('startup', 'error', 'disconnected', 'initializing'):
        raise ValueError('Expected an uncommissioned Klipper instance. Current state: '+str(server.get('klippy_state')))
    if server.get('klippy_connected'):
        info = base.api('/printer/info')
        if (info.get('process_id') != pid or Path(info.get('klipper_path', '')).resolve() != host
                or Path(info.get('config_file', '')).resolve() != config):
            raise ValueError('Moonraker and systemd identify different Klipper instances')
    return dict(pid=pid, argv=argv, host=host, config=config, config_bytes=body, gcodes=gcodes)


def field_calibration():
    states = {name: (FIELD/name).read_bytes() for name in (PAD, LEVEL, MESH)}
    mesh = json.loads(states[MESH])
    references = mesh['profiles'][mesh['selected']]['references']
    for name, key in ((PAD, 'pad'), (LEVEL, 'level')):
        if sha256(states[name]).hexdigest() != references[key]:
            raise ValueError('Published mesh does not match '+name)
    return states


def stage_config(target, stage, live, args):
    stage.mkdir()
    for path in sorted(FIELD.glob('*.cfg')):
        if not path.is_file() or path.is_symlink():
            raise ValueError('Expected a regular release file: '+str(path))
        (stage/path.name).write_bytes(path.read_bytes())
    main = stage/r30.MODEL_CONFIG
    (stage/r30.RFID_CFG).write_bytes((r30.HERE/r30.RFID_CFG).read_bytes())
    main.write_text(r30.before_save_block(main.read_text(), '[include %s]' % r30.RFID_CFG))
    module = base.updater.klipper_config_module(target)
    parsed, originals = _read_tree(module, main)
    # Apply the same missing-section additions as an R30 upgrade. The archived
    # field profile predates new operator menus, while its tuning is retained.
    feature_files = r30.trial_config_files(main.name, main.read_text(),
        {str(path.relative_to(stage)): data for path, data in originals.items()})
    r30.print_fan_config_files(main, parsed, feature_files)
    r30.print_thermal_config_files(main, parsed, feature_files)
    r30.motion_config_files(main, parsed, feature_files)
    r30.panel_config.update_power_led(main, feature_files, originals)
    for name, text in feature_files.items():
        (stage/name).write_text(text)
    for section, option, value in (
            ('mcu', 'serial', args.serial), ('mcu', 'baud', args.baud),
            ('virtual_sdcard', 'path', live['gcodes']),
            ('temperature_sensor Host', 'sensor_path', args.host_temperature_path)):
        _set_scalar(module, main, section, option, value)
    r30.update_motion_limits(module, main)
    report = r30.panel_config.audit(module, main)
    base.json_write(stage.parent/'klipper-config-audit.json', report)

    states = field_calibration() if args.restore_field_calibration else {}
    for name, data in states.items():
        (stage/name).write_bytes(data)
    files = {path.name: path.read_bytes() for path in stage.iterdir()}
    changes, unchanged = {}, {}
    for name in sorted(files.keys() | set(CALIBRATION_FILES)):
        path = live['config'].with_name(name)
        after = files.get(name)
        before = base.regular_bytes(path)
        if before not in (None, after):
            raise ValueError('An existing file differs from the published R30 config: '+str(path))
        if before == after:
            unchanged[path] = before
        else:
            changes[path] = (before, after)
    if states:
        r30.validate_offline(live['argv'][0], target, main, stage.parent)
    else:
        # Geometry in the replay is a fixture. The deployment above is complete.
        subprocess.run([live['argv'][0], str(r30.HERE/'validate.py'), str(target), str(main)],
                       check=True)
        fixture = stage/PAD
        fixture.write_bytes(_published_nozzle_pad_record()[0])
        try:
            r30.validate_offline(live['argv'][0], target, main, stage.parent)
        finally:
            fixture.unlink()
    return changes, unchanged, [live['config'].with_name(name) for name in report['include_tree']]


def matched_mcu(status):
    constants = status.get('mcu_constants', {})
    version = status.get('mcu_version')
    if constants.get('INVENTURE_MCU_RELEASE') != MCU_RELEASE or version not in MCU_VERSIONS:
        raise ValueError('Expected a published R30 MCU ('+', '.join(MCU_VERSIONS)+'). Observed: '+str(version))
    if version != MCU_VERSION and not r30.mcu_owns_power_led(status):
        raise ValueError('The matched R30 firmware must expose the MCU Power LED owner')
    if version in (MCU_RGB_SCENE_VERSION, MCU_OEM_PROBE_VERSION) and not r30.mcu_rgb_scenes(status):
        raise ValueError('The matched R30 firmware must expose the MCU RGB scenes')
    if (version == MCU_OEM_PROBE_VERSION
            and str(constants.get('INVENTURE_ALIGNMENT_STAGES_ABI')) != '2'):
        raise ValueError('The published OEM probe firmware requires alignment stages ABI 2')
    if str(constants.get('INVENTURE_NATIVE_Z_UART_WINDOW_ABI')) != '1':
        raise ValueError('The matched R30 firmware must expose the native Z UART window')
    r30.require_temperature_mcu(status)
    r30.require_nozzle_offset_mcu(status)
    base.require_mcu(status)


def require_idle_board(status):
    matched_mcu(status)
    if status['config'].get('is_shutdown') != 0:
        raise ValueError('MCU reports shutdown. Inspect the fault before restarting the printer.')
    if (any(status['board'].get(key) != 0 for key in ('armed', 'fault'))
            or any(status['control'].get(key) != 0 for key in ('mode', 'armed', 'active', 'latched', 'fault', 'reject'))):
        raise ValueError('MCU is armed, active or faulted. Inspect the state and retry after a clean idle power-up.')


def require_field_pad(pad, measurement):
    candidate = json.loads(measurement)['candidate']
    shift = candidate['t1_carriage_shift_mm']
    expected = tuple(round(v * 1_000_000) for v in (shift['X'], shift['Y'], candidate['t1_lower_by_mm']))
    if (pad.get('status') != 0 or pad.get('revision', 0) <= 0 or pad.get('flags', 0) >> 2 != 1
            or not pad['flags'] & 1 or tuple(pad.get(key) for key in ('px', 'py', 'pz')) != expected):
        raise ValueError('The active MCU PAD does not match this printer’s published calibration.')


def uart_preflight(python, target, args, directory, calibration):
    argv = [python, str(r30.HERE/'r30_mcu_probe.py'), str(target),
            args.serial, str(args.baud), *MCU_VERSIONS]
    if calibration is not None:
        argv.append('--read-pad')
    stream = subprocess.run(argv, capture_output=True, text=True, timeout=45)
    (directory/'mcu-probe.log').write_text(stream.stdout+stream.stderr)
    if stream.returncode:
        raise ValueError(stream.stderr.strip() or 'Could not identify the MCU on '+args.serial)
    status = json.loads(stream.stdout)
    require_idle_board(status)
    if calibration is not None:
        require_field_pad(status['pad'], calibration)
    print('PASS R30 MCU identity and idle status', flush=True)


def moonraker_plan(live, klipper_files, web_root):
    moon_config = base.updater.running_moonraker_config(live['config'])
    if moon_config is None:
        raise ValueError('Cannot identify the active KIAUH Moonraker configuration')
    updates = {}
    snapshots = {path: base.regular_bytes(path) for path in base.layout.moonraker_files(moon_config)}
    retired = base.layout.organize_moonraker(moon_config, klipper_files, web_root, updates,
                                           clean_authorization=False)
    for section, options in base.api('/server/config')['config'].items():
        if section in retired or not section.startswith('update_manager ') or options.get('type') != 'web':
            continue
        location = options.get('path')
        if location and Path(location).expanduser().resolve() == web_root:
            raise ValueError('Moonraker updater already owns the Fluidd root: ['+section+']')
    return updates, snapshots, retired


def ready(target, main, args, observation):
    result = base.wait_ready(target, main, seconds=120, observation_path=observation)
    if result.get('firmware_restart_required'):
        raise ValueError('The MCU reported Klipper shutdown instead of Ready')
    mcu = result['objects']['configfile']['config']['mcu']
    if mcu.get('serial') != args.serial or int(mcu.get('baud', 0)) != args.baud:
        raise ValueError('The active UART differs from the commissioned connection')
    matched_mcu(result['objects']['mcu'])
    return result


def install(args):
    live = discover_stock()
    python = live['argv'][0]
    base_host = Path.home()/'klipper-inventure-r38.6'
    if base_host.exists():
        base.bootstrap.verify_host(base_host)
    else:
        base.bootstrap.prepare_host(base_host)
    stamp = datetime.now(timezone.utc).strftime('model-%Y%m%dT%H%M%S%f')
    directory = Path.home()/'inventure-installations'/stamp
    directory.mkdir(parents=True, mode=0o700)
    print('Installation log directory '+str(directory), flush=True)
    target = directory/'model-runtime'
    r30.stage_model_runtime(base_host, target)
    updates, unchanged, klipper_files = stage_config(target, directory/'config', live, args)
    main = live['config'].with_name(r30.MODEL_CONFIG)
    argv = list(live['argv'])
    argv[1:3] = [str(target/'klippy/klippy.py'), str(main)]
    unit = base.unit_text(argv, target)
    base.validate_service_unit(unit, directory)
    updates.update(r30.model_files(live['gcodes']))

    if args.apply:
        subprocess.run(['sudo', '-v'], check=True, timeout=120)
    web_root = base.fluidd_web.web_root(args.fluidd_root)
    web_source = base.fluidd_web.r30_tool_from_origin(ROOT, directory)
    moon_updates, moon_files, retired = moonraker_plan(live, klipper_files, web_root)
    if set(moon_updates).intersection(updates):
        raise ValueError('Klipper and Moonraker share a destination file')
    updates.update(moon_updates)
    commit = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    calibration = (directory/'config'/PAD).read_bytes() if args.restore_field_calibration else None
    report = dict(installer_commit=commit, source_commit=base.bootstrap.SOURCE_COMMIT,
                  mcu_expected=MCU_VERSIONS, config=main, serial=args.serial, baud=args.baud,
                  fluidd_build_commit=base.fluidd_web.R30_LOADED_LABEL_COMMIT,
                  field_calibration=bool(calibration), retired_stock_web_updaters=retired,
                  directory=directory, status='OFFLINE_PASS')
    base.json_write(directory/'result.json', report)
    if not args.apply:
        print('PASS offline preparation. Add --apply to check the MCU and activate.', flush=True)
        return report

    (directory/'base-service.conf').write_bytes(base.unit_text(live['argv'], live['host']))
    base.json_write(directory/r30.KIAUH_ORIGIN, dict(config=live['config'], host=live['host']))

    def check_unchanged():
        if any(base.regular_bytes(path) != data for path, data in unchanged.items()):
            raise ValueError('R30 configuration or calibration appeared or changed during preparation')

    def before_start():
        uart_preflight(python, target, args, directory, calibration)
        check_unchanged()

    transaction = base.InstallTransaction(
        directory, updates, unit, bool(moon_updates), web_root, before_start=before_start)
    if discover_stock() != live or any(base.regular_bytes(p) != data for p, data in moon_files.items()):
        raise ValueError('KIAUH services or configuration changed during preparation')
    check_unchanged()
    try:
        transaction.activate_files()
        first = ready(target, main, args, directory/'startup-observation.json')
        detected = first['objects']['mcu']
        r30.require_running_features(mcu_temperature=True, installed_rfid=True, operator_rfid=True,
                                     power_led_mode='managed', mcu_power_led=r30.mcu_owns_power_led(detected),
                                     rgb_scenes=r30.mcu_rgb_scenes(detected))
        transaction.settings_changed = True
        groups = base.dashboard.setup(
            base.dashboard.BASE, directory, apply=True, wait=30, english=True,
            expected_revision=base.bootstrap.HOST_REVISION, expected_pid=first['process_id'])
        transaction.web_previous = base.fluidd_web.activate(web_source, web_root, base.fluidd_web.R30_TOOL_TAG)
        if not base.fluidd_web.same_build(web_source, web_root):
            raise ValueError('The deployed Fluidd build differs from the GitHub package')
        final = ready(target, main, args, directory/'startup-final-observation.json')
        if final['process_id'] != first['process_id']:
            raise ValueError('Klipper restarted during Fluidd activation')
        if not docs_registered(base, target, base.api('/server/info')):
            raise ValueError('Moonraker did not register the Inventure documentation root')
        roots = {item['name']: Path(item['path']).resolve() for item in base.api('/server/files/roots')}
        if roots.get('gcodes') != live['gcodes'].resolve():
            raise ValueError('Moonraker and Klipper have different G-code directories')
        report.update(status='READY', host=target, process_id=final['process_id'],
                      mcu_version=final['objects']['mcu']['mcu_version'],
                      fluidd_root=web_root, fluidd_groups=groups, previous_fluidd=transaction.web_previous)
        base.json_write(directory/'result.json', report)
    except BaseException as exc:
        errors = transaction.rollback()
        message = 'KIAUH restored. ' if not errors else 'Rollback needs attention. '+' | '.join(errors)+' '
        raise RuntimeError(str(exc)+'. '+message+'Logs: '+str(directory)) from exc
    print('Ready: '+str(main), flush=True)
    print('Installation result '+str(directory/'result.json'), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Activate after offline validation')
    parser.add_argument('--serial', default='/dev/ttyS5', help='P4 UART device (default: %(default)s)')
    parser.add_argument('--baud', type=int, default=750000,
                        choices=(19200, 57600, 115200, 250000, 500000, 750000, 1000000, 1500000, 2000000),
                        help='Baud configured in InventureBoot (default: %(default)s)')
    parser.add_argument('--fluidd-root', type=Path, help='Existing Fluidd nginx root if more than one exists')
    parser.add_argument('--host-temperature-path', type=Path, default=Path('/sys/class/thermal/thermal_zone0/temp'),
                        help='Armbian CPU temperature file (default: %(default)s)')
    parser.add_argument('--restore-field-calibration', action='store_true',
                        help='Restore published PAD/level/mesh for the same printer and tray')
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error('Run as the KIAUH Klipper user without sudo')
    if not Path(args.serial).is_absolute() or not args.host_temperature_path.is_absolute():
        parser.error('Use absolute device and sensor paths')
    os.umask(0o077)
    try:
        with (Path.home()/'.inventure-model-install.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with base.bootstrap.procedure_profile('operator-home-r24'), base.bootstrap.xy_step_timers('r30'):
                install(args)
    except (OSError, ValueError, KeyError, RuntimeError, configparser.Error, subprocess.SubprocessError) as exc:
        raise SystemExit('Inventure R30 installation failed: '+str(exc))


if __name__ == '__main__':
    main()
