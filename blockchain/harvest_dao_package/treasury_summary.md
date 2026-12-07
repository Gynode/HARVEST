# HARVEST DAO Treasury — Current Configuration

**Settled 2026-09-18.** The figures previously in this file were wrong and have been removed.

## Today

| | |
|---|---|
| Treasury holdings (on-chain) | **none — zero ADA, zero native tokens** |
| Fiat held by the treasury | **zero — a script address cannot hold fiat** |
| Treasury value | **$0** |
| HRV value | **$0 — no backing exists** |
| Funding being sought | **fiat, converted off-chain into an on-chain asset before entry** |
| Source | **being sourced — none named** |
| Target | **2027** |

The treasury is unfunded. Nothing has been contributed, and no funding has been secured.

The treasury is a Cardano script address; it can hold ADA and native tokens only. Fiat is raised off-chain,
converted into an on-chain asset, and only that asset reaches the treasury (`onchain_design.md` §C, decision
C1). Nothing has been converted and nothing has been deposited, so there is **zero fiat and zero on-chain
value** today.

## What was removed, and why

This file previously projected a $500,000–$600,000 treasury from "50,000,000 HRV @ $0.01" plus "$100,000
worth of ADA", growing to $1,300,000+. Three things were wrong with that:

1. **The supply.** HRV supply is **1,000,000,000**, minted on Cardano mainnet as a Cardano Native Token — not
   50,000,000. There is no separate sidechain supply to hold.
2. **The price.** A token with no backing has no price. Assigning one at $0.01 and then counting the holding as
   treasury value is circular — the treasury was valued at a price derived from the treasury's own token.
3. **The asset.** Funding is raised in **fiat**, which the treasury cannot hold. The fiat is converted
   off-chain into an on-chain asset — ADA or a stablecoin CNT — before entry, and that asset is what the
   treasury custodies.

## Still to confirm

- **The source of funding.** QSTP and Project Catalyst were both removed as sources on 2026-09-19; funding is
  being sourced, with **2027** as the target. No source is named. See `treasury_funding_roadmap.md`.
- The amount of the fiat request and which on-chain asset it will be converted into (ADA or a stablecoin
  CNT). No figure and no asset have been chosen.
- The conversion route and counterparty — the off-chain step that is the trust hole in an otherwise
  trustless treasury.
- The remaining HRV supply after the two lost wallets.
- Any yield strategy. There is nothing to stake or lend until the treasury is funded.
