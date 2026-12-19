"""Bootstrap 5-inspired theme for PySide6 Qt Widgets applications."""

from .theme import (
    COLORS,
    MODES,
    SIZES,
    VARIANTS,
    apply_theme,
    current_mode,
    refresh_style,
    set_control_size,
    set_variant,
    theme_colors,
)

__all__ = [
    "COLORS",
    "MODES",
    "SIZES",
    "VARIANTS",
    "apply_theme",
    "current_mode",
    "refresh_style",
    "set_control_size",
    "set_variant",
    "theme_colors",
]

__version__ = "0.1.0"
