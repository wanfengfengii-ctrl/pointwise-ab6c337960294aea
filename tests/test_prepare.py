import json

from tests.support import ShiftCase


class ProofTests(ShiftCase):
    def test_adjacent_equal_segments(self):
        beats = [[1, 1, 2], [0, 1, 2]]
        draft = self.edit(beats)
        sheet = self.proof('P')
        expected = [[0, 200, 2]]
        self.assertEqual(sheet['pattern'], expected)
        release = self.freeze(draft['revision'], ['P'])
        frozen = release['cues'][0]['pattern']
        self.assertEqual(frozen, expected)
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 'v1', 'input': {'beats': beats, 'beat_ms': 100},
            'expected': expected, 'actual': sheet['pattern'],
            'downstream_expected': expected, 'downstream_actual': frozen,
            'code_paths': ['proof/render.py', 'proof/samples.py', 'programme/freeze.py'],
            'oracle': 'The half-open intervals [0,100) and [100,200) touch and have strength 2.',
        }))

    def test_keep_gap(self):
        draft = self.edit([[2, 1, 2], [0, 1, 2]])
        expected = [[0, 100, 2], [200, 100, 2]]
        self.assertEqual(self.proof('P')['pattern'], expected)
        self.assertEqual(self.freeze(draft['revision'], ['P'])['cues'][0]['pattern'], expected)
        self.assertEqual(self.issue('G')['receipt']['pattern'], expected)

    def test_units_and_silence(self):
        draft = self.edit([[3, 1, 6], [0, 1, 0], [1, 1, 0]])
        expected = [[0, 150, 0], [225, 75, 6]]
        self.assertEqual(self.proof('P', beat_ms=75)['pattern'], expected)
        self.freeze(draft['revision'], ['P'])
        self.assertEqual(self.issue('S')['receipt']['pattern'], expected)
        self.assertEqual(self.effects()[0]['pattern'], expected)

    def assert_unpublishable(self, beats, beat_ms=100):
        draft = self.edit(beats)
        self.assert_http(400, self.proof, 'P', beat_ms=beat_ms)
        self.assert_http(409, self.freeze, draft['revision'], ['P'])
        self.assert_http(404, self.op, '/release', version='show')

    def test_overlapping_segments(self):
        self.assert_unpublishable([[0, 2, 2], [1, 1, 3]])

    def test_empty_cue(self):
        self.assert_unpublishable([])

    def test_bad_value(self):
        cases = (
            ([[True, 1, 2]], 100), ([[0, False, 2]], 100), ([[0, 1, None]], 100),
            ([[0, 1, 2.0]], 100), ([[0, 1, 2]], True), ([[0, 1, 2]], 0),
            ([[-1, 1, 2]], 100), ([[0, 0, 2]], 100), ([[0, 1, 9]], 100),
            ([[0, 1, 2]], 40),
        )
        for beats, beat_ms in cases:
            with self.subTest(beats=beats, beat_ms=beat_ms):
                self.assert_unpublishable(beats, beat_ms)

    def test_after_merge_limits(self):
        self.assert_unpublishable([[0, 3, 2], [3, 3, 2]])

    def test_frozen_edit(self):
        draft = self.edit([[0, 1, 2]])
        self.proof('P')
        original = self.freeze(draft['revision'], ['P'])
        self.assert_http(409, self.edit, [[0, 1, 7]])
        self.assertEqual(self.op('/release', version='show'), original)
        self.assertEqual(self.issue('Z')['receipt']['pattern'], [[0, 100, 2]])

    def test_stale_proof(self):
        old = self.edit([[0, 1, 2]])
        self.proof('old')
        current = self.edit([[0, 1, 6]])
        self.assertEqual(current['revision'], old['revision'] + 1)
        self.assert_http(409, self.freeze, old['revision'], ['old'])
        self.assert_http(409, self.freeze, current['revision'], ['old'])
        self.proof('new')
        self.assertEqual(self.freeze(current['revision'], ['new'])['cues'][0]['pattern'], [[0, 100, 6]])

    def test_cue_identity(self):
        self.edit([[0, 1, 2]])
        draft = self.edit([[0, 1, 6]], round_id='R2')
        self.proof('one')
        self.proof('two', round_id='R2')
        self.assert_http(409, self.freeze, draft['revision'], ['one'])
        self.assert_http(409, self.freeze, draft['revision'], ['one', 'one', 'two'])
        release = self.freeze(draft['revision'], ['two', 'one'])
        self.assertEqual([(c['round_id'], c['cue']) for c in release['cues']], [('R1', 'A'), ('R2', 'A')])
        self.assertEqual(self.issue('X')['receipt']['pattern'], [[0, 100, 2]])
        self.assertEqual(self.issue('Y', round_id='R2')['receipt']['pattern'], [[0, 100, 6]])
