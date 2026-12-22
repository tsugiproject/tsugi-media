"""Tsugi Media application icon, the same mark as Tsugi Video."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon

ICON_DIR = Path(__file__).resolve().parent / "icons"


def icon_png() -> Path:
    """1024-pixel PNG used for the window icon."""
    return ICON_DIR / "tsugi-media.png"


def icon_dock_png() -> Path:
    """macOS Dock image: 824-pixel squircle on a 1024-pixel canvas."""
    return ICON_DIR / "tsugi-media-dock.png"


def icon_icns() -> Path:
    """macOS bundle icon for a packaged Tsugi Media.app."""
    return ICON_DIR / "tsugi-media.icns"


def application_icon() -> QIcon:
    return QIcon(str(icon_png()))
