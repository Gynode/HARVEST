"""Short soak of an in-process cluster (the 24 h exit-gate soak itself is run separately)."""

from __future__ import annotations

import unittest

from harvest_node.soak import run_soak


class TestSoak(unittest.TestCase):
    def test_cluster_soak_with_continuous_transfers(self):
        summary = run_soak(
            seconds=0.0,
            slot_ms=100,
            validators=3,
            epoch_len=6,
            realtime=False,
            max_slots=15,
        )
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["slots"], 15)
        self.assertEqual(summary["blocks_finalised"], 15)
        self.assertEqual(summary["final_heights"], [15, 15, 15])
        self.assertEqual(summary["txs_submitted"], 15)
        self.assertEqual(summary["txs_included"], 15)
        self.assertEqual(summary["safety_violations"], [])
        self.assertTrue(summary["verify_chain_ok"])
        self.assertTrue(summary["supply_ok"])
        self.assertTrue(summary["all_nodes_agree"])

    def test_four_validators_soak(self):
        summary = run_soak(
            seconds=0.0, slot_ms=100, validators=4, epoch_len=8, realtime=False, max_slots=10
        )
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["blocks_finalised"], 10)


if __name__ == "__main__":
    unittest.main()
