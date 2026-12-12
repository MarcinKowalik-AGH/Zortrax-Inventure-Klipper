"""Installed OEM heating/fan routes with simulated temperature and wire replies."""
from contextlib import contextmanager
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from replay_spool import SpoolReplay
from extras.inventure_fluidd import bind_operator_heaters, require_idle
from extras.inventure_oem_maintenance import HEAT_TIMEOUT


@contextmanager
def fixture():
    with TemporaryDirectory(prefix='inventure-oem-maintenance-') as name:
        replay = SpoolReplay(Path(name)/'sources.json')
        try:
            replay.printer.lookup_object('inventure_tools').connect()
            yield replay
        finally:
            executor = replay.printer.lookup_object('aio_executor', None)
            if executor is not None:
                executor._handle_disconnect()
            replay.loop.finalize()


def choose(replay, caption):
    view = replay.menu.view
    index = [label for label, _ in view.options].index(caption)
    command = 'INVENTURE_MENU_CHOOSE TOKEN=%s INDEX=%d' % (view.token, index)
    replay.run(command)
    return command


def reject(call, text):
    try:
        call()
    except Exception as exc:
        assert text in str(exc), (text, str(exc))
    else:
        raise AssertionError('Expected refusal: '+text)


def targets(replay):
    return tuple(replay.printer.lookup_object(name).get_heater().target_temp
                 for name in ('extruder', 'extruder1'))


def start_heat(replay):
    replay.run('INVENTURE_MAINTENANCE')
    replay.run(replay.button('Heat the extruder'))
    assert replay.menu.view.title == 'Please wait'
    assert [row[0] for row in replay.menu.view.options] == [
        'Cancel', 'Heating both nozzles.', 'Please wait.']
    assert any('// action:prompt_begin Please wait' in line for line in replay.messages)
    assert replay.menu.active['backend'] == 'oem_maintenance'
    assert replay.device.packets == [('control', 1, 1)]  # Arm native; no SERVICE heat or motion.
    return replay.board.oem_maintenance


def heat_success():
    with fixture() as replay:
        heaters = tuple(replay.printer.lookup_object(name).get_heater()
                        for name in ('extruder', 'extruder1'))
        heaters[0].set_temp(212.)
        heaters[0].inventure_operator_target = 212.
        heaters[1].set_temp(160.)
        replay.board.material_service.profiles['T1']['load_temp'] = 222.
        owner = start_heat(replay)
        assert targets(replay) == (212., 222.)
        old = replay.menu.view.token
        owner.tick()
        assert replay.menu.view.token == old and owner.run['phase'] == 'heating'
        reject(lambda: require_idle(replay.board), 'Finish or cancel')
        reject(lambda: heaters[0].set_temp(220.), 'Finish or cancel')
        replay.board.temperatures[:2] = [212., 25.]
        with patch.object(heaters[0], 'check_busy', return_value=False), \
                patch.object(heaters[1], 'check_busy', return_value=False):
            owner.tick()
            assert owner.run['phase'] == 'heating', 'T1 must heat as well as T0'
            replay.board.temperatures[1] = 222.
            with patch.object(heaters[1], 'check_busy', return_value=True):
                owner.tick()
                assert owner.run['phase'] == 'heating', 'Native PID settling is required'
            owner.tick()
        assert owner.run['phase'] == 'done' and targets(replay) == (212., 222.)
        assert ('WARNING: Hot extruder.', None) in replay.menu.view.options
        assert ('Extruder heating is done.', None) in replay.menu.view.options
        token = replay.menu.view.token
        owner.tick()
        assert replay.menu.view.token == token
        acknowledgment = choose(replay, 'OK')
        assert owner.run is None and replay.menu.active is None
        assert targets(replay) == (212., 160.)
        assert heaters[0].inventure_operator_target == 212.
        assert replay.oled.oem_menu.page == 'maintenance'
        reject(lambda: replay.run(acknowledgment), 'Menu view expired')
        assert targets(replay) == (212., 160.) and replay.device.packets == [('control', 1, 1)]
    print('PASS OEM Heat starts both native heaters, waits for both, keeps one prompt and restores targets only after acknowledgment')


def heat_screen_graphics():
    from extras.inventure_oled_graphics import menu_wire
    with fixture() as replay:
        replay.board.temperatures[:2] = [25., 30.]
        owner = start_heat(replay)
        t0, t1 = owner.run['targets']
        token = replay.menu.view.token
        def screen():
            view = replay.menu.view_status()
            return view['oem_heat_screen'], menu_wire(view), view
        initial, cold_wire, view = screen()
        assert initial == {'done': False, 'percent': 0, 'lines': [
            'T0  25 / %.0f C' % t0, 'T1  30 / %.0f C' % t1]}
        assert view['icon'] == 'project:heat_nozzle' and menu_wire(view,index=1) != cold_wire
        replay.menu.panel_move(1)
        assert replay.menu.view.selected == 0
        replay.board.temperatures[:2] = [t0, (30.+t1)/2]
        owner.tick()
        halfway, wire, view = screen()
        assert halfway['percent'] == 50 and replay.menu.view.token == token
        assert wire != cold_wire and view['labels'][-1].endswith('50%')
        # SSD1322 4bpp wire. Compare filled and empty interiors at y=50.
        assert wire[50*128+20] == 255 and wire[50*128+80] == 0
        replay.board.temperatures[1] = t1
        with patch.object(owner.heaters[0], 'check_busy',return_value=False), \
                patch.object(owner.heaters[1], 'check_busy',return_value=True):
            owner.tick()
            assert screen()[0]['percent'] == 99 and replay.menu.view.token == token
        with patch.object(owner.heaters[0], 'check_busy',return_value=False), \
                patch.object(owner.heaters[1], 'check_busy',return_value=False):
            owner.tick()
        done, warning, view = screen()
        assert done == {'done': True} and view['icon'] == 'activity:warning'
        assert warning != wire and menu_wire(view,language='pl') != warning
        assert replay.menu.view.token != token and view['labels'][0] == 'OK'
        replay.press('OK')
        assert owner.run is None and replay.oled.oem_menu.page == 'maintenance'
        replay.press('Heat the extruder')
        assert owner.run['phase'] == 'heating'
        replay.press('Cancel')
        assert owner.run is None and targets(replay) == (0.,0.)
        assert replay.oled.oem_menu.page == 'maintenance'
    print('PASS dual nozzle progress tracks the slower nozzle, animation, exact Fluidd start, OLED OK/Cancel and distinct hot warning; native settling gates completion')


def heat_sample_during_query():
    with fixture() as replay:
        board = replay.board
        del board.panel_temperature  # Use the installed sensor freshness check.
        board.raw_adc[:2] = [155, 155]
        board.adc_received[:2] = [replay.now, replay.now]
        owner = start_heat(replay)
        query = board._control_query

        def query_with_sample():
            state = query()
            replay.now += .002
            board.adc_received[0] = replay.now
            return state

        with patch.object(board, '_control_query', side_effect=query_with_sample):
            expected = targets(replay)
            owner.tick()
            assert owner.run and owner.run['phase'] == 'heating' and targets(replay) == expected
            # A fresh T0 sample must never hide an expired T1 sample.
            replay.now += 1.
            owner.tick()
            assert owner.run is None and targets(replay) == (0., 0.)
            assert not any(packet[0] in ('motion', 'output') for packet in replay.device.packets)
    print('PASS dual heat accepts ADC received during its MCU query and still stops for a stale channel')


def heat_failures():
    for reason in ('cancel', 'off', 'timeout', 'stale', 'fault', 'target_changed', 'disconnect'):
        with fixture() as replay:
            owner = start_heat(replay)
            heaters = owner.heaters
            if reason == 'cancel':
                choose(replay, 'Cancel')
            elif reason == 'off':
                heaters[0].set_temp(0.)
            elif reason == 'timeout':
                replay.now += HEAT_TIMEOUT + 1.
                replay.refresh()
                owner.tick()
            elif reason == 'stale':
                replay.board.panel_temperature = lambda *_: (None, 'stale')
                owner.tick()
            elif reason == 'fault':
                replay.board.control_reply.update(mode=0, armed=0, fault=1)
                owner.tick()
            elif reason == 'target_changed':
                # Another owner bypassing the public setter must still be detected.
                heaters[1].target_temp = 195.
                owner.tick()
            elif reason == 'disconnect':
                replay.board.connected = False
                owner.interrupt()
            assert owner.run is None and replay.menu.active is None, reason
            assert targets(replay) == (0., 0.), (reason, targets(replay))
            assert not any(packet[0] in ('motion', 'output') for packet in replay.device.packets), reason
    for state in ('printing', 'paused'):
        with fixture() as replay:
            stats = replay.printer.lookup_object('print_stats')
            with patch.object(stats, 'get_status', return_value={'state': state}):
                reject(lambda: replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=heat'), 'idle printer')
            assert targets(replay) == (0., 0.) and replay.device.packets == []
    with fixture() as replay:
        replay.board.material_service.profiles['T1']['load_temp'] = 400.
        reject(lambda: replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=heat'), 'configured service range')
        assert targets(replay) == (0., 0.) and replay.board.control_reply['mode'] == 0
    with fixture() as replay:
        heater = replay.printer.lookup_object('extruder1').get_heater()
        original = heater.set_temp
        def refuse_positive(value):
            if value:
                raise ValueError('Injected second-heater refusal')
            return original(value)
        with patch.object(heater, 'set_temp', side_effect=refuse_positive):
            reject(lambda: replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=heat'), 'second-heater refusal')
        assert targets(replay) == (0., 0.) and replay.menu.active is None
    print('PASS both nozzles turn off on cancel, timeout, lost temperature/control, external OFF and partial start failure; jobs and invalid targets refuse before heating')


def heat_low_override():
    with fixture() as replay:
        bind_operator_heaters(replay.board)
        replay.board.material_service.profiles['T0']['load_temp'] = 245.
        replay.board.material_service.profiles['T1']['load_temp'] = 240.
        for name in ('extruder', 'extruder1'):
            replay.run('SET_HEATER_TEMPERATURE HEATER=%s TARGET=100' % name)
        owner = start_heat(replay)
        assert targets(replay) == owner.run['targets'] == (100., 100.)
        assert all(heater.min_extrude_temp > 100. for heater in owner.heaters)
        assert all(not heater.can_extrude for heater in owner.heaters)
        replay.board.temperatures[:2] = [100., 100.]
        with patch.object(owner.heaters[0], 'check_busy', return_value=False), \
                patch.object(owner.heaters[1], 'check_busy', return_value=False):
            owner.tick()
        assert owner.run['phase'] == 'done'
        choose(replay, 'OK')
        assert targets(replay) == (100., 100.)
        assert all(heater.inventure_operator_target == 100. for heater in owner.heaters)
        assert replay.device.packets == [('control', 1, 1)]
    print('PASS real Fluidd temperature commands at 100 C override both material profiles without requiring extrusion temperature or issuing movement')


def fan_boundary():
    with fixture() as replay:
        packets = []
        def forbidden(args):
            packets.append(args)
            raise AssertionError('Unavailable OEM fan test must not send a command')
        replay.board.commands['fan_manual'] = SimpleNamespace(send=forbidden)
        replay.run('INVENTURE_FAN_TEST_START')
        assert replay.menu.view.data['oem_fan_unavailable']
        assert not replay.menu.capability('fan_test')['available']
        assert targets(replay) == (0., 0.) and packets == [] and replay.device.packets == []
        choose(replay, 'Back')
        assert replay.oled.oem_menu.page == 'maintenance'
        # A legacy diagnostic command alone does not override the active native profile.
        replay.board.commands.update(fan_diag=SimpleNamespace(send=forbidden), fan_diag_row=[])
        replay.run('INVENTURE_FAN_TEST_START')
        assert replay.menu.view.data['oem_fan_unavailable'] and not packets
        choose(replay, 'Back')
        replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_main PROMPT=1')
        choose(replay, 'Fans')
        assert replay.menu.view.title == 'Fan tools'
        assert len([label for label, _ in replay.menu.view.options if label.startswith('F')]) == 6
        assert packets == []
        replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=klipper_heat PROMPT=1')
        assert [row[0] for row in replay.menu.view.options] == [
            'Back', 'Model nozzle T0', 'Support nozzle T1']
        assert targets(replay) == (0., 0.) and not packets
    print('PASS OEM Fan Test with missing telemetry is explicitly unavailable without sending actuator commands; manual F0–F5 and selected-nozzle heating remain under Klipper')


def legacy_fan_results():
    with fixture() as replay:
        board = replay.board
        board.allow_actuators = False
        state = dict(run=9, phase=1, reject=0, full=0, low=0, unverified=0)
        packets, rows = [], []
        def query(args):
            packets.append(tuple(args))
            if args[0] == 2:
                state['phase'] = 5
            return dict(state)
        def row(args):
            run, oid = args
            rows.append((run, oid))
            # Full speed exceeds the original lower thresholds; minimum speed
            # is measured separately. Channel3 deliberately stalls at minimum.
            full = (720, 680, 360, 360)
            value = full[oid] if oid < 4 else (45 if oid != 7 else 0)
            return dict(run=run, oid=oid, data=struct.pack('<20H', *([value]*20)))
        board.commands.update(fan_diag=SimpleNamespace(send=query),
                              fan_diag_row=[SimpleNamespace(send=row) for _ in range(8)])
        replay.run('INVENTURE_FAN_TEST_START')
        owner = board.oem_maintenance
        assert owner.run['kind'] == 'fan' and packets == [(1,)]
        assert ('Fan test running.', None) in replay.menu.view.options
        state.update(phase=4, full=20, low=20)
        owner.tick()
        assert rows == [(9, oid) for channel in range(4) for oid in (channel, channel+4)]
        assert [label for label, _ in replay.menu.view.options if label in ('Functional', 'Faulty')] == [
            'Functional', 'Functional', 'Functional', 'Faulty']
        choose(replay, 'OK')
        assert owner.run is None and replay.oled.oem_menu.page == 'maintenance'
        assert not replay.device.packets and targets(replay) == (0., 0.)
    print('PASS compatible automatic ABI uses all20 samples at both speeds for exactly four original fan results')



def r30_fan_limits():
    from extras.inventure_oem_fan import full_speed_result, low_speed_rotation
    floors = (118,90,44,43)
    ceilings = (260,205,105,105)
    for channel, floor in enumerate(floors):
        for value, expected in ((floor, True), (floor-1, False), (0, False),
                                (ceilings[channel], True), (ceilings[channel]+1, False)):
            assert full_speed_result([value]*20, channel)['pass'] == expected
    # Sparse rotation only needs one edge per quarter, including across uint32 wrap.
    assert low_speed_rotation([(0xfffffffe + n//4) & 0xffffffff for n in range(20)]) == (4, 4)
    assert low_speed_rotation([100]*20) == (0, 0)
    assert low_speed_rotation([0]+[1]*19) == (1, 1)
    assert low_speed_rotation([min(n,12) for n in range(20)]) == (12, 3)
    reject(lambda: low_speed_rotation([100]*10+[0]*10), 'moved backwards')
    reject(lambda: low_speed_rotation([1]*19), 'Incomplete')
    print('PASS R30 full-speed limits and low-speed raw counter wrap, sparse rotation, stall, isolated pulse, late stop and reset')


def r30_fan_results():
    with fixture() as replay:
        board = replay.board
        manual = dict(run=0, channel=255, phase=0, reject=0, reason=0, required=0, applied=0,
                      on_edges=65535, off_edges=65535, pcb_adc=100, pcb_temp=25, passed=0, failed=0)
        board.commands.update(fans_batch=object(), fan_manual=SimpleNamespace(send=lambda _: manual))
        board.mcu.estimated_print_time = lambda t: t
        board.mcu.print_time_to_clock = lambda t: round(120000000*t)
        def expand(clock):
            current = board.mcu.print_time_to_clock(replay.now)
            return current + ((clock-current+0x80000000) & 0xffffffff) - 0x80000000
        board.mcu.clock32_to_clock64 = expand
        replay.run('INVENTURE_MAINTENANCE')
        replay.run(replay.button('Fan test'))
        owner = board.oem_maintenance
        assert owner.run and owner.run['phase']=='testing', replay.menu.view.status()
        session = owner.run['session']
        assert [replay.device.output(i)['duty'] for i in range(4)] == [256]*4
        replay.reject('INVENTURE_OUTPUT CHANNEL=F2 POWER=20 ACTION=SET', 'Automatic fan test')
        assert not session.interrupted
        seq = 0xffffffec
        # Raw edges at the four calibrated full-speed floors. F3 stalls at low duty.
        for phase, duty, counts in [('full',255,(472,360,176,172)), ('low',96,(0,4,125,23))]:
            assert session.phase == phase
            assert [replay.device.output(i)['duty'] for i in range(4)] == [256 if duty==255 else 96]*4
            replay.now += 2.
            for index in range(20):
                seq = (seq+1) & 0xffffffff
                replay.now += 1.
                clock = board.mcu.print_time_to_clock(replay.now)&0xffffffff
                if phase == 'low':
                    # Ungated counters continue on F0 despite zero PWM-gated edges.
                    # F3 has a static counter, even if its gated report claims motion.
                    board._deliver_status(dict(p0=(0xffffff00+200*index)&0xffffffff,
                                               p1=170*index, p2=120*index, p3=900), replay.now)
                for channel in (2,3,0,1):
                    edges = counts[channel]
                    row = dict(clock=clock, window_clock=clock, sequence=seq, channel=channel,
                               duty=duty, window_duty=duty, edges=edges, normalized=edges*255//duty//4,
                               bad=0, peak=0, fault_mask=0, mixed=0, required_mask=0)
                    board._deliver_fan(row, replay.now)
                    session.sample(channel,row)  # repeat of a valid UART report
                owner.tick()
            if phase == 'full':
                assert session.phase == 'off' and not any(replay.device.output(i)['duty'] for i in range(4))
                replay.now += 2.
                owner.tick()
        from extras.inventure_oled_graphics import menu_wire
        from extras.inventure_oled_render import Frame
        rendered = replay.menu.view_status()
        table = rendered['oem_fan_screen']['table']
        assert rendered['oem_fan_screen']['percent'] == 100
        assert [pair[1] for pair in table] == ['Functional']*3 + ['Faulty']
        expected = Frame()
        expected.oem_text(0, 0, 'Fan test')
        for index, (name, verdict) in enumerate(table, 1):
            expected.oem_text(0, index*12, name, right=110)
            expected.oem_text(110, index*12, verdict, right=255)
        assert menu_wire(rendered) == expected.wire_bytes()
        assert len(session.full)==len(session.low)==20 and session.phase == 'closed'
        measurements = owner.run['measurements']
        assert [v['functional'] for v in measurements] == [True,True,True,False]
        assert [v['low_raw_edges'] for v in measurements] == [3800,3230,2280,0]
        assert [v['low_active_quarters'] for v in measurements] == [4,4,4,0]
        assert measurements[0]['low'] == 0 and measurements[3]['low'] > 0
        assert not any(replay.device.output(i)['duty'] for i in range(4))
        replay.press('OK')
        assert owner.run is None and replay.oled.oem_menu.page == 'maintenance'
        replay.press('Fan test')
        assert owner.run and owner.run['phase']=='testing'
        replay.run(replay.button('Cancel'))
        assert owner.run is None and not any(replay.device.output(i)['duty'] for i in range(4))
        for issue in ('absent', 'stale', 'repeat'):
            replay.run('INVENTURE_FAN_TEST_START')
            test = owner.run['session']
            now = replay.now
            board._deliver_status(dict(p0=1,p1=1,p2=1,p3=1), now)
            if issue == 'absent':
                del board.status['p2']
            elif issue == 'stale':
                board.status_received = now-1
            else:
                test._record_low_counters()
            test._record_low_counters()
            owner.tick()
            assert owner.run is None and 'Missing fresh raw' in replay.menu.last['reason']
            assert not any(replay.device.output(i)['duty'] for i in range(4))
        replay.run('INVENTURE_FAN_TEST_START')
        replay.run('INVENTURE_STOP')
        owner.tick()
        assert owner.run is None and not any(replay.device.output(i)['duty'] for i in range(4))
        replay.run('INVENTURE_FAN_TEST_START')
        board.temperatures[0]=50.
        owner.tick()
        assert owner.run is None and not any(replay.device.output(i)['duty'] for i in range(4))
        board.temperatures[0]=50.
        replay.reject('INVENTURE_FAN_TEST_START','cool to 40')
        assert owner.run is None and not any(replay.device.output(i)['duty'] for i in range(4))
        board.temperatures[0] = 25.
        actual_output = board._output_query
        def lose_second_reply(channel, action=0, *args, **kwargs):
            result = actual_output(channel, action, *args, **kwargs)
            if action == 1 and channel == 1:
                raise ValueError('Lost second PWM acknowledgment')
            return result
        with patch.object(board, '_output_query', side_effect=lose_second_reply):
            replay.reject('INVENTURE_FAN_TEST_START', 'Lost second PWM acknowledgment')
        assert not any(replay.device.output(i)['duty'] for i in range(4))
        assert owner.run is None and board.oem_fan_session is None
        replay.run('INVENTURE_FAN_TEST_START')
        replay.now += 28.
        owner.tick()
        assert owner.run is None and not any(replay.device.output(i)['duty'] for i in range(4))
        assert 'twenty complete fan windows' in replay.menu.last['reason']
    print('PASS R30 Fluidd/OLED OEM Fan Test measures four synchronized tach channels at 255 and 96, catches a stalled fan, releases outputs on cancel, and refuses hot hardware')


if __name__ == '__main__':
    heat_success()
    heat_screen_graphics()
    heat_sample_during_query()
    heat_low_override()
    heat_failures()
    fan_boundary()
    legacy_fan_results()
    r30_fan_limits()
    r30_fan_results()
