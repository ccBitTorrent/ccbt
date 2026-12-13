"""Full-screen Interactive Secure P2P Messenger, Relay & Live File Sync Screen."""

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


class MessengerScreen(MonitoringScreen):  # type: ignore[misc]
    """Full-screen E2EE P2P Messenger exposing all ``msg.*`` commands & live file updates."""

    COMMANDS: ClassVar[tuple[str, ...]] = (
        "msg.status",
        "msg.identity",
        "msg.contact_add",
        "msg.contact_remove",
        "msg.contact_list",
        "msg.room_create",
        "msg.room_list",
        "msg.send",
        "msg.send_attachment",
        "msg.fetch_attachment",
        "msg.share_workspace",
        "msg.accept_invite",
        "msg.publish_file_update",
        "msg.history",
        "msg.mark_read",
        "msg.sync_offline",
        "msg.relay_status",
        "msg.configure_relay",
    )

    CSS = """
    #messenger_content {
        height: 1fr;
        padding: 0 1;
        overflow-y: auto;
    }
    #messenger_header_panel {
        height: auto;
        min-height: 4;
    }
    #messenger_rooms_table {
        height: 6;
    }
    #messenger_messages_panel {
        height: 1fr;
        min-height: 6;
    }
    #messenger_input_row, #messenger_btn_row, #messenger_cmd_row {
        height: 3;
    }
    #messenger_result {
        height: auto;
        min-height: 3;
    }
    """

    BINDINGS: ClassVar[list[tuple[str, str, str]]] = [
        ("escape", "back", "Back"),
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
    ]

    def compose(self) -> ComposeResult:  # pragma: no cover
        """Compose full-screen P2P Messenger interface."""
        yield Header()
        with Vertical(id="messenger_content"):
            yield Static(id="messenger_header_panel")
            yield DataTable(id="messenger_rooms_table", zebra_stripes=True)
            yield Static(id="messenger_messages_panel")
            with Horizontal(id="messenger_input_row"):
                yield Input(
                    placeholder="Recipient pubkey (64-hex) or Room ID",
                    id="messenger_target",
                )
                yield Input(
                    placeholder="Message text / attachment path / workspace folder",
                    id="messenger_payload",
                )
            with Horizontal(id="messenger_btn_row"):
                yield Button("Send", id="btn_msg_send", variant="primary")
                yield Button("Attach", id="btn_msg_attach", variant="success")
                yield Button("Share Folder", id="btn_msg_share_ws", variant="default")
                yield Button("Sync Relays", id="btn_msg_sync", variant="default")
                yield Button("Mark Read", id="btn_msg_read", variant="default")
            with Horizontal(id="messenger_cmd_row"):
                yield Input(
                    placeholder="Advanced: msg.configure_relay enable_secure_relay=true secure_relay_only=true ...",
                    id="messenger_raw_cmd",
                )
                yield Button("Run Command", id="btn_msg_run_cmd", variant="warning")
            yield Static(id="messenger_result")
        yield Footer()

    async def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Initialize executor, columns, and initial data refresh."""
        if not hasattr(self, "_command_executor") or self._command_executor is None:
            self._command_executor = CommandExecutor(self.session)
        self._selected_room: Optional[str] = None
        self._room_ids: list[str] = []
        tbl = self.query_one("#messenger_rooms_table", DataTable)
        tbl.add_columns("Room", "Type", "Magic", "Unread", "ID")
        await self._refresh_data()
        self.set_interval(3.0, self._refresh_data)

    async def _refresh_data(self) -> None:  # pragma: no cover
        """Refresh messenger status, rooms, and transcript."""
        try:
            ok_s, _m, status = await self._command_executor.execute_command(
                "msg.status"
            )
            ok_r, _mr, rooms_data = await self._command_executor.execute_command(
                "msg.room_list"
            )
            s_dict = status if ok_s and isinstance(status, dict) else {}
            rooms = (
                rooms_data.get("rooms", [])
                if ok_r and isinstance(rooms_data, dict)
                else []
            )
            if self._selected_room is None and rooms:
                self._selected_room = str(rooms[0].get("room_id"))

            ok_h, _mh, hist_data = await self._command_executor.execute_command(
                "msg.history", room_id=self._selected_room, limit=30
            )
            msgs = (
                hist_data.get("messages", [])
                if ok_h and isinstance(hist_data, dict)
                else []
            )

            ident = s_dict.get("identity", {})
            relay = s_dict.get("relay", {})
            hdr = self.query_one("#messenger_header_panel", Static)
            grid = Table.grid(expand=True, padding=(0, 2))
            grid.add_column(ratio=1)
            grid.add_column(ratio=1)
            grid.add_row(
                f"[bold]Ed25519:[/bold] {str(ident.get('public_key', ''))[:24]}...",
                f"[bold]Fingerprint:[/bold] {ident.get('safety_fingerprint', '')}",
            )
            grid.add_row(
                f"[bold]Secure Relay:[/bold] {'ON' if relay.get('enable_secure_relay') else 'OFF'} "
                f"(Relay-Only={relay.get('secure_relay_only', False)})",
                f"[bold]Contacts:[/bold] {s_dict.get('contacts_count', 0)} | "
                f"[bold]Unread:[/bold] {s_dict.get('unread_total', 0)}",
            )
            hdr.update(
                Panel(grid, title="Secure P2P Messenger (Ctrl+G)", border_style="cyan")
            )

            tbl = self.query_one("#messenger_rooms_table", DataTable)
            tbl.clear()
            self._room_ids = []
            for r in rooms:
                rid = str(r.get("room_id", ""))
                self._room_ids.append(rid)
                tbl.add_row(
                    str(r.get("name", rid)),
                    str(r.get("room_type", "direct")),
                    str(r.get("magic_profile_id", "hf")),
                    str(r.get("unread_count", 0)),
                    rid,
                )

            mpanel = self.query_one("#messenger_messages_panel", Static)
            lines = [
                f"{'->' if m.get('direction') == 'outbound' else '<-'} "
                f"{str(m.get('sender_pk', ''))[:10]} [{m.get('transport')}]: "
                f"{m.get('payload', {}).get('text', '')}"
                for m in msgs[-15:]
            ]
            mpanel.update(
                Panel(
                    "\n".join(lines) if lines else "No messages yet.",
                    title=f"Conversation [{self._selected_room or 'all'}]",
                    border_style="blue",
                )
            )
        except Exception as exc:
            res = self.query_one("#messenger_result", Static)
            res.update(Panel(str(exc), title="Error", border_style="red"))

    async def on_button_pressed(self, event: Any) -> None:  # pragma: no cover
        """Execute interactive messenger & relay actions."""
        bid = getattr(event.button, "id", "")
        target = self.query_one("#messenger_target", Input).value.strip()
        payload = self.query_one("#messenger_payload", Input).value.strip()
        rcpt = target if len(target) == 64 else None
        rid = (target if target and len(target) != 64 else None) or self._selected_room
        out = self.query_one("#messenger_result", Static)

        if bid == "btn_msg_send" and payload:
            ok, msg, data = await self._command_executor.execute_command(
                "msg.send", text=payload, recipient=rcpt, room_id=rid
            )
            out.update(
                Panel(
                    json.dumps(data, indent=2) if ok else msg,
                    border_style="green" if ok else "red",
                )
            )
            await self._refresh_data()
        elif bid == "btn_msg_attach" and payload:
            ok, msg, data = await self._command_executor.execute_command(
                "msg.send_attachment", file_path=payload, recipient=rcpt, room_id=rid
            )
            out.update(
                Panel(
                    json.dumps(data, indent=2) if ok else msg,
                    border_style="green" if ok else "red",
                )
            )
            await self._refresh_data()
        elif bid == "btn_msg_share_ws" and payload:
            ok, msg, data = await self._command_executor.execute_command(
                "msg.share_workspace", folder_path=payload, recipient=rcpt, room_id=rid
            )
            out.update(
                Panel(
                    json.dumps(data, indent=2) if ok else msg,
                    border_style="green" if ok else "red",
                )
            )
            await self._refresh_data()
        elif bid == "btn_msg_sync":
            ok, msg, data = await self._command_executor.execute_command(
                "msg.sync_offline"
            )
            out.update(
                Panel(
                    json.dumps(data, indent=2) if ok else msg,
                    border_style="green" if ok else "red",
                )
            )
            await self._refresh_data()
        elif bid == "btn_msg_read" and rid:
            ok, msg, data = await self._command_executor.execute_command(
                "msg.mark_read", room_id=rid
            )
            out.update(
                Panel(
                    json.dumps(data, indent=2) if ok else msg,
                    border_style="green" if ok else "red",
                )
            )
            await self._refresh_data()
        elif bid == "btn_msg_run_cmd":
            raw = self.query_one("#messenger_raw_cmd", Input).value.strip()
            parts = raw.split(maxsplit=1)
            cmd = parts[0] if parts else "msg.status"
            if cmd not in self.COMMANDS:
                out.update(
                    Panel(f"Unsupported command: {cmd}", border_style="red")
                )
                return
            kwargs = parse_domain_kwargs(parts[1]) if len(parts) > 1 else {}
            ok, msg, data = await self._command_executor.execute_command(cmd, **kwargs)
            out.update(
                Panel(
                    json.dumps(data, indent=2, default=str) if ok else msg,
                    title=cmd,
                    border_style="green" if ok else "red",
                )
            )
            await self._refresh_data()
