import json
from dataclasses import dataclass

from programme.freeze import FrozenCue


@dataclass(frozen=True)
class Receipt:
    order_id: str
    source: FrozenCue
    effect_seq: int

    def as_dict(self):
        return {'order_id': self.order_id, 'effect_seq': self.effect_seq, **self.source.as_dict()}


class ReceiptStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS receipts (
            order_id TEXT PRIMARY KEY REFERENCES orders(order_id),
            effect_seq INTEGER NOT NULL UNIQUE, source TEXT NOT NULL
        )''')

    @staticmethod
    def _decode(row):
        return Receipt(
            row['order_id'], FrozenCue.from_dict(json.loads(row['source'])), row['effect_seq'],
        )

    def record_first(self, receipt):
        self.db.execute('''INSERT INTO receipts VALUES (?, ?, ?) ON CONFLICT DO NOTHING''', (
            receipt.order_id, receipt.effect_seq, json.dumps(receipt.source.as_dict()),
        ))
        return self.read(receipt.order_id)

    def read(self, order_id):
        row = self.db.execute('SELECT * FROM receipts WHERE order_id = ?', (order_id,)).fetchone()
        return self._decode(row) if row is not None else None

    def for_orders(self, order_ids):
        selected = set(order_ids)
        if not selected:
            return {}
        rows = self.db.execute('SELECT * FROM receipts')
        return {row['order_id']: self._decode(row) for row in rows if row['order_id'] in selected}
