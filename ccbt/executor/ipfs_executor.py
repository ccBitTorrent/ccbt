"""IPFS command executor.

Handles all ``ipfs.*`` commands across both local and daemon session adapters:
status, enable, disable, add (files, directories, raw text/hex), get (with
optional output path & ``ipfs://`` URI support), pin, unpin, list_content,
stats, list_peers, connect_peer, disconnect_peer, find_providers,
add_gateway, and remove_gateway.
"""

from __future__ import annotations

from typing import Any, Optional

from ccbt.executor.base import CommandExecutor, CommandResult


class IPFSExecutor(CommandExecutor):
    """Executor for IPFS content-addressed storage and swarm commands."""

    COMMANDS: tuple[str, ...] = (
        "ipfs.status",
        "ipfs.enable",
        "ipfs.disable",
        "ipfs.add",
        "ipfs.get",
        "ipfs.pin",
        "ipfs.unpin",
        "ipfs.list_content",
        "ipfs.stats",
        "ipfs.list_peers",
        "ipfs.connect_peer",
        "ipfs.disconnect_peer",
        "ipfs.find_providers",
        "ipfs.add_gateway",
        "ipfs.remove_gateway",
    )

    async def execute(
        self,
        command: str,
        *args: Any,
        **kwargs: Any,
    ) -> CommandResult:
        """Execute an ``ipfs.*`` command."""
        if command == "ipfs.status":
            return await self._status()
        if command == "ipfs.enable":
            return await self._enable(**kwargs)
        if command == "ipfs.disable":
            return await self._disable()
        if command == "ipfs.add":
            return await self._add(*args, **kwargs)
        if command == "ipfs.get":
            return await self._get(*args, **kwargs)
        if command == "ipfs.pin":
            return await self._pin(*args, **kwargs)
        if command == "ipfs.unpin":
            return await self._unpin(*args, **kwargs)
        if command == "ipfs.list_content":
            return await self._list_content()
        if command == "ipfs.stats":
            return await self._stats(*args, **kwargs)
        if command == "ipfs.list_peers":
            return await self._list_peers()
        if command == "ipfs.connect_peer":
            return await self._connect_peer(*args, **kwargs)
        if command == "ipfs.disconnect_peer":
            return await self._disconnect_peer(*args, **kwargs)
        if command == "ipfs.find_providers":
            return await self._find_providers(*args, **kwargs)
        if command == "ipfs.add_gateway":
            return await self._manage_gateway("add", *args, **kwargs)
        if command == "ipfs.remove_gateway":
            return await self._manage_gateway("remove", *args, **kwargs)
        return CommandResult(
            success=False,
            error=f"Unknown IPFS command: {command}",
        )

    async def _status(self) -> CommandResult:
        try:
            data = await self.adapter.get_ipfs_status()
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(success=False, error=f"Failed to get IPFS status: {e}")

    async def _enable(self, probe_daemon: bool = True, **_kw: Any) -> CommandResult:
        try:
            data = await self.adapter.enable_ipfs(probe_daemon=bool(probe_daemon))
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(success=False, error=f"Failed to enable IPFS: {e}")

    async def _disable(self) -> CommandResult:
        try:
            data = await self.adapter.disable_ipfs()
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(success=False, error=f"Failed to disable IPFS: {e}")

    async def _add(
        self,
        path: Optional[str] = None,
        *,
        text: Optional[str] = None,
        data_hex: Optional[str] = None,
        pin: bool = False,
        **_kw: Any,
    ) -> CommandResult:
        if not path and text is None and data_hex is None:
            return CommandResult(
                success=False,
                error="ipfs.add requires path, text, or data_hex",
            )
        try:
            data = await self.adapter.ipfs_add(
                path=path,
                text=text,
                data_hex=data_hex,
                pin=bool(pin),
            )
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(
                success=False, error=f"Failed to add IPFS content: {e}"
            )

    async def _get(
        self,
        cid: Optional[str] = None,
        *,
        output_path: Optional[str] = None,
        output: Optional[str] = None,
        **_kw: Any,
    ) -> CommandResult:
        if not cid:
            return CommandResult(success=False, error="ipfs.get requires cid")
        resolved_out = output_path or output
        try:
            data = await self.adapter.ipfs_get(cid, output_path=resolved_out)
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(
                success=False, error=f"Failed to get IPFS content: {e}"
            )

    async def _pin(self, cid: Optional[str] = None, **_kw: Any) -> CommandResult:
        if not cid:
            return CommandResult(success=False, error="ipfs.pin requires cid")
        try:
            data = await self.adapter.ipfs_pin(cid)
            if not data.get("pinned", False):
                return CommandResult(
                    success=False,
                    error=data.get("error") or f"Failed to pin CID {cid}",
                )
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(success=False, error=f"Failed to pin CID {cid}: {e}")

    async def _unpin(self, cid: Optional[str] = None, **_kw: Any) -> CommandResult:
        if not cid:
            return CommandResult(success=False, error="ipfs.unpin requires cid")
        try:
            data = await self.adapter.ipfs_unpin(cid)
            if not data.get("unpinned", True):
                return CommandResult(
                    success=False,
                    error=data.get("error") or f"Failed to unpin CID {cid}",
                )
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(success=False, error=f"Failed to unpin CID {cid}: {e}")

    async def _list_content(self) -> CommandResult:
        try:
            items = await self.adapter.ipfs_list_content()
            return CommandResult(
                success=True, data={"content": items, "count": len(items)}
            )
        except Exception as e:
            return CommandResult(
                success=False, error=f"Failed to list IPFS content: {e}"
            )

    async def _stats(
        self,
        cid: Optional[str] = None,
        *,
        all_stats: bool = False,
        **_kw: Any,
    ) -> CommandResult:
        try:
            data = await self.adapter.ipfs_get_stats(
                cid=cid, all_stats=bool(all_stats or not cid)
            )
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(success=False, error=f"Failed to get IPFS stats: {e}")

    async def _list_peers(self) -> CommandResult:
        try:
            peers = await self.adapter.ipfs_list_peers()
            return CommandResult(
                success=True, data={"peers": peers, "count": len(peers)}
            )
        except Exception as e:
            return CommandResult(success=False, error=f"Failed to list IPFS peers: {e}")

    async def _connect_peer(
        self, multiaddr: Optional[str] = None, **_kw: Any
    ) -> CommandResult:
        if not multiaddr:
            return CommandResult(
                success=False, error="ipfs.connect_peer requires multiaddr"
            )
        try:
            data = await self.adapter.ipfs_connect_peer(multiaddr)
            if not data.get("connected", False):
                return CommandResult(
                    success=False,
                    error=data.get("error")
                    or f"Failed to connect to IPFS peer {multiaddr}",
                )
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(
                success=False, error=f"Failed to connect IPFS peer: {e}"
            )

    async def _disconnect_peer(
        self, peer_id: Optional[str] = None, **_kw: Any
    ) -> CommandResult:
        if not peer_id:
            return CommandResult(
                success=False, error="ipfs.disconnect_peer requires peer_id"
            )
        try:
            data = await self.adapter.ipfs_disconnect_peer(peer_id)
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(
                success=False, error=f"Failed to disconnect IPFS peer: {e}"
            )

    async def _find_providers(
        self, cid: Optional[str] = None, **_kw: Any
    ) -> CommandResult:
        if not cid:
            return CommandResult(
                success=False, error="ipfs.find_providers requires cid"
            )
        try:
            data = await self.adapter.ipfs_find_providers(cid)
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(
                success=False, error=f"Failed to find IPFS providers: {e}"
            )

    async def _manage_gateway(
        self,
        action: str,
        gateway_url: Optional[str] = None,
        **_kw: Any,
    ) -> CommandResult:
        if not gateway_url:
            return CommandResult(
                success=False,
                error=f"ipfs.{action}_gateway requires gateway_url",
            )
        try:
            data = await self.adapter.ipfs_manage_gateway(action, gateway_url)
            return CommandResult(success=True, data=data)
        except Exception as e:
            return CommandResult(
                success=False,
                error=f"Failed to {action} IPFS gateway: {e}",
            )
