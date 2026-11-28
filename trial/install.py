"""Stage the PLA coupon against the live R30 host. Keep the original runtime/config."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
spec = importlib.util.spec_from_file_location('r30_installer', ROOT/'install-new-host.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

def one(data, old, new):
    if data.count(old) != 1:
        raise ValueError('Expected one field setting: '+old)
    return data.replace(old, new)

def config_files(config):
    heaters = (config.parent/'inventure_heaters.cfg').read_text()
    cooling = (config.parent/'inventure_cooling.cfg').read_text()
    main = config.read_text()
    for name in ('heaters','cooling'):
        main = one(main, '[include inventure_'+name+'.cfg]', '[include inventure_model_'+name+'.cfg]')
    main = one(main, '[heater_generic inventure_t1]', '[extruder1]\nnozzle_diameter: 0.4\nfilament_diameter: 1.75\nmax_extrude_only_distance: 0')
    extra = (HERE/'model.cfg').read_text()
    # Keep Klipper's SAVE_CONFIG block at EOF.
    idx = main.find('#*# <---------------------- SAVE_CONFIG')
    idx = len(main) if idx < 0 else idx
    main = main[:idx]+'\n'+extra+'\n'+main[idx:]
    if 'inventure_t1' not in cooling:
        raise ValueError('Unexpected field cooling config')
    return {'inventure_model_trial.cfg':main,
            'inventure_model_heaters.cfg':one(heaters,'[heater_generic inventure_t1]','[extruder1]'),
            'inventure_model_cooling.cfg':cooling.replace('inventure_t1','extruder1')}

def install(apply, restore):
    live = base.discover()
    host, config = live['host'], live['config']
    detected = base.idle_mcu()
    mcu = base.require_mcu(detected)
    if str(detected['mcu_constants'].get('INVENTURE_NATIVE_Z_UART_WINDOW_ABI')) != '1':
        raise ValueError('R30-Z-UART-R2 is required')
    if mcu['mcu_release'] != base.MCU_XY_STEP_R30_RELEASE:
        raise ValueError('Matched R30 MCU required')
    directory = Path.home()/'inventure-installations'/datetime.now(timezone.utc).strftime('model-%Y%m%dT%H%M%S%f')
    directory.mkdir(parents=True)
    updates = {}
    if restore:
        if config.name != 'inventure_model_trial.cfg' or host.name != 'model-runtime':
            raise ValueError('The trial is not active')
        target = Path.home()/'klipper-inventure-r38.6'
        main = config.with_name('printer.cfg')
        unit = (host.parent/'previous-service.conf').read_bytes()
    else:
        if config.name != 'printer.cfg' or host != Path.home()/'klipper-inventure-r38.6':
            raise ValueError('Expected the accepted R30 runtime and printer.cfg')
        base.bootstrap.verify_host(host)
        if base.regular_bytes(base.DROPIN) is None:
            raise ValueError('Expected the accepted R30 service override')
        target = directory/'model-runtime'
        shutil.copytree(host, target, symlinks=True)
        shutil.copyfile(HERE/'inventure_tools.py',target/'klippy/extras/inventure_tools.py')
        main = config.with_name('inventure_model_trial.cfg')
        from inventure_bootstrap_config import _read_tree, _copy_includes
        _, originals = _read_tree(base.updater.klipper_config_module(host),config)
        cfg = config_files(config)
        for name, value in cfg.items():
            path = config.with_name(name)
            before = base.regular_bytes(path)
            if before is not None and before != value.encode():
                raise ValueError('Existing trial config differs: '+str(path))
            updates[path] = (before, value.encode())
        stage = directory/'config'
        stage.mkdir()
        _copy_includes(originals, config.parent, stage)
        for name,value in cfg.items():
            (stage/name).write_text(value)
        pad = config.with_name('inventure_nozzle_pad.json')
        originals[pad] = base.regular_bytes(pad)
        if originals[pad] is None:
            raise ValueError('Missing pad record')
        (stage/pad.name).write_bytes(originals[pad])
        for test in ('validate.py','replay.py'):
            subprocess.run([live['argv'][0],str(HERE/test),str(target),str(stage/main.name)],check=True)
        gfile = config.parent.parent/'gcodes'/'Inventure_R30_PLA_Dual.gcode'
        body = (HERE/gfile.name).read_bytes()
        before = base.regular_bytes(gfile)
        if before not in (None,body):
            raise ValueError('Existing G-code differs')
        updates[gfile] = (before,body)
        argv = list(live['argv'])
        argv[live['script_index']:live['script_index']+2] = [str(target/'klippy/klippy.py'),str(main)]
        unit = base.unit_text(argv, target)
    base.validate_service_unit(unit,directory)
    if not apply:
        print('Offline validation passed. Use --apply to activate.')
        return
    subprocess.run(['sudo','-v'],check=True)
    transaction = base.InstallTransaction(directory,updates,unit,False,None)
    base.require_mcu(base.idle_mcu())
    if base.discover()['pid'] != live['pid']:
        raise ValueError('Klipper restarted while staging')
    if not restore and any(base.regular_bytes(p) != data for p,data in originals.items()):
        raise ValueError('Original configuration changed during preparation')
    if restore and base.api('/printer/objects/query?extruder1').get('status',{}).get('extruder1',{}).get('target',0):
        raise ValueError('Turn off T1 before changing runtime')
    try:
        transaction.activate_files()
        result = base.wait_ready(target,main)
        if result.get('firmware_restart_required'):
            raise ValueError('MCU did not reach Ready')
        if not restore and 'inventure_tools' not in base.api('/printer/objects/list')['objects']:
            raise ValueError('Ready host did not load model tools')
    except BaseException:
        errors = transaction.rollback()
        if errors:
            raise RuntimeError('Rollback needs attention: '+str(errors))
        raise
    print('Ready:',main)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--restore',action='store_true')
    args = parser.parse_args()
    with ExitStack() as stack:
        lock = stack.enter_context((Path.home()/'.inventure-model-install.lock').open('a'))
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        stack.enter_context(base.bootstrap.procedure_profile('operator-home-r24'))
        stack.enter_context(base.bootstrap.xy_step_timers('r30'))
        install(args.apply,args.restore)
