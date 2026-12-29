"""PyPI update checker and optional one-click pip upgrader for MuxSSH Desktop."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.request

PYPI_JSON_URL = "https://pypi.org/pypi/muxssh-desktop/json"
RELEASES_URL = "https://github.com/muxssh/muxssh-desktop/releases/latest"
PYPI_PROJECT_URL = "https://pypi.org/project/muxssh-desktop/"
INSTALL_COMMAND = "pip install -U muxssh-desktop"
CACHE_TTL_SECONDS = 6 * 3600

_VER_RE = re.compile(r"^\s*v?(\d+(?:\.\d+)*)", re.IGNORECASE)


def parse_version_tuple(version_str: str) -> tuple[int, ...]:
    """Parse a release version like 'v1.2.0' or '1.2.0-b9' into a comparable int tuple."""
    m = _VER_RE.match(version_str or "")
    if not m:
        return (0,)
    return tuple(int(part) for part in m.group(1).split("."))


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if `latest` represents a strictly higher version than `current`."""
    lat_t = parse_version_tuple(latest)
    cur_t = parse_version_tuple(current)
    width = max(len(lat_t), len(cur_t))
    lat_pad = lat_t + (0,) * (width - len(lat_t))
    cur_pad = cur_t + (0,) * (width - len(cur_t))
    return lat_pad > cur_pad


def is_source_checkout() -> bool:
    root = Path(__file__).resolve().parent.parent
    return (root / ".git").exists() and (root / "pyproject.toml").is_file()


def fetch_latest_pypi_version(timeout: float = 4.0) -> str | None:
    """Fetch the latest published version string from PyPI JSON API (returns None on failure)."""
    try:
        req = urllib.request.Request(
            PYPI_JSON_URL,
            headers={
                "Accept": "application/json",
                "User-Agent": "MuxSSH-Desktop-UpdateCheck",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        ver = str((payload.get("info") or {}).get("version") or "").strip()
        return ver or None
    except Exception:
        return None


def _summarize_output(stdout: str, stderr: str, limit: int = 400) -> str:
    combined = ((stdout or "") + "\n" + (stderr or "")).strip()
    if not combined:
        return ""
    lines = [line.strip() for line in combined.splitlines() if line.strip()]
    tail = "\n".join(lines[-5:])
    return tail[-limit:]


class UpdateManager:
    def __init__(self, current_version: str) -> None:
        self.current_version = current_version
        self._lock = threading.Lock()
        self._last_checked_ts: float = 0.0
        self._status: dict[str, Any] = self._build_status(latest_version=None, checked_at=None, error=None)

    def _build_status(
        self,
        *,
        latest_version: str | None,
        checked_at: str | None,
        error: str | None,
    ) -> dict[str, Any]:
        update_available = bool(latest_version and is_newer_version(latest_version, self.current_version))
        return {
            "current_version": self.current_version,
            "latest_version": latest_version,
            "update_available": update_available,
            "release_url": RELEASES_URL,
            "pypi_url": PYPI_PROJECT_URL,
            "install_command": INSTALL_COMMAND,
            "can_self_upgrade": not is_source_checkout(),
            "checked_at": checked_at,
            "error": error,
        }

    def cached_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def check_now(self, force: bool = False) -> dict[str, Any]:
        now_ts = time.monotonic()
        with self._lock:
            if (
                not force
                and self._last_checked_ts > 0
                and (now_ts - self._last_checked_ts) < CACHE_TTL_SECONDS
            ):
                return dict(self._status)

        latest = fetch_latest_pypi_version()
        checked_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._last_checked_ts = now_ts
            if latest is None:
                self._status = self._build_status(
                    latest_version=self._status.get("latest_version"),
                    checked_at=checked_at,
                    error="unreachable",
                )
            else:
                self._status = self._build_status(
                    latest_version=latest,
                    checked_at=checked_at,
                    error=None,
                )
            return dict(self._status)

    def run_pip_upgrade(self, timeout: float = 120.0) -> tuple[bool, str]:
        """Upgrade muxssh-desktop in the current Python environment."""
        cmd = [sys.executable, "-m", "pip", "install", "-U", "muxssh-desktop"]
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            if res.returncode != 0 and "externally-managed-environment" in (res.stderr or ""):
                retry_cmd = [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "-U",
                    "--break-system-packages",
                    "muxssh-desktop",
                ]
                res = subprocess.run(
                    retry_cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                )
            summary = _summarize_output(res.stdout, res.stderr)
            return res.returncode == 0, summary
        except Exception as exc:
            return False, str(exc)

    def spawn_restarted_instance(self, data_dir: Path | None = None) -> None:
        """Spawn a detached fresh MuxSSH Desktop process (after pip upgrade)."""
        cmd = [sys.executable, "-X", "utf8", "-m", "muxssh_desktop", "--new-instance"]
        if data_dir is not None:
            cmd.extend(["--data-dir", str(data_dir)])
        kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": str(Path.home()),
        }
        if sys.platform.startswith("win"):
            kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **kwargs)
