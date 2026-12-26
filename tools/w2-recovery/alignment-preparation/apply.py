#!/usr/bin/env python3
"""Install W2 OEM alignment hot preparation; host-only, no flash/config writes."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import restore_w2 as recovery

base = recovery.base
XY = 'inventure_nozzle_xy.py'
HOST = 'inventure_mcu.py'
OLD = {
    XY: ('f387a4eea8eecbd15c346c9c1fc929bbdd472f729df32cd2d9ba1084d640af06',
         'cba89a7da325b1fce55ee441df63dd33885dfb9ae5ec2024dbc40f83da222ec1'),
    HOST: ('5dcffc5f7c9d66b078a7525ad7a22de6eacc68a8203609f2867a4eda9e9fb96a',),
}
PREVIOUS = {XY:'fde89dbcb15f25f517bbac5122670098f7fedd1b933369f6288418e838a84ef2',
            HOST:'721153b5e28248fd130e1bf6eb9a16c5a0f96580ec5ad2dd106f0aba2a00479d'}
PREVIOUS_RESUME = {XY:PREVIOUS[XY],HOST:'4b6968fc16297ce71f8c19293178739c8a57c6e184761e4bb842e13a6b7994d4'}
NEW = {
    XY: 'fde89dbcb15f25f517bbac5122670098f7fedd1b933369f6288418e838a84ef2',
    HOST: 'd3391d71c3f91ba85cd1287fa91902a33a1952b82fd06b400a11f5108fae49ce',
}
KEYS = ('revision','source','pad_xyz_mm','oem_xy_residual_mm','t1_carriage_mm')

def digest(data):
    return hashlib.sha256(data).hexdigest()

def calibration():
    s=base.api('/printer/objects/query?inventure_nozzle_offsets')['status']['inventure_nozzle_offsets']
    if (s.get('revision',0)<=0 or s.get('storage_status')!=0 or s.get('pending') is not False
        or s.get('error') is not None or s.get('waiting') is not None
        or s.get('calibration',{}).get('busy')
        or s.get('calibration',{}).get('pad',{}).get('phase') in ('candidate','awaiting_t0_confirmation')):
        raise ValueError('MCU calibration not settled; complete/cancel the current procedure first.')
    return {k:s[k] for k in KEYS}

def preflight():
    live=base.discover()
    recovery.matched_mcu(base.idle_mcu())
    s=base.api('/printer/objects/query?configfile&extruder&extruder1')['status']
    port=s['configfile']['config']['mcu']
    if port['serial'] not in recovery.PORTS or int(port['baud'])!=750000:
        raise ValueError('The active W2/W3 UART configuration is not the expected one.')
    for tool in ('extruder','extruder1'):
        if s[tool]['target'] or s[tool]['temperature']>=50:
            raise ValueError('Turn off both heaters and let the nozzles cool below 50 C.')
    return live,calibration()

def service(action):
    subprocess.run(['sudo','-n','systemctl',action,'klipper'],check=True,timeout=60)

def replace(path,data,mode):
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.prewipe-',delete=False) as file:
        tmp=Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
            tmp.chmod(mode)
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)

def clear_bytecode(path):
    for p in (path.parent/'__pycache__').glob(path.stem+'.*.pyc'):
        p.unlink()

def ready(live, previous_pid, expected_calibration):
    deadline=time.monotonic()+120
    last='waiting for new process'
    while time.monotonic()<deadline:
        try:
            active=base.discover()
            if (active['pid']==previous_pid or active['host']!=live['host'] or
                active['config']!=live['config'] or active['info']['state']!='ready'):
                raise ValueError('Klipper has not returned Ready on the expected runtime')
            recovery.matched_mcu(base.api('/printer/objects/query?mcu')['status']['mcu'])
            observed=calibration()
            if observed!=expected_calibration:
                raise RuntimeError('MCU calibration differs after restart; inspect before running any procedure.')
            return active
        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
            last=str(exc)
            time.sleep(.5)
    raise RuntimeError('Ready verification timed out: '+last)

def candidates(original):
    hashes={name:digest(data) for name,data in original.items()}
    if hashes==NEW:return None
    if hashes not in (PREVIOUS, PREVIOUS_RESUME) and any(hashes[name] not in OLD[name] for name in OLD):
        raise ValueError('Runtime differs from recovered W2 or its prewipe correction; no file changed.')
    with tempfile.TemporaryDirectory() as work:
        path=Path(work)/HOST
        path.write_bytes(original[HOST])
        patches = (('alignment_service_resume.patch','alignment_adc_clock.patch') if hashes==PREVIOUS
                   else ('alignment_adc_clock.patch',) if hashes==PREVIOUS_RESUME
                   else ('inventure_mcu.patch',))
        for filename in patches:
            subprocess.run(['git','apply','--no-index',str(HERE/filename)],
                           cwd=work,check=True,timeout=30)
        new={HOST:path.read_bytes(),XY:(HERE/XY).read_bytes()}
    if {name:digest(data) for name,data in new.items()}!=NEW:
        raise ValueError('Replacement checksums differ')
    for name,data in new.items():compile(data,name,'exec')
    return new

def apply(do_apply):
    live,before=preflight()
    paths={name:live['host']/'klippy/extras'/name for name in NEW}
    original={name:base.regular_bytes(path) for name,path in paths.items()}
    if any(data is None for data in original.values()):
        raise ValueError('Missing active alignment module')
    new=candidates(original)
    if new is None:
        print('PASS: this correction is already installed.');return
    if not do_apply:
        print('PASS: exact recovered W2 runtime, matching MCU and idle state. Use --apply to install.')
        return
    subprocess.run(['sudo','-v'],check=True)
    again,offsets=preflight()
    if (again['pid']!=live['pid'] or offsets!=before or
            any(base.regular_bytes(path)!=original[name] for name,path in paths.items())):
        raise ValueError('Live source or calibration changed during preflight.')
    directory=Path.home()/'inventure-installations'/('alignment-preparation-'+time.strftime('%Y%m%dT%H%M%S'))
    directory.mkdir(parents=True,exist_ok=False)
    for name,data in original.items():(directory/(name+'.original')).write_bytes(data)
    (directory/'mcu-calibration-before.json').write_text(json.dumps(before,indent=2)+'\n')
    modes={name:path.stat().st_mode & 0o777 for name,path in paths.items()}
    stopped=False
    changed=[]
    try:
        service('stop');stopped=True
        if any(base.regular_bytes(path)!=original[name] for name,path in paths.items()):
            raise ValueError('Active module changed just before installation.')
        for name,path in paths.items():
            if original[name]==new[name]:continue
            changed.append(name)
            replace(path,new[name],modes[name]);clear_bytecode(path)
        service('start');stopped=False
        ready(live,live['pid'],before)
        if any(digest(base.regular_bytes(path))!=NEW[name] for name,path in paths.items()):
            raise RuntimeError('Corrected file checksum failed')
        (directory/'mcu-calibration-after.json').write_text(json.dumps(calibration(),indent=2)+'\n')
    except BaseException:
        if changed:
            if not stopped:service('stop')
            for name in changed:
                replace(paths[name],original[name],modes[name]);clear_bytecode(paths[name])
            service('start')
            print('Original runtime source restored; inspect Klipper Ready and logs before use.',file=sys.stderr)
        elif stopped:service('start')
        raise
    print('PASS OEM_ALIGNMENT_ADC_CLOCK: Klipper Ready, MCU calibration unchanged.')
    print('Only modified files: '+', '.join(str(paths[name]) for name in changed))
    print('Original source and calibration audit: '+str(directory))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    if os.geteuid()==0:
        parser.error('Run as klipper, not root.')
    os.umask(0o077)
    try:
        with (Path.home()/'.inventure-model-install.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            apply(args.apply)
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError) as exc:
        raise SystemExit('STOP: '+str(exc))
