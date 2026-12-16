"""Reproduce the 26 selector sprites directly from Inventure 1.6.1 r0323."""
import hashlib
import sys
import zlib
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

SHA = '9b980ba04531fac4425b77a23969076d24d8f25629fc2a501ac05d262c142268'


def selectors(binary):
    if hashlib.sha256(binary).hexdigest() != SHA:
        raise ValueError('Expected the Inventure application 1.6.1 r0323')
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    cpu.mem_map(0x08010000, 0x30000)
    cpu.mem_write(0x08010000, binary)
    cpu.mem_map(0x20000000, 0x20000)
    # SRAM framebuffer drawing runs in the original CPU code. Skip only
    # dirty-region notification and the final physical display transfer.
    def skip(device, address, size, unused):
        device.reg_write(UC_ARM_REG_PC, device.reg_read(UC_ARM_REG_LR))
    for address in (0x0801AFEC, 0x0801B498):
        cpu.hook_add(UC_HOOK_CODE, skip, begin=address, end=address)
    result = bytearray()
    for draw in (0x0801821C, 0x080182D8):
        for line in range(-6, 7):
            cpu.mem_write(0x200057C0, bytes(8192))
            cpu.reg_write(UC_ARM_REG_R0, line & 0xFFFFFFFF)
            cpu.reg_write(UC_ARM_REG_SP, 0x2001F000)
            cpu.reg_write(UC_ARM_REG_LR, 0x0803F001)
            cpu.emu_start(draw | 1, 0x0803F000, count=2000000)
            if cpu.reg_read(UC_ARM_REG_PC) != 0x0803F000:
                raise RuntimeError('Selector did not return')
            # Native framebuffer is column-major, two four-bit pixels per byte.
            frame = cpu.mem_read(0x200057C0, 8192)
            if any(frame[:6144]) or not any(frame[6144:]):
                raise ValueError('Unexpected selector bounds')
            result.extend(frame[6144:])
    return zlib.compress(result, 9)


if __name__ == '__main__':
    source, output = map(Path, sys.argv[1:])
    output.write_bytes(selectors(source.read_bytes()))
