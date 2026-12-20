"""Session adapters for command executor.

Provides adapters that abstract local session vs daemon session (IPC client).
"""

from __future__ import annotations

import logging
import mimetypes
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

try:
    import aiohttp
except ImportError:
    aiohttp = None  # type: ignore[assignment, misc]

from ccbt.config.config import get_config
from ccbt.daemon.ipc_protocol import (
    FileInfo,
    FileListResponse,
    MediaStreamStartResponse,
    MediaStreamStatusResponse,
)
from ccbt.models import AddXetFolderResult
from ccbt.utils.media_launcher import launch_media_player

if TYPE_CHECKING:
    from ccbt.daemon.ipc_protocol import (
        NATStatusResponse,
        ProtocolInfo,
        QueueListResponse,
        ScrapeListResponse,
        ScrapeResult,
        TorrentStatusResponse,
    )


def _safe_error_str(exc: Exception) -> str:
    """Safely convert exception to string, handling malformed exceptions.

    Args:
        exc: Exception to convert

    Returns:
        String representation of exception, or fallback message

    """
    try:
        return str(exc)
    except (AttributeError, Exception):
        try:
            return repr(exc)
        except (AttributeError, Exception):
            return f"{type(exc).__name__} (unable to stringify)"


_MEDIA_EXTENSIONS = {
    ".avi",
    ".flac",
    ".m4a",
    ".mkv",
    ".mov",
    ".mp3",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".ogg",
    ".opus",
    ".wav",
    ".webm",
}


def _guess_media_metadata(file_path: str) -> tuple[Optional[str], bool]:
    """Return a best-effort MIME type and media-file flag."""
    mime_type, _encoding = mimetypes.guess_type(file_path)
    suffix = Path(file_path).suffix.lower()
    is_media = bool(
        suffix in _MEDIA_EXTENSIONS
        or (mime_type is not None and mime_type.startswith(("audio/", "video/")))
    )
    return mime_type, is_media


class SessionAdapter(ABC):
    """Abstract interface for session adapters.

    Provides unified interface for both local and daemon sessions.

    Note: All info_hash parameters and return values use hex strings (e.g., "a1b2c3..."),
    not bytes. Internal implementations may convert between hex strings and bytes as needed.
    """

    @abstractmethod
    async def add_torrent(
        self,
        path_or_magnet: str,
        output_dir: Optional[str] = None,
        resume: bool = False,
    ) -> str:
        """Add torrent or magnet.

        Args:
            path_or_magnet: Torrent file path or magnet URI
            output_dir: Optional output directory override
            resume: Whether to resume from checkpoint

        Returns:
            Info hash (hex string)

        """

    @abstractmethod
    async def remove_torrent(self, info_hash: str) -> bool:
        """Remove torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            True if removed, False otherwise

        """

    @abstractmethod
    async def list_torrents(self) -> list[TorrentStatusResponse]:
        """List all torrents.

        Returns:
            List of torrent status responses

        """

    @abstractmethod
    async def get_torrent_status(
        self, info_hash: str
    ) -> Optional[TorrentStatusResponse]:
        """Get torrent status.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            Torrent status response or None if not found

        """

    @abstractmethod
    async def pause_torrent(self, info_hash: str) -> bool:
        """Pause torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            True if paused, False otherwise

        """

    @abstractmethod
    async def resume_torrent(self, info_hash: str) -> bool:
        """Resume torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            True if resumed, False otherwise

        """

    @abstractmethod
    async def cancel_torrent(self, info_hash: str) -> bool:
        """Cancel torrent (pause but keep in session).

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            True if cancelled, False otherwise

        """

    @abstractmethod
    async def force_start_torrent(self, info_hash: str) -> bool:
        """Force start torrent (bypass queue limits).

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            True if force started, False otherwise

        """

    @abstractmethod
    async def get_torrent_files(self, info_hash: str) -> FileListResponse:
        """Get file list for a torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            File list response

        """

    @abstractmethod
    async def select_files(
        self, info_hash: str, file_indices: list[int]
    ) -> dict[str, Any]:
        """Select files for download.

        Args:
            info_hash: Torrent info hash (hex string)
            file_indices: List of file indices to select

        Returns:
            Response dict

        """

    @abstractmethod
    async def deselect_files(
        self, info_hash: str, file_indices: list[int]
    ) -> dict[str, Any]:
        """Deselect files.

        Args:
            info_hash: Torrent info hash (hex string)
            file_indices: List of file indices to deselect

        Returns:
            Response dict

        """

    @abstractmethod
    async def set_file_priority(
        self,
        info_hash: str,
        file_index: int,
        priority: str,
    ) -> dict[str, Any]:
        """Set file priority.

        Args:
            info_hash: Torrent info hash (hex string)
            file_index: File index
            priority: Priority level

        Returns:
            Response dict

        """

    @abstractmethod
    async def verify_files(self, info_hash: str) -> dict[str, Any]:
        """Verify torrent files.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            Response dict

        """

    @abstractmethod
    async def get_queue(self) -> QueueListResponse:
        """Get queue status.

        Returns:
            Queue list response

        """

    @abstractmethod
    async def add_to_queue(self, info_hash: str, priority: str) -> dict[str, Any]:
        """Add torrent to queue.

        Args:
            info_hash: Torrent info hash (hex string)
            priority: Priority level

        Returns:
            Response dict

        """

    @abstractmethod
    async def remove_from_queue(self, info_hash: str) -> dict[str, Any]:
        """Remove torrent from queue.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            Response dict

        """

    @abstractmethod
    async def move_in_queue(self, info_hash: str, new_position: int) -> dict[str, Any]:
        """Move torrent in queue.

        Args:
            info_hash: Torrent info hash (hex string)
            new_position: New position in queue

        Returns:
            Response dict

        """

    @abstractmethod
    async def clear_queue(self) -> dict[str, Any]:
        """Clear queue.

        Returns:
            Response dict

        """

    @abstractmethod
    async def pause_torrent_in_queue(self, info_hash: str) -> dict[str, Any]:
        """Pause torrent in queue.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            Response dict

        """

    @abstractmethod
    async def resume_torrent_in_queue(self, info_hash: str) -> dict[str, Any]:
        """Resume torrent in queue.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            Response dict

        """

    @abstractmethod
    async def get_nat_status(self) -> NATStatusResponse:
        """Get NAT status.

        Returns:
            NAT status response

        """

    @abstractmethod
    async def discover_nat(self) -> dict[str, Any]:
        """Discover NAT devices.

        Returns:
            Response dict

        """

    @abstractmethod
    async def map_nat_port(
        self,
        internal_port: int,
        external_port: Optional[int] = None,
        protocol: str = "tcp",
    ) -> dict[str, Any]:
        """Map a port via NAT.

        Args:
            internal_port: Internal port
            external_port: External port (optional)
            protocol: Protocol (tcp/udp)

        Returns:
            Response dict

        """

    @abstractmethod
    async def unmap_nat_port(self, port: int, protocol: str = "tcp") -> dict[str, Any]:
        """Unmap a port via NAT.

        Args:
            port: Port to unmap
            protocol: Protocol (tcp/udp)

        Returns:
            Response dict

        """

    @abstractmethod
    async def refresh_nat_mappings(self) -> dict[str, Any]:
        """Refresh NAT mappings.

        Returns:
            Response dict

        """

    @abstractmethod
    async def scrape_torrent(self, info_hash: str, force: bool = False) -> ScrapeResult:
        """Scrape a torrent.

        Args:
            info_hash: Torrent info hash (hex string)
            force: Force scrape even if recently scraped

        Returns:
            Scrape result

        """

    @abstractmethod
    async def list_scrape_results(self) -> ScrapeListResponse:
        """List all cached scrape results.

        Returns:
            Scrape list response

        """

    @abstractmethod
    async def get_config(self) -> dict[str, Any]:
        """Get current config.

        Returns:
            Config dictionary

        """

    @abstractmethod
    async def update_config(self, config_dict: dict[str, Any]) -> dict[str, Any]:
        """Update config.

        Args:
            config_dict: Config updates (nested dict)

        Returns:
            Updated config dictionary

        """

    @abstractmethod
    async def get_xet_protocol(self) -> ProtocolInfo:
        """Get Xet protocol information.

        Returns:
            Protocol info

        """

    @abstractmethod
    async def get_ipfs_protocol(self) -> ProtocolInfo:
        """Get IPFS protocol information.

        Returns:
            Protocol info

        """

    @abstractmethod
    async def get_peers_for_torrent(self, info_hash: str) -> list[dict[str, Any]]:
        """Get list of peers for a torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            List of peer dictionaries with keys: ip, port, download_rate, upload_rate, choked, client

        """

    @abstractmethod
    async def add_tracker(self, info_hash: str, tracker_url: str) -> dict[str, Any]:
        """Add a tracker URL to a torrent.

        Args:
            info_hash: Torrent info hash (hex string)
            tracker_url: Tracker URL to add

        Returns:
            Dict with success status

        """

    @abstractmethod
    async def remove_tracker(self, info_hash: str, tracker_url: str) -> dict[str, Any]:
        """Remove a tracker URL from a torrent.

        Args:
            info_hash: Torrent info hash (hex string)
            tracker_url: Tracker URL to remove

        Returns:
            Dict with success status

        """

    @abstractmethod
    async def add_xet_folder(
        self,
        folder_path: str,
        tonic_file: Optional[str] = None,
        tonic_link: Optional[str] = None,
        sync_mode: Optional[str] = None,
        source_peers: Optional[list[str]] = None,
        check_interval: Optional[float] = None,
    ) -> AddXetFolderResult:
        """Add XET folder for synchronization.

        Args:
            folder_path: Path to folder (or output directory if syncing from tonic)
            tonic_file: Path to .tonic file (optional)
            tonic_link: tonic?: link (optional)
            sync_mode: Synchronization mode (optional)
            source_peers: Designated source peer IDs (optional)
            check_interval: Check interval in seconds (optional)

        Returns:
            Dict with folder_key, workspace_id (hex), sync_mode, folder_name, allowlist_hash (optional).

        """

    @abstractmethod
    async def remove_xet_folder(self, folder_key: str) -> bool:
        """Remove XET folder from synchronization.

        Args:
            folder_key: Folder identifier (folder_path or info_hash)

        Returns:
            True if removed, False if not found

        """

    @abstractmethod
    async def list_xet_folders(self) -> list[dict[str, Any]]:
        """List all registered XET folders.

        Returns:
            List of folder information dictionaries

        """

    @abstractmethod
    async def get_xet_folder_status(self, folder_key: str) -> Optional[dict[str, Any]]:
        """Get XET folder status.

        Args:
            folder_key: Folder identifier (folder_path or info_hash)

        Returns:
            Folder status dictionary or None if not found

        """

    @abstractmethod
    async def get_xet_folder_metadata_bytes(self, folder_key: str) -> Optional[bytes]:
        """Get raw metadata bytes for a registered XET folder (e.g. for .tonic save).

        Args:
            folder_key: Folder identifier (folder_path or info_hash)

        Returns:
            Metadata bytes or None if not found

        """

    @abstractmethod
    async def set_xet_folder_sync_mode(
        self,
        folder_key: str,
        sync_mode: str,
        source_peers: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Update the live sync mode for an XET folder."""

    @abstractmethod
    async def get_xet_discovery_status(self) -> dict[str, Any]:
        """Get shared XET discovery backend status."""

    def get_dht_client_for_xet(self) -> Optional[Any]:
        """Return DHT client for cold tonic link discovery, or None (e.g. when using daemon)."""
        return None

    @abstractmethod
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
    ) -> dict[str, Any]:
        """Update live policy for all runtimes in a workspace."""

    # IPFS operations (implemented in both LocalSessionAdapter and DaemonSessionAdapter)

    async def get_ipfs_status(self) -> dict[str, Any]:
        """Get comprehensive IPFS runtime status."""
        raise NotImplementedError

    async def enable_ipfs(self, probe_daemon: bool = True) -> dict[str, Any]:
        """Enable/start IPFS protocol."""
        raise NotImplementedError

    async def disable_ipfs(self) -> dict[str, Any]:
        """Disable/stop IPFS protocol."""
        raise NotImplementedError

    async def ipfs_add(
        self,
        *,
        path: Optional[str] = None,
        text: Optional[str] = None,
        data_hex: Optional[str] = None,
        pin: bool = False,
    ) -> dict[str, Any]:
        """Add file, directory, or raw content to IPFS."""
        raise NotImplementedError

    async def ipfs_get(
        self,
        cid: str,
        *,
        output_path: Optional[str] = None,
    ) -> dict[str, Any]:
        """Retrieve IPFS content by CID or ipfs:// URI."""
        raise NotImplementedError

    async def ipfs_pin(self, cid: str) -> dict[str, Any]:
        """Pin IPFS content by CID."""
        raise NotImplementedError

    async def ipfs_unpin(self, cid: str) -> dict[str, Any]:
        """Unpin IPFS content by CID."""
        raise NotImplementedError

    async def ipfs_list_content(self) -> list[dict[str, Any]]:
        """List all tracked IPFS content items."""
        raise NotImplementedError

    async def ipfs_get_stats(
        self,
        *,
        cid: Optional[str] = None,
        all_stats: bool = False,
    ) -> dict[str, Any]:
        """Get IPFS content statistics."""
        raise NotImplementedError

    async def ipfs_list_peers(self) -> list[dict[str, Any]]:
        """List connected IPFS swarm peers."""
        raise NotImplementedError

    async def ipfs_connect_peer(self, multiaddr: str) -> dict[str, Any]:
        """Connect to an IPFS peer multiaddr."""
        raise NotImplementedError

    async def ipfs_disconnect_peer(self, peer_id: str) -> dict[str, Any]:
        """Disconnect from an IPFS peer."""
        raise NotImplementedError

    async def ipfs_find_providers(self, cid: str) -> dict[str, Any]:
        """Find IPFS DHT providers for a CID."""
        raise NotImplementedError

    async def ipfs_manage_gateway(
        self, action: str, gateway_url: str
    ) -> dict[str, Any]:
        """Add or remove an IPFS HTTP gateway URL."""
        raise NotImplementedError

    # XET Magic & P2P Messenger adapter methods
    async def xet_get_magic(self, workspace_id: Optional[str] = None) -> dict[str, Any]:
        """Get active XET magic number profile."""
        raise NotImplementedError

    async def xet_set_magic(
        self,
        *,
        mode: str = "hf_default",
        custom_magic: Optional[str] = None,
        workspace_id: Optional[str] = None,
        reject_magic_mismatch: Optional[bool] = None,
    ) -> dict[str, Any]:
        """Configure XET magic number profile."""
        raise NotImplementedError

    async def msg_get_status(self) -> dict[str, Any]:
        """Get P2P messenger & relay status."""
        raise NotImplementedError

    async def msg_get_identity(self) -> dict[str, Any]:
        """Get local Ed25519 messenger identity."""
        raise NotImplementedError

    async def msg_add_contact(
        self,
        *,
        public_key: str,
        alias: str,
        trusted: bool = True,
        notes: str = "",
        relay_hints: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Add or update a messenger contact."""
        raise NotImplementedError

    async def msg_remove_contact(self, public_key: str) -> dict[str, Any]:
        """Remove a messenger contact."""
        raise NotImplementedError

    async def msg_list_contacts(self) -> list[dict[str, Any]]:
        """List messenger contacts."""
        raise NotImplementedError

    async def msg_create_room(
        self,
        *,
        name: str,
        members: Optional[list[str]] = None,
        workspace_id: Optional[str] = None,
        room_type: str = "group",
        topic: str = "",
        relay_urls: Optional[list[str]] = None,
        onion_hub_url: Optional[str] = None,
        host_onion_hub: bool = False,
        info_hash_hex: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create a multi-peer or workspace room."""
        raise NotImplementedError

    async def msg_room_action(self, action: str, **params: Any) -> dict[str, Any]:
        """Dispatch multiuser room lifecycle action."""
        raise NotImplementedError

    async def msg_message_action(self, action: str, **params: Any) -> dict[str, Any]:
        """Dispatch rich message or presence action."""
        raise NotImplementedError

    async def msg_list_rooms(self) -> list[dict[str, Any]]:
        """List messenger rooms."""
        raise NotImplementedError

    async def msg_send(
        self,
        *,
        text: str,
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send an E2EE text message."""
        raise NotImplementedError

    async def msg_send_attachment(
        self,
        *,
        file_path: str,
        caption: str = "",
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        transport: Optional[str] = None,
    ) -> dict[str, Any]:
        """Encrypt and send a file attachment."""
        raise NotImplementedError

    async def msg_fetch_attachment(
        self, *, msg_id: str, output_path: str
    ) -> dict[str, Any]:
        """Decrypt and save a received attachment."""
        raise NotImplementedError

    async def msg_share_workspace(
        self,
        *,
        folder_path: str,
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        sync_mode: str = "best_effort",
        include_magic_seed: bool = True,
    ) -> dict[str, Any]:
        """Send an E2EE XET workspace invite."""
        raise NotImplementedError

    async def msg_accept_invite(self, *, msg_id: str) -> dict[str, Any]:
        """Accept an E2EE XET workspace invite."""
        raise NotImplementedError

    async def msg_publish_file_update(
        self,
        *,
        workspace_id: str,
        folder_root: str,
        relative_path: str,
        change_type: str = "modified",
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Publish a live E2EE XET file delta card."""
        raise NotImplementedError

    async def msg_list_messages(
        self, *, room_id: Optional[str] = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """List decrypted messages."""
        raise NotImplementedError

    async def msg_mark_read(self, *, room_id: str) -> dict[str, Any]:
        """Reset unread count for a room."""
        raise NotImplementedError

    async def msg_sync_offline(self) -> dict[str, Any]:
        """Sync blind secure relays and offline mailboxes."""
        raise NotImplementedError

    async def msg_get_relay_status(self) -> dict[str, Any]:
        """Get blind secure relay & offline inbox status."""
        raise NotImplementedError

    async def msg_configure_relay(
        self,
        *,
        enable_secure_relay: Optional[bool] = None,
        relay_urls: Optional[list[str]] = None,
        auth_token: Optional[str] = None,
        secure_relay_only: Optional[bool] = None,
        trusted_relay_peers: Optional[list[str]] = None,
        enable_dht_offline_inbox: Optional[bool] = None,
        offline_store_backend: Optional[str] = None,
        offline_ttl_seconds: Optional[int] = None,
    ) -> dict[str, Any]:
        """Configure secure relay parameters at runtime."""
        raise NotImplementedError

    async def tor_get_status(self) -> dict[str, Any]:
        """Get Tor routing, leak-guard, and hidden-service status."""
        raise NotImplementedError

    async def tor_configure(self, **kwargs: Any) -> dict[str, Any]:
        """Configure Tor runtime settings."""
        raise NotImplementedError

    async def tor_rotate_circuits(self, *, force: bool = False) -> dict[str, Any]:
        """Rotate SOCKS5 isolation credentials and signal Tor NEWNYM."""
        raise NotImplementedError

    async def tor_add_onion_service(
        self,
        *,
        local_port: int,
        virtual_port: int = 6881,
        purpose: str = "bittorrent",
        private_key_blob: Optional[str] = None,
    ) -> dict[str, Any]:
        """Provision a Tor v3 Hidden Service via ControlPort."""
        raise NotImplementedError

    async def tor_remove_onion_service(self, *, service_id: str) -> dict[str, Any]:
        """Remove an active Tor v3 Hidden Service."""
        raise NotImplementedError

    @abstractmethod
    async def start_media_stream(
        self,
        info_hash: str,
        file_index: int,
        port: Optional[int] = None,
    ) -> MediaStreamStartResponse:
        """Start a media stream for a specific torrent file."""

    @abstractmethod
    async def stop_media_stream(self, stream_id: str) -> bool:
        """Stop an active media stream."""

    @abstractmethod
    async def get_media_stream_status(
        self,
        stream_id: Optional[str] = None,
        info_hash: Optional[str] = None,
    ) -> Optional[MediaStreamStatusResponse]:
        """Get media stream status by stream id or torrent info hash."""

    @abstractmethod
    async def launch_media_player(self, stream_url: str) -> dict[str, Any]:
        """Launch the local media player against a stream URL."""

    @abstractmethod
    async def set_rate_limits(
        self,
        info_hash: str,
        download_kib: int,
        upload_kib: int,
    ) -> bool:
        """Set per-torrent rate limits.

        Args:
            info_hash: Torrent info hash (hex string)
            download_kib: Download limit in KiB/s
            upload_kib: Upload limit in KiB/s

        Returns:
            True if set successfully, False otherwise

        """

    @abstractmethod
    async def force_announce(self, info_hash: str) -> bool:
        """Force a tracker announce for a torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            True if announced, False otherwise

        """

    @abstractmethod
    async def export_session_state(self, path: str) -> None:
        """Export session state to a file.

        Args:
            path: File path to export to

        """

    @abstractmethod
    async def import_session_state(self, path: str) -> dict[str, Any]:
        """Import session state from a file.

        Args:
            path: File path to import from

        Returns:
            Parsed session state dictionary

        """

    @abstractmethod
    async def refresh_pex(self, info_hash: str) -> dict[str, Any]:
        """Refresh PEX (Peer Exchange) for a torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            Dictionary with refresh result

        """

    @abstractmethod
    async def rehash_torrent(self, info_hash: str) -> dict[str, Any]:
        """Rehash all pieces for a torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            Dictionary with rehash result

        """

    @abstractmethod
    async def get_global_stats(self) -> dict[str, Any]:
        """Get global statistics across all torrents.

        Returns:
            Dictionary with aggregated stats (num_torrents, num_active, etc.)

        """

    @abstractmethod
    async def global_pause_all(self) -> dict[str, Any]:
        """Pause all torrents.

        Returns:
            Dict with success_count, failure_count, and results

        """

    @abstractmethod
    async def global_resume_all(self) -> dict[str, Any]:
        """Resume all paused torrents.

        Returns:
            Dict with success_count, failure_count, and results

        """

    @abstractmethod
    async def global_force_start_all(self) -> dict[str, Any]:
        """Force start all torrents (bypass queue limits).

        Returns:
            Dict with success_count, failure_count, and results

        """

    @abstractmethod
    async def global_set_rate_limits(self, download_kib: int, upload_kib: int) -> bool:
        """Set global rate limits for all torrents.

        Args:
            download_kib: Global download limit (KiB/s, 0 = unlimited)
            upload_kib: Global upload limit (KiB/s, 0 = unlimited)

        Returns:
            True if limits set successfully

        """

    @abstractmethod
    async def set_per_peer_rate_limit(
        self, info_hash: str, peer_key: str, upload_limit_kib: int
    ) -> bool:
        """Set per-peer upload rate limit for a specific peer.

        Args:
            info_hash: Torrent info hash (hex string)
            peer_key: Peer identifier (format: "ip:port")
            upload_limit_kib: Upload rate limit in KiB/s (0 = unlimited)

        Returns:
            True if peer found and limit set, False otherwise

        """

    @abstractmethod
    async def get_per_peer_rate_limit(
        self, info_hash: str, peer_key: str
    ) -> Optional[int]:
        """Get per-peer upload rate limit for a specific peer.

        Args:
            info_hash: Torrent info hash (hex string)
            peer_key: Peer identifier (format: "ip:port")

        Returns:
            Upload rate limit in KiB/s (0 = unlimited), or None if peer not found

        """

    @abstractmethod
    async def set_all_peers_rate_limit(self, upload_limit_kib: int) -> int:
        """Set per-peer upload rate limit for all active peers.

        Args:
            upload_limit_kib: Upload rate limit in KiB/s (0 = unlimited)

        Returns:
            Number of peers updated

        """

    @abstractmethod
    async def resume_from_checkpoint(
        self,
        info_hash: bytes,
        checkpoint: Any,
        torrent_path: Optional[str] = None,
    ) -> str:
        """Resume download from checkpoint.

        Args:
            info_hash: Torrent info hash (bytes) - Note: This method uses bytes instead of hex string
                for compatibility with checkpoint data structures. The return value is a hex string.
            checkpoint: Checkpoint data
            torrent_path: Optional explicit torrent file path

        Returns:
            Info hash hex string of resumed torrent

        """

    @abstractmethod
    async def get_scrape_result(self, info_hash: str) -> Optional[Any]:
        """Get cached scrape result for a torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            ScrapeResult if cached, None otherwise

        """

    @abstractmethod
    async def set_torrent_option(
        self,
        info_hash: str,
        key: str,
        value: Any,
    ) -> bool:
        """Set a per-torrent configuration option.

        Args:
            info_hash: Torrent info hash (hex string)
            key: Configuration option key
            value: Configuration option value

        Returns:
            True if set successfully, False otherwise

        """

    @abstractmethod
    async def get_torrent_option(
        self,
        info_hash: str,
        key: str,
    ) -> Optional[Any]:
        """Get a per-torrent configuration option value.

        Args:
            info_hash: Torrent info hash (hex string)
            key: Configuration option key

        Returns:
            Option value or None if not set

        """

    @abstractmethod
    async def get_torrent_config(
        self,
        info_hash: str,
    ) -> dict[str, Any]:
        """Get all per-torrent configuration options and rate limits.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            Dictionary with 'options' and 'rate_limits' keys

        """

    @abstractmethod
    async def reset_torrent_options(
        self,
        info_hash: str,
        key: Optional[str] = None,
    ) -> bool:
        """Reset per-torrent configuration options.

        Args:
            info_hash: Torrent info hash (hex string)
            key: Optional specific key to reset (None to reset all)

        Returns:
            True if reset successfully, False otherwise

        """

    @abstractmethod
    async def save_torrent_checkpoint(
        self,
        info_hash: str,
    ) -> bool:
        """Manually save checkpoint for a torrent.

        Args:
            info_hash: Torrent info hash (hex string)

        Returns:
            True if saved successfully, False otherwise

        """


class LocalSessionAdapter(SessionAdapter):
    """Adapter for local AsyncSessionManager."""

    def __init__(self, session_manager: Any):
        """Initialize local session adapter.

        Args:
            session_manager: AsyncSessionManager instance

        """
        self.session_manager = session_manager
        self.config = getattr(session_manager, "config", None)
        self.logger = logging.getLogger(__name__)

    async def add_torrent(
        self,
        path_or_magnet: str,
        output_dir: Optional[str] = None,
        resume: bool = False,
    ) -> str:
        """Add torrent or magnet."""
        if path_or_magnet.startswith("magnet:"):
            return await self.session_manager.add_magnet(
                path_or_magnet, output_dir=output_dir, resume=resume
            )
        return await self.session_manager.add_torrent(
            path_or_magnet,
            output_dir=output_dir,
            resume=resume,
        )

    async def remove_torrent(self, info_hash: str) -> bool:
        """Remove torrent."""
        return await self.session_manager.remove(info_hash)

    async def list_torrents(self) -> list[TorrentStatusResponse]:
        """List all torrents."""
        from ccbt.daemon.ipc_protocol import TorrentStatusResponse

        status_dict = await self.session_manager.get_status_summaries()
        torrents = []
        for info_hash_hex, status in status_dict.items():
            # Canonical internal keys were normalized to connected_peers/active_peers.
            num_peers = int(status.get("connected_peers", 0) or 0)
            num_seeds = int(status.get("active_peers", 0) or 0)
            torrents.append(
                TorrentStatusResponse(
                    info_hash=info_hash_hex,
                    name=status.get("name", "Unknown"),
                    status=status.get("status", "unknown"),
                    progress=status.get("progress", 0.0),
                    download_rate=status.get("download_rate", 0.0),
                    upload_rate=status.get("upload_rate", 0.0),
                    num_peers=num_peers,
                    num_seeds=num_seeds,
                    total_size=status.get("total_size", 0),
                    downloaded=status.get("downloaded", 0),
                    uploaded=status.get("uploaded", 0),
                    is_private=status.get(
                        "is_private", False
                    ),  # BEP 27: Include private flag
                    output_dir=status.get(
                        "output_dir"
                    ),  # Output directory where files are saved
                    pieces_completed=status.get("pieces_completed", 0),
                    pieces_total=status.get("pieces_total", 0),
                    tracker_status=status.get("tracker_status"),
                    last_tracker_error=status.get("last_tracker_error"),
                    last_error=status.get("last_error"),
                    productive_peers=status.get("productive_peers", 0),
                    requestable_peers=status.get("requestable_peers", 0),
                    handshake_complete_peers=status.get("handshake_complete_peers", 0),
                    extension_capable_peers=status.get("extension_capable_peers", 0),
                    metadata_capable_peers=status.get("metadata_capable_peers", 0),
                    hash_verification_failures=status.get(
                        "hash_verification_failures", 0
                    ),
                ),
            )
        return torrents

    async def get_torrent_status(
        self, info_hash: str
    ) -> Optional[TorrentStatusResponse]:
        """Get torrent status."""
        from ccbt.daemon.ipc_protocol import TorrentStatusResponse

        status = await self.session_manager.get_torrent_status(info_hash)
        if not status:
            return None

        # Canonical internal keys were normalized to connected_peers/active_peers.
        num_peers = int(status.get("connected_peers", 0) or 0)
        num_seeds = int(status.get("active_peers", 0) or 0)
        return TorrentStatusResponse(
            info_hash=info_hash,
            name=status.get("name", "Unknown"),
            status=status.get("status", "unknown"),
            progress=status.get("progress", 0.0),
            download_rate=status.get("download_rate", 0.0),
            upload_rate=status.get("upload_rate", 0.0),
            num_peers=num_peers,
            num_seeds=num_seeds,
            total_size=status.get("total_size", 0),
            downloaded=status.get("downloaded", 0),
            uploaded=status.get("uploaded", 0),
            is_private=status.get("is_private", False),  # BEP 27: Include private flag
            output_dir=status.get(
                "output_dir"
            ),  # Output directory where files are saved
            pieces_completed=status.get("pieces_completed", 0),
            pieces_total=status.get("pieces_total", 0),
            tracker_status=status.get("tracker_status"),
            last_tracker_error=status.get("last_tracker_error"),
            last_error=status.get("last_error"),
            productive_peers=status.get("productive_peers", 0),
            requestable_peers=status.get("requestable_peers", 0),
            handshake_complete_peers=status.get("handshake_complete_peers", 0),
            extension_capable_peers=status.get("extension_capable_peers", 0),
            metadata_capable_peers=status.get("metadata_capable_peers", 0),
            hash_verification_failures=status.get("hash_verification_failures", 0),
        )

    async def pause_torrent(self, info_hash: str) -> bool:
        """Pause torrent."""
        return await self.session_manager.pause_torrent(info_hash)

    async def resume_torrent(self, info_hash: str) -> bool:
        """Resume torrent."""
        return await self.session_manager.resume_torrent(info_hash)

    async def cancel_torrent(self, info_hash: str) -> bool:
        """Cancel torrent."""
        return await self.session_manager.cancel_torrent(info_hash)

    async def force_start_torrent(self, info_hash: str) -> bool:
        """Force start torrent."""
        return await self.session_manager.force_start_torrent(info_hash)

    async def get_torrent_files(self, info_hash: str) -> FileListResponse:
        """Get file list for a torrent."""
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
        except ValueError:
            msg = f"Invalid info hash format: {info_hash}"
            raise ValueError(msg) from None

        async with self.session_manager.lock:
            torrent_session = self.session_manager.torrents.get(info_hash_bytes)

        if not torrent_session:
            msg = f"Torrent not found: {info_hash}"
            raise ValueError(msg)

        if not torrent_session.ensure_file_selection_manager():
            msg = f"File selection not available for torrent: {info_hash} (metadata pending)"
            raise ValueError(msg)

        manager = torrent_session.file_selection_manager
        if manager is None:
            msg = f"File selection not available for torrent: {info_hash}"
            raise ValueError(msg)
        files = []
        for file_index, file_info in enumerate(manager.torrent_info.files):
            if file_info.is_padding:
                continue
            state = manager.get_file_state(file_index)
            relative_path = getattr(file_info, "full_path", None) or file_info.name
            resolved_path = str(Path(torrent_session.output_dir) / relative_path)
            mime_type, is_media = _guess_media_metadata(resolved_path)
            files.append(
                FileInfo(
                    index=file_index,
                    name=file_info.name,
                    size=file_info.length,
                    selected=state.selected if state else True,
                    priority=state.priority.name if state else "normal",
                    progress=state.progress if state else 0.0,
                    attributes=None,
                    path=resolved_path,
                    mime_type=mime_type,
                    is_media=is_media,
                ),
            )

        return FileListResponse(info_hash=info_hash, files=files)

    async def select_files(
        self, info_hash: str, file_indices: list[int]
    ) -> dict[str, Any]:
        """Select files for download."""
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
        except ValueError:
            msg = f"Invalid info hash format: {info_hash}"
            raise ValueError(msg) from None

        async with self.session_manager.lock:
            torrent_session = self.session_manager.torrents.get(info_hash_bytes)

        if not torrent_session:
            msg = f"Torrent not found or file selection not available: {info_hash}"
            raise ValueError(msg)

        if not torrent_session.ensure_file_selection_manager():
            msg = f"Torrent not found or file selection not available: {info_hash}"
            raise ValueError(msg)

        manager = torrent_session.file_selection_manager
        if manager is None:
            msg = f"Torrent not found or file selection not available: {info_hash}"
            raise ValueError(msg)
        for file_index in file_indices:
            manager.select_file(file_index)

        return {"status": "selected", "file_indices": file_indices}

    async def deselect_files(
        self, info_hash: str, file_indices: list[int]
    ) -> dict[str, Any]:
        """Deselect files."""
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
        except ValueError:
            msg = f"Invalid info hash format: {info_hash}"
            raise ValueError(msg) from None

        async with self.session_manager.lock:
            torrent_session = self.session_manager.torrents.get(info_hash_bytes)

        if not torrent_session:
            msg = f"Torrent not found or file selection not available: {info_hash}"
            raise ValueError(msg)

        if not torrent_session.ensure_file_selection_manager():
            msg = f"Torrent not found or file selection not available: {info_hash}"
            raise ValueError(msg)

        manager = torrent_session.file_selection_manager
        if manager is None:
            msg = f"Torrent not found or file selection not available: {info_hash}"
            raise ValueError(msg)
        for file_index in file_indices:
            manager.deselect_file(file_index)

        return {"status": "deselected", "file_indices": file_indices}

    async def set_file_priority(
        self,
        info_hash: str,
        file_index: int,
        priority: str,
    ) -> dict[str, Any]:
        """Set file priority."""
        from ccbt.piece.file_selection import FilePriority

        try:
            info_hash_bytes = bytes.fromhex(info_hash)
        except ValueError:
            msg = f"Invalid info hash format: {info_hash}"
            raise ValueError(msg) from None

        async with self.session_manager.lock:
            torrent_session = self.session_manager.torrents.get(info_hash_bytes)

        if not torrent_session or not torrent_session.file_selection_manager:
            msg = f"Torrent not found or file selection not available: {info_hash}"
            raise ValueError(msg)

        try:
            priority_enum = FilePriority[priority.upper()]
        except KeyError:
            msg = f"Invalid priority: {priority}"
            raise ValueError(msg) from None

        manager = torrent_session.file_selection_manager
        manager.set_file_priority(file_index, priority_enum)

        return {
            "status": "priority_set",
            "file_index": file_index,
            "priority": priority,
        }

    async def verify_files(
        self,
        info_hash: str,
        progress_callback: Optional[Any] = None,
    ) -> dict[str, Any]:
        """Verify torrent files.

        Args:
            info_hash: Torrent info hash (hex string)
            progress_callback: Optional callback for progress reporting.
                Called with (current_file, total_files, file_path) during iteration.
                Return False to cancel verification.

        Returns:
            Dictionary with verification results:
            {
                "status": "completed" | "cancelled" | "error",
                "info_hash": info_hash,
                "verified_files": [...],  # List of file paths that passed
                "failed_files": [...],     # List of file paths that failed
                "total_files": N,
                "verified_count": M,
                "failed_count": K
            }

        """
        from pathlib import Path

        from ccbt.core.torrent_attributes import verify_file_sha1

        try:
            # Convert hex string to bytes
            try:
                info_hash_bytes = bytes.fromhex(info_hash)
            except ValueError:
                return {
                    "status": "error",
                    "info_hash": info_hash,
                    "error": "Invalid info hash format",
                    "verified_files": [],
                    "failed_files": [],
                    "total_files": 0,
                    "verified_count": 0,
                    "failed_count": 0,
                }

            # Get torrent session
            torrent_session = await self.session_manager.get_session_for_info_hash(
                info_hash_bytes
            )
            if not torrent_session:
                return {
                    "status": "error",
                    "info_hash": info_hash,
                    "error": "Torrent not found",
                    "verified_files": [],
                    "failed_files": [],
                    "total_files": 0,
                    "verified_count": 0,
                    "failed_count": 0,
                }

            # Get torrent info/metadata
            torrent_data = torrent_session.torrent_data
            if not isinstance(torrent_data, dict):
                return {
                    "status": "error",
                    "info_hash": info_hash,
                    "error": "Invalid torrent data",
                    "verified_files": [],
                    "failed_files": [],
                    "total_files": 0,
                    "verified_count": 0,
                    "failed_count": 0,
                }

            # Extract file list from torrent info
            files_to_verify: list[dict[str, Any]] = []
            file_info = torrent_data.get("file_info")
            output_dir = Path(torrent_session.output_dir)

            if file_info:
                if file_info.get("type") == "single":
                    # Single file torrent
                    file_name = file_info.get("name", "")
                    file_path = output_dir / file_name
                    file_sha1 = file_info.get("file_sha1")  # v2 torrents may have this
                    files_to_verify.append(
                        {
                            "path": file_path,
                            "sha1": file_sha1,
                            "length": file_info.get("length", 0),
                        }
                    )
                elif file_info.get("type") == "multi":
                    # Multi-file torrent
                    files_list = file_info.get("files", [])
                    base_name = file_info.get("name", "")
                    for file_entry in files_list:
                        if isinstance(file_entry, dict):
                            file_path_parts = file_entry.get("path", [])
                            if isinstance(file_path_parts, list):
                                file_path = (
                                    output_dir / base_name / Path(*file_path_parts)
                                )
                            else:
                                file_path = output_dir / base_name / file_path_parts
                            file_sha1 = file_entry.get("file_sha1")  # v2 torrents
                            files_to_verify.append(
                                {
                                    "path": file_path,
                                    "sha1": file_sha1,
                                    "length": file_entry.get("length", 0),
                                }
                            )

            # Also check file_tree for v2 torrents
            file_tree = torrent_data.get("file_tree")
            if file_tree and isinstance(file_tree, dict):
                # v2 torrent file tree structure
                base_name = torrent_data.get("name", "")
                for file_path_str, file_data in file_tree.items():
                    if isinstance(file_data, dict):
                        file_path = output_dir / base_name / file_path_str
                        file_sha1 = file_data.get("file_sha1")
                        files_to_verify.append(
                            {
                                "path": file_path,
                                "sha1": file_sha1,
                                "length": file_data.get("length", 0),
                            }
                        )

            total_files = len(files_to_verify)
            verified_files: list[str] = []
            failed_files: list[str] = []

            # Get piece manager for piece-based verification
            piece_manager = (
                torrent_session.piece_manager
                if hasattr(torrent_session, "piece_manager")
                else None
            )

            # Verify each file
            for idx, file_entry in enumerate(files_to_verify):
                file_path = file_entry["path"]
                file_sha1 = file_entry.get("sha1")
                file_entry.get("length", 0)

                # Check for cancellation
                if progress_callback:
                    should_continue = progress_callback(
                        idx, total_files, str(file_entry["path"])
                    )
                    if should_continue is False:
                        # Cancellation requested
                        return {
                            "status": "cancelled",
                            "info_hash": info_hash,
                            "verified_files": verified_files,
                            "failed_files": failed_files,
                            "total_files": total_files,
                            "verified_count": len(verified_files),
                            "failed_count": len(failed_files),
                        }

                # Check if file exists
                if not file_path.exists():
                    failed_files.append(str(file_path))
                    continue

                # Verify file
                try:
                    verified = False

                    # For v2 torrents with file_sha1, verify directly
                    if file_sha1 and len(file_sha1) == 20:
                        # Use SHA-1 verification if available
                        verified = verify_file_sha1(file_path, file_sha1)
                    # For v1 torrents or files without file_sha1, verify using piece manager
                    elif piece_manager and hasattr(piece_manager, "pieces"):
                        # Get file selection manager to map file to pieces
                        file_selection_manager = torrent_session.file_selection_manager
                        if file_selection_manager and hasattr(
                            file_selection_manager, "mapper"
                        ):
                            mapper = file_selection_manager.mapper
                            # Find file index
                            file_index = None
                            for f_idx, f_info in enumerate(mapper.files):
                                if f_info.name == file_path.name or str(
                                    file_path
                                ).endswith(f_info.name):
                                    file_index = f_idx
                                    break

                            if (
                                file_index is not None
                                and file_index in mapper.file_to_pieces
                            ):
                                # Get pieces for this file
                                piece_indices = mapper.file_to_pieces[file_index]

                                # Get file assembler for reading piece data from disk
                                file_assembler = None
                                if (
                                    hasattr(torrent_session, "download_manager")
                                    and torrent_session.download_manager
                                ):
                                    file_assembler = getattr(
                                        torrent_session.download_manager,
                                        "file_assembler",
                                        None,
                                    )

                                # Verify all pieces for this file
                                all_pieces_verified = True
                                for piece_idx in piece_indices:
                                    if piece_idx < len(piece_manager.pieces):
                                        piece = piece_manager.pieces[piece_idx]
                                        # Check if piece is already verified
                                        if (
                                            piece.hash_verified
                                            and piece.state.name == "VERIFIED"
                                        ):
                                            continue  # Already verified, skip

                                        # Try to verify piece by reading from disk
                                        from ccbt.models import (
                                            PieceState as PieceStateModel,
                                        )
                                        from ccbt.piece.hash_v2 import (
                                            HashAlgorithm,
                                            verify_piece,
                                        )

                                        # Get expected hash from piece manager
                                        if piece_idx < len(piece_manager.piece_hashes):
                                            expected_hash = piece_manager.piece_hashes[
                                                piece_idx
                                            ]

                                            # Read piece data from disk using file_assembler
                                            piece_data = None
                                            if file_assembler:
                                                try:
                                                    # Read the complete piece (begin=0, length=piece_length)
                                                    piece_data = (
                                                        await file_assembler.read_block(
                                                            piece_idx,
                                                            0,
                                                            piece_manager.piece_length,
                                                        )
                                                    )
                                                except Exception as e:
                                                    self.logger.debug(
                                                        "Failed to read piece %d from disk: %s",
                                                        piece_idx,
                                                        e,
                                                    )

                                            # If file_assembler read failed, try reading from piece if complete
                                            if not piece_data and piece.is_complete():
                                                try:
                                                    piece_data = piece.get_data()
                                                except Exception:
                                                    piece_data = None

                                            # Verify piece hash if we have data
                                            if piece_data:
                                                # Detect algorithm from hash length
                                                if len(expected_hash) == 32:
                                                    algorithm = HashAlgorithm.SHA256
                                                elif len(expected_hash) == 20:
                                                    algorithm = HashAlgorithm.SHA1
                                                else:
                                                    all_pieces_verified = False
                                                    break

                                                # Verify piece hash
                                                if verify_piece(
                                                    piece_data,
                                                    expected_hash,
                                                    algorithm=algorithm,
                                                ):
                                                    # Mark piece as verified
                                                    piece.hash_verified = True
                                                    if piece.state.name != "VERIFIED":
                                                        piece.state = (
                                                            PieceStateModel.VERIFIED
                                                        )
                                                else:
                                                    all_pieces_verified = False
                                                    break
                                            else:
                                                # Cannot read piece data, mark as unverified
                                                all_pieces_verified = False
                                                break
                                        else:
                                            # No hash available for this piece
                                            all_pieces_verified = False
                                            break

                                verified = all_pieces_verified
                            else:
                                # Fallback: check file size matches
                                expected_length = file_entry.get("length", 0)
                                verified = (
                                    file_path.stat().st_size == expected_length
                                    if file_path.exists()
                                    else False
                                )
                        else:
                            # Fallback: check file size matches
                            expected_length = file_entry.get("length", 0)
                            verified = (
                                file_path.stat().st_size == expected_length
                                if file_path.exists()
                                else False
                            )
                    else:
                        # Fallback: check file size matches
                        expected_length = file_entry.get("length", 0)
                        verified = (
                            file_path.stat().st_size == expected_length
                            if file_path.exists()
                            else False
                        )

                    if verified:
                        verified_files.append(str(file_path))
                    else:
                        failed_files.append(str(file_path))
                except Exception:
                    # Log error and mark as failed
                    self.logger.exception("Error verifying file %s", file_path)
                    failed_files.append(str(file_path))

            return {
                "status": "completed",
                "info_hash": info_hash,
                "verified_files": verified_files,
                "failed_files": failed_files,
                "total_files": total_files,
                "verified_count": len(verified_files),
                "failed_count": len(failed_files),
            }

        except Exception as e:
            self.logger.exception("Error during file verification")
            return {
                "status": "error",
                "info_hash": info_hash,
                "error": str(e),
                "verified_files": [],
                "failed_files": [],
                "total_files": 0,
                "verified_count": 0,
                "failed_count": 0,
            }

    async def get_queue(self) -> QueueListResponse:
        """Get queue status."""
        from ccbt.daemon.ipc_protocol import QueueEntry, QueueListResponse

        if not self.session_manager.queue_manager:
            msg = "Queue manager not initialized"
            raise ValueError(msg)

        status = await self.session_manager.queue_manager.get_queue_status()
        entries = [
            QueueEntry(
                info_hash=entry["info_hash"],
                queue_position=entry["queue_position"],
                priority=entry["priority"],
                status=entry["status"],
                allocated_down_kib=entry["allocated_down_kib"],
                allocated_up_kib=entry["allocated_up_kib"],
            )
            for entry in status["entries"]
        ]

        return QueueListResponse(entries=entries, statistics=status["statistics"])

    async def add_to_queue(self, info_hash: str, priority: str) -> dict[str, Any]:
        """Add torrent to queue."""
        from ccbt.models import TorrentPriority

        if not self.session_manager.queue_manager:
            msg = "Queue manager not initialized"
            raise ValueError(msg)

        try:
            info_hash_bytes = bytes.fromhex(info_hash)
        except ValueError:
            msg = f"Invalid info hash format: {info_hash}"
            raise ValueError(msg) from None

        try:
            priority_enum = TorrentPriority[priority.upper()]
        except KeyError:
            msg = f"Invalid priority: {priority}"
            raise ValueError(msg) from None

        success = await self.session_manager.queue_manager.add_to_queue(
            info_hash_bytes,
            priority_enum,
        )

        if not success:
            msg = "Failed to add to queue"
            raise ValueError(msg)

        return {"status": "added", "info_hash": info_hash}

    async def remove_from_queue(self, info_hash: str) -> dict[str, Any]:
        """Remove torrent from queue."""
        if not self.session_manager.queue_manager:
            msg = "Queue manager not initialized"
            raise ValueError(msg)

        try:
            info_hash_bytes = bytes.fromhex(info_hash)
        except ValueError:
            msg = f"Invalid info hash format: {info_hash}"
            raise ValueError(msg) from None

        success = await self.session_manager.queue_manager.remove_from_queue(
            info_hash_bytes
        )
        if not success:
            msg = "Torrent not found in queue"
            raise ValueError(msg)

        return {"status": "removed", "info_hash": info_hash}

    async def move_in_queue(self, info_hash: str, new_position: int) -> dict[str, Any]:
        """Move torrent in queue."""
        if not self.session_manager.queue_manager:
            msg = "Queue manager not initialized"
            raise ValueError(msg)

        try:
            info_hash_bytes = bytes.fromhex(info_hash)
        except ValueError:
            msg = f"Invalid info hash format: {info_hash}"
            raise ValueError(msg) from None

        success = await self.session_manager.queue_manager.move_in_queue(
            info_hash_bytes,
            new_position,
        )
        if not success:
            msg = "Failed to move in queue"
            raise ValueError(msg)

        return {"status": "moved", "info_hash": info_hash, "new_position": new_position}

    async def clear_queue(self) -> dict[str, Any]:
        """Clear queue."""
        if not self.session_manager.queue_manager:
            msg = "Queue manager not initialized"
            raise ValueError(msg)

        await self.session_manager.queue_manager.clear_queue()
        return {"status": "cleared"}

    async def pause_torrent_in_queue(self, info_hash: str) -> dict[str, Any]:
        """Pause torrent in queue."""
        success = await self.session_manager.pause_torrent(info_hash)
        if not success:
            msg = "Torrent not found"
            raise ValueError(msg)

        return {"status": "paused", "info_hash": info_hash}

    async def resume_torrent_in_queue(self, info_hash: str) -> dict[str, Any]:
        """Resume torrent in queue."""
        success = await self.session_manager.resume_torrent(info_hash)
        if not success:
            msg = "Torrent not found"
            raise ValueError(msg)

        return {"status": "resumed", "info_hash": info_hash}

    async def get_nat_status(self) -> NATStatusResponse:
        """Get NAT status."""
        from ccbt.daemon.ipc_protocol import NATStatusResponse

        nat_manager = getattr(self.session_manager, "nat_manager", None)
        if not nat_manager:
            return NATStatusResponse(
                enabled=False,
                method=None,
                external_ip=None,
                mapped_port=None,
                mappings=[],
            )

        status = await nat_manager.get_status()
        return NATStatusResponse(
            enabled=status.get("enabled", False),
            method=status.get("method"),
            external_ip=status.get("external_ip"),
            mapped_port=status.get("mapped_port"),
            mappings=status.get("mappings", []),
        )

    async def discover_nat(self) -> dict[str, Any]:
        """Discover NAT devices."""
        nat_manager = getattr(self.session_manager, "nat_manager", None)
        if not nat_manager:
            msg = "NAT manager not available"
            raise ValueError(msg)

        result = await nat_manager.discover()
        return {"status": "discovered", "result": result}

    async def map_nat_port(
        self,
        internal_port: int,
        external_port: Optional[int] = None,
        protocol: str = "tcp",
    ) -> dict[str, Any]:
        """Map a port via NAT."""
        nat_manager = getattr(self.session_manager, "nat_manager", None)
        if not nat_manager:
            msg = "NAT manager not available"
            raise ValueError(msg)

        result = await nat_manager.map_port(
            internal_port,
            external_port,
            protocol,
        )
        return {"status": "mapped", "result": result}

    async def unmap_nat_port(self, port: int, protocol: str = "tcp") -> dict[str, Any]:
        """Unmap a port via NAT."""
        nat_manager = getattr(self.session_manager, "nat_manager", None)
        if not nat_manager:
            msg = "NAT manager not available"
            raise ValueError(msg)

        result = await nat_manager.unmap_port(port, protocol)
        return {"status": "unmapped", "result": result}

    async def refresh_nat_mappings(self) -> dict[str, Any]:
        """Refresh NAT mappings."""
        nat_manager = getattr(self.session_manager, "nat_manager", None)
        if not nat_manager:
            msg = "NAT manager not available"
            raise ValueError(msg)

        result = await nat_manager.refresh_mappings()
        return {"status": "refreshed", "result": result}

    async def scrape_torrent(self, info_hash: str, force: bool = False) -> ScrapeResult:
        """Scrape a torrent."""
        from ccbt.daemon.ipc_protocol import ScrapeResult

        if force:
            success = await self.session_manager.force_scrape(info_hash)
        else:
            # Check cache first
            result = await self.session_manager.get_scrape_result(info_hash)
            if result:
                return ScrapeResult(
                    info_hash=info_hash,
                    seeders=result.seeders,
                    leechers=result.leechers,
                    completed=result.completed,
                    last_scrape_time=result.last_scrape_time,
                    scrape_count=result.scrape_count,
                )

            success = await self.session_manager.force_scrape(info_hash)

        if not success:
            msg = "Scrape failed"
            raise ValueError(msg)

        result = await self.session_manager.get_scrape_result(info_hash)
        if not result:
            msg = "Scrape succeeded but no result found"
            raise ValueError(msg)

        return ScrapeResult(
            info_hash=info_hash,
            seeders=result.seeders,
            leechers=result.leechers,
            completed=result.completed,
            last_scrape_time=result.last_scrape_time,
            scrape_count=result.scrape_count,
        )

    async def list_scrape_results(self) -> ScrapeListResponse:
        """List all cached scrape results."""
        from ccbt.daemon.ipc_protocol import ScrapeListResponse, ScrapeResult

        async with self.session_manager.scrape_cache_lock:
            results = list(self.session_manager.scrape_cache.values())

        scrape_results = [
            ScrapeResult(
                info_hash=result.info_hash,
                seeders=result.seeders,
                leechers=result.leechers,
                completed=result.completed,
                last_scrape_time=result.last_scrape_time,
                scrape_count=result.scrape_count,
            )
            for result in results
        ]

        return ScrapeListResponse(results=scrape_results)

    async def get_config(self) -> dict[str, Any]:
        """Get current config."""
        return self.session_manager.config.model_dump(mode="json")

    async def update_config(self, config_dict: dict[str, Any]) -> dict[str, Any]:
        """Update config."""
        from ccbt.config.config_templates import ConfigTemplates
        from ccbt.models import Config

        current_config = self.session_manager.config
        current_dict = current_config.model_dump(mode="json")
        merged_dict = ConfigTemplates._deep_merge(current_dict, config_dict)  # noqa: SLF001

        try:
            new_config = Config.model_validate(merged_dict)
        except Exception as validation_error:
            msg = f"Invalid configuration: {validation_error}"
            raise ValueError(msg) from validation_error

        from ccbt.cli.config_utils import requires_daemon_restart

        needs_restart = requires_daemon_restart(current_config, new_config)

        if not needs_restart:
            try:
                await self.session_manager.reload_config(new_config)
                return {
                    "status": "updated",
                    "restart_required": False,
                    "config": new_config.model_dump(mode="json"),
                }
            except Exception as reload_error:
                msg = f"Failed to reload configuration: {reload_error}"
                raise ValueError(msg) from reload_error
        else:
            return {
                "status": "updated",
                "restart_required": True,
                "message": "Configuration updated but daemon restart is required to apply changes",
                "config": new_config.model_dump(mode="json"),
            }

    async def get_xet_protocol(self) -> ProtocolInfo:
        """Get Xet protocol information."""
        from ccbt.daemon.ipc_protocol import ProtocolInfo
        from ccbt.protocols.base import ProtocolType

        protocol_manager = getattr(self.session_manager, "protocol_manager", None)
        if not protocol_manager:
            return ProtocolInfo(
                enabled=False,
                status="not_available",
                details={},
            )

        xet_protocol = protocol_manager.get_protocol(ProtocolType.XET)
        if not xet_protocol:
            return ProtocolInfo(
                enabled=False,
                status="not_configured",
                details={},
            )

        # Get protocol info
        protocol_info = (
            xet_protocol.get_protocol_info()
            if hasattr(xet_protocol, "get_protocol_info")
            else {}
        )
        return ProtocolInfo(
            enabled=True,
            status="active",
            details={
                "protocol_type": "xet",
                **protocol_info,
            },
        )

    async def get_ipfs_protocol(self) -> ProtocolInfo:
        """Get IPFS protocol information."""
        from ccbt.daemon.ipc_protocol import ProtocolInfo
        from ccbt.protocols.base import ProtocolType

        protocol_manager = getattr(self.session_manager, "protocol_manager", None)
        if not protocol_manager:
            return ProtocolInfo(
                enabled=False,
                status="not_available",
                details={},
            )

        ipfs_protocol = protocol_manager.get_protocol(ProtocolType.IPFS)
        if not ipfs_protocol:
            return ProtocolInfo(
                enabled=False,
                status="not_configured",
                details={},
            )

        # Get protocol info
        protocol_info = (
            ipfs_protocol.get_protocol_info()
            if hasattr(ipfs_protocol, "get_protocol_info")
            else {}
        )
        is_enabled = bool(protocol_info.get("enabled", True))
        return ProtocolInfo(
            enabled=is_enabled,
            status="active" if is_enabled else "disconnected",
            details={
                "protocol_type": "ipfs",
                **protocol_info,
            },
        )

    async def get_peers_for_torrent(self, info_hash: str) -> list[dict[str, Any]]:
        """Get list of peers for a torrent."""
        return await self.session_manager.get_peers_for_torrent(info_hash)

    async def add_tracker(self, info_hash: str, tracker_url: str) -> dict[str, Any]:
        """Add a tracker URL to a torrent."""
        success = await self.session_manager.add_tracker(info_hash, tracker_url)
        return {"success": success}

    async def remove_tracker(self, info_hash: str, tracker_url: str) -> dict[str, Any]:
        """Remove a tracker URL from a torrent."""
        success = await self.session_manager.remove_tracker(info_hash, tracker_url)
        return {"success": success}

    async def add_xet_folder(
        self,
        folder_path: str,
        tonic_file: Optional[str] = None,
        tonic_link: Optional[str] = None,
        sync_mode: Optional[str] = None,
        source_peers: Optional[list[str]] = None,
        check_interval: Optional[float] = None,
    ) -> AddXetFolderResult:
        """Add XET folder for synchronization."""
        return await self.session_manager.add_xet_folder(
            folder_path=folder_path,
            tonic_file=tonic_file,
            tonic_link=tonic_link,
            sync_mode=sync_mode,
            source_peers=source_peers,
            check_interval=check_interval,
        )

    async def get_xet_folder_metadata_bytes(self, folder_key: str) -> Optional[bytes]:
        """Get raw metadata bytes for a registered XET folder."""
        return await self.session_manager.get_xet_folder_metadata_bytes(folder_key)

    async def remove_xet_folder(self, folder_key: str) -> bool:
        """Remove XET folder from synchronization."""
        return await self.session_manager.remove_xet_folder(folder_key)

    async def list_xet_folders(self) -> list[dict[str, Any]]:
        """List all registered XET folders."""
        return await self.session_manager.list_xet_folders()

    async def get_xet_folder_status(self, folder_key: str) -> Optional[dict[str, Any]]:
        """Get XET folder status."""
        folder = await self.session_manager.get_xet_folder(folder_key)
        if not folder:
            return None

        status = folder.get_status()
        return status.model_dump()

    async def set_xet_folder_sync_mode(
        self,
        folder_key: str,
        sync_mode: str,
        source_peers: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Update the live sync mode for an XET folder."""
        result = await self.session_manager.set_xet_folder_sync_mode(
            folder_key,
            sync_mode,
            source_peers=source_peers,
        )
        if result is None:
            msg = f"XET folder not found: {folder_key}"
            raise ValueError(msg)
        return result

    async def get_xet_discovery_status(self) -> dict[str, Any]:
        """Get shared XET discovery backend status."""
        getter = getattr(self.session_manager, "get_xet_discovery_status", None)
        if callable(getter):
            result = getter()
            return result if isinstance(result, dict) else {}
        return {}

    def get_dht_client_for_xet(self) -> Optional[Any]:
        """Return DHT client for cold tonic link discovery."""
        getter = getattr(self.session_manager, "get_dht_client_for_xet", None)
        return getter() if callable(getter) else None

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
    ) -> dict[str, Any]:
        """Update live policy for all runtimes in a workspace."""
        result = await self.session_manager.set_xet_workspace_policy(
            workspace_id_hex=workspace_id_hex,
            sync_mode=sync_mode,
            source_peers=source_peers,
            auth_scope=auth_scope,
            allowlist_path=allowlist_path,
            require_signed_metadata=require_signed_metadata,
            hash_algorithm=hash_algorithm,
        )
        if result is None:
            msg = f"XET workspace not found: {workspace_id_hex}"
            raise ValueError(msg)
        return result

    def _resolve_local_ipfs(self, *, create_if_missing: bool = True) -> Optional[Any]:
        """Return ``IPFSProtocol`` from ``self.session_manager``."""
        from ccbt.protocols.base import ProtocolType
        from ccbt.protocols.ipfs import IPFSProtocol

        getter = getattr(self.session_manager, "get_ipfs_protocol_instance", None)
        if callable(getter):
            proto = getter(create_if_missing=create_if_missing)
            if isinstance(proto, IPFSProtocol):
                return proto

        protocol_manager = getattr(self.session_manager, "protocol_manager", None)
        if protocol_manager is not None:
            proto = protocol_manager.get_protocol(ProtocolType.IPFS)
            if isinstance(proto, IPFSProtocol):
                return proto

        protocols = getattr(self.session_manager, "protocols", None)
        if isinstance(protocols, list):
            for p in protocols:
                if isinstance(p, IPFSProtocol):
                    return p
        elif isinstance(protocols, dict):
            for p in protocols.values():
                if isinstance(p, IPFSProtocol):
                    return p

        if create_if_missing:
            proto = IPFSProtocol(
                session_manager=self.session_manager,
                enable_local_fallback=True,
            )
            cfg = getattr(self.session_manager, "config", None)
            if cfg is not None:
                proto.configure_from_config(cfg)
            proto.activate_embedded()
            if protocol_manager is not None and hasattr(
                protocol_manager, "register_protocol"
            ):
                protocol_manager.register_protocol(proto)
            return proto
        return None

    async def get_ipfs_status(self) -> dict[str, Any]:
        """Get comprehensive IPFS runtime status."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            return {
                "enabled": False,
                "daemon_connected": False,
                "local_fallback_active": False,
                "mode": "unavailable",
                "state": "disconnected",
                "peer_count": 0,
                "content_count": 0,
                "pinned_count": 0,
                "total_bytes": 0,
                "gateway_urls": [],
            }
        return proto.get_status_summary()

    async def enable_ipfs(self, probe_daemon: bool = True) -> dict[str, Any]:
        """Enable/start IPFS protocol."""
        enabler = getattr(self.session_manager, "enable_ipfs_protocol", None)
        if callable(enabler):
            return await enabler(probe_daemon=probe_daemon)
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            msg = "IPFS protocol unavailable"
            raise RuntimeError(msg)
        if probe_daemon:
            await proto.start_managed(probe_timeout=1.5)
        else:
            proto.activate_embedded()
        return proto.get_status_summary()

    async def disable_ipfs(self) -> dict[str, Any]:
        """Disable/stop IPFS protocol."""
        disabler = getattr(self.session_manager, "disable_ipfs_protocol", None)
        if callable(disabler):
            return await disabler()
        proto = self._resolve_local_ipfs(create_if_missing=False)
        if proto is not None:
            await proto.stop()
            return proto.get_status_summary()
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

    async def ipfs_add(
        self,
        *,
        path: Optional[str] = None,
        text: Optional[str] = None,
        data_hex: Optional[str] = None,
        pin: bool = False,
    ) -> dict[str, Any]:
        """Add file, directory, or raw content to IPFS."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            msg = "IPFS protocol unavailable"
            raise RuntimeError(msg)
        if not proto._is_operational():  # noqa: SLF001
            proto.activate_embedded()
        if path:
            return await proto.add_path(path, pin=pin)
        raw = (
            bytes.fromhex(data_hex)
            if data_hex is not None
            else (text or "").encode("utf-8")
        )
        cid = await proto.add_content(raw)
        if not cid:
            msg = "IPFS returned empty CID"
            raise RuntimeError(msg)
        if pin:
            await proto.pin_content(cid)
        return {
            "cid": cid,
            "size": len(raw),
            "pinned": cid in proto._pinned_cids,  # noqa: SLF001
            "name": "",
            "is_dir": False,
            "file_count": 1,
        }

    async def ipfs_get(
        self,
        cid: str,
        *,
        output_path: Optional[str] = None,
    ) -> dict[str, Any]:
        """Retrieve IPFS content by CID or ipfs:// URI."""
        import base64

        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            msg = "IPFS protocol unavailable"
            raise RuntimeError(msg)
        if not proto._is_operational():  # noqa: SLF001
            proto.activate_embedded()
        if output_path:
            saved = await proto.get_to_path(cid, output_path)
            if saved is None:
                msg = f"IPFS content not found: {cid}"
                raise LookupError(msg)
            return saved
        payload = await proto.get_content(cid)
        if payload is None:
            msg = f"IPFS content not found: {cid}"
            raise LookupError(msg)
        preview = payload[:4096].decode("utf-8", errors="replace")
        return {
            "cid": cid,
            "size": len(payload),
            "preview": preview,
            "data_b64": base64.b64encode(payload).decode("ascii")
            if len(payload) <= 1_048_576
            else None,
        }

    async def ipfs_pin(self, cid: str) -> dict[str, Any]:
        """Pin IPFS content by CID."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            msg = "IPFS protocol unavailable"
            raise RuntimeError(msg)
        if not proto._is_operational():  # noqa: SLF001
            proto.activate_embedded()
        ok = await proto.pin_content(cid)
        return {"cid": cid, "pinned": bool(ok)}

    async def ipfs_unpin(self, cid: str) -> dict[str, Any]:
        """Unpin IPFS content by CID."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            msg = "IPFS protocol unavailable"
            raise RuntimeError(msg)
        if not proto._is_operational():  # noqa: SLF001
            proto.activate_embedded()
        ok = await proto.unpin_content(cid)
        return {"cid": cid, "pinned": False, "unpinned": bool(ok)}

    async def ipfs_list_content(self) -> list[dict[str, Any]]:
        """List all tracked IPFS content items."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            return []
        stats_map = proto.get_all_content_stats()
        items = [{"cid": cid_key, **meta} for cid_key, meta in stats_map.items()]
        items.sort(
            key=lambda x: float(x.get("last_accessed") or 0.0),
            reverse=True,
        )
        return items

    async def ipfs_get_stats(
        self,
        *,
        cid: Optional[str] = None,
        all_stats: bool = False,
    ) -> dict[str, Any]:
        """Get IPFS content statistics."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            return {"stats": {}}
        if all_stats or not cid:
            return {"stats": proto.get_all_content_stats()}
        single = proto.get_content_stats(cid)
        if single is None:
            msg = f"No IPFS stats found for CID: {cid}"
            raise LookupError(msg)
        return {"cid": cid, "stats": single}

    async def ipfs_list_peers(self) -> list[dict[str, Any]]:
        """List connected IPFS swarm peers."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            return []
        peers_map = proto.get_ipfs_peers()
        return [
            {
                "peer_id": p.peer_id,
                "multiaddr": p.multiaddr,
                "protocols": list(p.protocols),
                "last_seen": p.last_seen,
                "bytes_sent": p.bytes_sent,
                "bytes_received": p.bytes_received,
            }
            for p in peers_map.values()
        ]

    async def ipfs_connect_peer(self, multiaddr: str) -> dict[str, Any]:
        """Connect to an IPFS peer multiaddr."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            msg = "IPFS protocol unavailable"
            raise RuntimeError(msg)
        if not proto._is_operational():  # noqa: SLF001
            proto.activate_embedded()
        ok = await proto.connect_multiaddr(multiaddr)
        return {"multiaddr": multiaddr, "connected": bool(ok)}

    async def ipfs_disconnect_peer(self, peer_id: str) -> dict[str, Any]:
        """Disconnect from an IPFS peer."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is not None:
            await proto.disconnect_peer(peer_id)
        return {"peer_id": peer_id, "disconnected": True}

    async def ipfs_find_providers(self, cid: str) -> dict[str, Any]:
        """Find IPFS DHT providers for a CID."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            return {"cid": cid, "providers": []}
        providers = await proto.find_providers(cid)
        return {"cid": cid, "providers": providers, "count": len(providers)}

    async def ipfs_manage_gateway(
        self, action: str, gateway_url: str
    ) -> dict[str, Any]:
        """Add or remove an IPFS HTTP gateway URL."""
        proto = self._resolve_local_ipfs(create_if_missing=True)
        if proto is None:
            msg = "IPFS protocol unavailable"
            raise RuntimeError(msg)
        if action == "add":
            proto.add_gateway(gateway_url)
        elif action == "remove":
            proto.remove_gateway(gateway_url)
        else:
            msg = f"Unknown gateway action: {action}"
            raise ValueError(msg)
        return {
            "action": action,
            "gateway_url": gateway_url,
            "gateway_urls": list(proto.ipfs_gateway_urls),
        }

    def _resolve_local_messenger(self) -> Any:
        """Resolve or create local P2PMessengerService."""
        getter = getattr(self.session_manager, "get_messenger_service", None)
        if callable(getter):
            return getter()
        svc = getattr(self, "_fallback_messenger_service", None)
        if svc is None:
            from ccbt.messenger.service import P2PMessengerService

            cfg = getattr(self.session_manager, "config", None)
            svc = P2PMessengerService(
                config=cfg,
                ipfs_protocol=self._resolve_local_ipfs(create_if_missing=False),
            )
            self._fallback_messenger_service = svc
        return svc

    async def xet_get_magic(self, workspace_id: Optional[str] = None) -> dict[str, Any]:
        """Get active XET magic number profile."""
        from ccbt.storage.xet_magic import get_xet_magic_registry

        reg = get_xet_magic_registry()
        if workspace_id:
            return reg.resolve(workspace_id).to_public_dict()
        return reg.get_status()

    async def xet_set_magic(
        self,
        *,
        mode: str = "hf_default",
        custom_magic: Optional[str] = None,
        workspace_id: Optional[str] = None,
        reject_magic_mismatch: Optional[bool] = None,
    ) -> dict[str, Any]:
        """Configure XET magic number profile locally."""
        from ccbt.storage.xet_magic import get_xet_magic_registry

        reg = get_xet_magic_registry()
        cfg = getattr(self.session_manager, "config", None)
        xet_cfg = getattr(cfg, "xet_sync", None) if cfg else None
        if workspace_id:
            prof = reg.bind_workspace(
                workspace_id, mode=mode, custom_magic=custom_magic
            )
        elif mode == "hf_default" or not custom_magic:
            prof = reg.reset_default()
            if xet_cfg is not None:
                xet_cfg.magic_mode = "hf_default"
                xet_cfg.custom_magic = None
                if reject_magic_mismatch is not None:
                    xet_cfg.reject_magic_mismatch = bool(reject_magic_mismatch)
        else:
            prof = reg.set_default(custom_magic, mode=mode)
            if xet_cfg is not None:
                xet_cfg.magic_mode = mode
                xet_cfg.custom_magic = custom_magic
                if reject_magic_mismatch is not None:
                    xet_cfg.reject_magic_mismatch = bool(reject_magic_mismatch)
        res = prof.to_public_dict()
        res["workspace_id"] = workspace_id
        res["reject_magic_mismatch"] = (
            bool(reject_magic_mismatch)
            if reject_magic_mismatch is not None
            else bool(getattr(xet_cfg, "reject_magic_mismatch", True))
        )
        return res

    async def msg_get_status(self) -> dict[str, Any]:
        """Get local messenger status."""
        return self._resolve_local_messenger().get_status()

    async def msg_get_identity(self) -> dict[str, Any]:
        """Get local messenger Ed25519 identity."""
        return self._resolve_local_messenger().get_identity()

    async def msg_add_contact(
        self,
        *,
        public_key: str,
        alias: str,
        trusted: bool = True,
        notes: str = "",
        relay_hints: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Add or update contact locally."""
        return self._resolve_local_messenger().add_contact(
            public_key,
            alias,
            trusted=trusted,
            notes=notes,
            relay_hints=relay_hints,
        )

    async def msg_remove_contact(self, public_key: str) -> dict[str, Any]:
        """Remove contact locally."""
        removed = self._resolve_local_messenger().remove_contact(public_key)
        return {"public_key": public_key, "removed": removed}

    async def msg_list_contacts(self) -> list[dict[str, Any]]:
        """List contacts locally."""
        return self._resolve_local_messenger().list_contacts()

    async def msg_create_room(
        self,
        *,
        name: str,
        members: Optional[list[str]] = None,
        workspace_id: Optional[str] = None,
        room_type: str = "group",
        topic: str = "",
        relay_urls: Optional[list[str]] = None,
        onion_hub_url: Optional[str] = None,
        host_onion_hub: bool = False,
        info_hash_hex: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create room locally."""
        return await self._resolve_local_messenger().create_room(
            name,
            members=members,
            workspace_id=workspace_id,
            room_type=room_type,
            topic=topic,
            relay_urls=relay_urls,
            onion_hub_url=onion_hub_url,
            host_onion_hub=host_onion_hub,
            info_hash_hex=info_hash_hex,
        )

    async def msg_room_action(self, action: str, **params: Any) -> dict[str, Any]:
        """Dispatch multiuser room lifecycle action locally."""
        svc = self._resolve_local_messenger()
        if action == "info":
            return svc.get_room_info(str(params.get("room_id", "")))
        if action == "invite":
            return svc.create_room_invite(
                str(params.get("room_id", "")),
                role=str(params.get("role", "member")),
                ttl_seconds=int(params.get("ttl_seconds", 604800)),
            )
        if action == "join":
            return await svc.join_room(
                str(params.get("invite_uri", "")),
                nickname=str(params.get("nickname", "")),
            )
        if action == "join_swarm":
            return await svc.join_swarm_room(
                str(params.get("swarm_id", "")),
                name=str(params.get("name", "")),
                workspace_id=params.get("workspace_id"),
                info_hash_hex=params.get("info_hash_hex"),
                nickname=str(params.get("nickname", "")),
                relay_urls=params.get("relay_urls"),
            )
        if action == "leave":
            return await svc.leave_room(
                str(params.get("room_id", "")),
                purge_local=bool(params.get("purge_local", False)),
            )
        if action == "kick":
            return await svc.kick_member(
                str(params.get("room_id", "")),
                str(params.get("target_pk", "")),
                reason=str(params.get("reason", "")),
            )
        if action == "ban":
            return await svc.ban_member(
                str(params.get("room_id", "")),
                str(params.get("target_pk", "")),
                reason=str(params.get("reason", "")),
            )
        if action == "set_role":
            return await svc.set_member_role(
                str(params.get("room_id", "")),
                str(params.get("target_pk", "")),
                str(params.get("new_role", "member")),
            )
        if action == "rotate_keys":
            return await svc.rotate_room_keys(str(params.get("room_id", "")))
        if action == "set_topic":
            return await svc.set_room_topic(
                str(params.get("room_id", "")),
                topic=str(params.get("topic", "")),
                name=params.get("name"),
            )
        if action == "sync":
            return await svc.sync_room_dag(str(params.get("room_id", "")))
        msg = f"Unknown room action: {action}"
        raise ValueError(msg)

    async def msg_message_action(self, action: str, **params: Any) -> dict[str, Any]:
        """Dispatch rich message / presence action locally."""
        svc = self._resolve_local_messenger()
        if action == "edit":
            return await svc.edit_message(
                str(params.get("msg_id", "")), str(params.get("new_text", ""))
            )
        if action == "redact":
            return await svc.redact_message(
                str(params.get("msg_id", "")),
                reason=str(params.get("reason", "")),
            )
        if action == "react":
            return await svc.react_message(
                str(params.get("msg_id", "")),
                str(params.get("emoji", "")),
                remove=bool(params.get("remove", False)),
            )
        if action == "pin":
            return await svc.pin_message(
                str(params.get("msg_id", "")),
                pinned=bool(params.get("pinned", True)),
            )
        if action == "presence":
            return await svc.publish_presence(
                str(params.get("room_id", "")),
                status=str(params.get("status", "online")),
                nickname=str(params.get("nickname", "")),
            )
        if action == "get_presence":
            room_id = str(params.get("room_id", ""))
            return {"room_id": room_id, "presence": svc.get_room_presence(room_id)}
        msg = f"Unknown message action: {action}"
        raise ValueError(msg)

    async def msg_list_rooms(self) -> list[dict[str, Any]]:
        """List rooms locally."""
        return self._resolve_local_messenger().list_rooms()

    async def msg_send(
        self,
        *,
        text: str,
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send E2EE message locally."""
        return await self._resolve_local_messenger().send_message(
            text,
            recipient_pk_hex=recipient,
            room_id=room_id,
            reply_to=reply_to,
        )

    async def msg_send_attachment(
        self,
        *,
        file_path: str,
        caption: str = "",
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        transport: Optional[str] = None,
    ) -> dict[str, Any]:
        """Encrypt and send file attachment locally."""
        return await self._resolve_local_messenger().send_attachment(
            Path(file_path),
            caption=caption,
            recipient_pk_hex=recipient,
            room_id=room_id,
            transport=transport,
        )

    async def msg_fetch_attachment(
        self, *, msg_id: str, output_path: str
    ) -> dict[str, Any]:
        """Decrypt and save received attachment locally."""
        return await self._resolve_local_messenger().fetch_attachment(
            msg_id, Path(output_path)
        )

    async def msg_share_workspace(
        self,
        *,
        folder_path: str,
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        sync_mode: str = "best_effort",
        include_magic_seed: bool = True,
    ) -> dict[str, Any]:
        """Send E2EE XET workspace invite locally."""
        return await self._resolve_local_messenger().share_workspace(
            Path(folder_path),
            recipient_pk_hex=recipient,
            room_id=room_id,
            sync_mode=sync_mode,
            include_magic_seed=include_magic_seed,
        )

    async def msg_accept_invite(self, *, msg_id: str) -> dict[str, Any]:
        """Accept E2EE XET workspace invite locally."""
        return self._resolve_local_messenger().accept_workspace_invite(msg_id)

    async def msg_publish_file_update(
        self,
        *,
        workspace_id: str,
        folder_root: str,
        relative_path: str,
        change_type: str = "modified",
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Publish live E2EE XET file delta card locally."""
        return await self._resolve_local_messenger().publish_file_update(
            workspace_id=workspace_id,
            folder_root=Path(folder_root),
            relative_path=relative_path,
            change_type=change_type,
            recipient_pk_hex=recipient,
            room_id=room_id,
        )

    async def msg_list_messages(
        self, *, room_id: Optional[str] = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """List decrypted messages locally."""
        return self._resolve_local_messenger().list_messages(room_id, limit=limit)

    async def msg_mark_read(self, *, room_id: str) -> dict[str, Any]:
        """Mark room read locally."""
        self._resolve_local_messenger().mark_read(room_id)
        return {"room_id": room_id, "marked_read": True}

    async def msg_sync_offline(self) -> dict[str, Any]:
        """Sync blind relays & offline mailboxes locally."""
        return await self._resolve_local_messenger().sync_offline_and_relays()

    async def msg_get_relay_status(self) -> dict[str, Any]:
        """Get secure relay status locally."""
        return self._resolve_local_messenger().relay.get_status()

    async def msg_configure_relay(
        self,
        *,
        enable_secure_relay: Optional[bool] = None,
        relay_urls: Optional[list[str]] = None,
        auth_token: Optional[str] = None,
        secure_relay_only: Optional[bool] = None,
        trusted_relay_peers: Optional[list[str]] = None,
        enable_dht_offline_inbox: Optional[bool] = None,
        offline_store_backend: Optional[str] = None,
        offline_ttl_seconds: Optional[int] = None,
    ) -> dict[str, Any]:
        """Configure secure relay parameters locally."""
        svc = self._resolve_local_messenger()
        return svc.relay.configure(
            enable_secure_relay=enable_secure_relay,
            relay_urls=relay_urls,
            auth_token=auth_token,
            secure_relay_only=secure_relay_only,
            trusted_relay_peers=trusted_relay_peers,
            enable_dht_offline_inbox=enable_dht_offline_inbox,
            offline_store_backend=offline_store_backend,
            offline_ttl_seconds=offline_ttl_seconds,
        )

    def _resolve_local_tor_controller(self) -> Any:
        """Resolve or create local TorController."""
        getter = getattr(self.session_manager, "get_tor_controller", None)
        if callable(getter):
            return getter()
        ctrl = getattr(self, "_fallback_tor_controller", None)
        if ctrl is None:
            from ccbt.config.config import get_config
            from ccbt.proxy.tor_controller import TorController

            cfg = getattr(self.session_manager, "config", None) or get_config()
            tor_cfg = getattr(cfg, "tor", None)
            ctrl = TorController(
                host=str(getattr(tor_cfg, "control_host", "127.0.0.1")),
                port=int(getattr(tor_cfg, "control_port", 9051)),
                password=getattr(tor_cfg, "control_password", None),
                cookie_file=getattr(tor_cfg, "control_cookie_file", None),
            )
            self._fallback_tor_controller = ctrl
        return ctrl

    async def tor_get_status(self) -> dict[str, Any]:
        """Get Tor routing, leak-guard, and hidden-service status locally."""
        fn = getattr(self.session_manager, "get_tor_status", None)
        if callable(fn):
            return await fn()
        from ccbt.config.config import get_config
        from ccbt.proxy.tor_dialer import get_tor_isolation_manager
        from ccbt.security.tor_guard import TorAnonymityGuard

        cfg = getattr(self.session_manager, "config", None) or get_config()
        posture = TorAnonymityGuard.get_posture_report(cfg)
        tor_cfg = getattr(cfg, "tor", None)
        if bool(getattr(tor_cfg, "control_enabled", False)):
            ctrl = self._resolve_local_tor_controller()
            posture["control"] = await ctrl.get_status()
            posture["onion_services"] = posture["control"].get("onion_services", [])
        else:
            posture["control"] = {"connected": False, "enabled": False}
        posture["socks_host"] = getattr(tor_cfg, "socks_host", "127.0.0.1")
        posture["socks_port"] = getattr(tor_cfg, "socks_port", 9050)
        posture["primary_onion_host"] = None
        posture["isolation_generation"] = get_tor_isolation_manager().generation
        return posture

    async def tor_configure(self, **kwargs: Any) -> dict[str, Any]:
        """Update Tor runtime configuration locally."""
        fn = getattr(self.session_manager, "configure_tor", None)
        if callable(fn):
            return await fn(**kwargs)
        from ccbt.config.config import get_config

        cfg = getattr(self.session_manager, "config", None) or get_config()
        tor_cfg = getattr(cfg, "tor", None)
        if tor_cfg is None:
            msg = "Tor configuration section unavailable"
            raise RuntimeError(msg)
        for field in (
            "enabled",
            "privacy_mode",
            "socks_host",
            "socks_port",
            "control_enabled",
            "control_host",
            "control_port",
            "control_password",
            "enable_onion_seeding",
            "stream_isolation",
            "anonymous_handshake",
            "fail_closed",
        ):
            if field in kwargs and kwargs[field] is not None:
                setattr(tor_cfg, field, kwargs[field])
        return await self.tor_get_status()

    async def tor_rotate_circuits(self, *, force: bool = False) -> dict[str, Any]:
        """Rotate local SOCKS5 isolation credentials and signal NEWNYM if enabled."""
        fn = getattr(self.session_manager, "rotate_tor_circuits", None)
        if callable(fn):
            return await fn(force=force)
        from ccbt.config.config import get_config
        from ccbt.proxy.tor_dialer import get_tor_isolation_manager

        gen = get_tor_isolation_manager().rotate_all()
        cfg = getattr(self.session_manager, "config", None) or get_config()
        tor_cfg = getattr(cfg, "tor", None)
        newnym: dict[str, Any] = {"rotated": False, "reason": "control_disabled"}
        if bool(getattr(tor_cfg, "control_enabled", False)):
            ctrl = self._resolve_local_tor_controller()
            newnym = await ctrl.rotate_circuits(force=force)
        return {"isolation_generation": gen, "newnym": newnym}

    async def tor_add_onion_service(
        self,
        *,
        local_port: int,
        virtual_port: int = 6881,
        purpose: str = "bittorrent",
        private_key_blob: Optional[str] = None,
    ) -> dict[str, Any]:
        """Provision a Tor v3 Hidden Service via ControlPort locally."""
        ctrl = self._resolve_local_tor_controller()
        handle = await ctrl.add_onion_service(
            local_port,
            virtual_port=virtual_port,
            private_key_blob=private_key_blob,
            purpose=purpose,
        )
        return handle.to_dict()

    async def tor_remove_onion_service(self, *, service_id: str) -> dict[str, Any]:
        """Tear down an active Tor v3 Hidden Service locally."""
        ctrl = self._resolve_local_tor_controller()
        removed = await ctrl.remove_onion_service(service_id)
        return {"service_id": service_id, "removed": removed}

    async def start_media_stream(
        self,
        info_hash: str,
        file_index: int,
        port: Optional[int] = None,
    ) -> MediaStreamStartResponse:
        """Start a media stream for a torrent file."""
        result = await self.session_manager.start_media_stream(
            info_hash,
            file_index=file_index,
            port=port,
        )
        return MediaStreamStartResponse.model_validate(result)

    async def stop_media_stream(self, stream_id: str) -> bool:
        """Stop an active media stream."""
        return await self.session_manager.stop_media_stream(stream_id)

    async def get_media_stream_status(
        self,
        stream_id: Optional[str] = None,
        info_hash: Optional[str] = None,
    ) -> Optional[MediaStreamStatusResponse]:
        """Get media stream status."""
        status = await self.session_manager.get_media_stream_status(
            stream_id=stream_id,
            info_hash_hex=info_hash,
        )
        if status is None:
            return None
        return MediaStreamStatusResponse.model_validate(status)

    async def launch_media_player(self, stream_url: str) -> dict[str, Any]:
        """Launch the local media player against a stream URL."""
        config = get_config()
        media_config = getattr(config, "media", None)
        return launch_media_player(
            stream_url,
            vlc_executable_path=(
                getattr(media_config, "vlc_executable_path", None)
                if media_config is not None
                else None
            ),
        )

    async def set_rate_limits(
        self,
        info_hash: str,
        download_kib: int,
        upload_kib: int,
    ) -> bool:
        """Set per-torrent rate limits."""
        return await self.session_manager.set_rate_limits(
            info_hash, download_kib, upload_kib
        )

    async def force_announce(self, info_hash: str) -> bool:
        """Force a tracker announce for a torrent."""
        return await self.session_manager.force_announce(info_hash)

    async def refresh_pex(self, info_hash: str) -> dict[str, Any]:
        """Refresh PEX (Peer Exchange) for a torrent."""
        success = await self.session_manager.refresh_pex(info_hash)
        return {"success": success, "info_hash": info_hash}

    async def rehash_torrent(self, info_hash: str) -> dict[str, Any]:
        """Rehash all pieces for a torrent."""
        success = await self.session_manager.rehash_torrent(info_hash)
        return {"success": success, "info_hash": info_hash}

    async def export_session_state(self, path: str) -> None:
        """Export session state to a file."""
        from pathlib import Path

        await self.session_manager.export_session_state(Path(path))

    async def import_session_state(self, path: str) -> dict[str, Any]:
        """Import session state from a file."""
        from pathlib import Path

        return await self.session_manager.import_session_state(Path(path))

    async def get_global_stats(self) -> dict[str, Any]:
        """Get global statistics across all torrents."""
        return await self.session_manager.get_global_stats()

    async def global_pause_all(self) -> dict[str, Any]:
        """Pause all torrents."""
        return await self.session_manager.global_pause_all()

    async def global_resume_all(self) -> dict[str, Any]:
        """Resume all paused torrents."""
        return await self.session_manager.global_resume_all()

    async def global_force_start_all(self) -> dict[str, Any]:
        """Force start all torrents."""
        return await self.session_manager.global_force_start_all()

    async def global_set_rate_limits(self, download_kib: int, upload_kib: int) -> bool:
        """Set global rate limits."""
        return await self.session_manager.global_set_rate_limits(
            download_kib, upload_kib
        )

    async def set_per_peer_rate_limit(
        self, info_hash: str, peer_key: str, upload_limit_kib: int
    ) -> bool:
        """Set per-peer upload rate limit."""
        return await self.session_manager.set_per_peer_rate_limit(
            info_hash, peer_key, upload_limit_kib
        )

    async def get_per_peer_rate_limit(
        self, info_hash: str, peer_key: str
    ) -> Optional[int]:
        """Get per-peer upload rate limit."""
        return await self.session_manager.get_per_peer_rate_limit(info_hash, peer_key)

    async def set_all_peers_rate_limit(self, upload_limit_kib: int) -> int:
        """Set per-peer upload rate limit for all peers."""
        return await self.session_manager.set_all_peers_rate_limit(upload_limit_kib)

    async def resume_from_checkpoint(
        self,
        info_hash: bytes,
        checkpoint: Any,
        torrent_path: Optional[str] = None,
    ) -> str:
        """Resume download from checkpoint."""
        return await self.session_manager.resume_from_checkpoint(
            info_hash,
            checkpoint,
            torrent_path=torrent_path,
        )

    async def get_scrape_result(self, info_hash: str) -> Optional[Any]:
        """Get cached scrape result for a torrent."""
        # Access scrape_cache via scrape_cache_lock
        if not hasattr(self.session_manager, "scrape_cache") or not hasattr(
            self.session_manager, "scrape_cache_lock"
        ):
            return None
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
        except ValueError:
            return None

        try:
            async with self.session_manager.scrape_cache_lock:
                return self.session_manager.scrape_cache.get(info_hash_bytes)
        except (AttributeError, KeyError):
            return None

    async def set_torrent_option(
        self,
        info_hash: str,
        key: str,
        value: Any,
    ) -> bool:
        """Set a per-torrent configuration option."""
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
            async with self.session_manager.lock:
                torrent_session = self.session_manager.torrents.get(info_hash_bytes)
                if not torrent_session:
                    return False

                torrent_session.options[key] = value
                torrent_session.apply_per_torrent_options()
                return True
        except Exception:
            self.logger.exception("Failed to set torrent option")
            return False

    async def get_torrent_option(
        self,
        info_hash: str,
        key: str,
    ) -> Optional[Any]:
        """Get a per-torrent configuration option value."""
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
            async with self.session_manager.lock:
                torrent_session = self.session_manager.torrents.get(info_hash_bytes)
                if not torrent_session:
                    return None

                return torrent_session.options.get(key)
        except Exception:
            self.logger.exception("Failed to get torrent option")
            return None

    async def get_torrent_config(
        self,
        info_hash: str,
    ) -> dict[str, Any]:
        """Get all per-torrent configuration options and rate limits."""
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
            async with self.session_manager.lock:
                torrent_session = self.session_manager.torrents.get(info_hash_bytes)
                if not torrent_session:
                    return {"options": {}, "rate_limits": {}}

                # Get options
                options = dict(torrent_session.options)

                # Get rate limits
                rate_limits_raw = self.session_manager.get_per_torrent_limits(
                    info_hash_bytes
                )
                rate_limits = rate_limits_raw.copy() if rate_limits_raw else {}

                return {
                    "options": options,
                    "rate_limits": rate_limits,
                }
        except Exception:
            self.logger.exception("Failed to get torrent config")
            return {"options": {}, "rate_limits": {}}

    async def reset_torrent_options(
        self,
        info_hash: str,
        key: Optional[str] = None,
    ) -> bool:
        """Reset per-torrent configuration options."""
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
            async with self.session_manager.lock:
                torrent_session = self.session_manager.torrents.get(info_hash_bytes)
                if not torrent_session:
                    return False

                if key:
                    torrent_session.options.pop(key, None)
                else:
                    torrent_session.options.clear()

                torrent_session.apply_per_torrent_options()
                return True
        except Exception:
            self.logger.exception("Failed to reset torrent options")
            return False

    async def save_torrent_checkpoint(
        self,
        info_hash: str,
    ) -> bool:
        """Manually save checkpoint for a torrent."""
        try:
            info_hash_bytes = bytes.fromhex(info_hash)
            async with self.session_manager.lock:
                torrent_session = self.session_manager.torrents.get(info_hash_bytes)
                if not torrent_session:
                    return False

                if not hasattr(torrent_session, "checkpoint_controller"):
                    return False

                await torrent_session.checkpoint_controller.save_checkpoint_state(
                    torrent_session
                )
                return True
        except Exception:
            self.logger.exception("Failed to save torrent checkpoint")
            return False


class DaemonSessionAdapter(SessionAdapter):
    """Adapter for daemon IPC client."""

    def __init__(self, ipc_client: Any):
        """Initialize daemon session adapter.

        Args:
            ipc_client: IPCClient instance

        """
        self.ipc_client = ipc_client
        # Try to get config from IPC client if available
        self.config = None
        self.logger = logging.getLogger(__name__)

    def _convert_peer_list_response(
        self, peer_list_response: Any
    ) -> list[dict[str, Any]]:
        """Convert PeerListResponse to list of peer dictionaries.

        Args:
            peer_list_response: PeerListResponse from IPC client

        Returns:
            List of peer dictionaries with keys: ip, port, download_rate, upload_rate, choked, client

        """
        return [
            {
                "ip": peer_info.ip,
                "port": peer_info.port,
                "download_rate": peer_info.download_rate,
                "upload_rate": peer_info.upload_rate,
                "choked": peer_info.choked,
                "client": peer_info.client,
            }
            for peer_info in peer_list_response.peers
        ]

    def _convert_global_stats_response(self, stats_response: Any) -> dict[str, Any]:
        """Convert GlobalStatsResponse to dictionary.

        Args:
            stats_response: GlobalStatsResponse from IPC client

        Returns:
            Dictionary with aggregated stats (num_torrents, num_active, etc.)

        """
        return {
            "num_torrents": stats_response.num_torrents,
            "num_active": stats_response.num_active,
            "num_paused": stats_response.num_paused,
            "download_rate": stats_response.total_download_rate,
            "upload_rate": stats_response.total_upload_rate,
            "total_downloaded": stats_response.total_downloaded,
            "total_uploaded": stats_response.total_uploaded,
            **stats_response.stats,
        }

    async def add_tracker(self, info_hash: str, tracker_url: str) -> dict[str, Any]:
        """Add a tracker URL to a torrent."""
        return await self.ipc_client.add_tracker(info_hash, tracker_url)

    async def remove_tracker(self, info_hash: str, tracker_url: str) -> dict[str, Any]:
        """Remove a tracker URL from a torrent."""
        return await self.ipc_client.remove_tracker(info_hash, tracker_url)

    async def global_pause_all(self) -> dict[str, Any]:
        """Pause all torrents."""
        return await self.ipc_client.global_pause_all()

    async def global_resume_all(self) -> dict[str, Any]:
        """Resume all paused torrents."""
        return await self.ipc_client.global_resume_all()

    async def global_force_start_all(self) -> dict[str, Any]:
        """Force start all torrents."""
        return await self.ipc_client.global_force_start_all()

    async def global_set_rate_limits(self, download_kib: int, upload_kib: int) -> bool:
        """Set global rate limits for all torrents."""
        return await self.ipc_client.global_set_rate_limits(download_kib, upload_kib)

    async def set_per_peer_rate_limit(
        self,
        info_hash: str,
        peer_key: str,
        upload_limit_kib: int,
    ) -> bool:
        """Set upload rate limit for a specific peer."""
        return await self.ipc_client.set_per_peer_rate_limit(
            info_hash, peer_key, upload_limit_kib
        )

    async def get_per_peer_rate_limit(
        self,
        info_hash: str,
        peer_key: str,
    ) -> int:
        """Get upload rate limit for a specific peer."""
        return await self.ipc_client.get_per_peer_rate_limit(info_hash, peer_key)

    async def set_all_peers_rate_limit(self, upload_limit_kib: int) -> int:
        """Set upload rate limit for all peers across all torrents."""
        return await self.ipc_client.set_all_peers_rate_limit(upload_limit_kib)

    async def add_torrent(
        self,
        path_or_magnet: str,
        output_dir: Optional[str] = None,
        resume: bool = False,
    ) -> str:
        """Add torrent or magnet."""
        try:
            return await self.ipc_client.add_torrent(
                path_or_magnet, output_dir=output_dir, resume=resume
            )
        except aiohttp.ClientConnectorError as e:
            # Connection refused - daemon not running or IPC server not accessible
            self.logger.exception(
                "Cannot connect to daemon IPC server to add torrent. "
                "Is the daemon running? Try 'btbt daemon start'"
            )
            msg = (
                f"Cannot connect to daemon IPC server: {e}. "
                "Is the daemon running? Try 'btbt daemon start'"
            )
            raise RuntimeError(msg) from e
        except aiohttp.ClientResponseError as e:
            # HTTP error response from daemon
            self.logger.exception(
                "Daemon returned error %d when adding torrent: %s",
                e.status,
                e.message,
            )
            msg = f"Daemon error when adding torrent: HTTP {e.status}: {e.message}"
            raise RuntimeError(msg) from e
        except Exception as e:
            # Other errors
            self.logger.exception("Error adding torrent to daemon")
            msg = f"Error communicating with daemon: {e}"
            raise RuntimeError(msg) from e

    async def set_torrent_option(
        self,
        info_hash: str,
        key: str,
        value: Any,
    ) -> bool:
        """Set a per-torrent configuration option."""
        return await self.ipc_client.set_torrent_option(info_hash, key, value)

    async def get_torrent_option(
        self,
        info_hash: str,
        key: str,
    ) -> Optional[Any]:
        """Get a per-torrent configuration option value."""
        return await self.ipc_client.get_torrent_option(info_hash, key)

    async def get_torrent_config(
        self,
        info_hash: str,
    ) -> dict[str, Any]:
        """Get all per-torrent configuration options and rate limits."""
        return await self.ipc_client.get_torrent_config(info_hash)

    async def reset_torrent_options(
        self,
        info_hash: str,
        key: Optional[str] = None,
    ) -> bool:
        """Reset per-torrent configuration options."""
        return await self.ipc_client.reset_torrent_options(info_hash, key=key)

    async def save_torrent_checkpoint(
        self,
        info_hash: str,
    ) -> bool:
        """Manually save checkpoint for a torrent."""
        return await self.ipc_client.save_torrent_checkpoint(info_hash)

    async def remove_torrent(self, info_hash: str) -> bool:
        """Remove torrent."""
        return await self.ipc_client.remove_torrent(info_hash)

    async def import_session_state(self, path: str) -> dict[str, Any]:
        """Import session state from a file."""
        try:
            result = await self.ipc_client.import_session_state(path)
            # IPC client returns dict with imported state
            return result.get("state", result)
        except Exception:
            logger = logging.getLogger(__name__)
            logger.exception("Error importing session state from %s", path)
            raise

    async def resume_from_checkpoint(
        self,
        info_hash: bytes,
        checkpoint: Any,
        torrent_path: Optional[str] = None,
    ) -> str:
        """Resume download from checkpoint.

        Args:
            info_hash: Torrent info hash (bytes) - Note: This method uses bytes instead of hex string
                for compatibility with checkpoint data structures. Internally converts to hex string
                for IPC communication.
            checkpoint: Checkpoint data
            torrent_path: Optional explicit torrent file path

        Returns:
            Info hash hex string of resumed torrent

        Raises:
            RuntimeError: If daemon connection fails or IPC communication error occurs

        """
        try:
            # Convert bytes to hex string for IPC client (IPC protocol uses hex strings)
            info_hash_hex = info_hash.hex()
            result = await self.ipc_client.resume_from_checkpoint(
                info_hash_hex,
                checkpoint,
                torrent_path=torrent_path,
            )
            # IPC client returns dict with info_hash
            return result.get("info_hash", info_hash_hex)
        except Exception:
            logger = logging.getLogger(__name__)
            logger.exception(
                "Error resuming from checkpoint for torrent %s", info_hash.hex()
            )
            raise

    async def get_global_stats(self) -> dict[str, Any]:
        """Get global statistics across all torrents.

        Returns:
            Dictionary with aggregated stats (num_torrents, num_active, etc.)

        Raises:
            RuntimeError: If daemon connection fails or IPC communication error occurs

        """
        try:
            stats_response = await self.ipc_client.get_global_stats()
            return self._convert_global_stats_response(stats_response)
        except aiohttp.ClientConnectorError as e:
            # Connection refused - daemon not running or IPC server not accessible
            self.logger.exception(
                "Cannot connect to daemon IPC server to get global stats. "
                "Is the daemon running? Try 'btbt daemon start'"
            )
            error_msg = f"Cannot connect to daemon IPC server: {_safe_error_str(e)}. Is the daemon running? Try 'btbt daemon start'"
            raise RuntimeError(error_msg) from e
        except aiohttp.ClientResponseError as e:
            # HTTP error response from daemon
            self.logger.exception(
                "Daemon returned error %d when getting global stats: %s",
                e.status,
                e.message,
            )
            msg = (
                f"Daemon error when getting global stats: HTTP {e.status}: {e.message}"
            )
            raise RuntimeError(msg) from e
        except Exception as e:
            # Other errors - raise exception
            self.logger.exception("Error getting global stats")
            msg = f"Error communicating with daemon: {e}"
            raise RuntimeError(msg) from e

    async def list_torrents(self) -> list[TorrentStatusResponse]:
        """List all torrents."""
        return await self.ipc_client.list_torrents()

    async def get_torrent_status(
        self, info_hash: str
    ) -> Optional[TorrentStatusResponse]:
        """Get torrent status."""
        return await self.ipc_client.get_torrent_status(info_hash)

    async def pause_torrent(self, info_hash: str) -> bool:
        """Pause torrent."""
        return await self.ipc_client.pause_torrent(info_hash)

    async def resume_torrent(self, info_hash: str) -> bool:
        """Resume torrent."""
        return await self.ipc_client.resume_torrent(info_hash)

    async def cancel_torrent(self, info_hash: str) -> bool:
        """Cancel torrent (pause but keep in session)."""
        return await self.ipc_client.cancel_torrent(info_hash)

    async def force_start_torrent(self, info_hash: str) -> bool:
        """Force start torrent (bypass queue limits)."""
        return await self.ipc_client.force_start_torrent(info_hash)

    async def get_torrent_files(self, info_hash: str) -> FileListResponse:
        """Get file list for a torrent."""
        return await self.ipc_client.get_torrent_files(info_hash)

    async def select_files(
        self, info_hash: str, file_indices: list[int]
    ) -> dict[str, Any]:
        """Select files for download."""
        return await self.ipc_client.select_files(info_hash, file_indices)

    async def deselect_files(
        self, info_hash: str, file_indices: list[int]
    ) -> dict[str, Any]:
        """Deselect files."""
        return await self.ipc_client.deselect_files(info_hash, file_indices)

    async def set_file_priority(
        self,
        info_hash: str,
        file_index: int,
        priority: str,
    ) -> dict[str, Any]:
        """Set file priority."""
        return await self.ipc_client.set_file_priority(info_hash, file_index, priority)

    async def verify_files(self, info_hash: str) -> dict[str, Any]:
        """Verify torrent files."""
        return await self.ipc_client.verify_files(info_hash)

    async def get_queue(self) -> QueueListResponse:
        """Get queue status."""
        return await self.ipc_client.get_queue()

    async def add_to_queue(self, info_hash: str, priority: str) -> dict[str, Any]:
        """Add torrent to queue."""
        return await self.ipc_client.add_to_queue(info_hash, priority)

    async def remove_from_queue(self, info_hash: str) -> dict[str, Any]:
        """Remove torrent from queue."""
        return await self.ipc_client.remove_from_queue(info_hash)

    async def move_in_queue(self, info_hash: str, new_position: int) -> dict[str, Any]:
        """Move torrent in queue."""
        return await self.ipc_client.move_in_queue(info_hash, new_position)

    async def clear_queue(self) -> dict[str, Any]:
        """Clear queue."""
        return await self.ipc_client.clear_queue()

    async def pause_torrent_in_queue(self, info_hash: str) -> dict[str, Any]:
        """Pause torrent in queue."""
        return await self.ipc_client.pause_torrent_in_queue(info_hash)

    async def resume_torrent_in_queue(self, info_hash: str) -> dict[str, Any]:
        """Resume torrent in queue."""
        return await self.ipc_client.resume_torrent_in_queue(info_hash)

    async def get_nat_status(self) -> NATStatusResponse:
        """Get NAT status."""
        return await self.ipc_client.get_nat_status()

    async def discover_nat(self) -> dict[str, Any]:
        """Discover NAT devices."""
        return await self.ipc_client.discover_nat()

    async def map_nat_port(
        self,
        internal_port: int,
        external_port: Optional[int] = None,
        protocol: str = "tcp",
    ) -> dict[str, Any]:
        """Map a port via NAT."""
        return await self.ipc_client.map_nat_port(
            internal_port, external_port, protocol
        )

    async def unmap_nat_port(self, port: int, protocol: str = "tcp") -> dict[str, Any]:
        """Unmap a port via NAT."""
        return await self.ipc_client.unmap_nat_port(port, protocol)

    async def refresh_nat_mappings(self) -> dict[str, Any]:
        """Refresh NAT mappings."""
        return await self.ipc_client.refresh_nat_mappings()

    async def scrape_torrent(self, info_hash: str, force: bool = False) -> ScrapeResult:
        """Scrape a torrent."""
        return await self.ipc_client.scrape_torrent(info_hash, force=force)

    async def list_scrape_results(self) -> ScrapeListResponse:
        """List all cached scrape results."""
        return await self.ipc_client.list_scrape_results()

    async def get_scrape_result(self, info_hash: str) -> Optional[Any]:
        """Get cached scrape result for a torrent."""
        try:
            return await self.ipc_client.get_scrape_result(info_hash)
        except aiohttp.ClientConnectorError as e:
            # Connection refused - daemon not running or IPC server not accessible
            self.logger.exception(
                "Cannot connect to daemon IPC server to get scrape result. "
                "Is the daemon running? Try 'btbt daemon start'"
            )
            error_msg = f"Cannot connect to daemon IPC server: {_safe_error_str(e)}. Is the daemon running? Try 'btbt daemon start'"
            raise RuntimeError(error_msg) from e
        except aiohttp.ClientResponseError as e:
            # HTTP error response from daemon
            if e.status == 404:
                # Torrent not found - return None instead of raising
                return None
            self.logger.exception(
                "Daemon returned error %d when getting scrape result: %s",
                e.status,
                e.message,
            )
            msg = (
                f"Daemon error when getting scrape result: HTTP {e.status}: {e.message}"
            )
            raise RuntimeError(msg) from e
        except Exception as e:
            # Other errors
            self.logger.exception("Error getting scrape result")
            msg = f"Error communicating with daemon: {e}"
            raise RuntimeError(msg) from e

    async def get_config(self) -> dict[str, Any]:
        """Get current config."""
        return await self.ipc_client.get_config()

    async def update_config(self, config_dict: dict[str, Any]) -> dict[str, Any]:
        """Update config."""
        return await self.ipc_client.update_config(config_dict)

    async def get_xet_protocol(self) -> ProtocolInfo:
        """Get Xet protocol information."""
        return await self.ipc_client.get_xet_protocol()

    async def get_ipfs_protocol(self) -> ProtocolInfo:
        """Get IPFS protocol information."""
        return await self.ipc_client.get_ipfs_protocol()

    async def get_peers_for_torrent(self, info_hash: str) -> list[dict[str, Any]]:
        """Get list of peers for a torrent."""
        try:
            peer_list_response = await self.ipc_client.get_peers_for_torrent(info_hash)
            return self._convert_peer_list_response(peer_list_response)
        except aiohttp.ClientConnectorError as e:
            # Connection refused - daemon not running or IPC server not accessible
            self.logger.exception(
                "Cannot connect to daemon IPC server to get peers. "
                "Is the daemon running? Try 'btbt daemon start'"
            )
            error_msg = f"Cannot connect to daemon IPC server: {_safe_error_str(e)}. Is the daemon running? Try 'btbt daemon start'"
            raise RuntimeError(error_msg) from e
        except aiohttp.ClientResponseError as e:
            # HTTP error response from daemon
            if e.status == 404:
                # Torrent not found - return empty list instead of raising
                return []
            self.logger.exception(
                "Daemon returned error %d when getting peers: %s",
                e.status,
                e.message,
            )
            msg = f"Daemon error when getting peers: HTTP {e.status}: {e.message}"
            raise RuntimeError(msg) from e
        except Exception as e:
            # Other errors
            self.logger.exception("Error getting peers for torrent")
            msg = f"Error communicating with daemon: {e}"
            raise RuntimeError(msg) from e

    async def add_xet_folder(
        self,
        folder_path: str,
        tonic_file: Optional[str] = None,
        tonic_link: Optional[str] = None,
        sync_mode: Optional[str] = None,
        source_peers: Optional[list[str]] = None,
        check_interval: Optional[float] = None,
    ) -> AddXetFolderResult:
        """Add XET folder for synchronization."""
        result = await self.ipc_client.add_xet_folder(
            folder_path=folder_path,
            tonic_file=tonic_file,
            tonic_link=tonic_link,
            sync_mode=sync_mode,
            source_peers=source_peers,
            check_interval=check_interval,
        )
        folder_key = result.get("folder_key", result.get("info_hash", folder_path))
        return AddXetFolderResult(
            folder_key=str(folder_key),
            workspace_id=result.get("workspace_id", ""),
            sync_mode=result.get("sync_mode", "best_effort"),
            folder_name=result.get("folder_name", Path(folder_path).name),
            allowlist_hash=result.get("allowlist_hash"),
        )

    async def get_xet_folder_metadata_bytes(self, folder_key: str) -> Optional[bytes]:
        """Get raw metadata bytes; returns None if IPC endpoint not implemented."""
        getter = getattr(self.ipc_client, "get_xet_folder_metadata_bytes", None)
        if getter is not None:
            return await getter(folder_key)
        return None

    async def remove_xet_folder(self, folder_key: str) -> bool:
        """Remove XET folder from synchronization."""
        result = await self.ipc_client.remove_xet_folder(folder_key)
        # IPC client returns dict with success status
        return result.get("success", False) if isinstance(result, dict) else result

    async def list_xet_folders(self) -> list[dict[str, Any]]:
        """List all registered XET folders."""
        result = await self.ipc_client.list_xet_folders()
        # IPC client returns dict with folders list
        if isinstance(result, dict) and "folders" in result:
            return result["folders"]
        return result if isinstance(result, list) else []

    async def get_xet_folder_status(self, folder_key: str) -> Optional[dict[str, Any]]:
        """Get XET folder status."""
        result = await self.ipc_client.get_xet_folder_status(folder_key)
        if not result:
            return None
        if hasattr(result, "model_dump"):
            payload = result.model_dump(mode="json")
            status = payload.get("status")
            return status if isinstance(status, dict) else payload
        return result if isinstance(result, dict) else None

    async def set_xet_folder_sync_mode(
        self,
        folder_key: str,
        sync_mode: str,
        source_peers: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Update the live sync mode for an XET folder via daemon IPC."""
        return await self.ipc_client.set_xet_folder_sync_mode(
            folder_key,
            sync_mode,
            source_peers=source_peers,
        )

    async def get_xet_discovery_status(self) -> dict[str, Any]:
        """Get shared XET discovery backend status via daemon IPC."""
        return await self.ipc_client.get_xet_discovery_status()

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
    ) -> dict[str, Any]:
        """Update live workspace policy via daemon IPC."""
        return await self.ipc_client.set_xet_workspace_policy(
            workspace_id_hex=workspace_id_hex,
            sync_mode=sync_mode,
            source_peers=source_peers,
            auth_scope=auth_scope,
            allowlist_path=allowlist_path,
            require_signed_metadata=require_signed_metadata,
            hash_algorithm=hash_algorithm,
        )

    async def get_ipfs_status(self) -> dict[str, Any]:
        """Get comprehensive IPFS runtime status via daemon IPC."""
        return await self.ipc_client.get_ipfs_status()

    async def enable_ipfs(self, probe_daemon: bool = True) -> dict[str, Any]:
        """Enable IPFS protocol via daemon IPC."""
        return await self.ipc_client.enable_ipfs(probe_daemon=probe_daemon)

    async def disable_ipfs(self) -> dict[str, Any]:
        """Disable IPFS protocol via daemon IPC."""
        return await self.ipc_client.disable_ipfs()

    async def ipfs_add(
        self,
        *,
        path: Optional[str] = None,
        text: Optional[str] = None,
        data_hex: Optional[str] = None,
        pin: bool = False,
    ) -> dict[str, Any]:
        """Add content to IPFS via daemon IPC."""
        return await self.ipc_client.ipfs_add(
            path=path,
            text=text,
            data_hex=data_hex,
            pin=pin,
        )

    async def ipfs_get(
        self,
        cid: str,
        *,
        output_path: Optional[str] = None,
    ) -> dict[str, Any]:
        """Retrieve IPFS content via daemon IPC."""
        return await self.ipc_client.ipfs_get(cid, output_path=output_path)

    async def ipfs_pin(self, cid: str) -> dict[str, Any]:
        """Pin IPFS content via daemon IPC."""
        return await self.ipc_client.ipfs_pin(cid)

    async def ipfs_unpin(self, cid: str) -> dict[str, Any]:
        """Unpin IPFS content via daemon IPC."""
        return await self.ipc_client.ipfs_unpin(cid)

    async def ipfs_list_content(self) -> list[dict[str, Any]]:
        """List IPFS content via daemon IPC."""
        res = await self.ipc_client.ipfs_list_content()
        items = res.get("content", []) if isinstance(res, dict) else res
        return list(items) if isinstance(items, list) else []

    async def ipfs_get_stats(
        self,
        *,
        cid: Optional[str] = None,
        all_stats: bool = False,
    ) -> dict[str, Any]:
        """Get IPFS stats via daemon IPC."""
        return await self.ipc_client.ipfs_get_stats(cid=cid, all_stats=all_stats)

    async def ipfs_list_peers(self) -> list[dict[str, Any]]:
        """List IPFS peers via daemon IPC."""
        res = await self.ipc_client.ipfs_list_peers()
        peers = res.get("peers", []) if isinstance(res, dict) else res
        return list(peers) if isinstance(peers, list) else []

    async def ipfs_connect_peer(self, multiaddr: str) -> dict[str, Any]:
        """Connect to IPFS peer via daemon IPC."""
        return await self.ipc_client.ipfs_connect_peer(multiaddr)

    async def ipfs_disconnect_peer(self, peer_id: str) -> dict[str, Any]:
        """Disconnect from IPFS peer via daemon IPC."""
        return await self.ipc_client.ipfs_disconnect_peer(peer_id)

    async def ipfs_find_providers(self, cid: str) -> dict[str, Any]:
        """Find IPFS providers via daemon IPC."""
        return await self.ipc_client.ipfs_find_providers(cid)

    async def ipfs_manage_gateway(
        self, action: str, gateway_url: str
    ) -> dict[str, Any]:
        """Add or remove IPFS gateway via daemon IPC."""
        return await self.ipc_client.ipfs_manage_gateway(action, gateway_url)

    async def xet_get_magic(self, workspace_id: Optional[str] = None) -> dict[str, Any]:
        """Get XET magic profile via daemon IPC."""
        return await self.ipc_client.xet_get_magic(workspace_id=workspace_id)

    async def xet_set_magic(
        self,
        *,
        mode: str = "hf_default",
        custom_magic: Optional[str] = None,
        workspace_id: Optional[str] = None,
        reject_magic_mismatch: Optional[bool] = None,
    ) -> dict[str, Any]:
        """Configure XET magic profile via daemon IPC."""
        return await self.ipc_client.xet_set_magic(
            mode=mode,
            custom_magic=custom_magic,
            workspace_id=workspace_id,
            reject_magic_mismatch=reject_magic_mismatch,
        )

    async def msg_get_status(self) -> dict[str, Any]:
        """Get messenger status via daemon IPC."""
        return await self.ipc_client.msg_get_status()

    async def msg_get_identity(self) -> dict[str, Any]:
        """Get messenger identity via daemon IPC."""
        return await self.ipc_client.msg_get_identity()

    async def msg_add_contact(
        self,
        *,
        public_key: str,
        alias: str,
        trusted: bool = True,
        notes: str = "",
        relay_hints: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Add contact via daemon IPC."""
        return await self.ipc_client.msg_add_contact(
            public_key=public_key,
            alias=alias,
            trusted=trusted,
            notes=notes,
            relay_hints=relay_hints,
        )

    async def msg_remove_contact(self, public_key: str) -> dict[str, Any]:
        """Remove contact via daemon IPC."""
        return await self.ipc_client.msg_remove_contact(public_key)

    async def msg_list_contacts(self) -> list[dict[str, Any]]:
        """List contacts via daemon IPC."""
        res = await self.ipc_client.msg_list_contacts()
        items = res.get("contacts", []) if isinstance(res, dict) else res
        return list(items) if isinstance(items, list) else []

    async def msg_create_room(
        self,
        *,
        name: str,
        members: Optional[list[str]] = None,
        workspace_id: Optional[str] = None,
        room_type: str = "group",
        topic: str = "",
        relay_urls: Optional[list[str]] = None,
        onion_hub_url: Optional[str] = None,
        host_onion_hub: bool = False,
        info_hash_hex: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create room via daemon IPC."""
        return await self.ipc_client.msg_create_room(
            name=name,
            members=members,
            workspace_id=workspace_id,
            room_type=room_type,
            topic=topic,
            relay_urls=relay_urls,
            onion_hub_url=onion_hub_url,
            host_onion_hub=host_onion_hub,
            info_hash_hex=info_hash_hex,
        )

    async def msg_room_action(self, action: str, **params: Any) -> dict[str, Any]:
        """Dispatch multiuser room lifecycle action via daemon IPC."""
        return await self.ipc_client.msg_room_action(action=action, **params)

    async def msg_message_action(self, action: str, **params: Any) -> dict[str, Any]:
        """Dispatch rich message / presence action via daemon IPC."""
        return await self.ipc_client.msg_message_action(action=action, **params)

    async def msg_list_rooms(self) -> list[dict[str, Any]]:
        """List rooms via daemon IPC."""
        res = await self.ipc_client.msg_list_rooms()
        items = res.get("rooms", []) if isinstance(res, dict) else res
        return list(items) if isinstance(items, list) else []

    async def msg_send(
        self,
        *,
        text: str,
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send message via daemon IPC."""
        return await self.ipc_client.msg_send(
            text=text, recipient=recipient, room_id=room_id, reply_to=reply_to
        )

    async def msg_send_attachment(
        self,
        *,
        file_path: str,
        caption: str = "",
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        transport: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send attachment via daemon IPC."""
        return await self.ipc_client.msg_send_attachment(
            file_path=file_path,
            caption=caption,
            recipient=recipient,
            room_id=room_id,
            transport=transport,
        )

    async def msg_fetch_attachment(
        self, *, msg_id: str, output_path: str
    ) -> dict[str, Any]:
        """Fetch attachment via daemon IPC."""
        return await self.ipc_client.msg_fetch_attachment(
            msg_id=msg_id, output_path=output_path
        )

    async def msg_share_workspace(
        self,
        *,
        folder_path: str,
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
        sync_mode: str = "best_effort",
        include_magic_seed: bool = True,
    ) -> dict[str, Any]:
        """Share workspace via daemon IPC."""
        return await self.ipc_client.msg_share_workspace(
            folder_path=folder_path,
            recipient=recipient,
            room_id=room_id,
            sync_mode=sync_mode,
            include_magic_seed=include_magic_seed,
        )

    async def msg_accept_invite(self, *, msg_id: str) -> dict[str, Any]:
        """Accept workspace invite via daemon IPC."""
        return await self.ipc_client.msg_accept_invite(msg_id=msg_id)

    async def msg_publish_file_update(
        self,
        *,
        workspace_id: str,
        folder_root: str,
        relative_path: str,
        change_type: str = "modified",
        recipient: Optional[str] = None,
        room_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Publish live file update via daemon IPC."""
        return await self.ipc_client.msg_publish_file_update(
            workspace_id=workspace_id,
            folder_root=folder_root,
            relative_path=relative_path,
            change_type=change_type,
            recipient=recipient,
            room_id=room_id,
        )

    async def msg_list_messages(
        self, *, room_id: Optional[str] = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """List messages via daemon IPC."""
        res = await self.ipc_client.msg_list_messages(room_id=room_id, limit=limit)
        items = res.get("messages", []) if isinstance(res, dict) else res
        return list(items) if isinstance(items, list) else []

    async def msg_mark_read(self, *, room_id: str) -> dict[str, Any]:
        """Mark room read via daemon IPC."""
        return await self.ipc_client.msg_mark_read(room_id=room_id)

    async def msg_sync_offline(self) -> dict[str, Any]:
        """Sync offline/relays via daemon IPC."""
        return await self.ipc_client.msg_sync_offline()

    async def msg_get_relay_status(self) -> dict[str, Any]:
        """Get relay status via daemon IPC."""
        return await self.ipc_client.msg_get_relay_status()

    async def msg_configure_relay(
        self,
        *,
        enable_secure_relay: Optional[bool] = None,
        relay_urls: Optional[list[str]] = None,
        auth_token: Optional[str] = None,
        secure_relay_only: Optional[bool] = None,
        trusted_relay_peers: Optional[list[str]] = None,
        enable_dht_offline_inbox: Optional[bool] = None,
        offline_store_backend: Optional[str] = None,
        offline_ttl_seconds: Optional[int] = None,
    ) -> dict[str, Any]:
        """Configure relay via daemon IPC."""
        return await self.ipc_client.msg_configure_relay(
            enable_secure_relay=enable_secure_relay,
            relay_urls=relay_urls,
            auth_token=auth_token,
            secure_relay_only=secure_relay_only,
            trusted_relay_peers=trusted_relay_peers,
            enable_dht_offline_inbox=enable_dht_offline_inbox,
            offline_store_backend=offline_store_backend,
            offline_ttl_seconds=offline_ttl_seconds,
        )

    async def tor_get_status(self) -> dict[str, Any]:
        """Get Tor status via daemon IPC."""
        return await self.ipc_client.tor_get_status()

    async def tor_configure(self, **kwargs: Any) -> dict[str, Any]:
        """Configure Tor via daemon IPC."""
        return await self.ipc_client.tor_configure(**kwargs)

    async def tor_rotate_circuits(self, *, force: bool = False) -> dict[str, Any]:
        """Rotate Tor circuits via daemon IPC."""
        return await self.ipc_client.tor_rotate_circuits(force=force)

    async def tor_add_onion_service(
        self,
        *,
        local_port: int,
        virtual_port: int = 6881,
        purpose: str = "bittorrent",
        private_key_blob: Optional[str] = None,
    ) -> dict[str, Any]:
        """Add onion service via daemon IPC."""
        return await self.ipc_client.tor_add_onion_service(
            local_port=local_port,
            virtual_port=virtual_port,
            purpose=purpose,
            private_key_blob=private_key_blob,
        )

    async def tor_remove_onion_service(self, *, service_id: str) -> dict[str, Any]:
        """Remove onion service via daemon IPC."""
        return await self.ipc_client.tor_remove_onion_service(service_id=service_id)

    async def start_media_stream(
        self,
        info_hash: str,
        file_index: int,
        port: Optional[int] = None,
    ) -> MediaStreamStartResponse:
        """Start a media stream via daemon IPC."""
        return await self.ipc_client.start_media_stream(
            info_hash,
            file_index=file_index,
            port=port,
        )

    async def stop_media_stream(self, stream_id: str) -> bool:
        """Stop a media stream via daemon IPC."""
        result = await self.ipc_client.stop_media_stream(stream_id)
        return bool(result.get("stopped", result.get("success", False)))

    async def get_media_stream_status(
        self,
        stream_id: Optional[str] = None,
        info_hash: Optional[str] = None,
    ) -> Optional[MediaStreamStatusResponse]:
        """Get media stream status via daemon IPC."""
        if stream_id is None and info_hash is None:
            msg = "Either stream_id or info_hash is required"
            raise ValueError(msg)
        return await self.ipc_client.get_media_stream_status(
            stream_id=stream_id,
            info_hash=info_hash,
        )

    async def launch_media_player(self, stream_url: str) -> dict[str, Any]:
        """Launch the local media player against a stream URL."""
        config = get_config()
        media_config = getattr(config, "media", None)
        return launch_media_player(
            stream_url,
            vlc_executable_path=(
                getattr(media_config, "vlc_executable_path", None)
                if media_config is not None
                else None
            ),
        )

    async def set_rate_limits(
        self,
        info_hash: str,
        download_kib: int,
        upload_kib: int,
    ) -> bool:
        """Set per-torrent rate limits."""
        try:
            return await self.ipc_client.set_rate_limits(
                info_hash, download_kib, upload_kib
            )
        except aiohttp.ClientConnectorError as e:
            # Connection refused - daemon not running or IPC server not accessible
            self.logger.exception(
                "Cannot connect to daemon IPC server to set rate limits. "
                "Is the daemon running? Try 'btbt daemon start'"
            )
            error_msg = f"Cannot connect to daemon IPC server: {_safe_error_str(e)}. Is the daemon running? Try 'btbt daemon start'"
            raise RuntimeError(error_msg) from e
        except aiohttp.ClientResponseError as e:
            # HTTP error response from daemon
            if e.status == 404:
                # Torrent not found - return False instead of raising
                return False
            self.logger.exception(
                "Daemon returned error %d when setting rate limits: %s",
                e.status,
                e.message,
            )
            msg = f"Daemon error when setting rate limits: HTTP {e.status}: {e.message}"
            raise RuntimeError(msg) from e
        except Exception as e:
            # Other errors - raise exception
            self.logger.exception("Error setting rate limits")
            msg = f"Error communicating with daemon: {e}"
            raise RuntimeError(msg) from e

    async def force_announce(self, info_hash: str) -> bool:
        """Force a tracker announce for a torrent."""
        try:
            result = await self.ipc_client.force_announce(info_hash)
            # IPC client returns dict with success status
            return result.get("success", False) if isinstance(result, dict) else result
        except aiohttp.ClientConnectorError as e:
            # Connection refused - daemon not running or IPC server not accessible
            self.logger.exception(
                "Cannot connect to daemon IPC server to force announce. "
                "Is the daemon running? Try 'btbt daemon start'"
            )
            error_msg = f"Cannot connect to daemon IPC server: {_safe_error_str(e)}. Is the daemon running? Try 'btbt daemon start'"
            raise RuntimeError(error_msg) from e
        except aiohttp.ClientResponseError as e:
            # HTTP error response from daemon
            self.logger.exception(
                "Daemon returned error %d when forcing announce: %s",
                e.status,
                e.message,
            )
            msg = f"Daemon error when forcing announce: HTTP {e.status}: {e.message}"
            raise RuntimeError(msg) from e
        except Exception as e:
            # Other errors
            self.logger.exception("Error forcing announce")
            msg = f"Error communicating with daemon: {e}"
            raise RuntimeError(msg) from e

    async def export_session_state(self, path: str) -> None:
        """Export session state to a file."""
        await self.ipc_client.export_session_state(path)

    async def refresh_pex(self, info_hash: str) -> dict[str, Any]:
        """Refresh PEX (Peer Exchange) for a torrent."""
        return await self.ipc_client.refresh_pex(info_hash)

    async def rehash_torrent(self, info_hash: str) -> dict[str, Any]:
        """Rehash all pieces for a torrent."""
        try:
            return await self.ipc_client.rehash_torrent(info_hash)
        except Exception as e:
            self.logger.exception("Error rehashing torrent %s", info_hash)
            return {
                "success": False,
                "info_hash": info_hash,
                "error": str(e),
            }
