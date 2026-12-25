"""Schedule arithmetic against the test vectors in network_spec.md §2."""

from __future__ import annotations

import unittest

from harvest_node.genesis import Validator
from harvest_node.schedule import (
    Schedule,
    ScheduleError,
    ValidatorSetChange,
    slot_at,
)


def V(name: str, digit: str) -> Validator:
    return Validator(name=name, pubkey=digit * 64)


A = V("nh-a", "1")
B = V("nh-b", "2")
C = V("nh-c", "3")


def abc(epoch_len: int = 6) -> Schedule:
    return Schedule(epoch_len, [A, B, C])


class TestSlotArithmetic(unittest.TestCase):
    def test_slot_at_floors_milliseconds(self):
        self.assertEqual(slot_at(0, 5000), 0)
        self.assertEqual(slot_at(4999, 5000), 0)
        self.assertEqual(slot_at(5000, 5000), 1)
        self.assertEqual(slot_at(123456789000, 5000), 24691357)

    def test_slot_at_rejects_bad_input(self):
        with self.assertRaises(ScheduleError):
            slot_at(1, 0)
        with self.assertRaises(ScheduleError):
            slot_at(-1, 5000)

    def test_epoch_and_position_over_the_default_epoch_length(self):
        s = Schedule(60, [A, B, C])
        self.assertEqual((s.epoch_of(0), s.position_in_epoch(0)), (0, 0))
        self.assertEqual((s.epoch_of(59), s.position_in_epoch(59)), (0, 59))
        self.assertEqual((s.epoch_of(60), s.position_in_epoch(60)), (1, 0))
        self.assertEqual((s.epoch_of(3599), s.position_in_epoch(3599)), (59, 59))
        self.assertEqual(s.first_slot_of_epoch(1), 60)
        self.assertEqual(s.first_slot_of_epoch(0), 0)

    def test_negative_slot_is_rejected(self):
        s = abc()
        with self.assertRaises(ScheduleError):
            s.epoch_of(-1)
        with self.assertRaises(ScheduleError):
            s.leader(-1)


class TestSpecVectors(unittest.TestCase):
    """The two tables in network_spec.md §2.1, literally."""

    def test_round_robin_table(self):
        s = abc(6)
        self.assertEqual(s.leader(0), A)
        self.assertEqual(s.leader(1), B)
        self.assertEqual(s.leader(2), C)
        self.assertEqual(s.leader(3), A)
        self.assertEqual(s.leader(5), C)
        # slot 6 is epoch 1, position 0 -> V_1[0]; with no change V_1 is V_0.
        self.assertEqual(s.leader(6), A)

    def test_changed_set_takes_effect_at_the_epoch_boundary(self):
        s0 = abc(6)
        s1 = s0.with_change(ValidatorSetChange(effective_epoch=1, validators=(C, A, B)))
        self.assertEqual(s1.leader(6), C)
        self.assertEqual(s1.leader(7), A)
        self.assertEqual(s1.leader(8), B)
        self.assertEqual(s1.leader(9), C)

    def test_committing_a_change_never_rewrites_past_epochs(self):
        s0 = abc(6)
        before = [s0.leader(i) for i in range(6)]
        s1 = s0.with_change(ValidatorSetChange(effective_epoch=1, validators=(C, A, B)))
        self.assertEqual([s1.leader(i) for i in range(6)], before)
        # and the original schedule object is immutable
        self.assertEqual(s1.leader(6), C)
        self.assertEqual(s0.leader(6), A)

    def test_missed_slot_does_not_shift_the_schedule(self):
        # With V_1 = [C, A, B], slot 7's leader is A. If A is offline slot 7 is
        # empty and slot 8's leader is still B — the schedule is a function of
        # slot, never of how many blocks were produced.
        s = abc(6).with_change(ValidatorSetChange(effective_epoch=1, validators=(C, A, B)))
        self.assertEqual(s.leader(7), A)
        self.assertEqual(s.leader(8), B)
        self.assertEqual(s.leader(9), C)


class TestQuorum(unittest.TestCase):
    def test_quorum_is_strict_majority(self):
        expected = {1: 1, 2: 2, 3: 2, 4: 3, 5: 3, 6: 4, 7: 4, 10: 6}
        for n, q in expected.items():
            validators = [V(f"nh-{i}", f"{i:x}") for i in range(1, n + 1)]
            self.assertEqual(Schedule(60, validators).quorum(0), q, msg=f"n={n}")

    def test_quorum_uses_the_epochs_set(self):
        s = abc(6).with_change(
            ValidatorSetChange(
                effective_epoch=2,
                validators=(A, B, C, V("nh-d", "4")),
            )
        )
        self.assertEqual(s.quorum(1), 2)
        self.assertEqual(s.quorum(2), 3)


class TestValidatorSets(unittest.TestCase):
    def test_set_in_force_is_the_latest_change_at_or_before_the_epoch(self):
        s = abc(6)
        s = s.with_change(ValidatorSetChange(1, (C, A, B)))
        s = s.with_change(ValidatorSetChange(3, (B, C)))
        self.assertEqual(s.validators(0), (A, B, C))
        self.assertEqual(s.validators(1), (C, A, B))
        self.assertEqual(s.validators(2), (C, A, B))
        self.assertEqual(s.validators(3), (B, C))
        self.assertEqual(s.validators(100), (B, C))

    def test_leader_rotates_over_the_new_set_size(self):
        s = abc(6).with_change(ValidatorSetChange(1, (B, C)))
        # epoch 1 positions 0..5 over two validators
        self.assertEqual([s.leader(6 + i).name for i in range(6)], ["nh-b", "nh-c"] * 3)

    def test_rejects_degenerate_changes(self):
        s = abc(6)
        with self.assertRaises(ScheduleError):
            s.with_change(ValidatorSetChange(effective_epoch=0, validators=(C,)))
        with self.assertRaises(ScheduleError):
            s.with_change(ValidatorSetChange(effective_epoch=1, validators=()))
        with self.assertRaises(ScheduleError):
            s.with_change(ValidatorSetChange(effective_epoch=1, validators=(A, A)))

    def test_rejects_two_changes_for_one_boundary(self):
        s = abc(6).with_change(ValidatorSetChange(1, (C, A, B)))
        with self.assertRaises(ScheduleError):
            s.with_change(ValidatorSetChange(1, (B, C)))

    def test_rejects_bad_schedule_construction(self):
        with self.assertRaises(ScheduleError):
            Schedule(0, [A])
        with self.assertRaises(ScheduleError):
            Schedule(6, ())
        with self.assertRaises(ScheduleError):
            Schedule(6, [Validator(name="x", pubkey="zz" * 32)])


class TestDistribution(unittest.TestCase):
    def test_60_slots_over_7_validators(self):
        validators = [V(f"nh-{i}", f"{i:x}") for i in range(1, 8)]
        counts = Schedule(60, validators).epoch_leader_counts(0)
        self.assertEqual(list(counts.values()), [9, 9, 9, 9, 8, 8, 8])

    def test_60_slots_over_3_validators_even(self):
        counts = Schedule(60, [A, B, C]).epoch_leader_counts(0)
        self.assertEqual(list(counts.values()), [20, 20, 20])

    def test_is_leader_matches_leader(self):
        s = abc(6)
        self.assertTrue(s.is_leader(4, B.pubkey))
        self.assertFalse(s.is_leader(4, A.pubkey))


if __name__ == "__main__":
    unittest.main()
