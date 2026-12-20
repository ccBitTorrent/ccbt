"""Tor Anonymity Guard and Clearnet/UDP/DNS Leak-Prevention Policy Engine.

Centralizes all privacy-mode invariants across BitTorrent, XET, IPFS, and Messenger:
- ``disabled``: normal clearnet behavior (unless explicit ``proxy`` config is enabled).
- ``tor_onion_only``: zero clearnet & zero exit-node traffic; ONLY validated Tor v3
  ``.onion`` trackers, ``.onion`` peers, ``.onion`` relays/CAS, and ``.onion`` chatrooms
  are permitted. All UDP, DHT, uTP, LPD, NAT-PMP/UPnP, and WebRTC paths are hard-blocked.
- ``tor_strict``: all outbound TCP (both ``.onion`` and clearnet HTTP/HTTPS/peer/relay)
  is forced through Tor SOCKS5h (``rdns=True``) with fail-closed enforcement; all UDP,
  DHT, uTP, LPD, NAT-PMP/UPnP, and WebRTC clearnet leak vectors are hard-blocked; inbound
  TCP listener is bound strictly to ``127.0.0.1`` for Hidden Service forwarding only.
- ``tor_hybrid``: split routing where ``.onion`` endpoints traverse Tor SOCKS5h and
  optional v3 ``.onion`` hidden services accept inbound Tor peers alongside clearnet
  swarms (surfaces an explicit cross-network correlation warning).
"""

from __future__ import annotations

import ipaddress
import urllib.parse
from typing import Any, Optional

from ccbt.proxy.exceptions import ProxyError
from ccbt.utils.onion import is_onion_host, is_valid_v3_onion, normalize_onion_host

GENERIC_TOR_USER_AGENT = "BitTorrent/7.10.5"


class TorLeakBlockedError(ProxyError):
    """Raised when an operation would violate the active Tor privacy policy."""


class TorAnonymityGuard:
    """Stateless policy evaluator and sanitizer for Tor privacy modes."""

    @staticmethod
    def get_privacy_mode(config: Any) -> str:
        """Return normalized active Tor privacy mode (``disabled`` when inactive)."""
        tor_cfg = getattr(config, "tor", None)
        if tor_cfg is None or getattr(tor_cfg, "enabled", False) is not True:
            return "disabled"
        raw_mode = getattr(tor_cfg, "privacy_mode", "disabled")
        if not isinstance(raw_mode, str):
            return "disabled"
        mode = raw_mode.strip().lower()
        if mode == "disabled":
            return "tor_strict"
        if mode in {"tor_hybrid", "tor_strict", "tor_onion_only"}:
            return mode
        return "disabled"

    @classmethod
    def is_strict_anonymous(cls, config: Any) -> bool:
        """Return True when clearnet IP/UDP/DNS leaks must be strictly blocked."""
        return cls.get_privacy_mode(config) in {"tor_strict", "tor_onion_only"}

    @classmethod
    def is_onion_only(cls, config: Any) -> bool:
        """Return True when exit-node traffic to clearnet hosts is forbidden."""
        return cls.get_privacy_mode(config) == "tor_onion_only"

    @classmethod
    def allows_udp_trackers(cls, config: Any) -> bool:
        """UDP trackers cannot traverse Tor SOCKS5 and leak real IP."""
        return not cls.is_strict_anonymous(config)

    @classmethod
    def allows_dht(cls, config: Any) -> bool:
        """Mainline UDP DHT leaks real IP/port and cannot traverse Tor SOCKS5."""
        return not cls.is_strict_anonymous(config)

    @classmethod
    def allows_utp(cls, config: Any) -> bool:
        """UTP runs over raw UDP sockets and must be disabled in strict Tor modes."""
        return not cls.is_strict_anonymous(config)

    @classmethod
    def allows_lpd_and_multicast(cls, config: Any) -> bool:
        """LAN multicast discovery leaks local swarm hashes on untrusted networks."""
        return not cls.is_strict_anonymous(config)

    @classmethod
    def allows_nat_mapping(cls, config: Any) -> bool:
        """UPnP/NAT-PMP queries local gateway and learns/exposes external clearnet IP."""
        return not cls.is_strict_anonymous(config)

    @classmethod
    def allows_webrtc(cls, config: Any) -> bool:
        """WebRTC ICE/STUN gathers host/srflx clearnet IP candidates."""
        return not cls.is_strict_anonymous(config)

    @classmethod
    def resolve_tcp_bind_interface(
        cls, config: Any, configured_interface: Optional[str] = None
    ) -> Optional[str]:
        """Return safe TCP bind address under active Tor posture (or None to disable listener)."""
        if not cls.is_strict_anonymous(config):
            if configured_interface is not None:
                return configured_interface
            net_cfg = getattr(config, "network", None)
            return str(getattr(net_cfg, "listen_interface", "127.0.0.1"))
        tor_cfg = getattr(config, "tor", None)
        if tor_cfg and getattr(tor_cfg, "enable_onion_seeding", True):
            return "127.0.0.1"
        return None

    @classmethod
    def check_host_allowed(
        cls, host: str, config: Any, *, allow_loopback_in_strict: bool = False
    ) -> None:
        """Validate ``host`` against active Tor policy or raise ``TorLeakBlockedError``."""
        if not host or not host.strip():
            msg = "Target host cannot be empty"
            raise TorLeakBlockedError(msg)

        cleaned = host.strip().lower().rstrip(".")
        if cleaned.startswith("[") and cleaned.endswith("]"):
            cleaned = cleaned[1:-1]

        mode = cls.get_privacy_mode(config)
        if is_onion_host(cleaned):
            try:
                normalize_onion_host(cleaned)
            except ValueError as exc:
                raise TorLeakBlockedError(str(exc)) from exc
            if mode == "disabled":
                proxy_cfg = getattr(config, "proxy", None)
                ptype = (
                    getattr(proxy_cfg, "proxy_type", "")
                    if proxy_cfg is not None
                    else ""
                )
                socks_ok = (
                    proxy_cfg is not None
                    and getattr(proxy_cfg, "enable_proxy", False) is True
                    and isinstance(ptype, str)
                    and ptype.lower() == "socks5"
                )
                if not socks_ok:
                    msg = (
                        f"Cannot dial .onion address {cleaned} when Tor and SOCKS5 proxy "
                        "are disabled"
                    )
                    raise TorLeakBlockedError(msg)
            return

        if mode == "tor_onion_only":
            msg = (
                f"Blocked non-.onion host '{cleaned}' under tor_onion_only privacy mode"
            )
            raise TorLeakBlockedError(msg)

        if mode == "tor_strict" and not allow_loopback_in_strict:
            # Block SSRF / tracker redirect attempts targeting loopback or link-local literals
            try:
                ip_obj = ipaddress.ip_address(cleaned)
                if ip_obj.is_loopback or ip_obj.is_link_local:
                    msg = (
                        f"Blocked loopback/link-local target '{cleaned}' under tor_strict "
                        "privacy mode"
                    )
                    raise TorLeakBlockedError(msg)
            except ValueError as exc:
                if cleaned == "localhost":
                    msg = "Blocked 'localhost' target under tor_strict privacy mode"
                    raise TorLeakBlockedError(msg) from exc

    @classmethod
    def check_tracker_url_allowed(
        cls, tracker_url: str, config: Any
    ) -> tuple[bool, str]:
        """Return ``(allowed, reason)`` for a tracker URL under active Tor policy."""
        parsed = urllib.parse.urlparse(tracker_url.strip())
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").strip().lower()
        mode = cls.get_privacy_mode(config)

        if mode == "disabled":
            if is_onion_host(host):
                proxy_cfg = getattr(config, "proxy", None)
                ptype = (
                    getattr(proxy_cfg, "proxy_type", "")
                    if proxy_cfg is not None
                    else ""
                )
                socks_ok = (
                    proxy_cfg is not None
                    and getattr(proxy_cfg, "enable_proxy", False) is True
                    and isinstance(ptype, str)
                    and ptype.lower() == "socks5"
                )
                if not socks_ok:
                    return (
                        False,
                        ".onion tracker requires Tor mode or a SOCKS5 proxy",
                    )
            return True, "ok"

        if scheme == "udp" and not cls.allows_udp_trackers(config):
            return (
                False,
                f"UDP tracker '{tracker_url}' blocked under {mode} (UDP bypasses Tor SOCKS5)",
            )

        if scheme not in {"http", "https", "ws", "wss"}:
            return False, f"Unsupported tracker scheme '{scheme}' under {mode}"

        try:
            cls.check_host_allowed(host, config)
        except TorLeakBlockedError as exc:
            return False, str(exc)

        return True, "ok"

    @classmethod
    def get_effective_user_agent(cls, config: Any, default_user_agent: str) -> str:
        """Return generic User-Agent when anonymous handshake is active in Tor mode."""
        mode = cls.get_privacy_mode(config)
        tor_cfg = getattr(config, "tor", None)
        if (
            mode in {"tor_strict", "tor_onion_only"}
            and tor_cfg is not None
            and getattr(tor_cfg, "anonymous_handshake", True)
        ):
            return GENERIC_TOR_USER_AGENT
        return default_user_agent

    @classmethod
    def sanitize_announce_params(
        cls,
        params: dict[str, Any],
        config: Any,
        *,
        active_onion_host: Optional[str] = None,
    ) -> dict[str, Any]:
        """Sanitize HTTP tracker query parameters to prevent local IP/port disclosure."""
        mode = cls.get_privacy_mode(config)
        if mode not in {"tor_strict", "tor_onion_only"}:
            # In tor_hybrid, if announcing to a .onion tracker and we have an onion service,
            # caller can still explicitly supply active_onion_host.
            if (
                mode == "tor_hybrid"
                and active_onion_host
                and is_valid_v3_onion(active_onion_host)
            ):
                updated = dict(params)
                tor_cfg = getattr(config, "tor", None)
                updated["ip"] = normalize_onion_host(active_onion_host)
                if tor_cfg is not None:
                    updated["port"] = int(getattr(tor_cfg, "onion_virtual_port", 6881))
                return updated
            return dict(params)

        sanitized = dict(params)
        for leak_key in ("ip", "ipv4", "ipv6", "localip"):
            sanitized.pop(leak_key, None)

        tor_cfg = getattr(config, "tor", None)
        if active_onion_host and is_valid_v3_onion(active_onion_host):
            sanitized["ip"] = normalize_onion_host(active_onion_host)
            sanitized["port"] = (
                int(getattr(tor_cfg, "onion_virtual_port", 6881))
                if tor_cfg is not None
                else 6881
            )
        else:
            # Outbound-only Tor client cannot accept direct clearnet TCP connections
            sanitized["port"] = 0

        return sanitized

    @classmethod
    def get_posture_report(
        cls,
        config: Any,
        *,
        active_onion_services: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        """Build structured security/anonymity posture report for CLI, IPC, and TUI."""
        tor_cfg = getattr(config, "tor", None)
        mode = cls.get_privacy_mode(config)
        warnings: list[str] = []
        if mode == "tor_hybrid":
            warnings.append(
                "tor_hybrid routes .onion traffic over Tor while keeping clearnet active; "
                "shared peer_id or tracker announces across networks can correlate identity."
            )
        if mode == "tor_strict":
            warnings.append(
                "tor_strict routes clearnet BitTorrent peers over Tor exit relays; "
                "prefer tor_onion_only (.onion swarms) whenever possible to avoid exit congestion."
            )

        return {
            "enabled": mode != "disabled",
            "privacy_mode": mode,
            "socks_endpoint": (
                f"{tor_cfg.socks_host}:{tor_cfg.socks_port}" if tor_cfg else None
            ),
            "control_enabled": bool(getattr(tor_cfg, "control_enabled", False))
            if tor_cfg
            else False,
            "stream_isolation": str(getattr(tor_cfg, "stream_isolation", "per_swarm"))
            if tor_cfg
            else "single_circuit",
            "anonymous_handshake": bool(getattr(tor_cfg, "anonymous_handshake", True))
            if tor_cfg
            else False,
            "fail_closed": bool(getattr(tor_cfg, "fail_closed", True))
            if tor_cfg
            else True,
            "allow_udp_trackers": cls.allows_udp_trackers(config),
            "allow_dht": cls.allows_dht(config),
            "allow_utp": cls.allows_utp(config),
            "allow_lpd_and_multicast": cls.allows_lpd_and_multicast(config),
            "allow_nat_mapping": cls.allows_nat_mapping(config),
            "allow_webrtc": cls.allows_webrtc(config),
            "tcp_bind_interface": cls.resolve_tcp_bind_interface(config),
            "onion_services": list(active_onion_services or []),
            "warnings": warnings,
        }
