# Tor Onion Routing & v3 Hidden Services

ccBitTorrent provides first-class, defense-in-depth **Tor onion routing**, **cryptographic SOCKS5 stream isolation**, **34-byte compact `.onion` Peer Exchange (PEX)**, and **ControlPort-provisioned v3 `.onion` hidden service seeding** so swarms and chatrooms can operate without exposing clearnet IP addresses or DNS queries.

![Tor Onion Routing, Zero-Leak Guard & v3 Hidden Service Architecture](../assets/screenshots/diagrams/tor-onion-architecture.png)

---

## Key Capabilities

- **Zero-Leak Privacy Modes (`TorAnonymityGuard`)**: Strict runtime firewall (`ccbt/security/tor_guard.py`) that blocks UDP trackers, Mainline DHT, uTP, Local Peer Discovery (LPD), UPnP/NAT-PMP port mapping, WebRTC, and loopback/link-local SSRF tracker redirects whenever strict Tor routing is active.
- **Per-Swarm & Per-Room Circuit Isolation (`TorIsolationManager`)**: Uses SOCKS5 username/password credential isolation (`IsolateSOCKSAuth`) keyed with BLAKE3 per torrent `info_hash` or chatroom `room_id` (`ccbt/proxy/tor_dialer.py`) so Tor constructs separate circuits for unrelated swarms.
- **Remote DNS (`SOCKS5h` / `rdns=True`)**: All hostnames—including `.onion` trackers, clearnet HTTPS trackers, and blind relays—are resolved remotely inside the Tor network rather than via the OS resolver.
- **Tor v3 `.onion` Validation & Compact PEX**: Constant-time SHA3-256 checksum verification (`rend-spec-v3.txt`), automatic rejection of deprecated v2 `.onion` addresses, and 34-byte compact `.onion` peer exchange (`added.onion` / `dropped.onion`) with strict clearnet/onion cross-leak isolation (`ccbt/utils/onion.py`, `ccbt/extensions/pex.py`).
- **Async Tor ControlPort & Hidden Service Seeding**: Supports `PROTOCOLINFO 1` auto-negotiation (`SAFECOOKIE`, `COOKIE`, `HASHEDPASSWORD`, `NULL`), `SIGNAL NEWNYM` circuit rotation, and automated `ADD_ONION` / `DEL_ONION` v3 hidden service provisioning (`ccbt/proxy/tor_controller.py`).

---

## Privacy Modes

Configure `privacy_mode` under `[tor]` in `ccbt.toml` or via `btbt tor enable --mode <mode>`:

| Mode | Outbound Traffic | Clearnet UDP / DHT / uTP / LPD / NAT | Inbound TCP Seeding | Best For |
| :--- | :--- | :--- | :--- | :--- |
| `disabled` | Direct clearnet (or standard `[proxy]`) | Allowed per `[network]` / `[discovery]` | Normal configured bind | Maximum clearnet speed when anonymity is not required |
| `tor_strict` | **100% via Tor SOCKS5h** (`.onion` + exit-routed HTTP/TCP peers) | **Hard-blocked** by `TorAnonymityGuard` | Disabled unless `enable_onion_seeding = true` (then bound strictly to `127.0.0.1`) | Anonymous downloading & `.onion` seeding with zero clearnet IP/DNS leaks |
| `tor_onion_only` | **`.onion` targets exclusively** (clearnet peers & trackers rejected) | **Hard-blocked** by `TorAnonymityGuard` | `127.0.0.1` loopback only when `enable_onion_seeding = true` | High-security air-gapped `.onion` swarms and private `OnionRoomHub` chatrooms |
| `tor_hybrid` | `.onion` peers/trackers dial via Tor; clearnet uses normal transport | Allowed for clearnet swarms; isolated from `.onion` PEX | Normal + optional `.onion` service | Bridging clearnet torrents while participating in `.onion` trackers/peers |

!!! warning "Why UDP, DHT, uTP, and NAT Mapping Are Blocked in Strict Modes"
    Tor's SOCKS5 transport carries TCP streams only. Allowing BEP 15 UDP trackers, Mainline Kademlia DHT, uTP, SSDP/UPnP, or WebRTC STUN candidates alongside Tor would immediately leak your real public IP outside the Tor tunnel. `TorAnonymityGuard` enforces these blocks automatically in both `tor_strict` and `tor_onion_only` modes regardless of individual `[discovery]` or `[nat]` toggles.

---

## Preparing Your Local Tor Daemon (`torrc`)

Ensure a local `tor` daemon (or Tor Browser bundle port) exposes `SocksPort` with `IsolateSOCKSAuth` (enabled by default in modern Tor) and, if you want automated v3 `.onion` seeding or `NEWNYM` circuit rotation, `ControlPort`:

```ini
# /etc/tor/torrc (or %APPDATA%\tor\torrc on Windows)
SocksPort 127.0.0.1:9050 IsolateSOCKSAuth
ControlPort 127.0.0.1:9051
CookieAuthentication 1
CookieAuthFileGroupReadable 1
```

---

## CLI Workflow (`btbt tor`)

![btbt tor CLI Status and Circuit Rotation](../assets/screenshots/cli/cli-tor-status.png)

### Inspect Active Tor Posture

```bash
uv run btbt tor status
```

### Enable Tor Strict or Onion-Only Routing

```bash
# Enable zero-leak Tor routing with per-swarm stream isolation
uv run btbt tor enable --mode tor_strict --socks-host 127.0.0.1 --socks-port 9050

# Restrict all tracker and peer connections strictly to v3 .onion endpoints
uv run btbt tor enable --mode tor_onion_only --onion-seeding
```

### Provision & Remove v3 `.onion` Hidden Services

```bash
# Provision an ephemeral Ed25519 v3 .onion hidden service forwarding virtual port 6881 -> local 127.0.0.1:6881
uv run btbt tor onion-add --virtual-port 6881 --target-port 6881

# Tear down an active hidden service via ControlPort DEL_ONION
uv run btbt tor onion-del <56-char-service-id>
```

### Rotate Circuits (`SIGNAL NEWNYM`)

```bash
# Signals Tor ControlPort NEWNYM and bumps TorIsolationManager credential epoch
uv run btbt tor newnym
```

### Disable Tor Mode

```bash
uv run btbt tor disable
```

---

## Bitonic TUI Configuration & `.onion` Peer Inspection

In Bitonic (`uv run bitonic`), open the **Messenger -> Settings & Secure Relay** tab (or **Preferences -> Messenger & Relay**) to toggle Tor Onion Routing, select your privacy mode (`tor_strict`, `tor_onion_only`, `tor_hybrid`), configure SOCKS5h/ControlPort ports, and rotate circuits live:

![Bitonic Tor Onion Routing & Stream Isolation Settings](../assets/screenshots/tui/messenger-tor-settings.png)

Active `.onion` swarms and Tor v3 peers appear directly in the **Per-Torrent Inspector** alongside clearnet or TLS-authenticated peers:

![Bitonic Per-Torrent Inspector with .onion Swarm](../assets/screenshots/tui/per-torrent-inspector.png)

---

## `ccbt.toml` Configuration Reference

```toml
[tor]
enabled = true
socks_host = "127.0.0.1"
socks_port = 9050
# Privacy posture: "disabled" | "tor_strict" | "tor_onion_only" | "tor_hybrid"
privacy_mode = "tor_strict"
# Circuit isolation scope: "per_swarm" | "per_subsystem" | "single_circuit"
stream_isolation = "per_swarm"

# Optional Tor ControlPort for v3 .onion seeding, OnionRoomHub, and NEWNYM rotation
control_enabled = true
control_host = "127.0.0.1"
control_port = 9051
control_cookie_path = ""       # Auto-discovered via PROTOCOLINFO 1 when empty
control_password = ""          # Optional fallback when CookieAuthentication is disabled

# Hidden service seeding (binds local TCP listener strictly to 127.0.0.1)
enable_onion_seeding = true
onion_virtual_port = 6881
onion_private_key_blob = ""    # Leave empty for ephemeral Ed25519-V3 key or persist blob
onion_hostname = ""            # Populated automatically after ADD_ONION
```

!!! tip "Using Non-Tor SOCKS5/HTTP Proxies for Peer Connections"
    If you use a standard `[proxy]` configuration rather than `[tor]`, `proxy.proxy_for_peers = true` is honoured across `AsyncPeerConnection`, `ConnectionPool`, and `SSLPeerConnection` so peer traffic obeys your proxy routing policy consistently.

---

## Protocol Details: 34-Byte Compact `.onion` PEX

Standard BEP 11 Peer Exchange (`added` / `added6`) encodes 6-byte IPv4 or 18-byte IPv6 endpoints and cannot represent 56-character Tor v3 `.onion` addresses. ccBitTorrent extends BEP 11 cleanly while remaining 100% interoperable with legacy peers:

1. **Encoding (`ccbt/utils/onion.py`)**: Decodes the 56-char base32 `.onion` address, verifies the `"\\.onion checksum"` SHA3-256 digest and version byte `0x03` in constant time, and packs `[32-byte Ed25519 pubkey || 2-byte big-endian port]` = **34 bytes per peer** into `added.onion` / `added.onion.f` / `dropped.onion`.
2. **Cross-Network Leak Isolation (`ccbt/extensions/pex.py`)**:
   - Clearnet IPv4/IPv6 peers are **never** advertised to `.onion` peers when operating in strict Tor modes.
   - Private `.onion` endpoints are **never** leaked into clearnet PEX gossip unless explicitly permitted by policy.

---

## Related Documentation

- [P2P Messenger & Multiuser `.onion` Chatrooms](messenger.md)
- [btbt CLI Reference](btbt-cli.md)
- [Configuration Guide](configuration.md)
- [Architecture Overview](architecture.md)
