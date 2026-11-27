from dataclasses import dataclass


class Conflict(Exception):
    pass


def identifier(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{field} must be a nonblank string')
    return value


def integer(value, field, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f'{field} must be an integer >= {minimum}')
    return value


def cue_identity(round_id, name):
    return identifier(round_id, 'round_id'), identifier(name, 'cue')


@dataclass(frozen=True)
class BeatSegment:
    start: object
    count: object
    strength: object

    @classmethod
    def from_values(cls, values):
        if not isinstance(values, list) or len(values) != 3:
            raise ValueError('a beat must be [start, count, strength]')
        return cls(*values)

    def as_values(self):
        return [self.start, self.count, self.strength]


@dataclass(frozen=True)
class CueDraft:
    round_id: str
    name: str
    beats: tuple[BeatSegment, ...]

    @classmethod
    def from_dict(cls, data):
        round_id, name = cue_identity(data['round_id'], data['cue'])
        beats = data['beats']
        if not isinstance(beats, list):
            raise ValueError('beats must be an array')
        return cls(round_id, name, tuple(BeatSegment.from_values(row) for row in beats))

    def as_dict(self):
        return {
            'round_id': self.round_id,
            'cue': self.name,
            'beats': [beat.as_values() for beat in self.beats],
        }
