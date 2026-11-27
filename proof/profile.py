from dataclasses import dataclass

from programme.cues import identifier, integer


@dataclass(frozen=True)
class DeviceProfile:
    profile_id: str
    max_strength: int
    min_segment_ms: int
    max_segment_ms: int
    slot_cycle: tuple[int, ...]


def load_profile(data):
    profile_id = identifier(data['profile_id'], 'profile_id')
    max_strength = integer(data['max_strength'], 'max_strength', 1)
    minimum = integer(data['min_segment_ms'], 'min_segment_ms', 1)
    maximum = integer(data['max_segment_ms'], 'max_segment_ms', minimum)
    raw_cycle = data['slot_cycle']
    if not isinstance(raw_cycle, list) or not raw_cycle:
        raise ValueError('slot_cycle must be a nonempty array')
    cycle = tuple(integer(slot, 'slot', 1) for slot in raw_cycle)
    if len(set(cycle)) != len(cycle):
        raise ValueError('slot_cycle contains duplicate short numbers')
    return DeviceProfile(profile_id, max_strength, minimum, maximum, cycle)
