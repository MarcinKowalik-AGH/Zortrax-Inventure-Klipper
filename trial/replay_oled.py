"""Verify the installed R30 menu against the SSD1322 addressing and UART budget models."""
from collections import deque
from pathlib import Path
import sys
from types import SimpleNamespace

runtime = Path(sys.argv[1])
sys.path.insert(0, str(runtime/'klippy'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tests'))
from extras.inventure_oem_menu import MENU, OEMMenu
from extras.inventure_oled import InventureOLED
from extras.inventure_oled_graphics import menu_wire
from extras.inventure_oled_uifast_transport import FastOledStream
from test_orange_pi_oled_fast import Config, Panel, Printer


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
            frames.append((item, menu_wire(nav.view())))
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


def spool_screen(labels, icon, select=0):
    return menu_wire(dict(page='spool-replay', labels=labels, icon=icon, selected=select, window=0))


def main():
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
    print('PASS OLED panel model, %d pages, %d positions, %d transitions, frame replacement and ACK fencing' %
          (pages, rows, count))


if __name__ == '__main__':
    main()
