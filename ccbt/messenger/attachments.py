"""Encrypted attachment staging and retrieval over Inline E2EE, XET CAS, or IPFS."""

from __future__ import annotations

import base64
import mimetypes
import secrets
from pathlib import Path  # noqa: TC003
from typing import TYPE_CHECKING, Any, Optional

from blake3 import blake3
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305

from ccbt.storage.xet_chunking import GearhashChunker
from ccbt.storage.xet_hashing import XetHasher
from ccbt.storage.xet_xorb import Xorb

if TYPE_CHECKING:
    from ccbt.protocols.ipfs import IPFSProtocol
    from ccbt.storage.xet_magic import XetMagicProfile


class AttachmentError(Exception):
    """Raised when staging, encrypting, fetching, or verifying an attachment fails."""


class AttachmentManager:
    """Stages and materializes E2EE attachments across Inline, XET CAS, and IPFS.

    Security invariant:
    When ``encrypt_attachments`` is enabled (the default), files are ALWAYS encrypted
    client-side with a fresh random 256-bit Content Encryption Key (CEK) BEFORE any
    bytes are chunked into XET CAS XORBs or pinned to IPFS. Neither CAS peers, IPFS
    gateways, nor relays ever see plaintext attachment bytes or hashes of plaintext.
    """

    def __init__(
        self,
        cas_dir: Path,
        *,
        ipfs_protocol: Optional[IPFSProtocol] = None,
        cipher_suite: str = "chacha20_poly1305",
        auto_pin_ipfs: bool = True,
    ) -> None:
        """Initialize AttachmentManager."""
        self.cas_dir = cas_dir
        self.cas_dir.mkdir(parents=True, exist_ok=True)
        self.ipfs_protocol = ipfs_protocol
        self.cipher_suite = cipher_suite
        self.auto_pin_ipfs = auto_pin_ipfs

    def _encrypt_cek(
        self, plaintext: bytes, *, suite: str
    ) -> tuple[bytes, bytes, bytes]:
        cek = secrets.token_bytes(32)
        nonce = secrets.token_bytes(12)
        aad = b"ccbt-attachment-v2"
        if suite == "aes_256_gcm":
            ct = AESGCM(cek).encrypt(nonce, plaintext, aad)
        else:
            ct = ChaCha20Poly1305(cek).encrypt(nonce, plaintext, aad)
        return ct, cek, nonce

    @staticmethod
    def _decrypt_cek(
        ciphertext: bytes, *, cek: bytes, nonce: bytes, suite: str
    ) -> bytes:
        aad = b"ccbt-attachment-v2"
        if suite == "aes_256_gcm":
            return AESGCM(cek).decrypt(nonce, ciphertext, aad)
        return ChaCha20Poly1305(cek).decrypt(nonce, ciphertext, aad)

    async def stage_attachment(
        self,
        file_path: Path,
        *,
        transport: str = "auto",
        encrypt: bool = True,
        inline_max_bytes: int = 32768,
        max_size_mb: int = 1024,
        magic_profile: Optional[XetMagicProfile] = None,
    ) -> dict[str, Any]:
        """Encrypt and stage ``file_path`` via Inline, XET CAS, or IPFS.

        Returns an attachment descriptor safe to embed inside an E2EE envelope.
        """
        resolved = file_path.expanduser().resolve()
        if not resolved.exists() or not resolved.is_file():
            msg = f"Attachment file not found: {resolved}"
            raise AttachmentError(msg)

        raw = resolved.read_bytes()
        max_bytes = max_size_mb * 1024 * 1024
        if len(raw) > max_bytes:
            msg = (
                f"Attachment size ({len(raw)} bytes) exceeds max_attachment_size_mb "
                f"({max_size_mb} MiB)"
            )
            raise AttachmentError(msg)

        plain_digest = blake3(raw).hexdigest()
        mime_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        suite = self.cipher_suite

        if encrypt:
            wire_bytes, cek, nonce = self._encrypt_cek(raw, suite=suite)
            cek_hex: Optional[str] = cek.hex()
            nonce_hex: Optional[str] = nonce.hex()
        else:
            wire_bytes = raw
            cek_hex = None
            nonce_hex = None

        chosen = transport
        if chosen == "auto":
            if len(wire_bytes) <= inline_max_bytes:
                chosen = "inline"
            elif self.ipfs_protocol is not None and self.ipfs_protocol.is_operational():
                chosen = "ipfs"
            else:
                chosen = "xet_cas"

        descriptor: dict[str, Any] = {
            "name": resolved.name,
            "mime": mime_type,
            "size": len(raw),
            "wire_size": len(wire_bytes),
            "blake3_plain": plain_digest,
            "blake3_wire": blake3(wire_bytes).hexdigest(),
            "encrypted": encrypt,
            "cipher_suite": suite if encrypt else "none",
            "cek_hex": cek_hex,
            "nonce_hex": nonce_hex,
            "transport": chosen,
        }

        if chosen == "inline":
            descriptor["inline_b64"] = base64.b64encode(wire_bytes).decode("ascii")
            return descriptor

        if chosen == "ipfs" and self.ipfs_protocol is not None:
            cid = await self.ipfs_protocol.add_content(
                wire_bytes, pin=self.auto_pin_ipfs
            )
            descriptor["cid"] = cid
            return descriptor

        # Default / fallback: XET Content-Addressable Storage (Gearhash + Xorb)
        descriptor["transport"] = "xet_cas"
        chunker = GearhashChunker(magic_profile=magic_profile)
        chunks = chunker.chunk_buffer(wire_bytes) if wire_bytes else [b""]
        xorb = Xorb()
        chunk_hashes_hex: list[str] = []
        for chunk in chunks:
            ch = XetHasher.compute_chunk_hash(chunk, magic_profile=magic_profile)
            xorb.add_chunk(ch, chunk)
            chunk_hashes_hex.append(ch.hex())

        serialized_xorb = xorb.serialize(compress=True, magic_profile=magic_profile)
        xorb_hash = xorb.get_xorb_hash(magic_profile=magic_profile).hex()
        xorb_file = self.cas_dir / f"{xorb_hash}.xorb"
        xorb_file.write_bytes(serialized_xorb)

        descriptor["xorb_hash"] = xorb_hash
        descriptor["chunk_hashes"] = chunk_hashes_hex
        descriptor["magic_profile_id"] = (
            magic_profile.profile_id if magic_profile is not None else "hf"
        )
        return descriptor

    async def materialize_attachment(
        self,
        descriptor: dict[str, Any],
        output_path: Path,
        *,
        magic_profile: Optional[XetMagicProfile] = None,
    ) -> Path:
        """Fetch, decrypt, integrity-verify, and write an attachment to ``output_path``."""
        transport = str(descriptor.get("transport", "inline"))
        wire_bytes: Optional[bytes] = None

        if transport == "inline" or "inline_b64" in descriptor:
            wire_bytes = base64.b64decode(str(descriptor["inline_b64"]))
        elif transport == "ipfs":
            cid = str(descriptor.get("cid", ""))
            if not cid or self.ipfs_protocol is None:
                msg = (
                    f"Cannot fetch IPFS attachment CID={cid}: IPFS protocol unavailable"
                )
                raise AttachmentError(msg)
            wire_bytes = await self.ipfs_protocol.get_content(cid)
            if wire_bytes is None:
                msg = f"IPFS attachment CID not found: {cid}"
                raise AttachmentError(msg)
            if self.auto_pin_ipfs:
                await self.ipfs_protocol.pin_content(cid)
        elif transport == "xet_cas":
            xorb_hash = str(descriptor.get("xorb_hash", ""))
            xorb_file = self.cas_dir / f"{xorb_hash}.xorb"
            if not xorb_file.exists():
                msg = f"XET CAS xorb {xorb_hash} not yet available in local CAS"
                raise AttachmentError(msg)
            xorb = Xorb.deserialize(xorb_file.read_bytes(), magic_profile=magic_profile)
            wire_bytes = b"".join(chunk_data for _h, chunk_data in xorb.chunks)
        else:
            msg = f"Unsupported attachment transport: {transport}"
            raise AttachmentError(msg)

        expected_wire = descriptor.get("blake3_wire")
        if expected_wire and blake3(wire_bytes).hexdigest() != expected_wire:
            msg = "Attachment wire ciphertext integrity check failed (BLAKE3 mismatch)"
            raise AttachmentError(msg)

        if descriptor.get("encrypted", True):
            cek_hex = descriptor.get("cek_hex")
            nonce_hex = descriptor.get("nonce_hex")
            if not cek_hex or not nonce_hex:
                msg = "Encrypted attachment missing CEK or nonce"
                raise AttachmentError(msg)
            try:
                plaintext = self._decrypt_cek(
                    wire_bytes,
                    cek=bytes.fromhex(str(cek_hex)),
                    nonce=bytes.fromhex(str(nonce_hex)),
                    suite=str(descriptor.get("cipher_suite", "chacha20_poly1305")),
                )
            except Exception as exc:
                msg = f"Attachment CEK decryption failed: {exc}"
                raise AttachmentError(msg) from exc
        else:
            plaintext = wire_bytes

        expected_plain = descriptor.get("blake3_plain")
        if expected_plain and blake3(plaintext).hexdigest() != expected_plain:
            msg = "Attachment plaintext BLAKE3 verification failed"
            raise AttachmentError(msg)

        target = output_path.expanduser().resolve()
        if target.exists() and target.is_dir():
            target = target / str(descriptor.get("name", "attachment.bin"))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".part")
        tmp.write_bytes(plaintext)
        tmp.replace(target)
        return target
