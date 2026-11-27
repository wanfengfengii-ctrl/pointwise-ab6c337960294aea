import json
import secrets
from dataclasses import dataclass

from programme.cues import Conflict
from programme.freeze import FrozenCue


@dataclass(frozen=True)
class LimitedOrder:
    order_id: str
    source: FrozenCue
    frame: str
    slot: int | None = None
    generation: int | None = None
    receipt: dict | None = None

    @property
    def identity(self):
        return self.source.version, self.source.round_id, self.source.name


class LimitedOrderStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS limited_orders (
            order_id TEXT PRIMARY KEY,
            version TEXT NOT NULL REFERENCES releases(version),
            round_id TEXT NOT NULL,
            source TEXT NOT NULL,
            frame TEXT NOT NULL UNIQUE,
            slot INTEGER,
            generation INTEGER,
            receipt TEXT,
            CHECK ((slot IS NULL) = (generation IS NULL))
        )''')
        self.db.execute(
            'CREATE INDEX IF NOT EXISTS limited_orders_by_round ON limited_orders(version, round_id)'
        )

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        return LimitedOrder(
            row['order_id'], FrozenCue.from_dict(json.loads(row['source'])), row['frame'],
            row['slot'], row['generation'],
            json.loads(row['receipt']) if row['receipt'] is not None else None,
        )

    def read(self, order_id):
        row = self.db.execute(
            'SELECT * FROM limited_orders WHERE order_id = ?', (order_id,)
        ).fetchone()
        return self._decode(row)

    def require(self, order_id):
        order = self.read(order_id)
        if order is None:
            raise LookupError('limited order not found')
        return order

    def add(self, order_id, source, frame):
        self.db.execute('''INSERT INTO limited_orders
            (order_id, version, round_id, source, frame)
            VALUES (?, ?, ?, ?, ?)''', (
                order_id, source.version, source.round_id,
                json.dumps(source.as_dict()), frame,
            ))
        return self.require(order_id)

    def bind_slot(self, order_id, slot, generation):
        self.db.execute(
            'UPDATE limited_orders SET slot = ?, generation = ? WHERE order_id = ?',
            (slot, generation, order_id),
        )
        return self.require(order_id)

    def save_receipt(self, order_id, receipt):
        existing = self.require(order_id)
        if existing.receipt is not None:
            return existing
        self.db.execute(
            'UPDATE limited_orders SET receipt = ? WHERE order_id = ?',
            (json.dumps(receipt), order_id),
        )
        return self.require(order_id)


def mint_frame():
    return 'lf-' + secrets.token_hex(16)


def limited_result(order):
    return {
        'order_id': order.order_id,
        'status': 'confirmed' if order.receipt is not None else 'pending',
        'receipt': order.receipt,
    }


def ensure_limited_order(store, order_id, version, round_id, name, source_lookup):
    existing = store.read(order_id)
    if existing is not None:
        if existing.identity != (version, round_id, name):
            raise Conflict('order_id already refers to different frozen parameters')
        return existing
    source = source_lookup(version, round_id, name)
    return store.add(order_id, source, mint_frame())
