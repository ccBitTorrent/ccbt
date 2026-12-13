"""Main dashboard P2P Messenger tab with Chats, Contacts, and Settings & Relay sub-tabs."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Optional

from rich.panel import Panel
from rich.table import Table

from ccbt.i18n import _
from ccbt.interface.content_load import schedule_widget_worker
from ccbt.interface.widgets.p2p_settings_panel import P2PAndProtocolSettingsWidget

if TYPE_CHECKING:
    from ccbt.interface.commands.executor import CommandExecutor
    from ccbt.interface.data_provider import DataProvider

try:
    from textual.containers import Container, Horizontal, Vertical
    from textual.widgets import Button, DataTable, Input, Static, Tab, Tabs
except ImportError:  # pragma: no cover
    Container = object  # type: ignore[misc, assignment]
    Horizontal = object  # type: ignore[misc, assignment]
    Vertical = object  # type: ignore[misc, assignment]
    Button = object  # type: ignore[misc, assignment]
    DataTable = object  # type: ignore[misc, assignment]
    Input = object  # type: ignore[misc, assignment]
    Static = object  # type: ignore[misc, assignment]
    Tab = object  # type: ignore[misc, assignment]
    Tabs = object  # type: ignore[misc, assignment]

logger = logging.getLogger(__name__)


class MessengerTabContent(Container):  # type: ignore[misc]
    """Embedded P2P Messenger tab featuring Chats/Live Files, Contacts, and Settings & Relay."""

    DEFAULT_CSS = """
    MessengerTabContent {
        height: 1fr;
        layout: vertical;
        overflow-y: auto;
    }
    #msg-tab-subtabs {
        height: auto;
        min-height: 3;
    }
    #msg-view-chats, #msg-view-contacts, #msg-view-settings {
        height: 1fr;
        layout: vertical;
    }
    .msg-hidden {
        display: none;
    }
    #msg-summary-banner {
        height: auto;
        min-height: 4;
    }
    #msg-rooms-table {
        height: 6;
    }
    #msg-chat-transcript {
        height: 1fr;
        min-height: 6;
        overflow-y: auto;
    }
    #msg-compose-row, #msg-actions-row, #msg-contact-form, #msg-contact-actions {
        height: 3;
    }
    #msg-contacts-table {
        height: 1fr;
        min-height: 6;
    }
    #msg-feedback {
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
        """Initialize Messenger dashboard tab."""
        super().__init__(*args, **kwargs)
        self._data_provider = data_provider
        self._command_executor = command_executor
        self._selected_room_id: Optional[str] = None
        self._room_ids_by_row: list[str] = []
        self._contact_pks_by_row: list[str] = []
        self._rooms_cols_ready = False
        self._contacts_cols_ready = False

    def compose(self) -> Any:  # pragma: no cover
        """Compose sub-tabs for Chats, Contacts, and Settings & Secure Relay."""
        yield Tabs(
            Tab(_("Chats & Live Files"), id="msg-subtab-chats"),
            Tab(_("Contacts & Identity"), id="msg-subtab-contacts"),
            Tab(_("Settings & Secure Relay"), id="msg-subtab-settings"),
            id="msg-tab-subtabs",
        )

        # Sub-view 1: Chats, Attachments & Live XET File Updates
        with Vertical(id="msg-view-chats"):
            yield Static(id="msg-summary-banner")
            yield DataTable(id="msg-rooms-table", zebra_stripes=True)
            yield Static(id="msg-chat-transcript")
            with Horizontal(id="msg-compose-row"):
                yield Input(
                    placeholder=_(
                        "Recipient pubkey (64-hex) or Room ID (optional if room selected)"
                    ),
                    id="msg-target-input",
                )
                yield Input(
                    placeholder=_(
                        "Type E2EE message, or file/folder path for Attach / Share Workspace..."
                    ),
                    id="msg-text-input",
                )
            with Horizontal(id="msg-actions-row"):
                yield Button(_("Send E2EE"), id="msg-send-btn", variant="primary")
                yield Button(
                    _("Attach File"), id="msg-attach-btn", variant="success"
                )
                yield Button(
                    _("Share XET Folder"),
                    id="msg-share-ws-btn",
                    variant="default",
                )
                yield Button(
                    _("Sync Relays"), id="msg-sync-btn", variant="default"
                )
                yield Button(
                    _("Refresh"), id="msg-refresh-btn", variant="default"
                )
                yield Button(
                    _("Full Screen"), id="msg-fullscreen-btn", variant="default"
                )

        # Sub-view 2: Contacts & Ed25519 Identity
        with Vertical(id="msg-view-contacts", classes="msg-hidden"):
            yield Static(id="msg-identity-card")
            yield DataTable(id="msg-contacts-table", zebra_stripes=True)
            with Horizontal(id="msg-contact-form"):
                yield Input(
                    placeholder=_("Contact Ed25519 Public Key (64 hex chars)"),
                    id="msg-contact-pk-input",
                )
                yield Input(
                    placeholder=_("Alias (e.g. Alice)"),
                    id="msg-contact-alias-input",
                )
                yield Input(
                    placeholder=_("Optional blind relay hint URL"),
                    id="msg-contact-relay-input",
                )
            with Horizontal(id="msg-contact-actions"):
                yield Button(
                    _("Add / Update Contact"),
                    id="msg-contact-add-btn",
                    variant="primary",
                )
                yield Button(
                    _("Remove Selected"),
                    id="msg-contact-remove-btn",
                    variant="warning",
                )

        # Sub-view 3: Dedicated Settings & Secure Relay Panel
        with Vertical(id="msg-view-settings", classes="msg-hidden"):
            yield P2PAndProtocolSettingsWidget(
                self._data_provider,
                self._command_executor,
                id="msg-embedded-settings-widget",
            )

        yield Static(id="msg-feedback")

    def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Initialize tables and start periodic refresh."""
        self._set_feedback(
            _(
                "End-to-End Encrypted P2P Messenger ready. Switch to 'Settings & Secure Relay' "
                "anytime to configure blind relays, IP-hiding mode, and XET custom magic."
            )
        )
        schedule_widget_worker(self, self._refresh_all)
        self.set_interval(3.0, lambda: schedule_widget_worker(self, self._refresh_all))

    def _set_feedback(self, text: str, *, error: bool = False) -> None:
        try:
            fb = self.query_one("#msg-feedback", Static)
            fb.update(
                Panel(
                    text,
                    title=_("Messenger"),
                    border_style="red" if error else "green",
                )
            )
        except Exception:
            pass

    def on_tabs_tab_activated(self, event: Any) -> None:  # pragma: no cover
        """Switch between Chats, Contacts, and Settings & Secure Relay sub-tabs."""
        tab = getattr(event, "tab", None)
        tid = getattr(tab, "id", "")
        if not str(tid).startswith("msg-subtab-"):
            return
        mapping = {
            "msg-subtab-chats": "msg-view-chats",
            "msg-subtab-contacts": "msg-view-contacts",
            "msg-subtab-settings": "msg-view-settings",
        }
        for sub_id, view_id in mapping.items():
            try:
                view = self.query_one(f"#{view_id}", Vertical)
                if sub_id == tid:
                    view.remove_class("msg-hidden")
                else:
                    view.add_class("msg-hidden")
            except Exception:
                pass

    async def _exec(self, cmd: str, **kwargs: Any) -> tuple[bool, str, Any]:
        res = await self._command_executor.execute_command(cmd, **kwargs)
        if hasattr(res, "success"):
            return (
                bool(res.success),
                str(getattr(res, "error", "") or ""),
                getattr(res, "data", None),
            )
        if isinstance(res, tuple) and len(res) == 3:
            return bool(res[0]), str(res[1] or ""), res[2]
        return False, "Unexpected result", None

    async def _refresh_all(self) -> None:
        """Refresh rooms, messages, contacts, and live encryption/relay summary."""
        try:
            status = await self._data_provider.get_messenger_status()
            rooms = await self._data_provider.list_messenger_rooms()
            contacts = await self._data_provider.list_messenger_contacts()

            if self._selected_room_id is None and rooms:
                self._selected_room_id = str(rooms[0].get("room_id"))

            messages = await self._data_provider.list_messenger_messages(
                room_id=self._selected_room_id, limit=40
            )
            self._render_summary_and_identity(status)
            self._render_rooms(rooms)
            self._render_transcript(messages)
            self._render_contacts(contacts)
        except Exception as exc:
            logger.debug("Messenger tab refresh error: %s", exc)

    def _render_summary_and_identity(self, status: dict[str, Any]) -> None:
        ident = status.get("identity", {})
        relay = status.get("relay", {})
        magic = status.get("xet_magic", {}).get(
            "default", status.get("xet_magic", {}).get("default_profile", {})
        )
        pk = str(ident.get("public_key", ""))
        fp = str(ident.get("safety_fingerprint", ""))

        relay_label = (
            "[bold green]Relay-Only (IP Hidden)[/bold green]"
            if relay.get("enable_secure_relay") and relay.get("secure_relay_only")
            else (
                "[green]Blind Relay ON[/green]"
                if relay.get("enable_secure_relay")
                else "[dim]Direct P2P + DHT Inbox[/dim]"
            )
        )
        magic_label = (
            "[green]HF Default[/green]"
            if magic.get("is_hf_compatible", True)
            else f"[yellow]Custom ({magic.get('profile_id', 'custom')})[/yellow]"
        )

        try:
            banner = self.query_one("#msg-summary-banner", Static)
            grid = Table.grid(expand=True, padding=(0, 2))
            grid.add_column(ratio=1)
            grid.add_column(ratio=1)
            grid.add_row(
                f"[bold]E2EE:[/bold] {ident.get('cipher_suite', 'chacha20_poly1305')} "
                f"({'FS+Ratchet' if ident.get('forward_secrecy', True) else 'Static'})",
                f"[bold]Transport:[/bold] {relay_label} | [bold]XET Magic:[/bold] {magic_label}",
            )
            grid.add_row(
                f"[bold]Contacts:[/bold] {status.get('contacts_count', 0)} | "
                f"[bold]Rooms:[/bold] {status.get('rooms_count', 0)} | "
                f"[bold]Unread:[/bold] {status.get('unread_total', 0)}",
                f"[bold]Safety FP:[/bold] {fp}",
            )
            banner.update(
                Panel(grid, title=_("Secure P2P Messenger"), border_style="cyan")
            )
        except Exception:
            pass

        try:
            id_card = self.query_one("#msg-identity-card", Static)
            id_card.update(
                Panel(
                    f"[bold cyan]Ed25519 Public Key:[/bold cyan] {pk}\n"
                    f"[bold green]Safety Fingerprint:[/bold green] {fp}\n"
                    f"[bold]Blind Relay Tag:[/bold] {ident.get('relay_mailbox_tag', '')}  |  "
                    f"[bold]BEP 44 Inbox:[/bold] {ident.get('bep44_inbox_target', '')}",
                    title=_("Your Verifiable Identity"),
                    border_style="green",
                )
            )
        except Exception:
            pass

    def _render_rooms(self, rooms: list[dict[str, Any]]) -> None:
        try:
            tbl = self.query_one("#msg-rooms-table", DataTable)
            if not self._rooms_cols_ready:
                tbl.add_columns("Room", "Type", "XET Magic", "Unread", "Room ID")
                self._rooms_cols_ready = True
            tbl.clear()
            self._room_ids_by_row.clear()
            for r in rooms:
                rid = str(r.get("room_id", ""))
                self._room_ids_by_row.append(rid)
                tbl.add_row(
                    str(r.get("name", rid)),
                    str(r.get("room_type", "direct")),
                    str(r.get("magic_profile_id", "hf")),
                    str(r.get("unread_count", 0)),
                    rid,
                )
        except Exception:
            pass

    def _render_transcript(self, messages: list[dict[str, Any]]) -> None:
        try:
            box = self.query_one("#msg-chat-transcript", Static)
            if not messages:
                box.update(
                    Panel(
                        _("No messages in selected room yet."),
                        title=_("Decrypted E2EE Conversation & Live File Updates"),
                        border_style="dim",
                    )
                )
                return
            lines: list[str] = []
            for m in messages[-20:]:
                sender = str(m.get("sender_pk", ""))[:10]
                arrow = "->" if m.get("direction") == "outbound" else "<-"
                payload = m.get("payload", {})
                ptype = payload.get("type", "chat.text")
                text = str(payload.get("text", ""))
                if ptype == "xet.live_update":
                    lines.append(
                        f"[bold magenta]{arrow} {sender} [LIVE FILE]:[/bold magenta] {text} "
                        f"[dim](hash={str(payload.get('new_file_hash', ''))[:12]} "
                        f"magic={payload.get('magic_profile_id', 'hf')})[/dim]"
                    )
                    diff = str(payload.get("diff_preview", "")).strip()
                    if diff:
                        lines.extend(
                            f"    [dim]{dline}[/dim]"
                            for dline in diff.splitlines()[:4]
                        )
                elif ptype == "chat.attachment":
                    att = payload.get("attachment", {})
                    lines.append(
                        f"[bold yellow]{arrow} {sender} [ATTACHMENT id={m.get('msg_id', '')[:8]}]:[/bold yellow] "
                        f"{att.get('name')} ({att.get('size', 0)} B via {att.get('transport')}, CEK-encrypted)"
                    )
                elif ptype == "xet.workspace_invite":
                    lines.append(
                        f"[bold cyan]{arrow} {sender} [WORKSPACE INVITE id={m.get('msg_id', '')[:8]}]:[/bold cyan] {text}"
                    )
                else:
                    lines.append(
                        f"[bold]{arrow} {sender}[/bold] [dim]({m.get('transport')})[/dim]: {text}"
                    )
            box.update(
                Panel(
                    "\n".join(lines),
                    title=_(
                        "Decrypted E2EE Conversation & Live File Updates [{r}]"
                    ).format(r=self._selected_room_id or "all"),
                    border_style="blue",
                )
            )
        except Exception:
            pass

    def _render_contacts(self, contacts: list[dict[str, Any]]) -> None:
        try:
            tbl = self.query_one("#msg-contacts-table", DataTable)
            if not self._contacts_cols_ready:
                tbl.add_columns("Alias", "Ed25519 Public Key", "Trusted", "Relay Hints")
                self._contacts_cols_ready = True
            tbl.clear()
            self._contact_pks_by_row.clear()
            for c in contacts:
                pk = str(c.get("public_key", ""))
                self._contact_pks_by_row.append(pk)
                tbl.add_row(
                    str(c.get("alias", "")),
                    pk,
                    "Yes" if c.get("trusted") else "No",
                    ", ".join(c.get("relay_hints", [])),
                )
        except Exception:
            pass

    def on_data_table_row_highlighted(self, event: Any) -> None:  # pragma: no cover
        """Update selected room when highlighting row in rooms table."""
        tbl_id = getattr(event.data_table, "id", "")
        idx = getattr(event, "cursor_row", 0)
        if tbl_id == "msg-rooms-table" and 0 <= idx < len(self._room_ids_by_row):
            self._selected_room_id = self._room_ids_by_row[idx]
            schedule_widget_worker(self, self._refresh_all)

    def _resolve_target(self) -> tuple[Optional[str], Optional[str]]:
        raw = self.query_one("#msg-target-input", Input).value.strip()
        if len(raw) == 64:
            return raw, None
        if raw:
            return None, raw
        return None, self._selected_room_id

    async def on_button_pressed(self, event: Any) -> None:  # pragma: no cover
        """Handle chat, attachment, workspace share, relay sync, and contact buttons."""
        bid = getattr(event.button, "id", "")
        if bid == "msg-send-btn":
            text = self.query_one("#msg-text-input", Input).value.strip()
            if not text:
                self._set_feedback(_("Enter a message to send."), error=True)
                return
            rcpt, rid = self._resolve_target()
            ok, err, data = await self._exec(
                "msg.send", text=text, recipient=rcpt, room_id=rid
            )
            if ok:
                self.query_one("#msg-text-input", Input).value = ""
                if isinstance(data, dict) and data.get("room_id"):
                    self._selected_room_id = str(data["room_id"])
                self._set_feedback(
                    _("Sent E2EE message via {t}.").format(
                        t=(data or {}).get("transport", "p2p")
                    )
                )
                await self._refresh_all()
            else:
                self._set_feedback(err, error=True)

        elif bid == "msg-attach-btn":
            fpath = self.query_one("#msg-text-input", Input).value.strip()
            if not fpath:
                self._set_feedback(
                    _("Enter file path in the message box to encrypt & attach."),
                    error=True,
                )
                return
            rcpt, rid = self._resolve_target()
            ok, err, data = await self._exec(
                "msg.send_attachment", file_path=fpath, recipient=rcpt, room_id=rid
            )
            if ok:
                self.query_one("#msg-text-input", Input).value = ""
                self._set_feedback(
                    _("Encrypted & sent attachment via {t}.").format(
                        t=(data or {}).get("transport", "cas")
                    )
                )
                await self._refresh_all()
            else:
                self._set_feedback(err, error=True)

        elif bid == "msg-share-ws-btn":
            folder = self.query_one("#msg-text-input", Input).value.strip()
            if not folder:
                self._set_feedback(
                    _("Enter folder path in the message box to share XET workspace."),
                    error=True,
                )
                return
            rcpt, rid = self._resolve_target()
            ok, err, _data = await self._exec(
                "msg.share_workspace",
                folder_path=folder,
                recipient=rcpt,
                room_id=rid,
            )
            if ok:
                self.query_one("#msg-text-input", Input).value = ""
                self._set_feedback(
                    _("Sent E2EE XET Workspace Invite (.tonic + magic profile).")
                )
                await self._refresh_all()
            else:
                self._set_feedback(err, error=True)

        elif bid == "msg-sync-btn":
            ok, err, data = await self._exec("msg.sync_offline")
            if ok and isinstance(data, dict):
                self._set_feedback(
                    _("Synced relays/offline inbox: ingested={i}").format(
                        i=data.get("ingested", 0)
                    )
                )
                await self._refresh_all()
            else:
                self._set_feedback(err, error=True)

        elif bid == "msg-refresh-btn":
            await self._refresh_all()

        elif bid == "msg-fullscreen-btn":
            app = getattr(self, "app", None)
            if app is not None and hasattr(app, "action_messenger"):
                await app.action_messenger()

        elif bid == "msg-contact-add-btn":
            pk = self.query_one("#msg-contact-pk-input", Input).value.strip()
            alias = self.query_one("#msg-contact-alias-input", Input).value.strip()
            hint = self.query_one("#msg-contact-relay-input", Input).value.strip()
            ok, err, _c_res = await self._exec(
                "msg.contact_add",
                public_key=pk,
                alias=alias or f"peer-{pk[:8]}",
                relay_hints=[hint] if hint else None,
            )
            if ok:
                self.query_one("#msg-contact-pk-input", Input).value = ""
                self.query_one("#msg-contact-alias-input", Input).value = ""
                self._set_feedback(_("Saved verified Ed25519 contact."))
                await self._refresh_all()
            else:
                self._set_feedback(err, error=True)

        elif bid == "msg-contact-remove-btn":
            tbl = self.query_one("#msg-contacts-table", DataTable)
            row = getattr(tbl, "cursor_row", 0)
            if 0 <= row < len(self._contact_pks_by_row):
                pk = self._contact_pks_by_row[row]
                ok, err, _rm_res = await self._exec(
                    "msg.contact_remove", public_key=pk
                )
                if ok:
                    self._set_feedback(_("Removed contact {p}...").format(p=pk[:12]))
                    await self._refresh_all()
                else:
                    self._set_feedback(err, error=True)
