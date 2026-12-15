"""Replay the OEM tray-return and SERVICE release from the staged R30 host."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(Path(sys.argv.pop(1)) / 'klippy'), str(ROOT), str(ROOT / 'tests')]

from extras.inventure_factory_core import E_STEPS_PER_MM, FactoryError
from extras.inventure_mcu import CONTROL_MODES, InventureMCU
from extras.inventure_nozzle_xy import NozzleXYProgram, xy_alignment_parameters, xy_pattern_e_budget, xy_pattern_segments
from extras.inventure_z_home import Z_STEPS_PER_MM
from test_orange_pi_nozzle_xy_core import XYPlan


def fixture(mode, **options):
    model = XYPlan(xy_alignment_parameters(dict(options, X_MODE=mode)))
    model.program = NozzleXYProgram(model.p, model.settings)
    return model


class TrayReturnTests(unittest.TestCase):
    def test_oem_and_klipper_end_positions(self):
        for mode, bottom in [('OEM_R0323', True), ('DIFFERENTIAL_X', False), ('STOCK_REFERENCE', False)]:
            with self.subTest(mode=mode):
                model = fixture(mode)
                result = model.run()
                self.assertEqual(result['printed_segments'], {'T0': 28, 'T1': 28})
                self.assertEqual(result['table_at_bottom'], bottom)
                self.assertEqual(model.position == 0, bottom)
                phases = [action['name'] for kind, _, _, action in model.timeline if kind == 'phase']
                self.assertEqual('Z_RETURN_BOTTOM' in phases, bottom)
                if bottom:
                    self.assertLess(phases.index('PRINT_T1_X'), phases.index('PARK'))
                    self.assertEqual(phases[-3:], ['PARK', 'Z_RETURN_BOTTOM', 'DONE'])

    def test_requested_prime_lines_use_bare_tray_then_resume_exact_combs(self):
        model = fixture('OEM_R0323', PRIME_LINES=1, XY_STEP_MM=.10)
        result = model.run()
        self.assertTrue(result['table_at_bottom'])
        self.assertEqual(result['printed_segments'], {'T0': 28, 'T1': 28})
        expected_steps = xy_pattern_e_budget(model.xy)
        self.assertEqual(expected_steps, sum(round(abs(a.get('e', 0)) * E_STEPS_PER_MM)
                                             for _, _, _, a in model.timeline))
        for tool in (0, 1):
            segments = xy_pattern_segments(tool, model.xy)
            self.assertEqual(segments[1:], xy_pattern_segments(tool, dict(model.xy, prime_lines=False)))
            prime = segments[0]
            self.assertEqual(prime['axis'], 'prime')
            self.assertEqual(prime['start'][1], (17., 26.)[tool] + 2.5)
            self.assertLess(prime['start'][1], min(line['exit'][1] for line in segments[1:]))
            self.assertEqual(prime['e'], 10.5)
            release = result['references']['T%d' % tool][-1]['release_steps_from_bottom']
            moves = [(z, a) for kind, owner, z, a in model.timeline
                     if kind == 'move' and owner == tool]
            draws = [(z, a) for z, a in moves if a['e'] > 3.5]
            self.assertEqual(len(draws), 29)
            for (height, action), line in zip(draws, segments):
                gap = model.xy['gap_mm'][0 if line is prime else tool]
                self.assertEqual(height, release - round(gap * Z_STEPS_PER_MM))
                self.assertEqual((action['x'], action['y'], action['e']), (*line['end'], line['e']))
            for line in segments[:2]:
                approach_z = next(z for z, a in moves if (a['x'], a['y']) == line['start'] and not a['e'])
                self.assertEqual(approach_z, release - round(model.xy['gap_mm'][tool] * Z_STEPS_PER_MM)
                                 - round(model.xy['lift_mm'] * Z_STEPS_PER_MM))

    def test_prime_validation_and_budget_are_checked_before_motion(self):
        for value in ('yes', -1, 2):
            with self.assertRaisesRegex(FactoryError, 'PRIME_LINES'):
                xy_alignment_parameters({'PRIME_LINES': value})
        params = dict(T0_PROFILE='MATERIAL14', T0_FLOW=125)
        xy_pattern_e_budget(xy_alignment_parameters(params))
        with self.assertRaisesRegex(FactoryError, 'extrusion budget'):
            xy_pattern_e_budget(xy_alignment_parameters(dict(params, PRIME_LINES=1)))

    def test_missing_bottom_never_completes(self):
        model = fixture('OEM_R0323')
        motion = model._motion

        def missing_bottom(action):
            if model.program.history[-1] == 'Z_RETURN_BOTTOM':
                return dict(sent_steps=abs(action['steps']), hit=0, reason='completed',
                            end_raw=dict(z_bottom=0, nozzle_contact=1))
            return motion(action)

        with patch.object(model, '_motion', missing_bottom), self.assertRaisesRegex(FactoryError, 'PE12'):
            model.run()

    def test_hardware_completion_checks_pe12_and_disarms_before_success(self):
        for reported_mode in ('OFF', 'SERVICE'):
            with self.subTest(mode=reported_mode):
                board = Mock()
                context = {'factory': dict(operation='NOZZLE_XY_PRINT', xy_budget=1, z_home_settings={},
                                           module_stack=[], selection_commanded=True)}
                board.load_test_context = context
                board._control_query.return_value = dict(mode=reported_mode, armed=0, active=0, reject=None)
                result = dict(kind='done', terminal='NOZZLE_XY_PRINT', success=True, table_at_bottom=True)
                if reported_mode == 'OFF':
                    InventureMCU._factory_action(board, context, result)
                    board._load_test_cancel.assert_called_once_with('factory_procedure_completed', phase='done')
                else:
                    with self.assertRaisesRegex(ValueError, 'MCU did not confirm'):
                        InventureMCU._factory_action(board, context, result)
                    board._load_test_cancel.assert_not_called()
                board._z_home_inputs.assert_called_once_with({'nozzle_contact': 1, 'z_bottom': 1})
                board._control_query.assert_called_once_with(1, CONTROL_MODES.index('OFF'))


if __name__ == '__main__':
    unittest.main()
