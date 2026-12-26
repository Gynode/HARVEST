"""P2P layer (M3): mutually authenticated full mesh over TCP, JSON lines (network_spec.md §7).

Every connection starts with a signed `Hello` from each side; a peer with a different
`chain_id`, `genesis_hash` or protocol version is disconnected, as is a peer whose
signature does not verify against the key it names. After the handshake each side
requests catch-up blocks (`GetBlocks`). Messages are dispatched to
`Node.handle_message`; the node gossips through `broadcast`. There is a per-connection
rate limit, a maximum line size and a peer cap — basic protections only; the protocol
is not DoS-hardened (spec §7).
"""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import Any

from .blocks import HELLO_TAG
from .config import ConfigError, parse_hostport
from .encoding import canonical_json
from .genesis import genesis_hash
from .keys import is_hex, verify_signature

PROTOCOL_VERSION = 1
MAX_LINE = 2_000_000
MAX_PEERS = 32
RATE_PER_SECOND = 500.0
RATE_BURST = 500.0
HELLO_TIMEOUT_S = 10.0

HELLO_FIELDS = frozenset({"type", "chain_id", "genesis_hash", "version", "pubkey", "listen"})


def hello_body(node: Any, listen: str) -> dict[str, Any]:
    return {
        "type": "Hello",
        "chain_id": node.genesis.chain_id,
        "genesis_hash": genesis_hash(node.genesis),
        "version": PROTOCOL_VERSION,
        "pubkey": node.kp.pubkey_hex,
        "listen": listen,
    }


def hello_message_bytes(body_without_signature: dict[str, Any]) -> bytes:
    return HELLO_TAG.encode("ascii") + b"\n" + canonical_json(body_without_signature)


def make_hello(node: Any, listen: str) -> dict[str, Any]:
    body = hello_body(node, listen)
    signature = node.kp.sign(hello_message_bytes(body)).hex()
    return {**body, "signature": signature}


def verify_hello(msg: Any, node: Any) -> str | None:
    """Return the peer's pubkey when `msg` is a valid Hello for this node's chain."""
    if not isinstance(msg, dict) or msg.get("type") != "Hello":
        return None
    if set(msg) != HELLO_FIELDS | {"signature"}:
        return None
    body = {k: v for k, v in msg.items() if k != "signature"}
    signature = msg.get("signature")
    if body["version"] != PROTOCOL_VERSION:
        return None
    if body["chain_id"] != node.genesis.chain_id:
        return None
    if body["genesis_hash"] != genesis_hash(node.genesis):
        return None
    if not isinstance(body["listen"], str) or not body["listen"]:
        return None
    if not is_hex(body["pubkey"], 64) or not is_hex(signature, 128):
        return None
    if not verify_signature(body["pubkey"], hello_message_bytes(body), signature):
        return None
    return body["pubkey"]


class PeerConnection:
    """One TCP connection: signed Hello handshake, then JSON-line messages."""

    def __init__(self, manager: "PeerManager", sock: socket.socket, addr: Any, *, outbound: bool) -> None:
        self.manager = manager
        self.node = manager.node
        self.sock = sock
        self.addr = addr
        self.outbound = outbound
        self.pubkey: str | None = None
        self.remote_listen: str | None = None
        self.ready = False
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self._buf = bytearray()
        self._tokens = RATE_BURST
        self._last_refill = time.monotonic()
        self._thread = threading.Thread(target=self._run, daemon=True)

    @property
    def closed(self) -> bool:
        return self._stop.is_set()

    def start(self) -> None:
        self._thread.start()

    def join(self, timeout: float = 2.0) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def stop(self) -> None:
        self._stop.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def send(self, msg: dict[str, Any]) -> bool:
        try:
            data = canonical_json(msg) + b"\n"
        except (TypeError, ValueError):
            return False
        with self._send_lock:
            try:
                self.sock.sendall(data)
                return True
            except OSError:
                self._stop.set()
                return False

    def _recv_line(self, deadline: float | None) -> bytes | None:
        while True:
            idx = self._buf.find(b"\n")
            if idx >= 0:
                line = bytes(self._buf[:idx])
                del self._buf[: idx + 1]
                return line
            if len(self._buf) > MAX_LINE:
                return None
            if self._stop.is_set():
                return None
            if deadline is not None and time.monotonic() > deadline:
                return None
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                return None
            if not chunk:
                return None
            self._buf.extend(chunk)

    def _allow_message(self) -> bool:
        now = time.monotonic()
        self._tokens = min(RATE_BURST, self._tokens + (now - self._last_refill) * RATE_PER_SECOND)
        self._last_refill = now
        if self._tokens < 1.0:
            return False
        self._tokens -= 1.0
        return True

    def _run(self) -> None:
        try:
            self.sock.settimeout(0.5)
            if not self.send(make_hello(self.node, self.manager.advertise)):
                return
            line = self._recv_line(deadline=time.monotonic() + HELLO_TIMEOUT_S)
            if line is None:
                return
            try:
                hello = json.loads(line.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return
            pubkey = verify_hello(hello, self.node)
            if pubkey is None:
                return
            self.pubkey = pubkey
            self.remote_listen = hello.get("listen")
            self.ready = True
            self.send({"type": "GetBlocks", "from_height": self.node.head_height + 1})
            while not self._stop.is_set():
                line = self._recv_line(deadline=None)
                if line is None:
                    break
                if not line:
                    continue
                if not self._allow_message():
                    break  # rate limit exceeded: drop the peer
                try:
                    msg = json.loads(line.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if not isinstance(msg, dict) or msg.get("type") == "Hello":
                    continue
                reply = self.node.handle_message(msg, peer=self)
                if reply is not None:
                    self.send(reply)
        finally:
            self.manager._unregister(self)
            self.stop()


class PeerManager:
    """Listens for peers, dials configured peers, and fans messages out to connected peers."""

    def __init__(self, node: Any, listen: str, peers: tuple[str, ...] = ()) -> None:
        self.node = node
        # Port 0 asks the OS for a free port (tests, in-process clusters); the config
        # file itself still requires 1-65535 through parse_hostport.
        host, sep, port_text = listen.rpartition(":")
        if not sep or not host:
            raise ConfigError("[node].p2p_listen: must be 'host:port'")
        try:
            port = int(port_text)
        except ValueError as exc:
            raise ConfigError("[node].p2p_listen: port must be an integer") from exc
        if not 0 <= port <= 65535:
            raise ConfigError("[node].p2p_listen: port out of range 0-65535")
        self.host = host
        self.port = port
        self.peer_addrs = list(peers)
        self.advertise = listen
        self.bound_port = port
        self._server: socket.socket | None = None
        self._conns: set[PeerConnection] = set()
        self._conns_lock = threading.Lock()
        self._outbound_active: dict[str, PeerConnection] = {}
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind((self.host, self.port))
        except OSError:
            server.close()
            raise
        server.listen(16)
        server.settimeout(0.5)
        self._server = server
        self.bound_port = server.getsockname()[1]
        if self.port == 0:
            self.advertise = f"{self.host}:{self.bound_port}"
        accept = threading.Thread(target=self._accept_loop, daemon=True)
        accept.start()
        self._threads.append(accept)
        if self.peer_addrs:
            dial = threading.Thread(target=self._dial_loop, daemon=True)
            dial.start()
            self._threads.append(dial)

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
        with self._conns_lock:
            conns = list(self._conns)
        for conn in conns:
            conn.stop()
        for thread in self._threads:
            if thread.is_alive():
                thread.join(timeout=2.0)
        for conn in conns:
            conn.join(timeout=2.0)

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, addr = self._server.accept()  # type: ignore[union-attr]
            except socket.timeout:
                continue
            except OSError:
                break
            with self._conns_lock:
                if len(self._conns) >= MAX_PEERS:
                    try:
                        conn.close()
                    except OSError:
                        pass
                    continue
                peer = PeerConnection(self, conn, addr, outbound=False)
                self._conns.add(peer)
            peer.start()

    def _dial_loop(self) -> None:
        while not self._stop.is_set():
            for addr in self.peer_addrs:
                active = self._outbound_active.get(addr)
                if active is not None and not active.closed:
                    continue
                try:
                    host, port = parse_hostport(addr, where="peers")
                except ConfigError:
                    continue
                try:
                    sock = socket.create_connection((host, port), timeout=1.0)
                except OSError:
                    continue
                with self._conns_lock:
                    if len(self._conns) >= MAX_PEERS:
                        sock.close()
                        continue
                    peer = PeerConnection(self, sock, (host, port), outbound=True)
                    self._conns.add(peer)
                self._outbound_active[addr] = peer
                peer.start()
            self._stop.wait(0.2)

    def _unregister(self, peer: PeerConnection) -> None:
        with self._conns_lock:
            self._conns.discard(peer)

    # -- transport interface used by Node -----------------------------------

    def broadcast(self, node: Any, msg: dict[str, Any]) -> None:
        with self._conns_lock:
            targets = [pc for pc in self._conns if pc.ready]
        for peer in targets:
            peer.send(msg)

    def send(self, node: Any, peer: Any, msg: dict[str, Any]) -> None:
        if isinstance(peer, PeerConnection):
            peer.send(msg)

    def peers(self) -> list[dict[str, Any]]:
        with self._conns_lock:
            conns = list(self._conns)
        return [
            {
                "pubkey": pc.pubkey,
                "addr": pc.addr[0] if isinstance(pc.addr, tuple) else pc.addr,
                "listen": pc.remote_listen,
                "outbound": pc.outbound,
                "ready": pc.ready,
            }
            for pc in conns
            if pc.ready
        ]


__all__ = [
    "PROTOCOL_VERSION",
    "PeerConnection",
    "PeerManager",
    "hello_body",
    "hello_message_bytes",
    "make_hello",
    "verify_hello",
]
