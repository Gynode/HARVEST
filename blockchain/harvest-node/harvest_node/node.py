"""The node: ledger state, mempool, slot-timed production and PoA consensus (M2 + M3).

Consensus rules are `network_spec.md` §3.1–3.2: a slot's leader proposes one block on
the highest finalised block; validators endorse at most one block per finalised
parent and persist the endorsement before sending it; a block finalises when it
carries `q_e` distinct endorsements from `V_e`; evidence of equivocation is recorded
and the equivocator's blocks and endorsements are refused; two conflicting finalised
blocks are a safety failure and the node halts.

The transport (gossip) is pluggable: `attach_transport(net)` accepts either the
socket layer (`p2p.PeerManager`) or the in-process network in `harness.py`.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any

from .blocks import (
    header_hash,
    make_endorsement,
    make_evidence,
    make_header,
    sign_block,
    validate_evidence,
    validate_header_shape,
    verify_block_signature,
    verify_endorsement,
)
from .config import NodeConfig
from .genesis import Genesis, genesis_hash, load_genesis
from .keys import Keypair, is_hex, load_keystore
from .ledger import (
    LedgerError,
    State,
    TxContext,
    activate_pending,
    apply_tx,
    execute_block_txs,
    genesis_state,
    tx_envelope,
    validate_block,
    verify_finality_certificate,
)
from .schedule import Schedule, slot_at
from .storage import Store
from .tx import TxError

MAX_FUTURE_BLOCKS = 256
MAX_ORPHAN_ENDORSEMENTS = 4096


class NodeError(RuntimeError):
    """A node operation failed (bad config, bad transaction, inconsistent store)."""


class Node:
    """One node process: finalised state, candidates, mempool, store and transport."""

    def __init__(
        self,
        config: NodeConfig,
        genesis: Genesis,
        kp: Keypair,
        store: Store,
        bridge_view=None,
        now_ms: int | None = None,
    ) -> None:
        self.config = config
        self.genesis = genesis
        self.kp = kp
        self.store = store
        self.bridge_view = bridge_view
        self.lock = threading.RLock()
        self.now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        self.transport: Any = None

        if store.is_initialised():
            if store.get_meta("genesis_hash") != genesis_hash(genesis):
                store.close()
                raise NodeError("store was initialised with a different genesis")
            try:
                state, schedule, head_hash, head_height = store.load_chain(
                    genesis, bridge_view=bridge_view
                )
                last = store.last_block()
            except Exception:
                store.close()
                raise
            head_slot = last["header"]["slot"] if last is not None else -1
        else:
            try:
                store.initialise(genesis)
            except Exception:
                store.close()
                raise
            state = genesis_state(genesis)
            schedule = Schedule.from_genesis(genesis)
            head_hash = genesis_hash(genesis)
            head_height = 0
            head_slot = -1

        self.state: State = state
        self.schedule: Schedule = schedule
        self.head_hash: str = head_hash
        self.head_height: int = head_height
        self.head_slot: int = head_slot
        self.mempool: dict[str, dict[str, Any]] = {}
        self._last_slot_attempted = -1
        self.last_proposed: dict[str, Any] | None = None

        # M3 consensus state
        self.halted = False
        self.halt_reason: str | None = None
        # candidates for height head_height + 1: hash -> {"block", "hash", "endorsements"}
        self.candidates: dict[str, dict[str, Any]] = {}
        self.future_blocks: dict[str, dict[str, Any]] = {}
        self.orphan_endorsements: dict[str, dict[str, dict[str, Any]]] = {}
        self.evidence: list[dict[str, Any]] = []
        self._evidence_seen: set[tuple[str, str]] = set()
        # (height, slot, producer) -> (header, signature, block hash) of validly signed headers seen
        self.seen_headers: dict[tuple[int, int, str], tuple[dict[str, Any], str, str]] = {}
        self._catchup_requested_at: int | None = None

    @classmethod
    def open(
        cls,
        config: NodeConfig,
        base_dir: str | Path,
        passphrase: str,
        bridge_view=None,
        now_ms: int | None = None,
    ) -> "Node":
        base = Path(base_dir)
        genesis = load_genesis(base / config.genesis_path)
        kp = load_keystore(base / config.key_file, passphrase)
        store = Store(base / config.data_dir / "chain.db")
        return cls(config, genesis, kp, store, bridge_view=bridge_view, now_ms=now_ms)

    # -- transport ----------------------------------------------------------

    def attach_transport(self, transport: Any) -> None:
        with self.lock:
            self.transport = transport

    def _broadcast(self, msg: dict[str, Any]) -> None:
        transport = self.transport
        if transport is not None:
            transport.broadcast(self, msg)

    def _send_to(self, peer: Any, msg: dict[str, Any]) -> None:
        transport = self.transport
        if transport is not None and peer is not None:
            transport.send(self, peer, msg)

    def _request_catchup(self) -> None:
        # At most one request per head height; reset when the head advances.
        if self._catchup_requested_at == self.head_height:
            return
        self._catchup_requested_at = self.head_height
        self._broadcast({"type": "GetBlocks", "from_height": self.head_height + 1})

    # -- schedule helpers ---------------------------------------------------

    def effective_schedule(self, epoch: int) -> Schedule:
        """The validator set in force for `epoch`, including an activated pending change."""
        _state, schedule, _activated = activate_pending(self.state, self.schedule, epoch)
        return schedule

    def is_validator(self, epoch: int) -> bool:
        return self.kp.pubkey_hex in {v.pubkey for v in self.effective_schedule(epoch).validators(epoch)}

    def epoch_at(self, now_ms: int) -> int:
        return slot_at(now_ms, self.genesis.slot_ms) // self.genesis.epoch_len

    def _activate(self, epoch: int) -> tuple[State, Schedule]:
        state, schedule, _activated = activate_pending(self.state, self.schedule, epoch)
        return state, schedule

    def _halt(self, reason: str) -> None:
        if not self.halted:
            self.halted = True
            self.halt_reason = reason
            print(f"ALERT {self.config.name}: halting — {reason}", file=sys.stderr, flush=True)

    # -- transactions -------------------------------------------------------

    def _admit_tx(self, tx: Any) -> str:
        """Validate a transaction against the current state and add it to the mempool."""
        try:
            _tx_type, tx_id, _body, _sigs = tx_envelope(tx)
        except LedgerError as exc:
            raise TxError(str(exc)) from exc
        if tx_id in self.mempool:
            raise TxError("transaction is already in the mempool")
        epoch = self.epoch_at(self.now_ms)
        work = self.state.copy()
        ctx = TxContext(
            genesis=self.genesis,
            schedule=self.effective_schedule(epoch),
            epoch=epoch,
            producer=self.kp.pubkey_hex,
            bridge_view=self.bridge_view,
        )
        try:
            apply_tx(work, tx, ctx)
        except LedgerError as exc:
            raise TxError(str(exc)) from exc
        self.mempool[tx_id] = tx
        return tx_id

    def submit_tx(self, tx: Any) -> str:
        """Validate a transaction against the current state, queue and gossip it."""
        with self.lock:
            tx_id = self._admit_tx(tx)
            self._broadcast({"type": "NewTx", "tx": tx})
            return tx_id

    def _handle_tx(self, tx: Any) -> None:
        if not isinstance(tx, dict):
            return
        try:
            self._admit_tx(tx)
        except TxError:
            return
        self._broadcast({"type": "NewTx", "tx": tx})

    def _prune_mempool(self) -> None:
        """Drop queued transactions that no longer apply against the finalised state."""
        epoch = self.epoch_at(self.now_ms)
        schedule = self.effective_schedule(epoch)
        work = self.state.copy()
        keep: dict[str, dict[str, Any]] = {}
        for tx_id, tx in self.mempool.items():
            trial = work.copy()
            ctx = TxContext(
                genesis=self.genesis,
                schedule=schedule,
                epoch=epoch,
                producer=self.kp.pubkey_hex,
                bridge_view=self.bridge_view,
            )
            try:
                apply_tx(trial, tx, ctx)
            except LedgerError:
                continue
            work = trial
            keep[tx_id] = tx
        self.mempool = keep

    # -- evidence and equivocation -----------------------------------------

    def _equivocators(self) -> set[str]:
        """Validators known to have equivocated: state record plus held evidence."""
        eq = set(self.state.equivocators)
        for item in self.evidence:
            who = validate_evidence(item, genesis=self.genesis, schedule=self.schedule)
            if who is not None:
                eq.add(who)
        return eq

    def _add_evidence(self, item: Any, *, gossip: bool = True) -> bool:
        who = validate_evidence(item, genesis=self.genesis, schedule=self.schedule)
        if who is None:
            return False
        try:
            h1 = header_hash(item["a"]["header"])
            h2 = header_hash(item["b"]["header"])
        except Exception:
            return False
        key = (min(h1, h2), max(h1, h2))
        if key in self._evidence_seen:
            return False
        self._evidence_seen.add(key)
        self.evidence.append(item)
        if gossip:
            self._broadcast({"type": "Evidence", "item": item})
        return True

    def _observe_header(self, block: Any) -> None:
        """Record validly signed headers; two distinct ones for one (height, slot, producer)
        are equivocation evidence."""
        if not isinstance(block, dict):
            return
        header = block.get("header")
        signature = block.get("producer_signature")
        if validate_header_shape(header, self.genesis):
            return
        if not isinstance(signature, str) or not verify_block_signature(header, signature):
            return
        key = (header["height"], header["slot"], header["producer"])
        bhash = header_hash(header)
        prev = self.seen_headers.get(key)
        if prev is None:
            self.seen_headers[key] = (header, signature, bhash)
            return
        if prev[2] == bhash:
            return
        item = make_evidence(prev[0], prev[1], header, signature)
        self._add_evidence(item)

    # -- block production ---------------------------------------------------

    def build_candidate(self, slot: int) -> dict[str, Any] | None:
        if self.halted:
            return None
        epoch = slot // self.genesis.epoch_len
        # A pending validator-set change effective at this epoch is applied at the
        # start of the block (validate_block does the same), so the state root is
        # computed over the activated state — `pending` cleared and the new
        # schedule in force. Building on the un-activated state produced a root
        # the node's own validator rejected, freezing the chain at the boundary.
        base_state, schedule = self._activate(epoch)
        if schedule.leader(slot).pubkey != self.kp.pubkey_hex:
            return None
        if self.head_slot >= 0 and slot <= self.head_slot:
            return None
        base_state = base_state.copy()
        equivocators = self._equivocators()
        if self.kp.pubkey_hex in equivocators:
            return None
        evidence_items: list[dict[str, Any]] = []
        for item in self.evidence:
            who = validate_evidence(item, genesis=self.genesis, schedule=schedule)
            if who is None or who in base_state.equivocators:
                continue
            base_state.equivocators.add(who)
            evidence_items.append(item)
        accepted: list[dict[str, Any]] = []
        height = self.head_height + 1
        work = base_state
        for tx in list(self.mempool.values()):
            candidate = accepted + [tx]
            try:
                work, _entries = execute_block_txs(
                    base_state,
                    schedule,
                    self.genesis,
                    height=height,
                    slot=slot,
                    epoch=epoch,
                    producer=self.kp.pubkey_hex,
                    transactions=candidate,
                    bridge_view=self.bridge_view,
                )
            except LedgerError:
                continue
            accepted = candidate
        header = make_header(
            self.genesis,
            height=self.head_height + 1,
            slot=slot,
            parent_hash=self.head_hash,
            producer=self.kp.pubkey_hex,
            tx_ids=[tx["id"] for tx in accepted],
            state_root=work.state_root(),
            l1_ref=None,
            evidence=evidence_items,
        )
        return {
            "header": header,
            "producer_signature": sign_block(header, self.kp.private_key),
            "transactions": accepted,
            "endorsements": [],
        }

    def _candidate_for_head(self) -> dict[str, Any] | None:
        cands = [
            c
            for c in self.candidates.values()
            if c["block"]["header"]["parent_hash"] == self.head_hash
            and c["block"]["header"]["height"] == self.head_height + 1
        ]
        if not cands:
            return None
        recorded = self.store.get_endorsement(self.head_hash)
        if recorded is not None:
            for c in cands:
                if c["hash"] == recorded["block_hash"]:
                    return c
        cands.sort(key=lambda c: (-len(c["endorsements"]), c["hash"]))
        return cands[0]

    def tick(self, now_ms: int) -> dict[str, Any] | None:
        """Advance the node to `now_ms`: request catch-up if lagging, and if this node
        is the slot's leader propose (or re-propose) the block for `head + 1`.

        Calling it twice in the same slot does nothing the second time.
        """
        with self.lock:
            self.now_ms = now_ms
            slot = slot_at(now_ms, self.genesis.slot_ms)
            if slot <= self._last_slot_attempted:
                return None
            self._last_slot_attempted = slot
            if self.halted:
                return None
            epoch = slot // self.genesis.epoch_len
            _state, schedule = self._activate(epoch)
            if schedule.leader(slot).pubkey != self.kp.pubkey_hex:
                return None
            if self.head_slot >= 0 and slot <= self.head_slot:
                return None
            existing = self._candidate_for_head()
            if existing is not None:
                # Stalled height: re-propose the candidate we hold rather than
                # invent a second block for this height.
                self.last_proposed = existing["block"]
                self._broadcast({"type": "NewBlock", "block": existing["block"]})
                for endorsement in existing["block"].get("endorsements", []):
                    self._broadcast(
                        {"type": "NewEndorsement", "block_hash": existing["hash"], "endorsement": endorsement}
                    )
                return existing["block"]
            block = self.build_candidate(slot)
            if block is None:
                return None
            try:
                validate_block(
                    self.state,
                    self.schedule,
                    self.genesis,
                    block,
                    parent_hash=self.head_hash,
                    parent_height=self.head_height,
                    parent_slot=self.head_slot,
                    bridge_view=self.bridge_view,
                    require_certificate=False,
                )
            except LedgerError as exc:
                raise NodeError(f"{self.config.name}: own candidate failed validation: {exc}") from exc
            self.last_proposed = block
            self._adopt_candidate(block, gossip=True)
            return block

    def _adopt_candidate(self, block: dict[str, Any], *, gossip: bool) -> None:
        bhash = header_hash(block["header"])
        if bhash in self.candidates:
            return
        # Mutate in place so the producer's own `block` object is the candidate
        # (its own endorsement is appended to that same dict).
        block["endorsements"] = []
        self.candidates[bhash] = {"block": block, "hash": bhash, "endorsements": {}}
        # Record this validator's own endorsement (persisted) before anything is sent,
        # so it is part of the certificate even if peers answer re-entrantly.
        self._maybe_endorse(bhash, gossip=False)
        if gossip:
            self._broadcast({"type": "NewBlock", "block": block})
            for endorsement in list(block["endorsements"]):
                self._broadcast(
                    {"type": "NewEndorsement", "block_hash": bhash, "endorsement": endorsement}
                )
        self._try_finalise(bhash)

    def _maybe_endorse(self, bhash: str, *, gossip: bool = True) -> None:
        """Honest endorsement rule (spec §3): one block per finalised parent, parent is
        finalised head, block valid, persisted before it is sent."""
        cand = self.candidates.get(bhash)
        if cand is None or self.halted:
            return
        header = cand["block"]["header"]
        parent = header["parent_hash"]
        if parent != self.head_hash or header["height"] != self.head_height + 1:
            return
        if self.kp.pubkey_hex in self._equivocators():
            return
        epoch = header["epoch"]
        _state, schedule = self._activate(epoch)
        if self.kp.pubkey_hex not in {v.pubkey for v in schedule.validators(epoch)}:
            return
        recorded = self.store.get_endorsement(parent)
        if recorded is not None:
            if recorded["block_hash"] == bhash:
                self._add_endorsement(
                    bhash,
                    {"validator": recorded["validator"], "signature": recorded["signature"]},
                    gossip=gossip,
                )
            return
        endorsement = make_endorsement(bhash, self.kp.pubkey_hex, self.kp.private_key)
        self.store.record_endorsement(parent, bhash, header["slot"], endorsement)
        self._add_endorsement(bhash, endorsement, gossip=gossip)

    def _add_endorsement(self, bhash: str, endorsement: Any, *, gossip: bool) -> bool:
        if not verify_endorsement(bhash, endorsement):
            return False
        validator = endorsement["validator"]
        cand = self.candidates.get(bhash)
        if cand is None:
            orphans = self.orphan_endorsements.setdefault(bhash, {})
            if len(self.orphan_endorsements) > MAX_ORPHAN_ENDORSEMENTS:
                return False
            if validator in orphans:
                return False
            orphans[validator] = endorsement
            return False
        if validator in cand["endorsements"]:
            return False
        header = cand["block"]["header"]
        epoch = header["epoch"]
        _state, schedule = self._activate(epoch)
        if validator not in {v.pubkey for v in schedule.validators(epoch)}:
            return False
        if validator in self._equivocators():
            return False
        cand["endorsements"][validator] = endorsement
        cand["block"]["endorsements"] = [cand["endorsements"][k] for k in sorted(cand["endorsements"])]
        if gossip:
            self._broadcast({"type": "NewEndorsement", "block_hash": bhash, "endorsement": endorsement})
        return True

    def _try_finalise(self, bhash: str) -> None:
        cand = self.candidates.get(bhash)
        if cand is None or self.halted:
            return
        block = cand["block"]
        header = block["header"]
        if header["parent_hash"] != self.head_hash or header["height"] != self.head_height + 1:
            return
        epoch = header["epoch"]
        _state, schedule = self._activate(epoch)
        validators = {v.pubkey for v in schedule.validators(epoch)}
        equivocators = self._equivocators()
        endorsers = [k for k in cand["endorsements"] if k in validators and k not in equivocators]
        if len(endorsers) < schedule.quorum(epoch):
            return
        try:
            result = validate_block(
                self.state,
                self.schedule,
                self.genesis,
                block,
                parent_hash=self.head_hash,
                parent_height=self.head_height,
                parent_slot=self.head_slot,
                bridge_view=self.bridge_view,
                require_certificate=True,
            )
        except LedgerError:
            return
        self._advance_head(block, result)
        self._broadcast({"type": "NewBlock", "block": block})

    def _advance_head(self, block: dict[str, Any], result: Any) -> None:
        self.store.append_block(block, result)
        self.state = result.state
        self.schedule = result.schedule
        self.head_hash = result.block_hash
        self.head_height = block["header"]["height"]
        self.head_slot = block["header"]["slot"]
        for tx in block.get("transactions", []):
            if isinstance(tx, dict):
                self.mempool.pop(tx.get("id"), None)
        self._prune_mempool()
        self._catchup_requested_at = None
        self.candidates = {
            h: c
            for h, c in self.candidates.items()
            if c["block"]["header"]["parent_hash"] == self.head_hash
            and c["block"]["header"]["height"] == self.head_height + 1
        }
        # A candidate for the new height may already have been gossiped early.
        ready = [
            b
            for b in list(self.future_blocks.values())
            if isinstance(b, dict)
            and isinstance(b.get("header"), dict)
            and b["header"].get("parent_hash") == self.head_hash
            and b["header"].get("height") == self.head_height + 1
        ]
        for future in ready:
            try:
                self.future_blocks.pop(header_hash(future["header"]), None)
            except Exception:
                continue
            self._ingest_block(future, gossip=False)

    # -- receiving blocks, endorsements -------------------------------

    def _check_conflict(self, block: dict[str, Any]) -> None:
        """Two conflicting *finalised* blocks at one height is a safety failure: halt."""
        header = block.get("header")
        try:
            stored = self.store.get_block(header["height"])
        except Exception:
            return
        if stored is None:
            return
        if header_hash(header) == header_hash(stored["header"]):
            return
        try:
            certified = verify_finality_certificate(
                block, self.schedule, header["epoch"], self.state.equivocators
            )
        except Exception:
            certified = False
        if certified:
            self._halt(f"conflicting finalised block at height {header['height']}")

    def _ingest_block(self, block: Any, *, gossip: bool) -> None:
        if self.halted or not isinstance(block, dict):
            return
        header = block.get("header")
        if not isinstance(header, dict):
            return
        self._observe_header(block)
        if self.halted:
            return
        if validate_header_shape(header, self.genesis):
            return
        bhash = header_hash(header)
        height = header["height"]
        if height <= self.head_height:
            self._check_conflict(block)
            return
        if header["parent_hash"] != self.head_hash or height != self.head_height + 1:
            if height > self.head_height + 1:
                if len(self.future_blocks) < MAX_FUTURE_BLOCKS:
                    self.future_blocks[bhash] = block
                self._request_catchup()
            return
        if bhash in self.candidates:
            carried = block.get("endorsements")
            if isinstance(carried, list):
                for endorsement in carried:
                    self._add_endorsement(bhash, endorsement, gossip=False)
            self._try_finalise(bhash)
            return
        if header["producer"] in self._equivocators():
            return
        try:
            validate_block(
                self.state,
                self.schedule,
                self.genesis,
                block,
                parent_hash=self.head_hash,
                parent_height=self.head_height,
                parent_slot=self.head_slot,
                bridge_view=self.bridge_view,
                require_certificate=False,
            )
        except (LedgerError, KeyError, TypeError, ValueError):
            return
        # Endorsements carried by the same message (e.g. a rebroadcast finalised block).
        carried = block.get("endorsements")
        self._adopt_candidate(block, gossip=gossip)
        if isinstance(carried, list):
            for endorsement in carried:
                self._add_endorsement(bhash, endorsement, gossip=False)
            self._try_finalise(bhash)
        # Any orphan endorsements that arrived before this block.
        for endorsement in list(self.orphan_endorsements.pop(bhash, {}).values()):
            self._add_endorsement(bhash, endorsement, gossip=False)
        self._try_finalise(bhash)

    def _handle_endorsement(self, block_hash: Any, endorsement: Any) -> None:
        if self.halted:
            return
        if not isinstance(block_hash, str) or not is_hex(block_hash, 64):
            return
        if not verify_endorsement(block_hash, endorsement):
            return
        if block_hash in self.candidates:
            if self._add_endorsement(block_hash, endorsement, gossip=True):
                self._try_finalise(block_hash)
            return
        orphans = self.orphan_endorsements.setdefault(block_hash, {})
        if len(self.orphan_endorsements) > MAX_ORPHAN_ENDORSEMENTS:
            self.orphan_endorsements.pop(block_hash, None)
            return
        validator = endorsement["validator"]
        if validator in orphans:
            return
        orphans[validator] = endorsement
        if block_hash in self.future_blocks:
            future = self.future_blocks[block_hash]
            self._ingest_block(future, gossip=False)
        else:
            self._request_catchup()

    def _handle_blocks(self, blocks: Any) -> None:
        if self.halted or not isinstance(blocks, list):
            return
        for block in blocks[:500]:
            if self.halted:
                break
            if not isinstance(block, dict):
                continue
            header = block.get("header")
            if not isinstance(header, dict):
                continue
            self._observe_header(block)
            height = header.get("height")
            if not isinstance(height, int) or isinstance(height, bool):
                continue
            if height <= self.head_height:
                self._check_conflict(block)
                continue
            if height != self.head_height + 1 or header.get("parent_hash") != self.head_hash:
                self._request_catchup()
                break
            try:
                result = validate_block(
                    self.state,
                    self.schedule,
                    self.genesis,
                    block,
                    parent_hash=self.head_hash,
                    parent_height=self.head_height,
                    parent_slot=self.head_slot,
                    bridge_view=self.bridge_view,
                )
            except (LedgerError, KeyError, TypeError, ValueError):
                break
            self._advance_head(block, result)

    # -- message dispatch ---------------------------------------------------

    def handle_message(self, msg: Any, peer: Any = None) -> dict[str, Any] | None:
        """Process one protocol message; returns a direct reply (e.g. Blocks) or None."""
        if not isinstance(msg, dict):
            return None
        msg_type = msg.get("type")
        with self.lock:
            if msg_type == "GetBlocks":
                from_height = msg.get("from_height")
                if not isinstance(from_height, int) or isinstance(from_height, bool) or from_height < 0:
                    return None
                return {
                    "type": "Blocks",
                    "blocks": self.store.get_blocks_from(max(1, from_height)),
                }
            if self.halted:
                return None
            if msg_type == "Blocks":
                self._handle_blocks(msg.get("blocks"))
            elif msg_type == "NewBlock":
                self._ingest_block(msg.get("block"), gossip=True)
            elif msg_type == "NewEndorsement":
                self._handle_endorsement(msg.get("block_hash"), msg.get("endorsement"))
            elif msg_type == "NewTx":
                self._handle_tx(msg.get("tx"))
            elif msg_type == "Evidence":
                self._add_evidence(msg.get("item"))
            return None

    # -- views for the API --------------------------------------------------

    def status(self) -> dict[str, Any]:
        with self.lock:
            slot = slot_at(self.now_ms, self.genesis.slot_ms)
            epoch = slot // self.genesis.epoch_len
            schedule = self.effective_schedule(epoch)
            leader = schedule.leader(slot)
            return {
                "chain_id": self.genesis.chain_id,
                "genesis_hash": genesis_hash(self.genesis),
                "name": self.config.name,
                "validator_pubkey": self.kp.pubkey_hex,
                "account_id": self.kp.account_id,
                "height": self.head_height,
                "head_hash": self.head_hash,
                "state_root": self.state.state_root(),
                "slot": slot,
                "epoch": epoch,
                "slot_ms": self.genesis.slot_ms,
                "epoch_len": self.genesis.epoch_len,
                "min_fee": self.genesis.min_fee,
                "validators": [v.name for v in schedule.validators(epoch)],
                "quorum": schedule.quorum(epoch),
                "leader": leader.name,
                "is_leader": leader.pubkey == self.kp.pubkey_hex,
                "is_validator": self.kp.pubkey_hex in {v.pubkey for v in schedule.validators(epoch)},
                "total_supply": self.state.total_supply,
                "mempool_size": len(self.mempool),
                "pending_change": self.state.pending,
                "halted": self.halted,
                "halt_reason": self.halt_reason,
                "candidates": len(self.candidates),
                "equivocators": sorted(self._equivocators()),
            }

    def account(self, account: str) -> dict[str, Any]:
        with self.lock:
            return {
                "account": account,
                "balance": self.state.balance(account),
                "nonce": self.state.nonce(account),
            }

    # Store reads go through the node lock: the HTTP handler threads, P2P reader
    # threads and the block-production thread share one SQLite connection.

    def latest_block(self) -> dict[str, Any] | None:
        with self.lock:
            return self.store.last_block()

    def block(self, height: int) -> dict[str, Any] | None:
        with self.lock:
            return self.store.get_block(height)

    def receipts(self, account: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            return self.store.get_receipts(account)
