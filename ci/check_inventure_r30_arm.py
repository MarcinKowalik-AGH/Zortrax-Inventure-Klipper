#!/usr/bin/env python3
"""Exercise the linked R30 ARM image without opening a hardware connection."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from check_inventure_flash_resume_arm import check_flash_timeout, check_resume
from check_inventure_nozzle_storage_arm import inspect as inspect_storage
from check_inventure_temperature_r30 import verify as verify_adc
from check_inventure_uart_window_r27 import Image


def check(build, toolchain, expected_ivb=None):
    nm = str(toolchain / 'arm-none-eabi-nm')
    image = Image(build / 'klipper.elf', nm)
    dictionary = json.loads((build / 'klipper.dict').read_text())
    constants = dictionary['config']
    required = ('INVENTURE_NOZZLE_OFFSETS_BANKS_ABI',
                'INVENTURE_NVM_TIMER_RESUME_ABI',
                'INVENTURE_MCU_TEMPERATURE_ABI',
                'INVENTURE_NATIVE_Z_UART_WINDOW_ABI')
    if any(constants.get(name) != 1 for name in required):
        raise ValueError('Build the complete R30 panel/temperature/nozzle-offset image')

    # These helpers execute compiled Cortex-M3 instructions against the same
    # finite register models as the original feature-specific regressions.
    assert verify_adc(image, 7) == 480
    storage_cases = ((256, {}, 0), (256, {'reserved': True}, 10),
                     (256, {'otp': False}, 6),
                     (256, {'device': 0x413}, 7), (1024, {}, 0))
    for capacity, options, expected in storage_cases:
        observed = inspect_storage(image, capacity, **options)
        assert observed == expected, (capacity, options, observed, expected)

    resume_cases = 0
    for epoch in (100_000_000, 0xffffe000):
        for stall_ms in (0, 40, 100, 512, 1000, 2000, 4000):
            for period_ms in (100, 1000, 5000):
                for dummy_pending in (False, True):
                    check_resume(image, epoch, stall_ms, period_ms, dummy_pending)
                    resume_cases += 1
    check_flash_timeout(image)

    step = subprocess.run(
        [sys.executable, str(Path(__file__).with_name('check_inventure_xy_step_arm_r30.py')),
         str(build), str(toolchain)], capture_output=True, text=True, timeout=180)
    if step.returncode:
        raise RuntimeError('Linked STEP replay failed:\n' + step.stdout + step.stderr)
    step_report = json.loads(step.stdout)
    assert step_report['actual_arm'] and not step_report['physical_printer']

    ivb = (build / 'INVENTUR.IVB').read_bytes()
    if expected_ivb is not None and ivb != expected_ivb.read_bytes():
        raise ValueError('Rebuilt IVB differs from the specified published image')
    return dict(
        status='PASS_R30_LINKED_ARM', physical_hardware=False,
        serial_opened=False, firmware_flashed=False,
        mcu_release=constants['INVENTURE_MCU_RELEASE'],
        compiler_version=subprocess.check_output(
            [str(toolchain / 'arm-none-eabi-gcc'), '-dumpfullversion'], text=True).strip(),
        elf_sha256=sha256((build / 'klipper.elf').read_bytes()).hexdigest(),
        ivb_sha256=sha256(ivb).hexdigest(),
        published_image_compared=expected_ivb is not None,
        published_image_identical=True if expected_ivb is not None else None,
        adc_physical_channels=8, internal_adc_sample_cycles=480,
        nozzle_storage_cases=len(storage_cases), adc_resume_cases=resume_cases,
        flash_timeout='PASS', step=step_report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('toolchain', type=Path, help='Directory containing arm-none-eabi tools')
    parser.add_argument('--expected-ivb', type=Path,
                        help='Also require byte-for-byte reproduction of this published IVB')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        report = check(args.build.resolve(), args.toolchain.resolve(), args.expected_ivb)
    except Exception as exc:
        report = dict(status='FAIL_R30_LINKED_ARM', error=str(exc), physical_hardware=False,
                      serial_opened=False, firmware_flashed=False)
        args.output.write_text(json.dumps(report, indent=2) + '\n')
        raise
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
