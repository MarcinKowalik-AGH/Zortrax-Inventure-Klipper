# SPDX-License-Identifier: GPL-3.0-or-later
"""Original Heat the extruder and Fan Test, using qualified existing owners.

r0323 callbacks: Heat 0x080163C4, Fan Test 0x08015E28. No motion is issued
here. The old single-nozzle heater and six-channel manual fan dialogs remain
separate Klipper tools. R30 uses four leased SERVICE PWM outputs and synchronized tach reports.
"""
from contextlib import contextmanager
import logging
import math
import struct
from uuid import uuid4

from . import inventure_oem_fan
from .inventure_fans_core import fan_test_result, normalized_tach
from .inventure_fluidd import native_control_state, require_idle, select_native_control
from .inventure_menu_core import MenuError
from .inventure_menu_service import Command
from .inventure_spool_load import main_temperature
from .inventure_tools_core import LOGICAL_EXTRUDERS


HEAT_TIMEOUT = 900.
FAN_TIMEOUT = 90.
BACK = ('operator_page', {'page': 'maintenance'})
FAN_NAMES = ('Extruder Front', 'Extruder Bottom', 'Chamber Left', 'Chamber Right')


def fan_available(board):
    # Do not bypass the existing diagnostic-profile interlock or substitute a
    # manual ON/OFF test for the original simultaneous full/minimum sequence.
    if inventure_oem_fan.available(board):
        return True
    rows = board.commands.get('fan_diag_row', ())
    return (board.connected and not board.allow_actuators
            and callable(getattr(board.commands.get('fan_diag'), 'send', None))
            and len(rows) == 8 and all(callable(getattr(row, 'send', None)) for row in rows))


def owner(menu):
    result = getattr(menu.board, 'oem_maintenance', None)
    if result is None:
        result = menu.board.oem_maintenance = OemMaintenance(menu)
    return result


class OemMaintenance:
    def __init__(self, menu):
        self.menu, self.board = menu, menu.board
        self.printer, self.reactor = menu.printer, menu.reactor
        self.run = None
        self.internal = 0
        self.heaters = ()
        self.printer.register_event_handler('inventure:fan_report', self._fan_report)
        for event in ('klippy:shutdown', 'klippy:disconnect', 'gcode:request_restart',
                      'inventure:native_motion_lost'):
            self.printer.register_event_handler(event, self.interrupt)

    def _fan_report(self, channel, sample, received):
        session = getattr(self.board, 'oem_fan_session', None)
        if session is not None:
            session.sample(channel, sample)

    @contextmanager
    def owned(self):
        self.internal += 1
        try:
            yield
        finally:
            self.internal -= 1

    def _bind_heaters(self):
        if self.heaters:
            return
        heaters = tuple(self.printer.lookup_object(name).get_heater()
                        for name in LOGICAL_EXTRUDERS)
        if any(getattr(heater.mcu_pwm, 'board', None) is not self.board
               or heater.mcu_pwm.name != 'HEATER_T%d' % tool
               for tool, heater in enumerate(heaters)):
            raise MenuError('The two native nozzle heaters are unavailable')
        self.heaters = heaters
        for heater in heaters:
            original = heater.set_temp

            def guarded(target, original=original):
                if self.run is not None and not self.internal:
                    if target:
                        raise MenuError('Finish or cancel the current maintenance procedure first')
                    self.finish('cancelled', 'Heating stopped')
                return original(target)

            heater.set_temp = guarded

    def _idle(self):
        with self.owned():
            require_idle(self.board)
        tools = self.menu._obj('inventure_tools')
        if tools is not None and tools.print_start.pending:
            raise MenuError('Wait for print preparation to finish')
        home = self.menu._obj('inventure_native_z')
        if home is not None and (home.running or getattr(home, 'sequence_running', False)):
            raise MenuError('Wait for homing to finish')
        mesh = self.menu._obj('inventure_pad_mesh')
        if mesh is not None and mesh.measuring:
            raise MenuError('Wait for platform measurement to finish')
        offsets = self.menu._status('inventure_nozzle_offsets')
        if offsets.get('calibration', {}).get('busy'):
            raise MenuError('Wait for nozzle calibration to finish')
        if self.menu.fan_session is not None:
            raise MenuError('Finish the manual fan test first')
        if (self.menu.active is not None
                and self.menu.active.get('object') is not self):
            raise MenuError('Finish the current printer procedure first')

    def _target(self, tool):
        # Preserve the explicit main-temperature override accepted by the user.
        target = main_temperature(self.board, tool)
        if target is None:
            profile = getattr(self.board, 'material_service', None)
            target = profile.profiles.get('T%d' % tool, {}).get('load_temp') if profile else None
        if target is None:
            hotend = getattr(self.board, 'hotend_maintenance', None)
            target = hotend.default_target(tool) if hotend is not None else 230.
        target = float(target)
        heater = self.heaters[tool]
        # This procedure only heats stationary nozzles. The minimum extrusion
        # temperature belongs to filament movement, not an operator's 100 C
        # heat target. Keep the native heater and configured upper limits.
        if (not math.isfinite(target) or target <= 0. or not heater.min_temp <= target
                <= min(heater.max_temp, self.board.nozzle_service_target_max)):
            raise MenuError('Nozzle temperature is outside the configured service range')
        return target

    def _attach(self, run):
        self.run = run
        self.menu.active = dict(backend='oem_maintenance', object=self,
                                action='heat' if run['kind'] == 'heat' else 'fan_test',
                                run_id=run['id'])
        self.menu.operator_page_open = False
        self.menu.menu_dialog_requested = True

    def heat(self):
        if self.run is not None:
            return self.view()
        self._idle()
        if not self.board.connected or not self.board.allow_actuators:
            raise MenuError('Native nozzle heating is unavailable')
        self._bind_heaters()
        targets = tuple(self._target(tool) for tool in range(2))
        now = self.reactor.monotonic()
        initial = self._temperatures()
        run = dict(id=uuid4().hex, kind='heat', phase='heating', targets=targets,
                   initial=initial, temperatures=initial,
                   saved=tuple(heater.target_temp for heater in self.heaters),
                   operator=tuple(getattr(heater, 'inventure_operator_target', None)
                                  for heater in self.heaters), deadline=now+HEAT_TIMEOUT)
        # This is the existing Fluidd heater handoff. No homing, selector or
        # extrusion command is needed to heat both stationary nozzles.
        select_native_control(self.board, native_control_state(self.board))
        self._attach(run)
        try:
            with self.owned():
                for heater, target in zip(self.heaters, targets):
                    heater.set_temp(target)
        except Exception:
            self.finish('failed', 'Could not start nozzle heating')
            raise
        return self.view()

    def fan(self):
        if self.run is not None:
            return self.view()
        if not fan_available(self.board):
            self.menu.menu_dialog_requested = True
            return self.menu._set_view('info', 'Fan test', [
                ('Automatic fan test is', None), ('unavailable on this printer', None),
                ('with the installed firmware.', None), ('Back', BACK)],
                data={'oem_fan_unavailable': True})
        self._idle()
        command = Command(self.menu, ACK='COLD')
        if inventure_oem_fan.available(self.board):
            session = inventure_oem_fan.R30FanTest(self.board)
            try:
                session.start(command)
            except Exception:
                session.close(restore=False)
                raise
            self._attach(dict(id=uuid4().hex, kind='fan', phase='testing', session=session,
                              deadline=self.reactor.monotonic()+FAN_TIMEOUT))
            return self.view()
        self.board._require_cold_idle_fan_test(command)
        try:
            state = self.board._fan_diag_state(command, 1)
        except Exception:
            # START may have reached the MCU even when its reply was lost.
            try:
                self.board._fan_diag_state(command, 2)
            except Exception:
                logging.exception('OEM Fan Test stop could not be confirmed')
            raise
        self._attach(dict(id=uuid4().hex, kind='fan', phase='testing', mcu_run=state['run'],
                          deadline=self.reactor.monotonic()+FAN_TIMEOUT))
        return self.view()

    def _temperatures(self):
        # The control query may yield to a newer ADC sample before returning.
        now = self.reactor.monotonic()
        values = []
        for tool, heater in enumerate(self.heaters):
            value, status = self.board.panel_temperature(tool, now)
            if (status != 'valid' or value is None or not math.isfinite(value)
                    or not heater.min_temp <= value < heater.max_temp):
                raise MenuError('Nozzle temperature is unavailable or outside its safe range')
            values.append(value)
        return values

    def _guard(self, run, now):
        if self.run is not run or not self.board.connected or self.printer.is_shutdown():
            raise MenuError('Printer connection was interrupted')
        if now >= run['deadline'] and not (run.get('session') and run['phase'] == 'done'):
            raise MenuError('Maintenance timed out')
        self._idle()
        if run['kind'] == 'heat':
            state = self.board._control_query()
            if (state['mode'] != 'NATIVE' or not state['armed'] or state['fault']
                    or state['latched'] or state.get('reject')):
                raise MenuError('Nozzle heating lost native control')
            if any(heater.target_temp != target for heater, target in zip(self.heaters, run['targets'])):
                raise MenuError('Nozzle heating targets changed')
            return self._temperatures()

    def _fan_results(self, state):
        if state['full'] != 20 or state['low'] != 20:
            raise MenuError('The automatic fan measurement is incomplete')
        rows = []
        for channel in range(4):
            passed = []
            for phase, duty in ((0, 255), (1, 96)):
                oid = 4*phase+channel
                row = self.board.commands['fan_diag_row'][oid].send([state['run'], oid])
                if row['run'] != state['run'] or row['oid'] != oid or len(row['data']) != 40:
                    raise MenuError('The automatic fan measurement changed')
                samples = struct.unpack('<20H', bytes(row['data']))
                scores = [normalized_tach(value, duty) for value in samples]
                passed.append(fan_test_result(scores, channel, minimum=bool(phase))['pass'])
            rows.extend(((FAN_NAMES[channel], None),
                         ('Functional' if all(passed) else 'Faulty', None)))
        return rows

    def tick(self):
        run = self.run
        if run is None:
            return
        try:
            now = self.reactor.monotonic()
            temperatures = self._guard(run, now)
            if run['kind'] == 'heat':
                run['temperatures'] = temperatures
                if run['phase'] == 'heating' and all(
                        value >= target-2. and not heater.check_busy(now)
                        for value, target, heater in zip(temperatures, run['targets'], self.heaters)):
                    run['phase'] = 'done'
            elif run['phase'] == 'testing' and 'session' in run:
                results = run['session'].tick(Command(self.menu, ACK='COLD'))
                if results is not None:
                    run['results'] = [('%s  %s' % (FAN_NAMES[row['channel']],
                                      'Functional' if row['functional'] else 'Faulty'), None)
                                      for row in results]
                    run['measurements'] = results
                    run['phase'] = 'done'
            elif run['phase'] == 'testing':
                state = self.board._fan_diag_state(Command(self.menu), 0)
                if state['run'] != run['mcu_run']:
                    raise MenuError('The automatic fan test owner changed')
                if state['phase'] == 4:
                    run['results'] = self._fan_results(state)
                    run['phase'] = 'done'
                elif state['phase'] not in (1, 2, 3):
                    raise MenuError('The automatic fan test was interrupted')
            if self.menu.view is None or self.menu.view.kind != 'confirm':
                self.view()
            elif self.menu.view.deadline < now+1.:
                self.menu.view.deadline = now+30.
        except Exception as exc:
            self.finish('failed', str(exc))

    def view(self):
        run = self.run
        if run is None:
            return self.menu.view
        key = (run['id'], run['phase'])
        old = self.menu.view
        if (old is not None and not old.used and old.data.get('oem_maintenance') == key
                and old.binding == self.menu._binding()):
            old.deadline = self.reactor.monotonic()+30.
            return old
        done = run['phase'] == 'done'
        action = 'ack' if done else 'cancel'
        rows = [('OK' if done else 'Cancel',
                 ('oem_maintenance', dict(action=action, run_id=run['id'])))]
        display = {'oem_maintenance': key}
        if 'session' in run:
            display['oem_fan_screen'] = True
        if run['kind'] == 'heat':
            display['oem_heat_screen'] = True
            title = 'Heat the extruder' if done else 'Please wait'
            rows += [('WARNING: Hot extruder.', None), ('Extruder heating is done.', None)] if done else [
                ('Heating both nozzles.', None), ('Please wait.', None)]
        else:
            title = 'Fan test'
            rows += run['results'] if done else [('Fan test running.', None), ('Please wait.', None)]
        self.menu.menu_dialog_requested = True
        return self.menu._set_view('choice', title, rows, data=display,
                                   icon=('activity:warning' if done else 'project:heat_nozzle')
                                   if run['kind'] == 'heat' else 'activity:wait',
                                   animated=not done)

    def heat_screen(self):
        run = self.run
        if run is None or run['kind'] != 'heat':
            return None
        if run['phase'] == 'done':
            return {'done': True}
        lines = ['T%d  %.0f / %.0f C' % (tool, value, target)
                 for tool, (value, target) in enumerate(zip(run['temperatures'], run['targets']))]
        # Both controllers must settle before the operator can acknowledge.
        fractions = [1. - abs(target-value) / max(1., abs(target-start))
                     for start, value, target in zip(run['initial'], run['temperatures'], run['targets'])]
        return {'done': False, 'lines': lines, 'percent': min(99, max(0, int(100 * min(fractions))))}

    def fan_screen(self):
        run = self.run
        if run is None or 'session' not in run:
            return None
        session = run['session']
        if run['phase'] == 'done':
            return {'table': [(FAN_NAMES[row['channel']], 'Functional' if row['functional'] else 'Faulty')
                              for row in run['measurements']], 'percent': 100}
        return {'percent': (len(session.full) + len(session.low)) * 100 // 40}

    def dispatch(self, action, run_id):
        run = self.run
        if run is None or run['id'] != run_id:
            raise MenuError('The maintenance prompt expired')
        if action == 'ack':
            try:
                self._guard(run, self.reactor.monotonic())
            except Exception as exc:
                self.finish('failed', str(exc))
                raise
            if run['phase'] != 'done':
                raise MenuError('Wait for maintenance to finish')
            self.finish('done')
        elif action == 'cancel':
            self.finish('cancelled')
        else:
            raise MenuError('Unknown maintenance choice')
        self.menu._obj('inventure_oled').oem_menu.open_page('maintenance')
        return self.menu.open_operator_page()

    def finish(self, result, reason=None):
        run = self.run
        if run is None:
            return
        self.run = None
        error = None
        if run['kind'] == 'heat':
            with self.owned():
                try:
                    targets = run['saved'] if result == 'done' else (0., 0.)
                    for heater, target in zip(self.heaters, targets):
                        heater.set_temp(target)
                    for heater, value in zip(self.heaters, run['operator'] if result == 'done' else (None, None)):
                        heater.inventure_operator_target = value
                except Exception as exc:
                    error = exc
                    for heater in self.heaters:
                        try:
                            heater.set_temp(0.)
                        except Exception:
                            logging.exception('Could not clear a nozzle target during maintenance cleanup')
        elif 'session' in run:
            try:
                run['session'].close(restore=result in ('done', 'cancelled'))
            except Exception as exc:
                error = exc
        elif result != 'done' and self.board.connected:
            try:
                command = Command(self.menu)
                state = self.board._fan_diag_state(command, 0)
                if state['run'] == run['mcu_run']:
                    self.board._fan_diag_state(command, 2)
            except Exception as exc:
                error = exc
        if self.menu.active is not None and self.menu.active.get('object') is self:
            self.menu.active = None
        self.menu.last = dict(action=run['kind'], result='failed' if error else result,
                              reason=str(error) if error else reason)
        if 'measurements' in run:
            self.menu.last['measurements'] = run['measurements']
        if not self.menu.stopped:
            self.menu.menu_dialog_requested = True
            message = str(error) if error else reason
            if message:
                self.menu._info('Maintenance ended', message, result=self.menu.last)
        if error is not None:
            raise MenuError('Could not finish maintenance: '+str(error)) from error

    def interrupt(self, *args):
        if self.run is not None:
            self.finish('failed', 'Printer connection or control was interrupted')


def alignment_settings(board, requested):
    from .inventure_cartridge_rfid import cassette_reader
    from .inventure_materials_core import lookup
    from .inventure_spool_load import main_temperature

    result = dict(requested, X_MODE='OEM_R0323', OEM_WIZARD=1)
    reader = cassette_reader(board.printer)
    monitor = board.filament_jam.monitor
    materials = board.printer.lookup_object('inventure_materials', None)
    for tool in (0, 1):
        material = None
        name = 'T%d' % tool
        source = monitor.source(name)
        if source == 'CASSETTE' and reader is not None:
            material = lookup(reader.read_current(tool).material_id)
        elif source == 'EXTERNAL' and getattr(materials, 'enabled', False) and materials.pair:
            selection = materials.pair[tool]
            if selection.source == 'spool':
                material = lookup(selection.material_id)
        if tool == 0 and material is not None and material.id == 14:
            result['T0_PROFILE'] = 'MATERIAL14'
        target = main_temperature(board, tool) or board.oem_xy_defaults[tool]
        if target is None:
            target = material.catalog_temperature_c if material is not None and material.id >= 0 else 230.
        result.setdefault(name + '_TARGET', target)
    return result
