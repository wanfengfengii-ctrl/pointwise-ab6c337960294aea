from dispatch.delivery import DeliveryClient


class LimitedPadClient(DeliveryClient):
    def _limited_body(self, order):
        return {
            'order_id': order.order_id, 'frame': order.frame, **order.source.as_dict(),
        }

    def limited_assign(self):
        result = self._call('/limited_assign', {})
        if result['status'] != 'assigned':
            return None
        return result['slot'], result['generation']

    def limited_register(self, order):
        body = {
            **self._limited_body(order), 'slot': order.slot, 'generation': order.generation,
        }
        result = self._call('/limited_register', body)
        return result['status'] == 'reserved'

    def limited_deliver(self, order):
        return self._call('/limited_deliver', {**self._limited_body(order), 'slot': order.slot})

    def limited_collect(self, order):
        return self._call('/limited_collect', {**self._limited_body(order), 'slot': order.slot})['effect']

    def limited_release(self, order):
        return self._call('/limited_release', {**self._limited_body(order), 'slot': order.slot})
