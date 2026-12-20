"""Comprehensive unit & loopback integration tests for Tor v3 .onion, PEX isolation,
TorAnonymityGuard leak prevention, TorIsolationManager, and TorController ControlPort."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
from pathlib import Path

import pytest

from ccbt.discovery.pex import AsyncPexManager
from ccbt.extensions.manager import ExtensionManager
from ccbt.extensions.pex import PEXPeer, PeerExchange
from ccbt.models import Config, ProxyConfig, TorConfig
from ccbt.proxy.tor_controller import TorController
from ccbt.proxy.tor_dialer import (
    TorIsolationManager,
    resolve_effective_proxy,
    should_use_proxy_for_peer,
)
from ccbt.security.tor_guard import TorAnonymityGuard, TorLeakBlockedError
from ccbt.utils.onion import (
    decode_compact_onion_peer,
    ed25519_pubkey_from_onion,
    encode_compact_onion_peer,
    is_onion_host,
    is_valid_v3_onion,
    normalize_onion_host,
    onion_from_ed25519_pubkey,
)


def test_tor_v3_onion_codec_and_validation() -> None:
    """Verify Tor v3 rend-spec-v3.txt SHA3-256 checksum & compact 34B peer codec."""
    pubkey = hashlib.sha256(b"ccbt-test-ed25519-pubkey").digest()
    onion = onion_from_ed25519_pubkey(pubkey)
    assert onion.endswith(".onion")
    assert len(onion) == 62  # 56 base32 chars + ".onion"
    assert is_onion_host(onion)
    assert is_valid_v3_onion(onion)
    assert normalize_onion_host(onion.upper()) == onion
    assert ed25519_pubkey_from_onion(onion) == pubkey

    # Reject deprecated 16-char v2 .onion addresses
    v2_onion = "3g2upl4pq6kufc4m.onion"
    assert is_onion_host(v2_onion)
    assert not is_valid_v3_onion(v2_onion)
    with pytest.raises(ValueError, match="v2"):
        normalize_onion_host(v2_onion)

    # Reject corrupted checksum in v3 .onion (char index 52 is inside checksum bytes 32..33)
    stem = onion[:-6]
    flipped_char = "b" if stem[52] != "b" else "c"
    tampered = stem[:52] + flipped_char + stem[53:] + ".onion"
    assert not is_valid_v3_onion(tampered)
    with pytest.raises(ValueError, match="checksum"):
        normalize_onion_host(tampered)

    # 34-byte compact .onion peer encoding roundtrip: encode_compact_onion_peer
    # returns 34 bytes for one (host, port) and decode_compact_onion_peer unpacks one 34B entry!
    pubkey2 = hashlib.sha256(b"ccbt-second-onion-peer").digest()
    onion2 = onion_from_ed25519_pubkey(pubkey2)
    packed1 = encode_compact_onion_peer(onion, 6881)
    packed2 = encode_compact_onion_peer(onion2, 16881)
    assert len(packed1) == 34 and len(packed2) == 34
    assert decode_compact_onion_peer(packed1) == (onion, 6881)
    assert decode_compact_onion_peer(packed2) == (onion2, 16881)


@pytest.mark.asyncio
async def test_bep11_pex_onion_no_crash_and_cross_network_isolation() -> None:
    """Ensure .onion peers never crash inet_aton/inet_pton and stay isolated from clearnet PEX."""
    onion = onion_from_ed25519_pubkey(hashlib.sha256(b"pex-onion-1").digest())
    onion_drop = onion_from_ed25519_pubkey(hashlib.sha256(b"pex-onion-2").digest())

    pex_ext = PeerExchange()
    peers_mixed = [
        PEXPeer(ip="203.0.113.10", port=6881, flags=0x01),
        PEXPeer(ip=onion, port=9881, flags=0x02),
    ]
    # Previously crashed with OSError in socket.inet_aton!
    v4_compact = pex_ext.encode_peers_list(peers_mixed, is_ipv6=False)
    assert len(v4_compact) == 6

    payload = pex_ext.encode_bep11_payload(
        added_peers=peers_mixed,
        dropped_peers=[PEXPeer(ip=onion_drop, port=9882, flags=0x00)],
    )
    # Backward-compatible 4-tuple preserved
    a4, a6, d4, d6 = pex_ext.decode_bep11_payload(payload)
    assert len(a4) == 1 and a4[0].ip == "203.0.113.10"
    assert a6 == [] and d4 == [] and d6 == []

    # Onion peers decoded cleanly
    ao, do = pex_ext.decode_bep11_onion_peers(payload)
    assert (
        len(ao) == 1
        and ao[0].ip == onion
        and ao[0].port == 9881
        and ao[0].flags == 0x02
    )
    assert len(do) == 1 and do[0].ip == onion_drop and do[0].port == 9882

    # Cross-network PEX leak isolation in AsyncPexManager._get_pex_peer_lists
    mgr = AsyncPexManager()

    async def _connected() -> list[tuple[str, int]]:
        return [("203.0.113.10", 6881), (onion, 9881)]

    mgr.get_connected_peers_callback = _connected
    clear_added_bytes, _ = await mgr._get_pex_peer_lists("203.0.113.99:6881")
    onion_added_bytes, _ = await mgr._get_pex_peer_lists(f"{onion_drop}:9881")

    clear_v4, _, _, _ = pex_ext.decode_bep11_payload(clear_added_bytes)
    clear_onions, _ = pex_ext.decode_bep11_onion_peers(clear_added_bytes)
    onion_v4, _, _, _ = pex_ext.decode_bep11_payload(onion_added_bytes)
    onion_onions, _ = pex_ext.decode_bep11_onion_peers(onion_added_bytes)

    # Clearnet peer ONLY receives clearnet peer; .onion peer ONLY receives .onion peer!
    assert [p.ip for p in clear_v4] == ["203.0.113.10"]
    assert clear_onions == []
    assert onion_v4 == []
    assert [p.ip for p in onion_onions] == [onion]


@pytest.mark.asyncio
async def test_extension_manager_handle_pex_decodes_onion_peers() -> None:
    """Verify ExtensionManager.handle_pex_message forwards compact .onion peers to PeerExchange."""
    onion = onion_from_ed25519_pubkey(hashlib.sha256(b"ext-mgr-onion").digest())
    pex_ext = PeerExchange()
    payload = pex_ext.encode_bep11_payload(
        added_peers=[PEXPeer(ip=onion, port=7777, flags=0x01)]
    )
    ext_mgr = ExtensionManager()
    await ext_mgr.start()
    captured: list[list[PEXPeer]] = []

    async def _capture_added(_peer_id: str, peers: list[PEXPeer]) -> None:
        captured.append(peers)

    ext_mgr.extensions["pex"].handle_added_peers = _capture_added  # type: ignore[method-assign]
    await ext_mgr.handle_pex_message("peer-1", 0, payload)
    await ext_mgr.stop()
    assert len(captured) == 1
    assert captured[0][0].ip == onion
    assert captured[0][0].port == 7777


def test_tor_anonymity_guard_leak_prevention_matrix() -> None:
    """Verify strict leak blocking across UDP, DHT, uTP, LPD, NAT, SSRF, and announce params."""
    onion = onion_from_ed25519_pubkey(hashlib.sha256(b"guard-self-onion").digest())
    cfg = Config()
    cfg.tor = TorConfig(
        enabled=True,
        privacy_mode="tor_strict",
        enable_onion_seeding=True,
        onion_virtual_port=16881,
    )
    assert TorAnonymityGuard.is_strict_anonymous(cfg)
    assert not TorAnonymityGuard.allows_udp_trackers(cfg)
    assert not TorAnonymityGuard.allows_dht(cfg)
    assert not TorAnonymityGuard.allows_utp(cfg)
    assert not TorAnonymityGuard.allows_lpd_and_multicast(cfg)
    assert not TorAnonymityGuard.allows_nat_mapping(cfg)
    assert not TorAnonymityGuard.allows_webrtc(cfg)
    assert TorAnonymityGuard.resolve_tcp_bind_interface(cfg) == "127.0.0.1"
    assert (
        TorAnonymityGuard.get_effective_user_agent(cfg, "ccBitTorrent/9.9")
        == "BitTorrent/7.10.5"
    )

    # Outbound-only mode disables listening completely
    cfg.tor.enable_onion_seeding = False
    assert TorAnonymityGuard.resolve_tcp_bind_interface(cfg) is None

    # Tracker URL enforcement: UDP blocked, localhost SSRF blocked, HTTPS & .onion allowed
    ok_udp, _ = TorAnonymityGuard.check_tracker_url_allowed(
        "udp://tracker.opentrackr.org:1337/announce", cfg
    )
    assert not ok_udp
    ok_lo, _ = TorAnonymityGuard.check_tracker_url_allowed(
        "http://127.0.0.1:8080/announce", cfg
    )
    assert not ok_lo
    ok_https, _ = TorAnonymityGuard.check_tracker_url_allowed(
        "https://tracker.example.org/announce", cfg
    )
    assert ok_https
    ok_onion, _ = TorAnonymityGuard.check_tracker_url_allowed(
        f"http://{onion}/announce", cfg
    )
    assert ok_onion

    # Sanitize announce params: advertise .onion host when available, else port=0
    params_with_onion = TorAnonymityGuard.sanitize_announce_params(
        {"port": 6881, "ip": "198.51.100.7"}, cfg, active_onion_host=onion
    )
    assert params_with_onion["ip"] == onion
    assert params_with_onion["port"] == 16881

    params_outbound_only = TorAnonymityGuard.sanitize_announce_params(
        {"port": 6881, "ip": "198.51.100.7"}, cfg, active_onion_host=None
    )
    assert "ip" not in params_outbound_only
    assert params_outbound_only["port"] == 0

    # tor_onion_only rejects clearnet peers & clearnet trackers!
    cfg.tor.privacy_mode = "tor_onion_only"
    with pytest.raises(TorLeakBlockedError):
        TorAnonymityGuard.check_host_allowed("203.0.113.5", cfg)
    ok_clear, _ = TorAnonymityGuard.check_tracker_url_allowed(
        "https://tracker.example.org/announce", cfg
    )
    assert not ok_clear
    TorAnonymityGuard.check_host_allowed(onion, cfg)


def test_tor_isolation_manager_and_proxy_for_peers_resolution() -> None:
    """Verify IsolateSOCKSAuth per-swarm circuit isolation & ProxyConfig.proxy_for_peers."""
    iso = TorIsolationManager()
    u1, p1 = iso.derive_credentials(
        "per_swarm", purpose="peer", isolation_key="swarm-aaa"
    )
    u2, p2 = iso.derive_credentials(
        "per_swarm", purpose="peer", isolation_key="swarm-bbb"
    )
    assert (u1, p1) != (u2, p2)
    assert iso.derive_credentials(
        "per_swarm", purpose="peer", isolation_key="swarm-aaa"
    ) == (u1, p1)
    # Rotates cleanly on NEWNYM / rotate_all
    gen = iso.rotate_all()
    assert gen == 1
    assert iso.derive_credentials(
        "per_swarm", purpose="peer", isolation_key="swarm-aaa"
    ) != (u1, p1)

    onion = onion_from_ed25519_pubkey(hashlib.sha256(b"dialer-onion").digest())
    cfg_hybrid = Config()
    cfg_hybrid.tor = TorConfig(enabled=True, privacy_mode="tor_hybrid", socks_port=9150)
    assert should_use_proxy_for_peer(cfg_hybrid, onion) is True
    assert should_use_proxy_for_peer(cfg_hybrid, "203.0.113.10") is False
    target_onion = resolve_effective_proxy(
        cfg_hybrid, onion, purpose="peer", isolation_key="ih-1"
    )
    assert target_onion is not None
    assert target_onion.port == 9150
    assert target_onion.rdns is True
    assert target_onion.username is not None

    # Generic ProxyConfig.proxy_for_peers fix
    cfg_proxy = Config()
    cfg_proxy.proxy = ProxyConfig(
        enable_proxy=True,
        proxy_host="10.0.0.2",
        proxy_port=1080,
        proxy_type="socks5",
        proxy_for_peers=True,
        proxy_bypass_list=["192.168.1.10"],
    )
    assert should_use_proxy_for_peer(cfg_proxy, "203.0.113.10") is True
    assert should_use_proxy_for_peer(cfg_proxy, "192.168.1.10") is False


class _MockTorControlServer:
    """Minimal spec-accurate Tor ControlPort server supporting SAFECOOKIE, ADD_ONION & NEWNYM."""

    def __init__(self, cookie_path: Path) -> None:
        self.cookie_bytes = os.urandom(32)
        cookie_path.write_bytes(self.cookie_bytes)
        self.cookie_path = cookie_path
        self.server: asyncio.AbstractServer | None = None
        self.port: int = 0
        self.created_onions: dict[str, str] = {}
        self.newnym_count = 0

    async def start(self) -> None:
        self.server = await asyncio.start_server(
            self._handle_client, host="127.0.0.1", port=0
        )
        self.port = int(self.server.sockets[0].getsockname()[1])

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        client_nonce = b""
        server_nonce = os.urandom(32)
        authenticated = False
        try:
            while not reader.at_eof():
                raw = await reader.readline()
                if not raw:
                    break
                line = raw.decode("utf-8").strip()
                if line == "PROTOCOLINFO 1":
                    escaped = str(self.cookie_path).replace("\\", "\\\\")
                    writer.write(
                        f"250-PROTOCOLINFO 1\r\n"
                        f'250-AUTH METHODS=COOKIE,SAFECOOKIE COOKIEFILE="{escaped}"\r\n'
                        f'250-VERSION Tor="0.4.8.12"\r\n'
                        f"250 OK\r\n".encode("utf-8")
                    )
                elif line.startswith("AUTHCHALLENGE SAFECOOKIE "):
                    client_nonce = bytes.fromhex(line.split()[-1])
                    s_hash = (
                        hmac.new(
                            b"Tor safe cookie authentication server-to-controller hash",
                            self.cookie_bytes + client_nonce + server_nonce,
                            hashlib.sha256,
                        )
                        .hexdigest()
                        .upper()
                    )
                    writer.write(
                        f"250 AUTHCHALLENGE SERVERHASH={s_hash} "
                        f"SERVERNONCE={server_nonce.hex().upper()}\r\n".encode("utf-8")
                    )
                elif line.startswith("AUTHENTICATE"):
                    c_hash_expected = (
                        hmac.new(
                            b"Tor safe cookie authentication controller-to-server hash",
                            self.cookie_bytes + client_nonce + server_nonce,
                            hashlib.sha256,
                        )
                        .hexdigest()
                        .upper()
                    )
                    got = line.split()[1].strip('"').upper()
                    if got == c_hash_expected:
                        authenticated = True
                        writer.write(b"250 OK\r\n")
                    else:
                        writer.write(b"515 Bad authentication\r\n")
                elif not authenticated and line != "QUIT":
                    writer.write(b"514 Authentication required\r\n")
                elif line.startswith("ADD_ONION "):
                    parts = line.split()
                    key_spec = parts[1]
                    seed = (
                        b"persisted:" + key_spec.encode("utf-8")
                        if not key_spec.startswith("NEW:")
                        else os.urandom(32)
                    )
                    pk = hashlib.sha256(seed).digest()
                    svc_id = onion_from_ed25519_pubkey(pk)[:-6]
                    self.created_onions[svc_id] = key_spec
                    resp = f"250-ServiceID={svc_id}\r\n"
                    if key_spec.startswith("NEW:"):
                        resp += "250-PrivateKey=ED25519-V3:mock_secret_blob_xyz\r\n"
                    resp += "250 OK\r\n"
                    writer.write(resp.encode("utf-8"))
                elif line.startswith("DEL_ONION "):
                    svc_id = line.split()[1]
                    self.created_onions.pop(svc_id, None)
                    writer.write(b"250 OK\r\n")
                elif line == "SIGNAL NEWNYM":
                    self.newnym_count += 1
                    writer.write(b"250 OK\r\n")
                elif line.startswith("GETINFO "):
                    writer.write(
                        b"250-version=0.4.8.12\r\n"
                        b"250-status/bootstrap-phase=NOTICE BOOTSTRAP PROGRESS=100 TAG=done\r\n"
                        b"250-status/circuit-established=1\r\n"
                        b"250 OK\r\n"
                    )
                elif line == "QUIT":
                    writer.write(b"250 closing connection\r\n")
                    break
                await writer.drain()
        finally:
            writer.close()


@pytest.mark.asyncio
async def test_tor_controller_safecookie_add_del_onion_and_newnym(
    tmp_path: Path,
) -> None:
    """Verify full async TorController SAFECOOKIE auth, ADD_ONION, DEL_ONION, and NEWNYM."""
    mock_tor = _MockTorControlServer(tmp_path / "control_auth_cookie")
    await mock_tor.start()
    ctrl = TorController(host="127.0.0.1", port=mock_tor.port)
    try:
        await ctrl.connect()
        status = await ctrl.get_status()
        assert status["connected"] is True
        assert status["circuit_established"] is True
        assert "PROGRESS=100" in status["bootstrap_phase"]

        handle = await ctrl.add_onion_service(
            16881, virtual_port=6881, purpose="bittorrent"
        )
        assert is_valid_v3_onion(handle.onion_host)
        assert handle.private_key_blob == "mock_secret_blob_xyz"

        # Persisted key re-add yields deterministic .onion service ID
        handle2 = await ctrl.add_onion_service(
            16882,
            virtual_port=6881,
            private_key_blob="saved_blob",
        )
        handle3 = await ctrl.add_onion_service(
            16883,
            virtual_port=6881,
            private_key_blob="saved_blob",
        )
        assert handle2.onion_host == handle3.onion_host

        # NEWNYM respects 10s cooldown unless force=True
        r1 = await ctrl.rotate_circuits()
        assert r1["rotated"] is True
        r2 = await ctrl.rotate_circuits()
        assert r2["rotated"] is False
        r3 = await ctrl.rotate_circuits(force=True)
        assert r3["rotated"] is True
        assert mock_tor.newnym_count == 2

        removed = await ctrl.remove_onion_service(handle.service_id)
        assert removed is True
    finally:
        await ctrl.close()
        await mock_tor.stop()
