"""Exercise the installed Klippy menu and the R30 lighting command boundary."""
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from replay_spool import SpoolReplay, config
from validate import model_print_fan
from extras.inventure_jam_monitor import classify
from extras.inventure_lighting import BREATHE, ERROR_CYCLE, STEADY, LightingSettings, RGB_SCENE, RGB_STATE
from extras.inventure_menu_core import SettingsStore
from extras.inventure_oled_render import Frame, get_oem_assets
from extras.inventure_operator_settings import ControlSettings
from extras.inventure_power import HOLD_TIME
from extras.inventure_power_led import RESPONSE as POWER_LED_RESPONSE
from test_orange_pi_door_policy import policy

PROBE = 'static_digital_output inventure_power_led_probe'


def exercise_part_cooling(replay):
    board, menu = replay.board, replay.menu
    printer = replay.printer
    outputs = model_print_fan(printer)
    packets = []
    status = dict(run=0, channel=255, phase=0, reject=0, reason=0, required=0, applied=0,
                  on_edges=65535, off_edges=65535, pcb_adc=100, pcb_temp=25, passed=0, failed=0)

    def fan_test(args):
        action, channel = args
        packets.append(tuple(args))
        if action == 1:
            assert board.control_reply['mode'] in (0, 2) and outputs[-1] == ('PB14', 0)
            status.update(run=status['run']+1, phase=1, channel=channel, applied=1 << channel)
        elif action == 5:
            status.update(phase=5, applied=0)
        return status.copy()

    def expect(speed):
        assert outputs[-1] == ('PB14', round(speed * 12000000 / 255.)), outputs
        assert printer.lookup_object('fan').get_status(replay.now)['speed'] == speed / 255.

    board.commands['fan_manual'] = SimpleNamespace(send=fan_test)
    replay.run('M107')
    assert not outputs and board.control_reply['mode'] == 0
    replay.run('M106 S128')  # Fluidd sends this command to the native fan.
    assert board.control_reply['mode'] == 1
    expect(128)
    replay.reject('M106 S256', 'maximum of 255')
    replay.run('M106 P2 S255')
    assert len(outputs) == 1

    replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_control PROMPT=1')
    replay.press('Part cooling F1')
    assert menu.view.data['value'] == 50 and menu.view.data['max'] == 100
    menu.panel_move(-1)
    replay.press('Apply')
    expect(131)

    with patch.object(printer.lookup_object('toolhead'), 'wait_moves'), \
            patch.object(printer.lookup_object('stepper_enable'), 'motor_off'):
        replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=klipper_fan_test PROMPT=1')
        replay.press(next(label for label, _ in menu.view.options if label.startswith('F1 ')))
        replay.press('Cold printer: ON')
        assert not packets and menu.view.kind == 'confirm'
        replay.press('Yes / Start')
        assert packets == [(0, 255), (1, 1)] and menu.view.title == 'Fan F1'
        expect(0)
        replay.reject('M106 S200', 'Finish or cancel the fan test first')
        replay.reject('M107', 'Finish or cancel the fan test first')
        assert status['applied'] == 2
        replay.run('INVENTURE_FAN_TEST_END')
        assert packets[-1] == (5, 255) and menu.view.title == 'Fan test ended'
        assert status['applied'] == 0

    replay.run('M106')
    expect(255)
    replay.run('M107')
    expect(0)
    print('PASS Fluidd and physical OLED F1 speed, cold service handoff, test ownership and return to printing control')


def exercise_power(replay, calls, tick):
    oled, board, menu = replay.oled, replay.board, replay.menu
    power = oled.power
    assert {'INVENTURE_OLED_SLEEP', 'INVENTURE_OLED_WAKE'} <= board.gcode.get_command_help().keys()
    stats = replay.printer.lookup_object('print_stats')
    sd = replay.printer.lookup_object('virtual_sdcard')
    pending, queries, sleep_light = [], [], []
    sequence, previous = (menu.last_sequence or 0) + 1, None

    def sample(mask, elapsed=0., *, age=0., missed=0):
        nonlocal sequence, previous
        replay.now += elapsed
        replay.refresh()
        sequence += (mask != previous) + missed
        previous = mask
        raw = sum(board.inputs['raw'].get(name, 0) << bit
                  for bit, name in enumerate(board.INPUT_NAMES[:12]))
        board._inputs({'buttons': mask, 'sequence': sequence, 'raw': raw | (mask << 12),
                       '#receive_time': replay.now - age})

    def finish():
        assert len(pending) == 1, pending
        pending.pop()(replay.now)

    def gesture(length=.15):
        sample(8, .01)
        sample(0, length)

    power.stop()
    oled.wake_wait = oled.wake_gesture = False
    menu._tick(replay.now)
    board.commands.update(
        inputs=SimpleNamespace(send=queries.append),
        oled_sleep_light=SimpleNamespace(send=lambda args: sleep_light.append(args[0])))
    with patch.object(replay.loop, 'register_callback', lambda cb: pending.append(cb)), \
            patch.object(replay.loop, 'register_async_callback', lambda cb: cb(replay.now)):
        # A latched key on host startup or missing sequence cannot grant a hold.
        sample(8)
        replay.run('INVENTURE_PANEL_BUTTONS_STATUS')
        assert json.loads(replay.messages[-1].split('INVENTURE_PANEL_BUTTONS ', 1)[1])['pressed'] == ['Power']
        sample(8, .32)
        sample(0, .01)
        assert not pending and power.last_action is None

        replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_settings PROMPT=1')
        board._oled_input_receipt = oled._input_receipt() + (True,)
        sample(0, .30)
        gesture()
        assert oled.oem_menu.page == 'klipper_main' and power.last_action == 'back'
        assert not pending
        sample(8, .03)
        sample(12, .09)
        sample(0, .21)
        sample(8, .12)
        sample(0, .33, missed=1)
        assert not pending and not power.standby
        sample(8, .02)
        sample(8, .80, age=.80)
        sample(0, .01)
        assert not pending

        sample(8, .01)
        replay.now += .301
        replay.refresh()
        oled._held_keys(replay.now)
        oled._held_keys(replay.now)
        assert queries == [[]] and not pending  # Wait for the MCU reply.
        sample(8)
        finish()
        tick()
        assert power.standby and oled.sleep_phase == 'off'
        assert not sleep_light and calls[-1] == (4, 1)
        sample(0, .02)
        gesture()  # A short Power in standby is ignored, including release.
        assert oled.sleep_phase == 'off' and not pending
        sample(8, .03)
        sample(8, .31)
        sample(8, .32)
        sample(0, .03)
        tick()
        assert power.last_action == 'wake' and not power.standby
        assert oled.sleep_phase == 'awake' and not oled.wake_gesture
        assert not sleep_light and calls[-1] == (2, 8) and not pending
        oled.wake_wait = False  # The display tests exercise actual frame ACK.

        # The Fluidd console uses the same sleep and wake command handlers.
        replay.run('INVENTURE_OLED_SLEEP')
        tick()
        assert power.standby and not sleep_light and calls[-1] == (4, 1)
        replay.run('INVENTURE_OLED_WAKE')
        tick()
        assert oled.sleep_phase == 'awake' and not sleep_light and calls[-1] == (2, 8)
        oled.wake_wait = False
        heater = replay.printer.lookup_object('extruder').get_heater()
        with patch.object(heater, 'target_temp', 210.):
            replay.reject('INVENTURE_OLED_SLEEP', 'requires an idle printer')
            assert oled.sleep_phase == 'awake'

        # A late callback may not pause a different file or resume a paused one.
        first, next_job = SimpleNamespace(name='a.gcode'), SimpleNamespace(name='b.gcode')
        requested = []
        with patch.object(sd, 'current_file', first), patch.object(sd, 'work_timer', object()), \
                patch.dict(board.gcode.gcode_handlers, PAUSE=lambda cmd: requested.append(cmd.get_command())):
            stats.state = 'printing'
            sample(0, .10)
            sample(8, .01)
            sample(0, .31)
            sd.current_file = next_job
            finish()
            assert not requested
            gesture(.31)
            finish()
            assert requested == ['PAUSE']
            stats.state = 'paused'
            gesture(.40)
            assert not pending and requested == ['PAUSE']
            stats.state = 'standby'

        # Both procedures use the normal cancellation owner and leave outputs idle.
        menu.view = None
        for request, prompt in (('INVENTURE_LOAD_SPOOL TOOL=T0 TEMP=210', 'FLOW'),
                                ('INVENTURE_LOAD TOOL=T1 TEMP=210', None)):
            replay.run(request)
            if prompt:
                replay.until(prompt)
            else:
                replay.tick()
            sample(0)  # Refresh the debounced level after service movement.
            gesture(.31)
            finish()
            replay.idle()
            assert board.load_test_last['phase'] == 'stopped' and menu.view.title == 'Cancelled'
            replay.sequence = sequence
            replay.press('OK')
            sequence = menu.last_sequence
            previous = 0
        replay.run('INVENTURE_OLED_STATUS')
        assert '"front_power":' in replay.messages[-1] and '"last_action": "material"' in replay.messages[-1]
    print('PASS PA15 back, 300 ms hold, sleep/wake, RGB, stale input, print binding and both filament stops')


def exercise_panel_roles(replay):
    oled, menu = replay.oled, replay.menu
    lookup = replay.printer.lookup_object
    keys = lookup('inventure_panel_buttons')
    assert keys.panel is oled and lookup('inventure_lighting') is oled.lighting
    assert replay.printer.event_handlers['inventure:menu_buttons'].count(oled._buttons) == 1
    replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_settings PROMPT=1')
    replay.press('Panel buttons')
    assert menu.view.title == 'Panel buttons'
    assert menu.view.data['pins'] == {'Up': 'PD7', 'Down': 'PD6', 'OK': 'PD5', 'Power': 'PA15'}
    assert menu.view.data['power']['hold_ms'] == round(oled.power.hold_time * 1000)
    replay.press('Back')
    replay.press('Power button LED')
    assert menu.view.title == 'Power button LED'
    if lookup('inventure_power_led', None) is None and lookup('output_pin inventure_power_led', None) is None:
        probe = lookup(PROBE, None) is not None
        expected = 'PG13 HIGH at startup' if probe else 'Output disabled'
        assert menu.view.data['reason'] == expected
        setup = lookup('mcu')._config_helper._config_cmds
        pg13 = [cmd for cmd in setup if 'pin=PG13 ' in cmd]
        assert pg13 == (['set_digital_out pin=PG13 value=1'] if probe else [])
        replay.run('INVENTURE_POWER_LED')
        expected = 'PG13 HIGH at startup' if probe else 'Output disabled. Use --power-led-probe on'
        assert replay.messages[-1].endswith(expected)
        replay.run('INVENTURE_POWER_LED ACTION=ON')
        assert replay.messages[-1].endswith(expected)
        replay.run('INVENTURE_POWER_LED ACTION=OFF')
        assert replay.messages[-1].endswith(
            'Use --power-led-probe off to remove PG13 HIGH' if probe else expected)
        assert [cmd for cmd in setup if 'pin=PG13 ' in cmd] == pg13
        print('PASS Power LED Fluidd and OLED status and PG13 setup:', 'OEM HIGH' if probe else 'disabled')
    replay.press('Back')
    print('PASS separate OLED, chamber RGB and front panel key owners and shared Settings entries')


def exercise_led_output(replay):
    oled, menu = replay.oled, replay.menu
    lookup = replay.printer.lookup_object
    owner = lookup('inventure_power_led', None)
    if owner is None:
        led = lookup('output_pin inventure_power_led')
        queue, pin = led.gcrq, led.mcu_pin
        send = led._set_pin
    else:
        owner.build_config()
        owner.ready()
        queue, pin = owner.queue, owner.gpio
        send = owner.write_gpio
    writes = []
    before_rgb = oled.lighting.requested
    # Use Klipper's real SET_PIN handler and digital output translation. The
    # connection and lookahead queue boundary are simulated.
    with patch.object(queue, 'queue_gcode_request', lambda value: send(replay.now, value)), \
            patch.object(pin, 'set_digital', lambda when, value: writes.append(value)):
        replay.run('INVENTURE_POWER_LED ACTION=ON')
        oled._observe_external_activity()
        webhook = lookup('webhooks')._endpoints['gcode/script']
        oled.sleep_phase = 'off'
        webhook(SimpleNamespace(get_str=lambda key: 'INVENTURE_POWER_LED ACTION=OFF'))
        assert oled.sleep_phase == 'off' and writes[-1] == 0.
        replay.run('INVENTURE_OLED_WAKE')
        oled.wake_wait = False
        replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_settings PROMPT=1')
        replay.press('Power button LED')
        replay.press('On')
        assert menu.view.title == 'Power button LED' and writes[-1] == 1.
        replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=power_led PROMPT=1')
        replay.run(replay.button('Off'))
        assert writes[-3:] == [0., 1., 0.] and oled.lighting.requested == before_rgb
        replay.run('INVENTURE_POWER_LED ACTION=STATUS')
        assert replay.messages[-1].endswith('OFF (OFF)' if owner is not None else 'Off')
    print('PASS Power button LED uses the native digital queue from Fluidd and OLED without waking the panel')


def exercise_led_breathing(replay):
    led = replay.printer.lookup_object('inventure_power_led', None)
    if led is None:
        return
    requested = []
    current = 1

    def exchange(args):
        nonlocal current
        mode, = args
        requested.append(mode)
        if mode != 255:
            current = mode
        return dict(mode=current, reject=0)

    with patch.object(led.mcu, 'get_constants', return_value={'INVENTURE_POWER_LED_ABI': 1}), \
            patch.object(led.mcu, 'lookup_query_command', return_value=SimpleNamespace(send=exchange)) as wire:
        led.build_config()
    assert wire.call_args.args == ('inventure_power_led mode=%c', POWER_LED_RESPONSE)
    assert led.gpio is None
    led.ready()
    led.sync(replay.now)
    assert requested == [1]
    replay.oled._display_phase('notice')
    led.sync(replay.now)
    assert requested == [1]
    replay.run('INVENTURE_OLED_SLEEP')
    for _ in range(10):
        led.sync(replay.now)
    assert requested == [1, 2]
    replay.run('INVENTURE_POWER_LED ACTION=STATUS')
    assert replay.messages[-1].endswith('BREATHE (AUTO)')
    replay.run('INVENTURE_OLED_WAKE')
    led.sync(replay.now)
    assert requested[-2:] == [255, 1]

    replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=power_led PROMPT=1')
    replay.run(replay.button('Breathe'))
    assert requested[-1] == 2 and led.control == 'BREATHE'
    replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=power_led PROMPT=1')
    replay.run(replay.button('Off'))
    replay.run('INVENTURE_OLED_SLEEP')
    led.sync(replay.now)
    replay.run('INVENTURE_OLED_WAKE')
    led.sync(replay.now)
    assert requested[-1] == 0 and led.control == 'OFF'
    replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=power_led PROMPT=1')
    replay.run(replay.button('Automatic'))
    assert requested[-1] == 1 and led.control == 'AUTO'
    print('PASS Power LED MCU command binding, sleep and wake, manual override and shared Fluidd controls')


def exercise_menu_navigation(replay, path):
    oled, board, menu = replay.oled, replay.board, replay.menu
    nav = oled.oem_menu
    oled.oem_display_mode = 'status'
    oled._select(replay.now)
    assert oled.oem_display_mode == 'menu' and nav.items()[0].label == 'Back'
    nav.focus(2)
    oled._select(replay.now)
    assert nav.page == 'root'
    oled._select(replay.now)
    assert nav.page == 'launcher' and nav.items()[nav.selected].child == 'root'
    nav.focus(0)
    oled._select(replay.now)
    assert oled.oem_display_mode == 'status' and menu.view is None

    def pick(label):
        labels = [row[0] for row in menu.view.options]
        assert label in labels, (label, labels)
        replay.run('INVENTURE_ZORTRAX OP=CHOOSE TOKEN=%s INDEX=%d'
                   % (menu.view.token, labels.index(label)))

    def selected():
        return menu.view.options[menu.view.selected][0]

    replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_settings PROMPT=1')
    pick('OLED timers')
    pick('Wake notice (Inventure)')
    old = menu.view.menu_parent[0].token
    pick('Back')
    assert menu.view.title == 'OLED timers' and selected() == 'Wake notice (Inventure)'
    replay.reject('INVENTURE_ZORTRAX OP=CHOOSE TOKEN=%s INDEX=1' % old, 'Menu view expired')
    pick('OLED sleep time')
    oled._panel_back()
    assert menu.view.title == 'OLED timers' and selected() == 'OLED sleep time'
    pick('Back')
    assert nav.page == 'klipper_settings' and selected() == 'OLED timers'
    assert nav.window <= nav.selected < nav.window + 4
    pick('Back')
    assert nav.page == 'klipper_main' and selected() == 'Settings'
    pick('Back')
    assert nav.page == 'launcher' and selected() == 'Klipper'
    pick('Back')
    assert oled.oem_display_mode == 'status' and menu.view is None

    replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_information')
    nav.focus(1)
    oled._select(replay.now)
    assert menu.view.title == 'Klipper versions' and nav.page == 'klipper_information'
    oled._panel_back()
    assert menu.view is None and nav.items()[nav.selected].action == 'klipper_version'

    replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_main PROMPT=1')
    pick('Fans')
    fan = menu.view.options[-1][0]
    pick(fan)
    oled._panel_back()
    assert menu.view.title == 'Fan tools' and selected() == fan

    packets = len(replay.device.packets)
    replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_control PROMPT=1')
    pick('Move the platform')
    assert menu.view_status()['icon'] == 'project:move_platform'
    pick('OK / Back')
    assert selected() == 'Move the platform' and menu.view_status()['icon'] == 'project:move_platform'
    assert len(replay.device.packets) == packets

    files = path/'menu-models'
    files.mkdir()
    for i in range(9):
        (files/('Model %d.gcode' % i)).touch()
    sd = replay.printer.lookup_object('virtual_sdcard')
    with patch.object(sd, 'sdcard_dirname', str(files)):
        replay.run('INVENTURE_DISPLAY_CONTROL PAGE=models PROMPT=1')
        pick('Browse SD card')
        for _ in range(7):
            menu.panel_move(1)
        invoking = selected()
        window = menu.view_status()['window']
        pick(invoking)
        replay.press('Start printing')
        assert menu.view.title == 'Start printing?' and sd.current_file is None
        replay.press('No / Back')
        assert selected() == 'Start printing' and sd.current_file is None
        pick('Back to models')
        assert selected() == invoking and menu.view_status()['window'] == window
        pick('Back')
        assert nav.page == 'models' and selected() == 'Browse SD card'
    oled._panel_back()
    assert nav.page == 'root' and selected() == 'Models'
    oled._panel_back()
    oled._panel_back()
    assert oled.oem_display_mode == 'status' and menu.view is None
    print('PASS physical OK and Power Back, prompt cursor/window, fresh authority, file preview and platform arrows')


def exercise_operator_settings(path):
    copied = path/'settings-config'
    copytree(config.parent, copied)
    state_path = copied/'inventure_menu_settings.json'
    controls_path = state_path.with_suffix('.operator.json')
    SettingsStore(state_path).set(sorting='name', oled_level=12)
    model = copied/config.name

    def wire(replay, blocked=False, lost_reply=False):
        requests = []

        def reply(args, **kw):
            change, enabled = args
            requests.append((change, enabled))
            reject = 0
            if change:
                if blocked:
                    reject = 2
                else:
                    replay.enabled = enabled
                    if lost_reply:
                        raise ValueError('Simulated lost door policy reply')
            return policy(enabled=replay.enabled, disable_bit=1-replay.enabled, reject=reject)

        replay.door_queries.send = reply
        return requests

    replay = SpoolReplay(path/'settings-sources.json', model)
    try:
        board, menu, oled = replay.board, replay.menu, replay.oled
        door_writes = wire(replay)
        replay.run('INVENTURE_SETTINGS')
        replay.press('Door lock')
        replay.press('Door lock enable')
        replay.press('Yes / Start')
        assert replay.enabled and door_writes == [(0, 1), (1, 1)]
        assert ControlSettings(controls_path).value['door_lock'] is True
        replay.run('INVENTURE_DOOR_POLICY')
        door = json.loads(replay.messages[-1].split('V9_DOOR_POLICY ', 1)[1])
        assert door['enabled'] is True and door['saved_enabled'] is True and not door['host_restore_pending']

        replay.run('INVENTURE_LANGUAGE')
        replay.press('Polski')
        assert oled.get_status(replay.now)['language'] == 'pl'
        assert menu.view.title == 'Language'
        assert SettingsStore(state_path).value['language'] == 'pl'
        assert '// action:prompt_begin Language' in replay.messages
        oled._panel_back()
        assert oled.oem_menu.page == 'settings' and menu.view.options[menu.view.selected][0] == 'Language'
        oled._render(replay.now)
        expected = Frame()
        expected.oem_text(19, 0, 'Powrót', get_oem_assets(), right=193)
        # Exclude the cursor and sprite. The physical frame shows Polish glyphs.
        columns = slice(9, 50)
        actual = oled._render_wire
        expected = expected.wire_bytes()
        rows = [slice(row*128+columns.start, row*128+columns.stop) for row in range(12)]
        assert any(any(actual[row]) for row in rows)
        assert all(actual[row] == expected[row] for row in rows)
        assert actual == oled.preview.latest_wire

        replay.press('Ignore material endstops')
        assert 'Checks on' in dict(menu.view.options)
        replay.run(replay.button('Enable ignoring'))
        assert 'Checks off' in dict(menu.view.options)
        replay.press('Back')
        assert menu.view.title == 'Settings' and menu.view.options[menu.view.selected][0] == 'Ignore material endstops'
        stats = replay.printer.lookup_object('print_stats')
        with patch.object(stats, 'state', 'paused'):
            replay.reject('INVENTURE_IGNORE_MATERIAL_ENDSTOPS ENABLE=0', 'requires an idle printer')
        assert SettingsStore(state_path).value == dict(sorting='name', oled_level=12, language='pl')
        assert ControlSettings(controls_path).value == dict(door_lock=True, ignore_material_endstops=True)
    finally:
        replay.printer.send_event('klippy:disconnect')
        replay.loop.finalize()

    replay = SpoolReplay(path/'settings-sources.json', model)
    try:
        board, settings = replay.board, replay.board.operator_settings
        assert replay.enabled == 0 and settings.door_status()['host_restore_pending']
        assert replay.oled.oem_menu.language == 'pl' and settings.ignore_material_endstops
        with patch.object(replay.loop, 'register_callback') as register:
            settings.connect()
        restore, = register.call_args.args
        wire(replay, blocked=True)
        restore(replay.now)
        assert settings.door_status()['host_restore_pending']
        with patch.object(board, '_control_send', wraps=board._control_send) as control:
            try:
                board._control_query(1, 2)
            except ValueError as exc:
                assert 'Restore saved Door lock' in str(exc)
            else:
                raise AssertionError('SERVICE was allowed without the saved door policy')
            control.assert_not_called()
        requests = wire(replay)
        restore(replay.now)
        assert replay.enabled == 1 and requests == [(0, 1), (1, 1)]
        assert not settings.door_status()['host_restore_pending']
        wire(replay, lost_reply=True)
        replay.reject('INVENTURE_DOOR_POLICY ENABLE=0', 'Simulated lost door policy reply')
        assert replay.enabled == 0 and settings.door_status()['host_restore_pending']
        assert ControlSettings(controls_path).value['door_lock'] is True
        wire(replay)
        assert board._control_query()['mode'] == 'OFF'
        assert replay.enabled == 1 and not settings.door_status()['host_restore_pending']

        replay.run('INVENTURE_DOOR_POLICY MENU=1')
        replay.run(replay.button('Disable door lock'))
        assert replay.enabled == 0 and ControlSettings(controls_path).value['door_lock'] is False
        replay.run('INVENTURE_IGNORE_MATERIAL_ENDSTOPS MENU=1')
        replay.run(replay.button('Disable ignoring'))
        assert not ControlSettings(controls_path).value['ignore_material_endstops']
        replay.run('INVENTURE_LANGUAGE')
        replay.run(replay.button('English'))
        assert replay.oled.oem_menu.language == SettingsStore(state_path).value['language'] == 'en'
    finally:
        replay.printer.send_event('klippy:disconnect')
        replay.loop.finalize()
    print('PASS operator settings, saved and verified Door lock after restart, Polish OLED pixels and shared filament controls')


def exercise(replay, path):
    exercise_menu_navigation(replay, path)
    oled, board, menu = replay.oled, replay.board, replay.menu
    light = oled.lighting
    menu.settings = SettingsStore(path/'inventure_menu_settings.json')
    light.settings = LightingSettings(path/'inventure_lighting.json')
    oled._apply_display_settings()
    exercise_panel_roles(replay)
    calls = []
    scenes = []
    reads = []
    errors = []
    constants = {'INVENTURE_RGB_PWM_ABI': 1}
    board.commands['rgb'] = SimpleNamespace(send=lambda args: calls.append(('legacy', *args)))
    replay.run('INVENTURE_LIGHT MASK=5')
    assert calls.pop() == ('legacy', 5)
    replay.reject('INVENTURE_LED_BRIGHTNESS LEVEL=3', 'requires the R30 panel MCU')

    def query(args):
        assert args == []
        reads.append(True)
        mask, level = light.requested[:2]
        return dict(mask=mask, applied_mask=mask, level=level, applied_level=level, sleep=0, fault=0)

    def command(format, cq):
        assert cq is not None
        if format == 'inventure_rgb_error active=%c':
            return SimpleNamespace(send=lambda args, reqclock: errors.append(args[0]))
        if format == RGB_SCENE:
            return SimpleNamespace(send=lambda args, reqclock: scenes.append(tuple(args)))
        assert format == 'inventure_rgb_pwm mask=%c level=%c'
        return SimpleNamespace(send=lambda args, reqclock: calls.append(tuple(args)))

    fake_mcu = SimpleNamespace(
        alloc_command_queue=object, lookup_command=command,
        get_constants=lambda: constants,
        lookup_query_command=lambda cmd, fmt: SimpleNamespace(send=query)
        if (cmd, fmt) == ('inventure_rgb_query', RGB_STATE) else None)
    with patch.object(oled, 'mcu', fake_mcu):
        light._build_config()
    assert light.query is not None

    def tick():
        replay.refresh()
        light._tick(replay.now)

    tick()
    assert calls == [(2, 16)]
    tick()
    assert calls == [(2, 16)]

    replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_settings PROMPT=1')
    replay.press('Light')
    assert [name for name, _ in menu.view.options] == ['Back', 'Dynamic', 'White', 'Disabled']
    replay.run(replay.button('White'))
    tick()
    assert calls[-1] == (7, 16)

    replay.run('INVENTURE_LED_BRIGHTNESS')
    old = menu.view.token
    replay.run(replay.button('Decrease'))
    assert menu.view.data['value'] == 15 and menu.view.selected == 4
    replay.reject('INVENTURE_ZORTRAX OP=CHOOSE TOKEN=%s INDEX=4' % old, 'Menu view expired')
    sequence = replay.sequence
    oled._buttons(replay.now, 2, sequence + 1)
    oled._buttons(replay.now + .01, 0, sequence + 2)
    replay.sequence += 2
    assert menu.view.data['value'] == 14
    replay.press('Save')
    tick()
    assert calls[-1] == (7, 14)
    assert light.settings.value == LightingSettings(light.settings.path).value
    assert 'led_level' not in SettingsStore(menu.settings.path).value
    replay.run('INVENTURE_LED_BRIGHTNESS')
    token = menu.view.token
    assert '// action:prompt_text INVENTURE_OLED_EDITOR LEVEL 14 ' + token in replay.messages
    replay.run('INVENTURE_ZORTRAX OP=OLED_SAVE TOKEN=%s VALUE=13' % token)
    tick()
    assert calls[-1] == (7, 13) and oled.stream.awake_level == 15
    replay.run('INVENTURE_LED_BRIGHTNESS LEVEL=14')

    replay.run('INVENTURE_OLED_BRIGHTNESS LEVEL=9')
    replay.run('INVENTURE_OLED_TIMERS DIM=5 SLEEP=15')
    assert (oled.stream.awake_level, oled.dim_timeout, oled.sleep_timeout) == (8, 300., 900.)
    assert light.settings.value['led_level'] == 14
    replay.run('INVENTURE_DISPLAY_CONTROL LIGHT=DISABLED')
    tick()
    assert calls[-1] == (0, 14)
    replay.run('INVENTURE_LIGHT MASK=4')
    tick()
    assert calls[-1] == (4, 14) and light.settings.value['light_mode'] == 'MANUAL'
    replay.reject('INVENTURE_LED_BRIGHTNESS LEVEL=17', 'maximum')

    replay.run('INVENTURE_DISPLAY_CONTROL LIGHT=DYNAMIC')
    stats = replay.printer.lookup_object('print_stats')
    heater = replay.printer.lookup_object('heaters').lookup_heater('extruder')
    with patch.object(heater, 'get_temp', lambda now: (25., 210.)):
        tick()
    assert calls[-1] == (1, 14)
    for state, mask in (('printing', 7), ('paused', 5)):
        stats.state = state
        tick()
        assert calls[-1] == (mask, 14)

    stats.state = 'error'
    started = replay.now
    for elapsed, mask in ((0., 1), (.99, 1), (1., 2), (2., 4), (3., 1)):
        replay.now = started + elapsed
        tick()
        assert calls[-1] == (mask, 14)

    native = replay.printer.lookup_object('inventure_native_z')
    native.running = True
    count = len(calls)
    replay.run('INVENTURE_DISPLAY_CONTROL LED_LEVEL=8')
    tick()
    replay.run('INVENTURE_LIGHT_STATUS')
    assert len(calls) == count and not reads
    native.running = False
    stats.state = 'standby'
    tick()
    assert calls[-1] == (2, 8)
    replay.run('INVENTURE_LIGHT_STATUS')
    assert len(reads) == 1 and '"applied_level": 8' in replay.messages[-1]

    constants['INVENTURE_RGB_ERROR_CYCLE_MS'] = 1000
    with patch.object(oled, 'mcu', fake_mcu):
        light._build_config()
    replay.run('INVENTURE_DISPLAY_CONTROL LIGHT=DISABLED')
    tick()
    assert calls[-1] == (0, 8) and errors == [0]
    stats.state = 'error'
    tick()
    traffic = len(calls)
    assert errors == [0, 1]
    for _ in range(5):
        replay.now += 1.
        tick()
    assert errors == [0, 1] and len(calls) == traffic
    stats.state = 'standby'
    tick()
    assert errors == [0, 1, 0] and calls[-1] == (0, 8)
    replay.run('INVENTURE_LIGHT_STATUS')
    assert '"mcu_error_cycle": true' in replay.messages[-1]

    replay.run('INVENTURE_DISPLAY_CONTROL LIGHT=DYNAMIC')
    cassette_error = classify('CASSETTE', {'fault': 0, 'a': 0}, None, nearly_empty=False)
    assert cassette_error == 'CARTRIDGE_ERROR'
    for reason, stage, expected in (
            ('REPLACE_FILAMENT', None, 'paused'), (cassette_error, None, 'error'),
            ('CASSETTE_JAM', None, 'error'), ('REPLACE_FILAMENT', 'fault', 'error')):
        with patch.object(board, 'filament_jam', SimpleNamespace(
                active=True, state={'reason': reason, 'stage': stage})):
            tick()
            assert light.state == expected and errors[-1] == (expected == 'error')
            if expected == 'paused':
                assert calls[-1] == (5, 8)
    tick()
    assert light.state == 'ready' and errors[-1] == 0
    for report, state in (({'error': 'Failed after heating'}, 'error'),
                          ({'phase': 'cancelled', 'error': 'Stopped by operator'}, 'ready')):
        menu._info('Procedure ended', 'Details', result=report)
        tick()
        assert light.state == state and errors[-1] == (state == 'error')
    menu.view = None

    # Leveling retains its public heating phase through the selector move.
    factory = dict(phase='HOME', platform_level_run={'phase': 'heating'})
    with patch.object(board, 'load_test_context', {'factory': factory}):
        for action, state, mask in (('level_heat', 'heating', 1), ('move', 'working', 7)):
            factory['action'] = {'kind': action}
            tick()
            assert light.state == state and calls[-1] == (mask, 8)

    # The real spool G-code invokes the stage machine with MCU responses from
    # SpoolReplay. The same observer sees pending heat and filament motion.
    phases = set()
    procedure_tick = replay.tick

    def observe_spool():
        procedure_tick()
        tick()
        context = board.load_test_context
        if context is not None:
            phases.add((context['factory']['phase'], light.state))

    with patch.object(replay, 'tick', observe_spool):
        replay.run('INVENTURE_LOAD_SPOOL TOOL=T0 TEMP=210')
        replay.until('FLOW')
        replay.run('INVENTURE_STOP')
    assert {('HEAT', 'heating'), ('SPOOL_FEED', 'working')} <= phases

    # Invoke the real Klippy webhook registered for Fluidd console commands.
    oled._observe_external_activity()
    webhook = replay.printer.lookup_object('webhooks')._endpoints['gcode/script']
    oled.sleep_phase = 'off'
    idle_since = oled.last_activity = replay.now - 1000.
    webhook(SimpleNamespace(get_str=lambda key: 'INVENTURE_OLED_STATUS\nINVENTURE_LIGHT_STATUS\n'
                            'INVENTURE_POWER_LED\nINVENTURE_PANEL_BUTTONS_STATUS'))
    assert [line.split()[1] for line in replay.messages[-4:]] == [
        'V9_OLED', 'INVENTURE_LIGHT', 'Power', 'INVENTURE_PANEL_BUTTONS']
    assert oled.sleep_phase == 'off' and oled.last_activity == idle_since
    webhook(SimpleNamespace(get_str=lambda key: 'INVENTURE_OLED_WAKE'))
    assert oled.sleep_phase == 'awake' and oled.last_activity == replay.now

    with patch.object(oled.power, 'hold_time', HOLD_TIME):
        exercise_power(replay, calls, tick)

    constants['INVENTURE_RGB_SCENE_ABI'] = 1
    with patch.object(oled, 'mcu', fake_mcu):
        light._build_config()
    legacy_packets = len(calls), len(errors)
    stats.reset()
    replay.run('INVENTURE_DISPLAY_CONTROL LIGHT=DYNAMIC SLEEP_LIGHT=MANUAL')
    tick()
    assert scenes[-1] == (2, 8, STEADY)
    with patch.object(heater, 'get_temp', lambda now: (25., 210.)):
        tick()
    assert scenes[-1] == (1, 8, STEADY)
    for state, mask in (('printing', 7), ('paused', 5), ('complete', 4)):
        stats.state = state
        tick()
        assert scenes[-1] == (mask, 8, STEADY)

    thermal = replay.printer.lookup_object('inventure_print_thermal')
    chamber = replay.printer.lookup_object('inventure_chamber chamber')
    chamber.connect()
    with patch.object(thermal, 'cooldown', object()), patch.object(thermal, 'chamber', chamber), \
            patch.object(chamber.zones[0], 'get_temp', lambda now: (25., 40.)):
        tick()
    assert light.state == 'finished' and scenes[-1] == (4, 8, STEADY)

    # A previous print completion must disappear when a new service really
    # starts. The old print_stats record stays available after service ends.
    previous_count = len(scenes)
    replay.run('INVENTURE_LOAD_SPOOL TOOL=T0 TEMP=210')
    replay.until('FLOW')
    tick()
    assert scenes[previous_count:] == [(7, 8, STEADY)]
    replay.run('INVENTURE_STOP')
    replay.idle()
    replay.tick()
    tick()
    assert stats.state == 'complete' and scenes[-1] == (2, 8, STEADY), (stats.state, light.state, scenes[-3:])

    stats.state = 'error'
    menu._info('Procedure ended', 'Previous failure', result={'phase': 'failed'})
    tick()
    previous_count = len(scenes)
    assert scenes[-1] == (1, 8, ERROR_CYCLE)
    for _ in range(6):
        replay.now += 1.
        tick()
    assert len(scenes) == previous_count
    native.running = True
    tick()
    assert len(scenes) == previous_count  # The critical Z window defers RGB.
    native.running = False
    tick()
    assert stats.state == 'error' and scenes[previous_count:] == [(2, 8, STEADY)]

    stats.error_message = 'A different print error'
    tick()
    assert scenes[-1] == (1, 8, ERROR_CYCLE)
    stats.reset()
    menu.view = None
    replay.run('INVENTURE_OLED_SLEEP')
    tick()
    assert scenes[-1] == (4, 8, BREATHE)
    previous_count = len(scenes)
    for _ in range(6):
        replay.now += 1.
        tick()
    assert len(scenes) == previous_count
    replay.run('INVENTURE_OLED_WAKE')
    tick()
    assert scenes[previous_count:] == [(2, 8, STEADY)]
    oled._display_phase('off')  # The display timer can expire during a print.
    for state, mask in (('printing', 7), ('paused', 5)):
        stats.state = state
        tick()
        assert scenes[-1] == (mask, 8, STEADY)
    stats.reset()
    tick()
    assert scenes[-1] == (4, 8, BREATHE)
    replay.run('INVENTURE_OLED_WAKE')
    tick()
    assert scenes[-1] == (2, 8, STEADY)
    replay.run('INVENTURE_LIGHT_STATUS')
    assert '"mcu_rgb_scenes": true' in replay.messages[-1]
    assert (len(calls), len(errors)) == legacy_packets

    light._shutdown()
    assert light.timer.waketime == replay.loop.NEVER
    assert light.get_status()['state'] == 'error'
    print('PASS automatic RGB, new procedure clears previous result, local MCU error and sleep without UART refresh')


if __name__ == '__main__':
    with TemporaryDirectory() as temp:
        path = Path(temp)
        replay = SpoolReplay(path/'inventure_jam_sources.json')
        configure_led = all(replay.printer.lookup_object(name, None) is None for name in
                            ('output_pin inventure_power_led', 'inventure_power_led'))
        try:
            exercise(replay, path)
        finally:
            executor = replay.printer.lookup_object('aio_executor', None)
            if executor is not None:
                executor._handle_disconnect()
            replay.loop.finalize()

        replay = SpoolReplay(path/'fans_sources.json')
        try:
            exercise_part_cooling(replay)
        finally:
            replay.printer.send_event('klippy:disconnect')
            replay.loop.finalize()

        exercise_operator_settings(path)

        led_config = config
        if configure_led:
            model = path/'config'
            copytree(config.parent, model)
            led_config = model/config.name
            # PG13 here is a simulated output, never written to the printer.
            led_include = model/'inventure_power_led.cfg'
            body = led_include.read_text().replace('\n[' + PROBE + ']\npins: PG13\n', '')
            led_include.write_text(body + '\n[output_pin inventure_power_led]\npin: PG13\nvalue: 1\nshutdown_value: 0\n')
        replay = SpoolReplay(path/'led_sources.json', led_config)
        try:
            exercise_led_output(replay)
        finally:
            replay.printer.send_event('klippy:disconnect')
            replay.loop.finalize()

        replay = SpoolReplay(path/'led_breathing_sources.json')
        try:
            exercise_led_breathing(replay)
        finally:
            replay.printer.send_event('klippy:disconnect')
            replay.loop.finalize()
