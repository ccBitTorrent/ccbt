"""Comprehensive unit & multi-peer integration tests for Multiuser E2EE Chatrooms,
Sender Key ratchets, RBAC kick/ban epoch rotation, reactions/edits/redactions/pins,
ephemeral signed presence, DAG sync, custom-magic Swarm rooms, OnionRoomHub, CLI & Executor."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from ccbt.cli.msg_commands import msg_group
from ccbt.cli.tor_commands import tor_group
from ccbt.executor.executor import UnifiedCommandExecutor
from ccbt.executor.session_adapter import LocalSessionAdapter
from ccbt.extensions.messenger import (
    MSG_PRESENCE,
    MSG_SYNC_REQ,
    MSG_SYNC_RESP,
    MessengerExtension,
)
from ccbt.messenger.onion_hub import OnionRoomHub
from ccbt.messenger.service import P2PMessengerService
from ccbt.models import Config, TorConfig
from ccbt.proxy.tor_controller import OnionServiceHandle
from ccbt.security.key_manager import Ed25519KeyManager
from ccbt.security.messaging import (
    MessengerCryptoV2,
    SecureEnvelopeV2,
    SecureMessageError,
)
from ccbt.storage.xet_magic import get_xet_magic_registry
from ccbt.utils.onion import onion_from_ed25519_pubkey


def _make_peer_service(
    base_dir: Path,
    name: str,
    *,
    relay_url: str = "loopback://multiuser-hub",
) -> P2PMessengerService:
    pdir = base_dir / name
    pdir.mkdir(parents=True, exist_ok=True)
    cfg = Config()
    cfg.messenger.enable_secure_relay = True
    cfg.messenger.secure_relay_urls = [relay_url]
    cfg.messenger.enable_swarm_rooms = True
    cfg.messenger.enable_onion_rooms = True
    return P2PMessengerService(config=cfg, base_dir=pdir)


def _make_crypto(tmp_dir: Path) -> MessengerCryptoV2:
    km = Ed25519KeyManager(key_dir=tmp_dir)
    km.get_or_create_keypair()
    return MessengerCryptoV2(km)


def test_sender_key_ratchet_beyond_4096_out_of_order_and_step_erasure(
    tmp_path: Path,
) -> None:
    """Verify O(1) SenderKeyRatchetState works past step 4096, handles out-of-order, and erases keys."""
    alice = _make_crypto(tmp_path / "alice")
    bob = _make_crypto(tmp_path / "bob")

    room_id = "room-ratchet-test"
    seed = alice.get_or_create_own_sender_key(room_id, epoch=2)
    bob.register_peer_sender_key(
        room_id, alice.key_manager.get_public_key_bytes(), seed, epoch=2
    )

    # Encrypt 3 envelopes: deliver #2 first (out-of-order), then #0, then #1
    e0 = alice.encrypt_room_envelope(
        b'{"type":"chat.text","text":"zero"}', room_id, epoch=2
    )
    e1 = alice.encrypt_room_envelope(
        b'{"type":"chat.text","text":"one"}', room_id, epoch=2, parents=(e0.msg_id,)
    )
    e2 = alice.encrypt_room_envelope(
        b'{"type":"chat.text","text":"two"}', room_id, epoch=2, parents=(e1.msg_id,)
    )

    assert json.loads(bob.decrypt_room_envelope(e2))["text"] == "two"
    assert json.loads(bob.decrypt_room_envelope(e0))["text"] == "zero"
    assert json.loads(bob.decrypt_room_envelope(e1))["text"] == "one"

    # Forward secrecy / replay defense: re-decrypting an already-consumed envelope MUST fail!
    with pytest.raises((SecureMessageError, ValueError)):
        bob.decrypt_room_envelope(e0)

    # Tampering epoch or causal parents MUST fail Ed25519 signature / AAD verification!
    e3 = alice.encrypt_room_envelope(
        b'{"type":"chat.text","text":"tamper-check"}',
        room_id,
        epoch=2,
        parents=(e2.msg_id,),
    )
    e3_bad_parent = SecureEnvelopeV2.from_dict(e3.to_dict())
    e3_bad_parent.parents = ("forged-parent",)
    with pytest.raises((SecureMessageError, ValueError)):
        bob.decrypt_room_envelope(e3_bad_parent)

    # Advance past 4,105 steps to prove the old step=4096 cliff is completely eliminated!
    last_env = None
    for idx in range(4105):
        last_env = alice.encrypt_room_envelope(
            json.dumps({"type": "chat.text", "text": f"m-{idx}"}).encode("utf-8"),
            room_id,
            epoch=2,
        )
        # Decrypt every 250th step so skipped_keys stays well within MAX_SKIPPED_KEYS=512
        if idx % 250 == 0:
            assert json.loads(bob.decrypt_room_envelope(last_env))["text"] == f"m-{idx}"
    assert last_env is not None
    assert last_env.ratchet_step > 4100
    assert json.loads(bob.decrypt_room_envelope(last_env))["text"] == "m-4104"


@pytest.mark.asyncio
async def test_multiuser_room_invite_rbac_kick_epoch_rotation_and_rich_chat(
    tmp_path: Path,
) -> None:
    """End-to-end 3-peer room: signed ccbt-room:// invite, Sender Keys, edits/reactions/pins/redactions,
    and automatic epoch + blind-tag rotation on kick preventing kicked member from reading future messages!"""
    hub_url = f"loopback://room-hub-{int(time.time() * 1000)}"
    alice = _make_peer_service(tmp_path, "alice", relay_url=hub_url)
    bob = _make_peer_service(tmp_path, "bob", relay_url=hub_url)
    carol = _make_peer_service(tmp_path, "carol", relay_url=hub_url)

    # 1. Alice creates a multiuser room and generates a signed ccbt-room:// invite URI
    created = await alice.create_room(
        "Core Devs",
        room_type="group",
        topic="Architecture",
        relay_urls=[hub_url],
    )
    room_id = created["room_id"]
    inv_res = alice.create_room_invite(room_id, role="member")
    invite_uri = inv_res["invite_uri"]
    assert invite_uri.startswith("ccbt-room://")

    # 2. Bob and Carol join via signed invite URI
    await bob.join_room(invite_uri, nickname="Bob")
    await carol.join_room(invite_uri, nickname="Carol")

    # Sync relays so Alice ingests Bob & Carol's join + Sender Key announcements,
    # and Bob & Carol ingest each other's Sender Keys!
    await alice.sync_offline_and_relays()
    await bob.sync_offline_and_relays()
    await carol.sync_offline_and_relays()
    await alice.sync_offline_and_relays()

    # 3. Alice sends a room message; Bob replies, reacts, and Alice pins & edits!
    m_alice = await alice.send_message("Welcome everyone!", room_id=room_id)
    await bob.sync_offline_and_relays()
    await carol.sync_offline_and_relays()

    bob_msgs = [
        m for m in bob.list_messages(room_id) if m["payload"].get("type") == "chat.text"
    ]
    assert any(m["payload"]["text"] == "Welcome everyone!" for m in bob_msgs)

    # Bob replies and reacts with 👍
    m_bob = await bob.send_message(
        "Glad to be here!", room_id=room_id, reply_to=m_alice["msg_id"]
    )
    await bob.react_message(m_alice["msg_id"], "👍")
    await alice.sync_offline_and_relays()
    await carol.sync_offline_and_relays()

    # Alice edits her welcome message & pins Bob's reply
    await alice.edit_message(m_alice["msg_id"], "Welcome everyone! (v2)")
    await alice.pin_message(m_bob["msg_id"], pinned=True)
    await bob.sync_offline_and_relays()

    updated_bob_view = {m["msg_id"]: m for m in bob.list_messages(room_id)}
    assert (
        updated_bob_view[m_alice["msg_id"]]["payload"]["text"]
        == "Welcome everyone! (v2)"
    )
    assert updated_bob_view[m_alice["msg_id"]]["edited_at"] is not None
    assert any(
        r.get("emoji") == "👍" for r in updated_bob_view[m_alice["msg_id"]]["reactions"]
    )
    assert updated_bob_view[m_bob["msg_id"]]["pinned"] is True

    # Non-author cannot edit Alice's message!
    with pytest.raises((PermissionError, ValueError)):
        await bob.edit_message(m_alice["msg_id"], "hijack")

    # Promote Bob to moderator -> Bob can redact messages!
    await alice.set_member_role(room_id, bob.public_key_hex, "moderator")
    await bob.sync_offline_and_relays()
    await bob.redact_message(m_bob["msg_id"], reason="cleanup")
    await alice.sync_offline_and_relays()
    alice_view = {m["msg_id"]: m for m in alice.list_messages(room_id)}
    assert alice_view[m_bob["msg_id"]]["redacted"] is True

    # 4. Kick Carol -> Epoch automatically rotates with fresh Sender Keys & new blind relay tag!
    prev_epoch = alice.crypto.get_room_epoch(room_id)
    kick_res = await alice.kick_member(
        room_id, carol.public_key_hex, reason="left team"
    )
    new_epoch = kick_res["epoch"]
    assert new_epoch == prev_epoch + 1

    # Bob receives the new epoch key bundle over his 1:1 E2EE channel
    await bob.sync_offline_and_relays()
    assert bob.crypto.get_room_epoch(room_id) == new_epoch

    # Alice posts a confidential post-kick message under new_epoch
    await alice.send_message("Top secret post-kick roadmap", room_id=room_id)
    await bob.sync_offline_and_relays()
    await carol.sync_offline_and_relays()

    bob_texts = [
        m["payload"].get("text")
        for m in bob.list_messages(room_id)
        if m["payload"].get("type") == "chat.text" and not m["redacted"]
    ]
    carol_texts = [
        m["payload"].get("text")
        for m in carol.list_messages(room_id)
        if m["payload"].get("type") == "chat.text" and not m["redacted"]
    ]
    assert "Top secret post-kick roadmap" in bob_texts
    assert "Top secret post-kick roadmap" not in carol_texts


@pytest.mark.asyncio
async def test_presence_and_anti_entropy_dag_sync_over_extension(
    tmp_path: Path,
) -> None:
    """Verify signed ephemeral typing presence and MSG_SYNC_REQ / MSG_SYNC_RESP DAG catch-up."""
    hub_url = f"loopback://sync-hub-{int(time.time() * 1000)}"
    alice = _make_peer_service(tmp_path, "alice_sync", relay_url=hub_url)
    bob = _make_peer_service(tmp_path, "bob_sync", relay_url=hub_url)

    created = await alice.create_room("Sync Lab", relay_urls=[hub_url])
    room_id = created["room_id"]
    inv = alice.create_room_invite(room_id)
    await bob.join_room(inv["invite_uri"], nickname="BobSync")
    await alice.sync_offline_and_relays()
    await bob.sync_offline_and_relays()

    # Ephemeral Ed25519-signed presence over MessengerExtension wire codec
    ext = MessengerExtension()
    signed_pres = await bob.publish_presence(
        room_id, status="typing", nickname="BobSync"
    )
    assert signed_pres["status"] == "typing"

    wire_pres = ext.build_presence_frame(signed_pres)
    msg_type, decoded_pres = ext.decode_frame(wire_pres)
    assert msg_type == MSG_PRESENCE
    assert alice.receive_presence(decoded_pres) is True
    active_pres = alice.get_room_presence(room_id)
    assert len(active_pres) == 1
    assert active_pres[0]["nickname"] == "BobSync"

    # Simulate partition: Alice disables relay temporarily and writes 2 messages into her DAG
    alice.relay.enable_secure_relay = False
    await alice.send_message("Offline DAG message 1", room_id=room_id)
    await alice.send_message("Offline DAG message 2", room_id=room_id)

    # Bob sends MSG_SYNC_REQ with his current DAG heads; Alice replies with MSG_SYNC_RESP
    bob_heads, _ = bob.store.get_dag_frontier(room_id)
    wire_req = ext.build_sync_req_frame(room_id, known_heads=bob_heads, limit=50)
    t_req, req_data = ext.decode_frame(wire_req)
    assert t_req == MSG_SYNC_REQ

    resp_payload = alice.handle_sync_request(req_data, peer_pk=bob.public_key_hex)
    assert resp_payload is not None
    wire_resp = ext.build_sync_resp_frame(
        resp_payload["room_id"],
        resp_payload["envelopes"],
        has_more=resp_payload["has_more"],
    )
    t_resp, resp_data = ext.decode_frame(wire_resp)
    assert t_resp == MSG_SYNC_RESP

    ingested = await bob.ingest_sync_response(resp_data)
    assert ingested >= 2
    bob_texts = [m["payload"].get("text") for m in bob.list_messages(room_id)]
    assert "Offline DAG message 1" in bob_texts
    assert "Offline DAG message 2" in bob_texts


@pytest.mark.asyncio
async def test_custom_magic_swarm_room_isolation_and_onion_room_hub(
    tmp_path: Path,
) -> None:
    """Verify Swarm Rooms bind custom XET magic AND self-hosted OnionRoomHub serves multiuser rooms!"""
    hub_url = f"loopback://swarm-hub-{int(time.time() * 1000)}"
    reg = get_xet_magic_registry()
    try:
        reg.bind_workspace(
            "ws-secret", mode="custom_keyed", custom_magic="alpha-team-magic"
        )
        peer1 = _make_peer_service(tmp_path, "swarm1", relay_url=hub_url)
        peer2 = _make_peer_service(tmp_path, "swarm2", relay_url=hub_url)
        r1 = await peer1.join_swarm_room(
            "swarm-999", workspace_id="ws-secret", nickname="P1", relay_urls=[hub_url]
        )
        r2 = await peer2.join_swarm_room(
            "swarm-999", workspace_id="ws-secret", nickname="P2", relay_urls=[hub_url]
        )

        # Outsider with a DIFFERENT custom XET magic gets a completely isolated room_id & key!
        reg.bind_workspace(
            "ws-secret", mode="custom_keyed", custom_magic="different-magic"
        )
        outsider = _make_peer_service(tmp_path, "outsider", relay_url=hub_url)
        r_out = await outsider.join_swarm_room(
            "swarm-999", workspace_id="ws-secret", nickname="Out", relay_urls=[hub_url]
        )

        assert r1["room_id"] == r2["room_id"]
        assert r1["room_id"] != r_out["room_id"]

        await peer1.send_message("Hello private XET swarm!", room_id=r1["room_id"])
        await peer2.sync_offline_and_relays()
        assert any(
            m["payload"].get("text") == "Hello private XET swarm!"
            for m in peer2.list_messages(r2["room_id"])
        )
    finally:
        reg.reset_default()

    # Test self-hosted OnionRoomHub HTTP mailbox end-to-end!
    class _FakeTorCtrl:
        async def add_onion_service(
            self, local_port: int, **kwargs: object
        ) -> OnionServiceHandle:
            pk = hashlib.sha256(b"onion-room-hub-key").digest()
            host = onion_from_ed25519_pubkey(pk)
            return OnionServiceHandle(
                service_id=host[:-6],
                onion_host=host,
                virtual_port=int(kwargs.get("virtual_port", 8765)),  # type: ignore[arg-type]
                local_port=local_port,
                purpose="onion_room_hub",
                private_key_blob="hub_blob",
            )

        async def remove_onion_service(self, _service_id: str) -> bool:
            return True

    fake_tor = _FakeTorCtrl()
    hub = OnionRoomHub()
    onion_endpoint = await hub.start(tor_controller=fake_tor)  # type: ignore[arg-type]
    local_hub_url = f"http://127.0.0.1:{hub.bound_port}"
    try:
        assert ".onion" in onion_endpoint
        host_peer = _make_peer_service(tmp_path, "onion_host", relay_url=local_hub_url)
        guest_peer = _make_peer_service(
            tmp_path, "onion_guest", relay_url=local_hub_url
        )

        onion_room = await host_peer.create_room(
            "Hidden Room", room_type="onion", relay_urls=[local_hub_url]
        )
        inv = host_peer.create_room_invite(onion_room["room_id"])
        await guest_peer.join_room(inv["invite_uri"], nickname="Guest")
        await host_peer.sync_offline_and_relays()
        await guest_peer.sync_offline_and_relays()

        await host_peer.send_message(
            "Welcome to the self-hosted OnionRoomHub!", room_id=onion_room["room_id"]
        )
        await guest_peer.sync_offline_and_relays()
        guest_msgs = [
            m["payload"].get("text")
            for m in guest_peer.list_messages(onion_room["room_id"])
        ]
        assert "Welcome to the self-hosted OnionRoomHub!" in guest_msgs
    finally:
        await hub.stop(tor_controller=fake_tor)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_executor_and_cli_for_rooms_and_tor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify UnifiedCommandExecutor (`msg.room_*` + `tor.*`) and Click CLI commands."""
    svc = _make_peer_service(tmp_path, "exec_peer")

    class _DummySession:
        def __init__(self) -> None:
            self.config = Config()
            self.config.tor = TorConfig(enabled=False, privacy_mode="disabled")

        def get_messenger_service(self) -> P2PMessengerService:
            return svc

    adapter = LocalSessionAdapter(_DummySession())  # type: ignore[arg-type]
    ex = UnifiedCommandExecutor(adapter)

    # Executor: room create -> invite -> topic -> send -> react -> info
    rc = await ex.execute("msg.room_create", name="Ops Room", topic="Initial")
    assert rc.success and rc.data is not None
    rid = rc.data["room_id"]

    inv = await ex.execute("msg.room_invite", room_id=rid, role="member")
    assert inv.success and inv.data["invite_uri"].startswith("ccbt-room://")

    tp = await ex.execute("msg.room_set_topic", room_id=rid, topic="Updated Topic")
    assert tp.success and tp.data["topic"] == "Updated Topic"

    sm = await ex.execute("msg.send", text="Ping room", room_id=rid)
    assert sm.success
    mid = sm.data["msg_id"]

    rx = await ex.execute("msg.react", msg_id=mid, emoji="🚀")
    assert rx.success

    info = await ex.execute("msg.room_info", room_id=rid)
    assert info.success and info.data["topic"] == "Updated Topic"

    # Executor: Tor status -> configure -> newnym
    ts0 = await ex.execute("tor.status")
    assert ts0.success and ts0.data["privacy_mode"] == "disabled"

    tc = await ex.execute(
        "tor.configure", enabled=True, privacy_mode="tor_strict", socks_port=9150
    )
    assert tc.success and tc.data["privacy_mode"] == "tor_strict"
    assert tc.data["socks_port"] == 9150

    tn = await ex.execute("tor.newnym", force=True)
    assert tn.success and tn.data["isolation_generation"] >= 1


def test_cli_msg_room_and_tor_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Click CLI `btbt msg room` and `btbt tor` commands end-to-end."""
    svc = _make_peer_service(tmp_path, "cli_peer")

    class _DummySession:
        def __init__(self) -> None:
            self.config = Config()
            self.config.tor = TorConfig(enabled=False, privacy_mode="disabled")

        def get_messenger_service(self) -> P2PMessengerService:
            return svc

    adapter = LocalSessionAdapter(_DummySession())  # type: ignore[arg-type]
    ex = UnifiedCommandExecutor(adapter)

    async def _fake_with_executor(fn: object) -> object:
        return await fn(ex)  # type: ignore[misc]

    monkeypatch.setattr("ccbt.cli.msg_commands._with_executor", _fake_with_executor)
    monkeypatch.setattr("ccbt.cli.tor_commands._with_executor", _fake_with_executor)

    runner = CliRunner()
    r_create = runner.invoke(
        msg_group, ["room", "create", "CLI Room", "-t", "General", "-j"]
    )
    assert r_create.exit_code == 0 and "CLI Room" in r_create.output

    r_list = runner.invoke(msg_group, ["room", "list", "-j"])
    assert r_list.exit_code == 0 and "CLI Room" in r_list.output

    r_en = runner.invoke(tor_group, ["enable", "-m", "tor_strict", "-p", "9150", "-j"])
    assert r_en.exit_code == 0 and "tor_strict" in r_en.output

    r_tor = runner.invoke(tor_group, ["status", "-j"])
    assert r_tor.exit_code == 0 and "tor_strict" in r_tor.output

    r_newnym = runner.invoke(tor_group, ["newnym", "-f", "-j"])
    assert r_newnym.exit_code == 0

    r_dis = runner.invoke(tor_group, ["disable", "-j"])
    assert r_dis.exit_code == 0 and "disabled" in r_dis.output


@pytest.mark.asyncio
async def test_daemon_ipc_server_and_client_room_and_tor_routes(
    tmp_path: Path,
) -> None:
    """Verify full Daemon IPC roundtrip (`UnifiedCommandExecutor` -> `DaemonSessionAdapter`
    -> `IPCClient` -> `IPCServer` -> `LocalSessionAdapter`) for multiuser rooms and Tor!"""
    from aiohttp import web

    from ccbt.daemon.ipc_client import IPCClient
    from ccbt.daemon.ipc_server import IPCServer
    from ccbt.executor.session_adapter import DaemonSessionAdapter

    svc = _make_peer_service(tmp_path, "daemon_peer")

    class _DaemonDummySession:
        def __init__(self) -> None:
            self.config = Config()
            self.config.tor = TorConfig(enabled=False, privacy_mode="disabled")

        def get_messenger_service(self) -> P2PMessengerService:
            return svc

    session_mgr = _DaemonDummySession()
    ipc_server = IPCServer(
        session_manager=session_mgr,  # type: ignore[arg-type]
        api_key="test-ipc-secret-key",
        host="127.0.0.1",
        port=0,
    )
    runner = web.AppRunner(ipc_server.app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    bound_port = int(site._server.sockets[0].getsockname()[1])  # type: ignore[union-attr]

    ipc_client = IPCClient(
        api_key="test-ipc-secret-key",
        base_url=f"http://127.0.0.1:{bound_port}",
    )
    daemon_ex = UnifiedCommandExecutor(DaemonSessionAdapter(ipc_client))
    try:
        r_create = await daemon_ex.execute(
            "msg.room_create", name="IPC Multiuser Room", topic="Over HTTP IPC"
        )
        assert r_create.success and r_create.data is not None
        rid = r_create.data["room_id"]

        r_inv = await daemon_ex.execute("msg.room_invite", room_id=rid, role="member")
        assert r_inv.success and r_inv.data["invite_uri"].startswith("ccbt-room://")

        r_msg = await daemon_ex.execute("msg.send", text="Hello IPC!", room_id=rid)
        assert r_msg.success
        mid = r_msg.data["msg_id"]

        r_edit = await daemon_ex.execute(
            "msg.edit", msg_id=mid, new_text="Hello IPC! (edited)"
        )
        assert r_edit.success

        r_pin = await daemon_ex.execute("msg.pin", msg_id=mid, pinned=True)
        assert r_pin.success

        r_info = await daemon_ex.execute("msg.room_info", room_id=rid)
        assert r_info.success and r_info.data["name"] == "IPC Multiuser Room"

        t_cfg = await daemon_ex.execute(
            "tor.configure", enabled=True, privacy_mode="tor_hybrid", socks_port=9152
        )
        assert t_cfg.success and t_cfg.data["privacy_mode"] == "tor_hybrid"

        t_stat = await daemon_ex.execute("tor.status")
        assert t_stat.success and t_stat.data["socks_port"] == 9152

        t_rot = await daemon_ex.execute("tor.newnym", force=True)
        assert t_rot.success and t_rot.data["isolation_generation"] >= 1
    finally:
        await ipc_client.close()
        await runner.cleanup()
