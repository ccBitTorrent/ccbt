"""Comprehensive tests for XET Magic Profiles, E2EE P2P Messenger, Blind Secure Relay,
Encrypted Attachments (Inline/CAS/IPFS), Live XET File Updates, CLI, and Settings Tab UI.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from ccbt.cli.msg_commands import msg_group
from ccbt.cli.xet_commands import xet as xet_group
from ccbt.core.tonic import TonicFile
from ccbt.executor.executor import UnifiedCommandExecutor
from ccbt.executor.session_adapter import LocalSessionAdapter
from ccbt.extensions.messenger import MSG_ACK, MessengerExtension
from ccbt.extensions.xet_handshake import XetHandshakeExtension
from ccbt.messenger.relay import LoopbackRelayHub
from ccbt.messenger.service import P2PMessengerService
from ccbt.messenger.store import EncryptedMessageStore
from ccbt.models import Config, XetFileMetadata, XetTorrentMetadata
from ccbt.protocols.ipfs import IPFSProtocol
from ccbt.security.key_manager import Ed25519KeyManager
from ccbt.security.messaging import (
    MessengerCryptoV2,
    SecureEnvelopeV2,
    SecureMessageError,
    SecureMessaging,
)
from ccbt.storage.xet_chunking import GearhashChunker
from ccbt.storage.xet_hashing import XetHasher
from ccbt.storage.xet_magic import (
    HF_DEFAULT_PROFILE,
    HF_SHARD_HEADER_TAG,
    XetMagicProfile,
)
from ccbt.storage.xet_shard import FileInfo, XetShard, parse_shard
from ccbt.storage.xet_xorb import Xorb


# ---------------------------------------------------------------------------
# 1. Hugging Face XET Magic & Custom Private Magic Tests
# ---------------------------------------------------------------------------


def test_hf_default_magic_matches_upstream_bytes() -> None:
    """Default HF profile matches exact upstream xet-core v2 32-byte shard tag and version 0."""
    assert len(HF_SHARD_HEADER_TAG) == 32
    assert HF_SHARD_HEADER_TAG.startswith(b"HFRepoMetaData\x00")
    assert HF_DEFAULT_PROFILE.is_hf_compatible is True
    assert HF_DEFAULT_PROFILE.xorb_chunk_version == 0
    assert HF_DEFAULT_PROFILE.profile_id == "hf"

    shard = XetShard()
    shard.add_file_info(FileInfo(file_hash=b"\x11" * 32))
    raw_default = shard.serialize()
    raw_profile = shard.serialize(magic_profile=HF_DEFAULT_PROFILE)
    assert raw_default[:32] == HF_SHARD_HEADER_TAG
    assert raw_profile[:32] == HF_SHARD_HEADER_TAG
    parsed = parse_shard(raw_profile)
    assert len(parsed.files) == 1


def test_custom_header_and_custom_keyed_magic_isolation() -> None:
    """Custom magic isolates shard headers, XORB chunk versions, Gearhash cuts, and handshakes."""
    raw_hex = "0x" + ("ab" * 32)
    prof_hdr = XetMagicProfile.from_custom_magic(raw_hex, mode="custom_header")
    assert prof_hdr.is_hf_compatible is False
    assert prof_hdr.shard_header_tag == bytes.fromhex("ab" * 32)
    assert 0x81 <= prof_hdr.xorb_chunk_version <= 0xFF

    prof_keyed = XetMagicProfile.from_custom_magic(
        "team-alpha-super-secret", mode="custom_keyed"
    )
    prof_wrong = XetMagicProfile.from_custom_magic(
        "team-beta-different-secret", mode="custom_keyed"
    )

    # 1. Shard header byte-0 rejection under HF or wrong profile
    shard = XetShard()
    shard.add_file_info(FileInfo(file_hash=b"\x22" * 32))
    custom_shard_bytes = shard.serialize(magic_profile=prof_keyed)
    assert custom_shard_bytes[:32] != HF_SHARD_HEADER_TAG

    with pytest.raises(ValueError, match="invalid shard header tag"):
        parse_shard(custom_shard_bytes)
    with pytest.raises(ValueError, match="invalid shard header tag"):
        parse_shard(custom_shard_bytes, magic_profile=prof_wrong)
    parsed_ok = parse_shard(custom_shard_bytes, magic_profile=prof_keyed)
    assert len(parsed_ok.files) == 1

    # 2. XORB custom version roundtrip & mismatch rejection
    payload = b"Confidential dataset chunk payload " * 600
    xorb = Xorb()
    ch = XetHasher.compute_chunk_hash(payload, magic_profile=prof_keyed)
    xorb.add_chunk(ch, payload)
    xorb_bytes = xorb.serialize(compress=True, magic_profile=prof_keyed)
    with pytest.raises(ValueError, match="unsupported xorb chunk version"):
        Xorb.deserialize(xorb_bytes)
    restored_xorb = Xorb.deserialize(xorb_bytes, magic_profile=prof_keyed)
    assert restored_xorb.get_chunk_by_hash(ch) == payload

    # 3. Gearhash table permutation + keyed BLAKE3 isolation
    large_blob = bytes((i * 73 + 19) % 256 for i in range(180_000))
    hf_chunker = GearhashChunker()
    keyed_chunker = GearhashChunker(magic_profile=prof_keyed)
    assert keyed_chunker.gear_table != hf_chunker.gear_table
    keyed_chunks = keyed_chunker.chunk_buffer(large_blob)
    assert b"".join(keyed_chunks) == large_blob
    assert XetHasher.compute_chunk_hash(large_blob[:1024]) != XetHasher.compute_chunk_hash(
        large_blob[:1024], magic_profile=prof_keyed
    )

    # 4. TonicFile custom suite & magic_profile_id metadata
    tonic = TonicFile()
    meta = XetTorrentMetadata(
        chunk_hashes=[ch],
        file_metadata=[
            XetFileMetadata(
                file_path="secret.bin",
                file_hash=b"\x33" * 32,
                total_size=len(payload),
                chunk_hashes=[ch],
                xorb_refs=[],
            )
        ],
        piece_metadata=[],
        xorb_hashes=[],
    )
    tonic_bytes = tonic.create("vault", meta, magic_profile=prof_keyed)
    parsed_tonic = tonic.parse_bytes(tonic_bytes)
    assert parsed_tonic["magic_profile_id"] == prof_keyed.profile_id
    assert prof_keyed.profile_id in parsed_tonic["suite"]

    # 5. Zero-knowledge XetHandshakeExtension proof verification & mismatch rejection
    ws_id = b"\x44" * 32
    ext_a = XetHandshakeExtension(
        workspace_id=ws_id, magic_profile=prof_keyed, reject_magic_mismatch=True
    )
    ext_b = XetHandshakeExtension(
        workspace_id=ws_id, magic_profile=prof_keyed, reject_magic_mismatch=True
    )
    ext_intruder = XetHandshakeExtension(
        workspace_id=ws_id, magic_profile=prof_wrong, reject_magic_mismatch=True
    )
    ext_hf = XetHandshakeExtension(
        workspace_id=ws_id, magic_profile=HF_DEFAULT_PROFILE, reject_magic_mismatch=True
    )

    hs_a = ext_a.encode_handshake()
    decoded_by_b = ext_b.decode_handshake("peer-a", hs_a)
    assert decoded_by_b is not None
    assert decoded_by_b["magic_verified"] is True

    # Intruder with wrong secret or default HF node is rejected cleanly
    assert ext_intruder.decode_handshake("peer-a", hs_a) is None
    assert ext_hf.decode_handshake("peer-a", hs_a) is None


# ---------------------------------------------------------------------------
# 2. MessengerCryptoV2, Forward Secrecy, Tamper AAD & Room Sender Keys
# ---------------------------------------------------------------------------


def test_messenger_crypto_v1_and_v2_forward_secrecy_aad_replay_and_rooms(
    tmp_path: Path,
) -> None:
    """Verify v1 compatibility AND v2 ephemeral X25519, AAD tamper rejection, replay & Sender Keys."""
    km_alice = Ed25519KeyManager(key_dir=tmp_path / "alice_keys")
    km_bob = Ed25519KeyManager(key_dir=tmp_path / "bob_keys")
    km_carol = Ed25519KeyManager(key_dir=tmp_path / "carol_keys")
    km_alice.get_or_create_keypair()
    km_bob.get_or_create_keypair()
    km_carol.get_or_create_keypair()

    # Legacy v1 still works
    v1_alice = SecureMessaging(km_alice)
    v1_bob = SecureMessaging(km_bob)
    m_v1 = v1_alice.encrypt_message(b"legacy v1 ping", km_bob.get_public_key_bytes())
    assert v1_bob.decrypt_message(m_v1) == b"legacy v1 ping"

    # Hardened v2 1:1 (ChaCha20-Poly1305 + AES-256-GCM)
    c_alice = MessengerCryptoV2(km_alice, cipher_suite="chacha20_poly1305")
    c_bob = MessengerCryptoV2(km_bob, cipher_suite="chacha20_poly1305")
    c_carol = MessengerCryptoV2(km_carol, cipher_suite="aes_256_gcm")

    env1 = c_alice.encrypt_direct_envelope(
        b"hello bob #1", km_bob.get_public_key_bytes(), room_id="dm-ab"
    )
    env2 = c_alice.encrypt_direct_envelope(
        b"hello bob #2", km_bob.get_public_key_bytes(), room_id="dm-ab", cipher_suite="aes_256_gcm"
    )
    # Ephemeral public keys differ on every single envelope!
    assert env1.ephemeral_public_key is not None
    assert env2.ephemeral_public_key is not None
    assert env1.ephemeral_public_key != env2.ephemeral_public_key

    assert c_bob.decrypt_direct_envelope(env1) == b"hello bob #1"
    assert c_bob.decrypt_direct_envelope(env2) == b"hello bob #2"

    # Replay detection rejects duplicate envelope
    with pytest.raises(SecureMessageError, match="Replay detected"):
        c_bob.decrypt_direct_envelope(env1)

    # Header AAD tampering fails signature / AEAD verification
    tampered = SecureEnvelopeV2.from_dict(env2.to_dict())
    tampered.room_id = "hijacked-room"
    with pytest.raises(SecureMessageError):
        c_bob.decrypt_direct_envelope(tampered, check_replay=False)

    # Multi-peer room Sender Key encryption & decryption
    sk_alice = c_alice.get_or_create_own_sender_key("room-team")
    c_bob.register_peer_sender_key("room-team", km_alice.get_public_key_bytes(), sk_alice)
    c_carol.register_peer_sender_key(
        "room-team", km_alice.get_public_key_bytes(), sk_alice
    )
    room_env = c_alice.encrypt_room_envelope(b"team broadcast!", "room-team")
    assert c_bob.decrypt_room_envelope(room_env) == b"team broadcast!"
    assert c_carol.decrypt_room_envelope(room_env) == b"team broadcast!"


def test_encrypted_message_store_at_rest_confidentiality(tmp_path: Path) -> None:
    """SQLite database encrypts payloads at rest with AES-256-GCM (no plaintext in file)."""
    db_file = tmp_path / "vault.db"
    secret_phrase = "SUPER_CONFIDENTIAL_LAUNCH_CODE_99481"
    store = EncryptedMessageStore(
        db_file, master_secret=b"\x77" * 32, encrypt_at_rest=True
    )
    store.save_message(
        msg_id="m-secret",
        room_id="r1",
        sender_pk="a" * 64,
        recipient_pk="b" * 64,
        ts=100.0,
        direction="outbound",
        transport="secure_relay",
        status="relayed",
        content_type="application/json",
        payload={"type": "chat.text", "text": secret_phrase},
    )
    store.close()

    raw_sqlite_bytes = db_file.read_bytes()
    assert secret_phrase.encode("utf-8") not in raw_sqlite_bytes

    reopened = EncryptedMessageStore(
        db_file, master_secret=b"\x77" * 32, encrypt_at_rest=True
    )
    loaded = reopened.get_message("m-secret")
    assert loaded is not None
    assert loaded["payload"]["text"] == secret_phrase
    reopened.close()


# ---------------------------------------------------------------------------
# 3. End-to-End Messenger: Relay-Only Privacy, Encrypted Attachments & Live Files
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_e2e_messenger_blind_relay_privacy_attachments_and_live_xet_updates(
    tmp_path: Path,
) -> None:
    """Full 2-peer E2EE workflow covering BEP 10, Relay-Only privacy, CAS/IPFS attachments & Live XET updates."""
    LoopbackRelayHub.clear()

    # Shared embedded IPFS store so Alice & Bob can exchange encrypted CIDs offline
    shared_ipfs_dir = tmp_path / "shared_ipfs_repo"
    ipfs_alice = IPFSProtocol(
        enable_local_fallback=True, store_path=shared_ipfs_dir
    )
    ipfs_alice.activate_embedded()
    ipfs_bob = IPFSProtocol(
        enable_local_fallback=True, store_path=shared_ipfs_dir
    )
    ipfs_bob.activate_embedded()

    alice = P2PMessengerService(
        Config(), base_dir=tmp_path / "alice_msg", ipfs_protocol=ipfs_alice
    )
    bob = P2PMessengerService(
        Config(), base_dir=tmp_path / "bob_msg", ipfs_protocol=ipfs_bob
    )

    alice.add_contact(bob.public_key_hex, "Bob")
    bob.add_contact(alice.public_key_hex, "Alice")

    # 1. Test BEP 10 MessengerExtension wire framing & ACK
    ext_alice = MessengerExtension(alice)
    ext_bob = MessengerExtension(bob)
    hello = ext_alice.build_hello(alice.public_key_hex)
    await ext_bob.handle_frame("peer-alice", hello)
    assert ext_bob.peer_public_keys["peer-alice"] == alice.public_key_hex

    direct_calls = 0

    async def _direct_pipe(env: SecureEnvelopeV2) -> None:
        nonlocal direct_calls
        direct_calls += 1
        frame = ext_alice.build_envelope_frame(env)
        ack_frame = await ext_bob.handle_frame("peer-alice", frame)
        assert ack_frame is not None
        mtype, ack_payload = MessengerExtension.decode_frame(ack_frame)
        assert mtype == MSG_ACK
        await ext_alice.handle_frame("peer-bob", ack_frame)

    alice.connect_direct_peer(bob.public_key_hex, _direct_pipe)

    sent_direct = await alice.send_message(
        "Direct hello over BEP 10!", recipient_pk_hex=bob.public_key_hex
    )
    assert direct_calls == 1
    assert sent_direct["transport"] == "bep10_direct"
    bob_msgs = bob.list_messages()
    assert any(
        m["payload"].get("text") == "Direct hello over BEP 10!" for m in bob_msgs
    )

    # 2. Enable Strict Relay-Only Privacy Mode -> direct pipe MUST NOT be called!
    alice.relay.configure(
        enable_secure_relay=True,
        relay_urls=["loopback://privacy-hub"],
        secure_relay_only=True,
    )
    bob.relay.configure(
        enable_secure_relay=True,
        relay_urls=["loopback://privacy-hub"],
        secure_relay_only=True,
    )
    sent_relayed = await alice.send_message(
        "IP-hidden message via Blind Secure Relay!",
        recipient_pk_hex=bob.public_key_hex,
    )
    assert direct_calls == 1  # Unchanged! Direct IP path was strictly blocked!
    assert sent_relayed["transport"] == "secure_relay"

    sync_res = await bob.sync_offline_and_relays()
    assert sync_res["ingested"] == 1
    assert any(
        m["payload"].get("text") == "IP-hidden message via Blind Secure Relay!"
        for m in bob.list_messages()
    )

    # 3. Encrypted Attachment over IPFS (verify zero plaintext in IPFS blockstore!)
    secret_doc = tmp_path / "design_spec.txt"
    doc_bytes = b"Top-secret P2P attachment body " * 2000  # ~62 KB
    secret_doc.write_bytes(doc_bytes)

    att_rec = await alice.send_attachment(
        secret_doc,
        caption="Encrypted spec on IPFS",
        recipient_pk_hex=bob.public_key_hex,
        transport="ipfs",
    )
    cid = att_rec["payload"]["attachment"]["cid"]
    raw_ipfs_cipher = await ipfs_bob.get_content(cid)
    assert raw_ipfs_cipher is not None
    assert b"Top-secret P2P attachment body" not in raw_ipfs_cipher

    await bob.sync_offline_and_relays()
    out_file = tmp_path / "bob_downloads" / "design_spec_restored.txt"
    fetched = await bob.fetch_attachment(att_rec["msg_id"], out_file)
    assert Path(fetched["saved_path"]).read_bytes() == doc_bytes

    # 4. Custom-Magic XET Workspace Invite + Live Shared File Update with Unified Diff
    from ccbt.storage.xet_magic import get_xet_magic_registry

    reg = get_xet_magic_registry()
    previous_default = reg.get_default()
    previous_seed = reg.export_workspace_seed("__default__")
    try:
        reg.set_default("shared-project-secret-42", mode="custom_keyed")
        ws_dir = tmp_path / "shared_repo"
        ws_dir.mkdir()
        notes_md = ws_dir / "notes.md"
        notes_md.write_text("# Architecture\nLine 1: Initial draft\n", encoding="utf-8")

        share_res = await alice.share_workspace(
            ws_dir, recipient_pk_hex=bob.public_key_hex, include_magic_seed=True
        )
        ws_id = share_res["invite"]["workspace_id"]
        invite_msg_id = share_res["message"]["msg_id"]

        await bob.sync_offline_and_relays()
        accepted = bob.accept_workspace_invite(invite_msg_id)
        assert accepted["accepted"] is True
        assert accepted["magic_profile"]["is_hf_compatible"] is False

        # Modify shared file and push Live File Update over E2EE Messenger
        alice.workspace_bridge.build_live_file_update_payload(
            workspace_id=ws_id, folder_root=ws_dir, relative_path="notes.md"
        )
        notes_md.write_text(
            "# Architecture\nLine 1: Initial draft\nLine 2: Added live P2P sync!\n",
            encoding="utf-8",
        )
        upd_rec = await alice.publish_file_update(
            workspace_id=ws_id,
            folder_root=ws_dir,
            relative_path="notes.md",
            recipient_pk_hex=bob.public_key_hex,
        )
        await bob.sync_offline_and_relays()

        bob_upd = bob.store.get_message(upd_rec["msg_id"])
        assert bob_upd is not None
        upd_payload = bob_upd["payload"]
        assert upd_payload["type"] == "xet.live_update"
        assert "+Line 2: Added live P2P sync!" in upd_payload["diff_preview"]

        # Bob can parse the inline footerless MDB shard delta using the workspace's custom magic!
        bob_prof = reg.resolve(ws_id)
        parsed_delta = parse_shard(
            bytes.fromhex(upd_payload["shard_delta_hex"]), magic_profile=bob_prof
        )
        assert len(parsed_delta.files) == 1
    finally:
        if previous_default.is_hf_compatible:
            reg.reset_default()
        elif previous_seed is not None:
            reg.set_default(
                previous_seed.get("seed_hex"),
                mode=str(previous_seed.get("mode", "custom_keyed")),
            )
        else:
            reg.reset_default()


# ---------------------------------------------------------------------------
# 4. Executor & CLI Surface Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_executor_and_cli_commands(tmp_path: Path) -> None:
    """Verify UnifiedCommandExecutor msg.* + xet.* magic commands and Click CLI commands."""

    class _DummySession:
        def __init__(self) -> None:
            self.config = Config()
            self.protocol_manager = None
            self._svc = P2PMessengerService(self.config, base_dir=tmp_path / "exec_msg")

        def get_messenger_service(self) -> P2PMessengerService:
            return self._svc

    adapter = LocalSessionAdapter(_DummySession())  # type: ignore[arg-type]
    executor = UnifiedCommandExecutor(adapter)

    r_id = await executor.execute("msg.identity")
    assert r_id.success is True
    assert len(r_id.data["public_key"]) == 64

    r_rel = await executor.execute(
        "msg.configure_relay",
        enable_secure_relay=True,
        relay_urls=["https://relay.ccbt.local"],
        secure_relay_only=True,
    )
    assert r_rel.success is True
    assert r_rel.data["enable_secure_relay"] is True
    assert r_rel.data["secure_relay_only"] is True

    r_mag = await executor.execute(
        "xet.set_magic", mode="custom_header", custom_magic="my-org-key"
    )
    assert r_mag.success is True
    assert r_mag.data["is_hf_compatible"] is False

    r_reset = await executor.execute("xet.set_magic", mode="hf_default")
    assert r_reset.success is True
    assert r_reset.data["is_hf_compatible"] is True

    runner = CliRunner()
    res_magic = runner.invoke(xet_group, ["magic"])
    assert res_magic.exit_code == 0
    assert "hf_default" in res_magic.output

    res_msg_help = runner.invoke(msg_group, ["--help"])
    assert res_msg_help.exit_code == 0
    assert "relay" in res_msg_help.output
    assert "attach" in res_msg_help.output


# ---------------------------------------------------------------------------
# 5. Textual Pilot Tests for Settings Tab, Preferences Sub-Tab & Messenger Tab
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("viewport", [(80, 24), (120, 40)])
async def test_settings_panel_and_messenger_tabs_pilot(
    viewport: tuple[int, int],
) -> None:
    """Verify P2PAndProtocolSettingsWidget, PreferencesTabContent, and MessengerTabContent in Textual Pilot."""
    from textual.app import App, ComposeResult
    from textual.widgets import Input, Select, Switch

    from ccbt.executor.base import CommandResult
    from ccbt.interface.screens.messenger_tab import MessengerTabContent
    from ccbt.interface.screens.preferences_tab import PreferencesTabContent
    from tests.unit.interface.fakes import one_torrent_provider

    recorded_calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    class _FakeUIExecutor:
        async def execute_command(
            self, cmd: str, *args: Any, **kwargs: Any
        ) -> CommandResult:
            recorded_calls.append((cmd, args, kwargs))
            if cmd == "config.get":
                return CommandResult(
                    success=True, data={"config": Config().model_dump()}
                )
            if cmd == "config.update":
                return CommandResult(success=True, data=kwargs.get("config_dict", {}))
            if cmd == "xet.get_magic":
                return CommandResult(
                    success=True,
                    data={"default": HF_DEFAULT_PROFILE.to_public_dict()},
                )
            if cmd == "xet.set_magic":
                return CommandResult(
                    success=True,
                    data={"profile_id": "custom123", "is_hf_compatible": False},
                )
            if cmd == "msg.configure_relay":
                return CommandResult(success=True, data={"enable_secure_relay": True})
            if cmd == "msg.send":
                return CommandResult(
                    success=True,
                    data={"msg_id": "m2", "room_id": "dm-alice", "transport": "secure_relay"},
                )
            return CommandResult(success=True, data={})

    provider = one_torrent_provider()
    ui_exec = _FakeUIExecutor()

    class _SettingsHarnessApp(App[None]):
        def __init__(self) -> None:
            super().__init__()
            self._data_provider = provider
            self._command_executor = ui_exec

        def compose(self) -> ComposeResult:
            yield PreferencesTabContent(ui_exec, id="prefs-root")  # type: ignore[arg-type]
            yield MessengerTabContent(provider, ui_exec, id="msg-root")  # type: ignore[arg-type]

    app = _SettingsHarnessApp()
    async with app.run_test(size=viewport) as pilot:
        await pilot.pause()

        # 1. Activate "Messenger & Relay" sub-tab inside PreferencesTabContent
        prefs = app.query_one("#prefs-root", PreferencesTabContent)
        prefs._load_sub_tab_content("sub-tab-messenger-relay")
        await pilot.pause()

        panel = prefs.query_one("#p2p-settings-panel")
        assert panel is not None

        # Configure Blind Secure Relay + Relay-Only Privacy + Custom XET Magic via Settings UI
        panel.query_one("#cfg-enable-secure-relay", Switch).value = True
        panel.query_one("#cfg-secure-relay-only", Switch).value = True
        panel.query_one("#cfg-secure-relay-urls", Input).value = (
            "https://relay1.example.org, loopback://default"
        )
        panel.query_one("#cfg-xet-magic-mode", Select).value = "custom_keyed"
        panel.query_one("#cfg-xet-custom-magic", Input).value = "my-private-swarm-key"

        await panel.save_and_apply_all()  # type: ignore[attr-defined]
        await pilot.pause()

        cmd_names = [c[0] for c in recorded_calls]
        assert "msg.configure_relay" in cmd_names
        assert "xet.set_magic" in cmd_names
        assert "config.update" in cmd_names

        # Verify msg.configure_relay received the exact Secure Relay settings from the form
        relay_call = next(c for c in recorded_calls if c[0] == "msg.configure_relay")
        assert relay_call[2]["enable_secure_relay"] is True
        assert relay_call[2]["secure_relay_only"] is True
        assert "https://relay1.example.org" in relay_call[2]["relay_urls"]

        # 2. Verify MessengerTabContent embeds its own Settings & Secure Relay sub-tab too
        msg_tab = app.query_one("#msg-root", MessengerTabContent)
        assert msg_tab.query_one("#msg-embedded-settings-widget") is not None
