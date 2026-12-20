"""Multiuser Chatroom Governance, Roles/ACLs, Signed Invites (``ccbt-room://``), and Causal DAG.

Implements decentralized multiuser group cryptography & authorization inspired by:
- Matrix Megolm / Signal Sender Keys (epoch-rotated sender ratchets & post-kick rekeying)
- Cwtch Hybrid Groups (signed Genesis descriptors, blinded relay tags, Tor v3 ``.onion`` hubs)
- Briar Private Groups (causal parent-hash DAG & deterministic role/moderation enforcement)
- Berty Swarm Rooms (deterministic rooms derived from torrent ``info_hash`` or XET ``workspace_id``)
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Optional

from blake3 import blake3

if TYPE_CHECKING:
    from ccbt.security.key_manager import Ed25519KeyManager

ROOM_INVITE_SCHEME = "ccbt-room://"
MAX_DAG_PARENTS = 4


class RoomRole(str, Enum):
    """Hierarchical room membership roles."""

    OWNER = "owner"
    ADMIN = "admin"
    MODERATOR = "moderator"
    MEMBER = "member"
    READONLY = "readonly"
    BANNED = "banned"


ROLE_RANK: dict[str, int] = {
    RoomRole.OWNER.value: 40,
    RoomRole.ADMIN.value: 30,
    RoomRole.MODERATOR.value: 20,
    RoomRole.MEMBER.value: 10,
    RoomRole.READONLY.value: 5,
    RoomRole.BANNED.value: 0,
}


def get_role_rank(role: Optional[str]) -> int:
    """Return numeric privilege rank for ``role`` (0 if unknown/banned)."""
    if not role:
        return 0
    return ROLE_RANK.get(role.strip().lower(), 0)


class RoomAuthError(PermissionError):
    """Raised when a sender lacks authorization for a room control or chat action."""


@dataclass
class RoomGenesis:
    """Cryptographically signed immutable anchor for a multiuser chatroom."""

    room_id: str
    name: str
    room_type: str  # "group" | "workspace" | "swarm" | "onion"
    creator_pk: str
    created_at: float
    topic: str = ""
    workspace_id: Optional[str] = None
    info_hash_hex: Optional[str] = None
    onion_hub_url: Optional[str] = None
    relay_urls: list[str] = field(default_factory=list)
    signature: str = ""
    version: int = 2

    def canonical_transcript(self) -> bytes:
        """Build domain-separated signing transcript for ``creator_pk``."""
        doc = {
            "created_at": round(self.created_at, 6),
            "creator_pk": self.creator_pk.lower(),
            "info_hash_hex": self.info_hash_hex or "",
            "name": self.name,
            "onion_hub_url": self.onion_hub_url or "",
            "relay_urls": list(self.relay_urls),
            "room_id": self.room_id,
            "room_type": self.room_type,
            "topic": self.topic,
            "v": self.version,
            "workspace_id": self.workspace_id or "",
        }
        return b"ccbt-room-genesis-v2:" + json.dumps(
            doc, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")

    def sign(self, key_manager: Ed25519KeyManager) -> RoomGenesis:
        """Sign genesis descriptor with local Ed25519 key."""
        self.signature = key_manager.sign_message(self.canonical_transcript()).hex()
        return self

    def verify(self, key_manager: Ed25519KeyManager) -> bool:
        """Verify Ed25519 signature against ``creator_pk``."""
        if not self.signature or len(self.creator_pk) != 64:
            return False
        try:
            sig_bytes = bytes.fromhex(self.signature)
            pub_bytes = bytes.fromhex(self.creator_pk)
            return key_manager.verify_signature(
                self.canonical_transcript(), sig_bytes, pub_bytes
            )
        except Exception:
            return False

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible dictionary."""
        return {
            "v": self.version,
            "room_id": self.room_id,
            "name": self.name,
            "room_type": self.room_type,
            "creator_pk": self.creator_pk.lower(),
            "created_at": round(self.created_at, 6),
            "topic": self.topic,
            "workspace_id": self.workspace_id,
            "info_hash_hex": self.info_hash_hex,
            "onion_hub_url": self.onion_hub_url,
            "relay_urls": list(self.relay_urls),
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RoomGenesis:
        """Deserialize ``RoomGenesis`` from dictionary."""
        return cls(
            version=int(data.get("v", 2)),
            room_id=str(data["room_id"]),
            name=str(data.get("name", data["room_id"])),
            room_type=str(data.get("room_type", "group")),
            creator_pk=str(data.get("creator_pk", "")).lower(),
            created_at=float(data.get("created_at", 0.0)),
            topic=str(data.get("topic", "")),
            workspace_id=data.get("workspace_id"),
            info_hash_hex=data.get("info_hash_hex"),
            onion_hub_url=data.get("onion_hub_url"),
            relay_urls=list(data.get("relay_urls") or []),
            signature=str(data.get("signature", "")),
        )


def derive_swarm_room_credentials(
    swarm_identifier: str,
    *,
    magic_domain_secret: Optional[bytes] = None,
) -> tuple[str, bytes]:
    """Derive deterministic ``(room_id, epoch_0_secret)`` for a torrent or XET swarm room.

    When ``magic_domain_secret`` is supplied (e.g., from a custom XET magic profile),
    the swarm room's epoch secret is cryptographically bound to that secret so peers
    without the custom magic cannot decrypt swarm chat!
    """
    norm = swarm_identifier.strip().lower()
    if not norm:
        msg = "Swarm identifier (info_hash or workspace_id) cannot be empty"
        raise ValueError(msg)
    id_material = b"ccbt-swarm-room-id-v2:" + norm.encode("utf-8")
    material = b"ccbt-swarm-epoch-secret-v2:" + norm.encode("utf-8")
    if magic_domain_secret and len(magic_domain_secret) == 32:
        room_id = (
            "swarm-" + blake3(id_material, key=magic_domain_secret).hexdigest()[:24]
        )
        epoch_secret = blake3(material, key=magic_domain_secret).digest()
    else:
        room_id = "swarm-" + blake3(id_material).hexdigest()[:24]
        epoch_secret = blake3(material).digest()
    return room_id, epoch_secret


def derive_swarm_sender_seed(epoch_secret: bytes, sender_pk_hex: str) -> bytes:
    """Derive deterministic initial Sender Key seed for ``sender_pk_hex`` in an open swarm room."""
    if len(epoch_secret) != 32:
        msg = "epoch_secret must be 32 bytes"
        raise ValueError(msg)
    return blake3(
        f"ccbt-swarm-sender-seed-v2:{sender_pk_hex.lower()}".encode(),
        key=epoch_secret,
    ).digest()


def encode_room_invite_uri(
    key_manager: Ed25519KeyManager,
    *,
    room_id: str,
    name: str,
    room_type: str,
    epoch: int,
    epoch_secret: bytes,
    role: str = RoomRole.MEMBER.value,
    topic: str = "",
    relay_urls: Optional[list[str]] = None,
    onion_hub_url: Optional[str] = None,
    workspace_id: Optional[str] = None,
    info_hash_hex: Optional[str] = None,
    genesis: Optional[dict[str, Any]] = None,
    ttl_seconds: int = 604800,
) -> str:
    """Create an Ed25519-signed ``ccbt-room://<base64url>`` multiuser room invite URI."""
    now = round(time.time(), 6)
    inviter_pk = key_manager.get_public_key_hex().lower()
    core = {
        "epoch": int(epoch),
        "epoch_secret_hex": epoch_secret.hex(),
        "expires_at": round(now + max(60, ttl_seconds), 6),
        "genesis": genesis or {},
        "info_hash_hex": info_hash_hex or "",
        "inviter_pk": inviter_pk,
        "issued_at": now,
        "name": name,
        "onion_hub_url": onion_hub_url or "",
        "relay_urls": list(relay_urls or []),
        "role": role,
        "room_id": room_id,
        "room_type": room_type,
        "topic": topic,
        "v": 2,
        "workspace_id": workspace_id or "",
    }
    transcript = b"ccbt-room-invite-v2:" + json.dumps(
        core, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    sig_hex = key_manager.sign_message(transcript).hex()
    full_doc = {**core, "signature": sig_hex}
    raw = json.dumps(full_doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{ROOM_INVITE_SCHEME}{token}"


def decode_and_verify_room_invite_uri(
    uri: str, key_manager: Ed25519KeyManager
) -> dict[str, Any]:
    """Parse and verify Ed25519 signature & expiration on a ``ccbt-room://`` invite URI."""
    cleaned = uri.strip()
    if not cleaned.startswith(ROOM_INVITE_SCHEME):
        msg = f"Invalid room invite URI scheme (expected {ROOM_INVITE_SCHEME})"
        raise ValueError(msg)
    b64_part = cleaned[len(ROOM_INVITE_SCHEME) :]
    padding = "=" * ((4 - len(b64_part) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode((b64_part + padding).encode("ascii"))
        doc = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        msg = f"Malformed ccbt-room:// invite payload: {exc}"
        raise ValueError(msg) from exc

    sig_hex = str(doc.get("signature", ""))
    inviter_pk = str(doc.get("inviter_pk", "")).lower()
    if len(inviter_pk) != 64 or not sig_hex:
        msg = "Room invite missing inviter_pk or signature"
        raise ValueError(msg)

    core = {k: v for k, v in doc.items() if k != "signature"}
    transcript = b"ccbt-room-invite-v2:" + json.dumps(
        core, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    if not key_manager.verify_signature(
        transcript, bytes.fromhex(sig_hex), bytes.fromhex(inviter_pk)
    ):
        msg = "Invalid Ed25519 signature on ccbt-room:// invite URI"
        raise RoomAuthError(msg)

    expires_at = float(doc.get("expires_at", 0.0))
    if expires_at and time.time() > expires_at:
        msg = "Room invite URI has expired"
        raise RoomAuthError(msg)

    return doc


class RoomStateReducer:
    """Validates room control & content events against member roles and causal rules."""

    @staticmethod
    def check_event_authorized(
        *,
        room_type: str,
        sender_pk: str,
        sender_role: Optional[str],
        sender_status: Optional[str],
        payload: dict[str, Any],
        target_current_role: Optional[str] = None,
        original_msg_sender_pk: Optional[str] = None,
        original_author_role: Optional[str] = None,
    ) -> None:
        """Raise ``RoomAuthError`` if ``sender_pk`` is unauthorized for ``payload``."""
        event_type = str(payload.get("type", "chat.text"))
        norm_sender = sender_pk.lower()

        if sender_status == "banned" or sender_role == RoomRole.BANNED.value:
            msg = f"Sender {norm_sender[:16]} is banned in this room"
            raise RoomAuthError(msg)

        # Open swarm rooms default unknown active swarm peers to MEMBER unless banned
        effective_role = sender_role or (
            RoomRole.MEMBER.value if room_type == "swarm" else None
        )

        if event_type in {"room.genesis"}:
            return

        if event_type == "room.member_join":
            # Joins carry a signed invite token verified separately or swarm membership
            return

        if event_type == "room.member_leave":
            if effective_role is None:
                msg = f"Non-member {norm_sender[:16]} cannot leave room"
                raise RoomAuthError(msg)
            return

        rank = get_role_rank(effective_role)
        if rank <= 0:
            msg = f"Sender {norm_sender[:16]} is not an authorized member of this room"
            raise RoomAuthError(msg)

        # Read-only members cannot post chat or control events
        if effective_role == RoomRole.READONLY.value:
            msg = f"Read-only member {norm_sender[:16]} cannot publish {event_type}"
            raise RoomAuthError(msg)

        # Moderation & governance events
        if event_type == "room.member_invite":
            if rank < ROLE_RANK[RoomRole.ADMIN.value]:
                msg = "Only room owner or admin can issue member invites"
                raise RoomAuthError(msg)
            return

        if event_type == "room.member_kick":
            target_rank = get_role_rank(target_current_role)
            if rank < ROLE_RANK[RoomRole.MODERATOR.value] or rank <= target_rank:
                msg = "Insufficient role rank to kick target member"
                raise RoomAuthError(msg)
            return

        if event_type == "room.member_ban":
            target_rank = get_role_rank(target_current_role)
            if rank < ROLE_RANK[RoomRole.ADMIN.value] or rank <= target_rank:
                msg = "Insufficient role rank to ban target member"
                raise RoomAuthError(msg)
            return

        if event_type == "room.role_change":
            new_role = str(payload.get("new_role", RoomRole.MEMBER.value)).lower()
            new_rank = get_role_rank(new_role)
            target_rank = get_role_rank(target_current_role)
            if rank < ROLE_RANK[RoomRole.ADMIN.value]:
                msg = "Only owner or admin can change member roles"
                raise RoomAuthError(msg)
            if (
                new_role == RoomRole.OWNER.value
                and effective_role != RoomRole.OWNER.value
            ):
                msg = "Only current room owner can transfer ownership"
                raise RoomAuthError(msg)
            if effective_role != RoomRole.OWNER.value and (
                target_rank >= rank or new_rank >= rank
            ):
                msg = "Admins cannot modify peers of equal/higher rank or promote to admin/owner"
                raise RoomAuthError(msg)
            return

        if event_type in {"room.epoch_rotate", "room.topic", "room.pin"}:
            if rank < ROLE_RANK[RoomRole.ADMIN.value]:
                msg = f"Event {event_type} requires admin or owner role"
                raise RoomAuthError(msg)
            return

        if event_type == "chat.edit":
            if original_msg_sender_pk and original_msg_sender_pk.lower() != norm_sender:
                msg = "Only the original message author can edit a message"
                raise RoomAuthError(msg)
            return

        if event_type == "chat.redact":
            if original_msg_sender_pk and original_msg_sender_pk.lower() == norm_sender:
                return
            author_rank = get_role_rank(original_author_role)
            if rank >= ROLE_RANK[RoomRole.MODERATOR.value] and (
                effective_role == RoomRole.OWNER.value or rank > author_rank
            ):
                return
            msg = "Insufficient permission to redact another member's message"
            raise RoomAuthError(msg)
