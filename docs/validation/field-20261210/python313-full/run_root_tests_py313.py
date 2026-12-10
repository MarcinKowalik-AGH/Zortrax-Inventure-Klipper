#!/usr/bin/env python3
"""Run every top-level tests/test_*.py in an independent Python 3.13 process.

Adapted from the completed validation/full-unittest/run_modules.py runner.
Nothing executes without an explicit --execute and the expected clean commit.
"""
import argparse
import concurrent.futures
from datetime import datetime, timezone
import hashlib
from importlib.metadata import distributions
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
import time


COUNT_KEYS = ('tests', 'passed', 'failures', 'errors', 'skipped',
              'expected_failures', 'unexpected_successes')


def sha256_file(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(data)
    return value.hexdigest()


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True)


def manifest(repo):
    result = {}
    names = git(repo, 'ls-files', '-z').split('\0')
    for name in sorted(name for name in names if name):
        path = repo / name
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            result[name] = dict(symlink=os.readlink(path))
        elif stat.S_ISREG(info.st_mode):
            result[name] = dict(bytes=info.st_size, mode=oct(stat.S_IMODE(info.st_mode)),
                                sha256=sha256_file(path))
        else:
            raise ValueError('Non-regular tracked source: ' + name)
    return result


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-commit', required=True)
    parser.add_argument('--jobs', type=int, default=4, choices=range(1, 5))
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if not args.execute:
        parser.error('Prepared only: pass --execute after the stable-tree signal')
    if sys.version_info[:3] != (3, 13, 5):
        raise ValueError('Use the exact Python 3.13.5 environment')
    repo = args.repo.expanduser().resolve(strict=True)
    output = args.output.expanduser().resolve()
    if output.is_relative_to(repo):
        raise ValueError('Results must be outside the source checkout')
    commit = git(repo, 'rev-parse', 'HEAD').strip()
    if commit != args.expected_commit:
        raise ValueError('Source HEAD does not match the authorized stable commit')
    if git(repo, 'status', '--porcelain').strip():
        raise ValueError('The source checkout must be clean before the full gate')
    files = sorted((repo / 'tests').glob('test_*.py'))
    if not files:
        raise ValueError('No root test modules found')
    output.mkdir(parents=True, exist_ok=False)
    initial_manifest = manifest(repo)
    write_json(output / 'source-files-before.json', initial_manifest)
    write_json(output / 'test-inventory.json', [str(p.relative_to(repo)) for p in files])
    started = time.monotonic()
    results = []
    meta = dict(started_at=datetime.now(timezone.utc).isoformat(),
                source_commit=commit, source_tree=git(repo, 'rev-parse', 'HEAD^{tree}').strip(),
                python=sys.version, python_executable=sys.executable,
                platform=platform.platform(), repo=str(repo), concurrency=args.jobs,
                modules_expected=len(files), exclusions=[],
                dependencies=dict(sorted((d.metadata['Name'], d.version) for d in distributions())),
                source_manifest_sha256=sha256_file(output / 'source-files-before.json'),
                runner_sha256=sha256_file(Path(__file__)),
                serial_opened=False, firmware_flashed=False, physical_hardware=False)

    def run(path):
        begin = time.monotonic()
        log = output / (path.stem + '.log')
        command = [sys.executable, '-m', 'unittest', 'discover',
                   '-s', 'tests', '-p', path.name, '-v']
        timed_out = False
        with log.open('wb') as stream:
            try:
                done = subprocess.run(command, cwd=repo, stdout=stream, stderr=subprocess.STDOUT,
                                      timeout=1800, env=dict(os.environ, PYTHONUNBUFFERED='1'))
                code = done.returncode
            except subprocess.TimeoutExpired:
                code, timed_out = 124, True
        text = log.read_text(errors='replace')
        totals = re.findall(r'^Ran (\d+) tests? in ([0-9.]+)s\s*$', text, re.M)
        summaries = re.findall(r'^(OK|FAILED)(?: \(([^\n]+)\))?\s*$', text, re.M)
        counts = dict(tests=int(totals[-1][0]) if totals else 0, failures=0, errors=0,
                      skipped=0, expected_failures=0, unexpected_successes=0)
        if summaries:
            mapping = {'failures': 'failures', 'errors': 'errors', 'skipped': 'skipped',
                       'expected failures': 'expected_failures',
                       'unexpected successes': 'unexpected_successes'}
            for key, value in re.findall(r'([a-z ]+)=(\d+)', summaries[-1][1]):
                if key.strip() in mapping:
                    counts[mapping[key.strip()]] = int(value)
        counts['passed'] = counts['tests'] - sum(counts[key] for key in (
            'failures', 'errors', 'skipped', 'expected_failures', 'unexpected_successes'))
        status = ('PASS' if code == 0 and totals and summaries and summaries[-1][0] == 'OK'
                  else 'FAIL')
        return dict(module=path.name, command=command, exit_code=code, status=status,
                    timed_out=timed_out, duration_s=round(time.monotonic() - begin, 3),
                    unittest_duration_s=float(totals[-1][1]) if totals else None,
                    log=log.name, log_sha256=sha256_file(log), **counts)

    def save(final=None):
        summary = dict(meta, status='RUNNING', modules_completed=len(results),
                       modules_passed=sum(row['status'] == 'PASS' for row in results),
                       duration_s=round(time.monotonic() - started, 3),
                       totals={key: sum(row[key] for row in results) for key in COUNT_KEYS},
                       results=sorted(results, key=lambda row: row['module']))
        if final is not None:
            summary.update(final)
        write_json(output / 'summary.json', summary)
        return summary

    save()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        pending = {pool.submit(run, path): path for path in files}
        for future in concurrent.futures.as_completed(pending):
            row = future.result()
            results.append(row)
            save()
            print(f"{len(results):02d}/{len(files)} {row['status']} {row['module']} "
                  f"tests={row['tests']} failures={row['failures']} errors={row['errors']} "
                  f"skipped={row['skipped']} duration={row['duration_s']}s", flush=True)
    final_manifest = manifest(repo)
    write_json(output / 'source-files-after.json', final_manifest)
    final_commit = git(repo, 'rev-parse', 'HEAD').strip()
    source_changes = sorted(name for name in set(initial_manifest) | set(final_manifest)
                            if initial_manifest.get(name) != final_manifest.get(name))
    final_inventory = sorted((repo / 'tests').glob('test_*.py'))
    source_unchanged = (not source_changes and final_commit == commit and final_inventory == files
                        and not git(repo, 'status', '--porcelain').strip())
    passed = len(results) == len(files) and all(row['status'] == 'PASS' for row in results)
    final = dict(status='PASS' if passed and source_unchanged else 'FAIL',
                 completed_at=datetime.now(timezone.utc).isoformat(),
                 source_unchanged=source_unchanged, source_changes=source_changes,
                 final_source_commit=final_commit,
                 final_source_manifest_sha256=sha256_file(output / 'source-files-after.json'))
    summary = save(final)
    print(json.dumps({key: summary[key] for key in (
        'status', 'source_commit', 'source_unchanged', 'modules_passed',
        'modules_expected', 'totals', 'duration_s')}, indent=2), flush=True)
    return 0 if summary['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
