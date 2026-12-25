# harvest-node — HARVEST sidechain node

**Status 2026-12-25: M1 of `NETWORK-PLAN.md` — skeleton only.** What exists is the
protocol specification (`../network_spec.md`), canonical encoding, genesis loading and
validation, the slot/epoch/leader schedule, node configuration loading and a small CLI.
**There is no block production, ledger, storage, P2P layer or bridge follower yet** — those
are M2–M4. Do not run this as a node; there is nothing to run.

## Layout

| Path | Purpose |
|---|---|
| `harvest_node/encoding.py` | canonical JSON, domain-separated SHA-256, blake2b-224 account id (spec §1) |
| `harvest_node/genesis.py` | genesis schema validation, typed form, `genesis_hash` (spec §5) |
| `harvest_node/schedule.py` | slot/epoch/position, epoch-pinned validator sets, leader, quorum (spec §2) |
| `harvest_node/config.py` | node TOML config loading and validation (spec §5) |
| `harvest_node/__main__.py` | CLI: `genesis-hash`, `validate-genesis`, `validate-config`, `schedule` |
| `examples/genesis.example.json` | placeholder genesis — keys and policy id are dummies, not deployable |
| `examples/node.example.toml` | example Node Handler config |
| `tests/` | stdlib `unittest` suites for the above |

## Running (Python 3.13, the venv at `C:\HARVEST\.venv`)

```powershell
cd C:\HARVEST\blockchain\harvest-node
C:\HARVEST\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
C:\HARVEST\.venv\Scripts\python.exe -m harvest_node validate-genesis --genesis examples\genesis.example.json
C:\HARVEST\.venv\Scripts\python.exe -m harvest_node schedule --genesis examples\genesis.example.json --slot 0 --slot 60
```

No third-party dependencies in M1. M2 adds Ed25519 signing (`cryptography`) and SQLite
(stdlib `sqlite3`).

## What the skeleton pins

- `leader(slot) = V_e[(slot mod epoch_len) mod |V_e|]` — **by slot, never by block height**,
  so a missed slot does not shift anyone's turn (the fix for the old height-rotation bug).
- A `SetValidators` change is pinned to `effective_epoch`; past epochs are never re-derived.
- `quorum(e) = |V_e| // 2 + 1` — 2 of 3.
- Genesis hash = SHA-256 of canonical JSON; any change to any field changes it.
- All validator-set sanity rules fail closed: empty set, duplicate names, duplicate pubkeys,
  changes to epoch 0, two changes for one boundary.
