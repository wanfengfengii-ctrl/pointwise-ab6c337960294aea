import json
from dataclasses import dataclass

from programme.freeze import FrozenCue
from proof.render import MillisecondSegment, parse_pattern, pattern_values


@dataclass(frozen=True)
class Effect:
    effect_seq: int
    slot: int
    pattern: tuple[MillisecondSegment, ...]
    order_id: str | None
    frame: str | None
    source: FrozenCue | None

    def as_dict(self):
        source = self.source.as_dict() if self.source is not None else {}
        return {
            **source, 'effect_seq': self.effect_seq, 'slot': self.slot,
            'order_id': self.order_id, 'frame': self.frame, 'pattern': pattern_values(self.pattern),
        }


class EffectJournal:
    _facts = '''SELECT effects.effect_seq, effects.slot, effects.pattern,
                       effect_origins.order_id, effect_origins.frame, effect_origins.source
                FROM effects LEFT JOIN effect_origins USING (effect_seq)'''

    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS effects (
            effect_seq INTEGER PRIMARY KEY AUTOINCREMENT, slot INTEGER NOT NULL, pattern TEXT NOT NULL
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS effect_origins (
            order_id TEXT PRIMARY KEY, effect_seq INTEGER NOT NULL UNIQUE REFERENCES effects(effect_seq),
            frame TEXT NOT NULL, source TEXT NOT NULL
        )''')

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        values = json.loads(row['pattern'])
        pattern = parse_pattern(values)
        source = None
        if row['source'] is not None:
            source = FrozenCue.from_dict({**json.loads(row['source']), 'pattern': values})
        return Effect(row['effect_seq'], row['slot'], pattern, row['order_id'], row['frame'], source)

    def append(self, order_id, source, slot, frame):
        origin = source.as_dict()
        pattern = origin.pop('pattern')
        insert = self.db.execute('INSERT INTO effects (slot, pattern) VALUES (?, ?)', (
            slot, json.dumps(pattern),
        ))
        sequence = insert.lastrowid
        self.db.execute('INSERT INTO effect_origins VALUES (?, ?, ?, ?)', (
            order_id, sequence, frame, json.dumps(origin),
        ))
        return Effect(sequence, slot, source.pattern, order_id, frame, source)

    def by_original(self, order_id):
        row = self.db.execute(self._facts + ' WHERE effect_origins.order_id = ?', (order_id,)).fetchone()
        return self._decode(row)

    def by_sequence(self, sequence):
        row = self.db.execute(self._facts + ' WHERE effects.effect_seq = ?', (sequence,)).fetchone()
        return self._decode(row)

    def list_ordered(self):
        rows = self.db.execute(self._facts + ' ORDER BY effects.effect_seq')
        return tuple(self._decode(row) for row in rows)
