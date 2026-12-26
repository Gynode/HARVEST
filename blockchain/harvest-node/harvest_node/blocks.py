"""Block headers, hashes, signatures, endorsements and evidence (network_spec.md §3)."""

from __future__ import annotations

from typing import Any

from .encoding import domain_hash, sha256_hex
from .genesis import Genesis
from .keys import KeystoreError, is_hex, verify_signature
from .schedule import ScheduleError

BLOCK_TAG = "harvest-block-v1"
TX_TAG = "harvest-tx-v1"
TXROOT_TAG = "harvest-txroot-v1"
STATE_TAG = "harvest-state-v1"
ENDORSE_TAG = "harvest-endorse-v1"
RECEIPT_TAG = "harvest-receipt-v1"
HELLO_TAG = "harvest-hello-v1"

HEADER_FIELDS = (
    "version",
    "chain_id",
    "height",
    "slot",
    "epoch",
    "parent_hash",
    "producer",
    "tx_root",
    "state_root",
    "l1_ref",
    "evidence",
)


def header_hash(header: dict[str, Any]) -> str:
    """block_hash = sha256("harvest-block-v1\\n" || canonical(header)), lower-case hex."""
    return domain_hash(BLOCK_TAG, header).hex()


def sign_block(header: dict[str, Any], private_key) -> str:
    """Producer signature: Ed25519 over the 32-byte block hash."""
    return private_key.sign(bytes.fromhex(header_hash(header))).hex()


def verify_block_signature(header: dict[str, Any], signature_hex: str) -> bool:
    producer = header.get("producer") if isinstance(header, dict) else None
    if not isinstance(producer, str):
        return False
    return verify_signature(producer, bytes.fromhex(header_hash(header)), signature_hex)


def endorsement_message(block_hash_hex: str) -> bytes:
    return ENDORSE_TAG.encode("ascii") + b"\n" + bytes.fromhex(block_hash_hex)


def make_endorsement(block_hash_hex: str, pubkey_hex: str, private_key) -> dict[str, str]:
    return {
        "validator": pubkey_hex,
        "signature": private_key.sign(endorsement_message(block_hash_hex)).hex(),
    }


def verify_endorsement(block_hash_hex: str, endorsement: Any) -> bool:
    if not isinstance(endorsement, dict):
        return False
    validator = endorsement.get("validator")
    signature = endorsement.get("signature")
    if not isinstance(validator, str) or not isinstance(signature, str):
        return False
    return verify_signature(validator, endorsement_message(block_hash_hex), signature)


def tx_root(tx_ids: list[str]) -> str:
    """Hash over the ordered list of transaction ids (not a Merkle tree — spec §3)."""
    return domain_hash(TXROOT_TAG, tx_ids).hex()


def compute_state_root(state_dict: dict[str, Any]) -> str:
    return domain_hash(STATE_TAG, state_dict).hex()


def make_header(
    genesis: Genesis,
    *,
    height: int,
    slot: int,
    parent_hash: str,
    producer: str,
    tx_ids: list[str],
    state_root: str,
    l1_ref: dict[str, Any] | None = None,
    evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "version": 1,
        "chain_id": genesis.chain_id,
        "height": height,
        "slot": slot,
        "epoch": slot // genesis.epoch_len,
        "parent_hash": parent_hash,
        "producer": producer,
        "tx_root": tx_root(tx_ids),
        "state_root": state_root,
        "l1_ref": l1_ref,
        "evidence": list(evidence) if evidence else [],
    }


def make_evidence(header_a: dict[str, Any], sig_a: str, header_b: dict[str, Any], sig_b: str) -> dict[str, Any]:
    return {"a": {"header": header_a, "signature": sig_a}, "b": {"header": header_b, "signature": sig_b}}


def validate_evidence(item: Any, genesis: Genesis | None = None, schedule: Any = None) -> str | None:
    """Return the equivocator's pubkey if `item` proves equivocation, else None.

    With `genesis` the two headers must also be well-formed headers of this chain
    (shape, version, chain id, epoch arithmetic); with `schedule` the signer must
    be the leader of that slot. Without those checks any key could sign two
    arbitrary objects and get itself recorded as an equivocator in state.
    """
    if not isinstance(item, dict):
        return None
    try:
        ha = item["a"]["header"]
        sa = item["a"]["signature"]
        hb = item["b"]["header"]
        sb = item["b"]["signature"]
    except (KeyError, TypeError):
        return None
    if not isinstance(ha, dict) or not isinstance(hb, dict):
        return None
    if not all(k in ha for k in ("producer", "height", "slot")) or not all(k in hb for k in ("producer", "height", "slot")):
        return None
    if genesis is not None:
        if validate_header_shape(ha, genesis) or validate_header_shape(hb, genesis):
            return None
        # bools are ints in Python; the shape check has already rejected them.
    if ha["producer"] != hb["producer"] or ha["height"] != hb["height"] or ha["slot"] != hb["slot"]:
        return None
    if schedule is not None and genesis is not None:
        if not isinstance(ha["slot"], int) or isinstance(ha["slot"], bool) or ha["slot"] < 0:
            return None
        try:
            leader = schedule.leader(ha["slot"])
        except (ScheduleError, ValueError, TypeError):
            return None
        if ha["producer"] != leader.pubkey:
            return None
    if header_hash(ha) == header_hash(hb):
        return None
    if not verify_block_signature(ha, sa) or not verify_block_signature(hb, sb):
        return None
    return ha["producer"]


def validate_l1_ref(ref: Any) -> bool:
    if not isinstance(ref, dict):
        return False
    return (
        isinstance(ref.get("block_hash"), str)
        and is_hex(ref["block_hash"], 64)
        and isinstance(ref.get("block_no"), int)
        and not isinstance(ref.get("block_no"), bool)
        and ref["block_no"] >= 0
        and isinstance(ref.get("slot"), int)
        and not isinstance(ref.get("slot"), bool)
        and ref["slot"] >= 0
    )


def validate_header_shape(header: Any, genesis: Genesis) -> list[str]:
    """Structural checks that do not need state. Returns a list of error strings."""
    errors: list[str] = []
    if not isinstance(header, dict):
        return ["header: must be an object"]
    for field in HEADER_FIELDS:
        if field not in header:
            errors.append(f"header: missing {field}")
    if errors:
        return errors
    extra = sorted(set(header) - set(HEADER_FIELDS))
    if extra:
        errors.append(f"header: unexpected field(s) {extra}")
    if header["version"] != 1:
        errors.append("header.version: must be 1")
    if header["chain_id"] != genesis.chain_id:
        errors.append("header.chain_id: does not match genesis")
    for field in ("height", "slot", "epoch"):
        if not isinstance(header[field], int) or isinstance(header[field], bool) or header[field] < 0:
            errors.append(f"header.{field}: must be a non-negative integer")
    if isinstance(header["slot"], int) and isinstance(header["epoch"], int):
        if header["epoch"] != header["slot"] // genesis.epoch_len:
            errors.append("header.epoch: does not equal slot // epoch_len")
    if not is_hex(header["parent_hash"], 64):
        errors.append("header.parent_hash: must be 64 hex chars")
    if not is_hex(header["producer"], 64):
        errors.append("header.producer: must be 64 hex chars")
    if not is_hex(header["tx_root"], 64):
        errors.append("header.tx_root: must be 64 hex chars")
    if not is_hex(header["state_root"], 64):
        errors.append("header.state_root: must be 64 hex chars")
    if header["l1_ref"] is not None and not validate_l1_ref(header["l1_ref"]):
        errors.append("header.l1_ref: must be null or {block_hash, block_no, slot}")
    if not isinstance(header["evidence"], list):
        errors.append("header.evidence: must be a list")
    return errors


def header_digest_for_signing(header: dict[str, Any]) -> bytes:
    return bytes.fromhex(header_hash(header))


def receipt_id(receipt_without_id: dict[str, Any]) -> str:
    return domain_hash(RECEIPT_TAG, receipt_without_id).hex()


__all__ = [
    "HEADER_FIELDS",
    "header_hash",
    "sign_block",
    "verify_block_signature",
    "make_endorsement",
    "verify_endorsement",
    "endorsement_message",
    "tx_root",
    "compute_state_root",
    "make_header",
    "make_evidence",
    "validate_evidence",
    "validate_l1_ref",
    "validate_header_shape",
    "receipt_id",
    "sha256_hex",
    "KeystoreError",
]
