# SPDX-License-Identifier: GPL-3.0-or-later
"""R30 cassette reader on the existing two-channel P12 transport."""

import logging
from pathlib import Path

from .inventure_cartridge_stock import CartridgeStock, Stock
from .inventure_factory_core import E_STEPS_PER_MM, FactoryError
from .inventure_fluidd import require_idle
from .inventure_jam_monitor import REPORT_RETRY, REPORT_TIMEOUT
from .inventure_material_service import CommandOptions
from .inventure_materials_core import lookup
from .inventure_rfid import InventureRFID
from .inventure_rfid_core import RFIDError


ACCEPT_USED = 'ACCEPT_REUSED_CARTRIDGE'
CONFIRM_STOCK = 'CONFIRM_CASSETTE_STOCK'
HEAT_OPERATIONS = {'LOAD': 'AUTO', 'UNLOAD': 'UNLOAD'}
# Keep the last confirmed state through short reporting gaps in the operator UI.
# The mechanism and raw diagnostics use the stricter monitor in inlet_present().
INLET_DISPLAY_MAX_AGE = 5.
INLET_CHANGE_MIN_S = .10
INLET_CHANGE_MAX_S = .75
STOCK_CHECKPOINT_S = 5.


def cassette_reader(printer):
    reader = printer.lookup_object('inventure_rfid', None)
    return reader if isinstance(reader, CartridgeRFID) and reader.enabled else None


def load_stock_reserve(params):
    # L1 can fall back to L4. Count the extrusion over the waste bin.
    return (params['l1_budget'] + params['l1_portion'] + params['final_mm']
            + 2. * params['purge_e_steps'] / E_STEPS_PER_MM)


def tag_label(tag):
    return lookup(tag.material_id).name


def tag_color(tag):
    return ''.join(c for c in tag.status()['color'] if c.isascii() and c.isprintable()).strip()


def displayed_material(tag):
    if tag is None:
        return None
    return dict(material=tag_label(tag), color=tag_color(tag), uid=tag.uid.hex(),
                identity_sha256=tag.identity(), remaining_mm=tag.remaining_mm)


def review_rows(tag, length=None):
    data = tag.status()
    color = tag_color(tag)
    rows = [tag_label(tag)]
    if color:
        rows.append('Color: ' + color[:17])
    rows.append(length or 'RFID length: %.1f m' % (tag.remaining_mm / 1000.))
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
            raise config.error('R30 uses stock_writeback for automatic cassette inventory')
        self.allow_writes = config.getboolean('stock_writeback', True)
        path = Path(self.printer.get_start_args()['config_file']).with_name('inventure_cartridge_stock.json')
        self.stock = CartridgeStock(path)
        self.executor = self.printer.load_object(config, 'aio_executor').allocate_executor('inventure-rfid')
        self.save_lock = self.reactor.mutex()
        self.save_error = None
        self.next_checkpoint = 0.
        self.segment = None
        self.next_channel = 0
        self.loaded = [None, None]
        self.inlet_display = [dict(value=None, seen=None, pending=None, empty_since=None) for _ in range(2)]
        self.tag_display = [dict(tag=None, seen=None, error=None, misses=0) for _ in range(2)]
        self.printer.register_event_handler('inventure:filament_inputs', self._observe_inlets)
        self.printer.register_event_handler('inventure:print_transport_report', self._account_transport)
        self.printer.register_event_handler('klippy:disconnect', self._save_on_disconnect)
        self.gcode.register_command('INVENTURE_RFID_RECONCILE', self.cmd_reconcile,
                                    desc='Confirm remaining filament after an interrupted cassette print')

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
        if now >= self.next_checkpoint:
            self._checkpoint()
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

    def _checkpoint(self):
        with self.save_lock:
            self.next_checkpoint = self.reactor.monotonic() + STOCK_CHECKPOINT_S
            return self._persist(lambda data: self.executor.submit(self.stock.save, data))

    def _persist(self, save):
        if self.stock.read_error:
            return False
        revision = self.stock.revision
        if revision != self.stock.saved_revision:
            try:
                save(self.stock.snapshot())
            except OSError as exc:
                if self.save_error != str(exc):
                    logging.error('Inventure cassette inventory save failed: %s', exc)
                self.save_error = str(exc)
                return False
            self.stock.saved_revision = revision
        self.save_error = None
        return True

    def _save_on_disconnect(self):
        # Klipper has left its reactor and joined the IO executor at this point.
        # Persist an immediately preceding Load even if the poll did not run.
        self._persist(self.stock.save)

    def _shutdown(self):
        super()._shutdown()
        if self.segment is not None:
            self._close_print_segment(self.segment[1], verified=False)
            # Klipper disallows reactor pauses inside the shutdown handlers.
            self.reactor.register_callback(lambda now: self._checkpoint())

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
        record = self._remember(channel, tag)
        # A scan requested under the G-code mutex (load/start) remains read-only.
        # The idle poll may additionally settle pending consumption for this tag.
        if (self.allow_writes and record is not None and record.block == tag.counter.hex()
                and not (record.open or record.interrupted) and record.next_block() is not None
                and not self.gcode.get_mutex().test()):
            with self.gcode.get_mutex():
                try:
                    self._write_stock(channel, tag, record)
                except (ValueError, self.printer.command_error) as exc:
                    self._event('STOCK_WRITE_DEFERRED', channel, detail=str(exc))
                    if state['last_write'] != str(exc):
                        logging.warning('Inventure T%d cassette inventory write deferred: %s', channel, exc)
                    state['last_write'] = str(exc)

    def _remember(self, channel, tag):
        record = self.stock.reconcile(tag)
        now = self.reactor.monotonic()
        self.channels[channel].update(tag=tag, seen=now, error=None)
        self.tag_display[channel].update(tag=tag, seen=now, error=None, misses=0)
        loaded = self.loaded[channel]
        if loaded is not None and tag.identity() == loaded.identity():
            self.loaded[channel] = tag
        elif loaded is None:
            self._restore_load(channel, tag)
        return record

    def _write_stock(self, channel, tag, record):
        require_idle(self.board)
        expected = record.next_block()
        if expected is None:
            return
        if record.intent != expected:
            record.intent = expected
            self.stock.changed()
        if not self._checkpoint():
            raise RFIDError('STOCK_JOURNAL_UNAVAILABLE')
        # Settle an earlier ambiguous write from its readback before retrying.
        observed = self.read_tag(channel, tag.uid)
        if observed.identity() != tag.identity():
            raise RFIDError('WRITE_IDENTITY_CHANGED')
        if observed.counter.hex() == expected:
            self._publish_balance(channel, observed)
            return
        if observed.counter.hex() != record.block:
            self._remember(channel, observed)
            raise RFIDError('WRITE_BASE_CHANGED')
        uid = self.select(channel, tag.uid)
        self.auth(channel, 8, uid)
        require_idle(self.board)
        try:
            if self.exchange_data(channel, b'\xa0\x08' + bytes.fromhex(expected)):
                raise RFIDError('WRITE_REPLY_LENGTH')
        except RFIDError:
            if self.stopped:
                raise
            self.recover_wire(channel)
        # Only the exact block plus the original immutable identity settle the intent.
        verified = self.read_tag(channel, tag.uid)
        if verified.identity() != tag.identity():
            raise RFIDError('WRITE_IDENTITY_CHANGED')
        if verified.counter.hex() != expected:
            self._remember(channel, verified)
            raise RFIDError('WRITE_READBACK_MISMATCH')
        self._publish_balance(channel, verified)

    def _publish_balance(self, channel, tag):
        self._remember(channel, tag)
        self._checkpoint()
        self.channels[channel]['last_write'] = None
        self._event('BALANCE_DURABLE', channel, remaining_mm=tag.remaining_mm)
        logging.info('Inventure T%d cassette %s RFID balance confirmed: %d mm',
                     channel, tag.uid.hex(), tag.remaining_mm)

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
            if value == 0 and display['empty_since'] is None:
                display['empty_since'] = received
            elif value == 1:
                display['empty_since'] = None
            if (self.board.filament_jam.monitor.source(tool) != 'CASSETTE'
                    or (value == display['value'] == 0
                        and received - display['empty_since'] >= INLET_CHANGE_MIN_S)):
                self.loaded[channel] = None
                self.stock.bind(channel, None)
            elif self.loaded[channel] is None:
                tag = self.visible_tag(channel)
                if tag is not None:
                    self._restore_load(channel, tag)

    def _restore_load(self, channel, tag):
        known = self.stock.bindings[channel]
        if (known is not None and not self.stock.read_error and self.inlet_present(channel) is True
                and self.board.filament_jam.monitor.source('T%d' % channel) == 'CASSETTE'):
            if known == tag.identity():
                self.loaded[channel] = tag
            else:
                self.stock.bind(channel, None)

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
        return dict(filament_at_inlet=present, loaded_material=self.material_status(loaded),
                    tag=self.material_status(tag['tag']), error=tag['error'],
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
        self.stock.bind(channel, None)
        self._checkpoint()

    def confirm_load(self, channel, tag):
        if (tag is not None and self.inlet_present(channel) is True
                and self.board.filament_jam.monitor.source('T%d' % channel) == 'CASSETTE'):
            self.loaded[channel] = tag
            self.stock.bind(channel, tag.identity())
            self.next_checkpoint = 0.

    def account_load_purge(self, tag, steps):
        if tag is not None and steps > 0:
            record = self.stock.rows.setdefault(tag.identity(), Stock(tag.counter.hex()))
            record.steps += steps
            self.stock.changed()
            self.next_checkpoint = 0.

    def stock_status(self, tag):
        remaining = float(tag.remaining_mm)
        error = self.stock.read_error or self.save_error
        row = self.stock.rows.get(tag.identity())
        state = 'on_tag'
        if row is not None:
            # A cleared write intent can coexist briefly with an older UI copy
            # of the same tag. The last confirmed tag in _remember is authoritative.
            if row.block != tag.counter.hex():
                state = 'conflict'
            elif row.interrupted:
                state = 'interrupted'
            elif row.steps:
                state = 'pending'
                remaining = row.remaining
        if error:
            state = 'journal_error'
        known = state in ('on_tag', 'pending')
        return dict(effective_remaining_mm=round(remaining, 3) if known else None, stock_state=state)

    def material_status(self, tag):
        return None if tag is None else dict(displayed_material(tag), **self.stock_status(tag))

    def stock_label(self, tag):
        remaining = self.stock_status(tag)['effective_remaining_mm']
        return 'Stock unavailable' if remaining is None else '%.2f m remaining' % max(0., remaining / 1000.)

    def review_stock(self, tag):
        return review_rows(tag, self.stock_label(tag))

    def job_stock_label(self, tool):
        tag = self.loaded_tag(tool)
        label = self.stock_label(tag) if tag is not None else 'Stock unavailable'
        return 'T%d %s' % (tool, label)

    def require_stock(self, channel, tag, need_mm):
        self.stock.reconcile(tag)
        status = self.stock_status(tag)
        remaining = status['effective_remaining_mm']
        if remaining is None:
            reason = status['stock_state'].replace('_', ' ')
            if reason == 'interrupted':
                raise FactoryError('T%d cassette stock unavailable (interrupted). '
                                   'Verify RFID %s with INVENTURE_RFID_RECONCILE'
                                   % (channel, tag.uid.hex().upper()))
            raise FactoryError('T%d cassette stock unavailable (%s)' % (channel, reason))
        if remaining < need_mm:
            raise FactoryError('T%d cassette needs %.1f mm and has %.1f mm' % (channel, need_mm, remaining))
        return remaining

    def print_identity(self, channel):
        segment = self.segment
        if segment is not None and segment[0] == channel:
            return segment[3]
        return None

    def begin_print_segment(self, channel, row):
        if self.segment is not None or not row or not row['live'] or row['mode'] != 1:
            raise FactoryError('T%d cassette step counter is unavailable' % channel)
        tag = self.loaded_tag(channel)
        if tag is None:
            raise FactoryError('T%d cassette filament is not confirmed loaded' % channel)
        identity = tag.identity()
        stock = self.stock.rows.get(identity)
        if stock is None:
            stock = self.stock.rows[identity] = Stock(tag.counter.hex())
        stock.open = True
        self.stock.changed()
        if not self._checkpoint():
            # The durable open marker is what identifies unreported E steps
            # after a power loss. Do not start counting (or printing) when it
            # could not be saved; a later successful retry may start normally.
            stock.open = False
            self.stock.changed()
            raise FactoryError('T%d cassette stock journal is unavailable; print accounting did not start' % channel)
        if self.stopped:
            stock.open = False
            self.stock.changed()
            raise FactoryError('Printer stopped before starting cassette accounting')
        self.segment = (channel, stock, row, identity)

    def _account_transport(self, channel, row):
        segment = self.segment
        if segment is None or channel != segment[0] or row is segment[2]:
            return
        _, stock, previous, identity = segment
        try:
            if (self.board.operator_settings.ignore_material_endstops
                    and (row.get('a') == 0 or previous.get('a') == 0)
                    and row['forward'] != previous['forward']):
                # Issued E steps around an ignored empty inlet cannot prove
                # cassette consumption. Suspend writeback for this record.
                if not stock.interrupted:
                    stock.interrupted = True
                    self.stock.changed()
                    logging.warning('Inventure T%d cassette inventory lost inlet confirmation', channel)
            elif stock.observe(previous, row):
                self.stock.changed()
        except ValueError:
            stock.interrupted = True
            self.stock.changed()
            logging.error('Inventure T%d cassette E counters lost continuity', channel)
        self.segment = (channel, stock, row, identity)

    def end_print_segment(self, *, final=True):
        segment = self.segment
        if segment is None:
            return
        channel, stock, previous, _ = segment
        # The caller has drained native E before releasing the binding. A
        # read-only final query also works after the feeder lease has stopped.
        verified = False
        try:
            if final and not self.stopped and self.board.connected:
                query = self.board.filament_jam.monitor.commands['query']
                start = next_query = self.reactor.monotonic()
                while self.segment and self.segment[1] is stock:
                    now = self.reactor.monotonic()
                    latest = self.segment[2]
                    if latest is not previous and latest['received'] >= start:
                        verified = True
                        break
                    if now >= start + REPORT_TIMEOUT:
                        break
                    if now >= next_query:
                        query.send([])
                        next_query = now + REPORT_RETRY
                    self.reactor.pause(now + .01)
        except Exception:
            logging.exception('Inventure T%d final cassette counter read failed', channel)
        finally:
            if self._close_print_segment(stock, verified=verified):
                self._checkpoint()

    def _close_print_segment(self, stock, *, verified):
        if self.segment is None or self.segment[1] is not stock:
            return False
        self.segment = None
        stock.open = False
        stock.interrupted |= not verified
        self.stock.changed()
        return True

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
        raise gcmd.error('Cassette inventory uses executed MCU steps and idle RFID writeback')

    cmd_commit = cmd_account

    def cmd_reconcile(self, gcmd):
        channel = self._channel(gcmd)
        remaining = gcmd.get_int('REMAINING_MM', minval=0)
        uid = gcmd.get('EXPECTED_UID').lower()
        if gcmd.get('ACK', '') != CONFIRM_STOCK:
            raise gcmd.error('Verify the available filament and specify ACK=' + CONFIRM_STOCK)
        self._idle(gcmd)
        if self.stock.read_error:
            raise gcmd.error('Cassette stock journal unavailable: ' + self.stock.read_error)
        try:
            tag = self.read_current(channel)
            self._idle(gcmd)
            if tag.uid.hex() != uid:
                raise ValueError('EXPECTED_UID does not match the freshly read cassette')
            old = self.stock.recover_remaining(tag, remaining)
        except ValueError as exc:
            raise gcmd.error(str(exc)) from exc
        if not self._checkpoint():
            self.stock.rows[tag.identity()] = old
            self.stock.changed()
            raise gcmd.error('Cassette stock could not be saved: ' + self.save_error)
        self._event('STOCK_RECONCILED', channel, uid=uid, remaining_mm=remaining)
        message = 'T%d RFID %s | Confirmed stock %d mm' % (channel, uid.upper(), remaining)
        logging.info('Inventure %s (tag read %d mm before synchronization)', message, tag.remaining_mm)
        gcmd.respond_info(message)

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
            data = None if tag is None else dict(tag.status(), **self.material_status(tag))
            channels.append(dict(channel=i, tool='T%d' % i, busy=state['busy'],
                                 module_ok=state['module_ok'], firmware=state['firmware'],
                                 error=state['error'], tag=data, ready=tag is not None,
                                 filament_at_inlet=inlet, source=source, loaded_material=self.material_status(loaded),
                                 display=self._display_status(i, display_now, source),
                                 stock_write_error=state['last_write'],
                                 uart=dict(self.board.uart_status[i]),
                                 transport=self.links[i].status()))
        return dict(enabled=self.enabled, allow_writes=self.allow_writes, channels=channels,
                    stock_error=self.stock.read_error or self.save_error)
