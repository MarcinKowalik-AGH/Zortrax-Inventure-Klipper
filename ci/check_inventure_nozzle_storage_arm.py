"""Run the linked R30 nozzle and factory storage admission checks on Cortex-M3."""
import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_MEM_WRITE, UC_PROT_NONE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_SP

from check_inventure_uart_window_r27 import Image


def inspect(image, flash_kib, *, otp=True, device=0x411, reserved=False):
    cpu = image.cpu()
    cpu.mem_map(0x1fff7000, 0x1000)
    cpu.mem_write(0x1fff7800, b'\xff' * 0x230)
    if otp:
        # OEM scans down through locked blocks, then reads above the boundary.
        cpu.mem_write(0x1fff7a00, b'\xff' + b'\0' * 15)
        cpu.mem_write(0x1fff7820, b'\x11\x22\x33\x44\xe1')
    cpu.mem_write(0x1fff7a10, struct.pack('<III', 1, 2, 3))
    cpu.mem_write(0x1fff7a22, struct.pack('<H', flash_kib))
    cpu.mem_write(0xe0042000, struct.pack('<I', 0x20000000 | device))
    cpu.mem_write(0x08008000, b'\xff' * 0x8000)
    raw = struct.pack('<HHHHI', 0x8888, 0xffff, 0, 4, 12345)
    if reserved:
        raw += struct.pack('<HHH', 23, 2, 0x1234)
    cpu.mem_write(0x08008000, raw)
    if flash_kib == 1024:
        cpu.mem_write(0x080e0000, b'\xff' * 0x20000)
    else:
        # A field model makes the high memory unavailable, including for reads.
        cpu.mem_protect(0x08040000, 0xc0000, UC_PROT_NONE)
    writes = []
    cpu.hook_add(UC_HOOK_MEM_WRITE, lambda _, __, address, *args: writes.append(address),
                 begin=0x08000000, end=0x080fffff)
    stop = 0x0803f000

    def call(name):
        cpu.reg_write(UC_ARM_REG_SP, 0x2001f800)
        cpu.reg_write(UC_ARM_REG_LR, stop | 1)
        cpu.emu_start(image.symbols[name][0] | 1, stop, count=2000000)

    call('nozzle_offsets_init')
    status_read = bytes(cpu.mem_read(*image.symbols['offset_storage']))[0]
    assert not writes, writes
    return status_read


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous', type=Path)
    parser.add_argument('candidate', type=Path)
    args = parser.parse_args()
    older, current = [Image(path, 'arm-none-eabi-nm') for path in (args.previous, args.candidate)]
    assert inspect(older, 256) == 7
    assert inspect(current, 256) == 0
    assert inspect(current, 256, reserved=True) == 10
    assert inspect(current, 256, otp=False) == 6
    assert inspect(current, 256, device=0x413) == 7
    assert inspect(current, 1024) == 0
    flash_address = current.symbols['info_flash_hw'][0]
    assert 0x20000000 <= flash_address < 0x20020000
    print('PASS linked R30: reproduced 7 at 256 KiB, fixed admission, OTP and slot conflicts, legacy 1 MiB, SRAM writer')
