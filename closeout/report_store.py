import json
from dataclasses import dataclass

from closeout.reconcile import CloseoutLine
from dispatch.receipts import Receipt
from programme.freeze import FrozenCue


@dataclass(frozen=True)
class SessionReport:
    close_id: str
    version: str
    round_ids: tuple[str, ...]
    lines: tuple[CloseoutLine, ...]

    def as_dict(self):
        return {
            'status': 'signed', 'close_id': self.close_id, 'version': self.version,
            'round_ids': list(self.round_ids), 'rows': [line.as_dict() for line in self.lines],
        }


class ReportStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS close_reports (
            close_id TEXT PRIMARY KEY, version TEXT NOT NULL REFERENCES releases(version),
            round_ids TEXT NOT NULL
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS close_lines (
            close_id TEXT NOT NULL REFERENCES close_reports(close_id),
            position INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (close_id, position)
        )''')

    def save_signed(self, report):
        self.db.execute('INSERT INTO close_reports VALUES (?, ?, ?)', (
            report.close_id, report.version, json.dumps(report.round_ids),
        ))
        self.db.executemany('INSERT INTO close_lines VALUES (?, ?, ?)', (
            (report.close_id, position, json.dumps(line.as_dict()))
            for position, line in enumerate(report.lines)
        ))

    def read_signed(self, close_id):
        header = self.db.execute('SELECT * FROM close_reports WHERE close_id = ?', (close_id,)).fetchone()
        if header is None:
            return None
        rows = self.db.execute('SELECT payload FROM close_lines WHERE close_id = ? ORDER BY position', (
            close_id,
        ))
        lines = []
        for row in rows:
            payload = json.loads(row['payload'])
            receipt = Receipt(payload['order_id'], FrozenCue.from_dict(payload), payload['effect_seq'])
            lines.append(CloseoutLine(receipt))
        return SessionReport(close_id, header['version'], tuple(json.loads(header['round_ids'])), tuple(lines))
