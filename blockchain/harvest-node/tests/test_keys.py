"""Ed25519 keys and the encrypted keystore."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from harvest_node.encoding import blake2b_224
from harvest_node.keys import (
    KeystoreError,
    account_id_of,
    decrypt_keystore,
    encrypt_keystore,
    generate_keypair,
    load_keystore,
    save_keystore,
    verify_signature,
)


class TestKeypair(unittest.TestCase):
    def test_account_id_is_blake2b_224_of_pubkey(self):
        kp = generate_keypair()
        self.assertEqual(len(kp.pubkey_hex), 64)
        self.assertEqual(kp.account_id, blake2b_224(kp.pubkey_bytes).hex())
        self.assertEqual(len(kp.account_id), 56)
        self.assertEqual(account_id_of(kp.pubkey_hex), kp.account_id)

    def test_sign_and_verify(self):
        kp = generate_keypair()
        sig = kp.sign(b"hello").hex()
        self.assertTrue(verify_signature(kp.pubkey_hex, b"hello", sig))
        self.assertFalse(verify_signature(kp.pubkey_hex, b"hello!", sig))
        other = generate_keypair()
        self.assertFalse(verify_signature(other.pubkey_hex, b"hello", sig))

    def test_verify_rejects_malformed_inputs(self):
        kp = generate_keypair()
        sig = kp.sign(b"m").hex()
        self.assertFalse(verify_signature("zz", b"m", sig))
        self.assertFalse(verify_signature(kp.pubkey_hex, b"m", "short"))
        self.assertFalse(verify_signature("11" * 32, b"m", sig))

    def test_two_generated_keys_differ(self):
        a, b = generate_keypair(), generate_keypair()
        self.assertNotEqual(a.pubkey_hex, b.pubkey_hex)

    def test_account_id_of_rejects_bad_hex(self):
        with self.assertRaises(KeystoreError):
            account_id_of("xyz")
        with self.assertRaises(KeystoreError):
            account_id_of("11" * 31)


class TestKeystore(unittest.TestCase):
    def test_roundtrip(self):
        kp = generate_keypair()
        data = encrypt_keystore(kp, "correct horse")
        self.assertEqual(data["cipher"], "chacha20poly1305")
        self.assertEqual(data["kdf"], "scrypt")
        self.assertEqual(data["pubkey"], kp.pubkey_hex)
        again = decrypt_keystore(data, "correct horse")
        self.assertEqual(again.pubkey_hex, kp.pubkey_hex)
        self.assertEqual(again.sign(b"x"), kp.sign(b"x"))

    def test_wrong_passphrase_fails(self):
        kp = generate_keypair()
        data = encrypt_keystore(kp, "right")
        with self.assertRaises(KeystoreError) as ctx:
            decrypt_keystore(data, "wrong")
        self.assertIn("passphrase", str(ctx.exception))

    def test_empty_passphrase_refused(self):
        kp = generate_keypair()
        with self.assertRaises(KeystoreError):
            encrypt_keystore(kp, "")

    def test_ciphertext_does_not_contain_the_seed(self):
        import cryptography.hazmat.primitives.serialization as ser

        kp = generate_keypair()
        seed = kp.private_key.private_bytes(ser.Encoding.Raw, ser.PrivateFormat.Raw, ser.NoEncryption()).hex()
        data = encrypt_keystore(kp, "pw")
        self.assertNotIn(seed, data["ciphertext"])
        self.assertNotIn(seed, json.dumps(data))

    def test_save_and_load(self):
        kp = generate_keypair()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "keys" / "nh-1.key"
            save_keystore(path, kp, "pw")
            self.assertTrue(path.exists())
            loaded = load_keystore(path, "pw")
            self.assertEqual(loaded.pubkey_hex, kp.pubkey_hex)

    def test_save_refuses_to_overwrite(self):
        kp = generate_keypair()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "k.key"
            save_keystore(path, kp, "pw")
            with self.assertRaises(KeystoreError):
                save_keystore(path, kp, "pw")

    def test_load_missing_or_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeystoreError):
                load_keystore(Path(tmp) / "nope.key", "pw")
            bad = Path(tmp) / "bad.key"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(KeystoreError):
                load_keystore(bad, "pw")

    def test_tampered_keystore_fails(self):
        kp = generate_keypair()
        data = encrypt_keystore(kp, "pw")
        data["ciphertext"] = data["ciphertext"][:-2] + "00"
        with self.assertRaises(KeystoreError):
            decrypt_keystore(data, "pw")

    def test_hostile_or_corrupt_kdf_parameters_fail_as_keystore_errors(self):
        # Regression (bug-fix pass 2026-12-26): these raised a raw ValueError or
        # tried to allocate ~1 TB (MemoryError) instead of a clean KeystoreError.
        kp = generate_keypair()
        for value in (3, 1, 0, -2, 2**30, 2**63, "16384", 16384.0, True):
            data = encrypt_keystore(kp, "pw")
            data["kdf_params"]["n"] = value
            with self.assertRaises(KeystoreError, msg=f"n={value!r}"):
                decrypt_keystore(data, "pw")
        for key, value in (("r", 0), ("r", 10**6), ("p", 0), ("p", 10**6)):
            data = encrypt_keystore(kp, "pw")
            data["kdf_params"][key] = value
            with self.assertRaises(KeystoreError, msg=f"{key}={value!r}"):
                decrypt_keystore(data, "pw")
        data = encrypt_keystore(kp, "pw")
        data["kdf_params"]["salt"] = "00"
        with self.assertRaises(KeystoreError):
            decrypt_keystore(data, "pw")

    def test_account_id_must_match_the_decrypted_key(self):
        kp = generate_keypair()
        data = encrypt_keystore(kp, "pw")
        data["account_id"] = "00" * 28
        with self.assertRaises(KeystoreError):
            decrypt_keystore(data, "pw")


if __name__ == "__main__":
    unittest.main()
