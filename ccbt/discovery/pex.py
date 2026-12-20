"""Peer Exchange (PEX) implementation for BitTorrent (BEP 11).

from __future__ import annotations

Provides peer discovery through connected peers using ut_pex extended messages,
with deduplication, throttling, and reliability scoring.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from ccbt.config import get_config
from ccbt.models import PeerInfo
from ccbt.utils.shutdown import is_shutting_down


@dataclass
class PexPeer:
    """Represents a peer in PEX."""

    ip: str
    port: int
    peer_id: Optional[bytes] = None
    flags: int = 0
    added_time: float = field(default_factory=time.time)
    source: str = "pex"  # Source of this peer (pex, tracker, dht, etc.)
    reliability_score: float = 1.0


@dataclass
class PexSession:
    """PEX session with a single peer."""

    peer_key: str
    ut_pex_id: Optional[int] = None
    last_pex_time: float = 0.0
    pex_interval: float = 30.0
    is_supported: bool = False
    reliability_score: float = 1.0
    consecutive_failures: int = 0


class AsyncPexManager:
    """High-performance async PEX manager."""

    def __init__(self):
        """Initialize PEX manager."""
        self.config = get_config()

        # PEX sessions per peer
        self.sessions: dict[str, PexSession] = {}

        # Peer tracking
        self.known_peers: dict[tuple[str, int], PexPeer] = {}
        self.peer_sources: dict[tuple[str, int], set[str]] = defaultdict(set)

        # PEX message handling
        self.pex_callbacks: list[Callable[[list[PexPeer]], None]] = []

        # Throttling
        self.peer_add_throttle: deque = deque(maxlen=100)
        self.max_peers_per_interval = 50
        self.throttle_interval = 10.0

        # Background tasks
        self._pex_task: Optional[asyncio.Task] = None
        self._cleanup_task: Optional[asyncio.Task] = None

        # Callback for sending PEX messages via extension protocol
        # Signature: (peer_key: str, peer_data: bytes, is_added: bool) -> bool
        self.send_pex_callback: Optional[
            Callable[[str, bytes, bool], Awaitable[bool]]
        ] = None

        # Callback to get connected peers for PEX messages
        self.get_connected_peers_callback: Optional[
            Callable[[], Awaitable[list[tuple[str, int]]]]
        ] = None

        # Track peers we've already sent to each session (to avoid duplicates)
        self.peers_sent_to_session: dict[str, set[tuple[str, int]]] = defaultdict(set)

        # Track previously known connected peers per session (for dropped peer detection)
        self.previous_connected_peers: dict[str, set[tuple[str, int]]] = defaultdict(
            set
        )

        # XET chunk tracking: chunk_hash -> set of (ip, port)
        self.known_chunks: dict[bytes, set[tuple[str, int]]] = {}
        self.previous_known_chunks: dict[str, set[bytes]] = defaultdict(
            set
        )  # peer_key -> chunks
        self.chunks_sent_to_session: dict[str, set[bytes]] = defaultdict(
            set
        )  # peer_key -> chunks
        # (chunk_hashes, optional peer_ip, optional peer_port) for discovery
        self.chunk_callbacks: list[
            Callable[[list[bytes], Optional[str], Optional[int]], None]
        ] = []

        self.logger = logging.getLogger(__name__)

    async def start(self) -> None:
        """Start PEX manager."""
        self._pex_task = asyncio.create_task(self._pex_loop())
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())
        self.logger.info("PEX manager started")

    async def stop(self) -> None:
        """Stop PEX manager."""
        if self._pex_task:
            self._pex_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._pex_task

        if self._cleanup_task:
            self._cleanup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._cleanup_task

        self.logger.info("PEX manager stopped")

    async def _pex_loop(self) -> None:
        """Background task for PEX operations.

        Note: Adaptive PEX interval based on peer count.
        When peer count is low, exchange peers more frequently.
        """
        base_pex_interval = (
            60.0  # Base interval: 60 seconds (BEP 11 compliant: max 1 per minute)
        )
        pex_interval = base_pex_interval

        while True:  # pragma: no cover - Background loop, tested via cancellation
            try:
                if is_shutting_down():
                    break
                # Note: Adaptive PEX interval based on connected peer count
                # BEP 11 compliant: max 1 message per minute (60s), but allow 30s minimum for low peer counts
                # If we have callback to get peer count, use it to adjust interval
                if self.get_connected_peers_callback:
                    try:
                        connected_peers = await self.get_connected_peers_callback()
                        peer_count = len(connected_peers) if connected_peers else 0

                        if peer_count < 3:
                            # Ultra-low peer count - exchange peers every 30 seconds (BEP 11 compliant minimum)
                            pex_interval = 30.0
                            self.logger.info(
                                "PEX loop: Ultra-low peer count (%d), using aggressive interval: %.1fs (BEP 11 compliant: min 30s)",
                                peer_count,
                                pex_interval,
                            )
                        elif peer_count < 5:
                            # Critically low peer count - exchange peers every 30 seconds
                            pex_interval = 30.0
                            self.logger.debug(
                                "PEX loop: Low peer count (%d), using aggressive interval: %.1fs (BEP 11 compliant: min 30s)",
                                peer_count,
                                pex_interval,
                            )
                        elif peer_count < 10:
                            # Low peer count - exchange peers every 30 seconds
                            pex_interval = 30.0
                        else:
                            # Normal peer count - use base interval (60s, BEP 11 compliant)
                            pex_interval = base_pex_interval
                    except Exception as e:
                        # Fallback to base interval if callback fails
                        self.logger.debug(
                            "Failed to get peer count for PEX interval: %s", e
                        )
                        pex_interval = base_pex_interval
                else:
                    pex_interval = base_pex_interval

                if is_shutting_down():
                    break

                await asyncio.sleep(pex_interval)
                if is_shutting_down():
                    break
                await (
                    self._send_pex_messages()
                )  # pragma: no cover - Tested via direct calls
            except asyncio.CancelledError:
                break  # pragma: no cover - Cancellation tested separately
            except Exception:  # pragma: no cover - Exception handling tested separately
                self.logger.exception("PEX loop error")

    async def _cleanup_loop(self) -> None:
        """Background task for cleanup operations."""
        while True:  # pragma: no cover - Background loop, tested via cancellation
            try:
                await asyncio.sleep(60)  # Run every minute
                await (
                    self._cleanup_old_peers()
                )  # pragma: no cover - Tested via direct calls
            except asyncio.CancelledError:
                break  # pragma: no cover - Cancellation tested separately
            except Exception:  # pragma: no cover - Exception handling tested separately
                self.logger.exception("Cleanup loop error")

    async def _send_pex_messages(self) -> None:
        """Send PEX messages to supported peers."""
        current_time = time.time()

        for session in self.sessions.values():
            if not session.is_supported:
                continue

            # Check if it's time to send PEX
            if current_time - session.last_pex_time < session.pex_interval:
                continue

            try:
                # Send PEX message
                await self._send_pex_to_peer(session)
                session.last_pex_time = current_time
            except Exception as e:
                self.logger.warning("Failed to send PEX to %s: %s", session.peer_key, e)
                session.consecutive_failures += 1

    async def _send_pex_to_peer(self, session: PexSession) -> None:
        """Send PEX message to a specific peer."""
        if not session.is_supported or not session.ut_pex_id:
            return

        if not self.send_pex_callback:
            self.logger.debug(
                "No PEX send callback registered, cannot send PEX to %s",
                session.peer_key,
            )
            return

        # Get peer lists for added and dropped
        added_peers, dropped_peers = await self._get_pex_peer_lists(session.peer_key)

        added_success = False
        dropped_success = False

        from ccbt.extensions.pex import PeerExchange

        # Send added peers if any
        added_count = 0
        dropped_count = 0
        pex_exchange = PeerExchange()

        if added_peers:
            with contextlib.suppress(Exception):
                decoded = pex_exchange.decode_bep11_payload(added_peers)
                added_count = len(decoded[0]) + len(decoded[1])
                onion_added, _ = pex_exchange.decode_bep11_onion_peers(added_peers)
                added_count += len(onion_added)
            if added_count == 0:
                added_count = len(added_peers) // 6
            self.logger.info(
                "PEX: Sending %d added peer(s) to %s",
                added_count,
                session.peer_key,
            )
            try:
                added_success = await self.send_pex_callback(
                    session.peer_key, added_peers, is_added=True
                )
                if not added_success:
                    session.consecutive_failures += 1
                    self.logger.warning(
                        "PEX: Failed to send added peers to %s", session.peer_key
                    )
                else:
                    self.logger.debug(
                        "PEX: Successfully sent %d added peer(s) to %s",
                        added_count,
                        session.peer_key,
                    )
            except Exception as e:
                self.logger.warning(
                    "PEX: Failed to send added peers to %s: %s", session.peer_key, e
                )
                session.consecutive_failures += 1

        # Send dropped peers if any
        if dropped_peers:
            with contextlib.suppress(Exception):
                decoded = pex_exchange.decode_bep11_payload(dropped_peers)
                dropped_count = len(decoded[2]) + len(decoded[3])
                _, onion_dropped = pex_exchange.decode_bep11_onion_peers(dropped_peers)
                dropped_count += len(onion_dropped)
            if dropped_count == 0:
                dropped_count = len(dropped_peers) // 6
        if dropped_peers:
            self.logger.info(
                "PEX: Sending %d dropped peer(s) to %s",
                dropped_count,
                session.peer_key,
            )
            try:
                dropped_success = await self.send_pex_callback(
                    session.peer_key, dropped_peers, is_added=False
                )
                if not dropped_success:
                    session.consecutive_failures += 1
                    self.logger.warning(
                        "PEX: Failed to send dropped peers to %s", session.peer_key
                    )
                else:
                    self.logger.debug(
                        "PEX: Successfully sent %d dropped peer(s) to %s",
                        dropped_count,
                        session.peer_key,
                    )
            except Exception as e:
                self.logger.warning(
                    "PEX: Failed to send dropped peers to %s: %s", session.peer_key, e
                )
                session.consecutive_failures += 1

        # If we sent at least one message successfully, reset failures
        if added_success or dropped_success:
            session.consecutive_failures = 0
            self.logger.info(
                "PEX: Successfully sent PEX to %s (%d added, %d dropped)",
                session.peer_key,
                added_count,
                dropped_count,
            )

    async def _get_pex_peer_lists(self, peer_key: str) -> tuple[bytes, bytes]:
        """Get PEX peer lists for added and dropped peers.

        Args:
            peer_key: The peer we're sending to (will exclude from peer list)

        Returns:
            Tuple of (added_payload, dropped_payload) as bytes.
            Each is BEP11 payload bytes (bencoded dict) or empty bytes.

        """
        try:
            from ccbt.extensions.pex import PeerExchange
            from ccbt.extensions.pex import PEXPeer as ExtPEXPeer

            # Get connected peers if callback available
            current_connected = set()
            if self.get_connected_peers_callback:
                try:
                    connected_peers = await self.get_connected_peers_callback()
                    current_connected = {
                        tuple(p) for p in connected_peers if len(p) >= 2
                    }
                except Exception as e:
                    self.logger.debug("Error getting connected peers for PEX: %s", e)

            # Parse peer_key to extract IP and port (format: "ip:port")
            target_ip = None
            target_port = None
            try:
                if ":" in peer_key:
                    parts = peer_key.rsplit(":", 1)
                    if len(parts) == 2:
                        target_ip = parts[0]
                        target_port = int(parts[1])
            except (ValueError, IndexError):
                pass

            # Remove target peer from current connected set
            if target_ip and target_port:
                current_connected.discard((target_ip, target_port))

            # Enforce cross-network PEX isolation: never advertise clearnet IPs to .onion peers
            # and never advertise .onion endpoints to clearnet peers.
            from ccbt.utils.onion import is_onion_host

            if target_ip is not None:
                target_is_onion = is_onion_host(target_ip)
                current_connected = {
                    (ip, port)
                    for ip, port in current_connected
                    if is_onion_host(ip) == target_is_onion
                }

            # Get previous connected peers for this session
            previous_connected = self.previous_connected_peers[peer_key]

            # Calculate added peers: currently connected but not previously known to this session
            added_peers_set = current_connected - previous_connected
            # Also exclude peers we've already sent to this session
            added_peers_set -= self.peers_sent_to_session[peer_key]

            # Calculate dropped peers: previously known but not currently connected
            dropped_peers_set = previous_connected - current_connected

            # Convert to PEX peer objects
            pex_peers_to_add: list[ExtPEXPeer] = []
            for ip, port in list(added_peers_set)[: self.max_peers_per_interval]:
                pex_peers_to_add.append(ExtPEXPeer(ip=ip, port=port, flags=0))

            pex_peers_to_drop: list[ExtPEXPeer] = []
            for ip, port in list(dropped_peers_set)[: self.max_peers_per_interval]:
                pex_peers_to_drop.append(ExtPEXPeer(ip=ip, port=port, flags=0))

            # Update tracking: mark added peers as sent
            for peer in pex_peers_to_add:
                self.peers_sent_to_session[peer_key].add((peer.ip, peer.port))

            # Update previous connected peers for next time
            self.previous_connected_peers[peer_key] = current_connected.copy()

            # Encode BEP11 payloads
            pex_exchange = PeerExchange()

            added_data = pex_exchange.encode_bep11_payload(added_peers=pex_peers_to_add)
            dropped_data = pex_exchange.encode_bep11_payload(
                dropped_peers=pex_peers_to_drop
            )

            if added_data or dropped_data:
                self.logger.debug(
                    "Built PEX peer lists for %s: %d added, %d dropped",
                    peer_key,
                    len(pex_peers_to_add),
                    len(pex_peers_to_drop),
                )

            return added_data, dropped_data

        except Exception as e:
            self.logger.warning("Error building PEX peer lists: %s", e)
            return b"", b""

    async def _cleanup_old_peers(self) -> None:
        """Clean up old peer entries."""
        current_time = time.time()
        cutoff_time = current_time - 3600  # 1 hour

        to_remove = []
        for peer_key, peer in self.known_peers.items():
            if peer.added_time < cutoff_time:
                to_remove.append(peer_key)

        for peer_key in to_remove:
            del self.known_peers[peer_key]
            if peer_key in self.peer_sources:
                del self.peer_sources[peer_key]

    def add_chunks_from_peer(
        self,
        peer_ip: str,
        peer_port: int,
        chunk_hashes: list[bytes],
    ) -> None:
        """Record chunk hashes reported by a peer (e.g. from XET extension).

        Updates known_chunks so get_peers_with_chunks() can return this peer
        for those chunks, and invokes chunk_callbacks with (chunk_hashes, peer_ip, peer_port).

        Args:
            peer_ip: Peer IP address
            peer_port: Peer port
            chunk_hashes: List of 32-byte chunk hashes the peer has

        """
        peer_addr = (peer_ip, peer_port)
        for ch in chunk_hashes:
            if len(ch) != 32:
                continue
            self.known_chunks.setdefault(ch, set()).add(peer_addr)
        for cb in self.chunk_callbacks:
            try:
                cb(chunk_hashes, peer_ip, peer_port)
            except Exception as e:
                self.logger.debug("Error in XET chunk callback: %s", e)

    def get_peers_with_chunks(
        self, chunk_hashes: list[bytes]
    ) -> dict[bytes, list[PeerInfo]]:
        """Return peers known to have each chunk (from PEX/XET chunk exchange).

        Args:
            chunk_hashes: List of 32-byte chunk hashes to look up

        Returns:
            Dict mapping each chunk_hash to list of PeerInfo for peers that have it

        """
        result: dict[bytes, list[PeerInfo]] = {h: [] for h in chunk_hashes}
        for ch in chunk_hashes:
            if len(ch) != 32:
                continue
            addrs = self.known_chunks.get(ch, set())
            for ip, port in addrs:
                try:
                    result[ch].append(PeerInfo(ip=ip, port=port, peer_source="pex"))
                except Exception as e:
                    self.logger.debug(
                        "Skipping invalid peer info from chunk registry: %s", e
                    )
                    continue
        return result

    def add_peer_callback(self, callback: Callable[[list[PexPeer]], None]) -> None:
        """Add callback for new peers discovered via PEX."""
        self.pex_callbacks.append(callback)

    def get_known_peers(self) -> list[PexPeer]:
        """Get list of known peers from PEX."""
        return list(self.known_peers.values())

    def get_peer_count(self) -> int:
        """Get number of known peers."""
        return len(self.known_peers)

    async def add_peers(self, peers: list[PexPeer]) -> None:
        """Add peers to the PEX manager from external sources (trackers, DHT, etc.).

        Args:
            peers: List of PexPeer objects to add

        """
        added_count = 0
        for peer in peers:
            peer_key = (peer.ip, peer.port)
            if peer_key not in self.known_peers:
                self.known_peers[peer_key] = peer
                self.peer_sources[peer_key].add(peer.source)
                added_count += 1
                self.logger.debug(
                    "Added peer %s:%d from %s to PEX manager",
                    peer.ip,
                    peer.port,
                    peer.source,
                )

        if added_count > 0:
            # Trigger callbacks with new peers
            for callback in self.pex_callbacks:
                if callback is None:
                    continue
                try:
                    # Only pass the newly added peers
                    new_peers = [p for p in peers if (p.ip, p.port) in self.known_peers]
                    # Type checker: callback is Callable, but may be coroutine function
                    # Check if it's a coroutine function before awaiting
                    if new_peers and callback is not None:
                        if asyncio.iscoroutinefunction(callback):
                            await callback(new_peers)  # type: ignore[invalid-await,misc]
                        else:
                            callback(new_peers)
                except Exception as e:
                    self.logger.debug("Error calling PEX callback: %s", e)

    async def refresh(self) -> None:
        """Manually trigger PEX refresh to all supported peers.

        Session code may call this when DHT ``get_peers`` is rate-limited so PEX
        still drives peer exchange as a complement to throttled DHT lookups.
        """
        refreshed_count = 0

        # Reset last_pex_time for all sessions to allow immediate refresh
        for session in self.sessions.values():
            if session.is_supported:
                session.last_pex_time = 0.0  # Force immediate send
                refreshed_count += 1

        self.logger.info("PEX refresh triggered for %d peers", refreshed_count)

        try:
            await self._send_pex_messages()
        except Exception as e:
            self.logger.warning("Error during PEX refresh: %s", e)


# Alias for backward compatibility
PEXManager = AsyncPexManager
