import json
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from programme.cues import identifier, integer


class DeviceUnavailable(Exception):
    pass


def request_json(base_url, path, body=None, *, query=None):
    if query:
        path += '?' + urlencode(query)
    if body is None:
        request = Request(base_url + path, headers={'Accept': 'application/json'})
    else:
        request = Request(
            base_url + path, data=json.dumps(body).encode('utf-8'), method='POST',
            headers={'Accept': 'application/json', 'Content-Type': 'application/json'},
        )
    with build_opener(ProxyHandler({})).open(request, timeout=4) as response:
        return json.load(response)


class DeliveryClient:
    def __init__(self, base_url):
        self.base_url = base_url

    def _call(self, path, body=None, *, query=None):
        try:
            return request_json(self.base_url, path, body, query=query)
        except HTTPError as error:
            if error.code < 500:
                raise
            error.close()
            raise DeviceUnavailable('pad HTTP server failed') from error
        except (OSError, HTTPException, ValueError) as error:
            raise DeviceUnavailable('no readable pad reply') from error

    @staticmethod
    def _request(order):
        return {'order_id': order.order_id, **order.source.as_dict()}

    def reserve(self, order):
        result = self._call('/reserve', self._request(order))
        if result['status'] != 'reserved':
            return None
        grant = result['grant']
        return integer(grant['slot'], 'slot', 1), identifier(grant['frame'], 'frame')

    def deliver(self, order):
        return self._call('/deliver', {**self._request(order), **order.delivery()})

    def read_current_slot(self, slot):
        return self._call('/slot', query={'slot': slot})

    def read_result(self, order_id):
        return self._call('/result', query={'order_id': order_id})['effect']

    def read_effects(self):
        return self._call('/effects')['effects']


def submit_order(store, device, order):
    try:
        if order.slot is None:
            grant = device.reserve(order)
            if grant is None:
                return None
            with store.db:
                store.db.execute('BEGIN IMMEDIATE')
                order = store.bind_delivery(order.order_id, *grant)
        outcome = device.deliver(order)
    except DeviceUnavailable:
        return None
    if outcome['outcome'] in ('executed', 'replayed'):
        return outcome['effect']
    return None
