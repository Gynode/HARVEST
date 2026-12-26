# CLAUDE.md — HARVEST

IMPORTANT: Read [AGENTS.md](AGENTS.md) before beginning any work in this repository. AGENTS.md carries the
detailed component-by-component state; this file is the short orientation.

**Scope constraint:** This repo (`HARVEST`) is self-contained — commits go ONLY to
`https://github.com/Gynode/HARVEST.git`. Never merge with other repositories or folders. The working
directory is `C:\HARVEST`.

**Memory system:** This project has a persistent memory at
`C:\Users\gydan\.claude\projects\C--HARVEST\memory\`. Use it to preserve session-to-session context
(project state, decisions, feedback). Write memory files as markdown with frontmatter (`name`,
`description`, `metadata.type`) and update `MEMORY.md` in that directory with a one-line pointer for each
new file.

## Project Overview

**HARVEST** — a permissioned **Proof-of-Authority (PoA) sidechain for the Cardano ecosystem**, plus the
**HARVEST DAO** that governs its treasury.

| Asset | Detail |
|-------|--------|
| **HRV coin** | **Minted on Cardano mainnet as a Cardano Native Token (CNT): 1,000,000,000.** This is the *only* HRV — the sidechain represents the locked CNT and does not mint its own. Two wallets have since been lost — remaining supply unconfirmed. |
| **NFTs** | 3,124 designed NFTs for the collection, plus **#0000**, reserved as the project's Discord icon. **Not yet minted**; the artwork is not currently located. |
| **Node Handlers (Masters)** | Authorised validators. Round-robin block production, minimal hardware (dual-core, 8 GB RAM, 250 GB SSD, 10 Mbps). |
| **HARVEST DAO** | Governance over treasury, proposals, quadratic voting. The treasury is **unfunded and holds nothing** — funding arrives as fiat converted into an on-chain asset on entry, so HRV has no value yet. Funding is **being sourced**, no source is named, and **2027** is the target. QSTP and Project Catalyst were both removed as sources on 2026-09-19. |
| **Platform** | **Cardano / Plutus**, eUTxO, via the Cardano Sidechain Toolkit. On-chain code in **Aiken**. |

**Current direction (decided 2026-09-18):** the sidechain + DAO work in `blockchain/` is the real HARVEST,
built on Cardano/Plutus. The RWA *positioning* in the repo root and `docs/` (CSWAP liquidity pool,
anti-whale smart-wallet launch, annual revaluation) is superseded and kept only as history — though its
central claim holds: HRV genuinely is a Cardano native token.

## State of the code — read this before trusting any document

**Most of `blockchain/` is a deliberate stub, and the plan is to fill it with actual code.** Because the
platform is Cardano/Plutus, that is not a matter of filling in function bodies: the stubs are Python, and
nothing in Python runs on Cardano. Treat the Python DAO contracts as the behavioural specification to
reimplement in **Aiken**. The exceptions that are real code: `blockchain/harvest-onchain/` (Aiken, on-chain)
and `blockchain/harvest-node/` (the Python sidechain node, M2–M3 of `NETWORK-PLAN.md`, 188 tests).

The design documents in `blockchain/development_plan/` and `blockchain/documentation/` are **aspirational**,
written in the present tense as though the system exists. `blockchain/development_plan/todo.md` ticks off
Phases 1–6 as complete. **None of that reflects working software.** What actually exists:

- `blockchain/blockchain_code/` — illustrative Python prototypes. No networking, no persistence, no real
  cryptography. `harvest_cli.py` prints `"(placeholder)"` for every command. `poa_consensus.py` (the
  `"signed_by_leader"` stub) was **removed 2026-12-26**, superseded by the `harvest-node` consensus; it is in
  git history. Treat the rest as sketches of intent, not as a codebase to extend.
- `blockchain/harvest_dao_package/harvest_dao/contracts/` — the most substantive Python in the repo
  (`governance_token.py`, `proposal_manager.py`, `voting_mechanism.py`, `treasury_manager.py`). Well-typed,
  dataclass-based simulation logic that runs against a mock `blockchain_state`. Not Cardano, not Plutus, not
  deployable.
- `harvest-dao-interface/` — React 19 + Vite 6 + Tailwind 4 + shadcn/ui. Renders **hardcoded** data; there
  is not a single `fetch`/`axios`/API call in `src/`. A UI mockup.
- `blockchain/harvest-onchain/` — **the exception: real Aiken code that can execute on Cardano.** Four
  validator scripts (bridge lock, bridge config, governance, treasury, parameter/config) built on rule
  modules with **167 passing tests** (`aiken check`). See `AGENTS.md` §2.5. Its creation paths (the
  state-NFT and config-NFT mint policies) are still unwritten.
- `blockchain/harvest-node/` — **real sidechain node code (Python 3.13, 188 tests):** account ledger,
  SQLite block log/replay, encrypted Ed25519 keys, slot-timed block production, PoA consensus (endorsement,
  finality certificate, epoch-pinned validator set, equivocation evidence, conflict halt), TCP P2P with
  signed Hello and catch-up, in-process fault harness, soak runner, HTTP API + CLI. **Not yet:** the Cardano
  bridge's Chain Follower / attestation / release side (M4), a finished 24 h soak or a three-machine
  deployment.
- **Missing entirely:** the Cardano bridge's Chain Follower and release path, the DAO state-NFT/config-NFT
  mint policies, and end-to-end validator tests on a devnet (`harvest_dao/tests/` and `harvest_dao/tools/`
  Python directories are empty).

## Layout

| Path | What it is |
|------|-----------|
| `blockchain/harvest-onchain/` | **The Aiken project — the only on-chain code that will ever run on Cardano.** Created 2026-09-19. `lib/harvest/` holds `types.ak`, `voting.ak`, `bridge.ak`, `governance.ak`, `treasury.ak` and `config.ak` (**167 tests**, validator bodies executed by tests since 2026-12-25); `validators/` holds `lock.ak`, `bridge_config.ak`, `governance.ak`, `treasury.ak` and `config.ak`. The two NFT mint policies (proposal creation, config creation) are not written. `build/` is gitignored. The bridge attester set/threshold now live in a rotatable `BridgeConfigDatum` read by `lock.ak` via a reference input. |
| `NETWORK-PLAN.md` | **Plan to make the sidechain runnable** (2026-12-25): five bad points from the stress-test report, decisions D1–D7 approved (Python node, account model, 2-of-3 attesters on testnet, Preview then Pre-Production, own cardano-node follower, no refund, DAO mint policies out of scope), milestones M0–M5. **M0, M1 and M2 are done; M3 (consensus + P2P + fault harness) is implemented with its 24 h soak exit gate not yet run.** `blockchain/network_spec.md` is the protocol contract; `blockchain/harvest-node/` is the Python node with **188 passing tests**: ledger, SQLite storage/replay, encrypted Ed25519 keys, slot-timed block production, PoA consensus with 2-of-3 finality, signed-Hello TCP P2P, fault-injection harness, soak runner, HTTP API + CLI. **No L1 follower or bridge release yet (M4).** `blockchain/documentation/dev_environment.md` records the installed toolchain (cardano-node 11.2.4, cardano-cli 11.9.0.0). |
| `blockchain/blockchain_code/` | Python prototypes: `smart_contracts/`, `tools/` (`core_components/poa_consensus.py` removed 2026-12-26) |
| `blockchain/harvest_dao_package/` | The DAO package — contracts, React interface, deployment steps, treasury docs |
| `blockchain/development_plan/` | Architecture, roadmap, Cardano sidechain research, `todo.md` |
| `blockchain/documentation/` | Technical documentation, Node Handler guide, user guide |
| `docs/`, `src/`, `static/`, `blog/` | The repo-root Docusaurus site — **superseded narrative** (see above) |
| `website/` | A **separate git repo** (`Gynode/HARVEST-Docusaurus-Site`), built sidechain-era site. Ignored by this repo; see "Open decisions". |
| `manus-website-update_node_handler_rewards/` | Another build of the same site. Ignored. |
| `blockchain.zip` | Archive of blockchain material. Ignored. |

## Commands

```bash
# Run a DAO contract demo (each contract has an __main__ block that exercises it)
python blockchain/harvest_dao_package/harvest_dao/contracts/governance_token.py
python blockchain/harvest_dao_package/harvest_dao/contracts/treasury_manager.py

# Run a prototype demo (poa_consensus.py was removed 2026-12-26 — see harvest-node)
python blockchain/blockchain_code/tools/harvest_cli.py --help

# Sidechain node tests + short in-process soak (venv)
cd blockchain/harvest-node && C:\HARVEST\.venv\Scripts\python.exe -m unittest discover -s tests -t .

# DAO web interface (pnpm is the package manager — see packageManager field)
cd blockchain/harvest_dao_package/harvest-dao-interface && pnpm install && pnpm dev

# Repo-root Docusaurus site (Docusaurus 2.0.0-beta.18 / React 17 — old)
npm install && npm start
```

There is no build, lint, or test command for the project itself, because there is no build system, no
linter config, and no tests.

## Decisions taken (2026-09-18)

Settled by the user. These override whatever the older documents say.

1. **Platform — Cardano/Plutus.** `dao_deployment_steps.md` was an EVM/web3 procedure and contradicted this;
   it has been rewritten for Cardano.
2. **On-chain language — Aiken.** Compiles to Plutus Core, same ledger as Plutus Tx.
3. **HRV supply — 1,000,000,000, minted on Cardano mainnet as a Cardano Native Token.** The
   **50,000,000** figure in the DAO package and treasury docs is stale.
4. **One HRV, no second supply.** The CNT is locked on mainnet under a Plutus script and the sidechain
   represents the locked amount; it does not mint its own HRV. Sidechain supply is bounded by what is locked.
5. **HRV value — none yet.** The treasury is unfunded and holds nothing; fiat is raised off-chain and
   converted into an on-chain asset on entry, so the treasury never holds fiat. The backing-derived shape is
   right, but the backing is that converted asset — not the fiat, and not necessarily ADA — the **$0.01 /
   $0.002 / $500,000** figures were wrong and have been removed.

**The stale documents have been rewritten** (2026-09-18): the six files in `harvest_dao_package/`, plus §4,
§6.1 and §7 of `harvest_blockchain_architecture.md` and the supply lines in the two technical documentation
files. Status banners were added to the three documents in `blockchain/documentation/`. `CHANGELOG.md` records
what was void.

**The site content was rewritten (2026-09-18)** from the superseded RWA narrative to the current direction:
introduction, HRV token, governance, NFTs, Node Handlers, project status. The `How-to-Participate/` group
(`1 ADA = 1,000 HRV`, smart-wallet launch, staking ADA, CSWAP liquidity pool) and the `markdown-page` template
page were deleted; `blog` is disabled because its only posts were the Docusaurus template's. On the user's
instruction the site now states explicitly that two wallets holding HRV were lost after the mint (so the
circulating supply is unconfirmed, and it should not be assumed reduced on-chain) and that HRV has no value,
with no price or sale offered.

**Deployment is via a `gh-pages` branch, not `actions/deploy-pages`, and the site is now live.** The workflow
builds the site and force-pushes `build/` to `gh-pages` (`7e97f12`, built from `8968651`), and on 2026-09-19
the user repointed **Settings → Pages → Source: "Deploy from a branch" → Branch: `gh-pages` / `(root)`**.
Verified against the live site: `https://gynode.github.io/HARVEST/` serves the Docusaurus build
(`/assets/css/styles.64bc7f80.css`, `/assets/js/main.46f4128f.js`), and `/docs/introduction/`,
`/docs/hrv-token/` and `/docs/status/` all return 200 and render their headings. This branch arrangement was
chosen because GitHub's Pages settings did not offer "GitHub Actions" as a source in this repository.

**Only `build/` is published, which is a change of exposure.** While Pages served `main` / `(root)`, Jekyll
rendered the repository's markdown, so `AGENTS.md` and `CLAUDE.md` were publicly readable at
`/HARVEST/AGENTS.html` and `/HARVEST/CLAUDE.html`. They are not any more, and neither is anything else outside
`build/` — `blockchain/`, the project docs and the internal notes are all off the web.

**The Docusaurus build was also broken and is now fixed.** `sidebars.js` named two doc ids that do not exist
in this repo (the whitepaper belongs to the *other* site) while the working autogenerated config sat in the
same file with its `module.exports` commented out; the navbar and homepage linked to `/docs/intro` when the
doc's id is `introduction`. With `onBrokenLinks: 'throw'` those were fatal, so **`main` has never been
buildable** — which also means the old `path: '.'` workflow could never have published a working site.

## Decisions taken (2026-09-19) — the on-chain design

Settled by the user. These were the questions `dao_deployment_steps.md` §2 listed as blocking all Aiken work.
Full reasoning in `blockchain/harvest_dao_package/onchain_design.md`; `AGENTS.md` §3.2 has the summary.

1. **Host ledger — Cardano.** Validators and DAO state live on Cardano, not the sidechain. HRV on the
   sidechain is a representation of locked CNT, so sidechain governance would make the Node Handler set the
   final authority over the treasury. The sidechain consumes governance decisions through the Chain Follower.
2. **Treasury custody — Aiken validator plus M-of-N committee signatures.** The validator enforces the
   proposal check (the proposal UTxO is spent in the same transaction, its datum says `Passed`, recipient and
   amount match) and also requires committee signatures via `tx.extra_signatories`. Timelock via
   `tx.validity_range`. A native script was rejected — it cannot read a datum or inspect a transaction, so it
   can never tie a spend to a specific proposal.
3. **Voting power — a snapshot committed in the proposal datum**, read directly by the validator. Frozen at
   proposal creation, so transfers cannot alter a vote; nothing to trust at this electorate size. Merkle root
   is the migration path once the map outgrows the transaction size limit.
4. **On/off-chain split.** On-chain: proposal lifecycle, snapshot commitment, vote tally, treasury
   authorisation, parameters. Off-chain: proposal text, snapshot construction, UI, reporting.
5. **The Python spec contradicts itself, and this had not been noticed.** `proposal_manager.py` and
   `voting_mechanism.py` each implement a complete voting system and disagree — notably,
   `proposal_manager.start_voting()` creates a voting-power snapshot and `cast_vote()` then reads **live
   balances** anyway, so a voter can move HRV after the snapshot and still vote the old weight. **Settled:**
   port vote parameters and weighting from `voting_mechanism.py`, the lifecycle from `proposal_manager.py`,
   and remove the duplicate vote paths.
6. **`get_voting_power()` ignores the delegation amount.** `delegate(…, amount)` validates and records
   `amount`; `get_voting_power()` then adds the delegator's *entire current balance* to the delegate. So
   `min_delegation_amount = 1000` checks a number that is never used, and delegated power shifts
   retroactively. Partial-versus-all-or-nothing is **still open** — see below.

**Consequence:** quorum and approval must be expressed against a governance-set `voting_supply` parameter,
**never against the minted 1,000,000,000**. That takes the lost-wallet figure off the critical path — it now
affects only one parameter's initial value, not the validator logic. Aiken can be written.

## Still open

The on-chain design is settled and Aiken is installed, so **nothing here blocks writing validators.**

1. **Remaining HRV supply** — two wallets were lost after the mint, so the amount actually left has to be
   read off another computer. Related and undecided: the repo-root site states "lost wallets are treated as
   burned, reducing supply", but nothing says how a lost wallet is reflected on-chain. It no longer blocks the
   validators, only the initial value of the `voting_supply` parameter.
2. **The funding source** — funding is to be fiat, and is **being sourced** with no source named and 2027 as
   the target. QSTP and Project Catalyst were both removed as sources on 2026-09-19, so
   `treasury_funding_roadmap.md` now names none. The amount and asset of the request still have to be
   restated before anything is applied for.
3. ~~**Three documents describe the treasury as holding fiat.**~~ **DONE 2026-12-07.** The decision is that
   it holds on-chain assets with fiat converted on entry (above). `corrected_hrv_valuation.md`,
   `treasury_funding_roadmap.md` and `treasury_summary.md` now state that the treasury is a Cardano script
   address holding ADA and native tokens only, that **zero fiat and zero on-chain assets** are held today,
   that fiat is converted off-chain before entry, and that the conversion is the trust hole. See
   `onchain_design.md` §C.
4. **`website/`** — the separate repo (`Gynode/HARVEST-Docusaurus-Site`) holding a *built* sidechain-era site
   with a whitepaper. Adding it as-is would create a gitlink with no `.gitmodules`; absorbing it would discard
   its history. It is ignored. Now that the repo-root site has been rewritten to the current direction, decide
   whether that whitepaper should be folded in, kept separate, or dropped.
5. ~~Fabricated treasury figures in `treasury_manager.py` and the DAO interface~~ — **DONE 2026-09-19.** The
   demo and all five React components now report the true, empty configuration, and the valuation
   double-count in `get_total_treasury_value_usd()` is fixed. `AGENTS.md` §3.3 item 5.
6. ~~**Still missing: `cardano-cli` and `pnpm`.**~~ **cardano-node 11.2.4 and cardano-cli 11.9.0.0 installed
   2026-12-25** (checksum-verified Windows builds, shims on user PATH — see
   `blockchain/documentation/dev_environment.md`). `pnpm` is still missing; needed only for the interface.
   The network build-out follows `NETWORK-PLAN.md` (M0 done; M1 next).
7. **The push to `main`.** As of 2026-12-12 everything committed is pushed (`main` == `origin/main`). `main`
   runs the deploy workflow, so a push publishes — it still needs the user's go-ahead. The Pages setting that
   used to be outstanding is **done** (see above).

## Conventions

- Commits end with the `Co-Authored-By:` line given in the session's attribution instructions.
- Nothing is pushed to `main` without the user's say-so: `main` is a live GitHub Pages site.
- When a document contradicts the code, the code wins — and record the contradiction here rather than
  silently picking a side.
