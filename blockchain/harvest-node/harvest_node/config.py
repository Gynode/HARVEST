"""Node configuration (TOML) — network_spec.md §5."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """The node configuration file is malformed."""


L1_SOURCES = frozenset({"node-to-client", "hosted-api"})


@dataclass(frozen=True)
class NodeConfig:
    name: str
    data_dir: str
    listen: str
    key_file: str
    peers: tuple[str, ...]
    genesis_path: str
    bridge_enabled: bool
    l1_source: str
    l1_target: str
    p2p_listen: str | None = None  # M3: P2P address; None = single-node mode (no P2P server)


def parse_hostport(value: Any, *, where: str) -> tuple[str, int]:
    if not isinstance(value, str) or ":" not in value:
        raise ConfigError(f"{where}: must be 'host:port'")
    host, _, port_text = value.rpartition(":")
    if not host:
        raise ConfigError(f"{where}: missing host")
    try:
        port = int(port_text)
    except ValueError as exc:
        raise ConfigError(f"{where}: port must be an integer") from exc
    if not 1 <= port <= 65535:
        raise ConfigError(f"{where}: port out of range 1-65535")
    return host, port


def parse_node_config(data: Any) -> NodeConfig:
    if not isinstance(data, dict):
        raise ConfigError("config: must be a TOML document")

    node = data.get("node")
    chain = data.get("chain")
    bridge = data.get("bridge")
    if not isinstance(node, dict):
        raise ConfigError("config: missing [node] table")
    if not isinstance(chain, dict):
        raise ConfigError("config: missing [chain] table")
    if not isinstance(bridge, dict):
        raise ConfigError("config: missing [bridge] table")

    name = node.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError("[node].name: must be a non-empty string")
    data_dir = node.get("data_dir")
    if not isinstance(data_dir, str) or not data_dir:
        raise ConfigError("[node].data_dir: must be a non-empty string")
    listen = node.get("listen")
    parse_hostport(listen, where="[node].listen")
    p2p_listen = node.get("p2p_listen")
    if p2p_listen is not None:
        parse_hostport(p2p_listen, where="[node].p2p_listen")
    key_file = node.get("key_file")
    if not isinstance(key_file, str) or not key_file:
        raise ConfigError("[node].key_file: must be a non-empty string")
    peers_raw = node.get("peers", [])
    if not isinstance(peers_raw, list):
        raise ConfigError("[node].peers: must be a list")
    peers = tuple(peers_raw)
    for i, peer in enumerate(peers):
        parse_hostport(peer, where=f"[node].peers[{i}]")

    genesis = chain.get("genesis")
    if not isinstance(genesis, str) or not genesis:
        raise ConfigError("[chain].genesis: must be a non-empty path")

    bridge_enabled = bridge.get("enabled")
    if not isinstance(bridge_enabled, bool):
        raise ConfigError("[bridge].enabled: must be true or false")
    l1_source = bridge.get("l1_source")
    if l1_source not in L1_SOURCES:
        raise ConfigError(f"[bridge].l1_source: must be one of {sorted(L1_SOURCES)}")
    l1_target = bridge.get("l1_target")
    if not isinstance(l1_target, str) or not l1_target:
        raise ConfigError("[bridge].l1_target: must be a non-empty string")

    return NodeConfig(
        name=name,
        data_dir=data_dir,
        listen=listen,
        key_file=key_file,
        peers=peers,
        genesis_path=genesis,
        bridge_enabled=bridge_enabled,
        l1_source=l1_source,
        l1_target=l1_target,
        p2p_listen=p2p_listen,
    )


def load_node_config(path: str | Path) -> NodeConfig:
    try:
        with Path(path).open("rb") as fh:
            data = tomllib.load(fh)
    except OSError as exc:
        raise ConfigError(f"cannot read config: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"config is not valid TOML: {exc}") from exc
    return parse_node_config(data)
