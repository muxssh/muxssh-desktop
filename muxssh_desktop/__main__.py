"""Allow launching via `python -m muxssh_desktop`."""

from muxssh_desktop.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
