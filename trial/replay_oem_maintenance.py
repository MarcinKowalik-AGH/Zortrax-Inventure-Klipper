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
    choose(replay, 'Heat the extruder')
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
    print('PASS R30 OEM Fan Test is explicitly unavailable without sending actuator commands; manual F0–F5 and selected-nozzle heating remain under Klipper')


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


if __name__ == '__main__':
    heat_success()
    heat_sample_during_query()
    heat_low_override()
    heat_failures()
    fan_boundary()
    legacy_fan_results()
