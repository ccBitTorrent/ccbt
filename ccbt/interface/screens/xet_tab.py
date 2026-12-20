"""Main dashboard XET tab widget.

Surfaces XET content-defined chunking, deduplication cache statistics,
discovery backend health, and active synced workspaces directly in the main
dashboard insight pane alongside Torrents and IPFS.
"""

from __future__ import annotations

import contextlib
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from rich.panel import Panel
from rich.table import Table

from ccbt.i18n import _
from ccbt.interface.content_load import schedule_widget_worker

if TYPE_CHECKING:
    from ccbt.interface.commands.executor import CommandExecutor
    from ccbt.interface.data_provider import DataProvider

try:
    from textual.containers import Container, Horizontal
    from textual.widgets import Button, DataTable, Input, Static
except ImportError:  # pragma: no cover
    Container = object  # type: ignore[misc, assignment]
    Horizontal = object  # type: ignore[misc, assignment]
    Button = object  # type: ignore[misc, assignment]
    DataTable = object  # type: ignore[misc, assignment]
    Input = object  # type: ignore[misc, assignment]
    Static = object  # type: ignore[misc, assignment]


logger = logging.getLogger(__name__)


class XetTabContent(Container):  # type: ignore[misc]
    """Embedded main-dashboard tab for XET workspaces, deduplication, and tonic sharing."""

    DEFAULT_CSS = """
    XetTabContent {
        height: 1fr;
        layout: vertical;
        overflow-y: auto;
    }
    #xet-tab-summary {
        height: auto;
        min-height: 4;
    }
    #xet-tab-folders-table {
        height: 1fr;
        min-height: 6;
    }
    #xet-tab-input-row {
        height: 3;
    }
    #xet-tab-actions {
        height: 3;
    }
    #xet-tab-feedback {
        height: auto;
        min-height: 3;
    }
    """

    def __init__(
        self,
        data_provider: DataProvider,
        command_executor: CommandExecutor,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        """Initialize XET dashboard tab."""
        super().__init__(*args, **kwargs)
        self._data_provider = data_provider
        self._command_executor = command_executor
        self._folder_keys_by_row: list[str] = []
        self._folder_paths_by_row: list[str] = []
        self._table_ready: bool = False
        self._feedback_text: str = _(
            "Enter a folder path, .tonic file, or tonic?: link above to add or share an XET workspace."
        )

    def compose(self) -> Any:  # pragma: no cover
        """Compose XET summary, workspace table, and quick action controls."""
        yield Static(id="xet-tab-summary")
        yield DataTable(id="xet-tab-folders-table", zebra_stripes=True)
        with Horizontal(id="xet-tab-input-row"):
            yield Input(
                placeholder=_("Folder path, .tonic file, or tonic?: link"),
                id="xet-tab-input",
            )
            yield Input(
                placeholder=_("Optional output folder (when joining .tonic / tonic?:)"),
                id="xet-tab-output-input",
            )
        with Horizontal(id="xet-tab-actions"):
            yield Button(_("Add / Join"), id="xet-add-btn", variant="primary")
            yield Button(_("Share"), id="xet-share-btn", variant="success")
            yield Button(_("Sync"), id="xet-sync-btn", variant="default")
            yield Button(_("Remove"), id="xet-remove-btn", variant="warning")
            yield Button(_("Enable"), id="xet-enable-btn", variant="default")
            yield Button(_("Refresh"), id="xet-refresh-btn", variant="default")
            yield Button(_("XET Sync"), id="xet-open-sync-btn", variant="default")
            yield Button(
                _("Tonic / Policy"), id="xet-open-share-btn", variant="default"
            )
        yield Static(id="xet-tab-feedback")

    def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Populate initial XET workspace data on mount."""
        self._init_table()
        schedule_widget_worker(self, self.refresh_xet(), group="xet_tab_refresh")

    def _init_table(self) -> None:
        if self._table_ready:
            return
        try:
            table = self.query_one("#xet-tab-folders-table", DataTable)  # type: ignore[attr-defined]
            table.clear(columns=True)
            table.add_columns(
                _("Key"),
                _("Folder Path"),
                _("Mode"),
                _("Status"),
                _("Peers"),
                _("Progress"),
            )
            table.cursor_type = "row"
            self._table_ready = True
        except Exception:
            pass

    def _selected_folder(self) -> tuple[Optional[str], Optional[str]]:
        try:
            table = self.query_one("#xet-tab-folders-table", DataTable)  # type: ignore[attr-defined]
            idx = int(getattr(table, "cursor_row", 0) or 0)
            if 0 <= idx < len(self._folder_keys_by_row):
                return self._folder_keys_by_row[idx], self._folder_paths_by_row[idx]
        except Exception:
            pass
        return None, None

    async def refresh_xet(self) -> None:
        """Refresh XET summary KPIs and workspace rows."""
        self._init_table()
        summary_widget = self.query_one("#xet-tab-summary", Static)  # type: ignore[attr-defined]
        feedback_widget = self.query_one("#xet-tab-feedback", Static)  # type: ignore[attr-defined]
        table = self.query_one("#xet-tab-folders-table", DataTable)  # type: ignore[attr-defined]

        folders: list[dict[str, Any]] = []
        discovery: dict[str, Any] = {}
        cfg_data: dict[str, Any] = {}
        cache_stats: dict[str, Any] = {}
        magic_info: dict[str, Any] = {}

        try:
            if hasattr(self._data_provider, "list_xet_folders"):
                folders = await self._data_provider.list_xet_folders()
            if hasattr(self._data_provider, "get_xet_discovery_status"):
                discovery = await self._data_provider.get_xet_discovery_status()
            cres = await self._command_executor.execute_command("xet.get_config")
            if getattr(cres, "success", False) and isinstance(cres.data, dict):
                cfg_data = cres.data
            sres = await self._command_executor.execute_command("xet.cache_stats")
            if getattr(sres, "success", False) and isinstance(sres.data, dict):
                cache_stats = dict(sres.data.get("stats", sres.data))
            mres = await self._command_executor.execute_command("xet.get_magic")
            if getattr(mres, "success", False) and isinstance(mres.data, dict):
                magic_info = dict(mres.data.get("default", mres.data))
        except Exception as exc:
            logger.debug("Error refreshing XET tab: %s", exc)

        enabled = bool(
            cfg_data.get("protocol_enabled") or cfg_data.get("enable_xet") or folders
        )
        active_backends = [
            name
            for name, info in discovery.items()
            if (isinstance(info, dict) and info.get("enabled")) or info == "enabled"
        ]
        dedup_ratio = cache_stats.get("dedup_ratio", 1.0)
        unique_chunks = cache_stats.get("unique_chunks", 0)
        magic_badge = (
            "[green]HF Compatible[/green]"
            if magic_info.get("is_hf_compatible", True)
            else f"[yellow]Custom ({magic_info.get('profile_id', 'custom')})[/yellow]"
        )

        grid = Table.grid(expand=True)
        grid.add_column(ratio=1)
        grid.add_column(ratio=1)
        grid.add_column(ratio=1)
        grid.add_row(
            f"XET: {'[green]Enabled[/green]' if enabled else '[yellow]Standby[/yellow]'}",
            f"Workspaces: [bold]{len(folders)}[/bold]",
            f"Magic: {magic_badge}",
        )
        grid.add_row(
            f"Chunks: [bold]{unique_chunks}[/bold] (dedup {dedup_ratio}x)",
            f"Discovery: {', '.join(active_backends[:4]) if active_backends else 'local'}",
            f"Sync: [cyan]{cfg_data.get('default_sync_mode', 'best_effort')}[/cyan]",
        )
        summary_widget.update(
            Panel(grid, title=_("XET Deduplication & Workspace Sync"))
        )

        table.clear()
        self._folder_keys_by_row = []
        self._folder_paths_by_row = []
        for entry in folders[:50]:
            fkey = str(entry.get("folder_key", ""))
            fpath = str(entry.get("folder_path", ""))
            smode = str(entry.get("sync_mode", "best_effort"))
            status_obj = entry.get("status", {})
            if isinstance(status_obj, dict):
                st_label = str(
                    status_obj.get("status", status_obj.get("state", "active"))
                )
                peers = str(
                    status_obj.get("connected_peers", entry.get("connected_peers", 0))
                )
                prog = float(
                    status_obj.get("sync_progress", entry.get("sync_progress", 0.0))
                    or 0.0
                )
            else:
                st_label = str(status_obj or "active")
                peers = str(entry.get("connected_peers", 0))
                prog = float(entry.get("sync_progress", 0.0) or 0.0)
            self._folder_keys_by_row.append(fkey)
            self._folder_paths_by_row.append(fpath)
            table.add_row(
                fkey[:16],
                fpath,
                smode,
                st_label,
                peers,
                f"{prog * 100:.0f}%" if prog <= 1.0 else f"{prog:.0f}%",
            )

        feedback_widget.update(Panel(self._feedback_text, title=_("XET Activity")))

    async def _handle_add_or_join(self) -> None:
        raw = ""
        out_dir = ""
        try:
            raw = self.query_one("#xet-tab-input", Input).value.strip()  # type: ignore[attr-defined]
            out_dir = self.query_one("#xet-tab-output-input", Input).value.strip()  # type: ignore[attr-defined]
        except Exception:
            pass
        if not raw:
            self._feedback_text = _(
                "[yellow]Enter a folder path, .tonic file, or tonic?: link first.[/yellow]"
            )
            await self.refresh_xet()
            return

        kwargs: dict[str, Any] = {}
        if raw.startswith("tonic?:"):
            kwargs["tonic_link"] = raw
            kwargs["folder_path"] = out_dir or str(Path("downloads") / "xet_workspace")
        elif raw.lower().endswith(".tonic"):
            kwargs["tonic_file"] = raw
            kwargs["folder_path"] = out_dir or str(Path(raw).with_suffix(""))
        else:
            kwargs["folder_path"] = raw

        res = await self._command_executor.execute_command(
            "xet.add_xet_folder", **kwargs
        )
        self._set_result_feedback("xet.add_xet_folder", res)
        await self.refresh_xet()

    async def _handle_share(self) -> None:
        raw = ""
        with contextlib.suppress(Exception):
            raw = self.query_one("#xet-tab-input", Input).value.strip()  # type: ignore[attr-defined]
        _fkey, fpath = self._selected_folder()
        target = raw or fpath
        if not target:
            self._feedback_text = _(
                "[yellow]Select a workspace row or enter a folder path to share.[/yellow]"
            )
            await self.refresh_xet()
            return
        res = await self._command_executor.execute_command(
            "xet.share_folder", folder_path=target
        )
        self._set_result_feedback("xet.share_folder", res)
        await self.refresh_xet()

    async def _handle_sync(self) -> None:
        _fkey, fpath = self._selected_folder()
        raw = ""
        with contextlib.suppress(Exception):
            raw = self.query_one("#xet-tab-input", Input).value.strip()  # type: ignore[attr-defined]
        target = fpath or raw
        if not target:
            self._feedback_text = _(
                "[yellow]Select a workspace row or enter a folder path to sync.[/yellow]"
            )
            await self.refresh_xet()
            return
        res = await self._command_executor.execute_command(
            "xet.sync", folder_path=target
        )
        self._set_result_feedback("xet.sync", res)
        await self.refresh_xet()

    async def _handle_remove(self) -> None:
        fkey, fpath = self._selected_folder()
        key = fkey or fpath
        if not key:
            self._feedback_text = _(
                "[yellow]Select a workspace row to remove.[/yellow]"
            )
            await self.refresh_xet()
            return
        res = await self._command_executor.execute_command(
            "xet.remove_xet_folder", folder_key=key
        )
        self._set_result_feedback("xet.remove_xet_folder", res)
        await self.refresh_xet()

    async def _handle_enable(self) -> None:
        res = await self._command_executor.execute_command("xet.enable")
        self._set_result_feedback("xet.enable", res)
        await self.refresh_xet()

    def _set_result_feedback(self, label: str, res: Any) -> None:
        inv = getattr(self._data_provider, "invalidate_cache", None)
        if callable(inv):
            inv("xet_folders")
        if getattr(res, "success", False):
            snippet = json.dumps(getattr(res, "data", {}), default=str)[:240]
            self._feedback_text = f"[green]OK[/green] {label}: {snippet}"
        else:
            self._feedback_text = (
                f"[red]FAILED[/red] {label}: {getattr(res, 'error', 'error')}"
            )

    async def on_button_pressed(self, event: Any) -> None:  # pragma: no cover
        """Dispatch button actions on the XET tab."""
        bid = getattr(getattr(event, "button", None), "id", "")
        app = getattr(self, "app", None)
        if bid == "xet-add-btn":
            await self._handle_add_or_join()
        elif bid == "xet-share-btn":
            await self._handle_share()
        elif bid == "xet-sync-btn":
            await self._handle_sync()
        elif bid == "xet-remove-btn":
            await self._handle_remove()
        elif bid == "xet-enable-btn":
            await self._handle_enable()
        elif bid == "xet-refresh-btn":
            await self.refresh_xet()
        elif (
            bid == "xet-open-sync-btn"
            and app is not None
            and hasattr(app, "action_xet_folder_sync")
        ):
            await app.action_xet_folder_sync()
        elif (
            bid == "xet-open-share-btn"
            and app is not None
            and hasattr(app, "action_xet_share")
        ):
            await app.action_xet_share()
