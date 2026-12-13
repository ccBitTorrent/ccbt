"""Unit tests for IPFSProtocol embedded mode, HTTP gateway fallback, and Kubo RPC."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import ipfshttpclient.exceptions
import pytest

from ccbt.protocols.base import ProtocolState
from ccbt.protocols.ipfs import IPFSProtocol, _KuboHttpRpcClient
from ccbt.storage.ipfs_store import compute_raw_cid_v1


@pytest.mark.asyncio
async def test_embedded_mode_file_and_directory_lifecycle(tmp_path: Path) -> None:
    """Verify IPFSProtocol works end-to-end without an external Kubo daemon."""
    proto = IPFSProtocol(
        enable_local_fallback=True,
        store_path=tmp_path / "ipfs_blocks",
    )
    proto.activate_embedded()

    assert proto.state == ProtocolState.CONNECTED
    status = proto.get_status_summary()
    assert status["enabled"] is True
    assert status["mode"] == "embedded_gateway"
    assert status["local_fallback_active"] is True

    # Raw bytes add/get/pin/unpin
    cid = await proto.add_content(b"embedded ipfs payload", pin=False)
    assert cid == compute_raw_cid_v1(b"embedded ipfs payload")
    assert await proto.get_content(cid) == b"embedded ipfs payload"

    assert await proto.pin_content(cid) is True
    all_stats = proto.get_all_content_stats()
    assert all_stats[cid]["pinned"] is True

    assert await proto.unpin_content(cid) is True
    assert proto.get_all_content_stats()[cid]["pinned"] is False

    # Recursive directory add + export via get_to_path
    src_dir = tmp_path / "folder"
    (src_dir / "nested").mkdir(parents=True)
    (src_dir / "hello.txt").write_text("hello ipfs", encoding="utf-8")
    (src_dir / "nested" / "data.bin").write_bytes(b"\xde\xad\xbe\xef")

    dir_info = await proto.add_path(src_dir, pin=True)
    assert dir_info["is_dir"] is True
    dir_cid = dir_info["cid"]

    export_target = tmp_path / "restored"
    result = await proto.get_to_path(f"ipfs://{dir_cid}", export_target)
    assert Path(result["output_path"]) == export_target
    assert (export_target / "hello.txt").read_text(encoding="utf-8") == "hello ipfs"
    assert (export_target / "nested" / "data.bin").read_bytes() == b"\xde\xad\xbe\xef"

    await proto.stop()
    assert proto.state == ProtocolState.DISCONNECTED


@pytest.mark.asyncio
async def test_gateway_retrieval_verifies_cid_and_rejects_tampering(
    tmp_path: Path,
) -> None:
    """Verify HTTP gateway retrieval cryptographically checks CID digests."""
    proto = IPFSProtocol(
        enable_local_fallback=True,
        store_path=tmp_path / "gw_store",
    )
    proto.ipfs_gateway_urls = ["https://example-gw.invalid/ipfs/"]
    proto.activate_embedded()

    expected = b"verified gateway content"
    cid = compute_raw_cid_v1(expected)

    class _FakeResp:
        def __init__(self, status: int, body: bytes) -> None:
            self.status = status
            self._body = body

        async def read(self) -> bytes:
            return self._body

        async def __aenter__(self) -> _FakeResp:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _FakeSession:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def get(self, url: str) -> _FakeResp:
            return _FakeResp(200, self._body)

        async def __aenter__(self) -> _FakeSession:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    # 1) Tampered gateway bytes MUST be rejected
    with patch(
        "aiohttp.ClientSession",
        side_effect=lambda **kw: _FakeSession(b"tampered-bytes"),
    ):
        bad = await proto.get_content(cid)
        assert bad is None

    # 2) Authentic gateway bytes MUST succeed and be cached in local store
    with patch(
        "aiohttp.ClientSession",
        side_effect=lambda **kw: _FakeSession(expected),
    ):
        good = await proto.get_content(cid)
        assert good == expected

    assert proto._local_store is not None
    assert proto._local_store.get_bytes(cid) == expected


@pytest.mark.asyncio
async def test_connect_peer_multiaddr_and_find_providers(tmp_path: Path) -> None:
    """Verify multiaddr parsing, peer tracking, and provider lookup in embedded mode."""
    proto = IPFSProtocol(
        enable_local_fallback=True,
        store_path=tmp_path / "peer_store",
    )
    proto.activate_embedded()

    cid = await proto.add_content(b"provider-test", pin=True)
    providers = await proto.find_providers(cid)
    assert "local-blockstore" in providers

    ok = await proto.connect_multiaddr(
        "/ip4/104.131.131.82/tcp/4001/p2p/12D3KooWExamplePeerId"
    )
    assert ok is True
    assert "12D3KooWExamplePeerId" in proto.ipfs_peers

    await proto.disconnect_peer("12D3KooWExamplePeerId")
    assert "12D3KooWExamplePeerId" not in proto.ipfs_peers


@pytest.mark.asyncio
async def test_kubo_http_rpc_client_fallback_on_version_mismatch(
    tmp_path: Path,
) -> None:
    """Verify IPFSProtocol falls back to _KuboHttpRpcClient on VersionMismatch."""
    proto = IPFSProtocol(
        enable_local_fallback=True,
        store_path=tmp_path / "kubo_fallback",
    )
    proto.ipfs_api_url = "http://127.0.0.1:5001"

    fake_rpc = MagicMock(spec=_KuboHttpRpcClient)
    fake_rpc.id.return_value = {
        "ID": "12D3KooWKuboModern",
        "Addresses": ["/ip4/127.0.0.1/tcp/4001"],
    }

    with (
        patch(
            "ipfshttpclient.connect",
            side_effect=ipfshttpclient.exceptions.VersionMismatch("0.28.0", "0.4.22", "0.8.0"),
        ),
        patch("ccbt.protocols.ipfs._KuboHttpRpcClient", return_value=fake_rpc),
    ):
        await proto._connect_to_ipfs_network(timeout_override=1.0)
        assert proto._ipfs_connected is True
        assert proto._ipfs_client is fake_rpc
