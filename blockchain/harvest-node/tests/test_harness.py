"""Fault-injection suite over the in-process harness (M3 exit: every injected fault recovers)."""

from __future__ import annotations

import unittest

from harvest_node.blocks import header_hash, make_endorsement
from harvest_node.config import NodeConfig
from harvest_node.harness import make_cluster
from harvest_node.keys import generate_keypair
from harvest_node.ledger import genesis_state
from harvest_node.node import Node
from harvest_node.schedule import Schedule
from harvest_node.storage import Store
from harvest_node.tx import build_transfer
from harvest_node.genesis import genesis_hash
from tests.helpers import build_block


class HarnessBase(unittest.TestCase):
    def setUp(self):
        self.v = [generate_keypair() for _ in range(3)]
        self.trader = generate_keypair()
        self.bob = generate_keypair()
        self.c = make_cluster(
            self.v,
            slot_ms=200,
            epoch_len=12,
            allocations={self.trader.account_id: 100_000},
        )
        self.n0, self.n1, self.n2 = self.c.nodes

    def tearDown(self):
        self.c.close()

    def run_slots(self, start: int, end: int):
        for slot in range(start, end):
            self.c.tick_slot(slot)


class TestOfflineNodes(HarnessBase):
    def test_leader_offline_from_start_chain_keeps_finalising(self):
        self.c.network.set_offline(self.n0, True)
        self.run_slots(0, 9)
        # nh-1 leads slots 0, 3, 6 — those are missed; the others finalise (quorum nh-2 + nh-3)
        self.assertEqual(self.n1.head_height, 6)
        self.assertEqual(self.n2.head_height, 6)
        self.assertEqual(self.n0.head_height, 0)
        self.assertNotIn(self.v[0].pubkey_hex, {b["header"]["producer"] for b in self.n1.store.iter_blocks()})
        # nh-1 returns and catches up; the chain continues
        self.c.network.set_offline(self.n0, False)
        self.c.network.sync(self.n0)
        self.assertEqual(self.n0.head_height, 6)
        self.run_slots(9, 12)
        self.assertEqual(self.c.check_agreement(), [])
        self.assertEqual(len({n.head_height for n in self.c.nodes}), 1)
        self.assertFalse(any(n.halted for n in self.c.nodes))

    def test_handler_offline_for_k_slots_then_restarts_and_catches_up(self):
        self.run_slots(0, 2)  # heights 2
        self.c.network.set_offline(self.n2, True)
        self.run_slots(2, 7)  # slots 2..6: nh-3 leads 2 and 5 (missed); majority leads 3, 4, 6
        self.assertEqual(self.n0.head_height, 5)
        self.assertEqual(self.n1.head_height, 5)
        self.assertEqual(self.n2.head_height, 2)

        # restart nh-3 from its own store (process crash and restart)
        self.n2.store.close()
        self.c.network.nodes.remove(self.n2)
        config = NodeConfig(
            name="nh-3",
            data_dir="data/nh-3",
            listen="127.0.0.1:0",
            key_file="unused",
            peers=(),
            genesis_path="genesis.json",
            bridge_enabled=False,
            l1_source="node-to-client",
            l1_target="unused",
        )
        store = Store(self.c.root / "data" / "nh-3" / "chain.db")
        restarted = Node(config, self.c.genesis, self.v[2], store, now_ms=self.c.now(7))
        self.assertEqual(restarted.head_height, 2)
        self.c.nodes[2] = restarted
        self.c.network.attach(restarted, sync=False)
        self.n2 = restarted

        self.run_slots(7, 10)  # slot 7: nh-2 builds -> nh-3 catches up; slot 8: nh-3 leads
        self.assertEqual(self.n2.head_height, self.n0.head_height)
        self.assertEqual(self.n2.head_height, 8)
        self.assertEqual(self.c.check_agreement(), [])
        self.assertTrue(self.n2.store.verify_chain(self.c.genesis)["ok"])


class TestStalledHeight(unittest.TestCase):
    def test_stalled_candidate_is_reproposed_not_replaced(self):
        # Four validators (quorum 3). nh-3 and nh-4 are offline in slot 0, so nh-1's
        # candidate gathers only two endorsements and stalls. nh-3 returns before
        # slot 1: nh-2, the slot-1 leader, re-proposes the SAME candidate rather than
        # inventing a second block for height 1, and nh-3's endorsement finalises it.
        v = [generate_keypair() for _ in range(4)]
        c = make_cluster(v, slot_ms=200, epoch_len=12)
        n0, n1, n2, n3 = c.nodes
        try:
            c.network.set_offline(n2, True)
            c.network.set_offline(n3, True)
            c.tick_slot(0)  # nh-1 (leader) proposes; quorum 3 not reached
            self.assertEqual([n.head_height for n in c.nodes], [0, 0, 0, 0])
            self.assertEqual(len(n0.candidates), 1)
            self.assertEqual(len(n1.candidates), 1)
            first_hash = next(iter(n0.candidates))

            c.network.set_offline(n2, False)
            c.tick_slot(1)  # nh-2 leads slot 1 and re-proposes the stalled candidate
            self.assertEqual([n.head_height for n in c.nodes], [1, 1, 1, 0])
            self.assertEqual(len(n0.candidates), 0)  # no second candidate was created
            self.assertEqual(len(n1.candidates), 0)
            block = n0.store.get_block(1)
            self.assertEqual(header_hash(block["header"]), first_hash)
            self.assertEqual(block["header"]["slot"], 0)  # the original slot, not 1
            self.assertEqual(block["header"]["producer"], v[0].pubkey_hex)
            self.assertEqual(n0.state.state_root(), n1.state.state_root())
            self.assertEqual(n1.state.state_root(), n2.state.state_root())
            self.assertFalse(any(n.halted for n in c.nodes))
        finally:
            c.close()


class TestEquivocation(HarnessBase):
    def _conflict_block(self, *, slot: int, producer, parents_state, txs, endorsers=()):
        return build_block(
            self.c.genesis,
            parents_state,
            Schedule.from_genesis(self.c.genesis),
            parent_hash=genesis_hash(self.c.genesis),
            parent_height=0,
            slot=slot,
            producer=producer,
            txs=list(txs),
            endorsers=list(endorsers),
        )

    def test_equivocating_leader_is_recorded_in_state_and_refused(self):
        self.c.tick_slot(0)  # honest block 1 by nh-1 at slot 0
        self.assertEqual([n.head_height for n in self.c.nodes], [1, 1, 1])
        conflict = self._conflict_block(
            slot=0,
            producer=self.v[0],
            parents_state=genesis_state(self.c.genesis),
            txs=[build_transfer(self.trader, self.bob.account_id, 5, 1, 0)],
        )
        # deliver the second signed header (different hash, same height/slot/producer)
        self.c.network.inject(self.n0, {"type": "NewBlock", "block": conflict}, targets=[self.n1, self.n2])
        for node in (self.n1, self.n2):
            self.assertEqual(node._equivocators(), {self.v[0].pubkey_hex})
            self.assertFalse(node.halted)  # the conflicting block carries no certificate

        self.run_slots(1, 5)
        for node in self.c.nodes:
            self.assertIn(self.v[0].pubkey_hex, node.state.equivocators)
            self.assertFalse(node.halted)
        # nh-1 is refused as producer: its slot 3 produced nothing
        blocks = self.n0.store.iter_blocks()
        self.assertEqual([b["header"]["height"] for b in blocks], list(range(1, len(blocks) + 1)))
        self.assertNotIn(self.v[0].pubkey_hex, [b["header"]["producer"] for b in blocks[1:]])
        self.assertIn(self.v[0].pubkey_hex, self.n0.status()["equivocators"])
        self.assertEqual(self.c.check_agreement(), [])

    def test_evidence_is_carried_into_a_block_header(self):
        self.c.tick_slot(0)
        conflict = self._conflict_block(
            slot=0,
            producer=self.v[0],
            parents_state=genesis_state(self.c.genesis),
            txs=[build_transfer(self.trader, self.bob.account_id, 5, 1, 0)],
        )
        self.c.network.inject(self.n0, {"type": "NewBlock", "block": conflict}, targets=[self.n1, self.n2])
        self.c.tick_slot(1)
        block2 = self.n0.store.get_block(2)
        self.assertEqual(len(block2["header"]["evidence"]), 1)
        self.assertEqual(self.c.check_agreement(), [])


class TestSafetyFailure(HarnessBase):
    def test_two_conflicting_finalised_blocks_halt_the_node(self):
        self.c.tick_slot(0)  # finalised block 1
        self.assertEqual(self.n2.head_height, 1)
        # a second valid block at height 1 with its own 2-of-3 endorsement certificate
        conflict = build_block(
            self.c.genesis,
            genesis_state(self.c.genesis),
            Schedule.from_genesis(self.c.genesis),
            parent_hash=genesis_hash(self.c.genesis),
            parent_height=0,
            slot=0,
            producer=self.v[0],
            txs=[build_transfer(self.trader, self.bob.account_id, 5, 1, 0)],
            endorsers=[self.v[0], self.v[1]],
        )
        self.assertNotEqual(header_hash(conflict["header"]), header_hash(self.n2.store.get_block(1)["header"]))
        self.n2.handle_message({"type": "NewBlock", "block": conflict})
        self.assertTrue(self.n2.halted)
        self.assertIn("conflicting finalised", self.n2.halt_reason or "")
        # a halted node neither builds nor follows
        before = self.n2.head_height
        self.assertIsNone(self.n2.tick(self.c.now(4)))
        self.n2.handle_message({"type": "NewBlock", "block": self.n0.store.get_block(1)})
        self.assertEqual(self.n2.head_height, before)

    def test_conflicting_block_without_certificate_does_not_halt(self):
        self.c.tick_slot(0)
        conflict = build_block(
            self.c.genesis,
            genesis_state(self.c.genesis),
            Schedule.from_genesis(self.c.genesis),
            parent_hash=genesis_hash(self.c.genesis),
            parent_height=0,
            slot=0,
            producer=self.v[0],
            txs=[build_transfer(self.trader, self.bob.account_id, 5, 1, 0)],
            endorsers=[],
        )
        self.n2.handle_message({"type": "NewBlock", "block": conflict})
        self.assertFalse(self.n2.halted)
        self.assertIn(self.v[0].pubkey_hex, self.n2._equivocators())


class TestForgedMessages(HarnessBase):
    def test_forged_endorsement_and_bad_getblocks_are_ignored(self):
        self.c.tick_slot(0)
        block_hash = header_hash(self.n0.store.get_block(1)["header"])
        outsider = generate_keypair()
        forged = make_endorsement(block_hash, outsider.pubkey_hex, outsider.private_key)
        self.n1.handle_message({"type": "NewEndorsement", "block_hash": block_hash, "endorsement": forged})
        self.n1.handle_message({"type": "NewEndorsement", "block_hash": "zz", "endorsement": forged})
        self.assertEqual(self.n1.head_height, 1)
        reply = self.n1.handle_message({"type": "GetBlocks", "from_height": -1})
        self.assertIsNone(reply)
        reply = self.n1.handle_message({"type": "GetBlocks", "from_height": 1})
        self.assertEqual(reply["type"], "Blocks")
        self.assertEqual(len(reply["blocks"]), 1)
        self.assertEqual(self.c.check_agreement(), [])

    def test_evidence_from_a_non_leader_is_ignored(self):
        # two signed headers for (height 1, slot 0) by nh-2, who is not the slot-0 leader
        from harvest_node.blocks import make_evidence, sign_block, make_header

        h1 = make_header(
            self.c.genesis,
            height=1,
            slot=0,
            parent_hash=genesis_hash(self.c.genesis),
            producer=self.v[1].pubkey_hex,
            tx_ids=[],
            state_root="00" * 32,
        )
        h2 = dict(h1, tx_root="11" * 32)
        item = make_evidence(h1, sign_block(h1, self.v[1].private_key), h2, sign_block(h2, self.v[1].private_key))
        self.n0.handle_message({"type": "Evidence", "item": item})
        self.assertEqual(self.n0.evidence, [])
        self.assertEqual(self.n0._equivocators(), set())


if __name__ == "__main__":
    unittest.main()
