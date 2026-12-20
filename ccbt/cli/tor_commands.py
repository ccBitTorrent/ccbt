"""CLI commands for Tor Hidden Services & Onion Routing (``btbt tor``)."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any, Optional

import click
from rich.console import Console

from ccbt.cli.msg_commands import _with_executor

if TYPE_CHECKING:
    from ccbt.executor.executor import UnifiedCommandExecutor


@click.group("tor")
def tor_group() -> None:
    """Tor Onion Routing, Stream Isolation, Leak Guard & v3 Hidden Services."""


@tor_group.command("status")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def tor_status_cmd(as_json: bool) -> None:
    """Inspect Tor routing mode, leak-guard rules, and hidden services."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("tor.status")

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    data = res.data or {}
    if as_json:
        click.echo(json.dumps(data, indent=2))
        return
    guard = data.get("guard") or data
    console.print(
        f"[bold cyan]Tor Enabled:[/bold cyan] {guard.get('enabled')} "
        f"| [bold]Privacy Mode:[/bold] {guard.get('privacy_mode')}"
    )
    socks_ep = (
        data.get("socks_endpoint")
        or f"{data.get('socks_host')}:{data.get('socks_port')}"
    )
    console.print(
        f"SOCKS5h Endpoint:   {socks_ep} "
        f"(Isolation Gen #{data.get('isolation_generation', 0)})"
    )
    console.print(f"Primary .onion:     {data.get('primary_onion_host') or 'none'}")
    console.print(
        f"Allowed Clearnet:   UDP={guard.get('allow_udp_trackers')} | "
        f"DHT={guard.get('allow_dht')} | uTP={guard.get('allow_utp')}"
    )


@tor_group.command("enable")
@click.option(
    "-m",
    "--mode",
    "privacy_mode",
    type=click.Choice(["tor_strict", "tor_onion_only", "tor_hybrid"]),
    default="tor_strict",
    help="Tor privacy & leak-prevention mode",
)
@click.option("-s", "--socks-host", default="127.0.0.1", help="Tor SOCKS5h host")
@click.option("-p", "--socks-port", default=9050, type=int, help="Tor SOCKS5h port")
@click.option(
    "-c", "--control", "control_enabled", is_flag=True, help="Enable ControlPort"
)
@click.option("-H", "--control-host", default="127.0.0.1", help="Tor ControlPort host")
@click.option(
    "-C", "--control-port", default=9051, type=int, help="Tor ControlPort port"
)
@click.option(
    "--pass", "control_password", default=None, help="Tor ControlPort password"
)
@click.option(
    "-O",
    "--onion-seeding",
    "enable_onion_seeding",
    is_flag=True,
    help="Provision v3 .onion seeding service via ControlPort",
)
@click.option(
    "-i",
    "--isolation",
    "stream_isolation",
    type=click.Choice(["per_swarm", "per_subsystem", "single_circuit"]),
    default="per_swarm",
    help="Tor IsolateSOCKSAuth circuit isolation policy",
)
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def tor_enable_cmd(
    privacy_mode: str,
    socks_host: str,
    socks_port: int,
    control_enabled: bool,
    control_host: str,
    control_port: int,
    control_password: Optional[str],
    enable_onion_seeding: bool,
    stream_isolation: str,
    as_json: bool,
) -> None:
    """Enable Tor routing and enforce leak-prevention guards."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "tor.configure",
            enabled=True,
            privacy_mode=privacy_mode,
            socks_host=socks_host,
            socks_port=socks_port,
            control_enabled=control_enabled or enable_onion_seeding,
            control_host=control_host,
            control_port=control_port,
            control_password=control_password,
            enable_onion_seeding=enable_onion_seeding,
            stream_isolation=stream_isolation,
        )

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    if as_json:
        click.echo(json.dumps(res.data or {}, indent=2))
    else:
        console.print(
            f"[green]Tor enabled[/green] mode={privacy_mode} socks={socks_host}:{socks_port}"
        )


@tor_group.command("disable")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def tor_disable_cmd(as_json: bool) -> None:
    """Disable Tor routing and restore clearnet defaults."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("tor.configure", enabled=False, privacy_mode="disabled")

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    if as_json:
        click.echo(json.dumps(res.data or {}, indent=2))
    else:
        console.print("[yellow]Tor routing disabled[/yellow]")


@tor_group.command("newnym")
@click.option("-f", "--force", is_flag=True, help="Bypass 10s NEWNYM cooldown")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def tor_newnym_cmd(force: bool, as_json: bool) -> None:
    """Rotate SOCKS5 circuit isolation credentials and signal Tor NEWNYM."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("tor.newnym", force=force)

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    data = res.data or {}
    if as_json:
        click.echo(json.dumps(data, indent=2))
    else:
        console.print(
            f"[green]Rotated Tor circuits[/green] (generation #{data.get('isolation_generation')})"
        )


@tor_group.command("onion-add")
@click.argument("local_port", type=int)
@click.option("-v", "--virtual-port", default=None, type=int, help="Public .onion port")
@click.option("-P", "--purpose", default="bittorrent", help="Service label")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def tor_onion_add_cmd(
    local_port: int,
    virtual_port: Optional[int],
    purpose: str,
    as_json: bool,
) -> None:
    """Provision an Ed25519 v3 Hidden Service forwarding to 127.0.0.1:LOCAL_PORT."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute(
            "tor.add_onion",
            local_port=local_port,
            virtual_port=virtual_port or local_port,
            purpose=purpose,
        )

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    d = res.data or {}
    if as_json:
        click.echo(json.dumps(d, indent=2))
    else:
        console.print(
            f"[bold green]Onion Service:[/bold green] {d.get('onion_host')}:{d.get('virtual_port')} "
            f"-> 127.0.0.1:{d.get('local_port')}"
        )


@tor_group.command("onion-del")
@click.argument("service_id")
@click.option("-j", "--json", "as_json", is_flag=True, help="Output JSON")
def tor_onion_del_cmd(service_id: str, as_json: bool) -> None:
    """Tear down an active Tor v3 Hidden Service."""
    console = Console()

    async def _run(ex: UnifiedCommandExecutor) -> Any:
        return await ex.execute("tor.remove_onion", service_id=service_id)

    res = asyncio.run(_with_executor(_run))
    if not res.success:
        console.print(f"[red]Error:[/red] {res.error}")
        raise SystemExit(1)
    if as_json:
        click.echo(json.dumps(res.data or {}, indent=2))
    else:
        console.print(f"[yellow]Removed onion service[/yellow] {service_id}")
