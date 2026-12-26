"""Exercise the installed save commands and a wire-level MCU journal model."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from validate import read_config

runtime, config = map(Path, sys.argv[1:3])
sys.path.insert(0, str(runtime/'klippy'))
import reactor
from extras.inventure_counter_sync import CounterJournal, CounterSync
from extras.inventure_info_store import InfoStore
from extras.inventure_nozzle_offsets import (DUMP, FIELDS, NM, QUERY, RECOVERING, RESPONSE,
                                           STORAGE_RESPONSE, WRITE, Offsets, pad_values)
from extras.inventure_nozzle_xy import xy_alignment_parameters
from extras.inventure_nozzle_xyz import pad_xyz_candidate


def check_counter_recovery(temporary):
    journal = CounterJournal(InfoStore(temporary/'factory-info.json'))
    record = dict(serial='Z00001234', machine_id='r30-fixture', committed=0, last_minutes=82780,
                  pending=dict(source=0, expected=82780, target=82783, settings_crc=42))
    journal.save(record)
    state = dict(serial=0x1234, state=1, source=1, print_minutes=82780, settings_crc=96)
    snapshot = dict(identity=dict(machine_id=record['machine_id']), counters=dict(print_seconds=185.))
    calls = []

    def commit(args):
        calls.append(args)
        serial, source, expected, target, crc = args
        assert (serial, source, expected, crc) == (0x1234, 1, 82780, 96)
        state.update(source=1-source, print_minutes=target)
        return dict(status=0)

    sync = CounterSync()
    state['print_minutes'] += 1
    try:
        sync.run(snapshot, journal.load, journal.save, lambda: state.copy(), commit, runtime=True)
    except ValueError as exc:
        assert 'counter changed during a pending transaction' in str(exc)
    else:
        raise AssertionError('Changed factory minute count allowed an ambiguous write')
    state['print_minutes'] -= 1
    sync.run(snapshot, journal.load, journal.save, lambda: state.copy(), commit, runtime=True, allow_new=False)
    assert sync.status == 'AWAITING_IDLE' and sync.pending and not calls and journal.load() == record
    atomic_replace = journal.atomic_replace

    def interrupted(path, raw):
        atomic_replace(path, raw)
        if path == journal.path:
            raise OSError('Interrupted after the primary journal rename')

    with patch.object(journal, 'atomic_replace', side_effect=interrupted):
        try:
            sync.run(snapshot, journal.load, journal.save, lambda: state.copy(), commit, runtime=True)
        except OSError as exc:
            assert 'Interrupted' in str(exc)
        else:
            raise AssertionError('Failed durable receipt allowed an MCU write')
    assert not calls and journal._read(journal.checkpoint) == record
    assert journal.load()['pending'] == dict(source=1, expected=82780, target=82783, settings_crc=96)
    sync = CounterSync()
    sync.run(snapshot, lambda: journal.load_for_sync(True), journal.save, lambda: state.copy(), commit, runtime=True)
    assert sync.status == 'SYNCED' and not sync.pending and sync.committed_seconds == 180
    assert journal.load() == dict(record, last_minutes=82783, committed=3, pending=None)
    assert journal._read(journal.path) == journal._read(journal.checkpoint)
    sync.run(snapshot, journal.load, journal.save, lambda: state.copy(), commit, runtime=True)
    assert len(calls) == 1
    print('PASS queued factory minutes survive a bank/CRC change, interrupted journal rename and restart')


def exercise(printer, loop, temporary):
    check_counter_recovery(temporary)
    gc = printer.lookup_object('gcode')
    board = printer.lookup_object('inventure_mcu')
    tools = printer.lookup_object('inventure_tools')
    owner = printer.lookup_object('inventure_nozzle_offsets')
    printer.get_start_args()['config_file'] = str(temporary/config.name)
    owner.root = temporary
    owner.path = temporary/owner.path.name
    pad = temporary/'inventure_nozzle_pad.json'
    xy = temporary/'inventure_nozzle_xy.json'
    shutil.copyfile(config.with_name(pad.name), pad)
    original = json.loads(pad.read_text())
    xy.write_text(json.dumps(dict(schema=1, residual_mm={'X':.21, 'Y':-.50})))
    original_values = pad_values(original)
    reports = []
    gc.register_output_handler(reports.append)
    gc._handle_ready()
    run = gc.run_script_from_command

    def reject(line, notice):
        try:
            run(line)
        except printer.command_error as exc:
            assert notice in str(exc), str(exc)
        else:
            raise AssertionError('Expected refusal for '+line)

    memo = dict(revision=0, board_id=2314, values=(0, 0, 0, 0, 0, 0), writes=0,
                attempts=0, status=0, flash_pending=None, queue_next=False)
    admission, lost_reply = 'heater', False

    def wire(args, *, write=False, retry=True):
        nonlocal lost_reply
        if write:
            assert not retry
            memo['attempts'] += 1
            token, uid, revision, *values = args
            assert uid == memo['board_id']
            target = Offsets.decode(values).encode()
            if memo['status'] == RECOVERING:
                assert revision + 1 == memo['revision'] and target == memo['values']
                memo['status'] = 0
            elif memo.pop('queue_next', False):
                assert revision == memo['revision']
                memo['flash_pending'] = target
                return dict(token=token, status=11)
            else:
                assert revision == memo['revision']
                memo.update(revision=revision+1, values=target, writes=memo['writes']+1)
                if lost_reply:
                    lost_reply = False
                    raise printer.command_error('Injected lost write response')
        return dict(token=args[0], status=memo['status'], board_id=memo['board_id'], revision=memo['revision'],
                    **dict(zip(FIELDS, memo['values'])))

    def lookup(command, response, **kw):
        if command == DUMP:
            assert response == STORAGE_RESPONSE and kw['is_async']
            return SimpleNamespace(send=lambda args, **flags:
                dict(token=args[0], flash_kib=256, dev_id=0x411, backend=1))
        assert command in (QUERY, WRITE) and response == RESPONSE and kw['is_async']
        return SimpleNamespace(send=lambda args, **flags: wire(args, write=command == WRITE, **flags))

    board.mcu.get_constants = lambda: dict(INVENTURE_NOZZLE_OFFSETS_ABI=1, INVENTURE_NOZZLE_OFFSETS_BANKS_ABI=1)
    board.mcu.lookup_query_command = lookup
    owner.connect()
    owner.ready()
    owner._write_blocker = lambda now: admission

    run('INVENTURE_NOZZLE_OFFSETS')
    assert owner.get_status(0)['storage'] == dict(flash_kib=256, dev_id='0x411', backend='factory_AB')

    def commit_tick():
        return owner._tick(loop.monotonic())

    commit_tick()
    assert owner.path.is_file() and owner.get_status(0)['waiting'] == 'heater' and not memo['attempts']
    try:
        owner.for_print((1,))
    except ValueError as exc:
        assert 'pending MCU save' in str(exc)
    else:
        raise AssertionError('T1 accepted an unacknowledged installation')
    assert owner.for_print((0,)) == (None, None, 0)
    # Reconnect with the durable intent, then drop the first write reply.
    owner.pending = None
    owner.ready()
    admission, lost_reply = None, True
    commit_tick()
    assert memo['writes'] == 1 and owner.path.is_file()
    commit_tick()
    assert memo['writes'] == 1 and not owner.path.exists()
    assert owner.for_print((1,)) == (tuple(v/NM for v in original_values), 'PAD', 1)
    assert memo['values'][-2:] == (210000, -500000)
    assert json.loads(pad.read_text()) == original

    # Tune uses the real operator menu prompt for OEM XY and the existing PAD
    # macro for FULL. Exercise both entry points without starting real motion.
    menu = board.zortrax

    def select(label):
        menu.view.selected = [text for text, _ in menu.view.options].index(label)
        menu.view.released = True
        command = menu.panel_select_command(True)
        run(command)
        return command

    def open_custom():
        run('INVENTURE_KLIPPER_CALIBRATION')
        assert menu.view.title == 'Nozzle offsets / PAD' and menu.menu_dialog_requested

    def start_choice():
        menu.view.selected = [text for text, _ in menu.view.options].index('Checked / Start FULL')
        menu.view.released = True
        return menu.panel_select_command(True)

    host_source = (runtime/'klippy/extras/inventure_mcu.py').read_text()
    abi2 = "getattr(self,'alignment_stages_abi',0) != 2" in host_source
    independent = 'NOMINAL_10_8' in host_source
    start_full = ('INVENTURE_PAD_CALIBRATE ACTION=START MODE=FULL SCAN=SWEEP PREP=EMPTY '
                  'ACK=PAD_GEOMETRY_MEASURED T0_PAD_X=81.70 T0_PAD_Y=68.20 T1_PAD_X=70.80 T1_PAD_Y=68.70 '
                  'T0_Z_MAX=139.50 T1_Z_MAX=137.95 Z_CLEARANCE_MM=1 EDGE_TOLERANCE_MM=0.1 PROCEDURE_TIMEOUT=3600')
    start_hot = start_full.replace('PREP=EMPTY', 'PREP=RETRACT') + (
        ' T0_TARGET=230 T0_RETRACT_MM=25.5 T1_TARGET=235 T1_RETRACT_MM=35')
    board.nozzle_pad_abi = board.nozzle_pad_sweep_abi = board.nozzle_pad_sweep_timeout_abi = 1
    board.nozzle_pad_measurement_band_c = (90., 110.)
    start = []

    def factory_start(gcmd, **request):
        start.append(request['operation'])
        return dict(factory=dict(phase='Z_PAD_T0'))

    def stop(gcmd):
        board._nozzle_z_finish('stopped', reason='operator_stop')

    with patch.multiple(board, allow_actuators=True, door_policy_global=True,
                        _factory_motion_available=lambda tool: True, _factory_start=factory_start,
                        _enter_operator_service=lambda: None, cmd_control_stop=stop), \
            patch.dict(board.commands, factory_session=object()), \
            patch.object(board, '_door_policy_query', return_value=dict(
                reject=None, enabled=True, front_door_closed=False, lid_closed=True)) as door:
        reject(start_full, 'both doors closed')
        reject(start_hot, 'both doors closed')
        assert not start
        open_custom()
        select('FULL / empty nozzles')
        assert ('Both nozzles are empty', None) in menu.view.options
        assert ('T0 X81.70 Y68.20 mm', None) in menu.view.options
        assert ('Z max T1 137.95 mm', None) in menu.view.options
        reject(start_choice(), 'both doors closed')
        assert not start
        door.return_value['front_door_closed'] = True
        if independent:
            with patch.object(owner, 'xy_baseline', side_effect=AssertionError('OEM used for FULL')):
                for command, t1 in ((start_hot, (70.8, 68.7)),
                                    (start_hot.replace(' T1_PAD_X=70.80 T1_PAD_Y=68.70', ''),
                                     (70.9, 68.2))):
                    run(command)
                    plan = board.nozzle_pad_run['measurement_settings']['pad_xy_mm']
                    assert plan['T0'] == [81.7, 68.2]
                    assert tuple(round(val, 6) for val in plan['T1']) == t1
                    run('INVENTURE_PAD_CALIBRATE ACTION=STOP')
            print('PASS independent FULL, explicit tray centres and nominal fallback')
        for command, prep, targets, retract in (
                (start_full, 'EMPTY', {'T0': 100., 'T1': 100.}, (0., 0.)),
                (start_hot, 'RETRACT', {'T0': 230., 'T1': 235.}, (25.5, 35.))):
            run(command)
            status = owner.get_status(0)['calibration']
            pad_run = board.nozzle_pad_run
            params = pad_run['params']
            assert start[-1] == 'NOZZLE_PAD_CALIBRATION'
            assert params['prep'] == prep and params['scan'] == 'SWEEP'
            assert params['z_max_mm'] == (139.5, 137.95) and params['retract_mm'] == retract
            assert params['z_clearance_mm'] == 1. and params['edge_tolerance_mm'] == .1
            assert pad_run['hot_targets_c'] == targets and pad_run['measurement_target_c'] == 100.
            assert pad_run['measurement_settings']['procedure_timeout_s'] == 3600.
            assert status['busy'] and status['pad']['can_stop'] and status['pad']['stage'] == 'Z_PAD_T0'
            assert status['geometry'][0][:2] == [round(v, 4) for v in original['measurements']['T0']['center_xy_mm']]
            run('INVENTURE_PAD_CALIBRATE ACTION=STOP')
            assert owner.get_status(0)['calibration']['pad']['phase'] == 'stopped'
            assert not owner.get_status(0)['calibration']['busy']

        # The installed macro and real token-bound OLED choices share the same
        # owner. Cancelling review must not start anything; reused tokens fail.
        before = len(start)
        open_custom()
        select('FULL / empty nozzles')
        expired = start_choice()
        select('No / Back')
        reject(expired, 'expired')
        assert len(start) == before
        with patch.object(board, 'hotend_maintenance',
                          SimpleNamespace(refit_needed='T0', run=None, worker=None, owns_worker=lambda: False),
                          create=True):
            menu.view.selected = [text for text, _ in menu.view.options].index('FULL / empty nozzles')
            menu.view.released = True
            reject(menu.panel_select_command(True), 'nozzle is fitted')
        assert len(start) == before
        open_custom()
        select('FULL / empty nozzles')
        select('Checked / Start FULL')
        params = board.nozzle_pad_run['params']
        assert params['prep'] == 'EMPTY' and params['z_max_mm'] == (139.5, 137.95)
        assert params['retract_mm'] == (0., 0.) and menu.view.data['klipper_calibration_progress']
        menu.view.selected = [text for text, _ in menu.view.options].index('Stop measurement')
        token, chosen = menu.view.token, menu.view.selected
        deadline = menu.view.deadline
        menu._tick(loop.monotonic())
        assert menu.view.token == token and menu.view.selected == chosen and menu.view.deadline >= deadline
        select('Stop measurement')
        assert board.nozzle_pad_run['phase'] == 'stopped' and len(start) == before+1

        # Main controls stay authoritative for HOT, with no guessed retract.
        heaters = [printer.lookup_object(name).get_heater() for name in ('extruder', 'extruder1')]
        with patch.multiple(heaters[0], target_temp=227., inventure_operator_target=227., create=True), \
                patch.multiple(heaters[1], target_temp=233., inventure_operator_target=233., create=True):
            open_custom()
            select('FULL / hot retract')
            assert ('T0 target: 227 C (main)', None) in menu.view.options
            assert ('T1 target: 233 C (main)', None) in menu.view.options
            assert all(label != 'Review FULL calibration' for label, _ in menu.view.options)
            for label, value in (('T0 retract: choose', '26 mm'), ('T1 retract: choose', '35 mm')):
                select(label)
                select(value)
            select('Review FULL calibration')
            select('Checked / Start FULL')
            pad_run = board.nozzle_pad_run
            assert pad_run['hot_targets_c'] == {'T0': 227., 'T1': 233.}
            assert pad_run['params']['retract_mm'] == (26., 35.)
            select('Stop measurement')
        assert len(start) == before+2
        assert any('// action:prompt_begin Hot retract setup' in line for line in reports)

    with patch.object(menu, '_xy_available', return_value=True):
        run('INVENTURE_ZORTRAX OP=OPEN ACTION=alignment PROMPT=1')
        assert menu.view.kind == 'confirm' and menu.view.title == 'Print XY test pattern?'
        run('INVENTURE_ZORTRAX OP=BACK')
    print('PASS installed Klipper macro/OLED FULL empty and hot, explicit review, doors/refit, stale tokens, stable progress and stop')

    from extras.inventure_nozzle_xy import xy_pattern_segments
    old_xy = owner.xy_baseline()
    tools.jam = board.filament_jam
    tools.operator_settings = board.operator_settings
    raw = {'t0_a': 1, 't1_a': 1, 'tray': 0, 'bin': 0}
    with patch.object(board, 'nozzle_xy_available', return_value=True), \
            patch.object(board, '_factory_motion_available', return_value=True), \
            patch.object(board, '_fresh_inputs', return_value={'raw': raw}), \
            patch.object(board, '_enter_operator_service') as enter_service, \
            patch.object(board, '_factory_start', side_effect=factory_start), \
            patch('extras.inventure_spool_load.main_temperature', side_effect=lambda board, tool: (223., None)[tool]):
        for abi in ((0, 1) if abi2 else (0,)):
            with patch.object(board, 'alignment_stages_abi', abi, create=True):
                run('INVENTURE_NOZZLE_ALIGNMENT')
                menu.view.selected = [text for text, _ in menu.view.options].index('Yes / Start')
                menu.view.released = True
                reject(menu.panel_select_command(True), 'Update the R30 OEM alignment MCU'
                       if abi2 else 'requires the R30 OEM alignment MCU')
        board.alignment_stages_abi = 2 if abi2 else 1
        for sensor, message in (('tray', 'Insert the build tray'), ('bin', 'Insert the waste bin')):
            for value in (1, None):
                with patch.dict(raw, {sensor: value}):
                    run('INVENTURE_NOZZLE_ALIGNMENT')
                    menu.view.selected = [text for text, _ in menu.view.options].index('Yes / Start')
                    menu.view.released = True
                    reject(menu.panel_select_command(True), message)
        enter_service.assert_not_called()
        for tool in (0, 1):
            with patch.dict(raw, {'t%d_a' % tool: 0}):
                run('INVENTURE_NOZZLE_ALIGNMENT')
                menu.view.selected = [text for text, _ in menu.view.options].index('Yes / Start')
                menu.view.released = True
                reject(menu.panel_select_command(True), 'Load filament in T%d' % tool)
                enter_service.assert_not_called()
                assert 'NOZZLE_XY_PRINT' not in start and getattr(board, 'nozzle_xy_run', None) is None
        # Match the normal print policy. The external override cannot bypass
        # presence for a cassette, or turn a missing input sample into a pass.
        with patch.dict(board.operator_settings.store.value, ignore_material_endstops=True), \
                patch.object(tools.jam.monitor, 'source', side_effect={'T0': 'EXTERNAL', 'T1': 'CASSETTE'}.__getitem__):
            direct = 'INVENTURE_NOZZLE_XY_TEST ACTION=START ACK=XY_PATTERN_SURFACE_READY'
            with patch.dict(raw, t0_a=0, t1_a=0):
                reject(direct, 'Load filament in T1')
                reject('INVENTURE_NOZZLE_XY ACTION=START PRIME_LINES=1 ACK=XY_PATTERN_SURFACE_READY',
                       'Load filament in T1')
            with patch.dict(raw, clear=True):
                reject(direct, 'Load filament in T0')
            enter_service.assert_not_called()
        overlay = ('INVENTURE_NOZZLE_XY ACTION=OVERLAY_T1 X_MODE=OEM_R0323 '
                   'T0_REFERENCE_MM=138.1 PRIME_LINES=1')
        reject(overlay, 'ACK=T0_PATTERN_FIXED')
        reject('INVENTURE_NOZZLE_XY ACTION=START TOOL=T1 ACK=XY_PATTERN_SURFACE_READY',
               'Use ACTION=OVERLAY_T1')
        enter_service.assert_not_called()
        for result, phase in ((dict(success=False, reason='z_contact_cycle_limit'), 'failed'),
                              (dict(success=True, printed_segments={'T0': 28, 'T1': 28}), 'failed'),
                              (dict(success=True, printed_segments={'T1': 28}), 'overlay_done')):
            run(overlay+' ACK=T0_PATTERN_FIXED')
            batch = board.nozzle_z_context
            batch['child']['factory']['result'] = result
            board._nozzle_z_tick(batch, loop.monotonic())
            status = board.nozzle_xy_status()
            assert status['phase'] == phase and not status['coordinate_saved']
            assert status['printed_segments'] == ({'T1': 28} if phase == 'overlay_done' else None)
            reject('INVENTURE_NOZZLE_XY ACTION=APPLY ACK=XY_PATTERN_READ RUN_ID='+status['run_id'],
                   'after the pattern has printed')
        assert owner.xy_baseline() == old_xy
        print('PASS diagnostic T1 overlay handles probe failure and segment counts and preserves offsets')
        enter_service.reset_mock()
        reject('INVENTURE_NOZZLE_ALIGNMENT X_MODE=DIFFERENTIAL_X', 'Unknown procedure parameter')
        reject('INVENTURE_NOZZLE_ALIGNMENT XY_STEP_MM=0.10', 'Unknown procedure parameter')
        run('INVENTURE_NOZZLE_ALIGNMENT'+(' T0_TARGET=230 T1_TARGET=230' if abi2 else ''))
        select('Yes / Start')
    enter_service.assert_called_once()
    xy_run = board.nozzle_xy_run
    assert xy_run['phase'] == 'printing'
    if start[-1] == 'NOZZLE_XY_PREPARE':
        batch = board.nozzle_z_context
        expected = {'XYZ_T0_RETRACT': -4800, 'XYZ_T1_RETRACT': -4800}
        legs = {'alignment_wipe_t%d_%d_%d' % (t,t+1,i): {'reason':'completed'}
                for t in (0,1) for i in (1,2,3)}
        # A guard stop or incomplete E receipt must never start the XY session.
        def prep_result(bad=False):
            return dict(result=dict(success=True, terminal='NOZZLE_XY_PREPARE',
                table_at_bottom=True, cleaning_done=True), phase='DONE',
                e_steps_by_phase=expected, e_sent_steps=-9599 if bad else -9600,
                motion_legs=legs)
        batch['child']['factory'] = prep_result(True)
        with patch.object(board,'_control_abort') as stop_prep:
            board._nozzle_z_tick(batch,loop.monotonic())
            stop_prep.assert_called_once()
        assert board.nozzle_xy_run['phase']=='failed' and start[-1]=='NOZZLE_XY_PREPARE'
        with patch.object(board,'_factory_motion_available',return_value=True), \
                patch.object(board,'nozzle_xy_available',return_value=True), \
                patch.object(board,'_fresh_inputs',return_value={'raw':raw}), \
                patch.object(board,'_enter_operator_service') as enter_again, \
                patch.object(board,'_resume_alignment_service',create=True) as resume_alignment, \
                patch.object(board,'_factory_start',side_effect=factory_start), \
                patch('extras.inventure_spool_load.main_temperature',side_effect=lambda board,tool:(223.,None)[tool]):
            run('INVENTURE_NOZZLE_ALIGNMENT'+(' T0_TARGET=230 T1_TARGET=230' if abi2 else ''))
            select('Yes / Start')
            batch=board.nozzle_z_context
            assert start[-1]=='NOZZLE_XY_PREPARE'
            batch['child']['factory']=prep_result()
            board._nozzle_z_tick(batch,loop.monotonic())
            assert enter_again.call_count==1
            resume_alignment.assert_called_once_with(batch)
        xy_run=board.nozzle_xy_run
        assert xy_run['preparation']['retract_e_steps']==expected
        assert len(xy_run['preparation']['completed_wipes'])==6
        assert xy_run['phase']=='printing'
        print('PASS OEM alignment hot preparation receipts and guarded handoff; incomplete retract refused')
    assert start[-1] == 'NOZZLE_XY_PRINT'
    if abi2:
        for _, settings in board.nozzle_z_context['parameters'].values():
            assert settings['z_stable_cycles'] == 201 and settings['z_max_cycles'] is None
        print('PASS ABI 2 OEM wizard, T0 and T1 use 201 consecutive releases')
    if abi2:
        assert xy_run['targets_c'] == {'T0':230.,'T1':230.}
        print('PASS explicit T0_TARGET=230 T1_TARGET=230 on the actual alignment macro')
    else:
        assert xy_run['targets_c'] == {'T0': 223., 'T1': board.oem_xy_defaults[1] or 230.}
    params = xy_run['params']
    assert params['x_mode'] == 'OEM_R0323' and params['oem_wizard']
    assert params['step_mm'] == .05 and not params['prime_lines']
    if independent:
        assert old_xy == {'X':.21, 'Y':-.50}
        assert params['residual_mm'] == {'X':0.,'Y':0.}
        assert board.nozzle_xy_status()['pattern_residual_mm'] == params['residual_mm']
        assert board.nozzle_xy_status()['xy_origin'] == 'NOMINAL_10_8'
        assert [(p['z_probe_x'],p['z_probe_y']) for _,p in
                board.nozzle_z_context['parameters'].values()] == [(82.8,68.),(72.,68.)]
    stock = dict(params, x_mode='STOCK_REFERENCE')
    for tool in (0, 1):
        printed = xy_pattern_segments(tool, params)
        assert len(printed) == 28 and printed == xy_pattern_segments(tool, stock)
    assert xy_pattern_segments(1, params) != xy_pattern_segments(1, dict(params, x_mode='DIFFERENTIAL_X'))
    # Complete the modeled print, then drive the actual selection and save UI.
    loop.unregister_timer(board.nozzle_z_context['timer'])
    board.nozzle_z_context = None
    xy_run['phase'] = 'select'
    menu._running_view()
    from extras.inventure_oled_graphics import menu_wire
    assert menu.menu_dialog_requested and menu.view.selected == 7
    menu._sync_menu_dialog()
    assert any('most collinear lines printed on the left side' in line for line in reports)
    first = menu_wire(menu.view_status())
    for direction in [-1, -1]:
        menu.panel_move(direction)
    assert menu.view.selected == 9 and first != menu_wire(menu.view_status())
    menu.view.released = True
    run(menu.panel_select_command(True))
    assert xy_run['lines'] == {'Y': 2, 'X': None} and not owner.path.exists()
    assert menu.view.selected == 7 and menu.view_status()['alignment_axis'] == 'X'
    assert any('Selecting the right line saves' in line for line in reports)
    button = next(line for line in reversed(reports) if line.startswith('// action:prompt_button Line 6|'))
    run(button.split('|')[1])
    assert xy_run['lines'] == {'Y': 2, 'X': -1}
    assert owner.path.is_file() and menu.view.title == 'XY save queued'
    assert not board.nozzle_xy_status()['coordinate_saved']
    memo['queue_next'] = True
    commit_tick()
    assert owner.get_status(0)['waiting'] == 'MCU_write_queued'
    # Reset just after the destination became active and before the old bank
    # was erased. The same durable intent must resend the original revision.
    memo.update(revision=2, values=memo['flash_pending'], status=RECOVERING, writes=2)
    owner.pending = None
    owner.ready()
    commit_tick()
    assert board.nozzle_xy_status()['coordinate_saved'] and menu.view.title == 'Nozzle alignment'
    assert memo['writes'] == 2 and memo['status'] == 0
    # Line Y9 / X6 gives -0.10 / +0.05 from zero, including after a
    # restart between journal activation and erasure of the older bank.
    expected_xy = (-10.85, .10) if independent else (-11.06, .60)
    expected_oem = (.05, -.10) if independent else (.26, -.60)
    assert owner.for_print((0, 1)) == ((*expected_xy,original_values[2]/NM), 'OEM', 2)
    if independent:
        assert owner.get_status(0)['oem_xy_residual_mm'] == expected_oem
        assert tuple(memo['values'][1:4])==original_values
        print('PASS absolute XY from zero and unchanged PAD on real MCU journal model')
    print('PASS OLED OEM XY, 256 KiB storage selection, restart between activation and erase, retained PAD XYZ')

    # Save a different repeatable FULL result via the installed Fluidd macro.
    result = deepcopy(original)
    recovered_id = 'a' * 32
    result['run_id'] = recovered_id
    result['measurements']['T1']['center_xy_mm'][0] += .04
    result['measurements']['T1']['z_release_mm_from_pe12'] -= .15
    settings = result.setdefault('measurement_settings', dict(xy_repeat_mm=.08, z_repeat_mm=.05))
    result['candidate'] = pad_xyz_candidate(result['measurements'], settings)
    past = dict(result, phase='candidate', mode='FULL')
    board.nozzle_pad_run = dict(past, params=dict(prep=result['prep'], scan=result['scan']))
    archived = owner.get_status(0)
    board.nozzle_pad_run = None
    uid = 'A' * 24
    info_status = dict(identity_verified=True, mcu_uid=uid)
    info = SimpleNamespace(executor=SimpleNamespace(submit=lambda fn, *args: fn(*args)),
                           get_status=lambda now: info_status)
    log = temporary/'klippy.log'
    log.write_text('Args: old\nV9_NOZZLE_PAD '+json.dumps(past)
                   +'\nINVENTURE_NOZZLE_OFFSETS '+json.dumps(archived)
                   +'\nINVENTURE_INFO '+json.dumps(info_status)+'\nArgs: new\n')
    recover = f'INVENTURE_NOZZLE_OFFSETS ACTION=RECOVER_LOG RUN_ID={recovered_id}'
    with patch.dict(printer.get_start_args(), log_file=str(log)), \
            patch.dict(printer.objects, inventure_information=info), \
            patch.object(info, 'get_status', return_value=info_status) as info_read:
        info_read.return_value = dict(info_status, mcu_uid='B' * 24)
        reject(recover, 'No matching FULL candidate')
        info_read.return_value = info_status
        memo['revision'] += 1
        reject(recover, 'differ from the logged PAD baseline')
        memo['revision'] -= 1
        run(recover)
    assert not owner.path.exists() and memo['writes'] == 2 and json.loads(pad.read_text()) == original
    candidate = owner.get_status(0)['calibration']['pad']
    assert candidate['phase'] == 'candidate' and candidate['run_id'] == recovered_id
    assert candidate['carriage_mm'] == [v/NM for v in pad_values(result)]
    reject('INVENTURE_PAD_CALIBRATE ACTION=SAVE RUN_ID=old-pad ACK=PAD_RESULT_REVIEWED', 'RUN_ID')
    save_pad = f'INVENTURE_PAD_CALIBRATE ACTION=SAVE RUN_ID={recovered_id}'
    reject(save_pad, 'PAD_RESULT_REVIEWED')
    memo['revision'] += 1
    reject(save_pad+' ACK=PAD_RESULT_REVIEWED', 'changed after the logged result was reviewed')
    memo['revision'] -= 1
    open_custom()
    select('Review / save PAD')
    assert ('Candidate T1 carriage (mm)', None) in menu.view.options
    assert ('T0 reseat difference (mm)', None) in menu.view.options
    menu.view.selected = [text for text, _ in menu.view.options].index('Reviewed / Save PAD')
    menu.view.released = True
    expired_save = menu.panel_select_command(True)
    select('No / Back')
    reject(expired_save, 'expired')
    assert not owner.path.exists() and memo['writes'] == 2
    select('Review / save PAD')
    select('Reviewed / Save PAD')
    assert json.loads(pad.read_text()) == original and owner.path.is_file()
    commit_tick()
    shift = tuple(v/NM for v in pad_values(result))
    assert json.loads(pad.read_text())['run_id'] == recovered_id
    assert owner.for_print((1,)) == (shift, 'PAD', 3)
    assert owner.get_status(0)['oem_xy_residual_mm'] == expected_oem
    pad.unlink()
    xy.unlink()
    owner.last = None
    owner.ready()
    commit_tick()
    assert owner.for_print((1,)) == (shift, 'PAD', 3)
    run('INVENTURE_NOZZLE_OFFSETS')
    assert any('INVENTURE_NOZZLE_OFFSETS' in line and '"revision": 3' in line for line in reports)

    tools.print_start.pending = True
    reject('INVENTURE_NOZZLE_OFFSETS ACTION=SELECT SOURCE=OEM', 'preparing a file')
    tools.print_start.pending = False
    open_custom()
    select('Use OEM offsets')
    select('No / Back')
    assert owner.get_status(0)['source'] == 'PAD' and not owner.path.exists()
    select('Use OEM offsets')
    select('Yes / Use OEM')
    memo['board_id'] += 1
    attempts = memo['attempts']
    commit_tick()
    assert 'different MCU' in owner.error and memo['attempts'] == attempts
    memo['board_id'] -= 1
    commit_tick()
    assert owner.for_print((1,)) == ((*expected_xy, shift[2]), 'OEM', 4)
    print('PASS logged FULL candidate/reseat review, cancelled/stale saves, explicit OLED save and PAD/OEM selection, MCU restart/readback')

    if independent:
        # Repeat from actual menu entry points with OEM, PAD-only and
        # empty records. These are isolated wire-model fixtures.
        reference = [xy_pattern_segments(t, params) for t in (0,1)]
        saved_values = memo['values']
        old_pad = tuple(saved_values[1:4])
        prior = (11, -11030469, -990625, 476621, 230469, 790625)
        for previous in (saved_values, prior, (5,*old_pad,0,0), (0,0,0,0,0,0)):
            memo['values'] = previous
            if previous[0] == 0:
                memo['revision'] = 0
            before_writes = memo['writes']
            with patch.object(board, 'nozzle_xy_available', return_value=True), \
                    patch.object(board, '_factory_motion_available', return_value=True), \
                    patch.object(board, '_fresh_inputs', return_value={'raw':raw}), \
                    patch.object(board, '_enter_operator_service'), \
                    patch.object(board, '_factory_start', side_effect=factory_start), \
                    patch.object(owner, 'xy_baseline', side_effect=AssertionError('old XY used')), \
                    patch('extras.inventure_spool_load.main_temperature', return_value=None):
                run('INVENTURE_NOZZLE_ALIGNMENT T0_TARGET=230 T1_TARGET=230')
                select('Yes / Start')
                batch = board.nozzle_z_context
                fresh = board.nozzle_xy_run
                assert fresh['baseline'] == {'X':0.,'Y':0.}
                assert [xy_pattern_segments(t,fresh['params']) for t in (0,1)] == reference
                assert [(p['z_probe_x'],p['z_probe_y']) for _,p in
                        batch['parameters'].values()] == [(82.8,68.),(72.,68.)]
                assert start[-1] == 'NOZZLE_XY_PREPARE'
                assert memo['writes'] == before_writes and not owner.path.exists()
                # Model successful printing for the menu test. test_hot_transport
                # independently executes all 56 drawing segments.
                loop.unregister_timer(batch['timer'])
                board.nozzle_z_context = None
                fresh['phase'] = 'select'
                menu._running_view()
                if previous[0] in (5,0):
                    select('Line 7')
                    assert fresh['candidate']['residual_mm'] == {'X':0.,'Y':0.}
                    if previous[0] == 5:
                        rid = ' RUN_ID=' + fresh['run_id']
                        run('INVENTURE_NOZZLE_XY ACTION=LINE AXIS=X LINE=0' + rid)
                        assert fresh['candidate']['residual_mm'] == {'X':0.,'Y':0.}
                        with patch.dict(memo, revision=memo['revision'] + 1):
                            reject('INVENTURE_NOZZLE_XY ACTION=APPLY ACK=XY_PATTERN_READ' + rid,
                                   'revision changed')
                        assert not owner.path.exists() and memo['writes'] == before_writes
                        menu._running_view()  # Refresh after the direct diagnostic command.
                    select('Stop / cancel')
                    select('Yes / stop')
                    assert fresh['phase'] == 'stopped' and memo['values'] == previous
                    assert not owner.path.exists()
                    continue
                select('Line 9')
                assert not owner.path.exists()
                select('Line 6')
                assert fresh['candidate']['residual_mm'] == {'X':.05,'Y':-.10}
                commit_tick()
                assert tuple(memo['values'][-2:]) == (50000,-100000)
                assert tuple(memo['values'][1:4]) == tuple(previous[1:4])
                if previous == saved_values:
                    assert memo['writes'] == before_writes
        print('PASS identical T0/T1 paths with 4 histories, repeated XY unchanged, no write on cancel')


if __name__ == '__main__':
    loop = reactor.Reactor()
    printer = read_config(loop, config, 'offline-nozzle-nvm-replay')
    try:
        with TemporaryDirectory(prefix='inventure-offset-replay-') as name:
            exercise(printer, loop, Path(name))
    finally:
        printer.lookup_object('aio_executor')._handle_disconnect()
        loop.finalize()
