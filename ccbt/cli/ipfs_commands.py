"""IPFS protocol CLI commands (status, enable, disable, add, get, pin, unpin, stats, peers, content).

Routes through ``UnifiedCommandExecutor`` (``ipfs.*``) so commands work
identically against both a running daemon (via IPC) and standalone local
sessions (embedded multiformats blockstore + HTTP gateways + Kubo RPC).
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Optional, Tuple

import click
from rich.console import Console
from rich.table import Table

from ccbt.i18n import _
from ccbt.protocols.base import ProtocolType

try:
    from ccbt.protocols.ipfs import IPFSProtocol
except ImportError:
    IPFSProtocol = None  # type: ignore[assignment, misc]

logger = logging.getLogger(__name__)


async def _get_ipfs_executor() -> Tuple[Any, Optional[Any]]:
    """Return ``(UnifiedCommandExecutor, temporary_local_session_to_stop)``."""
    from ccbt.cli.main import _ensure_local_session_safe, _get_executor
    from ccbt.executor.executor import UnifiedCommandExecutor
    from ccbt.executor.session_adapter import LocalSessionAdapter

    executor, _is_daemon = await _get_executor()
    if executor is not None:
        return executor, None

    session = await _ensure_local_session_safe(_force_local=True)
    adapter = LocalSessionAdapter(session)
    return UnifiedCommandExecutor(adapter), session


async def _execute_ipfs_cmd(command: str, **kwargs: Any) -> Any:
    """Execute an ``ipfs.*`` command against daemon or temporary local session."""
    executor, temp_session = await _get_ipfs_executor()
    try:
        return await executor.execute(command, **kwargs)
    finally:
        if temp_session is not None:
            await temp_session.stop()


async def _get_ipfs_protocol() -> Optional[Any]:
    """Legacy helper returning local ``IPFSProtocol`` instance when in-process."""
    if IPFSProtocol is None:
        return None
    from ccbt.cli.main import _get_executor
    from ccbt.executor.session_adapter import LocalSessionAdapter

    executor, is_daemon = await _get_executor()
    if is_daemon or executor is None:
        return None
    if isinstance(executor.adapter, LocalSessionAdapter):
        session = executor.adapter.session_manager
        protocol_manager = getattr(session, "protocol_manager", None)
        if protocol_manager:
            proto = protocol_manager.get_protocol(ProtocolType.IPFS)
            if isinstance(proto, IPFSProtocol):
                return proto
    return None


@click.command("ipfs-status")
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_status(json_output: bool) -> None:
    """Show IPFS runtime status, active mode, gateways, and counts."""
    console = Console()

    async def _run() -> None:
        result = await _execute_ipfs_cmd("ipfs.status")
        if not result.success:
            console.print(
                _("[red]Error getting IPFS status: {e}[/red]").format(e=result.error)
            )
            return
        data = result.data or {}
        if json_output:
            console.print(json.dumps(data, indent=2))
            return
        table = Table(title="IPFS Status")
        table.add_column("Field", style="cyan")
        table.add_column("Value", style="green")
        for key in (
            "enabled",
            "mode",
            "state",
            "daemon_connected",
            "local_fallback_active",
            "api_url",
            "peer_count",
            "content_count",
            "pinned_count",
            "total_bytes",
            "store_path",
        ):
            table.add_row(key, str(data.get(key, "N/A")))
        console.print(table)

    asyncio.run(_run())


@click.command("ipfs-enable")
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_enable(json_output: bool) -> None:
    """Enable IPFS protocol (probes Kubo daemon and activates local/gateway store)."""
    console = Console()

    async def _run() -> None:
        result = await _execute_ipfs_cmd("ipfs.enable", probe_daemon=True)
        if not result.success:
            console.print(
                _("[red]Error enabling IPFS: {e}[/red]").format(e=result.error)
            )
            return
        data = result.data or {}
        if json_output:
            console.print(json.dumps(data, indent=2))
        else:
            console.print(
                _("[green]IPFS enabled[/green] (mode: {mode})").format(
                    mode=data.get("mode", "active")
                )
            )

    asyncio.run(_run())


@click.command("ipfs-disable")
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_disable(json_output: bool) -> None:
    """Disable IPFS protocol runtime."""
    console = Console()

    async def _run() -> None:
        result = await _execute_ipfs_cmd("ipfs.disable")
        if not result.success:
            console.print(
                _("[red]Error disabling IPFS: {e}[/red]").format(e=result.error)
            )
            return
        if json_output:
            console.print(json.dumps(result.data or {}, indent=2))
        else:
            console.print(_("[yellow]IPFS disabled[/yellow]"))

    asyncio.run(_run())


@click.command("ipfs-add")
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "-i/--pin/--no-pin",
    "pin",
    default=False,
    help="Pin content after adding",
)
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_add(path: Path, pin: bool, json_output: bool) -> None:
    """Add file or directory to IPFS."""
    console = Console()

    async def _add() -> None:
        result = await _execute_ipfs_cmd("ipfs.add", path=str(path), pin=bool(pin))
        if not result.success:
            console.print(
                _("[red]Error adding content: {e}[/red]").format(e=result.error)
            )
            return
        data = result.data or {}
        cid = data.get("cid", "")
        if json_output:
            console.print(json.dumps(data))
        else:
            console.print(_("[green]Added to IPFS:[/green] {cid}").format(cid=cid))
            if data.get("pinned"):
                console.print(_("[green]Content pinned[/green]"))

    asyncio.run(_add())


@click.command("ipfs-get")
@click.argument("cid", type=str)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Output file or directory path",
)
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_get(cid: str, output: Optional[Path], json_output: bool) -> None:
    """Get content from IPFS by CID or ipfs:// URI."""
    console = Console()

    async def _get() -> None:
        result = await _execute_ipfs_cmd(
            "ipfs.get",
            cid=cid,
            output_path=str(output) if output is not None else None,
        )
        if not result.success:
            console.print(
                _("[red]Error getting content: {e}[/red]").format(e=result.error)
            )
            return
        data = result.data or {}
        if output is not None:
            if json_output:
                console.print(json.dumps(data))
            else:
                console.print(
                    _("[green]Content saved to:[/green] {output}").format(
                        output=data.get("saved_to", str(output))
                    )
                )
        elif json_output:
            console.print(
                json.dumps({"cid": data.get("cid", cid), "size": data.get("size", 0)})
            )
        else:
            console.print(str(data.get("preview", "")))

    asyncio.run(_get())


@click.command("ipfs-pin")
@click.argument("cid", type=str)
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_pin(cid: str, json_output: bool) -> None:
    """Pin content in IPFS."""
    console = Console()

    async def _pin() -> None:
        result = await _execute_ipfs_cmd("ipfs.pin", cid=cid)
        if not result.success:
            console.print(
                _("[red]Error pinning content: {e}[/red]").format(e=result.error)
            )
            return
        if json_output:
            console.print(json.dumps(result.data or {"cid": cid, "pinned": True}))
        else:
            console.print(_("[green]Pinned:[/green] {cid}").format(cid=cid))

    asyncio.run(_pin())


@click.command("ipfs-unpin")
@click.argument("cid", type=str)
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_unpin(cid: str, json_output: bool) -> None:
    """Unpin content in IPFS."""
    console = Console()

    async def _unpin() -> None:
        result = await _execute_ipfs_cmd("ipfs.unpin", cid=cid)
        if not result.success:
            console.print(
                _("[red]Error unpinning content: {e}[/red]").format(e=result.error)
            )
            return
        if json_output:
            console.print(json.dumps(result.data or {"cid": cid, "pinned": False}))
        else:
            console.print(_("[green]Unpinned:[/green] {cid}").format(cid=cid))

    asyncio.run(_unpin())


@click.command("ipfs-stats")
@click.argument("cid", type=str, required=False)
@click.option(
    "-a",
    "--all",
    "all_stats",
    is_flag=True,
    help="Show stats for all content",
)
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_stats(cid: Optional[str], all_stats: bool, json_output: bool) -> None:
    """Show IPFS content statistics."""
    console = Console()

    async def _stats() -> None:
        if not all_stats and not cid:
            console.print(_("[red]Specify CID or use --all[/red]"))
            return
        result = await _execute_ipfs_cmd(
            "ipfs.stats", cid=cid, all_stats=bool(all_stats)
        )
        if not result.success:
            console.print(
                _("[red]Error getting stats: {e}[/red]").format(e=result.error)
            )
            return
        payload = result.data or {}
        stats_obj = payload.get("stats", {})
        if all_stats:
            if json_output:
                console.print(json.dumps(stats_obj, indent=2))
            else:
                table = Table(title="IPFS Content Statistics")
                table.add_column("CID", style="cyan")
                table.add_column("Size", style="green")
                table.add_column("Pinned", style="yellow")
                for cid_key, stat in stats_obj.items():
                    table.add_row(
                        cid_key,
                        str(stat.get("size", 0)),
                        str(stat.get("pinned", False)),
                    )
                console.print(table)
        elif json_output:
            console.print(json.dumps(stats_obj, indent=2))
        else:
            table = Table(title=f"IPFS Stats: {cid}")
            table.add_column("Metric", style="cyan")
            table.add_column("Value", style="green")
            for key, value in stats_obj.items():
                table.add_row(key, str(value))
            console.print(table)

    asyncio.run(_stats())


@click.command("ipfs-peers")
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_peers(json_output: bool) -> None:
    """List connected IPFS peers."""
    console = Console()

    async def _peers() -> None:
        result = await _execute_ipfs_cmd("ipfs.list_peers")
        if not result.success:
            console.print(
                _("[red]Error getting peers: {e}[/red]").format(e=result.error)
            )
            return
        peers_list = (result.data or {}).get("peers", [])
        if json_output:
            console.print(json.dumps(peers_list, indent=2))
        else:
            table = Table(title="IPFS Peers")
            table.add_column("Peer ID", style="cyan")
            table.add_column("Multiaddr", style="green")
            table.add_column("Protocols", style="yellow")
            for peer in peers_list:
                table.add_row(
                    str(peer.get("peer_id", "N/A")),
                    str(peer.get("multiaddr", "N/A")),
                    ", ".join(peer.get("protocols", [])),
                )
            console.print(table)

    asyncio.run(_peers())


@click.command("ipfs-content")
@click.option("-j", "--json", "json_output", is_flag=True, help="Output as JSON")
def ipfs_content(json_output: bool) -> None:
    """List all IPFS content."""
    console = Console()

    async def _content() -> None:
        result = await _execute_ipfs_cmd("ipfs.list_content")
        if not result.success:
            console.print(
                _("[red]Error getting content: {e}[/red]").format(e=result.error)
            )
            return
        content_list = (result.data or {}).get("content", [])
        if json_output:
            console.print(json.dumps(content_list, indent=2))
        else:
            table = Table(title="IPFS Content")
            table.add_column("CID", style="cyan")
            table.add_column("Name", style="magenta")
            table.add_column("Size", style="green")
            table.add_column("Blocks", style="yellow")
            table.add_column("Pinned", style="blue")
            for cont in content_list:
                table.add_row(
                    str(cont.get("cid", "N/A")),
                    str(
                        cont.get("name", "") or ("dir" if cont.get("is_dir") else "raw")
                    ),
                    str(cont.get("size", 0)),
                    str(cont.get("blocks_count", cont.get("blocks", 0))),
                    "Yes" if cont.get("pinned") else "No",
                )
            console.print(table)

    asyncio.run(_content())


@click.group("ipfs")
def ipfs_group() -> None:
    """IPFS content-addressed storage & swarm commands."""


# Register both canonical short names (btbt ipfs add ...) and legacy ipfs-* names
ipfs_group.add_command(ipfs_status)
ipfs_group.add_command(ipfs_enable)
ipfs_group.add_command(ipfs_disable)
ipfs_group.add_command(ipfs_add)
ipfs_group.add_command(ipfs_get)
ipfs_group.add_command(ipfs_pin)
ipfs_group.add_command(ipfs_unpin)
ipfs_group.add_command(ipfs_stats)
ipfs_group.add_command(ipfs_peers)
ipfs_group.add_command(ipfs_content)

# Clean subcommand aliases under `btbt ipfs <subcmd>`
for _alias, _cmd in (
    ("status", ipfs_status),
    ("enable", ipfs_enable),
    ("disable", ipfs_disable),
    ("add", ipfs_add),
    ("get", ipfs_get),
    ("pin", ipfs_pin),
    ("unpin", ipfs_unpin),
    ("stats", ipfs_stats),
    ("peers", ipfs_peers),
    ("content", ipfs_content),
):
    ipfs_group.add_command(_cmd, name=_alias)
