"""Command executor for Tor Hidden Services & Onion Routing (`tor.*`)."""

from __future__ import annotations

from typing import Any

from ccbt.executor.base import CommandExecutor, CommandResult


class TorExecutor(CommandExecutor):
    """Routes ``tor.*`` commands to the active ``SessionAdapter``."""

    async def execute(
        self,
        command: str,
        *args: Any,
        **kwargs: Any,
    ) -> CommandResult:
        """Execute a ``tor.*`` command."""
        try:
            if command == "tor.status":
                return CommandResult(
                    success=True,
                    data=await self.adapter.tor_get_status(),
                )
            if command == "tor.configure":
                return CommandResult(
                    success=True,
                    data=await self.adapter.tor_configure(**kwargs),
                )
            if command in ("tor.newnym", "tor.rotate_circuits"):
                force = bool(kwargs.get("force", False))
                return CommandResult(
                    success=True,
                    data=await self.adapter.tor_rotate_circuits(force=force),
                )
            if command == "tor.add_onion":
                local_port = int(args[0] if args else kwargs.get("local_port", 0))
                virtual_port = int(kwargs.get("virtual_port", local_port or 6881))
                purpose = str(kwargs.get("purpose", "bittorrent"))
                private_key_blob = kwargs.get("private_key_blob")
                return CommandResult(
                    success=True,
                    data=await self.adapter.tor_add_onion_service(
                        local_port=local_port,
                        virtual_port=virtual_port,
                        purpose=purpose,
                        private_key_blob=private_key_blob,
                    ),
                )
            if command == "tor.remove_onion":
                service_id = str(
                    args[0] if args else kwargs.get("service_id", "")
                ).strip()
                return CommandResult(
                    success=True,
                    data=await self.adapter.tor_remove_onion_service(
                        service_id=service_id
                    ),
                )
            return CommandResult(success=False, error=f"Unknown Tor command: {command}")
        except Exception as exc:
            return CommandResult(success=False, error=str(exc))
