"""In-app manual for the media management tool."""

from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPlainTextEdit, QVBoxLayout, QWidget

from tvutil.cli import command_help

ABOUT_TITLE = "TV, the Tsugi Video Management Tool"

ABOUT = (
    "TV, the Tsugi Video Management Tool.\n"
    "\n"
    "This tool can be used to manage your media folder and your media.yaml, "
    "so you can then upload the folder to Tsugi Video for encoding and streaming."
)

INTRO = (
    "You can manage your media.yaml contents here.\n"
    "\n"
    "You can also run long-running processes using the tv command "
    "with a parameter as follows:\n"
    "\n"
    "You can see this same command list by typing tv help, or by "
    "clicking Help in this window."
)


def manual_text() -> str:
    """The Help window text: GUI note, then the tv command list."""
    return INTRO + "\n\n" + command_help()


def about_text() -> str:
    """The About box text."""
    return ABOUT


class ManualDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Help")
        self.resize(760, 620)
        layout = QVBoxLayout(self)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlainText(manual_text())
        font = QFont()
        font.setStyleHint(QFont.Monospace)
        font.setFamily("Menlo")
        self.text.setFont(font)
        layout.addWidget(self.text)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        close = buttons.button(QDialogButtonBox.Close)
        if close is not None:
            close.clicked.connect(self.accept)
        layout.addWidget(buttons)
