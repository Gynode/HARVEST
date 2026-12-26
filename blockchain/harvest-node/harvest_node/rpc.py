"""HTTP JSON API for a running node (M2; stdlib http.server, no framework)."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .keys import is_hex
from .ledger import LedgerError
from .tx import TxError

MAX_BODY = 1_000_000


class HarvestRPC(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], node: Any) -> None:
        super().__init__(address, Handler)
        self.node = node


class Handler(BaseHTTPRequestHandler):
    server: HarvestRPC

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        return  # keep test and node output quiet

    def _send(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        try:
            self._route_get()
        except Exception as exc:  # pragma: no cover - defensive boundary
            self._send(500, {"error": f"internal error: {exc}"})

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        try:
            self._route_post()
        except Exception as exc:  # pragma: no cover - defensive boundary
            self._send(500, {"error": f"internal error: {exc}"})

    def _route_get(self) -> None:
        node = self.server.node
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)

        if path == "/health":
            self._send(200, {"ok": True})
            return
        if path == "/status":
            self._send(200, node.status())
            return
        if path.startswith("/balance/"):
            account = path[len("/balance/"):]
            if not is_hex(account, 56):
                self._send(400, {"error": "account must be 56-hex"})
                return
            self._send(200, {"account": account, "balance": node.account(account)["balance"]})
            return
        if path.startswith("/account/"):
            account = path[len("/account/"):]
            if not is_hex(account, 56):
                self._send(400, {"error": "account must be 56-hex"})
                return
            self._send(200, node.account(account))
            return
        if path == "/block/latest":
            block = node.latest_block()
            if block is None:
                self._send(404, {"error": "no blocks yet"})
            else:
                self._send(200, block)
            return
        if path.startswith("/block/"):
            try:
                height = int(path[len("/block/"):])
            except ValueError:
                self._send(400, {"error": "height must be an integer"})
                return
            block = node.block(height)
            if block is None:
                self._send(404, {"error": f"no block at height {height}"})
            else:
                self._send(200, block)
            return
        if path == "/receipts":
            account = query.get("account", [None])[0]
            if account is not None and not is_hex(account, 56):
                self._send(400, {"error": "account must be 56-hex"})
                return
            self._send(200, {"receipts": node.receipts(account)})
            return
        self._send(404, {"error": "unknown endpoint"})

    def _route_post(self) -> None:
        node = self.server.node
        path = urlparse(self.path).path.rstrip("/")
        if path != "/tx":
            self._send(404, {"error": "unknown endpoint"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_BODY:
            self._send(400, {"error": "invalid Content-Length"})
            return
        try:
            tx = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send(400, {"error": "body is not valid JSON"})
            return
        try:
            tx_id = node.submit_tx(tx)
        except (TxError, LedgerError) as exc:
            self._send(400, {"error": str(exc)})
            return
        self._send(200, {"tx_id": tx_id})
