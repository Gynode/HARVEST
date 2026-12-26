"""Block validation: producer, endorsements, finality, evidence, epoch boundaries (spec §3)."""

from __future__ import annotations

import copy
import unittest

from harvest_node.blocks import (
    header_hash,
    make_evidence,
    make_header,
    sign_block,
    validate_evidence,
)
from harvest_node.genesis import genesis_hash
from harvest_node.ledger import LedgerError, genesis_state, validate_block
from harvest_node.schedule import Schedule
from harvest_node.tx import build_bridge_in, build_set_validators, build_transfer
from tests.helpers import FakeBridgeView, build_block, genesis_for, keys, validators_json


class BlocksBase(unittest.TestCase):
    def setUp(self):
        self.v = keys(3)  # nh-1, nh-2, nh-3
        self.a, self.b, self.c = self.v
        self.trader = keys(1)[0]
        self.genesis = genesis_for(
            self.v,
            allocations={self.trader.account_id: 1_000},
            min_fee=2,
            epoch_len=6,
        )
        self.schedule = Schedule.from_genesis(self.genesis)
        self.state = genesis_state(self.genesis)
        self.ghash = genesis_hash(self.genesis)

    def make(self, slot, producer, txs=None, endorsers=None, **kw):
        return build_block(
            self.genesis,
            kw.pop("state", self.state),
            kw.pop("schedule", self.schedule),
            parent_hash=kw.pop("parent_hash", self.ghash),
            parent_height=kw.pop("parent_height", 0),
            slot=slot,
            producer=producer,
            txs=txs or [],
            endorsers=[self.a, self.b] if endorsers is None else endorsers,
            **kw,
        )

    def check(self, block, state=None, schedule=None, **kw):
        return validate_block(
            state or self.state,
            schedule or self.schedule,
            self.genesis,
            block,
            parent_hash=kw.pop("parent_hash", self.ghash),
            parent_height=kw.pop("parent_height", 0),
            **kw,
        )


class TestBlockValidity(BlocksBase):
    def test_valid_block_with_quorum_finalises(self):
        tx = build_transfer(self.trader, self.b.account_id, 100, 2, 0)
        block = self.make(0, self.a, [tx])
        res = self.check(block)
        self.assertEqual(res.block_hash, header_hash(block["header"]))
        self.assertEqual(res.state.state_root(), block["header"]["state_root"])
        self.assertEqual(res.state.balance(self.b.account_id), 100)
        self.assertEqual(res.state.balance(self.trader.account_id), 898)
        # the caller's state was not mutated
        self.assertEqual(self.state.balance(self.b.account_id), 0)

    def test_candidate_without_endorsements_validates_as_candidate(self):
        block = self.make(0, self.a, endorsers=[])
        with self.assertRaises(LedgerError):
            self.check(block)  # certificate required by default
        res = self.check(block, require_certificate=False)
        self.assertEqual(res.block_hash, header_hash(block["header"]))

    def test_one_endorsement_is_not_quorum(self):
        block = self.make(0, self.a, endorsers=[self.a])
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("finality certificate", str(ctx.exception))

    def test_duplicate_endorsement_does_not_count_twice(self):
        block = self.make(0, self.a, endorsers=[self.a, self.a])
        with self.assertRaises(LedgerError):
            self.check(block)

    def test_endorsement_by_non_validator_rejected(self):
        outsider = keys(1)[0]
        block = self.make(0, self.a, endorsers=[self.a, outsider])
        with self.assertRaises(LedgerError):
            self.check(block)

    def test_tampered_endorsement_rejected(self):
        block = self.make(0, self.a, endorsers=[self.a, self.b])
        sig = block["endorsements"][1]["signature"]
        block["endorsements"][1]["signature"] = ("0" if sig[0] != "0" else "1") + sig[1:]
        with self.assertRaises(LedgerError):
            self.check(block)

    def test_tampered_producer_signature_rejected(self):
        block = self.make(0, self.a)
        block["producer_signature"] = sign_block(block["header"], self.b.private_key)
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("producer_signature", str(ctx.exception))

    def test_non_leader_producer_rejected(self):
        # slot 0's leader is nh-1 (a); b may not produce it
        block = build_block(
            self.genesis,
            self.state,
            self.schedule,
            parent_hash=self.ghash,
            parent_height=0,
            slot=0,
            producer=self.b,
            endorsers=[self.a, self.b],
        )
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("not the leader", str(ctx.exception))

    def test_wrong_parent_or_height_rejected(self):
        block = self.make(0, self.a)
        with self.assertRaises(LedgerError):
            self.check(block, parent_hash="ff" * 32)
        with self.assertRaises(LedgerError):
            self.check(block, parent_height=5)

    def test_tampered_tx_root_rejected(self):
        block = self.make(0, self.a)
        block["header"]["tx_root"] = "11" * 32
        block["producer_signature"] = sign_block(block["header"], self.a.private_key)
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("tx_root", str(ctx.exception))

    def test_tampered_state_root_rejected(self):
        block = self.make(0, self.a)
        block["header"]["state_root"] = "22" * 32
        block["producer_signature"] = sign_block(block["header"], self.a.private_key)
        bhash = header_hash(block["header"])
        from harvest_node.blocks import make_endorsement

        block["endorsements"] = [
            make_endorsement(bhash, kp.pubkey_hex, kp.private_key) for kp in (self.a, self.b)
        ]
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("state_root", str(ctx.exception))

    def test_invalid_tx_in_block_rejects_the_block(self):
        good = build_transfer(self.trader, self.b.account_id, 100, 2, 0)
        block = self.make(0, self.a, [good])
        # tamper with an included transaction after the block was signed
        block["transactions"][0]["body"]["amount"] = 10_000
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("tx.id", str(ctx.exception))

    def test_wrong_epoch_rejected(self):
        block = self.make(0, self.a)
        block["header"]["epoch"] = 1
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("epoch", str(ctx.exception))

    def test_bridge_in_requires_l1_ref(self):
        bridge = FakeBridgeView()
        rec = bridge.add("cc" * 32, 0, amount=500, owner=self.trader.account_id, recipient=self.b.account_id)
        tx = build_bridge_in(
            self.a,
            l1_tx_id="cc" * 32,
            l1_output_index=0,
            l1_block_hash=rec["l1_block_hash"],
            l1_block_no=rec["l1_block_no"],
            l1_slot=rec["l1_slot"],
            lock_owner=self.trader.account_id,
            sidechain_recipient=self.b.account_id,
            amount=500,
        )
        block = self.make(0, self.a, [tx], bridge_view=bridge)
        with self.assertRaises(LedgerError) as ctx:
            self.check(block, bridge_view=bridge)
        self.assertIn("l1_ref", str(ctx.exception))
        ok = self.make(
            0,
            self.a,
            [tx],
            bridge_view=bridge,
            l1_ref={"block_hash": rec["l1_block_hash"], "block_no": rec["l1_block_no"], "slot": rec["l1_slot"]},
        )
        res = self.check(ok, bridge_view=bridge)
        self.assertEqual(res.state.balance(self.b.account_id), 500)


class TestEquivocation(BlocksBase):
    def test_evidence_marks_the_equivocator(self):
        block1 = self.make(0, self.a, endorsers=[self.a, self.b])
        res1 = self.check(block1)
        h1 = block1["header"]
        h2 = copy.deepcopy(h1)
        h2["tx_root"] = "11" * 32  # a conflicting header for the same (height, slot)
        sig2 = sign_block(h2, self.a.private_key)
        evidence = make_evidence(h1, block1["producer_signature"], h2, sig2)
        self.assertEqual(validate_evidence(evidence), self.a.pubkey_hex)

        # slot 1's leader is b; quorum 2 of {a,b,c}: only b and c count now
        block2 = build_block(
            self.genesis,
            res1.state,
            res1.schedule,
            parent_hash=res1.block_hash,
            parent_height=1,
            slot=1,
            producer=self.b,
            evidence=[evidence],
            endorsers=[self.b, self.c],
        )
        res2 = self.check(block2, state=res1.state, schedule=res1.schedule, parent_hash=res1.block_hash, parent_height=1)
        self.assertIn(self.a.pubkey_hex, res2.state.equivocators)

        # slot 3's leader is a again — known equivocator, refused
        block3 = build_block(
            self.genesis,
            res2.state,
            res2.schedule,
            parent_hash=res2.block_hash,
            parent_height=2,
            slot=3,
            producer=self.a,
            endorsers=[self.b, self.c],
        )
        with self.assertRaises(LedgerError) as ctx:
            self.check(block3, state=res2.state, schedule=res2.schedule, parent_hash=res2.block_hash, parent_height=2)
        self.assertIn("equivocator", str(ctx.exception))

    def test_evidence_endorsements_from_equivocator_do_not_count(self):
        block1 = self.make(0, self.a, endorsers=[self.a, self.b])
        res1 = self.check(block1)
        h1 = block1["header"]
        h2 = copy.deepcopy(h1)
        h2["tx_root"] = "11" * 32
        evidence = make_evidence(h1, block1["producer_signature"], h2, sign_block(h2, self.a.private_key))
        # only a and b endorse — with a disqualified that is one valid endorsement
        block2 = build_block(
            self.genesis,
            res1.state,
            res1.schedule,
            parent_hash=res1.block_hash,
            parent_height=1,
            slot=1,
            producer=self.b,
            evidence=[evidence],
            endorsers=[self.a, self.b],
        )
        with self.assertRaises(LedgerError) as ctx:
            self.check(block2, state=res1.state, schedule=res1.schedule, parent_hash=res1.block_hash, parent_height=1)
        self.assertIn("finality certificate", str(ctx.exception))

    def test_invalid_evidence_is_rejected(self):
        h1 = self.make(0, self.a)["header"]
        h2 = copy.deepcopy(h1)
        h2["slot"] = 1  # different slot: not equivocation
        evidence = make_evidence(h1, sign_block(h1, self.a.private_key), h2, sign_block(h2, self.a.private_key))
        self.assertIsNone(validate_evidence(evidence))
        block1 = build_block(
            self.genesis,
            self.state,
            self.schedule,
            parent_hash=self.ghash,
            parent_height=0,
            slot=0,
            producer=self.a,
            evidence=[evidence],
            endorsers=[self.a, self.b],
        )
        with self.assertRaises(LedgerError) as ctx:
            self.check(block1)
        self.assertIn("invalid evidence", str(ctx.exception))


class TestEvidenceHardening(BlocksBase):
    """Regression (bug-fix pass 2026-12-26): evidence used to be accepted from any
    key over any objects — a foreign chain id or a non-leader signer could be
    recorded as an equivocator in state."""

    def test_evidence_from_another_chain_is_rejected(self):
        from dataclasses import replace

        base = genesis_for(self.v, epoch_len=6)
        foreign = replace(base, chain_id="other-chain", raw={**base.raw, "chain_id": "other-chain"})
        fk = keys(1)[0]
        h1 = make_header(
            foreign, height=1, slot=0, parent_hash=genesis_hash(foreign),
            producer=fk.pubkey_hex, tx_ids=[], state_root="00" * 32,
        )
        h2 = copy.deepcopy(h1)
        h2["tx_root"] = "11" * 32
        evidence = make_evidence(h1, sign_block(h1, fk.private_key), h2, sign_block(h2, fk.private_key))
        self.assertIsNone(validate_evidence(evidence, genesis=self.genesis, schedule=self.schedule))
        block = build_block(
            self.genesis, self.state, self.schedule,
            parent_hash=self.ghash, parent_height=0, slot=0, producer=self.a,
            evidence=[evidence], endorsers=[self.a, self.b],
        )
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("invalid evidence", str(ctx.exception))

    def test_evidence_from_a_non_leader_is_rejected(self):
        # slot 0's leader is a; c signs two headers for (height 1, slot 0).
        h1 = make_header(
            self.genesis, height=1, slot=0, parent_hash=self.ghash,
            producer=self.c.pubkey_hex, tx_ids=[], state_root="00" * 32,
        )
        h2 = copy.deepcopy(h1)
        h2["tx_root"] = "11" * 32
        evidence = make_evidence(h1, sign_block(h1, self.c.private_key), h2, sign_block(h2, self.c.private_key))
        self.assertIsNone(validate_evidence(evidence, genesis=self.genesis, schedule=self.schedule))
        block = build_block(
            self.genesis, self.state, self.schedule,
            parent_hash=self.ghash, parent_height=0, slot=0, producer=self.a,
            evidence=[evidence], endorsers=[self.a, self.b],
        )
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("invalid evidence", str(ctx.exception))


class TestSlotOrdering(BlocksBase):
    """Regression (bug-fix pass 2026-12-26): a child block with a slot at or
    before its parent's was accepted."""

    def test_child_slot_must_be_greater_than_parent_slot(self):
        block1 = self.make(3, self.a, endorsers=[self.a, self.b])  # slot 3, leader a
        res1 = self.check(block1)
        for earlier in (0, 3):
            block2 = build_block(
                self.genesis, res1.state, res1.schedule,
                parent_hash=res1.block_hash, parent_height=1,
                slot=earlier, producer=self.a, endorsers=[self.a, self.b],
            )
            with self.assertRaises(LedgerError) as ctx:
                self.check(
                    block2, state=res1.state, schedule=res1.schedule,
                    parent_hash=res1.block_hash, parent_height=1, parent_slot=3,
                )
            self.assertIn("parent's slot", str(ctx.exception))

    def test_later_slot_is_accepted(self):
        block1 = self.make(0, self.a, endorsers=[self.a, self.b])
        res1 = self.check(block1)
        block2 = build_block(
            self.genesis, res1.state, res1.schedule,
            parent_hash=res1.block_hash, parent_height=1,
            slot=1, producer=self.b, endorsers=[self.a, self.b],
        )
        res2 = self.check(
            block2, state=res1.state, schedule=res1.schedule,
            parent_hash=res1.block_hash, parent_height=1, parent_slot=0,
        )
        self.assertEqual(res2.state.state_root(), block2["header"]["state_root"])

    def test_unknown_header_field_is_rejected(self):
        block = self.make(0, self.a)
        block["header"]["extra"] = "surprise"
        with self.assertRaises(LedgerError) as ctx:
            self.check(block)
        self.assertIn("unexpected field", str(ctx.exception))


class TestEpochBoundary(BlocksBase):
    def test_validator_set_change_takes_effect_at_the_next_epoch(self):
        # epoch_len 6: slot 0 is epoch 0; slot 6 is epoch 1.
        new_set = validators_json([self.c, self.a], prefix="nh")
        set_tx = build_set_validators([self.a, self.b], new_set, 1)
        block1 = self.make(0, self.a, [set_tx], endorsers=[self.a, self.b])
        res1 = self.check(block1)
        self.assertIsNotNone(res1.state.pending)
        self.assertEqual(res1.state.pending["effective_epoch"], 1)

        # slot 6: epoch 1, leader is V_1[0] = c; quorum of a 2-validator set is 2
        block2 = build_block(
            self.genesis,
            res1.state,
            res1.schedule,
            parent_hash=res1.block_hash,
            parent_height=1,
            slot=6,
            producer=self.c,
            endorsers=[self.c, self.a],
        )
        res2 = self.check(block2, state=res1.state, schedule=res1.schedule, parent_hash=res1.block_hash, parent_height=1)
        self.assertIsNone(res2.state.pending)
        self.assertEqual([v.name for v in res2.schedule.validators(1)], ["nh-1", "nh-2"])
        self.assertEqual(res2.schedule.quorum(1), 2)
        self.assertEqual(res2.schedule.leader(6).pubkey, self.c.pubkey_hex)
        self.assertEqual(res2.schedule.leader(7).pubkey, self.a.pubkey_hex)
        self.assertEqual(res2.state.state_root(), block2["header"]["state_root"])

    def test_old_leader_cannot_produce_the_new_epochs_first_block(self):
        new_set = validators_json([self.c, self.a], prefix="nh")
        set_tx = build_set_validators([self.a, self.b], new_set, 1)
        block1 = self.make(0, self.a, [set_tx], endorsers=[self.a, self.b])
        res1 = self.check(block1)
        # Old position 0 leader was a; in epoch 1 position 0 leader is c.
        block2 = build_block(
            self.genesis,
            res1.state,
            res1.schedule,
            parent_hash=res1.block_hash,
            parent_height=1,
            slot=6,
            producer=self.a,
            endorsers=[self.c, self.a],
        )
        with self.assertRaises(LedgerError) as ctx:
            self.check(block2, state=res1.state, schedule=res1.schedule, parent_hash=res1.block_hash, parent_height=1)
        self.assertIn("not the leader", str(ctx.exception))

    def test_old_validator_endorsement_does_not_count_in_the_new_epoch(self):
        new_set = validators_json([self.c, self.a], prefix="nh")
        set_tx = build_set_validators([self.a, self.b], new_set, 1)
        block1 = self.make(0, self.a, [set_tx], endorsers=[self.a, self.b])
        res1 = self.check(block1)
        # b is no longer a validator in epoch 1; c + b is only one valid endorsement
        block2 = build_block(
            self.genesis,
            res1.state,
            res1.schedule,
            parent_hash=res1.block_hash,
            parent_height=1,
            slot=6,
            producer=self.c,
            endorsers=[self.c, self.b],
        )
        with self.assertRaises(LedgerError):
            self.check(block2, state=res1.state, schedule=res1.schedule, parent_hash=res1.block_hash, parent_height=1)

    def test_pending_change_activates_even_if_an_epoch_had_no_blocks(self):
        new_set = validators_json([self.c, self.a], prefix="nh")
        set_tx = build_set_validators([self.a, self.b], new_set, 1)
        block1 = self.make(0, self.a, [set_tx], endorsers=[self.a, self.b])
        res1 = self.check(block1)
        # no blocks in epoch 1; next block is slot 12 = epoch 2 position 0 -> V[0] = c
        block2 = build_block(
            self.genesis,
            res1.state,
            res1.schedule,
            parent_hash=res1.block_hash,
            parent_height=1,
            slot=12,
            producer=self.c,
            endorsers=[self.c, self.a],
        )
        res2 = self.check(block2, state=res1.state, schedule=res1.schedule, parent_hash=res1.block_hash, parent_height=1)
        self.assertIsNone(res2.state.pending)
        self.assertEqual(res2.schedule.quorum(2), 2)


if __name__ == "__main__":
    unittest.main()
