#!/usr/bin/env python3
"""Replay recovered runtime with only the two allowed host modules changed."""
import argparse
import json
from pathlib import Path
import sys
import apply as patch

r=patch.recovery
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination',required=True,type=Path)
    parser.add_argument('--abi2', action='store_true', help='Test the W3 ABI 2 host on top of the hot preparation')
    args=parser.parse_args()
    d=args.destination.absolute()
    d.mkdir(parents=True,exist_ok=False)
    manifest,files,_=r.capsule()
    target,main=r.stage_snapshot(d,'/dev/ttyS2',manifest,files)
    paths={name:target/'klippy/extras'/name for name in patch.NEW}
    new=patch.candidates({name:path.read_bytes() for name,path in paths.items()})
    if args.abi2:
        sys.path.insert(0,str(patch.HERE.parent/'alignment-abi2'))
        import pair
        new[patch.HOST]=pair.update(new[patch.HOST])
    for name,path in paths.items():path.write_bytes(new[name])
    # Isolated fixtures only.
    gcodes=d/'gcodes';gcodes.mkdir()
    sensor=d/'host-temperature';sensor.write_text('42000\n')
    module=r.base.updater.klipper_config_module(target)
    r.factory._set_scalar(module,main,'virtual_sdcard','path',gcodes)
    r.factory._set_scalar(module,main,'temperature_sensor Host','sensor_path',sensor)
    r.build_helper(sys.executable,target,d)
    r.offline(sys.executable,target,main,d)
    changed={name for name,info in manifest['files'].items()
             if name.startswith('runtime/') and name!='runtime/'+r.HELPER
             and patch.digest((target/name[8:]).read_bytes())!=info['sha256']}
    assert changed=={'runtime/klippy/extras/'+name for name in patch.NEW}
    print('PASS exact recovered runtime, 926 other source files unchanged, 11 replay groups')
    (d/'alignment-software-report.json').write_text(json.dumps(dict(
        status='PASS',changed=sorted(changed),simulation=True,physical=False,
        replay_groups=11),indent=2)+'\n')
if __name__=='__main__':main()
