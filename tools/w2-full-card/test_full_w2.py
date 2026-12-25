import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import full_w2 as w2

MKFS=os.environ.get('W2_TEST_MKE2FS') or shutil.which('mke2fs')


@unittest.skipUnless(MKFS,'mke2fs required')
class FullCard(unittest.TestCase):
    def setUp(self):
        self.dir=TemporaryDirectory();self.root=Path(self.dir.name);self.tree=self.root/'tree';self.tree.mkdir()
        self.cfg='/home/klipper/printer_data/config/inventure_model_trial.cfg'
        self.runtime='/home/klipper/inventure-installations/model-20261216T135930833622/model-runtime'
        self.put('/etc/fstab',b'UUID='+w2.W2_UUID.encode()+b' / ext4 defaults,errors=remount-ro 0 1\n')
        self.put('/etc/os-release',b'ID=armbian\n');self.put('/etc/hostname',b'inventure\n')
        self.put('/boot/armbianEnv.txt',b'overlays=uart5\n')
        unit='[Service]\nExecStart=/home/klipper/klippy-env/bin/python %s/klippy/klippy.py %s -a /socket\n'%(self.runtime,self.cfg)
        self.put('/etc/systemd/system/klipper.service',unit.encode())
        self.put(self.cfg,b'[mcu]\nserial: /dev/ttyS5\nbaud: 750000\n')
        self.put('/home/klipper/printer_data/config/inventure_nozzle_pad.json',b'{"revision":4}\n')
        self.put(self.runtime+'/klippy/klippy.py',b'# recovered code\n')
        self.put(self.runtime+'/klippy/chelper/c_helper.so',b'\x7fELF\x00fixture')
        self.put('/home/klipper/printer_data/database/moonraker-sql.db',b'fixture-db')
        self.put('/home/klipper/fluidd/index.html',b'<title>Fluidd</title><script src="assets/actual.js"></script>')
        self.put('/home/klipper/fluidd/assets/actual.js',b'actual compiled W2 menu')
        self.put('/home/klipper/fluidd/.inventure-fluidd-build',b'inventure-r30-tool-material\n')
        self.put('/etc/nginx/sites-available/fluidd',b'server {\n root /home/klipper/fluidd;\n}\n')
        p=self.tree/'etc/nginx/sites-enabled/fluidd';p.parent.mkdir();p.symlink_to('../sites-available/fluidd')
        self.put('/home/klipper/printer_data/logs/klippy.log',b'Last startup R30\n')
        self.put('/home/klipper/.codex/sessions/2026/12/25/last.jsonl',b'{"task":"read-only"}\n')
        self.put('/home/klipper/.ssh/id_rsa',b'private key fixture')
        self.partition=self.root/'partition.img'
        with self.partition.open('wb') as f:f.truncate(40*w2.MIB)
        subprocess.run([MKFS,'-q','-t','ext4','-F','-U',w2.W2_UUID,'-d',str(self.tree),str(self.partition)],check=True)
        self.disk=self.root/'disk.img';offset=2048*512
        mbr=bytearray(512);mbr[450]=0x83;struct.pack_into('<II',mbr,454,2048,self.partition.stat().st_size//512);mbr[510:]=b'\x55\xaa'
        with self.disk.open('wb') as f:
            f.write(mbr);f.seek(offset)
            with self.partition.open('rb') as src:shutil.copyfileobj(src,f)
        self.out=self.root/'output';self.out.mkdir()
    def tearDown(self):self.dir.cleanup()
    def put(self,name,data):
        p=self.tree/name.lstrip('/');p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)

    def test_complete_disk_and_actual_fluidd_export(self):
        before=w2.sha_file(self.disk);target=self.out/'whole.img'
        with patch.object(w2.shutil,'disk_usage',return_value=shutil._ntuple_diskusage(2**40,0,2**40)):
            digest=w2.copy_whole(self.disk,self.disk.stat().st_size,target)
        self.assertEqual(digest,before);self.assertEqual(w2.sha_file(target),before)
        card,streams,volumes=w2.open_image(target,512,w2.W2_UUID)
        try:
            archive,report=w2.application_export(card,volumes,target,digest,self.out)
            self.assertEqual(report['service']['runtime'],self.runtime)
            self.assertEqual(report['fluidd_roots'],['/home/klipper/fluidd'])
            self.assertEqual(w2.verify_zip(archive),report)
            with ZipFile(archive) as z:
                self.assertEqual(z.read('files/home/klipper/fluidd/assets/actual.js'),b'actual compiled W2 menu')
                self.assertEqual(z.read('files'+self.cfg),b'[mcu]\nserial: /dev/ttyS5\nbaud: 750000\n')
                self.assertIn('files/home/klipper/.codex/sessions/2026/12/25/last.jsonl',z.namelist())
                self.assertIn('files/home/klipper/printer_data/logs/klippy.log',z.namelist())
                self.assertNotIn('files/home/klipper/.ssh/id_rsa',z.namelist())
                for n,meta in report['files'].items():self.assertEqual(hashlib.sha256(z.read('files'+n)).hexdigest(),meta['sha256'])
        finally:
            for f in streams:f.close()
        self.assertEqual(w2.sha_file(self.disk),before)

    def test_required_export_ignores_optional_limit(self):
        card,streams,volumes=w2.open_image(self.disk,512,w2.W2_UUID)
        try:
            with ZipFile(self.out/'check.zip','w') as z:
                exporter=w2.PrivateExport(card,z);exporter.optional_limit=0
                exporter.copy('/home/klipper/fluidd',True)
                exporter.copy('/home/klipper/printer_data/logs')
                self.assertIn('/home/klipper/fluidd/assets/actual.js',exporter.files)
                self.assertNotIn('/home/klipper/printer_data/logs/klippy.log',exporter.files)
        finally:
            for f in streams:f.close()

    def test_partial_disk_read_cannot_be_promoted(self):
        target=self.out/'whole.img';before=w2.sha_file(self.disk)
        with patch.object(w2.shutil,'disk_usage',return_value=shutil._ntuple_diskusage(2**40,0,2**40)),patch.object(w2.os,'pread',return_value=b''):
            with self.assertRaises(OSError):w2.copy_whole(self.disk,self.disk.stat().st_size,target)
        self.assertFalse(target.exists());self.assertTrue(target.with_suffix('.img.partial').exists())
        self.assertEqual(w2.sha_file(self.disk),before)

    def test_missing_fluidd_does_not_create_success_archive(self):
        card,streams,volumes=w2.open_image(self.disk,512,w2.W2_UUID)
        try:
            with patch.object(w2,'select_fluidd',side_effect=ValueError('missing')):
                with self.assertRaisesRegex(ValueError,'missing'):
                    w2.application_export(card,volumes,self.disk,w2.sha_file(self.disk),self.out)
            self.assertFalse((self.out/'INVENTURE_W2_PELNY_EKSPORT_PRYWATNY.zip').exists())
        finally:
            for f in streams:f.close()


if __name__=='__main__':unittest.main(verbosity=2)
