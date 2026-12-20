"""Command executor for End-to-End Encrypted P2P Messenger & Secure Relay."""

from __future__ import annotations

from typing import Any, Optional

from ccbt.executor.base import CommandExecutor, CommandResult


class MessengerExecutor(CommandExecutor):
    """Routes ``msg.*`` commands to the active ``SessionAdapter``."""

    async def execute(
        self,
        command: str,
        *args: Any,
        **kwargs: Any,
    ) -> CommandResult:
        """Execute a ``msg.*`` command."""
        try:
            if command == "msg.status":
                return CommandResult(
                    success=True, data=await self.adapter.msg_get_status()
                )
            if command == "msg.identity":
                return CommandResult(
                    success=True, data=await self.adapter.msg_get_identity()
                )
            if command == "msg.contact_add":
                public_key = str(
                    args[0] if args else kwargs.get("public_key", "")
                ).strip()
                alias = str(
                    args[1] if len(args) > 1 else kwargs.get("alias", "")
                ).strip()
                trusted = bool(kwargs.get("trusted", True))
                notes = str(kwargs.get("notes", ""))
                relay_hints = kwargs.get("relay_hints")
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_add_contact(
                        public_key=public_key,
                        alias=alias,
                        trusted=trusted,
                        notes=notes,
                        relay_hints=relay_hints,
                    ),
                )
            if command == "msg.contact_remove":
                public_key = str(
                    args[0] if args else kwargs.get("public_key", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_remove_contact(public_key),
                )
            if command == "msg.contact_list":
                return CommandResult(
                    success=True,
                    data={"contacts": await self.adapter.msg_list_contacts()},
                )
            if command == "msg.room_create":
                name = str(args[0] if args else kwargs.get("name", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_create_room(
                        name=name,
                        members=kwargs.get("members"),
                        workspace_id=kwargs.get("workspace_id"),
                        room_type=str(kwargs.get("room_type", "group")),
                        topic=str(kwargs.get("topic", "")),
                        relay_urls=kwargs.get("relay_urls"),
                        onion_hub_url=kwargs.get("onion_hub_url"),
                        host_onion_hub=bool(kwargs.get("host_onion_hub", False)),
                        info_hash_hex=kwargs.get("info_hash_hex"),
                    ),
                )
            if command == "msg.room_list":
                return CommandResult(
                    success=True,
                    data={"rooms": await self.adapter.msg_list_rooms()},
                )
            if command == "msg.room_info":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action("info", room_id=room_id),
                )
            if command == "msg.room_invite":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "invite",
                        room_id=room_id,
                        role=str(kwargs.get("role", "member")),
                        ttl_seconds=int(kwargs.get("ttl_seconds", 604800)),
                    ),
                )
            if command == "msg.room_join":
                invite_uri = str(
                    args[0] if args else kwargs.get("invite_uri", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "join",
                        invite_uri=invite_uri,
                        nickname=str(kwargs.get("nickname", "")),
                    ),
                )
            if command == "msg.room_join_swarm":
                swarm_id = str(args[0] if args else kwargs.get("swarm_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "join_swarm",
                        swarm_id=swarm_id,
                        name=str(kwargs.get("name", "")),
                        workspace_id=kwargs.get("workspace_id"),
                        info_hash_hex=kwargs.get("info_hash_hex"),
                        nickname=str(kwargs.get("nickname", "")),
                        relay_urls=kwargs.get("relay_urls"),
                    ),
                )
            if command == "msg.room_leave":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "leave",
                        room_id=room_id,
                        purge_local=bool(kwargs.get("purge_local", False)),
                    ),
                )
            if command == "msg.room_kick":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                target_pk = str(
                    args[1] if len(args) > 1 else kwargs.get("target_pk", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "kick",
                        room_id=room_id,
                        target_pk=target_pk,
                        reason=str(kwargs.get("reason", "")),
                    ),
                )
            if command == "msg.room_ban":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                target_pk = str(
                    args[1] if len(args) > 1 else kwargs.get("target_pk", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "ban",
                        room_id=room_id,
                        target_pk=target_pk,
                        reason=str(kwargs.get("reason", "")),
                    ),
                )
            if command == "msg.room_set_role":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                target_pk = str(
                    args[1] if len(args) > 1 else kwargs.get("target_pk", "")
                ).strip()
                new_role = str(
                    args[2] if len(args) > 2 else kwargs.get("new_role", "member")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "set_role",
                        room_id=room_id,
                        target_pk=target_pk,
                        new_role=new_role,
                    ),
                )
            if command == "msg.room_rotate_keys":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "rotate_keys", room_id=room_id
                    ),
                )
            if command == "msg.room_set_topic":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action(
                        "set_topic",
                        room_id=room_id,
                        topic=str(kwargs.get("topic", "")),
                        name=kwargs.get("name"),
                    ),
                )
            if command == "msg.room_sync":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_room_action("sync", room_id=room_id),
                )
            if command == "msg.send":
                text = str(args[0] if args else kwargs.get("text", ""))
                recipient = kwargs.get("recipient")
                room_id = kwargs.get("room_id")
                reply_to = kwargs.get("reply_to")
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_send(
                        text=text,
                        recipient=recipient,
                        room_id=room_id,
                        reply_to=reply_to,
                    ),
                )
            if command == "msg.send_attachment":
                file_path = str(
                    args[0] if args else kwargs.get("file_path", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_send_attachment(
                        file_path=file_path,
                        caption=str(kwargs.get("caption", "")),
                        recipient=kwargs.get("recipient"),
                        room_id=kwargs.get("room_id"),
                        transport=kwargs.get("transport"),
                    ),
                )
            if command == "msg.fetch_attachment":
                msg_id = str(args[0] if args else kwargs.get("msg_id", "")).strip()
                output_path = str(
                    args[1] if len(args) > 1 else kwargs.get("output_path", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_fetch_attachment(
                        msg_id=msg_id, output_path=output_path
                    ),
                )
            if command == "msg.share_workspace":
                folder_path = str(
                    args[0] if args else kwargs.get("folder_path", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_share_workspace(
                        folder_path=folder_path,
                        recipient=kwargs.get("recipient"),
                        room_id=kwargs.get("room_id"),
                        sync_mode=str(kwargs.get("sync_mode", "best_effort")),
                        include_magic_seed=bool(kwargs.get("include_magic_seed", True)),
                    ),
                )
            if command == "msg.accept_invite":
                msg_id = str(args[0] if args else kwargs.get("msg_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_accept_invite(msg_id=msg_id),
                )
            if command == "msg.publish_file_update":
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_publish_file_update(
                        workspace_id=str(kwargs.get("workspace_id", "")),
                        folder_root=str(kwargs.get("folder_root", "")),
                        relative_path=str(kwargs.get("relative_path", "")),
                        change_type=str(kwargs.get("change_type", "modified")),
                        recipient=kwargs.get("recipient"),
                        room_id=kwargs.get("room_id"),
                    ),
                )
            if command == "msg.history":
                room_id: Optional[str] = kwargs.get("room_id")
                limit = int(kwargs.get("limit", 100))
                return CommandResult(
                    success=True,
                    data={
                        "messages": await self.adapter.msg_list_messages(
                            room_id=room_id, limit=limit
                        )
                    },
                )
            if command == "msg.mark_read":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_mark_read(room_id=room_id),
                )
            if command == "msg.sync_offline":
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_sync_offline(),
                )
            if command == "msg.relay_status":
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_get_relay_status(),
                )
            if command == "msg.configure_relay":
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_configure_relay(
                        enable_secure_relay=kwargs.get("enable_secure_relay"),
                        relay_urls=kwargs.get("relay_urls"),
                        auth_token=kwargs.get("auth_token"),
                        secure_relay_only=kwargs.get("secure_relay_only"),
                        trusted_relay_peers=kwargs.get("trusted_relay_peers"),
                        enable_dht_offline_inbox=kwargs.get("enable_dht_offline_inbox"),
                        offline_store_backend=kwargs.get("offline_store_backend"),
                        offline_ttl_seconds=kwargs.get("offline_ttl_seconds"),
                    ),
                )
            if command == "msg.edit":
                msg_id = str(args[0] if args else kwargs.get("msg_id", "")).strip()
                new_text = str(args[1] if len(args) > 1 else kwargs.get("new_text", ""))
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_message_action(
                        "edit", msg_id=msg_id, new_text=new_text
                    ),
                )
            if command == "msg.redact":
                msg_id = str(args[0] if args else kwargs.get("msg_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_message_action(
                        "redact",
                        msg_id=msg_id,
                        reason=str(kwargs.get("reason", "")),
                    ),
                )
            if command == "msg.react":
                msg_id = str(args[0] if args else kwargs.get("msg_id", "")).strip()
                emoji = str(
                    args[1] if len(args) > 1 else kwargs.get("emoji", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_message_action(
                        "react",
                        msg_id=msg_id,
                        emoji=emoji,
                        remove=bool(kwargs.get("remove", False)),
                    ),
                )
            if command == "msg.pin":
                msg_id = str(args[0] if args else kwargs.get("msg_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_message_action(
                        "pin",
                        msg_id=msg_id,
                        pinned=bool(kwargs.get("pinned", True)),
                    ),
                )
            if command == "msg.presence":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_message_action(
                        "presence",
                        room_id=room_id,
                        status=str(kwargs.get("status", "online")),
                        nickname=str(kwargs.get("nickname", "")),
                    ),
                )
            if command == "msg.room_presence":
                room_id = str(args[0] if args else kwargs.get("room_id", "")).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.msg_message_action(
                        "get_presence", room_id=room_id
                    ),
                )
            return CommandResult(
                success=False, error=f"Unknown messenger command: {command}"
            )
        except Exception as exc:
            return CommandResult(success=False, error=str(exc))
