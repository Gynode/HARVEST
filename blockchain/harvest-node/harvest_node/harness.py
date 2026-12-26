"""Fault-injection harness: an in-process network linking `Node` objects (M3).

Each `Node` talks to the others through the same transport interface the socket
layer (`p2p.PeerManager`) implements — `broadcast(node, msg)` and
`send(node, peer, msg)` — and receives messages through `handle_message`. The
harness can drop or delay messages per link, partition the cluster, take nodes
offline, and inject arbitrary protocol messages (forged blocks, equivocating
headers, stale or replayed blocks).

Delivery is synchronous on the caller's thread, so drive a cluster from one
thread (the soak runner and the tests do). It is a test/soak tool, not the
production transport.
"""

from __future__ import annotations

import copy
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable

from .config import NodeConfig
from .genesis import Genesis, parse_genesis
from .keys import Keypair
from .node import Node
from .storage import Store

# hook(sender, receiver, msg) -> True to deliver, False to drop
Hook = Callable[[Node, Node, dict[str, Any]], bool]


def default_genesis(
    validators: list[Keypair],
    *,
    slot_ms: int = 200,
    epoch_len: int = 10,
    allocations: dict[str, int] | None = None,
    chain_id: str = "harvest-harness",
    min_fee: int = 1,
    policy_id: str = "aa" * 28,
    depth: int = 2,
) -> Genesis:
    return parse_genesis(
        {
            "version": 1,
            "chain_id": chain_id,
            "slot_ms": slot_ms,
            "epoch_len": epoch_len,
            "min_fee": min_fee,
            "validators": [
                {"name": f"nh-{i + 1}", "pubkey": kp.pubkey_hex}
                for i, kp in enumerate(validators)
            ],
            "allocations": allocations or {},
            "bridge": {
                "l1_network": "devnet",
                "hrv_policy_id": policy_id,
                "hrv_asset_name": "",
                "lock_address": "devnet-lock",
                "confirmation_depth": depth,
            },
        }
    )


class InProcessNetwork:
    """A LAN of `Node` objects with controllable links."""

    def __init__(self, *, copy_messages: bool = True) -> None:
        self.nodes: list[Node] = []
        self.copy_messages = copy_messages
        self.delivered = 0
        self.dropped = 0
        self.safety_violations: list[str] = []
        self._groups: dict[int, int] = {}
        self._partitioned = False
        self._offline: set[int] = set()
        self.blocked_links: set[tuple[int, int]] = set()  # directional (id(sender), id(receiver))
        self._hook: Hook | None = None

    # -- topology -----------------------------------------------------------

    def attach(self, node: Node, *, sync: bool = True) -> None:
        node.attach_transport(self)
        self.nodes.append(node)
        if sync:
            self.sync(node)

    def partition(self, groups: Iterable[Iterable[Node]]) -> None:
        """Only nodes in the same group can exchange messages with each other."""
        self._partitioned = True
        self._groups = {}
        for group_index, group in enumerate(groups):
            for node in group:
                self._groups[id(node)] = group_index

    def heal(self) -> None:
        self._partitioned = False
        self._groups = {}

    def set_offline(self, node: Node, offline: bool = True) -> None:
        if offline:
            self._offline.add(id(node))
        else:
            self._offline.discard(id(node))

    def block(self, sender: Node, receiver: Node, blocked: bool = True) -> None:
        key = (id(sender), id(receiver))
        if blocked:
            self.blocked_links.add(key)
        else:
            self.blocked_links.discard(key)

    def set_hook(self, hook: Hook | None) -> None:
        self._hook = hook

    def reachable(self, sender: Node, receiver: Node) -> bool:
        sid, rid = id(sender), id(receiver)
        if sid in self._offline or rid in self._offline:
            return False
        if (sid, rid) in self.blocked_links:
            return False
        if self._partitioned:
            gs, gr = self._groups.get(sid), self._groups.get(rid)
            if gs is None or gr is None or gs != gr:
                return False
        return True

    # -- transport interface (same shape as p2p.PeerManager) ------------------

    def broadcast(self, sender: Node, msg: dict[str, Any]) -> None:
        for receiver in list(self.nodes):
            if receiver is not sender:
                self._deliver(sender, receiver, msg)

    def send(self, sender: Node, peer: Any, msg: dict[str, Any]) -> None:
        if isinstance(peer, Node) and peer in self.nodes:
            self._deliver(sender, peer, msg)

    def inject(self, sender: Node, msg: dict[str, Any], *, targets: Iterable[Node] | None = None) -> None:
        """Deliver `msg` to `targets` as if `sender` sent it, bypassing links/partitions.

        Used to play a Byzantine node: the sender's own node object is not involved.
        """
        for receiver in list(self.nodes):
            if receiver is sender:
                continue
            if targets is not None and receiver not in targets:
                continue
            self.delivered += 1
            payload = copy.deepcopy(msg) if self.copy_messages else msg
            receiver.handle_message(payload, peer=sender)

    def _deliver(self, sender: Node, receiver: Node, msg: dict[str, Any]) -> None:
        if not self.reachable(sender, receiver):
            self.dropped += 1
            return
        if self._hook is not None and not self._hook(sender, receiver, msg):
            self.dropped += 1
            return
        self.delivered += 1
        payload = copy.deepcopy(msg) if self.copy_messages else msg
        reply = receiver.handle_message(payload, peer=sender)
        if reply is not None:
            if self.reachable(receiver, sender):
                self.delivered += 1
                reply_payload = copy.deepcopy(reply) if self.copy_messages else reply
                sender.handle_message(reply_payload, peer=receiver)
            else:
                self.dropped += 1

    # -- catch-up -----------------------------------------------------------

    def sync(self, node: Node) -> None:
        """Bring `node` and every reachable peer up to each other's height (GetBlocks)."""
        for other in list(self.nodes):
            if other is not node and self.reachable(node, other):
                self._sync_pair(node, other)

    def _sync_pair(self, a: Node, b: Node) -> None:
        for requester, responder in ((a, b), (b, a)):
            if requester.head_height >= responder.head_height:
                continue
            if not self.reachable(requester, responder):
                continue
            reply = responder.handle_message(
                {"type": "GetBlocks", "from_height": requester.head_height + 1}, peer=requester
            )
            if reply is not None:
                self.delivered += 1
                payload = copy.deepcopy(reply) if self.copy_messages else reply
                requester.handle_message(payload, peer=responder)


class Cluster:
    """A set of in-process nodes sharing one `InProcessNetwork`."""

    def __init__(self, network: InProcessNetwork, nodes: list[Node], genesis: Genesis, root: Path) -> None:
        self.network = network
        self.nodes = nodes
        self.genesis = genesis
        self.root = root

    @property
    def slot_ms(self) -> int:
        return self.genesis.slot_ms

    def now(self, slot: int) -> int:
        return slot * self.genesis.slot_ms

    def leader_index(self, slot: int) -> int | None:
        """Index of the node that leads `slot`, or None if it is not a cluster validator."""
        leader_pubkey = self.nodes[0].effective_schedule(slot // self.genesis.epoch_len).leader(slot).pubkey
        for i, node in enumerate(self.nodes):
            if node.kp.pubkey_hex == leader_pubkey:
                return i
        return None

    def tick_slot(self, slot: int, *, skip: Iterable[Node] = ()) -> None:
        """Tick every node at `slot` (leader first, then the rest to advance their clocks)."""
        now = self.now(slot)
        skipped = set(skip)
        order = list(self.nodes)
        li = self.leader_index(slot)
        if li is not None:
            order = [self.nodes[li]] + [n for i, n in enumerate(self.nodes) if i != li]
        for node in order:
            if node in skipped:
                continue
            node.tick(now)

    def all_at_height(self) -> int | None:
        heights = {n.head_height for n in self.nodes}
        return heights.pop() if len(heights) == 1 else None

    def check_agreement(self) -> list[str]:
        """Return a list of divergence descriptions (empty when all nodes agree)."""
        problems: list[str] = []
        roots = {n.state.state_root() for n in self.nodes}
        if len(roots) > 1:
            problems.append(f"state roots differ: {sorted(r[:12] for r in roots)}")
        heights = {n.head_height for n in self.nodes}
        if len(heights) > 1:
            problems.append(f"heights differ: {sorted(heights)}")
        else:
            h = heights.pop()
            from .blocks import header_hash

            for height in range(1, h + 1):
                hashes = {
                    header_hash(n.store.get_block(height)["header"])
                    for n in self.nodes
                    if n.store.get_block(height)
                }
                if len(hashes) > 1:
                    problems.append(f"blocks differ at height {height}")
        return problems

    def close(self) -> None:
        for node in self.nodes:
            try:
                node.transport = None
                node.store.close()
            except Exception:
                pass


def make_cluster(
    validators: list[Keypair],
    *,
    slot_ms: int = 200,
    epoch_len: int = 10,
    allocations: dict[str, int] | None = None,
    chain_id: str = "harvest-harness",
    min_fee: int = 1,
    root: str | Path | None = None,
    genesis: Genesis | None = None,
) -> Cluster:
    """One `Node` per validator key, each with its own SQLite store, on one in-process network."""
    if genesis is None:
        genesis = default_genesis(
            validators,
            slot_ms=slot_ms,
            epoch_len=epoch_len,
            allocations=allocations,
            chain_id=chain_id,
            min_fee=min_fee,
        )
    base = Path(root) if root is not None else Path(tempfile.mkdtemp(prefix="harvest-cluster-"))
    network = InProcessNetwork()
    nodes: list[Node] = []
    for i, kp in enumerate(validators):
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
        store = Store(base / config.data_dir / "chain.db")
        node = Node(config, genesis, kp, store, now_ms=0)
        network.attach(node, sync=False)
        nodes.append(node)
    return Cluster(network=network, nodes=nodes, genesis=genesis, root=base)


__all__ = ["InProcessNetwork", "Cluster", "make_cluster", "default_genesis", "Hook"]
