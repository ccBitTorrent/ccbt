"""Tor v3 ``.onion`` & Loopback Multiuser Room Hub (Cwtch-Style Metadata-Private Group Hub).

Exposes a lightweight async HTTP/JSON blind mailbox + ``ut_ccbt_msg`` sync endpoint bound ONLY
to ``127.0.0.1:<ephemeral_port>`` so it can be published as a Tor v3 Onion Service via
``TorController.add_onion_service(local_port, virtual_port=...)``.

Because the hub speaks the exact same ``/v1/mailbox/<blind_tag>`` protocol as ``SecureRelayClient``,
room members connect to ``http://<56-char>.onion:<port>`` over isolated Tor circuits (``rdns=True``,
``IsolateSOCKSAuth`` per ``room_id``), storing and fetching ONLY opaque ``SecureEnvelopeV2`` blobs
under epoch-blinded tags!
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any, Optional

from aiohttp import web

from ccbt.messenger.relay import LoopbackRelayHub
from ccbt.utils.logging_config import get_logger

if TYPE_CHECKING:
    from ccbt.proxy.tor_controller import OnionServiceHandle, TorController

logger = get_logger(__name__)


class OnionRoomHub:
    """Self-hosted loopback/Tor-Hidden-Service blind E2EE group hub."""

    def __init__(
        self,
        *,
        hub_id: str = "onion-rooms",
        bind_host: str = "127.0.0.1",
        bind_port: int = 0,
        ttl_seconds: int = 604800,
    ) -> None:
        """Initialize loopback/onion room hub."""
        self.hub_id = hub_id
        self.bind_host = bind_host
        self.bind_port = int(bind_port)
        self.ttl_seconds = ttl_seconds

        self._app: Optional[web.Application] = None
        self._runner: Optional[web.AppRunner] = None
        self._site: Optional[web.TCPSite] = None
        self.bound_port: int = 0
        self.onion_handle: Optional[OnionServiceHandle] = None
        # Non-destructive room backlog indexed by blind tag so multiple room members
        # can pull the same encrypted room envelope (unlike 1:1 pop-once mailboxes!)
        self._room_logs: dict[str, list[dict[str, Any]]] = {}

    @property
    def endpoint_url(self) -> Optional[str]:
        """Return ``http://<v3>.onion:<vport>`` if Tor Hidden Service is active, else loopback URL."""
        if self.onion_handle is not None:
            return f"http://{self.onion_handle.onion_host}:{self.onion_handle.virtual_port}"
        if self.bound_port > 0:
            return f"http://{self.bind_host}:{self.bound_port}"
        return None

    async def start(
        self,
        *,
        tor_controller: Optional[TorController] = None,
        virtual_port: int = 8765,
        private_key_blob: Optional[str] = None,
    ) -> str:
        """Start local ``127.0.0.1`` HTTP hub and optionally publish Tor v3 ``.onion`` service."""
        if self._runner is None:
            app = web.Application(client_max_size=2 * 1024 * 1024)
            app.router.add_post("/v1/mailbox/{tag}", self._handle_post_mailbox)
            app.router.add_get("/v1/mailbox/{tag}", self._handle_get_mailbox)
            app.router.add_get("/health", self._handle_health)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, self.bind_host, self.bind_port)
            await site.start()
            self._app = app
            self._runner = runner
            self._site = site

            sockets = getattr(site._server, "sockets", []) if site._server else []  # noqa: SLF001
            if sockets:
                self.bound_port = int(sockets[0].getsockname()[1])
            else:
                self.bound_port = self.bind_port

        if tor_controller is not None and self.onion_handle is None:
            self.onion_handle = await tor_controller.add_onion_service(
                self.bound_port,
                virtual_port=virtual_port,
                private_key_blob=private_key_blob,
                purpose="onion_room_hub",
            )

        return self.endpoint_url or ""

    async def stop(self, *, tor_controller: Optional[TorController] = None) -> None:
        """Tear down Tor v3 Onion Service (if any) and stop local HTTP server."""
        if self.onion_handle is not None and tor_controller is not None:
            with contextlib.suppress(Exception):
                await tor_controller.remove_onion_service(self.onion_handle.service_id)
        self.onion_handle = None
        if self._runner is not None:
            with contextlib.suppress(Exception):
                await self._runner.cleanup()
        self._runner = None
        self._site = None
        self._app = None
        self.bound_port = 0

    async def _handle_health(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "onion": self.onion_handle.onion_host if self.onion_handle else None,
                "mailboxes": len(self._room_logs),
            }
        )

    async def _handle_post_mailbox(self, request: web.Request) -> web.Response:
        tag = request.match_info.get("tag", "").strip()
        if not tag or len(tag) > 128:
            return web.json_response({"error": "invalid tag"}, status=400)
        data = await request.json()
        if not isinstance(data, dict) or "msg_id" not in data:
            return web.json_response({"error": "invalid envelope"}, status=400)

        log = self._room_logs.setdefault(tag, [])
        mid = str(data["msg_id"])
        if not any(item.get("msg_id") == mid for item in log):
            log.append(data)
            if len(log) > 2048:
                del log[: len(log) - 2048]
        # Mirror to LoopbackRelayHub for unified inspection if needed
        LoopbackRelayHub.push(self.hub_id, tag, data, ttl_seconds=self.ttl_seconds)
        return web.json_response({"stored": True, "msg_id": mid}, status=201)

    async def _handle_get_mailbox(self, request: web.Request) -> web.Response:
        tag = request.match_info.get("tag", "").strip()
        # Non-destructive read so ALL members of a multiuser room can pull the ciphertext!
        envelopes = list(self._room_logs.get(tag, []))
        return web.json_response({"envelopes": envelopes})
