from tests.support import ShiftCase


class InitializationTests(ShiftCase):
    def test_seed_reentry(self):
        initial = self.op('/initialize', {})
        self.assertTrue(initial['initialized'])
        self.assertEqual(initial['draft']['revision'], 3)
        edited = self.edit([[0, 1, 5]])
        self.proof('saved')
        repeat = self.op('/initialize', {})
        self.assertFalse(repeat['initialized'])
        self.assertEqual(repeat['draft'], edited)
        self.restart()
        self.assertEqual(self.op('/initialize', {}), repeat)
        self.assertEqual(self.proof('saved')['pattern'], [[0, 100, 5]])
        self.assertEqual(self.effects(), [])

    def test_seed_preserves_an_existing_user_draft(self):
        user_draft = self.edit([[3, 1, 6]], round_id='user-round', cue='user-cue')
        self.assertEqual(self.op('/initialize', {})['draft'], user_draft)
        self.assertEqual(self.op('/draft', version='show'), user_draft)

    def test_initialize_preserves_live_and_signed_state(self):
        release = self.release_sample()
        first = self.issue('Z')
        signed = self.close('C1', ('R1',))
        self.restart()
        self.assertTrue(self.op('/initialize', {})['draft']['frozen'])
        self.assertEqual(self.op('/release', version='show'), release)
        self.assertEqual(self.lookup('Z'), first)
        self.assertEqual(self.slot()['effect']['effect_seq'], 1)
        self.assertEqual(self.op('/read_close', close_id='C1'), signed)
        self.assertEqual(len(self.effects()), 1)
        self.assertEqual(self.issue('Y', round_id='R2', cue='B')['receipt']['effect_seq'], 2)
