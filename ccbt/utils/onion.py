"""Tor v3 ``.onion`` address validation, derivation, and compact wire encoding.

Implements Tor rendezvous specification v3 (rend-spec-v3.txt section 6):
``onion_address = base32(PUBKEY || CHECKSUM || VERSION) + ".onion"``
where:
- ``PUBKEY`` is 32-byte Ed25519 public key
- ``VERSION`` is ``0x03`` (1 byte)
- ``CHECKSUM`` is ``SHA3-256(".onion checksum" || PUBKEY || VERSION)[:2]`` (2 bytes)
- Compact BEP 11 Onion PEX record is ``PUBKEY (32B) || PORT (2B big-endian)`` (34 bytes)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct

ONION_SUFFIX = ".onion"
ONION_V3_VERSION = 0x03
ONION_V3_LABEL_LEN = 56
ONION_V3_CHECKSUM_PREFIX = b".onion checksum"
COMPACT_ONION_PEER_SIZE = 34  # 32B Ed25519 pubkey + 2B port


def compute_v3_onion_checksum(
    ed25519_pubkey: bytes, version: int = ONION_V3_VERSION
) -> bytes:
    """Compute the 2-byte SHA3-256 checksum for a Tor v3 onion service public key."""
    if len(ed25519_pubkey) != 32:
        msg = f"Ed25519 public key must be 32 bytes, got {len(ed25519_pubkey)}"
        raise ValueError(msg)
    digest = hashlib.sha3_256(
        ONION_V3_CHECKSUM_PREFIX + ed25519_pubkey + bytes([version & 0xFF])
    ).digest()
    return digest[:2]


def onion_from_ed25519_pubkey(ed25519_pubkey: bytes) -> str:
    """Derive a lowercase 56-char Tor v3 ``.onion`` hostname from a 32-byte Ed25519 pubkey."""
    checksum = compute_v3_onion_checksum(ed25519_pubkey, ONION_V3_VERSION)
    raw = ed25519_pubkey + checksum + bytes([ONION_V3_VERSION])
    label = base64.b32encode(raw).decode("ascii").lower()
    return f"{label}{ONION_SUFFIX}"


def is_onion_host(host: str) -> bool:
    """Return True if ``host`` ends with ``.onion`` (regardless of version validity)."""
    if not isinstance(host, str):
        return False
    cleaned = host.strip().lower().rstrip(".")
    return cleaned.endswith(ONION_SUFFIX) and len(cleaned) > len(ONION_SUFFIX)


def normalize_onion_host(host: str) -> str:
    """Validate and normalize a Tor v3 ``.onion`` hostname.

    Raises:
        ValueError: If ``host`` is empty, deprecated v2 (16-char), malformed base32,
            wrong version byte, or fails the SHA3-256 checksum.
    """
    if not isinstance(host, str) or not host.strip():
        msg = "Onion hostname cannot be empty"
        raise ValueError(msg)

    cleaned = host.strip().lower().rstrip(".")
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if not cleaned.endswith(ONION_SUFFIX):
        msg = f"Not a .onion hostname: {host}"
        raise ValueError(msg)

    label = cleaned[: -len(ONION_SUFFIX)]
    if len(label) == 16:
        msg = f"Deprecated Tor v2 .onion address is unsupported: {host}"
        raise ValueError(msg)
    if len(label) != ONION_V3_LABEL_LEN:
        msg = (
            f"Tor v3 .onion label must be {ONION_V3_LABEL_LEN} base32 chars, "
            f"got {len(label)}"
        )
        raise ValueError(msg)

    try:
        decoded = base64.b32decode(label.upper(), casefold=False)
    except Exception as exc:
        msg = f"Invalid base32 encoding in .onion address {host}: {exc}"
        raise ValueError(msg) from exc

    if len(decoded) != 35:
        msg = f"Decoded v3 .onion address must be 35 bytes, got {len(decoded)}"
        raise ValueError(msg)

    pubkey = decoded[:32]
    checksum = decoded[32:34]
    version = decoded[34]
    if version != ONION_V3_VERSION:
        msg = f"Unsupported .onion version byte: {version:#x} (expected 0x03)"
        raise ValueError(msg)

    expected_checksum = compute_v3_onion_checksum(pubkey, version)
    if not hmac.compare_digest(checksum, expected_checksum):
        msg = f"Tor v3 .onion checksum verification failed for {host}"
        raise ValueError(msg)

    return f"{label}{ONION_SUFFIX}"


def is_valid_v3_onion(host: str) -> bool:
    """Return True iff ``host`` is a cryptographically valid Tor v3 ``.onion`` address."""
    try:
        normalize_onion_host(host)
        return True
    except ValueError:
        return False


def ed25519_pubkey_from_onion(host: str) -> bytes:
    """Extract the 32-byte Ed25519 public key from a validated Tor v3 ``.onion`` address."""
    normalized = normalize_onion_host(host)
    label = normalized[: -len(ONION_SUFFIX)]
    decoded = base64.b32decode(label.upper(), casefold=False)
    return decoded[:32]


def encode_compact_onion_peer(host: str, port: int) -> bytes:
    """Pack ``(v3_onion_host, port)`` into 34-byte compact format ``[32B pubkey][2B port]``."""
    if port < 1 or port > 65535:
        msg = f"Port out of range (1..65535): {port}"
        raise ValueError(msg)
    pubkey = ed25519_pubkey_from_onion(host)
    return pubkey + struct.pack("!H", port)


def decode_compact_onion_peer(data: bytes) -> tuple[str, int]:
    """Unpack 34-byte compact format ``[32B pubkey][2B port]`` into ``(v3_onion_host, port)``."""
    if len(data) < COMPACT_ONION_PEER_SIZE:
        msg = (
            f"Compact onion peer requires {COMPACT_ONION_PEER_SIZE} bytes, "
            f"got {len(data)}"
        )
        raise ValueError(msg)
    pubkey = data[:32]
    (port,) = struct.unpack("!H", data[32:34])
    if port < 1 or port > 65535:
        msg = f"Decoded invalid onion peer port: {port}"
        raise ValueError(msg)
    return onion_from_ed25519_pubkey(pubkey), port
