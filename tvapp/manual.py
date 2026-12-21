"""In-app manual for the media management tool."""

from __future__ import annotations

import html
import re

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextEdit, QVBoxLayout, QWidget

from tvapp.qt_bootstrap import current_mode, theme_colors
from tvutil.cli import command_help, command_help_colored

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
    "Check looks through the folder for problems. Run Check, or tv check, "
    "right before you upload the folder to Tsugi Video.\n"
    "\n"
    "You can also run long-running processes using the tv command "
    "with a parameter as follows:\n"
    "\n"
    "You can see this same command list by typing tv help, or by "
    "clicking Help in this window."
)

ANSI_SGR = re.compile(r"\x1b\[([0-9;]*)m")

# argparse uses the same SGR codes as tv help. These are readable on the
# light and dark Help backgrounds, not the raw terminal palette.
LIGHT_ANSI = {
    30: "#212529",
    31: "#b02a37",
    32: "#146c43",
    33: "#997404",
    34: "#0a58ca",
    35: "#6f42c1",
    36: "#087990",
    37: "#212529",
}
DARK_ANSI = {
    30: "#dee2e6",
    31: "#ea868f",
    32: "#75b798",
    33: "#ffda6a",
    34: "#6ea8fe",
    35: "#d0a2f7",
    36: "#6edff6",
    37: "#f8f9fa",
}


def manual_text() -> str:
    """The Help window text: GUI note, then the tv command list."""
    return INTRO + "\n\n" + command_help()


def manual_html() -> str:
    """The same manual, with the tv help colors painted for the Help window."""
    tokens = theme_colors()
    dark = current_mode() == "dark"
    palette = DARK_ANSI if dark else LIGHT_ANSI
    body = ansi_to_html(INTRO + "\n\n" + command_help_colored(), palette, tokens["fg"])
    return f'<div style="color:{tokens["fg"]}; font-family:Menlo,monospace;">{body}</div>'


def ansi_to_html(text: str, palette: dict[int, str], default: str) -> str:
    """Turn ANSI color codes into HTML spans. Other text is escaped."""
    parts: list[str] = ['<pre style="margin:0; white-space:pre-wrap;">']
    bold = False
    color: str | None = None
    open_span = False

    def close_span() -> None:
        nonlocal open_span
        if open_span:
            parts.append("</span>")
            open_span = False

    def open_current() -> None:
        nonlocal open_span
        styles: list[str] = []
        if bold:
            styles.append("font-weight:700")
        if color:
            styles.append(f"color:{color}")
        if styles:
            parts.append(f'<span style="{"; ".join(styles)}">')
            open_span = True

    pos = 0
    for match in ANSI_SGR.finditer(text):
        chunk = text[pos : match.start()]
        if chunk:
            if not open_span:
                open_current()
            parts.append(html.escape(chunk))
        close_span()
        codes = [int(part) for part in match.group(1).split(";") if part]
        if not codes:
            codes = [0]
        for code in codes:
            if code == 0:
                bold = False
                color = None
            elif code == 1:
                bold = True
            elif code in palette:
                color = palette[code]
            elif 90 <= code <= 97:
                color = palette.get(code - 60)
        pos = match.end()
    tail = text[pos:]
    if tail:
        if not open_span:
            open_current()
        parts.append(html.escape(tail))
    close_span()
    parts.append("</pre>")
    return "".join(parts)


def about_text() -> str:
    """The About box text."""
    return ABOUT


class ManualDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Help")
        self.resize(760, 620)
        layout = QVBoxLayout(self)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.setHtml(manual_html())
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
