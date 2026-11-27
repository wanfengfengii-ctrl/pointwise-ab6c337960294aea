from tests.support import ShiftCase


class CloseoutTests(ShiftCase):
    def setUp(self):
        super().setUp()
        self.release_sample()

    def test_unconfirmed_order(self):
        self.controls('A', pause=True)
        self.issue('A')
        blocked = self.close('C1', ('R1',))
        self.assertEqual(blocked['status'], 'pending')
        self.assertEqual(blocked['pending_orders'], ['A'])
        self.assertIsNone(blocked['rows'])
        self.assert_http(404, self.op, '/read_close', close_id='C1')

    def test_mixed_orders(self):
        first = self.issue('Z01')['receipt']
        self.controls('A01', pause=True)
        self.issue('A01', round_id='R2', cue='B')
        blocked = self.close('C1')
        self.assertEqual(blocked['status'], 'pending')
        self.assertEqual(blocked['pending_orders'], ['A01'])
        self.assert_http(404, self.op, '/read_close', close_id='C1')
        self.assertEqual(self.close('only-first', ('R1',))['rows'], [first])
        self.controls('A01')
        second = self.issue('A01', round_id='R2', cue='B')['receipt']
        self.assertEqual(self.close('C1')['rows'], [first, second])

    def test_reopen_and_read(self):
        first = self.issue('Z01')['receipt']
        second = self.issue('A01', round_id='R2', cue='B')['receipt']
        signed = self.close('C1', ('R2', 'R1'))
        self.assertEqual(signed['status'], 'signed')
        self.assertEqual(signed['rows'], [first, second])
        self.restart()
        self.assertEqual(self.op('/read_close', close_id='C1'), signed)
        self.assertEqual(self.close('C1'), signed)

    def test_actual_order(self):
        self.issue('Z01', round_id='R2', cue='B')
        self.issue('A01')
        expected = [('Z01', 'R2', 'B', 1, [[0, 200, 2]]), ('A01', 'R1', 'A', 2, [[0, 200, 2]])]
        for snapshot in (self.close('C1'), self.op('/read_close', close_id='C1')):
            actual = [(r['order_id'], r['round_id'], r['cue'], r['effect_seq'], r['pattern']) for r in snapshot['rows']]
            self.assertEqual(actual, expected)

    def test_sealed_snapshot(self):
        self.issue('first')
        signed = self.close('C1', ('R1',))
        self.issue('later', cue='重拍')
        self.assertEqual(len(self.close('C2', ('R1',))['rows']), 2)
        self.assert_http(409, self.close, 'C1', ('R2',))
        self.restart()
        self.assertEqual(self.close('C1', ('R1',)), signed)
        self.assertEqual(self.op('/read_close', close_id='C1'), signed)

    def test_unknown_close(self):
        self.assert_http(404, self.op, '/read_close', close_id='absent')
        self.assert_http(404, self.close, 'absent', ('R9',))
        self.assert_http(404, self.op, '/read_close', close_id='absent')
