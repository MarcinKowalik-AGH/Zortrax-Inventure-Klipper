"""Verify the installed R30 menu against the SSD1322 addressing and UART budget models."""
from collections import deque
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

runtime = Path(sys.argv[1])
sys.path.insert(0, str(runtime/'klippy'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tests'))
from extras.inventure_oem_menu import MENU, OEMMenu
from extras.inventure_oled import InventureOLED
from extras.inventure_oled_graphics import (FOOTER_START, KlipperStatus, _symbol, _unpack, activity_index,
                                            menu_wire, project_symbols, sleep_wire, status_footer)
from extras.inventure_oled_preview import encode_frame
from extras.inventure_oled_render import sleep_wire as m300_sleep_wire
from extras.inventure_oled_uifast_transport import FastOledStream, OledStream
from test_orange_pi_oled_fast import Config, Panel, Printer, decode, run_frame


def ready_stream(wire):
    stream = FastOledStream(work_budget=15000.)
    stream.start(0.)
    stream.operations = None
    stream.previous = stream.latest = stream.target = stream.last_frame_bytes = wire
    stream.display_mode = 'awake'
    stream.generation_frames = 1
    stream._initializing = False
    return stream


def transfer(before, destination, working, interrupted=None):
    if before == destination and interrupted is None:
        return 0.
    stream = ready_stream(before)
    stream.active_work = working
    stream.request(destination if interrupted is None else interrupted, urgent=True, receipt='first')
    switch_at = None if interrupted is None else .060
    panel = Panel(before)
    pending = deque()
    now = wire_at = used = 0.
    for _ in range(20000):
        if switch_at is not None and now >= switch_at:
            stream.request(destination, urgent=True, receipt='replacement')
            switch_at = None
            assert not stream.confirms('replacement', destination)
        while pending and pending[0][0] <= now:
            received, operation = pending.popleft()
            # No restart may leave a partial SSD1322 address unit behind.
            if operation[2][0] == 0 and operation[2][3] == b'\x5c':
                assert not getattr(panel, 'half', 0)
            panel.apply(operation)
            assert stream.ack(operation[1], received, stream.generation, processed_at=now)
        operation = stream.step(now)
        if operation:
            length, payload = operation[2][2:]
            cost = len(payload) + 52
            used += cost
            if working:
                assert used <= 336 + now*stream.work_budget + .001
            assert len(pending) < 4
            # Serial and SPI envelopes at the field speeds, with 1 ms
            # simulated delivery delay. This is not an optical measurement.
            wire_at = max(now, wire_at) + cost*10/750000 + length*8/3750000
            pending.append((wire_at+.001, operation))
        elif switch_at is None and stream.operations is None and stream.previous == destination:
            assert not pending and bytes(panel.ram) == destination
            if interrupted is not None:
                assert stream.superseded_frames == 1 and stream.last_frame_receipt == 'replacement'
            return now
        else:
            due = stream.next_wakeup(now)
            if pending:
                due = min(due, pending[0][0])
            if switch_at is not None:
                due = min(due, switch_at)
            now = max(now+.000001, due)
    raise AssertionError('OLED frame did not complete')


def audit_catalogue():
    nav = OEMMenu('en', root_page='launcher', operational=True)
    pages = {}
    for name in MENU:
        nav.open_page(name)
        frames = []
        for item in nav.items():
            view = nav.view()
            sprite = _symbol(view['icon'])
            assert sprite is not None, (name, item.label, view['icon'])
            frames.append((item, menu_wire(view)))
            nav.move(1)
        pages[name] = frames
    count = 0
    for frames in pages.values():
        for i, (item, frame) in enumerate(frames):
            if i:
                transfer(frames[i-1][1], frame, working=False)
                count += 1
            if item.child in pages and pages[item.child]:
                for working in (False, True):
                    transfer(frame, pages[item.child][0][1], working)
                    count += 1
    return len(pages), sum(map(len, pages.values())), count


def audit_menu_returns_and_art():
    nav = OEMMenu('en', root_page='launcher', operational=True)
    assert nav.view()['labels'] == ['Back', 'Klipper', 'Zortrax Inventure']
    assert nav.select() == 'exit_to_status'
    edges = 0

    def visit(ancestors):
        nonlocal edges
        for index, item in enumerate(nav.items()):
            if item.child is None or item.child in ancestors:
                continue
            nav.focus(index)
            parent = (nav.page, nav.selected, nav.window)
            assert nav.select() == 'submenu'
            visit(ancestors + (item.child,))
            nav.focus(0)
            assert nav.select() == 'back'
            assert (nav.page, nav.selected, nav.window) == parent
            edges += 1

    visit(('launcher',))
    for page in ('pause', 'cancel', 'question', 'model_details'):
        nav.open_page(page)
        visit((page,))
    nav.open_page('service_tests')
    assert nav.select() == 'back'
    assert nav.items()[nav.selected].child == 'service_tests'
    assert nav.window <= nav.selected < nav.window + 4
    nav.open_page('klipper_control')
    index = next(i for i, item in enumerate(nav.items()) if item.action == 'move_platform')
    nav.focus(index)
    platform = nav.view()
    assert platform['icon'] == 'project:move_platform'
    arrow = _symbol(platform['icon'])
    assert arrow['frames'][0] == _symbol('oem:0x0802F668')['frames'][0]
    symbols = project_symbols()
    animated_names = {
        'bed_mesh', 'heat_nozzle', 'heat_bed', 'cooling', 'fan_upper', 'fan_lower',
        'sd_read', 'file_convert', 'clean_nozzle', 'link_status', 'oled_brightness',
        'led_brightness', 'filament_jam', 'filament_runout', 'waiting_klipper',
        'connection_lost', 'hotend_overheat', 'bed_overheat', 'sensor_fault',
        'heating_failed', 'probe_contact_fault', 'platform_connector', 'emergency_stop',
        'firmware_update', 'project-klipper', 'project-zortrax', 'homing-xy',
        'homing-z', 'homing-all', 'menu_models', 'menu_maintenance', 'menu_material',
        'menu_settings', 'menu_information', 'menu_language', 'menu_sorting',
        'menu_doorlock', 'menu_filecheck', 'menu_spool', 'move_platform',
    }
    # These are original single-frame descriptors decoded from application r0323,
    # not project animations. Pin both the inventory and the decoded pixel hashes.
    oem_hotend = {
        'oem_remove_nozzle': ('0x0802DA74',
            '72114ff74d80518be3c0949c7c185192eaa1ccac8b7f2b47a5e5fe04288e87e0'),
        'oem_fit_nozzle': ('0x0802D8E0',
            '9cd4cb2b796f883bb9ad2542d48943861a8af9abd0cbea7c529b36d6224a2a06'),
    }
    assert len(animated_names) == 40
    assert set(symbols) == animated_names | set(oem_hotend)
    assert symbols['project-klipper']['frames'][0]['sha256'] == (
        '99f89ebbc348161e771988382b36bdc1bdf75c0ba5802a806922e4aae723720f')
    for name in animated_names:
        sprite = symbols[name]
        packed = [_unpack(f, name) for f in sprite['frames']]
        shades = {v for frame in packed for byte in frame for v in (byte >> 4, byte & 15)}
        assert len(packed) == 4 and len(set(packed)) > 1 and len(shades) >= 3, name
    hotend_frames = []
    for name, (descriptor, digest) in oem_hotend.items():
        sprite = symbols[name]
        assert sprite['descriptor'] == descriptor
        assert (sprite['width'], sprite['height'], sprite['frame_ms']) == (50, 50, 500)
        assert len(sprite['frames']) == 1 and sprite['frames'][0]['sha256'] == digest
        packed = _unpack(sprite['frames'][0], name)
        view = dict(page='hotend-maintenance', labels=('Hotend maintenance', 'Continue', 'Cancel maintenance'),
                    icon='project:'+name, selected=1, window=0, animated=True)
        assert _symbol(view['icon']) is sprite
        assert activity_index(view, 0.) == activity_index(view, .5) == activity_index(view, 10.) == 0
        wire = menu_wire(view)
        assert len(wire) == 8192
        # Read the actual 50x50 sprite back from the native 256x64 framebuffer.
        # Each decoded source nibble must reach its OEM pixel at x=203, y=13.
        pixels = [(wire[y*128+x//2] >> (4 if x % 2 == 0 else 0)) & 15
                  for y in range(13, 63) for x in range(203, 253)]
        assert pixels == [shade for byte in packed for shade in (byte >> 4, byte & 15)], name
        transfer(bytes(8192), wire, working=True)
        hotend_frames.append(wire)
    assert hotend_frames[0] != hotend_frames[1]
    transfer(hotend_frames[0], hotend_frames[1], working=True)
    assert menu_wire(platform, index=activity_index(platform, .0)) != menu_wire(
        platform, index=activity_index(platform, .5))
    print('PASS %d submenu returns, launcher Back, all 40 animated grayscale sprites, '
          '2 exact OEM hotend sprites and OEM double arrows' % edges)


def verify_controls_and_ack_clock():
    printer = Printer()
    oled = InventureOLED(Config(printer))
    oled._build_config()
    oled.connected = True
    screen = bytes(8192)
    oled.stream = stream = ready_stream(screen)
    stream.last_frame_receipt = 'visible'
    animated = b'\xff'*8192
    stream.request(animated, receipt='visible')
    oled._pump(10.)
    assert stream.sent == 4 and stream.confirms('visible', animated)
    assert not stream.confirms('different view', animated)
    token = stream.pending[0]
    now = 10.007
    printer.reactor.now = now
    oled._ack({'generation_hi':stream.generation>>32, 'generation_lo':stream.generation&0xffffffff,
               'token':token, 'result':0, '#receive_time':now-.001})
    # Simulate the callback's eventtime preceding arrival in the UART thread.
    callback = printer.reactor.callbacks.pop()
    callback(now-.006)
    assert stream.acked == 1 and stream.enabled and stream.ready
    assert not oled.last_error

    native = SimpleNamespace(running=True, sequence_running=True)
    printer.objects['inventure_native_z'] = native
    assert oled._home_pixels_paused()
    traffic = len(printer.mcu.calls)
    assert not oled._send_one(now+.001) and len(printer.mcu.calls) == traffic
    native.running = native.sequence_running = False
    assert not oled._home_pixels_paused()

    # Service-mode nozzle reference runs between heating and printing the
    # comb. Gate the ACK sender even before the MCU assigns the probe token.
    action = {'kind': 'nozzle_z_refine'}
    oled.board.load_test_context = {'factory': {'action': action}}
    for token in (None, 42):
        if token is not None:
            action['token'] = token
        assert oled._home_pixels_paused()
        assert not oled._send_one(now+.002)
        assert len(printer.mcu.calls) == traffic
    action['kind'] = 'move'
    assert not oled._home_pixels_paused()
    oled.board.load_test_context = None
    assert not oled._service_nozzle_z_pixels_paused()


def verify_startup_contrast():
    for transport in (OledStream, FastOledStream):
        for level in range(1, 17):
            stream = transport()
            stream.awake_level = level - 1
            stream.start(0.)
            commands = [(args[0], decode(args) if kind == 'burst' else args[1])
                        for kind, args, _ in stream.operations if kind in ('burst', 'write')]
            setting = commands.index((0, b'\xc1'))
            expected = round(159 * level / 16)
            assert commands[setting + 1] == (1, bytes((expected,)))
            assert setting < commands.index((0, b'\xaf'))
            assert stream.display_contrast == expected


def verify_status_screen():
    printer = Printer()
    config = Config(printer)
    oled = InventureOLED(config)
    oled.connected = True
    oled.recovery_state = 'ready'
    oled.stream = stream = ready_stream(bytes(8192))
    oled.oem_menu = OEMMenu('en', root_page='launcher', operational=True)
    group = SimpleNamespace(show=lambda *args: None)
    with patch('extras.display.display.lookup_display_templates') as lookup:
        lookup.return_value.get_display_data_groups.return_value = {KlipperStatus.layout: group}
        oled.native_status = KlipperStatus(config)
    oled.wire_state = dict(configured=1, active=1, latched=0, fault=0, reset=1,
                           generation_hi=stream.generation>>32, generation_lo=stream.generation&0xffffffff)
    lcd = oled.native_status.lcd_chip
    panel = Panel()

    def present(now, readings, expected):
        printer.board.panel_temperature = lambda i, _: (readings[i], 'sample')
        oled.state_received = printer.reactor.now = now
        oled._render(now)
        assert oled._rendered_screen == 'klipper_status'
        for row, column, index, _, _ in oled.native_status.thermal_fields:
            start = column + 11
            for page in range(2):
                digits = b''.join(lcd.font[ord(c)][page] for c in expected[index])
                assert lcd.vram[row*2+page][start:start+24] == digits
        _, _, operations = run_frame(stream, now, panel)
        assert oled.preview.get_status(now)['image_base64'] == encode_frame(bytes(panel.ram))
        return operations

    unchanged = ('149', '150', ' 46', ' 47')
    assert present(1., (149.39, 149.60, 45.52, 46.74), unchanged)
    assert not present(1.25, (149.9, 151.36, 46., 47.), unchanged)
    assert not present(1.5, (150.5, 149.60, 47., 46.), unchanged)
    assert present(1.75, (153.26, 151.36, 48.2, 45.4), ('153', '150', ' 48', ' 45'))
    assert present(2., (None, float('nan'), 48.2, 45.4), (' --', ' --', ' 48', ' 45'))
    assert present(2.25, (152.1, 151.3, 48.2, 45.4), ('152', '151', ' 48', ' 45'))
    oled.native_status.temperature_hysteresis = 0.
    assert present(2.5, (152.1, 151.3, 46.49, 45.4), ('152', '151', ' 46', ' 45'))
    assert present(2.75, (152.1, 151.3, 46.51, 45.4), ('152', '151', ' 47', ' 45'))

    # The stock Klipper status renders Ready once idle_timeout has fired.
    group.show = lambda renderer, templates, now: renderer.draw_text(3, 0, 'Ready', now)
    stats = printer.objects['print_stats'] = SimpleNamespace(state='standby')
    stats.get_status = lambda _: {'state': stats.state}
    cooled = (36.6, 36.3, 31., 41.)
    expected = (' 37', ' 36', ' 31', ' 41')
    assert present(3., cooled, expected)
    idle_frame = bytes(panel.ram)
    assert idle_frame[FOOTER_START:] == status_footer('Ready')
    stats.state = 'paused'
    assert present(3.25, cooled, expected)
    assert bytes(panel.ram) == idle_frame[:FOOTER_START] + status_footer('Paused')
    oled.oem_menu.language = 'pl'
    assert present(3.5, cooled, expected)
    assert bytes(panel.ram) == idle_frame[:FOOTER_START] + status_footer('Wstrzymano')
    stats.state = 'complete'
    assert present(3.75, cooled, expected)
    assert bytes(panel.ram) == idle_frame[:FOOTER_START] + status_footer('Gotowy')


def verify_sleep_preview(policy):
    printer = Printer()
    oled = InventureOLED(Config(printer))
    oled._build_config()
    oled.connected = True
    oled.recovery_state = 'ready'
    oled.stream = stream = ready_stream(bytes(8192))
    oled.oem_menu = OEMMenu('en', root_page='launcher', operational=True)
    oled.oem_menu.open_page('load_model')
    oled.oem_menu.move(1)  # The accepted OEM cartridge-load icon stays static.
    oled.oem_display_mode = 'menu'
    oled.configured_policy = policy
    oled._apply_display_settings()
    moon = m300_sleep_wire() if oled.minute_timers else sleep_wire()
    oled.wire_state = dict(configured=1, active=1, latched=0, fault=0, reset=1,
                           generation_hi=stream.generation>>32, generation_lo=stream.generation&0xffffffff)

    def present(now):
        oled.state_received = printer.reactor.now = now
        oled._service_display(now)
        oled._render(now)
        stream.set_display_mode('dim' if oled.sleep_phase == 'notice' else oled.sleep_phase)
        return run_frame(stream, now)

    present(1.)
    normal = oled.preview.get_status(1.)
    assert normal['online'] and normal['image_base64'] == encode_frame(menu_wire(oled.oem_menu.view()))
    dim = oled.dim_timeout if oled.minute_timers else oled.sleep_timeout
    printer.board.motion_last = {'active': True}
    if oled.minute_timers:
        present(dim - .001)
        assert oled.sleep_phase == stream.display_mode == 'awake'
    _, _, dim_ops = present(dim)
    assert oled.sleep_phase == stream.display_mode == 'dim'
    writes = [(args[0], decode(args)) for _, _, args in dim_ops]
    setting = writes.index((0, b'\xc1'))
    assert writes[setting + 1] == (1, b'\x20')
    assert oled.get_status(dim)['display_sleep']['applied_contrast'] == 32
    assert oled.preview.get_status(dim)['image_base64'] == normal['image_base64']

    printer.board.motion_last = {}
    start = oled.sleep_timeout - oled.sleep_notice if oled.minute_timers else dim + .5
    confirmed, panel, _ = present(start)
    assert oled.sleep_phase == 'notice' and bytes(panel.ram) == moon
    assert oled.preview.get_status(start) == normal
    oled._service_display(confirmed)
    assert oled.notice_at is not None
    if oled.minute_timers:
        _, _, fade = present(start + oled.sleep_notice/2)
        assert stream.fade_step < 16
        assert 1 < stream.display_contrast < 32
        assert all(decode(args) != b'\x5c' for _, _, args in fade if not args[0])
        present(oled.sleep_timeout - .010)
        assert oled.sleep_phase == 'notice' and stream.display_contrast == 1
    off = oled.sleep_timeout if oled.minute_timers else oled.notice_at + oled.sleep_notice + .001
    _, _, operations = present(off)
    assert oled.sleep_phase == stream.display_mode == 'off'
    assert oled.get_status(off)['display_sleep']['applied_contrast'] is None
    assert any(not args[0] and decode(args) == b'\xae' for _, _, args in operations)
    assert oled.preview.get_status(off) == normal

    # The sleeping panel and its ACKs keep their own frame. A passive
    # application change updates Fluidd on the normal render timer.
    oled.next_query = off + 10.
    traffic = len(printer.mcu.calls)
    oled._tick(off)
    oled.oem_menu.move(1)
    now = oled.render_at
    assert off < now <= off + stream.refresh_interval
    oled.state_received = printer.reactor.now = now
    oled._tick(now)
    updated = oled.preview.get_status(now)
    view = oled.oem_menu.view()
    current_wire = menu_wire(view, index=activity_index(view, now))
    assert updated['display'] == 'awake' and updated['online']
    assert updated['image_base64'] == encode_frame(current_wire) != normal['image_base64']
    assert updated['navigation_revision'] > normal['navigation_revision']
    assert oled.last_activity == 0. and oled.sleep_phase == stream.display_mode == 'off'
    assert len(printer.mcu.calls) == traffic and stream.previous == stream.latest == moon

    offline = oled.preview.get_status(now + 1.)
    assert offline['display'] == 'offline' and not offline['online'] and not offline['image_base64']
    now += 1.1
    oled.state_received = printer.reactor.now = now
    oled.preview.reset()
    oled._render(now)
    assert oled.preview.get_status(now)['image_base64'] == updated['image_base64']

    selections = []
    oled._select = selections.append
    receipt = printer.board._oled_input_receipt
    assert not receipt[4]
    oled._buttons(now, 4, 1, now, receipt)
    assert oled.wake_wait and oled.wake_gesture
    now, panel, writes = present(now + .01)
    now, panel, mode = run_frame(stream, now + .01, panel)
    commands = [decode(args) for _, _, args in writes + mode if not args[0]]
    assert commands.index(b'\x5c') < commands.index(b'\xaf')
    assert bytes(panel.ram) == current_wire and stream.display_mode == 'awake'
    oled._service_display(now)
    assert not oled.wake_wait
    oled._buttons(now, 0, 2, now, receipt)
    assert not selections and not oled.wake_gesture
    oled._publish_input_receipt()
    oled._buttons(now + .25, 4, 3, now + .25, printer.board._oled_input_receipt)
    assert selections == [now + .25]


def spool_screen(labels, icon, select=0):
    return menu_wire(dict(page='spool-replay', labels=labels, icon=icon, selected=select, window=0))


def main():
    audit_menu_returns_and_art()
    pages, rows, count = audit_catalogue()
    front = spool_screen(('Moving to front', 'T0 / 210 C', 'Cancel'), 'spool')
    loading = spool_screen(('Loading material', 'Guide filament to extruder', 'Watch for flow',
                            'Filament is flowing', 'Cancel'), 'spool', 3)
    cleanup = spool_screen(('Hot nozzle', 'Remove extruded material', 'Close front door and lid',
                            'Material removed', 'Cancel'), 'activity:warning', 3)
    result = spool_screen(('Back', 'T0 external spool ready'), 'information')
    assert transfer(front, cleanup, True, interrupted=loading) < .55
    assert transfer(front, front, True, interrupted=loading) < .30
    assert transfer(loading, result, True, interrupted=cleanup) < .40
    verify_controls_and_ack_clock()
    verify_startup_contrast()
    print('PASS starting contrast before display-on at all 16 levels on both transports')
    verify_status_screen()
    print('PASS OLED temperatures, translation, paused status after idle and matching Fluidd preview')
    for policy in ('inventure', 'minutes'):
        verify_sleep_preview(policy)
    print('PASS OLED sleep under both timer policies, live Fluidd preview, wake and link loss')
    print('PASS OLED panel model, %d pages, %d positions, %d transitions, frame replacement and ACK fencing' %
          (pages, rows, count))


if __name__ == '__main__':
    main()
