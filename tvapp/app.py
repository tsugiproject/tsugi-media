"""Start the Tsugi Media desktop window."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from tvapp.icon import application_icon, icon_dock_png
from tvapp.macos import APP_NAME, name_macos_application, relaunch_macos_launcher, set_macos_dock_icon
from tvapp.qt_bootstrap import apply_theme
from tvapp.window import MainWindow


def start_folder(argv: list[str]) -> Path | None:
    """A path on the command line wins. Otherwise use MEDIA_ROOT from media.env."""
    if argv:
        return Path(argv[0]).expanduser()
    root = os.environ.get("MEDIA_ROOT", "").strip()
    if root:
        return Path(root).expanduser()
    return None


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    relaunch_macos_launcher()
    name_macos_application(APP_NAME)
    app = QApplication(sys.argv)
    apply_theme(app)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("Tsugi")
    app.setOrganizationDomain("tsugi.org")
    icon = application_icon()
    app.setWindowIcon(icon)
    set_macos_dock_icon(str(icon_dock_png()))
    window = MainWindow()
    window.setWindowIcon(icon)
    window.show()
    start = start_folder(argv)
    if start is not None:
        window.open_path(start)
    else:
        window.open_last_repository()
    return app.exec()
