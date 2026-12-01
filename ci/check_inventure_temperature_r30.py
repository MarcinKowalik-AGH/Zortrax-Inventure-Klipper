"""Verify the ADC register setup in the linked STM32F207 R30 firmware."""
import argparse
import struct
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP
from check_inventure_uart_window_r27 import Image, STOP


ADC1 = 0x40012000
ADC3 = 0x40012200
CCR = 0x40012304
TSVREFE = 1 << 23
SMP16 = 7 << 18
RESULT = 0x2001e000
SAMPLE_CYCLES = (3, 15, 28, 56, 84, 112, 144, 480)
THERMISTORS = ((32, ADC1, 10), (88, ADC3, 6), (33, ADC1, 11), (34, ADC1, 12),
               (4, ADC1, 4), (83, ADC3, 9), (84, ADC3, 14), (36, ADC1, 14))


def verify(image, sample_code):
    cpu = image.cpu()

    def word(address):
        return struct.unpack('<I', cpu.mem_read(address, 4))[0]

    def call(symbol, *args):
        for reg, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), args):
            cpu.reg_write(reg, value)
        cpu.reg_write(UC_ARM_REG_SP, 0x2001f800)
        cpu.reg_write(UC_ARM_REG_LR, STOP | 1)
        cpu.emu_start(image.symbols[symbol][0] | 1, STOP, count=2000)

    def setup(pin, adc, channel):
        call('gpio_adc_setup', RESULT, pin)
        assert struct.unpack('<II', cpu.mem_read(RESULT, 8)) == (adc, channel)

    for pin, adc, channel in THERMISTORS:
        setup(pin, adc, channel)
    before = tuple(word(adc + reg) for adc in (ADC1, ADC3) for reg in (12, 16))
    setup(254, ADC1, 16)
    after = tuple(word(adc + reg) for adc in (ADC1, ADC3) for reg in (12, 16))
    assert before[0] & ~SMP16 == after[0] & ~SMP16 and before[1:] == after[1:]
    assert after[0] >> 18 & 7 == sample_code and word(CCR) == TSVREFE

    # The internal ADC channel must never update the safety/cooling sensors.
    address, size = image.symbols['latest_adc']
    raw = bytes(range(size))
    cpu.mem_write(address, raw)
    call('inventure_adc_observe', ADC1, 16, 1130)
    assert cpu.mem_read(address, size) == raw
    for pin, adc, channel in THERMISTORS:
        setup(pin, adc, channel)
    assert word(ADC1 + 12) == after[0]
    return SAMPLE_CYCLES[sample_code]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--nm', default='arm-none-eabi-nm')
    args = parser.parse_args()
    before = verify(Image(args.baseline, args.nm), 4)
    after = verify(Image(args.candidate, args.nm), 7)
    # R30 APB2 is 60 MHz. The ADC common prescaler defaults to divide-by-two.
    assert before / 30 < 10 <= after / 30 and (after + 12) / 30 < 20
    print('PASS linked R30 ADC1 channel 16: %.1f -> %.1f us at 30 MHz' % (before / 30, after / 30))
    print('PASS all eight physical channels retain their ADC maps, sample times and safety data')
