"""Muse Thing: custom firmware and faceplate for the Spotify Car Thing."""

from __future__ import annotations

from pathlib import Path

__version__ = "0.1.0"
APP_NAME = "Muse Thing"
SERVICE_NAME = "musething"


def web_dir() -> Path:
    """Return the installed web faceplate, or the repo copy during development."""
    installed = Path("/usr/share/musething/web")
    if installed.is_dir():
        return installed
    return Path(__file__).resolve().parent.parent / "web"
