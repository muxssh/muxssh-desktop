#!/usr/bin/env python3
"""MuxSSH Desktop entry point — backward-compatible script wrapper."""

from __future__ import annotations

from muxssh_desktop.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
