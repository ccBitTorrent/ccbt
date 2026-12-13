"""Bridge between XET shared folders/files and E2EE P2P Messenger rooms."""

from __future__ import annotations

import base64
import difflib
import time
from pathlib import Path  # noqa: TC003
from typing import TYPE_CHECKING, Any, Optional

from ccbt.core.tonic import TonicFile
from ccbt.models import XetFileMetadata
from ccbt.storage.xet_chunking import GearhashChunker
from ccbt.storage.xet_hashing import XetHasher
from ccbt.storage.xet_magic import XetMagicProfile, get_xet_magic_registry
from ccbt.storage.xet_shard import FileInfo, FileTerm, XetShard

if TYPE_CHECKING:
    from ccbt.messenger.service import P2PMessengerService


class LiveWorkspaceBridge:
    """Produces and consumes signed E2EE live file updates & XET workspace invites."""

    MAX_DIFF_PREVIEW_BYTES = 65536
    MAX_DIFF_LINES = 40

    def __init__(self, messenger: P2PMessengerService) -> None:
        """Initialize LiveWorkspaceBridge."""
        self.messenger = messenger
        # (workspace_id, rel_path) -> (file_hash_hex, cached_text_if_small)
        self._snapshots: dict[tuple[str, str], tuple[str, Optional[str]]] = {}

    def build_live_file_update_payload(
        self,
        *,
        workspace_id: str,
        folder_root: Path,
        relative_path: str,
        change_type: str = "modified",
        magic_profile: Optional[XetMagicProfile] = None,
    ) -> dict[str, Any]:
        """Compute XET Merkle hash, footerless shard delta, and text diff for a changed file."""
        registry = get_xet_magic_registry()
        profile = magic_profile or registry.resolve(workspace_id)
        norm_rel = relative_path.replace("\\", "/").lstrip("/")
        full_path = (folder_root / norm_rel).resolve()

        prev_hash, prev_text = self._snapshots.get((workspace_id, norm_rel), ("", None))

        if change_type == "deleted" or not full_path.exists():
            self._snapshots.pop((workspace_id, norm_rel), None)
            return {
                "type": "xet.live_update",
                "workspace_id": workspace_id,
                "folder_name": folder_root.name,
                "relative_path": norm_rel,
                "change_type": "deleted",
                "old_file_hash": prev_hash,
                "new_file_hash": "",
                "file_size": 0,
                "chunk_count": 0,
                "diff_preview": f"--- a/{norm_rel}\n+++ /dev/null\n@@ file deleted @@",
                "shard_delta_hex": "",
                "magic_profile_id": profile.profile_id,
                "ts": time.time(),
            }

        raw = full_path.read_bytes()
        chunker = GearhashChunker(magic_profile=profile)
        chunks = chunker.chunk_buffer(raw) if raw else []
        chunk_pairs = [
            (XetHasher.compute_chunk_hash(c, magic_profile=profile), len(c))
            for c in chunks
        ]
        new_file_hash_bytes = XetHasher.compute_file_hash(
            chunk_pairs, magic_profile=profile
        )
        new_hash_hex = new_file_hash_bytes.hex()

        # Build compact footerless MDB shard delta with this file's reconstruction info
        shard = XetShard()
        if chunk_pairs:
            xorb_hash = XetHasher.compute_xorb_hash(chunk_pairs, magic_profile=profile)
            range_ver = XetHasher.compute_range_hash(
                [h for h, _ in chunk_pairs], magic_profile=profile
            )
            shard.add_file_info(
                FileInfo(
                    file_hash=new_file_hash_bytes,
                    terms=[
                        FileTerm(
                            xorb_hash=xorb_hash,
                            cas_flags=0,
                            unpacked_length=len(raw),
                            chunk_index_start=0,
                            chunk_index_end=len(chunk_pairs),
                        )
                    ],
                    verification=[range_ver],
                )
            )
        shard_delta = shard.serialize(include_footer=False, magic_profile=profile)

        # Optional human-readable unified diff preview for small UTF-8 text files
        diff_preview = ""
        current_text: Optional[str] = None
        if len(raw) <= self.MAX_DIFF_PREVIEW_BYTES:
            try:
                current_text = raw.decode("utf-8")
                old_lines = (prev_text or "").splitlines(keepends=True)
                new_lines = current_text.splitlines(keepends=True)
                diff_lines = list(
                    difflib.unified_diff(
                        old_lines,
                        new_lines,
                        fromfile=f"a/{norm_rel}",
                        tofile=f"b/{norm_rel}",
                        n=2,
                    )
                )
                diff_preview = "".join(diff_lines[: self.MAX_DIFF_LINES])
            except UnicodeDecodeError:
                current_text = None

        actual_change = (
            change_type if change_type != "modified" or prev_hash else "created"
        )
        self._snapshots[(workspace_id, norm_rel)] = (new_hash_hex, current_text)

        return {
            "type": "xet.live_update",
            "workspace_id": workspace_id,
            "folder_name": folder_root.name,
            "relative_path": norm_rel,
            "change_type": actual_change,
            "old_file_hash": prev_hash,
            "new_file_hash": new_hash_hex,
            "file_size": len(raw),
            "chunk_count": len(chunk_pairs),
            "chunk_hashes": [h.hex() for h, _ in chunk_pairs],
            "diff_preview": diff_preview,
            "shard_delta_hex": shard_delta.hex(),
            "magic_profile_id": profile.profile_id,
            "is_hf_compatible": profile.is_hf_compatible,
            "ts": time.time(),
        }

    def build_workspace_invite_payload(
        self,
        *,
        folder_path: Path,
        room_id: str,
        sync_mode: str = "best_effort",
        include_magic_seed: bool = True,
    ) -> dict[str, Any]:
        """Create an E2EE XET workspace invite embedding `.tonic` + optional custom magic seed."""
        resolved = folder_path.expanduser().resolve()
        if not resolved.exists() or not resolved.is_dir():
            msg = f"Workspace folder does not exist: {resolved}"
            raise ValueError(msg)

        registry = get_xet_magic_registry()
        # Use current default profile initially to build .tonic and workspace_id
        initial_profile = registry.get_default()
        chunker = GearhashChunker(magic_profile=initial_profile)
        file_entries: list[XetFileMetadata] = []
        all_xorb_hashes: list[bytes] = []

        for item in sorted(resolved.rglob("*")):
            if not item.is_file():
                continue
            rel = str(item.relative_to(resolved)).replace("\\", "/")
            data = item.read_bytes()
            chunks = chunker.chunk_buffer(data) if data else []
            pairs = [
                (XetHasher.compute_chunk_hash(c, magic_profile=initial_profile), len(c))
                for c in chunks
            ]
            fhash = XetHasher.compute_file_hash(pairs, magic_profile=initial_profile)
            if pairs:
                xhash = XetHasher.compute_xorb_hash(
                    pairs, magic_profile=initial_profile
                )
                all_xorb_hashes.append(xhash)
            file_entries.append(
                XetFileMetadata(
                    file_path=rel,
                    file_hash=fhash,
                    total_size=len(data),
                    chunk_hashes=[h for h, _sz in pairs],
                    xorb_refs=list(all_xorb_hashes[-1:]),
                )
            )

        tonic = TonicFile()
        tonic_bytes = tonic.create(
            folder_name=resolved.name,
            xet_metadata=self._build_tonic_metadata(file_entries, all_xorb_hashes),
            sync_mode=sync_mode,
            magic_profile=initial_profile,
        )
        parsed_tonic = tonic.parse_bytes(tonic_bytes)
        workspace_id = tonic.get_info_hash(parsed_tonic).hex()

        # Bind current default custom magic (if any) to this workspace for peer invites
        seed_payload = registry.export_workspace_seed(workspace_id)
        if seed_payload is None and not initial_profile.is_hf_compatible:
            seed_payload = registry.export_workspace_seed("__default__")
        if seed_payload is not None:
            registry.set_workspace_magic(
                workspace_id,
                seed_payload.get("seed_hex"),
                mode=str(seed_payload.get("mode", initial_profile.mode)),
            )
            seed_payload = registry.export_workspace_seed(workspace_id)

        if (
            include_magic_seed
            and seed_payload is None
            and not initial_profile.is_hf_compatible
        ):
            seed_payload = {
                "mode": initial_profile.mode,
                "profile_id": initial_profile.profile_id,
            }
        if not include_magic_seed:
            seed_payload = None

        return {
            "type": "xet.workspace_invite",
            "workspace_id": workspace_id,
            "folder_name": resolved.name,
            "room_id": room_id,
            "sync_mode": sync_mode,
            "file_count": len(file_entries),
            "tonic_b64": base64.b64encode(tonic_bytes).decode("ascii"),
            "magic_profile_id": initial_profile.profile_id,
            "is_hf_compatible": initial_profile.is_hf_compatible,
            "magic_seed": seed_payload,
            "ts": time.time(),
        }

    @staticmethod
    def _build_tonic_metadata(
        files: list[XetFileMetadata], xorb_hashes: list[bytes]
    ) -> Any:
        from ccbt.models import XetTorrentMetadata

        seen_chunks: list[bytes] = []
        for f in files:
            for ch in f.chunk_hashes:
                if ch not in seen_chunks:
                    seen_chunks.append(ch)
        return XetTorrentMetadata(
            chunk_hashes=seen_chunks,
            file_metadata=files,
            piece_metadata=[],
            xorb_hashes=xorb_hashes,
        )

    @staticmethod
    def apply_workspace_invite_magic(invite_payload: dict[str, Any]) -> dict[str, Any]:
        """Bind any custom XET magic seed delivered inside an E2EE workspace invite."""
        ws_id = str(invite_payload.get("workspace_id", ""))
        seed = invite_payload.get("magic_seed")
        registry = get_xet_magic_registry()
        if (
            ws_id
            and isinstance(seed, dict)
            and (seed.get("seed_hex") or seed.get("custom_magic"))
        ):
            profile = registry.import_workspace_seed(ws_id, seed)
            return profile.to_public_dict()
        return registry.resolve(ws_id).to_public_dict()
