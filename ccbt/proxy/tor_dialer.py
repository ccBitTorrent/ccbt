"""SOCKS5h / HTTP Proxy Stream Dialer & Tor ``IsolateSOCKSAuth`` Circuit Isolation.

Provides:
- ``TorIsolationManager``: derives session-ephemeral SOCKS5 ``username:password``
  credentials per ``(purpose, isolation_key)`` so Tor's default ``IsolateSOCKSAuth``
  feature isolates circuits across torrents, trackers, relays, and chatrooms.
- ``resolve_effective_proxy``: determines whether a peer, tracker, webseed, CAS, or
  messenger connection should traverse Tor SOCKS5h or a configured general proxy.
- ``open_proxied_stream``: dials TCP or TLS-over-SOCKS5h (``rdns=True``, zero local DNS
  resolution) using ``python-socks`` and wraps the resulting socket in an asyncio
  ``(StreamReader, StreamWriter)`` pair.
"""

from __future__ import annotations

import asyncio
import ipaddress
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from blake3 import blake3

from ccbt.proxy.exceptions import (
    ProxyConnectionError,
    ProxyError,
    ProxyTimeoutError,
)
from ccbt.security.tor_guard import TorAnonymityGuard, TorLeakBlockedError
from ccbt.utils.onion import is_onion_host

if TYPE_CHECKING:
    import ssl

try:
    from python_socks import ProxyType as PySocksProxyType
    from python_socks.async_.asyncio import Proxy as AsyncSocksProxy

    PYTHON_SOCKS_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency guard
    PySocksProxyType = None  # type: ignore[assignment, misc]
    AsyncSocksProxy = None  # type: ignore[assignment, misc]
    PYTHON_SOCKS_AVAILABLE = False


@dataclass(frozen=True)
class EffectiveProxySpec:
    """Resolved proxy endpoint and credentials for an outbound connection."""

    proxy_type: str  # "socks5", "socks4", "http"
    host: str
    port: int
    username: Optional[str] = None
    password: Optional[str] = None
    rdns: bool = True
    is_tor: bool = False
    fail_closed: bool = True


class TorIsolationManager:
    """Generates session-scoped ``IsolateSOCKSAuth`` credentials without persisting secrets."""

    def __init__(self, session_seed: Optional[bytes] = None) -> None:
        """Initialize isolation manager with a fresh 32-byte random key."""
        self._seed = (
            session_seed if session_seed is not None else secrets.token_bytes(32)
        )
        self.generation: int = 0

    def rotate_all(self) -> int:
        """Rotate session seed so all subsequent SOCKS5 streams get fresh circuits."""
        self._seed = secrets.token_bytes(32)
        self.generation += 1
        return self.generation

    def derive_credentials(
        self,
        strategy: str,
        *,
        purpose: str = "peer",
        isolation_key: Optional[str] = None,
    ) -> tuple[Optional[str], Optional[str]]:
        """Return ``(username, password)`` for Tor SOCKS5 circuit isolation."""
        norm_strategy = (strategy or "per_swarm").strip().lower()
        if norm_strategy == "single_circuit":
            return None, None
        clean_purpose = (
            "".join(
                ch for ch in (purpose or "peer").lower() if ch.isalnum() or ch in "-_"
            )[:24]
            or "peer"
        )
        if norm_strategy == "per_subsystem" or not isolation_key:
            token = blake3(f"sub:{clean_purpose}".encode(), key=self._seed).hexdigest()[
                :24
            ]
            return f"ccbt-{clean_purpose}", token
        token = blake3(
            f"iso:{clean_purpose}:{isolation_key}".encode(), key=self._seed
        ).hexdigest()[:28]
        return f"ccbt-{clean_purpose}", token


_GLOBAL_ISOLATION_MANAGER = TorIsolationManager()


def get_tor_isolation_manager() -> TorIsolationManager:
    """Return process-level ephemeral Tor circuit isolation manager."""
    return _GLOBAL_ISOLATION_MANAGER


def _is_in_bypass_list(target_host: str, bypass_list: list[str]) -> bool:
    """Check whether ``target_host`` matches a non-Tor proxy bypass rule."""
    cleaned = target_host.strip().lower()
    if cleaned in {"localhost", "127.0.0.1", "::1"}:
        return True
    for entry in bypass_list:
        rule = entry.strip().lower()
        if not rule:
            continue
        if cleaned == rule:
            return True
        if rule.startswith("*.") and cleaned.endswith(rule[1:]):
            return True
        if "/" in rule:
            try:
                net = ipaddress.ip_network(rule, strict=False)
                if ipaddress.ip_address(cleaned) in net:
                    return True
            except ValueError:
                continue
    return False


def resolve_effective_proxy(
    config: Any,
    target_host: str,
    *,
    purpose: str = "peer",
    isolation_key: Optional[str] = None,
    allow_loopback_in_strict: bool = False,
) -> Optional[EffectiveProxySpec]:
    """Resolve the active Tor or general proxy spec for ``target_host``.

    Raises:
        TorLeakBlockedError: If ``target_host`` violates the active Tor privacy mode.
    """
    TorAnonymityGuard.check_host_allowed(
        target_host, config, allow_loopback_in_strict=allow_loopback_in_strict
    )

    mode = TorAnonymityGuard.get_privacy_mode(config)
    tor_cfg = getattr(config, "tor", None)
    target_is_onion = is_onion_host(target_host)

    # 1. Active Tor routing (strict / onion-only for everything; hybrid for .onion targets)
    if tor_cfg is not None and (
        mode in {"tor_strict", "tor_onion_only"}
        or (mode == "tor_hybrid" and target_is_onion)
    ):
        user, pw = get_tor_isolation_manager().derive_credentials(
            getattr(tor_cfg, "stream_isolation", "per_swarm"),
            purpose=purpose,
            isolation_key=isolation_key,
        )
        return EffectiveProxySpec(
            proxy_type="socks5",
            host=str(getattr(tor_cfg, "socks_host", "127.0.0.1")),
            port=int(getattr(tor_cfg, "socks_port", 9050)),
            username=user,
            password=pw,
            rdns=True,
            is_tor=True,
            fail_closed=bool(getattr(tor_cfg, "fail_closed", True)),
        )

    # 2. General ProxyConfig routing
    proxy_cfg = getattr(config, "proxy", None)
    if proxy_cfg is None or getattr(proxy_cfg, "enable_proxy", False) is not True:
        return None

    host = getattr(proxy_cfg, "proxy_host", None)
    port = getattr(proxy_cfg, "proxy_port", None)
    if (
        not isinstance(host, str)
        or not host.strip()
        or not isinstance(port, int)
        or isinstance(port, bool)
        or port <= 0
    ):
        return None

    if purpose == "peer" and not (
        getattr(proxy_cfg, "proxy_for_peers", False) is True or target_is_onion
    ):
        return None
    if purpose == "tracker" and not (
        getattr(proxy_cfg, "proxy_for_trackers", True) is True or target_is_onion
    ):
        return None
    if purpose == "webseed" and not (
        getattr(proxy_cfg, "proxy_for_webseeds", True) is True or target_is_onion
    ):
        return None

    raw_bypass = getattr(proxy_cfg, "proxy_bypass_list", None)
    bypass_entries = (
        [str(x) for x in raw_bypass]
        if isinstance(raw_bypass, (list, tuple, set))
        else []
    )
    if not target_is_onion and _is_in_bypass_list(target_host, bypass_entries):
        return None

    raw_ptype = getattr(proxy_cfg, "proxy_type", "http")
    ptype = (raw_ptype if isinstance(raw_ptype, str) else "http").strip().lower()
    raw_user = getattr(proxy_cfg, "proxy_username", None)
    raw_pass = getattr(proxy_cfg, "proxy_password", None)
    return EffectiveProxySpec(
        proxy_type=ptype,
        host=host.strip(),
        port=int(port),
        username=raw_user if isinstance(raw_user, str) else None,
        password=raw_pass if isinstance(raw_pass, str) else None,
        rdns=True,
        is_tor=False,
        fail_closed=target_is_onion,
    )


def should_use_proxy_for_peer(config: Any, target_host: str) -> bool:
    """Fast predicate returning True when ``target_host`` requires proxied dialing or guard check."""
    if not isinstance(target_host, str) or not target_host.strip():
        return False
    if is_onion_host(target_host):
        return True
    mode = TorAnonymityGuard.get_privacy_mode(config)
    if mode in {"tor_strict", "tor_onion_only"}:
        return True
    proxy_cfg = getattr(config, "proxy", None)
    if proxy_cfg is None:
        return False
    host = getattr(proxy_cfg, "proxy_host", None)
    port = getattr(proxy_cfg, "proxy_port", None)
    raw_bypass = getattr(proxy_cfg, "proxy_bypass_list", None)
    bypass_entries = (
        [str(x) for x in raw_bypass]
        if isinstance(raw_bypass, (list, tuple, set))
        else []
    )
    return bool(
        getattr(proxy_cfg, "enable_proxy", False) is True
        and getattr(proxy_cfg, "proxy_for_peers", False) is True
        and isinstance(host, str)
        and bool(host.strip())
        and isinstance(port, int)
        and not isinstance(port, bool)
        and port > 0
        and not _is_in_bypass_list(target_host, bypass_entries)
    )


async def open_proxied_stream(
    host: str,
    port: int,
    *,
    config: Any = None,
    spec: Optional[EffectiveProxySpec] = None,
    purpose: str = "peer",
    isolation_key: Optional[str] = None,
    ssl_context: Optional[ssl.SSLContext] = None,
    server_hostname: Optional[str] = None,
    timeout: float = 30.0,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Open an asyncio TCP (or TLS) stream through SOCKS5h/SOCKS4/HTTP proxy.

    When ``spec`` is None and ``config`` resolves to direct mode, opens a normal
    ``asyncio.open_connection`` stream transparently.
    """
    resolved = (
        spec
        if spec is not None
        else resolve_effective_proxy(
            config, host, purpose=purpose, isolation_key=isolation_key
        )
    )
    if resolved is None:
        return await asyncio.wait_for(
            asyncio.open_connection(
                host=host,
                port=port,
                ssl=ssl_context,
                server_hostname=server_hostname if ssl_context else None,
            ),
            timeout=timeout,
        )

    if not PYTHON_SOCKS_AVAILABLE:
        msg = "SOCKS/proxied stream dialing requires python-socks (aiohttp-socks)"
        raise ProxyError(msg)

    type_map = {
        "socks5": PySocksProxyType.SOCKS5,
        "socks4": PySocksProxyType.SOCKS4,
        "http": PySocksProxyType.HTTP,
    }
    socks_type = type_map.get(resolved.proxy_type.lower())
    if socks_type is None:
        msg = f"Unsupported proxy_type for stream dialer: {resolved.proxy_type}"
        raise ProxyError(msg)

    proxy = AsyncSocksProxy(
        proxy_type=socks_type,
        host=resolved.host,
        port=resolved.port,
        username=resolved.username,
        password=resolved.password,
        rdns=resolved.rdns,
    )

    sock = None
    try:
        sock = await proxy.connect(dest_host=host, dest_port=int(port), timeout=timeout)
        return await asyncio.wait_for(
            asyncio.open_connection(
                sock=sock,
                ssl=ssl_context,
                server_hostname=(
                    server_hostname
                    if server_hostname is not None
                    else (host if ssl_context is not None else None)
                ),
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError as exc:
        if sock is not None:
            sock.close()
        msg = (
            f"Timed out dialing {host}:{port} via {resolved.proxy_type} "
            f"proxy {resolved.host}:{resolved.port}"
        )
        raise ProxyTimeoutError(msg) from exc
    except TorLeakBlockedError:
        if sock is not None:
            sock.close()
        raise
    except Exception as exc:
        if sock is not None:
            sock.close()
        msg = (
            f"Failed dialing {host}:{port} via {resolved.proxy_type} "
            f"proxy {resolved.host}:{resolved.port}: {exc}"
        )
        raise ProxyConnectionError(msg) from exc
