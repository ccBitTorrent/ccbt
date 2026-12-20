# ccbt/session.py
"""High-performance async session manager for ccBitTorrent.

Manages multiple torrents (file or magnet), coordinates tracker announces,
DHT, PEX, and provides status aggregation with async event loop management.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
from collections import deque
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Coroutine,
    Optional,
    TypedDict,
    Union,
    cast,
)

from ccbt.utils.shutdown import is_shutting_down

if TYPE_CHECKING:
    from ccbt.discovery.dht import AsyncDHTClient
    from ccbt.discovery.flooding import ControlledFlooding
    from ccbt.discovery.lpd import LocalPeerDiscovery
    from ccbt.discovery.pex import AsyncPexManager
    from ccbt.discovery.xet_bloom import XetChunkBloomFilter
    from ccbt.discovery.xet_cas import P2PCASClient
    from ccbt.discovery.xet_catalog import XetChunkCatalog
    from ccbt.discovery.xet_gossip import XetGossipManager
    from ccbt.discovery.xet_multicast import XetMulticastBroadcaster
    from ccbt.session.types import PieceManagerProtocol, TrackerClientProtocol
    from ccbt.utils.di import DIContainer

from ccbt.config.config import get_config, get_max_peers_per_torrent_provenance
from ccbt.core.magnet import (
    build_minimal_torrent_data,
    collect_announce_urls_from_torrent_data,
    enrich_magnet_uri_with_trackers,
    merge_tracker_urls_into_torrent_data,
    parse_magnet,
    resolve_trackers_from_sources,
)
from ccbt.core.torrent import TorrentParser as _TorrentParser
from ccbt.discovery.pex import AsyncPexManager, PexPeer
from ccbt.discovery.tracker import AsyncTrackerClient
from ccbt.discovery.tracker_dedupe import dedupe_tracker_urls_by_host_port
from ccbt.extensions.xet_metadata import XetMetadataExchange
from ccbt.models import AddXetFolderResult, TorrentCheckpoint
from ccbt.models import TorrentInfo as TorrentInfoModel
from ccbt.monitoring import get_metrics_collector
from ccbt.peer.inbound_protocol_classifier import InboundProtocolKind
from ccbt.piece.file_selection import FileSelectionManager
from ccbt.security.xet_allowlist import XetAllowlist
from ccbt.services.peer_service import PeerService
from ccbt.session.announce import (
    AnnounceController,
    AnnounceLoop,
    _queue_tracker_peers_for_later,
)
from ccbt.session.checkpoint_operations import CheckpointOperations
from ccbt.session.checkpointing import CheckpointController
from ccbt.session.discovery import EndpointCandidateStore
from ccbt.session.download_manager import AsyncDownloadManager
from ccbt.session.lifecycle import LifecycleController
from ccbt.session.magnet_handling import MagnetHandler
from ccbt.session.manager_background import ManagerBackgroundTasks
from ccbt.session.media_stream_manager import MediaStreamManager
from ccbt.session.metrics_status import StatusLoop
from ccbt.session.models import SessionContext
from ccbt.session.peer_events import PeerEventsBinder
from ccbt.session.peers import PeerConnectionHelper, PeerManagerInitializer, PexBinder
from ccbt.session.scrape import ScrapeManager
from ccbt.session.status_aggregation import StatusAggregator
from ccbt.session.swarm_stability_defaults import PEER_DISCOVERY_DEFAULTS
from ccbt.session.tasks import TaskSupervisor
from ccbt.session.torrent_addition import TorrentAdditionHandler
from ccbt.session.torrent_utils import get_torrent_info
from ccbt.session.xet_folder_runtime import XetFolderRuntime
from ccbt.session.xet_metadata_resolver import XetMetadataResolver
from ccbt.storage.checkpoint import CheckpointManager
from ccbt.storage.xet_folder_manager import XetFolder
from ccbt.utils.compat import sha1_compat
from ccbt.utils.events import Event, EventType, emit_event
from ccbt.utils.exceptions import ValidationError
from ccbt.utils.logging_config import get_logger
from ccbt.utils.metrics import Metrics

# Expose TorrentParser at module level for test patching
TorrentParser = _TorrentParser


class _TrackerHandoffOutcome(Enum):
    TRACKER_BATCH_EXHAUSTED = "tracker_batch_exhausted"
    TRACKER_HANDOFF_SUCCESS = "tracker_handoff_success"
    TRACKER_HANDOFF_QUEUED = "tracker_handoff_queued"
    TRACKER_HANDOFF_FAILED = "tracker_handoff_failed"
    TRACKER_HANDOFF_SUBMIT_REENTRANT = "tracker_handoff_submit_reentrant"


# Constants
INFO_HASH_LENGTH = 20  # SHA-1 hash length in bytes


class XetTransportState(TypedDict, total=False):
    """Typed structure for XET transport state used in handshake and IPC."""

    workspace_id: Any
    workspace_id_hex: str
    sync_mode: str
    git_ref: Optional[str]
    allowlist_hash: Optional[str]
    source_peers: list[tuple[str, int]]
    hash_algorithm: str
    auth_scope: str
    allowlist_path: Optional[str]
    require_signed_metadata: bool
    backend_status: dict[str, Any]
    allowlist: Optional[Any]
    downgrade_reason: Optional[str]
    backend_eligibility: dict[str, bool]


@dataclass
class TorrentSessionInfo:
    """Information about a torrent session."""

    info_hash: bytes
    name: str
    output_dir: str
    added_time: float
    swarm_id: Optional[str] = None
    status: str = "stopped"  # starting, downloading, seeding, stopped, error
    priority: Optional[str] = (
        None  # Queue priority (TorrentPriority enum value as string)
    )
    queue_position: Optional[int] = (
        None  # Position in queue (0 = highest priority position)
    )


class AsyncTorrentSession:
    """Represents one active torrent's lifecycle with async operations."""

    def __init__(
        self,
        torrent_data: Union[dict[str, Any], TorrentInfoModel],
        output_dir: Union[str, Path] = ".",
        session_manager: Optional[AsyncSessionManager] = None,
    ) -> None:
        """Initialize TorrentSession with torrent data and output directory."""
        self.config = get_config()
        self.torrent_data = torrent_data
        self.output_dir = Path(output_dir)
        self.session_manager = session_manager
        self.logger = get_logger(__name__)
        self.extension_manager = getattr(session_manager, "extension_manager", None)

        # Core components — download_manager owns the canonical piece_manager.
        self._normalized_td = self._normalize_torrent_data(torrent_data)
        self.download_manager = AsyncDownloadManager(torrent_data, str(output_dir))
        if self.download_manager.piece_manager is None:
            init_err = getattr(self.download_manager, "_init_error", None)
            msg = f"Download manager piece manager failed to initialize: {init_err}"
            raise RuntimeError(msg)
        self.piece_manager = self.download_manager.piece_manager
        self.file_selection_manager: Optional[FileSelectionManager] = None
        self.ensure_file_selection_manager()

        # Note: Pass session_manager to AsyncTrackerClient
        # This ensures it uses the daemon's initialized UDP tracker client
        # instead of creating a new one, preventing WinError 10048
        self.tracker = AsyncTrackerClient(session_manager=session_manager)

        # Note: Register immediate connection callback for tracker responses
        # This connects peers IMMEDIATELY when tracker responses arrive, before announce loop
        # Note: Callback will be registered in start() after components are initialized
        self.pex_manager: Optional[AsyncPexManager] = None
        self.checkpoint_manager = CheckpointManager(self.config.disk)

        # Initialize checkpoint controller (will be fully initialized after ctx is created)
        self.checkpoint_controller: Optional[CheckpointController] = None

        # Note: Timestamp to track when tracker peers are being connected
        # This prevents DHT from starting until tracker connections complete
        # Use timestamp instead of boolean to handle multiple concurrent callbacks
        self._tracker_peers_connecting_until: Optional[float] = None  # type: ignore[attr-defined]
        self._tracker_immediate_connection_cooldown_until: Optional[float] = None
        self._tracker_immediate_connection_cooldown_reason: Optional[str] = None
        self._tracker_immediate_connection_cooldown_by_tracker: dict[str, float] = {}
        _disc = getattr(self.config, "discovery", None)
        _mpt = int(getattr(self.config.network, "max_peers_per_torrent", 50) or 50)
        _burst_total = _mpt
        _burst_per_src = _mpt
        if _disc is not None:
            _burst_total = int(
                getattr(_disc, "tracker_immediate_connect_burst_total", _burst_total)
                or _burst_total
            )
            _burst_per_src = int(
                getattr(
                    _disc, "tracker_immediate_connect_burst_per_source", _burst_per_src
                )
                or _burst_per_src
            )
        _burst_total = min(_mpt, _burst_total)
        _burst_per_src = min(_mpt, _burst_per_src)
        self._tracker_immediate_connect_burst_per_source = max(
            1, min(512, _burst_per_src)
        )
        self._tracker_immediate_connect_burst_total = max(1, min(512, _burst_total))
        _win_s = 20.0
        _win_cap = 6
        if _disc is not None:
            _win_s = float(
                getattr(_disc, "tracker_immediate_connect_window_s", 20.0) or 20.0
            )
            _win_cap = int(
                getattr(_disc, "tracker_immediate_connect_window_cap", 6) or 6
            )
        self._tracker_immediate_connect_window_s = float(max(1.0, min(300.0, _win_s)))
        self._tracker_immediate_connect_window_cap = int(max(1, min(64, _win_cap)))
        self._tracker_immediate_connect_timestamps: deque[float] = deque(maxlen=64)
        _per_tracker_cooldown = True
        if _disc is not None:
            _per_tracker_cooldown = bool(
                getattr(_disc, "tracker_immediate_per_tracker_cooldown_enabled", True)
            )
        self._tracker_immediate_per_tracker_cooldown_enabled = _per_tracker_cooldown
        coalesce_window = 0.2
        if _disc is not None:
            coalesce_window = float(
                getattr(_disc, "tracker_discovery_coalesce_window_s", 0.2) or 0.2
            )
        self._tracker_discovery_coalesce_window_s = float(
            max(0.15, min(0.3, coalesce_window))
        )
        self._tracker_discovery_ingress_lock = asyncio.Lock()
        self._tracker_discovery_ingress_pending: dict[
            tuple[str, int], dict[str, Any]
        ] = {}
        self._tracker_discovery_ingress_task: Optional[asyncio.Task[None]] = None
        self._tracker_discovery_last_submit_monotonic: float = 0.0
        self._tracker_discovery_last_submit_status: Optional[str] = None
        self._tracker_discovery_last_queue_depth: Optional[int] = None
        self._tracker_discovery_pending_growth: int = 0
        self._tracker_discovery_last_pending_depth: int = 0
        # Last peer-manager pending queue depth after a tracker ingress flush/submit (PM only).
        self._tracker_discovery_last_pm_queue_depth: Optional[int] = None
        self._tracker_reentrant_non_progress_cycles: int = 0
        self._ingress_hold_drop_last_log_at: float = 0.0
        self._tracker_ingress_hold_buffer: dict[tuple[str, int], dict[str, Any]] = {}
        self._startup_candidate_store = EndpointCandidateStore(
            ttl_seconds=60.0,
            accepted_refresh_seconds=60.0,
            retry_base_seconds=0.5,
            max_candidates=2000,
        )
        self._dht_candidate_cache: dict[str, dict[str, Any]] = {}
        self._dht_candidate_cache_ttl_s: float = 180.0
        self._dht_candidate_promotion_cap: int = 12
        self._dht_candidate_promotion_cap_dht_only: int = 4
        self._dht_candidate_penalty_decay_s: float = 300.0
        self._last_immediate_zero_streak_log = 0
        self._last_tracker_metadata_fallback_at: float = 0.0
        self._tracker_metadata_fallback_in_progress: bool = False
        self._magnet_metadata_exchange_lock = asyncio.Lock()
        self._magnet_metadata_exchange_in_progress: bool = False
        self._last_magnet_metadata_exchange_attempt_at: float = 0.0
        self._magnet_metadata_exchange_failures: int = 0
        self._magnet_metadata_exchange_source: Optional[str] = None
        self._piece_map_revalidated_after_metadata: bool = False
        self._low_peers_since: Optional[float] = None
        self._low_peers_lock = asyncio.Lock()
        self._low_peer_recovery_suppressed_until: float = 0.0
        self._peer_count_low_recovery_task: Optional[asyncio.Task[None]] = None
        self._peer_count_low_recovery_tasks_by_info_hash: dict[
            str, asyncio.Task[None]
        ] = {}
        self._peer_count_low_recovery_started_monotonic: dict[str, float] = {}
        self._recovery_batch_wait_force_count: int = 0
        self._recovery_dht_batch_defer_cycles: int = max(
            1,
            int(
                getattr(
                    self.config.network,
                    "recovery_dht_batch_defer_cycles",
                    4,
                )
                or 4
            ),
        )
        self._swarm_requestable_deficit_since: Optional[float] = None
        self._recovery_dht_escalation_last_monotonic: float = 0.0
        self._recovery_requestable_deficit_window_s: float = float(
            getattr(
                self.config.network,
                "recovery_requestable_deficit_window_s",
                12.0,
            )
            or 12.0,
        )
        self._recovery_dht_escalation_cooldown_s: float = float(
            getattr(
                self.config.network,
                "recovery_dht_escalation_cooldown_s",
                10.0,
            )
            or 10.0,
        )
        self._swarm_connect_phase_started_monotonic: Optional[float] = None
        self._ramp_metrics: Optional[Any] = None
        # Task tracking for piece verification and download completion
        # These are sets to track asyncio tasks and prevent garbage collection
        self._piece_verified_tasks: set[asyncio.Task[None]] = set()
        self._download_complete_tasks: set[asyncio.Task[None]] = set()
        # Bound concurrent piece-verified handlers (disk writes + HAVE
        # broadcasts); without this, dozens of handlers ran at once during
        # bursts and starved the event loop (measured in asyncio dumps).
        self._piece_verified_semaphore = asyncio.Semaphore(4)
        self._last_piece_checkpoint_monotonic: float = 0.0

        # Session state
        if isinstance(torrent_data, TorrentInfoModel):
            name = torrent_data.name
            info_hash = torrent_data.info_hash
        else:
            name = torrent_data.get("name") or torrent_data.get("file_info", {}).get(
                "name",
                "Unknown",
            )
            info_hash = torrent_data["info_hash"]
        torrent_info_for_session = self._get_torrent_info(self.torrent_data)
        self.swarm_id = (
            torrent_info_for_session.swarm_id
            if torrent_info_for_session and torrent_info_for_session.swarm_id
            else None
        )

        # Note: Normalize info_hash to exactly 20 bytes (SHA-1 length)
        # Truncate if too long, pad with zeros if too short, and log warnings
        if isinstance(info_hash, str):
            # Convert hex string to bytes
            try:
                info_hash = bytes.fromhex(info_hash)
            except ValueError as e:
                self.logger.exception("Invalid info_hash hex string: %s", info_hash)
                msg = f"Invalid info_hash hex string: {info_hash}"
                raise ValueError(msg) from e

        if not isinstance(info_hash, bytes):
            error_msg = f"info_hash must be bytes, got {type(info_hash)}"
            self.logger.error(error_msg)
            raise TypeError(error_msg)

        original_length = len(info_hash)
        if original_length > INFO_HASH_LENGTH:
            # Truncate to 20 bytes and log warning
            self.logger.warning(
                "info_hash too long (%d bytes), truncating to %d bytes",
                original_length,
                INFO_HASH_LENGTH,
            )
            info_hash = info_hash[:INFO_HASH_LENGTH]
        elif original_length < INFO_HASH_LENGTH:
            # Pad with zeros to 20 bytes and log warning
            self.logger.warning(
                "info_hash too short (%d bytes), padding with zeros to %d bytes",
                original_length,
                INFO_HASH_LENGTH,
            )
            info_hash = info_hash + b"\x00" * (INFO_HASH_LENGTH - original_length)

        # Track announce count for aggressive initial discovery
        self._announce_count = 0

        self.info = TorrentSessionInfo(
            info_hash=info_hash,
            name=name,
            output_dir=str(output_dir),
            added_time=time.time(),
            swarm_id=self.swarm_id,
        )
        self._peer_count_low_handler: Any = self._create_peer_count_low_handler()

        # Source tracking for checkpoint metadata
        self.torrent_file_path: Optional[str] = None
        self.magnet_uri: Optional[str] = None

        # Background tasks
        self._task_supervisor = TaskSupervisor()
        self._announce_task: Optional[asyncio.Task[None]] = None
        self._status_task: Optional[asyncio.Task[None]] = None
        self._checkpoint_task: Optional[asyncio.Task[None]] = None
        self._seeding_stats_task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()
        self._stopped = False  # Flag for incoming peer queue processor
        self._swarm_auth_trust_store: Optional[Any] = None
        self._swarm_auth_revocation_cache: Optional[Any] = None
        self._swarm_auth_trust_store_parse_error: bool = False
        self._swarm_auth_revocation_parse_error: bool = False
        self._swarm_auth_last_trust_store_reload: float = 0.0
        self._swarm_auth_last_revocation_reload: float = 0.0
        self._swarm_auth_material_refresh_task: Optional[asyncio.Task[None]] = None

        # Note: Initialize incoming peer handler and queue
        # This allows the TCP server to route incoming connections to this session
        from ccbt.session.incoming import IncomingPeerHandler

        self._incoming_peer_queue: asyncio.Queue[
            tuple[
                asyncio.StreamReader,
                asyncio.StreamWriter,
                Any,  # Handshake
                str,  # peer_ip
                int,  # peer_port
                InboundProtocolKind,  # Protocol classification
            ]
        ] = asyncio.Queue()
        self._incoming_peer_handler = IncomingPeerHandler(self)
        self._incoming_queue_task: Optional[asyncio.Task[None]] = None

        # Checkpoint state
        self.checkpoint_loaded = False
        self.resume_from_checkpoint = False

        # Callbacks
        self.on_status_update: Callable[[dict[str, Any]], None] | None = None
        self.on_complete: Callable[[], None] | None = None
        self.on_error: Callable[[Exception], None] | None = None

        # Cached status for synchronous property access
        # Updated periodically by _status_loop
        self._cached_status: dict[str, Any] = {}

        # Peer discovery metrics used by PeerConnectionHelper and diagnostics.
        self._peer_discovery_metrics: dict[str, Any] = {
            "peers_discovered_by_source": {
                "tracker": 0,
                "dht": 0,
                "pex": 0,
                "lsd": 0,
                "incoming": 0,
                "unknown": 0,
            },
            "connection_attempts": 0,
            "connection_successes": 0,
            "connection_failures": 0,
            "peers_returned_by_source": {
                "tracker": 0,
                "dht": 0,
                "pex": 0,
                "lsd": 0,
                "incoming": 0,
                "unknown": 0,
            },
            "peers_converted_to_attempts_by_source": {
                "tracker": 0,
                "dht": 0,
                "pex": 0,
                "lsd": 0,
                "incoming": 0,
                "unknown": 0,
            },
            "usable_peers_formed_by_source": {
                "tracker": 0,
                "dht": 0,
                "pex": 0,
                "lsd": 0,
                "incoming": 0,
                "unknown": 0,
            },
            "usable_live_peers_by_source": {
                "tracker": 0,
                "dht": 0,
                "pex": 0,
                "lsd": 0,
                "incoming": 0,
                "unknown": 0,
            },
            "payload_capable_live_peers_by_source": {
                "tracker": 0,
                "dht": 0,
                "pex": 0,
                "lsd": 0,
                "incoming": 0,
                "unknown": 0,
            },
            "metadata_starvation_started_at": 0.0,
            "metadata_starvation_seconds": 0.0,
            "metadata_exchange_attempts": 0,
            "metadata_exchange_successes": 0,
            "metadata_exchange_failures": 0,
            "metadata_exchange_last_source": "",
            "metadata_exchange_last_error": "",
            "last_peer_discovery_time": 0.0,
            "last_recovery_state": {},
            "last_peer_count_low_recovery_cycle": {},
            "fail_fast_triggered_count": 0,
            "fail_fast_skipped_count": 0,
            "fail_fast_last_reason": "",
            "fail_fast_reason_counts": {},
            "zero_active_batch_streak": 0,
            # Phase 9 peer discovery telemetry (see peer_discovery_telemetry.py).
            "connect_submit_total_by_status": {},
            "connect_reentrant_queued_total": 0,
            "batch_owner_state_transition_total": {},
            "dht_deferral_state_transition_total": {},
            "pending_resume_edge_trigger_total": {},
            "pending_resume_suppressed_inflight_only_total": 0,
            "pending_connect_queue_depth_gauge": 0,
            "pending_connect_queue_oldest_age_s_gauge": 0.0,
            "pending_connect_queue_depth_observations": [],
            "pending_connect_queue_age_observations_s": [],
            "time_to_first_requestable_s": None,
            "time_to_first_productive_s": None,
            "time_to_first_piece_s": None,
            "time_to_10pct_s": None,
            "time_to_50pct_s": None,
            "time_to_90pct_s": None,
            "duplicate_bytes": 0,
            "duplicate_requests": 0,
            "cancels_sent": 0,
            "requestable_series": [],
            "dht_candidate_cache_new_entry_total": 0,
            "dht_candidate_cache_refresh_total": 0,
            "dht_candidate_promotion_selected_total": 0,
            "deprecated_private_pending_resume_reason_total": {},
            # Tracker ingress coalescer size (keys in _tracker_discovery_ingress_pending).
            "ingress_coalescer_depth": 0,
            # Peer-manager outbound pending connect queue (canonical backlog for gating).
            "outbound_pending_peer_queue_depth": 0,
            # Deprecated: mirrors outbound_pending_peer_queue_depth only (legacy dashboards
            # mixed this with coalescer depth — do not write coalescer cardinality here).
            "pending_depth": 0,
        }

        # Discovery controller is initialized lazily by DHT setup.
        self.discovery_controller = None

        # Extract is_private flag for DHT discovery (BEP 27)
        # Use extract_is_private utility to handle both dict and TorrentInfoModel,
        # including checking info dict for private field
        from ccbt.session.torrent_utils import extract_is_private

        self.is_private = extract_is_private(torrent_data)

        # Per-torrent configuration options (overrides global config for this torrent)
        # These are set via UI or API and applied during session.start()
        # Initialize with global defaults, which can be overridden per-torrent
        self.options: dict[str, Any] = {}
        if self.config.per_torrent_defaults:
            defaults_dict = self.config.per_torrent_defaults.model_dump(
                exclude_none=True
            )
            # Type cast: model_dump() returns dict[str, Any], but type checker may not recognize it
            self.options.update(cast("dict[str, Any]", defaults_dict))  # type: ignore[arg-type]

        # Create session context for controllers (composition root)
        # Use normalized torrent_data which is always dict[str, Any]
        self.ctx = SessionContext(
            config=self.config,
            torrent_data=self._normalized_td,
            output_dir=self.output_dir,
            info=self.info,
            session_manager=self.session_manager,
            logger=self.logger,
            piece_manager=self.piece_manager,
            peer_manager=None,  # Set later in start()
            tracker=self.tracker,
            dht_client=None,  # Set later if DHT initialized
            checkpoint_manager=self.checkpoint_manager,
            download_manager=self.download_manager,
            file_selection_manager=self.file_selection_manager,
        )
        # Initialize lifecycle controller for start/pause/resume/stop sequencing
        self.lifecycle_controller = LifecycleController(self.ctx, self._task_supervisor)
        # Initialize status aggregator
        self.status_aggregator = StatusAggregator(self)

        # Initialize checkpoint controller
        self.checkpoint_controller = CheckpointController(
            self.ctx, self._task_supervisor, self.checkpoint_manager
        )

    def _apply_per_torrent_options(self) -> None:
        """Apply per-torrent configuration options, overriding global config.

        This method applies per-torrent settings like piece_selection,
        max_peers_per_torrent, streaming_mode, etc. to the appropriate components.
        """
        # Apply piece selection strategy if set
        if "piece_selection" in self.options:
            piece_selection = self.options["piece_selection"]
            if hasattr(self.piece_manager, "selection_strategy"):
                try:
                    from ccbt.models import PieceSelectionStrategy

                    # Convert string to enum if needed
                    if isinstance(piece_selection, str):
                        piece_selection = PieceSelectionStrategy(piece_selection)
                    self.piece_manager.selection_strategy = piece_selection  # type: ignore[assignment]
                    self.logger.debug(
                        "Applied per-torrent piece_selection: %s", piece_selection
                    )
                except (ValueError, AttributeError) as e:
                    self.logger.warning(
                        "Invalid piece_selection '%s': %s, using global default",
                        piece_selection,
                        e,
                    )
            # Also try setting via config if available
            if hasattr(self.piece_manager, "config") and hasattr(
                self.piece_manager.config, "strategy"
            ):
                try:
                    from ccbt.models import PieceSelectionStrategy

                    if isinstance(piece_selection, str):
                        piece_selection = PieceSelectionStrategy(piece_selection)
                    self.piece_manager.config.strategy.piece_selection = piece_selection
                except (ValueError, AttributeError):
                    pass

        # Apply streaming mode if set
        if "streaming_mode" in self.options:
            streaming_mode = bool(self.options["streaming_mode"])
            if hasattr(self.piece_manager, "streaming_mode"):
                self.piece_manager.streaming_mode = streaming_mode  # type: ignore[assignment]
                self.logger.debug(
                    "Applied per-torrent streaming_mode: %s", streaming_mode
                )

        # Apply sequential window size if set
        if "sequential_window_size" in self.options:
            seq_window = int(self.options["sequential_window_size"])
            if seq_window > 0 and hasattr(self.piece_manager, "sequential_window_size"):
                self.piece_manager.sequential_window_size = seq_window  # type: ignore[assignment]
                self.logger.debug(
                    "Applied per-torrent sequential_window_size: %s", seq_window
                )

        # Apply per-torrent protocol encryption override for peer sessions
        if (enable_encryption := self.options.get("enable_encryption")) is not None:
            self._normalized_td["enable_encryption"] = enable_encryption
            if isinstance(self.torrent_data, dict):
                self.torrent_data["enable_encryption"] = enable_encryption
            self.logger.debug(
                "Applied per-torrent enable_encryption override: %s", enable_encryption
            )

        # Note: max_peers_per_torrent is applied when peer manager is created
        # (see peer manager initialization below)

    def apply_per_torrent_options(self) -> None:
        """Apply per-torrent configuration options (public API).

        This is a public wrapper around _apply_per_torrent_options() to allow
        external code (e.g., session adapters) to apply options without accessing
        private members.

        See _apply_per_torrent_options() for implementation details.
        """
        self._apply_per_torrent_options()

    def ensure_file_selection_manager(self) -> bool:
        """Ensure file selection manager exists and is wired into dependent components."""
        if self.file_selection_manager:
            return True

        torrent_info = get_torrent_info(self.torrent_data, self.logger)
        return self._attach_file_selection_manager(torrent_info)

    def _attach_file_selection_manager(
        self,
        torrent_info: Optional[TorrentInfoModel],
    ) -> bool:
        """Attach a file selection manager if torrent metadata is available."""
        if not torrent_info or not getattr(torrent_info, "files", None):
            return False

        try:
            self.file_selection_manager = FileSelectionManager(torrent_info)
        except Exception:
            self.logger.debug(
                "Failed to initialize file selection manager for %s",
                torrent_info.name if torrent_info else "unknown torrent",
                exc_info=True,
            )
            return False

        if self.piece_manager:
            self.piece_manager.file_selection_manager = self.file_selection_manager

        # Emit METADATA_READY event when file selection manager is successfully attached
        if self.file_selection_manager:
            try:
                from ccbt.daemon.ipc_protocol import FileInfo
                from ccbt.utils.events import Event, emit_event

                # Build file list
                files = []
                for file_index, file_info in enumerate(torrent_info.files):
                    if file_info.is_padding:
                        continue
                    state = self.file_selection_manager.get_file_state(file_index)
                    files.append(
                        FileInfo(
                            index=file_index,
                            name=file_info.name,
                            size=file_info.length,
                            selected=state.selected if state else True,
                            priority=state.priority.name if state else "normal",
                            progress=state.progress if state else 0.0,
                            attributes=None,
                        )
                    )

                # Emit event (using string value, will be bridged to IPC EventType)
                _ = asyncio.create_task(  # noqa: RUF006
                    emit_event(
                        Event(
                            event_type="metadata_ready",
                            data={
                                "info_hash": self.info.info_hash.hex()
                                if hasattr(self, "info") and self.info
                                else "",
                                "name": torrent_info.name
                                if hasattr(torrent_info, "name")
                                else "",
                                "file_count": len(files),
                                "total_size": torrent_info.total_length
                                if hasattr(torrent_info, "total_length")
                                else 0,
                                "files": [f.model_dump() for f in files],
                            },
                        )
                    )
                )
            except Exception as e:
                self.logger.debug("Failed to emit METADATA_READY event: %s", e)

        return True

    def _get_torrent_info(
        self,
        torrent_data: Union[dict[str, Any], TorrentInfoModel],
    ) -> Optional[TorrentInfoModel]:
        """Get TorrentInfo from torrent data.

        Args:
            torrent_data: Torrent data in dict or TorrentInfoModel format

        Returns:
            TorrentInfoModel if conversion successful, None otherwise

        """
        return get_torrent_info(torrent_data, self.logger)

    async def _apply_magnet_file_selection_if_needed(self) -> None:
        """Apply file selection from magnet URI indices if available (BEP 53).

        This method recreates the file selection manager if it's missing and applies
        file selection from magnet_info. It skips single-file torrents.
        """
        # Check if magnet_info exists
        if not hasattr(self, "magnet_info") or not self.magnet_info:
            return

        # Get torrent info to check file count
        torrent_info = get_torrent_info(self.torrent_data, self.logger)
        if not torrent_info or not torrent_info.files:
            return

        # Skip single-file torrents (no selection needed)
        num_files = len(torrent_info.files)
        if num_files <= 1:
            return

        # Note: Recreate file selection manager if missing
        # This can happen when metadata is fetched after session creation
        if not self.file_selection_manager:
            # Recreate from current torrent_data
            torrent_info = get_torrent_info(self.torrent_data, self.logger)
            if torrent_info:
                self._attach_file_selection_manager(torrent_info)

        # Ensure file selection manager exists
        if not self.file_selection_manager:
            return

        # Apply magnet file selection using MagnetHandler

        magnet_handler = MagnetHandler(self)
        await magnet_handler.apply_file_selection()

    async def apply_magnet_file_selection_if_needed(self) -> None:
        """Apply file selection from magnet URI (BEP 53). Public API for DHT/session callers."""
        await self._apply_magnet_file_selection_if_needed()

    def _normalize_torrent_data(
        self,
        td: Union[dict[str, Any], TorrentInfoModel],
    ) -> dict[str, Any]:
        """Convert TorrentInfoModel or legacy dict into a normalized dict expected by piece manager.

        Returns a dict with keys: 'file_info', 'pieces_info', and minimal metadata.
        """
        if isinstance(td, dict):
            # Assume already using legacy dict shape or at least includes needed fields
            # Best-effort fill pieces_info / file_info if missing
            pieces_info = td.get("pieces_info")
            file_info = td.get("file_info")
            result: dict[str, Any] = dict(td)

            # Note: Rebuild invalid pieces_info from legacy fields
            # Check if pieces_info exists but is invalid (missing required fields)
            if pieces_info is not None:
                if (
                    not isinstance(pieces_info, dict)
                    or not all(
                        key in pieces_info
                        for key in ["piece_hashes", "piece_length", "num_pieces"]
                    )
                ) and ("pieces" in td and "piece_length" in td and "num_pieces" in td):
                    # Rebuild from available legacy data
                    result["pieces_info"] = {
                        "piece_hashes": td.get(
                            "pieces",
                            pieces_info.get("piece_hashes", [])
                            if isinstance(pieces_info, dict)
                            else [],
                        ),
                        "piece_length": td.get(
                            "piece_length",
                            pieces_info.get("piece_length", 0)
                            if isinstance(pieces_info, dict)
                            else 0,
                        ),
                        "num_pieces": td.get(
                            "num_pieces",
                            pieces_info.get("num_pieces", 0)
                            if isinstance(pieces_info, dict)
                            else 0,
                        ),
                        "total_length": td.get(
                            "total_length",
                            pieces_info.get("total_length", 0)
                            if isinstance(pieces_info, dict)
                            else 0,
                        ),
                    }
            elif (
                not pieces_info
                and "pieces" in td
                and "piece_length" in td
                and "num_pieces" in td
            ):
                # Build pieces_info from legacy fields
                result["pieces_info"] = {
                    "piece_hashes": td.get("pieces", []),
                    "piece_length": td.get("piece_length", 0),
                    "num_pieces": td.get("num_pieces", 0),
                    "total_length": td.get("total_length", 0),
                }

            if not file_info:
                # Try to get total_length from pieces_info first, then top level
                total_length = 0
                if pieces_info and isinstance(pieces_info, dict):
                    total_length = pieces_info.get("total_length", 0)
                if total_length == 0:
                    total_length = td.get("total_length", 0)
                result.setdefault(
                    "file_info",
                    {"total_length": total_length},
                )
            return result
        # TorrentInfoModel
        result = {
            "name": td.name,
            "info_hash": td.info_hash,
            "pieces_info": {
                "piece_hashes": list(td.pieces),
                "piece_length": td.piece_length,
                "num_pieces": td.num_pieces,
                "total_length": td.total_length,
            },
            "file_info": {
                "total_length": td.total_length,
            },
        }
        # Preserve tracker-related fields if they exist in TorrentInfoModel
        if hasattr(td, "announce") and td.announce:
            result["announce"] = td.announce
        if hasattr(td, "announce_list") and td.announce_list:
            result["announce_list"] = td.announce_list
        # Note: Preserve v2 fields (BEP 52) if present
        if hasattr(td, "meta_version") and td.meta_version:
            result["meta_version"] = td.meta_version
        if hasattr(td, "piece_layers") and td.piece_layers:
            result["piece_layers"] = td.piece_layers
        if hasattr(td, "file_tree") and td.file_tree:
            result["file_tree"] = td.file_tree
        return result

    def _should_prompt_for_resume(self) -> bool:
        """Determine if we should prompt user for resume."""
        # Only prompt if auto_resume is disabled and we're in interactive mode
        return not self.config.disk.auto_resume

    def _validate_announce_urls(self) -> bool:
        """Validate that torrent has at least one announce URL.

        For magnet links, allow starting even without announce URLs since they
        can use DHT for peer discovery. Regular torrents require at least one tracker.

        Returns:
            True if at least one announce URL is present, or if it's a magnet link, False otherwise

        """
        torrent_data = self._normalized_td

        # Note: Allow magnet links to start without announce URLs
        # Magnet links can use DHT for peer discovery even without trackers
        is_magnet = torrent_data.get("is_magnet", False)
        if is_magnet:
            # Magnet links can proceed without announce URLs (will use DHT)
            # But if they have trackers, validate them
            pass  # Continue to validation below, but don't fail if empty

        # Check for single announce URL
        announce = torrent_data.get("announce")
        if announce and isinstance(announce, str) and announce.strip():
            return True

        # Check for announce_list (BEP 12 format: list[list[str]])
        announce_list = torrent_data.get("announce_list")
        if announce_list and isinstance(announce_list, list):
            # Check if it's a list of lists (BEP 12 format)
            if len(announce_list) > 0:
                for tier in announce_list:
                    if isinstance(tier, list) and len(tier) > 0:
                        # Check if any URL in this tier is non-empty
                        for url in tier:
                            if isinstance(url, str) and url.strip():
                                return True
                    elif isinstance(tier, str) and tier.strip():
                        # Flat list format (legacy)
                        return True
            # Check if it's a flat list of strings (legacy format)
            for url in announce_list:
                if isinstance(url, str) and url.strip():
                    return True

        # If it's a magnet link, allow starting without announce URLs (DHT will be used)
        return bool(is_magnet)

    def _schedule_peer_count_low_recovery(self, event_data: dict[str, Any]) -> None:
        """Schedule background peer_count_low recovery with local dedupe."""
        stale_recovery_s = float(
            getattr(
                getattr(self.config, "network", None),
                "peer_count_low_recovery_stale_after_s",
                90.0,
            )
            or 90.0
        )
        info_hash_raw = event_data.get("info_hash", "")
        if isinstance(info_hash_raw, bytes):
            info_hash_key = info_hash_raw.hex()
        else:
            info_hash_key = (
                str(info_hash_raw) if info_hash_raw else self.info.info_hash.hex()
            )
        existing_task = self._peer_count_low_recovery_tasks_by_info_hash.get(
            info_hash_key
        )
        if existing_task is not None and not existing_task.done():
            started = self._peer_count_low_recovery_started_monotonic.get(info_hash_key)
            if started is None:
                self.logger.warning(
                    "Cancelling peer_count_low recovery for %s (missing start timestamp)",
                    info_hash_key,
                )
                existing_task.cancel()
                self._peer_count_low_recovery_tasks_by_info_hash.pop(
                    info_hash_key, None
                )
                self._peer_count_low_recovery_started_monotonic.pop(info_hash_key, None)
            else:
                age_s = time.monotonic() - started
                # If we are stuck in an active-but-non-requestable deficit window, allow
                # urgent retrigger instead of suppressing all peer_count_low events.
                deficit_since = self._swarm_requestable_deficit_since
                deficit_window_s = float(
                    getattr(
                        self.config.discovery,
                        "recovery_requestable_deficit_window_s",
                        20.0,
                    )
                    or 20.0
                )
                urgent_deficit = bool(
                    deficit_since is not None
                    and (time.monotonic() - deficit_since)
                    >= max(2.0, deficit_window_s * 0.5)
                )
                if age_s < stale_recovery_s:
                    if urgent_deficit:
                        self.logger.warning(
                            "Replacing in-flight peer_count_low recovery for %s due to persistent requestable deficit "
                            "(age %.1fs, deficit_window %.1fs)",
                            info_hash_key,
                            age_s,
                            deficit_window_s,
                        )
                        existing_task.cancel()
                        self._peer_count_low_recovery_tasks_by_info_hash.pop(
                            info_hash_key, None
                        )
                        self._peer_count_low_recovery_started_monotonic.pop(
                            info_hash_key, None
                        )
                    else:
                        self.logger.debug(
                            "Peer-count-low recovery already in progress for %s; skipping redundant scheduling",
                            info_hash_key,
                        )
                        return
                else:
                    self.logger.warning(
                        "Replacing stale peer_count_low recovery for %s (age %.1fs >= %.1fs)",
                        info_hash_key,
                        age_s,
                        stale_recovery_s,
                    )
                    existing_task.cancel()
                    self._peer_count_low_recovery_tasks_by_info_hash.pop(
                        info_hash_key, None
                    )
                    self._peer_count_low_recovery_started_monotonic.pop(
                        info_hash_key, None
                    )
        elif existing_task is not None and existing_task.done():
            self._peer_count_low_recovery_tasks_by_info_hash.pop(info_hash_key, None)
            self._peer_count_low_recovery_started_monotonic.pop(info_hash_key, None)

        self._peer_count_low_recovery_task = self._task_supervisor.create_task(
            self._recover_from_peer_count_low(event_data),
            name=f"peer_count_low_recovery-{self.info.name}",
        )
        self._peer_count_low_recovery_tasks_by_info_hash[info_hash_key] = (
            self._peer_count_low_recovery_task
        )
        self._peer_count_low_recovery_started_monotonic[info_hash_key] = (
            time.monotonic()
        )
        self._peer_count_low_recovery_task.add_done_callback(
            lambda task, key=info_hash_key: self._clear_peer_count_low_recovery_task(
                task, key
            )
        )

    def _create_peer_count_low_handler(self) -> Any:
        """Create a lightweight peer-count-low event handler."""

        class _PeerCountLowHandler:
            def __init__(self, session: AsyncTorrentSession, name: str) -> None:
                self.session = session
                self.name = name

            def can_handle(self, event: object) -> bool:
                event_type = getattr(event, "event_type", None)
                return event_type is None or event_type == "peer_count_low"

            async def handle(self, event: object) -> None:
                event_data = event.data if hasattr(event, "data") else {}
                if isinstance(event_data, dict):
                    normalized_event_data = event_data
                elif hasattr(event_data, "items"):
                    normalized_event_data = dict(event_data.items())  # type: ignore[misc]
                else:
                    normalized_event_data = {}
                maybe_awaitable = self.session._schedule_peer_count_low_recovery(
                    cast("dict[str, Any]", normalized_event_data)
                )
                if asyncio.iscoroutine(maybe_awaitable):
                    await maybe_awaitable

        return _PeerCountLowHandler(self, f"PeerCountLowHandler-{self.info.name}")

    def _clear_peer_count_low_recovery_task(
        self, task: asyncio.Task[None], info_hash_key: str
    ) -> None:
        """Clear background task reference after recovery processing ends."""
        if self._peer_count_low_recovery_tasks_by_info_hash.get(info_hash_key) is task:
            self._peer_count_low_recovery_tasks_by_info_hash.pop(info_hash_key, None)
        if self._peer_count_low_recovery_task is task:
            self._peer_count_low_recovery_task = None
        self._peer_count_low_recovery_started_monotonic.pop(info_hash_key, None)

    def _ensure_ramp_metrics(self) -> Optional[Any]:
        """Lazily bind ``RampMetrics`` to ``_swarm_connect_phase_started_monotonic``."""
        start = self._swarm_connect_phase_started_monotonic
        if start is None:
            return None
        ramp = getattr(self, "_ramp_metrics", None)
        if ramp is None or getattr(ramp, "started_monotonic", None) != float(start):
            from ccbt.performance.acceleration import RampMetrics

            ramp = RampMetrics(started_monotonic=float(start))
            self._ramp_metrics = ramp
        return ramp

    def _touch_swarm_usefulness_latency_metrics(
        self, requestable_peers: int, productive_peers: int
    ) -> None:
        """Record once-per-torrent time-to-first-requestable/productive (Phase 9)."""
        if not isinstance(self._peer_discovery_metrics, dict):
            return
        start = self._swarm_connect_phase_started_monotonic
        if start is None:
            return
        now = time.monotonic()
        elapsed = now - float(start)
        m = self._peer_discovery_metrics
        ramp = self._ensure_ramp_metrics()
        if ramp is not None:
            ramp.touch_requestable(requestable_peers, now=now)
            m["ramp_metrics"] = ramp.snapshot()
        if requestable_peers > 0 and m.get("time_to_first_requestable_s") is None:
            m["time_to_first_requestable_s"] = elapsed
            with contextlib.suppress(Exception):
                get_metrics_collector().record_histogram(
                    "peer_discovery_time_to_first_requestable_s",
                    float(elapsed),
                )
        if productive_peers > 0 and m.get("time_to_first_productive_s") is None:
            m["time_to_first_productive_s"] = elapsed
            with contextlib.suppress(Exception):
                get_metrics_collector().record_histogram(
                    "peer_discovery_time_to_first_productive_s",
                    float(elapsed),
                )
        if requestable_peers >= 0:
            series = m.setdefault("requestable_series", [])
            if isinstance(series, list) and (
                not series or series[-1][1] != requestable_peers
            ):
                series.append([round(float(elapsed), 3), int(requestable_peers)])
                del series[:-200]

    def _touch_piece_progress_metrics(self) -> None:
        """Record time-to-first-piece and percent-complete milestones."""
        if not isinstance(self._peer_discovery_metrics, dict):
            return
        start = self._swarm_connect_phase_started_monotonic
        if start is None or self.piece_manager is None:
            return
        verified = getattr(self.piece_manager, "verified_pieces", None)
        total = int(getattr(self.piece_manager, "num_pieces", 0) or 0)
        if verified is None or total <= 0:
            return
        now = time.monotonic()
        elapsed = now - float(start)
        m = self._peer_discovery_metrics
        ramp = self._ensure_ramp_metrics()
        if len(verified) > 0:
            if ramp is not None:
                ramp.touch_first_piece(now=now)
            if m.get("time_to_first_piece_s") is None:
                m["time_to_first_piece_s"] = elapsed
                with contextlib.suppress(Exception):
                    get_metrics_collector().record_histogram(
                        "peer_discovery_time_to_first_piece_s", float(elapsed)
                    )
        fraction = len(verified) / total
        if ramp is not None:
            ramp.touch_progress(fraction, now=now)
            m["ramp_metrics"] = ramp.snapshot()
        for pct, key in (
            (10, "time_to_10pct_s"),
            (50, "time_to_50pct_s"),
            (90, "time_to_90pct_s"),
        ):
            if fraction * 100.0 >= pct and m.get(key) is None:
                m[key] = elapsed

    def _touch_requestable_deficit_clock(
        self, swarm_state: dict[str, Any], metadata_incomplete: bool
    ) -> None:
        """Track how long the swarm has been active-but-non-requestable for Phase 8 gating."""
        if metadata_incomplete:
            self._swarm_requestable_deficit_since = None
            return
        active = int(swarm_state.get("active_peers", 0) or 0)
        rq = int(swarm_state.get("requestable_peers", 0) or 0)
        prod = int(swarm_state.get("productive_peers", 0) or 0)
        min_peers = int(
            getattr(self.config.discovery, "min_peers_before_dht", 10) or 10
        )
        if active >= min_peers and rq == 0 and prod == 0:
            if self._swarm_requestable_deficit_since is None:
                self._swarm_requestable_deficit_since = time.monotonic()
        else:
            self._swarm_requestable_deficit_since = None

    @staticmethod
    def _recovery_should_bypass_escalation_gates(
        fail_fast_triggered: bool, fail_fast_reason: str
    ) -> bool:
        """Fast paths (zero peers, stalls) may skip deficit persistence / cooldown."""
        if not fail_fast_triggered:
            return False
        if fail_fast_reason in {
            "critical_low_peer_deficit",
            "zero_peers",
            "piece_info_stall",
            "metadata_incomplete",
            "requestable_peer_deficit",
        }:
            return True
        return fail_fast_reason.startswith("low_peer_threshold_timeout")

    async def _recover_from_peer_count_low(self, event_data: dict[str, Any]) -> None:
        """Run the full peer_count_low recovery flow in a background task."""
        # Defaults so exception handlers always see bound names (and ty knows types).
        active_peer_count = 0
        productive_peers = 0
        requestable_peers = 0
        peers_with_piece_info = 0
        metadata_incomplete = False
        try:
            event_data = dict(event_data)
            info_hash = event_data.get("info_hash", "")
            active_peer_count = event_data.get("active_peer_count")
            if active_peer_count is None:
                active_peer_count = event_data.get("active_peers", 0)

            # Only handle events for this torrent
            if (
                info_hash
                and hasattr(self.info, "info_hash")
                and info_hash != self.info.info_hash.hex()
            ):
                recovery_summary = {
                    "tracker_outcome": "not_applicable",
                    "queued_peer_count": 0,
                    "dht_outcome": "not_applicable",
                    "retry_plan": "none",
                    "retry_in_s": 0.0,
                    "decision": "ignored",
                }
                self.logger.debug(
                    "peer_count_low recovery cycle summary for %s: tracker=%s, dht=%s, queued=%s(%d), retry=%s, retry_in=%.1fs, decision=%s, active=%s, productive=%s, requestable=%s, piece_info=%s",
                    self.info.name,
                    recovery_summary["tracker_outcome"],
                    bool(recovery_summary["queued_peer_count"]),
                    recovery_summary["queued_peer_count"],
                    recovery_summary["dht_outcome"],
                    recovery_summary["retry_plan"],
                    recovery_summary["retry_in_s"],
                    recovery_summary["decision"],
                    "n/a",
                    "n/a",
                    "n/a",
                    "n/a",
                )
                return  # Not for this torrent

            cycle_started = time.monotonic()
            recovery_summary: dict[str, Any] = {
                "tracker_outcome": "not_run",
                "queued_peer_count": 0,
                "dht_outcome": "not_started",
                "retry_plan": "none",
                "retry_in_s": 0.0,
                "decision": "running",
                "logged": False,
            }
            fail_fast_reason = "none"

            def _emit_recovery_cycle_summary(
                *,
                final_active: int,
                final_productive: int,
                final_requestable: int,
                final_piece_info: int,
                final_metadata_incomplete: bool,
                decision: str,
                retry_plan: str,
                retry_in_s: float,
                fail_fast_triggered: bool = False,
                fail_fast_reason: str = "none",
            ) -> None:
                if recovery_summary.get("logged", False):
                    return
                recovery_summary["logged"] = True
                recovery_summary["dht_outcome"] = recovery_summary.get(
                    "dht_outcome",
                    "not_started",
                )
                recovery_summary["decision"] = decision
                recovery_summary["retry_plan"] = retry_plan
                recovery_summary["retry_in_s"] = retry_in_s
                self.logger.debug(
                    "peer_count_low recovery cycle outcome for %s: tracker=%s, dht=%s, fail_fast=%s (%s), queued=%s(%d), retry=%s (%.1fs), final_state=(active=%d, productive=%d, requestable=%d, piece_info=%d, metadata_incomplete=%s), duration_ms=%.1f",
                    self.info.name,
                    recovery_summary["tracker_outcome"],
                    recovery_summary["dht_outcome"],
                    bool(fail_fast_triggered),
                    fail_fast_reason,
                    bool(recovery_summary.get("queued_peer_count", 0)),
                    recovery_summary["queued_peer_count"],
                    retry_plan,
                    retry_in_s,
                    final_active,
                    final_productive,
                    final_requestable,
                    final_piece_info,
                    final_metadata_incomplete,
                    (time.monotonic() - cycle_started) * 1000.0,
                )
                if isinstance(self._peer_discovery_metrics, dict):
                    metrics = self._peer_discovery_metrics
                    self._peer_discovery_metrics[
                        "last_peer_count_low_recovery_cycle"
                    ] = {
                        "completed_at": time.time(),
                        "decision": recovery_summary["decision"],
                        "tracker_outcome": recovery_summary.get(
                            "tracker_outcome", "not_started"
                        ),
                        "dht_outcome": recovery_summary.get(
                            "dht_outcome", "not_started"
                        ),
                        "queued_peer_count": int(
                            recovery_summary.get("queued_peer_count", 0)
                        ),
                        "retry_plan": str(retry_plan),
                        "retry_in_s": float(retry_in_s),
                        "final_active_peers": final_active,
                        "final_productive_peers": final_productive,
                        "final_requestable_peers": final_requestable,
                        "final_piece_info_peers": final_piece_info,
                        "final_metadata_incomplete": final_metadata_incomplete,
                        "fail_fast_triggered": bool(fail_fast_triggered),
                        "fail_fast_reason": fail_fast_reason,
                    }
                    reason_counts = dict(metrics.get("fail_fast_reason_counts", {}))
                    if fail_fast_triggered:
                        metrics["fail_fast_triggered_count"] = (
                            int(metrics.get("fail_fast_triggered_count", 0)) + 1
                        )
                        reason_counts[str(fail_fast_reason)] = (
                            int(reason_counts.get(fail_fast_reason, 0)) + 1
                        )
                    else:
                        metrics["fail_fast_skipped_count"] = (
                            int(metrics.get("fail_fast_skipped_count", 0)) + 1
                        )
                    metrics["fail_fast_last_reason"] = fail_fast_reason
                    metrics["fail_fast_reason_counts"] = reason_counts

            self.logger.debug(
                "Received peer_count_low event (active peers: %d). Checking if tracker peers are connecting before starting DHT...",
                active_peer_count,
            )

            swarm_state = await self._get_swarm_recovery_state()
            metadata_incomplete = bool(swarm_state["metadata_incomplete"])
            active_peer_count = int(swarm_state["active_peers"])
            productive_peers = int(swarm_state["productive_peers"])
            requestable_peers = int(swarm_state["requestable_peers"])
            peers_with_piece_info = int(swarm_state["peers_with_piece_info"])
            active_block_requests = int(swarm_state["active_block_requests"])
            self.logger.debug(
                "peer_count_low recovery state: active=%d, productive=%d, requestable=%d, piece_info=%d, active_requests=%d, metadata_incomplete=%s",
                active_peer_count,
                productive_peers,
                requestable_peers,
                peers_with_piece_info,
                active_block_requests,
                metadata_incomplete,
            )
            self._touch_requestable_deficit_clock(swarm_state, metadata_incomplete)
            tracker_handoff_timeout_s = max(
                6.0,
                min(float(self.config.network.tracker_timeout), 18.0),
            )
            dht_query_timeout_s = max(
                8.0,
                float(self.config.network.fail_fast_dht_timeout),
            )
            fast_recovery = self._swarm_requires_fast_recovery(swarm_state)

            min_peers_before_dht = getattr(
                self.config.discovery,
                "min_peers_before_dht",
                10,
            )
            target_requestable_peers = max(
                1,
                int(
                    getattr(
                        self.config.discovery,
                        "target_requestable_peers",
                        12,
                    )
                    or 12
                ),
            )
            enable_fail_fast = getattr(
                self.config.network,
                "enable_fail_fast_dht",
                True,
            )
            fail_fast_timeout = getattr(
                self.config.network,
                "fail_fast_dht_timeout",
                30.0,
            )
            low_peer_threshold = self._low_peer_threshold()
            low_peer_window = self._low_peer_suppression_window_s()
            low_peer_state = (
                not metadata_incomplete and active_peer_count <= low_peer_threshold
            )
            if low_peer_state and low_peer_window > 0.0:
                low_peer_recovery_now = time.monotonic()
                if low_peer_recovery_now < self._low_peer_recovery_suppressed_until:
                    remaining_s = max(
                        0.0,
                        self._low_peer_recovery_suppressed_until
                        - low_peer_recovery_now,
                    )
                    self.logger.debug(
                        "🧱 DHT SKIP: Low-peer recovery for %s is suppressed for %.1fs more",
                        self.info.name,
                        remaining_s,
                    )
                    _emit_recovery_cycle_summary(
                        final_active=active_peer_count,
                        final_productive=productive_peers,
                        final_requestable=requestable_peers,
                        final_piece_info=peers_with_piece_info,
                        final_metadata_incomplete=metadata_incomplete,
                        decision="suppressed",
                        retry_plan="suppress_until_low_peer_window",
                        retry_in_s=remaining_s,
                        fail_fast_triggered=False,
                        fail_fast_reason="suppressed_low_peer_window",
                    )
                    return
            fail_fast_triggered = False
            current_time = time.monotonic()
            if (
                enable_fail_fast
                and active_peer_count < min_peers_before_dht
                and not metadata_incomplete
            ):
                async with self._low_peers_lock:
                    if self._low_peers_since is None:
                        self._low_peers_since = current_time
                        self.logger.debug(
                            "Recording low peers timestamp (DHT will trigger after %.1fs if still < %d peers)",
                            fail_fast_timeout,
                            min_peers_before_dht,
                        )

            # Note: Wait for connection batches to complete before starting DHT
            # User requirement: "peer count low checks should only start basically after the first batches of connections are exhausted"
            # Check if connection batches are currently in progress
            if hasattr(self, "download_manager") and self.download_manager:
                peer_manager = getattr(self.download_manager, "peer_manager", None)
                if peer_manager:
                    connection_batches_in_progress = getattr(
                        peer_manager,
                        "_dht_connect_deferral_active",
                        False,
                    )
                    if connection_batches_in_progress:
                        self.logger.debug(
                            "⏸️ DHT DELAY: Connection batches are in progress. Waiting for batches to complete before starting DHT..."
                        )
                        max_wait = self._recovery_wait_budget(
                            swarm_state,
                            base_wait=15.0,
                            fast_wait=min(fail_fast_timeout, 2.0),
                        )
                        check_interval = 2.0
                        waited = 0.0
                        while waited < max_wait:
                            await asyncio.sleep(check_interval)
                            waited += check_interval
                            connection_batches_in_progress = getattr(
                                peer_manager,
                                "_dht_connect_deferral_active",
                                False,
                            )
                            active_peer_count_during_wait = active_peer_count
                            if hasattr(peer_manager, "get_active_peers"):
                                with contextlib.suppress(Exception):
                                    active_peer_count_during_wait = len(
                                        peer_manager.get_active_peers()
                                    )
                            swarm_state = await self._get_swarm_recovery_state()
                            fast_recovery = self._swarm_requires_fast_recovery(
                                swarm_state
                            )
                            if (
                                connection_batches_in_progress
                                and active_peer_count_during_wait == 0
                            ):
                                self.logger.warning(
                                    "⏸️ DHT DELAY: Connection batches are still marked in progress but no active peers remain after %.1fs. Proceeding with DHT recovery now.",
                                    waited,
                                )
                                self._recovery_batch_wait_force_count = 0
                                break
                            if connection_batches_in_progress and fast_recovery:
                                self.logger.warning(
                                    "⏸️ DHT DELAY: Connection batches still in progress after %.1fs but swarm remains degraded (active=%d, productive=%d, requestable=%d, piece_info=%d). Proceeding with DHT recovery now.",
                                    waited,
                                    int(swarm_state.get("active_peers", 0)),
                                    int(swarm_state.get("productive_peers", 0)),
                                    int(swarm_state.get("requestable_peers", 0)),
                                    int(swarm_state.get("peers_with_piece_info", 0)),
                                )
                                self._recovery_batch_wait_force_count = 0
                                break
                            if not connection_batches_in_progress:
                                self.logger.debug(
                                    "✅ DHT DELAY: Connection batches completed after %.1fs. Proceeding with DHT discovery...",
                                    waited,
                                )
                                self._recovery_batch_wait_force_count = 0
                                break
                        else:
                            self.logger.warning(
                                "⏸️ DHT DELAY: Connection batches still in progress after %.1fs wait.",
                                max_wait,
                            )
                            self._recovery_batch_wait_force_count += 1
                            if (
                                self._recovery_batch_wait_force_count
                                < self._recovery_dht_batch_defer_cycles
                            ):
                                _emit_recovery_cycle_summary(
                                    final_active=active_peer_count,
                                    final_productive=productive_peers,
                                    final_requestable=requestable_peers,
                                    final_piece_info=peers_with_piece_info,
                                    final_metadata_incomplete=metadata_incomplete,
                                    decision="deferred_batch_owner_wait",
                                    retry_plan="batch_wait_retry",
                                    retry_in_s=float(check_interval),
                                    fail_fast_triggered=bool(fail_fast_triggered),
                                    fail_fast_reason=fail_fast_reason,
                                )
                                return
                            self.logger.warning(
                                "⏸️ DHT DELAY: batch-wait defer cap (%d/%d) reached; continuing recovery.",
                                self._recovery_batch_wait_force_count,
                                self._recovery_dht_batch_defer_cycles,
                            )
                            self._recovery_batch_wait_force_count = 0
                    else:
                        self._recovery_batch_wait_force_count = 0
                else:
                    self._recovery_batch_wait_force_count = 0

            # Note: Also check tracker peer connection timestamp (secondary check)
            # This ensures we wait for tracker responses to be processed
            tracker_peers_connecting_until = getattr(
                self, "_tracker_peers_connecting_until", None
            )
            if (
                tracker_peers_connecting_until
                and time.time() < tracker_peers_connecting_until
            ):
                wait_time = tracker_peers_connecting_until - time.time()
                tracker_window_low_state = (
                    int(swarm_state.get("active_peers", 0) or 0)
                    <= max(1, int(self._low_peer_threshold()))
                    and int(swarm_state.get("requestable_peers", 0) or 0) == 0
                    and int(swarm_state.get("productive_peers", 0) or 0) == 0
                    and int(swarm_state.get("peers_with_piece_info", 0) or 0) == 0
                )
                capped_wait = (
                    min(wait_time, 1.0) if fast_recovery else min(wait_time, 5.0)
                )
                if tracker_window_low_state:
                    capped_wait = min(capped_wait, 0.5)
                self.logger.debug(
                    "⏸️ DHT DELAY: Tracker peers are currently being connected. Waiting %.1fs before starting DHT to allow tracker connections to complete...",
                    capped_wait,
                )
                await asyncio.sleep(capped_wait)

            # Check if we have active peers now (tracker connections may have succeeded)
            if hasattr(self, "download_manager") and self.download_manager:
                current_active = active_peer_count
                current_requestable = requestable_peers
                current_productive = productive_peers
                current_piece_info = peers_with_piece_info
                peer_manager = getattr(
                    self.download_manager,
                    "peer_manager",
                    None,
                )
                if peer_manager and hasattr(
                    peer_manager,
                    "get_connection_summary",
                ):
                    with contextlib.suppress(Exception):
                        connection_summary = await peer_manager.get_connection_summary()
                        current_active = int(
                            connection_summary.get("active_connections", 0) or 0
                        )
                        current_requestable = int(
                            connection_summary.get("requestable_connections", 0) or 0
                        )
                        current_productive = int(
                            connection_summary.get("productive_connections", 0) or 0
                        )
                        current_piece_info = int(
                            connection_summary.get("peers_with_piece_info", 0) or 0
                        )
                elif peer_manager and hasattr(peer_manager, "get_active_peers"):
                    current_active = len(peer_manager.get_active_peers())
                swarm_state_post = await self._get_swarm_recovery_state()
                usable_path = bool(
                    swarm_state_post.get("has_usable_download_path", False)
                )
                strict_skip = bool(
                    getattr(
                        self.config.discovery,
                        "peer_count_low_skip_dht_requires_usable_path",
                        True,
                    )
                )
                skip_ok = current_requestable >= target_requestable_peers
                if strict_skip:
                    skip_ok = skip_ok and usable_path
                had_usable_before = (
                    requestable_peers > 0
                    or productive_peers > 0
                    or peers_with_piece_info > 0
                )
                became_more_usable = (
                    current_requestable > requestable_peers
                    or current_productive > productive_peers
                    or current_piece_info > peers_with_piece_info
                )
                if (
                    (
                        current_active > active_peer_count
                        or (not had_usable_before and skip_ok)
                        or became_more_usable
                    )
                    and not metadata_incomplete
                    and skip_ok
                ):
                    self.logger.debug(
                        "✅ DHT SKIP: Swarm became more usable after tracker connections (active=%d->%d, requestable=%d->%d, productive=%d->%d, piece_info=%d->%d). Skipping DHT for now.",
                        active_peer_count,
                        current_active,
                        requestable_peers,
                        current_requestable,
                        productive_peers,
                        current_productive,
                        peers_with_piece_info,
                        current_piece_info,
                    )
                    recovery_summary["tracker_outcome"] = (
                        _TrackerHandoffOutcome.TRACKER_HANDOFF_SUCCESS.value
                    )
                    _emit_recovery_cycle_summary(
                        final_active=current_active,
                        final_productive=current_productive,
                        final_requestable=current_requestable,
                        final_piece_info=current_piece_info,
                        final_metadata_incomplete=metadata_incomplete,
                        decision="skip_dht_after_tracker_success",
                        retry_plan="none",
                        retry_in_s=0.0,
                        fail_fast_triggered=bool(fail_fast_triggered),
                        fail_fast_reason=fail_fast_reason,
                    )
                    return  # Skip DHT if tracker peers connected successfully
                if current_active > active_peer_count and metadata_incomplete:
                    self.logger.debug(
                        "🧲 DHT CONTINUE: Active peer count increased from %d to %d, but metadata is still incomplete. Continuing DHT evaluation.",
                        active_peer_count,
                        current_active,
                    )
                active_peer_count = current_active
                requestable_peers = current_requestable
                productive_peers = current_productive
                peers_with_piece_info = current_piece_info

            # Degraded-state trigger: low peers (including zero) for > timeout => allow DHT
            if active_peer_count == 0 and not metadata_incomplete:
                fail_fast_triggered = True
                fail_fast_reason = "zero_peers"
                self.logger.warning(
                    "🚨 ZERO-PEER DHT: No active peers remain. Bypassing low-peer grace period and triggering immediate DHT recovery."
                )
            elif (
                not metadata_incomplete
                and peers_with_piece_info == 0
                and active_block_requests == 0
            ):
                fail_fast_triggered = True
                fail_fast_reason = "piece_info_stall"
                self.logger.warning(
                    "🚨 PIECE-INFO DHT: Active peers exist but none have advertised piece availability (active=%d, productive=%d, requestable=%d). Triggering DHT recovery immediately.",
                    active_peer_count,
                    productive_peers,
                    requestable_peers,
                )
            if enable_fail_fast and active_peer_count < min_peers_before_dht:
                if metadata_incomplete:
                    fail_fast_triggered = True
                    fail_fast_reason = "metadata_incomplete"
                    self.logger.debug(
                        "🧲 DHT FALLBACK: Metadata is still incomplete with only %d active peer(s). Allowing immediate DHT discovery.",
                        active_peer_count,
                    )
                elif active_peer_count <= low_peer_threshold:
                    fail_fast_triggered = True
                    fail_fast_reason = "critical_low_peer_deficit"
                    self.logger.warning(
                        "🚨 CRITICAL LOW-PEER DHT: Only %d active peer(s) remain "
                        "(critical threshold=%d, DHT target=%d). Running tracker "
                        "handoff and DHT recovery without the long low-peer grace.",
                        active_peer_count,
                        low_peer_threshold,
                        min_peers_before_dht,
                    )
                elif requestable_peers < target_requestable_peers:
                    fail_fast_triggered = True
                    fail_fast_reason = "requestable_peer_deficit"
                    self.logger.warning(
                        "🚨 REQUESTABLE-PEER DHT: Only %d requestable peer(s) "
                        "available (target=%d, active=%d). Running DHT recovery "
                        "without the low-peer grace.",
                        requestable_peers,
                        target_requestable_peers,
                        active_peer_count,
                    )
                elif not fail_fast_triggered:
                    async with self._low_peers_lock:
                        low_peers_since = self._low_peers_since
                        if low_peers_since is None:
                            self._low_peers_since = current_time
                        else:
                            time_at_low = current_time - low_peers_since
                            if time_at_low >= fail_fast_timeout:
                                fail_fast_triggered = True
                                fail_fast_reason = (
                                    f"low_peer_threshold_timeout:{time_at_low:.1f}s"
                                )
                                self.logger.warning(
                                    "🚨 DEGRADED DHT: Active peers (%d) below minimum (%d) for %.1fs. "
                                    "Triggering DHT discovery to prevent stall.",
                                    active_peer_count,
                                    min_peers_before_dht,
                                    time_at_low,
                                )
            elif active_peer_count >= min_peers_before_dht:
                async with self._low_peers_lock:
                    self._low_peers_since = None
                self._low_peer_recovery_suppressed_until = 0.0

            if active_peer_count < min_peers_before_dht and not fail_fast_triggered:
                if low_peer_state and low_peer_window > 0.0:
                    self._low_peer_recovery_suppressed_until = (
                        time.monotonic() + low_peer_window
                    )
                self.logger.debug(
                    "DHT skip: swarm still below DHT threshold (active=%d, productive=%d, requestable=%d, piece_info=%d; minimum=%d). "
                    "Skipping immediate DHT discovery to avoid blacklisting.",
                    active_peer_count,
                    productive_peers,
                    requestable_peers,
                    peers_with_piece_info,
                    min_peers_before_dht,
                )
                recovery_summary["dht_outcome"] = "skipped_below_threshold"
                _emit_recovery_cycle_summary(
                    final_active=active_peer_count,
                    final_productive=productive_peers,
                    final_requestable=requestable_peers,
                    final_piece_info=peers_with_piece_info,
                    final_metadata_incomplete=metadata_incomplete,
                    decision="skip_below_threshold",
                    retry_plan="wait_low_peer_window",
                    retry_in_s=(
                        low_peer_window
                        if (low_peer_state and low_peer_window > 0.0)
                        else 60.0
                    ),
                    fail_fast_triggered=False,
                    fail_fast_reason="under_threshold_wait",
                )
                return  # Skip DHT until we have minimum peers

            if fail_fast_triggered and active_peer_count < min_peers_before_dht:
                self.logger.debug(
                    "Preparing source-tier tracker handoff: trying tracker recovery before DHT fallback (active=%d, productive=%d, requestable=%d, piece_info=%d, threshold=%d)...",
                    active_peer_count,
                    productive_peers,
                    requestable_peers,
                    peers_with_piece_info,
                    min_peers_before_dht,
                )
            else:
                self.logger.debug(
                    "Preparing source-tier tracker handoff: trying tracker recovery before DHT fallback (active=%d, productive=%d, requestable=%d, piece_info=%d, threshold=%d)...",
                    active_peer_count,
                    productive_peers,
                    requestable_peers,
                    peers_with_piece_info,
                    min_peers_before_dht,
                )

            async def immediate_announce() -> _TrackerHandoffOutcome:
                """Run immediate tracker batch and classify recovery outcome."""
                try:
                    td: dict[str, Any]
                    if isinstance(self.torrent_data, TorrentInfoModel):
                        td = {
                            "info_hash": self.torrent_data.info_hash,
                            "name": self.torrent_data.name,
                            "announce": getattr(self.torrent_data, "announce", ""),
                        }
                    else:
                        td = self.torrent_data

                    tracker_urls = self._collect_trackers(td)
                    if not tracker_urls:
                        self.logger.debug(
                            "Tracker handoff source exhausted: no tracker URLs available for %s",
                            self.info.name,
                        )
                        return _TrackerHandoffOutcome.TRACKER_BATCH_EXHAUSTED

                    listen_port = (
                        self.config.network.listen_port_tcp
                        or self.config.network.listen_port
                    )
                    announce_port = listen_port
                    nat_manager = getattr(self.session_manager, "nat_manager", None)
                    if nat_manager is not None:
                        with contextlib.suppress(Exception):
                            external_port = await nat_manager.get_external_port(
                                listen_port,
                                "tcp",
                            )
                            if external_port is not None:
                                announce_port = external_port
                    responses = await asyncio.wait_for(
                        self.tracker.announce_to_multiple(
                            td,
                            tracker_urls,
                            port=announce_port,
                        ),
                        timeout=tracker_handoff_timeout_s,
                    )
                    aggregated_peers = []
                    for response in responses:
                        if response and getattr(response, "peers", None):
                            aggregated_peers.extend(response.peers)
                    if not aggregated_peers:
                        self.logger.debug(
                            "Immediate tracker handoff batch exhausted for %s: %d tracker response(s), %d usable peers",
                            self.info.name,
                            len(responses),
                            len(aggregated_peers),
                        )
                        return _TrackerHandoffOutcome.TRACKER_BATCH_EXHAUSTED

                    if not self.download_manager:
                        self.logger.warning(
                            "Skipping immediate tracker connection handoff for %s because download manager is not available",
                            self.info.name,
                        )
                        queued_count = _queue_tracker_peers_for_later(
                            self,
                            aggregated_peers,
                            peer_source="tracker",
                        )
                        if queued_count:
                            self.logger.warning(
                                "Immediate tracker handoff queued %d peer(s) for later connection for %s",
                                queued_count,
                                self.info.name,
                            )
                            return _TrackerHandoffOutcome.TRACKER_HANDOFF_QUEUED
                        return _TrackerHandoffOutcome.TRACKER_HANDOFF_FAILED

                    peer_manager = getattr(self.download_manager, "peer_manager", None)
                    if peer_manager:
                        peer_list = [
                            {
                                "ip": p.ip,
                                "port": p.port,
                                "peer_source": "tracker",
                            }
                            for p in aggregated_peers
                            if hasattr(p, "ip") and hasattr(p, "port")
                        ]
                        if peer_list:
                            helper = PeerConnectionHelper(self)
                            submit = await helper.connect_peers_to_download(peer_list)
                            submit_status = getattr(submit, "status", "owner_started")
                            if submit_status == "owner_started":
                                self.logger.debug(
                                    "Immediate tracker handoff returned %d peer(s) across %d successful tracker response(s) for %s (submit=owner_started)",
                                    len(peer_list),
                                    len(responses),
                                    self.info.name,
                                )
                                return _TrackerHandoffOutcome.TRACKER_HANDOFF_SUCCESS
                            if submit_status == "queued_reentrant":
                                self.logger.info(
                                    "peer_count_low tracker handoff: submit queued_reentrant for %s (%d peers); continuing recovery tiers (no false batch-complete)",
                                    self.info.name,
                                    len(peer_list),
                                )
                                return _TrackerHandoffOutcome.TRACKER_HANDOFF_SUBMIT_REENTRANT
                            self.logger.debug(
                                "Immediate tracker handoff connect submit status=%s for %s (%d peers); not treating as owner success",
                                submit_status,
                                self.info.name,
                                len(peer_list),
                            )
                            return _TrackerHandoffOutcome.TRACKER_HANDOFF_FAILED
                        self.logger.debug(
                            "Immediate tracker handoff had no valid peers to connect for %s",
                            self.info.name,
                        )

                    # Fallback: queue peers for later connection attempts.
                    self.logger.warning(
                        "Immediate tracker handoff queued %d peer(s) for later connection because peer manager is not ready for %s",
                        len(aggregated_peers),
                        self.info.name,
                    )
                    queued_count = _queue_tracker_peers_for_later(
                        self,
                        aggregated_peers,
                        peer_source="tracker",
                    )
                    if queued_count:
                        self.logger.warning(
                            "Queued %d tracker peer(s) for later connection for %s",
                            queued_count,
                            self.info.name,
                        )
                        return _TrackerHandoffOutcome.TRACKER_HANDOFF_QUEUED
                    return _TrackerHandoffOutcome.TRACKER_HANDOFF_FAILED
                except asyncio.TimeoutError:
                    self.logger.warning(
                        "Tracker handoff for %s timed out after %.1fs",
                        self.info.name,
                        tracker_handoff_timeout_s,
                    )
                    return _TrackerHandoffOutcome.TRACKER_HANDOFF_FAILED
                except Exception as e:
                    self.logger.debug(
                        "Failed to perform immediate tracker announce: %s",
                        e,
                    )
                    return _TrackerHandoffOutcome.TRACKER_HANDOFF_FAILED

            tracker_handoff_outcome = _TrackerHandoffOutcome.TRACKER_BATCH_EXHAUSTED
            tracker_handoff_outcome = await immediate_announce()
            recovery_summary["tracker_outcome"] = tracker_handoff_outcome.value
            if (
                tracker_handoff_outcome
                == _TrackerHandoffOutcome.TRACKER_HANDOFF_SUCCESS
            ):
                recovery_summary["tracker_outcome"] = (
                    _TrackerHandoffOutcome.TRACKER_HANDOFF_SUCCESS.value
                )
                recovery_summary["dht_outcome"] = "not_needed"
                _emit_recovery_cycle_summary(
                    final_active=active_peer_count,
                    final_productive=productive_peers,
                    final_requestable=requestable_peers,
                    final_piece_info=peers_with_piece_info,
                    final_metadata_incomplete=metadata_incomplete,
                    decision="skip_dht_tracker_success",
                    retry_plan="none",
                    retry_in_s=0.0,
                    fail_fast_triggered=bool(fail_fast_triggered),
                    fail_fast_reason=fail_fast_reason,
                )
                return

            # Trigger immediate DHT query if tracker batch was exhausted and DHT is enabled
            # Note: Rate limit immediate DHT queries to prevent peer disconnections
            # Check if we've triggered an immediate query recently (within last 60 seconds)
            current_time = time.time()
            last_immediate_query_key = (
                f"_last_immediate_dht_query_{self.info.info_hash.hex()}"
            )
            last_immediate_query = getattr(
                self,
                last_immediate_query_key,
                0,
            )
            min_interval_between_immediate_queries = (
                low_peer_window
                if low_peer_state and low_peer_window > 0.0
                else max(10.0, float(fail_fast_timeout) / 2.0)
            )

            if (
                current_time - last_immediate_query
                < min_interval_between_immediate_queries
            ):
                recovery_summary["dht_outcome"] = "skipped_rate_limit"
                _emit_recovery_cycle_summary(
                    final_active=active_peer_count,
                    final_productive=productive_peers,
                    final_requestable=requestable_peers,
                    final_piece_info=peers_with_piece_info,
                    final_metadata_incomplete=metadata_incomplete,
                    decision="skip_dht_rate_limited",
                    retry_plan="wait_min_interval",
                    retry_in_s=current_time - last_immediate_query,
                    fail_fast_triggered=bool(fail_fast_triggered),
                    fail_fast_reason=fail_fast_reason,
                )
                self.logger.debug(
                    "Skipping immediate DHT query for %s: too soon after last query (%.1fs ago, min interval: %.1fs)",
                    self.info.name,
                    current_time - last_immediate_query,
                    min_interval_between_immediate_queries,
                )

                return

            if (
                self.config.discovery.enable_dht
                and hasattr(self, "_dht_setup")
                and self._dht_setup
            ):
                try:
                    dht_client = (
                        self.session_manager.dht_client
                        if self.session_manager
                        else None
                    )
                    if dht_client:
                        if low_peer_state and low_peer_window > 0.0:
                            self._low_peer_recovery_suppressed_until = (
                                time.monotonic() + low_peer_window
                            )

                        bootstrap_guard_timeout = max(
                            5.0,
                            min(float(dht_query_timeout_s), 20.0),
                        )
                        routing_nodes = await self._dht_setup._ensure_bootstrap_ready(
                            dht_client,
                            reason=f"peer_count_low_immediate:{self.info.name}",
                            timeout=bootstrap_guard_timeout,
                            min_nodes=1,
                        )
                        if routing_nodes <= 0:
                            self.logger.warning(
                                "Skipping immediate DHT query for %s: bootstrap still has no routing nodes after %.1fs guard",
                                self.info.name,
                                bootstrap_guard_timeout,
                            )
                            recovery_summary["dht_outcome"] = (
                                "skipped_bootstrap_unready"
                            )
                            _emit_recovery_cycle_summary(
                                final_active=active_peer_count,
                                final_productive=productive_peers,
                                final_requestable=requestable_peers,
                                final_piece_info=peers_with_piece_info,
                                final_metadata_incomplete=metadata_incomplete,
                                decision="skip_dht_bootstrap_unready",
                                retry_plan="wait_bootstrap_recovery",
                                retry_in_s=bootstrap_guard_timeout,
                                fail_fast_triggered=bool(fail_fast_triggered),
                                fail_fast_reason=fail_fast_reason,
                            )
                            return

                        swarm_state_pre_dht = await self._get_swarm_recovery_state()
                        md_pre = bool(
                            swarm_state_pre_dht.get("metadata_incomplete", False)
                        )
                        self._touch_requestable_deficit_clock(
                            swarm_state_pre_dht,
                            md_pre,
                        )
                        bypass_gates = self._recovery_should_bypass_escalation_gates(
                            bool(fail_fast_triggered),
                            str(fail_fast_reason),
                        )
                        if not bypass_gates:
                            persist_ok = False
                            if self._swarm_requestable_deficit_since is not None:
                                persist_ok = (
                                    time.monotonic()
                                    - self._swarm_requestable_deficit_since
                                ) >= self._recovery_requestable_deficit_window_s
                            if not persist_ok:
                                recovery_summary["dht_outcome"] = (
                                    "skipped_requestable_deficit_window"
                                )
                                deficit_remain = 0.0
                                if self._swarm_requestable_deficit_since is not None:
                                    deficit_remain = max(
                                        0.0,
                                        self._recovery_requestable_deficit_window_s
                                        - (
                                            time.monotonic()
                                            - self._swarm_requestable_deficit_since
                                        ),
                                    )
                                _emit_recovery_cycle_summary(
                                    final_active=int(
                                        swarm_state_pre_dht.get("active_peers", 0)
                                    ),
                                    final_productive=int(
                                        swarm_state_pre_dht.get("productive_peers", 0)
                                    ),
                                    final_requestable=int(
                                        swarm_state_pre_dht.get("requestable_peers", 0)
                                    ),
                                    final_piece_info=int(
                                        swarm_state_pre_dht.get(
                                            "peers_with_piece_info", 0
                                        )
                                    ),
                                    final_metadata_incomplete=md_pre,
                                    decision="skip_dht_deficit_not_persistent",
                                    retry_plan="requestable_deficit_window",
                                    retry_in_s=deficit_remain,
                                    fail_fast_triggered=bool(fail_fast_triggered),
                                    fail_fast_reason=fail_fast_reason,
                                )
                                return
                            now_mono = time.monotonic()
                            cd = self._recovery_dht_escalation_cooldown_s
                            last_es = self._recovery_dht_escalation_last_monotonic
                            # 0.0 means no escalation yet; do not treat as "just escalated".
                            if last_es > 0.0 and (now_mono - last_es) < cd:
                                recovery_summary["dht_outcome"] = (
                                    "skipped_escalation_cooldown"
                                )
                                wait_cd = max(0.0, last_es + cd - now_mono)
                                _emit_recovery_cycle_summary(
                                    final_active=int(
                                        swarm_state_pre_dht.get("active_peers", 0)
                                    ),
                                    final_productive=int(
                                        swarm_state_pre_dht.get("productive_peers", 0)
                                    ),
                                    final_requestable=int(
                                        swarm_state_pre_dht.get("requestable_peers", 0)
                                    ),
                                    final_piece_info=int(
                                        swarm_state_pre_dht.get(
                                            "peers_with_piece_info", 0
                                        )
                                    ),
                                    final_metadata_incomplete=md_pre,
                                    decision="skip_dht_escalation_cooldown",
                                    retry_plan="escalation_cooldown",
                                    retry_in_s=wait_cd,
                                    fail_fast_triggered=bool(fail_fast_triggered),
                                    fail_fast_reason=fail_fast_reason,
                                )
                                return
                        self._recovery_dht_escalation_last_monotonic = time.monotonic()

                        # Note: Use very conservative parameters to prevent
                        # blacklisting while still recovering quickly.
                        setattr(
                            self,
                            last_immediate_query_key,
                            current_time,
                        )
                        self.logger.debug(
                            "Tracker handoff exhausted for %s; triggering immediate DHT get_peers query (max_peers=50, conservative params to prevent blacklisting)",
                            self.info.name,
                        )
                        discovered_peers = await asyncio.wait_for(
                            dht_client.get_peers(
                                self.info.info_hash,
                                max_peers=50,  # Reduced from 100 to prevent overwhelming
                                alpha=3,  # Reduced from 6 to be more conservative (BEP 5 compliant)
                                k=8,  # Reduced from 16 to be more conservative (BEP 5 compliant)
                                max_depth=8,  # Reduced from 12 to be more conservative (BEP 5 compliant)
                            ),
                            timeout=dht_query_timeout_s,
                        )
                        # Note: Immediately connect to discovered peers
                        if discovered_peers and self.download_manager:
                            peer_manager = getattr(
                                self.download_manager,
                                "peer_manager",
                                None,
                            )
                            if peer_manager:
                                peer_list = [
                                    {
                                        "ip": ip,
                                        "port": port,
                                        "peer_source": "dht_immediate",
                                    }
                                    for ip, port in discovered_peers[
                                        :50
                                    ]  # Connect to first 50
                                ]
                                if peer_list:
                                    helper = PeerConnectionHelper(self)
                                    await helper.connect_peers_to_download(peer_list)
                                    self.logger.debug(
                                        "Immediate DHT query returned %d peer(s), connecting to %d",
                                        len(discovered_peers),
                                        len(peer_list),
                                    )
                            else:
                                queued_count = _queue_tracker_peers_for_later(
                                    self,
                                    [
                                        {
                                            "ip": ip,
                                            "port": port,
                                            "peer_source": "dht_immediate",
                                        }
                                        for ip, port in discovered_peers
                                    ],
                                    peer_source="dht_immediate",
                                )
                                recovery_summary["queued_peer_count"] = int(
                                    queued_count
                                )
                                self.logger.debug(
                                    "Immediate DHT query queued %d peer(s) for later connection (peer manager unavailable)",
                                    queued_count,
                                )
                                recovery_summary["dht_outcome"] = "triggered"
                                recovery_summary["queued_peer_count"] = int(
                                    recovery_summary.get("queued_peer_count", 0)
                                ) or len(discovered_peers)
                except asyncio.TimeoutError:
                    self.logger.warning(
                        "Immediate DHT query for %s timed out after %.1fs",
                        self.info.name,
                        dht_query_timeout_s,
                    )
                    recovery_summary["dht_outcome"] = "failed"
                except Exception as e:
                    self.logger.warning(
                        "Failed to trigger immediate DHT query: %s",
                        e,
                        exc_info=True,
                    )
                    recovery_summary["dht_outcome"] = "failed"
            else:
                self.logger.debug(
                    "Skipping immediate DHT query for %s: DHT discovery disabled or DHT setup unavailable",
                    self.info.name,
                )
                recovery_summary["dht_outcome"] = "disabled"

            _emit_recovery_cycle_summary(
                final_active=active_peer_count,
                final_productive=productive_peers,
                final_requestable=requestable_peers,
                final_piece_info=peers_with_piece_info,
                final_metadata_incomplete=metadata_incomplete,
                decision="completed",
                retry_plan="none",
                retry_in_s=0.0,
                fail_fast_triggered=bool(fail_fast_triggered),
                fail_fast_reason=fail_fast_reason,
            )

        except Exception:
            self.logger.exception("Error during background peer_count_low recovery")

            def _recovery_int(value: object) -> int:
                if value is None or isinstance(value, bool):
                    return 0
                if isinstance(value, (int, float)):
                    return int(value)
                return 0

            _emit_recovery_cycle_summary(
                final_active=_recovery_int(active_peer_count),
                final_productive=_recovery_int(productive_peers),
                final_requestable=_recovery_int(requestable_peers),
                final_piece_info=_recovery_int(peers_with_piece_info),
                final_metadata_incomplete=bool(metadata_incomplete),
                decision="error",
                retry_plan="manual",
                retry_in_s=0.0,
                fail_fast_triggered=bool(fail_fast_triggered),
                fail_fast_reason=fail_fast_reason,
            )

    async def start(self, resume: bool = False) -> None:
        """Start the async torrent session."""
        try:
            self.info.status = "starting"

            # Note: Validate announce URLs before starting
            # This prevents session from getting stuck in 'starting' state
            if not self._validate_announce_urls() and not resume:
                error_msg = (
                    f"Cannot start session for '{self.info.name}': "
                    "No announce URL in torrent data. "
                    "Torrent must have at least one tracker URL to connect to peers."
                )
                self.logger.error(error_msg)
                self.info.status = "error"
                raise ValueError(error_msg)

            # Check for existing checkpoint only if resuming
            checkpoint = None
            if self.config.disk.checkpoint_enabled and (
                resume or self.config.disk.auto_resume
            ):
                try:
                    checkpoint = await self.checkpoint_manager.load_checkpoint(
                        self.info.info_hash,
                    )
                    if checkpoint:
                        self.logger.info("Found checkpoint for %s", self.info.name)
                        self.resume_from_checkpoint = True
                        self.logger.info("Resuming from checkpoint")
                        merged_trackers = resolve_trackers_from_sources(
                            magnet_trackers=(
                                list(parse_magnet(self.magnet_uri).trackers)
                                if self.magnet_uri and "tr=" in self.magnet_uri
                                else []
                            ),
                            checkpoint_announce_urls=list(
                                getattr(checkpoint, "announce_urls", None) or []
                            ),
                            checkpoint_magnet_uri=getattr(
                                checkpoint, "magnet_uri", None
                            ),
                            torrent_data=self._normalized_td,
                            supplement_defaults=True,
                        )
                        if merge_tracker_urls_into_torrent_data(
                            self._normalized_td,
                            merged_trackers,
                        ):
                            total_trackers = len(
                                collect_announce_urls_from_torrent_data(
                                    self._normalized_td
                                )
                            )
                            self.logger.info(
                                "Merged tracker list for %s (%d URL(s) total)",
                                self.info.name,
                                total_trackers,
                            )
                        if self.magnet_uri:
                            self.magnet_uri = enrich_magnet_uri_with_trackers(
                                self.magnet_uri,
                                merged_trackers,
                            )
                            if isinstance(self.torrent_data, dict):
                                self.torrent_data["magnet_uri"] = self.magnet_uri
                except Exception as e:
                    self.logger.warning("Failed to load checkpoint: %s", e)
                    checkpoint = None

            # Start tracker client
            await self.tracker.start()

            # Note: Register immediate connection callback AFTER tracker is started
            # This connects peers IMMEDIATELY when tracker responses arrive, before announce loop
            self._register_immediate_connection_callback()

            # Initialize authenticated-swarm trust material (allow-list/revocation) and start refresh loop.
            self._load_swarm_auth_materials(force=True)
            if self._has_swarm_auth_material_sources():
                self._swarm_auth_material_refresh_task = (
                    self._task_supervisor.create_task(
                        self._swarm_auth_material_refresh_loop(),
                        name="swarm_auth_material_refresh",
                    )
                )

            # Apply per-torrent configuration options (override global config)
            self._apply_per_torrent_options()

            prov = get_max_peers_per_torrent_provenance()
            if prov is not None:
                ctx = prov.as_log_context()
                self.logger.info(
                    "config_peer_cap_chain torrent=%s %s",
                    self.info.name,
                    ctx,
                )
            opt_mpt = self.options.get("max_peers_per_torrent")
            if opt_mpt is not None:
                self.logger.info(
                    "config_peer_cap_per_torrent_override torrent=%s max_peers_per_torrent=%s",
                    self.info.name,
                    opt_mpt,
                )

            # Start piece manager
            self.logger.debug(
                "Starting download manager for torrent: %s", self.info.name
            )
            try:
                await self.download_manager.start()
                self.logger.debug("Download manager started successfully")
            except Exception:
                self.logger.exception("Failed to start download manager")
                raise  # Re-raise - piece manager is critical

            # Note: Initialize peer manager early, even without peers
            # This ensures _peer_manager is set on piece manager before piece selection starts
            # The peer manager can wait for peers to arrive from tracker/DHT/PEX
            if (
                not hasattr(self.download_manager, "peer_manager")
                or self.download_manager.peer_manager is None
            ):
                # Extract is_private flag
                is_private = False
                try:
                    if isinstance(self.torrent_data, dict):
                        is_private = self.torrent_data.get("is_private", False)
                    elif hasattr(self.torrent_data, "is_private"):
                        is_private = getattr(self.torrent_data, "is_private", False)
                except Exception:
                    pass

                # Normalize torrent_data for peer manager
                if isinstance(self.torrent_data, dict):
                    td_for_peer = self.torrent_data
                else:
                    # Convert to dict format
                    td_for_peer = {
                        "info_hash": getattr(self.torrent_data, "info_hash", b""),
                        "name": getattr(self.torrent_data, "name", "unknown"),
                        "pieces_info": {
                            "piece_hashes": getattr(self.torrent_data, "pieces", []),
                            "piece_length": getattr(
                                self.torrent_data, "piece_length", 0
                            ),
                            "num_pieces": getattr(self.torrent_data, "num_pieces", 0),
                            "total_length": getattr(
                                self.torrent_data, "total_length", 0
                            ),
                        },
                    }
                if (
                    enable_encryption := self.options.get("enable_encryption")
                ) is not None:
                    td_for_peer["enable_encryption"] = enable_encryption

                # Ensure normalized torrent_data is set on download_manager
                self.download_manager.torrent_data = td_for_peer

                try:
                    self.logger.debug(
                        "Initializing peer manager for torrent: %s", self.info.name
                    )

                    # Get per-torrent max_peers_per_torrent if set (overrides global)
                    max_peers = None
                    if "max_peers_per_torrent" in self.options:
                        max_peers = self.options["max_peers_per_torrent"]
                        if max_peers is not None and max_peers >= 0:
                            self.logger.debug(
                                "Using per-torrent max_peers_per_torrent: %s (global: %s)",
                                max_peers,
                                self.config.network.max_peers_per_torrent,
                            )
                        else:
                            max_peers = None

                    # Use PeerManagerInitializer to create and bind peer manager
                    initializer = PeerManagerInitializer()
                    peer_manager = await initializer.init_and_bind(
                        self.download_manager,
                        is_private=is_private,
                        session_ctx=self.ctx,
                        on_peer_connected=getattr(
                            self.download_manager, "_on_peer_connected", None
                        ),
                        on_peer_disconnected=getattr(
                            self.download_manager, "_on_peer_disconnected", None
                        ),
                        on_piece_received=getattr(
                            self.download_manager, "_on_piece_received", None
                        ),
                        on_bitfield_received=getattr(
                            self.download_manager, "_on_bitfield_received", None
                        )
                        or (
                            getattr(self, "_on_peer_bitfield_received", None)
                            if hasattr(self, "_on_peer_bitfield_received")
                            else None
                        ),
                        logger=self.logger,
                        max_peers_per_torrent=max_peers,
                        on_ready=self._drain_queued_peers,
                    )

                    # Note: Set default bitfield handler if no callback was set
                    if (
                        not hasattr(peer_manager, "on_bitfield_received")
                        or peer_manager.on_bitfield_received is None
                    ):

                        def _default_bitfield_handler(connection, message):
                            if hasattr(self.download_manager, "_on_bitfield_received"):
                                callback = self.download_manager._on_bitfield_received
                                if callable(callback):
                                    result = callback(connection, message)  # type: ignore[call-arg]
                                    if asyncio.iscoroutine(result):
                                        asyncio.create_task(result)  # noqa: RUF006 - Fire-and-forget callback

                        peer_manager.on_bitfield_received = _default_bitfield_handler  # type: ignore[assignment]

                    # Note: Set _peer_manager on piece manager immediately
                    # This allows piece selection to work even before peers are connected
                    self.piece_manager._peer_manager = peer_manager  # type: ignore[attr-defined]

                    from ccbt.session.peer_discovery_telemetry import (
                        attach_peer_discovery_metrics_ref,
                    )

                    attach_peer_discovery_metrics_ref(
                        peer_manager,
                        self._peer_discovery_metrics,
                    )
                    if self._swarm_connect_phase_started_monotonic is None:
                        self._swarm_connect_phase_started_monotonic = time.monotonic()

                    # ctx.peer_manager is already set by PeerEventsBinder in init_and_bind
                    self.logger.info(
                        "Peer manager initialized early (waiting for peers from tracker/DHT/PEX)"
                    )
                    extension_manager = getattr(self, "extension_manager", None)
                    if (
                        extension_manager is not None
                        and getattr(peer_manager, "is_peer_xet_authorized", None)
                        is not None
                    ):
                        extension_manager._xet_auth_check = (
                            peer_manager.is_peer_xet_authorized
                        )

                    # Note: Set up callbacks BEFORE starting download using PeerEventsBinder
                    # This ensures callbacks are available when download operations start
                    # Use PeerEventsBinder for consistent event binding
                    binder = PeerEventsBinder(self.ctx)

                    # Wrap async callbacks for sync callback interface
                    def _wrap_piece_verified(piece_index: int):
                        """Wrap async _on_piece_verified for sync callback."""
                        task: asyncio.Task[None] = asyncio.create_task(
                            self._on_piece_verified(piece_index)
                        )
                        # Keep reference to prevent garbage collection
                        self._piece_verified_tasks.add(task)  # type: ignore[assignment]
                        task.add_done_callback(self._piece_verified_tasks.discard)

                    def _wrap_download_complete():
                        """Wrap async _on_download_complete for sync callback."""
                        task: asyncio.Task[None] = asyncio.create_task(
                            self._on_download_complete()
                        )
                        # Keep reference to prevent garbage collection
                        self._download_complete_tasks.add(task)  # type: ignore[assignment]
                        task.add_done_callback(self._download_complete_tasks.discard)

                    # Bind piece manager callbacks using PeerEventsBinder
                    if self.piece_manager:
                        piece_manager = self.piece_manager
                        # Type cast: AsyncPieceManager implements PieceManagerProtocol
                        binder.bind_piece_manager(
                            cast("PieceManagerProtocol", piece_manager),
                            on_piece_verified=_wrap_piece_verified,
                            on_download_complete=_wrap_download_complete,
                        )

                    # Also set on download_manager for compatibility
                    self.download_manager.on_download_complete = (
                        self._on_download_complete
                    )
                    # Type ignore: on_piece_verified is a dynamic attribute on download_manager
                    self.download_manager.on_piece_verified = _wrap_piece_verified  # type: ignore[attr-defined]

                    # Note: Initialize web seeds from magnet link (ws= parameters)
                    # Web seeds are stored in torrent_data and should be added to WebSeedExtension
                    if self.session_manager and self.session_manager.extension_manager:
                        web_seeds = None
                        if isinstance(self.torrent_data, dict):
                            web_seeds = self.torrent_data.get("web_seeds")
                        elif hasattr(self.torrent_data, "web_seeds"):
                            web_seeds = getattr(self.torrent_data, "web_seeds", None)

                        if web_seeds and isinstance(web_seeds, list):
                            try:
                                for web_seed_url in web_seeds:
                                    if (
                                        isinstance(web_seed_url, str)
                                        and web_seed_url.strip()
                                    ):
                                        # Validate URL format
                                        if web_seed_url.startswith(
                                            ("http://", "https://")
                                        ):
                                            self.session_manager.extension_manager.add_webseed(
                                                web_seed_url.strip(),
                                                name=f"WebSeed: {self.info.name}",
                                            )
                                            self.logger.info(
                                                "Added web seed from magnet link: %s",
                                                web_seed_url.strip(),
                                            )
                                        else:
                                            self.logger.warning(
                                                "Invalid web seed URL format (must start with http:// or https://): %s",
                                                web_seed_url,
                                            )
                            except Exception as e:
                                self.logger.warning(
                                    "Failed to add web seeds from magnet link: %s",
                                    e,
                                    exc_info=True,
                                )

                    # Note: Start download via download manager so tests and integrations can
                    # observe a single canonical start path and callbacks still fire.
                    # Passing an empty peer list keeps piece manager selection ready for future peers.
                    self.logger.debug("Starting piece manager download")
                    if hasattr(self.download_manager, "start_download"):
                        await self.download_manager.start_download([])
                    else:
                        await piece_manager.start_download(peer_manager)
                    if self.info.status == "starting":
                        self.info.status = "downloading"
                    self.logger.info(
                        "Piece manager download started (is_downloading=%s, num_pieces=%d, waiting for peers)",
                        piece_manager.is_downloading,
                        piece_manager.num_pieces,
                    )
                except Exception:
                    self.logger.exception("Failed to initialize peer manager early")
                    # Continue without early initialization - will be created when peers arrive
                    # Don't re-raise - allow session to start even if peer manager init fails

            # Set up callbacks (if not already set above) using PeerEventsBinder
            # Use PeerEventsBinder for consistent event binding
            if self.piece_manager:
                binder = PeerEventsBinder(self.ctx)

                # Wrap async callbacks for sync callback interface
                def _wrap_piece_verified(piece_index: int):
                    """Wrap async _on_piece_verified for sync callback."""
                    task: asyncio.Task[None] = asyncio.create_task(
                        self._on_piece_verified(piece_index)
                    )
                    # Keep reference to prevent garbage collection
                    self._piece_verified_tasks.add(task)  # type: ignore[assignment]
                    task.add_done_callback(self._piece_verified_tasks.discard)

                def _wrap_download_complete():
                    """Wrap async _on_download_complete for sync callback."""
                    task: asyncio.Task[None] = asyncio.create_task(
                        self._on_download_complete()
                    )
                    # Keep reference to prevent garbage collection
                    self._download_complete_tasks.add(task)  # type: ignore[assignment]
                    task.add_done_callback(self._download_complete_tasks.discard)

                # Bind piece manager callbacks using PeerEventsBinder (only if not already set)
                if (
                    not hasattr(self.piece_manager, "on_piece_verified")
                    or self.piece_manager.on_piece_verified is None
                ):
                    binder.bind_piece_manager(
                        cast("PieceManagerProtocol", self.piece_manager),
                        on_piece_verified=_wrap_piece_verified,
                        on_download_complete=_wrap_download_complete,
                    )

            # Also set on download_manager for compatibility
            if (
                not hasattr(self.download_manager, "on_download_complete")
                or self.download_manager.on_download_complete is None
            ):
                self.download_manager.on_download_complete = self._on_download_complete
            if (
                not hasattr(self.download_manager, "on_piece_verified")
                or self.download_manager.on_piece_verified is None
            ):

                def _wrap_piece_verified_dm(piece_index: int):
                    """Wrap async _on_piece_verified for sync callback."""
                    task: asyncio.Task[None] = asyncio.create_task(
                        self._on_piece_verified(piece_index)
                    )
                    # Keep reference to prevent garbage collection
                    self._piece_verified_tasks.add(task)  # type: ignore[assignment]
                    task.add_done_callback(self._piece_verified_tasks.discard)

                # Type ignore: on_piece_verified is a dynamic attribute on download_manager
                self.download_manager.on_piece_verified = _wrap_piece_verified_dm  # type: ignore[attr-defined]

            # Set up checkpoint callback
            if self.config.disk.checkpoint_enabled and self.checkpoint_controller:
                self.checkpoint_controller.bind_piece_manager_checkpoint_hook()

            # Handle resume from checkpoint
            if self.resume_from_checkpoint and checkpoint:
                await self._resume_from_checkpoint(checkpoint)

            # Start PEX manager if enabled
            if self.config.discovery.enable_pex:
                pex_binder = PexBinder()
                await pex_binder.bind_and_start(self)

            # DHT initialization: init only when config enables DHT and either the user
            # explicitly requested DHT (e.g. --enable-dht) or this is a magnet link.
            # This avoids silently enabling DHT for every .torrent when enable_dht=True.
            dht_explicitly_requested = getattr(self, "options", {}).get(
                "enable_dht", False
            )
            is_magnet_link = isinstance(
                self.torrent_data, dict
            ) and self.torrent_data.get("is_magnet", False)

            # CRITICAL: Hydrate from trackers first - run DHT setup in background so we don't
            # block session start. Tracker announces can start immediately and peers connect
            # while DHT bootstraps; status transitions to "downloading" without waiting for DHT.
            allow_dht_recovery_fallback = getattr(
                self.config.discovery,
                "enable_dht_recovery_fallback",
                True,
            )
            should_init_dht = (
                self.config.discovery.enable_dht
                and self.session_manager
                and (
                    dht_explicitly_requested
                    or is_magnet_link
                    or (allow_dht_recovery_fallback and not self.is_private)
                )
            )
            if should_init_dht:

                async def _dht_setup_background() -> None:
                    try:
                        from ccbt.session.dht_setup import DHTDiscoverySetup

                        dht_setup = DHTDiscoverySetup(self)
                        await dht_setup.setup_dht_discovery()
                        self._dht_setup = dht_setup
                        self._handle_magnet_metadata_exchange = (
                            dht_setup._handle_magnet_metadata_exchange
                        )
                        if self.session_manager and self.session_manager.dht_client:
                            self.ctx.dht_client = self.session_manager.dht_client
                        self.logger.info(
                            "DHT discovery initialized (config enabled; explicit=%s, magnet=%s)",
                            dht_explicitly_requested,
                            is_magnet_link,
                        )
                    except Exception as dht_error:
                        self.logger.warning(
                            "Failed to set up DHT peer discovery: %s (peer discovery may be limited)",
                            dht_error,
                        )
                        self._dht_setup = None
                        self._handle_magnet_metadata_exchange = None

                self._dht_setup = None
                self._handle_magnet_metadata_exchange = None
                self._task_supervisor.create_task(
                    _dht_setup_background(), name="dht_setup_background"
                )
                self.logger.info(
                    "DHT setup running in background (tracker-first: download ready, announces will start immediately)"
                )
            else:
                self._dht_setup = None
                self._handle_magnet_metadata_exchange = None

            # Note: Start incoming peer queue processor
            # This processes queued incoming connections when peer manager isn't ready yet
            self._incoming_queue_task = self._task_supervisor.create_task(
                self._incoming_peer_handler.run_queue_processor(),
                name="incoming_queue_processor",
            )

            # Note: Set up event handler for peer_count_low events
            # This triggers immediate peer discovery when peer count drops critically low
            try:
                from ccbt.utils.events import EventHandler, get_event_bus

                handler = self._peer_count_low_handler
                if handler is None:

                    class PeerCountLowHandler(EventHandler):
                        """Handler for peer_count_low events that triggers immediate discovery."""

                        def __init__(self, session: Any) -> None:
                            self.session = session
                            self.name = f"PeerCountLowHandler-{session.info.name}"

                        def can_handle(self, event: Any) -> bool:
                            event_type = getattr(event, "event_type", None)
                            return event_type is None or event_type == "peer_count_low"

                        async def handle(self, event: Any) -> None:
                            """Handle peer_count_low event by triggering immediate discovery.

                            CRITICAL: Wait for tracker peers to connect before starting DHT.
                            User requirement: "always connect and request to peers before starting peer discovery at all"
                            """
                            event_data = event.data if hasattr(event, "data") else {}
                            self.session._schedule_peer_count_low_recovery(
                                dict(event_data)
                            )
                            # Actual recovery logic is now executed in AsyncTorrentSession._recover_from_peer_count_low

                # Register event handler
                if handler is None:
                    handler = PeerCountLowHandler(self)
                    self._peer_count_low_handler = handler
                event_bus = get_event_bus()
                event_bus.register_handler("peer_count_low", handler)
            except Exception as e:
                self.logger.debug(
                    "Failed to set up peer_count_low event handler: %s", e
                )
                self._peer_count_low_handler = None

            # Start background tasks with error isolation
            # Note: Wrap task creation to ensure exceptions don't crash the daemon
            # The event loop exception handler will catch any unhandled exceptions in these tasks
            try:
                self.logger.info(
                    "🔍 TRACKER DISCOVERY: Starting tracker announce loop for %s (initial intervals: 60s, 120s, 300s, then adaptive)",
                    self.info.name,
                )
                # Use AnnounceLoop class for periodic tracker announces
                announce_loop = AnnounceLoop(self)
                self._announce_task = self._task_supervisor.create_task(
                    announce_loop.run(), name="announce_loop"
                )
                # Use StatusLoop class for periodic status monitoring
                status_loop = StatusLoop(self)
                self._status_task = self._task_supervisor.create_task(
                    status_loop.run(), name="status_loop"
                )

                # Start checkpoint task if enabled
                if self.config.disk.checkpoint_enabled and self.checkpoint_controller:
                    self._checkpoint_task = (
                        self.checkpoint_controller.start_periodic_loop()
                    )

                # Start seeding stats task if torrent is completed (seeding)
                # Note: For new sessions (especially magnet links), status will be "starting" not "seeding"
                # Only start seeding stats task if status is actually "seeding"
                # Use defensive checks to avoid AttributeError on missing attributes
                try:
                    # Safely check if info exists and has status attribute
                    info_status = None
                    if hasattr(self, "info") and self.info is not None:
                        # Use getattr with default to safely access status
                        info_status = getattr(self.info, "status", None)

                    if info_status == "seeding":
                        self._seeding_stats_task = self._task_supervisor.create_task(
                            self._seeding_stats_loop(), name="seeding_stats_loop"
                        )
                except (AttributeError, TypeError) as attr_error:
                    # If info doesn't have expected attributes, log and continue
                    # This can happen during initialization before all attributes are set
                    self.logger.debug(
                        "Cannot check seeding status (info may not be fully initialized): %s",
                        attr_error,
                    )
            except Exception as task_error:
                # Log error but don't fail session start - tasks will be handled by exception handler
                # Note: Don't re-raise AttributeError for missing attributes on TorrentSessionInfo
                # This can happen during initialization when attributes aren't fully set yet
                if isinstance(task_error, AttributeError) and "progress" in str(
                    task_error
                ):
                    self.logger.debug(
                        "Ignoring AttributeError for missing 'progress' attribute on TorrentSessionInfo "
                        "(this is expected during initialization): %s",
                        task_error,
                    )
                    # Don't re-raise - continue with session start
                else:
                    self.logger.warning(
                        "Error creating background tasks (will be handled by exception handler): %s",
                        task_error,
                    )
                    # Re-raise only if critical - but task creation shouldn't fail
                    raise

            self.info.status = "downloading"
            self.logger.info("Started torrent session: %s", self.info.name)

        except Exception as e:
            self.info.status = "error"
            self.logger.exception("Failed to start torrent session")
            if self.on_error:
                await self.on_error(e)
            raise

    async def accept_incoming_peer(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        handshake: Any,
        peer_ip: str,
        peer_port: int,
        protocol_classification: Optional[InboundProtocolKind] = None,
    ) -> None:
        """Accept an incoming peer connection.

        This method is called by the TCP server when a peer connects to us.
        It delegates to the IncomingPeerHandler to process the connection.

        Args:
            reader: Stream reader for the connection
            writer: Stream writer for the connection
            handshake: BitTorrent handshake data
            peer_ip: Peer IP address
            peer_port: Peer port
            protocol_classification: Optional protocol classification discovered for inbound connection

        """
        await self._incoming_peer_handler.accept_incoming_peer(
            reader,
            writer,
            handshake,
            peer_ip,
            peer_port,
            protocol_classification=protocol_classification,
        )

    async def _announce_stopped_best_effort(self) -> None:
        """Send event=stopped to all configured trackers (bounded time, best-effort)."""
        disc = self.config.discovery
        if not disc.enable_http_trackers and not disc.enable_udp_trackers:
            self.logger.debug(
                "Skipping stopped announce: HTTP and UDP trackers are disabled"
            )
            return

        tracker = self.tracker
        if not getattr(tracker, "session", None):
            self.logger.debug(
                "Skipping stopped announce: tracker client was never started"
            )
            return

        ctx = SessionContext(
            config=self.config,
            torrent_data=self._normalized_td,
            output_dir=self.output_dir,
            info=self.info,
            logger=self.logger,
            session_manager=self.session_manager,
        )
        controller = AnnounceController(ctx, cast("TrackerClientProtocol", tracker))
        td = controller.prepare_torrent_dict(self._normalized_td)
        tracker_urls = controller.collect_trackers(td)
        filtered: list[str] = []
        for url in tracker_urls:
            if url.startswith("udp://") and not disc.enable_udp_trackers:
                continue
            if (
                url.startswith(("http://", "https://"))
                and not disc.enable_http_trackers
            ):
                continue
            filtered.append(url)
        if not filtered:
            self.logger.debug("No tracker URLs for stopped announce; skipping")
            return

        listen_port = (
            self.config.network.listen_port_tcp or self.config.network.listen_port
        )
        announce_port = int(listen_port)
        if self.session_manager is not None:
            nat_manager = getattr(self.session_manager, "nat_manager", None)
            if nat_manager is not None:
                try:
                    ext = await nat_manager.get_external_port(listen_port, "tcp")
                    if ext is not None:
                        announce_port = int(ext)
                except Exception:
                    self.logger.debug(
                        "NAT external port lookup failed for stopped announce; using %d",
                        announce_port,
                        exc_info=True,
                    )

        downloaded = 0
        if self.piece_manager is not None:
            downloaded = int(getattr(self.piece_manager, "bytes_downloaded", 0) or 0)
        uploaded = 0
        pm = getattr(self.download_manager, "peer_manager", None)
        if pm is not None:
            for conn in pm.get_connected_peers():
                stats = getattr(conn, "stats", None)
                if stats is not None and hasattr(stats, "bytes_uploaded"):
                    uploaded += int(getattr(stats, "bytes_uploaded", 0) or 0)

        fi = td.get("file_info") if isinstance(td, dict) else None
        total_length = 0
        if isinstance(fi, dict):
            total_length = int(fi.get("total_length", 0) or 0)
        left = max(0, total_length - downloaded) if total_length > 0 else 0

        timeout_s = float(disc.tracker_stopped_announce_timeout_s)

        async def _do_stopped_announces() -> None:
            if hasattr(tracker, "announce_to_multiple"):
                await tracker.announce_to_multiple(
                    td,
                    filtered,
                    port=announce_port,
                    uploaded=uploaded,
                    downloaded=downloaded,
                    left=left,
                    event="stopped",
                    allow_all_failure_retry=True,
                )

        try:
            await asyncio.wait_for(_do_stopped_announces(), timeout=timeout_s)
            self.logger.info(
                "Stopped announce sent (best-effort) to %d tracker(s) for %s",
                len(filtered),
                self.info.name,
            )
        except asyncio.TimeoutError:
            self.logger.warning(
                "Stopped announce timed out after %.1fs for %s (%d trackers)",
                timeout_s,
                self.info.name,
                len(filtered),
            )
        except Exception:
            self.logger.debug(
                "Stopped announce failed for %s", self.info.name, exc_info=True
            )

    async def stop(self) -> None:
        """Stop the async torrent session."""
        self._stop_event.set()
        self._stopped = True  # Signal incoming queue processor to stop

        # Note: Cancel any background start() task that might still be running
        # This prevents the background task from continuing and potentially causing issues during shutdown
        if hasattr(self, "_background_start_task") and self._background_start_task:
            task = self._background_start_task
            if not task.done():
                self.logger.info(
                    "Cancelling background start() task during stop() for %s",
                    self.info.name if hasattr(self, "info") else "unknown",
                )
                task.cancel()
                try:
                    await asyncio.wait_for(task, timeout=1.0)
                except (asyncio.CancelledError, asyncio.TimeoutError):
                    pass  # Expected when cancelling
                except Exception as cancel_error:
                    self.logger.debug(
                        "Error cancelling background start task during stop: %s",
                        cancel_error,
                    )
            # Clear the reference
            delattr(self, "_background_start_task")

        # Cancel background tasks and await completion
        tasks_to_cancel = []
        if self._incoming_queue_task:
            self._incoming_queue_task.cancel()
            tasks_to_cancel.append(self._incoming_queue_task)
        if hasattr(self, "_metadata_tasks"):
            for metadata_task in list(self._metadata_tasks):
                if metadata_task and not metadata_task.done():
                    metadata_task.cancel()
                    tasks_to_cancel.append(metadata_task)
        # Note: Cancel DHT discovery task to prevent it from continuing during shutdown
        if (
            hasattr(self, "_dht_discovery_task")
            and self._dht_discovery_task
            and not self._dht_discovery_task.done()
        ):
            self._dht_discovery_task.cancel()
            tasks_to_cancel.append(self._dht_discovery_task)
        # Cancel announce, status, and checkpoint tasks if they exist
        for task_attr in [
            "_announce_task",
            "_status_task",
            "_checkpoint_task",
            "_swarm_auth_material_refresh_task",
        ]:
            if hasattr(self, task_attr):
                task = getattr(self, task_attr)
                if task and not task.done():
                    task.cancel()
                    tasks_to_cancel.append(task)
        if (
            self._peer_count_low_recovery_task
            and not self._peer_count_low_recovery_task.done()
        ):
            self._peer_count_low_recovery_task.cancel()
            tasks_to_cancel.append(self._peer_count_low_recovery_task)
        for recovery_task in self._peer_count_low_recovery_tasks_by_info_hash.values():
            if recovery_task is self._peer_count_low_recovery_task:
                continue
            if recovery_task and not recovery_task.done():
                recovery_task.cancel()
                tasks_to_cancel.append(recovery_task)
        self._peer_count_low_recovery_started_monotonic.clear()

        # Use lifecycle controller for task cancellation sequencing
        await self.lifecycle_controller.on_stop(self)

        self._tracker_peers_connecting_until = None
        self._tracker_metadata_fallback_in_progress = False

        # Await other tasks (incoming queue, DHT discovery) with timeout to prevent hanging
        if tasks_to_cancel:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks_to_cancel, return_exceptions=True),
                    timeout=5.0,
                )
            except asyncio.TimeoutError:
                self.logger.warning(
                    "Some background tasks did not cancel within timeout during torrent session stop"
                )

        # Save final checkpoint before stopping with full state (skip during daemon shutdown).
        if (
            self.config.disk.checkpoint_enabled
            and not self.download_manager.download_complete
            and not is_shutting_down()
        ):
            try:
                # Use checkpoint controller to save full state including new fields
                if (
                    hasattr(self, "checkpoint_controller")
                    and self.checkpoint_controller
                ):
                    await self.checkpoint_controller.save_checkpoint_state(self)
                else:
                    await self._save_checkpoint()
            except Exception as e:
                self.logger.warning("Failed to save final checkpoint: %s", e)

        # Stop components
        if self.pex_manager:
            await self.pex_manager.stop()

        await self.download_manager.stop()
        if self.piece_manager is not None:
            await self.piece_manager.stop()

        # Best-effort stopped announces (BEP) before closing the tracker HTTP session
        if not is_shutting_down():
            try:
                await asyncio.wait_for(
                    self._announce_stopped_best_effort(), timeout=3.0
                )
            except asyncio.TimeoutError:
                self.logger.debug(
                    "Stopped announce timed out for %s during shutdown",
                    self.info.name,
                )
            except Exception:
                self.logger.debug(
                    "Stopped announce phase error for %s",
                    self.info.name,
                    exc_info=True,
                )

        # Note: Ensure tracker is properly stopped and session is closed
        # This prevents "Unclosed client session" warnings
        try:
            await asyncio.wait_for(self.tracker.stop(), timeout=5.0)
        except Exception as e:
            self.logger.warning("Error stopping tracker: %s", e)
            # Try to force close session if stop() failed
            if hasattr(self.tracker, "session") and self.tracker.session:
                try:
                    if not self.tracker.session.closed:
                        await self.tracker.session.close()
                except Exception:
                    pass
                self.tracker.session = None

        self.info.status = "stopped"
        self.logger.info("Stopped torrent session: %s", self.info.name)

    async def begin_shutdown_quiesce(self) -> None:
        """Mark session as stopping and cancel hot-loop tasks early.

        This is a lightweight pre-quiesce pass used by AsyncSessionManager.stop()
        before running expensive per-session shutdown work.
        """
        self._stop_event.set()
        self._stopped = True

        for task_attr in (
            "_dht_discovery_task",
            "_status_task",
            "_checkpoint_task",
            "_announce_task",
            "_peer_count_low_recovery_task",
            "_swarm_auth_material_refresh_task",
        ):
            task = getattr(self, task_attr, None)
            if task is not None and not task.done():
                task.cancel()

        download_manager = getattr(self, "download_manager", None)
        peer_manager = (
            getattr(download_manager, "peer_manager", None)
            if download_manager is not None
            else None
        )
        if peer_manager is not None:
            peer_manager._running = False
            for task_attr in (
                "_reconnection_task",
                "_choking_task",
                "_stats_task",
                "_peer_evaluation_task",
            ):
                task = getattr(peer_manager, task_attr, None)
                if task is not None and not task.done():
                    task.cancel()

        piece_manager = getattr(self, "piece_manager", None)
        if piece_manager is not None:
            piece_manager._stopping = True
            selector_task = getattr(piece_manager, "_piece_selector_task", None)
            if selector_task is not None and not selector_task.done():
                selector_task.cancel()

        pex_manager = getattr(self, "pex_manager", None)
        if pex_manager is not None:
            for task_attr in ("_pex_task", "_cleanup_task"):
                task = getattr(pex_manager, task_attr, None)
                if task is not None and not task.done():
                    task.cancel()

    async def pause(self) -> None:
        """Pause the torrent session by stopping background work and saving a checkpoint.

        Resume will restart the session using existing state.
        """
        try:
            # Save checkpoint before pausing with full state
            if self.config.disk.checkpoint_enabled:
                try:
                    # Use checkpoint controller to save full state including new fields
                    if (
                        hasattr(self, "checkpoint_controller")
                        and self.checkpoint_controller
                    ):
                        await self.checkpoint_controller.save_checkpoint_state(self)
                    else:
                        await self._save_checkpoint()
                except Exception as e:
                    self.logger.warning("Failed to save checkpoint on pause: %s", e)

            # Stop background tasks
            self._stop_event.set()

            # Use lifecycle controller for task cancellation sequencing
            await self.lifecycle_controller.on_pause(self)

            # Stop heavy components
            if self.pex_manager:
                await self.pex_manager.stop()
            await self.tracker.stop()
            await self.download_manager.stop()

            # Check if torrent was seeding before pausing
            was_seeding = hasattr(self, "info") and self.info.status == "seeding"

            self.info.status = "paused"
            self.logger.info("Paused torrent session: %s", self.info.name)

            # Emit SEEDING_STOPPED event if torrent was seeding (completed)
            if was_seeding:
                try:
                    from ccbt.utils.events import Event, emit_event

                    await emit_event(
                        Event(
                            event_type="seeding_stopped",
                            data={
                                "info_hash": self.info.info_hash.hex(),
                                "name": self.info.name,
                                "reason": "paused",
                            },
                        )
                    )
                except Exception as e:
                    self.logger.debug("Failed to emit SEEDING_STOPPED event: %s", e)
        except Exception:
            self.logger.exception("Failed to pause torrent")
            raise

    async def resume(self) -> None:
        """Resume a previously paused torrent session.

        Restores checkpoint state including peer lists, tracker state,
        and session configuration before restarting the session.
        """
        try:
            # Load and restore checkpoint state if available
            if self.config.disk.checkpoint_enabled and hasattr(
                self, "checkpoint_manager"
            ):
                try:
                    checkpoint = await self.checkpoint_manager.load_checkpoint(
                        self.info.info_hash
                    )
                    if (
                        checkpoint
                        and hasattr(self, "checkpoint_controller")
                        and self.checkpoint_controller
                    ):
                        # Restore checkpoint state (peers, trackers, etc.)
                        await self.checkpoint_controller.resume_from_checkpoint(
                            checkpoint, self
                        )
                        self.logger.info(
                            "Restored checkpoint state before resuming: %s",
                            self.info.name,
                        )
                except Exception as e:
                    self.logger.debug(
                        "Could not restore checkpoint on resume (will use existing state): %s",
                        e,
                    )

            # Use lifecycle controller for resume sequencing
            await self.lifecycle_controller.on_resume(self)

            await self.start(resume=True)
            self.info.status = "downloading"
            self.logger.info("Resumed torrent session: %s", self.info.name)
        except Exception:
            self.logger.exception("Failed to resume torrent")
            raise

    async def cancel(self) -> None:
        """Cancel the torrent session (pause but keep in session).

        Similar to pause but sets status to 'cancelled' and keeps torrent
        in session manager for potential resume later. Does not remove
        downloaded data or remove torrent from session.
        """
        try:
            # Save checkpoint before cancelling with full state
            if self.config.disk.checkpoint_enabled:
                try:
                    # Use checkpoint controller to save full state including new fields
                    if (
                        hasattr(self, "checkpoint_controller")
                        and self.checkpoint_controller
                    ):
                        await self.checkpoint_controller.save_checkpoint_state(self)
                    else:
                        await self._save_checkpoint()
                except Exception as e:
                    self.logger.warning("Failed to save checkpoint on cancel: %s", e)

            # Stop background tasks
            self._stop_event.set()

            # Use lifecycle controller for task cancellation sequencing
            await self.lifecycle_controller.on_stop(self)

            # Stop heavy components
            if self.pex_manager:
                await self.pex_manager.stop()
            await self.tracker.stop()
            await self.download_manager.stop()

            # Check if torrent was seeding before cancelling
            was_seeding = hasattr(self, "info") and self.info.status == "seeding"

            # Set status to cancelled (different from paused)
            self.info.status = "cancelled"
            self.logger.info("Cancelled torrent session: %s", self.info.name)

            # Emit SEEDING_STOPPED event if torrent was seeding (completed)
            if was_seeding:
                try:
                    from ccbt.utils.events import Event, emit_event

                    await emit_event(
                        Event(
                            event_type="seeding_stopped",
                            data={
                                "info_hash": self.info.info_hash.hex(),
                                "name": self.info.name,
                                "reason": "cancelled",
                            },
                        )
                    )
                except Exception as e:
                    self.logger.debug("Failed to emit SEEDING_STOPPED event: %s", e)
        except Exception:
            self.logger.exception("Failed to cancel torrent")
            raise

    async def force_start(self) -> None:
        """Force start the torrent session (bypass queue limits).

        Forces the torrent to start immediately regardless of queue limits.
        Sets priority to maximum and starts/resumes the session.
        """
        try:
            # If paused or cancelled, resume
            if self.info.status in ("paused", "cancelled"):
                await self.resume()
                self.logger.info(
                    "Force started (resumed) torrent session: %s", self.info.name
                )
            # If stopped, start
            elif self.info.status == "stopped":
                await self.start(resume=True)
                self.info.status = "downloading"
                self.logger.info("Force started torrent session: %s", self.info.name)
            # If already active, just log
            elif self.info.status in ("downloading", "seeding", "starting"):
                self.logger.info("Torrent already active: %s", self.info.name)
            else:
                # For any other status, try to start
                await self.start(resume=True)
                self.info.status = "downloading"
                self.logger.info("Force started torrent session: %s", self.info.name)
        except Exception:
            self.logger.exception("Failed to force start torrent")
            raise

    async def _refresh_outbound_pending_peer_queue_metric(self) -> int:
        """Read peer-manager pending queue depth into discovery metrics (PM backlog only)."""
        pm = getattr(self.download_manager, "peer_manager", None)
        depth = 0
        if pm is not None and hasattr(pm, "_pending_peer_queue_lock"):
            try:
                async with pm._pending_peer_queue_lock:
                    depth = len(getattr(pm, "_pending_peer_queue", []) or [])
            except Exception:
                depth = int(
                    self._peer_discovery_metrics.get(
                        "outbound_pending_peer_queue_depth", 0
                    )
                    or 0
                )
        self._peer_discovery_metrics["outbound_pending_peer_queue_depth"] = int(depth)
        # Legacy alias: keep aligned with outbound depth only (never ingress coalescer).
        self._peer_discovery_metrics["pending_depth"] = int(depth)
        return int(depth)

    def _ingress_hold_buffer_max(self) -> int:
        return int(
            getattr(
                self.config.discovery,
                "tracker_ingress_hold_buffer_max",
                500,
            )
            or 500
        )

    def _buffer_tracker_ingress_hold_peers(
        self,
        peers: list[dict[str, Any]],
        *,
        tracker_url: str,
        ingress_source: str,
    ) -> int:
        """Buffer peers while ingress hold is active instead of dropping them."""
        max_buf = self._ingress_hold_buffer_max()
        if max_buf <= 0:
            return 0
        buffered = 0
        for peer in peers:
            ip = peer.get("ip")
            port_raw = peer.get("port")
            if not ip or port_raw is None:
                continue
            try:
                port = int(port_raw)
            except (TypeError, ValueError):
                continue
            if len(self._tracker_ingress_hold_buffer) >= max_buf:
                break
            key = (str(ip), port)
            if key in self._tracker_ingress_hold_buffer:
                continue
            merged_peer = dict(peer)
            merged_peer["ip"] = str(ip)
            merged_peer["port"] = port
            merged_peer.setdefault(
                "peer_source", str(peer.get("peer_source", "tracker") or "tracker")
            )
            merged_peer["_discovery_sources"] = [
                merged_peer["peer_source"],
                ingress_source,
            ]
            merged_peer["_discovery_trackers"] = [tracker_url]
            self._tracker_ingress_hold_buffer[key] = merged_peer
            buffered += 1
        if buffered:
            self._peer_discovery_metrics["ingress_hold_deferred_total"] = (
                int(
                    self._peer_discovery_metrics.get("ingress_hold_deferred_total", 0)
                    or 0
                )
                + buffered
            )
        return buffered

    async def _flush_tracker_ingress_hold_buffer(self) -> int:
        """Re-ingest buffered peers when pending queue depth falls below hold threshold."""
        if not self._tracker_ingress_hold_buffer:
            return 0
        hold_th = self._effective_tracker_ingress_hold_pending_threshold()
        flush_threshold = 0 if hold_th <= 0 else int(hold_th * 0.75)
        depth = await self._refresh_outbound_pending_peer_queue_metric()
        if depth >= flush_threshold:
            return 0
        peer_list = list(self._tracker_ingress_hold_buffer.values())
        self._tracker_ingress_hold_buffer.clear()
        merged = 0
        for peer in peer_list:
            merged += await self._ingest_tracker_discovery_peers(
                [peer],
                tracker_url=str(peer.get("_discovery_trackers", ["hold_buffer"])[0]),
                ingress_source="hold_buffer_flush",
            )
        if merged:
            self._peer_discovery_metrics["ingress_hold_flushed_total"] = (
                int(
                    self._peer_discovery_metrics.get("ingress_hold_flushed_total", 0)
                    or 0
                )
                + merged
            )
        return merged

    async def _defer_immediate_tracker_peers_to_pending(
        self,
        peers: list[dict[str, Any]],
        *,
        reason: str,
        tracker_url: str,
    ) -> int:
        """Enqueue tracker peer dicts when the immediate-connect path defers work."""
        if not peers:
            return 0
        with contextlib.suppress(Exception):
            self.record_discovered_peers(peers, source="tracker")
        pm = getattr(self.download_manager, "peer_manager", None)
        if pm is None:
            self.logger.debug(
                "Deferred immediate tracker peers (%d) skipped: no peer_manager (%s, reason=%s)",
                len(peers),
                tracker_url,
                reason,
            )
            return 0
        # Intake governor: constrain deferred ingestion under sustained backlog.
        max_pending_budget = int(
            getattr(
                self.config.discovery,
                "tracker_immediate_pending_budget_max",
                400,
            )
            or 400
        )
        self._peer_discovery_metrics["deferred_peer_candidates_total"] = int(
            self._peer_discovery_metrics.get("deferred_peer_candidates_total", 0) or 0
        ) + len(peers)
        current_pending = await self._refresh_outbound_pending_peer_queue_metric()
        if current_pending >= max_pending_budget:
            # Preserve diversity floors by retaining at least one candidate per source family.
            original_count = len(peers)
            by_source: dict[str, list[dict[str, Any]]] = {}
            for peer in peers:
                src = str(peer.get("peer_source", "tracker") or "tracker")
                by_source.setdefault(src, []).append(peer)
            budgeted: list[dict[str, Any]] = []
            source_productive = self._peer_discovery_metrics.get(
                "source_productive_score", {}
            )
            ranked_sources = sorted(
                by_source.items(),
                key=lambda item: float(
                    source_productive.get(item[0], 0.0)
                    if isinstance(source_productive, dict)
                    else 0.0
                ),
                reverse=True,
            )
            for _, src_peers in ranked_sources:
                budgeted.extend(src_peers[:1])
            peers = budgeted
            self._peer_discovery_metrics["ingress_budget_drop_total"] = int(
                self._peer_discovery_metrics.get("ingress_budget_drop_total", 0) or 0
            ) + max(0, original_count - len(peers))
        pm_any: Any = pm
        try:
            enq_total = await pm_any.enqueue_peer_dicts_pending(peers, reason=reason)
        except Exception:
            self.logger.exception(
                "enqueue_peer_dicts_pending failed (%s, %s)", reason, tracker_url
            )
            return 0
        if enq_total:
            request_resume = getattr(pm_any, "request_pending_resume", None)
            if callable(request_resume):
                request_resume(reason=reason)
        self.logger.info(
            "peer_discovery_immediate: deferred_enqueue torrent=%s tracker=%s reason=%s "
            "enqueued=%d of %d",
            self.info.name,
            tracker_url,
            reason,
            enq_total,
            len(peers),
        )
        with contextlib.suppress(Exception):
            get_metrics_collector().increment_counter(
                "peer_discovery_immediate_deferred_enqueue_total", enq_total
            )
        return enq_total

    def _get_tracker_immediate_cooldown_until(
        self, tracker_url: str
    ) -> Optional[float]:
        if self._tracker_immediate_per_tracker_cooldown_enabled and tracker_url:
            return self._tracker_immediate_connection_cooldown_by_tracker.get(
                tracker_url
            )
        return self._tracker_immediate_connection_cooldown_until

    def _set_tracker_immediate_cooldown(
        self, *, until: float, reason: str, tracker_url: str
    ) -> None:
        self._tracker_immediate_connection_cooldown_until = until
        self._tracker_immediate_connection_cooldown_reason = reason
        if self._tracker_immediate_per_tracker_cooldown_enabled and tracker_url:
            self._tracker_immediate_connection_cooldown_by_tracker[tracker_url] = until
        bucket = self._peer_discovery_metrics.setdefault(
            "immediate_cooldown_set_total_by_reason", {}
        )
        bucket[reason] = int(bucket.get(reason, 0) or 0) + 1

    def _clear_tracker_immediate_cooldown(self, tracker_url: str = "") -> None:
        self._tracker_immediate_connection_cooldown_until = None
        self._tracker_immediate_connection_cooldown_reason = None
        if self._tracker_immediate_per_tracker_cooldown_enabled and tracker_url:
            self._tracker_immediate_connection_cooldown_by_tracker.pop(
                tracker_url, None
            )

    def _effective_tracker_ingress_hold_pending_threshold(self) -> int:
        """Depth at which new tracker ingress keys are held (may be below configured max).

        Caps a large configured threshold using ``max_peers_per_torrent`` and immediate
        burst so back-pressure engages during tracker storms on low-MPT workloads.
        """
        hold_cfg = int(
            getattr(
                self.config.discovery,
                "tracker_ingress_hold_pending_queue_threshold",
                0,
            )
            or 0
        )
        if hold_cfg <= 0:
            return 0
        mpt = max(
            1, int(getattr(self.config.network, "max_peers_per_torrent", 50) or 50)
        )
        burst = max(
            1,
            int(
                getattr(
                    self.config.discovery,
                    "tracker_immediate_connect_burst_total",
                    16,
                )
                or 16
            ),
        )
        adaptive_cap = max(64, mpt * 2 + burst * 3)
        return min(hold_cfg, adaptive_cap)

    async def _ingest_tracker_discovery_peers(
        self,
        peers: list[dict[str, Any]],
        *,
        tracker_url: str,
        ingress_source: str,
    ) -> int:
        """Coalesce tracker-discovered peers and schedule one submit per window."""
        if not peers:
            return 0
        with contextlib.suppress(Exception):
            self.record_discovered_peers(peers, source="tracker")

        hold_th = self._effective_tracker_ingress_hold_pending_threshold()
        hold_new_keys = False
        if hold_th > 0:
            pm_hold = getattr(self.download_manager, "peer_manager", None)
            depth_hold = 0
            if pm_hold is not None and hasattr(pm_hold, "_pending_peer_queue_lock"):
                try:
                    async with pm_hold._pending_peer_queue_lock:
                        depth_hold = len(
                            getattr(pm_hold, "_pending_peer_queue", []) or []
                        )
                except Exception:
                    depth_hold = 0
            if depth_hold >= hold_th:
                hold_new_keys = True
                if pm_hold is not None:
                    snapshot = getattr(pm_hold, "_snapshot_connection_counts", None)
                    if callable(snapshot):
                        _, active_n, requestable_n = snapshot()
                        max_peers = int(
                            getattr(pm_hold, "max_peers_per_torrent", 50) or 50
                        )
                        if requestable_n == 0 and active_n < max_peers:
                            hold_new_keys = False

        merged = 0
        hold_drops = 0
        async with self._tracker_discovery_ingress_lock:
            for peer in peers:
                ip = peer.get("ip")
                port_raw = peer.get("port")
                if not ip or port_raw is None:
                    continue
                try:
                    port = int(port_raw)
                except (TypeError, ValueError):
                    continue
                key = (str(ip), port)
                existing = self._tracker_discovery_ingress_pending.get(key)
                source_hint = str(peer.get("peer_source", "tracker") or "tracker")
                if existing is None:
                    if hold_new_keys:
                        hold_peer = dict(peer)
                        hold_peer["ip"] = str(ip)
                        hold_peer["port"] = port
                        hold_peer.setdefault("peer_source", source_hint)
                        buffered = self._buffer_tracker_ingress_hold_peers(
                            [hold_peer],
                            tracker_url=tracker_url,
                            ingress_source=ingress_source,
                        )
                        if buffered <= 0:
                            self._peer_discovery_metrics[
                                "ingress_budget_drop_total"
                            ] = (
                                int(
                                    self._peer_discovery_metrics.get(
                                        "ingress_budget_drop_total", 0
                                    )
                                    or 0
                                )
                                + 1
                            )
                            hold_drops += 1
                        else:
                            self._peer_discovery_metrics[
                                "ingress_hold_deferred_total"
                            ] = (
                                int(
                                    self._peer_discovery_metrics.get(
                                        "ingress_hold_deferred_total", 0
                                    )
                                    or 0
                                )
                                + 1
                            )
                        continue
                    merged_peer = dict(peer)
                    merged_peer["ip"] = str(ip)
                    merged_peer["port"] = port
                    merged_peer.setdefault("peer_source", source_hint)
                    merged_peer["_discovery_sources"] = [source_hint, ingress_source]
                    merged_peer["_discovery_trackers"] = [tracker_url]
                    self._tracker_discovery_ingress_pending[key] = merged_peer
                    merged += 1
                    continue

                # Preserve strongest replacement priority and accumulate provenance.
                existing["_replacement_priority"] = max(
                    float(existing.get("_replacement_priority", 0.0)),
                    float(peer.get("_replacement_priority", 0.0)),
                )
                sources = set(existing.get("_discovery_sources", []))
                sources.add(source_hint)
                sources.add(ingress_source)
                existing["_discovery_sources"] = sorted(sources)
                trackers = set(existing.get("_discovery_trackers", []))
                trackers.add(tracker_url)
                existing["_discovery_trackers"] = sorted(trackers)

            if (
                self._tracker_discovery_ingress_task is None
                or self._tracker_discovery_ingress_task.done()
            ):
                self._tracker_discovery_last_submit_status = "owner_started"
                self._tracker_discovery_ingress_task = asyncio.create_task(
                    self._flush_tracker_discovery_ingress(),
                    name=f"tracker_discovery_ingress:{self.info.name}",
                )
                add_bg_task = getattr(self, "add_background_task", None)
                if callable(add_bg_task):
                    add_bg_task(self._tracker_discovery_ingress_task)
                else:
                    # AsyncTorrentSession tracks long-running tasks via metadata task set.
                    self.add_metadata_task(self._tracker_discovery_ingress_task)
                    self._tracker_discovery_ingress_task.add_done_callback(
                        self.remove_metadata_task
                    )
            else:
                # Existing coalescer window is active; this ingress is a queue merge.
                self._tracker_discovery_last_submit_status = "queued_reentrant"
            self._tracker_discovery_pending_growth += max(0, merged)
            coalescer_depth = len(self._tracker_discovery_ingress_pending)
            self._tracker_discovery_last_pending_depth = coalescer_depth
            self._peer_discovery_metrics["ingress_coalescer_depth"] = int(
                coalescer_depth
            )

        await self._refresh_outbound_pending_peer_queue_metric()
        with contextlib.suppress(Exception):
            await self._flush_tracker_ingress_hold_buffer()
        if hold_drops > 0:
            now_m = time.monotonic()
            if now_m - self._ingress_hold_drop_last_log_at >= 30.0:
                self.logger.info(
                    "tracker_ingress_hold_drop torrent=%s dropped_new_keys=%d "
                    "hold_threshold=%d outbound_pending_depth=%d",
                    self.info.name,
                    hold_drops,
                    hold_th,
                    int(
                        self._peer_discovery_metrics.get(
                            "outbound_pending_peer_queue_depth", 0
                        )
                        or 0
                    ),
                )
                self._ingress_hold_drop_last_log_at = now_m

        return merged

    async def _flush_tracker_discovery_ingress(self) -> None:
        """Submit coalesced tracker peers once per coalescing window."""
        try:
            await asyncio.sleep(self._tracker_discovery_coalesce_window_s)
            async with self._tracker_discovery_ingress_lock:
                peer_list = list(self._tracker_discovery_ingress_pending.values())
                self._tracker_discovery_ingress_pending.clear()
            self._peer_discovery_metrics["ingress_coalescer_depth"] = 0
            if not peer_list or self.is_stopped():
                return
            flush_batch_size = len(peer_list)
            self._tracker_discovery_last_submit_monotonic = time.monotonic()
            helper = PeerConnectionHelper(self)
            submit = await helper.connect_peers_to_download(peer_list)
            submit_status = str(getattr(submit, "status", "owner_started"))
            self._tracker_discovery_last_submit_status = submit_status
            queue_depth = getattr(submit, "queue_depth_after", None)
            self._tracker_discovery_last_queue_depth = queue_depth
            curr_pm_depth = int(queue_depth or 0)
            if submit_status == "queued_reentrant":
                prev_pm = self._tracker_discovery_last_pm_queue_depth
                if prev_pm is None:
                    self._tracker_reentrant_non_progress_cycles = 0
                elif curr_pm_depth >= prev_pm:
                    self._tracker_reentrant_non_progress_cycles += 1
                else:
                    self._tracker_reentrant_non_progress_cycles = 0
            else:
                self._tracker_reentrant_non_progress_cycles = 0
            self._tracker_discovery_last_pm_queue_depth = curr_pm_depth
            self._peer_discovery_metrics["queued_reentrant_non_progress_cycles"] = int(
                self._tracker_reentrant_non_progress_cycles
            )
            self._peer_discovery_metrics["outbound_pending_peer_queue_depth"] = (
                curr_pm_depth
            )
            self._peer_discovery_metrics["pending_depth"] = curr_pm_depth
            # Fail-fast alert when reentrant non-progress persists under low requestable.
            if self._tracker_reentrant_non_progress_cycles >= 3:
                last_state = self._peer_discovery_metrics.get("last_recovery_state", {})
                requestable_cached = int(
                    (last_state or {}).get("requestable_peers", 0)
                    if isinstance(last_state, dict)
                    else 0
                )
                requestable_fresh = requestable_cached
                with contextlib.suppress(Exception):
                    swarm_now = await self._get_swarm_recovery_state()
                    requestable_fresh = int(
                        swarm_now.get("requestable_peers", requestable_cached) or 0
                    )
                if requestable_fresh <= 1:
                    self.logger.warning(
                        "pd_alert_reentrant_non_progress torrent=%s cycles=%d "
                        "pm_queue_depth=%s flush_batch=%d coalescer_depth=0 "
                        "requestable_fresh=%d requestable_cached=%d",
                        self.info.name,
                        self._tracker_reentrant_non_progress_cycles,
                        queue_depth,
                        flush_batch_size,
                        requestable_fresh,
                        requestable_cached,
                    )
            self.logger.debug(
                "tracker_discovery_ingress: submitted %d coalesced peer(s) status=%s queue_depth=%s",
                len(peer_list),
                submit_status,
                self._tracker_discovery_last_queue_depth,
            )
        except Exception:
            self.logger.exception("tracker discovery ingress flush failed")
        finally:
            self._tracker_discovery_pending_growth = 0
            self._tracker_discovery_ingress_task = None

    def record_dht_candidate_intel(
        self, peers: list[dict[str, Any]], *, source: str = "dht"
    ) -> None:
        """Track DHT candidates for deficit-time promotion and corroboration."""
        if not peers:
            return
        now = time.time()
        for peer in peers:
            ip = peer.get("ip")
            port_raw = peer.get("port")
            if not ip or port_raw is None:
                continue
            try:
                port = int(port_raw)
            except (TypeError, ValueError):
                continue
            key = f"{ip}:{port}"
            entry = self._dht_candidate_cache.get(key)
            if entry is None:
                self._peer_discovery_metrics["dht_candidate_cache_new_entry_total"] = (
                    int(
                        self._peer_discovery_metrics.get(
                            "dht_candidate_cache_new_entry_total", 0
                        )
                        or 0
                    )
                    + 1
                )
                with contextlib.suppress(Exception):
                    get_metrics_collector().increment_counter(
                        "peer_discovery_dht_candidate_cache_new_total", 1
                    )
                entry = {
                    "ip": str(ip),
                    "port": port,
                    "first_seen": now,
                    "last_seen": now,
                    "sightings": 0,
                    "source_counts": {},
                    "confidence": 0.0,
                    "success_count": 0,
                    "failure_count": 0,
                    "last_failure_at": 0.0,
                    "last_success_at": 0.0,
                    "penalty": 0.0,
                    "score": 0.0,
                }
                self._dht_candidate_cache[key] = entry
            else:
                self._peer_discovery_metrics["dht_candidate_cache_refresh_total"] = (
                    int(
                        self._peer_discovery_metrics.get(
                            "dht_candidate_cache_refresh_total", 0
                        )
                        or 0
                    )
                    + 1
                )
                with contextlib.suppress(Exception):
                    get_metrics_collector().increment_counter(
                        "peer_discovery_dht_candidate_cache_refresh_total", 1
                    )
            entry["last_seen"] = now
            entry["sightings"] = int(entry.get("sightings", 0) or 0) + 1
            source_counts = cast("dict[str, Any]", entry.get("source_counts") or {})
            source_counts[source] = int(source_counts.get(source, 0) or 0) + 1
            entry["source_counts"] = source_counts
            # Confidence grows with sightings and corroboration by additional sources.
            corroboration = max(0, len(source_counts) - 1)
            entry["confidence"] = min(
                1.0,
                0.25 * min(3, int(entry["sightings"]))
                + 0.2 * corroboration
                + (0.15 if "tracker" in source_counts else 0.0),
            )
            entry["score"] = self._compute_dht_candidate_score(entry, now=now)
        self.prune_dht_candidate_intel(now=now)

    def record_dht_candidate_success(self, peers: list[dict[str, Any]]) -> None:
        """Reward candidates that yielded useful connection outcomes."""
        if not peers:
            return
        now = time.time()
        for peer in peers:
            key = f"{peer.get('ip', '')}:{int(peer.get('port', 0) or 0)}"
            entry = self._dht_candidate_cache.get(key)
            if entry is None:
                continue
            entry["success_count"] = int(entry.get("success_count", 0) or 0) + 1
            entry["last_success_at"] = now
            entry["penalty"] = max(0.0, float(entry.get("penalty", 0.0) or 0.0) - 0.15)
            entry["score"] = self._compute_dht_candidate_score(entry, now=now)

    def record_dht_candidate_failure(
        self, peers: list[dict[str, Any]], *, reason: str = "unknown"
    ) -> None:
        """Penalize repeatedly failing DHT-only one-off candidates."""
        if not peers:
            return
        now = time.time()
        for peer in peers:
            key = f"{peer.get('ip', '')}:{int(peer.get('port', 0) or 0)}"
            entry = self._dht_candidate_cache.get(key)
            if entry is None:
                continue
            entry["failure_count"] = int(entry.get("failure_count", 0) or 0) + 1
            entry["last_failure_at"] = now
            source_counts = entry.get("source_counts", {})
            is_dht_only = len(source_counts) <= 1 and "dht_callback" in source_counts
            failure_weight = 0.35 if is_dht_only else 0.18
            # One-off + repeated failures are heavily deprioritized.
            if is_dht_only and int(entry.get("sightings", 0) or 0) <= 2:
                failure_weight += 0.2
            entry["penalty"] = min(
                1.5,
                float(entry.get("penalty", 0.0) or 0.0) + failure_weight,
            )
            entry["last_failure_reason"] = reason
            entry["score"] = self._compute_dht_candidate_score(entry, now=now)

    def _compute_dht_candidate_score(
        self, entry: dict[str, Any], *, now: Optional[float] = None
    ) -> float:
        """Compute promotion score from confidence, corroboration, and penalties."""
        current = now if now is not None else time.time()
        source_counts = entry.get("source_counts", {})
        corroboration = max(0, len(source_counts) - 1)
        confidence = float(entry.get("confidence", 0.0) or 0.0)
        sightings = int(entry.get("sightings", 0) or 0)
        success_count = int(entry.get("success_count", 0) or 0)
        failure_count = int(entry.get("failure_count", 0) or 0)
        penalty = float(entry.get("penalty", 0.0) or 0.0)
        last_failure_at = float(entry.get("last_failure_at", 0.0) or 0.0)
        if last_failure_at > 0.0:
            age = max(0.0, current - last_failure_at)
            decay_window = max(30.0, self._dht_candidate_penalty_decay_s)
            decay = min(1.0, age / decay_window)
            penalty *= max(0.1, 1.0 - decay)
        score = (
            confidence
            + 0.12 * min(3, corroboration)
            + 0.06 * min(5, sightings)
            + 0.1 * min(4, success_count)
            - 0.08 * min(6, failure_count)
            - penalty
        )
        return float(max(0.0, min(2.0, score)))

    def prune_dht_candidate_intel(self, *, now: Optional[float] = None) -> None:
        """Drop expired DHT candidate intel entries."""
        current = now if now is not None else time.time()
        ttl_s = float(max(30.0, self._dht_candidate_cache_ttl_s))
        stale_keys = [
            key
            for key, entry in self._dht_candidate_cache.items()
            if current - float(entry.get("last_seen", 0.0) or 0.0) > ttl_s
        ]
        for key in stale_keys:
            self._dht_candidate_cache.pop(key, None)

    async def select_dht_candidate_promotions(
        self,
        *,
        existing_peers: list[dict[str, Any]],
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """Return top cached DHT peers when swarm remains requestable-deficient."""
        self.prune_dht_candidate_intel()
        if not self._dht_candidate_cache:
            return []
        state = await self._get_swarm_recovery_state()
        requestable = int(state.get("requestable_peers", 0) or 0)
        productive = int(state.get("productive_peers", 0) or 0)
        if requestable > 0 and productive > 0:
            return []
        existing_keys = {
            (str(peer.get("ip", "")), int(peer.get("port", 0) or 0))
            for peer in existing_peers
        }
        cap = int(limit or self._dht_candidate_promotion_cap or 12)
        dht_only_cap = int(max(0, self._dht_candidate_promotion_cap_dht_only))
        ranked = sorted(
            self._dht_candidate_cache.values(),
            key=lambda entry: (
                float(entry.get("score", self._compute_dht_candidate_score(entry))),
                int(entry.get("sightings", 0) or 0),
                float(entry.get("last_seen", 0.0) or 0.0),
            ),
            reverse=True,
        )
        promotions: list[dict[str, Any]] = []
        dht_only_promoted = 0
        for entry in ranked:
            candidate_key = (str(entry.get("ip", "")), int(entry.get("port", 0) or 0))
            if candidate_key in existing_keys:
                continue
            source_counts = entry.get("source_counts", {})
            is_dht_only = len(source_counts) <= 1 and "dht_callback" in source_counts
            if is_dht_only and dht_only_promoted >= dht_only_cap:
                continue
            promotions.append(
                {
                    "ip": candidate_key[0],
                    "port": candidate_key[1],
                    "peer_source": "dht",
                    "_dht_candidate_confidence": float(
                        entry.get("confidence", 0.0) or 0.0
                    ),
                    "_dht_candidate_sightings": int(entry.get("sightings", 0) or 0),
                    "_dht_candidate_score": float(
                        entry.get("score", self._compute_dht_candidate_score(entry))
                    ),
                    "_replacement_priority": float(
                        entry.get("score", self._compute_dht_candidate_score(entry))
                    ),
                }
            )
            if is_dht_only:
                dht_only_promoted += 1
            if len(promotions) >= max(0, cap):
                break
        if promotions:
            self._peer_discovery_metrics["dht_candidate_promotion_selected_total"] = (
                int(
                    self._peer_discovery_metrics.get(
                        "dht_candidate_promotion_selected_total", 0
                    )
                    or 0
                )
                + len(promotions)
            )
            with contextlib.suppress(Exception):
                get_metrics_collector().increment_counter(
                    "peer_discovery_dht_candidate_promotion_total",
                    len(promotions),
                )
        return promotions

    def _register_immediate_connection_callback(self) -> None:
        """Register immediate connection callback for tracker responses.

        This connects peers IMMEDIATELY when tracker responses arrive,
        before the announce loop processes them. This is the highest priority
        connection path as requested by the user.
        """

        async def immediate_peer_connection(
            peers: list[dict[str, Any]], tracker_url: str
        ) -> None:
            """Immediate peer connection callback - connects peers as soon as they arrive."""
            if not peers or self.is_stopped():
                return

            connection_start_time = time.time()

            callback_started_batches = False
            callback_tracker_url = (tracker_url or "").strip()
            cooldown_until = self._get_tracker_immediate_cooldown_until(
                callback_tracker_url
            )
            if cooldown_until is not None and connection_start_time < cooldown_until:
                remaining = cooldown_until - connection_start_time
                self.logger.info(
                    "peer_discovery_immediate: debounce_cooldown_skip torrent=%s tracker=%s "
                    "peers=%d cooldown_remaining_s=%.2f reason=%s",
                    self.info.name,
                    tracker_url,
                    len(peers),
                    remaining,
                    self._tracker_immediate_connection_cooldown_reason or "unknown",
                )
                self.logger.debug(
                    "⚡ IMMEDIATE CONNECTION: In debounce cooldown until %.1fs; skipping %d peer(s) from %s",
                    remaining,
                    len(peers),
                    tracker_url,
                )
                with contextlib.suppress(Exception):
                    get_metrics_collector().increment_counter(
                        "peer_discovery_immediate_debounce_skip_total"
                    )
                await self._defer_immediate_tracker_peers_to_pending(
                    peers,
                    reason="immediate_debounce_cooldown_skip",
                    tracker_url=tracker_url,
                )
                return

            streak = int(
                self._peer_discovery_metrics.get("zero_active_batch_streak", 0) or 0
            )
            short_k = int(
                getattr(
                    self.config.network,
                    "tracker_zero_active_batches_before_dht_short_circuit",
                    3,
                )
                or 3
            )
            if streak >= short_k and streak > self._last_immediate_zero_streak_log:
                self.logger.info(
                    "⚡ IMMEDIATE CONNECTION: zero-active batch streak crossed threshold (%d >= %d) for %s",
                    streak,
                    short_k,
                    self.info.name,
                )
                self._last_immediate_zero_streak_log = streak
            elif streak == 0 and self._last_immediate_zero_streak_log != 0:
                self._last_immediate_zero_streak_log = 0

            # Circuit-breaker: when callbacks arrive in bursts while zero-active streak is high,
            # skip this callback and apply short cooldown to avoid immediate-connection churn.
            while (
                self._tracker_immediate_connect_timestamps
                and connection_start_time
                - self._tracker_immediate_connect_timestamps[0]
                > self._tracker_immediate_connect_window_s
            ):
                self._tracker_immediate_connect_timestamps.popleft()
            if (
                streak >= max(2, short_k - 1)
                and len(self._tracker_immediate_connect_timestamps)
                >= self._tracker_immediate_connect_window_cap
            ):
                cooldown_seconds = min(3.0, 0.6 + 0.25 * streak)
                self._set_tracker_immediate_cooldown(
                    until=(connection_start_time + cooldown_seconds),
                    reason="burst_circuit_breaker",
                    tracker_url=callback_tracker_url,
                )
                self.logger.info(
                    "peer_discovery_immediate: burst_circuit_breaker torrent=%s tracker=%s "
                    "callbacks_in_window=%d window_s=%.1f streak=%d peers=%d cooldown_s=%.2f",
                    self.info.name,
                    tracker_url,
                    len(self._tracker_immediate_connect_timestamps),
                    self._tracker_immediate_connect_window_s,
                    streak,
                    len(peers),
                    cooldown_seconds,
                )
                self.logger.info(
                    "⚡ IMMEDIATE CONNECTION: burst cap engaged (callbacks=%d within %.1fs, streak=%d); "
                    "deferring %d peer(s) to pending queue and cooling down %.1fs",
                    len(self._tracker_immediate_connect_timestamps),
                    self._tracker_immediate_connect_window_s,
                    streak,
                    len(peers),
                    cooldown_seconds,
                )
                with contextlib.suppress(Exception):
                    get_metrics_collector().increment_counter(
                        "peer_discovery_immediate_burst_cap_total"
                    )
                await self._defer_immediate_tracker_peers_to_pending(
                    peers,
                    reason="immediate_circuit_breaker_burst",
                    tracker_url=tracker_url,
                )
                return
            self._tracker_immediate_connect_timestamps.append(connection_start_time)

            self.record_discovered_peers(peers, source="tracker")

            # Note: Set timestamp to indicate tracker peers are being connected
            # This prevents DHT from starting until tracker connections complete
            # Use timestamp to handle multiple concurrent callbacks - extend the time if needed
            max_wait_time = 4.0 if self._metadata_is_incomplete() else 2.0
            if streak >= short_k:
                max_wait_time = min(max_wait_time, 0.5)
                self.logger.info(
                    "⚡ IMMEDIATE CONNECTION: zero-active batch streak=%d (>=%d): "
                    "shortening tracker→DHT deferral to %.1fs",
                    streak,
                    short_k,
                    max_wait_time,
                )
            max_peers_per_torrent = getattr(
                self.config.network,
                "max_peers_per_torrent",
                self._tracker_immediate_connect_burst_total,
            )
            configured_max_peers = (
                max_peers_per_torrent
                if isinstance(max_peers_per_torrent, int) and max_peers_per_torrent > 0
                else self._tracker_immediate_connect_burst_total
            )
            # Use tracker + peer_source bucketing to avoid collapsing all responses from one
            # announce into a single bucket. This preserves diversity between tracker URLs
            # while still allowing a larger immediate batch from a single source.
            cap_mode = "half_max_peers"
            _disc_cap = getattr(self.config, "discovery", None)
            if _disc_cap is not None:
                raw_mode = getattr(
                    _disc_cap, "tracker_immediate_per_source_cap_mode", "half_max_peers"
                )
                cap_mode = (
                    str(raw_mode or "half_max_peers").strip().lower().replace("-", "_")
                )
            if cap_mode == "full_max_peers":
                per_source_peer_cap = configured_max_peers
            else:
                per_source_peer_cap = max(1, configured_max_peers // 2)
            base_per_source_limit = min(
                self._tracker_immediate_connect_burst_per_source,
                per_source_peer_cap,
            )
            pending_depth_hint = (
                await self._refresh_outbound_pending_peer_queue_metric()
            )
            pressure_mode = "normal"
            if pending_depth_hint >= 400:
                pressure_mode = "critical"
                per_source_limit = max(1, base_per_source_limit // 4)
            elif pending_depth_hint >= 200:
                pressure_mode = "high"
                per_source_limit = max(1, base_per_source_limit // 2)
            else:
                per_source_limit = base_per_source_limit
            per_torrent_limit = min(
                self._tracker_immediate_connect_burst_total,
                configured_max_peers,
            )

            self.logger.debug(
                "⚡ IMMEDIATE CONNECTION limits for %s: burst_total=%d burst_per_source=%d "
                "configured_max_peers=%d per_source_limit=%d per_torrent_limit=%d",
                self.info.name,
                self._tracker_immediate_connect_burst_total,
                self._tracker_immediate_connect_burst_per_source,
                configured_max_peers,
                per_source_limit,
                per_torrent_limit,
            )

            # If flag is already set, extend it if this callback started later
            if self._tracker_peers_connecting_until is None:  # type: ignore[attr-defined]
                self._tracker_peers_connecting_until = (
                    connection_start_time + max_wait_time
                )  # type: ignore[attr-defined]
            else:
                # Extend the time if this callback started after the previous one
                current_until = self._tracker_peers_connecting_until  # type: ignore[attr-defined]
                new_until = connection_start_time + max_wait_time
                if new_until > current_until:
                    self._tracker_peers_connecting_until = new_until  # type: ignore[attr-defined]

            self.logger.info(
                "⚡ IMMEDIATE CONNECTION: Received %d peer(s) from %s - connecting IMMEDIATELY (bypassing announce loop, blocking DHT until %.1fs)",
                len(peers),
                tracker_url,
                self._tracker_peers_connecting_until - connection_start_time,  # type: ignore[attr-defined]
            )

            try:
                # Wait for peer_manager to be ready (up to 5 seconds)
                has_peer_manager = (
                    hasattr(self.download_manager, "peer_manager")
                    and self.download_manager.peer_manager is not None
                )

                if not has_peer_manager:
                    self.logger.warning(
                        "⚡ IMMEDIATE CONNECTION: peer_manager not ready, waiting up to 5 seconds...",
                    )
                    for retry in range(10):  # 10 retries * 0.5s = 5 seconds
                        await asyncio.sleep(0.5)
                        has_peer_manager = (
                            hasattr(self.download_manager, "peer_manager")
                            and self.download_manager.peer_manager is not None
                        )
                        if has_peer_manager:
                            self.logger.info(
                                "⚡ IMMEDIATE CONNECTION: peer_manager ready after %.1fs",
                                (retry + 1) * 0.5,
                            )
                            break

                if has_peer_manager and self.download_manager.peer_manager:
                    # Deduplicate peers (full list for overflow / saturation enqueue)
                    seen_peers = set()
                    deduped_tracker_peers: list[dict[str, Any]] = []
                    for peer in peers:
                        peer_key = (peer.get("ip"), peer.get("port"))
                        if peer_key not in seen_peers:
                            seen_peers.add(peer_key)
                            deduped_tracker_peers.append(peer)

                    pm = self.download_manager.peer_manager
                    pm_any: Any = pm
                    if hasattr(pm, "get_active_peers"):
                        active_connected = len(pm.get_active_peers())
                    else:
                        active_connected = len(
                            [
                                c
                                for c in pm.connections.values()
                                if hasattr(c, "is_active") and c.is_active()
                            ]
                        )
                    peer_connection_capacity = max(
                        0,
                        configured_max_peers - active_connected,
                    )
                    self.logger.debug(
                        "⚡ IMMEDIATE CONNECTION capacity for %s: "
                        "deduped_peers=%d peer_connection_capacity=%d "
                        "(active=%d max=%d)",
                        self.info.name,
                        len(deduped_tracker_peers),
                        peer_connection_capacity,
                        active_connected,
                        configured_max_peers,
                    )
                    if peer_connection_capacity <= 0:
                        self._set_tracker_immediate_cooldown(
                            until=(connection_start_time + 1.5),
                            reason="per_torrent_saturated",
                            tracker_url=callback_tracker_url,
                        )
                        self.logger.debug(
                            "⚡ IMMEDIATE CONNECTION: per-torrent slots saturated for %s "
                            "(connected=%d, max=%d); enqueueing %d deduped peer(s) pending",
                            self.info.name,
                            len(pm.connections),
                            configured_max_peers,
                            len(deduped_tracker_peers),
                        )
                        enq_sat = await pm_any.enqueue_peer_dicts_pending(
                            deduped_tracker_peers,
                            reason="tracker_immediate_per_torrent_saturated",
                        )
                        if enq_sat:
                            request_resume = getattr(
                                pm_any,
                                "request_pending_resume",
                                None,
                            )
                            if callable(request_resume):
                                request_resume(
                                    reason="tracker_immediate_per_torrent_saturated",
                                )
                        return

                    # Magnet cold start: schedule metadata fetch before bulk peer connect.
                    if self._metadata_is_incomplete():
                        now_meta = time.time()
                        severe_metadata_starvation = False
                        with contextlib.suppress(Exception):
                            swarm_state_for_metadata = (
                                await self._get_swarm_recovery_state()
                            )
                            severe_metadata_starvation = bool(
                                swarm_state_for_metadata["metadata_incomplete"]
                                and int(swarm_state_for_metadata["requestable_peers"])
                                == 0
                                and int(swarm_state_for_metadata["productive_peers"])
                                == 0
                                and int(
                                    swarm_state_for_metadata["peers_with_piece_info"]
                                )
                                == 0
                            )
                        if not self._tracker_metadata_fallback_in_progress and (
                            severe_metadata_starvation
                            or now_meta - self._last_tracker_metadata_fallback_at
                            >= 15.0
                        ):
                            from ccbt.piece.async_metadata_exchange import (
                                rank_peers_for_metadata_fetch,
                            )

                            peer_subset = rank_peers_for_metadata_fetch(
                                deduped_tracker_peers
                            )[: min(50, len(deduped_tracker_peers))]
                            self._last_tracker_metadata_fallback_at = now_meta
                            self._tracker_metadata_fallback_in_progress = True

                            async def tracker_metadata_fallback_early() -> None:
                                try:
                                    self.logger.info(
                                        "🧲 TRACKER METADATA FALLBACK: Starting standalone metadata fetch against %d tracker peer(s) for %s",
                                        len(peer_subset),
                                        self.info.name,
                                    )
                                    await self.handle_magnet_metadata_exchange(
                                        peer_subset,
                                        metadata_source="tracker_immediate",
                                    )
                                finally:
                                    self._tracker_metadata_fallback_in_progress = False

                            metadata_task = asyncio.create_task(
                                tracker_metadata_fallback_early()
                            )
                            self.add_metadata_task(metadata_task)
                            metadata_task.add_done_callback(self.remove_metadata_task)

                    bounded_peer_list: list[dict[str, Any]] = []
                    source_counts: dict[str, int] = {}
                    tracker_source = (tracker_url or "").strip() or "tracker"
                    for peer in deduped_tracker_peers:
                        source = str(peer.get("peer_source", "tracker") or "tracker")
                        source_key = f"{tracker_source}|{source}"
                        if source_counts.get(source_key, 0) >= per_source_limit:
                            continue
                        if len(bounded_peer_list) >= per_torrent_limit:
                            break
                        if len(bounded_peer_list) >= peer_connection_capacity:
                            break
                        source_counts[source_key] = source_counts.get(source_key, 0) + 1
                        bounded_peer_list.append(peer)

                    bounded_keys = {
                        (p.get("ip"), p.get("port")) for p in bounded_peer_list
                    }
                    overflow_peers = [
                        p
                        for p in deduped_tracker_peers
                        if (p.get("ip"), p.get("port")) not in bounded_keys
                    ]

                    unique_peer_list = bounded_peer_list
                    if unique_peer_list:
                        callback_started_batches = True
                        self.logger.info(
                            "⚡ IMMEDIATE CONNECTION: Connecting %d bounded peer(s) immediately for %s",
                            len(unique_peer_list),
                            self.info.name,
                        )
                        try:
                            merged = await self._ingest_tracker_discovery_peers(
                                unique_peer_list,
                                tracker_url=tracker_url,
                                ingress_source="tracker_immediate",
                            )
                            submit_status = self._tracker_discovery_last_submit_status
                            material_queue_growth = merged >= 2
                            if (
                                submit_status == "queued_reentrant"
                                and not material_queue_growth
                            ):
                                # Keep tracker->DHT deferral short for reentrant queue merges that do not
                                # materially increase pending work.
                                shortened_until = time.time() + 0.25
                                current_until = self._tracker_peers_connecting_until  # type: ignore[attr-defined]
                                if (
                                    current_until is None
                                    or shortened_until < current_until
                                ):
                                    self._tracker_peers_connecting_until = (
                                        shortened_until  # type: ignore[attr-defined]
                                    )
                            elif submit_status in {"owner_started", None}:
                                self._clear_tracker_immediate_cooldown(
                                    callback_tracker_url
                                )
                            self.logger.info(
                                "✅ IMMEDIATE CONNECTION: Coalesced %d peer(s) from %d immediate candidate(s) for %s "
                                "(submit_status=%s material_queue_growth=%s)",
                                merged,
                                len(unique_peer_list),
                                self.info.name,
                                submit_status,
                                material_queue_growth,
                            )

                            metadata_incomplete = self._metadata_is_incomplete()
                            severe_metadata_starvation = False
                            with contextlib.suppress(Exception):
                                swarm_state_for_metadata = (
                                    await self._get_swarm_recovery_state()
                                )
                                severe_metadata_starvation = bool(
                                    swarm_state_for_metadata["metadata_incomplete"]
                                    and int(
                                        swarm_state_for_metadata["requestable_peers"]
                                    )
                                    == 0
                                    and int(
                                        swarm_state_for_metadata["productive_peers"]
                                    )
                                    == 0
                                    and int(
                                        swarm_state_for_metadata[
                                            "peers_with_piece_info"
                                        ]
                                    )
                                    == 0
                                )

                            now = time.time()
                            fallback_cooldown = 15.0
                            defer_metadata_fallback = False
                            with contextlib.suppress(Exception):
                                pm = getattr(
                                    self.download_manager, "peer_manager", None
                                )
                                if (
                                    pm is not None
                                    and not severe_metadata_starvation
                                    and bool(
                                        getattr(
                                            pm,
                                            "_batch_owner_active",
                                            getattr(
                                                pm,
                                                "_connection_batches_in_progress",
                                                False,
                                            ),
                                        )
                                    )
                                ):
                                    conns = getattr(pm, "connections", None)
                                    if isinstance(conns, dict) and len(conns) == 0:
                                        defer_metadata_fallback = True
                            if (
                                metadata_incomplete
                                and not self._tracker_metadata_fallback_in_progress
                                and not defer_metadata_fallback
                                and (
                                    severe_metadata_starvation
                                    or now - self._last_tracker_metadata_fallback_at
                                    >= fallback_cooldown
                                )
                            ):
                                from ccbt.piece.async_metadata_exchange import (
                                    rank_peers_for_metadata_fetch,
                                )

                                peer_subset = rank_peers_for_metadata_fetch(
                                    deduped_tracker_peers
                                )[: min(50, len(deduped_tracker_peers))]
                                self._last_tracker_metadata_fallback_at = now
                                self._tracker_metadata_fallback_in_progress = True

                                async def tracker_metadata_fallback() -> None:
                                    try:
                                        self.logger.info(
                                            "🧲 TRACKER METADATA FALLBACK: Starting standalone metadata fetch against %d tracker peer(s) for %s",
                                            len(peer_subset),
                                            self.info.name,
                                        )
                                        await self.handle_magnet_metadata_exchange(
                                            peer_subset,
                                            metadata_source="tracker_immediate",
                                        )
                                    finally:
                                        self._tracker_metadata_fallback_in_progress = (
                                            False
                                        )

                                metadata_task = asyncio.create_task(
                                    tracker_metadata_fallback()
                                )
                                self.add_metadata_task(metadata_task)
                                metadata_task.add_done_callback(
                                    self.remove_metadata_task
                                )

                            # Note: Ensure download starts immediately after connecting peers
                            # This ensures piece requests are sent as soon as connections are established
                            # For magnet links, metadata may have been received, so we need to restart download
                            if hasattr(self, "piece_manager") and self.piece_manager:
                                try:
                                    # Check if metadata is available (num_pieces > 0)
                                    num_pieces = getattr(
                                        self.piece_manager, "num_pieces", 0
                                    )
                                    is_downloading = getattr(
                                        self.piece_manager, "is_downloading", False
                                    )

                                    # If metadata is available and download hasn't started properly, restart it
                                    if num_pieces > 0 and hasattr(
                                        self.piece_manager, "start_download"
                                    ):
                                        self.logger.info(
                                            "🚀 IMMEDIATE CONNECTION: Triggering download start after connecting %d peer(s) (num_pieces=%d, is_downloading=%s)",
                                            len(unique_peer_list),
                                            num_pieces,
                                            is_downloading,
                                        )
                                        # Use peer_manager from download_manager
                                        peer_manager = (
                                            self.download_manager.peer_manager
                                        )  # type: ignore[union-attr]
                                        if asyncio.iscoroutinefunction(
                                            self.piece_manager.start_download
                                        ):
                                            await self.piece_manager.start_download(
                                                peer_manager
                                            )
                                        else:
                                            self.piece_manager.start_download(
                                                peer_manager
                                            )
                                        self.logger.info(
                                            "✅ IMMEDIATE CONNECTION: Download started after connecting peers (num_pieces=%d)",
                                            num_pieces,
                                        )
                                except Exception as e:
                                    self.logger.warning(
                                        "Failed to start download after immediate connection: %s",
                                        e,
                                        exc_info=True,
                                    )

                            swarm_state = await self._get_swarm_recovery_state()
                            if self._swarm_requires_fast_recovery(swarm_state):
                                accelerated_until = time.time() + 0.25
                                current_until = self._tracker_peers_connecting_until  # type: ignore[attr-defined]
                                if (
                                    current_until is not None
                                    and accelerated_until < current_until
                                ):
                                    self._tracker_peers_connecting_until = (
                                        accelerated_until  # type: ignore[attr-defined]
                                    )
                                _payload_msg = (
                                    "⚡ IMMEDIATE CONNECTION: Tracker peers connected but swarm is still not "
                                    "payload-capable (active=%d, productive=%d, requestable=%d, piece_info=%d). "
                                    "Shortening DHT delay."
                                )
                                _payload_args = (
                                    int(swarm_state["active_peers"]),
                                    int(swarm_state["productive_peers"]),
                                    int(swarm_state["requestable_peers"]),
                                    int(swarm_state["peers_with_piece_info"]),
                                )
                                if bool(swarm_state.get("metadata_incomplete", False)):
                                    self.logger.debug(_payload_msg, *_payload_args)
                                else:
                                    self.logger.info(_payload_msg, *_payload_args)

                        except Exception as e:
                            self.logger.warning(
                                "Failed to connect peers immediately: %s",
                                e,
                                exc_info=True,
                            )

                    if overflow_peers:
                        hold_th = (
                            self._effective_tracker_ingress_hold_pending_threshold()
                        )
                        pending_depth = (
                            await self._refresh_outbound_pending_peer_queue_metric()
                        )
                        if hold_th > 0 and pending_depth >= hold_th:
                            buffered = self._buffer_tracker_ingress_hold_peers(
                                overflow_peers,
                                tracker_url=tracker_url,
                                ingress_source="tracker_immediate_overflow",
                            )
                            self.logger.debug(
                                "⚡ IMMEDIATE CONNECTION: buffered %d overflow peer(s) "
                                "(pending=%d hold_th=%d) for %s",
                                buffered,
                                pending_depth,
                                hold_th,
                                self.info.name,
                            )
                        else:
                            enq_over = await pm_any.enqueue_peer_dicts_pending(
                                overflow_peers,
                                reason=f"tracker_immediate_overflow:{pressure_mode}",
                            )
                            if enq_over:
                                self.logger.debug(
                                    "⚡ IMMEDIATE CONNECTION: enqueued %d overflow "
                                    "peer(s) pending for %s",
                                    enq_over,
                                    self.info.name,
                                )
                else:
                    self.logger.warning(
                        "⚡ IMMEDIATE CONNECTION: peer_manager still not ready after 5 seconds, peers will be connected via announce loop",
                    )
            finally:
                # Note: Clear flag only if this callback's time has expired
                # This allows multiple callbacks to coordinate properly
                if self._tracker_peers_connecting_until:  # type: ignore[attr-defined]
                    if time.time() >= self._tracker_peers_connecting_until:  # type: ignore[attr-defined]
                        self._tracker_peers_connecting_until = None  # type: ignore[attr-defined]
                        self._clear_tracker_immediate_cooldown(callback_tracker_url)
                        self.logger.info(
                            "✅ IMMEDIATE CONNECTION: Tracker peer connection wait period expired (flag cleared, DHT can now start if needed)"
                        )
                    else:
                        peer_manager = getattr(
                            self.download_manager, "peer_manager", None
                        )
                        batches_active = bool(
                            getattr(
                                peer_manager,
                                "_batch_owner_active",
                                getattr(
                                    peer_manager,
                                    "_connection_batches_in_progress",
                                    False,
                                ),
                            )
                            if peer_manager
                            else False
                        )
                        if not batches_active:
                            submit_status = self._tracker_discovery_last_submit_status
                            pending_growth = int(
                                getattr(self, "_tracker_discovery_pending_growth", 0)
                                or 0
                            )
                            if callback_started_batches and not (
                                submit_status == "queued_reentrant"
                                and pending_growth < 2
                            ):
                                self._set_tracker_immediate_cooldown(
                                    until=(time.time() + 1.0),
                                    reason="post_submit_backoff",
                                    tracker_url=callback_tracker_url,
                                )
                        self.logger.debug(
                            "⏸️ IMMEDIATE CONNECTION: Other callbacks still active, keeping flag set until %.1fs",
                            self._tracker_peers_connecting_until - time.time(),  # type: ignore[attr-defined]
                        )

        # Register callback on HTTP tracker client
        # Type ignore: immediate_peer_connection is async but tracker handles both sync and async callbacks
        self.tracker.on_peers_received = immediate_peer_connection  # type: ignore[assignment]

        # UDP: immediate connect only via announce_to_tracker_full(..., on_immediate_peers=...)
        # per torrent/swarm (shared UDP client; no global handler on the UDP client).
        self.logger.info(
            "✅ IMMEDIATE CONNECTION: Registered callback on HTTP tracker client for %s (UDP via per-announce)",
            self.info.name,
        )

    async def _announce_loop(self) -> None:
        """Background task for periodic tracker announces with adaptive intervals.

        NOTE: This method is now delegated to AnnounceLoop class.
        Kept for backward compatibility.
        """
        # Delegate to AnnounceLoop class
        announce_loop = AnnounceLoop(self)
        await announce_loop.run()

    @staticmethod
    def _normalize_swarm_auth_mode(value: Any) -> str:
        """Normalize authenticated swarm mode values to lowercase strings."""
        if isinstance(value, str):
            return value.strip().lower()
        if hasattr(value, "value"):
            return str(value.value).strip().lower()
        if value is None:
            return "off"
        return str(value).strip().lower()

    def _authenticated_swarm_config(self) -> Any:
        """Return authenticated swarms config block if available."""
        security = getattr(self.config, "security", None)
        if isinstance(security, dict):
            return security.get("authenticated_swarms")
        return getattr(security, "authenticated_swarms", None)

    def _authenticated_discovery_mode(self) -> str:
        """Resolve discovery mode for this session."""
        auth_cfg = self._authenticated_swarm_config()
        if auth_cfg is None:
            return "trackers_only"
        if isinstance(auth_cfg, dict):
            raw_mode = auth_cfg.get("discovery_mode", "trackers_only")
        else:
            raw_mode = getattr(auth_cfg, "discovery_mode", "trackers_only")
        return self._normalize_swarm_auth_mode(
            raw_mode,
        )

    def _authenticated_swarm_policy_mode(self) -> str:
        """Resolve authenticated swarm policy mode for this session."""
        auth_cfg = self._authenticated_swarm_config()
        if auth_cfg is None:
            return "off"
        if isinstance(auth_cfg, dict):
            raw_mode = auth_cfg.get("mode", "off")
        else:
            raw_mode = getattr(auth_cfg, "mode", "off")
        return self._normalize_swarm_auth_mode(raw_mode)

    def _authenticated_swarm_material_config(
        self,
    ) -> tuple[str | None, str | None, float, float]:
        """Resolve trust-material paths and refresh intervals."""
        auth_cfg = self._authenticated_swarm_config()
        if auth_cfg is None:
            return None, None, 60.0, 300.0

        if isinstance(auth_cfg, dict):
            trust_store_path = auth_cfg.get("trust_store_path")
            revocation_profile_path = auth_cfg.get("revocation_profile_path")
            trust_store_refresh_interval_s = auth_cfg.get(
                "trust_store_refresh_interval_s",
                60.0,
            )
            revocation_refresh_interval_s = auth_cfg.get(
                "revocation_refresh_interval_s",
                300.0,
            )
        else:
            trust_store_path = getattr(auth_cfg, "trust_store_path", None)
            revocation_profile_path = getattr(auth_cfg, "revocation_profile_path", None)
            trust_store_refresh_interval_s = getattr(
                auth_cfg,
                "trust_store_refresh_interval_s",
                60.0,
            )
            revocation_refresh_interval_s = getattr(
                auth_cfg,
                "revocation_refresh_interval_s",
                300.0,
            )

        normalized_trust_store_path = (
            str(trust_store_path).strip() if isinstance(trust_store_path, str) else None
        )
        if not normalized_trust_store_path:
            normalized_trust_store_path = None

        normalized_revocation_path = (
            str(revocation_profile_path).strip()
            if isinstance(revocation_profile_path, str)
            else None
        )
        if not normalized_revocation_path:
            normalized_revocation_path = None

        trust_interval = max(1.0, float(trust_store_refresh_interval_s))
        revocation_interval = max(1.0, float(revocation_refresh_interval_s))
        return (
            normalized_trust_store_path,
            normalized_revocation_path,
            trust_interval,
            revocation_interval,
        )

    def _load_swarm_auth_materials(self, *, force: bool = False) -> None:
        """Load and refresh trust-store and revocation cache."""
        (
            trust_store_path,
            revocation_profile_path,
            trust_store_refresh_interval_s,
            revocation_refresh_interval_s,
        ) = self._authenticated_swarm_material_config()
        now = time.time()

        if trust_store_path is None:
            self._swarm_auth_trust_store = None
            self._swarm_auth_trust_store_parse_error = False
            self._swarm_auth_last_trust_store_reload = now
        else:
            should_reload_trust = force or (
                now - self._swarm_auth_last_trust_store_reload
                >= trust_store_refresh_interval_s
            )
            if should_reload_trust:
                try:
                    from ccbt.security.swarm_trust_store import load_swarm_trust_store

                    self._swarm_auth_trust_store = load_swarm_trust_store(
                        trust_store_path
                    )
                    self._swarm_auth_trust_store_parse_error = False
                    self._swarm_auth_last_trust_store_reload = now
                except Exception:
                    self._swarm_auth_trust_store_parse_error = True
                    self.logger.warning(
                        "Failed to load swarm trust store",
                        exc_info=True,
                    )

        if revocation_profile_path is None:
            self._swarm_auth_revocation_cache = None
            self._swarm_auth_revocation_parse_error = False
            self._swarm_auth_last_revocation_reload = now
        else:
            should_reload_revocation = force or (
                now - self._swarm_auth_last_revocation_reload
                >= revocation_refresh_interval_s
            )
            if should_reload_revocation:
                try:
                    from ccbt.security.swarm_revocation import (
                        load_swarm_revocation_cache,
                    )

                    cache, had_parse_error = load_swarm_revocation_cache(
                        revocation_profile_path,
                        stale_tolerant=True,
                    )
                    if cache is not None:
                        self._swarm_auth_revocation_cache = cache
                        self._swarm_auth_last_revocation_reload = now
                    self._swarm_auth_revocation_parse_error = bool(had_parse_error)
                except Exception:
                    self._swarm_auth_revocation_parse_error = True
                    self.logger.warning(
                        "Failed to load swarm revocation profile",
                        exc_info=True,
                    )

    async def _swarm_auth_material_refresh_loop(self) -> None:
        """Background task to refresh authenticated swarm materials."""
        while not self._stop_event.is_set():
            try:
                self._load_swarm_auth_materials()
            except Exception:
                self.logger.debug("Swarm auth material refresh failed", exc_info=True)

            _, _, trust_store_interval_s, revocation_interval_s = (
                self._authenticated_swarm_material_config()
            )
            sleep_s = min(
                trust_store_interval_s,
                revocation_interval_s,
            )
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=sleep_s,
                )
            except asyncio.TimeoutError:
                continue

    def _has_swarm_auth_material_sources(self) -> bool:
        trust_store_path, revocation_profile_path, _, _ = (
            self._authenticated_swarm_material_config()
        )
        return bool(trust_store_path or revocation_profile_path)

    def _discovery_strict_mode_active(self) -> bool:
        auth_cfg = self._authenticated_swarm_config()
        return self._authenticated_swarm_policy_mode() == "strict" and bool(
            (
                auth_cfg.get("discovery_strict_for_strict_mode", False)
                if isinstance(auth_cfg, dict)
                else getattr(auth_cfg, "discovery_strict_for_strict_mode", False)
            )
            if auth_cfg is not None
            else False
        )

    def _is_discovery_component_disabled(self, component: str) -> bool:
        """Return whether a discovery component should be disabled for this session."""
        if not self._discovery_strict_mode_active():
            return False
        discovery_mode = self._authenticated_discovery_mode()
        component_name = component.strip().lower()
        if component_name == "dht" and discovery_mode == "trackers_only":
            return True
        if component_name == "tracker" and discovery_mode == "dht_only":
            return True
        return bool(component_name == "pex" and discovery_mode == "pex_off")

    def _emit_discovery_suppressed_metric(self, component: str) -> None:
        """Record that authenticated-swarm discovery suppression was applied."""
        try:
            from ccbt.monitoring import get_metrics_collector
            from ccbt.monitoring.metrics_collector import MetricLabel
            from ccbt.security import SWARM_AUTH_DISCOVERY_SUPPRESSED_TOTAL

            get_metrics_collector().increment_counter(
                SWARM_AUTH_DISCOVERY_SUPPRESSED_TOTAL,
                labels=[
                    MetricLabel(
                        name="mode", value=self._authenticated_discovery_mode()
                    ),
                    MetricLabel(
                        name="component",
                        value=component.strip().lower() or "unknown",
                    ),
                ],
            )
        except Exception:  # pragma: no cover - optional telemetry path
            return

    def _should_filter_tracker_url_for_strict_mode(self, tracker_url: str) -> bool:
        """Return whether tracker URL should be filtered in strict mode."""
        return bool(
            self._discovery_strict_mode_active()
            and self._authenticated_discovery_mode() == "trackers_only"
            and tracker_url.startswith("http://")
        )

    def _collect_trackers(self, td: dict[str, Any]) -> list[str]:
        """Collect and deduplicate tracker URLs from torrent_data.

        Args:
            td: Torrent data dictionary

        Returns:
            List of unique tracker URLs

        """
        urls: list[str] = []

        # BEP 12 tiers or flat list from magnet parsing
        announce_list = td.get("announce_list")
        if isinstance(announce_list, list):
            for item in announce_list:
                if isinstance(item, list):
                    urls.extend([u for u in item if isinstance(u, str)])
                elif isinstance(item, str):
                    urls.append(item)

        # Additional trackers key (magnet parsing)
        trackers = td.get("trackers")
        if isinstance(trackers, list):
            urls.extend([u for u in trackers if isinstance(u, str)])

        # Fallback to single announce
        announce = td.get("announce")
        if isinstance(announce, str) and announce.strip():
            urls.append(announce.strip())

        if self._is_discovery_component_disabled("tracker"):
            self.logger.debug(
                "Tracker discovery disabled for strict authenticated swarm mode (%s)",
                self._authenticated_discovery_mode(),
            )
            self._emit_discovery_suppressed_metric("tracker")
            return []

        urls = dedupe_tracker_urls_by_host_port(urls)

        # Deduplicate, basic validation
        seen: set[str] = set()
        unique: list[str] = []
        for u in urls:
            if not isinstance(u, str):
                continue
            v = u.strip()
            if self._should_filter_tracker_url_for_strict_mode(v):
                self.logger.debug(
                    "Skipping HTTP tracker in strict tracker-only discovery mode: %s",
                    v,
                )
                continue
            # Note: Validate tracker URLs - must start with http://, https://, or udp://
            # This ensures only valid tracker URLs are used for announcements
            if not v or not v.startswith(("http://", "https://", "udp://")):
                continue
            if v not in seen:
                seen.add(v)
                unique.append(v)

        _disc_cap = getattr(self.config, "discovery", None)
        max_urls = 0
        if _disc_cap is not None:
            max_urls = int(getattr(_disc_cap, "max_tracker_urls_per_torrent", 0) or 0)
        if max_urls > 0 and len(unique) > max_urls:
            self.logger.warning(
                "Tracker URL list truncated from %d to %d for %s (discovery.max_tracker_urls_per_torrent)",
                len(unique),
                max_urls,
                getattr(self.info, "name", "torrent"),
            )
            unique = unique[:max_urls]

        return unique

    async def add_tracker(self, tracker_url: str) -> bool:
        """Add a tracker URL to this torrent session.

        Args:
            tracker_url: Tracker URL to add (must start with http://, https://, or udp://)

        Returns:
            True if added, False if invalid or already exists

        """
        try:
            # Validate URL
            if not tracker_url or not tracker_url.startswith(
                ("http://", "https://", "udp://")
            ):
                self.logger.warning("Invalid tracker URL: %s", tracker_url)
                return False

            tracker_url = tracker_url.strip()

            # Get current trackers
            current_trackers = self._collect_trackers(self._normalized_td)

            # Check if already exists
            if tracker_url in current_trackers:
                self.logger.debug("Tracker already exists: %s", tracker_url)
                return True

            # Add to torrent data
            if "announce_list" not in self._normalized_td:
                self._normalized_td["announce_list"] = []

            # Add as a new tier
            if isinstance(self._normalized_td["announce_list"], list):
                self._normalized_td["announce_list"].append([tracker_url])

            # Create tracker session if tracker client is started
            if (
                self.tracker
                and hasattr(self.tracker, "sessions")
                and tracker_url not in self.tracker.sessions
            ):
                from ccbt.discovery.tracker import TrackerSession

                self.tracker.sessions[tracker_url] = TrackerSession(url=tracker_url)

            self.logger.info(
                "Added tracker %s to torrent %s", tracker_url, self.info.name
            )
            return True
        except Exception:
            self.logger.exception("Failed to add tracker %s", tracker_url)
            return False

    async def remove_tracker(self, tracker_url: str) -> bool:
        """Remove a tracker URL from this torrent session.

        Args:
            tracker_url: Tracker URL to remove

        Returns:
            True if removed, False if not found

        """
        try:
            tracker_url = tracker_url.strip()

            # Get current trackers
            current_trackers = self._collect_trackers(self._normalized_td)

            # Check if exists
            if tracker_url not in current_trackers:
                self.logger.debug("Tracker not found: %s", tracker_url)
                return False

            # Remove from announce_list
            if "announce_list" in self._normalized_td and isinstance(
                self._normalized_td["announce_list"], list
            ):
                # Remove from all tiers
                new_announce_list = []
                for tier in self._normalized_td["announce_list"]:
                    if isinstance(tier, list):
                        filtered_tier = [u for u in tier if u != tracker_url]
                        if filtered_tier:  # Only keep non-empty tiers
                            new_announce_list.append(filtered_tier)
                    elif tier != tracker_url:
                        new_announce_list.append(tier)
                self._normalized_td["announce_list"] = new_announce_list

            # Remove from single announce if it matches
            if self._normalized_td.get("announce") == tracker_url:
                del self._normalized_td["announce"]

            # Remove from trackers list if it exists
            if "trackers" in self._normalized_td and isinstance(
                self._normalized_td["trackers"], list
            ):
                self._normalized_td["trackers"] = [
                    u for u in self._normalized_td["trackers"] if u != tracker_url
                ]

            # Remove tracker session if exists
            if self.tracker and hasattr(self.tracker, "sessions"):
                self.tracker.sessions.pop(tracker_url, None)

            self.logger.info(
                "Removed tracker %s from torrent %s", tracker_url, self.info.name
            )
            return True
        except Exception:
            self.logger.exception("Failed to remove tracker %s", tracker_url)
            return False

    async def _status_loop(self) -> None:
        """Background task for status monitoring.

        NOTE: This method is now delegated to StatusLoop class.
        Kept for backward compatibility.
        """
        # Delegate to StatusLoop class
        status_loop = StatusLoop(self)
        await status_loop.run()

    async def _on_download_complete(self) -> None:
        """Handle download completion."""
        self.info.status = "seeding"
        self.logger.info("Download complete, now seeding: %s", self.info.name)

        # Note: Create file_assembler if it doesn't exist
        # This handles the case where download completes before any pieces were written
        if (
            not hasattr(self.download_manager, "file_assembler")
            or self.download_manager.file_assembler is None
        ):
            self.logger.warning(
                "Download manager has no file_assembler for: %s. Creating it now to finalize files.",
                self.info.name,
            )
            # Create file assembler now
            from pathlib import Path

            from ccbt.storage.file_assembler import AsyncFileAssembler

            output_dir_path = Path(self.output_dir)
            if not output_dir_path.exists():
                output_dir_path.mkdir(parents=True, exist_ok=True)
                self.logger.info("Created output directory: %s", output_dir_path)

            # Type ignore: file_assembler is a dynamic attribute on download_manager
            self.download_manager.file_assembler = AsyncFileAssembler(  # type: ignore[attr-defined]
                self.torrent_data,
                str(self.output_dir),
            )
            # Initialize file assembler
            await self.download_manager.file_assembler.__aenter__()  # type: ignore[attr-defined]
            self.logger.info(
                "Created file assembler for completed download: %s (num_pieces=%d)",
                self.info.name,
                self.download_manager.file_assembler.num_pieces,  # type: ignore[attr-defined]
            )

            # Note: Ensure file_segments are built
            if not self.download_manager.file_assembler.file_segments:  # type: ignore[attr-defined]
                self.logger.info(
                    "File segments empty, rebuilding from metadata for: %s",
                    self.info.name,
                )
                # Try to update from metadata
                # Type guard: file_assembler exists at this point (created above)
                file_assembler = self.download_manager.file_assembler  # type: ignore[attr-defined]
                if hasattr(
                    file_assembler,
                    "update_from_metadata",
                ):
                    file_assembler.update_from_metadata(self.torrent_data)
                # If still empty, rebuild segments
                if not self.download_manager.file_assembler.file_segments:  # type: ignore[attr-defined]
                    self.logger.warning(
                        "File segments still empty after rebuild. Files may not be written correctly for: %s",
                        self.info.name,
                    )

            # Note: Write all verified pieces to disk now
            # Since download is complete, all pieces should be verified
            if self.piece_manager:
                written_count = 0
                for piece_index in range(self.piece_manager.num_pieces):
                    piece = self.piece_manager.pieces[piece_index]
                    if (
                        piece.state.value == "verified"
                        and piece.is_complete()
                        and piece_index
                        not in self.download_manager.file_assembler.written_pieces  # type: ignore[attr-defined]
                    ):
                        try:
                            piece_data = piece.get_data()
                            if piece_data:
                                self.logger.info(
                                    "Writing verified piece %d to disk during completion (piece %d/%d)",
                                    piece_index,
                                    written_count + 1,
                                    self.piece_manager.num_pieces,
                                )
                                await self.download_manager.file_assembler.write_piece_to_file(  # type: ignore[attr-defined]
                                    piece_index,
                                    piece_data,
                                )
                                written_count += 1
                        except Exception as e:
                            self.logger.warning(
                                "Failed to write piece %d during completion: %s",
                                piece_index,
                                e,
                            )

                self.logger.info(
                    "Wrote %d verified pieces to disk during completion for: %s",
                    written_count,
                    self.info.name,
                )

        # Note: Finalize files after all pieces are written to disk
        # This ensures files are properly assembled and made accessible
        if (
            hasattr(self.download_manager, "file_assembler")
            and self.download_manager.file_assembler is not None
        ):
            file_assembler = self.download_manager.file_assembler  # type: ignore[attr-defined]
            try:
                # Note: Wait for all verified pieces to be written to disk
                # This handles the race condition where completion is detected before all writes complete
                total_pieces = file_assembler.num_pieces  # type: ignore[union-attr]

                # Early exit if no pieces to finalize (test scenarios)
                if total_pieces == 0:
                    self.logger.info("No pieces to finalize for: %s", self.info.name)
                    # Skip file finalization, proceed to callback
                else:
                    max_wait_time = 30.0  # Maximum 30 seconds to wait for writes
                    wait_interval = 0.1  # Check every 100ms
                    elapsed_time = 0.0

                    # Get initial counts
                    written_count = len(file_assembler.written_pieces)  # type: ignore[union-attr]
                    verified_count = (
                        len(self.piece_manager.verified_pieces)
                        if self.piece_manager
                        else 0
                    )

                    # Early exit for test scenarios: no pieces written/verified and none expected
                    if written_count == 0 and verified_count == 0 and total_pieces > 0:
                        # Test scenario: pieces exist but none are written/verified
                        # Skip polling loop to prevent infinite wait
                        self.logger.info(
                            "No pieces written/verified for: %s (total_pieces=%d), skipping finalization",
                            self.info.name,
                            total_pieces,
                        )
                        # Skip file finalization, proceed to callback
                    else:
                        while elapsed_time < max_wait_time:
                            written_count = len(file_assembler.written_pieces)  # type: ignore[union-attr]
                            verified_count = (
                                len(self.piece_manager.verified_pieces)
                                if self.piece_manager
                                else 0
                            )

                            self.logger.debug(
                                "Waiting for pieces to be written: %d/%d written, %d/%d verified (elapsed: %.1fs)",
                                written_count,
                                total_pieces,
                                verified_count,
                                total_pieces,
                                elapsed_time,
                            )

                            if written_count == total_pieces:
                                self.logger.info(
                                    "All %d pieces written to disk, finalizing files for: %s",
                                    total_pieces,
                                    self.info.name,
                                )
                                # Note: Wait a moment for any pending async writes to complete
                                await asyncio.sleep(
                                    0.5
                                )  # Give disk I/O time to complete
                                await file_assembler.finalize_files()  # type: ignore[union-attr]
                                self.logger.info(
                                    "Files finalized successfully for completed download: %s (files should now be visible)",
                                    self.info.name,
                                )
                                break

                            # If we have fewer written pieces than verified, pieces are still being written
                            if written_count < verified_count:
                                await asyncio.sleep(wait_interval)
                                elapsed_time += wait_interval
                                continue

                            # If written == verified but both < total, something is wrong
                            if (
                                written_count == verified_count
                                and written_count < total_pieces
                            ):
                                self.logger.warning(
                                    "Piece count mismatch: %d written, %d verified, %d total. "
                                    "Some pieces may not have been verified yet.",
                                    written_count,
                                    verified_count,
                                    total_pieces,
                                )
                                await asyncio.sleep(wait_interval)
                                elapsed_time += wait_interval
                                continue

                            # Fallback: if we've waited long enough, try finalizing anyway
                            if elapsed_time >= max_wait_time:
                                self.logger.warning(
                                    "Timeout waiting for all pieces to be written (%d/%d written, %d/%d verified). "
                                    "Attempting finalization anyway for: %s",
                                    written_count,
                                    total_pieces,
                                    verified_count,
                                    total_pieces,
                                    self.info.name,
                                )
                                # Try to write any missing pieces that are verified but not written
                                if self.piece_manager and file_assembler is not None:
                                    # Type cast to help type checker understand file_assembler is not None
                                    # file_assembler is guaranteed to be not None due to the check above
                                    from ccbt.storage.file_assembler import (
                                        AsyncFileAssembler,
                                    )

                                    file_assembler_typed = cast(
                                        "AsyncFileAssembler", file_assembler
                                    )
                                    for piece_index in range(total_pieces):
                                        if (
                                            piece_index
                                            not in file_assembler_typed.written_pieces
                                        ):
                                            piece = self.piece_manager.pieces[
                                                piece_index
                                            ]
                                            if (
                                                piece.state.value == "verified"
                                                and piece.is_complete()
                                            ):
                                                try:
                                                    piece_data = piece.get_data()
                                                    if piece_data:
                                                        self.logger.info(
                                                            "Writing missing piece %d to disk during finalization",
                                                            piece_index,
                                                        )
                                                        await file_assembler.write_piece_to_file(  # type: ignore[union-attr]
                                                            piece_index,
                                                            piece_data,
                                                        )
                                                except Exception as e:
                                                    self.logger.warning(
                                                        "Failed to write missing piece %d during finalization: %s",
                                                        piece_index,
                                                        e,
                                                    )

                                # Note: Wait a moment for async writes to complete before finalizing
                                await asyncio.sleep(0.5)
                                # Finalize with whatever we have
                                await file_assembler.finalize_files()  # type: ignore[union-attr]
                                self.logger.info(
                                    "Files finalized (may be incomplete: %d/%d pieces written) - files should now be visible",
                                    len(file_assembler.written_pieces),  # type: ignore[union-attr]
                                    total_pieces,
                                )
                                break
                        else:
                            # Loop completed without breaking (shouldn't happen, but defensive)
                            self.logger.error(
                                "Failed to finalize files: timeout waiting for pieces to be written for: %s",
                                self.info.name,
                            )
            except Exception:
                self.logger.exception(
                    "Failed to finalize files after completion for %s",
                    self.info.name,
                )

        # Clean up checkpoint if configured to do so
        if (
            self.config.disk.checkpoint_enabled
            and self.config.disk.auto_delete_checkpoint_on_complete
        ):
            try:
                await self.delete_checkpoint()
                self.logger.info(
                    "Deleted checkpoint for completed download: %s",
                    self.info.name,
                )
            except Exception as e:
                self.logger.warning(
                    "Failed to delete checkpoint after completion: %s",
                    e,
                )

        # Note: Notify session manager of completion
        # This ensures WebSocket events are emitted and callbacks are triggered
        if self.session_manager and self.session_manager.on_torrent_complete:
            try:
                await self.session_manager.on_torrent_complete(
                    self.info.info_hash,
                    self.info.name,
                )
            except Exception as e:
                self.logger.warning(
                    "Failed to notify session manager of completion: %s",
                    e,
                    exc_info=True,
                )

        # Emit TORRENT_COMPLETED event
        try:
            import time

            from ccbt.utils.events import Event, emit_event

            download_time = time.time() - (  # type: ignore[operator]
                self.start_time if hasattr(self, "start_time") else time.time()
            )
            total_size = self.info.total_size if hasattr(self.info, "total_size") else 0
            downloaded = self.info.downloaded if hasattr(self.info, "downloaded") else 0
            average_speed = downloaded / download_time if download_time > 0 else 0.0

            await emit_event(
                Event(
                    event_type="torrent_completed",
                    data={
                        "info_hash": self.info.info_hash.hex(),
                        "name": self.info.name,
                        "total_size": total_size,
                        "download_time": download_time,
                        "average_speed": average_speed,
                    },
                )
            )
        except Exception as e:
            self.logger.debug("Failed to emit TORRENT_COMPLETED event: %s", e)

        # Emit SEEDING_STARTED event if torrent should seed (not removed)
        if hasattr(self, "state") and self.state != "removed":
            try:
                from ccbt.utils.events import Event, emit_event

                await emit_event(
                    Event(
                        event_type="seeding_started",
                        data={
                            "info_hash": self.info.info_hash.hex(),
                            "name": self.info.name,
                            "upload_rate": 0.0,  # Will be updated by periodic stats
                            "connected_leechers": 0,
                            "total_uploaded": 0,
                            "ratio": 0.0,
                        },
                    )
                )
            except Exception as e:
                self.logger.debug("Failed to emit SEEDING_STARTED event: %s", e)

        if self.on_complete:
            await self.on_complete()

    async def _on_piece_verified(self, piece_index: int) -> None:
        """Handle piece verification (bounded concurrency, see semaphore)."""
        async with self._piece_verified_semaphore:
            await self._on_piece_verified_inner(piece_index)

    async def _on_piece_verified_inner(self, piece_index: int) -> None:
        """Handle piece verification."""
        with contextlib.suppress(Exception):
            self._touch_piece_progress_metrics()
        self.logger.debug(
            "_on_piece_verified called for piece %d (torrent: %s)",
            piece_index,
            self.info.name,
        )

        # Note: Broadcast HAVE message to all connected peers
        # This is important for peer relationships - some clients disconnect if we don't send HAVE messages
        # Per BEP 3, we should send HAVE messages when we complete a piece
        if self.download_manager and self.download_manager.peer_manager:
            try:
                await self.download_manager.peer_manager.broadcast_have(piece_index)
            except Exception as e:
                self.logger.debug(
                    "Failed to broadcast HAVE message for piece %d: %s",
                    piece_index,
                    e,
                )

        # Note: Write verified piece to disk using file assembler
        if self.piece_manager and 0 <= piece_index < len(self.piece_manager.pieces):
            from ccbt.piece.async_piece_manager import PieceState as PieceStateEnum

            piece = self.piece_manager.pieces[piece_index]
            # Check if piece is verified (state is VERIFIED enum value)
            if piece.state == PieceStateEnum.VERIFIED and piece.is_complete():
                try:
                    # Get piece data
                    piece_data = piece.get_data()
                    if piece_data:
                        # Note: Check if files are available before creating file assembler
                        # For magnet links, metadata (including files) may not be available yet
                        files_available = False
                        if isinstance(self.torrent_data, dict):
                            # Check if files are directly in torrent_data
                            files = self.torrent_data.get("files", [])
                            if not files:
                                # Check if files are in file_info
                                file_info = self.torrent_data.get("file_info", {})
                                if isinstance(file_info, dict):
                                    if "files" in file_info:
                                        files = file_info["files"]
                                    elif (
                                        "type" in file_info
                                        and file_info["type"] == "single"
                                    ):
                                        # Single-file torrent
                                        files = [file_info]
                            files_available = bool(files)
                        elif hasattr(self.torrent_data, "files"):
                            files_available = bool(self.torrent_data.files)

                        if not files_available:
                            self.logger.debug(
                                "Skipping write for piece %d: files not available yet (metadata may not be fetched)",
                                piece_index,
                            )
                            # Continue to checkpoint saving even if file write is skipped

                        # Create file assembler if it doesn't exist
                        if (
                            not hasattr(self.download_manager, "file_assembler")
                            or self.download_manager.file_assembler is None
                        ):
                            # Note: Ensure output directory exists before creating file assembler
                            output_dir_path = Path(self.output_dir)
                            if not output_dir_path.exists():
                                output_dir_path.mkdir(parents=True, exist_ok=True)
                                self.logger.info(
                                    "Created output directory: %s", output_dir_path
                                )

                            from ccbt.storage.file_assembler import AsyncFileAssembler

                            # Type ignore: file_assembler is a dynamic attribute on download_manager
                            self.download_manager.file_assembler = AsyncFileAssembler(  # type: ignore[attr-defined]
                                self.torrent_data,
                                str(self.output_dir),
                            )
                            # Initialize file assembler
                            await self.download_manager.file_assembler.__aenter__()  # type: ignore[attr-defined]
                            self.logger.info(
                                "Created file assembler for torrent: %s (num_pieces=%d)",
                                self.info.name,
                                self.download_manager.file_assembler.num_pieces,  # type: ignore[attr-defined]
                            )

                        # Note: Check if file segments are built (may be empty if metadata wasn't available when created)
                        if not self.download_manager.file_assembler.file_segments:  # type: ignore[attr-defined]
                            # Rebuild file segments in case metadata became available after file assembler was created
                            self.logger.info(
                                "Rebuilding file segments for piece %d (file_segments was empty)",
                                piece_index,
                            )
                            self.download_manager.file_assembler.update_from_metadata(  # type: ignore[attr-defined]
                                self.torrent_data
                            )

                        # Note: Ensure file segments exist before writing
                        if not self.download_manager.file_assembler.file_segments:  # type: ignore[attr-defined]
                            self.logger.error(
                                "Cannot write piece %d: file segments are still empty after rebuild. "
                                "Metadata may be incomplete.",
                                piece_index,
                            )
                            # Continue to checkpoint saving even if file write fails

                        # Write piece to disk
                        await self.download_manager.file_assembler.write_piece_to_file(  # type: ignore[attr-defined]
                            piece_index,
                            piece_data,
                        )
                        self.logger.info(
                            "Wrote verified piece %d to disk (%d bytes, written_pieces: %d/%d)",
                            piece_index,
                            len(piece_data),
                            len(self.download_manager.file_assembler.written_pieces),  # type: ignore[attr-defined]
                            self.download_manager.file_assembler.num_pieces,  # type: ignore[attr-defined]
                        )
                    else:
                        self.logger.warning(
                            "Piece %d is verified but has no data to write",
                            piece_index,
                        )
                except Exception:
                    self.logger.exception(
                        "Failed to write verified piece %d to disk",
                        piece_index,
                    )

        # Update PEX manager if available
        if self.pex_manager:
            # PEX manager will handle peer discovery
            pass

        # Save checkpoint after piece verification if enabled, coalesced:
        # at most one piece-triggered checkpoint per checkpoint_interval
        # window (the periodic checkpoint loop covers the rest). Writing a
        # full checkpoint per verified piece was pure disk churn at speed.
        if self.config.disk.checkpoint_enabled and self.config.disk.checkpoint_on_piece:
            now_mono = time.monotonic()
            interval = max(5.0, float(self.config.disk.checkpoint_interval or 30.0))
            if now_mono - self._last_piece_checkpoint_monotonic >= interval:
                self._last_piece_checkpoint_monotonic = now_mono
                try:
                    await self._save_checkpoint()
                except Exception as e:
                    self.logger.warning(
                        "Failed to save checkpoint after piece verification: %s",
                        e,
                    )

    async def get_status(self) -> dict[str, Any]:
        """Get current torrent status."""
        status = await self.status_aggregator.get_torrent_status()
        # Add is_private flag (BEP 27)
        status["is_private"] = self.is_private
        return status

    async def _resume_from_checkpoint(self, checkpoint: TorrentCheckpoint) -> None:
        """Resume download from checkpoint."""
        if self.checkpoint_controller:
            await self.checkpoint_controller.resume_from_checkpoint(checkpoint, self)
        else:
            self.logger.error("Checkpoint controller not initialized")
            msg = "Checkpoint controller not initialized"
            raise RuntimeError(msg)

    async def _save_checkpoint(self) -> None:
        """Save current download state to checkpoint."""
        if self.checkpoint_controller:
            await self.checkpoint_controller.save_checkpoint_state(self)
        else:
            self.logger.error("Checkpoint controller not initialized")
            msg = "Checkpoint controller not initialized"
            raise RuntimeError(msg)

    async def _checkpoint_loop(self) -> None:
        """Background task for periodic checkpoint saving."""
        if self.checkpoint_controller:
            await self.checkpoint_controller.run_periodic_loop()
        else:
            self.logger.error("Checkpoint controller not initialized")
            msg = "Checkpoint controller not initialized"
            raise RuntimeError(msg)

    async def _seeding_stats_loop(self) -> None:
        """Background task for periodic seeding stats updates."""
        stats_interval = 5.0  # Emit stats every 5 seconds

        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(stats_interval)

                # Only emit if torrent is still completed (seeding) and not paused
                if hasattr(self, "info") and self.info.status == "seeding":
                    try:
                        from ccbt.utils.events import Event, emit_event

                        # Get current stats
                        upload_rate = (
                            self.info.upload_rate
                            if hasattr(self.info, "upload_rate")
                            else 0.0
                        )
                        uploaded = (
                            self.info.uploaded if hasattr(self.info, "uploaded") else 0
                        )
                        downloaded = (
                            self.info.downloaded
                            if hasattr(self.info, "downloaded")
                            else 1
                        )  # Avoid division by zero
                        ratio = uploaded / downloaded if downloaded > 0 else 0.0  # type: ignore[operator]

                        # Count connected leechers (peers that are downloading from us)
                        connected_leechers = 0
                        if (
                            hasattr(self, "peer_manager")
                            and self.peer_manager
                            and hasattr(self.peer_manager, "connections")
                        ):
                            for conn in self.peer_manager.connections.values():  # type: ignore[union-attr]
                                if (
                                    hasattr(conn, "peer_choking")
                                    and not conn.peer_choking
                                ):
                                    # Peer is not choking us, they might be downloading
                                    connected_leechers += 1

                        await emit_event(
                            Event(
                                event_type="seeding_stats_updated",
                                data={
                                    "info_hash": self.info.info_hash.hex(),
                                    "name": self.info.name,
                                    "upload_rate": upload_rate,
                                    "connected_leechers": connected_leechers,
                                    "total_uploaded": uploaded,
                                    "ratio": ratio,
                                },
                            )
                        )
                    except Exception as e:
                        self.logger.debug(
                            "Failed to emit SEEDING_STATS_UPDATED event: %s", e
                        )
                else:
                    # Torrent is no longer seeding, stop the task
                    break

            except asyncio.CancelledError:
                break
            except Exception:
                self.logger.exception("Error in seeding stats loop")

    async def delete_checkpoint(self) -> bool:
        """Delete checkpoint files for this torrent."""
        try:
            return await self.checkpoint_manager.delete_checkpoint(self.info.info_hash)
        except Exception:
            self.logger.exception("Failed to delete checkpoint")
            return False

    @property
    def downloaded_bytes(self) -> int:
        """Get downloaded bytes from cached status."""
        return self._status_metric("downloaded", 0)

    @property
    def uploaded_bytes(self) -> int:
        """Get uploaded bytes from cached status."""
        return self._status_metric("uploaded", 0)

    @property
    def left_bytes(self) -> int:
        """Get remaining bytes from cached status."""
        return self._status_metric("left", 0)

    @property
    def peers(self) -> dict[str, Any]:
        """Get connected peers from cached status."""
        status = self._status_metric_dict()
        peers_count = status.get("connected_peers", 0)
        return {"count": peers_count}

    @property
    def download_rate(self) -> float:
        """Get download rate from cached status."""
        return self._status_metric("download_rate", 0.0)

    @property
    def upload_rate(self) -> float:
        """Get upload rate from cached status."""
        return self._status_metric("upload_rate", 0.0)

    def _status_metric_dict(self) -> dict[str, Any]:
        """Build status map from cache with manager sync override."""
        status = dict(self._cached_status)
        download_manager = getattr(self, "download_manager", None)
        get_status = (
            getattr(download_manager, "get_status", None) if download_manager else None
        )
        if get_status is None or asyncio.iscoroutinefunction(get_status):
            return status
        try:
            manager_status = get_status()
        except Exception:
            return status
        if isinstance(manager_status, dict):
            status.update(manager_status)
        return status

    def _status_metric(self, key: str, default: Any) -> Any:
        """Read a status metric from cache or manager status."""
        return self._status_metric_dict().get(key, default)

    def is_ready(self) -> bool:
        """Check if session is ready (has all necessary components initialized).

        Returns:
            True if session has all required components, False otherwise

        """
        return (
            hasattr(self, "info")
            and self.info is not None
            and hasattr(self, "download_manager")
            and self.download_manager is not None
            and hasattr(self, "piece_manager")
            and self.piece_manager is not None
            and isinstance(self.torrent_data, dict)
        )

    @property
    def info_hash_hex(self) -> str:
        """Get info hash as hex string."""
        return self.info.info_hash.hex()

    def is_stopped(self) -> bool:
        """Check if session is stopped.

        Returns:
            True if session stop event is set, False otherwise.

        """
        return self._stop_event.is_set()

    @property
    def tracker_connection_status(self) -> str:
        """Get current tracker connection status.

        Returns:
            Current tracker connection status string.

        """
        return getattr(self, "_tracker_connection_status", "unknown")

    @tracker_connection_status.setter
    def tracker_connection_status(self, value: str) -> None:
        """Set tracker connection status.

        Args:
            value: Status string to set.

        """
        self._tracker_connection_status = value

    @property
    def last_tracker_error(self) -> Optional[str]:
        """Get last tracker error.

        Returns:
            Last tracker error message, or None if no error.

        """
        return getattr(self, "_last_tracker_error", None)

    @last_tracker_error.setter
    def last_tracker_error(self, value: Optional[str]) -> None:
        """Set last tracker error.

        Args:
            value: Error message to set, or None to clear.

        """
        self._last_tracker_error = value

    @property
    def tracker_consecutive_failures(self) -> int:
        """Get consecutive tracker failures count.

        Returns:
            Number of consecutive tracker failures.

        """
        return getattr(self, "_tracker_consecutive_failures", 0)

    @tracker_consecutive_failures.setter
    def tracker_consecutive_failures(self, value: int) -> None:
        """Set consecutive tracker failures count.

        Args:
            value: Number of consecutive failures.

        """
        self._tracker_consecutive_failures = value

    def get_queued_peers(self) -> list[Any]:
        """Get queued peers.

        Returns:
            List of queued peers. Returns empty list if not initialized.

        """
        store = getattr(self, "_startup_candidate_store", None)
        if store is not None:
            return store.snapshot()
        return list(getattr(self, "_queued_peers", []))

    def add_queued_peer(self, peer: Any) -> None:
        """Add peer to queue.

        Args:
            peer: Peer to add to queue.

        """
        store = getattr(self, "_startup_candidate_store", None)
        if store is not None:
            source = (
                str(peer.get("peer_source", "unknown") or "unknown")
                if isinstance(peer, dict)
                else "unknown"
            )
            store.observe([peer], source=source)
            return
        if not hasattr(self, "_queued_peers"):
            self._queued_peers: list[Any] = []
        self._queued_peers.append(peer)

    def clear_queued_peers(self) -> None:
        """Clear queued peers."""
        store = getattr(self, "_startup_candidate_store", None)
        if store is not None:
            self._startup_candidate_store = EndpointCandidateStore(
                ttl_seconds=60.0,
                accepted_refresh_seconds=60.0,
                retry_base_seconds=0.5,
                max_candidates=2000,
            )
        if hasattr(self, "_queued_peers"):
            self._queued_peers.clear()

    async def _drain_queued_peers(self) -> int:
        """Submit startup candidates as soon as the peer manager becomes ready."""
        store = getattr(self, "_startup_candidate_store", None)
        if store is None:
            return 0
        peers = store.take_ready()
        if not peers:
            return 0
        helper = PeerConnectionHelper(self)
        try:
            submit = await helper.connect_peers_to_download(peers)
        except Exception:
            store.mark_retry(peers)
            self._schedule_queued_peer_retry()
            self.logger.warning(
                "Startup candidate drain failed for %s; candidates remain retryable",
                self.info.name,
                exc_info=True,
            )
            return 0
        status = getattr(submit, "status", None)
        if status in {"owner_started", "queued_reentrant"}:
            store.mark_accepted(peers)
            return len(peers)
        store.mark_retry(peers)
        self._schedule_queued_peer_retry()
        return 0

    def _schedule_queued_peer_retry(self) -> None:
        """Retry a failed readiness drain without waiting for another discovery batch."""

        async def retry() -> None:
            await asyncio.sleep(1.0)
            await self._drain_queued_peers()

        self._task_supervisor.create_task(
            retry(),
            name=f"startup_candidate_retry_{self.info.info_hash.hex()[:8]}",
        )

    def collect_trackers(self, td: dict[str, Any]) -> list[str]:
        """Collect and deduplicate tracker URLs from torrent_data (public API).

        Args:
            td: Torrent data dictionary

        Returns:
            List of unique tracker URLs

        """
        return self._collect_trackers(td)

    @property
    def dht_setup(self) -> Optional[Any]:
        """Get DHT setup instance.

        Returns:
            DHT setup instance, or None if not initialized.

        """
        return getattr(self, "_dht_setup", None)

    @property
    def magnet_info(self) -> Any:
        """Get MagnetInfo from torrent_data when present (BEP 53)."""
        if isinstance(self.torrent_data, dict):
            return self.torrent_data.get("magnet_info")
        return getattr(self.torrent_data, "magnet_info", None)

    def invoke_peer_callbacks(self, *args: Any, **kwargs: Any) -> None:
        """Invoke peer callbacks (public API wrapper).

        Args:
            *args: Positional arguments for callback
            **kwargs: Keyword arguments for callback

        """
        invoke_cb = getattr(self, "_invoke_peer_callbacks", None)
        if invoke_cb:
            invoke_cb(*args, **kwargs)

    async def handle_magnet_metadata_exchange(self, *args: Any, **kwargs: Any) -> Any:
        """Handle magnet metadata exchange (public API wrapper).

        Delegates to DHT setup's handler when set so announce loop can run
        the same metadata exchange logic. Returns handler result (e.g. bool).

        Args:
            *args: Positional arguments (e.g. peer_list)
            **kwargs: Keyword arguments

        Returns:
            Result from handler (e.g. True if metadata fetched), or None if no handler.

        """
        kwargs = dict(kwargs)
        metadata_source = str(kwargs.pop("metadata_source", "unknown"))
        handler = getattr(self, "_handle_magnet_metadata_exchange", None)
        if handler:
            if not self._is_magnet_metadata_session():
                return False

            if (
                self._metadata_exchange_cooldown_active() > 0
                and not self._magnet_metadata_exchange_in_progress
            ):
                self.logger.debug(
                    "METADATA_EXCHANGE_GATE: skip %s metadata exchange for %s; cooldown %.1fs",
                    metadata_source,
                    self.info.name,
                    self._metadata_exchange_cooldown_active(),
                )
                return False

            if self._magnet_metadata_exchange_in_progress:
                self.logger.debug(
                    "METADATA_EXCHANGE_GATE: %s metadata exchange already in progress for %s",
                    self._magnet_metadata_exchange_source or "unknown",
                    self.info.name,
                )
                return False

            if not self._metadata_is_incomplete():
                self.logger.debug(
                    "METADATA_EXCHANGE_GATE: metadata already available for %s, skipping",
                    self.info.name,
                )
                return True

            async with self._magnet_metadata_exchange_lock:
                if (
                    self._metadata_exchange_cooldown_active() > 0
                    or self._magnet_metadata_exchange_in_progress
                ):
                    return False
                if not self._metadata_is_incomplete():
                    return True

                self._magnet_metadata_exchange_in_progress = True
                self._last_magnet_metadata_exchange_attempt_at = time.time()
                self._magnet_metadata_exchange_source = metadata_source
                self._peer_discovery_metrics["metadata_exchange_last_source"] = (
                    metadata_source
                )
                metadata_result = None
                try:
                    metadata_result = await handler(*args, **kwargs)
                    success = bool(metadata_result)
                    await self._report_metadata_exchange_attempt(
                        metadata_source,
                        success=success,
                        error=None,
                    )
                    return metadata_result
                except Exception as metadata_exc:
                    await self._report_metadata_exchange_attempt(
                        metadata_source,
                        success=False,
                        error=metadata_exc,
                    )
                    raise
                finally:
                    self._magnet_metadata_exchange_in_progress = False

            return metadata_result
        return None

    def get_queued_dht_peers(self) -> list[Any]:
        """Get queued DHT peers.

        Returns:
            List of queued DHT peers. Returns empty list if not initialized.

        """
        if not hasattr(self, "_queued_dht_peers"):
            return []
        return list(getattr(self, "_queued_dht_peers", []))

    def add_queued_dht_peers(self, peers: list[Any]) -> None:
        """Add DHT peers to queue.

        Args:
            peers: List of peers to add to queue.

        """
        if not hasattr(self, "_queued_dht_peers"):
            self._queued_dht_peers: list[Any] = []
        self._queued_dht_peers.extend(peers)

    def get_pending_dht_peers(self) -> list[Any]:
        """Get pending DHT peers.

        Returns:
            List of pending DHT peers. Returns empty list if not initialized.

        """
        if not hasattr(self, "_pending_dht_peers"):
            return []
        return list(getattr(self, "_pending_dht_peers", []))

    def add_pending_dht_peer(self, peer: Any) -> None:
        """Add peer to pending DHT peers list.

        Args:
            peer: Peer to add.

        """
        if not hasattr(self, "_pending_dht_peers"):
            self._pending_dht_peers: list[Any] = []
        self._pending_dht_peers.append(peer)

    def remove_pending_dht_peer(self, peer: Any) -> None:
        """Remove peer from pending DHT peers list.

        Args:
            peer: Peer to remove.

        """
        if hasattr(self, "_pending_dht_peers"):
            with contextlib.suppress(ValueError):
                self._pending_dht_peers.remove(peer)

    @property
    def dht_download_start_lock(self) -> asyncio.Lock:
        """Get DHT download start lock.

        Returns:
            Lock for synchronizing DHT download start operations.

        """
        if not hasattr(self, "_dht_download_start_lock"):
            self._dht_download_start_lock = asyncio.Lock()
        return self._dht_download_start_lock

    @property
    def dht_download_starting(self) -> bool:
        """Check if DHT download is starting.

        Returns:
            True if DHT download is in progress, False otherwise.

        """
        return getattr(self, "_dht_download_starting", False)

    @dht_download_starting.setter
    def dht_download_starting(self, value: bool) -> None:
        """Set DHT download starting flag.

        Args:
            value: True if starting, False otherwise.

        """
        self._dht_download_starting = value

    def _recently_processed_ttl_seconds(self) -> float:
        """TTL in seconds for recently processed peers (default 5 minutes)."""
        return getattr(
            self.config.discovery,
            "discovery_cache_ttl",
            300,
        )

    def _peer_discovery_setting(
        self, setting_name: str, fallback: float
    ) -> Union[float, int]:
        """Read peer discovery tuning values from config if available."""
        discovery = getattr(self.config, "discovery", None)
        return getattr(discovery, setting_name, fallback)

    def _low_peer_threshold(self) -> int:
        """Configured threshold for the low-peer suppression path."""
        return int(
            self._peer_discovery_setting(
                "low_peer_threshold",
                int(PEER_DISCOVERY_DEFAULTS["low_peer_threshold"]),
            )
        )

    def _low_peer_suppression_window_s(self) -> float:
        """Suppression window in seconds for repeated low-peer recovery actions."""
        return float(
            self._peer_discovery_setting(
                "low_peer_suppression_window_s",
                float(PEER_DISCOVERY_DEFAULTS["low_peer_suppression_window_s"]),
            )
        )

    def get_recently_processed_peers(self) -> set[Any]:
        """Get recently processed peers set (keys only; for backward compatibility).

        Returns:
            Set of recently processed peer keys. Returns empty set if not initialized.

        """
        if not hasattr(self, "_recently_processed_peers"):
            return set()
        data = getattr(self, "_recently_processed_peers", None)
        if isinstance(data, dict):
            return set(data.keys())
        return set() if data is None else set(data)

    def is_peer_recently_processed(self, peer: Any) -> bool:
        """Check if peer was recently processed and not yet expired (TTL-based).

        Args:
            peer: Peer to check (tuple (ip, port) or dict with ip/port).

        Returns:
            True if peer was recently processed and TTL has not expired.

        """
        if not hasattr(self, "_recently_processed_peers"):
            return False
        data = getattr(self, "_recently_processed_peers", None)
        if data is None:
            return False
        key = (
            (peer[0], peer[1])
            if isinstance(peer, (list, tuple))
            else (peer.get("ip"), peer.get("port"))
        )
        if isinstance(data, dict):
            if key not in data:
                return False
            ttl = self._recently_processed_ttl_seconds()
            return (time.time() - data[key]) <= ttl
        # Legacy set-based checkpoint: treat as non-expiring entries
        return key in data

    def add_recently_processed_peer(self, peer: Any) -> None:
        """Add peer to recently processed map with current timestamp.

        Args:
            peer: Peer to add (tuple (ip, port) or dict with ip/port).

        """
        if not hasattr(self, "_recently_processed_peers"):
            self._recently_processed_peers: dict[tuple[str, int], float] = {}
        key = (
            (peer[0], peer[1])
            if isinstance(peer, (list, tuple))
            else (str(peer.get("ip", "")), int(peer.get("port", 0)))
        )
        self._recently_processed_peers[key] = time.time()

    def cleanup_recently_processed_peers(self, keep_count: int = 500) -> None:
        """Remove expired entries (TTL) and optionally trim by size (oldest first).

        Args:
            keep_count: Max number of entries to keep when trimming by size.

        """
        if not hasattr(self, "_recently_processed_peers"):
            return
        data = getattr(self, "_recently_processed_peers", None)
        if not isinstance(data, dict):
            return
        ttl = self._recently_processed_ttl_seconds()
        now = time.time()
        expired = [k for k, ts in data.items() if (now - ts) > ttl]
        for k in expired:
            del data[k]
        if len(data) > 1000:
            by_time = sorted(data.items(), key=lambda x: x[1])
            for k, _ in by_time[: len(data) - keep_count]:
                del data[k]

    def get_recently_processed_peers_lock(self) -> asyncio.Lock:
        """Get lock for recently processed peers.

        Returns:
            Lock for synchronizing access to recently processed peers.

        """
        if not hasattr(self, "_recently_processed_peers_lock"):
            self._recently_processed_peers_lock = asyncio.Lock()
        return self._recently_processed_peers_lock

    def on_peer_connected_callback(self, *args: Any, **kwargs: Any) -> None:
        """Invoke peer connected callback (public API wrapper).

        Args:
            *args: Positional arguments
            **kwargs: Keyword arguments

        """
        callback = getattr(self, "_on_peer_connected", None)
        if callback:
            callback(*args, **kwargs)

    def on_peer_disconnected_callback(self, *args: Any, **kwargs: Any) -> None:
        """Invoke peer disconnected callback (public API wrapper).

        Args:
            *args: Positional arguments
            **kwargs: Keyword arguments

        """
        callback = getattr(self, "_on_peer_disconnected", None)
        if callback:
            callback(*args, **kwargs)

    def on_piece_received_callback(self, *args: Any, **kwargs: Any) -> None:
        """Invoke piece received callback (public API wrapper).

        Args:
            *args: Positional arguments
            **kwargs: Keyword arguments

        """
        callback = getattr(self, "_on_piece_received", None)
        if callback:
            callback(*args, **kwargs)

    def on_bitfield_received_callback(self, *args: Any, **kwargs: Any) -> None:
        """Invoke bitfield received callback (public API wrapper).

        Args:
            *args: Positional arguments
            **kwargs: Keyword arguments

        """
        callback = getattr(self, "_on_bitfield_received", None)
        if callback:
            callback(*args, **kwargs)

    @property
    def dht_callback_invocation_count(self) -> int:
        """Get DHT callback invocation count.

        Returns:
            Number of times DHT callback has been invoked.

        """
        return getattr(self, "_dht_callback_invocation_count", 0)

    @dht_callback_invocation_count.setter
    def dht_callback_invocation_count(self, value: int) -> None:
        """Set DHT callback invocation count.

        Args:
            value: Count value to set.

        """
        self._dht_callback_invocation_count = value

    def increment_dht_callback_count(self) -> None:
        """Increment DHT callback invocation count."""
        current = getattr(self, "_dht_callback_invocation_count", 0)
        self._dht_callback_invocation_count = current + 1

    def get_dht_peer_tasks(self) -> set[asyncio.Task]:
        """Get DHT peer tasks set.

        Returns:
            Set of DHT peer tasks. Returns empty set if not initialized.

        """
        if not hasattr(self, "_dht_peer_tasks"):
            return set()
        return getattr(self, "_dht_peer_tasks", set()).copy()

    def add_dht_peer_task(self, task: asyncio.Task) -> None:
        """Add DHT peer task to tracking set.

        Args:
            task: Task to add.

        """
        if not hasattr(self, "_dht_peer_tasks"):
            self._dht_peer_tasks: set[asyncio.Task] = set()
        self._dht_peer_tasks.add(task)

    def remove_dht_peer_task(self, task: asyncio.Task) -> None:
        """Remove DHT peer task from tracking set.

        Args:
            task: Task to remove.

        """
        if hasattr(self, "_dht_peer_tasks"):
            self._dht_peer_tasks.discard(task)

    @property
    def discovery_controller(self) -> Optional[Any]:
        """Get discovery controller instance.

        Returns:
            Discovery controller instance, or None if not initialized.

        """
        return getattr(self, "_discovery_controller", None)

    @discovery_controller.setter
    def discovery_controller(self, value: Optional[Any]) -> None:
        """Set discovery controller instance.

        Args:
            value: Discovery controller instance, or None.

        """
        self._discovery_controller = value

    def get_metadata_tasks(self) -> set[asyncio.Task]:
        """Get metadata tasks set.

        Returns:
            Set of metadata tasks. Returns empty set if not initialized.

        """
        if not hasattr(self, "_metadata_tasks"):
            return set()
        return getattr(self, "_metadata_tasks", set()).copy()

    def add_metadata_task(self, task: asyncio.Task) -> None:
        """Add metadata task to tracking set.

        Args:
            task: Task to add.

        """
        if not hasattr(self, "_metadata_tasks"):
            self._metadata_tasks: set[asyncio.Task] = set()
        self._metadata_tasks.add(task)

    def remove_metadata_task(self, task: asyncio.Task) -> None:
        """Remove metadata task from tracking set.

        Args:
            task: Task to remove.

        """
        if hasattr(self, "_metadata_tasks"):
            self._metadata_tasks.discard(task)

    def _normalize_peer_source(self, source: Any) -> str:
        """Normalize a peer source label for metrics bucketing."""
        if isinstance(source, str) and source in {
            "tracker",
            "dht",
            "pex",
            "lsd",
            "incoming",
            "unknown",
        }:
            return source
        return "unknown"

    def _record_peer_source_counts(
        self, metric_name: str, counts: dict[str, int]
    ) -> None:
        """Accumulate peer source counts into a session metric bucket."""
        metric_bucket = self._peer_discovery_metrics.get(metric_name)
        if not isinstance(metric_bucket, dict):
            return
        for raw_source, count in counts.items():
            source = self._normalize_peer_source(raw_source)
            metric_bucket[source] = int(metric_bucket.get(source, 0)) + int(count)

    def record_peer_connection_batch_metrics(
        self,
        peer_manager_source: str,
        *,
        attempted_peers: int,
        active_connections: int,
        requestable_connections: int,
        productive_connections: int,
        metadata_incomplete: bool,
        batches_in_progress: bool,
        connection_manager_summary: Optional[dict[str, int]] = None,
        connection_successes: int = 0,
    ) -> None:
        """Record peer-connection batch metrics for discovery observability."""
        metrics = self._peer_discovery_metrics
        with contextlib.suppress(Exception):
            mc = get_metrics_collector()
            if attempted_peers > 0:
                mc.increment_counter(
                    "peer_discovery_attempted_total", int(attempted_peers)
                )
            if active_connections > 0:
                mc.increment_counter(
                    "peer_discovery_active_total", int(active_connections)
                )
            if requestable_connections > 0:
                mc.increment_counter(
                    "peer_discovery_requestable_total", int(requestable_connections)
                )
            if productive_connections > 0:
                mc.increment_counter(
                    "peer_discovery_productive_total", int(productive_connections)
                )
        metrics["last_peer_connection_batch"] = {
            "sampled_at": time.time(),
            "peer_manager_source": peer_manager_source,
            "attempted_peers": int(attempted_peers),
            "active_connections": int(active_connections),
            "requestable_connections": int(requestable_connections),
            "productive_connections": int(productive_connections),
            "metadata_incomplete": metadata_incomplete,
            "batches_in_progress": bool(batches_in_progress),
            "connection_manager_summary": dict(connection_manager_summary or {}),
        }
        if attempted_peers > 0 and not batches_in_progress:
            any_success = (
                active_connections > 0
                or requestable_connections > 0
                or productive_connections > 0
                or connection_successes > 0
            )
            if any_success:
                metrics["zero_active_batch_streak"] = 0
            else:
                metrics["zero_active_batch_streak"] = (
                    int(metrics.get("zero_active_batch_streak", 0) or 0) + 1
                )
        if connection_successes:
            metrics["connection_successes"] = int(
                metrics.get("connection_successes", 0)
            ) + int(connection_successes)
            metrics["last_peer_connection_time"] = time.time()

    def record_peer_connection_failures(self, failures: int) -> None:
        """Record peer connection batch failures."""
        self._peer_discovery_metrics["connection_failures"] = int(
            self._peer_discovery_metrics.get("connection_failures", 0) or 0
        ) + int(failures)
        with contextlib.suppress(Exception):
            get_metrics_collector().increment_counter(
                "peer_discovery_connect_failures_total", int(max(0, failures))
            )

    def record_discovered_peers(
        self,
        peers: list[dict[str, Any]] | list[tuple[str, int]],
        *,
        source: Optional[str] = None,
    ) -> None:
        """Record peer discovery ingress counts before ranking/filtering."""
        source_counts: dict[str, int] = {}
        if source is not None:
            normalized = self._normalize_peer_source(source)
            source_counts[normalized] = len(peers)
        else:
            for peer in peers:
                peer_source = "unknown"
                if isinstance(peer, dict):
                    peer_source = self._normalize_peer_source(peer.get("peer_source"))
                source_counts[peer_source] = source_counts.get(peer_source, 0) + 1

        self._record_peer_source_counts("peers_discovered_by_source", source_counts)
        self._record_peer_source_counts("peers_returned_by_source", source_counts)
        with contextlib.suppress(Exception):
            get_metrics_collector().increment_counter(
                "peer_discovery_discovered_total", len(peers)
            )

    def update_usable_live_peers_by_source(self, connections: dict[str, Any]) -> None:
        """Replace usable-live-peer source snapshot using actual connection state."""
        source_counts = {
            "tracker": 0,
            "dht": 0,
            "pex": 0,
            "lsd": 0,
            "incoming": 0,
            "unknown": 0,
        }
        payload_capable_counts = source_counts.copy()
        for connection in connections.values():
            peer_info = getattr(connection, "peer_info", None)
            source = self._normalize_peer_source(
                getattr(peer_info, "peer_source", "unknown")
            )
            has_piece_info = bool(
                getattr(getattr(connection, "peer_state", None), "bitfield", None)
            ) or bool(
                getattr(getattr(connection, "peer_state", None), "pieces_we_have", None)
            )
            stats = getattr(connection, "stats", None)
            productive = bool(
                getattr(stats, "blocks_delivered", 0) > 0
                or getattr(stats, "bytes_downloaded", 0) > 0
                or has_piece_info
            )
            requestable = False
            with contextlib.suppress(Exception):
                requestable = bool(connection.can_request())
            if productive or requestable:
                source_counts[source] += 1
            if has_piece_info:
                payload_capable_counts[source] += 1

        self._peer_discovery_metrics["usable_live_peers_by_source"] = source_counts
        self._peer_discovery_metrics["payload_capable_live_peers_by_source"] = (
            payload_capable_counts
        )
        # Keep the legacy metric aligned with exact live counts instead of heuristic estimation.
        self._peer_discovery_metrics["usable_peers_formed_by_source"] = (
            source_counts.copy()
        )

    def _metadata_is_incomplete(self) -> bool:
        """Return True when torrent metadata is still incomplete."""
        if bool(
            getattr(getattr(self, "piece_manager", None), "_metadata_incomplete", False)
        ):
            return True

        if not isinstance(self.torrent_data, dict):
            return False

        file_info = self.torrent_data.get("file_info")
        if file_info is None:
            return True
        return bool(
            isinstance(file_info, dict)
            and int(file_info.get("total_length", 0) or 0) == 0
        )

    def _is_magnet_metadata_session(self) -> bool:
        """Return True when this torrent is still waiting for metadata bootstrap."""
        if not isinstance(self.torrent_data, dict):
            return False
        file_info = self.torrent_data.get("file_info")
        return file_info is None or (
            isinstance(file_info, dict)
            and int(file_info.get("total_length", 0) or 0) == 0
        )

    def _metadata_exchange_retry_delay(self) -> float:
        """Return bounded backoff before the next metadata retry."""
        failures = max(int(self._magnet_metadata_exchange_failures), 0)
        return min(60.0, 5.0 + failures * 5.0)

    def _metadata_exchange_cooldown_active(self) -> float:
        """Return seconds remaining before next allowed attempt."""
        if self._last_magnet_metadata_exchange_attempt_at <= 0.0:
            return 0.0
        elapsed = time.time() - self._last_magnet_metadata_exchange_attempt_at
        return max(0.0, self._metadata_exchange_retry_delay() - elapsed)

    async def _report_metadata_exchange_attempt(
        self, metadata_source: str, *, success: bool, error: Optional[Exception] = None
    ) -> None:
        """Record metadata exchange telemetry."""
        metrics = self._peer_discovery_metrics
        metrics["metadata_exchange_attempts"] = int(
            metrics.get("metadata_exchange_attempts", 0) + 1
        )
        metrics["metadata_exchange_last_source"] = str(metadata_source)
        if success:
            self._magnet_metadata_exchange_failures = 0
            self._last_magnet_metadata_exchange_attempt_at = 0.0
            metrics["metadata_exchange_successes"] = int(
                metrics.get("metadata_exchange_successes", 0) + 1
            )
            metrics["metadata_exchange_last_error"] = ""
            if self._peer_discovery_metrics is not None:
                self._peer_discovery_metrics["metadata_starvation_started_at"] = 0.0
                self._peer_discovery_metrics["metadata_starvation_seconds"] = 0.0
        else:
            self._magnet_metadata_exchange_failures += 1
            metrics["metadata_exchange_failures"] = int(
                metrics.get("metadata_exchange_failures", 0) + 1
            )
            if error is None:
                metrics["metadata_exchange_last_error"] = "metadata_exchange_incomplete"
            else:
                metrics["metadata_exchange_last_error"] = (
                    f"{type(error).__name__}: {error}"
                )

    def _session_metadata_is_available(self) -> bool:
        """Check whether session metadata is sufficient to rebuild piece maps."""
        if not isinstance(self.torrent_data, dict):
            return False

        if self.torrent_data.get("_metadata_incomplete"):
            return False
        pieces_info = self.torrent_data.get("pieces_info")
        if not isinstance(pieces_info, dict):
            return False

        if int(pieces_info.get("piece_length", 0) or 0) <= 0:
            return False

        total_length = int(pieces_info.get("total_length", 0) or 0)
        num_pieces = int(pieces_info.get("num_pieces", 0) or 0)
        if total_length > 0 or num_pieces > 0:
            return True

        piece_hashes = pieces_info.get("piece_hashes")
        return isinstance(piece_hashes, (list, tuple)) and len(piece_hashes) > 0

    async def _get_swarm_recovery_state(self) -> dict[str, Any]:
        """Summarize swarm usefulness for recovery and stall decisions."""
        await self._revalidate_piece_maps_if_metadata_available()
        metadata_incomplete = self._metadata_is_incomplete()
        state: dict[str, Any] = {
            "metadata_incomplete": metadata_incomplete,
            "active_peers": 0,
            "peer_manager_swarm_inputs": False,
            "summary_active_connections": 0,
            "transport_live_peers": 0,
            "productive_peers": 0,
            "requestable_peers": 0,
            "remote_choked_peers": 0,
            "pipeline_saturated_peers": 0,
            "peers_with_piece_info": 0,
            "peer_availability_entries": 0,
            "handshake_complete_peers": 0,
            "extension_capable_peers": 0,
            "bitfield_complete_peers": 0,
            "metadata_capable_peers": 0,
            "active_block_requests": 0,
            "download_rate": 0.0,
        }

        peer_manager = getattr(
            getattr(self, "download_manager", None), "peer_manager", None
        ) or getattr(self, "peer_manager", None)
        if peer_manager and hasattr(peer_manager, "get_connection_summary"):
            with contextlib.suppress(Exception):
                summary = await peer_manager.get_connection_summary()
                state["peer_manager_swarm_inputs"] = True
                if hasattr(peer_manager, "connections"):
                    self.update_usable_live_peers_by_source(
                        getattr(peer_manager, "connections", {})
                    )
                summary_active = int(summary.get("active_connections", 0) or 0)
                state["summary_active_connections"] = summary_active
                state["active_peers"] = summary_active
                state["productive_peers"] = int(
                    summary.get("productive_connections", 0) or 0
                )
                state["requestable_peers"] = int(
                    summary.get("requestable_connections", 0) or 0
                )
                state["remote_choked_peers"] = int(
                    summary.get("remote_choked_connections", 0) or 0
                )
                state["pipeline_saturated_peers"] = int(
                    summary.get("pipeline_saturated_connections", 0) or 0
                )
                state["peers_with_piece_info"] = int(
                    summary.get("peers_with_piece_info", 0) or 0
                )
                state["handshake_complete_peers"] = int(
                    summary.get("handshake_complete_connections", 0) or 0
                )
                state["extension_capable_peers"] = int(
                    summary.get("extension_capable_connections", 0) or 0
                )
                state["bitfield_complete_peers"] = int(
                    summary.get("bitfield_complete_connections", 0) or 0
                )
                state["metadata_capable_peers"] = int(
                    summary.get("metadata_capable_connections", 0) or 0
                )

        if peer_manager and hasattr(peer_manager, "get_active_peers"):
            with contextlib.suppress(Exception):
                live_peers = peer_manager.get_active_peers()
                if live_peers is not None:
                    state["peer_manager_swarm_inputs"] = True
                    state["transport_live_peers"] = len(live_peers)
                    state["active_peers"] = len(live_peers)

        piece_manager = getattr(self, "piece_manager", None)
        if piece_manager:
            with contextlib.suppress(Exception):
                state["peer_availability_entries"] = len(
                    getattr(piece_manager, "peer_availability", {}) or {}
                )
            with contextlib.suppress(Exception):
                piece_metrics = piece_manager.get_piece_selection_metrics()
                state["active_block_requests"] = int(
                    piece_metrics.get("active_block_requests", 0) or 0
                )
            with contextlib.suppress(Exception):
                stats = getattr(piece_manager, "stats", None)
                state["download_rate"] = float(
                    getattr(stats, "download_rate", 0.0) or 0.0
                )

        state["has_metadata_progress_path"] = bool(
            metadata_incomplete
            and state.get("handshake_complete_peers", 0) > 0
            and (
                state.get("extension_capable_peers", 0) > 0
                or state.get("metadata_capable_peers", 0) > 0
            )
        )
        state["has_usable_download_path"] = bool(
            state["download_rate"] > 0.0
            or state["active_block_requests"] > 0
            or (state["requestable_peers"] > 0 and state["peers_with_piece_info"] > 0)
            or state["has_metadata_progress_path"]
            or (
                state.get("handshake_complete_peers", 0) > 0
                and state.get("metadata_capable_peers", 0) > 0
            )
        )
        state["degraded_swarm"] = bool(
            not metadata_incomplete
            and state["active_peers"] > 0
            and not state["has_usable_download_path"]
        )
        if isinstance(self._peer_discovery_metrics, dict):
            self._peer_discovery_metrics["last_recovery_state"] = {
                "sampled_at": time.time(),
                "metadata_incomplete": metadata_incomplete,
                "active_peers": state["active_peers"],
                "peer_manager_swarm_inputs": state["peer_manager_swarm_inputs"],
                "summary_active_connections": state["summary_active_connections"],
                "transport_live_peers": state["transport_live_peers"],
                "productive_peers": state["productive_peers"],
                "requestable_peers": state["requestable_peers"],
                "peers_with_piece_info": state["peers_with_piece_info"],
                "peer_availability_entries": state["peer_availability_entries"],
                "handshake_complete_peers": state["handshake_complete_peers"],
                "extension_capable_peers": state["extension_capable_peers"],
                "bitfield_complete_peers": state["bitfield_complete_peers"],
                "metadata_capable_peers": state["metadata_capable_peers"],
                "active_block_requests": state["active_block_requests"],
                "download_rate": state["download_rate"],
                "has_metadata_progress_path": state["has_metadata_progress_path"],
                "has_usable_download_path": state["has_usable_download_path"],
                "degraded_swarm": state["degraded_swarm"],
            }
        metrics = getattr(self, "_peer_discovery_metrics", None)
        if isinstance(metrics, dict):
            if (
                metadata_incomplete
                and int(state.get("requestable_peers", 0)) == 0
                and int(state.get("productive_peers", 0)) == 0
                and not bool(state.get("has_metadata_progress_path", False))
            ):
                now = time.time()
                started_at = float(metrics.get("metadata_starvation_started_at", 0.0))
                if started_at <= 0.0:
                    metrics["metadata_starvation_started_at"] = now
                    metrics["metadata_starvation_seconds"] = 0.0
                else:
                    metrics["metadata_starvation_seconds"] = max(0.0, now - started_at)
            else:
                metrics["metadata_starvation_started_at"] = 0.0
                metrics["metadata_starvation_seconds"] = 0.0
        return state

    async def _revalidate_piece_maps_if_metadata_available(self) -> None:
        """Refresh piece maps after metadata becomes available."""
        if self._piece_map_revalidated_after_metadata:
            return

        if not self._session_metadata_is_available():
            return

        piece_manager = getattr(self, "piece_manager", None)
        if piece_manager is None:
            return

        update_from_metadata = getattr(piece_manager, "update_from_metadata", None)
        if not callable(update_from_metadata):
            return

        try:
            await update_from_metadata(self.torrent_data)
            self.piece_manager = self.download_manager.piece_manager
            self.ctx.piece_manager = self.piece_manager
            self._piece_map_revalidated_after_metadata = True
            self.logger.info(
                "SESSION_METADATA_REVALIDATE: Piece maps rebuilt after metadata availability for %s",
                self.info.name,
            )
        except Exception as exc:
            self.logger.warning(
                "SESSION_METADATA_REVALIDATE: failed to rebuild piece maps for %s: %s",
                self.info.name,
                exc,
                exc_info=True,
            )

    async def get_swarm_recovery_state(self) -> dict[str, Any]:
        """Public wrapper for swarm recovery state."""
        return await self._get_swarm_recovery_state()

    def _swarm_requires_fast_recovery(self, state: dict[str, Any]) -> bool:
        """Return whether recovery paths should bypass tracker-first delays."""
        if bool(state.get("metadata_incomplete", False)):
            return True
        active_peers = int(state.get("active_peers", 0) or 0)
        min_peers_before_dht = int(
            getattr(self.config.discovery, "min_peers_before_dht", 10) or 10
        )
        if active_peers < max(1, min_peers_before_dht):
            return True
        if (
            int(state.get("requestable_peers", 0) or 0) == 0
            and int(state.get("productive_peers", 0) or 0) == 0
        ):
            return True
        if bool(state.get("degraded_swarm", False)):
            return True
        if not bool(state.get("has_usable_download_path", False)):
            return True
        return active_peers == 0

    def swarm_requires_fast_recovery(self, state: dict[str, Any]) -> bool:
        """Public wrapper for fast-recovery classification."""
        return self._swarm_requires_fast_recovery(state)

    def _recovery_wait_budget(
        self,
        state: dict[str, Any],
        *,
        base_wait: float,
        fast_wait: float,
    ) -> float:
        """Return the maximum delay to tolerate before forcing recovery."""
        return fast_wait if self._swarm_requires_fast_recovery(state) else base_wait

    def recovery_wait_budget(
        self,
        state: dict[str, Any],
        *,
        base_wait: float,
        fast_wait: float,
    ) -> float:
        """Public wrapper for recovery wait budgeting."""
        return self._recovery_wait_budget(
            state,
            base_wait=base_wait,
            fast_wait=fast_wait,
        )

    @property
    def dht_discovery_task(self) -> Optional[asyncio.Task]:
        """Get DHT discovery task.

        Returns:
            DHT discovery task, or None if not started.

        """
        return getattr(self, "_dht_discovery_task", None)

    @dht_discovery_task.setter
    def dht_discovery_task(self, value: Optional[asyncio.Task]) -> None:
        """Set DHT discovery task.

        Args:
            value: Task to set, or None.

        """
        self._dht_discovery_task = value

    @property
    def stopped(self) -> bool:
        """Check if session is stopped.

        Returns:
            True if session is stopped, False otherwise.

        """
        return getattr(self, "_stopped", False)

    @stopped.setter
    def stopped(self, value: bool) -> None:
        """Set stopped flag.

        Args:
            value: True if stopped, False otherwise.

        """
        self._stopped = value

    @property
    def last_query_metrics(self) -> Optional[dict[str, Any]]:
        """Get last query metrics.

        Returns:
            Last query metrics dictionary, or None if not available.

        """
        return getattr(self, "_last_query_metrics", None)

    @last_query_metrics.setter
    def last_query_metrics(self, value: Optional[dict[str, Any]]) -> None:
        """Set last query metrics.

        Args:
            value: Metrics dictionary, or None.

        """
        self._last_query_metrics = value

    @property
    def background_start_task(self) -> Optional[asyncio.Task]:
        """Get background start task.

        Returns:
            Background start task, or None if not set.

        """
        return getattr(self, "_background_start_task", None)

    @background_start_task.setter
    def background_start_task(self, value: Optional[asyncio.Task]) -> None:
        """Set background start task.

        Args:
            value: Task to set, or None to clear.

        """
        if value is None:
            if hasattr(self, "_background_start_task"):
                delattr(self, "_background_start_task")
        else:
            self._background_start_task = value

    def get_incoming_peer_queue(
        self,
    ) -> asyncio.Queue[
        tuple[
            asyncio.StreamReader,
            asyncio.StreamWriter,
            Any,  # Handshake
            str,  # peer_ip
            int,  # peer_port
            InboundProtocolKind,  # Protocol classification
        ]
    ]:
        """Get incoming peer queue.

        Returns:
            Incoming peer queue. Creates queue if not initialized.

        """
        if not hasattr(self, "_incoming_peer_queue"):
            self._incoming_peer_queue = asyncio.Queue[
                tuple[
                    asyncio.StreamReader,
                    asyncio.StreamWriter,
                    Any,  # Handshake
                    str,  # peer_ip
                    int,  # peer_port
                    InboundProtocolKind,  # Protocol classification
                ]
            ]()
        return self._incoming_peer_queue


class AsyncSessionManager:
    """High-performance async session manager for multiple torrents."""

    @staticmethod
    def _normalize_info_hash_registry_key(info_hash: Union[bytes, str]) -> bytes:
        """Match ``AsyncTorrentSession`` info_hash normalization for registry keys.

        Ensures ``add_magnet`` uses the same dict key as ``session.info.info_hash`` so
        ``get_session_for_info_hash`` / ``metadata_pending_for_info_hash`` stay consistent
        under concurrent registration and for non-20-byte magnet payloads.
        """
        if isinstance(info_hash, str):
            try:
                ih = bytes.fromhex(info_hash)
            except ValueError as e:
                msg = f"Invalid info_hash hex string: {info_hash}"
                raise ValueError(msg) from e
        elif isinstance(info_hash, bytes):
            ih = info_hash
        else:
            msg = f"info_hash must be bytes or str, got {type(info_hash)}"
            raise TypeError(msg)
        original_length = len(ih)
        if original_length > INFO_HASH_LENGTH:
            ih = ih[:INFO_HASH_LENGTH]
        elif original_length < INFO_HASH_LENGTH:
            ih = ih + b"\x00" * (INFO_HASH_LENGTH - original_length)
        return ih

    def __init__(self, output_dir: str = ".", key_manager: Optional[Any] = None):
        """Initialize async session manager."""
        self.config = get_config()
        self.output_dir = output_dir
        self.key_manager = key_manager
        self.torrents: dict[bytes, AsyncTorrentSession] = {}
        self.lock = asyncio.Lock()
        self._ipc_summaries_cache: dict[str, Any] = {}
        # Backward-compatibility flag used by sync wrapper tests.
        self._session_started = False
        self._manager_shutting_down = False

        # Global components
        self.dht_client: Optional[AsyncDHTClient] = None
        self.metrics: Optional[Metrics] = None  # Initialized in start() if enabled
        self.peer_service: Optional[PeerService] = PeerService(
            max_peers=self.config.network.max_global_peers,
            connection_timeout=self.config.network.connection_timeout,
        )

        # Background tasks
        self._task_supervisor = TaskSupervisor()
        self._cleanup_task: Optional[asyncio.Task] = None
        self._metrics_task: Optional[asyncio.Task] = None
        self._metrics_restart_task: Optional[asyncio.Task] = None
        self._metrics_sample_interval = 1.0
        self._metrics_emit_interval = 10.0
        self._last_metrics_emit = 0.0
        self._rate_history: deque[dict[str, float]] = deque(maxlen=600)
        self._metrics_restart_backoff = 1.0
        self._metrics_shutdown = False
        self._metrics_heartbeat_counter = 0
        self._metrics_heartbeat_interval = 5

        # Callbacks
        self.on_torrent_added: Callable[[bytes, str], None] | None = None
        self.on_torrent_removed: Callable[[bytes], None] | None = None
        self.on_torrent_complete: None | (
            Callable[[bytes, str], None]
            | Callable[[bytes, str], Coroutine[Any, Any, None]]
        ) = None
        self.on_component_started: Optional[Callable[[str, dict[str, Any]], Any]] = None
        # XET folder callbacks
        self.on_xet_folder_added: Callable[[str, str], None] | None = None
        self.on_xet_folder_removed: Callable[[str], None] | None = None

        self.logger = logging.getLogger(__name__)
        self.checkpoint_manager = CheckpointManager(self.config.disk)

        # Per-torrent rate limits are stored for reporting and propagated to peer managers when available.
        self._per_torrent_limits: dict[bytes, dict[str, int]] = {}

        # Initialize global rate limits from config
        # Safeguard: Ensure values are integers (not MagicMock) for comparison
        global_down_kib = (
            int(self.config.limits.global_down_kib)
            if hasattr(self.config.limits, "global_down_kib")
            else 0
        )
        global_up_kib = (
            int(self.config.limits.global_up_kib)
            if hasattr(self.config.limits, "global_up_kib")
            else 0
        )
        if global_down_kib > 0 or global_up_kib > 0:
            self.logger.debug(
                "Initialized global rate limits from config: down=%d KiB/s, up=%d KiB/s",
                global_down_kib,
                global_up_kib,
            )

        # Default DI: process-wide UDP tracker via udp_tracker_client_provider, etc.
        from ccbt.utils.di import default_container

        self._di: DIContainer = default_container()

        # Components initialized by startup functions
        self.security_manager: Optional[Any] = None
        self.nat_manager: Optional[Any] = None
        self.tcp_server: Optional[Any] = None
        # Note: Store reference to initialized UDP tracker client
        # This ensures all torrent sessions use the same initialized socket
        # The UDP tracker client is a singleton, but we store the reference
        # to ensure it's accessible and to prevent any lazy initialization
        self.udp_tracker_client: Optional[Any] = None
        self._udp_tracker_client_init_failed: bool = False
        # Queue manager for priority-based torrent scheduling
        self.queue_manager: Optional[Any] = None
        self.key_manager: Optional[Any] = None

        # Note: Store executor initialized at daemon startup
        # This ensures executor uses the session manager's initialized components
        # and prevents duplicate executor creation
        self.executor: Optional[Any] = None

        # Note: Store protocol manager initialized at daemon startup
        # Singleton pattern removed - protocol manager is now managed via session manager
        # This ensures proper lifecycle management and prevents conflicts
        self.protocol_manager: Optional[Any] = None

        # Note: Store WebTorrent WebSocket server initialized at daemon startup
        # WebSocket server socket must be initialized once and never recreated
        # This prevents port conflicts and socket recreation issues
        self.webtorrent_websocket_server: Optional[Any] = None

        # Note: Store WebRTC connection manager initialized at daemon startup
        # WebRTC manager should be shared across all WebTorrent protocol instances
        # This ensures proper resource management and prevents duplicate managers
        self.webrtc_manager: Optional[Any] = None

        # Note: Store uTP socket manager initialized at daemon startup
        # Singleton pattern removed - uTP socket manager is now managed via session manager
        # This ensures proper socket lifecycle management and prevents socket recreation
        self.utp_socket_manager: Optional[Any] = None

        # Note: Store extension manager initialized at daemon startup
        # Singleton pattern removed - extension manager is now managed via session manager
        # This ensures proper lifecycle management and prevents conflicts
        self.extension_manager: Optional[Any] = None
        self._extension_manager_resolution_source: str = "unresolved"
        self._extension_manager_initialization_time: float = 0.0
        self._extension_manager_last_error: Optional[str] = None

        # Note: Store disk I/O manager initialized at daemon startup
        # Singleton pattern removed - disk I/O manager is now managed via session manager
        # This ensures proper lifecycle management and prevents conflicts
        self.disk_io_manager: Optional[Any] = None

        # Private torrents set (used by DHT client factory)
        self.private_torrents: set[bytes] = set()

        # XET folder synchronization components
        self._xet_transport_registry: dict[str, dict[str, Any]] = {}
        self.xet_transport: Optional[Any] = None  # XetTransport session service
        self._xet_realtime_sync: Optional[Any] = None
        self.xet_cas_client: Optional[P2PCASClient] = None
        self.xet_catalog: Optional[XetChunkCatalog] = None
        self.xet_bloom_filter: Optional[XetChunkBloomFilter] = None
        self.xet_lpd_client: Optional[LocalPeerDiscovery] = None
        self.xet_multicast_broadcaster: Optional[XetMulticastBroadcaster] = None
        self.xet_gossip_manager: Optional[XetGossipManager] = None
        self.xet_flooding_client: Optional[ControlledFlooding] = None
        # Shared PEX manager for XET discovery (created in _ensure_xet_discovery_graph if needed)
        self.pex_manager: Optional[AsyncPexManager] = None
        self._xet_discovery_status: dict[str, Any] = {}
        # XET folder sessions (keyed by info_hash or folder_path)
        self.xet_folders: dict[str, Any] = {}  # folder_path or info_hash -> XetFolder
        self._xet_folders_lock = asyncio.Lock()
        self._xet_metadata_registry: dict[str, bytes] = {}
        self._xet_metadata_version_registry: dict[str, str] = {}
        self._xet_metadata_resolver = XetMetadataResolver()
        self.media_stream_manager = MediaStreamManager(self)

        # Initialize checkpoint operations
        self.checkpoint_ops = CheckpointOperations(self)

        # Initialize background tasks handler
        self.background_tasks = ManagerBackgroundTasks(self)

        # Initialize scrape manager
        self.scrape_manager = ScrapeManager(self)

        # Initialize scrape cache and lock for BEP 48 tracker scrape statistics
        self.scrape_cache: dict[bytes, Any] = {}
        self.scrape_cache_lock = asyncio.Lock()

        # Periodic scrape task (started in start() if auto-scrape enabled)
        self.scrape_task: Optional[asyncio.Task] = None

        # Initialize torrent addition handler
        self.torrent_addition_handler = TorrentAdditionHandler(self)

    def _is_discovery_component_disabled_for_session(
        self, info_hash: Any, component: str
    ) -> bool:
        """Return whether discovery for a component should be suppressed for session."""
        try:
            normalized_hash = (
                bytes(info_hash)
                if isinstance(info_hash, (bytes, bytearray, memoryview))
                else info_hash
            )
            if normalized_hash in self.private_torrents:
                return True
            session = self.torrents.get(normalized_hash)
            if session is None:
                return False
            return bool(session._is_discovery_component_disabled(component))
        except Exception:
            return False

    def _is_dht_discovery_disabled(self, info_hash: bytes) -> bool:
        return self._is_discovery_component_disabled_for_session(info_hash, "dht")

    def _make_security_manager(self) -> Optional[Any]:
        """Create security manager using ComponentFactory."""
        from ccbt.session.factories import ComponentFactory

        factory = ComponentFactory(self)
        return factory.create_security_manager()

    def _make_dht_client(self, bind_ip: str, bind_port: int) -> Optional[Any]:
        """Create DHT client using ComponentFactory."""
        from ccbt.session.factories import ComponentFactory

        factory = ComponentFactory(self)
        return factory.create_dht_client(bind_ip=bind_ip, bind_port=bind_port)

    def _make_nat_manager(self) -> Optional[Any]:
        """Create NAT manager using ComponentFactory."""
        from ccbt.session.factories import ComponentFactory

        factory = ComponentFactory(self)
        return factory.create_nat_manager()

    def _resolve_extension_manager(self) -> Optional[Any]:
        """Resolve the extension manager with lifecycle-safe fallback behavior."""
        self._extension_manager_last_error = None

        try:
            extension_manager = self.extension_manager
            if extension_manager is None:
                from ccbt.extensions.manager import ExtensionManager

                extension_manager = ExtensionManager()
                self._extension_manager_resolution_source = "fallback"
            else:
                self._extension_manager_resolution_source = "injected"

            self.extension_manager = extension_manager
            self._extension_manager_initialization_time = time.time()
            return extension_manager

        except Exception as e:
            self._extension_manager_last_error = str(e)
            self.logger.warning(
                "Failed to resolve extension manager: %s",
                e,
                exc_info=True,
            )
            return None

    def _make_tcp_server(self) -> Optional[Any]:
        """Create TCP server using ComponentFactory."""
        from ccbt.session.factories import ComponentFactory

        factory = ComponentFactory(self)
        return factory.create_tcp_server()

    async def _get_peers_from_trackers(
        self, tracker_urls: list[str], info_hash: bytes, port: int
    ) -> list[dict[str, Any]]:
        """Fetch peers from a list of tracker URLs.

        Args:
            tracker_urls: List of tracker URLs.
            info_hash: The info hash of the torrent.
            port: The port the client is listening on.

        Returns:
            A list of unique peer dictionaries.

        """
        if not tracker_urls:
            return []

        all_peers: list[dict[str, Any]] = []
        seen_peers: set[tuple[str, int]] = set()
        # CRITICAL: Import here to ensure test patches work (patches apply before this import)
        from ccbt.discovery.tracker import AsyncTrackerClient

        tracker_client = AsyncTrackerClient(session_manager=self)
        try:
            await tracker_client.start()
            torrent_data = {
                "info_hash": info_hash,
                "peer_id": tracker_client._generate_peer_id(),
                "file_info": {"total_length": 0},  # Minimal info for announce
            }
            # Call announce for each tracker URL (test mocks announce, not announce_to_multiple)
            for tracker_url in tracker_urls:
                try:
                    torrent_data_copy = torrent_data.copy()
                    torrent_data_copy["announce"] = tracker_url
                    response = await tracker_client.announce(
                        torrent_data_copy,
                        port=port,
                        event="started",
                    )
                    if response and response.peers:
                        for peer_info in response.peers:
                            peer_key = (peer_info.ip, peer_info.port)  # type: ignore[union-attr]
                            if peer_key not in seen_peers:
                                seen_peers.add(peer_key)
                                all_peers.append(
                                    {
                                        "ip": peer_info.ip,  # type: ignore[union-attr]
                                        "port": peer_info.port,  # type: ignore[union-attr]
                                        "peer_source": peer_info.peer_source  # type: ignore[union-attr]
                                        or "tracker",
                                    }
                                )
                except Exception as e:
                    # Continue to next tracker if this one fails
                    self.logger.debug("Tracker %s failed: %s", tracker_url, e)
                    continue
        except Exception as e:
            self.logger.warning("Error fetching peers from trackers: %s", e)
        finally:
            await tracker_client.stop()
        return all_peers

    def _build_xet_node_id(self) -> str:
        """Build a stable-ish node identifier for XET propagation helpers."""
        public_key_hex = None
        if self.key_manager is not None and hasattr(
            self.key_manager, "get_public_key_hex"
        ):
            with contextlib.suppress(Exception):
                public_key_hex = self.key_manager.get_public_key_hex()
        seed = public_key_hex or f"{self.output_dir}:{id(self)}"
        return sha1_compat(seed.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]

    def _on_lpd_peer_discovered(self, ip: str, port: int) -> None:
        """Callback when LPD discovers a peer on the LAN; register for XET discovery."""
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(self._add_lpd_peer(ip, port))
            task.add_done_callback(lambda _finished: None)
        except RuntimeError:
            pass

    async def _add_lpd_peer(self, ip: str, port: int) -> None:
        """Add an LPD-discovered peer to PEX known set for XET connection attempts."""
        if not hasattr(self, "pex_manager") or self.pex_manager is None:
            return
        peer = PexPeer(ip=ip, port=port, source="lpd")
        await self.pex_manager.add_peers([peer])

    def _is_xet_peer_authorized(
        self, peer_id: str, workspace_id_hex: Optional[str] = None
    ) -> bool:
        """Return whether any active peer manager recognizes peer_id as XET-authorized."""
        for session in self.torrents.values():
            peer_manager = getattr(session.download_manager, "peer_manager", None)
            if peer_manager is not None and hasattr(
                peer_manager, "is_peer_xet_authorized"
            ):
                with contextlib.suppress(Exception):
                    if peer_manager.is_peer_xet_authorized(peer_id, workspace_id_hex):
                        return True
        return False

    def _mark_xet_discovery_success(self, backend: str) -> None:
        """Record successful use timestamp for a discovery backend."""
        now = time.time()
        last_success = getattr(self, "_xet_discovery_last_success", None)
        if not isinstance(last_success, dict):
            last_success = {}
        last_success[backend] = now
        self._xet_discovery_last_success = last_success

    def _on_peer_bloom_response(self, peer_id: str, bloom_bytes: bytes) -> None:
        """Merge a peer's bloom filter into discovery state (from BLOOM_FILTER_RESPONSE)."""
        if self.xet_bloom_filter is not None:
            self.xet_bloom_filter.merge_peer_bloom(peer_id, bloom_bytes)

    def _on_xet_multicast_chunk(
        self, chunk_hash: bytes, peer_ip: str, peer_port: int
    ) -> None:
        """Record chunk announcement from multicast into CAS catalog."""
        if self.xet_cas_client is not None:
            self.xet_cas_client.record_chunk_peer(chunk_hash, peer_ip, peer_port)

    def _on_xet_multicast_update(
        self,
        update_data: dict[str, Any],
        peer_ip: str,
        peer_port: int,
    ) -> None:
        """Forward folder update from multicast into session XET update handler."""
        peer_id = f"{peer_ip}:{peer_port}"
        workspace_id_hex = update_data.get("workspace_id_hex") or update_data.get(
            "workspace_id"
        )
        file_path = update_data.get("file_path") or update_data.get("path", "")
        chunk_hex = update_data.get("chunk_hash")
        chunk_hash = bytes(32)
        if isinstance(chunk_hex, str):
            with contextlib.suppress(ValueError):
                chunk_hash = bytes.fromhex(chunk_hex)
        git_ref = update_data.get("git_ref")
        operation = update_data.get("operation", "upsert")
        metadata_version = update_data.get("metadata_version")

        async def _apply() -> None:
            await self._handle_incoming_xet_update(
                peer_id=peer_id,
                workspace_id_hex=workspace_id_hex,
                file_path=file_path,
                chunk_hash=chunk_hash,
                git_ref=git_ref,
                operation=operation,
                metadata_version=metadata_version,
            )

        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_apply())
            task.add_done_callback(lambda _finished: None)
        except RuntimeError:
            pass

    def _update_xet_discovery_status(self) -> None:
        """Refresh a lightweight session-owned XET discovery status snapshot.

        Each backend has enabled, injected, health (True if enabled and no known
        failure), and last_success (timestamp of last successful use, or None).
        """
        last_success = getattr(self, "_xet_discovery_last_success", None) or {}
        if not isinstance(last_success, dict):
            last_success = {}

        try:
            udp_trackers_enabled = bool(self.config.discovery.enable_udp_trackers)
        except AttributeError:
            udp_trackers_enabled = True

        self._xet_discovery_status = {
            "dht": {
                "enabled": self.dht_client is not None,
                "injected": self.dht_client is not None,
                "health": self.dht_client is not None,
                "last_success": last_success.get("dht"),
            },
            "tracker": {
                "enabled": udp_trackers_enabled,
                "injected": getattr(self, "udp_tracker_client", None) is not None,
                "health": udp_trackers_enabled
                and getattr(self, "udp_tracker_client", None) is not None
                and not getattr(self, "_udp_tracker_client_init_failed", False),
                "last_success": last_success.get("tracker"),
                "udp_tracker_client_ready": getattr(self, "udp_tracker_client", None)
                is not None,
                "udp_tracker_client_init_failed": getattr(
                    self, "_udp_tracker_client_init_failed", False
                ),
            },
            "catalog": {
                "enabled": self.xet_catalog is not None,
                "injected": self.xet_catalog is not None,
                "health": self.xet_catalog is not None,
                "last_success": last_success.get("catalog"),
            },
            "bloom": {
                "enabled": self.xet_bloom_filter is not None,
                "injected": self.xet_bloom_filter is not None,
                "health": self.xet_bloom_filter is not None,
                "last_success": last_success.get("bloom"),
            },
            "lpd": {
                "enabled": self.xet_lpd_client is not None,
                "injected": self.xet_lpd_client is not None,
                "health": self.xet_lpd_client is not None,
                "last_success": last_success.get("lpd"),
            },
            "multicast": {
                "enabled": self.xet_multicast_broadcaster is not None,
                "injected": self.xet_multicast_broadcaster is not None,
                "health": self.xet_multicast_broadcaster is not None,
                "last_success": last_success.get("multicast"),
            },
            "gossip": {
                "enabled": self.xet_gossip_manager is not None,
                "injected": self.xet_gossip_manager is not None,
                "health": self.xet_gossip_manager is not None,
                "last_success": last_success.get("gossip"),
            },
            "flooding": {
                "enabled": self.xet_flooding_client is not None,
                "injected": self.xet_flooding_client is not None,
                "health": self.xet_flooding_client is not None,
                "last_success": last_success.get("flooding"),
            },
            "pex": {
                "enabled": hasattr(self, "pex_manager")
                and self.pex_manager is not None,
                "injected": self.xet_cas_client is not None
                and hasattr(self.xet_cas_client, "pex_manager"),
                "health": hasattr(self, "pex_manager")
                and self.pex_manager is not None
                and self.xet_cas_client is not None
                and hasattr(self.xet_cas_client, "pex_manager"),
                "last_success": last_success.get("pex"),
            },
            "extension_manager": {
                "enabled": self.extension_manager is not None,
                "injected": self._extension_manager_resolution_source == "injected",
                "health": self.extension_manager is not None
                and self._extension_manager_last_error is None,
                "source": self._extension_manager_resolution_source,
                "last_error": self._extension_manager_last_error,
                "initialized_at": self._extension_manager_initialization_time,
                "last_success": last_success.get("extension_manager"),
            },
        }

    def _ensure_xet_discovery_graph(self) -> None:
        """Initialize the shared XET discovery graph once per session manager."""
        from ccbt.session.xet_transport import (
            XetTransport,
            ensure_xet_discovery_graph,
        )

        ensure_xet_discovery_graph(self)
        if self.xet_transport is None:
            self.xet_transport = XetTransport()
            if self.extension_manager is not None and hasattr(
                self.extension_manager, "set_xet_transport"
            ):
                self.extension_manager.set_xet_transport(self.xet_transport)
                xet_ext = getattr(self.extension_manager, "extensions", {}).get("xet")
                if xet_ext is not None:
                    self.xet_transport.extension = xet_ext

    def get_xet_discovery_status(self) -> dict[str, Any]:
        """Return the current shared XET discovery status snapshot."""
        self._update_xet_discovery_status()
        return dict(self._xet_discovery_status)

    def get_dht_client_for_xet(self) -> Optional[Any]:
        """Return the session DHT client for cold tonic link discovery, or None."""
        return getattr(self, "dht_client", None)

    def get_ipfs_protocol_instance(
        self, *, create_if_missing: bool = False
    ) -> Optional[Any]:
        """Return the registered ``IPFSProtocol`` instance, optionally creating it."""
        from ccbt.protocols.base import ProtocolManager, ProtocolType
        from ccbt.protocols.ipfs import IPFSProtocol

        if self.protocol_manager is not None:
            existing = self.protocol_manager.get_protocol(ProtocolType.IPFS)
            if isinstance(existing, IPFSProtocol):
                return existing

        if not create_if_missing:
            return None

        if self.protocol_manager is None:
            self.protocol_manager = ProtocolManager()
        ipfs_protocol = IPFSProtocol(
            session_manager=self,
            enable_local_fallback=True,
        )
        ipfs_protocol.configure_from_config(self.config)
        ipfs_protocol.activate_embedded()
        self.protocol_manager.register_protocol(ipfs_protocol)
        return ipfs_protocol

    async def enable_ipfs_protocol(self, probe_daemon: bool = True) -> dict[str, Any]:
        """Ensure IPFS protocol is active and optionally probe Kubo RPC."""
        ipfs_protocol = self.get_ipfs_protocol_instance(create_if_missing=True)
        if ipfs_protocol is None:
            msg = "Failed to initialize IPFSProtocol instance"
            raise RuntimeError(msg)
        if probe_daemon:
            await ipfs_protocol.start_managed(probe_timeout=1.5)
        else:
            ipfs_protocol.activate_embedded()
        return ipfs_protocol.get_status_summary()

    def get_messenger_service(self) -> Any:
        """Return or lazily initialize the session's ``P2PMessengerService``."""
        from ccbt.messenger.service import P2PMessengerService
        from ccbt.storage.xet_magic import get_xet_magic_registry

        get_xet_magic_registry().configure_from_config(self.config)
        svc = getattr(self, "_messenger_service", None)
        if svc is None:
            ipfs_proto = self.get_ipfs_protocol_instance(create_if_missing=False)
            svc = P2PMessengerService(
                config=self.config,
                ipfs_protocol=ipfs_proto,
            )
            self._messenger_service = svc
        else:
            ipfs_proto = self.get_ipfs_protocol_instance(create_if_missing=False)
            if ipfs_proto is not None:
                svc.set_ipfs_protocol(ipfs_proto)
        return svc

    def get_tor_controller(self, *, create_if_missing: bool = True) -> Any:
        """Return or lazily initialize the session's ``TorController``."""
        from ccbt.proxy.tor_controller import TorController

        ctrl = getattr(self, "_tor_controller", None)
        if ctrl is None and create_if_missing:
            tor_cfg = getattr(self.config, "tor", None)
            ctrl = TorController(
                host=str(getattr(tor_cfg, "control_host", "127.0.0.1"))
                if tor_cfg
                else "127.0.0.1",
                port=int(getattr(tor_cfg, "control_port", 9051)) if tor_cfg else 9051,
                password=getattr(tor_cfg, "control_password", None)
                if tor_cfg
                else None,
                cookie_file=getattr(tor_cfg, "control_cookie_file", None)
                if tor_cfg
                else None,
            )
            self._tor_controller = ctrl
        return ctrl

    def get_primary_onion_host(self) -> Optional[str]:
        """Return active BitTorrent v3 ``.onion`` hostname if provisioned."""
        ctrl = getattr(self, "_tor_controller", None)
        if ctrl is None:
            return None
        for svc in ctrl.active_services:
            if svc.purpose == "bittorrent":
                return svc.onion_host
        if ctrl.active_services:
            return ctrl.active_services[0].onion_host
        return None

    async def get_tor_status(self) -> dict[str, Any]:
        """Return combined Tor anonymity posture and ControlPort status."""
        from ccbt.security.tor_guard import TorAnonymityGuard

        ctrl = getattr(self, "_tor_controller", None)
        active_services = [s.to_dict() for s in ctrl.active_services] if ctrl else []
        posture = TorAnonymityGuard.get_posture_report(
            self.config, active_onion_services=active_services
        )
        tor_cfg = getattr(self.config, "tor", None)
        if tor_cfg and getattr(tor_cfg, "control_enabled", False):
            ctrl = self.get_tor_controller(create_if_missing=True)
            posture["control"] = await ctrl.get_status()
            posture["onion_services"] = posture["control"].get(
                "onion_services", active_services
            )
        else:
            posture["control"] = {"connected": False, "enabled": False}
        posture["primary_onion_host"] = self.get_primary_onion_host()
        return posture

    async def configure_tor(
        self,
        *,
        enabled: Optional[bool] = None,
        privacy_mode: Optional[str] = None,
        socks_host: Optional[str] = None,
        socks_port: Optional[int] = None,
        control_enabled: Optional[bool] = None,
        control_host: Optional[str] = None,
        control_port: Optional[int] = None,
        control_password: Optional[str] = None,
        enable_onion_seeding: Optional[bool] = None,
        stream_isolation: Optional[str] = None,
    ) -> dict[str, Any]:
        """Update runtime Tor configuration and refresh ControlPort / Onion Services."""
        tor_cfg = self.config.tor
        if enabled is not None:
            tor_cfg.enabled = bool(enabled)
            if not tor_cfg.enabled:
                tor_cfg.privacy_mode = "disabled"
            elif tor_cfg.privacy_mode == "disabled":
                tor_cfg.privacy_mode = "tor_strict"
        if privacy_mode is not None:
            tor_cfg.privacy_mode = tor_cfg.validate_privacy_mode(privacy_mode)
            tor_cfg.enabled = tor_cfg.privacy_mode != "disabled"
        if socks_host is not None:
            tor_cfg.socks_host = str(socks_host).strip()
        if socks_port is not None:
            tor_cfg.socks_port = int(socks_port)
        if control_enabled is not None:
            tor_cfg.control_enabled = bool(control_enabled)
        if control_host is not None:
            tor_cfg.control_host = str(control_host).strip()
        if control_port is not None:
            tor_cfg.control_port = int(control_port)
        if control_password is not None:
            tor_cfg.control_password = (
                control_password if control_password.strip() else None
            )
        if enable_onion_seeding is not None:
            tor_cfg.enable_onion_seeding = bool(enable_onion_seeding)
        if stream_isolation is not None:
            tor_cfg.stream_isolation = tor_cfg.validate_stream_isolation(
                stream_isolation
            )

        existing_ctrl = getattr(self, "_tor_controller", None)
        if (
            not tor_cfg.enabled or not tor_cfg.control_enabled
        ) and existing_ctrl is not None:
            await existing_ctrl.close()
            self._tor_controller = None
        return await self.get_tor_status()

    async def rotate_tor_circuits(self, *, force: bool = False) -> dict[str, Any]:
        """Rotate SOCKS5 isolation credentials and trigger ``SIGNAL NEWNYM`` on ControlPort."""
        from ccbt.proxy.tor_dialer import get_tor_isolation_manager

        gen = get_tor_isolation_manager().rotate_all()
        tor_cfg = getattr(self.config, "tor", None)
        if tor_cfg and getattr(tor_cfg, "control_enabled", False):
            ctrl = self.get_tor_controller(create_if_missing=True)
            res = await ctrl.rotate_circuits(force=force)
            return {**res, "isolation_generation": gen}
        return {
            "rotated": True,
            "isolation_generation": gen,
            "newnym": "control_disabled",
        }

    async def disable_ipfs_protocol(self) -> dict[str, Any]:
        """Stop IPFS protocol runtime while preserving persisted pin/block store."""
        ipfs_protocol = self.get_ipfs_protocol_instance(create_if_missing=False)
        if ipfs_protocol is not None:
            await ipfs_protocol.stop()
            return ipfs_protocol.get_status_summary()
        return {
            "enabled": False,
            "daemon_connected": False,
            "local_fallback_active": False,
            "mode": "disconnected",
            "state": "disconnected",
            "peer_count": 0,
            "content_count": 0,
            "pinned_count": 0,
        }

    async def start(self) -> None:
        """Start the async session manager.

        Startup order:
        1. NAT manager:
           a. Create NAT manager
           b. UPnP/NAT-PMP discovery (MUST complete first)
           c. Port mapping (only after discovery completes)
        2. TCP server (waits for NAT port mapping to complete)
        3. UDP tracker client (waits for NAT port mapping to complete)
        4. DHT client (waits for NAT port mapping to complete, especially DHT UDP port)
        5. Security manager (before peer service - used for IP filtering)
        6. Peer service (after NAT, TCP server, DHT, and security manager are ready)
        7. Queue manager (if enabled - manages torrent priorities)
        8. Background tasks
        """

        # Start NAT discovery/mapping in the background. Router discovery can take
        # over a minute on networks without UPnP/NAT-PMP; it must not block daemon
        # IPC readiness or dashboard attachment.
        async def start_nat_manager() -> None:
            try:
                if self.nat_manager:
                    await self.nat_manager.start()
                    # Map all required ports (TCP, UDP, DHT, etc.)
                    if self.config.nat.auto_map_ports:
                        await self.nat_manager.map_listen_ports()
                        # Wait for port mappings to complete (with timeout)
                        await self.nat_manager.wait_for_mapping(timeout=60.0)
                        self.logger.info(
                            "NAT manager initialized and ports mapped successfully"
                        )
                    else:
                        self.logger.info(
                            "NAT manager initialized (auto_map_ports disabled)"
                        )
                    # Emit COMPONENT_STARTED event
                    try:
                        from ccbt.utils.events import Event, emit_event

                        await emit_event(
                            Event(
                                event_type="component_started",
                                data={
                                    "component_name": "nat_manager",
                                    "status": "running",
                                },
                            )
                        )
                    except Exception as e:
                        self.logger.debug(
                            "Failed to emit COMPONENT_STARTED event for NAT: %s", e
                        )
                else:
                    self.logger.warning("Failed to create NAT manager")
            except Exception:
                # Best-effort: log and continue
                self.logger.warning(
                    "NAT manager initialization failed. Port mapping may not work, which could prevent incoming connections.",
                    exc_info=True,
                )

        from ccbt.security.tor_guard import TorAnonymityGuard

        if TorAnonymityGuard.allows_nat_mapping(self.config):
            self.nat_manager = self._make_nat_manager()
            self._task_supervisor.create_task(
                start_nat_manager(),
                name="manager_nat_startup",
            )
        else:
            self.nat_manager = None
            self.logger.info(
                "Skipping NAT UPnP/NAT-PMP startup under Tor privacy mode (%s)",
                TorAnonymityGuard.get_privacy_mode(self.config),
            )

        # OPTIMIZATION: Start network components in parallel (TCP server, UDP tracker, DHT)
        # These components don't need port mapping to complete - they only need external port
        # when announcing (which happens later). Starting them in parallel saves 2-5 seconds.
        network_tasks = []

        # TCP server for incoming peer connections
        async def start_tcp_server() -> None:
            try:
                tor_bind = TorAnonymityGuard.resolve_tcp_bind_interface(
                    self.config,
                    getattr(self.config.network, "listen_interface", None),
                )
                if tor_bind is None:
                    self.logger.info(
                        "Skipping inbound TCP server startup under outbound-only Tor posture"
                    )
                    return
                if (
                    TorAnonymityGuard.is_strict_anonymous(self.config)
                    and tor_bind == "127.0.0.1"
                ):
                    self.config.network.listen_interface = "127.0.0.1"
                if self.config.network.enable_tcp:
                    self.tcp_server = self._make_tcp_server()
                    if self.tcp_server:
                        await self.tcp_server.start()
                        self.logger.info("TCP server started successfully")
                        # Provision v3 .onion service if Tor ControlPort seeding is enabled
                        tor_cfg = getattr(self.config, "tor", None)
                        if (
                            tor_cfg is not None
                            and getattr(tor_cfg, "enabled", False) is True
                            and getattr(tor_cfg, "control_enabled", False) is True
                            and getattr(tor_cfg, "enable_onion_seeding", False) is True
                        ):
                            try:
                                local_port = int(
                                    getattr(self.tcp_server, "port", None)
                                    or self.config.network.listen_port_tcp
                                    or self.config.network.listen_port
                                )
                                ctrl = self.get_tor_controller(create_if_missing=True)
                                await ctrl.add_onion_service(
                                    local_port,
                                    virtual_port=self.config.tor.onion_virtual_port,
                                    private_key_blob=self.config.tor.onion_private_key_blob,
                                    purpose="bittorrent",
                                )
                            except Exception as onion_err:
                                self.logger.warning(
                                    "Failed to provision Tor v3 Onion Service on startup: %s",
                                    onion_err,
                                )
                        # Emit COMPONENT_STARTED event
                        try:
                            from ccbt.utils.events import Event, emit_event

                            await emit_event(
                                Event(
                                    event_type="component_started",
                                    data={
                                        "component_name": "tcp_server",
                                        "status": "running",
                                    },
                                )
                            )
                        except Exception as e:
                            self.logger.debug(
                                "Failed to emit COMPONENT_STARTED event for TCP server: %s",
                                e,
                            )
                    else:
                        self.logger.warning("Failed to create TCP server")
                else:
                    self.logger.debug(
                        "TCP transport disabled, skipping TCP server startup"
                    )
            except Exception:
                # Best-effort: log and continue
                self.logger.warning(
                    "TCP server initialization failed. Incoming peer connections may not work.",
                    exc_info=True,
                )

        network_tasks.append(start_tcp_server())

        # UDP tracker client initialization
        async def start_udp_tracker_client() -> None:
            if not TorAnonymityGuard.allows_udp_trackers(self.config):
                self.udp_tracker_client = None
                self.logger.info(
                    "Skipping UDP tracker client startup under Tor privacy mode (%s)",
                    TorAnonymityGuard.get_privacy_mode(self.config),
                )
                return
            try:
                from ccbt.session.factories import ComponentFactory

                self.udp_tracker_client = ComponentFactory(
                    self
                ).create_udp_tracker_client()
                await self.udp_tracker_client.start()
                self._udp_tracker_client_init_failed = False
                self.logger.info("UDP tracker client initialized successfully")
            except Exception:
                self._udp_tracker_client_init_failed = True
                # Best-effort: log and continue
                self.logger.warning(
                    "UDP tracker client initialization failed. UDP tracker operations may not work.",
                    exc_info=True,
                )

        network_tasks.append(start_udp_tracker_client())

        # DHT client initialization
        async def start_dht_client() -> None:
            if not TorAnonymityGuard.allows_dht(self.config):
                self.dht_client = None
                self.logger.info(
                    "Skipping UDP DHT client startup under Tor privacy mode (%s)",
                    TorAnonymityGuard.get_privacy_mode(self.config),
                )
                return
            if self.config.discovery.enable_dht:
                try:
                    from ccbt.discovery.dht import AsyncDHTClient

                    # Get DHT port from config (default to 6881 if not set)
                    dht_port = self.config.discovery.dht_port
                    # Bind to all interfaces for P2P networking (DHT must accept peer connections)
                    bind_ip = getattr(self.config.network, "bind_ip", "0.0.0.0")  # nosec B104
                    self.dht_client = AsyncDHTClient(
                        bind_ip=bind_ip,
                        bind_port=dht_port,
                    )
                    if self.dht_client:
                        try:
                            await self.dht_client.start()
                        except RuntimeError as bind_err:
                            if "already in use" not in str(
                                bind_err
                            ).lower() and "10048" not in str(bind_err):
                                raise
                            self.logger.warning(
                                "DHT UDP port %d is busy; retrying with ephemeral port",
                                dht_port,
                            )
                            self.dht_client = AsyncDHTClient(
                                bind_ip=bind_ip,
                                bind_port=0,
                            )
                            await self.dht_client.start()
                            dht_port = int(self.dht_client.bind_port)
                        self.logger.info("DHT client started on port %d", dht_port)
                        # Emit COMPONENT_STARTED event
                        try:
                            if self.on_component_started:  # type: ignore[has-type]
                                callback_result = self.on_component_started(
                                    "dht_client",
                                    {"port": dht_port},
                                )
                                if asyncio.iscoroutine(callback_result):
                                    await callback_result
                        except Exception as e:
                            self.logger.debug(
                                "Failed to emit COMPONENT_STARTED event for DHT client: %s",
                                e,
                            )
                except Exception:
                    # Best-effort: log and continue
                    self.logger.warning(
                        "DHT client initialization failed. DHT peer discovery may not work.",
                        exc_info=True,
                    )

        network_tasks.append(start_dht_client())

        # Wait for all network tasks to complete
        await asyncio.gather(*network_tasks, return_exceptions=True)

        sec = self.config.security
        ssl_cfg = sec.ssl
        self.logger.info(
            "Startup security posture: mse_enabled=%s mse_mode=%s mse_dh_bits=%s "
            "mse_plain_fallback=%s | "
            "tracker_tls_enabled=%s tracker_verify=%s | "
            "peer_tls_enabled=%s peer_tls_extension=%s peer_tls_allow_insecure=%s",
            sec.enable_encryption,
            sec.encryption_mode,
            sec.encryption_dh_key_size,
            sec.encryption_allow_plain_fallback,
            ssl_cfg.enable_ssl_trackers,
            ssl_cfg.ssl_verify_certificates,
            ssl_cfg.enable_ssl_peers,
            ssl_cfg.ssl_extension_enabled,
            ssl_cfg.ssl_allow_insecure_peers,
        )

        # Initialize protocol manager
        try:
            from ccbt.protocols.base import ProtocolManager

            if self.protocol_manager is None:
                self.protocol_manager = ProtocolManager()
                self.logger.info("Protocol manager initialized")
        except Exception:
            # Best-effort: log and continue
            self.logger.warning(
                "Protocol manager initialization failed. Protocol support may not work.",
                exc_info=True,
            )

        try:
            # Resolve extension manager deterministically for the session lifecycle.
            extension_manager = self._resolve_extension_manager()
            if extension_manager is not None:
                extension_manager = cast("Any", extension_manager)
                self._ensure_xet_discovery_graph()
                xet_ext = extension_manager.extensions.get("xet")
                if xet_ext is not None:
                    metadata_exchange = XetMetadataExchange(xet_ext)
                    metadata_exchange.set_metadata_provider(
                        lambda info_hash: self._xet_metadata_registry.get(
                            info_hash.hex()
                        )
                    )
                    metadata_exchange.set_piece_requester(
                        self._request_xet_metadata_piece
                    )
                    xet_ext.set_metadata_exchange(metadata_exchange)
                    xet_ext.set_chunk_provider(self._provide_any_xet_chunk)
                    xet_ext.set_version_provider(
                        lambda _peer_id: self._get_any_xet_git_ref()
                    )
                    xet_ext.set_sync_mode_provider(
                        lambda _peer_id: self.config.xet_sync.default_sync_mode
                    )
                    xet_ext.set_bloom_provider(
                        lambda _peer_id: self.xet_bloom_filter.get_peer_bloom()
                        if self.xet_bloom_filter is not None
                        else b""
                    )
                    xet_ext.on_bloom_response = self._on_peer_bloom_response
                    if self.xet_gossip_manager is not None:
                        xet_gossip_manager = self.xet_gossip_manager

                        async def _handle_xet_gossip_message(
                            peer_id: str, messages: dict[str, Any]
                        ) -> Optional[dict[str, Any]]:
                            response = await xet_gossip_manager.handle_gossip_message(
                                peer_id,
                                cast("dict[str, dict[str, Any]]", messages),
                            )
                            return cast("Union[dict[str, Any]]", response)

                        extension_manager._xet_gossip_received = cast(
                            "Any", _handle_xet_gossip_message
                        )
                    xet_ext.set_message_sender(self._send_xet_message)
                    xet_ext.set_update_handler(self._handle_incoming_xet_update)
                else:
                    self.logger.warning(
                        "Extension manager unavailable; skipping XET extension transport hooks."
                    )
            else:
                self.logger.warning(
                    "Extension manager unavailable; skipping XET extension transport hooks."
                )
        except Exception:
            self.logger.warning(
                "Failed to initialize XET extension transport hooks",
                exc_info=True,
            )

        if self.protocol_manager is not None:
            try:
                from ccbt.protocols.base import ProtocolType
                from ccbt.protocols.xet import XetProtocol

                if self.protocol_manager.get_protocol(ProtocolType.XET) is None:
                    xet_protocol = XetProtocol(
                        cas_client=self.xet_cas_client,
                        dht_client=getattr(self, "dht_client", None),
                        tracker_client=getattr(self, "udp_tracker_client", None),
                        pex_manager=self.pex_manager,
                        lpd_client=self.xet_lpd_client,
                        multicast_broadcaster=self.xet_multicast_broadcaster,
                        gossip_manager=self.xet_gossip_manager,
                        flooding_client=self.xet_flooding_client,
                        catalog=self.xet_catalog,
                        bloom_filter=self.xet_bloom_filter,
                    )
                    self.protocol_manager.register_protocol(xet_protocol)
                    await self.protocol_manager.start_protocol(ProtocolType.XET)
                    self.logger.info("XET protocol registered with protocol manager")
            except Exception:
                self.logger.warning(
                    "Failed to register XET protocol with protocol manager",
                    exc_info=True,
                )

            try:
                from ccbt.protocols.base import ProtocolType
                from ccbt.protocols.ipfs import IPFSProtocol

                if self.protocol_manager.get_protocol(ProtocolType.IPFS) is None:
                    ipfs_protocol = IPFSProtocol(
                        session_manager=self,
                        enable_local_fallback=True,
                    )
                    ipfs_protocol.configure_from_config(self.config)
                    ipfs_protocol.activate_embedded()
                    self.protocol_manager.register_protocol(ipfs_protocol)
                    self.logger.info("IPFS protocol registered with protocol manager")
            except Exception:
                self.logger.warning(
                    "Failed to register IPFS protocol with protocol manager",
                    exc_info=True,
                )

        # Initialize queue manager if enabled
        if self.config.queue.auto_manage_queue:
            try:
                from ccbt.queue.manager import TorrentQueueManager

                self.queue_manager = TorrentQueueManager(self, self.config.queue)
                await self.queue_manager.start()
                self.logger.info("Queue manager started")
            except Exception:
                # Best-effort: log and continue
                self.logger.warning(
                    "Queue manager initialization failed. Queue management may not work.",
                    exc_info=True,
                )

        # Start periodic scrape loop if auto-scrape enabled
        if self.config.discovery.tracker_auto_scrape:
            try:
                self.scrape_task = self._task_supervisor.create_task(
                    self.scrape_manager.start_periodic_loop(),
                    name="periodic_scrape_loop",
                )
                self.logger.info("Periodic scrape loop started")
            except Exception:
                self.logger.warning(
                    "Failed to start periodic scrape loop",
                    exc_info=True,
                )

        # Initialize metrics if enabled
        if self.config.observability.enable_metrics:
            try:
                self.metrics = Metrics()
                self.logger.info("Metrics initialized")
            except Exception:
                self.logger.warning(
                    "Failed to initialize metrics",
                    exc_info=True,
                )
                self.metrics = None
        else:
            self.metrics = None

        # Start background tasks (cleanup and metrics)
        try:
            self._cleanup_task = self._task_supervisor.create_task(
                self.background_tasks.cleanup_loop(),
                name="manager_cleanup_loop",
            )
            self.logger.info("Manager cleanup loop started")
        except Exception:
            self.logger.warning(
                "Failed to start manager cleanup loop",
                exc_info=True,
            )

        try:
            self._metrics_task = self._task_supervisor.create_task(
                self.background_tasks.metrics_loop(),
                name="manager_metrics_loop",
            )
            self.logger.info("Manager metrics loop started")
        except Exception:
            self.logger.warning(
                "Failed to start manager metrics loop",
                exc_info=True,
            )

        self._session_started = True
        self.logger.info("Async session manager started")

    def is_shutting_down(self) -> bool:
        """Return True while session manager shutdown is in progress."""
        return self._manager_shutting_down

    def begin_shutdown_quiesce(self) -> None:
        """Request an early quiesce pass across all torrent sessions.

        This can be called before full stop() to reduce noisy background activity
        while daemon-level shutdown bookkeeping (for example state save) runs.
        """
        self._manager_shutting_down = True
        # Best-effort snapshot without awaiting the manager lock from a sync API.
        torrent_items = list(self.torrents.items())
        for _info_hash, session in torrent_items:
            with contextlib.suppress(Exception):
                if hasattr(session, "begin_shutdown_quiesce"):
                    maybe_coro = session.begin_shutdown_quiesce()
                    if asyncio.iscoroutine(maybe_coro):
                        with contextlib.suppress(RuntimeError):
                            asyncio.get_running_loop().create_task(maybe_coro)

    async def begin_shutdown_quiesce_async(self) -> None:
        """Await early quiesce for every torrent session (daemon shutdown path)."""
        self._manager_shutting_down = True
        torrent_items: list[tuple[bytes, Any]] = []
        if await self._acquire_lock(2.0):
            try:
                torrent_items = list(self.torrents.items())
            finally:
                self._release_lock()
        else:
            torrent_items = list(self.torrents.items())

        quiesce_tasks: list[asyncio.Task[Any]] = []
        for _info_hash, session in torrent_items:
            with contextlib.suppress(Exception):
                if hasattr(session, "begin_shutdown_quiesce"):
                    maybe_coro = session.begin_shutdown_quiesce()
                    if asyncio.iscoroutine(maybe_coro):
                        quiesce_tasks.append(asyncio.create_task(maybe_coro))
        if quiesce_tasks:
            with contextlib.suppress(asyncio.TimeoutError, Exception):
                await asyncio.wait_for(
                    asyncio.gather(*quiesce_tasks, return_exceptions=True),
                    timeout=5.0,
                )

        if self.udp_tracker_client is not None:
            with contextlib.suppress(Exception):
                abort = getattr(self.udp_tracker_client, "abort_during_shutdown", None)
                if callable(abort):
                    abort()

    async def stop_inbound_listeners(self) -> None:
        """Stop accepting new inbound peer connections immediately.

        Called early during daemon shutdown so the listen socket closes before
        long-running checkpoint/state-save work keeps the event loop busy.
        """
        if self.tcp_server:
            with contextlib.suppress(Exception):
                await self.tcp_server.stop()
                self.logger.info("Inbound TCP listener stopped during shutdown quiesce")

    async def stop(self) -> None:
        """Stop the async session manager and all components."""
        self._manager_shutting_down = True
        try:
            tor_ctrl = getattr(self, "_tor_controller", None)
            if tor_ctrl is not None:
                with contextlib.suppress(Exception):
                    await tor_ctrl.close()
                self._tor_controller = None

            # Stop background tasks first (in correct order)
            if self._cleanup_task:
                try:
                    if not self._cleanup_task.done():
                        self._cleanup_task.cancel()
                        with contextlib.suppress(
                            asyncio.CancelledError, asyncio.TimeoutError
                        ):
                            await asyncio.wait_for(self._cleanup_task, timeout=2.0)
                    self.logger.info("Manager cleanup loop stopped")
                except Exception:
                    self.logger.warning(
                        "Error stopping manager cleanup loop", exc_info=True
                    )

            if self._metrics_task:
                try:
                    if not self._metrics_task.done():
                        self._metrics_task.cancel()
                        with contextlib.suppress(
                            asyncio.CancelledError, asyncio.TimeoutError
                        ):
                            await asyncio.wait_for(self._metrics_task, timeout=2.0)
                    self.logger.info("Manager metrics loop stopped")
                except Exception:
                    self.logger.warning(
                        "Error stopping manager metrics loop", exc_info=True
                    )

            # Stop periodic scrape loop
            if self.scrape_task:
                try:
                    if not self.scrape_task.done():
                        self.scrape_task.cancel()
                        with contextlib.suppress(
                            asyncio.CancelledError, asyncio.TimeoutError
                        ):
                            await asyncio.wait_for(self.scrape_task, timeout=2.0)
                    self.logger.info("Periodic scrape loop stopped")
                except Exception:
                    self.logger.warning(
                        "Error stopping periodic scrape loop", exc_info=True
                    )

            self._task_supervisor.cancel_all()
            with contextlib.suppress(Exception):
                await self._task_supervisor.wait_all_cancelled(timeout=5.0)

            # Stop queue manager if enabled
            if self.queue_manager:
                try:
                    await self.queue_manager.stop()
                    self.logger.info("Queue manager stopped")
                except Exception:
                    self.logger.warning("Error stopping queue manager", exc_info=True)

            try:
                await self.media_stream_manager.stop_all_streams()
            except Exception:
                self.logger.warning("Error stopping media streams", exc_info=True)

            # Stop all XET folder runtimes
            async with self._xet_folders_lock:
                for runtime in list(self.xet_folders.values()):
                    if isinstance(runtime, XetFolderRuntime):
                        with contextlib.suppress(Exception):
                            await runtime.stop()

            # Stop inbound peer listener before draining torrent sessions
            if self.tcp_server:
                try:
                    await self.tcp_server.stop()
                    self.logger.info("TCP server stopped")
                except Exception:
                    self.logger.warning("Error stopping TCP server", exc_info=True)

            torrent_items: list[tuple[bytes, Any]] = []
            async with self.lock:
                torrent_items = list(self.torrents.items())

            # Pre-quiesce all sessions first so recovery/discovery loops stop quickly
            # before the heavier per-session stop path starts.
            for _info_hash, session in torrent_items:
                with contextlib.suppress(Exception):
                    if hasattr(session, "begin_shutdown_quiesce"):
                        maybe_coro = session.begin_shutdown_quiesce()
                        if asyncio.iscoroutine(maybe_coro):
                            await maybe_coro

            per_session_stop_timeout_s = 12.0
            for info_hash, session in torrent_items:
                try:
                    await asyncio.wait_for(
                        session.stop(),
                        timeout=per_session_stop_timeout_s,
                    )
                except asyncio.TimeoutError:
                    self.logger.warning(
                        "Timeout stopping torrent session %s after %.1fs",
                        info_hash.hex()[:12],
                        per_session_stop_timeout_s,
                    )
                except Exception:
                    self.logger.warning(
                        "Error stopping torrent session %s",
                        info_hash.hex()[:12],
                        exc_info=True,
                    )

            # Stop DHT client
            if self.dht_client:
                try:
                    await self.dht_client.stop()
                except Exception:
                    self.logger.warning("Error stopping DHT client", exc_info=True)

            # Stop UDP tracker client (process-wide singleton)
            if self.udp_tracker_client:
                try:
                    from ccbt.discovery.tracker_udp_client import (
                        shutdown_udp_tracker_client,
                    )

                    await shutdown_udp_tracker_client()
                    self.udp_tracker_client = None
                    self.logger.info("UDP tracker client stopped")
                except Exception:
                    self.logger.warning(
                        "Error stopping UDP tracker client", exc_info=True
                    )

            # Stop protocol manager (unregister all protocols)
            if self.protocol_manager:
                try:
                    # Unregister all protocols
                    for protocol_type in list(self.protocol_manager.protocols.keys()):
                        try:
                            protocol = self.protocol_manager.protocols[protocol_type]
                            if hasattr(protocol, "stop"):
                                await protocol.stop()
                            await self.protocol_manager.unregister_protocol(
                                protocol_type
                            )
                        except Exception:
                            self.logger.warning(
                                "Error stopping protocol %s",
                                protocol_type,
                                exc_info=True,
                            )
                    self.logger.info("Protocol manager stopped")
                except Exception:
                    self.logger.warning(
                        "Error stopping protocol manager", exc_info=True
                    )

            # Stop NAT manager
            if self.nat_manager:
                try:
                    await self.nat_manager.stop()
                except Exception:
                    self.logger.warning("Error stopping NAT manager", exc_info=True)

            # Clear metrics reference
            self.metrics = None

            self._session_started = False
            self.logger.info("Async session manager stopped")
        finally:
            self._manager_shutting_down = False

    async def start_web_interface(
        self, host: str = "127.0.0.1", port: int = 9090
    ) -> None:
        """Start web interface (IPC server) for this session manager.

        Args:
            host: Host to bind to (default: 127.0.0.1)
            port: Port to bind to (default: 9090)

        """
        # Ensure session manager is started
        # Check if already started by looking for initialized components
        if self.dht_client is None and self.tcp_server is None:
            await self.start()

        # Get API key from config or generate a default one for local use
        api_key = (
            getattr(self.config.daemon, "api_key", None)
            if hasattr(self.config, "daemon") and self.config.daemon
            else None
        )
        if not api_key:
            # Generate a simple API key for local web interface
            import secrets

            api_key = secrets.token_urlsafe(32)

        # Create and start IPC server
        from ccbt.daemon.ipc_server import IPCServer

        self.ipc_server = IPCServer(
            session_manager=self,
            api_key=api_key,
            host=host,
            port=port,
            websocket_enabled=True,
        )
        await self.ipc_server.start()
        self.logger.info("Web interface started on http://%s:%d", host, port)

        # Keep running until stopped
        try:
            # Wait indefinitely (server runs in background)
            while True:
                await asyncio.sleep(1)
        except KeyboardInterrupt:
            self.logger.info("Web interface stopped by user")
            if self.ipc_server:
                await self.ipc_server.stop()

    async def add_torrent(
        self,
        torrent_path: Union[str, dict[str, Any]],
        output_dir: Optional[str] = None,
        resume: bool = False,
    ) -> str:
        """Add a torrent file or torrent data dictionary.

        Args:
            torrent_path: Path to torrent file or torrent data dictionary
            output_dir: Optional output directory override
            resume: Whether to resume from checkpoint if available

        Returns:
            Info hash as hex string

        """
        # Parse torrent file or use provided data
        if isinstance(torrent_path, dict):
            torrent_data = torrent_path
            # When dict has is_magnet but no magnet_info, set it so BEP 53 can apply after metadata
            if (
                isinstance(torrent_data, dict)
                and torrent_data.get("is_magnet")
                and not torrent_data.get("magnet_info")
            ):
                from ccbt.core.magnet import magnet_info_from_minimal_torrent_data

                try:
                    torrent_data["magnet_info"] = magnet_info_from_minimal_torrent_data(
                        torrent_data
                    )
                except (ValueError, KeyError) as e:
                    self.logger.debug(
                        "Could not build magnet_info from minimal torrent_data: %s",
                        e,
                    )
        else:
            # Resolve parser factory in a way that supports both session-level and core-level
            # monkeypatches used by tests.
            from ccbt.core import torrent as torrent_module

            parser_factory = TorrentParser
            if parser_factory is _TorrentParser:
                parser_factory = torrent_module.TorrentParser

            parser = parser_factory()  # type: ignore[misc]
            torrent_data = parser.parse(torrent_path)

        # Keep the parser failure semantics for non-started managers when no trackers
        # are available. This allows tests that patch the parser with minimal payloads
        # to continue validating parser behavior.
        if (
            not self._session_started
            and isinstance(torrent_data, dict)
            and not torrent_data.get("is_magnet")
        ):
            announce = torrent_data.get("announce")
            announce_list = torrent_data.get("announce_list")
            has_tracker = bool(
                (announce and isinstance(announce, str) and announce.strip())
                or (
                    announce_list
                    and isinstance(announce_list, list)
                    and any(
                        (isinstance(tier, str) and tier.strip())
                        or (
                            isinstance(tier, list)
                            and any(
                                isinstance(url, str) and url.strip() for url in tier
                            )
                        )
                        for tier in announce_list
                    )
                )
            )
            if not has_tracker:
                self.logger.error(
                    "Cannot add torrent for '%s': No announce URL in torrent data. "
                    "Torrent must have at least one tracker URL to connect to peers.",
                    torrent_data.get("name", "unknown"),
                )
                no_announce_msg = (
                    "Cannot start torrent: no announce URL in torrent data"
                )
                raise ValueError(no_announce_msg)
        if not isinstance(torrent_data, dict):
            if hasattr(torrent_data, "model_dump"):
                torrent_data = torrent_data.model_dump()  # type: ignore[call-arg]
            elif hasattr(torrent_data, "__dict__"):
                torrent_data = {
                    key: value
                    for key, value in torrent_data.__dict__.items()
                    if not key.startswith("_")
                }
        torrent_data = cast("dict[str, Any]", torrent_data)

        # Get info hash - handle both dict and model objects
        info_hash = torrent_data.get("info_hash")  # type: ignore[union-attr]
        if info_hash is None:
            error_msg = "Missing info_hash"
            raise ValueError(error_msg)  # Specific error for debugging

        if isinstance(info_hash, str):
            info_hash = bytes.fromhex(info_hash)
        canonical_ih = self._normalize_info_hash_registry_key(info_hash)
        if canonical_ih != info_hash and isinstance(torrent_data, dict):
            torrent_data["info_hash"] = canonical_ih

        # Check if already exists
        async with self.lock:
            if canonical_ih in self.torrents:
                error_msg = f"Torrent already exists: {canonical_ih.hex()}"
                self.logger.warning(error_msg)
                raise ValueError(error_msg)

            # Create session
            session_output_dir = output_dir or self.output_dir
            session = AsyncTorrentSession(torrent_data, session_output_dir, self)
            if isinstance(torrent_path, str):
                session.torrent_file_path = torrent_path
            else:
                source_path = torrent_data.get("torrent_file_path")
                if isinstance(source_path, str):
                    session.torrent_file_path = source_path
            self.torrents[canonical_ih] = session

        # Add to private_torrents set if torrent is private (BEP 27)
        if session.is_private:
            self.private_torrents.add(canonical_ih)

        # Get torrent name for callback
        if isinstance(torrent_data, dict):
            torrent_name = torrent_data.get("name", "Unknown")
        else:
            torrent_name = getattr(torrent_data, "name", "Unknown")

        # Invoke callback if set
        if self.on_torrent_added:
            try:
                if asyncio.iscoroutinefunction(self.on_torrent_added):
                    await self.on_torrent_added(canonical_ih, torrent_name)
                else:
                    self.on_torrent_added(canonical_ih, torrent_name)
            except Exception:
                self.logger.exception("Error in on_torrent_added callback")

        # Start session in background
        await self.torrent_addition_handler.add_torrent_background(
            session, canonical_ih, resume
        )

        # Trigger auto-scrape if enabled
        if self.config.discovery.tracker_auto_scrape:
            self._task_supervisor.create_task(
                self._auto_scrape_torrent(canonical_ih.hex()),
                name=f"auto_scrape:{canonical_ih.hex()[:12]}",
            )

        return canonical_ih.hex()

    async def add_magnet(
        self,
        magnet_uri: str,
        output_dir: Optional[str] = None,
        resume: bool = False,
    ) -> str:
        """Add a magnet link.

        Args:
            magnet_uri: Magnet URI string
            output_dir: Optional output directory override
            resume: Whether to resume from checkpoint if available

        Returns:
            Info hash as hex string

        """
        # Parse magnet URI (I/O-free); registry insertion stays under self.lock below.
        magnet_info = parse_magnet(magnet_uri)
        canonical_ih = self._normalize_info_hash_registry_key(magnet_info.info_hash)
        if canonical_ih != magnet_info.info_hash:
            magnet_info = replace(magnet_info, info_hash=canonical_ih)
        self.logger.warning(
            "Added magnet %s; download will start after metadata resolution if needed",
            canonical_ih.hex(),
        )

        initial_trackers = list(magnet_info.trackers or [])
        if resume and self.config.disk.checkpoint_enabled:
            try:
                checkpoint = await self.checkpoint_manager.load_checkpoint(canonical_ih)
                if checkpoint:
                    initial_trackers = resolve_trackers_from_sources(
                        magnet_trackers=initial_trackers,
                        checkpoint_announce_urls=list(
                            getattr(checkpoint, "announce_urls", None) or []
                        ),
                        checkpoint_magnet_uri=getattr(checkpoint, "magnet_uri", None),
                        supplement_defaults=True,
                    )
            except Exception as exc:
                self.logger.debug(
                    "Checkpoint tracker preload failed for %s: %s",
                    canonical_ih.hex()[:12],
                    exc,
                )

        async with self.lock:
            if canonical_ih in self.torrents:
                error_msg = f"Torrent already exists: {canonical_ih.hex()}"
                self.logger.warning(error_msg)
                raise ValueError(error_msg)

            torrent_data = build_minimal_torrent_data(
                canonical_ih,
                magnet_info.display_name or "Unknown",
                initial_trackers,
                magnet_info.web_seeds or [],
            )
            announce_urls = collect_announce_urls_from_torrent_data(torrent_data)
            magnet_uri = enrich_magnet_uri_with_trackers(magnet_uri, announce_urls)
            torrent_data["magnet_uri"] = magnet_uri
            torrent_data["magnet_info"] = magnet_info

            session_output_dir = output_dir or self.output_dir
            session = AsyncTorrentSession(torrent_data, session_output_dir, self)
            session.magnet_uri = magnet_uri
            self.torrents[canonical_ih] = session

        torrent_name = magnet_info.display_name or "Unknown"

        # Invoke callback if set
        if self.on_torrent_added:
            try:
                if asyncio.iscoroutinefunction(self.on_torrent_added):
                    await self.on_torrent_added(canonical_ih, torrent_name)
                else:
                    self.on_torrent_added(canonical_ih, torrent_name)
            except Exception:
                self.logger.exception("Error in on_torrent_added callback")

        # Start session in background (will handle magnet metadata fetch)
        await self.torrent_addition_handler.add_torrent_background(
            session, canonical_ih, resume
        )

        # Trigger auto-scrape if enabled
        if self.config.discovery.tracker_auto_scrape:
            self._task_supervisor.create_task(
                self._auto_scrape_torrent(canonical_ih.hex()),
                name=f"auto_scrape:{canonical_ih.hex()[:12]}",
            )

        return canonical_ih.hex()

    async def cleanup_completed_checkpoints(self) -> int:
        """Clean up checkpoints for completed downloads.

        Returns:
            Number of checkpoints cleaned up

        """
        return await self.checkpoint_ops.cleanup_completed()

    async def force_scrape(self, info_hash_hex: str) -> bool:
        """Force tracker scrape for a torrent.

        Args:
            info_hash_hex: Info hash in hex format (40 characters)

        Returns:
            True if scrape was successful, False otherwise

        """
        return await self.scrape_manager.force_scrape(info_hash_hex)

    async def get_scrape_result(self, info_hash_hex: str) -> Optional[Any]:
        """Get cached scrape result for a torrent.

        Args:
            info_hash_hex: Info hash in hex format (40 characters)

        Returns:
            ScrapeResult if cached, None otherwise

        """
        return await self.scrape_manager.get_cached_result(info_hash_hex)

    def _is_scrape_stale(self, scrape_result: Any) -> bool:
        """Check if scrape result is stale based on interval.

        Args:
            scrape_result: Cached scrape result (ScrapeResult)

        Returns:
            True if scrape is stale and should be refreshed

        """
        return self.scrape_manager.is_stale(scrape_result)

    async def _auto_scrape_torrent(self, info_hash_hex: str) -> None:
        """Auto-scrape a torrent after adding (background task).

        Args:
            info_hash_hex: Info hash in hex format

        """
        try:
            # Defer auto-scrape so cold-start UDP announces are not racing scrape connects.
            await asyncio.sleep(45.0)
            if self.is_shutting_down():
                return

            # Perform scrape using session manager's force_scrape method
            # This allows tests to mock force_scrape on the session manager
            await self.force_scrape(info_hash_hex)

            self.logger.debug("Auto-scrape completed for %s", info_hash_hex)
        except Exception:
            self.logger.debug("Auto-scrape failed for %s", info_hash_hex, exc_info=True)

    def parse_magnet_link(self, magnet_uri: str) -> Optional[dict[str, Any]]:
        """Parse magnet link and return torrent data.

        Args:
            magnet_uri: Magnet URI string

        Returns:
            Dictionary with minimal torrent data or None if parsing fails

        """
        from ccbt.session.torrent_utils import parse_magnet_link as parse_magnet

        return parse_magnet(magnet_uri, logger=self.logger)

    async def set_rate_limits(
        self, info_hash_hex: str, download_kib: int, upload_kib: int
    ) -> bool:
        """Set per-torrent rate limits.

        Args:
            info_hash_hex: Info hash in hex format
            download_kib: Download limit in KiB/s (0 = unlimited, negative values rejected)
            upload_kib: Upload limit in KiB/s (0 = unlimited, negative values rejected)

        Returns:
            True if limits were set, False if torrent not found or invalid values

        """
        # Reject negative values
        if download_kib < 0 or upload_kib < 0:
            self.logger.warning(
                "Rate limits must be non-negative: download_kib=%d, upload_kib=%d",
                download_kib,
                upload_kib,
            )
            return False

        try:
            info_hash = bytes.fromhex(info_hash_hex)
        except ValueError:
            self.logger.debug("Invalid info_hash format: %s", info_hash_hex)
            return False

        with contextlib.suppress(Exception):
            await self.media_stream_manager.stop_stream_for_torrent(info_hash_hex)

        effective_upload_kib = self._resolve_peer_upload_limit(upload_kib)
        session: Optional[AsyncTorrentSession] = None
        async with self.lock:
            session = self.torrents.get(info_hash)
            if not session:
                self.logger.debug("Torrent not found: %s", info_hash_hex)
                return False

            if download_kib == 0 and upload_kib == 0:
                # Remove entry if both limits are zero (treat as unlimited)
                self._per_torrent_limits.pop(info_hash, None)
            else:
                # Store limits for reporting (use both key formats for compatibility)
                self._per_torrent_limits[info_hash] = {  # type: ignore[assignment]
                    "download_kib": download_kib,
                    "upload_kib": upload_kib,
                    "down_kib": download_kib,  # Compatibility key
                    "up_kib": upload_kib,  # Compatibility key
                }

        # Apply the upload cap to the active peer manager.
        # If upload_kib is zero, inherit global upload limit if configured.
        if session:
            await self._apply_torrent_upload_limit(session, effective_upload_kib)

        return True

    def get_per_torrent_limits(self, info_hash: bytes) -> Optional[dict[str, int]]:
        """Get per-torrent rate limits (public API).

        Args:
            info_hash: Torrent info hash as bytes

        Returns:
            Dictionary with rate limits (download_kib, upload_kib) or None if not set

        """
        return self._per_torrent_limits.get(info_hash)

    async def global_set_rate_limits(self, download_kib: int, upload_kib: int) -> bool:
        """Set global rate limits.

        Args:
            download_kib: Global download limit in KiB/s (0 = unlimited)
            upload_kib: Global upload limit in KiB/s (0 = unlimited)

        Returns:
            True if limits were set

        """
        # Update config
        self.config.limits.global_down_kib = download_kib
        self.config.limits.global_up_kib = upload_kib

        self.logger.info(
            "Global rate limits updated: down=%d KiB/s, up=%d KiB/s",
            download_kib,
            upload_kib,
        )

        # Apply effective global upload cap to currently active torrents.
        async with self.lock:
            torrent_items = list(self.torrents.items())

        for info_hash, session in torrent_items:
            explicit_upload = self._per_torrent_limits.get(info_hash, {}).get(
                "upload_kib"
            )
            effective_upload_kib = self._resolve_peer_upload_limit(
                int(explicit_upload) if explicit_upload is not None else None
            )
            await self._apply_torrent_upload_limit(
                session, effective_upload_kib, info_hash_hex=info_hash.hex()
            )

        return True

    def _resolve_peer_upload_limit(self, explicit_upload_kib: Optional[int]) -> int:
        """Resolve the upload limit to apply for peer manager upload throttling."""
        try:
            global_upload = int(self.config.limits.global_up_kib)
        except (TypeError, ValueError, AttributeError):
            global_upload = 0

        # 0/None means no explicit per-torrent cap (delegate to global cap).
        if explicit_upload_kib is None or explicit_upload_kib <= 0:
            return max(global_upload, 0)
        if global_upload > 0:
            return min(explicit_upload_kib, global_upload)
        return explicit_upload_kib

    async def _apply_torrent_upload_limit(
        self,
        session: AsyncTorrentSession,
        upload_kib: int,
        info_hash_hex: Optional[str] = None,
    ) -> None:
        """Apply upload cap to a torrent session's peer manager."""
        peer_manager = getattr(session, "peer_manager", None)
        if peer_manager is None:
            peer_manager = getattr(
                getattr(session, "download_manager", None),
                "peer_manager",
                None,
            )

        if not peer_manager:
            return

        set_limit = getattr(peer_manager, "set_all_peers_rate_limit", None)
        if not callable(set_limit):
            return

        label = info_hash_hex
        if label is None:
            label = (
                session.info.info_hash.hex()
                if hasattr(session, "info") and hasattr(session.info, "info_hash")
                else None
            )

        try:
            await set_limit(int(upload_kib))
        except Exception:
            self.logger.debug(
                "Failed to apply upload rate limit=%d KiB/s for torrent=%s",
                upload_kib,
                label,
                exc_info=True,
            )

    async def get_peers_for_torrent(self, info_hash_hex: str) -> list[dict[str, Any]]:
        """Get list of connected peers for a torrent.

        Args:
            info_hash_hex: Info hash in hex format

        Returns:
            List of peer dictionaries with ip, port, and status

        """
        try:
            info_hash = bytes.fromhex(info_hash_hex)
        except ValueError:
            self.logger.debug("Invalid info_hash format: %s", info_hash_hex)
            return []

        async with self.lock:
            session = self.torrents.get(info_hash)
            if not session:
                self.logger.debug("Torrent not found: %s", info_hash_hex)
                return []

            peer_manager = AsyncSessionManager._resolve_torrent_peer_manager(session)
            if peer_manager is not None:
                peers: list[dict[str, Any]] = []
                get_active = getattr(peer_manager, "get_active_peers", None)
                if callable(get_active):
                    for conn in get_active():
                        peer_info = getattr(conn, "peer_info", None)
                        if peer_info is None:
                            continue
                        stats = getattr(conn, "stats", None)
                        state = getattr(conn, "state", None)
                        peers.append(
                            {
                                "ip": peer_info.ip,
                                "port": peer_info.port,
                                "client": getattr(peer_info, "client", "Unknown"),
                                "uploaded": getattr(stats, "bytes_uploaded", 0)
                                if stats
                                else 0,
                                "downloaded": getattr(stats, "bytes_downloaded", 0)
                                if stats
                                else 0,
                                "left": getattr(peer_info, "left", 0),
                                "state": getattr(state, "value", state) or "unknown",
                                "download_rate": float(
                                    getattr(stats, "download_rate", 0.0) or 0.0
                                )
                                if stats
                                else 0.0,
                                "upload_rate": float(
                                    getattr(stats, "upload_rate", 0.0) or 0.0
                                )
                                if stats
                                else 0.0,
                                "choked": bool(getattr(conn, "peer_choking", False)),
                            }
                        )
                if peers:
                    return peers
                get_peers = getattr(peer_manager, "get_peers", None)
                if callable(get_peers):
                    return [
                        {
                            "ip": peer.ip,
                            "port": peer.port,
                            "client": getattr(peer, "client", "Unknown"),
                            "uploaded": getattr(peer, "uploaded", 0),
                            "downloaded": getattr(peer, "downloaded", 0),
                            "left": getattr(peer, "left", 0),
                            "state": getattr(peer, "state", "unknown"),
                        }
                        for peer in get_peers()
                    ]

        return []

    async def force_announce(self, info_hash_hex: str) -> bool:
        """Force immediate tracker announce for a torrent.

        Args:
            info_hash_hex: Info hash in hex format

        Returns:
            True if announce was triggered, False if torrent not found

        """
        try:
            info_hash = bytes.fromhex(info_hash_hex)
        except ValueError:
            self.logger.debug("Invalid info_hash format: %s", info_hash_hex)
            return False

        # Snapshot the session under the lock, announce outside it: the
        # announce is a multi-tracker network round and previously held
        # the session-manager lock for its whole duration, causing 2s
        # _acquire_lock timeouts on /api/v1/ui/snapshot during stalls.
        async with self.lock:
            session = self.torrents.get(info_hash)
        if not session:
            self.logger.debug("Torrent not found: %s", info_hash_hex)
            return False

        # Trigger immediate announce
        if hasattr(session, "tracker") and session.tracker:
            try:
                # Get torrent_data for announce
                # Use _normalized_td if available, otherwise normalize torrent_data
                if hasattr(session, "_normalized_td"):
                    normalized_td = session._normalized_td
                elif hasattr(session, "torrent_data"):
                    # Normalize torrent_data on the fly
                    if isinstance(session.torrent_data, dict):
                        normalized_td = session.torrent_data
                    else:
                        # Convert model to dict
                        normalized_td = {
                            "info_hash": getattr(
                                session.torrent_data, "info_hash", None
                            ),
                            "name": getattr(session.torrent_data, "name", ""),
                            "announce": getattr(session.torrent_data, "announce", ""),
                        }
                else:
                    # Fallback: create minimal dict from info
                    normalized_td = {
                        "info_hash": getattr(session.info, "info_hash", info_hash),
                        "name": getattr(session.info, "name", ""),
                        "announce": "",
                    }

                # Try to use AnnounceController if we have all required attributes
                # Otherwise, call tracker.announce() directly (for tests/mocks)
                has_all_attrs = all(
                    hasattr(session, attr)
                    for attr in [
                        "config",
                        "output_dir",
                        "info",
                        "logger",
                        "piece_manager",
                        "checkpoint_manager",
                        "download_manager",
                    ]
                )

                if has_all_attrs:
                    ctx = SessionContext(
                        config=session.config,
                        torrent_data=normalized_td,
                        output_dir=session.output_dir,
                        info=session.info,
                        session_manager=self,
                        logger=session.logger,
                        piece_manager=session.piece_manager,
                        peer_manager=getattr(session, "peer_manager", None),
                        tracker=session.tracker,
                        dht_client=self.dht_client,
                        checkpoint_manager=session.checkpoint_manager,
                        download_manager=session.download_manager,
                        file_selection_manager=getattr(
                            session, "file_selection_manager", None
                        ),
                    )
                    announce_controller = AnnounceController(
                        ctx, cast("TrackerClientProtocol", session.tracker)
                    )  # type: ignore[arg-type]
                    await announce_controller.announce_initial()
                # For mock sessions or when attributes are missing, call tracker.announce() directly
                elif asyncio.iscoroutinefunction(session.tracker.announce):
                    await session.tracker.announce(normalized_td)
                else:
                    session.tracker.announce(normalized_td)
                return True
            except Exception:
                self.logger.exception("Error forcing announce for %s", info_hash_hex)
                return False

        return False

    async def export_session_state(self, path: Union[Path, str]) -> None:
        """Export session state to JSON file.

        Args:
            path: Path to output JSON file

        """
        import json

        path = Path(path)

        # Collect session state
        state = {
            "torrents": [],
            "global_limits": {
                "download_kib": self.config.limits.global_down_kib,
                "upload_kib": self.config.limits.global_up_kib,
            },
            "config": {
                "network": {
                    "port": self.config.network.listen_port,
                },
            },
        }

        async with self.lock:
            for info_hash, session in self.torrents.items():
                # Get peers count safely (may fail if peer_service is not initialized)
                peers_count = 0
                try:
                    # Note: Add timeout to prevent hanging in tests or when peer_service is slow
                    peers = await asyncio.wait_for(
                        self.get_peers_for_torrent(info_hash.hex()),
                        timeout=5.0,
                    )
                    peers_count = len(peers) if peers else 0
                except (Exception, asyncio.TimeoutError):
                    # If get_peers_for_torrent fails (e.g., peer_service not initialized) or times out, use 0
                    peers_count = 0

                torrent_state = {
                    "info_hash": info_hash.hex(),
                    "name": getattr(session.info, "name", "Unknown")
                    if hasattr(session, "info")
                    else "Unknown",
                    "status": getattr(session, "state", "unknown"),
                    "progress": getattr(session, "progress", 0.0),
                    "downloaded": getattr(session, "downloaded", 0),
                    "uploaded": getattr(session, "uploaded", 0),
                    "peers": peers_count,
                }
                state["torrents"].append(torrent_state)  # type: ignore[union-attr]

        # Write to file
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w") as f:
            json.dump(state, f, indent=2)

        self.logger.info("Session state exported to %s", path)

    async def import_session_state(self, path: Union[Path, str]) -> dict[str, Any]:
        """Import session state from JSON file.

        Args:
            path: Path to input JSON file

        Returns:
            Dictionary containing imported session state

        Raises:
            FileNotFoundError: If the file does not exist
            json.JSONDecodeError: If the JSON is malformed

        """
        import json

        path = Path(path)
        if not path.exists():
            error_msg = f"Session state file not found: {path}"
            raise FileNotFoundError(error_msg)  # Detailed path for debugging

        # Read and parse JSON file
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)

        self.logger.info("Session state imported from %s", path)
        return data

    @property
    def peers(self) -> list[Any]:
        """Get all connected peers from all torrents.

        Returns:
            List of peer objects from all active torrents

        """
        if self.peer_service is None:
            return [
                peer
                for session in self.torrents.values()
                if getattr(session, "peer_manager", None) is not None
                for peer in self._session_peers_from_manager(session)
                if peer is not None
            ]
        try:
            peers = self.peer_service.peers
        except Exception:
            self.logger.debug("Failed to read peers from peer_service", exc_info=True)
            return []

        peer_entries = peers.values() if isinstance(peers, dict) else peers
        if peer_entries is None:
            return []

        normalized_peers: list[Any] = []
        for peer_conn in peer_entries:
            peer_info = getattr(peer_conn, "peer_info", None)
            if peer_info is None:
                continue
            peer_id = getattr(peer_info, "peer_id", None)
            normalized_peers.append(
                {
                    "ip": getattr(peer_info, "ip", None),
                    "port": getattr(peer_info, "port", None),
                    "peer_id": peer_id.hex()
                    if isinstance(peer_id, (bytes, bytearray))
                    else peer_id,
                    "bytes_sent": getattr(peer_conn, "bytes_sent", 0),
                    "bytes_received": getattr(peer_conn, "bytes_received", 0),
                    "pieces_downloaded": getattr(peer_conn, "pieces_downloaded", 0),
                    "pieces_uploaded": getattr(peer_conn, "pieces_uploaded", 0),
                    "connection_quality": getattr(peer_conn, "connection_quality", 0.0),
                    "connected_at": getattr(peer_conn, "connected_at", 0.0),
                    "last_activity": getattr(peer_conn, "last_activity", 0.0),
                }
            )
        return normalized_peers

    def _session_peers_from_manager(self, session: Any) -> list[Any]:
        """Get peers list from a torrent session's peer manager."""
        try:
            peers = session.peer_manager.get_peers()  # type: ignore[union-attr]
            return list(peers or [])
        except Exception:
            return []

    @property
    def dht(self) -> Optional[Any]:
        """Get DHT client for status display compatibility.

        Returns:
            DHT client instance or None

        """
        return self.dht_client

    async def remove(self, info_hash_hex: str) -> bool:
        """Remove a torrent from the session manager.

        Args:
            info_hash_hex: Info hash in hex format

        Returns:
            True if torrent was removed, False if not found

        """
        try:
            info_hash = bytes.fromhex(info_hash_hex)
        except ValueError:
            self.logger.debug("Invalid info_hash format: %s", info_hash_hex)
            return False

        # Pop the session under the lock, then stop it outside the lock:
        # session.stop() awaits tracker/DHT shutdown and previously held
        # the session-manager lock for its whole duration, stalling
        # /api/v1/ui/snapshot behind every torrent removal.
        async with self.lock:
            session = self.torrents.pop(info_hash, None)
            if session is not None:
                self._per_torrent_limits.pop(info_hash, None)
        if not session:
            self.logger.debug("Torrent not found: %s", info_hash_hex)
            return False

        # Stop the session (outside the session-manager lock)
        try:
            await session.stop()
        except Exception:
            self.logger.warning(
                "Error stopping torrent session %s",
                info_hash_hex[:12],
                exc_info=True,
            )

        # Clear scrape cache for this torrent
        async with self.scrape_cache_lock:
            self.scrape_cache.pop(info_hash, None)

        # Remove from queue manager if enabled
        if self.queue_manager:
            try:
                await self.queue_manager.remove_torrent(info_hash)
            except Exception:
                self.logger.debug("Error removing torrent from queue", exc_info=True)

        # Invoke callback if set
        if self.on_torrent_removed:
            try:
                if asyncio.iscoroutinefunction(self.on_torrent_removed):
                    await self.on_torrent_removed(info_hash)
                else:
                    self.on_torrent_removed(info_hash)
            except Exception:
                self.logger.exception("Error in on_torrent_removed callback")

        self.logger.info("Torrent removed: %s", info_hash_hex)
        return True

    async def start_media_stream(
        self,
        info_hash_hex: str,
        file_index: int,
        port: Optional[int] = None,
    ) -> dict[str, Any]:
        """Start a media stream for a torrent file."""
        return await self.media_stream_manager.start_stream(
            info_hash_hex,
            file_index=file_index,
            port=port,
        )

    async def stop_media_stream(self, stream_id: str) -> bool:
        """Stop an active media stream."""
        return await self.media_stream_manager.stop_stream(stream_id)

    async def get_media_stream_status(
        self,
        *,
        stream_id: Optional[str] = None,
        info_hash_hex: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Return the status for an active media stream."""
        return await self.media_stream_manager.get_status(
            stream_id=stream_id,
            info_hash_hex=info_hash_hex,
        )

    async def stop_all_media_streams(self) -> None:
        """Stop all active media streams."""
        await self.media_stream_manager.stop_all_streams()

    async def register_xet_metadata(
        self, workspace_id_hex: str, metadata_bytes: bytes
    ) -> None:
        """Register the latest metadata snapshot for a workspace."""
        async with self._xet_folders_lock:
            self._xet_metadata_registry[workspace_id_hex] = metadata_bytes
            self._xet_metadata_version_registry[workspace_id_hex] = (
                self._compute_xet_metadata_version(metadata_bytes)
            )

    async def get_registered_xet_metadata(
        self, workspace_id_hex: str
    ) -> Optional[bytes]:
        """Return cached tonic metadata for a workspace."""
        async with self._xet_folders_lock:
            return self._xet_metadata_registry.get(workspace_id_hex)

    def _compute_xet_metadata_version(self, metadata_bytes: bytes) -> str:
        """Return a stable version string for a metadata snapshot."""
        return hashlib.sha256(metadata_bytes).hexdigest()

    async def get_registered_xet_metadata_version(
        self, workspace_id_hex: str
    ) -> Optional[str]:
        """Return the current metadata version string for a workspace."""
        async with self._xet_folders_lock:
            return self._xet_metadata_version_registry.get(workspace_id_hex)

    async def fetch_xet_metadata(
        self, workspace_id_hex: str, expected_version: Optional[str] = None
    ) -> Optional[bytes]:
        """Fetch tonic metadata for a workspace.

        Resolve against active runtimes first, then registry cache, then attempt
        transport-backed retrieval from currently connected XET-capable peers.
        """
        async with self._xet_folders_lock:
            runtime_candidates: list[tuple[str | None, bytes]] = []
            for runtime in self.xet_folders.values():
                if (
                    isinstance(runtime, XetFolderRuntime)
                    and runtime.workspace_id.hex() == workspace_id_hex
                    and runtime.folder is not None
                    and runtime.folder.metadata_bytes
                ):
                    runtime_metadata = runtime.folder.metadata_bytes
                    runtime_version = self._compute_xet_metadata_version(
                        runtime.folder.metadata_bytes
                    )
                    runtime_candidates.append((runtime_version, runtime_metadata))
                    if (
                        expected_version is not None
                        and runtime_version == expected_version
                    ):
                        break
            cached = self._xet_metadata_registry.get(workspace_id_hex)
            cached_version = self._xet_metadata_version_registry.get(workspace_id_hex)
            if expected_version is None:
                if runtime_candidates:
                    if cached is not None and cached_version is not None:
                        # Prefer the candidate matching the registered version first to
                        # avoid returning stale snapshots from non-authoritative runtimes.
                        for candidate_version, candidate_bytes in runtime_candidates:
                            if candidate_version == cached_version:
                                return candidate_bytes
                        # Cached version unavailable in runtimes; return cached bytes as
                        # the last known authoritative source.
                        return cached

                    for _, candidate_bytes in runtime_candidates:
                        return candidate_bytes
                    return runtime_candidates[0][1]
                if cached is not None:
                    return cached
            elif expected_version == cached_version and cached is not None:
                return cached
            elif expected_version is not None:
                for candidate_version, candidate_bytes in runtime_candidates:
                    if candidate_version == expected_version:
                        return candidate_bytes
        extension_manager = getattr(self, "extension_manager", None)
        if extension_manager is None:
            return None
        xet_extensions = getattr(extension_manager, "extensions", None)
        xet_ext = xet_extensions.get("xet") if xet_extensions else None
        if xet_ext is None or xet_ext.metadata_exchange is None:
            return None

        workspace_id = bytes.fromhex(workspace_id_hex)
        peers = self._get_xet_peer_ids(workspace_id_hex)
        if not peers:
            return None

        futures = [
            xet_ext.metadata_exchange.request_metadata(peer_id, workspace_id)
            for peer_id in peers
        ]
        if not futures:
            return None

        done, pending = await asyncio.wait(
            [asyncio.create_task(future) for future in futures],
            timeout=10.0,
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            with contextlib.suppress(Exception):
                metadata_bytes = task.result()
                if metadata_bytes:
                    await self.register_xet_metadata(workspace_id_hex, metadata_bytes)
                    return metadata_bytes
        return None

    def _get_any_xet_git_ref(self) -> Optional[str]:
        """Return a representative git ref for XET transport responses."""
        for runtime in self.xet_folders.values():
            if isinstance(runtime, XetFolderRuntime) and runtime.folder is not None:
                git_ref = runtime.folder.sync_manager.get_current_git_ref()
                if git_ref:
                    return git_ref
        return None

    def get_xet_transport_state(
        self, workspace_id_hex: Optional[str] = None
    ) -> Optional[XetTransportState]:
        """Return live XET transport state for handshake construction.

        When workspace_id_hex is None and multiple XET runtimes exist, returns
        None and logs (caller must pass workspace_id_hex for multi-workspace).
        """
        from ccbt.storage.xet_hashing import XetHasher

        if workspace_id_hex is not None:
            state = self._xet_transport_registry.get(workspace_id_hex)
            if state is not None:
                return cast("XetTransportState", dict(state))

        matching_runtimes = [
            runtime
            for runtime in self.xet_folders.values()
            if isinstance(runtime, XetFolderRuntime)
        ]
        if len(matching_runtimes) == 0:
            return None
        if len(matching_runtimes) > 1:
            self.logger.debug(
                "get_xet_transport_state(workspace_id_hex=None) with %d runtimes: "
                "returning None; pass workspace_id_hex for multi-workspace",
                len(matching_runtimes),
            )
            return None
        runtime = matching_runtimes[0]
        folder = runtime.folder
        git_ref = runtime.git_ref
        allowlist_hash = runtime.allowlist_hash
        if folder is not None:
            git_ref = folder.sync_manager.get_current_git_ref() or git_ref
            allowlist_hash = folder.sync_manager.get_allowlist_hash() or allowlist_hash
        reg = self._xet_transport_registry.get(runtime.workspace_id.hex(), {})
        result: XetTransportState = {
            "workspace_id": runtime.workspace_id,
            "workspace_id_hex": runtime.workspace_id.hex(),
            "sync_mode": runtime.sync_mode,
            "git_ref": git_ref,
            "allowlist_hash": allowlist_hash,
            "source_peers": list(runtime.source_peers),
            "hash_algorithm": runtime.hash_algorithm or XetHasher.get_hash_algorithm(),
            "auth_scope": runtime.auth_scope,
            "allowlist_path": runtime.allowlist_path,
            "require_signed_metadata": runtime.require_signed_metadata,
            "backend_status": self.get_xet_discovery_status(),
            "allowlist": reg.get("allowlist"),
        }
        if reg.get("downgrade_reason") is not None:
            result["downgrade_reason"] = reg["downgrade_reason"]
        if reg.get("backend_eligibility") is not None:
            result["backend_eligibility"] = reg["backend_eligibility"]
        return result

    async def _load_xet_allowlist(
        self, allowlist_path: Optional[str]
    ) -> Optional[XetAllowlist]:
        """Load a workspace allowlist when a path is configured."""
        if not allowlist_path:
            return None
        allowlist = XetAllowlist(
            allowlist_path=allowlist_path,
            key_manager=self.key_manager,
        )
        await allowlist.load()
        return allowlist

    async def _handle_incoming_xet_update(
        self,
        peer_id: str,
        workspace_id_hex: Optional[str],
        file_path: str,
        chunk_hash: bytes,
        git_ref: Optional[str],
        operation: str = "upsert",
        metadata_version: Optional[str] = None,
        metadata_root: Optional[str] = None,
    ) -> None:
        """Route an incoming XET update to the matching workspace runtime."""
        runtimes: list[XetFolderRuntime] = []
        async with self._xet_folders_lock:
            if workspace_id_hex:
                runtimes = [
                    runtime
                    for runtime in self.xet_folders.values()
                    if isinstance(runtime, XetFolderRuntime)
                    and runtime.workspace_id.hex() == workspace_id_hex
                    and runtime.folder is not None
                ]
            else:
                runtimes = [
                    runtime
                    for runtime in self.xet_folders.values()
                    if isinstance(runtime, XetFolderRuntime)
                    and runtime.folder is not None
                ]
        if workspace_id_hex is None and len(runtimes) > 1:
            self.logger.warning(
                "Ignoring legacy XET update without workspace id for %d runtimes",
                len(runtimes),
            )
            return

        metadata_bytes: Optional[bytes] = None

        def _metadata_has_matching_file(candidate: Any, target_hash: bytes) -> bool:
            if candidate is None:
                return False
            if target_hash == bytes(32):
                return True
            candidate_chunks = getattr(candidate, "chunk_hashes", None)
            if isinstance(candidate_chunks, list) and target_hash in candidate_chunks:
                return True
            candidate_file_hash = getattr(candidate, "file_hash", None)
            return (
                candidate_file_hash is not None and candidate_file_hash == target_hash
            )

        if workspace_id_hex is not None:
            if metadata_version is not None:
                current_version = await self.get_registered_xet_metadata_version(
                    workspace_id_hex
                )
                if current_version != metadata_version:
                    metadata_bytes = await self.fetch_xet_metadata(
                        workspace_id_hex,
                        expected_version=metadata_version,
                    )
                    refreshed_version = await self.get_registered_xet_metadata_version(
                        workspace_id_hex
                    )
                    if refreshed_version != metadata_version:
                        self.logger.warning(
                            "Ignoring XET update for workspace %s due to metadata version mismatch (expected=%s got=%s)",
                            workspace_id_hex,
                            metadata_version,
                            refreshed_version,
                        )
                        return
            if metadata_root is not None:
                # Reserved for future strict root checks once metadata root storage is
                # persisted in session/runtime state.
                self.logger.debug(
                    "Received metadata_root=%s for workspace %s",
                    metadata_root,
                    workspace_id_hex,
                )
            metadata_bytes = await self.fetch_xet_metadata(workspace_id_hex)
        for runtime in runtimes:
            folder = runtime.folder
            if folder is None:
                continue
            file_metadata = folder.sync_manager.get_file_metadata(file_path)
            if file_metadata is None:
                file_metadata = folder._get_file_metadata_from_snapshot(file_path)
            if file_metadata is not None and not _metadata_has_matching_file(
                file_metadata, chunk_hash
            ):
                file_metadata = None
            if file_metadata is None and metadata_bytes is not None:
                await folder.apply_remote_metadata_snapshot(metadata_bytes)
                file_metadata = folder.sync_manager.get_file_metadata(file_path)
                if file_metadata is None:
                    file_metadata = folder._get_file_metadata_from_snapshot(file_path)
                if file_metadata is not None and not _metadata_has_matching_file(
                    file_metadata, chunk_hash
                ):
                    file_metadata = None
            deleted = operation == "delete"
            if file_metadata is None and not deleted and chunk_hash != bytes(32):
                folder.sync_manager.set_last_error(
                    f"Missing metadata for incoming update: {file_path}"
                )
                self.logger.warning(
                    "Skipping XET update for %s in workspace %s because metadata is unavailable",
                    file_path,
                    workspace_id_hex or runtime.workspace_id.hex(),
                )
                continue
            async with folder.sync_manager.queue_lock:
                folder.sync_manager.update_queue = deque(
                    [
                        item
                        for item in folder.sync_manager.update_queue
                        if item.file_path != file_path
                    ]
                )
            await folder.sync_manager.queue_update(
                file_path=file_path,
                chunk_hash=chunk_hash,
                git_ref=git_ref,
                source_peer=peer_id,
                file_metadata=file_metadata,
                deleted=deleted,
            )

    def _provide_any_xet_chunk(self, chunk_hash: bytes) -> Optional[bytes]:
        """Serve chunk bytes from any active local XET workspace runtime."""
        for runtime in self.xet_folders.values():
            if not isinstance(runtime, XetFolderRuntime) or runtime.folder is None:
                continue
            with contextlib.suppress(Exception):
                cursor = runtime.folder.dedup.db.execute(
                    "SELECT storage_path FROM chunks WHERE hash = ?",
                    (chunk_hash,),
                )
                row = cursor.fetchone()
                if row:
                    return Path(row[0]).read_bytes()
        return None

    def _get_xet_peer_ids(self, workspace_id_hex: Optional[str] = None) -> list[str]:
        """Return currently connected peer identifiers that may carry XET messages."""
        peer_ids: set[str] = set()
        for session in self.torrents.values():
            peer_manager = getattr(session, "peer_manager", None)
            connections = getattr(peer_manager, "connections", None)
            if not isinstance(connections, dict):
                continue
            for connection in connections.values():
                peer_info = getattr(connection, "peer_info", None)
                if peer_info is None:
                    continue
                peer_id = str(peer_info)
                if hasattr(
                    peer_manager, "is_peer_xet_authorized"
                ) and not peer_manager.is_peer_xet_authorized(  # type: ignore[attr-defined]
                    peer_id,
                    workspace_id_hex=workspace_id_hex,
                ):
                    continue
                if peer_info is not None:
                    peer_ids.add(str(peer_info))
        return sorted(peer_ids)

    async def get_xet_connection_manager(self, peer: Any) -> Optional[Any]:
        """Return the live peer manager for a matching connected peer if present."""
        peer_ip = getattr(peer, "ip", None)
        peer_port = getattr(peer, "port", None)
        if peer_ip is None or peer_port is None:
            return None
        for session in self.torrents.values():
            peer_manager = getattr(session, "peer_manager", None)
            connections = getattr(peer_manager, "connections", None)
            if peer_manager is None or not isinstance(connections, dict):
                continue
            for connection in connections.values():
                peer_info = getattr(connection, "peer_info", None)
                if (
                    peer_info is not None
                    and getattr(peer_info, "ip", None) == peer_ip
                    and getattr(peer_info, "port", None) == peer_port
                ):
                    return peer_manager
        return None

    async def _send_xet_message(self, peer_id: str, payload: bytes) -> bool:
        """Send an outbound XET BEP 10 message to an active peer connection."""
        if self.extension_manager is None:
            return False
        protocol_ext = self.extension_manager.extensions.get("protocol")
        if protocol_ext is None:
            return False
        peer_xet_message_id = protocol_ext.get_peer_message_id(peer_id, "xet")
        if peer_xet_message_id is None:
            return False
        from ccbt.protocols.bittorrent_v2 import _send_extension_message

        for session in self.torrents.values():
            peer_manager = getattr(session, "peer_manager", None)
            connections = getattr(peer_manager, "connections", None)
            if not isinstance(connections, dict):
                continue
            for connection in connections.values():
                peer_info = getattr(connection, "peer_info", None)
                if peer_info is None or str(peer_info) != peer_id:
                    continue
                if getattr(connection, "writer", None) is None:
                    continue
                return await _send_extension_message(
                    connection,
                    peer_xet_message_id,
                    payload,
                )
        return False

    async def _request_xet_metadata_piece(
        self, peer_id: str, info_hash: bytes, piece: int
    ) -> bool:
        """Request a single workspace metadata piece from an active peer."""
        if self.extension_manager is None:
            return False
        xet_ext = self.extension_manager.extensions.get("xet")
        if xet_ext is None:
            return False
        request = xet_ext.metadata_exchange.encode_metadata_request(info_hash, piece)
        return await self._send_xet_message(peer_id, request)

    async def fetch_xet_chunk(
        self,
        workspace_id_hex: str,
        chunk_hash: bytes,
        exclude_folder_key: Optional[str] = None,
    ) -> Optional[bytes]:
        """Return chunk bytes from another active runtime for the same workspace."""
        async with self._xet_folders_lock:
            runtimes = [
                runtime
                for runtime in self.xet_folders.values()
                if isinstance(runtime, XetFolderRuntime)
                and runtime.workspace_id.hex() == workspace_id_hex
                and runtime.folder is not None
                and runtime.folder_key != exclude_folder_key
            ]
        for runtime in runtimes:
            with contextlib.suppress(Exception):
                chunk_bytes = await runtime.folder.get_chunk_bytes(chunk_hash)
                if chunk_bytes is not None:
                    return chunk_bytes
        return None

    async def broadcast_xet_update(
        self,
        workspace_id_hex: str,
        source_folder_key: Optional[str],
        file_path: str,
        chunk_hash: bytes,
        git_ref: Optional[str],
        file_metadata: Optional[Any] = None,
        deleted: bool = False,
    ) -> None:
        """Broadcast a workspace update to sibling runtimes and active peers."""
        async with self._xet_folders_lock:
            runtimes = [
                runtime
                for runtime in self.xet_folders.values()
                if isinstance(runtime, XetFolderRuntime)
                and runtime.workspace_id.hex() == workspace_id_hex
                and runtime.folder is not None
                and runtime.folder_key != source_folder_key
            ]
        for runtime in runtimes:
            await runtime.folder.sync_manager.queue_update(
                file_path=file_path,
                chunk_hash=chunk_hash,
                git_ref=git_ref,
                source_peer=source_folder_key,
                file_metadata=file_metadata,
                deleted=deleted,
            )

        if self.extension_manager is None:
            return
        xet_ext = self.extension_manager.extensions.get("xet")
        if xet_ext is None:
            return
        payload = xet_ext.encode_update_notify(
            file_path=file_path,
            chunk_hash=chunk_hash,
            git_ref=git_ref,
            workspace_id=bytes.fromhex(workspace_id_hex),
            operation="delete" if deleted else "upsert",
            metadata_version=await self.get_registered_xet_metadata_version(
                workspace_id_hex
            ),
        )
        for peer_id in self._get_xet_peer_ids(workspace_id_hex):
            with contextlib.suppress(Exception):
                await self._send_xet_message(peer_id, payload)

    async def add_xet_folder(
        self,
        folder_path: str,
        tonic_file: Optional[str] = None,
        tonic_link: Optional[str] = None,
        sync_mode: Optional[str] = None,
        source_peers: Optional[list[str]] = None,
        check_interval: Optional[float] = None,
        folder_key: Optional[str] = None,
        metadata_bytes: Optional[bytes] = None,
        allowlist_path: Optional[str] = None,
        auth_scope: Optional[str] = None,
        require_signed_metadata: Optional[bool] = None,
        hash_algorithm: Optional[str] = None,
    ) -> AddXetFolderResult:
        """Register and start an XET workspace runtime."""
        from ccbt.storage.xet_hashing import XetHasher

        resolved_folder_path = Path(folder_path).resolve()
        tonic_input = tonic_link or tonic_file
        if metadata_bytes is not None and folder_key is not None:
            parsed_metadata = self._xet_metadata_resolver._tonic_file.parse_bytes(
                metadata_bytes
            )
            workspace_id = bytes.fromhex(folder_key)
            tonic_source = tonic_input or str(resolved_folder_path)
        elif tonic_input:
            resolved = await self._xet_metadata_resolver.resolve(
                tonic_input, session_manager=self
            )
            workspace_id = resolved.workspace_id
            metadata_bytes = resolved.metadata_bytes
            parsed_metadata = resolved.parsed_metadata
            tonic_source = resolved.tonic_source
        else:
            preview_folder = XetFolder(
                folder_path=resolved_folder_path,
                sync_mode=sync_mode or self.config.xet_sync.default_sync_mode,
                source_peers=source_peers,
                check_interval=check_interval or self.config.xet_sync.check_interval,
                enable_git=self.config.xet_sync.enable_git_versioning,
                session_manager=self,
                tonic_source=str(resolved_folder_path),
                allowlist_path=allowlist_path or self.config.xet_sync.allowlist_path,
                auth_scope=auth_scope or self.config.xet_sync.auth_scope,
                require_signed_metadata=(
                    self.config.xet_sync.require_signed_metadata
                    if require_signed_metadata is None
                    else require_signed_metadata
                ),
            )
            try:
                await preview_folder._refresh_metadata_snapshot()
                if preview_folder.workspace_id is None:
                    msg = "Failed to derive canonical XET workspace id"
                    raise RuntimeError(msg)
                workspace_id = preview_folder.workspace_id
                metadata_bytes = preview_folder.metadata_bytes or b""
                parsed_metadata = preview_folder.parsed_metadata or {}
            finally:
                preview_folder.dedup.close()
            tonic_source = str(resolved_folder_path)

        workspace_id_hex = workspace_id.hex()
        if folder_key is None:
            path_suffix = sha1_compat(
                str(resolved_folder_path).encode("utf-8"),
                usedforsecurity=False,
            ).hexdigest()[:12]
            folder_key = workspace_id_hex
            async with self._xet_folders_lock:
                existing = self.xet_folders.get(folder_key)
                if (
                    isinstance(existing, XetFolderRuntime)
                    and existing.folder_path != resolved_folder_path
                ):
                    folder_key = f"{workspace_id_hex}:{path_suffix}"
        effective_allowlist_path = allowlist_path or self.config.xet_sync.allowlist_path
        allowlist = await self._load_xet_allowlist(effective_allowlist_path)
        allowlist_hash = parsed_metadata.get("allowlist_hash")
        if allowlist is not None:
            allowlist_hash = allowlist.get_allowlist_hash()

        runtime = XetFolderRuntime(
            folder_key=folder_key,
            folder_path=resolved_folder_path,
            sync_mode=sync_mode or parsed_metadata.get("sync_mode", "best_effort"),
            workspace_id=workspace_id,
            tonic_source=tonic_source,
            metadata_bytes=metadata_bytes,
            parsed_metadata=parsed_metadata,
            source_peers=source_peers or parsed_metadata.get("source_peers") or [],
            allowlist_hash=allowlist_hash,
            allowlist_path=effective_allowlist_path,
            auth_scope=auth_scope or self.config.xet_sync.auth_scope,
            require_signed_metadata=(
                self.config.xet_sync.require_signed_metadata
                if require_signed_metadata is None
                else require_signed_metadata
            ),
            hash_algorithm=hash_algorithm
            or parsed_metadata.get("hash_algorithm")
            or XetHasher.get_hash_algorithm(),
            git_ref=(parsed_metadata.get("git_refs") or [None])[0],
            bootstrap_pending=bool(parsed_metadata),
            metadata_source=(
                "tonic_link" if tonic_link else "tonic_file" if tonic_file else "local"
            ),
            backend_status=self.get_xet_discovery_status(),
        )
        runtime.folder = XetFolder(
            folder_path=resolved_folder_path,
            sync_mode=runtime.sync_mode,
            source_peers=runtime.source_peers,
            check_interval=check_interval or self.config.xet_sync.check_interval,
            enable_git=self.config.xet_sync.enable_git_versioning,
            session_manager=self,
            workspace_id=workspace_id,
            folder_key=folder_key,
            metadata_bytes=metadata_bytes or None,
            parsed_metadata=parsed_metadata or None,
            tonic_source=tonic_source,
            allowlist_path=runtime.allowlist_path,
            auth_scope=runtime.auth_scope,
            require_signed_metadata=runtime.require_signed_metadata,
            hash_algorithm=runtime.hash_algorithm,
        )

        def _make_add_result(rt: XetFolderRuntime) -> AddXetFolderResult:
            return AddXetFolderResult(
                folder_key=rt.folder_key,
                workspace_id=rt.workspace_id.hex(),
                sync_mode=rt.sync_mode,
                folder_name=rt.folder_path.name,
                allowlist_hash=rt.allowlist_hash.hex() if rt.allowlist_hash else None,
            )

        async with self._xet_folders_lock:
            existing_runtime = self.xet_folders.get(folder_key)
            if isinstance(existing_runtime, XetFolderRuntime):
                return _make_add_result(existing_runtime)
            for other_runtime in self.xet_folders.values():
                if (
                    isinstance(other_runtime, XetFolderRuntime)
                    and other_runtime.workspace_id == workspace_id
                    and other_runtime.folder_path == resolved_folder_path
                ):
                    return _make_add_result(other_runtime)
            self.xet_folders[folder_key] = runtime
            if metadata_bytes:
                self._xet_metadata_registry[workspace_id_hex] = metadata_bytes
            xet_sync = self.config.xet_sync
            self._xet_transport_registry[workspace_id_hex] = {
                "workspace_id": workspace_id,
                "workspace_id_hex": workspace_id_hex,
                "sync_mode": runtime.sync_mode,
                "git_ref": runtime.git_ref,
                "allowlist_hash": runtime.allowlist_hash,
                "source_peers": list(runtime.source_peers),
                "hash_algorithm": runtime.hash_algorithm,
                "auth_scope": runtime.auth_scope,
                "allowlist_path": runtime.allowlist_path,
                "require_signed_metadata": runtime.require_signed_metadata,
                "allowlist": allowlist,
                "backend_status": self.get_xet_discovery_status(),
                "backend_eligibility": {
                    "enable_dht": xet_sync.enable_dht,
                    "enable_tracker": xet_sync.enable_tracker,
                    "enable_pex": xet_sync.enable_pex,
                    "enable_catalog": xet_sync.enable_catalog,
                    "enable_bloom": xet_sync.enable_bloom,
                    "enable_lpd": xet_sync.enable_lpd,
                    "enable_gossip": xet_sync.enable_gossip,
                    "enable_multicast": xet_sync.enable_multicast,
                    "enable_flooding": xet_sync.enable_flooding,
                },
                "downgrade_reason": None,
            }

        await runtime.start()
        effective_sync_mode = runtime.folder.sync_manager.get_sync_mode()
        downgrade_reason = runtime.folder.sync_manager.last_error
        runtime.sync_mode = effective_sync_mode
        async with self._xet_folders_lock:
            transport_state = self._xet_transport_registry.get(workspace_id_hex)
            if transport_state is not None:
                transport_state["sync_mode"] = effective_sync_mode
                transport_state["downgrade_reason"] = downgrade_reason
        await self.register_xet_metadata(
            workspace_id_hex,
            runtime.folder.metadata_bytes or metadata_bytes,
        )
        await emit_event(
            Event(
                event_type=EventType.XET_FOLDER_ADDED.value,
                data={
                    "folder_key": folder_key,
                    "folder_path": str(resolved_folder_path),
                    "workspace_id": workspace_id_hex,
                    "sync_mode": runtime.sync_mode,
                    "tonic_source": tonic_source,
                },
            )
        )
        return AddXetFolderResult(
            folder_key=folder_key,
            workspace_id=workspace_id_hex,
            sync_mode=runtime.sync_mode,
            folder_name=resolved_folder_path.name,
            allowlist_hash=runtime.allowlist_hash.hex()
            if runtime.allowlist_hash
            else None,
        )

    async def get_xet_folder_metadata_bytes(self, folder_key: str) -> Optional[bytes]:
        """Return metadata bytes for a registered XET folder, or None if unknown."""
        async with self._xet_folders_lock:
            runtime = self.xet_folders.get(folder_key)
            if not isinstance(runtime, XetFolderRuntime):
                return None
            if runtime.metadata_bytes:
                return runtime.metadata_bytes
            return self._xet_metadata_registry.get(runtime.workspace_id.hex())

    async def remove_xet_folder(self, folder_key: str) -> bool:
        """Stop and remove an XET workspace runtime."""
        async with self._xet_folders_lock:
            runtime = self.xet_folders.get(folder_key)
            if not isinstance(runtime, XetFolderRuntime):
                return False
            del self.xet_folders[folder_key]
            remaining_workspace_runtimes = [
                other_runtime
                for other_runtime in self.xet_folders.values()
                if isinstance(other_runtime, XetFolderRuntime)
                and other_runtime.workspace_id == runtime.workspace_id
            ]
            if not remaining_workspace_runtimes:
                self._xet_metadata_registry.pop(runtime.workspace_id.hex(), None)
                self._xet_metadata_version_registry.pop(
                    runtime.workspace_id.hex(), None
                )
                self._xet_transport_registry.pop(runtime.workspace_id.hex(), None)

        await runtime.stop()
        await emit_event(
            Event(
                event_type=EventType.XET_FOLDER_REMOVED.value,
                data={
                    "folder_key": folder_key,
                    "folder_path": str(runtime.folder_path),
                    "workspace_id": runtime.workspace_id.hex(),
                },
            )
        )
        return True

    async def list_xet_folders(self) -> list[dict[str, Any]]:
        """Return all active XET workspaces."""
        async with self._xet_folders_lock:
            runtimes = [
                runtime
                for runtime in self.xet_folders.values()
                if isinstance(runtime, XetFolderRuntime)
            ]
        return [runtime.to_record() for runtime in runtimes]

    async def get_xet_folder(self, folder_key: str) -> Optional[XetFolder]:
        """Return the live folder object for a workspace key."""
        async with self._xet_folders_lock:
            runtime = self.xet_folders.get(folder_key)
            if isinstance(runtime, XetFolderRuntime):
                return runtime.folder
        return None

    async def get_xet_folder_status(self, folder_key: str) -> Optional[dict[str, Any]]:
        """Return the live status snapshot for a workspace key."""
        async with self._xet_folders_lock:
            runtime = self.xet_folders.get(folder_key)
            if not isinstance(runtime, XetFolderRuntime) or runtime.folder is None:
                return None
            status = runtime.folder.get_status().model_dump()
            transport_state = self._xet_transport_registry.get(
                runtime.workspace_id.hex()
            )
        if transport_state is not None:
            status["downgrade_reason"] = transport_state.get("downgrade_reason")
            status["backend_status"] = transport_state.get(
                "backend_status", self.get_xet_discovery_status()
            )
        return status

    async def set_xet_folder_sync_mode(
        self,
        folder_key: str,
        sync_mode: str,
        source_peers: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Update the live sync mode for a registered XET workspace."""
        async with self._xet_folders_lock:
            runtime = self.xet_folders.get(folder_key)
            if not isinstance(runtime, XetFolderRuntime) or runtime.folder is None:
                return None
            runtime.sync_mode = sync_mode
            runtime.source_peers = list(source_peers or [])
            transport_state = self._xet_transport_registry.get(
                runtime.workspace_id.hex()
            )
            if transport_state is not None:
                transport_state["sync_mode"] = sync_mode
                transport_state["source_peers"] = list(runtime.source_peers)

        runtime.folder.set_sync_mode(sync_mode, runtime.source_peers)
        effective_sync_mode = runtime.folder.sync_manager.get_sync_mode()
        downgrade_reason = runtime.folder.sync_manager.last_error
        runtime.sync_mode = effective_sync_mode
        async with self._xet_folders_lock:
            transport_state = self._xet_transport_registry.get(
                runtime.workspace_id.hex()
            )
            if transport_state is not None:
                transport_state["sync_mode"] = effective_sync_mode
                transport_state["source_peers"] = list(runtime.source_peers)
                transport_state["downgrade_reason"] = downgrade_reason
        return {
            "folder_key": folder_key,
            "workspace_id": runtime.workspace_id.hex(),
            "sync_mode": effective_sync_mode,
            "source_peers": list(runtime.source_peers),
            "downgrade_reason": downgrade_reason,
        }

    async def set_xet_workspace_policy(
        self,
        workspace_id_hex: str,
        *,
        sync_mode: Optional[str] = None,
        source_peers: Optional[list[str]] = None,
        auth_scope: Optional[str] = None,
        allowlist_path: Optional[str] = None,
        require_signed_metadata: Optional[bool] = None,
        hash_algorithm: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Update live policy for all active runtimes in a workspace."""
        from ccbt.storage.xet_hashing import XetHasher

        normalized_hash_algorithm: Optional[str] = None
        if hash_algorithm is not None:
            normalized_hash_algorithm = XetHasher.normalize_hash_algorithm(
                hash_algorithm
            )

        async with self._xet_folders_lock:
            runtimes = [
                runtime
                for runtime in self.xet_folders.values()
                if isinstance(runtime, XetFolderRuntime)
                and runtime.workspace_id.hex() == workspace_id_hex
                and runtime.folder is not None
            ]
            if not runtimes:
                return None
            transport_state = self._xet_transport_registry.get(workspace_id_hex)
            for runtime in runtimes:
                if sync_mode is not None:
                    runtime.sync_mode = sync_mode
                if source_peers is not None:
                    runtime.source_peers = list(source_peers)
                if auth_scope is not None:
                    runtime.auth_scope = auth_scope
                if allowlist_path is not None:
                    runtime.allowlist_path = allowlist_path
                if require_signed_metadata is not None:
                    runtime.require_signed_metadata = require_signed_metadata
                if normalized_hash_algorithm is not None:
                    runtime.hash_algorithm = normalized_hash_algorithm

            if transport_state is not None:
                if sync_mode is not None:
                    transport_state["sync_mode"] = sync_mode
                if source_peers is not None:
                    transport_state["source_peers"] = list(source_peers)
                if auth_scope is not None:
                    transport_state["auth_scope"] = auth_scope
                if allowlist_path is not None:
                    transport_state["allowlist_path"] = allowlist_path
                if require_signed_metadata is not None:
                    transport_state["require_signed_metadata"] = require_signed_metadata
                if normalized_hash_algorithm is not None:
                    transport_state["hash_algorithm"] = normalized_hash_algorithm

        if sync_mode is not None or source_peers is not None:
            for runtime in runtimes:
                runtime.folder.set_sync_mode(runtime.sync_mode, runtime.source_peers)

        effective_sync_mode = runtimes[0].folder.sync_manager.get_sync_mode()
        downgrade_reason = runtimes[0].folder.sync_manager.last_error
        async with self._xet_folders_lock:
            updated_transport_state = self._xet_transport_registry.get(workspace_id_hex)
            if updated_transport_state is not None:
                updated_transport_state["sync_mode"] = effective_sync_mode
                updated_transport_state["downgrade_reason"] = downgrade_reason
            policy_snapshot = (
                dict(updated_transport_state)
                if isinstance(updated_transport_state, dict)
                else {}
            )

        return {
            "workspace_id": workspace_id_hex,
            "sync_mode": effective_sync_mode,
            "downgrade_reason": downgrade_reason,
            "updated_folders": len(runtimes),
            "policy": policy_snapshot,
        }

    async def pause_torrent(self, info_hash_hex: str) -> bool:
        """Pause a torrent by info hash.

        Args:
            info_hash_hex: Info hash as hex string

        Returns:
            True if paused successfully, False if torrent not found or invalid hash

        """
        try:
            if len(info_hash_hex) != 40:
                return False
            info_hash = bytes.fromhex(info_hash_hex)
        except (ValueError, TypeError):
            return False

        async with self.lock:
            if info_hash not in self.torrents:
                return False
            session = self.torrents[info_hash]

        try:
            await session.pause()
            return True
        except Exception:
            self.logger.exception("Error pausing torrent %s", info_hash_hex)
            return False

    async def resume_torrent(self, info_hash_hex: str) -> bool:
        """Resume a torrent by info hash.

        Args:
            info_hash_hex: Info hash as hex string

        Returns:
            True if resumed successfully, False if torrent not found or invalid hash

        """
        try:
            if len(info_hash_hex) != 40:
                return False
            info_hash = bytes.fromhex(info_hash_hex)
        except (ValueError, TypeError):
            return False

        async with self.lock:
            if info_hash not in self.torrents:
                return False
            session = self.torrents[info_hash]

        try:
            await session.resume()
            return True
        except Exception:
            self.logger.exception("Error resuming torrent %s", info_hash_hex)
            return False

    def get_rate_history(self) -> deque[dict[str, float]]:
        """Get rate history deque.

        Returns:
            Rate history deque. Returns empty deque if not initialized.

        """
        if not hasattr(self, "_rate_history"):
            from collections import deque

            self._rate_history = deque(maxlen=600)
        return self._rate_history

    async def get_rate_samples(self, seconds: int = 120) -> list[dict[str, float]]:
        """Get recent upload/download rate samples.

        Args:
            seconds: Lookback window in seconds.

        Returns:
            List of samples with timestamp/download_rate/upload_rate.
        """
        now = time.time()
        window = max(1, int(seconds))
        cutoff = now - float(window)
        return [
            {
                "timestamp": float(sample.get("timestamp", 0.0)),
                "download_rate": float(sample.get("download_rate", 0.0)),
                "upload_rate": float(sample.get("upload_rate", 0.0)),
            }
            for sample in self.get_rate_history()
            if float(sample.get("timestamp", 0.0)) >= cutoff
        ]

    def get_disk_io_metrics(self) -> dict[str, Any]:
        """Get disk I/O metrics for IPC monitoring endpoints."""
        manager = self.disk_io_manager
        if manager is not None:
            for attr in ("get_metrics", "get_disk_io_metrics", "get_stats"):
                method = getattr(manager, attr, None)
                if callable(method):
                    with contextlib.suppress(Exception):
                        data = method()
                        if isinstance(data, dict):
                            return data
        return {
            "read_bytes_per_sec": 0.0,
            "write_bytes_per_sec": 0.0,
            "queue_depth": 0,
            "read_ops_per_sec": 0.0,
            "write_ops_per_sec": 0.0,
        }

    async def get_network_timing_metrics(self) -> dict[str, Any]:
        """Get network timing metrics for IPC monitoring endpoints."""
        metrics_collector = get_metrics_collector()
        if metrics_collector is not None:
            with contextlib.suppress(Exception):
                perf = metrics_collector.get_performance_metrics()
                return {
                    "rtt_ms": float(perf.get("network_rtt_ms", 0.0)),
                    "rtt_min_ms": float(perf.get("network_rtt_min_ms", 0.0)),
                    "rtt_max_ms": float(perf.get("network_rtt_max_ms", 0.0)),
                    "rtt_avg_ms": float(perf.get("network_rtt_avg_ms", 0.0)),
                    "bandwidth_bps": float(perf.get("network_bandwidth_bps", 0.0)),
                    "bandwidth_mbps": float(perf.get("network_bandwidth_mbps", 0.0)),
                    "bytes_sent": int(perf.get("network_bytes_sent", 0)),
                    "bytes_received": int(perf.get("network_bytes_received", 0)),
                    "total_connections": int(perf.get("network_total_connections", 0)),
                    "active_connections": int(
                        perf.get("network_active_connections", 0)
                    ),
                    "failed_connections": int(
                        perf.get("network_failed_connections", 0)
                    ),
                    "bdp_bytes": int(perf.get("network_bdp_bytes", 0)),
                }
        return {
            "rtt_ms": 0.0,
            "rtt_min_ms": 0.0,
            "rtt_max_ms": 0.0,
            "rtt_avg_ms": 0.0,
            "bandwidth_bps": 0.0,
            "bandwidth_mbps": 0.0,
            "bytes_sent": 0,
            "bytes_received": 0,
            "total_connections": 0,
            "active_connections": 0,
            "failed_connections": 0,
            "bdp_bytes": 0,
        }

    async def get_global_peer_metrics(self) -> dict[str, Any]:
        """Get aggregated global peer metrics across all torrents."""
        metrics_collector = get_metrics_collector()
        if metrics_collector is not None:
            with contextlib.suppress(Exception):
                global_metrics = metrics_collector.get_global_peer_metrics()
                swarm_auth_metrics = self._snapshot_swarm_auth_metrics()
                if swarm_auth_metrics:
                    global_metrics = dict(global_metrics)
                    global_metrics.update(swarm_auth_metrics)
                return global_metrics
        return {
            "total_peers": 0,
            "active_peers": 0,
            "peers": [],
            "average_download_rate": 0.0,
            "average_upload_rate": 0.0,
            "total_bytes_downloaded": 0,
            "total_bytes_uploaded": 0,
        }

    def _snapshot_swarm_auth_metrics(self) -> dict[str, Any]:
        """Collect swarm-auth counters into numeric dictionary."""
        from ccbt.security.swarm_auth_policy import (
            SWARM_AUTH_DISCOVERY_SUPPRESSED_TOTAL,
            SWARM_AUTH_METRIC_BY_MODE,
            SWARM_AUTH_METRIC_REASONS,
            SWARM_AUTH_METRIC_TOTAL,
            SWARM_AUTH_OPPORTUNISTIC_VERIFY_FAILED_TOTAL,
            SWARM_AUTH_REVOCATION_HITS_TOTAL,
            SWARM_AUTH_STRICT_LTEP_TIMEOUT_TOTAL,
            SWARM_AUTH_TRUSTSTORE_RELOAD_TOTAL,
        )

        def _to_int(value: Any) -> int:
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, int):
                return value
            if isinstance(value, float):
                return int(value)
            return 0

        def _sum_metric_values(metric_name: str) -> int:
            metric = get_metrics_collector().get_metric(metric_name)
            if metric is None:
                return 0
            values = getattr(metric, "values", [])
            return sum(_to_int(getattr(item, "value", 0)) for item in values)

        def _sum_metric_values_matching(
            metric_name: str,
            filters: dict[str, str],
        ) -> int:
            metric = get_metrics_collector().get_metric(metric_name)
            if metric is None:
                return 0
            total = 0
            values = getattr(metric, "values", [])
            for item in values:
                label_values = {
                    label.name: label.value for label in getattr(item, "labels", [])
                }
                if all(
                    label_values.get(key) == value for key, value in filters.items()
                ):
                    total += _to_int(getattr(item, "value", 0))
            return total

        return {
            "swarm_auth_gate_total": _sum_metric_values(SWARM_AUTH_METRIC_TOTAL),
            "swarm_auth_gate_by_mode_strict_total": _sum_metric_values_matching(
                SWARM_AUTH_METRIC_BY_MODE,
                {"mode": "strict"},
            ),
            "swarm_auth_gate_by_mode_opportunistic_total": _sum_metric_values_matching(
                SWARM_AUTH_METRIC_BY_MODE,
                {"mode": "opportunistic"},
            ),
            "swarm_auth_gate_by_mode_off_total": _sum_metric_values_matching(
                SWARM_AUTH_METRIC_BY_MODE,
                {"mode": "off"},
            ),
            "swarm_auth_gate_allow_total": _sum_metric_values_matching(
                SWARM_AUTH_METRIC_TOTAL,
                {"decision": "allow"},
            ),
            "swarm_auth_gate_deny_total": _sum_metric_values_matching(
                SWARM_AUTH_METRIC_TOTAL,
                {"decision": "deny"},
            ),
            "swarm_auth_gate_reason_invalid_signature_total": _sum_metric_values_matching(
                SWARM_AUTH_METRIC_REASONS,
                {"reason_code": "invalid_signature"},
            ),
            "swarm_auth_opportunistic_verify_failed_total": _sum_metric_values(
                SWARM_AUTH_OPPORTUNISTIC_VERIFY_FAILED_TOTAL,
            ),
            "swarm_auth_strict_ltep_timeout_total": _sum_metric_values(
                SWARM_AUTH_STRICT_LTEP_TIMEOUT_TOTAL,
            ),
            "swarm_auth_truststore_reload_total": _sum_metric_values(
                SWARM_AUTH_TRUSTSTORE_RELOAD_TOTAL,
            ),
            "swarm_auth_revocation_hits_total": _sum_metric_values(
                SWARM_AUTH_REVOCATION_HITS_TOTAL,
            ),
            "swarm_auth_discovery_suppressed_total": _sum_metric_values(
                SWARM_AUTH_DISCOVERY_SUPPRESSED_TOTAL,
            ),
        }

    @property
    def metrics_heartbeat_counter(self) -> int:
        """Get metrics heartbeat counter.

        Returns:
            Current heartbeat counter value.

        """
        return getattr(self, "_metrics_heartbeat_counter", 0)

    @metrics_heartbeat_counter.setter
    def metrics_heartbeat_counter(self, value: int) -> None:
        """Set metrics heartbeat counter.

        Args:
            value: Counter value to set.

        """
        self._metrics_heartbeat_counter = value

    @property
    def metrics_heartbeat_interval(self) -> int:
        """Get metrics heartbeat interval.

        Returns:
            Heartbeat interval value.

        """
        return getattr(self, "_metrics_heartbeat_interval", 5)

    @metrics_heartbeat_interval.setter
    def metrics_heartbeat_interval(self, value: int) -> None:
        """Set metrics heartbeat interval.

        Args:
            value: Interval value to set.

        """
        self._metrics_heartbeat_interval = value

    @property
    def last_metrics_emit(self) -> float:
        """Get last metrics emit timestamp.

        Returns:
            Last metrics emit timestamp.

        """
        return getattr(self, "_last_metrics_emit", 0.0)

    @last_metrics_emit.setter
    def last_metrics_emit(self, value: float) -> None:
        """Set last metrics emit timestamp.

        Args:
            value: Timestamp value to set.

        """
        self._last_metrics_emit = value

    @property
    def metrics_emit_interval(self) -> float:
        """Get metrics emit interval.

        Returns:
            Metrics emit interval value.

        """
        return getattr(self, "_metrics_emit_interval", 10.0)

    @metrics_emit_interval.setter
    def metrics_emit_interval(self, value: float) -> None:
        """Set metrics emit interval.

        Args:
            value: Interval value to set.

        """
        self._metrics_emit_interval = value

    @property
    def metrics_sample_interval(self) -> float:
        """Get metrics sample interval.

        Returns:
            Metrics sample interval value.

        """
        return getattr(self, "_metrics_sample_interval", 1.0)

    @metrics_sample_interval.setter
    def metrics_sample_interval(self, value: float) -> None:
        """Set metrics sample interval.

        Args:
            value: Interval value to set.

        """
        self._metrics_sample_interval = value

    def get_webtorrent_protocols(self) -> list[Any]:
        """Get WebTorrent protocol instances.

        Returns:
            List of WebTorrent protocol instances. Returns empty list if not initialized.

        """
        if not hasattr(self, "_webtorrent_protocols"):
            return []
        return list(getattr(self, "_webtorrent_protocols", []))

    def add_webtorrent_protocol(self, protocol: Any) -> None:
        """Add WebTorrent protocol instance.

        Args:
            protocol: WebTorrent protocol instance to add.

        """
        if not hasattr(self, "_webtorrent_protocols"):
            self._webtorrent_protocols: list[Any] = []
        if protocol not in self._webtorrent_protocols:
            self._webtorrent_protocols.append(protocol)

    def remove_webtorrent_protocol(self, protocol: Any) -> None:
        """Remove WebTorrent protocol instance.

        Args:
            protocol: WebTorrent protocol instance to remove.

        """
        if hasattr(self, "_webtorrent_protocols"):
            with contextlib.suppress(ValueError):
                self._webtorrent_protocols.remove(protocol)

    def get_session_metrics(self) -> Optional[Metrics]:
        """Get session metrics collector.

        Returns:
            Metrics collector instance for accessing session metrics, or None if not initialized.

        """
        return self.metrics

    @staticmethod
    async def _resolve_torrent_stat_fields(torrent: Any) -> dict[str, Any]:
        """Collect per-torrent stats without holding the session manager lock."""
        info_obj = getattr(torrent, "info", None)
        status = getattr(info_obj, "status", None) if info_obj else None
        cached_status = getattr(torrent, "_cached_status", None)
        status_payload: Optional[dict[str, Any]] = (
            cached_status if isinstance(cached_status, dict) else None
        )
        if status is None and status_payload is not None:
            status = status_payload.get("status", "unknown")
        if status is None:
            status = "unknown"

        if not isinstance(cached_status, dict):
            get_status_fn = getattr(torrent, "get_status", None)
            if callable(get_status_fn):
                try:
                    maybe_status = get_status_fn()
                    if asyncio.iscoroutine(maybe_status):
                        maybe_status = await asyncio.wait_for(maybe_status, timeout=2.0)
                    if isinstance(maybe_status, dict):
                        status_payload = maybe_status
                        if status == "unknown":
                            status = maybe_status.get("status", "unknown")
                except (asyncio.TimeoutError, Exception):
                    status_payload = None

        progress = (
            float(status_payload.get("progress", 0.0) or 0.0)
            if isinstance(status_payload, dict)
            else float(getattr(info_obj, "progress", 0.0) or 0.0)
            if info_obj
            else 0.0
        )
        cached_peer_count: Optional[int] = None
        if isinstance(status_payload, dict):
            raw_peer_count = status_payload.get("connected_peers", None)
            if isinstance(raw_peer_count, (int, float)):
                cached_peer_count = int(raw_peer_count)
        if cached_peer_count is None:
            peer_state = getattr(torrent, "peers", None)
            if isinstance(peer_state, dict):
                raw_peer_count = peer_state.get("count", 0)
                cached_peer_count = (
                    int(raw_peer_count)
                    if isinstance(raw_peer_count, (int, float))
                    else 0
                )
            else:
                cached_peer_count = len(peer_state) if peer_state else 0

        live_down, live_up = AsyncSessionManager.live_transfer_rates(
            torrent,
            status_payload if isinstance(status_payload, dict) else None,
        )

        return {
            "status": status,
            "progress": progress,
            "download_rate": float(live_down),
            "upload_rate": float(live_up),
            "downloaded": int(getattr(torrent, "downloaded_bytes", 0) or 0),
            "uploaded": int(getattr(torrent, "uploaded_bytes", 0) or 0),
            "left": int(getattr(torrent, "left_bytes", 0) or 0),
            "connected_peers": cached_peer_count,
        }

    @staticmethod
    def _resolve_torrent_peer_manager(torrent: Any) -> Any:
        """Return the live peer manager (download_manager.peer_manager when present)."""
        download_manager = getattr(torrent, "download_manager", None)
        if download_manager is not None:
            peer_manager = getattr(download_manager, "peer_manager", None)
            if peer_manager is not None:
                return peer_manager
        return getattr(torrent, "peer_manager", None)

    @staticmethod
    def _sum_peer_transfer_rates(peer_manager: Any) -> tuple[float, float]:
        """Sum per-connection transfer rates from active/connected peers."""
        if peer_manager is None:
            return 0.0, 0.0
        get_peers = getattr(peer_manager, "get_active_peers", None)
        if not callable(get_peers):
            get_peers = getattr(peer_manager, "get_connected_peers", None)
        if not callable(get_peers):
            return 0.0, 0.0
        total_down = 0.0
        total_up = 0.0
        with contextlib.suppress(Exception):
            for conn in get_peers():
                stats = getattr(conn, "stats", None)
                if stats is None:
                    continue
                total_down += float(getattr(stats, "download_rate", 0.0) or 0.0)
                total_up += float(getattr(stats, "upload_rate", 0.0) or 0.0)
        return total_down, total_up

    @staticmethod
    def _live_torrent_progress(torrent: Any, cached_progress: float) -> float:
        """Prefer piece_manager progress over stale cached status."""
        piece_manager = getattr(torrent, "piece_manager", None)
        if piece_manager is None:
            return cached_progress
        get_progress = getattr(piece_manager, "get_download_progress", None)
        if not callable(get_progress):
            return cached_progress
        with contextlib.suppress(Exception):
            live_progress = float(get_progress())
            if live_progress > 0.0 or cached_progress <= 0.0:
                return live_progress
        return cached_progress

    @staticmethod
    def _live_torrent_byte_counters(
        torrent: Any,
        status_payload: dict[str, Any],
    ) -> dict[str, int]:
        """Derive byte counters from piece_manager when cache is empty or stale."""
        downloaded = int(status_payload.get("downloaded", 0) or 0)
        uploaded = int(status_payload.get("uploaded", 0) or 0)
        left = int(status_payload.get("left", 0) or 0)
        piece_manager = getattr(torrent, "piece_manager", None)
        if piece_manager is None:
            return {"downloaded": downloaded, "uploaded": uploaded, "left": left}
        num_pieces = int(getattr(piece_manager, "num_pieces", 0) or 0)
        if num_pieces <= 0:
            return {"downloaded": downloaded, "uploaded": uploaded, "left": left}
        piece_length = int(getattr(piece_manager, "piece_length", 16384) or 16384)
        verified_pieces = getattr(piece_manager, "verified_pieces", set())
        verified_count = len(verified_pieces) if verified_pieces else 0
        live_downloaded = verified_count * piece_length
        pieces_list = getattr(piece_manager, "pieces", None)
        if (
            verified_count == num_pieces
            and isinstance(pieces_list, (list, tuple))
            and pieces_list
        ):
            last_idx = num_pieces - 1
            if last_idx < len(pieces_list):
                last_piece_len = int(
                    getattr(pieces_list[last_idx], "length", piece_length)
                    or piece_length
                )
                live_downloaded = (num_pieces - 1) * piece_length + last_piece_len
        downloaded = max(downloaded, live_downloaded)
        info_obj = getattr(torrent, "info", None)
        total_size = int(status_payload.get("total_size", 0) or 0)
        if total_size <= 0 and info_obj is not None:
            total_size = int(getattr(info_obj, "total_size", 0) or 0)
        if total_size > 0:
            left = max(0, total_size - downloaded)
        return {"downloaded": downloaded, "uploaded": uploaded, "left": left}

    @staticmethod
    def _sanitize_torrent_progress(
        progress: float,
        *,
        status: str,
        downloaded: int,
        pieces_total: int = 0,
        metadata_incomplete: bool = False,
    ) -> float:
        """Clamp impossible 100% progress for metadata-pending or untouched torrents."""
        if metadata_incomplete and progress >= 1.0:
            return 0.0
        if (
            status in ("downloading", "checking", "starting", "unknown")
            and progress >= 1.0
            and downloaded == 0
            and pieces_total == 0
        ):
            return 0.0
        return max(0.0, min(1.0, float(progress)))

    @staticmethod
    def live_transfer_rates(
        torrent: Any,
        status_payload: Optional[dict[str, Any]],
    ) -> tuple[float, float]:
        """Read download/upload rates from cache, falling back to live peer stats."""
        download_rate = 0.0
        upload_rate = 0.0
        if isinstance(status_payload, dict):
            download_rate = float(status_payload.get("download_rate", 0.0) or 0.0)
            upload_rate = float(status_payload.get("upload_rate", 0.0) or 0.0)
        if download_rate == 0.0 and upload_rate == 0.0:
            download_manager = getattr(torrent, "download_manager", None)
            calculate_rates = (
                getattr(download_manager, "_calculate_rates", None)
                if download_manager is not None
                else None
            )
            if callable(calculate_rates):
                with contextlib.suppress(Exception):
                    live_down, live_up = calculate_rates()
                    download_rate = float(live_down or 0.0)
                    upload_rate = float(live_up or 0.0)
        if download_rate == 0.0 and upload_rate == 0.0:
            peer_manager = AsyncSessionManager._resolve_torrent_peer_manager(torrent)
            live_down, live_up = AsyncSessionManager._sum_peer_transfer_rates(
                peer_manager,
            )
            download_rate = float(live_down or 0.0)
            upload_rate = float(live_up or 0.0)
        if (
            download_rate == 0.0
            and upload_rate == 0.0
            and hasattr(torrent, "_status_metric")
        ):
            download_rate = float(torrent._status_metric("download_rate", 0.0))
            upload_rate = float(torrent._status_metric("upload_rate", 0.0))
        return download_rate, upload_rate

    @staticmethod
    def _resolve_torrent_stat_fields_fast(torrent: Any) -> dict[str, Any]:
        """Collect per-torrent stats without awaiting session status aggregation.

        Used by IPC/dashboard endpoints so health checks and hydration never
        block on ``session.get_status()`` while the daemon is busy.
        """
        info_obj = getattr(torrent, "info", None)
        cached_status = getattr(torrent, "_cached_status", None)
        status_payload: dict[str, Any] = (
            cached_status if isinstance(cached_status, dict) else {}
        )
        status = getattr(info_obj, "status", None) if info_obj else None
        if status is None:
            status = status_payload.get("status", "unknown")

        progress = float(
            status_payload.get("progress", 0.0) or 0.0
            if status_payload
            else getattr(info_obj, "progress", 0.0) or 0.0
            if info_obj
            else 0.0
        )

        piece_manager = getattr(torrent, "piece_manager", None)
        pieces_total = int(getattr(piece_manager, "num_pieces", 0) or 0)
        if pieces_total <= 0 and info_obj is not None:
            pieces_total = int(getattr(info_obj, "num_pieces", 0) or 0)
        verified_set = getattr(piece_manager, "verified_pieces", None)
        if isinstance(verified_set, (set, frozenset, list, tuple)):
            pieces_completed = len(verified_set)
        else:
            raw_completed = (
                status_payload.get("pieces_completed", 0) if status_payload else 0
            )
            pieces_completed = (
                int(raw_completed) if isinstance(raw_completed, (int, float)) else 0
            )

        metadata_incomplete = bool(
            getattr(piece_manager, "_metadata_incomplete", False)
        )
        if not metadata_incomplete and hasattr(torrent, "_metadata_is_incomplete"):
            with contextlib.suppress(Exception):
                metadata_incomplete = bool(torrent._metadata_is_incomplete())

        progress = AsyncSessionManager._live_torrent_progress(torrent, progress)
        byte_counters = AsyncSessionManager._live_torrent_byte_counters(
            torrent,
            status_payload,
        )
        downloaded = byte_counters["downloaded"]
        progress = AsyncSessionManager._sanitize_torrent_progress(
            progress,
            status=str(status),
            downloaded=downloaded,
            pieces_total=pieces_total,
            metadata_incomplete=metadata_incomplete,
        )

        total_size = int(getattr(info_obj, "total_size", 0) or 0) if info_obj else 0
        if total_size <= 0 and status_payload:
            raw_total = status_payload.get("total_size", 0)
            if isinstance(raw_total, (int, float)):
                total_size = int(raw_total)
        if (
            total_size <= 0
            and (byte_counters["downloaded"] + byte_counters["left"]) > 0
            and not metadata_incomplete
        ):
            total_size = int(byte_counters["downloaded"] + byte_counters["left"])

        cached_peer_count: Optional[int] = None
        if status_payload:
            raw_peer_count = status_payload.get("connected_peers")
            if isinstance(raw_peer_count, (int, float)):
                cached_peer_count = int(raw_peer_count)

        peer_manager = AsyncSessionManager._resolve_torrent_peer_manager(torrent)
        active_peer_objs: Optional[list[Any]] = None
        if peer_manager is not None:
            get_active = getattr(peer_manager, "get_active_peers", None)
            if callable(get_active):
                with contextlib.suppress(Exception):
                    res_peers = get_active()
                    if isinstance(res_peers, (list, tuple, set)):
                        active_peer_objs = list(res_peers)
            if cached_peer_count is None:
                if active_peer_objs is not None:
                    cached_peer_count = len(active_peer_objs)
                else:
                    connections = getattr(peer_manager, "connections", None)
                    if isinstance(connections, dict):
                        cached_peer_count = len(connections)
        if cached_peer_count is None:
            peer_state = getattr(torrent, "peers", None)
            if isinstance(peer_state, dict):
                raw_peer_count = peer_state.get("count", 0)
                cached_peer_count = (
                    int(raw_peer_count)
                    if isinstance(raw_peer_count, (int, float))
                    else 0
                )
            else:
                cached_peer_count = len(peer_state) if peer_state else 0

        def _payload_count(key: str) -> int:
            if not status_payload:
                return 0
            val = status_payload.get(key, 0)
            return int(val) if isinstance(val, (int, float)) else 0

        if active_peer_objs is not None:
            active_peers_count = len(active_peer_objs)
            seeds_connected = 0
            requestable_peers = 0
            productive_peers = 0
            for p in active_peer_objs:
                ps = getattr(p, "peer_state", None)
                is_seed = bool(
                    getattr(p, "is_seed", False) is True
                    or (ps is not None and getattr(ps, "is_seed", False) is True)
                )
                if not is_seed and pieces_total > 0:
                    p_pieces = getattr(ps, "pieces", None) if ps is not None else None
                    if (
                        isinstance(p_pieces, (set, frozenset))
                        and len(p_pieces) >= pieces_total
                    ):
                        is_seed = True
                if is_seed:
                    seeds_connected += 1
                choking = getattr(p, "peer_choking", None)
                if choking is None and ps is not None:
                    choking = getattr(
                        ps, "peer_choking", getattr(ps, "is_choked", True)
                    )
                if choking is False:
                    requestable_peers += 1
                else:
                    fast = (
                        getattr(ps, "bep6_allowed_fast_pieces", None)
                        if ps is not None
                        else None
                    )
                    if isinstance(fast, (set, frozenset)) and len(fast) > 0:
                        requestable_peers += 1
                p_stats = getattr(p, "stats", None)
                stat_rate = (
                    getattr(p_stats, "download_rate", 0.0)
                    if p_stats is not None
                    else 0.0
                )
                conn_rate = getattr(p, "download_rate", 0.0)
                p_rate = max(
                    float(stat_rate) if isinstance(stat_rate, (int, float)) else 0.0,
                    float(conn_rate) if isinstance(conn_rate, (int, float)) else 0.0,
                )
                if p_rate > 0.0:
                    productive_peers += 1
        else:
            active_peers_count = _payload_count("active_peers")
            seeds_connected = _payload_count("seeds_connected")
            requestable_peers = _payload_count("requestable_peers")
            productive_peers = _payload_count("productive_peers")

        download_rate, upload_rate = AsyncSessionManager.live_transfer_rates(
            torrent,
            status_payload,
        )

        return {
            "status": status,
            "progress": progress,
            "download_rate": download_rate,
            "upload_rate": upload_rate,
            "downloaded": byte_counters["downloaded"],
            "uploaded": byte_counters["uploaded"],
            "left": byte_counters["left"],
            "total_size": total_size,
            "pieces_completed": pieces_completed,
            "pieces_total": pieces_total,
            "connected_peers": cached_peer_count,
            "active_peers": active_peers_count,
            "seeds_connected": seeds_connected,
            "requestable_peers": requestable_peers,
            "productive_peers": productive_peers,
            "is_private": bool(
                getattr(torrent, "is_private", False) is True
                or (
                    status_payload.get("is_private", False) if status_payload else False
                )
            ),
            "output_dir": str(getattr(torrent, "output_dir", "") or ""),
            "torrent_file_path": getattr(torrent, "torrent_file_path", None),
            "magnet_uri": getattr(torrent, "magnet_uri", None),
            "added_time": float(
                getattr(info_obj, "added_time", time.time())
                if info_obj
                else time.time()
            ),
        }

    @staticmethod
    def derive_global_stats_from_summaries(
        summaries: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Aggregate global stats from lightweight per-torrent summaries."""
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

        for summary in summaries.values():
            if not isinstance(summary, dict):
                continue
            status = str(summary.get("status", "unknown"))
            if status == "paused":
                num_paused += 1
            elif status == "seeding":
                num_seeding += 1
            elif status in ("downloading", "starting"):
                num_active += 1

            total_download_rate += float(summary.get("download_rate", 0.0) or 0.0)
            total_upload_rate += float(summary.get("upload_rate", 0.0) or 0.0)
            total_progress += float(summary.get("progress", 0.0) or 0.0)
            total_downloaded += int(summary.get("downloaded", 0) or 0)
            total_uploaded += int(summary.get("uploaded", 0) or 0)
            total_left += int(summary.get("left", 0) or 0)
            connected_peers += int(summary.get("connected_peers", 0) or 0)

        num_torrents = len(summaries)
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

    async def _build_torrent_status_summary(self, session: Any) -> dict[str, Any]:
        """Build a lightweight torrent status dict without full status aggregation."""
        fields = self._resolve_torrent_stat_fields_fast(session)
        info_obj = getattr(session, "info", None)
        cached_status = getattr(session, "_cached_status", None)
        status_payload = cached_status if isinstance(cached_status, dict) else {}

        name = getattr(info_obj, "name", "Unknown") if info_obj else "Unknown"
        info_hash_hex = info_obj.info_hash.hex() if info_obj else ""

        def _payload_int(key: str, default: int = 0) -> int:
            raw = status_payload.get(key, default)
            return int(raw) if isinstance(raw, (int, float)) else default

        def _payload_float(key: str, default: float = 0.0) -> float:
            raw = status_payload.get(key, default)
            return float(raw) if isinstance(raw, (int, float)) else default

        return {
            "info_hash": info_hash_hex,
            "name": name,
            "status": fields["status"],
            "progress": fields["progress"],
            "download_rate": fields["download_rate"],
            "upload_rate": fields["upload_rate"],
            "connected_peers": fields["connected_peers"],
            "active_peers": _payload_int("active_peers"),
            "downloaded": fields["downloaded"],
            "uploaded": fields["uploaded"],
            "left": fields["left"],
            "total_size": _payload_int(
                "total_size",
                int(getattr(info_obj, "total_size", 0) or 0) if info_obj else 0,
            ),
            "pieces_completed": _payload_int("pieces_completed"),
            "pieces_total": _payload_int(
                "pieces_total",
                int(getattr(info_obj, "num_pieces", 0) or 0) if info_obj else 0,
            ),
            "is_private": bool(
                status_payload.get(
                    "is_private",
                    getattr(session, "is_private", False),
                )
            ),
            "output_dir": status_payload.get("output_dir")
            or getattr(info_obj, "output_dir", None),
            "tracker_status": status_payload.get("tracker_status")
            or getattr(session, "_tracker_connection_status", None),
            "last_tracker_error": status_payload.get("last_tracker_error")
            or getattr(session, "_last_tracker_error", None),
            "last_error": status_payload.get("last_error")
            or getattr(session, "_last_error", None),
            "productive_peers": _payload_int("productive_peers"),
            "requestable_peers": _payload_int("requestable_peers"),
            "handshake_complete_peers": _payload_int("handshake_complete_peers"),
            "extension_capable_peers": _payload_int("extension_capable_peers"),
            "metadata_capable_peers": _payload_int("metadata_capable_peers"),
            "hash_verification_failures": _payload_int("hash_verification_failures"),
            "added_time": _payload_float(
                "added_time",
                float(getattr(info_obj, "added_time", time.time()) or time.time())
                if info_obj
                else time.time(),
            ),
            "download_complete": bool(
                status_payload.get("download_complete", fields["progress"] >= 1.0)
            ),
        }

    async def acquire_lock_timed(self, timeout: float = 2.0) -> bool:
        """Acquire ``self.lock`` with a timeout (public API for IPC/state save)."""
        return await self._acquire_lock(timeout)

    def release_manager_lock(self) -> None:
        """Release ``self.lock`` when held by the current task."""
        self._release_lock()

    async def _acquire_lock(self, timeout: float = 2.0) -> bool:
        """Acquire ``self.lock`` with a timeout without leaking ownership on race."""
        acquire_task = asyncio.ensure_future(self.lock.acquire())
        try:
            await asyncio.wait_for(asyncio.shield(acquire_task), timeout=timeout)
        except asyncio.TimeoutError:
            if acquire_task.done():
                if not acquire_task.cancelled() and acquire_task.exception() is None:
                    self._lock_owner = asyncio.current_task()
                    return True
            else:
                acquire_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await acquire_task
                if (
                    acquire_task.done()
                    and not acquire_task.cancelled()
                    and acquire_task.exception() is None
                ):
                    self.lock.release()
            self.logger.warning(
                "Session manager lock acquire timed out after %.1fs",
                timeout,
            )
            return False
        except BaseException:
            if not acquire_task.done():
                acquire_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await acquire_task
            if (
                acquire_task.done()
                and not acquire_task.cancelled()
                and acquire_task.exception() is None
            ):
                self.lock.release()
            raise
        self._lock_owner = asyncio.current_task()
        return True

    def _release_lock(self) -> None:
        """Release ``self.lock`` only when held by the current task (or unowned)."""
        if not self.lock.locked():
            self._lock_owner = None
            return
        owner = getattr(self, "_lock_owner", None)
        current = asyncio.current_task()
        if owner is None or owner is current:
            self._lock_owner = None
            self.lock.release()

    async def get_torrent_count_fast(self, timeout: float = 1.0) -> int:
        """Return torrent count without blocking IPC when the manager lock is busy."""
        if await self._acquire_lock(timeout):
            try:
                return len(self.torrents)
            finally:
                self._release_lock()
        return len(self._ipc_summaries_cache)

    async def get_status_summaries_light(self) -> dict[str, Any]:
        """Minimal per-torrent summaries for IPC first-paint (no heavy fields)."""
        sessions: list[tuple[bytes, AsyncTorrentSession]] = []
        if await self._acquire_lock(2.0):
            try:
                sessions = list(self.torrents.items())
            finally:
                self._release_lock()
        elif self._ipc_summaries_cache:
            return dict(self._ipc_summaries_cache)

        status_dict: dict[str, Any] = {}
        for info_hash, session in sessions:
            fields = self._resolve_torrent_stat_fields_fast(session)
            info_obj = getattr(session, "info", None)
            status_dict[info_hash.hex()] = {
                "info_hash": info_hash.hex(),
                "name": getattr(info_obj, "name", "Unknown") if info_obj else "Unknown",
                **fields,
            }
        if status_dict:
            self._ipc_summaries_cache = dict(status_dict)
        return status_dict

    async def get_status_summaries(self) -> dict[str, Any]:
        """Get lightweight status for all torrents (IPC/dashboard safe)."""
        sessions: list[tuple[bytes, Any]] = []
        if await self._acquire_lock(2.0):
            try:
                sessions = list(self.torrents.items())
            finally:
                self._release_lock()
        elif self._ipc_summaries_cache:
            return dict(self._ipc_summaries_cache)
        else:
            return {}

        status_dict: dict[str, Any] = {}
        for info_hash, session in sessions:
            try:
                status_dict[info_hash.hex()] = await self._build_torrent_status_summary(
                    session
                )
            except Exception as exc:
                self.logger.debug(
                    "Error building lightweight status for torrent %s: %s",
                    info_hash.hex(),
                    exc,
                )
                status_dict[info_hash.hex()] = {
                    "info_hash": info_hash.hex(),
                    "name": "Unknown",
                    "status": "error",
                    "error": str(exc),
                }
        return status_dict

    async def get_global_stats(self) -> dict[str, Any]:
        """Get global statistics across all torrents.

        Returns:
            Dictionary with aggregated stats including:
            - num_torrents: Total number of torrents
            - num_active: Number of active (downloading) torrents
            - num_paused: Number of paused torrents
            - num_seeding: Number of seeding torrents
            - download_rate: Total download rate across all torrents
            - upload_rate: Total upload rate across all torrents
            - average_progress: Average progress across all torrents
            - total_downloaded: Total bytes downloaded
            - total_uploaded: Total bytes uploaded

        """
        sessions: list[AsyncTorrentSession] = []
        if await self._acquire_lock(2.0):
            try:
                sessions = list(self.torrents.values())
            finally:
                self._release_lock()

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

        if sessions:
            for torrent in sessions:
                fields = self._resolve_torrent_stat_fields_fast(torrent)
                status = fields["status"]
                if status == "paused":
                    num_paused += 1
                elif status == "seeding":
                    num_seeding += 1
                elif status in ("downloading", "starting"):
                    num_active += 1

                total_download_rate += fields["download_rate"]
                total_upload_rate += fields["upload_rate"]
                total_progress += fields["progress"]
                total_downloaded += fields["downloaded"]
                total_uploaded += fields["uploaded"]
                total_left += fields["left"]
                connected_peers += fields["connected_peers"]
            num_torrents = len(sessions)
        elif self._ipc_summaries_cache:
            for summary in self._ipc_summaries_cache.values():
                if not isinstance(summary, dict):
                    continue
                status = str(summary.get("status", "unknown"))
                if status == "paused":
                    num_paused += 1
                elif status == "seeding":
                    num_seeding += 1
                elif status in ("downloading", "starting"):
                    num_active += 1
                total_download_rate += float(summary.get("download_rate", 0.0) or 0.0)
                total_upload_rate += float(summary.get("upload_rate", 0.0) or 0.0)
                total_progress += float(summary.get("progress", 0.0) or 0.0)
                total_downloaded += int(summary.get("downloaded", 0) or 0)
                total_uploaded += int(summary.get("uploaded", 0) or 0)
                total_left += int(summary.get("left", 0) or 0)
                connected_peers += int(summary.get("connected_peers", 0) or 0)
            num_torrents = len(self._ipc_summaries_cache)
        else:
            num_torrents = 0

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

    async def get_inbound_unknown_info_hash_metrics(self) -> dict[str, int]:
        """Merge unknown inbound info-hash observation counts from all TCP listeners.

        Each ``AsyncTorrentSession`` may own an ``IncomingPeerServer``; counts use
        16-character hex prefix keys (see :meth:`IncomingPeerServer.get_inbound_unknown_info_hash_metrics`).
        """
        async with self.lock:
            sessions = list(self.torrents.values())
        merged: dict[str, int] = {}
        for torrent in sessions:
            tcp = getattr(torrent, "tcp_server", None)
            if tcp is None:
                continue
            getter = getattr(tcp, "get_inbound_unknown_info_hash_metrics", None)
            if not callable(getter):
                continue
            try:
                snap = getter()
            except Exception:
                self.logger.debug(
                    "get_inbound_unknown_info_hash_metrics: snapshot failed for a session",
                    exc_info=True,
                )
                continue
            if not isinstance(snap, dict):
                continue
            for key, val in snap.items():
                try:
                    k = str(key)
                    merged[k] = merged.get(k, 0) + int(val)
                except (TypeError, ValueError):
                    continue
        return merged

    async def get_status(self) -> dict[str, Any]:
        """Get status for all torrents.

        Returns:
            Dictionary mapping info_hash (hex) to status dict for each torrent

        """
        async with self.lock:
            sessions = list(self.torrents.items())
        status_dict: dict[str, Any] = {}
        for info_hash, session in sessions:
            try:
                status = await session.get_status()
                status_dict[info_hash.hex()] = status
            except Exception as e:
                self.logger.exception(
                    "Error getting status for torrent %s", info_hash.hex()
                )
                status_dict[info_hash.hex()] = {
                    "error": str(e),
                    "status": "error",
                }
        return status_dict

    async def get_torrent_status(self, info_hash_hex: str) -> Optional[dict[str, Any]]:
        """Get status for a specific torrent.

        Args:
            info_hash_hex: Info hash as hex string

        Returns:
            Status dictionary or None if torrent not found

        """
        try:
            if len(info_hash_hex) != 40:
                return None
            info_hash = bytes.fromhex(info_hash_hex)
        except (ValueError, TypeError):
            return None

        async with self.lock:
            session = self.torrents.get(info_hash)
            if not session:
                return None

        try:
            return await session.get_status()
        except Exception as e:
            self.logger.exception("Error getting status for torrent %s", info_hash_hex)
            return {"error": str(e), "status": "error"}

    async def get_session_for_info_hash(
        self,
        info_hash: Union[bytes, Any],
    ) -> Optional[AsyncTorrentSession]:
        """Return the torrent session for the given info hash, or None.

        Used by the TCP server (and other inbound connection handlers) to resolve
        an incoming peer connection to the correct session. Safe to call from
        any task; uses the manager lock for consistency.

        Args:
            info_hash: Info hash bytes, or ParsedInboundPlainHandshake carrying hash bytes.

        Returns:
            The AsyncTorrentSession for that torrent, or None if not found.
        """
        async with self.lock:
            candidates = self._extract_inbound_info_hash_candidates(info_hash)
            for candidate in candidates:
                session = self.torrents.get(candidate)
                if session is not None:
                    return session
            for session in self.torrents.values():
                if self._session_matches_inbound_info_hash_candidates(
                    session,
                    candidates,
                ):
                    return session
            return None

    async def metadata_pending_for_info_hash(
        self,
        info_hash: Union[bytes, Any],
    ) -> bool:
        """True if a registered session for this hash still lacks complete torrent metadata.

        Used by inbound connection policy (e.g. longer registration wait for magnet
        metadata resolution). Lock-safe; only reads ``torrents`` under the manager lock.

        """
        async with self.lock:
            candidates = self._extract_inbound_info_hash_candidates(info_hash)
            if not candidates:
                return False
            for candidate in candidates:
                session = self.torrents.get(candidate)
                if session is not None:
                    return session._metadata_is_incomplete()
            for session in self.torrents.values():
                if self._session_matches_inbound_info_hash_candidates(
                    session,
                    candidates,
                ):
                    return session._metadata_is_incomplete()
            return False

    @staticmethod
    def _extract_inbound_info_hash_candidates(
        info_hash: Union[bytes, Any],
    ) -> list[bytes]:
        """Extract one or more candidate lookup keys from info hash inputs."""
        candidates: list[bytes] = []
        if isinstance(info_hash, (bytes, bytearray)):
            if len(info_hash) in (20, 32):
                candidates.append(bytes(info_hash))
            return candidates

        info_hash_v1 = getattr(info_hash, "info_hash_v1", None)
        info_hash_v2 = getattr(info_hash, "info_hash_v2", None)

        if isinstance(info_hash_v1, (bytes, bytearray)):
            candidates.append(bytes(info_hash_v1))
        if isinstance(info_hash_v2, (bytes, bytearray)):
            candidates.append(bytes(info_hash_v2))
        return candidates

    def _session_matches_inbound_info_hash_candidates(
        self,
        session: AsyncTorrentSession,
        candidates: list[bytes],
    ) -> bool:
        """True if any inbound candidate matches session primary or TorrentInfo v1/v2."""
        if not candidates:
            return False
        cand_set = frozenset(candidates)
        try:
            primary = session.info.info_hash
        except Exception:
            primary = None
        if primary is not None and primary in cand_set:
            return True
        td = session.torrent_data
        if isinstance(td, dict):
            raw_ih = td.get("info_hash")
            if isinstance(raw_ih, (bytes, bytearray)):
                b = bytes(raw_ih)
                if b in cand_set:
                    return True
        get_ti = getattr(session, "_get_torrent_info", None)
        if not callable(get_ti):
            return False
        try:
            ti = get_ti(session.torrent_data)
        except Exception:
            return False
        if ti is None:
            return False
        v2 = getattr(ti, "info_hash_v2", None)
        if isinstance(v2, (bytes, bytearray)) and bytes(v2) in cand_set:
            return True
        v1 = getattr(ti, "info_hash_v1", None)
        return isinstance(v1, (bytes, bytearray)) and bytes(v1) in cand_set

    async def rehash_torrent(self, info_hash: str) -> bool:
        """Rehash all pieces for a torrent.

        Args:
            info_hash: Torrent info hash as hex string

        Returns:
            True if rehash succeeded, False otherwise (invalid hash, torrent not found,
            missing piece_manager, or verification failed)

        """
        # Validate and convert hex string to bytes
        try:
            if len(info_hash) != 40:
                return False
            info_hash_bytes = bytes.fromhex(info_hash)
        except (ValueError, TypeError):
            return False

        # Find torrent session
        async with self.lock:
            session = self.torrents.get(info_hash_bytes)
            if not session:
                return False

            # Get piece_manager
            piece_manager = getattr(session, "piece_manager", None)
            if piece_manager is None:
                return False

        # Check if verify_all_pieces method exists
        verify_method = getattr(piece_manager, "verify_all_pieces", None)
        if verify_method is None:
            return False

        # Call verify_all_pieces (handle both async and sync)
        try:
            if asyncio.iscoroutinefunction(verify_method):
                result = await verify_method()
            else:
                result = verify_method()
            # Return True if verification succeeded (result is truthy)
            return bool(result)
        except Exception:
            self.logger.exception("Error rehashing torrent %s", info_hash)
            return False

    async def refresh_pex(self, info_hash_hex: str) -> bool:
        """Refresh PEX (Peer Exchange) for a torrent.

        Args:
            info_hash_hex: Info hash in hex format

        Returns:
            True if PEX refresh was triggered, False if torrent not found or PEX not available

        """
        try:
            info_hash = bytes.fromhex(info_hash_hex)
        except ValueError:
            self.logger.debug("Invalid info_hash format: %s", info_hash_hex)
            return False

        async with self.lock:
            session = self.torrents.get(info_hash)
            if not session:
                self.logger.debug("Torrent not found: %s", info_hash_hex)
                return False

            # Check if session has PEX manager
            pex_manager = getattr(session, "pex_manager", None)
            if not pex_manager:
                self.logger.debug(
                    "PEX manager not available for torrent: %s", info_hash_hex
                )
                return False

        # Trigger PEX refresh
        try:
            if hasattr(pex_manager, "refresh"):
                if asyncio.iscoroutinefunction(pex_manager.refresh):
                    await pex_manager.refresh()
                else:
                    pex_manager.refresh()
                return True
            self.logger.debug("PEX manager has no refresh method: %s", info_hash_hex)
            return False
        except Exception:
            self.logger.exception("Failed to refresh PEX for torrent %s", info_hash_hex)
            return False

    async def checkpoint_backup_torrent(
        self, info_hash_hex: str, destination: Union[Path, str]
    ) -> bool:
        """Backup checkpoint for a torrent.

        Args:
            info_hash_hex: Info hash in hex format
            destination: Path where checkpoint backup should be saved

        Returns:
            True if backup succeeded, False if torrent not found or backup failed

        """
        try:
            info_hash = bytes.fromhex(info_hash_hex)
        except ValueError:
            self.logger.debug("Invalid info_hash format: %s", info_hash_hex)
            return False

        async with self.lock:
            session = self.torrents.get(info_hash)
            if not session:
                self.logger.debug("Torrent not found: %s", info_hash_hex)
                return False

            # Check if session has checkpoint manager
            checkpoint_manager = getattr(session, "checkpoint_manager", None)
            if not checkpoint_manager:
                self.logger.debug(
                    "Checkpoint manager not available for torrent: %s", info_hash_hex
                )
                return False

        # Trigger checkpoint backup
        try:
            dest_path = Path(destination)
            if hasattr(checkpoint_manager, "backup_checkpoint"):
                if asyncio.iscoroutinefunction(checkpoint_manager.backup_checkpoint):
                    await checkpoint_manager.backup_checkpoint(info_hash, dest_path)
                else:
                    checkpoint_manager.backup_checkpoint(info_hash, dest_path)
                return True
            self.logger.debug(
                "Checkpoint manager has no backup_checkpoint method: %s", info_hash_hex
            )
            return False
        except Exception:
            self.logger.exception(
                "Failed to backup checkpoint for torrent %s", info_hash_hex
            )
            return False

    def _aggregate_torrent_stats(self) -> dict[str, Any]:
        """Aggregate statistics from all torrents.

        Delegates to ManagerBackgroundTasks._aggregate_torrent_stats() for
        API compatibility with integration tests.

        Returns:
            Dictionary with aggregated statistics including:
            - total_torrents: Total number of torrents
            - total_downloaded: Total bytes downloaded
            - total_uploaded: Total bytes uploaded
            - total_left: Total bytes remaining
            - total_peers: Total number of peers
            - total_download_rate: Total download rate
            - total_upload_rate: Total upload rate
            - timestamp: Current timestamp

        """
        return self.background_tasks._aggregate_torrent_stats()

    async def validate_checkpoint(self, checkpoint: TorrentCheckpoint) -> bool:
        """Validate checkpoint integrity via checkpoint operations delegate."""
        return await self.checkpoint_ops.validate(checkpoint)

    async def resume_from_checkpoint(
        self,
        info_hash: bytes,
        checkpoint: TorrentCheckpoint,
        torrent_path: Optional[str] = None,
    ) -> str:
        """Resume torrent from checkpoint via checkpoint operations delegate."""
        if not await self.validate_checkpoint(checkpoint):
            invalid_checkpoint_error = "Invalid checkpoint"
            raise ValidationError(invalid_checkpoint_error)
        return await self.checkpoint_ops.resume_from_checkpoint(
            info_hash, checkpoint, torrent_path
        )

    async def find_checkpoint_by_name(self, name: str) -> Optional[TorrentCheckpoint]:
        """Find checkpoint by torrent name with robust load-error handling."""
        checkpoint_manager = getattr(self, "checkpoint_manager", None)
        if checkpoint_manager is None:
            checkpoint_manager = CheckpointManager(self.config.disk)

        checkpoints = await checkpoint_manager.list_checkpoints()
        for checkpoint_info in checkpoints:
            try:
                checkpoint = await checkpoint_manager.load_checkpoint(
                    checkpoint_info.info_hash,
                )
                if checkpoint and checkpoint.torrent_name == name:
                    return checkpoint
            except Exception as e:
                self.logger.warning(
                    "Failed to load checkpoint %s: %s",
                    checkpoint_info.info_hash.hex(),
                    e,
                )
        return None

    async def _cleanup_loop(self) -> None:
        """Compatibility alias for manager cleanup loop."""
        await self.background_tasks.cleanup_loop()

    async def _metrics_loop(self) -> None:
        """Compatibility alias for manager metrics loop."""
        await self.background_tasks.metrics_loop()

    async def _emit_global_metrics(self, stats: dict[str, Any]) -> None:
        """Compatibility alias for metrics emission hook."""
        await self.background_tasks._emit_global_metrics(stats)

    def status(self) -> dict[str, Any]:
        """Synchronous status wrapper for backwards compatibility."""
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop and running_loop.is_running():
            # Avoid nested event-loop execution in the same thread.
            return {}

        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            return loop.run_until_complete(self.get_status())
        finally:
            asyncio.set_event_loop(None)
            loop.close()


# Alias for backward compatibility - to be deprecated
SessionManager = AsyncSessionManager
