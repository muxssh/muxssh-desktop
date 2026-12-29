"""AsyncSSH session management, ProxyJump tunneling, TOFU pinning, tmux, and image upload."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
import posixpath
import stat
import time
from typing import Any, Awaitable, Callable

import asyncssh

from .models import (
    HostProfile,
    ImageUploadPolicy,
    TmuxCommandBuilder,
    TmuxConfig,
    WorkspaceTabBlueprint,
    new_id,
    normalize_sha256_fingerprint,
    resolve_jump_host,
    shell_single_quote,
)
from .storage import ConfigStore, CredentialVault, KeyVault


class PasswordRequiredError(Exception):
    pass


MAX_SFTP_UPLOAD_BYTES = 512 * 1024 * 1024  # 512 MB


def _validate_sftp_entry_name(name: str) -> str:
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise ValueError("Invalid file or folder name.")
    return name


async def _resolve_sftp_path(
    sftp: asyncssh.SFTPClient, raw_path: str | None
) -> tuple[str, str]:
    home = await sftp.realpath(".")
    cleaned = (raw_path or "").strip()
    if not cleaned or cleaned == "~":
        target = home
    elif cleaned.startswith("~/"):
        target = posixpath.join(home, cleaned[2:])
    else:
        target = cleaned
    resolved = await sftp.realpath(target)
    return resolved, home


@dataclass
class TOFUProbeOutcome:
    role: str = ""
    host: str = ""
    port: int = 22
    key_type: str = ""
    received_fingerprint: str = ""
    expected_fingerprint: str = ""
    reason: str = ""  # "untrusted" | "mismatch"


class _TOFUSSHClient(asyncssh.SSHClient):
    def __init__(
        self,
        role: str,
        host: str,
        port: int,
        expected_fingerprint: str,
        outcome: TOFUProbeOutcome,
    ) -> None:
        self.role = role
        self.host = host
        self.port = port
        self.expected = normalize_sha256_fingerprint(expected_fingerprint)
        self.outcome = outcome

    def validate_host_public_key(
        self, host: str, addr: str, port: int, key: asyncssh.SSHKey
    ) -> bool:
        received = normalize_sha256_fingerprint(key.get_fingerprint("sha256"))
        key_type = key.get_algorithm()
        if not self.expected:
            self.outcome.role = self.role
            self.outcome.host = self.host
            self.outcome.port = self.port
            self.outcome.key_type = key_type
            self.outcome.received_fingerprint = received
            self.outcome.expected_fingerprint = ""
            self.outcome.reason = "untrusted"
            return False
        if received != self.expected:
            self.outcome.role = self.role
            self.outcome.host = self.host
            self.outcome.port = self.port
            self.outcome.key_type = key_type
            self.outcome.received_fingerprint = received
            self.outcome.expected_fingerprint = self.expected
            self.outcome.reason = "mismatch"
            return False
        return True


EventCallback = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class TerminalSession:
    session_id: str
    profile: HostProfile
    jump_profile: HostProfile | None
    tmux_config: TmuxConfig
    open_as_shell: bool
    key_vault: KeyVault
    cred_vault: CredentialVault
    keep_alive_seconds: int = 25

    state: str = "disconnected"  # "connecting" | "live" | "tofu" | "disconnected" | "error"
    notice: str = ""
    needs_password: bool = False
    latency_ms: int | None = None
    tmux_status: dict[str, Any] = field(
        default_factory=lambda: {"supported": False, "mouse_enabled": False, "sessions": []}
    )
    pending_tofu: dict[str, Any] | None = None

    _conn: asyncssh.SSHClientConnection | None = field(default=None, init=False, repr=False)
    _jump_conn: asyncssh.SSHClientConnection | None = field(default=None, init=False, repr=False)
    _process: asyncssh.SSHClientProcess[bytes] | None = field(default=None, init=False, repr=False)
    _reader_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _keepalive_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _ring_buffer: bytearray = field(default_factory=bytearray, init=False, repr=False)
    _ring_limit: int = field(default=256 * 1024, init=False, repr=False)
    _subscribers: set[EventCallback] = field(default_factory=set, init=False, repr=False)
    _attempt: int = field(default=0, init=False, repr=False)
    _cols: int = field(default=100, init=False, repr=False)
    _rows: int = field(default=32, init=False, repr=False)
    _last_password: str | None = field(default=None, init=False, repr=False)
    _last_jump_password: str | None = field(default=None, init=False, repr=False)

    @property
    def title(self) -> str:
        base = self.profile.display_name
        if not self.open_as_shell and self.tmux_config.enabled:
            sname = self.tmux_config.session_name.strip()
            return f"{base} · {sname or 'tmux'}"
        return f"{base} · Shell"

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.session_id,
            "host_id": self.profile.id,
            "title": self.title,
            "host_display_name": self.profile.display_name,
            "jump_display_name": self.jump_profile.display_name if self.jump_profile else None,
            "state": self.state,
            "notice": self.notice,
            "needs_password": self.needs_password,
            "latency_ms": self.latency_ms,
            "tmux_config": self.tmux_config.to_dict(),
            "open_as_shell": self.open_as_shell,
            "tmux_status": self.tmux_status,
            "pending_tofu": self.pending_tofu,
        }

    def subscribe(self, cb: EventCallback) -> None:
        self._subscribers.add(cb)

    def unsubscribe(self, cb: EventCallback) -> None:
        self._subscribers.discard(cb)

    def replay_bytes_b64(self) -> str:
        if not self._ring_buffer:
            return ""
        return base64.b64encode(bytes(self._ring_buffer)).decode("ascii")

    async def _emit(self, payload: dict[str, Any]) -> None:
        for cb in list(self._subscribers):
            try:
                await cb(payload)
            except Exception:
                self._subscribers.discard(cb)

    async def _emit_state(self) -> None:
        await self._emit({"type": "state", "session": self.summary()})

    def _append_output(self, data: bytes) -> None:
        if not data:
            return
        self._ring_buffer.extend(data)
        overflow = len(self._ring_buffer) - self._ring_limit
        if overflow > 0:
            del self._ring_buffer[:overflow]

    def _resolve_auth_kwargs(
        self, profile: HostProfile, explicit_password: str | None
    ) -> dict[str, Any]:
        if profile.auth_method == "sshKey":
            try:
                key = self.key_vault.load_private_key_for_host(profile)
            except asyncssh.KeyImportError as exc:
                raise ValueError(
                    "Private key could not be loaded (if encrypted with a passphrase, import it in SSH Keys with its passphrase)."
                ) from exc
            return {
                "client_keys": [key],
                "agent_path": None,
                "password": None,
                "preferred_auth": ["publickey"],
            }
        pw = explicit_password if explicit_password is not None else self.cred_vault.get_password(profile.id)
        if pw is None:
            raise PasswordRequiredError("PASSWORD_REQUIRED")
        return {
            "password": pw,
            "client_keys": [],
            "agent_path": None,
            "preferred_auth": ["password", "keyboard-interactive"],
        }

    async def connect(
        self,
        password: str | None = None,
        jump_password: str | None = None,
        cols: int = 100,
        rows: int = 32,
        preserve_buffer: bool = True,
    ) -> None:
        await self.disconnect(keep_state=True, clear_buffer=not preserve_buffer)
        self._attempt += 1
        attempt = self._attempt
        self._cols = max(20, min(400, cols))
        self._rows = max(8, min(200, rows))
        if password is not None:
            self._last_password = password
        if jump_password is not None:
            self._last_jump_password = jump_password

        self.state = "connecting"
        self.notice = ""
        self.needs_password = False
        self.pending_tofu = None
        await self._emit_state()

        target_probe = TOFUProbeOutcome()
        jump_probe = TOFUProbeOutcome()
        keepalive = self.keep_alive_seconds if self.keep_alive_seconds > 0 else None

        try:
            if self.jump_profile is not None:
                jump_auth = self._resolve_auth_kwargs(self.jump_profile, self._last_jump_password)
                self._jump_conn = await asyncssh.connect(
                    self.jump_profile.host,
                    port=self.jump_profile.port,
                    username=self.jump_profile.username,
                    known_hosts=(),
                    config=(),
                    server_host_key_algs="default",
                    client_factory=lambda: _TOFUSSHClient(
                        role="jump",
                        host=self.jump_profile.host,
                        port=self.jump_profile.port,
                        expected_fingerprint=self.jump_profile.fingerprint,
                        outcome=jump_probe,
                    ),
                    connect_timeout=12,
                    keepalive_interval=keepalive,
                    keepalive_count_max=3,
                    **jump_auth,
                )

            target_auth = self._resolve_auth_kwargs(self.profile, self._last_password)
            connect_kwargs: dict[str, Any] = {
                "port": self.profile.port,
                "username": self.profile.username,
                "known_hosts": (),
                "config": (),
                "server_host_key_algs": "default",
                "client_factory": lambda: _TOFUSSHClient(
                    role="target",
                    host=self.profile.host,
                    port=self.profile.port,
                    expected_fingerprint=self.profile.fingerprint,
                    outcome=target_probe,
                ),
                "connect_timeout": 15,
                "keepalive_interval": keepalive,
                "keepalive_count_max": 3,
                **target_auth,
            }
            if self._jump_conn is not None:
                connect_kwargs["tunnel"] = self._jump_conn

            self._conn = await asyncssh.connect(self.profile.host, **connect_kwargs)
            if self._attempt != attempt:
                await self._close_connections()
                return

            launch_cmd = TmuxCommandBuilder.build_launch_command(
                self.tmux_config, open_as_shell=self.open_as_shell
            )
            self._process = await self._conn.create_process(
                command=launch_cmd,
                term_type="xterm-256color",
                term_size=(self._cols, self._rows),
                term_modes={getattr(asyncssh, "PTY_IUTF8", 42): 1},
                env={"LANG": "en_US.UTF-8", "LC_CTYPE": "en_US.UTF-8"},
                encoding=None,
            )

            self.state = "live"
            self.notice = ""
            self.needs_password = False
            await self._emit_state()

            self._reader_task = asyncio.create_task(self._read_loop(attempt))
            self._keepalive_task = asyncio.create_task(self._keepalive_loop(attempt))
            asyncio.create_task(self._post_connect_init(attempt))

        except PasswordRequiredError:
            self.state = "error"
            self.needs_password = True
            self.notice = "Password required to connect to this host."
            print(f"[MuxSSH] {self.profile.display_name} ({self.profile.host}:{self.profile.port}): {self.notice}")
            await self._close_connections()
            await self._emit_state()
        except asyncssh.PermissionDenied as exc:
            await self._close_connections()
            self.state = "error"
            if self.profile.auth_method == "password":
                self.needs_password = True
                self.notice = f"Authentication failed: {exc}"
            else:
                self.notice = f"SSH key authentication rejected: {exc}"
            print(f"[MuxSSH] {self.profile.display_name} ({self.profile.host}:{self.profile.port}): {self.notice}")
            await self._emit_state()
        except Exception as exc:
            await self._close_connections()
            probe = target_probe if target_probe.reason else jump_probe
            if probe.reason == "untrusted":
                self.state = "tofu"
                self.pending_tofu = {
                    "role": probe.role,
                    "host_id": self.jump_profile.id if (probe.role == "jump" and self.jump_profile) else self.profile.id,
                    "host_display_name": self.jump_profile.display_name if (probe.role == "jump" and self.jump_profile) else self.profile.display_name,
                    "host": probe.host,
                    "port": probe.port,
                    "key_type": probe.key_type,
                    "fingerprint": probe.received_fingerprint,
                }
                self.notice = f"Verify {probe.role} host fingerprint ({probe.received_fingerprint})"
            elif probe.reason == "mismatch":
                self.state = "error"
                self.notice = (
                    f"{probe.role.capitalize()} host key mismatch! "
                    f"Server reported {probe.received_fingerprint}, expected {probe.expected_fingerprint}."
                )
            else:
                self.state = "error"
                self.notice = f"Connection failed: {exc}"
            print(f"[MuxSSH] {self.profile.display_name} ({self.profile.host}:{self.profile.port}): {self.notice}")
            await self._emit_state()

    async def _post_connect_init(self, attempt: int) -> None:
        if self._attempt != attempt or self.state != "live":
            return
        await self.probe_latency()
        if not self.open_as_shell and self.tmux_config.enabled:
            await asyncio.sleep(0.35)
            if self._attempt != attempt or self.state != "live":
                return
            await self.refresh_tmux_status()
            if self.tmux_status.get("supported") and self.tmux_config.auto_enable_mouse:
                await self.tmux_set_mouse(True)

    async def _read_loop(self, attempt: int) -> None:
        proc = self._process
        if proc is None:
            return

        async def drain(stream: Any) -> None:
            try:
                while self._attempt == attempt and self.state == "live":
                    chunk = await stream.read(16384)
                    if not chunk:
                        break
                    self._append_output(chunk)
                    await self._emit(
                        {
                            "type": "output",
                            "data": base64.b64encode(chunk).decode("ascii"),
                        }
                    )
            except Exception:
                pass

        try:
            await asyncio.gather(drain(proc.stdout), drain(proc.stderr))
            exit_status = None
            try:
                await proc.wait()
                exit_status = proc.exit_status
            except Exception:
                pass
            if self._attempt == attempt and self.state == "live":
                self.state = "disconnected"
                if exit_status not in (None, 0) and self.tmux_config.enabled and not self.open_as_shell:
                    self.notice = f"SSH/tmux exited with status {exit_status}."
                else:
                    self.notice = "SSH session disconnected."
                await self._close_connections()
                await self._emit_state()
        except asyncio.CancelledError:
            pass

    async def _keepalive_loop(self, attempt: int) -> None:
        try:
            while self._attempt == attempt and self.state == "live":
                interval = max(10, self.keep_alive_seconds or 25)
                await asyncio.sleep(interval)
                if self._attempt != attempt or self.state != "live":
                    break
                await self.probe_latency()
        except asyncio.CancelledError:
            pass

    async def write_input(self, data: bytes) -> None:
        if self.state != "live" or self._process is None or not data:
            return
        try:
            self._process.stdin.write(data)
        except Exception:
            pass

    async def resize(self, cols: int, rows: int) -> None:
        self._cols = max(20, min(400, cols))
        self._rows = max(8, min(200, rows))
        if self.state == "live" and self._process is not None:
            try:
                self._process.change_terminal_size(self._cols, self._rows)
            except Exception:
                pass

    async def run_control_command(
        self, command: str, timeout: float = 8.0, stdin_bytes: bytes | None = None
    ) -> tuple[int, bytes, bytes]:
        if self._conn is None or self.state != "live":
            raise RuntimeError("SSH session is not connected.")
        result = await asyncio.wait_for(
            self._conn.run(command, input=stdin_bytes, check=False, encoding=None),
            timeout=timeout,
        )
        exit_status = result.exit_status if result.exit_status is not None else -1
        return exit_status, result.stdout or b"", result.stderr or b""

    async def probe_latency(self) -> int | None:
        if self._conn is None or self.state != "live":
            return None
        start = time.monotonic()
        try:
            rc, _, _ = await self.run_control_command("true", timeout=4.0)
            elapsed = max(1, int(round((time.monotonic() - start) * 1000)))
            if rc >= 0:
                self.latency_ms = elapsed
                await self._emit_state()
                return elapsed
        except Exception:
            pass
        return self.latency_ms

    async def upload_image(self, data: bytes, file_extension: str) -> str:
        if self.state != "live" or self._conn is None:
            raise RuntimeError("Current tab is not connected.")
        if not data:
            raise ValueError("Image payload is empty.")
        if len(data) > ImageUploadPolicy.MAX_UPLOAD_BYTES:
            raise ValueError("Image exceeds 8 MB limit.")
        filename = ImageUploadPolicy.make_filename(file_extension=file_extension)
        cmd = ImageUploadPolicy.build_upload_command(filename)
        if not cmd:
            raise ValueError("Failed to generate remote upload filename.")
        rc, stdout_b, stderr_b = await self.run_control_command(
            cmd, timeout=30.0, stdin_bytes=data
        )
        if rc != 0:
            err = stderr_b.decode("utf-8", errors="replace").strip()
            raise RuntimeError(err or f"Upload failed with exit status {rc}.")
        stdout_text = stdout_b.decode("utf-8", errors="replace")
        remote_path = ImageUploadPolicy.parse_uploaded_path(stdout_text, filename)
        if not remote_path:
            raise RuntimeError("Could not verify remote image path.")
        return remote_path

    async def sftp_list_dir(self, path: str | None = None) -> dict[str, Any]:
        if self.state != "live" or self._conn is None:
            raise RuntimeError("Current tab is not connected.")
        async with self._conn.start_sftp_client() as sftp:
            cwd, home = await _resolve_sftp_path(sftp, path)
            dir_stat = await sftp.stat(cwd)
            if dir_stat.permissions is not None and not stat.S_ISDIR(dir_stat.permissions):
                raise ValueError("Target path is not a directory.")
            raw_entries = await sftp.readdir(cwd)
            entries: list[dict[str, Any]] = []
            for entry in raw_entries:
                name = entry.filename
                if isinstance(name, bytes):
                    name = name.decode("utf-8", errors="replace")
                if name in (".", ".."):
                    continue
                full_path = posixpath.join(cwd, name)
                attrs = entry.attrs
                perms = attrs.permissions
                is_link = bool(perms is not None and stat.S_ISLNK(perms))
                is_dir = bool(perms is not None and stat.S_ISDIR(perms))
                size = int(attrs.size or 0)
                mtime = int(attrs.mtime or 0)
                mode_str = stat.filemode(perms) if perms is not None else ""
                if is_link:
                    try:
                        target_st = await sftp.stat(full_path)
                        if target_st.permissions is not None:
                            is_dir = bool(stat.S_ISDIR(target_st.permissions))
                        size = int(target_st.size or size)
                    except (OSError, asyncssh.SFTPError):
                        pass
                entries.append(
                    {
                        "name": name,
                        "path": full_path,
                        "is_dir": is_dir,
                        "is_link": is_link,
                        "size": size,
                        "mtime": mtime,
                        "mode": mode_str,
                    }
                )
            entries.sort(key=lambda e: (0 if e["is_dir"] else 1, e["name"].lower()))
            parent = posixpath.dirname(cwd)
            if parent == cwd:
                parent = None
            return {"path": cwd, "parent": parent, "home": home, "entries": entries}

    async def sftp_upload_stream(
        self,
        remote_dir: str | None,
        filename: str,
        chunks: AsyncIterator[bytes],
    ) -> dict[str, Any]:
        if self.state != "live" or self._conn is None:
            raise RuntimeError("Current tab is not connected.")
        safe_name = _validate_sftp_entry_name(filename)
        async with self._conn.start_sftp_client() as sftp:
            target_dir, _ = await _resolve_sftp_path(sftp, remote_dir)
            dir_stat = await sftp.stat(target_dir)
            if dir_stat.permissions is not None and not stat.S_ISDIR(dir_stat.permissions):
                raise ValueError("Upload target path is not a directory.")
            remote_path = posixpath.join(target_dir, safe_name)
            total = 0
            async with sftp.open(remote_path, "wb") as remote_file:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_SFTP_UPLOAD_BYTES:
                        raise ValueError("File exceeds 512 MB upload limit.")
                    await remote_file.write(chunk)
            return {"path": remote_path, "name": safe_name, "size": total}

    async def sftp_open_download(
        self, remote_path: str
    ) -> tuple[str, int, AsyncIterator[bytes]]:
        if self.state != "live" or self._conn is None:
            raise RuntimeError("Current tab is not connected.")
        if not remote_path or not remote_path.strip():
            raise ValueError("Remote file path is required.")
        sftp = await self._conn.start_sftp_client()
        try:
            resolved, _ = await _resolve_sftp_path(sftp, remote_path)
            st = await sftp.stat(resolved)
            if st.permissions is not None and stat.S_ISDIR(st.permissions):
                raise ValueError("Cannot download a directory.")
            size = int(st.size or 0)
            filename = posixpath.basename(resolved) or "download"
            remote_file = await sftp.open(resolved, "rb")
        except Exception:
            try:
                sftp.exit()
                await sftp.wait_closed()
            except Exception:
                pass
            raise

        async def _stream() -> AsyncIterator[bytes]:
            try:
                while True:
                    chunk = await remote_file.read(65536)
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    await remote_file.close()
                except Exception:
                    pass
                try:
                    sftp.exit()
                    await sftp.wait_closed()
                except Exception:
                    pass

        return filename, size, _stream()

    async def sftp_mkdir(self, parent_dir: str | None, name: str) -> dict[str, Any]:
        if self.state != "live" or self._conn is None:
            raise RuntimeError("Current tab is not connected.")
        safe_name = _validate_sftp_entry_name(name)
        async with self._conn.start_sftp_client() as sftp:
            resolved_parent, _ = await _resolve_sftp_path(sftp, parent_dir)
            target = posixpath.join(resolved_parent, safe_name)
            await sftp.mkdir(target)
            return {"path": target, "name": safe_name}

    async def deploy_public_key(self, public_key: str) -> None:
        clean = public_key.strip()
        if not clean or "\n" in clean or "\r" in clean:
            raise ValueError("Invalid public key format.")
        quoted = shell_single_quote(clean)
        cmd = (
            "umask 077 && mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && "
            "chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys && "
            f"(grep -qxF {quoted} ~/.ssh/authorized_keys || printf '%s\\n' {quoted} >> ~/.ssh/authorized_keys)"
        )
        rc, _, stderr_b = await self.run_control_command(cmd, timeout=8.0)
        if rc != 0:
            err = stderr_b.decode("utf-8", errors="replace").strip()
            raise RuntimeError(err or f"Failed to deploy key (exit {rc}).")

    async def refresh_tmux_status(self) -> dict[str, Any]:
        if self.state != "live":
            return self.tmux_status
        try:
            rc, stdout_b, _ = await self.run_control_command(
                TmuxCommandBuilder.build_list_sessions_command(), timeout=6.0
            )
            if rc == 0:
                self.tmux_status = TmuxCommandBuilder.parse_list_sessions(
                    stdout_b.decode("utf-8", errors="replace")
                )
                await self._emit_state()
        except Exception:
            pass
        return self.tmux_status

    async def tmux_switch_session(self, name: str) -> bool:
        cmd = TmuxCommandBuilder.build_switch_session_command(name)
        if not cmd:
            raise ValueError("Invalid tmux session name.")
        clean_name = name.strip()
        rc, _, _ = await self.run_control_command(cmd, timeout=5.0)
        if rc == 0:
            self.tmux_config.session_name = clean_name
            await self.refresh_tmux_status()
            return True
        # Tab may currently be in a plain interactive shell; attach directly in PTY.
        attach_line = f"tmux -u attach-session -d -t {shell_single_quote(clean_name)}\r"
        await self.write_input(attach_line.encode("utf-8"))
        self.open_as_shell = False
        self.tmux_config.enabled = True
        self.tmux_config.session_name = clean_name
        await asyncio.sleep(0.25)
        await self.refresh_tmux_status()
        return True

    async def tmux_new_session(self, name: str, working_directory: str = "") -> bool:
        create_cmd = TmuxCommandBuilder.build_create_detached_session_command(
            name, working_directory=working_directory
        )
        if not create_cmd:
            raise ValueError("Invalid tmux session name or working directory.")
        clean_name = name.strip()
        rc_create, _, stderr_b = await self.run_control_command(create_cmd, timeout=6.0)
        if rc_create != 0:
            err = stderr_b.decode("utf-8", errors="replace").strip()
            raise RuntimeError(err or "Failed to create tmux session.")

        switch_cmd = TmuxCommandBuilder.build_switch_session_command(clean_name)
        rc_switch = -1
        if switch_cmd:
            rc_switch, _, _ = await self.run_control_command(switch_cmd, timeout=5.0)
        if rc_switch != 0:
            attach_line = f"tmux -u attach-session -d -t {shell_single_quote(clean_name)}\r"
            await self.write_input(attach_line.encode("utf-8"))
        self.open_as_shell = False
        self.tmux_config.enabled = True
        self.tmux_config.session_name = clean_name
        await asyncio.sleep(0.2)
        await self.refresh_tmux_status()
        return True

    async def tmux_kill_session(self, name: str) -> bool:
        cmd = TmuxCommandBuilder.build_kill_session_command(name)
        if not cmd:
            raise ValueError("Invalid tmux session name.")
        rc, _, stderr_b = await self.run_control_command(cmd, timeout=6.0)
        if rc != 0:
            err = stderr_b.decode("utf-8", errors="replace").strip()
            raise RuntimeError(err or "Failed to delete tmux session.")
        await asyncio.sleep(0.1)
        if self.state == "live" and self._conn is not None:
            await self.refresh_tmux_status()
        return True

    async def tmux_rename_session(self, old_name: str, new_name: str) -> bool:
        old_valid = TmuxCommandBuilder.validate_session_name(old_name)
        new_valid = TmuxCommandBuilder.validate_session_name(new_name)
        if not old_valid or not new_valid:
            raise ValueError("Invalid tmux session name.")
        if old_valid == new_valid:
            raise ValueError("New session name must be different.")
        cmd = TmuxCommandBuilder.build_rename_session_command(old_valid, new_valid)
        if not cmd:
            raise ValueError("Invalid tmux session name.")
        rc, _, stderr_b = await self.run_control_command(cmd, timeout=6.0)
        if rc != 0:
            err = stderr_b.decode("utf-8", errors="replace").strip()
            raise RuntimeError(err or "Failed to rename tmux session.")
        if (
            not self.open_as_shell
            and self.tmux_config.enabled
            and self.tmux_config.session_name.strip() == old_valid
        ):
            self.tmux_config.session_name = new_valid
        await asyncio.sleep(0.1)
        if self.state == "live" and self._conn is not None:
            await self.refresh_tmux_status()
        return True

    async def tmux_set_mouse(self, enabled: bool) -> bool:
        rc, _, _ = await self.run_control_command(
            TmuxCommandBuilder.build_set_mouse_command(enabled), timeout=5.0
        )
        if rc == 0:
            self.tmux_status["mouse_enabled"] = enabled
            await self._emit_state()
            return True
        return False

    async def send_tmux_quick_action(self, action: str) -> None:
        prefix = b"\x01" if self.tmux_config.prefix_key == "ctrlA" else b"\x02"
        mapping = {
            "copyMode": prefix + b"[",
            "exitCopyMode": b"q",
            "splitH": prefix + b"%",
            "splitV": prefix + b'"',
            "nextPane": prefix + b"o",
            "zoomPane": prefix + b"z",
            "newWindow": prefix + b"c",
            "nextWindow": prefix + b"n",
            "prevWindow": prefix + b"p",
            "windowList": prefix + b"w",
            "detach": prefix + b"d",
        }
        seq = mapping.get(action)
        if seq:
            await self.write_input(seq)

    async def capture_tmux_history(self, lines: int = 10000) -> tuple[bool, str, str]:
        if self.state != "live" or self._conn is None:
            return (False, "", "Current tab is not connected.")
        cmd = TmuxCommandBuilder.build_capture_pane_command(
            self.tmux_config.session_name, lines=lines
        )
        try:
            rc, stdout_b, stderr_b = await self.run_control_command(cmd, timeout=12.0)
        except Exception as exc:
            return (False, "", str(exc))
        if rc == 0:
            return (True, stdout_b.decode("utf-8", errors="replace"), "")
        err = stderr_b.decode("utf-8", errors="replace").strip()
        return (False, "", err or f"tmux capture-pane failed ({rc})")

    async def jump_tmux_history(
        self, offset_from_bottom: int, query: str = "", use_regex: bool = False
    ) -> tuple[bool, str]:
        if self.state != "live" or self._conn is None:
            return (False, "Current tab is not connected.")
        cmd = TmuxCommandBuilder.build_jump_history_command(
            self.tmux_config.session_name,
            offset_from_bottom=offset_from_bottom,
            query=query,
            use_regex=use_regex,
        )
        try:
            rc, _, stderr_b = await self.run_control_command(cmd, timeout=6.0)
        except Exception as exc:
            return (False, str(exc))
        if rc == 0:
            return (True, "")
        err = stderr_b.decode("utf-8", errors="replace").strip()
        return (False, err or f"tmux jump failed ({rc})")

    async def exit_tmux_copy_mode(self) -> bool:
        if self.state != "live" or self._conn is None:
            return False
        cmd = TmuxCommandBuilder.build_exit_copy_mode_command(self.tmux_config.session_name)
        try:
            rc, _, _ = await self.run_control_command(cmd, timeout=5.0)
            return rc == 0
        except Exception:
            return False

    async def _close_connections(self) -> None:
        if self._keepalive_task:
            self._keepalive_task.cancel()
            self._keepalive_task = None
        if self._reader_task:
            self._reader_task.cancel()
            self._reader_task = None
        if self._process is not None:
            try:
                self._process.close()
            except Exception:
                pass
            self._process = None
        if self._conn is not None:
            try:
                self._conn.close()
                await self._conn.wait_closed()
            except Exception:
                pass
            self._conn = None
        if self._jump_conn is not None:
            try:
                self._jump_conn.close()
                await self._jump_conn.wait_closed()
            except Exception:
                pass
            self._jump_conn = None

    async def disconnect(self, keep_state: bool = False, clear_buffer: bool = False) -> None:
        self._attempt += 1
        await self._close_connections()
        if clear_buffer:
            self._ring_buffer.clear()
        if not keep_state:
            self.state = "disconnected"
            self.notice = "Disconnected."
            self.pending_tofu = None
            await self._emit_state()


class SessionManager:
    def __init__(
        self, store: ConfigStore, key_vault: KeyVault, cred_vault: CredentialVault
    ) -> None:
        self.store = store
        self.key_vault = key_vault
        self.cred_vault = cred_vault
        self.sessions: dict[str, TerminalSession] = {}
        self.order: list[str] = []

    def list_sessions(self) -> list[dict[str, Any]]:
        return [self.sessions[sid].summary() for sid in self.order if sid in self.sessions]

    def get(self, session_id: str) -> TerminalSession | None:
        return self.sessions.get(session_id)

    def _persist_blueprint(self) -> None:
        blueprints = []
        for sid in self.order:
            sess = self.sessions.get(sid)
            if sess is not None:
                blueprints.append(
                    WorkspaceTabBlueprint(
                        host_id=sess.profile.id,
                        tmux=sess.tmux_config,
                        open_as_shell=sess.open_as_shell,
                    )
                )
        self.store.save_workspace_blueprint(blueprints)

    async def create_and_connect(
        self,
        host_id: str,
        tmux_override: TmuxConfig | None = None,
        open_as_shell: bool = False,
        password: str | None = None,
        jump_password: str | None = None,
        remember_password: bool = False,
        cols: int = 100,
        rows: int = 32,
    ) -> TerminalSession:
        hosts = self.store.load_hosts()
        profile = next((h for h in hosts if h.id == host_id), None)
        if profile is None:
            raise KeyError("Host not found.")

        status, jump_profile, err = resolve_jump_host(profile, hosts)
        if status == "invalid":
            raise ValueError(f"Invalid jump host configuration ({err}).")

        if password and remember_password:
            self.cred_vault.set_password(profile.id, password)

        prefs = self.store.load_preferences()
        tmux_cfg = tmux_override or TmuxConfig.from_dict(profile.tmux.to_dict())
        sid = new_id()
        session = TerminalSession(
            session_id=sid,
            profile=profile,
            jump_profile=jump_profile,
            tmux_config=tmux_cfg,
            open_as_shell=open_as_shell,
            key_vault=self.key_vault,
            cred_vault=self.cred_vault,
            keep_alive_seconds=prefs.keep_alive_seconds,
        )
        self.sessions[sid] = session
        self.order.append(sid)
        self._persist_blueprint()

        asyncio.create_task(
            session.connect(
                password=password,
                jump_password=jump_password,
                cols=cols,
                rows=rows,
                preserve_buffer=False,
            )
        )
        return session

    async def reconnect(
        self,
        session_id: str,
        password: str | None = None,
        jump_password: str | None = None,
        remember_password: bool = False,
        cols: int = 100,
        rows: int = 32,
    ) -> TerminalSession:
        sess = self.sessions.get(session_id)
        if sess is None:
            raise KeyError("Session not found.")
        hosts = self.store.load_hosts()
        latest = next((h for h in hosts if h.id == sess.profile.id), None)
        if latest is not None:
            sess.profile = latest
            status, jump_profile, err = resolve_jump_host(latest, hosts)
            if status == "invalid":
                raise ValueError(f"Invalid jump host configuration ({err}).")
            sess.jump_profile = jump_profile
        if password and remember_password:
            self.cred_vault.set_password(sess.profile.id, password)
        prefs = self.store.load_preferences()
        sess.keep_alive_seconds = prefs.keep_alive_seconds
        asyncio.create_task(
            sess.connect(
                password=password,
                jump_password=jump_password,
                cols=cols,
                rows=rows,
                preserve_buffer=True,
            )
        )
        return sess

    async def approve_tofu(self, session_id: str) -> TerminalSession:
        sess = self.sessions.get(session_id)
        if sess is None or not sess.pending_tofu:
            raise ValueError("No pending fingerprint verification.")
        pending = sess.pending_tofu
        target_host_id = str(pending["host_id"])
        fingerprint = normalize_sha256_fingerprint(str(pending["fingerprint"]))

        hosts = self.store.load_hosts()
        updated = False
        for h in hosts:
            if h.id == target_host_id:
                if h.fingerprint and h.fingerprint != fingerprint:
                    raise ValueError("Host already has a different pinned fingerprint.")
                h.fingerprint = fingerprint
                updated = True
                break
        if not updated:
            raise KeyError("Host profile no longer exists.")
        self.store.save_hosts(hosts)
        sess.pending_tofu = None
        return await self.reconnect(session_id)

    async def cancel_tofu(self, session_id: str) -> TerminalSession:
        sess = self.sessions.get(session_id)
        if sess is None:
            raise KeyError("Session not found.")
        sess.pending_tofu = None
        sess.state = "disconnected"
        sess.notice = "Fingerprint trust canceled; no credentials were sent."
        await sess._emit_state()
        return sess

    def reorder_tabs(self, ordered_ids: list[str]) -> list[str]:
        valid = [sid for sid in ordered_ids if sid in self.sessions]
        remaining = [sid for sid in self.order if sid not in valid]
        self.order = valid + remaining
        self._persist_blueprint()
        return self.order

    async def close_tab(self, session_id: str) -> None:
        sess = self.sessions.pop(session_id, None)
        self.order = [sid for sid in self.order if sid != session_id]
        self._persist_blueprint()
        if sess is not None:
            await sess.disconnect(keep_state=True, clear_buffer=True)

    async def restore_workspace(self) -> list[dict[str, Any]]:
        blueprints = self.store.load_workspace_blueprint()
        hosts = {h.id: h for h in self.store.load_hosts()}
        created: list[dict[str, Any]] = []
        for bp in blueprints:
            if bp.host_id not in hosts:
                continue
            sess = await self.create_and_connect(
                host_id=bp.host_id,
                tmux_override=bp.tmux,
                open_as_shell=bp.open_as_shell,
            )
            created.append(sess.summary())
        return created

    def apply_preferences(self, prefs_keepalive: int) -> None:
        for sess in self.sessions.values():
            sess.keep_alive_seconds = prefs_keepalive

    async def shutdown_all(self) -> None:
        tasks = [
            sess.disconnect(keep_state=True, clear_buffer=True)
            for sess in list(self.sessions.values())
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.sessions.clear()
        self.order.clear()
