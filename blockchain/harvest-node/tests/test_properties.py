"""Property-style tests: supply conservation and invalid-signature rejection (M2 exit gate)."""

from __future__ import annotations

import copy
import random
import unittest

from harvest_node.genesis import genesis_hash
from harvest_node.ledger import LedgerError, TxContext, apply_tx, genesis_state
from harvest_node.blocks import header_hash, make_endorsement, sign_block
from harvest_node.schedule import Schedule
from harvest_node.tx import (
    build_bridge_in,
    build_bridge_out,
    build_transfer,
    tx_id_of,
)
from tests.helpers import FakeBridgeView, genesis_for, keys


def random_signature(rng: random.Random) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(128))


class SupplyProperty(unittest.TestCase):
    def test_supply_is_conserved_under_random_valid_operation_sequences(self):
        for seed in range(8):
            rng = random.Random(seed)
            validators = keys(3)
            accounts = keys(4)
            genesis = genesis_for(
                validators,
                allocations={a.account_id: 10_000 for a in accounts},
                min_fee=1,
            )
            schedule = Schedule.from_genesis(genesis)
            state = genesis_state(genesis)
            bridge = FakeBridgeView()
            producer = validators[0].pubkey_hex
            expected = sum(10_000 for _ in accounts)

            for step in range(30):
                ctx = TxContext(
                    genesis=genesis,
                    schedule=schedule,
                    epoch=0,
                    producer=producer,
                    bridge_view=bridge,
                    tx_index=step,
                )
                op = rng.choice(["transfer", "transfer", "burn", "bridge_in"])
                if op == "transfer":
                    src, dst = rng.sample(accounts, 2)
                    bal = state.balance(src.account_id)
                    if bal <= 2:
                        continue
                    amount = rng.randint(1, min(bal - 1, 500))
                    tx = build_transfer(src, dst.account_id, amount, 1, state.nonce(src.account_id))
                elif op == "burn":
                    src = rng.choice(accounts)
                    bal = state.balance(src.account_id)
                    if bal <= 2:
                        continue
                    amount = rng.randint(1, min(bal - 1, 300))
                    tx = build_bridge_out(src, amount, 1, state.nonce(src.account_id))
                    apply_tx(state, tx, ctx)
                    expected -= amount
                    continue
                else:
                    recipient = rng.choice(accounts)
                    owner = rng.choice(accounts)
                    amount = rng.randint(1, 400)
                    l1_tx = f"{step:064x}"
                    rec = bridge.add(
                        l1_tx,
                        0,
                        amount=amount,
                        owner=owner.account_id,
                        recipient=recipient.account_id,
                    )
                    tx = build_bridge_in(
                        rng.choice(validators),
                        l1_tx_id=l1_tx,
                        l1_output_index=0,
                        l1_block_hash=rec["l1_block_hash"],
                        l1_block_no=rec["l1_block_no"],
                        l1_slot=rec["l1_slot"],
                        lock_owner=owner.account_id,
                        sidechain_recipient=recipient.account_id,
                        amount=amount,
                    )
                    apply_tx(state, tx, ctx)
                    expected += amount
                    continue
                apply_tx(state, tx, ctx)

                # invariants after every applied transaction
                balances = sum(a["balance"] for a in state.accounts.values())
                self.assertEqual(state.total_supply, balances, f"seed {seed} step {step}")
                self.assertEqual(state.total_supply, expected, f"seed {seed} step {step}")
                self.assertGreaterEqual(min(a["balance"] for a in state.accounts.values()), 0)
                self.assertEqual(state.state_root(), state.copy().state_root())


class SignatureProperty(unittest.TestCase):
    def setUp(self):
        self.validators = keys(3)
        self.trader = keys(1)[0]
        self.bob = keys(1)[0]
        self.genesis = genesis_for(self.validators, allocations={self.trader.account_id: 100_000})
        self.schedule = Schedule.from_genesis(self.genesis)
        self.state = genesis_state(self.genesis)

    def ctx(self):
        return TxContext(
            genesis=self.genesis,
            schedule=self.schedule,
            epoch=0,
            producer=self.validators[0].pubkey_hex,
        )

    def test_random_signature_corruptions_are_all_rejected(self):
        rng = random.Random(1234)
        base = build_transfer(self.trader, self.bob.account_id, 50, 1, 0)
        for _ in range(60):
            tx = copy.deepcopy(base)
            sig = tx["signatures"][0]["signature"]
            pos = rng.randrange(len(sig))
            replacement = rng.choice("0123456789abcdef")
            while replacement == sig[pos]:
                replacement = rng.choice("0123456789abcdef")
            tx["signatures"][0]["signature"] = sig[:pos] + replacement + sig[pos + 1:]
            snapshot = copy.deepcopy(self.state.to_dict())
            with self.assertRaises(LedgerError):
                apply_tx(self.state, tx, self.ctx())
            self.assertEqual(self.state.to_dict(), snapshot)
            self.assertEqual(tx_id_of(tx["body"]), base["id"])  # signature does not enter the id

    def test_random_field_mutations_without_resigning_are_rejected(self):
        rng = random.Random(99)
        base = build_transfer(self.trader, self.bob.account_id, 50, 1, 0)
        for _ in range(60):
            tx = copy.deepcopy(base)
            field = rng.choice(["amount", "fee", "nonce", "to"])
            if field == "to":
                tx["body"]["to"] = "".join(rng.choice("0123456789abcdef") for _ in range(56))
            else:
                tx["body"][field] = rng.choice([0, -1, 51, 2, 1, 999])
            if tx["body"] == base["body"]:
                continue
            snapshot = copy.deepcopy(self.state.to_dict())
            with self.assertRaises(LedgerError):
                apply_tx(self.state, tx, self.ctx())
            self.assertEqual(self.state.to_dict(), snapshot)

    def test_wrong_key_signature_is_rejected(self):
        other = keys(1)[0]
        tx = build_transfer(other, self.bob.account_id, 50, 1, 0)
        # even if the id is recomputed for the trader's body, the signature is by the wrong key
        tx["body"]["from"] = self.trader.account_id
        tx["id"] = tx_id_of(tx["body"])
        with self.assertRaises(LedgerError):
            apply_tx(self.state, tx, self.ctx())


class BlockTamperProperty(unittest.TestCase):
    def test_any_header_field_tamper_breaks_a_signed_block(self):
        rng = random.Random(7)
        validators = keys(3)
        genesis = genesis_for(validators, allocations={keys(1)[0].account_id: 1_000}, epoch_len=6)
        schedule = Schedule.from_genesis(genesis)
        state = genesis_state(genesis)
        from tests.helpers import build_block

        block = build_block(
            genesis,
            state,
            schedule,
            parent_hash=genesis_hash(genesis),
            parent_height=0,
            slot=0,
            producer=validators[0],
            endorsers=[validators[0], validators[1]],
        )
        from harvest_node.ledger import validate_block

        validate_block(
            state,
            schedule,
            genesis,
            block,
            parent_hash=genesis_hash(genesis),
            parent_height=0,
        )
        mutable = ["tx_root", "state_root", "parent_hash", "producer", "slot", "epoch", "height", "version"]
        for field in mutable:
            tampered = copy.deepcopy(block)
            value = tampered["header"][field]
            tampered["header"][field] = "ff" * 32 if isinstance(value, str) else value + 1
            with self.assertRaises(LedgerError):
                validate_block(
                    state,
                    schedule,
                    genesis,
                    tampered,
                    parent_hash=genesis_hash(genesis),
                    parent_height=0,
                )


if __name__ == "__main__":
    unittest.main()
