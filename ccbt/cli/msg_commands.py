"""CLI commands for End-to-End Encrypted P2P Messenger & Secure Relay (``btbt msg``)."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

import click
from rich.console import Console
from rich.table import Table

from ccbt.daemon.ipc_client import IPCClient
from ccbt.executor.executor import UnifiedCommandExecutor
from ccbt.executor.session_adapter import DaemonSessionAdapter, LocalSessionAdapter


async def _with_executor(fn: Any) -> Any:
    """Run ``fn(executor)`` against running daemon if reachable, else local session."""
    client = IPCClient()
    try:
        if await client.is_daemon_running():
            adapter = DaemonSessionAdapter(client)
            executor = UnifiedCommandExecutor(adapter)
            return await fn(executor)
    except Exception:
        pass
    finally:
        await client.close()

    from ccbt.config.config import get_config

    class _MinimalLocalSession:
        def __init__(self) -> None:
            self.config = get_config()
            self.protocol_manager = None

    local_adapter = LocalSessionAdapter(_MinimalLocalSession())  # type: ignore[arg-type]
    executor = UnifiedCommandExecutor(local_adapter)
    return await fn(executor)


@click.group("msg")
def msg_group() -> None:
    """Secure E2EE P2P Messenger, Blind Relay, Attachments & Live XET File Sync."""


@msg_group.command("identity")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def msg_identity(as_json: bool) -> None:
    """Display local Ed25519 messenger public key & safety fingerprint."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.identity")

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    data = res.data or {}
    if as_json:
        click.echo(json.dumps(data, indent=2))
        return
    console.print(
        f"[bold cyan]Ed25519 Public Key:[/bold cyan] {data.get('public_key')}"
    )
    console.print(
        f"[bold green]Safety Fingerprint:[/bold green] {data.get('safety_fingerprint')}"
    )
    console.print(f"Blind Relay Tag:    {data.get('relay_mailbox_tag')}")
    console.print(f"BEP 44 Inbox ID:    {data.get('bep44_inbox_target')}")


@msg_group.command("status")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def msg_status(as_json: bool) -> None:
    """Show P2P messenger, secure relay, and XET magic status."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.status")

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    data = res.data or {}
    if as_json:
        click.echo(json.dumps(data, indent=2))
        return
    ident = data.get("identity", {})
    relay = data.get("relay", {})
    console.print(
        f"[bold]Identity:[/bold] {str(ident.get('public_key', ''))[:16]}... "
        f"({ident.get('safety_fingerprint', '')})"
    )
    console.print(
        f"Contacts: {data.get('contacts_count', 0)} | "
        f"Rooms: {data.get('rooms_count', 0)} | "
        f"Unread: {data.get('unread_total', 0)}"
    )
    console.print(
        f"Secure Relay: {'ENABLED' if relay.get('enable_secure_relay') else 'disabled'} | "
        f"Relay-Only Privacy: {'ACTIVE' if relay.get('secure_relay_only') else 'off'} | "
        f"Relays: {len(relay.get('secure_relay_urls', []))}"
    )


@msg_group.command("contact-add")
@click.argument("public_key")
@click.argument("alias")
@click.option("-r", "--relay-hint", multiple=True, help="Contact blind relay URL hint")
def msg_contact_add(public_key: str, alias: str, relay_hint: tuple[str, ...]) -> None:
    """Add or update a verified Ed25519 messenger contact."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.contact_add",
            public_key=public_key,
            alias=alias,
            relay_hints=list(relay_hint),
        )

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    console.print(f"[green]Added contact[/green] {alias} ({public_key[:16]}...)")


@msg_group.command("contacts")
def msg_contacts() -> None:
    """List verified Ed25519 messenger contacts."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.contact_list")

    res = asyncio.run(_with_executor(_run))
    contacts = (res.data or {}).get("contacts", [])
    table = Table(title="P2P Messenger Contacts")
    table.add_column("Alias", style="cyan")
    table.add_column("Ed25519 Public Key")
    table.add_column("Trusted")
    for c in contacts:
        table.add_row(
            str(c.get("alias", "")),
            str(c.get("public_key", "")),
            "yes" if c.get("trusted") else "no",
        )
    console.print(table)


@msg_group.command("send")
@click.option(
    "-t", "--to", "recipient", default=None, help="Recipient Ed25519 pubkey hex"
)
@click.option("-R", "--room", "room_id", default=None, help="Room ID")
@click.option("-r", "--reply-to", "reply_to", default=None, help="Parent message ID")
@click.argument("text")
def msg_send(
    recipient: Optional[str],
    room_id: Optional[str],
    reply_to: Optional[str],
    text: str,
) -> None:
    """Send an end-to-end encrypted 1:1 or multiuser room message."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.send",
            text=text,
            recipient=recipient,
            room_id=room_id,
            reply_to=reply_to,
        )

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    d = res.data or {}
    console.print(
        f"[green]Sent[/green] msg_id={d.get('msg_id')} via {d.get('transport')} ({d.get('status')})"
    )


@msg_group.command("attach")
@click.option(
    "-t", "--to", "recipient", default=None, help="Recipient Ed25519 pubkey hex"
)
@click.option("-R", "--room", "room_id", default=None, help="Room ID")
@click.option("-c", "--caption", default="", help="Optional attachment caption")
@click.option(
    "-X",
    "--transport",
    type=click.Choice(["auto", "inline", "xet_cas", "ipfs"]),
    default="auto",
)
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
def msg_attach(
    recipient: Optional[str],
    room_id: Optional[str],
    caption: str,
    transport: str,
    file_path: str,
) -> None:
    """Encrypt a file with a random 256-bit CEK and send over Inline/CAS/IPFS."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.send_attachment",
            file_path=file_path,
            caption=caption,
            recipient=recipient,
            room_id=room_id,
            transport=transport,
        )

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    d = res.data or {}
    console.print(
        f"[green]Attachment sent[/green] msg_id={d.get('msg_id')} transport={d.get('transport')}"
    )


@msg_group.command("history")
@click.option("-R", "--room", "room_id", default=None, help="Filter by Room ID")
@click.option("-n", "--limit", default=50, type=int, help="Max messages")
def msg_history(room_id: Optional[str], limit: int) -> None:
    """List decrypted local message history."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.history", room_id=room_id, limit=limit)

    res = asyncio.run(_with_executor(_run))
    messages = (res.data or {}).get("messages", [])
    for m in messages:
        body = m.get("payload", {}).get("text", "")
        console.print(
            f"[{m.get('direction')}] {str(m.get('sender_pk', ''))[:12]} "
            f"({m.get('transport')}/{m.get('status')}): {body}"
        )


@msg_group.command("relay")
@click.option("-e/--enable/--disable", "enable_relay", default=None)
@click.option("-o/--relay-only/--allow-direct", "relay_only", default=None)
@click.option("-u", "--url", "urls", multiple=True, help="Blind secure relay URL(s)")
@click.option("--token", "auth_token", default=None, help="Bearer token")
def msg_relay(
    enable_relay: Optional[bool],
    relay_only: Optional[bool],
    urls: tuple[str, ...],
    auth_token: Optional[str],
) -> None:
    """View or configure blind E2EE Secure Relay settings."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        if (
            enable_relay is None
            and relay_only is None
            and not urls
            and auth_token is None
        ):
            return await ex.execute("msg.relay_status")
        return await ex.execute(
            "msg.configure_relay",
            enable_secure_relay=enable_relay,
            relay_urls=list(urls) if urls else None,
            auth_token=auth_token,
            secure_relay_only=relay_only,
        )

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    click.echo(json.dumps(res.data or {}, indent=2))


def _emit_result(res: Any, *, as_json: bool, summary: str = "") -> None:
    """Emit JSON or rich summary for a CLI CommandResult."""
    console = Console()
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    data = res.data or {}
    if as_json or not summary:
        click.echo(json.dumps(data, indent=2))
    else:
        console.print(summary)


@msg_group.command("edit")
@click.argument("msg_id")
@click.argument("new_text")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def msg_edit(msg_id: str, new_text: str, as_json: bool) -> None:
    """Edit a previously authored E2EE message."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.edit", msg_id=msg_id, new_text=new_text)

    res = asyncio.run(_with_executor(_run))
    _emit_result(res, as_json=as_json, summary=f"[green]Edited[/green] {msg_id}")


@msg_group.command("redact")
@click.argument("msg_id")
@click.option("-r", "--reason", default="", help="Optional redaction reason")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def msg_redact(msg_id: str, reason: str, as_json: bool) -> None:
    """Cryptographically redact an E2EE message."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.redact", msg_id=msg_id, reason=reason)

    res = asyncio.run(_with_executor(_run))
    _emit_result(res, as_json=as_json, summary=f"[yellow]Redacted[/yellow] {msg_id}")


@msg_group.command("react")
@click.argument("msg_id")
@click.argument("emoji")
@click.option("-u", "--remove", is_flag=True, help="Remove reaction")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def msg_react(msg_id: str, emoji: str, remove: bool, as_json: bool) -> None:
    """Add or remove a signed emoji reaction on a message."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.react", msg_id=msg_id, emoji=emoji, remove=remove)

    res = asyncio.run(_with_executor(_run))
    verb = "Removed reaction" if remove else "Reacted"
    _emit_result(
        res, as_json=as_json, summary=f"[green]{verb}[/green] {emoji} on {msg_id}"
    )


@msg_group.command("pin")
@click.argument("msg_id")
@click.option("-u", "--unpin", is_flag=True, help="Unpin message")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def msg_pin(msg_id: str, unpin: bool, as_json: bool) -> None:
    """Pin or unpin a message in a room (moderator+)."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.pin", msg_id=msg_id, pinned=not unpin)

    res = asyncio.run(_with_executor(_run))
    verb = "Unpinned" if unpin else "Pinned"
    _emit_result(res, as_json=as_json, summary=f"[green]{verb}[/green] {msg_id}")


@msg_group.command("presence")
@click.argument("room_id")
@click.option(
    "-s",
    "--status",
    type=click.Choice(["online", "typing", "idle", "offline"]),
    default="online",
    help="Ephemeral presence status",
)
@click.option("-n", "--nickname", default="", help="Display nickname")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def msg_presence(room_id: str, status: str, nickname: str, as_json: bool) -> None:
    """Broadcast ephemeral Ed25519-signed presence / typing indicator."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.presence", room_id=room_id, status=status, nickname=nickname
        )

    res = asyncio.run(_with_executor(_run))
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[cyan]Presence[/cyan] {status} broadcast to {room_id}",
    )


@msg_group.group("room")
def msg_room_group() -> None:
    """Multiuser E2EE Chatrooms (Group, Workspace, Swarm & Tor Onion Rooms)."""


@msg_room_group.command("create")
@click.argument("name")
@click.option(
    "-T",
    "--type",
    "room_type",
    type=click.Choice(["group", "workspace", "swarm", "onion"]),
    default="group",
    help="Multiuser room type",
)
@click.option(
    "-m", "--member", "members", multiple=True, help="Initial member Ed25519 pubkey"
)
@click.option(
    "-w", "--workspace", "workspace_id", default=None, help="Bound XET workspace ID"
)
@click.option("-t", "--topic", default="", help="Initial room topic")
@click.option(
    "-r", "--relay", "relay_urls", multiple=True, help="Room relay mailbox URL"
)
@click.option(
    "-O",
    "--host-onion-hub",
    is_flag=True,
    help="Self-host a Tor v3 .onion room hub via ControlPort",
)
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_create_cmd(
    name: str,
    room_type: str,
    members: tuple[str, ...],
    workspace_id: Optional[str],
    topic: str,
    relay_urls: tuple[str, ...],
    host_onion_hub: bool,
    as_json: bool,
) -> None:
    """Create a multiuser E2EE room with Sender Keys & RBAC."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_create",
            name=name,
            room_type=room_type,
            members=list(members) if members else None,
            workspace_id=workspace_id,
            topic=topic,
            relay_urls=list(relay_urls) if relay_urls else None,
            host_onion_hub=host_onion_hub,
        )

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=(
            f"[green]Created room[/green] {d.get('name')} ({d.get('room_id')})\n"
            f"Invite URI: {d.get('invite_uri')}"
        ),
    )


@msg_room_group.command("list")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_list_cmd(as_json: bool) -> None:
    """List multiuser and direct E2EE rooms."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.room_list")

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    rooms = (res.data or {}).get("rooms", [])
    if as_json:
        click.echo(json.dumps({"rooms": rooms}, indent=2))
        return
    table = Table(title="E2EE Chatrooms")
    table.add_column("Room ID", style="cyan")
    table.add_column("Name", style="bold")
    table.add_column("Type")
    table.add_column("Epoch")
    table.add_column("Members")
    table.add_column("Unread")
    for r in rooms:
        meta = r.get("metadata") or {}
        table.add_row(
            str(r.get("room_id", "")),
            str(r.get("name", "")),
            str(r.get("room_type", "")),
            str(meta.get("epoch", 0)),
            str(len(r.get("members", []))),
            str(r.get("unread_count", 0)),
        )
    console.print(table)


@msg_room_group.command("info")
@click.argument("room_id")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_info_cmd(room_id: str, as_json: bool) -> None:
    """Inspect room roster, roles, epoch, DAG frontier, and presence."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.room_info", room_id=room_id)

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=(
            f"[bold cyan]{d.get('name', room_id)}[/bold cyan] "
            f"(type={d.get('room_type')}, epoch={d.get('epoch')}, "
            f"members={len(d.get('members') or [])})"
        ),
    )


@msg_room_group.command("invite")
@click.argument("room_id")
@click.option(
    "-r",
    "--role",
    type=click.Choice(["admin", "moderator", "member", "readonly"]),
    default="member",
    help="Granted member role",
)
@click.option(
    "-x", "--ttl", "ttl_seconds", default=604800, type=int, help="Invite TTL (seconds)"
)
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_invite_cmd(room_id: str, role: str, ttl_seconds: int, as_json: bool) -> None:
    """Generate a signed ccbt-room:// invite URI for a multiuser room."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_invite", room_id=room_id, role=role, ttl_seconds=ttl_seconds
        )

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[bold green]Invite URI:[/bold green] {d.get('invite_uri')}",
    )


@msg_room_group.command("join")
@click.argument("invite_uri")
@click.option("-n", "--nickname", default="", help="Display nickname in room")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_join_cmd(invite_uri: str, nickname: str, as_json: bool) -> None:
    """Join a multiuser room via signed ccbt-room:// invite URI."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_join", invite_uri=invite_uri, nickname=nickname
        )

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[green]Joined room[/green] {d.get('name')} ({d.get('room_id')}) epoch={d.get('epoch')}",
    )


@msg_room_group.command("swarm-join")
@click.argument("swarm_id")
@click.option("-N", "--name", default="", help="Display room name")
@click.option(
    "-w",
    "--workspace",
    "workspace_id",
    default=None,
    help="XET workspace ID (custom magic bound)",
)
@click.option(
    "-i", "--info-hash", "info_hash_hex", default=None, help="Torrent info_hash hex"
)
@click.option("-n", "--nickname", default="", help="Display nickname")
@click.option("-r", "--relay", "relay_urls", multiple=True, help="Relay mailbox URL")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_swarm_join_cmd(
    swarm_id: str,
    name: str,
    workspace_id: Optional[str],
    info_hash_hex: Optional[str],
    nickname: str,
    relay_urls: tuple[str, ...],
    as_json: bool,
) -> None:
    """Join an encrypted swarm/workspace chatroom derived from torrent or XET swarm ID."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_join_swarm",
            swarm_id=swarm_id,
            name=name,
            workspace_id=workspace_id,
            info_hash_hex=info_hash_hex,
            nickname=nickname,
            relay_urls=list(relay_urls) if relay_urls else None,
        )

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[green]Joined swarm room[/green] {d.get('room_id')}",
    )


@msg_room_group.command("leave")
@click.argument("room_id")
@click.option(
    "-p", "--purge", "purge_local", is_flag=True, help="Delete local room record"
)
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_leave_cmd(room_id: str, purge_local: bool, as_json: bool) -> None:
    """Leave a multiuser room."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_leave", room_id=room_id, purge_local=purge_local
        )

    res = asyncio.run(_with_executor(_run))
    _emit_result(res, as_json=as_json, summary=f"[yellow]Left room[/yellow] {room_id}")


@msg_room_group.command("kick")
@click.argument("room_id")
@click.argument("public_key")
@click.option("-r", "--reason", default="", help="Moderation reason")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_kick_cmd(room_id: str, public_key: str, reason: str, as_json: bool) -> None:
    """Kick a member and rotate room epoch keys for post-compromise security."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_kick", room_id=room_id, target_pk=public_key, reason=reason
        )

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[yellow]Kicked[/yellow] {public_key[:16]}... (new epoch={d.get('epoch')})",
    )


@msg_room_group.command("ban")
@click.argument("room_id")
@click.argument("public_key")
@click.option("-r", "--reason", default="", help="Ban reason")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_ban_cmd(room_id: str, public_key: str, reason: str, as_json: bool) -> None:
    """Ban a member and rotate room epoch keys."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_ban", room_id=room_id, target_pk=public_key, reason=reason
        )

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[red]Banned[/red] {public_key[:16]}... (new epoch={d.get('epoch')})",
    )


@msg_room_group.command("role")
@click.argument("room_id")
@click.argument("public_key")
@click.argument(
    "new_role",
    type=click.Choice(["admin", "moderator", "member", "readonly"]),
)
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_role_cmd(room_id: str, public_key: str, new_role: str, as_json: bool) -> None:
    """Update a room member's RBAC role."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_set_role",
            room_id=room_id,
            target_pk=public_key,
            new_role=new_role,
        )

    res = asyncio.run(_with_executor(_run))
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[green]Updated role[/green] {public_key[:16]}... -> {new_role}",
    )


@msg_room_group.command("rotate-keys")
@click.argument("room_id")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_rotate_keys_cmd(room_id: str, as_json: bool) -> None:
    """Advance room epoch and redistribute fresh Sender Keys to active members."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.room_rotate_keys", room_id=room_id)

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[green]Rotated room keys[/green] {room_id} -> epoch {d.get('epoch')}",
    )


@msg_room_group.command("topic")
@click.argument("room_id")
@click.argument("topic")
@click.option("-N", "--name", default=None, help="Optional updated room name")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_topic_cmd(
    room_id: str, topic: str, name: Optional[str], as_json: bool
) -> None:
    """Update room topic or name."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.room_set_topic", room_id=room_id, topic=topic, name=name
        )

    res = asyncio.run(_with_executor(_run))
    _emit_result(
        res, as_json=as_json, summary=f"[green]Updated topic[/green] for {room_id}"
    )


@msg_room_group.command("sync")
@click.argument("room_id")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def room_sync_cmd(room_id: str, as_json: bool) -> None:
    """Sync blinded room relays and anti-entropy DAG frontier."""

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("msg.room_sync", room_id=room_id)

    res = asyncio.run(_with_executor(_run))
    d = res.data or {}
    _emit_result(
        res,
        as_json=as_json,
        summary=f"[green]Synced room[/green] {room_id} (heads={len(d.get('dag_heads') or [])})",
    )
