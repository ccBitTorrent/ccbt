"""Interactive XET Share / Tonic / Allowlist / Workspace Policy screen."""

from __future__ import annotations

import json
from typing import Any, ClassVar, Optional

from rich.panel import Panel
from rich.table import Table

from ccbt.interface.commands.executor import CommandExecutor
from ccbt.interface.screens.base import MonitoringScreen
from ccbt.interface.screens.monitoring.domains import parse_domain_kwargs

try:
    from textual.app import ComposeResult
    from textual.containers import Horizontal, Vertical
    from textual.widgets import Button, DataTable, Footer, Header, Input, Static
except ImportError:  # pragma: no cover
    ComposeResult = Any  # type: ignore[misc, assignment]
    Horizontal = object  # type: ignore[misc, assignment]
    Vertical = object  # type: ignore[misc, assignment]
    Button = object  # type: ignore[misc, assignment]
    DataTable = object  # type: ignore[misc, assignment]
    Footer = object  # type: ignore[misc, assignment]
    Header = object  # type: ignore[misc, assignment]
    Input = object  # type: ignore[misc, assignment]
    Static = object  # type: ignore[misc, assignment]


class XetShareScreen(MonitoringScreen):  # type: ignore[misc]
    """Interactive screen exposing all ``xet.*`` share, tonic, sync, and allowlist commands."""

    COMMANDS: ClassVar[tuple[str, ...]] = (
        "xet.enable",
        "xet.disable",
        "xet.status",
        "xet.get_config",
        "xet.set_port",
        "xet.cache_stats",
        "xet.cache_info",
        "xet.cache_cleanup",
        "xet.list_xet_folders",
        "xet.add_xet_folder",
        "xet.remove_xet_folder",
        "xet.get_xet_folder_status",
        "xet.get_xet_folder_metadata_bytes",
        "xet.get_xet_discovery_status",
        "xet.create_tonic",
        "xet.share_folder",
        "xet.generate_link",
        "xet.get_share_link",
        "xet.get_file_tree",
        "xet.sync",
        "xet.get_sync_mode",
        "xet.set_sync_mode",
        "xet.set_sync_mode_by_key",
        "xet.set_xet_workspace_policy",
        "xet.allowlist_add",
        "xet.allowlist_remove",
        "xet.allowlist_list",
        "xet.allowlist_alias_add",
        "xet.allowlist_alias_set",
        "xet.allowlist_alias_remove",
        "xet.allowlist_alias_list",
        "xet.get_magic",
        "xet.set_magic",
    )

    BINDINGS: ClassVar[list[tuple[str, str, str]]] = [
        ("escape", "back", "Back"),
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("x", "execute_selected", "Execute"),
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialize interactive XET Share / Tonic screen."""
        super().__init__(*args, **kwargs)
        self._populated: bool = False
        self._last_exec_summary: str = ""

    def compose(self) -> ComposeResult:  # pragma: no cover
        """Compose live XET summary, command selector table, and argument runner."""
        yield Header()
        with Vertical():
            yield Static(id="xet_share_panel")
            yield DataTable(id="xet_commands_table", zebra_stripes=True)
            with Horizontal(id="xet_action_bar"):
                yield Input(
                    placeholder='Args: folder_path=/data/ws sync_mode=best_effort or {"folder_key": "..."}',
                    id="xet_args_input",
                )
                yield Button("Execute", id="xet_exec_btn", variant="primary")
                yield Button("Refresh", id="xet_refresh_btn", variant="default")
            yield Static(id="xet_exec_output")
        yield Footer()

    def _ensure_ready(self) -> None:
        if getattr(self, "_command_executor", None) is None:
            app_exec = getattr(getattr(self, "app", None), "_command_executor", None)
            self._command_executor = app_exec or CommandExecutor(self.session)
        if getattr(self, "_data_provider", None) is None:
            self._data_provider = getattr(
                getattr(self, "app", None), "_data_provider", None
            )
        if not self._populated:
            try:
                cmd_table = self.query_one("#xet_commands_table", DataTable)
                cmd_table.clear(columns=True)
                cmd_table.add_columns("#", "XET Command", "Type")
                cmd_table.cursor_type = "row"
                for idx, cmd in enumerate(self.COMMANDS, start=1):
                    kind = (
                        "Query"
                        if any(
                            t in cmd
                            for t in (".list", ".get_", ".status", "stats", "info")
                        )
                        else "Action"
                    )
                    cmd_table.add_row(str(idx), cmd, kind, key=cmd)
                self._populated = True
            except Exception:
                pass

    def get_selected_command(self) -> Optional[str]:
        """Return currently highlighted ``xet.*`` command."""
        try:
            cmd_table = self.query_one("#xet_commands_table", DataTable)
            idx = int(getattr(cmd_table, "cursor_row", 0) or 0)
            if 0 <= idx < len(self.COMMANDS):
                return self.COMMANDS[idx]
        except Exception:
            pass
        return self.COMMANDS[0] if self.COMMANDS else None

    async def _refresh_data(self, **_overrides: Any) -> None:  # pragma: no cover
        self._ensure_ready()
        panel = self.query_one("#xet_share_panel", Static)
        out = self.query_one("#xet_exec_output", Static)

        folders: list[dict[str, Any]] = []
        discovery: dict[str, Any] = {}
        try:
            if self._data_provider is not None and hasattr(
                self._data_provider, "list_xet_folders"
            ):
                folders = await self._data_provider.list_xet_folders()
                discovery = await self._data_provider.get_xet_discovery_status()
            elif self._command_executor is not None:
                fres = await self._command_executor.execute_command(
                    "xet.list_xet_folders"
                )
                if getattr(fres, "success", False) and isinstance(fres.data, dict):
                    folders = list(fres.data.get("folders", []))
        except Exception:
            pass

        table = Table(title="XET Workspaces & Discovery", expand=True)
        table.add_column("Metric / Workspace", style="cyan")
        table.add_column("Status / Details", style="green")
        table.add_row("Synced Workspaces", str(len(folders)))
        if discovery:
            healthy = [
                k
                for k, v in discovery.items()
                if (isinstance(v, dict) and v.get("enabled")) or v == "enabled"
            ]
            table.add_row(
                "Active Discovery Backends",
                ", ".join(healthy) if healthy else "none",
            )
        for folder in folders[:8]:
            key = str(folder.get("folder_key", "?"))[:16]
            fpath = str(folder.get("folder_path", "?"))
            smode = str(folder.get("sync_mode", "best_effort"))
            table.add_row(f"Workspace {key}", f"{fpath} ({smode})")

        panel.update(Panel(table, title="XET Share / Tonic / Allowlist"))
        out.update(
            Panel(
                self._last_exec_summary
                or "Select an xet.* command above, enter optional key=value args, and press x or click Execute.",
                title="XET Command Output",
            )
        )

    async def action_refresh(self) -> None:
        """Refresh XET Share screen."""
        await self._refresh_data()

    async def action_execute_selected(self) -> None:
        """Execute currently selected ``xet.*`` command with parsed arguments."""
        cmd = self.get_selected_command()
        if not cmd:
            return
        raw_args = ""
        try:
            raw_args = self.query_one("#xet_args_input", Input).value
        except Exception:
            raw_args = ""
        try:
            kwargs = parse_domain_kwargs(raw_args)
        except ValueError as exc:
            self._last_exec_summary = f"[red]Invalid arguments:[/red] {exc}"
            await self._refresh_data()
            return
        try:
            res = await self.run_xet(cmd, **kwargs)
            if res is None:
                self._last_exec_summary = f"No command executor attached for {cmd}."
            elif getattr(res, "success", False):
                formatted = json.dumps(getattr(res, "data", None), default=str)
                self._last_exec_summary = f"[green]OK[/green] {cmd}: {formatted[:320]}"
            else:
                self._last_exec_summary = (
                    f"[red]FAILED[/red] {cmd}: {getattr(res, 'error', 'unknown error')}"
                )
        except Exception as exc:
            self._last_exec_summary = f"[red]ERROR[/red] {cmd}: {exc}"
        await self._refresh_data()

    async def on_button_pressed(self, event: Any) -> None:  # pragma: no cover
        """Handle Execute / Refresh buttons."""
        bid = getattr(getattr(event, "button", None), "id", "")
        if bid == "xet_exec_btn":
            await self.action_execute_selected()
        elif bid == "xet_refresh_btn":
            await self.action_refresh()

    async def on_data_table_row_selected(self, event: Any) -> None:  # pragma: no cover
        """Execute selected command row on Enter."""
        if (
            getattr(getattr(event, "data_table", None), "id", "")
            == "xet_commands_table"
        ):
            await self.action_execute_selected()

    async def run_xet(self, command: str, **kwargs: Any) -> Any:
        """Execute a validated ``xet.*`` command via the screen executor."""
        if command not in self.COMMANDS:
            raise ValueError(command)
        self._ensure_ready()
        if self._command_executor:
            return await self._command_executor.execute_command(command, **kwargs)
        return None
