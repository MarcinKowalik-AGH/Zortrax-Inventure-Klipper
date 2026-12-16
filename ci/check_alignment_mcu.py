"""Run guarded OEM alignment service cases on the actual optional MCU overlay."""
from pathlib import Path
import shutil
import subprocess
import tempfile

from apply_inventure_xy_step_r30 import ROOT, install_oem_alignment


def main():
    board = ROOT/'service_mcu/control_r6'
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        for directory in ('TESTS', 'SOURCE_MCU'):
            shutil.copytree(board/directory, work/directory)
        install_oem_alignment(work/'SOURCE_MCU')
        test = work/'TESTS/test_z_home.c'
        original = test.read_text()
        assert original.count('int main(void)') == 1
        test.write_text(original.replace('int main(void)', 'static int original_tests(void)')
                        + (ROOT/'ci/test_alignment_stage_mcu.c').read_text())
        includes = ('TESTS/mock', 'SOURCE_MCU', 'TESTS/support', 'TESTS',
                    ROOT/'mcu', ROOT/'tests/mcu/mock')
        subprocess.run(['gcc', '-std=c11', '-O2', '-Wno-pointer-to-int-cast',
                        *['-I'+str(p) for p in includes], str(test), '-o', 'stage-test'],
                       cwd=work, check=True)
        subprocess.run([str(work/'stage-test')], cwd=work, check=True)


if __name__ == '__main__':
    main()
