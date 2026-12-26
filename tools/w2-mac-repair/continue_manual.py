#!/usr/bin/env python3
"""Resume W2 ext4 repair interactively after e2fsck preen status 4."""
import datetime
import os
import pathlib
import subprocess
import sys
import repair_w2_mac_v2 as w2

def main():
    if sys.platform != "darwin" or os.geteuid() != 0:
        raise RuntimeError("Uruchom na Macu przez sudo.")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("Wymagany terminal interaktywny, bez przekierowania wejścia/wyjścia.")
    tools, run = map(pathlib.Path, sys.argv[1:3])
    disk, dev = w2.discover()
    print(f"W2: {dev} UUID={w2.EXPECTED}", flush=True)
    subprocess.run(["/usr/sbin/diskutil", "unmountDisk", "/dev/" + disk], check=True)
    before = w2.verify_unmounted(disk, dev)
    print("Stan przed naprawą:", before, flush=True)
    print("Identyfikacja uszkodzonego inode 431185 (tylko odczyt):", flush=True)
    for query in ("ncheck 431185", "stat <431185>"):
        result = subprocess.run([str(tools / "debugfs/debugfs"), "-R", query, dev],
                                capture_output=True, text=True, errors="replace",
                                env=dict(os.environ, LC_ALL="C", LANG="C"))
        output = result.stdout + result.stderr
        print(output, end="\n", flush=True)
        if w2.IO_ERROR.search(output):
            raise RuntimeError("Błąd I/O podczas sprawdzania inode; naprawa przerwana.")
        if result.returncode:
            print("UWAGA: debugfs nie potwierdził identyfikacji inode.", flush=True)
    undo = run / ("repair-manual-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".e2undo")
    print("Zachowuję poprzedni plik repair.e2undo. Oddzielny undo:", undo, flush=True)
    print("Naprawa interaktywna. Nie potwierdzaj usunięcia ważnego lub nierozpoznanego pliku bez ustalenia jego ścieżki; przy niepewności przerwij Ctrl+C.", flush=True)
    w2.verify_unmounted(disk, dev)
    fsck = tools / "e2fsck/e2fsck"
    rc = subprocess.call([str(fsck), "-f", "-z", str(undo), dev],
                         env=dict(os.environ, LC_ALL="C", LANG="C"))
    if rc not in (0, 1, 2, 3):
        raise RuntimeError(f"Naprawa nie jest zakończona: e2fsck status {rc}.")
    w2.verify_unmounted(disk, dev)
    w2.command([fsck, "-f", "-n", dev], inspect_io=True)
    w2.verify_boot(tools, dev)
    after = w2.verify_unmounted(disk, dev)
    if not (after["state"] & 1) or after["state"] & 2:
        raise RuntimeError("Superblok nadal nie potwierdza czystego ext4.")
    print("Po naprawie:", after, flush=True)
    if after["lastcheck"] > before["lastcheck"] or after["state"] != before["state"]:
        print("PASS EXT4_WRITE_VERIFIED", flush=True)
    print("PASS W2_EXT4_CLEAN. Karta pozostaje odmontowana w czytniku Maca.", flush=True)
    print("Rzeczywiste montowanie RW w Armbianie będzie można potwierdzić po starcie W2.", flush=True)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nSTOP: przerwano ręczną naprawę.", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        print(f"STOP: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
