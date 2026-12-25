#!/usr/bin/env bash
# Repair the original W2 ext4 root from an independently booted Linux host.
set -euo pipefail
umask 077
UUID='d991d2d5-bbdb-4743-8eee-a8ff50db1bce'
[[ $(uname -s) == Linux && $EUID == 0 ]] || { echo 'Uruchom przez sudo na działającym Armbianie, z kartą W2 w czytniku USB.' >&2; exit 1; }
for tool in blkid lsblk findmnt blockdev e2fsck mount umount python3; do
    command -v "$tool" >/dev/null || { echo "Brak narzędzia $tool" >&2; exit 1; }
done
mapfile -t candidates < <(blkid -c /dev/null -t "UUID=$UUID" -o device)
[[ ${#candidates[@]} == 1 ]] || { echo "Nie rozpoznano jednoznacznie oryginalnej karty W2 (UUID $UUID)." >&2; exit 1; }
DEV=$(readlink -f "${candidates[0]}")
[[ -b "$DEV" && $(lsblk -dnro TYPE "$DEV") == part ]] || { echo 'W2 nie jest partycją urządzenia blokowego.' >&2; exit 1; }
[[ $(blkid -c /dev/null -s TYPE -o value "$DEV") == ext4 ]] || { echo 'W2 system plików nie jest ext4.' >&2; exit 1; }
ROOT_MM=$(findmnt -nro MAJ:MIN /)
[[ -b "/dev/block/$ROOT_MM" ]] || { echo 'Nie ustalono fizycznego urządzenia systemu gospodarza.' >&2; exit 1; }
ROOT_DISKS=$(lsblk -snro MAJ:MIN "/dev/block/$ROOT_MM")
W2_DISKS=$(lsblk -snro MAJ:MIN "$DEV")
while IFS= read -r mm; do
    if grep -Fxq "$mm" <<<"$ROOT_DISKS"; then
        echo 'ODMOWA: karta W2 należy do aktualnie uruchomionego dysku systemowego.' >&2; exit 1
    fi
done <<<"$W2_DISKS"
if [[ -n $(lsblk -nro MOUNTPOINTS "$DEV" | sed '/^[[:space:]]*$/d') ]] || findmnt -rn -S "$DEV" >/dev/null; then
    echo "Partycja $DEV jest zamontowana. Odmontuj ją; naprawa wymaga niezamontowanego ext4." >&2; exit 1
fi
[[ $(blockdev --getro "$DEV") == 0 ]] || { echo 'Urządzenie blokowe zgłasza blokadę zapisu. Sprawdź LOCK adaptera/czytnik; nie wymuszam zapisu.' >&2; exit 1; }

REPAIR_BASE=/var/tmp/inventure-w2-repair
mkdir -p "$REPAIR_BASE"
LOG=$(mktemp -d "$REPAIR_BASE/run.XXXXXXXX")
exec > >(tee "$LOG/repair.log") 2>&1
echo "W2: $DEV UUID=$UUID | log: $LOG"
lsblk -o NAME,TYPE,SIZE,FSTYPE,UUID,RO,MOUNTPOINTS "$DEV"
# Keep the original contents of blocks changed by e2fsck on the OTHER host.
# No full image is required here. -p only makes automatic corrections e2fsck
# considers safe; do not answer yes to arbitrary destructive repairs.
set +e
e2fsck -f -p -z "$LOG/repair.e2undo" "$DEV"
RC=$?
set -e
case "$RC" in
    0|1|2|3) echo "PASS e2fsck repair (status $RC)" ;;
    *) echo "Naprawa przerwana: e2fsck status $RC. Nie montuję RW. Wklej cały wynik."; exit "$RC" ;;
esac
e2fsck -f -n "$DEV"
echo 'PASS ext4 sprawdzony po naprawie.'

MP=$(mktemp -d /mnt/inventure-w2-rw.XXXXXXXX)
cleanup() { if mountpoint -q "$MP"; then umount "$MP" || true; fi; rmdir "$MP" 2>/dev/null || true; }
trap cleanup EXIT
mount -t ext4 -o rw,nosuid,nodev,noexec "$DEV" "$MP"
findmnt -nro OPTIONS --mountpoint "$MP" | tr ',' '\n' | grep -Fxq rw
python3 - "$MP" "$LOG" <<'PY'
from pathlib import Path
import os,re,shutil,sys,tempfile
root,log=map(Path,sys.argv[1:]);p=root/'etc/fstab'
if p.is_symlink() or not p.is_file():raise SystemExit('Brak zwykłego pliku fstab na W2')
body=p.read_bytes();lines=body.splitlines(keepends=True);count=0
for i,line in enumerate(lines):
    m=re.match(rb'^(\s*[^#\s]+\s+/\s+ext4\s+)([^\s#]+)(.*)$',line)
    if not m:continue
    count+=1
    opts=m.group(2).split(b',')
    if b'ro' in opts:
        opts=[b'rw' if value==b'ro' else value for value in opts]
        # A regex dot excludes the newline; preserve it explicitly.
        suffix=line[m.end():]
        lines[i]=m.group(1)+b','.join(opts)+m.group(3)+suffix
if count!=1:raise SystemExit('Nie znaleziono dokładnie jednego wpisu ext4 dla / w fstab')
updated=b''.join(lines)
if updated!=body:
    shutil.copy2(p,log/'fstab.before')
    st=p.stat()
    fd,tmp=tempfile.mkstemp(prefix='.fstab-rw-',dir=p.parent)
    with os.fdopen(fd,'wb') as out:
        out.write(updated);out.flush();os.fsync(out.fileno())
    os.chmod(tmp,st.st_mode&0o7777);os.chown(tmp,st.st_uid,st.st_gid);os.replace(tmp,p)
    print('Usunięto wyłącznie jawne ro z wpisu / w fstab.')
else:print('fstab: już zezwala na RW; zachowano oryginalne ustawienia.')
for name in ('etc/overlayroot.conf','etc/overlayroot.local.conf','etc/default/overlayroot'):
    config=root/name
    if config.is_file() and not config.is_symlink():
        for line in config.read_text(errors='replace').splitlines():
            if re.match(r'^\s*overlayroot\s*=',line) and line.split('=',1)[1].strip().strip('"\''):
                print('UWAGA: wykryto ustawienie overlayroot w '+name+'; kontrola po starcie W2 wymagana.')
PY
# Prove actual persistent write/read on W2, without touching printer files.
PROBE=$(mktemp "$MP/.inventure-rw-test.XXXXXXXX")
printf '%s\n' 'INVENTURE_W2_RW_OK' > "$PROBE"
sync -f "$PROBE"
grep -Fxq INVENTURE_W2_RW_OK "$PROBE"
rm -- "$PROBE"
sync -f "$MP"
umount "$MP"
e2fsck -f -n "$DEV"
echo 'PASS W2_EXT4_RW: naprawa, montowanie RW, zapis/odczyt i ponowna kontrola poprawne.'
echo 'Przełóż kartę do W2, uruchom Armbiana i wykonaj: findmnt -no SOURCE,FSTYPE,OPTIONS /'
