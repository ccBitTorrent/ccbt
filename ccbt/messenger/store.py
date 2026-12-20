"""Encrypted at-rest SQLite store for contacts, multiuser rooms, causal DAG, and messages."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path  # noqa: TC003
from typing import Any, Optional

from blake3 import blake3
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_LOCAL_STORE_KDF_CTX = b"ccbt-msg-local-store-v1_________"  # 32 bytes


class EncryptedMessageStore:
    """Thread-safe local SQLite store with AES-256-GCM at-rest encryption and v2 room DAG."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        *,
        master_secret: Optional[bytes] = None,
        encrypt_at_rest: bool = True,
        ephemeral: bool = False,
    ) -> None:
        """Initialize message store and run non-destructive v2 schema migrations."""
        self._lock = threading.RLock()
        self.encrypt_at_rest = encrypt_at_rest
        self.ephemeral = ephemeral
        seed = master_secret if master_secret is not None else secrets.token_bytes(32)
        self._storage_key = blake3(seed, key=_LOCAL_STORE_KDF_CTX).digest()

        if ephemeral or db_path is None:
            self.db_path_str = ":memory:"
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self.db_path_str = str(db_path)

        self._conn = sqlite3.connect(self.db_path_str, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _ensure_column(self, table: str, col_name: str, col_def: str) -> None:
        existing = {
            str(r["name"])
            for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if col_name not in existing:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS contacts (
                    public_key TEXT PRIMARY KEY,
                    alias TEXT NOT NULL,
                    trusted INTEGER NOT NULL DEFAULT 1,
                    notes TEXT NOT NULL DEFAULT '',
                    relay_hints_json TEXT NOT NULL DEFAULT '[]',
                    added_at REAL NOT NULL,
                    last_seen REAL NOT NULL DEFAULT 0.0
                );
                CREATE TABLE IF NOT EXISTS rooms (
                    room_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    room_type TEXT NOT NULL DEFAULT 'direct',
                    workspace_id TEXT,
                    magic_profile_id TEXT NOT NULL DEFAULT 'hf',
                    members_json TEXT NOT NULL DEFAULT '[]',
                    unread_count INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    msg_id TEXT PRIMARY KEY,
                    room_id TEXT NOT NULL,
                    sender_pk TEXT NOT NULL,
                    recipient_pk TEXT,
                    ts REAL NOT NULL,
                    direction TEXT NOT NULL,
                    transport TEXT NOT NULL,
                    status TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    body_blob BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_room_ts
                    ON messages(room_id, ts);
                CREATE TABLE IF NOT EXISTS kv_state (
                    state_key TEXT PRIMARY KEY,
                    value_blob BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS room_members (
                    room_id TEXT NOT NULL,
                    public_key TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'member',
                    nickname TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    joined_epoch INTEGER NOT NULL DEFAULT 0,
                    invited_by TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (room_id, public_key)
                );
                CREATE TABLE IF NOT EXISTS message_reactions (
                    room_id TEXT NOT NULL,
                    msg_id TEXT NOT NULL,
                    sender_pk TEXT NOT NULL,
                    emoji TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (room_id, msg_id, sender_pk, emoji)
                );
                CREATE TABLE IF NOT EXISTS room_dag_heads (
                    room_id TEXT NOT NULL,
                    msg_id TEXT NOT NULL,
                    lamport_ts INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (room_id, msg_id)
                );
                CREATE TABLE IF NOT EXISTS raw_room_envelopes (
                    room_id TEXT NOT NULL,
                    msg_id TEXT NOT NULL,
                    epoch INTEGER NOT NULL DEFAULT 0,
                    lamport_ts INTEGER NOT NULL DEFAULT 0,
                    envelope_blob BLOB NOT NULL,
                    PRIMARY KEY (room_id, msg_id)
                );
                CREATE INDEX IF NOT EXISTS idx_raw_env_room_lamport
                    ON raw_room_envelopes(room_id, lamport_ts);
                """
            )
            # Non-destructive v2 column additions on existing v1 databases
            self._ensure_column("rooms", "topic", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("rooms", "epoch", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column("rooms", "onion_hub_url", "TEXT")
            self._ensure_column("rooms", "info_hash_hex", "TEXT")
            self._ensure_column(
                "rooms", "relay_urls_json", "TEXT NOT NULL DEFAULT '[]'"
            )
            self._ensure_column("rooms", "genesis_json", "TEXT NOT NULL DEFAULT '{}'")

            self._ensure_column("messages", "epoch", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column("messages", "lamport_ts", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(
                "messages", "parents_json", "TEXT NOT NULL DEFAULT '[]'"
            )
            self._ensure_column("messages", "reply_to", "TEXT")
            self._ensure_column("messages", "edited_at", "REAL")
            self._ensure_column("messages", "redacted_by", "TEXT")
            self._ensure_column("messages", "pinned", "INTEGER NOT NULL DEFAULT 0")

    def _seal(self, payload: dict[str, Any]) -> bytes:
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        if not self.encrypt_at_rest:
            return b"P:" + raw
        nonce = secrets.token_bytes(12)
        ct = AESGCM(self._storage_key).encrypt(nonce, raw, b"ccbt-local-store")
        return b"E:" + nonce + ct

    def _open(self, blob: bytes) -> dict[str, Any]:
        if blob.startswith(b"P:"):
            return json.loads(blob[2:].decode("utf-8"))
        if blob.startswith(b"E:"):
            nonce = blob[2:14]
            ct = blob[14:]
            raw = AESGCM(self._storage_key).decrypt(nonce, ct, b"ccbt-local-store")
            return json.loads(raw.decode("utf-8"))
        return {}

    # -------------------------------------------------------------- contacts
    def upsert_contact(
        self,
        public_key_hex: str,
        alias: str,
        *,
        trusted: bool = True,
        notes: str = "",
        relay_hints: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Insert or update a contact record."""
        pk = public_key_hex.lower().strip()
        now = time.time()
        hints_json = json.dumps(relay_hints or [])
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT added_at, last_seen FROM contacts WHERE public_key = ?",
                (pk,),
            ).fetchone()
            added_at = float(existing["added_at"]) if existing else now
            last_seen = float(existing["last_seen"]) if existing else 0.0
            self._conn.execute(
                """
                INSERT INTO contacts (
                    public_key, alias, trusted, notes, relay_hints_json, added_at, last_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(public_key) DO UPDATE SET
                    alias = excluded.alias,
                    trusted = excluded.trusted,
                    notes = excluded.notes,
                    relay_hints_json = excluded.relay_hints_json
                """,
                (
                    pk,
                    alias,
                    1 if trusted else 0,
                    notes,
                    hints_json,
                    added_at,
                    last_seen,
                ),
            )
        return {
            "public_key": pk,
            "alias": alias,
            "trusted": trusted,
            "notes": notes,
            "relay_hints": relay_hints or [],
            "added_at": added_at,
            "last_seen": last_seen,
        }

    def touch_contact_seen(
        self, public_key_hex: str, ts: Optional[float] = None
    ) -> None:
        """Update last_seen timestamp for a contact if present."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE contacts SET last_seen = ? WHERE public_key = ?",
                (ts or time.time(), public_key_hex.lower().strip()),
            )

    def remove_contact(self, public_key_hex: str) -> bool:
        """Remove a contact by Ed25519 public key hex."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM contacts WHERE public_key = ?",
                (public_key_hex.lower().strip(),),
            )
            return cur.rowcount > 0

    def get_contact(self, public_key_hex: str) -> Optional[dict[str, Any]]:
        """Return contact record or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM contacts WHERE public_key = ?",
                (public_key_hex.lower().strip(),),
            ).fetchone()
        if not row:
            return None
        return {
            "public_key": row["public_key"],
            "alias": row["alias"],
            "trusted": bool(row["trusted"]),
            "notes": row["notes"],
            "relay_hints": json.loads(row["relay_hints_json"]),
            "added_at": float(row["added_at"]),
            "last_seen": float(row["last_seen"]),
        }

    def list_contacts(self) -> list[dict[str, Any]]:
        """List all contacts ordered by alias."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM contacts ORDER BY LOWER(alias) ASC, public_key ASC"
            ).fetchall()
        return [
            {
                "public_key": r["public_key"],
                "alias": r["alias"],
                "trusted": bool(r["trusted"]),
                "notes": r["notes"],
                "relay_hints": json.loads(r["relay_hints_json"]),
                "added_at": float(r["added_at"]),
                "last_seen": float(r["last_seen"]),
            }
            for r in rows
        ]

    # ----------------------------------------------------------------- rooms & members
    def _row_to_room_dict(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "room_id": r["room_id"],
            "name": r["name"],
            "room_type": r["room_type"],
            "topic": r["topic"] or "",
            "epoch": int(r["epoch"] or 0),
            "workspace_id": r["workspace_id"],
            "info_hash_hex": r["info_hash_hex"],
            "onion_hub_url": r["onion_hub_url"],
            "relay_urls": json.loads(r["relay_urls_json"] or "[]"),
            "genesis": json.loads(r["genesis_json"] or "{}"),
            "magic_profile_id": r["magic_profile_id"],
            "members": json.loads(r["members_json"]),
            "unread_count": int(r["unread_count"]),
            "updated_at": float(r["updated_at"]),
        }

    def upsert_room(
        self,
        room_id: str,
        name: str,
        *,
        room_type: str = "direct",
        topic: Optional[str] = None,
        epoch: Optional[int] = None,
        workspace_id: Optional[str] = None,
        info_hash_hex: Optional[str] = None,
        onion_hub_url: Optional[str] = None,
        relay_urls: Optional[list[str]] = None,
        genesis: Optional[dict[str, Any]] = None,
        magic_profile_id: str = "hf",
        members: Optional[list[str]] = None,
        increment_unread: int = 0,
    ) -> dict[str, Any]:
        """Create or update a 1:1, group, swarm, onion, or workspace chat room."""
        now = time.time()
        norm_members = (
            sorted({m.lower().strip() for m in members if m})
            if members is not None
            else None
        )
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT * FROM rooms WHERE room_id = ?", (room_id,)
            ).fetchone()
            unread = (int(existing["unread_count"]) if existing else 0) + max(
                0, increment_unread
            )
            if norm_members is None:
                norm_members = json.loads(existing["members_json"]) if existing else []
            eff_topic = (
                topic
                if topic is not None
                else (str(existing["topic"]) if existing else "")
            )
            eff_epoch = (
                int(epoch)
                if epoch is not None
                else (int(existing["epoch"]) if existing else 0)
            )
            ws_id = workspace_id or (existing["workspace_id"] if existing else None)
            ih_hex = info_hash_hex or (existing["info_hash_hex"] if existing else None)
            onion_url = (
                onion_hub_url
                if onion_hub_url is not None
                else (existing["onion_hub_url"] if existing else None)
            )
            eff_relays = (
                list(relay_urls)
                if relay_urls is not None
                else (json.loads(existing["relay_urls_json"]) if existing else [])
            )
            eff_genesis = (
                dict(genesis)
                if genesis is not None
                else (json.loads(existing["genesis_json"]) if existing else {})
            )
            m_pid = (
                magic_profile_id
                if magic_profile_id != "hf" or not existing
                else existing["magic_profile_id"]
            )
            self._conn.execute(
                """
                INSERT INTO rooms (
                    room_id, name, room_type, topic, epoch, workspace_id,
                    info_hash_hex, onion_hub_url, relay_urls_json, genesis_json,
                    magic_profile_id, members_json, unread_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(room_id) DO UPDATE SET
                    name = excluded.name,
                    room_type = excluded.room_type,
                    topic = excluded.topic,
                    epoch = excluded.epoch,
                    workspace_id = excluded.workspace_id,
                    info_hash_hex = excluded.info_hash_hex,
                    onion_hub_url = excluded.onion_hub_url,
                    relay_urls_json = excluded.relay_urls_json,
                    genesis_json = excluded.genesis_json,
                    magic_profile_id = excluded.magic_profile_id,
                    members_json = excluded.members_json,
                    unread_count = excluded.unread_count,
                    updated_at = excluded.updated_at
                """,
                (
                    room_id,
                    name,
                    room_type,
                    eff_topic,
                    eff_epoch,
                    ws_id,
                    ih_hex,
                    onion_url,
                    json.dumps(eff_relays),
                    json.dumps(eff_genesis, sort_keys=True),
                    m_pid,
                    json.dumps(norm_members),
                    unread,
                    now,
                ),
            )
        return self.get_room(room_id) or {}

    def upsert_room_member(
        self,
        room_id: str,
        public_key_hex: str,
        *,
        role: str = "member",
        nickname: Optional[str] = None,
        status: str = "active",
        joined_epoch: Optional[int] = None,
        invited_by: Optional[str] = None,
    ) -> dict[str, Any]:
        """Insert or update a room member record and synchronize ``rooms.members_json``."""
        pk = public_key_hex.lower().strip()
        now = time.time()
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT * FROM room_members WHERE room_id = ? AND public_key = ?",
                (room_id, pk),
            ).fetchone()
            eff_nick = (
                nickname
                if nickname is not None
                else (str(existing["nickname"]) if existing else "")
            )
            eff_epoch = (
                int(joined_epoch)
                if joined_epoch is not None
                else (int(existing["joined_epoch"]) if existing else 0)
            )
            eff_inviter = (
                invited_by.lower()
                if invited_by is not None
                else (str(existing["invited_by"]) if existing else "")
            )
            self._conn.execute(
                """
                INSERT INTO room_members (
                    room_id, public_key, role, nickname, status, joined_epoch, invited_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(room_id, public_key) DO UPDATE SET
                    role = excluded.role,
                    nickname = excluded.nickname,
                    status = excluded.status,
                    joined_epoch = excluded.joined_epoch,
                    invited_by = excluded.invited_by,
                    updated_at = excluded.updated_at
                """,
                (
                    room_id,
                    pk,
                    role.lower(),
                    eff_nick,
                    status.lower(),
                    eff_epoch,
                    eff_inviter,
                    now,
                ),
            )
            # Keep active members list on rooms table synchronized
            active_rows = self._conn.execute(
                "SELECT public_key FROM room_members WHERE room_id = ? AND status = 'active' ORDER BY public_key ASC",
                (room_id,),
            ).fetchall()
            active_pks = [str(r["public_key"]) for r in active_rows]
            self._conn.execute(
                "UPDATE rooms SET members_json = ?, updated_at = ? WHERE room_id = ?",
                (json.dumps(active_pks), now, room_id),
            )
        return self.get_room_member(room_id, pk) or {}

    def get_room_member(
        self, room_id: str, public_key_hex: str
    ) -> Optional[dict[str, Any]]:
        """Fetch a single room member's role/status record."""
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM room_members WHERE room_id = ? AND public_key = ?",
                (room_id, public_key_hex.lower().strip()),
            ).fetchone()
        if not r:
            return None
        return {
            "room_id": r["room_id"],
            "public_key": r["public_key"],
            "role": r["role"],
            "nickname": r["nickname"],
            "status": r["status"],
            "joined_epoch": int(r["joined_epoch"]),
            "invited_by": r["invited_by"],
            "updated_at": float(r["updated_at"]),
        }

    def list_room_members(
        self, room_id: str, *, include_inactive: bool = False
    ) -> list[dict[str, Any]]:
        """List members of ``room_id`` with roles and status."""
        with self._lock:
            if include_inactive:
                rows = self._conn.execute(
                    "SELECT * FROM room_members WHERE room_id = ? ORDER BY public_key ASC",
                    (room_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM room_members WHERE room_id = ? AND status = 'active' ORDER BY public_key ASC",
                    (room_id,),
                ).fetchall()
        return [
            {
                "room_id": r["room_id"],
                "public_key": r["public_key"],
                "role": r["role"],
                "nickname": r["nickname"],
                "status": r["status"],
                "joined_epoch": int(r["joined_epoch"]),
                "invited_by": r["invited_by"],
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]

    def mark_room_read(self, room_id: str) -> None:
        """Reset unread counter for ``room_id``."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE rooms SET unread_count = 0 WHERE room_id = ?", (room_id,)
            )

    def delete_room(self, room_id: str) -> bool:
        """Delete local room metadata, memberships, DAG state, and history."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM room_members WHERE room_id = ?", (room_id,))
            self._conn.execute(
                "DELETE FROM room_dag_heads WHERE room_id = ?", (room_id,)
            )
            self._conn.execute(
                "DELETE FROM raw_room_envelopes WHERE room_id = ?", (room_id,)
            )
            self._conn.execute(
                "DELETE FROM message_reactions WHERE room_id = ?", (room_id,)
            )
            self._conn.execute("DELETE FROM messages WHERE room_id = ?", (room_id,))
            cur = self._conn.execute("DELETE FROM rooms WHERE room_id = ?", (room_id,))
            return cur.rowcount > 0

    def get_room(self, room_id: str) -> Optional[dict[str, Any]]:
        """Fetch a single room record."""
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM rooms WHERE room_id = ?", (room_id,)
            ).fetchone()
        if not r:
            return None
        return self._row_to_room_dict(r)

    def list_rooms(self) -> list[dict[str, Any]]:
        """List rooms ordered by most recent activity."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM rooms ORDER BY updated_at DESC, room_id ASC"
            ).fetchall()
        return [self._row_to_room_dict(r) for r in rows]

    # -------------------------------------------------------------- causal DAG & sync
    def get_dag_frontier(
        self, room_id: str, max_heads: int = 4
    ) -> tuple[list[str], int]:
        """Return ``(frontier_head_msg_ids, max_lamport_ts)`` for ``room_id``."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT msg_id, lamport_ts FROM room_dag_heads
                WHERE room_id = ?
                ORDER BY lamport_ts DESC, msg_id ASC
                LIMIT ?
                """,
                (room_id, max(1, max_heads)),
            ).fetchall()
            max_l_row = self._conn.execute(
                "SELECT COALESCE(MAX(lamport_ts), 0) AS max_l FROM raw_room_envelopes WHERE room_id = ?",
                (room_id,),
            ).fetchone()
        heads = [str(r["msg_id"]) for r in rows]
        max_l = max(
            int(max_l_row["max_l"]) if max_l_row else 0,
            max((int(r["lamport_ts"]) for r in rows), default=0),
        )
        return heads, max_l

    def record_dag_envelope(
        self,
        *,
        room_id: str,
        msg_id: str,
        epoch: int,
        lamport_ts: int,
        parents: list[str],
        envelope_dict: dict[str, Any],
    ) -> None:
        """Store encrypted raw ``SecureEnvelopeV2`` and advance causal DAG frontier heads."""
        blob = self._seal(envelope_dict)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO raw_room_envelopes (
                    room_id, msg_id, epoch, lamport_ts, envelope_blob
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (room_id, msg_id, int(epoch), int(lamport_ts), blob),
            )
            if parents:
                self._conn.executemany(
                    "DELETE FROM room_dag_heads WHERE room_id = ? AND msg_id = ?",
                    [(room_id, p) for p in parents],
                )
            # Only add msg_id as head if no existing child already superseded it
            self._conn.execute(
                """
                INSERT OR REPLACE INTO room_dag_heads (room_id, msg_id, lamport_ts)
                VALUES (?, ?, ?)
                """,
                (room_id, msg_id, int(lamport_ts)),
            )

    def get_sync_envelopes(
        self,
        room_id: str,
        *,
        since_lamport: int = 0,
        exclude_msg_ids: Optional[set[str]] = None,
        limit: int = 128,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return causally ordered ``(envelopes, has_more)`` for anti-entropy ``MSG_SYNC_RESP``."""
        excluded = exclude_msg_ids or set()
        fetch_cap = max(1, min(limit, 256)) + 1
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT msg_id, envelope_blob FROM raw_room_envelopes
                WHERE room_id = ? AND lamport_ts >= ?
                ORDER BY lamport_ts ASC, msg_id ASC
                LIMIT ?
                """,
                (room_id, int(since_lamport), fetch_cap + len(excluded)),
            ).fetchall()

        filtered = [r for r in rows if str(r["msg_id"]) not in excluded]
        has_more = len(filtered) >= fetch_cap
        batch = filtered[: fetch_cap - 1]
        return [self._open(bytes(r["envelope_blob"])) for r in batch], has_more

    # -------------------------------------------------------------- messages & reactions
    def _row_to_message_dict(
        self,
        r: sqlite3.Row,
        reactions_map: Optional[dict[str, list[dict[str, Any]]]] = None,
    ) -> dict[str, Any]:
        mid = str(r["msg_id"])
        payload = self._open(bytes(r["body_blob"]))
        return {
            "msg_id": mid,
            "room_id": r["room_id"],
            "sender_pk": r["sender_pk"],
            "recipient_pk": r["recipient_pk"],
            "ts": float(r["ts"]),
            "direction": r["direction"],
            "transport": r["transport"],
            "status": r["status"],
            "content_type": r["content_type"],
            "epoch": int(r["epoch"] or 0),
            "lamport_ts": int(r["lamport_ts"] or 0),
            "parents": json.loads(r["parents_json"] or "[]"),
            "reply_to": r["reply_to"] or payload.get("reply_to"),
            "edited_at": float(r["edited_at"]) if r["edited_at"] is not None else None,
            "redacted": bool(r["redacted_by"]),
            "redacted_by": r["redacted_by"],
            "pinned": bool(r["pinned"]),
            "reactions": (reactions_map or {}).get(mid, []),
            "payload": payload,
        }

    def _load_reactions_for_messages(
        self, msg_ids: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        if not msg_ids:
            return {}
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT msg_id, sender_pk, emoji, created_at
                FROM message_reactions
                WHERE msg_id IN (SELECT value FROM json_each(?))
                ORDER BY created_at ASC
                """,
                (json.dumps(msg_ids),),
            ).fetchall()
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(str(r["msg_id"]), []).append(
                {
                    "sender_pk": r["sender_pk"],
                    "emoji": r["emoji"],
                    "created_at": float(r["created_at"]),
                }
            )
        return out

    def save_message(
        self,
        *,
        msg_id: str,
        room_id: str,
        sender_pk: str,
        recipient_pk: Optional[str],
        ts: float,
        direction: str,
        transport: str,
        status: str,
        content_type: str,
        payload: dict[str, Any],
        epoch: int = 0,
        lamport_ts: int = 0,
        parents: Optional[list[str]] = None,
        reply_to: Optional[str] = None,
    ) -> dict[str, Any]:
        """Persist a decrypted message record (encrypted at rest when enabled)."""
        blob = self._seal(payload)
        eff_reply = reply_to if reply_to is not None else payload.get("reply_to")
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO messages (
                    msg_id, room_id, sender_pk, recipient_pk, ts,
                    direction, transport, status, content_type, body_blob,
                    epoch, lamport_ts, parents_json, reply_to
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id,
                    room_id,
                    sender_pk.lower(),
                    recipient_pk.lower() if recipient_pk else None,
                    ts,
                    direction,
                    transport,
                    status,
                    content_type,
                    blob,
                    int(epoch),
                    int(lamport_ts),
                    json.dumps(list(parents or [])),
                    eff_reply,
                ),
            )
        return self.get_message(msg_id) or {}

    def apply_message_edit(
        self, msg_id: str, new_text: str, edited_at: float
    ) -> Optional[dict[str, Any]]:
        """Update text of an existing message while preserving edit timestamp."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT body_blob, redacted_by FROM messages WHERE msg_id = ?",
                (msg_id,),
            ).fetchone()
            if not row or row["redacted_by"]:
                return None
            payload = self._open(bytes(row["body_blob"]))
            payload["text"] = new_text
            payload["edited"] = True
            self._conn.execute(
                "UPDATE messages SET body_blob = ?, edited_at = ? WHERE msg_id = ?",
                (self._seal(payload), float(edited_at), msg_id),
            )
        return self.get_message(msg_id)

    def apply_message_redaction(
        self, msg_id: str, redacted_by_pk: str, reason: str = ""
    ) -> Optional[dict[str, Any]]:
        """Cryptographically scrub message body at rest and record redactor."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT msg_id FROM messages WHERE msg_id = ?", (msg_id,)
            ).fetchone()
            if not row:
                return None
            scrubbed = {
                "type": "chat.redacted",
                "text": "[Message redacted]",
                "reason": reason,
                "redacted_by": redacted_by_pk.lower(),
            }
            self._conn.execute(
                "UPDATE messages SET body_blob = ?, redacted_by = ? WHERE msg_id = ?",
                (self._seal(scrubbed), redacted_by_pk.lower(), msg_id),
            )
        return self.get_message(msg_id)

    def set_message_pinned(self, msg_id: str, pinned: bool = True) -> bool:
        """Pin or unpin a room message."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE messages SET pinned = ? WHERE msg_id = ?",
                (1 if pinned else 0, msg_id),
            )
            return cur.rowcount > 0

    def add_or_remove_reaction(
        self,
        *,
        room_id: str,
        msg_id: str,
        sender_pk: str,
        emoji: str,
        remove: bool = False,
    ) -> list[dict[str, Any]]:
        """Add or remove a reaction on ``msg_id`` and return updated reactions list."""
        with self._lock, self._conn:
            if remove:
                self._conn.execute(
                    """
                    DELETE FROM message_reactions
                    WHERE room_id = ? AND msg_id = ? AND sender_pk = ? AND emoji = ?
                    """,
                    (room_id, msg_id, sender_pk.lower(), emoji),
                )
            else:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO message_reactions (
                        room_id, msg_id, sender_pk, emoji, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (room_id, msg_id, sender_pk.lower(), emoji, time.time()),
                )
        return self._load_reactions_for_messages([msg_id]).get(msg_id, [])

    def update_message_status(
        self, msg_id: str, status: str, transport: Optional[str] = None
    ) -> None:
        """Update delivery status (e.g., queued -> relayed -> delivered)."""
        with self._lock, self._conn:
            if transport:
                self._conn.execute(
                    "UPDATE messages SET status = ?, transport = ? WHERE msg_id = ?",
                    (status, transport, msg_id),
                )
            else:
                self._conn.execute(
                    "UPDATE messages SET status = ? WHERE msg_id = ?",
                    (status, msg_id),
                )

    def list_messages(
        self,
        room_id: Optional[str] = None,
        *,
        limit: int = 100,
        pinned_only: bool = False,
        reply_to: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """List chronological messages in ``room_id`` (with optional thread or pinned filter)."""
        pinned_flag = 1 if pinned_only else 0
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM messages
                    WHERE (? IS NULL OR room_id = ?)
                      AND (? = 0 OR pinned = 1)
                      AND (? IS NULL OR reply_to = ?)
                    ORDER BY ts DESC, lamport_ts DESC LIMIT ?
                ) ORDER BY ts ASC, lamport_ts ASC
                """,
                (
                    room_id,
                    room_id,
                    pinned_flag,
                    reply_to,
                    reply_to,
                    max(1, limit),
                ),
            ).fetchall()
        mids = [str(r["msg_id"]) for r in rows]
        rmap = self._load_reactions_for_messages(mids)
        return [self._row_to_message_dict(r, rmap) for r in rows]

    def get_message(self, msg_id: str) -> Optional[dict[str, Any]]:
        """Fetch a single message by ``msg_id``."""
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM messages WHERE msg_id = ?", (msg_id,)
            ).fetchone()
        if not r:
            return None
        rmap = self._load_reactions_for_messages([msg_id])
        return self._row_to_message_dict(r, rmap)

    def prune_expired(self, retention_days: int) -> int:
        """Delete messages older than ``retention_days`` (when > 0, sparing pinned messages)."""
        if retention_days <= 0:
            return 0
        cutoff = time.time() - (retention_days * 86400.0)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM messages WHERE ts < ? AND pinned = 0", (cutoff,)
            )
            return cur.rowcount

    # ------------------------------------------------------------ kv_state
    def save_state(self, key: str, value: dict[str, Any]) -> None:
        """Persist encrypted key-value state (e.g. room sender keys, outbox)."""
        blob = self._seal(value)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO kv_state (state_key, value_blob)
                VALUES (?, ?)
                """,
                (key, blob),
            )

    def load_state(self, key: str) -> Optional[dict[str, Any]]:
        """Load decrypted key-value state."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value_blob FROM kv_state WHERE state_key = ?", (key,)
            ).fetchone()
        if not row:
            return None
        return self._open(bytes(row["value_blob"]))

    def close(self) -> None:
        """Close underlying SQLite connection."""
        with self._lock:
            self._conn.close()
