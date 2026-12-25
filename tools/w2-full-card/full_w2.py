#!/usr/bin/env python3
"""Read the complete original Inventure W2 card, then export its application.

No mount, filesystem repair, journal replay, firmware access or card write.
The image stays private on the Mac; the selected ZIP is for private review.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import stat
import struct
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import read_w2 as reader

W2_UUID = 'd991d2d5-bbdb-4743-8eee-a8ff50db1bce'
MIB = 1024 * 1024
BLOCK = MIB


def sha_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for data in iter(lambda: f.read(BLOCK), b''):
            h.update(data)
    return h.hexdigest()


def owner(path):
    if os.geteuid() == 0 and 'SUDO_UID' in os.environ:
        os.chown(path, int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID']))


def atomic_json(path, data):
    temp = path.with_suffix(path.suffix + '.tmp')
    with temp.open('x') as out:
        json.dump(data, out, sort_keys=True, indent=2, ensure_ascii=True)
        out.write('\n'); out.flush(); os.fsync(out.fileno())
    owner(temp)
    os.replace(temp, path)


def locate_mac_card():
    """Require the actual W2 root UUID; never select a disk by number alone."""
    disks = reader.partitions(reader.diskutil('list', '-plist', 'external', 'physical'))
    matches = []
    for meta in disks:
        try:
            with reader.ReadOnlyDisk(meta['raw'], meta['size']) as f:
                f.seek(1080)
                if f.read(2) != b'\x53\xef':
                    continue
                fs = reader.ExtFS(f)
                if str(fs.uuid).lower() == W2_UUID:
                    matches.append(meta)
        except Exception as exc:
            print('Pominięto partycję %s: %s: %s' % (meta['partition'],type(exc).__name__,exc),flush=True)
    if len(matches) != 1:
        raise ValueError('Wymagana dokładnie jedna zewnętrzna karta W2 z UUID '+W2_UUID+'.')
    root = matches[0]
    name = root['device']
    disk = reader.diskutil('info','-plist','/dev/'+name)
    if disk.get('Internal') is not False or disk.get('WholeDisk') is not True:
        raise ValueError('W2 nie jest zewnętrznym całym urządzeniem')
    # Do not forcibly unmount or modify any source filesystem. The Linux
    # partition normally is not mounted by macOS, as on the original reader.
    mounted = [m['partition'] for m in disks if m['device']==name and m['mounted']]
    if mounted:
        raise ValueError('Odmontuj partycje tej karty w Narzędziu dyskowym: '+', '.join(mounted))
    size = int(disk.get('DiskSize') or disk.get('TotalSize') or 0)
    sector = int(disk.get('DeviceBlockSize') or 512)
    if size < root['size'] or sector not in (512,4096) or size % sector:
        raise ValueError('Nieprawidłowy rozmiar urządzenia W2')
    return '/dev/r'+name, size, sector, root


def copy_whole(source, size, output):
    """Read every source sector. No zero filling of failed reads."""
    if shutil.disk_usage(output.parent).free < size + 512 * MIB:
        raise OSError('Za mało wolnego miejsca na pełny obraz. Potrzeba %.2f GiB.' % ((size+512*MIB)/2**30))
    partial = output.with_suffix('.img.partial')
    h = hashlib.sha256(); copied = 0; last = 0.; zero = bytes(BLOCK)
    fd = os.open(source, os.O_RDONLY)
    try:
        with partial.open('xb') as dest:
            owner(partial)
            while copied < size:
                count = min(BLOCK, size-copied)
                data = os.pread(fd,count,copied)
                if len(data) != count:
                    raise OSError('Niepełny odczyt karty na bajcie %d (%d/%d)' % (copied,len(data),count))
                h.update(data)
                # Preserve zeros exactly while allowing sparse storage on APFS.
                if data == zero[:count]:
                    dest.seek(count,os.SEEK_CUR)
                else:
                    dest.write(data)
                copied += count
                if time.monotonic()-last>=4 or copied==size:
                    print('Obraz: %.2f / %.2f GiB (%.1f%%)' % (copied/2**30,size/2**30,100*copied/size),flush=True)
                    last=time.monotonic()
            dest.truncate(size); dest.flush(); os.fsync(dest.fileno())
    finally:
        os.close(fd)
    print('Sprawdzam SHA-256 całego zapisanego obrazu...',flush=True)
    expected=h.hexdigest()
    if partial.stat().st_size != size or sha_file(partial)!=expected:
        raise OSError('Weryfikacja zapisanego obrazu nie powiodła się')
    if output.exists():
        raise FileExistsError(output)
    os.rename(partial,output)
    return expected


class ImageSlice(io.RawIOBase):
    def __init__(self,image,start,size):
        self.file=image.open('rb');self.start=start;self.size=size;self.pos=0
    def readable(self):return True
    def seekable(self):return True
    def tell(self):return self.pos
    def seek(self,offset,whence=0):
        pos=offset if whence==0 else self.pos+offset if whence==1 else self.size+offset
        if pos<0:raise ValueError('Negative image seek')
        self.pos=pos;return pos
    def read(self,n=-1):
        remain=max(0,self.size-self.pos)
        n=remain if n is None or n<0 else min(n,remain)
        self.file.seek(self.start+self.pos)
        data=self.file.read(n)
        if len(data)!=n:raise OSError('Short read from verified image')
        self.pos+=len(data);return data
    def readinto(self,b):
        data=self.read(len(b));b[:len(data)]=data;return len(data)
    def close(self):
        if not self.closed:self.file.close()
        super().close()


def image_ranges(image,sector):
    """MBR primary/extended and GPT partitions; also accept a bare ext4 image."""
    size=image.stat().st_size
    def valid(start,length):
        return start>=0 and length>2048 and start+length<=size
    with image.open('rb') as f:
        f.seek(1080)
        if f.read(2)==b'\x53\xef':return [(0,size)]
        f.seek(sector);header=f.read(sector)
        if header[:8]==b'EFI PART':
            lba,count,entry_size=struct.unpack_from('<QII',header,72)
            if not 0<count<=16384 or not 128<=entry_size<=4096 or lba*sector+count*entry_size>size:
                raise ValueError('Invalid GPT')
            f.seek(lba*sector); entries=f.read(count*entry_size);result=[]
            for i in range(count):
                e=entries[i*entry_size:(i+1)*entry_size]
                if e[:16]==b'\0'*16:continue
                a,b=struct.unpack_from('<QQ',e,32)
                start,length=a*sector,(b-a+1)*sector
                if not valid(start,length):raise ValueError('Invalid GPT partition range')
                result.append((start,length))
            return result
        def table(at):
            f.seek(at*sector);s=f.read(512)
            if len(s)!=512 or s[510:512]!=b'\x55\xaa':raise ValueError('Invalid MBR')
            return [(s[o+4],*struct.unpack_from('<II',s,o+8)) for o in range(446,510,16)]
        result=[];extended={5,15,0x85}
        for kind,start,count in table(0):
            if not kind or not count:continue
            if kind in extended:
                base=start;current=start;seen=set()
                while current not in seen:
                    seen.add(current);next_lba=None
                    for typ,s,n in table(current):
                        if not typ or not n:continue
                        if typ in extended:next_lba=base+s
                        elif valid((current+s)*sector,n*sector):result.append(((current+s)*sector,n*sector))
                        else:raise ValueError('Invalid extended partition range')
                    if next_lba is None:break
                    current=next_lba
                else:raise ValueError('Extended partition cycle')
            elif valid(start*sector,count*sector):result.append((start*sector,count*sector))
            else:raise ValueError('Invalid MBR partition range')
        return result


def open_image(image,sector,uuid):
    volumes=[]; streams=[]
    try:
        for i,(start,length) in enumerate(image_ranges(image,sector),1):
            stream=ImageSlice(image,start,length);streams.append(stream)
            stream.seek(1080)
            if stream.read(2)!=b'\x53\xef':continue
            fs=reader.ExtFS(stream)
            volumes.append((fs,{'device':image.name,'partition':'image-part-%d'%i,'offset':start,'size':length}))
        matches=[(fs,meta) for fs,meta in volumes if str(fs.uuid).lower()==uuid.lower()]
        if len(matches)!=1:raise ValueError('Pełny obraz nie zawiera jednoznacznego UUID W2')
        fs,meta=matches[0]
        card=reader.Card(fs,[f for f,_ in volumes],meta)
        if not card.identity():raise ValueError('Nie znaleziono instalacji Inventure w obrazie W2')
        return card,streams,volumes
    except BaseException:
        for f in streams:f.close()
        raise


class PrivateExport:
    """Required application files are never limited by an evidence quota."""
    def __init__(self,card,archive):
        self.card=card;self.archive=archive;self.files={};self.visited=set();self.warnings=[]
        self.optional_bytes=0;self.optional_limit=128*MIB
    def copy(self,path,required=False,ancestors=()):
        path=reader.norm(path)
        if path in self.visited:return
        self.visited.add(path)
        try:
            fs,physical,node=self.card.node(path,follow=False)
        except (FileNotFoundError,NotADirectoryError):
            if required:raise ValueError('Brak wymaganego pliku: '+path)
            return
        identity=(str(fs.uuid),node.inum)
        if identity in ancestors:
            self.warnings.append('Directory recursion loop: '+path);return
        if node.filetype==stat.S_IFDIR:
            for child in node.iterdir():
                name=child.filename
                if name in ('.','..') or '/' in name or '\0' in name:continue
                if name in ('__pycache__',) and path.startswith('/home/klipper/inventure-installations/'):continue
                self.copy(posixpath.join(path,name),required,ancestors+(identity,))
            return
        if node.filetype not in (stat.S_IFREG,stat.S_IFLNK):return
        if not required and (node.size>64*MIB or self.optional_bytes+node.size>self.optional_limit):
            self.warnings.append('Evidence retained in full image only: '+path);return
        mode=int(node.inode.i_mode)
        meta={'kind':'symlink' if node.filetype==stat.S_IFLNK else 'file','mode':mode,
              'uid':int(node.inode.i_uid),'gid':int(node.inode.i_gid),'inode':int(node.inum),
              'filesystem_uuid':str(fs.uuid),'physical_path':physical,'mtime_ns':int(node.mtime_ns)}
        info=ZipInfo('files'+path);info.create_system=3;info.external_attr=mode<<16;info.compress_type=ZIP_DEFLATED
        h=hashlib.sha256();count=0
        if node.filetype==stat.S_IFLNK:
            target=node.link;data=target.encode('utf8','surrogateescape')
            self.archive.writestr(info,data);h.update(data);count=len(data);meta['target']=target
        else:
            with node.open() as src,self.archive.open(info,'w',force_zip64=True) as dst:
                while True:
                    data=src.read(MIB)
                    if not data:break
                    h.update(data);dst.write(data);count+=len(data)
            if count!=node.size:raise IOError('Niepełny plik '+path)
        meta.update(size=count,sha256=h.hexdigest());self.files[path]=meta
        if not required:self.optional_bytes+=count
        if node.filetype==stat.S_IFLNK:
            absolute=target if target.startswith('/') else posixpath.join(posixpath.dirname(path),target)
            # Preserve the link even if legitimately dangling; the entire image
            # remains available. Do not follow links to device or virtual trees.
            if not reader.norm(absolute).startswith(('/dev/','/proc/','/sys/','/run/')):
                if self.card.exists(absolute):
                    self.copy(absolute,required,ancestors+(identity,))
                else:
                    self.warnings.append('Dangling symlink preserved: '+path)
        if len(self.files)%250==0:print('Eksport aplikacji: %d plików'%len(self.files),flush=True)


def select_fluidd(card):
    candidates={'/home/klipper/fluidd','/var/www/fluidd','/usr/share/nginx/html'}
    for directory in ('/etc/nginx/sites-enabled','/etc/nginx/sites-available','/etc/nginx/conf.d'):
        for name in card.names(directory):
            p=directory+'/'+name
            try:body=card.read(p).decode('utf8','replace')
            except (OSError,ValueError):continue
            candidates.update(re.findall(r'(?m)^\s*root\s+(/[^\s;"\']+)\s*;',body))
    roots=[]
    for root in sorted(candidates):
        try:html=card.read(root+'/index.html').lower()
        except (OSError,ValueError):continue
        if b'fluidd' in html and b'assets/' in html:roots.append(root)
    if not roots:raise ValueError('Nie znaleziono rzeczywistej aplikacji Fluidd w obrazie')
    return roots


def verify_zip(path):
    with ZipFile(path) as z:
        if len(z.namelist())!=len(set(z.namelist())):raise ValueError('Duplicate ZIP entry')
        manifest=json.loads(z.read('MANIFEST.json'))
        expected={'files'+n for n in manifest['files']}|{'MANIFEST.json'}
        if set(z.namelist())!=expected:raise ValueError('ZIP inventory mismatch')
        for n,meta in manifest['files'].items():
            h=hashlib.sha256();count=0
            with z.open('files'+n) as f:
                for data in iter(lambda:f.read(MIB),b''):h.update(data);count+=len(data)
            if h.hexdigest()!=meta['sha256'] or count!=meta['size']:raise ValueError('ZIP hash mismatch '+n)
    return manifest


def application_export(card,volumes,image,hash_value,folder):
    service=reader.active_service(card)
    if not service['runtime'] or not service['config']:
        raise ValueError('Nie ustalono aktywnego ExecStart Klippera z systemd')
    roots=select_fluidd(card)
    overlay_roots=[p for p in ('/overlay','/overlayroot','/upper','/rw/upper','/media/root-rw/upper',
                               '/media/root-rw','/mnt/overlay') if card.exists(p)]
    archive=folder/'INVENTURE_W2_PELNY_EKSPORT_PRYWATNY.zip'
    partial=archive.with_suffix('.zip.partial')
    manifest=dict(schema=2,identity=card.identity(),service=service,fluidd_roots=roots,overlay_roots=overlay_roots,
                  captured_utc=datetime.now(timezone.utc).isoformat(),whole_image_bytes=image.stat().st_size,
                  whole_image_sha256=hash_value,source_opened_read_only=True,journal_replayed=False,
                  filesystems=[dict(uuid=str(fs.uuid),state=int(fs.sb.s_state),
                      incompat=int(fs.sb.s_feature_incompat),journal_recovery_required=bool(int(fs.sb.s_feature_incompat)&4),partition=meta)
                      for fs,meta in volumes])
    with ZipFile(partial,'x',compression=ZIP_DEFLATED,compresslevel=5) as z:
        owner(partial);export=PrivateExport(card,z)
        required=['/home/klipper/printer_data/config',service['config'],service['runtime'],
                  '/home/klipper/printer_data/database','/etc/nginx','/etc/fstab','/boot/armbianEnv.txt',
                  *service['unit_files'],*roots]
        for path in required:export.copy(path,True)
        # If persisted overlay data exists, include its application/boot/config
        # subtrees for later reconstruction; never guess the merged live view.
        for overlay in overlay_roots:
            for upper in (overlay,overlay+'/upper',overlay+'/overlay/upper'):
                for relative in ('home/klipper/printer_data/config','home/klipper/printer_data/database',
                                 service['runtime'].lstrip('/'),*(r.lstrip('/') for r in roots),
                                 'etc','boot'):
                    path=upper+'/'+relative
                    if card.exists(path):export.copy(path,True)
        for path in ('/etc/os-release','/etc/hostname','/etc/armbian-release','/etc/overlayroot.conf',
                     '/etc/overlayroot.local.conf','/etc/default/overlayroot','/boot/orangepiEnv.txt',
                     '/boot/extlinux/extlinux.conf','/etc/systemd/system','/home/klipper/printer_data/systemd',
                     '/home/klipper/moonraker/.git/HEAD','/home/klipper/moonraker/.git/packed-refs',
                     '/home/klipper/moonraker/.git/refs/heads','/home/klipper/moonraker/.git/refs/tags',
                     '/home/klipper/.bash_history','/root/.bash_history','/home/klipper/.codex/history.jsonl',
                     '/root/.codex/history.jsonl','/var/lib/dpkg/status'):
            try:export.copy(path)
            except (FileNotFoundError,NotADirectoryError):pass
        # Capture latest receipts/history without copying huge nested audit build
        # trees. They remain fully present in the private image.
        evidence=[]
        def find_evidence(directory,depth):
            if depth<0:return
            for name in card.names(directory):
                if name in ('src','source','github-validation','model-runtime','runtime','base-host','before','vendor','node_modules','.git','__pycache__'):continue
                p=directory+'/'+name;node=card.exists(p)
                if not node:continue
                if node.filetype==stat.S_IFDIR:find_evidence(p,depth-1)
                elif node.filetype==stat.S_IFREG and (name.endswith(('.json','.txt','.log','.md','.jsonl','.conf','.journal','.journal~','.gz')) or name in ('installed-directory','syslog','kern.log','boot.log')):
                    evidence.append((node.mtime_ns,p))
        for parent,depth in (('/home/klipper/inventure-installations',4),('/home/klipper/.local/share/inventure-codex',4),
                             ('/home/klipper/.codex/sessions',6),('/root/.codex/sessions',6),
                             ('/home/klipper/printer_data/logs',2),('/var/log',2)):
            find_evidence(parent,depth)
        # Latest Klipper logs first; journal files and large Codex histories
        # must not crowd out logs needed to identify the last running state.
        for _,path in sorted((row for row in evidence if '/printer_data/logs/' in row[1]),reverse=True):export.copy(path)
        for _,path in sorted(evidence,reverse=True):export.copy(path)
        manifest.update(files=export.files,warnings=export.warnings,status='COMPLETE_APPLICATION_EXPORT',
                        required_roots=required)
        z.writestr('MANIFEST.json',json.dumps(manifest,indent=2,sort_keys=True,ensure_ascii=True)+'\n')
    verify_zip(partial)
    os.rename(partial,archive)
    return archive,manifest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',required=True,type=Path)
    p.add_argument('--image',type=Path,help='Resume extraction from an existing verified image')
    p.add_argument('--sector-size',type=int,choices=(512,4096),default=512)
    p.add_argument('--receipt',type=Path,help='Write the completed archive path for the launcher')
    args=p.parse_args();os.umask(0o077)
    if not args.out.is_dir():p.error('Output directory must exist')
    folder=args.out/('INVENTURE_W2_PELNY_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    folder.mkdir();owner(folder)
    streams=[]
    try:
        if args.image:
            image=args.image.resolve(strict=True)
            if not image.is_file():raise ValueError('Expected a regular existing image')
            digest=sha_file(image);sector=args.sector_size
        else:
            if sys.platform!='darwin' or os.geteuid()!=0:raise ValueError('Uruchom START.command na Macu z kartą W2')
            source,size,sector,root=locate_mac_card()
            print('Zidentyfikowano oryginalną kartę W2: '+root['device']+' UUID '+W2_UUID,flush=True)
            image=folder/'INVENTURE_W2_CALY_DYSK.img'
            digest=copy_whole(source,size,image)
        atomic_json(folder/'IMAGE_VERIFIED.json',dict(path=image.name,size=image.stat().st_size,sha256=digest,sector_size=sector,status='FULL_IMAGE_SHA256_VERIFIED'))
        print('PASS: pełny obraz wszystkich sektorów. Karta nie była zapisywana.',flush=True)
        card,streams,volumes=open_image(image,sector,W2_UUID)
        archive,manifest=application_export(card,volumes,image,digest,folder)
        atomic_json(folder/'EXPORT_VERIFIED.json',dict(status='PASS',archive=archive.name,sha256=sha_file(archive),
                    entries=len(manifest['files']),fluidd_roots=manifest['fluidd_roots'],service=manifest['service'],
                    filesystems=manifest['filesystems']))
        print('GOTOWE: '+str(archive),flush=True)
        print('Do rozmowy dołącz tylko ten prywatny ZIP. Pełny .img zostaje na Macu.',flush=True)
        if sys.platform=='darwin':
            # Finder is best opened by the non-root START.command wrapper.
            (folder/'GOTOWE.txt').write_text(str(archive)+'\n');owner(folder/'GOTOWE.txt')
        if args.receipt:atomic_json(args.receipt,dict(archive=str(archive)))
        return 0
    except BaseException as exc:
        print('ODCZYT NIEZAKOŃCZONY: '+type(exc).__name__+': '+str(exc),file=sys.stderr,flush=True)
        with (folder/'BLAD.txt').open('w') as f:traceback.print_exc(file=f)
        owner(folder/'BLAD.txt')
        print('Dane i pełny obraz (jeśli zakończony) pozostają w '+str(folder),file=sys.stderr)
        return 1
    finally:
        for stream in streams:stream.close()


if __name__=='__main__':raise SystemExit(main())
