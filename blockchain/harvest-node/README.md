# harvest-node — HARVEST sidechain node

**Status 2026-12-25: M2 of `NETWORK-PLAN.md` — single-node core.** One node can hold and
validate the ledger, store finalised blocks in SQLite, replay and verify the chain from
genesis, manage encrypted Ed25519 keys, produce blocks on the slot schedule, and serve an HTTP
JSON API/CLI. **What does not exist yet:** P2P gossip, endorsement collection between nodes and
multi-node consensus (M3), and the L1 Chain Follower plus release path (M4). A node therefore
finalises blocks on its own **only when it is the sole validator** (quorum 1); with three
validators it can propose a block but cannot reach quorum 2. Do not offer this as a beta
network yet.

The protocol contract is `../network_spec.md` (v1.0 draft; §4.2–4.3 pinned by M2).

## Layout

| Path | Purpose |
|---|---|
| `harvest_node/encoding.py` | canonical JSON, domain-separated SHA-256, blake2b-224 account id (spec §1) |
| `harvest_node/genesis.py` | genesis schema validation, typed form, `genesis_hash` (spec §5) |
| `harvest_node/schedule.py` | slot/epoch/position, epoch-pinned validator sets, leader, quorum (spec §2) |
| `harvest_node/config.py` | node TOML config loading and validation (spec §5) |
| `harvest_node/keys.py` | Ed25519 keypairs; keystore encrypted with scrypt + ChaCha20-Poly1305 |
| `harvest_node/tx.py` | transaction envelopes, ids, signing, builders (spec §4) |
| `harvest_node/blocks.py` | headers, block hash, producer signature, endorsements, evidence, receipt ids (spec §3) |
| `harvest_node/ledger.py` | account/nonce ledger, the four transaction types, block validation, supply invariant, state root |
| `harvest_node/storage.py` | SQLite append-only block log, receipts, replay, `verify_chain` |
| `harvest_node/node.py` | `Node`: state, mempool, slot-timed block production, graceful restart |
| `harvest_node/rpc.py` | HTTP JSON API (stdlib `http.server`) |
| `harvest_node/__main__.py` | CLI |
| `examples/` | placeholder genesis and node config — never deployable as-is |
| `tests/` | 157 stdlib `unittest` tests |

## Running (Python 3.13, the venv at `C:\HARVEST\.venv`)

```powershell
cd C:\HARVEST\blockchain\harvest-node
C:\HARVEST\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```

The only third-party dependency is `cryptography` (Ed25519, ChaCha20-Poly1305, scrypt),
installed in the venv.

### Single-node devnet in five commands

```powershell
$py = "C:\HARVEST\.venv\Scripts\python.exe"
$pass = "change-me"   # or set HARVEST_KEY_PASSPHRASE
& $py -m harvest_node keygen --out keys\nh-1.key --passphrase $pass          # prints pubkey= and account_id=
& $py -m harvest_node keygen --out keys\acct.key --passphrase $pass         # an account key
& $py -m harvest_node init-genesis --out genesis.json --chain-id devnet-1 `
     --validator nh-1=<pubkey> --allocate <account_id>=1000 --slot-ms 5000
# write node.toml as in examples\node.example.toml (listen 127.0.0.1:9001, key_file keys\nh-1.key)
& $py -m harvest_node start --config node.toml --passphrase $pass           # terminal 1
& $py -m harvest_node status --config node.toml                             # terminal 2
& $py -m harvest_node tx transfer --config node.toml --key keys\acct.key --passphrase $pass `
     --to <recipient account id> --amount 100
& $py -m harvest_node verify-chain --config node.toml
```

Key files are written only where `--out` says; they carry a generated Ed25519 seed encrypted
under the passphrase, and `keygen` refuses to overwrite an existing file.

## CLI commands

| Command | What it does |
|---|---|
| `genesis-hash`, `validate-genesis`, `validate-config`, `schedule` | M1 inspection tools |
| `keygen --out PATH --passphrase P` | create an encrypted key file; prints `pubkey`, `account_id` |
| `init-genesis --out PATH --validator NAME=PUBKEY [--allocate ACC=AMT] ...` | write a genesis file (refuses to overwrite without `--force`) |
| `start --config PATH --passphrase P` | run the node: block production loop + HTTP API |
| `status`, `balance --account`, `account --account`, `block [--height]`, `receipts [--account]` | query a running node (`--url` or `--config`) |
| `tx transfer --key PATH --to ACC --amount N [--fee F] [--nonce N]` | build, sign and POST a Transfer (fee/nonce default from the node) |
| `tx burn --key PATH --amount N [--fee F] [--nonce N]` | build, sign and POST a BridgeOut (burn + receipt) |
| `verify-chain --config PATH` | replay the store from genesis, re-check every signature, rule, state root and receipt; exit 1 on any failure |

## HTTP API

`GET /health`, `GET /status`, `GET /balance/<account>`, `GET /account/<account>`,
`GET /block/<height>`, `GET /block/latest`, `GET /receipts[?account=...]`,
`POST /tx` (a signed transaction envelope; returns `{tx_id}` or 400 with `{error}`).

## What the tests prove (157 tests)

- Spec §2 schedule vectors, epoch-boundary changes, missed slots, quorum values, distribution.
- Every transaction rule, fail-closed: nonces, balance, `min_fee`, signatures, tx ids,
  BridgeIn idempotency and L1-view checks, SetValidators quorum/effective-epoch/sanity.
- Block rules: producer must be the slot leader, signature, tx root, state root, endorsement
  quorum and distinctness, equivocation evidence disqualifying the producer, epoch activation.
- Supply conservation and signature-rejection under randomised mutation (property-style).
- Storage: append-only sequencing, replay reproduces the same state root, tamper detection in
  blocks, stored columns and the receipts table, restart continues the same chain.
- A live `start` subprocess driven through the CLI (`status`, `tx transfer`, `balance`,
  `verify-chain`) on a 200 ms slot devnet.
- Regression tests from the 2026-12-26 bug-fix pass: a pending `SetValidators` change
  activating at an epoch boundary no longer freezes the node; a child slot must be greater
  than its parent's; evidence must be this chain's headers signed by the slot's leader;
  keystore KDF parameters are bounded; stored-column tampering is detected.

## Known limits at M2 (recorded, not glossed)

- Multi-validator finality needs M3: endorsements are collected only by the producer itself.
- `BridgeIn` validation needs a `BridgeView` supplied to the ledger; the real L1 follower is
  M4. With no view, every BridgeIn is rejected (fail closed).
- Replay of a chain that contains BridgeIn blocks needs the follower view that was current
  when those blocks were validated — M4 will record the verified bridge data alongside blocks.
- The HTTP API is unauthenticated local tooling; there is no TLS, rate limiting or peer
  scoring yet. The P2P protocol is M3.
