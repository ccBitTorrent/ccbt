"""Secure Messaging Protocol for Peer-to-Peer Communication.

from __future__ import annotations

Provides end-to-end encrypted messaging using Ed25519 for signing
and X25519 (derived from Ed25519) for encryption.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from blake3 import blake3

from ccbt.utils.logging_config import get_logger

if TYPE_CHECKING:
    from ccbt.security.key_manager import Ed25519KeyManager

try:
    from cryptography.hazmat.primitives import hashes as crypto_hashes
    from cryptography.hazmat.primitives.asymmetric import x25519
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.serialization import (
        Encoding,
        NoEncryption,
        PrivateFormat,
        PublicFormat,
    )

    CRYPTOGRAPHY_AVAILABLE = True
except ImportError:
    CRYPTOGRAPHY_AVAILABLE = False
    x25519 = None  # type: ignore[assignment, misc]
    AESGCM = None  # type: ignore[assignment, misc]
    ChaCha20Poly1305 = None  # type: ignore[assignment, misc]
    HKDF = None  # type: ignore[assignment, misc]
    crypto_hashes = None  # type: ignore[assignment, misc]
    Encoding = None  # type: ignore[assignment, misc]
    NoEncryption = None  # type: ignore[assignment, misc]
    PrivateFormat = None  # type: ignore[assignment, misc]
    PublicFormat = None  # type: ignore[assignment, misc]

logger = get_logger(__name__)


class SecureMessageError(Exception):
    """Base exception for secure messaging errors."""


@dataclass
class SecureMessage:
    """Secure message with encryption and signature.

    Attributes:
        sender_public_key: Sender's Ed25519 public key (32 bytes)
        recipient_public_key: Recipient's Ed25519 public key (32 bytes)
        encrypted_payload: Encrypted message payload
        signature: Ed25519 signature of encrypted payload (64 bytes)
        timestamp: Message timestamp
        nonce: AES-GCM nonce (12 bytes)

    """

    sender_public_key: bytes
    recipient_public_key: bytes
    encrypted_payload: bytes
    signature: bytes
    timestamp: float
    nonce: bytes

    def to_dict(self) -> dict[str, Any]:
        """Convert message to dictionary for serialization.

        Returns:
            Dictionary representation

        """
        return {
            "sender_public_key": self.sender_public_key.hex(),
            "recipient_public_key": self.recipient_public_key.hex(),
            "encrypted_payload": self.encrypted_payload.hex(),
            "signature": self.signature.hex(),
            "timestamp": self.timestamp,
            "nonce": self.nonce.hex(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SecureMessage:
        """Create message from dictionary.

        Args:
            data: Dictionary representation

        Returns:
            SecureMessage instance

        """
        return cls(
            sender_public_key=bytes.fromhex(data["sender_public_key"]),
            recipient_public_key=bytes.fromhex(data["recipient_public_key"]),
            encrypted_payload=bytes.fromhex(data["encrypted_payload"]),
            signature=bytes.fromhex(data["signature"]),
            timestamp=float(data["timestamp"]),
            nonce=bytes.fromhex(data["nonce"]),
        )


class SecureMessaging:
    """Secure messaging protocol using Ed25519 and X25519."""

    def __init__(self, key_manager: Ed25519KeyManager):
        """Initialize secure messaging.

        Args:
            key_manager: Ed25519KeyManager instance

        """
        if not CRYPTOGRAPHY_AVAILABLE:
            msg = "Cryptography library required for secure messaging"
            raise SecureMessageError(msg)

        self.key_manager = key_manager

    def _ed25519_to_x25519_private(self, ed25519_private: bytes) -> bytes:
        """Convert Ed25519 private key to X25519 private key.

        Args:
            ed25519_private: Ed25519 private key bytes (32 bytes)

        Returns:
            X25519 private key bytes (32 bytes)

        """
        # Use first 32 bytes of SHA-512 hash of Ed25519 private key
        # This follows RFC 8032 section 5.1.5 for Ed25519 to X25519 conversion
        hash_digest = hashlib.sha512(ed25519_private).digest()
        return hash_digest[:32]

    def _ed25519_to_x25519_public(self, ed25519_public: bytes) -> bytes:
        """Convert Ed25519 public key to X25519 public key (RFC 8032 Section 5.1.5).

        Args:
            ed25519_public: Ed25519 public key bytes (32 bytes)

        Returns:
            X25519 public key bytes (32 bytes)

        Note:
            This implements the proper RFC 8032 conversion algorithm:
            - Ed25519 uses Edwards curve form of Curve25519
            - X25519 uses Montgomery curve form of Curve25519
            - Conversion: u = (1+y)/(1-y) mod p where (x,y) is Edwards point, u is Montgomery coordinate
            - Ed25519 public key encodes y-coordinate with sign bit in the most significant bit

        Raises:
            SecureMessageError: If conversion fails

        """
        if len(ed25519_public) != 32:
            msg = f"Ed25519 public key must be 32 bytes, got {len(ed25519_public)}"
            raise SecureMessageError(msg)

        # RFC 8032 Section 5.1.5: Ed25519 to X25519 public key conversion
        # Ed25519 public key is the y-coordinate (255 bits) with sign bit in MSB
        # Extract y-coordinate (clear sign bit)
        y = int.from_bytes(ed25519_public, byteorder="little")
        # Clear the sign bit (bit 255)
        y = y & ((1 << 255) - 1)

        # Curve25519 prime: p = 2^255 - 19
        p = (1 << 255) - 19

        # Convert Edwards to Montgomery: u = (1+y)/(1-y) mod p
        # Compute 1+y mod p
        one_plus_y = (1 + y) % p
        # Compute 1-y mod p (handle negative)
        one_minus_y = (1 - y) % p
        if one_minus_y == 0:
            # Edge case: y = 1, which maps to infinity in Montgomery form
            # In practice, this is extremely rare (probability ~2^-255)
            # Return a special value or raise error
            msg = "Ed25519 public key maps to infinity in X25519 (y=1)"
            raise SecureMessageError(msg)

        # Compute modular inverse of (1-y) using Fermat's little theorem
        # inv = (1-y)^(p-2) mod p
        inv_one_minus_y = pow(one_minus_y, p - 2, p)

        # Compute u = (1+y) * inv(1-y) mod p
        u = (one_plus_y * inv_one_minus_y) % p

        # Encode u as 32-byte little-endian (X25519 format)
        # X25519 uses little-endian encoding
        return u.to_bytes(32, byteorder="little")

    def _derive_x25519_public_from_private(self, x25519_private: bytes) -> bytes:
        """Derive X25519 public key from X25519 private key.

        Args:
            x25519_private: X25519 private key bytes (32 bytes)

        Returns:
            X25519 public key bytes (32 bytes)

        """
        if not CRYPTOGRAPHY_AVAILABLE or x25519 is None:
            # Fallback: can't derive without cryptography library
            return x25519_private

        try:
            x25519_private_key = x25519.X25519PrivateKey.from_private_bytes(
                x25519_private
            )
            x25519_public_key = x25519_private_key.public_key()
            return x25519_public_key.public_bytes_raw()
        except Exception:
            # Fallback if derivation fails
            return x25519_private

    def _derive_shared_secret(
        self, our_private_key: bytes, peer_public_key: bytes
    ) -> bytes:
        """Derive shared secret using proper X25519 key exchange (RFC 8032).

        Args:
            our_private_key: Our X25519 private key (32 bytes)
            peer_public_key: Peer's X25519 public key (32 bytes)

        Returns:
            Shared secret (32 bytes) derived via HKDF from X25519 key exchange

        Raises:
            SecureMessageError: If key exchange fails or cryptography library unavailable

        Note:
            This method uses proper X25519 key exchange as specified in RFC 8032.
            The shared secret is derived using HKDF for additional key material derivation.

        """
        if (
            not CRYPTOGRAPHY_AVAILABLE
            or x25519 is None
            or HKDF is None
            or crypto_hashes is None
        ):
            msg = "Cryptography library required for shared secret derivation"
            raise SecureMessageError(msg)

        try:
            # Create X25519 private key object
            x25519_private = x25519.X25519PrivateKey.from_private_bytes(our_private_key)
            # Create X25519 public key object
            x25519_public = x25519.X25519PublicKey.from_public_bytes(peer_public_key)
            # Perform key exchange (RFC 7748)
            shared_secret_raw = x25519_private.exchange(x25519_public)
            # Use HKDF to derive final key material (RFC 5869)
            hkdf = HKDF(
                algorithm=crypto_hashes.SHA256(),
                length=32,
                salt=None,
                info=b"ccbt-secure-messaging",
            )
            return hkdf.derive(shared_secret_raw)
        except Exception as e:
            msg = f"X25519 key exchange failed: {e}"
            logger.exception(msg)
            raise SecureMessageError(msg) from e

    def encrypt_message(
        self, message: bytes, recipient_public_key: bytes
    ) -> SecureMessage:
        """Encrypt and sign a message.

        Args:
            message: Plaintext message bytes
            recipient_public_key: Recipient's Ed25519 public key (32 bytes)

        Returns:
            Encrypted and signed SecureMessage

        Raises:
            SecureMessageError: If encryption fails

        """
        try:
            # Get our private key using get_private_key_bytes() method
            # This method encapsulates key extraction logic
            our_private_key_bytes = self.key_manager.get_private_key_bytes()
            # For encryption, we need to derive X25519 keys (RFC 8032 Section 5.1.5)
            our_x25519_private = self._ed25519_to_x25519_private(our_private_key_bytes)
            # Convert recipient's Ed25519 public key to X25519 public key
            # This uses proper curve point conversion (Edwards → Montgomery)
            recipient_x25519_public = self._ed25519_to_x25519_public(
                recipient_public_key
            )

            # Derive shared secret using proper X25519 key exchange
            shared_secret = self._derive_shared_secret(
                our_x25519_private, recipient_x25519_public
            )

            # Generate nonce
            nonce = secrets.token_bytes(12)

            # Encrypt with AES-256-GCM
            aesgcm = AESGCM(shared_secret)
            encrypted_payload = aesgcm.encrypt(nonce, message, None)

            # Sign encrypted payload with Ed25519
            signature = self.key_manager.sign_message(encrypted_payload)

            # Get our public key
            our_public_key = self.key_manager.get_public_key_bytes()

            return SecureMessage(
                sender_public_key=our_public_key,
                recipient_public_key=recipient_public_key,
                encrypted_payload=encrypted_payload,
                signature=signature,
                timestamp=time.time(),
                nonce=nonce,
            )
        except Exception as e:
            msg = f"Failed to encrypt message: {e}"
            logger.exception(msg)
            raise SecureMessageError(msg) from e

    def decrypt_message(
        self, secure_message: SecureMessage, sender_public_key: Optional[bytes] = None
    ) -> bytes:
        """Decrypt and verify a message.

        Args:
            secure_message: Encrypted SecureMessage
            sender_public_key: Optional sender public key for verification
                (uses message's sender_public_key if None)

        Returns:
            Decrypted plaintext message

        Raises:
            SecureMessageError: If decryption or verification fails

        """
        try:
            # Verify signature
            sender_key = (
                sender_public_key
                if sender_public_key is not None
                else secure_message.sender_public_key
            )

            if not self.key_manager.verify_signature(
                secure_message.encrypted_payload,
                secure_message.signature,
                sender_key,
            ):
                msg = "Invalid message signature"
                raise SecureMessageError(msg)

            # Get our private key
            private_key, _ = self.key_manager.get_or_create_keypair()
            our_private_key_bytes = private_key.private_bytes(
                encoding=Encoding.Raw,
                format=PrivateFormat.Raw,
                encryption_algorithm=NoEncryption(),
            )
            our_x25519_private = self._ed25519_to_x25519_private(our_private_key_bytes)
            # Convert sender's Ed25519 public key to X25519 public key (RFC 8032 Section 5.1.5)
            # This uses proper curve point conversion (Edwards → Montgomery)
            sender_x25519_public = self._ed25519_to_x25519_public(
                secure_message.sender_public_key
            )

            # Derive shared secret using proper X25519 key exchange
            shared_secret = self._derive_shared_secret(
                our_x25519_private, sender_x25519_public
            )

            # Decrypt with AES-256-GCM
            aesgcm = AESGCM(shared_secret)
            return aesgcm.decrypt(
                secure_message.nonce,
                secure_message.encrypted_payload,
                None,
            )

        except Exception as e:
            msg = f"Failed to decrypt message: {e}"
            logger.exception(msg)
            raise SecureMessageError(msg) from e


@dataclass
class SecureEnvelopeV2:
    """Hardened v2 E2EE envelope with forward secrecy, AAD binding, epoch & causal DAG support."""

    version: int
    msg_id: str
    room_id: str
    seq: int
    timestamp: float
    sender_public_key: bytes
    recipient_public_key: Optional[bytes]
    ephemeral_public_key: Optional[bytes]
    cipher_suite: str
    content_type: str
    nonce: bytes
    ciphertext: bytes
    signature: bytes
    ratchet_step: int = 0
    epoch: int = 0
    parents: tuple[str, ...] = ()

    def canonical_aad(self) -> bytes:
        """Build deterministic canonical JSON AAD bound into AEAD & Ed25519 signature."""
        header: dict[str, Any] = {
            "cipher_suite": self.cipher_suite,
            "content_type": self.content_type,
            "epk": self.ephemeral_public_key.hex() if self.ephemeral_public_key else "",
            "msg_id": self.msg_id,
            "ratchet_step": self.ratchet_step,
            "recipient_pk": (
                self.recipient_public_key.hex() if self.recipient_public_key else ""
            ),
            "room_id": self.room_id,
            "sender_pk": self.sender_public_key.hex(),
            "seq": self.seq,
            "ts": round(self.timestamp, 6),
            "v": self.version,
        }
        if self.epoch > 0:
            header["epoch"] = int(self.epoch)
        if self.parents:
            header["parents"] = list(self.parents)
        return json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def signing_transcript(self) -> bytes:
        """Build domain-separated transcript signed by sender's Ed25519 identity key."""
        return b"ccbt-msg-v2:" + self.canonical_aad() + self.nonce + self.ciphertext

    def recipient_tag(self) -> str:
        """Return truncated BLAKE3 routing tag for blind relays (hides full pubkey if desired)."""
        target = self.recipient_public_key or self.room_id.encode("utf-8")
        return blake3(b"ccbt-relay-tag:" + target).hexdigest()[:32]

    def to_dict(self) -> dict[str, Any]:
        """Serialize envelope to JSON-friendly dictionary."""
        out: dict[str, Any] = {
            "v": self.version,
            "msg_id": self.msg_id,
            "room_id": self.room_id,
            "seq": self.seq,
            "ts": round(self.timestamp, 6),
            "sender_pk": self.sender_public_key.hex(),
            "recipient_pk": (
                self.recipient_public_key.hex() if self.recipient_public_key else None
            ),
            "epk": (
                self.ephemeral_public_key.hex() if self.ephemeral_public_key else None
            ),
            "cipher_suite": self.cipher_suite,
            "content_type": self.content_type,
            "nonce": self.nonce.hex(),
            "ciphertext": self.ciphertext.hex(),
            "signature": self.signature.hex(),
            "ratchet_step": self.ratchet_step,
        }
        if self.epoch > 0:
            out["epoch"] = int(self.epoch)
        if self.parents:
            out["parents"] = list(self.parents)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SecureEnvelopeV2:
        """Deserialize envelope from dictionary."""
        try:
            rpk_hex = data.get("recipient_pk")
            epk_hex = data.get("epk")
            raw_parents = data.get("parents") or ()
            parents_tuple = tuple(str(p) for p in raw_parents if p)
            return cls(
                version=int(data.get("v", 2)),
                msg_id=str(data["msg_id"]),
                room_id=str(data.get("room_id", "direct")),
                seq=int(data.get("seq", 0)),
                timestamp=float(data["ts"]),
                sender_public_key=bytes.fromhex(str(data["sender_pk"])),
                recipient_public_key=bytes.fromhex(rpk_hex) if rpk_hex else None,
                ephemeral_public_key=bytes.fromhex(epk_hex) if epk_hex else None,
                cipher_suite=str(data.get("cipher_suite", "chacha20_poly1305")),
                content_type=str(data.get("content_type", "text/plain")),
                nonce=bytes.fromhex(str(data["nonce"])),
                ciphertext=bytes.fromhex(str(data["ciphertext"])),
                signature=bytes.fromhex(str(data["signature"])),
                ratchet_step=int(data.get("ratchet_step", 0)),
                epoch=int(data.get("epoch", 0)),
                parents=parents_tuple,
            )
        except Exception as exc:
            msg = f"Malformed SecureEnvelopeV2 payload: {exc}"
            raise SecureMessageError(msg) from exc


class SenderKeyRatchetState:
    """Megolm-style forward-secret symmetric ratchet state per ``(room_id, epoch, sender)``.

    Advances ``chain_key`` in-place and immediately discards prior chain keys so that
    compromising current memory/disk state cannot decrypt earlier steps in the same epoch.
    Out-of-order skipped message keys are cached in a bounded FIFO dictionary.
    """

    MAX_SKIPPED_KEYS = 512
    MAX_SKIP_AHEAD = 2048

    def __init__(
        self,
        *,
        chain_key: bytes,
        next_step: int = 0,
        seed_export_only: Optional[bytes] = None,
        skipped_keys: Optional[OrderedDict[int, bytes]] = None,
    ) -> None:
        """Initialize forward-secret Sender Key ratchet state."""
        if len(chain_key) != 32:
            msg = "Ratchet chain_key must be 32 bytes"
            raise SecureMessageError(msg)
        self.chain_key = chain_key
        self.next_step = int(next_step)
        # Optional initial seed retained ONLY prior to first ratcheted send if caller shares
        # initial Sender Key with newly invited peers in epoch; cleared on explicit seal.
        self.initial_seed = seed_export_only
        self.skipped_keys: OrderedDict[int, bytes] = (
            skipped_keys if skipped_keys is not None else OrderedDict()
        )

    @classmethod
    def from_sender_seed(cls, sender_seed: bytes) -> SenderKeyRatchetState:
        """Initialize ratchet chain root from a 32-byte Sender Key seed."""
        if len(sender_seed) != 32:
            msg = "Sender Key seed must be 32 bytes"
            raise SecureMessageError(msg)
        root_chain = blake3(b"ccbt-ratchet-root", key=sender_seed).digest()
        return cls(
            chain_key=root_chain,
            next_step=0,
            seed_export_only=sender_seed,
        )

    def derive_next_send_key(self) -> tuple[int, bytes]:
        """Advance local outbound ratchet by 1 step and erase the previous chain_key."""
        step = self.next_step
        msg_key = blake3(
            f"ccbt-ratchet-msg:{step}".encode(), key=self.chain_key
        ).digest()
        self.chain_key = blake3(b"ccbt-ratchet-advance", key=self.chain_key).digest()
        self.next_step = step + 1
        return step, msg_key

    def consume_step_key(self, step: int) -> bytes:
        """Consume message key for ``step``, advancing chain and caching skipped steps."""
        if step < 0:
            msg = f"Negative ratchet_step: {step}"
            raise SecureMessageError(msg)

        if step in self.skipped_keys:
            return self.skipped_keys.pop(step)

        if step < self.next_step:
            msg = (
                f"Ratchet step {step} already consumed and erased for forward secrecy "
                f"(next_step={self.next_step})"
            )
            raise SecureMessageError(msg)

        delta = step - self.next_step
        if delta > self.MAX_SKIP_AHEAD:
            msg = f"Ratchet step jump {delta} exceeds MAX_SKIP_AHEAD ({self.MAX_SKIP_AHEAD})"
            raise SecureMessageError(msg)

        while self.next_step < step:
            cur = self.next_step
            skipped_mk = blake3(
                f"ccbt-ratchet-msg:{cur}".encode(), key=self.chain_key
            ).digest()
            self.skipped_keys[cur] = skipped_mk
            while len(self.skipped_keys) > self.MAX_SKIPPED_KEYS:
                self.skipped_keys.popitem(last=False)
            self.chain_key = blake3(
                b"ccbt-ratchet-advance", key=self.chain_key
            ).digest()
            self.next_step = cur + 1

        # Now self.next_step == step
        target_mk = blake3(
            f"ccbt-ratchet-msg:{step}".encode(), key=self.chain_key
        ).digest()
        self.chain_key = blake3(b"ccbt-ratchet-advance", key=self.chain_key).digest()
        self.next_step = step + 1
        return target_mk

    def erase_initial_seed(self) -> None:
        """Purge initial seed so past steps 0..next_step-1 are strictly unrecoverable."""
        self.initial_seed = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize current forward-ratcheted state for encrypted local persistence."""
        return {
            "chain_key": self.chain_key.hex(),
            "next_step": self.next_step,
            "initial_seed": self.initial_seed.hex() if self.initial_seed else None,
            "skipped_keys": {str(k): v.hex() for k, v in self.skipped_keys.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SenderKeyRatchetState:
        """Restore ratchet state from dictionary."""
        skipped: OrderedDict[int, bytes] = OrderedDict()
        for k_str, v_hex in (data.get("skipped_keys") or {}).items():
            skipped[int(k_str)] = bytes.fromhex(str(v_hex))
        seed_hex = data.get("initial_seed")
        return cls(
            chain_key=bytes.fromhex(str(data["chain_key"])),
            next_step=int(data.get("next_step", 0)),
            seed_export_only=bytes.fromhex(seed_hex) if seed_hex else None,
            skipped_keys=skipped,
        )


class MessengerCryptoV2:
    """Hardened v2 P2P messenger cryptography engine.

    Features:
    - Proper RFC 8032 scalar clamping for Ed25519 -> X25519 conversion.
    - Per-envelope ephemeral X25519 ECDH + static X25519 ECDH hybrid key agreement
      (forward secrecy against future identity key compromise).
    - BLAKE3 symmetric chain ratchet per peer session with out-of-order step derivation.
    - Multi-peer Workspace Room Sender Keys (32-byte symmetric room keys distributed
      1:1 over E2EE envelopes, with every room message signed by sender's Ed25519 key).
    - Full-header canonical AAD binding + ChaCha20-Poly1305 / AES-256-GCM AEAD.
    - Bounded replay protection window over ``msg_id``.
    """

    MAX_REPLAY_CACHE = 8192

    def __init__(
        self,
        key_manager: Ed25519KeyManager,
        *,
        cipher_suite: str = "chacha20_poly1305",
        enable_forward_secrecy: bool = True,
    ) -> None:
        """Initialize MessengerCryptoV2 engine."""
        if not CRYPTOGRAPHY_AVAILABLE:
            msg = "Cryptography library required for MessengerCryptoV2"
            raise SecureMessageError(msg)
        if cipher_suite not in {"chacha20_poly1305", "aes_256_gcm"}:
            msg = f"Unsupported cipher_suite: {cipher_suite}"
            raise SecureMessageError(msg)

        self.key_manager = key_manager
        self.cipher_suite = cipher_suite
        self.enable_forward_secrecy = enable_forward_secrecy
        self._v1_helper = SecureMessaging(key_manager)
        self._send_seq: dict[str, int] = {}
        self._send_ratchet_roots: dict[str, bytes] = {}
        self._recv_ratchet_roots: dict[str, bytes] = {}
        # Legacy compatibility map: room_id -> {sender_pk_hex: 32-byte initial seed}
        self._room_sender_keys: dict[str, dict[str, bytes]] = {}
        # Epoch-rotated forward-secret ratchets: (room_id, epoch, sender_pk_hex) -> SenderKeyRatchetState
        self._room_ratchets: dict[tuple[str, int, str], SenderKeyRatchetState] = {}
        self._room_epochs: dict[str, int] = {}
        self._room_epoch_secrets: dict[tuple[str, int], bytes] = {}
        self._seen_msg_ids: OrderedDict[str, float] = OrderedDict()

    @staticmethod
    def clamp_x25519_scalar(raw_32: bytes) -> bytes:
        """Apply RFC 7748 / RFC 8032 scalar clamping to 32-byte SHA-512 prefix."""
        arr = bytearray(raw_32[:32])
        arr[0] &= 248
        arr[31] &= 127
        arr[31] |= 64
        return bytes(arr)

    def _our_x25519_private_clamped(self) -> bytes:
        ed_priv = self.key_manager.get_private_key_bytes()
        digest = hashlib.sha512(ed_priv).digest()[:32]
        return self.clamp_x25519_scalar(digest)

    def _ed25519_pub_to_x25519(self, ed_pub: bytes) -> bytes:
        return self._v1_helper._ed25519_to_x25519_public(ed_pub)  # noqa: SLF001

    @staticmethod
    def _derive_ratchet_step_key(base_secret: bytes, step: int) -> bytes:
        """Derive deterministic forward-ratcheted message key for ``step`` (unbounded beyond 4096)."""
        if step < 0 or step > 10_000_000:
            msg = f"Invalid ratchet_step: {step}"
            raise SecureMessageError(msg)
        chain = blake3(b"ccbt-ratchet-root", key=base_secret).digest()
        for _ in range(step):
            chain = blake3(b"ccbt-ratchet-advance", key=chain).digest()
        return blake3(f"ccbt-ratchet-msg:{step}".encode(), key=chain).digest()

    @staticmethod
    def _aead_encrypt(
        key: bytes, nonce: bytes, plaintext: bytes, aad: bytes, cipher_suite: str
    ) -> bytes:
        if cipher_suite == "chacha20_poly1305":
            return ChaCha20Poly1305(key).encrypt(nonce, plaintext, aad)
        return AESGCM(key).encrypt(nonce, plaintext, aad)

    @staticmethod
    def _aead_decrypt(
        key: bytes, nonce: bytes, ciphertext: bytes, aad: bytes, cipher_suite: str
    ) -> bytes:
        if cipher_suite == "chacha20_poly1305":
            return ChaCha20Poly1305(key).decrypt(nonce, ciphertext, aad)
        return AESGCM(key).decrypt(nonce, ciphertext, aad)

    def _record_and_check_replay(self, msg_id: str) -> None:
        if msg_id in self._seen_msg_ids:
            msg = f"Replay detected for envelope msg_id={msg_id}"
            raise SecureMessageError(msg)
        self._seen_msg_ids[msg_id] = time.time()
        while len(self._seen_msg_ids) > self.MAX_REPLAY_CACHE:
            self._seen_msg_ids.popitem(last=False)

    # -------------------------------------------------------- Sender Keys & Epochs (Rooms)
    def get_room_epoch(self, room_id: str) -> int:
        """Return active cryptographic epoch for ``room_id`` (default 0)."""
        return int(self._room_epochs.get(room_id, 0))

    def set_room_epoch_secret(
        self, room_id: str, epoch: int, epoch_secret: bytes
    ) -> None:
        """Install shared 32-byte ``epoch_secret`` and advance current epoch if newer."""
        if len(epoch_secret) != 32:
            msg = "Room epoch_secret must be 32 bytes"
            raise SecureMessageError(msg)
        ep = int(epoch)
        self._room_epoch_secrets[(room_id, ep)] = epoch_secret
        if ep >= self.get_room_epoch(room_id):
            self._room_epochs[room_id] = ep

    def get_or_create_epoch_secret(
        self, room_id: str, epoch: Optional[int] = None
    ) -> bytes:
        """Return or initialize 32-byte ``epoch_secret`` for ``(room_id, epoch)``."""
        ep = self.get_room_epoch(room_id) if epoch is None else int(epoch)
        key = (room_id, ep)
        if key not in self._room_epoch_secrets:
            self._room_epoch_secrets[key] = secrets.token_bytes(32)
            if ep > self.get_room_epoch(room_id):
                self._room_epochs[room_id] = ep
        return self._room_epoch_secrets[key]

    def derive_blind_room_tag(self, room_id: str, epoch: Optional[int] = None) -> str:
        """Derive blinded relay mailbox tag hiding ``room_id`` from relays and ex-members."""
        ep = self.get_room_epoch(room_id) if epoch is None else int(epoch)
        secret = self._room_epoch_secrets.get((room_id, ep))
        if secret is not None:
            return blake3(
                f"ccbt-blind-room-tag-v2:{room_id}:{ep}".encode(),
                key=secret,
            ).hexdigest()[:32]
        return blake3(b"ccbt-relay-tag:" + room_id.encode("utf-8")).hexdigest()[:32]

    def rotate_room_epoch(
        self,
        room_id: str,
        *,
        new_epoch: Optional[int] = None,
        epoch_secret: Optional[bytes] = None,
    ) -> tuple[int, bytes, bytes]:
        """Advance room to ``new_epoch`` with fresh ``epoch_secret`` and fresh own Sender Key."""
        ep = (
            int(new_epoch)
            if new_epoch is not None
            else (self.get_room_epoch(room_id) + 1)
        )
        secret = epoch_secret if epoch_secret is not None else secrets.token_bytes(32)
        self.set_room_epoch_secret(room_id, ep, secret)
        own_seed = secrets.token_bytes(32)
        our_pk_hex = self.key_manager.get_public_key_bytes().hex()
        self._room_ratchets[(room_id, ep, our_pk_hex)] = (
            SenderKeyRatchetState.from_sender_seed(own_seed)
        )
        self._room_sender_keys.setdefault(room_id, {})[our_pk_hex] = own_seed
        return ep, secret, own_seed

    def get_or_create_own_sender_key(
        self, room_id: str, epoch: Optional[int] = None
    ) -> bytes:
        """Return or generate local 32-byte initial Sender Key seed for ``(room_id, epoch)``."""
        ep = self.get_room_epoch(room_id) if epoch is None else int(epoch)
        our_pk_hex = self.key_manager.get_public_key_bytes().hex()
        rkey = (room_id, ep, our_pk_hex)
        state = self._room_ratchets.get(rkey)
        if state is not None and state.initial_seed is not None:
            return state.initial_seed

        room_map = self._room_sender_keys.setdefault(room_id, {})
        if ep == 0 and our_pk_hex in room_map and state is None:
            seed = room_map[our_pk_hex]
        else:
            seed = secrets.token_bytes(32)
            room_map[our_pk_hex] = seed
        if state is None:
            self._room_ratchets[rkey] = SenderKeyRatchetState.from_sender_seed(seed)
        return seed

    def seal_own_sender_seed(self, room_id: str, epoch: Optional[int] = None) -> None:
        """Erase initial Sender Key seed in memory so consumed steps are unrecoverable."""
        ep = self.get_room_epoch(room_id) if epoch is None else int(epoch)
        our_pk_hex = self.key_manager.get_public_key_bytes().hex()
        state = self._room_ratchets.get((room_id, ep, our_pk_hex))
        if state is not None:
            state.erase_initial_seed()
        if room_id in self._room_sender_keys:
            self._room_sender_keys[room_id].pop(our_pk_hex, None)

    def register_peer_sender_key(
        self,
        room_id: str,
        sender_public_key: bytes,
        sender_key: bytes,
        *,
        epoch: Optional[int] = None,
    ) -> None:
        """Register a room member's 32-byte Sender Key seed for ``(room_id, epoch)``."""
        if len(sender_key) != 32:
            msg = "Sender Key must be 32 bytes"
            raise SecureMessageError(msg)
        ep = self.get_room_epoch(room_id) if epoch is None else int(epoch)
        pk_hex = sender_public_key.hex().lower()
        self._room_sender_keys.setdefault(room_id, {})[pk_hex] = sender_key
        rkey = (room_id, ep, pk_hex)
        # Do not reset an already-advanced ratchet unless seed changed or new epoch
        existing = self._room_ratchets.get(rkey)
        if existing is None or (
            existing.initial_seed is not None and existing.initial_seed != sender_key
        ):
            self._room_ratchets[rkey] = SenderKeyRatchetState.from_sender_seed(
                sender_key
            )

    def export_sender_keys(self) -> dict[str, Any]:
        """Export room sender keys, epochs, and forward-ratcheted state for encrypted persistence."""
        legacy = {
            room_id: {pk: sk.hex() for pk, sk in members.items()}
            for room_id, members in self._room_sender_keys.items()
        }
        ratchets = {
            f"{rid}|{ep}|{pk}": st.to_dict()
            for (rid, ep, pk), st in self._room_ratchets.items()
        }
        epochs = {rid: int(ep) for rid, ep in self._room_epochs.items()}
        epoch_secrets = {
            f"{rid}|{ep}": sec.hex()
            for (rid, ep), sec in self._room_epoch_secrets.items()
        }
        return {
            **legacy,
            "__v2_ratchets__": ratchets,
            "__v2_epochs__": epochs,
            "__v2_epoch_secrets__": epoch_secrets,
        }

    def import_sender_keys(self, data: dict[str, Any]) -> None:
        """Import persisted room sender keys and v2 forward-ratcheted epoch state."""
        for room_id, members in data.items():
            if room_id.startswith("__v2_"):
                continue
            if not isinstance(members, dict):
                continue
            target = self._room_sender_keys.setdefault(room_id, {})
            for pk_hex, sk_hex in members.items():
                if isinstance(sk_hex, str) and len(sk_hex) == 64:
                    seed = bytes.fromhex(sk_hex)
                    target[pk_hex.lower()] = seed
                    rkey = (room_id, 0, pk_hex.lower())
                    if rkey not in self._room_ratchets:
                        self._room_ratchets[rkey] = (
                            SenderKeyRatchetState.from_sender_seed(seed)
                        )

        epochs = data.get("__v2_epochs__")
        if isinstance(epochs, dict):
            for rid, ep in epochs.items():
                self._room_epochs[str(rid)] = int(ep)

        epoch_secrets = data.get("__v2_epoch_secrets__")
        if isinstance(epoch_secrets, dict):
            for composite, sec_hex in epoch_secrets.items():
                parts = str(composite).rsplit("|", 1)
                if len(parts) == 2 and len(str(sec_hex)) == 64:
                    self._room_epoch_secrets[(parts[0], int(parts[1]))] = bytes.fromhex(
                        str(sec_hex)
                    )

        ratchets = data.get("__v2_ratchets__")
        if isinstance(ratchets, dict):
            for composite, st_dict in ratchets.items():
                parts = str(composite).rsplit("|", 2)
                if len(parts) == 3 and isinstance(st_dict, dict):
                    self._room_ratchets[(parts[0], int(parts[1]), parts[2].lower())] = (
                        SenderKeyRatchetState.from_dict(st_dict)
                    )

    # -------------------------------------------------------- 1:1 Direct Envelopes
    def encrypt_direct_envelope(
        self,
        plaintext: bytes,
        recipient_public_key: bytes,
        *,
        room_id: str = "direct",
        content_type: str = "application/json",
        cipher_suite: Optional[str] = None,
    ) -> SecureEnvelopeV2:
        """Encrypt and sign a 1:1 envelope with ephemeral X25519 + chain ratchet."""
        suite = cipher_suite or self.cipher_suite
        our_pk = self.key_manager.get_public_key_bytes()
        our_x_priv = x25519.X25519PrivateKey.from_private_bytes(
            self._our_x25519_private_clamped()
        )
        peer_x_pub = x25519.X25519PublicKey.from_public_bytes(
            self._ed25519_pub_to_x25519(recipient_public_key)
        )
        static_ss = our_x_priv.exchange(peer_x_pub)

        epk_bytes: Optional[bytes] = None
        if self.enable_forward_secrecy:
            esk = x25519.X25519PrivateKey.generate()
            epk_bytes = esk.public_key().public_bytes_raw()
            eph_ss = esk.exchange(peer_x_pub)
            ikm = eph_ss + static_ss
        else:
            ikm = static_ss

        peer_hex = recipient_public_key.hex()
        seq = self._send_seq.get(peer_hex, 0) + 1
        self._send_seq[peer_hex] = seq
        ratchet_step = seq if self.enable_forward_secrecy else 0

        base_key = HKDF(
            algorithm=crypto_hashes.SHA256(),
            length=32,
            salt=our_pk + recipient_public_key,
            info=b"ccbt-msg-v2-direct",
        ).derive(ikm)
        msg_key = (
            self._derive_ratchet_step_key(base_key, ratchet_step)
            if ratchet_step > 0
            else base_key
        )

        nonce = secrets.token_bytes(12)
        env = SecureEnvelopeV2(
            version=2,
            msg_id=uuid.uuid4().hex,
            room_id=room_id,
            seq=seq,
            timestamp=time.time(),
            sender_public_key=our_pk,
            recipient_public_key=recipient_public_key,
            ephemeral_public_key=epk_bytes,
            cipher_suite=suite,
            content_type=content_type,
            nonce=nonce,
            ciphertext=b"",
            signature=b"",
            ratchet_step=ratchet_step,
        )
        aad = env.canonical_aad()
        env.ciphertext = self._aead_encrypt(msg_key, nonce, plaintext, aad, suite)
        env.signature = self.key_manager.sign_message(env.signing_transcript())
        return env

    def decrypt_direct_envelope(
        self,
        envelope: SecureEnvelopeV2,
        *,
        check_replay: bool = True,
    ) -> bytes:
        """Verify Ed25519 signature, AAD, replay status, and decrypt 1:1 envelope."""
        our_pk = self.key_manager.get_public_key_bytes()
        if (
            envelope.recipient_public_key is not None
            and envelope.recipient_public_key != our_pk
        ):
            msg = "Envelope recipient_public_key does not match local identity"
            raise SecureMessageError(msg)

        if not self.key_manager.verify_signature(
            envelope.signing_transcript(),
            envelope.signature,
            envelope.sender_public_key,
        ):
            msg = "Invalid Ed25519 signature on SecureEnvelopeV2"
            raise SecureMessageError(msg)

        if check_replay:
            self._record_and_check_replay(envelope.msg_id)

        try:
            our_x_priv = x25519.X25519PrivateKey.from_private_bytes(
                self._our_x25519_private_clamped()
            )
            sender_x_pub = x25519.X25519PublicKey.from_public_bytes(
                self._ed25519_pub_to_x25519(envelope.sender_public_key)
            )
            static_ss = our_x_priv.exchange(sender_x_pub)

            if envelope.ephemeral_public_key is not None:
                eph_pub = x25519.X25519PublicKey.from_public_bytes(
                    envelope.ephemeral_public_key
                )
                eph_ss = our_x_priv.exchange(eph_pub)
                ikm = eph_ss + static_ss
            else:
                ikm = static_ss

            rcpt_pk = envelope.recipient_public_key or our_pk
            base_key = HKDF(
                algorithm=crypto_hashes.SHA256(),
                length=32,
                salt=envelope.sender_public_key + rcpt_pk,
                info=b"ccbt-msg-v2-direct",
            ).derive(ikm)
            msg_key = (
                self._derive_ratchet_step_key(base_key, envelope.ratchet_step)
                if envelope.ratchet_step > 0
                else base_key
            )
            return self._aead_decrypt(
                msg_key,
                envelope.nonce,
                envelope.ciphertext,
                envelope.canonical_aad(),
                envelope.cipher_suite,
            )
        except SecureMessageError:
            raise
        except Exception as exc:
            msg = f"AEAD decryption failed for envelope {envelope.msg_id}: {exc}"
            raise SecureMessageError(msg) from exc

    # -------------------------------------------------------- Room Envelopes
    def encrypt_room_envelope(
        self,
        plaintext: bytes,
        room_id: str,
        *,
        epoch: Optional[int] = None,
        parents: tuple[str, ...] = (),
        content_type: str = "application/json",
        cipher_suite: Optional[str] = None,
    ) -> SecureEnvelopeV2:
        """Encrypt and sign a multi-peer room message advancing local forward-secret ratchet."""
        suite = cipher_suite or self.cipher_suite
        ep = self.get_room_epoch(room_id) if epoch is None else int(epoch)
        our_pk = self.key_manager.get_public_key_bytes()
        our_pk_hex = our_pk.hex().lower()

        rkey = (room_id, ep, our_pk_hex)
        if rkey not in self._room_ratchets:
            self.get_or_create_own_sender_key(room_id, epoch=ep)

        ratchet_state = self._room_ratchets[rkey]
        if self.enable_forward_secrecy:
            ratchet_step, msg_key = ratchet_state.derive_next_send_key()
            seq = ratchet_step + 1
        else:
            seed = self.get_or_create_own_sender_key(room_id, epoch=ep)
            seq_key = f"room:{room_id}:{ep}"
            seq = self._send_seq.get(seq_key, 0) + 1
            self._send_seq[seq_key] = seq
            ratchet_step = 0
            msg_key = self._derive_ratchet_step_key(seed, 0)

        nonce = secrets.token_bytes(12)
        env = SecureEnvelopeV2(
            version=2,
            msg_id=uuid.uuid4().hex,
            room_id=room_id,
            seq=seq,
            timestamp=time.time(),
            sender_public_key=our_pk,
            recipient_public_key=None,
            ephemeral_public_key=None,
            cipher_suite=suite,
            content_type=content_type,
            nonce=nonce,
            ciphertext=b"",
            signature=b"",
            ratchet_step=ratchet_step,
            epoch=ep,
            parents=tuple(str(p) for p in parents if p),
        )
        aad = env.canonical_aad()
        env.ciphertext = self._aead_encrypt(msg_key, nonce, plaintext, aad, suite)
        env.signature = self.key_manager.sign_message(env.signing_transcript())
        return env

    def decrypt_room_envelope(
        self,
        envelope: SecureEnvelopeV2,
        *,
        check_replay: bool = True,
        fallback_sender_seed: Optional[bytes] = None,
    ) -> bytes:
        """Verify Ed25519 signature and decrypt room envelope via forward-ratcheted Sender Key."""
        if not self.key_manager.verify_signature(
            envelope.signing_transcript(),
            envelope.signature,
            envelope.sender_public_key,
        ):
            msg = "Invalid Ed25519 signature on room SecureEnvelopeV2"
            raise SecureMessageError(msg)

        sender_hex = envelope.sender_public_key.hex().lower()
        ep = int(envelope.epoch)
        rkey = (envelope.room_id, ep, sender_hex)
        ratchet_state = self._room_ratchets.get(rkey)

        if ratchet_state is None:
            legacy_seed = (
                self._room_sender_keys.get(envelope.room_id, {}).get(sender_hex)
                if ep == 0
                else None
            )
            seed_to_use = legacy_seed or fallback_sender_seed
            if seed_to_use is not None:
                ratchet_state = SenderKeyRatchetState.from_sender_seed(seed_to_use)
                self._room_ratchets[rkey] = ratchet_state

        if ratchet_state is None:
            msg = (
                f"Missing Sender Key for peer {sender_hex[:16]} "
                f"in room {envelope.room_id} (epoch={ep})"
            )
            raise SecureMessageError(msg)

        if check_replay:
            self._record_and_check_replay(envelope.msg_id)

        try:
            if not self.enable_forward_secrecy and envelope.ratchet_step == 0:
                seed = ratchet_state.initial_seed
                if seed is not None:
                    msg_key = self._derive_ratchet_step_key(seed, 0)
                else:
                    msg_key = ratchet_state.consume_step_key(0)
            else:
                msg_key = ratchet_state.consume_step_key(envelope.ratchet_step)

            return self._aead_decrypt(
                msg_key,
                envelope.nonce,
                envelope.ciphertext,
                envelope.canonical_aad(),
                envelope.cipher_suite,
            )
        except SecureMessageError:
            raise
        except Exception as exc:
            msg = f"Room AEAD decryption failed for {envelope.msg_id}: {exc}"
            raise SecureMessageError(msg) from exc
