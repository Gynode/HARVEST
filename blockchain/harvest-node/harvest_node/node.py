"""The single-node core: state, queue, block production on the slot schedule (M2)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from .blocks import header_hash, make_endorsement, make_header, sign_block
from .config import NodeConfig
from .genesis import Genesis, Validator, genesis_hash, load_genesis
from .keys import Keypair, load_keystore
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
)
from .schedule import Schedule, ValidatorSetChange, slot_at
from .storage import Store
from .tx import TxError


class NodeError(RuntimeError):
    """A node operation failed (bad config, bad transaction, inconsistent store)."""


class Node:
    """One node process. Holds the finalised state, the mempool and the store.

    A single node can finalise on its own only when it is the sole validator
    (quorum 1). With more validators it can propose a block but cannot reach
    quorum — gossip and endorsement collection are M3.
    """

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

    # -- schedule helpers ---------------------------------------------------

    def effective_schedule(self, epoch: int) -> Schedule:
        """The validator set in force for `epoch`, including an activated pending change."""
        pending = self.state.pending
        if pending is not None and epoch >= pending["effective_epoch"]:
            change = ValidatorSetChange(
                effective_epoch=pending["effective_epoch"],
                validators=tuple(
                    Validator(name=v["name"], pubkey=v["pubkey"])
                    for v in pending["validators"]
                ),
            )
            return self.schedule.with_change(change)
        return self.schedule

    def is_validator(self, epoch: int) -> bool:
        return self.kp.pubkey_hex in {v.pubkey for v in self.effective_schedule(epoch).validators(epoch)}

    def epoch_at(self, now_ms: int) -> int:
        return slot_at(now_ms, self.genesis.slot_ms) // self.genesis.epoch_len

    # -- transactions -------------------------------------------------------

    def submit_tx(self, tx: Any) -> str:
        """Validate a transaction against the current state and add it to the queue."""
        with self.lock:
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

    # -- block production ---------------------------------------------------

    def build_candidate(self, slot: int) -> dict[str, Any] | None:
        epoch = slot // self.genesis.epoch_len
        # A pending validator-set change effective at this epoch is applied at the
        # start of the block (validate_block does the same), so the state root is
        # computed over the activated state — `pending` cleared and the new
        # schedule in force. Building on the un-activated state produced a root
        # the node's own validator rejected, freezing the chain at the boundary.
        base_state, schedule, _activated = activate_pending(self.state, self.schedule, epoch)
        if schedule.leader(slot).pubkey != self.kp.pubkey_hex:
            return None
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
            evidence=[],
        )
        return {
            "header": header,
            "producer_signature": sign_block(header, self.kp.private_key),
            "transactions": accepted,
            "endorsements": [],
        }

    def tick(self, now_ms: int) -> dict[str, Any] | None:
        """Advance the node to `now_ms`. Produces and (if quorum allows) finalises one block.

        Calling it twice in the same slot does nothing the second time.
        """
        with self.lock:
            self.now_ms = now_ms
            slot = slot_at(now_ms, self.genesis.slot_ms)
            if slot <= self._last_slot_attempted:
                return None
            self._last_slot_attempted = slot
            epoch = slot // self.genesis.epoch_len
            _state, schedule, _activated = activate_pending(self.state, self.schedule, epoch)
            if schedule.leader(slot).pubkey != self.kp.pubkey_hex:
                return None
            block = self.build_candidate(slot)
            if block is None:
                return None
            bhash = header_hash(block["header"])
            block["endorsements"].append(
                make_endorsement(bhash, self.kp.pubkey_hex, self.kp.private_key)
            )
            if len(block["endorsements"]) >= schedule.quorum(epoch):
                self._finalise(block)
            self.last_proposed = block
            return block

    def _finalise(self, block: dict[str, Any]) -> None:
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
        self.store.append_block(block, result)
        self.state = result.state
        self.schedule = result.schedule
        self.head_hash = result.block_hash
        self.head_height = block["header"]["height"]
        self.head_slot = block["header"]["slot"]
        for tx in block["transactions"]:
            self.mempool.pop(tx["id"], None)
        self.last_proposed = block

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
            }

    def account(self, account: str) -> dict[str, Any]:
        with self.lock:
            return {
                "account": account,
                "balance": self.state.balance(account),
                "nonce": self.state.nonce(account),
            }

    # Store reads go through the node lock: the HTTP handler threads and the
    # block-production thread share one SQLite connection.

    def latest_block(self) -> dict[str, Any] | None:
        with self.lock:
            return self.store.last_block()

    def block(self, height: int) -> dict[str, Any] | None:
        with self.lock:
            return self.store.get_block(height)

    def receipts(self, account: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            return self.store.get_receipts(account)
