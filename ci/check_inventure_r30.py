#!/usr/bin/env python3
"""Rebuild and exercise the installed R30 host in a new, isolated directory.

Uses the production bootstrap, runtime overlay and fresh-host configuration
stager. It never calls installation, service discovery, UART or MCU flashing.
The optional browser check serves a supplied Fluidd build on loopback and uses
simulated Moonraker data; this script does not download dependencies or assets.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def manifest(directory, names=None):
    paths = sorted(directory.rglob('*')) if names is None else [directory/name for name in sorted(names)]
    records = {}
    for path in paths:
        relative = path.relative_to(directory)
        if '__pycache__' in relative.parts or path.suffix == '.pyc':
            continue
        if path.is_symlink():
            records[str(relative)] = dict(symlink=os.readlink(path))
        elif path.is_file():
            data = path.read_bytes()
            records[str(relative)] = dict(bytes=len(data), sha256=sha256(data).hexdigest())
    return records


def write_json(path, value):
    data = (json.dumps(value, indent=2, sort_keys=True)+'\n').encode()
    temporary = path.with_suffix(path.suffix+'.tmp')
    with temporary.open('wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return sha256(data).hexdigest()


@contextmanager
def capture_output(path):
    """Keep Python and inherited subprocess output in the same diagnostic log."""
    sys.stdout.flush()
    sys.stderr.flush()
    with path.open('w') as stream:
        saved = [os.dup(fd) for fd in (1, 2)]
        try:
            for fd in (1, 2):
                os.dup2(stream.fileno(), fd)
            try:
                yield
            except BaseException:
                traceback.print_exc()
                raise
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            for fd, original in zip((1, 2), saved):
                os.dup2(original, fd)
                os.close(original)
            stream.flush()
            os.fsync(stream.fileno())


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args], text=True)


def check(args):
    destination = args.destination.expanduser().resolve()
    if destination.is_relative_to(ROOT):
        raise ValueError('Choose a new destination outside the source checkout')
    destination.mkdir(parents=True, exist_ok=False)
    report_path = destination/'report.json'
    report = dict(status='RUNNING', started_at=datetime.now(timezone.utc).isoformat(),
                  physical_hardware=False, deployed=False, python=sys.version,
                  browser=dict(status='NOT_RUN', reason='Not reached' if args.fluidd_dist is not None
                               else 'No --fluidd-dist supplied'), stages=[])

    def stage(name, callback):
        record = dict(name=name, status='RUNNING', log=name+'.log')
        report['stages'].append(record)
        write_json(report_path, report)
        start = time.monotonic()
        try:
            with capture_output(destination/record['log']):
                result = callback()
        except BaseException as exc:
            record.update(status='FAIL', error=str(exc))
            raise
        else:
            record['status'] = 'PASS'
            print('PASS '+name, flush=True)
            return result
        finally:
            record['seconds'] = round(time.monotonic()-start, 3)
            write_json(report_path, report)

    try:
        report['source_sha'] = git('rev-parse', 'HEAD').strip()
        report['working_tree_status'] = git('status', '--porcelain', '--untracked-files=normal').splitlines()
        source_names = set(filter(None, git('ls-files', '-z', '--cached', '--others', '--exclude-standard').split('\0')))
        sources = manifest(ROOT, source_names)
        report['source_manifest_sha256'] = write_json(destination/'source-files.json', sources)

        import inventure_bootstrap as bootstrap
        from trial import install as r30
        spec = importlib.util.spec_from_file_location('r30_ci_fresh_installer', ROOT/'install-r30.py')
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        base_host, runtime = destination/'base-runtime', destination/'model-runtime'
        with bootstrap.procedure_profile('operator-home-r24'), bootstrap.xy_step_timers('r30'):
            stage('bootstrap', lambda: bootstrap.prepare_host(base_host))
        stage('runtime-overlay', lambda: r30.stage_model_runtime(base_host, runtime))
        stage('alignment-tray-return', lambda: subprocess.run(
            [sys.executable, str(ROOT/'ci/check_alignment_return.py'), str(runtime)], check=True))
        temperature = destination/'host-temperature'
        temperature.write_text('35000\n')
        report['configurations'] = []
        for restore in (False, True):
            name = 'restored' if restore else 'fresh'
            case = destination/name
            config_root, gcodes = case/'live/config', case/'live/gcodes'
            config_root.mkdir(parents=True)
            gcodes.mkdir()
            config = config_root/'printer.cfg'
            config.write_text('[mcu]\nserial: /dev/serial/by-id/<your-mcu-id>\n\n'
                              '[printer]\nkinematics: none\nmax_velocity: 1000\nmax_accel: 1000\n')
            live = dict(config=config, gcodes=gcodes, argv=[sys.executable])
            options = SimpleNamespace(serial=str(destination/'not-connected-uart'), baud=750000,
                                      host_temperature_path=str(temperature), restore_field_calibration=restore)
            before = manifest(case/'live')
            stage(name, lambda: fresh.stage_config(runtime, case/'config', live, options))
            if manifest(case/'live') != before:
                raise ValueError(name+' validation modified the input configuration or G-code directory')
            if not restore and any((case/'config'/file).exists() for file in fresh.CALIBRATION_FILES):
                raise ValueError('Fresh configuration retained replay calibration data')
            if restore:
                for file, data in fresh.field_calibration().items():
                    if (case/'config'/file).read_bytes() != data:
                        raise ValueError('Restored calibration changed during replay: '+file)
            log = (case/'offline-validation.log').read_text()
            groups = [line[4:-4] for line in log.splitlines() if line.startswith('=== ') and line.endswith(' ===')]
            report['configurations'].append(dict(name=name, status='PASS', offline_groups=groups,
                restored_field_calibration=restore, input_files_unchanged=True,
                replay_pad_fixture_removed=not restore,
                config_manifest_sha256=write_json(case/'config-files.json', manifest(case/'config'))))

        report['runtime_manifest_sha256'] = write_json(destination/'runtime-files.json', manifest(runtime))
        if args.fluidd_dist is not None:
            dist = args.fluidd_dist.expanduser().resolve(strict=True)
            if not (dist/'index.html').is_file():
                raise ValueError('--fluidd-dist must contain the compiled Fluidd index.html')
            command = [sys.executable, str(ROOT/'ci/check_fluidd_browser.py'), str(dist)]
            if args.chromium is not None:
                command.extend(['--chromium', str(args.chromium.expanduser().resolve(strict=True))])
            report['browser'] = dict(status='RUNNING', dist=str(dist),
                manifest_sha256=write_json(destination/'fluidd-files.json', manifest(dist)))
            stage('fluidd-browser', lambda: subprocess.run(command, check=True))
            report['browser']['status'] = 'PASS'
        current_names = set(filter(None, git('ls-files', '-z', '--cached', '--others', '--exclude-standard').split('\0')))
        if (current_names != source_names or manifest(ROOT, source_names) != sources
                or git('rev-parse', 'HEAD').strip() != report['source_sha']):
            raise ValueError('Source files or HEAD changed during validation')
        report['status'] = 'PASS'
    except BaseException as exc:
        report.update(status='FAIL', error=type(exc).__name__+': '+str(exc))
        if report['browser']['status'] == 'RUNNING':
            report['browser']['status'] = 'FAIL'
        print(report['error'], file=sys.stderr, flush=True)
    finally:
        report['finished_at'] = datetime.now(timezone.utc).isoformat()
        write_json(report_path, report)
    print('R30 '+report['status']+' — '+str(report_path), flush=True)
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, required=True, help='New directory outside the source checkout')
    parser.add_argument('--fluidd-dist', type=Path, help='Also test this already assembled Fluidd build')
    parser.add_argument('--chromium', type=Path, help='Explicit Chromium executable for --fluidd-dist')
    options = parser.parse_args()
    if options.chromium is not None and options.fluidd_dist is None:
        parser.error('--chromium requires --fluidd-dist')
    try:
        sys.exit(check(options))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, str(error)+'\n')
