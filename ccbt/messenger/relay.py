"""Blind E2EE Secure Relay Client, Loopback Relay Hub, and Offline Inbox Router."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from ccbt.utils.compat import to_thread_compat
from ccbt.utils.logging_config import get_logger

if TYPE_CHECKING:
    from ccbt.protocols.ipfs import IPFSProtocol
    from ccbt.security.messaging import SecureEnvelopeV2

logger = get_logger(__name__)


class LoopbackRelayHub:
    """In-process blind mailbox relay hub for local multi-node sessions and testing.

    Stores only opaque ``SecureEnvelopeV2`` dictionaries indexed by blind
    ``recipient_tag`` with strict TTL expiration. Relay URL scheme:
    ``loopback://<hub-name>`` (e.g., ``loopback://default``).
    """

    _lock = threading.RLock()
    _mailboxes: ClassVar[dict[str, dict[str, list[tuple[float, dict[str, Any]]]]]] = {}

    @classmethod
    def push(
        cls,
        hub_name: str,
        recipient_tag: str,
        envelope_dict: dict[str, Any],
        ttl_seconds: int = 604800,
    ) -> None:
        """Store an opaque encrypted envelope in ``hub_name`` under ``recipient_tag``."""
        expires_at = time.time() + max(60, ttl_seconds)
        with cls._lock:
            hub = cls._mailboxes.setdefault(hub_name, {})
            box = hub.setdefault(recipient_tag, [])
            msg_id = envelope_dict.get("msg_id")
            if not any(item[1].get("msg_id") == msg_id for item in box):
                box.append((expires_at, dict(envelope_dict)))

    @classmethod
    def pull(
        cls, hub_name: str, recipient_tag: str, *, consume: bool = True
    ) -> list[dict[str, Any]]:
        """Fetch non-expired opaque envelopes for ``recipient_tag`` from ``hub_name``."""
        now = time.time()
        with cls._lock:
            hub = cls._mailboxes.get(hub_name, {})
            if consume:
                box = hub.pop(recipient_tag, [])
                return [env for exp, env in box if exp >= now]
            box = hub.get(recipient_tag, [])
            alive = [(exp, env) for exp, env in box if exp >= now]
            if recipient_tag in hub:
                hub[recipient_tag] = alive
            return [dict(env) for _, env in alive]

    @classmethod
    def clear(cls) -> None:
        """Clear all loopback mailboxes."""
        with cls._lock:
            cls._mailboxes.clear()


class SecureRelayClient:
    """Blind E2EE mailbox relay & BEP 44 offline inbox router.

    Capabilities:
    - Pushes/pulls opaque ``SecureEnvelopeV2`` blobs to configured HTTPS/HTTP blind
      mailbox relays (``POST /v1/mailbox/<recipient_tag>``, ``GET /v1/mailbox/<recipient_tag>``)
      or ``loopback://<hub>`` relays.
    - Enforces ``secure_relay_only`` privacy mode: when active, direct peer-to-peer
      transports (BEP 10 / WebRTC) are disabled so local IP addresses are never exposed
      to untrusted contacts.
    - Computes deterministic BEP 44 mutable DHT inbox target keys and stages encrypted
      offline blobs to IPFS or local CAS mailbox directories.
    """

    def __init__(
        self,
        *,
        enable_secure_relay: bool = False,
        relay_urls: Optional[list[str]] = None,
        auth_token: Optional[str] = None,
        secure_relay_only: bool = False,
        trusted_relay_peers: Optional[list[str]] = None,
        enable_dht_offline_inbox: bool = True,
        offline_store_backend: str = "auto",
        offline_ttl_seconds: int = 604800,
        ipfs_protocol: Optional[IPFSProtocol] = None,
        config: Any = None,
    ) -> None:
        """Initialize SecureRelayClient."""
        self.enable_secure_relay = enable_secure_relay
        self.relay_urls = [u.strip() for u in (relay_urls or []) if u.strip()]
        self.auth_token = auth_token
        self.secure_relay_only = secure_relay_only
        self.trusted_relay_peers = [
            p.lower().strip() for p in (trusted_relay_peers or []) if p.strip()
        ]
        self.enable_dht_offline_inbox = enable_dht_offline_inbox
        self.offline_store_backend = offline_store_backend
        self.offline_ttl_seconds = offline_ttl_seconds
        self.ipfs_protocol = ipfs_protocol
        self.config = config

        self.pushed_count = 0
        self.pulled_count = 0
        self.offline_staged_count = 0
        self.last_sync_ts: float = 0.0
        self.last_error: Optional[str] = None
        self._offline_cid_outbox: dict[str, list[str]] = {}

    @property
    def allows_direct_transport(self) -> bool:
        """Return False when strict IP-hiding ``secure_relay_only`` mode is active."""
        return not self.secure_relay_only

    def configure(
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
        """Reconfigure relay & privacy parameters at runtime."""
        if enable_secure_relay is not None:
            self.enable_secure_relay = bool(enable_secure_relay)
        if relay_urls is not None:
            self.relay_urls = [u.strip() for u in relay_urls if u.strip()]
        if auth_token is not None:
            self.auth_token = auth_token if auth_token != "" else None
        if secure_relay_only is not None:
            self.secure_relay_only = bool(secure_relay_only)
        if trusted_relay_peers is not None:
            self.trusted_relay_peers = [
                p.lower().strip() for p in trusted_relay_peers if p.strip()
            ]
        if enable_dht_offline_inbox is not None:
            self.enable_dht_offline_inbox = bool(enable_dht_offline_inbox)
        if offline_store_backend is not None:
            self.offline_store_backend = offline_store_backend
        if offline_ttl_seconds is not None:
            self.offline_ttl_seconds = int(offline_ttl_seconds)
        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        """Return diagnostic status of secure relay & offline inbox subsystem."""
        return {
            "enable_secure_relay": self.enable_secure_relay,
            "secure_relay_urls": list(self.relay_urls),
            "has_auth_token": bool(self.auth_token),
            "secure_relay_only": self.secure_relay_only,
            "allows_direct_transport": self.allows_direct_transport,
            "trusted_relay_peers": list(self.trusted_relay_peers),
            "enable_dht_offline_inbox": self.enable_dht_offline_inbox,
            "offline_store_backend": self.offline_store_backend,
            "offline_ttl_seconds": self.offline_ttl_seconds,
            "pushed_count": self.pushed_count,
            "pulled_count": self.pulled_count,
            "offline_staged_count": self.offline_staged_count,
            "last_sync_ts": self.last_sync_ts,
            "last_error": self.last_error,
        }

    @staticmethod
    def compute_bep44_inbox_target(recipient_ed25519_pk: bytes) -> bytes:
        """Compute BEP 44 mutable DHT target key ``SHA1(pubkey + salt)``."""
        return hashlib.sha1(  # nosec B324 - BEP 44 specification mandates SHA-1 target ID
            recipient_ed25519_pk + b"ccbt-msg-inbox-v2"
        ).digest()

    def _http_push_sync(
        self, base_url: str, recipient_tag: str, body_bytes: bytes
    ) -> bool:
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in {"http", "https"}:
            msg = f"Unsupported relay URL scheme: {parsed.scheme}"
            raise ValueError(msg)
        endpoint = f"{base_url.rstrip('/')}/v1/mailbox/{recipient_tag}"
        headers = {
            "Content-Type": "application/json",
            "X-TTL-Seconds": str(self.offline_ttl_seconds),
        }
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        req = urllib.request.Request(
            endpoint, data=body_bytes, headers=headers, method="POST"
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:  # nosec B310
            return 200 <= int(resp.status) < 300

    async def _http_push_via_socks(
        self, base_url: str, recipient_tag: str, body_bytes: bytes, config: Any
    ) -> bool:
        import aiohttp

        from ccbt.proxy.client import ProxyClient
        from ccbt.proxy.tor_dialer import resolve_effective_proxy

        parsed = urllib.parse.urlparse(base_url)
        host = parsed.hostname or ""
        spec = resolve_effective_proxy(
            config, host, purpose="messenger_relay", isolation_key=recipient_tag[:16]
        )
        if spec is None:
            return await to_thread_compat(
                self._http_push_sync, base_url, recipient_tag, body_bytes
            )
        connector = ProxyClient().create_proxy_connector(
            proxy_host=spec.host,
            proxy_port=spec.port,
            proxy_type=spec.proxy_type,
            proxy_username=spec.username,
            proxy_password=spec.password,
        )
        endpoint = f"{base_url.rstrip('/')}/v1/mailbox/{recipient_tag}"
        headers = {
            "Content-Type": "application/json",
            "X-TTL-Seconds": str(self.offline_ttl_seconds),
        }
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        timeout = aiohttp.ClientTimeout(total=15.0)
        async with aiohttp.ClientSession(
            connector=connector, timeout=timeout
        ) as session, session.post(endpoint, data=body_bytes, headers=headers) as resp:
            return 200 <= int(resp.status) < 300

    async def _http_pull_via_socks(
        self, base_url: str, recipient_tag: str, config: Any
    ) -> list[dict[str, Any]]:
        import aiohttp

        from ccbt.proxy.client import ProxyClient
        from ccbt.proxy.tor_dialer import resolve_effective_proxy

        parsed = urllib.parse.urlparse(base_url)
        host = parsed.hostname or ""
        spec = resolve_effective_proxy(
            config, host, purpose="messenger_relay", isolation_key=recipient_tag[:16]
        )
        if spec is None:
            return await to_thread_compat(self._http_pull_sync, base_url, recipient_tag)
        connector = ProxyClient().create_proxy_connector(
            proxy_host=spec.host,
            proxy_port=spec.port,
            proxy_type=spec.proxy_type,
            proxy_username=spec.username,
            proxy_password=spec.password,
        )
        endpoint = f"{base_url.rstrip('/')}/v1/mailbox/{recipient_tag}"
        headers = {"Accept": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        timeout = aiohttp.ClientTimeout(total=15.0)
        async with aiohttp.ClientSession(
            connector=connector, timeout=timeout
        ) as session, session.get(endpoint, headers=headers) as resp:
            raw = await resp.text()
        data = json.loads(raw) if raw.strip() else []
        if isinstance(data, dict):
            envelopes = data.get("envelopes", [])
            return envelopes if isinstance(envelopes, list) else []
        return data if isinstance(data, list) else []

    def _http_pull_sync(
        self, base_url: str, recipient_tag: str
    ) -> list[dict[str, Any]]:
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in {"http", "https"}:
            msg = f"Unsupported relay URL scheme: {parsed.scheme}"
            raise ValueError(msg)
        endpoint = f"{base_url.rstrip('/')}/v1/mailbox/{recipient_tag}"
        headers = {"Accept": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        req = urllib.request.Request(endpoint, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=8.0) as resp:  # nosec B310
            raw = resp.read().decode("utf-8")
        data = json.loads(raw) if raw.strip() else []
        if isinstance(data, dict):
            envelopes = data.get("envelopes", [])
            return envelopes if isinstance(envelopes, list) else []
        return data if isinstance(data, list) else []

    async def push_envelope(
        self,
        envelope: SecureEnvelopeV2,
        *,
        extra_relay_urls: Optional[list[str]] = None,
        recipient_tag_override: Optional[str] = None,
    ) -> bool:
        """Push an E2EE envelope to configured or contact-hinted blind relays."""
        urls = list(
            dict.fromkeys(self.relay_urls + [u for u in (extra_relay_urls or []) if u])
        )
        if not self.enable_secure_relay or not urls:
            return False

        tag = recipient_tag_override or envelope.recipient_tag()
        env_dict = envelope.to_dict()
        payload_bytes = json.dumps(env_dict, separators=(",", ":")).encode("utf-8")
        delivered_any = False

        from ccbt.utils.onion import is_onion_host

        for url in urls:
            try:
                if url.startswith("loopback://"):
                    hub = url.split("loopback://", 1)[1] or "default"
                    LoopbackRelayHub.push(
                        hub, tag, env_dict, ttl_seconds=self.offline_ttl_seconds
                    )
                    delivered_any = True
                else:
                    host = urllib.parse.urlparse(url).hostname or ""
                    use_socks = is_onion_host(host) or (
                        self.config is not None
                        and getattr(getattr(self.config, "tor", None), "enabled", False)
                        is True
                    )
                    if use_socks:
                        ok = await self._http_push_via_socks(
                            url, tag, payload_bytes, self.config
                        )
                    else:
                        ok = await to_thread_compat(
                            self._http_push_sync, url, tag, payload_bytes
                        )
                    if ok:
                        delivered_any = True
            except Exception as exc:
                self.last_error = str(exc)
                logger.debug("Secure relay push to %s failed: %s", url, exc)

        if delivered_any:
            self.pushed_count += 1
        return delivered_any

    async def pull_envelopes(
        self,
        recipient_tags: list[str],
        *,
        extra_relay_urls: Optional[list[str]] = None,
        shared_tags: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        """Pull queued E2EE envelopes for ``recipient_tags`` across configured relays."""
        urls = list(
            dict.fromkeys(self.relay_urls + [u for u in (extra_relay_urls or []) if u])
        )
        if not urls or (not self.enable_secure_relay and not extra_relay_urls):
            return []

        from ccbt.utils.onion import is_onion_host

        non_consuming = shared_tags or set()
        collected: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for url in urls:
            for tag in recipient_tags:
                try:
                    if url.startswith("loopback://"):
                        hub = url.split("loopback://", 1)[1] or "default"
                        items = LoopbackRelayHub.pull(
                            hub, tag, consume=(tag not in non_consuming)
                        )
                    else:
                        host = urllib.parse.urlparse(url).hostname or ""
                        use_socks = is_onion_host(host) or (
                            self.config is not None
                            and getattr(
                                getattr(self.config, "tor", None), "enabled", False
                            )
                            is True
                        )
                        if use_socks:
                            items = await self._http_pull_via_socks(
                                url, tag, self.config
                            )
                        else:
                            items = await to_thread_compat(
                                self._http_pull_sync, url, tag
                            )
                    for item in items:
                        mid = str(item.get("msg_id", ""))
                        if mid and mid not in seen_ids:
                            seen_ids.add(mid)
                            collected.append(item)
                except (urllib.error.URLError, ValueError, OSError) as exc:
                    self.last_error = str(exc)
                    logger.debug("Secure relay pull from %s failed: %s", url, exc)

        self.last_sync_ts = time.time()
        self.pulled_count += len(collected)
        return collected

    async def stage_offline_envelope(
        self, envelope: SecureEnvelopeV2
    ) -> Optional[dict[str, Any]]:
        """Stage an encrypted envelope for offline pickup via IPFS + BEP 44 pointer."""
        if not self.enable_dht_offline_inbox or envelope.recipient_public_key is None:
            return None
        target_hex = self.compute_bep44_inbox_target(
            envelope.recipient_public_key
        ).hex()
        raw = json.dumps(envelope.to_dict(), separators=(",", ":")).encode("utf-8")

        if (
            self.offline_store_backend in {"auto", "ipfs"}
            and self.ipfs_protocol is not None
        ):
            cid = await self.ipfs_protocol.add_content(raw, pin=True)
            self._offline_cid_outbox.setdefault(target_hex, []).append(cid)
            self.offline_staged_count += 1
            return {"backend": "ipfs", "bep44_target": target_hex, "cid": cid}

        # Fallback: stage into loopback relay under BEP 44 target hex
        LoopbackRelayHub.push(
            "offline-dht",
            target_hex,
            envelope.to_dict(),
            ttl_seconds=self.offline_ttl_seconds,
        )
        self.offline_staged_count += 1
        return {"backend": "dht_mailbox", "bep44_target": target_hex}
