import json
from dataclasses import dataclass

from programme.cues import Conflict, cue_identity, identifier, integer
from programme.rounds import planned_cues
from proof.render import MillisecondSegment, parse_pattern, pattern_values
from proof.samples import verify_proof


@dataclass(frozen=True)
class FrozenCue:
    version: str
    revision: int
    round_id: str
    name: str
    proof_id: str
    profile_id: str
    pattern: tuple[MillisecondSegment, ...]

    @classmethod
    def from_dict(cls, data):
        round_id, name = cue_identity(data['round_id'], data['cue'])
        return cls(
            identifier(data['version'], 'version'), integer(data['revision'], 'revision', 1),
            round_id, name, identifier(data['proof_id'], 'proof_id'),
            identifier(data['profile_id'], 'profile_id'), parse_pattern(data['pattern']),
        )

    def as_dict(self):
        return {
            'version': self.version, 'revision': self.revision,
            'round_id': self.round_id, 'cue': self.name, 'proof_id': self.proof_id,
            'profile_id': self.profile_id, 'pattern': pattern_values(self.pattern),
        }


@dataclass(frozen=True)
class FrozenRelease:
    version: str
    revision: int
    cues: tuple[FrozenCue, ...]

    @property
    def round_ids(self):
        return tuple(dict.fromkeys(cue.round_id for cue in self.cues))

    def as_dict(self):
        return {
            'version': self.version, 'revision': self.revision,
            'round_ids': list(self.round_ids), 'cues': [cue.as_dict() for cue in self.cues],
        }


def initialize_releases(db):
    db.execute('''CREATE TABLE IF NOT EXISTS releases (
        version TEXT PRIMARY KEY REFERENCES revisions(version),
        revision INTEGER NOT NULL, cues TEXT NOT NULL
    )''')


def freeze(db, revisions, proofs, profile, version, stamp, proof_ids):
    snapshot = revisions.read_draft(version)
    if snapshot.frozen or snapshot.stamp != stamp:
        raise Conflict('revision is frozen or has changed')
    selected = {}
    for proof_id in proof_ids:
        sheet = proofs.read(proof_id)
        if sheet is None:
            raise Conflict(f'approved proof required: {proof_id}')
        key = cue_identity(sheet.round_id, sheet.cue)
        if key in selected:
            raise Conflict('a cue must have exactly one selected proof')
        selected[key] = sheet
    drafts = planned_cues(snapshot.rounds)
    if set(selected) != {cue_identity(cue.round_id, cue.name) for cue in drafts}:
        raise Conflict('selected proofs must cover exactly the planned cues')
    frozen = []
    for draft in drafts:
        sheet = selected[cue_identity(draft.round_id, draft.name)]
        verify_proof(sheet, snapshot, draft, profile)
        frozen.append(FrozenCue(
            version, stamp, draft.round_id, draft.name, sheet.proof_id,
            sheet.profile_id, sheet.pattern,
        ))
    revisions.seal(version, stamp)
    db.execute('INSERT INTO releases VALUES (?, ?, ?)', (
        version, stamp, json.dumps([cue.as_dict() for cue in frozen]),
    ))
    return FrozenRelease(version, stamp, tuple(frozen))


def read_release(db, version):
    row = db.execute('SELECT * FROM releases WHERE version = ?', (version,)).fetchone()
    if row is None:
        raise LookupError('frozen version not found')
    cues = tuple(FrozenCue.from_dict(item) for item in json.loads(row['cues']))
    return FrozenRelease(version, row['revision'], cues)


def resolve_frozen_cue(db, version, round_id, name):
    key = cue_identity(round_id, name)
    for cue in read_release(db, version).cues:
        if cue_identity(cue.round_id, cue.name) == key:
            return cue
    raise LookupError('frozen cue not found in round')
