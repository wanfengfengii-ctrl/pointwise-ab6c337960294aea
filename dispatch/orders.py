import json
from dataclasses import dataclass

from programme.cues import Conflict
from programme.freeze import FrozenCue, resolve_frozen_cue


@dataclass(frozen=True)
class Order:
    order_id: str
    source: FrozenCue
    slot: int | None = None
    frame: str | None = None

    @property
    def identity(self):
        return self.source.version, self.source.round_id, self.source.name

    def delivery(self):
        if self.slot is None:
            return None
        return {'slot': self.slot, 'frame': self.frame}


class OrderStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY, version TEXT NOT NULL REFERENCES releases(version),
            round_id TEXT NOT NULL, source TEXT NOT NULL, slot INTEGER, frame TEXT,
            CHECK ((slot IS NULL) = (frame IS NULL))
        )''')
        self.db.execute('CREATE INDEX IF NOT EXISTS orders_by_round ON orders(version, round_id)')

    @staticmethod
    def _decode(row):
        return Order(
            row['order_id'], FrozenCue.from_dict(json.loads(row['source'])),
            row['slot'], row['frame'],
        )

    def read(self, order_id):
        row = self.db.execute('SELECT * FROM orders WHERE order_id = ?', (order_id,)).fetchone()
        return self._decode(row) if row is not None else None

    def require(self, order_id):
        order = self.read(order_id)
        if order is None:
            raise LookupError('order not found')
        return order

    def add(self, order):
        self.db.execute('''INSERT INTO orders (order_id, version, round_id, source)
            VALUES (?, ?, ?, ?)''', (
            order.order_id, order.source.version, order.source.round_id,
            json.dumps(order.source.as_dict()),
        ))
        return order

    def for_rounds(self, version, round_ids):
        selected = set(round_ids)
        rows = self.db.execute('SELECT * FROM orders WHERE version = ? ORDER BY order_id', (version,))
        return tuple(self._decode(row) for row in rows if row['round_id'] in selected)

    def bind_delivery(self, order_id, slot, frame):
        order = self.require(order_id)
        if order.slot is not None:
            if (order.slot, order.frame) != (slot, frame):
                raise Conflict('order already has a different device grant')
            return order
        self.db.execute('UPDATE orders SET slot = ?, frame = ? WHERE order_id = ?', (
            slot, frame, order_id,
        ))
        return self.require(order_id)


def issue(store, order_id, version, round_id, name):
    existing = store.read(order_id)
    if existing is not None:
        if existing.identity != (version, round_id, name):
            raise Conflict('order_id already refers to different frozen parameters')
        return existing
    source = resolve_frozen_cue(store.db, version, round_id, name)
    return store.add(Order(order_id, source))
