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


def cassette_reader(printer):
    reader = printer.lookup_object('inventure_rfid', None)
    return reader if isinstance(reader, CartridgeRFID) and reader.enabled else None


def tag_label(tag):
    return lookup(tag.material_id).name


def tag_color(tag):
    return ''.join(c for c in tag.status()['color'] if c.isascii() and c.isprintable()).strip()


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
        state.update(tag=tag, seen=self.reactor.monotonic(), error=None)

    def visible_tag(self, channel):
        state = self.channels[channel]
        if (not self.enabled or self.stopped or state['error'] is not None
                or state['seen'] is None or self.reactor.monotonic() - state['seen'] > self.fresh):
            return None
        return state['tag']

    def _observe_inlets(self, raw):
        for channel in (0, 1):
            tool = 'T%d' % channel
            if self.loaded[channel] is not None and (
                    raw.get(tool.lower()+'_a') == 0
                    or self.board.filament_jam.monitor.source(tool) != 'CASSETTE'):
                self.loaded[channel] = None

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
        channels = []
        for i, state in enumerate(self.channels):
            tag = self.visible_tag(i)
            inlet = self.inlet_present(i)
            source = self.board.filament_jam.monitor.source('T%d' % i)
            loaded = self.loaded[i] if inlet is True and source == 'CASSETTE' else None
            material = None if loaded is None else dict(
                material=tag_label(loaded), color=tag_color(loaded), uid=loaded.uid.hex(),
                identity_sha256=loaded.identity(), remaining_mm=loaded.remaining_mm)
            data = None if tag is None else dict(tag.status(), material=tag_label(tag), color=tag_color(tag))
            channels.append(dict(channel=i, tool='T%d' % i, busy=state['busy'],
                                 module_ok=state['module_ok'], firmware=state['firmware'],
                                 error=state['error'], tag=data, ready=tag is not None,
                                 filament_at_inlet=inlet, source=source, loaded_material=material,
                                 uart=dict(self.board.uart_status[i]),
                                 transport=self.links[i].status()))
        return dict(enabled=self.enabled, allow_writes=False, channels=channels)
