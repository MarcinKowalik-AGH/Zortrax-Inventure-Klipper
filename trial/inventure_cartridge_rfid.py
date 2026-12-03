# SPDX-License-Identifier: GPL-3.0-or-later
"""R30 cassette reader on the existing two-channel P12 transport."""

from .inventure_factory_core import FactoryError
from .inventure_fluidd import require_idle
from .inventure_material_service import CommandOptions
from .inventure_materials_core import lookup
from .inventure_rfid import InventureRFID
from .inventure_rfid_core import RFIDError


ACCEPT_USED = 'ACCEPT_REUSED_CARTRIDGE'
HEAT_OPERATIONS = {'LOAD': 'AUTO', 'UNLOAD': 'UNLOAD'}
# Keep the last confirmed state through short reporting gaps in the operator UI.
# The mechanism and raw diagnostics use the stricter monitor in inlet_present().
INLET_DISPLAY_MAX_AGE = 5.
INLET_CHANGE_MIN_S = .10
INLET_CHANGE_MAX_S = .75


def cassette_reader(printer):
    reader = printer.lookup_object('inventure_rfid', None)
    return reader if isinstance(reader, CartridgeRFID) and reader.enabled else None


def tag_label(tag):
    return lookup(tag.material_id).name


def tag_color(tag):
    return ''.join(c for c in tag.status()['color'] if c.isascii() and c.isprintable()).strip()


def displayed_material(tag):
    if tag is None:
        return None
    return dict(material=tag_label(tag), color=tag_color(tag), uid=tag.uid.hex(),
                identity_sha256=tag.identity(), remaining_mm=tag.remaining_mm)


def review_rows(tag):
    data = tag.status()
    color = tag_color(tag)
    rows = [tag_label(tag)]
    if color:
        rows.append('Color: ' + color[:17])
    rows.append('RFID length: %.1f m' % (tag.remaining_mm / 1000.))
    if data['stock_status'] == 5:
        rows.append('Used cartridge warning')
    return rows


class CartridgeRFID(InventureRFID):
    # r0323 sends this 24-byte wake burst from 0x08027556 on both UARTs.
    # It includes the SAM normal-mode request used by the stock readers.
    WAKE_SEQUENCE = bytes.fromhex('55 55 00 00 00 00 00 ff 03 fd d4 14 01 17 00 00 ff 03 fd d4 14 01 17 00')
    SAM_CONFIGURATION = b'\x01'
    # A finite search window still lets an empty cassette bay report zero targets.
    PASSIVE_ACTIVATION_RETRIES = 4

    def __init__(self, config):
        super().__init__(config)
        if self.allow_writes:
            raise config.error('R30 cassette RFID is read-only')
        self.next_channel = 0
        self.loaded = [None, None]
        self.inlet_display = [dict(value=None, seen=None, pending=None) for _ in range(2)]
        self.tag_display = [dict(tag=None, seen=None, error=None, misses=0) for _ in range(2)]
        self.printer.register_event_handler('inventure:filament_inputs', self._observe_inlets)

    def _connect(self):
        if self.enabled and not {'uart', 'uart_status'} <= self.board.commands.keys():
            raise self.printer.config_error('R30 cassette RFID needs both MCU UART commands')

    def selection_generation(self):
        return 0

    def _ready(self):
        if self.enabled:
            self.reactor.update_timer(self.timer, self.reactor.monotonic() + self.poll)

    def _tick(self, now):
        if self.stopped:
            return self.reactor.NEVER
        try:
            require_idle(self.board)
        except ValueError:
            return now + self.poll
        tools = self.printer.lookup_object('inventure_tools', None)
        if (not self.board.connected or self.gcode.get_mutex().test()
                or any(c['busy'] is not None for c in self.channels)
                or getattr(getattr(tools, 'mesh', None), 'measuring', False)
                or getattr(getattr(tools, 'print_start', None), 'pending', False)):
            return now + self.poll
        channel = self.next_channel
        self.next_channel = 1 - channel
        self.start(channel, 'scan')
        return now + self.poll

    def _idle(self, gcmd):
        if not self.enabled or self.stopped or not self.board.connected:
            raise gcmd.error('Cassette RFID reader unavailable')
        try:
            require_idle(self.board)
        except ValueError as exc:
            raise gcmd.error(str(exc)) from exc

    def _failure(self, channel, error):
        state = self.channels[channel]
        state.update(tag=None, seen=None, warning_ack=None)
        if error.domain == 'module' and error.code not in ('CANCELLED', 'SHUTDOWN'):
            state['module_ok'] = False
        ui = (152 + channel if error.code == 'NO_TAG' else
              154 + channel if error.code in ('TAG_CLASS', 'UNKNOWN_MATERIAL') else
              165 + channel if error.domain == 'module' else 159 + channel)
        state['error'] = dict(code=error.code, ui=ui, detail=str(error))
        display = self.tag_display[channel]
        display['error'] = error.code
        display['misses'] = display['misses'] + 1 if error.code == 'NO_TAG' else 0
        if display['misses'] >= 2 or error.code in ('TAG_CLASS', 'UNKNOWN_MATERIAL', 'UID_CHANGED'):
            display.update(tag=None, seen=None)
        self._event(error.code, channel, ui=ui)

    def scan(self, channel, generation):
        state = self.channels[channel]
        if not state['module_ok']:
            self.selftest(channel)
        self.board.commands['uart_status'].send([channel])
        tag = self.read_tag(channel)
        previous = state['tag']
        if previous is None or previous.identity() != tag.identity():
            state['warning_ack'] = None
            self._event('TAG_VERIFIED', channel, material_id=tag.material_id)
        loaded = self.loaded[channel]
        if loaded is not None and tag.identity() == loaded.identity():
            self.loaded[channel] = tag
        now = self.reactor.monotonic()
        state.update(tag=tag, seen=now, error=None)
        self.tag_display[channel].update(tag=tag, seen=now, error=None, misses=0)

    def visible_tag(self, channel):
        state = self.channels[channel]
        if (not self.enabled or self.stopped or state['error'] is not None
                or state['seen'] is None or self.reactor.monotonic() - state['seen'] > self.fresh):
            return None
        return state['tag']

    def _observe_inlets(self, raw, received):
        for channel, display in enumerate(self.inlet_display):
            tool = 'T%d' % channel
            value = raw.get(tool.lower()+'_a')
            seen = display['seen']
            pending = display['pending']
            if value not in (0, 1) or (seen is not None and received < seen):
                continue
            if pending is not None and received < pending[1]:
                continue
            if (value == display['value'] or seen is None
                    or (pending is not None and pending[0] == value
                        and INLET_CHANGE_MIN_S <= received - pending[1] <= INLET_CHANGE_MAX_S)):
                display.update(value=value, seen=received, pending=None)
            elif pending is None or pending[0] != value or received - pending[1] > INLET_CHANGE_MAX_S:
                display['pending'] = (value, received)
            if self.loaded[channel] is not None and (
                    display['value'] == 0
                    or self.board.filament_jam.monitor.source(tool) != 'CASSETTE'):
                self.loaded[channel] = None

    def _display_status(self, channel, now, source):
        inlet = self.inlet_display[channel]
        seen = inlet['seen']
        present = None
        if (self.board.connected and not self.stopped and not self.board.status.get('fault')
                and seen is not None and 0 <= now - seen <= INLET_DISPLAY_MAX_AGE):
            present = bool(inlet['value'])
        loaded = self.loaded[channel] if present is True and source == 'CASSETTE' else None
        tag = self.tag_display[channel]
        last_seen = tag['seen']
        return dict(filament_at_inlet=present, loaded_material=displayed_material(loaded),
                    tag=displayed_material(tag['tag']), error=tag['error'],
                    tag_current=(self.board.connected and not self.stopped and last_seen is not None
                                 and 0 <= now - last_seen <= self.fresh + self.poll))

    def inlet_present(self, channel):
        if self.stopped:
            return None
        try:
            return self.board.filament_jam.monitor.inlet_present('T%d' % channel)
        except ValueError:
            return None

    def loaded_tag(self, channel):
        if (self.inlet_present(channel) is True
                and self.board.filament_jam.monitor.source('T%d' % channel) == 'CASSETTE'):
            return self.loaded[channel]
        return None

    def forget_load(self, channel):
        self.loaded[channel] = None

    def confirm_load(self, channel, tag):
        if tag is not None and self.inlet_present(channel) is True:
            self.loaded[channel] = tag

    def read_current(self, channel):
        """Use a new transaction after the operator request, before motion or heat."""
        if not self.board.connected or self.stopped or not self.enabled:
            raise FactoryError('T%d cassette RFID reader unavailable' % channel)
        state = self.channels[channel]
        end = self.reactor.monotonic() + 12.
        if state['busy'] is not None:
            state['done'].wait(end, None)
        if state['busy'] is not None or self.reactor.monotonic() >= end:
            raise FactoryError('T%d cassette RFID reader did not finish its previous scan' % channel)
        self.start(channel, 'scan')
        if state['done'].wait(end, None) is None:
            self.links[channel].cancel('CANCELLED')
            raise FactoryError('T%d cassette RFID scan timed out' % channel)
        tag = self.visible_tag(channel)
        if tag is None:
            reason = (state.get('error') or {}).get('code', 'NO_TAG')
            raise FactoryError('T%d cassette RFID: %s' % (channel, reason.replace('_', ' ').lower()))
        return tag

    def material_options(self, gcmd, operation, *, preview=False):
        tool = str(gcmd.get('TOOL', 'T0')).upper()
        if tool not in ('0', '1', 'T0', 'T1'):
            raise FactoryError('Choose TOOL=T0 or T1')
        channel = int(tool[-1])
        if operation == 'UNLOAD':
            # The cassette can be absent while the inlet still holds filament.
            tag = self.loaded_tag(channel)
            if tag is None or gcmd.get('MATERIAL', None) is not None:
                return gcmd, tag
            return CommandOptions(gcmd, MATERIAL=tag_label(tag).upper().replace(' ', '-')), tag
        tag = self.read_current(channel)
        identity = tag.identity()
        expected = gcmd.get('RFID_IDENTITY', None)
        if expected is not None and expected != identity:
            raise FactoryError('T%d cassette changed since review; open the operation again' % channel)
        material = tag_label(tag).upper().replace(' ', '-')
        requested = gcmd.get('MATERIAL', None)
        if requested is not None and str(requested).upper().replace(' ', '-') != material:
            raise FactoryError('T%d cassette contains %s' % (channel, tag_label(tag)))
        if not preview and operation == 'AUTO' and tag.status()['stock_status'] == 5:
            acknowledged = expected == identity and gcmd.get('RFID_ACK', None) == ACCEPT_USED
            if not acknowledged and self.channels[channel]['warning_ack'] != identity:
                raise FactoryError('T%d used cartridge warning; review the cartridge before loading' % channel)
        return CommandOptions(gcmd, MATERIAL=material), tag

    def cmd_account(self, gcmd):
        raise gcmd.error('R30 cassette RFID is read-only')

    cmd_commit = cmd_account

    def cmd_scan(self, gcmd):
        self._idle(gcmd)
        super().cmd_scan(gcmd)

    def cmd_ack(self, gcmd):
        channel = self._channel(gcmd)
        tag = self.visible_tag(channel)
        if (tag is None or tag.status()['stock_status'] != 5
                or gcmd.get('EXPECTED_UID', '').lower() != tag.uid.hex()
                or gcmd.get('ACK', '') != ACCEPT_USED):
            raise gcmd.error('Expected the current cartridge UID and ACK=' + ACCEPT_USED)
        self.channels[channel]['warning_ack'] = tag.identity()
        self.cmd_status(gcmd)

    def get_status(self, now):
        # A sample delivered in the current reactor cycle can be newer than the
        # timestamp passed by the Moonraker subscription timer.
        display_now = max(now, self.reactor.monotonic())
        channels = []
        for i, state in enumerate(self.channels):
            tag = self.visible_tag(i)
            inlet = self.inlet_present(i)
            source = self.board.filament_jam.monitor.source('T%d' % i)
            loaded = self.loaded[i] if inlet is True and source == 'CASSETTE' else None
            data = None if tag is None else dict(tag.status(), material=tag_label(tag), color=tag_color(tag))
            channels.append(dict(channel=i, tool='T%d' % i, busy=state['busy'],
                                 module_ok=state['module_ok'], firmware=state['firmware'],
                                 error=state['error'], tag=data, ready=tag is not None,
                                 filament_at_inlet=inlet, source=source, loaded_material=displayed_material(loaded),
                                 display=self._display_status(i, display_now, source),
                                 uart=dict(self.board.uart_status[i]),
                                 transport=self.links[i].status()))
        return dict(enabled=self.enabled, allow_writes=False, channels=channels)
