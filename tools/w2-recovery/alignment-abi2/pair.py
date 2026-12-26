"""Prepare the independent OEM pattern on the recovered W3 ABI 2 host."""
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PREP = HERE.parent / 'alignment-preparation'
sys.path.insert(0, str(PREP))
import apply as prep

HOST, XY = prep.HOST, prep.XY
ABI2_ORIGINAL = '5f114f969814b33fff5410afb19915e641f8ba6665cc811525d8c616e3c85d2b'
AFTER = '57fe96c424db56d37f86fbf95e94d119bd2ac803f7ff0ff909a37838d4e0f8b2'
VERSION = {1: prep.recovery.MCU_VERSION,
           2: 'RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-261eadb32c53'}


def update(host):
    current = prep.digest(host)
    if current == AFTER:
        return host
    if current not in (ABI2_ORIGINAL, prep.NEW[HOST]):
        raise ValueError('Wymagany moduł W3 z 1ce081f7 (ADC, SERVICE, retrakcja i przetarcie).')
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / HOST
        path.write_bytes(host)
        if current == prep.NEW[HOST]:
            subprocess.run(['git', 'apply', '--no-index', str(HERE / 'host.patch')],
                           cwd=work, check=True, timeout=30)
        if prep.digest(path.read_bytes()) != ABI2_ORIGINAL:
            raise ValueError('Niezgodny moduł bazowy ABI 2')
        subprocess.run(['git', 'apply', '--no-index', str(HERE / 'independent.patch')],
                       cwd=work, check=True, timeout=30)
        data = path.read_bytes()
    if prep.digest(data) != AFTER:
        raise ValueError('Niezgodna suma modułu ABI 2')
    compile(data, HOST, 'exec')
    return data
