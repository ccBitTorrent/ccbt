"""Comprehensive unit tests for Tracker deduplication, UDP session health, Swarm Acceleration, Choke Gate & IPC stats."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from ccbt.daemon.ipc_server import IPCServer
from ccbt.discovery.tracker import AsyncTrackerClient, TrackerResponse
from ccbt.performance.acceleration import DuplicateBudget, race_first_success
from ccbt.piece.async_piece_manager import AsyncPieceManager, PieceState
from ccbt.session.announce import AnnounceController
from ccbt.session.session import AsyncSessionManager
from ccbt.utils.tracker_utils import (
    canonical_tracker_endpoint_key,
    deduplicate_tracker_urls,
)

pytestmark = [pytest.mark.unit]


# ---------------------------------------------------------------------------
# 1. Canonical UDP Tracker Deduplication
# ---------------------------------------------------------------------------


def test_canonical_tracker_deduplication_collapses_bep15_aliases() -> None:
    """udp://host:port, udp://host:port/, and udp://host:port/announce collapse to 1 endpoint."""
    raw_urls = [
        "udp://tracker.opentrackr.org:1337/announce",
        "udp://tracker.opentrackr.org:1337",
        "udp://tracker.opentrackr.org:1337/",
        "udp://TRACKER.OPENTRACKR.ORG:1337/announce",
        "udp://tracker.opentrackr.org:1337/announce?auth=token1",
        "udp://tracker.opentrackr.org:1337/announce?auth=token2",
        "https://tracker.example.org:443/announce",
        "https://tracker.example.org:443/custom/announce",
    ]
    deduped = deduplicate_tracker_urls(raw_urls)
    assert deduped == [
        "udp://tracker.opentrackr.org:1337/announce",
        "udp://tracker.opentrackr.org:1337/announce?auth=token1",
        "udp://tracker.opentrackr.org:1337/announce?auth=token2",
        "https://tracker.example.org:443/announce",
        "https://tracker.example.org:443/custom/announce",
    ]
    assert (
        canonical_tracker_endpoint_key("udp://open.stealth.si:80/announce")
        == "udp://open.stealth.si:80"
    )

    td = {
        "announce": "udp://tracker.opentrackr.org:1337/announce",
        "announce_list": [
            ["udp://tracker.opentrackr.org:1337"],
            ["udp://open.stealth.si:80/announce", "udp://open.stealth.si:80"],
            ["https://tracker.example.org:443/announce"],
        ],
    }
    collected = AnnounceController(
        SimpleNamespace(), SimpleNamespace()
    ).collect_trackers(td)
    assert collected == [
        "udp://tracker.opentrackr.org:1337",
        "udp://open.stealth.si:80/announce",
        "https://tracker.example.org:443/announce",
    ]


# ---------------------------------------------------------------------------
# 2. UDP Tracker Announce Session & Health Bookkeeping
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_udp_tracker_announce_updates_session_and_failure_backoff() -> None:
    """UDP announce updates TrackerSession stats on success and failure_count/backoff on error."""
    client = AsyncTrackerClient()
    client.session = MagicMock()
    url = "udp://tracker.opentrackr.org:1337/announce"
    normalized_url = client._normalize_tracker_url(url)
    torrent_data = {
        "info_hash": b"\x11" * 20,
        "announce": url,
        "file_info": {"total_length": 1024},
    }

    fake_udp = MagicMock()
    fake_udp.transport = SimpleNamespace(is_closing=lambda: False)
    fake_udp.socket_ready = True
    fake_udp.announce_to_tracker_full = AsyncMock(
        return_value=([{"ip": "1.2.3.4", "port": 6881}], 900, 14, 7)
    )
    client._session_manager = SimpleNamespace(udp_tracker_client=fake_udp)

    resp = await client._announce_to_tracker(
        torrent_data,
        port=6881,
        uploaded=0,
        downloaded=0,
        left=1024,
        event="started",
    )
    assert isinstance(resp, TrackerResponse)
    assert resp.complete == 14
    assert resp.incomplete == 7

    sess = client.sessions[normalized_url]
    assert sess.last_announce > 0
    assert sess.last_complete == 14
    assert sess.last_incomplete == 7
    assert sess.interval == 900
    assert sess.failure_count == 0

    # Now simulate UDP timeout/failure: session records failure & backoff, returns None cleanly
    fake_udp.announce_to_tracker_full = AsyncMock(return_value=None)
    failed_resp = await client._announce_to_tracker(
        torrent_data,
        port=6881,
        uploaded=0,
        downloaded=0,
        left=1024,
        event="",
    )
    assert failed_resp is None
    assert sess.failure_count == 1
    assert "UDP announce timed out" in (sess.last_failure_reason or "")
    assert sess.backoff_delay > 1.0


# ---------------------------------------------------------------------------
# 3. DuplicateBudget Sliding Window & race_first_success cleanup_loser
# ---------------------------------------------------------------------------


def test_duplicate_budget_cold_start_in_flight_and_sliding_window() -> None:
    """DuplicateBudget allows bounded cold-start probes, accounts in-flight bytes, and expires old records."""
    budget = DuplicateBudget(
        max_fraction=0.10,
        window_s=30.0,
        min_denominator_bytes=160_000,  # 10% of 160 KB = 16 KB allowed at cold start
    )

    # Cold start (useful_bytes == 0): 16,000 bytes fits within 10% of min_denominator_bytes
    assert budget.allows(16_000, now=100.0) is True
    # Accounting for 16,000 bytes already in flight blocks a second concurrent 16,000-byte duplicate!
    assert budget.allows(16_000, in_flight_duplicate_bytes=16_000, now=100.0) is False

    # Record actual duplicate arrival: budget is now saturated at t=100s
    budget.record_duplicate(16_000, now=100.0)
    assert budget.allows(1_000, now=105.0) is False

    # Advance clock past 30s window -> stale duplicate ages out, budget recovers!
    assert budget.allows(16_000, now=135.0) is True


@pytest.mark.asyncio
async def test_race_first_success_invokes_cleanup_loser_on_same_tick() -> None:
    """When two racers complete on the exact same loop tick, cleanup_loser closes the non-picked payload."""
    cleaned_losers: list[tuple[str, str]] = []
    gate = asyncio.Event()

    async def branch_a() -> str:
        await gate.wait()
        return "writer-a"

    async def branch_b() -> str:
        await gate.wait()
        return "writer-b"

    async def trigger() -> None:
        await asyncio.sleep(0.01)
        gate.set()

    trig_task = asyncio.create_task(trigger())
    winner_name, winner_val = await race_first_success(
        {"utp": branch_a(), "tcp": branch_b()},
        cleanup_loser=lambda name, val: cleaned_losers.append((name, val)),
    )
    await trig_task

    assert (winner_name, winner_val) in {("utp", "writer-a"), ("tcp", "writer-b")}
    assert len(cleaned_losers) == 1
    loser_name, loser_val = cleaned_losers[0]
    assert loser_name != winner_name
    assert loser_val != winner_val


# ---------------------------------------------------------------------------
# 4. AsyncPieceManager Choked-Swarm Gate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_piece_manager_skips_selection_when_all_peers_choking_without_fast_set() -> (
    None
):
    """Choked swarm with zero BEP 6 fast pieces must not churn MISSING -> REQUESTED."""
    torrent_data = {
        "info_hash": b"\x22" * 20,
        "file_info": {"total_length": 32768},
        "pieces_info": {
            "num_pieces": 2,
            "piece_length": 16384,
            "piece_hashes": [b"\x00" * 20, b"\x01" * 20],
        },
    }
    pm = AsyncPieceManager(torrent_data)

    choked_peer = SimpleNamespace(
        peer_info=SimpleNamespace(ip="1.2.3.4", port=6881),
        peer_choking=True,
        peer_state=SimpleNamespace(
            is_choked=True,
            peer_choking=True,
            bep6_allowed_fast_pieces=set(),
        ),
        bitfield=bytes([0b11000000]),
        is_active=lambda: True,
        can_request=lambda: False,
    )
    deficit_calls: list[int] = []
    peer_manager = SimpleNamespace(
        connections={"1.2.3.4:6881": choked_peer},
        get_active_peers=lambda: [choked_peer],
        notify_requestable_peer_deficit=lambda: deficit_calls.append(1),
    )
    pm._peer_manager = peer_manager
    await pm.update_peer_availability("1.2.3.4:6881", bytes([0b11000000]))

    await pm._select_pieces()
    assert all(p.state == PieceState.MISSING for p in pm.pieces)
    assert len(deficit_calls) == 1


# ---------------------------------------------------------------------------
# 5. AsyncSessionManager Lock Cancellation Safety & Accurate Seed/Size IPC Fields
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_manager_acquire_lock_timeout_never_leaks_lock() -> None:
    """Timed-out _acquire_lock waiter must never leave AsyncSessionManager.lock stranded."""
    mgr = AsyncSessionManager.__new__(AsyncSessionManager)
    mgr.lock = asyncio.Lock()
    mgr._lock_owner = None
    mgr.logger = MagicMock()

    # Hold lock from outer task
    assert await mgr._acquire_lock(timeout=1.0) is True
    assert mgr.lock.locked()

    async def timed_waiter() -> bool:
        return await mgr._acquire_lock(timeout=0.03)

    contender_task = asyncio.create_task(timed_waiter())
    assert await contender_task is False

    # Release outer holder -> lock must be clean and immediately acquirable by next caller!
    mgr._release_lock()
    assert not mgr.lock.locked()

    assert await mgr._acquire_lock(timeout=0.5) is True
    assert mgr.lock.locked()
    mgr._release_lock()
    assert not mgr.lock.locked()


@pytest.mark.asyncio
async def test_ipc_list_torrents_reports_real_seeds_connected_and_piece_counts() -> (
    None
):
    """_resolve_torrent_stat_fields_fast & _handle_list_torrents must separate seeds_connected from active_peers."""
    mgr = AsyncSessionManager.__new__(AsyncSessionManager)
    mgr.logger = MagicMock()

    peer_seed = SimpleNamespace(
        peer_state=SimpleNamespace(is_seed=True, peer_choking=False),
        bitfield=None,
        stats=SimpleNamespace(bytes_downloaded=65536),
        download_rate=32768.0,
        is_active=lambda: True,
    )
    peer_leecher_a = SimpleNamespace(
        peer_state=SimpleNamespace(is_seed=False, peer_choking=True),
        bitfield=bytearray([0b10000000]),
        stats=SimpleNamespace(bytes_downloaded=0),
        download_rate=0.0,
        is_active=lambda: True,
    )
    peer_leecher_b = SimpleNamespace(
        peer_state=SimpleNamespace(is_seed=False, peer_choking=False),
        bitfield=bytearray([0b11000000]),
        stats=SimpleNamespace(bytes_downloaded=16384),
        download_rate=8192.0,
        is_active=lambda: True,
    )

    fake_session = SimpleNamespace(
        info=SimpleNamespace(
            name="archlinux.iso",
            total_size=100_000_000,
            total_length=100_000_000,
        ),
        torrent_data={
            "file_info": {"total_length": 100_000_000},
            "pieces_info": {"num_pieces": 100},
            "is_private": True,
        },
        config=SimpleNamespace(disk=SimpleNamespace(download_dir="/downloads")),
        output_dir="/downloads",
        is_private=True,
        _cached_status={
            "status": "downloading",
            "progress": 0.25,
            "download_rate": 40960.0,
            "upload_rate": 4096.0,
            "downloaded": 25_000_000,
            "left": 75_000_000,
            "total_size": 100_000_000,
            "pieces_completed": 25,
            "pieces_total": 100,
        },
        piece_manager=SimpleNamespace(
            verified_pieces=set(range(25)),
            num_pieces=100,
            get_piece_status=lambda: {"verified": 25, "Completed": 25},
        ),
        download_manager=SimpleNamespace(
            peer_manager=SimpleNamespace(
                connections={
                    "s1": peer_seed,
                    "l1": peer_leecher_a,
                    "l2": peer_leecher_b,
                },
                get_active_peers=lambda: [peer_seed, peer_leecher_a, peer_leecher_b],
            )
        ),
    )

    ih_bytes = bytes.fromhex("ab" * 20)
    fast_stats = AsyncSessionManager._resolve_torrent_stat_fields_fast(fake_session)
    assert fast_stats is not None
    assert fast_stats["connected_peers"] == 3
    assert fast_stats["active_peers"] == 3
    assert fast_stats["seeds_connected"] == 1  # Only peer_seed, NOT all 3 active_peers!
    assert fast_stats["requestable_peers"] == 2  # peer_seed + peer_leecher_b (unchoked)
    assert fast_stats["productive_peers"] == 2
    assert fast_stats["total_size"] == 100_000_000
    assert fast_stats["pieces_completed"] == 25
    assert fast_stats["pieces_total"] == 100
    assert fast_stats["is_private"] is True

    # Verify IPCServer._handle_list_torrents maps num_seeds == 1 and num_peers == 3
    async def _fake_get_status() -> dict:
        return {
            "ab" * 20: {
                **fast_stats,
                "name": "archlinux.iso",
                "output_dir": "/downloads",
            }
        }

    ipc = IPCServer.__new__(IPCServer)
    ipc.session_manager = SimpleNamespace(
        get_status=_fake_get_status,
        get_status_summaries_light=_fake_get_status,
        torrents={ih_bytes: fake_session},
    )
    ipc.daemon_manager = SimpleNamespace(session_manager=ipc.session_manager)
    ipc.logger = MagicMock()

    resp = await ipc._handle_list_torrents(SimpleNamespace())
    data = await resp.json() if hasattr(resp, "json") else None
    if data is None:
        data = json.loads(resp.text)
    (t_entry,) = data["torrents"]
    assert t_entry["num_peers"] == 3
    assert t_entry["num_seeds"] == 1
    assert t_entry["total_size"] == 100_000_000
    assert t_entry["left"] == 75_000_000
    assert t_entry["pieces_completed"] == 25
    assert t_entry["pieces_total"] == 100
    assert t_entry["is_private"] is True
