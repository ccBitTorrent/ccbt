"""Persistent CAS storage: xorbs on disk, shard index in SQLite.

Shard blobs are stored verbatim; the SQLite index maps file hashes to
shard ids and records xorb/chunk membership for chunk dedup queries.
All content is verified on write (xorb hash, shard parse, chunk hash
consistency) — unverifiable bytes are rejected, never indexed.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from ccbt.storage.xet_hashing import hash_to_hex
from ccbt.storage.xet_shard import XetShard, parse_shard
from ccbt.storage.xet_xorb import CHUNK_HEADER_SIZE, Xorb, decode_chunk_header

logger = logging.getLogger(__name__)


class CasStore:
    """Public class."""

    def __init__(self, root: Path) -> None:
        """Initialize instance."""
        self.root = Path(root)
        self.xorb_dir = self.root / "xorbs"
        self.shard_dir = self.root / "shards"
        self.xorb_dir.mkdir(parents=True, exist_ok=True)
        self.shard_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(self.root / "cas.db"), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shards (
                   shard_id TEXT PRIMARY KEY,
                   created_at REAL NOT NULL
               )"""
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS files (
                   file_hash BLOB PRIMARY KEY,
                   shard_id TEXT NOT NULL
               )"""
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shard_chunks (
                   chunk_hash BLOB NOT NULL,
                   shard_id TEXT NOT NULL,
                   PRIMARY KEY (chunk_hash, shard_id)
               )"""
        )
        self.db.commit()
        self._shards: dict[str, XetShard] = {}
        # Only footer-bearing shards store HMAC-keyed chunk hashes; upload
        # shards store raw chunk hashes in `shard_chunks` and never need a scan.
        self._keyed_shards: dict[str, XetShard] = {}
        # Cache xorb -> (compressed_byte_ranges, uncompressed_chunk_sizes)
        self._xorb_layout_cache: dict[
            bytes, tuple[list[tuple[int, int]], list[int]]
        ] = {}
        self._load_shards()

    def _load_shards(self) -> None:
        for row in self.db.execute("SELECT shard_id FROM shards"):
            blob_path = self.shard_dir / row[0]
            if blob_path.exists():
                try:
                    shard = parse_shard(blob_path.read_bytes())
                    self._shards[row[0]] = shard
                    if shard.footer is not None:
                        self._keyed_shards[row[0]] = shard
                except ValueError:
                    logger.warning("Skipping unparsable stored shard %s", row[0])

    def close(self) -> None:
        """Public method."""
        self.db.close()

    # ------------------------------------------------------------- xorbs
    def xorb_path(self, xorb_hash: bytes) -> Path:
        """Public method."""
        return self.xorb_dir / hash_to_hex(xorb_hash)

    def put_xorb(self, xorb_hash: bytes, data: bytes) -> bool:
        """Store a xorb after verifying it hashes to xorb_hash."""
        parsed = Xorb.deserialize(data)  # raises ValueError on bad format
        if parsed.get_xorb_hash() != xorb_hash:
            msg = "xorb body does not hash to the URL hash"
            raise ValueError(msg)
        byte_ranges = Xorb.chunk_byte_ranges(data)
        unpacked_sizes = [len(d) for _h, d in parsed.chunks]
        path = self.xorb_path(xorb_hash)
        with self._lock:
            self._xorb_layout_cache[xorb_hash] = (byte_ranges, unpacked_sizes)
            if path.exists():
                return False
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
            return True

    def xorb_size(self, xorb_hash: bytes) -> Optional[int]:
        """Return serialized byte length of a stored xorb via O(1) stat()."""
        path = self.xorb_path(xorb_hash)
        try:
            return path.stat().st_size
        except OSError:
            return None

    def get_xorb_slice(
        self, xorb_hash: bytes, start: int, end_inclusive: Optional[int] = None
    ) -> Optional[tuple[bytes, int, int, int]]:
        """Read only ``[start, end_inclusive]`` from disk without loading 64 MiB.

        Returns ``(slice_bytes, actual_start, actual_end, total_size)`` or ``None``
        if the xorb does not exist. Raises ``IndexError`` if ``start >= total_size``.
        """
        path = self.xorb_path(xorb_hash)
        if not path.exists():
            return None
        total = path.stat().st_size
        if start < 0:
            msg = "negative range start"
            raise ValueError(msg)
        if start >= total:
            msg = "range not satisfiable"
            raise IndexError(msg)
        actual_end = (
            total - 1 if end_inclusive is None else min(end_inclusive, total - 1)
        )
        if actual_end < start:
            msg = "range end precedes start"
            raise IndexError(msg)
        length = actual_end - start + 1
        with open(path, "rb") as fh:
            fh.seek(start)
            return fh.read(length), start, actual_end, total

    def get_xorb_chunk_layout(
        self, xorb_hash: bytes
    ) -> Optional[tuple[list[tuple[int, int]], list[int]]]:
        """Return ``(compressed_ranges, uncompressed_sizes)`` by reading 8B headers."""
        with self._lock:
            cached = self._xorb_layout_cache.get(xorb_hash)
        if cached is not None:
            return cached
        path = self.xorb_path(xorb_hash)
        if not path.exists():
            return None
        ranges: list[tuple[int, int]] = []
        unpacked: list[int] = []
        total = path.stat().st_size
        offset = 0
        with open(path, "rb") as fh:
            while offset < total:
                fh.seek(offset)
                hdr = fh.read(CHUNK_HEADER_SIZE)
                if len(hdr) < CHUNK_HEADER_SIZE:
                    msg = "xorb data too short for chunk header"
                    raise ValueError(msg)
                comp_size, _comp_type, uncomp_size = decode_chunk_header(hdr, 0)
                end = offset + CHUNK_HEADER_SIZE + comp_size
                if end > total:
                    msg = "xorb chunk payload truncated"
                    raise ValueError(msg)
                ranges.append((offset, end))
                unpacked.append(uncomp_size)
                offset = end
        layout = (ranges, unpacked)
        with self._lock:
            self._xorb_layout_cache[xorb_hash] = layout
        return layout

    def get_xorb(self, xorb_hash: bytes) -> Optional[bytes]:
        """Public method."""
        path = self.xorb_path(xorb_hash)
        if not path.exists():
            return None
        return path.read_bytes()

    def has_xorb(self, xorb_hash: bytes) -> bool:
        """Public method."""
        return self.xorb_path(xorb_hash).exists()

    # ------------------------------------------------------------ shards
    def put_shard(self, data: bytes) -> int:
        """Register a shard. Returns 1 if new, 0 if already present."""
        shard = parse_shard(data)  # raises ValueError on bad format
        # Consistency: every chunk claimed must belong to a known xorb is
        # NOT required (shards may precede xorbs), but hashes must be 32B.
        shard_id = hashlib.sha256(data).hexdigest()
        with self._lock:
            if shard_id in self._shards:
                return 0
            (self.shard_dir / shard_id).write_bytes(data)
            now = time.time()
            with self.db:
                self.db.execute(
                    "INSERT OR IGNORE INTO shards (shard_id, created_at) VALUES (?, ?)",
                    (shard_id, now),
                )
                for info in shard.files:
                    self.db.execute(
                        "INSERT OR REPLACE INTO files (file_hash, shard_id) VALUES (?, ?)",
                        (info.file_hash, shard_id),
                    )
                chunk_rows = [
                    (chunk.chunk_hash, shard_id)
                    for xorb in shard.xorbs
                    for chunk in xorb.chunks
                ]
                if chunk_rows:
                    self.db.executemany(
                        "INSERT OR IGNORE INTO shard_chunks (chunk_hash, shard_id) VALUES (?, ?)",
                        chunk_rows,
                    )
            self._shards[shard_id] = shard
            if shard.footer is not None:
                self._keyed_shards[shard_id] = shard
            return 1

    def shard_for_chunk(self, chunk_hash: bytes) -> Optional[XetShard]:
        """Public method."""
        with self._lock:
            row = self.db.execute(
                "SELECT shard_id FROM shard_chunks WHERE chunk_hash = ? LIMIT 1",
                (chunk_hash,),
            ).fetchone()
            if row:
                return self._shards.get(row[0])
            # Only footer-bearing shards store HMAC-keyed chunk hashes; upload
            # shards are already exhaustively indexed in `shard_chunks`.
            for shard in self._keyed_shards.values():
                if shard.chunk_dedup_query(chunk_hash):
                    return shard
            return None

    def shard_for_file(self, file_hash: bytes) -> Optional[XetShard]:
        """Public method."""
        with self._lock:
            row = self.db.execute(
                "SELECT shard_id FROM files WHERE file_hash = ?", (file_hash,)
            ).fetchone()
            if row:
                return self._shards.get(row[0])
            return None

    def get_file_info(self, file_hash: bytes):  # -> Optional[FileInfo]
        """Public method."""
        shard = self.shard_for_file(file_hash)
        if shard is None:
            return None
        return shard.get_file_reconstruction(file_hash)
