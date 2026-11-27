from urllib.request import ProxyHandler, Request, build_opener

from tests.support import ShiftCase


class HttpTests(ShiftCase):
    def test_operator_rejects_invalid_json_and_routes(self):
        request = Request(
            self.shift.operator_url + '/edit', data=b'{', method='POST',
            headers={'Content-Type': 'application/json'},
        )
        self.assert_http(400, build_opener(ProxyHandler({})).open, request, timeout=4)
        self.assert_http(400, self.op, '/edit', {'version': 'show'})
        self.assert_http(400, self.op, '/lookup')
        self.assert_http(404, self.op, '/no-such-route')
        self.assert_http(404, self.op, '/draft', version='show')

    def test_pad_validates_request_and_current_grant(self):
        self.release_sample()
        self.controls('Z', pause=True)
        pending = self.issue('Z')
        frame = self.frame(pending)
        wrong_pattern = {**frame, 'pattern': [[0, True, 2]]}
        self.assert_http(400, self.pad, '/deliver', wrong_pattern)
        different_pattern = {**frame, 'pattern': [[0, 200, 3]]}
        self.assertEqual(self.pad('/deliver', different_pattern)['outcome'], 'invalid')
        self.assertEqual(self.pad('/deliver', {**frame, 'frame': 'other'})['outcome'], 'invalid')
        self.assert_http(409, self.pad, '/reserve', different_pattern)
        self.assertEqual(self.pad('/reserve', frame)['grant'], pending['delivery'])
        self.assertEqual(self.slot()['order_id'], 'Z')
        self.assertEqual(self.effects(), [])
        self.controls('Z')
        self.assertEqual(self.issue('Z')['receipt']['effect_seq'], 1)

    def test_original_numbers_with_query_characters(self):
        self.release_sample()
        order_id = '触觉 + & / 1'
        confirmed = self.issue(order_id)
        self.assertEqual(self.lookup(order_id), confirmed)
        self.assertEqual(self.pad('/result', order_id=order_id)['effect']['order_id'], order_id)
