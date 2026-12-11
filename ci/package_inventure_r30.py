#!/usr/bin/env python3
"""Package the committed R30 updater and an already verified Fluidd build.

The source bundle retains Git history required by the pinned R38.6 bootstrap.
It can be checked and unpacked without access to GitHub or the printer.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import fluidd_web
import inventure_bootstrap


UPDATER = '''#!/usr/bin/env python3
"""Verify the supplied R30 package, then update an existing Inventure host."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def run(*args, **kwargs):
    return subprocess.run(list(args), check=True, **kwargs)


def check_package(root):
    for line in (root / "SHA256SUMS").read_text(encoding="ascii").splitlines():
        digest, name = line.split("  ", 1)
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
            raise ValueError("Invalid package path: " + name)
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Package checksum mismatch: " + name)
    manifest = json.loads((root / "release.json").read_text())
    with TemporaryDirectory(prefix="inventure-bundle-check-") as temporary:
        run("git", "init", "--quiet", temporary)
        run("git", "-C", temporary, "bundle", "verify", str(root / "source.bundle"))
    heads = subprocess.check_output(
        ["git", "bundle", "list-heads", str(root / "source.bundle")], text=True)
    if (manifest["source_sha"] + " HEAD") not in heads.splitlines():
        raise ValueError("Bundle does not contain the recorded source commit")
    print("PASS: package integrity and complete Git bundle " + manifest["source_sha"], flush=True)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="Check the package without installing")
    parser.add_argument("--prepare-only", action="store_true", help="Check and unpack source without contacting the printer")
    parser.add_argument("--source-directory", type=Path, help="New source checkout directory")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    manifest = check_package(root)
    if args.verify_only:
        return
    if not args.prepare_only and sys.platform != "linux":
        raise ValueError("Run this update on the printer's Linux host")
    source = (args.source_directory or Path.home() / (
        "inventure-r30-validated-" + manifest["source_sha"][:12])).expanduser().resolve()
    if source.exists():
        head = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
        dirty = subprocess.check_output(["git", "-C", str(source), "status", "--porcelain"], text=True)
        if head != manifest["source_sha"] or dirty:
            raise ValueError("Existing source directory differs; choose a new --source-directory")
    else:
        source.mkdir(parents=True, exist_ok=False)
        run("git", "init", "--quiet", str(source))
        run("git", "-C", str(source), "fetch", "--quiet", str(root / "source.bundle"), "HEAD")
        run("git", "-C", str(source), "checkout", "--quiet", "--detach", manifest["source_sha"])
        run("git", "-C", str(source), "remote", "add", "origin", manifest["repository_url"])
    print("Source: " + str(source), flush=True)
    if args.prepare_only:
        return
    run(sys.executable, str(source / "trial/install.py"), "--apply", "--rfid",
        "--fluidd-zip", str(root / manifest["fluidd_archive"]), cwd=source)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("Inventure update stopped: " + str(exc), file=sys.stderr)
        sys.exit(1)
'''


def archive(files, destination, prefix=''):
    with ZipFile(destination, 'w') as bundle:
        for name, data in sorted(files.items()):
            entry = ZipInfo(prefix + name, (2026, 12, 10, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            bundle.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(destination) as bundle:
        if bundle.testzip() is not None:
            raise ValueError('Package ZIP verification failed')


def package(output, fluidd_dist):
    git = ['git', '-C', str(ROOT)]
    if subprocess.check_output([*git, 'status', '--porcelain'], text=True).strip():
        raise ValueError('Commit all source changes before packaging')
    source_sha = subprocess.check_output([*git, 'rev-parse', 'HEAD'], text=True).strip()
    source_tree = subprocess.check_output([*git, 'rev-parse', 'HEAD^{tree}'], text=True).strip()
    subprocess.run([*git, 'merge-base', '--is-ancestor', inventure_bootstrap.SOURCE_COMMIT,
                    source_sha], check=True)
    # Validate exactly the source input set required on the receiving host.
    inventure_bootstrap._source_files(ROOT)
    marker = (fluidd_dist / fluidd_web.MARKER).read_text().strip()
    if marker != fluidd_web.R30_TOOL_TAG or not fluidd_web.is_fluidd(fluidd_dist):
        raise ValueError('Use the verified compiled R30 Fluidd directory')
    web = {p.relative_to(fluidd_dist).as_posix(): p.read_bytes()
           for p in sorted(fluidd_dist.rglob('*')) if p.is_file()}
    if any(p.is_symlink() for p in fluidd_dist.rglob('*')):
        raise ValueError('Fluidd input contains a symlink')
    if not {'index.html', 'sw.js', 'manifest.webmanifest'}.issubset(web):
        raise ValueError('Incomplete Fluidd input')
    manifest = dict(source_sha=source_sha, source_tree=source_tree,
                    repository_url='https://github.com/MarcinKowalik-AGH/Zortrax-Inventure-Klipper.git',
                    bootstrap_commit=inventure_bootstrap.SOURCE_COMMIT,
                    fluidd_archive=fluidd_web.R30_TOOL_ASSET,
                    fluidd_overlay_commit=fluidd_web.R30_STOCK_COMMIT,
                    fluidd_files={name: sha256(data).hexdigest() for name, data in web.items()},
                    compatible_mcu='RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-bea330f4a73c',
                    compatible_ivb_sha256='d47b4b5ce5fbb46150d4b4df5c1ca2d41b34d838cea131dd9e10d99b9b6f9c88',
                    flashes_mcu=False, physical_hardware_tested=False)
    readme = f'''# Inventure R30 — aktualizacja z 10 grudnia 2026

Kod: {source_sha}

Paczka zawiera kompletny kod z historią wymaganą przez instalator oraz dopasowany
Fluidd. Służy do aktualizacji istniejącej instalacji R30 na Orange Pi.
Zachowuje aktywne pliki konfiguracji, PID i dane kalibracji. Instalator przygotowuje
i sprawdza nowy runtime przed przełączeniem usługi oraz sprawdza Ready po zmianie.

## Uruchomienie na Orange Pi

1. Zakończ lub anuluj bieżące zadanie. Ustaw cele temperatur na 0.
2. Po przerwanym serwisie sprawdź montaż dyszy i osłony. Potwierdź montaż w Hotend maintenance, jeśli menu o to prosi. Dopiero wtedy wykonaj FIRMWARE_RESTART w konsoli Fluidd i poczekaj na Ready.
3. Rozpakuj ZIP na Orange Pi, otwórz jego katalog i uruchom:

    python3 UPDATE.py

4. Po komunikacie Ready odśwież Fluidd. Odczytaj INVENTURE_VERSION.

Sprawdzenie samej paczki: python3 UPDATE.py --verify-only

Przygotowanie samego kodu: python3 UPDATE.py --prepare-only

Aktualizator korzysta z istniejącego środowiska R30 i systemowego polecenia git.
Nie instaluje systemu operacyjnego, nie uruchamia ruchu ani grzania i nie wgrywa MCU.
MCU widoczne w ostatnim przesłanym logu: {manifest['compatible_mcu']}.

Pełny opis zmian i granic weryfikacji:
docs/INVENTURE_FIELD_REPAIR_2026-12-10.md w przygotowanym katalogu źródeł.

Testy programowe i odtworzenie stanów z logów nie są potwierdzeniem fizycznego
przepływu filamentu. Pozostawione w logach zatrzymania transportu z zerowymi
impulsami P wymagają sprawdzenia drożności i rzeczywistego transportu na urządzeniu.
'''
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix='inventure-r30-package-') as name:
        temporary = Path(name)
        source_bundle = temporary / 'source.bundle'
        subprocess.run([*git, 'bundle', 'create', str(source_bundle), 'HEAD'], check=True)
        web_archive = temporary / fluidd_web.R30_TOOL_ASSET
        archive(web, web_archive)
        files = {'source.bundle': source_bundle.read_bytes(),
                 fluidd_web.R30_TOOL_ASSET: web_archive.read_bytes(),
                 'UPDATE.py': UPDATER.encode(), 'README_PL.md': readme.encode(),
                 'release.json': (json.dumps(manifest, indent=2, sort_keys=True)+'\n').encode()}
        files['SHA256SUMS'] = ''.join(f'{sha256(data).hexdigest()}  {file}\n'
                                    for file, data in sorted(files.items())).encode('ascii')
        archive(files, output, prefix='INVENTURE_R30_20261210/')
    receipt = dict(file=output.name, bytes=output.stat().st_size,
                   sha256=sha256(output.read_bytes()).hexdigest(), source_sha=source_sha)
    output.with_suffix('.json').write_text(json.dumps(receipt, indent=2)+'\n')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--fluidd-dist', type=Path, required=True)
    args = parser.parse_args()
    package(args.output, args.fluidd_dist.expanduser().resolve(strict=True))
