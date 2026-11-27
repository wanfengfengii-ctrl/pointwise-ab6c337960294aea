import json
from dataclasses import dataclass

from programme.cues import Conflict, cue_identity
from proof.limits import check_device_limits
from proof.render import MillisecondSegment, parse_pattern, pattern_values, render_segments


@dataclass(frozen=True)
class ProofSheet:
    proof_id: str
    version: str
    revision: int
    round_id: str
    cue: str
    beat_ms: int
    profile_id: str
    pattern: tuple[MillisecondSegment, ...]

    def as_dict(self):
        return {
            'status': 'approved', 'proof_id': self.proof_id, 'version': self.version,
            'revision': self.revision, 'round_id': self.round_id, 'cue': self.cue,
            'beat_ms': self.beat_ms, 'profile_id': self.profile_id,
            'pattern': pattern_values(self.pattern),
        }


class ProofSheetStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS proofs (
            proof_id TEXT PRIMARY KEY, version TEXT NOT NULL REFERENCES revisions(version),
            revision INTEGER NOT NULL, round_id TEXT NOT NULL, cue TEXT NOT NULL,
            beat_ms INTEGER NOT NULL, profile_id TEXT NOT NULL, pattern TEXT NOT NULL
        )''')

    def save(self, sheet):
        existing = self.read(sheet.proof_id)
        if existing is not None:
            if existing != sheet:
                raise Conflict('proof_id already refers to another proof')
            return existing
        self.db.execute('INSERT INTO proofs VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (
            sheet.proof_id, sheet.version, sheet.revision, sheet.round_id, sheet.cue,
            sheet.beat_ms, sheet.profile_id, json.dumps(pattern_values(sheet.pattern)),
        ))
        return sheet

    def read(self, proof_id):
        row = self.db.execute('SELECT * FROM proofs WHERE proof_id = ?', (proof_id,)).fetchone()
        if row is None:
            return None
        return ProofSheet(
            row['proof_id'], row['version'], row['revision'], row['round_id'], row['cue'],
            row['beat_ms'], row['profile_id'], parse_pattern(json.loads(row['pattern'])),
        )


def preview(store, snapshot, round_id, name, beat_ms, profile, proof_id):
    cue = snapshot.find(round_id, name)
    pattern = render_segments(cue, beat_ms)
    check_device_limits(pattern, profile)
    return store.save(ProofSheet(
        proof_id, snapshot.version, snapshot.stamp, cue.round_id, cue.name,
        beat_ms, profile.profile_id, pattern,
    ))


def verify_proof(sheet, snapshot, draft, profile):
    if (sheet.version, sheet.revision) != (snapshot.version, snapshot.stamp):
        raise Conflict('proof was approved for a different revision')
    if cue_identity(sheet.round_id, sheet.cue) != cue_identity(draft.round_id, draft.name):
        raise Conflict('proof was approved for a different cue')
    if sheet.profile_id != profile.profile_id:
        raise Conflict('proof was approved for a different device profile')
