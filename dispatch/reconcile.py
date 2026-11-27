from dispatch.delivery import DeviceUnavailable
from dispatch.receipts import Receipt
from programme.cues import identifier, integer
from programme.freeze import FrozenCue


def confirm_evidence(orders, receipts, order_id, evidence):
    if evidence is None:
        return None
    try:
        observed_order = identifier(evidence['order_id'], 'order_id')
        sequence = integer(evidence['effect_seq'], 'effect_seq', 1)
        slot = integer(evidence['slot'], 'slot', 1)
        frame = identifier(evidence['frame'], 'frame')
        source = FrozenCue.from_dict(evidence)
    except (KeyError, TypeError, ValueError):
        return None
    with orders.db:
        orders.db.execute('BEGIN IMMEDIATE')
        order = orders.require(order_id)
        if observed_order != order.order_id or source != order.source:
            return None
        if order.slot is not None and (slot, frame) != (order.slot, order.frame):
            return None
        if order.slot is None:
            orders.bind_delivery(order_id, slot, frame)
        return receipts.record_first(Receipt(order_id, source, sequence))


def lookup(orders, receipts, device, order_id):
    orders.require(order_id)
    fixed = receipts.read(order_id)
    if fixed is not None:
        return fixed
    try:
        evidence = device.read_result(order_id)
    except DeviceUnavailable:
        return receipts.read(order_id)
    return confirm_evidence(orders, receipts, order_id, evidence) or receipts.read(order_id)
