#!/usr/bin/env python3
"""Read an Inventure SD card without mounting or changing its filesystems."""
from __future__ import annotations

import argparse
from collections import OrderedDict
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import posixpath
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'vendor'))
from dissect.extfs import ExtFS

MIB = 1024 * 1024
MAX_TOTAL = 384 * MIB
MAX_FILE = 96 * MIB
SKIP = {'.git', '.ssh', '__pycache__', 'node_modules', '.cache', '.venv',
        'venv', 'klippy-env', 'moonraker-env', 'gcodes', 'timelapse', '.pytest_cache'}
SECRET_NAMES = {'auth.json', 'hosts.yml', '.netrc', '.git-credentials', 'credentials.json'}


class ReadOnlyDisk(io.RawIOBase):
    """Sector-aligned pread; never opens a device with write access."""
    def __init__(self, path, size):
        self.fd = os.open(str(path), os.O_RDONLY)
        self.size, self.pos, self.cache = int(size), 0, OrderedDict()

    def readable(self): return True
    def seekable(self): return True
    def writable(self): return False
    def tell(self): return self.pos

    def seek(self, offset, whence=0):
        position = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset if whence == 2 else -1
        if position < 0: raise ValueError('Invalid disk seek')
        self.pos = position
        return position

    def read(self, size=-1):
        size = min(self.size - self.pos, self.size if size is None or size < 0 else size)
        result = bytearray()
        while size > 0:
            block, offset = divmod(self.pos, MIB)
            if block not in self.cache:
                start = block * MIB
                count = min(MIB, self.size - start)
                data = os.pread(self.fd, count, start)
                if len(data) != count: raise OSError('Incomplete read from SD at byte %d' % start)
                self.cache[block] = data
                if len(self.cache) > 24: self.cache.popitem(last=False)
            self.cache.move_to_end(block)
            data = self.cache[block]
            count = min(size, len(data) - offset)
            if count <= 0: raise OSError('Unexpected end of SD data')
            result.extend(data[offset:offset + count])
            self.pos += count
            size -= count
        return bytes(result)

    def readinto(self, buffer):
        data = self.read(len(buffer)); buffer[:len(data)] = data
        return len(data)

    def close(self):
        if not self.closed:
            os.close(self.fd)
        super().close()


def diskutil(*args):
    result = subprocess.run(['/usr/sbin/diskutil', *args], check=True, capture_output=True)
    return plistlib.loads(result.stdout)


def partitions(listing):
    """Only partitions of positively identified external physical disks."""
    found = []
    for disk in listing.get('AllDisksAndPartitions', []):
        device = disk.get('DeviceIdentifier', '')
        if not re.fullmatch(r'disk\d+', device): continue
        info = diskutil('info', '-plist', '/dev/' + device)
        if info.get('Internal') is not False or info.get('WholeDisk') is not True: continue
        for part in disk.get('Partitions', []):
            name = part.get('DeviceIdentifier', '')
            if not re.fullmatch(re.escape(device) + r's\d+', name): continue
            details = diskutil('info', '-plist', '/dev/' + name)
            size = part.get('Size') or details.get('DiskSize', details.get('TotalSize', 0))
            if int(size or 0) > 2048:
                found.append(dict(device=device, partition=name, size=int(size),
                    mounted=bool(details.get('Mounted')), mountpoint=details.get('MountPoint'),
                    partition_uuid=details.get('DiskUUID'), raw='/dev/r' + name))
    return found


def norm(path):
    if not isinstance(path, str) or not path.startswith('/') or '\x00' in path:
        raise ValueError('Invalid filesystem path')
    return posixpath.normpath(path)


class Card:
    def __init__(self, root, volumes, metadata):
        self.root, self.volumes, self.metadata = root, volumes, metadata
        self.mounts = []
        self.add_fstab_mounts()

    def route(self, path):
        for point, fs in self.mounts:
            if path == point or path.startswith(point + '/'):
                return fs, path[len(point):] or '/'
        return self.root, path

    def node(self, path, follow=True, depth=0):
        if depth > 30: raise ValueError('Symlink loop on SD')
        path = norm(path)
        parts = path.strip('/').split('/') if path != '/' else []
        if not parts: return self.root, '/', self.root.root
        for index in range(len(parts)):
            current = '/' + '/'.join(parts[:index + 1])
            fs, relative = self.route(current)
            node = fs.get(relative)
            if node.filetype == stat.S_IFLNK and (follow or index < len(parts) - 1):
                target = node.link
                resolved = target if target.startswith('/') else posixpath.join(posixpath.dirname(current), target)
                return self.node(posixpath.join(norm(resolved), *parts[index + 1:]), follow, depth + 1)
        return fs, relative, node

    def exists(self, path):
        try: return self.node(path)[2]
        except (FileNotFoundError, NotADirectoryError): return None

    def read(self, path, limit=8 * MIB):
        _, _, node = self.node(path)
        if node.filetype != stat.S_IFREG or node.size > limit: raise ValueError('Unexpected file or size: ' + path)
        with node.open() as stream: data = stream.read()
        if len(data) != node.size: raise OSError('Incomplete file: ' + path)
        return data

    def names(self, path):
        node = self.exists(path)
        if not node or node.filetype != stat.S_IFDIR: return []
        return sorted(x.filename for x in node.iterdir() if x.filename not in ('.', '..'))

    def add_fstab_mounts(self):
        try: body = self.read('/etc/fstab').decode('utf-8', 'replace')
        except FileNotFoundError: return
        mounts = []
        for line in body.splitlines():
            fields = line.split('#', 1)[0].split()
            if len(fields) < 3 or fields[1] == '/' or fields[2] not in ('ext4', 'ext3', 'ext2'): continue
            source, point = fields[:2]
            point = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), point)
            for fs in self.volumes:
                if source == 'UUID=' + str(fs.uuid) or source == 'LABEL=' + fs.volume_name:
                    mounts.append((norm(point).rstrip('/'), fs))
        self.mounts = sorted(mounts, key=lambda row: len(row[0]), reverse=True)

    def identity(self):
        if not self.exists('/etc/os-release'): return None
        if not self.exists('/home/klipper/printer_data/config'): return None
        try: hostname = self.read('/etc/hostname').decode().strip()
        except FileNotFoundError: hostname = ''
        return dict(hostname=hostname, filesystem_uuid=str(self.root.uuid),
                    volume_label=self.root.volume_name, device=self.metadata['device'],
                    partition=self.metadata['partition'])


def active_service(card):
    units = [p for p in ('/usr/lib/systemd/system/klipper.service',
             '/lib/systemd/system/klipper.service', '/etc/systemd/system/klipper.service') if card.exists(p)]
    if not units: return dict(unit_files=[], argv=[], runtime=None, config=None)
    # /etc takes precedence over the vendor unit; drop-ins are applied by name.
    primary = units[-1]
    dropins = {}
    for directory in ('/usr/lib/systemd/system/klipper.service.d',
                      '/lib/systemd/system/klipper.service.d', '/etc/systemd/system/klipper.service.d'):
        for name in card.names(directory):
            if name.endswith('.conf'): dropins[name] = directory + '/' + name
    unit_files = [primary] + [dropins[name] for name in sorted(dropins)]
    commands = []
    for path in unit_files:
        text = card.read(path).decode('utf-8', 'replace').replace('\\\n', ' ')
        section = None
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith(('#', ';')): continue
            if line.startswith('['): section = line
            if section == '[Service]' and line.startswith('ExecStart='):
                value = line.partition('=')[2].strip()
                if not value: commands = []
                else: commands.append(shlex.split(value))
    argv = commands[-1] if len(commands) == 1 else []
    runtime = config = None
    for index, value in enumerate(argv):
        if value.endswith('/klippy/klippy.py') and value.startswith('/'):
            runtime = posixpath.dirname(posixpath.dirname(value))
            if index + 1 < len(argv) and argv[index + 1].startswith('/'):
                config = argv[index + 1]
    return dict(unit_files=unit_files, argv=argv, runtime=runtime, config=config)


def forbidden(path):
    parts = path.split('/')
    return (any(p in SKIP for p in parts) or any(p in SECRET_NAMES for p in parts)
            or '/.config/gh/' in path or '/.local/share/keyrings/' in path)


class Export:
    def __init__(self, card, archive):
        self.card, self.archive = card, archive
        self.entries, self.visited, self.warnings = {}, set(), []
        self.total = 0

    def copy(self, path, required=False, history=False, ancestors=()):
        path = norm(path)
        if path in self.visited or forbidden(path): return
        self.visited.add(path)
        try:
            fs, physical, node = self.card.node(path, follow=False)
        except (FileNotFoundError, NotADirectoryError):
            if required: raise ValueError('Missing required card file: ' + path)
            return
        identity = (str(fs.uuid), node.inum)
        if identity in ancestors:
            self.warnings.append('Directory loop: ' + path); return
        if node.filetype == stat.S_IFDIR:
            for child in node.iterdir():
                name = child.filename
                if name in ('.', '..') or name in SKIP or '/' in name or '\x00' in name: continue
                if history and name in ('model-runtime', 'runtime', 'base-host'): continue
                self.copy(posixpath.join(path, name), required=required, history=history,
                          ancestors=ancestors + (identity,))
            return
        if node.filetype not in (stat.S_IFLNK, stat.S_IFREG): return
        if node.size > MAX_FILE:
            if required: raise ValueError('Required file exceeds export limit: ' + path)
            self.warnings.append('File exceeds size limit: ' + path); return
        if self.total + node.size > MAX_TOTAL or len(self.entries) >= 30000:
            if required:
                raise ValueError('Required export exceeds limits; original SD remains unchanged')
            self.warnings.append('Optional file exceeds total export limit: ' + path)
            return
        entry = dict(size=node.size, mode=node.inode.i_mode, uid=node.inode.i_uid,
                     gid=node.inode.i_gid, inode=node.inum, filesystem_uuid=str(fs.uuid),
                     physical_path=physical, mtime_ns=node.mtime_ns)
        name = 'files' + path
        if node.filetype == stat.S_IFLNK:
            target = node.link
            body = target.encode('utf-8', 'surrogateescape')
            info = zipfile.ZipInfo(name)
            info.create_system, info.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
            self.archive.writestr(info, body)
            entry.update(kind='symlink', target=target, sha256=hashlib.sha256(body).hexdigest())
            self.entries[path] = entry
            absolute = target if target.startswith('/') else posixpath.join(posixpath.dirname(path), target)
            self.copy(norm(absolute), required=required, history=history, ancestors=ancestors + (identity,))
        else:
            digest = hashlib.sha256(); count = 0
            with node.open() as source, self.archive.open(name, 'w') as destination:
                while True:
                    body = source.read(MIB)
                    if not body: break
                    count += len(body); digest.update(body); destination.write(body)
            if count != node.size: raise OSError('Incomplete SD file: ' + path)
            self.total += count
            entry.update(kind='file', sha256=digest.hexdigest())
            self.entries[path] = entry
        if len(self.entries) % 500 == 0:
            print('Odczytano %d plikow (%.1f MiB)' % (len(self.entries), self.total / MIB), flush=True)


def collect(card, output):
    os.umask(0o077)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder = Path(tempfile.mkdtemp(prefix='INVENTURE_W2_' + stamp + '_', dir=str(output)))
    archive_path = folder / 'INVENTURE_W2_ODCZYT_PRYWATNY.zip'
    summary = dict(schema=1, captured_utc=stamp, source_opened_read_only=True,
        filesystem_mounted_by_exporter=False, journal_replayed=False,
        identity=card.identity(), service=active_service(card),
        filesystem_state=int(card.root.sb.s_state), filesystem_incompat=int(card.root.sb.s_feature_incompat),
        source_ext4_volumes=[dict(uuid=str(fs.uuid), label=fs.volume_name) for fs in card.volumes],
        mounts=[dict(path=p, uuid=str(fs.uuid)) for p, fs in card.mounts])
    with zipfile.ZipFile(archive_path, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        export = Export(card, archive)
        export.copy('/home/klipper/printer_data/config', required=True)
        if summary['service']['config']:
            export.copy(summary['service']['config'], required=True)
        runtime = summary['service']['runtime']
        if runtime: export.copy(runtime, required=True)
        for path in ('/etc/os-release', '/etc/hostname', '/etc/armbian-release', '/etc/fstab',
            '/etc/overlayroot.conf', '/etc/overlayroot.local.conf', '/etc/default/overlayroot',
            '/boot/armbianEnv.txt', '/boot/orangepiEnv.txt', '/boot/extlinux/extlinux.conf',
            '/etc/systemd/system', '/etc/nginx', '/home/klipper/printer_data/database',
            '/home/klipper/.local/share/inventure-codex', '/home/klipper/.codex/history.jsonl'):
            export.copy(path)
        export.copy('/home/klipper/inventure-installations', history=True)
        for name in card.names('/home/klipper'):
            if name.startswith(('inventure-codex', 'inventure-r30', 'inventure-src')):
                export.copy('/home/klipper/' + name, history=True)
        for directory in ('/home/klipper/printer_data/logs', '/home/klipper/.codex/sessions'):
            matches = []
            def search(path, depth=0):
                if depth > 5: return
                for name in card.names(path):
                    current = posixpath.join(path, name)
                    node = card.exists(current)
                    if not node: continue
                    if node.filetype == stat.S_IFDIR: search(current, depth + 1)
                    elif node.filetype == stat.S_IFREG and (name.startswith('klippy') or name.endswith('.jsonl')):
                        matches.append((node.mtime_ns, current))
            search(directory)
            for _, path in sorted(matches, reverse=True)[:5]: export.copy(path)
        # Preserve persisted overlay data separately, without guessing a merged state.
        for path in ('/overlay', '/overlayroot', '/upper', '/rw/upper', '/media/root-rw/upper'):
            if card.exists(path): export.copy(path, history=True)
        summary.update(files=export.entries, warnings=export.warnings,
            file_count=len(export.entries), bytes=export.total,
            status='EXPORTED_FOR_REVIEW', public_github_upload_performed=False)
        archive.writestr('MANIFEST.json', json.dumps(summary, indent=2, ensure_ascii=True) + '\n')
        archive.writestr('README.txt', 'Oryginalny odczyt karty W2. Nie jest instalatorem.\n'
            'Zawiera prywatne dane hosta i baze Moonrakera; przed publikacja na GitHub wymaga przegladu.\n'
            'Karta otwarta O_RDONLY; bez mount, fsck, replay journal, zapisu ani wykonania kodu z karty.\n')
    with zipfile.ZipFile(archive_path) as check:
        if check.testzip() is not None: raise ValueError('Export ZIP verification failed')
    digest = hashlib.sha256()
    with archive_path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(MIB), b''): digest.update(chunk)
    (folder / 'SHA256SUMS.txt').write_text(digest.hexdigest() + '  ' + archive_path.name + '\n')
    if os.geteuid() == 0 and 'SUDO_UID' in os.environ:
        uid, gid = int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID'])
        for path in (folder, *folder.iterdir()): os.chown(path, uid, gid)
    return archive_path, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--image', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.out.is_dir(): parser.error('Output directory does not exist')
    handles = []
    try:
        if args.image:
            if not args.image.is_file() or str(args.image).startswith('/dev/'):
                raise ValueError('Test image must be a regular file')
            meta = dict(device='image', partition=args.image.name, size=args.image.stat().st_size)
            handle = ReadOnlyDisk(args.image, meta['size']); handles.append(handle)
            volumes = [(ExtFS(handle), meta)]
        else:
            if sys.platform != 'darwin': raise ValueError('Run START.command on the Mac holding the SD card')
            if os.geteuid() != 0: raise ValueError('SD access requires START.command with local sudo')
            volumes = []
            for meta in partitions(diskutil('list', '-plist', 'external', 'physical')):
                handle = ReadOnlyDisk(meta['raw'], meta['size'])
                try:
                    handle.seek(1080)
                    if handle.read(2) != b'\x53\xef': handle.close(); continue
                    fs = ExtFS(handle)
                except Exception:
                    handle.close(); raise
                handles.append(handle); volumes.append((fs, meta))
        matches = []
        for fs, meta in volumes:
            card = Card(fs, [f for f, m in volumes if m['device'] == meta['device']], meta)
            identity = card.identity()
            if identity:
                print('Karta Inventure: %s | %s | %s' % (meta['device'], meta['partition'], identity['hostname']), flush=True)
                matches.append(card)
        if not matches: raise ValueError('Nie znaleziono karty z /home/klipper/printer_data/config. Niczego nie zmieniono.')
        if len(matches) != 1: raise ValueError('Wykryto kilka kart Inventure. Pozostaw podlaczona tylko karte W2 i uruchom ponownie.')
        card = matches[0]
        if card.metadata.get('mounted'):
            raise ValueError('Partycja Linux jest zamontowana. Odmontuj ja w Narzedziu dyskowym i uruchom ponownie; nie formatuj.')
        print('Czytam konfiguracje i aktywny runtime W2; karta pozostaje tylko do odczytu...', flush=True)
        path, summary = collect(card, args.out)
        print('GOTOWE: ' + str(path), flush=True)
        print('Plikow: %d | runtime: %s' % (summary['file_count'], summary['service']['runtime']), flush=True)
        print('Dolacz ten ZIP do rozmowy, abym mogl odtworzyc ten stan na W3.', flush=True)
        return 0
    except Exception as exc:
        print('BLAD ODCZYTU: ' + str(exc), file=sys.stderr)
        return 1
    finally:
        for handle in handles: handle.close()


if __name__ == '__main__':
    raise SystemExit(main())
