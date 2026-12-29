"""Core data models, validation policies, tmux helpers, and terminal themes."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import re
import uuid
from typing import Any


def new_id() -> str:
    return str(uuid.uuid4())


def shell_single_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def normalize_sha256_fingerprint(fp: str) -> str:
    trimmed = fp.strip()
    if not trimmed:
        return ""
    if trimmed.lower().startswith("sha256:"):
        trimmed = "SHA256:" + trimmed[7:].lstrip()
    return trimmed.rstrip("=")


_SHA256_FP_RE = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}=?$")


def is_valid_sha256_fingerprint(fp: str) -> bool:
    trimmed = fp.strip()
    if not trimmed:
        return True
    normalized = trimmed
    if normalized.lower().startswith("sha256:"):
        normalized = "SHA256:" + normalized[7:].lstrip()
    return bool(_SHA256_FP_RE.match(normalized))


@dataclass
class TmuxConfig:
    enabled: bool = True
    session_name: str = "codex"
    working_directory: str = ""
    attach_action: str = "attachOrCreate"  # "attachOrCreate" | "attachOnly"
    detach_others: bool = True
    read_only: bool = False
    auto_enable_mouse: bool = True
    prefix_key: str = "ctrlB"  # "ctrlB" | "ctrlA"

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TmuxConfig":
        if not isinstance(data, dict):
            return cls()
        attach_action = str(data.get("attach_action", "attachOrCreate"))
        if attach_action not in ("attachOrCreate", "attachOnly"):
            attach_action = "attachOrCreate"
        prefix_key = str(data.get("prefix_key", "ctrlB"))
        if prefix_key not in ("ctrlB", "ctrlA"):
            prefix_key = "ctrlB"
        return cls(
            enabled=bool(data.get("enabled", True)),
            session_name=str(data.get("session_name", "codex")),
            working_directory=str(data.get("working_directory", "")),
            attach_action=attach_action,
            detach_others=bool(data.get("detach_others", True)),
            read_only=bool(data.get("read_only", False)),
            auto_enable_mouse=bool(data.get("auto_enable_mouse", True)),
            prefix_key=prefix_key,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HostProfile:
    id: str = field(default_factory=new_id)
    name: str = ""
    host: str = ""
    port: int = 22
    username: str = "root"
    fingerprint: str = ""
    auth_method: str = "sshKey"  # "sshKey" | "password"
    ssh_key_id: str = ""
    key_file_path: str = ""
    jump_host_id: str = ""
    tmux: TmuxConfig = field(default_factory=TmuxConfig)

    @property
    def display_name(self) -> str:
        name = self.name.strip()
        if name:
            return name
        if self.username.strip() and self.host.strip():
            return f"{self.username.strip()}@{self.host.strip()}"
        return self.host.strip() or "Unnamed Host"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HostProfile":
        auth_method = str(data.get("auth_method", "sshKey"))
        if auth_method not in ("sshKey", "password"):
            auth_method = "sshKey"
        try:
            port = int(data.get("port", 22))
        except (TypeError, ValueError):
            port = 22
        if not (1 <= port <= 65535):
            port = 22
        return cls(
            id=str(data.get("id") or new_id()),
            name=str(data.get("name", "")),
            host=str(data.get("host", "")).strip(),
            port=port,
            username=str(data.get("username", "")).strip(),
            fingerprint=normalize_sha256_fingerprint(str(data.get("fingerprint", ""))),
            auth_method=auth_method,
            ssh_key_id=str(data.get("ssh_key_id", "")),
            key_file_path=str(data.get("key_file_path", "")),
            jump_host_id=str(data.get("jump_host_id", "")),
            tmux=TmuxConfig.from_dict(data.get("tmux")),
        )

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tmux"] = self.tmux.to_dict()
        return d


@dataclass
class SSHKeyRecord:
    id: str
    name: str
    algorithm: str
    fingerprint: str
    public_key: str
    private_key_path: str
    managed: bool = True
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SSHKeyRecord":
        return cls(
            id=str(data.get("id") or new_id()),
            name=str(data.get("name", "Key")),
            algorithm=str(data.get("algorithm", "ED25519")),
            fingerprint=str(data.get("fingerprint", "")),
            public_key=str(data.get("public_key", "")),
            private_key_path=str(data.get("private_key_path", "")),
            managed=bool(data.get("managed", True)),
            created_at=str(
                data.get("created_at") or datetime.now(timezone.utc).isoformat()
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CommandSnippet:
    id: str = field(default_factory=new_id)
    title: str = ""
    command: str = ""
    append_newline: bool = True

    @property
    def payload(self) -> str:
        return f"{self.command}\r" if self.append_newline else self.command

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CommandSnippet":
        return cls(
            id=str(data.get("id") or new_id()),
            title=str(data.get("title", "")),
            command=str(data.get("command", "")),
            append_newline=bool(data.get("append_newline", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TerminalPreferences:
    theme_id: str = "tokyoNight"
    font_size: int = 14
    line_height: float = 1.15
    keep_alive_seconds: int = 25
    app_language: str = "system"  # "system" | "zh-Hans" | "en"
    image_path_format: str = "plain"  # "plain" | "atMention"
    scrollback: int = 10000
    layout_mode: str = "1x1"  # "1x1" | "1x2" | "2x1" | "2x2"
    copy_on_select: bool = True
    right_click_paste: bool = True
    voice_provider: str = "siliconflow"  # "siliconflow" | "openai" | "groq" | "custom"
    voice_base_url: str = "https://api.siliconflow.cn/v1"
    voice_model: str = "FunAudioLLM/SenseVoiceSmall"
    voice_polish_enabled: bool = False
    voice_polish_model: str = "Qwen/Qwen2.5-7B-Instruct"
    voice_prompt: str = (
        "SSH, tmux, git, Python, Swift, Docker, ProxyJump, Codex, Claude Code, Linux, macOS, Windows"
    )
    check_updates: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TerminalPreferences":
        if not isinstance(data, dict):
            return cls()
        theme_id = str(data.get("theme_id", "tokyoNight"))
        if theme_id not in THEMES:
            theme_id = "tokyoNight"
        try:
            font_size = max(10, min(26, int(data.get("font_size", 14))))
        except (TypeError, ValueError):
            font_size = 14
        try:
            line_height = round(max(1.0, min(1.6, float(data.get("line_height", 1.15)))), 2)
        except (TypeError, ValueError):
            line_height = 1.15
        try:
            keep_alive = int(data.get("keep_alive_seconds", 25))
            if keep_alive not in (0, 15, 25, 45, 60):
                keep_alive = 25
        except (TypeError, ValueError):
            keep_alive = 25
        app_language = str(data.get("app_language", "system"))
        if app_language not in ("system", "zh-Hans", "en"):
            app_language = "system"
        image_path_format = str(data.get("image_path_format", "plain"))
        if image_path_format not in ("plain", "atMention"):
            image_path_format = "plain"
        try:
            scrollback = max(1000, min(50000, int(data.get("scrollback", 10000))))
        except (TypeError, ValueError):
            scrollback = 10000
        layout_mode = str(data.get("layout_mode", "1x1"))
        if layout_mode not in ("1x1", "1x2", "2x1", "2x2"):
            layout_mode = "1x1"
        voice_provider = str(data.get("voice_provider", "siliconflow"))
        if voice_provider not in ("siliconflow", "openai", "groq", "custom"):
            voice_provider = "siliconflow"
        voice_base_url = str(data.get("voice_base_url", "https://api.siliconflow.cn/v1")).strip() or "https://api.siliconflow.cn/v1"
        voice_model = str(data.get("voice_model", "FunAudioLLM/SenseVoiceSmall")).strip() or "FunAudioLLM/SenseVoiceSmall"
        voice_polish_model = str(data.get("voice_polish_model", "Qwen/Qwen2.5-7B-Instruct")).strip()
        voice_prompt = str(
            data.get(
                "voice_prompt",
                "SSH, tmux, git, Python, Swift, Docker, ProxyJump, Codex, Claude Code, Linux, macOS, Windows",
            )
        )
        return cls(
            theme_id=theme_id,
            font_size=font_size,
            line_height=line_height,
            keep_alive_seconds=keep_alive,
            app_language=app_language,
            image_path_format=image_path_format,
            scrollback=scrollback,
            layout_mode=layout_mode,
            copy_on_select=bool(data.get("copy_on_select", True)),
            right_click_paste=bool(data.get("right_click_paste", True)),
            voice_provider=voice_provider,
            voice_base_url=voice_base_url,
            voice_model=voice_model,
            voice_polish_enabled=bool(data.get("voice_polish_enabled", False)),
            voice_polish_model=voice_polish_model,
            voice_prompt=voice_prompt,
            check_updates=bool(data.get("check_updates", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WorkspaceTabBlueprint:
    host_id: str
    tmux: TmuxConfig = field(default_factory=TmuxConfig)
    open_as_shell: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkspaceTabBlueprint":
        return cls(
            host_id=str(data.get("host_id", "")),
            tmux=TmuxConfig.from_dict(data.get("tmux")),
            open_as_shell=bool(data.get("open_as_shell", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "host_id": self.host_id,
            "tmux": self.tmux.to_dict(),
            "open_as_shell": self.open_as_shell,
        }


def resolve_jump_host(
    profile: HostProfile, profiles: list[HostProfile]
) -> tuple[str, HostProfile | None, str]:
    """Resolve ProxyJump configuration.

    Returns `(status, jump_profile, error_code)`:
    - `("direct", None, "")`
    - `("resolved", jump_profile, "")`
    - `("invalid", None, "self" | "missing" | "nested")`
    """
    jump_id = (profile.jump_host_id or "").strip()
    if not jump_id:
        return ("direct", None, "")
    if jump_id == profile.id:
        return ("invalid", None, "self")
    jump = next((p for p in profiles if p.id == jump_id), None)
    if jump is None:
        return ("invalid", None, "missing")
    if (jump.jump_host_id or "").strip():
        return ("invalid", None, "nested")
    return ("resolved", jump, "")


def check_host_delete(host_id: str, profiles: list[HostProfile]) -> tuple[bool, list[str]]:
    dependents = [
        p.display_name
        for p in profiles
        if p.id != host_id and p.jump_host_id == host_id
    ]
    return (len(dependents) == 0, dependents)


class TmuxCommandBuilder:
    _PATH_PREFIX = (
        'export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"; '
        '_locs=$(locale -a 2>/dev/null || true); '
        '_cur="${LC_ALL:-${LC_CTYPE:-${LANG:-}}}"; '
        '_ok=""; '
        'case "$_cur" in *[Uu][Tt][Ff]*8*) '
        'if [ -z "$_locs" ] || printf "%s\\n" "$_locs" | grep -Fxiq "$_cur"; then _ok="$_cur"; fi ;; '
        'esac; '
        'if [ -z "$_ok" ]; then '
        '_ok=$(printf "%s\\n" "$_locs" | grep -iE "^(en_US|C|zh_CN)\\.utf-?8$|^UTF-8$" | head -n 1); '
        '_ok="${_ok:-en_US.UTF-8}"; '
        'unset LC_ALL; export LANG="$_ok" LC_CTYPE="$_ok"; '
        'fi; '
    )

    @staticmethod
    def validate_session_name(name: str) -> str | None:
        trimmed = name.strip()
        if not trimmed:
            return ""
        if ":" in trimmed or "." in trimmed:
            return None
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in trimmed):
            return None
        return trimmed

    @staticmethod
    def validate_working_directory(path: str) -> str | None:
        trimmed = path.strip()
        if not trimmed:
            return ""
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in trimmed):
            return None
        return trimmed

    @classmethod
    def expand_working_directory_expr(cls, path: str) -> str | None:
        validated = cls.validate_working_directory(path)
        if validated is None or not validated:
            return None
        if validated == "~":
            return "$HOME"
        if validated.startswith("~/"):
            return "$HOME/" + shell_single_quote(validated[2:])
        return shell_single_quote(validated)

    @classmethod
    def build_launch_command(
        cls, config: TmuxConfig, open_as_shell: bool = False
    ) -> str | None:
        if open_as_shell or not config.enabled:
            return None

        session = cls.validate_session_name(config.session_name)
        if session is None:
            return None
        if config.working_directory.strip() and cls.validate_working_directory(config.working_directory) is None:
            return None

        parts = ["tmux", "-u"]
        if config.attach_action == "attachOnly":
            parts.append("attach-session")
            if config.detach_others:
                parts.append("-d")
            if config.read_only:
                parts.append("-r")
            if session:
                parts.extend(["-t", shell_single_quote(session)])
        else:
            parts.extend(["new-session", "-A"])
            if config.detach_others:
                parts.append("-D")
            if session:
                parts.extend(["-s", shell_single_quote(session)])
            dir_expr = cls.expand_working_directory_expr(config.working_directory)
            if dir_expr:
                parts.extend(["-c", dir_expr])

        cmd = " ".join(parts)
        return cls._PATH_PREFIX + "stty iutf8 2>/dev/null || true; exec " + cmd

    @classmethod
    def build_list_sessions_command(cls) -> str:
        fmt = "__TMUX_SESS__\t#{session_name}\t#{session_windows}\t#{session_attached}\t#{session_path}"
        return (
            cls._PATH_PREFIX
            + "if command -v tmux >/dev/null 2>&1; then "
            + 'printf "__TMUX_VER__\\t%s\\n" "$(tmux -V 2>/dev/null || echo tmux)"; '
            + 'mouse=$(tmux show-options -g -v mouse 2>/dev/null || true); '
            + 'printf "__TMUX_MOUSE__\\t%s\\n" "${mouse:-off}"; '
            + f"tmux list-sessions -F {shell_single_quote(fmt)} 2>/dev/null || true; "
            + "else echo __TMUX_MISSING__; fi"
        )

    @staticmethod
    def parse_list_sessions(stdout: str) -> dict[str, Any]:
        lines = [line.rstrip("\r") for line in stdout.splitlines() if line.strip()]
        if not lines:
            return {"supported": False, "version": "", "mouse_enabled": False, "sessions": []}
        header = lines[0].strip()
        if header == "__TMUX_MISSING__":
            return {"supported": False, "version": "", "mouse_enabled": False, "sessions": []}

        # Support legacy __TMUX_OK__ format cleanly if encountered
        if header == "__TMUX_OK__":
            mouse_enabled = len(lines) >= 2 and lines[1].strip().lower() == "on"
            legacy_sessions = []
            for raw in lines[2:]:
                cols = raw.split("\t")
                if len(cols) >= 3:
                    try:
                        windows = int(cols[1])
                    except ValueError:
                        windows = 1
                    attached_clients = 1 if cols[2].strip() == "1" else 0
                    legacy_sessions.append(
                        {
                            "name": cols[0],
                            "windows": windows,
                            "attached": attached_clients > 0,
                            "attached_clients": attached_clients,
                            "path": "",
                        }
                    )
            return {
                "supported": True,
                "version": "tmux",
                "mouse_enabled": mouse_enabled,
                "sessions": legacy_sessions,
            }

        supported = False
        version = "tmux"
        mouse_enabled = False
        sessions = []
        for raw in lines:
            cols = raw.split("\t")
            tag = cols[0].strip()
            if tag == "__TMUX_VER__":
                supported = True
                if len(cols) >= 2 and cols[1].strip():
                    version = cols[1].strip()
            elif tag == "__TMUX_MOUSE__":
                supported = True
                mouse_enabled = len(cols) >= 2 and cols[1].strip().lower() == "on"
            elif tag == "__TMUX_SESS__" and len(cols) >= 4:
                supported = True
                try:
                    windows = int(cols[2])
                except ValueError:
                    windows = 1
                try:
                    attached_clients = int(cols[3])
                except ValueError:
                    attached_clients = 1 if cols[3].strip() == "1" else 0
                path = cols[4].strip() if len(cols) >= 5 else ""
                sessions.append(
                    {
                        "name": cols[1],
                        "windows": windows,
                        "attached": attached_clients > 0,
                        "attached_clients": attached_clients,
                        "path": path,
                    }
                )
        if not supported:
            return {"supported": False, "version": "", "mouse_enabled": False, "sessions": []}
        return {
            "supported": True,
            "version": version,
            "mouse_enabled": mouse_enabled,
            "sessions": sessions,
        }

    @classmethod
    def build_set_mouse_command(cls, enabled: bool) -> str:
        if enabled:
            return (
                cls._PATH_PREFIX
                + "tmux set-option -g mouse on && "
                + "(tmux set-option -g set-clipboard on 2>/dev/null || true) && "
                + "(tmux set-option -as terminal-features ',xterm*:clipboard' 2>/dev/null || true)"
            )
        return cls._PATH_PREFIX + "tmux set-option -g mouse off"

    @classmethod
    def build_switch_session_command(cls, name: str) -> str | None:
        valid = cls.validate_session_name(name)
        if not valid:
            return None
        return cls._PATH_PREFIX + f"tmux switch-client -t {shell_single_quote(valid)}"

    @classmethod
    def build_kill_session_command(cls, name: str) -> str | None:
        valid = cls.validate_session_name(name)
        if not valid:
            return None
        return cls._PATH_PREFIX + f"tmux kill-session -t {shell_single_quote('=' + valid)}"

    @classmethod
    def build_rename_session_command(cls, old_name: str, new_name: str) -> str | None:
        old_valid = cls.validate_session_name(old_name)
        new_valid = cls.validate_session_name(new_name)
        if not old_valid or not new_valid or old_valid == new_valid:
            return None
        return (
            cls._PATH_PREFIX
            + f"tmux rename-session -t {shell_single_quote('=' + old_valid)} {shell_single_quote(new_valid)}"
        )

    @classmethod
    def build_create_detached_session_command(
        cls, name: str, working_directory: str = ""
    ) -> str | None:
        valid = cls.validate_session_name(name)
        if not valid:
            return None
        if working_directory.strip() and cls.validate_working_directory(working_directory) is None:
            return None
        parts = ["tmux", "-u", "new-session", "-d", "-s", shell_single_quote(valid)]
        dir_expr = cls.expand_working_directory_expr(working_directory)
        if dir_expr:
            parts.extend(["-c", dir_expr])
        return cls._PATH_PREFIX + " ".join(parts)

    @classmethod
    def build_new_session_command(
        cls, name: str, working_directory: str = ""
    ) -> str | None:
        create_cmd = cls.build_create_detached_session_command(name, working_directory)
        if not create_cmd:
            return None
        valid = cls.validate_session_name(name)
        q = shell_single_quote(valid or "")
        return f"{create_cmd} && tmux switch-client -t {q}"

    @classmethod
    def _exact_target_flag(cls, session_name: str) -> str:
        clean = cls.validate_session_name(session_name or "")
        if clean:
            return f"-t {shell_single_quote('=' + clean)}"
        return ""

    @classmethod
    def build_capture_pane_command(cls, session_name: str, lines: int = 10000) -> str:
        clamped = max(500, min(50000, int(lines)))
        target = cls._exact_target_flag(session_name)
        body = f"tmux capture-pane -p -S -{clamped}" + (f" {target}" if target else "")
        return (
            cls._PATH_PREFIX
            + f"if command -v tmux >/dev/null 2>&1; then {body}; else exit 127; fi"
        )

    @classmethod
    def build_jump_history_command(
        cls,
        session_name: str,
        offset_from_bottom: int,
        query: str = "",
        use_regex: bool = False,
    ) -> str:
        offset = max(0, int(offset_from_bottom))
        target = cls._exact_target_flag(session_name)
        t_part = f" {target}" if target else ""
        cmds = [
            f"tmux copy-mode{t_part}",
            f"tmux send-keys{t_part} -X goto-line {offset}",
            f"tmux send-keys{t_part} -X start-of-line",
        ]
        if query:
            if use_regex:
                q = shell_single_quote(query)
                highlight = f"tmux send-keys{t_part} -X search-forward {q}"
            else:
                q_txt = shell_single_quote(query)
                q_rx = shell_single_quote(re.escape(query))
                highlight = (
                    f"(tmux send-keys{t_part} -X search-forward-text {q_txt} 2>/dev/null "
                    f"|| tmux send-keys{t_part} -X search-forward {q_rx})"
                )
            cmds.append(f"({highlight} || true)")
        return cls._PATH_PREFIX + " && ".join(cmds)

    @classmethod
    def build_exit_copy_mode_command(cls, session_name: str) -> str:
        target = cls._exact_target_flag(session_name)
        t_part = f" {target}" if target else ""
        return cls._PATH_PREFIX + f"tmux copy-mode -q{t_part}"


def search_history_text(
    text: str,
    query: str,
    case_sensitive: bool = False,
    use_regex: bool = False,
    max_matches: int = 250,
    context_lines: int = 2,
) -> dict[str, Any]:
    """Search captured terminal/tmux history lines and return newest-first matches with context."""
    lines = text.splitlines()
    raw_total = len(lines)
    while lines and not lines[-1].strip():
        lines.pop()

    rx: re.Pattern[str] | None = None
    if use_regex:
        try:
            rx = re.compile(query, 0 if case_sensitive else re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"Invalid regular expression: {exc}") from exc

    needle = query if case_sensitive else query.lower()
    matched_entries: list[dict[str, Any]] = []

    for idx, line in enumerate(lines):
        if not line:
            continue
        spans: list[list[int]] = []
        if rx is not None:
            for m in rx.finditer(line):
                s, e = m.start(), m.end()
                if s < e:
                    spans.append([s, e])
        else:
            hay = line if case_sensitive else line.lower()
            pos = 0
            nlen = len(needle)
            while nlen > 0 and pos <= len(hay) - nlen:
                found = hay.find(needle, pos)
                if found < 0:
                    break
                spans.append([found, found + nlen])
                pos = found + nlen

        if not spans:
            continue

        b_start = max(0, idx - context_lines)
        a_end = min(len(lines), idx + 1 + context_lines)
        matched_entries.append(
            {
                "line_number": idx + 1,
                "offset_from_bottom": max(0, (raw_total - 1) - idx),
                "text": line,
                "spans": spans,
                "before": lines[b_start:idx],
                "after": lines[idx + 1 : a_end],
            }
        )

    total_matches = len(matched_entries)
    matched_entries.reverse()
    returned = matched_entries[:max_matches]
    return {
        "total_lines": len(lines),
        "total_matches": total_matches,
        "truncated": total_matches > max_matches,
        "matches": returned,
    }


class ImageUploadPolicy:
    MAX_UPLOAD_BYTES = 8 * 1024 * 1024
    MAX_DIMENSION_PIXELS = 2048
    MAX_BATCH_SELECTION = 4
    _VALID_FILENAME_CHARS = re.compile(r"^[a-z0-9._-]+$")
    _VALID_PATH_CHARS = re.compile(r"^[A-Za-z0-9._/-]+$")

    @classmethod
    def make_filename(
        cls,
        file_extension: str,
        now: datetime | None = None,
        random_hex: str | None = None,
    ) -> str:
        dt = now or datetime.now(timezone.utc)
        stamp = dt.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
        raw_hex = random_hex if random_hex is not None else uuid.uuid4().hex[:6]
        cleaned_hex = "".join(
            ch for ch in raw_hex.lower() if ch in "0123456789abcdef"
        )[:6]
        suffix = cleaned_hex or "000000"
        ext = "png" if file_extension.lower() == "png" else "jpg"
        return f"img-{stamp}-{suffix}.{ext}"

    @classmethod
    def is_valid_filename(cls, filename: str) -> bool:
        if not (12 <= len(filename) <= 80):
            return False
        if not filename.startswith("img-"):
            return False
        if not (filename.endswith(".jpg") or filename.endswith(".png")):
            return False
        if ".." in filename:
            return False
        return bool(cls._VALID_FILENAME_CHARS.match(filename))

    @classmethod
    def build_upload_command(cls, filename: str) -> str | None:
        if not cls.is_valid_filename(filename):
            return None
        return (
            'umask 077 && dir="/tmp/muxssh-$(id -u)" && mkdir -p "$dir" && '
            'chmod 700 "$dir" 2>/dev/null; '
            "(find \"$dir\" -type f -name 'img-*' -mtime +1 -exec rm -f {} + 2>/dev/null || true); "
            f'target="$dir/{filename}" && cat > "$target" && printf \'%s\' "$target"'
        )

    @classmethod
    def parse_uploaded_path(cls, stdout: str, expected_filename: str) -> str | None:
        if not cls.is_valid_filename(expected_filename):
            return None
        trimmed = stdout.strip()
        if not trimmed.startswith("/tmp/muxssh-"):
            return None
        if not trimmed.endswith(f"/{expected_filename}"):
            return None
        if ".." in trimmed:
            return None
        if not cls._VALID_PATH_CHARS.match(trimmed):
            return None
        return trimmed

    @staticmethod
    def format_inserted_paths(paths: list[str], fmt: str) -> str:
        cleaned = [p.strip() for p in paths if p and p.strip()]
        if not cleaned:
            return ""
        if fmt == "atMention":
            items = [f"@{p}" for p in cleaned]
        else:
            items = cleaned
        return " ".join(items) + " "


THEMES: dict[str, dict[str, Any]] = {
    "system": {
        "id": "system",
        "isDark": True,
        "xterm": {
            "background": "#121316",
            "foreground": "#E5E7EB",
            "cursor": "#60A5FA",
            "selectionBackground": "#2563EB55",
            "black": "#1F2937",
            "red": "#F87171",
            "green": "#34D399",
            "yellow": "#FBBF24",
            "blue": "#60A5FA",
            "magenta": "#C084FC",
            "cyan": "#22D3EE",
            "white": "#E5E7EB",
            "brightBlack": "#4B5563",
            "brightRed": "#FCA5A5",
            "brightGreen": "#6EE7B7",
            "brightYellow": "#FDE68A",
            "brightBlue": "#93C5FD",
            "brightMagenta": "#D8B4FE",
            "brightCyan": "#67E8F9",
            "brightWhite": "#F9FAFB",
        },
    },
    "pureBlack": {
        "id": "pureBlack",
        "isDark": True,
        "xterm": {
            "background": "#000000",
            "foreground": "#F2F4F8",
            "cursor": "#5EC2FF",
            "selectionBackground": "#1D4ED866",
            "black": "#111111",
            "red": "#FF5C57",
            "green": "#5AF78E",
            "yellow": "#F3F99D",
            "blue": "#57C7FF",
            "magenta": "#FF6AC1",
            "cyan": "#9AEDFE",
            "white": "#EFF0EB",
            "brightBlack": "#686868",
            "brightRed": "#FF7A75",
            "brightGreen": "#7EFAA6",
            "brightYellow": "#F7FCB7",
            "brightBlue": "#7FD6FF",
            "brightMagenta": "#FF92D0",
            "brightCyan": "#B4F3FF",
            "brightWhite": "#FFFFFF",
        },
    },
    "tokyoNight": {
        "id": "tokyoNight",
        "isDark": True,
        "xterm": {
            "background": "#1A1B26",
            "foreground": "#C0CAF5",
            "cursor": "#7AA2F7",
            "selectionBackground": "#33467C",
            "black": "#15161E",
            "red": "#F7768E",
            "green": "#9ECE6A",
            "yellow": "#E0AF68",
            "blue": "#7AA2F7",
            "magenta": "#BB9AF7",
            "cyan": "#7DCFFF",
            "white": "#A9B1D6",
            "brightBlack": "#414868",
            "brightRed": "#F7768E",
            "brightGreen": "#9ECE6A",
            "brightYellow": "#E0AF68",
            "brightBlue": "#7AA2F7",
            "brightMagenta": "#BB9AF7",
            "brightCyan": "#7DCFFF",
            "brightWhite": "#C0CAF5",
        },
    },
    "dracula": {
        "id": "dracula",
        "isDark": True,
        "xterm": {
            "background": "#282A36",
            "foreground": "#F8F8F2",
            "cursor": "#FF79C6",
            "selectionBackground": "#44475A",
            "black": "#21222C",
            "red": "#FF5555",
            "green": "#50FA7B",
            "yellow": "#F1FA8C",
            "blue": "#BD93F9",
            "magenta": "#FF79C6",
            "cyan": "#8BE9FD",
            "white": "#F8F8F2",
            "brightBlack": "#6272A4",
            "brightRed": "#FF6E6E",
            "brightGreen": "#69FF94",
            "brightYellow": "#FFFFA5",
            "brightBlue": "#D6ACFF",
            "brightMagenta": "#FF92DF",
            "brightCyan": "#A4FFFF",
            "brightWhite": "#FFFFFF",
        },
    },
    "catppuccinMocha": {
        "id": "catppuccinMocha",
        "isDark": True,
        "xterm": {
            "background": "#1E1E2E",
            "foreground": "#CDD6F4",
            "cursor": "#F5E0DC",
            "selectionBackground": "#45475A",
            "black": "#45475A",
            "red": "#F38BA8",
            "green": "#A6E3A1",
            "yellow": "#F9E2AF",
            "blue": "#89B4FA",
            "magenta": "#F5C2E7",
            "cyan": "#94E2D5",
            "white": "#BAC2DE",
            "brightBlack": "#585B70",
            "brightRed": "#F38BA8",
            "brightGreen": "#A6E3A1",
            "brightYellow": "#F9E2AF",
            "brightBlue": "#89B4FA",
            "brightMagenta": "#F5C2E7",
            "brightCyan": "#94E2D5",
            "brightWhite": "#A6ADC8",
        },
    },
    "solarizedDark": {
        "id": "solarizedDark",
        "isDark": True,
        "xterm": {
            "background": "#002B36",
            "foreground": "#93A1A1",
            "cursor": "#2AA198",
            "selectionBackground": "#073642",
            "black": "#073642",
            "red": "#DC322F",
            "green": "#859900",
            "yellow": "#B58900",
            "blue": "#268BD2",
            "magenta": "#D33682",
            "cyan": "#2AA198",
            "white": "#EEE8D5",
            "brightBlack": "#586E75",
            "brightRed": "#CB4B16",
            "brightGreen": "#586E75",
            "brightYellow": "#657B83",
            "brightBlue": "#839496",
            "brightMagenta": "#6C71C4",
            "brightCyan": "#93A1A1",
            "brightWhite": "#FDF6E3",
        },
    },
    "solarizedLight": {
        "id": "solarizedLight",
        "isDark": False,
        "xterm": {
            "background": "#FDF6E3",
            "foreground": "#586E75",
            "cursor": "#2AA198",
            "selectionBackground": "#EEE8D5",
            "black": "#073642",
            "red": "#DC322F",
            "green": "#859900",
            "yellow": "#B58900",
            "blue": "#268BD2",
            "magenta": "#D33682",
            "cyan": "#2AA198",
            "white": "#EEE8D5",
            "brightBlack": "#002B36",
            "brightRed": "#CB4B16",
            "brightGreen": "#586E75",
            "brightYellow": "#657B83",
            "brightBlue": "#839496",
            "brightMagenta": "#6C71C4",
            "brightCyan": "#93A1A1",
            "brightWhite": "#FDF6E3",
        },
    },
}
