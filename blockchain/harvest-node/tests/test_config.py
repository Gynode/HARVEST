"""Node configuration loading (network_spec.md §5)."""

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

from harvest_node.config import ConfigError, load_node_config, parse_node_config

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
EXAMPLE_CONFIG = EXAMPLES / "node.example.toml"


def example_dict() -> dict:
    with EXAMPLE_CONFIG.open("rb") as fh:
        return tomllib.load(fh)


class TestExampleConfig(unittest.TestCase):
    def test_example_loads(self):
        c = load_node_config(EXAMPLE_CONFIG)
        self.assertEqual(c.name, "nh-1")
        self.assertEqual(c.listen, "127.0.0.1:9001")
        self.assertEqual(c.p2p_listen, "127.0.0.1:9101")
        self.assertEqual(c.peers, ("127.0.0.1:9102", "127.0.0.1:9103"))
        self.assertTrue(c.bridge_enabled)
        self.assertEqual(c.l1_source, "node-to-client")


class TestRejections(unittest.TestCase):
    def assert_rejected(self, mutate, needle: str):
        d = example_dict()
        mutate(d)
        with self.assertRaises(ConfigError) as ctx:
            parse_node_config(d)
        self.assertIn(needle, str(ctx.exception))

    def test_missing_tables(self):
        self.assert_rejected(lambda d: d.pop("node"), "[node]")
        self.assert_rejected(lambda d: d.pop("chain"), "[chain]")
        self.assert_rejected(lambda d: d.pop("bridge"), "[bridge]")

    def test_names_and_paths(self):
        self.assert_rejected(lambda d: d["node"].update(name=""), "name")
        self.assert_rejected(lambda d: d["node"].update(data_dir=""), "data_dir")
        self.assert_rejected(lambda d: d["node"].update(key_file=""), "key_file")
        self.assert_rejected(lambda d: d["chain"].update(genesis=""), "genesis")

    def test_listen_and_peers(self):
        self.assert_rejected(lambda d: d["node"].update(listen="127.0.0.1"), "listen")
        self.assert_rejected(lambda d: d["node"].update(listen="127.0.0.1:99999"), "listen")
        self.assert_rejected(lambda d: d["node"].update(listen="127.0.0.1:abc"), "listen")
        self.assert_rejected(lambda d: d["node"].update(peers=["nope"]), "peers[0]")
        self.assert_rejected(lambda d: d["node"].update(p2p_listen="nohost"), "p2p_listen")

    def test_bridge_fields(self):
        self.assert_rejected(lambda d: d["bridge"].update(enabled="yes"), "enabled")
        self.assert_rejected(lambda d: d["bridge"].update(l1_source="carrier-pigeon"), "l1_source")
        self.assert_rejected(lambda d: d["bridge"].update(l1_target=""), "l1_target")

    def test_missing_file(self):
        with self.assertRaises(ConfigError):
            load_node_config(EXAMPLES / "does-not-exist.toml")


if __name__ == "__main__":
    unittest.main()
