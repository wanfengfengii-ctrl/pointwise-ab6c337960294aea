from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from unittest import TestCase

from dispatch.delivery import DeliveryClient, request_json
from dispatch.runtime import ShiftRuntime


class ShiftCase(TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='tactile-test-')
        self.addCleanup(directory.cleanup)
        self.shift = ShiftRuntime(directory.name)
        self.addCleanup(self.shift.stop)
        self.shift.start()

    def restart(self):
        self.shift.stop()
        self.shift.start()

    def op(self, path, body=None, **query):
        return request_json(self.shift.operator_url, path, body, query=query)

    def pad(self, path, body=None, **query):
        return request_json(self.shift.pad_url, path, body, query=query)

    def assert_http(self, expected, call, *args, **kwargs):
        with self.assertRaises(HTTPError) as caught:
            call(*args, **kwargs)
        with caught.exception as error:
            self.assertEqual(error.code, expected)
            self.assertEqual(error.headers.get_content_type(), 'application/json')

    def edit(self, beats, *, version='show', round_id='R1', cue='A'):
        return self.op('/edit', {'version': version, 'round_id': round_id, 'cue': cue, 'beats': beats})

    def proof(self, proof_id, *, version='show', round_id='R1', cue='A', beat_ms=100):
        return self.op('/preview', {
            'version': version, 'round_id': round_id, 'cue': cue, 'beat_ms': beat_ms,
            'proof_id': proof_id, 'profile_id': 'mat-v1',
        })

    def freeze(self, revision, proof_ids, *, version='show'):
        return self.op('/freeze', {'version': version, 'revision': revision, 'proof_ids': proof_ids})

    def release_sample(self):
        draft = self.op('/initialize', {})['draft']
        ids = []
        for index, cue in enumerate(draft['cues'], 1):
            sheet = self.proof(f'P{index}', round_id=cue['round_id'], cue=cue['cue'])
            ids.append(sheet['proof_id'])
        return self.freeze(draft['revision'], ids)

    def issue(self, order_id, *, version='show', round_id='R1', cue='A'):
        return self.op('/issue', {'order_id': order_id, 'version': version, 'round_id': round_id, 'cue': cue})

    def lookup(self, order_id):
        return self.op('/lookup', order_id=order_id)

    def controls(self, order_id, *, pause=False, drop_reply=False):
        return self.pad('/controls', {'order_id': order_id, 'pause': pause, 'drop_reply': drop_reply})

    def slot(self, slot=1):
        return DeliveryClient(self.shift.pad_url).read_current_slot(slot)

    def effects(self):
        return self.pad('/effects')['effects']

    def close(self, close_id, rounds=('R1', 'R2'), *, version='show'):
        return self.op('/close', {'close_id': close_id, 'version': version, 'round_ids': list(rounds)})

    def limited_issue(self, order_id, *, version='show', round_id='R1', cue='A'):
        return self.op('/limited_issue', {
            'order_id': order_id, 'version': version, 'round_id': round_id, 'cue': cue,
        })

    def limited_lookup(self, order_id):
        return self.op('/limited_lookup', order_id=order_id)

    def limited_slots(self):
        return self.pad('/limited_slots')['slots']

    @staticmethod
    def frame(order):
        return {'order_id': order['order_id'], **order['source'], **order['delivery']}
