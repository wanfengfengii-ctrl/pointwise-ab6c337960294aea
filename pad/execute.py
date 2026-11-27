from dataclasses import dataclass

from pad.journal import Effect


@dataclass(frozen=True)
class ExecutionOutcome:
    outcome: str
    effect: Effect | None = None

    def as_dict(self):
        return {
            'outcome': self.outcome,
            'effect': self.effect.as_dict() if self.effect is not None else None,
        }


def deliver(slots, journal, request, grant, *, paused=False):
    current = slots.check_eligibility(request, grant)
    if current is None:
        return ExecutionOutcome('invalid')
    if current.effect_seq is not None:
        effect = journal.by_sequence(current.effect_seq)
        if effect is None:
            raise RuntimeError('completed occupancy has no effect')
        return ExecutionOutcome('replayed', effect)
    if paused:
        return ExecutionOutcome('paused')
    effect = journal.append(
        current.request.order_id, current.request.source, current.grant.slot, current.grant.frame,
    )
    slots.mark_executed(current.grant, effect.effect_seq)
    return ExecutionOutcome('executed', effect)
