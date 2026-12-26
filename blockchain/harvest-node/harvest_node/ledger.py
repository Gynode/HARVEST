"""The account ledger and block application (network_spec.md §3–§5).

Everything in this module is deterministic: applying the same blocks to the same
genesis produces the same state and the same state root on every node.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Protocol

from .blocks import (
    TX_TAG,
    compute_state_root,
    header_hash,
    receipt_id,
    tx_root,
    validate_evidence,
    validate_header_shape,
    verify_block_signature,
    verify_endorsement,
)
from .genesis import Genesis, GenesisError, Validator, validate_validator_list
from .keys import account_id_of, is_hex, verify_signature
from .schedule import Schedule, ScheduleError, ValidatorSetChange

ALLOWED_TX_TYPES = ("Transfer", "BridgeOut", "BridgeIn", "SetValidators")


class LedgerError(ValueError):
    """A transaction or block is invalid under the spec."""


class BridgeView(Protocol):
    """What the ledger needs from the L1 follower (M4 provides the real one)."""

    def get_final_lock(self, l1_tx_id: str, l1_output_index: int) -> dict[str, Any] | None: ...


@dataclass
class State:
    accounts: dict[str, dict[str, int]] = field(default_factory=dict)
    credited: set[tuple[str, int]] = field(default_factory=set)
    receipts: list[dict[str, Any]] = field(default_factory=list)
    pending: dict[str, Any] | None = None
    equivocators: set[str] = field(default_factory=set)
    total_supply: int = 0

    def copy(self) -> "State":
        return State(
            accounts={k: dict(v) for k, v in self.accounts.items()},
            credited=set(self.credited),
            receipts=[dict(r) for r in self.receipts],
            pending=copy.deepcopy(self.pending) if self.pending is not None else None,
            equivocators=set(self.equivocators),
            total_supply=self.total_supply,
        )

    def to_dict(self) -> dict[str, Any]:
        """The canonical state object that `state_root` hashes (spec §4.3)."""
        return {
            "accounts": {
                acct: {"balance": a["balance"], "nonce": a["nonce"]}
                for acct, a in sorted(self.accounts.items())
                if a["balance"] != 0 or a["nonce"] != 0
            },
            "credited": [[tx, idx] for tx, idx in sorted(self.credited)],
            "receipts": sorted(
                (
                    {
                        "tx_id": r["tx_id"],
                        "account": r["account"],
                        "amount": r["amount"],
                        "height": r["height"],
                        "slot": r["slot"],
                        "tx_index": r["tx_index"],
                    }
                    for r in self.receipts
                ),
                key=lambda r: (r["height"], r["tx_index"], r["tx_id"]),
            ),
            "pending": self.pending,
            "equivocators": sorted(self.equivocators),
            "total_supply": self.total_supply,
        }

    def state_root(self) -> str:
        return compute_state_root(self.to_dict())

    def balance(self, account: str) -> int:
        return self.accounts.get(account, {}).get("balance", 0)

    def nonce(self, account: str) -> int:
        return self.accounts.get(account, {}).get("nonce", 0)


def genesis_state(genesis: Genesis) -> State:
    accounts = {
        acct: {"balance": amount, "nonce": 0}
        for acct, amount in genesis.allocations.items()
        if amount > 0
    }
    return State(accounts=accounts, total_supply=sum(genesis.allocations.values()))


@dataclass(frozen=True)
class TxContext:
    genesis: Genesis
    schedule: Schedule
    epoch: int
    producer: str  # validator pubkey of the block producer
    bridge_view: BridgeView | None = None
    tx_index: int = 0
    block_hash: str | None = None
    height: int | None = None
    slot: int | None = None


@dataclass(frozen=True)
class BlockResult:
    state: State
    schedule: Schedule
    receipts: list[dict[str, Any]]
    block_hash: str
    activated_change: bool = False


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int(body: dict[str, Any], key: str, *, minimum: int | None = None) -> int:
    value = body.get(key)
    if not _is_int(value):
        raise LedgerError(f"{key}: must be an integer")
    if minimum is not None and value < minimum:
        raise LedgerError(f"{key}: must be at least {minimum}")
    return value


def _require_keys(body: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise LedgerError("body: must be an object")
    missing = [k for k in keys if k not in body]
    if missing:
        raise LedgerError(f"body: missing {missing}")
    return body


def _require_account(value: Any, name: str) -> str:
    if not is_hex(value, 56):
        raise LedgerError(f"{name}: must be a 56-hex account id")
    return value


def _parse_signatures(tx: dict[str, Any]) -> list[tuple[str, str]]:
    sigs = tx.get("signatures")
    if not isinstance(sigs, list):
        raise LedgerError("signatures: must be a list")
    out: list[tuple[str, str]] = []
    for entry in sigs:
        if not isinstance(entry, dict):
            raise LedgerError("signatures: entries must be objects")
        pubkey, signature = entry.get("pubkey"), entry.get("signature")
        if not is_hex(pubkey, 64) or not is_hex(signature, 128):
            raise LedgerError("signatures: malformed entry")
        out.append((pubkey, signature))
    return out


def _tx_id_checked(tx: Any) -> tuple[str, str, dict[str, Any], list[tuple[str, str]]]:
    """Return (type, id, body, signatures) after checking the id matches the body."""
    if not isinstance(tx, dict):
        raise LedgerError("tx: must be an object")
    tx_type = tx.get("type")
    body = tx.get("body")
    if tx_type not in ALLOWED_TX_TYPES:
        raise LedgerError(f"tx type {tx_type!r} is not one of {ALLOWED_TX_TYPES}")
    if not isinstance(body, dict):
        raise LedgerError("tx.body: must be an object")
    from .encoding import domain_hash

    computed = domain_hash(TX_TAG, body).hex()
    if tx.get("id") != computed:
        raise LedgerError("tx.id: does not match the body")
    return tx_type, computed, body, _parse_signatures(tx)


def tx_envelope(tx: Any) -> tuple[str, str, dict[str, Any], list[tuple[str, str]]]:
    """Public wrapper around the envelope check: type, id, body, signatures."""
    return _tx_id_checked(tx)


def _verify_sig(tx_id_hex: str, pubkey: str, signature: str) -> bool:
    return verify_signature(pubkey, TX_TAG.encode("ascii") + b"\n" + bytes.fromhex(tx_id_hex), signature)


def _producer_account(producer_pubkey: str) -> str:
    return account_id_of(producer_pubkey)


def _credit(state: State, account: str, amount: int) -> None:
    if amount == 0:
        return
    entry = state.accounts.setdefault(account, {"balance": 0, "nonce": 0})
    entry["balance"] += amount


def _debit(state: State, account: str, amount: int) -> None:
    state.accounts[account]["balance"] -= amount


def _validators_of(schedule: Schedule, epoch: int) -> tuple[Validator, ...]:
    return schedule.validators(epoch)


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------


def _apply_transfer(state: State, tx_id: str, body: dict[str, Any], sigs: list[tuple[str, str]], ctx: TxContext) -> dict[str, Any] | None:
    _require_keys(body, ("from", "to", "amount", "fee", "nonce"))
    sender = _require_account(body["from"], "from")
    recipient = _require_account(body["to"], "to")
    amount = _require_int(body, "amount", minimum=1)
    fee = _require_int(body, "fee", minimum=ctx.genesis.min_fee)
    nonce = _require_int(body, "nonce", minimum=0)
    if len(sigs) != 1:
        raise LedgerError("Transfer needs exactly one signature")
    pubkey, signature = sigs[0]
    if account_id_of(pubkey) != sender:
        raise LedgerError("Transfer signature is not the sender's key")
    if not _verify_sig(tx_id, pubkey, signature):
        raise LedgerError("Transfer signature is invalid")
    account = state.accounts.get(sender, {"balance": 0, "nonce": 0})
    if nonce != account["nonce"]:
        raise LedgerError(f"nonce mismatch: expected {account['nonce']}, got {nonce}")
    if account["balance"] < amount + fee:
        raise LedgerError("insufficient balance for amount + fee")
    _debit(state, sender, amount + fee)
    state.accounts[sender]["nonce"] += 1
    _credit(state, recipient, amount)
    _credit(state, _producer_account(ctx.producer), fee)
    return None


def _apply_bridge_out(state: State, tx_id: str, body: dict[str, Any], sigs: list[tuple[str, str]], ctx: TxContext) -> dict[str, Any]:
    _require_keys(body, ("from", "amount", "fee", "nonce"))
    sender = _require_account(body["from"], "from")
    amount = _require_int(body, "amount", minimum=1)
    fee = _require_int(body, "fee", minimum=ctx.genesis.min_fee)
    nonce = _require_int(body, "nonce", minimum=0)
    if len(sigs) != 1:
        raise LedgerError("BridgeOut needs exactly one signature")
    pubkey, signature = sigs[0]
    if account_id_of(pubkey) != sender:
        raise LedgerError("BridgeOut signature is not the account's key")
    if not _verify_sig(tx_id, pubkey, signature):
        raise LedgerError("BridgeOut signature is invalid")
    account = state.accounts.get(sender, {"balance": 0, "nonce": 0})
    if nonce != account["nonce"]:
        raise LedgerError(f"nonce mismatch: expected {account['nonce']}, got {nonce}")
    if account["balance"] < amount + fee:
        raise LedgerError("insufficient balance for amount + fee")
    _debit(state, sender, amount + fee)
    state.accounts[sender]["nonce"] += 1
    _credit(state, _producer_account(ctx.producer), fee)
    state.total_supply -= amount
    return {"tx_id": tx_id, "account": sender, "amount": amount, "tx_index": ctx.tx_index}


def _apply_bridge_in(state: State, tx_id: str, body: dict[str, Any], sigs: list[tuple[str, str]], ctx: TxContext) -> None:
    _require_keys(
        body,
        (
            "l1_tx_id",
            "l1_output_index",
            "l1_block_hash",
            "l1_block_no",
            "l1_slot",
            "lock_owner",
            "sidechain_recipient",
            "amount",
        ),
    )
    l1_tx_id = body["l1_tx_id"]
    if not is_hex(l1_tx_id, 64):
        raise LedgerError("l1_tx_id: must be 64 hex chars")
    output_index = _require_int(body, "l1_output_index", minimum=0)
    l1_block_hash = body["l1_block_hash"]
    if not is_hex(l1_block_hash, 64):
        raise LedgerError("l1_block_hash: must be 64 hex chars")
    l1_block_no = _require_int(body, "l1_block_no", minimum=0)
    l1_slot = _require_int(body, "l1_slot", minimum=0)
    lock_owner = _require_account(body["lock_owner"], "lock_owner")
    recipient = _require_account(body["sidechain_recipient"], "sidechain_recipient")
    amount = _require_int(body, "amount", minimum=1)

    v_pubkeys = {v.pubkey for v in _validators_of(ctx.schedule, ctx.epoch)}
    submitter_ok = False
    for pubkey, signature in sigs:
        if pubkey in v_pubkeys and _verify_sig(tx_id, pubkey, signature):
            submitter_ok = True
            break
    if not submitter_ok:
        raise LedgerError("BridgeIn needs a valid signature from a validator of the block's epoch")

    key = (l1_tx_id, output_index)
    if key in state.credited:
        raise LedgerError("BridgeIn: this L1 output was already credited")
    if ctx.bridge_view is None:
        raise LedgerError("BridgeIn: no L1 follower view is available — cannot verify the lock")
    lock = ctx.bridge_view.get_final_lock(l1_tx_id, output_index)
    if not isinstance(lock, dict):
        raise LedgerError("BridgeIn: the L1 lock is not in the follower's final view")
    expected = {
        "final": True,
        "l1_tx_id": l1_tx_id,
        "l1_output_index": output_index,
        "policy_id": ctx.genesis.bridge.hrv_policy_id,
        "asset_name": ctx.genesis.bridge.hrv_asset_name,
        "amount": amount,
        "owner": lock_owner,
        "sidechain_recipient": recipient,
        "l1_block_hash": l1_block_hash,
        "l1_block_no": l1_block_no,
        "l1_slot": l1_slot,
    }
    for field_name, wanted in expected.items():
        if lock.get(field_name) != wanted:
            raise LedgerError(f"BridgeIn: L1 lock {field_name} does not match")
    state.credited.add(key)
    _credit(state, recipient, amount)
    state.total_supply += amount


def _apply_set_validators(state: State, tx_id: str, body: dict[str, Any], sigs: list[tuple[str, str]], ctx: TxContext) -> None:
    _require_keys(body, ("new_set", "effective_epoch"))
    new_set_raw = body["new_set"]
    try:
        validators = validate_validator_list(new_set_raw, where="new_set")
    except GenesisError as exc:
        raise LedgerError(str(exc)) from exc
    effective_epoch = _require_int(body, "effective_epoch", minimum=0)
    if effective_epoch != ctx.epoch + 1:
        raise LedgerError("SetValidators: effective_epoch must be the block's epoch + 1")
    if state.pending is not None:
        raise LedgerError("SetValidators: a validator-set change is already pending")
    v_pubkeys = {v.pubkey for v in _validators_of(ctx.schedule, ctx.epoch)}
    signers: set[str] = set()
    for pubkey, signature in sigs:
        if pubkey not in v_pubkeys:
            raise LedgerError("SetValidators: signer is not a validator of the block's epoch")
        if not _verify_sig(tx_id, pubkey, signature):
            raise LedgerError("SetValidators: invalid signature")
        signers.add(pubkey)
    if len(signers) < ctx.schedule.quorum(ctx.epoch):
        raise LedgerError("SetValidators: quorum of the block's epoch not reached")
    state.pending = {
        "effective_epoch": effective_epoch,
        "validators": [{"name": v.name, "pubkey": v.pubkey} for v in validators],
    }


def apply_tx(state: State, tx: dict[str, Any], ctx: TxContext) -> dict[str, Any] | None:
    """Validate one transaction against `state` and apply it in place.

    Returns the receipt payload for `BridgeOut` (without block fields), else None.
    Raises `LedgerError` on any rule violation, leaving the caller to discard its copy.
    """
    tx_type, tx_id, body, sigs = _tx_id_checked(tx)
    if tx_type == "Transfer":
        return _apply_transfer(state, tx_id, body, sigs, ctx)
    if tx_type == "BridgeOut":
        return _apply_bridge_out(state, tx_id, body, sigs, ctx)
    if tx_type == "BridgeIn":
        _apply_bridge_in(state, tx_id, body, sigs, ctx)
        return None
    if tx_type == "SetValidators":
        _apply_set_validators(state, tx_id, body, sigs, ctx)
        return None
    raise LedgerError(f"unhandled tx type {tx_type!r}")  # pragma: no cover


# ---------------------------------------------------------------------------
# Blocks
# ---------------------------------------------------------------------------


def execute_block_txs(
    state: State,
    schedule: Schedule,
    genesis: Genesis,
    *,
    height: int,
    slot: int,
    epoch: int,
    producer: str,
    transactions: list[Any],
    bridge_view: BridgeView | None = None,
) -> tuple[State, list[dict[str, Any]]]:
    """Apply every transaction in order to a copy of `state`; raise LedgerError on the first failure.

    BridgeOut receipts enter the state as block-independent entries (tx id, account,
    amount, height, slot, tx_index) — the block hash and the receipt id are derived from
    the finished header, so they cannot be part of the state root without a cycle.
    """
    work = state.copy()
    entries: list[dict[str, Any]] = []
    for index, tx in enumerate(transactions):
        ctx = TxContext(
            genesis=genesis,
            schedule=schedule,
            epoch=epoch,
            producer=producer,
            bridge_view=bridge_view,
            tx_index=index,
            height=height,
            slot=slot,
        )
        payload = apply_tx(work, tx, ctx)
        if payload is not None:
            entry = {
                "tx_id": payload["tx_id"],
                "account": payload["account"],
                "amount": payload["amount"],
                "height": height,
                "slot": slot,
                "tx_index": index,
            }
            work.receipts.append(entry)
            entries.append(entry)
    return work, entries


def verify_finality_certificate(
    block: dict[str, Any], schedule: Schedule, epoch: int, equivocators: set[str]
) -> bool:
    """True when `block` carries a valid certificate: q_e distinct endorsers from V_e."""
    endorsements = block.get("endorsements")
    if not isinstance(endorsements, list):
        return False
    bhash = header_hash(block["header"])
    validators = {v.pubkey for v in schedule.validators(epoch)}
    seen: set[str] = set()
    for endorsement in endorsements:
        if not verify_endorsement(bhash, endorsement):
            return False
        validator = endorsement["validator"]
        if validator not in validators:
            return False
        if validator in equivocators:
            continue
        seen.add(validator)
    return len(seen) >= schedule.quorum(epoch)


def activate_pending(state: State, schedule: Schedule, epoch: int) -> tuple[State, Schedule, bool]:
    """Apply a pending validator-set change once `epoch` reaches its effective_epoch."""
    if state.pending is None or epoch < state.pending["effective_epoch"]:
        return state, schedule, False
    pending = state.pending
    try:
        change = ValidatorSetChange(
            effective_epoch=pending["effective_epoch"],
            validators=tuple(Validator(name=v["name"], pubkey=v["pubkey"]) for v in pending["validators"]),
        )
        new_schedule = schedule.with_change(change)
    except (ScheduleError, KeyError, TypeError) as exc:
        raise LedgerError(f"pending validator change is invalid: {exc}") from exc
    work = state.copy()
    work.pending = None
    return work, new_schedule, True


def validate_block(
    state: State,
    schedule: Schedule,
    genesis: Genesis,
    block: Any,
    *,
    parent_hash: str,
    parent_height: int,
    parent_slot: int | None = None,
    bridge_view: BridgeView | None = None,
    require_certificate: bool = True,
) -> BlockResult:
    """Validate `block` as the child of (parent_hash, parent_height) and return the new state.

    Works on copies; the caller's state and schedule are never modified. With
    `require_certificate=False` the header, producer signature, transactions and state
    root are still fully checked — that is the candidate check a validator runs before
    endorsing.
    """
    if not isinstance(block, dict):
        raise LedgerError("block: must be an object")
    header = block.get("header")
    errors = validate_header_shape(header, genesis)
    if errors:
        raise LedgerError("; ".join(errors))
    bhash = header_hash(header)

    signature = block.get("producer_signature")
    if not isinstance(signature, str):
        raise LedgerError("producer_signature: missing")
    transactions = block.get("transactions")
    if not isinstance(transactions, list):
        raise LedgerError("transactions: must be a list")

    height, slot, epoch = header["height"], header["slot"], header["epoch"]
    if height < 1:
        raise LedgerError("header.height: must be at least 1")
    if header["parent_hash"] != parent_hash:
        raise LedgerError("header.parent_hash: does not match the parent")
    if height != parent_height + 1:
        raise LedgerError("header.height: must be parent height + 1")
    if height > 2**63 - 1 or slot > 2**63 - 1:
        raise LedgerError("header.height/slot: out of range")
    if parent_slot is not None and slot <= parent_slot:
        raise LedgerError(
            f"header.slot: {slot} must be greater than the parent's slot {parent_slot}"
        )

    work_state = state.copy()
    work_schedule = schedule
    work_state, work_schedule, activated = activate_pending(work_state, work_schedule, epoch)

    # Evidence first: an equivocator's block is refused outright.
    if not isinstance(header["evidence"], list):
        raise LedgerError("header.evidence: must be a list")
    for item in header["evidence"]:
        equivocator = validate_evidence(item, genesis=genesis, schedule=work_schedule)
        if equivocator is None:
            raise LedgerError("header.evidence: invalid evidence item")
        work_state.equivocators.add(equivocator)

    producer = header["producer"]
    leader = work_schedule.leader(slot)
    if producer != leader.pubkey:
        raise LedgerError(
            f"header.producer: {producer[:12]}… is not the leader of slot {slot} ({leader.name})"
        )
    if producer in work_state.equivocators:
        raise LedgerError("header.producer: known equivocator")
    if not verify_block_signature(header, signature):
        raise LedgerError("producer_signature: invalid")

    computed_tx_root = tx_root(
        [tx.get("id") if isinstance(tx, dict) else None for tx in transactions]
    )
    if computed_tx_root != header["tx_root"]:
        raise LedgerError("header.tx_root: does not match the transactions")

    has_bridge_in = any(isinstance(tx, dict) and tx.get("type") == "BridgeIn" for tx in transactions)
    if has_bridge_in and header["l1_ref"] is None:
        raise LedgerError("header.l1_ref: required when the block contains a BridgeIn")

    work_state, receipt_entries = execute_block_txs(
        work_state,
        work_schedule,
        genesis,
        height=height,
        slot=slot,
        epoch=epoch,
        producer=producer,
        transactions=transactions,
        bridge_view=bridge_view,
    )
    receipts: list[dict[str, Any]] = []
    for entry in receipt_entries:
        receipt_no_id = {**entry, "block_hash": bhash}
        receipts.append({**receipt_no_id, "receipt_id": receipt_id(receipt_no_id)})

    # Supply invariant (spec §4.1): total_supply always equals the sum of balances.
    summed = sum(a["balance"] for a in work_state.accounts.values())
    if work_state.total_supply != summed:
        raise LedgerError(
            f"supply invariant violated: total_supply {work_state.total_supply} != sum of balances {summed}"
        )

    computed_state_root = work_state.state_root()
    if computed_state_root != header["state_root"]:
        raise LedgerError("header.state_root: does not match the state after applying the block")

    if require_certificate and not verify_finality_certificate(
        block, work_schedule, epoch, work_state.equivocators
    ):
        raise LedgerError("endorsements: finality certificate incomplete or invalid")

    return BlockResult(
        state=work_state,
        schedule=work_schedule,
        receipts=receipts,
        block_hash=bhash,
        activated_change=activated,
    )
