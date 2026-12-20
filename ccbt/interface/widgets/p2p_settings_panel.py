"""Dedicated Settings Tab Widget for Secure Relay, P2P Messenger, XET Magic & IPFS."""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Any, Optional

from rich.panel import Panel
from rich.table import Table

from ccbt.i18n import _
from ccbt.interface.content_load import schedule_widget_worker

if TYPE_CHECKING:
    from ccbt.interface.commands.executor import CommandExecutor
    from ccbt.interface.data_provider import DataProvider

try:
    from textual.containers import Container, Horizontal, VerticalScroll
    from textual.widgets import Button, Input, Select, Static, Switch
except ImportError:  # pragma: no cover
    Container = object  # type: ignore[misc, assignment]
    Horizontal = object  # type: ignore[misc, assignment]
    VerticalScroll = object  # type: ignore[misc, assignment]
    Button = object  # type: ignore[misc, assignment]
    Input = object  # type: ignore[misc, assignment]
    Select = object  # type: ignore[misc, assignment]
    Static = object  # type: ignore[misc, assignment]
    Switch = object  # type: ignore[misc, assignment]

logger = logging.getLogger(__name__)


class P2PAndProtocolSettingsWidget(Container):  # type: ignore[misc]
    """Interactive Settings Panel for Secure Relay, Messenger E2EE, XET Magic & IPFS."""

    DEFAULT_CSS = """
    P2PAndProtocolSettingsWidget {
        height: 1fr;
        layout: vertical;
        overflow-y: auto;
    }
    #p2p-settings-status-banner {
        height: auto;
        min-height: 5;
    }
    #p2p-settings-scroll {
        height: 1fr;
        overflow-y: auto;
        padding: 0 1;
    }
    .settings-section-header {
        margin-top: 1;
        text-style: bold;
        color: $accent;
    }
    .settings-row {
        height: 3;
        align: left middle;
    }
    .settings-label {
        width: 34;
        content-align: left middle;
    }
    .settings-control {
        width: 1fr;
    }
    #p2p-settings-actions {
        height: 3;
        padding: 0 1;
    }
    #p2p-settings-feedback {
        height: auto;
        min-height: 3;
    }
    """

    def __init__(
        self,
        data_provider: Optional[DataProvider],
        command_executor: CommandExecutor,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        """Initialize interactive settings panel."""
        super().__init__(*args, **kwargs)
        self._data_provider = data_provider
        self._command_executor = command_executor
        self._feedback_msg = _(
            "Configure Blind Secure Relay, IP-Privacy Mode, Messenger E2EE, "
            "XET Magic Number (HF Default vs Private Custom Magic), and IPFS."
        )

    def compose(self) -> Any:  # pragma: no cover
        """Compose interactive settings form."""
        yield Static(id="p2p-settings-status-banner")

        with VerticalScroll(id="p2p-settings-scroll"):
            # --- 1. Blind Secure Relay & Offline Delivery ---
            yield Static(
                _("1. Blind E2EE Secure Relay & Offline Delivery"),
                classes="settings-section-header",
            )
            with Horizontal(classes="settings-row"):
                yield Static(_("Enable Blind Secure Relay"), classes="settings-label")
                yield Switch(value=False, id="cfg-enable-secure-relay")
                yield Static(
                    _("Strict Relay-Only (Hide IP)"), classes="settings-label"
                )
                yield Switch(value=False, id="cfg-secure-relay-only")

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Secure Relay URLs (comma-sep)"), classes="settings-label"
                )
                yield Input(
                    placeholder="https://relay.example.org, loopback://default",
                    id="cfg-secure-relay-urls",
                    classes="settings-control",
                )

            with Horizontal(classes="settings-row"):
                yield Static(_("Relay Bearer Auth Token"), classes="settings-label")
                yield Input(
                    placeholder=_("Optional private relay token"),
                    password=True,
                    id="cfg-secure-relay-token",
                    classes="settings-control",
                )

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Trusted Relay Peer Pubkeys"), classes="settings-label"
                )
                yield Input(
                    placeholder=_("Comma-separated 64-hex Ed25519 peer public keys"),
                    id="cfg-trusted-relay-peers",
                    classes="settings-control",
                )

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("BEP 44 DHT Offline Inbox"), classes="settings-label"
                )
                yield Switch(value=True, id="cfg-dht-offline-inbox")
                yield Static(_("Offline Store Backend"), classes="settings-label")
                yield Select(
                    [
                        ("Auto (IPFS -> DHT Mailbox)", "auto"),
                        ("IPFS Encrypted Blocks", "ipfs"),
                        ("XET CAS Encrypted XORBs", "xet_cas"),
                        ("Blind Relay Only", "relay"),
                    ],
                    value="auto",
                    allow_blank=False,
                    id="cfg-offline-backend",
                )

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Offline Retention TTL (sec)"), classes="settings-label"
                )
                yield Input(
                    value="604800",
                    id="cfg-offline-ttl",
                    classes="settings-control",
                )

            # --- 2. Messenger E2EE, Transports, Attachments & Live File Sync ---
            yield Static(
                _("2. P2P Messenger E2EE, Attachments & Live File Updates"),
                classes="settings-section-header",
            )
            with Horizontal(classes="settings-row"):
                yield Static(_("Enable P2P Messenger"), classes="settings-label")
                yield Switch(value=True, id="cfg-enable-messenger")
                yield Static(
                    _("Forward Secrecy (X25519+Ratchet)"), classes="settings-label"
                )
                yield Switch(value=True, id="cfg-forward-secrecy")

            with Horizontal(classes="settings-row"):
                yield Static(_("AEAD Cipher Suite"), classes="settings-label")
                yield Select(
                    [
                        ("ChaCha20-Poly1305 (Recommended)", "chacha20_poly1305"),
                        ("AES-256-GCM", "aes_256_gcm"),
                    ],
                    value="chacha20_poly1305",
                    allow_blank=False,
                    id="cfg-cipher-suite",
                )
                yield Static(
                    _("Allowlist Contacts Only"), classes="settings-label"
                )
                yield Switch(value=False, id="cfg-require-allowlist")

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Direct BEP 10 Transport"), classes="settings-label"
                )
                yield Switch(value=True, id="cfg-enable-bep10")
                yield Static(
                    _("WebRTC DataChannel Transport"), classes="settings-label"
                )
                yield Switch(value=True, id="cfg-enable-webrtc")

            with Horizontal(classes="settings-row"):
                yield Static(_("Encrypt All Attachments"), classes="settings-label")
                yield Switch(value=True, id="cfg-encrypt-attachments")
                yield Static(_("Attachment Transport"), classes="settings-label")
                yield Select(
                    [
                        ("Auto (Inline <=32KB, else CAS/IPFS)", "auto"),
                        ("XET CAS Encrypted Chunks", "xet_cas"),
                        ("IPFS Encrypted CIDs", "ipfs"),
                        ("Inline Envelope Only", "inline"),
                    ],
                    value="auto",
                    allow_blank=False,
                    id="cfg-attachment-transport",
                )

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Max Attachment Size (MiB)"), classes="settings-label"
                )
                yield Input(
                    value="1024",
                    id="cfg-max-attachment-mb",
                    classes="settings-control",
                )
                yield Static(
                    _("Auto-Pin IPFS Attachments"), classes="settings-label"
                )
                yield Switch(value=True, id="cfg-auto-pin-ipfs")

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Live Shared File Updates"), classes="settings-label"
                )
                yield Switch(value=True, id="cfg-live-file-updates")
                yield Static(
                    _("Auto-Accept Trusted Invites"), classes="settings-label"
                )
                yield Switch(value=False, id="cfg-auto-accept-invites")

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Encrypt Local History (AES-GCM)"), classes="settings-label"
                )
                yield Switch(value=True, id="cfg-encrypt-history")
                yield Static(
                    _("History Retention (days)"), classes="settings-label"
                )
                yield Input(
                    value="90",
                    id="cfg-history-days",
                    classes="settings-control",
                )

            # --- 3. XET Magic Number & Hugging Face Compatibility ---
            yield Static(
                _("3. XET Magic Number & Private Workspace Security"),
                classes="settings-section-header",
            )
            with Horizontal(classes="settings-row"):
                yield Static(_("XET Magic Mode"), classes="settings-label")
                yield Select(
                    [
                        (
                            "HF Default (Hugging Face HFRepoMetaData v2)",
                            "hf_default",
                        ),
                        (
                            "Custom Header (Private 32B Shard Tag + XORB Ver)",
                            "custom_header",
                        ),
                        (
                            "Custom Keyed (Private BLAKE3 Keys + Permuted Gearhash)",
                            "custom_keyed",
                        ),
                    ],
                    value="hf_default",
                    allow_blank=False,
                    id="cfg-xet-magic-mode",
                )

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Custom XET Magic (0x hex/phrase)"), classes="settings-label"
                )
                yield Input(
                    placeholder=_(
                        "0x<64-hex-chars> or secret passphrase (used when not hf_default)"
                    ),
                    password=True,
                    id="cfg-xet-custom-magic",
                    classes="settings-control",
                )

            with Horizontal(classes="settings-row"):
                yield Static(
                    _("Reject Peer Magic Mismatch"), classes="settings-label"
                )
                yield Switch(value=True, id="cfg-xet-reject-mismatch")

            # --- 4. IPFS Node & Gateways ---
            yield Static(
                _("4. IPFS Node & Gateways (Attachments & Offline Store)"),
                classes="settings-section-header",
            )
            with Horizontal(classes="settings-row"):
                yield Static(_("Enable IPFS Protocol"), classes="settings-label")
                yield Switch(value=True, id="cfg-ipfs-enable")
                yield Static(_("Enable Local CID Pinning"), classes="settings-label")
                yield Switch(value=True, id="cfg-ipfs-pinning")

            with Horizontal(classes="settings-row"):
                yield Static(_("Kubo RPC API URL"), classes="settings-label")
                yield Input(
                    value="http://127.0.0.1:5001",
                    id="cfg-ipfs-api-url",
                    classes="settings-control",
                )

            # --- 5. Tor Onion Routing, Stream Isolation & Hidden Services ---
            yield Static(
                _("5. Tor Onion Routing, Stream Isolation & v3 Hidden Services"),
                classes="settings-section-header",
            )
            with Horizontal(classes="settings-row"):
                yield Static(_("Enable Tor Onion Routing"), classes="settings-label")
                yield Switch(value=False, id="cfg-tor-enabled")
                yield Static(
                    _("Provision v3 .onion Seeding"), classes="settings-label"
                )
                yield Switch(value=False, id="cfg-tor-onion-seeding")

            with Horizontal(classes="settings-row"):
                yield Static(_("Tor Privacy & Leak Mode"), classes="settings-label")
                yield Select(
                    [
                        ("Disabled (Clearnet)", "disabled"),
                        ("Tor Strict (Zero UDP/DHT/IP Leaks)", "tor_strict"),
                        ("Tor Onion-Only (.onion Swarms Only)", "tor_onion_only"),
                        ("Tor Hybrid (.onion via Tor + Clearnet)", "tor_hybrid"),
                    ],
                    value="disabled",
                    allow_blank=False,
                    id="cfg-tor-privacy-mode",
                )
                yield Static(_("Circuit Stream Isolation"), classes="settings-label")
                yield Select(
                    [
                        ("Per Swarm / Room (Recommended)", "per_swarm"),
                        ("Per Subsystem", "per_subsystem"),
                        ("Single Shared Circuit", "single_circuit"),
                    ],
                    value="per_swarm",
                    allow_blank=False,
                    id="cfg-tor-isolation",
                )

            with Horizontal(classes="settings-row"):
                yield Static(_("Tor SOCKS5h Host"), classes="settings-label")
                yield Input(
                    value="127.0.0.1",
                    id="cfg-tor-socks-host",
                    classes="settings-control",
                )
                yield Static(_("Tor SOCKS5h Port"), classes="settings-label")
                yield Input(
                    value="9050",
                    id="cfg-tor-socks-port",
                    classes="settings-control",
                )

            with Horizontal(classes="settings-row"):
                yield Static(_("Enable Tor ControlPort"), classes="settings-label")
                yield Switch(value=False, id="cfg-tor-control-enabled")
                yield Static(_("Tor ControlPort Port"), classes="settings-label")
                yield Input(
                    value="9051",
                    id="cfg-tor-control-port",
                    classes="settings-control",
                )

        with Horizontal(id="p2p-settings-actions"):
            yield Button(
                _("Save & Apply Settings"),
                id="btn-p2p-save-settings",
                variant="primary",
            )
            yield Button(
                _("Sync Secure Relays Now"),
                id="btn-p2p-sync-relays",
                variant="success",
            )
            yield Button(
                _("Rotate Tor Circuits"),
                id="btn-p2p-tor-newnym",
                variant="default",
            )
            yield Button(
                _("Reset XET Magic to HF Default"),
                id="btn-p2p-reset-hf-magic",
                variant="warning",
            )
            yield Button(
                _("Refresh"),
                id="btn-p2p-refresh-settings",
                variant="default",
            )

        yield Static(id="p2p-settings-feedback")

    def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Populate form values from current configuration & runtime status."""
        self._render_feedback(self._feedback_msg)
        schedule_widget_worker(self, self._load_current_settings)

    def _render_feedback(self, text: str, *, error: bool = False) -> None:
        try:
            fb = self.query_one("#p2p-settings-feedback", Static)
            border = "red" if error else "blue"
            fb.update(Panel(text, title=_("Settings Status"), border_style=border))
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
        return False, "Unexpected command result", None

    async def _load_current_settings(self) -> None:
        """Load current config + live status into switches, selects, and inputs."""
        try:
            _ok_cfg, _err_cfg, cfg_data = await self._exec("config.get")
            raw_cfg = cfg_data if isinstance(cfg_data, dict) else {}
            cfg = (
                raw_cfg.get("config", raw_cfg)
                if isinstance(raw_cfg.get("config"), dict) or "messenger" not in raw_cfg
                else raw_cfg
            )
            if isinstance(raw_cfg.get("config"), dict):
                cfg = raw_cfg["config"]
            elif isinstance(raw_cfg, dict):
                cfg = raw_cfg
            else:
                cfg = {}
            msg_cfg = cfg.get("messenger", {}) if isinstance(cfg, dict) else {}
            xet_cfg = cfg.get("xet_sync", {}) if isinstance(cfg, dict) else {}
            ipfs_cfg = cfg.get("ipfs", {}) if isinstance(cfg, dict) else {}
            tor_cfg = cfg.get("tor", {}) if isinstance(cfg, dict) else {}

            msg_status: dict[str, Any] = {}
            if self._data_provider and hasattr(
                self._data_provider, "get_messenger_status"
            ):
                msg_status = await self._data_provider.get_messenger_status()
            if not msg_status:
                _ok_m, _em, m_data = await self._exec("msg.status")
                if isinstance(m_data, dict):
                    msg_status = m_data

            _ok_x, _ex, magic_data = await self._exec("xet.get_magic")
            magic_default = (
                magic_data.get("default", magic_data)
                if isinstance(magic_data, dict)
                else {}
            )

            self._update_status_banner(msg_status, magic_default)
            self._populate_controls(
                msg_cfg, xet_cfg, ipfs_cfg, msg_status, magic_default, tor_cfg=tor_cfg
            )
        except Exception as exc:
            logger.debug("Failed loading P2P settings panel: %s", exc)

    def _update_status_banner(
        self, msg_status: dict[str, Any], magic_default: dict[str, Any]
    ) -> None:
        try:
            banner = self.query_one("#p2p-settings-status-banner", Static)
            ident = msg_status.get("identity", {})
            relay = msg_status.get("relay", {})
            fp = ident.get("safety_fingerprint", "N/A")
            pk_short = str(ident.get("public_key", ""))[:20]
            relay_state = (
                "[bold green]ENABLED (Relay-Only Hide-IP)[/bold green]"
                if relay.get("enable_secure_relay") and relay.get("secure_relay_only")
                else (
                    "[green]ENABLED (Hybrid)[/green]"
                    if relay.get("enable_secure_relay")
                    else "[dim]Disabled (Direct P2P / Offline DHT)[/dim]"
                )
            )
            is_hf = bool(magic_default.get("is_hf_compatible", True))
            magic_badge = (
                "[green]HF Default (HFRepoMetaData v2 compatible)[/green]"
                if is_hf
                else (
                    f"[yellow]Private Custom Magic ({magic_default.get('mode')} | "
                    f"id={magic_default.get('profile_id')})[/yellow]"
                )
            )
            tbl = Table.grid(expand=True, padding=(0, 2))
            tbl.add_column(ratio=1)
            tbl.add_column(ratio=1)
            tbl.add_row(
                f"[bold]Ed25519 Key:[/bold] {pk_short}...  [bold]Safety:[/bold] {fp}",
                f"[bold]Secure Relay:[/bold] {relay_state}",
            )
            tbl.add_row(
                f"[bold]XET Magic:[/bold] {magic_badge}",
                f"[bold]Relayed Pushed/Pulled:[/bold] {relay.get('pushed_count', 0)} / {relay.get('pulled_count', 0)}",
            )
            banner.update(
                Panel(
                    tbl,
                    title=_("Live Security, Relay & XET Magic Status"),
                    border_style="cyan",
                )
            )
        except Exception:
            pass

    def _populate_controls(
        self,
        msg_cfg: dict[str, Any],
        xet_cfg: dict[str, Any],
        ipfs_cfg: dict[str, Any],
        msg_status: dict[str, Any],
        magic_default: dict[str, Any],
        tor_cfg: Optional[dict[str, Any]] = None,
    ) -> None:
        relay_live = msg_status.get("relay", {})

        def _set_switch(wid: str, val: bool) -> None:
            with contextlib.suppress(Exception):
                self.query_one(f"#{wid}", Switch).value = bool(val)

        def _set_input(wid: str, val: str) -> None:
            with contextlib.suppress(Exception):
                self.query_one(f"#{wid}", Input).value = str(val)

        def _set_select(wid: str, val: str) -> None:
            with contextlib.suppress(Exception):
                self.query_one(f"#{wid}", Select).value = val

        _set_switch(
            "cfg-enable-secure-relay",
            msg_cfg.get(
                "enable_secure_relay", relay_live.get("enable_secure_relay", False)
            ),
        )
        _set_switch(
            "cfg-secure-relay-only",
            msg_cfg.get(
                "secure_relay_only", relay_live.get("secure_relay_only", False)
            ),
        )
        urls = msg_cfg.get(
            "secure_relay_urls", relay_live.get("secure_relay_urls", [])
        )
        _set_input(
            "cfg-secure-relay-urls",
            ", ".join(urls) if isinstance(urls, list) else str(urls or ""),
        )
        if msg_cfg.get("secure_relay_auth_token"):
            _set_input(
                "cfg-secure-relay-token", str(msg_cfg["secure_relay_auth_token"])
            )
        t_peers = msg_cfg.get(
            "trusted_relay_peers", relay_live.get("trusted_relay_peers", [])
        )
        _set_input(
            "cfg-trusted-relay-peers",
            ", ".join(t_peers) if isinstance(t_peers, list) else str(t_peers or ""),
        )
        _set_switch(
            "cfg-dht-offline-inbox",
            msg_cfg.get("enable_dht_offline_inbox", True),
        )
        _set_select(
            "cfg-offline-backend",
            str(msg_cfg.get("offline_store_backend", "auto")),
        )
        _set_input(
            "cfg-offline-ttl",
            str(msg_cfg.get("offline_ttl_seconds", 604800)),
        )

        _set_switch("cfg-enable-messenger", msg_cfg.get("enable_messenger", True))
        _set_switch(
            "cfg-forward-secrecy", msg_cfg.get("enable_forward_secrecy", True)
        )
        _set_select(
            "cfg-cipher-suite",
            str(msg_cfg.get("cipher_suite", "chacha20_poly1305")),
        )
        _set_switch(
            "cfg-require-allowlist",
            msg_cfg.get("require_allowlist_contacts", False),
        )
        _set_switch("cfg-enable-bep10", msg_cfg.get("enable_direct_bep10", True))
        _set_switch(
            "cfg-enable-webrtc", msg_cfg.get("enable_webrtc_datachannel", True)
        )
        _set_switch(
            "cfg-encrypt-attachments", msg_cfg.get("encrypt_attachments", True)
        )
        _set_select(
            "cfg-attachment-transport",
            str(msg_cfg.get("attachment_transport", "auto")),
        )
        _set_input(
            "cfg-max-attachment-mb",
            str(msg_cfg.get("max_attachment_size_mb", 1024)),
        )
        _set_switch(
            "cfg-auto-pin-ipfs", msg_cfg.get("auto_pin_ipfs_attachments", True)
        )
        _set_switch(
            "cfg-live-file-updates", msg_cfg.get("enable_live_file_updates", True)
        )
        _set_switch(
            "cfg-auto-accept-invites",
            msg_cfg.get("auto_accept_workspace_invites", False),
        )
        _set_switch(
            "cfg-encrypt-history", msg_cfg.get("encrypt_local_history", True)
        )
        _set_input(
            "cfg-history-days", str(msg_cfg.get("history_retention_days", 90))
        )

        active_magic_mode = str(
            xet_cfg.get("magic_mode") or magic_default.get("mode") or "hf_default"
        )
        _set_select("cfg-xet-magic-mode", active_magic_mode)
        if xet_cfg.get("custom_magic"):
            _set_input("cfg-xet-custom-magic", str(xet_cfg["custom_magic"]))
        _set_switch(
            "cfg-xet-reject-mismatch",
            xet_cfg.get("reject_magic_mismatch", True),
        )

        _set_switch("cfg-ipfs-enable", ipfs_cfg.get("enable_ipfs", True))
        _set_switch("cfg-ipfs-pinning", ipfs_cfg.get("enable_pinning", True))
        if ipfs_cfg.get("api_url"):
            _set_input("cfg-ipfs-api-url", str(ipfs_cfg["api_url"]))

        t_cfg = tor_cfg or {}
        _set_switch("cfg-tor-enabled", t_cfg.get("enabled", False))
        _set_switch("cfg-tor-onion-seeding", t_cfg.get("enable_onion_seeding", False))
        _set_select(
            "cfg-tor-privacy-mode", str(t_cfg.get("privacy_mode", "disabled"))
        )
        _set_select(
            "cfg-tor-isolation", str(t_cfg.get("stream_isolation", "per_swarm"))
        )
        if t_cfg.get("socks_host"):
            _set_input("cfg-tor-socks-host", str(t_cfg["socks_host"]))
        if t_cfg.get("socks_port"):
            _set_input("cfg-tor-socks-port", str(t_cfg["socks_port"]))
        _set_switch("cfg-tor-control-enabled", t_cfg.get("control_enabled", False))
        if t_cfg.get("control_port"):
            _set_input("cfg-tor-control-port", str(t_cfg["control_port"]))

    async def save_and_apply_all(self) -> None:
        """Persist settings via config.set AND hot-apply Secure Relay & XET Magic."""
        try:
            enable_relay = self.query_one("#cfg-enable-secure-relay", Switch).value
            relay_only = self.query_one("#cfg-secure-relay-only", Switch).value
            relay_urls_raw = self.query_one("#cfg-secure-relay-urls", Input).value
            relay_urls = [u.strip() for u in relay_urls_raw.split(",") if u.strip()]
            relay_token = self.query_one("#cfg-secure-relay-token", Input).value.strip()
            trusted_raw = self.query_one("#cfg-trusted-relay-peers", Input).value
            trusted_peers = [p.strip() for p in trusted_raw.split(",") if p.strip()]
            dht_inbox = self.query_one("#cfg-dht-offline-inbox", Switch).value
            offline_backend = str(self.query_one("#cfg-offline-backend", Select).value)
            offline_ttl = int(
                self.query_one("#cfg-offline-ttl", Input).value.strip() or "604800"
            )

            enable_msg = self.query_one("#cfg-enable-messenger", Switch).value
            fs_enabled = self.query_one("#cfg-forward-secrecy", Switch).value
            cipher_suite = str(self.query_one("#cfg-cipher-suite", Select).value)
            req_allowlist = self.query_one("#cfg-require-allowlist", Switch).value
            enable_bep10 = self.query_one("#cfg-enable-bep10", Switch).value
            enable_webrtc = self.query_one("#cfg-enable-webrtc", Switch).value
            enc_attach = self.query_one("#cfg-encrypt-attachments", Switch).value
            attach_transport = str(
                self.query_one("#cfg-attachment-transport", Select).value
            )
            max_attach_mb = int(
                self.query_one("#cfg-max-attachment-mb", Input).value.strip()
                or "1024"
            )
            auto_pin = self.query_one("#cfg-auto-pin-ipfs", Switch).value
            live_updates = self.query_one("#cfg-live-file-updates", Switch).value
            auto_invites = self.query_one("#cfg-auto-accept-invites", Switch).value
            enc_hist = self.query_one("#cfg-encrypt-history", Switch).value
            hist_days = int(
                self.query_one("#cfg-history-days", Input).value.strip() or "90"
            )

            magic_mode = str(self.query_one("#cfg-xet-magic-mode", Select).value)
            custom_magic = (
                self.query_one("#cfg-xet-custom-magic", Input).value.strip() or None
            )
            reject_mismatch = self.query_one(
                "#cfg-xet-reject-mismatch", Switch
            ).value

            ipfs_enable = self.query_one("#cfg-ipfs-enable", Switch).value
            ipfs_pinning = self.query_one("#cfg-ipfs-pinning", Switch).value
            ipfs_api_url = (
                self.query_one("#cfg-ipfs-api-url", Input).value.strip()
                or "http://127.0.0.1:5001"
            )

            tor_enabled = self.query_one("#cfg-tor-enabled", Switch).value
            tor_onion_seed = self.query_one("#cfg-tor-onion-seeding", Switch).value
            tor_mode = str(self.query_one("#cfg-tor-privacy-mode", Select).value)
            if tor_enabled and tor_mode == "disabled":
                tor_mode = "tor_strict"
            tor_isolation = str(self.query_one("#cfg-tor-isolation", Select).value)
            tor_socks_host = (
                self.query_one("#cfg-tor-socks-host", Input).value.strip()
                or "127.0.0.1"
            )
            tor_socks_port = int(
                self.query_one("#cfg-tor-socks-port", Input).value.strip() or "9050"
            )
            tor_ctrl_enabled = self.query_one(
                "#cfg-tor-control-enabled", Switch
            ).value
            tor_ctrl_port = int(
                self.query_one("#cfg-tor-control-port", Input).value.strip() or "9051"
            )

            if magic_mode != "hf_default" and not custom_magic:
                self._render_feedback(
                    _(
                        "Custom XET Magic hex or passphrase is required when XET Magic Mode is not HF Default."
                    ),
                    error=True,
                )
                return

            # 1. Hot-apply Blind Secure Relay runtime settings immediately
            ok_r, err_r, _relay_res = await self._exec(
                "msg.configure_relay",
                enable_secure_relay=enable_relay,
                relay_urls=relay_urls,
                auth_token=relay_token or None,
                secure_relay_only=relay_only,
                trusted_relay_peers=trusted_peers,
                enable_dht_offline_inbox=dht_inbox,
                offline_store_backend=offline_backend,
                offline_ttl_seconds=offline_ttl,
            )
            if not ok_r and err_r:
                logger.debug("Runtime msg.configure_relay note: %s", err_r)

            # 2. Hot-apply XET Magic Profile immediately
            ok_x, err_x, magic_res = await self._exec(
                "xet.set_magic",
                mode=magic_mode,
                custom_magic=custom_magic,
                reject_magic_mismatch=reject_mismatch,
            )
            if not ok_x:
                self._render_feedback(
                    _("XET Magic error: {e}").format(e=err_x), error=True
                )
                return

            # 3. Persist all settings into config via config.update
            nested_update: dict[str, Any] = {
                "messenger": {
                    "enable_secure_relay": enable_relay,
                    "secure_relay_only": relay_only,
                    "secure_relay_urls": relay_urls,
                    "trusted_relay_peers": trusted_peers,
                    "enable_dht_offline_inbox": dht_inbox,
                    "offline_store_backend": offline_backend,
                    "offline_ttl_seconds": offline_ttl,
                    "enable_messenger": enable_msg,
                    "enable_forward_secrecy": fs_enabled,
                    "cipher_suite": cipher_suite,
                    "require_allowlist_contacts": req_allowlist,
                    "enable_direct_bep10": enable_bep10,
                    "enable_webrtc_datachannel": enable_webrtc,
                    "encrypt_attachments": enc_attach,
                    "attachment_transport": attach_transport,
                    "max_attachment_size_mb": max_attach_mb,
                    "auto_pin_ipfs_attachments": auto_pin,
                    "enable_live_file_updates": live_updates,
                    "auto_accept_workspace_invites": auto_invites,
                    "encrypt_local_history": enc_hist,
                    "history_retention_days": hist_days,
                },
                "xet_sync": {
                    "magic_mode": magic_mode,
                    "reject_magic_mismatch": reject_mismatch,
                },
                "ipfs": {
                    "enable_ipfs": ipfs_enable,
                    "enable_pinning": ipfs_pinning,
                    "api_url": ipfs_api_url,
                },
                "tor": {
                    "enabled": tor_enabled,
                    "privacy_mode": tor_mode,
                    "socks_host": tor_socks_host,
                    "socks_port": tor_socks_port,
                    "control_enabled": tor_ctrl_enabled or tor_onion_seed,
                    "control_port": tor_ctrl_port,
                    "enable_onion_seeding": tor_onion_seed,
                    "stream_isolation": tor_isolation,
                },
            }
            await self._exec(
                "tor.configure",
                enabled=tor_enabled,
                privacy_mode=tor_mode,
                socks_host=tor_socks_host,
                socks_port=tor_socks_port,
                control_enabled=tor_ctrl_enabled or tor_onion_seed,
                control_port=tor_ctrl_port,
                enable_onion_seeding=tor_onion_seed,
                stream_isolation=tor_isolation,
            )
            if relay_token:
                nested_update["messenger"]["secure_relay_auth_token"] = relay_token
            if custom_magic:
                nested_update["xet_sync"]["custom_magic"] = custom_magic

            await self._exec("config.update", config_dict=nested_update)

            pid = (
                magic_res.get("profile_id", "hf")
                if isinstance(magic_res, dict)
                else "hf"
            )
            self._render_feedback(
                _(
                    "Saved & applied settings! Relay={r} (Relay-Only={ro}, URLs={n}) | "
                    "XET Magic={m} [profile={p}] | Cipher={c}"
                ).format(
                    r="ON" if enable_relay else "OFF",
                    ro="ON" if relay_only else "OFF",
                    n=len(relay_urls),
                    m=magic_mode,
                    p=pid,
                    c=cipher_suite,
                )
            )
            await self._load_current_settings()
        except Exception as exc:
            self._render_feedback(
                _("Failed saving settings: {e}").format(e=exc), error=True
            )

    async def on_button_pressed(self, event: Any) -> None:  # pragma: no cover
        """Handle Save, Sync Relays, Reset HF Magic, and Refresh buttons."""
        bid = getattr(event.button, "id", "")
        if bid == "btn-p2p-save-settings":
            await self.save_and_apply_all()
        elif bid == "btn-p2p-sync-relays":
            ok, err, data = await self._exec("msg.sync_offline")
            if ok and isinstance(data, dict):
                self._render_feedback(
                    _(
                        "Synced Secure Relays & Offline Inbox: pulled={p}, decrypted={i}"
                    ).format(
                        p=data.get("pulled_raw", 0),
                        i=data.get("ingested", 0),
                    )
                )
                await self._load_current_settings()
            else:
                self._render_feedback(
                    _("Relay sync error: {e}").format(e=err), error=True
                )
        elif bid == "btn-p2p-reset-hf-magic":
            ok, err, _reset_res = await self._exec("xet.set_magic", mode="hf_default")
            await self._exec(
                "config.update",
                config_dict={"xet_sync": {"magic_mode": "hf_default", "custom_magic": None}},
            )
            if ok:
                self._render_feedback(
                    _(
                        "Reset XET Magic to Hugging Face default (HFRepoMetaData v2 compatible)."
                    )
                )
                await self._load_current_settings()
            else:
                self._render_feedback(err, error=True)
        elif bid == "btn-p2p-tor-newnym":
            ok, err, data = await self._exec("tor.newnym", force=True)
            if ok and isinstance(data, dict):
                self._render_feedback(
                    _("Rotated Tor circuits (isolation generation #{g}).").format(
                        g=data.get("isolation_generation", 0)
                    )
                )
            else:
                self._render_feedback(
                    _("Tor circuit rotation error: {e}").format(e=err), error=True
                )
        elif bid == "btn-p2p-refresh-settings":
            await self._load_current_settings()
            self._render_feedback(_("Refreshed live settings and relay status."))
