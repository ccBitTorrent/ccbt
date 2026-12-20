"""BEP 10 Secure P2P Messenger & Multiuser Room Sync Extension (``ut_ccbt_msg``)."""

from __future__ import annotations

import json
import struct
from typing import TYPE_CHECKING, Any, Callable, Optional

from ccbt.security.messaging import SecureEnvelopeV2
from ccbt.utils.logging_config import get_logger

if TYPE_CHECKING:
    from ccbt.messenger.service import P2PMessengerService

logger = get_logger(__name__)

EXTENSION_NAME = "ut_ccbt_msg"
MAX_MESSENGER_FRAME_BYTES = 256 * 1024  # 256 KiB BEP 10 safety cap

MSG_HELLO = 0x01
MSG_ENVELOPE = 0x02
MSG_ACK = 0x03
MSG_SYNC_REQ = 0x04
MSG_SYNC_RESP = 0x05
MSG_PRESENCE = 0x06


class MessengerExtension:
    """BEP 10 wire framing and handler for ``ut_ccbt_msg`` v2 (direct, rooms, DAG sync, presence)."""

    def __init__(
        self,
        messenger_service: Optional[P2PMessengerService] = None,
        *,
        send_frame_cb: Optional[Callable[[str, bytes], Any]] = None,
    ) -> None:
        """Initialize MessengerExtension."""
        self.messenger_service = messenger_service
        self.send_frame_cb = send_frame_cb
        self.peer_public_keys: dict[str, str] = {}
        self.peer_swarm_rooms: dict[str, list[str]] = {}

    @staticmethod
    def encode_frame(msg_type: int, payload: dict[str, Any]) -> bytes:
        """Encode ``[msg_type:u8][json_bytes]`` enforcing 256 KiB wire cap."""
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode(
            "utf-8"
        )
        frame = struct.pack("!B", msg_type & 0xFF) + body
        if len(frame) > MAX_MESSENGER_FRAME_BYTES:
            msg = (
                f"ut_ccbt_msg frame size ({len(frame)}) exceeds "
                f"{MAX_MESSENGER_FRAME_BYTES} bytes"
            )
            raise ValueError(msg)
        return frame

    @staticmethod
    def decode_frame(data: bytes) -> tuple[int, dict[str, Any]]:
        """Decode ``[msg_type:u8][json_bytes]``."""
        if not data:
            msg = "Empty ut_ccbt_msg frame"
            raise ValueError(msg)
        if len(data) > MAX_MESSENGER_FRAME_BYTES:
            msg = f"ut_ccbt_msg frame exceeds {MAX_MESSENGER_FRAME_BYTES} bytes"
            raise ValueError(msg)
        msg_type = data[0]
        payload = json.loads(data[1:].decode("utf-8")) if len(data) > 1 else {}
        if not isinstance(payload, dict):
            msg = "ut_ccbt_msg payload must be a JSON object"
            raise TypeError(msg)
        return msg_type, payload

    def build_hello(
        self,
        public_key_hex: str,
        *,
        swarm_rooms: Optional[list[str]] = None,
    ) -> bytes:
        """Build identity & swarm-room capability frame for BEP 10 peer."""
        doc: dict[str, Any] = {
            "v": 2,
            "public_key": public_key_hex.lower(),
            "ext": EXTENSION_NAME,
            "caps": ["rooms_v2", "dag_sync", "presence"],
        }
        if swarm_rooms:
            doc["swarm_rooms"] = list(swarm_rooms)
        return self.encode_frame(MSG_HELLO, doc)

    def build_envelope_frame(self, envelope: SecureEnvelopeV2) -> bytes:
        """Pack an E2EE ``SecureEnvelopeV2`` into a BEP 10 ``MSG_ENVELOPE`` frame."""
        return self.encode_frame(MSG_ENVELOPE, envelope.to_dict())

    def build_ack_frame(self, msg_id: str) -> bytes:
        """Pack a delivery receipt ``MSG_ACK`` frame."""
        return self.encode_frame(MSG_ACK, {"msg_id": msg_id})

    def build_sync_req_frame(
        self,
        room_id: str,
        *,
        since_lamport: int = 0,
        known_heads: Optional[list[str]] = None,
        limit: int = 64,
    ) -> bytes:
        """Pack an anti-entropy causal DAG ``MSG_SYNC_REQ`` frame."""
        return self.encode_frame(
            MSG_SYNC_REQ,
            {
                "room_id": room_id,
                "since_lamport": int(since_lamport),
                "known_heads": list(known_heads or []),
                "limit": max(1, min(int(limit), 128)),
            },
        )

    def build_sync_resp_frame(
        self,
        room_id: str,
        envelopes: list[dict[str, Any]],
        *,
        has_more: bool = False,
    ) -> bytes:
        """Pack an anti-entropy causal DAG ``MSG_SYNC_RESP`` frame."""
        return self.encode_frame(
            MSG_SYNC_RESP,
            {
                "room_id": room_id,
                "envelopes": envelopes,
                "has_more": bool(has_more),
            },
        )

    def build_presence_frame(self, signed_presence: dict[str, Any]) -> bytes:
        """Pack an Ed25519-signed ephemeral room ``MSG_PRESENCE`` frame."""
        return self.encode_frame(MSG_PRESENCE, signed_presence)

    async def handle_frame(self, peer_id: str, data: bytes) -> Optional[bytes]:
        """Process an incoming ``ut_ccbt_msg`` frame and optionally return reply frame."""
        msg_type, payload = self.decode_frame(data)
        if msg_type == MSG_HELLO:
            pk = str(payload.get("public_key", "")).lower()
            if len(pk) == 64:
                self.peer_public_keys[peer_id] = pk
                s_rooms = payload.get("swarm_rooms")
                if isinstance(s_rooms, list):
                    self.peer_swarm_rooms[peer_id] = [str(r) for r in s_rooms if r]
                if self.messenger_service is not None:
                    self.messenger_service.register_online_peer(pk, peer_id)
            return None

        if msg_type == MSG_ENVELOPE and self.messenger_service is not None:
            env = SecureEnvelopeV2.from_dict(payload)
            accepted = await self.messenger_service.receive_envelope(
                env, transport="bep10"
            )
            if accepted:
                return self.build_ack_frame(env.msg_id)
            return None

        if msg_type == MSG_ACK and self.messenger_service is not None:
            ack_id = str(payload.get("msg_id", ""))
            if ack_id:
                self.messenger_service.acknowledge_delivery(ack_id, transport="bep10")
            return None

        if msg_type == MSG_SYNC_REQ and self.messenger_service is not None:
            peer_pk = self.peer_public_keys.get(peer_id)
            resp = self.messenger_service.handle_sync_request(payload, peer_pk=peer_pk)
            if resp is None:
                return None
            return self.build_sync_resp_frame(
                resp["room_id"],
                resp["envelopes"],
                has_more=resp.get("has_more", False),
            )

        if msg_type == MSG_SYNC_RESP and self.messenger_service is not None:
            await self.messenger_service.ingest_sync_response(
                payload, transport="bep10_sync"
            )
            return None

        if msg_type == MSG_PRESENCE and self.messenger_service is not None:
            self.messenger_service.receive_presence(payload)
            return None

        return None
