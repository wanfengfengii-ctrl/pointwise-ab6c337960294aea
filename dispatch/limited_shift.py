from dispatch.delivery import DeviceUnavailable
from dispatch.limited_orders import ensure_limited_order
from programme.cues import identifier, integer
from programme.freeze import FrozenCue

RECEIPT_FIELDS = (
    'order_id', 'effect_seq', 'version', 'revision', 'round_id', 'cue',
    'proof_id', 'profile_id', 'pattern',
)


def _tx(db, statement, values=()):
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(statement, values)


def _validate_evidence(evidence, order):
    if not isinstance(evidence, dict):
        return None
    try:
        if identifier(evidence['order_id'], 'order_id') != order.order_id:
            return None
        integer(evidence['effect_seq'], 'effect_seq', 1)
        source = FrozenCue.from_dict(evidence)
    except (KeyError, TypeError, ValueError):
        return None
    if source != order.source:
        return None
    receipt = {field: evidence[field] for field in RECEIPT_FIELDS}
    if receipt['order_id'] != order.order_id:
        return None
    return receipt


def _clear_binding(orders, order_id):
    _tx(
        orders.db,
        'UPDATE limited_orders SET slot = NULL, generation = NULL WHERE order_id = ?',
        (order_id,),
    )


def _register(orders, device, order):
    """Reserve an empty slot and register the original evidence request."""
    assignment = device.limited_assign()
    if assignment is None:
        return order
    slot, generation = assignment
    _tx(
        orders.db,
        'UPDATE limited_orders SET slot = ?, generation = ? WHERE order_id = ?',
        (slot, generation, order.order_id),
    )
    bound = orders.require(order.order_id)
    if not device.limited_register(bound):
        # The slot was taken between assign and register, or the generation
        # moved. Drop the binding and let a later call retry.
        _clear_binding(orders, order.order_id)
        return orders.require(order.order_id)
    return orders.require(order.order_id)


def _drive(orders, device, order, *, allow_vibration):
    """Advance one limited order as far as communication allows.

    Lookup calls pass ``allow_vibration=False``: evidence may be collected and
    slots released, but no new vibration is ever triggered.
    """
    if order.receipt is not None:
        # Evidence is durable at the operator; only the slot release may lag.
        if order.slot is not None:
            try:
                device.limited_release(order)
            except DeviceUnavailable:
                return order
            _clear_binding(orders, order.order_id)
            order = orders.require(order.order_id)
        return order

    if order.slot is None:
        if not allow_vibration:
            return order
        try:
            order = _register(orders, device, order)
        except DeviceUnavailable:
            return order
        if order.slot is None:
            return order

    if allow_vibration:
        try:
            outcome = device.limited_deliver(order)
        except DeviceUnavailable:
            return orders.require(order.order_id)
        if outcome['outcome'] == 'invalid':
            # The local grant no longer matches the现场; drop it and retry
            # from registration on a later call.
            _clear_binding(orders, order.order_id)
            return orders.require(order.order_id)

    try:
        evidence = device.limited_collect(order)
    except DeviceUnavailable:
        return orders.require(order.order_id)
    receipt = _validate_evidence(evidence, order)
    if receipt is None:
        return orders.require(order.order_id)
    order = orders.save_receipt(order.order_id, receipt)
    try:
        device.limited_release(order)
    except DeviceUnavailable:
        return order
    _clear_binding(orders, order.order_id)
    return orders.require(order.order_id)


def limited_issue(orders, device, order_id, version, round_id, cue, source_lookup):
    with orders.db:
        orders.db.execute('BEGIN IMMEDIATE')
        order = ensure_limited_order(
            orders, order_id, version, round_id, cue, source_lookup,
        )
    return _drive(orders, device, order, allow_vibration=True)


def limited_lookup(orders, device, order_id):
    order = orders.require(order_id)
    return _drive(orders, device, order, allow_vibration=False)
