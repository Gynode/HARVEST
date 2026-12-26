"""Shared fixtures for the harvest-node tests."""

from __future__ import annotations

from typing import Any

from harvest_node.blocks import header_hash, make_endorsement, make_header, sign_block, validate_evidence
from harvest_node.genesis import Genesis, parse_genesis
from harvest_node.keys import Keypair, generate_keypair
from harvest_node.ledger import State, TxContext, activate_pending, execute_block_txs, genesis_state
from harvest_node.schedule import Schedule, ValidatorSetChange


def keys(n: int = 3) -> list[Keypair]:
    return [generate_keypair() for _ in range(n)]


def validators_json(ks: list[Keypair], prefix: str = "nh") -> list[dict[str, str]]:
    return [{"name": f"{prefix}-{i + 1}", "pubkey": kp.pubkey_hex} for i, kp in enumerate(ks)]


def genesis_for(
    ks: list[Keypair],
    *,
    allocations: dict[str, int] | None = None,
    slot_ms: int = 5000,
    epoch_len: int = 60,
    min_fee: int = 1,
    policy_id: str = "aa" * 28,
    asset_name: str = "",
    depth: int = 2,
) -> Genesis:
    data = {
        "version": 1,
        "chain_id": "harvest-test",
        "slot_ms": slot_ms,
        "epoch_len": epoch_len,
        "min_fee": min_fee,
        "validators": validators_json(ks),
        "allocations": allocations or {},
        "bridge": {
            "l1_network": "devnet",
            "hrv_policy_id": policy_id,
            "hrv_asset_name": asset_name,
            "lock_address": "devnet-lock",
            "confirmation_depth": depth,
        },
    }
    return parse_genesis(data)


def slot_ms_for(slot: int, slot_ms: int = 5000) -> int:
    return slot * slot_ms


class FakeBridgeView:
    """A stand-in for the M4 L1 follower: final locks keyed by (l1_tx_id, output_index)."""

    def __init__(self) -> None:
        self.locks: dict[tuple[str, int], dict[str, Any]] = {}

    def add(
        self,
        l1_tx_id: str,
        l1_output_index: int,
        *,
        amount: int,
        owner: str,
        recipient: str,
        policy_id: str = "aa" * 28,
        asset_name: str = "",
        l1_block_hash: str = "bb" * 32,
        l1_block_no: int = 100,
        l1_slot: int = 1000,
        final: bool = True,
    ) -> dict[str, Any]:
        record = {
            "l1_tx_id": l1_tx_id,
            "l1_output_index": l1_output_index,
            "l1_block_hash": l1_block_hash,
            "l1_block_no": l1_block_no,
            "l1_slot": l1_slot,
            "policy_id": policy_id,
            "asset_name": asset_name,
            "amount": amount,
            "owner": owner,
            "sidechain_recipient": recipient,
            "final": final,
        }
        self.locks[(l1_tx_id, l1_output_index)] = record
        return record

    def get_final_lock(self, l1_tx_id: str, l1_output_index: int) -> dict[str, Any] | None:
        return self.locks.get((l1_tx_id, l1_output_index))


def build_block(
    genesis: Genesis,
    state: State,
    schedule: Schedule,
    *,
    parent_hash: str,
    parent_height: int,
    slot: int,
    producer: Keypair,
    txs: list[dict[str, Any]] | None = None,
    bridge_view=None,
    endorsers: list[Keypair] | None = None,
    l1_ref: dict[str, Any] | None = None,
    evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a correctly signed block (header, state root, optional endorsements)."""
    txs = txs or []
    epoch = slot // genesis.epoch_len
    height = parent_height + 1
    activated_state, eff_schedule, _ = activate_pending(state, schedule, epoch)
    base_state = activated_state.copy()
    for item in evidence or []:
        equivocator = validate_evidence(item)
        if equivocator is not None:
            base_state.equivocators.add(equivocator)
    work, _entries = execute_block_txs(
        base_state,
        eff_schedule,
        genesis,
        height=height,
        slot=slot,
        epoch=epoch,
        producer=producer.pubkey_hex,
        transactions=txs,
        bridge_view=bridge_view,
    )
    header = make_header(
        genesis,
        height=height,
        slot=slot,
        parent_hash=parent_hash,
        producer=producer.pubkey_hex,
        tx_ids=[t["id"] for t in txs],
        state_root=work.state_root(),
        l1_ref=l1_ref,
        evidence=evidence,
    )
    bhash = header_hash(header)
    ends = []
    for kp in endorsers or []:
        ends.append(make_endorsement(bhash, kp.pubkey_hex, kp.private_key))
    return {
        "header": header,
        "producer_signature": sign_block(header, producer.private_key),
        "transactions": txs,
        "endorsements": ends,
    }


def quorum_endorsers(schedule: Schedule, validators: list[Keypair], slot: int) -> list[Keypair]:
    epoch = slot // (schedule.epoch_len if hasattr(schedule, "epoch_len") else 1)
    pubkeys = {v.pubkey for v in schedule.validators(epoch)}
    ts = [kp for kp in validators if kp.pubkey_hex in pubkeys]
    return ts[: schedule.quorum(epoch)]


class FakeView:
    pass


__all__ = [
    "keys",
    "validators_json",
    "genesis_for",
    "slot_ms_for",
    "FakeBridgeView",
    "build_block",
    "quorum_endorsers",
    "TxContext",
    "genesis_state",
    "ValidatorSetChange",
    "Schedule",
]
