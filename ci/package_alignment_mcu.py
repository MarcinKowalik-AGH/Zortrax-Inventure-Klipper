"""Package the independently validated alignment-stage MCU for InventureBoot 1.7."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def package(build, verification, destination, commit):
    if not re.fullmatch('[a-f0-9]{40}', commit):
        raise ValueError('Expected full source SHA')
    board = json.loads((build/'klipper.dict').read_text())
    image = (build/'INVENTUR.IVB').read_bytes()
    report = json.loads(verification.read_text())
    digest = sha256(image).hexdigest()
    if (board['config'].get('INVENTURE_ALIGNMENT_STAGES_ABI') != 2
            or report['status'] != 'PASS_R30_LINKED_ARM'
            or report['ivb_sha256'] != digest):
        raise ValueError('Expected the verified alignment image')
    instructions = f"""Zortrax Inventure V9, InventureBoot 1.7, host {commit}
MCU: {board['version']}
SHA-256 INVENTUR.IVB: {digest}

1. Na bezczynnej drukarce z wyłączonym grzaniem sprawdź kopię konfiguracji i odczyt
   INVENTURE_NOZZLE_OFFSETS. Najpierw zainstaluj host z podanego commitu.
2. Rozpakuj ZIP. Sprawdź obraz poleceniem sha256sum -c SHA256SUMS.
3. Skopiuj INVENTUR.IVB do głównego katalogu karty SD FAT32. Użyj aktualizacji
   aplikacji w istniejącym InventureBoot 1.7. Pozostaw zasilanie do końca zapisu.
4. Po uruchomieniu sprawdź Ready, INVENTURE_VERSION (alignment_stages_abi=2)
   i INVENTURE_NOZZLE_OFFSETS. Porównaj rewizję oraz XYZ/PAD z kopią.
5. Próbę Nozzle alignment zacznij z czystą tacką i dwoma załadowanymi filamentami.
   Wynik wzorca wybiera operator. Potwierdzenie prawej linii zatwierdza parę XY.
Powrót do poprzedniego obrazu OEM: wydanie inventure-r30-oem-alignment-20261216, ABI 1,
host c75beb0effa178dae4359543496e78ee5589e2dc. SHA-256 poprzedniego INVENTUR.IVB:
ba9a3becf74327b1aaff86a9a6409ca27166ba7ee79283eac27da4fb01bfe144
"""
    destination.mkdir(parents=True, exist_ok=True)
    target = destination/'INVENTURE_R30_OEM_ALIGNMENT.zip'
    with ZipFile(target, 'w') as archive:
        for name, data in [('INVENTUR.IVB', image), ('SHA256SUMS', (digest+'  INVENTUR.IVB\n').encode()),
                           ('INSTRUKCJA.txt', instructions.encode()), ('ARM_VALIDATION.json', verification.read_bytes())]:
            file = ZipInfo(name)
            file.compress_type = ZIP_DEFLATED
            archive.writestr(file, data)
    with ZipFile(target) as archive:
        assert archive.testzip() is None and archive.read('INVENTUR.IVB') == image
    (destination/'SHA256SUMS').write_text(sha256(target.read_bytes()).hexdigest()+'  '+target.name+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'verification', 'destination'):
        parser.add_argument(name, type=Path)
    parser.add_argument('commit')
    args = parser.parse_args()
    package(args.build, args.verification, args.destination, args.commit)
