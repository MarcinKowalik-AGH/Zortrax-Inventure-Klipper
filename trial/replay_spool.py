"""Replay Tool card and OLED filament service through installed Klippy."""
from itertools import product
import json
from pathlib import Path
from types import SimpleNamespace
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from validate import read_config

runtime, config = map(Path, sys.argv[1:])
sys.path.insert(0, str(runtime/'klippy'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tests'))
import reactor
from test_orange_pi_door_policy import policy
from test_orange_pi_factory_host import FactoryDevice, support


class SpoolReplay:
    def __init__(self, state_path, config_path=config, *, rfid_enabled=False):
        self.loop = reactor.Reactor()
        self.printer = read_config(self.loop, config_path, 'offline-spool-replay')
        reader = self.printer.lookup_object('inventure_rfid', None)
        if reader is not None and not rfid_enabled:
            reader.enabled = False
        self.now = self.loop.monotonic()
        self.loop.monotonic = lambda: self.now
        self.board = board = self.printer.lookup_object('inventure_mcu')
        self.oled = self.printer.lookup_object('inventure_oled')
        self.menu = board.zortrax
        self.run = board.gcode.run_script_from_command
        self.messages = []
        board.gcode.register_output_handler(self.messages.append)
        board.gcode._handle_ready()
        self.oled.connected = True
        self.oled._script = self.run
        self.sequence = 0
        board.connected = board.door_policy_global = True
        board.factory_motion_abi = 1
        board.factory_motion_max_hz = 125000
        board.factory_motion_tools = 3
        board.factory_feed_clock = 1
        board.nozzle_service_target_max = 310.
        board.control_reply = dict(mode=0, armed=0, latched=0, fault=0, guard_mask=127, reject=0)
        board.status = dict(p0=0, cable=0, fault=0)
        board.inputs = dict(raw=dict(tray=0, bin=0, nozzle_contact=1, t0_a=1, t0_b=0, t1_a=1, t1_b=0))
        board.temperatures = [25.]*8
        board.raw_adc = [0]*8
        self.enabled = 0
        self.doors = 3
        board.panel_temperature = lambda index, _: (board.temperatures[index], 'valid')
        board._fresh_inputs = self.refresh
        board._cassette_gpio_snapshot = lambda: {}
        self.refresh()
        self.device = FactoryDevice(board)
        self.door_queries = support.Wire(self.read_doors)
        board.commands.update(control=support.Wire(self.device.control), output=support.Wire(self.device.out),
            motion=support.Wire(self.device.move), motion_driver=support.Wire(self.device.driver),
            factory_session=support.Wire(self.device.query_factory), door_policy=self.door_queries)
        self.sources = board.filament_jam.monitor.sources
        self.sources.path = state_path
        self.sources.set('T0', 'CASSETTE')
        self.sources.set('T1', 'CASSETTE')

    def read_doors(self, _):
        return policy(enabled=self.enabled, disable_bit=1-self.enabled, closed_mask=self.doors,
                      motor_busy=int(self.device.active_motion()))

    def refresh(self):
        self.board.inputs_received = self.board.status_received = self.now
        self.board.status['p0'] += 1
        self.board.inputs['raw'].update(front_door=self.doors >> 1, lid=self.doors & 1)
        return self.board.inputs

    def tick(self):
        self.now += .12
        self.refresh()
        context = self.board.load_test_context
        if context:
            self.device.refresh_heaters(context)
            self.device.update()
            self.board._load_test_tick(context, self.now)
        self.menu._tick(self.now)

    def until(self, prompt):
        for _ in range(2000):
            self.tick()
            context = self.board.load_test_context
            if context is None:
                assert prompt is None, self.board.spool_load.last
                return self.board.spool_load.last
            if prompt is not None and context['factory']['spool_run']['prompt'] == prompt:
                return context
        raise AssertionError('Timed out waiting for '+str(prompt))

    def button(self, caption):
        return next(line.split('|', 1)[1] for line in reversed(self.messages)
                    if line.startswith('// action:prompt_button '+caption+'|'))

    def finish_button(self, caption):
        view = self.menu.view
        assert view.options[view.selected][0] == caption
        assert (('Close front door and lid', None) in view.options) == bool(self.enabled)
        message = next(line for line in reversed(self.messages) if line.startswith('// action:prompt_text '))
        assert ('Close the front door and lid' in message) == bool(self.enabled)
        return self.button(caption)

    def press(self, caption):
        view = self.menu.view
        labels = [row[0] for row in view.options]
        assert caption in labels, (caption, labels)
        view.selected = labels.index(caption)
        self.oled._render(self.now)
        assert self.oled._rendered_screen == 'oem_menu' and any(self.oled._render_wire)
        # Permit OK only after acknowledging the composed frame and releasing the previous press.
        stream = self.oled.stream
        stream.enabled = True
        stream.generation_frames = 1
        stream.last_frame_bytes = self.oled._render_wire
        self.now += .22
        for mask in (4, 0):
            self.sequence += 1
            self.oled._buttons(self.now, mask, self.sequence)

    def reject(self, command, reason):
        try:
            self.run(command)
        except self.printer.command_error as error:
            assert reason in str(error), str(error)
        else:
            raise AssertionError('Expected refusal for '+command)

    def idle(self):
        assert self.board.load_test_context is None and not self.device.active()

    def result(self, title, tool, *, oled=False):
        view = self.menu.view
        assert view.title == title and view.options[0] == (title, None), view.status()
        assert view.options[view.selected][0] == 'OK'
        assert view.render()['icon'] == {'Done': 'oem:0x0802DC10', 'Cancelled': 'information',
                                         'Failed': 'activity:error'}[title]
        state = self.board.operator_lighting._indicator_state(self.now)
        assert (state == 'error') == (title == 'Failed'), (title, state)
        last_begin = next(line for line in reversed(self.messages) if line.startswith('// action:prompt_begin '))
        last_action = next(line for line in reversed(self.messages) if line.startswith('// action:prompt_'))
        assert (last_begin, last_action) == ('// action:prompt_begin '+title, '// action:prompt_show')
        old = self.button('OK')
        count = len(self.device.packets)
        self.now += 180.
        self.refresh()
        self.menu._tick(self.now)
        assert self.menu.view is view
        if oled:
            self.press('OK')
        elif title == 'Cancelled':
            self.run('INVENTURE_ZORTRAX OP=BACK')
        else:
            self.run(old)
        assert self.menu.view.title == ('Support' if tool else 'Model')
        self.reject(old, 'Menu view expired')
        assert len(self.device.packets) == count

    def verify_material_tree(self):
        from extras.inventure_oled_graphics import _symbol
        from extras.inventure_menu_core import MODEL_MATERIALS, SUPPORT_MATERIALS
        symbol = _symbol('oem:0x0802DC10')
        assert (symbol['width'], symbol['height'], len(symbol['frames'])) == (50, 50, 1)
        assert symbol['frames'][0]['source_sha256'] == 'b73ab91e285acf0d6aca3c361542647c04a81d4864fa32e7f66d798b0fb34e94'
        evidence = Path(__file__).resolve().parents[1]/'docs/validation/INVENTURE_OEM_MENU_R0323.json'
        rom = {row['address']: row for row in json.loads(evidence.read_bytes())}
        nav = self.oled.oem_menu

        def matches(page, node):
            nav.open_page(page)
            labels = [rom[address]['label_en'] for address in node['children']]
            assert [item.label for item in nav.items()[1:]] == labels

        before = len(self.device.packets)
        for root in ('0x200002c0', '0x200005b4'):
            matches('material', rom[root])
            for address in rom[root]['children']:
                node = rom[address]
                role = node['label_en'].lower()
                matches(role+'_material', node)
                matches('load_'+role, rom[node['children'][1]])
        for tool, catalog in enumerate((MODEL_MATERIALS, SUPPORT_MATERIALS)):
            role = 'support' if tool else 'model'
            nav.open_page('spool_'+role)
            assert [(item.material_id, item.label) for item in nav.items()[1:]] == list(catalog)
            assert len(catalog) == (5 if tool else 17)
            # Select from the physical tree before opening a shared Fluidd prompt.
            self.menu.view = None
            self.oled.message = None
            self.oled.oem_display_mode = 'menu'
            nav.selected = len(catalog)
            self.oled._select(self.now)
            assert self.menu.view.title == 'T%d Load from spool' % tool
            self.sources.set('T%d' % tool, 'UNKNOWN')
            for source in ('cartridge', 'spool'):
                self.run('INVENTURE_MATERIAL_MENU')
                for caption in (role.title(), 'Unload the '+role+' material'):
                    self.press(caption)
                assert [row[0] for row in self.menu.view.options] == [
                    'Back', 'Unload from cartridge', 'Unload from spool']
                self.press('Unload from '+source)
                assert self.menu.view.kind == ('confirm' if source == 'cartridge' else 'choice')
                self.press('No / Back' if source == 'cartridge' else 'Back')
                self.idle()
            self.sources.set('T%d' % tool, 'CASSETTE')
        assert len(self.device.packets) == before
        print('PASS r0323 idle and paused material trees, 17/5 spool presets, original Done icon and unknown sources')

    def exercise(self):
        self.enabled = 1
        for closed_mask in (1, 2):
            self.doors = closed_mask
            self.reject('INVENTURE_LOAD_SPOOL TOOL=T0 TEMP=210', 'Close the front door')
        self.enabled = self.doors = 0
        for input_name in ('tray', 'bin'):
            self.board.inputs['raw'][input_name] = 1
            self.reject('INVENTURE_LOAD_SPOOL TOOL=T0 TEMP=210', 'Seat the platform tray and waste bin')
            self.board.inputs['raw'][input_name] = 0
        assert not self.device.packets
        previous_flow = None
        for enabled, tool in product((1, 0), range(2)):
            self.enabled = enabled
            self.doors = 3 if enabled else 0
            name = 'T%d' % tool
            self.sources.set(name, 'CASSETTE')
            self.board.temperatures[:2] = [25., 25.]
            if tool == 0:
                self.menu._ready()
                assert self.menu.timer.waketime > self.now
                self.run('INVENTURE_TOOL_MATERIAL TOOL=T0 SOURCE=EXTERNAL ACTION=LOAD')
                self.idle()
                self.run(self.button('External'))
                self.run(self.button('Load at 210 C'))
                assert self.menu.timer.waketime == self.loop.NOW
            else:
                self.run('INVENTURE_TOOL_MATERIAL TOOL=T1 SOURCE=EXTERNAL ACTION=LOAD')
                assert self.menu.view.title == 'Support spool'
                self.run(self.button('Back'))
                self.run('INVENTURE_MATERIAL_MENU')
                for label in ('Support', 'Load the support material', 'Load from spool',
                              'External Support', 'Load at 210 C'):
                    self.press(label)
            packets_before = len(self.device.packets)
            context = self.until('FLOW')
            f = context['factory']
            p = f['parameters']
            assert p['tool'] == tool and p['target'] == 210
            assert tuple(f['position'][:2]) == (p['service_x'], p['service_y'])
            if not any(self.board.procedure_profiles):
                assert tuple(f['position'][:2]) == ((150.3, 2.5) if tool == 0 else (4.5, 2.5))
            assert f['homed'] == ['Z', 'Y', 'X'] and f['selection_commanded']
            assert f['motion_legs']['selector_press']['reason'] == 'completed'
            assert self.menu.view.title == 'Loading material'
            self.run('INVENTURE_PROCEDURE ACTION=STATUS')
            assert self.board.load_test_last['spool_load']['prompt'] == 'FLOW'
            ext = [row for row in self.device.packets[packets_before:] if row[:2] == ('motion', 1) and row[6]]
            assert len(ext) == 1 and ext[0][2:8] == (8*tool, 0, 0, 0, 240000, 2878), ext
            assert self.device.session['mode'] == 0 and not self.device.running
            assert {row[2] for row in self.device.packets[packets_before:] if row[:2] == ('output', 1)} == {6+tool}
            if previous_flow:
                self.reject(previous_flow, 'prompt expired')
            for _ in range(8):
                self.tick()
            previous_flow = self.button('Filament is flowing')
            if tool == 0:
                self.menu._ready()
                self.run(previous_flow)
                assert self.menu.timer.waketime == self.loop.NOW
            else:
                self.press('Filament is flowing')
            self.until('FINISH')
            assert f['motion_legs']['spool_feed']['reason'] == 'operator_stop'
            assert self.menu.view.title == 'Hot nozzle' and not self.device.output(6+tool)['duty']
            finished_button = self.finish_button('Material removed')
            assert self.sources.values[name] == 'CASSETTE'
            if self.enabled:
                assert not self.device.active() and not f['reference_valid']
                self.doors = 1
                self.reject('INVENTURE_DOOR_POLICY ENABLE=0', 'Load test owns the actuators')
                self.reject(finished_button, 'Close the front door')
                last_packets = len(self.device.packets)
                self.tick()
                assert len(self.device.packets) == last_packets
                self.doors = 3
            if tool == 0:
                self.run(finished_button)
            else:
                self.press('Material removed')
            result = self.until(None)
            assert result['phase'] == 'done' and result['source_saved'] and 0 < result['nominal_e_mm'] < 250
            assert f['position'][:2] == [p['center_x'], p['center_y']]
            assert f['motion_legs']['spool_return']['target'] == [
                p['center_x']+(1 if tool == 0 else -1)*p['park_span']/2, p['center_y']]
            assert f['history'].count('HOME') == 1+self.enabled
            assert self.sources.values[name] == 'EXTERNAL'
            self.result('Done', tool, oled=bool(tool))
            self.idle()
        print('PASS spool T0 Fluidd and T1 OLED, both door settings, hot E polarity and bin return')

        expected_reasons = {
            'cancel_fluidd': 'operator_stop',
            'cancel_oled': 'operator_stop',
            'budget': 'Spool feed reached 250 mm without confirmed flow',
            'cleanup_timeout': 'Spool cleanup was not confirmed in time',
            'thermal': 'MCU heater guard: temperature_or_sensor_guard',
        }
        for failure, reason in expected_reasons.items():
            self.sources.set('T0', 'CASSETTE')
            self.board.temperatures[0] = 25.
            self.run('INVENTURE_LOAD_SPOOL TOOL=T0 TEMP=210')
            self.until('FLOW')
            if failure == 'cancel_fluidd':
                self.run(self.button('Cancel'))
            elif failure == 'cancel_oled':
                self.press('Cancel')
                self.press('Yes / stop')
            elif failure == 'cleanup_timeout':
                self.tick()
                self.run(self.button('Filament is flowing'))
                self.until('FINISH')
            elif failure == 'thermal':
                self.device.outputs[6].update(duty=0, reason=4)
            result = self.until(None)
            assert result['phase'] == ('stopped' if failure.startswith('cancel_') else 'failed'), result
            assert result['reason'] == reason, result
            assert not result['source_saved'] and self.sources.values['T0'] == 'CASSETTE'
            self.result('Cancelled' if failure.startswith('cancel_') else 'Failed', 0)
            self.idle()
        assert all(query == (0, 1) for query in self.door_queries.calls)
        print('PASS spool interlocks, stale prompt, cancel, no flow at limit, cleanup timeout, thermal fault')

    def verify_tool_buttons(self):
        self.enabled = self.doors = 0
        stats = self.printer.lookup_object('print_stats')
        request = 'INVENTURE_TOOL_MATERIAL TOOL=T0 SOURCE=CASSETTE ACTION=LOAD'
        for state in ('printing', 'paused'):
            stats.state = state
            self.reject(request, 'requires an idle printer')
            self.idle()
        stats.state = 'standby'
        self.run(request)
        old = self.button('Yes / Start')
        self.run(self.button('No / Back'))
        self.reject(old, 'No current menu view')
        self.idle()

        for tool in (0, 1):
            name = 'T%d' % tool
            self.sources.set(name, 'EXTERNAL')
            self.board.material_service.profiles[name] = {'load_temp': 210., 'unload_temp': 210.}
            for action, operation in (('LOAD', 'AUTO'), ('UNLOAD', 'UNLOAD')):
                self.device.a = 1
                self.board.temperatures[tool] = 25.
                if action == 'UNLOAD':
                    role = 'Support' if tool else 'Model'
                    self.run('INVENTURE_MATERIAL_MENU')
                    self.press(role)
                    self.press('Unload the '+role.lower()+' material')
                    assert self.menu.view.kind == 'confirm'
                    self.press('No / Back')
                    self.idle()
                self.run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=CASSETTE ACTION=%s' % (name, action))
                self.idle()
                if tool == 0:
                    self.run(self.button('Yes / Start'))
                else:
                    self.press('Yes / Start')
                context = self.board.load_test_context
                factory = context['factory']
                assert context['tool'] == tool and factory['operation'] == operation
                for _ in range(2000):
                    self.tick()
                    assert self.board.load_test_context is context, self.board.load_test_last
                    if factory.get('material_prompt') is not None:
                        break
                else:
                    raise AssertionError('Cassette did not reach its manual prompt')
                if tool == 0:
                    self.run(self.button('Finish / heaters off'))
                else:
                    self.press('Finish / heaters off')
                self.until(None)
                assert self.board.load_test_last['phase'] == 'done'
                if action == 'UNLOAD':
                    assert not self.board.load_test_last['factory_transport_completed']
                assert self.sources.values[name] == 'CASSETTE'
                self.result('Done', tool, oled=bool(tool))
                self.idle()
            self.reject('INVENTURE_UNLOAD_SPOOL TOOL=%s TEMP=210' % name, 'selected source is a cassette')

        for enabled, tool in product((1, 0), range(2)):
            self.enabled = enabled
            self.doors = 3 if enabled else 0
            name = 'T%d' % tool
            self.sources.set(name, 'EXTERNAL')
            self.board.temperatures[tool] = 25.
            self.run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=EXTERNAL ACTION=UNLOAD' % name)
            assert self.menu.view.title == name+' Unload from spool'
            self.idle()
            if tool == 0 and enabled:
                before = len(self.messages)
                self.run(self.button('Set temperature'))
                temperatures = []
                while True:
                    emitted = self.messages[before:]
                    assert sum(row.startswith('// action:prompt_button ') for row in emitted) <= 11
                    assert not any(row.startswith('// V9_ZORTRAX') for row in emitted)
                    labels = dict(self.menu.view.options)
                    temperatures.extend(int(label.split()[0]) for label in labels if label.endswith(' C'))
                    self.idle()
                    if 'Higher temperatures' not in labels:
                        break
                    before = len(self.messages)
                    self.run(self.button('Higher temperatures'))
                assert temperatures == list(range(180, 311, 5))
                self.run(self.button('Lower temperatures'))
                self.run(self.button('Lower temperatures'))
                before = len(self.messages)
                self.run('INVENTURE_ZORTRAX OP=STATUS')
                assert any(row.startswith('// V9_ZORTRAX') for row in self.messages[before:])
                self.run(self.button('250 C'))
                assert self.board.load_test_context['target'] == 250.
            elif tool == 0:
                self.run(self.button('Unload at 210 C'))
            else:
                self.run(self.button('Back'))
                self.run('INVENTURE_MATERIAL_MENU')
                for label in ('Support', 'Unload the support material', 'Set temperature', '210 C'):
                    self.press(label)
            start = len(self.device.packets)
            context = self.until('RETRACTED')
            f = context['factory']
            assert f['phase'] == 'SPOOL_RETRACT' and f['operation'] == 'SPOOL_UNLOAD'
            retract = [row for row in self.device.packets[start:] if row[:2] == ('motion', 1) and row[6]]
            assert len(retract) == 1 and retract[0][2:8] == (8*(1-tool), 0, 0, 0, 96000, 2878)
            assert f['mode'] == 0 and not self.device.running
            if tool == 0:
                self.tick()
                self.run(self.button('Stop retracting'))
            self.until('FINISH')
            assert f['motion_legs']['spool_retract']['reason'] == ('operator_stop' if tool == 0 else 'completed')
            assert not self.device.output(6+tool)['duty']
            finished_button = self.finish_button('Filament removed')
            if self.enabled:
                self.doors = 1
                self.reject(finished_button, 'Close the front door')
                self.doors = 3
            if tool == 0:
                self.run(finished_button)
            else:
                self.press('Filament removed')
            result = self.until(None)
            assert result['phase'] == 'done' and result['removal_confirmed_by_operator']
            assert result['operation'] == 'UNLOAD' and self.sources.values[name] == 'EXTERNAL'
            assert -100. <= result['nominal_e_mm'] < 0.
            assert f['history'].count('HOME') == 1+self.enabled
            self.result('Done', tool, oled=bool(tool))
            self.idle()
        print('PASS all eight Tool entries, cassettes with open doors and spool unload under both door settings')

    def verify_cassette_refusal(self):
        for tool in (0, 1):
            name = 'T%d' % tool
            self.sources.set(name, 'CASSETTE')
            self.run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=EXTERNAL ACTION=UNLOAD' % name)
            assert self.menu.view.kind == 'confirm'
            cassette_start = self.button('Yes / Start')
            assert self.board.load_test_context is None
            self.sources.set(name, 'EXTERNAL')
            self.reject(cassette_start, 'selected source is an external spool')
            self.idle()
            self.run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=CASSETTE ACTION=UNLOAD' % name)
            assert self.menu.view.title == name+' Unload from spool'
            spool_start = self.button('Unload at 210 C')
            self.sources.set(name, 'CASSETTE')
            self.reject(spool_start, 'selected source is a cassette')
            self.idle()
            self.sources.set(name, 'EXTERNAL')
            self.run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=EXTERNAL ACTION=UNLOAD' % name)
            self.sources.set(name, 'CASSETTE')
            self.run(self.button('Set temperature'))
            assert self.menu.view.kind == 'confirm' and self.board.load_test_context is None
            self.idle()
        print('PASS both Tool cards review unload by the recorded source and recheck when it changes')
        self.sources.set('T0', 'CASSETTE')
        self.device.scenario = 'unload_hold_a'
        self.device.a = 1
        self.run('INVENTURE_UNLOAD TOOL=T0 TEMP=210')
        self.until(None)
        report = self.board.load_test_last
        assert report['phase'] == 'failed' and 'unload_sensor_still_present' in report['reason'], report
        self.result('Failed', 0)
        self.device.scenario = 'short'
        self.idle()
        print('PASS selected source and actual cassette unload failure with occupied inlet')

    def verify_direct_cassette(self):
        self.sources.set('T0', 'EXTERNAL')
        self.device.a = 1
        self.run('INVENTURE_LOAD TOOL=T0 TEMP=210')
        context = self.board.load_test_context
        for _ in range(2000):
            self.tick()
            if context['factory'].get('material_prompt') is not None:
                break
        else:
            raise AssertionError('The cassette load macro did not reach the waste-bin prompt')
        finish = self.button('Finish / heaters off')
        self.press('Stop / cancel')
        assert self.menu.view.kind == 'confirm'
        self.run(finish)
        with patch.object(self.menu, '_tick'):
            self.until(None)
        self.board.load_test_last = dict(phase='failed', reason='unrelated later readback')
        self.menu._tick(self.now)
        assert self.sources.values['T0'] == 'CASSETTE'
        assert self.menu.last is context['material_result']
        self.result('Done', 0)
        print('PASS direct cassette macro saves the source and displays its own result after a late refresh')

    def verify_fluidd_jog(self):
        from extras.inventure_fluidd import bind_operator_heaters
        from extras.inventure_tools_core import LOGICAL_EXTRUDERS, e_inverted
        from toolhead import Move

        tools = self.printer.lookup_object('inventure_tools')
        tools.connect()
        head, monitor = tools.head, tools.jam.monitor
        head.flush_step_generation = head.wait_moves = lambda: None
        head.register_lookahead_callback = lambda _: None
        bind_operator_heaters(self.board)

        def refresh_status():
            self.refresh()
            self.board.status['armed'] = self.board.control_reply['armed']
            return dict(self.board.status)

        self.board._fresh_board_status = refresh_status
        moves, feeder, selector_moves = [], [], []
        transport = dict(tool=None, mode=0, fault=0, clock=0)

        def mode(args):
            tool, operation, _ = args
            assert tool == transport['tool']
            transport['mode'] = operation
            feeder.append(operation)

        def query(args):
            index = transport['tool']
            transport['clock'] += 1000
            monitor._deliver(dict(channel=index, clock=transport['clock'], live=1, a=1, b=1, pulses=0, starts=0,
                                  mode=transport['mode'], running=0, direction=0, retry=0,
                                  fault=transport['fault'], budget=96000, forward=0, reverse=0,
                                  last_pulse_clock=0, assist=0, locks=0), self.now, self.now)

        for key, handler in (('select', lambda args: transport.update(tool=args[0])),
                             ('mode', mode), ('profile', lambda _: None), ('lease', lambda _: None),
                             ('query', query)):
            monitor.commands[key] = SimpleNamespace(send=handler, send_wait_ack=handler)
        monitor.clock_hz = 120000000.

        def move(position, speed):
            move = Move(head, head.get_position(), position, speed)
            extruder = head.get_extruder()
            if any(move.axes_d[:3]):
                assert not move.axes_d[3]
                selector_moves.append(tuple(position))
                head.commanded_pos[:] = position
                return
            assert tools.shared.motion_queue == extruder.get_name()
            tool = LOGICAL_EXTRUDERS.index(extruder.get_name())
            assert tools.shared.stepper.get_dir_inverted()[0] == e_inverted(tool)
            extruder.check_move(move, 3)
            assert 0 < speed <= min(10., extruder.max_e_velocity)
            moves.append((tool, move.axes_d[3]))
            head.commanded_pos[:] = position
            extruder.last_position = position[3]

        head.move = move

        def jog(length):
            return ('SAVE_GCODE_STATE NAME=_ui_retract\nM83\nG1 E%g F300\n'
                    'RESTORE_GCODE_STATE NAME=_ui_retract' % length)

        kin, home = head.get_kinematics(), tools.home
        initial_limits = list(kin.limits)
        initial_position = list(head.commanded_pos)
        initial_last = home.last_result
        homes = []

        def bottom():
            homes.append('Z')
            head.commanded_pos[2] = 130.
            kin.limits[2] = (0., 139.35)

        def xy_home(axis, factor):
            homes.append(axis)
            index = 'XY'.index(axis)
            kin.limits[index] = (0., 155.)
            head.commanded_pos[index] = 5.

        def measure_nozzle(tool, temperature):
            self.now += 1.1
            self.refresh()
            voltage = temperature * self.board.NOZZLE_MV_PER_C / self.board.ADC_REFERENCE_MV
            self.board._deliver_adc(tool, [(self.now, voltage)], self.now)

        with patch.object(home, '_home_bottom', bottom), \
                patch.object(home, '_home_limit', xy_home), \
                patch.object(home, '_operator_clearance', lambda _: None):
            for tool in (0, 1):
                name = 'T%d' % tool
                source = ('EXTERNAL', 'UNKNOWN')[tool]
                self.sources.set(name, source)
                self.board.inputs['raw'][name.lower()+'_a'] = 0
                tools.manual_extrusion.invalidate()
                kin.limits[:] = [(1., -1.)] * 3
                home.last_result = None
                homes.clear()
                selector_moves.clear()
                moves.clear()
                heater = tools.tools[tool].heater
                heater.set_pwm = lambda *_: None
                self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=250' % LOGICAL_EXTRUDERS[tool])
                assert not selector_moves and tools.manual_extrusion.selection is None
                measure_nozzle(tool, heater.min_extrude_temp - 5.)
                assert not tools.tools[tool].get_status(self.now)['can_extrude']
                self.run('INVENTURE_ZORTRAX OP=OPEN ACTION=select_%s PROMPT=1' % name.lower())
                assert self.menu.view.title == 'Select nozzle %s?' % name
                targets = tuple(nozzle.heater.target_temp for nozzle in tools.tools)
                with patch.object(heater, 'set_temp', wraps=heater.set_temp) as set_temperature:
                    if tool:
                        self.press('Yes / Start')
                    else:
                        self.run(self.button('Yes / Start'))
                    set_temperature.assert_not_called()
                assert tuple(nozzle.heater.target_temp for nozzle in tools.tools) == targets
                assert homes == ['Z', 'Y', 'X'] and len(selector_moves) == 4
                assert tools.manual_extrusion.selection == (tool, source)
                assert head.get_extruder() is tools.tools[tool] and heater.target_temp == 250.
                self.reject(jog(1), 'Heat the selected nozzle')
                measure_nozzle(tool, 180.)
                assert tools.tools[tool].get_status(self.now)['can_extrude']
                self.run(jog(2))
                assert homes == ['Z', 'Y', 'X'] and len(selector_moves) == 4
                assert moves == [(tool, 2.)] and heater.target_temp == 250.
                self.run(jog(-2))
                assert homes == ['Z', 'Y', 'X'] and len(selector_moves) == 4
                assert moves == [(tool, 2.), (tool, -2.)] and heater.target_temp == 250.
                self.run('INVENTURE_ZORTRAX OP=OPEN ACTION=select_%s PROMPT=1' % name.lower())
                self.run(self.button('Yes / Start'))
                assert homes == ['Z', 'Y', 'X'] and len(selector_moves) == 4
                self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=0' % LOGICAL_EXTRUDERS[tool])
                self.board.inputs['raw'][name.lower()+'_a'] = 1
                measure_nozzle(tool, 25.)
            self.run('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=250')
            self.enabled, self.doors = 1, 1
            tools.manual_extrusion.invalidate()
            homes.clear()
            self.run('INVENTURE_ZORTRAX OP=OPEN ACTION=select_t0 PROMPT=1')
            self.reject(self.button('Yes / Start'), 'Close the front door and top cover')
            assert not homes and tools.tools[0].heater.target_temp == 250.
            self.enabled, self.doors = 0, 3
            self.run('INVENTURE_ZORTRAX OP=OPEN ACTION=select_t0 PROMPT=1')
            with patch.object(tools, 'follow', side_effect=ValueError('Interrupted selector')):
                self.reject(self.button('Yes / Start'), 'Interrupted selector')
            assert tools.manual_extrusion.selection is None and tools.manual_extrusion.owner is None
            assert head.get_extruder() is tools.tools[1] and tools.tools[0].heater.target_temp == 250.
            self.run('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=0')
        kin.limits[:] = initial_limits
        head.commanded_pos[:] = initial_position
        home.last_result = initial_last
        moves.clear()
        print('PASS Fluidd Select T0/T1 and E-only buttons preserve the requested heater target')

        head.get_extruder().heater.can_extrude = False
        self.reject(jog(1), 'Heat the selected nozzle')
        for tool, source in product((0, 1), ('CASSETTE', 'EXTERNAL')):
            name = 'T%d' % tool
            feeder.clear()
            self.device.a = 1
            if source == 'CASSETTE':
                self.run('INVENTURE_LOAD TOOL=%s TEMP=210' % name)
                for _ in range(2000):
                    self.tick()
                    context = self.board.load_test_context
                    if context and context['factory'].get('material_prompt') is not None:
                        break
                else:
                    raise AssertionError('No cassette waste-bin prompt')
                self.run(self.button('Finish / heaters off'))
            else:
                self.run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=EXTERNAL ACTION=LOAD' % name)
                self.run(self.button('External Support' if tool else 'External'))
                self.run(self.button('Load at 210 C'))
                self.until('FLOW')
                self.run(self.button('Filament is flowing'))
                self.until('FINISH')
                self.run(self.button('Material removed'))
            self.until(None)
            assert tools.manual_extrusion.selection == (tool, source)
            assert head.get_extruder() is tools.tools[tool]
            self.run(self.button('OK'))
            config = self.printer.lookup_object('configfile').get_status(self.now)['settings']
            assert config[LOGICAL_EXTRUDERS[tool]]['max_extrude_only_distance'] == 100
            heater = tools.tools[tool].heater
            heater.set_pwm = lambda *_: None

            def measure(temp):
                self.now += 1.1
                self.refresh()
                voltage = temp * self.board.NOZZLE_MV_PER_C / self.board.ADC_REFERENCE_MV
                self.board._deliver_adc(tool, [(self.now, voltage)], self.now)

            self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=220' % LOGICAL_EXTRUDERS[tool])
            measure(heater.min_extrude_temp - 5.)
            assert not tools.tools[tool].get_status(self.now)['can_extrude']
            self.reject(jog(1), 'Heat the selected nozzle')
            measure(220.)
            measured, target = heater.get_temp(self.now)
            assert target == 220. and measured > 219., (measured, target)
            assert head.get_status(self.now)['extruder'] == LOGICAL_EXTRUDERS[tool]
            assert tools.tools[tool].get_status(self.now)['can_extrude']
            # Periodic board packets can be delayed while ADC readings still arrive.
            self.board.inputs_received = self.board.status_received = self.now - 1.
            assert tools.tools[tool].get_status(self.now)['can_extrude']
            with patch.object(self.board, '_fresh_inputs', side_effect=TimeoutError('No live MCU input reply')):
                self.reject(jog(1), 'No live MCU input reply')
            self.board.inputs['raw'][name.lower()+'_a'] = 0
            self.run(jog(1))
            assert moves == [(tool, 1.)]
            moves.clear()
            self.board.inputs['raw'][name.lower()+'_a'] = 1
            assert not moves
            self.run('RESPOND TYPE=command MSG="action:prompt_end"')
            assert self.messages[-1] == '// action:prompt_end'
            other_heater = tools.tools[1-tool].heater
            other_ready = other_heater.can_extrude
            other_heater.can_extrude = False
            self.run('ACTIVATE_EXTRUDER EXTRUDER='+LOGICAL_EXTRUDERS[1-tool])
            self.reject(jog(1), 'Heat the selected nozzle')
            other_heater.can_extrude = other_ready
            self.run('ACTIVATE_EXTRUDER EXTRUDER='+LOGICAL_EXTRUDERS[tool])
            self.reject(jog(100.01), '0.1 to 100 mm')
            self.enabled = 1
            self.doors = 1
            self.reject(jog(1), 'Close the front door and top cover')
            self.enabled = self.doors = 0
            for distance in (100., -100.):
                moves.clear()
                before_xyz = head.get_position()[:3]
                self.run(jog(distance))
                assert moves and {nozzle for nozzle, _ in moves} == {tool}
                assert abs(sum(mm for _, mm in moves)-distance) < 1e-8
                assert head.get_position()[:3] == before_xyz and tools.shared.motion_queue is None
                assert monitor.owned_tool is None
            if source == 'CASSETTE':
                assert feeder == [1, 0, 4, 0]
                moves.clear()
                before_feed = len(feeder)
                def cool_after_first_move():
                    if moves:
                        measure(heater.min_extrude_temp - 5.)
                with patch.object(head, 'wait_moves', cool_after_first_move):
                    self.reject(jog(100), 'Heat the selected nozzle')
                assert moves == [(tool, 10.)]
                assert feeder[before_feed:] == [1, 0]
                assert monitor.owned_tool is None and tools.shared.motion_queue is None
            moves.clear()
            self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=0' % LOGICAL_EXTRUDERS[tool])
            self.run('INVENTURE_STOP')
            assert tools.manual_extrusion.selection is None
            assert tools.tools[tool].get_status(self.now)['can_extrude'] == (heater.can_extrude and heater.get_temp(self.now)[0] >= heater.min_extrude_temp)
            if source == 'CASSETTE':
                self.device.scenario = 'unload_hold_a'
                self.run('INVENTURE_UNLOAD TOOL=%s TEMP=230' % name)
                self.until(None)
                report = self.board.load_test_last
                assert report['phase'] == 'failed' and report['reason'] == 'unload_sensor_still_present'
                assert not self.device.active() and tools.manual_extrusion.selection == (tool, source)
                measure(heater.min_extrude_temp - 5.)
                assert not tools.tools[tool].get_status(self.now)['can_extrude']
                self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=250' % LOGICAL_EXTRUDERS[tool])
                measure(250.)
                assert tools.tools[tool].get_status(self.now)['can_extrude']
                before_xyz = head.get_position()[:3]
                for distance in (2., -2.):
                    self.run(jog(distance))
                assert moves == [(tool, 2.), (tool, -2.)], moves
                assert head.get_position()[:3] == before_xyz and heater.target_temp == 250.
                assert tools.shared.motion_queue is None and monitor.owned_tool is None
                self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=0' % LOGICAL_EXTRUDERS[tool])
                self.run('INVENTURE_STOP')
                measure(25.)
                self.device.scenario = 'short'
                moves.clear()
        self.printer.send_event('inventure:before_home')
        assert head.get_extruder() is tools.tools[0] and tools.shared.motion_queue is None
        print('PASS Fluidd 100 mm on T0/T1 after real reheating commands, cold, delayed MCU data and live interlocks')
        print('PASS T0/T1 250 C Fluidd extrusion and retraction after an occupied inlet ends cassette unload')

    def verify_menu_telemetry(self):
        self.board.temperatures[0] = 25.
        self.run('INVENTURE_LOAD_TEST ACTION=HEAT TOOL=T0 TARGET=210')
        self.tick()
        view = self.menu.view
        token, labels = view.token, view.options
        self.board.temperatures[0] = 27.
        self.menu._tick(self.now)
        assert self.menu.view is view and view.token == token and view.options != labels
        self.run('INVENTURE_STOP')
        self.menu._tick(self.now)
        self.idle()

        self.run('INVENTURE_MATERIAL_MENU')
        view = self.menu.view
        old_token = view.token
        self.menu.panel_move(1)
        assert self.menu.view is view and view.token != old_token
        self.reject('INVENTURE_ZORTRAX OP=CHOOSE TOKEN='+old_token+' INDEX=1', 'Menu view expired')
        self.press('Model')
        assert self.oled.oem_menu.page == 'model_material'
        print('PASS OLED keeps the physical cursor and rejects stale selection while updating status')

    def verify_macro_temperatures(self):
        from extras.inventure_tools_core import LOGICAL_EXTRUDERS

        tools = self.printer.lookup_object('inventure_tools')
        saved = self.board.material_service.profiles
        self.board.material_service.profiles = {
            'T0': dict(load_temp=213., unload_temp=214.),
            'T1': dict(load_temp=216., unload_temp=217.),
        }
        checks = 0
        try:
            for tool, action in product((0, 1), ('LOAD', 'UNLOAD')):
                name = 'T%d' % tool
                self.sources.set(name, 'CASSETTE')
                fallback = self.board.material_service.profiles[name][action.lower()+'_temp']
                for main, explicit, expected in (
                        (250., None, 250.), (250., 240., 240.),
                        (0., None, fallback), (0., 245., 245.)):
                    self.menu._tick(self.now)
                    self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=%g'
                             % (LOGICAL_EXTRUDERS[tool], main))
                    command = 'INVENTURE_%s TOOL=%s' % (action, name)
                    if explicit is not None:
                        command += ' TEMP=%g' % explicit
                    self.run(command)
                    context = self.board.load_test_context
                    assert context is not None
                    assert (context['tool'], context['target']) == (tool, expected), (
                        command, main, context['target'], expected)
                    assert context['factory']['parameters']['target'] == expected
                    assert context['factory']['operation'] == ('AUTO' if action == 'LOAD' else 'UNLOAD')
                    self.run('INVENTURE_STOP')
                    self.idle()
                    assert tools.tools[tool].heater.target_temp == 0.
                    checks += 1
                for main, expected in ((250., 250.), (0., fallback)):
                    self.menu._tick(self.now)
                    self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=%g'
                             % (LOGICAL_EXTRUDERS[tool], main))
                    self.run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=CASSETTE ACTION=%s' % (name, action))
                    assert 'at %gC?' % expected in self.menu.view.title
                    if tool:
                        self.press('Yes / Start')
                    else:
                        self.run(self.button('Yes / Start'))
                    context = self.board.load_test_context
                    assert context and (context['tool'], context['target']) == (tool, expected)
                    self.run('INVENTURE_STOP')
                    self.idle()
                    checks += 1
                self.menu._tick(self.now)
                self.sources.set(name, 'EXTERNAL')
                self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=250' % LOGICAL_EXTRUDERS[tool])
                self.run('INVENTURE_%s_SPOOL TOOL=%s TEMP=240' % (action, name))
                context = self.board.load_test_context
                assert context and (context['tool'], context['target']) == (tool, 240.)
                self.run('INVENTURE_STOP')
                self.idle()
                checks += 1
        finally:
            self.board.material_service.profiles = saved
        print('PASS %d T0/T1 temperature cases: literal macros, Tool card/OLED, explicit TEMP, Fluidd target and material fallback'
              % checks)

    def verify_hot_material_service(self):
        from extras.inventure_tools_core import LOGICAL_EXTRUDERS

        tools = self.printer.lookup_object('inventure_tools')
        heaters = self.printer.lookup_object('heaters')
        stepper_enable = self.printer.lookup_object('stepper_enable')
        self.board.adc_accepting = True
        self.enabled, self.doors = 0, 3
        for nozzle in tools.tools:
            tools.print_thermal.guard_heater(nozzle.heater)

        def measure(tool, temperature):
            self.now += 1.1
            self.refresh()
            voltage = temperature * self.board.NOZZLE_MV_PER_C / self.board.ADC_REFERENCE_MV
            self.board._deliver_adc(tool, [(self.now, voltage)], self.now)

        def heat(tool):
            self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=250' % LOGICAL_EXTRUDERS[tool])
            measure(tool, 250.)
            tools.tools[tool].heater.last_pwm_value = .2

        def wait_for_pwm_off(at):
            self.now = max(self.now, at)
            for heater in heaters.heaters.values():
                if not heater.target_temp:
                    heater.last_pwm_value = 0.
            self.refresh()
            return self.now

        service_attempts = []
        initial_control = self.device.control

        def control(args):
            if tuple(args) == (1, 2):
                assert not any(h.target_temp or h.last_pwm_value for h in heaters.heaters.values())
                service_attempts.append(self.now)
                if len(service_attempts) == 1:
                    return dict(self.board.control_reply, active=1, reject=2)
            return initial_control(args)

        with patch.object(self.loop, 'pause', wait_for_pwm_off), \
                patch.object(stepper_enable, 'motor_off',
                             lambda: self.printer.send_event('stepper_enable:motor_off', self.now)), \
                patch.dict(self.board.commands, control=support.Wire(control)):
            self.sources.set('T0', 'CASSETTE')
            self.device.a = 1
            for abort in (True, False):
                self.menu._tick(self.now)
                assert self.menu.active is None, self.menu.get_status(self.now)['active']
                heat(0)
                measure(0, 262.)
                self.run('INVENTURE_TOOL_MATERIAL TOOL=T0 SOURCE=EXTERNAL ACTION=UNLOAD')
                assert self.menu.view.title == 'T0 unload at 250C?'
                self.run(self.button('Yes / Start'))
                context = self.board.load_test_context
                assert context['factory']['operation'] == 'UNLOAD' and context['target'] == 250.
                assert 'cooldown_until' in context['factory']
                assert tools.tools[0].heater.target_temp == 0.
                before = len(self.device.packets)
                self.tick()
                assert not self.device.active() and len(self.device.packets) == before
                if abort:
                    self.run('INVENTURE_STOP')
                    self.idle()
                    assert not tools.tools[0].heater.target_temp
                else:
                    measure(0, context['target'] + 8.)
                    self.tick()
                    assert 'cooldown_until' not in context['factory']
                    assert self.device.active() and len(self.device.packets) > before
                    for _ in range(600):
                        self.tick()
                        assert self.board.load_test_context is context, self.board.load_test_last.get('reason')
                    assert context['factory']['phase'] == 'HEAT'
                    measure(0, context['target'])
                    for _ in range(2000):
                        if context['factory'].get('material_prompt') is not None:
                            break
                        self.tick()
                        assert self.board.load_test_context is context, self.board.load_test_last.get('reason')
                    else:
                        raise AssertionError('No cassette unload completion prompt')
                    self.run(self.button('Finish / heaters off'))
                    self.until(None)
                    assert self.board.load_test_last['phase'] == 'done'
            assert service_attempts[1] > service_attempts[0]
            heat(0)
            self.run('INVENTURE_TOOL_MATERIAL TOOL=T0 SOURCE=EXTERNAL ACTION=LOAD')
            self.run(self.button('Z-ABS'))
            old_review = self.button('Load at 250 C')
            self.run('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=245')
            self.run(old_review)
            self.idle()
            self.run(self.button('Load at 245 C'))
            context = self.board.load_test_context
            assert context['factory']['operation'] == 'SPOOL_LOAD'
            assert context['target'] == 245. and 'cooldown_until' not in context['factory']
            assert not tools.tools[0].heater.target_temp
            self.until('FLOW')
            self.run(self.button('Filament is flowing'))
            self.until('FINISH')
            self.run(self.button('Material removed'))
            assert self.until(None)['phase'] == 'done'
            self.idle()
            for tool, source, action in product((0, 1), ('CASSETTE', 'EXTERNAL'), ('LOAD', 'UNLOAD')):
                self.menu._tick(self.now)
                name = 'T%d' % tool
                self.sources.set(name, source)
                self.device.a = 1
                heat(1 - tool)
                target = 232. + tool
                self.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=%g' % (LOGICAL_EXTRUDERS[tool], target))
                measure(tool, target)
                self.run('INVENTURE_TOOL_MATERIAL TOOL=%s SOURCE=%s ACTION=%s' % (name, source, action))
                select = self.press if tool else lambda label: self.run(self.button(label))
                if source == 'CASSETTE':
                    assert 'at %gC?' % target in self.menu.view.title
                    select('Yes / Start')
                else:
                    if action == 'LOAD':
                        select('External Support' if tool else 'External')
                    assert 'Set temperature' not in dict(self.menu.view.options)
                    select('%s at %g C' % (action.title(), target))
                context = self.board.load_test_context
                assert context and (context['tool'], context['target']) == (tool, target)
                self.run('INVENTURE_STOP')
                self.idle()
        print('PASS T0 and T1 use the main target for cassette and spool load/unload; updated review, cooldown, cancel and PWM handoff')


def exercise_field_transport(state_directory):
    """Replay the recorded occupied inlet and missing encoder edges, without claiming physical diagnosis."""
    from extras.inventure_factory_core import E_STEPS_PER_MM

    fixture_path = Path(__file__).resolve().parents[1]/'tests/fixtures/field_filament_20261208.json'
    fixture = json.loads(fixture_path.read_text())
    cases = {row['reason']: row for row in fixture['material_failures']}
    for tool, reason in product((0, 1), ('l3_no_transport', 'unload_sensor_still_present')):
        recorded = cases[reason]
        replay = SpoolReplay(state_directory/('field-%d-%s.json' % (tool, reason)))
        try:
            replay.device.scenario = 'no_edges' if reason == 'l3_no_transport' else 'unload_hold_a'
            replay.device.a = recorded['snapshot']['a']
            replay.device.b = recorded['snapshot']['b']
            replay.device.pulses = recorded['snapshot']['pulses']
            replay.device.last_edge = None
            action = 'LOAD' if reason == 'l3_no_transport' else 'UNLOAD'
            replay.run('INVENTURE_%s TOOL=T%d TEMP=%g' % (action, tool, recorded['target_c']))
            context = replay.board.load_test_context
            for name, value in recorded['parameters'].items():
                assert context['factory']['parameters'][name] == value, (name, value)
            replay.until(None)
            result = replay.board.load_test_last
            assert (result['phase'], result['reason']) == (recorded['phase'], reason)
            factory = result['factory']
            assert factory['history'] == recorded['history']
            assert factory['snapshot']['a'] == 1 and factory['snapshot']['pulses'] == 0
            steps = factory['e_steps_by_phase']
            if reason == 'l3_no_transport':
                assert steps['L1'] == recorded['steps']['L1']
                assert steps['L3'] == recorded['steps']['L3'] == 250 * E_STEPS_PER_MM
            else:
                # The host timer samples at 120 ms here, unlike the physical log.
                # Compare the quiet timeout and A-release bound, not identical elapsed steps.
                assert 3.8 <= -steps['U1'] / E_STEPS_PER_MM <= 4.2
                assert steps['U2'] == recorded['steps']['U2'] == -1
                assert 5.8 <= -steps['U3'] / E_STEPS_PER_MM <= 6.1
            replay.idle()
            assert replay.device.output(6+tool)['duty'] == 0
            print('PASS field %s:%d -> T%d %s: bounded stop with A=1 and zero encoder edges'
                  % (fixture['source']['filename'], recorded['line'], tool, reason))
        finally:
            executor = replay.printer.lookup_object('aio_executor', None)
            if executor is not None:
                executor._handle_disconnect()
            replay.loop.finalize()


def exercise_rfid(replay):
    import struct
    from extras.inventure_factory_core import FactoryError, parameters
    from extras.inventure_cartridge_stock import CartridgeStock
    from extras.inventure_materials_core import CATALOG
    from extras.inventure_rfid_core import ACK, counter_block, crc8, frame

    board = replay.board
    reader = replay.printer.lookup_object('inventure_rfid', None)
    if reader is None or not reader.enabled:
        return
    reader.stock = CartridgeStock(replay.sources.path.with_name('stock.json'))

    def submit(fn, *args):
        replay.loop.verify_can_pause()
        return fn(*args)

    reader.executor = SimpleNamespace(submit=submit)
    for row in CATALOG:
        if row.id >= 0:
            profile = parameters(dict(TOOL=row.material_class, MATERIAL=row.name), operation='UNLOAD',
                                 max_target=310.)
            assert profile['oem_material_target_c'] == row.load_unload_temperature_c
            assert (profile['unload_l1'], profile['unload_l2']) == (row.unload_l1_mm, row.unload_l2_mm)
    tags = {0: (b'A001', 5, 0), 1: (b'B001', 13, 1)}
    counters = [15000, 12000]
    counter_tail = [b'\x11' * 11, b'\x22' * 11]
    writes = []
    lost_write_reply = set()
    skip_selection = set()
    broken = set()
    awake = set()
    passive_attempts = {}
    # Bytes from the r0323 image, independent of the installed host module.
    wake = bytes.fromhex('55 55 00 00 00 00 00 ff 03 fd d4 14 01 17 00 00 ff 03 fd d4 14 01 17 00')
    uart = [dict(channel=slot, sent=0, received=0, errors=0) for slot in (0, 1)]

    def checked(data):
        return data + bytes([crc8(data)])

    def reply_frame(channel, opcode, response=b''):
        reply = ACK + frame(opcode + 1, response, tfi=0xd5)
        uart[channel]['received'] += len(reply)
        for offset in range(0, len(reply), 7):
            board._uart_rx(dict(channel=channel, data=reply[offset:offset+7]))

    def wire(args):
        channel, payload = args
        uart[channel]['sent'] += len(payload)
        if payload == wake:
            awake.add(channel)
            reply_frame(channel, 0x14)
            return
        if payload == ACK or channel not in awake:
            return
        assert payload[5] == 0xd4
        opcode = payload[6]
        tag = tags.get(channel)
        if opcode == 2:
            response = b'\x32\x01\x06\x07'
        elif opcode == 0x14:
            assert payload == frame(0x14, b'\x01')
            response = b''
        elif opcode == 0x32:
            assert payload[7:10] == b'\x05\xff\x01'
            passive_attempts[channel] = payload[10] + 1
            response = b''
        elif opcode == 0x4a:
            response = (b'\x00' if tag is None or passive_attempts[channel] < 3 or channel in skip_selection
                        else b'\x01\x01\x00\x04\x08\x04' + tag[0])
            skip_selection.discard(channel)
        else:
            assert opcode == 0x40 and payload[7] == 1 and payload[8] in (0x60, 0x30, 0xa0)
            response = b'\x00'
            if payload[8] == 0x30:
                _, material, role = tag
                meta = bytes([material, 0, 0, 0, 0]) + struct.pack('<i', 20000) + bytes([role]) + bytes(5)
                color = checked(b'Black' + bytes(26))
                counter = checked(counter_block(counters[channel])[:4] + counter_tail[channel])
                blocks = {4: checked(meta), 5: color[:16], 6: color[16:], 8: counter}
                block = payload[9]
                response += blocks[block] if (channel, block) not in broken else bytes(15) + b'\xff'
            elif payload[8] == 0xa0:
                assert payload[9] == 8 and tag is not None
                block = payload[10:26]
                assert block[4:15] == counter_tail[channel] and crc8(block[:-1]) == block[-1]
                counters[channel] = struct.unpack_from('<i', block)[0]
                writes.append((channel, tag[0], counters[channel]))
                if channel in lost_write_reply:
                    lost_write_reply.remove(channel)
                    skip_selection.add(channel)
                    return
        reply_frame(channel, opcode, response)

    class Completion:
        value = None

        def wait(self, deadline, default):
            return default if self.value is None else self.value

        def complete(self, value):
            self.value = value

    def pause(at):
        replay.now = max(replay.now, at)
        replay.refresh()
        return replay.now

    def callback(fn, waketime=None):
        fn(replay.now)

    board.commands.update(uart=support.Wire(wire),
                          uart_status=support.Wire(lambda args: board._uart_status(uart[args[0]])))
    board.adc_accepting = True
    reader._connect()
    with patch.object(replay.loop, 'completion', Completion), patch.object(replay.loop, 'pause', pause), \
            patch.object(replay.loop, 'register_callback', callback), \
            patch.object(replay.loop, 'register_async_callback', callback):
        for slot in (0, 1):
            with patch.object(reader, 'WAKE_SEQUENCE', b'\x55'):
                replay.run('INVENTURE_RFID_SELFTEST CHANNEL=%d' % slot)
            assert reader.channels[slot]['error']['detail'] == 'MODULE_SELFTEST: ACK_TIMEOUT'
            assert slot not in awake and uart[slot]['received'] == 0
            replay.run('INVENTURE_RFID_SCAN CHANNEL=%d' % slot)
            assert reader.channels[slot]['module_ok'] and slot in awake
        for status in reader.get_status(replay.now)['channels']:
            assert status['uart']['sent'] > 0 and status['uart']['received'] > 0
            assert status['ready'] and passive_attempts[status['channel']] == 5
        replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=rfid_info PROMPT=1')
        assert {'RFID 41303031', 'RFID 42303031', 'Filament at inlet'} <= set(replay.menu.view.data['readings'])
        replay.run(replay.button('Back'))
        print('PASS both cold readers require the r0323 wake burst before ACK and expose MCU UART counters')
        for slot, material, target, distances in ((0, 'Z-PETG', 245, (50, 50)),
                                                    (1, 'Z-SUPPORT-PLUS', 240, (30, 70))):
            inlet = 't%d_a' % slot
            board.inputs['raw'][inlet] = 0
            replay.run('INVENTURE_RFID_SCAN CHANNEL=%d' % slot)
            status = reader.get_status(replay.now)['channels'][slot]
            assert status['tag']['material'].upper().replace(' ', '-') == material, status
            assert status['filament_at_inlet'] is False, status
            assert status['loaded_material'] is None
            saved_tag = tags[slot]
            for action in ('LOAD', 'UNLOAD'):
                replay.device.a = 1
                board.inputs['raw'][inlet] = 1
                if action == 'UNLOAD':
                    counters[slot] -= 125
                    replay.run('INVENTURE_RFID_SCAN CHANNEL=%d' % slot)
                    tags[slot] = None
                    replay.run('INVENTURE_RFID_SCAN CHANNEL=%d' % slot)
                    status = reader.get_status(replay.now)['channels'][slot]
                    assert status['tag'] is None and status['filament_at_inlet'] is True
                    assert status['display']['tag']['uid'] == saved_tag[0].hex()
                    replay.run('INVENTURE_RFID_SCAN CHANNEL=%d' % slot)
                    assert reader.get_status(replay.now)['channels'][slot]['display']['tag'] is None
                    assert status['loaded_material']['uid'] == saved_tag[0].hex()
                    assert status['loaded_material']['remaining_mm'] == counters[slot]
                before_tx = uart[slot]['sent']
                replay.run('INVENTURE_TOOL_MATERIAL TOOL=T%d SOURCE=CASSETTE ACTION=%s' % (slot, action))
                assert replay.menu.view.kind == 'confirm' and '%gC' % target in replay.menu.view.title
                row = ('RFID length: %.1f m' % (counters[slot] / 1000.) if action == 'LOAD'
                       else 'Loaded material: '+status['loaded_material']['material'])
                assert (row, None) in replay.menu.view.options
                replay.idle()
                if slot:
                    replay.press('Yes / Start')
                else:
                    replay.run(replay.button('Yes / Start'))
                active = board.load_test_context
                assert active['tool'] == slot and active['target'] == target
                p = active['factory']['parameters']
                assert p['material'] == material and (p['unload_l1'], p['unload_l2']) == distances
                for _ in range(2000):
                    replay.tick()
                    if active['factory'].get('material_prompt'):
                        break
                else:
                    raise AssertionError('RFID cassette service did not reach its normal finish prompt')
                replay.run(replay.button('Finish / heaters off'))
                replay.until(None)
                assert board.load_test_last['phase'] == 'done'
                if action == 'LOAD':
                    loaded = reader.loaded_tag(slot)
                    assert loaded and loaded.uid == saved_tag[0]
                    raw = dict(board.inputs['raw'])
                    now = replay.now
                    replay.printer.send_event('inventure:filament_inputs', raw, now)
                    replay.printer.send_event('inventure:filament_inputs', {**raw, inlet:0}, now + .05)
                    replay.printer.send_event('inventure:filament_inputs', raw, now + .10)
                    board.status_received = now - 1.
                    with patch.object(replay.loop, 'monotonic', return_value=now + .10):
                        for sample_time in (now, now + 3., now + 5.):
                            status = reader.get_status(sample_time)['channels'][slot]
                            assert status['filament_at_inlet'] is None
                            assert status['display']['filament_at_inlet'] is True
                            assert status['display']['loaded_material']['uid'] == saved_tag[0].hex()
                        stale = reader.get_status(now + 5.2)['channels'][slot]['display']
                        assert stale['filament_at_inlet'] is None and stale['loaded_material'] is None
                        with patch.dict(board.status, fault=1):
                            faulted = reader.get_status(now + .10)['channels'][slot]['display']
                            assert faulted['filament_at_inlet'] is None and faulted['loaded_material'] is None
                        with patch.object(board, 'connected', False):
                            disconnected = reader.get_status(now + .10)['channels'][slot]['display']
                            assert disconnected['filament_at_inlet'] is None and disconnected['loaded_material'] is None
                    replay.refresh()
                else:
                    assert uart[slot]['sent'] == before_tx
                    assert reader.loaded[slot] is None
                    board.inputs['raw'][inlet] = 0
            tags[slot] = saved_tag

        request = 'INVENTURE_TOOL_MATERIAL TOOL=T0 SOURCE=CASSETTE ACTION=LOAD'
        replay.run(request)
        receipt = replay.button('Yes / Start')
        tags[0] = (b'A002', 5, 0)
        replay.reject(receipt, 'changed since review')
        replay.idle()

        tags[1] = (b'B002', 5, 0)
        replay.reject('INVENTURE_LOAD TOOL=T1', 'tag class')
        replay.idle()
        del tags[1]
        before_tx = uart[1]['sent']
        board.temperatures[1] = 25.
        replay.run('INVENTURE_UNLOAD TOOL=T1')
        assert board.load_test_context is not None
        assert uart[1]['sent'] == before_tx
        replay.run('INVENTURE_STOP')
        replay.idle()
        broken.add((0, 8))
        replay.reject('INVENTURE_LOAD TOOL=T0', 'tag crc')
        replay.idle()
        broken.clear()

        counters[0] = -4000
        replay.reject('INVENTURE_LOAD TOOL=T0', 'used cartridge warning')
        replay.run(request)
        assert ('Used cartridge warning', None) in replay.menu.view.options
        replay.run(replay.button('No / Back'))
        replay.idle()
        replay.run(request)
        replay.run(replay.button('Yes / Start'))
        assert board.load_test_context is not None
        replay.run('INVENTURE_STOP')
        print('PASS R30 dual RFID, separate inlet and load identity, confirmed profile, and unload without a cassette or any RFID traffic')

        # Exercise the actual write/readback wire code on two color/material
        # records and reconstruct the inventory from the persisted intent.
        counters[:] = [15000, 12000]
        tags.update({0: (b'A001', 5, 0), 1: (b'B001', 13, 1)})
        replay.idle()
        for slot in (0, 1):
            board.inputs['raw']['t%d_a' % slot] = 1
            tag = reader.read_current(slot)
            reader.confirm_load(slot, tag)
            reader.account_load_purge(tag, 24672 if slot == 0 else 11520)
            assert reader.stock_status(tag)['effective_remaining_mm'] == (14974.3, 11988.)[slot]
        reader._checkpoint()
        stats = replay.printer.lookup_object('print_stats')
        with patch.object(stats, 'state', 'printing'):
            reader._tick(replay.now)
        assert not writes
        # First slot applied the write, then vanished before readback.
        lost_write_reply.add(0)
        reader.next_channel = 0
        reader._tick(replay.now)
        assert writes == [(0, b'A001', 14975)]
        restored = CartridgeStock(reader.stock.path)
        assert restored.bindings == [tag.identity() for tag in reader.loaded]
        assert restored.rows[reader.loaded[0].identity()].intent is not None
        reader.stock, reader.loaded = restored, [None, None]
        reader.next_channel = 0
        reader._tick(replay.now)
        assert writes == [(0, b'A001', 14975)] and reader.loaded_tag(0).remaining_mm == 14975
        balance = reader.material_status(reader.loaded_tag(0))
        assert balance['effective_remaining_mm'] == 14974.3 and balance['remaining_mm'] == 14975
        # A different UID in T1 cannot be charged for the loaded cassette.
        tags[1] = (b'B002', 13, 1)
        reader._tick(replay.now)
        assert len(writes) == 1 and reader.loaded_tag(1) is None
        tags[1] = (b'B001', 13, 1)
        counters[1] -= 40
        reader.next_channel = 1
        reader._tick(replay.now)
        assert reader.stock_status(reader.visible_tag(1))['stock_state'] == 'conflict' and len(writes) == 1
        counters[1] += 40
        reader.next_channel = 1
        reader._tick(replay.now)
        assert writes[-1] == (1, b'B001', 11988)
        assert reader.loaded_tag(1) is None  # The observed replacement invalidated the old load proof.
        assert reader.stock_status(reader.visible_tag(1))['stock_state'] == 'on_tag'
        print('PASS R30 stock write on both UARTs, metadata preserved, verified retry after restart, load restore and UID conflict')

        for slot in (0, 1):
            tag = reader.read_current(slot)
            reader.confirm_load(slot, tag)
            report = dict(live=1, mode=1, a=1, forward=0, reverse=0)
            assert reader._checkpoint()
            durable = reader.stock.path.read_bytes()
            write_count = len(writes)
            with patch.object(reader.stock, 'save', side_effect=OSError('disk unavailable before print')):
                try:
                    reader.begin_print_segment(slot, report)
                except FactoryError as exc:
                    assert 'stock journal is unavailable' in str(exc), str(exc)
                else:
                    raise AssertionError('Cassette printing started without a durable open marker')
            assert reader.segment is None and not reader.stock.rows[tag.identity()].open
            assert reader.stock.path.read_bytes() == durable and len(writes) == write_count
            assert reader._checkpoint() and reader.save_error is None
            # A repaired filesystem permits a fresh start. Its persisted open
            # marker must still recover as interrupted on an abrupt restart.
            reader.begin_print_segment(slot, report)
            identity = tag.identity()
            reader._account_transport(slot, dict(report, forward=3600))
            # The older durable snapshot already protects an open segment
            # if power is lost before the shutdown callback can save.
            on_disk = CartridgeStock(reader.stock.path)
            assert on_disk.rows[identity].interrupted and not on_disk.rows[identity].open
            deferred = []
            with patch.object(replay.loop, 'register_callback', deferred.append), replay.loop.assert_no_pause():
                reader._shutdown()
            assert reader.segment is None and len(deferred) == 1
            deferred.pop()(replay.now)
            reader.stock = CartridgeStock(reader.stock.path)
            reader.loaded, reader.stopped = [None, None], False
            record = reader.stock.rows[identity]
            assert record.interrupted and not record.open and record.steps >= 3600
            other_identity = reader.read_current(1 - slot).identity()
            other = reader.stock.rows[other_identity]
            reader.next_channel = slot
            write_count = len(writes)
            reader._tick(replay.now)
            assert len(writes) == write_count

            remaining = counters[slot] - 25
            command = ('INVENTURE_RFID_RECONCILE CHANNEL=%d EXPECTED_UID=%s REMAINING_MM=%d '
                       'ACK=CONFIRM_CASSETTE_STOCK') % (slot, tag.uid.hex(), remaining)
            with board.gcode.get_mutex():
                with patch.object(stats, 'state', 'paused'):
                    replay.reject(command, 'requires an idle printer')
                replay.reject(command.split(' ACK=')[0], 'ACK=CONFIRM_CASSETTE_STOCK')
                replay.reject(command.replace(tag.uid.hex(), 'deadbeef'), 'freshly read cassette')
                replay.reject(command.replace(str(remaining), str(counters[slot])), 'Confirmed stock must be')
                counters[slot] -= 40
                replay.reject(command, 'RFID balance changed')
                counters[slot] += 40
                with patch.object(reader.stock, 'save', side_effect=OSError('disk unavailable')):
                    replay.reject(command, 'Cassette stock could not be saved')
                assert reader.stock.rows[identity].interrupted
                assert CartridgeStock(reader.stock.path).rows[identity].interrupted
                replay.run(command)
            assert 'Confirmed stock %d mm' % remaining in replay.messages[-1]
            assert len(writes) == write_count and reader.stock.rows[other_identity] == other
            reader.stock = CartridgeStock(reader.stock.path)
            assert not reader.stock.rows[identity].interrupted
            assert reader.stock_status(tag)['effective_remaining_mm'] == remaining
            reader.next_channel = slot
            reader._tick(replay.now)
            assert writes[-1] == (slot, tag.uid, remaining) and len(writes) == write_count + 1
            assert reader.stock_status(reader.visible_tag(slot))['stock_state'] == 'on_tag'
        print('PASS T0 and T1 refuse unsaved print accounting, retain the previous journal and retry after disk recovery')
        print('PASS interrupted T0 and T1 stock survives shutdown, verifies the same tag and saves only the confirmed balance')


if __name__ == '__main__':
    with TemporaryDirectory() as temp:
        replay = SpoolReplay(Path(temp)/'inventure_jam_sources.json')
        try:
            replay.verify_material_tree()
            replay.exercise()
            replay.verify_tool_buttons()
            replay.verify_cassette_refusal()
            replay.verify_direct_cassette()
            replay.verify_menu_telemetry()
            replay.verify_fluidd_jog()
            replay.verify_macro_temperatures()
            replay.verify_hot_material_service()
        finally:
            executor = replay.printer.lookup_object('aio_executor', None)
            if executor is not None:
                executor._handle_disconnect()
            replay.loop.finalize()
        exercise_field_transport(Path(temp))
        replay = SpoolReplay(Path(temp)/'rfid_sources.json', rfid_enabled=True)
        try:
            exercise_rfid(replay)
        finally:
            executor = replay.printer.lookup_object('aio_executor', None)
            if executor is not None:
                executor._handle_disconnect()
            replay.loop.finalize()
