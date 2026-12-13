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
@click.argument("text")
def msg_send(recipient: Optional[str], room_id: Optional[str], text: str) -> None:
    """Send an end-to-end encrypted message."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "msg.send", text=text, recipient=recipient, room_id=room_id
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
