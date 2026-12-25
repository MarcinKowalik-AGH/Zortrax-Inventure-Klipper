import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('w2_reader', HERE / 'read_w2.py')
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)
MKFS = os.environ.get('W2_TEST_MKE2FS') or shutil.which('mke2fs')


@unittest.skipUnless(MKFS, 'mke2fs required for real ext4 fixtures')
class CardReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / 'source'; self.root.mkdir()
        self.output = self.base / 'output'; self.output.mkdir()
        self.runtime = '/home/klipper/inventure-installations/model-20261216T135930833622/model-runtime'
        self.config = '/home/klipper/printer_data/config/inventure_model_trial.cfg'
        self.put('/etc/os-release', b'ID=armbian\n')
        self.put('/etc/hostname', b'inventure\n')
        self.put('/etc/fstab', b'# fixture\n')
        self.put('/etc/overlayroot.conf', b'overlayroot="disabled"\n')
        self.put('/etc/systemd/system/klipper.service', b'[Service]\nExecStart=/base/python /base/klippy/klippy.py /base/printer.cfg\n')
        override = '[Service]\nExecStart=\nExecStart=/home/klipper/klippy-env/bin/python %s/klippy/klippy.py %s -a /socket\n' % (self.runtime, self.config)
        self.put('/etc/systemd/system/klipper.service.d/50-inventure-release.conf', override.encode())
        self.pid = b'[mcu]\nserial: /dev/ttyS5\nbaud: 750000\n#*# pid_Kp = 7.554\n'
        self.put(self.config, self.pid)
        self.calibration = b'{"schema":1,"measurements":{"T0":{"center_xy_mm":[81.846875,69.8796875]}}}\n'
        self.put('/home/klipper/printer_data/config/inventure_nozzle_pad.json', self.calibration)
        self.put(self.runtime + '/klippy/klippy.py', b'# frozen runtime fixture\n')
        self.put(self.runtime + '/klippy/chelper/c_helper.so', b'\x7fELF\x00fixture\x00')
        self.put('/home/klipper/shared/module.py', b'# byte-identical target\n')
        link = self.root / (self.runtime + '/klippy/linked.py').lstrip('/')
        link.symlink_to('/home/klipper/shared/module.py')
        self.put('/home/klipper/.ssh/id_rsa', b'NEVER_EXPORT_KEY_MATERIAL')
        self.put('/home/klipper/.codex/auth.json', b'NEVER_EXPORT_AUTH_MATERIAL')
        self.put('/home/klipper/.codex/sessions/2026/12/16/task.jsonl', b'{"fixture":"last task"}\n')
        self.put('/home/klipper/inventure-installations/older/before/0', b'original numbered backup\x00')
        self.put('/home/klipper/inventure-installations/older/backup.json', b'{"files":{}}\n')
        self.image = self.base / 'card.ext4'
        self.make_image(self.root, self.image)
        self.stream = reader.ReadOnlyDisk(self.image, self.image.stat().st_size)
        self.fs = reader.ExtFS(self.stream)
        self.card = reader.Card(self.fs, [self.fs], {'device':'test', 'partition':'root'})

    def tearDown(self):
        self.stream.close(); self.tmp.cleanup()

    def put(self, path, body):
        p = self.root / path.lstrip('/'); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(body)

    def make_image(self, root, image):
        with image.open('wb') as stream: stream.truncate(48 * 1024 * 1024)
        subprocess.run([str(MKFS), '-q', '-t', 'ext4', '-F', '-d', str(root), str(image)], check=True)

    def digest(self):
        return hashlib.sha256(self.image.read_bytes()).hexdigest()

    def test_real_ext4_export_keeps_source_and_configuration_byte_identical(self):
        before = self.digest()
        archive, report = reader.collect(self.card, self.output)
        self.assertEqual(self.digest(), before)
        self.assertEqual(report['identity']['hostname'], 'inventure')
        self.assertEqual(report['service']['runtime'], self.runtime)
        self.assertEqual(report['service']['config'], self.config)
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(z.read('files' + self.config), self.pid)
            self.assertEqual(z.read('files/home/klipper/printer_data/config/inventure_nozzle_pad.json'), self.calibration)
            self.assertEqual(z.read('files' + self.runtime + '/klippy/chelper/c_helper.so'), b'\x7fELF\x00fixture\x00')
            self.assertEqual(z.read('files/home/klipper/shared/module.py'), b'# byte-identical target\n')
            info = z.getinfo('files' + self.runtime + '/klippy/linked.py')
            self.assertEqual(stat.S_IFMT(info.external_attr >> 16), stat.S_IFLNK)
            self.assertEqual(z.read('files/home/klipper/inventure-installations/older/before/0'), b'original numbered backup\x00')
            self.assertFalse(any('/.ssh/' in n or n.endswith('/auth.json') for n in z.namelist()))
            self.assertEqual(z.read('files/home/klipper/.codex/sessions/2026/12/16/task.jsonl'), b'{"fixture":"last task"}\n')
            manifest = json.loads(z.read('MANIFEST.json'))
            for path, meta in manifest['files'].items():
                self.assertEqual(hashlib.sha256(z.read('files' + path)).hexdigest(), meta['sha256'])

    def test_reader_refuses_writes_and_all_pread_requests_are_aligned(self):
        calls = []
        real = os.pread
        def pread(fd, count, offset):
            calls.append((count, offset)); return real(fd, count, offset)
        with patch.object(reader.os, 'pread', side_effect=pread):
            self.stream.cache.clear()
            self.stream.seek(1081)
            self.assertEqual(self.stream.read(3), self.image.read_bytes()[1081:1084])
            self.stream.seek(self.image.stat().st_size - 13)
            self.assertEqual(len(self.stream.read()), 13)
        self.assertTrue(all(count % 512 == 0 and offset % 512 == 0 for count, offset in calls))
        self.assertFalse(self.stream.writable())
        with self.assertRaises((NotImplementedError, OSError)):
            self.stream.write(b'no')

    def test_internal_disks_are_excluded(self):
        listing = {'AllDisksAndPartitions':[
            {'DeviceIdentifier':'disk0','Partitions':[{'DeviceIdentifier':'disk0s2','Size':4096}]},
            {'DeviceIdentifier':'disk8','Partitions':[{'DeviceIdentifier':'disk8s1','Size':4096}]}]}
        def info(*args):
            device=args[-1]
            if device == '/dev/disk0': return {'Internal':True,'WholeDisk':True}
            if device == '/dev/disk8': return {'Internal':False,'WholeDisk':True}
            return {'DiskSize':4096,'Mounted':False}
        with patch.object(reader, 'diskutil', side_effect=info):
            self.assertEqual([x['raw'] for x in reader.partitions(listing)], ['/dev/rdisk8s1'])

    def test_home_on_second_ext4_partition_is_resolved_from_fstab(self):
        home_root = self.base / 'home-source'; home_root.mkdir()
        p = home_root / 'klipper/printer_data/config/printer.cfg'
        p.parent.mkdir(parents=True); p.write_bytes(b'preserve separate home\n')
        home_image = self.base / 'home.ext4'; self.make_image(home_root, home_image)
        with reader.ReadOnlyDisk(home_image, home_image.stat().st_size) as home_stream:
            home_fs = reader.ExtFS(home_stream)
            self.put('/etc/fstab', ('UUID=%s /home ext4 defaults 0 2\n' % home_fs.uuid).encode())
            root_image = self.base / 'new-root.ext4'; self.make_image(self.root, root_image)
            with reader.ReadOnlyDisk(root_image, root_image.stat().st_size) as root_stream:
                root_fs = reader.ExtFS(root_stream)
                card = reader.Card(root_fs, [root_fs, home_fs], {'device':'test','partition':'root'})
                self.assertEqual(card.read('/home/klipper/printer_data/config/printer.cfg'), b'preserve separate home\n')


if __name__ == '__main__': unittest.main()
