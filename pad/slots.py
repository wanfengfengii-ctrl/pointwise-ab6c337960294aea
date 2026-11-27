import hashlib
import json
from dataclasses import dataclass

from programme.cues import Conflict, identifier, integer
from programme.freeze import FrozenCue
from proof.limits import check_device_limits
from proof.render import merge_adjacent


@dataclass(frozen=True)
class PadRequest:
    order_id: str
    source: FrozenCue

    @classmethod
    def from_dict(cls, data, profile):
        request = cls(identifier(data['order_id'], 'order_id'), FrozenCue.from_dict(data))
        if request.source.profile_id != profile.profile_id:
            raise ValueError('profile_id does not match the pad')
        check_device_limits(request.source.pattern, profile)
        if merge_adjacent(request.source.pattern) != request.source.pattern:
            raise ValueError('pattern must use merged control segments')
        return request


@dataclass(frozen=True)
class SlotGrant:
    slot: int
    frame: str

    @classmethod
    def from_dict(cls, data):
        return cls(integer(data['slot'], 'slot', 1), identifier(data['frame'], 'frame'))

    def as_dict(self):
        return {'slot': self.slot, 'frame': self.frame}


@dataclass(frozen=True)
class Occupancy:
    grant: SlotGrant
    request: PadRequest
    effect_seq: int | None


class SlotStore:
    def __init__(self, db, profile, journal):
        self.db = db
        self.profile = profile
        self.journal = journal

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS slot_cursor (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1), next_index INTEGER NOT NULL
        )''')
        self.db.execute('INSERT OR IGNORE INTO slot_cursor VALUES (1, 0)')
        self.db.execute('''CREATE TABLE IF NOT EXISTS current_slots (
            slot INTEGER PRIMARY KEY, frame TEXT NOT NULL, order_id TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL, effect_seq INTEGER REFERENCES effects(effect_seq)
        )''')

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        return Occupancy(
            SlotGrant(row['slot'], row['frame']),
            PadRequest(row['order_id'], FrozenCue.from_dict(json.loads(row['source']))),
            row['effect_seq'],
        )

    def current(self, slot):
        return self._decode(self.db.execute(
            'SELECT * FROM current_slots WHERE slot = ?', (slot,)
        ).fetchone())

    def reserve(self, request):
        existing = self._decode(self.db.execute(
            'SELECT * FROM current_slots WHERE order_id = ?', (request.order_id,)
        ).fetchone())
        if existing is not None:
            if existing.request != request:
                raise Conflict('pad order_id already refers to another request')
            return existing.grant
        previous = self.journal.by_original(request.order_id)
        if previous is not None:
            if previous.source != request.source:
                raise Conflict('pad order_id already refers to another effect')
            return SlotGrant(previous.slot, previous.frame)
        index = self.db.execute('SELECT next_index FROM slot_cursor WHERE singleton = 1').fetchone()[0]
        cycle = self.profile.slot_cycle
        slot = cycle[index]
        current = self.current(slot)
        if current is not None:
            if current.effect_seq is None:
                return None
            proof = self.journal.by_original(current.request.order_id)
            if proof is None or proof.effect_seq != current.effect_seq:
                return None
        source = json.dumps(request.source.as_dict(), sort_keys=True)
        frame_data = json.dumps([slot, request.order_id, request.source.as_dict()], sort_keys=True)
        frame = hashlib.sha256(frame_data.encode('utf-8')).hexdigest()
        self.db.execute('''INSERT INTO current_slots VALUES (?, ?, ?, ?, NULL)
            ON CONFLICT(slot) DO UPDATE SET frame = excluded.frame, order_id = excluded.order_id,
                source = excluded.source, effect_seq = NULL''',
            (slot, frame, request.order_id, source),
        )
        self.db.execute('UPDATE slot_cursor SET next_index = ? WHERE singleton = 1', (
            (index + 1) % len(cycle),
        ))
        return SlotGrant(slot, frame)

    def check_eligibility(self, request, grant):
        current = self.current(grant.slot)
        if current is None or current.grant != grant or current.request != request:
            return None
        return current

    def mark_executed(self, grant, sequence):
        result = self.db.execute('''UPDATE current_slots SET effect_seq = ?
            WHERE slot = ? AND frame = ? AND effect_seq IS NULL''', (
            sequence, grant.slot, grant.frame,
        ))
        if result.rowcount != 1:
            raise RuntimeError('current occupancy changed within the device transaction')
