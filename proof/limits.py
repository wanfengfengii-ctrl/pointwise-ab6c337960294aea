class ProofError(ValueError):
    pass


def check_source_intervals(segments):
    if not segments:
        raise ProofError('empty cue')
    previous_end = 0
    for segment in segments:
        if segment.offset_ms < previous_end:
            raise ProofError('segments overlap or are out of order')
        previous_end = segment.end_ms


def check_device_limits(segments, profile):
    for segment in segments:
        if not 0 <= segment.strength <= profile.max_strength:
            raise ProofError('strength exceeds device limits')
        if not profile.min_segment_ms <= segment.duration_ms <= profile.max_segment_ms:
            raise ProofError('control segment duration exceeds device limits')
