"""Desktop app startup folder selection and Help manual."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tvapp.app import start_folder
from tvapp.macos import APP_NAME, macos_bundle_name, name_macos_application
from tvapp.manual import about_text, manual_text
from tvutil.cli import command_help, help_text


class StartFolderTests(unittest.TestCase):
    def test_command_line_wins_over_media_root(self) -> None:
        with patch.dict(os.environ, {"MEDIA_ROOT": "/tmp/from-env"}):
            self.assertEqual(start_folder(["/tmp/from-arg"]), Path("/tmp/from-arg"))

    def test_media_root_is_used_when_no_folder_is_passed(self) -> None:
        with patch.dict(os.environ, {"MEDIA_ROOT": "/tmp/pyfree-media"}):
            self.assertEqual(start_folder([]), Path("/tmp/pyfree-media"))

    def test_missing_media_root_leaves_the_last_repository(self) -> None:
        env = {key: value for key, value in os.environ.items() if key != "MEDIA_ROOT"}
        with patch.dict(os.environ, env, clear=True):
            self.assertIsNone(start_folder([]))


class ManualTests(unittest.TestCase):
    def test_manual_lists_the_same_commands_as_tv_help(self) -> None:
        text = manual_text()
        self.assertIn("You can manage your media.yaml contents here.", text)
        self.assertIn(
            "You can also run long-running processes using the tv command with a parameter as follows:",
            text,
        )
        self.assertIn("typing tv help", text)
        self.assertIn("clicking Help", text)
        commands = command_help()
        self.assertTrue(text.endswith(commands))
        for name in ("check", "init", "meta", "captions", "describe", "all", "qa", "help"):
            self.assertIn(name, commands)
        self.assertIn("positional arguments:", help_text())

    def test_help_button_opens_the_manual(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        window = MainWindow()
        window.show_help()
        self.assertIsNotNone(window._help)
        self.assertTrue(window._help.isVisible())
        self.assertEqual(window._help.text.toPlainText(), manual_text())
        window._help.close()
        window.close()

    def test_about_names_the_tsugi_video_management_tool(self) -> None:
        text = about_text()
        self.assertIn("TV, the Tsugi Video Management Tool.", text)
        self.assertIn("manage your media folder and your media.yaml", text)
        self.assertIn("upload the folder to Tsugi Video for encoding and streaming", text)

    def test_macos_menu_name_can_be_tsugi_media(self) -> None:
        if os.uname().sysname != "Darwin":
            self.skipTest("macOS application menu")
        self.assertTrue(name_macos_application(APP_NAME))
        self.assertEqual(macos_bundle_name(), "Tsugi Media")
