"""Pilot and unit tests for XET and IPFS surfacing across the TUI interface."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from textual.app import App

from ccbt.interface.screens.config.global_config import GlobalConfigMainScreen
from ccbt.interface.screens.dialogs import QuickAddTorrentScreen
from ccbt.interface.screens.ipfs_tab import IpfsTabContent
from ccbt.interface.screens.monitoring.ipfs import IPFSManagementScreen
from ccbt.interface.screens.monitoring.xet_share import XetShareScreen
from ccbt.interface.screens.xet_tab import XetTabContent
from ccbt.interface.widgets.config_wrapper import ConfigScreenWrapper
from ccbt.interface.widgets.tabbed_interface import MainTabsContainer
from ccbt.storage.ipfs_store import compute_raw_cid_v1
from tests.unit.interface.fakes import FakeDataProvider, FakeExecutor


def _fake_session() -> MagicMock:
    s = MagicMock()
    s.torrents = {}
    return s


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (120, 40)])
async def test_main_tabs_container_surfaces_xet_and_ipfs_tabs(
    size: tuple[int, int],
) -> None:
    """Verify MainTabsContainer mounts XetTabContent and IpfsTabContent cleanly."""
    dp = FakeDataProvider()
    ex = FakeExecutor()
    session = _fake_session()

    class _HostApp(App[None]):
        def compose(self):
            yield MainTabsContainer(
                session,  # type: ignore[arg-type]
                data_provider=dp,  # type: ignore[arg-type]
                command_executor=ex,  # type: ignore[arg-type]
            )

    app = _HostApp()
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        await pilot.pause()
        tabs = app.query_one(MainTabsContainer)
        if tabs._torrent_insight_content is None:
            tabs._initialize_tabs()

        # Switch to XET tab
        tabs._load_insight_tab_content("tab-xet")
        await pilot.pause()
        xet_tab = app.query_one(XetTabContent)
        await xet_tab.refresh_xet()
        assert xet_tab.query_one("#xet-tab-folders-table") is not None

        # Switch to IPFS tab
        tabs._load_insight_tab_content("tab-ipfs")
        await pilot.pause()
        ipfs_tab = app.query_one(IpfsTabContent)
        await ipfs_tab.refresh_ipfs()
        assert ipfs_tab.query_one("#ipfs-tab-content-table") is not None


@pytest.mark.asyncio
async def test_ipfs_management_screen_interactive_commands() -> None:
    """Verify IPFSManagementScreen renders status/tables and executes ipfs.* commands."""
    dp = FakeDataProvider()
    ex = FakeExecutor()
    session = _fake_session()

    class _HostApp(App[None]):
        _data_provider = dp
        _command_executor = ex

    app = _HostApp()
    async with app.run_test(size=(120, 40)) as pilot:
        screen = IPFSManagementScreen(session)  # type: ignore[arg-type]
        await app.push_screen(screen)
        await pilot.pause()

        screen.query_one("#ipfs_primary_input").value = "/tmp/example.bin"
        await screen.action_add()
        await screen.action_pin()
        await screen.action_unpin()
        await screen.action_find_providers()
        await screen.action_enable_ipfs()
        await screen.action_disable_ipfs()

        called_cmds = [cmd for cmd, _kwargs in ex.calls]
        assert "ipfs.add" in called_cmds
        assert "ipfs.pin" in called_cmds
        assert "ipfs.unpin" in called_cmds
        assert "ipfs.find_providers" in called_cmds
        assert "ipfs.enable" in called_cmds
        assert "ipfs.disable" in called_cmds


@pytest.mark.asyncio
async def test_xet_share_screen_interactive_execution() -> None:
    """Verify XetShareScreen populates commands and executes selected xet.* command."""
    dp = FakeDataProvider()
    ex = FakeExecutor()
    session = _fake_session()

    class _HostApp(App[None]):
        _data_provider = dp
        _command_executor = ex

    app = _HostApp()
    async with app.run_test(size=(120, 40)) as pilot:
        screen = XetShareScreen(session)  # type: ignore[arg-type]
        await app.push_screen(screen)
        await pilot.pause()

        assert screen.get_selected_command() == "xet.enable"
        screen.query_one("#xet_args_input").value = ""
        await screen.action_execute_selected()
        assert any(cmd == "xet.enable" for cmd, _ in ex.calls)


@pytest.mark.asyncio
async def test_quick_add_dispatches_ipfs_and_tonic_inputs() -> None:
    """Verify QuickAddTorrentScreen routes ipfs:// and tonic?: inputs to their executors."""
    dp = FakeDataProvider()
    ex = FakeExecutor()
    dashboard = MagicMock()
    dashboard._command_executor = ex
    dashboard._data_provider = dp
    session = _fake_session()

    cid = compute_raw_cid_v1(b"quick-add-ipfs")
    modal = QuickAddTorrentScreen(session, dashboard)  # type: ignore[arg-type]
    modal.dismiss = MagicMock()  # type: ignore[method-assign]

    await modal._submit_add(f"ipfs://{cid}")
    assert any(cmd == "ipfs.get" for cmd, _ in ex.calls)
    modal.dismiss.assert_called_once()

    modal2 = QuickAddTorrentScreen(session, dashboard)  # type: ignore[arg-type]
    modal2.dismiss = MagicMock()  # type: ignore[method-assign]
    await modal2._submit_add("tonic?:xt=urn:xet:demo123")
    assert any(cmd == "xet.add_xet_folder" for cmd, _ in ex.calls)
    modal2.dismiss.assert_called_once()


@pytest.mark.asyncio
async def test_config_screens_expose_disk_xet_xet_sync_and_ipfs() -> None:
    """Verify both GlobalConfigMainScreen and ConfigScreenWrapper list disk.xet, xet_sync, and ipfs."""
    dp = FakeDataProvider()
    ex = FakeExecutor()
    session = _fake_session()

    class _WrapperApp(App[None]):
        def compose(self):
            yield ConfigScreenWrapper("global", dp, ex)  # type: ignore[arg-type]

    app = _WrapperApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        wrapper = app.query_one(ConfigScreenWrapper)
        assert wrapper._sections_table is not None
        keys = {str(rk.value if hasattr(rk, "value") else rk) for rk in wrapper._sections_table.rows}
        assert "disk.xet" in keys
        assert "xet_sync" in keys
        assert "ipfs" in keys

    class _GlobalApp(App[None]):
        pass

    gapp = _GlobalApp()
    async with gapp.run_test(size=(120, 40)) as pilot:
        screen = GlobalConfigMainScreen(session)  # type: ignore[arg-type]
        await gapp.push_screen(screen)
        await pilot.pause()
        tbl = screen.query_one("#sections")
        gkeys = {str(rk.value if hasattr(rk, "value") else rk) for rk in tbl.rows}
        assert "disk.xet" in gkeys
        assert "xet_sync" in gkeys
        assert "ipfs" in gkeys
