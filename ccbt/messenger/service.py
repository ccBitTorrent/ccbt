"""Unified End-to-End Encrypted P2P Messenger & Multiuser Chatroom Service."""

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
from ccbt.messenger.onion_hub import OnionRoomHub
from ccbt.messenger.relay import LoopbackRelayHub, SecureRelayClient
from ccbt.messenger.rooms import (
    MAX_DAG_PARENTS,
    RoomAuthError,
    RoomGenesis,
    RoomRole,
    RoomStateReducer,
    decode_and_verify_room_invite_uri,
    derive_swarm_room_credentials,
    derive_swarm_sender_seed,
    encode_room_invite_uri,
)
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
    from ccbt.proxy.tor_controller import TorController

logger = get_logger(__name__)


class P2PMessengerService:
    """High-level E2EE P2P Messenger orchestrating 1:1 chat, multiuser rooms, Tor onion hubs & XET."""

    PRESENCE_TTL_SECONDS = 90.0
    TYPING_TTL_SECONDS = 15.0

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
        self.enable_swarm_rooms = (
            bool(getattr(msg_cfg, "enable_swarm_rooms", False)) if msg_cfg else False
        )
        self.enable_onion_rooms = (
            bool(getattr(msg_cfg, "enable_onion_rooms", True)) if msg_cfg else True
        )
        self.enable_presence = (
            bool(getattr(msg_cfg, "enable_presence", True)) if msg_cfg else True
        )
        self.max_room_members = (
            int(getattr(msg_cfg, "max_room_members", 512)) if msg_cfg else 512
        )
        self.auto_rotate_epoch_on_leave = (
            bool(getattr(msg_cfg, "auto_rotate_epoch_on_leave", True))
            if msg_cfg
            else True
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
            config=config,
        )
        self.workspace_bridge = LiveWorkspaceBridge(self)
        self.extension = MessengerExtension(self)

        # Online peer transport hooks: pubkey_hex -> peer_id / direct callback
        self._online_peers: dict[str, str] = {}
        self._direct_peer_handlers: dict[str, Callable[[SecureEnvelopeV2], Any]] = {}
        self._direct_sync_handlers: dict[str, Callable[[bytes], Any]] = {}
        self._event_listeners: list[Callable[[str, dict[str, Any]], Any]] = []
        # Ephemeral presence: room_id -> {pubkey_hex: {status, nickname, ts}}
        self._presence_state: dict[str, dict[str, dict[str, Any]]] = {}
        # Hosted Tor/loopback OnionRoomHubs per room_id
        self._hosted_onion_hubs: dict[str, OnionRoomHub] = {}
        # Buffered room envelopes awaiting out-of-order Sender Key arrival
        self._pending_room_envelopes: list[tuple[SecureEnvelopeV2, str]] = []
        self._started = False

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        """Start messenger background services."""
        self._started = True

    async def stop(self, *, tor_controller: Optional[TorController] = None) -> None:
        """Persist state, tear down hosted onion room hubs, and stop messenger."""
        self._started = False
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())
        for hub in list(self._hosted_onion_hubs.values()):
            await hub.stop(tor_controller=tor_controller)
        self._hosted_onion_hubs.clear()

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
        """Return comprehensive messenger, multiuser room, relay, Tor, and XET magic status."""
        rooms = self.store.list_rooms()
        contacts = self.store.list_contacts()
        unread_total = sum(int(r.get("unread_count", 0)) for r in rooms)
        multiuser_rooms = [r for r in rooms if r.get("room_type") != "direct"]
        onion_rooms = [
            r for r in rooms if r.get("room_type") == "onion" or r.get("onion_hub_url")
        ]
        magic_info = get_xet_magic_registry().get_status()
        return {
            "enabled": True,
            "started": self._started,
            "identity": self.get_identity(),
            "contacts_count": len(contacts),
            "rooms_count": len(rooms),
            "multiuser_rooms_count": len(multiuser_rooms),
            "onion_rooms_count": len(onion_rooms),
            "hosted_onion_hubs": {
                rid: hub.endpoint_url for rid, hub in self._hosted_onion_hubs.items()
            },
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
            "enable_swarm_rooms": self.enable_swarm_rooms,
            "enable_onion_rooms": self.enable_onion_rooms,
            "enable_presence": self.enable_presence,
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
        *,
        frame_handler: Optional[Callable[[bytes], Any]] = None,
    ) -> None:
        """Register a direct transport delivery handler for ``peer_public_key_hex``."""
        pk = peer_public_key_hex.lower().strip()
        self._direct_peer_handlers[pk] = handler
        if frame_handler is not None:
            self._direct_sync_handlers[pk] = frame_handler

    def acknowledge_delivery(self, msg_id: str, *, transport: str = "bep10") -> None:
        """Mark outbound ``msg_id`` as delivered."""
        self.store.update_message_status(msg_id, "delivered", transport=transport)
        self._emit_event(
            "message_delivered", {"msg_id": msg_id, "transport": transport}
        )

    # ------------------------------------------------------ contacts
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

    # ------------------------------------------------------ multiuser rooms & governance
    async def create_room(
        self,
        name: str,
        *,
        members: Optional[list[str]] = None,
        workspace_id: Optional[str] = None,
        info_hash_hex: Optional[str] = None,
        room_id: Optional[str] = None,
        room_type: Optional[str] = None,
        topic: str = "",
        relay_urls: Optional[list[str]] = None,
        onion_hub_url: Optional[str] = None,
        host_onion_hub: bool = False,
        tor_controller: Optional[TorController] = None,
    ) -> dict[str, Any]:
        """Create a multiuser group, workspace, swarm, or Tor ``.onion`` chatroom."""
        eff_type = room_type or (
            "onion"
            if (host_onion_hub or onion_hub_url)
            else (
                "swarm" if info_hash_hex else ("workspace" if workspace_id else "group")
            )
        )
        rid = room_id or f"room-{uuid.uuid4().hex[:16]}"
        member_pks = sorted(
            {
                self.public_key_hex,
                *[m.lower().strip() for m in (members or []) if len(m.strip()) == 64],
            }
        )
        if len(member_pks) > self.max_room_members:
            msg = f"Room member count ({len(member_pks)}) exceeds max_room_members ({self.max_room_members})"
            raise ValueError(msg)

        # Optionally launch self-hosted loopback / Tor v3 OnionRoomHub
        eff_onion_url = onion_hub_url
        if host_onion_hub:
            if not self.enable_onion_rooms:
                msg = "Onion chatrooms are disabled in MessengerConfig (enable_onion_rooms=False)"
                raise ValueError(msg)
            hub = OnionRoomHub(hub_id=f"hub-{rid}")
            eff_onion_url = await hub.start(tor_controller=tor_controller)
            self._hosted_onion_hubs[rid] = hub

        eff_relays = list(
            dict.fromkeys(
                [*(relay_urls or []), *([eff_onion_url] if eff_onion_url else [])]
            )
        )
        genesis = RoomGenesis(
            room_id=rid,
            name=name.strip() or rid,
            room_type=eff_type,
            creator_pk=self.public_key_hex,
            created_at=time.time(),
            topic=topic,
            workspace_id=workspace_id,
            info_hash_hex=info_hash_hex,
            onion_hub_url=eff_onion_url,
            relay_urls=eff_relays,
        ).sign(self.key_manager)

        magic_pid = (
            get_xet_magic_registry().resolve(workspace_id).profile_id
            if workspace_id
            else get_xet_magic_registry().get_default().profile_id
        )
        epoch_secret = self.crypto.get_or_create_epoch_secret(rid, epoch=0)
        own_sk = self.crypto.get_or_create_own_sender_key(rid, epoch=0)
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())

        room = self.store.upsert_room(
            rid,
            genesis.name,
            room_type=eff_type,
            topic=topic,
            epoch=0,
            workspace_id=workspace_id,
            info_hash_hex=info_hash_hex,
            onion_hub_url=eff_onion_url,
            relay_urls=eff_relays,
            genesis=genesis.to_dict(),
            magic_profile_id=magic_pid,
            members=member_pks,
        )

        # Populate structured room_members table (creator = owner, invitees = member)
        for pk in member_pks:
            role = (
                RoomRole.OWNER.value
                if pk == self.public_key_hex
                else RoomRole.MEMBER.value
            )
            contact = self.store.get_contact(pk)
            nick = (
                "me"
                if pk == self.public_key_hex
                else (contact["alias"] if contact else f"peer-{pk[:8]}")
            )
            self.store.upsert_room_member(
                rid,
                pk,
                role=role,
                nickname=nick,
                status="active",
                joined_epoch=0,
                invited_by=self.public_key_hex,
            )

        # Distribute signed genesis + epoch secret + our Sender Key 1:1 to every initial member
        roles_map = {
            m["public_key"]: m["role"] for m in self.store.list_room_members(rid)
        }
        dist_body = {
            "type": "room.sender_key",
            "room_id": rid,
            "room_name": room["name"],
            "room_type": eff_type,
            "topic": topic,
            "epoch": 0,
            "epoch_secret_hex": epoch_secret.hex(),
            "workspace_id": workspace_id,
            "info_hash_hex": info_hash_hex,
            "onion_hub_url": eff_onion_url,
            "relay_urls": eff_relays,
            "genesis": genesis.to_dict(),
            "members": member_pks,
            "member_roles": roles_map,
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
        return self.get_room_info(rid)

    def get_room_info(self, room_id: str) -> dict[str, Any]:
        """Return detailed room metadata, member roles, presence, DAG heads, and blind tag."""
        room = self.store.get_room(room_id)
        if room is None:
            msg = f"Unknown room_id: {room_id}"
            raise ValueError(msg)
        members = self.store.list_room_members(room_id, include_inactive=True)
        heads, max_lamport = self.store.get_dag_frontier(room_id)
        pinned = self.store.list_messages(room_id, limit=20, pinned_only=True)
        return {
            **room,
            "member_roster": members,
            "presence": self.get_room_presence(room_id),
            "dag_heads": heads,
            "lamport_ts": max_lamport,
            "blind_relay_tag": (
                self.crypto.derive_blind_room_tag(room_id, room.get("epoch", 0))
                if room["room_type"] != "direct"
                else None
            ),
            "pinned_messages": pinned,
        }

    def create_room_invite(
        self,
        room_id: str,
        *,
        role: str = RoomRole.MEMBER.value,
        ttl_seconds: int = 604800,
    ) -> dict[str, Any]:
        """Issue an Ed25519-signed ``ccbt-room://`` invite URI for ``room_id``."""
        room = self.store.get_room(room_id)
        if room is None or room["room_type"] == "direct":
            msg = f"Multiuser room not found: {room_id}"
            raise ValueError(msg)

        me = self.store.get_room_member(room_id, self.public_key_hex)
        my_role = me["role"] if me else RoomRole.OWNER.value
        my_status = me["status"] if me else "active"
        RoomStateReducer.check_event_authorized(
            room_type=room["room_type"],
            sender_pk=self.public_key_hex,
            sender_role=my_role,
            sender_status=my_status,
            payload={"type": "room.member_invite"},
        )

        ep = int(room.get("epoch", 0))
        epoch_secret = self.crypto.get_or_create_epoch_secret(room_id, epoch=ep)
        uri = encode_room_invite_uri(
            self.key_manager,
            room_id=room_id,
            name=room["name"],
            room_type=room["room_type"],
            epoch=ep,
            epoch_secret=epoch_secret,
            role=role,
            topic=room.get("topic", ""),
            relay_urls=room.get("relay_urls", []),
            onion_hub_url=room.get("onion_hub_url"),
            workspace_id=room.get("workspace_id"),
            info_hash_hex=room.get("info_hash_hex"),
            genesis=room.get("genesis") or {},
            ttl_seconds=ttl_seconds,
        )
        return {
            "room_id": room_id,
            "epoch": ep,
            "role": role,
            "invite_uri": uri,
            "onion_hub_url": room.get("onion_hub_url"),
        }

    async def join_room(self, invite_uri: str, *, nickname: str = "") -> dict[str, Any]:
        """Verify a ``ccbt-room://`` invite URI, join the room, distribute Sender Key & sync."""
        doc = decode_and_verify_room_invite_uri(invite_uri, self.key_manager)
        rid = str(doc["room_id"])
        ep = int(doc.get("epoch", 0))
        epoch_secret = bytes.fromhex(str(doc["epoch_secret_hex"]))
        inviter_pk = str(doc["inviter_pk"]).lower()
        granted_role = str(doc.get("role", RoomRole.MEMBER.value)).lower()

        genesis_dict = doc.get("genesis") or {}
        if genesis_dict and genesis_dict.get("signature"):
            genesis_obj = RoomGenesis.from_dict(genesis_dict)
            if not genesis_obj.verify(self.key_manager):
                msg = f"Invalid RoomGenesis signature inside invite for {rid}"
                raise RoomAuthError(msg)

        self.crypto.set_room_epoch_secret(rid, ep, epoch_secret)
        own_sk = self.crypto.get_or_create_own_sender_key(rid, epoch=ep)
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())

        relay_urls = list(doc.get("relay_urls") or [])
        onion_url = doc.get("onion_hub_url") or None
        if onion_url and onion_url not in relay_urls:
            relay_urls.append(onion_url)

        self.store.upsert_room(
            rid,
            str(doc.get("name", rid)),
            room_type=str(doc.get("room_type", "group")),
            topic=str(doc.get("topic", "")),
            epoch=ep,
            workspace_id=doc.get("workspace_id") or None,
            info_hash_hex=doc.get("info_hash_hex") or None,
            onion_hub_url=onion_url,
            relay_urls=relay_urls,
            genesis=genesis_dict,
            members=sorted({inviter_pk, self.public_key_hex}),
        )
        creator_pk = str(genesis_dict.get("creator_pk") or inviter_pk).lower()
        self.store.upsert_room_member(
            rid,
            inviter_pk,
            role=RoomRole.OWNER.value
            if inviter_pk == creator_pk
            else RoomRole.ADMIN.value,
            status="active",
            joined_epoch=ep,
        )
        self.store.upsert_room_member(
            rid,
            self.public_key_hex,
            role=granted_role,
            nickname=nickname or f"peer-{self.public_key_hex[:8]}",
            status="active",
            joined_epoch=ep,
            invited_by=inviter_pk,
        )

        # Notify inviter 1:1 with our join proof & Sender Key so inviter + room can decrypt us
        join_sk_body = {
            "type": "room.member_join",
            "room_id": rid,
            "epoch": ep,
            "role": granted_role,
            "nickname": nickname or f"peer-{self.public_key_hex[:8]}",
            "invited_by": inviter_pk,
            "invite_uri": invite_uri,
            "sender_key_hex": own_sk.hex(),
        }
        await self._send_direct_payload(
            inviter_pk,
            join_sk_body,
            room_id=rid,
            content_type="application/vnd.ccbt.sender-key+json",
            persist_local=False,
        )
        # Also publish join announcement to room blind relay / onion hub if writable
        if granted_role != RoomRole.READONLY.value:
            # Seed deterministic announcement key or send after sync
            await self.sync_offline_and_relays()
            await self._publish_room_event(
                rid,
                {
                    "type": "room.member_join",
                    "room_id": rid,
                    "epoch": ep,
                    "role": granted_role,
                    "nickname": nickname or f"peer-{self.public_key_hex[:8]}",
                    "invited_by": inviter_pk,
                    "sender_key_hex": own_sk.hex(),
                    "text": f"{nickname or self.public_key_hex[:12]} joined the room",
                },
                content_type="application/vnd.ccbt.room-control+json",
            )
        else:
            await self.sync_offline_and_relays()

        return self.get_room_info(rid)

    async def join_swarm_room(
        self,
        swarm_identifier: str,
        *,
        name: str = "",
        workspace_id: Optional[str] = None,
        info_hash_hex: Optional[str] = None,
        nickname: str = "",
        relay_urls: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Join or initialize a deterministic swarm chatroom bound to ``info_hash`` or ``workspace_id``."""
        magic_profile = get_xet_magic_registry().resolve(
            workspace_id or swarm_identifier
        )
        domain_secret = (
            blake3(b"ccbt-magic-swarm-bind:" + magic_profile.shard_header_tag).digest()
            if not magic_profile.is_hf_compatible
            else None
        )
        rid, epoch_secret = derive_swarm_room_credentials(
            swarm_identifier, magic_domain_secret=domain_secret
        )
        self.crypto.set_room_epoch_secret(rid, 0, epoch_secret)
        own_swarm_seed = derive_swarm_sender_seed(epoch_secret, self.public_key_hex)
        self.crypto.register_peer_sender_key(
            rid, self.key_manager.get_public_key_bytes(), own_swarm_seed, epoch=0
        )
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())

        room_name = name.strip() or f"Swarm {swarm_identifier[:12]}"
        self.store.upsert_room(
            rid,
            room_name,
            room_type="swarm",
            epoch=0,
            workspace_id=workspace_id,
            info_hash_hex=info_hash_hex or swarm_identifier,
            relay_urls=relay_urls,
            magic_profile_id=magic_profile.profile_id,
            members=[self.public_key_hex],
        )
        self.store.upsert_room_member(
            rid,
            self.public_key_hex,
            role=RoomRole.MEMBER.value,
            nickname=nickname or f"peer-{self.public_key_hex[:8]}",
            status="active",
            joined_epoch=0,
        )
        await self.sync_offline_and_relays()
        return self.get_room_info(rid)

    async def leave_room(
        self, room_id: str, *, purge_local: bool = False
    ) -> dict[str, Any]:
        """Leave a multiuser room, broadcasting signed ``room.member_leave``."""
        room = self.store.get_room(room_id)
        if room is None:
            msg = f"Unknown room_id: {room_id}"
            raise ValueError(msg)
        if room["room_type"] != "direct":
            me = self.store.get_room_member(room_id, self.public_key_hex)
            if (
                me
                and me["status"] == "active"
                and me["role"] != RoomRole.READONLY.value
            ):
                await self._publish_room_event(
                    room_id,
                    {
                        "type": "room.member_leave",
                        "room_id": room_id,
                        "text": f"{self.public_key_hex[:12]} left the room",
                    },
                    content_type="application/vnd.ccbt.room-control+json",
                )
            self.store.upsert_room_member(
                room_id,
                self.public_key_hex,
                role=me["role"] if me else "member",
                status="left",
            )
        if room_id in self._hosted_onion_hubs:
            await self._hosted_onion_hubs.pop(room_id).stop()
        if purge_local:
            self.store.delete_room(room_id)
        return {"room_id": room_id, "left": True, "purged": purge_local}

    async def kick_member(
        self, room_id: str, target_pk_hex: str, *, reason: str = ""
    ) -> dict[str, Any]:
        """Kick ``target_pk_hex`` from ``room_id`` and rotate epoch keys for forward exclusion."""
        return await self._moderate_member_removal(
            room_id, target_pk_hex, ban=False, reason=reason
        )

    async def ban_member(
        self, room_id: str, target_pk_hex: str, *, reason: str = ""
    ) -> dict[str, Any]:
        """Permanently ban ``target_pk_hex`` from ``room_id`` and rotate epoch keys."""
        return await self._moderate_member_removal(
            room_id, target_pk_hex, ban=True, reason=reason
        )

    async def _moderate_member_removal(
        self, room_id: str, target_pk_hex: str, *, ban: bool, reason: str = ""
    ) -> dict[str, Any]:
        room = self.store.get_room(room_id)
        if room is None or room["room_type"] == "direct":
            msg = f"Multiuser room not found: {room_id}"
            raise ValueError(msg)
        target = target_pk_hex.lower().strip()
        me = self.store.get_room_member(room_id, self.public_key_hex)
        target_rec = self.store.get_room_member(room_id, target)
        ev_type = "room.member_ban" if ban else "room.member_kick"
        RoomStateReducer.check_event_authorized(
            room_type=room["room_type"],
            sender_pk=self.public_key_hex,
            sender_role=me["role"] if me else None,
            sender_status=me["status"] if me else None,
            payload={"type": ev_type, "target_pk": target},
            target_current_role=target_rec["role"]
            if target_rec
            else RoomRole.MEMBER.value,
        )

        # Publish kick/ban event in current epoch so target & members observe causal removal
        await self._publish_room_event(
            room_id,
            {
                "type": ev_type,
                "room_id": room_id,
                "target_pk": target,
                "reason": reason,
                "text": (
                    f"{target[:12]} was {'banned' if ban else 'kicked'} "
                    f"({reason or 'moderated'})"
                ),
            },
            content_type="application/vnd.ccbt.room-control+json",
        )
        self.store.upsert_room_member(
            room_id,
            target,
            role=RoomRole.BANNED.value if ban else RoomRole.MEMBER.value,
            status="banned" if ban else "kicked",
        )

        rotated_epoch = int(room.get("epoch", 0))
        if (
            self.auto_rotate_epoch_on_leave
            and me is not None
            and me["role"] in {RoomRole.OWNER.value, RoomRole.ADMIN.value}
        ):
            rot = await self.rotate_room_keys(room_id)
            rotated_epoch = int(rot["epoch"])

        return {
            "room_id": room_id,
            "target_pk": target,
            "action": "banned" if ban else "kicked",
            "epoch": rotated_epoch,
            "new_epoch": rotated_epoch,
        }

    async def set_member_role(
        self, room_id: str, target_pk_hex: str, new_role: str
    ) -> dict[str, Any]:
        """Update ``target_pk_hex``'s role (`admin`, `moderator`, `member`, `readonly`)."""
        room = self.store.get_room(room_id)
        if room is None or room["room_type"] == "direct":
            msg = f"Multiuser room not found: {room_id}"
            raise ValueError(msg)
        target = target_pk_hex.lower().strip()
        norm_role = new_role.strip().lower()
        me = self.store.get_room_member(room_id, self.public_key_hex)
        target_rec = self.store.get_room_member(room_id, target)
        RoomStateReducer.check_event_authorized(
            room_type=room["room_type"],
            sender_pk=self.public_key_hex,
            sender_role=me["role"] if me else None,
            sender_status=me["status"] if me else None,
            payload={
                "type": "room.role_change",
                "target_pk": target,
                "new_role": norm_role,
            },
            target_current_role=target_rec["role"]
            if target_rec
            else RoomRole.MEMBER.value,
        )
        updated = self.store.upsert_room_member(
            room_id, target, role=norm_role, status="active"
        )
        if norm_role == RoomRole.OWNER.value and target != self.public_key_hex:
            self.store.upsert_room_member(
                room_id, self.public_key_hex, role=RoomRole.ADMIN.value, status="active"
            )
        await self._publish_room_event(
            room_id,
            {
                "type": "room.role_change",
                "room_id": room_id,
                "target_pk": target,
                "new_role": norm_role,
                "text": f"Role for {target[:12]} set to {norm_role}",
            },
            content_type="application/vnd.ccbt.room-control+json",
        )
        return updated

    async def rotate_room_keys(self, room_id: str) -> dict[str, Any]:
        """Advance ``room_id`` to ``epoch + 1``, blinding relays & excluding removed peers."""
        room = self.store.get_room(room_id)
        if room is None or room["room_type"] == "direct":
            msg = f"Multiuser room not found: {room_id}"
            raise ValueError(msg)
        me = self.store.get_room_member(room_id, self.public_key_hex)
        RoomStateReducer.check_event_authorized(
            room_type=room["room_type"],
            sender_pk=self.public_key_hex,
            sender_role=me["role"] if me else RoomRole.OWNER.value,
            sender_status=me["status"] if me else "active",
            payload={"type": "room.epoch_rotate"},
        )

        new_epoch, new_epoch_secret, new_own_seed = self.crypto.rotate_room_epoch(
            room_id, new_epoch=int(room.get("epoch", 0)) + 1
        )
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())

        active_members = [
            m["public_key"]
            for m in self.store.list_room_members(room_id, include_inactive=False)
        ]
        if not active_members:
            active_members = list(room.get("members", []))

        self.store.upsert_room(
            room_id,
            room["name"],
            room_type=room["room_type"],
            epoch=new_epoch,
            members=active_members,
        )

        rot_payload = {
            "type": "room.epoch_rotate",
            "room_id": room_id,
            "epoch": new_epoch,
            "epoch_secret_hex": new_epoch_secret.hex(),
            "sender_key_hex": new_own_seed.hex(),
            "active_members": active_members,
        }
        for peer_pk in active_members:
            if peer_pk != self.public_key_hex:
                await self._send_direct_payload(
                    peer_pk,
                    rot_payload,
                    room_id=room_id,
                    content_type="application/vnd.ccbt.sender-key+json",
                    persist_local=False,
                )
        return {
            "room_id": room_id,
            "epoch": new_epoch,
            "blind_relay_tag": self.crypto.derive_blind_room_tag(room_id, new_epoch),
            "distributed_to": len(active_members) - 1,
        }

    async def set_room_topic(
        self, room_id: str, topic: str, *, name: Optional[str] = None
    ) -> dict[str, Any]:
        """Update multiuser room topic (and optional display name)."""
        room = self.store.get_room(room_id)
        if room is None or room["room_type"] == "direct":
            msg = f"Multiuser room not found: {room_id}"
            raise ValueError(msg)
        me = self.store.get_room_member(room_id, self.public_key_hex)
        RoomStateReducer.check_event_authorized(
            room_type=room["room_type"],
            sender_pk=self.public_key_hex,
            sender_role=me["role"] if me else RoomRole.OWNER.value,
            sender_status=me["status"] if me else "active",
            payload={"type": "room.topic"},
        )
        new_name = name.strip() if name and name.strip() else room["name"]
        updated = self.store.upsert_room(
            room_id, new_name, room_type=room["room_type"], topic=topic
        )
        await self._publish_room_event(
            room_id,
            {
                "type": "room.topic",
                "room_id": room_id,
                "topic": topic,
                "name": new_name,
                "text": f"Topic updated: {topic}",
            },
            content_type="application/vnd.ccbt.room-control+json",
        )
        return updated

    def list_rooms(self) -> list[dict[str, Any]]:
        """List all 1:1 and multiuser/workspace/swarm/onion rooms."""
        return self.store.list_rooms()

    def list_messages(
        self,
        room_id: Optional[str] = None,
        *,
        limit: int = 100,
        pinned_only: bool = False,
        reply_to: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """List decrypted messages for ``room_id``."""
        return self.store.list_messages(
            room_id, limit=limit, pinned_only=pinned_only, reply_to=reply_to
        )

    def mark_read(self, room_id: str) -> None:
        """Reset unread count on ``room_id``."""
        self.store.mark_room_read(room_id)

    # ------------------------------------------------------ sending & routing
    async def _route_envelope(
        self,
        envelope: SecureEnvelopeV2,
        *,
        recipient_pk_hex: Optional[str] = None,
        extra_relay_urls: Optional[list[str]] = None,
        recipient_tag_override: Optional[str] = None,
    ) -> tuple[str, str]:
        """Deliver ``envelope`` honoring ``secure_relay_only`` and Tor privacy rules."""
        peer_hints: list[str] = list(extra_relay_urls or [])
        if recipient_pk_hex:
            contact = self.store.get_contact(recipient_pk_hex)
            if contact:
                peer_hints.extend(contact.get("relay_hints", []))

        # 1. Direct P2P path (ONLY if secure_relay_only is False and Tor strict doesn't block)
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

        # 2. Blind Secure Relay / Onion Room Hub
        if self.relay.enable_secure_relay or extra_relay_urls:
            prev_enabled = self.relay.enable_secure_relay
            try:
                if extra_relay_urls:
                    self.relay.enable_secure_relay = True
                relayed = await self.relay.push_envelope(
                    envelope,
                    extra_relay_urls=peer_hints,
                    recipient_tag_override=recipient_tag_override,
                )
            finally:
                self.relay.enable_secure_relay = prev_enabled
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

        existing_room = self.store.get_room(rid)
        if existing_room is None:
            contact = self.store.get_contact(rcpt_hex)
            alias = contact["alias"] if contact else f"peer-{rcpt_hex[:8]}"
            self.store.upsert_room(
                rid, alias, room_type="direct", members=[self.public_key_hex, rcpt_hex]
            )
        extra_relays = (
            list(existing_room.get("relay_urls", [])) if existing_room else []
        )

        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        env = self.crypto.encrypt_direct_envelope(
            raw, rcpt_bytes, room_id=rid, content_type=content_type
        )
        transport, status = await self._route_envelope(
            env, recipient_pk_hex=rcpt_hex, extra_relay_urls=extra_relays
        )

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
            record = self.store.save_message(**record)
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

    async def _publish_room_event(
        self,
        room_id: str,
        payload: dict[str, Any],
        *,
        content_type: str = "application/json",
        persist_message: bool = True,
        emit_name: str = "message_sent",
    ) -> dict[str, Any]:
        """Encrypt a multiuser room event once with causal DAG parents & fan out O(1) to relay + mesh."""
        room = self.store.get_room(room_id)
        if room is None:
            msg = f"Unknown room_id: {room_id}"
            raise ValueError(msg)

        me = self.store.get_room_member(room_id, self.public_key_hex)
        if me is not None:
            RoomStateReducer.check_event_authorized(
                room_type=room["room_type"],
                sender_pk=self.public_key_hex,
                sender_role=me["role"],
                sender_status=me["status"],
                payload=payload,
            )

        heads, max_lamport = self.store.get_dag_frontier(
            room_id, max_heads=MAX_DAG_PARENTS
        )
        lamport_ts = max_lamport + 1
        ep = int(room.get("epoch", self.crypto.get_room_epoch(room_id)))
        enriched_payload = {
            **payload,
            "lamport_ts": lamport_ts,
            "ts": payload.get("ts", time.time()),
        }
        raw = json.dumps(
            enriched_payload, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        env = self.crypto.encrypt_room_envelope(
            raw,
            room_id,
            epoch=ep,
            parents=tuple(heads),
            content_type=content_type,
        )
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())
        self.store.record_dag_envelope(
            room_id=room_id,
            msg_id=env.msg_id,
            epoch=ep,
            lamport_ts=lamport_ts,
            parents=heads,
            envelope_dict=env.to_dict(),
        )

        delivered_transports: list[str] = []
        room_relays = list(room.get("relay_urls") or [])
        blind_tag = self.crypto.derive_blind_room_tag(room_id, ep)

        # 1. Single O(1) push to blinded room relay / OnionRoomHub mailbox!
        if self.relay.enable_secure_relay or room_relays:
            prev_en = self.relay.enable_secure_relay
            try:
                if room_relays:
                    self.relay.enable_secure_relay = True
                relayed_ok = await self.relay.push_envelope(
                    env,
                    extra_relay_urls=room_relays,
                    recipient_tag_override=blind_tag,
                )
                if relayed_ok:
                    delivered_transports.append("room_blind_relay")
            finally:
                self.relay.enable_secure_relay = prev_en

        # 2. Direct BEP 10 mesh fan-out to currently connected online room peers
        if self.enable_direct_bep10 and self.relay.allows_direct_transport:
            for member_pk in room.get("members", []):
                if member_pk == self.public_key_hex:
                    continue
                if member_pk in self._direct_peer_handlers:
                    handler = self._direct_peer_handlers[member_pk]
                    res = handler(env)
                    if hasattr(res, "__await__"):
                        await res
                    delivered_transports.append("bep10_direct")

        transport_summary = (
            delivered_transports[0] if delivered_transports else "room_local"
        )
        if not persist_message:
            return {
                "msg_id": env.msg_id,
                "room_id": room_id,
                "epoch": ep,
                "lamport_ts": lamport_ts,
                "parents": heads,
                "transport": transport_summary,
                "payload": enriched_payload,
            }

        raw_reply = enriched_payload.get("reply_to")
        reply_to_id = str(raw_reply) if raw_reply is not None else None
        record = self.store.save_message(
            msg_id=env.msg_id,
            room_id=room_id,
            sender_pk=self.public_key_hex,
            recipient_pk=None,
            ts=env.timestamp,
            direction="outbound",
            transport=transport_summary,
            status="sent",
            content_type=content_type,
            payload=enriched_payload,
            epoch=ep,
            lamport_ts=lamport_ts,
            parents=heads,
            reply_to=reply_to_id,
        )
        self._emit_event(emit_name, record)
        return record

    async def send_message(
        self,
        text: str,
        *,
        recipient_pk_hex: Optional[str] = None,
        room_id: Optional[str] = None,
        reply_to: Optional[str] = None,
        mentions: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Send an E2EE text message to a 1:1 contact or a multiuser room."""
        payload: dict[str, Any] = {
            "type": "chat.text",
            "text": text,
            "reply_to": reply_to,
            "ts": time.time(),
        }
        if mentions:
            payload["mentions"] = [m.lower().strip() for m in mentions if m]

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

        return await self._publish_room_event(room_id, payload)

    async def edit_message(self, msg_id: str, new_text: str) -> dict[str, Any]:
        """Edit a previously sent message (cryptographically restricted to original author)."""
        orig = self.store.get_message(msg_id)
        if orig is None:
            msg = f"Message not found: {msg_id}"
            raise ValueError(msg)
        room_id = str(orig["room_id"])
        room = self.store.get_room(room_id)
        if room is None:
            msg = f"Room not found: {room_id}"
            raise ValueError(msg)

        me = self.store.get_room_member(room_id, self.public_key_hex)
        RoomStateReducer.check_event_authorized(
            room_type=room["room_type"],
            sender_pk=self.public_key_hex,
            sender_role=me["role"] if me else RoomRole.MEMBER.value,
            sender_status=me["status"] if me else "active",
            payload={"type": "chat.edit", "target_msg_id": msg_id},
            original_msg_sender_pk=orig["sender_pk"],
        )

        edited_ts = time.time()
        ev_payload = {
            "type": "chat.edit",
            "target_msg_id": msg_id,
            "new_text": new_text,
            "edited_at": edited_ts,
        }
        if room["room_type"] == "direct":
            peers = [m for m in room["members"] if m != self.public_key_hex]
            if peers:
                await self._send_direct_payload(
                    peers[0], ev_payload, room_id=room_id, persist_local=False
                )
        else:
            await self._publish_room_event(room_id, ev_payload, persist_message=False)
        updated = self.store.apply_message_edit(msg_id, new_text, edited_ts)
        self._emit_event("message_edited", updated or {"msg_id": msg_id})
        return updated or {}

    async def redact_message(self, msg_id: str, *, reason: str = "") -> dict[str, Any]:
        """Redact/delete a message (allowed by original author or higher-ranked moderator/admin/owner)."""
        orig = self.store.get_message(msg_id)
        if orig is None:
            msg = f"Message not found: {msg_id}"
            raise ValueError(msg)
        room_id = str(orig["room_id"])
        room = self.store.get_room(room_id)
        if room is None:
            msg = f"Room not found: {room_id}"
            raise ValueError(msg)

        me = self.store.get_room_member(room_id, self.public_key_hex)
        author_rec = self.store.get_room_member(room_id, orig["sender_pk"])
        RoomStateReducer.check_event_authorized(
            room_type=room["room_type"],
            sender_pk=self.public_key_hex,
            sender_role=me["role"] if me else RoomRole.MEMBER.value,
            sender_status=me["status"] if me else "active",
            payload={"type": "chat.redact", "target_msg_id": msg_id},
            original_msg_sender_pk=orig["sender_pk"],
            original_author_role=author_rec["role"]
            if author_rec
            else RoomRole.MEMBER.value,
        )

        ev_payload = {
            "type": "chat.redact",
            "target_msg_id": msg_id,
            "reason": reason,
        }
        if room["room_type"] == "direct":
            peers = [m for m in room["members"] if m != self.public_key_hex]
            if peers:
                await self._send_direct_payload(
                    peers[0], ev_payload, room_id=room_id, persist_local=False
                )
        else:
            await self._publish_room_event(room_id, ev_payload, persist_message=False)
        scrubbed = self.store.apply_message_redaction(
            msg_id, self.public_key_hex, reason=reason
        )
        self._emit_event("message_redacted", scrubbed or {"msg_id": msg_id})
        return scrubbed or {}

    async def react_message(
        self, msg_id: str, emoji: str, *, remove: bool = False
    ) -> dict[str, Any]:
        """Add or remove an emoji reaction on ``msg_id`` across 1:1 or multiuser rooms."""
        orig = self.store.get_message(msg_id)
        if orig is None:
            msg = f"Message not found: {msg_id}"
            raise ValueError(msg)
        room_id = str(orig["room_id"])
        room = self.store.get_room(room_id)
        if room is None:
            msg = f"Room not found: {room_id}"
            raise ValueError(msg)

        ev_payload = {
            "type": "chat.reaction",
            "target_msg_id": msg_id,
            "emoji": emoji.strip(),
            "remove": bool(remove),
        }
        if room["room_type"] == "direct":
            peers = [m for m in room["members"] if m != self.public_key_hex]
            if peers:
                await self._send_direct_payload(
                    peers[0], ev_payload, room_id=room_id, persist_local=False
                )
        else:
            await self._publish_room_event(room_id, ev_payload, persist_message=False)
        reactions = self.store.add_or_remove_reaction(
            room_id=room_id,
            msg_id=msg_id,
            sender_pk=self.public_key_hex,
            emoji=emoji.strip(),
            remove=remove,
        )
        return {"msg_id": msg_id, "room_id": room_id, "reactions": reactions}

    async def pin_message(self, msg_id: str, *, pinned: bool = True) -> dict[str, Any]:
        """Pin or unpin a message in a multiuser room (owner/admin)."""
        orig = self.store.get_message(msg_id)
        if orig is None:
            msg = f"Message not found: {msg_id}"
            raise ValueError(msg)
        room_id = str(orig["room_id"])
        room = self.store.get_room(room_id)
        if room is None or room["room_type"] == "direct":
            msg = f"Multiuser room not found: {room_id}"
            raise ValueError(msg)

        me = self.store.get_room_member(room_id, self.public_key_hex)
        RoomStateReducer.check_event_authorized(
            room_type=room["room_type"],
            sender_pk=self.public_key_hex,
            sender_role=me["role"] if me else RoomRole.OWNER.value,
            sender_status=me["status"] if me else "active",
            payload={"type": "room.pin", "target_msg_id": msg_id},
        )
        self.store.set_message_pinned(msg_id, pinned=pinned)
        await self._publish_room_event(
            room_id,
            {"type": "room.pin", "target_msg_id": msg_id, "pinned": bool(pinned)},
            content_type="application/vnd.ccbt.room-control+json",
            persist_message=False,
        )
        return {"msg_id": msg_id, "room_id": room_id, "pinned": bool(pinned)}

    # ------------------------------------------------------ presence & typing
    def build_signed_presence(
        self, room_id: str, status: str = "online", nickname: str = ""
    ) -> dict[str, Any]:
        """Build an Ed25519-signed ephemeral room presence/typing payload."""
        norm_status = status.strip().lower()
        if norm_status not in {"online", "idle", "typing", "offline"}:
            msg = f"Invalid presence status: {status}"
            raise ValueError(msg)
        core = {
            "nickname": nickname,
            "room_id": room_id,
            "sender_pk": self.public_key_hex,
            "status": norm_status,
            "ts": round(time.time(), 6),
        }
        transcript = b"ccbt-presence-v2:" + json.dumps(
            core, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        sig = self.key_manager.sign_message(transcript).hex()
        return {**core, "signature": sig}

    async def publish_presence(
        self, room_id: str, status: str = "online", nickname: str = ""
    ) -> dict[str, Any]:
        """Record and broadcast ephemeral signed presence/typing to online room peers."""
        signed = self.build_signed_presence(room_id, status=status, nickname=nickname)
        self.receive_presence(signed)
        if (
            self.enable_presence
            and self.enable_direct_bep10
            and self.relay.allows_direct_transport
        ):
            frame = self.extension.build_presence_frame(signed)
            room = self.store.get_room(room_id)
            if room:
                for member_pk in room.get("members", []):
                    if (
                        member_pk != self.public_key_hex
                        and member_pk in self._direct_sync_handlers
                    ):
                        res = self._direct_sync_handlers[member_pk](frame)
                        if hasattr(res, "__await__"):
                            await res
        return signed

    def receive_presence(self, payload: dict[str, Any]) -> bool:
        """Verify Ed25519 signature & freshness on ephemeral ``MSG_PRESENCE`` payload."""
        if not self.enable_presence:
            return False
        sender_pk = str(payload.get("sender_pk", "")).lower()
        sig_hex = str(payload.get("signature", ""))
        room_id = str(payload.get("room_id", ""))
        ts = float(payload.get("ts", 0.0))
        if len(sender_pk) != 64 or not sig_hex or not room_id:
            return False
        if abs(time.time() - ts) > 120.0:
            return False

        member = self.store.get_room_member(room_id, sender_pk)
        if member and member["status"] in {"banned", "kicked"}:
            return False

        core = {
            "nickname": str(payload.get("nickname", "")),
            "room_id": room_id,
            "sender_pk": sender_pk,
            "status": str(payload.get("status", "online")),
            "ts": round(ts, 6),
        }
        transcript = b"ccbt-presence-v2:" + json.dumps(
            core, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        try:
            ok = self.key_manager.verify_signature(
                transcript, bytes.fromhex(sig_hex), bytes.fromhex(sender_pk)
            )
        except Exception:
            return False
        if not ok:
            return False

        room_pres = self._presence_state.setdefault(room_id, {})
        if core["status"] == "offline":
            room_pres.pop(sender_pk, None)
        else:
            room_pres[sender_pk] = {
                "public_key": sender_pk,
                "status": core["status"],
                "nickname": core["nickname"],
                "ts": ts,
            }
        self._emit_event("presence_updated", {"room_id": room_id, **core})
        return True

    def get_room_presence(self, room_id: str) -> list[dict[str, Any]]:
        """Return active non-expired presence & typing states for ``room_id``."""
        now = time.time()
        room_pres = self._presence_state.get(room_id, {})
        active: list[dict[str, Any]] = []
        expired_keys: list[str] = []
        for pk, item in room_pres.items():
            age = now - float(item.get("ts", 0.0))
            st = str(item.get("status", "online"))
            if st == "typing" and age > self.TYPING_TTL_SECONDS:
                if age <= self.PRESENCE_TTL_SECONDS:
                    active.append({**item, "status": "online"})
                else:
                    expired_keys.append(pk)
            elif age <= self.PRESENCE_TTL_SECONDS:
                active.append(dict(item))
            else:
                expired_keys.append(pk)
        for pk in expired_keys:
            room_pres.pop(pk, None)
        return active

    # ------------------------------------------------------ anti-entropy DAG sync
    def handle_sync_request(
        self, payload: dict[str, Any], *, peer_pk: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        """Serve causally ordered encrypted ``SecureEnvelopeV2``s for ``MSG_SYNC_REQ``."""
        room_id = str(payload.get("room_id", ""))
        room = self.store.get_room(room_id)
        if room is None or room["room_type"] == "direct":
            return None
        if peer_pk:
            member = self.store.get_room_member(room_id, peer_pk)
            if member and member["status"] in {"banned", "kicked"}:
                return None
            if room["room_type"] != "swarm" and (
                member is None or member["status"] != "active"
            ):
                return None

        since_lamport = int(payload.get("since_lamport", 0))
        known_heads = {str(h) for h in (payload.get("known_heads") or []) if h}
        limit = int(payload.get("limit", 64))
        envelopes, has_more = self.store.get_sync_envelopes(
            room_id,
            since_lamport=since_lamport,
            exclude_msg_ids=known_heads,
            limit=limit,
        )
        return {
            "room_id": room_id,
            "envelopes": envelopes,
            "has_more": has_more,
        }

    async def ingest_sync_response(
        self, payload: dict[str, Any], *, transport: str = "dag_sync"
    ) -> int:
        """Ingest missing ``SecureEnvelopeV2`` records returned in ``MSG_SYNC_RESP``."""
        envelopes_raw = payload.get("envelopes") or []
        ingested = 0
        for env_dict in envelopes_raw:
            if not isinstance(env_dict, dict):
                continue
            mid = str(env_dict.get("msg_id", ""))
            if mid and self.store.get_message(mid) is not None:
                continue
            try:
                env = SecureEnvelopeV2.from_dict(env_dict)
                if await self.receive_envelope(env, transport=transport):
                    ingested += 1
            except Exception as exc:
                logger.debug("Skipped sync envelope %s: %s", mid, exc)
        return ingested

    async def sync_room_dag(self, room_id: str) -> dict[str, Any]:
        """Run anti-entropy DAG sync over connected BEP 10 peers + blind relays/onion hubs."""
        room = self.store.get_room(room_id)
        if room is None:
            msg = f"Unknown room_id: {room_id}"
            raise ValueError(msg)

        heads, max_lamport = self.store.get_dag_frontier(room_id)
        bep10_synced = 0
        if self.enable_direct_bep10 and self.relay.allows_direct_transport:
            req_frame = self.extension.build_sync_req_frame(
                room_id,
                since_lamport=max(0, max_lamport - 16),
                known_heads=heads,
            )
            for member_pk in room.get("members", []):
                if (
                    member_pk != self.public_key_hex
                    and member_pk in self._direct_sync_handlers
                ):
                    resp_frame = self._direct_sync_handlers[member_pk](req_frame)
                    if hasattr(resp_frame, "__await__"):
                        resp_frame = await resp_frame
                    if isinstance(resp_frame, bytes) and resp_frame:
                        _, resp_payload = MessengerExtension.decode_frame(resp_frame)
                        bep10_synced += await self.ingest_sync_response(resp_payload)

        relay_res = await self.sync_offline_and_relays()
        return {
            "room_id": room_id,
            "bep10_ingested": bep10_synced,
            "relay_ingested": relay_res["ingested"],
            "dag_heads": self.store.get_dag_frontier(room_id)[0],
        }

    # ------------------------------------------------------ attachments & XET updates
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

        rec = await self._publish_room_event(
            room_id,
            payload,
            content_type="application/vnd.ccbt.attachment+json",
        )
        self.store.update_message_status(
            rec["msg_id"], "sent", transport=str(descriptor["transport"])
        )
        return self.store.get_message(rec["msg_id"]) or rec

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
            room = self.store.get_room(target_room)
            if room and room["room_type"] != "direct":
                rec = await self._publish_room_event(
                    target_room,
                    invite,
                    content_type="application/vnd.ccbt.xet-invite+json",
                )
            else:
                rec = await self.send_message(invite["text"], room_id=target_room)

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
            return await self._publish_room_event(
                room_id,
                update_payload,
                content_type="application/vnd.ccbt.xet-live-update+json",
                emit_name="live_file_update",
            )
        msg = "Either recipient_pk_hex or room_id is required to publish a file update"
        raise ValueError(msg)

    # --------------------------------------------------------- inbound receive
    def _resolve_swarm_fallback_seed(
        self, room_id: str, epoch: int, sender_pk_hex: str
    ) -> Optional[bytes]:
        room = self.store.get_room(room_id)
        if room is None or room.get("room_type") != "swarm" or epoch != 0:
            return None
        secret = self.crypto._room_epoch_secrets.get((room_id, 0))  # noqa: SLF001
        if secret is None:
            return None
        return derive_swarm_sender_seed(secret, sender_pk_hex)

    async def _flush_pending_room_envelopes(self) -> None:
        if not self._pending_room_envelopes:
            return
        queued = list(self._pending_room_envelopes)
        self._pending_room_envelopes.clear()
        for env, tr in queued:
            await self.receive_envelope(env, transport=tr, _allow_defer=False)

    async def receive_envelope(
        self,
        envelope: SecureEnvelopeV2,
        *,
        transport: str = "direct",
        _allow_defer: bool = True,
    ) -> bool:
        """Verify, decrypt, authorize, and ingest an inbound ``SecureEnvelopeV2``."""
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

        # Rejectbanned senders before advancing ratchet state
        existing_member = self.store.get_room_member(envelope.room_id, sender_hex)
        if existing_member and existing_member["status"] == "banned":
            logger.warning(
                "Dropped envelope %s from banned room sender %s",
                envelope.msg_id,
                sender_hex[:16],
            )
            return False

        try:
            if envelope.recipient_public_key is not None:
                raw = self.crypto.decrypt_direct_envelope(envelope)
            else:
                if sender_hex == self.public_key_hex and self.store.get_message(
                    envelope.msg_id
                ):
                    # Self-echo pulled from shared room blind relay
                    return False
                fallback_seed = self._resolve_swarm_fallback_seed(
                    envelope.room_id, envelope.epoch, sender_hex
                )
                raw = self.crypto.decrypt_room_envelope(
                    envelope, fallback_sender_seed=fallback_seed
                )
            payload = json.loads(raw.decode("utf-8"))
        except SecureMessageError as exc:
            if (
                _allow_defer
                and envelope.recipient_public_key is None
                and "Missing Sender Key" in str(exc)
                and len(self._pending_room_envelopes) < 256
            ):
                self._pending_room_envelopes.append((envelope, transport))
                return False
            logger.warning(
                "Rejected inbound SecureEnvelopeV2 %s: %s", envelope.msg_id, exc
            )
            return False
        except ValueError as exc:
            logger.warning(
                "Malformed JSON in SecureEnvelopeV2 %s: %s", envelope.msg_id, exc
            )
            return False

        self.store.touch_contact_seen(sender_hex, envelope.timestamp)
        ev_type = str(payload.get("type", "chat.text"))

        # 1. Direct 1:1 room Sender Key / Epoch Rotation / Invite Join bundles
        if ev_type == "room.sender_key":
            rid = str(payload["room_id"])
            ep = int(payload.get("epoch", 0))
            if payload.get("epoch_secret_hex"):
                self.crypto.set_room_epoch_secret(
                    rid, ep, bytes.fromhex(str(payload["epoch_secret_hex"]))
                )
            sk_bytes = bytes.fromhex(str(payload["sender_key_hex"]))
            self.crypto.register_peer_sender_key(
                rid, envelope.sender_public_key, sk_bytes, epoch=ep
            )
            # Ensure we also create & reciprocate our own Sender Key for (rid, ep)
            already_had_room = self.store.get_room(rid) is not None
            own_sk = self.crypto.get_or_create_own_sender_key(rid, epoch=ep)
            self.store.save_state("sender_keys", self.crypto.export_sender_keys())

            genesis_dict = payload.get("genesis") or {}
            if (
                genesis_dict
                and genesis_dict.get("signature")
                and not RoomGenesis.from_dict(genesis_dict).verify(self.key_manager)
            ):
                logger.warning("Rejected room.sender_key with invalid genesis sig")
                return False

            members_list = list(
                payload.get("members") or [sender_hex, self.public_key_hex]
            )
            self.store.upsert_room(
                rid,
                str(payload.get("room_name", rid)),
                room_type=str(payload.get("room_type", "group")),
                topic=str(payload.get("topic", "")),
                epoch=ep,
                workspace_id=payload.get("workspace_id"),
                info_hash_hex=payload.get("info_hash_hex"),
                onion_hub_url=payload.get("onion_hub_url"),
                relay_urls=payload.get("relay_urls"),
                genesis=genesis_dict if genesis_dict else None,
                members=members_list,
            )
            roles_map = payload.get("member_roles") or {}
            creator_pk = str(genesis_dict.get("creator_pk") or sender_hex).lower()
            for m_pk in members_list:
                norm_m = str(m_pk).lower()
                role = str(
                    roles_map.get(
                        norm_m,
                        RoomRole.OWNER.value
                        if norm_m == creator_pk
                        else RoomRole.MEMBER.value,
                    )
                )
                self.store.upsert_room_member(
                    rid, norm_m, role=role, status="active", joined_epoch=ep
                )

            if not already_had_room and not payload.get("reciprocated"):
                await self._send_direct_payload(
                    sender_hex,
                    {
                        "type": "room.sender_key",
                        "room_id": rid,
                        "room_name": str(payload.get("room_name", rid)),
                        "room_type": str(payload.get("room_type", "group")),
                        "epoch": ep,
                        "members": members_list,
                        "sender_key_hex": own_sk.hex(),
                        "reciprocated": True,
                    },
                    room_id=rid,
                    content_type="application/vnd.ccbt.sender-key+json",
                    persist_local=False,
                )
            await self._flush_pending_room_envelopes()
            return True

        if ev_type == "room.epoch_rotate" and envelope.recipient_public_key is not None:
            rid = str(payload["room_id"])
            room = self.store.get_room(rid)
            sender_rec = self.store.get_room_member(rid, sender_hex)
            try:
                RoomStateReducer.check_event_authorized(
                    room_type=room["room_type"] if room else "group",
                    sender_pk=sender_hex,
                    sender_role=sender_rec["role"] if sender_rec else None,
                    sender_status=sender_rec["status"] if sender_rec else None,
                    payload=payload,
                )
            except RoomAuthError as exc:
                logger.warning("Rejected unauthorized room.epoch_rotate: %s", exc)
                return False

            ep = int(payload["epoch"])
            epoch_secret = bytes.fromhex(str(payload["epoch_secret_hex"]))
            peer_seed = bytes.fromhex(str(payload["sender_key_hex"]))
            _, _, my_new_seed = self.crypto.rotate_room_epoch(
                rid, new_epoch=ep, epoch_secret=epoch_secret
            )
            self.crypto.register_peer_sender_key(
                rid, envelope.sender_public_key, peer_seed, epoch=ep
            )
            self.store.save_state("sender_keys", self.crypto.export_sender_keys())

            active_members = [
                str(m).lower()
                for m in (
                    payload.get("active_members") or (room["members"] if room else [])
                )
            ]
            if room:
                self.store.upsert_room(
                    rid,
                    room["name"],
                    room_type=room["room_type"],
                    epoch=ep,
                    members=active_members,
                )
            # Distribute our new epoch Sender Key to all active members
            for m_pk in active_members:
                if m_pk != self.public_key_hex:
                    await self._send_direct_payload(
                        m_pk,
                        {
                            "type": "room.sender_key",
                            "room_id": rid,
                            "room_name": room["name"] if room else rid,
                            "room_type": room["room_type"] if room else "group",
                            "epoch": ep,
                            "members": active_members,
                            "sender_key_hex": my_new_seed.hex(),
                            "reciprocated": True,
                        },
                        room_id=rid,
                        content_type="application/vnd.ccbt.sender-key+json",
                        persist_local=False,
                    )
            await self._flush_pending_room_envelopes()
            return True

        # Handle direct or room-level room.member_join carrying signed invite + Sender Key
        if ev_type == "room.member_join":
            rid = str(payload.get("room_id", envelope.room_id))
            ep = int(payload.get("epoch", envelope.epoch))
            invite_uri = payload.get("invite_uri")
            granted_role = str(payload.get("role", RoomRole.MEMBER.value)).lower()
            if invite_uri:
                try:
                    inv_doc = decode_and_verify_room_invite_uri(
                        str(invite_uri), self.key_manager
                    )
                    if str(inv_doc.get("room_id")) != rid:
                        return False
                    inviter_rec = self.store.get_room_member(
                        rid, str(inv_doc["inviter_pk"])
                    )
                    RoomStateReducer.check_event_authorized(
                        room_type=str(inv_doc.get("room_type", "group")),
                        sender_pk=str(inv_doc["inviter_pk"]),
                        sender_role=inviter_rec["role"]
                        if inviter_rec
                        else RoomRole.OWNER.value,
                        sender_status=inviter_rec["status"]
                        if inviter_rec
                        else "active",
                        payload={"type": "room.member_invite"},
                    )
                    granted_role = str(
                        inv_doc.get("role", RoomRole.MEMBER.value)
                    ).lower()
                except Exception as exc:
                    logger.warning("Rejected invalid room.member_join invite: %s", exc)
                    return False

            if payload.get("sender_key_hex"):
                self.crypto.register_peer_sender_key(
                    rid,
                    envelope.sender_public_key,
                    bytes.fromhex(str(payload["sender_key_hex"])),
                    epoch=ep,
                )
                self.store.save_state("sender_keys", self.crypto.export_sender_keys())

            self.store.upsert_room_member(
                rid,
                sender_hex,
                role=granted_role,
                nickname=str(payload.get("nickname", f"peer-{sender_hex[:8]}")),
                status="active",
                joined_epoch=ep,
                invited_by=str(payload.get("invited_by", "")),
            )
            # Share existing room members' Sender Keys (at least ours!) back to joiner if 1:1
            if envelope.recipient_public_key is not None:
                room = self.store.get_room(rid)
                own_sk = self.crypto.get_or_create_own_sender_key(rid, epoch=ep)
                members_now = [
                    m["public_key"] for m in self.store.list_room_members(rid)
                ]
                await self._send_direct_payload(
                    sender_hex,
                    {
                        "type": "room.sender_key",
                        "room_id": rid,
                        "room_name": room["name"] if room else rid,
                        "room_type": room["room_type"] if room else "group",
                        "epoch": ep,
                        "members": members_now,
                        "sender_key_hex": own_sk.hex(),
                        "reciprocated": True,
                    },
                    room_id=rid,
                    content_type="application/vnd.ccbt.sender-key+json",
                    persist_local=False,
                )
                await self._flush_pending_room_envelopes()
                return True

        # 2. Enforce causal room authorization on multiuser room envelopes
        room = self.store.get_room(envelope.room_id)
        if room is not None and room["room_type"] != "direct":
            sender_rec = self.store.get_room_member(envelope.room_id, sender_hex)
            target_pk = str(payload.get("target_pk", "")).lower()
            target_rec = (
                self.store.get_room_member(envelope.room_id, target_pk)
                if target_pk
                else None
            )
            target_msg_id = str(payload.get("target_msg_id", ""))
            orig_msg = self.store.get_message(target_msg_id) if target_msg_id else None
            orig_author_rec = (
                self.store.get_room_member(envelope.room_id, orig_msg["sender_pk"])
                if orig_msg
                else None
            )
            try:
                RoomStateReducer.check_event_authorized(
                    room_type=room["room_type"],
                    sender_pk=sender_hex,
                    sender_role=sender_rec["role"] if sender_rec else None,
                    sender_status=sender_rec["status"] if sender_rec else None,
                    payload=payload,
                    target_current_role=target_rec["role"] if target_rec else None,
                    original_msg_sender_pk=orig_msg["sender_pk"] if orig_msg else None,
                    original_author_role=orig_author_rec["role"]
                    if orig_author_rec
                    else None,
                )
            except RoomAuthError as exc:
                logger.warning(
                    "Rejected unauthorized room event %s in %s from %s: %s",
                    ev_type,
                    envelope.room_id,
                    sender_hex[:16],
                    exc,
                )
                return False

            if room["room_type"] == "swarm" and sender_rec is None:
                self.store.upsert_room_member(
                    envelope.room_id,
                    sender_hex,
                    role=RoomRole.MEMBER.value,
                    nickname=f"peer-{sender_hex[:8]}",
                    status="active",
                )

            lamport_ts = int(payload.get("lamport_ts", envelope.seq))
            if envelope.recipient_public_key is None:
                self.store.record_dag_envelope(
                    room_id=envelope.room_id,
                    msg_id=envelope.msg_id,
                    epoch=envelope.epoch,
                    lamport_ts=lamport_ts,
                    parents=list(envelope.parents),
                    envelope_dict=envelope.to_dict(),
                )

        # 3. Apply state mutations for room control & rich chat events
        if ev_type == "room.member_leave":
            rec = self.store.get_room_member(envelope.room_id, sender_hex)
            self.store.upsert_room_member(
                envelope.room_id,
                sender_hex,
                role=rec["role"] if rec else "member",
                status="left",
            )
        elif ev_type in {"room.member_kick", "room.member_ban"}:
            target = str(payload.get("target_pk", "")).lower()
            is_ban = ev_type == "room.member_ban"
            if target:
                self.store.upsert_room_member(
                    envelope.room_id,
                    target,
                    role=RoomRole.BANNED.value if is_ban else RoomRole.MEMBER.value,
                    status="banned" if is_ban else "kicked",
                )
        elif ev_type == "room.role_change":
            target = str(payload.get("target_pk", "")).lower()
            new_r = str(payload.get("new_role", RoomRole.MEMBER.value)).lower()
            if target:
                self.store.upsert_room_member(
                    envelope.room_id, target, role=new_r, status="active"
                )
        elif ev_type == "room.topic" and room is not None:
            self.store.upsert_room(
                envelope.room_id,
                str(payload.get("name", room["name"])),
                room_type=room["room_type"],
                topic=str(payload.get("topic", "")),
            )
        elif ev_type == "room.pin":
            t_mid = str(payload.get("target_msg_id", ""))
            if t_mid:
                self.store.set_message_pinned(
                    t_mid, pinned=bool(payload.get("pinned", True))
                )
            return True
        elif ev_type == "chat.edit":
            t_mid = str(payload.get("target_msg_id", ""))
            updated = self.store.apply_message_edit(
                t_mid,
                str(payload.get("new_text", "")),
                float(payload.get("edited_at", envelope.timestamp)),
            )
            if updated:
                self._emit_event("message_edited", updated)
            return True
        elif ev_type == "chat.redact":
            t_mid = str(payload.get("target_msg_id", ""))
            scrubbed = self.store.apply_message_redaction(
                t_mid, sender_hex, reason=str(payload.get("reason", ""))
            )
            if scrubbed:
                self._emit_event("message_redacted", scrubbed)
            return True
        elif ev_type == "chat.reaction":
            t_mid = str(payload.get("target_msg_id", ""))
            if t_mid:
                self.store.add_or_remove_reaction(
                    room_id=envelope.room_id,
                    msg_id=t_mid,
                    sender_pk=sender_hex,
                    emoji=str(payload.get("emoji", "")),
                    remove=bool(payload.get("remove", False)),
                )
                self._emit_event(
                    "message_reaction",
                    {"room_id": envelope.room_id, "msg_id": t_mid, **payload},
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
            epoch=envelope.epoch,
            lamport_ts=int(payload.get("lamport_ts", envelope.seq)),
            parents=list(envelope.parents),
            reply_to=payload.get("reply_to"),
        )
        self.store.save_state("sender_keys", self.crypto.export_sender_keys())

        if ev_type == "xet.workspace_invite" and self.auto_accept_workspace_invites:
            contact = self.store.get_contact(sender_hex)
            if contact and contact.get("trusted"):
                self.accept_workspace_invite(envelope.msg_id)

        self._emit_event("message_received", record)
        await self._flush_pending_room_envelopes()
        return True

    async def sync_offline_and_relays(self) -> dict[str, Any]:
        """Pull pending E2EE envelopes from blind relays, OnionRoomHubs & DHT mailboxes."""
        pk_bytes = self.key_manager.get_public_key_bytes()
        own_tag = blake3(b"ccbt-relay-tag:" + pk_bytes).hexdigest()[:32]

        shared_room_tags: set[str] = set()
        extra_room_relays: list[str] = []
        for r in self.store.list_rooms():
            if r["room_type"] == "direct":
                continue
            rid = r["room_id"]
            cur_ep = int(r.get("epoch", 0))
            for ep in range(max(0, cur_ep - 1), cur_ep + 1):
                shared_room_tags.add(self.crypto.derive_blind_room_tag(rid, ep))
            # Legacy unblinded fallback tag for interoperability with v1 peers
            shared_room_tags.add(
                blake3(b"ccbt-relay-tag:" + rid.encode("utf-8")).hexdigest()[:32]
            )
            for rurl in r.get("relay_urls") or []:
                if rurl not in extra_room_relays:
                    extra_room_relays.append(rurl)

        # Pull own 1:1 mailbox FIRST so any room.sender_key / room.epoch_rotate bundles
        # are installed before room ciphertexts are decrypted!
        envelopes_own = await self.relay.pull_envelopes(
            [own_tag], extra_relay_urls=extra_room_relays
        )
        envelopes_rooms = await self.relay.pull_envelopes(
            sorted(shared_room_tags),
            extra_relay_urls=extra_room_relays,
            shared_tags=shared_room_tags,
        )
        envelopes_raw = [*envelopes_own, *envelopes_rooms]

        bep44_hex = SecureRelayClient.compute_bep44_inbox_target(pk_bytes).hex()
        envelopes_raw.extend(LoopbackRelayHub.pull("offline-dht", bep44_hex))

        ingested = 0
        for env_dict in envelopes_raw:
            try:
                mid = str(env_dict.get("msg_id", ""))
                if mid and self.store.get_message(mid) is not None:
                    continue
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
