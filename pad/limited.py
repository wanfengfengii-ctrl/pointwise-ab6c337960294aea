import json
from dataclasses import dataclass

from programme.cues import Conflict
from programme.freeze import FrozenCue
from pad.slots import PadRequest

LIMITED_SLOT_IDS = (1, 2)


@dataclass(frozen=True)
class LimitedOccupancy:
    slot: int
    generation: int
    status: str
    frame: str | None
    request: PadRequest | None
    effect_seq: int | None

    def effect(self):
        if self.effect_seq is None or self.request is None:
            return None
        evidence = self.request.source.as_dict()
        return {'order_id': self.request.order_id, 'effect_seq': self.effect_seq, **evidence}


class LimitedSlotStore:
    """Two fixed evidence slots plus a fixed amount of control state.

    Handed-over evidence is deleted together with the occupancy; the only
    durable facts outside the two slot rows are the next vibration sequence
    number and one generation counter per slot.
    """

    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS limited_control (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1), next_effect_seq INTEGER NOT NULL
        )''')
        self.db.execute('INSERT OR IGNORE INTO limited_control VALUES (1, 1)')
        self.db.execute('''CREATE TABLE IF NOT EXISTS limited_slots (
            slot INTEGER PRIMARY KEY,
            generation INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('empty', 'pending', 'executed')),
            frame TEXT, order_id TEXT UNIQUE, source TEXT, effect_seq INTEGER
        )''')
        for slot in LIMITED_SLOT_IDS:
            self.db.execute('''INSERT OR IGNORE INTO limited_slots
                (slot, generation, status, frame, order_id, source, effect_seq)
                VALUES (?, 0, 'empty', NULL, NULL, NULL, NULL)''', (slot,))

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        request = None
        if row['order_id'] is not None:
            request = PadRequest(
                row['order_id'], FrozenCue.from_dict(json.loads(row['source']))
            )
        return LimitedOccupancy(
            row['slot'], row['generation'], row['status'], row['frame'], request, row['effect_seq'],
        )

    def snapshot(self):
        rows = self.db.execute('SELECT * FROM limited_slots ORDER BY slot')
        return tuple(self._decode(row) for row in rows)

    def by_frame(self, frame):
        return self._decode(self.db.execute(
            'SELECT * FROM limited_slots WHERE frame = ?', (frame,)
        ).fetchone())

    def by_order(self, order_id):
        return self._decode(self.db.execute(
            'SELECT * FROM limited_slots WHERE order_id = ?', (order_id,)
        ).fetchone())

    def assign(self):
        """Pick an empty slot without changing any现场 state."""
        row = self.db.execute(
            "SELECT * FROM limited_slots WHERE status = 'empty' ORDER BY slot LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return row['slot'], row['generation']

    def register(self, request, slot, generation, frame):
        active = self.by_frame(frame)
        if active is not None:
            if active.request != request or active.slot != slot:
                raise Conflict('frame already binds a different limited occupancy')
            return active
        same_order = self.by_order(request.order_id)
        if same_order is not None:
            raise Conflict('pad order_id already refers to another limited request')
        target = self._decode(self.db.execute(
            'SELECT * FROM limited_slots WHERE slot = ?', (slot,)
        ).fetchone())
        if target is None or target.status != 'empty' or target.generation != generation:
            return None
        self.db.execute('''UPDATE limited_slots SET status = 'pending', frame = ?, order_id = ?,
            source = ?, effect_seq = NULL WHERE slot = ?''', (
            frame, request.order_id, json.dumps(request.source.as_dict(), sort_keys=True), slot,
        ))
        return self._decode(self.db.execute(
            'SELECT * FROM limited_slots WHERE slot = ?', (slot,)
        ).fetchone())

    def deliver(self, request, slot, frame, *, paused=False):
        current = self._occupancy(request, slot, frame)
        if current is None:
            return None, 'invalid'
        if current.status == 'executed':
            return current, 'replayed'
        if paused:
            return current, 'paused'
        sequence = self.db.execute(
            'SELECT next_effect_seq FROM limited_control WHERE singleton = 1'
        ).fetchone()[0]
        self.db.execute('UPDATE limited_control SET next_effect_seq = ? WHERE singleton = 1', (sequence + 1,))
        self.db.execute('''UPDATE limited_slots SET status = 'executed', effect_seq = ?
            WHERE slot = ? AND frame = ?''', (sequence, slot, frame))
        return self._decode(self.db.execute(
            'SELECT * FROM limited_slots WHERE slot = ?', (slot,)
        ).fetchone()), 'executed'

    def collect(self, slot, frame):
        current = self.by_frame(frame)
        if current is None or current.slot != slot or current.status == 'empty':
            raise LookupError('limited grant not found')
        return current

    def release(self, slot, frame):
        current = self.by_frame(frame)
        if current is None:
            return False
        if current.slot != slot:
            raise Conflict('limited frame is bound to another slot')
        self.db.execute('''UPDATE limited_slots SET status = 'empty', generation = generation + 1,
            frame = NULL, order_id = NULL, source = NULL, effect_seq = NULL WHERE slot = ?''', (slot,))
        return True

    def _occupancy(self, request, slot, frame):
        current = self.by_frame(frame)
        if current is None or current.slot != slot or current.request != request:
            return None
        return current


def limited_slot_view(occupancy):
    return {
        'slot': occupancy.slot, 'status': occupancy.status,
        'order_id': occupancy.request.order_id if occupancy.request is not None else None,
        'effect': occupancy.effect(),
    }
