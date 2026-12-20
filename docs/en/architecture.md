# Architecture Overview

ccBitTorrent is engineered around a fully asynchronous `asyncio` core combining **BitTorrent v1 & v2 (BEP 52)**, **BEP XET content-defined chunking**, **IPFS content addressing**, **zero-leak Tor onion routing & v3 hidden services**, **Authenticated Swarms**, and **multiuser End-to-End Encrypted (E2EE) chatrooms** behind a unified Local/Daemon execution layer.

![ccBitTorrent — Layered Async System Architecture](../assets/screenshots/diagrams/system-architecture.png)

---

## Core Architectural Principles

1. **Non-Blocking Async Concurrency**: All socket I/O, tracker announces, Kademlia DHT queries, SOCKS5h Tor circuit negotiations, and IPC WebSocket streams run on Python `asyncio` without blocking the event loop; CPU-bound SHA-1, SHA-256 Merkle, and keyed BLAKE3 verifications run in dedicated worker pools.
2. **Unified Executor & Adapter Boundary (`ccbt/executor/`)**: Both the `btbt` CLI and the **Bitonic** Textual dashboard invoke typed executors (`TorrentExecutor`, `TorExecutor`, `MessengerExecutor`, `XetExecutor`, `IpfsExecutor`) backed by `SessionAdapter` (`LocalSessionAdapter` or `DaemonSessionAdapter`), ensuring 100% parity between standalone and background-daemon deployments.
3. **Strict Separation of BEP 10 Extensions vs Standalone Protocols**:
   - **BEP 10 Extensions (`ccbt/extensions/`)**: Operate inside BitTorrent peer wire connections (`ut_metadata`, `pex` including 34-byte `added.onion`, `fast`, `ssl`, `xet`, `messenger`).
   - **Protocols (`ccbt/protocols/`)**: Manage independent transports and lifecycles (`BitTorrentProtocol`, `IPFSProtocol`, `WebTorrentProtocol`, `XetProtocol`, `HybridProtocol`).
4. **Defense-in-Depth Privacy & Admission Gates**: Outbound and inbound network paths pass through `TorAnonymityGuard`, `TorIsolationManager`, and `swarm_auth_policy` before any swarm bytes are exchanged.

---

## Core Components

### 1. Session Management (`ccbt/session/`)

`AsyncSessionManager` coordinates multi-torrent lifecycles, shared connection pools, global/per-torrent token-bucket rate limiters, background checkpoints, hot-reloaded configuration, Prometheus metrics, and protocol/extension startup.

::: ccbt.session.session.AsyncSessionManager
    options:
      show_root_heading: false
      heading_level: 4
      members: false

Each swarm is encapsulated in an `AsyncTorrentSession` paired with `AsyncDownloadManager`, `AsyncPieceManager`, `FileSelectionManager`, and `CheckpointManager`.

### 2. End-to-End Download & Verification Pipeline

![Async Swarm Discovery, Pipelined Transfer & Verification Flow](../assets/screenshots/diagrams/download-pipeline.png)

- **Discovery (`ccbt/discovery/`)**: Parallel HTTP/HTTPS/UDP/`.onion` tracker announces (`AsyncTrackerClient`), Kademlia DHT iterative lookups (`AsyncDHTClient`), and BEP 11 Peer Exchange (`AsyncPEXManager`).
- **Pipelined Peer Pool (`ccbt/peer/`)**: `AsyncPeerConnectionManager` maintains 16–64 pipelined 16 KiB block requests per peer with tit-for-tat + optimistic unchoking and optional TLS peer wrapping (`SSLPeerConnection`).
- **Piece Scheduling (`ccbt/piece/`)**: `AsyncPieceManager` implements **Rarest-First**, **Sequential / Streaming**, and **Endgame** duplicate block scheduling alongside parallel multi-peer `ut_metadata` exchange (`AsyncMetadataExchange`).
- **Disk I/O & Checkpoints (`ccbt/storage/`)**: File preallocation, write batching, ring-buffer staging, optional `mmap`, and crash-safe resume checkpoints.

---

## Tor Anonymity, Stream Isolation & v3 Onion Services

![Tor Onion Routing, Zero-Leak Guard & v3 Hidden Service Architecture](../assets/screenshots/diagrams/tor-onion-architecture.png)

- **`TorAnonymityGuard` (`ccbt/security/tor_guard.py`)**: Enforces `tor_strict`, `tor_onion_only`, and `tor_hybrid` postures. In strict modes it hard-blocks UDP trackers, Mainline DHT, uTP, LPD, UPnP/NAT-PMP, WebRTC, and loopback/link-local SSRF tracker redirects; strips identifying `User-Agent` headers; sanitizes tracker `ip=` parameters; and forces local TCP listeners onto `127.0.0.1` exclusively when `.onion` seeding is enabled.
- **`TorIsolationManager` & `open_proxied_stream` (`ccbt/proxy/tor_dialer.py`)**: Routes TCP connections through SOCKS5h (`rdns=True`) using BLAKE3-derived per-swarm/per-room `IsolateSOCKSAuth` credentials so Tor isolates circuits across unrelated swarms and chatrooms.
- **`TorController` (`ccbt/proxy/tor_controller.py`)**: Async Tor ControlPort client supporting `PROTOCOLINFO 1`, constant-time HMAC `SAFECOOKIE` / `COOKIE` / `HASHEDPASSWORD` authentication, `ADD_ONION` / `DEL_ONION` v3 hidden service lifecycle, and `SIGNAL NEWNYM` circuit rotation.
- **v3 `.onion` Codec & Compact PEX (`ccbt/utils/onion.py`, `ccbt/extensions/pex.py`)**: Validates 56-char base32 v3 `.onion` addresses (`rend-spec-v3.txt` SHA3-256 checksum), rejects legacy v2 addresses, and exchanges 34-byte compact `.onion` peer descriptors (`added.onion` / `dropped.onion`) with strict clearnet/onion isolation.

See the [Tor & Onion Anonymity Guide](tor-anonymity.md) for operational setup.

---

## Multiuser E2EE Messenger & Self-Hosted `.onion` Room Hubs

![Multiuser E2EE Chatrooms, Sender-Key Ratchet & Blind .onion Hub](../assets/screenshots/diagrams/messenger-e2ee-rooms.png)

- **Cryptographic Primitives (`ccbt/security/messaging.py`)**: Ed25519 identity keys, X25519 key agreement, `SecureEnvelopeV2` (binding `epoch` and causal `parents` into AAD + signatures), unbounded O(1) `SenderKeyRatchetState` erasing consumed step keys for intra-epoch forward secrecy (`MAX_SKIPPED_KEYS = 512`), and `derive_blind_room_tag` so relays and kicked ex-members cannot correlate or poll rotated epochs.
- **Room Governance & Anti-Entropy DAG (`ccbt/messenger/rooms.py`, `ccbt/messenger/service.py`)**: Signed `RoomGenesis` & `ccbt-room://` invites, RBAC (`owner`, `admin`, `moderator`, `member`, `readonly`, `banned`), automatic post-compromise key/epoch/tag rotation on `kick_member` / `ban_member`, threaded replies, edits, cryptographic redactions, reactions, pins, signed `MSG_PRESENCE`, `MSG_SYNC_REQ`/`MSG_SYNC_RESP` DAG reconciliation, and custom-XET-magic-isolated `join_swarm_room`.
- **`OnionRoomHub` (`ccbt/messenger/onion_hub.py`)**: Zero-trust `/v1/mailbox/{blind_tag}` ciphertext store hosted over a Tor v3 hidden service.

See the [P2P Messenger & Chatrooms Guide](messenger.md) for full workflows.

---

## Event Bus, Configuration & Observability

### Event System (`ccbt/utils/events.py`)

Components communicate loosely through the async `EventBus` and `EventType` taxonomy:

::: ccbt.utils.events.EventType

::: ccbt.utils.events.EventBus

### Hierarchical Configuration (`ccbt/config/config.py`)

`ConfigManager` merges defaults, `ccbt.toml`, `CCBT_*` environment variables, CLI flags, and per-torrent overrides with live file-watcher hot reload:

::: ccbt.config.config.ConfigManager

### Metrics, Alerting & Tracing (`ccbt/monitoring/`)

::: ccbt.monitoring.metrics_collector.MetricsCollector

::: ccbt.monitoring.alert_manager.AlertManager

::: ccbt.monitoring.tracing.TracingManager

### Security, Authenticated Swarms & Rate Limiting (`ccbt/security/`) {#security-features}

In addition to `TorAnonymityGuard` and E2EE messaging, `SecurityManager` coordinates IP blacklists, anomaly scoring, adaptive rate limiting, and **Authenticated Swarm Admission** ([ADR-0006](architecture/authenticated-swarms-adr.md)):

::: ccbt.security.security_manager.SecurityManager

::: ccbt.security.peer_validator.PeerValidator

::: ccbt.security.rate_limiter.RateLimiter

---

## Extensibility & IPFS Protocol Integration

### Plugin & Extension Managers

::: ccbt.plugins.base.PluginManager

### IPFS Protocol Architecture (`ccbt/protocols/ipfs.py`)

![IPFS Protocol Integration & Embedded Content-Addressed Fallback](../assets/screenshots/diagrams/ipfs-integration.png)

The IPFS integration registers `IPFSProtocol` inside `ProtocolManager` during `AsyncSessionManager.start()` with graceful fallback when an external Kubo daemon is absent:

1. **Kubo HTTP RPC + Async Offloading**: Performs `add`, `cat`, `pin/add`, `pin/rm`, `dht/findprovs`, and pubsub operations with connection pooling and TTL stats caching.
2. **Embedded Local CIDv1 Store (`ccbt/storage/ipfs_store.py`)**: Computes deterministic SHA-256 raw CIDv1 identifiers locally and serves fallback content when offline.
3. **Gateway Fallback & Torrent-to-IPFS Conversion**: Fetches immutable CIDs from configured HTTPS gateways (`ipfs.io`, `dweb.link`) and supports converting torrent metadata/piece manifests into pinned IPFS DAGs.

::: ccbt.protocols.ipfs.IPFSProtocol

---

## Source Tree Map

| Subsystem | Package Location |
| :--- | :--- |
| Core codecs (`bencode`, `magnet`, `torrent`) | `ccbt/core/` |
| Session orchestration & download controllers | `ccbt/session/` |
| Peer wire connections, TLS & connection pool | `ccbt/peer/` |
| Piece selection, BEP 52 v2 & `ut_metadata` | `ccbt/piece/` |
| Disk I/O, ring buffers, checkpoints & IPFS store | `ccbt/storage/` |
| Trackers (HTTP/UDP/`.onion`), DHT & PEX | `ccbt/discovery/` |
| BEP 10 wire extensions (`xet`, `pex`, `ssl`, `messenger`) | `ccbt/extensions/` |
| Standalone protocols (`bittorrent`, `ipfs`, `xet`, `webtorrent`) | `ccbt/protocols/` |
| Tor SOCKS5h dialer, `IsolateSOCKSAuth` & ControlPort | `ccbt/proxy/` |
| `TorAnonymityGuard`, E2EE ratchets & Authenticated Swarms | `ccbt/security/`, `ccbt/utils/onion.py` |
| Multiuser E2EE rooms, `OnionRoomHub`, relays & SQLite store | `ccbt/messenger/` |
| Unified CLI/TUI command executors & `SessionAdapter` | `ccbt/executor/` |
| Daemon IPC server, client & WebSocket event stream | `ccbt/daemon/` |
| `btbt` / `ccbt` CLI & **Bitonic** Textual dashboard | `ccbt/cli/`, `ccbt/interface/` |
| Prometheus metrics, rule-based alerts & tracing | `ccbt/monitoring/` |
