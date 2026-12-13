"""IPFS management monitoring screen (executor & DataProvider backed)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from rich.panel import Panel
from rich.table import Table

from ccbt.interface.commands.executor import CommandExecutor
from ccbt.interface.screens.base import MonitoringScreen
from ccbt.interface.screens.monitoring.domains import parse_domain_kwargs

if TYPE_CHECKING:
    from textual.app import ComposeResult
    from textual.containers import Horizontal, Vertical
    from textual.widgets import Button, DataTable, Footer, Header, Input, Static
else:
    try:
        from textual.app import ComposeResult
        from textual.containers import Horizontal, Vertical
        from textual.widgets import (
            Button,
            DataTable,
            Footer,
            Header,
            Input,
            Static,
        )
    except ImportError:  # pragma: no cover
        ComposeResult = None  # type: ignore[assignment, misc]
        Horizontal = object  # type: ignore[assignment, misc]
        Vertical = object  # type: ignore[assignment, misc]
        Button = object  # type: ignore[assignment, misc]
        DataTable = object  # type: ignore[assignment, misc]
        Footer = object  # type: ignore[assignment, misc]
        Header = object  # type: ignore[assignment, misc]
        Input = object  # type: ignore[assignment, misc]
        Static = object  # type: ignore[assignment, misc]


def _human_bytes(num_bytes: int) -> str:
    value = float(max(0, int(num_bytes)))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{int(num_bytes)} B"


class IPFSManagementScreen(MonitoringScreen):  # type: ignore[misc]
    """Interactive screen to manage IPFS content, pins, gateways, and swarm peers."""

    COMMANDS: ClassVar[tuple[str, ...]] = (
        "ipfs.status",
        "ipfs.enable",
        "ipfs.disable",
        "ipfs.add",
        "ipfs.get",
        "ipfs.pin",
        "ipfs.unpin",
        "ipfs.list_content",
        "ipfs.stats",
        "ipfs.list_peers",
        "ipfs.connect_peer",
        "ipfs.disconnect_peer",
        "ipfs.find_providers",
        "ipfs.add_gateway",
        "ipfs.remove_gateway",
    )

    CSS = """
    #ipfs_root {
        height: 1fr;
        overflow-y: auto;
    }
    #status_panel {
        height: auto;
        min-height: 5;
    }
    #ipfs_tables_row {
        height: 1fr;
        min-height: 8;
    }
    #ipfs_content_table {
        width: 2fr;
        height: 1fr;
    }
    #ipfs_peers_table {
        width: 1fr;
        height: 1fr;
    }
    #ipfs_input_row {
        height: 3;
    }
    #actions {
        height: 3;
    }
    #ipfs_feedback {
        height: auto;
        min-height: 3;
    }
    """

    BINDINGS: ClassVar[list[tuple[str, str, str]]] = [
        ("escape", "back", "Back"),
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("e", "enable_ipfs", "Enable"),
        ("d", "disable_ipfs", "Disable"),
        ("a", "add", "Add Path"),
        ("g", "get", "Get CID"),
        ("p", "pin", "Pin"),
        ("u", "unpin", "Unpin"),
        ("f", "find_providers", "Providers"),
        ("c", "connect_peer", "Connect Peer"),
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialize IPFS management screen state."""
        super().__init__(*args, **kwargs)
        self._content_cids_by_row: list[str] = []
        self._peer_ids_by_row: list[str] = []
        self._last_feedback: str = "Enter a file/folder path, CID / ipfs:// URI, peer multiaddr, or gateway URL below."
        self._tables_initialized: bool = False

    def compose(self) -> ComposeResult:  # pragma: no cover
        """Compose the IPFS management screen."""
        yield Header()
        with Vertical(id="ipfs_root"):
            yield Static(id="status_panel")
            with Horizontal(id="ipfs_tables_row"):
                yield DataTable(id="ipfs_content_table", zebra_stripes=True)
                yield DataTable(id="ipfs_peers_table", zebra_stripes=True)
            with Horizontal(id="ipfs_input_row"):
                yield Input(
                    placeholder="Path, CID / ipfs://..., multiaddr, or gateway URL",
                    id="ipfs_primary_input",
                )
                yield Input(
                    placeholder="Optional: output path (for Get) or pin=true",
                    id="ipfs_secondary_input",
                )
            with Horizontal(id="actions"):
                yield Button("Enable", id="enable", variant="success")
                yield Button("Disable", id="disable", variant="default")
                yield Button("Add", id="add", variant="primary")
                yield Button("Get", id="get", variant="default")
                yield Button("Pin", id="pin", variant="default")
                yield Button("Unpin", id="unpin", variant="default")
                yield Button("Providers", id="providers", variant="default")
                yield Button("+Peer", id="connect_peer", variant="default")
                yield Button("-Peer", id="disconnect_peer", variant="default")
                yield Button("+GW", id="add_gw", variant="default")
                yield Button("-GW", id="rm_gw", variant="default")
                yield Button("Stats", id="stats", variant="default")
                yield Button("Refresh", id="refresh", variant="default")
            yield Static(id="ipfs_feedback")
        yield Footer()

    def _ensure_executor_and_tables(self) -> None:
        if getattr(self, "_command_executor", None) is None:
            app_exec = getattr(getattr(self, "app", None), "_command_executor", None)
            self._command_executor = app_exec or CommandExecutor(self.session)
        if getattr(self, "_data_provider", None) is None:
            self._data_provider = getattr(
                getattr(self, "app", None), "_data_provider", None
            )
        if not self._tables_initialized:
            try:
                ctable = self.query_one("#ipfs_content_table", DataTable)
                ctable.clear(columns=True)
                ctable.add_columns("CID", "Name", "Size", "Blocks", "Pinned")
                ctable.cursor_type = "row"
                ptable = self.query_one("#ipfs_peers_table", DataTable)
                ptable.clear(columns=True)
                ptable.add_columns("Peer ID", "Multiaddr", "Traffic")
                ptable.cursor_type = "row"
                self._tables_initialized = True
            except Exception:
                pass

    async def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Mount the screen and populate live IPFS data."""
        self._ensure_executor_and_tables()
        await self._refresh_data()

    async def run_ipfs(self, command: str, **kwargs: Any) -> Any:
        """Execute any registered ``ipfs.*`` command via the command executor."""
        if command not in self.COMMANDS:
            raise ValueError(command)
        self._ensure_executor_and_tables()
        if self._command_executor is not None:
            res = await self._command_executor.execute_command(command, **kwargs)
            if self._data_provider is not None and hasattr(
                self._data_provider, "invalidate_cache"
            ):
                self._data_provider.invalidate_cache("ipfs_status")
                self._data_provider.invalidate_cache("ipfs_content")
                self._data_provider.invalidate_cache("ipfs_peers")
            return res
        return None

    def _selected_cid(self) -> str:
        primary = ""
        try:
            primary = self.query_one("#ipfs_primary_input", Input).value.strip()
        except Exception:
            primary = ""
        if primary:
            return primary
        try:
            ctable = self.query_one("#ipfs_content_table", DataTable)
            row = int(getattr(ctable, "cursor_row", 0) or 0)
            if 0 <= row < len(self._content_cids_by_row):
                return self._content_cids_by_row[row]
        except Exception:
            pass
        return ""

    def _selected_peer_id(self) -> str:
        primary = ""
        try:
            primary = self.query_one("#ipfs_primary_input", Input).value.strip()
        except Exception:
            primary = ""
        if primary:
            return primary
        try:
            ptable = self.query_one("#ipfs_peers_table", DataTable)
            row = int(getattr(ptable, "cursor_row", 0) or 0)
            if 0 <= row < len(self._peer_ids_by_row):
                return self._peer_ids_by_row[row]
        except Exception:
            pass
        return ""

    async def _refresh_data(self, **_overrides: Any) -> None:  # pragma: no cover
        """Refresh IPFS status, content table, and peers table."""
        self._ensure_executor_and_tables()
        status_panel = self.query_one("#status_panel", Static)
        feedback_panel = self.query_one("#ipfs_feedback", Static)
        ctable = self.query_one("#ipfs_content_table", DataTable)
        ptable = self.query_one("#ipfs_peers_table", DataTable)

        status_data: dict[str, Any] = {}
        content_items: list[dict[str, Any]] = []
        peers_items: list[dict[str, Any]] = []

        try:
            if self._data_provider is not None and hasattr(
                self._data_provider, "get_ipfs_status"
            ):
                status_data = await self._data_provider.get_ipfs_status()
                content_items = await self._data_provider.list_ipfs_content()
                peers_items = await self._data_provider.list_ipfs_peers()
            if not status_data and self._command_executor is not None:
                sres = await self._command_executor.execute_command("ipfs.status")
                if getattr(sres, "success", False) and isinstance(sres.data, dict):
                    status_data = sres.data
                cres = await self._command_executor.execute_command("ipfs.list_content")
                if getattr(cres, "success", False) and isinstance(cres.data, dict):
                    content_items = list(cres.data.get("content", []))
                pres = await self._command_executor.execute_command("ipfs.list_peers")
                if getattr(pres, "success", False) and isinstance(pres.data, dict):
                    peers_items = list(pres.data.get("peers", []))
        except Exception as exc:
            self._last_feedback = f"[red]Error refreshing IPFS data:[/red] {exc}"

        enabled = bool(status_data.get("enabled", False))
        mode = str(status_data.get("mode", "disconnected"))
        daemon_conn = bool(status_data.get("daemon_connected", False))
        gateways = status_data.get("gateway_urls", [])
        gw_count = len(gateways) if isinstance(gateways, list) else 0
        total_bytes = int(status_data.get("total_bytes", 0) or 0)

        summary = Table.grid(expand=True)
        summary.add_column(ratio=1)
        summary.add_column(ratio=1)
        summary.add_column(ratio=1)
        summary.add_row(
            f"State: {'[green]Active[/green]' if enabled else '[yellow]Disabled[/yellow]'} ({mode})",
            f"Kubo RPC: {'[green]Connected[/green]' if daemon_conn else '[cyan]Embedded + Gateways[/cyan]' if enabled else '[dim]Off[/dim]'}",
            f"API: {status_data.get('api_url', 'http://127.0.0.1:5001')}",
        )
        summary.add_row(
            f"Content: [bold]{status_data.get('content_count', len(content_items))}[/bold] ({_human_bytes(total_bytes)})",
            f"Pinned: [bold]{status_data.get('pinned_count', 0)}[/bold]",
            f"Peers: [bold]{status_data.get('peer_count', len(peers_items))}[/bold] | Gateways: [bold]{gw_count}[/bold]",
        )
        status_panel.update(Panel(summary, title="IPFS Protocol & Content Store"))

        ctable.clear()
        self._content_cids_by_row = []
        for item in content_items[:50]:
            cid = str(item.get("cid", ""))
            self._content_cids_by_row.append(cid)
            cid_short = f"{cid[:22]}…{cid[-8:]}" if len(cid) > 34 else cid
            name = str(item.get("name") or ("<dir>" if item.get("is_dir") else "<raw>"))
            size_str = _human_bytes(int(item.get("size", 0) or 0))
            blocks_str = str(item.get("blocks_count", 0))
            pinned_str = "Yes" if item.get("pinned") else "No"
            ctable.add_row(cid_short, name, size_str, blocks_str, pinned_str)

        ptable.clear()
        self._peer_ids_by_row = []
        for peer in peers_items[:50]:
            pid = str(peer.get("peer_id", ""))
            self._peer_ids_by_row.append(pid)
            pid_short = f"{pid[:16]}…" if len(pid) > 18 else pid
            maddr = str(peer.get("multiaddr", ""))
            maddr_short = f"{maddr[:28]}…" if len(maddr) > 30 else maddr
            tx = _human_bytes(
                int(peer.get("bytes_sent", 0) or 0)
                + int(peer.get("bytes_received", 0) or 0)
            )
            ptable.add_row(pid_short, maddr_short, tx)

        feedback_panel.update(Panel(self._last_feedback, title="IPFS Output"))

    def _record_result(self, label: str, res: Any) -> None:
        if res is None:
            self._last_feedback = f"[yellow]{label}:[/yellow] No executor available"
        elif getattr(res, "success", False):
            snippet = json.dumps(getattr(res, "data", {}), default=str)[:260]
            self._last_feedback = f"[green]OK[/green] {label}: {snippet}"
        else:
            self._last_feedback = (
                f"[red]FAILED[/red] {label}: {getattr(res, 'error', 'unknown error')}"
            )

    async def action_refresh(self) -> None:
        """Refresh IPFS status, content, and peers."""
        await self._refresh_data()

    async def action_enable_ipfs(self) -> None:
        """Enable IPFS protocol."""
        res = await self.run_ipfs("ipfs.enable", probe_daemon=True)
        self._record_result("ipfs.enable", res)
        await self._refresh_data()

    async def action_disable_ipfs(self) -> None:
        """Disable IPFS protocol."""
        res = await self.run_ipfs("ipfs.disable")
        self._record_result("ipfs.disable", res)
        await self._refresh_data()

    async def action_add(self) -> None:
        """Add file or directory from primary input."""
        primary = ""
        secondary = ""
        try:
            primary = self.query_one("#ipfs_primary_input", Input).value.strip()
            secondary = self.query_one("#ipfs_secondary_input", Input).value.strip()
        except Exception:
            pass
        if not primary:
            self._last_feedback = "[yellow]Enter a file or directory path in the first input box, then press Add.[/yellow]"
            await self._refresh_data()
            return
        extra = {}
        if secondary:
            try:
                extra = parse_domain_kwargs(secondary)
            except ValueError:
                extra = {}
        pin = bool(extra.get("pin", False))
        res = await self.run_ipfs("ipfs.add", path=primary, pin=pin)
        self._record_result("ipfs.add", res)
        await self._refresh_data()

    async def action_get(self) -> None:
        """Retrieve CID or ipfs:// URI (optionally saving to secondary input path)."""
        cid = self._selected_cid()
        if not cid:
            self._last_feedback = "[yellow]Select a content row or enter a CID / ipfs:// URI first.[/yellow]"
            await self._refresh_data()
            return
        out_path: Optional[str] = None
        try:
            sec = self.query_one("#ipfs_secondary_input", Input).value.strip()
            if sec and "=" not in sec:
                out_path = sec
            elif sec:
                parsed = parse_domain_kwargs(sec)
                out_path = parsed.get("output_path") or parsed.get("output")
        except Exception:
            out_path = None
        res = await self.run_ipfs("ipfs.get", cid=cid, output_path=out_path)
        self._record_result("ipfs.get", res)
        await self._refresh_data()

    async def action_pin(self) -> None:
        """Pin selected or entered CID."""
        cid = self._selected_cid()
        if not cid:
            self._last_feedback = "[yellow]Select or enter a CID to pin.[/yellow]"
            await self._refresh_data()
            return
        res = await self.run_ipfs("ipfs.pin", cid=cid)
        self._record_result("ipfs.pin", res)
        await self._refresh_data()

    async def action_unpin(self) -> None:
        """Unpin selected or entered CID."""
        cid = self._selected_cid()
        if not cid:
            self._last_feedback = "[yellow]Select or enter a CID to unpin.[/yellow]"
            await self._refresh_data()
            return
        res = await self.run_ipfs("ipfs.unpin", cid=cid)
        self._record_result("ipfs.unpin", res)
        await self._refresh_data()

    async def action_find_providers(self) -> None:
        """Query DHT providers for selected or entered CID."""
        cid = self._selected_cid()
        if not cid:
            self._last_feedback = (
                "[yellow]Select or enter a CID to find providers.[/yellow]"
            )
            await self._refresh_data()
            return
        res = await self.run_ipfs("ipfs.find_providers", cid=cid)
        self._record_result("ipfs.find_providers", res)
        await self._refresh_data()

    async def action_connect_peer(self) -> None:
        """Connect to multiaddr entered in primary input."""
        maddr = ""
        try:
            maddr = self.query_one("#ipfs_primary_input", Input).value.strip()
        except Exception:
            maddr = ""
        if not maddr:
            self._last_feedback = "[yellow]Enter a peer multiaddr (e.g. /ip4/1.2.3.4/tcp/4001/p2p/...) first.[/yellow]"
            await self._refresh_data()
            return
        res = await self.run_ipfs("ipfs.connect_peer", multiaddr=maddr)
        self._record_result("ipfs.connect_peer", res)
        await self._refresh_data()

    async def action_disconnect_peer(self) -> None:
        """Disconnect selected or entered peer ID."""
        pid = self._selected_peer_id()
        if not pid:
            self._last_feedback = (
                "[yellow]Select a peer row or enter a peer_id to disconnect.[/yellow]"
            )
            await self._refresh_data()
            return
        res = await self.run_ipfs("ipfs.disconnect_peer", peer_id=pid)
        self._record_result("ipfs.disconnect_peer", res)
        await self._refresh_data()

    async def _action_gateway(self, cmd: str) -> None:
        gw = ""
        try:
            gw = self.query_one("#ipfs_primary_input", Input).value.strip()
        except Exception:
            gw = ""
        if not gw:
            self._last_feedback = (
                "[yellow]Enter an HTTP(S) gateway URL in the first input box.[/yellow]"
            )
            await self._refresh_data()
            return
        res = await self.run_ipfs(cmd, gateway_url=gw)
        self._record_result(cmd, res)
        await self._refresh_data()

    async def _action_stats(self) -> None:
        cid = self._selected_cid()
        res = await self.run_ipfs(
            "ipfs.stats", cid=cid or None, all_stats=not bool(cid)
        )
        self._record_result("ipfs.stats", res)
        await self._refresh_data()

    async def on_button_pressed(self, event: Any) -> None:  # pragma: no cover
        """Handle button presses on the IPFS management bar."""
        bid = getattr(getattr(event, "button", None), "id", "")
        if bid == "enable":
            await self.action_enable_ipfs()
        elif bid == "disable":
            await self.action_disable_ipfs()
        elif bid == "add":
            await self.action_add()
        elif bid == "get":
            await self.action_get()
        elif bid == "pin":
            await self.action_pin()
        elif bid == "unpin":
            await self.action_unpin()
        elif bid == "providers":
            await self.action_find_providers()
        elif bid == "connect_peer":
            await self.action_connect_peer()
        elif bid == "disconnect_peer":
            await self.action_disconnect_peer()
        elif bid == "add_gw":
            await self._action_gateway("ipfs.add_gateway")
        elif bid == "rm_gw":
            await self._action_gateway("ipfs.remove_gateway")
        elif bid == "stats":
            await self._action_stats()
        elif bid == "refresh":
            await self.action_refresh()
