#!/usr/bin/env python3
"""Create zero-exe Windows (.lnk) and macOS (.app) shortcuts for MuxSSH Desktop."""

from __future__ import annotations

from muxssh_desktop.shortcut import main

if __name__ == "__main__":
    raise SystemExit(main())
