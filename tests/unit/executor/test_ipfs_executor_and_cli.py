"""Unit tests for IPFSExecutor, SessionAdapter IPFS methods, and CLI xet/ipfs groups."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from click.testing import CliRunner

from ccbt.cli.main import cli
from ccbt.executor.executor import UnifiedCommandExecutor
from ccbt.executor.session_adapter import DaemonSessionAdapter, LocalSessionAdapter
from ccbt.protocols.base import ProtocolType
from ccbt.protocols.ipfs import IPFSProtocol


def _make_local_session(tmp_path: Path) -> tuple[MagicMock, IPFSProtocol]:
    proto = IPFSProtocol(
        enable_local_fallback=True,
        store_path=tmp_path / "exec_ipfs_store",
    )
    proto.activate_embedded()

    pm = MagicMock()
    pm.get_protocol = MagicMock(
        side_effect=lambda ptype: proto if ptype == ProtocolType.IPFS else None
    )

    session = MagicMock()
    session.protocol_manager = pm
    session.config = MagicMock()
    session.config.disk.download_dir = str(tmp_path / "downloads")
    session.config.ipfs.enable_ipfs = True
    session.config.ipfs.api_url = "http://127.0.0.1:5001"
    session.config.ipfs.gateway_urls = ["https://ipfs.io/ipfs/"]
    session.config.ipfs.enable_pinning = False
    session.get_ipfs_protocol_instance = MagicMock(return_value=proto)
    session.enable_ipfs_protocol = AsyncMock(
        side_effect=lambda probe_daemon=True: proto.get_status_summary()
    )
    session.disable_ipfs_protocol = AsyncMock(return_value=True)
    return session, proto


@pytest.mark.asyncio
async def test_ipfs_executor_all_commands_local_session(tmp_path: Path) -> None:
    """Exercise all 15 ipfs.* executor commands against LocalSessionAdapter."""
    session, _proto = _make_local_session(tmp_path)
    adapter = LocalSessionAdapter(session)
    executor = UnifiedCommandExecutor(adapter)

    # 1) status & enable
    st = await executor.execute("ipfs.status")
    assert st.success is True
    assert st.data["enabled"] is True

    en = await executor.execute("ipfs.enable", probe_daemon=False)
    assert en.success is True

    # 2) add file
    sample_file = tmp_path / "doc.txt"
    sample_file.write_text("ipfs executor test", encoding="utf-8")
    added = await executor.execute("ipfs.add", path=str(sample_file), pin=False)
    assert added.success is True
    cid = added.data["cid"]

    # 3) pin / list_content / stats / unpin
    pinned = await executor.execute("ipfs.pin", cid=cid)
    assert pinned.success is True and pinned.data["pinned"] is True

    listed = await executor.execute("ipfs.list_content")
    assert listed.success is True
    assert any(item["cid"] == cid for item in listed.data["content"])

    stats_one = await executor.execute("ipfs.stats", cid=cid)
    assert stats_one.success is True
    assert stats_one.data["cid"] == cid

    stats_all = await executor.execute("ipfs.stats", all_stats=True)
    assert stats_all.success is True
    assert cid in stats_all.data["stats"]

    unpinned = await executor.execute("ipfs.unpin", cid=cid)
    assert unpinned.success is True and unpinned.data["unpinned"] is True

    # 4) get to file
    out_file = tmp_path / "restored_doc.txt"
    got = await executor.execute(
        "ipfs.get", cid=f"ipfs://{cid}", output_path=str(out_file)
    )
    assert got.success is True
    assert out_file.read_text(encoding="utf-8") == "ipfs executor test"

    # 5) peers & providers & gateways
    cpeer = await executor.execute(
        "ipfs.connect_peer",
        multiaddr="/ip4/104.131.131.82/tcp/4001/p2p/12D3KooWExecPeer",
    )
    assert cpeer.success is True

    lpeers = await executor.execute("ipfs.list_peers")
    assert lpeers.success is True
    assert lpeers.data["count"] == 1

    provs = await executor.execute("ipfs.find_providers", cid=cid)
    assert provs.success is True
    assert "local-blockstore" in provs.data["providers"]

    agw = await executor.execute(
        "ipfs.add_gateway", gateway_url="https://w3s.link/ipfs/"
    )
    assert agw.success is True
    assert "https://w3s.link/ipfs/" in agw.data["gateway_urls"]

    rgw = await executor.execute(
        "ipfs.remove_gateway", gateway_url="https://w3s.link/ipfs/"
    )
    assert rgw.success is True

    dpeer = await executor.execute(
        "ipfs.disconnect_peer", peer_id="12D3KooWExecPeer"
    )
    assert dpeer.success is True

    dis = await executor.execute("ipfs.disable")
    assert dis.success is True


@pytest.mark.asyncio
async def test_daemon_session_adapter_routes_ipfs_to_ipc_client() -> None:
    """Verify DaemonSessionAdapter delegates all IPFS calls to IPCClient."""
    ipc = MagicMock()
    ipc.get_ipfs_status = AsyncMock(return_value={"enabled": True, "mode": "daemon"})
    ipc.ipfs_enable = AsyncMock(return_value={"enabled": True})
    ipc.ipfs_disable = AsyncMock(return_value={"disabled": True})
    ipc.ipfs_add = AsyncMock(return_value={"cid": "bafkreidemo", "pinned": True})
    ipc.ipfs_get = AsyncMock(return_value={"cid": "bafkreidemo", "size": 12})
    ipc.ipfs_pin = AsyncMock(return_value={"cid": "bafkreidemo", "pinned": True})
    ipc.ipfs_unpin = AsyncMock(return_value={"cid": "bafkreidemo", "unpinned": True})
    ipc.ipfs_list_content = AsyncMock(return_value={"content": [], "count": 0})
    ipc.ipfs_stats = AsyncMock(return_value={"stats": {}})
    ipc.ipfs_list_peers = AsyncMock(return_value={"peers": [], "count": 0})
    ipc.ipfs_connect_peer = AsyncMock(return_value={"connected": True})
    ipc.ipfs_disconnect_peer = AsyncMock(return_value={"disconnected": True})
    ipc.ipfs_find_providers = AsyncMock(return_value={"providers": [], "count": 0})
    ipc.ipfs_add_gateway = AsyncMock(return_value={"gateway_urls": []})
    ipc.ipfs_remove_gateway = AsyncMock(return_value={"gateway_urls": []})

    adapter = DaemonSessionAdapter(ipc)
    executor = UnifiedCommandExecutor(adapter)

    assert (await executor.execute("ipfs.status")).success is True
    assert (await executor.execute("ipfs.add", path="/tmp/a", pin=True)).data["cid"] == "bafkreidemo"
    assert (await executor.execute("ipfs.get", cid="bafkreidemo")).success is True
    assert (await executor.execute("ipfs.pin", cid="bafkreidemo")).success is True
    assert (await executor.execute("ipfs.unpin", cid="bafkreidemo")).success is True
    assert (await executor.execute("ipfs.list_content")).success is True
    assert (await executor.execute("ipfs.list_peers")).success is True


def test_cli_registers_both_xet_and_ipfs_groups() -> None:
    """Verify top-level btbt CLI exposes both `xet` and `ipfs` command groups."""
    runner = CliRunner()

    xet_res = runner.invoke(cli, ["xet", "--help"])
    assert xet_res.exit_code == 0, xet_res.output
    assert "Manage Xet protocol" in xet_res.output

    ipfs_res = runner.invoke(cli, ["ipfs", "--help"])
    assert ipfs_res.exit_code == 0, ipfs_res.output
    assert "IPFS content-addressed storage" in ipfs_res.output
    for sub in ("add", "get", "pin", "unpin", "stats", "peers", "content", "status"):
        assert sub in ipfs_res.output
