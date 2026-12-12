"""Interactive Queue / Security / Checkpoints / Session / CAS-Hub / Diagnostics screens.

Each screen lists its executor commands in ``COMMANDS`` (inventory-reachable),
renders structured live state in ``#domain_panel``, and provides an interactive
``DataTable`` + argument ``Input`` + action buttons so users can execute any
domain command directly from the TUI.
"""
from __future__ import annotations

import json
import shlex
from typing import Any, ClassVar, Optional

from rich.panel import Panel
from rich.table import Table

from ccbt.interface.screens.base import MonitoringScreen

try:
    from textual.app import ComposeResult
    from textual.containers import Horizontal, Vertical
    from textual.widgets import Button, DataTable, Footer, Header, Input, Static
except ImportError:  # pragma: no cover
    ComposeResult = Any  # type: ignore[misc,assignment]
    Horizontal = object  # type: ignore[misc,assignment]
    Vertical = object  # type: ignore[misc,assignment]
    Button = object  # type: ignore[misc,assignment]
    DataTable = object  # type: ignore[misc,assignment]
    Footer = object  # type: ignore[misc,assignment]
    Header = object  # type: ignore[misc,assignment]
    Input = object  # type: ignore[misc,assignment]
    Static = object  # type: ignore[misc,assignment]


def parse_domain_kwargs(raw: str) -> dict[str, Any]:
    """Parse user-entered command arguments (JSON object or ``key=value`` tokens)."""
    text = (raw or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            msg = "JSON arguments must be an object (e.g. {\"ip\": \"1.2.3.4\"})"
            raise ValueError(msg)
        return parsed
    kwargs: dict[str, Any] = {}
    for token in shlex.split(text):
        if "=" not in token:
            msg = f"Expected key=value token or JSON object, got {token!r}"
            raise ValueError(msg)
        k, v = token.split("=", 1)
        key = k.strip()
        if not key:
            continue
        # Coerce booleans / ints / floats cleanly
        low = v.lower()
        if low in ("true", "false"):
            kwargs[key] = low == "true"
        else:
            try:
                kwargs[key] = int(v)
            except ValueError:
                try:
                    kwargs[key] = float(v)
                except ValueError:
                    kwargs[key] = v
    return kwargs


def _format_payload_table(title: str, data: Any) -> Table:
    """Format an arbitrary CommandResult payload into a clean Rich Table."""
    table = Table(title=title, expand=True)
    if isinstance(data, dict):
        table.add_column("Field", style="cyan")
        table.add_column("Value")
        for k, v in list(data.items())[:25]:
            val_str = (
                json.dumps(v, default=str)[:120]
                if isinstance(v, (dict, list))
                else str(v)
            )
            table.add_row(str(k), val_str)
    elif isinstance(data, list):
        table.add_column("#", style="cyan")
        table.add_column("Item")
        for idx, item in enumerate(data[:25]):
            table.add_row(str(idx), json.dumps(item, default=str)[:120])
    else:
        table.add_column("Output")
        table.add_row(str(data) if data is not None else "OK")
    return table


class DomainScreen(MonitoringScreen):
    TITLE = "Domain"
    COMMANDS: ClassVar[tuple[str, ...]] = ()
    LIST_COMMAND: ClassVar[str] = ""
    BINDINGS = [
        ("escape", "back", "Back"),
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("x", "execute_selected", "Execute"),
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._last_exec_summary: str = ""
        self._table_populated: bool = False

    def compose(self) -> ComposeResult:  # pragma: no cover
        yield Header()
        with Vertical():
            yield Static(id="domain_panel")
            if self.COMMANDS:
                yield DataTable(id="domain_commands_table")
                with Horizontal(id="domain_action_bar"):
                    yield Input(
                        placeholder="Args: key=value or {\"key\": \"val\"} (optional)",
                        id="domain_args_input",
                    )
                    yield Button(
                        "Execute", id="domain_exec_btn", variant="primary"
                    )
                    yield Button("Refresh", id="domain_refresh_btn")
            yield Static(id="domain_help")
        yield Footer()

    def _ensure_commands_table(self) -> None:
        if not self.COMMANDS or self._table_populated:
            return
        try:
            cmd_table = self.query_one("#domain_commands_table", DataTable)
        except Exception:
            return
        cmd_table.clear(columns=True)
        cmd_table.add_columns("#", "Command", "Mode")
        cmd_table.cursor_type = "row"
        for idx, cmd in enumerate(self.COMMANDS, start=1):
            mode = (
                "Read"
                if any(
                    tok in cmd
                    for tok in (".list", ".get_", ".status", "stats")
                )
                else "Action"
            )
            cmd_table.add_row(str(idx), cmd, mode, key=cmd)
        self._table_populated = True

    def get_selected_command(self) -> Optional[str]:
        """Return currently highlighted command in ``#domain_commands_table``."""
        if not self.COMMANDS:
            return None
        try:
            cmd_table = self.query_one("#domain_commands_table", DataTable)
            row_idx = int(getattr(cmd_table, "cursor_row", 0) or 0)
            if 0 <= row_idx < len(self.COMMANDS):
                return self.COMMANDS[row_idx]
        except Exception:
            pass
        return self.COMMANDS[0] if self.COMMANDS else None

    async def _refresh_data(self, **overrides: Any) -> None:  # pragma: no cover
        self._ensure_commands_table()
        panel = self.query_one("#domain_panel", Static)
        helpw = self.query_one("#domain_help", Static)

        if self.LIST_COMMAND and self._command_executor:
            try:
                r = await self._command_executor.execute_command(self.LIST_COMMAND)
                payload = getattr(r, "data", None)
                err = getattr(r, "error", None)
                state_table = (
                    _format_payload_table(f"{self.TITLE} — Live State", payload)
                    if getattr(r, "success", False)
                    else _format_payload_table(f"{self.TITLE} — Error", err or "Failed")
                )
            except Exception as e:
                state_table = _format_payload_table(f"{self.TITLE} — Error", str(e))
        else:
            state_table = Table(title=self.TITLE, expand=True)
            state_table.add_column("Available Commands")
            state_table.add_row(
                f"{len(self.COMMANDS)} interactive command(s) ready below. "
                "Select a row and press Enter / x or click Execute."
            )

        panel.update(Panel(state_table, title=self.TITLE))
        footer_msg = (
            self._last_exec_summary
            or "Select a command row, enter optional key=value args, and press x / Execute (r=Refresh, Esc=Back)."
        )
        helpw.update(Panel(footer_msg, title="Execution Output"))

    async def action_refresh(self) -> None:
        await self._refresh_data()

    async def action_execute_selected(self) -> None:
        cmd = self.get_selected_command()
        if not cmd:
            return
        raw_args = ""
        try:
            raw_args = self.query_one("#domain_args_input", Input).value
        except Exception:
            raw_args = ""
        try:
            kwargs = parse_domain_kwargs(raw_args)
        except ValueError as e:
            self._last_exec_summary = f"[red]Invalid arguments:[/red] {e}"
            await self._refresh_data()
            return
        try:
            res = await self.run_domain_command(cmd, **kwargs)
            if res is None:
                self._last_exec_summary = f"No command executor attached for {cmd}."
            elif getattr(res, "success", False):
                formatted = json.dumps(getattr(res, "data", None), default=str)
                self._last_exec_summary = f"[green]OK[/green] {cmd}: {formatted[:320]}"
            else:
                self._last_exec_summary = (
                    f"[red]FAILED[/red] {cmd}: {getattr(res, 'error', 'unknown error')}"
                )
        except Exception as e:
            self._last_exec_summary = f"[red]ERROR[/red] {cmd}: {e}"
        await self._refresh_data()

    async def on_button_pressed(self, event: Any) -> None:  # pragma: no cover
        btn_id = getattr(getattr(event, "button", None), "id", "")
        if btn_id == "domain_exec_btn":
            await self.action_execute_selected()
        elif btn_id == "domain_refresh_btn":
            await self.action_refresh()

    async def on_data_table_row_selected(self, event: Any) -> None:  # pragma: no cover
        table_id = getattr(getattr(event, "data_table", None), "id", "")
        if table_id == "domain_commands_table":
            await self.action_execute_selected()

    async def run_domain_command(self, command: str, **kwargs: Any) -> Any:
        if command not in self.COMMANDS:
            raise ValueError(command)
        if self._command_executor:
            return await self._command_executor.execute_command(command, **kwargs)
        return None


class QueueManagementScreen(DomainScreen):
    TITLE = "Queue Management"
    LIST_COMMAND = "queue.list"
    COMMANDS = (
        "queue.list",
        "queue.add",
        "queue.remove",
        "queue.move",
        "queue.pause",
        "queue.resume",
        "queue.clear",
    )


class SecurityManagementScreen(DomainScreen):
    TITLE = "Security / IP Filter"
    LIST_COMMAND = "security.get_ip_filter_stats"
    COMMANDS = (
        "security.get_ip_filter_stats",
        "security.get_blacklist",
        "security.get_whitelist",
        "security.add_to_blacklist",
        "security.add_to_whitelist",
        "security.remove_from_blacklist",
        "security.remove_from_whitelist",
        "security.load_ip_filter",
        "security.ban_peer",
    )


class CheckpointsManagementScreen(DomainScreen):
    TITLE = "Checkpoints"
    COMMANDS = (
        "torrent.save_checkpoint",
        "torrent.resume_from_checkpoint",
        "torrent.export_session_state",
        "torrent.import_session_state",
        "checkpoint.backup",
        "checkpoint.restore",
    )


class SessionManagementScreen(DomainScreen):
    TITLE = "Session / Daemon"
    LIST_COMMAND = "session.get_global_stats"
    COMMANDS = (
        "session.get_global_stats",
        "session.restart_service",
        "torrent.global_pause_all",
        "torrent.global_resume_all",
        "torrent.global_force_start_all",
        "torrent.global_set_rate_limits",
        "torrent.batch_pause",
        "torrent.batch_resume",
        "torrent.batch_remove",
        "torrent.batch_restart",
    )


class TorrentAdvancedScreen(DomainScreen):
    TITLE = "Torrent Advanced / NAT / Peer Limits"
    LIST_COMMAND = "nat.status"
    COMMANDS = (
        "torrent.cancel",
        "torrent.force_start",
        "torrent.restart",
        "torrent.status",
        "torrent.list",
        "torrent.get_config",
        "torrent.get_option",
        "torrent.set_option",
        "torrent.reset_options",
        "torrent.get_metadata_status",
        "torrent.get_peers",
        "file.list",
        "peer.set_rate_limit",
        "peer.get_rate_limit",
        "peer.set_all_rate_limits",
        "nat.status",
        "nat.discover",
        "nat.map",
        "nat.unmap",
        "nat.refresh",
        "nat.get_external_ip",
        "nat.get_external_port",
        "protocol.get_ipfs",
        "protocol.get_xet",
    )


class PeerDiagnosticsScreen(DomainScreen):
    """Read-only peer/speed diagnostics (same data & verdicts as ``btbt diagnose``)."""

    TITLE = "Peer Diagnostics"
    COMMANDS = ()

    async def _refresh_data(self, **overrides: Any) -> None:  # pragma: no cover
        panel = self.query_one("#domain_panel", Static)
        helpw = self.query_one("#domain_help", Static)
        lines: list[str] = []
        verdict_lines: list[str] = []
        try:
            from ccbt.daemon.diagnostics import (
                collect_diagnostics,
                diagnose_bottlenecks,
                summarize_torrent,
            )

            client = (
                getattr(self.session, "_ipc_client", None)
                or getattr(self.session, "ipc_client", None)
                or getattr(getattr(self.session, "adapter", None), "ipc_client", None)
            )
            if client is not None and hasattr(client, "list_torrents"):
                report = await collect_diagnostics(client)
            elif self._data_provider is not None and hasattr(
                self._data_provider, "list_torrents"
            ):
                torrents = await self._data_provider.list_torrents()
                report = {
                    "torrents": [{"torrent": t} for t in torrents],
                    "daemon": {},
                    "nat": {},
                }
                report["verdicts"] = diagnose_bottlenecks(report)
            else:
                report = {
                    "torrents": [],
                    "daemon": {"error": "no IPC client or data provider"},
                    "nat": {},
                }
                report["verdicts"] = diagnose_bottlenecks(report)

            daemon = report.get("daemon") or {}
            lines.append(
                f"Daemon: {daemon.get('status', daemon.get('error', '?'))} pid={daemon.get('pid', '?')}"
            )
            lines.append(f"NAT: {report.get('nat')}")
            for entry in report.get("torrents", []):
                s = summarize_torrent(entry)
                lines.append(
                    f"{s['name']}: connected={s['connected_peers']} active={s['active_peers']} "
                    f"productive={s['productive_peers']} requestable={s['requestable_peers']} "
                    f"seeds={s['seeds_connected']} rows={s['peer_rows']} choked={s['choked_peers']} "
                    f"pieces={s['pieces_completed']}/{s['pieces_total']} "
                    f"down={s['download_rate']} up={s['upload_rate']}"
                )
            for v in report.get("verdicts") or []:
                sev = str(v.get("severity", "info")).upper()
                verdict_lines.append(
                    f"[{sev}] {v.get('scope', '')}: {v.get('summary', '')} -> {v.get('suggestion', '')}"
                )
        except Exception as e:
            lines.append(f"Diagnostics unavailable: {e}")

        table = Table(title=self.TITLE, expand=True)
        table.add_column("Daemon-true peer state")
        for line in lines or ["No torrents"]:
            table.add_row(line)
        panel.update(Panel(table, title=self.TITLE))
        verdict_text = (
            "\n".join(verdict_lines)
            if verdict_lines
            else "No active bottlenecks detected. Press r to refresh, Esc to go back."
        )
        helpw.update(Panel(verdict_text, title="Diagnostic Verdicts"))


class CasHubManagementScreen(DomainScreen):
    TITLE = "CAS / Hub"
    COMMANDS = (
        "cas.serve",
        "hub.serve",
        "xet.get_file_tree",
    )

    async def _refresh_data(self, **overrides: Any) -> None:  # pragma: no cover
        import shutil

        self._ensure_commands_table()
        panel = self.query_one("#domain_panel", Static)
        table = Table(title=self.TITLE, expand=True)
        table.add_column("Service")
        table.add_column("State / Command")
        table.add_row("CAS server", "ccbt cas serve (ccbt/cas_server)")
        table.add_row("Hub server", "ccbt hub serve (ccbt/hub/api.py)")
        table.add_row(
            "git-xet",
            shutil.which("git-xet") or "python -m ccbt.cli.git_xet",
        )
        panel.update(Panel(table, title=self.TITLE))
        helpw = self.query_one("#domain_help", Static)
        helpw.update(
            Panel(
                self._last_exec_summary
                or "Start standalone CAS/Hub servers from CLI or query xet.get_file_tree above.",
                title="Info",
            )
        )
