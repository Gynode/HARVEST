"""The M1 CLI: genesis-hash, validate-genesis, validate-config, schedule."""

from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from harvest_node.__main__ import main

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
GENESIS = str(EXAMPLES / "genesis.example.json")
CONFIG = str(EXAMPLES / "node.example.toml")


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):
    def test_genesis_hash_prints_64_hex(self):
        code, out, err = run(["genesis-hash", "--genesis", GENESIS])
        self.assertEqual(code, 0, err)
        self.assertRegex(out.strip(), r"^[0-9a-f]{64}$")

    def test_validate_genesis_and_config(self):
        code, out, _ = run(["validate-genesis", "--genesis", GENESIS])
        self.assertEqual(code, 0)
        self.assertIn("chain_id=harvest-preview-example", out)
        code, out, _ = run(["validate-config", "--config", CONFIG])
        self.assertEqual(code, 0)
        self.assertIn("node=nh-1", out)

    def test_schedule_prints_leader(self):
        code, out, _ = run(["schedule", "--genesis", GENESIS, "--slot", "0", "--slot", "1"])
        self.assertEqual(code, 0)
        self.assertIn("slot 0 -> epoch 0, position 0, leader nh-1, quorum 2", out)
        self.assertIn("slot 1 -> epoch 0, position 1, leader nh-2, quorum 2", out)

    def test_schedule_with_unix_ms(self):
        code, out, _ = run(
            ["schedule", "--genesis", GENESIS, "--slot", "0", "--unix-ms", "5000"]
        )
        self.assertEqual(code, 0)
        self.assertIn("slot_at(5000) = 1", out)

    def test_errors_exit_2(self):
        code, out, err = run(["genesis-hash", "--genesis", str(EXAMPLES / "missing.json")])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)


if __name__ == "__main__":
    unittest.main()
