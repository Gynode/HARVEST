"""CLI for harvest-node (M1 skeleton + M2 single-node core).

Commands:
  genesis-hash        print the genesis hash of a genesis file
  validate-genesis    check a genesis file against network_spec.md §5
  validate-config     check a node TOML config against network_spec.md §5
  schedule            show epoch, position, leader and quorum for slots
  keygen              create an encrypted Ed25519 key file
  init-genesis        write a genesis file from CLI arguments
  start               run one node (block production + HTTP API) until interrupted
  status / balance / account / block / receipts   query a running node's API
  tx transfer / tx burn                           sign and submit a transaction
  verify-chain        replay a node's store from genesis and check every rule

There is still no P2P gossip or multi-node consensus (M3) and no L1 follower (M4):
a single node can finalise blocks only when it is the sole validator.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .blocks import endorsement_message  # noqa: F401 - re-exported for convenience
from .config import ConfigError, load_node_config, parse_hostport
from .encoding import canonical_json
from .genesis import GenesisError, genesis_hash, load_genesis, parse_genesis
from .keys import KeystoreError, generate_keypair, load_keystore, save_keystore
from .ledger import LedgerError
from .node import Node, NodeError
from .p2p import PeerManager
from .rpc import HarvestRPC
from .schedule import Schedule, ScheduleError, slot_at
from .storage import Store, StoreError
from .tx import TxError, build_bridge_out, build_transfer


# ---------------------------------------------------------------------------
# M1 commands
# ---------------------------------------------------------------------------


def _cmd_genesis_hash(args: argparse.Namespace) -> int:
    genesis = load_genesis(args.genesis)
    print(genesis_hash(genesis))
    return 0


def _cmd_validate_genesis(args: argparse.Namespace) -> int:
    genesis = load_genesis(args.genesis)
    print(
        f"ok: chain_id={genesis.chain_id} slot_ms={genesis.slot_ms} epoch_len={genesis.epoch_len} "
        f"validators={len(genesis.validators)} genesis_hash={genesis_hash(genesis)}"
    )
    return 0


def _cmd_validate_config(args: argparse.Namespace) -> int:
    config = load_node_config(args.config)
    print(f"ok: node={config.name} listen={config.listen} peers={len(config.peers)} bridge={config.bridge_enabled}")
    return 0


def _cmd_schedule(args: argparse.Namespace) -> int:
    genesis = load_genesis(args.genesis)
    schedule = Schedule.from_genesis(genesis)
    for slot in args.slot:
        epoch = schedule.epoch_of(slot)
        position = schedule.position_in_epoch(slot)
        leader = schedule.leader(slot)
        quorum = schedule.quorum(epoch)
        line = f"slot {slot} -> epoch {epoch}, position {position}, leader {leader.name}, quorum {quorum}"
        if args.unix_ms is not None:
            line += f", slot_at({args.unix_ms}) = {slot_at(args.unix_ms, genesis.slot_ms)}"
        print(line)
    return 0


# ---------------------------------------------------------------------------
# M2 commands: keys and genesis
# ---------------------------------------------------------------------------


def _passphrase(args: argparse.Namespace) -> str:
    value = getattr(args, "passphrase", None) or os.environ.get("HARVEST_KEY_PASSPHRASE")
    if not value:
        raise KeystoreError("a passphrase is required: --passphrase or HARVEST_KEY_PASSPHRASE")
    return value


def _cmd_keygen(args: argparse.Namespace) -> int:
    kp = generate_keypair()
    save_keystore(args.out, kp, _passphrase(args))
    print(f"pubkey={kp.pubkey_hex}")
    print(f"account_id={kp.account_id}")
    print(f"key_file={args.out}")
    return 0


def _cmd_init_genesis(args: argparse.Namespace) -> int:
    validators = []
    for entry in args.validator:
        if "=" not in entry:
            raise GenesisError(f"--validator must be NAME=PUBKEY, got {entry!r}")
        name, _, pubkey = entry.partition("=")
        validators.append({"name": name, "pubkey": pubkey})
    allocations: dict[str, int] = {}
    for entry in args.allocate or []:
        if "=" not in entry:
            raise GenesisError(f"--allocate must be ACCOUNT=AMOUNT, got {entry!r}")
        account, _, amount_text = entry.partition("=")
        try:
            allocations[account] = int(amount_text)
        except ValueError as exc:
            raise GenesisError(f"--allocate {entry!r}: amount must be an integer") from exc
    data = {
        "version": 1,
        "chain_id": args.chain_id,
        "slot_ms": args.slot_ms,
        "epoch_len": args.epoch_len,
        "min_fee": args.min_fee,
        "validators": validators,
        "allocations": allocations,
        "bridge": {
            "l1_network": args.l1_network,
            "hrv_policy_id": args.hrv_policy_id,
            "hrv_asset_name": args.hrv_asset_name,
            "lock_address": args.lock_address,
            "confirmation_depth": args.confirmation_depth,
        },
    }
    genesis = parse_genesis(data)
    target = Path(args.out)
    if target.exists() and not args.force:
        raise GenesisError(f"{target} already exists (use --force to overwrite)")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"genesis_hash={genesis_hash(genesis)}")
    print(f"genesis_file={target}")
    return 0


# ---------------------------------------------------------------------------
# M2 commands: node process and API client
# ---------------------------------------------------------------------------


def _cmd_start(args: argparse.Namespace) -> int:
    config_path = Path(args.config).resolve()
    config = load_node_config(config_path)
    node = Node.open(config, config_path.parent, _passphrase(args))
    p2p: PeerManager | None = None
    if config.p2p_listen:
        p2p = PeerManager(node, config.p2p_listen, config.peers)
        try:
            p2p.start()
        except Exception:
            node.store.close()
            raise
        node.attach_transport(p2p)
    host, port = parse_hostport(config.listen, where="[node].listen")
    try:
        server = HarvestRPC((host, port), node)
    except Exception:
        if p2p is not None:
            p2p.stop()
        node.store.close()
        raise

    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                node.tick(int(time.time() * 1000))
            except Exception as exc:  # keep serving; report the failure
                print(f"tick error: {exc}", file=sys.stderr, flush=True)
            stop.wait(0.05)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    p2p_text = f", p2p {p2p.advertise}" if p2p is not None else ", p2p off"
    print(
        f"harvest-node {config.name} listening on http://{host}:{port}{p2p_text} (head height {node.head_height})",
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        thread.join(timeout=5)  # let any in-flight tick finish before closing the store
        if p2p is not None:
            p2p.stop()
        server.server_close()
        node.store.close()
    return 0


def _api_base(args: argparse.Namespace) -> str:
    if getattr(args, "url", None):
        return args.url.rstrip("/")
    if getattr(args, "config", None):
        config = load_node_config(args.config)
        host, port = parse_hostport(config.listen, where="[node].listen")
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        return f"http://{host}:{port}"
    raise ConfigError("either --url or --config is required")


def _http_json(url: str, method: str = "GET", body: Any = None) -> tuple[int, Any]:
    data = canonical_json(body) if body is not None else None
    request = Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            payload = {"error": raw.decode("utf-8", errors="replace")}
        return exc.code, payload
    except URLError as exc:
        raise NodeError(f"cannot reach the node at {url}: {exc.reason}") from exc


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _cmd_status(args: argparse.Namespace) -> int:
    code, payload = _http_json(_api_base(args) + "/status")
    _print_json(payload)
    return 0 if code == 200 else 1


def _cmd_balance(args: argparse.Namespace) -> int:
    code, payload = _http_json(f"{_api_base(args)}/balance/{args.account}")
    _print_json(payload)
    return 0 if code == 200 else 1


def _cmd_account(args: argparse.Namespace) -> int:
    code, payload = _http_json(f"{_api_base(args)}/account/{args.account}")
    _print_json(payload)
    return 0 if code == 200 else 1


def _cmd_block(args: argparse.Namespace) -> int:
    suffix = "latest" if args.height is None else str(args.height)
    code, payload = _http_json(f"{_api_base(args)}/block/{suffix}")
    _print_json(payload)
    return 0 if code == 200 else 1


def _cmd_receipts(args: argparse.Namespace) -> int:
    url = _api_base(args) + "/receipts"
    if args.account:
        url += f"?account={args.account}"
    code, payload = _http_json(url)
    _print_json(payload)
    return 0 if code == 200 else 1


def _submit_signed(args: argparse.Namespace, tx: dict[str, Any]) -> int:
    code, payload = _http_json(_api_base(args) + "/tx", "POST", tx)
    if code != 200:
        raise TxError(payload.get("error", f"node returned HTTP {code}"))
    print(payload["tx_id"])
    return 0


def _tx_defaults(args: argparse.Namespace, base: str, account_id: str) -> tuple[int, int]:
    fee = args.fee
    nonce = args.nonce
    if fee is None:
        code, status = _http_json(base + "/status")
        if code != 200:
            raise TxError(status.get("error", "cannot read status"))
        fee = int(status["min_fee"])
    if nonce is None:
        code, account = _http_json(f"{base}/account/{account_id}")
        if code != 200:
            raise TxError(account.get("error", "cannot read account"))
        nonce = int(account["nonce"])
    return fee, nonce


def _cmd_tx_transfer(args: argparse.Namespace) -> int:
    kp = load_keystore(args.key, _passphrase(args))
    base = _api_base(args)
    fee, nonce = _tx_defaults(args, base, kp.account_id)
    tx = build_transfer(kp, args.to, args.amount, fee, nonce)
    return _submit_signed(args, tx)


def _cmd_tx_burn(args: argparse.Namespace) -> int:
    kp = load_keystore(args.key, _passphrase(args))
    base = _api_base(args)
    fee, nonce = _tx_defaults(args, base, kp.account_id)
    tx = build_bridge_out(kp, args.amount, fee, nonce)
    return _submit_signed(args, tx)


def _cmd_soak(args: argparse.Namespace) -> int:
    from .soak import run_soak

    summary = run_soak(
        seconds=args.seconds,
        slot_ms=args.slot_ms,
        validators=args.validators,
        epoch_len=args.epoch_len,
    )
    _print_json(summary)
    return 0 if summary["ok"] else 1


def _cmd_verify_chain(args: argparse.Namespace) -> int:
    config_path = Path(args.config).resolve()
    config = load_node_config(config_path)
    base = config_path.parent
    genesis = load_genesis(base / config.genesis_path)
    db_path = base / config.data_dir / "chain.db"
    if not db_path.exists():
        raise StoreError(f"no store at {db_path}")
    store = Store(db_path)
    try:
        report = store.verify_chain(genesis)
    finally:
        store.close()
    _print_json(report)
    return 0 if report["ok"] else 1


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _add_api_target(p: argparse.ArgumentParser) -> None:
    p.add_argument("--url", default=None, help="node API base URL, e.g. http://127.0.0.1:9001")
    p.add_argument("--config", default=None, help="node TOML config (derives --url from listen)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harvest-node", description="HARVEST sidechain node")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("genesis-hash", help="print the genesis hash")
    p.add_argument("--genesis", required=True)
    p.set_defaults(func=_cmd_genesis_hash)

    p = sub.add_parser("validate-genesis", help="validate a genesis file")
    p.add_argument("--genesis", required=True)
    p.set_defaults(func=_cmd_validate_genesis)

    p = sub.add_parser("validate-config", help="validate a node TOML config")
    p.add_argument("--config", required=True)
    p.set_defaults(func=_cmd_validate_config)

    p = sub.add_parser("schedule", help="show epoch/position/leader for slots")
    p.add_argument("--genesis", required=True)
    p.add_argument("--slot", required=True, type=int, action="append", help="repeatable")
    p.add_argument("--unix-ms", type=int, default=None, help="also show slot_at(unix_ms)")
    p.set_defaults(func=_cmd_schedule)

    p = sub.add_parser("keygen", help="create an encrypted Ed25519 key file")
    p.add_argument("--out", required=True)
    p.add_argument("--passphrase", default=None, help="or set HARVEST_KEY_PASSPHRASE")
    p.set_defaults(func=_cmd_keygen)

    p = sub.add_parser("init-genesis", help="write a genesis file")
    p.add_argument("--out", required=True)
    p.add_argument("--chain-id", default="harvest-devnet-1")
    p.add_argument("--validator", required=True, action="append", help="NAME=PUBKEY, repeatable")
    p.add_argument("--slot-ms", type=int, default=5000)
    p.add_argument("--epoch-len", type=int, default=60)
    p.add_argument("--min-fee", type=int, default=1)
    p.add_argument("--allocate", action="append", help="ACCOUNT=AMOUNT, repeatable")
    p.add_argument("--l1-network", default="devnet")
    p.add_argument("--hrv-policy-id", default="00" * 28)
    p.add_argument("--hrv-asset-name", default="")
    p.add_argument("--lock-address", default="devnet-lock-placeholder")
    p.add_argument("--confirmation-depth", type=int, default=1)
    p.add_argument("--force", action="store_true", help="overwrite an existing genesis file")
    p.set_defaults(func=_cmd_init_genesis)

    p = sub.add_parser("start", help="run one node until interrupted")
    p.add_argument("--config", required=True)
    p.add_argument("--passphrase", default=None, help="or set HARVEST_KEY_PASSPHRASE")
    p.set_defaults(func=_cmd_start)

    p = sub.add_parser("status", help="node status from the API")
    _add_api_target(p)
    p.set_defaults(func=_cmd_status)

    p = sub.add_parser("balance", help="account balance from the API")
    _add_api_target(p)
    p.add_argument("--account", required=True)
    p.set_defaults(func=_cmd_balance)

    p = sub.add_parser("account", help="account balance and nonce from the API")
    _add_api_target(p)
    p.add_argument("--account", required=True)
    p.set_defaults(func=_cmd_account)

    p = sub.add_parser("block", help="block by height, or the latest block")
    _add_api_target(p)
    p.add_argument("--height", type=int, default=None)
    p.set_defaults(func=_cmd_block)

    p = sub.add_parser("receipts", help="burn receipts from the API")
    _add_api_target(p)
    p.add_argument("--account", default=None)
    p.set_defaults(func=_cmd_receipts)

    tx = sub.add_parser("tx", help="build, sign and submit a transaction")
    tx_sub = tx.add_subparsers(dest="tx_command", required=True)
    for name, func, needs_to in (
        ("transfer", _cmd_tx_transfer, True),
        ("burn", _cmd_tx_burn, False),
    ):
        q = tx_sub.add_parser(name)
        _add_api_target(q)
        q.add_argument("--key", required=True, help="account key file")
        q.add_argument("--passphrase", default=None, help="or set HARVEST_KEY_PASSPHRASE")
        q.add_argument("--amount", required=True, type=int)
        q.add_argument("--fee", type=int, default=None, help="default: genesis min_fee from /status")
        q.add_argument("--nonce", type=int, default=None, help="default: the account's current nonce")
        if needs_to:
            q.add_argument("--to", required=True, help="recipient account id (56 hex)")
        q.set_defaults(func=func)

    p = sub.add_parser("verify-chain", help="replay the store and verify every block")
    p.add_argument("--config", required=True)
    p.set_defaults(func=_cmd_verify_chain)

    p = sub.add_parser(
        "soak", help="run an in-process 3-node cluster under continuous transfer load"
    )
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--slot-ms", type=int, default=200)
    p.add_argument("--validators", type=int, default=3)
    p.add_argument("--epoch-len", type=int, default=30)
    p.set_defaults(func=_cmd_soak)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (
        GenesisError,
        ConfigError,
        ScheduleError,
        KeystoreError,
        TxError,
        LedgerError,
        NodeError,
        StoreError,
        OSError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
