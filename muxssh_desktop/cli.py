#!/usr/bin/env python3
"""MuxSSH Desktop CLI entry point — zero-exe Python SSH & tmux workstation."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request

REQUIRED_PACKAGES = [
    ("asyncssh", "asyncssh"),
    ("starlette", "starlette"),
    ("uvicorn", "uvicorn"),
    ("websockets", "websockets"),
]


def _resolve_base_dir(data_dir: Path | None) -> Path:
    base = Path(data_dir) if data_dir is not None else (Path.home() / ".muxssh-desktop")
    base.mkdir(parents=True, exist_ok=True)
    return base


def _configure_headless_stdio(data_dir: Path | None) -> bool:
    """Ensure stdout/stderr exist under Windows pythonw.exe (no console attached)."""
    is_headless = sys.stdout is None or sys.stderr is None
    if not is_headless:
        return False
    log_stream = None
    try:
        log_path = _resolve_base_dir(data_dir) / "muxssh.log"
        log_stream = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        log_stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = log_stream
    if sys.stderr is None:
        sys.stderr = log_stream
    return True


def _try_reuse_running_instance(runtime_file: Path, expected_version: str) -> str | None:
    """Return existing authenticated URL if a matching local MuxSSH instance is alive."""
    if not runtime_file.is_file():
        return None
    try:
        info = json.loads(runtime_file.read_text(encoding="utf-8"))
        port = int(info.get("port", 0))
        token = str(info.get("token", ""))
        url = str(info.get("url", ""))
        if not port or not token or not url:
            return None
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/health",
            headers={"X-MuxSSH-Token": token},
        )
        with urllib.request.urlopen(req, timeout=0.45) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
        if payload.get("ok") is True and payload.get("version") == expected_version:
            return url
    except Exception:
        return None
    return None


def _write_runtime_file(runtime_file: Path, data: dict[str, object]) -> None:
    tmp = runtime_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(runtime_file)


def _cleanup_runtime_file(runtime_file: Path, my_pid: int) -> None:
    try:
        if not runtime_file.is_file():
            return
        info = json.loads(runtime_file.read_text(encoding="utf-8"))
        if int(info.get("pid", -1)) == my_pid:
            runtime_file.unlink(missing_ok=True)
    except Exception:
        pass


def _check_dependencies() -> None:
    missing = []
    for mod, pkg in REQUIRED_PACKAGES:
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        print("Missing required packages:", ", ".join(missing))
        print("Please run:  pip install muxssh-desktop   (or: pip install -r requirements.txt)")
        sys.exit(1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MuxSSH Desktop — SSH & tmux client")
    parser.add_argument("--port", type=int, default=0, help="Localhost port (default: auto)")
    parser.add_argument("--no-browser", action="store_true", help="Do not launch browser window")
    parser.add_argument("--data-dir", type=Path, default=None, help="Config directory (default: ~/.muxssh-desktop)")
    parser.add_argument("--new-instance", action="store_true", help="Always start a fresh background server")
    args = parser.parse_args(argv)

    is_headless = _configure_headless_stdio(args.data_dir)
    _check_dependencies()

    import uvicorn
    from muxssh_desktop import __version__
    from muxssh_desktop.launcher import find_free_port, open_app_window
    from muxssh_desktop.server import create_app

    base_dir = _resolve_base_dir(args.data_dir)
    runtime_file = base_dir / "runtime.json"

    if not args.new_instance and args.port == 0:
        existing_url = _try_reuse_running_instance(runtime_file, __version__)
        if existing_url:
            print(f"[MuxSSH] Reusing running MuxSSH Desktop v{__version__} instance")
            if not args.no_browser:
                mode = open_app_window(existing_url)
                print(f"[MuxSSH] Opened UI via {mode}")
            return 0

    port = find_free_port(args.port)
    token = secrets.token_urlsafe(24)
    url = f"http://127.0.0.1:{port}/?token={token}"

    app = create_app(data_dir=args.data_dir, auth_token=token)
    config_kwargs: dict[str, object] = {
        "host": "127.0.0.1",
        "port": port,
        "log_level": "warning",
        "access_log": False,
    }
    if is_headless:
        config_kwargs["log_config"] = None
    config = uvicorn.Config(app, **config_kwargs)
    server = uvicorn.Server(config)
    app.state.uvicorn_server = server

    my_pid = os.getpid()
    _write_runtime_file(
        runtime_file,
        {
            "pid": my_pid,
            "port": port,
            "token": token,
            "url": url,
            "version": __version__,
        },
    )

    print("=" * 60)
    print(f"  MuxSSH Desktop v{__version__} started (localhost only)")
    print(f"  URL: {url}")
    print("  Press Ctrl+C to disconnect all SSH sessions and exit.")
    print("=" * 60)

    if not args.no_browser:
        def _launch_soon() -> None:
            time.sleep(0.55)
            mode = open_app_window(url)
            print(f"[MuxSSH] Opened UI via {mode}")

        threading.Thread(target=_launch_soon, daemon=True).start()

    try:
        server.run()
    finally:
        _cleanup_runtime_file(runtime_file, my_pid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
