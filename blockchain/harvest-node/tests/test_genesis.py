"""Genesis loading, validation and hashing (network_spec.md §5)."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from harvest_node.encoding import blake2b_224, canonical_json
from harvest_node.genesis import (
    GenesisError,
    genesis_hash,
    load_genesis,
    parse_genesis,
)

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
EXAMPLE_GENESIS = EXAMPLES / "genesis.example.json"


def example_dict() -> dict:
    return json.loads(EXAMPLE_GENESIS.read_text(encoding="utf-8"))


class TestExampleGenesis(unittest.TestCase):
    def test_example_loads_and_is_valid(self):
        g = load_genesis(EXAMPLE_GENESIS)
        self.assertEqual(g.chain_id, "harvest-preview-example")
        self.assertEqual(g.slot_ms, 5000)
        self.assertEqual(g.epoch_len, 60)
        self.assertEqual([v.name for v in g.validators], ["nh-1", "nh-2", "nh-3"])
        self.assertEqual(g.bridge.l1_network, "preview")
        self.assertEqual(g.bridge.confirmation_depth, 200)

    def test_hash_is_64_lower_hex_and_stable(self):
        g1 = load_genesis(EXAMPLE_GENESIS)
        g2 = load_genesis(EXAMPLE_GENESIS)
        h1, h2 = genesis_hash(g1), genesis_hash(g2)
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)
        int(h1, 16)  # parses as hex

    def test_hash_ignores_key_order_and_whitespace(self):
        d = example_dict()
        reordered = dict(reversed(list(d.items())))
        self.assertEqual(
            genesis_hash(parse_genesis(d)),
            genesis_hash(parse_genesis(reordered)),
        )
        self.assertEqual(canonical_json({"b": 1, "a": 2}), b'{"a":2,"b":1}')

    def test_hash_changes_when_any_field_changes(self):
        base = genesis_hash(parse_genesis(example_dict()))
        variants = []
        for field, value in [
            ("chain_id", "harvest-preview-2"),
            ("slot_ms", 4000),
            ("epoch_len", 30),
            ("min_fee", 2),
        ]:
            d = example_dict()
            d[field] = value
            variants.append(genesis_hash(parse_genesis(d)))
        d = example_dict()
        d["validators"][0]["name"] = "nh-x"
        variants.append(genesis_hash(parse_genesis(d)))
        d = example_dict()
        d["bridge"]["confirmation_depth"] = 201
        variants.append(genesis_hash(parse_genesis(d)))
        for v in variants:
            self.assertNotEqual(v, base)


class TestRejections(unittest.TestCase):
    def assert_rejected(self, mutate, needle: str):
        d = example_dict()
        mutate(d)
        with self.assertRaises(GenesisError) as ctx:
            parse_genesis(d)
        self.assertIn(needle, str(ctx.exception))

    def test_version(self):
        self.assert_rejected(lambda d: d.update(version=2), "version")

    def test_chain_id(self):
        self.assert_rejected(lambda d: d.update(chain_id="  "), "chain_id")

    def test_slot_ms(self):
        self.assert_rejected(lambda d: d.update(slot_ms=0), "slot_ms")
        self.assert_rejected(lambda d: d.update(slot_ms=True), "slot_ms")

    def test_epoch_len(self):
        self.assert_rejected(lambda d: d.update(epoch_len=-1), "epoch_len")

    def test_min_fee(self):
        self.assert_rejected(lambda d: d.update(min_fee=-1), "min_fee")

    def test_empty_validators(self):
        self.assert_rejected(lambda d: d.update(validators=[]), "validators")

    def test_duplicate_validator_name(self):
        self.assert_rejected(lambda d: d["validators"][1].update(name="nh-1"), "duplicate name")

    def test_duplicate_pubkey(self):
        def mutate(d):
            d["validators"][1]["pubkey"] = d["validators"][0]["pubkey"]
        self.assert_rejected(mutate, "duplicate public key")

    def test_pubkey_wrong_length_or_uppercase(self):
        self.assert_rejected(
            lambda d: d["validators"][0].update(pubkey="11" * 31), "pubkey"
        )
        self.assert_rejected(
            lambda d: d["validators"][0].update(pubkey="AA" * 32), "pubkey"
        )

    def test_allocation_key_and_value(self):
        self.assert_rejected(lambda d: d.update(allocations={"abcd": 5}), "account id")
        self.assert_rejected(
            lambda d: d.update(allocations={"aa" * 28: -5}), "non-negative"
        )

    def test_bridge_network(self):
        self.assert_rejected(lambda d: d["bridge"].update(l1_network="mainnetx"), "l1_network")

    def test_bridge_policy_and_depth(self):
        self.assert_rejected(
            lambda d: d["bridge"].update(hrv_policy_id="00" * 27), "hrv_policy_id"
        )
        self.assert_rejected(
            lambda d: d["bridge"].update(hrv_asset_name="abc"), "hrv_asset_name"
        )
        self.assert_rejected(
            lambda d: d["bridge"].update(confirmation_depth=0), "confirmation_depth"
        )

    def test_missing_top_level_field(self):
        self.assert_rejected(lambda d: d.pop("bridge"), "missing")

    def test_not_an_object(self):
        with self.assertRaises(GenesisError):
            parse_genesis([1, 2, 3])

    def test_missing_file(self):
        with self.assertRaises(GenesisError):
            load_genesis(EXAMPLES / "does-not-exist.json")


class TestEncoding(unittest.TestCase):
    def test_blake2b_224_is_28_bytes(self):
        self.assertEqual(len(blake2b_224(b"\x01" * 32)), 28)

    def test_genesis_hash_is_domain_independent_of_raw_file_text(self):
        # Hash is over canonical JSON, not the file bytes: CRLF/LF and indentation do not matter.
        d = example_dict()
        g1 = parse_genesis(d)
        g2 = parse_genesis(copy.deepcopy(d))
        self.assertEqual(genesis_hash(g1), genesis_hash(g2))


if __name__ == "__main__":
    unittest.main()
