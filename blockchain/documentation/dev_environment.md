# HARVEST development environment

**Recorded 2026-12-25.** What is installed on the development machine (`C:\HARVEST`) for the
network build-out described in `NETWORK-PLAN.md`.

## Toolchain

| Tool | Version | Location | Notes |
|------|---------|----------|-------|
| Aiken | v1.1.23 | `C:\Users\gydan\.aiken\bin\aiken.exe` (on user PATH) | `aiken check` / `aiken build` in `blockchain/harvest-onchain` |
| Python | 3.13.12 | `C:\HARVEST\.venv` | The node implementation language (plan D1). Bare `python` on PATH is the dead Store stub — use the venv |
| Node / npm | 20.19.4 / 10.8.2 | `C:\Program Files\nodejs` | Docusaurus site only |
| cryptography | 51.0.1 | `C:\HARVEST\.venv` (installed with `uv pip install`) | Ed25519, ChaCha20-Poly1305, scrypt for harvest-node (M2) |
| cardano-node | 11.2.4 (mingw32-x86_64) | `C:\Users\gydan\.local\cardano\cardano-node-11.2.4\bin\cardano-node.exe` | Stable release, Windows build from `IntersectMBO/cardano-node`, SHA-256 verified against the release's `sha256sums.txt` |
| cardano-cli | 11.9.0.0 (mingw32-x86_64) | `C:\Users\gydan\.local\cardano\cardano-cli-11.9.0.0\cardano-cli-win64\cardano-cli.exe` | Stable release, Windows build from `IntersectMBO/cardano-cli`, SHA-256 verified |
| cardano-testnet | bundled with node 11.2.4 | `C:\Users\gydan\.local\cardano\cardano-node-11.2.4\bin\cardano-testnet.exe` | For a local devnet cluster |

**On PATH:** `C:\Users\gydan\.local\cardano\bin` is on the **user PATH**. It holds `.cmd` shims:
`cardano-node.cmd` → node 11.2.4, `cardano-cli.cmd` → cli 11.9.0.0, `cardano-testnet.cmd` →
node bundle. A shell opened before 2026-12-25 needs restarting (or run
`$env:Path += ";C:\Users\gydan\.local\cardano\bin"`) to see them.

**Testnet configs:** the node bundle carries `share\preview\`, `share\preprod\` and
`share\mainnet\` (genesis files, `config.json`, `topology.json`, peer snapshot), so a testnet
node can be started without downloading environments separately.

**Downloads** (kept, not deleted): `C:\Users\gydan\Downloads\cardano-node-11.2.4\` and
`C:\Users\gydan\Downloads\cardano-cli-11.9.0.0\`.

## Not installed / not needed yet

- **pnpm** — only for the DAO interface (not needed by the network plan).
- **Docker Desktop** — installed, daemon not running; not required now that native Windows
  binaries are installed.
- **Rust / Go / Haskell** — not needed (plan D1: Python).
- **cardano-db-sync** — deliberately not used; the Chain Follower reads blocks from a local
  `cardano-node` (plan D5).

## Starting a testnet node (Preview)

The node guide assumes Linux; on Windows the same commands run from the bundle paths. A
starting point for M5 — not yet exercised as part of the acceptance run:

```powershell
$env:Path += ";C:\Users\gydan\.local\cardano\bin"
cardano-node run `
  --topology  "C:\Users\gydan\.local\cardano\cardano-node-11.2.4\share\preview\topology.json" `
  --config    "C:\Users\gydan\.local\cardano\cardano-node-11.2.4\share\preview\config.json" `
  --database-path "C:\HARVEST\data\preview\db" `
  --socket-path   "C:\HARVEST\data\preview\node.socket" `
  --port 3001
```

Pre-Production is the same with `share\preprod\`. These commands are recorded here, not yet
run end-to-end — update this file with what was actually observed when M5 begins.
