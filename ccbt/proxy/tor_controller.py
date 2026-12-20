"""Async Tor ControlPort Client & v3 Onion Service (``ADD_ONION``) Lifecycle Manager.

Implements Tor Control Protocol v1 (control-spec.txt):
- ``PROTOCOLINFO 1`` auto-discovery of ``SAFECOOKIE``, ``COOKIE``, ``HASHEDPASSWORD``, or ``NULL`` auth
- Constant-time HMAC-SHA256 verification of ``SAFECOOKIE`` server-to-controller challenge
- Ephemeral & persistent Ed25519-V3 Hidden Services (``ADD_ONION NEW:ED25519-V3`` / ``ED25519-V3:<blob>``)
  for inbound Tor BitTorrent seeding and metadata-private Cwtch-style ``.onion`` chatrooms
- Clean teardown via ``DEL_ONION`` and circuit rotation via ``SIGNAL NEWNYM``
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ccbt.proxy.exceptions import ProxyAuthError, ProxyConnectionError, ProxyError
from ccbt.utils.logging_config import get_logger
from ccbt.utils.onion import normalize_onion_host

logger = get_logger(__name__)

SAFECOOKIE_SERVER_TO_CONTROLLER_KEY = (
    b"Tor safe cookie authentication server-to-controller hash"
)
SAFECOOKIE_CONTROLLER_TO_SERVER_KEY = (
    b"Tor safe cookie authentication controller-to-server hash"
)


class TorControlError(ProxyError):
    """Raised when a Tor ControlPort command fails."""


@dataclass
class OnionServiceHandle:
    """Represents an active Tor v3 Onion Service managed by ``TorController``."""

    service_id: str  # 56-char base32 label without ".onion"
    onion_host: str  # "<56-char>.onion"
    virtual_port: int
    local_port: int
    purpose: str = "bittorrent"
    private_key_blob: Optional[str] = None
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        """Return safe JSON-serializable summary (omits private_key_blob)."""
        return {
            "service_id": self.service_id,
            "onion_host": self.onion_host,
            "virtual_port": self.virtual_port,
            "local_port": self.local_port,
            "purpose": self.purpose,
            "persistent": self.private_key_blob is not None,
            "created_at": self.created_at,
        }


class TorController:
    """Asynchronous Tor ControlPort manager."""

    NEWNYM_COOLDOWN_SECONDS = 10.0

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 9051,
        password: Optional[str] = None,
        cookie_file: Optional[str] = None,
        timeout: float = 10.0,
    ) -> None:
        """Initialize Tor ControlPort client."""
        self.host = host
        self.port = int(port)
        self.password = password
        self.cookie_file = cookie_file
        self.timeout = timeout

        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._lock = asyncio.Lock()
        self._authenticated = False
        self._tor_version: Optional[str] = None
        self._last_newnym_ts: float = 0.0
        self._services: dict[str, OnionServiceHandle] = {}

    @property
    def is_connected(self) -> bool:
        """Return True if ControlPort stream is open and authenticated."""
        return (
            self._authenticated
            and self._writer is not None
            and not self._writer.is_closing()
        )

    @property
    def active_services(self) -> list[OnionServiceHandle]:
        """Return currently provisioned v3 Onion Services."""
        return list(self._services.values())

    async def connect(self) -> None:
        """Connect to Tor ControlPort and complete authentication."""
        async with self._lock:
            if self.is_connected:
                return
            await self._close_unlocked()
            try:
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=self.timeout,
                )
            except Exception as exc:
                msg = f"Unable to connect to Tor ControlPort {self.host}:{self.port}: {exc}"
                raise ProxyConnectionError(msg) from exc

            try:
                await self._authenticate_unlocked()
                self._authenticated = True
            except Exception:
                await self._close_unlocked()
                raise

    async def close(self) -> None:
        """Tear down non-detached onion services and close ControlPort stream."""
        async with self._lock:
            if self.is_connected:
                for sid in list(self._services):
                    with contextlib.suppress(Exception):
                        await self._send_command_unlocked(f"DEL_ONION {sid}")
                self._services.clear()
                with contextlib.suppress(Exception):
                    await self._send_command_unlocked("QUIT")
            await self._close_unlocked()

    async def _close_unlocked(self) -> None:
        self._authenticated = False
        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is not None:
            with contextlib.suppress(Exception):
                writer.close()
                await writer.wait_closed()

    async def _send_command_unlocked(self, cmd: str) -> tuple[int, list[str]]:
        """Send a single-line Tor ControlPort command and parse ``(status_code, lines)``."""
        if self._reader is None or self._writer is None:
            msg = "Tor ControlPort is not connected"
            raise TorControlError(msg)

        if "\r" in cmd or "\n" in cmd:
            msg = "ControlPort command must not contain CR/LF injection characters"
            raise ValueError(msg)

        self._writer.write(f"{cmd}\r\n".encode())
        await asyncio.wait_for(self._writer.drain(), timeout=self.timeout)

        lines: list[str] = []
        status_code = 0
        in_multiline_data = False
        current_data_lines: list[str] = []

        while True:
            raw_line = await asyncio.wait_for(
                self._reader.readline(), timeout=self.timeout
            )
            if not raw_line:
                msg = "Tor ControlPort closed connection unexpectedly"
                raise ProxyConnectionError(msg)
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")

            if in_multiline_data:
                if line == ".":
                    lines.append("\n".join(current_data_lines))
                    current_data_lines.clear()
                    in_multiline_data = False
                else:
                    current_data_lines.append(
                        line[1:] if line.startswith("..") else line
                    )
                continue

            if len(line) < 4 or not line[:3].isdigit():
                lines.append(line)
                continue

            status_code = int(line[:3])
            sep = line[3]
            content = line[4:]
            if sep == "+":
                lines.append(content)
                in_multiline_data = True
            elif sep == "-":
                lines.append(content)
            elif sep == " ":
                lines.append(content)
                break
            else:
                lines.append(line)
                break

        return status_code, lines

    @staticmethod
    def _escape_quoted(value: str) -> str:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'

    async def _authenticate_unlocked(self) -> None:
        code, lines = await self._send_command_unlocked("PROTOCOLINFO 1")
        if code != 250:
            msg = f"PROTOCOLINFO failed ({code}): {lines}"
            raise ProxyAuthError(msg)

        methods: set[str] = set()
        discovered_cookie: Optional[str] = None
        for line in lines:
            if line.startswith("VERSION "):
                m_ver = re.search(r'Tor="([^"]+)"', line)
                if m_ver:
                    self._tor_version = m_ver.group(1)
            elif line.startswith("AUTH "):
                m_meth = re.search(r"METHODS=([A-Z0-9_,]+)", line)
                if m_meth:
                    methods = {
                        t.strip() for t in m_meth.group(1).split(",") if t.strip()
                    }
                m_cookie = re.search(r'COOKIEFILE="((?:\\.|[^"\\])*)"', line)
                if m_cookie:
                    discovered_cookie = (
                        m_cookie.group(1).replace('\\"', '"').replace("\\\\", "\\")
                    )

        # 1. Explicit password takes priority when HASHEDPASSWORD is supported
        if self.password is not None and ("HASHEDPASSWORD" in methods or not methods):
            auth_code, auth_lines = await self._send_command_unlocked(
                f"AUTHENTICATE {self._escape_quoted(self.password)}"
            )
            if auth_code == 250:
                return
            msg = f"Tor ControlPort HASHEDPASSWORD auth failed ({auth_code}): {auth_lines}"
            raise ProxyAuthError(msg)

        # 2. SAFECOOKIE / COOKIE authentication
        cookie_path_str = self.cookie_file or discovered_cookie
        if cookie_path_str and Path(cookie_path_str).is_file():
            cookie_bytes = Path(cookie_path_str).read_bytes()
            if "SAFECOOKIE" in methods:
                client_nonce = secrets.token_bytes(32)
                c_code, c_lines = await self._send_command_unlocked(
                    f"AUTHCHALLENGE SAFECOOKIE {client_nonce.hex().upper()}"
                )
                if c_code != 250:
                    msg = f"SAFECOOKIE AUTHCHALLENGE failed ({c_code}): {c_lines}"
                    raise ProxyAuthError(msg)
                server_hash_hex = ""
                server_nonce_hex = ""
                for line in c_lines:
                    m_sh = re.search(r"SERVERHASH=([0-9A-Fa-f]+)", line)
                    m_sn = re.search(r"SERVERNONCE=([0-9A-Fa-f]+)", line)
                    if m_sh:
                        server_hash_hex = m_sh.group(1)
                    if m_sn:
                        server_nonce_hex = m_sn.group(1)
                if not server_hash_hex or not server_nonce_hex:
                    msg = f"Malformed SAFECOOKIE challenge response: {c_lines}"
                    raise ProxyAuthError(msg)
                server_nonce = bytes.fromhex(server_nonce_hex)
                expected_server_hash = hmac.new(
                    SAFECOOKIE_SERVER_TO_CONTROLLER_KEY,
                    cookie_bytes + client_nonce + server_nonce,
                    hashlib.sha256,
                ).digest()
                if not hmac.compare_digest(
                    bytes.fromhex(server_hash_hex), expected_server_hash
                ):
                    msg = "Tor ControlPort SAFECOOKIE server HMAC verification failed"
                    raise ProxyAuthError(msg)
                client_hash = hmac.new(
                    SAFECOOKIE_CONTROLLER_TO_SERVER_KEY,
                    cookie_bytes + client_nonce + server_nonce,
                    hashlib.sha256,
                ).hexdigest()
                a_code, a_lines = await self._send_command_unlocked(
                    f"AUTHENTICATE {client_hash.upper()}"
                )
                if a_code == 250:
                    return
                msg = f"SAFECOOKIE AUTHENTICATE failed ({a_code}): {a_lines}"
                raise ProxyAuthError(msg)

            if "COOKIE" in methods:
                a_code, a_lines = await self._send_command_unlocked(
                    f"AUTHENTICATE {cookie_bytes.hex().upper()}"
                )
                if a_code == 250:
                    return
                msg = f"COOKIE AUTHENTICATE failed ({a_code}): {a_lines}"
                raise ProxyAuthError(msg)

        # 3. NULL authentication (e.g. isolated local test/container daemon)
        if "NULL" in methods or not methods:
            a_code, a_lines = await self._send_command_unlocked("AUTHENTICATE")
            if a_code == 250:
                return
            msg = f"NULL AUTHENTICATE failed ({a_code}): {a_lines}"
            raise ProxyAuthError(msg)

        msg = (
            f"No usable Tor ControlPort credentials for supported methods {sorted(methods)} "
            f"(cookie_file={cookie_path_str!r})"
        )
        raise ProxyAuthError(msg)

    async def add_onion_service(
        self,
        local_port: int,
        *,
        virtual_port: int = 6881,
        private_key_blob: Optional[str] = None,
        purpose: str = "bittorrent",
        detach: bool = False,
    ) -> OnionServiceHandle:
        """Provision a Tor v3 Ed25519 Onion Service forwarding ``virtual_port -> 127.0.0.1:local_port``."""
        if local_port < 1 or local_port > 65535:
            msg = f"Invalid local_port: {local_port}"
            raise ValueError(msg)
        if virtual_port < 1 or virtual_port > 65535:
            msg = f"Invalid virtual_port: {virtual_port}"
            raise ValueError(msg)

        await self.connect()
        key_spec = (
            f"ED25519-V3:{private_key_blob.strip()}"
            if private_key_blob
            else "NEW:ED25519-V3"
        )
        flags_part = " Flags=Detach" if detach else ""
        cmd = (
            f"ADD_ONION {key_spec}{flags_part} "
            f"Port={int(virtual_port)},127.0.0.1:{int(local_port)}"
        )

        async with self._lock:
            code, lines = await self._send_command_unlocked(cmd)
            if code != 250:
                msg = f"ADD_ONION failed ({code}): {lines}"
                raise TorControlError(msg)

            service_id = ""
            returned_key_blob = private_key_blob
            for line in lines:
                if line.startswith("ServiceID="):
                    service_id = line.split("=", 1)[1].strip().lower()
                elif line.startswith("PrivateKey="):
                    raw_pk = line.split("=", 1)[1].strip()
                    if raw_pk.startswith("ED25519-V3:"):
                        returned_key_blob = raw_pk.split(":", 1)[1]
                    else:
                        returned_key_blob = raw_pk

            if not service_id:
                msg = f"Tor ControlPort ADD_ONION did not return ServiceID: {lines}"
                raise TorControlError(msg)

            onion_host = normalize_onion_host(f"{service_id}.onion")
            handle = OnionServiceHandle(
                service_id=service_id,
                onion_host=onion_host,
                virtual_port=int(virtual_port),
                local_port=int(local_port),
                purpose=purpose,
                private_key_blob=returned_key_blob,
            )
            self._services[service_id] = handle
            logger.info(
                "Provisioned Tor v3 Onion Service %s:%d -> 127.0.0.1:%d (%s)",
                onion_host,
                virtual_port,
                local_port,
                purpose,
            )
            return handle

    async def remove_onion_service(self, service_id_or_host: str) -> bool:
        """Remove an active Onion Service via ``DEL_ONION``."""
        sid = service_id_or_host.strip().lower()
        if sid.endswith(".onion"):
            sid = sid[:-6]
        await self.connect()
        async with self._lock:
            code, _ = await self._send_command_unlocked(f"DEL_ONION {sid}")
            self._services.pop(sid, None)
            return code == 250

    async def rotate_circuits(self, *, force: bool = False) -> dict[str, Any]:
        """Request fresh Tor circuits via ``SIGNAL NEWNYM`` honoring cooldown."""
        now = time.time()
        elapsed = now - self._last_newnym_ts
        if (
            not force
            and self._last_newnym_ts > 0
            and elapsed < self.NEWNYM_COOLDOWN_SECONDS
        ):
            return {
                "rotated": False,
                "cooldown_remaining": round(self.NEWNYM_COOLDOWN_SECONDS - elapsed, 2),
            }
        await self.connect()
        async with self._lock:
            code, lines = await self._send_command_unlocked("SIGNAL NEWNYM")
            if code != 250:
                msg = f"SIGNAL NEWNYM failed ({code}): {lines}"
                raise TorControlError(msg)
            self._last_newnym_ts = time.time()
            return {"rotated": True, "cooldown_remaining": 0.0}

    async def get_status(self) -> dict[str, Any]:
        """Query Tor ControlPort bootstrap, circuit readiness, and active onion services."""
        try:
            await self.connect()
            async with self._lock:
                _, info_lines = await self._send_command_unlocked(
                    "GETINFO version status/bootstrap-phase status/circuit-established"
                )
            bootstrap = ""
            circuit_established = False
            version = self._tor_version or ""
            for line in info_lines:
                if line.startswith("version="):
                    version = line.split("=", 1)[1].strip()
                elif line.startswith("status/bootstrap-phase="):
                    bootstrap = line.split("=", 1)[1].strip()
                elif line.startswith("status/circuit-established="):
                    circuit_established = line.split("=", 1)[1].strip() == "1"
            return {
                "connected": True,
                "version": version,
                "bootstrap_phase": bootstrap,
                "circuit_established": circuit_established,
                "onion_services": [h.to_dict() for h in self._services.values()],
            }
        except Exception as exc:
            return {
                "connected": False,
                "error": str(exc),
                "circuit_established": False,
                "onion_services": [h.to_dict() for h in self._services.values()],
            }
