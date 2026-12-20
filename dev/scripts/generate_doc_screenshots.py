#!/usr/bin/env python3
"""Deterministic documentation screenshot & visual diagram generator for ccBitTorrent.

Generates:
1. Brand icons (`docs/assets/logo.png`, `docs/assets/favicon.ico`)
2. Real headless Textual Bitonic TUI screenshots (`docs/assets/screenshots/tui/*.png`)
3. Real Rich-rendered `btbt` CLI screenshots (`docs/assets/screenshots/cli/*.png`)
4. High-DPI visual architecture & protocol schematics (`docs/assets/screenshots/diagrams/*.png`)

Usage:
    uv run python dev/scripts/generate_doc_screenshots.py
"""

from __future__ import annotations

import asyncio
import math
import re
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from rich.box import ROUNDED
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.terminal_theme import MONOKAI
from rich.text import Text
from textual.app import App
from textual.containers import VerticalScroll
from textual.widgets import Input, Select, Switch, Tabs

from ccbt.interface.commands.executor import CommandExecutor
from ccbt.interface.daemon_session_adapter import DaemonInterfaceAdapter
from ccbt.interface.screens.config.global_config import GlobalConfigMainScreen
from ccbt.interface.screens.dialogs import AddTorrentScreen, QuickAddTorrentScreen
from ccbt.interface.screens.ipfs_tab import IpfsTabContent
from ccbt.interface.screens.messenger_tab import MessengerTabContent
from ccbt.interface.screens.monitoring.alerts import AlertsDashboardScreen
from ccbt.interface.screens.monitoring.network import NetworkQualityScreen
from ccbt.interface.screens.monitoring.system_resources import SystemResourcesScreen
from ccbt.interface.screens.per_torrent_tab import PerTorrentTabContent
from ccbt.interface.screens.utility.navigation import NavigationMenuScreen
from ccbt.interface.screens.xet_tab import XetTabContent
from ccbt.interface.terminal_dashboard import TerminalDashboard
from ccbt.interface.widgets.p2p_settings_panel import P2PAndProtocolSettingsWidget
from ccbt.interface.widgets.tabbed_interface import MainTabsContainer

REPO_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = REPO_ROOT / "docs" / "assets"
TUI_DIR = ASSETS_DIR / "screenshots" / "tui"
CLI_DIR = ASSETS_DIR / "screenshots" / "cli"
DIAG_DIR = ASSETS_DIR / "screenshots" / "diagrams"

HASH_UBUNTU = "8a4f92c1e5b07d34a196c8e2f04b71d93c5a68e1"
HASH_DEBIAN_ONION = "3f91b7e40c2a85d619e4b2c708f5a3d16e9c42b0"
HASH_XET_ML = "c72e41a9b805d3f612c9e4a70b83f1d529a6e8c4"
HASH_ARCH = "5d18c3f7a290b4e681d3f9a50c72e4b816f3a9d2"
HASH_OSM = "e904b2d8c173f5a620e8d4b91f37c6a582d1e4f0"

ALICE_PK = "a94f82e17c3b50d684f291c7e0b3a658d194c7f2e803b6a159d4c8e271f0a3b5"
BOB_PK = "b73c91d46e2a80f593b182d6f1c4b769e285d8a3f914c7b260e5d9f382a1b4c6"
CAROL_PK = "c62b80c35d197fe482a071c5e0b3a658d174c792e803b6a159d4c8e271f0a3b7"
SELF_PK = "f18e47a92b6c30d519e8f2a47c1b60d938f5a2c71e94b6d052a8c3f719e4b2a8"
ONION_ADDR = "v3ccbt7q9m4x2k8p5n1r6w3z9y4h7j2l5t8v1b6c3x9m2n7q4w8p5r2d.onion"


def _find_browser() -> Path:
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    for path in candidates:
        if path.exists():
            return path
    msg = "Neither Chrome nor Edge was found for headless screenshot rasterization."
    raise RuntimeError(msg)


BROWSER_BIN = _find_browser()


def _rasterize_html(
    html_content: str,
    out_png: Path,
    width: int,
    height: int,
    *,
    scale: float = 2.0,
    bg_hex: str = "0b1020ff",
) -> None:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        html_path = Path(tmp) / "capture.html"
        profile_dir = Path(tmp) / "profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        html_path.write_text(html_content, encoding="utf-8")
        cmd = [
            str(BROWSER_BIN),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--hide-scrollbars",
            f"--user-data-dir={profile_dir}",
            f"--default-background-color={bg_hex}",
            f"--force-device-scale-factor={scale}",
            f"--window-size={width},{height}",
            f"--screenshot={out_png}",
            html_path.as_uri(),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=45)


def _rasterize_svg_to_png(svg_text: str, out_png: Path, *, pad: int = 16) -> None:
    m = re.search(r'viewBox="0\s+0\s+([0-9.]+)\s+([0-9.]+)"', svg_text)
    w = math.ceil(float(m.group(1))) if m else 1400
    h = math.ceil(float(m.group(2))) if m else 860
    total_w = w + pad * 2
    total_h = h + pad * 2
    html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {total_w}px;
    height: {total_h}px;
    overflow: hidden;
    background: #0b1020;
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .frame {{
    width: {w}px;
    height: {h}px;
    border-radius: 10px;
    overflow: hidden;
    box-shadow: 0 12px 34px rgba(0, 0, 0, 0.55), 0 0 0 1px rgba(99, 102, 241, 0.28);
  }}
  svg {{ display: block; width: {w}px; height: {h}px; }}
</style>
</head>
<body><div class="frame">{svg_text}</div></body>
</html>"""
    _rasterize_html(html, out_png, total_w, total_h, scale=2.0)


# ============================================================================
# Rich Seeded Demo DataProvider & Executor for Headless Bitonic Captures
# ============================================================================


class RichDemoDataProvider:
    """Deterministic, realistic DataProvider showcasing all modern ccBitTorrent features."""

    def __init__(self) -> None:
        now = 1766232000.0
        self._now = now
        self._torrents: list[dict[str, Any]] = [
            {
                "info_hash": HASH_UBUNTU,
                "name": "ubuntu-24.04.2-desktop-amd64.iso (BEP 52 Hybrid)",
                "status": "downloading",
                "progress": 0.784,
                "download_rate": 18_450_000.0,
                "upload_rate": 4_620_000.0,
                "num_peers": 42,
                "connected_peers": 42,
                "num_seeds": 19,
                "downloaded": 4_480_000_000,
                "uploaded": 1_290_000_000,
                "left": 1_230_000_000,
                "total_size": 5_710_000_000,
                "pieces_completed": 1710,
                "pieces_total": 2180,
                "output_dir": "/data/isos/ubuntu",
                "is_private": False,
            },
            {
                "info_hash": HASH_DEBIAN_ONION,
                "name": "debian-13.0-amd64-netinst.iso [Tor .onion Swarm]",
                "status": "seeding",
                "progress": 1.0,
                "download_rate": 0.0,
                "upload_rate": 3_180_000.0,
                "num_peers": 16,
                "connected_peers": 16,
                "num_seeds": 11,
                "downloaded": 692_000_000,
                "uploaded": 2_840_000_000,
                "left": 0,
                "total_size": 692_000_000,
                "pieces_completed": 1320,
                "pieces_total": 1320,
                "output_dir": "/data/tor-swarms/debian",
                "is_private": True,
            },
            {
                "info_hash": HASH_XET_ML,
                "name": "open-vision-weights-v3 [BEP XET Dedup 2.34x]",
                "status": "downloading",
                "progress": 0.615,
                "download_rate": 12_900_000.0,
                "upload_rate": 5_140_000.0,
                "num_peers": 27,
                "connected_peers": 27,
                "num_seeds": 9,
                "downloaded": 14_760_000_000,
                "uploaded": 6_410_000_000,
                "left": 9_240_000_000,
                "total_size": 24_000_000_000,
                "pieces_completed": 2952,
                "pieces_total": 4800,
                "output_dir": "/workspaces/ml-weights",
                "is_private": True,
            },
            {
                "info_hash": HASH_ARCH,
                "name": "archlinux-2026.12.01-x86_64.iso",
                "status": "seeding",
                "progress": 1.0,
                "download_rate": 0.0,
                "upload_rate": 2_410_000.0,
                "num_peers": 14,
                "connected_peers": 14,
                "num_seeds": 22,
                "downloaded": 1_180_000_000,
                "uploaded": 5_910_000_000,
                "left": 0,
                "total_size": 1_180_000_000,
                "pieces_completed": 563,
                "pieces_total": 563,
                "output_dir": "/data/isos/arch",
                "is_private": False,
            },
            {
                "info_hash": HASH_OSM,
                "name": "planet-latest-2026.osm.pbf",
                "status": "downloading",
                "progress": 0.338,
                "download_rate": 7_820_000.0,
                "upload_rate": 1_750_000.0,
                "num_peers": 31,
                "connected_peers": 31,
                "num_seeds": 8,
                "downloaded": 26_100_000_000,
                "uploaded": 4_900_000_000,
                "left": 51_100_000_000,
                "total_size": 77_200_000_000,
                "pieces_completed": 3110,
                "pieces_total": 9200,
                "output_dir": "/data/maps/osm",
                "is_private": False,
            },
        ]

    def invalidate_cache(self, *_a: Any, **_kw: Any) -> None:
        pass

    def invalidate_on_event(self, *_a: Any, **_kw: Any) -> None:
        pass

    def get_adapter(self) -> Any:
        return None

    async def list_torrents(self) -> list[dict[str, Any]]:
        return list(self._torrents)

    async def get_global_stats(self) -> dict[str, Any]:
        dl = sum(float(t["download_rate"]) for t in self._torrents)
        ul = sum(float(t["upload_rate"]) for t in self._torrents)
        return {
            "num_torrents": len(self._torrents),
            "num_active": 5,
            "num_paused": 0,
            "num_seeding": 2,
            "download_rate": dl,
            "upload_rate": ul,
            "total_downloaded": 47_212_000_000,
            "total_uploaded": 21_350_000_000,
            "connected_peers": 130,
            "dht_nodes": 384,
        }

    async def get_rate_samples(self, seconds: int = 120) -> list[dict[str, Any]]:
        samples = []
        for idx in range(36):
            wave = math.sin(idx * 0.28) * 4_200_000 + (idx * 320_000)
            samples.append(
                {
                    "timestamp": self._now - (36 - idx) * 2.0,
                    "download_rate": max(14_500_000.0, 29_000_000.0 + wave),
                    "upload_rate": max(8_200_000.0, 14_800_000.0 + wave * 0.35),
                }
            )
        return samples

    async def get_ui_snapshot(self) -> dict[str, Any]:
        return {
            "global_stats": await self.get_global_stats(),
            "torrents": await self.list_torrents(),
            "rate_samples": await self.get_rate_samples(),
        }

    async def get_torrent_status(self, h: str) -> dict[str, Any] | None:
        return next((t for t in self._torrents if t["info_hash"] == h), self._torrents[0])

    async def get_torrent_peers(self, _h: str) -> list[dict[str, Any]]:
        return [
            {
                "peer_key": f"{ONION_ADDR}:6881",
                "ip": ONION_ADDR,
                "port": 6881,
                "client": "ccBitTorrent/0.5 (Tor v3 + TLS)",
                "download_rate": 6_420_000.0,
                "upload_rate": 1_940_000.0,
                "progress": 1.0,
                "quality_score": 0.96,
            },
            {
                "peer_key": "q7m9x2p4n8k3v6w1r5z9c4h2j7l3t8v1b6n4m9q2k5w8p3r7d2f4g6h8.onion:6881",
                "ip": "q7m9x2p4n8k3v6w1r5z9c4h2j7l3t8v1b6n4m9q2k5w8p3r7d2f4g6h8.onion",
                "port": 6881,
                "client": "ccBitTorrent/0.5 (BEP XET)",
                "download_rate": 5_180_000.0,
                "upload_rate": 1_410_000.0,
                "progress": 0.89,
                "quality_score": 0.91,
            },
            {
                "peer_key": "185.220.101.44:51413",
                "ip": "185.220.101.44",
                "port": 51413,
                "client": "qBittorrent/5.0.3",
                "download_rate": 4_120_000.0,
                "upload_rate": 820_000.0,
                "progress": 1.0,
                "quality_score": 0.84,
            },
            {
                "peer_key": "198.51.100.78:6889",
                "ip": "198.51.100.78",
                "port": 6889,
                "client": "libtorrent/2.0.10 (BEP 52)",
                "download_rate": 2_730_000.0,
                "upload_rate": 450_000.0,
                "progress": 0.72,
                "quality_score": 0.78,
            },
        ]

    async def get_torrent_files(self, _h: str) -> list[dict[str, Any]]:
        return [
            {
                "index": 0,
                "path": "ubuntu-24.04.2-desktop-amd64.iso",
                "size": 5_708_520_000,
                "downloaded": 4_478_520_000,
                "priority": 4,
                "selected": True,
            },
            {
                "index": 1,
                "path": "SHA256SUMS",
                "size": 740_000,
                "downloaded": 740_000,
                "priority": 5,
                "selected": True,
            },
            {
                "index": 2,
                "path": "SHA256SUMS.gpg",
                "size": 740_000,
                "downloaded": 740_000,
                "priority": 5,
                "selected": True,
            },
        ]

    async def get_torrent_trackers(self, _h: str) -> list[dict[str, Any]]:
        return [
            {
                "url": f"http://{ONION_ADDR}/announce",
                "status": "ok (Tor stream isolated)",
                "seeders": 48,
                "leechers": 19,
            },
            {
                "url": "https://torrent.ubuntu.com/announce",
                "status": "ok",
                "seeders": 612,
                "leechers": 94,
            },
        ]

    async def get_piece_health(self, _h: str) -> dict[str, Any]:
        return {"availability": 0.98, "pieces_completed": 1710, "pieces_total": 2180}

    async def get_torrent_piece_availability(self, _h: str) -> list[int]:
        return [8, 12, 15, 19, 14, 11, 18, 22, 16, 9, 13, 20, 17, 15, 12, 19] * 8

    async def get_aggressive_discovery_status(self, _h: str) -> dict[str, Any]:
        return {"enabled": False, "reason": "healthy_swarm"}

    async def get_media_candidates(self, _h: str) -> list[dict[str, Any]]:
        return []

    async def get_media_stream_status(self, _h: str) -> None:
        return None

    async def get_global_kpis(self) -> dict[str, Any]:
        return await self.get_global_stats()

    async def get_dht_health_summary(self, limit: int = 8) -> dict[str, Any]:
        return {
            "overall_health": 0.91,
            "bootstrap_health_state": "excellent",
            "nodes": 384,
            "total_queries": 148,
            "torrents_with_dht": 4,
            "aggressive_enabled": 0,
            "items": [],
            "all_items": [],
        }

    async def get_peer_quality_distribution(self) -> dict[str, Any]:
        peers = await self.get_torrent_peers(HASH_UBUNTU)
        return {
            "total_peers": len(peers),
            "quality_tiers": {"excellent": 3, "good": 1, "fair": 0, "poor": 0},
            "all_peers": {p["peer_key"]: p for p in peers},
            "per_torrent_summaries": [
                {
                    "info_hash": HASH_UBUNTU,
                    "name": "ubuntu-24.04.2-desktop-amd64.iso",
                    "total_peers_ranked": 42,
                    "average_quality_score": 0.89,
                    "high_quality_peers": 34,
                    "medium_quality_peers": 8,
                    "low_quality_peers": 0,
                }
            ],
        }

    async def get_disk_io_metrics(self) -> dict[str, Any]:
        return {
            "read_bytes_per_sec": 9_400_000.0,
            "write_bytes_per_sec": 39_100_000.0,
            "cache_hit_rate": 0.942,
            "queue_depth": 6,
        }

    async def get_system_metrics(self) -> dict[str, Any]:
        return {
            "cpu_usage": 28.4,
            "memory_usage": 41.2,
            "disk_usage": 54.8,
            "network_sent": 21_350_000_000,
            "network_recv": 47_212_000_000,
        }

    async def get_network_timing_metrics(self) -> dict[str, Any]:
        return {"avg_rtt_ms": 34.2, "p95_rtt_ms": 82.5, "unchoke_ratio": 0.84}

    async def get_swarm_health_samples(self, limit: int = 10) -> list[dict[str, Any]]:
        return []

    async def get_peer_metrics(self) -> dict[str, Any]:
        peers = await self.get_torrent_peers(HASH_UBUNTU)
        return {
            "total_peers": 130,
            "active_peers": 112,
            "choked_peers": 18,
            "unchoke_ratio": 0.861,
            "average_latency": 38.4,
            "request_success_rate": 0.992,
            "peers": peers,
        }

    async def get_per_torrent_performance(self, _h: str) -> dict[str, Any]:
        return {"download_rate": 18_450_000.0, "upload_rate": 4_620_000.0}

    async def list_xet_folders(self) -> list[dict[str, Any]]:
        return [
            {
                "folder_key": "ws-vision-v3",
                "folder_path": "/workspaces/ml-weights",
                "sync_mode": "designated_source",
                "magic_mode": "custom_keyed",
                "status": {
                    "status": "synced",
                    "connected_peers": 9,
                    "sync_progress": 1.0,
                    "dedup_ratio": 2.34,
                    "chunks_total": 18_420,
                    "chunks_deduped": 10_548,
                },
            },
            {
                "folder_key": "ws-research-docs",
                "folder_path": "/workspaces/team-notes",
                "sync_mode": "best_effort",
                "magic_mode": "custom_keyed",
                "status": {
                    "status": "syncing",
                    "connected_peers": 5,
                    "sync_progress": 0.86,
                    "dedup_ratio": 1.78,
                    "chunks_total": 2_190,
                    "chunks_deduped": 960,
                },
            },
        ]

    async def get_xet_folder_status(self, _k: str) -> dict[str, Any]:
        return (await self.list_xet_folders())[0]

    async def get_xet_discovery_status(self) -> dict[str, Any]:
        return {"mechanisms": {"dht": "enabled", "bep10_xet": "active", "cas_peers": 14}}

    async def get_ipfs_status(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "mode": "kubo_rpc + embedded_fallback",
            "state": "connected",
            "daemon_connected": True,
            "local_fallback_active": True,
            "api_url": "http://127.0.0.1:5001",
            "gateway_urls": ["https://ipfs.io/ipfs/", "https://dweb.link/ipfs/"],
            "peer_count": 38,
            "content_count": 12,
            "pinned_count": 9,
            "total_bytes": 1_482_910_208,
        }

    async def list_ipfs_content(self) -> list[dict[str, Any]]:
        return [
            {
                "cid": "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi",
                "name": "release-manifest-v0.5.sig.json",
                "size": 248_320,
                "blocks_count": 2,
                "links_count": 0,
                "pinned": True,
                "is_dir": False,
                "last_accessed": self._now - 60,
            },
            {
                "cid": "bafybeihkoviema7g3gxyt6la7vd5ho32ictqbilu3wnlo3rs7ewhnp7lly",
                "name": "encrypted-room-attachment-cek.bin",
                "size": 18_432_000,
                "blocks_count": 72,
                "links_count": 4,
                "pinned": True,
                "is_dir": False,
                "last_accessed": self._now - 180,
            },
            {
                "cid": "bafybeifx7yeb55armcsxwwitkymga5xf53dxiarykms3ygqic223w5sk3m",
                "name": "dataset-shard-index/",
                "size": 1_464_229_888,
                "blocks_count": 5610,
                "links_count": 32,
                "pinned": True,
                "is_dir": True,
                "last_accessed": self._now - 420,
            },
        ]

    async def list_ipfs_peers(self) -> list[dict[str, Any]]:
        return [
            {
                "peer_id": "12D3KooWQv8xM2p9L4k7R1t6Y3n8B5c2V9m4N7q1W8p5R2d",
                "multiaddr": "/ip4/147.75.83.21/tcp/4001/p2p/12D3KooWQv8xM2p9...",
                "protocols": ["/ipfs/bitswap/1.2.0", "/ipfs/kad/1.0.0"],
                "bytes_sent": 48_920_000,
                "bytes_received": 192_400_000,
            },
            {
                "peer_id": "12D3KooWHj9kL3m7P2n5X8v1Q4r6T9y2C5b8N1m4K7q9W2x",
                "multiaddr": "/ip6/2604:1380:45e3:2600::1/tcp/4001/p2p/12D3KooWHj9k...",
                "protocols": ["/ipfs/bitswap/1.2.0"],
                "bytes_sent": 14_110_000,
                "bytes_received": 61_800_000,
            },
        ]

    async def get_messenger_status(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "started": True,
            "identity": {
                "public_key": SELF_PK,
                "safety_fingerprint": "9418-7702-5193-8840-3162-0495-7721-6038",
                "relay_mailbox_tag": "8e41c9b07d2f5a1638c9e4a10b72d5f9",
                "bep44_inbox_target": "5c19e8a30b74d2f691c8e3a740b5d1f829a6c4e1",
                "cipher_suite": "xchacha20_poly1305 + sender_key_ratchet_v2",
                "forward_secrecy": True,
                "secure_relay_only": True,
            },
            "contacts_count": 6,
            "rooms_count": 4,
            "unread_total": 2,
            "online_peers_count": 5,
            "attachment_transport": "ipfs_cek",
            "encrypt_attachments": True,
            "enable_live_file_updates": True,
            "relay": {
                "enable_secure_relay": True,
                "secure_relay_urls": [
                    f"http://{ONION_ADDR}/v1/mailbox",
                    "https://relay-eu.ccbt.network",
                ],
                "secure_relay_only": True,
                "allows_direct_transport": False,
                "enable_dht_offline_inbox": False,
                "offline_store_backend": "onion_hub",
                "offline_ttl_seconds": 604800,
                "pushed_count": 84,
                "pulled_count": 142,
            },
            "xet_magic": {
                "default": {
                    "mode": "custom_keyed",
                    "profile_id": "sec-ops-keyed-9f2c",
                    "is_hf_compatible": False,
                }
            },
        }

    async def list_messenger_contacts(self) -> list[dict[str, Any]]:
        return [
            {
                "public_key": ALICE_PK,
                "alias": "alice-secops",
                "trusted": True,
                "relay_hints": [f"http://{ONION_ADDR}"],
                "last_seen": self._now - 12,
            },
            {
                "public_key": BOB_PK,
                "alias": "bob-release-eng",
                "trusted": True,
                "relay_hints": ["https://relay-eu.ccbt.network"],
                "last_seen": self._now - 45,
            },
            {
                "public_key": CAROL_PK,
                "alias": "carol-ml-research",
                "trusted": True,
                "relay_hints": [f"http://{ONION_ADDR}"],
                "last_seen": self._now - 120,
            },
        ]

    async def list_messenger_rooms(self) -> list[dict[str, Any]]:
        return [
            {
                "room_id": "room-onion-secops-01",
                "name": "#core-security-onion",
                "room_type": "onion_hub",
                "workspace_id": "ws-vision-v3",
                "magic_profile_id": "sec-ops-keyed-9f2c",
                "members": [SELF_PK, ALICE_PK, BOB_PK, CAROL_PK],
                "unread_count": 2,
                "updated_at": self._now - 8,
            },
            {
                "room_id": "room-debian-swarm",
                "name": "#debian-13-onion-swarm",
                "room_type": "swarm",
                "workspace_id": None,
                "magic_profile_id": "sec-ops-keyed-9f2c",
                "members": [SELF_PK, ALICE_PK, BOB_PK],
                "unread_count": 0,
                "updated_at": self._now - 95,
            },
            {
                "room_id": "room-ml-weights",
                "name": "#open-vision-xet-sync",
                "room_type": "group",
                "workspace_id": "ws-vision-v3",
                "magic_profile_id": "sec-ops-keyed-9f2c",
                "members": [SELF_PK, CAROL_PK],
                "unread_count": 0,
                "updated_at": self._now - 300,
            },
            {
                "room_id": "dm-alice",
                "name": "@alice-secops (Direct E2EE)",
                "room_type": "direct",
                "workspace_id": None,
                "magic_profile_id": "sec-ops-keyed-9f2c",
                "members": [SELF_PK, ALICE_PK],
                "unread_count": 0,
                "updated_at": self._now - 640,
            },
        ]

    async def list_messenger_messages(
        self, room_id: str | None = None, limit: int = 80
    ) -> list[dict[str, Any]]:
        rid = room_id or "room-onion-secops-01"
        return [
            {
                "msg_id": "msg-9001",
                "room_id": rid,
                "sender_pk": ALICE_PK,
                "sender_alias": "alice-secops",
                "recipient_pk": "",
                "epoch": 4,
                "ts": self._now - 240,
                "direction": "inbound",
                "transport": "onion_hub",
                "status": "verified",
                "pinned": True,
                "reactions": {"🔒": [SELF_PK, BOB_PK], "✅": [CAROL_PK]},
                "content_type": "application/json",
                "payload": {
                    "type": "chat.text",
                    "text": "[PINNED] Rotated room epoch -> e4 after audit; OnionRoomHub blind mailbox tag updated.",
                },
            },
            {
                "msg_id": "msg-9002",
                "room_id": rid,
                "sender_pk": BOB_PK,
                "sender_alias": "bob-release-eng",
                "recipient_pk": "",
                "epoch": 4,
                "reply_to": "msg-9001",
                "ts": self._now - 140,
                "direction": "inbound",
                "transport": "onion_hub",
                "status": "verified",
                "reactions": {"🚀": [ALICE_PK, SELF_PK]},
                "content_type": "application/json",
                "payload": {
                    "type": "file.attachment",
                    "name": "release-manifest-v0.5.sig.json",
                    "size": 248_320,
                    "cid": "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi",
                    "encrypted": True,
                    "text": "Uploaded CEK-encrypted release manifest via IPFS + Tor circuit isolation.",
                },
            },
            {
                "msg_id": "msg-9003",
                "room_id": rid,
                "sender_pk": CAROL_PK,
                "sender_alias": "carol-ml-research",
                "recipient_pk": "",
                "epoch": 4,
                "ts": self._now - 45,
                "direction": "inbound",
                "transport": "onion_hub",
                "status": "verified",
                "content_type": "application/json",
                "payload": {
                    "type": "xet.live_update",
                    "workspace_id": "ws-vision-v3",
                    "text": "Live XET workspace /workspaces/ml-weights synced (+412 deduped Gearhash chunks, custom_keyed magic).",
                },
            },
            {
                "msg_id": "msg-9004",
                "room_id": rid,
                "sender_pk": SELF_PK,
                "sender_alias": "you (owner)",
                "recipient_pk": "",
                "epoch": 4,
                "reply_to": "msg-9002",
                "ts": self._now - 12,
                "direction": "outbound",
                "transport": "onion_hub",
                "status": "delivered",
                "reactions": {"👍": [ALICE_PK, BOB_PK, CAROL_PK]},
                "content_type": "application/json",
                "payload": {
                    "type": "chat.text",
                    "text": "Verified Ed25519 signature & SHA3-256 .onion service descriptor. Ready to publish!",
                },
            },
        ]


class RichDemoCommandExecutor:
    """Deterministic CommandExecutor returning realistic Tor, Room, Config, and XET payloads."""

    def __init__(self) -> None:
        from ccbt.config.config import get_config

        self._cfg = get_config()

    async def execute_command(self, command: str, *_args: Any, **kwargs: Any) -> Any:
        if command == "msg.room_info":
            return SimpleNamespace(
                success=True,
                error=None,
                data={
                    "room_id": kwargs.get("room_id", "room-onion-secops-01"),
                    "name": "#core-security-onion",
                    "room_type": "onion_hub",
                    "epoch": 4,
                    "topic": "Zero-leak Tor v3 swarm coordination, release signing & live XET sync",
                    "onion_hub_url": f"http://{ONION_ADDR}/v1/mailbox",
                    "dag_heads": ["ebe9401a2f8c", "71d3a904c2e1"],
                    "members": [
                        {
                            "public_key": SELF_PK,
                            "nickname": "you (local node)",
                            "role": "owner",
                        },
                        {
                            "public_key": ALICE_PK,
                            "nickname": "alice-secops",
                            "role": "admin",
                        },
                        {
                            "public_key": BOB_PK,
                            "nickname": "bob-release-eng",
                            "role": "moderator",
                        },
                        {
                            "public_key": CAROL_PK,
                            "nickname": "carol-ml-research",
                            "role": "member",
                        },
                    ],
                    "presence": [
                        {"sender_pk": SELF_PK, "status": "online"},
                        {"sender_pk": ALICE_PK, "status": "typing..."},
                        {"sender_pk": BOB_PK, "status": "online"},
                        {"sender_pk": CAROL_PK, "status": "online"},
                    ],
                },
            )
        if command == "tor.status":
            return SimpleNamespace(
                success=True,
                error=None,
                data={
                    "enabled": True,
                    "privacy_mode": "tor_strict",
                    "socks_host": "127.0.0.1",
                    "socks_port": 9050,
                    "control_enabled": True,
                    "control_port": 9051,
                    "stream_isolation": "per_swarm",
                    "enable_onion_seeding": True,
                    "onion_services": [ONION_ADDR],
                    "blocked_leaks": [
                        "udp_trackers",
                        "mainline_dht",
                        "utp",
                        "lpd",
                        "upnp_natpmp",
                        "webrtc",
                    ],
                },
            )
        if command in ("config.get", "config.show"):
            return SimpleNamespace(
                success=True, error=None, data=self._cfg.model_dump()
            )
        return SimpleNamespace(success=True, error=None, data={"ok": True})

    async def execute(self, command: str, *args: Any, **kwargs: Any) -> Any:
        return await self.execute_command(command, *args, **kwargs)


def _seed_alert_manager(alert_manager: Any) -> None:
    alert_manager.alert_rules = {
        "tor_circuit_latency": SimpleNamespace(
            name="tor_circuit_latency",
            metric_name="tor.circuit_rtt_ms",
            condition="value > 450",
            severity=SimpleNamespace(value="WARNING"),
            enabled=True,
        ),
        "disk_write_saturation": SimpleNamespace(
            name="disk_write_saturation",
            metric_name="disk.write_queue_depth",
            condition="value > 64",
            severity=SimpleNamespace(value="ERROR"),
            enabled=True,
        ),
        "swarm_zero_seeders": SimpleNamespace(
            name="swarm_zero_seeders",
            metric_name="swarm.seed_count",
            condition="value == 0",
            severity=SimpleNamespace(value="WARNING"),
            enabled=True,
        ),
        "auth_swarm_ltep_timeout": SimpleNamespace(
            name="auth_swarm_ltep_timeout",
            metric_name="security.swarm_auth_strict_ltep_timeout_total",
            condition="rate > 5/m",
            severity=SimpleNamespace(value="CRITICAL"),
            enabled=True,
        ),
    }
    now = time.time()
    alert_manager.active_alerts = {
        "a1": SimpleNamespace(
            id="a1",
            severity=SimpleNamespace(value="WARNING"),
            rule_name="tor_circuit_latency",
            metric_name="tor.circuit_rtt_ms",
            value="482 ms (auto-rotated NEWNYM)",
            timestamp=now - 95,
            resolved=False,
        )
    }
    alert_manager.alert_history = [
        SimpleNamespace(
            id="h1",
            severity=SimpleNamespace(value="INFO"),
            rule_name="onion_service_published",
            metric_name="tor.onion_descriptor",
            value=f"Published {ONION_ADDR[:22]}...onion",
            timestamp=now - 540,
            resolved=True,
        ),
        SimpleNamespace(
            id="h2",
            severity=SimpleNamespace(value="WARNING"),
            rule_name="tor_circuit_latency",
            metric_name="tor.circuit_rtt_ms",
            value="482 ms -> rotated stream epoch",
            timestamp=now - 95,
            resolved=False,
        ),
    ]


def _build_dashboard() -> tuple[TerminalDashboard, RichDemoDataProvider, RichDemoCommandExecutor]:
    mock_ipc = MagicMock()
    mock_ipc.is_daemon_running = AsyncMock(return_value=True)
    mock_ipc.subscribe_events = AsyncMock(return_value=True)
    mock_ipc.unsubscribe_events = AsyncMock(return_value=True)
    mock_ipc.close = AsyncMock(return_value=None)
    session = DaemonInterfaceAdapter(mock_ipc)
    session._websocket_connected = True
    session._is_started_on_current_loop = lambda: True  # type: ignore[method-assign]
    app = TerminalDashboard(session, refresh_interval=60.0)
    app.TITLE = "Bitonic"
    dp = RichDemoDataProvider()
    ex = RichDemoCommandExecutor()
    app._data_provider = dp  # type: ignore[assignment]
    app._command_executor = ex  # type: ignore[assignment]
    app._adapter_ready = True
    _seed_alert_manager(app.alert_manager)
    return app, dp, ex


# ============================================================================
# 1. Brand Icons (docs/assets/logo.png & docs/assets/favicon.ico)
# ============================================================================


def generate_brand_icons() -> None:
    logo_html = """<!doctype html>
<html><head><meta charset="utf-8"><style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 256px; height: 256px; overflow: hidden;
    background: transparent;
    display: flex; align-items: center; justify-content: center;
    font-family: 'Segoe UI', Inter, system-ui, sans-serif;
  }
  .badge {
    width: 236px; height: 236px; border-radius: 52px;
    background: radial-gradient(circle at 28% 22%, #6366f1 0%, #312e81 52%, #0f172a 100%);
    box-shadow: inset 0 2px 6px rgba(255,255,255,0.35), 0 12px 28px rgba(15,23,42,0.55);
    border: 3px solid rgba(129, 140, 248, 0.75);
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    position: relative;
  }
  .glyph {
    font-size: 88px; font-weight: 900; letter-spacing: -4px;
    background: linear-gradient(135deg, #ffffff 0%, #a5f3fc 55%, #c4b5fd 100%);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    line-height: 1;
  }
  .sub {
    margin-top: 10px;
    padding: 4px 14px;
    border-radius: 999px;
    background: rgba(16, 185, 129, 0.22);
    border: 1.5px solid rgba(52, 211, 153, 0.65);
    color: #6ee7b7;
    font-size: 20px; font-weight: 800; letter-spacing: 2px;
  }
</style></head>
<body><div class="badge"><div class="glyph">ccBT</div><div class="sub">P2P · TOR</div></div></body></html>"""
    logo_png = ASSETS_DIR / "logo.png"
    _rasterize_html(logo_html, logo_png, 256, 256, scale=1.0, bg_hex="00000000")

    # Also build a valid PNG-embedded 64x64 .ico for favicon.ico
    fav_tmp = ASSETS_DIR / "_favicon_64.png"
    _rasterize_html(
        logo_html.replace("256px", "64px")
        .replace("236px", "60px")
        .replace("52px", "14px")
        .replace("88px", "24px")
        .replace("-4px", "-1px")
        .replace("sub {", "sub { display:none;"),
        fav_tmp,
        64,
        64,
        scale=1.0,
        bg_hex="00000000",
    )
    png_bytes = fav_tmp.read_bytes()
    fav_tmp.unlink(missing_ok=True)
    ico_header = struct.pack("<HHH", 0, 1, 1)
    ico_entry = struct.pack(
        "<BBBBHHII",
        64,
        64,
        0,
        0,
        1,
        32,
        len(png_bytes),
        6 + 16,
    )
    (ASSETS_DIR / "favicon.ico").write_bytes(ico_header + ico_entry + png_bytes)


# ============================================================================
# 2. Headless Bitonic TUI Captures (docs/assets/screenshots/tui/*.png)
# ============================================================================


async def generate_tui_screenshots() -> None:
    # 2.1 Full TerminalDashboard Overview + Add Torrent Wizard + Quick Add Modal
    app, dp, ex = _build_dashboard()
    async with app.run_test(size=(152, 46)) as pilot:
        await pilot.pause(0.35)
        await app._poll_once_impl()
        try:
            tabs = app.query_one(MainTabsContainer)
            if tabs._torrent_insight_content is None:
                tabs._initialize_tabs()
            tabs._load_insight_tab_content("tab-torrents")
        except Exception:
            pass
        await pilot.pause(0.55)
        # Re-hydrate after TorrentsTabContent + GlobalTorrentsScreen mount AND load Performance graph
        await app._poll_once_impl()
        try:
            from ccbt.interface.screens.torrents_tab import GlobalTorrentsScreen

            gts = app.query_one(GlobalTorrentsScreen)
            gts.torrents_data = await dp.list_torrents()
        except Exception:
            pass
        if app.graphs_section is not None:
            try:
                app.graphs_section._active_graph_tab_id = None
                app.graphs_section._load_graph_content("graph-tab-global-kpis")
                await pilot.pause(0.25)
                await app.graphs_section._refresh_all_data()  # type: ignore[attr-defined]
            except Exception:
                pass
        await pilot.pause(0.45)
        _rasterize_svg_to_png(
            app.export_screenshot(title="Bitonic — Live Split-Pane Torrent, XET & Tor Dashboard"),
            TUI_DIR / "dashboard-overview.png",
        )

        # Quick Add Modal (magnet / .torrent / tonic?: / ipfs://)
        quick_modal = QuickAddTorrentScreen(app.session, app)  # type: ignore[arg-type]
        await app.push_screen(quick_modal)
        await pilot.pause(0.3)
        for inp in quick_modal.query(Input):
            inp.value = f"magnet:?xt=urn:btmh:1220{HASH_DEBIAN_ONION}&xs=http://{ONION_ADDR}/debian.torrent"
            break
        await pilot.pause(0.25)
        _rasterize_svg_to_png(
            app.export_screenshot(title="Bitonic — Quick Add (Magnet / .torrent / tonic?: / ipfs://)"),
            TUI_DIR / "quick-add-modal.png",
        )
        await app.pop_screen()
        await pilot.pause(0.2)

        # Multi-step Advanced Add Torrent Modal
        wiz = AddTorrentScreen(app.session, app)  # type: ignore[arg-type]
        wiz.torrent_path = "/torrents/ubuntu-24.04.2-desktop-amd64.torrent"
        wiz.output_dir = "/data/isos/ubuntu"
        await app.push_screen(wiz)
        await pilot.pause(0.35)
        for inp in wiz.query(Input):
            if not inp.value:
                inp.value = "/torrents/ubuntu-24.04.2-desktop-amd64.torrent"
                break
        await pilot.pause(0.25)
        _rasterize_svg_to_png(
            app.export_screenshot(title="Bitonic — Advanced Add Torrent Multi-Step Wizard"),
            TUI_DIR / "add-torrent-wizard.png",
        )
        await app.pop_screen()
        await pilot.pause(0.15)

    # 2.2 Dedicated Tab Captures in Crisp Host Frame (Per-Torrent, Messenger x3, XET, IPFS)
    dp = RichDemoDataProvider()
    ex = RichDemoCommandExecutor()

    # Per-Torrent Inspector
    class _PerTorrentHost(App[None]):
        TITLE = "Bitonic"
        SUB_TITLE = "Per-Torrent Inspector — .onion Peers, Piece Health & Trackers"
        _data_provider = dp
        _command_executor = ex
        torrents_data: list[dict[str, Any]] = []

        def compose(self):
            from textual.widgets import Footer, Header

            yield Header(show_clock=False)
            yield PerTorrentTabContent(
                dp,  # type: ignore[arg-type]
                ex,  # type: ignore[arg-type]
                selected_info_hash=HASH_DEBIAN_ONION,
            )
            yield Footer()

    pt_app = _PerTorrentHost()
    pt_app.torrents_data = await dp.list_torrents()
    async with pt_app.run_test(size=(146, 40)) as pilot:
        await pilot.pause(0.45)
        pt_widget = pt_app.query_one(PerTorrentTabContent)
        try:
            selector = pt_widget.query_one("#torrent-selector")
            if hasattr(selector, "watch_torrents_data"):
                selector.watch_torrents_data(pt_app.torrents_data)
            if hasattr(selector, "set_value"):
                selector.set_value(HASH_DEBIAN_ONION)
            pt_widget._selected_info_hash = HASH_DEBIAN_ONION
            pt_widget.query_one("#per-torrent-sub-tabs", Tabs).active = "sub-tab-peers"
            await pt_widget._load_sub_tab_content("sub-tab-peers")
        except Exception:
            pass
        await pilot.pause(0.5)
        _rasterize_svg_to_png(
            pt_app.export_screenshot(
                title="Bitonic — Per-Torrent Inspector (.onion Peers, Piece Health & Trackers)"
            ),
            TUI_DIR / "per-torrent-inspector.png",
        )

    # Messenger Tab (Chats & Live Files, Rooms & Roster, Tor & Relay Settings)
    class _MessengerHost(App[None]):
        TITLE = "Bitonic"
        SUB_TITLE = "End-to-End Encrypted P2P Messenger & .onion Chatrooms"
        _data_provider = dp
        _command_executor = ex

        def compose(self):
            from textual.widgets import Footer, Header

            yield Header(show_clock=False)
            yield MessengerTabContent(dp, ex)  # type: ignore[arg-type]
            yield Footer()

    msg_app = _MessengerHost()
    async with msg_app.run_test(size=(148, 42)) as pilot:
        await pilot.pause(0.45)
        mtab = msg_app.query_one(MessengerTabContent)
        await mtab._refresh_all()
        await pilot.pause(0.4)
        _rasterize_svg_to_png(
            msg_app.export_screenshot(
                title="Bitonic Messenger — E2EE Group Chat, Replies, Reactions & Live XET Sync"
            ),
            TUI_DIR / "messenger-chats.png",
        )

        # Switch to Rooms & Roster view
        mtab.query_one("#msg-tab-subtabs", Tabs).active = "msg-subtab-rooms"
        await pilot.pause(0.25)
        for sub_id, view_id in [
            ("msg-subtab-chats", "msg-view-chats"),
            ("msg-subtab-rooms", "msg-view-rooms"),
            ("msg-subtab-contacts", "msg-view-contacts"),
            ("msg-subtab-settings", "msg-view-settings"),
        ]:
            v = mtab.query_one(f"#{view_id}")
            if sub_id == "msg-subtab-rooms":
                v.remove_class("msg-hidden")
            else:
                v.add_class("msg-hidden")
        mtab.query_one("#msg-new-room-name", Input).value = "#zero-leak-research"
        mtab.query_one("#msg-room-join-input", Input).value = (
            f"ccbt-room://v1/{ONION_ADDR}/room-onion-secops-01?sig=ed25519_9f8a..."
        )
        await mtab._render_selected_room_roster()
        await pilot.pause(0.35)
        _rasterize_svg_to_png(
            msg_app.export_screenshot(
                title="Bitonic Messenger — Multiuser Chatrooms, RBAC Roster & .onion Hub"
            ),
            TUI_DIR / "messenger-rooms-roster.png",
        )

        # Switch to Settings & Secure Relay + Tor Anonymity view
        mtab.query_one("#msg-tab-subtabs", Tabs).active = "msg-subtab-settings"
        await pilot.pause(0.25)
        for sub_id, view_id in [
            ("msg-subtab-chats", "msg-view-chats"),
            ("msg-subtab-rooms", "msg-view-rooms"),
            ("msg-subtab-contacts", "msg-view-contacts"),
            ("msg-subtab-settings", "msg-view-settings"),
        ]:
            v = mtab.query_one(f"#{view_id}")
            if sub_id == "msg-subtab-settings":
                v.remove_class("msg-hidden")
            else:
                v.add_class("msg-hidden")
        settings_widget = mtab.query_one(P2PAndProtocolSettingsWidget)
        try:
            settings_widget.query_one("#cfg-tor-enabled", Switch).value = True
            settings_widget.query_one("#cfg-tor-onion-seeding", Switch).value = True
            settings_widget.query_one("#cfg-tor-privacy-mode", Select).value = "tor_strict"
            settings_widget.query_one("#cfg-tor-isolation", Select).value = "per_swarm"
            settings_widget.query_one("#cfg-xet-magic-mode", Select).value = "custom_keyed"
            scroll = settings_widget.query_one("#p2p-settings-scroll", VerticalScroll)
            scroll.scroll_end(animate=False)
        except Exception:
            pass
        await pilot.pause(0.4)
        _rasterize_svg_to_png(
            msg_app.export_screenshot(
                title="Bitonic — Tor Onion Routing, Stream Isolation, Blind Relay & XET Magic Settings"
            ),
            TUI_DIR / "messenger-tor-settings.png",
        )

    # XET Workspace Tab
    class _XetHost(App[None]):
        TITLE = "Bitonic"
        SUB_TITLE = "BEP XET Deduplication & Workspace Sync"
        _data_provider = dp
        _command_executor = ex

        def compose(self):
            from textual.widgets import Footer, Header

            yield Header(show_clock=False)
            yield XetTabContent(dp, ex)  # type: ignore[arg-type]
            yield Footer()

    xet_app = _XetHost()
    async with xet_app.run_test(size=(146, 38)) as pilot:
        await pilot.pause(0.35)
        xtab = xet_app.query_one(XetTabContent)
        await xtab.refresh_xet()
        await pilot.pause(0.3)
        _rasterize_svg_to_png(
            xet_app.export_screenshot(
                title="Bitonic — BEP XET Content-Defined Chunking & Deduplicated Workspaces"
            ),
            TUI_DIR / "xet-workspace-tab.png",
        )

    # IPFS Content Tab
    class _IpfsHost(App[None]):
        TITLE = "Bitonic"
        SUB_TITLE = "IPFS Content Addressing & Bitswap Swarm"
        _data_provider = dp
        _command_executor = ex

        def compose(self):
            from textual.widgets import Footer, Header

            yield Header(show_clock=False)
            yield IpfsTabContent(dp, ex)  # type: ignore[arg-type]
            yield Footer()

    ipfs_app = _IpfsHost()
    async with ipfs_app.run_test(size=(146, 38)) as pilot:
        await pilot.pause(0.35)
        itab = ipfs_app.query_one(IpfsTabContent)
        await itab.refresh_ipfs()
        await pilot.pause(0.3)
        _rasterize_svg_to_png(
            ipfs_app.export_screenshot(
                title="Bitonic — IPFS Content Addressing, Pinning & Bitswap Peers"
            ),
            TUI_DIR / "ipfs-content-tab.png",
        )

    # 2.3 Monitoring, Configuration & Navigation Screens
    fake_session = MagicMock()
    fake_session.torrents = {}

    # System Resources Screen
    class _SysResApp(App[None]):
        TITLE = "Bitonic"
        SUB_TITLE = "Live Monitoring & Configuration"
        _data_provider = dp
        _command_executor = ex

    sys_app = _SysResApp()
    async with sys_app.run_test(size=(136, 32)) as pilot:
        scr = SystemResourcesScreen(dp)  # type: ignore[arg-type]
        await sys_app.push_screen(scr)
        await pilot.pause(0.25)
        await scr._refresh_data(
            system_metrics_override={
                "cpu_usage": 28.4,
                "memory_usage": 41.2,
                "disk_usage": 54.8,
            }
        )
        net_table = Table(title="Network Throughput & Circuit Counters", expand=True)
        net_table.add_column("Direction / Plane", style="cyan", ratio=2)
        net_table.add_column("Total Transferred", style="green", ratio=2)
        net_table.add_column("Current Rate", style="yellow", ratio=2)
        net_table.add_row("Inbound (Clearnet + Tor SOCKS5h)", "47.21 GB", "39.17 MB/s")
        net_table.add_row("Outbound (Seeding + v3 .onion)", "21.35 GB", "17.10 MB/s")
        net_table.add_row("XET CAS Deduplicated Savings", "19.84 GB avoided", "2.34x ratio")
        scr.query_one("#network_info").update(
            Panel(net_table, title="Network & Storage I/O", border_style="cyan")
        )
        await pilot.pause(0.25)
        _rasterize_svg_to_png(
            sys_app.export_screenshot(title="Bitonic Monitoring — System & Network Resources"),
            TUI_DIR / "monitoring-system-resources.png",
        )

    # Network Quality Screen
    net_app = _SysResApp()
    async with net_app.run_test(size=(140, 38)) as pilot:
        nscr = NetworkQualityScreen(dp)  # type: ignore[arg-type]
        await net_app.push_screen(nscr)
        await pilot.pause(0.3)
        await nscr._refresh_data(
            global_stats_override=await dp.get_global_stats(),
            torrents_data_override=await dp.list_torrents(),
        )
        await pilot.pause(0.25)
        _rasterize_svg_to_png(
            net_app.export_screenshot(title="Bitonic Monitoring — Swarm & Peer Network Quality"),
            TUI_DIR / "monitoring-network-quality.png",
        )

    # Alerts Dashboard Screen
    alert_app = _SysResApp()
    async with alert_app.run_test(size=(140, 36)) as pilot:
        ascr = AlertsDashboardScreen(dp)  # type: ignore[arg-type]
        _seed_alert_manager(ascr.alert_manager)
        await alert_app.push_screen(ascr)
        await pilot.pause(0.3)
        await ascr._refresh_data()
        await pilot.pause(0.25)
        _rasterize_svg_to_png(
            alert_app.export_screenshot(title="Bitonic Monitoring — Rule-Based Alerts Dashboard"),
            TUI_DIR / "monitoring-alerts.png",
        )

    # Global Configuration Screen
    cfg_app = _SysResApp()
    async with cfg_app.run_test(size=(140, 38)) as pilot:
        gscr = GlobalConfigMainScreen(fake_session)  # type: ignore[arg-type]
        await cfg_app.push_screen(gscr)
        await pilot.pause(0.45)
        _rasterize_svg_to_png(
            cfg_app.export_screenshot(title="Bitonic — Hierarchical Global Configuration"),
            TUI_DIR / "config-global.png",
        )

    # Navigation Menu Screen
    nav_app = _SysResApp()
    async with nav_app.run_test(size=(132, 36)) as pilot:
        nmenu = NavigationMenuScreen()
        await nav_app.push_screen(nmenu)
        await pilot.pause(0.35)
        _rasterize_svg_to_png(
            nav_app.export_screenshot(title="Bitonic — F2 Unified Screen Navigation Menu"),
            TUI_DIR / "navigation-menu.png",
        )


# ============================================================================
# 3. Rich CLI Screenshots (docs/assets/screenshots/cli/*.png)
# ============================================================================


def _render_rich_cli(renderables: list[Any], title: str, out_png: Path, width: int = 122) -> None:
    console = Console(record=True, width=width, force_terminal=True, color_system="truecolor")
    for item in renderables:
        console.print(item)
    svg = console.export_svg(title=title, theme=MONOKAI)
    _rasterize_svg_to_png(svg, out_png)


def generate_cli_screenshots() -> None:
    # 3.1 `btbt tor status` + `btbt tor onion-add`
    cmd1 = Text.from_markup(
        "[bold green]$[/bold green] [bold white]uv run btbt tor status[/bold white]"
    )
    tor_tbl = Table(box=ROUNDED, expand=True, border_style="bright_magenta")
    tor_tbl.add_column("Setting / Guardrail", style="bold cyan", ratio=2)
    tor_tbl.add_column("Active Value", style="white", ratio=3)
    tor_tbl.add_column("Security Posture", style="bold green", ratio=2)
    tor_tbl.add_row("Privacy Mode", "tor_strict", "Zero Clearnet IP / DNS Leak")
    tor_tbl.add_row("SOCKS5h Endpoint", "127.0.0.1:9050 (rdns=True)", "Remote DNS over Tor")
    tor_tbl.add_row("ControlPort (9051)", "Authenticated (SAFECOOKIE)", "Constant-Time HMAC Verified")
    tor_tbl.add_row("Circuit Isolation", "per_swarm (IsolateSOCKSAuth)", "BLAKE3 Keyed Per Info-Hash / Room")
    tor_tbl.add_row("Blocked Clearnet Vectors", "UDP Trackers, Mainline DHT, uTP, LPD, UPnP, WebRTC", "Enforced by TorAnonymityGuard")
    tor_tbl.add_row("Inbound TCP Listener", "127.0.0.1:6881 (Loopback Only)", "Reachable Exclusively via v3 .onion")
    tor_tbl.add_row("Active v3 Onion Service", f"{ONION_ADDR}:6881", "SHA3-256 Checksum Validated")

    cmd2 = Text.from_markup(
        "\n[bold green]$[/bold green] [bold white]uv run btbt tor newnym[/bold white]\n"
        "[green]✓[/green] Sent [bold]SIGNAL NEWNYM[/bold] to ControlPort 127.0.0.1:9051 and bumped "
        "[cyan]TorIsolationManager[/cyan] credential generation (epoch -> 5)."
    )
    _render_rich_cli(
        [
            cmd1,
            Panel(
                tor_tbl,
                title="[bold magenta]Tor Onion Routing & Anonymity Guard Status[/bold magenta]",
                border_style="magenta",
            ),
            cmd2,
        ],
        "btbt tor — Tor Routing, Stream Isolation & v3 Onion Services",
        CLI_DIR / "cli-tor-status.png",
    )

    # 3.2 `btbt msg room list` + `btbt msg room info`
    mcmd1 = Text.from_markup(
        "[bold green]$[/bold green] [bold white]uv run btbt msg room info room-onion-secops-01[/bold white]"
    )
    rtbl = Table(box=ROUNDED, expand=True, border_style="cyan")
    rtbl.add_column("Member", style="bold white", ratio=2)
    rtbl.add_column("RBAC Role", style="bold cyan", ratio=1)
    rtbl.add_column("Presence (Ed25519 Signed)", style="green", ratio=2)
    rtbl.add_column("Public Key Prefix", style="dim", ratio=2)
    rtbl.add_row("you (local node)", "owner", "● online", f"{SELF_PK[:24]}…")
    rtbl.add_row("alice-secops", "admin", "✎ typing…", f"{ALICE_PK[:24]}…")
    rtbl.add_row("bob-release-eng", "moderator", "● online", f"{BOB_PK[:24]}…")
    rtbl.add_row("carol-ml-research", "member", "● online", f"{CAROL_PK[:24]}…")

    header_info = Text.from_markup(
        f"[bold cyan]Room:[/bold cyan] #core-security-onion   "
        f"[bold cyan]Type:[/bold cyan] onion_hub   "
        f"[bold cyan]Sender-Key Epoch:[/bold cyan] [bold yellow]e4[/bold yellow] (O(1) forward-secret ratchet)\n"
        f"[bold magenta]Onion Hub:[/bold magenta] http://{ONION_ADDR}/v1/mailbox   "
        f"[bold green]Blind Tag:[/bold green] 8e41c9b07d2f5a16…\n"
        f"[bold]Topic:[/bold] Zero-leak Tor v3 swarm coordination, release signing & live XET sync"
    )
    mcmd2 = Text.from_markup(
        "\n[bold green]$[/bold green] [bold white]uv run btbt msg room invite room-onion-secops-01 --ttl 3600[/bold white]\n"
        f"[green]✓[/green] Signed Invite URI: [bold cyan]ccbt-room://v1/{ONION_ADDR}/room-onion-secops-01?epoch=4&sig=ed25519_7c4190e2...[/bold cyan]"
    )
    _render_rich_cli(
        [
            mcmd1,
            Panel(
                Group(header_info, Text(""), rtbl),
                title="[bold cyan]Multiuser E2EE Chatroom & Sender-Key Epoch Inspector[/bold cyan]",
                border_style="cyan",
            ),
            mcmd2,
        ],
        "btbt msg room — Multiuser E2EE Chatrooms & .onion Room Hubs",
        CLI_DIR / "cli-messenger-rooms.png",
    )

    # 3.3 `btbt xet magic` + `btbt status`
    xcmd = Text.from_markup(
        "[bold green]$[/bold green] [bold white]uv run btbt xet magic[/bold white]"
    )
    xtbl = Table(box=ROUNDED, expand=True, border_style="green")
    xtbl.add_column("Property", style="bold cyan", ratio=2)
    xtbl.add_column("Active Configuration", style="white", ratio=4)
    xtbl.add_row("Suite Identity", "xet-blake3-gearhash-lz4:v2 (64 KiB target CDC)")
    xtbl.add_row("Active Magic Mode", "custom_keyed (Private BLAKE3 Domain Keys + Permuted Gearhash Table)")
    xtbl.add_row("Profile Fingerprint", "sec-ops-keyed-9f2c (Rejects cross-swarm HF default peers)")
    xtbl.add_row("Swarm Room Isolation", "Enabled — join_swarm_room derives isolated room tag from custom magic")

    scmd = Text.from_markup(
        "\n[bold green]$[/bold green] [bold white]uv run btbt status[/bold white]"
    )
    stbl = Table(box=ROUNDED, expand=True, border_style="bright_blue")
    stbl.add_column("Swarm / Workspace", style="bold white", ratio=3)
    stbl.add_column("State", style="green", ratio=1)
    stbl.add_column("Progress", style="cyan", ratio=1)
    stbl.add_column("Down / Up", style="yellow", ratio=2)
    stbl.add_column("Transport", style="magenta", ratio=2)
    stbl.add_row("ubuntu-24.04.2-desktop-amd64.iso", "Downloading", "78.4%", "18.5 / 4.6 MB/s", "BEP 52 + uTP")
    stbl.add_row("debian-13.0-amd64-netinst.iso", "Seeding", "100.0%", "0.0 / 3.2 MB/s", "Tor v3 .onion")
    stbl.add_row("open-vision-weights-v3", "Syncing", "61.5%", "12.9 / 5.1 MB/s", "BEP XET (2.34x)")
    _render_rich_cli(
        [
            xcmd,
            Panel(xtbl, title="[bold green]Configurable XET Magic & Private Swarm Isolation[/bold green]", border_style="green"),
            scmd,
            Panel(stbl, title="[bold bright_blue]ccBitTorrent Daemon Session Summary[/bold bright_blue]", border_style="bright_blue"),
        ],
        "btbt status & btbt xet magic — CLI Session & XET Magic Overview",
        CLI_DIR / "cli-xet-magic-and-status.png",
    )


# ============================================================================
# 4. High-DPI Visual Architecture & Protocol Diagrams (docs/assets/screenshots/diagrams/*.png)
# ============================================================================

_DIAG_BASE_CSS = """
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    background: #0b1020;
    color: #e2e8f0;
    font-family: 'Segoe UI', Inter, -apple-system, BlinkMacSystemFont, sans-serif;
    overflow: hidden;
  }
  .canvas {
    width: 100%; height: 100%;
    padding: 28px 32px;
    background:
      radial-gradient(circle at 12% 10%, rgba(99,102,241,0.16), transparent 42%),
      radial-gradient(circle at 88% 85%, rgba(16,185,129,0.14), transparent 45%),
      linear-gradient(180deg, #0b1020 0%, #0f172a 100%);
    display: flex; flex-direction: column; gap: 18px;
  }
  .hdr {
    display: flex; align-items: center; justify-content: space-between;
    border-bottom: 1px solid rgba(148,163,184,0.2);
    padding-bottom: 12px;
  }
  .hdr h1 {
    font-size: 22px; font-weight: 800; letter-spacing: -0.3px;
    color: #f8fafc;
  }
  .hdr .pill {
    font-size: 12px; font-weight: 700; letter-spacing: 0.6px; text-transform: uppercase;
    padding: 5px 12px; border-radius: 999px;
    background: rgba(99,102,241,0.18); border: 1px solid rgba(129,140,248,0.45);
    color: #c7d2fe;
  }
  .layer {
    border-radius: 14px;
    padding: 14px 18px;
    background: rgba(30, 41, 59, 0.68);
    border: 1px solid rgba(148, 163, 184, 0.22);
    box-shadow: 0 8px 20px rgba(0,0,0,0.28);
  }
  .layer-title {
    font-size: 12px; font-weight: 800; text-transform: uppercase; letter-spacing: 1px;
    margin-bottom: 10px; display: flex; align-items: center; gap: 8px;
  }
  .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
  .grid-5 { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; }
  .grid-6 { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; }
  .card {
    border-radius: 10px; padding: 11px 13px;
    background: rgba(15, 23, 42, 0.82);
    border: 1px solid rgba(148, 163, 184, 0.2);
  }
  .card h3 { font-size: 14px; font-weight: 700; color: #f1f5f9; margin-bottom: 4px; }
  .card p { font-size: 12px; line-height: 1.42; color: #94a3b8; }
  .card code {
    font-family: 'Cascadia Code', Consolas, monospace;
    font-size: 11px; color: #93c5fd;
    background: rgba(30, 58, 138, 0.35); padding: 1px 5px; border-radius: 4px;
  }
  .c-indigo { border-color: rgba(129,140,248,0.5); }
  .c-indigo .layer-title, .t-indigo { color: #a5b4fc; }
  .c-emerald { border-color: rgba(52,211,153,0.48); }
  .c-emerald .layer-title, .t-emerald { color: #6ee7b7; }
  .c-fuchsia { border-color: rgba(232,121,249,0.48); }
  .c-fuchsia .layer-title, .t-fuchsia { color: #f0abfc; }
  .c-amber { border-color: rgba(251,191,36,0.48); }
  .c-amber .layer-title, .t-amber { color: #fcd34d; }
  .c-cyan { border-color: rgba(34,211,238,0.48); }
  .c-cyan .layer-title, .t-cyan { color: #67e8f9; }
  .connector {
    text-align: center; font-size: 12px; font-weight: 700; color: #818cf8;
    margin: -8px 0; letter-spacing: 0.5px;
  }
  .badge-ok {
    display: inline-block; font-size: 10.5px; font-weight: 700;
    padding: 2px 7px; border-radius: 999px;
    background: rgba(16,185,129,0.18); color: #6ee7b7; border: 1px solid rgba(52,211,153,0.4);
  }
  .badge-warn {
    display: inline-block; font-size: 10.5px; font-weight: 700;
    padding: 2px 7px; border-radius: 999px;
    background: rgba(239,68,68,0.18); color: #fca5a5; border: 1px solid rgba(248,113,113,0.4);
  }
"""


def generate_architecture_diagrams() -> None:
    # 4.1 System Architecture
    sys_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_DIAG_BASE_CSS}</style></head>
<body><div class="canvas">
  <div class="hdr">
    <h1>ccBitTorrent — Layered Async System Architecture</h1>
    <span class="pill">Asyncio · BEP 52 · BEP XET · Tor v3 · E2EE Rooms · IPFS</span>
  </div>
  <div class="layer c-indigo">
    <div class="layer-title">1 · User Interfaces & Unified Command Execution</div>
    <div class="grid-4">
      <div class="card"><h3>Bitonic TUI Dashboard</h3><p>Reactive Textual split-pane UI, live sparklines, Messenger, XET, IPFS & monitoring overlays.<br><code>ccbt/interface/</code></p></div>
      <div class="card"><h3>btbt & ccbt CLI</h3><p>Rich command-line suite for torrents, Tor circuits, multiuser rooms, XET magic & diagnostics.<br><code>ccbt/cli/</code></p></div>
      <div class="card"><h3>Executor & SessionAdapter</h3><p>Single routing layer dispatching identically across local sessions and background daemon.<br><code>ccbt/executor/</code></p></div>
      <div class="card"><h3>Daemon IPC & WebSocket</h3><p>Loopback REST + real-time event streaming with adaptive UI cache invalidation.<br><code>ccbt/daemon/</code></p></div>
    </div>
  </div>
  <div class="connector">▼ Unified Read Models (DataProvider) &amp; Typed Commands (CommandExecutor) ▼</div>
  <div class="layer c-cyan">
    <div class="layer-title">2 · Session Orchestration & Multi-Protocol Engine</div>
    <div class="grid-4">
      <div class="card"><h3>AsyncSessionManager</h3><p>Multi-swarm lifecycle, rate limiters, queue scheduling, hot-reload config & Prometheus metrics.<br><code>ccbt/session/</code></p></div>
      <div class="card"><h3>BitTorrent v1 / v2 (BEP 52)</h3><p>Pipelined peer pool, tit-for-tat unchoking, parallel <code>ut_metadata</code>, rarest-first & endgame.<br><code>ccbt/peer/ · ccbt/piece/</code></p></div>
      <div class="card"><h3>BEP XET Deduplication</h3><p>64 KiB Gearhash CDC, keyed BLAKE3 CAS, LZ4 chunks, <code>tonic?:</code> folder sync & custom magic.<br><code>ccbt/extensions/xet.py</code></p></div>
      <div class="card"><h3>IPFS & Hybrid Protocols</h3><p>Kubo RPC + embedded fallback, CIDv1 pinning, Bitswap peers & encrypted CEK blobs.<br><code>ccbt/protocols/ipfs.py</code></p></div>
    </div>
  </div>
  <div class="connector">▼ Privacy Firewalls, Authenticated Admission &amp; End-to-End Cryptography ▼</div>
  <div class="layer c-fuchsia">
    <div class="layer-title">3 · Anonymity, Security & E2EE Collaboration Plane</div>
    <div class="grid-4">
      <div class="card"><h3>TorAnonymityGuard</h3><p>Enforces <code>tor_strict</code> / <code>tor_onion_only</code>: blocks UDP, DHT, uTP, LPD, UPnP, WebRTC & SSRF.<br><code>ccbt/security/tor_guard.py</code></p></div>
      <div class="card"><h3>Tor Dialer & ControlPort</h3><p>SOCKS5h <code>rdns=True</code>, BLAKE3 <code>IsolateSOCKSAuth</code> per swarm/room & v3 <code>ADD_ONION</code> seeding.<br><code>ccbt/proxy/</code></p></div>
      <div class="card"><h3>Multiuser E2EE Rooms</h3><p>Signed <code>RoomGenesis</code>, O(1) Sender-Key ratchet, RBAC, kick/ban epoch rotation & <code>OnionRoomHub</code>.<br><code>ccbt/messenger/</code></p></div>
      <div class="card"><h3>Authenticated Swarms</h3><p>TLS certificate-bound proofs (<code>spki_sha256</code>), Ed25519 trust stores, revocation & LTEP gates.<br><code>ccbt/security/</code></p></div>
    </div>
  </div>
  <div class="connector">▼ Zero-Copy Buffers, Async Ring Staging &amp; Cryptographic Verification ▼</div>
  <div class="layer c-emerald">
    <div class="layer-title">4 · High-Throughput Storage & Verification Engine</div>
    <div class="grid-3">
      <div class="card"><h3>Disk I/O & Write Batching</h3><p>Preallocation, ring-buffer staging, memory-mapped files (<code>mmap</code>) & configurable direct I/O.<br><code>ccbt/storage/disk_io.py</code></p></div>
      <div class="card"><h3>Parallel Hash Verifiers</h3><p>Multi-threaded SHA-1 (v1), SHA-256 Merkle trees (BEP 52 v2) & keyed BLAKE3 (BEP XET).<br><code>ccbt/piece/</code></p></div>
      <div class="card"><h3>Resumable Checkpoints & SQLite</h3><p>Fast crash-safe piece bitfields, per-torrent overrides & AES-GCM encrypted message store.<br><code>ccbt/storage/ · store.py</code></p></div>
    </div>
  </div>
</div></body></html>"""
    _rasterize_html(sys_html, DIAG_DIR / "system-architecture.png", 1280, 900)

    # 4.2 End-to-End Download & Verification Pipeline
    dl_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_DIAG_BASE_CSS}
    .step-num {{
      display:inline-flex; width:24px; height:24px; border-radius:50%;
      background:#4f46e5; color:#fff; font-weight:800; font-size:12px;
      align-items:center; justify-content:center; margin-right:6px;
    }}
    </style></head>
<body><div class="canvas">
  <div class="hdr">
    <h1>Async Swarm Discovery, Pipelined Transfer & Verification Flow</h1>
    <span class="pill">Magnet · .torrent · tonic?: · .onion</span>
  </div>
  <div class="layer c-indigo">
    <div class="layer-title">Stage 1–3 · Ingestion, Guarded Discovery & Parallel Metadata</div>
    <div class="grid-3">
      <div class="card"><h3><span class="step-num">1</span>Source Ingestion</h3><p>Parses v1/v2 <code>.torrent</code>, BEP 9/53 <code>magnet:?</code>, <code>tonic?:</code> XET workspace link, or <code>ipfs://</code> CID with file-selection priorities.</p></div>
      <div class="card"><h3><span class="step-num">2</span>Peer & CAS Discovery</h3><p>Concurrent HTTPS/UDP/<code>.onion</code> tracker announces, Kademlia DHT iterative lookups, and BEP 11 PEX (including 34-byte <code>added.onion</code>).</p></div>
      <div class="card"><h3><span class="step-num">3</span>Handshake & Metadata</h3><p>BitTorrent + BEP 10 LTEP negotiation, TLS/Authenticated Swarm admission check, and parallel multi-peer <code>ut_metadata</code> fetch.</p></div>
    </div>
  </div>
  <div class="connector">▼ Validated Peer Pool (Clearnet TCP/uTP or Isolated Tor SOCKS5h Stream) ▼</div>
  <div class="layer c-cyan">
    <div class="layer-title">Stage 4–6 · Piece Scheduling, Deep Request Pipelining & Storage Commit</div>
    <div class="grid-3">
      <div class="card"><h3><span class="step-num">4</span>Intelligent Piece Strategy</h3><p>Selects pieces via <b>Rarest-First</b>, <b>Sequential / Streaming</b>, or <b>Endgame</b> duplicate block scheduling; deduplicates matching XET chunks via local CAS.</p></div>
      <div class="card"><h3><span class="step-num">5</span>Pipelined Peer Transfer</h3><p>Maintains 16–64 in-flight 16 KiB block requests per peer with adaptive tit-for-tat unchoking and ML/token-bucket bandwidth shaping.</p></div>
      <div class="card"><h3><span class="step-num">6</span>Verify, Flush & Seed</h3><p>Verifies SHA-1 / SHA-256 Merkle / BLAKE3 hashes in worker pool, batches writes to disk, updates checkpoint, and broadcasts <code>HAVE</code> to swarm.</p></div>
    </div>
  </div>
</div></body></html>"""
    _rasterize_html(dl_html, DIAG_DIR / "download-pipeline.png", 1240, 540)

    # 4.3 Tor Anonymity & Stream Isolation Architecture
    tor_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_DIAG_BASE_CSS}</style></head>
<body><div class="canvas">
  <div class="hdr">
    <h1>Tor Onion Routing, Zero-Leak Guard & v3 Hidden Service Architecture</h1>
    <span class="pill">tor_strict · IsolateSOCKSAuth · rend-spec-v3</span>
  </div>
  <div class="grid-3" style="flex:1;">
    <div class="layer c-amber" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">1 · TorAnonymityGuard Firewall</div>
      <div class="card"><h3>Blocked Clearnet Leak Vectors</h3>
        <p><span class="badge-warn">BLOCKED</span> UDP Trackers (BEP 15)<br>
           <span class="badge-warn">BLOCKED</span> Mainline Kademlia DHT<br>
           <span class="badge-warn">BLOCKED</span> uTP / Local Peer Discovery<br>
           <span class="badge-warn">BLOCKED</span> UPnP / NAT-PMP / WebRTC<br>
           <span class="badge-warn">BLOCKED</span> Loopback &amp; Link-Local SSRF</p>
      </div>
      <div class="card"><h3>Tracker &amp; PEX Sanitization</h3>
        <p>Forces <code>ip=0.0.0.0</code> or <code>.onion</code> hostname in HTTP(S) announces, strips custom <code>User-Agent</code>, and isolates clearnet vs 34-byte <code>added.onion</code> PEX payloads.</p>
      </div>
    </div>
    <div class="layer c-fuchsia" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">2 · TorIsolationManager &amp; SOCKS5h</div>
      <div class="card"><h3>Cryptographic Stream Isolation</h3>
        <p>Derives deterministic BLAKE3 <code>IsolateSOCKSAuth</code> credentials per swarm <code>info_hash</code> and per chatroom <code>room_id</code> so Tor builds independent circuits.</p>
      </div>
      <div class="card"><h3>Remote DNS &amp; Circuit Rotation</h3>
        <p>All outbound peer, tracker, and relay connections dial via <code>open_proxied_stream(rdns=True)</code>. Calling <code>btbt tor newnym</code> sends <code>SIGNAL NEWNYM</code> + increments epoch counter.</p>
      </div>
    </div>
    <div class="layer c-emerald" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">3 · ControlPort &amp; v3 .onion Services</div>
      <div class="card"><h3>Constant-Time ControlPort Auth</h3>
        <p>Async client negotiates <code>PROTOCOLINFO 1</code> with HMAC-SHA256 <code>SAFECOOKIE</code>, <code>COOKIE</code>, or <code>HASHEDPASSWORD</code> verification.</p>
      </div>
      <div class="card"><h3>Anonymous Seeding &amp; OnionRoomHub</h3>
        <p>Binds TCP strictly to <code>127.0.0.1</code> and provisions ephemeral or persistent Ed25519 v3 <code>.onion</code> services via <code>ADD_ONION</code> for zero-IP seeding and self-hosted chatroom hubs.</p>
      </div>
    </div>
  </div>
</div></body></html>"""
    _rasterize_html(tor_html, DIAG_DIR / "tor-onion-architecture.png", 1280, 560)

    # 4.4 Multiuser E2EE Chatrooms & Sender-Key Ratchet Schematic
    msg_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_DIAG_BASE_CSS}</style></head>
<body><div class="canvas">
  <div class="hdr">
    <h1>Multiuser E2EE Chatrooms, Sender-Key Ratchet & Blind .onion Hub</h1>
    <span class="pill">RoomGenesis · O(1) Forward Secrecy · Post-Compromise Rotation</span>
  </div>
  <div class="layer c-indigo">
    <div class="layer-title">Cryptographic Room Lifecycle &amp; Causal Membership DAG</div>
    <div class="grid-4">
      <div class="card"><h3>Signed RoomGenesis</h3><p>Owner signs immutable <code>RoomGenesis</code> + issues verifiable <code>ccbt-room://</code> invites or deterministic XET-magic-isolated Swarm Rooms.</p></div>
      <div class="card"><h3>Causal RBAC Governance</h3><p><code>owner &gt; admin &gt; moderator &gt; member &gt; readonly</code>; every role/topic/kick event references causal DAG <code>parents</code>.</p></div>
      <div class="card"><h3>O(1) SenderKeyRatchetState</h3><p>Each member advances an unbounded BLAKE3/XChaCha20 chain, immediately erasing consumed step keys (+512 skipped-key window).</p></div>
      <div class="card"><h3>Kick/Ban Epoch Rotation</h3><p>Removing a member increments <code>epoch</code>, distributes fresh Sender Keys to survivors, and rotates <code>derive_blind_room_tag</code>.</p></div>
    </div>
  </div>
  <div class="connector">▼ SecureEnvelopeV2 (Signed Ed25519 + Epoch/Parents AAD + Blind Mailbox Routing) ▼</div>
  <div class="layer c-emerald">
    <div class="layer-title">Multi-Transport Delivery, Rich Collaboration &amp; Anti-Entropy Sync</div>
    <div class="grid-4">
      <div class="card"><h3>Self-Hosted OnionRoomHub</h3><p>Zero-trust Tor hidden service mailbox (<code>/v1/mailbox/{{blind_tag}}</code>) storing only opaque ciphertext envelopes.</p></div>
      <div class="card"><h3>Blind Relay &amp; BEP 10 Direct</h3><p>Supports Relay-Only IP-hidden mode, BEP 44 offline inbox pointers, and low-latency direct BEP 10 peer streams.</p></div>
      <div class="card"><h3>Rich E2EE Primitives</h3><p>Threaded replies, edits, cryptographic redactions, emoji reactions, pins, and signed ephemeral <code>online</code> / <code>typing</code> presence.</p></div>
      <div class="card"><h3>CEK Files &amp; Live XET Sync</h3><p>Per-file Content Encryption Keys over IPFS/CAS plus real-time workspace chunk notifications and <code>MSG_SYNC_REQ</code> DAG healing.</p></div>
    </div>
  </div>
</div></body></html>"""
    _rasterize_html(msg_html, DIAG_DIR / "messenger-e2ee-rooms.png", 1280, 560)

    # 4.5 IPFS Integration Architecture
    ipfs_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_DIAG_BASE_CSS}</style></head>
<body><div class="canvas">
  <div class="hdr">
    <h1>IPFS Protocol Integration & Embedded Content-Addressed Fallback</h1>
    <span class="pill">CIDv1 · Kubo HTTP RPC · Gateway &amp; Local Store Fallback</span>
  </div>
  <div class="grid-3" style="flex:1;">
    <div class="layer c-indigo" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">Session &amp; Protocol Manager</div>
      <div class="card"><h3>AsyncSessionManager</h3><p>Registers <code>IPFSProtocol</code> alongside <code>BitTorrentProtocol</code> and <code>XetProtocol</code> with non-blocking startup and graceful degradation.</p></div>
      <div class="card"><h3>Unified Ingress</h3><p>Accepts <code>ipfs://&lt;cid&gt;</code> in Bitonic Quick Add, <code>btbt ipfs</code> CLI, Torrent-to-IPFS conversion, and Messenger CEK attachments.</p></div>
    </div>
    <div class="layer c-cyan" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">IPFSProtocol Core Subsystems</div>
      <div class="card"><h3>Async RPC &amp; Pinning Manager</h3><p>Executes <code>add</code>, <code>cat</code>, <code>pin/add</code>, <code>pin/rm</code>, <code>dht/findprovs</code>, and pubsub messaging with connection pooling &amp; TTL stats cache.</p></div>
      <div class="card"><h3>Local CIDv1 Fallback Store</h3><p>Computes deterministic SHA-256 raw CIDv1 blocks locally when an external Kubo daemon is offline.</p></div>
    </div>
    <div class="layer c-emerald" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">External Network &amp; Gateways</div>
      <div class="card"><h3>Kubo Node (libp2p / Bitswap)</h3><p>Full DHT provider discovery, multiaddr peer swarm connections, and persistent blockstore garbage-collection protection.</p></div>
      <div class="card"><h3>HTTPS Gateway Fallback</h3><p>Transparently retrieves immutable CIDs from configured gateways (<code>ipfs.io</code>, <code>dweb.link</code>) when direct RPC is unreachable.</p></div>
    </div>
  </div>
</div></body></html>"""
    _rasterize_html(ipfs_html, DIAG_DIR / "ipfs-integration.png", 1260, 520)

    # 4.6 Bitonic TUI Reactive Component & IPC Architecture
    tui_arch_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_DIAG_BASE_CSS}</style></head>
<body><div class="canvas">
  <div class="hdr">
    <h1>Bitonic Dashboard — Split-Pane Widget Hierarchy & Reactive IPC Flow</h1>
    <span class="pill">Textual 8 · Single DataProvider · WebSocket Event Bridge</span>
  </div>
  <div class="grid-3" style="flex:1;">
    <div class="layer c-indigo" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">Top Half · Always-Visible Telemetry</div>
      <div class="card"><h3>GraphsSectionContainer</h3><p>Global KPI summary cards, real-time upload/download sparklines, and graph tabs (Global, Network, Disk I/O, System, Security, DHT).</p></div>
      <div class="card"><h3>Overview &amp; CustomFooter</h3><p>Compose-time reactive footer bar displaying live session rates and concise 80x24-safe primary keybindings (<code>F2</code> full menu).</p></div>
    </div>
    <div class="layer c-cyan" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">Bottom Half · MainTabsContainer</div>
      <div class="card"><h3>Workflow Pane (Left · 2fr)</h3><p><b>File Browser</b> &amp; <b>Torrent Controls</b> synchronized with the active torrent selection across panes.</p></div>
      <div class="card"><h3>Insight Pane (Right · 1fr)</h3><p><b>Torrents</b> · <b>Per-Torrent</b> · <b>Per-Peer</b> · <b>XET</b> · <b>IPFS</b> · <b>Messenger</b> · <b>Preferences</b> + Modal Monitoring/Config Overlays.</p></div>
    </div>
    <div class="layer c-emerald" style="display:flex;flex-direction:column;gap:10px;">
      <div class="layer-title">Unified Daemon State &amp; Execution</div>
      <div class="card"><h3>Read Path (DataProvider)</h3><p>Single shared TTL-cached <code>DaemonDataProvider</code> fed by WebSocket events + adaptive HTTP fallback polling.</p></div>
      <div class="card"><h3>Write Path (CommandExecutor)</h3><p>Dispatches typed actions (<code>tor.*</code>, <code>msg.*</code>, <code>xet.*</code>, <code>ipfs.*</code>, <code>torrent.*</code>) over IPC to <code>AsyncSessionManager</code>.</p></div>
    </div>
  </div>
</div></body></html>"""
    _rasterize_html(tui_arch_html, DIAG_DIR / "bitonic-ui-architecture.png", 1260, 520)


async def main() -> None:
    import sys

    tui_only = "--tui-only" in sys.argv
    if not tui_only:
        print("1/4 Generating brand icons (logo.png & favicon.ico)...")
        generate_brand_icons()
    print("2/4 Capturing headless Bitonic TUI screenshots...")
    await generate_tui_screenshots()
    if not tui_only:
        print("3/4 Capturing Rich btbt CLI screenshots...")
        generate_cli_screenshots()
        print("4/4 Rendering high-DPI visual architecture & protocol schematics...")
        generate_architecture_diagrams()
    generated = sorted(ASSETS_DIR.rglob("*.*"))
    print(f"Done! Generated {len(generated)} documentation assets under {ASSETS_DIR}:")
    for p in generated:
        print(f"  - {p.relative_to(REPO_ROOT)} ({p.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    asyncio.run(main())
