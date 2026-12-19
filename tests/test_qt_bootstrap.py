"""Tests for the qt_bootstrap theme package."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tvapp.qt_bootstrap import (  # noqa: E402
    COLORS,
    apply_theme,
    current_mode,
    set_control_size,
    set_variant,
    theme_colors,
)
from tvapp.qt_bootstrap.theme import _read_qss, _stylesheet, _tokens  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _app()

    def test_qss_files_are_present(self) -> None:
        light = _read_qss("light.qss")
        dark = _read_qss("dark.qss")
        self.assertIn("QPushButton", light)
        self.assertIn("QTableView", dark)
        self.assertIn("{{primary}}", light)

    def test_tokens_cover_placeholders(self) -> None:
        for mode in ("light", "dark"):
            sheet = _stylesheet(mode, _tokens(mode, COLORS["primary"]))
            self.assertNotIn("{{", sheet)
            self.assertIn(COLORS["primary"], sheet)
            self.assertIn("QHeaderView::section", sheet)

    def test_apply_light_and_dark(self) -> None:
        apply_theme(self.app, mode="light")
        self.assertEqual(current_mode(), "light")
        self.assertIn("QPushButton", self.app.styleSheet())
        apply_theme(self.app, mode="dark")
        self.assertEqual(current_mode(), "dark")
        self.assertEqual(theme_colors()["window"], "#212529")

    def test_custom_accent(self) -> None:
        apply_theme(self.app, mode="light", accent="#6610f2")
        self.assertEqual(theme_colors()["primary"], "#6610f2")
        self.assertIn("#6610f2", self.app.styleSheet())

    def test_variant_and_size_properties(self) -> None:
        apply_theme(self.app, mode="light")
        button = QPushButton("Save")
        set_variant(button, "primary")
        set_control_size(button, "lg")
        self.assertEqual(button.property("variant"), "primary")
        self.assertEqual(button.property("controlSize"), "lg")
        set_variant(button, "outline-danger")
        self.assertEqual(button.property("variant"), "outline-danger")
        with self.assertRaises(ValueError):
            set_variant(button, "neon")

    def test_invalid_mode(self) -> None:
        with self.assertRaises(ValueError):
            apply_theme(self.app, mode="sepia")


if __name__ == "__main__":
    unittest.main()
