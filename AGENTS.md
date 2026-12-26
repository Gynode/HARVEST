# AGENTS.md — HARVEST

Read this before doing any work in this repository. It is the honest inventory: what HARVEST is, what
actually exists on disk, and which documents in here cannot be trusted at face value.

Last verified: **2026-09-19**, against the working tree at `C:\HARVEST`.

---

## 1. What HARVEST is

HARVEST is a permissioned **Proof-of-Authority (PoA) sidechain for the Cardano ecosystem**, and the
**HARVEST DAO** that governs its treasury.

- **HRV coin** — **already minted on Cardano mainnet as a Cardano Native Token (CNT): 1,000,000,000.** This is
  the only HRV: the sidechain represents the locked CNT rather than minting its own. Used for transaction fees,
  governance and in-app rewards. Two wallets have since been lost, so the amount actually remaining is
  unconfirmed — see §3.
- **NFTs** — **3,124 designed NFTs** for the collection, plus **#0000**, which is reserved as the project's
  Discord icon. **None has been minted yet**, and the artwork is not currently located. When minted, Cardano
  NFTs are locked on the mainnet and represented as wrapped NFTs on HARVEST, and vice versa.
- **Node Handlers (Masters)** — the authorised validators. Round-robin block production at a fixed interval,
  authorised by identity and reputation rather than stake or computation. Minimum spec: dual-core CPU,
  8 GB RAM, 250 GB SSD, 10 Mbps up/down, Ubuntu 20.04+.
- **HARVEST DAO** — proposal lifecycle with Node Handler review, quadratic voting, and a multi-signature
  treasury. The treasury is **unfunded** and funding is **being sourced**: no source is named, the asset is
  **fiat**, and the target is **2027**. See §3.1 item 5.

  **QSTP and Project Catalyst were both removed as funding sources on 2026-09-19**, by the user. Before that,
  this line and the roadmap named QSTP (Qatar Science and Technology Park) entry in Q1 2026 through the
  Compu-AId & ALSYS business — a date that had already passed by the time it was removed, and an earlier
  version of the line claimed "$100K of ADA backing", which was wrong on both the amount and the asset.

### Direction, as decided on 2026-09-18

The sidechain + DAO material in `blockchain/` is the current project, built on **Cardano / Plutus** (eUTxO,
via the Cardano Sidechain Toolkit), with on-chain code in **Aiken**. The treasury is unfunded and holds
nothing — funding arrives as fiat converted into an on-chain asset on entry — so **HRV has no value today**.

The **RWA positioning is superseded**, but not everything it claimed was wrong. It was published on the repo's
Docusaurus site until 2026-09-18, when that content was replaced (it remains in git history), and in the
`Gynode/HARVEST` history of Mar–May 2025: HRV as a Cardano Native Token backed by real-world assets,
Shari'ah-aligned, launched through an anti-whale smart wallet (send ADA, receive HRV at a fixed rate), revalued
roughly annually through a CSWAP liquidity pool, with lost wallets treated as burned. The token half of that is
true — HRV is minted on Cardano as a CNT. Superseded is the *positioning around it*: the CSWAP pool, the
smart-wallet launch, the annual revaluation. Do not build against those without asking.

---

## 2. What actually exists — component inventory

### 2.1 `blockchain/blockchain_code/` — prototypes, not software

Everything here is a single-file demonstration. None of it has networking, persistence, real cryptography,
or any connection to Cardano. There is no chain state, no mempool, no storage layer.

| File | What it really does |
|------|---------------------|
| ~~`core_components/poa_consensus.py`~~ | **Removed 2026-12-26 (M3 of `NETWORK-PLAN.md`), superseded, not patched.** It was a round-robin demo: leader by block height, `height = len(transactions)`, signed with the literal `"signed_by_leader"`, `validate_block()` always `True`. The real PoA consensus is `blockchain/harvest-node/harvest_node/node.py` (slot-timed leader, endorsements, finality certificate, equivocation evidence, fork choice — `network_spec.md` §3). The old file is in git history (`a986cb6^`). |
| `smart_contracts/hrv_token.py` | In-memory `dict` of balances. `transfer`/`mint`/`burn` mutate the dict and `print`. No signing, no authorisation beyond an `owner` string comparison, no persistence. |
| `smart_contracts/nft_contract.py` | Same shape for NFTs: an in-memory `nfts` dict, a monotonic `token_counter`, `metadata_uri` stored as given, `royalty_percentage` hardcoded to `0` as a placeholder. Its `__main__` mints the 3,124 collection NFTs into a dict. |
| `tools/harvest_cli.py` | An `argparse` skeleton whose handlers `print` things like `"Balance for {addr}: 1000 HRV (placeholder)"`. The imports of the core components are **commented out**. It does not call anything. |
| `tools/harvest_wallet.py` | Basic wallet sketch. Same standard. |
| `tools/harvest_explorer.py` | Explorer sketch. Same standard. |
| `tools/batch_mint_nfts.py` | Batch-mint sketch. Same standard. |

### 2.2 `blockchain/harvest_dao_package/harvest_dao/contracts/` — the substantive code

This is the best code in the repository: typed, dataclass-based, with real logic and docstrings. It is still
a **simulation**, not a deployable contract — everything runs in-process against a mock object that exposes
`add_pending_transaction()`.

| File | Contents |
|------|----------|
| `governance_token.py` | `GovernanceToken`: balances, delegation (`delegate`/`revoke_delegation`), `get_voting_power()` computed as own balance + delegated-in − delegated-away, `create_voting_snapshot(block_number)`, `can_create_proposal()` against `min_proposal_threshold` (0.1% of supply), `get_top_voters()`. |
| `proposal_manager.py` | `ProposalType` and `ProposalStatus` enums, full lifecycle from `DRAFT` through `EXECUTED`/`CANCELLED`, Node Handler review stage. |
| `voting_mechanism.py` | Quadratic voting, quorum and threshold handling. |
| `treasury_manager.py` | `AssetType` enum, multi-signature approvals, yield strategy, funding preparation. |

Each contract has an `if __name__ == "__main__"` block that exercises it and prints results — that is how they
are meant to be run.

`harvest_dao/tests/` and `harvest_dao/tools/` are **empty directories**. There is no test file anywhere under
`blockchain/`, and no linter or CI configuration for the Python code.

### 2.3 `blockchain/harvest_dao_package/harvest-dao-interface/` — a UI mockup

React 19 + Vite 6 + Tailwind 4 + shadcn/ui (Radix primitives, Recharts, react-router-dom, react-hook-form,
zod). Package manager is **pnpm** (`packageManager: pnpm@10.4.1`), with a `pnpm-lock.yaml`.

Components: `Dashboard`, `Proposals`, `Voting`, `Treasury`, `Governance`, `Sidebar`, plus ~50 shadcn/ui
primitives under `src/components/ui/`.

**It is not connected to anything.** A search of `src/` for `fetch(`, `axios`, `localhost`, `127.0.0.1`, and
`http://` returns nothing but an SVG asset; `Proposals.jsx` defines its data as a local `const proposals = []`.
There is no API layer, no contract binding, no wallet integration.

**Swept to the true configuration on 2026-09-19.** Every screen previously rendered invented data — a $52.7M
treasury, an allocation of HRV and stablecoins, three yield strategies ("USDC Compound", "DAI Yearn"), five
proposals with vote counts, three Node Handlers and three committee members with Ethereum `0x…` addresses —
and this file described it only as "hardcoded". A dashboard asserting $52.7M for an unfunded treasury is not a
mockup of a design; it is a claim about the world, and to anyone but its author it reads as one. The data
arrays are now empty, `components/EmptyState.jsx` says why on each screen, and the header reads "Not connected"
rather than showing a connected wallet.

### 2.4 Documentation

`blockchain/development_plan/` (`harvest_blockchain_architecture.md`, `harvest_development_roadmap.md`,
`cardano_sidechain_research.md`, `todo.md`) and `blockchain/documentation/` (`technical_documentation.md`,
`node_handler_guide.md`, `user_guide.md`) are **design and intent documents written in the present tense about
software that does not exist**. `technical_documentation.md` describes `poa_consensus.py` as implementing
block signing and validation; `todo.md` ticks Phases 1–6 (core blockchain, smart contracts, tools,
documentation) as complete.

Treat all of it as specification, never as evidence of a working system. `cardano_sidechain_research.md` is
the exception — it is a genuine summary of how Cardano sidechains and PoA actually work, and is accurate.

### 2.5 `blockchain/harvest-onchain/` — the Aiken project (new, 2026-09-19)

**The first real on-chain code in the repository** — the only code here that can actually execute on Cardano.
Created 2026-09-19 with `aiken new`, once `onchain_design.md` had settled what to write.

| Path | What it is |
|------|-----------|
| `aiken.toml` | `gynode/harvest-onchain`, compiler `v1.1.23`, Plutus `v3`, depends on `aiken-lang/stdlib` `v3.1.0` |
| `lib/harvest/types.ak` | Shared types: `ProposalType`, `ProposalStatus`, `VoteChoice`, `VotingType`, `VotingParameters`, `VotingPower`, `Snapshot`, `Tally`, `ProposalDatum`, `Funding`, `ConfigDatum`, `GovernanceAction` |
| `lib/harvest/voting.ak` | The voting rules ported from `voting_mechanism.py`, with 23 tests — several of them degenerate-configuration cases, see below |
| `lib/harvest/bridge.ak` | The bridge lock's release rules, the bridge config rotation rules, and the extracted lock/config spend bodies, with 32 tests. Design in `blockchain/bridge_design.md` |
| `lib/harvest/governance.ak` | **The proposal lifecycle rules** — review, start voting, vote, finalize, cancel, execute, creation — with 36 tests. Pure functions; the Python `proposal_manager.py` is the specification |
| `lib/harvest/treasury.ak` | **Treasury spend rules** — proposal authorisation (Passed FundingRequest, exact payment, timelock), change confinement, M-of-N committee — with 26 tests |
| `lib/harvest/config.ak` | **Parameter/config update rules** — a Passed `ParameterChange` proposal past its timelock, the replacement datum equal to the value the proposal committed, and the same committee M-of-N rule as the treasury — with 14 tests |
| `validators/lock.ak` | **The bridge lock script** — a thin shell around `bridge.ak`'s rules. Parameterised by `bridge_config_hash`, `config_policy`, `config_name` and `policy_id`; the attester set and threshold are read from the `BridgeConfigDatum` reference input (changed 2026-12-25) |
| `validators/bridge_config.ak` | **The bridge-config script** — the only path that changes the attester set/threshold. Old threshold must sign; new config must be sane (non-empty, no duplicates, `0 < threshold ≤ |set|`) |
| `validators/governance.ak` | **The governance spend script** — a thin shell around `governance.ak`, plus signatures and the validity interval. Threads the proposal UTxO by a state NFT pinned to its own address; reads `voting_supply` from a config reference input |
| `validators/treasury.ak` | **The treasury spend script** — verifies the named proposal carries the governance state NFT, decodes it, and calls `treasury.ak`. The payout asset is HRV; `recipient` is a payment key hash |
| `validators/config.ak` | **The parameter/config script** — the only path by which the config datum changes. Requires the named Passed `ParameterChange` proposal as a spent input (which also runs the governance `Execute` transition), exactly one config-NFT continuation at the same address, and committee signatures |

`aiken check` runs **167 tests, all passing** (2026-12-25). `aiken build` emits `plutus.json` containing
`lock.lock.spend`, `bridge_config.bridge_config.spend`, `governance.governance.spend`,
`treasury.treasury.spend` and `config.config.spend`.

### 2.5.1 `blockchain/harvest-node/` — the sidechain node (M2–M3, 2026-12-25/26)

The Python 3.13 node core built by `NETWORK-PLAN.md` (decisions D1–D7). A single node holds the account
ledger, stores finalised blocks in SQLite and replays them; three or more nodes form a cluster with the PoA
consensus of `network_spec.md` §3 (slot leader, endorsements, 2-of-3 finality quorum, epoch-pinned validator
set, equivocation evidence, stalled-height re-proposal, conflict halt) over a TCP JSON-line P2P layer with
signed `Hello` handshakes (§7). **188 tests green** (`python -m unittest discover -s tests -t .` in that
directory; `cryptography` in the venv).

| Module | What it does |
|--------|--------------|
| `encoding.py`, `genesis.py`, `schedule.py`, `config.py` | canonical JSON/hashes; genesis schema and hash; slot/epoch/leader arithmetic; node TOML (optional `p2p_listen` turns P2P on; `listen` stays the HTTP API) |
| `keys.py`, `tx.py` | Ed25519 keys and the encrypted keystore (bounded scrypt parameters); tx envelopes and builders |
| `blocks.py`, `ledger.py` | headers, signatures, endorsements, evidence, receipts; the account/nonce ledger, the four tx types, supply invariant, canonical state root, block validation |
| `storage.py` | SQLite block log, receipts table, endorsements table (one endorsement per finalised parent, persisted before sending), replay, `verify_chain` |
| `node.py` | `Node`: mempool, slot-timed production, endorsement rule, candidate pool, finality, evidence, conflict halt, catch-up via `GetBlocks`, message dispatch |
| `p2p.py` | `PeerManager` / `PeerConnection`: signed Hello, JSON-line gossip, catch-up, 2 MB line cap, 500 msg/s rate limit, 32-peer cap |
| `harness.py` | `InProcessNetwork` and `make_cluster`: in-process transport with partitions, offline nodes, blocked links and injected messages (the fault-injection harness) |
| `soak.py`, `rpc.py`, `__main__.py` | soak runner (`harvest-node soak`), HTTP JSON API, CLI (now including `soak`; `start` runs P2P when `p2p_listen` is set) |

**Honest limits at M3:** no L1 Chain Follower or bridge release path (M4); the P2P layer is not
DoS-hardened and has no TLS/encryption or peer scoring; the confirmed soak is a short in-process run (15 s:
75/75 blocks, 75/75 transfers, zero safety violations) — the **24 h exit-gate soak has not been run**;
the three-machine setup has not been tried.

**Validator bodies are executed, not just type-checked (2026-12-25, M0 of `NETWORK-PLAN.md`).** Every
validator shell now delegates to a function in its `lib/harvest/` module —
`bridge.lock_spend_is_valid`, `bridge.config_spend_is_valid`, `governance.governance_spend_is_valid`,
`treasury.treasury_spend_is_valid`, `config.config_spend_is_valid` — and each is called by tests against a
constructed `Transaction` fixture (datum decode, own-input resolution, NFT lookup, signatory checks,
validity bounds, config reference-input read). The shells themselves are one call each. The governance
body test also records the open gap explicitly (`gov_body_executes_without_any_treasury_input_known_gap`).

**The attester set is data, not parameters (2026-12-25).** `validators/lock.ak` parameters are now
`bridge_config_hash, config_policy, config_name, policy_id` and the set/threshold come from a
`BridgeConfigDatum` reference input at the bridge-config script address carrying the config NFT.
`bridge.config_is_sane` refuses empty sets, duplicate keys, `threshold <= 0` and `threshold > |set|`.
The config NFT's one-shot mint policy is still unwritten — recorded limit, same as the DAO config NFT.

**The governance validator's limits are written into its header, not glossed:** it does **not** accept
creation transactions (the state-NFT mint policy is phase 4/3 and unwritten), it **trusts the snapshot map**
the proposer supplies (shape is checked, truth is not — an epoch snapshot oracle or Node Handler attestation
is the missing piece), and votes are limited to **one per block, per proposal** because each vote spends and
recreates the proposal UTxO. `creation_is_valid` exists and is tested so the mint policy can reuse it.

**Two findings from the treasury work (2026-12-07), both recorded in `onchain_design.md`:**

- **The governance continuation is pinned to the script's own address.** The validator finds the continuing
  output by the state NFT **and** `output.address == spent.address` (read from its own input, so no self-hash
  parameter is needed). Without that pin an executor could carry the NFT to an address they control and then
  present a hand-written `ProposalDatum`; the treasury validator, which identifies genuine proposals by that
  NFT, would have accepted it.
- **`Execute` is not bound to a treasury spend.** A `Passed` funding proposal can be marked `Executed`
  without a payment, burning the authorisation. That is still open — closing it needs `Execute` to require a
  treasury input or committee signatures.

**Treasury decisions:** payout asset is **HRV** (matches `treasury_manager.py`), `recipient` is a **payment key
hash** (script recipients excluded), the payment is **exact and unsplit**, and every other output must return
to the treasury address or be the proposal's continuation. See `onchain_design.md` §2.

**Parameter/config validator (2026-12-12):** `ProposalDatum` gained a `parameter_change: Option<ConfigDatum>`
field. A `ParameterChange` proposal must commit the exact config it asks for; every other type must carry
`None`. The config script requires (1) that proposal `Passed` and past its `execution_time_ms`, (2) the
replacement datum equal to the committed value, and (3) the same committee M-of-N rule as the treasury. It
also requires **exactly one** output carrying the config NFT at the spent address — the governance validator
reads `voting_supply` from whichever reference input holds that NFT without checking its address, so a second
config UTxO would let an executor pick the denominator. **Scope is `voting_supply` only**: per-type threshold
overrides were considered and deferred, because the governance validator does not read them and an unread
parameter is a misleading one. **Not covered:** the config NFT's one-shot mint policy is unwritten, so
uniqueness between updates rests on that policy; and `Execute` on the proposal is still not bound to a call of
this script (the reverse direction is covered).

**More compiler traps found on 2026-12-07, all silent exits with no diagnostic (v1.1.23):** record spread
inside a `test` body (fine in a normal function — build test datums through helper functions); a validator
named the same as a module it imports (alias the import: `use harvest/governance as gov`); and a **typed
datum containing a `Dict`** (the governance validator declares `datum: Option<Data>` and casts in the body
instead). `list.concat` was briefly suspected and is fine. If `aiken build` exits 1 silently while
`aiken check` passes, suspect datum/datum-shaped codegen rather than logic.

**What the tests do not cover, stated so it is not mistaken for coverage:** every test exercises a pure
function in `lib/`. **The validator body in `validators/lock.ak` is type-checked but never executed** — the
`expect Some(lock_datum) = datum` guard and the `resolve_input` wiring are unverified, because testing them
needs a full `ScriptContext`. Until there is a test that builds one, the confident part of this code is the
rules and the unproven part is the three lines that feed them.

**Every rule here was fixed by finding it broken first.** Nine defects were found on 2026-09-19 by writing
tests that assert the safe behaviour and watching them fail: two fail-open quorum paths, an approval rule that
passed a proposal with zero support, two ways to produce a *negative* voting weight, a threshold one signer
could satisfy by appearing twice, and a proposal type whose parameters did not match the Python's fallback.
The tests for them are the regression suite; they are not decorative.

**Compiler trap, worth knowing before editing:** `aiken` v1.1.23 **crashes with no diagnostic** — exit 1, no
message — on two things met here. Importing a name from a module that only re-exports it rather than defining
it (`VerificationKeyHash` is defined in `aiken/crypto`, not `cardano/transaction`), and calling
`dict.from_pairs` or `dict.from_ascending_pairs`. Both cost real time to find, because nothing is printed. If
`aiken check` exits 1 silently, suspect the most recently added import or dict constructor, not a logic error.
The fixtures use `dict.singleton` to avoid the second.

**Two more silent-exit traps found 2026-12-25:** (1) a square-bracket typo in a type annotation — writing
`List[Output]` instead of `List<Output>` — exits 1 with no diagnostic; (2) passing `Some(typed_value)` where
an `Option<Data>` parameter is expected (e.g. `Some(lock_datum(...))`) exits 1 silently; tests use a
`fn as_data(value: Data) -> Data { value }` helper to coerce first. Bisect by cutting the file at complete
`test { ... }` / `fn { ... }` boundaries — a cut mid-block is itself a syntax error and misleads.

**Deviation from the scaffold worth knowing:** `aiken new` also wrote
`.github/workflows/continuous-integration.yml` inside the project. GitHub only runs workflows from the
repository root's `.github/workflows/`, so that file is inert — it would need moving to
`.github/workflows/` at the root to do anything.

Deliberate departures from the Python specification in `voting.ak`, both recorded in its header comment:
**no floats** (percentages are integers and approval is compared by cross-multiplication, which is exact),
and **quorum divides by `voting_supply`, never the minted `total_supply`** — the fix for §3.2's item D.

Also checked and worth knowing before planning the Merkle migration: **`aiken-lang/stdlib` v3.1.0 has no
Merkle tree module**, so that path means writing the tree and its proofs by hand.

### 2.6 The websites — two trees

- **Repo root** (`docs/`, `src/`, `static/`, `docusaurus.config.js`, `package.json`, `sidebars.js`) — a
  Docusaurus **source** site (Docusaurus `2.0.0-beta.18`, React 17), built and deployed to `gh-pages`.
  **Rewritten 2026-09-18** to describe the current direction: introduction, the HRV token, governance, the
  NFTs, Node Handlers, and project status.

  Its previous content was the superseded RWA narrative — `1 ADA = 1,000 HRV`, a smart-wallet launch, staking
  ADA in the HARVEST pool, a CSWAP liquidity pool — and the `How-to-Participate/` group holding it has been
  deleted, as has the `markdown-page` template page. Recoverable from git history. The `blog/` directory is
  disabled in the config because its only posts were the Docusaurus template's own.

  The site states two things explicitly, on the user's instruction: that the circulating supply is unconfirmed
  because **two wallets holding HRV were lost after the mint** — with the caveat that how a lost wallet is
  treated on-chain is not finalised, so the supply should not be assumed reduced — and that **HRV has no value,
  with no price, exchange rate or sale offered**. It quotes no HRV figure, because there is none to quote.
- **`website/`** — a **separate git repository** (`Gynode/HARVEST-Docusaurus-Site`) containing a *built*
  Docusaurus site with a different content set: a whitepaper (abstract, introduction, vision-mission,
  tokenomics, core-technology-architecture, use-cases-applications, ecosystem-community, roadmap, team-legal,
  conclusion), plus `HARVEST_Technical_Documentation`, `HARVEST_User_Guide`, and `HARVEST_Deployment_Guide`.
  This is the sidechain-era site. It is ignored by the root repo — see §5.
- **`manus-website-update_node_handler_rewards/`** — another built copy of the site, from a node-handler-rewards
  update, with no source. Ignored.

---

## 3. Contradictions: settled and open

### 3.1 Settled by the user, 2026-09-18

These override every older document.

1. **Platform = Cardano/Plutus.** eUTxO, via the Cardano Sidechain Toolkit.
2. **On-chain language = Aiken.** It compiles to Plutus Core and targets the same ledger as Plutus Tx — it is
   not a separate chain.
3. **HRV supply = 1,000,000,000**, minted on Cardano mainnet as a Cardano Native Token.
4. **One HRV; there is no second supply.** The CNT is locked on mainnet under a Plutus script and the
   sidechain represents the locked amount. Sidechain supply is bounded by what is locked and can never exceed
   the mainnet supply.
5. **HRV value = none yet.** The treasury is unfunded and holds zero fiat and zero on-chain assets; funding
   arrives as fiat converted into an on-chain asset on entry. Value derives from backing; it is not asserted
   for the token.

**The documents have been brought into line with these** (2026-09-18):

| File | What changed |
|------|--------------|
| `harvest_dao_package/corrected_hrv_valuation.md` | Replaced with the settled model; the void arithmetic listed explicitly |
| `harvest_dao_package/treasury_summary.md` | Reduced to the true configuration: unfunded, $0. (Renamed from `updated_qstp_treasury_summary.md` on 2026-09-19) |
| `harvest_dao_package/treasury_funding_roadmap.md` | Strategy kept, all value projections removed, asset marked unconfirmed. **Rewritten and renamed from `qstp_treasury_roadmap.md` on 2026-09-19** — see §3.1 item 5 |
| `harvest_dao_package/dao_deployment_steps.md` | **Rewritten from scratch** — was EVM/web3, now Cardano/Aiken |
| `harvest_dao_package/README.md` | Corrected supply, value, toolchain |
| `harvest_dao_package/CHANGELOG.md` | Records which numbers are void |
| `harvest_blockchain_architecture.md` | §4 bridge model, §6.1 supply, §7 language platform, status banner |
| Both technical documentation files | Supply line corrected; status banners added |
| `blockchain/documentation/*` | Status banners on all three |

Two further EVM artifacts were found and removed while doing this: **"ERC20-compliant token"** in
`harvest_dao/docs/technical_documentation.md`, and **"low gas fees"** in the architecture document's §7.

**The Docusaurus build was broken and is now fixed.** The site at the repo root could not build at all:

- `sidebars.js` exported a hand-written sidebar naming the doc ids `how-to-participate` and `whitepaper`.
  Neither exists in this repo — the whitepaper belongs to `website/`, the *other* site. The working
  autogenerated config was already in the same file, with its `module.exports` commented out.
- `docusaurus.config.js` (navbar) and `src/pages/index.js` (hero button) both pointed at `/docs/intro`; the
  doc's id is `introduction`.
- `onBrokenLinks: 'throw'` made both fatal rather than warnings.

So **`main` has never been buildable**, and the old `path: '.'` workflow could never have published a working
site from it either — it uploaded raw source with no `index.html` at the root. Fixed 2026-09-18; the build now
succeeds and serves. Note the stack is Docusaurus `2.0.0-beta.18` / React 17, and the build prints an upgrade
notice for 3.x — a separate decision, not made here.

**Nothing is implemented.** There is still no Plutus, Aiken or Haskell source in the repository — the contracts
remain Python simulations, which cannot run on Cardano.

### 3.2 Settled 2026-09-19 — the on-chain design

The five questions that blocked the Aiken work are answered. Full reasoning in
`blockchain/harvest_dao_package/onchain_design.md`; `dao_deployment_steps.md` §2 is updated to match.

| | Decision |
|---|---|
| **A. Host ledger** | **Cardano**, not the sidechain. HRV on the sidechain is a representation of locked CNT, so sidechain governance would make the Node Handler set the final authority over the treasury. The sidechain consumes governance decisions through the Chain Follower. |
| **B. Which Python file is the spec** | **`voting_mechanism.py` for vote parameters and weighting** (per-type quorum and approval, quadratic where configured, power read at the snapshot block). **`proposal_manager.py` for the lifecycle only** — the open question below explains why. |
| **1. On-chain / off-chain split** | On-chain: proposal lifecycle, snapshot commitment, vote tally, treasury authorisation, parameters. Off-chain: proposal text, snapshot construction, UI, reporting. |
| **2. Treasury custody** | **Aiken validator *plus* M-of-N treasury-committee signatures** (`tx.extra_signatories`). The validator checks the proposal UTxO is spent in the same transaction, its datum says `Passed`, and recipient and amount match; the timelock is `tx.validity_range` against a deadline in the proposal datum. A native script was rejected: it cannot read a datum or inspect a transaction, so it can never tie a spend to a specific proposal. |
| **3. Voting power** | **A snapshot committed in the proposal datum**, read directly by the validator — nothing to trust at this electorate size. Merkle root is the migration path once the map outgrows the transaction size limit. |
| **Fiat and the treasury** | **One treasury, on-chain, with fiat converted on entry.** A script address custodies ADA and native tokens and nothing else — it cannot hold a bank balance. Recorded with the decision: the backing is whatever the fiat was converted *into* (exposed to that issuer, not to the currency), and the conversion step is off-chain and unverifiable by any script. |
| **Quorum basis** | **A governance-set `voting_supply` parameter** — never the minted 1,000,000,000. `voting_supply` starts at the snapshot total and governance can correct it as lost wallets are confirmed. |
| **Delegation** | **All-or-nothing** — the whole position, as Cardano's own stake delegation. `amount` and `min_delegation_amount` are **not** ported; the Python validated an amount that `get_voting_power()` then ignored. |

**The specification contradicts itself, and this was not previously recorded.** `proposal_manager.py` and
`voting_mechanism.py` are not two halves of one system — each is a complete voting implementation, and they
disagree. `proposal_manager.start_voting()` creates a voting-power snapshot and `cast_vote()` then reads
**live balances** anyway, so under that file a voter can move HRV after the snapshot and still vote the old
weight; quorum and approval are fixed constants there and per-proposal-type in the other file. There is no
single behaviour to port from both. **Resolution:** port vote parameters and weighting from
`voting_mechanism.py` (it honours the snapshot it creates) and the lifecycle from `proposal_manager.py`, then
remove the duplicate vote paths from `proposal_manager.py` so one specification remains.

**A second spec defect:** `governance_token.delegate(delegator, delegate, amount)` validates and records
`amount`, then `get_voting_power()` ignores it — it adds the delegator's *entire current balance* to the
delegate. So delegation is all-or-nothing in effect, the `min_delegation_amount = 1000` check applies to a
number that is never used, and delegated power changes retroactively when the delegator's balance moves.
Settled as all-or-nothing, so `amount` and `min_delegation_amount` are not ported.

**Three further defects found 2026-09-19 while porting, all in `proposal_manager.py`:**

3. **The Node Handler review stage deadlocks.** `submit_node_handler_review` accepts a review only while the
   proposal is `SUBMITTED`, and flips the status to `UNDER_REVIEW` once a majority of Node Handlers have
   reviewed *counting rejections as reviews*. After that flip, further reviews are refused. `start_voting`
   requires a majority of **approvals**. So with three Node Handlers: two rejections set the status to
   `UNDER_REVIEW`, the third handler is locked out, `approve_count` stays at 0, and `start_voting` can never
   succeed. The proposal is stuck permanently, and it looks like a voting problem rather than a lifecycle one.
   The port must decide whether `UNDER_REVIEW` gates further reviews at all — the name suggests it marks the
   stage, not that it closes it.
4. **`treasury_management` has no voting parameters.** It is a valid `ProposalType`, but
   `VotingMechanism.default_parameters` has no entry for it, so the Python's `.get(..., "general")` fallback
   supplies the General values — 3% quorum, 3 days. `voting.ak` reproduces the fallback explicitly, with a
   test; porting it as the funding-request values, which is what a reader would guess, silently changes what
   it takes to move treasury money.
5. **`RankedChoice` is a stub, not a mechanism.** `VotingType` lists it and `_calculate_ranked_choice_result`
   compares `yes_votes > no_votes` — which is simple majority with a different name, and ignores
   `ranked_choices` entirely. The Aiken `VotingType` omits `RankedChoice` for this reason; if it is ever
   wanted it needs designing, not porting.

**Consequence for the roadmap:** quorum and approval thresholds must be expressed against a governance-set
`voting_supply` parameter, **never against the minted 1,000,000,000**. That removes the lost-wallet supply
figure from the critical path: it now affects only the initial value of one parameter, not the validator
logic.

### 3.3 Still open

Do not resolve any of these by assumption.

1. **Remaining HRV supply.** Two wallets were lost after the mint, so the amount actually left has to be read
   off another computer. Related and undocumented: the repo-root site states "lost wallets are treated as
   burned, reducing supply", but nothing in the sidechain docs says how a lost wallet is reflected on-chain.
   **This no longer blocks the validators** — see §3.2 and `onchain_design.md` §D — only the initial value
   of the `voting_supply` parameter, which governance can correct later.
2. **The funding source, and the amount.** Funding is to be **fiat**, and is **being sourced** — no source is
   named, and the target is **2027**. QSTP and Project Catalyst were both removed as sources on 2026-09-19,
   which is what `treasury_funding_roadmap.md` (renamed from `qstp_treasury_roadmap.md`) now records. The
   amount and asset of the request still have to be restated before anything is applied for: earlier drafts
   specified 100,000 ADA / "$100,000 worth of ADA", both void.
3. ~~**Three documents describe the treasury as holding fiat.**~~ **DONE 2026-12-07.** The decision is that
   the treasury holds on-chain assets with fiat converted on entry (§3.2). `corrected_hrv_valuation.md`,
   `treasury_funding_roadmap.md` and `treasury_summary.md` now state that it is a Cardano script address
   holding ADA and native tokens only, that **zero fiat and zero on-chain assets** are held today, that fiat
   is converted off-chain before entry, and that the conversion is the trust hole. See `onchain_design.md`
   §C.
4. **`website/`** — the separate repository (`Gynode/HARVEST-Docusaurus-Site`) holding a *built*
   sidechain-era site with a whitepaper. Adding it to this repo as-is would create a gitlink with no
   `.gitmodules`; absorbing it means deleting `website/.git` and discarding that history. Neither was done —
   it is ignored. Now that the repo-root site has been rewritten, decide whether `website/`'s whitepaper
   content should be folded into it, kept separate, or dropped.
5. ~~`treasury_manager.py`'s demo claims a funded treasury~~ — **FIXED 2026-09-19.** It printed a
   **$52,767,857.14 treasury** with Compound and Yearn strategies. It now reports what is true: **$0.00**, no
   assets, no yield strategies, no committee, and both guards holding — a funding transfer stops at the status
   check, and rebalancing an empty portfolio is refused.

   **The valuation double-count was fixed too.** The four assets had added to $47.5M while the report said
   $52.77M, because `get_total_treasury_value_usd()` summed each yield strategy's value on top of the asset
   totals while `add_yield_strategy()` had already moved that allocation out of `asset.balance` — and
   `asset.value_usd` was never reduced to match. `add_yield_strategy` and `remove_yield_strategy` now move
   `value_usd` with `balance`, so a round trip leaves the total where it started.

   **And the interface was swept the same way** — see §2.3. Both are why this session's earlier count of open
   items was wrong: it listed the demo as outstanding while the same fabricated figures sat in five React
   components.

---

## 4. Running things

```bash
# DAO contracts — each has an __main__ demo block
python blockchain/harvest_dao_package/harvest_dao/contracts/governance_token.py
python blockchain/harvest_dao_package/harvest_dao/contracts/proposal_manager.py
python blockchain/harvest_dao_package/harvest_dao/contracts/voting_mechanism.py
python blockchain/harvest_dao_package/harvest_dao/contracts/treasury_manager.py

# Prototype demos (poa_consensus.py was removed 2026-12-26 — superseded by blockchain/harvest-node)
python blockchain/blockchain_code/smart_contracts/hrv_token.py
python blockchain/blockchain_code/smart_contracts/nft_contract.py
python blockchain/blockchain_code/tools/harvest_cli.py --help

# DAO interface
cd blockchain/harvest_dao_package/harvest-dao-interface
pnpm install && pnpm dev

# Aiken — installed 2026-09-19 as v1.1.23 at C:\Users\gydan\.aiken\bin (user PATH)
aiken --version
aiken new harvest_dao && cd harvest_dao   # nothing has been created yet
aiken build      # compiles; emits plutus.json (CIP-57 blueprint)
aiken check      # runs the test blocks
```

Python standard library only — no `requirements.txt`, no virtualenv, no pinned versions anywhere in the
repository.

---

## 5. Repository rules

- **Remote:** `https://github.com/Gynode/HARVEST.git`, branch `main`.
- **`main` is a live GitHub Pages site.** Pushing to it runs the deploy workflow. Never push without the
  user's explicit go-ahead.
- **Deployment: the site is live and correct as of 2026-09-19.** `.github/workflows/static.yml` builds the site
  and force-pushes `build/` to the **`gh-pages`** branch (currently `7e97f12`, built from `8968651`). It does
  **not** use `actions/deploy-pages`, because the repository's Pages settings do not offer "GitHub Actions" as
  a source — the source is "Deploy from a branch", and **the user has now repointed it to `gh-pages` / `(root)`**.
  Verified against the live site: `https://gynode.github.io/HARVEST/` serves the Docusaurus build
  (`/assets/css/styles.64bc7f80.css`, `/assets/js/main.46f4128f.js`), with `/docs/introduction/`,
  `/docs/hrv-token/` and `/docs/status/` all returning 200 and rendering their headings.
- **Only `build/` is published.** A consequence worth knowing, because it changed on 2026-09-19: while Pages
  served `main` / `(root)`, Jekyll rendered the repository's markdown, so `AGENTS.md` and `CLAUDE.md` were
  publicly readable at `/HARVEST/AGENTS.html` and `/HARVEST/CLAUDE.html`. They no longer are, and neither is
  anything else outside `build/` — `blockchain/`, the project docs and the internal notes are all off the web.
- **Ignored on purpose** (see `.gitignore`): `website/`, `manus-website-update_node_handler_rewards/`,
  `*.zip`, and the usual Python/Node artifacts. The two site trees are ignored because they are builds, not
  source, and `website/` is a separate repository.
- **Scope:** HARVEST only. Never merge with other repositories or folders.
- When a document contradicts the code, the code wins — and record the contradiction in this file rather
  than quietly choosing.

---

## 6. Where the work actually is

The gap between the documents and reality is the whole story of this repo: the architecture, roadmap, and
user guides describe a finished sidechain; what exists is a PoA leader-selection demo, four simulation-grade
DAO contracts, a disconnected UI mockup, and zero tests.

**Everything in `blockchain/` is deliberately a stub, and the plan (stated 2026-09-18) is to fill it with
actual code.** One consequence is structural, not cosmetic: the stubs are **Python**, but the settled platform
is **Cardano/Plutus**, so they cannot be completed by filling in function bodies. The Python DAO contracts are
best treated as the *behavioural specification* — governance, delegation, voting power, quadratic voting,
proposal lifecycle, treasury approvals — to be reimplemented in Plutus (Haskell) or Aiken. Nothing written in
Python will execute on Cardano.

The documents are now in line with the settled decisions (§3.1, §3.2). **The on-chain design is settled, so
Aiken can be written** — that was the gate. The starting points are:

1. **Write the validators in Aiken.** Aiken was installed on 2026-09-19 (v1.1.23, via `aikup`), so this is
   unblocked. `cardano-node` 11.2.4 and `cardano-cli` 11.9.0.0 were installed 2026-12-25 (see
   `blockchain/documentation/dev_environment.md`); `pnpm` is still missing and is needed only for the DAO
   interface. The network build-out plan is `NETWORK-PLAN.md` (decisions D1–D7 approved
   2026-12-25; **M0, M1 and M2 done; M3 implemented** with its 24 h soak exit gate still to
   run): `blockchain/network_spec.md` is the protocol contract; `blockchain/harvest-node/`
   is the Python 3.13 node — ledger, SQLite storage/replay, encrypted Ed25519 keys,
   slot-timed block production, PoA consensus (endorsements, finality certificate,
   equivocation evidence), TCP P2P with signed Hello, in-process fault harness, soak runner,
   HTTP API and CLI, **188 tests green** (run from that directory; `cryptography` installed
   in the venv). **No L1 follower or bridge release (M4) yet**; `poa_consensus.py` was
   removed (superseded, §2.1). M3 soak, M4 and M5 remain.
2. **Port the behaviour from the Python specification** rather than
   translating the Python. Per §3.2, port vote parameters from `voting_mechanism.py` and the lifecycle from
   `proposal_manager.py`, and do not reproduce `get_voting_power()`'s delegation bug.
3. **Build in this order**: the **bridge locking validator** first — the sidechain's HRV is a representation
   of locked CNT, so nothing touching HRV works without it and its design is already settled — then the
   governance validator, the treasury validator, and the parameter/config validator. Then node software,
   P2P, storage, and the Chain Follower.
4. **Find the remaining HRV supply** (§3.3, item 1 — no longer blocking, but the `voting_supply` parameter
   wants a real number). The fabricated-figure jobs are done: `treasury_manager.py`'s demo and the React
   interface both report the true, empty configuration now.
