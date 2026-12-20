# ccBitTorrent — High-Performance Multi-Protocol BitTorrent, XET & Privacy Suite

**ccBitTorrent** is a modern, high-throughput peer-to-peer client built on Python `asyncio`. It unites **BitTorrent v1 & v2 (BEP 52)**, **BEP XET content-defined deduplication**, **IPFS content addressing**, **zero-leak Tor onion routing & v3 hidden service seeding**, and **multiuser End-to-End Encrypted (E2EE) chatrooms** in a single daemon, CLI (`btbt`), and reactive terminal dashboard (**Bitonic**).

![Bitonic Live Split-Pane Torrent, XET & Tor Dashboard](../assets/screenshots/tui/dashboard-overview.png)

---

## Feature Highlights

### High-Performance Transfer Engine
- **Full `asyncio` Concurrency**: Non-blocking peer pools, deep request pipelining (16–64 outstanding blocks per peer), tit-for-tat + optimistic unchoking, and parallel multi-peer `ut_metadata` fetching.
- **BitTorrent v2 & Hybrid Swarms (BEP 52)**: SHA-256 Merkle piece trees alongside v1 SHA-1 compatibility, rarest-first, sequential/streaming, and endgame piece strategies.
- **Optimized Storage & Verification**: File preallocation, write batching, ring-buffer staging, memory-mapped I/O (`mmap`), crash-safe checkpoints, and multi-threaded hash verification pools.

### Tor Onion Routing & v3 Hidden Services
- **Zero-Leak `TorAnonymityGuard`**: Enforces `tor_strict`, `tor_onion_only`, and `tor_hybrid` modes—blocking UDP trackers, Mainline DHT, uTP, LPD, UPnP/NAT-PMP, WebRTC, and SSRF redirects so clearnet IPs and DNS queries never leak.
- **Cryptographic Stream Isolation**: Per-swarm and per-room BLAKE3 `IsolateSOCKSAuth` SOCKS5h credentials (`rdns=True`) ensure unrelated swarms never share Tor circuits.
- **v3 `.onion` Seeding & 34-Byte Compact PEX**: Automated Tor ControlPort `ADD_ONION` provisioning (`SAFECOOKIE`/`COOKIE`/`HASHEDPASSWORD`) bound strictly to `127.0.0.1`, plus `added.onion` / `dropped.onion` peer exchange. See [Tor & Onion Anonymity](tor-anonymity.md).

### P2P E2EE Messenger & Multiuser `.onion` Chatrooms
- **1:1 & Multiuser E2EE Rooms**: Ed25519/X25519 verifiable identities, signed `RoomGenesis` & `ccbt-room://` invites, and an unbounded O(1) forward-secret `SenderKeyRatchetState` (`SecureEnvelopeV2`).
- **RBAC & Post-Compromise Security**: Role-based governance (`owner`, `admin`, `moderator`, `member`, `readonly`) where `kick` / `ban` rotates the room `epoch`, Sender Keys, and `derive_blind_room_tag`.
- **Self-Hosted `OnionRoomHub` & Blind Relays**: Host zero-trust `.onion` room mailboxes (`/v1/mailbox/{blind_tag}`), send CEK-encrypted IPFS/CAS attachments, and stream live XET workspace updates. See [P2P Messenger & Chatrooms](messenger.md).

### BEP XET Deduplication & Configurable Magic
- **`xet-blake3-gearhash-lz4:v2` Suite**: 64 KiB Gearhash content-defined chunking, keyed BLAKE3 CAS, `.tonic` / `tonic?:` live folder synchronization, and cross-torrent deduplication.
- **Private Swarm Magic (`hf_default` / `custom_header` / `custom_keyed`)**: Cryptographically isolate private XET workspaces and swarm chatrooms from public Hugging Face / default peers. See [BEP XET](bep_xet.md).

### IPFS Integration, Authenticated Swarms & Observability
- **IPFS Content Addressing**: Kubo RPC + embedded local CIDv1 store and HTTPS gateway fallback (`ipfs://<cid>`).
- **Authenticated Swarms**: TLS SPKI/certificate-bound admission proofs, Ed25519 trust stores, and revocation enforcement ([ADR-0006](architecture/authenticated-swarms-adr.md)).
- **Bitonic TUI & Prometheus Telemetry**: Real-time sparklines, per-peer quality scoring, rule-based alerts, and 15-language localization.

---

## Quick Installation

Install [UV](https://astral.sh/uv), then install `ccbittorrent`:

```bash
uv pip install ccbittorrent

# Start the background daemon and launch the Bitonic TUI dashboard
uv run btbt daemon start
uv run bitonic
```

Entry points defined in `pyproject.toml`:
- **`bitonic`** (`uv run bitonic` or `uv run ccbt dashboard`) — Reactive split-pane TUI dashboard
- **`btbt`** (`uv run btbt`) — Full-featured CLI for torrents, Tor, Messenger rooms, XET, and IPFS
- **`ccbt`** (`uv run ccbt`) — Core session & protocol runner

---

## Documentation Map

- **[Getting Started](getting-started.md)** — Installation, daemon setup, and first downloads/workspaces
- **[Bitonic Dashboard Guide](bitonic.md)** — Visual tour of every TUI tab, modal, monitoring view, and shortcut
- **[btbt CLI Reference](btbt-cli.md)** — Complete command-line reference (`download`, `tor`, `msg`, `xet`, `ipfs`, `config`)
- **[Tor & Onion Anonymity](tor-anonymity.md)** — Zero-leak Tor routing, stream isolation, `.onion` PEX, and v3 hidden services
- **[P2P Messenger & Chatrooms](messenger.md)** — 1:1 E2EE, Sender-Key group rooms, `OnionRoomHub`, and live file sharing
- **[BEP XET & Configurable Magic](bep_xet.md)** — Content-defined chunking, `.tonic` sync, and custom magic modes
- **[Configuration Guide](configuration.md)** — Complete `ccbt.toml` & environment variable reference
- **[Architecture Overview](architecture.md)** & **[API Reference](API.md)** — System internals and Python API

---

## License

ccBitTorrent is dual-governed under the **GNU General Public License v2 (GPL-2.0)** ([license.md](license.md)) and the **ccBT RAIL-AMS License** ([ccBT-RAIL.md](ccBT-RAIL.md)). Both licenses apply; please review both documents for full terms and use restrictions.

## Project Reports

- [Coverage Reports](reports/coverage.md) · [Bandit Security Report](reports/bandit/index.md) · [Performance Benchmarks](reports/benchmarks/index.md)
