"""Run ABI 1 and ABI 2 against the same three W3 T0 checkpoints."""
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def run(abi):
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        for directory in ('TESTS', 'SOURCE_MCU'):
            shutil.copytree(ROOT/'service_mcu/control_r6'/directory, work/directory)
        patches = [ROOT/'ci/oem-alignment-mcu.patch']
        if abi == 2:
            patches.append(HERE/'mcu.patch')
        for patch in patches:
            subprocess.run(['git', 'apply', '--no-index', '--whitespace=error-all', str(patch)],
                           cwd=work/'SOURCE_MCU', check=True)
        test = work/'TESTS/test_z_home.c'
        stage = (HERE if abi == 2 else ROOT/'ci')/'test_alignment_stage_mcu.c'
        test.write_text(test.read_text().replace('int main(void)', 'static int original_tests(void)')
                        + stage.read_text().replace('int main(void)', 'static int stage_tests(void)')
                        + (HERE/'test_counter.c').read_text())
        includes = ('TESTS/mock', 'SOURCE_MCU', 'TESTS/support', 'TESTS',
                    ROOT/'mcu', ROOT/'tests/mcu/mock')
        subprocess.run(['gcc', '-std=c11', '-O2', '-Wno-pointer-to-int-cast', '-DABI='+str(abi),
                        *['-I'+str(p) for p in includes], str(test), '-o', 'counter'],
                       cwd=work, check=True)
        subprocess.run([str(work/'counter')], cwd=work, check=True, timeout=30)


if __name__ == '__main__':
    run(1)
    run(2)
