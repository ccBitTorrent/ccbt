# Bitonic — Terminal Dashboard Guide

**Bitonic** is ccBitTorrent's full-featured, reactive terminal user interface (TUI) built on **Textual 8**. It connects to the background `ccbt` daemon over WebSocket + loopback IPC to deliver real-time throughput telemetry, multi-protocol swarm management (**BitTorrent v1/v2**, **BEP XET**, **IPFS**, **Tor v3 `.onion`**), **End-to-End Encrypted P2P Messaging & Multiuser Chatrooms**, and live hierarchical configuration.

![Bitonic Live Split-Pane Torrent, XET & Tor Dashboard](../assets/screenshots/tui/dashboard-overview.png)

---

## Quick Start

1. **Start the background daemon** (Bitonic communicates exclusively with the daemon via `DaemonInterfaceAdapter`):
   ```bash
   uv run btbt daemon start
   ```
2. **Launch Bitonic**:
   ```bash
   uv run bitonic
   # or with a custom fallback polling cadence:
   uv run ccbt dashboard --refresh 1.5
   ```
3. **Add content immediately**:
   - Press `i` for **Quick Add** (`magnet:?`, `.torrent`, `tonic?:` XET workspace, or `ipfs://` CID).
   - Press `o` for the **11-Step Advanced Add Torrent Wizard** (per-file selection, rate limits, queue priority, BEP XET, IPFS, uTP, NAT).
   - Press `F2` at any time to open the **Unified Navigation Menu**, or `?` for the **Help Overlay**.

---

## Split-Pane Dashboard Layout

Bitonic organizes high-density telemetry and multi-protocol workflows into a responsive split-pane workspace:

- **Top Telemetry Pane (`GraphsSectionContainer`)**: Always-visible session throughput graphs and live tabs for **Performance**, **Disk I/O**, **System Resources**, **Network**, **Swarm Health**, **Peer Quality**, **Peer Distribution**, **DHT Health**, **Swarm Timeline**, and **Global KPIs**.
- **Bottom-Left Workflow Pane (`2fr`)**:
  - **File Browser**: Browse local directories, create `.torrent` or `.tonic` packages, and add them directly to the session.
  - **Controls**: Contextual swarm actions (pause, resume, force announce/scrape, rehash, rate limits).
- **Bottom-Right Insight Pane (`1fr` / Expandable)**:
  - **Torrents**: Filterable swarm table (`Global`, `Downloading`, `Seeding`, `Completed`, `Active`, `Inactive`) with search and aggregate metrics.
  - **Per-Torrent**: Deep per-swarm inspector (`Files`, `File Explorer`, `Media`, `Info`, `Peers`, `Trackers`, `Graphs`, `Config`).
  - **Per-Peer**: Connected clearnet, TLS, and `.onion` peer diagnostics.
  - **XET**: Content-defined chunking workspaces, deduplication ratios, and `tonic?:` folder sync.
  - **IPFS**: Content-addressed CIDs, local pinning, gateway fallback, and Bitswap peers.
  - **Messenger**: E2EE 1:1 & multiuser chatrooms, `.onion` room hubs, contacts, and Tor/Relay/XET Magic settings.
  - **Preferences**: Live configuration editor across `General`, `Network`, `Bandwidth`, `Storage`, `Security`, `Messenger & Relay`, and `Advanced`.
- **Overview Bar & Compact Footer**: Live session counters (`Torrents`, `Active`, `Seeding`, `Peers`, `Down/Up Rate`, `Avg Progress`) above an 80×24-safe shortcut bar.

---

## Adding Torrents, XET Workspaces & IPFS CIDs {#add-a-torrent}

### Quick Add Modal (`i`)

Press `i` from anywhere on the dashboard to open **Quick Add**, which automatically dispatches:
- `magnet:?xt=...` URIs (including BEP 52 v2 `btmh` and `.onion` `xs=`/`tr=` parameters)
- Local `.torrent` file paths
- `tonic?:xt=urn:xet:...` shared workspace links
- `ipfs://<cid>` content identifiers

![Bitonic Quick Add Modal](../assets/screenshots/tui/quick-add-modal.png)

### Complete 11-Step Advanced Add Wizard (`o`) {#complete-user-journey-example}

Press `o` when you want granular per-swarm overrides before the transfer begins:

![Bitonic Advanced Add Torrent Multi-Step Wizard](../assets/screenshots/tui/add-torrent-wizard.png)

| Step | Configuration Stage | Options Configured |
| :--- | :--- | :--- |
| **1 / 11** | **Source** | Path to `.torrent` file or `magnet:?` URI with inline validation |
| **2 / 11** | **Destination** | Output directory path |
| **3 / 11** | **File Selection** | Toggle individual files and set `maximum` / `high` / `normal` / `low` priorities |
| **4 / 11** | **Bandwidth Limits** | Per-torrent download and upload caps (`KiB/s`) |
| **5 / 11** | **Queue Priority** | Scheduler priority (`Maximum`, `High`, `Normal`, `Low`, `Paused`) |
| **6 / 11** | **Checkpoint Resume** | Resume from existing verified piece checkpoints |
| **7 / 11** | **BEP XET Options** | Enable XET chunk deduplication, P2P CAS, and LZ4 compression |
| **8 / 11** | **IPFS Options** | Enable automatic CID registration and pinning |
| **9 / 11** | **Tracker Scrape** | Trigger BEP 48 tracker scrape immediately upon addition |
| **10 / 11** | **uTP Transport** | Toggle BEP 29 micro Transport Protocol (auto-disabled under `tor_strict`) |
| **11 / 11** | **NAT Mapping** | Toggle UPnP / NAT-PMP port forwarding (auto-disabled under `tor_strict`) |

---

## Per-Torrent Inspector & `.onion` Swarm Visibility

Selecting **Per-Torrent** lets you drill into any active swarm—including Tor v3 `.onion` swarms—across **Files**, **File Explorer**, **Media**, **Info** (with `PieceAvailabilityHealthBar`), **Peers**, **Trackers**, **Graphs**, and **Config**:

![Bitonic Per-Torrent Inspector](../assets/screenshots/tui/per-torrent-inspector.png)

---

## P2P E2EE Messenger, Multiuser Chatrooms & Tor Settings

Bitonic embeds a complete **End-to-End Encrypted Collaboration Suite** inside the **Messenger** tab (also accessible full-screen via `Ctrl+G`). See the dedicated [P2P Messenger & Chatrooms Guide](messenger.md) and [Tor & Onion Anonymity Guide](tor-anonymity.md) for cryptographic details.

### Chats, Encrypted Attachments & Live XET Updates

View decrypted 1:1 and multiuser room transcripts with pinned security notices, threaded replies, emoji reactions, CEK-encrypted IPFS/CAS attachments, and live XET workspace chunk notifications:

![Bitonic Messenger — Chats & Live Files](../assets/screenshots/tui/messenger-chats.png)

### Multiuser Rooms, Signed Invites & RBAC Roster

Create group or self-hosted `.onion` chatrooms, generate signed `ccbt-room://` invite URIs, inspect the current **Sender-Key epoch**, view member RBAC roles (`owner`, `admin`, `moderator`, `member`), monitor signed `online` / `typing` presence, and rotate keys:

![Bitonic Messenger — Rooms & Roster](../assets/screenshots/tui/messenger-rooms-roster.png)

### Tor Onion Routing, Stream Isolation, Blind Relay & XET Magic Settings

Configure **Tor Onion Routing** (`tor_strict`, `tor_onion_only`, `tor_hybrid`), per-swarm `IsolateSOCKSAuth` circuit isolation, ControlPort v3 `.onion` seeding, Blind Secure Relays (`Relay-Only Hide-IP`), IPFS pinning, and **Configurable XET Magic** (`hf_default`, `custom_header`, `custom_keyed`) from one unified settings panel:

![Bitonic Tor, Blind Relay & XET Magic Settings](../assets/screenshots/tui/messenger-tor-settings.png)

---

## BEP XET Workspaces & IPFS Content Tabs

### XET Deduplication & Folder Sync Tab

Monitor active Gearhash/BLAKE3 deduplicated workspaces, sync progress, connected CAS peers, and active XET magic compatibility, or share/join `.tonic` workspaces directly:

![Bitonic BEP XET Workspace Tab](../assets/screenshots/tui/xet-workspace-tab.png)

### IPFS Content Addressing & Pinning Tab

Manage pinned CIDv1/CIDv0 objects, Kubo RPC / embedded local store status, HTTPS gateway fallbacks, and connected `libp2p` Bitswap peers:

![Bitonic IPFS Content Addressing Tab](../assets/screenshots/tui/ipfs-content-tab.png)

---

## Live Monitoring, Configuration & Navigation Overlays

Press `F2` at any time to browse every monitoring, configuration, and protocol management screen from a searchable table:

![Bitonic F2 Unified Screen Navigation Menu](../assets/screenshots/tui/navigation-menu.png)

### System & Network Resources (`s`)

Displays real-time CPU, memory, and disk utilization alongside inbound/outbound transfer counters and XET CAS deduplication savings:

![Bitonic System & Network Resources Screen](../assets/screenshots/tui/monitoring-system-resources.png)

### Swarm & Peer Network Quality (`n`)

Tracks global bandwidth utilization, per-torrent throughput health, unchoke ratios, request success rates, and individual peer quality scores:

![Bitonic Swarm & Peer Network Quality Screen](../assets/screenshots/tui/monitoring-network-quality.png)

### Rule-Based Alerts Dashboard (`a`)

Configure metric threshold rules (`WARNING`, `ERROR`, `CRITICAL`), inspect active alerts, and review historical alert resolution timelines:

![Bitonic Rule-Based Alerts Dashboard](../assets/screenshots/tui/monitoring-alerts.png)

### Hierarchical Global Configuration (`g`)

Inspect and edit `ccbt.toml` sections (`network`, `tor`, `messenger`, `disk.xet`, `xet_sync`, `ipfs`, `security`, `proxy`, `limits`, `strategy`) with live validation and hot-reload persistence:

![Bitonic Hierarchical Global Configuration Screen](../assets/screenshots/tui/config-global.png)

---

## Keyboard Shortcuts Reference {#keyboard-shortcuts}

Bitonic avoids legacy terminal control-code collisions (`Ctrl+I` / `Tab` and `Ctrl+M` / `Enter` are never bound):

| Category | Key | Action |
| :--- | :--- | :--- |
| **Add Content** | `i` | Quick Add (`magnet:?`, `.torrent`, `tonic?:`, `ipfs://`) |
| | `o` | 11-Step Advanced Add Torrent Wizard |
| | `b` | Browse filesystem and add torrent |
| **Swarm Control** | `p` / `r` | Pause / Resume selected torrent |
| | `Delete` | Remove selected torrent |
| | `Ctrl+R` | View BEP 48 tracker scrape results |
| **Navigation** | `F2` | Open Unified Navigation Menu |
| | `?` | Open Keyboard Shortcuts & Help Screen |
| | `l` | Switch interface language (15 locales supported) |
| | `q` | Quit Bitonic (daemon continues running in background) |
| **Monitoring** | `s` | System & Network Resources |
| | `m` | Performance & Event-Driven Metrics |
| | `n` | Swarm & Peer Network Quality |
| | `h` | Historical Throughput Sparklines & Trends |
| | `a` | Rule-Based Alerts Dashboard |
| | `e` | Prometheus Metrics Explorer |
| | `x` | Security & IP Filter Scan |
| | `Ctrl+Shift+D` | Deep Peer Diagnostics |
| **Protocols & Privacy** | `Ctrl+G` | Full-Screen P2P E2EE Messenger & `.onion` Chatrooms |
| | `Ctrl+X` | BEP XET Protocol & CAS Management |
| | `Ctrl+F` | XET Live Folder Sync Management |
| | `Ctrl+Shift+S` | XET Share / `.tonic` Generator |
| | `Ctrl+Y` | IPFS Node, Pinning & Gateway Management |
| | `Ctrl+P` | Proxy & SOCKS5 Configuration |
| | `Ctrl+S` | Peer/Tracker TLS & SSL Configuration |
| | `Ctrl+N` | NAT (UPnP / NAT-PMP) Port Mapping |
| | `Ctrl+U` | BEP 29 uTP Socket Configuration |
| **Configuration** | `g` | Global Configuration Editor |
| | `t` | Per-Torrent Configuration Editor |

---

## UI Architecture & Reactive IPC Data Flow {#ipc-endpoints}

![Bitonic Dashboard Split-Pane Widget Hierarchy & Reactive IPC Flow](../assets/screenshots/diagrams/bitonic-ui-architecture.png)

- **Single Source of Truth (`DataProvider` + `CommandExecutor`)**: `TerminalDashboard` shares a single `DaemonDataProvider` (`ccbt/interface/data_provider.py`) and `CommandExecutor` (`ccbt/interface/commands/executor.py`) across `GraphsSectionContainer` and `MainTabsContainer`, preventing stale per-pane TTL caches.
- **Event-Driven Invalidation**: `DaemonInterfaceAdapter` (`ccbt/interface/daemon_session_adapter.py`) subscribes to real-time daemon WebSocket events (`TORRENT_ADDED`, `PROGRESS_UPDATED`, `PEER_CONNECTED`, `XET_SYNC_PROGRESS`, `IPFS_CONTENT_PINNED`, etc.) and invalidates affected read models immediately, falling back to adaptive HTTP polling only if the event stream goes idle.
- **Key Daemon IPC Endpoints**:
  - `GET /api/v1/torrents`, `GET /api/v1/torrents/{info_hash}`, `POST /api/v1/torrents/{info_hash}/pause|resume`
  - `GET /api/v1/torrents/{info_hash}/peers|trackers|piece-availability`
  - `POST /api/v1/executor` (unified typed command routing for `tor.*`, `msg.*`, `xet.*`, `ipfs.*`, `config.*`)
  - `GET /api/v1/metrics` (Prometheus metrics stream)

For CLI equivalents of every dashboard operation, see the [btbt CLI Reference](btbt-cli.md).
