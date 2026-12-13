"""Utilities for tracker URL transport classification."""

from __future__ import annotations

from urllib.parse import urlparse


def tracker_url_scheme(url: str) -> str:
    """Return normalized tracker URL scheme in lower-case."""
    parsed = urlparse(url)
    return (parsed.scheme or "").lower()


def tracker_url_uses_https(url: str) -> bool:
    """Return True when the tracker URL is HTTPS, and therefore TLS applies."""
    return tracker_url_scheme(url) == "https"


def tracker_url_implies_tls(url: str) -> bool:
    """Return True when tracker URL transport is expected to use TLS."""
    return tracker_url_uses_https(url)


def tracker_url_is_udp(url: str) -> bool:
    """Return True when the tracker URL is a UDP tracker URL."""
    return tracker_url_scheme(url) == "udp"


def tracker_url_transport_tier(url: str) -> str:
    """Return tracker transport tier tag for a URL."""
    scheme = tracker_url_scheme(url)
    if scheme in {"http", "https"}:
        return scheme.upper()
    if scheme == "udp":
        return "UDP"
    return "UNKNOWN"


def canonical_tracker_endpoint_key(url: str) -> str:
    """Return a canonical deduplication key for a tracker URL.

    Under BEP 15, ``udp://host:port``, ``udp://host:port/``, and
    ``udp://host:port/announce`` (without query parameters) contact the exact
    same UDP socket. Normalizing them to ``udp://host:port`` prevents magnet
    announce lists from burning half of ``announce_max_trackers_per_round``
    announcing twice to identical UDP endpoints while preserving BEP 41
    custom path/query variants and HTTP(S) paths.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host:
        return cleaned
    host_fmt = f"[{host}]" if ":" in host and not host.startswith("[") else host
    try:
        port = parsed.port
    except ValueError:
        return cleaned
    if scheme == "udp":
        eff_port = port if port is not None else 80
        path = parsed.path or ""
        query = parsed.query or ""
        if path in ("", "/", "/announce") and not query:
            return f"udp://{host_fmt}:{eff_port}"
        suffix = path if path else ""
        if query:
            suffix = f"{suffix}?{query}"
        return f"udp://{host_fmt}:{eff_port}{suffix}"
    if scheme in ("http", "https"):
        default_port = 80 if scheme == "http" else 443
        port_part = f":{port}" if (port is not None and port != default_port) else ""
        path = parsed.path or "/"
        query_part = f"?{parsed.query}" if parsed.query else ""
        return f"{scheme}://{host_fmt}{port_part}{path}{query_part}"
    return cleaned


def deduplicate_tracker_urls(urls: list[str]) -> list[str]:
    """Deduplicate tracker URLs while preserving order and canonical UDP identity."""
    seen: set[str] = set()
    unique: list[str] = []
    for raw in urls:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned:
            continue
        key = canonical_tracker_endpoint_key(cleaned)
        if key and key not in seen:
            seen.add(key)
            unique.append(cleaned)
    return unique
