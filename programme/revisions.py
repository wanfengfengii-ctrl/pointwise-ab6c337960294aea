import json
from dataclasses import dataclass

from programme.cues import Conflict, CueDraft, identifier
from programme.rounds import RoundPlan, assign_cue, planned_cues


@dataclass(frozen=True)
class RevisionSnapshot:
    version: str
    stamp: int
    frozen: bool
    rounds: tuple[RoundPlan, ...]

    def find(self, round_id, name):
        for plan in self.rounds:
            if plan.round_id == round_id:
                return plan.find(name)
        raise LookupError('round not found in draft')

    def as_dict(self):
        return {
            'version': self.version,
            'revision': self.stamp,
            'frozen': self.frozen,
            'cues': [cue.as_dict() for cue in planned_cues(self.rounds)],
        }


class RevisionStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS revisions (
            version TEXT PRIMARY KEY, stamp INTEGER NOT NULL,
            frozen INTEGER NOT NULL, cues TEXT NOT NULL
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS sample_initializations (
            version TEXT PRIMARY KEY REFERENCES revisions(version)
        )''')

    def read_draft(self, version):
        row = self.db.execute(
            'SELECT stamp, frozen, cues FROM revisions WHERE version = ?', (version,)
        ).fetchone()
        if row is None:
            raise LookupError('version not found')
        rounds = ()
        for cue in json.loads(row['cues']):
            rounds = assign_cue(rounds, CueDraft.from_dict(cue))
        return RevisionSnapshot(version, row['stamp'], bool(row['frozen']), rounds)

    def edit(self, version, cue):
        identifier(version, 'version')
        try:
            current = self.read_draft(version)
        except LookupError:
            current = RevisionSnapshot(version, 0, False, ())
        if current.frozen:
            raise Conflict('version is frozen')
        rounds = assign_cue(current.rounds, cue)
        cues = [item.as_dict() for item in planned_cues(rounds)]
        encoded = json.dumps(cues, sort_keys=True)
        if encoded == json.dumps(current.as_dict()['cues'], sort_keys=True):
            return current
        stamp = current.stamp + 1
        self.db.execute('''INSERT INTO revisions VALUES (?, ?, 0, ?)
            ON CONFLICT(version) DO UPDATE SET stamp = excluded.stamp, cues = excluded.cues''',
            (version, stamp, encoded),
        )
        return RevisionSnapshot(version, stamp, False, rounds)

    def seal(self, version, stamp):
        result = self.db.execute('''UPDATE revisions SET frozen = 1
            WHERE version = ? AND stamp = ? AND frozen = 0''', (version, stamp))
        if result.rowcount != 1:
            raise Conflict('revision is no longer editable at that stamp')

    def seed(self, version, cues):
        try:
            existing = self.read_draft(version)
        except LookupError:
            existing = None
        if existing is None:
            for cue in cues:
                self.edit(version, cue)
        self.db.execute(
            'INSERT OR IGNORE INTO sample_initializations VALUES (?)', (version,)
        )
        return self.read_draft(version), existing is None
