"""Content-addressed local blockstore and CID utilities for IPFS integration.

Provides standard ``multiformats`` CIDv0/CIDv1 generation and cryptographic
verification, ``ipfs://`` URI parsing, and a persistent local block/manifest/pin
store supporting raw blocks, chunked large files, and directory trees.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Optional, Union
from urllib.parse import urlparse

from multiformats import CID, multihash

logger = logging.getLogger(__name__)

# Standard IPFS UnixFS default chunk size (256 KiB)
DEFAULT_IPFS_CHUNK_SIZE = 262_144
_IGNORED_DIR_NAMES = frozenset({".git", ".xet", ".ipfs_store", "__pycache__"})


def compute_raw_cid_v1(data: bytes) -> str:
    """Compute canonical base32 CIDv1 (``raw`` codec, ``sha2-256`` digest) for bytes.

    Args:
        data: Raw block payload bytes.

    Returns:
        Canonical base32 CIDv1 string (e.g. ``bafkrei...``).

    """
    digest = multihash.digest(data, "sha2-256")
    cid = CID("base32", 1, "raw", digest)
    return str(cid)


def compute_dag_json_cid_v1(manifest_obj: dict[str, Any]) -> tuple[str, bytes]:
    """Compute canonical base32 CIDv1 (``dag-json`` codec, ``sha2-256``) for a manifest.

    Args:
        manifest_obj: Serializable manifest dictionary.

    Returns:
        Tuple of ``(cid_str, canonical_json_bytes)``.

    """
    encoded = json.dumps(manifest_obj, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    digest = multihash.digest(encoded, "sha2-256")
    cid = CID("base32", 1, "dag-json", digest)
    return str(cid), encoded


def is_valid_cid(value: str) -> bool:
    """Return True if *value* decodes as a valid multiformats CIDv0 or CIDv1."""
    candidate = (value or "").strip()
    if not candidate:
        return False
    try:
        CID.decode(candidate)
        return True
    except Exception:
        return False


def verify_cid_bytes(data: bytes, expected_cid: str) -> bool:
    """Cryptographically verify *data* against *expected_cid* when possible.

    Supports multiformats CIDv0 and CIDv1 digests (``sha2-256``, ``sha2-512``,
    ``blake3``, ``identity``). For ``dag-pb`` UnixFS-wrapped single-block CIDs
    where gateways return unwrapped file payload bytes while the CID hashes the
    outer protobuf envelope, also checks a standard UnixFS v1 leaf wrapper.

    Args:
        data: Payload bytes to verify.
        expected_cid: Expected CID string.

    Returns:
        True if cryptographic digest matches *expected_cid*, False otherwise.

    """
    try:
        parsed = CID.decode(expected_cid.strip())
    except Exception:
        return False

    try:
        algo_name = parsed.hashfun.name
        raw_digest = bytes(parsed.raw_digest)
    except Exception:
        return False

    def _matches(candidate_bytes: bytes) -> bool:
        if algo_name == "identity":
            return candidate_bytes == raw_digest
        if algo_name == "sha2-256":
            return hashlib.sha256(candidate_bytes).digest() == raw_digest
        if algo_name == "sha2-512":
            return hashlib.sha512(candidate_bytes).digest() == raw_digest
        if algo_name == "blake3":
            try:
                import blake3

                return blake3.blake3(candidate_bytes).digest() == raw_digest
            except Exception:
                return False
        try:
            return parsed.hashfun.digest(candidate_bytes) == parsed.digest
        except Exception:
            return False

    if _matches(data):
        return True

    # Standard Kubo `ipfs add` wraps small files in a minimal UnixFS File protobuf
    # inside a PBNode envelope (`dag-pb`). Check that canonical envelope as well so
    # CIDv0 (`Qm...`) and `dag-pb` CIDv1 (`bafybe...`) gateway responses verify cleanly.
    if parsed.codec.name == "dag-pb":
        unixfs_envelope = _encode_unixfs_single_file_pbnode(data)
        if _matches(unixfs_envelope):
            return True

    return False


def _encode_varint(value: int) -> bytes:
    """Encode non-negative integer as protobuf varint."""
    out = bytearray()
    remaining = max(0, int(value))
    while remaining >= 0x80:
        out.append((remaining & 0x7F) | 0x80)
        remaining >>= 7
    out.append(remaining)
    return bytes(out)


def _encode_unixfs_single_file_pbnode(data: bytes) -> bytes:
    """Encode canonical single-block UnixFS File PBNode matching ``ipfs add``."""
    size_varint = _encode_varint(len(data))
    if data:
        # UnixFS Data: Type=File (field 1 varint = 2), Data (field 2 bytes), filesize (field 3 varint)
        unixfs_data = (
            b"\x08\x02\x12" + _encode_varint(len(data)) + data + b"\x18" + size_varint
        )
    else:
        unixfs_data = b"\x08\x02\x18\x00"
    # PBNode: Data (field 1 bytes)
    return b"\x0a" + _encode_varint(len(unixfs_data)) + unixfs_data


def parse_ipfs_ref(ref: str) -> tuple[str, str]:
    """Parse an IPFS URI, gateway URL, ``/ipfs/`` path, or raw CID.

    Args:
        ref: ``ipfs://<cid>[/subpath]``, ``/ipfs/<cid>[/subpath]``,
            ``https://.../ipfs/<cid>[/subpath]``, or ``<cid>[/subpath]``.

    Returns:
        Tuple of ``(cid, relative_subpath)``. Raises ``ValueError`` if empty/invalid.

    """
    cleaned = (ref or "").strip().strip('"').strip("'")
    if not cleaned:
        msg = "Empty IPFS reference"
        raise ValueError(msg)

    if cleaned.startswith("ipfs://"):
        remainder = cleaned[len("ipfs://") :].lstrip("/")
        if remainder.startswith("ipfs/"):
            remainder = remainder[len("ipfs/") :]
    elif cleaned.startswith("/ipfs/"):
        remainder = cleaned[len("/ipfs/") :]
    elif cleaned.startswith(("http://", "https://")):
        parsed = urlparse(cleaned)
        path = parsed.path or ""
        marker = "/ipfs/"
        if marker in path:
            remainder = path.split(marker, 1)[1]
        else:
            host_labels = (parsed.hostname or "").split(".")
            if len(host_labels) >= 3 and host_labels[1] == "ipfs":
                cid_part = host_labels[0]
                sub = path.lstrip("/")
                return cid_part, sub
            msg = f"URL does not contain an /ipfs/ CID reference: {ref}"
            raise ValueError(msg)
    elif cleaned.startswith("cid:"):
        remainder = cleaned[len("cid:") :].lstrip("/")
    else:
        remainder = cleaned

    parts = [segment for segment in remainder.split("/") if segment]
    if not parts:
        msg = f"Could not extract CID from reference: {ref}"
        raise ValueError(msg)
    cid = parts[0]
    subpath = "/".join(parts[1:])
    return cid, subpath


def looks_like_ipfs_input(text: str) -> bool:
    """Return True if user input in Quick Add / CLI looks like an IPFS reference."""
    candidate = (text or "").strip().strip('"').strip("'")
    if not candidate:
        return False
    if candidate.startswith(("ipfs://", "/ipfs/", "cid:")):
        return True
    if candidate.startswith(("http://", "https://")) and "/ipfs/" in candidate:
        return True
    return "/" not in candidate and "\\" not in candidate and is_valid_cid(candidate)


class IPFSBlockStore:
    """Thread-safe persistent content-addressed IPFS block, manifest, and pin store."""

    def __init__(
        self,
        root_dir: Union[str, Path],
        chunk_size: int = DEFAULT_IPFS_CHUNK_SIZE,
    ) -> None:
        """Initialize persistent IPFS blockstore at *root_dir*."""
        self.root_dir = Path(root_dir)
        self.blocks_dir = self.root_dir / "blocks"
        self.index_path = self.root_dir / "index.json"
        self.chunk_size = max(1024, int(chunk_size))
        self._lock = threading.RLock()
        self._entries: dict[str, dict[str, Any]] = {}
        self._pins: set[str] = set()
        self._load_index()

    def _ensure_dirs(self) -> None:
        self.blocks_dir.mkdir(parents=True, exist_ok=True)

    def _block_file(self, cid: str) -> Path:
        safe_cid = "".join(ch for ch in cid if ch.isalnum() or ch in ("-", "_"))
        prefix = safe_cid[-4:] if len(safe_cid) >= 4 else safe_cid or "root"
        bucket = self.blocks_dir / prefix
        bucket.mkdir(parents=True, exist_ok=True)
        return bucket / f"{safe_cid}.blk"

    def _load_index(self) -> None:
        with self._lock:
            if not self.index_path.is_file():
                return
            try:
                raw = json.loads(self.index_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    entries = raw.get("entries", {})
                    pins = raw.get("pins", [])
                    if isinstance(entries, dict):
                        self._entries = {
                            str(k): dict(v)
                            for k, v in entries.items()
                            if isinstance(v, dict)
                        }
                    if isinstance(pins, list):
                        self._pins = {str(p) for p in pins if p}
            except Exception as exc:
                logger.warning("Failed to load IPFS blockstore index: %s", exc)

    def _save_index(self) -> None:
        with self._lock:
            self._ensure_dirs()
            payload = {
                "version": 1,
                "entries": self._entries,
                "pins": sorted(self._pins),
            }
            tmp_path = self.index_path.with_suffix(".tmp")
            tmp_path.write_text(
                json.dumps(payload, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            tmp_path.replace(self.index_path)

    def _write_raw_block(self, cid: str, data: bytes) -> None:
        blk_path = self._block_file(cid)
        if not blk_path.is_file():
            tmp = blk_path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(blk_path)

    def _read_raw_block(self, cid: str) -> Optional[bytes]:
        blk_path = self._block_file(cid)
        if not blk_path.is_file():
            return None
        return blk_path.read_bytes()

    def put_raw_block(
        self,
        data: bytes,
        *,
        cid_override: Optional[str] = None,
        name: str = "",
        pin: bool = False,
    ) -> str:
        """Store a single block and return its CID."""
        cid = cid_override or compute_raw_cid_v1(data)
        now = time.time()
        with self._lock:
            self._ensure_dirs()
            self._write_raw_block(cid, data)
            existing = self._entries.get(cid, {})
            self._entries[cid] = {
                "cid": cid,
                "kind": "raw",
                "size": len(data),
                "blocks": existing.get("blocks", []),
                "links": existing.get("links", []),
                "name": name or existing.get("name", ""),
                "is_dir": False,
                "created_at": existing.get("created_at", now),
                "last_accessed": now,
            }
            if pin:
                self._pins.add(cid)
            self._save_index()
        return cid

    def put_bytes(
        self,
        data: bytes,
        *,
        name: str = "",
        pin: bool = False,
    ) -> dict[str, Any]:
        """Store arbitrary bytes (single raw block or chunked DAG manifest)."""
        with self._lock:
            self._ensure_dirs()
            now = time.time()
            if len(data) <= self.chunk_size:
                cid = self.put_raw_block(data, name=name, pin=pin)
                return dict(self._entries[cid], pinned=cid in self._pins)

            block_cids: list[str] = []
            links: list[dict[str, Any]] = []
            for idx, offset in enumerate(range(0, len(data), self.chunk_size)):
                chunk = data[offset : offset + self.chunk_size]
                chunk_cid = compute_raw_cid_v1(chunk)
                self._write_raw_block(chunk_cid, chunk)
                block_cids.append(chunk_cid)
                links.append(
                    {
                        "Name": f"chunk_{idx}",
                        "Hash": chunk_cid,
                        "Size": len(chunk),
                    }
                )

            manifest = {
                "ccbt_ipfs_type": "chunked_file",
                "name": name,
                "size": len(data),
                "blocks": block_cids,
                "links": links,
            }
            root_cid, manifest_bytes = compute_dag_json_cid_v1(manifest)
            self._write_raw_block(root_cid, manifest_bytes)
            self._entries[root_cid] = {
                "cid": root_cid,
                "kind": "chunked_file",
                "size": len(data),
                "blocks": block_cids,
                "links": links,
                "name": name,
                "is_dir": False,
                "created_at": now,
                "last_accessed": now,
            }
            if pin:
                self._pins.add(root_cid)
            self._save_index()
            return dict(self._entries[root_cid], pinned=root_cid in self._pins)

    def put_path(
        self,
        target: Union[str, Path],
        *,
        pin: bool = False,
    ) -> dict[str, Any]:
        """Add a file or directory recursively to the blockstore."""
        path = Path(target)
        if not path.exists():
            msg = f"Path does not exist: {path}"
            raise FileNotFoundError(msg)

        if path.is_file():
            return self.put_bytes(path.read_bytes(), name=path.name, pin=pin)

        if not path.is_dir():
            msg = f"Unsupported path type: {path}"
            raise ValueError(msg)

        with self._lock:
            self._ensure_dirs()
            entries_manifest: list[dict[str, Any]] = []
            links: list[dict[str, Any]] = []
            block_cids: list[str] = []
            total_size = 0

            for child in sorted(path.rglob("*")):
                rel_parts = child.relative_to(path).parts
                if any(part in _IGNORED_DIR_NAMES for part in rel_parts):
                    continue
                if not child.is_file():
                    continue
                rel_posix = "/".join(rel_parts)
                file_bytes = child.read_bytes()
                file_record = self.put_bytes(file_bytes, name=child.name, pin=False)
                file_cid = str(file_record["cid"])
                total_size += len(file_bytes)
                block_cids.append(file_cid)
                entries_manifest.append(
                    {
                        "path": rel_posix,
                        "cid": file_cid,
                        "size": len(file_bytes),
                    }
                )
                links.append(
                    {
                        "Name": rel_posix,
                        "Hash": file_cid,
                        "Size": len(file_bytes),
                    }
                )

            dir_manifest = {
                "ccbt_ipfs_type": "directory",
                "name": path.name,
                "size": total_size,
                "entries": entries_manifest,
                "links": links,
            }
            root_cid, manifest_bytes = compute_dag_json_cid_v1(dir_manifest)
            self._write_raw_block(root_cid, manifest_bytes)
            now = time.time()
            self._entries[root_cid] = {
                "cid": root_cid,
                "kind": "directory",
                "size": total_size,
                "blocks": block_cids,
                "links": links,
                "entries": entries_manifest,
                "name": path.name,
                "is_dir": True,
                "file_count": len(entries_manifest),
                "created_at": now,
                "last_accessed": now,
            }
            if pin:
                self._pins.add(root_cid)
            self._save_index()
            return dict(self._entries[root_cid], pinned=root_cid in self._pins)

    def get_bytes(self, cid: str, subpath: str = "") -> Optional[bytes]:
        """Retrieve reconstructed bytes for *cid* (and optional *subpath* in a dir)."""
        if ("/" in cid or cid.startswith(("ipfs://", "cid:"))) and not subpath:
            try:
                cid, subpath = parse_ipfs_ref(cid)
            except ValueError:
                return None
        with self._lock:
            entry = self._entries.get(cid)
            raw = self._read_raw_block(cid)
            if raw is None:
                return None

            now = time.time()
            if entry is not None:
                entry["last_accessed"] = now
                self._save_index()

            kind = entry.get("kind", "raw") if entry else "raw"
            if kind == "raw" and not subpath:
                return raw

            # Inspect manifest if chunked_file or directory
            try:
                manifest = json.loads(raw.decode("utf-8"))
            except Exception:
                return raw if not subpath else None

            if not isinstance(manifest, dict):
                return raw if not subpath else None

            mtype = manifest.get("ccbt_ipfs_type")
            if mtype == "chunked_file":
                if subpath:
                    return None
                parts: list[bytes] = []
                for blk_cid in manifest.get("blocks", []):
                    blk = self._read_raw_block(str(blk_cid))
                    if blk is None:
                        return None
                    parts.append(blk)
                return b"".join(parts)

            if mtype == "directory":
                norm_sub = subpath.strip("/")
                if not norm_sub:
                    # Return canonical JSON directory listing when raw bytes requested
                    return raw
                for item in manifest.get("entries", []):
                    if isinstance(item, dict) and item.get("path") == norm_sub:
                        return self.get_bytes(str(item["cid"]))
                return None

            return raw

    def export_to_path(
        self,
        cid: str,
        output_path: Union[str, Path],
        subpath: str = "",
    ) -> Optional[Path]:
        """Materialize a stored file or directory CID onto the local filesystem."""
        if ("/" in cid or cid.startswith(("ipfs://", "cid:"))) and not subpath:
            cid, subpath = parse_ipfs_ref(cid)
        dest = Path(output_path)
        with self._lock:
            entry = self._entries.get(cid)
            raw = self._read_raw_block(cid)
            if raw is None:
                return None

            if entry is not None and entry.get("kind") == "directory" and not subpath:
                manifest = json.loads(raw.decode("utf-8"))
                dest.mkdir(parents=True, exist_ok=True)
                dest_resolved = dest.resolve()
                for item in manifest.get("entries", []):
                    if not isinstance(item, dict):
                        continue
                    rel = str(item.get("path", "")).lstrip("/").lstrip("\\")
                    if not rel:
                        continue
                    target_file = (dest / rel).resolve()
                    # Prevent path traversal outside dest
                    if (
                        dest_resolved not in target_file.parents
                        and target_file != dest_resolved
                    ):
                        msg = f"Refusing unsafe relative path in IPFS directory: {rel}"
                        raise ValueError(msg)
                    payload = self.get_bytes(str(item["cid"]))
                    if payload is None:
                        return None
                    target_file.parent.mkdir(parents=True, exist_ok=True)
                    target_file.write_bytes(payload)
                return dest

            payload = self.get_bytes(cid, subpath=subpath)
            if payload is None:
                return None
            if dest.exists() and dest.is_dir():
                fallback_name = (
                    Path(subpath).name
                    if subpath
                    else (entry.get("name") if entry else "") or cid[:24]
                )
                dest = dest / str(fallback_name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(payload)
            return dest

    def pin(self, cid: str) -> bool:
        """Mark *cid* as pinned in persistent store."""
        if not cid:
            return False
        with self._lock:
            self._pins.add(cid)
            if cid not in self._entries:
                self._entries[cid] = {
                    "cid": cid,
                    "kind": "remote_pin",
                    "size": 0,
                    "blocks": [],
                    "links": [],
                    "name": "",
                    "is_dir": False,
                    "created_at": time.time(),
                    "last_accessed": 0.0,
                }
            self._save_index()
        return True

    def unpin(self, cid: str) -> bool:
        """Remove *cid* from persistent pin set."""
        with self._lock:
            if cid not in self._pins:
                return False
            self._pins.discard(cid)
            self._save_index()
            return True

    def is_pinned(self, cid: str) -> bool:
        """Return True if *cid* is pinned."""
        with self._lock:
            return cid in self._pins

    def pinned_cids(self) -> set[str]:
        """Return copy of pinned CIDs."""
        with self._lock:
            return set(self._pins)

    def has_cid(self, cid: str) -> bool:
        """Return True if *cid* block exists locally on disk."""
        with self._lock:
            return self._block_file(cid).is_file()

    def get_entry(self, cid: str) -> Optional[dict[str, Any]]:
        """Return metadata dictionary for *cid* if tracked."""
        with self._lock:
            entry = self._entries.get(cid)
            if entry is None:
                return None
            return dict(entry, pinned=cid in self._pins)

    def list_entries(self) -> list[dict[str, Any]]:
        """Return all tracked content entries sorted by most recently accessed/created."""
        with self._lock:
            items = [
                dict(entry, pinned=cid in self._pins)
                for cid, entry in self._entries.items()
            ]
        items.sort(
            key=lambda x: float(x.get("last_accessed") or x.get("created_at") or 0.0),
            reverse=True,
        )
        return items

    def gc_unpinned(self) -> dict[str, int]:
        """Remove unpinned top-level entries and unreferenced block files."""
        with self._lock:
            protected_blocks: set[str] = set(self._pins)
            for pinned_cid in list(self._pins):
                entry = self._entries.get(pinned_cid)
                if entry:
                    for blk in entry.get("blocks", []):
                        protected_blocks.add(str(blk))

            removed_entries = 0
            for cid in list(self._entries.keys()):
                if cid not in self._pins:
                    del self._entries[cid]
                    removed_entries += 1

            removed_files = 0
            if self.blocks_dir.is_dir():
                for blk_file in self.blocks_dir.rglob("*.blk"):
                    blk_cid = blk_file.stem
                    if blk_cid not in protected_blocks:
                        try:
                            blk_file.unlink()
                            removed_files += 1
                        except OSError:
                            pass
            self._save_index()
            return {
                "removed_entries": removed_entries,
                "removed_blocks": removed_files,
            }

    def clear_all(self) -> None:
        """Clear store completely (used in tests/cleanup)."""
        with self._lock:
            self._entries.clear()
            self._pins.clear()
            if self.root_dir.exists():
                shutil.rmtree(self.root_dir, ignore_errors=True)
