# SPDX-License-Identifier: GPL-3.0-or-later
"""Install the versioned Inventure Fluidd build into the active nginx site."""
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen
from zipfile import ZipFile

_release = json.loads((Path(__file__).resolve().parent/'orange_pi/RELEASE.json').read_text())
TAG = _release['fluidd_dashboard']['web_build_tag']
ASSET = _release['fluidd_dashboard']['web_package']
R30_TOOL_TAG = 'inventure-r30-tool-material'
R30_TOOL_ASSET = 'INVENTURE_FLUIDD_WEB_R30_TOOL.zip'
R30_TOOL_REF = 'refs/heads/artifacts/inventure-r30-tool-fluidd'
R30_TOOL_COMMIT = '0f64cad75121b48d080b6142bd42d7198a744e45'
R30_PAUSE_ASSET = 'INVENTURE_FLUIDD_WEB_R30_PAUSE.zip'
R30_PAUSE_COMMIT = 'b51d914967c2a99318ac7037c808dabef8092094'
R30_MESH_ASSET = 'INVENTURE_FLUIDD_WEB_R30_MESH.zip'
R30_MESH_COMMIT = '459a01c8896f04eb095e58823118b7ab9ac3f780'
R30_TUNE_ASSET = 'INVENTURE_FLUIDD_WEB_R30_TUNE.zip'
R30_TUNE_COMMIT = '563fa51fd6f268d73a4abebc3148ce8fafe9c489'
R30_OFFSETS_ASSET = 'INVENTURE_FLUIDD_WEB_R30_OFFSETS.zip'
R30_OFFSETS_COMMIT = '0f89cd9cbd7f7f8233255856b6b9fa92849d3915'
R30_TUNE_LAYOUT_ASSET = 'INVENTURE_FLUIDD_WEB_R30_TUNE_LAYOUT.zip'
R30_TUNE_LAYOUT_COMMIT = 'eb57073f87a0fddc067b1ac741ad16c4e8c5e9d8'
R30_FIVE_POINT_ASSET = 'INVENTURE_FLUIDD_WEB_R30_FIVE_POINT.zip'
R30_FIVE_POINT_COMMIT = '6c02e5a7bb330f14e14d193420e5de81818edf93'
R30_HOT_CALIBRATION_ASSET = 'INVENTURE_FLUIDD_WEB_R30_HOT_CALIBRATION.zip'
R30_HOT_CALIBRATION_COMMIT = 'e393212d10320249d6c9e9212848bb8ebd1e2f57'
R30_RFID_ASSET = 'INVENTURE_FLUIDD_WEB_R30_RFID.zip'
R30_RFID_COMMIT = '4405d506e673a7f03e70f697697be1b9ef24c923'
R30_FILAMENT_STATE_ASSET = 'INVENTURE_FLUIDD_WEB_R30_FILAMENT_STATE.zip'
R30_FILAMENT_STATE_COMMIT = 'c57e48cd060784b8c17c487a5239e35c6821cd8e'
R30_NOZZLE_SELECT_ASSET = 'INVENTURE_FLUIDD_WEB_R30_NOZZLE_SELECT.zip'
R30_NOZZLE_SELECT_COMMIT = 'b01e91c97a1f2af5043c78b32458493234b89ec4'
R30_STABLE_RFID_ASSET = 'INVENTURE_FLUIDD_WEB_R30_STABLE_RFID.zip'
R30_STABLE_RFID_COMMIT = '51c96f459e1fcc0e41246447374b22b6e7f56ef5'
R30_LOADED_LABEL_ASSET = 'INVENTURE_FLUIDD_WEB_R30_LOADED_LABEL.zip'
R30_LOADED_LABEL_COMMIT = '7bb1f52a46d330b1b7747a778fc8e6a8435ffd0b'
R30_STOCK_ASSET = 'INVENTURE_FLUIDD_WEB_R30_STOCK.zip'
R30_STOCK_COMMIT = '51fc7ce447d5dea62eff9c02d2572b6867d17cf9'
RELEASE = ('https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper/releases/download/'
           + _release['nozzle_pad_calibration']['release_tag'] + '/')
MARKER = '.inventure-fluidd-build'


def is_fluidd(path):
    try:
        page = (path/'index.html').read_bytes()[:32768]
        return bool(re.search(br'<title>\s*fluidd\s*</title>', page, re.I)
                    and b'assets/' in page and path.parent != path)
    except OSError:
        return False


def web_root(override=None):
    if override is not None:
        root = Path(override).expanduser().resolve(strict=True)
        if not is_fluidd(root):
            raise ValueError('No Fluidd application at '+str(root))
        return root
    # nginx -T expands sites-enabled includes; do not select a second site by port alone.
    command = ['nginx', '-T'] if os.geteuid() == 0 else ['sudo', 'nginx', '-T']
    config = subprocess.run(command, check=True, capture_output=True, text=True).stdout
    tokens = shlex.shlex(config, posix=True, punctuation_chars='{};')
    tokens.whitespace_split = True
    words, paths = [], set()
    for token in tokens:
        # shlex returns an empty string for a quoted empty nginx argument.
        if token.startswith(('{', '}', ';')):
            if len(words) == 2 and words[0] == 'root' and '$' not in words[1]:
                path = Path(words[1])
                if path.is_absolute() and is_fluidd(path):
                    paths.add(path.resolve())
            words = []
        else:
            words.append(token)
    if len(paths) != 1:
        raise ValueError('Found %d Fluidd nginx roots; specify the Inventure site with --fluidd-root PATH' % len(paths))
    return paths.pop()


def release_bundle(directory, local=None, *, tag=TAG, asset=ASSET):
    def read(name):
        if local is not None:
            return (local.parent/name).read_bytes()
        with urlopen(Request(RELEASE+name, headers={'User-Agent':'Inventure-Orange-Pi'}), timeout=90) as response:
            return response.read()
    listing = read('SHA256SUMS').decode('ascii')
    records = [line.split() for line in listing.splitlines()]
    expected = [sha for sha, name in records if name == asset]
    data = local.read_bytes() if local is not None else read(asset)
    if expected != [hashlib.sha256(data).hexdigest()]:
        raise ValueError('Fluidd release ZIP checksum does not match SHA256SUMS')
    archive = directory/asset
    archive.write_bytes(data)
    with ZipFile(archive) as bundle:
        names = bundle.namelist()
        if len(set(names)) != len(names) or bundle.read(MARKER).decode().strip() != tag:
            raise ValueError('Unexpected Inventure Fluidd package')
        if not {'index.html', 'sw.js', 'manifest.webmanifest'}.issubset(names):
            raise ValueError('Incomplete Inventure Fluidd package')
        for name in names:
            p = Path(name)
            if p.is_absolute() or '..' in p.parts or not p.parts:
                raise ValueError('Invalid Fluidd asset path')
        bundle.extractall(directory/'dist')
    return directory/'dist'


def r30_tool_from_origin(repository, directory):
    git = ['git', '-C', str(repository)]
    subprocess.run([*git, 'fetch', '--no-tags', '--no-write-fetch-head', 'origin', R30_TOOL_REF],
                   check=True)
    download = directory/'fluidd-github'
    download.mkdir()
    def unpack(commit, asset, prefix=''):
        for name in ('SHA256SUMS', asset):
            with (download/name).open('wb') as output:
                subprocess.run([*git, 'cat-file', 'blob', f'{commit}:{prefix}{name}'],
                               stdout=output, check=True)
        return release_bundle(directory, download/asset, tag=R30_TOOL_TAG, asset=asset)

    unpack(R30_TOOL_COMMIT, R30_TOOL_ASSET)
    unpack(R30_PAUSE_COMMIT, R30_PAUSE_ASSET, 'pause/')
    unpack(R30_MESH_COMMIT, R30_MESH_ASSET, 'mesh/')
    unpack(R30_TUNE_COMMIT, R30_TUNE_ASSET, 'tune/')
    unpack(R30_OFFSETS_COMMIT, R30_OFFSETS_ASSET, 'offsets/')
    unpack(R30_TUNE_LAYOUT_COMMIT, R30_TUNE_LAYOUT_ASSET, 'tune-layout/')
    unpack(R30_FIVE_POINT_COMMIT, R30_FIVE_POINT_ASSET, 'five-point/')
    unpack(R30_HOT_CALIBRATION_COMMIT, R30_HOT_CALIBRATION_ASSET, 'hot-calibration/')
    unpack(R30_RFID_COMMIT, R30_RFID_ASSET, 'rfid/')
    unpack(R30_FILAMENT_STATE_COMMIT, R30_FILAMENT_STATE_ASSET, 'filament-state/')
    unpack(R30_NOZZLE_SELECT_COMMIT, R30_NOZZLE_SELECT_ASSET, 'nozzle-select/')
    unpack(R30_STABLE_RFID_COMMIT, R30_STABLE_RFID_ASSET, 'stable-rfid/')
    unpack(R30_LOADED_LABEL_COMMIT, R30_LOADED_LABEL_ASSET, 'loaded-label/')
    return unpack(R30_STOCK_COMMIT, R30_STOCK_ASSET, 'stock/')


def same_build(source, root):
    # A Moonraker update or interrupted copy may leave a marker behind.
    return all((root/file.relative_to(source)).is_file()
               and (root/file.relative_to(source)).read_bytes() == file.read_bytes()
               for file in source.rglob('*') if file.is_file() and file.name != 'config.json')


def exchange(first, second):
    fn = ctypes.CDLL(None, use_errno=True).renameat2
    if fn(-100, os.fsencode(first), -100, os.fsencode(second), 2):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def deploy(source, root, tag=TAG):
    """Run against a dedicated Fluidd root, retaining custom files and a complete backup."""
    if not is_fluidd(root) or not is_fluidd(source) or (source/MARKER).read_text().strip() != tag:
        raise ValueError('Fluidd source or destination identity changed')
    descriptor = os.open(root.parent, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        if same_build(source, root):
            return None
        stage = Path(tempfile.mkdtemp(prefix='.inventure-fluidd-previous-', dir=root.parent))
        try:
            # Copy original site, including owner configuration and older hashed assets used by open tabs.
            subprocess.run(['cp', '-a', '--reflink=auto', '--', str(root)+'/.', str(stage)], check=True)
            for file in sorted(source.rglob('*')):
                if not file.is_file():
                    continue
                dest = stage/file.relative_to(source)
                if dest.name == 'config.json' and dest.exists():
                    continue
                if any(x.is_symlink() for x in (dest, *dest.parents) if x != stage and stage in x.parents):
                    raise ValueError('Web asset would overwrite a symlink: '+str(dest.relative_to(stage)))
                missing = []
                parent = dest.parent
                while parent != stage and not parent.exists():
                    missing.append(parent)
                    parent = parent.parent
                for parent in reversed(missing):
                    parent.mkdir()
                    parent.chmod(0o755)
                shutil.copyfile(file, dest)
                os.chmod(dest, 0o644)
            if not same_build(source, stage):
                raise ValueError('Staged Fluidd assets differ from the release')
            exchange(root, stage)
        except BaseException:
            shutil.rmtree(stage)
            raise
        return stage
    finally:
        os.close(descriptor)


def activate(source, root, tag=TAG):
    cmd = [sys.executable, str(Path(__file__).resolve()), 'deploy', str(source), str(root), tag]
    if os.geteuid() != 0:
        cmd = ['sudo', '--'] + cmd
    return json.loads(subprocess.check_output(cmd, text=True))['previous']


if __name__ == '__main__':
    if len(sys.argv) not in (4, 5) or sys.argv[1] != 'deploy':
        raise SystemExit('Use install-orange-pi.py --configure-fluidd')
    previous = deploy(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve(), *sys.argv[4:])
    print(json.dumps({'previous': str(previous) if previous else None}))
