"""Apply a Bootstrap 5-inspired look to a QApplication.

Styling is QSS plus QPalette. Widgets stay standard Qt widgets. Semantic
variants and sizes are Qt dynamic properties, not subclasses.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QStyleFactory, QWidget

MODES = ("light", "dark")
SIZES = ("sm", "md", "lg")
VARIANTS = (
    "primary",
    "secondary",
    "success",
    "danger",
    "warning",
    "info",
    "light",
    "dark",
    "outline-primary",
    "outline-secondary",
    "outline-success",
    "outline-danger",
    "outline-warning",
    "outline-info",
    "outline-light",
    "outline-dark",
)

# Bootstrap 5 semantic colors.
COLORS = {
    "primary": "#0d6efd",
    "secondary": "#6c757d",
    "success": "#198754",
    "danger": "#dc3545",
    "warning": "#ffc107",
    "info": "#0dcaf0",
    "light": "#f8f9fa",
    "dark": "#212529",
}

_MODE = "light"
_ACCENT = COLORS["primary"]
_TOKENS: dict[str, str] = {}


def apply_theme(
    app: QApplication,
    mode: str = "light",
    accent: str | None = None,
) -> None:
    """Apply the theme to ``app``.

    ``mode`` is ``light`` or ``dark``. ``accent`` replaces Bootstrap primary.
    Native file dialogs stay native: this does not set DontUseNativeDialogs.
    """
    global _MODE, _ACCENT, _TOKENS

    if not isinstance(app, QApplication):
        raise TypeError("apply_theme() needs a QApplication")
    mode = mode.lower()
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")

    _MODE = mode
    _ACCENT = _normalize_hex(accent or COLORS["primary"])
    _TOKENS = _tokens(mode, _ACCENT)

    if "Fusion" in QStyleFactory.keys():
        app.setStyle("Fusion")

    app.setFont(_system_font())
    app.setPalette(_palette(_TOKENS))
    app.setStyleSheet(_stylesheet(mode, _TOKENS))


def current_mode() -> str:
    """Return the mode last passed to ``apply_theme``."""
    return _MODE


def theme_colors() -> dict[str, str]:
    """Return the active color tokens, including status backgrounds."""
    if not _TOKENS:
        return _tokens("light", COLORS["primary"])
    return dict(_TOKENS)


def set_variant(widget: QWidget, variant: str | None) -> None:
    """Set a Bootstrap-like ``variant`` property and refresh the widget."""
    if variant is not None and variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}")
    widget.setProperty("variant", variant)
    refresh_style(widget)


def set_control_size(widget: QWidget, size: str | None) -> None:
    """Set ``controlSize`` to ``sm``, ``md``, ``lg``, or ``None`` for the default.

    Qt widgets already have a ``size`` property, so the theme uses ``controlSize``.
    """
    if size is not None and size not in SIZES:
        raise ValueError(f"size must be one of {SIZES}")
    widget.setProperty("controlSize", None if size in (None, "md") else size)
    refresh_style(widget)


def refresh_style(widget: QWidget) -> None:
    """Re-evaluate QSS after a dynamic property change."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _system_font() -> QFont:
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    if font.pointSize() <= 0:
        font.setPointSize(13)
    return font


def _normalize_hex(value: str) -> str:
    color = QColor(value)
    if not color.isValid():
        raise ValueError(f"invalid color: {value}")
    return color.name()


def _mix(left: str, right: str, amount: float) -> str:
    a = QColor(left)
    b = QColor(right)
    amount = max(0.0, min(1.0, amount))
    return QColor(
        round(a.red() + (b.red() - a.red()) * amount),
        round(a.green() + (b.green() - a.green()) * amount),
        round(a.blue() + (b.blue() - a.blue()) * amount),
    ).name()


def _on_color(background: str) -> str:
    color = QColor(background)
    # Relative luminance; warning, info, and light need dark text.
    luma = (0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()) / 255
    return "#212529" if luma > 0.65 else "#ffffff"


def _tokens(mode: str, accent: str) -> dict[str, str]:
    colors = dict(COLORS)
    colors["primary"] = accent
    hover = {name: _mix(value, "#000000", 0.15) for name, value in colors.items()}
    active = {name: _mix(value, "#000000", 0.20) for name, value in colors.items()}
    hover["light"] = _mix(colors["light"], "#000000", 0.08)
    active["light"] = _mix(colors["light"], "#000000", 0.12)
    hover["warning"] = _mix(colors["warning"], "#000000", 0.12)
    hover["info"] = _mix(colors["info"], "#000000", 0.12)

    if mode == "dark":
        base = {
            "window": "#212529",
            "surface": "#2b3035",
            "fg": "#dee2e6",
            "muted": "#adb5bd",
            "border": "#495057",
            "input_bg": "#212529",
            "input_border": "#495057",
            "header": "#2b3035",
            "hover": "#343a40",
            "disabled_bg": "#343a40",
            "disabled_fg": "#6c757d",
            "tooltip_bg": "#f8f9fa",
            "tooltip_fg": "#212529",
            "scroll": "#6c757d",
            "scroll_hover": "#adb5bd",
            "selection_fg": "#ffffff",
            "status_problem": "#5c2b2b",
            "status_warning": "#5c4a1f",
            "status_new": "#1e3a5f",
            "status_archived": "#3a3f44",
            "status_bad": "#f1aeb5",
            "status_warn": "#ffda6a",
        }
        outline_light = "#f8f9fa"
        outline_dark = "#dee2e6"
        default_btn_bg = "#2b3035"
        default_btn_fg = "#dee2e6"
        default_btn_border = "#495057"
        default_btn_hover = "#343a40"
    else:
        base = {
            "window": "#f8f9fa",
            "surface": "#ffffff",
            "fg": "#212529",
            "muted": "#6c757d",
            "border": "#dee2e6",
            "input_border": "#ced4da",
            "input_bg": "#ffffff",
            "header": "#f8f9fa",
            "hover": "#e9ecef",
            "disabled_bg": "#e9ecef",
            "disabled_fg": "#6c757d",
            "tooltip_bg": "#212529",
            "tooltip_fg": "#ffffff",
            "scroll": "#ced4da",
            "scroll_hover": "#adb5bd",
            "selection_fg": "#ffffff",
            "status_problem": "#f8d0d0",
            "status_warning": "#fff1c9",
            "status_new": "#d9e8fb",
            "status_archived": "#e6e6e6",
            "status_bad": "#9b1c1c",
            "status_warn": "#8a5a00",
        }
        outline_light = "#6c757d"
        outline_dark = "#212529"
        default_btn_bg = "#ffffff"
        default_btn_fg = "#212529"
        default_btn_border = "#ced4da"
        default_btn_hover = "#e9ecef"

    tokens = {
        **base,
        **{f"c_{name}": value for name, value in colors.items()},
        **{f"c_{name}_hover": value for name, value in hover.items()},
        **{f"c_{name}_active": value for name, value in active.items()},
        **{f"c_{name}_on": _on_color(value) for name, value in colors.items()},
        "primary": accent,
        "primary_hover": hover["primary"],
        "primary_active": active["primary"],
        "primary_subtle": _mix(accent, base["surface"], 0.85),
        "selection_bg": accent,
        "outline_light": outline_light,
        "outline_dark": outline_dark,
        "btn_bg": default_btn_bg,
        "btn_fg": default_btn_fg,
        "btn_border": default_btn_border,
        "btn_hover": default_btn_hover,
        "focus": accent,
    }
    tokens.update(_indicator_paths(mode, tokens))
    return tokens


def _palette(tokens: dict[str, str]) -> QPalette:
    palette = QPalette()
    window = QColor(tokens["window"])
    surface = QColor(tokens["surface"])
    fg = QColor(tokens["fg"])
    muted = QColor(tokens["muted"])
    disabled = QColor(tokens["disabled_fg"])
    accent = QColor(tokens["primary"])
    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, fg)
    palette.setColor(QPalette.ColorRole.Base, surface)
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(tokens["header"]))
    palette.setColor(QPalette.ColorRole.Text, fg)
    palette.setColor(QPalette.ColorRole.Button, QColor(tokens["btn_bg"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(tokens["btn_fg"]))
    palette.setColor(QPalette.ColorRole.Highlight, accent)
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(tokens["selection_fg"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, muted)
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(tokens["tooltip_bg"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(tokens["tooltip_fg"]))
    palette.setColor(QPalette.ColorRole.Link, accent)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled)
    return palette


def _stylesheet(mode: str, tokens: dict[str, str]) -> str:
    text = _read_qss(f"{mode}.qss")
    for key, value in tokens.items():
        text = text.replace("{{" + key + "}}", value)
    leftover = [part for part in text.split("{{")[1:] if "}}" in part]
    if leftover:
        missing = leftover[0].split("}}", 1)[0]
        raise RuntimeError(f"unresolved theme token: {missing}")
    return text


def _read_qss(name: str) -> str:
    here = Path(__file__).resolve().parent / name
    if here.is_file():
        return here.read_text(encoding="utf-8")
    try:
        from importlib.resources import files

        return files(__package__).joinpath(name).read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError, OSError, TypeError) as exc:
        raise FileNotFoundError(f"theme stylesheet is missing: {name}") from exc


def _indicator_paths(mode: str, tokens: dict[str, str]) -> dict[str, str]:
    folder = Path(tempfile.gettempdir()) / "qt_bootstrap" / f"{mode}-{tokens['primary'][1:]}"
    folder.mkdir(parents=True, exist_ok=True)
    paths = {
        "check_off": folder / "check_off.png",
        "check_on": folder / "check_on.png",
        "check_off_disabled": folder / "check_off_disabled.png",
        "check_on_disabled": folder / "check_on_disabled.png",
        "radio_off": folder / "radio_off.png",
        "radio_on": folder / "radio_on.png",
        "radio_off_disabled": folder / "radio_off_disabled.png",
        "radio_on_disabled": folder / "radio_on_disabled.png",
        "arrow_down": folder / "arrow_down.png",
        "arrow_up": folder / "arrow_up.png",
    }
    _paint_check(paths["check_off"], tokens["input_bg"], tokens["input_border"], None)
    _paint_check(paths["check_on"], tokens["primary"], tokens["primary"], "#ffffff")
    _paint_check(paths["check_off_disabled"], tokens["disabled_bg"], tokens["border"], None)
    _paint_check(paths["check_on_disabled"], tokens["disabled_fg"], tokens["disabled_fg"], tokens["surface"])
    _paint_radio(paths["radio_off"], tokens["input_bg"], tokens["input_border"], None)
    _paint_radio(paths["radio_on"], tokens["input_bg"], tokens["primary"], tokens["primary"])
    _paint_radio(paths["radio_off_disabled"], tokens["disabled_bg"], tokens["border"], None)
    _paint_radio(paths["radio_on_disabled"], tokens["disabled_bg"], tokens["disabled_fg"], tokens["disabled_fg"])
    _paint_arrow(paths["arrow_down"], tokens["fg"], down=True)
    _paint_arrow(paths["arrow_up"], tokens["fg"], down=False)
    return {key: path.as_posix() for key, path in paths.items()}


def _paint_check(path: Path, fill: str, border: str, mark: str | None) -> None:
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(fill))
    painter.setPen(QPen(QColor(border), 1))
    painter.drawRoundedRect(QRectF(0.5, 0.5, 15, 15), 3, 3)
    if mark:
        painter.setPen(QPen(QColor(mark), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawLine(4, 8, 7, 11)
        painter.drawLine(7, 11, 12, 5)
    painter.end()
    pixmap.save(str(path), "PNG")


def _paint_radio(path: Path, fill: str, border: str, dot: str | None) -> None:
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(fill))
    painter.setPen(QPen(QColor(border), 1))
    painter.drawEllipse(QRectF(0.5, 0.5, 15, 15))
    if dot:
        painter.setBrush(QColor(dot))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(4.5, 4.5, 7, 7))
    painter.end()
    pixmap.save(str(path), "PNG")


def _paint_arrow(path: Path, color: str, down: bool) -> None:
    pixmap = QPixmap(10, 6)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.PenStyle.NoPen)
    shape = QPainterPath()
    if down:
        shape.moveTo(0, 0)
        shape.lineTo(10, 0)
        shape.lineTo(5, 6)
    else:
        shape.moveTo(0, 6)
        shape.lineTo(10, 6)
        shape.lineTo(5, 0)
    shape.closeSubpath()
    painter.drawPath(shape)
    painter.end()
    pixmap.save(str(path), "PNG")
