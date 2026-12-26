"""Ed25519 keys and the encrypted keystore (network_spec.md §1, M2).

A key file is JSON: the 32-byte Ed25519 seed encrypted with ChaCha20-Poly1305 under a
key derived from a passphrase with scrypt. The public key and account id are stored in
clear (they are public). Key files are never written into the repository; callers put
them wherever the node configuration's `key_file` points.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag, InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .encoding import blake2b_224

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_LEN = 16
NONCE_LEN = 12
# Bounds accepted when decrypting a key file. They cover the values this module
# writes and refuse a corrupted or hostile file before it can ask scrypt for an
# unbounded amount of memory (n = 2**30 asks for ~1 TB).
SCRYPT_N_MIN = 2**10
SCRYPT_N_MAX = 2**20
SCRYPT_R_MAX = 32
SCRYPT_P_MAX = 16


class KeystoreError(ValueError):
    """A key file or key operation failed."""


@dataclass(frozen=True)
class Keypair:
    private_key: Ed25519PrivateKey
    pubkey_bytes: bytes

    @property
    def pubkey_hex(self) -> str:
        return self.pubkey_bytes.hex()

    @property
    def account_id(self) -> str:
        return blake2b_224(self.pubkey_bytes).hex()

    def sign(self, message: bytes) -> bytes:
        return self.private_key.sign(message)


def generate_keypair() -> Keypair:
    private_key = Ed25519PrivateKey.generate()
    pubkey = private_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return Keypair(private_key=private_key, pubkey_bytes=pubkey)


def is_hex(value: Any, length: int | None = None) -> bool:
    if not isinstance(value, str) or any(c not in "0123456789abcdef" for c in value):
        return False
    return len(value) % 2 == 0 and (length is None or len(value) == length)


def account_id_of(pubkey_hex: str) -> str:
    """blake2b-224 of the 32-byte Ed25519 public key, lower-case hex."""
    if not is_hex(pubkey_hex, 64):
        raise KeystoreError("pubkey must be 64 lower-case hex chars")
    return blake2b_224(bytes.fromhex(pubkey_hex)).hex()


def verify_signature(pubkey_hex: str, message: bytes, signature_hex: str) -> bool:
    """True only for a well-formed Ed25519 signature by `pubkey_hex` over `message`."""
    if not is_hex(pubkey_hex, 64) or not is_hex(signature_hex, 128):
        return False
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex)).verify(
            bytes.fromhex(signature_hex), message
        )
        return True
    except (InvalidSignature, ValueError):
        return False


def _seed_bytes(kp: Keypair) -> bytes:
    return kp.private_key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )


def encrypt_keystore(kp: Keypair, passphrase: str) -> dict[str, Any]:
    if not isinstance(passphrase, str) or not passphrase:
        raise KeystoreError("a non-empty passphrase is required (an unencrypted key is not supported)")
    salt = os.urandom(SALT_LEN)
    key = Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(
        passphrase.encode("utf-8")
    )
    nonce = os.urandom(NONCE_LEN)
    ciphertext = ChaCha20Poly1305(key).encrypt(nonce, _seed_bytes(kp), None)
    return {
        "version": 1,
        "pubkey": kp.pubkey_hex,
        "account_id": kp.account_id,
        "kdf": "scrypt",
        "kdf_params": {"n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": salt.hex()},
        "cipher": "chacha20poly1305",
        "nonce": nonce.hex(),
        "ciphertext": ciphertext.hex(),
    }


def decrypt_keystore(data: dict[str, Any], passphrase: str) -> Keypair:
    if not isinstance(data, dict) or data.get("version") != 1:
        raise KeystoreError("unsupported keystore format")
    if data.get("kdf") != "scrypt" or data.get("cipher") != "chacha20poly1305":
        raise KeystoreError("unsupported keystore kdf/cipher")
    try:
        params = data["kdf_params"]
        salt = bytes.fromhex(params["salt"])
        nonce = bytes.fromhex(data["nonce"])
        ciphertext = bytes.fromhex(data["ciphertext"])
        n = params["n"]
        r = params["r"]
        p = params["p"]
    except (KeyError, TypeError, ValueError) as exc:
        raise KeystoreError("keystore is missing fields") from exc
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in (n, r, p)):
        raise KeystoreError("keystore has invalid KDF parameters")
    if not (
        SCRYPT_N_MIN <= n <= SCRYPT_N_MAX
        and 1 <= r <= SCRYPT_R_MAX
        and 1 <= p <= SCRYPT_P_MAX
        and len(salt) == SALT_LEN
        and len(nonce) == NONCE_LEN
    ):
        raise KeystoreError("keystore has invalid KDF parameters")
    try:
        key = Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode("utf-8"))
    except (ValueError, MemoryError, TypeError) as exc:
        raise KeystoreError(f"keystore has invalid KDF parameters: {exc}") from exc
    try:
        seed = ChaCha20Poly1305(key).decrypt(nonce, ciphertext, None)
    except InvalidTag as exc:
        raise KeystoreError("wrong passphrase or corrupted keystore") from exc
    if len(seed) != 32:
        raise KeystoreError("keystore seed has the wrong length")
    private_key = Ed25519PrivateKey.from_private_bytes(seed)
    pubkey = private_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    pubkey_hex = pubkey.hex()
    kp = Keypair(private_key=private_key, pubkey_bytes=pubkey)
    if data.get("pubkey") not in (None, pubkey_hex):
        raise KeystoreError("keystore public key does not match the decrypted key")
    if data.get("account_id") not in (None, kp.account_id):
        raise KeystoreError("keystore account id does not match the decrypted key")
    return kp


def save_keystore(path: str | Path, kp: Keypair, passphrase: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(encrypt_keystore(kp, passphrase), indent=2) + "\n"
    try:
        # Exclusive create: the refusal to overwrite is atomic, not a check-then-write.
        with target.open("x", encoding="utf-8") as fh:
            fh.write(payload)
    except FileExistsError as exc:
        raise KeystoreError(f"key file already exists: {target} (refusing to overwrite)") from exc


def load_keystore(path: str | Path, passphrase: str) -> Keypair:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise KeystoreError(f"cannot read key file: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise KeystoreError(f"key file is not valid JSON: {exc}") from exc
    return decrypt_keystore(data, passphrase)
