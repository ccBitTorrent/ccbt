"""Unified End-to-End Encrypted P2P Messenger Service."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from blake3 import blake3

from ccbt.extensions.messenger import MessengerExtension
from ccbt.messenger.attachments import AttachmentManager
from ccbt.messenger.relay import SecureRelayClient
from ccbt.messenger.store import EncryptedMessageStore
from ccbt.messenger.workspace_bridge import LiveWorkspaceBridge
from ccbt.security.key_manager import Ed25519KeyManager
from ccbt.security.messaging import (
    MessengerCryptoV2,
    SecureEnvelopeV2,
    SecureMessageError,
)
from ccbt.storage.xet_magic import get_xet_magic_registry
from ccbt.utils.logging_config import get_logger

if TYPE_CHECKING:
    from ccbt.models import Config
    from ccbt.protocols.ipfs import IPFSProtocol

logger = get_logger(__name__)


class P2PMessengerService:
    """High-level E2EE P2P Messenger orchestrating crypto, transports, attachments & XET updates."""

    def __init__(
        self,
        config: Optional[Config] = None,
        *,
        base_dir: Optional[Path] = None,
        key_manager: Optional[Ed25519KeyManager] = None,
        ipfs_protocol: Optional[IPFSProtocol] = None,
    ) -> None:
        """Initialize P2PMessengerService."""
        self.config = config
        msg_cfg = getattr(config, "messenger", None)
        self.base_dir = (
            base_dir.expanduser().resolve()
            if base_dir is not None
            else (Path.home() / ".ccbt" / "messenger")
        )
        self.base_dir.mkdir(parents=True, exist_ok=True)

        keys_dir = self.base_dir / "keys"
        self.key_manager = key_manager or Ed25519KeyManager(key_dir=keys_dir)
        self.key_manager.get_or_create_keypair()

        cipher_suite = (
            str(getattr(msg_cfg, "cipher_suite", "chacha20_poly1305"))
            if msg_cfg
            else "chacha20_poly1305"
        )
        enable_fs = (
            bool(getattr(msg_cfg, "enable_forward_secrecy", True)) if msg_cfg else True
        )
        self.require_allowlist_contacts = (
            bool(getattr(msg_cfg, "require_allowlist_contacts", False))
            if msg_cfg
            else False
        )
        self.enable_direct_bep10 = (
            bool(getattr(msg_cfg, "enable_direct_bep10", True)) if msg_cfg else True
        )
        self.enable_webrtc_datachannel = (
            bool(getattr(msg_cfg, "enable_webrtc_datachannel", True))
            if msg_cfg
            else True
        )
        self.enable_workspace_gossip = (
            bool(getattr(msg_cfg, "enable_workspace_gossip", True)) if msg_cfg else True
        )
        self.enable_live_file_updates = (
            bool(getattr(msg_cfg, "enable_live_file_updates", True))
            if msg_cfg
            else True
        )
        self.auto_accept_workspace_invites = (
            bool(getattr(msg_cfg, "auto_accept_workspace_invites", False))
            if msg_cfg
            else False
        )
        self.attachment_transport = (
            str(getattr(msg_cfg, "attachment_transport", "auto")) if msg_cfg else "auto"
        )
        self.inline_attachment_max_bytes = (
            int(getattr(msg_cfg, "inline_attachment_max_bytes", 32768))
            if msg_cfg
            else 32768
        )
        self.max_attachment_size_mb = (
            int(getattr(msg_cfg, "max_attachment_size_mb", 1024)) if msg_cfg else 1024
        )
        self.encrypt_attachments = (
            bool(getattr(msg_cfg, "encrypt_attachments", True)) if msg_cfg else True
        )
        retention_days = (
            int(getattr(msg_cfg, "history_retention_days", 90)) if msg_cfg else 90
        )
        encrypt_history = (
            bool(getattr(msg_cfg, "encrypt_local_history", True)) if msg_cfg else True
        )
        auto_pin_ipfs = (
            bool(getattr(msg_cfg, "auto_pin_ipfs_attachments", True))
            if msg_cfg
            else True
        )

        self.crypto = MessengerCryptoV2(
            self.key_manager,
            cipher_suite=cipher_suite,
            enable_forward_secrecy=enable_fs,
        )
        self.store = EncryptedMessageStore(
            self.base_dir / "messages.db",
            master_secret=self.key_manager.get_private_key_bytes(),
            encrypt_at_rest=encrypt_history,
            ephemeral=(retention_days == 0),
        )
        if retention_days > 0:
            self.store.prune_expired(retention_days)

        saved_skeys = self.store.load_state("sender_keys")
        if saved_skeys:
            self.crypto.import_sender_keys(saved_skeys)

        self.attachments = AttachmentManager(
            self.base_dir / "cas",
            ipfs_protocol=ipfs_protocol,
            cipher_suite=cipher_suite,
            auto_pin_ipfs=auto_pin_ipfs,
        )
        self.relay = SecureRelayClient(
            enable_secure_relay=bool(getattr(msg_cfg, "enable_secure_relay", False))
            if msg_cfg
            else False,
            relay_urls=list(getattr(msg_cfg, "secure_relay_urls", []))
            if msg_cfg
            else [],
            auth_token=getattr(msg_cfg, "secure_relay_auth_token", None)
            if msg_cfg
            else None,
            secure_relay_only=bool(getattr(msg_cfg, "secure_relay_only", False))
            if msg_cfg
            else False,
            trusted_relay_peers=list(getattr(msg_cfg, "trusted_relay_peers", []))
            if msg_cfg
            else [],
            enable_dht_offline_inbox=bool(
                getattr(msg_cfg, "enable_dht_offline_inbox", True)
            )
            if msg_cfg
            else True,
            offline_store_backend=str(getattr(msg_cfg, "offline_store_backend", "auto"))
            if msg_cfg
            else "auto",
            offline_ttl_seconds=int(getattr(msg_cfg, "offline_ttl_seconds", 604800))
            if msg_cfg
            else 604800,
            ipfs_protocol=ipfs_protocol,
        )
        self.workspace_bridge = LiveWorkspaceBridge(self)
        self.extension = MessengerExtension(self)

        # Online peer transport hooks: pubkey_hex -> peer_id / direct callback
        self._online_peers: dict[str, str] = {}
        self._direct_peer_handlers: dict[str, Callable[[SecureEnvelopeV2], Any]] = {}
        self._event_listeners: list[Callable[[str, dict[str, Any]], Any]] = []
        self._started = False

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        """Start messenger background services."""
        self._started = True

    async def stop(self) -> None:
        """Persist state and stop messenger services."""
        self._started = False
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())

    def set_ipfs_protocol(self, ipfs_protocol: Optional[IPFSProtocol]) -> None:
        """Attach active IPFSProtocol instance for encrypted CID attachments & offline inbox."""
        self.attachments.ipfs_protocol = ipfs_protocol
        self.relay.ipfs_protocol = ipfs_protocol

    def add_event_listener(
        self, callback: Callable[[str, dict[str, Any]], Any]
    ) -> None:
        """Register listener ``callback(event_name, data)`` for live UI / IPC push."""
        if callback not in self._event_listeners:
            self._event_listeners.append(callback)

    def _emit_event(self, event_name: str, data: dict[str, Any]) -> None:
        for cb in list(self._event_listeners):
            try:
                cb(event_name, data)
            except Exception as exc:
                logger.debug("Messenger event listener failed: %s", exc)

    # --------------------------------------------------------- identity/status
    @property
    def public_key_hex(self) -> str:
        """Return local 64-hex Ed25519 identity public key."""
        return self.key_manager.get_public_key_hex().lower()

    @property
    def safety_fingerprint(self) -> str:
        """Return human-verifiable 8-group safety fingerprint of local Ed25519 identity."""
        digest = hashlib.sha256(self.key_manager.get_public_key_bytes()).hexdigest()
        return "-".join(digest[i : i + 4].upper() for i in range(0, 32, 4))

    def get_identity(self) -> dict[str, Any]:
        """Return local messenger identity card & relay/DHT inbox metadata."""
        pk_bytes = self.key_manager.get_public_key_bytes()
        tag = blake3(b"ccbt-relay-tag:" + pk_bytes).hexdigest()[:32]
        bep44 = SecureRelayClient.compute_bep44_inbox_target(pk_bytes).hex()
        return {
            "public_key": self.public_key_hex,
            "safety_fingerprint": self.safety_fingerprint,
            "relay_mailbox_tag": tag,
            "bep44_inbox_target": bep44,
            "cipher_suite": self.crypto.cipher_suite,
            "forward_secrecy": self.crypto.enable_forward_secrecy,
            "secure_relay_only": self.relay.secure_relay_only,
        }

    def get_status(self) -> dict[str, Any]:
        """Return comprehensive messenger, relay, room, and XET magic status."""
        rooms = self.store.list_rooms()
        contacts = self.store.list_contacts()
        unread_total = sum(int(r.get("unread_count", 0)) for r in rooms)
        magic_info = get_xet_magic_registry().get_status()
        return {
            "enabled": True,
            "started": self._started,
            "identity": self.get_identity(),
            "contacts_count": len(contacts),
            "rooms_count": len(rooms),
            "unread_total": unread_total,
            "online_peers_count": len(self._online_peers)
            + len(self._direct_peer_handlers),
            "require_allowlist_contacts": self.require_allowlist_contacts,
            "enable_direct_bep10": self.enable_direct_bep10
            and self.relay.allows_direct_transport,
            "enable_webrtc_datachannel": self.enable_webrtc_datachannel
            and self.relay.allows_direct_transport,
            "enable_workspace_gossip": self.enable_workspace_gossip,
            "enable_live_file_updates": self.enable_live_file_updates,
            "attachment_transport": self.attachment_transport,
            "encrypt_attachments": self.encrypt_attachments,
            "relay": self.relay.get_status(),
            "xet_magic": magic_info,
        }

    # ------------------------------------------------------ peer wiring
    def register_online_peer(self, public_key_hex: str, peer_id: str) -> None:
        """Mark a peer Ed25519 key as online on BEP 10 ``peer_id``."""
        pk = public_key_hex.lower().strip()
        self._online_peers[pk] = peer_id
        self.store.touch_contact_seen(pk)

    def connect_direct_peer(
        self,
        peer_public_key_hex: str,
        handler: Callable[[SecureEnvelopeV2], Any],
    ) -> None:
        """Register a direct transport delivery handler for ``peer_public_key_hex``."""
        self._direct_peer_handlers[peer_public_key_hex.lower().strip()] = handler

    def acknowledge_delivery(self, msg_id: str, *, transport: str = "bep10") -> None:
        """Mark outbound ``msg_id`` as delivered."""
        self.store.update_message_status(msg_id, "delivered", transport=transport)
        self._emit_event(
            "message_delivered", {"msg_id": msg_id, "transport": transport}
        )

    # ------------------------------------------------------ contacts & rooms
    @staticmethod
    def direct_room_id(pk_a: str, pk_b: str) -> str:
        """Compute deterministic room_id for a 1:1 conversation."""
        ordered = ":".join(sorted([pk_a.lower().strip(), pk_b.lower().strip()]))
        return "dm-" + blake3(ordered.encode("utf-8")).hexdigest()[:20]

    def add_contact(
        self,
        public_key_hex: str,
        alias: str,
        *,
        trusted: bool = True,
        notes: str = "",
        relay_hints: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Add or update a verified Ed25519 contact and ensure a 1:1 room exists."""
        pk = public_key_hex.lower().strip()
        if len(pk) != 64:
            msg = "Contact public_key must be 64 hex characters (32-byte Ed25519 key)"
            raise ValueError(msg)
        bytes.fromhex(pk)  # validate hex
        contact = self.store.upsert_contact(
            pk,
            alias.strip() or f"peer-{pk[:8]}",
            trusted=trusted,
            notes=notes,
            relay_hints=relay_hints,
        )
        if pk != self.public_key_hex:
            rid = self.direct_room_id(self.public_key_hex, pk)
            self.store.upsert_room(
                rid,
                contact["alias"],
                room_type="direct",
                members=[self.public_key_hex, pk],
            )
        return contact

    def remove_contact(self, public_key_hex: str) -> bool:
        """Delete a contact by Ed25519 public key hex."""
        return self.store.remove_contact(public_key_hex)

    def list_contacts(self) -> list[dict[str, Any]]:
        """List all contacts."""
        return self.store.list_contacts()

    async def create_room(
        self,
        name: str,
        *,
        members: Optional[list[str]] = None,
        workspace_id: Optional[str] = None,
        room_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create a multi-peer or XET workspace room and distribute our Sender Key."""
        rid = room_id or f"room-{uuid.uuid4().hex[:16]}"
        member_pks = sorted(
            {
                self.public_key_hex,
                *[m.lower().strip() for m in (members or []) if len(m.strip()) == 64],
            }
        )
        magic_pid = (
            get_xet_magic_registry().resolve(workspace_id).profile_id
            if workspace_id
            else get_xet_magic_registry().get_default().profile_id
        )
        room = self.store.upsert_room(
            rid,
            name.strip() or rid,
            room_type="workspace" if workspace_id else "group",
            workspace_id=workspace_id,
            magic_profile_id=magic_pid,
            members=member_pks,
        )
        own_sk = self.crypto.get_or_create_own_sender_key(rid)
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())

        # Distribute our 32-byte Sender Key 1:1 to every room member over E2EE
        dist_body = {
            "type": "room.sender_key",
            "room_id": rid,
            "room_name": room["name"],
            "room_type": room["room_type"],
            "workspace_id": workspace_id,
            "members": member_pks,
            "sender_key_hex": own_sk.hex(),
        }
        for peer_pk in member_pks:
            if peer_pk != self.public_key_hex:
                await self._send_direct_payload(
                    peer_pk,
                    dist_body,
                    room_id=rid,
                    content_type="application/vnd.ccbt.sender-key+json",
                    persist_local=False,
                )
        return room

    def list_rooms(self) -> list[dict[str, Any]]:
        """List all 1:1 and workspace/group rooms."""
        return self.store.list_rooms()

    def list_messages(
        self, room_id: Optional[str] = None, *, limit: int = 100
    ) -> list[dict[str, Any]]:
        """List decrypted messages for ``room_id``."""
        return self.store.list_messages(room_id, limit=limit)

    def mark_read(self, room_id: str) -> None:
        """Reset unread count on ``room_id``."""
        self.store.mark_room_read(room_id)

    # ------------------------------------------------------ sending & routing
    async def _route_envelope(
        self,
        envelope: SecureEnvelopeV2,
        *,
        recipient_pk_hex: Optional[str] = None,
    ) -> tuple[str, str]:
        """Deliver ``envelope`` honoring ``secure_relay_only`` privacy rules."""
        peer_hints: list[str] = []
        if recipient_pk_hex:
            contact = self.store.get_contact(recipient_pk_hex)
            if contact:
                peer_hints = list(contact.get("relay_hints", []))

        # 1. Direct P2P path (ONLY if secure_relay_only is False!)
        if (
            recipient_pk_hex
            and self.enable_direct_bep10
            and self.relay.allows_direct_transport
            and recipient_pk_hex in self._direct_peer_handlers
        ):
            handler = self._direct_peer_handlers[recipient_pk_hex]
            res = handler(envelope)
            if hasattr(res, "__await__"):
                await res
            return ("bep10_direct", "delivered")

        # 2. Blind Secure Relay (preferred / mandatory when secure_relay_only=True)
        if self.relay.enable_secure_relay:
            relayed = await self.relay.push_envelope(
                envelope, extra_relay_urls=peer_hints
            )
            if relayed:
                return ("secure_relay", "relayed")

        # 3. If secure_relay_only is True and relay failed, NEVER leak IP via direct/DHT
        if self.relay.secure_relay_only:
            return ("secure_relay_blocked", "queued_relay_only")

        # 4. Offline encrypted inbox (IPFS + BEP 44 pointer / mailbox)
        offline_info = await self.relay.stage_offline_envelope(envelope)
        if offline_info:
            return (str(offline_info.get("backend", "offline")), "staged_offline")

        return ("local_outbox", "queued")

    async def _send_direct_payload(
        self,
        recipient_pk_hex: str,
        payload: dict[str, Any],
        *,
        room_id: Optional[str] = None,
        content_type: str = "application/json",
        persist_local: bool = True,
    ) -> dict[str, Any]:
        rcpt_hex = recipient_pk_hex.lower().strip()
        rcpt_bytes = bytes.fromhex(rcpt_hex)
        rid = room_id or self.direct_room_id(self.public_key_hex, rcpt_hex)

        if self.store.get_room(rid) is None:
            contact = self.store.get_contact(rcpt_hex)
            alias = contact["alias"] if contact else f"peer-{rcpt_hex[:8]}"
            self.store.upsert_room(
                rid, alias, room_type="direct", members=[self.public_key_hex, rcpt_hex]
            )

        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        env = self.crypto.encrypt_direct_envelope(
            raw, rcpt_bytes, room_id=rid, content_type=content_type
        )
        transport, status = await self._route_envelope(env, recipient_pk_hex=rcpt_hex)

        record: dict[str, Any] = {
            "msg_id": env.msg_id,
            "room_id": rid,
            "sender_pk": self.public_key_hex,
            "recipient_pk": rcpt_hex,
            "ts": env.timestamp,
            "direction": "outbound",
            "transport": transport,
            "status": status,
            "content_type": content_type,
            "payload": payload,
        }
        if persist_local:
            self.store.save_message(**record)
            room = self.store.get_room(rid)
            if room:
                self.store.upsert_room(
                    rid,
                    room["name"],
                    room_type=room["room_type"],
                    workspace_id=room["workspace_id"],
                    magic_profile_id=room["magic_profile_id"],
                    members=room["members"],
                )
            self._emit_event("message_sent", record)
        return record

    async def send_message(
        self,
        text: str,
        *,
        recipient_pk_hex: Optional[str] = None,
        room_id: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send an E2EE text message to a 1:1 contact or a multi-peer/workspace room."""
        payload: dict[str, Any] = {
            "type": "chat.text",
            "text": text,
            "reply_to": reply_to,
            "ts": time.time(),
        }
        if recipient_pk_hex:
            return await self._send_direct_payload(
                recipient_pk_hex, payload, room_id=room_id
            )

        if not room_id:
            msg = "Either recipient_pk_hex or room_id is required to send a message"
            raise ValueError(msg)

        room = self.store.get_room(room_id)
        if room is None:
            msg = f"Unknown room_id: {room_id}"
            raise ValueError(msg)

        if room["room_type"] == "direct":
            peers = [m for m in room["members"] if m != self.public_key_hex]
            target = peers[0] if peers else self.public_key_hex
            return await self._send_direct_payload(target, payload, room_id=room_id)

        # Multi-peer / workspace room via Sender Key
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        env = self.crypto.encrypt_room_envelope(
            raw, room_id, content_type="application/json"
        )
        delivered_transports: list[str] = []
        for member_pk in room["members"]:
            if member_pk == self.public_key_hex:
                continue
            t_name, _st = await self._route_envelope(env, recipient_pk_hex=member_pk)
            delivered_transports.append(t_name)

        transport_summary = (
            delivered_transports[0] if delivered_transports else "room_local"
        )
        record = self.store.save_message(
            msg_id=env.msg_id,
            room_id=room_id,
            sender_pk=self.public_key_hex,
            recipient_pk=None,
            ts=env.timestamp,
            direction="outbound",
            transport=transport_summary,
            status="sent",
            content_type="application/json",
            payload=payload,
        )
        self._emit_event("message_sent", record)
        return record

    async def send_attachment(
        self,
        file_path: Path,
        *,
        caption: str = "",
        recipient_pk_hex: Optional[str] = None,
        room_id: Optional[str] = None,
        transport: Optional[str] = None,
    ) -> dict[str, Any]:
        """Encrypt ``file_path`` via CEK, stage in Inline/CAS/IPFS, and send E2EE descriptor."""
        ws_id = None
        if room_id:
            room = self.store.get_room(room_id)
            if room:
                ws_id = room.get("workspace_id")
        magic_profile = get_xet_magic_registry().resolve(ws_id)

        descriptor = await self.attachments.stage_attachment(
            file_path,
            transport=transport or self.attachment_transport,
            encrypt=self.encrypt_attachments,
            inline_max_bytes=self.inline_attachment_max_bytes,
            max_size_mb=self.max_attachment_size_mb,
            magic_profile=magic_profile,
        )
        payload = {
            "type": "chat.attachment",
            "text": caption or f"Shared encrypted attachment: {descriptor['name']}",
            "attachment": descriptor,
            "ts": time.time(),
        }
        if recipient_pk_hex:
            return await self._send_direct_payload(
                recipient_pk_hex,
                payload,
                room_id=room_id,
                content_type="application/vnd.ccbt.attachment+json",
            )
        if not room_id:
            msg = "Either recipient_pk_hex or room_id is required"
            raise ValueError(msg)
        room = self.store.get_room(room_id)
        if room and room["room_type"] == "direct":
            peers = [m for m in room["members"] if m != self.public_key_hex]
            target = peers[0] if peers else self.public_key_hex
            return await self._send_direct_payload(
                target,
                payload,
                room_id=room_id,
                content_type="application/vnd.ccbt.attachment+json",
            )

        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        env = self.crypto.encrypt_room_envelope(
            raw, room_id, content_type="application/vnd.ccbt.attachment+json"
        )
        if room:
            for member_pk in room["members"]:
                if member_pk != self.public_key_hex:
                    await self._route_envelope(env, recipient_pk_hex=member_pk)
        record = self.store.save_message(
            msg_id=env.msg_id,
            room_id=room_id,
            sender_pk=self.public_key_hex,
            recipient_pk=None,
            ts=env.timestamp,
            direction="outbound",
            transport=str(descriptor["transport"]),
            status="sent",
            content_type="application/vnd.ccbt.attachment+json",
            payload=payload,
        )
        self._emit_event("message_sent", record)
        return record

    async def fetch_attachment(self, msg_id: str, output_path: Path) -> dict[str, Any]:
        """Decrypt and materialize an attachment from stored message ``msg_id``."""
        record = self.store.get_message(msg_id)
        if record is None:
            msg = f"Message not found: {msg_id}"
            raise ValueError(msg)
        descriptor = record.get("payload", {}).get("attachment")
        if not isinstance(descriptor, dict):
            msg = f"Message {msg_id} does not carry an attachment descriptor"
            raise TypeError(msg)

        room = self.store.get_room(record["room_id"])
        ws_id = room.get("workspace_id") if room else None
        magic_profile = get_xet_magic_registry().resolve(ws_id)
        saved = await self.attachments.materialize_attachment(
            descriptor, output_path, magic_profile=magic_profile
        )
        return {
            "msg_id": msg_id,
            "saved_path": str(saved),
            "size": descriptor.get("size", 0),
            "blake3_plain": descriptor.get("blake3_plain", ""),
            "transport": descriptor.get("transport", ""),
        }

    # ---------------------------------------- live XET workspace & file updates
    async def share_workspace(
        self,
        folder_path: Path,
        *,
        recipient_pk_hex: Optional[str] = None,
        room_id: Optional[str] = None,
        sync_mode: str = "best_effort",
        include_magic_seed: bool = True,
    ) -> dict[str, Any]:
        """Send an E2EE XET workspace invite (.tonic + custom magic seed) to peer/room."""
        target_room = room_id or (
            self.direct_room_id(self.public_key_hex, recipient_pk_hex)
            if recipient_pk_hex
            else f"room-{uuid.uuid4().hex[:16]}"
        )
        invite = self.workspace_bridge.build_workspace_invite_payload(
            folder_path=folder_path,
            room_id=target_room,
            sync_mode=sync_mode,
            include_magic_seed=include_magic_seed,
        )
        invite["text"] = (
            f"XET Workspace Invite: {invite['folder_name']} "
            f"({invite['file_count']} files, magic={invite['magic_profile_id']})"
        )
        if recipient_pk_hex:
            rec = await self._send_direct_payload(
                recipient_pk_hex,
                invite,
                room_id=target_room,
                content_type="application/vnd.ccbt.xet-invite+json",
            )
        else:
            rec = await self.send_message(invite["text"], room_id=target_room)
        # Bind workspace_id to local room metadata
        existing = self.store.get_room(target_room)
        if existing:
            self.store.upsert_room(
                target_room,
                existing["name"],
                room_type=existing["room_type"],
                workspace_id=invite["workspace_id"],
                magic_profile_id=invite["magic_profile_id"],
                members=existing["members"],
            )
        return {"message": rec, "invite": invite}

    def accept_workspace_invite(self, msg_id: str) -> dict[str, Any]:
        """Accept a received E2EE workspace invite and bind any custom XET magic profile."""
        record = self.store.get_message(msg_id)
        if record is None:
            msg = f"Invite message not found: {msg_id}"
            raise ValueError(msg)
        payload = record.get("payload", {})
        if payload.get("type") != "xet.workspace_invite":
            msg = f"Message {msg_id} is not an xet.workspace_invite"
            raise ValueError(msg)
        magic_info = self.workspace_bridge.apply_workspace_invite_magic(payload)
        room = self.store.get_room(record["room_id"])
        if room:
            self.store.upsert_room(
                room["room_id"],
                room["name"],
                room_type=room["room_type"],
                workspace_id=str(payload.get("workspace_id", "")),
                magic_profile_id=str(magic_info.get("profile_id", "hf")),
                members=room["members"],
            )
        return {
            "accepted": True,
            "workspace_id": payload.get("workspace_id"),
            "folder_name": payload.get("folder_name"),
            "magic_profile": magic_info,
        }

    async def publish_file_update(
        self,
        *,
        workspace_id: str,
        folder_root: Path,
        relative_path: str,
        change_type: str = "modified",
        recipient_pk_hex: Optional[str] = None,
        room_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Publish a live E2EE XET file delta card (Merkle hash + shard delta + diff)."""
        update_payload = self.workspace_bridge.build_live_file_update_payload(
            workspace_id=workspace_id,
            folder_root=folder_root,
            relative_path=relative_path,
            change_type=change_type,
        )
        update_payload["text"] = (
            f"[Live File {update_payload['change_type'].upper()}] "
            f"{update_payload['folder_name']}/{update_payload['relative_path']} "
            f"({update_payload['file_size']} B, {update_payload['chunk_count']} chunks)"
        )
        if recipient_pk_hex:
            return await self._send_direct_payload(
                recipient_pk_hex,
                update_payload,
                room_id=room_id,
                content_type="application/vnd.ccbt.xet-live-update+json",
            )
        if room_id:
            room = self.store.get_room(room_id)
            if room and room["room_type"] == "direct":
                peers = [m for m in room["members"] if m != self.public_key_hex]
                if peers:
                    return await self._send_direct_payload(
                        peers[0],
                        update_payload,
                        room_id=room_id,
                        content_type="application/vnd.ccbt.xet-live-update+json",
                    )
            raw = json.dumps(
                update_payload, separators=(",", ":"), sort_keys=True
            ).encode("utf-8")
            env = self.crypto.encrypt_room_envelope(
                raw, room_id, content_type="application/vnd.ccbt.xet-live-update+json"
            )
            if room:
                for member_pk in room["members"]:
                    if member_pk != self.public_key_hex:
                        await self._route_envelope(env, recipient_pk_hex=member_pk)
            rec = self.store.save_message(
                msg_id=env.msg_id,
                room_id=room_id,
                sender_pk=self.public_key_hex,
                recipient_pk=None,
                ts=env.timestamp,
                direction="outbound",
                transport="room_live_update",
                status="sent",
                content_type="application/vnd.ccbt.xet-live-update+json",
                payload=update_payload,
            )
            self._emit_event("live_file_update", rec)
            return rec
        msg = "Either recipient_pk_hex or room_id is required to publish a file update"
        raise ValueError(msg)

    # --------------------------------------------------------- inbound receive
    async def receive_envelope(
        self, envelope: SecureEnvelopeV2, *, transport: str = "direct"
    ) -> bool:
        """Verify, decrypt, and ingest an inbound ``SecureEnvelopeV2``."""
        sender_hex = envelope.sender_public_key.hex().lower()

        if self.require_allowlist_contacts:
            contact = self.store.get_contact(sender_hex)
            if contact is None or not contact.get("trusted", False):
                logger.warning(
                    "Dropped envelope %s from non-allowlisted sender %s",
                    envelope.msg_id,
                    sender_hex[:16],
                )
                return False

        try:
            if envelope.recipient_public_key is not None:
                raw = self.crypto.decrypt_direct_envelope(envelope)
            else:
                raw = self.crypto.decrypt_room_envelope(envelope)
            payload = json.loads(raw.decode("utf-8"))
        except (SecureMessageError, ValueError) as exc:
            logger.warning(
                "Rejected inbound SecureEnvelopeV2 %s: %s", envelope.msg_id, exc
            )
            return False

        self.store.touch_contact_seen(sender_hex, envelope.timestamp)

        # Handle room Sender Key distribution seamlessly
        if payload.get("type") == "room.sender_key":
            rid = str(payload["room_id"])
            sk_bytes = bytes.fromhex(str(payload["sender_key_hex"]))
            self.crypto.register_peer_sender_key(
                rid, envelope.sender_public_key, sk_bytes
            )
            self.store.save_state("sender_keys", self.crypto.export_sender_keys())
            self.store.upsert_room(
                rid,
                str(payload.get("room_name", rid)),
                room_type=str(payload.get("room_type", "group")),
                workspace_id=payload.get("workspace_id"),
                members=list(payload.get("members", [])),
            )
            return True

        # Ensure room exists for incoming message
        room = self.store.get_room(envelope.room_id)
        if room is None:
            contact = self.store.get_contact(sender_hex)
            alias = contact["alias"] if contact else f"peer-{sender_hex[:8]}"
            self.store.upsert_room(
                envelope.room_id,
                alias,
                room_type="direct",
                members=[self.public_key_hex, sender_hex],
                increment_unread=1,
            )
        else:
            self.store.upsert_room(
                room["room_id"],
                room["name"],
                room_type=room["room_type"],
                workspace_id=room["workspace_id"],
                magic_profile_id=room["magic_profile_id"],
                members=room["members"],
                increment_unread=1,
            )

        record = self.store.save_message(
            msg_id=envelope.msg_id,
            room_id=envelope.room_id,
            sender_pk=sender_hex,
            recipient_pk=self.public_key_hex if envelope.recipient_public_key else None,
            ts=envelope.timestamp,
            direction="inbound",
            transport=transport,
            status="received",
            content_type=envelope.content_type,
            payload=payload,
        )

        # Auto-accept workspace invite if configured and contact is trusted
        if (
            payload.get("type") == "xet.workspace_invite"
            and self.auto_accept_workspace_invites
        ):
            contact = self.store.get_contact(sender_hex)
            if contact and contact.get("trusted"):
                self.accept_workspace_invite(envelope.msg_id)

        self._emit_event("message_received", record)
        return True

    async def sync_offline_and_relays(self) -> dict[str, Any]:
        """Pull pending E2EE envelopes from configured blind secure relays & DHT mailboxes."""
        pk_bytes = self.key_manager.get_public_key_bytes()
        own_tag = blake3(b"ccbt-relay-tag:" + pk_bytes).hexdigest()[:32]
        room_tags = [
            blake3(b"ccbt-relay-tag:" + r["room_id"].encode("utf-8")).hexdigest()[:32]
            for r in self.store.list_rooms()
            if r["room_type"] != "direct"
        ]
        envelopes_raw = await self.relay.pull_envelopes([own_tag, *room_tags])

        # Also drain local BEP 44 loopback mailbox if present
        bep44_hex = SecureRelayClient.compute_bep44_inbox_target(pk_bytes).hex()
        from ccbt.messenger.relay import LoopbackRelayHub

        envelopes_raw.extend(LoopbackRelayHub.pull("offline-dht", bep44_hex))

        ingested = 0
        for env_dict in envelopes_raw:
            try:
                env = SecureEnvelopeV2.from_dict(env_dict)
                if await self.receive_envelope(env, transport="secure_relay"):
                    ingested += 1
            except Exception as exc:
                logger.debug("Skipped malformed relayed envelope: %s", exc)

        return {
            "pulled_raw": len(envelopes_raw),
            "ingested": ingested,
            "relay": self.relay.get_status(),
        }
