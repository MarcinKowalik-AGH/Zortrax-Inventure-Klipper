#!/usr/bin/env python3
"""Native macOS repair of the uniquely identified Inventure W2 ext4 root.
Never change printer runtime, MCU, partition table, or protective remount policy.
"""
import datetime
import errno
import os
import pathlib
import plistlib
import re
import stat
import struct
import subprocess
import sys
import uuid

EXPECTED = "d991d2d5-bbdb-4743-8eee-a8ff50db1bce"
IO_ERROR = re.compile(r"input/output error|short read|error (?:reading|writing) (?:block|inode)|"
                      r"attempt to read block.*short read|read-only file system|"
                      r"media is write protected|error writing.*superblock", re.I)


def diskutil(*args):
    return plistlib.loads(subprocess.check_output(["/usr/sbin/diskutil", *args]))


def superblock(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        # Only the first 4096 bytes; no full-card export before repair.
        buf = os.pread(fd, 4096, 0)
    finally:
        os.close(fd)
    if len(buf) != 4096:
        raise OSError(errno.EIO, f"Krótki odczyt superbloku: {path} ({len(buf)} B)")
    sb = buf[1024:2048]
    if struct.unpack_from("<H", sb, 0x38)[0] != 0xef53:
        return None
    return dict(uuid=str(uuid.UUID(bytes=sb[0x68:0x78])),
                state=struct.unpack_from("<H", sb, 0x3a)[0],
                lastcheck=struct.unpack_from("<I", sb, 0x40)[0])


def discover():
    found = []
    errors = []
    listing = diskutil("list", "-plist", "external", "physical")
    for item in listing.get("AllDisksAndPartitions", []):
        disk = item.get("DeviceIdentifier", "")
        if not re.fullmatch(r"disk[0-9]+", disk):
            continue
        di = diskutil("info", "-plist", "/dev/" + disk)
        if di.get("Internal") is not False or di.get("WholeDisk") is not True:
            continue
        for partition in item.get("Partitions", []):
            name = partition.get("DeviceIdentifier", "")
            if not re.fullmatch(re.escape(disk) + r"s[0-9]+", name):
                continue
            dev = "/dev/" + name
            try:
                sb = superblock(dev)
            except OSError as exc:
                errors.append(str(exc))
                continue
            if sb and sb["uuid"] == EXPECTED:
                found.append((disk, dev))
    if len(found) != 1:
        raise RuntimeError(f"Karta W2 nie została rozpoznana jednoznacznie po UUID {EXPECTED}; "
                           f"pasujących={len(found)}; błędy odczytu={errors}")
    return found[0]


def verify_unmounted(disk, dev):
    di = diskutil("info", "-plist", "/dev/" + disk)
    pi = diskutil("info", "-plist", dev)
    if di.get("Internal") is not False or di.get("WholeDisk") is not True:
        raise RuntimeError("Urządzenie nie jest zewnętrznym dyskiem fizycznym.")
    if pi.get("ParentWholeDisk") not in (None, disk):
        raise RuntimeError("Zmienił się dysk nadrzędny.")
    for info in (di, pi):
        if (info.get("ReadOnlyMedia") is True or info.get("MediaReadOnly") is True
                or info.get("Writable") is False):
            raise RuntimeError("Nośnik zgłasza blokadę zapisu (LOCK/nośnik uszkodzony).")
    # diskutil omits Mounted for filesystems macOS does not recognize (ext4).
    # A missing property is not evidence of a mount. Check the kernel's
    # actual list of mounted filesystems independently, and refuse on any
    # positive mount evidence or failed mount-table query.
    mount_point = pi.get("MountPoint")
    if pi.get("Mounted") not in (None, False) or (
            isinstance(mount_point, str) and mount_point.startswith("/")):
        raise RuntimeError("diskutil zgłasza zamontowaną partycję W2.")
    mounts = subprocess.check_output(["/sbin/mount"], text=True,
                                    env=dict(os.environ, LC_ALL="C", LANG="C"))
    if not mounts.strip():
        raise RuntimeError("Nie można potwierdzić systemowej listy montowań.")
    for line in mounts.splitlines():
        source = line.split(" on ", 1)[0].strip()
        if re.fullmatch(r"(?:/dev/)?r?" + re.escape(disk) + r"(?:s[0-9]+)*", source):
            raise RuntimeError("System nadal zgłasza zamontowany wolumin karty: " + line)
    if not stat.S_ISBLK(os.stat(dev).st_mode):
        raise RuntimeError("Nie jest urządzeniem blokowym.")
    sb = superblock(dev)
    if sb is None or sb["uuid"] != EXPECTED:
        raise RuntimeError("Zmieniła się tożsamość urządzenia.")
    return sb


def command(args, accepted=(0,), inspect_io=False):
    print("+", " ".join(map(str, args)), flush=True)
    proc = subprocess.Popen([str(x) for x in args], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace",
                            env=dict(os.environ, LC_ALL="C", LANG="C"))
    lines = []
    for line in proc.stdout:
        print(line, end="", flush=True)
        lines.append(line)
    code = proc.wait()
    output = "".join(lines)
    if code not in accepted:
        raise RuntimeError(f"Polecenie zakończone statusem {code}.")
    if inspect_io and IO_ERROR.search(output):
        raise RuntimeError("Wykryto błąd odczytu/zapisu nośnika; brak potwierdzenia naprawy.")
    return output


def read_config(tools, dev, name, optional=False):
    proc = subprocess.run([str(tools / "debugfs/debugfs"), "-R", "cat " + name, dev],
                          capture_output=True, text=True, errors="replace",
                          env=dict(os.environ, LC_ALL="C", LANG="C"))
    if IO_ERROR.search(proc.stderr) or IO_ERROR.search(proc.stdout):
        raise RuntimeError(f"Błąd I/O podczas czytania {name}: {proc.stderr}")
    if proc.returncode != 0:
        raise RuntimeError(f"Nie można odczytać {name}: {proc.stderr}")
    if "File not found by ext2_lookup" in proc.stderr:
        if optional:
            return ""
        raise RuntimeError(f"Brak {name}.")
    # debugfs prints a version banner even on successful reads.
    other = "\n".join(x for x in proc.stderr.splitlines() if not x.startswith("debugfs "))
    if other.strip():
        raise RuntimeError(f"debugfs {name}: {other}")
    return proc.stdout


def verify_boot(tools, dev):
    fstab = read_config(tools, dev, "/etc/fstab")
    print("Zachowany /etc/fstab:\n" + fstab, flush=True)
    roots = [s.split() for s in fstab.splitlines() if s.strip() and
             not s.lstrip().startswith("#") and len(s.split()) >= 4 and s.split()[1] == "/"]
    if len(roots) != 1 or roots[0][0].lower() != "uuid=" + EXPECTED or roots[0][2] != "ext4":
        raise RuntimeError("Nieoczekiwany wpis root w fstab; nie zmieniam go bez rozpoznania.")
    if "ro" in roots[0][3].split(","):
        raise RuntimeError("W fstab zapisano jawne ro, inne niż w zachowanym odczycie W2. "
                           "Naprawa ext4 wykonana, ale konfiguracja rozruchowa wymaga odrębnej korekty.")
    for path in ("/etc/overlayroot.conf", "/etc/overlayroot.local.conf",
                 "/etc/default/overlayroot"):
        data = read_config(tools, dev, path, optional=True)
        for line in data.splitlines():
            if re.match(r"^\s*overlayroot\s*=", line) and line.split("=", 1)[1].strip().strip("\"'"):
                raise RuntimeError(f"Wykryto aktywny overlayroot w {path}.")
    for path in ("/boot/armbianEnv.txt", "/boot/extlinux/extlinux.conf", "/boot/cmdline.txt"):
        data = read_config(tools, dev, path, optional=True)
        if re.search(r"(?:^|\s)rootflags=[^\s]*\bro\b", data, re.M):
            raise RuntimeError(f"Wykryto rootflags=ro w {path}.")
    print("PASS ROOT_CONFIG_RW: fstab dopuszcza rw; zachowano errors=remount-ro.")


def repair_filesystem(tools, dev, run_dir, identity_check):
    fsck = tools / "e2fsck/e2fsck"
    before = identity_check()
    print("Przed naprawą:", before, flush=True)
    # e2undo records original blocks on the Mac; no image of the whole SD.
    command([fsck, "-f", "-p", "-z", run_dir / "repair.e2undo", dev],
            accepted=(0, 1, 2, 3), inspect_io=True)
    after = identity_check()
    command([fsck, "-f", "-n", dev], inspect_io=True)
    verify_boot(tools, dev)
    after = identity_check()
    if not (after["state"] & 1) or after["state"] & 2:
        raise RuntimeError("Superblok nadal nie potwierdza czystego ext4.")
    print("Po naprawie:", after)
    if after["lastcheck"] > before["lastcheck"]:
        print("PASS EXT4_WRITE_VERIFIED: zapis nowego znacznika kontroli w superbloku.")
    else:
        print("UWAGA: znacznik lastcheck nie zmienił się; e2fsck przeszedł, lecz brak niezależnego dowodu zapisu.")
    print("PASS W2_EXT4_CLEAN: fsck i kontrola konfiguracji root zakończone poprawnie.")
    print("macOS nie montuje natywnie ext4. Faktyczne linuxowe montowanie / jako rw "
          "można potwierdzić dopiero po uruchomieniu W2.")
    print(f"Log i kopia zmienionych bloków: {run_dir}")


def main():
    if sys.platform != "darwin" or os.geteuid() != 0:
        raise RuntimeError("Uruchom na Macu przez dostarczony skrypt.")
    tools, run_dir = map(pathlib.Path, sys.argv[1:3])
    disk, dev = discover()
    print(f"Rozpoznano oryginalną kartę Inventure W2: {dev} UUID={EXPECTED}", flush=True)
    # Never force unmount. If already unmounted, diskutil may succeed or return an
    # informative error; fail closed if the target partition is still mounted.
    subprocess.run(["/usr/sbin/diskutil", "unmountDisk", "/dev/" + disk], check=True)
    verify_unmounted(disk, dev)
    print("PASS UNMOUNTED: diskutil i systemowa lista montowań potwierdzają bezpieczny dostęp.", flush=True)
    fd = os.open(dev, os.O_RDWR | getattr(os, "O_EXCL", 0))
    os.close(fd)
    repair_filesystem(tools, dev, run_dir, lambda: verify_unmounted(disk, dev))
    print("Karta W2 pozostaje w czytniku Maca, odmontowana. MCU i pliki Klippera nie były modyfikowane.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"STOP: {type(exc).__name__}: {exc}", flush=True, file=sys.stderr)
        sys.exit(1)
