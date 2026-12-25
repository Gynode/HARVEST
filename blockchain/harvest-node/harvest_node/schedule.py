"""Slot, epoch and leader arithmetic (network_spec.md §2).

Pure functions and an immutable `Schedule`. Nothing here reads the clock, the
network or the disk — the tests pin the arithmetic against the spec's vectors.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .genesis import Genesis, GenesisError, Validator, validate_validator_list


class ScheduleError(ValueError):
    """A schedule or validator-set change violates network_spec.md §2."""


@dataclass(frozen=True)
class ValidatorSetChange:
    """A committed change to the ordered validator set, effective at an epoch boundary."""

    effective_epoch: int
    validators: tuple[Validator, ...]


def slot_at(unix_ms: int, slot_ms: int) -> int:
    """floor(unix_ms / slot_ms)."""
    if slot_ms <= 0:
        raise ScheduleError("slot_ms must be positive")
    if unix_ms < 0:
        raise ScheduleError("unix_ms must be non-negative")
    return unix_ms // slot_ms


def _validate_change(change: ValidatorSetChange) -> None:
    if not isinstance(change.effective_epoch, int) or isinstance(change.effective_epoch, bool):
        raise ScheduleError("effective_epoch must be an integer")
    if change.effective_epoch < 1:
        raise ScheduleError("effective_epoch must be 1 or later — V_0 is the genesis set")
    try:
        validate_validator_list(
            [{"name": v.name, "pubkey": v.pubkey} for v in change.validators],
            where="new_set",
        )
    except GenesisError as exc:
        raise ScheduleError(str(exc)) from exc


class Schedule:
    """Epoch-pinned validator sets and the per-slot leader derived from them.

    `V_e` is the latest validator set whose `effective_epoch <= e`, or the genesis set
    for epoch 0. A change never alters an earlier epoch: the schedule is a function of
    (slot, epoch_len, initial set, committed changes), and the leader is
    `V_e[position mod |V_e|]` where `position = slot % epoch_len`.
    """

    def __init__(
        self,
        epoch_len: int,
        initial_validators: Iterable[Validator],
        changes: Iterable[ValidatorSetChange] = (),
    ) -> None:
        if not isinstance(epoch_len, int) or isinstance(epoch_len, bool) or epoch_len <= 0:
            raise ScheduleError("epoch_len must be a positive integer")
        initial = tuple(initial_validators)
        try:
            validate_validator_list(
                [{"name": v.name, "pubkey": v.pubkey} for v in initial],
                where="initial_validators",
            )
        except GenesisError as exc:
            raise ScheduleError(str(exc)) from exc

        ordered_changes = tuple(sorted(changes, key=lambda c: c.effective_epoch))
        seen: set[int] = set()
        for change in ordered_changes:
            _validate_change(change)
            if change.effective_epoch in seen:
                raise ScheduleError(
                    f"at most one SetValidators change per epoch boundary "
                    f"(duplicate effective_epoch {change.effective_epoch})"
                )
            seen.add(change.effective_epoch)

        self._epoch_len = epoch_len
        self._initial = initial
        self._changes = ordered_changes

    # -- construction -------------------------------------------------------

    @classmethod
    def from_genesis(cls, genesis: Genesis) -> "Schedule":
        return cls(genesis.epoch_len, genesis.validators)

    @property
    def epoch_len(self) -> int:
        return self._epoch_len

    @property
    def changes(self) -> tuple[ValidatorSetChange, ...]:
        return self._changes

    def with_change(self, change: ValidatorSetChange) -> "Schedule":
        """Return a new schedule with the change committed; this one is unchanged."""
        return Schedule(self._epoch_len, self._initial, (*self._changes, change))

    # -- time ---------------------------------------------------------------

    def epoch_of(self, slot: int) -> int:
        if slot < 0:
            raise ScheduleError("slot must be non-negative")
        return slot // self._epoch_len

    def position_in_epoch(self, slot: int) -> int:
        if slot < 0:
            raise ScheduleError("slot must be non-negative")
        return slot % self._epoch_len

    def first_slot_of_epoch(self, epoch: int) -> int:
        if epoch < 0:
            raise ScheduleError("epoch must be non-negative")
        return epoch * self._epoch_len

    def slots_in_epoch(self) -> range:
        return range(self._epoch_len)  # offsets 0 .. epoch_len - 1

    # -- validator sets -----------------------------------------------------

    def validators(self, epoch: int) -> tuple[Validator, ...]:
        if epoch < 0:
            raise ScheduleError("epoch must be non-negative")
        current = self._initial
        for change in self._changes:
            if change.effective_epoch <= epoch:
                current = change.validators
            else:
                break
        return current

    def quorum(self, epoch: int) -> int:
        """floor(n / 2) + 1 for V_e (spec §2)."""
        n = len(self.validators(epoch))
        return n // 2 + 1

    def leader(self, slot: int) -> Validator:
        """V_e[position mod |V_e|] — never derived from block height."""
        if slot < 0:
            raise ScheduleError("slot must be non-negative")
        epoch = self.epoch_of(slot)
        validators = self.validators(epoch)
        return validators[self.position_in_epoch(slot) % len(validators)]

    def is_leader(self, slot: int, pubkey: str) -> bool:
        return self.leader(slot).pubkey == pubkey

    def epoch_leader_counts(self, epoch: int) -> dict[str, int]:
        """How many slots each validator leads in `epoch` (for the §2 distribution note)."""
        validators = self.validators(epoch)
        counts = {v.name: 0 for v in validators}
        for pos in range(self._epoch_len):
            counts[validators[pos % len(validators)].name] += 1
        return counts

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"Schedule(epoch_len={self._epoch_len}, validators={[v.name for v in self._initial]}, "
            f"changes={[(c.effective_epoch, [v.name for v in c.validators]) for c in self._changes]})"
        )
