"""Stage the PLA coupon against the live R30 host. Keep the original runtime/config."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import fcntl
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MODEL_CONFIG = 'inventure_model_trial.cfg'
KIAUH_ORIGIN = 'kiauh-origin.json'
DISPLAY_CFG = 'inventure_display.cfg'
MODEL_START_CFG = 'inventure_model_start.cfg'
PRINT_FAN_CFG = 'inventure_print_fan.cfg'
PRINT_THERMAL_CFG = 'inventure_print_thermal.cfg'
RFID_CFG = 'inventure_rfid.cfg'
POWER_LED_RESERVATION_ERROR = 'pin PG13 is reserved for inventure_power_led'
TEMPERATURE_CONFIGS = {
    'inventure_host_temperature.cfg': 'temperature_sensor Host',
    'inventure_mcu_temperature.cfg': 'inventure_mcu_temperature',
}
CUBE_HASHES = (
    '79ed7a05fade66212e87a0c6a52459120913564948647bc7a98f5a9f32503c7c',
    '3474dea87eddc43f917ebf44598f08cc29ae3de52d7fa82fd190690e5005564b',
)
spec = importlib.util.spec_from_file_location('r30_installer', ROOT/'install-new-host.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
from trial.maintenance import clean_installation, install_docs
from trial import panel_config
from trial.validate import PANEL_STATUS_FIELDS, require_panel_status, require_rfid_commands

def one(data, old, new):
    if data.count(old) != 1:
        raise ValueError('Expected one field setting: '+old)
    return data.replace(old, new)

def before_save_block(text, fragment):
    idx = text.find('#*# <---------------------- SAVE_CONFIG')
    idx = len(text) if idx < 0 else idx
    return text[:idx]+'\n'+fragment+'\n'+text[idx:]

def trial_config_files(main_name, body, existing=None):
    existing = {} if existing is None else existing
    sections = {section.lower() for data in existing.values()
                for section, _, _, _ in base.layout.blocks(data.decode('utf-8'))}
    files = {}
    for name in (MODEL_START_CFG, 'inventure_spool_load.cfg', 'inventure_platform_keys.cfg',
                 'inventure_pad_mesh.cfg', 'inventure_nozzle_offsets.cfg',
                 'inventure_klipper_calibration.cfg'):
        # Preserve the active service settings and macros. The staged Klipper
        # validation checks them together with the new runtime before activation.
        if name in existing:
            files[name] = existing[name].decode('utf-8')
            continue
        content = (HERE/name).read_text()
        # A service may live in a renamed file, a subdirectory or several
        # includes. Add only sections with no active owner, so a later stock
        # include cannot override the operator's settings or macro bodies.
        for section, start, end, _ in reversed(list(base.layout.blocks(content))):
            if section.lower() in sections:
                content = content[:start] + content[end:]
        added = {section.lower() for section, _, _, _ in base.layout.blocks(content)}
        if not added:
            continue
        sections.update(added)
        include = '[include %s]' % name
        if include not in body:
            body = before_save_block(body, include)
        files[name] = content
    return {main_name: body, **files}

def temperature_config_files(main, parsed, originals, files, enable):
    for name, section in TEMPERATURE_CONFIGS.items():
        path = main.with_name(name)
        if path not in originals:
            existing = base.regular_bytes(path)
            if existing is None:
                files[name] = (HERE/name).read_text()
            else:
                originals[path] = existing
        if enable and not parsed.has_section(section):
            files[main.name] = before_save_block(files[main.name], '[include %s]' % name)


def print_fan_config_files(main, parsed, files):
    if parsed.has_section('inventure_print_fan'):
        return
    if parsed.has_section('fan'):
        # Reuse an existing F1 fan and its settings. The installed owner
        # checks the effective pin before the staged host can be activated.
        fragment = '[inventure_print_fan]'
    else:
        files[PRINT_FAN_CFG] = (HERE / PRINT_FAN_CFG).read_text()
        fragment = '[include %s]' % PRINT_FAN_CFG
    files[main.name] = before_save_block(files[main.name], fragment)


def print_thermal_config_files(main, parsed, files):
    if not parsed.has_section('inventure_print_thermal'):
        path = main.with_name(PRINT_THERMAL_CFG)
        existing = base.regular_bytes(path)
        files[path.name] = (HERE / path.name).read_text() if existing is None else existing.decode('utf-8')
        files[main.name] = before_save_block(files[main.name], '[include %s]' % path.name)


def motion_config_files(main, parsed, files):
    if parsed.has_section('inventure_travel'):
        return
    name = 'inventure_motion.cfg'
    existing = base.regular_bytes(main.with_name(name))
    files[name] = (HERE / name).read_text() if existing is None else existing.decode('utf-8')
    files[main.name] = before_save_block(files[main.name], '[include %s]' % name)


def update_motion_limits(module, main):
    """Raise the prior stock R30 limits in their owning staged files."""
    from inventure_bootstrap_config import _option_owners, _set_scalar
    parsed, owners, _ = _option_owners(module, main)
    changed = set()
    motion = owners.get(('inventure_travel', 'z_lift_speed'))
    if (motion is not None and motion.name == 'inventure_motion.cfg'
            and not parsed.has_option('inventure_travel', 'xy_travel_speed')
            and sha256(motion.read_bytes()).hexdigest() ==
            'a8b5d1d9d2712b306bd0b2f333907740a5ad394d1211fb26746311cae153bfd1'):
        motion.write_bytes((HERE/motion.name).read_bytes())
        changed.add(motion)
    for option, old, target in (('max_velocity', 30., 60), ('max_z_velocity', 8.3, 20)):
        if parsed.getfloat('printer', option, fallback=None) == old:
            _set_scalar(module, main, 'printer', option, target)
            changed.add(owners['printer', option])
    return changed


def require_temperature_mcu(detected):
    constants = detected['mcu_constants']
    if constants.get('MCU') != 'stm32f207xx' or str(constants.get('INVENTURE_MCU_TEMPERATURE_ABI')) != '1':
        raise ValueError('MCU temperature requires the R30-PANEL2 temperature firmware (INVENTURE_MCU_TEMPERATURE_ABI=1)')


def require_nozzle_offset_mcu(detected):
    constants = detected['mcu_constants']
    if any(str(constants.get(name)) != '1' for name in (
            'INVENTURE_NOZZLE_OFFSETS_ABI', 'INVENTURE_NOZZLE_OFFSETS_BANKS_ABI')):
        raise ValueError('Flash the R30 factory-bank nozzle calibration image (INVENTURE_NOZZLE_OFFSETS_BANKS_ABI=1)')
    if str(constants.get('INVENTURE_NVM_TIMER_RESUME_ABI')) != '1':
        raise ValueError('Flash the R30 factory-bank image with ADC timing recovery '
                         '(INVENTURE_NVM_TIMER_RESUME_ABI=1)')


def power_led_startup_error(info):
    # Klippy reports this during configuration, before sending it to the MCU.
    message = str(info.get('state_message', '')).partition('\n')[0].strip()
    return info.get('state') == 'error' and message == POWER_LED_RESERVATION_ERROR


def mcu_owns_power_led(detected):
    constants = detected.get('mcu_constants', {})
    return (str(constants.get('INVENTURE_POWER_LED_ABI')) == '1'
            and constants.get('RESERVE_PINS_inventure_power_led') == 'PG13')


def mcu_rgb_scenes(detected):
    return str(detected.get('mcu_constants', {}).get('INVENTURE_RGB_SCENE_ABI')) == '1'


def power_led_recovery_mcu(info):
    if not power_led_startup_error(info):
        raise ValueError('Klipper state changed during Power LED recovery. Run the installer again.')
    detected = base.api('/printer/objects/query?mcu')['status'].get('mcu', {})
    if not mcu_owns_power_led(detected):
        raise ValueError('Power LED recovery requires identification of the MCU that owns PG13')
    return detected


def config_files(config):
    heaters = (config.parent/'inventure_heaters.cfg').read_text()
    cooling = (config.parent/'inventure_cooling.cfg').read_text()
    main = config.read_text()
    for name in ('heaters','cooling'):
        main = one(main, '[include inventure_'+name+'.cfg]', '[include inventure_model_'+name+'.cfg]')
    main = one(main, '[heater_generic inventure_t1]', '[extruder1]\nnozzle_diameter: 0.4\nfilament_diameter: 1.75\nmax_extrude_only_distance: 0')
    extra = (HERE/'model.cfg').read_text()
    # Keep Klipper's SAVE_CONFIG block at EOF.
    main = before_save_block(main, extra)
    if 'inventure_t1' not in cooling:
        raise ValueError('Unexpected field cooling config')
    return {**trial_config_files(MODEL_CONFIG, main),
            'inventure_model_heaters.cfg':one(heaters,'[heater_generic inventure_t1]','[extruder1]'),
            'inventure_model_cooling.cfg':cooling.replace('inventure_t1','extruder1')}


def stock_display_update(config, originals):
    path = config.with_name(DISPLAY_CFG)
    data = originals.get(path)
    for template in (ROOT/'tests/fixtures/field_config_20261125'/DISPLAY_CFG,
                     ROOT/'config'/DISPLAY_CFG):
        if data == template.read_bytes():
            text = data.decode('utf-8')
            return text.replace('timer_policy = inventure', 'timer_policy = minutes').replace(
                'timer_policy: inventure', 'timer_policy: minutes')
    return None


def model_files(gcodes):
    updates = {}
    files = [(Path('Inventure_R30_Pierwsza_Warstwa_T0.gcode'), None),
             (Path('Inventure_R30_PLA_Dual.gcode'), None)]
    files.extend((Path('R30')/('Inventure_R30_Kostka20_PLA_T%d.gcode' % tool), expected)
                 for tool, expected in enumerate(CUBE_HASHES))
    for relative, expected in files:
        path = gcodes/relative
        body = (HERE/relative.name).read_bytes()
        if expected and sha256(body).hexdigest() != expected:
            raise ValueError('Cube SHA-256 mismatch: '+relative.name)
        before = base.regular_bytes(path)
        if before not in (None, body):
            raise ValueError('Existing G-code differs: '+str(path))
        if before is None:
            updates[path] = (None, body)
    return updates


def validate_offline(python, target, config, directory):
    checks = (
        ('validate.py', 'R30 configuration and tool bindings'),
        ('replay.py', 'Print start, cassette transport and fault handling (simulation)'),
        ('replay_nozzle_offsets.py', 'MCU nozzle calibration, recovery and shared save controls (simulation)'),
        ('replay_mesh.py', 'Five-pad mesh, Tune, tool changes and print transform (simulation)'),
        ('replay_spool.py', 'Tool card, cassette/spool service and interlocks (simulation)'),
        ('replay_motion.py', 'Shared XY/Z transit and PE12 material-service stops (simulation)'),
        ('replay_oled.py', 'OLED menu, UART budget, sleep and Fluidd preview (simulation)'),
        ('replay_platform.py', 'Manual platform lowering and PE12 stop (simulation)'),
        ('replay_panel.py', 'M300 panel controls, procedure colors and LED errors (simulation)'),
        ('replay_menu_partition.py', 'Exact OEM menu membership and separate Klipper controls (simulation)'),
        ('replay_oem_maintenance.py', 'OEM dual heat and automatic four-channel fan test (simulation)'),
    )
    log_path = directory/'offline-validation.log'
    print('Validating the staged R30 configuration offline.', flush=True)
    with log_path.open('w+b') as log:
        for script, label in checks:
            log.write(('\n=== %s ===\n' % label).encode('utf-8'))
            log.flush()
            start = log.tell()
            result = subprocess.run([python, '-u', str(HERE/script), str(target), str(config)],
                                    stdout=log, stderr=subprocess.STDOUT, check=False)
            if result.returncode:
                print('FAIL %s (exit %d)' % (label, result.returncode), file=sys.stderr, flush=True)
                log.seek(start)
                for line in log:
                    sys.stderr.write(line.decode('utf-8', errors='replace'))
                sys.stderr.flush()
                raise RuntimeError('Offline validation failed. Full log in '+str(log_path))
            print('PASS '+label, flush=True)
    print('Offline validation log '+str(log_path), flush=True)


def stage_model_runtime(base_host, target):
    """Apply the shared R30 Dual overlay to the pinned R38.6 host."""
    shutil.copytree(base_host, target, symlinks=True,
                    ignore=shutil.ignore_patterns('__pycache__'))
    install_docs(base, target)
    for module in ('inventure_tools.py', 'inventure_print_start.py', 'inventure_print_pause.py', 'inventure_spool_load.py',
                   'inventure_lighting.py', 'inventure_platform.py', 'inventure_mcu_temperature.py',
                   'inventure_manual_extrusion.py', 'inventure_pad_mesh.py', 'inventure_nozzle_offsets.py',
                   'inventure_power.py', 'inventure_panel_buttons.py', 'inventure_cartridge_rfid.py',
                   'inventure_cartridge_stock.py', 'inventure_print_fan.py', 'inventure_hotend_maintenance.py',
                   'inventure_print_thermal.py', 'inventure_operator_settings.py', 'inventure_oled_locale.py',
                   'inventure_power_led.py', 'inventure_travel.py', 'inventure_menu_partition.py',
                   'inventure_klipper_calibration.py', 'inventure_oem_maintenance.py', 'inventure_oem_fan.py'):
        shutil.copyfile(HERE/module, target/'klippy/extras'/module)
    shutil.copyfile(HERE/'inventure_r30_menu_sprites.json',
                    target/'klippy/extras/inventure_r30_menu_sprites.json')
    shutil.copyfile(HERE/'inventure_r0323_xy_selectors.zlib',
                    target/'klippy/extras/inventure_r0323_xy_selectors.zlib')
    for patch in ('transport.patch', 'spool-load.patch', 'oled-menu.patch', 'oled-sleep.patch',
                  'panel-controls.patch', 'print-pause.patch', 'runout-sd.patch',
                  'platform-down.patch', 'platform-keys.patch', 'platform-continuous.patch',
                  'material-menu.patch', 'manual-extrusion.patch', 'chamber-cooling.patch',
                  'oled-temperature.patch', 'pad-mesh.patch', 'nozzle-offsets.patch', 'front-power.patch',
                  'panel-config.patch', 'calibration-recovery.patch', 'cartridge-rfid.patch',
                  'oled-menu-refresh.patch', 'models-start.patch', 'cartridge-stock.patch', 'print-fan.patch',
                  'hotend-maintenance.patch', 'print-thermal.patch', 'operator-settings.patch',
                  'power-led.patch', 'lighting-scenes.patch', 'cassette-inlet.patch', 'motion.patch',
                  'xy-transit.patch', 'cassette-motion.patch', 'cassette-load-result.patch',
                  'unload-source-review.patch', 'cooling-output-recovery.patch', 'material-recovery.patch',
                  'hot-material-service.patch', 'manual-selector.patch', 'user-material-temperature.patch',
                  'sd-error-cleanup.patch', 'oem-menu-partition.patch', 'oem-information.patch',
                  'operator-output.patch', 'oem-maintenance.patch', 'leveling-result.patch', 'oem-fan-r30.patch',
                  'oem-heat-screen.patch', 'oem-alignment.patch', 'print-input-freshness.patch',
                  'nozzle-probe-oled.patch', 'alignment-prime-lines.patch', 'alignment-t1-overlay.patch',
                  'oem-alignment-wizard.patch'):
        subprocess.run(['git', 'apply', '--no-index', '--whitespace=error-all', str(HERE/patch)],
                       cwd=target, check=True)


def require_running_features(mcu_temperature, installed_rfid, operator_rfid, power_led_mode=None,
                             *, mcu_power_led=False, rgb_scenes=False):
    status = base.api('/printer/objects/query?' + '&'.join(PANEL_STATUS_FIELDS))['status']
    require_panel_status(status)
    if rgb_scenes and status['inventure_lighting'].get('mcu_rgb_scenes') is not True:
        raise ValueError('Ready Klipper did not activate the MCU RGB scene interface')
    if power_led_mode is not None:
        endpoint = '/printer/objects/query?configfile=config,settings'
        if power_led_mode == 'managed':
            endpoint += '&inventure_power_led'
        status = base.api(endpoint)['status']
        config = status['configfile']['config']
        probe = status['configfile']['settings'].get(panel_config.LED_PROBE)
        led = status.get('inventure_power_led', {})
        if ((panel_config.LED_OUTPUT in config) != (power_led_mode == 'output')
                or (probe is not None) != (power_led_mode == 'pg13_high')
                or (probe is not None and tuple(probe.get('pins', ())) != ('PG13',))
                or (panel_config.LED_CONTROL in config) != (power_led_mode == 'managed')
                or (power_led_mode == 'managed' and led.get('pin') != 'PG13')
                or (power_led_mode == 'managed' and mcu_power_led and led.get('breathing_supported') is not True)):
            raise ValueError('Ready Klipper did not load the staged Power LED configuration')
    help_data = base.api('/printer/gcode/help')
    commands = help_data.get('help', help_data)
    if not {'M106', 'M107'} <= commands.keys():
        raise ValueError('Ready host did not register the Inventure F1 print fan')
    if not {'INVENTURE_PRINT_THERMAL_STATUS', 'INVENTURE_COOLDOWN_CANCEL'} <= commands.keys():
        raise ValueError('Ready host did not register the Inventure PCB and chamber cooling controls')
    if not {'INVENTURE_IGNORE_MATERIAL_ENDSTOPS', 'INVENTURE_LANGUAGE',
            'INVENTURE_MOTION_STATUS'} <= commands.keys():
        raise ValueError('Ready host did not register the Inventure operator settings')
    if not {'PRINT_START', 'PRINT_END', 'M141', 'M191', 'INVENTURE_MODEL_FEED_STATUS',
            'PAUSE', 'RESUME', 'CANCEL_PRINT', 'INVENTURE_STOP', 'M600',
            'INVENTURE_LOAD_SPOOL', 'INVENTURE_SPOOL_LOAD', 'INVENTURE_HOTEND_MAINTENANCE',
            'INVENTURE_UNLOAD_SPOOL', 'INVENTURE_TOOL_MATERIAL', 'INVENTURE_PAUSE_MATERIAL',
            'INVENTURE_LED_BRIGHTNESS', 'INVENTURE_LIGHT_STATUS', 'INVENTURE_OLED_SLEEP',
            'INVENTURE_OLED_WAKE', 'INVENTURE_POWER_LED', 'INVENTURE_PANEL_BUTTONS_STATUS'} <= commands.keys():
        raise ValueError('Ready host did not register the Inventure print, filament and panel controls')
    if mcu_temperature and 'INVENTURE_MCU_TEMPERATURE' not in commands:
        raise ValueError('Ready host did not register INVENTURE_MCU_TEMPERATURE')
    if not {'BED_MESH', 'BED_MESH_CALIBRATE', 'BED_MESH_PROFILE', 'START_PRINT',
            'INVENTURE_PAD_MESH_STATUS', 'INVENTURE_PAD_MESH_CANCEL'} <= commands.keys():
        raise ValueError('Ready host did not register the Inventure pad mesh controls')
    if 'INVENTURE_NOZZLE_OFFSETS' not in commands:
        raise ValueError('Ready host did not register the Inventure MCU nozzle calibration controls')
    if installed_rfid:
        # The help endpoint omits commands registered without a description.
        status = base.api('/printer/objects/query?gcode=commands')['status']
        require_rfid_commands(status, operator_rfid)


def install(apply, restore, fluidd_zip=None, fluidd_root=None, *, fluidd_github=False,
            temperatures=False, nozzle_pid=None, power_led_probe=None, rfid=False):
    live = base.discover()
    host, config = live['host'], live['config']
    base_host = Path.home()/'klipper-inventure-r38.6'
    installations = Path.home()/'inventure-installations'
    trial_active = (config.name == MODEL_CONFIG and host.name == 'model-runtime'
                    and host.parent.parent == installations)
    kiauh_origin = base.regular_bytes(host.parent/KIAUH_ORIGIN) if trial_active else None
    if restore and kiauh_origin is not None:
        raise ValueError('This R30 installation came from stock KIAUH without an earlier Inventure runtime')
    recover_led = trial_active and not restore and power_led_startup_error(live.get('info', {}))
    detected = power_led_recovery_mcu(live['info']) if recover_led else base.idle_mcu()
    mcu = base.require_mcu(detected)
    mcu_power_led = mcu_owns_power_led(detected)
    if str(detected['mcu_constants'].get('INVENTURE_NATIVE_Z_UART_WINDOW_ABI')) != '1':
        raise ValueError('R30-Z-UART-R2 is required')
    if base.XY_STEP_HOST_PROFILES.get(mcu['mcu_release']) != 'r30':
        raise ValueError('Matched R30 MCU required')
    if not restore:
        require_nozzle_offset_mcu(detected)
    if temperatures:
        require_temperature_mcu(detected)
    if recover_led:
        print('Recovering the R30 host from the PG13 Power LED configuration error.', flush=True)
    if trial_active:
        if not recover_led:
            check_trial_heaters()
        saved = base.regular_bytes(host.parent/'base-service.conf')
        if saved is None:  # First public trial saved the original directly.
            saved = base.regular_bytes(host.parent/'previous-service.conf')
    else:
        if config.name != 'printer.cfg' or host != base_host:
            raise ValueError('Expected the accepted R30 runtime or an installed model trial')
        saved = base.regular_bytes(base.DROPIN)
    if not saved or not saved.startswith(base.UNIT_MARKER.encode()):
        raise ValueError('Expected the accepted R30 service override')

    directory = installations/datetime.now(timezone.utc).strftime('model-%Y%m%dT%H%M%S%f')
    directory.mkdir(parents=True)
    web_source = web_root = None
    if fluidd_github or fluidd_zip is not None:
        web_root = base.fluidd_web.web_root(fluidd_root)
    if fluidd_github:
        web_source = base.fluidd_web.r30_tool_from_origin(ROOT, directory)
    elif fluidd_zip is not None:
        web_source = base.fluidd_web.release_bundle(
            directory, fluidd_zip, tag=base.fluidd_web.R30_TOOL_TAG, asset=base.fluidd_web.R30_TOOL_ASSET)
    updates = {}
    mcu_temperature = False
    installed_rfid = False
    if restore:
        if not trial_active:
            raise ValueError('The trial is not active')
        target = base_host
        main = config.with_name('printer.cfg')
        unit = saved
    else:
        base.bootstrap.verify_host(base_host)
        (directory/'base-service.conf').write_bytes(saved)
        if kiauh_origin is not None:
            (directory/KIAUH_ORIGIN).write_bytes(kiauh_origin)
        target = directory/'model-runtime'
        stage_model_runtime(base_host, target)
        main = config.with_name(MODEL_CONFIG)
        from inventure_bootstrap_config import _read_tree, _copy_includes, _set_scalar, _published_nozzle_pad_record
        config_module = base.updater.klipper_config_module(base_host)
        parsed, originals = _read_tree(config_module, config)
        mcu_temperature = temperatures or parsed.has_section('inventure_mcu_temperature')
        if mcu_temperature:
            require_temperature_mcu(detected)
        cfg = (trial_config_files(main.name, originals[main].decode('utf-8'),
                                  {str(path.relative_to(config.parent)): data
                                   for path, data in originals.items()})
               if trial_active else config_files(config))
        if not parsed.has_section('respond'):
            cfg[main.name] = before_save_block(cfg[main.name], '[respond]')
        installed_rfid = rfid or parsed.has_section('inventure_rfid')
        operator_rfid = rfid or parsed.getboolean('inventure_rfid', 'operator_cassettes', fallback=False)
        if rfid and not parsed.has_section('inventure_rfid'):
            existing_rfid = base.regular_bytes(main.with_name(RFID_CFG))
            cfg[RFID_CFG] = ((HERE/RFID_CFG).read_text() if existing_rfid is None
                            else existing_rfid.decode('utf-8'))
            cfg[main.name] = before_save_block(cfg[main.name], '[include %s]' % RFID_CFG)
        temperature_config_files(main, parsed, originals, cfg, temperatures)
        print_fan_config_files(main, parsed, cfg)
        print_thermal_config_files(main, parsed, cfg)
        motion_config_files(main, parsed, cfg)
        display = stock_display_update(config, originals)
        if display is not None:
            cfg[DISPLAY_CFG] = display
        previous_start = originals.get(config.with_name(MODEL_START_CFG))
        if previous_start is not None:
            cfg[MODEL_START_CFG] = previous_start.decode()
        panel_config.migrate(main, cfg, originals)
        panel_config.update_power_led(main, cfg, originals, power_led_probe, mcu_power_led=mcu_power_led)
        stage = directory/'config'
        stage.mkdir()
        # Normalize every prospective include into the isolated tree. Writing
        # raw main-file text after _copy_includes could restore absolute paths
        # to live files and let a migration alter them even without --apply.
        proposed = dict(originals)
        proposed.update({config.parent/name: value.encode('utf-8') for name, value in cfg.items()})
        _copy_includes(proposed, config.parent, stage)
        cfg = {name: (stage/name).read_bytes().decode('utf-8') for name in cfg}
        _read_tree(config_module, stage/main.name)
        moved_limits = {path.relative_to(stage.resolve()) for path in
                        update_motion_limits(config_module, stage/main.name)}
        for path in moved_limits:
            cfg[str(path)] = (stage/path).read_text()
        if previous_start is not None:
            start_profile = stage/MODEL_START_CFG
            for extruder in ('extruder', 'extruder1'):
                _set_scalar(config_module, start_profile, extruder, 'max_extrude_only_distance', 100)
            cfg[MODEL_START_CFG] = start_profile.read_text()
        if nozzle_pid is not None:
            stage_main = stage/main.name
            subprocess.run([live['argv'][0], str(HERE/'validate.py'), str(target), str(stage_main),
                            '--nozzle-pid', *map(str, nozzle_pid)], check=True)
            cfg[main.name] = stage_main.read_text()
        for name, value in cfg.items():
            path = config.parent/name
            before = base.regular_bytes(path)
            after = value.encode()
            if before == after:
                continue
            migrated = ((Path(name) in moved_limits
                         or trial_active and name in (MODEL_START_CFG, panel_config.POWER_LED))
                        and originals.get(path.resolve()) == before)
            if before is not None and name != DISPLAY_CFG and not migrated and (not trial_active or path != main):
                raise ValueError('Existing trial config differs: '+str(path))
            updates[path] = (before, after)
        if temperatures:
            staged, _ = _read_tree(config_module, stage/main.name)
            if (not staged.has_section('inventure_mcu_temperature')
                    or staged.get('temperature_sensor Host', 'sensor_type', fallback=None) != 'temperature_host'):
                raise ValueError('The staged temperature includes must supply the Host CPU sensor and the Inventure MCU sensor')
        report = panel_config.audit(config_module, stage/main.name)
        if recover_led and report['power_led_mode'] not in ('managed', 'disabled'):
            raise ValueError('The staged Power LED configuration still uses a host GPIO output')
        report_path = directory/'klipper-config-audit.json'
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
        print('Klipper include audit '+str(report_path), flush=True)
        pad = config.with_name('inventure_nozzle_pad.json')
        originals[pad] = base.regular_bytes(pad)
        # A fresh host can recover the print offsets from the MCU. Use the
        # published contact fixture for offline replay if geometry is absent.
        (stage/pad.name).write_bytes(originals[pad] if originals[pad] is not None
                                     else _published_nozzle_pad_record()[0])
        validate_offline(live['argv'][0], target, stage/main.name, directory)
        updates.update(model_files(config.parent.parent/'gcodes'))
        argv = list(live['argv'])
        argv[live['script_index']:live['script_index']+2] = [str(target/'klippy/klippy.py'),str(main)]
        unit = base.unit_text(argv, target)
    base.validate_service_unit(unit,directory)
    if not apply:
        print('Offline validation passed. Use --apply to activate.')
        return
    # Mixed PASSWD/NOPASSWD rules can allow commands but require a password for -v.
    if subprocess.run(['sudo', '-n', '--', 'true'], stderr=subprocess.DEVNULL).returncode:
        subprocess.run(['sudo', '-v'], check=True)
    transaction = base.InstallTransaction(directory,updates,unit,False,web_root)
    current = base.discover()
    if current['pid'] != live['pid']:
        raise ValueError('Klipper restarted while staging')
    confirmed = power_led_recovery_mcu(current['info']) if recover_led else base.idle_mcu()
    base.require_mcu(confirmed)
    if mcu_owns_power_led(confirmed) != mcu_power_led:
        raise ValueError('MCU Power LED capabilities changed while staging')
    if not restore:
        require_nozzle_offset_mcu(confirmed)
    if mcu_temperature:
        require_temperature_mcu(confirmed)
    if not restore and any(base.regular_bytes(p) != data for p,data in originals.items()):
        raise ValueError('Original configuration changed during preparation')
    if trial_active and not recover_led:
        check_trial_heaters()
    try:
        transaction.activate_files()
        result = base.wait_ready(target, main, observation_path=directory/'startup-observation.json')
        if result.get('firmware_restart_required'):
            raise ValueError('MCU did not reach Ready')
        if recover_led:
            recovered = base.idle_mcu()
            base.require_mcu(recovered)
            require_nozzle_offset_mcu(recovered)
            check_trial_heaters()
            if not mcu_owns_power_led(recovered):
                raise ValueError('The recovered host did not identify the MCU Power LED owner')
            if mcu_temperature:
                require_temperature_mcu(recovered)
            base.json_write(directory/'power-led-recovery.json', recovered)
        if not restore:
            require_running_features(mcu_temperature, installed_rfid, operator_rfid, report['power_led_mode'],
                                     mcu_power_led=mcu_power_led, rgb_scenes=mcu_rgb_scenes(confirmed))
        if web_source is not None:
            transaction.web_previous = base.fluidd_web.activate(web_source, web_root, base.fluidd_web.R30_TOOL_TAG)
            if not base.fluidd_web.same_build(web_source, web_root):
                raise ValueError('Installed Fluidd Tool build did not verify')
        if not restore:
            # The R30 overlay is the upgrade entry point on an existing printer.
            # A changed category policy must reach its Moonraker preferences,
            # not only fresh installations through install-new-host.py.
            def before_groups_write(before):
                # The operator may have edited preferences since Klipper was
                # restarted. Capture this write's actual preimage, and never
                # roll back locale or another database key that we did not write.
                saved = base.db_read('macros')
                if saved.get('value', {}) != before:
                    raise ValueError('Fluidd settings changed while preparing the update')
                base.json_write(directory/'fluidd-macros-before-write.json', saved)
                transaction.settings = {'macros': saved}
                # Set before POST: a timeout can follow an accepted mutation.
                transaction.settings_changed = True
            groups = base.dashboard.setup(base.dashboard.BASE, directory, apply=True, wait=60,
                                          expected_revision=base.bootstrap.HOST_REVISION,
                                          expected_pid=result['process_id'], before_write=before_groups_write)
            base.json_write(directory/'fluidd-groups.json', groups)
            print('Fluidd categories:', groups['status'], flush=True)
    except BaseException:
        errors = transaction.rollback()
        if errors:
            raise RuntimeError('Rollback needs attention: '+str(errors))
        raise
    if web_source is not None:
        print('Fluidd Tool:', web_root)
    print('Ready:',main)

def check_trial_heaters():
    t1 = base.api('/printer/objects/query?extruder1')['status']['extruder1']
    if t1['target'] != 0:
        raise ValueError('Turn off T1 before changing runtime')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument('--restore', action='store_true')
    profile.add_argument('--temperatures', action='store_true', help='Enable the Host and MCU temperature includes')
    profile.add_argument('--power-led-probe', choices=('on', 'off'),
                         help='Enable or persistently disable the PG13 output for the V9 Power button')
    profile.add_argument('--cleanup', action='store_true',
                         help='Repair Moonraker docs and archive obsolete installed R30 runtimes')
    parser.add_argument('--purge-archives', action='store_true',
                        help='With --cleanup, list or delete unreferenced verified R30 runtime archives')
    fluidd_source = parser.add_mutually_exclusive_group()
    fluidd_source.add_argument('--fluidd-github', action='store_true',
                               help='Fetch the pinned R30 Tool web build from the GitHub origin')
    fluidd_source.add_argument('--fluidd-zip', type=Path, help='Local R30 Tool package with adjacent SHA256SUMS')
    parser.add_argument('--fluidd-root', type=Path, help='Existing nginx Fluidd root when there are multiple sites')
    parser.add_argument('--nozzle-pid', type=float, nargs=6, metavar='GAIN',
                        help='Restore measured gains in order: T0 Kp Ki Kd, then T1 Kp Ki Kd')
    parser.add_argument('--rfid', action='store_true', help='Enable the two V9 cassette RFID readers')
    args = parser.parse_args()
    if args.purge_archives and not args.cleanup:
        parser.error('--purge-archives requires --cleanup')
    if args.restore or args.cleanup:
        command = '--cleanup' if args.cleanup else '--restore'
        if args.fluidd_github or args.fluidd_zip is not None:
            parser.error('Fluidd installation options cannot be combined with '+command)
        if args.nozzle_pid is not None:
            parser.error('--nozzle-pid cannot be combined with '+command)
        if args.rfid:
            parser.error('--rfid cannot be combined with '+command)
    with ExitStack() as stack:
        lock = stack.enter_context((Path.home()/'.inventure-model-install.lock').open('a'))
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.cleanup:
            clean_installation(base, args.apply, purge_archives=args.purge_archives)
        else:
            stack.enter_context(base.bootstrap.procedure_profile('operator-home-r24'))
            stack.enter_context(base.bootstrap.xy_step_timers('r30'))
            install(args.apply, args.restore, args.fluidd_zip, args.fluidd_root, fluidd_github=args.fluidd_github,
                    temperatures=args.temperatures, nozzle_pid=args.nozzle_pid, power_led_probe=args.power_led_probe,
                    rfid=args.rfid)
