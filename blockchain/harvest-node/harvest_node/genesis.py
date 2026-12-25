"""Genesis file: loading, validation and the genesis hash (network_spec.md §5)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .encoding import canonical_json, sha256_hex

HEX_LOWER = set("0123456789abcdef")
L1_NETWORKS = frozenset({"preview", "preprod", "mainnet", "devnet"})


class GenesisError(ValueError):
    """The genesis file is malformed or violates a rule in network_spec.md §5."""


@dataclass(frozen=True)
class Validator:
    name: str
    pubkey: str  # 64 lower-case hex chars (32-byte Ed25519 public key)


@dataclass(frozen=True)
class BridgeParams:
    l1_network: str
    hrv_policy_id: str  # 56 lower-case hex chars (28 bytes)
    hrv_asset_name: str  # hex, may be ""
    lock_address: str
    confirmation_depth: int


@dataclass(frozen=True)
class Genesis:
    version: int
    chain_id: str
    slot_ms: int
    epoch_len: int
    min_fee: int
    validators: tuple[Validator, ...]
    allocations: dict[str, int]
    bridge: BridgeParams
    raw: dict[str, Any]  # the exact object that is hashed

    def to_dict(self) -> dict[str, Any]:
        return self.raw


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_hex(value: Any, length: int | None = None) -> bool:
    if not isinstance(value, str) or any(c not in HEX_LOWER for c in value):
        return False
    if length is not None and len(value) != length:
        return False
    return len(value) % 2 == 0


def validate_validator_list(validators: Any, *, where: str = "validators") -> tuple[Validator, ...]:
    """Validate a validator set: non-empty, unique names, unique 32-byte pubkeys."""
    if not isinstance(validators, list) or not validators:
        raise GenesisError(f"{where}: must be a non-empty list")
    parsed: list[Validator] = []
    names: set[str] = set()
    keys: set[str] = set()
    for i, entry in enumerate(validators):
        if not isinstance(entry, dict):
            raise GenesisError(f"{where}[{i}]: must be an object")
        name = entry.get("name")
        pubkey = entry.get("pubkey")
        if not isinstance(name, str) or not name:
            raise GenesisError(f"{where}[{i}].name: must be a non-empty string")
        if not _is_hex(pubkey, 64):
            raise GenesisError(f"{where}[{i}].pubkey: must be 64 lower-case hex chars")
        if name in names:
            raise GenesisError(f"{where}[{i}].name: duplicate name {name!r}")
        if pubkey in keys:
            raise GenesisError(f"{where}[{i}].pubkey: duplicate public key")
        names.add(name)
        keys.add(pubkey)
        parsed.append(Validator(name=name, pubkey=pubkey))
    return tuple(parsed)


def _require_keys(obj: dict[str, Any], keys: set[str], where: str) -> None:
    missing = sorted(keys - obj.keys())
    if missing:
        raise GenesisError(f"{where}: missing {missing}")


def parse_genesis(data: Any) -> Genesis:
    """Validate a decoded genesis object and return the typed form."""
    if not isinstance(data, dict):
        raise GenesisError("genesis: must be a JSON object")
    _require_keys(
        data,
        {"version", "chain_id", "slot_ms", "epoch_len", "min_fee", "validators", "allocations", "bridge"},
        "genesis",
    )

    version = data["version"]
    if not _is_int(version) or version != 1:
        raise GenesisError("version: only 1 is supported")

    chain_id = data["chain_id"]
    if not isinstance(chain_id, str) or not chain_id.strip():
        raise GenesisError("chain_id: must be a non-empty string")

    slot_ms = data["slot_ms"]
    if not _is_int(slot_ms) or slot_ms <= 0:
        raise GenesisError("slot_ms: must be a positive integer")

    epoch_len = data["epoch_len"]
    if not _is_int(epoch_len) or epoch_len <= 0:
        raise GenesisError("epoch_len: must be a positive integer")

    min_fee = data["min_fee"]
    if not _is_int(min_fee) or min_fee < 0:
        raise GenesisError("min_fee: must be a non-negative integer")

    validators = validate_validator_list(data["validators"])

    allocations_raw = data["allocations"]
    if not isinstance(allocations_raw, dict):
        raise GenesisError("allocations: must be an object")
    allocations: dict[str, int] = {}
    for account, amount in allocations_raw.items():
        if not _is_hex(account, 56):
            raise GenesisError(f"allocations: account id {account!r} must be 56 lower-case hex chars")
        if not _is_int(amount) or amount < 0:
            raise GenesisError(f"allocations[{account}]: must be a non-negative integer")
        allocations[account] = amount

    bridge_raw = data["bridge"]
    if not isinstance(bridge_raw, dict):
        raise GenesisError("bridge: must be an object")
    _require_keys(
        bridge_raw,
        {"l1_network", "hrv_policy_id", "hrv_asset_name", "lock_address", "confirmation_depth"},
        "bridge",
    )
    l1_network = bridge_raw["l1_network"]
    if l1_network not in L1_NETWORKS:
        raise GenesisError(f"bridge.l1_network: must be one of {sorted(L1_NETWORKS)}")
    if not _is_hex(bridge_raw["hrv_policy_id"], 56):
        raise GenesisError("bridge.hrv_policy_id: must be 56 lower-case hex chars")
    if not _is_hex(bridge_raw["hrv_asset_name"]):
        raise GenesisError("bridge.hrv_asset_name: must be an even-length hex string (may be empty)")
    lock_address = bridge_raw["lock_address"]
    if not isinstance(lock_address, str) or not lock_address:
        raise GenesisError("bridge.lock_address: must be a non-empty string")
    depth = bridge_raw["confirmation_depth"]
    if not _is_int(depth) or depth < 1:
        raise GenesisError("bridge.confirmation_depth: must be a positive integer")

    bridge = BridgeParams(
        l1_network=l1_network,
        hrv_policy_id=bridge_raw["hrv_policy_id"],
        hrv_asset_name=bridge_raw["hrv_asset_name"],
        lock_address=lock_address,
        confirmation_depth=depth,
    )

    return Genesis(
        version=version,
        chain_id=chain_id,
        slot_ms=slot_ms,
        epoch_len=epoch_len,
        min_fee=min_fee,
        validators=validators,
        allocations=allocations,
        bridge=bridge,
        raw=json.loads(canonical_json(data).decode("utf-8")),
    )


def load_genesis(path: str | Path) -> Genesis:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise GenesisError(f"cannot read genesis file: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GenesisError(f"genesis file is not valid JSON: {exc}") from exc
    return parse_genesis(data)


def genesis_hash(genesis: Genesis) -> str:
    """sha256(canonical JSON of the genesis object), lower-case hex."""
    return sha256_hex(canonical_json(genesis.to_dict()))
