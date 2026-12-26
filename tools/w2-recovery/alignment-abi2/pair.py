"""Build only the published OEM alignment ABI 2 delta on the recovered W3 host."""
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PREP = HERE.parent / 'alignment-preparation'
sys.path.insert(0, str(PREP))
import apply as prep

HOST, XY = prep.HOST, prep.XY
AFTER = '5f114f969814b33fff5410afb19915e641f8ba6665cc811525d8c616e3c85d2b'
VERSION = {1: prep.recovery.MCU_VERSION,
           2: 'RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-261eadb32c53'}


def update(host):
    if prep.digest(host) != prep.NEW[HOST]:
        raise ValueError('Wymagany moduł W3 z 1ce081f7 (ADC, SERVICE, retrakcja i przetarcie).')
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / HOST
        path.write_bytes(host)
        subprocess.run(['git', 'apply', '--no-index', str(HERE / 'host.patch')],
                       cwd=work, check=True, timeout=30)
        data = path.read_bytes()
    if prep.digest(data) != AFTER:
        raise ValueError('Niezgodna suma modułu ABI 2')
    compile(data, HOST, 'exec')
    return data
