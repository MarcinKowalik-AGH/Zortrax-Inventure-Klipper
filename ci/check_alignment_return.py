"""Replay the OEM tray-return and SERVICE release from the staged R30 host."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(Path(sys.argv.pop(1)) / 'klippy'), str(ROOT), str(ROOT / 'tests')]

from extras.inventure_factory_core import FactoryError
from extras.inventure_mcu import CONTROL_MODES, InventureMCU
from extras.inventure_nozzle_xy import NozzleXYProgram, xy_alignment_parameters
from test_orange_pi_nozzle_xy_core import XYPlan


def fixture(mode):
    model = XYPlan(xy_alignment_parameters({'X_MODE': mode}))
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
