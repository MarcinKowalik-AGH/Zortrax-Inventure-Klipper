"""Build the paired 224-tick CoreXY firmware with GNU Arm 14.2.1."""
import argparse
from functools import partial
import json
from pathlib import Path

import build_inventure_uart_r27 as parent
from apply_inventure_xy_step_r30 import RELEASE, overlay


STEP_CONSTANTS = {
    'CLOCK_FREQ': 120000000,
    'INVENTURE_XY_STEP_TIMER_ABI': 3,
    'INVENTURE_XY_STEP_MIN_TICKS': 448,
    'INVENTURE_XY_STEP_HIGH_TICKS': 294,
    'INVENTURE_XY_STEP_LOW_FLOOR_TICKS': 90,
}


def build(kit, destination, *, native_z_uart=False, panel_controls=False, mcu_temperature=False,
          nozzle_offsets=False, power_led=False, oem_alignment=False):
    parent.RELEASE = RELEASE
    parent.overlay = partial(overlay, native_z_uart=native_z_uart, panel_controls=panel_controls,
                             mcu_temperature=mcu_temperature, nozzle_offsets=nozzle_offsets, power_led=power_led,
                             oem_alignment=oem_alignment)
    parent.build(kit, destination)
    dictionary = json.loads((destination/'klipper.dict').read_text())
    if dictionary['config'].get('INVENTURE_ALIGNMENT_STAGES_ABI', 0) != (2 if oem_alignment else 0):
        raise RuntimeError('Unexpected alignment stage capability')
    for key, expected in STEP_CONSTANTS.items():
        if dictionary['config'].get(key) != expected:
            raise RuntimeError('Unexpected R30 firmware constant ' + key)
    assert {'inventure_xy_step_query', 'inventure_xy_step_config'} <= dictionary['commands'].keys()
    uart_window = dictionary['config'].get('INVENTURE_NATIVE_Z_UART_WINDOW_ABI', 0)
    if uart_window != int(native_z_uart):
        raise RuntimeError('Unexpected native Z UART window ABI')
    rgb_pwm = dictionary['config'].get('INVENTURE_RGB_PWM_ABI', 0)
    rgb_error_ms = dictionary['config'].get('INVENTURE_RGB_ERROR_CYCLE_MS', 0)
    if rgb_pwm != int(panel_controls) or rgb_error_ms != 1000 * int(panel_controls) or panel_controls and not {
            'inventure_rgb_pwm mask=%c level=%c', 'inventure_rgb_query',
            'inventure_rgb_error active=%c',
    } <= dictionary['commands'].keys():
        raise RuntimeError('Unexpected R30 panel controls ABI')
    rgb_scene = dictionary['config'].get('INVENTURE_RGB_SCENE_ABI', 0)
    if rgb_scene != int(panel_controls) or panel_controls and (
            dictionary['config'].get('INVENTURE_RGB_BREATH_PERIOD_MS') != 5000
            or 'inventure_rgb_scene mask=%c level=%c effect=%c' not in dictionary['commands']):
        raise RuntimeError('Unexpected R30 RGB scene ABI')
    power_led_abi = dictionary['config'].get('INVENTURE_POWER_LED_ABI', 0)
    if power_led_abi != int(power_led) or power_led and (
            dictionary['config'].get('INVENTURE_POWER_LED_PERIOD_MS') != 5000
            or dictionary['config'].get('RESERVE_PINS_inventure_power_led') != 'PG13'
            or 'inventure_power_led mode=%c' not in dictionary['commands']
            or 'inventure_power_led_state mode=%c reject=%c' not in dictionary['responses']):
        raise RuntimeError('Unexpected R30 Power LED ABI')
    temperature_abi = dictionary['config'].get('INVENTURE_MCU_TEMPERATURE_ABI', 0)
    if temperature_abi != int(mcu_temperature) or mcu_temperature and (
            dictionary['config'].get('ADC_MAX') != 4095
            or dictionary['enumerations']['pin'].get('ADC_TEMPERATURE') != 254):
        raise RuntimeError('Unexpected R30 internal ADC capability')
    offset_abi = dictionary['config'].get('INVENTURE_NOZZLE_OFFSETS_ABI', 0)
    flash_resume_abi = dictionary['config'].get('INVENTURE_NVM_TIMER_RESUME_ABI', 0)
    if offset_abi != int(nozzle_offsets) or nozzle_offsets and (
            dictionary['config'].get('INVENTURE_NOZZLE_OFFSETS_BANKS_ABI') != 1
            or flash_resume_abi != 1
            or dictionary['config'].get('INVENTURE_NOZZLE_OFFSETS_BASE') != 0x08008000
            or 'inventure_nozzle_offsets_query token=%u' not in dictionary['commands']
            or 'inventure_nozzle_offsets_storage_query token=%u' not in dictionary['commands']
            or not any(name.startswith('inventure_nozzle_offsets_write ') for name in dictionary['commands'])):
        raise RuntimeError('Unexpected R30 nozzle offset journal ABI')
    transport = destination/'R26_TRANSPORT_BUILD.json'
    report = json.loads(transport.read_text())
    report['motion_sources_unchanged'] = False
    transport.write_text(json.dumps(report, indent=2)+'\n')
    (destination/'R30_XY_STEP_BUILD.json').write_text(json.dumps(dict(
        mcu_release=RELEASE, step_timer_abi=3, timer_hz=60_000_000,
        timer_period_ticks=224, high_ticks=147, nominal_low_ticks=77,
        low_floor_us=.75, dma_latency_allowance_us=.50, ramp_step_implementation='Thumb-2',
        native_z_uart_window_abi=uart_window, rgb_pwm_abi=rgb_pwm, rgb_error_cycle_ms=rgb_error_ms,
        rgb_scene_abi=rgb_scene,
        mcu_temperature_abi=temperature_abi, nozzle_offsets_abi=offset_abi,
        nozzle_offsets_banks_abi=dictionary['config'].get('INVENTURE_NOZZLE_OFFSETS_BANKS_ABI', 0),
        nvm_timer_resume_abi=flash_resume_abi, power_led_abi=power_led_abi,
        pa7='TIM3/TIM2 constant, TIM14 one-shot', pa6='TIM6/DMA1 Stream1/TIM13',
        oled='SPI2/DMA1 Stream4', hardware_tested=False), indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--native-z-uart', action='store_true')
    parser.add_argument('--panel-controls', action='store_true')
    parser.add_argument('--mcu-temperature', action='store_true')
    parser.add_argument('--nozzle-offsets', action='store_true')
    parser.add_argument('--power-led', action='store_true')
    parser.add_argument('--oem-alignment', action='store_true')
    args = parser.parse_args()
    build(args.kit.resolve(), args.destination.resolve(), native_z_uart=args.native_z_uart,
          panel_controls=args.panel_controls, mcu_temperature=args.mcu_temperature,
          nozzle_offsets=args.nozzle_offsets, power_led=args.power_led, oem_alignment=args.oem_alignment)
