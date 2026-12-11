#!/usr/bin/env python3
"""Install the local Codex operator on an existing Inventure Linux host.

Default: print the plan. --apply: install CLI/tools, the explicitly requested
full sudo permission and a separate source checkout. No printer API writes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CODEX_VERSION = '0.177.1'
INSTALLER_URL = 'https://chatgpt.com/codex/install.sh'
REPOSITORY = 'MarcinKowalik-AGH/Zortrax-Inventure-Klipper'
ORIGIN = 'https://github.com/' + REPOSITORY + '.git'
BASE_BRANCH = 'fix/inventure-full-validation-20261210-field'
BASE_COMMIT = '90fa2faafe569b3959cfe1580a07c700976a526e'
WORK_BRANCH = 'fix/inventure-full-validation-on-device'
SUDO_FILE = '/etc/sudoers.d/99-inventure-codex'
SUDO_MARKER = '# Managed by Zortrax Inventure Codex setup\n'


def run(*args, capture=False, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, text=True,
                          capture_output=capture, **kwargs)


def output(*args):
    return run(*args, capture=True).stdout.strip()


def sudo_rule(account):
    if account == 'root' or not re.fullmatch(r'[a-z_][a-z0-9_-]*', account):
        raise ValueError('Run as the normal Klipper account, not root')
    return SUDO_MARKER + account + ' ALL=(ALL:ALL) NOPASSWD: ALL\n'


def validate_platform(system, machine, bits):
    if system != 'Linux' or bits != 64 or machine not in ('aarch64', 'arm64', 'x86_64', 'amd64'):
        raise ValueError('Codex setup requires 64-bit Linux ARM64 or x86_64; detected '
                         + '%s/%s/%s' % (system, machine, bits))


def owned_file(path, data, mode=0o600):
    """Create a local setup file; preserve an existing user-modified file."""
    if path.is_symlink():
        raise ValueError('Refusing to replace a symlink: ' + str(path))
    if path.exists():
        if not path.is_file() or path.read_bytes() != data:
            raise ValueError('Existing file differs; it has been preserved: ' + str(path))
        path.chmod(mode)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(data)


def install_sudo(account, temporary):
    """Validate, atomically install and roll back this one managed sudoers file."""
    candidate = temporary / 'sudoers'
    wanted = sudo_rule(account)
    candidate.write_text(wanted)
    os.chmod(candidate, 0o600)
    run('sudo', 'visudo', '-c')
    run('sudo', 'visudo', '-cf', candidate)
    def sudo_test(flag):
        result = subprocess.run(['sudo', 'test', flag, SUDO_FILE])
        if result.returncode not in (0, 1):
            raise subprocess.CalledProcessError(result.returncode, result.args)
        return result.returncode == 0

    if sudo_test('-L'):
        raise ValueError('The Codex sudoers path is a symlink; no change made')
    exists = sudo_test('-e')
    previous = run('sudo', 'cat', SUDO_FILE, capture=True).stdout if exists else None
    if previous is not None and not previous.startswith(SUDO_MARKER):
        raise ValueError('The sudoers file is not managed by this installer; preserved')
    staged = SUDO_FILE + '.staging-' + str(os.getpid())
    if previous != wanted:
        run('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0440', candidate, staged)
        run('sudo', 'mv', '-f', '--', staged, SUDO_FILE)
    try:
        run('sudo', 'visudo', '-c')
        # -k on this invocation rules out a cached password masking missing rights.
        run('sudo', '-n', '-k', 'true')
    except BaseException:
        if previous is None:
            run('sudo', 'rm', '-f', '--', SUDO_FILE)
        elif previous != wanted:
            candidate.write_text(previous)
            run('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0440', candidate, staged)
            run('sudo', 'mv', '-f', '--', staged, SUDO_FILE)
        raise


def ensure_checkout(workspace):
    """Existing checkouts, branches and working changes are never reset."""
    if workspace.is_symlink():
        raise ValueError('Source checkout must not be a symlink: ' + str(workspace))
    if workspace.exists():
        top = Path(output('git', '-C', workspace, 'rev-parse', '--show-toplevel')).resolve()
        if top != workspace.resolve():
            raise ValueError('Existing path is not a repository root: ' + str(workspace))
        origin = output('git', '-C', workspace, 'remote', 'get-url', 'origin')
        if origin not in (ORIGIN, ORIGIN[:-4], 'git@github.com:' + REPOSITORY + '.git'):
            raise ValueError('Existing checkout belongs to another repository; preserved')
        if output('git', '-C', workspace, 'rev-parse', '--is-shallow-repository') != 'false':
            raise ValueError('Existing checkout is shallow; preserved. Run git fetch --unshallow origin there first')
        run('git', '-C', workspace, 'cat-file', '-e', BASE_COMMIT + '^{commit}')
        if not (workspace / 'AGENTS.md').is_file():
            raise ValueError('Existing checkout is incomplete (AGENTS.md missing); preserved. '
                             'Finish its checkout before running setup again')
        return
    run('git', 'clone', '--no-checkout', '--branch', BASE_BRANCH,
        '--', ORIGIN, workspace)
    run('git', '-C', workspace, 'switch', '-c', WORK_BRANCH, BASE_COMMIT)


def plan(account, user_dir):
    return dict(account=account, codex_version=CODEX_VERSION,
                official_installer=INSTALLER_URL,
                codex_binary=str(user_dir / '.local/bin/codex'),
                workspace=str(user_dir / 'inventure-codex'),
                source_commit=BASE_COMMIT, source_branch=BASE_BRANCH,
                work_branch=WORK_BRANCH, sudoers_file=SUDO_FILE,
                sudoers_rule=sudo_rule(account).strip(),
                launcher=str(user_dir / '.local/bin/inventure-codex'),
                context=str(user_dir / '.local/share/inventure-codex/HOST_CONTEXT_20261211.md'),
                printer_configuration_modified=False,
                printer_service_restarted=False, firmware_flashed=False,
                authentication='Interactive device login by the operator after setup')


def apply(account, user_dir):
    if account != 'klipper':
        raise ValueError('This Inventure setup is intended for account klipper; run it in that SSH session')
    if shutil.which('sudo') is None or shutil.which('apt-get') is None:
        raise ValueError('Existing sudo access and Debian/Armbian apt-get are required')
    if Path(os.environ.get('HOME', '')).resolve() != user_dir.resolve():
        raise ValueError('HOME does not match the klipper account; use a normal SSH login as klipper')
    workspace = user_dir / 'inventure-codex'
    state = user_dir / '.local/share/inventure-codex'
    launcher = user_dir / '.local/bin/inventure-codex'
    context = state / 'HOST_CONTEXT_20261211.md'
    # Check collisions before installing packages or changing administrative rights.
    for path, template in ((launcher, HERE / 'inventure-codex'),
                           (context, HERE / 'HOST_CONTEXT_20261211.md')):
        template_data = template.read_bytes()
        if path.is_symlink() or (path.exists() and
                                (not path.is_file() or path.read_bytes() != template_data)):
            raise ValueError('Existing setup file differs; preserved: ' + str(path))
    if workspace.exists():
        ensure_checkout(workspace)
    run('sudo', '-v')
    run('sudo', 'apt-get', 'update')
    run('sudo', 'apt-get', 'install', '-y', '--no-install-recommends',
        'ca-certificates', 'curl', 'git', 'gh', 'tmux', 'ripgrep')
    state.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='inventure-codex-') as name:
        temporary = Path(name)
        script = temporary / 'openai-install.sh'
        run('curl', '--fail', '--location', '--show-error', '--silent', '--retry', '3',
            '--connect-timeout', '20', '--max-time', '180', '--output', script, INSTALLER_URL)
        installer_hash = hashlib.sha256(script.read_bytes()).hexdigest()
        environment = dict(os.environ, CODEX_RELEASE=CODEX_VERSION,
                           CODEX_NON_INTERACTIVE='true',
                           CODEX_INSTALL_DIR=str(user_dir / '.local/bin'))
        # The official standalone installer includes the CLI, code-mode host and
        # supporting resources, and verifies the selected release asset digest.
        run('sh', script, env=environment)
        version = output(user_dir / '.local/bin/codex', '--version')
        if not re.search(r'(?<![0-9.])' + re.escape(CODEX_VERSION) + r'(?![0-9.])', version):
            raise ValueError('Unexpected Codex version: ' + version)
        ensure_checkout(workspace)
        owned_file(context, (HERE / 'HOST_CONTEXT_20261211.md').read_bytes())
        owned_file(launcher, (HERE / 'inventure-codex').read_bytes(), 0o755)
        # Full sudo is granted only after CLI, checkout and local files exist.
        install_sudo(account, temporary)
        receipt = plan(account, user_dir)
        receipt.update(status='SETUP_COMPLETE_LOGIN_REQUIRED', installed_cli_version=version,
                       installer_sha256=installer_hash,
                       worktree_head=output('git', '-C', workspace, 'rev-parse', 'HEAD'))
        receipt_path = state / 'setup-receipt.json'
        if receipt_path.is_symlink():
            raise ValueError('Setup receipt must not be a symlink')
        receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
        os.chmod(receipt_path, 0o600)
    print('\nCodex installed. Complete these logins as klipper:')
    print(str(user_dir / '.local/bin/codex') + ' login --device-auth')
    print('gh auth login --hostname github.com --git-protocol https --web --scopes workflow')
    print('gh auth setup-git --hostname github.com')
    print(str(launcher) + ' --check')
    print('\nStart: ' + str(launcher))
    print('Resume: ' + str(launcher) + ' --resume')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Install tools and grant full passwordless sudo')
    args = parser.parse_args(argv)
    account = pwd.getpwuid(os.getuid()).pw_name
    user_dir = Path(pwd.getpwuid(os.getuid()).pw_dir)
    validate_platform(platform.system(), platform.machine(), 64 if sys.maxsize > 2**32 else 32)
    if args.apply:
        apply(account, user_dir)
    else:
        print(json.dumps(plan(account, user_dir), indent=2, ensure_ascii=False))
        print('\nPlan only. Use --apply to install.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print('Codex setup stopped: ' + str(exc), file=sys.stderr)
        sys.exit(1)
