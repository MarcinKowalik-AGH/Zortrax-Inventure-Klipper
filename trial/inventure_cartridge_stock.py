# SPDX-License-Identifier: GPL-3.0-or-later
"""R30 cassette inventory. Proven tag balance and observed E steps are distinct."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from .inventure_factory_core import E_STEPS_PER_MM, delta32
from .inventure_rfid_core import crc8


def block_length(block):
    return int.from_bytes(bytes.fromhex(block)[:4], 'little', signed=True)


def balance_block(block, remaining):
    data = remaining.to_bytes(4, 'little', signed=True) + bytes.fromhex(block)[4:-1]
    return (data + bytes([crc8(data)])).hex()


@dataclass
class Stock:
    block: str
    steps: int = 0
    retracted: int = 0
    intent: str | None = None
    open: bool = False
    interrupted: bool = False

    @classmethod
    def restore(cls, row):
        value = cls(**row)
        for block in (value.block, value.intent) if value.intent is not None else (value.block,):
            if not isinstance(block, str) or not re.fullmatch('[0-9a-f]{32}', block):
                raise ValueError('Invalid balance block')
            raw = bytes.fromhex(block)
            if crc8(raw[:-1]) != raw[-1]:
                raise ValueError('Invalid balance block CRC')
        if (type(value.steps) is not int or value.steps < 0
                or type(value.retracted) is not int or value.retracted < 0
                or type(value.open) is not bool or type(value.interrupted) is not bool):
            raise ValueError('Invalid consumption record')
        if value.intent is not None:
            used = block_length(value.block) - block_length(value.intent)
            if not 0 < used * E_STEPS_PER_MM <= value.steps or value.intent[8:-2] != value.block[8:-2]:
                raise ValueError('Invalid write intent')
        return value

    @property
    def remaining(self):
        return block_length(self.block) - self.steps / E_STEPS_PER_MM

    def next_block(self):
        target = max(-2**31, block_length(self.block) - self.steps // E_STEPS_PER_MM)
        if target < block_length(self.block):
            return self.intent or balance_block(self.block, target)
        return None

    def observe(self, previous, row):
        delta = (delta32(row['forward'], previous['forward'])
                 - delta32(row['reverse'], previous['reverse']))
        if delta:
            advance = delta - self.retracted
            self.steps += max(0, advance)
            self.retracted = max(0, -advance)
        return bool(delta)


class CartridgeStock:
    """Keep the last confirmed load and unsynced consumption across host restarts."""

    def __init__(self, path):
        self.path = Path(path)
        self.rows = {}
        self.bindings = [None, None]
        self.revision = self.saved_revision = 0
        self.read_error = None
        try:
            if not stat.S_ISREG(self.path.lstat().st_mode):
                raise ValueError('Inventory must be a regular file')
            packet = json.loads(self.path.read_bytes())
            if not isinstance(packet, dict) or not isinstance(packet.get('data'), str):
                raise ValueError('Invalid inventory file')
            data = packet['data'].encode()
            if sha256(data).hexdigest() != packet['sha256']:
                raise ValueError('Inventory checksum mismatch')
            payload = json.loads(data)
            bindings, rows = payload['bindings'], payload['cassettes']
            valid_identity = lambda value: isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)
            if (payload['schema'] != 1 or not isinstance(bindings, list) or len(bindings) != 2
                    or any(key is not None and not valid_identity(key) for key in bindings)
                    or not isinstance(rows, dict) or not all(valid_identity(key) for key in rows)):
                raise ValueError('Invalid cassette inventory schema')
            records = {key: Stock.restore(row) for key, row in rows.items()}
            self.bindings, self.rows = bindings, records
            for record in records.values():
                if record.open:
                    record.open = False
                    record.interrupted = True
                    self.changed()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.read_error = str(exc)

    def changed(self):
        self.revision += 1

    def bind(self, channel, identity):
        old = self.bindings[channel]
        if old != identity:
            self.bindings[channel] = identity
            record = self.rows.get(identity)
            if record is not None:
                record.retracted = 0
            self.changed()

    def reconcile(self, tag):
        """Accept only the old block or an exact readback of a persisted intent."""
        row = self.rows.get(tag.identity())
        if row is None:
            return None
        observed = tag.counter.hex()
        if row.intent == observed:
            row.steps -= (block_length(row.block) - tag.remaining_mm) * E_STEPS_PER_MM
            row.block, row.intent = observed, None
            self.changed()
        elif row.block != observed and not row.steps and not row.interrupted:
            row.block = observed
            self.changed()
        return row

    def recover_remaining(self, tag, remaining):
        """Replace an interrupted balance with an operator-confirmed lower bound."""
        identity = tag.identity()
        row = self.rows.get(identity)
        if row is None or not row.interrupted or row.open:
            raise ValueError('This cassette has no interrupted stock to reconcile')
        if row.block != tag.counter.hex():
            raise ValueError('RFID balance changed since the interrupted print')
        available = (tag.remaining_mm * E_STEPS_PER_MM - row.steps) // E_STEPS_PER_MM
        maximum = min(tag.nominal_mm, available)
        if not 0 <= remaining <= maximum:
            raise ValueError('Confirmed stock must be between 0 and %d mm' % maximum
                             if maximum >= 0 else 'This cassette has no remaining stock to reconcile')
        # A fresh scan proved the base block. Replace any unapplied intent
        # with a debit that includes all previously recorded consumption.
        self.rows[identity] = Stock(row.block, steps=(tag.remaining_mm - remaining) * E_STEPS_PER_MM)
        self.changed()
        return row

    def snapshot(self):
        payload = dict(schema=1, bindings=self.bindings,
                       cassettes={key: asdict(row) for key, row in self.rows.items()})
        data = json.dumps(payload, sort_keys=True, separators=(',', ':'))
        return json.dumps(dict(data=data, sha256=sha256(data.encode()).hexdigest())) + '\n'

    def save(self, data):
        if self.path.is_symlink():
            raise OSError('Inventory must not be a symlink')
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix='.'+self.path.name)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            os.replace(name, self.path)
            directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(name).unlink(missing_ok=True)
