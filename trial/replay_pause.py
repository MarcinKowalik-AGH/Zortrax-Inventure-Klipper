"""Pause/resume assertions used by the staged R30 Klipper replay."""
from types import SimpleNamespace
from unittest.mock import patch
from extras.inventure_cartridge_rfid import cassette_reader


def exercise_cassette_inlet(case, tools, io, messages, callbacks):
    pause, sd = tools.print_pause, tools.sd
    reader = cassette_reader(tools.printer)
    menu = tools.board.zortrax
    run = tools.gcode.run_script_from_command
    ctx = pause.context
    tool, job, cursor = ctx.print_tool, sd.current_file, sd.file_position
    row = io.rows[tool]
    identity = ctx.reload_identity
    record = reader.stock.rows[identity]
    steps = record.steps

    assert not io.forward_windows and reader.print_identity(tool) == identity
    assert len(callbacks) == 1
    callbacks.pop()(io.now)
    assert not pause.busy and ctx.entered, pause.status()
    assert ctx.file_position == sd.file_position == cursor and sd.current_file is job
    windows = io.forward_windows
    assert all(selected == tool for selected, _, _ in windows)
    jam = 'T%d CASSETTE_JAM' % tool
    if case == 'ok':
        assert len(windows) == 5 and len({window[2] for window in windows}) == 1
        assert sd.is_active() and pause.context is None and not ctx.needs_flow
        assert reader.loaded_tag(tool).identity() == identity and record.steps > steps
        assert reader.print_identity(tool) == identity and pause.monitor.owned_tool == 'T%d' % tool
        assert tuple(tools.head.get_position()[:3]) == ctx.position[:3] and tools.bound_tool == tool
        assert not any('Filament is flowing' in line or jam in line for line in messages)
        assert any('cassette loaded. Resuming print' in line for line in messages)
    else:
        assert not sd.is_active() and ctx.phase == 'paused' and ctx.material is None and ctx.needs_flow == {tool}
        assert not reader.segment and not pause.can_resume(ctx) and not pause.monitor.owned_tool and not row['mode']
        assert any(jam in line for line in messages) == (case == 'timeout')
        if case == 'timeout':
            assert len(windows) == 4 and all(window[2] == row['forward'] for window in windows)
            ends = [window[1] for window in windows] + [io.now]
            assert all(b-a >= io.portion_ms[tool] * .001 for a, b in zip(ends, ends[1:]))
            assert menu.view.title == 'T%d cassette jam' % tool and 'Cassette load' in dict(menu.view.options)
            assert record.steps == steps and pause.heaters[tool].target_temp == ctx.targets[tool]
        elif case in ('lid_during_feed', 'changed_after_feed'):
            assert menu.view.title == 'Failed' and pause.heaters[tool].target_temp == 0.
            if case == 'lid_during_feed':
                assert len(windows) == 1 and row['forward'] == windows[0][2] and record.steps == steps
            else:
                assert len(windows) == 5 and record.steps > steps
                assert 'cassette changed during automatic loading' in ctx.message
        else:
            assert not windows and 'Cassette load' in dict(menu.view.options)
            reason = {'lid_open': 'Close the front door and lid', 'changed': 'cassette changed',
                      'low_stock': 'cassette needs'}[case]
            assert any('automatic cassette load not started' in line and reason in line for line in messages)
        run('CANCEL_PRINT')
    print('PASS parked cassette inlet recovery T%d %s' % (tool, case))


def exercise_pcb(case, tools, raw, io, messages, callbacks, pcb, rear):
    pause, sd, thermal = tools.print_pause, tools.sd, tools.print_thermal
    gcode = tools.gcode
    run = gcode.run_script_from_command
    job, cursor = sd.current_file, sd.file_position
    hold = thermal.hold
    assert hold is not None and sd.print_stats.state == 'paused' and not sd.is_active()
    command = job.buffer.getvalue()[cursor:].splitlines()[0].decode('utf-8')
    assert command == (';LAYER_CHANGE' if case == 'layer' else 'G1 Y60 E.2 F600'), command
    assert all(heater.target_temp == 0. for heater in pause.heaters + thermal.chamber.zones)
    assert rear == [1.] and len(callbacks) == 1
    callbacks.pop()(io.now)
    ctx = pause.context
    assert ctx.entered and ctx.file_position == cursor and ctx.targets == hold.nozzles
    assert '// action:prompt_begin Head PCB cooling' in messages
    assert tools.board.zortrax.view.title == 'Head PCB cooling'
    assert 'Resume this print' not in dict(tools.board.zortrax.view.options)
    assert not pause.can_resume(ctx)
    try:
        run('M104 S210')
    except tools.printer.command_error as exc:
        assert 'Head PCB cooling owns the heaters' in str(exc), exc
    else:
        raise AssertionError('The PCB cooling pause allowed a manual heating command')
    if case == 'cancel':
        run('CANCEL_PRINT')
        assert thermal.hold is None and thermal.cooldown is None and rear == [1., 0.]
        assert not callbacks and sd.print_stats.state == 'cancelled'
        return

    def cool():
        pcb[0] = thermal.profile[3] - 1.
        thermal.tick(io.now)
        assert not callbacks
        io.now += 2.25
        thermal.tick(io.now)

    pcb[0] = thermal.profile[3]
    thermal.tick(io.now)
    assert not callbacks and not pause.can_resume(ctx)
    if case == 'door':
        raw['lid'] = 0
    cool()
    if case == 'sensor_lost':
        assert not callbacks and pause.can_resume(ctx)
        run('RESUME')
    else:
        assert len(callbacks) == 1
        callbacks.pop()(io.now)
        if case == 'door':
            assert not callbacks and sd.current_file is job and sd.file_position == cursor
            assert ctx.phase == 'paused' and 'Close the front door and lid' in ctx.message
            raw['lid'] = 1
            run('RESUME')
    assert len(callbacks) == 1
    callbacks.pop()(io.now)
    if case == 'reheat_trip':
        assert not callbacks and ctx.phase == 'paused' and sd.file_position == cursor
        assert thermal.hold is hold and not hold.reheating and not hold.automatic
        assert all(h.target_temp == 0. for h in pause.heaters + thermal.chamber.zones)
        assert tools.head.get_position()[:3] == list(ctx.expected[:3])
        cool()
        assert not callbacks
        run('RESUME')
        callbacks.pop()(io.now)
    assert thermal.hold is None and rear == [1., 0.]
    assert sd.is_active() and sd.current_file is job and sd.file_position == cursor
    assert tools.bound_tool == ctx.print_tool and tuple(tools.head.get_position()[:3]) == ctx.position[:3]
    assert tuple(h.target_temp for h in pause.heaters) == hold.nozzles
    assert thermal.chamber_targets() == hold.zones
    print('PASS head PCB pause, preserved SD cursor and guarded native return:', case)


def exercise(scenario, tools, raw, io, moves, messages, callbacks, rfid_material=False):
    pause, sd = tools.print_pause, tools.sd
    menu, gcode = tools.board.zortrax, tools.gcode
    run = gcode.run_script_from_command
    job, cursor = sd.current_file, sd.file_position
    saved = pause.context.saved_state
    print_tool = tools.bound_tool
    baseline = len(moves)
    runout = scenario.startswith('runout_')
    jam = scenario in ('extruder_jam', 'cassette_jam')
    quick_change = jam or scenario in ('runout_inlet', 'runout_cassette')
    explicit_change = scenario in ('m600', 'm600_t1', 'oled_change', 'fluidd_change', 'pause_then_change')
    macro = scenario in ('macro_cassette', 'macro_external')

    def public_macro(command):
        # PRINT_START's long cassette load is modeled by replay.py. Public
        # commands must instead reach the installed host dispatcher/idle guard.
        board = tools.board
        with patch.multiple(board, _factory_start=type(board)._factory_start.__get__(board),
                            factory_motion_abi=1, factory_motion_max_hz=125000, factory_motion_tools=3,
                            factory_feed_clock=1, create=True), \
                patch.dict(board.commands, factory_session=SimpleNamespace()):
            run(command)

    def work():
        assert len(callbacks) == 1
        callbacks.pop()(io.now)
        assert not pause.busy, pause.status()

    def reject(command, reason):
        try:
            run(command)
        except tools.printer.command_error as exc:
            assert reason in str(exc), str(exc)
        else:
            raise AssertionError('Expected refusal for '+command)

    def choose(caption, oled=False):
        if oled:
            menu.view.selected = [label for label, _ in menu.view.options].index(caption)
            command = menu.panel_select_command(True)
        else:
            prefix = '// action:prompt_button '+caption+'|'
            command = next(line[len(prefix):] for line in reversed(messages) if line.startswith(prefix))
        run(command)

    assert sd.print_stats.state == 'paused' and not sd.is_active()
    reject('RESUME', 'Wait for parking')
    if scenario == 'front_power':
        light = tools.board.operator_lighting
        masks = []
        light.command = SimpleNamespace(send=lambda args, reqclock: masks.append(args[0]))
        light._tick(io.now)
        assert light.state == 'paused' and masks == [5]
    work()
    ctx = pause.context
    assert ctx.phase == 'paused' and ctx.file_position == cursor, pause.status()
    assert sd.current_file is job and not sd.is_active()
    if scenario == 'front_power':
        light._tick(io.now)
        assert light.state == 'paused' and masks == [5]
        assert menu.view.kind == 'job'
        assert {'Resume this print', 'Stop this print', 'Change material'} <= dict(menu.view.options).keys()
        print('PASS PA15 uses the registered R30 PAUSE and retains purple when the job menu opens')
    if scenario == 'low_clearance':
        assert not ctx.entered and len(moves) == baseline
        reject('INVENTURE_PAUSE_MATERIAL', 'Wait for the nozzle to park')
    else:
        assert ctx.entered and ctx.expected[2] >= max(20., ctx.position[2]+5.)
        if runout or jam:
            reason = {'runout_cassette': 'filament missing', 'extruder_jam': 'extruder jam',
                      'cassette_jam': 'cassette jam'}.get(scenario, 'filament runout')
            expected = 'T%d %s' % (print_tool, reason)
            assert ctx.filament_message == menu.view.title == expected, (pause.status(), menu.view.title)
            assert '// action:prompt_begin '+expected in messages
            assert {'Spool unload', 'Spool load', 'Cassette unload', 'Cassette load'} <= {
                label for label, _ in menu.view.options}
            assert ctx.needs_flow == {print_tool}
            reject('RESUME', 'confirm flow')
            assert not ctx.retracted
            if not quick_change:
                choose('Back to print', oled=True)
                assert menu.view.title == expected and 'Resume this print' not in dict(menu.view.options)
                choose('Change material', oled=True)
                assert [row[0] for row in menu.view.options] == ['Back', 'Model', 'Support']
                if scenario == 'runout_cancel':
                    run('INVENTURE_ZORTRAX OP=BACK')
                else:
                    choose('Back', oled=True)
                assert menu.view.title == expected
        elif not explicit_change:
            assert menu.view.kind == 'job' and any(label == 'Change material' for label, _ in menu.view.options)
        assert ctx.expected[:2] == (ctx.params['center_x'], ctx.params['center_y'])
        crossed = [(a, b) for a, b in moves[baseline:] if a[:2] != b[:2]]
        assert crossed and all(a[2] == b[2] == ctx.expected[2] for a, b in crossed)

    if macro:
        profiles = tools.board.material_service.profiles
        source_before = [pause.monitor.source('T%d' % tool) for tool in (0, 1)]
        position_before, move_count = tuple(tools.head.get_position()), len(moves)
        tools.board.material_service.profiles = {
            'T0': dict(load_temp=213., unload_temp=214.),
            'T1': dict(load_temp=216., unload_temp=217.),
        }
        try:
            for tool in (0, 1):
                name = 'T%d' % tool
                pause.monitor.set_source(name, 'CASSETTE')
                for action in ('LOAD', 'UNLOAD'):
                    fallback = tools.board.material_service.profiles[name][action.lower()+'_temp']
                    for target, explicit, expected in (
                            (250., None, 250.), (250., 240., 240.),
                            (0., None, fallback), (0., 245., 245.)):
                        run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=%g'
                            % (('extruder', 'extruder1')[tool], target))
                        command = 'INVENTURE_%s TOOL=%s' % (action, name)
                        if explicit is not None:
                            command += ' TEMP=%g' % explicit
                        public_macro(command)
                        assert menu.view.title == '%s Cassette %s' % (name, action.lower())
                        assert 'Start at %g C' % expected in dict(menu.view.options)
                        assert ctx.material is None and not callbacks
                        assert sd.current_file is job and sd.file_position == cursor
                        assert tuple(tools.head.get_position()) == position_before and len(moves) == move_count
            public_macro('INVENTURE_LOAD TEMP=238')
            assert menu.view.title == 'Load cassette'
            choose('T1')
            assert menu.view.title == 'T1 Cassette load' and 'Start at 238 C' in dict(menu.view.options)
            pause.monitor.set_source('T0', 'EXTERNAL')
            public_macro('INVENTURE_UNLOAD')
            assert menu.view.title == 'Unload cassette'
            choose('T0')
            assert menu.view.title == 'T0 Spool unload'
            # Changing the main setpoint repeats review, including explicit TEMP.
            public_macro('INVENTURE_LOAD TOOL=T1 TEMP=238')
            run('SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=248')
            choose('Start at 238 C')
            assert ctx.material is None and not callbacks
            assert 'Start at 238 C' in dict(menu.view.options)
            ctx.failed_cassette_loads.add(1)
            try:
                public_macro('INVENTURE_LOAD TOOL=T1 TEMP=238')
                choose('Filament reinserted')
                assert 'Start at 238 C' in dict(menu.view.options)
                assert ctx.material is None and not callbacks
            finally:
                ctx.failed_cassette_loads.discard(1)
            for command in ('INVENTURE_LOAD TOOL=T0 SPEED=1',
                            'INVENTURE_UNLOAD TOOL=T0 MATERIAL=Z-ABS',
                            'INVENTURE_LOAD TOOL=T0 INTERACTIVE=0'):
                try:
                    public_macro(command)
                except tools.printer.command_error as exc:
                    assert 'Service transport requires an idle printer' in str(exc), str(exc)
                else:
                    raise AssertionError('Advanced idle SERVICE options accepted during a print')
        finally:
            tools.board.material_service.profiles = profiles
            for tool, previous in enumerate(source_before):
                pause.monitor.set_source('T%d' % tool, previous)
                run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=0' % ('extruder', 'extruder1')[tool])
        print('PASS paused T0/T1 macro review: explicit TEMP, Fluidd target, profile, tool chooser and saved unload source')
    reject('G1 Z0.2', 'Print parked')
    reject('M26 S0', 'Print parked')
    reject('SDCARD_RESET_FILE', 'Print parked')
    try:
        sd.do_resume()
    except tools.printer.command_error as exc:
        assert 'Use RESUME' in str(exc)
    else:
        raise AssertionError('Virtual SD bypassed parked resume')

    if scenario in ('cancel', 'runout_cancel', 'stop_parked'):
        run('INVENTURE_STOP' if scenario == 'stop_parked' else 'CANCEL_PRINT')
        assert pause.context is None and not pause.monitor.owned_tool
        assert all(not heater.target_temp for heater in pause.heaters)
        print('PASS R30 parked cancel releases the job and turns off the heaters')
        return

    if scenario == 'front_power':
        service_tool = 1 - print_tool
        name = 'T%d' % service_tool
        tools.board.material_service.profiles[name]['unload_temp'] = 215.
        run('M104 T%d S100' % service_tool)
        run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=EXTERNAL ACTION=UNLOAD' % name)
        choose('Start at 215 C')
        work()
        assert ctx.material is not None and ctx.material.prompt == 'confirm' and ctx.material.temperature == 215.
        run('REPLAY_FRONT_POWER')
        assert ctx.material is None and menu.view.title == 'Cancelled'
        assert sd.current_file is job and sd.file_position == cursor and not sd.is_active()
        choose('OK', oled=True)
        print('PASS PA15 cancels the parked filament operation and retains the paused job')

    if scenario == 'plain':
        run('TURN_OFF_HEATERS\nM84')
        assert all(heater.target_temp == 0 for heater in pause.heaters)
        assert tuple(tools.head.get_kinematics().limits) == ctx.limits
        assert tuple(tools.head.get_position()) == ctx.expected
        print('PASS idle heater cutoff retains the parked XYZ reference')

    if scenario == 'manual_e':
        nozzle = tools.tools[ctx.tool]
        assert nozzle.get_status(io.now)['can_extrude']
        target = nozzle.heater.target_temp
        parked = tuple(tools.head.get_position())
        state = (tools.gm.absolute_coord, tools.gm.allow_absolute_extrude)
        for distance in (2, -2):
            run('SAVE_GCODE_STATE NAME=_ui_retract\nM83\nG1 E%d F300\n'
                'RESTORE_GCODE_STATE NAME=_ui_retract' % distance)
            assert pause.context is ctx and sd.current_file is job and sd.file_position == cursor
            assert tuple(tools.head.get_position()) == ctx.expected
            assert tuple(tools.head.get_position()[:3]) == parked[:3]
            assert nozzle.heater.target_temp == target
            assert (tools.gm.absolute_coord, tools.gm.allow_absolute_extrude) == state
            assert pause.manual_e_restore is None and not pause.monitor.owned_tool
        assert abs(tools.head.get_position()[3] - parked[3]) < 1e-8
        reject('RESTORE_GCODE_STATE NAME=_ui_retract', 'Print parked')
        print('PASS Fluidd extrude and retract while paused preserve the heater target and job')

    if explicit_change:
        if scenario == 'pause_then_change':
            run('INVENTURE_CHANGE')
            assert pause.context is ctx and not callbacks
        assert menu.view.title == 'T%d change filament' % ctx.change_tool
        assert ctx.needs_flow == {ctx.change_tool} and ctx.retracted == 1.
        assert not pause.status()['can_resume']
        reject('RESUME', 'confirm flow')

    if scenario in ('external', 'cassette', 'other_tool') or macro or runout or jam or explicit_change:
        service_tool = 1-print_tool if scenario in ('other_tool', 'm600_t1') else print_tool
        name = 'T%d' % service_tool
        source = 'CASSETTE' if jam or scenario in ('cassette', 'macro_cassette', 'runout_cassette') else 'EXTERNAL'
        raw_key = name.lower()+'_a'
        oled = not macro and not explicit_change and scenario not in ('external', 'runout_inlet', 'extruder_jam')
        role = 'Support' if service_tool else 'Model'
        retry = scenario == 'cassette_jam' and rfid_material
        if retry:
            oled = bool(service_tool)
            target = (245, 240)[service_tool]
            blocked_before = io.blocked_tool
            forward_before = io.rows[service_tool]['forward']
            io.blocked_tool = service_tool
            try:
                choose('Cassette load', oled=oled)
                choose('Start at %g C' % target, oled=oled)
                work()
                assert io.rows[service_tool]['forward'] - forward_before >= 250 * 960
                assert ctx.material is None and not pause.monitor.owned_tool
                assert pause.heaters[service_tool].target_temp == 0.
                assert pause.status()['cassette_reload_blocked'] == [name]
                assert not sd.is_active() and sd.file_position == cursor
                reject('RESUME', 'confirm flow')
                assert 'No filament movement detected during load' in dict(menu.view.options)
                assert not any(label.startswith('Start at ') for label, _ in menu.view.options)
                try:
                    pause._start_material(ctx, service_tool, 'CASSETTE', 'LOAD', target)
                except ValueError as exc:
                    assert 'Clear the filament path' in str(exc)
                else:
                    raise AssertionError('Repeated unverified cassette load accepted')
                assert not callbacks and not pause.monitor.owned_tool
            finally:
                io.blocked_tool = blocked_before
            choose('Cassette unload', oled=oled)
            choose('Set temperature', oled=oled)
            if target >= 220:
                choose('Higher temperatures', oled=oled)
            choose('%g C' % target, oled=oled)
            work()
            material = ctx.material
            assert material.prompt == 'confirm' and pause.material_timer.waketime == material.deadline
            # The operator leaves the prompt, removes and prepares the filament,
            # then reinserts it before opening Load again.
            io.now = material.deadline + .01
            assert pause.material_timer.callback(io.now) == pause.reactor.NEVER
            assert ctx.material is None and ctx.expected == tuple(tools.head.get_position())
            assert pause.heaters[service_tool].target_temp == 0.
            assert menu.view.title == 'Failed' and ctx.needs_flow == {service_tool}
            assert not sd.is_active() and sd.current_file is job and sd.file_position == cursor
            reject('RESUME', 'confirm flow')
            raw[raw_key] = 1
            print('PASS %s expired unload releases the service and keeps the print paused' % name)
        for action in (('LOAD',) if retry else ('UNLOAD', 'LOAD')):
            if scenario in ('external', 'cassette') or macro:
                # Exercise a setpoint that differs from the print and material
                # defaults on the two tools' real Fluidd temperature handlers.
                run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=%g' % (
                    ('extruder', 'extruder1')[service_tool], 247. if action == 'LOAD' else 241.))
            if macro and (source == 'CASSETTE' or action == 'UNLOAD'):
                public_macro('INVENTURE_%s TOOL=%s%s' % (action, name, ' TEMP=239' if action == 'UNLOAD' else ''))
            elif retry:
                run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=CASSETTE ACTION=LOAD' % name)
                assert 'Filament reinserted' in dict(menu.view.options)
                choose('Filament reinserted', oled=oled)
            elif quick_change and action == 'UNLOAD':
                choose('Cassette unload' if source == 'CASSETTE' else 'Spool unload', oled=oled)
            elif oled:
                choose('Change material', oled=True)
                choose(role, oled=True)
                choose('%s the %s material' % (action.title(), role.lower()), oled=True)
                if action == 'LOAD':
                    choose('Load from cartridge' if source == 'CASSETTE' else 'Load from spool', oled=True)
                    if source == 'EXTERNAL':
                        choose('External Support' if service_tool else 'External', oled=True)
            else:
                requested = 'EXTERNAL' if scenario == 'extruder_jam' and action == 'UNLOAD' else source
                run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=%s ACTION=%s' % (name, requested, action))
                if requested != source:
                    assert menu.view.title == name+' Cassette unload'
            if action == 'LOAD':
                raw[raw_key] = 1
            target = 210 if source == 'EXTERNAL' and action == 'LOAD' else 230
            if rfid_material and source == 'CASSETTE':
                target = (245, 240)[service_tool]
                if action == 'LOAD':
                    assert ('RFID length: 12.0 m', None) in menu.view.options
            if scenario in ('external', 'cassette') or macro:
                target = 247 if action == 'LOAD' else 241
            if macro and action == 'UNLOAD':
                target = 239
            blocked_unload = action == 'UNLOAD' and service_tool in ctx.failed_cassette_loads
            if blocked_unload:
                choose('Set temperature', oled=oled)
                if target >= 220:
                    choose('Higher temperatures', oled=oled)
                choose('%g C' % target, oled=oled)
            else:
                choose('Start at %g C' % target, oled=oled)
            if macro and action == 'UNLOAD':
                choose('Cancel filament service')
                work()
                assert ctx.material is None and menu.view.title == 'Cancelled'
                assert sd.current_file is job and sd.file_position == cursor and not sd.is_active()
                assert tuple(tools.head.get_position()) == ctx.expected
                choose('OK')
                run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=241' % ('extruder', 'extruder1')[service_tool])
                public_macro('INVENTURE_UNLOAD TOOL=%s TEMP=239' % name)
                choose('Start at 239 C')
            reject('RESUME', 'finish the filament operation')
            work()
            assert ctx.material and ctx.material.prompt == 'confirm', pause.status()
            assert ctx.material.temperature == target
            if rfid_material and source == 'CASSETTE':
                if not blocked_unload:
                    assert ctx.params['material'] == ('Z-PETG', 'Z-SUPPORT-PLUS')[service_tool]
                    assert ctx.material.rfid_tag is not None
                assert ctx.params['target'] == target
                if action == 'LOAD':
                    assert ctx.material.purge_steps > 0
            assert tools.bound_tool == service_tool
            assert ctx.expected[:2] == (ctx.params['center_x'], ctx.params['center_y'])
            if source == 'EXTERNAL':
                choose('Retract filament' if action == 'UNLOAD' else 'Feed filament')
                work()
                if action == 'UNLOAD':
                    raw[raw_key] = 0
            elif rfid_material and action == 'UNLOAD':
                choose('Retract filament', oled=oled)
                work()
                assert ctx.material.distance == 20.
            choose('Filament removed' if action == 'UNLOAD' else 'Filament is flowing', oled=oled)
            work()
            assert ctx.material is None and not pause.monitor.owned_tool, pause.status()
            if scenario in ('external', 'cassette') or macro:
                assert pause.heaters[service_tool].target_temp == target
            assert menu.view.title == 'Done' and menu.view.render()['icon'] == 'oem:0x0802DC10'
            assert menu.view.options[menu.view.selected][0] == 'OK'
            choose('OK', oled=oled)
            assert sd.current_file is job and not sd.is_active() and sd.file_position == cursor
            if action == 'UNLOAD' and service_tool == print_tool:
                reject('RESUME', 'confirm flow')
            assert bool(raw[raw_key]) == (action == 'LOAD')
            assert not ctx.failed_cassette_loads
        assert not ctx.needs_flow
        if retry:
            print('PASS %s reloads after manually clearing and reinserting filament' % name)

    raw['front_door'] = raw['lid'] = 0
    old_policy = tools.board._door_policy_query
    tools.board._door_policy_query = lambda: dict(enabled=True, reject=None,
                                                 front_door_closed=False, lid_closed=False)
    reject('RESUME', 'Close the front door and top cover')
    tools.board._door_policy_query = old_policy
    before_return = len(moves)
    if scenario in ('cassette', 'cassette_jam'):
        choose('Resume this print', oled=True)
        choose('Yes / Start', oled=True)
    else:
        run('M24' if scenario == 'external' else 'RESUME')
    work()
    assert pause.context is None and tools.bound_tool == print_tool
    assert menu.view is None or menu.view.data.get('print_pause') != ctx.token
    assert sd.is_active() and sd.current_file is job and sd.file_position == cursor
    assert tuple(tools.head.get_position()[:3]) == ctx.position[:3]
    assert tuple(heater.target_temp for heater in pause.heaters) == ctx.targets
    assert tools.gm.homing_position == saved['homing_position']
    assert tools.gm.absolute_coord == saved['absolute_coord']
    assert tools.gm.allow_absolute_extrude == saved['allow_absolute_extrude']
    logical_e = (saved['last_position'][3]-saved['base_position'][3]) / saved['extrude_factor']
    assert abs(tools.gm.get_status(io.now)['gcode_position'][3]-logical_e) < 1e-7
    for a, b in moves[before_return:]:
        if a[:2] != b[:2]:
            assert a[2] == b[2] and a[2] >= ctx.position[2]+5.
    if macro:
        move_count = len(moves)
        for tool in (0, 1):
            for action in ('LOAD', 'UNLOAD'):
                try:
                    public_macro('INVENTURE_%s TOOL=T%d' % (action, tool))
                except tools.printer.command_error as exc:
                    assert 'Service transport requires an idle printer' in str(exc), str(exc)
                else:
                    raise AssertionError('Filament macro accepted while the print is running')
        assert len(moves) == move_count and sd.current_file is job and sd.file_position == cursor
        assert tuple(heater.target_temp for heater in pause.heaters) == ctx.targets
    print('PASS R30 pause/resume', scenario, 'same file, nozzle, logical E and XYZ',
          'with RFID' if rfid_material else '')
