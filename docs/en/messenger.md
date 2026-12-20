# P2P E2EE Messenger & Multiuser Chatrooms

ccBitTorrent includes a built-in **End-to-End Encrypted (E2EE) Peer-to-Peer Messenger** supporting **1:1 forward-secret direct chats**, **causal multiuser group chatrooms**, **deterministic swarm rooms**, **self-hosted Tor `.onion` room hubs (`OnionRoomHub`)**, **CEK-encrypted file attachments**, and **live XET workspace synchronization**.

![Multiuser E2EE Chatrooms, Sender-Key Ratchet & Blind .onion Hub](../assets/screenshots/diagrams/messenger-e2ee-rooms.png)

---

## Architectural Highlights

1. **Verifiable Cryptographic Identities (`ccbt/security/messaging.py`)**:
   - Every node generates an **Ed25519** signing identity and **X25519** key-agreement keypair with an 8-group human-verifiable **Safety Fingerprint** (e.g., `9418-7702-5193-8840-3162-0495-7721-6038`).
   - Local transcripts, Sender Key ratchets, and contact tables are persisted in SQLite (`ccbt/messenger/store.py`) with optional **AES-GCM at-rest encryption**.

2. **Unbounded O(1) Forward-Secret Sender Key Ratchet (`SenderKeyRatchetState`)**:
   - Multiuser rooms encrypt messages once per room step using a symmetric BLAKE3 KDF ratchet + `XChaCha20-Poly1305` / `ChaCha20-Poly1305` AEAD (`SecureEnvelopeV2`).
   - Consumed per-step keys are **immediately erased from memory and disk** after decryption (intra-epoch forward secrecy), while bounded out-of-order delivery is preserved via `MAX_SKIPPED_KEYS = 512`.
   - Every envelope binds `room_id`, `epoch`, and causal `parents` into both the AEAD Additional Authenticated Data (AAD) and the outer Ed25519 signature.

3. **Causal RBAC Governance & Post-Compromise Key Rotation (`ccbt/messenger/rooms.py`)**:
   - Room creation produces an immutable Ed25519-signed `RoomGenesis` document and shareable `ccbt-room://` invite URIs.
   - Hierarchical Role-Based Access Control enforces permissions across `owner > admin > moderator > member > readonly > banned`.
   - Executing **`kick` or `ban`** automatically increments the room `epoch`, distributes fresh Sender Keys exclusively to remaining authorized members, and rotates `derive_blind_room_tag(room_id, epoch, epoch_secret)` so relays and evicted ex-members can neither decrypt new messages nor poll the room's new mailbox tag.

4. **Flexible Zero-Trust Transports**:
   - **BEP 10 Direct P2P (`ccbt/extensions/messenger.py`)**: Low-latency direct wire delivery, `MSG_PRESENCE` (`online` / `typing`), and `MSG_SYNC_REQ` / `MSG_SYNC_RESP` anti-entropy DAG healing.
   - **Blind HTTP/HTTPS Secure Relays (`ccbt/messenger/relay.py`)**: Store-and-forward ciphertext mailboxes indexed only by opaque blind tags; supports **Strict Relay-Only (Hide IP)** mode.
   - **Self-Hosted Tor `.onion` Room Hub (`ccbt/messenger/onion_hub.py`)**: Lightweight HTTP mailbox (`/v1/mailbox/{blind_tag}`) exposed exclusively via a Tor v3 hidden service for metadata-minimized asynchronous group rooms.
   - **BEP 44 DHT Offline Inbox**: Decentralized store-and-forward fallback pointers when relays are not used.

---

## Bitonic TUI Messenger Walkthrough

Open Bitonic (`uv run bitonic`) and select the **Messenger** tab in the right-hand pane (or press `Ctrl+G` for the full-screen Messenger view).

### 1. Chats, Encrypted Attachments & Live XET File Sync

The **Chats & Live Files** sub-tab displays your active direct, group, swarm, and `.onion` rooms alongside decrypted transcripts, pinned notices, emoji reactions, threaded replies, CEK-encrypted attachments, and real-time XET workspace chunk updates:

![Bitonic Messenger — Chats, Replies, Reactions & Live XET Sync](../assets/screenshots/tui/messenger-chats.png)

**Supported interactive slash commands in the chat input bar:**

| Slash Command | Action |
| :--- | :--- |
| `/topic <new topic>` | Update the room topic (requires `moderator` or higher) |
| `/react <msg_id> <emoji>` | Add an authenticated emoji reaction to a message |
| `/edit <msg_id> <new text>` | Publish a signed replacement edit for your own message |
| `/redact <msg_id> [reason]` | Cryptographically tombstone and scrub payload content |
| `/pin <msg_id>` | Pin or unpin an important message in the room header |
| `/kick <pubkey> [reason]` | Remove member, increment room `epoch`, and rotate Sender Keys + blind tag |
| `/ban <pubkey> [reason]` | Permanently ban member and trigger full post-compromise epoch rotation |
| `/role <pubkey> <role>` | Assign `admin`, `moderator`, `member`, or `readonly` role |

### 2. Multiuser Rooms, Signed Invites & RBAC Roster

Switch to **Rooms & Roster** to inspect the active room's Sender-Key `epoch`, causal DAG head count, `OnionRoomHub` endpoint, member roles, and signed `online` / `typing` presence—or create new group/`.onion` rooms and `ccbt-room://` invites:

![Bitonic Messenger — Multiuser Chatrooms, RBAC Roster & .onion Hub](../assets/screenshots/tui/messenger-rooms-roster.png)

---

## CLI Workflow (`btbt msg`)

![btbt msg room CLI Inspector and Signed Invite Generation](../assets/screenshots/cli/cli-messenger-rooms.png)

### Identity, Contacts & 1:1 Direct E2EE Messages

```bash
# View your Ed25519 public key, safety fingerprint, blind relay tag, and encryption status
uv run btbt msg status
uv run btbt msg identity

# Add a trusted contact
uv run btbt msg contact-add <64-hex-ed25519-pubkey> --alias alice --trusted

# Send an E2EE direct message or CEK-encrypted file attachment
uv run btbt msg send <pubkey-or-room-id> "Ready to sync shard v3?"
uv run btbt msg send-file <pubkey-or-room-id> ./release-manifest.sig.json

# Share a live XET workspace directly into a conversation or room
uv run btbt msg share-folder <pubkey-or-room-id> ./my-xet-workspace

# List inbox / room messages
uv run btbt msg inbox --room <room-id> --limit 50
```

### Creating & Managing Multiuser Chatrooms (`btbt msg room`)

```bash
# Create a standard E2EE multiuser group room
uv run btbt msg room create "Release Engineering" --topic "v0.5 coordination"

# Create a Tor-backed .onion room hosting its own local OnionRoomHub hidden service
uv run btbt msg room create "Core Security" --type onion_hub --host-onion-hub

# Generate a signed ccbt-room:// invite URI (valid for 1 hour)
uv run btbt msg room invite <room_id> --ttl 3600

# Join a room from a signed ccbt-room:// invite URI
uv run btbt msg room join "ccbt-room://v1/..."

# Deterministically join a torrent or XET swarm chatroom (isolated by custom XET magic!)
uv run btbt msg room swarm-join <info_hash_hex> --name "Debian .onion Swarm"

# List rooms and inspect RBAC roster, epoch, and presence
uv run btbt msg room list
uv run btbt msg room info <room_id>
```

### Moderation, Key Rotation & Rich Message Actions

```bash
# Assign roles, kick/ban (triggers automatic epoch + Sender Key + blind tag rotation), or rotate manually
uv run btbt msg room role <room_id> <member_pubkey> moderator
uv run btbt msg room kick <room_id> <member_pubkey> --reason "key rotation drill"
uv run btbt msg room ban <room_id> <member_pubkey> --reason "compromised device"
uv run btbt msg room rotate-keys <room_id>

# Update room topic or trigger anti-entropy DAG sync
uv run btbt msg room topic <room_id> "Updated release checklist"
uv run btbt msg room sync <room_id>

# Edit, cryptographically redact, react, pin, or broadcast ephemeral presence
uv run btbt msg edit <room_id> <msg_id> "Updated SHA256 digest verified"
uv run btbt msg redact <room_id> <msg_id> --reason "superseded"
uv run btbt msg react <room_id> <msg_id> "👍"
uv run btbt msg pin <room_id> <msg_id>
uv run btbt msg presence <room_id> --status typing
```

---

## Custom XET Magic Swarm Isolation

When `xet_sync.xet_magic_mode` is set to `custom_header` or `custom_keyed`, `join_swarm_room` mixes your private XET magic profile into the swarm room derivation key. Peers on public Hugging Face / default swarms (`hf_default`) cannot discover, derive, or join private swarm chatrooms even if they know the underlying torrent info-hash.

---

## `ccbt.toml` Configuration Reference

```toml
[messenger]
enabled = true
auto_start = true
encrypt_local_history = true
history_retention_days = 90

# Blind Secure Relay & IP-Hiding Mode
enable_secure_relay = true
secure_relay_only = false
secure_relay_urls = ["https://relay.example.org"]
secure_relay_auth_token = ""

# Offline inbox & attachments
enable_dht_offline_inbox = true
offline_ttl_seconds = 604800
attachment_transport = "auto"      # "auto" | "ipfs" | "xet_cas" | "inline"
encrypt_attachments = true
enable_live_file_updates = true

# Optional self-hosted Tor .onion room hub
enable_onion_hub = false
onion_hub_bind_host = "127.0.0.1"
onion_hub_port = 0                 # Ephemeral local port mapped via Tor ADD_ONION
onion_hub_max_envelopes_per_tag = 512
```

---

## Related Documentation

- [Tor Onion Routing & v3 Hidden Services](tor-anonymity.md)
- [BEP XET & Configurable Magic](bep_xet.md)
- [Bitonic Dashboard Guide](bitonic.md)
- [btbt CLI Reference](btbt-cli.md)
