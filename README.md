# MuxSSH Desktop

> Cross-platform **zero-`.exe`** Python SSH & `tmux` workstation built for locked-down corporate Windows (Python 3.10–3.14+), macOS, and Linux — tailored for monitoring servers and AI coding CLIs (`Codex`, `Claude Code`, etc.).

Runs a local `AsyncSSH` + `Starlette` backend over loopback and opens a standalone browser app window (`Microsoft Edge --app` / `Google Chrome --app`) with offline-vendored `xterm.js` — **no `.exe` binaries, no C compiler, and zero external web requests required.**

---

## Install & Run (Recommended via PyPI)

```bash
pip install muxssh-desktop
muxssh
```

*(On restricted Windows with multiple Python versions, use `py -3 -m pip install muxssh-desktop` and `py -3 -m muxssh_desktop`.)*

### Optional: Create Zero-`.exe` Desktop & Taskbar/Dock Shortcuts

```bash
muxssh-shortcut
```

- **Windows**: Creates `MuxSSH Desktop.lnk` on your Desktop & Start Menu backed by `pythonw.exe` (no console window) so you can pin it straight to the Windows Taskbar. Clicking the shortcut again reuses the running background server cleanly.
- **macOS**: Generates `~/Applications/MuxSSH Desktop.app` (plus a Desktop symlink) that you can drag directly onto the Dock.

### Or Run from Source

```bash
git clone https://github.com/muxssh/muxssh-desktop.git
cd muxssh-desktop
pip install -r requirements.txt
python muxssh.py
```

#### CLI Options
- `--port 8765` — bind a fixed localhost port (default picks a free port automatically)
- `--no-browser` — print the authenticated localhost URL without auto-launching a window
- `--data-dir ~/.muxssh-desktop` — custom config directory
- `--new-instance` — force launching a separate background instance

---

## Key Features

- **Zero-`.exe` Policy Friendly**: Pure Python + standard browser `--app` window; works even on corporate Windows machines where custom `.exe` executables are blocked by security policy.
- **Multi-Tab & Split-Pane Grid (`1×1`, `1×2`, `2×1`, `2×2`)**: Monitor up to 4 concurrent `tmux` / SSH panes side-by-side (`Alt+1..4` to focus, `Alt+Z` to quick-zoom a pane), drag tabs to reorder, and restore your workspace in one click.
- **AI Voice Input (`Alt+V`, BYOK)**:
  - Press **`Alt+V`** or click **Voice** to record via browser microphone (zero `PyAudio` / `ffmpeg` / `.exe` required), transcribe via SiliconFlow (`FunAudioLLM/SenseVoiceSmall`), OpenAI, Groq, or your own local Whisper server, and optionally polish filler words & CLI terminology (`tmux`, `git`, `ProxyJump`, `Codex`, etc.).
  - API keys are stored strictly in your OS Keyring (`Windows Credential Manager` / `macOS Keychain`).
- **Screenshot & Image Upload for AI CLIs**:
  - Press **`Ctrl+V` / `Cmd+V`** with a screenshot in your clipboard, **drag & drop** 1–4 images onto the terminal, or click **Image**.
  - Compresses locally in-browser, streams over your active SSH connection (including ProxyJump) to `/tmp/muxssh-<uid>/img-...`, and inserts the remote path(s) straight into your CLI prompt.
- **SFTP File Upload & Download (File Manager)**:
  - Click **Files** to browse remote directories, create folders, filter files, insert remote paths directly into your terminal, stream-download any file (Unicode filenames supported), or upload multiple files via picker or drag & drop with live progress — works seamlessly over ProxyJump.
- **Live Output Activity Indicators**: Viewport-fingerprinted green **"Active"** and blue **"New output"** indicators help track background AI agents or long builds without noisy clock/cursor false positives.
- **Full-History & `tmux` Scrollback Search**: Highlights matches on screen with CJK-accurate positioning and offers **Search All** (`Ctrl+Enter`) to scan full remote `tmux` scrollback history and jump straight to the matching line.
- **Native ProxyJump & Strict TOFU Verification**: Hop through bastion/VPS servers with per-hop SHA256 fingerprint pinning and OS Keyring (`Windows Credential Manager` / `macOS Keychain`) password storage.
- **Smart Clipboard (OSC 52 + Windows Shortcuts)**: Supports `tmux` mouse-drag OSC 52 copy, copy-on-select, right-click paste, `Ctrl+Shift+C/V`, and `Ctrl+±/0` font zoom.
- **Automatic Update Notifications & One-Click Upgrade**: Quietly checks PyPI in the background on startup and displays a compact banner whenever a newer version is released, with one-click `pip install -U muxssh-desktop` + restart.
- **Bilingual UI & 7 Terminal Themes**: Instant English / Simplified Chinese (`简体中文`) switching with Tokyo Night, Pure Black OLED, Dracula, Catppuccin Mocha, and Solarized themes.

---

## Companion iOS App — MuxSSH on the App Store

Need to check on your builds or reply to your AI coding CLI away from your desk?

**MuxSSH for iPhone** lets you seamlessly re-attach to the exact same remote `tmux` sessions on the go, with Face ID / Apple Secure Enclave hardware keys, ProxyJump, Wi-Fi/5G auto-reconnect, and iPhone screenshot upload over SSH:

👉 **[Download MuxSSH on the App Store](https://apps.apple.com/app/id6850331235)**

---

## 中文简介

**MuxSSH Desktop** 是一款免 `.exe` 的跨平台 Python SSH & `tmux` 桌面终端（专为禁止运行第三方 `.exe` 的受限 Windows 办公电脑、macOS 及 Linux 设计，支持 4 分屏、SFTP 文件上传/下载、截图 `Ctrl+V` 直传服务器填入 Codex / Claude Code 输入框、`tmux` 全量历史搜索、跳板机与中文界面）。

```bash
pip install muxssh-desktop
muxssh
```

创建零 `.exe` 桌面快捷方式（Windows 生成 `pythonw.exe` 快捷方式、macOS 生成 `.app`）：

```bash
muxssh-shortcut
```

出门在外想用手机继续接管同一个 `tmux` 会话？欢迎体验配套原生 iOS 客户端 👉 [MuxSSH（App Store）](https://apps.apple.com/app/id6850331235)。

---

## Security Model

- Backend listens strictly on `127.0.0.1` only.
- Every launch generates a random auth token (`HttpOnly; SameSite=Strict` cookie) with localhost `Origin` validation on API and WebSocket endpoints.
- All frontend assets (`xterm.js` and addons) are vendored locally in `muxssh_desktop/static/vendor/` with zero external telemetry or CDN requests.

## License

[MIT](./LICENSE)
