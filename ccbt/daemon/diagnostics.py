"""Read-only daemon diagnostics collection.

Single source of truth for peer/speed diagnosis: the ``btbt diagnose``
CLI and the TUI Peer Diagnostics view both render the dict produced
here, so they can never disagree. No engine state is mutated.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import Any, Optional


def _daemon_state_dir() -> Path:
    """Resolve daemon state directory consistently with DaemonManager."""
    with contextlib.suppress(Exception):
        from ccbt.daemon.daemon_manager import DaemonManager

        return DaemonManager().state_dir
    return Path.home() / ".ccbt" / "daemon"


def _to_plain(value: Any) -> Any:
    """Convert pydantic models / nested structures to plain data."""
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if isinstance(value, dict):
        return {k: _to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain(v) for v in value]
    if isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "__dict__"):
        return {
            k: _to_plain(v) for k, v in vars(value).items() if not k.startswith("_")
        }
    return str(value)


async def _safe(coro_factory: Any) -> Any:
    """Run an IPC call, capturing failures as {"error": ...} sections."""
    try:
        return _to_plain(await coro_factory())
    except Exception as exc:  # diagnostics must never crash on one section
        return {"error": f"{type(exc).__name__}: {exc}"}


def daemon_log_tail(lines: int = 20) -> list[str]:
    """Return the last ``lines`` of the daemon startup log by seeking from EOF."""
    if lines <= 0:
        return []
    state_dir = _daemon_state_dir()
    candidates = [
        state_dir / "daemon_startup.log",
        state_dir / "debug.log",
        Path.home() / ".ccbt" / "daemon" / "daemon_startup.log",
        Path.home() / ".ccbt" / "daemon" / "debug.log",
    ]
    seen: set[Path] = set()
    window_bytes = max(65536, lines * 512)
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        with contextlib.suppress(OSError):
            if path.exists():
                size = path.stat().st_size
                with open(path, "rb") as fh:
                    if size > window_bytes:
                        fh.seek(size - window_bytes)
                    raw = fh.read()
                text = raw.decode("utf-8", errors="replace")
                all_lines = text.splitlines()
                if size > window_bytes and len(all_lines) > 1:
                    all_lines = all_lines[1:]
                return all_lines[-lines:]
    return []


def daemon_heartbeat() -> dict[str, Any]:
    """Read the daemon heartbeat file (pid + last-write epoch).

    Lets diagnose distinguish "daemon died at T" (heartbeat file stale,
    IPC unreachable) from a live-but-slow daemon.
    """
    state_dir = _daemon_state_dir()
    path = state_dir / "daemon.heartbeat"
    if not path.exists():
        path = Path.home() / ".ccbt" / "daemon" / "daemon.heartbeat"
    try:
        text = path.read_text(encoding="utf-8").strip()
        pid_s, ts_s = text.split()
        age = max(0.0, time.time() - float(ts_s))
        return {
            "pid": int(pid_s),
            "last_beat_epoch": float(ts_s),
            "age_seconds": round(age, 1),
            "alive_recently": age < 45.0,
        }
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


async def collect_diagnostics(
    client: Any,
    info_hash: Optional[str] = None,
    *,
    log_lines: int = 20,
) -> dict[str, Any]:
    """Collect daemon-true diagnostics via an IPCClient-like object.

    Args:
        client: Object with IPCClient's read methods (get_status,
            list_torrents, get_torrent_status, get_peers_for_torrent /
            get_torrent_peers, get_torrent_trackers,
            get_torrent_dht_metrics, get_torrent_peer_quality,
            get_aggressive_discovery_status, get_nat_status,
            get_rate_samples).
        info_hash: Restrict per-torrent detail to this torrent; when
            None, every torrent is diagnosed.
        log_lines: Number of daemon log lines to include.

    Returns:
        Plain-data dict with daemon/nat/rates/log sections and one
        entry per torrent.
    """
    daemon_res, nat_res, rates_res = await asyncio.gather(
        _safe(client.get_status),
        _safe(client.get_nat_status),
        _safe(lambda: client.get_rate_samples(seconds=120)),
    )
    report: dict[str, Any] = {
        "daemon_heartbeat": daemon_heartbeat(),
        "daemon": daemon_res,
        "nat": nat_res,
        "rates": rates_res,
        "daemon_log_tail": daemon_log_tail(log_lines),
        "torrents": [],
    }

    if info_hash:
        torrents = [await _safe(lambda: client.get_torrent_status(info_hash))]
        torrents = [t for t in torrents if t and "error" not in t]
        hashes = [info_hash]
    else:
        listed = await _safe(client.list_torrents)
        torrents = listed if isinstance(listed, list) else []
        hashes = [
            str(t.get("info_hash") or t.get("info_hash_hex") or "")
            for t in torrents
            if isinstance(t, dict)
        ]

    peers_getter = getattr(client, "get_peers_for_torrent", None) or getattr(
        client, "get_torrent_peers", None
    )

    sem = asyncio.Semaphore(4)

    async def _collect_one(torrent: Any, ih: str) -> dict[str, Any]:
        entry: dict[str, Any] = {"torrent": torrent}
        if not ih:
            return entry
        async with sem:
            tasks: dict[str, Any] = {}
            if peers_getter is not None:
                tasks["peers"] = _safe(lambda ih=ih: peers_getter(ih))
            if hasattr(client, "get_torrent_trackers"):
                tasks["trackers"] = _safe(lambda ih=ih: client.get_torrent_trackers(ih))
            if hasattr(client, "get_torrent_dht_metrics"):
                tasks["dht"] = _safe(lambda ih=ih: client.get_torrent_dht_metrics(ih))
            if hasattr(client, "get_torrent_peer_quality"):
                tasks["peer_quality"] = _safe(
                    lambda ih=ih: client.get_torrent_peer_quality(ih)
                )
            if hasattr(client, "get_aggressive_discovery_status"):
                tasks["aggressive_discovery"] = _safe(
                    lambda ih=ih: client.get_aggressive_discovery_status(ih)
                )
            if tasks:
                keys = list(tasks.keys())
                values = await asyncio.gather(*(tasks[k] for k in keys))
                entry.update(dict(zip(keys, values)))
        return entry

    if torrents:
        report["torrents"] = list(
            await asyncio.gather(
                *(_collect_one(t, ih) for t, ih in zip(torrents, hashes))
            )
        )
    report["verdicts"] = diagnose_bottlenecks(report)
    return report


def _peer_key(p: dict[str, Any]) -> str:
    return str(
        p.get("peer_key")
        or p.get("peer_id")
        or f"{p.get('ip', '?')}:{p.get('port', '?')}"
    )


def _is_choked(p: dict[str, Any]) -> bool:
    return bool(
        p.get("is_choked")
        or p.get("remote_choked")
        or p.get("choked")
        or p.get("peer_choking")
    )


def summarize_torrent(entry: dict[str, Any]) -> dict[str, Any]:
    """Extract the headline peer counts from one diagnostics torrent entry.

    When the daemon's aggregate productive/requestable counters read 0
    but peer rows show byte flow, computed-from-rows values are exposed
    alongside (suffixed ``_from_rows``) so the lie is visible rather
    than silently believed.
    """
    torrent = entry.get("torrent") or {}
    peers = entry.get("peers") or {}
    peer_rows = peers.get("peers", peers) if isinstance(peers, dict) else peers
    if not isinstance(peer_rows, list):
        peer_rows = []
    peer_rows = [p for p in peer_rows if isinstance(p, dict)]
    choked = sum(1 for p in peer_rows if _is_choked(p))
    productive_from_rows = sum(
        1 for p in peer_rows if float(p.get("download_rate", 0) or 0) > 0
    )
    requestable_from_rows = sum(1 for p in peer_rows if not _is_choked(p))
    dht = entry.get("dht") or {}
    return {
        "name": torrent.get("name", "?"),
        "info_hash": torrent.get("info_hash", ""),
        "status": torrent.get("status", "?"),
        "connected_peers": torrent.get(
            "connected_peers", torrent.get("num_peers", len(peer_rows))
        ),
        "active_peers": torrent.get("active_peers"),
        "productive_peers": torrent.get("productive_peers"),
        "requestable_peers": torrent.get("requestable_peers"),
        "productive_peers_from_rows": productive_from_rows,
        "requestable_peers_from_rows": requestable_from_rows,
        "seeds_connected": torrent.get("seeds_connected", torrent.get("num_seeds")),
        "peer_rows": len(peer_rows),
        "choked_peers": choked,
        "total_size": torrent.get("total_size"),
        "downloaded": torrent.get("downloaded"),
        "left": torrent.get("left"),
        "pieces_completed": torrent.get("pieces_completed"),
        "pieces_total": torrent.get("pieces_total"),
        "download_rate": torrent.get("download_rate"),
        "upload_rate": torrent.get("upload_rate"),
        "peers_detail": [
            {
                "peer_key": _peer_key(p),
                "choked": _is_choked(p),
                "download_rate": p.get("download_rate"),
                "upload_rate": p.get("upload_rate"),
                "client": p.get("client"),
            }
            for p in peer_rows[:50]
        ],
        "dht_last_bootstrap_failure_reason": dht.get(
            "last_bootstrap_failure_reason", ""
        ),
        "dht_bootstrap_zero_nodes_last_reason": dht.get(
            "bootstrap_zero_nodes_last_reason", ""
        ),
        "dht_routing_table_size": dht.get("routing_table_size"),
        "dht_bound_port": dht.get("bound_port", dht.get("listen_port")),
    }


def diagnose_bottlenecks(report: dict[str, Any]) -> list[dict[str, str]]:
    """Derive structured root-cause bottleneck verdicts from a diagnostics report."""
    verdicts: list[dict[str, str]] = []
    daemon = report.get("daemon") or {}
    hb = report.get("daemon_heartbeat") or {}
    nat = report.get("nat") or {}

    if isinstance(daemon, dict) and "error" in daemon:
        alive_recent = bool(hb.get("alive_recently")) if isinstance(hb, dict) else False
        verdicts.append(
            {
                "severity": "critical",
                "code": "daemon_ipc_stalled" if alive_recent else "daemon_unreachable",
                "scope": "daemon",
                "summary": (
                    "Daemon heartbeat is fresh but IPC timed out/failed."
                    if alive_recent
                    else f"Daemon IPC unreachable ({daemon.get('error')})."
                ),
                "suggestion": (
                    "Event loop or session lock may be saturated; inspect daemon_startup.log."
                    if alive_recent
                    else "Start the daemon with 'btbt daemon start' and verify 'btbt daemon status'."
                ),
            }
        )
        return verdicts

    inbound_reachable = False
    if isinstance(nat, dict) and "error" not in nat:
        inbound_reachable = bool(nat.get("mapped_port") or nat.get("mappings"))

    for entry in report.get("torrents", []):
        if not isinstance(entry, dict):
            continue
        s = summarize_torrent(entry)
        t_name = str(s.get("name") or s.get("info_hash") or "torrent")
        status = str(s.get("status") or "").lower()
        connected = int(s.get("connected_peers") or 0)
        req_peers = int(
            s.get("requestable_peers")
            if s.get("requestable_peers") is not None
            else (s.get("requestable_peers_from_rows") or 0)
        )
        down_rate = float(s.get("download_rate") or 0.0)
        is_private = bool((entry.get("torrent") or {}).get("is_private", False))

        trackers_obj = entry.get("trackers") or {}
        trows = (
            trackers_obj.get("trackers", trackers_obj)
            if isinstance(trackers_obj, dict)
            else trackers_obj
        )
        if isinstance(trows, list) and trows:
            statuses = [str(t.get("status", "")) for t in trows if isinstance(t, dict)]
            if statuses and all(st in ("error", "backoff") for st in statuses):
                verdicts.append(
                    {
                        "severity": "warning",
                        "code": "all_trackers_failing",
                        "scope": t_name,
                        "summary": f"All {len(statuses)} tracker(s) are in error/backoff.",
                        "suggestion": "Check outbound UDP/DNS firewall rules or run 'btbt force-announce'.",
                    }
                )

        dht = entry.get("dht") or {}
        if (
            not is_private
            and isinstance(dht, dict)
            and "error" not in dht
            and dht.get("routing_table_size") == 0
            and status in ("downloading", "starting", "metadata")
        ):
            verdicts.append(
                {
                    "severity": "warning",
                    "code": "dht_bootstrap_empty",
                    "scope": t_name,
                    "summary": "DHT routing table has 0 nodes.",
                    "suggestion": (
                        f"Verify outbound UDP on port {s.get('dht_bound_port') or 64120} "
                        "is not blocked by firewall/ISP."
                    ),
                }
            )

        if status in ("downloading", "starting"):
            if connected == 0:
                verdicts.append(
                    {
                        "severity": "critical",
                        "code": "no_connected_peers",
                        "scope": t_name,
                        "summary": "0 connected peers during active download.",
                        "suggestion": "Check tracker/DHT health and inbound port forwarding.",
                    }
                )
            elif req_peers == 0 and int(s.get("choked_peers") or 0) > 0:
                verdicts.append(
                    {
                        "severity": "warning",
                        "code": "swarm_choked",
                        "scope": t_name,
                        "summary": (
                            f"All {connected} connected peer(s) are choking us "
                            "(0 requestable peers)."
                        ),
                        "suggestion": (
                            "Waiting for remote unchoke or fresh peer discovery; "
                            "enabling UPnP/NAT-PMP improves peer diversity."
                        ),
                    }
                )
            elif not inbound_reachable and connected <= 2 and down_rate < 65536:
                verdicts.append(
                    {
                        "severity": "warning",
                        "code": "inbound_nat_closed_sparse_swarm",
                        "scope": t_name,
                        "summary": (
                            f"Outbound-only NAT with sparse swarm ({connected} peer(s))."
                        ),
                        "suggestion": (
                            "Enable UPnP/NAT-PMP or forward TCP/UDP peer listen port "
                            "so firewalled peers can connect."
                        ),
                    }
                )
            elif down_rate >= 65536:
                verdicts.append(
                    {
                        "severity": "ok",
                        "code": "healthy_download",
                        "scope": t_name,
                        "summary": (
                            f"Healthy transfer ({down_rate / 1024:.1f} KiB/s across "
                            f"{req_peers}/{connected} requestable peers)."
                        ),
                        "suggestion": "No action needed.",
                    }
                )

    return verdicts
