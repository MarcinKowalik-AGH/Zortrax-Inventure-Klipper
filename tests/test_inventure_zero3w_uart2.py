import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('zero3w_uart2', ROOT/'scripts/inventure_zero3w_uart2.py')
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class Zero3WUart2Test(unittest.TestCase):
    def test_existing_console_and_overlays_are_preserved(self):
        original = ('verbosity=1\nconsole=both\noverlay_prefix=sun60i-a733\n'
                    'overlays=uart6 spi-spidev\nrootdev=UUID=example\n')
        proposed = setup.plan(original)
        self.assertIn('console=both\n', proposed)
        self.assertIn('overlays=uart6 spi-spidev uart2\n', proposed)
        self.assertIn('rootdev=UUID=example\n', proposed)
        self.assertEqual(setup.plan(proposed), proposed)

    def test_absent_overlay_options_are_added(self):
        proposed = setup.plan('console=serial\n')
        self.assertEqual(proposed, 'console=serial\noverlay_prefix=sun60i-a733\noverlays=uart2\n')

    def test_duplicate_options_are_rejected(self):
        for key in ('overlay_prefix', 'overlays'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'Duplicate'):
                setup.plan(key+'=first\n'+key+'=second\n')

    def test_wrong_board_overlay_prefix_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Expected overlay_prefix'):
            setup.plan('overlay_prefix=sun50i-h616\n')

    def test_apply_retains_a_backup_permissions_and_idempotence(self):
        with TemporaryDirectory() as name:
            path = Path(name)/'armbianEnv.txt'
            original = 'console=both\noverlay_prefix=sun60i-a733\n'
            path.write_text(original)
            path.chmod(0o640)
            proposed = setup.plan(original)
            backup = setup.apply(path, original, proposed)
            self.assertEqual(backup.read_text(), original)
            self.assertEqual(path.read_text(), proposed)
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertIsNone(setup.apply(path, proposed, proposed))
            self.assertEqual(len(list(Path(name).glob('*.before-inventure-uart2-*'))), 1)

    def test_changed_boot_file_is_not_overwritten(self):
        with TemporaryDirectory() as name:
            path = Path(name)/'armbianEnv.txt'
            path.write_text('console=both\n')
            with self.assertRaisesRegex(ValueError, 'changed'):
                setup.apply(path, 'old', setup.plan('old'))
            self.assertEqual(path.read_text(), 'console=both\n')


if __name__ == '__main__':
    unittest.main()
