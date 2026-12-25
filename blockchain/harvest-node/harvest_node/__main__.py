"""CLI for the M1 skeleton: `python -m harvest_node <command>`.

Commands:
  genesis-hash       print the genesis hash of a genesis file
  validate-genesis   check a genesis file against network_spec.md §5
  validate-config    check a node TOML config against network_spec.md §5
  schedule           show epoch, position, leader and quorum for one or more slots

There is no `start` command yet — the node daemon is M2/M3.
"""

from __future__ import annotations

import argparse
import sys

from .config import ConfigError, load_node_config
from .genesis import GenesisError, genesis_hash, load_genesis
from .schedule import Schedule, ScheduleError, slot_at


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harvest-node", description="HARVEST sidechain node (M1 skeleton)")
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

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (GenesisError, ConfigError, ScheduleError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
