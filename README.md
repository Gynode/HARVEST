# HARVEST

A permissioned **Proof-of-Authority (PoA) sidechain for the Cardano ecosystem**, and the **HARVEST DAO**
that governs its treasury. Built on Cardano/Plutus; on-chain code in **Aiken**.

- **HRV coin** — a Cardano native token, **1,000,000,000 minted on mainnet**. It is the only HRV: the sidechain
  represents the locked token rather than minting its own. Used for transaction fees, governance and rewards.
- **3,124 NFTs** — designed for the collection; **#0000** is reserved as the project's Discord icon. **None
  has been minted yet**, and the sidechain network is not yet deployed (the node software
exists; the beta is a work in progress on testnets).
- **Node Handlers (Masters)** — authorised validators producing blocks in round-robin order on minimal
  hardware (dual-core CPU, 8 GB RAM, 250 GB SSD, 10 Mbps).
- **HARVEST DAO** — proposals with Node Handler review, quadratic voting, and a multi-signature treasury. The
  treasury is **unfunded** and is to be funded with actual fiat, so HRV has no value yet.

## Status

**Build-out in progress.** The architecture, roadmap and user guides in `blockchain/` describe a finished
sidechain; what exists is listed below (last updated 2026-12-26).

| Component | State |
|-----------|-------|
| On-chain validators (`blockchain/harvest-onchain/`, Aiken) | Lock, bridge-config, governance, treasury and parameter/config validators; **167 tests passing**; validator bodies executed by tests. The two NFT mint policies (proposal creation, config creation) are not written |
| Sidechain node (`blockchain/harvest-node/`, Python 3.13) | Ledger, SQLite storage/replay, encrypted Ed25519 keys, slot-timed block production, PoA consensus (2-of-3 endorsement finality, equivocation evidence), TCP P2P with signed handshake, fault-injection harness, CLI + HTTP API; **188 tests passing**. The 24 h soak exit gate has not been run; do not offer it as a beta network yet |
| Cardano bridge | Lock/config on-chain code exists (custodial, no refund); the Chain Follower, bridge credit/burn and release tool are **not built yet** (M4) |
| HRV / NFT contracts (prototypes) | In-memory Python demonstration classes |
| DAO contracts | Specification-grade Python (governance, proposals, quadratic voting, treasury), not deployable — the on-chain equivalents live in Aiken |
| DAO web interface | UI mockup — React 19 + Vite + shadcn/ui, rendering hardcoded data |
| Tests | 167 Aiken (`aiken check`) + 188 Python (`unittest` in `blockchain/harvest-node`) |

Read **[AGENTS.md](AGENTS.md)** for the full, honest inventory — including the contradictions between the
documents that still need resolving. Contributors using Claude Code should also read
**[CLAUDE.md](CLAUDE.md)**.

## Layout

```
blockchain/
  harvest-onchain/          Aiken on-chain validators and rules
  harvest-node/             Python sidechain node (M2-M3 of NETWORK-PLAN.md)
  blockchain_code/          Python prototypes (contracts, tools; the consensus stub was removed)
  harvest_dao_package/      DAO contracts, React interface, deployment steps, treasury docs
  development_plan/         Architecture, roadmap, Cardano sidechain research
  documentation/            Technical documentation, Node Handler guide, user guide
docs/ src/ static/ blog/    Repo-root Docusaurus site (superseded narrative — see AGENTS.md §1)
website/                    Separate repository: the built sidechain-era site
```

## Running the code

```bash
# On-chain rules (Aiken v1.1.23) and node tests (Python 3.13 venv at C:\HARVEST\.venv)
cd blockchain/harvest-onchain && aiken check
cd blockchain/harvest-node && C:\HARVEST\.venv\Scripts\python.exe -m unittest discover -s tests -t .

# Short in-process three-node soak
cd blockchain/harvest-node && C:\HARVEST\.venv\Scripts\python.exe -m harvest_node soak --seconds 15

# DAO contract demos (Python prototypes)
python blockchain/harvest_dao_package/harvest_dao/contracts/governance_token.py

# DAO web interface
cd blockchain/harvest_dao_package/harvest-dao-interface && pnpm install && pnpm dev
```

Node usage (single-node devnet, three-node config, CLI commands) is in
`blockchain/harvest-node/README.md`; the protocol contract is `blockchain/network_spec.md`.
