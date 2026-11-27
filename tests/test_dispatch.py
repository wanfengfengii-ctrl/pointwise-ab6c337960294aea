from tests.support import ShiftCase


class DispatchTests(ShiftCase):
    def setUp(self):
        super().setUp()
        self.release_sample()

    def second(self, order_id='B'):
        return self.issue(order_id, round_id='R2', cue='B')

    def test_repeat_confirmed_order(self):
        original = self.issue('A')
        self.assertEqual(original['status'], 'confirmed')
        self.assertEqual(self.issue('A'), original)
        self.assertEqual(self.lookup('A'), original)
        self.assertEqual([effect['effect_seq'] for effect in self.effects()], [1])

    def test_pad_replay(self):
        original = self.issue('A')
        effect = self.effects()[0]
        again = self.pad('/deliver', self.frame(original))
        self.assertEqual(again, {'outcome': 'replayed', 'effect': effect})
        self.assertEqual(self.effects(), [effect])
        self.assertEqual(self.issue('A'), original)

    def test_unknown_order(self):
        self.assert_http(404, self.lookup, 'missing')
        self.assertEqual(self.effects(), [])

    def test_precommit_resume(self):
        self.controls('A', pause=True)
        order = self.issue('A')
        self.assertEqual(order['status'], 'pending')
        self.assertIsNotNone(order['delivery'])
        self.assertIsNone(self.lookup('A')['receipt'])
        self.assertIsNone(self.pad('/result', order_id='A')['effect'])
        self.assertEqual(self.effects(), [])
        busy = self.second()
        self.assertEqual(busy['status'], 'pending')
        self.assertIsNone(busy['delivery'])
        self.assertEqual(self.slot()['order_id'], 'A')
        self.restart()
        self.assertEqual(self.lookup('A'), order)
        resumed = self.issue('A')
        self.assertEqual(resumed['delivery'], order['delivery'])
        self.assertEqual(resumed['receipt']['effect_seq'], 1)
        self.assertEqual(self.second()['receipt']['effect_seq'], 2)

    def test_conflicting_order(self):
        original = self.issue('A')
        self.assert_http(409, self.issue, 'A', cue='重拍')
        self.assertEqual(self.lookup('A'), original)
        self.assertEqual(len(self.effects()), 1)

    def test_same_pattern_conflict(self):
        original = self.issue('A')
        self.assertEqual(original['receipt']['pattern'], [[0, 200, 2]])
        self.assert_http(409, self.second, 'A')
        self.assertEqual(self.lookup('A'), original)
        self.assertEqual(len(self.effects()), 1)

    def test_unknown_frozen_cue(self):
        self.assert_http(404, self.issue, 'wrong', cue='B')
        self.assert_http(404, self.issue, 'wrong', version='draft-only')
        self.assert_http(404, self.lookup, 'wrong')
        self.assertEqual(self.effects(), [])

    def test_second_round_reuses_slot(self):
        first = self.issue('A')
        second = self.second()
        self.assertEqual(first['delivery']['slot'], 1)
        self.assertEqual(second['delivery']['slot'], 1)
        self.assertNotEqual(first['delivery']['frame'], second['delivery']['frame'])
        self.assertEqual(first['receipt']['pattern'], second['receipt']['pattern'])
        self.assertEqual(first['receipt']['effect_seq'], 1)
        self.assertEqual(second['receipt']['effect_seq'], 2)
        self.assertEqual(self.slot()['effect']['order_id'], 'B')
        self.assertEqual(self.issue('A'), first)

    def test_lost_reply_at_rollover(self):
        self.controls('A', drop_reply=True)
        old = self.issue('A')
        old_frame = self.frame(old)
        self.assertEqual(old['status'], 'pending')
        self.assertIsNone(old['receipt'])
        self.assertEqual(self.effects()[0]['effect_seq'], 1)
        self.controls('B', pause=True)
        new = self.second()
        self.assertEqual(new['status'], 'pending')
        self.assertEqual(new['delivery']['slot'], old['delivery']['slot'])
        pending_slot = self.slot()
        self.assertEqual(pending_slot['order_id'], 'B')
        self.assertEqual(pending_slot['status'], 'pending')
        self.assertEqual(self.pad('/deliver', old_frame), {'outcome': 'invalid', 'effect': None})
        self.assertEqual(len(self.effects()), 1)
        self.assertEqual(self.slot(), pending_slot)
        self.controls('B', drop_reply=True)
        self.assertEqual(self.second()['status'], 'pending')
        completed_slot = self.slot()
        self.assertEqual(completed_slot['effect']['effect_seq'], 2)
        self.assertEqual(self.pad('/deliver', old_frame), {'outcome': 'invalid', 'effect': None})
        self.assertEqual(self.slot(), completed_slot)
        self.restart()
        self.assertEqual(self.slot(), completed_slot)
        old_effect = self.pad('/result', order_id='A')['effect']
        new_effect = self.pad('/result', order_id='B')['effect']
        self.assertEqual([old_effect, new_effect], self.effects())
        self.assertEqual([(e['order_id'], e['effect_seq'], e['round_id'], e['cue']) for e in self.effects()], [
            ('A', 1, 'R1', 'A'), ('B', 2, 'R2', 'B'),
        ])
        first = self.lookup('A')
        second = self.lookup('B')
        for order, sequence in ((first, 1), (second, 2)):
            self.assertEqual(order['status'], 'confirmed')
            self.assertEqual(order['receipt']['effect_seq'], sequence)
            self.assertEqual(order['receipt']['pattern'], [[0, 200, 2]])
            self.assertEqual(order['receipt']['order_id'], order['order_id'])
        self.assertEqual(self.issue('A'), first)
        self.assertEqual(self.second(), second)
        self.assertEqual(len(self.effects()), 2)
        report = self.close('C1')
        self.assertEqual(report['status'], 'signed')
        self.assertEqual(report['rows'], [first['receipt'], second['receipt']])

    def test_lost_reply_after_new_receipt_exists(self):
        self.controls('A', drop_reply=True)
        old = self.issue('A')
        self.assertEqual(old['status'], 'pending')
        self.assertEqual(self.second()['receipt']['effect_seq'], 2)
        self.restart()
        self.assertEqual(self.issue('A')['receipt']['effect_seq'], 1)
        self.assertEqual(len(self.effects()), 2)
