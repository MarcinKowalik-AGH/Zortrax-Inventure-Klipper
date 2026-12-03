"""Repair the live Moonraker docs root and archive superseded R30 runtimes."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time


TRIAL_NAME = re.compile(r'model-[0-9]{8}T[0-9]{12}')
DOCS_WARNING = ' for (docs) is invalid.'


def install_docs(base, host):
    updates = {}
    guide = base.updater.plan_klipper_docs(host, updates)
    if guide is None:
        return False
    before, after = updates[guide]
    guide.parent.mkdir(exist_ok=True)
    if base.regular_bytes(guide) != before:
        raise ValueError('Klipper docs changed during preparation: '+str(guide))
    base.updater.atomic_config_write(guide, after, create=before is None)
    return True


def live_references(base, live):
    """Keep the active runtime, its rollback targets and configured path users."""
    host, config = live['host'], live['config']
    files = [base.DROPIN, host.parent/'base-service.conf', host.parent/'previous-service.conf']
    unit, original, previous = (base.regular_bytes(path) for path in files)
    marker = base.UNIT_MARKER.encode()
    if (not unit or not unit.startswith(marker) or os.fsencode(host/'klippy/klippy.py') not in unit
            or not any(saved and saved.startswith(marker) for saved in (original, previous))):
        raise ValueError('Cannot identify the managed R30 service and its rollback target')
    module = base.updater.klipper_config_module(host)
    for main in dict.fromkeys((config, config.with_name('printer.cfg'))):
        if main.is_file():
            _, paths = base.layout.active_klipper(module, main, {})
            files.extend(paths)
    moon_config = base.updater.running_moonraker_config(config)
    if moon_config is not None:
        files.extend(base.layout.moonraker_files(moon_config))
    return {path: base.regular_bytes(path) for path in dict.fromkeys(files)}


def unreferenced_trials(installations, argv, references):
    used = os.fsencode('\n'.join(map(str, argv)))+b'\n'+b'\n'.join(
        os.fsencode(path)+b'\n'+body for path, body in references.items() if body is not None)
    for entry in sorted(installations.iterdir()):
        if not TRIAL_NAME.fullmatch(entry.name) or entry.is_symlink() or not entry.is_dir():
            continue
        if os.fsencode(entry.name) not in used and any(
                (entry/name).is_file() for name in ('base-service.conf', 'previous-service.conf')):
            yield entry


def obsolete_runtimes(base, installations, host, argv, references):
    paths = []
    for entry in unreferenced_trials(installations, argv, references):
        runtime = entry/'model-runtime'
        if (runtime == host or runtime.is_symlink() or not runtime.is_dir()
                or not (runtime/'klippy/klippy.py').is_file()):
            continue
        manifest = runtime/base.bootstrap.MANIFEST_NAME
        if manifest.is_symlink() or not manifest.is_file():
            continue
        try:
            receipt = json.loads(manifest.read_bytes())
        except ValueError:
            continue
        if (isinstance(receipt, dict)
                and receipt.get('baseline_archive_sha256') == base.bootstrap.BASELINE_SHA256):
            paths.append(runtime)
    return paths


def obsolete_archives(base, installations, live, references):
    paths = {}
    member = 'model-runtime/'+base.bootstrap.MANIFEST_NAME
    for entry in unreferenced_trials(installations, live['argv'], references):
        runtime = entry/'model-runtime'
        archive = entry/'model-runtime.tar.gz'
        if (entry == live['host'].parent or runtime.exists() or runtime.is_symlink()
                or archive.is_symlink() or not archive.is_file()):
            continue
        identity = archive.stat()
        try:
            with tarfile.open(archive, 'r:gz') as package:
                record = package.getmember(member)
                if not record.isfile() or record.size > 1024 * 1024:
                    continue
                with package.extractfile(record) as stream:
                    receipt = json.load(stream)
        except (tarfile.TarError, OSError, EOFError, KeyError, ValueError):
            continue
        if isinstance(receipt, dict) and receipt.get('baseline_archive_sha256') == base.bootstrap.BASELINE_SHA256:
            paths[archive] = identity
    return paths


def archive_runtime(runtime, check_live):
    """Publish a verified archive before removing a generated runtime tree."""
    original = {runtime.name}
    if runtime.is_mount():
        raise ValueError('Runtime is a mount point: '+str(runtime))
    for path in runtime.rglob('*'):
        if not path.is_symlink() and path.is_dir() and path.is_mount():
            raise ValueError('Mount point inside the runtime: '+str(path))
        original.add(path.relative_to(runtime.parent).as_posix())
    archive = runtime.with_name(runtime.name+'.tar.gz')
    tar = ['tar', '-C', str(runtime.parent)]
    with tempfile.TemporaryDirectory(prefix='.archive-', dir=runtime.parent) as temp:
        staged = Path(temp)/archive.name
        existing = archive.exists() or archive.is_symlink()
        if existing:
            if archive.is_symlink() or not archive.is_file():
                raise ValueError('Expected a regular runtime archive: '+str(archive))
            staged = archive
        else:
            subprocess.run(tar+['-czf', str(staged), '--', runtime.name], check=True)
        with tarfile.open(staged, 'r:gz') as package:
            archived = {entry.name for entry in package}
        if archived != original:
            raise ValueError('Runtime archive and original contain different paths: '+str(runtime))
        subprocess.run(tar+['-dzf', str(staged)], check=True)
        check_live()
        current = {path.relative_to(runtime.parent).as_posix() for path in runtime.rglob('*')}
        if current != original - {runtime.name}:
            raise ValueError('The obsolete runtime changed during archiving: '+str(runtime))
        with staged.open('rb') as handle:
            os.fsync(handle.fileno())
        if not existing:
            os.link(staged, archive)
        fd = os.open(runtime.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        shutil.rmtree(runtime)
    return archive


def docs_registered(base, host, info):
    docs = host/'docs'
    if not docs.is_dir() or any(DOCS_WARNING in warning for warning in info.get('warnings', ())):
        return False
    return any(root['name'] == 'docs' and Path(root['path']).resolve() == docs.resolve()
               and root['permissions'] == 'r' for root in base.api('/server/files/roots'))


def refresh_moonraker(base, host):
    if base.api('/server/restart', {}) != 'ok':
        raise ValueError('Moonraker did not accept the restart')
    deadline = time.monotonic()+30.
    while time.monotonic() < deadline:
        try:
            info = base.api('/server/info')
            if info.get('klippy_state') == 'ready' and docs_registered(base, host, info):
                return info
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(.5)
    raise ValueError('Moonraker did not report Ready with the docs root after restart')


def clean_installation(base, apply, *, purge_archives=False):
    live = base.discover()
    host = live['host']
    installations = Path.home()/'inventure-installations'
    if (host.parent.parent != installations or host.name != 'model-runtime'
            or not TRIAL_NAME.fullmatch(host.parent.name)
            or live['config'].name != 'inventure_model_trial.cfg'):
        raise ValueError('Expected an active installed R30 model runtime')
    references = live_references(base, live)

    def check_live():
        current = base.discover()
        if (any(current[key] != live[key] for key in ('pid', 'argv', 'host', 'config'))
                or any(base.regular_bytes(path) != body for path, body in references.items())):
            raise ValueError('The active installation changed during cleanup')
        status = base.api('/printer/objects/query?print_stats=state&idle_timeout=state')['status']
        if (current['info'].get('state') != 'ready'
                or status['print_stats']['state'] in ('printing', 'paused')
                or status['idle_timeout']['state'] == 'Printing'):
            raise ValueError('Run cleanup with Klipper Ready and the printer idle')

    print('Active Klipper:', host, flush=True)
    if purge_archives:
        archives = obsolete_archives(base, installations, live, references)
        for path, identity in archives.items():
            print('Obsolete runtime archive (%d bytes):' % identity.st_size, path, flush=True)
        if not apply:
            print('Preview only. Add --apply to delete the listed runtime archives.')
            return
        check_live()
        for path, identity in archives.items():
            check_live()
            current = path.lstat()
            if (not os.path.samestat(current, identity)
                    or current.st_size != identity.st_size
                    or current.st_mtime_ns != identity.st_mtime_ns
                    or current.st_ctime_ns != identity.st_ctime_ns):
                raise ValueError('Runtime archive changed during cleanup: '+str(path))
            path.unlink()
        print('Deleted obsolete runtime archives: %d' % len(archives), flush=True)
        return

    obsolete = obsolete_runtimes(base, installations, host, live['argv'], references)
    info = base.api('/server/info')
    count = sum(DOCS_WARNING in warning for warning in info.get('warnings', ()))
    print('Moonraker docs warnings:', count, flush=True)
    for path in obsolete:
        print('Archive obsolete runtime:', path, flush=True)
    if not apply:
        print('Preview only. Add --apply to repair docs and archive the listed copies.')
        return
    check_live()
    if install_docs(base, host) or not docs_registered(base, host, info):
        check_live()
        info = refresh_moonraker(base, host)
    for path in obsolete:
        archive = archive_runtime(path, check_live)
        print('Archived:', archive, flush=True)
    check_live()
    print('PASS: Moonraker docs registered, docs warnings 0, Klipper process %d still Ready'
          % live['pid'], flush=True)
    print('Archived runtimes: %d. Other Moonraker warnings: %d'
          % (len(obsolete), len(info.get('warnings', ()))), flush=True)
