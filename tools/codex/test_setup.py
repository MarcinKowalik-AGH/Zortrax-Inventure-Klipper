#!/usr/bin/env python3
"""Installer regression tests. All writes stay in temporary directories.

Git cases use a real, local origin. Administrative commands are intercepted;
this suite never invokes sudo, installs packages, or contacts a printer.
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


SPEC = importlib.util.spec_from_file_location(
    'inventure_codex_setup', Path(__file__).with_name('setup.py'))
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


class TemporaryCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='test-inventure-codex-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)


class PreflightTests(TemporaryCase):
    def test_default_command_only_prints_plan(self):
        account = SimpleNamespace(pw_name='klipper', pw_dir=str(self.directory))
        text = io.StringIO()
        with mock.patch.object(setup.pwd, 'getpwuid', return_value=account), \
                mock.patch.object(setup.platform, 'system', return_value='Linux'), \
                mock.patch.object(setup.platform, 'machine', return_value='aarch64'), \
                mock.patch.object(setup, 'apply', side_effect=AssertionError('unexpected apply')), \
                mock.patch.object(setup.subprocess, 'run',
                                  side_effect=AssertionError('plan launched a command')), \
                contextlib.redirect_stdout(text):
            setup.main([])
        plan, _ = json.JSONDecoder().raw_decode(text.getvalue())
        self.assertEqual(plan['account'], 'klipper')
        self.assertEqual(plan['workspace'], str(self.directory / 'inventure-codex'))
        self.assertFalse(plan['printer_configuration_modified'])
        self.assertFalse(plan['printer_service_restarted'])
        self.assertFalse(plan['firmware_flashed'])
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertIn('Plan only', text.getvalue())

    def test_supported_64_bit_linux_platforms(self):
        for machine in ('aarch64', 'arm64', 'x86_64', 'amd64'):
            with self.subTest(machine=machine):
                setup.validate_platform('Linux', machine, 64)

    def test_unsupported_platforms_stop_before_installation(self):
        for system, machine, bits in (
                ('Linux', 'armv7l', 32), ('Linux', 'aarch64', 32),
                ('Linux', 'riscv64', 64), ('Darwin', 'arm64', 64),
                ('Windows', 'amd64', 64)):
            with self.subTest(system=system, machine=machine, bits=bits):
                with self.assertRaises(ValueError):
                    setup.validate_platform(system, machine, bits)

    def test_root_and_other_accounts_cannot_apply(self):
        with mock.patch.object(setup.subprocess, 'run',
                               side_effect=AssertionError('unexpected external command')):
            for account in ('root', 'another_user'):
                with self.subTest(account=account), self.assertRaises(ValueError):
                    setup.apply(account, self.directory)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_sudo_rule_cannot_inject_another_directive(self):
        for account in ('root', '', 'klipper\nALL ALL=(ALL) ALL', 'klipper other',
                        '-klipper', 'klipper:root', 'klipper\x00'):
            with self.subTest(account=account), self.assertRaises(ValueError):
                setup.sudo_rule(account)
        self.assertEqual(setup.sudo_rule('klipper').splitlines()[-1],
                         'klipper ALL=(ALL:ALL) NOPASSWD: ALL')


class LocalFileTests(TemporaryCase):
    def test_new_context_is_private_and_byte_exact(self):
        path = self.directory / 'state' / 'context.md'
        data = 'Zortrax Inventure — konfiguracja\n'.encode()
        setup.owned_file(path, data)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_identical_launcher_regains_executable_mode(self):
        path = self.directory / 'launcher'
        data = b'#!/bin/sh\nexit 0\n'
        path.write_bytes(data)
        path.chmod(0o600)
        setup.owned_file(path, data, 0o755)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)

    def test_existing_user_edit_and_its_permissions_are_preserved(self):
        path = self.directory / 'launcher'
        path.write_bytes(b'local customisation\n')
        path.chmod(0o700)
        with self.assertRaises(ValueError):
            setup.owned_file(path, b'replacement\n', 0o755)
        self.assertEqual(path.read_bytes(), b'local customisation\n')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)

    def test_existing_directory_is_preserved(self):
        path = self.directory / 'context'
        path.mkdir()
        (path / 'operator.txt').write_text('keep')
        with self.assertRaises(ValueError):
            setup.owned_file(path, b'replacement')
        self.assertEqual((path / 'operator.txt').read_text(), 'keep')

    def test_symlinks_are_refused_even_when_target_is_missing_or_identical(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                target = self.directory / ('target-' + str(existing))
                link = self.directory / ('link-' + str(existing))
                if existing:
                    target.write_bytes(b'unchanged')
                    target.chmod(0o600)
                link.symlink_to(target)
                with self.assertRaises(ValueError):
                    setup.owned_file(link, b'unchanged', 0o755)
                self.assertTrue(link.is_symlink())
                self.assertEqual(target.exists(), existing)
                if existing:
                    self.assertEqual(target.read_bytes(), b'unchanged')
                    self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)


@unittest.skipUnless(shutil.which('git'), 'real Git is required for checkout tests')
class CheckoutTests(TemporaryCase):
    def git(self, repository, *arguments):
        result = subprocess.run(
            ['git', '-c', 'core.hooksPath=/dev/null', '-c', 'commit.gpgsign=false',
             '-C', str(repository), *map(str, arguments)],
            check=True, text=True, capture_output=True)
        return result.stdout.strip()

    def setUp(self):
        super().setUp()
        self.origin = self.directory / 'origin.git'
        self.seed = self.directory / 'seed'
        self.seed.mkdir()
        self.git(self.seed, '-c', 'init.templateDir=', 'init', '-q')
        self.git(self.seed, 'config', 'user.name', 'Installer test')
        self.git(self.seed, 'config', 'user.email', 'installer-test@example.invalid')
        self.git(self.seed, 'config', 'core.autocrlf', 'false')
        self.git(self.seed, 'checkout', '-b', 'fixture-release')
        (self.seed / 'printer.cfg').write_text('tested base configuration\n')
        (self.seed / 'AGENTS.md').write_text('Preserve operator configuration.\n')
        self.git(self.seed, 'add', 'printer.cfg', 'AGENTS.md')
        self.git(self.seed, 'commit', '-qm', 'Accepted base')
        self.base = self.git(self.seed, 'rev-parse', 'HEAD')
        (self.seed / 'printer.cfg').write_text('later configuration\n')
        self.git(self.seed, 'commit', '-qam', 'Later release branch commit')
        self.tip = self.git(self.seed, 'rev-parse', 'HEAD')
        self.git(self.seed, 'checkout', '-b', 'other-project-history', self.base)
        (self.seed / 'other.txt').write_text('separate branch history\n')
        self.git(self.seed, 'add', 'other.txt')
        self.git(self.seed, 'commit', '-qm', 'Other history')
        self.other = self.git(self.seed, 'rev-parse', 'HEAD')
        self.git(self.seed, '-c', 'init.templateDir=', 'init', '-q', '--bare', self.origin)
        self.git(self.seed, 'remote', 'add', 'origin', self.origin)
        self.git(self.seed, 'push', '-q', 'origin', 'fixture-release', 'other-project-history')
        self.workspace = self.directory / 'inventure-codex'
        patcher = mock.patch.multiple(setup, ORIGIN=str(self.origin),
                                      BASE_BRANCH='fixture-release', BASE_COMMIT=self.base)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_new_checkout_uses_pinned_base_and_retains_other_branch_history(self):
        setup.ensure_checkout(self.workspace)
        self.assertEqual(self.git(self.workspace, 'rev-parse', 'HEAD'), self.base)
        self.assertNotEqual(self.base, self.tip)
        self.assertEqual(self.git(self.workspace, 'branch', '--show-current'), setup.WORK_BRANCH)
        self.assertEqual((self.workspace / 'printer.cfg').read_text(),
                         'tested base configuration\n')
        self.assertEqual(self.git(self.workspace, 'rev-parse',
                                  'refs/remotes/origin/other-project-history'), self.other)
        self.assertEqual(self.git(self.workspace, 'rev-parse', '--is-shallow-repository'), 'false')

    def test_existing_dirty_branch_index_and_untracked_files_survive_rerun(self):
        setup.ensure_checkout(self.workspace)
        self.git(self.workspace, 'checkout', '-b', 'operators-work')
        (self.workspace / 'printer.cfg').write_bytes(b'live operator calibration\n')
        (self.workspace / 'staged.txt').write_bytes(b'uncommitted staged fix\n')
        self.git(self.workspace, 'add', 'staged.txt')
        (self.workspace / 'notes.txt').write_bytes(b'untracked diagnostic notes\n')
        before = self.git(self.workspace, 'status', '--porcelain=v1', '-z')
        index_before = (self.workspace / '.git/index').read_bytes()
        self.origin.rename(self.directory / 'offline-origin.git')
        setup.ensure_checkout(self.workspace)
        self.assertEqual(self.git(self.workspace, 'status', '--porcelain=v1', '-z'), before)
        self.assertEqual((self.workspace / '.git/index').read_bytes(), index_before)
        self.assertEqual(self.git(self.workspace, 'branch', '--show-current'), 'operators-work')
        self.assertEqual(self.git(self.workspace, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual((self.workspace / 'printer.cfg').read_bytes(), b'live operator calibration\n')
        self.assertEqual((self.workspace / 'notes.txt').read_bytes(), b'untracked diagnostic notes\n')

    def test_checkout_with_another_origin_is_preserved(self):
        setup.ensure_checkout(self.workspace)
        self.git(self.workspace, 'remote', 'set-url', 'origin', str(self.directory / 'other.git'))
        (self.workspace / 'printer.cfg').write_text('operator changes\n')
        before = self.git(self.workspace, 'status', '--porcelain=v1')
        with self.assertRaises(ValueError):
            setup.ensure_checkout(self.workspace)
        self.assertEqual((self.workspace / 'printer.cfg').read_text(), 'operator changes\n')
        self.assertEqual(self.git(self.workspace, 'status', '--porcelain=v1'), before)

    def test_subdirectory_of_existing_repository_is_not_adopted(self):
        setup.ensure_checkout(self.workspace)
        nested = self.workspace / 'operator-directory'
        nested.mkdir()
        (nested / 'preserve.txt').write_text('keep')
        with self.assertRaises(ValueError):
            setup.ensure_checkout(nested)
        self.assertEqual((nested / 'preserve.txt').read_text(), 'keep')
        self.assertFalse((nested / '.git').exists())

    def test_interrupted_no_checkout_clone_is_preserved_and_rejected(self):
        self.git(self.directory, 'clone', '--no-checkout', '--branch',
                 'fixture-release', self.origin, self.workspace)
        before = self.git(self.workspace, 'status', '--porcelain=v1')
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            setup.ensure_checkout(self.workspace)
        self.assertEqual(self.git(self.workspace, 'rev-parse', 'HEAD'), self.tip)
        self.assertEqual(self.git(self.workspace, 'status', '--porcelain=v1'), before)
        self.assertFalse((self.workspace / 'AGENTS.md').exists())

    def test_shallow_checkout_is_rejected_without_fetching_or_resetting(self):
        origin_uri = self.origin.as_uri()
        self.git(self.directory, 'clone', '--depth', '1', '--branch',
                 'fixture-release', origin_uri, self.workspace)
        (self.workspace / 'printer.cfg').write_text('operator local changes\n')
        before = self.git(self.workspace, 'status', '--porcelain=v1')
        with mock.patch.object(setup, 'ORIGIN', origin_uri):
            with self.assertRaisesRegex(ValueError, 'shallow'):
                setup.ensure_checkout(self.workspace)
        self.assertEqual(self.git(self.workspace, 'rev-parse', '--is-shallow-repository'), 'true')
        self.assertEqual(self.git(self.workspace, 'rev-parse', 'HEAD'), self.tip)
        self.assertEqual(self.git(self.workspace, 'status', '--porcelain=v1'), before)
        self.assertEqual((self.workspace / 'printer.cfg').read_text(), 'operator local changes\n')

    def test_checkout_missing_required_base_commit_is_preserved(self):
        setup.ensure_checkout(self.workspace)
        (self.workspace / 'printer.cfg').write_text('local calibration\n')
        with mock.patch.object(setup, 'BASE_COMMIT', '0' * 40):
            with self.assertRaises(subprocess.CalledProcessError):
                setup.ensure_checkout(self.workspace)
        self.assertEqual(self.git(self.workspace, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual((self.workspace / 'printer.cfg').read_text(), 'local calibration\n')

    def test_symlink_checkout_is_not_followed(self):
        link = self.directory / 'linked-checkout'
        link.symlink_to(self.seed, target_is_directory=True)
        with self.assertRaises(ValueError):
            setup.ensure_checkout(link)
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.git(self.seed, 'rev-parse', 'HEAD'), self.other)


class SudoMachine:
    """Small filesystem/exit-status fake; unknown subprocesses always fail."""
    def __init__(self, previous=None, failure=None, symlink=False):
        self.files = {} if previous is None else {setup.SUDO_FILE: previous}
        self.calls = []
        self.failure = failure
        self.symlink = symlink
        self.validations = 0
        self.candidate_mode = None

    def __call__(self, arguments, **options):
        args = tuple(map(str, arguments))
        self.calls.append(args)
        status, stdout = 0, ''
        if args == ('sudo', 'visudo', '-c'):
            self.validations += 1
            phase = 'initial_validation' if self.validations == 1 else 'post_validation'
            status = int(self.failure == phase)
        elif args[:3] == ('sudo', 'visudo', '-cf'):
            candidate = Path(args[3])
            self.candidate_mode = stat.S_IMODE(candidate.stat().st_mode)
            if candidate.read_text() != setup.sudo_rule('klipper'):
                raise AssertionError('candidate contains an unexpected grant')
            status = int(self.failure == 'candidate_validation')
        elif args[:2] == ('sudo', 'test'):
            if self.failure == 'test_access':
                status = 2
            elif args[2:] == ('-L', setup.SUDO_FILE):
                status = 0 if self.symlink else 1
            elif args[2:] == ('-e', setup.SUDO_FILE):
                status = 0 if setup.SUDO_FILE in self.files else 1
            else:
                raise AssertionError('unexpected sudo test: ' + repr(args))
        elif args == ('sudo', 'cat', setup.SUDO_FILE):
            stdout = self.files[setup.SUDO_FILE]
        elif args[:8] == ('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0440'):
            self.files[args[9]] = Path(args[8]).read_text()
        elif args[:4] == ('sudo', 'mv', '-f', '--'):
            self.files[args[5]] = self.files.pop(args[4])
        elif args == ('sudo', 'rm', '-f', '--', setup.SUDO_FILE):
            self.files.pop(setup.SUDO_FILE, None)
        elif args == ('sudo', '-n', '-k', 'true'):
            status = int(self.failure == 'rights_probe')
        else:
            raise AssertionError('unexpected external command: ' + repr(args))
        result = subprocess.CompletedProcess(args, status, stdout, '')
        if status and options.get('check'):
            raise subprocess.CalledProcessError(status, args, output=stdout, stderr='simulated failure')
        return result

    @property
    def writes(self):
        return [call for call in self.calls if call[1] in ('install', 'mv', 'rm')]


class SudoInstallationTests(TemporaryCase):
    def install(self, machine):
        with mock.patch.object(setup.subprocess, 'run', side_effect=machine):
            setup.install_sudo('klipper', self.directory)

    def test_new_rule_is_validated_before_install_and_passwordless_probe(self):
        machine = SudoMachine()
        self.install(machine)
        self.assertEqual(machine.files, {setup.SUDO_FILE: setup.sudo_rule('klipper')})
        self.assertEqual(machine.candidate_mode, 0o600)
        first_write = machine.calls.index(machine.writes[0])
        self.assertEqual(machine.calls[0], ('sudo', 'visudo', '-c'))
        self.assertEqual(machine.calls[1][:3], ('sudo', 'visudo', '-cf'))
        self.assertGreater(first_write, 1)
        self.assertEqual(machine.calls[-2:],
                         [('sudo', 'visudo', '-c'), ('sudo', '-n', '-k', 'true')])

    def test_invalid_existing_config_or_candidate_does_not_change_permissions(self):
        for failure in ('initial_validation', 'candidate_validation'):
            with self.subTest(failure=failure):
                previous = setup.SUDO_MARKER + 'klipper ALL=(root) /bin/true\n'
                machine = SudoMachine(previous=previous, failure=failure)
                with self.assertRaises(subprocess.CalledProcessError):
                    self.install(machine)
                self.assertEqual(machine.files, {setup.SUDO_FILE: previous})
                self.assertEqual(machine.writes, [])

    def test_unmanaged_file_is_never_replaced(self):
        previous = '# Administrator configuration\nklipper ALL=(ALL) ALL\n'
        machine = SudoMachine(previous=previous)
        with self.assertRaises(ValueError):
            self.install(machine)
        self.assertEqual(machine.files, {setup.SUDO_FILE: previous})
        self.assertEqual(machine.writes, [])

    def test_sudoers_symlink_is_never_followed(self):
        previous = setup.sudo_rule('klipper')
        machine = SudoMachine(previous=previous, symlink=True)
        with self.assertRaises(ValueError):
            self.install(machine)
        self.assertEqual(machine.files, {setup.SUDO_FILE: previous})
        self.assertEqual(machine.writes, [])
        self.assertNotIn(('sudo', 'cat', setup.SUDO_FILE), machine.calls)

    def test_failed_privileged_test_is_not_mistaken_for_missing_file(self):
        previous = '# Preserve administrator file\n'
        machine = SudoMachine(previous=previous, failure='test_access')
        with self.assertRaises(subprocess.CalledProcessError):
            self.install(machine)
        self.assertEqual(machine.files, {setup.SUDO_FILE: previous})
        self.assertEqual(machine.writes, [])

    def test_failed_validation_or_probe_removes_only_new_rule(self):
        for failure in ('post_validation', 'rights_probe'):
            with self.subTest(failure=failure):
                machine = SudoMachine(failure=failure)
                with self.assertRaises(subprocess.CalledProcessError):
                    self.install(machine)
                self.assertEqual(machine.files, {})
                self.assertEqual(machine.calls[-1], ('sudo', 'rm', '-f', '--', setup.SUDO_FILE))

    def test_failed_validation_or_probe_restores_previous_text_exactly(self):
        previous = setup.SUDO_MARKER + 'klipper ALL=(root) /bin/true\n\n'
        for failure in ('post_validation', 'rights_probe'):
            with self.subTest(failure=failure):
                machine = SudoMachine(previous=previous, failure=failure)
                with self.assertRaises(subprocess.CalledProcessError):
                    self.install(machine)
                self.assertEqual(machine.files, {setup.SUDO_FILE: previous})
                self.assertEqual(sum(call[1] == 'mv' for call in machine.calls), 2)

    def test_matching_rule_is_verified_without_rewriting(self):
        previous = setup.sudo_rule('klipper')
        machine = SudoMachine(previous=previous)
        self.install(machine)
        self.assertEqual(machine.files, {setup.SUDO_FILE: previous})
        self.assertEqual(machine.writes, [])
        self.assertEqual(machine.calls[-1], ('sudo', '-n', '-k', 'true'))


if __name__ == '__main__':
    unittest.main()
