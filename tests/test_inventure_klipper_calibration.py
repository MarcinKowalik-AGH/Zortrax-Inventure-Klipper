"""Calibration presentation guards; real installed commands run in the replay."""
import importlib
from pathlib import Path
import re
import sys
from types import ModuleType, SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[1]
package = ModuleType('calibration_presentation_test')
package.__path__ = [str(ROOT/'trial'), str(ROOT/'orange_pi')]
sys.modules[package.__name__] = package
# Main control temperatures are inputs here. The real heater/main_temperature
# implementation is exercised through the installed Klipper replay.
temperatures = ModuleType(package.__name__+'.inventure_spool_load')
temperatures.main_temperature = lambda board, tool: board.main_targets[tool]
sys.modules[temperatures.__name__] = temperatures
ui = importlib.import_module(package.__name__+'.inventure_klipper_calibration')
View = importlib.import_module(package.__name__+'.inventure_menu_core').View


class Menu:
    def __init__(self):
        self.now = 10.
        self.reactor = SimpleNamespace(monotonic=lambda: self.now)
        self.commands = []
        self.gcode = SimpleNamespace(run_script_from_command=self.commands.append)
        self.state = dict(mcu_abi=1, revision=2, source='PAD', pending=False, waiting=None, error=None,
                          t1_carriage_mm=[-10.95, .33, 1.63], pad_xyz_mm=[10.95, -.33, 1.63],
                          oem_xy_residual_mm=[.21, -.5],
                          calibration=dict(busy=False, geometry=[[81.7, 68.2, 139.5], [70.8, 68.7, 137.95]],
                                           pad=dict(phase='idle'), xy=dict(phase='idle')))
        self.stats = dict(state='standby')
        self.objects = dict(inventure_nozzle_offsets=SimpleNamespace(get_status=lambda now: self.state),
                            print_stats=SimpleNamespace(get_status=lambda now: self.stats),
                            inventure_tools=SimpleNamespace(print_start=SimpleNamespace(pending=False)))
        self.board = SimpleNamespace(printer=SimpleNamespace(lookup_object=self._obj), reactor=self.reactor,
                                     main_targets=[None, None],
                                     hotend_maintenance=SimpleNamespace(refit_needed=None, run=None, worker=None))
        self.view = None

    def _obj(self, name, default=None):
        return self.objects.get(name, default)

    def _binding(self):
        return ('same owner',)

    def _set_view(self, kind, title, rows, *, data, icon, animated):
        self.view = View(self.now, kind, title, rows, binding=self._binding(), data=data)
        return self.view

    def _sync_menu_dialog(self):
        pass

    def choose(self, label):
        verb, args = next(action for text, action in self.view.options if text == label)
        assert verb == 'klipper_calibration'
        return ui.dispatch(self, **args)


class CalibrationPresentation(unittest.TestCase):
    def setUp(self):
        self.menu = Menu()

    def test_reference_values_and_start_command_match_fluidd_card(self):
        source = (ROOT/'fluidd/inventure-ui/util/inventure-nozzle-offsets.ts').read_text()
        command = re.search(r"const fullPad = '([^']+)'", source)[1]
        block = source.split('const referenceTray =', 1)[1].split('export const emptyPadStart', 1)[0]
        reference = ''.join(re.findall(r"'([^']+)'", block))
        ui.open_menu(self.menu)
        self.menu.choose('FULL / empty nozzles')
        self.assertIn(('Both nozzles are empty', None), self.menu.view.options)
        self.assertEqual(self.menu.commands, [])
        self.menu.choose('Checked / Start FULL')
        self.assertEqual(self.menu.commands, [command+' PREP=EMPTY '+reference])

    def test_hot_requires_each_distance_and_retains_non_grid_main_targets(self):
        self.menu.board.main_targets = [227.5, 233.]
        ui.dispatch(self.menu, op='hot')
        self.assertNotIn('Review FULL calibration', [label for label, _ in self.menu.view.options])
        self.assertIn(('T0 target: 227.5 C (main)', None), self.menu.view.options)
        for label, distance in [('T0 retract: choose', '26 mm'), ('T1 retract: choose', '35 mm')]:
            self.menu.choose(label)
            self.menu.choose(distance)
        self.menu.choose('Review FULL calibration')
        self.menu.choose('Checked / Start FULL')
        self.assertTrue(self.menu.commands[0].endswith('T0_TARGET=227.5 T0_RETRACT_MM=26 T1_TARGET=233 T1_RETRACT_MM=35'))

    def test_invalid_positive_main_target_is_not_replaced_by_a_default(self):
        self.menu.board.main_targets = [180., 235.]
        ui.dispatch(self.menu, op='hot')
        self.assertIn(('Set main T0 to 190..310 C', None), self.menu.view.options)
        self.assertNotIn('Review FULL calibration', [label for label, _ in self.menu.view.options])
        self.assertEqual(self.menu.commands, [])

    def test_hot_temperature_change_after_review_requires_new_review(self):
        self.menu.board.main_targets = [230., 235.]
        setup = dict(targets=[230., 235.], main=[230., 235.], retract=[25., 35.])
        ui.dispatch(self.menu, op='review', prep='RETRACT', setup=setup)
        self.menu.board.main_targets[1] = 240.
        with self.assertRaisesRegex(ValueError, 'Main T1 target changed'):
            self.menu.choose('Checked / Start FULL')
        self.assertEqual(self.menu.commands, [])

    def test_start_rechecks_busy_printer_and_pending_nozzle_refit(self):
        for attribute in ('printing', 'refit'):
            with self.subTest(attribute=attribute):
                self.menu = Menu()
                ui.dispatch(self.menu, op='review', prep='EMPTY')
                if attribute == 'printing':
                    self.menu.stats['state'] = 'printing'
                else:
                    self.menu.board.hotend_maintenance.refit_needed = 'T0'
                with self.assertRaisesRegex(ValueError, 'idle printer|nozzle is fitted'):
                    self.menu.choose('Checked / Start FULL')
                self.assertEqual(self.menu.commands, [])

    def test_unchanged_live_progress_preserves_selection_token_and_stop_authority(self):
        self.menu.state['calibration'].update(busy=True, pad=dict(
            run_id='a'*32, phase='running', stage='Z_PAD_T0', can_stop=True, tool='T0'))
        ui.open_menu(self.menu)
        self.menu.view.selected = 1
        token = self.menu.view.token
        for now in (100., 200., 300.):
            self.menu.now = now
            ui.open_menu(self.menu, progress=True)
            self.assertEqual((self.menu.view.token, self.menu.view.selected), (token, 1))
            self.assertGreater(self.menu.view.deadline, now)
        self.menu.state['calibration']['pad']['stage'] = 'Z_PAD_T1'
        ui.open_menu(self.menu, progress=True)
        self.assertNotEqual(self.menu.view.token, token)

    def test_cancelled_candidate_does_not_save_and_changed_candidate_requires_review(self):
        pad = self.menu.state['calibration']['pad']
        pad.update(run_id='a'*32, mode='FULL', phase='candidate', carriage_mm=[-10.99, .34, 1.66],
                   t0_repeat_mm=dict(X=.01, Y=.02, Z=.03))
        ui.dispatch(self.menu, op='candidate')
        self.assertIn(('T0 reseat difference (mm)', None), self.menu.view.options)
        self.menu.choose('No / Back')
        self.assertEqual(self.menu.commands, [])
        ui.dispatch(self.menu, op='candidate')
        pad['carriage_mm'][0] = -11.1
        with self.assertRaisesRegex(ValueError, 'changed; review it again'):
            self.menu.choose('Reviewed / Save PAD')
        self.assertEqual(self.menu.commands, [])

    def test_source_switch_is_explicit_and_uses_existing_owner(self):
        ui.dispatch(self.menu, op='source_review', source='OEM')
        self.assertIn(('Z keeps the PAD result', None), self.menu.view.options)
        self.menu.choose('No / Back')
        self.assertEqual(self.menu.commands, [])
        self.menu.choose('Use OEM offsets')
        self.menu.choose('Yes / Use OEM')
        self.assertEqual(self.menu.commands, ['INVENTURE_NOZZLE_OFFSETS ACTION=SELECT SOURCE=OEM'])


if __name__ == '__main__':
    unittest.main()
