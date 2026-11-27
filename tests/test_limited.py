import json
from unittest.mock import patch

from tests.limited_fixture import RecordedLimitedPadClient
from tests.support import ShiftCase

class LimitedShiftCase(ShiftCase):
    def setUp(self):
        clients = []

        def record(base_url):
            client = RecordedLimitedPadClient(base_url)
            clients.append(client)
            return client

        with patch('dispatch.runtime.LimitedPadClient', new=record):
            super().setUp()
        self.probe, = clients
        self.release_sample()

    def limited(self, order_id, *, round_id='R1', cue='A'):
        return self.limited_issue(order_id, round_id=round_id, cue=cue)

    def slot_map(self):
        return {row['slot']: row for row in self.limited_slots()}

    def order_slot(self, order_id):
        matches = [row for row in self.limited_slots() if row['order_id'] == order_id]
        self.assertEqual(len(matches), 1)
        return matches[0]

    def replay_captured(self, path):
        calls = self.probe.calls(path)
        self.assertTrue(calls, f'no captured call for {path}')
        return tuple(call.replay(self.shift.pad_url) for call in calls)

    def call_for(self, path, order_id):
        calls = tuple(
            call for call in self.probe.calls(path)
            if json.loads(call.body_json)['order_id'] == order_id
        )
        self.assertEqual(len(calls), 1, f'expected one captured {path} for {order_id}')
        return calls[0]

    def assert_two_slots(self):
        slots = self.limited_slots()
        self.assertEqual([row['slot'] for row in slots], [1, 2])
        return slots


class LimitedBasicsTests(LimitedShiftCase):
    def test_two_fixed_slots_start_empty(self):
        slots = self.assert_two_slots()
        for row in slots:
            self.assertEqual(row['status'], 'empty')
            self.assertIsNone(row['order_id'])
            self.assertIsNone(row['effect'])

    def test_happy_path_confirms_and_releases(self):
        first = self.limited('A')
        self.assertEqual(first['status'], 'confirmed')
        self.assertEqual(first['receipt']['effect_seq'], 1)
        self.assertEqual(first['receipt']['pattern'], [[0, 200, 2]])
        second = self.limited('B', round_id='R2', cue='B')
        self.assertEqual(second['receipt']['effect_seq'], 2)
        for row in self.limited_slots():
            self.assertEqual(row['status'], 'empty')
        # Same order and parameters return the same first execution.
        self.assertEqual(self.limited('A'), first)
        self.assertEqual(self.limited_lookup('A'), first)

    def test_conflicting_parameters_rejected(self):
        original = self.limited('A')
        self.assert_http(409, self.limited, 'A', cue='重拍')
        self.assertEqual(self.limited_lookup('A'), original)

    def test_unknown_orders_and_cues(self):
        self.assert_http(404, self.limited_lookup, 'missing')
        self.assert_http(404, self.limited, 'wrong', cue='missing-cue')

    def test_lookup_never_vibrates(self):
        # An order that never reached the pad cannot be advanced by a lookup.
        self.probe.lose_next('/limited_assign', phase='before')
        issued = self.limited('A')
        self.assertEqual(issued['status'], 'pending')
        self.assertIsNone(issued['receipt'])
        looked = self.limited_lookup('A')
        self.assertEqual(looked['status'], 'pending')
        self.assertIsNone(looked['receipt'])
        self.assertEqual(self.slot_map()[1]['status'], 'empty')
        # A later issue drives the order normally.
        confirmed = self.limited('A')
        self.assertEqual(confirmed['receipt']['effect_seq'], 1)


class LimitedFullPadTests(LimitedShiftCase):
    def _occupy_both_slots(self):
        self.controls('A', pause=True)
        a = self.limited('A')
        self.assertEqual(a['status'], 'pending')
        self.controls('B', drop_reply=True)
        b = self.limited('B', round_id='R2', cue='B')
        self.assertEqual(b['status'], 'pending')
        slots = self.slot_map()
        self.assertEqual(slots[1]['status'], 'pending')
        self.assertEqual(slots[1]['order_id'], 'A')
        self.assertIsNone(slots[1]['effect'])
        self.assertEqual(slots[2]['status'], 'executed')
        self.assertEqual(slots[2]['order_id'], 'B')
        self.assertEqual(slots[2]['effect']['effect_seq'], 1)
        self.assertEqual(slots[2]['effect']['proof_id'], 'P3')
        self.assertEqual(slots[2]['effect']['pattern'], [[0, 200, 2]])
        return a, b

    def test_third_order_waits_when_full(self):
        self._occupy_both_slots()
        waiting = self.limited('C')
        self.assertEqual(waiting['status'], 'pending')
        self.assertIsNone(waiting['receipt'])
        slots = self.slot_map()
        self.assertEqual({row['order_id'] for row in slots.values()}, {'A', 'B'})

    def test_lookup_collects_evidence_and_frees_slot_without_vibration(self):
        _, b = self._occupy_both_slots()
        confirmed = self.limited_lookup('B')
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['receipt']['effect_seq'], 1)
        self.assertEqual(confirmed['receipt']['order_id'], 'B')
        slots = self.slot_map()
        self.assertEqual(slots[2]['status'], 'empty')
        self.assertIsNone(slots[2]['order_id'])
        self.assertIsNone(slots[2]['effect'])
        self.assertEqual(slots[1]['order_id'], 'A')
        # Repeated lookup stays idempotent and needs no pad.
        self.assertEqual(self.limited_lookup('B'), confirmed)

    def test_released_slot_taken_by_waiting_order(self):
        self._occupy_both_slots()
        waiting = self.limited('C')
        self.assertEqual(waiting['status'], 'pending')
        self.limited_lookup('B')
        resumed = self.limited('C')
        self.assertEqual(resumed['status'], 'confirmed')
        self.assertEqual(resumed['receipt']['effect_seq'], 2)
        slots = self.slot_map()
        self.assertEqual(slots[2]['status'], 'empty')
        self.assertEqual(slots[1]['order_id'], 'A')
        self.assertEqual(slots[1]['status'], 'pending')

    def test_reopen_keeps_both_occupancies(self):
        self._occupy_both_slots()
        self.restart()
        slots = self.slot_map()
        self.assertEqual(slots[1]['status'], 'pending')
        self.assertEqual(slots[1]['order_id'], 'A')
        self.assertEqual(slots[2]['status'], 'executed')
        self.assertEqual(slots[2]['effect']['effect_seq'], 1)
        pending = self.limited_lookup('A')
        self.assertEqual(pending['status'], 'pending')

    def test_operator_reopen_with_pad_offline_reclaims_confirmed_evidence(self):
        self._occupy_both_slots()
        confirmed = self.limited_lookup('B')
        self.shift.stop_pad()
        self.shift.stop_operator()
        # Reopen the operator while the pad remains offline. Its stored
        # receipt can be reclaimed without any device call.
        self.shift.start_operator()
        reclaimed = self.limited_lookup('B')
        self.assertEqual(reclaimed, confirmed)
        self.assertEqual(self.limited_issue('B', round_id='R2', cue='B'), confirmed)
        # A new order while the pad is down degrades to pending, never a 5xx.
        offline = self.limited('D')
        self.assertEqual(offline['status'], 'pending')
        self.assertIsNone(offline['receipt'])
        self.shift.start_pad()
        resumed = self.limited('D')
        self.assertEqual(resumed['receipt']['effect_seq'], 2)


class LimitedReplayTests(LimitedShiftCase):
    def _paused_a_and_executed_b(self):
        """A stays paused in slot 1; B executes in slot 2 with full capture."""
        self.controls('A', pause=True)
        self.limited('A')
        self.limited('B', round_id='R2', cue='B')
        return self.slot_map()

    def _call_for(self, path, order_id):
        return self.call_for(path, order_id)

    def test_old_registration_does_not_occupy_while_other_slot_runs(self):
        self._paused_a_and_executed_b()
        register_b = self._call_for('/limited_register', 'B')
        b_slot_no = json.loads(register_b.body_json)['slot']
        # C takes the slot B has already handed back, and pauses before
        # vibrating so its occupancy is observable.
        self.controls('C', pause=True)
        c = self.limited('C')
        self.assertEqual(c['status'], 'pending')
        occupied = self.slot_map()
        self.assertEqual(occupied[b_slot_no]['order_id'], 'C')
        self.assertEqual(occupied[b_slot_no]['status'], 'pending')
        # Replaying B's captured registration changes nothing.
        self.assertEqual(register_b.replay(self.shift.pad_url)['status'], 'busy')
        self.assertEqual(self.slot_map(), occupied)
        # C still completes normally afterwards.
        self.controls('C')
        self.assertEqual(self.limited('C')['receipt']['effect_seq'], 2)

    def test_old_execution_and_release_are_ignored(self):
        self._paused_a_and_executed_b()
        deliver_b = self._call_for('/limited_deliver', 'B')
        release_b = self._call_for('/limited_release', 'B')
        self.controls('C', pause=True)
        self.limited('C')
        occupied = self.slot_map()
        self.assertEqual(deliver_b.replay(self.shift.pad_url)['outcome'], 'invalid')
        self.assertEqual(release_b.replay(self.shift.pad_url)['status'], 'unknown')
        self.assertEqual(self.slot_map(), occupied)

    def test_replay_after_slot_emptied_again_still_rejected(self):
        self._paused_a_and_executed_b()
        register_b = self._call_for('/limited_register', 'B')
        deliver_b = self._call_for('/limited_deliver', 'B')
        collect_b = self._call_for('/limited_collect', 'B')
        release_b = self._call_for('/limited_release', 'B')
        self.limited('C')
        self.assertEqual(self.limited_lookup('C')['status'], 'confirmed')
        empty_slots = self.limited_slots()
        self.assertEqual(register_b.replay(self.shift.pad_url)['status'], 'busy')
        self.assertEqual(deliver_b.replay(self.shift.pad_url)['outcome'], 'invalid')
        self.assertEqual(collect_b.replay(self.shift.pad_url)['effect'], None)
        self.assertEqual(release_b.replay(self.shift.pad_url)['status'], 'unknown')
        self.assertEqual(self.limited_slots(), empty_slots)
        # B can never re-occupy a slot through its old messages.
        self.assertEqual(register_b.replay(self.shift.pad_url)['status'], 'busy')

    def test_original_frame_still_executes_paused_order(self):
        self.controls('A', pause=True)
        self.limited('A')
        self.limited('B', round_id='R2', cue='B')
        a_register = self._call_for('/limited_register', 'A')
        self.controls('A')
        result = a_register.replay(self.shift.pad_url)
        self.assertEqual(result['status'], 'reserved')
        # Re-issue (not lookup) drives the still-valid original frame to its
        # first and only vibration.
        confirmed = self.limited('A')
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['receipt']['effect_seq'], 2)
        self.assertEqual(confirmed['receipt']['round_id'], 'R1')
        self.assertEqual(confirmed['receipt']['cue'], 'A')
        self.assertEqual(confirmed['receipt']['proof_id'], 'P1')

    def test_effect_order_is_b_c_then_a(self):
        self.controls('A', pause=True)
        self.limited('A')
        self.controls('B', drop_reply=True)
        self.limited('B', round_id='R2', cue='B')
        self.assertEqual(self.limited_lookup('B')['receipt']['effect_seq'], 1)
        c = self.limited('C')
        self.assertEqual(c['receipt']['effect_seq'], 2)
        self.controls('A')
        a = self.limited('A')
        self.assertEqual(a['status'], 'confirmed')
        self.assertEqual(a['receipt']['effect_seq'], 3)
        order = [
            (self.limited_lookup(name)['receipt']['order_id'],
             self.limited_lookup(name)['receipt']['effect_seq'])
            for name in ('B', 'C', 'A')
        ]
        self.assertEqual(order, [('B', 1), ('C', 2), ('A', 3)])
        for name, round_id, cue, proof in (
            ('B', 'R2', 'B', 'P3'), ('C', 'R1', 'A', 'P1'), ('A', 'R1', 'A', 'P1'),
        ):
            receipt = self.limited_lookup(name)['receipt']
            self.assertEqual((receipt['round_id'], receipt['cue'], receipt['proof_id']),
                             (round_id, cue, proof))
            self.assertEqual(receipt['pattern'], [[0, 200, 2]])
        # All evidence has been handed over: no per-order facts remain on the pad.
        for row in self.limited_slots():
            self.assertEqual(row['status'], 'empty')
            self.assertIsNone(row['order_id'])
            self.assertIsNone(row['effect'])
        # The ordinary effect journal is untouched by limited traffic.
        self.assertEqual(self.effects(), [])


class LimitedLossResumeTests(LimitedShiftCase):
    def test_collect_reply_withheld_then_reclaimed_by_lookup(self):
        self.probe.lose_next('/limited_collect', phase='after')
        issued = self.limited('A')
        self.assertEqual(issued['status'], 'pending')
        slot = self.slot_map()[1]
        self.assertEqual(slot['status'], 'executed')
        self.assertEqual(slot['effect']['effect_seq'], 1)
        confirmed = self.limited_lookup('A')
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['receipt']['effect_seq'], 1)
        self.assertEqual(self.slot_map()[1]['status'], 'empty')

    def test_release_request_withheld_then_completed_by_reissue(self):
        # The operator has a durable receipt but the release never reaches
        # the pad, so the evidence must stay parked in its slot.
        self.probe.lose_next('/limited_release', phase='before')
        issued = self.limited('A')
        self.assertEqual(issued['status'], 'confirmed')
        self.assertEqual(issued['receipt']['effect_seq'], 1)
        self.assertEqual(self.order_slot('A')['status'], 'executed')
        # A lookup must not vibrate; it only retries the pending release.
        self.assertEqual(self.limited_lookup('A'), issued)
        self.assertTrue(all(row['status'] == 'empty' for row in self.limited_slots()))
        # Reissue keeps returning the identical first receipt.
        self.assertEqual(self.limited('A'), issued)

    def test_release_reply_lost_after_pad_commit(self):
        # When the reply is dropped after the pad committed the release, the
        # slot is already empty; the local binding simply clears on retry.
        self.probe.lose_next('/limited_release', phase='after')
        issued = self.limited('A')
        self.assertEqual(issued['status'], 'confirmed')
        self.assertTrue(all(row['status'] == 'empty' for row in self.limited_slots()))
        again = self.limited('A')
        self.assertEqual(again, issued)

    def test_deliver_reply_lost_remains_single_vibration(self):
        self.controls('B', drop_reply=True)
        first = self.limited('B', round_id='R2', cue='B')
        self.assertEqual(first['status'], 'pending')
        # The operator did not get the delivery reply, so it could neither
        # collect nor release; the evidence stays parked in B's slot.
        slot = self.order_slot('B')
        self.assertEqual(slot['status'], 'executed')
        self.assertEqual(slot['effect']['effect_seq'], 1)
        confirmed = self.limited_lookup('B')
        self.assertEqual(confirmed['receipt']['effect_seq'], 1)
        # Replaying the captured delivery cannot vibrate twice: the frame was
        # retired when the slot was released.
        deliver = self.call_for('/limited_deliver', 'B')
        self.assertEqual(deliver.replay(self.shift.pad_url)['outcome'], 'invalid')
        self.assertEqual(self.limited_lookup('B')['receipt']['effect_seq'], 1)

    def test_full_pad_resume_after_communication_restored(self):
        self.controls('A', pause=True)
        self.limited('A')
        self.controls('B', drop_reply=True)
        self.limited('B', round_id='R2', cue='B')
        self.assertEqual(self.limited('C')['status'], 'pending')
        self.limited_lookup('B')
        c = self.limited('C')
        self.assertEqual(c['receipt']['effect_seq'], 2)
        self.controls('A')
        self.assertEqual(self.limited('A')['receipt']['effect_seq'], 3)


class LimitedPadStorageTests(LimitedShiftCase):
    def test_only_two_slot_rows_and_fixed_control_state(self):
        self.controls('A', pause=True)
        self.limited('A')
        self.controls('B', pause=True)
        self.limited('B', round_id='R2', cue='B')
        self.controls('A')
        self.controls('B')
        self.limited('A')
        self.limited('B', round_id='R2', cue='B')
        self.limited('C')
        self.limited('C')
        import sqlite3

        db = sqlite3.connect(self.shift.data_dir / 'pad.sqlite3')
        try:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM limited_slots').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM limited_control').fetchone()[0], 1)
            rows = db.execute(
                "SELECT slot, status, frame, order_id, source, effect_seq FROM limited_slots ORDER BY slot"
            ).fetchall()
            for row in rows:
                self.assertEqual(row[1], 'empty')
                self.assertIsNone(row[2])
                self.assertIsNone(row[3])
                self.assertIsNone(row[4])
                self.assertIsNone(row[5])
            # No limited table carries per-order history.
            tables = {name for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )}
            limited_tables = {name for name in tables if name.startswith('limited_')}
            self.assertEqual(limited_tables, {'limited_slots', 'limited_control'})
        finally:
            db.close()

    def test_controls_clear_on_reopen(self):
        self.controls('A', pause=True)
        self.limited('A')
        self.restart()
        # The pad-side pause was in-memory and is gone after reopen.
        resumed = self.limited('A')
        self.assertEqual(resumed['status'], 'confirmed')
        self.assertEqual(resumed['receipt']['effect_seq'], 1)


class LimitedAndOrdinaryCoexistenceTests(LimitedShiftCase):
    def test_ordinary_orders_closeout_and_sequences_are_independent(self):
        # Ordinary flow still uses the single short-number slot and journal.
        ordinary = self.issue('Z01')
        self.assertEqual(ordinary['status'], 'confirmed')
        self.assertEqual(ordinary['receipt']['effect_seq'], 1)
        ordinary_b = self.issue('A01', round_id='R2', cue='B')
        self.assertEqual(ordinary_b['receipt']['effect_seq'], 2)

        # Limited traffic starts its own sequence at 1.
        limited = self.limited('A')
        self.assertEqual(limited['receipt']['effect_seq'], 1)

        # The ordinary journal only knows ordinary effects.
        ordinary_effects = self.effects()
        self.assertEqual([row['order_id'] for row in ordinary_effects], ['Z01', 'A01'])

        # Ordinary closeout still signs only ordinary orders.
        signed = self.close('C1')
        self.assertEqual(signed['status'], 'signed')
        self.assertEqual([row['order_id'] for row in signed['rows']], ['Z01', 'A01'])

        # Limited slots are a separate two-slot surface.
        self.assertEqual([row['slot'] for row in self.limited_slots()], [1, 2])
        self.assertTrue(all(row['status'] == 'empty' for row in self.limited_slots()))

        # A limited order id and an ordinary order id may share a name space
        # without colliding.
        self.assertEqual(self.limited_lookup('A')['status'], 'confirmed')

    def test_limited_404_and_409_never_touch_ordinary_state(self):
        before = self.effects()
        self.assert_http(404, self.limited_lookup, 'ghost')
        self.assert_http(404, self.limited, 'ghost', cue='missing')
        self.limited('A')
        self.assert_http(409, self.limited, 'A', cue='重拍')
        self.assertEqual(self.effects(), before)


if __name__ == '__main__':
    import unittest

    unittest.main()
