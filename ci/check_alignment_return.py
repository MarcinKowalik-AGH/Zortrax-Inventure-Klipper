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
    def test_field_t1_can_finish_after_cycle_512(self):
        board = object.__new__(InventureMCU)
        board.reactor = Mock()
        board.reactor.monotonic.return_value = 10.
        factory = dict(token=19, xy_wizard=True, position=[71.77, 67.21, 137.])
        context = dict(tool=1, factory=factory)
        board.load_test_context = context
        board._control_send = Mock()
        board._z_home_inputs = Mock()
        action = dict(token=23, span=8020, repeats=201, start_steps=137*802, max_cycles=None)
        row = dict(owner=19, token=23, tool=1, active=1, status=0, reject=0, net_steps=535,
                   best_steps=534, cycles=512, non_improvements=68, up_steps=984, down_steps=449)
        for cycle, misses in ((512, 68), (644, 200)):
            board._control_send.return_value = dict(row, cycles=cycle, non_improvements=misses)
            self.assertIsNone(board._factory_nozzle_z_refine(context, action))
        finished = dict(row, active=0, status=1, net_steps=534, down_steps=450,
                        cycles=645, non_improvements=201)
        board._control_send.return_value = finished
        self.assertEqual(board._factory_nozzle_z_refine(context, action), finished)
        self.assertAlmostEqual(factory['position'][2], 137+534/802)
        board._z_home_inputs.assert_called_once_with({'z_bottom': 0, 'nozzle_contact': 1})
        board._control_send.return_value = dict(finished, non_improvements=200)
        with self.assertRaisesRegex(FactoryError, 'qualified probe window'):
            board._factory_nozzle_z_refine(context, action)
        self.assertNotEqual(board._nozzle_z_error(dict(status=5, cycles=512), True), 'z_contact_cycle_limit')
        factory['xy_wizard'] = False
        action['max_cycles'] = 512
        board._control_send.return_value = row
        with self.assertRaisesRegex(FactoryError, 'z_contact_cycle_limit'):
            board._factory_nozzle_z_refine(context, action)

    def test_oem_first_probe_waits_for_standby_nozzle(self):
        heaters = [dict(temperature=200., target=200.), dict(temperature=130., target=160.)]
        context = dict(tool=0, ready_since=None, hold_started=None, hold_duration=600.,
                       factory=dict(xy_wizard=True, dual_heaters=heaters, total_deadline=800.))
        ready = InventureMCU._dual_nozzle_heat_ready
        self.assertFalse(ready(None, context, 10., probe=True))
        self.assertIsNone(context['ready_since'])
        heaters[1]['temperature'] = 160.
        self.assertFalse(ready(None, context, 12., probe=True))
        self.assertTrue(ready(None, context, 14., probe=True))
        context['tool'] = 1
        heaters[1].update(target=200., temperature=200.)
        heaters[0]['temperature'] = 130.
        self.assertTrue(ready(None, context, 18., probe=True))

    def test_r0323_menu_temperature_order_and_fixed_geometry(self):
        model = fixture('OEM_R0323', OEM_WIZARD=1)
        result = model.run()
        observed = []
        for kind, tool, _, action in model.timeline:
            if kind == 'xy_set_temperature':
                observed.append((action['stage'], action['tool']))
            elif kind == 'dual_switch_tool':
                observed.append(('switch', 1))
            elif kind == 'nozzle_z_refine':
                observed.append(('probe', tool))
            elif kind == 'phase' and action['name'].startswith('PRINT_T'):
                observed.append(action['name'])
        self.assertEqual(observed, [
            ('probe', 0), ('probe', 0), ('print', 0), 'PRINT_T0_Y', ('approach', 1), 'PRINT_T0_X',
            ('switch', 1), ('restore', 0), ('probe', 1), ('probe', 1), ('probe', 1),
            ('print', 1), 'PRINT_T1_Y', 'PRINT_T1_X'])
        self.assertEqual(result['printed_segments'], {'T0': 28, 'T1': 28})
        for kind, tool, z, action in model.timeline:
            if kind == 'xy_set_temperature' and action['stage'] == 'print':
                ref = result['references']['T%d' % tool][-1]['release_steps_from_bottom']
                self.assertEqual(z, ref - 5 * Z_STEPS_PER_MM)
        for tool in (0, 1):
            lines = xy_pattern_segments(tool, model.xy)
            xs = [line['start'][0] for line in lines if line['axis']=='X' and line['line'] is not None]
            self.assertEqual(len(xs), 13)
            for i, x in enumerate(xs):
                self.assertAlmostEqual(x-xs[0], 5*i)
        for kw in ({'PRIME_LINES':1}, {'XY_STEP_MM':.10}, {'T0_FLOW':110}):
            with self.assertRaisesRegex(FactoryError, 'original r0323'):
                fixture('OEM_R0323', OEM_WIZARD=1, **kw)

    def test_r0323_material_preparation_matches_both_oem_profiles(self):
        model = fixture('OEM_R0323', OEM_WIZARD=1)
        result = model.run()
        self.assertTrue(result['cleaning_done'])
        self.assertEqual(xy_pattern_e_budget(model.xy), sum(round(abs(a.get('e', 0))*E_STEPS_PER_MM)
                                                            for _, _, _, a in model.timeline))
        for tool, plan in enumerate((model.p, model.t1_p)):
            module = 'prepare_material_t%d' % tool
            markers = [i for i, (kind, _, _, action) in enumerate(model.timeline)
                       if kind == 'module' and action['name'] == module]
            self.assertEqual(len(markers), 2)
            steps = model.timeline[markers[0]+1:markers[1]]
            moves = [a for kind, _, _, a in steps if kind == 'move']
            self.assertTrue(all(owner == tool for _, owner, _, _ in steps))
            pulses = [round(a['e'] * E_STEPS_PER_MM) for a in moves if a['e']]
            self.assertEqual(pulses, [-24000, (17280, 20160)[tool], 1036] + [2073]*23
                             + [(-1440, -3840)[tool]])
            cx, cy = plan['center_x'], plan['center_y']
            side = (1, -1)[tool]
            self.assertEqual([(a['x'], a['y']) for a in moves[:3]],
                             [(cx+side*30, cy-10), (cx+side*50, cy), (cx, cy)])
            strokes = [a for a in moves if round(a['e'] * E_STEPS_PER_MM) in (1036, 2073)]
            self.assertEqual([(a['x'], a['y']) for a in strokes],
                             [(cx-side*18, cy), (cx+side*18, cy)] * 12)
            self.assertTrue(all(a['speed'] == 50. for a in strokes))
            self.assertEqual([a['x'] for a in moves[-4:-1]],
                             [cx-side*50, cx+side*50, cx+side*23])
            self.assertTrue(all(a['y'] == plan['wipe_y'] for a in moves[-4:]))
        with self.assertRaisesRegex(FactoryError, 'extrusion budget'):
            xy_pattern_e_budget(fixture('OEM_R0323', OEM_WIZARD=1, T0_PROFILE='MATERIAL14').xy)

    def test_r0323_thermal_handoff_preserves_active_band(self):
        board = object.__new__(InventureMCU)
        board.reactor = Mock()
        board.reactor.monotonic.return_value = 10.
        temps = [219., 160.]
        board.panel_temperature = lambda tool, now: (temps[tool], 'valid')
        board._load_test_output = Mock()
        heaters = [dict(tool=tool, target=target, restore_target=0., print_target=220.,
                        limit=240., xy_ceiling=230., duty=0, temperature=temperature,
                        start_temperature=temperature, stage_start=0., xy_cooling=False)
                   for tool, target, temperature in zip((0,1), (220.,160.), temps)]
        factory = dict(xy_wizard=True, dual_heaters=heaters, total_deadline=600.)
        c = dict(factory=factory, tool=0, ready_latched=True, reached_target=True, start=0.,
                 ready_since=5., hold_started=5., hold_duration=500.)
        board._xy_set_temperature(c, 1, 'approach')
        self.assertEqual(heaters[1]['target'], 200.)
        self.assertTrue(c['ready_latched'])
        self.assertTrue(board._dual_nozzle_heat_ready(c, 10.))
        c['tool'] = 1
        board._xy_set_temperature(c, 0, 'restore')
        self.assertEqual(heaters[0]['target'], 0.)
        board._xy_set_temperature(c, 1, 'print')
        self.assertFalse(board._dual_nozzle_heat_ready(c, 10.))
        heaters[1]['temperature'] = 220.
        self.assertFalse(board._dual_nozzle_heat_ready(c, 11.))
        self.assertTrue(board._dual_nozzle_heat_ready(c, 13.))
        temps[1] = 231.
        with self.assertRaisesRegex(ValueError, 'Invalid T1 temperature'):
            board._xy_set_temperature(c, 1, 'print')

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

    def test_retained_t0_overlay_rehomes_and_measures_before_any_extrusion(self):
        opts = dict(PRIME_LINES=1, XY_STEP_MM=.10)
        full = fixture('OEM_R0323', **opts)
        previous = full.run()['references']['T0'][-1]['release_mm_from_bottom']
        model = fixture('OEM_R0323', ACTION='OVERLAY_T1', T0_REFERENCE_MM=previous, **opts)
        result = model.run()
        self.assertEqual(result['printed_segments'], {'T1': 28})
        self.assertTrue(result['table_at_bottom'])
        self.assertEqual(model.position, 0)
        probes = [tool for kind, tool, _, _ in model.timeline if kind == 'nozzle_z_refine']
        self.assertEqual(probes, [0, 0, 1, 1, 1])
        first_e = next(i for i, (_, _, _, a) in enumerate(model.timeline) if a.get('e'))
        self.assertEqual(sum(kind == 'nozzle_z_refine' for kind, *_ in model.timeline[:first_e]), 5)
        self.assertFalse(any(a.get('e') for _, tool, _, a in model.timeline if tool == 0))
        def t1_extrusions(run):
            return [(height, a) for _, tool, height, a in run.timeline if tool == 1 and a.get('e')]
        self.assertEqual(t1_extrusions(model), t1_extrusions(full))
        self.assertEqual(xy_pattern_e_budget(model.xy), sum(round(abs(a['e']) * E_STEPS_PER_MM)
                         for _, a in t1_extrusions(full)))

    def test_overlay_refuses_missing_reference_and_changed_height(self):
        for options in ({'ACTION': 'OVERLAY_T1'}, {'ACTION': 'OVERLAY_T1', 'T0_REFERENCE_MM': 'nan'},
                        {'T0_REFERENCE_MM': 138.}, {'TOOL': 'T1'}):
            with self.subTest(options=options), self.assertRaises(FactoryError):
                xy_alignment_parameters(dict(options, X_MODE='OEM_R0323'))
        model = fixture('OEM_R0323', ACTION='OVERLAY_T1', T0_REFERENCE_MM=137.)
        with self.assertRaisesRegex(FactoryError, 'Fresh T0 height'):
            model.run()
        self.assertFalse(any(a.get('e') for *_, a in model.timeline))
        with self.assertRaisesRegex(FactoryError, 'larger gap'):
            fixture('OEM_R0323', ACTION='OVERLAY_T1', T0_REFERENCE_MM=138., T1_GAP_MM=.7)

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
