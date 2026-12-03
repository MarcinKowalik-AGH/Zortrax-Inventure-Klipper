"""Assemble the Inventure RC 1.0 assets from pinned GitHub inputs."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import fluidd_web

FIRMWARE_REF = 'refs/heads/artifacts/inventure-r30-nozzle-offsets'
FIRMWARE_COMMIT = '7335a55a39871057c6e16a2a9344939e8022d22e'
FLUIDD_COMMIT = 'e393212d10320249d6c9e9212848bb8ebd1e2f57'


def archive(source, destination):
    with ZipFile(destination, 'w') as bundle:
        for path in sorted(source.rglob('*')):
            if path.is_file():
                entry = ZipInfo(path.relative_to(source).as_posix(), (2026, 12, 3, 0, 0, 0))
                entry.external_attr = 0o100644 << 16
                bundle.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)


def package(destination):
    destination.mkdir(parents=True, exist_ok=False)
    git = ['git', '-C', str(ROOT)]
    subprocess.run([*git, 'fetch', '--no-tags', 'origin', FIRMWARE_REF], check=True)
    receipt = subprocess.check_output([*git, 'show', FIRMWARE_COMMIT + ':firmware/SHA256SUMS'], text=True)
    checksums = {name: digest for digest, name in (line.split() for line in receipt.splitlines())}
    for name in ('INVENTUR.IVB', 'klipper.dict', 'R30_XY_STEP_BUILD.json'):
        data = subprocess.check_output([*git, 'cat-file', 'blob', FIRMWARE_COMMIT + ':firmware/' + name])
        if name != 'R30_XY_STEP_BUILD.json' and sha256(data).hexdigest() != checksums[name]:
            raise ValueError('Firmware asset checksum mismatch: ' + name)
        (destination/name).write_bytes(data)

    if fluidd_web.R30_HOT_CALIBRATION_COMMIT != FLUIDD_COMMIT:
        raise ValueError('The RC Fluidd pin changed')
    with TemporaryDirectory(prefix='inventure-rc10-') as name:
        dist = fluidd_web.r30_tool_from_origin(ROOT, Path(name))
        archive(dist, destination/fluidd_web.R30_TOOL_ASSET)

    field = Path(__file__).resolve().parent/'field-config'
    mesh = json.loads((field/'inventure_pad_mesh.json').read_bytes())
    refs = mesh['profiles'][mesh['selected']]['references']
    for key, name in (('pad', 'inventure_nozzle_pad.json'), ('level', 'inventure_platform_level.json')):
        if sha256((field/name).read_bytes()).hexdigest() != refs[key]:
            raise ValueError('Field mesh references differ from the captured calibration')
    archive(field, destination/'INVENTURE_RC_1.0_FIELD_CONFIG.zip')
    (destination/'SHA256SUMS').write_text(''.join(
        f'{sha256(path.read_bytes()).hexdigest()}  {path.name}\n' for path in sorted(destination.iterdir())
    ), encoding='ascii')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    package(parser.parse_args().destination.resolve())
