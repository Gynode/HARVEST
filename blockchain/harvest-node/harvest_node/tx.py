"""Transaction envelopes: ids, signing and builders (network_spec.md §4)."""

from __future__ import annotations

from typing import Any

from .blocks import TX_TAG
from .encoding import domain_hash
from .keys import Keypair, account_id_of, is_hex

TX_TYPES = ("Transfer", "BridgeIn", "BridgeOut", "SetValidators")


class TxError(ValueError):
    """A transaction could not be built or is malformed."""


def tx_id_bytes(body: dict[str, Any]) -> bytes:
    return domain_hash(TX_TAG, body)


def tx_id_of(body: dict[str, Any]) -> str:
    return tx_id_bytes(body).hex()


def signature_message(tx_id_hex: str) -> bytes:
    """Signature message = "harvest-tx-v1\\n" || the 32-byte tx id."""
    return TX_TAG.encode("ascii") + b"\n" + bytes.fromhex(tx_id_hex)


def make_tx(tx_type: str, body: dict[str, Any]) -> dict[str, Any]:
    if tx_type not in TX_TYPES:
        raise TxError(f"unknown transaction type {tx_type!r}")
    return {"type": tx_type, "body": body, "id": tx_id_of(body), "signatures": []}


def attach_signature(tx: dict[str, Any], kp: Keypair) -> dict[str, Any]:
    """Append a signature by `kp` over the transaction id (mutates and returns tx)."""
    sig = kp.sign(signature_message(tx["id"])).hex()
    tx["signatures"].append({"pubkey": kp.pubkey_hex, "signature": sig})
    return tx


def signed_tx(tx_type: str, body: dict[str, Any], signers: list[Keypair]) -> dict[str, Any]:
    tx = make_tx(tx_type, body)
    for kp in signers:
        attach_signature(tx, kp)
    return tx


def build_transfer(kp: Keypair, to: str, amount: int, fee: int, nonce: int) -> dict[str, Any]:
    if not is_hex(to, 56):
        raise TxError("to: must be a 56-hex account id")
    body = {"from": kp.account_id, "to": to, "amount": amount, "fee": fee, "nonce": nonce}
    return signed_tx("Transfer", body, [kp])


def build_bridge_out(kp: Keypair, amount: int, fee: int, nonce: int) -> dict[str, Any]:
    body = {"from": kp.account_id, "amount": amount, "fee": fee, "nonce": nonce}
    return signed_tx("BridgeOut", body, [kp])


def build_bridge_in(
    submitter: Keypair,
    *,
    l1_tx_id: str,
    l1_output_index: int,
    l1_block_hash: str,
    l1_block_no: int,
    l1_slot: int,
    lock_owner: str,
    sidechain_recipient: str,
    amount: int,
) -> dict[str, Any]:
    body = {
        "l1_tx_id": l1_tx_id,
        "l1_output_index": l1_output_index,
        "l1_block_hash": l1_block_hash,
        "l1_block_no": l1_block_no,
        "l1_slot": l1_slot,
        "lock_owner": lock_owner,
        "sidechain_recipient": sidechain_recipient,
        "amount": amount,
    }
    return signed_tx("BridgeIn", body, [submitter])


def build_set_validators(
    signers: list[Keypair], new_set: list[dict[str, str]], effective_epoch: int
) -> dict[str, Any]:
    body = {"new_set": new_set, "effective_epoch": effective_epoch}
    return signed_tx("SetValidators", body, signers)


__all__ = [
    "TX_TYPES",
    "TxError",
    "tx_id_bytes",
    "tx_id_of",
    "signature_message",
    "make_tx",
    "attach_signature",
    "signed_tx",
    "build_transfer",
    "build_bridge_out",
    "build_bridge_in",
    "build_set_validators",
    "account_id_of",
]
