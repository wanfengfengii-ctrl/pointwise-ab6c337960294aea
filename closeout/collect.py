from dataclasses import dataclass

from dispatch.delivery import DeviceUnavailable
from dispatch.orders import Order
from dispatch.receipts import Receipt


@dataclass(frozen=True)
class CloseoutInputs:
    orders: tuple[Order, ...]
    receipts: dict[str, Receipt]
    effects: tuple[dict, ...] | None


def collect_rounds(orders, receipts, device, version, round_ids):
    selected_orders = orders.for_rounds(version, round_ids)
    selected_receipts = receipts.for_orders(order.order_id for order in selected_orders)
    sequences = {receipt.effect_seq for receipt in selected_receipts.values()}
    selected_rounds = set(round_ids)
    try:
        effects = tuple(
            effect for effect in device.read_effects()
            if effect['effect_seq'] in sequences
            or (effect.get('version') == version and effect.get('round_id') in selected_rounds)
        )
    except DeviceUnavailable:
        effects = None
    return CloseoutInputs(selected_orders, selected_receipts, effects)
