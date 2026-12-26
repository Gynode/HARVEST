"""M3 consensus in a three-node in-process cluster (network_spec.md §3.1-3.2)."""

from __future__ import annotations

import unittest

from harvest_node.blocks import header_hash
from harvest_node.genesis import genesis_hash
from harvest_node.harness import make_cluster
from harvest_node.keys import generate_keypair
from harvest_node.ledger import genesis_state
from harvest_node.schedule import Schedule
from harvest_node.tx import (
    build_bridge_out,
    build_set_validators,
    build_transfer,
    make_tx,
)
from tests.helpers import build_block


def validator_docs(keys):
    return [{"name": f"nh-{i + 1}", "pubkey": kp.pubkey_hex} for i, kp in enumerate(keys)]


class ConsensusBase(unittest.TestCase):
    epoch_len = 12

    def setUp(self):
        self.v = [generate_keypair() for _ in range(3)]
        self.trader = generate_keypair()
        self.bob = generate_keypair()
        self.carol = generate_keypair()
        self.c = make_cluster(
            self.v,
            slot_ms=200,
            epoch_len=self.epoch_len,
            allocations={self.trader.account_id: 100_000},
        )
        self.n0, self.n1, self.n2 = self.c.nodes

    def tearDown(self):
        self.c.close()

    def run_slots(self, start: int, end: int):
        for slot in range(start, end):
            self.c.tick_slot(slot)


class TestThreeNodeFinality(ConsensusBase):
    def test_blocks_finalise_with_two_of_three_endorsements(self):
        tx = build_transfer(self.trader, self.bob.account_id, 100, 1, 0)
        self.n0.submit_tx(tx)
        self.run_slots(0, 6)
        self.assertEqual([n.head_height for n in self.c.nodes], [6, 6, 6])
        self.assertEqual(self.c.check_agreement(), [])
        for node in self.c.nodes:
            block = node.store.get_block(1)
            self.assertGreaterEqual(len(block["endorsements"]), 2)  # quorum 2 of 3
            self.assertEqual(
                len({e["validator"] for e in block["endorsements"]}), len(block["endorsements"])
            )
            self.assertEqual(node.state.balance(self.bob.account_id), 100)
            self.assertTrue(node.store.verify_chain(self.c.genesis)["ok"])
            self.assertFalse(node.halted)

    def test_endorsement_is_persisted_for_each_validator_once(self):
        self.run_slots(0, 2)
        parent = genesis_hash(self.c.genesis)
        for node in self.c.nodes:
            recorded = node.store.get_endorsement(parent)
            self.assertIsNotNone(recorded)
            self.assertEqual(recorded["block_hash"], header_hash(node.store.get_block(1)["header"]))
            self.assertEqual(recorded["validator"], node.kp.pubkey_hex)

    def test_a_missed_slot_never_stalls_the_chain(self):
        self.c.tick_slot(0)  # block 1 at slot 0 (leader nh-1)
        self.c.tick_slot(2)  # slot 1 missed; slot 2 leader nh-3 builds height 2
        self.assertEqual([n.head_height for n in self.c.nodes], [2, 2, 2])
        self.assertEqual(self.n0.store.get_block(2)["header"]["slot"], 2)
        self.assertEqual(self.c.check_agreement(), [])

    def test_gossiped_transaction_is_included_by_the_next_leader(self):
        self.c.tick_slot(0)
        tx = build_transfer(self.trader, self.bob.account_id, 250, 1, 0)
        self.n1.submit_tx(tx)
        self.assertIn(tx["id"], self.n2.mempool)
        self.assertIn(tx["id"], self.n0.mempool)
        self.c.tick_slot(1)
        self.assertEqual(self.n2.state.balance(self.bob.account_id), 250)
        self.assertEqual(self.c.check_agreement(), [])

    def test_duplicate_messages_are_idempotent(self):
        self.c.tick_slot(0)
        block = self.n0.store.get_block(1)
        before = [n.head_height for n in self.c.nodes]
        for node in (self.n1, self.n2):
            node.handle_message({"type": "NewBlock", "block": block})
            node.handle_message({"type": "NewBlock", "block": block})
            for endorsement in block["endorsements"]:
                node.handle_message(
                    {"type": "NewEndorsement", "block_hash": header_hash(block["header"]), "endorsement": endorsement}
                )
        self.assertEqual([n.head_height for n in self.c.nodes], before)
        self.assertEqual(self.c.check_agreement(), [])

    def test_duplicate_endorsement_from_one_validator_does_not_count_twice(self):
        self.c.tick_slot(0)
        block = self.n0.store.get_block(1)
        # A 4-validator-style attack shape can't happen here; just ensure re-sending is harmless
        endorsement = block["endorsements"][0]
        self.n2.handle_message(
            {"type": "NewEndorsement", "block_hash": header_hash(block["header"]), "endorsement": endorsement}
        )
        self.assertEqual(self.n2.head_height, 1)
        self.assertNotIn(header_hash(block["header"]), self.n2.candidates)


class TestValidatorSetChange(ConsensusBase):
    epoch_len = 4

    def test_rotated_set_takes_effect_at_the_epoch_boundary_and_chain_continues(self):
        rotated = validator_docs([self.v[2], self.v[0], self.v[1]])
        tx = build_set_validators([self.v[0], self.v[1]], rotated, 1)
        self.n0.submit_tx(tx)
        self.run_slots(0, 7)  # slots 0..3 epoch 0, 4..6 epoch 1
        self.assertEqual([n.head_height for n in self.c.nodes], [7, 7, 7])
        self.assertEqual(self.c.check_agreement(), [])
        for node in self.c.nodes:
            self.assertIsNone(node.state.pending)
            self.assertEqual([v.pubkey for v in node.schedule.validators(1)], [k.pubkey_hex for k in [self.v[2], self.v[0], self.v[1]]])
            self.assertTrue(node.store.verify_chain(self.c.genesis)["ok"])
        # Slot 4 (epoch 1, position 0): leader is V_1[0] = v[2] (nh-3)
        self.assertEqual(self.n0.store.get_block(5)["header"]["producer"], self.v[2].pubkey_hex)


class TestCatchUp(ConsensusBase):
    def test_lagging_node_catches_up_through_get_blocks(self):
        self.c.network.set_offline(self.n2, True)
        self.run_slots(0, 5)  # slots 0..4; slot 2 is led by the offline nh-3, so 4 blocks finalise
        self.assertEqual([self.n0.head_height, self.n1.head_height, self.n2.head_height], [4, 4, 0])
        self.c.network.set_offline(self.n2, False)
        # No manual sync: the next gossiped block is beyond nh-3's head, so it asks for blocks.
        self.run_slots(5, 8)  # slot 5 is nh-3's stale turn; slot 6 builds on the majority head
        self.assertEqual(self.n2.head_height, self.n0.head_height)
        self.assertEqual(self.n2.head_height, 6)
        self.assertEqual(self.c.check_agreement(), [])
        self.assertTrue(self.n2.store.verify_chain(self.c.genesis)["ok"])

    def test_partitioned_minority_halts_majority_continues_then_heals(self):
        self.run_slots(0, 2)  # heights 2
        self.c.network.partition([[self.n0, self.n1], [self.n2]])
        self.run_slots(2, 7)  # slots 2..6; the majority leads 3, 4, 6; slot 2 and 5 are nh-3's
        self.assertEqual(self.n0.head_height, 5)
        self.assertEqual(self.n1.head_height, 5)
        self.assertEqual(self.n2.head_height, 2)  # alone it can never reach quorum 2
        self.assertFalse(self.n0.halted or self.n1.halted or self.n2.halted)
        self.c.network.heal()
        self.c.network.sync(self.n2)
        self.assertEqual(self.n2.head_height, 5)
        self.run_slots(7, 10)
        self.assertEqual(self.c.check_agreement(), [])
        self.assertEqual(self.n2.head_height, 8)
        self.assertFalse(any(n.halted for n in self.c.nodes))


class TestClockSkew(ConsensusBase):
    def test_node_with_clock_ahead_two_slots_does_not_break_agreement(self):
        skew_ms = 2 * 200
        for slot in range(0, 12):
            now = slot * 200
            for i, node in enumerate(self.c.nodes):
                node.tick(now + (skew_ms if i == 2 else 0))
        heights = [n.head_height for n in self.c.nodes]
        self.assertEqual(len(set(heights)), 1, heights)
        self.assertGreaterEqual(heights[0], 6)
        self.assertEqual(self.c.check_agreement(), [])
        self.assertFalse(any(n.halted for n in self.c.nodes))


class TestInvalidInput(ConsensusBase):
    def test_forged_and_non_leader_blocks_are_ignored(self):
        # non-leader of slot 0 (v[1]) signs a well-formed block
        genesis = self.c.genesis
        wrong_leader = build_block(
            genesis,
            genesis_state(genesis),
            Schedule.from_genesis(genesis),
            parent_hash=genesis_hash(genesis),
            parent_height=0,
            slot=0,
            producer=self.v[1],
            endorsers=[],
        )
        self.c.network.inject(self.n1, {"type": "NewBlock", "block": wrong_leader})
        self.assertEqual([n.head_height for n in self.c.nodes], [0, 0, 0])
        self.assertEqual([len(n.candidates) for n in self.c.nodes], [0, 0, 0])

        # leader's signed block carrying a tampered transaction (amount changed, id unchanged)
        good_tx = build_transfer(self.trader, self.bob.account_id, 100, 1, 0)
        forged = build_block(
            genesis,
            genesis_state(genesis),
            Schedule.from_genesis(genesis),
            parent_hash=genesis_hash(genesis),
            parent_height=0,
            slot=0,
            producer=self.v[0],
            txs=[good_tx],
            endorsers=[],
        )
        forged["transactions"][0]["body"]["amount"] = 999
        self.c.network.inject(self.n0, {"type": "NewBlock", "block": forged})
        self.assertEqual([n.head_height for n in self.c.nodes], [0, 0, 0])
        self.assertEqual([len(n.candidates) for n in self.c.nodes], [0, 0, 0])

    def test_invalid_gossiped_transaction_is_not_admitted(self):
        good = build_transfer(self.trader, self.bob.account_id, 100, 1, 0)
        forged = {**good, "signatures": [{**good["signatures"][0], "signature": "00" * 64}]}
        self.n1.handle_message({"type": "NewTx", "tx": forged})
        self.assertEqual(self.n1.mempool, {})
        self.n1.handle_message({"type": "NewTx", "tx": {"type": "Transfer"}})
        self.assertEqual(self.n1.mempool, {})

    def test_stale_block_is_ignored(self):
        self.run_slots(0, 2)
        old = self.n0.store.get_block(1)
        self.n1.handle_message({"type": "NewBlock", "block": old})
        self.assertEqual(self.n1.head_height, 2)
        self.assertEqual(self.c.check_agreement(), [])

    def test_double_spend_race_applies_exactly_one_transaction(self):
        to_bob = build_transfer(self.trader, self.bob.account_id, 60_000, 1, 0)
        to_carol = build_transfer(self.trader, self.carol.account_id, 60_000, 1, 0)
        self.n0.submit_tx(to_bob)
        self.n1.submit_tx(to_carol)
        self.assertIn(to_carol["id"], self.n0.mempool)
        self.assertIn(to_bob["id"], self.n1.mempool)
        self.run_slots(0, 3)
        self.assertEqual(self.c.check_agreement(), [])
        for node in self.c.nodes:
            balances = (node.state.balance(self.bob.account_id), node.state.balance(self.carol.account_id))
            self.assertIn(balances, [(60_000, 0), (0, 60_000)])
            self.assertEqual(node.state.total_supply, 100_000)
            self.assertEqual(node.state.total_supply, sum(a["balance"] for a in node.state.accounts.values()))
            self.assertEqual(node.mempool, {})

    def test_bridge_out_receipt_finalises_in_cluster(self):
        self.c.tick_slot(0)
        burn = build_bridge_out(self.trader, 1_000, 1, 0)
        self.n2.submit_tx(burn)
        self.c.tick_slot(1)
        for node in self.c.nodes:
            receipts = node.store.get_receipts(self.trader.account_id)
            self.assertEqual(len(receipts), 1)
            self.assertEqual(receipts[0]["amount"], 1_000)
            self.assertEqual(node.state.total_supply, 99_000)
        self.assertEqual(self.c.check_agreement(), [])


if __name__ == "__main__":
    unittest.main()
