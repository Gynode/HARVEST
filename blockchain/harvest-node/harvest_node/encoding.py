"""Canonical encoding and hashing, as defined in `network_spec.md` §1."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(obj: Any) -> bytes:
    """UTF-8, sorted keys, no whitespace — the one encoding every hash uses."""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def domain_hash(tag: str, obj: Any) -> bytes:
    """sha256(tag || "\\n" || canonical_json(obj)) — domain separated (spec §1)."""
    return hashlib.sha256(tag.encode("ascii") + b"\n" + canonical_json(obj)).digest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blake2b_224(data: bytes) -> bytes:
    """Account id = blake2b-224(ed25519 public key), 28 bytes (spec §1)."""
    return hashlib.blake2b(data, digest_size=28).digest()
