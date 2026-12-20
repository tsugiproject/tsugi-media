"""Desktop app startup folder selection and Help manual."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tvapp.app import start_folder
from tvapp.macos import APP_NAME, macos_bundle_name, name_macos_application
from tvapp.manual import about_text, manual_text
from tvutil.cli import command_help, help_text
from tests.test_repository import _write_sample
from tvutil.repository import archive_item, open_repository, set_media_archive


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


class StatusColorTests(unittest.TestCase):
    def test_status_column_tints_values_that_are_not_ok(self) -> None:
        from PySide6.QtWidgets import QApplication, QTreeWidgetItem

        from tvapp.qt_bootstrap import apply_theme, theme_colors
        from tvapp.window import _paint_file
        from tvutil.repository import MediaItem

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        ok = MediaItem(
            rel="clip.m4v",
            in_manifest=True,
            video_exists=True,
            logical_key="clip",
            title="Clip",
            duration_text="0:01",
            caption_status="present",
            video_status="present",
            manifest_status="yes",
            status="ok",
        )
        warn = MediaItem(
            rel="clip.m4v",
            in_manifest=True,
            video_exists=True,
            logical_key="clip",
            title="Clip",
            duration_text="0:01",
            caption_status="missing",
            video_status="present",
            manifest_status="yes",
            status="no captions",
            warning=True,
        )
        ok_item = QTreeWidgetItem()
        warn_item = QTreeWidgetItem()
        _paint_file(ok_item, ok)
        _paint_file(warn_item, warn)
        self.assertNotEqual(warn_item.foreground(7).color().name(), ok_item.foreground(7).color().name())
        self.assertEqual(warn_item.foreground(7).color().name(), theme_colors()["status_warn"].lower())


class InventoryColumnTests(unittest.TestCase):
    def test_name_key_and_title_start_wider_without_fitting_every_value(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import COLUMN_WIDTHS, COLUMNS, TREE_INDENT, MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        window = MainWindow()
        widths = {name: window.tree.columnWidth(index) for index, name in enumerate(COLUMNS)}
        indent = window.tree.indentation()
        window.close()
        self.assertEqual(indent, TREE_INDENT)
        self.assertLess(indent, 20)
        self.assertEqual(widths["Name"], COLUMN_WIDTHS[0])
        self.assertEqual(widths["Key"], COLUMN_WIDTHS[1])
        self.assertEqual(widths["Title"], COLUMN_WIDTHS[2])
        self.assertGreater(widths["Name"], widths["Key"])
        self.assertEqual(widths["Title"], widths["Key"])
        self.assertGreater(widths["Name"], widths["Duration"])
        self.assertGreater(widths["Key"], widths["Video"])
        self.assertGreater(widths["Title"], widths["Captions"])

    def test_window_opens_with_a_fifty_fifty_split(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        window = MainWindow()
        window.resize(1200, 760)
        sizes = window._splitter_sizes()
        window.close()
        self.assertEqual(sizes, [600, 600])


class ReplaceNameTests(unittest.TestCase):
    def test_replace_asks_when_the_incoming_name_differs(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            incoming = Path(tmp) / "lecture.mov"
            folder.mkdir()
            _write_sample(folder)
            incoming.write_bytes(b"replacement mov")
            repo = open_repository(folder)
            set_media_archive(repo, str(archive))
            archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            window = MainWindow()
            window.open_path(folder, remember=False)
            window._select_rel("week/intro.m4v")
            with patch("tvapp.window.QFileDialog.getOpenFileName", return_value=(str(incoming), "")), patch.object(
                window, "_choose_replace_name", return_value="week/lecture.mov"
            ) as choose:
                window.replace_selected()
            choose.assert_called_once_with("lecture.mov", "intro.m4v", "week/intro.mov", "week/lecture.mov")
            self.assertEqual((folder / "week" / "lecture.mov").read_bytes(), b"replacement mov")
            saved = open_repository(folder)
            self.assertIn("week/lecture.mov", saved.folder.entries)
            self.assertEqual(saved.folder.entries["week/lecture.mov"]["title"], "Intro")
            window.close()
