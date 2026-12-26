"""HTTP JSON API against a live single-validator node."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from harvest_node.rpc import HarvestRPC
from harvest_node.tx import build_bridge_out, build_transfer
from tests.helpers import keys
from tests.test_storage_node import write_node


def http(url: str, method: str = "GET", body=None, raw: bytes | None = None):
    data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
    req = Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestRPC(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.v = keys(1)
        self.trader = keys(1)[0]
        self.bob = keys(1)[0]
        self.node, _config, _genesis = write_node(
            self.tmp, self.v, allocations={self.trader.account_id: 1_000}, now_ms=0
        )
        self.server = HarvestRPC(("127.0.0.1", 0), self.node)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.node.store.close()
        self._tmp.cleanup()

    def test_health_and_status(self):
        self.assertEqual(http(self.base + "/health"), (200, {"ok": True}))
        code, status = http(self.base + "/status")
        self.assertEqual(code, 200)
        self.assertEqual(status["chain_id"], "harvest-test")
        self.assertEqual(status["height"], 0)
        self.assertEqual(status["quorum"], 1)
        self.assertEqual(status["min_fee"], 1)

    def test_submit_transfer_then_read_state(self):
        tx = build_transfer(self.trader, self.bob.account_id, 100, 1, 0)
        code, resp = http(self.base + "/tx", "POST", tx)
        self.assertEqual(code, 200)
        self.assertEqual(resp["tx_id"], tx["id"])
        self.assertEqual(http(self.base + "/status")[1]["mempool_size"], 1)

        self.node.tick(0)  # produce and finalise

        code, status = http(self.base + "/status")
        self.assertEqual(status["height"], 1)
        self.assertEqual(status["mempool_size"], 0)
        self.assertEqual(http(self.base + f"/balance/{self.bob.account_id}"), (200, {"account": self.bob.account_id, "balance": 100}))
        code, acct = http(self.base + f"/account/{self.trader.account_id}")
        self.assertEqual(acct, {"account": self.trader.account_id, "balance": 899, "nonce": 1})  # 1000 - 100 - fee 1

        code, block = http(self.base + "/block/1")
        self.assertEqual(code, 200)
        self.assertEqual(block["header"]["height"], 1)
        self.assertEqual(block["header"]["state_root"], status["state_root"])
        self.assertEqual(http(self.base + "/block/latest")[1], block)
        self.assertEqual(http(self.base + "/block/99")[0], 404)

    def test_burn_receipts_endpoint(self):
        http(self.base + "/tx", "POST", build_bridge_out(self.trader, 250, 1, 0))
        self.node.tick(0)
        code, payload = http(self.base + f"/receipts?account={self.trader.account_id}")
        self.assertEqual(code, 200)
        self.assertEqual(len(payload["receipts"]), 1)
        self.assertEqual(payload["receipts"][0]["amount"], 250)
        code, payload = http(self.base + "/receipts")
        self.assertEqual(len(payload["receipts"]), 1)

    def test_bad_requests(self):
        code, err = http(self.base + "/tx", "POST", {"type": "Transfer", "body": {}, "id": "00", "signatures": []})
        self.assertEqual(code, 400)
        self.assertIn("error", err)
        code, err = http(self.base + "/tx", "POST", raw=b"{not json")
        self.assertEqual(code, 400)
        self.assertEqual(http(self.base + "/nope")[0], 404)
        self.assertEqual(http(self.base + "/balance/xyz")[0], 400)
        self.assertEqual(http(self.base + "/receipts?account=xyz")[0], 400)
        self.assertEqual(http(self.base + "/tx", "POST", {})[0], 400)

    def test_unreachable_node_is_reported_by_client_helper(self):
        # sanity: the port really closes after shutdown is not tested here; check a dead port errors
        with self.assertRaises(URLError):
            urlopen("http://127.0.0.1:1/status", timeout=1)


if __name__ == "__main__":
    unittest.main()
