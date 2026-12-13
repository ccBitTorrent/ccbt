"""Textual-based terminal dashboard for ccBitTorrent.

Provides a live view of global session stats and per-torrent status.

"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Optional

if (
    TYPE_CHECKING
):  # pragma: no cover - TYPE_CHECKING block, only evaluated by type checkers
    from textual import (
        events,  # pragma: no cover - TYPE_CHECKING import
    )
    from textual.app import App  # pragma: no cover - TYPE_CHECKING import
    from textual.widgets import Static  # pragma: no cover - TYPE_CHECKING import
else:
    # Runtime imports - textual may not be available
    try:
        from textual.app import App
        from textual.widgets import Static
    except ImportError:  # pragma: no cover - Import error fallback when textual unavailable, difficult to test without breaking imports
        # Fallback classes for when textual is not available
        class App:  # type: ignore[misc]  # pragma: no cover - Fallback class definition
            """Fallback App class when textual is not available."""

        class Static:  # type: ignore[misc]  # pragma: no cover - Fallback class definition
            """Fallback Static class when textual is not available."""


from rich.panel import Panel
from rich.table import Table

from ccbt.config.config import get_config
from ccbt.i18n import _
from ccbt.i18n.manager import TranslationManager
from ccbt.interface.bindings import footer_bindings, primary_footer_bindings
from ccbt.interface.commands.executor import CommandExecutor
from ccbt.interface.content_load import schedule_widget_worker
from ccbt.interface.reactive_bridge import (
    ReactiveBindRequest,
    bind_widget_from_app,
    fan_out_app_reactives,
    request_lazy_bind,
    wire_all_bindings,
)
from ccbt.interface.screens.config.global_config import (
    GlobalConfigMainScreen,
)
from ccbt.interface.screens.config.proxy import ProxyConfigScreen
from ccbt.interface.screens.config.ssl import SSLConfigScreen
from ccbt.interface.screens.config.torrent_config import (
    PerTorrentConfigMainScreen,
)
from ccbt.interface.screens.config.utp import UTPConfigScreen
from ccbt.interface.screens.dialogs import AddTorrentScreen, QuickAddTorrentScreen
from ccbt.interface.screens.monitoring.alerts import AlertsDashboardScreen
from ccbt.interface.screens.monitoring.disk_io import DiskIOMetricsScreen
from ccbt.interface.screens.monitoring.domains import (
    CasHubManagementScreen,
    CheckpointsManagementScreen,
    PeerDiagnosticsScreen,
    QueueManagementScreen,
    SecurityManagementScreen,
    SessionManagementScreen,
    TorrentAdvancedScreen,
)
from ccbt.interface.screens.monitoring.historical import HistoricalTrendsScreen
from ccbt.interface.screens.monitoring.ipfs import IPFSManagementScreen
from ccbt.interface.screens.monitoring.metrics_explorer import MetricsExplorerScreen
from ccbt.interface.screens.monitoring.nat import NATManagementScreen
from ccbt.interface.screens.monitoring.network import NetworkQualityScreen
from ccbt.interface.screens.monitoring.performance import PerformanceMetricsScreen
from ccbt.interface.screens.monitoring.performance_analysis import (
    PerformanceAnalysisScreen,
)
from ccbt.interface.screens.monitoring.queue import QueueMetricsScreen
from ccbt.interface.screens.monitoring.scrape import ScrapeResultsScreen
from ccbt.interface.screens.monitoring.system_resources import SystemResourcesScreen
from ccbt.interface.screens.monitoring.tracker import TrackerMetricsScreen
from ccbt.interface.screens.monitoring.xet import XetManagementScreen
from ccbt.interface.screens.monitoring.xet_folder_sync import XetFolderSyncScreen
from ccbt.interface.screens.monitoring.xet_share import XetShareScreen
from ccbt.interface.screens.monitoring.messenger import MessengerScreen
from ccbt.interface.screens.utility import (
    HelpScreen,
    NavigationMenuScreen,
)
from ccbt.interface.textual_guard import ensure_textual_version, textual_version
from ccbt.interface.widgets import (
    GraphsSectionContainer,
    MainTabsContainer,
    Overview,
    ReusableDataTable,
    SpeedSparklines,
)
from ccbt.monitoring import get_alert_manager, get_metrics_collector
from ccbt.utils import style_policy

logger = logging.getLogger(__name__)

# Import rainbow theme
try:
    from ccbt.interface.themes.rainbow import create_rainbow_theme
except ImportError:
    # Fallback if themes module not available
    def create_rainbow_theme() -> Any:  # type: ignore[misc]
        """Fallback rainbow theme creator."""
        return None


try:
    from textual import work
    from textual.app import App, ComposeResult
    from textual.containers import (
        Container,
        Horizontal,
        Vertical,
    )
    from textual.logging import TextualHandler
    from textual.reactive import reactive
    from textual.screen import ModalScreen, Screen
    from textual.timer import Timer
    from textual.widgets import (
        Button,
        DataTable,
        Footer,
        Header,
        Input,
        RichLog,
        Sparkline,
        Static,
    )

    _TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - fallback when Textual isn't installed
    _TEXTUAL_AVAILABLE = False

    def work(*_args, **_kwargs):  # type: ignore[no-redef]
        """No-op stand-in for textual.work when textual is unavailable."""

        def _decorator(fn):
            return fn

        if _args and callable(_args[0]):
            return _decorator(_args[0])
        return _decorator

    class Timer:  # type: ignore[no-redef]
        """Stub Timer for textual compatibility."""

        def stop(self) -> None:
            """No-op stop for textual compatibility when textual is unavailable."""

    class reactive:  # type: ignore[no-redef]
        """Stub reactive descriptor for textual compatibility."""

        def __init__(self, default: Any = None, *args: Any, **kwargs: Any) -> None:
            self.default = default

        def __class_getitem__(cls, item: Any) -> type:
            """Allow ``reactive[dict]`` annotations when textual is unavailable."""
            return cls

        def __set_name__(self, owner: Any, name: str) -> None:
            self._name = name

        def __get__(self, instance: Any, owner: Any) -> Any:
            if instance is None:
                return self
            return instance.__dict__.get(self._name, self.default)

        def __set__(self, instance: Any, value: Any) -> None:
            instance.__dict__[self._name] = value

    class _Stub:
        def __init__(self, *_args, **kwargs):
            self.id = kwargs.get("id", "")
            self.display = True

        def update(self, *args, **kwargs):
            pass

        def write(self, *args, **kwargs):
            pass

        def add_row(self, *args, **kwargs):
            pass

        def add_columns(self, *args, **kwargs):
            pass

        def clear(self, *args, **kwargs):
            pass

        def focus(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    class App:  # type: ignore[no-redef]
        """Application class for terminal dashboard."""

        def __init__(self, *args, **kwargs):
            """Initialize app (stub method)."""

        def run(self, *args, **kwargs):
            """Run the app (stub method)."""

        def set_interval(self, *args, **kwargs):
            """Set interval (stub method)."""

        def query_one(self, *_args, **_kwargs):
            """Query one element (stub method)."""
            return _Stub()

        def refresh(self, *args, **kwargs):
            """Refresh the app (stub method)."""

        def mount(self, *args, **kwargs):
            """Mount a widget (stub method)."""

    class ComposeResult:  # type: ignore[no-redef]
        """Result of compose operation."""

    class Container(_Stub):
        """Container widget for terminal dashboard."""

    class Horizontal(_Stub):
        """Horizontal layout widget."""

    class Header(_Stub):
        """Header widget stub for textual compatibility."""

        def __init__(self, *_args, **_kwargs):
            """Initialize header widget."""
            super().__init__()

    class Footer(_Stub):
        """Footer widget stub for textual compatibility."""

    class Static(_Stub):
        """Static widget stub for textual compatibility."""

    class DataTable(_Stub):
        """Data table widget stub for textual compatibility."""

        cursor_row_key = None

    class Sparkline(_Stub):
        """Sparkline widget stub for textual compatibility."""

        data: ClassVar[list[float]] = []

    class Input(_Stub):
        """Input widget stub for textual compatibility."""

        class Submitted:  # minimal shim for type
            """Submitted event stub for textual compatibility."""

            def __init__(self):
                """Initialize submitted event."""
                self.input = _Stub()
                self.value = ""

    class RichLog(_Stub):
        """Rich log widget stub for textual compatibility."""

    class Button(_Stub):
        """Button widget stub for textual compatibility."""

    class Screen(_Stub):
        """Screen class stub for textual compatibility."""

    class ModalScreen(_Stub):
        """ModalScreen class stub for textual compatibility."""

    class Vertical(_Stub):
        """Vertical layout widget stub."""

    class Events:  # type: ignore[no-redef]
        """Events stub for textual compatibility."""

        class Key:  # minimal shim
            """Key event stub for textual compatibility."""

            def __init__(self, key: str = ""):
                """Initialize key event."""
                self.key = key


# ============================================================================
# Custom Footer Widget
# ============================================================================


class CustomFooter(Container):  # type: ignore[misc]
    """Custom footer that displays all bindings in organized rows."""

    DEFAULT_CSS = """
    CustomFooter {
        height: auto;
        min-height: 3;
        max-height: 6;
        border-top: solid $primary;
        background: $surface-darken-1;
        padding: 0 1;
        layout: vertical;
        overflow-x: auto;
        overflow-y: hidden;
    }
    CustomFooter #footer-content {
        width: 1fr;
        height: auto;
        min-height: 3;
        layout: vertical;
        overflow-x: auto;
        overflow-y: hidden;
    }
    CustomFooter .footer-row {
        height: 1;
        layout: horizontal;
        margin: 0;
        padding: 0;
    }
    CustomFooter .footer-item {
        margin: 0 1;
        width: auto;
        height: 1;
    }
    """

    def __init__(
        self, bindings: list[tuple[str, str, str]], *args: Any, **kwargs: Any
    ) -> None:
        """Initialize custom footer with all bindings.

        Args:
            bindings: List of (key, action, description) tuples to display
        """
        super().__init__(*args, **kwargs)
        self._bindings = bindings

    def compose(self) -> Any:  # pragma: no cover
        """Compose the custom footer with multi-row layout."""
        from textual.containers import Horizontal

        if not self._bindings:
            yield Static(_("No commands available"), id="footer-content")
            return

        # Group bindings into rows (max 12 commands per row for readability)
        commands_per_row = 12
        rows = []
        current_row = []

        for key, action, description in self._bindings:
            current_row.append((key, action, description))
            if len(current_row) >= commands_per_row:
                rows.append(current_row)
                current_row = []

        # Add remaining row
        if current_row:
            rows.append(current_row)

        yield Static(
            f"Textual {'.'.join(map(str, textual_version()))}",
            id="footer-textual-version",
        )
        # Create rows with horizontal layout
        with Container(id="footer-content"):
            for row in rows:
                with Horizontal(classes="footer-row"):
                    for key, action, description in row:
                        yield Static(
                            f"{style_policy.markup(key, style_policy.KEY_STYLE)} {description}",
                            classes="footer-item",
                            markup=True,
                        )


class TorrentsTable(ReusableDataTable):  # type: ignore[misc]
    """Legacy torrent table retained for dashboard compatibility."""

    def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Mount the torrents table widget."""
        self.zebra_stripes = True
        self.add_columns(
            _("Info Hash"), _("Name"), _("Status"), _("Progress"), _("Down/Up (B/s)")
        )

    def update_from_status(
        self, status: dict[str, dict[str, Any]]
    ) -> None:  # pragma: no cover
        """Update torrents table with current status."""
        self.clear()
        for ih, st in status.items():
            progress = f"{float(st.get('progress', 0.0)) * 100:.1f}%"
            rates = f"{float(st.get('download_rate', 0.0)):.0f} / {float(st.get('upload_rate', 0.0)):.0f}"
            self.add_row(
                ih,
                str(st.get("name", "-")),
                str(st.get("status", "-")),
                progress,
                rates,
                key=ih,
            )

    def get_selected_info_hash(self) -> Optional[str]:  # pragma: no cover
        """Get selected torrent hash."""
        return self.get_selected_key()


class PeersTable(ReusableDataTable):  # type: ignore[misc]
    """Legacy peers table retained for dashboard compatibility."""

    def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Mount the peers table widget."""
        self.zebra_stripes = True
        self.add_columns(
            _("IP"),
            _("Port"),
            _("Down (B/s)"),
            _("Up (B/s)"),
            _("Latency"),
            _("Quality"),
            _("Health"),
            _("Choked"),
            _("Client"),
        )

    def _calculate_connection_quality(self, peer_data: dict[str, Any]) -> float:
        """Calculate connection quality score."""
        down = float(peer_data.get("download_rate", 0.0))
        up = float(peer_data.get("upload_rate", 0.0))
        choked = peer_data.get("choked", True)

        quality = 0.0
        if not choked:
            quality += 50.0

        total_speed = down + up
        if total_speed > 0:
            speed_score = min(50.0, (total_speed / (1024 * 1024)) * 50.0)
            quality += speed_score

        return min(100.0, max(0.0, quality))

    def _format_quality_indicator(self, quality: float) -> str:
        """Format quality as a visual indicator."""
        color = style_policy.quality_style_for_percentage(quality)
        return style_policy.markup(f"{quality:.0f}%", color)

    def _get_health_status(self, quality: float) -> str:
        """Map quality score to health status."""
        if quality >= 80:
            return style_policy.markup("Excellent", style_policy.SUCCESS_STYLE)
        if quality >= 60:
            return style_policy.markup("Good", style_policy.WARNING_STYLE)
        if quality >= 40:
            return style_policy.markup("Fair", style_policy.FAIR_STYLE)
        return style_policy.markup("Poor", style_policy.ERROR_STYLE)

    def update_from_peers(
        self, peers: list[dict[str, Any]]
    ) -> None:  # pragma: no cover
        """Update peers table with current peer data."""
        self.clear()
        for p in peers or []:
            quality = self._calculate_connection_quality(p)
            quality_str = self._format_quality_indicator(quality)
            health_status = self._get_health_status(quality)

            latency = p.get("request_latency", 0.0)
            if latency and latency > 0:
                latency_str = f"{latency * 1000:.1f} ms"
            else:
                latency_str = "N/A"

            self.add_row(
                str(p.get("ip", "-")),
                str(p.get("port", "-")),
                f"{float(p.get('download_rate', 0.0)):.0f}",
                f"{float(p.get('upload_rate', 0.0)):.0f}",
                latency_str,
                quality_str,
                health_status,
                str(p.get("choked", False)),
                str(p.get("client", "?")),
            )


# ============================================================================
# Terminal Dashboard Application
# ============================================================================


class TerminalDashboard(App):  # type: ignore[misc]
    """Textual dashboard application."""

    CSS_PATH = "dashboard.tcss"

    CSS = """
    Screen { 
        layout: vertical; 
    }
    
    /* Split layout: 45% graphs, 40% bottom section, 15% for menus/footers */
    /* Use fractional units to ensure footers always have space */
    /* Total: 20fr - main-content gets 17fr, footers get 3fr */
    #main-content {
        layout: vertical;
        height: 17fr;  /* 17 out of 20 fractional units - leaves 3fr for footers */
        min-height: 20;
        display: block;
    }
    
    /* Graphs section: 45% of main-content (9fr out of 20fr total) */
    #graphs-section {
        height: 5fr;
        min-height: 8;
        display: block;
    }
    
    /* Main tabs section: 40% of main-content (8fr out of 20fr total) */
    #main-tabs-section {
        height: 8fr;
        min-height: 10;
        display: block;
    }
    
    /* Status bar - ensure it's visible and not truncated */
    #statusbar {
        height: 1;
        min-height: 1;
        overflow-x: auto;
        overflow-y: hidden;
        padding: 0 1;
        border-top: solid $primary;
        text-wrap: nowrap;
    }
    
    /* Overview footer - ensure it's visible and not truncated */
    #overview-footer {
        height: 2;
        min-height: 2;
        border-top: solid $primary;
        overflow-x: auto;
        overflow-y: hidden;
        padding: 0 1;
        text-wrap: nowrap;
    }
    
    /* Custom footer - ensure it's visible and can accommodate multiple lines if needed */
    CustomFooter {
        height: auto;
        min-height: 2;
        max-height: 3;
        border-top: solid $primary;
        background: $surface-darken-1;
        padding: 0 1;
        overflow-x: auto;
        overflow-y: hidden;
    }
    
    CustomFooter #footer-content {
        width: 1fr;
        height: auto;
        min-height: 2;
        overflow-x: auto;
        overflow-y: hidden;
        text-wrap: wrap;
    }
    
    /* Rainbow theme border classes - sequential rainbow colors */
    /* Note: Textual uses 'border: <style> <color>' syntax, not 'border-color' */
    .rainbow-1 {
        border: solid $primary;
    }
    .rainbow-2 {
        border: solid $secondary;
    }
    .rainbow-3 {
        border: solid $accent;
    }
    .rainbow-4 {
        border: solid $success;
    }
    .rainbow-5 {
        border: solid $warning;
    }
    .rainbow-6 {
        border: solid $error;
    }
    .rainbow-7 {
        border: solid $accent;
    }
    
    /* Note: Rainbow theme borders are applied programmatically via _apply_rainbow_borders() method
       using the .rainbow-1 through .rainbow-7 classes defined above. Attribute selectors
       like TerminalDashboard[theme="rainbow"] are not supported in Textual CSS. */
    """

    # --- App-level reactive() attributes (F2.0 bridge) ---
    # Single source of truth for live data. _poll_once_impl assigns these; App
    # watch_* handlers re-issue the imperative widget pushes (preserving F1
    # behavior). Subsequent F2.x sub-phases convert each widget to data_bind()
    # + its own watch_*, removing the App fan-out. layout=False so setting these
    # does not trigger a full layout pass (refreshes driven via watch_*).
    global_stats: reactive = reactive({}, layout=False, always_update=True)  # type: ignore[assignment]
    torrents_data: reactive = reactive([], layout=False, always_update=True)  # type: ignore[assignment]
    selected_torrent_info_hash: reactive = reactive(None)  # type: ignore[assignment]
    selected_torrent_status: reactive = reactive(None, layout=False, always_update=True)  # type: ignore[assignment]
    selected_torrent_peers: reactive = reactive([], layout=False, always_update=True)  # type: ignore[assignment]
    selected_torrent_files: reactive = reactive([], layout=False, always_update=True)  # type: ignore[assignment]
    selected_torrent_trackers: reactive = reactive([], layout=False, always_update=True)  # type: ignore[assignment]
    selected_torrent_piece_health: reactive = reactive(
        {}, layout=False, always_update=True
    )  # type: ignore[assignment]
    aggressive_discovery_status: reactive = reactive(None, layout=False)  # type: ignore[assignment]
    global_kpis: reactive = reactive({}, layout=False, always_update=True)  # type: ignore[assignment]
    dht_health_summary: reactive = reactive({}, layout=False, always_update=True)  # type: ignore[assignment]
    peer_quality_distribution: reactive = reactive({}, layout=False, always_update=True)  # type: ignore[assignment]
    swarm_health_samples: reactive = reactive([], layout=False, always_update=True)  # type: ignore[assignment]
    disk_io_metrics: reactive = reactive({}, layout=False, always_update=True)  # type: ignore[assignment]
    system_metrics: reactive = reactive({}, layout=False, always_update=True)  # type: ignore[assignment]
    rate_samples: reactive = reactive([], layout=False, always_update=True)  # type: ignore[assignment]
    media_candidates: reactive = reactive([], layout=False, always_update=True)  # type: ignore[assignment]
    media_stream_status: reactive = reactive(None, layout=False, always_update=True)  # type: ignore[assignment]
    network_quality: reactive = reactive({}, layout=False, always_update=True)  # type: ignore[assignment]
    peer_metrics: reactive = reactive({}, layout=False, always_update=True)  # type: ignore[assignment]

    def __init__(
        self,
        session: Any,
        refresh_interval: float = 1.0,
        splash_manager: Optional[Any] = None,
    ):  # pragma: no cover
        """Initialize terminal dashboard.

        Args:
            session: DaemonInterfaceAdapter instance (daemon session required)
            refresh_interval: UI refresh interval in seconds
            splash_manager: Splash manager to end when dashboard is fully rendered

        Raises:
            ValueError: If session is not a DaemonInterfaceAdapter
        """
        super().__init__()
        # Fail fast on unsupported Textual instead of a compose traceback.
        self._textual_version = ensure_textual_version()
        self._startup_t0 = time.monotonic()

        # CRITICAL: Dashboard ONLY works with daemon - no local sessions allowed
        from ccbt.interface.daemon_session_adapter import DaemonInterfaceAdapter

        if not isinstance(session, DaemonInterfaceAdapter):
            raise ValueError(
                "TerminalDashboard requires a DaemonInterfaceAdapter. "
                "Local sessions are not supported. Please ensure the daemon is running."
            )

        self.session = session
        self._splash_manager = splash_manager
        self._splash_ended = False
        self._adapter_ready = False

        # Initialize translations
        try:
            config = get_config()
            TranslationManager(config)
        except Exception:
            # Fallback if config not available
            TranslationManager(None)

        # Dashboard always uses daemon - WebSocket provides real-time updates, polling is backup
        # Note: Use refresh_interval directly (no multiplier) for tighter integration
        self.refresh_interval = max(0.5, float(refresh_interval))

        self.alert_manager = get_alert_manager()
        self.metrics_collector = get_metrics_collector()
        self._poll_timer: Optional[Timer] = None
        self._aux_timer: Optional[Timer] = None
        self._filter_input: Optional[Input] = None
        self._filter_text: str = ""
        self._received_input_event: bool = False
        self._last_reactive_event: Optional[float] = None
        self._last_poll_started_at: Optional[float] = None
        self._last_poll_completed_at: Optional[float] = None
        self._adaptive_poll_min: float = 1.0
        self._adaptive_poll_max: float = 10.0
        self._adaptive_poll_stale_threshold: float = 8.0
        self._last_status: dict[str, dict[str, Any]] = {}
        self._ipc_reachable: bool = False
        self._poll_lock = asyncio.Lock()
        self._compact = False
        # Command executor for CLI command integration
        self._command_executor = CommandExecutor(session)
        # Data provider for unified data access (IPC client for daemon, direct for local)
        from ccbt.interface.data_provider import create_data_provider

        executor_for_provider = (
            self._command_executor._executor
            if hasattr(self._command_executor, "_executor")
            else None
        )
        self._data_provider = create_data_provider(session, executor_for_provider)
        # CRITICAL DEBUG: Log data provider initialization
        logger.debug(
            "TerminalDashboard: Data provider initialized: %s",
            type(self._data_provider).__name__,
        )
        if hasattr(self._data_provider, "_client"):
            logger.debug(
                "TerminalDashboard: Data provider has IPC client: %s",
                type(self._data_provider._client).__name__,
            )
        else:
            logger.warning("TerminalDashboard: Data provider does not have IPC client!")
        # Reactive update manager for WebSocket events
        self._reactive_manager: Optional[Any] = None
        # Widget references will be set in on_mount after compose
        self.overview: Optional[Overview] = None
        self.overview_footer: Optional[Overview] = None
        self.speeds: Optional[SpeedSparklines] = None
        self.torrents: Optional[TorrentsTable] = None
        self.peers: Optional[PeersTable] = None
        self.details: Optional[Static] = None
        self.statusbar: Optional[Static] = None
        self.alerts: Optional[Static] = None
        self.logs: Optional[RichLog] = None
        # New tabbed interface widgets
        self.graphs_section: Optional[GraphsSectionContainer] = None

    async def _ensure_adapter_ready(self) -> None:
        """Ensure daemon adapter is started before dashboard wiring.

        Loop-aware: the adapter may report ``_websocket_connected=True`` from a
        prior start() that ran on a throwaway asyncio.run() loop (now closed).
        In that case the WebSocket tasks are dead and the UI would silently fail
        to receive events. We restart the adapter on Textual's loop whenever the
        adapter is not bound to the *current* running loop.
        """
        if self._adapter_ready:
            # Even if previously marked ready, verify the adapter's tasks are
            # still alive on this loop. on_unmount resets _adapter_ready, so this
            # branch is only hit on a re-mount within the same process (rare).
            if (
                hasattr(self.session, "_is_started_on_current_loop")
                and not self.session._is_started_on_current_loop()
            ):
                self._adapter_ready = False
            else:
                return
        if not getattr(self.session, "_is_started_on_current_loop", None):
            # Non-adapter session (e.g. AsyncSessionManager in tests) - fall back
            # to the simple _websocket_connected flag check.
            if not getattr(self.session, "_websocket_connected", False):
                await self.session.start()
        elif not self.session._is_started_on_current_loop():
            try:
                await asyncio.wait_for(self.session.start(), timeout=15.0)
            except asyncio.TimeoutError:
                logger.warning(
                    "Daemon adapter start timed out after 15s; continuing with HTTP polling"
                )
            except Exception as exc:
                import aiohttp

                if isinstance(exc, aiohttp.ClientConnectorError):
                    logger.warning(
                        "Daemon IPC unreachable during adapter start; retrying via poll"
                    )
                else:
                    logger.debug("Daemon adapter start failed: %s", exc, exc_info=True)
        self._adapter_ready = True

    def _format_bindings_display(self) -> Any:  # pragma: no cover
        """Format all key bindings grouped by category for display."""
        # Group bindings by category
        categories = {
            _("Torrent Control"): [
                ("p", _("Pause torrent")),
                ("r", _("Resume torrent")),
            ],
            _("Add Torrents"): [
                ("i", _("Quick add torrent")),
                ("o", _("Advanced add torrent")),
                ("b", _("Browse and add torrent")),
            ],
            _("Configuration"): [
                ("g", _("Global config")),
                ("t", _("Torrent config")),
            ],
            _("Monitoring"): [
                ("s", _("System resources")),
                ("m", _("Performance metrics")),
                ("n", _("Network quality")),
                ("h", _("Historical trends")),
                ("a", _("Alerts dashboard")),
                ("e", _("Metrics explorer")),
            ],
            _("Protocols (Ctrl+)"): [
                ("Ctrl+X", _("Xet management")),
                ("Ctrl+F", _("XET folder sync")),
                ("Ctrl+Shift+S", _("XET share / tonic")),
                ("Ctrl+Y", _("IPFS management")),
                ("Ctrl+S", _("SSL config")),
                ("Ctrl+P", _("Proxy config")),
                ("Ctrl+R", _("Scrape results")),
                ("Ctrl+N", _("NAT management")),
                ("Ctrl+U", _("uTP config")),
            ],
            _("Navigation"): [
                ("F2", _("Navigation menu")),
                ("?", _("Help screen")),
            ],
            _("General"): [
                ("q", _("Quit")),
                ("x", _("Security scan")),
            ],
        }

        # Create a table with two columns for better layout
        table = Table(show_header=False, box=None, expand=True, padding=(0, 1))
        table.add_column(_("Key"), style="cyan bold", ratio=1)
        table.add_column(_("Action"), style="white", ratio=2)

        # Add bindings grouped by category
        for category, bindings in categories.items():
            table.add_row(
                style_policy.markup(category, style_policy.SECTION_HEADER_STYLE),
                "",
                end_section=True,
            )
            for key, action in bindings:
                table.add_row(f"  {key}", action)

        return table

    def compose(self) -> ComposeResult:  # pragma: no cover
        """Compose the dashboard layout."""
        # Textual UI composition method - requires full Textual app context to test
        # Testing would require mocking entire Textual framework or integration tests
        yield Header(show_clock=True)

        # Main content area with split layout
        with Container(id="main-content"):
            # Top half: Always-visible graphs section
            yield GraphsSectionContainer(self._data_provider, id="graphs-section")

            # Bottom half: Main tabs
            # Pass the App's single DataProvider + CommandExecutor so the tabs
            # container shares one source of truth (R3 fix: previously it created
            # its own provider with an independent TTL cache that the reactive
            # manager never invalidated, leaving tab panels stale).
            yield MainTabsContainer(
                self.session,
                data_provider=self._data_provider,
                command_executor=self._command_executor,
                id="main-tabs-section",
            )

        # Legacy layout removed (F2.8): graphs + MainTabsContainer are the sole layout.

        yield Static(id="statusbar")

        # Activity bar (overview) above commands — compose-time bind (Textual 8)
        yield Overview(id="overview-footer").data_bind(
            global_stats=TerminalDashboard.global_stats,
        )

        # Compact contextual footer (all 33 shortcuts remain active via BINDINGS
        # and discoverable via F2 Menu / ? Help without crowding 80x24 terminals)
        yield CustomFooter(primary_footer_bindings())

    # All footer bindings - generated from ccbt.interface.bindings (single registry)
    ALL_FOOTER_BINDINGS: ClassVar[list[tuple[str, str, str]]] = footer_bindings()

    # All bindings combined (for action routing)
    BINDINGS: ClassVar[list[tuple[str, str, str]]] = ALL_FOOTER_BINDINGS

    # Legacy bindings (kept for backward compatibility)
    FOOTER_BINDINGS: ClassVar[list[tuple[str, str, str]]] = [
        ("p", "pause_torrent", _("Pause")),
        ("r", "resume_torrent", _("Resume")),
        ("q", "quit", _("Quit")),
        ("i", "quick_add_torrent", _("Quick Add")),
        ("o", "advanced_add_torrent", _("Advanced Add")),
        ("b", "browse_add_torrent", _("Browse")),
        ("g", "global_config", _("Global Config")),
    ]

    COMMAND_BARS_BINDINGS: ClassVar[list[tuple[str, str, str]]] = [
        ("t", "torrent_config", _("Torrent Config")),
        ("s", "system_resources", _("System Resources")),
        ("m", "performance_metrics", _("Performance")),
        ("n", "network_quality", _("Network")),
        ("h", "historical_trends", _("History")),
        ("a", "alerts_dashboard", _("Alerts")),
        ("e", "metrics_explorer", _("Explore")),
        ("x", "security_scan", _("Security Scan")),
        ("l", "language_selection", _("Language")),
        ("?", "help", _("Help")),
        ("ctrl+x", "xet_management", _("Xet")),
        ("ctrl+f", "xet_folder_sync", _("XET Folders")),
        ("ctrl+y", "ipfs_management", _("IPFS")),
        ("ctrl+g", "messenger", _("Messenger")),
        ("ctrl+s", "ssl_config", _("SSL Config")),
        ("ctrl+p", "proxy_config", _("Proxy Config")),
        ("ctrl+r", "scrape_results", _("Scrape Results")),
        ("ctrl+n", "nat_management", _("NAT Management")),
        ("ctrl+u", "utp_config", _("uTP Config")),
        ("f2", "navigation_menu", _("Menu")),
    ]

    def _mark_reactive_activity(self) -> None:
        """Track the latest reactive event timestamp."""
        self._last_reactive_event = time.time()
        self._update_poll_interval()

    def _compute_poll_interval(self) -> float:
        """Compute adaptive poll interval based on WebSocket freshness."""
        if not self._reactive_manager:
            return self.refresh_interval
        if self._last_reactive_event is None:
            return max(self.refresh_interval, self._adaptive_poll_min)
        age = time.time() - self._last_reactive_event
        if age <= self._adaptive_poll_stale_threshold:
            return self.refresh_interval
        if age <= self._adaptive_poll_stale_threshold * 2:
            return min(
                max(self.refresh_interval * 2, self._adaptive_poll_min),
                self._adaptive_poll_max,
            )
        return self._adaptive_poll_max

    def _update_poll_interval(self) -> None:
        """Update polling cadence without replacing a deliberately long manual interval."""
        if not self._reactive_manager:
            return
        new_interval = self._compute_poll_interval()
        if abs(new_interval - self.refresh_interval) > 0.05 and new_interval != 0.0:
            self.refresh_interval = new_interval
            with contextlib.suppress(Exception):
                if self._poll_timer is not None:
                    self._poll_timer.stop()
                self._poll_timer = self.set_interval(
                    self.refresh_interval, self._schedule_poll
                )

    def _invalidate_ui_cache(self, event_type: EventType, data: dict[str, Any]) -> None:
        """Invalidate provider cache from dashboard event."""
        self._mark_reactive_activity()
        self._schedule_poll()
        if not self._data_provider:
            return
        info_hash = data.get("info_hash")
        if hasattr(self._data_provider, "invalidate_on_event"):
            self._data_provider.invalidate_on_event(event_type, info_hash)
        elif hasattr(self._data_provider, "invalidate_cache"):
            # Fallback to coarse invalidation
            self._data_provider.invalidate_cache("torrent_list")
            self._data_provider.invalidate_cache("global_stats")
            self._data_provider.invalidate_cache("swarm_health")

    async def on_mount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Mount the dashboard and start session polling."""
        # Timing instrumentation: settles "slow startup vs slow navigation"
        # reports with data (debug level; grep for dashboard_timing).
        _t0 = getattr(self, "_startup_t0", time.monotonic())
        logger.debug(
            "dashboard_timing stage=on_mount_start elapsed=%.3fs textual=%s",
            time.monotonic() - _t0,
            ".".join(map(str, getattr(self, "_textual_version", ()))),
        )
        # Textual lifecycle method - requires full app mount context to test
        await self._ensure_adapter_ready()
        logger.debug(
            "dashboard_timing stage=adapter_ready elapsed=%.3fs",
            time.monotonic() - _t0,
        )

        # Register rainbow theme
        try:
            rainbow_theme = create_rainbow_theme()
            if rainbow_theme:
                self.register_theme(rainbow_theme)  # type: ignore[attr-defined]
                logger.debug("Rainbow theme registered")
        except Exception as e:
            logger.debug("Error registering rainbow theme: %s", e)

        # Widget references (split-pane layout only; F2.8).
        self.overview = None
        self.speeds = None
        self.torrents = None
        self.peers = None
        self.details = None
        try:
            self.overview_footer = self.query_one("#overview-footer", Overview)
        except Exception:
            self.overview_footer = None

        # Textual 8: bind widgets on the App message pump (child on_mount bind fails).
        with contextlib.suppress(Exception):
            self._wire_reactive_bindings()
            self._hydrate_reactive_widgets()

        # Prefer new top-pane logs widget
        self.logs = None
        try:
            self.logs = self.query_one("#top-logs", RichLog)
        except Exception:
            pass

        # New tabbed interface widgets
        try:
            self.graphs_section = self.query_one(
                "#graphs-section", GraphsSectionContainer
            )
        except Exception:
            logger.warning("Graphs section not found, continuing without it")
            self.graphs_section = None

        # Status bar and alerts (always present)
        self.statusbar = self.query_one("#statusbar", Static)
        self.alerts = None
        for selector in ("#top-alerts", "#alerts"):
            with contextlib.suppress(Exception):
                self.alerts = self.query_one(selector, Static)
                if self.alerts:
                    break

        # Set up custom logging handler to capture errors in RichLog widget
        self._setup_logging_handler()

        # Start the session and begin polling
        try:
            # CRITICAL: Dashboard only works with daemon - start is handled by DaemonInterfaceAdapter
            # WebSocket subscription is already handled in adapter.start()
            # Register callbacks for real-time updates
            # Set up event callbacks for WebSocket updates
            from ccbt.daemon.ipc_protocol import EventType

            def on_torrent_status_changed(data: dict[str, Any]) -> None:
                """Handle torrent status change event."""
                self._invalidate_ui_cache(EventType.TORRENT_STATUS_CHANGED, data)
                self._schedule_poll()
                # Note: Also explicitly refresh active torrent screens
                try:
                    from ccbt.interface.screens.torrents_tab import (
                        FilteredTorrentsScreen,
                        GlobalTorrentsScreen,
                    )

                    # Find and refresh active screen
                    # Note: query_one() doesn't accept can_be_none parameter in Textual
                    try:
                        global_screen = self.query_one(GlobalTorrentsScreen)  # type: ignore[attr-defined]
                        if global_screen and hasattr(global_screen, "refresh_torrents"):
                            self.call_later(global_screen.refresh_torrents)  # type: ignore[attr-defined]
                    except Exception:
                        pass
                    # Try filtered screens
                    try:
                        filtered_screens = list(self.query(FilteredTorrentsScreen))  # type: ignore[attr-defined]
                        for screen in filtered_screens:
                            if screen.display and hasattr(screen, "refresh_torrents"):  # type: ignore[attr-defined]
                                self.call_later(screen.refresh_torrents)  # type: ignore[attr-defined]
                                break
                    except Exception:
                        pass
                except Exception:
                    pass

            def on_global_stats_updated(data: dict[str, Any]) -> None:
                """Handle global stats update event."""
                self._invalidate_ui_cache(EventType.GLOBAL_STATS_UPDATED, data)
                if not self._set_reactive("global_stats", data):
                    self.watch_global_stats(data)

            def on_piece_completed(data: dict[str, Any]) -> None:
                """Handle piece completion event."""
                self._invalidate_ui_cache(EventType.PIECE_COMPLETED, data)

            def on_progress_updated(data: dict[str, Any]) -> None:
                """Handle progress update event."""
                self._invalidate_ui_cache(EventType.PROGRESS_UPDATED, data)

            # Note: Register torrent added event callback
            def on_torrent_added(data: dict[str, Any]) -> None:
                """Handle torrent added event."""
                self._invalidate_ui_cache(EventType.TORRENT_ADDED, data)
                # Note: Refresh torrent list screens immediately
                try:
                    from ccbt.interface.screens.torrents_tab import (
                        FilteredTorrentsScreen,
                        GlobalTorrentsScreen,
                    )

                    # Find and refresh active screen
                    try:
                        global_screen = self.query_one(GlobalTorrentsScreen)  # type: ignore[attr-defined]
                        if global_screen and hasattr(global_screen, "refresh_torrents"):
                            # Use asyncio.create_task for async method
                            asyncio.create_task(global_screen.refresh_torrents())
                    except Exception:
                        pass
                    # Try filtered screens
                    try:
                        filtered_screens = list(self.query(FilteredTorrentsScreen))  # type: ignore[attr-defined]
                        for screen in filtered_screens:
                            if screen.display and hasattr(screen, "refresh_torrents"):  # type: ignore[attr-defined]
                                asyncio.create_task(screen.refresh_torrents())
                                break
                    except Exception:
                        pass
                    # Note: Also refresh torrent controls widget
                    try:
                        from ccbt.interface.widgets.torrent_controls import (
                            TorrentControlsWidget,
                        )

                        controls = self.query_one(
                            TorrentControlsWidget, can_focus=False
                        )  # type: ignore[attr-defined]
                        if controls and hasattr(controls, "_refresh_torrent_list"):
                            asyncio.create_task(controls._refresh_torrent_list())
                    except Exception:
                        pass
                    # Note: Also refresh torrent selector in Per-Torrent tab
                    try:
                        from ccbt.interface.widgets.torrent_selector import (
                            TorrentSelector,
                        )

                        selectors = list(self.query(TorrentSelector))  # type: ignore[attr-defined]
                        for selector in selectors:
                            if selector.is_attached and hasattr(
                                selector, "_refresh_torrent_list"
                            ):  # type: ignore[attr-defined]
                                asyncio.create_task(selector._refresh_torrent_list())
                                # Note: If this is a newly added torrent, auto-select it
                                info_hash = data.get("info_hash", "")
                                if info_hash:
                                    # Wait a moment for the selector to refresh, then set the value
                                    async def auto_select_new_torrent() -> None:
                                        await asyncio.sleep(
                                            0.5
                                        )  # Give selector time to refresh
                                        if selector.is_attached and hasattr(
                                            selector, "set_value"
                                        ):  # type: ignore[attr-defined]
                                            selector.set_value(info_hash)  # type: ignore[attr-defined]

                                    asyncio.create_task(auto_select_new_torrent())
                    except Exception:
                        pass
                except Exception:
                    pass
                # Trigger UI refresh
                self._schedule_poll()

            # B.2: The reactive update manager is the SINGLE event bus. We no
            # longer call session.register_event_callback() directly here (that
            # created a triple-registration race with
            # ReactiveUpdateManager.setup_websocket_subscriptions() and
            # subscribe_to_adapter()). The handler definitions below are kept
            # and subscribed to the reactive bus after the manager is created.
            def on_torrent_completed(data: dict[str, Any]) -> None:
                """Handle torrent completion event and show dialog."""
                self._invalidate_ui_cache(EventType.TORRENT_COMPLETED, data)
                info_hash_hex = data.get("info_hash", "")
                name = data.get("name", "")
                if info_hash_hex and name:
                    # Schedule async dialog display
                    asyncio.create_task(
                        self._show_completion_dialog(name, info_hash_hex)
                    )
                # Trigger UI refresh
                self._schedule_poll()

            # daemon_on_torrent_added bridges the adapter's typed (bytes, name)
            # TORRENT_ADDED callback to the dict-based on_torrent_added handler.
            # Registered as a list listener (add_adapter_listener) below instead
            # of overwriting the single-slot on_torrent_added (R4 fix).
            async def daemon_on_torrent_added(info_hash: bytes, name: str) -> None:
                """Handle torrent added from daemon adapter."""
                info_hash_hex = info_hash.hex()
                logger.debug(
                    "TerminalDashboard: daemon_on_torrent_added called - info_hash: %s, name: %s",
                    info_hash_hex,
                    name,
                )
                try:
                    on_torrent_added({"info_hash": info_hash_hex, "name": name})
                    logger.debug(
                        "TerminalDashboard: on_torrent_added callback completed for %s",
                        info_hash_hex,
                    )
                except Exception as e:
                    logger.error(
                        "TerminalDashboard: Error in on_torrent_added callback: %s",
                        e,
                        exc_info=True,
                    )

            logger.info("Daemon session adapter started with WebSocket subscription")

            # Set up reactive update manager for graphs section
            try:
                from ccbt.interface.reactive_updates import ReactiveUpdateManager

                if self._data_provider:
                    # Create reactive update manager
                    self._reactive_manager = ReactiveUpdateManager(self._data_provider)
                    await self._reactive_manager.start()
                    await self._reactive_manager.setup_websocket_subscriptions(
                        self.session
                    )

                    adapter = None
                    if hasattr(self._data_provider, "get_adapter"):
                        adapter = self._data_provider.get_adapter()
                    if adapter:
                        self._reactive_manager.subscribe_to_adapter(adapter)

                    # B.2: subscribe the App-level handlers to the reactive bus.
                    # The reactive manager is the single event bus; its
                    # setup_websocket_subscriptions() registers the only
                    # session.register_event_callback() listeners and emits the
                    # events below. Subscribing here preserves the prior direct
                    # behaviors (auto-select, completion dialog, cache
                    # invalidation, UI refresh) without the triple-registration
                    # race.
                    self._reactive_manager.subscribe(
                        "torrent_added", lambda event: on_torrent_added(event.data)
                    )
                    self._reactive_manager.subscribe(
                        "torrent_status_changed",
                        lambda event: on_torrent_status_changed(event.data),
                    )
                    self._reactive_manager.subscribe(
                        "torrent_completed",
                        lambda event: on_torrent_completed(event.data),
                    )
                    self._reactive_manager.subscribe(
                        "piece_completed", lambda event: on_piece_completed(event.data)
                    )
                    self._reactive_manager.subscribe(
                        "progress_updated",
                        lambda event: on_progress_updated(event.data),
                    )
                    self._reactive_manager.subscribe(
                        "global_stats_updated",
                        lambda event: on_global_stats_updated(event.data),
                    )

                    # B.3: register the typed (bytes, name) TORRENT_ADDED bridge
                    # as a list listener instead of overwriting the adapter's
                    # single-slot on_torrent_added (R4 fix).
                    if hasattr(self.session, "add_adapter_listener"):
                        self.session.add_adapter_listener(
                            "on_torrent_added", daemon_on_torrent_added
                        )

                    # Helper to refresh per-torrent tab when a specific info hash is impacted
                    async def _refresh_per_torrent_tab(
                        info_hash: Optional[str],
                    ) -> None:
                        if not info_hash:
                            return
                        try:
                            from ccbt.interface.screens.per_torrent_tab import (
                                PerTorrentTabContent,
                            )

                            per_torrent_tab = self.query_one(PerTorrentTabContent)  # type: ignore[attr-defined]
                        except Exception:
                            per_torrent_tab = None
                        if (
                            not per_torrent_tab
                            or not per_torrent_tab.is_attached
                            or not per_torrent_tab.display
                        ):  # type: ignore[attr-defined]
                            return
                        selected = per_torrent_tab.get_selected_info_hash()
                        if not selected or selected.lower() != info_hash.lower():
                            return
                        if hasattr(per_torrent_tab, "refresh_active_sub_tab"):
                            try:
                                if hasattr(self, "loop"):
                                    self.loop.create_task(
                                        per_torrent_tab.refresh_active_sub_tab()
                                    )  # type: ignore[attr-defined]
                                else:
                                    asyncio.create_task(
                                        per_torrent_tab.refresh_active_sub_tab()
                                    )
                            except Exception:
                                await per_torrent_tab.refresh_active_sub_tab()

                    # Subscribe UI widgets to reactive events
                    def on_stats_update(event: Any) -> None:
                        """Handle stats update event for graphs.

                        Funnels the event-driven stats payload into the App
                        ``global_stats`` reactive so ``watch_global_stats``
                        fans out to all four central widgets (F2.0.2 bridge).
                        """
                        stats = getattr(event, "data", {}) or {}
                        if not self._set_reactive("global_stats", stats):
                            self.watch_global_stats(stats)

                    async def on_torrent_delta(event: Any) -> None:
                        """Patch torrents table with incremental updates."""
                        if not hasattr(event, "data"):
                            return
                        info_hash = event.data.get("info_hash")
                        if not info_hash:
                            return
                        event_value = event.data.get("event", "")
                        removed = event_value in {
                            EventType.TORRENT_REMOVED,
                            EventType.TORRENT_REMOVED.value,
                            EventType.TORRENT_REMOVED.name,
                        }
                        if not hasattr(self, "_last_status"):
                            self._last_status = {}
                        if removed:
                            self._last_status.pop(info_hash, None)
                        else:
                            status = await self._data_provider.get_torrent_status(
                                info_hash
                            )
                            if status:
                                self._last_status[info_hash] = status
                        self._mark_reactive_activity()
                        self._schedule_poll()
                        self._apply_filter_and_update()

                    async def on_peer_metrics(event: Any) -> None:
                        """Refresh peer widget from peer metric events."""
                        if not hasattr(event, "data"):
                            return
                        info_hash = event.data.get("info_hash")
                        if not info_hash or not getattr(self, "peers", None):
                            return
                        self._mark_reactive_activity()
                        peers = await self._data_provider.get_torrent_peers(info_hash)
                        if not self._set_reactive("selected_torrent_peers", peers):
                            self.watch_selected_torrent_peers(peers)
                        self._schedule_poll()

                    async def on_tracker_event(event: Any) -> None:
                        """Refresh tracker views on tracker events."""
                        self._mark_reactive_activity()
                        data = getattr(event, "data", {}) or {}
                        await _refresh_per_torrent_tab(data.get("info_hash"))

                    async def on_metadata_event(event: Any) -> None:
                        """Refresh metadata-dependent views."""
                        self._mark_reactive_activity()
                        data = getattr(event, "data", {}) or {}
                        await _refresh_per_torrent_tab(data.get("info_hash"))

                    self._reactive_manager.subscribe(
                        "global_stats_updated", on_stats_update
                    )
                    self._reactive_manager.subscribe("torrent_delta", on_torrent_delta)
                    self._reactive_manager.subscribe("peer_metrics", on_peer_metrics)
                    self._reactive_manager.subscribe("tracker_event", on_tracker_event)
                    self._reactive_manager.subscribe(
                        "metadata_event", on_metadata_event
                    )
            except Exception as reactive_error:
                logger.debug("Error setting up reactive updates: %s", reactive_error)
                # Continue without reactive updates - polling will still work
                self._reactive_manager = None
        except Exception as e:
            import aiohttp

            if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
                logger.warning(
                    "Session adapter start timed out; dashboard will hydrate via polling"
                )
            elif isinstance(e, aiohttp.ClientConnectorError):
                logger.warning(
                    "Daemon IPC unreachable; dashboard will retry via polling"
                )
            else:
                logger.debug("Failed to start session adapter: %s", e, exc_info=True)
            if self.statusbar:
                self.statusbar.update(
                    Panel(
                        style_policy.markup(
                            "● Daemon connected (loading data…)",
                            style_policy.WARNING_STYLE,
                        ),
                        title="Status",
                        border_style=style_policy.WARNING_STYLE,
                    )
                )
            # Do not re-raise: allow poll loop to hydrate when daemon is busy.

        with contextlib.suppress(Exception):
            from ccbt.interface.daemon_session_adapter import DaemonInterfaceAdapter

            if not isinstance(self.session, DaemonInterfaceAdapter):
                await self.metrics_collector.start()
                if hasattr(self.metrics_collector, "set_session"):
                    self.metrics_collector.set_session(self.session)
            else:
                logger.debug(
                    "Skipping local metrics collector (daemon session provides metrics)"
                )
        # Auto-load alert rules from configured path or default if present
        try:
            from pathlib import Path

            default_path = getattr(
                getattr(self.session, "config", None),
                "observability",
                None,
            )
            rules_path = None
            if default_path and getattr(default_path, "alerts_rules_path", None):
                rules_path = Path(default_path.alerts_rules_path)
            else:
                rules_path = Path(".ccbt/alerts.json")
            default_rules = rules_path
            if default_rules.exists():
                self.alert_manager.load_rules_from_file(default_rules)  # type: ignore[attr-defined]
        except Exception:
            # Ignore alert manager initialization errors
            logger.debug("Alert manager initialization failed", exc_info=True)

        # Direct hydration first (poll @work can be cancelled before it finishes).
        await self._hydrate_from_daemon_once()

        # Start polling (reduced frequency when WebSocket updates are active)
        self._mark_reactive_activity()
        self._update_poll_interval()
        if self._poll_timer is not None:
            with contextlib.suppress(Exception):
                self._poll_timer.stop()
        self._poll_timer = self.set_interval(self.refresh_interval, self._schedule_poll)

        # Trigger initial poll immediately to load torrents and stats
        self.call_later(self._schedule_poll)  # type: ignore[attr-defined]

        # F2.6.1: aux-metrics worker on a 2s timer (KPIs, DHT, disk, network, etc.).
        if self._aux_timer is not None:
            with contextlib.suppress(Exception):
                self._aux_timer.stop()
        self._aux_timer = self.set_interval(2.0, self._schedule_aux_metrics)
        self.call_later(self._schedule_aux_metrics)  # type: ignore[attr-defined]

        # Update status bar with connection status
        self._update_connection_status()

        # End splash after initial daemon hydration succeeds (_poll_once calls _end_splash).
        # Fallback: end splash after 5s so we never block indefinitely if poll fails.
        if self._splash_manager and not self._splash_ended:
            try:
                self.set_timer(5.0, self._end_splash, name="splash_end_fallback")  # type: ignore[attr-defined]
            except Exception:
                pass

        # Apply rainbow borders if rainbow theme is active
        self.call_later(self._apply_rainbow_borders)  # type: ignore[attr-defined]

        # Tabs mount GlobalTorrentsScreen after this on_mount completes; push snapshots again.
        self.call_later(self._deferred_post_tab_hydrate)  # type: ignore[attr-defined]

    def _setup_logging_handler(self) -> None:  # pragma: no cover
        """Set up Textual logging handler to capture errors in RichLog widget.

        Uses RichHandler with correlation ID support for better formatting.
        """
        try:
            # Set up a custom handler to write to RichLog widget directly
            # This gives us more control over what appears in the logs widget
            class RichLogHandler(logging.Handler):
                """Custom handler that writes directly to RichLog widget with Rich formatting."""

                def __init__(self, rich_log_widget: RichLog, app_instance: Any):
                    super().__init__()
                    self.rich_log = rich_log_widget
                    self.app = app_instance
                    self.setLevel(logging.WARNING)  # Only capture warnings and errors

                def emit(self, record: logging.LogRecord) -> None:
                    """Emit log record to RichLog widget with Rich formatting."""
                    try:
                        # Use Rich formatting for better display
                        from ccbt.utils.rich_logging import CorrelationRichHandler

                        level_name = record.levelname
                        func_name = getattr(record, "funcName", "unknown")
                        original_msg = record.getMessage()

                        # Colorize action text (like CorrelationRichHandler does)
                        handler = CorrelationRichHandler()
                        colored_msg = handler._colorize_action_text(original_msg)

                        # Shared policy: [LEVEL][method_name] message
                        level_markup = style_policy.format_log_level_label(level_name)
                        method_markup = (
                            style_policy.format_log_method_name(func_name)
                            if func_name != "unknown"
                            else ""
                        )
                        formatted_msg = (
                            f"{level_markup} {method_markup} {colored_msg}"
                            if method_markup
                            else f"{level_markup} {colored_msg}"
                        )

                        # Add correlation ID if available
                        if hasattr(record, "correlation_id") and record.correlation_id:
                            formatted_msg = (
                                f"{style_policy.markup(record.correlation_id, style_policy.DIM_STYLE)} "
                                f"{formatted_msg}"
                            )

                        # Add timestamp for DEBUG/TRACE levels
                        if record.levelno <= logging.DEBUG:
                            import datetime

                            timestamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[
                                :-3
                            ]
                            formatted_msg = (
                                f"{style_policy.markup(timestamp, style_policy.DIM_STYLE)} "
                                f"{formatted_msg}"
                            )

                        # Write directly to RichLog - Textual handles thread safety
                        if self.rich_log:
                            try:
                                self.rich_log.write(formatted_msg)
                            except Exception:
                                # If direct write fails, try using app's call_later
                                if self.app and hasattr(self.app, "call_later"):
                                    try:
                                        self.app.call_later(
                                            self._write_sync, formatted_msg
                                        )
                                    except Exception:
                                        pass
                    except Exception:
                        # Fallback to simple formatting
                        try:
                            msg = self.format(record)
                            if self.rich_log:
                                self.rich_log.write(msg)
                        except Exception:
                            pass

                def _write_sync(self, msg: str) -> None:
                    """Write message synchronously (called from UI thread)."""
                    try:
                        if self.rich_log:
                            self.rich_log.write(msg)
                    except Exception:
                        pass

            # Add custom handler for RichLog widget
            rich_log_handler = RichLogHandler(self.logs, self)
            rich_log_handler.setFormatter(
                logging.Formatter(
                    "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
                    datefmt="%H:%M:%S",
                )
            )

            # Add to root logger to capture all errors
            root_logger = logging.getLogger()
            root_logger.addHandler(rich_log_handler)
            root_logger.setLevel(logging.WARNING)  # Set root logger level
            self._rich_log_handler = rich_log_handler

            # Also try to use TextualHandler if available
            try:
                textual_handler = TextualHandler()
                textual_handler.setLevel(logging.WARNING)
                textual_handler.setFormatter(
                    logging.Formatter(
                        "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
                        datefmt="%H:%M:%S",
                    )
                )
                root_logger.addHandler(textual_handler)
                self._log_handler = textual_handler
            except ImportError:
                # TextualHandler not available, that's okay
                self._log_handler = None

            # Write initial message to confirm logging is working
            self._log_write(
                style_policy.markup(
                    "Logging initialized - errors and warnings will appear here",
                    style_policy.SUCCESS_STYLE,
                )
            )

        except Exception as e:
            logger.debug("Error setting up logging handler: %s", e, exc_info=True)
            # Still try to write initial message
            try:
                if self.logs:
                    self._log_write(
                        style_policy.markup(
                            "Logging handler setup had issues, but basic logging should work",
                            style_policy.WARNING_STYLE,
                        )
                    )
            except Exception:
                pass

    def _end_splash(self) -> None:
        """End splash screen when dashboard is fully rendered."""
        if self._splash_manager and not self._splash_ended:
            try:
                logger.debug("Ending splash screen - dashboard is ready")
                # Use stop_splash() which clears console and stops animation
                self._splash_manager.stop_splash()

                # CRITICAL: Add a small delay to ensure splash screen is fully cleared
                # before Textual renders. This prevents the splash from leaking into the dashboard.
                import time

                time.sleep(0.1)  # 100ms delay to ensure terminal is ready

                self._splash_ended = True

                # Restore original log level if it was suppressed
                import logging

                root_logger = logging.getLogger()
                if hasattr(self._splash_manager, "_original_log_level"):
                    root_logger.setLevel(self._splash_manager._original_log_level)
                    logger.debug(
                        "Restored original log level: %s",
                        self._splash_manager._original_log_level,
                    )
            except Exception as e:
                logger.debug("Error ending splash screen: %s", e, exc_info=True)
                # Mark as ended even if clear failed to prevent infinite retries
                self._splash_ended = True

    def _refresh_poll_interval(self, *, forced: bool = False) -> float:
        """Apply adaptive polling logic while keeping baseline for manual mode."""
        if forced or not self._reactive_manager:
            interval = self.refresh_interval
        else:
            interval = self._compute_poll_interval()
            self.refresh_interval = interval
            self._update_poll_interval()
        logger.debug(
            "Poll interval computed: %.2fs (reactive_manager=%s)",
            interval,
            self._reactive_manager is not None,
        )
        return interval

    def _log_poll_result(
        self, source: str, snapshot_used: bool, stale_status_count: int
    ) -> None:
        """Log the origin and completeness of this poll for observability."""
        logger.debug(
            "Dashboard poll complete via %s (snapshot=%s, stale_status=%s)",
            source,
            snapshot_used,
            stale_status_count,
        )

    def _schedule_poll(self) -> None:  # pragma: no cover
        # UI refresh scheduler - the @work(exclusive=True) wrapper on
        # _poll_once cancels overlapping invocations, so we just kick it.
        self._refresh_poll_interval()
        self._poll_once()  # type: ignore[func-returns-value]

    async def _get_torrent_detailed_metrics(
        self, info_hash_hex: str
    ) -> dict[str, Any]:  # pragma: no cover
        """Get detailed metrics for a specific torrent.

        Args:
            info_hash_hex: Torrent info hash in hex format

        Returns:
            Dictionary with detailed metrics including:
            - pieces_completed, pieces_total
            - eta_seconds
            - total_downloaded_bytes, total_uploaded_bytes
            - connection_count
            - piece_availability
            - download_rate, upload_rate
        """
        try:
            # Convert hex to bytes
            info_hash_bytes = bytes.fromhex(info_hash_hex)

            # CRITICAL: Dashboard only works with daemon - use DataProvider for all data access
            # For DaemonInterfaceAdapter, we can't access piece_manager directly
            torrent_status = await self._data_provider.get_torrent_status(info_hash_hex)
            if not torrent_status:
                return {}

            # Return metrics from status data
            metrics: dict[str, Any] = {
                "status": torrent_status.get("status", "unknown"),
                "progress": torrent_status.get("progress", 0.0),
                "name": torrent_status.get("name", "Unknown"),
                "download_rate": torrent_status.get("download_rate", 0.0),
                "upload_rate": torrent_status.get("upload_rate", 0.0),
                "total_downloaded_bytes": torrent_status.get("downloaded", 0),
                "total_uploaded_bytes": torrent_status.get("uploaded", 0),
                "connection_count": torrent_status.get("connected_peers", 0),
            }

            # Piece stats would need to be added to DataProvider if needed
            # For now, we rely on status data from DataProvider

            # Bytes downloaded/uploaded
            # CRITICAL: Use DataProvider data instead of direct session access
            metrics["total_downloaded_bytes"] = torrent_status.get("downloaded", 0)
            metrics["total_uploaded_bytes"] = torrent_status.get("uploaded", 0)
            total_size = torrent_status.get("total_size", 0)
            downloaded = torrent_status.get("downloaded", 0)
            metrics["left_bytes"] = max(0, total_size - downloaded)

            # Download/upload rates
            metrics["download_rate"] = torrent_status.get("download_rate", 0.0)
            metrics["upload_rate"] = torrent_status.get("upload_rate", 0.0)

            # Calculate ETA
            left_bytes = metrics.get("left_bytes", 0)
            download_rate = metrics.get("download_rate", 0.0)
            if download_rate > 0 and left_bytes > 0:
                metrics["eta_seconds"] = left_bytes / download_rate
            else:
                metrics["eta_seconds"] = None

            # Connection count
            try:
                # CRITICAL: Use DataProvider for read operations
                peers = await self._data_provider.get_torrent_peers(info_hash_hex)
                metrics["connection_count"] = (
                    len(peers)
                    if peers
                    else int(
                        torrent_status.get("connected_peers", 0),
                    )
                )
            except Exception:
                metrics["connection_count"] = int(
                    torrent_status.get("connected_peers", 0),
                )

            # Piece availability is not currently used in the interface
            # If needed in the future, it can be added to DataProvider

            # Add status information
            metrics["status"] = torrent_status.get("status", "unknown")
            metrics["progress"] = torrent_status.get("progress", 0.0)
            metrics["name"] = torrent_status.get("name", "Unknown")

            return metrics

        except Exception as e:
            logger.debug("Error getting detailed metrics for %s: %s", info_hash_hex, e)
            return {}

    def _set_reactive(self, name: str, value: Any) -> bool:
        """Assign an App reactive attribute (F2.0 bridge).

        Returns True when the reactive system accepted the assignment (mounted
        app; Textual will invoke the matching ``watch_*`` on change). Returns
        False when the reactive system is unavailable (non-mounted context,
        e.g. unit tests that build the instance via ``__new__``); callers must
        then invoke the corresponding ``watch_*`` handler directly to preserve
        the F1 imperative-push behavior.
        """
        try:
            setattr(self, name, value)
            return True
        except Exception:
            return False

    def _wire_reactive_bindings(self) -> None:
        """Bind dashboard widgets to App reactives on the App message pump."""
        wire_all_bindings(self)

    def schedule_reactive_bind(self, widget: Any) -> None:
        """Bind a lazily mounted widget on the App message pump."""
        self.call_later(bind_widget_from_app, self, widget)  # type: ignore[attr-defined]

    @staticmethod
    def request_reactive_bind(widget: Any) -> None:
        """Post a lazy bind request for dynamically mounted widgets."""
        request_lazy_bind(widget)

    def _hydrate_reactive_widgets(self) -> None:
        """Push current reactive values into bound widgets after wiring."""
        stats = getattr(self, "global_stats", None)
        if getattr(self, "overview_footer", None) is not None:
            with contextlib.suppress(Exception):
                self.overview_footer.update_from_stats(stats or {})  # type: ignore[union-attr]
        torrents = list(getattr(self, "torrents_data", []) or [])
        if not self._set_reactive("torrents_data", torrents):
            self.watch_torrents_data(torrents)
        self._push_torrents_to_selectors(torrents)
        with contextlib.suppress(Exception):
            fan_out_app_reactives(self)
        with contextlib.suppress(Exception):
            self._apply_filter_and_update()

    def _deferred_post_tab_hydrate(self) -> None:
        """Re-hydrate lazily mounted tab widgets after MainTabsContainer initializes."""
        with contextlib.suppress(Exception):
            self.refresh_ui_bindings()
            fan_out_app_reactives(self)

    def _push_torrents_to_selectors(
        self, torrents: list[dict[str, Any]]
    ) -> None:  # pragma: no cover
        """Ensure lazily mounted TorrentSelector widgets receive the latest list."""
        try:
            from ccbt.interface.widgets.torrent_selector import TorrentSelector

            for selector in self.query(TorrentSelector):  # type: ignore[attr-defined]
                watcher = getattr(selector, "watch_torrents_data", None)
                if callable(watcher):
                    with contextlib.suppress(Exception):
                        watcher(torrents)
        except Exception as exc:
            logger.debug("Could not push torrents to selectors: %s", exc)

    def refresh_ui_bindings(self) -> None:
        """Re-wire lazy-mounted widgets and push current reactive snapshots."""
        with contextlib.suppress(Exception):
            self._wire_reactive_bindings()
            self._hydrate_reactive_widgets()

    def on_reactive_bind_request(self, event: ReactiveBindRequest) -> None:
        """Handle lazy bind requests from dynamically mounted widgets."""
        self.schedule_reactive_bind(event.widget)
        with contextlib.suppress(Exception):
            from ccbt.interface.reactive_bridge import (
                bind_widget_from_app,
                fan_out_app_reactives,
            )

            if bind_widget_from_app(self, event.widget):
                fan_out_app_reactives(self)

    def _get_selected_info_hash(self) -> Optional[str]:
        """Resolve the currently selected torrent info hash."""
        ih: Optional[str] = None
        with contextlib.suppress(Exception):
            ih = getattr(self, "selected_torrent_info_hash", None)
        if ih:
            return str(ih)
        torrents_table = getattr(self, "torrents", None)
        if torrents_table is not None:
            with contextlib.suppress(Exception):
                selected = torrents_table.get_selected_info_hash()
                if selected:
                    return str(selected)
        try:
            from ccbt.interface.widgets.tabbed_interface import MainTabsContainer

            main_tabs = self.query_one(MainTabsContainer, can_focus=False)  # type: ignore[attr-defined]
            selected = getattr(main_tabs, "_selected_torrent_hash", None)
            if selected:
                return str(selected)
        except Exception:
            pass
        return None

    def watch_global_stats(self, value: dict[str, Any]) -> None:
        """Update overview footer when global_stats changes (F2.2 bridge fallback)."""
        if getattr(self, "overview_footer", None) is not None:
            with contextlib.suppress(Exception):
                self.overview_footer.update_from_stats(value)  # type: ignore[union-attr]

    def watch_rate_samples(self, value: list[dict[str, Any]]) -> None:
        """F2.5: rate samples drive graph widgets via ``data_bind``; no App-level fan-out."""
        _ = value

    def watch_selected_torrent_peers(self, value: list[dict[str, Any]]) -> None:
        """Forward selected-torrent peers to the peers widget (F2.0.4 bridge)."""
        if getattr(self, "peers", None) is not None:
            with contextlib.suppress(Exception):
                self.peers.update_from_peers(value)

    def watch_torrents_data(self, value: list[dict[str, Any]]) -> None:
        """Maintain the ``_last_status`` invariant and refresh the table (F2.0.5).

        Converts the list shape back into the ``{info_hash: status}`` dict that
        legacy consumers expect, then re-issues the filtered table update.
        """
        last_status: dict[str, Any] = {}
        for torrent in value or []:
            if not isinstance(torrent, dict):
                continue
            info_hash = torrent.get("info_hash") or torrent.get("info_hash_hex", "")
            if info_hash:
                last_status[info_hash] = torrent
        self._last_status = last_status
        with contextlib.suppress(Exception):
            self._apply_filter_and_update()

    def watch_selected_torrent_info_hash(self, value: Any) -> None:
        """Trigger the per-torrent fetcher worker when the selection changes (F2.4.1).

        ``_refresh_selected_torrent`` is ``@work(exclusive=True, group="selected_torrent")``
        so a rapid selection change cancels the in-flight fetch for the previous
        torrent. Clearing the selection (``value`` falsy) leaves the per-torrent
        reactives untouched so the screens keep their last render until cleared.
        """
        if not value:
            return
        self._refresh_selected_torrent()  # type: ignore[func-returns-value]

    @work(exclusive=True, group="selected_torrent", exit_on_error=False)
    async def _refresh_selected_torrent(self) -> None:  # pragma: no cover
        # @work(exclusive=True) cancels overlapping invocations when the
        # selection changes rapidly. The body lives in _refresh_selected_torrent_impl
        # so tests can exercise it directly without the worker harness.
        await self._refresh_selected_torrent_impl()

    async def _refresh_selected_torrent_impl(self) -> None:  # pragma: no cover
        """Fetch all per-torrent data for the selected torrent in one gather (F2.4.1).

        Sets the five ``selected_torrent_*`` App reactives plus
        ``aggressive_discovery_status``; each per-torrent screen self-renders via
        ``data_bind`` + its own ``watch_*`` handler.
        """
        ih = self._get_selected_info_hash()
        if not ih:
            return
        data_provider = getattr(self, "_data_provider", None)
        if data_provider is None:
            return
        try:
            from ccbt.interface.content_load import coalesce_gather_result

            results = await asyncio.wait_for(
                asyncio.gather(
                    data_provider.get_torrent_status(ih),
                    data_provider.get_torrent_peers(ih),
                    data_provider.get_torrent_files(ih),
                    data_provider.get_torrent_trackers(ih),
                    data_provider.get_piece_health(ih),
                    data_provider.get_aggressive_discovery_status(ih),
                    data_provider.get_media_candidates(ih),
                    data_provider.get_media_stream_status(ih),
                    return_exceptions=True,
                ),
                timeout=8.0,
            )
            (
                status,
                peers,
                files,
                trackers,
                piece_health,
                aggressive,
                media_candidates,
                media_stream_status,
            ) = results
            status = coalesce_gather_result(status, {})
            peers = coalesce_gather_result(peers, [])
            files = coalesce_gather_result(files, [])
            trackers = coalesce_gather_result(trackers, [])
            piece_health = coalesce_gather_result(piece_health, {})
            aggressive = coalesce_gather_result(aggressive, None)
            media_candidates = coalesce_gather_result(media_candidates, [])
            media_stream_status = coalesce_gather_result(media_stream_status, None)
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("Failed to refresh selected torrent %s: %s", ih, exc)
            return
        # Assign each reactive; use the helper so non-mounted test contexts fall
        # back gracefully (Textual reactive system handles the mounted path).
        self._set_reactive("selected_torrent_status", status)
        self._set_reactive("selected_torrent_peers", peers)
        self._set_reactive("selected_torrent_files", files)
        self._set_reactive("selected_torrent_trackers", trackers)
        self._set_reactive("selected_torrent_piece_health", piece_health)
        self._set_reactive("aggressive_discovery_status", aggressive)
        self._set_reactive("media_candidates", media_candidates or [])
        self._set_reactive("media_stream_status", media_stream_status)
        with contextlib.suppress(Exception):
            fan_out_app_reactives(self)

    def _apply_snapshot_aux_metrics(
        self, snapshot: dict[str, Any]
    ) -> None:  # pragma: no cover
        """Push optional ui/snapshot aux metrics into App reactives for graph panels."""
        system_metrics = snapshot.get("system_metrics")
        if isinstance(system_metrics, dict) and system_metrics:
            if not self._set_reactive("system_metrics", system_metrics):
                self.watch_system_metrics(system_metrics)
        disk_io = snapshot.get("disk_io_metrics")
        if isinstance(disk_io, dict) and disk_io:
            if not self._set_reactive("disk_io_metrics", disk_io):
                self.watch_disk_io_metrics(disk_io)
        network_timing = snapshot.get("network_timing")
        if isinstance(network_timing, dict) and network_timing:
            if not self._set_reactive("network_quality", network_timing):
                self.watch_network_quality(network_timing)
        with contextlib.suppress(Exception):
            fan_out_app_reactives(self)

    @work(exclusive=True, group="aux_metrics", exit_on_error=False)
    async def _refresh_aux_metrics(self) -> None:  # pragma: no cover
        await self._refresh_aux_metrics_impl()

    async def _refresh_aux_metrics_impl(self) -> None:  # pragma: no cover
        """Fetch auxiliary metrics and assign App reactives (F2.6.1)."""
        data_provider = getattr(self, "_data_provider", None)
        if data_provider is None:
            return
        try:
            from ccbt.interface.content_load import coalesce_gather_result

            aux_timeout = 12.0

            async def _timed(coro: Any) -> Any:
                return await asyncio.wait_for(coro, timeout=aux_timeout)

            (
                kpis,
                dht,
                peer_qual,
                disk_io,
                sys_metrics,
                rate_samples,
                network_quality,
                swarm_samples,
                peer_metrics_data,
            ) = await asyncio.gather(
                _timed(data_provider.get_global_kpis()),
                _timed(data_provider.get_dht_health_summary()),
                _timed(data_provider.get_peer_quality_distribution()),
                _timed(data_provider.get_disk_io_metrics()),
                _timed(data_provider.get_system_metrics()),
                _timed(data_provider.get_rate_samples(60)),
                _timed(data_provider.get_network_timing_metrics()),
                _timed(data_provider.get_swarm_health_samples(limit=10)),
                _timed(data_provider.get_peer_metrics()),
                return_exceptions=True,
            )
            kpis = coalesce_gather_result(kpis, {})
            dht = coalesce_gather_result(dht, {})
            peer_qual = coalesce_gather_result(peer_qual, {})
            disk_io = coalesce_gather_result(disk_io, {})
            sys_metrics = coalesce_gather_result(sys_metrics, {})
            rate_samples = coalesce_gather_result(rate_samples, [])
            network_quality = coalesce_gather_result(network_quality, {})
            swarm_samples = coalesce_gather_result(swarm_samples, [])
            peer_metrics_data = coalesce_gather_result(peer_metrics_data, {})
        except Exception as exc:  # pragma: no cover
            logger.debug("Failed to refresh aux metrics: %s", exc)
            return
        self._set_reactive("global_kpis", kpis)
        self._set_reactive("dht_health_summary", dht)
        self._set_reactive("peer_quality_distribution", peer_qual)
        self._set_reactive("disk_io_metrics", disk_io)
        self._set_reactive("system_metrics", sys_metrics)
        self._set_reactive("rate_samples", rate_samples)
        self._set_reactive("network_quality", network_quality)
        self._set_reactive("swarm_health_samples", swarm_samples)
        self._set_reactive("peer_metrics", peer_metrics_data)
        with contextlib.suppress(Exception):
            fan_out_app_reactives(self)

    def _schedule_aux_metrics(self) -> None:  # pragma: no cover
        """Kick the aux-metrics worker on the 2s timer (F2.6.1)."""
        self._refresh_aux_metrics()  # type: ignore[func-returns-value]

    @work(exclusive=False, group="poll", exit_on_error=False)
    async def _poll_once(self) -> None:  # pragma: no cover
        # Coalesce overlapping polls with a lock instead of cancelling in-flight IPC.
        await self._poll_once_impl()

    async def _poll_once_impl(self) -> None:  # pragma: no cover
        if self._poll_lock.locked():
            return
        async with self._poll_lock:
            await self._poll_once_impl_body()

    async def _poll_once_impl_body(self) -> None:  # pragma: no cover
        # Background polling task - requires widget tree and full app context.
        # First paint: when DataProvider has get_ui_snapshot(), use it for one-call hydration.
        # Steady state: stats + torrent list (from snapshot or separate calls); peers and
        # per-torrent details still polled; time-series (rate samples) can use snapshot.rate_samples.

        try:
            poll_started_at = time.time()
            stale_status_count = 0
            poll_source = "scheduled"
            self._poll_count = getattr(self, "_poll_count", 0) + 1
            poll_timeout = 20.0 if not getattr(self, "_splash_ended", False) else 10.0
            if not self._data_provider:
                logger.error("Data provider is None - cannot poll for updates")
                if self.statusbar:
                    self.statusbar.update(
                        Panel(
                            style_policy.markup(
                                "● Data provider not initialized",
                                style_policy.ERROR_STYLE,
                            ),
                            title="Status",
                            border_style=style_policy.ERROR_STYLE,
                        )
                    )
                return

            stats = None
            all_status = getattr(self, "_last_status", None) or {}
            used_snapshot = False

            # Prefer one lightweight ui/snapshot call for first paint.
            used_snapshot = False
            _use_ui_snapshot = True
            if _use_ui_snapshot and hasattr(self._data_provider, "get_ui_snapshot"):
                try:
                    snapshot = await asyncio.wait_for(
                        self._data_provider.get_ui_snapshot(),
                        timeout=poll_timeout,
                    )
                    if snapshot and isinstance(snapshot, dict):
                        poll_source = "ui_snapshot"
                        stats = snapshot.get("global_stats")
                        torrents_list = snapshot.get("torrents", [])
                        all_status = {
                            t.get("info_hash") or t.get("info_hash_hex", ""): {
                                **t,
                                "_stale": False,
                            }
                            for t in torrents_list
                            if t.get("info_hash") or t.get("info_hash_hex")
                        }
                        used_snapshot = True
                        if self._splash_manager and not self._splash_ended:
                            self._end_splash()
                        rate_samples = snapshot.get("rate_samples", [])
                        if rate_samples and hasattr(self._data_provider, "seed_cache"):
                            self._data_provider.seed_cache(
                                "rate_samples_120",
                                rate_samples,
                            )
                        if not self._set_reactive("rate_samples", rate_samples):
                            self.watch_rate_samples(rate_samples)
                        self._apply_snapshot_aux_metrics(snapshot)
                        if torrents_list and hasattr(self._data_provider, "seed_cache"):
                            self._data_provider.seed_cache(
                                "torrent_list",
                                torrents_list,
                            )
                except (asyncio.TimeoutError, Exception) as e:
                    logger.debug(
                        "Poll: UI snapshot unavailable, using separate calls: %s", e
                    )

            # Fallback: list torrents first (stats derived locally if needed).
            if not used_snapshot:
                poll_source = "fallback"
                torrents_result: Any = None
                stats_result: Any = None
                try:
                    torrents_result = await asyncio.wait_for(
                        self._data_provider.list_torrents(),
                        timeout=poll_timeout,
                    )
                except (asyncio.TimeoutError, TimeoutError, Exception) as torrent_error:
                    logger.debug("Poll: list_torrents failed: %s", torrent_error)
                    torrents_result = torrent_error

                torrents_list: list[dict[str, Any]] = []
                if isinstance(torrents_result, BaseException):
                    previous_status = (
                        all_status or getattr(self, "_last_status", None) or {}
                    )
                    all_status = {
                        info_hash: {**status, "_stale": True}
                        for info_hash, status in previous_status.items()
                        if isinstance(status, dict)
                    }
                    stale_status_count = len(all_status)
                else:
                    torrents_list = torrents_result or []
                    if torrents_list:
                        all_status = {
                            t.get("info_hash") or t.get("info_hash_hex", ""): {
                                **t,
                                "_stale": False,
                            }
                            for t in torrents_list
                            if t.get("info_hash") or t.get("info_hash_hex")
                        }
                        if self._splash_manager and not self._splash_ended:
                            self._end_splash()

                if torrents_list:
                    stats = _derive_global_stats_from_torrents(torrents_list)
                elif all_status:
                    stats = _derive_global_stats_from_torrents(
                        list(all_status.values())
                    )
                else:
                    try:
                        stats_result = await asyncio.wait_for(
                            self._data_provider.get_global_stats(),
                            timeout=poll_timeout,
                        )
                    except (
                        asyncio.TimeoutError,
                        TimeoutError,
                        Exception,
                    ) as stats_error:
                        logger.debug("Poll: get_global_stats failed: %s", stats_error)
                        stats_result = stats_error

                    if isinstance(stats_result, BaseException) or stats_result is None:
                        if all_status:
                            stats = _derive_global_stats_from_torrents(
                                list(all_status.values())
                            )
                        else:
                            if self.statusbar:
                                self.statusbar.update(
                                    Panel(
                                        style_policy.markup(
                                            "● Daemon busy — retrying…",
                                            style_policy.WARNING_STYLE,
                                        ),
                                        title="Status",
                                        border_style=style_policy.WARNING_STYLE,
                                    )
                                )
                            return
                    stats = stats_result or {}
                    if self._splash_manager and not self._splash_ended:
                        self._end_splash()

            if stats is None and not all_status:
                self._ipc_reachable = False
                return
            if stats is None:
                stats = {}
            self._apply_poll_results(stats, all_status)

            # Note: Refresh per-torrent tab if active
            try:
                from ccbt.interface.screens.per_torrent_tab import PerTorrentTabContent

                # Note: query_one() doesn't accept can_be_none parameter in Textual
                try:
                    per_torrent_tab = self.query_one(PerTorrentTabContent)  # type: ignore[attr-defined]
                except Exception:
                    per_torrent_tab = None
                if (
                    per_torrent_tab
                    and per_torrent_tab.is_attached
                    and per_torrent_tab.display
                ):  # type: ignore[attr-defined]
                    selected_ih = per_torrent_tab.get_selected_info_hash()
                    if selected_ih:
                        # Refresh the active sub-tab to ensure it's up-to-date
                        # Use asyncio.create_task for async method
                        if hasattr(per_torrent_tab, "refresh_active_sub_tab"):
                            # Note: Use app's event loop for task creation
                            try:
                                if hasattr(self, "loop"):
                                    self.loop.create_task(
                                        per_torrent_tab.refresh_active_sub_tab()
                                    )  # type: ignore[attr-defined]
                                else:
                                    asyncio.create_task(
                                        per_torrent_tab.refresh_active_sub_tab()
                                    )
                            except Exception:
                                asyncio.create_task(
                                    per_torrent_tab.refresh_active_sub_tab()
                                )
                        elif hasattr(per_torrent_tab, "refresh"):
                            # Fallback to refresh if refresh_active_sub_tab not available
                            # refresh() is now synchronous and schedules async work internally
                            per_torrent_tab.refresh()
            except Exception as e:
                logger.debug("Error refreshing per-torrent tab: %s", e)

            # Note: Refresh per-peer tab if active
            try:
                from ccbt.interface.screens.per_peer_tab import PerPeerTabContent

                try:
                    per_peer_tab = self.query_one(PerPeerTabContent)  # type: ignore[attr-defined]
                except Exception:
                    per_peer_tab = None
                if per_peer_tab and per_peer_tab.is_attached and per_peer_tab.display:  # type: ignore[attr-defined]
                    # Per-peer tab has its own update loop, but we can trigger a manual update
                    if hasattr(per_peer_tab, "_update_peer_data"):
                        try:
                            if hasattr(self, "loop"):
                                self.loop.create_task(per_peer_tab._update_peer_data())  # type: ignore[attr-defined]
                            else:
                                asyncio.create_task(per_peer_tab._update_peer_data())
                        except Exception:
                            asyncio.create_task(per_peer_tab._update_peer_data())
            except Exception as e:
                logger.debug("Error refreshing per-peer tab: %s", e)

            # Evaluate alert rules (best-effort; never block hydration).
            with contextlib.suppress(Exception):
                sys_cpu = None
                if self._data_provider and hasattr(
                    self._data_provider, "get_system_metrics"
                ):
                    sm = await asyncio.wait_for(
                        self._data_provider.get_system_metrics(),
                        timeout=2.0,
                    )
                    sys_cpu = sm.get("cpu_usage") if isinstance(sm, dict) else None
                elif hasattr(self, "metrics_collector") and hasattr(
                    self.metrics_collector, "get_system_metrics"
                ):
                    sm = self.metrics_collector.get_system_metrics()  # type: ignore[attr-defined]
                    sys_cpu = sm.get("cpu_usage") if isinstance(sm, dict) else None
                # If we have a CPU rule, evaluate it with current value
                if sys_cpu is not None and getattr(
                    self.alert_manager,
                    "alert_rules",
                    None,
                ):
                    for _rn, rule in list(self.alert_manager.alert_rules.items()):
                        if rule.metric_name in ("system_cpu_usage", "cpu_usage"):
                            await self.alert_manager.process_alert(
                                rule.metric_name,
                                float(sys_cpu),
                            )  # type: ignore[attr-defined]
            # Update peers for the selected torrent (if any)
            ih = self._get_selected_info_hash()
            peers: list[dict[str, Any]] = []
            if ih:
                with contextlib.suppress(Exception):
                    peers = await asyncio.wait_for(
                        self._data_provider.get_torrent_peers(ih),
                        timeout=3.0,
                    )
            if getattr(self, "peers", None) is not None:
                # F2.0.4: funnel peers through the selected_torrent_peers
                # reactive (bridge). Falls back to a direct watcher call when
                # the reactive system is unavailable (non-mounted tests).
                if not self._set_reactive("selected_torrent_peers", peers):
                    self.watch_selected_torrent_peers(peers)
            # Update details panel for selected torrent
            if ih and ih in all_status:
                st = all_status[ih]
                det = Table(show_header=False, box=None, expand=True)
                det.add_column("k", ratio=1)
                det.add_column("v", ratio=2)
                det.add_row("Name", str(st.get("name", "-")))
                det.add_row("Status", str(st.get("status", "-")))
                det.add_row("Progress", f"{float(st.get('progress', 0.0)) * 100:.1f}%")
                det.add_row("Down", f"{float(st.get('download_rate', 0.0)):.0f} B/s")
                det.add_row("Up", f"{float(st.get('upload_rate', 0.0)):.0f} B/s")

                # Show peer connection statistics
                connected_peers = st.get("connected_peers", 0)
                active_peers = st.get("active_peers", 0)
                det.add_row("Connected Peers", str(connected_peers))
                det.add_row("Active Peers", str(active_peers))

                # Show diagnostic info if download isn't progressing
                download_rate = float(st.get("download_rate", 0.0))
                progress = float(st.get("progress", 0.0))
                status_str = str(st.get("status", "unknown"))

                if (
                    status_str == "downloading"
                    and download_rate == 0.0
                    and progress < 1.0
                ):
                    # Download is active but not progressing
                    if connected_peers == 0:
                        det.add_row(
                            "⚠ Warning",
                            style_policy.markup(
                                "No peers connected", style_policy.WARNING_STYLE
                            ),
                        )
                    elif active_peers == 0:
                        det.add_row(
                            "⚠ Warning",
                            style_policy.markup(
                                "No active peers", style_policy.WARNING_STYLE
                            ),
                        )
                    else:
                        det.add_row(
                            "⚠ Warning",
                            style_policy.markup(
                                "Download stalled", style_policy.WARNING_STYLE
                            ),
                        )

                # Show tracker connection status
                tracker_status = st.get("tracker_status", "unknown")
                tracker_status_display = tracker_status
                if tracker_status == "connected":
                    tracker_status_display = style_policy.markup(
                        "connected", style_policy.SUCCESS_STYLE
                    )
                elif tracker_status == "error":
                    tracker_status_display = style_policy.markup(
                        "error", style_policy.ERROR_STYLE
                    )
                elif tracker_status == "timeout":
                    tracker_status_display = style_policy.markup(
                        "timeout", style_policy.WARNING_STYLE
                    )
                elif tracker_status == "connecting":
                    tracker_status_display = style_policy.markup(
                        "connecting...", style_policy.WARNING_STYLE
                    )
                det.add_row(_("Tracker"), tracker_status_display)
                if st.get("_stale"):
                    det.add_row(
                        _("Data"),
                        style_policy.markup("stale", style_policy.WARNING_STYLE),
                    )

                # Show last tracker error if present
                last_tracker_error = st.get("last_tracker_error")
                if last_tracker_error:
                    det.add_row(
                        _("Tracker Error"),
                        style_policy.markup(
                            str(last_tracker_error)[:50], style_policy.ERROR_STYLE
                        ),
                    )

                # Show last error if present
                last_error = st.get("last_error")
                if last_error:
                    det.add_row(
                        _("Last Error"),
                        style_policy.markup(
                            str(last_error)[:50], style_policy.ERROR_STYLE
                        ),
                    )

                # Get scrape result (BEP 48) — defer to avoid blocking hydration.
                scrape_result = None
                if ih and self._poll_count % 15 == 0:
                    with contextlib.suppress(Exception):
                        result = await asyncio.wait_for(
                            self._command_executor.execute_command(
                                "scrape.get_result", info_hash=ih
                            ),
                            timeout=3.0,
                        )
                        if result and hasattr(result, "data") and result.data:
                            scrape_result = result.data

                if scrape_result:
                    det.add_row(_("Seeders (Scrape)"), str(scrape_result.seeders))
                    det.add_row(_("Leechers (Scrape)"), str(scrape_result.leechers))
                    det.add_row(_("Completed (Scrape)"), str(scrape_result.completed))
                    if hasattr(scrape_result, "scrape_count"):
                        det.add_row(_("Scrape Count"), str(scrape_result.scrape_count))
                    if (
                        hasattr(scrape_result, "last_scrape_time")
                        and scrape_result.last_scrape_time > 0
                    ):
                        elapsed = time.time() - scrape_result.last_scrape_time
                        det.add_row(
                            _("Last Scrape"),
                            _("{elapsed:.0f}s ago").format(elapsed=elapsed),
                        )
                else:
                    det.add_row(
                        _("Scrape"),
                        style_policy.markup(
                            "No data (press 's' to scrape)", style_policy.DIM_STYLE
                        ),
                    )

                if getattr(self, "details", None) is not None:
                    self.details.update(Panel(det, title=_("Details")))
            elif getattr(self, "details", None) is not None:
                # Show key bindings when no torrent is selected
                bindings_display = self._format_bindings_display()
                self.details.update(Panel(bindings_display, title=_("Key Bindings")))
            # Update status bar counters with connection status
            connection_status = self._get_connection_status()
            sb = _(
                "{connection}  Torrents: {torrents}  Active: {active}  Paused: {paused}  Seeding: {seeding}  D: {download}B/s  U: {upload}B/s"
            ).format(
                connection=connection_status,
                torrents=stats.get("num_torrents", 0),
                active=stats.get("num_active", 0),
                paused=stats.get("num_paused", 0),
                seeding=stats.get("num_seeding", 0),
                download=f"{float(stats.get('download_rate', 0.0)):.0f}",
                upload=f"{float(stats.get('upload_rate', 0.0)):.0f}",
            )
            if getattr(self, "statusbar", None) is not None:
                self.statusbar.update(Panel(sb, title=_("Status")))
            # Show alert rules and active alerts
            if getattr(self.alert_manager, "alert_rules", None):
                rules_table = Table(title=_("Alert Rules"), expand=True)
                rules_table.add_column(_("Name"), style="cyan")
                rules_table.add_column(_("Metric"))
                rules_table.add_column(_("Condition"))
                rules_table.add_column(_("Severity"), style="red")
                for rn, rule in self.alert_manager.alert_rules.items():
                    rules_table.add_row(
                        rn,
                        rule.metric_name,
                        rule.condition,
                        getattr(rule.severity, "value", str(rule.severity)),
                    )
                rules_renderable = rules_table
            else:
                rules_renderable = Panel(
                    _("No alert rules configured"), title=_("Alert Rules")
                )

            if getattr(self.alert_manager, "active_alerts", None):
                act_table = Table(title=_("Active Alerts"), expand=True)
                act_table.add_column(_("Severity"), style="red")
                act_table.add_column(_("Rule"), style="yellow")
                act_table.add_column(_("Value"))
                for a in self.alert_manager.active_alerts.values():
                    act_table.add_row(
                        getattr(a.severity, "value", str(a.severity)),
                        a.rule_name,
                        str(a.value),
                    )
                act_renderable = act_table
            else:
                act_renderable = Panel(_("No active alerts"), title=_("Active Alerts"))

            # Compose a Rich layout (Table.grid) and update Static with a renderable
            from rich.table import Table as RichTable

            alerts_grid = RichTable.grid(expand=True)
            alerts_grid.add_column(ratio=1)
            alerts_grid.add_column(ratio=1)
            alerts_grid.add_row(rules_renderable, act_renderable)
            if getattr(self, "alerts", None) is not None:
                self.alerts.update(Panel(alerts_grid, title=_("Alerts")))
            self._log_poll_result(
                source=poll_source,
                snapshot_used=used_snapshot,
                stale_status_count=stale_status_count,
            )
        except Exception as e:
            if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
                logger.debug("Dashboard poll timed out: %s", e)
                error_msg = _("Daemon busy — retrying…")
            else:
                import aiohttp

                if isinstance(
                    e,
                    (
                        aiohttp.ClientConnectorError,
                        aiohttp.ServerTimeoutError,
                        aiohttp.ClientOSError,
                    ),
                ):
                    logger.debug("Dashboard poll: daemon IPC unreachable: %s", e)
                    error_msg = _("Daemon not reachable — retrying…")
                else:
                    logger.debug("Error in dashboard poll: %s", e, exc_info=True)
                    error_msg = _("Error: {error}").format(error=str(e)[:100])
            if getattr(self, "overview", None) is not None:
                self.overview.update(
                    Panel(error_msg, title=_("Dashboard Error"), border_style="red")
                )

            # Try to continue with cached data if available
            if self._last_status:
                try:
                    self._apply_filter_and_update()
                except Exception:
                    # If even cached data fails, just log it
                    logger.debug("Error applying cached status", exc_info=True)
            used_snapshot = False
            with contextlib.suppress(Exception):
                self._log_poll_result(
                    source=poll_source,
                    snapshot_used=used_snapshot,
                    stale_status_count=stale_status_count,
                )
        finally:
            self._last_poll_completed_at = time.time()
            if poll_started_at:
                logger.debug(
                    "Poll duration: %.2fs for source=%s",
                    self._last_poll_completed_at - poll_started_at,
                    poll_source,
                )
            # The @work(exclusive=True) wrapper on _poll_once replaces the old
            # _poll_task / _poll_pending re-arm logic. The set_interval timer
            # drives the next kick; no manual re-schedule needed here.

    async def on_unmount(self) -> None:  # type: ignore[override]  # pragma: no cover
        """Unmount the dashboard and stop session."""
        # Textual lifecycle method - requires full app unmount context to test

        # Cancel the poll worker group and stop the set_interval timer (F1.8).
        # The @work(exclusive=True) wrapper owns the poll task lifecycle now.
        with contextlib.suppress(Exception):
            self.workers.cancel_group("poll")
        # Cancel the per-torrent fetcher worker group (F2.4.1).
        with contextlib.suppress(Exception):
            self.workers.cancel_group("selected_torrent")
        # Cancel the aux-metrics worker group and stop its timer (F2.6.13).
        with contextlib.suppress(Exception):
            self.workers.cancel_group("aux_metrics")
        if self._aux_timer is not None:
            with contextlib.suppress(Exception):
                self._aux_timer.stop()
            self._aux_timer = None
        if self._poll_timer is not None:
            with contextlib.suppress(Exception):
                self._poll_timer.stop()
            self._poll_timer = None

        # Stop the reactive update manager BEFORE session/loop teardown so its
        # processing task does not keep invoking callbacks (and swallowing
        # exceptions) after widgets are gone (R5 fix). The manager's stop()
        # cancels _processing_task and awaits its cancellation.
        if self._reactive_manager is not None:
            try:
                await self._reactive_manager.stop()
            except Exception as e:
                logger.debug(
                    "Error stopping reactive update manager during unmount: %s", e
                )
            self._reactive_manager = None

        # Note: On Windows, add delay before cleanup to prevent socket buffer exhaustion
        import sys

        if sys.platform == "win32":
            await asyncio.sleep(
                0.3
            )  # Increased wait time to allow socket buffers to drain

        # Stop session (DaemonInterfaceAdapter will close WebSocket and IPC connection)
        # CRITICAL: Dashboard only works with daemon - stop is handled by DaemonInterfaceAdapter
        if hasattr(self, "session") and self.session:
            try:
                # DaemonInterfaceAdapter.stop() closes IPC client connections
                if hasattr(self.session, "stop"):
                    await self.session.stop()
            except Exception as e:
                # Note: Handle WinError 10055 gracefully during cleanup
                error_code = getattr(e, "winerror", None) or getattr(e, "errno", None)
                if error_code == 10055:
                    logger.warning(
                        "WinError 10055 (socket buffer exhaustion) during session cleanup. "
                        "This is a transient Windows issue. Continuing cleanup..."
                    )
                else:
                    logger.debug("Error stopping session during unmount: %s", e)

        # Stop metrics collector
        with contextlib.suppress(Exception):
            await self.metrics_collector.stop()

    def _log_write(self, message: Any) -> None:
        logs = getattr(self, "logs", None)
        if logs is not None:
            with contextlib.suppress(Exception):
                logs.write(message)

    # Key bindings
    # Note: Using on_key() method instead of @on(events.Key) for flexibility
    # This allows handling multiple keys in one method and custom logic
    async def on_key(self, event: events.Key) -> None:  # type: ignore[override]  # pragma: no cover
        """Handle key press events.

        This method handles custom key bindings that aren't covered by action methods.
        For standard actions, use action_* methods which are automatically bound via BINDINGS.
        """
        # Textual event handler - requires full event system and widget tree to test
        # Testing would require complex Textual app setup and event simulation
        self._received_input_event = True
        if event.key in ("q", "Q"):
            await self.action_quit()
            return
        if event.key in ("delete",):
            ih: Optional[str] = None
            try:
                from ccbt.interface.widgets.tabbed_interface import (
                    MainTabsContainer,
                )

                main_tabs = self.query_one(MainTabsContainer, can_focus=False)  # type: ignore[attr-defined]
                if main_tabs is not None:
                    ih = getattr(main_tabs, "_selected_torrent_hash", None)
            except Exception:
                ih = None
            torrents_table = getattr(self, "torrents", None)
            if not ih and torrents_table is not None:
                with contextlib.suppress(Exception):
                    ih = torrents_table.get_selected_info_hash()
            if ih:
                confirm_target = self.overview_footer or getattr(self, "overview", None)
                if confirm_target is not None:
                    confirm_target.update(
                        Panel(
                            _(
                                "Delete torrent {info_hash}…? Press 'y' to confirm or 'n' to cancel"
                            ).format(info_hash=ih[:16]),
                            title=_("Confirm"),
                            border_style="yellow",
                        ),
                    )
                self._pending_delete = ih  # type: ignore[attr-defined]
            return
        if event.key in ("y", "Y"):
            # Handle checkpoint resume confirmation
            pending_checkpoint = getattr(self, "_pending_checkpoint_resume", None)
            if pending_checkpoint:
                # Resume from checkpoint
                pending_path = getattr(self, "_pending_checkpoint_path", None)  # type: ignore[attr-defined]
                if pending_path:
                    # Re-run _process_add_torrent with resume=True
                    options = getattr(self, "_pending_checkpoint_options", {})  # type: ignore[attr-defined]
                    options["resume"] = True
                    self._pending_checkpoint_resume = None  # type: ignore[attr-defined]
                    self._pending_checkpoint_path = None  # type: ignore[attr-defined]
                    self._pending_checkpoint_options = None  # type: ignore[attr-defined]
                    await self._process_add_torrent(pending_path, options)
                return

            # Handle delete confirmation
            ih = getattr(self, "_pending_delete", None)
            if ih:
                with contextlib.suppress(Exception):
                    # CRITICAL: Use CommandExecutor for all write operations
                    await self._command_executor.execute_command(
                        "torrent.remove", info_hash=ih
                    )
                self._pending_delete = None  # type: ignore[attr-defined]
            return
        if event.key in ("n", "N"):
            # Handle checkpoint resume cancellation
            if getattr(self, "_pending_checkpoint_resume", None):
                pending_path = getattr(self, "_pending_checkpoint_path", None)  # type: ignore[attr-defined]
                if pending_path:
                    # Re-run _process_add_torrent with resume=False
                    options = getattr(self, "_pending_checkpoint_options", {})  # type: ignore[attr-defined]
                    options["resume"] = False
                    self._pending_checkpoint_resume = None  # type: ignore[attr-defined]
                    self._pending_checkpoint_path = None  # type: ignore[attr-defined]
                    self._pending_checkpoint_options = None  # type: ignore[attr-defined]
                    await self._process_add_torrent(pending_path, options)
                return

            # Handle delete cancellation
            if getattr(self, "_pending_delete", None):
                self._pending_delete = None  # type: ignore[attr-defined]
            return
        if event.key in ("p", "P"):
            ih = self._get_selected_info_hash()
            if ih:
                with contextlib.suppress(Exception):
                    # CRITICAL: Use CommandExecutor for all write operations
                    await self._command_executor.execute_command(
                        "torrent.pause", info_hash=ih
                    )
                    self._log_write(f"Paused {ih}")
            return
        if event.key in ("r", "R"):
            ih = self._get_selected_info_hash()
            if ih:
                with contextlib.suppress(Exception):
                    # CRITICAL: Use CommandExecutor for all write operations
                    await self._command_executor.execute_command(
                        "torrent.resume", info_hash=ih
                    )
                    self._log_write(f"Resumed {ih}")
            return
        if event.key == "/":
            # Command palette lite: filter by name/status
            if not self._filter_input:
                self._filter_input = Input(
                    placeholder="Filter (name or status), press Enter to apply",
                    id="filter",
                )
                self.mount(self._filter_input)
                self._filter_input.focus()
            else:
                self._filter_input.display = True
                self._filter_input.focus()
            return
        if event.key in (":",):
            # Simple command palette:
            # pause|resume|remove|announce|scrape|pex|rehash|limit <down> <up>|backup <path>|restore <path>
            self._cmd_input = Input(placeholder="> command", id="cmd")
            self.mount(self._cmd_input)
            self._cmd_input.focus()
            return
        if event.key in ("a", "A"):
            # Force announce
            ih = self._get_selected_info_hash()
            if ih:
                try:
                    # CRITICAL: Use CommandExecutor for all write operations
                    result = await self._command_executor.execute_command(
                        "torrent.force_announce", info_hash=ih
                    )
                    ok = (
                        result.success
                        if result and hasattr(result, "success")
                        else False
                    )
                    self.statusbar.update(
                        Panel(
                            _("Announce: {status}").format(
                                status=_("OK") if ok else _("Failed")
                            ),
                            title=_("Status"),
                        ),
                    )
                    self._log_write(f"Announce {'OK' if ok else 'Failed'} for {ih}")
                except Exception:
                    self.statusbar.update(
                        Panel(
                            _("Announce: Failed"), title=_("Status"), border_style="red"
                        ),
                    )
            return
        if event.key in ("s", "S"):
            # Force scrape
            ih = self._get_selected_info_hash()
            if ih:
                try:
                    # CRITICAL: Use CommandExecutor for all write operations
                    result = await self._command_executor.execute_command(
                        "scrape.torrent", info_hash=ih, force=True
                    )
                    ok = (
                        result.success
                        if result and hasattr(result, "success")
                        else False
                    )
                    self.statusbar.update(
                        Panel(
                            _("Scrape: {status}").format(
                                status=_("OK") if ok else _("Failed")
                            ),
                            title=_("Status"),
                        ),
                    )
                    self._log_write(f"Scrape {'OK' if ok else 'Failed'} for {ih}")
                except Exception:
                    self.statusbar.update(
                        Panel(
                            _("Scrape: Failed"), title=_("Status"), border_style="red"
                        ),
                    )
            return
        if event.key in ("e", "E"):
            # Refresh PEX
            ih = self._get_selected_info_hash()
            if ih:
                try:
                    # CRITICAL: Use CommandExecutor for all write operations
                    # Use executor for PEX refresh
                    result = await self._command_executor.execute_command(
                        "torrent.refresh_pex", info_hash=ih
                    )
                    ok = (
                        result.get("success", False)
                        if isinstance(result, dict)
                        else False
                    )
                    self.statusbar.update(
                        Panel(
                            _("PEX: {status}").format(
                                status=_("OK") if ok else _("Failed")
                            ),
                            title=_("Status"),
                        ),
                    )
                    self._log_write(f"PEX {'OK' if ok else 'Failed'} for {ih}")
                except Exception:
                    self.statusbar.update(
                        Panel(_("PEX: Failed"), title=_("Status"), border_style="red"),
                    )
            return
        if event.key in ("h", "H"):
            # Rehash
            ih = self._get_selected_info_hash()
            if ih:
                try:
                    # Use executor for rehash
                    result = await self._command_executor.execute_command(
                        "torrent.rehash", info_hash=ih
                    )
                    ok = (
                        result.get("success", False)
                        if isinstance(result, dict)
                        else False
                    )
                    self.statusbar.update(
                        Panel(
                            _("Rehash: {status}").format(
                                status=_("OK") if ok else _("Failed")
                            ),
                            title=_("Status"),
                        ),
                    )
                    self._log_write(f"Rehash {'OK' if ok else 'Failed'} for {ih}")
                except Exception:
                    self.statusbar.update(
                        Panel(
                            _("Rehash: Failed"), title=_("Status"), border_style="red"
                        ),
                    )
            return
        if event.key in ("x", "X"):
            # Export snapshot
            from pathlib import Path

            p = Path("dashboard_snapshot.json")
            try:
                # Use executor for export
                result = await self._command_executor.execute_command(
                    "torrent.export_session_state", path=str(p)
                )
                if (
                    not result.get("success", False)
                    if isinstance(result, dict)
                    else False
                ):
                    raise RuntimeError(
                        result.get("error", "Export failed")
                        if isinstance(result, dict)
                        else "Export failed"
                    )
                self.statusbar.update(
                    Panel(
                        _("Snapshot saved to {path}").format(path=p), title=_("Status")
                    )
                )
                self._log_write(f"Snapshot saved to {p}")
            except Exception as e:
                self.statusbar.update(
                    Panel(
                        _("Snapshot failed: {error}").format(error=e),
                        title=_("Status"),
                        border_style="red",
                    ),
                )
            return
        if event.key in ("1",):
            ih = self._get_selected_info_hash()
            if ih:
                with contextlib.suppress(Exception):
                    # CRITICAL: Use CommandExecutor for all write operations
                    await self._command_executor.execute_command(
                        "torrent.set_rate_limits",
                        info_hash=ih,
                        download_kib=0,
                        upload_kib=0,
                    )
                    self.statusbar.update(
                        Panel(_("Rate limits disabled"), title=_("Status"))
                    )
                    self._log_write(f"Rate limits disabled for {ih}")
            return
        if event.key in ("2",):
            ih = self._get_selected_info_hash()
            if ih:
                with contextlib.suppress(Exception):
                    # CRITICAL: Use executor for all write operations
                    result = await self._command_executor.execute_command(
                        "torrent.set_rate_limits",
                        info_hash=ih,
                        download_kib=1024,
                        upload_kib=1024,
                    )
                    if result and hasattr(result, "success") and result.success:
                        self.statusbar.update(
                            Panel(
                                _("Rate limits set to 1024 KiB/s"), title=_("Status")
                            ),
                        )
                        self._log_write(f"Rate limits set to 1024/1024 KiB/s for {ih}")
                    else:
                        error_msg = (
                            result.error
                            if result and hasattr(result, "error")
                            else _("Unknown error")
                        )
                        self._log_write(f"Failed to set rate limits: {error_msg}")
            return
        if event.key in ("m", "M"):
            # Toggle metrics collection interval among 1, 5, 10 seconds
            next_map = {1.0: 5.0, 5.0: 10.0, 10.0: 1.0}
            current = float(getattr(self.metrics_collector, "collection_interval", 5.0))
            if current not in next_map:
                current = 5.0
            new_iv = next_map[current]
            with contextlib.suppress(Exception):
                self.metrics_collector.collection_interval = new_iv
                self.statusbar.update(
                    Panel(
                        _("Metrics interval: {interval}s").format(interval=new_iv),
                        title=_("Status"),
                    ),
                )
                self._log_write(f"Metrics interval set to {new_iv}s")
            return
        if event.key in ("R",):
            # Toggle dashboard refresh interval among 0.5, 1.0, 2.0
            next_map = {0.5: 1.0, 1.0: 2.0, 2.0: 0.5}
            current = self.refresh_interval
            # pick nearest bucket
            if current not in next_map:
                current = 1.0
            self.refresh_interval = next_map[current]
            # Reset interval (store timer handle for on_unmount cleanup)
            if self._poll_timer is not None:
                with contextlib.suppress(Exception):
                    self._poll_timer.stop()
            self._poll_timer = self.set_interval(
                self.refresh_interval, self._schedule_poll
            )
            self.statusbar.update(
                Panel(
                    _("UI refresh interval: {interval}s").format(
                        interval=self.refresh_interval
                    ),
                    title=_("Status"),
                ),
            )
            return
        if event.key in ("t", "T"):
            # Toggle light/dark theme
            with contextlib.suppress(Exception):
                self.dark = not self.dark  # type: ignore[attr-defined]
                theme_name = _("Dark") if self.dark else _("Light")
                self.statusbar.update(
                    Panel(
                        _("Theme: {theme}").format(theme=theme_name), title=_("Status")
                    ),
                )
            return
        if event.key in ("c", "C"):
            # Toggle compact mode (adjust panel proportions)
            self._compact = not self._compact
            with contextlib.suppress(Exception):
                torrents = self.query_one("#torrents")
                peers = self.query_one("#peers")
                details = self.query_one("#details")
                logs = self.query_one("#logs")
                # Increase torrents area when compact
                if self._compact:
                    torrents.styles.height = "3fr"  # type: ignore[attr-defined]
                    peers.styles.height = "1fr"  # type: ignore[attr-defined]
                    details.display = False  # type: ignore[attr-defined]
                    logs.display = False  # type: ignore[attr-defined]
                else:
                    torrents.styles.height = "2fr"  # type: ignore[attr-defined]
                    peers.styles.height = "1fr"  # type: ignore[attr-defined]
                    details.display = True  # type: ignore[attr-defined]
                    logs.display = True  # type: ignore[attr-defined]
                self.refresh(layout=True)  # type: ignore[call-arg]
            return
        if event.key in ("i", "I"):
            # Quick add torrent
            await self._quick_add_torrent()
            return
        if event.key in ("o", "O"):
            # Advanced add torrent
            await self._advanced_add_torrent()
            return
        if event.key in ("b", "B"):
            # Browse for torrent file
            await self._browse_add_torrent()
            return
        if event.key in ("enter",):
            # Handle file browser selection
            with contextlib.suppress(Exception):
                browser = self.query_one("#file_browser")
                if browser and browser.display:
                    selected_key = getattr(browser, "cursor_row_key", None)
                    if selected_key:
                        await self._handle_file_browser_selection(selected_key)
                    return
        if event.key in ("k", "K"):
            # Acknowledge (resolve) all active alerts
            with contextlib.suppress(Exception):
                for aid in list(
                    getattr(self.alert_manager, "active_alerts", {}).keys(),
                ):
                    await self.alert_manager.resolve_alert(aid)  # type: ignore[attr-defined]
                self._log_write("Acknowledged all alerts")
            return

    async def on_input_submitted(self, message: Input.Submitted) -> None:  # type: ignore[override]  # pragma: no cover
        """Handle input submission events."""
        # Textual input event handler - requires full widget and event system
        if message.input.id == "filter":
            self._filter_text = message.value.strip()
            if self._filter_input:
                self._filter_input.display = False
            self._apply_filter_and_update()
        elif message.input.id == "cmd":
            cmdline = message.value.strip()
            message.input.display = False
            await self._run_command(cmdline)
        elif message.input.id == "add_torrent":
            path_or_magnet = message.value.strip()
            # Note: Strip quotes from path (Windows paths may have quotes from copy/paste)
            if path_or_magnet and not path_or_magnet.startswith("magnet:"):
                path_or_magnet = path_or_magnet.strip('"').strip("'")
            # Remove the input widget after submission
            try:
                message.input.remove()  # type: ignore[attr-defined]
            except Exception:
                pass
            # Validate input before processing
            if not path_or_magnet:
                self._log_write(
                    f"{style_policy.markup('Error: No torrent path or magnet link provided', style_policy.ERROR_STYLE)}"
                )
                return
            # Basic validation: must be magnet link or non-empty path
            if not path_or_magnet.startswith("magnet:") and len(path_or_magnet) < 3:
                self._log_write(
                    f"{style_policy.markup('Error: Invalid torrent path or magnet link', style_policy.ERROR_STYLE)}"
                )
                return
            # Run torrent addition in background to avoid blocking UI thread
            # This prevents the "Callback is still pending after 3 seconds" warning
            asyncio.create_task(self._process_add_torrent(path_or_magnet, {}))
        elif message.input.id == "add_torrent_advanced_step1":
            path_or_magnet = message.value.strip()
            # Note: Strip quotes from path (Windows paths may have quotes from copy/paste)
            if path_or_magnet and not path_or_magnet.startswith("magnet:"):
                path_or_magnet = path_or_magnet.strip('"').strip("'")
            message.input.display = False
            if path_or_magnet:
                await self._show_advanced_options(path_or_magnet)
        elif message.input.id == "add_torrent_advanced_step2":
            output_dir = message.value.strip() or "."
            message.input.display = False
            await self._process_advanced_options(output_dir)

    def on_language_changed(self, message: Any) -> None:  # pragma: no cover
        """Handle language change event from LanguageSelectorWidget.

        Args:
            message: LanguageChanged message with new locale
        """
        try:
            # Verify this is a LanguageChanged message
            if not hasattr(message, "locale"):
                return

            new_locale = message.locale
            logger.info(
                "Language changed to: %s, refreshing interface widgets", new_locale
            )

            # Query and refresh all widgets that use translations
            # The message will bubble up through the widget tree, so widgets
            # can handle it individually, but we also coordinate here

            # Refresh main tabs container if it exists
            try:
                from ccbt.interface.widgets.tabbed_interface import (
                    MainTabsContainer,
                )

                main_tabs = self.query_one(MainTabsContainer, can_focus=False)  # type: ignore[attr-defined]
                if main_tabs:
                    # Post message to main tabs so it can handle its own refresh
                    main_tabs.post_message(message)  # type: ignore[attr-defined]
            except Exception:
                pass  # Main tabs may not be mounted yet

            # Refresh graphs section if it exists
            if self.graphs_section:
                try:
                    self.graphs_section.post_message(message)  # type: ignore[attr-defined]
                except Exception:
                    pass

            # Trigger a refresh of visible widgets
            # Widgets that handle the message will update themselves
            # For widgets that don't handle it, we can trigger a general refresh
            self.call_later(self._refresh_translated_widgets)  # type: ignore[attr-defined]

        except Exception as e:
            logger.debug("Error handling language change: %s", e)

    def _refresh_translated_widgets(self) -> None:  # pragma: no cover
        """Refresh widgets that use translations but don't handle language change events."""
        try:
            # Refresh status bar if it exists
            if self.statusbar:
                # Status bar content is usually dynamic, so it will update on next poll
                pass

            # Refresh logs if needed (usually dynamic)
            if self.logs:
                pass

            # Force a refresh of the app to update any remaining widgets
            # This is a fallback for widgets that don't handle the message
            self.refresh(layout=False)  # type: ignore[attr-defined]

        except Exception as e:
            logger.debug("Error refreshing translated widgets: %s", e)

    def on_language_changed(self, message: Any) -> None:  # pragma: no cover
        """Handle language change event from LanguageSelectorWidget.

        Args:
            message: LanguageChanged message with new locale
        """
        try:
            # Verify this is a LanguageChanged message
            if not hasattr(message, "locale"):
                return

            new_locale = message.locale
            logger.info(
                "Language changed to: %s, refreshing interface widgets", new_locale
            )

            # Query and refresh all widgets that use translations
            # The message will bubble up through the widget tree, so widgets
            # can handle it individually, but we also coordinate here

            # Refresh main tabs container if it exists
            try:
                from ccbt.interface.widgets.tabbed_interface import (
                    MainTabsContainer,
                )

                main_tabs = self.query_one(MainTabsContainer, can_focus=False)  # type: ignore[attr-defined]
                if main_tabs:
                    # Post message to main tabs so it can handle its own refresh
                    main_tabs.post_message(message)  # type: ignore[attr-defined]
            except Exception:
                pass  # Main tabs may not be mounted yet

            # Refresh graphs section if it exists
            if self.graphs_section:
                try:
                    self.graphs_section.post_message(message)  # type: ignore[attr-defined]
                except Exception:
                    pass

            # Trigger a refresh of visible widgets
            # Widgets that handle the message will update themselves
            # For widgets that don't handle it, we can trigger a general refresh
            self.call_later(self._refresh_translated_widgets)  # type: ignore[attr-defined]

        except Exception as e:
            logger.debug("Error handling language change: %s", e)

    def _refresh_translated_widgets(self) -> None:  # pragma: no cover
        """Refresh widgets that use translations but don't handle language change events."""
        try:
            # Refresh status bar if it exists
            if self.statusbar:
                # Status bar content is usually dynamic, so it will update on next poll
                pass

            # Refresh logs if needed (usually dynamic)
            if self.logs:
                pass

            # Force a refresh of the app to update any remaining widgets
            # This is a fallback for widgets that don't handle the message
            self.refresh(layout=False)  # type: ignore[attr-defined]

        except Exception as e:
            logger.debug("Error refreshing translated widgets: %s", e)

    def _apply_poll_results(
        self,
        stats: dict[str, Any],
        all_status: dict[str, dict[str, Any]],
    ) -> None:  # pragma: no cover
        """Push daemon stats/torrents into App reactives and fan out to widgets."""
        self._ipc_reachable = True
        self._last_status = dict(all_status)
        torrents_list = list(all_status.values())
        rate_samples = getattr(self, "rate_samples", None) or []
        if isinstance(stats, dict):
            stats = _enrich_global_stats_from_samples(
                stats,
                torrents_list,
                rate_samples if isinstance(rate_samples, list) else None,
            )

        with contextlib.suppress(Exception):
            self.global_stats = stats
        with contextlib.suppress(Exception):
            self.watch_global_stats(stats)

        with contextlib.suppress(Exception):
            self.torrents_data = torrents_list
        with contextlib.suppress(Exception):
            self.watch_torrents_data(torrents_list)

        with contextlib.suppress(Exception):
            fan_out_app_reactives(self)
        with contextlib.suppress(Exception):
            self._wire_reactive_bindings()

    async def _hydrate_from_daemon_once(self) -> bool:  # pragma: no cover
        """Blocking first-paint hydration (not subject to @work poll cancellation)."""
        if not self._data_provider:
            return False

        stats: Optional[dict[str, Any]] = None
        torrents_list: list[dict[str, Any]] = []

        if hasattr(self._data_provider, "get_ui_snapshot"):
            try:
                snapshot = await asyncio.wait_for(
                    self._data_provider.get_ui_snapshot(),
                    timeout=25.0,
                )
                if isinstance(snapshot, dict):
                    stats = snapshot.get("global_stats") or {}
                    torrents_list = list(snapshot.get("torrents") or [])
                    if torrents_list and hasattr(self._data_provider, "seed_cache"):
                        self._data_provider.seed_cache("torrent_list", torrents_list)
                    rate_samples = snapshot.get("rate_samples") or []
                    if rate_samples and hasattr(self._data_provider, "seed_cache"):
                        self._data_provider.seed_cache("rate_samples_120", rate_samples)
                    if not self._set_reactive("rate_samples", rate_samples):
                        self.watch_rate_samples(rate_samples)
                    self._apply_snapshot_aux_metrics(snapshot)
            except Exception as exc:
                logger.debug("Initial hydration snapshot failed: %s", exc)

        if not torrents_list:
            try:
                torrents_list = await asyncio.wait_for(
                    self._data_provider.list_torrents(),
                    timeout=25.0,
                )
            except Exception as exc:
                logger.debug("Initial hydration list_torrents failed: %s", exc)
                torrents_list = []

        if stats is None:
            stats = (
                _derive_global_stats_from_torrents(torrents_list)
                if torrents_list
                else {}
            )

        all_status = {
            (t.get("info_hash") or t.get("info_hash_hex", "")): {
                **t,
                "_stale": False,
            }
            for t in torrents_list
            if isinstance(t, dict) and (t.get("info_hash") or t.get("info_hash_hex"))
        }

        self._apply_poll_results(stats, all_status)
        if self._splash_manager and not self._splash_ended:
            self._end_splash()
        if torrents_list:
            logger.info(
                "Dashboard hydrated: %d torrent(s), download_rate=%.0f",
                len(all_status),
                float(stats.get("download_rate", 0.0) or 0.0),
            )
            return True

        logger.debug("Dashboard hydrated global stats only (no torrents yet)")
        return False

    def _apply_filter_and_update(self) -> None:  # pragma: no cover
        # UI helper method - requires widget tree to test properly
        # Note: Update new tabbed interface screens instead of legacy widget
        torrents_override = list((getattr(self, "_last_status", None) or {}).values())

        def _schedule_screen_refresh(
            screen: Any, override: list[dict[str, Any]]
        ) -> None:
            if hasattr(screen, "_paint_torrent_list"):
                with contextlib.suppress(Exception):
                    screen._paint_torrent_list(override)  # type: ignore[attr-defined]
            if hasattr(screen, "_schedule_refresh_torrents"):
                screen._schedule_refresh_torrents(override)  # type: ignore[attr-defined]
                return
            if not hasattr(screen, "refresh_torrents"):
                return
            schedule_widget_worker(
                screen,
                screen.refresh_torrents(torrents_override=override),
                group=f"{type(screen).__name__}_torrents",
                exclusive=False,
            )

        try:
            from ccbt.interface.screens.torrents_tab import (
                FilteredTorrentsScreen,
                GlobalTorrentsScreen,
            )

            for global_screen in self.query(GlobalTorrentsScreen):  # type: ignore[attr-defined]
                _schedule_screen_refresh(global_screen, torrents_override)

            for filtered_screen in self.query(FilteredTorrentsScreen):  # type: ignore[attr-defined]
                _schedule_screen_refresh(filtered_screen, torrents_override)
        except Exception:
            pass

    async def _run_command(self, cmdline: str) -> None:  # pragma: no cover
        # Command handler - requires widget tree and UI context
        parts = cmdline.split()
        if not parts:
            return
        cmd = parts[0].lower()
        ih: Optional[str] = None
        if getattr(self, "torrents", None) is not None:
            with contextlib.suppress(Exception):
                ih = self._get_selected_info_hash()  # type: ignore[union-attr]
        if not ih:
            try:
                from ccbt.interface.widgets.tabbed_interface import MainTabsContainer

                main_tabs = self.query_one(MainTabsContainer, can_focus=False)  # type: ignore[attr-defined]
                ih = getattr(main_tabs, "_selected_torrent_hash", None)
            except Exception:
                ih = None

        # Check if this is a Click command group (e.g., "xet", "ipfs", "ssl", "proxy", etc.)
        click_command_groups = [
            "xet",
            "ipfs",
            "ssl",
            "proxy",
            "scrape",
            "nat",
            "utp",
            "config",
            "queue",
            "files",
            "filter",
            "resume-tools",
            "checkpoints",
        ]

        if cmd in click_command_groups:
            # This is a Click command group, use execute_click_command
            command_path = " ".join(parts)  # Full command path (e.g., "xet status")
            (
                success,
                message,
                result,
            ) = await self._command_executor.execute_click_command(command_path)

            if success:
                # Display success message
                if message:
                    try:
                        from io import StringIO

                        from rich.console import Console

                        console = Console(file=StringIO(), width=120)
                        console.print(message)
                        formatted = console.file.getvalue()  # type: ignore[attr-defined]
                        self.statusbar.update(
                            Panel(
                                formatted
                                or _("Command '{cmd}' executed successfully").format(
                                    cmd=cmd
                                ),
                                title=_("Success"),
                                border_style="green",
                            )
                        )
                        self._log_write(f"Command '{cmd}' executed: {message}")
                    except Exception:
                        # Fallback to simple text
                        self.statusbar.update(
                            Panel(
                                message
                                or _("Command '{cmd}' executed successfully").format(
                                    cmd=cmd
                                ),
                                title=_("Success"),
                                border_style="green",
                            )
                        )
                        self._log_write(f"Command '{cmd}' executed")
                else:
                    self._log_write(f"Command '{cmd}' executed successfully")
            else:
                # Display error message
                self.statusbar.update(
                    Panel(
                        message or _("Command '{cmd}' failed").format(cmd=cmd),
                        title=_("Error"),
                        border_style="red",
                    )
                )
                self._log_write(f"Command '{cmd}' error: {message}")
            return

        # Check if this is a CLI command that should be handled by CommandExecutor
        available_commands = self._command_executor.get_available_commands()
        if cmd in available_commands:
            # Use CommandExecutor for CLI commands
            args = parts[1:] if len(parts) > 1 else []
            success, message, _result = await self._command_executor.execute_command(
                cmd, args, current_info_hash=ih
            )

            if success:
                # Display success message
                if message:
                    # Try to parse Rich renderables from message
                    try:
                        from io import StringIO

                        from rich.console import Console

                        console = Console(file=StringIO(), width=120)
                        console.print(message)
                        formatted = console.file.getvalue()  # type: ignore[attr-defined]
                        self.statusbar.update(
                            Panel(
                                formatted
                                or _("Command '{cmd}' executed successfully").format(
                                    cmd=cmd
                                ),
                                title=_("Success"),
                                border_style="green",
                            )
                        )
                        self._log_write(f"Command '{cmd}' executed: {message}")
                    except Exception:
                        # Fallback to simple text
                        self.statusbar.update(
                            Panel(
                                message
                                or _("Command '{cmd}' executed successfully").format(
                                    cmd=cmd
                                ),
                                title=_("Success"),
                                border_style="green",
                            )
                        )
                        self._log_write(f"Command '{cmd}' executed")
                else:
                    self._log_write(f"Command '{cmd}' executed successfully")
            else:
                # Display error message
                self.statusbar.update(
                    Panel(
                        message or _("Command '{cmd}' failed").format(cmd=cmd),
                        title=_("Error"),
                        border_style="red",
                    )
                )
                self._log_write(f"Command '{cmd}' error: {message}")
            return

        # Legacy command handlers (for backward compatibility)
        # CRITICAL: All commands must use CommandExecutor
        try:
            if cmd == "pause" and ih:
                result = await self._command_executor.execute_command(
                    "torrent.pause", info_hash=ih
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Paused {ih}")
                else:
                    self._log_write(f"Failed to pause {ih}")
            elif cmd == "resume" and ih:
                result = await self._command_executor.execute_command(
                    "torrent.resume", info_hash=ih
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Resumed {ih}")
                else:
                    self._log_write(f"Failed to resume {ih}")
            elif cmd == "remove" and ih:
                result = await self._command_executor.execute_command(
                    "torrent.remove", info_hash=ih
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Removed {ih}")
                else:
                    self._log_write(f"Failed to remove {ih}")
            elif cmd == "announce" and ih:
                result = await self._command_executor.execute_command(
                    "torrent.force_announce", info_hash=ih
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Announce sent {ih}")
                else:
                    self._log_write(f"Failed to announce {ih}")
            elif cmd == "scrape" and ih:
                result = await self._command_executor.execute_command(
                    "scrape.torrent", info_hash=ih, force=True
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Scrape requested {ih}")
                else:
                    self._log_write(f"Failed to scrape {ih}")
            elif cmd == "pex" and ih:
                # CRITICAL: Use executor for all write operations
                # Note: PEX refresh may not have executor command yet, but try executor first
                result = await self._command_executor.execute_command(
                    "torrent.refresh_pex",
                    info_hash=ih,
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"PEX refresh {ih}")
                else:
                    # Fallback: executor command may not exist yet
                    self._log_write(
                        f"PEX refresh not yet available via executor for {ih}"
                    )
            elif cmd == "rehash" and ih:
                # CRITICAL: Use executor for all write operations
                result = await self._command_executor.execute_command(
                    "torrent.rehash",
                    info_hash=ih,
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Rehash {ih}")
                else:
                    error_msg = (
                        result.error
                        if result and hasattr(result, "error")
                        else "Unknown error"
                    )
                    self._log_write(f"Failed to rehash: {error_msg}")
            elif cmd == "limit" and ih and len(parts) >= 3:
                result = await self._command_executor.execute_command(
                    "torrent.set_rate_limits",
                    info_hash=ih,
                    download_kib=int(parts[1]),
                    upload_kib=int(parts[2]),
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Set limits {parts[1]}/{parts[2]} KiB/s for {ih}")
                else:
                    self._log_write(f"Failed to set limits for {ih}")
            elif cmd == "backup" and ih and len(parts) >= 2:
                from pathlib import Path

                # CRITICAL: Use executor for all write operations
                # Note: Checkpoint backup may not have executor command yet, but try executor first
                result = await self._command_executor.execute_command(
                    "checkpoint.backup",
                    info_hash=ih,
                    backup_path=str(Path(parts[1])),
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Backup checkpoint to {parts[1]} for {ih}")
                else:
                    # Fallback: executor command may not exist yet
                    self._log_write(
                        f"Checkpoint backup not yet available via executor for {ih}"
                    )
            elif cmd == "restore" and len(parts) >= 2:
                # CRITICAL: Use executor for all write operations
                from pathlib import Path

                result = await self._command_executor.execute_command(
                    "checkpoint.restore",
                    backup_path=str(Path(parts[1])),
                )
                if result and hasattr(result, "success") and result.success:
                    self._log_write(f"Restored checkpoint from {parts[1]}")
                else:
                    error_msg = (
                        result.error
                        if result and hasattr(result, "error")
                        else "Unknown error"
                    )
                    self._log_write(f"Failed to restore checkpoint: {error_msg}")
            else:
                self.statusbar.update(
                    Panel(
                        f"Unknown command: {cmd}. Type 'help' for available commands.",
                        title="Error",
                        border_style="yellow",
                    )
                )
                self._log_write(f"Unknown command: {cmd}")
        except Exception as e:
            self.statusbar.update(
                Panel(
                    f"Command error: {e}",
                    title="Error",
                    border_style="red",
                )
            )
            self._log_write(f"Command error: {e}")

    async def _quick_add_torrent(self) -> None:  # pragma: no cover
        # UI interaction method - requires Textual Input widget and mount context
        """Quick add torrent with default settings."""
        # Use simple input dialog for quick add
        from ccbt.interface.screens.dialogs import QuickAddTorrentScreen

        screen = QuickAddTorrentScreen(self.session, self)

        # Note: Use push_screen (non-blocking) to avoid recursion errors
        # The screen will handle the torrent addition and dismiss with info_hash
        # We'll handle the refresh via WebSocket events and a message handler
        await self.push_screen(screen)  # type: ignore[attr-defined]

        # Note: The QuickAddTorrentScreen will add the torrent via command executor
        # and the TORRENT_ADDED event callback we registered will handle refreshing the UI
        # We also have a message handler below to catch the dismiss result for immediate refresh

    async def _advanced_add_torrent(self) -> None:  # pragma: no cover
        # UI interaction method - requires Textual Input widget and mount context
        """Advanced add torrent with configuration options."""
        # Use the comprehensive AddTorrentScreen for advanced options
        screen = AddTorrentScreen(self.session, self)
        await self.push_screen(screen)  # type: ignore[attr-defined]

    async def _browse_add_torrent(self) -> None:  # pragma: no cover
        # File browser UI - requires DataTable widget and mount context
        """Browse for torrent file."""
        try:
            current_dir = Path.cwd()

            # Create a simple file browser using DataTable
            browser_table = DataTable(zebra_stripes=True, id="file_browser")
            browser_table.add_columns("Name", "Type", "Size")

            # Add parent directory entry
            browser_table.add_row("..", "Directory", "", key="..")

            # List directory contents
            try:
                for item in sorted(current_dir.iterdir()):
                    if item.is_dir():
                        browser_table.add_row(item.name, "Directory", "", key=str(item))
                    elif item.suffix.lower() == ".torrent":
                        size = item.stat().st_size
                        size_str = (
                            f"{size:,} bytes"
                            if size < 1024
                            else f"{size / 1024:.1f} KB"
                        )
                        browser_table.add_row(
                            item.name,
                            "Torrent",
                            size_str,
                            key=str(item),
                        )
            except PermissionError:
                browser_table.add_row("Permission denied", "Error", "", key="error")

            # Mount the browser
            self.mount(browser_table)
            browser_table.focus()

            # Store current directory for navigation
            self._browser_current_dir = current_dir  # type: ignore[attr-defined]

        except Exception as e:
            # Fallback to text input
            input_widget = Input(
                placeholder=f"Enter torrent file path (browse failed: {e})",
                id="add_torrent_browse",
            )
            self.mount(input_widget)
            input_widget.focus()

    async def _apply_torrent_options(
        self, options: dict[str, Any]
    ) -> None:  # pragma: no cover
        """Apply torrent-specific options to session config (matching CLI behavior).

        This applies the same overrides that the CLI uses via _apply_cli_overrides,
        ensuring the terminal dashboard matches CLI behavior.
        """
        try:
            # Import CLI override functions (may fail if circular import)
            from ccbt.cli.main import _apply_cli_overrides

            # Apply CLI overrides to config via executor
            # This matches the CLI behavior exactly
            # CRITICAL: Get config via executor instead of direct session access
            try:
                config_result = await self._command_executor.execute_command(
                    "config.get"
                )
                if (
                    config_result
                    and hasattr(config_result, "data")
                    and isinstance(config_result.data, dict)
                ):
                    config_dict = config_result.data.get("config", {})
                    # Create a temporary config manager for applying overrides
                    from ccbt.config.config import ConfigManager
                    from ccbt.config.config_templates import ConfigTemplates

                    config_manager = ConfigManager(
                        ConfigTemplates.create_default_config()
                    )
                    config_manager.config = config_manager.config.model_validate(
                        config_dict
                    )
                    _apply_cli_overrides(config_manager, options)
                    # Update config via executor
                    await self._command_executor.execute_command(
                        "config.update",
                        config_dict=config_manager.config.model_dump(mode="json"),
                    )
            except Exception as e:
                logger.debug(f"Could not apply CLI overrides via executor: {e}")
                # Fallback to manual application
                self._apply_torrent_options_manual(options)
        except (ImportError, AttributeError) as e:
            # If import fails (circular dependency or module not available),
            # apply options manually to match CLI behavior
            logger.debug(
                "Could not import CLI override functions, applying options manually: %s",
                e,
            )
            self._apply_torrent_options_manual(options)

        # Also apply per-torrent specific options that don't go through config
        # (These are handled separately after torrent is added)

    def _apply_torrent_options_manual(
        self, options: dict[str, Any]
    ) -> None:  # pragma: no cover
        """Manually apply torrent options when CLI imports are not available."""
        # CRITICAL: Get config via get_config() instead of direct session access
        from ccbt.config.config import get_config

        cfg = get_config()

        # Apply output directory (set in config for future torrents)
        # Note: Per-torrent output_dir requires session manager changes
        if options.get("output"):
            try:
                cfg.disk.download_path = str(options["output"])  # type: ignore[attr-defined]
            except Exception:
                pass  # download_path may not be settable

        # Apply Xet options
        if options.get("enable_xet"):
            cfg.disk.xet_enabled = True
        if options.get("xet_deduplication_enabled") is not None:
            cfg.disk.xet_deduplication_enabled = bool(
                options["xet_deduplication_enabled"]
            )
        if options.get("xet_use_p2p_cas") is not None:
            cfg.disk.xet_use_p2p_cas = bool(options["xet_use_p2p_cas"])
        if options.get("xet_compression_enabled") is not None:
            cfg.disk.xet_compression_enabled = bool(options["xet_compression_enabled"])

        # Apply IPFS options
        if options.get("enable_ipfs"):
            cfg.ipfs.enable_ipfs = True
        if options.get("ipfs_pin") is not None:
            cfg.ipfs.enable_pinning = bool(options["ipfs_pin"])

        # Apply uTP options
        if options.get("enable_utp"):
            cfg.network.enable_utp = True

        # Apply NAT options
        if options.get("enable_nat_pmp"):
            cfg.nat.enable_nat_pmp = True
        if options.get("enable_upnp"):
            cfg.nat.enable_upnp = True
        if options.get("auto_map_ports") is not None:
            cfg.nat.auto_map_ports = bool(options["auto_map_ports"])

        # Apply io_uring option
        if options.get("enable_io_uring"):
            try:
                cfg.disk.enable_io_uring = True  # type: ignore[attr-defined]
            except Exception:
                pass  # io_uring may not be available on this platform
        if options.get("disable_io_uring"):
            try:
                cfg.disk.enable_io_uring = False  # type: ignore[attr-defined]
            except Exception:
                pass

    async def _process_add_torrent(  # pragma: no cover
        self,
        path_or_magnet: str,
        options: dict[str, Any],
    ) -> None:
        """Process torrent addition with UI/UX features while using CLI executor commands.

        UI Features:
        - Checkpoint resume detection and user prompts
        - Private torrent warnings
        - File selection dialog for multi-file torrents
        - Status updates and progress messages

        All actual operations use CLI executor commands to match CLI behavior exactly.
        """
        # Basic validation
        if not path_or_magnet or not path_or_magnet.strip():
            self._log_write(
                f"{style_policy.markup('Error: Empty torrent path or magnet link', style_policy.ERROR_STYLE)}"
            )
            self.statusbar.update(
                Panel(
                    style_policy.markup(
                        "No torrent path or magnet link provided",
                        style_policy.ERROR_STYLE,
                    ),
                    title="Error",
                    border_style=style_policy.ERROR_STYLE,
                )
            )
            return

        path_or_magnet = path_or_magnet.strip()
        # Strip quotes from path (Windows paths may have quotes from copy/paste)
        if path_or_magnet and not path_or_magnet.startswith("magnet:"):
            path_or_magnet = path_or_magnet.strip('"').strip("'")

        # Log the addition attempt
        self._log_write(f"Adding input: {path_or_magnet[:50]}...")

        # Multi-protocol intake: handle IPFS URIs/CIDs and XET .tonic / tonic?: links directly
        from ccbt.storage.ipfs_store import looks_like_ipfs_input

        if options.get("enable_ipfs") and self._command_executor:
            await self._command_executor.execute_command(
                "ipfs.enable", probe_daemon=True
            )

        if self._command_executor and looks_like_ipfs_input(path_or_magnet):
            out_dir = options.get("output")
            res = await self._command_executor.execute_command(
                "ipfs.get",
                cid=path_or_magnet,
                output_path=str(out_dir) if out_dir else None,
            )
            if res and res.success:
                cid = (res.data or {}).get("cid", path_or_magnet)
                if options.get("ipfs_pin"):
                    await self._command_executor.execute_command("ipfs.pin", cid=cid)
                if self._data_provider and hasattr(
                    self._data_provider, "invalidate_cache"
                ):
                    self._data_provider.invalidate_cache("ipfs_status")
                    self._data_provider.invalidate_cache("ipfs_content")
                self._log_write(
                    style_policy.markup(
                        f"Retrieved IPFS content {cid}",
                        style_policy.SUCCESS_STYLE,
                    )
                )
            else:
                self._log_write(
                    style_policy.markup(
                        f"Failed to retrieve IPFS content: {getattr(res, 'error', 'unknown')}",
                        style_policy.ERROR_STYLE,
                    )
                )
            return

        if self._command_executor and (
            path_or_magnet.startswith("tonic?:")
            or path_or_magnet.lower().endswith(".tonic")
        ):
            xet_kwargs: dict[str, Any] = {}
            out_dir = options.get("output")
            if path_or_magnet.startswith("tonic?:"):
                xet_kwargs["tonic_link"] = path_or_magnet
                xet_kwargs["folder_path"] = (
                    str(out_dir)
                    if out_dir
                    else str(Path("downloads") / "xet_workspace")
                )
            else:
                xet_kwargs["tonic_file"] = path_or_magnet
                xet_kwargs["folder_path"] = (
                    str(out_dir)
                    if out_dir
                    else str(Path(path_or_magnet).with_suffix(""))
                )
            res = await self._command_executor.execute_command(
                "xet.add_xet_folder", **xet_kwargs
            )
            if res and res.success:
                if self._data_provider and hasattr(
                    self._data_provider, "invalidate_cache"
                ):
                    self._data_provider.invalidate_cache("xet_folders")
                self._log_write(
                    style_policy.markup(
                        f"Added XET workspace {(res.data or {}).get('folder_key', '')}",
                        style_policy.SUCCESS_STYLE,
                    )
                )
            else:
                self._log_write(
                    style_policy.markup(
                        f"Failed to add XET workspace: {getattr(res, 'error', 'unknown')}",
                        style_policy.ERROR_STYLE,
                    )
                )
            return

        # UI FEATURE: Check for checkpoint if resume not explicitly set
        # SKIP for magnet links - they can't be parsed as files
        resume = options.get("resume", False)
        is_magnet = path_or_magnet.startswith("magnet:")

        if not resume and not is_magnet:
            try:
                # Get config to check if checkpoint is enabled
                config_result = await self._command_executor.execute_command(
                    "config.get"
                )
                checkpoint_enabled = False
                if (
                    config_result
                    and hasattr(config_result, "data")
                    and isinstance(config_result.data, dict)
                ):
                    config_dict = config_result.data.get("config", {})
                    disk_config = config_dict.get("disk", {})
                    checkpoint_enabled = disk_config.get("checkpoint_enabled", False)

                if checkpoint_enabled:
                    # Try to detect checkpoint before adding torrent (UI feature)
                    try:
                        from ccbt.config.config import get_config
                        from ccbt.core.torrent import TorrentParser
                        from ccbt.storage.checkpoint import CheckpointManager

                        loop = asyncio.get_event_loop()
                        parser = TorrentParser()
                        torrent_data = await loop.run_in_executor(
                            None, parser.parse, Path(path_or_magnet)
                        )
                        if torrent_data:
                            info_hash = (
                                torrent_data.get("info_hash")
                                if isinstance(torrent_data, dict)
                                else getattr(torrent_data, "info_hash", None)
                            )
                            if info_hash:
                                if isinstance(info_hash, str):
                                    info_hash_bytes = bytes.fromhex(info_hash)
                                else:
                                    info_hash_bytes = info_hash

                                # Check for checkpoint
                                config = get_config()
                                checkpoint_manager = CheckpointManager(config.disk)
                                try:
                                    checkpoint = await asyncio.wait_for(
                                        checkpoint_manager.load_checkpoint(
                                            info_hash_bytes
                                        ),
                                        timeout=10.0,  # Increased from 5.0 for better reliability,  # Reduced timeout
                                    )
                                except asyncio.TimeoutError:
                                    checkpoint = None

                                if checkpoint:
                                    # UI: Show checkpoint info and prompt user
                                    verified = len(
                                        getattr(checkpoint, "verified_pieces", [])
                                    )
                                    total = getattr(checkpoint, "total_pieces", 0)
                                    torrent_name = getattr(
                                        checkpoint, "torrent_name", "Unknown"
                                    )
                                    progress_pct = (
                                        (verified / total * 100) if total > 0 else 0
                                    )

                                    checkpoint_msg = (
                                        f"Found checkpoint for: {torrent_name}\n"
                                        f"Progress: {verified}/{total} pieces ({progress_pct:.1f}%)\n"
                                        f"Press 'y' to RESUME or 'n' to START FRESH (auto-resuming in 5s...)"
                                    )
                                    self.statusbar.update(
                                        Panel(
                                            checkpoint_msg,
                                            title="⚠️ Checkpoint Found - Action Required",
                                            border_style="yellow",
                                        )
                                    )
                                    self._log_write(
                                        f"⚠️ Checkpoint found for {torrent_name}: {verified}/{total} pieces ({progress_pct:.1f}%)"
                                    )
                                    self._log_write(
                                        "Press 'y' to resume or 'n' to start fresh (will auto-resume in 5 seconds)"
                                    )

                                    # Store checkpoint info for user confirmation
                                    self._pending_checkpoint_resume = info_hash_bytes  # type: ignore[attr-defined]
                                    self._pending_checkpoint_path = path_or_magnet  # type: ignore[attr-defined]
                                    self._pending_checkpoint_options = options.copy()  # type: ignore[attr-defined]

                                    # Auto-resume after 5 seconds if no user input
                                    # Note: Use create_task to avoid blocking
                                    async def auto_resume_after_timeout():
                                        try:
                                            await asyncio.sleep(5.0)
                                            if (
                                                getattr(
                                                    self,
                                                    "_pending_checkpoint_resume",
                                                    None,
                                                )
                                                == info_hash_bytes
                                            ):
                                                self._log_write(
                                                    "Auto-resuming from checkpoint (no user response)"
                                                )
                                                options["resume"] = True
                                                self._pending_checkpoint_resume = None  # type: ignore[attr-defined]
                                                self._pending_checkpoint_path = None  # type: ignore[attr-defined]
                                                self._pending_checkpoint_options = None  # type: ignore[attr-defined]
                                                # Note: Use create_task to avoid blocking UI
                                                asyncio.create_task(
                                                    self._process_add_torrent(
                                                        path_or_magnet, options
                                                    )
                                                )
                                        except Exception as e:
                                            logger.error(
                                                "Error in auto-resume timeout: %s",
                                                e,
                                                exc_info=True,
                                            )

                                    asyncio.create_task(auto_resume_after_timeout())
                                    return
                    except Exception as e:
                        logger.debug("Checkpoint check failed: %s", e)
            except Exception as e:
                logger.debug("Error checking checkpoint: %s", e)

        # UI FEATURE: Check for private torrent warning (before adding)
        # SKIP for magnet links - they can't be parsed as files
        is_private = False
        if not is_magnet:
            try:
                from ccbt.core.torrent import TorrentParser

                loop = asyncio.get_event_loop()
                parser = TorrentParser()
                torrent_data = await loop.run_in_executor(
                    None, parser.parse, Path(path_or_magnet)
                )
                if torrent_data:
                    is_private = (
                        torrent_data.get("is_private", False)
                        if isinstance(torrent_data, dict)
                        else getattr(torrent_data, "is_private", False)
                    )
            except Exception:
                pass

        if is_private:
            self.statusbar.update(
                Panel(
                    "⚠ Warning: Private torrent detected (BEP 27)\n"
                    "DHT, PEX, and LSD are disabled for this torrent.\n"
                    "Only tracker-provided peers will be used.",
                    title="Private Torrent",
                    border_style="yellow",
                )
            )
            self._log_write("Private torrent detected (BEP 27)")

        # Show progress message
        self.statusbar.update(
            Panel(
                "Adding torrent... This may take a moment for large torrents.",
                title="Adding Torrent",
                border_style="blue",
            )
        )

        # CRITICAL: Use executor command exactly like CLI does
        # All actual operations go through executor - no direct session access
        # Note: Ensure command executor is available
        if not hasattr(self, "_command_executor") or not self._command_executor:
            error_msg = "Command executor not available. Cannot add torrent."
            self._log_write(
                f"{style_policy.markup(f'Error: {error_msg}', style_policy.ERROR_STYLE)}"
            )
            self.statusbar.update(
                Panel(
                    style_policy.markup(error_msg, style_policy.ERROR_STYLE),
                    title="Error",
                    border_style=style_policy.ERROR_STYLE,
                )
            )
            logger.error("_process_add_torrent: Command executor not available")
            return

        try:
            output_dir = options.get("output")
            if output_dir:
                self._log_write(f"Using output directory: {output_dir}")

            # Use timeout similar to CLI (120s for magnets, 60s for files)
            timeout_seconds = 120.0 if path_or_magnet.startswith("magnet:") else 60.0

            # CRITICAL: Use executor command - matches CLI behavior exactly
            # Note: Wrap in try-except to handle timeout and other errors gracefully
            try:
                result = await asyncio.wait_for(
                    self._command_executor.execute_command(
                        "torrent.add",
                        path_or_magnet=path_or_magnet,
                        resume=resume,
                        output_dir=output_dir,
                    ),
                    timeout=timeout_seconds,
                )
            except asyncio.TimeoutError:
                error_msg = f"Timeout adding torrent (exceeded {timeout_seconds}s). The torrent may be very large or the connection may be slow."
                self._log_write(
                    f"{style_policy.markup(f'Error: {error_msg}', style_policy.ERROR_STYLE)}"
                )
                self.statusbar.update(
                    Panel(
                        style_policy.markup(error_msg, style_policy.ERROR_STYLE),
                        title="Timeout Error",
                        border_style=style_policy.ERROR_STYLE,
                    )
                )
                logger.error("_process_add_torrent: Timeout adding torrent")
                return
            except Exception as e:
                error_msg = f"Error executing torrent.add command: {e!s}"
                self._log_write(
                    f"{style_policy.markup(f'Error: {error_msg}', style_policy.ERROR_STYLE)}"
                )
                self.statusbar.update(
                    Panel(
                        style_policy.markup(error_msg, style_policy.ERROR_STYLE),
                        title="Command Error",
                        border_style=style_policy.ERROR_STYLE,
                    )
                )
                logger.error(
                    "_process_add_torrent: Error executing command", exc_info=True
                )
                return

            # Extract info_hash from result
            if result and hasattr(result, "data"):
                if isinstance(result.data, dict):
                    info_hash = result.data.get("info_hash", "")
                else:
                    info_hash = str(result.data) if result.data else ""
            elif result and hasattr(result, "success") and result.success:
                info_hash = getattr(result, "info_hash", None) or ""
            else:
                error_msg = (
                    result.error
                    if result and hasattr(result, "error")
                    else "Unknown error"
                )
                raise ValueError(f"Failed to add torrent: {error_msg}")

            if not info_hash:
                raise ValueError("Failed to add torrent: No info_hash returned")

            # Success - show message
            self.statusbar.update(
                Panel(
                    f"Successfully added torrent: {info_hash[:12]}...\n"
                    f"Status: Download starting...",
                    title="Success",
                    border_style="green",
                ),
            )
            self._log_write(f"✓ Successfully added torrent: {path_or_magnet}")

            # CRITICAL: Force immediate announce to start download (like CLI does)
            try:
                await self._command_executor.execute_command(
                    "torrent.force_announce",
                    info_hash=info_hash,
                )
                self._log_write("✓ Triggered immediate tracker announce")
            except Exception as e:
                logger.debug("Error forcing announce: %s", e)

            # UI FEATURE: Enhanced download flow
            # For magnet links, show metadata loading screen and then file selection
            if is_magnet:
                # Invalidate file-list cache so first get_torrent_files after metadata is fresh
                if hasattr(self._data_provider, "invalidate_cache"):
                    self._data_provider.invalidate_cache(f"torrent_files_{info_hash}")
                # Show metadata loading screen (non-blocking with continue option)
                from ccbt.interface.screens.dialogs import MetadataLoadingScreen

                result = await self.push_screen_wait(  # type: ignore[attr-defined]
                    MetadataLoadingScreen(
                        info_hash,
                        self.session,
                        self,
                    )
                )
                # Handle result: if user clicked continue with all_files, select all files
                if (
                    result
                    and isinstance(result, dict)
                    and result.get("continue")
                    and result.get("all_files")
                ):
                    try:
                        files = await self._data_provider.get_torrent_files(info_hash)
                        if files:
                            file_indices = [
                                f.get("index")
                                for f in files
                                if f.get("index") is not None
                            ]
                            if file_indices:
                                await self._command_executor.execute_command(
                                    "file.select",
                                    info_hash=info_hash,
                                    file_indices=file_indices,
                                )
                    except Exception as e:
                        logger.debug("Error selecting all files: %s", e)
                # Note: After metadata loading screen, try to show file selection dialog
                # if metadata is now available and torrent has multiple files
                try:
                    from ccbt.interface.screens.dialogs import LoadingFileListScreen

                    files_result = await self.push_screen_wait(  # type: ignore[attr-defined]
                        LoadingFileListScreen(self, info_hash),
                    )
                    files = files_result if isinstance(files_result, list) else []
                    # Only show dialog if torrent has multiple files
                    if len(files) > 1:
                        from ccbt.interface.screens.file_selection_dialog import (
                            FileSelectionDialog,
                        )

                        dialog = FileSelectionDialog(files)
                        selected_indices = await self.app.push_screen_wait(dialog)  # type: ignore[attr-defined]

                        if selected_indices is not None:
                            # Deselect all files first
                            all_indices = [
                                f.get("index", idx) for idx, f in enumerate(files)
                            ]
                            await self._command_executor.execute_command(
                                "file.deselect",
                                info_hash=info_hash,
                                file_indices=all_indices,
                            )

                            # Then select the chosen files
                            if selected_indices:
                                await self._command_executor.execute_command(
                                    "file.select",
                                    info_hash=info_hash,
                                    file_indices=selected_indices,
                                )
                                self._log_write(
                                    f"Selected {len(selected_indices)} file(s) for download"
                                )
                            else:
                                self._log_write("No files selected for download")
                    elif not files or len(files) <= 1:
                        # File list empty or single file - show dialog in background when metadata is ready
                        logger.debug(
                            "File list not ready or single file, will show file selection dialog when available"
                        )

                        async def try_file_selection_later():
                            """Try to show file selection dialog after metadata is available."""
                            if hasattr(self._data_provider, "invalidate_cache"):
                                self._data_provider.invalidate_cache(
                                    f"torrent_files_{info_hash}"
                                )
                            max_wait = 30.0
                            start_time = asyncio.get_event_loop().time()
                            while (
                                asyncio.get_event_loop().time() - start_time
                            ) < max_wait:
                                try:
                                    files = await asyncio.wait_for(
                                        self._data_provider.get_torrent_files(
                                            info_hash
                                        ),
                                        timeout=2.0,
                                    )
                                    if len(files) > 1:
                                        from ccbt.interface.screens.file_selection_dialog import (
                                            FileSelectionDialog,
                                        )

                                        dialog = FileSelectionDialog(files)
                                        selected_indices = (
                                            await self.app.push_screen_wait(dialog)
                                        )  # type: ignore[attr-defined]
                                        if selected_indices is not None:
                                            all_indices = [
                                                f.get("index", idx)
                                                for idx, f in enumerate(files)
                                            ]
                                            await (
                                                self._command_executor.execute_command(
                                                    "file.deselect",
                                                    info_hash=info_hash,
                                                    file_indices=all_indices,
                                                )
                                            )
                                            if selected_indices:
                                                await self._command_executor.execute_command(
                                                    "file.select",
                                                    info_hash=info_hash,
                                                    file_indices=selected_indices,
                                                )
                                                self._log_write(
                                                    f"Selected {len(selected_indices)} file(s) for download"
                                                )
                                            else:
                                                self._log_write(
                                                    "No files selected for download"
                                                )
                                        return
                                except (asyncio.TimeoutError, ValueError, KeyError):
                                    await asyncio.sleep(1.0)
                                except Exception as e:
                                    logger.debug(
                                        "Error in background file selection: %s", e
                                    )
                                    return

                        asyncio.create_task(try_file_selection_later())
                except Exception as e:
                    logger.debug(
                        "Error showing file selection dialog for magnet link: %s", e
                    )
            # For file torrents, wait a moment for torrent to be fully initialized
            else:
                # File torrent - can check files immediately
                await asyncio.sleep(0.5)  # Reduced wait time

                try:
                    files = await asyncio.wait_for(
                        self._data_provider.get_torrent_files(info_hash),
                        timeout=10.0,  # Increased from 5.0 for better reliability,  # Timeout to avoid hanging
                    )

                    # Only show dialog if torrent has multiple files
                    if len(files) > 1:
                        from ccbt.interface.screens.file_selection_dialog import (
                            FileSelectionDialog,
                        )

                        dialog = FileSelectionDialog(files)
                        selected_indices = await self.app.push_screen_wait(dialog)  # type: ignore[attr-defined]

                        if selected_indices is not None:
                            # Deselect all files first
                            all_indices = [
                                f.get("index", idx) for idx, f in enumerate(files)
                            ]
                            await self._command_executor.execute_command(
                                "file.deselect",
                                info_hash=info_hash,
                                file_indices=all_indices,
                            )

                            # Then select the chosen files
                            if selected_indices:
                                await self._command_executor.execute_command(
                                    "file.select",
                                    info_hash=info_hash,
                                    file_indices=selected_indices,
                                )
                                self._log_write(
                                    f"Selected {len(selected_indices)} file(s) for download"
                                )
                            else:
                                self._log_write("No files selected for download")
                except asyncio.TimeoutError:
                    logger.debug(
                        "Timeout getting torrent files for file selection dialog"
                    )
                except Exception as e:
                    logger.debug("Error showing file selection dialog: %s", e)

            # Apply optional post-add configurations via executor (if specified)
            # These match exactly what the CLI does in downloads.py

            # File selection from options
            files_selection = options.get("files_selection")
            if files_selection:
                try:
                    await self._command_executor.execute_command(
                        "file.select",
                        info_hash=info_hash,
                        file_indices=list(files_selection),
                    )
                    self._log_write(f"Selected {len(files_selection)} file(s)")
                except Exception as e:
                    logger.debug("Error applying file selection: %s", e)

            # File priorities
            file_priorities = options.get("file_priorities")
            if file_priorities:
                try:
                    for priority_spec in file_priorities:
                        file_index = priority_spec.get("index")
                        priority = priority_spec.get("priority", "normal")
                        if file_index is not None:
                            await self._command_executor.execute_command(
                                "file.priority",
                                info_hash=info_hash,
                                file_index=file_index,
                                priority=priority,
                            )
                except Exception as e:
                    logger.debug("Error applying file priorities: %s", e)

            # Queue priority
            queue_priority = options.get("queue_priority")
            if queue_priority:
                try:
                    await self._command_executor.execute_command(
                        "queue.add",
                        info_hash=info_hash,
                        priority=queue_priority.lower(),
                    )
                    self._log_write(f"Set queue priority to {queue_priority}")
                except Exception as e:
                    logger.debug("Error setting queue priority: %s", e)

            # Rate limits
            if "download_limit" in options or "upload_limit" in options:
                try:
                    await self._command_executor.execute_command(
                        "torrent.set_rate_limits",
                        info_hash=info_hash,
                        download_kib=options.get("download_limit", 0),
                        upload_kib=options.get("upload_limit", 0),
                    )
                    self._log_write(
                        f"Set rate limits: {options.get('download_limit', 0)}/"
                        f"{options.get('upload_limit', 0)} KiB/s"
                    )
                except Exception as e:
                    logger.debug("Error setting rate limits: %s", e)

        except asyncio.TimeoutError:
            error_msg = (
                f"Timeout adding torrent (operation took longer than {timeout_seconds:.0f} seconds). "
                "The torrent may still be processing in the background."
            )
            logger.error(error_msg)
            self.statusbar.update(
                Panel(
                    style_policy.markup(error_msg, style_policy.WARNING_STYLE),
                    title="Timeout Warning",
                    border_style=style_policy.WARNING_STYLE,
                ),
            )
            self._log_write(
                style_policy.markup(f"Warning: {error_msg}", style_policy.WARNING_STYLE)
            )
            return
        except ValueError as add_error:
            # Handle duplicate torrent/magnet errors gracefully
            error_msg = str(add_error)
            logger.warning(error_msg)
            self.statusbar.update(
                Panel(
                    style_policy.markup(error_msg, style_policy.WARNING_STYLE),
                    title="Error",
                    border_style=style_policy.WARNING_STYLE,
                ),
            )
            self._log_write(
                style_policy.markup(f"Warning: {error_msg}", style_policy.WARNING_STYLE)
            )
            return
        except Exception as add_error:
            # Re-raise to be caught by outer exception handler
            logger.exception("Error adding torrent: %s", add_error)
            self.statusbar.update(
                Panel(
                    style_policy.markup(
                        f"Error adding torrent: {add_error}", style_policy.ERROR_STYLE
                    ),
                    title="Error",
                    border_style=style_policy.ERROR_STYLE,
                ),
            )
            self._log_write(
                style_policy.markup(f"Error: {add_error}", style_policy.ERROR_STYLE)
            )
            raise

    async def _show_completion_dialog(
        self, name: str, info_hash_hex: str
    ) -> None:  # pragma: no cover
        """Show completion dialog for finished torrent.

        Args:
            name: Torrent name
            info_hash_hex: Torrent info hash as hex string
        """
        try:
            from ccbt.interface.screens.base import ConfirmationDialog

            # Create a simple message dialog
            message = f"{style_policy.markup('✓ Download Complete!', style_policy.SUCCESS_STYLE)}\n\n"
            message += f"Torrent: {name}\n"
            message += f"Info Hash: {info_hash_hex[:16]}...\n\n"
            message += "Files have been written to disk and are ready to use."

            # Use a simple notification dialog (non-blocking)
            dialog = ConfirmationDialog(message)
            dialog.title = "Download Complete"

            # Auto-dismiss after 5 seconds
            async def auto_dismiss():
                await asyncio.sleep(5.0)
                try:
                    if hasattr(dialog, "dismiss"):
                        dialog.dismiss(True)  # type: ignore[attr-defined]
                except Exception:
                    pass

            # Show dialog and auto-dismiss
            asyncio.create_task(auto_dismiss())
            await self.push_screen(dialog)  # type: ignore[attr-defined]

            # Also log to logs widget
            if hasattr(self, "logs") and self.logs:
                self._log_write(
                    style_policy.markup(
                        f"✓ Torrent completed: {name}", style_policy.SUCCESS_STYLE
                    )
                )
        except Exception as e:
            logger.warning("Failed to show completion dialog: %s", e, exc_info=True)
            # Fallback: just log to logs widget
            if hasattr(self, "logs") and self.logs:
                self._log_write(
                    style_policy.markup(
                        f"✓ Torrent completed: {name}", style_policy.SUCCESS_STYLE
                    )
                )

    async def _show_advanced_options(
        self, path_or_magnet: str
    ) -> None:  # pragma: no cover
        # UI dialog method - requires Input widget and mount context
        """Show advanced options dialog for torrent addition."""
        # Create a simple options dialog using multiple input prompts
        # For now, we'll use a simple approach with separate prompts

        # Step 2: Output directory
        input_widget = Input(
            placeholder="Output directory (default: .)",
            id="add_torrent_advanced_step2",
            value=".",
        )
        self.mount(input_widget)
        input_widget.focus()

        # Store the torrent path for later use
        self._pending_torrent_path = path_or_magnet  # type: ignore[attr-defined]

    async def _process_advanced_options(
        self, output_dir: str
    ) -> None:  # pragma: no cover
        # UI helper - updates statusbar/logs widgets
        """Process advanced options and add torrent."""
        try:
            path_or_magnet = getattr(self, "_pending_torrent_path", "")
            if not path_or_magnet:
                self.statusbar.update(
                    Panel(
                        "Error: No torrent path found",
                        title="Error",
                        border_style="red",
                    ),
                )
                return

            # For now, use default options except output directory
            options = {
                "output_dir": output_dir,
                "resume": False,
                "download_limit": 0,
                "upload_limit": 0,
            }

            await self._process_add_torrent(path_or_magnet, options)

            # Clean up
            self._pending_torrent_path = None  # type: ignore[attr-defined]

        except Exception as e:
            self.statusbar.update(
                Panel(
                    f"Error processing options: {e}",
                    title="Error",
                    border_style="red",
                ),
            )
            self._log_write(f"Error processing advanced options: {e}")

    async def _handle_file_browser_selection(
        self, selected_key: str
    ) -> None:  # pragma: no cover
        # File browser UI handler - requires widget tree and navigation context
        """Handle file browser selection."""
        try:
            if selected_key == "..":
                # Navigate to parent directory
                current_dir = getattr(self, "_browser_current_dir", Path.cwd())
                parent_dir = current_dir.parent
                if parent_dir != current_dir:  # Not at root
                    await self._navigate_to_directory(parent_dir)
                return

            if selected_key == "error":
                # Permission error, fallback to text input
                self.query_one("#file_browser").display = False
                input_widget = Input(
                    placeholder="Enter torrent file path manually",
                    id="add_torrent_browse",
                )
                self.mount(input_widget)
                input_widget.focus()
                return

            selected_path = Path(selected_key)

            if selected_path.is_dir():
                # Navigate to directory
                await self._navigate_to_directory(selected_path)
            elif selected_path.suffix.lower() == ".torrent":
                # Select torrent file
                self.query_one("#file_browser").display = False
                await self._process_add_torrent(str(selected_path), {})
            else:
                # Not a torrent file, show error
                self.statusbar.update(
                    Panel(
                        f"Selected file is not a torrent: {selected_path.name}",
                        title="Error",
                        border_style="red",
                    ),
                )

        except Exception as e:
            self.statusbar.update(
                Panel(
                    f"Error handling selection: {e}",
                    title="Error",
                    border_style="red",
                ),
            )
            self._log_write(f"Error handling file browser selection: {e}")

    async def _navigate_to_directory(self, new_dir: Path) -> None:  # pragma: no cover
        # File browser navigation - requires DataTable widget and mount context
        """Navigate to a new directory in the file browser."""
        try:
            # Remove old browser
            old_browser = self.query_one("#file_browser")
            if old_browser:
                old_browser.display = False

            # Create new browser for the directory
            browser_table = DataTable(zebra_stripes=True, id="file_browser")
            browser_table.add_columns("Name", "Type", "Size")

            # Add parent directory entry
            browser_table.add_row("..", "Directory", "", key="..")

            # List directory contents
            try:
                for item in sorted(new_dir.iterdir()):
                    if item.is_dir():
                        browser_table.add_row(item.name, "Directory", "", key=str(item))
                    elif item.suffix.lower() == ".torrent":
                        size = item.stat().st_size
                        size_str = (
                            f"{size:,} bytes"
                            if size < 1024
                            else f"{size / 1024:.1f} KB"
                        )
                        browser_table.add_row(
                            item.name,
                            "Torrent",
                            size_str,
                            key=str(item),
                        )
            except PermissionError:
                browser_table.add_row("Permission denied", "Error", "", key="error")

            # Mount the new browser
            self.mount(browser_table)
            browser_table.focus()

            # Update current directory
            self._browser_current_dir = new_dir  # type: ignore[attr-defined]

        except Exception as e:
            self.statusbar.update(
                Panel(
                    f"Error navigating to directory: {e}",
                    title="Error",
                    border_style="red",
                ),
            )

    # Actions
    async def action_pause_torrent(self) -> None:  # pragma: no cover
        """Pause the selected torrent."""
        # Textual action handler - triggered via key bindings, requires full app context
        ih = self._get_selected_info_hash()
        if ih:
            try:
                # CRITICAL: Use CommandExecutor for all write operations
                result = await self._command_executor.execute_command(
                    "torrent.pause", info_hash=ih
                )
                if result and hasattr(result, "success") and result.success:
                    self.statusbar.update(
                        Panel(
                            _("Paused {info_hash}…").format(info_hash=ih[:12]),
                            title=_("Action"),
                        )
                    )
                else:
                    error_msg = (
                        result.error
                        if result and hasattr(result, "error")
                        else _("Unknown error")
                    )
                    self.statusbar.update(
                        Panel(
                            _("Pause failed: {error}").format(error=error_msg),
                            title=_("Action"),
                            border_style="red",
                        ),
                    )
            except Exception as e:
                self.statusbar.update(
                    Panel(
                        _("Pause failed: {error}").format(error=e),
                        title=_("Action"),
                        border_style="red",
                    ),
                )

    async def action_resume_torrent(self) -> None:  # pragma: no cover
        """Resume the selected torrent."""
        # Textual action handler - triggered via key bindings, requires full app context
        ih = self._get_selected_info_hash()
        if ih:
            try:
                # CRITICAL: Use CommandExecutor for all write operations
                result = await self._command_executor.execute_command(
                    "torrent.resume", info_hash=ih
                )
                if result and hasattr(result, "success") and result.success:
                    self.statusbar.update(
                        Panel(
                            _("Resumed {info_hash}…").format(info_hash=ih[:12]),
                            title=_("Action"),
                        )
                    )
                else:
                    error_msg = (
                        result.error
                        if result and hasattr(result, "error")
                        else _("Unknown error")
                    )
                    self.statusbar.update(
                        Panel(
                            _("Resume failed: {error}").format(error=error_msg),
                            title=_("Action"),
                            border_style="red",
                        ),
                    )
            except Exception as e:
                self.statusbar.update(
                    Panel(
                        _("Resume failed: {error}").format(error=e),
                        title=_("Action"),
                        border_style="red",
                    ),
                )

    async def action_scrape_selected(self) -> None:  # pragma: no cover
        """Scrape the selected torrent."""
        ih = self._get_selected_info_hash()
        if ih:
            try:
                success, msg, _ = await self._command_executor.execute_click_command(
                    f"scrape torrent {ih} --force"
                )
                if success:
                    self.statusbar.update(
                        Panel(
                            f"Scraped {ih[:12]}… successfully",
                            title="Scrape Success",
                            border_style="green",
                        )
                    )
                    # Trigger a poll to refresh details panel with new scrape data
                    self._schedule_poll()
                else:
                    self.statusbar.update(
                        Panel(
                            f"Scrape failed for {ih[:12]}…: {msg[:100] if len(msg) > 100 else msg}",
                            title="Scrape Error",
                            border_style="red",
                        )
                    )
            except Exception as e:
                self.statusbar.update(
                    Panel(
                        f"Scrape error: {e}",
                        title="Error",
                        border_style="red",
                    )
                )
        else:
            self.statusbar.update(
                Panel(
                    "No torrent selected. Select a torrent first.",
                    title="Info",
                    border_style=style_policy.WARNING_STYLE,
                )
            )

    async def action_quick_add_torrent(self) -> None:  # pragma: no cover
        await self.push_screen(QuickAddTorrentScreen(self.session, self))  # type: ignore[attr-defined]

    async def action_advanced_add_torrent(self) -> None:  # pragma: no cover
        await self.push_screen(AddTorrentScreen(self.session, self))  # type: ignore[attr-defined]

    async def action_browse_add_torrent(self) -> None:  # pragma: no cover
        await self.push_screen(AddTorrentScreen(self.session, self))  # type: ignore[attr-defined]

    async def action_remove_torrent(self) -> None:  # pragma: no cover
        ih = self._get_selected_info_hash()
        if ih:
            result = await self._command_executor.execute_command(
                "torrent.remove", info_hash=ih
            )
            if result and getattr(result, "success", False):
                self._schedule_poll()

    async def action_force_announce_torrent(self) -> None:  # pragma: no cover
        ih = self._get_selected_info_hash()
        if ih:
            await self._command_executor.execute_command(
                "torrent.force_announce", info_hash=ih
            )

    async def action_peer_diagnostics(self) -> None:  # pragma: no cover
        await self.push_screen(PeerDiagnosticsScreen(self.session))  # type: ignore[attr-defined]

    async def action_queue_management(self) -> None:  # pragma: no cover
        await self.push_screen(QueueManagementScreen(self.session))  # type: ignore[attr-defined]

    async def action_security_management(self) -> None:  # pragma: no cover
        await self.push_screen(SecurityManagementScreen(self.session))  # type: ignore[attr-defined]

    async def action_checkpoints_management(self) -> None:  # pragma: no cover
        await self.push_screen(CheckpointsManagementScreen(self.session))  # type: ignore[attr-defined]

    async def action_session_management(self) -> None:  # pragma: no cover
        await self.push_screen(SessionManagementScreen(self.session))  # type: ignore[attr-defined]

    async def action_cas_hub_management(self) -> None:  # pragma: no cover
        await self.push_screen(CasHubManagementScreen(self.session))  # type: ignore[attr-defined]

    async def action_torrent_advanced(self) -> None:  # pragma: no cover
        await self.push_screen(TorrentAdvancedScreen(self.session))  # type: ignore[attr-defined]

    async def action_xet_share(self) -> None:  # pragma: no cover
        await self.push_screen(XetShareScreen(self.session))  # type: ignore[attr-defined]

    async def action_messenger(self) -> None:  # pragma: no cover
        """Open full-screen Secure P2P Messenger & Relay screen."""
        await self.push_screen(MessengerScreen(self.session))  # type: ignore[attr-defined]

    async def action_global_config(self) -> None:  # pragma: no cover
        """Open global configuration screen."""
        # Textual action handler - requires full app context
        # Note: Add timeout and error handling to prevent hanging
        try:
            # Write to logs immediately
            if self.logs:
                self._log_write(
                    style_policy.markup(
                        "Opening global config screen...", style_policy.WARNING_STYLE
                    )
                )

            # Add timeout to prevent indefinite hanging
            await asyncio.wait_for(
                self.push_screen(GlobalConfigMainScreen(self.session)),  # type: ignore[attr-defined]
                timeout=5.0,
            )
        except asyncio.TimeoutError:
            error_msg = "Global config screen timed out after 5 seconds"
            logger.error(error_msg)
            if self.logs:
                self._log_write(
                    style_policy.markup(f"ERROR: {error_msg}", style_policy.ERROR_STYLE)
                )
            if self.statusbar:
                self.statusbar.update(
                    Panel(
                        style_policy.markup(
                            "Global config screen timed out. This may indicate a configuration loading issue.",
                            style_policy.ERROR_STYLE,
                        ),
                        title="Timeout Error",
                        border_style=style_policy.ERROR_STYLE,
                    )
                )
        except AttributeError as e:
            # Catch "list object has no attribute get" errors
            error_msg = str(e)
            logger.error(
                "CRITICAL: AttributeError opening global config: %s",
                error_msg,
                exc_info=True,
            )
            if self.logs:
                self._log_write(
                    style_policy.markup(
                        f"CRITICAL ERROR opening global config: {error_msg}",
                        style_policy.ERROR_STYLE,
                    )
                )
                self._log_write(
                    style_policy.markup(
                        "Error type: AttributeError", style_policy.ERROR_STYLE
                    )
                )
                self._log_write(
                    style_policy.markup(
                        "This may indicate a list was passed where a dict was expected",
                        style_policy.ERROR_STYLE,
                    )
                )
            if self.statusbar:
                self.statusbar.update(
                    Panel(
                        style_policy.markup(
                            f"Error opening global config: {error_msg}\n\nCheck logs for details.",
                            style_policy.ERROR_STYLE,
                        ),
                        title="Configuration Error",
                        border_style=style_policy.ERROR_STYLE,
                    )
                )
        except Exception as e:
            error_msg = f"Failed to open global config: {e}"
            logger.exception(error_msg)
            if self.logs:
                self._log_write(
                    style_policy.markup(f"ERROR: {error_msg}", style_policy.ERROR_STYLE)
                )
            if self.statusbar:
                self.statusbar.update(
                    Panel(
                        style_policy.markup(
                            f"Error opening global config: {e}",
                            style_policy.ERROR_STYLE,
                        ),
                        title="Error",
                        border_style=style_policy.ERROR_STYLE,
                    )
                )

    async def action_torrent_config(self) -> None:  # pragma: no cover
        """Open per-torrent configuration screen."""
        # Textual action handler - requires full app context
        await self.push_screen(PerTorrentConfigMainScreen(self.session))  # type: ignore[attr-defined]

    async def action_system_resources(self) -> None:  # pragma: no cover
        """Open system resources monitoring screen."""
        await self.push_screen(SystemResourcesScreen(self.session))  # type: ignore[attr-defined]

    async def action_performance_metrics(self) -> None:  # pragma: no cover
        """Open performance metrics monitoring screen."""
        await self.push_screen(PerformanceMetricsScreen(self.session))  # type: ignore[attr-defined]

    async def action_network_quality(self) -> None:  # pragma: no cover
        """Open network quality monitoring screen."""
        await self.push_screen(NetworkQualityScreen(self.session))  # type: ignore[attr-defined]

    async def action_historical_trends(self) -> None:  # pragma: no cover
        """Open historical trends monitoring screen."""
        await self.push_screen(HistoricalTrendsScreen(self.session))  # type: ignore[attr-defined]

    async def action_alerts_dashboard(self) -> None:  # pragma: no cover
        """Open alerts dashboard screen."""
        await self.push_screen(AlertsDashboardScreen(self.session))  # type: ignore[attr-defined]

    async def action_metrics_explorer(self) -> None:  # pragma: no cover
        """Open metrics explorer screen."""
        await self.push_screen(MetricsExplorerScreen(self.session))  # type: ignore[attr-defined]

    async def action_dht_metrics(self) -> None:  # pragma: no cover
        """Open DHT metrics screen."""
        from ccbt.interface.screens.monitoring.dht_metrics import DHTMetricsScreen

        await self.push_screen(DHTMetricsScreen(self.session))  # type: ignore[attr-defined]

    async def action_queue_metrics(self) -> None:  # pragma: no cover
        """Open queue metrics screen."""
        await self.push_screen(QueueMetricsScreen(self.session))  # type: ignore[attr-defined]

    async def action_disk_io_metrics(self) -> None:  # pragma: no cover
        """Open disk I/O metrics screen."""
        await self.push_screen(DiskIOMetricsScreen(self.session))  # type: ignore[attr-defined]

    async def action_tracker_metrics(self) -> None:  # pragma: no cover
        """Open tracker metrics screen."""
        await self.push_screen(TrackerMetricsScreen(self.session))  # type: ignore[attr-defined]

    async def action_performance_analysis(self) -> None:  # pragma: no cover
        """Open performance analysis screen."""
        await self.push_screen(PerformanceAnalysisScreen(self.session))  # type: ignore[attr-defined]

    async def action_security_scan(self) -> None:  # pragma: no cover
        """Open security scan screen."""
        from ccbt.interface.screens.monitoring.security_scan import SecurityScanScreen

        await self.push_screen(SecurityScanScreen(self.session))  # type: ignore[attr-defined]

    async def action_xet_management(self) -> None:  # pragma: no cover
        """Open Xet protocol management screen."""
        await self.push_screen(XetManagementScreen(self.session))  # type: ignore[attr-defined]

    async def action_xet_folder_sync(self) -> None:  # pragma: no cover
        """Open XET folder synchronization screen."""
        await self.push_screen(XetFolderSyncScreen(self.session))  # type: ignore[attr-defined]

    async def action_ipfs_management(self) -> None:  # pragma: no cover
        """Open IPFS protocol management screen."""
        await self.push_screen(IPFSManagementScreen(self.session))  # type: ignore[attr-defined]

    async def action_ssl_config(self) -> None:  # pragma: no cover
        """Open SSL/TLS configuration screen."""
        await self.push_screen(SSLConfigScreen(self.session))  # type: ignore[attr-defined]

    async def action_proxy_config(self) -> None:  # pragma: no cover
        """Open proxy configuration screen."""
        await self.push_screen(ProxyConfigScreen(self.session))  # type: ignore[attr-defined]

    async def action_scrape_results(self) -> None:  # pragma: no cover
        """Open scrape results screen."""
        await self.push_screen(ScrapeResultsScreen(self.session))  # type: ignore[attr-defined]

    async def action_nat_management(self) -> None:  # pragma: no cover
        """Open NAT management screen."""
        await self.push_screen(NATManagementScreen(self.session))  # type: ignore[attr-defined]

    async def action_utp_config(self) -> None:  # pragma: no cover
        """Open uTP configuration screen."""
        await self.push_screen(UTPConfigScreen(self.session))  # type: ignore[attr-defined]

    async def action_help(self) -> None:  # pragma: no cover
        """Open help screen."""
        await self.push_screen(HelpScreen())  # type: ignore[attr-defined]

    async def action_navigation_menu(self) -> None:  # pragma: no cover
        """Open navigation menu."""
        await self.push_screen(NavigationMenuScreen())  # type: ignore[attr-defined]

    async def action_language_selection(self) -> None:  # pragma: no cover
        """Open language selection screen."""
        from ccbt.interface.screens.language_selection_screen import (
            LanguageSelectionScreen,
        )

        # Push screen (do not wait for result, as language change is handled by message propagation)
        self.push_screen(  # type: ignore[attr-defined]
            LanguageSelectionScreen(
                data_provider=self._data_provider,
                command_executor=self._command_executor,
            )
        )

    # Textual system actions
    async def action_toggle_dark(self) -> None:  # pragma: no cover
        """Toggle dark/light theme (Textual system action)."""
        self.dark = not self.dark  # type: ignore[attr-defined]

    async def action_light_mode(self) -> None:  # pragma: no cover
        """Switch to light mode (Textual system action)."""
        self.dark = False  # type: ignore[attr-defined]

    async def action_dark_mode(self) -> None:  # pragma: no cover
        """Switch to dark mode (Textual system action)."""
        self.dark = True  # type: ignore[attr-defined]

    def _apply_rainbow_borders(self) -> None:
        """Apply rainbow border classes to containers when rainbow theme is active.

        This method applies sequential rainbow colors to major containers
        when the rainbow theme is selected.
        """
        try:
            from ccbt.interface.themes.rainbow import apply_rainbow_border_class

            # Check if rainbow theme is active
            current_theme = getattr(self, "theme", None)
            if current_theme != "rainbow":
                return

            # Apply rainbow borders to major containers in sequence
            containers = [
                ("#main-content", 0),  # Red (rainbow-1)
                ("#graphs-section", 1),  # Orange (rainbow-2)
                ("#main-tabs-section", 2),  # Yellow (rainbow-3)
                ("#workflow-pane", 3),  # Green (rainbow-4)
                ("#torrent-insight-pane", 4),  # Blue (rainbow-5)
                ("#statusbar", 5),  # Indigo (rainbow-6)
                ("#overview-footer", 5),  # Indigo (rainbow-6)
            ]

            for selector, index in containers:
                try:
                    widget = self.query_one(selector)  # type: ignore[attr-defined]
                    apply_rainbow_border_class(widget, index)
                except Exception:
                    # Widget may not exist, skip
                    pass
        except Exception as e:
            logger.debug("Error applying rainbow borders: %s", e)

    async def action_theme_selection(self) -> None:  # pragma: no cover
        """Open theme selection screen."""
        from ccbt.interface.screens.theme_selection_screen import ThemeSelectionScreen

        # Push screen (theme is applied directly in ThemeSelectionScreen)
        self.push_screen(ThemeSelectionScreen())  # type: ignore[attr-defined]

        # Apply rainbow borders after a short delay to allow theme to be applied
        # The CSS should handle most of it, but this ensures classes are applied
        self.call_later(self._apply_rainbow_borders)  # type: ignore[attr-defined]

    def _get_connection_status(self) -> str:
        """Get connection status string for status bar."""
        if not getattr(self, "_ipc_reachable", False):
            return (
                f"{style_policy.markup('●', style_policy.ERROR_STYLE)} "
                "Daemon unreachable"
            )
        if (
            hasattr(self.session, "_websocket_connected")
            and self.session._websocket_connected
        ):  # type: ignore[attr-defined]
            return f"{style_policy.markup('●', style_policy.SUCCESS_STYLE)} Daemon (WebSocket)"
        return (
            f"{style_policy.markup('●', style_policy.WARNING_STYLE)} Daemon (Polling)"
        )

    def _update_connection_status(self) -> None:
        """Update connection status in status bar."""
        if self.statusbar:
            connection_status = self._get_connection_status()
            # Initial status update
            self.statusbar.update(
                Panel(
                    f"{connection_status}  Initializing...",
                    title="Status",
                )
            )


def _enrich_global_stats_from_samples(
    stats: dict[str, Any],
    torrents: list[dict[str, Any]],
    rate_samples: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Backfill zero global rates/progress from torrent summaries and rate history."""
    enriched = dict(stats)
    if float(enriched.get("download_rate", 0.0) or 0.0) == 0.0 and torrents:
        enriched["download_rate"] = sum(
            float(t.get("download_rate", t.get("total_download_rate", 0.0)) or 0.0)
            for t in torrents
        )
        enriched["upload_rate"] = sum(
            float(t.get("upload_rate", t.get("total_upload_rate", 0.0)) or 0.0)
            for t in torrents
        )
        enriched["total_download_rate"] = enriched["download_rate"]
        enriched["total_upload_rate"] = enriched["upload_rate"]
    if float(enriched.get("average_progress", 0.0) or 0.0) == 0.0 and torrents:
        enriched["average_progress"] = sum(
            float(t.get("progress", 0.0) or 0.0) for t in torrents
        ) / len(torrents)
    if rate_samples and float(enriched.get("download_rate", 0.0) or 0.0) == 0.0:
        latest = max(
            rate_samples,
            key=lambda sample: float(sample.get("timestamp", 0.0)),
        )
        enriched["download_rate"] = float(latest.get("download_rate", 0.0) or 0.0)
        enriched["upload_rate"] = float(latest.get("upload_rate", 0.0) or 0.0)
        enriched["total_download_rate"] = enriched["download_rate"]
        enriched["total_upload_rate"] = enriched["upload_rate"]
    return enriched


def _derive_global_stats_from_torrents(
    torrents: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build global stats from a torrent list when session.stats IPC is unavailable."""
    num_active = 0
    num_paused = 0
    num_seeding = 0
    total_download_rate = 0.0
    total_upload_rate = 0.0
    total_progress = 0.0
    total_downloaded = 0
    total_uploaded = 0
    total_left = 0
    connected_peers = 0

    for torrent in torrents:
        if not isinstance(torrent, dict):
            continue
        status = str(torrent.get("status", "unknown"))
        if status == "paused":
            num_paused += 1
        elif status == "seeding":
            num_seeding += 1
        elif status in ("downloading", "starting"):
            num_active += 1

        total_download_rate += float(
            torrent.get("download_rate", torrent.get("total_download_rate", 0.0)) or 0.0
        )
        total_upload_rate += float(
            torrent.get("upload_rate", torrent.get("total_upload_rate", 0.0)) or 0.0
        )
        total_progress += float(torrent.get("progress", 0.0) or 0.0)
        total_downloaded += int(torrent.get("downloaded", 0) or 0)
        total_uploaded += int(torrent.get("uploaded", 0) or 0)
        total_left += int(torrent.get("left", 0) or 0)
        connected_peers += int(
            torrent.get(
                "connected_peers",
                torrent.get("num_peers", 0),
            )
            or 0
        )

    num_torrents = len(torrents)
    average_progress = total_progress / num_torrents if num_torrents > 0 else 0.0
    return {
        "num_torrents": num_torrents,
        "num_active": num_active,
        "num_paused": num_paused,
        "num_seeding": num_seeding,
        "download_rate": total_download_rate,
        "upload_rate": total_upload_rate,
        "average_progress": average_progress,
        "total_downloaded": total_downloaded,
        "total_uploaded": total_uploaded,
        "total_left": total_left,
        "connected_peers": connected_peers,
    }


def _get_live_daemon_pid() -> Optional[int]:
    """Return daemon PID when the PID or lock file points at a live process."""
    from ccbt.daemon.daemon_manager import get_live_daemon_pid

    return get_live_daemon_pid()


async def _wait_for_daemon_health_check(
    ipc_client: Any,
    timeout: float = 90.0,
    check_interval: float = 1.0,
    *,
    ipc_port: Optional[int] = None,
) -> bool:
    """Wait for daemon to be healthy using only IPC client health checks.

    This function ONLY uses IPC client health checks (is_daemon_running) and does NOT
    rely on PID files or process checks. This ensures we detect when the daemon is
    actually ready to accept connections, not just when the process is running.

    Args:
        ipc_client: IPCClient instance to use for health checks
        timeout: Maximum time to wait in seconds (default: 90.0)
        check_interval: Time between health checks in seconds (default: 1.0)
        ipc_port: When set, fail early if a live daemon PID exists but IPC never listens

    Returns:
        True if daemon is healthy and ready, False if timeout exceeded
    """
    from ccbt.daemon.daemon_manager import is_daemon_ipc_listening

    logger.info(
        "Waiting for daemon to be healthy via IPC health checks (timeout: %.0f seconds)...",
        timeout,
    )
    logger.info(
        "IPC should become available within a few seconds; NAT/DHT may continue in the background"
    )

    start_time = time.time()
    last_log_time = start_time
    log_interval = 5.0  # Log progress every 5 seconds
    stuck_check_after = 45.0

    while time.time() - start_time < timeout:
        elapsed = time.time() - start_time

        if (
            ipc_port is not None
            and elapsed >= stuck_check_after
            and _get_live_daemon_pid() is not None
            and not is_daemon_ipc_listening(ipc_port)
        ):
            logger.error(
                "Daemon process is running but IPC is not listening on port %d after %.0fs. "
                "The daemon may be stuck during startup. Stop it and restart: "
                "`btbt daemon stop` then `btbt daemon start --foreground --no-splash`",
                ipc_port,
                elapsed,
            )
            return False

        # Log progress every 5 seconds
        if time.time() - last_log_time >= log_interval:
            logger.info(
                "Still waiting for daemon health check... (%.1f seconds elapsed)",
                elapsed,
            )
            last_log_time = time.time()

        try:
            # CRITICAL: Only use IPC client health check - no PID file or process checks
            # This ensures we detect when daemon is actually ready, not just when process exists
            is_running = await ipc_client.is_daemon_running()
            if is_running:
                elapsed = time.time() - start_time
                logger.info(
                    "Daemon is healthy and ready via IPC health check (took %.1f seconds)",
                    elapsed,
                )
                return True
            # Log at INFO level every 5 seconds to help diagnose issues
            if int(elapsed) % 5 == 0:
                logger.info(
                    "Daemon health check returned False (base_url=%s, elapsed=%.1fs). "
                    "This may indicate: wrong port, API key mismatch, or daemon not ready.",
                    ipc_client.base_url,
                    elapsed,
                )
            else:
                logger.debug(
                    "Daemon health check failed, retrying in %.1f seconds...",
                    check_interval,
                )
        except Exception as check_error:
            # Log exceptions at INFO level to help diagnose connection/auth issues
            error_label = (
                "timed out"
                if isinstance(check_error, asyncio.TimeoutError)
                else str(check_error) or type(check_error).__name__
            )
            logger.info(
                "Daemon health check exception (base_url=%s, elapsed=%.1fs): %s",
                ipc_client.base_url,
                elapsed,
                error_label,
            )
            logger.debug("Full exception details:", exc_info=check_error)

        # Wait before next check
        try:
            await asyncio.wait_for(
                asyncio.sleep(check_interval), timeout=check_interval + 0.1
            )
        except asyncio.TimeoutError:
            break

    # Timeout - daemon did not become healthy
    elapsed = time.time() - start_time
    logger.error(
        "Daemon did not become healthy within %.0f seconds (waited %.1f seconds)",
        timeout,
        elapsed,
    )
    return False


async def _scan_for_daemon_port(
    api_key: str,
    ports_to_try: list[int],
    timeout_per_port: float = 1.0,
) -> tuple[Optional[int], Optional[Any]]:
    """Scan multiple ports to find where the daemon is actually listening.

    Args:
        api_key: API key for authentication
        ports_to_try: List of ports to try
        timeout_per_port: Timeout per port in seconds

    Returns:
        Tuple of (port_number, IPCClient) if found, (None, None) if not found
    """
    from ccbt.daemon.ipc_client import IPCClient  # type: ignore[attr-defined]

    client_host = "127.0.0.1"

    for port in ports_to_try:
        base_url = f"http://{client_host}:{port}"
        client = IPCClient(api_key=api_key, base_url=base_url)

        try:
            # Quick health check with timeout
            is_running = await asyncio.wait_for(
                client.is_daemon_running(), timeout=timeout_per_port
            )
            if is_running:
                logger.info("Found daemon listening on port %d", port)
                return (port, client)
        except asyncio.TimeoutError:
            logger.debug("Timeout checking port %d", port)
        except Exception as e:
            logger.debug("Error checking port %d: %s", port, e)
        finally:
            # Close client if it didn't work
            try:
                await client.close()
            except Exception:
                pass

    return (None, None)


def _show_startup_splash(
    no_splash: bool = False,
    verbosity_count: int = 0,
    console: Optional[Any] = None,
) -> tuple[Optional[Any], Optional[Any]]:
    """Show splash screen for terminal interface startup.

    Args:
        no_splash: Whether to disable splash screen
        verbosity_count: Verbosity count (0 = NORMAL, 1+ = verbose)
        console: Rich Console instance (optional)

    Returns:
        Tuple of (splash_manager, splash_thread) or (None, None) if not shown
    """
    # Only show splash when verbosity is NORMAL (no -v flags) AND --no-splash is not set
    if verbosity_count > 0 or no_splash:
        return (None, None)

    try:
        import logging
        import threading

        from ccbt.cli.task_detector import get_detector
        from ccbt.interface.splash.splash_manager import SplashManager

        # Temporarily suppress INFO-level logs during splash (splash screen visually hides them anyway)
        # Store original level to restore later
        root_logger = logging.getLogger()
        original_level = root_logger.level
        # Only suppress if not already at a higher level
        if original_level <= logging.INFO:
            root_logger.setLevel(logging.WARNING)

        detector = get_detector()
        # Register dashboard startup as a long-running task if not already registered
        if not detector.get_task_info("dashboard.start"):
            detector.register_command(
                command_name="dashboard.start",
                expected_duration=90.0,  # Up to 90s for daemon startup + dashboard init
                min_duration=2.0,
                description="Starting dashboard (daemon health checks, initialization)",
                show_splash=True,
            )

        if detector.should_show_splash("dashboard.start"):
            splash_manager = SplashManager.from_verbosity_count(
                verbosity_count, console=console
            )
            expected_duration = detector.get_expected_duration("dashboard.start")

            # Store original log level in splash manager for restoration
            splash_manager._original_log_level = original_level  # type: ignore[attr-defined]

            # Start splash screen in background thread
            def run_splash() -> None:
                try:
                    asyncio.run(
                        splash_manager.show_splash_for_task(
                            task_name="dashboard start",
                            max_duration=expected_duration,
                        )
                    )
                except Exception:
                    # Ignore errors in splash thread
                    pass
                finally:
                    # Restore original log level when splash ends (if not already restored)
                    try:
                        if hasattr(splash_manager, "_original_log_level"):
                            root_logger.setLevel(splash_manager._original_log_level)
                    except Exception:
                        pass

            splash_thread = threading.Thread(target=run_splash, daemon=True)
            splash_thread.start()
            return (splash_manager, splash_thread)
        # Restore log level if splash not shown
        root_logger.setLevel(original_level)
    except Exception:
        # If splash system fails, continue without it
        pass

    return (None, None)


async def _persist_daemon_runtime_config(
    client: Any,
    ipc_port: int,
    api_key: Optional[str],
) -> None:
    """Repair missing ~/.ccbt/daemon/config.json after a successful IPC connection."""
    from ccbt.daemon.daemon_manager import (
        get_daemon_config_path,
        read_daemon_config,
        write_daemon_config,
    )

    if not api_key or read_daemon_config() is not None:
        return
    try:
        if await client.is_daemon_running():
            write_daemon_config(ipc_port, api_key)
            logger.info(
                "Recreated missing daemon config file at %s",
                get_daemon_config_path(),
            )
    except Exception as e:
        logger.debug("Could not persist daemon runtime config: %s", e)


async def _drain_windows_sockets(delay: float = 1.0) -> None:
    """Allow Windows to release ephemeral TCP sockets between asyncio loops."""
    import sys

    if sys.platform == "win32":
        await asyncio.sleep(delay)


async def _prepare_dashboard_session(
    splash_manager: Optional[Any] = None,
) -> tuple[bool, Optional[Any]]:
    """Ensure daemon is reachable and return a fresh adapter for Textual's loop.

    Closes the probe IPC client inside the same event loop, drains Windows socket
    buffers, then builds a new IPCClient whose aiohttp session is created lazily
    on Textual's event loop (avoids WinError 10055 from nested asyncio.run calls).
    """
    from ccbt.config.config import get_config
    from ccbt.daemon.daemon_manager import resolve_daemon_connection_params
    from ccbt.daemon.ipc_client import IPCClient
    from ccbt.interface.daemon_session_adapter import DaemonInterfaceAdapter

    success, probe_client = await _ensure_daemon_running(
        splash_manager=splash_manager,
    )
    try:
        if not success or probe_client is None:
            return (False, None)

        cfg = get_config()
        ipc_port, api_key, _ = resolve_daemon_connection_params(cfg)
        with contextlib.suppress(Exception):
            await probe_client.close()
        await _drain_windows_sockets()

        fresh_client = IPCClient(
            api_key=api_key,
            base_url=f"http://127.0.0.1:{ipc_port}",
            timeout=25.0,
        )
        return (True, DaemonInterfaceAdapter(fresh_client))
    except BaseException:
        if probe_client is not None:
            with contextlib.suppress(Exception):
                await probe_client.close()
        raise


async def _ensure_daemon_running(
    splash_manager: Optional[Any] = None,
) -> tuple[bool, Optional[Any]]:
    """Ensure daemon is running, start if needed.

    CRITICAL: This function ONLY uses IPC client health checks (is_daemon_running)
    to determine if the daemon is healthy. It does NOT rely on PID files or process
    checks. This ensures we detect when the daemon is actually ready to accept
    connections, not just when the process is running.

    Returns:
        Tuple of (success: bool, ipc_client: Optional[IPCClient])
        If daemon is running or successfully started, returns (True, IPCClient)
        If daemon start fails, returns (False, None)
    """
    from ccbt.config.config import get_config
    from ccbt.daemon.daemon_manager import (
        DEFAULT_IPC_PORT,
        is_daemon_ipc_listening,
        read_daemon_config,
        resolve_daemon_connection_params,
    )
    from ccbt.daemon.ipc_client import IPCClient  # type: ignore[attr-defined]

    cfg = get_config()
    ipc_port, api_key, daemon_config_path = resolve_daemon_connection_params(cfg)

    if not api_key:
        logger.error(
            "Daemon API key not configured. Set [daemon].api_key in ccbt.toml "
            "or run `btbt daemon start` to generate one."
        )
        return (False, None)

    import json

    from ccbt.cli.main import _get_daemon_ipc_port

    daemon_config = read_daemon_config()
    daemon_config_exists = daemon_config is not None
    logger.debug(
        "Daemon connection: config_path=%s, file_exists=%s",
        daemon_config_path,
        daemon_config_path.exists(),
    )

    client_host = "127.0.0.1"
    base_url = f"http://{client_host}:{ipc_port}"
    client = IPCClient(api_key=api_key, base_url=base_url, timeout=15.0)

    # Update splash if available
    if splash_manager:
        logger.debug("Checking daemon status...")

    def _ipc_wait_budget() -> float:
        live_pid = _get_live_daemon_pid()
        ipc_listening = is_daemon_ipc_listening(ipc_port)
        config_recent = False
        if daemon_config_path.exists():
            with contextlib.suppress(OSError):
                config_recent = (
                    time.time() - daemon_config_path.stat().st_mtime
                ) < 180.0
        if live_pid:
            return 90.0
        if daemon_config_exists and (ipc_listening or config_recent):
            return 90.0
        if daemon_config_exists:
            return 15.0
        return 2.0

    # When daemon config file doesn't exist, try default daemon port (64124) as fallback
    ports_to_try = [ipc_port]
    if not daemon_config_exists:
        if DEFAULT_IPC_PORT not in ports_to_try:
            ports_to_try.append(DEFAULT_IPC_PORT)
        logger.info(
            "Daemon config file not found at %s. Will try ports: %s",
            daemon_config_path,
            ports_to_try,
        )
        logger.info("Scanning for daemon on ports %s...", ports_to_try)
        found_port, found_client = await _scan_for_daemon_port(
            api_key or "",
            ports_to_try,
            timeout_per_port=2.0,
        )

        if found_port and found_client:
            logger.info(
                "Successfully found daemon on port %d via port scanning", found_port
            )
            await _persist_daemon_runtime_config(found_client, found_port, api_key)
            if splash_manager:
                logger.debug("Daemon ready (found via port scan)")
            return (True, found_client)
        logger.info("Port scanning did not find daemon on any of the tried ports")
    else:
        logger.info(
            "Daemon config file found: ipc_port=%s, api_key present=%s",
            daemon_config.get("ipc_port") if daemon_config else None,
            bool(daemon_config and daemon_config.get("api_key")),
        )

    # Try each port with detailed health checks (fallback if port scanning didn't work)
    for port in ports_to_try:
        if port != ipc_port:
            client.base_url = f"http://{client_host}:{port}"
        base_url = client.base_url
        logger.info(
            "Trying IPC port %d (base_url=%s, config_path=%s, api_key present=%s)",
            port,
            base_url,
            daemon_config_path,
            bool(api_key),
        )

        # CRITICAL: First check if daemon is already healthy using ONLY IPC health check
        # This works even if PID file is missing or stale (e.g., daemon running in foreground)
        # We use a quick check first (5 seconds) to avoid unnecessary delays if daemon is ready
        logger.info(
            "Checking if daemon is already healthy via IPC health check (base_url=%s)...",
            base_url,
        )
        try:
            is_running = await asyncio.wait_for(
                client.is_daemon_running(),
                timeout=5.0,
            )
            if is_running:
                logger.info(
                    "Daemon is already running and healthy via IPC health check on port %d",
                    port,
                )
                await _persist_daemon_runtime_config(client, port, api_key)
                if splash_manager:
                    logger.debug("Daemon ready (health check)")
                return (True, client)
            # Health check returned False - try a direct status call (handles slow
            # startup when is_daemon_running times out first but IPC is up).
            import aiohttp

            try:
                status = await asyncio.wait_for(client.get_status(), timeout=5.0)
                if status is not None and status.status in (
                    "running",
                    "starting",
                    "shutting_down",
                ):
                    logger.info(
                        "Daemon responded to get_status() on port %d (health probe)",
                        port,
                    )
                    await _persist_daemon_runtime_config(client, port, api_key)
                    if splash_manager:
                        logger.debug("Daemon ready (status probe)")
                    return (True, client)
            except aiohttp.ClientResponseError as e:
                if e.status in (401, 403):
                    logger.warning(
                        "Authentication failed on port %d (HTTP %d). API key mismatch detected. "
                        "The daemon may be using a different API key than the config.",
                        port,
                        e.status,
                    )
                    live_pid_now = _get_live_daemon_pid()
                    if live_pid_now:
                        logger.error(
                            "Daemon process (PID %d) is running but API key authentication failed. "
                            "Ensure [daemon].api_key in ccbt.toml matches the running daemon, "
                            "then restart the dashboard.",
                            live_pid_now,
                        )
                        await client.close()
                        return (False, None)
                else:
                    logger.info(
                        "HTTP error %d on port %d: %s", e.status, port, e.message
                    )
            except aiohttp.ClientConnectorError as e:
                logger.info(
                    "Connection refused on port %d: %s. Daemon may not be listening on this port.",
                    port,
                    e,
                )
                live_pid_now = _get_live_daemon_pid()
                if not live_pid_now and daemon_config_exists:
                    logger.warning(
                        "Stale daemon config at %s (IPC port %d not listening, no live process). "
                        "Start the daemon: btbt daemon start --foreground --no-splash",
                        daemon_config_path,
                        port,
                    )
            except asyncio.TimeoutError:
                logger.info(
                    "Timed out checking daemon status on port %d (daemon may be busy during startup)",
                    port,
                )
            except Exception as e:
                logger.info(
                    "Error checking daemon status on port %d: %s",
                    port,
                    e or type(e).__name__,
                )

            logger.info(
                "Daemon health check returned False (base_url=%s). "
                "Possible causes: wrong port, API key mismatch, or daemon not ready.",
                base_url,
            )
        except Exception as check_error:
            logger.info(
                "Initial daemon health check exception (base_url=%s): %s",
                base_url,
                check_error,
            )
            logger.debug("Full exception details:", exc_info=check_error)

        # Retry while daemon is starting. If config or PID indicates a daemon, wait longer
        # (NAT/DHT bootstrap can take 30-90s) instead of spawning a duplicate.
        max_initial_wait = _ipc_wait_budget()
        live_pid = _get_live_daemon_pid()
        if live_pid or max_initial_wait >= 90.0:
            logger.info(
                "Waiting up to %.0fs for IPC on port %d (live_pid=%s, config_exists=%s)...",
                max_initial_wait,
                port,
                live_pid,
                daemon_config_exists,
            )
        start_time = time.time()
        retry_delay = 2.0 if max_initial_wait >= 90.0 else 0.5

        while time.time() - start_time < max_initial_wait:
            try:
                is_running = await client.is_daemon_running()
                if is_running:
                    logger.info(
                        "Daemon is already running and healthy via IPC health check on port %d",
                        port,
                    )
                    await _persist_daemon_runtime_config(client, port, api_key)
                    if splash_manager:
                        logger.debug("Daemon ready during retry")
                    return (True, client)
                # Fallback: direct status when health helper timed out first.
                try:
                    status = await asyncio.wait_for(client.get_status(), timeout=5.0)
                    if status is not None and status.status in (
                        "running",
                        "starting",
                        "shutting_down",
                    ):
                        logger.info(
                            "Daemon responded to get_status() during retry on port %d",
                            port,
                        )
                        await _persist_daemon_runtime_config(client, port, api_key)
                        if splash_manager:
                            logger.debug("Daemon ready during status retry")
                        return (True, client)
                except Exception:
                    pass
                logger.debug(
                    "Daemon health check returned False (base_url=%s, attempt %d/%d)",
                    base_url,
                    int((time.time() - start_time) / retry_delay) + 1,
                    int(max_initial_wait / retry_delay),
                )
            except Exception as check_error:
                logger.debug(
                    "Daemon health check exception during retry (base_url=%s): %s",
                    base_url,
                    check_error,
                )

            await asyncio.sleep(retry_delay)

    # None of the ports worked - reuse client for wait/start attempt
    client.base_url = f"http://{client_host}:{ipc_port}"
    base_url = client.base_url
    logger.info(
        "None of the tried ports responded. Using primary port %d for daemon start attempt (config_path=%s).",
        ipc_port,
        daemon_config_path,
    )

    # Never spawn a second daemon while a live process or listening IPC indicates bootstrapping.
    live_pid = _get_live_daemon_pid()
    ipc_listening = is_daemon_ipc_listening(ipc_port)
    if live_pid or (daemon_config_exists and ipc_listening):
        wait_label = (
            f"process (PID {live_pid})"
            if live_pid
            else "runtime config (IPC still starting)"
        )
        logger.info(
            "Daemon %s is present; waiting up to 90s (will not start a duplicate daemon).",
            wait_label,
        )
        if splash_manager:
            logger.debug("Waiting for existing daemon to become ready...")
        is_healthy = await _wait_for_daemon_health_check(
            client,
            timeout=90.0,
            check_interval=2.0,
            ipc_port=ipc_port,
        )
        if is_healthy:
            await _persist_daemon_runtime_config(client, ipc_port, api_key)
            if splash_manager:
                logger.debug("Daemon ready after health check")
            return (True, client)
        logger.error(
            "Daemon appears to be running but IPC never became healthy. "
            "Restart the daemon manually: btbt daemon start --foreground --no-splash"
        )
        await client.close()
        return (False, None)

    if daemon_config_exists and not ipc_listening:
        logger.warning(
            "Daemon config at %s references port %d but nothing is listening and no live "
            "daemon process was found. Treating config as stale and starting a new daemon.",
            daemon_config_path,
            ipc_port,
        )

    # CRITICAL: If initial health check failed, daemon is not running
    # We do NOT check PID files or process status - ONLY IPC health checks
    # This ensures we only proceed when daemon is actually ready, not just when process exists
    logger.info("Daemon is not healthy via IPC health check, starting daemon...")

    if splash_manager:
        logger.debug("Starting daemon...")

    try:
        # Start daemon using CLI command for better isolation and error handling
        # This avoids SIGINT issues when starting as subprocess directly
        import shutil
        import subprocess
        import sys

        logger.info("Starting daemon using CLI command...")

        # Try to find the CLI command - prefer 'uv' if available
        # NOTE: We use --no-wait so CLI returns immediately after starting the process
        # Then we do our own health check loop that waits up to 90 seconds
        cli_command = None
        if shutil.which("uv"):
            cli_command = ["uv", "run", "btbt", "daemon", "start", "--no-wait"]
        elif shutil.which("btbt"):
            cli_command = ["btbt", "daemon", "start", "--no-wait"]
        else:
            # Fallback to Python module
            cli_command = [
                sys.executable,
                "-m",
                "ccbt.cli.main",
                "daemon",
                "start",
                "--no-wait",
            ]

        logger.debug("Using CLI command: %s", " ".join(cli_command))
        logger.info("Starting daemon process...")

        # Start the CLI command in the background (don't wait for it to complete)
        # The CLI command will start the daemon process and return, but we don't wait for it
        # Instead, we use ONLY IPC health checks to detect when daemon is ready
        # Start the process without waiting. On Windows, use a new process
        # group so dashboard terminal signals (Ctrl+C) are not delivered to
        # the daemon-start CLI child.
        import sys

        popen_kwargs: dict[str, Any] = {
            "args": cli_command,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

        try:
            process = subprocess.Popen(**popen_kwargs)

            # Give the CLI command a moment to start the daemon process
            await asyncio.sleep(2.0)

            # Check if CLI process completed with error
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                if process.returncode != 0:
                    error_output = stderr or stdout or "Unknown error"
                    # Check if error indicates daemon is already running
                    is_already_running_error = (
                        "already running" in error_output.lower()
                        or "aborted" in error_output.lower()
                        or process.returncode in (1, 130)
                    )
                    if is_already_running_error:
                        logger.info("CLI detected daemon is already running")
                    else:
                        logger.warning(
                            "CLI command returned error (exit code %d): %s",
                            process.returncode,
                            error_output[:200],
                        )
        except Exception as e:
            # CLI command failed, but daemon might have started anyway
            logger.warning("Error starting daemon via CLI: %s", e)

        # CRITICAL: Wait for daemon to be fully ready using ONLY IPC client health checks
        # The daemon can take up to 90 seconds to be ready (NAT discovery ~35s, DHT bootstrap ~8s, etc.)
        # We ONLY use IPC client health checks - no PID file or process checks
        # This ensures the interface only starts after daemon is confirmed healthy and ready

        # Note: Wait for daemon config file to be created (up to 5 seconds)
        # The daemon writes its actual IPC port to the config file when it starts
        # This ensures we use the correct port for the health check
        logger.info("Waiting for daemon config file to be created...")
        config_wait_timeout = 5.0
        config_wait_start = time.time()
        actual_port = None

        while time.time() - config_wait_start < config_wait_timeout:
            if daemon_config_path.exists():
                try:
                    with open(daemon_config_path, encoding="utf-8") as f:
                        daemon_config = json.load(f)
                        actual_port = daemon_config.get("ipc_port")
                        if actual_port:
                            logger.info(
                                "Daemon config file created with port %d", actual_port
                            )
                            break
                except Exception as e:
                    logger.debug("Error reading daemon config file: %s", e)
            await asyncio.sleep(0.2)

        # Use the port from daemon config file if available, otherwise fall back
        if actual_port:
            ipc_port = actual_port
            logger.info("Using IPC port %d from daemon config file", ipc_port)
        else:
            # Fallback: try to get port from helper (may still use main config)
            from ccbt.cli.main import _get_daemon_ipc_port

            ipc_port = _get_daemon_ipc_port(cfg)
            logger.info(
                "Daemon config file not created yet, using port %d from config",
                ipc_port,
            )

        client_host = "127.0.0.1"  # Always use 127.0.0.1 for client connections
        base_url = f"http://{client_host}:{ipc_port}"
        logger.info(
            "Using IPC port %d for health check after daemon start (base_url=%s)",
            ipc_port,
            base_url,
        )
        client = IPCClient(api_key=api_key, base_url=base_url)

        # Update splash message before health check
        if splash_manager:
            logger.debug("Waiting for daemon to be ready...")

        # Use dedicated health check function that only uses IPC client
        is_healthy = await _wait_for_daemon_health_check(
            client,
            timeout=90.0,  # Full timeout for slow daemon startup (up to 90 seconds)
            check_interval=2.0,  # Check every 2 seconds (reduces socket churn on Windows)
            ipc_port=ipc_port,
        )

        if is_healthy:
            await _persist_daemon_runtime_config(client, ipc_port, api_key)
            if splash_manager:
                logger.debug("Daemon ready after health check")
            return (True, client)
        # Timeout - daemon did not become healthy
        logger.error("Daemon did not become healthy within 90 seconds")
        await client.close()
        return (False, None)

    except Exception as e:
        logger.exception("Failed to start daemon")
        with contextlib.suppress(Exception):
            await client.close()
        return (False, None)


def run_dashboard(  # pragma: no cover
    session: Any,  # DaemonInterfaceAdapter required
    refresh: Optional[float] = None,
    dev_mode: bool = False,  # Enable Textual development mode
    splash_manager: Optional[
        Any
    ] = None,  # Splash manager to end when dashboard is rendered
) -> None:
    """Run the Textual dashboard App for the provided daemon session.

    Args:
        session: DaemonInterfaceAdapter instance (daemon session required)
        refresh: UI refresh interval in seconds
        dev_mode: Enable Textual development mode (live CSS editing, console integration)
        splash_manager: Splash manager to end when dashboard is fully rendered

    Raises:
        ValueError: If session is not a DaemonInterfaceAdapter
    """

    def _run_app(app_instance: TerminalDashboard) -> None:
        if dev_mode:
            # Enable dev mode via environment variable (Textual checks this)
            import os

            os.environ["TEXTUAL_DEV"] = "1"
            # Also try using Textual's dev mode API if available
            try:
                from textual.dev import run_dev

                run_dev(app_instance)
            except ImportError:
                # Fallback: run with dev environment variable set
                app_instance.run()
        else:
            app_instance.run()

    app = TerminalDashboard(
        session, refresh_interval=refresh or 1.0, splash_manager=splash_manager
    )
    run_started_at = time.monotonic()
    try:
        _run_app(app)
    except KeyboardInterrupt:
        # Some environments can emit a one-off interrupt right as the Textual
        # app takes over the terminal. If it happens immediately before any key
        # input, retry once with a fresh App instance.
        elapsed = time.monotonic() - run_started_at
        if elapsed <= 3.0 and not getattr(app, "_received_input_event", False):
            logger.warning(
                "Dashboard interrupted %.2fs after launch without input; retrying once",
                elapsed,
            )
            retry_app = TerminalDashboard(
                session, refresh_interval=refresh or 1.0, splash_manager=splash_manager
            )
            _run_app(retry_app)
            return
        raise


def main() -> (
    int
):  # pragma: no cover - CLI entry point, requires full application context to test properly
    """Console entry for launching the TUI dashboard.

    Creates a session, optionally accepts --refresh, and starts the dashboard.
    ALWAYS uses daemon if available, auto-starts daemon if not running.
    """
    import argparse  # pragma: no cover - CLI entry point setup

    from ccbt.interface.daemon_session_adapter import DaemonInterfaceAdapter

    parser = argparse.ArgumentParser(
        prog="bitonic", description="ccBT Terminal Dashboard"
    )  # pragma: no cover - Same context
    parser.add_argument(
        "--refresh", type=float, default=1.0, help="UI refresh interval in seconds"
    )  # pragma: no cover - Same context
    parser.add_argument(
        "--dev",
        action="store_true",
        help="Enable Textual development mode (live CSS editing, console integration)",
    )  # pragma: no cover - Same context
    parser.add_argument(
        "--no-splash",
        "-a",
        action="store_true",
        help="Disable splash screen (useful for debugging)",
    )  # pragma: no cover - Same context
    args = parser.parse_args()  # pragma: no cover - Same context

    # If Textual isn't available, provide a helpful message
    try:
        available = _TEXTUAL_AVAILABLE  # type: ignore[name-defined]  # pragma: no cover - Textual availability check, requires runtime environment
    except Exception:  # pragma: no cover - Exception handling for availability check
        available = False  # pragma: no cover - Same context
    if not available:  # pragma: no cover - Textual unavailable path, difficult to test without breaking imports
        _logger = logging.getLogger(__name__)  # pragma: no cover - Same context
        _logger.warning(
            "Textual is not installed. Install with: pip install 'textual>=0.73.0'"
        )  # pragma: no cover - Same context
        return 1  # pragma: no cover - Same context

    # CRITICAL: Dashboard ONLY works with daemon - no local sessions allowed
    session: Optional[DaemonInterfaceAdapter] = None

    # Start splash screen if enabled
    splash_manager = None
    splash_thread = None
    if not args.no_splash:
        # Get verbosity count (defaults to 0 = NORMAL)
        verbosity_count = 0  # bitonic doesn't have verbosity flags, always NORMAL
        # Create a console for splash screen (will be cleared before Textual starts)
        from rich.console import Console

        splash_console = Console()
        splash_manager, splash_thread = _show_startup_splash(
            no_splash=args.no_splash,
            verbosity_count=verbosity_count,
            console=splash_console,  # Use console for splash, will be cleared before Textual
        )

    # ALWAYS use daemon - try to ensure it's running
    try:
        import sys

        success, session = asyncio.run(
            _prepare_dashboard_session(splash_manager=splash_manager)
        )
        if success and session:
            logger.info("Using daemon session via IPC")
        else:
            # Daemon start failed - show error and exit
            logger.error(
                "Failed to start daemon. Cannot proceed without daemon.\n"
                "Please check:\n"
                "  1. Daemon logs for startup errors\n"
                "  2. Port conflicts (check if port is already in use)\n"
                "  3. Permissions (ensure you have permission to start daemon)\n\n"
                "To start daemon manually: 'bitonic daemon start'"
            )
            return 1
    except Exception as e:
        logger.exception(
            "Error ensuring daemon is running: %s. Cannot proceed without daemon.", e
        )
        logger.error(
            "Dashboard requires daemon to be running. "
            "Please start the daemon with 'bitonic daemon start'"
        )
        return 1

    if session is None:
        logger.error("Failed to create session")
        return 1

    import sys

    if sys.platform == "win32":
        time.sleep(0.5)

    try:
        # TerminalDashboard.on_mount starts the session and metrics, but ensure availability
        run_dashboard(
            session,
            refresh=float(args.refresh),
            dev_mode=args.dev,
            splash_manager=splash_manager,
        )  # pragma: no cover - Dashboard execution requires full app context
        return 0  # pragma: no cover - Same context
    finally:
        # Clear splash on exit
        if splash_manager:
            try:
                splash_manager.stop_splash()
                # Restore log level if it was suppressed
                import logging

                root_logger = logging.getLogger()
                if hasattr(splash_manager, "_original_log_level"):
                    root_logger.setLevel(splash_manager._original_log_level)
            except Exception:
                pass

        # Best-effort cleanup; on_unmount also stops services
        with contextlib.suppress(
            Exception
        ):  # pragma: no cover - Cleanup exception handling
            # Note: Proper cleanup for Windows socket buffer exhaustion
            import asyncio as _asyncio
            import sys

            # On Windows, add delay before cleanup to allow socket buffers to drain
            if sys.platform == "win32":
                try:
                    # Small delay to allow socket cleanup
                    # Note: Can't use await in finally block, so only delay if loop is not running
                    if (
                        not _asyncio.get_event_loop_policy()
                        .get_event_loop()
                        .is_running()
                    ):
                        _asyncio.run(asyncio.sleep(0.1))
                except Exception:
                    pass  # Ignore errors during delay

            # AsyncSessionManager.stop is async; schedule via asyncio.run if needed
            if (
                _asyncio.get_event_loop_policy().get_event_loop().is_running()
            ):  # pragma: no cover - Event loop check in cleanup
                # In case we're inside a running loop (rare for console entry), create a task
                task = _asyncio.create_task(session.stop())  # type: ignore[attr-defined]  # pragma: no cover - Same context
                task.add_done_callback(
                    lambda _t: None
                )  # pragma: no cover - Same context
            else:
                _asyncio.run(session.stop())  # type: ignore[attr-defined]  # pragma: no cover - Same context
