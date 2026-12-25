"""HARVEST sidechain node — M1 skeleton.

What exists here (2026-12-25): the canonical encoding helpers, genesis loading and
validation, the slot/epoch/leader schedule, node configuration loading, and a small
CLI. There is no block production, ledger, storage, P2P or bridge follower yet —
those are M2–M4 of NETWORK-PLAN.md. The contract is `blockchain/network_spec.md`.
"""

__version__ = "0.1.0"
