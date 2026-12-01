#!/usr/bin/env python3
"""Build the Inventure panel against the pinned upstream Fluidd source."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import fluidd_web

UPSTREAM = 'b2edab5bc690f5265a5aa1e56ae3f67669053fd4'
WEB = ROOT/'fluidd/inventure-ui'


def package(checkout, archive, tag=fluidd_web.TAG, previous=None):
    dist = checkout/'dist'
    assert (dist/'sw.js').is_file() and b'assets/' in (dist/'index.html').read_bytes()
    content = b''.join(p.read_bytes() for p in (dist/'assets').glob('*.js'))
    assert all(key in content for key in (b'OLED INVENTURE', b'Extruder 0', b'Extruder 1', b'inventure_chamber chamber'))
    if tag == fluidd_web.R30_TOOL_TAG:
        assert b'INVENTURE_TOOL_MATERIAL' in content and b'Manual spool' in content
    files = {str(p.relative_to(dist)):p.read_bytes() for p in dist.rglob('*') if p.is_file()}
    files['.inventure-fluidd-build'] = (tag+'\n').encode()
    files['LICENSE-Fluidd.txt'] = (checkout/'LICENSE').read_bytes()
    if previous is not None:
        # Reuse unchanged assets from the pinned previous Fluidd installation.
        required = {'index.html', 'sw.js', 'manifest.webmanifest', '.inventure-fluidd-build'}
        files = {name: data for name, data in files.items() if name in required
                 or not (previous/name).is_file() or (previous/name).read_bytes() != data}
    archive.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive,'w') as bundle:
        for name in sorted(files):
            item = ZipInfo(name,(2026,11,21,0,0,0))
            item.external_attr = 0o100644 << 16
            bundle.writestr(item, files[name], compress_type=ZIP_DEFLATED, compresslevel=9)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('checkout', type=Path)
    p.add_argument('archive', type=Path)
    p.add_argument('--built', action='store_true')
    p.add_argument('--r30-tool', action='store_true')
    p.add_argument('--previous', type=Path, help='Build an overlay over the extracted previous Fluidd build')
    args = p.parse_args()
    checkout = args.checkout.resolve()
    if not args.built:
        subprocess.run(['git','clone','--quiet','--depth','1','--branch','v1.37.7',
                        'https://github.com/fluidd-core/fluidd.git',str(checkout)],check=True)
    actual = subprocess.check_output(['git','rev-parse','HEAD'],cwd=checkout,text=True).strip()
    if actual != UPSTREAM:
        raise SystemExit('Unexpected Fluidd source commit: '+actual)
    if not args.built:
        subprocess.run(['git','apply',str(WEB/'fluidd-1.37.7.patch')],cwd=checkout,check=True)
        shutil.copy2(WEB/'InventureOledPreview.vue', checkout/'src/components/widgets/thermals')
        shutil.copy2(WEB/'InventureFilamentControls.vue', checkout/'src/components/widgets/toolhead')
        for name in ('InventureTuneMap.vue', 'InventureTuneTemperatures.vue', 'InventureNozzleOffsets.vue'):
            shutil.copy2(WEB/name, checkout/'src/components/widgets/bedmesh')
        for name in ('InventureSegmentedSlider.vue', 'InventurePlatformStatus.vue'):
            shutil.copy2(WEB/name, checkout/'src/components/common')
        for source in sorted((WEB/'util').glob('*.ts')):
            shutil.copy2(source, checkout/'src/util'/source.name)
        specs = ['src/util/'+source.name for source in sorted((WEB/'util').glob('*.spec.ts'))]
        for task in (['install','--frozen-lockfile'], ['exec','vitest','run',*specs], ['run','type-check'], ['run','build']):
            subprocess.run(['corepack','pnpm@12.11.2',*task],cwd=checkout,check=True)
    package(checkout, args.archive, fluidd_web.R30_TOOL_TAG if args.r30_tool else fluidd_web.TAG, args.previous)
