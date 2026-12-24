#!/usr/bin/env python3
"""Create zero-exe Windows (.lnk) and macOS (.app) shortcuts for MuxSSH Desktop."""

from __future__ import annotations

import argparse
from pathlib import Path
import plistlib
import shlex
import shutil
import struct
import subprocess
import sys


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _resolve_windows_python(console: bool) -> str:
    exe = Path(sys.executable)
    if not console:
        pythonw = exe.parent / "pythonw.exe"
        if pythonw.is_file():
            return str(pythonw)
    return str(exe)


def _resolve_repo_root() -> Path | None:
    """Return the checkout root if running from a source checkout with muxssh.py."""
    candidate = Path(__file__).resolve().parent.parent
    if (candidate / "muxssh.py").is_file() and (candidate / "pyproject.toml").is_file():
        return candidate
    if (candidate / "muxssh.py").is_file() and (candidate / "requirements.txt").is_file():
        return candidate
    return None


def _resolve_posix_python(repo_root: Path | None) -> str:
    if repo_root is not None:
        for rel in (".venv/bin/python", ".venv/bin/python3", "venv/bin/python", "venv/bin/python3"):
            cand = repo_root / rel
            if cand.is_file():
                return str(cand)
    return str(sys.executable)


def _static_dir() -> Path:
    return Path(__file__).resolve().parent / "static"


def install_windows_shortcuts(console: bool = False) -> None:
    repo_root = _resolve_repo_root()
    static_dir = _static_dir()
    icon_file = static_dir / "favicon.ico"
    target_exe = _resolve_windows_python(console=console)
    icon_loc = f"{icon_file},0" if icon_file.is_file() else f"{target_exe},0"

    if repo_root is not None:
        entry_script = repo_root / "muxssh.py"
        launch_args = f'-X utf8 "{entry_script}"'
        work_dir = str(repo_root)
    else:
        launch_args = "-X utf8 -m muxssh_desktop"
        work_dir = str(Path.home())

    ps_script = f"""
$ErrorActionPreference = 'Stop'
$WshShell = New-Object -ComObject WScript.Shell
$DesktopDir = [Environment]::GetFolderPath('Desktop')
$ProgramsDir = [Environment]::GetFolderPath('Programs')
$Paths = @(
    (Join-Path $DesktopDir 'MuxSSH Desktop.lnk'),
    (Join-Path $ProgramsDir 'MuxSSH Desktop.lnk')
)
foreach ($ShortcutPath in $Paths) {{
    $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = {_ps_quote(target_exe)}
    $Shortcut.Arguments = {_ps_quote(launch_args)}
    $Shortcut.WorkingDirectory = {_ps_quote(work_dir)}
    $Shortcut.IconLocation = {_ps_quote(icon_loc)}
    $Shortcut.Description = 'MuxSSH Desktop — SSH & tmux Workstation'
    $Shortcut.Save()
    Write-Output $ShortcutPath
}}
"""
    res = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            ps_script,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    created = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    print("MuxSSH Desktop shortcuts created (zero-exe):")
    for p in created:
        print(f"  - {p}")
    print(f"Launcher: {target_exe} {launch_args}")
    print()
    print("How to pin to Windows Taskbar / 如何固定到任务栏:")
    print("  1. Open Start Menu and search 'MuxSSH Desktop' (or right-click the Start Menu shortcut).")
    print("  2. Choose 'Pin to taskbar' (固定到任务栏).")
    print("  Note: Clicking the shortcut again reuses the running background server cleanly.")


def uninstall_windows_shortcuts() -> None:
    ps_script = """
$ErrorActionPreference = 'SilentlyContinue'
$DesktopDir = [Environment]::GetFolderPath('Desktop')
$ProgramsDir = [Environment]::GetFolderPath('Programs')
foreach ($P in @(
    (Join-Path $DesktopDir 'MuxSSH Desktop.lnk'),
    (Join-Path $ProgramsDir 'MuxSSH Desktop.lnk')
)) {
    if (Test-Path $P) {
        Remove-Item $P -Force
        Write-Output "Removed: $P"
    }
}
"""
    res = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            ps_script,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    out = res.stdout.strip()
    print(out if out else "No MuxSSH Desktop shortcuts found.")


def _build_macos_icns(static_dir: Path, out_icns: Path) -> bool:
    """Pack multi-size PNG icons (16/32/256/512) into a native Apple .icns file."""
    try:
        ico_frames: dict[int, bytes] = {}
        ico_path = static_dir / "favicon.ico"
        if ico_path.is_file():
            ico = ico_path.read_bytes()
            if len(ico) >= 6:
                _, _, count = struct.unpack("<HHH", ico[:6])
                for i in range(count):
                    start = 6 + i * 16
                    if start + 16 > len(ico):
                        break
                    w, _, _, _, _, _, size, offset = struct.unpack("<BBBBHHII", ico[start : start + 16])
                    dim = 256 if w == 0 else w
                    frame = ico[offset : offset + size]
                    if frame[:8] == b"\x89PNG\r\n\x1a\n":
                        ico_frames[dim] = frame

        icon32_p = static_dir / "icon-32.png"
        icon512_p = static_dir / "icon-512.png"
        chunks: list[tuple[bytes, bytes]] = []
        if 16 in ico_frames:
            chunks.append((b"icp4", ico_frames[16]))
        if icon32_p.is_file():
            chunks.append((b"icp5", icon32_p.read_bytes()))
        elif 32 in ico_frames:
            chunks.append((b"icp5", ico_frames[32]))
        if 256 in ico_frames:
            chunks.append((b"ic08", ico_frames[256]))
        if icon512_p.is_file():
            chunks.append((b"ic09", icon512_p.read_bytes()))

        if not chunks:
            return False

        body = bytearray()
        for tag, data in chunks:
            body += tag + struct.pack(">I", 8 + len(data)) + data
        out_icns.write_bytes(b"icns" + struct.pack(">I", 8 + len(body)) + bytes(body))
        return out_icns.is_file() and out_icns.stat().st_size > 0
    except Exception:
        return False


def install_macos_shortcuts(
    install_dir: Path | None = None,
    create_desktop_link: bool = True,
) -> Path:
    repo_root = _resolve_repo_root()
    static_dir = _static_dir()
    python_exe = _resolve_posix_python(repo_root)

    target_dir = Path(install_dir) if install_dir is not None else (Path.home() / "Applications")
    target_dir.mkdir(parents=True, exist_ok=True)
    app_path = target_dir / "MuxSSH Desktop.app"
    if app_path.exists() or app_path.is_symlink():
        if app_path.is_symlink() or app_path.is_file():
            app_path.unlink()
        else:
            shutil.rmtree(app_path)

    contents_dir = app_path / "Contents"
    macos_dir = contents_dir / "MacOS"
    resources_dir = contents_dir / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    resources_dir.mkdir(parents=True, exist_ok=True)

    icns_path = resources_dir / "AppIcon.icns"
    has_icns = _build_macos_icns(static_dir, icns_path)

    plist_data = {
        "CFBundleName": "MuxSSH Desktop",
        "CFBundleDisplayName": "MuxSSH Desktop",
        "CFBundleIdentifier": "com.muxssh.desktop.launcher",
        "CFBundleVersion": "1.0.0",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "MuxSSHLauncher",
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
    }
    if has_icns:
        plist_data["CFBundleIconFile"] = "AppIcon"
    (contents_dir / "Info.plist").write_bytes(plistlib.dumps(plist_data))

    if repo_root is not None:
        cd_dir = str(repo_root)
        cmd_str = f"{shlex.quote(python_exe)} {shlex.quote(str(repo_root / 'muxssh.py'))}"
    else:
        cd_dir = str(Path.home())
        cmd_str = f"{shlex.quote(python_exe)} -m muxssh_desktop"

    launcher_script = macos_dir / "MuxSSHLauncher"
    launcher_body = (
        "#!/bin/sh\n"
        'mkdir -p "$HOME/.muxssh-desktop"\n'
        f"cd {shlex.quote(cd_dir)} || exit 1\n"
        f"nohup {cmd_str} "
        '>> "$HOME/.muxssh-desktop/muxssh.log" 2>&1 </dev/null &\n'
        "exit 0\n"
    )
    launcher_script.write_text(launcher_body, encoding="utf-8")
    launcher_script.chmod(0o755)

    subprocess.run(["touch", str(app_path)], check=False)

    created = [str(app_path)]
    if create_desktop_link:
        desktop_link = Path.home() / "Desktop" / "MuxSSH Desktop.app"
        desktop_link.parent.mkdir(parents=True, exist_ok=True)
        if desktop_link.is_symlink() or desktop_link.is_file():
            desktop_link.unlink()
        elif desktop_link.exists():
            shutil.rmtree(desktop_link)
        desktop_link.symlink_to(app_path)
        created.append(str(desktop_link))

    print("MuxSSH Desktop macOS launcher created:")
    for p in created:
        print(f"  - {p}")
    print(f"Python: {python_exe}")
    print()
    print("Usage / 使用方法:")
    print("  1. Double-click 'MuxSSH Desktop.app' on Desktop or ~/Applications.")
    print("  2. Drag it to the macOS Dock to pin it there.")
    print("  Note: Clicking it again reuses the running background server cleanly.")
    return app_path


def uninstall_macos_shortcuts(install_dir: Path | None = None) -> None:
    target_dir = Path(install_dir) if install_dir is not None else (Path.home() / "Applications")
    candidates = [
        Path.home() / "Desktop" / "MuxSSH Desktop.app",
        target_dir / "MuxSSH Desktop.app",
    ]
    removed = []
    for p in candidates:
        if p.is_symlink() or p.is_file():
            p.unlink()
            removed.append(str(p))
        elif p.exists():
            shutil.rmtree(p)
            removed.append(str(p))
    if removed:
        for r in removed:
            print(f"Removed: {r}")
    else:
        print("No MuxSSH Desktop shortcuts found.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install Windows or macOS shortcuts for MuxSSH Desktop")
    parser.add_argument("--console", action="store_true", help="Windows: use python.exe console instead of silent pythonw.exe")
    parser.add_argument("--uninstall", action="store_true", help="Remove created shortcuts")
    parser.add_argument("--install-dir", type=Path, default=None, help="macOS: target Applications directory (default: ~/Applications)")
    parser.add_argument("--no-desktop", action="store_true", help="macOS: skip creating ~/Desktop symlink")
    args = parser.parse_args(argv)

    if sys.platform.startswith("win"):
        if args.uninstall:
            uninstall_windows_shortcuts()
        else:
            install_windows_shortcuts(console=args.console)
        return 0

    if sys.platform == "darwin":
        if args.uninstall:
            uninstall_macos_shortcuts(install_dir=args.install_dir)
        else:
            install_macos_shortcuts(
                install_dir=args.install_dir,
                create_desktop_link=not args.no_desktop,
            )
        return 0

    print("Shortcut installation currently supports Windows (.lnk) and macOS (.app).")
    print(f"On this OS, launch directly with: {sys.executable} -m muxssh_desktop")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
