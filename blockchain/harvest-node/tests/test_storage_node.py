"""Storage, replay, single-node production and restart (M2)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from harvest_node.blocks import header_hash
from harvest_node.config import NodeConfig
from harvest_node.genesis import load_genesis
from harvest_node.keys import save_keystore
from harvest_node.ledger import LedgerError
from harvest_node.node import Node
from harvest_node.storage import Store, StoreError
from harvest_node.tx import TxError, build_bridge_out, build_set_validators, build_transfer
from tests.helpers import FakeBridgeView, genesis_for, keys, validators_json


def write_node(tmp: Path, ks, *, allocations=None, slot_ms=5000, epoch_len=60, now_ms=0, validator_index=0):
    genesis = genesis_for(ks, allocations=allocations or {}, slot_ms=slot_ms, epoch_len=epoch_len)
    (tmp / "genesis.json").write_text(json.dumps(genesis.to_dict()), encoding="utf-8")
    save_keystore(tmp / "node.key", ks[validator_index], "pw")
    config = NodeConfig(
        name="nh-1",
        data_dir="data",
        listen="127.0.0.1:0",
        key_file="node.key",
        peers=(),
        genesis_path="genesis.json",
        bridge_enabled=False,
        l1_source="node-to-client",
        l1_target="unused",
    )
    store = Store(tmp / "data" / "chain.db")
    node = Node(config, genesis, ks[validator_index], store, now_ms=now_ms)
    return node, config, genesis


class NodeBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.v = keys(1)
        self.trader = keys(1)[0]
        self.bob = keys(1)[0]
        self.node, self.config, self.genesis = write_node(
            self.tmp,
            self.v,
            allocations={self.trader.account_id: 1_000},
            now_ms=0,
        )

    def tearDown(self):
        self.node.store.close()
        self._tmp.cleanup()


class TestStorage(NodeBase):
    def test_blocks_are_produced_finalised_and_stored(self):
        self.node.tick(0)
        self.node.tick(5_000)
        self.assertEqual(self.node.head_height, 2)
        self.assertEqual(self.node.store.height(), 2)
        block = self.node.store.get_block(1)
        self.assertEqual(block["header"]["height"], 1)
        self.assertEqual(block["header"]["producer"], self.v[0].pubkey_hex)
        self.assertEqual(len(block["endorsements"]), 1)  # quorum 1 for a single validator
        self.assertEqual(block["header"]["state_root"], self.node.state.state_root())

    def test_replay_reproduces_the_same_state_root(self):
        self.node.submit_tx(build_transfer(self.trader, self.bob.account_id, 100, 1, 0))
        self.node.tick(0)
        self.node.submit_tx(build_bridge_out(self.bob, 40, 1, 0))
        self.node.tick(5_000)
        block = self.node.build_candidate(2)
        self.assertIsNotNone(block)
        fresh = Store(self.tmp / "data" / "chain.db")
        state, schedule, head_hash, head_height = fresh.load_chain(self.genesis)
        self.assertEqual(head_height, 2)
        self.assertEqual(head_hash, self.node.head_hash)
        self.assertEqual(state.state_root(), self.node.state.state_root())
        self.assertEqual(state.balance(self.bob.account_id), 59)  # 100 received - 40 burned - 1 fee
        self.assertEqual(state.total_supply, 960)
        fresh.close()

    def test_verify_chain_ok_and_reports(self):
        self.node.tick(0)
        report = self.node.store.verify_chain(self.genesis)
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["height"], 1)
        self.assertEqual(report["state_root"], self.node.state.state_root())

    def test_verify_chain_detects_tampering(self):
        self.node.submit_tx(build_transfer(self.trader, self.bob.account_id, 100, 1, 0))
        self.node.tick(0)
        conn = sqlite3.connect(self.tmp / "data" / "chain.db")
        row = conn.execute("SELECT block_json FROM blocks WHERE height = 1").fetchone()
        block = json.loads(row[0])
        block["transactions"][0]["body"]["amount"] = 500
        conn.execute("UPDATE blocks SET block_json = ? WHERE height = 1", (json.dumps(block),))
        conn.commit()
        conn.close()
        report = self.node.store.verify_chain(self.genesis)
        self.assertFalse(report["ok"])
        self.assertTrue(any("height 1" in e for e in report["errors"]))

    def test_verify_chain_detects_receipts_table_tampering(self):
        self.node.submit_tx(build_bridge_out(self.trader, 100, 1, 0))
        self.node.tick(0)
        conn = sqlite3.connect(self.tmp / "data" / "chain.db")
        conn.execute("DELETE FROM receipts")
        conn.commit()
        conn.close()
        report = self.node.store.verify_chain(self.genesis)
        self.assertFalse(report["ok"])
        self.assertTrue(any("receipts" in e for e in report["errors"]))

    def test_verify_chain_detects_stored_column_tampering(self):
        self.node.tick(0)
        conn = sqlite3.connect(self.tmp / "data" / "chain.db")
        conn.execute(
            "UPDATE blocks SET slot = 999999, producer = ? WHERE height = 1", ("ff" * 32,)
        )
        conn.commit()
        conn.close()
        report = self.node.store.verify_chain(self.genesis)
        self.assertFalse(report["ok"])
        joined = " ".join(report["errors"])
        self.assertIn("stored slot column", joined)
        self.assertIn("stored producer column", joined)

    def test_append_enforces_sequence_and_unique_genesis(self):
        self.node.tick(0)
        block = self.node.store.get_block(1)
        # the same height again -> rejected (append-only, sequential)
        with self.assertRaises(StoreError):
            self.node.store.append_block(block, result=_LastResult())
        # a different genesis cannot re-initialise an existing store
        other = genesis_for(keys(1))
        with self.assertRaises(StoreError):
            self.node.store.initialise(other)


class _LastResult:
    block_hash = "00" * 32
    receipts = []


class TestRestart(NodeBase):
    def test_restart_reuses_state_and_continues_the_chain(self):
        self.node.submit_tx(build_transfer(self.trader, self.bob.account_id, 100, 1, 0))
        self.node.tick(0)
        self.node.tick(5_000)
        root_before = self.node.state.state_root()
        height_before = self.node.head_height
        self.node.store.close()

        node2 = Node.open(self.config, self.tmp, "pw", now_ms=10_000)
        try:
            self.assertEqual(node2.head_height, height_before)
            self.assertEqual(node2.state.state_root(), root_before)
            self.assertEqual(node2.state.balance(self.bob.account_id), 100)
            self.assertIsNotNone(node2.tick(10_000))  # slot 2, continues at height 3
            self.assertEqual(node2.head_height, height_before + 1)
            self.assertTrue(node2.store.verify_chain(node2.genesis)["ok"])
        finally:
            node2.store.close()

    def test_open_wrong_passphrase_or_genesis_fails(self):
        self.node.store.close()
        with self.assertRaises(Exception):
            Node.open(self.config, self.tmp, "wrong")
        other = genesis_for(keys(1))
        (self.tmp / "genesis.json").write_text(json.dumps(other.to_dict()), encoding="utf-8")
        with self.assertRaises(Exception):
            Node.open(self.config, self.tmp, "pw")


class TestSingleNodeProduction(NodeBase):
    def test_slot_schedule_and_missed_slots(self):
        self.assertIsNotNone(self.node.tick(0))  # slot 0 -> height 1
        self.assertIsNone(self.node.tick(1_000))  # same slot: nothing new
        self.assertIsNone(self.node.tick(4_999))  # still slot 0
        block = self.node.tick(20_000)  # slot 4 -> height 2, slot 1..3 missed
        self.assertEqual(block["header"]["slot"], 4)
        self.assertEqual(block["header"]["height"], 2)
        self.assertEqual(block["header"]["parent_hash"], header_hash(self.node.store.get_block(1)["header"]))

    def test_mempool_transaction_is_included_and_cleared(self):
        tx = build_transfer(self.trader, self.bob.account_id, 100, 1, 0)
        tx_id = self.node.submit_tx(tx)
        self.assertEqual(tx_id, tx["id"])
        self.assertEqual(len(self.node.mempool), 1)
        with self.assertRaises(TxError):
            self.node.submit_tx(tx)  # duplicate
        block = self.node.tick(0)
        self.assertEqual([t["id"] for t in block["transactions"]], [tx_id])
        self.assertEqual(self.node.state.balance(self.bob.account_id), 100)
        self.assertEqual(self.node.state.nonce(self.trader.account_id), 1)
        self.assertEqual(len(self.node.mempool), 0)

    def test_invalid_transactions_are_refused_at_submission(self):
        with self.assertRaises(TxError):
            self.node.submit_tx(build_transfer(self.trader, self.bob.account_id, 10, 1, 5))  # nonce
        with self.assertRaises(TxError):
            self.node.submit_tx(build_transfer(self.bob, self.trader.account_id, 10, 1, 0))  # no funds
        with self.assertRaises(TxError):
            self.node.submit_tx({"type": "Transfer", "body": {}, "id": "00", "signatures": []})

    def test_next_nonce_accepted_after_block(self):
        self.node.submit_tx(build_transfer(self.trader, self.bob.account_id, 10, 1, 0))
        self.node.tick(0)
        self.node.submit_tx(build_transfer(self.trader, self.bob.account_id, 10, 1, 1))
        self.node.tick(5_000)
        self.assertEqual(self.node.state.balance(self.bob.account_id), 20)

    def test_bridge_out_receipt_is_queryable(self):
        self.node.submit_tx(build_bridge_out(self.trader, 300, 1, 0))
        self.node.tick(0)
        receipts = self.node.store.get_receipts(self.trader.account_id)
        self.assertEqual(len(receipts), 1)
        r = receipts[0]
        self.assertEqual(r["amount"], 300)
        self.assertEqual(r["height"], 1)
        self.assertEqual(len(r["receipt_id"]), 64)
        self.assertEqual(r["block_hash"], self.node.head_hash)
        self.assertEqual(self.node.state.total_supply, 700)

    def test_status_reports_the_expected_fields(self):
        self.node.tick(0)
        st = self.node.status()
        self.assertEqual(st["height"], 1)
        self.assertEqual(st["chain_id"], "harvest-test")
        self.assertEqual(st["quorum"], 1)
        self.assertEqual(st["validators"], ["nh-1"])
        self.assertTrue(st["is_validator"])
        self.assertEqual(st["total_supply"], 1_000)
        self.assertEqual(st["min_fee"], 1)
        acct = self.node.account(self.bob.account_id)
        self.assertEqual(acct, {"account": self.bob.account_id, "balance": 0, "nonce": 0})


class TestValidatorSetBoundary(unittest.TestCase):
    """Regression (bug-fix pass 2026-12-26): the node used to compute the boundary
    block's state root over the un-activated state (pending still set), so its own
    validator rejected every block from the epoch where a SetValidators change
    became effective — the chain froze permanently at the boundary."""

    def test_node_keeps_finalising_across_an_epoch_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            v = keys(1)
            node, config, _genesis = write_node(
                tmp_path, v, slot_ms=1000, epoch_len=4, now_ms=0
            )
            try:
                self.assertIsNotNone(node.tick(0))  # slot 0, epoch 0, height 1
                node.submit_tx(build_set_validators([v[0]], validators_json(v), 1))
                block = node.tick(1_000)  # slot 1, epoch 0: carries the change
                self.assertIsNotNone(block)
                self.assertIsNotNone(node.state.pending)
                # slot 4 is epoch 1: the pending change activates at the start of this block
                block = node.tick(4_000)
                self.assertIsNotNone(block)
                self.assertEqual(block["header"]["height"], 3)
                self.assertIsNone(node.state.pending)
                self.assertIsNotNone(node.tick(5_000))  # slot 5, height 4
                self.assertEqual(node.head_height, 4)
                report = node.store.verify_chain(node.genesis)
                self.assertTrue(report["ok"], report["errors"])
                node.store.close()

                reopened = Node.open(config, tmp_path, "pw", now_ms=6_000)
                try:
                    self.assertEqual(reopened.head_height, 4)
                    self.assertEqual(reopened.head_slot, 5)
                    self.assertIsNotNone(reopened.tick(6_000))  # slot 6, height 5
                    self.assertEqual(reopened.head_height, 5)
                finally:
                    reopened.store.close()
            finally:
                node.store.close()


class TestMultiValidatorNode(unittest.TestCase):
    def test_three_validator_node_proposes_without_finalising(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            v = keys(3)
            node, _config, _genesis = write_node(tmp_path, v, now_ms=0)
            try:
                block = node.tick(0)  # slot 0 leader is nh-1 (validator_index 0)
                self.assertIsNotNone(block)
                self.assertEqual(len(block["endorsements"]), 1)
                self.assertEqual(node.head_height, 0)  # quorum 2 not reached
                self.assertEqual(node.store.height(), 0)
            finally:
                node.store.close()

    def test_non_leader_produces_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            v = keys(3)
            node, _config, _genesis = write_node(tmp_path, v, now_ms=0, validator_index=1)
            try:
                self.assertIsNone(node.tick(0))  # slot 0 leader is nh-1, this node is nh-2
                self.assertIsNotNone(node.tick(5_000))  # slot 1 leader is nh-2
            finally:
                node.store.close()


if __name__ == "__main__":
    unittest.main()
