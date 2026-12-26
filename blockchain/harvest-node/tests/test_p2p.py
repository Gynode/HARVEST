"""Socket P2P layer: signed Hello handshake, full mesh, three nodes finalising over TCP."""

from __future__ import annotations

import json
import socket
import tempfile
import time
import unittest
from pathlib import Path

from harvest_node.config import NodeConfig
from harvest_node.harness import default_genesis
from harvest_node.keys import generate_keypair
from harvest_node.node import Node
from harvest_node.p2p import PeerManager, make_hello, verify_hello
from harvest_node.storage import Store
from harvest_node.tx import build_transfer


def wait_until(predicate, timeout: float = 8.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class SocketCluster:
    """Three Node + PeerManager pairs on loopback with ephemeral ports."""

    def __init__(self, *, slot_ms: int = 200, epoch_len: int = 12, chain_id: str = "harvest-p2p"):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.v = [generate_keypair() for _ in range(3)]
        self.trader = generate_keypair()
        self.bob = generate_keypair()
        self.genesis = default_genesis(
            self.v,
            slot_ms=slot_ms,
            epoch_len=epoch_len,
            allocations={self.trader.account_id: 10_000},
            chain_id=chain_id,
        )
        self.nodes: list[Node] = []
        self.managers: list[PeerManager] = []
        for i, kp in enumerate(self.v):
            config = NodeConfig(
                name=f"nh-{i + 1}",
                data_dir=f"data/nh-{i + 1}",
                listen="127.0.0.1:0",
                key_file="unused",
                peers=(),
                genesis_path="genesis.json",
                bridge_enabled=False,
                l1_source="node-to-client",
                l1_target="unused",
            )
            store = Store(self.root / config.data_dir / "chain.db")
            self.nodes.append(Node(config, self.genesis, kp, store, now_ms=0))
        self._ports: list[int] = []

    def start(self) -> None:
        for i, node in enumerate(self.nodes):
            peers = tuple(f"127.0.0.1:{p}" for p in self._ports)
            manager = PeerManager(node, "127.0.0.1:0", peers)
            manager.start()
            self._ports.append(manager.bound_port)
            self.managers.append(manager)
            node.attach_transport(manager)
        # earlier managers learn the later nodes' addresses (dial loop re-reads peer_addrs)
        for manager in self.managers:
            for port in self._ports:
                addr = f"127.0.0.1:{port}"
                if addr not in manager.peer_addrs and addr != manager.advertise:
                    manager.peer_addrs.append(addr)
        ok = wait_until(lambda: all(len(m.peers()) >= 2 for m in self.managers), timeout=10.0)
        if not ok:
            raise AssertionError(f"peers did not connect: {[m.peers() for m in self.managers]}")

    def tick_slot(self, slot: int) -> None:
        now = slot * self.genesis.slot_ms
        for node in self.nodes:
            node.tick(now)

    def close(self) -> None:
        for manager in self.managers:
            manager.stop()
        for node in self.nodes:
            node.transport = None
            node.store.close()
        self._tmp.cleanup()


class TestHello(unittest.TestCase):
    def setUp(self):
        self.kp = generate_keypair()
        self.trader = generate_keypair()
        genesis = default_genesis([self.kp], allocations={self.trader.account_id: 10})
        tmp = tempfile.TemporaryDirectory()
        self._tmp = tmp
        config = NodeConfig(
            name="nh-1",
            data_dir="data",
            listen="127.0.0.1:0",
            key_file="unused",
            peers=(),
            genesis_path="genesis.json",
            bridge_enabled=False,
            l1_source="node-to-client",
            l1_target="unused",
        )
        self.node = Node(config, genesis, self.kp, Store(Path(tmp.name) / "c.db"))

    def tearDown(self):
        self.node.store.close()
        self._tmp.cleanup()

    def test_valid_hello_verifies_to_the_signers_pubkey(self):
        hello = make_hello(self.node, "127.0.0.1:9001")
        self.assertEqual(verify_hello(hello, self.node), self.kp.pubkey_hex)

    def test_tampered_hello_fields_are_rejected(self):
        hello = make_hello(self.node, "127.0.0.1:9001")
        for field, value in (
            ("chain_id", "other-chain"),
            ("version", 2),
            ("listen", "127.0.0.1:1"),
            ("genesis_hash", "00" * 32),
            ("signature", "00" * 64),
            ("pubkey", generate_keypair().pubkey_hex),
        ):
            bad = dict(hello, **{field: value})
            self.assertIsNone(verify_hello(bad, self.node), field)
        self.assertIsNone(verify_hello({**hello, "extra": 1}, self.node))
        self.assertIsNone(verify_hello("not a dict", self.node))


class TestSocketFinality(unittest.TestCase):
    def setUp(self):
        self.cluster = SocketCluster()
        self.cluster.start()

    def tearDown(self):
        self.cluster.close()

    def test_three_nodes_finalise_blocks_and_transactions_over_tcp(self):
        c = self.cluster
        tx = build_transfer(c.trader, c.bob.account_id, 500, 1, 0)
        c.nodes[0].submit_tx(tx)
        self.assertTrue(wait_until(lambda: tx["id"] in c.nodes[1].mempool and tx["id"] in c.nodes[2].mempool))
        for slot in range(4):
            c.tick_slot(slot)
            self.assertTrue(
                wait_until(lambda s=slot: all(n.head_height >= s + 1 for n in c.nodes)),
                f"slot {slot}: heights {[n.head_height for n in c.nodes]}",
            )
        self.assertEqual([n.head_height for n in c.nodes], [4, 4, 4])
        for node in c.nodes:
            self.assertEqual(node.state.balance(c.bob.account_id), 500)
            self.assertEqual(node.state.state_root(), c.nodes[0].state.state_root())
            self.assertTrue(node.store.verify_chain(c.genesis)["ok"])
            self.assertFalse(node.halted)
            self.assertGreaterEqual(len(node.store.get_block(1)["endorsements"]), 2)


class TestSocketHandshakeFailures(unittest.TestCase):
    def test_peer_with_a_different_chain_is_disconnected(self):
        c = SocketCluster()
        c.start()
        host_port = c.managers[0].advertise
        outsider_kp = generate_keypair()
        other_genesis = default_genesis(
            [outsider_kp], allocations={c.trader.account_id: 10}, chain_id="another-chain"
        )
        tmp = tempfile.TemporaryDirectory()
        try:
            config = NodeConfig(
                name="outsider",
                data_dir="data/outsider",
                listen="127.0.0.1:0",
                key_file="unused",
                peers=(),
                genesis_path="genesis.json",
                bridge_enabled=False,
                l1_source="node-to-client",
                l1_target="unused",
            )
            outsider = Node(config, other_genesis, outsider_kp, Store(Path(tmp.name) / "o.db"), now_ms=0)
            manager = PeerManager(outsider, "127.0.0.1:0", (host_port,))
            manager.start()
            outsider.attach_transport(manager)
            try:
                time.sleep(1.0)
                self.assertEqual(manager.peers(), [])
                self.assertNotIn(outsider_kp.pubkey_hex, {p["pubkey"] for p in c.managers[0].peers()})
                self.assertEqual(len(c.managers[0].peers()), 2)  # only the two real peers
            finally:
                manager.stop()
                outsider.store.close()
        finally:
            tmp.cleanup()
            c.close()

    def test_raw_connection_with_a_forged_hello_is_closed(self):
        c = SocketCluster()
        c.start()
        try:
            host, port = c.managers[0].advertise.rsplit(":", 1)
            sock = socket.create_connection((host, int(port)), timeout=2.0)
            try:
                forged = {
                    "type": "Hello",
                    "chain_id": c.genesis.chain_id,
                    "genesis_hash": c.managers[0].node.status()["genesis_hash"],
                    "version": 1,
                    "pubkey": generate_keypair().pubkey_hex,
                    "listen": "127.0.0.1:1",
                    "signature": "00" * 64,
                }
                sock.sendall(json.dumps(forged).encode("utf-8") + b"\n")
                # the node sends its own Hello first, then closes once ours fails verification
                closed = False
                deadline = time.monotonic() + 4.0
                buffer = b""
                while time.monotonic() < deadline:
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        continue
                    except OSError:
                        closed = True
                        break
                    if not chunk:
                        closed = True
                        break
                    buffer += chunk
                self.assertTrue(closed, "connection was not closed after a forged Hello")
            finally:
                sock.close()
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
