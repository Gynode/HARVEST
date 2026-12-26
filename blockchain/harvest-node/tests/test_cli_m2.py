"""CLI: keygen, init-genesis, verify-chain, and a live `start` process driven through the CLI."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from harvest_node.__main__ import main

NODE_ROOT = Path(__file__).resolve().parent.parent


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class TestCliM2(unittest.TestCase):
    def test_keygen_and_init_genesis_and_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            kp_file = tmp_path / "keys" / "nh.key"
            code, out, err = run(["keygen", "--out", str(kp_file), "--passphrase", "pw"])
            self.assertEqual(code, 0, err)
            lines = dict(line.split("=", 1) for line in out.strip().splitlines())
            self.assertEqual(len(lines["pubkey"]), 64)
            self.assertEqual(len(lines["account_id"]), 56)
            self.assertTrue(kp_file.exists())
            # refuses to overwrite an existing key
            code, _, err = run(["keygen", "--out", str(kp_file), "--passphrase", "pw"])
            self.assertEqual(code, 2)
            self.assertIn("exists", err)

            genesis_file = tmp_path / "genesis.json"
            code, out, err = run(
                [
                    "init-genesis",
                    "--out",
                    str(genesis_file),
                    "--chain-id",
                    "cli-chain",
                    "--validator",
                    f"nh-1={lines['pubkey']}",
                    "--allocate",
                    f"{lines['account_id']}=500",
                    "--slot-ms",
                    "200",
                    "--min-fee",
                    "1",
                ]
            )
            self.assertEqual(code, 0, err)
            self.assertIn("genesis_hash=", out)
            data = json.loads(genesis_file.read_text(encoding="utf-8"))
            self.assertEqual(data["chain_id"], "cli-chain")
            self.assertEqual(data["slot_ms"], 200)
            self.assertEqual(data["allocations"], {lines["account_id"]: 500})
            # second init without --force is refused
            code, _, err = run(
                ["init-genesis", "--out", str(genesis_file), "--validator", f"nh-1={lines['pubkey']}"]
            )
            self.assertEqual(code, 2)
            self.assertIn("exists", err)
            # invalid genesis input is refused with exit 2
            code, _, err = run(
                ["init-genesis", "--out", str(tmp_path / "bad.json"), "--validator", "nh-1=nothex"]
            )
            self.assertEqual(code, 2)
            self.assertIn("pubkey", err)

    def test_start_live_process_and_cli_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "keys").mkdir()
            nh_key = tmp / "keys" / "nh.key"
            acct_key = tmp / "keys" / "acct.key"
            recipient = "ab" * 28
            code, out, err = run(["keygen", "--out", str(nh_key), "--passphrase", "pw"])
            self.assertEqual(code, 0, err)
            pubkey = dict(l.split("=", 1) for l in out.strip().splitlines())["pubkey"]
            code, out, err = run(["keygen", "--out", str(acct_key), "--passphrase", "pw"])
            self.assertEqual(code, 0, err)
            account = dict(l.split("=", 1) for l in out.strip().splitlines())["account_id"]

            genesis_file = tmp / "genesis.json"
            code, _, err = run(
                [
                    "init-genesis",
                    "--out",
                    str(genesis_file),
                    "--chain-id",
                    "cli-live",
                    "--validator",
                    f"nh-1={pubkey}",
                    "--allocate",
                    f"{account}=1000",
                    "--slot-ms",
                    "200",
                    "--epoch-len",
                    "10",
                    "--min-fee",
                    "1",
                ]
            )
            self.assertEqual(code, 0, err)

            port = free_port()
            config = tmp / "node.toml"
            config.write_text(
                f"""[node]
name = "nh-1"
data_dir = "data"
listen = "127.0.0.1:{port}"
key_file = "keys/nh.key"
peers = []

[chain]
genesis = "genesis.json"

[bridge]
enabled = false
l1_source = "node-to-client"
l1_target = "unused"
""",
                encoding="utf-8",
            )
            env = dict(os.environ)
            proc = subprocess.Popen(
                [sys.executable, "-m", "harvest_node", "start", "--config", str(config), "--passphrase", "pw"],
                cwd=str(NODE_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                # wait until at least one block is finalised
                deadline = time.time() + 25
                height = 0
                while time.time() < deadline:
                    if proc.poll() is not None:
                        out_b, err_b = proc.communicate()
                        self.fail(f"node exited early: {out_b!r} {err_b!r}")
                    code, out, _ = run(["status", "--config", str(config)])
                    if code == 0:
                        height = json.loads(out)["height"]
                        if height >= 1:
                            break
                    time.sleep(0.15)
                self.assertGreaterEqual(height, 1, "node never produced a block")

                code, out, err = run(
                    [
                        "tx",
                        "transfer",
                        "--config",
                        str(config),
                        "--key",
                        str(acct_key),
                        "--passphrase",
                        "pw",
                        "--to",
                        recipient,
                        "--amount",
                        "250",
                    ]
                )
                self.assertEqual(code, 0, err)
                tx_id = out.strip()
                self.assertEqual(len(tx_id), 64)

                deadline = time.time() + 15
                balance = 0
                while time.time() < deadline:
                    code, out, _ = run(["balance", "--config", str(config), "--account", recipient])
                    if code == 0:
                        balance = json.loads(out)["balance"]
                        if balance == 250:
                            break
                    time.sleep(0.1)
                self.assertEqual(balance, 250)

                code, out, _ = run(["account", "--config", str(config), "--account", account])
                self.assertEqual(json.loads(out)["nonce"], 1)
                code, out, _ = run(["block", "--config", str(config), "--height", "1"])
                self.assertEqual(json.loads(out)["header"]["height"], 1)
                code, out, _ = run(["block", "--config", str(config)])
                self.assertIn("header", json.loads(out))
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()

            # after shutdown the store replays and verifies cleanly
            code, out, err = run(["verify-chain", "--config", str(config)])
            self.assertEqual(code, 0, out + err)
            report = json.loads(out)
            self.assertTrue(report["ok"])
            self.assertGreaterEqual(report["height"], 2)


if __name__ == "__main__":
    unittest.main()
