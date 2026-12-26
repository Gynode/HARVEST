# HARVEST sidechain — network specification

**Version 1.0 (draft for review) · 2026-12-25 · M1 of `NETWORK-PLAN.md`; M2 and M3 pins
marked in place (2026-12-25, 2026-12-26).**

This is the contract the node (`blockchain/harvest-node/`), the fault harness and the docs are
written against. It settles the choices `NETWORK-PLAN.md` §3 listed as P0. Decisions D1–D7
(Python node, account model, 2-of-3 testnet attesters, Preview then Pre-Production, own
`cardano-node` follower, no refund, DAO mint policies out of scope) are inputs to it.

Anything marked **OPEN** is not settled yet and must not be assumed.

---

## 1. Encoding and hashing

- **Canonical JSON**: UTF-8, keys sorted, separators `,` and `:` with no whitespace, no NaN or
  floats where integers are specified. All hashes are SHA-256 (32 bytes, lower-case hex).
- **Domain separation**: every hash and signature input starts with an ASCII domain tag followed
  by `\n`, so one kind of signed object can never be replayed as another.
- **Account id**: `blake2b-224(ed25519_public_key)` — 28 bytes, the same width as a Cardano
  payment key hash. Accounts are identified by this id; keys are Ed25519 (64-byte signatures).
- **Validator id**: the Ed25519 public key (32 bytes hex). The `name` is a label only and never
  authorises anything.
- Tags: `harvest-block-v1`, `harvest-tx-v1`, `harvest-txroot-v1`, `harvest-state-v1`,
  `harvest-endorse-v1`, `harvest-receipt-v1`, `harvest-hello-v1`.

## 2. Time: slots, epochs, leaders

- **Slot** `s = floor(unix_ms / slot_ms)`. `slot_ms` is a genesis parameter; default **5000**.
- **Epoch** `e = s // epoch_len`. `epoch_len` is a genesis parameter in slots; default **60**
  on the testnet (5 minutes at 5 s slots), so a validator-set change is observable quickly.
- **Position in epoch** `p = s % epoch_len`; epoch `e` spans slots `[e·L, (e+1)·L − 1]`.
- **Validator set** `V_e = [v_0 … v_{n-1}]`, ordered, fixed for epoch `e` and committed in
  state. `V_0` is the genesis list. A `SetValidators` transaction carried by a block in epoch
  `e` must set `effective_epoch = e + 1`; it is the only way `V` changes. At most one pending
  change per boundary. Past epochs are never re-derived.
- **Leader of slot `s`**: `V_e[p mod n]`.
- **Quorum** `q_e = floor(n / 2) + 1` (with n = 3, **q = 2**; with n = 4, 3; with n = 5, 3).
  A strict majority, not a fixed 2/3: any two quorums intersect whatever `n` is, which is what
  finality safety needs. The bridge attester threshold is separate (genesis config, normally
  `ceil(2n/3)`).
- **A missed slot is empty.** The chain's height counts blocks, not slots. The next leader
  after a missed slot builds on the last finalised block (height `h + 1`), not on `slot`; the
  schedule never shifts because a leader was offline. This is the fix for the height-based
  rotation in `poa_consensus.py`.
- **Distribution note:** when `epoch_len` is not a multiple of `n`, the first
  `epoch_len mod n` validators get one extra slot in that epoch. 60 slots divides evenly over
  3, 4, 5, 6, 10, 12, 15, 20 and 30 validators; with 7 validators the first 4 get 9 slots and
  the rest 8.

### 2.1 Test vectors (epoch_len = 6, `V_0 = [A, B, C]`)

| slot | epoch | position | leader |
|---|---|---|---|
| 0 | 0 | 0 | A |
| 1 | 0 | 1 | B |
| 2 | 0 | 2 | C |
| 3 | 0 | 3 | A |
| 5 | 0 | 5 | C |
| 6 | 1 | 0 | V_1[0] |

If epoch 0 commits `SetValidators effective_epoch = 1` with `V_1 = [C, A, B]`:

| slot | epoch | position | leader |
|---|---|---|---|
| 6 | 1 | 0 | C |
| 7 | 1 | 1 | A |
| 8 | 1 | 2 | B |
| 9 | 1 | 3 | C |

If A misses slot 7, slot 8's leader is still B and builds on the last finalised block.
`tests/test_schedule.py` implements these vectors.

## 3. Blocks, endorsements, finality

**Block** = `header` + `producer_signature` + `transactions` + `endorsements`.

Header fields:

| Field | Meaning |
|---|---|
| `version` | 1 |
| `chain_id` | from genesis |
| `height` | 1 for the first block; otherwise parent height + 1 |
| `slot` | the slot it is proposed in; **strictly greater** than the parent's slot |
| `epoch` | must equal `slot // epoch_len` |
| `parent_hash` | hash of the parent header; the genesis hash for height 1 |
| `producer` | validator id; must be the leader of `slot` |
| `tx_root` | `hash("harvest-txroot-v1", [tx ids in order])` |
| `state_root` | `hash("harvest-state-v1", canonical state after the block)` |
| `l1_ref` | `null` or `{block_hash, block_no, slot}` — the L1 tip the producer read; **required** when the block contains a `BridgeIn` |
| `evidence` | list of equivocation evidence items (may be empty) |

- The header carries exactly the fields in the table — an unknown field is rejected —
  and every field is type- and range-checked before state is consulted. A child block's
  `slot` must be strictly greater than its parent's (a block cannot go back in time).
- `block_hash = sha256("harvest-block-v1\n" || canonical(header))`.
- `producer_signature` = Ed25519 over `block_hash`.
- **Endorsement** = `{validator, signature}` where the signature is Ed25519 over
  `"harvest-endorse-v1\n" || block_hash`. Only validators in `V_e` count, each at most once.
- **Finality**: a block is final when it carries `q_e` distinct valid endorsements from
  `V_e`. The endorsements are the finality certificate; they are gossiped separately and
  attached to the block.
- **Endorsement rule (honest validator):** endorse a block only when
  (1) its `parent_hash` is the validator's current highest **finalised** block (or genesis),
  (2) it is valid under the ledger applied to that parent, (3) the producer is the slot's
  leader, and (4) the validator has **not already endorsed a block with that parent** — at
  most one endorsement per finalised parent (equivalently, per height). The endorsement is
  persisted before it is sent. A validator never endorses two different blocks at the same
  height.
- **Fork choice**: the chain is the sequence of finalised blocks; a node builds on and endorses
  only against its highest finalised block. Unfinalised candidates may exist; two conflicting
  finalised blocks at the same height are impossible with at most one Byzantine validator
  (quorums intersect). If a node ever sees two, it **halts, logs and alerts** — it does not
  choose.
- **Stalled height (re-proposal)**: if a candidate at height `h+1` gathers some endorsements
  but not `q_e` (e.g. a validator is offline), the next slot's leader does not invent a second
  block for that height: it re-proposes the same candidate (same transactions, hence same
  hash) if it has seen one, and nodes re-gossip blocks and endorsements they hold. When `q_e`
  validators have seen the same candidate it finalises.
- **Equivocation**: a producer signing two distinct headers for the same `(height, slot)` is an
  equivocator. The two signed headers are **evidence**; once a node holds evidence it records
  it in state and refuses the equivocator's blocks and endorsements. Evidence is only valid
  when both headers are well-formed headers of this chain (same `chain_id`, version and
  epoch arithmetic — pinned 2026-12-26) **and** the signer is the leader of that slot, so an
  arbitrary key cannot get itself recorded as an equivocator. PoA has no stake to
  slash; removal from `V` is a `SetValidators` transaction, which itself needs `q_e`.
- **Honest limit, in the docs not the appendix**: three validators tolerate **one** faulty
  (offline or Byzantine) handler. **Two colluding handlers are a majority** and control the
  chain and any bridge quorum. No protocol fixes that.

## 4. Transactions (account + nonce ledger)

Each account has a balance and a `next_nonce`, starting at 0. A transaction is
`{type, body, id, signatures}`; `id = sha256("harvest-tx-v1\n" || canonical(body))`.
`signatures` is a list of `{pubkey, signature}` — Ed25519 public key (64 hex) and
signature (128 hex). Signature messages are `"harvest-tx-v1\n" || id bytes` (the id
is the hash already computed). Transactions apply in block order; the first failure
invalidates the whole block.

| Type | Body | Authorisation | Rules |
|---|---|---|---|
| `Transfer` | `from, to, amount, fee, nonce` | signature of `from`'s key | `nonce == next_nonce[from]`; `amount > 0`; `fee >= min_fee`; `balance[from] >= amount + fee`; move `amount` to `to`, `fee` to the block producer |
| `BridgeOut` | `from, amount, fee, nonce` | signature of `from`'s key | same checks as `Transfer`; burns `amount`; `fee` to the producer; emits a **burn receipt** |
| `BridgeIn` | `l1_tx_id, l1_output_index, l1_block_hash, l1_block_no, l1_slot, lock_owner, sidechain_recipient, amount` | submitter is any validator (see below) | `(l1_tx_id, l1_output_index)` **not previously credited ever**; the L1 output is final at depth `d` in the producer's follower view; it pays the genesis lock address, holds exactly `amount` of `(hrv_policy_id, hrv_asset_name)`; its inline datum is a `LockDatum` whose `owner == lock_owner` and `sidechain_recipient == sidechain_recipient`; credits `amount` to account `sidechain_recipient` (the 28-byte account id) |
| `SetValidators` | `new_set, effective_epoch` | signatures of `q_e` validators of the block's epoch `e` | `effective_epoch == e + 1`; no pending change for that epoch already; `new_set` non-empty, no duplicate pubkeys; recorded as pending and activated at the boundary |

- The follower answer for a `BridgeIn` must be a record for the **requested**
  `(l1_tx_id, l1_output_index)` — its identity fields are compared, not assumed — and it
  must agree with the transaction on every field listed above (pinned 2026-12-26).
- `BridgeIn` is authorised by the lock on L1, not by an account signature. Its envelope carries
  a validator `submitter` signature so gossip is attributable; **every endorser re-checks it
  against its own follower view** (§6). A handler whose follower is down or behind must not
  endorse a block containing a `BridgeIn`.
- **Fees** are in base units of the HRV representation and are credited to the block producer's
  account. `min_fee` is a genesis parameter (example: 1). No decimals are implied; amounts are
  integers.
- Nonces increment by one for every applied `Transfer` or `BridgeOut` from the account.

### 4.1 Supply invariant

After every block, and asserted by every node:

```
total_supply = sum(genesis allocations) + sum(BridgeIn.amount) - sum(BridgeOut.amount)
```

Fees do not change `total_supply`. A node also tracks the L1 locked amount from its follower
and refuses any state with `total_supply > l1_locked_hrv`.

### 4.2 Burn receipts

A full receipt is `{receipt_id, tx_id, account, amount, block_hash, height, slot, tx_index}`
with `receipt_id = sha256("harvest-receipt-v1\n" || canonical(receipt without receipt_id))`.
A receipt exists only once its block is **final**. The release tool (M4) consumes finalised
receipts. The exact receipt → Cardano-release-transaction binding is specified in M4;
nothing in this document authorises a release on its own.

**Pinned 2026-12-25 (M2): the state commits to the receipt *entry*, not the full receipt.**
The full receipt contains `block_hash`, which hashes the header, which contains
`state_root`, which hashes the state — putting the full receipt in the state would be a
cycle. The state therefore holds entries `{tx_id, account, amount, height, slot, tx_index}`
(block-independent); the block hash and `receipt_id` are derived from the finished header
and written beside the block, in the receipts table and the API.

### 4.3 Canonical state (pinned 2026-12-25, M2)

`state_root = sha256("harvest-state-v1\n" || canonical(state))` where `state` is:

```
{
  "accounts": { "<id>": {"balance": int, "nonce": int}, ... },   // only entries with balance != 0 or nonce != 0
  "credited": [ ["<l1_tx_id>", <l1_output_index>], ... ],          // sorted
  "equivocators": [ "<pubkey>", ... ],                             // sorted, unique
  "pending": null | {"effective_epoch": int, "validators": [ {"name", "pubkey"}, ... ]},
  "receipts": [ {"tx_id", "account", "amount", "height", "slot", "tx_index"}, ... ],  // sorted by (height, tx_index, tx_id)
  "total_supply": int
}
```

Genesis state: accounts = genesis `allocations` (entries above zero), `total_supply` = their
sum, everything else empty. After every block `total_supply` must equal the sum of balances.

## 5. Genesis and configuration

**Genesis JSON** (canonical JSON is hashed):

```json
{
  "version": 1,
  "chain_id": "harvest-preview-1",
  "slot_ms": 5000,
  "epoch_len": 60,
  "min_fee": 1,
  "validators": [
    {"name": "nh-1", "pubkey": "<64 hex>"},
    {"name": "nh-2", "pubkey": "<64 hex>"},
    {"name": "nh-3", "pubkey": "<64 hex>"}
  ],
  "allocations": {},
  "bridge": {
    "l1_network": "preview",
    "hrv_policy_id": "<56 hex>",
    "hrv_asset_name": "",
    "lock_address": "<bech32>",
    "confirmation_depth": 200
  }
}
```

- `genesis_hash = sha256(canonical(genesis))`. A node refuses any peer whose `genesis_hash`
  differs from its own.
- `allocations` maps account id (56 hex) to an integer starting balance. It is empty for a
  bridged-only network; a devnet may pre-fund test accounts. On the testnet the only HRV is
  representation credited from a **test** HRV token with its own policy id — never the mainnet
  HRV policy.
- `confirmation_depth` is the number of L1 blocks an observed lock must be buried under before
  it is final. The mainnet figure is a governance/ops choice (Cardano's security parameter k is
  2160); the Preview/Pre-Production rehearsal records the value it uses. The example value 200
  is a placeholder.
- **State** (hashed for `state_root`): the canonical state is pinned in §4.3.

**Node configuration** is TOML (`tomllib` is stdlib):

```toml
[node]
name = "nh-1"
data_dir = "data/nh-1"
listen = "127.0.0.1:9001"          # HTTP JSON API (local tooling)
p2p_listen = "127.0.0.1:9101"      # optional (M3): P2P listen address; omit = single-node, no P2P
key_file = "keys/nh-1.key"         # path only; the key never lives in the repo
peers = ["127.0.0.1:9102", "127.0.0.1:9103"]   # P2P addresses of the other Node Handlers

[chain]
genesis = "genesis.json"

[bridge]
enabled = true
l1_source = "node-to-client"   # or "hosted-api" for local development only
l1_target = "<path to node.socket or URL>"
```

## 6. Bridge events and L1 rollback

- The follower indexes the genesis `lock_address` on L1 by block hash. An **event** is
  `(l1_tx_id, l1_output_index, l1_block_hash, l1_block_no, l1_slot, owner, sidechain_recipient,
  amount)`.
- **Confirmation depth** `d`: an event at block `b` is **provisional** while
  `tip.block_no − b < d` and **final** at `≥ d`. Only final events are eligible for a
  `BridgeIn`.
- **Reorg**: if the follower's L1 chain changes, provisional events on the orphaned branch are
  **retracted**. A reorg deeper than `d` invalidates "final" events: the node **halts bridge
  processing and alerts**; it does not silently re-credit.
- In a block containing `BridgeIn` transactions, the header's `l1_ref` names the L1 tip the
  producer read. Every endorser checks each `BridgeIn` against **its own** follower view at
  depth `d`; a mismatch means no endorsement.

## 7. Wire protocol (v1)

JSON messages over TCP, one per line. Every object carries a string `type`. Every session starts
with `Hello`:

```
{"type": "Hello", "chain_id": ..., "genesis_hash": ..., "version": 1,
 "pubkey": "<64 hex>", "listen": "host:port", "signature": "<128 hex>"}
```

`signature` is Ed25519 over `"harvest-hello-v1\n" || canonical(Hello without "signature")` (the
`type` field is included). A peer with a different `chain_id`, `genesis_hash` or `version`, an
unknown field, or an invalid signature is disconnected — **pinned 2026-12-26 (M3)**. After the
handshake each side sends `GetBlocks {from_height: its head height + 1}` (catch-up).

| Message | Direction | Payload |
|---|---|---|
| `GetBlocks {from_height}` | any → peer | request finalised blocks from `from_height` (at most 500) |
| `Blocks {blocks}` | peer → any | reply: finalised blocks with their certificates, in height order; the receiver re-validates each and appends it to its head |
| `NewBlock {block}` | leader → peers | a candidate block (or a re-proposed / newly finalised one); a block beyond the receiver's head + 1 makes it send `GetBlocks` |
| `NewTx {tx}` | any → any | a transaction for the mempool (re-validated; invalid ones are dropped) |
| `NewEndorsement {block_hash, endorsement}` | endorser → peers | `endorsement = {validator, signature}` over `"harvest-endorse-v1\n" \|\| block_hash`; **pinned 2026-12-26 (M3)**: `block_hash` travels with the endorsement so it can be verified before the block arrives |
| `Evidence {item}` | any → any | `{a: {header, signature}, b: {header, signature}}` — two signed conflicting headers |

Endorsements are gossiped as they are made and re-gossiped with a re-proposed candidate. A
message with a known content (same block hash, same `(block_hash, validator)` endorsement, same
tx id, same evidence pair) is ignored, so gossip terminates. Full mesh among the three Node
Handlers is enough for the beta. The implementation caps a line at 2,000,000 bytes, a
connection at 500 messages/s (burst 500) and the manager at 32 peers; this is **basic
protection only — the protocol is not DoS-hardened**, and the spec says so rather than implying
otherwise.

## 8. Out of scope for v1

Smart contracts / a VM on the sidechain, light clients, slashing (PoA has none), finality
gadgets beyond the endorsement certificate, DoS hardening, and any mainnet deployment. The DAO
validators (`NFT-plan.md`) are a separate track and are not read by the sidechain in v1.
