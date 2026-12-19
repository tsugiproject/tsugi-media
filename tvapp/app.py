"""Start the Tsugi Media desktop window."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from tvapp.qt_bootstrap import apply_theme
from tvapp.window import MainWindow


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    app = QApplication(sys.argv)
    apply_theme(app)
    app.setApplicationName("Tsugi Media")
    app.setOrganizationName("Tsugi")
    app.setOrganizationDomain("tsugi.org")
    window = MainWindow()
    window.show()
    start = Path(argv[0]).expanduser() if argv else None
    if start is not None:
        window.open_path(start)
    else:
        window.open_last_repository()
    return app.exec()
