"""Localhost port allocation and standalone Edge/Chrome --app window launcher."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import webbrowser


def find_free_port(preferred: int = 0) -> int:
    if preferred > 0:
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _find_chromium_app_browser() -> str | None:
    if sys.platform.startswith("win"):
        candidates = [
            shutil.which("msedge"),
            shutil.which("msedge.exe"),
            shutil.which("chrome"),
            shutil.which("chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        ]
    elif sys.platform == "darwin":
        home_apps = Path.home() / "Applications"
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            str(home_apps / "Google Chrome.app/Contents/MacOS/Google Chrome"),
            str(home_apps / "Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            shutil.which("google-chrome"),
            shutil.which("chromium"),
        ]
    else:
        candidates = [
            shutil.which("microsoft-edge"),
            shutil.which("google-chrome"),
            shutil.which("chromium"),
            shutil.which("chromium-browser"),
        ]

    for path in candidates:
        if path and Path(path).is_file():
            return path
    return None


def open_app_window(url: str) -> str:
    """Launch a standalone app window (Edge/Chrome --app) or fall back to default browser."""
    browser = _find_chromium_app_browser()
    if browser:
        try:
            kwargs: dict[str, object] = {
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "stdin": subprocess.DEVNULL,
            }
            if sys.platform.startswith("win"):
                kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0)
            cmd = [browser, "--new-window", f"--app={url}"] if sys.platform == "darwin" else [browser, f"--app={url}"]
            subprocess.Popen(cmd, **kwargs)
            return f"app-window ({Path(browser).name})"
        except Exception:
            pass
    webbrowser.open(url)
    return "default-browser"
