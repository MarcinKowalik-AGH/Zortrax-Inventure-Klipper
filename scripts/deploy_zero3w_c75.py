#!/usr/bin/env python3
"""Deploy the unchanged published c75 R30 host on a stock KIAUH instance."""
import argparse
import configparser
from datetime import datetime, timezone
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys


REPOSITORY = 'https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper.git'
SOURCE = 'c75beb0effa178dae4359543496e78ee5589e2dc'
TAG = 'inventure-r30-oem-alignment-20261216'
MCU = 'RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-1c63bad76aaf'


def git(source, *arguments):
    return subprocess.check_output(['git', '-C', str(source), *arguments], text=True).strip()


def unchanged_source(source):
    if git(source, 'rev-parse', 'HEAD') != SOURCE:
        raise ValueError('Expected the original published source '+SOURCE)
    if git(source, 'status', '--porcelain', '--untracked-files=normal'):
        raise ValueError('Published source contains local changes: '+str(source))


def load_source(source):
    if not source.exists():
        subprocess.run(['git', 'clone', '--single-branch', '--branch', TAG,
                        REPOSITORY, str(source)], check=True)
    unchanged_source(source)
    sys.path.insert(0, str(source))
    spec = importlib.util.spec_from_file_location('original_c75_installer', source/'install-r30.py')
    factory = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(factory)
    if factory.ROOT != source or factory.r30.ROOT != source:
        raise ValueError('An installer module came from a different source checkout')
    return factory


def matched_mcu(factory, status):
    constants = status.get('mcu_constants', {})
    if status.get('mcu_version') != MCU:
        raise ValueError('Expected published MCU '+MCU+'; observed '+str(status.get('mcu_version')))
    if (constants.get('INVENTURE_MCU_RELEASE') != factory.MCU_RELEASE
            or str(constants.get('INVENTURE_ALIGNMENT_STAGES_ABI')) != '1'
            or str(constants.get('INVENTURE_NATIVE_Z_UART_WINDOW_ABI')) != '1'):
        raise ValueError('The published c75 MCU capabilities do not match')
    r30 = factory.r30
    if not r30.mcu_owns_power_led(status) or not r30.mcu_rgb_scenes(status):
        raise ValueError('The published MCU Power LED and RGB capabilities are required')
    r30.require_temperature_mcu(status)
    r30.require_nozzle_offset_mcu(status)
    factory.base.require_mcu(status)


def idle_mcu(factory, status):
    matched_mcu(factory, status)
    if status['config'].get('is_shutdown') != 0:
        raise ValueError('MCU reports shutdown; inspect the fault before installing')
    if (any(status['board'].get(key) != 0 for key in ('armed', 'fault'))
            or any(status['control'].get(key) != 0 for key in
                   ('mode', 'armed', 'active', 'latched', 'fault', 'reject'))):
        raise ValueError('MCU is armed, active or faulted; a clean idle state is required')


def probe(factory, python, runtime, args, directory):
    command = [python, str(factory.r30.HERE/'r30_mcu_probe.py'), str(runtime),
               args.serial, str(args.baud), MCU]
    result = subprocess.run(command, capture_output=True, text=True, timeout=45)
    (directory/'mcu-probe.log').write_text(result.stdout+result.stderr)
    if result.returncode:
        raise ValueError(result.stderr.strip() or 'Could not identify the MCU on '+args.serial)
    status = json.loads(result.stdout)
    idle_mcu(factory, status)
    print('PASS published c75 MCU identity, ABI 1 and idle status', flush=True)


def ready(factory, runtime, config, args, observation):
    result = factory.base.wait_ready(runtime, config, seconds=120, observation_path=observation)
    if result.get('firmware_restart_required'):
        raise ValueError('MCU reported shutdown instead of Ready')
    active = result['objects']['configfile']['config']['mcu']
    if active.get('serial') != args.serial or int(active.get('baud', 0)) != args.baud:
        raise ValueError('The active UART differs from the commissioned connection')
    matched_mcu(factory, result['objects']['mcu'])
    return result


def deploy(factory, args):
    base, r30 = factory.base, factory.r30
    live = factory.discover_stock()
    python = live['argv'][0]
    base_host = Path.home()/'klipper-inventure-r38.6'
    if base_host.exists():
        base.bootstrap.verify_host(base_host)
    else:
        base.bootstrap.prepare_host(base_host)
    stamp = datetime.now(timezone.utc).strftime('model-%Y%m%dT%H%M%S%f')
    directory = Path.home()/'inventure-installations'/stamp
    directory.mkdir(parents=True, mode=0o700)
    print('Original application source '+SOURCE, flush=True)
    print('Installation log directory '+str(directory), flush=True)
    runtime = directory/'model-runtime'
    r30.stage_model_runtime(base_host, runtime)
    updates, unchanged, klipper_files = factory.stage_config(runtime, directory/'config', live, args)
    config = live['config'].with_name(r30.MODEL_CONFIG)
    argv = list(live['argv'])
    argv[1:3] = [str(runtime/'klippy/klippy.py'), str(config)]
    unit = base.unit_text(argv, runtime)
    base.validate_service_unit(unit, directory)
    updates.update(r30.model_files(live['gcodes']))
    if args.apply:
        subprocess.run(['sudo', '-v'], check=True, timeout=120)
    web_root = base.fluidd_web.web_root(args.fluidd_root)
    web_source = base.fluidd_web.r30_tool_from_origin(factory.ROOT, directory)
    moon_updates, moon_files, retired = factory.moonraker_plan(live, klipper_files, web_root)
    if set(moon_updates).intersection(updates):
        raise ValueError('Klipper and Moonraker share a destination file')
    updates.update(moon_updates)
    report = dict(application_commit=SOURCE, source_files_unchanged=True, mcu_expected=MCU,
                  config=config, serial=args.serial, baud=args.baud, directory=directory,
                  retired_stock_web_updaters=retired, status='OFFLINE_PASS')
    base.json_write(directory/'result.json', report)
    unchanged_source(args.source_directory)
    if not args.apply:
        print('PASS offline preparation; add --apply to check the MCU and activate', flush=True)
        return report
    (directory/'base-service.conf').write_bytes(base.unit_text(live['argv'], live['host']))
    base.json_write(directory/r30.KIAUH_ORIGIN, dict(config=live['config'], host=live['host']))

    def check_unchanged():
        if any(base.regular_bytes(path) != data for path, data in unchanged.items()):
            raise ValueError('Configuration changed during preparation')

    def before_start():
        probe(factory, python, runtime, args, directory)
        check_unchanged()

    transaction = base.InstallTransaction(directory, updates, unit, bool(moon_updates),
                                         web_root, before_start=before_start)
    if (factory.discover_stock() != live
            or any(base.regular_bytes(path) != data for path, data in moon_files.items())):
        raise ValueError('KIAUH services or configuration changed during preparation')
    check_unchanged()
    try:
        transaction.activate_files()
        first = ready(factory, runtime, config, args, directory/'startup-observation.json')
        detected = first['objects']['mcu']
        r30.require_running_features(mcu_temperature=True, installed_rfid=True, operator_rfid=True,
                                    power_led_mode='managed',
                                    mcu_power_led=r30.mcu_owns_power_led(detected),
                                    rgb_scenes=r30.mcu_rgb_scenes(detected))
        transaction.settings_changed = True
        groups = base.dashboard.setup(base.dashboard.BASE, directory, apply=True, wait=30,
                                      english=True, expected_revision=base.bootstrap.HOST_REVISION,
                                      expected_pid=first['process_id'])
        transaction.web_previous = base.fluidd_web.activate(
            web_source, web_root, base.fluidd_web.R30_TOOL_TAG)
        if not base.fluidd_web.same_build(web_source, web_root):
            raise ValueError('Deployed Fluidd differs from the published build')
        final = ready(factory, runtime, config, args, directory/'startup-final-observation.json')
        if final['process_id'] != first['process_id']:
            raise ValueError('Klipper restarted during Fluidd activation')
        if not factory.docs_registered(base, runtime, base.api('/server/info')):
            raise ValueError('Moonraker did not register the Inventure documentation root')
        roots = {item['name']: Path(item['path']).resolve()
                 for item in base.api('/server/files/roots')}
        if roots.get('gcodes') != live['gcodes'].resolve():
            raise ValueError('Moonraker and Klipper have different G-code directories')
        unchanged_source(args.source_directory)
        report.update(status='READY', host=runtime, process_id=final['process_id'],
                      mcu_version=detected['mcu_version'], fluidd_root=web_root,
                      fluidd_groups=groups, previous_fluidd=transaction.web_previous)
        base.json_write(directory/'result.json', report)
    except BaseException as exc:
        errors = transaction.rollback()
        message = 'KIAUH restored. ' if not errors else 'Rollback needs attention: '+' | '.join(errors)
        raise RuntimeError(str(exc)+'. '+message+' Logs: '+str(directory)) from exc
    print('Ready: '+str(config), flush=True)
    print('Installation result '+str(directory/'result.json'), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--source-directory', type=Path,
                        default=Path.home()/'inventure-original-c75beb0')
    parser.add_argument('--serial', default='/dev/ttyS2')
    parser.add_argument('--baud', type=int, default=750000, choices=(750000,))
    parser.add_argument('--fluidd-root', type=Path)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error('Run as klipper, without sudo')
    args.source_directory = args.source_directory.expanduser().resolve()
    if not Path(args.serial).is_absolute():
        parser.error('Use an absolute UART path')
    args.restore_field_calibration = False
    args.host_temperature_path = Path('/sys/class/thermal/thermal_zone0/temp')
    os.umask(0o077)
    try:
        with (Path.home()/'.inventure-model-install.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            factory = load_source(args.source_directory)
            with factory.base.bootstrap.procedure_profile('operator-home-r24'), \
                    factory.base.bootstrap.xy_step_timers('r30'):
                deploy(factory, args)
    except (OSError, ValueError, KeyError, RuntimeError, configparser.Error,
            subprocess.SubprocessError) as exc:
        parser.exit(1, 'Inventure c75 deployment failed: '+str(exc)+'\n')


if __name__ == '__main__':
    main()
