# Getting Started

Welcome to **ccBitTorrent**! This guide walks you through installing the client, starting the background daemon, launching the **Bitonic** terminal dashboard, and running your first clearnet, **Tor `.onion`**, **BEP XET**, **IPFS**, and **E2EE Messenger** workflows.

![Bitonic Live Split-Pane Dashboard](../assets/screenshots/tui/dashboard-overview.png)

---

## Installation

### Prerequisites

- **Python 3.10+** (Python 3.12 recommended)
- **[UV](https://astral.sh/uv)** package manager
- *(Optional)* Local `tor` daemon (`SocksPort 9050`, `ControlPort 9051`) for Tor routing and v3 `.onion` hidden services
- *(Optional)* Local Kubo IPFS node (`127.0.0.1:5001`) — ccBitTorrent also includes an embedded local CIDv1 fallback store and HTTPS gateway client

### Install UV & ccBitTorrent

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (PowerShell)
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Install from PyPI or from source:

```bash
# From PyPI
uv pip install ccbittorrent

# Or editable install from source
git clone https://github.com/ccBittorrent/ccbt.git
cd ccbt
uv sync
```

---

## Step 1: Start the Daemon & Launch Bitonic {#start-daemon}

Running the background daemon lets **Bitonic** and `btbt` CLI commands share live state seamlessly over loopback IPC + WebSocket:

```bash
# Start daemon in background
uv run btbt daemon start

# Verify daemon health
uv run btbt daemon status

# Launch the Bitonic TUI dashboard
uv run bitonic
```

Inside Bitonic, press `i` to open **Quick Add** (`magnet:?`, `.torrent`, `tonic?:`, or `ipfs://`), `o` for the **11-step Advanced Add Wizard**, or `F2` for the **Unified Navigation Menu**:

![Bitonic Quick Add Modal](../assets/screenshots/tui/quick-add-modal.png)

---

## Step 2: Download a Torrent or Magnet {#download-torrent}

```bash
# Download from a .torrent file
uv run btbt download ubuntu-24.04.2-desktop-amd64.iso.torrent

# Download from a magnet URI (v1 btih or BEP 52 v2 btmh)
uv run btbt magnet "magnet:?xt=urn:btih:..."

# Interactive file selection & bandwidth caps
uv run btbt magnet "magnet:?xt=urn:btih:..." --interactive --select-files
uv run btbt download movie.torrent --download-limit 4096 --upload-limit 1024 --resume
```

---

## Step 3: Anonymous Tor Routing & `.onion` Seeding {#tor-quick-start}

Route all peer and tracker traffic through Tor with zero UDP/DHT/DNS leaks and per-swarm SOCKS5 stream isolation:

```bash
# Enable strict zero-leak Tor mode via 127.0.0.1:9050
uv run btbt tor enable --mode tor_strict --socks-port 9050

# Provision a v3 .onion hidden service via ControlPort 9051 for anonymous seeding
uv run btbt tor onion-add --virtual-port 6881 --target-port 6881

# Check active guardrails and rotate circuits
uv run btbt tor status
uv run btbt tor newnym
```

See the full [Tor & Onion Anonymity Guide](tor-anonymity.md) for `tor_onion_only`, `tor_hybrid`, and `.onion` PEX details.

---

## Step 4: Share a Deduplicated BEP XET Workspace {#xet-quick-start}

BEP XET (`xet-blake3-gearhash-lz4:v2`) syncs live folders across peers with 64 KiB Gearhash content-defined chunking and optional private custom magic isolation:

```bash
# Enable XET (and optionally configure private custom_keyed magic)
uv run ccbt xet enable
uv run btbt xet magic --mode custom_keyed --secret "team-alpha-shared-secret"

# Create a .tonic descriptor + shareable tonic?: URI and start syncing
uv run btbt tonic create ./my-project --generate-link
uv run btbt tonic sync ./my-project.tonic --output ./my-project

# Join from a shareable tonic?: link on another machine
uv run btbt tonic sync "tonic?:xt=urn:xet:..." --output ./joined-workspace
uv run btbt tonic status ./joined-workspace
```

See [BEP XET](bep_xet.md) for full protocol and custom magic documentation.

---

## Step 5: End-to-End Encrypted P2P Chat & `.onion` Rooms {#messenger-quick-start}

Collaborate over forward-secret 1:1 DMs, multiuser Sender-Key chatrooms, or self-hosted Tor `.onion` room hubs:

```bash
# Inspect your Ed25519 public key and 8-group Safety Fingerprint
uv run btbt msg identity

# Create an E2EE multiuser room (add --type onion_hub --host-onion-hub for Tor hidden service hosting)
uv run btbt msg room create "Ops Team" --topic "Release coordination"

# Generate a signed ccbt-room:// invite link and join from another node
uv run btbt msg room invite <room_id> --ttl 3600
uv run btbt msg room join "ccbt-room://v1/..."
```

See the [P2P Messenger & Chatrooms Guide](messenger.md) for RBAC moderation, epoch rotation on kick/ban, encrypted attachments, and slash commands.

---

## Step 6: Configure `ccbt.toml` {#configure}

Customize your deployment via `ccbt.toml` (auto-reloaded on save) or `btbt config`:

- Default template: [`ccbt.toml`](https://github.com/ccBittorrent/ccbt/blob/main/ccbt.toml)
- Environment overrides: [`env.example`](https://github.com/ccBittorrent/ccbt/blob/main/env.example)
- Full reference: [Configuration Guide](configuration.md)

!!! note "Windows Daemon Home Path Resolution"
    On Windows, daemon PID and state files resolve consistently through `_get_daemon_home_dir()` (`ccbt/daemon/daemon_manager.py`), including user profiles containing spaces. See [Configuration Guide — Windows Path Resolution](configuration.md#daemon-home-dir).
