def read_current_slot(slots, journal, slot):
    current = slots.current(slot)
    if current is None:
        return {'status': 'empty', 'slot': slot, 'order_id': None, 'frame': None, 'effect': None}
    effect = None
    if current.effect_seq is not None:
        committed = journal.by_sequence(current.effect_seq)
        if committed is None:
            raise RuntimeError('completed occupancy has no effect')
        effect = committed.as_dict()
    return {
        'status': 'executed' if effect is not None else 'pending',
        **current.grant.as_dict(), 'order_id': current.request.order_id, 'effect': effect,
    }


def read_original_result(journal, order_id):
    effect = journal.by_original(order_id)
    return {'effect': effect.as_dict() if effect is not None else None}


def read_effects(journal):
    return {'effects': [effect.as_dict() for effect in journal.list_ordered()]}
