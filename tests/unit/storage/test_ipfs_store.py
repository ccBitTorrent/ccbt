"""Unit tests for embedded IPFS blockstore, CIDv0/CIDv1 verification, and URI parsing."""

from __future__ import annotations

from pathlib import Path

import pytest
from multiformats import CID, multihash

from ccbt.storage.ipfs_store import (
    IPFSBlockStore,
    compute_dag_json_cid_v1,
    compute_raw_cid_v1,
    is_valid_cid,
    looks_like_ipfs_input,
    parse_ipfs_ref,
    verify_cid_bytes,
)


def _encode_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _make_unixfs_pbnode(payload: bytes) -> bytes:
    """Build a minimal single-block UnixFS dag-pb PBNode wrapping ``payload``."""
    unixfs_data = (
        b"\x08\x02"
        + b"\x12"
        + _encode_varint(len(payload))
        + payload
        + b"\x18"
        + _encode_varint(len(payload))
    )
    return b"\x0a" + _encode_varint(len(unixfs_data)) + unixfs_data


def test_cid_computation_and_verification() -> None:
    """Verify CIDv1 raw, CIDv1 dag-json, and CIDv0 raw/UnixFS verification."""
    payload = b"hello content-addressed world"
    cid_raw = compute_raw_cid_v1(payload)
    assert is_valid_cid(cid_raw)
    assert verify_cid_bytes(payload, cid_raw) is True
    assert verify_cid_bytes(payload + b"!", cid_raw) is False

    manifest_cid, encoded = compute_dag_json_cid_v1({"type": "file", "size": 5})
    assert is_valid_cid(manifest_cid)
    assert verify_cid_bytes(encoded, manifest_cid) is True
    assert verify_cid_bytes(b"{}", manifest_cid) is False

    # CIDv0 UnixFS single-block PBNode verification against unwrapped file bytes
    pb_bytes = _make_unixfs_pbnode(payload)
    digest = multihash.digest(pb_bytes, "sha2-256")
    cid_v0 = str(CID("base58btc", 0, "dag-pb", digest))
    assert cid_v0.startswith("Qm")
    assert is_valid_cid(cid_v0)
    assert verify_cid_bytes(pb_bytes, cid_v0) is True
    assert verify_cid_bytes(payload, cid_v0) is True
    assert verify_cid_bytes(b"tampered", cid_v0) is False


def test_parse_ipfs_ref_and_detection() -> None:
    """Verify IPFS reference parsing across URIs, paths, gateways, and raw CIDs."""
    cid = compute_raw_cid_v1(b"sample")

    assert parse_ipfs_ref(cid) == (cid, "")
    assert parse_ipfs_ref(f"ipfs://{cid}/docs/readme.md") == (cid, "docs/readme.md")
    assert parse_ipfs_ref(f"/ipfs/{cid}/nested/file.txt") == (cid, "nested/file.txt")
    assert parse_ipfs_ref(f"https://ipfs.io/ipfs/{cid}/img.png?download=1") == (
        cid,
        "img.png",
    )
    assert parse_ipfs_ref(f"cid:{cid}") == (cid, "")

    assert looks_like_ipfs_input(cid) is True
    assert looks_like_ipfs_input(f"ipfs://{cid}") is True
    assert looks_like_ipfs_input(f"/ipfs/{cid}") is True
    assert looks_like_ipfs_input(f"https://dweb.link/ipfs/{cid}") is True
    assert looks_like_ipfs_input("magnet:?xt=urn:btih:1234") is False
    assert looks_like_ipfs_input("ubuntu.torrent") is False
    assert looks_like_ipfs_input("") is False


def test_blockstore_chunked_file_and_pin_persistence(tmp_path: Path) -> None:
    """Verify multi-chunk file storage, retrieval, pin persistence, and GC."""
    store_dir = tmp_path / "ipfs_store"
    store = IPFSBlockStore(store_dir)

    # 608 KiB payload -> split into 3 chunks + dag-json manifest
    big_data = (b"0123456789abcdef" * 1024) * 38
    entry = store.put_bytes(big_data, name="large.bin", pin=True)
    assert entry["size"] == len(big_data)
    assert len(entry["blocks"]) >= 3
    assert entry["pinned"] is True
    assert store.get_bytes(entry["cid"]) == big_data

    # Add an unpinned small item
    temp_entry = store.put_bytes(b"ephemeral", name="temp.txt", pin=False)
    assert store.has_cid(temp_entry["cid"]) is True

    # Reload store from disk and verify pin state persisted
    reloaded = IPFSBlockStore(store_dir)
    assert reloaded.is_pinned(entry["cid"]) is True
    assert reloaded.is_pinned(temp_entry["cid"]) is False
    assert reloaded.get_bytes(entry["cid"]) == big_data

    # Garbage collect unpinned entries
    gc_res = reloaded.gc_unpinned()
    assert gc_res["removed_entries"] >= 1
    assert reloaded.has_cid(entry["cid"]) is True
    assert reloaded.has_cid(temp_entry["cid"]) is False


def test_blockstore_directory_roundtrip_and_export(tmp_path: Path) -> None:
    """Verify recursive directory ingestion, subpath lookup, and export."""
    src_dir = tmp_path / "dataset"
    (src_dir / "sub").mkdir(parents=True)
    (src_dir / "alpha.txt").write_bytes(b"alpha-bytes")
    (src_dir / "sub" / "beta.bin").write_bytes(b"\x00\x01\x02\x03")

    store = IPFSBlockStore(tmp_path / "store")
    dir_entry = store.put_path(src_dir, pin=True)
    assert dir_entry["is_dir"] is True
    assert dir_entry["pinned"] is True

    dir_cid = dir_entry["cid"]
    # Subpath retrieval
    assert store.get_bytes(f"ipfs://{dir_cid}/alpha.txt") == b"alpha-bytes"
    assert store.get_bytes(f"/ipfs/{dir_cid}/sub/beta.bin") == b"\x00\x01\x02\x03"

    # Full directory export
    out_dir = tmp_path / "exported_dataset"
    exported = store.export_to_path(dir_cid, out_dir)
    assert exported == out_dir
    assert (out_dir / "alpha.txt").read_bytes() == b"alpha-bytes"
    assert (out_dir / "sub" / "beta.bin").read_bytes() == b"\x00\x01\x02\x03"

    # Single subpath export
    single_out = tmp_path / "just_beta.bin"
    store.export_to_path(f"ipfs://{dir_cid}/sub/beta.bin", single_out)
    assert single_out.read_bytes() == b"\x00\x01\x02\x03"


def test_blockstore_rejects_invalid_ref() -> None:
    """Verify empty or non-IPFS HTTP URLs raise ValueError."""
    with pytest.raises(ValueError, match="Empty IPFS reference"):
        parse_ipfs_ref("   ")
    with pytest.raises(ValueError, match="/ipfs/"):
        parse_ipfs_ref("https://example.com/regular/page")
