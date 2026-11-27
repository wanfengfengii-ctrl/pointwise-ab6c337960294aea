from dataclasses import dataclass

from dispatch.receipts import Receipt


@dataclass(frozen=True)
class CloseoutLine:
    receipt: Receipt

    def as_dict(self):
        return self.receipt.as_dict()


@dataclass(frozen=True)
class Reconciliation:
    lines: tuple[CloseoutLine, ...]
    pending_orders: tuple[str, ...]
    issues: tuple[str, ...]

    @property
    def ready(self):
        return not self.pending_orders and not self.issues


def reconcile_rounds(inputs):
    pending = tuple(order.order_id for order in inputs.orders if order.order_id not in inputs.receipts)
    if inputs.effects is None:
        return Reconciliation((), pending, ('device_unavailable',))
    if pending:
        return Reconciliation((), pending, ())
    by_sequence = {effect['effect_seq']: effect for effect in inputs.effects}
    used = set()
    issues = []
    lines = []
    for order in inputs.orders:
        receipt = inputs.receipts[order.order_id]
        sequence = receipt.effect_seq
        if sequence in used:
            issues.append(f'duplicate_effect:{sequence}')
            continue
        used.add(sequence)
        effect = by_sequence.get(sequence)
        if effect is None:
            issues.append(f'missing_effect:{order.order_id}')
            continue
        expected = receipt.as_dict()
        if order.source != receipt.source or any(effect.get(key) != value for key, value in expected.items()):
            issues.append(f'mismatched_effect:{order.order_id}')
            continue
        lines.append(CloseoutLine(receipt))
    for sequence in sorted(by_sequence.keys() - used):
        issues.append(f'unclaimed_effect:{sequence}')
    lines.sort(key=lambda line: line.receipt.effect_seq)
    return Reconciliation(tuple(lines), (), tuple(issues))
