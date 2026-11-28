"""Exercise the installed Klippy menu and the R30 lighting command boundary."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from replay_spool import SpoolReplay
from extras.inventure_lighting import LightingSettings, RGB_STATE
from extras.inventure_menu_core import SettingsStore


def exercise(replay, path):
    oled, board, menu = replay.oled, replay.board, replay.menu
    light = oled.lighting
    menu.settings = SettingsStore(path/'inventure_menu_settings.json')
    light.settings = LightingSettings(path/'inventure_lighting.json')
    oled._apply_display_settings()
    calls = []
    reads = []
    board.commands['rgb'] = SimpleNamespace(send=lambda args: calls.append(('legacy', *args)))
    replay.run('INVENTURE_LIGHT MASK=5')
    assert calls.pop() == ('legacy', 5)
    replay.reject('INVENTURE_LED_BRIGHTNESS LEVEL=3', 'requires the R30 panel MCU')

    def query(args):
        assert args == []
        reads.append(True)
        mask, level = light.requested
        return dict(mask=mask, applied_mask=mask, level=level, applied_level=level, sleep=0, fault=0)

    def command(format, cq):
        assert format == 'inventure_rgb_pwm mask=%c level=%c' and cq is not None
        return SimpleNamespace(send=lambda args, reqclock: calls.append(tuple(args)))

    fake_mcu = SimpleNamespace(
        alloc_command_queue=object, lookup_command=command,
        get_constants=lambda: {'INVENTURE_RGB_PWM_ABI': 1},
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

    replay.run('INVENTURE_SETTINGS')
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
    for state, mask in (('printing', 7), ('paused', 5), ('error', 1)):
        stats.state = state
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
    light._stop()
    assert light.timer.waketime == replay.loop.NEVER
    print('PASS M300 panel controls through Fluidd and OLED, legacy MCU, state colors and quiet native Z')


if __name__ == '__main__':
    with TemporaryDirectory() as temp:
        path = Path(temp)
        replay = SpoolReplay(path/'inventure_jam_sources.json')
        try:
            exercise(replay, path)
        finally:
            executor = replay.printer.lookup_object('aio_executor', None)
            if executor is not None:
                executor._handle_disconnect()
            replay.loop.finalize()
