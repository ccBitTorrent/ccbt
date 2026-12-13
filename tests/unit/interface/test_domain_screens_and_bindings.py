"""Unit & Textual Pilot tests for safe keybindings, concise footer, and interactive DomainScreen execution."""

from __future__ import annotations

from typing import Optional

import pytest
from textual.app import App
from textual.widgets import DataTable, Input

import ccbt.interface.bindings as bindings_mod
from ccbt.interface.bindings import (
    BINDING_SPECS,
    footer_bindings,
    primary_footer_bindings,
)
from ccbt.interface.screens.monitoring.domains import (
    CasHubManagementScreen,
    QueueManagementScreen,
    SecurityManagementScreen,
    parse_domain_kwargs,
)
from ccbt.interface.terminal_dashboard import TerminalDashboard
from tests.unit.interface.fakes import FakeDataProvider, FakeExecutor

pytestmark = [pytest.mark.unit, pytest.mark.interface]


# ---------------------------------------------------------------------------
# 1. Keybinding Collision Safety, Primary Footer & Dynamic Localization
# ---------------------------------------------------------------------------


def test_bindings_avoid_ascii_control_collisions_and_localize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ctrl+i (Tab) and ctrl+m (Enter) must never appear in BINDING_SPECS; f2 and ctrl+y replace them."""
    bound_keys = {spec.key for spec in BINDING_SPECS}
    assert "ctrl+i" not in bound_keys, "ctrl+i collides with Tab in legacy terminals"
    assert "ctrl+m" not in bound_keys, "ctrl+m collides with Enter in legacy terminals"

    by_action = {spec.action: spec.key for spec in BINDING_SPECS}
    assert by_action["navigation_menu"] == "f2"
    assert by_action["ipfs_management"] == "ctrl+y"

    # Primary footer stays concise for 80x24 while TerminalDashboard keeps every shortcut active
    primary = primary_footer_bindings()
    all_footer = footer_bindings()
    assert 6 <= len(primary) <= 12
    assert len(all_footer) == len(BINDING_SPECS)
    assert len(TerminalDashboard.BINDINGS) >= len(BINDING_SPECS)

    # Dynamic gettext _() evaluation
    monkeypatch.setattr(bindings_mod, "_", lambda s: f"[FR]{s}")
    localized = primary_footer_bindings()
    assert all(desc.startswith("[FR]") for _k, _a, desc in localized)


# ---------------------------------------------------------------------------
# 2. Domain Kwargs Parser
# ---------------------------------------------------------------------------


def test_parse_domain_kwargs_supports_key_value_and_json() -> None:
    """parse_domain_kwargs parses empty strings, typed key=value tokens, and JSON objects."""
    assert parse_domain_kwargs("") == {}
    assert parse_domain_kwargs("   ") == {}
    assert parse_domain_kwargs('{"info_hash": "abcd", "limit": 10}') == {
        "info_hash": "abcd",
        "limit": 10,
    }
    assert parse_domain_kwargs(
        'info_hash=deadbeef priority="high" limit=5 force=true ratio=1.5'
    ) == {
        "info_hash": "deadbeef",
        "priority": "high",
        "limit": 5,
        "force": True,
        "ratio": 1.5,
    }

    with pytest.raises(ValueError):
        parse_domain_kwargs("missing_equals_sign")
    with pytest.raises(ValueError):
        parse_domain_kwargs("[1, 2, 3]")


# ---------------------------------------------------------------------------
# 3. Interactive DomainScreen Pilot Execution
# ---------------------------------------------------------------------------


class _ScreenHostApp(App):
    def __init__(self, screen_cls):
        super().__init__()
        self._data_provider = FakeDataProvider()
        self._command_executor = FakeExecutor()
        self._screen_cls = screen_cls

    def on_mount(self) -> None:
        self.push_screen(
            self._screen_cls(
                self._data_provider,
            )
        )


@pytest.mark.parametrize(
    (
        "screen_cls",
        "expected_list_cmd",
        "target_row_idx",
        "raw_args",
        "expected_cmd",
        "expected_kwargs",
    ),
    [
        (
            QueueManagementScreen,
            "queue.list",
            1,  # queue.add
            "info_hash=aaaa priority=high",
            "queue.add",
            {"info_hash": "aaaa", "priority": "high"},
        ),
        (
            SecurityManagementScreen,
            "security.get_ip_filter_stats",
            3,  # security.add_to_blacklist
            "ip=10.0.0.9",
            "security.add_to_blacklist",
            {"ip": "10.0.0.9"},
        ),
        (
            CasHubManagementScreen,
            None,
            2,  # xet.get_file_tree
            "folder_key=ws1",
            "xet.get_file_tree",
            {"folder_key": "ws1"},
        ),
    ],
)
@pytest.mark.asyncio
async def test_interactive_domain_screen_executes_selected_command_with_args(
    screen_cls,
    expected_list_cmd: Optional[str],
    target_row_idx: int,
    raw_args: str,
    expected_cmd: str,
    expected_kwargs: dict,
) -> None:
    """Users can select any command in DomainScreen, pass key=value args, and execute via action/button."""
    app = _ScreenHostApp(screen_cls)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        screen = app.screen
        await screen._refresh_data()
        await pilot.pause()

        # Verify LIST_COMMAND ran automatically during refresh when configured
        if expected_list_cmd is not None:
            executed_names = [cmd for cmd, _kw in app._command_executor.calls]
            assert expected_list_cmd in executed_names

        # Select target command row and populate arguments input
        table = screen.query_one("#domain_commands_table", DataTable)
        table.move_cursor(row=target_row_idx)
        args_input = screen.query_one("#domain_args_input", Input)
        args_input.value = raw_args
        await pilot.pause()

        assert screen.get_selected_command() == expected_cmd

        # Execute via screen action (bound to 'x')
        await screen.action_execute_selected()
        await pilot.pause()

        assert (expected_cmd, expected_kwargs) in app._command_executor.calls
        assert expected_cmd in screen._last_exec_summary
