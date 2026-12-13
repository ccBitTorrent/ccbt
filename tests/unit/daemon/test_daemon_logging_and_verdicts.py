"""Unit tests for fast Windows liveness check, Rich log bracket escaping, and diagnostics verdicts."""

from __future__ import annotations

import io
import logging
import os
import re
import subprocess
from pathlib import Path

import pytest
from rich.console import Console

import ccbt.daemon.daemon_manager as dm
import ccbt.daemon.diagnostics as diag_mod
from ccbt.daemon.diagnostics import daemon_log_tail, diagnose_bottlenecks
from ccbt.utils.rich_logging import CorrelationRichHandler

pytestmark = [pytest.mark.unit]


# ---------------------------------------------------------------------------
# 1. Fast Process Liveness Without Spawning tasklist.exe
# ---------------------------------------------------------------------------


def test_is_process_alive_never_spawns_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """is_process_alive must detect live & dead PIDs in-process without calling subprocess.run."""

    def _forbid_subprocess(*args, **kwargs):
        raise AssertionError("is_process_alive must not spawn a subprocess!")

    monkeypatch.setattr(subprocess, "run", _forbid_subprocess)

    assert dm.is_process_alive(os.getpid()) is True
    assert dm.is_process_alive(0) is False
    assert dm.is_process_alive(-5) is False
    # Extremely high unused PID
    assert dm.is_process_alive(999_999_999) is False


# ---------------------------------------------------------------------------
# 2. CorrelationRichHandler Bracket Escaping & Record Non-Mutation
# ---------------------------------------------------------------------------


class _CaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def test_correlation_rich_handler_escapes_brackets_and_preserves_record(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Bracketed log payloads must never trigger Rich MarkupError or leak [#color] tags to file handlers."""
    buf = io.StringIO()
    console = Console(
        file=buf, force_terminal=True, color_system="truecolor", width=160
    )
    rich_handler = CorrelationRichHandler(
        console=console,
        show_time=False,
        show_path=False,
        markup=True,
    )
    downstream = _CaptureHandler()

    logger = logging.getLogger("ccbt.test.rich_bracket_safety")
    logger.handlers.clear()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(rich_handler)
    logger.addHandler(downstream)

    try:
        # Previously caused MarkupError because [/invalid] or [1/3] was parsed as Rich closing tag!
        logger.info(
            "Starting torrent [ubuntu-24.04] peers=%s progress=[1/3] tag=[/invalid]",
            ["1.2.3.4:6881", "5.6.7.8:6881"],
        )
    finally:
        logger.handlers.clear()

    captured = capsys.readouterr()
    assert "Logging error" not in captured.err

    rendered = re.sub(r"\x1b\[[0-9;]*m", "", buf.getvalue())
    assert "[ubuntu-24.04]" in rendered
    assert "[1/3]" in rendered
    assert "[/invalid]" in rendered

    # Downstream handler must receive clean unmutated text with zero Rich markup hex tags
    assert len(downstream.messages) == 1
    assert "[#" not in downstream.messages[0]
    assert "[ubuntu-24.04]" in downstream.messages[0]


# ---------------------------------------------------------------------------
# 3. Diagnostics Bottleneck Verdicts & EOF-Seeking Log Tail
# ---------------------------------------------------------------------------


def test_diagnose_bottlenecks_identifies_root_causes() -> None:
    """diagnose_bottlenecks emits accurate codes across stalled IPC, tracker/DHT failure, choked swarm & healthy transfer."""
    # 1. Fresh heartbeat + IPC error -> daemon_ipc_stalled
    v_stalled = diagnose_bottlenecks(
        {
            "daemon": {"error": "TimeoutError: IPC timed out"},
            "daemon_heartbeat": {"alive_recently": True},
        }
    )
    assert [v["code"] for v in v_stalled] == ["daemon_ipc_stalled"]

    # 2. Dead heartbeat + IPC error -> daemon_unreachable
    v_dead = diagnose_bottlenecks(
        {
            "daemon": {"error": "ConnectionRefusedError"},
            "daemon_heartbeat": {"alive_recently": False},
        }
    )
    assert [v["code"] for v in v_dead] == ["daemon_unreachable"]

    # 3. Downloading torrent with failing trackers, 0-node DHT, and 100% choked peers
    v_choked = diagnose_bottlenecks(
        {
            "daemon": {"pid": 1234, "status": "running"},
            "nat": {"enabled": False, "mappings": []},
            "torrents": [
                {
                    "torrent": {
                        "name": "debian.iso",
                        "info_hash": "a" * 40,
                        "status": "downloading",
                        "connected_peers": 3,
                        "requestable_peers": 0,
                        "download_rate": 0.0,
                        "is_private": False,
                    },
                    "peers": {
                        "peers": [
                            {"peer_key": "1.1.1.1:6881", "is_choked": True},
                            {"peer_key": "2.2.2.2:6881", "is_choked": True},
                            {"peer_key": "3.3.3.3:6881", "is_choked": True},
                        ]
                    },
                    "trackers": {
                        "trackers": [
                            {"url": "udp://t1:80", "status": "error"},
                            {"url": "udp://t2:80", "status": "backoff"},
                        ]
                    },
                    "dht": {"routing_table_size": 0, "bound_port": 64120},
                }
            ],
        }
    )
    codes = {v["code"] for v in v_choked}
    assert codes == {"all_trackers_failing", "dht_bootstrap_empty", "swarm_choked"}

    # 4. Healthy high-rate download
    v_healthy = diagnose_bottlenecks(
        {
            "daemon": {"pid": 1234, "status": "running"},
            "nat": {"mapped_port": 6881},
            "torrents": [
                {
                    "torrent": {
                        "name": "ubuntu.iso",
                        "info_hash": "b" * 40,
                        "status": "downloading",
                        "connected_peers": 8,
                        "requestable_peers": 6,
                        "download_rate": 512_000.0,
                        "is_private": False,
                    },
                    "peers": {
                        "peers": [{"peer_key": "9.9.9.9:6881", "is_choked": False}]
                    },
                    "trackers": {"trackers": [{"url": "udp://t1:80", "status": "ok"}]},
                    "dht": {"routing_table_size": 140},
                }
            ],
        }
    )
    assert [v["code"] for v in v_healthy] == ["healthy_download"]


def test_daemon_log_tail_seeks_from_eof_on_large_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """daemon_log_tail reads only the tail chunk of large multi-hundred-KiB log files accurately."""
    state_dir = tmp_path / "daemon_state"
    state_dir.mkdir(parents=True)
    big_log = state_dir / "daemon_startup.log"

    lines = [
        f"2026-12-12 12:00:00 INFO line-{i:05d} " + ("x" * 80) for i in range(3000)
    ]
    big_log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert big_log.stat().st_size > 250_000

    monkeypatch.setattr(diag_mod, "_daemon_state_dir", lambda: state_dir)
    tail = daemon_log_tail(lines=5)
    assert tail == lines[-5:]
