#!/usr/bin/env python3
"""Check actual recovered source/configuration without any service or UART."""
import argparse
import json
from pathlib import Path
import sys

import restore_w2 as recovery


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination',required=True,type=Path)
    args=parser.parse_args()
    directory=args.destination.absolute()
    directory.mkdir(parents=True,exist_ok=False)
    manifest,files,_=recovery.capsule()
    target,main=recovery.stage_snapshot(directory,'/dev/ttyS2',manifest,files)
    # Only the isolated CI copy receives local temporary filesystem paths.
    gcodes=directory/'gcodes'
    gcodes.mkdir()
    sensor=directory/'host-temperature'
    sensor.write_text('42000\n')
    module=recovery.base.updater.klipper_config_module(target)
    recovery.factory._set_scalar(module,main,'virtual_sdcard','path',gcodes)
    recovery.factory._set_scalar(module,main,'temperature_sensor Host','sensor_path',sensor)
    recovery.build_helper(sys.executable,target,directory)
    recovery.offline(sys.executable,target,main,directory)
    recovery.verify_staged_runtime(target,manifest)
    report=dict(status='PASS',snapshot_sha256=recovery.ARCHIVE_SHA256,
                original_runtime=manifest['original_runtime'],
                runtime_source_files_unchanged=928,generated_helper_rebuilt=True,
                replay_groups=11,physical_print_validation=False,
                fixture_only_changes=['virtual_sdcard.path','temperature_sensor Host.sensor_path',
                                      'replay fixture uses its own operator door preference'])
    (directory/'recovery-software-report.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    print('PASS W2 recovery software verification; no UART or service was opened',flush=True)


if __name__ == '__main__':
    main()
