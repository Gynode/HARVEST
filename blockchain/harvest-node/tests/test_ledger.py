"""Ledger rules: transactions, invariants, state root (network_spec.md §4)."""

from __future__ import annotations

import copy
import unittest

from harvest_node.ledger import LedgerError, TxContext, apply_tx, genesis_state
from harvest_node.schedule import Schedule
from harvest_node.tx import (
    build_bridge_in,
    build_bridge_out,
    build_set_validators,
    build_transfer,
    make_tx,
    signed_tx,
    tx_id_of,
)
from tests.helpers import FakeBridgeView, genesis_for, keys, validators_json


class LedgerBase(unittest.TestCase):
    def setUp(self):
        self.validators = keys(3)
        self.trader = keys(1)[0]
        self.bob = keys(1)[0]
        self.genesis = genesis_for(
            self.validators,
            allocations={self.trader.account_id: 1_000},
            min_fee=2,
        )
        self.schedule = Schedule.from_genesis(self.genesis)
        self.producer = self.validators[0]
        self.producer_account = self.producer.account_id
        self.state = genesis_state(self.genesis)
        self.bridge = FakeBridgeView()

    def ctx(self, epoch: int = 0, bridge_view=None) -> TxContext:
        return TxContext(
            genesis=self.genesis,
            schedule=self.schedule,
            epoch=epoch,
            producer=self.producer.pubkey_hex,
            bridge_view=bridge_view,
        )

    def apply(self, tx, state=None, ctx=None) -> dict | None:
        return apply_tx(state if state is not None else self.state, tx, ctx or self.ctx())

    def assert_rejects(self, tx, needle: str, state=None, ctx=None):
        target = state if state is not None else self.state.copy()
        with self.assertRaises(LedgerError) as exc:
            self.apply(tx, target, ctx)
        self.assertIn(needle, str(exc.exception))
        self.assertEqual(target.to_dict(), (state or self.state).to_dict(), "state was modified on a rejected tx")


class TestGenesisState(LedgerBase):
    def test_allocations_become_accounts(self):
        self.assertEqual(self.state.balance(self.trader.account_id), 1_000)
        self.assertEqual(self.state.nonce(self.trader.account_id), 0)
        self.assertEqual(self.state.balance(self.producer_account), 0)
        self.assertEqual(self.state.total_supply, 1_000)

    def test_zero_allocations_are_not_stored(self):
        g = genesis_for(self.validators, allocations={self.trader.account_id: 0})
        s = genesis_state(g)
        self.assertEqual(s.to_dict()["accounts"], {})
        self.assertEqual(s.total_supply, 0)

    def test_state_root_is_deterministic_and_sensitive(self):
        g = genesis_for(self.validators, allocations={self.trader.account_id: 1_000})
        a, b = genesis_state(g), genesis_state(g)
        self.assertEqual(a.state_root(), b.state_root())
        self.assertEqual(len(a.state_root()), 64)
        g2 = genesis_for(self.validators, allocations={self.trader.account_id: 1_001})
        self.assertNotEqual(a.state_root(), genesis_state(g2).state_root())


class TestTransfer(LedgerBase):
    def test_happy_path(self):
        tx = build_transfer(self.trader, self.bob.account_id, 100, 2, 0)
        self.assertIsNone(self.apply(tx))
        self.assertEqual(self.state.balance(self.trader.account_id), 898)
        self.assertEqual(self.state.balance(self.bob.account_id), 100)
        self.assertEqual(self.state.balance(self.producer_account), 2)  # fee to the producer
        self.assertEqual(self.state.nonce(self.trader.account_id), 1)
        self.assertEqual(self.state.total_supply, 1_000)  # fees do not change supply

    def test_nonce_increments_and_stale_nonce_rejected(self):
        self.apply(build_transfer(self.trader, self.bob.account_id, 10, 2, 0))
        self.assert_rejects(
            build_transfer(self.trader, self.bob.account_id, 10, 2, 0), "nonce mismatch"
        )
        self.apply(build_transfer(self.trader, self.bob.account_id, 10, 2, 1))
        self.assertEqual(self.state.nonce(self.trader.account_id), 2)

    def test_future_nonce_rejected(self):
        self.assert_rejects(build_transfer(self.trader, self.bob.account_id, 10, 2, 1), "nonce mismatch")

    def test_insufficient_balance(self):
        # 999 + fee 2 > 1000
        self.assert_rejects(
            build_transfer(self.trader, self.bob.account_id, 999, 2, 0), "insufficient balance"
        )
        # exactly amount + fee is allowed
        self.apply(build_transfer(self.trader, self.bob.account_id, 998, 2, 0))
        self.assertEqual(self.state.balance(self.trader.account_id), 0)

    def test_zero_or_negative_amount(self):
        self.assert_rejects(build_transfer(self.trader, self.bob.account_id, 0, 2, 0), "amount")
        self.assert_rejects(build_transfer(self.trader, self.bob.account_id, -5, 2, 0), "amount")

    def test_fee_below_min_fee(self):
        self.assert_rejects(build_transfer(self.trader, self.bob.account_id, 10, 1, 0), "fee")
        self.assert_rejects(build_transfer(self.trader, self.bob.account_id, 10, -1, 0), "fee")

    def test_signed_by_someone_else(self):
        tx = build_transfer(self.bob, self.trader.account_id, 10, 2, 0)  # bob signs, claims from=bob
        self.assert_rejects(tx, "insufficient balance")  # bob has no funds; rejected
        # Forge: from = trader, signature by bob
        tx = build_transfer(self.bob, self.trader.account_id, 10, 2, 0)
        tx["body"]["from"] = self.trader.account_id
        tx["id"] = tx_id_of(tx["body"])
        tx["signatures"] = []
        from harvest_node.tx import attach_signature

        attach_signature(tx, self.bob)
        self.assert_rejects(tx, "not the sender's key")

    def test_tampered_body_breaks_tx_id(self):
        tx = build_transfer(self.trader, self.bob.account_id, 10, 2, 0)
        tx["body"]["amount"] = 999
        self.assert_rejects(tx, "tx.id")

    def test_tampered_signature_rejected(self):
        tx = build_transfer(self.trader, self.bob.account_id, 10, 2, 0)
        sig = tx["signatures"][0]["signature"]
        tx["signatures"][0]["signature"] = ("0" if sig[0] != "0" else "1") + sig[1:]
        self.assert_rejects(tx, "signature is invalid")

    def test_missing_or_extra_signature(self):
        tx = build_transfer(self.trader, self.bob.account_id, 10, 2, 0)
        tx["signatures"] = []
        self.assert_rejects(tx, "exactly one signature")
        tx = build_transfer(self.trader, self.bob.account_id, 10, 2, 0)
        from harvest_node.tx import attach_signature

        attach_signature(tx, self.bob)
        self.assert_rejects(tx, "exactly one signature")

    def test_malformed_fields(self):
        bad_to = build_transfer(self.trader, self.bob.account_id, 10, 2, 0)
        bad_to["body"]["to"] = "xyz"
        bad_to["id"] = tx_id_of(bad_to["body"])
        self.assert_rejects(bad_to, "to")
        bad_amount = build_transfer(self.trader, self.bob.account_id, 10, 2, 0)
        bad_amount["body"]["amount"] = "10"
        bad_amount["id"] = tx_id_of(bad_amount["body"])
        self.assert_rejects(bad_amount, "amount")

    def test_unknown_tx_type_rejected(self):
        tx = make_tx("Transfer", {"from": self.trader.account_id, "to": self.bob.account_id, "amount": 1, "fee": 2, "nonce": 0})
        tx["type"] = "Mint"
        self.assert_rejects(tx, "tx type")

    def test_one_tx_does_not_leak_into_the_caller_state_on_failure(self):
        self.apply(build_transfer(self.trader, self.bob.account_id, 100, 2, 0))
        snapshot = copy.deepcopy(self.state.to_dict())
        bad = build_transfer(self.trader, self.bob.account_id, 10_000, 2, 1)
        self.assert_rejects(bad, "insufficient balance")
        self.assertEqual(self.state.to_dict(), snapshot)

    def test_self_transfer_only_costs_the_fee(self):
        self.apply(build_transfer(self.trader, self.trader.account_id, 100, 2, 0))
        # 1000 - 100 - 2 + 100 back = 998; the fee (2) went to the producer account
        self.assertEqual(self.state.balance(self.trader.account_id), 998)
        self.assertEqual(self.state.balance(self.producer_account), 2)


class TestBridgeOut(LedgerBase):
    def test_burn_emits_receipt_and_reduces_supply(self):
        tx = build_bridge_out(self.trader, 200, 2, 0)
        payload = apply_tx(self.state, tx, self.ctx())
        self.assertIsNotNone(payload)
        self.assertEqual(payload["account"], self.trader.account_id)
        self.assertEqual(payload["amount"], 200)
        self.assertEqual(payload["tx_id"], tx["id"])
        self.assertEqual(self.state.balance(self.trader.account_id), 798)
        self.assertEqual(self.state.balance(self.producer_account), 2)
        self.assertEqual(self.state.total_supply, 800)
        self.assertEqual(self.state.nonce(self.trader.account_id), 1)

    def test_bridge_out_checks_balance_and_nonce(self):
        self.assert_rejects(build_bridge_out(self.trader, 999, 2, 0), "insufficient balance")
        self.assert_rejects(build_bridge_out(self.trader, 10, 2, 1), "nonce mismatch")
        self.assert_rejects(build_bridge_out(self.trader, 0, 2, 0), "amount")


class TestBridgeIn(LedgerBase):
    def setUp(self):
        super().setUp()
        self.l1_tx = "cc" * 32
        self.record = self.bridge.add(
            self.l1_tx,
            0,
            amount=500,
            owner=self.trader.account_id,
            recipient=self.bob.account_id,
        )

    def tx(self, **overrides):
        kwargs = dict(
            l1_tx_id=self.l1_tx,
            l1_output_index=0,
            l1_block_hash=self.record["l1_block_hash"],
            l1_block_no=self.record["l1_block_no"],
            l1_slot=self.record["l1_slot"],
            lock_owner=self.trader.account_id,
            sidechain_recipient=self.bob.account_id,
            amount=500,
        )
        kwargs.update(overrides)
        return build_bridge_in(self.validators[0], **kwargs)

    def test_happy_path_credits_recipient(self):
        self.apply(self.tx(), ctx=self.ctx(bridge_view=self.bridge))
        self.assertEqual(self.state.balance(self.bob.account_id), 500)
        self.assertEqual(self.state.total_supply, 1_500)
        self.assertIn((self.l1_tx, 0), self.state.credited)

    def test_same_l1_output_cannot_be_credited_twice(self):
        self.apply(self.tx(), ctx=self.ctx(bridge_view=self.bridge))
        self.assert_rejects(self.tx(), "already credited", ctx=self.ctx(bridge_view=self.bridge))

    def test_requires_a_follower_view(self):
        self.assert_rejects(self.tx(), "no L1 follower", ctx=self.ctx(bridge_view=None))

    def test_unknown_or_provisional_lock(self):
        unknown = self.tx(l1_tx_id="dd" * 32)
        self.assert_rejects(unknown, "not in the follower", ctx=self.ctx(bridge_view=self.bridge))
        self.bridge.locks[(self.l1_tx, 0)]["final"] = False
        self.assert_rejects(self.tx(), "final", ctx=self.ctx(bridge_view=self.bridge))

    def test_lock_fields_must_match(self):
        for field, value, needle in [
            ("amount", 499, "amount"),
            ("l1_block_no", 101, "l1_block_no"),
            ("l1_block_hash", "ee" * 32, "l1_block_hash"),
            ("lock_owner", self.producer.account_id, "owner"),
            ("sidechain_recipient", self.trader.account_id, "sidechain_recipient"),
        ]:
            kwargs = {field: value}
            self.assert_rejects(self.tx(**kwargs), needle, ctx=self.ctx(bridge_view=self.bridge))

    def test_follower_record_identity_must_match(self):
        # Regression (bug-fix pass 2026-12-26): the ledger did not check that the
        # record returned by the follower is for the (l1_tx_id, index) requested.
        self.bridge.locks[(self.l1_tx, 0)]["l1_tx_id"] = "ee" * 32
        self.assert_rejects(self.tx(), "l1_tx_id", ctx=self.ctx(bridge_view=self.bridge))
        self.bridge.locks[(self.l1_tx, 0)]["l1_tx_id"] = self.l1_tx
        self.bridge.locks[(self.l1_tx, 0)]["l1_output_index"] = 7
        self.assert_rejects(self.tx(), "l1_output_index", ctx=self.ctx(bridge_view=self.bridge))

    def test_wrong_policy_or_asset_rejected(self):
        self.bridge.locks[(self.l1_tx, 0)]["policy_id"] = "ff" * 28
        self.assert_rejects(self.tx(), "policy_id", ctx=self.ctx(bridge_view=self.bridge))

    def test_submitter_must_be_an_epoch_validator(self):
        outsider = keys(1)[0]
        tx = build_bridge_in(
            outsider,
            l1_tx_id=self.l1_tx,
            l1_output_index=0,
            l1_block_hash=self.record["l1_block_hash"],
            l1_block_no=self.record["l1_block_no"],
            l1_slot=self.record["l1_slot"],
            lock_owner=self.trader.account_id,
            sidechain_recipient=self.bob.account_id,
            amount=500,
        )
        self.assert_rejects(tx, "validator of the block's epoch", ctx=self.ctx(bridge_view=self.bridge))

    def test_malformed_fields(self):
        self.assert_rejects(
            self.tx(l1_tx_id="abc"), "l1_tx_id", ctx=self.ctx(bridge_view=self.bridge)
        )
        self.assert_rejects(
            self.tx(l1_output_index=-1), "l1_output_index", ctx=self.ctx(bridge_view=self.bridge)
        )


class TestSetValidators(LedgerBase):
    def new_set(self):
        fresh = keys(1)[0]
        return validators_json([self.validators[2], self.validators[0], fresh], prefix="nh")

    def test_quorum_signs_a_change(self):
        tx = build_set_validators([self.validators[0], self.validators[1]], self.new_set(), 1)
        self.apply(tx)
        self.assertIsNotNone(self.state.pending)
        self.assertEqual(self.state.pending["effective_epoch"], 1)
        self.assertEqual(len(self.state.pending["validators"]), 3)

    def test_insufficient_signatures(self):
        tx = build_set_validators([self.validators[0]], self.new_set(), 1)
        self.assert_rejects(tx, "quorum")

    def test_outsider_signature_cannot_stand_in(self):
        outsider = keys(1)[0]
        tx = build_set_validators([self.validators[0], outsider], self.new_set(), 1)
        self.assert_rejects(tx, "not a validator")

    def test_wrong_effective_epoch(self):
        tx = build_set_validators(
            [self.validators[0], self.validators[1]], self.new_set(), 2
        )
        self.assert_rejects(tx, "epoch + 1")
        tx = build_set_validators([self.validators[0], self.validators[1]], self.new_set(), 0)
        self.assert_rejects(tx, "epoch + 1")

    def test_second_pending_change_rejected(self):
        self.apply(build_set_validators([self.validators[0], self.validators[1]], self.new_set(), 1))
        again = build_set_validators([self.validators[0], self.validators[1]], self.new_set(), 1)
        self.assert_rejects(again, "already pending")

    def test_degenerate_new_sets_rejected(self):
        for bad, needle in [
            ([], "non-empty"),
            ([{"name": "x", "pubkey": "11" * 32}, {"name": "y", "pubkey": "11" * 32}], "duplicate public key"),
            ([{"name": "x", "pubkey": "11" * 32}, {"name": "x", "pubkey": "22" * 32}], "duplicate name"),
            ([{"name": "x", "pubkey": "zz" * 32}], "pubkey"),
        ]:
            tx = build_set_validators([self.validators[0], self.validators[1]], bad, 1)
            self.assert_rejects(tx, needle)

    def test_epoch_one_change_cannot_be_made_in_epoch_zero_as_effective_two(self):
        # effective_epoch must equal the *block's* epoch + 1
        tx = build_set_validators([self.validators[0], self.validators[1]], self.new_set(), 1)
        self.assert_rejects(tx, "epoch + 1", ctx=self.ctx(epoch=1))


class TestSupplyInvariant(LedgerBase):
    def test_transfer_bridge_in_and_burn_conserve_supply(self):
        self.apply(build_transfer(self.trader, self.bob.account_id, 100, 2, 0))
        self.assertEqual(self.state.total_supply, sum(a["balance"] for a in self.state.accounts.values()))
        self.bridge.add("cc" * 32, 0, amount=500, owner=self.trader.account_id, recipient=self.bob.account_id)
        rec = self.bridge.locks[("cc" * 32, 0)]
        tx = build_bridge_in(
            self.validators[0],
            l1_tx_id="cc" * 32,
            l1_output_index=0,
            l1_block_hash=rec["l1_block_hash"],
            l1_block_no=rec["l1_block_no"],
            l1_slot=rec["l1_slot"],
            lock_owner=self.trader.account_id,
            sidechain_recipient=self.bob.account_id,
            amount=500,
        )
        self.apply(tx, ctx=self.ctx(bridge_view=self.bridge))
        self.apply(build_bridge_out(self.bob, 200, 2, 0))
        balances = sum(a["balance"] for a in self.state.accounts.values())
        self.assertEqual(self.state.total_supply, balances)
        self.assertEqual(self.state.total_supply, 1_000 + 500 - 200)


if __name__ == "__main__":
    unittest.main()
