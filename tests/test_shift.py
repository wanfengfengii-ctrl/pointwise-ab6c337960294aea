from tests.support import ShiftCase


class ShiftTests(ShiftCase):
    def test_full_shift_uses_the_calculated_frozen_pattern(self):
        self.op('/initialize', {})
        draft = self.edit([[3, 1, 4], [0, 1, 0], [2, 1, 4]], cue='重拍')
        light = self.proof('light')
        heavy = self.proof('heavy', cue='重拍')
        second = self.proof('second', round_id='R2', cue='B')
        expected = [[0, 100, 0], [200, 200, 4]]
        self.assertEqual(heavy['pattern'], expected)
        self.freeze(draft['revision'], [light['proof_id'], heavy['proof_id'], second['proof_id']])
        missing_reply = self.controls('Z', drop_reply=True)
        self.assertEqual(missing_reply['status'], 'configured')
        sent = self.issue('Z', cue='重拍')
        self.assertEqual(sent['status'], 'pending')
        self.assertEqual(self.effects()[0]['pattern'], expected)
        self.assertEqual(self.close('C1')['status'], 'pending')
        last = self.issue('A1', round_id='R2', cue='B')
        self.assertEqual(last['receipt']['effect_seq'], 2)
        self.restart()
        first = self.lookup('Z')
        self.assertEqual(first['receipt']['pattern'], expected)
        signed = self.close('C1')
        self.assertEqual(signed['rows'], [first['receipt'], last['receipt']])
        self.restart()
        self.assertEqual(self.op('/read_close', close_id='C1'), signed)
        self.assertEqual([row['effect_seq'] for row in self.effects()], [1, 2])
