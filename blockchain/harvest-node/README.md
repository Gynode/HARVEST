# harvest-node — HARVEST sidechain node

**Status 2026-12-26: M3 of `NETWORK-PLAN.md` implemented — consensus and P2P; the 24 h soak
exit gate has not been run.** One node can hold and validate the ledger, store finalised
blocks in SQLite, replay and verify the chain from genesis, manage encrypted Ed25519 keys and
serve an HTTP JSON API/CLI. Three or more nodes form a cluster: slot leader proposes, validators
endorse at most one block per finalised parent (persisted before sending), a block finalises on
`q_e` distinct endorsements, equivocation evidence is recorded and the equivocator refused, and
two conflicting finalised blocks halt a node. **What does not exist yet:** the L1 Chain Follower
and the bridge credit/burn/release path (M4), a finished 24 h soak, and any three-machine
deployment. Do not offer this as a beta network yet.

The protocol contract is `../network_spec.md` (v1.0 draft; §4.2–4.3 pinned by M2, §7 wire
formats pinned by M3).

## Layout

| Path | Purpose |
|---|---|
| `harvest_node/encoding.py` | canonical JSON, domain-separated SHA-256, blake2b-224 account id (spec §1) |
| `harvest_node/genesis.py` | genesis schema validation, typed form, `genesis_hash` (spec §5) |
| `harvest_node/schedule.py` | slot/epoch/position, epoch-pinned validator sets, leader, quorum (spec §2) |
| `harvest_node/config.py` | node TOML config loading and validation (optional `p2p_listen`, spec §5) |
| `harvest_node/keys.py` | Ed25519 keypairs; keystore encrypted with scrypt + ChaCha20-Poly1305, bounded KDF parameters |
| `harvest_node/tx.py` | transaction envelopes, ids, signing, builders (spec §4) |
| `harvest_node/blocks.py` | headers, block hash, producer signature, endorsements, evidence, receipt ids (spec §3) |
| `harvest_node/ledger.py` | account/nonce ledger, the four transaction types, block validation, supply invariant, state root |
| `harvest_node/storage.py` | SQLite append-only block log, receipts, endorsements record, replay, `verify_chain` |
| `harvest_node/node.py` | `Node`: mempool, slot-timed production, endorsement rule, finality, evidence, conflict halt, catch-up, message dispatch |
| `harvest_node/p2p.py` | TCP JSON-line P2P: signed `Hello`, gossip, catch-up, line cap, rate limit, peer cap |
| `harvest_node/harness.py` | in-process network + cluster builder with partitions, offline nodes, blocked links and injected messages |
| `harvest_node/soak.py` | in-process cluster soak under continuous transfer load (`harvest_node soak`) |
| `harvest_node/rpc.py` | HTTP JSON API (stdlib `http.server`) |
| `harvest_node/__main__.py` | CLI |
| `examples/` | placeholder genesis and node config — never deployable as-is |
| `tests/` | 188 stdlib `unittest` tests |

## Running (Python 3.13, the venv at `C:\HARVEST\.venv`)

```powershell
cd C:\HARVEST\blockchain\harvest-node
C:\HARVEST\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
C:\HARVEST\.venv\Scripts\python.exe -m harvest_node soak --seconds 15   # short in-process 3-node soak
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
# write node.toml as in examples\node.example.toml (listen 127.0.0.1:9001, key_file keys\nh-1.key).
# Omit p2p_listen for single-node mode; set it for a cluster.
& $py -m harvest_node start --config node.toml --passphrase $pass           # terminal 1
& $py -m harvest_node status --config node.toml                             # terminal 2
& $py -m harvest_node tx transfer --config node.toml --key keys\acct.key --passphrase $pass `
     --to <recipient account id> --amount 100
& $py -m harvest_node verify-chain --config node.toml
```

Key files are written only where `--out` says; they carry a generated Ed25519 seed encrypted
under the passphrase, and `keygen` refuses to overwrite an existing file.

### Three-node cluster

Give each node its own `node.toml` from the same genesis and keys, with a distinct `listen`
(HTTP API), a distinct `p2p_listen`, and `peers` listing the **other two** nodes' `p2p_listen`
addresses (see `examples/node.example.toml`). Start all three; each dials the others, performs
the signed `Hello` handshake and requests catch-up blocks. A node without `p2p_listen` runs in
single-node mode (M2 behaviour) and ignores `peers`. Three-node clusters have been exercised
in-process and over loopback sockets in the test suite — **not yet as separate processes on
separate machines**.

## CLI commands

| Command | What it does |
|---|---|
| `genesis-hash`, `validate-genesis`, `validate-config`, `schedule` | M1 inspection tools |
| `keygen --out PATH --passphrase P` | create an encrypted key file; prints `pubkey`, `account_id` |
| `init-genesis --out PATH --validator NAME=PUBKEY [--allocate ACC=AMT] ...` | write a genesis file (refuses to overwrite without `--force`) |
| `start --config PATH --passphrase P` | run the node: block production loop + P2P (when `p2p_listen` is set) + HTTP API |
| `status`, `balance --account`, `account --account`, `block [--height]`, `receipts [--account]` | query a running node (`--url` or `--config`) |
| `tx transfer --key PATH --to ACC --amount N [--fee F] [--nonce N]` | build, sign and POST a Transfer (fee/nonce default from the node) |
| `tx burn --key PATH --amount N [--fee F] [--nonce N]` | build, sign and POST a BridgeOut (burn + receipt) |
| `verify-chain --config PATH` | replay the store from genesis, re-check every signature, rule, state root and receipt; exit 1 on any failure |
| `soak [--seconds S] [--slot-ms M] [--validators N] [--epoch-len L]` | run an in-process N-node cluster under continuous transfer load and print a JSON summary; exit 1 if any node halted or diverged |

## HTTP API

`GET /health`, `GET /status`, `GET /balance/<account>`, `GET /account/<account>`,
`GET /block/<height>`, `GET /block/latest`, `GET /receipts[?account=...]`,
`POST /tx` (a signed transaction envelope; returns `{tx_id}` or 400 with `{error}`).
`/status` also reports `halted`, `halt_reason`, `candidates` and `equivocators`.

## What the tests prove (188 tests)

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
- **M3 consensus (in-process 3-node cluster):** 2-of-3 finality; missed slots never stall;
  gossiped transactions reach the next leader; one persisted endorsement per parent; validator
  set rotation at the epoch boundary; lagging-node catch-up via `GetBlocks`; partition with
  majority continuing and heal without divergence; clock skew; forged / non-leader / stale
  blocks and invalid transactions ignored; double-spend race applies exactly one transaction;
  burn receipts in a cluster.
- **M3 fault injection (`harness.py`):** leader offline from start; handler offline for k slots,
  restart from its store and catch up; equivocating leader's two headers recorded as evidence
  in state and the producer refused afterwards; stalled candidate re-proposed (same hash)
  rather than replaced; conflicting certified block halts the node, conflicting un-certified
  block does not; forged endorsements and evidence from a non-leader ignored.
- **M3 sockets:** three nodes finalise blocks and a gossiped transfer over real TCP with signed
  `Hello` handshakes; a peer with a different chain id is disconnected; a forged `Hello` is
  closed.
- **Soak:** `tests/test_soak.py` runs short in-process soaks (3 and 4 validators).

## Known limits at M3 (recorded, not glossed)

- **The 24 h exit-gate soak has not been run.** A 15 s real-time in-process 3-node soak on
  2026-12-26 gave 75/75 blocks, 75/75 transfers included, 0 safety violations, agreement and
  `verify_chain` clean. The socket cluster is covered by tests (a few slots), not by a long soak.
- **Not DoS-hardened.** No TLS/transport encryption, no peer scoring; rate limit is a simple
  per-connection token bucket (500 msg/s, burst 500), line cap 2 MB, 32-peer cap. Peer identity
  is a self-signed Hello key, not a validator whitelist.
- **Split views can stall (never fork into two finalised blocks without quorum intersection).**
  If two different candidates exist for one height from diverged views, validators that already
  endorsed one will not endorse the other — liveness relies on the honest majority seeing the
  same candidate (same PoV as the spec's PoA assumption).
- `BridgeIn` validation needs a `BridgeView` supplied to the ledger; the real L1 follower is
  M4. With no view, every BridgeIn is rejected (fail closed).
- Replay of a chain that contains BridgeIn blocks needs the follower view that was current
  when those blocks were validated — M4 will record the verified bridge data alongside blocks.
- The HTTP API is unauthenticated local tooling bound to `listen`.
