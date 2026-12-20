"""Main dashboard IPFS tab widget.

Surfaces IPFS content-addressed storage, pinned CIDs, gateways, and swarm peers
directly in the main dashboard insight pane alongside Torrents and XET.
"""

from __future__ import annotations

import contextlib
import json
import logging
from typing import TYPE_CHECKING, Any, Optional

from rich.panel import Panel
from rich.table import Table

from ccbt.i18n import _
from ccbt.interface.content_load import schedule_widget_worker
from ccbt.interface.screens.monitoring.ipfs import _human_bytes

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


class IpfsTabContent(Container):  # type: ignore[misc]
    """Embedded main-dashboard tab for IPFS content, pins, gateways, and peers."""

    DEFAULT_CSS = """
    IpfsTabContent {
        height: 1fr;
        layout: vertical;
        overflow-y: auto;
    }
    #ipfs-tab-summary {
        height: auto;
        min-height: 4;
    }
    #ipfs-tab-content-table {
        height: 1fr;
        min-height: 6;
    }
    #ipfs-tab-input-row {
        height: 3;
    }
    #ipfs-tab-actions {
        height: 3;
    }
    #ipfs-tab-feedback {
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
        """Initialize IPFS dashboard tab."""
        super().__init__(*args, **kwargs)
        self._data_provider = data_provider
        self._command_executor = command_executor
        self._cids_by_row: list[str] = []
        self._table_ready: bool = False
        self._feedback_text: str = _(
            "Add a file or folder to IPFS, or enter a CID / ipfs:// URI to retrieve or pin."
        )

    def compose(self) -> Any:  # pragma: no cover
        """Compose IPFS summary, content table, and quick action controls."""
        yield Static(id="ipfs-tab-summary")
        yield DataTable(id="ipfs-tab-content-table", zebra_stripes=True)
        with Horizontal(id="ipfs-tab-input-row"):
            yield Input(
                placeholder=_("File/folder path, CID, or ipfs://<cid>"),
                id="ipfs-tab-input",
            )
            yield Input(
                placeholder=_("Optional output path (when retrieving CID)"),
                id="ipfs-tab-output-input",
            )
        with Horizontal(id="ipfs-tab-actions"):
            yield Button(_("Add Path"), id="ipfs-add-btn", variant="primary")
            yield Button(_("Get CID"), id="ipfs-get-btn", variant="success")
            yield Button(_("Pin"), id="ipfs-pin-btn", variant="default")
            yield Button(_("Unpin"), id="ipfs-unpin-btn", variant="default")
            yield Button(_("Enable"), id="ipfs-enable-btn", variant="default")
            yield Button(_("Refresh"), id="ipfs-refresh-btn", variant="default")
            yield Button(_("Full IPFS"), id="ipfs-open-full-btn", variant="default")
        yield Static(id="ipfs-tab-feedback")

    def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Populate initial IPFS content on mount."""
        self._init_table()
        schedule_widget_worker(self, self.refresh_ipfs(), group="ipfs_tab_refresh")

    def _init_table(self) -> None:
        if self._table_ready:
            return
        try:
            table = self.query_one("#ipfs-tab-content-table", DataTable)  # type: ignore[attr-defined]
            table.clear(columns=True)
            table.add_columns(
                _("CID"),
                _("Name"),
                _("Size"),
                _("Blocks"),
                _("Pinned"),
            )
            table.cursor_type = "row"
            self._table_ready = True
        except Exception:
            pass

    def _selected_or_typed_cid(self) -> str:
        try:
            typed = self.query_one("#ipfs-tab-input", Input).value.strip()  # type: ignore[attr-defined]
            if typed:
                return typed
        except Exception:
            pass
        try:
            table = self.query_one("#ipfs-tab-content-table", DataTable)  # type: ignore[attr-defined]
            idx = int(getattr(table, "cursor_row", 0) or 0)
            if 0 <= idx < len(self._cids_by_row):
                return self._cids_by_row[idx]
        except Exception:
            pass
        return ""

    async def refresh_ipfs(self) -> None:
        """Refresh IPFS summary KPIs and content rows."""
        self._init_table()
        summary_widget = self.query_one("#ipfs-tab-summary", Static)  # type: ignore[attr-defined]
        feedback_widget = self.query_one("#ipfs-tab-feedback", Static)  # type: ignore[attr-defined]
        table = self.query_one("#ipfs-tab-content-table", DataTable)  # type: ignore[attr-defined]

        status: dict[str, Any] = {}
        items: list[dict[str, Any]] = []
        try:
            if hasattr(self._data_provider, "get_ipfs_status"):
                status = await self._data_provider.get_ipfs_status()
            if hasattr(self._data_provider, "list_ipfs_content"):
                items = await self._data_provider.list_ipfs_content()
            if not status:
                sres = await self._command_executor.execute_command("ipfs.status")
                if getattr(sres, "success", False) and isinstance(sres.data, dict):
                    status = sres.data
            if not items:
                cres = await self._command_executor.execute_command("ipfs.list_content")
                if getattr(cres, "success", False) and isinstance(cres.data, dict):
                    items = list(cres.data.get("content", []))
        except Exception as exc:
            logger.debug("Error refreshing IPFS tab: %s", exc)

        enabled = bool(status.get("enabled", False))
        mode = str(status.get("mode", "disconnected"))
        gw_list = status.get("gateway_urls", [])
        gw_count = len(gw_list) if isinstance(gw_list, list) else 0
        total_bytes = int(status.get("total_bytes", 0) or 0)

        grid = Table.grid(expand=True)
        grid.add_column(ratio=1)
        grid.add_column(ratio=1)
        grid.add_column(ratio=1)
        grid.add_row(
            f"IPFS: {'[green]Active[/green]' if enabled else '[yellow]Disabled[/yellow]'} ({mode})",
            f"Stored: [bold]{status.get('content_count', len(items))}[/bold] ({_human_bytes(total_bytes)})",
            f"Pinned: [bold]{status.get('pinned_count', 0)}[/bold]",
        )
        grid.add_row(
            f"Peers: [bold]{status.get('peer_count', 0)}[/bold]",
            f"Gateways: [bold]{gw_count}[/bold]",
            "Shortcut: [dim]Ctrl+Y (Full IPFS Screen)[/dim]",
        )
        summary_widget.update(Panel(grid, title=_("IPFS Content-Addressed Storage")))

        table.clear()
        self._cids_by_row = []
        for item in items[:50]:
            cid = str(item.get("cid", ""))
            self._cids_by_row.append(cid)
            cid_short = f"{cid[:22]}…{cid[-8:]}" if len(cid) > 34 else cid
            name = str(item.get("name") or ("<dir>" if item.get("is_dir") else "<raw>"))
            size_str = _human_bytes(int(item.get("size", 0) or 0))
            blocks_str = str(item.get("blocks_count", 0))
            pinned_str = "Yes" if item.get("pinned") else "No"
            table.add_row(cid_short, name, size_str, blocks_str, pinned_str)

        feedback_widget.update(Panel(self._feedback_text, title=_("IPFS Activity")))

    def _invalidate_and_format(self, label: str, res: Any) -> None:
        inv = getattr(self._data_provider, "invalidate_cache", None)
        if callable(inv):
            inv("ipfs_status")
            inv("ipfs_content")
            inv("ipfs_peers")
        if getattr(res, "success", False):
            snippet = json.dumps(getattr(res, "data", {}), default=str)[:240]
            self._feedback_text = f"[green]OK[/green] {label}: {snippet}"
        else:
            self._feedback_text = (
                f"[red]FAILED[/red] {label}: {getattr(res, 'error', 'error')}"
            )

    async def _handle_add(self) -> None:
        path_val = ""
        with contextlib.suppress(Exception):
            path_val = self.query_one("#ipfs-tab-input", Input).value.strip()  # type: ignore[attr-defined]
        if not path_val:
            self._feedback_text = _(
                "[yellow]Enter a file or directory path first.[/yellow]"
            )
            await self.refresh_ipfs()
            return
        res = await self._command_executor.execute_command(
            "ipfs.add", path=path_val, pin=True
        )
        self._invalidate_and_format("ipfs.add", res)
        await self.refresh_ipfs()

    async def _handle_get(self) -> None:
        cid = self._selected_or_typed_cid()
        if not cid:
            self._feedback_text = _(
                "[yellow]Select a row or enter a CID / ipfs:// URI first.[/yellow]"
            )
            await self.refresh_ipfs()
            return
        out_path: Optional[str] = None
        try:
            sec = self.query_one("#ipfs-tab-output-input", Input).value.strip()  # type: ignore[attr-defined]
            if sec:
                out_path = sec
        except Exception:
            out_path = None
        res = await self._command_executor.execute_command(
            "ipfs.get", cid=cid, output_path=out_path
        )
        self._invalidate_and_format("ipfs.get", res)
        await self.refresh_ipfs()

    async def _handle_pin(self, pin: bool) -> None:
        cid = self._selected_or_typed_cid()
        if not cid:
            self._feedback_text = _("[yellow]Select or enter a CID first.[/yellow]")
            await self.refresh_ipfs()
            return
        cmd = "ipfs.pin" if pin else "ipfs.unpin"
        res = await self._command_executor.execute_command(cmd, cid=cid)
        self._invalidate_and_format(cmd, res)
        await self.refresh_ipfs()

    async def _handle_enable(self) -> None:
        res = await self._command_executor.execute_command(
            "ipfs.enable", probe_daemon=True
        )
        self._invalidate_and_format("ipfs.enable", res)
        await self.refresh_ipfs()

    async def on_button_pressed(self, event: Any) -> None:  # pragma: no cover
        """Dispatch button actions on the IPFS tab."""
        bid = getattr(getattr(event, "button", None), "id", "")
        app = getattr(self, "app", None)
        if bid == "ipfs-add-btn":
            await self._handle_add()
        elif bid == "ipfs-get-btn":
            await self._handle_get()
        elif bid == "ipfs-pin-btn":
            await self._handle_pin(True)
        elif bid == "ipfs-unpin-btn":
            await self._handle_pin(False)
        elif bid == "ipfs-enable-btn":
            await self._handle_enable()
        elif bid == "ipfs-refresh-btn":
            await self.refresh_ipfs()
        elif (
            bid == "ipfs-open-full-btn"
            and app is not None
            and hasattr(app, "action_ipfs_management")
        ):
            await app.action_ipfs_management()
