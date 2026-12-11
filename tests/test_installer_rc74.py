import hashlib,importlib.util,io,os,subprocess,sys,tempfile,unittest,zipfile
from unittest.mock import patch
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('rc74install',ROOT/'install_rc74_oled.py')
mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)
SAMPLE='''[mcu]\nserial: /dev/ttyS1\nbaud: 250000\n\n[printer]\nkinematics: none\nmax_velocity: 1\nmax_accel: 1\n\n[inventure_oled]\nspi_speed: 2000000\nchunk_interval: 0.020\nrefresh_interval: 0.5\nack_timeout: 1.0\noem_menu: True\noem_language: pl\n\n[inventure_mcu]\nallow_actuators: False\n'''
class InstallerTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.kit=tempfile.TemporaryDirectory()
  cls.addClassCleanup(cls.kit.cleanup)
  root=Path(cls.kit.name)
  payload=root/'host'
  payload.mkdir()
  source=b''.join(p.read_bytes() for p in sorted((ROOT/'source/parts').glob('part*.bin')))
  assert hashlib.sha256(source).hexdigest()==(ROOT/'source/SHA256SUMS').read_text().split()[0]
  with zipfile.ZipFile(io.BytesIO(source)) as archive:
   cls.original={name:archive.read('host/'+name) for name in mod.FILES}
  for name,data in cls.original.items():(payload/name).write_bytes(data)
  subprocess.run(['git','apply','--unidiff-zero',str(ROOT/'tests/fixtures/rc74_oled.patch')],cwd=root,check=True)
  override=patch.object(mod,'PAYLOAD',payload)
  override.start()
  cls.addClassCleanup(override.stop)
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.root=Path(self.temp.name);self.host=self.root/'klipper';extras=self.host/'klippy/extras';extras.mkdir(parents=True)
  (self.host/'klippy/klippy.py').write_text('')
  for p in mod.FILES:(extras/p).write_bytes(self.original[p])
  self.cfg=self.root/'printer.cfg';self.cfg.write_text(SAMPLE)
 @patch.object(mod, 'service_stopped')
 def test_precise_preflight_and_rollback(self, service_stopped):
  items,orig,patched=mod.make_plan(self.host,self.cfg)
  self.assertEqual(len(items),3)
  self.assertEqual(orig,SAMPLE)
  self.assertIn('chunk_interval: 0.002',patched)
  self.assertIn('refresh_interval: 0.2',patched)
  self.assertIn('oem_start_screen: klipper',patched)
  self.assertIn('kinematics: none',patched)
  self.assertIn('allow_actuators: False',patched)
  mod.apply(self.host,self.cfg,items,orig,patched)
  backups=sorted((self.host/'.inventure-rc74-backups').iterdir());self.assertEqual(len(backups),1)
  items2,orig2,patched2=mod.make_plan(self.host,self.cfg)
  self.assertEqual(orig2,patched2)
  self.assertTrue(all(i['action']=='same' for i in items2))
  mod.rollback(self.host,self.cfg,backups[0])
  self.assertEqual(service_stopped.call_count, 2)
  self.assertEqual(self.cfg.read_text(),SAMPLE)
  for p in mod.FILES:self.assertEqual((self.host/'klippy/extras'/p).read_bytes(),self.original[p])
 def test_running_service_refuses_fixture_update_before_writes(self):
  items,orig,patched=mod.make_plan(self.host,self.cfg)
  with patch.object(mod.shutil,'which',return_value='/usr/bin/systemctl'), patch.object(
      mod.subprocess,'run',return_value=subprocess.CompletedProcess([],0)) as run:
   with self.assertRaisesRegex(ValueError,'STOP KLIPPER SERVICE FIRST'):
    mod.apply(self.host,self.cfg,items,orig,patched)
  self.assertEqual(run.call_args.args[0],['systemctl','is-active','--quiet','klipper.service'])
  self.assertFalse((self.host/'.inventure-rc74-backups').exists())
  self.assertEqual(self.cfg.read_text(),SAMPLE)
  for p in mod.FILES:self.assertEqual((self.host/'klippy/extras'/p).read_bytes(),self.original[p])
 def test_unknown_modified_file_rejected_without_any_write(self):
  p=self.host/'klippy/extras/inventure_oled.py';p.write_text('untrusted')
  with self.assertRaisesRegex(ValueError,'unknown existing SHA'):mod.make_plan(self.host,self.cfg)
  self.assertEqual(self.cfg.read_text(),SAMPLE)
 def test_duplicate_section_and_parameter_rejected(self):
  self.cfg.write_text(SAMPLE+'\n[inventure_oled]\noem_menu: True\n')
  with self.assertRaisesRegex(ValueError,'Exactly one'):mod.make_plan(self.host,self.cfg)
  self.cfg.write_text(SAMPLE.replace('chunk_interval: 0.020','chunk_interval: 0.020\nchunk_interval: 0.002'))
  with self.assertRaisesRegex(ValueError,'Duplicate'):mod.make_plan(self.host,self.cfg)
 def test_opt_in_direct_menu_respected(self):
  self.cfg.write_text(SAMPLE.replace('oem_language: pl','oem_language: pl\noem_start_screen: menu'))
  _,orig,patched=mod.make_plan(self.host,self.cfg)
  self.assertIn('oem_start_screen: menu',patched)
 def test_unknown_interval_refused(self):
  self.cfg.write_text(SAMPLE.replace('chunk_interval: 0.020','chunk_interval: 0.050'))
  with self.assertRaisesRegex(ValueError,'Unexpected chunk_interval'):mod.make_plan(self.host,self.cfg)
if __name__=='__main__':unittest.main()
