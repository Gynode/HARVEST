# HARVEST network — plan to make the sidechain runnable

**Living plan, written 2026-12-25. M0–M2 are done and pushed; M3 is implemented (2026-12-26) with
its 24 h soak exit gate still outstanding; M4–M5 are not built.** It exists so the work of turning the
HARVEST sidechain from a sketch into a network of three Node Handlers can be sequenced and
checked off honestly. Status of the repository is in `AGENTS.md`; nothing here overrides a
settled decision in `CLAUDE.md` / `AGENTS.md` — where it would, the open question is listed in §3.

**Verified before writing this plan (2026-12-25):**

- `aiken check` on `blockchain/harvest-onchain`: **115 passed, 0 failed**. `plutus.json` holds
  `lock.lock.spend`, `governance.governance.spend`, `treasury.treasury.spend`,
  `config.config.spend`. Every test is a pure-function test in `lib/`; **no validator body has
  been executed**.
- `blockchain/blockchain_code/core_components/poa_consensus.py` is the stub described in
  `AGENTS.md` §2.1: `"signed_by_leader"`, `validate_block()` returns `True`, block height
  derived from transaction count.
- **Absent:** node daemon, consensus implementation, P2P, storage, genesis, key management,
  Chain Follower, attestation format, sidechain credit/debit transactions, any Sidechain
  Toolkit integration code.
- **On this machine:** Aiken v1.1.23, Python 3.13 (`.venv`), Node 20 / npm 10, Docker Desktop
  installed (daemon not running). **Not installed:** `cardano-cli`, `cardano-node`, `pnpm`,
  Rust, Go, Haskell.
- **Reachable:** Preview (Koios tip at block 4,993,903) and Pre-Production (block 5,571,977),
  both Conway. HRV exists **on mainnet only** — a testnet rehearsal needs its own test token
  with a distinct policy id.

---

## 0. Definition of done — "the HARVEST network is runnable"

Three `harvest-node` processes on three separate machines (one per Node Handler), a bridge
against a Cardano **testnet** (Preview or Pre-Production), meeting the exit checklist in §7:

1. Blocks are produced on a fixed slot schedule and **finalised** by a quorum of Node Handler
   signatures. One handler may be offline and the chain keeps finalising.
2. A test HRV token locked in the `lock` script on the Cardano testnet is **credited** on the
   sidechain after a confirmation depth; it can be transferred; burning it produces a receipt
   that an attester can use to **release** the locked tokens back to the owner on the testnet.
3. A new node can join / a stopped node can catch up from the others. A misbehaving leader is
   detected, not trusted.
4. The docs a person can read — site, guides, `AGENTS.md` — describe exactly what exists.

---

## 1. The five bad points, and what answers each

| # | Bad point (report, 2026-12-25) | Answer in this plan | Milestone |
|---|---|---|---|
| 1 | Consensus is a placeholder: literal `"signed_by_leader"`, `validate_block() == True`, height by tx count; no fork choice, finality, liveness or evidence rules | Real PoA engine: signed block headers, endorsements, finality certificates, equivocation evidence. `poa_consensus.py` is replaced, not patched | M3 |
| 2 | `leader = height % len(handlers)` reshuffles every slot on membership change — and also **stalls the chain when a leader misses its turn**, because the next leader's block at that height is invalid | Schedule by **time slot**, not block height. Validator set is pinned per **epoch**; a membership change is committed in the chain and takes effect at the next epoch boundary. Fork choice is "extend the highest finalised block" | M3 (spec in M1) |
| 3 | Custodial 1-of-1 key; attester set is a script parameter, not a datum (contradicts `bridge_design.md` §4); docs overstate 51% tolerance | Attester set and threshold move into a **rotatable config** (datum read from a reference input) with fail-closed checks (no duplicates, `0 < threshold ≤ |set|`); the 51% wording in the research/architecture docs is corrected to the real n=3 guarantee | M0 |
| 4 | The whole sidechain half of the bridge is absent: follower, attestation, credit/debit, P2P, storage, genesis, keys; no L1 rollback handling; db-sync contradicts the 8 GB handler spec | Chain Follower as its own process with confirmation depth and provisional/final/retracted events; BridgeIn verified by every endorser against its own follower view; BridgeOut burn receipts; release built as a Cardano transaction signed by the attester key(s) (transaction signature, no detached payload) | M2–M5 |
| 5 | Verification gap: 115 pure-function tests, validator bodies never executed; no fault-injection harness; no testnet deployment | Validator bodies extracted into testable functions + script-context tests where Aiken supports them; property/fuzz tests; 3-node fault-injection harness; real Preview/Pre-Production rehearsal with a test token | M0, M3, M5 |

---

## 2. Decisions taken (user, 2026-12-25)

**All seven recommendations were approved on 2026-12-25.** They are now settled for this plan:

| | Decision | Settled as |
|---|---|---|
| **D1** | Implementation language of the node | **Python 3.13** — the `C:\HARVEST\.venv` toolchain; Ed25519 via `cryptography` |
| **D2** | Sidechain ledger model | **Account + nonce model** for the beta. Cardano/Plutus/eUTxO remains the host-ledger decision |
| **D3** | Attester custody for the testnet beta | **2-of-3 of the three Node Handlers on testnet.** The mainnet custody decision stays "the user signs" (custodial 1-of-1) until the user changes it |
| **D4** | Which Cardano testnet | **Preview for M4 iteration; Pre-Production for the M5 acceptance run** |
| **D5** | Where each Chain Follower reads Cardano from | **Each handler runs its own `cardano-node`** + local chain follower (node-to-client). A hosted API is allowed for local development only and labelled trusted. `cardano-db-sync` is not used |
| **D6** | Refund / emergency path | **Keep E1 — no refund path** for the beta. Revisit before mainnet |
| **D7** | DAO on-chain work (`NFT-plan.md`) | **Out of scope** — runs in parallel; the network does not need the DAO to run |

**Toolchain, installed 2026-12-25:** `cardano-node` 11.2.4 and `cardano-cli` 11.9.0.0, native
Windows builds from the IntersectMBO GitHub releases, checksum-verified — see
`blockchain/documentation/dev_environment.md` for the paths and commands.

---

## 3. Protocol specification (P0 — written before code)

One short document, `blockchain/network_spec.md`, versioned, with test vectors. It is the
contract the node, the harness and the docs are written against.

### 3.1 Chain and time

- **Slot** `s = floor(unix_ms / slot_ms)`. Suggested `slot_ms = 5000` (the architecture's
  "e.g. every 5 seconds"); a genesis parameter.
- **Epoch**: `epoch_len` slots (suggest 60 slots = 5 min on testnet so validator-set changes
  are observable; genesis parameter).
- **Validator set** `V_e`, ordered, fixed for epoch `e` and committed in the state at the
  epoch boundary. Membership changes are chain transactions effective at the next boundary;
  past epochs are never re-derived. This is the fix for bad point 2.
- **Leader** of slot `s` in epoch `e`: `V_e[(s - e·epoch_len) mod |V_e|]`.
- A slot with no block is simply empty. The next slot's leader builds on the last finalised
  block. Missing a turn never stalls the chain (unlike height-based rotation).

### 3.2 Blocks, endorsements, finality

- **Block** = header (chain id, height, slot, epoch, parent hash, producer key, state root,
  tx root, L1 reference, version) + transactions + the producer's Ed25519 signature over the
  header hash.
- **Endorsement** = a validator's signature over the block hash. A validator endorses at most
  one block per slot; endorsing two is equivocation.
- **Quorum** `q = floor(n/2) + 1` (with n = 3, q = 2). A block **finalises** when it carries
  `q` endorsements from that epoch's validators. Two quorums always intersect, so with at most
  one faulty handler no two conflicting blocks can both finalise.
- **Fork choice**: a node only builds on / endorses a block whose parent is finalised (or the
  genesis). If two conflicting finalised blocks are ever seen, the node halts, logs and
  alerts — that is a safety failure, not a case to resolve.
- **Equivocation evidence**: a block producer signing two distinct blocks for the same
  `(height, slot)` is recorded as evidence; nodes refuse its blocks. Removal from the set is a
  governance action (PoA has no stake to slash).
- **Honest limit, to be written into the docs**: three validators tolerate **one** fault
  (offline or Byzantine). **Two colluding handlers are a majority** and control the chain and
  any bridge quorum. No protocol fixes that; it is the PoA assumption.

### 3.3 Transactions (account model, pending D2)

- `Transfer { from, to, amount, fee, nonce }`, signed by `from`. Fees are paid in the sidechain
  HRV representation.
- `BridgeIn { l1_tx_id, l1_output_index, l1_block_hash, l1_slot, lock_owner, sidechain_recipient, amount }`
  — valid only if the referenced L1 output exists at the required confirmation depth, pays the
  lock script for the configured policy id, and its datum decodes to `LockDatum` with the same
  owner and recipient. `(l1_tx_id, l1_output_index)` is the idempotency key: credited once.
- `BridgeOut { account, amount }` — burns representation, emits a **burn receipt** (receipt id,
  account, amount, finalised block hash, height, slot) that the release tool consumes.
- `SetValidators { new_set, effective_epoch }` — signed by `q` current validators; takes effect
  at `effective_epoch`; duplicate keys rejected; empty set rejected.
- **Supply invariant**: total sidechain HRV = Σ BridgeIn amounts − Σ BridgeOut amounts, checked
  after every block; it can never exceed what was locked. Each node asserts it.

### 3.4 Bridge events and L1 rollback

- The follower tracks the L1 chain **by block hash**, with a configured **confirmation depth**
  `d` (mainnet-like 2160; a smaller value is chosen and recorded for the testnet rehearsal).
  Events seen at depth `< d` are **provisional**; at depth `≥ d` **final**.
- If the L1 chain reorganises, provisional events on the orphaned branch are **retracted**.
  A BridgeIn is only eligible for a sidechain block once it is final.
- A reorg **deeper than `d`** invalidates "final" events; the node halts bridge processing and
  alerts — it does not silently re-credit.
- When a sidechain block contains BridgeIn transactions, the header names the L1 tip the
  producer read. Every endorser checks the BridgeIn against **its own** follower view at depth
  `d`; a mismatch means no endorsement. A handler whose follower is down or behind does not
  endorse bridge blocks (it still endorses non-bridge blocks when it can verify them).

### 3.5 Wire protocol

- Messages: `Hello {chain_id, genesis_hash, version, pubkey}`, `GetBlocks(from_height)`,
  `Blocks`, `NewBlock`, `NewTx`, `Endorsement`, `Evidence`. All signed; chain id mismatch is
  refused. Full mesh of the three handlers is enough for the beta; the spec states it is not
  DoS-hardened.

---

## 4. Work packages

### M0 — Truth pass and validator hardening (Aiken side)

- **P0-1** Move the `lock` validator's attester set and threshold out of script parameters into
  a config datum read from a reference input (so rotation is a transaction, not a redeployment),
  or — if the user prefers — keep parameters but document that rotation is a new lock. Add
  fail-closed rules: no duplicate attesters (the current rule relies on the deployer), empty set
  rejected, `threshold > |set|` rejected, config UTxO identified by NFT.
- **P0-2** Extract each validator body into a pure function that takes `(datum, redeemer,
  own_ref, tx)`; test the wiring (datum decode, `resolve_input`, NFT lookup, signatory check)
  with constructed `Transaction` values. Where the Aiken test framework can build a full
  `ScriptContext`, add one end-to-end test per validator; otherwise prove it on a local devnet.
  Add property/fuzz tests for threshold counts, amounts and boundaries.
- **P0-3** Correct the 51% wording in `cardano_sidechain_research.md` and the architecture /
  technical docs to the n=3 statement in §3.2; correct `bridge_design.md` §4's "datum change"
  wording (it is a script parameter today).
- **P0-4** Move the inert Aiken CI file to the repo root `.github/workflows/` so `aiken check`
  runs on every push.
- **Exit:** `aiken check` green including the new tests; docs corrected.

### M1 — Specification and skeleton — **written 2026-12-25; awaiting user review of the spec**

- ~~Write `blockchain/network_spec.md` (§3) with slot/epoch/leader test vectors.~~ **Written
  (v1.0 draft for review).** It fixes canonical JSON/domain tags, slot/epoch/leader
  arithmetic, the block/endorsement/finality rules (quorum `floor(n/2)+1`, one endorsement per
  finalised parent, stalled-height re-proposal, equivocation evidence), the four transaction
  types and supply invariant, genesis and node-config schemas, L1 confirmation depth and
  reorg handling, and the v1 wire messages.
- ~~Create `blockchain/harvest-node/` with package layout, config format, genesis JSON schema,
  and unit tests for the schedule arithmetic.~~ **Written, Python 3.13 stdlib only:**
  `encoding.py`, `genesis.py`, `schedule.py`, `config.py`, `__main__.py` CLI, example genesis
  and node config, **50 unit tests green** (`python -m unittest discover -s tests -t .` in
  `blockchain/harvest-node`). Includes the spec's two leader tables, epoch-boundary membership
  change, missed slot, quorum values for n = 1…10, distribution counts, and the fail-closed
  genesis/config rejections.
- **Exit:** spec reviewed by the user (then "frozen"); schedule tests green — tests are green,
  the spec review is the remaining gate.
- **Note for the M2 implementer:** the spec's §4.1 fee rule (fee credited to the block
  producer), `min_fee`, and the `BridgeIn` submitter signature are choices made in the draft —
  the user should confirm or change them at review.

### M2 — Node core: single node — **done 2026-12-25; bug-fix pass 2026-12-26**

- ~~Ledger: accounts, nonces, transfers, fees, supply invariant, deterministic state
  transition.~~ `harvest_node/ledger.py`: all four tx types, receipts, pending validator
  change, equivocation evidence, supply invariant, canonical state root (spec §4.3).
- ~~Storage: SQLite append-only block log, receipts; replay reproduces the same state root;
  restart is idempotent.~~ `storage.py`; `verify_chain` re-checks every block, root and
  receipt, and detects block or receipts-table tampering.
- ~~Keys: Ed25519, encrypted keystore (scrypt + ChaCha20-Poly1305), keygen CLI.~~ `keys.py`;
  refuses to overwrite a key file; wrong passphrase fails cleanly.
- ~~Node CLI: `keygen`, `init-genesis`, `start`, `status`, `tx transfer`, `balance`,
  `account`, `block`, `verify-chain`~~ plus `tx burn`, `receipts`; HTTP API in `rpc.py`.
- ~~Exit: one node produces a chain to spec, survives restart, replay matches; property tests
  for supply conservation and invalid-signature rejection.~~ **157 tests green** (50 M1 + 107
  M2), including a live `start` subprocess driven through the CLI on a 200 ms slot devnet.
- **Bug-fix pass 2026-12-26 (M0–M2 review; 10 new regression tests):**
  - Node froze permanently at the epoch boundary where a pending `SetValidators` change
    activated: `build_candidate` computed the state root over the un-activated state (pending
    still set) while `validate_block` activates it, so the node rejected its own blocks.
  - Child blocks with `slot <= parent.slot` were accepted; now enforced in `validate_block`
    (with `parent_slot`) and wired through Node and store replay/verify.
  - Equivocation evidence was accepted from any key over any objects (foreign chain id,
    non-leader signer could be written into state as an equivocator); now the two headers must
    be well-formed headers of this chain and signed by the slot's leader.
  - Unknown header fields are rejected; a `BridgeIn` follower record must carry the requested
    `(l1_tx_id, l1_output_index)`.
  - Keystore: corrupt/hostile scrypt parameters raised raw `ValueError`/`MemoryError` (n =
    2^30 asked for ~1 TB); now bounded and reported as `KeystoreError`; `account_id` verified;
    refuse-to-overwrite is an atomic exclusive create.
  - `verify_chain` now also compares the stored `slot`/`epoch`/`parent_hash`/`producer`/
    `finalised` columns (previously only hash/state_root/JSON); store reads via HTTP go
    through the node lock; `start` joins the tick thread before closing the store and closes
    the store if the bind fails; a schema-version mismatch closes the SQLite connection.
  - Aiken M0: corrected the stale header comment in `lib/harvest/bridge.ak` that still called
    the attester set script parameters.
- **Spec pinned while implementing:** receipt entries in state are block-independent (the full
  receipt's `block_hash` would otherwise cycle through `state_root`); signature entry format
  and canonical state are now written in `network_spec.md` §4.2–4.3.
- **Known limit:** a single node finalises only when it is the sole validator (quorum 1);
  multi-validator finality is M3. BridgeIn needs a `BridgeView`; the real follower is M4.

### M3 — Consensus and P2P: three nodes — **implemented 2026-12-26; 24 h soak outstanding**

- ~~Implement the PoA engine of §3.1–3.2: slot timer, leader proposal, endorsement collection,
  finality certificate, epoch-pinned validator set, fork choice, equivocation evidence.~~
  `harvest_node/node.py`: `tick` drives the slot leader; the honest endorsement rule runs on
  every received candidate (one endorsement per finalised parent, persisted in the SQLite
  `endorsements` table before it is gossiped); a block finalises on `q_e` distinct endorsements
  from `V_e`; stalled heights re-propose the same candidate; equivocation evidence is detected
  from two signed headers for one `(height, slot, producer)`, gossiped, carried into the next
  block header and recorded in state; two conflicting *certified* blocks halt the node.
- ~~Replace `poa_consensus.py`~~ — **deleted**; `AGENTS.md` §2.1 records it as superseded (the
  old file is in git history at `a986cb6^`), not kept beside the new engine.
- ~~P2P: mutually authenticated full mesh, gossip of transactions/blocks/endorsements,
  catch-up sync, chain-id check, basic rate limits.~~ `p2p.py`: TCP JSON lines, signed `Hello`
  (Ed25519 over the chain id, genesis hash, version, pubkey, listen address) with disconnect
  on any mismatch or bad signature; gossip relay with content dedupe; `GetBlocks`/`Blocks`
  catch-up on connect, on gaps and after partitions; 2 MB line cap, 500 msg/s token bucket,
  32-peer cap. **Not DoS-hardened, no TLS, no peer scoring.**
- ~~**Fault-injection harness** (in-process and over sockets)~~ `harness.py` (`InProcessNetwork`,
  `make_cluster`: partitions, offline nodes, blocked links, injected messages) and
  `tests/test_harness.py` / `test_consensus.py` / `test_p2p.py` cover: leader offline; handler
  offline for k slots, restart from its store and catch-up; equivocating leader (two headers
  in one slot) recorded in state and refused; partition (minority stalls, majority continues,
  heal without divergence); stale/forged blocks; invalid transactions; double-spend race;
  clock skew; dropped endorsements recovered by re-proposal; a conflicting certified block
  halts; signed `Hello` handshake over real sockets. **"Lagging follower" is M4's L1 follower
  and does not exist yet** — what is tested here is a lagging *node* catching up.
- **Exit gate:** fault suite green (**188 tests pass**). The **24 h soak has not been run.**
  A 15 s real-time in-process 3-node soak was run on 2026-12-26: 75/75 slots → 75 finalised
  blocks, 75 submitted / 75 included transfers, 3,100 messages, 0 safety violations, all
  nodes on the same state root, `verify_chain` clean (`harvest-node soak`). That is a short
  smoke of the node logic, not the 24 h gate; the socket cluster is covered by tests only.

### M4 — Bridge: the sidechain half

- **Follower process** (per D5): reads L1 blocks, verifies hash linkage and depth, indexes the
  lock script address (UTxOs + inline datums), writes provisional / final / retracted events.
  Tested against a **simulated L1 feed** that can roll back 1…d blocks.
- **BridgeIn** included in blocks and verified by every endorser against its own follower;
  idempotent on `(l1_tx_id, l1_output_index)`; blocked while the node's follower is behind.
- **BridgeOut** burn + receipt; receipts queryable by id.
- **Release tool**: takes finalised receipt(s), confirms the lock UTxO is still unspent, builds
  the Cardano release transaction (owner output, full amount of the policy, attester
  requirement), collects the attester signature(s), submits. No detached signed payload is
  introduced — the attester signs the transaction itself (`bridge_design.md` §5).
- **Exit:** on the fake-L1 + local cluster: lock → credit → transfer → burn → release →
  observed; replay rejected; rollback before depth retracts; deep reorg halts and alerts.

### M5 — Preview / Pre-Production rehearsal

- Install `cardano-node` + `cardano-cli` (native Linux, or Docker Desktop — the daemon must be
  started) following the node guide's Linux/VM assumption; sync the testnet.
- Human steps: a testnet wallet, tADA from the testnet faucet, mint a **test HRV token** (its
  own policy id — never the mainnet HRV policy), deploy `lock` parameterised by the test
  policy id and attester set.
- Run **three separate node processes on three separate machines/VMs**, each with its own
  follower; for the rehearsal, one machine may host all three only if labelled as such — the
  beta acceptance run needs three real machines.
- Acceptance script: lock → credit → transfer → burn → release → verify on the testnet
  explorer; repeat with a handler killed, a follower stopped, a node restarted; record
  confirmation depth, credit latency, slot time.
- Stress: sustained transaction load, block-size boundary, long soak (72 h), restart mid-flight.
- Write the test report into `blockchain/documentation/` with the numbers observed.
- **Exit:** §7 checklist complete.

---

## 5. What is deliberately **not** in this plan

- The two NFT mint policies (`NFT-plan.md`) — separate work, can run in parallel.
- Smart contracts / VM on the sidechain (roadmap Phase 2), explorer, wallet UI (Phase 3),
  membership NFTs (deferred until the chain runs), public site changes beyond truth corrections.
- Mainnet deployment of the lock, or any real HRV being locked. The rehearsal uses a test token.
- Changing the mainnet custody decision (D3) or adding a refund path (D6) — both stay as the
  user settled them unless the user changes them.

---

## 6. Risks to state plainly

- **The 3-handler limit is structural.** One faulty handler is tolerated; two colluding handlers
  own the chain and any bridge quorum. This is PoA, not a bug to fix.
- **The bridge is custodial** (settled). Whoever holds the attester threshold can release every
  locked HRV; a lost key with no refund path strands it.
- **The follower is load-bearing.** A handler with a faulty or stale follower can credit wrongly
  unless the endorsement rule (§3.4) is actually enforced — hence the fault tests.
- **The 8 GB / dual-core handler spec was written before the follower was known.** A local
  `cardano-node` plus the node process fits a small VM on the testnets; on mainnet the hardware
  numbers must be re-measured and the guide updated, not assumed.
- **Human dependencies:** faucet tADA, testnet wallets, three machines, and the user's answers
  to D1–D7.

---

## 7. Exit checklist — ready for beta with three actual Node Handlers

- [ ] `network_spec.md` v1 frozen; genesis file published; chain id fixed
- [ ] Three machines install from the written guide and reach the same genesis (verified by
      someone who did not write the guide)
- [ ] Consensus: blocks finalise with 2-of-3 endorsements; one handler offline → chain keeps
      finalising; restart catches up; equivocation detected and refused; no conflicting finalised
      blocks in any test
- [ ] Bridge on the testnet: lock → credit → transfer → burn → release → observed, with a test
      HRV token; depth respected; duplicate / replay rejected
- [ ] Rollback drill passed (provisional retracted; deep reorg halts and alerts)
- [ ] Keys: node key and attester key procedures written and exercised; no key ever in the repo
- [ ] Fail-closed Aiken rules green, validator-body tests green, CI at repo root green
- [ ] Docs truthful: custodial, no-refund, corrected 51% statement, and a node guide rewritten
      from specification to actual commands
- [ ] Runbook: how to stop, replace a handler, rotate attesters, recover a restarted node
- [ ] Basic monitoring: status endpoint, logs, a health check for the follower
- [ ] Test report with measured slot time, credit latency, confirmation depth and soak result
