"""Reproduce the field ADC shutdown across an idle Flash stall on linked ARM."""
import argparse
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_PRIMASK,
                               UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_SP)

from check_inventure_uart_window_r27 import Image


STOP = 0x0803f000
CORE_CLOCK = 0xe0001004
ADC = 0x40012000
FLASH_SR = 0x40023c0c
AIRCR = 0xe000ed0c
TICKS_PER_MS = 120000
MASK = 0xffffffff


def set_args(cpu, args):
    cpu.reg_write(UC_ARM_REG_SP, 0x2001f800)
    cpu.reg_write(UC_ARM_REG_LR, STOP | 1)
    cpu.reg_write(UC_ARM_REG_PRIMASK, 1)
    for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                UC_ARM_REG_R3), args):
        cpu.reg_write(register, value)


def check_resume(image, epoch, stall_ms, period_ms, dummy_pending, *, fixed=True):
    cpu, symbols = image.cpu(), image.symbols

    def addr(name):
        return symbols[name][0]

    def put(address, *values):
        cpu.mem_write(address, struct.pack('<' + 'I' * len(values),
                                          *(v & MASK for v in values)))

    def get(address):
        return struct.unpack('<I', cpu.mem_read(address, 4))[0]

    adc_oid, flash_context = 0x2001d100, 0x2001d000
    next_sample = epoch + 2 * TICKS_PER_MS
    burst_start = next_sample - 9 * TICKS_PER_MS
    resumed = epoch + stall_ms * TICKS_PER_MS
    periodic, sentinel, deleted = map(addr, ('periodic_timer', 'sentinel_timer', 'deleted_timer'))
    put(periodic, sentinel, get(periodic + 4), epoch + 8 * TICKS_PER_MS)
    put(sentinel + 8, epoch + 8 * TICKS_PER_MS + 0x80000000)
    # 32-bit ARM analog_in layout: timer, burst timing, limits, and ADC pin.
    put(adc_oid, periodic, addr('analog_in_event') | 1, next_sample,
        period_ms * TICKS_PER_MS, TICKS_PER_MS, burst_start)
    cpu.mem_write(adc_oid + 24, struct.pack('<HHH', 9 * 600, 0, 40950))
    put(adc_oid + 32, ADC, 10)
    cpu.mem_write(adc_oid + 42, bytes((9, 10, 2)))
    put(ADC, 18)
    put(ADC + 0x34, 10)
    put(ADC + 0x4c, 600)
    if dummy_pending:
        put(deleted, adc_oid, get(deleted + 4), next_sample)
    put(addr('SchedStatus'), deleted if dummy_pending else adc_oid, periodic, 0)
    put(CORE_CLOCK, resumed)
    put(addr('timer_repeat_until'), resumed - 1)
    put(flash_context, 1, epoch)
    set_args(cpu, (flash_context,))
    cpu.emu_start(addr('info_end') | 1, STOP, count=10000)
    assert cpu.reg_read(UC_ARM_REG_PC) == STOP
    paused_deadline = (next_sample + stall_ms * TICKS_PER_MS) & MASK
    assert get(adc_oid + 8) == paused_deadline

    shutdown = []

    def capture(u, *_):
        shutdown.append(u.reg_read(UC_ARM_REG_R0))
        u.emu_stop()

    cpu.hook_add(UC_HOOK_CODE, capture, begin=addr('sched_shutdown'), end=addr('sched_shutdown'))

    def dispatch():
        set_args(cpu, ())
        cpu.emu_start(addr('SysTick_Handler') | 1, STOP, count=10000)
        assert shutdown or cpu.reg_read(UC_ARM_REG_PC) == STOP

    dispatch()
    if fixed:
        assert not shutdown, shutdown
        assert get(addr('SchedStatus')) == adc_oid
        assert get(adc_oid + 20) == (burst_start + stall_ms * TICKS_PER_MS) & MASK
        assert bytes(cpu.mem_read(adc_oid + 42, 1)) == b'\x09', 'ADC fired before its deadline'
    if not shutdown and get(adc_oid + 8) == paused_deadline:
        put(CORE_CLOCK, paused_deadline)
        put(addr('timer_repeat_until'), paused_deadline - 1)
        dispatch()
    if fixed:
        assert not shutdown, shutdown
        assert bytes(cpu.mem_read(adc_oid + 42, 1)) == b'\x0a'
        assert get(adc_oid + 8) == (burst_start + (stall_ms + period_ms) * TICKS_PER_MS) & MASK
    return shutdown


def check_flash_timeout(image):
    cpu = image.cpu()
    resets = []
    now = MASK - 2 * 60_000_000

    def hold_flash_busy(u, *_):
        u.mem_write(FLASH_SR, struct.pack('<I', 1 << 16))

    def advance_clock(u, *_):
        nonlocal now
        now = (now + 60_000_000) & MASK
        u.mem_write(CORE_CLOCK, struct.pack('<I', now))

    def reset(u, _, address, size, value, data):
        resets.append(value)
        u.emu_stop()

    cpu.hook_add(UC_HOOK_MEM_READ, hold_flash_busy, begin=FLASH_SR, end=FLASH_SR + 3)
    cpu.hook_add(UC_HOOK_MEM_READ, advance_clock, begin=CORE_CLOCK, end=CORE_CLOCK + 3)
    cpu.hook_add(UC_HOOK_MEM_WRITE, reset, begin=AIRCR, end=AIRCR + 3)
    set_args(cpu, (2, 0, 0, 1))
    cpu.emu_start(image.symbols['info_flash_hw'][0] | 1, STOP, count=10000)
    assert resets == [0x05fa0004], 'Flash timeout must work with TIM2 stopped'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--nm', default='arm-none-eabi-nm')
    args = parser.parse_args()
    previous, candidate = (Image(path, args.nm) for path in (args.previous, args.candidate))
    dictionary = json.loads(args.previous.with_name('klipper.dict').read_text())
    reason = dictionary['enumerations']['static_string_id']['Rescheduled timer in the past']
    assert check_resume(previous, 3_731_182_366, 512, 100, False, fixed=False) == [reason]
    cases = 0
    for epoch in (100_000_000, 0xffffe000):
        for stall_ms in (0, 40, 100, 512, 1000, 2000, 4000):
            for period_ms in (100, 1000, 5000):
                for dummy_pending in (False, True):
                    check_resume(candidate, epoch, stall_ms, period_ms, dummy_pending)
                    cases += 1
    check_flash_timeout(candidate)
    print(f'PASS linked ARM: reproduced field shutdown, {cases} ADC resume cases, SRAM timeout on DWT')
