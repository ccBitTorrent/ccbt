"""Encrypted at-rest SQLite message, contact, room, and outbox store."""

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
    """Thread-safe local SQLite store with optional AES-256-GCM at-rest encryption."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        *,
        master_secret: Optional[bytes] = None,
        encrypt_at_rest: bool = True,
        ephemeral: bool = False,
    ) -> None:
        """Initialize message store."""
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
                """
            )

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

    # ----------------------------------------------------------------- rooms
    def upsert_room(
        self,
        room_id: str,
        name: str,
        *,
        room_type: str = "direct",
        workspace_id: Optional[str] = None,
        magic_profile_id: str = "hf",
        members: Optional[list[str]] = None,
        increment_unread: int = 0,
    ) -> dict[str, Any]:
        """Create or update a 1:1 or workspace chat room."""
        now = time.time()
        norm_members = sorted({m.lower().strip() for m in (members or []) if m})
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT * FROM rooms WHERE room_id = ?", (room_id,)
            ).fetchone()
            unread = (int(existing["unread_count"]) if existing else 0) + max(
                0, increment_unread
            )
            if existing and not norm_members:
                norm_members = json.loads(existing["members_json"])
            ws_id = workspace_id or (existing["workspace_id"] if existing else None)
            m_pid = (
                magic_profile_id
                if magic_profile_id != "hf" or not existing
                else existing["magic_profile_id"]
            )
            self._conn.execute(
                """
                INSERT INTO rooms (
                    room_id, name, room_type, workspace_id, magic_profile_id,
                    members_json, unread_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(room_id) DO UPDATE SET
                    name = excluded.name,
                    room_type = excluded.room_type,
                    workspace_id = excluded.workspace_id,
                    magic_profile_id = excluded.magic_profile_id,
                    members_json = excluded.members_json,
                    unread_count = excluded.unread_count,
                    updated_at = excluded.updated_at
                """,
                (
                    room_id,
                    name,
                    room_type,
                    ws_id,
                    m_pid,
                    json.dumps(norm_members),
                    unread,
                    now,
                ),
            )
        return {
            "room_id": room_id,
            "name": name,
            "room_type": room_type,
            "workspace_id": ws_id,
            "magic_profile_id": m_pid,
            "members": norm_members,
            "unread_count": unread,
            "updated_at": now,
        }

    def mark_room_read(self, room_id: str) -> None:
        """Reset unread counter for ``room_id``."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE rooms SET unread_count = 0 WHERE room_id = ?", (room_id,)
            )

    def get_room(self, room_id: str) -> Optional[dict[str, Any]]:
        """Fetch a single room record."""
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM rooms WHERE room_id = ?", (room_id,)
            ).fetchone()
        if not r:
            return None
        return {
            "room_id": r["room_id"],
            "name": r["name"],
            "room_type": r["room_type"],
            "workspace_id": r["workspace_id"],
            "magic_profile_id": r["magic_profile_id"],
            "members": json.loads(r["members_json"]),
            "unread_count": int(r["unread_count"]),
            "updated_at": float(r["updated_at"]),
        }

    def list_rooms(self) -> list[dict[str, Any]]:
        """List rooms ordered by most recent activity."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM rooms ORDER BY updated_at DESC, room_id ASC"
            ).fetchall()
        return [
            {
                "room_id": r["room_id"],
                "name": r["name"],
                "room_type": r["room_type"],
                "workspace_id": r["workspace_id"],
                "magic_profile_id": r["magic_profile_id"],
                "members": json.loads(r["members_json"]),
                "unread_count": int(r["unread_count"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]

    # -------------------------------------------------------------- messages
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
    ) -> dict[str, Any]:
        """Persist a decrypted message record (encrypted at rest when enabled)."""
        blob = self._seal(payload)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO messages (
                    msg_id, room_id, sender_pk, recipient_pk, ts,
                    direction, transport, status, content_type, body_blob
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                ),
            )
        return {
            "msg_id": msg_id,
            "room_id": room_id,
            "sender_pk": sender_pk.lower(),
            "recipient_pk": recipient_pk.lower() if recipient_pk else None,
            "ts": ts,
            "direction": direction,
            "transport": transport,
            "status": status,
            "content_type": content_type,
            "payload": payload,
        }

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
        self, room_id: Optional[str] = None, *, limit: int = 100
    ) -> list[dict[str, Any]]:
        """List chronological messages in ``room_id`` (or across all rooms)."""
        with self._lock:
            if room_id:
                rows = self._conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM messages WHERE room_id = ?
                        ORDER BY ts DESC LIMIT ?
                    ) ORDER BY ts ASC
                    """,
                    (room_id, max(1, limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM messages ORDER BY ts DESC LIMIT ?
                    ) ORDER BY ts ASC
                    """,
                    (max(1, limit),),
                ).fetchall()
        return [
            {
                "msg_id": r["msg_id"],
                "room_id": r["room_id"],
                "sender_pk": r["sender_pk"],
                "recipient_pk": r["recipient_pk"],
                "ts": float(r["ts"]),
                "direction": r["direction"],
                "transport": r["transport"],
                "status": r["status"],
                "content_type": r["content_type"],
                "payload": self._open(bytes(r["body_blob"])),
            }
            for r in rows
        ]

    def get_message(self, msg_id: str) -> Optional[dict[str, Any]]:
        """Fetch a single message by ``msg_id``."""
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM messages WHERE msg_id = ?", (msg_id,)
            ).fetchone()
        if not r:
            return None
        return {
            "msg_id": r["msg_id"],
            "room_id": r["room_id"],
            "sender_pk": r["sender_pk"],
            "recipient_pk": r["recipient_pk"],
            "ts": float(r["ts"]),
            "direction": r["direction"],
            "transport": r["transport"],
            "status": r["status"],
            "content_type": r["content_type"],
            "payload": self._open(bytes(r["body_blob"])),
        }

    def prune_expired(self, retention_days: int) -> int:
        """Delete messages older than ``retention_days`` (when > 0)."""
        if retention_days <= 0:
            return 0
        cutoff = time.time() - (retention_days * 86400.0)
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM messages WHERE ts < ?", (cutoff,))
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
