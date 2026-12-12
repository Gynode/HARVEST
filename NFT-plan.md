# NFT minting policies — implementation plan

**Version:** 1.0 · **Date:** 2026-12-12 · **Status:** Proposed — **no code written**
**Basis:** `blockchain/harvest_dao_package/onchain_design.md` §1 and §D, `AGENTS.md` §2.5 and §3.2, and the
settled parameter/config decisions of 2026-12-12 (commit `e5fd927`).

---

## 0. Scope — which NFTs this is about

"HRV" is overloaded in this repository, and so is "NFT". This plan covers exactly **two on-chain governance
tokens**, the two pieces still missing before every validator has a creation path:

| Token | What it identifies | Why it is needed |
|---|---|---|
| **Proposal state NFT** | one proposal UTxO at the governance script address | Without it, anyone can send a hand-written `ProposalDatum` claiming `Passed` to the governance address, and the treasury — which identifies genuine proposals by this NFT — would accept it |
| **Config NFT** | the single `ConfigDatum` UTxO | The governance validator reads `voting_supply` from a reference input carrying this NFT; without a one-shot mint, an attacker can create a second "config" UTxO and choose their own quorum denominator |

**Deferred by the user, 2026-12-12.** The 3,124-piece membership collection is **a whole project of its own**,
and work on it starts **only once the blockchain is running**. This plan covers the two governance state
tokens and nothing else; the membership collection is named below solely so the boundary is unambiguous.
Nothing in the two mint policies depends on it, and nothing here should grow into it.

**Explicitly out of scope:**

- **The 3,124 membership / Node Handler NFTs** (plus **#0000**, reserved as the founder's Discord icon).
  **None has been minted yet.** They are part of the project's token model but no validator
  in `blockchain/harvest-onchain/` reads them, and no on-chain mint policy or metadata exists for them here.
  Bringing them on-chain is a separate plan; quietly folding them into this one would invent a design.
- **The sidechain.** HRV on the sidechain is a representation of locked CNT and is not governed by these
  policies.
- **Deployment.** `cardano-cli` and `pnpm` are still not installed; this plan ends at green tests and a
  blueprint, not at a testnet transaction.

---

## 1. What is already in place (verified 2026-12-12)

| Fact | Where |
|---|---|
| `governance.creation_is_valid(proposal)` — shape of a well-formed proposal at birth, including the 2026-12-12 rules: a `ParameterChange` must commit `parameter_change: Some(ConfigDatum)` with `voting_supply > 0`; every other type must commit `None` | `lib/harvest/governance.ak` |
| Every lifecycle transition preserves `parameter_change`, so an executor cannot swap the values a `ParameterChange` was voted on | `governance.preserves_core` |
| The governance spend validator pins the proposal continuation to **its own input's address** and identifies it by the state NFT | `validators/governance.ak` |
| The treasury validator identifies a genuine proposal by the state NFT, resolves the named UTxO against `tx.inputs`, and enforces exact payment, timelock and committee M-of-N | `validators/treasury.ak`, `lib/harvest/treasury.ak` |
| The config validator requires exactly one config-NFT continuation at the spent address | `validators/config.ak` |
| `ConfigDatum` carries `voting_supply` only; updates need a Passed `ParameterChange` proposal + committee signatures | `lib/harvest/config.ak` |
| **115 Aiken tests pass**; four spend validators in `plutus.json` | `aiken check`, `aiken build` |

What does **not** exist: any mint policy, any registry, any creation transaction, any deployment. Proposals
enter the chain by minting the state NFT — `dao_deployment_steps.md` calls that phase 3 — and that policy has
never been written. `governance.creation_is_valid` exists precisely so it can be reused.

---

## 2. The two problems a mint policy cannot solve by itself

### 2.1 A mint policy cannot see what was minted before

Nothing on Cardano lets a script ask "has this asset name been minted before?" — a validator sees one
transaction. So **uniqueness of proposal state NFTs cannot be enforced by the mint policy alone**. Three
options were considered:

| Option | Effect | Verdict |
|---|---|---|
| **A. Threaded registry counter** — a single registry UTxO holds `next_id`; every creation spends it and returns it with `next_id + 1`, and the proposal id must equal the old value | Uniqueness is enforced by the registry being a single UTxO: two creations in the same block conflict and one fails. Ids are sequential and auditable | **Recommended** |
| **B. One-shot policy parameterised per creation** — each proposal gets its own policy id, minted against a fresh genesis UTxO | Guarantees one mint per policy, but the policy id changes per proposal, while `governance` and `treasury` each take **one** `state_nft_policy` parameter. Supporting it means abandoning the state NFT as the identifier | Rejected |
| **C. Proposer-chosen name, name = hash of proposal content** | No registry, but nothing prevents the same name being minted twice, and nothing prevents two proposals sharing an id | Rejected |

**Consequence of A:** proposal creation is serialised — **one creation per block** — the same eUTxO
concurrency property voting already has. Acceptable at this electorate size; recorded rather than discovered
at deployment.

### 2.2 The state NFT needs a name, and the existing validators take it as a parameter

`governance.governance` and `treasury.treasury` are both parameterised by `state_nft_name`. Two ways to keep
that working:

| Option | Effect | Verdict |
|---|---|---|
| **A. One constant name** (e.g. `"PROP"`) for every proposal's state NFT; uniqueness lives in the datum `id`, enforced by the registry | No change to any existing validator. Units are fungible across proposals, but the governance validator's transitions preserve `id`, and the treasury resolves the exact UTxO named by its redeemer, so the asset class is only ever a "genuine proposal" marker | **Recommended for v1** |
| **B. Per-proposal unique name derived from `id`** | Stronger per-proposal identity independent of the UTxO, but requires changing the governance and treasury validator signatures and their wiring, and re-testing both | Deferred — a hardening, not a prerequisite |

**A recorded limit, not a defect:** with a constant name, a transaction that spends two proposal UTxOs at
once is order-dependent, because each validator's `list.find` can pick the other proposal's continuation and
then fail `preserves_core` on the id mismatch. No intended flow spends two proposals in one transaction; if
one is ever added, this is the reason to move to option B. It is **not** a forgery path: every state-token
unit comes from a proposal input whose transition must preserve that proposal's id and core fields.

---

## 3. Design

### 3.1 Three new scripts, two of them bootstrap-only

| Script | Type | Parameters | Purpose |
|---|---|---|---|
| `validators/one_shot.ak` | mint | `genesis_ref: OutputReference`, `name: AssetName` | Mints **one** token once, in the transaction that spends `genesis_ref`. Deployed twice: once for the registry NFT, once for the config NFT |
| `validators/registry.ak` | spend | `governance_hash: ScriptHash`, `state_policy: PolicyId`, `state_name: AssetName`, `registry_policy: PolicyId`, `registry_name: AssetName` | Threads the `next_id` counter and binds a creation to a well-formed proposal at the governance address |
| `validators/state_nft.ak` | mint | `registry_policy: PolicyId`, `registry_name: AssetName`, `state_name: AssetName` | The proposal state NFT mint: one token per creation, only when the registry is spent and incremented |

Rules live in `lib/harvest/creation.ak` (pure functions, tested) and `lib/harvest/registry.ak` (pure
functions, tested); the validators are thin shells, as everywhere else.

### 3.2 Why the parameterisation is split this way (the cycle)

A naive split creates a hash cycle: the governance script hash depends on its `state_nft_policy` parameter,
while the state mint policy would need the governance hash to check the proposal output's address. **Resolved
by giving the governance-hash parameter to the *registry* validator instead of the mint policy:**

```
one_shot(genesis_ref, name)            ← depends only on a genesis UTxO reference
        ↓ policy id (known at deployment)
registry(governance_hash, state_policy, …)
        ↓ its hash depends on the governance hash
state_nft(registry_policy, registry_name, state_name)
        ↓ policy id depends on the registry NFT policy (not on the registry script hash)
governance(node_handlers, …, state_nft_policy, config_policy, config_name)
        ↓ hash depends on state_nft_policy — no cycle
```

The registry validator checks that the output carrying the newly minted state token is at
`governance_hash`; the mint policy checks that the registry was spent and incremented. Neither needs the
other's hash. This ordering is the load-bearing reason for the split, and deployment must follow it.

### 3.3 State-NFT mint rules (`lib/harvest/creation.ak`)

A mint is valid only when **all** hold:

1. exactly **one** unit of `(state_policy, state_name)` is minted — not zero, not two;
2. **no negative quantities** of the state asset appear in `tx.mint` (a burn is refused; a live proposal can
   never lose its marker);
3. exactly one input carries the **registry NFT** `(registry_policy, registry_name)`, quantity 1;
4. that input's inline datum decodes to `RegistryDatum` with `next_id > 0`;
5. **no input carries the state asset** `(state_policy, state_name)`. This is what makes the next rule
   decidable under a constant name: with existing units absent from the inputs, the one output carrying a
   state unit is necessarily the newly minted one. It forbids combining a creation with a vote or an
   execution in one transaction — no intended flow does that, and the alternative is per-proposal names
   (§2.2 B);
6. exactly **one** output carries one unit of the state token, and its inline datum decodes to
   `ProposalDatum` (declared `Option<Data>` and cast in the body — a typed datum containing the `Dict`
   snapshot fails `aiken build` silently, see §7);
7. `proposal.id == registry.next_id` — ids are assigned by the registry, never by the proposer;
8. `governance.creation_is_valid(proposal)` holds — including the one-off rules for `FundingRequest` and
   `ParameterChange`.

### 3.4 Registry rules (`lib/harvest/registry.ak`)

A spend of the registry UTxO is valid only when **all** hold:

1. the spent input carries **exactly one** registry NFT, and the spent input's datum decodes to
   `RegistryDatum`;
2. exactly **one** continuing output carries the registry NFT, **at the address being spent from** (the same
   address pin the governance validator uses, so the counter cannot be carried to an attacker-controlled
   address);
3. `new.next_id == old.next_id + 1` — exactly one, so ids cannot be skipped;
4. the transaction mints **exactly one** state token `(state_policy, state_name)` — a registry bump without a
   proposal is refused;
5. the output carrying the newly minted state token — identifiable because no input carries the state asset
   (§3.3 rule 5), which the registry also requires — is at `governance_hash`, and its datum passes
   `governance.creation_is_valid` and has `id == old.next_id`;
6. **no other value is created**: the transaction mints no other asset of `state_policy`, and the registry
   continuation preserves the old `next_id`-bearing datum shape (extra fields are refused by the decode).

Rules 1–3 are the registry; 4–5 are the creation binding. Rule 3 and mint rule 6 are the same fact stated on
both sides — deliberate duplication, because either script alone must fail closed.

### 3.5 One-shot rules (`validators/one_shot.ak`)

The pattern is the standard one, and the only subtlety is what it does **not** claim:

1. an input with `output_reference == genesis_ref` is spent (once spent, the reference can never appear in a
   later transaction's inputs — this is the whole uniqueness argument);
2. exactly one unit of `(policy_id, name)` is minted;
3. no negative quantity of it is minted.

It deliberately does **not** check where the token goes. For the **config NFT**, the initial `ConfigDatum`
is installed in the same transaction, and the config validator cannot check a creation (it is a spend
validator); the initial value's sanity (`voting_supply > 0`) is therefore checked by a small rule in the
one-shot shell for the config deployment, or accepted as a deployment-time fact. **Decision required (§6,
item D).**

### 3.6 Deployment sequence (not executed by this plan)

1. Compute the state-NFT policy id from the registry NFT policy id (known from step 3).
2. Compute the governance script hash from its parameters, which include that state policy id — no cycle by
   §3.2.
3. Compute the registry script hash from the governance hash and the state policy id.
4. Mint the registry NFT against genesis UTxO `G1`; the registry UTxO's initial datum is
   `RegistryDatum { next_id: 1 }`.
5. Mint the config NFT against genesis UTxO `G2`; the config UTxO's initial datum is
   `ConfigDatum { voting_supply: <the still-unknown figure> }`.
6. Record all hashes and the two spent genesis references in the deployment notes.

**The only external blocker is step 5's number.** It is the remaining HRV supply after the two lost wallets —
readable only from another machine — and governance can correct it through `validators/config.ak` afterwards.
It blocks deployment, not this code.

---

## 4. What must be decided before coding

| # | Question | Recommendation |
|---|---|---|
| A | **Who may create a proposal?** Permissionless, Node Handlers only, or permissionless with a deposit | Permissionless. Creation cannot bypass review, the proposal UTxO locks min-UTxO ADA (a real cost), and gating creation on the handler set concentrates power the design deliberately spreads. Revisit only if spam appears |
| B | **Registry starting value** | `next_id = 1`, because `creation_is_valid` requires `id > 0` |
| C | **State NFT name: constant or per-proposal** | Constant in v1 (§2.2 option A). Per-proposal names are a later hardening |
| D | **Where is the initial config datum's sanity checked?** | In the one-shot config shell: exactly one output at the config address, `ConfigDatum` decodes, `voting_supply > 0`. Cheap, and it keeps the deployment from installing a zero denominator by accident |
| E | **Does creation require a review threshold before the proposal UTxO exists?** | No — the proposal is created `Submitted` and review is the first transition, as `governance.ak` already defines it |

---

## 5. Tests — fail-closed first

Every rule in §3 gets a refusal test before its happy-path test. The bug class this project keeps finding is
a rule that fails **open** on a degenerate configuration; the 2026-09-19 run found nine, six of them this
one mistake.

### 5.1 `lib/harvest/creation.ak` (state mint rules)

| Test | Expectation |
|---|---|
| one token, registry spent, id matches → mint | pass |
| **zero** tokens minted | fail |
| **two** tokens minted in one transaction | fail |
| negative quantity (burn) of the state asset | fail |
| wrong asset name | fail |
| no registry input | fail |
| registry input without the registry NFT | fail |
| an input already carrying a state token (creation mixed with a vote/execute) | fail |
| registry `next_id` = 0 | fail |
| `proposal.id != registry.next_id` | fail |
| two outputs carrying the state token | fail |
| the single carrying output has no datum | fail |
| `creation_is_valid` fails (e.g. `ParameterChange` without a commitment) | fail |

### 5.2 `lib/harvest/registry.ak`

| Test | Expectation |
|---|---|
| `next_id` 7 → 8 with one state token minted at the governance address | pass |
| `next_id` unchanged | fail |
| `next_id` + 2 (skip) | fail |
| decrement / zero / negative | fail |
| registry continuation at a **different** address | fail |
| two continuations carrying the registry NFT | fail |
| no state token minted (a bare counter bump) | fail |
| two state tokens minted | fail |
| an input already carrying a state token | fail |
| proposal output **not** at the governance address | fail |
| proposal output at the governance address but `creation_is_valid` false | fail |
| `proposal.id` ≠ old `next_id` | fail |
| registry input datum is not a `RegistryDatum` | fail |

### 5.3 `validators/one_shot.ak` (rules in `lib/harvest/one_shot.ak` if pure)

| Test | Expectation |
|---|---|
| genesis ref spent, one token | pass |
| genesis ref absent | fail |
| two tokens | fail |
| zero / negative | fail |
| config variant: output at the config address with `voting_supply = 0` | fail |
| config variant: output missing, or two config outputs | fail |
| config variant: datum not a `ConfigDatum` | fail |

**What the tests do not reach**, stated so it is not mistaken for coverage: the mint and spend validator
*bodies* are type-checked but never executed, because a full `ScriptContext` fixture does not exist yet. The
pure rules are what the tests prove; the lines that feed them — datum decode, registry lookup, mint
inspection, address comparison — are unproven until one validator is tested end to end. That gap exists for
the four current validators too.

---

## 6. Cross-cutting changes this plan does **not** make

- **No change to `governance.ak`, `treasury.ak` or `config.ak`** under the constant-name decision (§2.2 A).
  If option B is chosen later, all three must change together.
- **`Execute` remains unbound to a spend** — a Passed funding proposal can still be marked Executed without a
  payment, and a Passed `ParameterChange` can be marked Executed without a config update. The reverse
  directions are covered. This is the open governance gap in `AGENTS.md` §2.5 and `onchain_design.md`, and it
  needs its own decided fix (require a treasury input, or committee signatures on `Execute`).
- **The snapshot is still unverified** — the proposal datum's voter→power map is supplied by the proposer and
  only shape-checked. Creation does not change that.

---

## 7. Aiken 1.1.23 traps that will cost time

Recorded because each has already cost an hour in this project, and every one of them exits **1 with no
diagnostic**:

1. importing a name from a module that only re-exports it (`VerificationKeyHash` lives in `aiken/crypto`);
2. `dict.from_pairs` / `dict.from_ascending_pairs` — use `dict.singleton`;
3. record spread inside a `test` body — build fixtures through helper functions;
4. a validator named the same as a module it imports — alias the import (`use harvest/registry as reg`);
5. a typed datum containing a `Dict` (the proposal snapshot) — declare `Option<Data>` and cast in the body;
6. `NoDatum` must be imported by name.

New code should also expect: the mint validator's `policy_id` argument is the deployed policy id, so
parameter-consistency tests must not hard-code a hash; and `tx.mint` inspection needs `cardano/assets`
helpers (`quantity_of`, `flatten`).

---

## 8. Execution order and exit gate

| Order | Step | Depends on |
|---|---|---|
| 1 | `RegistryDatum` in `types.ak`; `lib/harvest/registry.ak` rules + tests | — |
| 2 | `lib/harvest/creation.ak` state-mint rules + tests | `governance.creation_is_valid` |
| 3 | `validators/one_shot.ak` + config-creation rules + tests | — |
| 4 | `validators/registry.ak` shell | 1, 2 |
| 5 | `validators/state_nft.ak` shell | 1, 2 |
| 6 | `aiken check` / `aiken build`; blueprint contains both new validators | 3–5 |
| 7 | Update `AGENTS.md` §2.5, `CLAUDE.md`, `dao_deployment_steps.md`, `onchain_design.md` status | 6 |

**Exit gate:**

1. seven validators in `plutus.json` — the four current plus `one_shot`, `registry` and `state_nft`
   (`one_shot` deployed twice is one piece of code with two policy ids);
2. every refusal case in §5 fails closed;
3. the happy path creates a proposal whose id equals the registry counter and whose datum passes
   `creation_is_valid`;
4. the registry cannot advance without a proposal, and a proposal cannot be minted without the registry;
5. the config NFT can be minted exactly once and the config datum's `voting_supply > 0`;
6. no existing test regresses;
7. docs state the limits in §6 rather than implying the creation path closes them.

**Definition of done for this plan:** green tests and a blueprint, with the deployment still waiting on the
unknown `voting_supply` figure and on tooling that is not installed.
