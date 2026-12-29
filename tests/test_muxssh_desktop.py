"""Unit, loopback SSH integration, and ASGI API tests for MuxSSH Desktop."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile

import asyncssh
import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from muxssh_desktop.models import (  # noqa: E402
    CommandSnippet,
    HostProfile,
    ImageUploadPolicy,
    THEMES,
    TerminalPreferences,
    TmuxCommandBuilder,
    TmuxConfig,
    check_host_delete,
    is_valid_sha256_fingerprint,
    normalize_sha256_fingerprint,
    resolve_jump_host,
)
from muxssh_desktop.server import create_app  # noqa: E402
from muxssh_desktop.ssh_manager import SessionManager  # noqa: E402
from muxssh_desktop.storage import ConfigStore, CredentialVault, KeyVault  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Pure Model & Policy Tests
# ---------------------------------------------------------------------------


def test_fingerprint_normalization_and_validation() -> None:
    sample = "SHA256:" + ("A" * 43)
    assert is_valid_sha256_fingerprint("")
    assert is_valid_sha256_fingerprint(sample)
    assert is_valid_sha256_fingerprint(sample + "=")
    assert normalize_sha256_fingerprint("sha256: " + ("A" * 43) + "=") == sample
    assert not is_valid_sha256_fingerprint("SHA256:too-short")
    assert not is_valid_sha256_fingerprint("MD5:11:22:33")


def test_proxy_jump_resolution_and_delete_guard() -> None:
    jump = HostProfile(id="jump-1", name="Bastion", host="1.2.3.4", username="ops")
    target = HostProfile(id="target-1", name="Private", host="10.0.0.2", username="dev", jump_host_id="jump-1")
    chained = HostProfile(id="chain-1", name="Chain", host="10.0.0.3", username="dev", jump_host_id="target-1")
    self_ref = HostProfile(id="self-1", name="Self", host="10.0.0.4", username="dev", jump_host_id="self-1")
    profiles = [jump, target, chained, self_ref]

    assert resolve_jump_host(jump, profiles) == ("direct", None, "")
    status, resolved, err = resolve_jump_host(target, profiles)
    assert status == "resolved" and resolved is not None and resolved.id == "jump-1" and err == ""
    assert resolve_jump_host(chained, profiles) == ("invalid", None, "nested")
    assert resolve_jump_host(self_ref, profiles) == ("invalid", None, "self")
    assert resolve_jump_host(HostProfile(id="x", jump_host_id="missing"), profiles) == ("invalid", None, "missing")

    allowed, deps = check_host_delete("jump-1", profiles)
    assert not allowed and "Private" in deps
    allowed2, deps2 = check_host_delete("chained-none", profiles)
    assert allowed2 and deps2 == []


def test_tmux_command_builder() -> None:
    assert TmuxCommandBuilder.validate_session_name("codex") == "codex"
    assert TmuxCommandBuilder.validate_session_name("bad:name") is None
    assert TmuxCommandBuilder.validate_session_name("bad.name") is None
    assert TmuxCommandBuilder.validate_session_name("bad\nname") is None

    cfg = TmuxConfig(
        enabled=True,
        session_name="dev-1",
        working_directory="~/my project",
        attach_action="attachOrCreate",
        detach_others=True,
        read_only=False,
    )
    cmd = TmuxCommandBuilder.build_launch_command(cfg)
    assert cmd is not None
    assert "tmux -u new-session -A -D -s 'dev-1' -c $HOME/'my project'" in cmd
    assert "en_US.UTF-8" in cmd
    assert TmuxCommandBuilder.build_launch_command(cfg, open_as_shell=True) is None

    create_detached = TmuxCommandBuilder.build_create_detached_session_command("work", "~/proj")
    assert create_detached is not None
    assert "tmux -u new-session -d -s 'work' -c $HOME/'proj'" in create_detached

    kill_cmd = TmuxCommandBuilder.build_kill_session_command("work")
    assert kill_cmd is not None
    assert "tmux kill-session -t '=work'" in kill_cmd
    assert TmuxCommandBuilder.build_kill_session_command("") is None
    assert TmuxCommandBuilder.build_kill_session_command("bad:name") is None

    rename_cmd = TmuxCommandBuilder.build_rename_session_command("8", "backend")
    assert rename_cmd is not None
    assert "tmux rename-session -t '=8' 'backend'" in rename_cmd
    assert TmuxCommandBuilder.build_rename_session_command("same", "same") is None
    assert TmuxCommandBuilder.build_rename_session_command("8", "bad:name") is None
    assert TmuxCommandBuilder.build_rename_session_command("", "new") is None

    parsed = TmuxCommandBuilder.parse_list_sessions(
        "__TMUX_VER__\ttmux 3.5a\n__TMUX_MOUSE__\toff\n"
        "__TMUX_SESS__\tcodex\t2\t1\t/Users/dev/Project\n"
        "__TMUX_SESS__\tlogs\t1\t0\t/tmp\n"
    )
    assert parsed["supported"] is True
    assert parsed["version"] == "tmux 3.5a"
    assert parsed["mouse_enabled"] is False
    assert parsed["sessions"] == [
        {"name": "codex", "windows": 2, "attached": True, "attached_clients": 1, "path": "/Users/dev/Project"},
        {"name": "logs", "windows": 1, "attached": False, "attached_clients": 0, "path": "/tmp"},
    ]

    parsed_empty_mouse = TmuxCommandBuilder.parse_list_sessions(
        "__TMUX_VER__\ttmux 3.4\n__TMUX_MOUSE__\t\n__TMUX_SESS__\twork\t3\t2\t/home/dev\n"
    )
    assert parsed_empty_mouse["supported"] is True
    assert parsed_empty_mouse["mouse_enabled"] is False
    assert len(parsed_empty_mouse["sessions"]) == 1
    assert parsed_empty_mouse["sessions"][0]["name"] == "work"
    assert parsed_empty_mouse["sessions"][0]["attached_clients"] == 2
    assert TmuxCommandBuilder.parse_list_sessions("__TMUX_MISSING__\n")["supported"] is False


def test_image_upload_policy() -> None:
    dt = datetime(2026, 12, 11, 8, 30, 45, tzinfo=timezone.utc)
    fname = ImageUploadPolicy.make_filename("png", now=dt, random_hex="A1B2C3XYZ")
    assert fname == "img-20261211-083045-a1b2c3.png"
    assert ImageUploadPolicy.is_valid_filename(fname)

    fallback = ImageUploadPolicy.make_filename("heic", now=dt, random_hex="../../xyz")
    assert fallback == "img-20261211-083045-000000.jpg"
    assert ImageUploadPolicy.is_valid_filename(fallback)

    assert not ImageUploadPolicy.is_valid_filename("../evil.png")
    assert not ImageUploadPolicy.is_valid_filename("/etc/passwd.jpg")
    assert not ImageUploadPolicy.is_valid_filename("img-bad;rm.png")

    cmd = ImageUploadPolicy.build_upload_command(fname)
    assert cmd is not None and fname in cmd
    assert ImageUploadPolicy.build_upload_command("../evil.png") is None

    remote = f"/tmp/muxssh-501/{fname}"
    assert ImageUploadPolicy.parse_uploaded_path(remote + "\n", fname) == remote
    assert ImageUploadPolicy.parse_uploaded_path(f"/tmp/muxssh-501/../{fname}", fname) is None
    assert ImageUploadPolicy.parse_uploaded_path(f"/var/tmp/{fname}", fname) is None

    assert ImageUploadPolicy.format_inserted_paths([remote], "plain") == f"{remote} "
    assert ImageUploadPolicy.format_inserted_paths([remote, "/tmp/muxssh-501/img-20261211-083045-000000.jpg"], "atMention") == (
        f"@{remote} @/tmp/muxssh-501/img-20261211-083045-000000.jpg "
    )
    assert len(THEMES) == 7

    default_prefs = TerminalPreferences()
    assert default_prefs.layout_mode == "1x1"
    assert default_prefs.copy_on_select is True
    assert default_prefs.right_click_paste is True

    parsed_prefs = TerminalPreferences.from_dict(
        {"layout_mode": "2x2", "copy_on_select": False, "right_click_paste": False}
    )
    assert parsed_prefs.layout_mode == "2x2"
    assert parsed_prefs.copy_on_select is False
    assert parsed_prefs.right_click_paste is False
    assert TerminalPreferences.from_dict({"layout_mode": "9x9"}).layout_mode == "1x1"


# ---------------------------------------------------------------------------
# 2. Storage & KeyVault Tests
# ---------------------------------------------------------------------------


def test_storage_and_key_vault(tmp_path: Path) -> None:
    store = ConfigStore(base_dir=tmp_path)
    kv = KeyVault(store)
    cv = CredentialVault(use_keyring=False)

    host = HostProfile(name="Dev", host="127.0.0.1", port=2222, username="tester")
    store.save_hosts([host])
    loaded_hosts = store.load_hosts()
    assert len(loaded_hosts) == 1 and loaded_hosts[0].id == host.id

    prefs = TerminalPreferences(theme_id="dracula", font_size=16, app_language="zh-Hans", image_path_format="atMention")
    store.save_preferences(prefs)
    assert store.load_preferences().theme_id == "dracula"
    assert store.load_preferences().image_path_format == "atMention"

    snippets = store.load_snippets()
    assert len(snippets) >= 3
    store.save_snippets([CommandSnippet(title="Check", command="whoami")])
    assert store.load_snippets()[0].command == "whoami"

    gen = kv.generate_ed25519_key("UnitKey")
    assert gen.managed and gen.fingerprint.startswith("SHA256:")
    assert Path(gen.private_key_path).is_file()

    temp_key = asyncssh.generate_private_key("ssh-ed25519").export_private_key("openssh").decode("utf-8")
    imp = kv.import_private_key("ImportedUnit", temp_key)
    assert imp.managed and imp.fingerprint.startswith("SHA256:")

    with pytest.raises(ValueError):
        kv.import_private_key("Bad", "not-a-private-key")

    assert kv.delete_managed_key(gen.id)
    assert kv.delete_managed_key(imp.id)

    cv.set_password(host.id, "secret-pw")
    assert cv.get_password(host.id) == "secret-pw"
    cv.delete_password(host.id)
    assert cv.get_password(host.id) is None


# ---------------------------------------------------------------------------
# 3. Loopback AsyncSSH Integration (TOFU + ProxyJump + PTY + Image Upload)
# ---------------------------------------------------------------------------


class _LoopbackSSHServer(asyncssh.SSHServer):
    def __init__(self, expected_user: str, expected_password: str, expected_pubkey_fp: str | None = None, allow_tcpip: bool = False) -> None:
        self.expected_user = expected_user
        self.expected_password = expected_password
        self.expected_pubkey_fp = expected_pubkey_fp
        self.allow_tcpip = allow_tcpip
        self.auth_attempts = 0

    def connection_made(self, conn: asyncssh.SSHServerConnection) -> None:
        self._conn = conn

    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return True

    def public_key_auth_supported(self) -> bool:
        return self.expected_pubkey_fp is not None

    def validate_password(self, username: str, password: str) -> bool:
        self.auth_attempts += 1
        return username == self.expected_user and password == self.expected_password

    def validate_public_key(self, username: str, key: asyncssh.SSHKey) -> bool:
        self.auth_attempts += 1
        return username == self.expected_user and key.get_fingerprint("sha256") == self.expected_pubkey_fp

    def connection_requested(self, dest_host: str, dest_port: int, orig_host: str, orig_port: int) -> bool:
        return self.allow_tcpip


def _make_process_factory(uploaded_records: dict[str, bytes]):
    async def handle_process(process: asyncssh.SSHServerProcess[bytes]) -> None:
        cmd_bytes = process.command
        cmd = cmd_bytes if isinstance(cmd_bytes, str) else (cmd_bytes.decode("utf-8", errors="replace") if cmd_bytes else "")
        if cmd:
            if cmd.strip() == "true":
                process.exit(0)
                return
            if "/tmp/muxssh-" in cmd and "img-" in cmd:
                data = await process.stdin.read()
                marker = 'target="$dir/'
                idx = cmd.find(marker)
                fname = cmd[idx + len(marker) :].split('"', 1)[0]
                remote_path = f"/tmp/muxssh-501/{fname}"
                uploaded_records[remote_path] = data
                process.stdout.write(remote_path.encode("utf-8"))
                process.exit(0)
                return
            if "tmux" in cmd and "__TMUX_OK__" in cmd:
                process.stdout.write(b"__TMUX_OK__\noff\ncodex\t1\t1\n")
                process.exit(0)
                return
            process.exit(0)
            return

        # Interactive PTY loop: greet + echo input
        process.stdout.write(b"MUXSSH_PTY_READY\r\n")
        try:
            while True:
                chunk = await process.stdin.read(1024)
                if not chunk:
                    break
                process.stdout.write(chunk)
                if b"\x04" in chunk:  # Ctrl+D closes
                    break
        except Exception:
            pass
        process.exit(0)

    return handle_process


def test_loopback_tofu_proxyjump_pty_and_image_upload(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = ConfigStore(base_dir=tmp_path)
        kv = KeyVault(store)
        cv = CredentialVault(use_keyring=False)
        client_key_rec = kv.generate_ed25519_key("LoopKey")

        jump_host_key = asyncssh.generate_private_key("ssh-ed25519")
        target_host_key = asyncssh.generate_private_key("ssh-ed25519")
        target_fp = normalize_sha256_fingerprint(target_host_key.get_fingerprint("sha256"))
        jump_fp = normalize_sha256_fingerprint(jump_host_key.get_fingerprint("sha256"))

        uploaded_records: dict[str, bytes] = {}
        target_srv_instances: list[_LoopbackSSHServer] = []

        def make_target_srv() -> _LoopbackSSHServer:
            srv = _LoopbackSSHServer("dev", "", expected_pubkey_fp=client_key_rec.fingerprint)
            target_srv_instances.append(srv)
            return srv

        jump_server = await asyncssh.create_server(
            lambda: _LoopbackSSHServer("jumpuser", "jumppass", allow_tcpip=True),
            "127.0.0.1",
            0,
            server_host_keys=[jump_host_key],
            process_factory=_make_process_factory({}),
            encoding=None,
        )
        target_server = await asyncssh.create_server(
            make_target_srv,
            "127.0.0.1",
            0,
            server_host_keys=[target_host_key],
            process_factory=_make_process_factory(uploaded_records),
            encoding=None,
        )

        try:
            jump_port = jump_server.sockets[0].getsockname()[1]
            target_port = target_server.sockets[0].getsockname()[1]

            jump_host = HostProfile(
                id="jump-loop",
                name="LoopJump",
                host="127.0.0.1",
                port=jump_port,
                username="jumpuser",
                fingerprint=jump_fp,
                auth_method="password",
            )
            cv.set_password(jump_host.id, "jumppass")

            # 1) Unpinned target host -> TOFU prompt before auth
            target_host = HostProfile(
                id="target-loop",
                name="LoopTarget",
                host="127.0.0.1",
                port=target_port,
                username="dev",
                fingerprint="",
                auth_method="sshKey",
                ssh_key_id=client_key_rec.id,
                jump_host_id=jump_host.id,
                tmux=TmuxConfig(enabled=False),
            )
            store.save_hosts([jump_host, target_host])

            mgr = SessionManager(store=store, key_vault=kv, cred_vault=cv)
            sess = await mgr.create_and_connect(target_host.id, open_as_shell=True)
            for _ in range(40):
                if sess.state == "tofu":
                    break
                await asyncio.sleep(0.05)
            assert sess.state == "tofu"
            assert sess.pending_tofu is not None
            assert sess.pending_tofu["fingerprint"] == target_fp
            assert target_srv_instances[-1].auth_attempts == 0  # Zero credentials sent before TOFU approval

            # 2) Approve TOFU -> pins fingerprint and connects via ProxyJump
            await mgr.approve_tofu(sess.session_id)
            for _ in range(50):
                if sess.state == "live":
                    break
                await asyncio.sleep(0.05)
            assert sess.state == "live"
            pinned = [h for h in store.load_hosts() if h.id == target_host.id][0]
            assert pinned.fingerprint == target_fp

            # 3) PTY echo & ring buffer
            await sess.write_input(b"hello-muxssh")
            await asyncio.sleep(0.1)
            replayed = base64.b64decode(sess.replay_bytes_b64())
            assert b"MUXSSH_PTY_READY" in replayed
            assert b"hello-muxssh" in replayed

            # 4) Binary PNG upload over active ProxyJump session
            sample_png = b"\x89PNG\r\n\x1a\n" + bytes(range(200))
            remote_path = await sess.upload_image(sample_png, file_extension="png")
            assert remote_path in uploaded_records
            assert uploaded_records[remote_path] == sample_png

            await mgr.shutdown_all()

            # 5) Mismatched fingerprint -> blocked BEFORE auth
            bad_target = HostProfile(
                id="bad-fp",
                name="BadFP",
                host="127.0.0.1",
                port=target_port,
                username="dev",
                fingerprint="SHA256:" + ("B" * 43),
                auth_method="sshKey",
                ssh_key_id=client_key_rec.id,
            )
            store.save_hosts([bad_target])
            mgr2 = SessionManager(store=store, key_vault=kv, cred_vault=cv)
            prev_count = len(target_srv_instances)
            sess_bad = await mgr2.create_and_connect(bad_target.id, open_as_shell=True)
            for _ in range(40):
                if sess_bad.state == "error":
                    break
                await asyncio.sleep(0.05)
            assert sess_bad.state == "error"
            assert "mismatch" in sess_bad.notice.lower()
            assert len(target_srv_instances) == prev_count or target_srv_instances[-1].auth_attempts == 0
            await mgr2.shutdown_all()
        finally:
            target_server.close()
            jump_server.close()

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 4. ASGI HTTP + WebSocket API Tests
# ---------------------------------------------------------------------------


def test_http_auth_crud_and_ws_api(tmp_path: Path) -> None:
    app = create_app(data_dir=tmp_path, auth_token="secret-test-token", use_keyring=False)
    with TestClient(app) as client:
        # Unauthenticated rejected
        assert client.get("/api/bootstrap").status_code == 403

        # Bad Origin rejected even with token
        r_bad_origin = client.get(
            "/api/bootstrap",
            headers={"X-MuxSSH-Token": "secret-test-token", "Origin": "https://evil.example"},
        )
        assert r_bad_origin.status_code == 403

        # Cookie auth via GET /?token=...
        r_home = client.get("/?token=secret-test-token", follow_redirects=False)
        assert r_home.status_code == 302
        assert "muxssh_token" in r_home.cookies

        # Bootstrap works with cookie
        boot = client.get("/api/bootstrap")
        assert boot.status_code == 200
        body = boot.json()
        assert len(body["themes"]) == 7
        assert len(body["snippets"]) >= 3

        # Key generation & Host CRUD
        kres = client.post("/api/keys/generate", json={"name": "APITestKey"})
        assert kres.status_code == 200
        key_id = kres.json()["key"]["id"]

        hres = client.post(
            "/api/hosts",
            json={
                "name": "APIHost",
                "host": "127.0.0.1",
                "port": 2222,
                "username": "dev",
                "auth_method": "sshKey",
                "ssh_key_id": key_id,
            },
        )
        assert hres.status_code == 200
        host_id = hres.json()["host"]["id"]

        pres = client.put(
            "/api/preferences",
            json={"theme_id": "pureBlack", "font_size": 15, "app_language": "zh-Hans", "image_path_format": "atMention"},
        )
        assert pres.status_code == 200
        assert pres.json()["preferences"]["image_path_format"] == "atMention"

        # Delete host cleans up cleanly
        dres = client.delete(f"/api/hosts/{host_id}")
        assert dres.status_code == 200
        assert dres.json()["hosts"] == []


def test_http_websocket_and_image_upload_endpoint(tmp_path: Path) -> None:
    uploaded_records: dict[str, bytes] = {}
    server_key = asyncssh.generate_private_key("ssh-ed25519")
    server_fp = normalize_sha256_fingerprint(server_key.get_fingerprint("sha256"))

    app = create_app(data_dir=tmp_path, auth_token="ws-token-123", use_keyring=False)
    with TestClient(app) as client:
        # Spin up a loopback SSH server on the app portal/event loop or standalone thread
        import threading

        loop_ready = threading.Event()
        port_holder: list[int] = []
        stop_holder: list[tuple[asyncio.AbstractEventLoop, asyncio.Future[None]]] = []

        def run_ssh_server() -> None:
            async def runner() -> None:
                srv = await asyncssh.create_server(
                    lambda: _LoopbackSSHServer("dev", "pw123"),
                    "127.0.0.1",
                    0,
                    server_host_keys=[server_key],
                    process_factory=_make_process_factory(uploaded_records),
                    encoding=None,
                )
                port_holder.append(srv.sockets[0].getsockname()[1])
                stop_fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
                stop_holder.append((asyncio.get_running_loop(), stop_fut))
                loop_ready.set()
                try:
                    await stop_fut
                finally:
                    srv.close()

            asyncio.run(runner())

        t = threading.Thread(target=run_ssh_server, daemon=True)
        t.start()
        assert loop_ready.wait(timeout=5)
        ssh_port = port_holder[0]

        try:
            headers = {"X-MuxSSH-Token": "ws-token-123"}
            hres = client.post(
                "/api/hosts",
                headers=headers,
                json={
                    "name": "WSHost",
                    "host": "127.0.0.1",
                    "port": ssh_port,
                    "username": "dev",
                    "fingerprint": server_fp,
                    "auth_method": "password",
                    "password": "pw123",
                },
            )
            assert hres.status_code == 200
            host_id = hres.json()["host"]["id"]

            sres = client.post(
                "/api/sessions",
                headers=headers,
                json={"host_id": host_id, "open_as_shell": True},
            )
            assert sres.status_code == 200
            sid = sres.json()["session"]["id"]

            with client.websocket_connect(f"/ws/sessions/{sid}?token=ws-token-123") as ws:
                saw_ready = False
                for _ in range(15):
                    msg = ws.receive_json()
                    if msg.get("type") == "output" and b"MUXSSH_PTY_READY" in base64.b64decode(msg["data"]):
                        saw_ready = True
                        break
                assert saw_ready

                png_bytes = b"\x89PNG\r\n\x1a\n" + b"muxssh-ws-img"
                ures = client.post(
                    f"/api/sessions/{sid}/upload-image?insert=1",
                    headers={**headers, "X-Image-Ext": "png"},
                    content=png_bytes,
                )
                assert ures.status_code == 200
                udata = ures.json()
                assert udata["remote_path"] in uploaded_records
                assert uploaded_records[udata["remote_path"]] == png_bytes
                assert udata["inserted_text"] == udata["remote_path"] + " "

            client.delete(f"/api/sessions/{sid}", headers=headers)
        finally:
            if stop_holder:
                srv_loop, stop_fut = stop_holder[0]
                srv_loop.call_soon_threadsafe(stop_fut.set_result, None)
            t.join(timeout=3)


def test_asyncssh_connect_disables_ssh_config_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure both jump and target connections pass config=() to avoid GBK decode errors on Windows."""
    seen_kwargs: list[dict[str, object]] = []

    async def _fake_connect(*_args: object, **kwargs: object) -> object:
        seen_kwargs.append(dict(kwargs))
        raise RuntimeError("STOP_AFTER_CAPTURE")

    monkeypatch.setattr(asyncssh, "connect", _fake_connect)

    with tempfile.TemporaryDirectory() as tmp:
        store = ConfigStore(base_dir=Path(tmp))
        key_vault = KeyVault(store)
        cred_vault = CredentialVault(use_keyring=False)
        jump = HostProfile(id="jump-1", name="Jump", host="127.0.0.1", port=22, username="ops", auth_method="password")
        target = HostProfile(
            id="target-1",
            name="Target",
            host="127.0.0.2",
            port=22,
            username="dev",
            auth_method="password",
            jump_host_id="jump-1",
        )
        manager = SessionManager(store=store, key_vault=key_vault, cred_vault=cred_vault)

        async def _run_direct_and_jump() -> None:
            from muxssh_desktop.ssh_manager import TerminalSession

            s_direct = TerminalSession(
                session_id="s-direct",
                profile=target,
                jump_profile=None,
                tmux_config=TmuxConfig(enabled=False),
                open_as_shell=True,
                key_vault=key_vault,
                cred_vault=cred_vault,
                keep_alive_seconds=0,
            )
            await s_direct.connect(password="pw")

            s_jump = TerminalSession(
                session_id="s-jump",
                profile=target,
                jump_profile=jump,
                tmux_config=TmuxConfig(enabled=False),
                open_as_shell=True,
                key_vault=key_vault,
                cred_vault=cred_vault,
                keep_alive_seconds=0,
            )
            await s_jump.connect(password="pw", jump_password="jpw")
            _ = manager

        asyncio.run(_run_direct_and_jump())

    assert len(seen_kwargs) == 2
    assert all(kw.get("config") == () for kw in seen_kwargs)
    assert all(kw.get("known_hosts") == () for kw in seen_kwargs)


def test_voice_helpers_and_preferences_roundtrip() -> None:
    from muxssh_desktop.voice import build_multipart_form, strip_stt_tags

    assert strip_stt_tags("<|zh|><|NEUTRAL|><|Speech|>查看 git status<|end|>") == "查看 git status"
    assert strip_stt_tags("  hello tmux  ") == "hello tmux"

    body, ct = build_multipart_form(
        [("model", "FunAudioLLM/SenseVoiceSmall"), ("prompt", "tmux, git")],
        ("file", "voice.wav", "audio/wav", b"RIFF0000WAVE"),
    )
    assert ct.startswith("multipart/form-data; boundary=")
    assert b'name="model"' in body
    assert b"FunAudioLLM/SenseVoiceSmall" in body
    assert b'filename="voice.wav"' in body
    assert b"RIFF0000WAVE" in body

    prefs = TerminalPreferences.from_dict(
        {
            "voice_provider": "openai",
            "voice_base_url": "https://api.openai.com/v1",
            "voice_model": "gpt-4o-mini-transcribe",
            "voice_polish_enabled": True,
            "voice_polish_model": "gpt-4o-mini",
            "voice_prompt": "Swift, Codex",
        }
    )
    assert prefs.voice_provider == "openai"
    assert prefs.voice_polish_enabled is True
    assert TerminalPreferences.from_dict(prefs.to_dict()).voice_model == "gpt-4o-mini-transcribe"
    assert TerminalPreferences.from_dict({"voice_provider": "invalid"}).voice_provider == "siliconflow"


def test_voice_api_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    import muxssh_desktop.server as server_mod

    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(data_dir=Path(tmp), auth_token="voice-tok", use_keyring=False)
        client = TestClient(app)
        headers = {"X-MuxSSH-Token": "voice-tok"}

        boot = client.get("/api/bootstrap", headers=headers)
        assert boot.status_code == 200
        assert boot.json()["voice_has_api_key"] is False
        assert "siliconflow" in boot.json()["voice_presets"]

        missing = client.post(
            "/api/voice/transcribe",
            headers={**headers, "Content-Type": "audio/wav"},
            content=b"\x00" * 128,
        )
        assert missing.status_code == 400
        assert missing.json()["code"] == "VOICE_KEY_MISSING"

        saved = client.put("/api/voice/api-key", headers=headers, json={"api_key": "sk-test-123"})
        assert saved.status_code == 200
        assert saved.json()["voice_has_api_key"] is True

        captured: dict[str, object] = {}

        def _fake_transcribe(data, filename, content_type, **kwargs):
            captured["len"] = len(data)
            captured["model"] = kwargs["model"]
            captured["api_key"] = kwargs["api_key"]
            return "<|zh|>嗯帮我查一下 tee mux 状态"

        def _fake_polish(raw_text, **kwargs):
            captured["polish_model"] = kwargs["polish_model"]
            return "帮我查一下 tmux 状态", True

        monkeypatch.setattr(server_mod, "transcribe_audio", _fake_transcribe)
        monkeypatch.setattr(server_mod, "polish_transcript", _fake_polish)

        client.put(
            "/api/preferences",
            headers=headers,
            json={"voice_polish_enabled": True, "voice_polish_model": "Qwen/Qwen2.5-7B-Instruct"},
        )
        res = client.post(
            "/api/voice/transcribe",
            headers={**headers, "Content-Type": "audio/wav", "X-Audio-Filename": "voice.wav"},
            content=b"\x00" * 200,
        )
        assert res.status_code == 200
        assert res.json() == {
            "text": "帮我查一下 tmux 状态",
            "raw_text": "<|zh|>嗯帮我查一下 tee mux 状态",
            "polished": True,
        }
        assert captured["api_key"] == "sk-test-123"
        assert captured["polish_model"] == "Qwen/Qwen2.5-7B-Instruct"

        deleted = client.delete("/api/voice/api-key", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["voice_has_api_key"] is False


def test_updater_version_compare_and_api(monkeypatch: pytest.MonkeyPatch) -> None:
    import muxssh_desktop.updater as updater_mod
    from muxssh_desktop.updater import is_newer_version, parse_version_tuple

    assert parse_version_tuple("v1.2.3") == (1, 2, 3)
    assert parse_version_tuple("1.0.0-b9") == (1, 0, 0)
    assert is_newer_version("1.2.0", "1.1.1") is True
    assert is_newer_version("1.10.0", "1.2.0") is True
    assert is_newer_version("1.2.0", "1.2.0") is False
    assert is_newer_version("1.1.9", "1.2.0") is False

    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(data_dir=Path(tmp), auth_token="upd-tok", use_keyring=False)
        client = TestClient(app)
        headers = {"X-MuxSSH-Token": "upd-tok"}

        monkeypatch.setattr(updater_mod, "fetch_latest_pypi_version", lambda: "9.9.9")
        res = client.get("/api/update/status?force=1", headers=headers)
        assert res.status_code == 200
        st = res.json()
        assert st["latest_version"] == "9.9.9"
        assert st["update_available"] is True
        assert st["error"] is None

        from muxssh_desktop import __version__

        monkeypatch.setattr(updater_mod, "fetch_latest_pypi_version", lambda: __version__)
        res2 = client.get("/api/update/status?force=1", headers=headers)
        assert res2.status_code == 200
        assert res2.json()["update_available"] is False

        monkeypatch.setattr(updater_mod, "fetch_latest_pypi_version", lambda: None)
        res3 = client.get("/api/update/status?force=1", headers=headers)
        assert res3.status_code == 200
        assert res3.json()["error"] == "unreachable"

        monkeypatch.setattr(updater_mod.UpdateManager, "run_pip_upgrade", lambda self: (True, "Successfully installed muxssh-desktop-9.9.9"))
        up = client.post("/api/update/upgrade", headers=headers)
        assert up.status_code == 200
        assert up.json()["ok"] is True
        assert up.json()["can_restart"] is True


def test_sftp_list_upload_download_and_mkdir(tmp_path: Path) -> None:
    import socket
    import threading
    import time
    from urllib.parse import quote

    sftp_root = tmp_path / "sftp_root"
    sftp_root.mkdir()
    (sftp_root / "alpha.txt").write_text("hello", encoding="utf-8")
    (sftp_root / "z_folder").mkdir()
    data_dir = tmp_path / "config"
    data_dir.mkdir()

    host_key = asyncssh.generate_private_key("ssh-ed25519")
    host_fp = normalize_sha256_fingerprint(host_key.get_fingerprint("sha256"))

    # Reserve a free port before starting the background SSH server loop
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    ready = threading.Event()
    stop_evt = threading.Event()
    server_err: list[Exception] = []

    def run_ssh_server() -> None:
        async def serve() -> None:
            server = await asyncssh.create_server(
                lambda: _LoopbackSSHServer("dev", "pw"),
                "127.0.0.1",
                port,
                server_host_keys=[host_key],
                process_factory=_make_process_factory({}),
                sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=str(sftp_root)),
                encoding=None,
            )
            ready.set()
            try:
                while not stop_evt.is_set():
                    await asyncio.sleep(0.05)
            finally:
                server.close()
                await server.wait_closed()

        try:
            asyncio.run(serve())
        except Exception as exc:
            server_err.append(exc)
            ready.set()

    thread = threading.Thread(target=run_ssh_server, daemon=True)
    thread.start()
    assert ready.wait(timeout=5.0)
    assert not server_err, f"SSH server failed: {server_err}"

    try:
        app = create_app(data_dir=data_dir, auth_token="sftp-tok", use_keyring=False)
        headers = {"X-MuxSSH-Token": "sftp-tok"}
        with TestClient(app) as client:
            hres = client.post(
                "/api/hosts",
                headers=headers,
                json={
                    "name": "SFTP Loop",
                    "host": "127.0.0.1",
                    "port": port,
                    "username": "dev",
                    "auth_method": "password",
                    "password": "pw",
                    "fingerprint": host_fp,
                    "tmux": {"enabled": False},
                },
            )
            assert hres.status_code == 200
            host_id = hres.json()["host"]["id"]

            sres = client.post(
                "/api/sessions",
                headers=headers,
                json={"host_id": host_id, "open_as_shell": True, "password": "pw"},
            )
            assert sres.status_code == 200
            sid = sres.json()["session"]["id"]

            # Wait for session to become live
            deadline = time.time() + 8.0
            state = ""
            while time.time() < deadline:
                lst = client.get("/api/sessions", headers=headers).json()["sessions"]
                cur = next((x for x in lst if x["id"] == sid), None)
                if cur and cur["state"] == "live":
                    state = "live"
                    break
                time.sleep(0.05)
            assert state == "live"

            # 1. List root directory (dirs sorted before files)
            lres = client.get(f"/api/sessions/{sid}/sftp/list", headers=headers)
            assert lres.status_code == 200
            listing = lres.json()
            assert listing["path"] == "/"
            names = [e["name"] for e in listing["entries"]]
            assert names == ["z_folder", "alpha.txt"]
            assert listing["entries"][0]["is_dir"] is True
            assert listing["entries"][1]["is_dir"] is False

            # 2. mkdir & invalid name guard
            bad_mk = client.post(
                f"/api/sessions/{sid}/sftp/mkdir",
                headers=headers,
                json={"path": "/", "name": "../bad"},
            )
            assert bad_mk.status_code == 400
            mk = client.post(
                f"/api/sessions/{sid}/sftp/mkdir",
                headers=headers,
                json={"path": "/", "name": "docs"},
            )
            assert mk.status_code == 200
            assert mk.json()["path"] == "/docs"
            assert (sftp_root / "docs").is_dir()

            # 3. Upload binary file with Unicode filename & traversal guard
            unicode_name = "测试报告 2026.bin"
            payload = bytes(range(256)) * 300
            bad_up = client.post(
                f"/api/sessions/{sid}/sftp/upload?path=/docs&filename=../evil.txt",
                headers=headers,
                content=b"bad",
            )
            assert bad_up.status_code == 400

            up = client.post(
                f"/api/sessions/{sid}/sftp/upload?path=/docs&filename={quote(unicode_name)}",
                headers=headers,
                content=payload,
            )
            assert up.status_code == 200
            up_data = up.json()
            assert up_data["path"] == f"/docs/{unicode_name}"
            assert up_data["size"] == len(payload)
            assert (sftp_root / "docs" / unicode_name).read_bytes() == payload

            # 4. Download file & verify Content-Disposition + exact bytes
            dl = client.get(
                f"/api/sessions/{sid}/sftp/download?path={quote('/docs/' + unicode_name)}",
                headers=headers,
            )
            assert dl.status_code == 200
            cd = dl.headers.get("content-disposition", "")
            assert "filename*=UTF-8''" in cd
            assert dl.content == payload

            # Downloading a directory should fail with 400
            bad_dl = client.get(
                f"/api/sessions/{sid}/sftp/download?path=/docs",
                headers=headers,
            )
            assert bad_dl.status_code == 400

            # Clean close
            cres = client.delete(f"/api/sessions/{sid}", headers=headers)
            assert cres.status_code == 200
    finally:
        stop_evt.set()
        thread.join(timeout=5.0)


def test_tmux_kill_api_endpoint(tmp_path: Path) -> None:
    import socket
    import threading
    import time

    killed_cmds: list[str] = []

    async def process_factory(process: asyncssh.SSHServerProcess[bytes]) -> None:
        cmd_bytes = process.command
        cmd = (
            cmd_bytes
            if isinstance(cmd_bytes, str)
            else (cmd_bytes.decode("utf-8", errors="replace") if cmd_bytes else "")
        )
        if cmd:
            if cmd.strip() == "true":
                process.exit(0)
                return
            if "tmux kill-session" in cmd:
                killed_cmds.append(cmd)
                process.exit(0)
                return
            if "tmux list-sessions" in cmd:
                process.stdout.write(b"__TMUX_VER__\ttmux 3.8\n__TMUX_MOUSE__\ton\n")
                process.exit(0)
                return
            process.exit(0)
            return
        try:
            await process.stdin.read()
        except Exception:
            pass
        process.exit(0)

    host_key = asyncssh.generate_private_key("ssh-ed25519")
    host_fp = normalize_sha256_fingerprint(host_key.get_fingerprint("sha256"))

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    ready = threading.Event()
    stop_evt = threading.Event()

    def run_ssh_server() -> None:
        async def serve() -> None:
            server = await asyncssh.create_server(
                lambda: _LoopbackSSHServer("dev", "pw"),
                "127.0.0.1",
                port,
                server_host_keys=[host_key],
                process_factory=process_factory,
                encoding=None,
            )
            ready.set()
            try:
                while not stop_evt.is_set():
                    await asyncio.sleep(0.05)
            finally:
                server.close()
                await server.wait_closed()

        asyncio.run(serve())

    thread = threading.Thread(target=run_ssh_server, daemon=True)
    thread.start()
    assert ready.wait(timeout=5.0)

    try:
        app = create_app(data_dir=tmp_path, auth_token="kill-tok", use_keyring=False)
        headers = {"X-MuxSSH-Token": "kill-tok"}
        with TestClient(app) as client:
            host_id = client.post(
                "/api/hosts",
                headers=headers,
                json={
                    "name": "Kill Loop",
                    "host": "127.0.0.1",
                    "port": port,
                    "username": "dev",
                    "auth_method": "password",
                    "password": "pw",
                    "fingerprint": host_fp,
                    "tmux": {"enabled": False},
                },
            ).json()["host"]["id"]
            sid = client.post(
                "/api/sessions",
                headers=headers,
                json={"host_id": host_id, "open_as_shell": True, "password": "pw"},
            ).json()["session"]["id"]

            deadline = time.time() + 8.0
            while time.time() < deadline:
                lst = client.get("/api/sessions", headers=headers).json()["sessions"]
                cur = next((x for x in lst if x["id"] == sid), None)
                if cur and cur["state"] == "live":
                    break
                time.sleep(0.05)

            bad = client.post(
                f"/api/sessions/{sid}/tmux/kill",
                headers=headers,
                json={"name": "bad:name"},
            )
            assert bad.status_code == 400

            ok = client.post(
                f"/api/sessions/{sid}/tmux/kill",
                headers=headers,
                json={"name": "work"},
            )
            assert ok.status_code == 200
            assert ok.json()["ok"] is True
            assert len(killed_cmds) == 1
            assert "tmux kill-session -t '=work'" in killed_cmds[0]

            client.delete(f"/api/sessions/{sid}", headers=headers)
    finally:
        stop_evt.set()
        thread.join(timeout=5.0)


def test_tmux_rename_api_endpoint(tmp_path: Path) -> None:
    import socket
    import threading
    import time

    renamed_cmds: list[str] = []

    async def process_factory(process: asyncssh.SSHServerProcess[bytes]) -> None:
        cmd_bytes = process.command
        cmd = (
            cmd_bytes
            if isinstance(cmd_bytes, str)
            else (cmd_bytes.decode("utf-8", errors="replace") if cmd_bytes else "")
        )
        if cmd:
            if cmd.strip() == "true":
                process.exit(0)
                return
            if "exec tmux -u new-session" in cmd:
                try:
                    await process.stdin.read()
                except Exception:
                    pass
                process.exit(0)
                return
            if "tmux rename-session" in cmd:
                renamed_cmds.append(cmd)
                process.exit(0)
                return
            if "tmux list-sessions" in cmd:
                process.stdout.write(b"__TMUX_VER__\ttmux 3.8\n__TMUX_MOUSE__\ton\n")
                process.exit(0)
                return
            process.exit(0)
            return
        try:
            await process.stdin.read()
        except Exception:
            pass
        process.exit(0)

    host_key = asyncssh.generate_private_key("ssh-ed25519")
    host_fp = normalize_sha256_fingerprint(host_key.get_fingerprint("sha256"))

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    ready = threading.Event()
    stop_evt = threading.Event()

    def run_ssh_server() -> None:
        async def serve() -> None:
            server = await asyncssh.create_server(
                lambda: _LoopbackSSHServer("dev", "pw"),
                "127.0.0.1",
                port,
                server_host_keys=[host_key],
                process_factory=process_factory,
                encoding=None,
            )
            ready.set()
            try:
                while not stop_evt.is_set():
                    await asyncio.sleep(0.05)
            finally:
                server.close()
                await server.wait_closed()

        asyncio.run(serve())

    thread = threading.Thread(target=run_ssh_server, daemon=True)
    thread.start()
    assert ready.wait(timeout=5.0)

    try:
        app = create_app(data_dir=tmp_path, auth_token="ren-tok", use_keyring=False)
        headers = {"X-MuxSSH-Token": "ren-tok"}
        with TestClient(app) as client:
            host_id = client.post(
                "/api/hosts",
                headers=headers,
                json={
                    "name": "Rename Loop",
                    "host": "127.0.0.1",
                    "port": port,
                    "username": "dev",
                    "auth_method": "password",
                    "password": "pw",
                    "fingerprint": host_fp,
                    "tmux": {"enabled": True, "session_name": "old"},
                },
            ).json()["host"]["id"]
            sid = client.post(
                "/api/sessions",
                headers=headers,
                json={"host_id": host_id, "open_as_shell": False, "password": "pw"},
            ).json()["session"]["id"]

            deadline = time.time() + 8.0
            while time.time() < deadline:
                lst = client.get("/api/sessions", headers=headers).json()["sessions"]
                cur = next((x for x in lst if x["id"] == sid), None)
                if cur and cur["state"] == "live":
                    break
                time.sleep(0.05)

            bad = client.post(
                f"/api/sessions/{sid}/tmux/rename",
                headers=headers,
                json={"old_name": "old", "new_name": "bad:name"},
            )
            assert bad.status_code == 400

            same = client.post(
                f"/api/sessions/{sid}/tmux/rename",
                headers=headers,
                json={"old_name": "old", "new_name": "old"},
            )
            assert same.status_code == 400

            ok = client.post(
                f"/api/sessions/{sid}/tmux/rename",
                headers=headers,
                json={"old_name": "old", "new_name": "newname"},
            )
            assert ok.status_code == 200
            body = ok.json()
            assert body["ok"] is True
            assert len(renamed_cmds) == 1
            assert "tmux rename-session -t '=old' 'newname'" in renamed_cmds[0]
            assert body["session"]["tmux_config"]["session_name"] == "newname"
            assert "newname" in body["session"]["title"]

            client.delete(f"/api/sessions/{sid}", headers=headers)
    finally:
        stop_evt.set()
        thread.join(timeout=5.0)






