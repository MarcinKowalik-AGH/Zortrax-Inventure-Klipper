# SPDX-License-Identifier: GPL-3.0-or-later
"""Persist reviewed nozzle calibration on the Inventure MCU."""
from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
from itertools import chain
import json
import logging
from pathlib import Path
import re
from secrets import randbits

from .inventure_factory_core import defaults
from .inventure_fluidd import require_idle
from .inventure_info_store import _canonical, _read_regular, _sync_directory
from .inventure_leveling_transport import platform_reference
from .inventure_nozzle_xy import NOMINAL_SPACING_MM

PAD, OEM = 1, 2
LABELS = {PAD: 'PAD', OEM: 'OEM'}
NM = 1000000
SPACING = round(NOMINAL_SPACING_MM * NM)
FILES = {PAD: 'inventure_nozzle_pad.json', OEM: 'inventure_nozzle_xy.json'}
QUERY = 'inventure_nozzle_offsets_query token=%u'
DUMP = 'inventure_nozzle_offsets_storage_query token=%u'
STORAGE_RESPONSE = 'inventure_nozzle_offsets_storage token=%u flash_kib=%hu dev_id=%hu backend=%c'
WRITE = ('inventure_nozzle_offsets_write token=%u board_id=%u expected=%u flags=%c'
         ' px=%i py=%i pz=%i ox=%i oy=%i')
RESPONSE = ('inventure_nozzle_offsets_state token=%u status=%c board_id=%u revision=%u flags=%c'
            ' px=%i py=%i pz=%i ox=%i oy=%i')
FIELDS = ('flags', 'px', 'py', 'pz', 'ox', 'oy')
RECOVERING = 5
STORAGE_ERRORS = {
    4: 'Nozzle calibration Flash record or write verification failed',
    RECOVERING: 'Interrupted factory-bank update awaiting verification',
    6: 'Printer identity in OTP is unavailable',
    7: 'Unsupported MCU device ID or Flash capacity. Use the R30 factory-bank firmware',
    8: 'Nozzle calibration storage reached its revision limit',
    9: 'Factory banks do not have a recoverable, unambiguous active record',
    10: 'Nozzle calibration record IDs are already occupied by unrecognized factory data',
}


@dataclass(frozen=True)
class Offsets:
    flags: int
    pad: tuple
    oem: tuple

    @classmethod
    def decode(cls, values):
        if (len(values) != 6 or any(type(v) is not int for v in values)
                or not 0 <= values[0] <= 11):
            raise ValueError('Invalid nozzle offset packet')
        flags, px, py, pz, ox, oy = values
        pad, oem = (px, py, pz), (ox, oy)
        active = flags >> 2
        if flags and (active not in LABELS or not flags & active):
            raise ValueError('Invalid active nozzle offset calibration')
        valid_pad = (-SPACING - 5 * NM <= px <= -SPACING + 5 * NM
                     and abs(py) <= 5 * NM and abs(pz) <= 10 * NM) if flags & PAD else not any(pad)
        valid_oem = max(map(abs, oem)) <= 5 * NM if flags & OEM else not any(oem)
        if not valid_pad or not valid_oem:
            raise ValueError('Nozzle offsets are outside the calibrated Inventure frame')
        return cls(flags, pad, oem)

    def encode(self):
        return self.flags, *self.pad, *self.oem

    def select(self, source):
        if not self.flags & source:
            raise ValueError('No stored %s nozzle calibration' % LABELS[source])
        if not self.flags & PAD:
            raise ValueError('Save a FULL nozzle pad calibration to establish T1 height')
        return replace(self, flags=(self.flags & 3) | (source << 2))

    def with_measurement(self, source, values):
        flags = (self.flags & 3) | source | (source << 2)
        return replace(self, flags=flags, **{'pad' if source == PAD else 'oem': values})

    def carriage(self):
        if not self.flags & PAD:
            return None
        px, py, pz = self.pad
        if self.flags >> 2 == OEM:
            px, py = -SPACING - self.oem[0], -self.oem[1]
        return (px / NM, py / NM, pz / NM)


def pad_values(record):
    # Recompute the saved candidate using the same validated FULL data as the
    # PC14 platform transport. The calibrated T0 center stays in that file.
    platform_reference(record, defaults(0))
    result = record['candidate']
    t1 = result['t1_carriage_shift_mm']
    return tuple(round(v * NM) for v in (t1['X'], t1['Y'], result['t1_lower_by_mm']))


def oem_values(record):
    if not isinstance(record, dict) or record.get('schema') != 1:
        raise ValueError('Unsupported Inventure XY calibration file')
    offsets = record.get('residual_mm')
    if (not isinstance(offsets, dict) or set(offsets) != {'X', 'Y'}
            or any(type(v) not in (int, float) or not -5. <= v <= 5. for v in offsets.values())):
        raise ValueError('Invalid Inventure XY calibration residuals')
    return tuple(round(offsets[axis] * NM) for axis in 'XY')


def reviewed_geometry(record):
    settings = record.get('measurement_settings')
    limits = settings.get('z_max_mm') if isinstance(settings, dict) else None
    geometry = []
    for index, tool in enumerate(('T0', 'T1')):
        x, y = record['measurements'][tool]['center_xy_mm']
        z = limits[index] if isinstance(limits, (list, tuple)) and len(limits) == 2 else None
        geometry.append([round(x, 4), round(y, 4), z if type(z) in (int, float) and 20. <= z <= 150. else None])
    return geometry


def read_logged_pad(log_file, run_id, uid):
    log = BytesIO(_read_regular(log_file, 32 * 1024 * 1024))
    run = offsets = identity = None
    for line in chain(log, (b'Args: ',)):
        if line.startswith((b'Args: ', b'Start printer at ')):
            if run is not None and offsets is not None and identity == uid:
                values = pad_values(dict(run, schema=1))
                if [v / NM for v in values] != offsets['calibration']['pad'].get('carriage_mm'):
                    raise ValueError('Logged PAD review disagrees with the measurements')
                return run, offsets
            run = offsets = identity = None
        elif line.startswith(b'V9_NOZZLE_PAD '):
            entry = json.loads(line.partition(b' ')[2])
            if entry.get('run_id') == run_id:
                run = entry if (entry.get('phase') == 'candidate' and entry.get('mode') == 'FULL'
                                and entry.get('error') is None and entry.get('mcu_save') is None) else None
        elif line.startswith(b'INVENTURE_NOZZLE_OFFSETS '):
            entry = json.loads(line.partition(b' ')[2])
            pad = entry['calibration']['pad']
            if pad.get('run_id') == run_id and pad.get('phase') == 'candidate':
                offsets = entry if entry.get('pending') is False and entry.get('storage_status') == 0 else None
        elif line.startswith(b'INVENTURE_INFO '):
            entry = json.loads(line.partition(b' ')[2])
            identity = entry.get('mcu_uid') if entry.get('identity_verified') is True else None
    raise ValueError('No matching FULL candidate, MCU identity and PAD readback in the same Klipper log session')


class NozzleOffsets:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.gcode = printer.lookup_object('gcode')
        self.reactor = printer.get_reactor()
        self.root = Path(printer.get_start_args()['config_file']).absolute().parent
        self.path = self.root/'inventure_nozzle_offsets_pending.json'
        self.token = randbits(32)
        self.pending = self.load_error = self.error = self.waiting = None
        self.last = None
        self.storage = None
        self.storage_status = None
        self.pad_geometry = None
        self.board = None
        self.commands = {}
        self.timer = self.reactor.register_timer(self._tick)
        self.gcode.register_command('INVENTURE_NOZZLE_OFFSET_CONTROL', self.command,
                                    desc='Read and select the MCU nozzle offset calibration')
        printer.register_event_handler('klippy:connect', self.connect)
        printer.register_event_handler('klippy:ready', self.ready)

    def connect(self):
        self.board = self.printer.lookup_object('inventure_mcu')
        self.board.nozzle_offsets = self
        mcu = self.board.mcu
        constants = mcu.get_constants()
        if str(constants.get('INVENTURE_NOZZLE_OFFSETS_ABI')) == '1':
            for name, fmt in (('read', QUERY), ('write', WRITE)):
                self.commands[name] = mcu.lookup_query_command(fmt, RESPONSE, is_async=True)
        if str(constants.get('INVENTURE_NOZZLE_OFFSETS_BANKS_ABI')) == '1':
            self.commands['storage'] = mcu.lookup_query_command(DUMP, STORAGE_RESPONSE, is_async=True)

    def ready(self):
        try:
            record = json.loads(_read_regular(self.root/FILES[PAD], 65536))
            pad_values(record)
            self.pad_geometry = reviewed_geometry(record)
        except (OSError, ValueError, TypeError, KeyError):
            self.pad_geometry = None
        try:
            body = json.loads(_read_regular(self.path, 131072))
            intent = body['intent']
            if body['sha256'] != sha256(_canonical(intent)).hexdigest():
                raise ValueError('Pending nozzle calibration checksum mismatch')
            self._validate_intent(intent)
            self.pending = intent
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.load_error = str(exc)
        self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _exchange(self, kind, args):
        if not self.commands:
            raise ValueError('Update the MCU to R30 with INVENTURE_NOZZLE_OFFSETS_ABI=1')
        self.token = (self.token + 1) & 0xffffffff
        row = self.commands[kind].send([self.token, *args], retry=kind != 'write')
        if row.get('token') != self.token:
            raise ValueError('Nozzle offset reply did not match the request')
        return row

    def read(self, *, recover=False):
        row = self._exchange('read', ())
        self.storage_status = status = row['status']
        if status and not (recover and status == RECOVERING):
            raise ValueError(self.storage_error(status))
        board_id, revision = row['board_id'], row['revision']
        values = Offsets.decode(tuple(row[name] for name in FIELDS))
        if not 0 <= board_id <= 0xffffffff or not 0 <= revision <= 2048 or bool(revision) != bool(values.flags):
            raise ValueError('Invalid MCU nozzle calibration revision')
        self.last = board_id, revision, values
        return self.last

    @staticmethod
    def storage_error(status):
        return '%s (status %d)' % (STORAGE_ERRORS.get(status, 'MCU nozzle calibration refused'), status)

    def _validate_intent(self, intent):
        if (not isinstance(intent, dict) or intent.keys() != {'board_id','expected','target','file','record'}
                or type(intent['board_id']) is not int or not 0 <= intent['board_id'] <= 0xffffffff
                or type(intent['expected']) is not int or not 0 <= intent['expected'] <= 2048
                or intent['file'] not in (None, PAD, OEM)):
            raise ValueError('Invalid pending nozzle calibration')
        values = Offsets.decode(intent['target'])
        source, record = intent['file'], intent['record']
        if (source is None and record is not None or not values.flags
                or source == PAD and pad_values(record) != values.pad
                or source == OEM and oem_values(record) != values.oem):
            raise ValueError('Pending nozzle calibration differs from its reviewed result')
        return values

    def _stage(self, current, values, source=None, record=None):
        if self.load_error or self.pending is not None:
            raise ValueError('Finish the pending MCU nozzle calibration first')
        intent = dict(board_id=current[0], expected=current[1], target=list(values.encode()),
                      file=source, record=record)
        self._validate_intent(intent)
        self.board._write_calibration_file(self.path,
            dict(intent=intent, sha256=sha256(_canonical(intent)).hexdigest()))
        _sync_directory(self.path)
        self.pending = intent
        self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _migrate(self, current):
        if current[1]:
            return
        records = {}
        for source, name in FILES.items():
            try:
                records[source] = json.loads(_read_regular(self.root/name, 65536))
            except FileNotFoundError:
                continue
        values = current[2]
        if OEM in records:
            values = values.with_measurement(OEM, oem_values(records[OEM]))
        # R30 previously used the FULL contact frame. Keep that selection on
        # migration even on a host that also has an older printed pattern.
        if PAD in records:
            values = values.with_measurement(PAD, pad_values(records[PAD]))
        if values.flags:
            self._stage(current, values)

    def _write_blocker(self, now):
        info = self.printer.lookup_object('inventure_information', None)
        if info is not None:
            # CounterSync uses the same physical pair and snapshots bank/CRC
            # before its scheduled commit. Let its existing transaction finish.
            if info.synchronizing or info.sync.pending:
                return 'factory_counter'
            return info.blocker(now)
        queued, estimated, empty = self.printer.lookup_object('toolhead').check_busy(now)
        if not empty or queued > estimated:
            return 'toolhead'
        heaters = self.printer.lookup_object('heaters').heaters.values()
        if any(heater.target_temp or heater.last_pwm_value for heater in heaters):
            return 'heaters'
        return None  # The MCU independently checks OFF, actuators and timers.

    def _idle(self):
        require_idle(self.board)
        tools = self.printer.lookup_object('inventure_tools')
        if tools.print_start.pending:
            raise ValueError('PRINT_START is preparing a file')

    def _flush(self, current):
        intent = self.pending
        values = self._validate_intent(intent)
        uid, revision, saved = current
        if uid != intent['board_id']:
            raise ValueError('Pending nozzle calibration belongs to a different MCU')
        if not intent['expected'] <= revision <= intent['expected'] + 1:
            raise ValueError('MCU nozzle calibration changed since review')
        recovering = self.storage_status == RECOVERING
        if saved != values or recovering:
            if saved != values and revision != intent['expected']:
                raise ValueError('MCU nozzle calibration changed since review')
            self.waiting = self._write_blocker(self.reactor.monotonic())
            if self.waiting:
                return
            row = self._exchange('write', (uid, intent['expected'], *values.encode()))
            if row['status'] in (2, 11):
                self.waiting = 'MCU_OFF' if row['status'] == 2 else 'MCU_write_queued'
                return
            if row['status']:
                raise ValueError(self.storage_error(row['status']))
            if self.read() != (uid, intent['expected'] + 1, values):
                raise ValueError('MCU nozzle calibration readback differs from the reviewed result')
        source = intent['file']
        if source is not None:
            self.board._write_calibration_file(self.root/FILES[source], intent['record'])
            if source == PAD:
                self.pad_geometry = reviewed_geometry(intent['record'])
            _sync_directory(self.path)
        self.path.unlink(missing_ok=True)
        _sync_directory(self.path)
        self.pending = self.waiting = self.error = None
        if source is not None:
            name = 'nozzle_pad_run' if source == PAD else 'nozzle_xy_run'
            run = getattr(self.board, name, None)
            if run is not None and run['run_id'] == intent['record'].get('run_id'):
                run['mcu_save'] = 'verified_on_MCU'
                run['saved_file'] = str(self.root/FILES[source])
                menu = self.board.zortrax
                view = menu.view
                if (source == OEM and view is not None
                        and (view.data.get('result') or {}).get('run_id') == run['run_id']):
                    status = self.board.nozzle_xy_status()
                    if status.get('oem_wizard'):
                        menu._info('Nozzle alignment', 'Calibration finished. Results have been saved.', result=status)
                    else:
                        menu._info('XY alignment saved', 'Verified on MCU', result=status)
        self.gcode.respond_info('Inventure nozzle offsets | Saved and verified on MCU')

    def _tick(self, now):
        if self.printer.is_shutdown() or self.load_error or not self.commands:
            return self.reactor.NEVER
        mutex = self.gcode.get_mutex()
        if mutex.test():
            return now + 5.
        try:
            with mutex:
                self._idle()
                current = self.read(recover=self.pending is not None)
                if self.pending is None:
                    self._migrate(current)
                if self.pending is not None:
                    self._flush(current)
        except (OSError, ValueError, KeyError, TypeError, self.printer.command_error) as exc:
            if self.error != str(exc):
                logging.warning('Inventure nozzle offsets: %s', exc)
            self.error = str(exc)
            return now + 5. if self.pending is not None or self.storage_status in (RECOVERING, 9) else self.reactor.NEVER
        return now + 5. if self.pending is not None else self.reactor.NEVER

    def save(self, source, record, baseline=None):
        self._idle()
        current = self.read()
        if source == OEM and self._residual(current[2]) != baseline:
            raise ValueError('Stored XY offsets changed during calibration; print the pattern again')
        if source == PAD and baseline is not None and current[:2] != baseline:
            raise ValueError('Stored nozzle calibration changed after the logged result was reviewed')
        values = pad_values(record) if source == PAD else oem_values(record)
        self._stage(current, current[2].with_measurement(source, values), source, record)
        return 'queued_for_MCU'

    @staticmethod
    def _residual(values):
        if values.flags & OEM:
            x, y = values.oem
        elif values.flags & PAD:
            x, y = -values.pad[0] - SPACING, -values.pad[1]
        else:
            x = y = 0
        return {'X': x / NM, 'Y': y / NM}

    def xy_baseline(self):
        if self.pending or self.load_error:
            raise ValueError('Finish the pending MCU nozzle calibration first')
        return self._residual(self.read()[2])

    def for_print(self, required):
        try:
            current = self.read()
            if not self.pending and not self.load_error and not current[1]:
                self._migrate(current)
            if self.pending is not None or self.load_error:
                raise ValueError('Use INVENTURE_NOZZLE_OFFSETS to check the pending MCU save')
        except (OSError, ValueError, self.printer.command_error) as exc:
            if 1 in required:
                raise ValueError('T1 requires a confirmed MCU calibration. '+str(exc)) from exc
            logging.info('T0-only print: T1 nozzle calibration unavailable: %s', exc)
            return None, None, 0
        _, revision, values = current
        carriage = values.carriage()
        if 1 in required and carriage is None:
            raise ValueError('T1 requires a FULL nozzle pad calibration saved on MCU')
        return carriage, LABELS.get(values.flags >> 2), revision

    def _calibration_status(self):
        pad = getattr(self.board, 'nozzle_pad_run', None) or {}
        xy = getattr(self.board, 'nozzle_xy_run', None) or {}
        phase = pad.get('phase', 'idle')
        candidate = pad.get('candidate') if pad.get('mode') == 'FULL' else None
        batch = getattr(self.board, 'nozzle_z_context', None) or {}
        factory = (batch.get('child') or {}).get('factory') or {}
        moving = bool(pad) and batch.get('pad') is pad
        return dict(
            busy=bool(batch) or xy.get('phase') == 'select',
            geometry=self.pad_geometry,
            pad=dict(run_id=pad.get('run_id'), mode=pad.get('mode'), phase=phase,
                     error=pad.get('error'), stage=factory.get('phase') if moving else pad.get('stage'),
                     tool='T%d' % batch['tool'] if moving else pad.get('tool'),
                     can_stop=moving, mcu_save=pad.get('mcu_save'),
                     carriage_mm=None if not candidate else [candidate['t1_carriage_shift_mm']['X'],
                         candidate['t1_carriage_shift_mm']['Y'], candidate['t1_lower_by_mm']],
                     t0_repeat_mm=None if not candidate else candidate['t0_reseat_mm']),
            xy=dict(phase=xy.get('phase', 'idle'), error=xy.get('error')))

    def get_status(self, eventtime):
        _, revision, values = self.last or (None, 0, Offsets(0, (0, 0, 0), (0, 0)))
        return dict(mcu_abi=int(bool(self.commands)), revision=revision,
                    source=LABELS.get(values.flags >> 2), t1_carriage_mm=values.carriage(),
                    pad_xyz_mm=tuple(v/NM for v in values.pad) if values.flags & PAD else None,
                    oem_xy_residual_mm=tuple(v/NM for v in values.oem) if values.flags & OEM else None,
                    pending=self.pending is not None, waiting=self.waiting, error=self.load_error or self.error,
                    storage=self.storage, storage_status=self.storage_status,
                    calibration=self._calibration_status())

    def recover_pad(self, run_id):
        if not re.fullmatch('[a-f0-9]{32}', run_id):
            raise ValueError('RECOVER_LOG requires the full FULL calibration RUN_ID')
        self._idle()
        if self.pending is not None or self.load_error:
            raise ValueError('Finish the pending MCU nozzle calibration first')
        live = getattr(self.board, 'nozzle_pad_run', None) or {}
        if live.get('phase') == 'candidate':
            raise ValueError('A FULL pad result already awaits review')
        info = self.printer.lookup_object('inventure_information', None)
        if info is None:
            raise ValueError('Log recovery requires the Inventure Information service')
        now = self.reactor.monotonic()
        status = info.get_status(now)
        if status.get('identity_verified') is not True or not status.get('mcu_uid'):
            raise ValueError('Wait for a verified factory MCU identity')
        log_file = self.printer.get_start_args().get('log_file')
        if not log_file:
            raise ValueError('Klipper did not configure a log file')
        run, offsets = info.executor.submit(read_logged_pad, log_file, run_id, status['mcu_uid'])
        self._idle()
        current = self.read()
        status = self.get_status(now)
        keys = ('revision', 'source', 'pad_xyz_mm', 'oem_xy_residual_mm')
        if any(_canonical(status[key]) != _canonical(offsets[key]) for key in keys):
            raise ValueError('Current nozzle offsets differ from the logged PAD baseline')
        self.board.nozzle_pad_run = dict(run, params=dict(prep=run['prep'], scan=run['scan']),
                                         recovery_baseline=current[:2])

    def command(self, gcmd):
        action = gcmd.get('ACTION', 'STATUS').upper()
        try:
            if action == 'SELECT':
                self._idle()
                source = next((key for key, name in LABELS.items() if name == gcmd.get('SOURCE', '').upper()), None)
                if source is None:
                    raise ValueError('Use ACTION=SELECT SOURCE=PAD or SOURCE=OEM')
                current = self.read()
                self._stage(current, current[2].select(source))
            elif action == 'RECOVER_LOG':
                self.recover_pad(gcmd.get('RUN_ID', ''))
            elif action == 'STATUS':
                if 'storage' in self.commands:
                    row = self._exchange('storage', ())
                    self.storage = dict(flash_kib=row['flash_kib'], dev_id='0x%03x' % row['dev_id'],
                                        backend={0: 'unavailable', 1: 'factory_AB', 2: 'journal_1MiB'}.get(row['backend']))
                try:
                    self.read()
                except ValueError as exc:
                    self.error = str(exc)
                else:
                    if self.pending is None:
                        self.error = None
            else:
                raise ValueError('Use ACTION=STATUS, ACTION=SELECT or ACTION=RECOVER_LOG')
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise gcmd.error(str(exc)) from exc
        gcmd.respond_info('INVENTURE_NOZZLE_OFFSETS '+json.dumps(self.get_status(self.reactor.monotonic()), sort_keys=True))


def load_config(config):
    return NozzleOffsets(config)
