"""Hugging Face XET magic constants and user-configurable custom magic profiles.

Provides:
1. Canonical Hugging Face ``xet-core`` v2 magic constants (``HF_SHARD_HEADER_TAG``,
   ``HF_XORB_CHUNK_VERSION``, BLAKE3 domain keys) for 100% Hub / ``hf_xet``
   interoperability.
2. User-configurable custom magic profiles (``custom_header`` and ``custom_keyed``)
   allowing users to isolate private file sharing via custom 32-byte shard header
   magic, custom XORB chunk version bytes, zero-knowledge handshake proofs, and
   optional keyed BLAKE3 + Gearhash table permutation.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union

try:
    import blake3
except ImportError:  # pragma: no cover
    blake3 = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Canonical upstream Hugging Face xet-core MDB shard 32-byte magic header tag
# ("HFRepoMetaData\0" + 17-byte binary corruption-detection sentinel).
HF_SHARD_HEADER_TAG = b"HFRepoMetaData" + bytes(
    [
        0,
        85,
        105,
        103,
        69,
        106,
        123,
        129,
        87,
        131,
        165,
        189,
        217,
        92,
        205,
        209,
        74,
        169,
    ]
)
HF_SHARD_HEADER_HEX = HF_SHARD_HEADER_TAG.hex()
HF_XORB_CHUNK_VERSION = 0
HF_SUITE_V2 = "xet-blake3-gearhash-lz4:v2"

# Canonical upstream Hugging Face xet-core BLAKE3 32-byte domain keys
HF_DATA_KEY = bytes(
    [
        102,
        151,
        245,
        119,
        91,
        149,
        80,
        222,
        49,
        53,
        203,
        172,
        165,
        151,
        24,
        28,
        157,
        228,
        33,
        16,
        155,
        235,
        43,
        88,
        180,
        208,
        176,
        75,
        147,
        173,
        242,
        41,
    ]
)
HF_INTERNAL_NODE_KEY = bytes(
    [
        1,
        126,
        197,
        199,
        165,
        71,
        41,
        150,
        253,
        148,
        102,
        102,
        180,
        138,
        2,
        230,
        93,
        221,
        83,
        111,
        55,
        199,
        109,
        210,
        248,
        99,
        82,
        230,
        74,
        83,
        113,
        63,
    ]
)
HF_VERIFICATION_KEY = bytes(
    [
        127,
        24,
        87,
        214,
        206,
        86,
        237,
        102,
        18,
        127,
        249,
        19,
        231,
        165,
        195,
        243,
        164,
        205,
        38,
        213,
        181,
        219,
        73,
        230,
        65,
        36,
        152,
        127,
        40,
        251,
        148,
        195,
    ]
)
HF_ZERO_KEY = bytes(32)

VALID_MAGIC_MODES = frozenset({"hf_default", "custom_header", "custom_keyed"})


def parse_magic_seed(magic_input: Union[str, bytes]) -> bytes:
    """Normalize a user magic input (hex string ``0x...`` or passphrase/tag) to bytes."""
    if isinstance(magic_input, bytes):
        if not magic_input:
            msg = "Custom magic bytes must not be empty"
            raise ValueError(msg)
        return magic_input

    text = magic_input.strip()
    if not text:
        msg = "Custom magic string must not be empty"
        raise ValueError(msg)

    if text.lower().startswith("0x"):
        hex_body = text[2:].strip()
        if len(hex_body) % 2 != 0:
            hex_body = "0" + hex_body
        raw = bytes.fromhex(hex_body)
        if not raw:
            msg = "Hex custom magic must contain at least 1 byte"
            raise ValueError(msg)
        return raw

    return text.encode("utf-8")


def _derive_context(context: str, material: bytes, length: int = 32) -> bytes:
    if blake3 is None:  # pragma: no cover
        msg = "blake3 is required for XET magic derivation"
        raise RuntimeError(msg)
    return blake3.blake3(material, derive_key_context=context).digest(length=length)


@dataclass(frozen=True)
class XetMagicProfile:
    """Immutable XET magic & cryptographic namespace profile."""

    mode: str = "hf_default"
    profile_id: str = "hf"
    shard_header_tag: bytes = HF_SHARD_HEADER_TAG
    xorb_chunk_version: int = HF_XORB_CHUNK_VERSION
    wire_frame_magic: bytes = b""
    wire_auth_key: Optional[bytes] = None
    data_key: bytes = HF_DATA_KEY
    internal_node_key: bytes = HF_INTERNAL_NODE_KEY
    verification_key: bytes = HF_VERIFICATION_KEY
    file_key: bytes = HF_ZERO_KEY
    gear_xor_masks: Optional[tuple[int, ...]] = None

    @property
    def is_hf_compatible(self) -> bool:
        """Return True when this profile matches upstream Hugging Face XET v2."""
        return (
            self.mode == "hf_default" and self.shard_header_tag == HF_SHARD_HEADER_TAG
        )

    @property
    def suite_id(self) -> str:
        """Return suite string advertised in .tonic metadata and handshakes."""
        if self.is_hf_compatible:
            return HF_SUITE_V2
        return f"{HF_SUITE_V2}+magic:{self.profile_id}"

    def compute_handshake_proof(
        self, nonce: bytes, workspace_id: Optional[bytes] = None
    ) -> Optional[str]:
        """Compute zero-knowledge proof of custom magic possession over peer nonce."""
        if self.wire_auth_key is None or blake3 is None:
            return None
        payload = b"ccbt-xet-magic-proof:v2:" + nonce + (workspace_id or b"")
        return blake3.blake3(payload, key=self.wire_auth_key).hexdigest()

    def verify_handshake_proof(
        self,
        proof_hex: Optional[str],
        nonce: bytes,
        workspace_id: Optional[bytes] = None,
    ) -> bool:
        """Verify peer's zero-knowledge custom magic proof."""
        if self.is_hf_compatible or self.wire_auth_key is None:
            return True
        if not proof_hex:
            return False
        expected = self.compute_handshake_proof(nonce, workspace_id=workspace_id)
        if expected is None:
            return False
        import hmac

        return hmac.compare_digest(proof_hex.lower(), expected.lower())

    def to_public_dict(self) -> dict[str, Any]:
        """Return safe public summary (never exposes raw secret or derived keys)."""
        return {
            "mode": self.mode,
            "profile_id": self.profile_id,
            "is_hf_compatible": self.is_hf_compatible,
            "suite_id": self.suite_id,
            "shard_header_hex": self.shard_header_tag.hex(),
            "xorb_chunk_version": self.xorb_chunk_version,
            "wire_frame_magic_hex": self.wire_frame_magic.hex(),
            "keyed_hashing": self.mode == "custom_keyed",
            "permuted_gearhash": self.gear_xor_masks is not None,
        }

    @classmethod
    def huggingface_default(cls) -> XetMagicProfile:
        """Return canonical upstream Hugging Face xet-core v2 profile."""
        return HF_DEFAULT_PROFILE

    @classmethod
    def from_custom_magic(
        cls,
        magic_input: Union[str, bytes],
        *,
        mode: str = "custom_keyed",
    ) -> XetMagicProfile:
        """Build a custom XET magic profile from hex bytes or a user passphrase/domain.

        Args:
            magic_input: Raw bytes, ``0x...`` hex string (if exactly 32 raw bytes in
                ``custom_header`` mode, used verbatim as the 32-byte shard tag!), or
                UTF-8 passphrase / domain tag.
            mode: ``"custom_header"`` (wire/format magic gate only) or
                ``"custom_keyed"`` (wire magic + keyed BLAKE3 + permuted Gearhash).

        Returns:
            Configured ``XetMagicProfile``.

        """
        if mode == "hf_default":
            return HF_DEFAULT_PROFILE
        if mode not in {"custom_header", "custom_keyed"}:
            msg = f"Invalid custom magic mode: {mode}"
            raise ValueError(msg)

        seed = parse_magic_seed(magic_input)
        # If user supplied an exact 32-byte raw/hex magic in custom_header mode,
        # honor those exact 32 bytes as the shard header tag!
        if mode == "custom_header" and len(seed) == 32 and seed != HF_SHARD_HEADER_TAG:
            shard_tag = seed
        else:
            shard_tag = _derive_context(
                "ccbt-xet-v2 2026 shard-header-tag", seed, length=32
            )
            if shard_tag == HF_SHARD_HEADER_TAG:  # pragma: no cover
                shard_tag = _derive_context(
                    "ccbt-xet-v2 2026 shard-header-tag-alt", seed, length=32
                )

        wire_magic = _derive_context(
            "ccbt-xet-v2 2026 wire-frame-magic", seed, length=4
        )
        wire_auth = _derive_context("ccbt-xet-v2 2026 wire-auth-key", seed, length=32)
        pub_id = _derive_context(
            "ccbt-xet-v2 2026 public-profile-id", shard_tag + wire_magic, length=8
        ).hex()[:8]
        # High bit set (0x80..0xFF) ensures custom XORB chunks never collide with HF v0
        xorb_ver = 0x80 | (wire_magic[0] & 0x7F)
        if xorb_ver == 0x80:
            xorb_ver = 0x81

        if mode == "custom_header":
            return cls(
                mode="custom_header",
                profile_id=pub_id,
                shard_header_tag=shard_tag,
                xorb_chunk_version=xorb_ver,
                wire_frame_magic=wire_magic,
                wire_auth_key=wire_auth,
            )

        mask_bytes = _derive_context(
            "ccbt-xet-v2 2026 gear-table-xor-mask", seed, length=256 * 8
        )
        masks = tuple(
            int.from_bytes(mask_bytes[i * 8 : (i + 1) * 8], "little")
            for i in range(256)
        )
        return cls(
            mode="custom_keyed",
            profile_id=pub_id,
            shard_header_tag=shard_tag,
            xorb_chunk_version=xorb_ver,
            wire_frame_magic=wire_magic,
            wire_auth_key=wire_auth,
            data_key=_derive_context("ccbt-xet-v2 2026 data-key", seed, length=32),
            internal_node_key=_derive_context(
                "ccbt-xet-v2 2026 internal-node-key", seed, length=32
            ),
            verification_key=_derive_context(
                "ccbt-xet-v2 2026 verification-key", seed, length=32
            ),
            file_key=_derive_context("ccbt-xet-v2 2026 file-key", seed, length=32),
            gear_xor_masks=masks,
        )


HF_DEFAULT_PROFILE = XetMagicProfile()


class XetMagicRegistry:
    """Thread-safe runtime & persistent registry of global and workspace XET magic profiles."""

    def __init__(self, storage_path: Optional[Union[str, Path]] = None) -> None:
        """Initialize magic registry with optional JSON persistence path."""
        self._lock = threading.RLock()
        self._default_profile: XetMagicProfile = HF_DEFAULT_PROFILE
        self._default_seed_record: Optional[dict[str, str]] = None
        self._by_workspace: dict[str, XetMagicProfile] = {}
        self._workspace_seeds: dict[str, dict[str, str]] = {}
        self._by_profile_id: dict[str, XetMagicProfile] = {"hf": HF_DEFAULT_PROFILE}
        self._storage_path: Optional[Path] = (
            Path(storage_path) if storage_path is not None else None
        )
        if self._storage_path is not None:
            self._load()

    def _load(self) -> None:
        if self._storage_path is None or not self._storage_path.is_file():
            return
        try:
            raw = json.loads(self._storage_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            default_rec = raw.get("default")
            if isinstance(default_rec, dict) and default_rec.get("seed_hex"):
                mode = str(default_rec.get("mode", "custom_keyed"))
                seed = bytes.fromhex(default_rec["seed_hex"])
                self.set_default(seed, mode=mode, persist=False)
            ws_map = raw.get("workspaces", {})
            if isinstance(ws_map, dict):
                for ws_key, rec in ws_map.items():
                    if isinstance(rec, dict) and rec.get("seed_hex"):
                        self.set_workspace_magic(
                            str(ws_key),
                            bytes.fromhex(rec["seed_hex"]),
                            mode=str(rec.get("mode", "custom_keyed")),
                            persist=False,
                        )
        except Exception as exc:
            logger.warning("Failed to load XET magic registry: %s", exc)

    def _save(self) -> None:
        if self._storage_path is None:
            return
        try:
            self._storage_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "default": self._default_seed_record,
                "workspaces": self._workspace_seeds,
            }
            tmp = self._storage_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
            )
            tmp.replace(self._storage_path)
        except Exception as exc:
            logger.warning("Failed to persist XET magic registry: %s", exc)

    def configure_from_config(self, config: Any) -> XetMagicProfile:
        """Apply ``config.xet_sync.magic_mode`` and ``custom_magic``."""
        xet_sync = getattr(config, "xet_sync", None)
        if xet_sync is None:
            return self.get_default()
        mode = str(getattr(xet_sync, "magic_mode", "hf_default") or "hf_default")
        custom_magic = getattr(xet_sync, "custom_magic", None)
        if mode == "hf_default" or not custom_magic:
            return self.reset_default(persist=False)
        return self.set_default(str(custom_magic), mode=mode, persist=False)

    def set_default(
        self,
        magic_input: Optional[Union[str, bytes]],
        *,
        mode: str = "custom_keyed",
        persist: bool = True,
    ) -> XetMagicProfile:
        """Set global default XET magic profile."""
        with self._lock:
            if mode == "hf_default" or not magic_input:
                return self.reset_default(persist=persist)
            seed = parse_magic_seed(magic_input)
            profile = XetMagicProfile.from_custom_magic(seed, mode=mode)
            self._default_profile = profile
            self._default_seed_record = {"mode": mode, "seed_hex": seed.hex()}
            self._by_profile_id[profile.profile_id] = profile
            if persist:
                self._save()
            return profile

    def reset_default(self, *, persist: bool = True) -> XetMagicProfile:
        """Reset global default profile to canonical Hugging Face XET v2."""
        with self._lock:
            self._default_profile = HF_DEFAULT_PROFILE
            self._default_seed_record = None
            if persist:
                self._save()
            return HF_DEFAULT_PROFILE

    def set_workspace_magic(
        self,
        workspace_key: str,
        magic_input: Optional[Union[str, bytes]],
        *,
        mode: str = "custom_keyed",
        persist: bool = True,
    ) -> XetMagicProfile:
        """Bind a custom (or ``hf_default``) magic profile to *workspace_key*."""
        with self._lock:
            if mode == "hf_default" or not magic_input:
                self._by_workspace.pop(workspace_key, None)
                self._workspace_seeds.pop(workspace_key, None)
                if persist:
                    self._save()
                return HF_DEFAULT_PROFILE
            seed = parse_magic_seed(magic_input)
            profile = XetMagicProfile.from_custom_magic(seed, mode=mode)
            self._by_workspace[workspace_key] = profile
            self._workspace_seeds[workspace_key] = {
                "mode": mode,
                "seed_hex": seed.hex(),
            }
            self._by_profile_id[profile.profile_id] = profile
            if persist:
                self._save()
            return profile

    def get_default(self) -> XetMagicProfile:
        """Return current global default magic profile."""
        with self._lock:
            return self._default_profile

    def resolve(
        self,
        workspace_key: Optional[str] = None,
        profile_id: Optional[str] = None,
    ) -> XetMagicProfile:
        """Resolve profile for *workspace_key* or *profile_id*, falling back to default."""
        with self._lock:
            if workspace_key and workspace_key in self._by_workspace:
                return self._by_workspace[workspace_key]
            if profile_id and profile_id in self._by_profile_id:
                return self._by_profile_id[profile_id]
            return self._default_profile

    def export_workspace_seed(self, workspace_key: str) -> Optional[dict[str, str]]:
        """Export workspace magic seed record for E2EE P2P Messenger invite sharing."""
        with self._lock:
            if workspace_key in self._workspace_seeds:
                return dict(self._workspace_seeds[workspace_key])
            if self._default_seed_record is not None:
                return dict(self._default_seed_record)
            return None

    def import_workspace_seed(
        self, workspace_key: str, seed: dict[str, Any]
    ) -> XetMagicProfile:
        """Import a magic seed record delivered via E2EE workspace invite."""
        mode = str(seed.get("mode", "custom_keyed") or "custom_keyed")
        magic_input: Optional[Union[str, bytes]] = seed.get("seed_hex") or seed.get(
            "custom_magic"
        )
        return self.set_workspace_magic(
            workspace_key, magic_input, mode=mode, persist=True
        )

    @property
    def default_profile(self) -> XetMagicProfile:
        """Return current global default magic profile."""
        return self.get_default()

    def bind_workspace(
        self,
        workspace_key: str,
        *,
        mode: str = "custom_keyed",
        custom_magic: Optional[Union[str, bytes]] = None,
        persist: bool = True,
    ) -> XetMagicProfile:
        """Alias for :meth:`set_workspace_magic` used by CLI/TUI adapters."""
        return self.set_workspace_magic(
            workspace_key, custom_magic, mode=mode, persist=persist
        )

    def get_status(self) -> dict[str, Any]:
        """Return safe public status of default and per-workspace magic profiles."""
        with self._lock:
            default_pub = self._default_profile.to_public_dict()
            return {
                "hf_magic_hex": HF_SHARD_HEADER_HEX,
                "hf_magic_ascii_prefix": "HFRepoMetaData",
                "default": default_pub,
                "default_profile": default_pub,
                "workspaces": {
                    ws: prof.to_public_dict() for ws, prof in self._by_workspace.items()
                },
            }


_GLOBAL_MAGIC_REGISTRY = XetMagicRegistry()


def get_xet_magic_registry() -> XetMagicRegistry:
    """Return process-wide ``XetMagicRegistry`` singleton."""
    return _GLOBAL_MAGIC_REGISTRY
