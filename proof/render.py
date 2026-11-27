from dataclasses import dataclass

from programme.cues import integer
from proof.limits import check_source_intervals


@dataclass(frozen=True)
class MillisecondSegment:
    offset_ms: int
    duration_ms: int
    strength: int

    @property
    def end_ms(self):
        return self.offset_ms + self.duration_ms


def render_segments(cue, beat_ms):
    integer(beat_ms, 'beat_ms', 1)
    converted = []
    for beat in cue.beats:
        offset = integer(beat.start, 'start') * beat_ms
        duration = integer(beat.count, 'count', 1) * beat_ms
        strength = integer(beat.strength, 'strength')
        converted.append(MillisecondSegment(offset, duration, strength))
    converted.sort(key=lambda segment: segment.offset_ms)
    check_source_intervals(converted)
    return merge_adjacent(converted)


def merge_adjacent(segments):
    merged = []
    for segment in segments:
        if merged:
            previous = merged[-1]
            if previous.end_ms == segment.offset_ms and previous.strength == segment.strength:
                merged[-1] = MillisecondSegment(
                    previous.offset_ms, previous.duration_ms + segment.duration_ms,
                    previous.strength,
                )
                continue
        merged.append(segment)
    return tuple(merged)


def pattern_values(segments):
    return [[row.offset_ms, row.duration_ms, row.strength] for row in segments]


def parse_pattern(values):
    if not isinstance(values, list):
        raise ValueError('pattern must be an array')
    segments = []
    for row in values:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError('pattern rows must be [offset_ms, duration_ms, strength]')
        offset, duration, strength = row
        segments.append(MillisecondSegment(
            integer(offset, 'offset_ms'), integer(duration, 'duration_ms', 1),
            integer(strength, 'strength'),
        ))
    check_source_intervals(segments)
    return tuple(segments)
