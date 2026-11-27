from dataclasses import dataclass

from programme.cues import CueDraft, cue_identity


@dataclass(frozen=True)
class RoundPlan:
    round_id: str
    cues: tuple[CueDraft, ...]

    def find(self, name):
        identity = cue_identity(self.round_id, name)
        for cue in self.cues:
            if cue_identity(cue.round_id, cue.name) == identity:
                return cue
        raise LookupError('cue not found in round')


def assign_cue(rounds, cue):
    for index, plan in enumerate(rounds):
        if plan.round_id != cue.round_id:
            continue
        cues = list(plan.cues)
        for cue_index, old in enumerate(cues):
            if old.name == cue.name:
                cues[cue_index] = cue
                break
        else:
            cues.append(cue)
        updated = RoundPlan(plan.round_id, tuple(cues))
        return rounds[:index] + (updated,) + rounds[index + 1:]
    return rounds + (RoundPlan(cue.round_id, (cue,)),)


def planned_cues(rounds):
    return tuple(cue for plan in rounds for cue in plan.cues)
