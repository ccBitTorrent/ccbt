"""Comprehensive unit & integration tests for XET v2 CAS, Hub, Chunking, Dedup & git-xet fixes."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from ccbt.cas_server.app import create_app
from ccbt.cas_server.store import CasStore
from ccbt.cli import git_xet
from ccbt.discovery.xet_cas_http import CasHttpClient
from ccbt.hub.api import create_hub_app
from ccbt.hub.repos import validate_oid, validate_repo_path
from ccbt.storage.xet_chunking import MASK, GearhashChunker
from ccbt.storage.xet_deduplication import XetDeduplication
from ccbt.storage.xet_hashing import XetHasher, hash_to_hex, hex_to_hash
from ccbt.storage.xet_shard import (
    FileInfo,
    FileTerm,
    XetShard,
    XorbChunkEntry,
    XorbInfo,
)
from ccbt.storage.xet_xorb import Xorb

pytestmark = [pytest.mark.unit]

TOKENS = {
    "writer-token": {"read", "write"},
    "reader-token": {"read"},
}


# ---------------------------------------------------------------------------
# 1. GearhashChunker 64-byte window fast-skip exactness
# ---------------------------------------------------------------------------


def _reference_byte_by_byte_chunk(
    data: bytes,
    *,
    minimum_chunk: int = 8192,
    maximum_chunk: int = 131072,
    mask: int = MASK,
) -> list[bytes]:
    """Pure byte-by-byte Gearhash reference without any window-skip optimization."""
    table = GearhashChunker().gear_table
    chunks: list[bytes] = []
    buf = bytearray()
    h = 0
    mask64 = 0xFFFFFFFFFFFFFFFF
    for b in data:
        buf.append(b)
        h = ((h << 1) + table[b]) & mask64
        n = len(buf)
        if n >= maximum_chunk or (n >= minimum_chunk and (h & mask) == 0):
            chunks.append(bytes(buf))
            buf.clear()
            h = 0
    if buf:
        chunks.append(bytes(buf))
    return chunks


@pytest.mark.parametrize(
    "step",
    [1, 7, 63, 64, 65, 509, 4099, 8191, 8192, 8193, 16384, 65537],
)
def test_gearhash_fast_skip_matches_byte_by_byte_across_feed_sizes(step: int) -> None:
    """64-byte window skip must produce 100% bit-identical boundaries across all feed step sizes."""
    # Deterministic pseudo-random 320 KiB payload spanning multiple chunks & max boundaries
    seed_block = hashlib.sha512(b"xet-gearhash-equivalence").digest()
    payload = bytearray()
    counter = 0
    while len(payload) < 320 * 1024:
        payload.extend(
            hashlib.blake2b(seed_block, person=counter.to_bytes(8, "little")).digest()
        )
        counter += 1
    raw = bytes(payload)

    expected = _reference_byte_by_byte_chunk(raw)
    assert len(expected) >= 3

    # One-shot buffer chunking
    chunker_buf = GearhashChunker()
    assert chunker_buf.chunk_buffer(raw) == expected

    # Streaming feed() with tricky boundary step sizes
    chunker_stream = GearhashChunker()
    actual: list[bytes] = []
    for offset in range(0, len(raw), step):
        actual.extend(chunker_stream.feed(raw[offset : offset + step]))
    actual.extend(chunker_stream.finalize())
    assert actual == expected


# ---------------------------------------------------------------------------
# 2. Multi-Xorb git-xet _upload_to_cas + streaming download_file_to_path + LFS progress
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_git_xet_multi_xorb_upload_and_streaming_download_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multi-xorb files (>1 xorb) must emit xorb-local chunk_index_start=0 and reconstruct bit-exactly."""
    cas_root = tmp_path / "cas_multi"
    app = create_app(cas_root, tokens=TOKENS, secret=b"m" * 32)
    tc = TestClient(TestServer(app))
    await tc.start_server()
    base_url = str(tc.make_url("/")).rstrip("/")

    # Force Xorb flush every ~24 KiB so a ~120 KiB multi-chunk file spans >= 3 xorbs!
    monkeypatch.setattr(git_xet, "MAX_XORB_SIZE", 24 * 1024)

    # Generate ~490 KiB deterministic content (yields >=4 chunks -> >=3 xorbs with 24 KiB cap)
    blocks = [hashlib.blake2b(f"block-{i}".encode()).digest() * 256 for i in range(30)]
    src_bytes = b"".join(blocks)
    expected_sha256 = hashlib.sha256(src_bytes).hexdigest()

    src_file = tmp_path / "multi_xorb_weights.bin"
    src_file.write_bytes(src_bytes)

    emitted_events: list[dict] = []
    monkeypatch.setattr(git_xet, "_emit", lambda obj: emitted_events.append(dict(obj)))

    cas_client = CasHttpClient(base_url, token_provider="writer-token")
    try:
        file_hash_hex, total_uploaded = await git_xet._upload_to_cas(
            cas_client,
            src_file,
            oid=expected_sha256,
            emit_progress=True,
        )
        assert total_uploaded == len(src_bytes)

        # Verify multiple progress events were emitted (one per flushed xorb -> >= 3 xorbs)
        progress_events = [e for e in emitted_events if e.get("event") == "progress"]
        assert len(progress_events) >= 3, (
            f"Expected >=3 xorbs flushed, got {len(progress_events)}"
        )
        assert progress_events[-1]["bytesSoFar"] == len(src_bytes)

        # Inspect CAS reconstruction plan to verify Xorb #2+ uses xorb-local chunk indices (0..N)
        file_hash = hex_to_hash(file_hash_hex)
        plan = await cas_client.get_reconstruction(file_hash)
        assert len(plan.terms) >= 3
        for _xh, c_start, c_end, _unpacked in plan.terms:
            # Regression check: previously Xorb #2 had start > 0 (file-global index)
            assert c_start == 0
            assert c_end >= 1

        # Verify streaming download_file_to_path reconstructs exact bytes and SHA-256
        dest_file = tmp_path / "downloaded_weights.bin"
        dl_progress: list[tuple[int, int]] = []
        written, actual_sha256 = await cas_client.download_file_to_path(
            file_hash,
            dest_file,
            max_concurrency=4,
            progress_callback=lambda so_far, delta: dl_progress.append((so_far, delta)),
        )
        assert written == len(src_bytes)
        assert actual_sha256 == expected_sha256
        assert dest_file.read_bytes() == src_bytes
        assert dl_progress[-1][0] == len(src_bytes)
    finally:
        await cas_client.close()
        await tc.close()


# ---------------------------------------------------------------------------
# 3. CAS Server Range Reconstructions, HEAD, Partial Xorb Reads & Store Index
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cas_server_range_reconstructions_head_and_batch_fetch_info(
    tmp_path: Path,
) -> None:
    """Verify HEAD /xorbs, Range GET /xorbs, Range GET /v1|v2/reconstructions, and batch fetch_info."""
    cas_root = tmp_path / "cas_range"
    app = create_app(cas_root, tokens=TOKENS, secret=b"r" * 32)
    tc = TestClient(TestServer(app))
    await tc.start_server()
    base_url = str(tc.make_url("/")).rstrip("/")

    # Build a deterministic multi-chunk file (~180 KiB)
    blob = b"".join(
        hashlib.sha512(f"range-{i}".encode()).digest() * 256 for i in range(12)
    )
    chunks = GearhashChunker().chunk_buffer(blob)
    assert len(chunks) >= 2
    pairs = [(XetHasher.compute_chunk_hash(c), len(c)) for c in chunks]
    xorb = Xorb()
    for (h, _s), c in zip(pairs, chunks):
        assert xorb.add_chunk(h, c)
    serialized_xorb = xorb.serialize(compress=True)
    byte_ranges = Xorb.chunk_byte_ranges(serialized_xorb)
    xorb_hash = xorb.get_xorb_hash()
    file_hash = XetHasher.compute_file_hash(pairs)

    shard = XetShard()
    shard.add_xorb_info(
        XorbInfo(
            xorb_hash=xorb_hash,
            chunks=[
                XorbChunkEntry(h, byte_ranges[i][0], s)
                for i, (h, s) in enumerate(pairs)
            ],
            num_bytes_in_cas=len(blob),
            num_bytes_on_disk=len(serialized_xorb),
        )
    )
    shard.add_file_info(
        FileInfo(
            file_hash=file_hash,
            terms=[FileTerm(xorb_hash, 0, len(blob), 0, len(chunks))],
            verification=[XetHasher.compute_range_hash([h for h, _ in pairs])],
        )
    )

    client = CasHttpClient(base_url, token_provider="writer-token")
    try:
        assert await client.upload_serialized_xorb(xorb_hash, serialized_xorb) is True
        assert await client.upload_shard(shard) == 1

        headers = {"Authorization": "Bearer writer-token"}
        xorb_hex = hash_to_hex(xorb_hash)
        file_hex = hash_to_hex(file_hash)

        # 1. HEAD /v1/xorbs/default/{hash} returns exact Content-Length
        async with tc.head(f"/v1/xorbs/default/{xorb_hex}", headers=headers) as resp:
            assert resp.status == 200
            assert int(resp.headers["Content-Length"]) == len(serialized_xorb)

        # 2. Range GET on /xorbs/default/{hash} returns 206 Partial Content
        async with tc.get(
            f"/xorbs/default/{xorb_hex}",
            headers={**headers, "Range": "bytes=4-27"},
        ) as resp:
            assert resp.status == 206
            partial = await resp.read()
            assert partial == serialized_xorb[4:28]

        # 3. Range GET on /v1/reconstructions/{file_id} & /v2/reconstructions/{file_id}
        # Slice across chunk boundary!
        slice_start = len(chunks[0]) // 2
        slice_end = len(chunks[0]) + (len(chunks[1]) // 2) - 1
        expected_slice = blob[slice_start : slice_end + 1]

        for ver in ("v1", "v2"):
            async with tc.get(
                f"/{ver}/reconstructions/{file_hex}",
                headers={**headers, "Range": f"bytes={slice_start}-{slice_end}"},
            ) as resp:
                assert resp.status == 200
                rplan = await resp.json()
                assert rplan["offset_into_first_range"] == slice_start

        # Verify CasHttpClient.get_reconstruction(byte_range=...) + range fetch reconstructs exact slice!
        rinfo = await client.get_reconstruction(
            file_hash,
            byte_range=(slice_start, slice_end),
        )
        assert rinfo.offset_into_first_range == slice_start
        fetched = await client._prefetch_needed_ranges(rinfo, max_concurrency=4)
        reconstructed = bytearray()
        for xh, c_start, c_end, _unpacked in rinfo.terms:
            fr = rinfo.fetch[xh][0]
            key = (xh, fr.byte_start, fr.byte_end, fr.chunk_start, fr.chunk_end)
            raw_range = fetched[key]
            sub_xorb = Xorb.deserialize(raw_range)
            rel_start = c_start - fr.chunk_start
            rel_end = c_end - fr.chunk_start
            for _ch, cdata in sub_xorb.chunks[rel_start:rel_end]:
                reconstructed.extend(cdata)
        sliced_bytes = bytes(
            reconstructed[
                rinfo.offset_into_first_range : rinfo.offset_into_first_range
                + len(expected_slice)
            ]
        )
        assert sliced_bytes == expected_slice

        # 4. POST /v1/reconstructions batch populates fetch_info
        async with tc.post(
            "/v1/reconstructions",
            headers=headers,
            json=[file_hex],
        ) as resp:
            assert resp.status == 200
            batch_data = await resp.json()
            assert file_hex in batch_data["files"]
            assert xorb_hex in batch_data["fetch_info"]
            assert len(batch_data["fetch_info"][xorb_hex]) >= 1
    finally:
        await client.close()
        await tc.close()


def test_cas_store_upload_shards_excluded_from_keyed_dedup_scan(
    tmp_path: Path,
) -> None:
    """Footerless upload shards must not trigger O(N) disk scans on shard_for_chunk misses."""
    store = CasStore(tmp_path / "store_idx")
    try:
        # Check WAL mode enabled
        mode = store.db.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

        chunk_a = b"a" * 8192
        hash_a = XetHasher.compute_chunk_hash(chunk_a)
        xorb = Xorb()
        xorb.add_chunk(hash_a, chunk_a)
        xorb_bytes = xorb.serialize()
        xorb_hash = xorb.get_xorb_hash()
        store.put_xorb(xorb_hash, xorb_bytes)

        # Upload a footerless upload shard (include_footer=False)
        upload_shard = XetShard()
        upload_shard.add_xorb_info(
            XorbInfo(
                xorb_hash=xorb_hash,
                chunks=[XorbChunkEntry(hash_a, 0, len(chunk_a))],
                num_bytes_in_cas=len(chunk_a),
                num_bytes_on_disk=len(xorb_bytes),
            )
        )
        store.put_shard(upload_shard.serialize(include_footer=False, hmac_key=None))
        assert len(store._keyed_shards) == 0

        # Dedup miss on unknown chunk returns None immediately without reading upload shards
        unknown_hash = XetHasher.compute_chunk_hash(b"unknown")
        assert store.shard_for_chunk(unknown_hash) is None

        # Chunk layout header parser matches Xorb.chunk_byte_ranges
        comp_ranges, uncomp_sizes = store.get_xorb_chunk_layout(xorb_hash)
        assert comp_ranges == Xorb.chunk_byte_ranges(xorb_bytes)
        assert uncomp_sizes == [len(chunk_a)]
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 4. Hub Auth Scopes, Path Traversal Guards, Private Flag, deletedFile & Preupload
# ---------------------------------------------------------------------------


def test_hub_repo_path_and_oid_validation_blocks_traversal() -> None:
    """validate_repo_path and validate_oid reject traversal sequences and malformed hashes."""
    assert (
        validate_repo_path("weights/model.safetensors") == "weights/model.safetensors"
    )
    for bad_path in (
        "../etc/passwd",
        "sub/../../secret",
        "dir\\evil.bin",
        "null\x00byte",
        "",
    ):
        with pytest.raises(ValueError):
            validate_repo_path(bad_path)

    valid_oid = "a" * 64
    assert validate_oid(valid_oid) == valid_oid
    for bad_oid in ("../" + "a" * 61, "G" * 64, "a" * 63, ""):
        with pytest.raises(ValueError):
            validate_oid(bad_oid)


@pytest.mark.asyncio
async def test_hub_auth_scopes_private_repo_deleted_file_and_preupload(
    tmp_path: Path,
) -> None:
    """Hub enforces TokenAuth scopes, persists private=True, deletes files in commit, and switches preupload >=1MiB to lfs."""
    app = create_hub_app(tmp_path / "hub_sec", tokens=TOKENS, secret=b"h" * 32)
    tc = TestClient(TestServer(app))
    await tc.start_server()
    w_hdr = {"Authorization": "Bearer writer-token"}
    r_hdr = {"Authorization": "Bearer reader-token"}

    try:
        # 1. Anonymous & reader rejected on write endpoints
        async with tc.post(
            "/api/repos/create", json={"name": "sec/priv", "private": True}
        ) as r:
            assert r.status == 401
        async with tc.post(
            "/api/repos/create",
            headers=r_hdr,
            json={"name": "sec/priv", "private": True},
        ) as r:
            assert r.status == 401

        # 2. Writer creates private repo; repo_info reflects private=True
        async with tc.post(
            "/api/repos/create",
            headers=w_hdr,
            json={"name": "sec/priv", "type": "model", "private": True},
        ) as r:
            assert r.status in (200, 201)

        async with tc.get("/api/models/sec/priv", headers=r_hdr) as r:
            assert r.status == 200
            info = await r.json()
            assert info["private"] is True

        # 3. Preupload returns "regular" for <1 MiB and "lfs" for >=1 MiB
        async with tc.post(
            "/api/models/sec/priv/preupload/main",
            headers=w_hdr,
            json={
                "files": [
                    {"path": "README.md", "size": 512},
                    {"path": "weights.safetensors", "size": 1_048_576},
                ]
            },
        ) as r:
            assert r.status == 200
            pre = await r.json()
            modes = {f["path"]: f["uploadMode"] for f in pre["files"]}
            assert modes["README.md"] == "regular"
            assert modes["weights.safetensors"] == "lfs"

        # 4. Path traversal rejected on upload (400)
        async with tc.put(
            "/api/models/sec/priv/upload/..%2F..%2Fevil.txt",
            headers=w_hdr,
            data=b"nope",
        ) as r:
            assert r.status in (400, 404)

        # 5. Commit adds two files, then deletedFile removes one
        add_ops = [
            {"key": "header", "value": {"summary": "init"}},
            {
                "key": "file",
                "value": {
                    "path": "keep.txt",
                    "content": base64.b64encode(b"stay").decode(),
                },
            },
            {
                "key": "file",
                "value": {
                    "path": "temp.txt",
                    "content": base64.b64encode(b"gone").decode(),
                },
            },
        ]
        async with tc.post(
            "/api/models/sec/priv/commit/main",
            headers=w_hdr,
            data="\n".join(json.dumps(op) for op in add_ops),
        ) as r:
            assert r.status == 200

        del_ops = [
            {"key": "header", "value": {"summary": "remove temp"}},
            {"key": "deletedFile", "value": {"path": "temp.txt"}},
        ]
        async with tc.post(
            "/api/models/sec/priv/commit/main",
            headers=w_hdr,
            data="\n".join(json.dumps(op) for op in del_ops),
        ) as r:
            assert r.status == 200

        async with tc.get("/sec/priv/resolve/main/temp.txt", headers=r_hdr) as r:
            assert r.status == 404
        async with tc.get("/sec/priv/resolve/main/keep.txt", headers=r_hdr) as r:
            assert r.status == 200
            assert await r.read() == b"stay"
    finally:
        await tc.close()


# ---------------------------------------------------------------------------
# 5. XetDeduplication WAL Mode, Buffered Read Timestamps & Single-Tx File Indexing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_xet_deduplication_wal_buffered_reads_and_single_tx_index(
    tmp_path: Path,
) -> None:
    """Verify WAL journal mode, buffered last_accessed on hot reads, and batched streaming index."""
    db_path = tmp_path / "dedup" / "xet_dedup.db"
    dedup = XetDeduplication(cache_db_path=db_path)
    try:
        assert dedup.db is not None
        journal = dedup.db.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(journal).lower() == "wal"

        sample = tmp_path / "sample.bin"
        payload = (
            bytes(range(256)) * 800
        )  # ~200 KiB (>131 KiB MAX_CHUNK_SIZE -> >=2 chunks)
        sample.write_bytes(payload)

        meta = await dedup.index_file_streaming(sample, "sample.bin")
        assert meta.total_size == len(payload)
        assert len(meta.chunk_hashes) >= 2

        first_hash = meta.chunk_hashes[0]
        info_before = dedup.get_chunk_info(first_hash)
        assert info_before is not None

        # Hot read buffers timestamp in _pending_access_updates and overlays in get_chunk_info
        raw_chunk = await dedup.get_chunk_data(first_hash)
        assert raw_chunk is not None and len(raw_chunk) > 0
        assert first_hash in dedup._pending_access_updates

        info_after = dedup.get_chunk_info(first_hash)
        assert info_after is not None
        assert info_after["last_accessed"] >= info_before["last_accessed"]
    finally:
        dedup.close()

    # After close(), pending timestamps are flushed cleanly to SQLite
    with sqlite3.connect(str(db_path)) as ext_conn:
        row = ext_conn.execute(
            "SELECT last_accessed FROM chunks WHERE hash = ?",
            (first_hash,),
        ).fetchone()
        assert row is not None and row[0] > 0
