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
from tvapp.icon import application_icon, icon_dock_png, icon_icns, icon_png
from tvapp.macos import (
    APP_NAME,
    ensure_macos_launcher,
    macos_bundle_name,
    name_macos_application,
    set_macos_dock_icon,
)
from tvapp.manual import about_text, manual_text
from tvutil.cli import command_help, help_text
from tests.test_collection import _write_sample
from tvutil.collection import archive_item, open_collection, set_media_archive


def _wait_for_job(window, app, timeout: float = 5.0) -> None:
    import time

    deadline = time.time() + timeout
    while window._job is not None and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    if window._job is not None:
        raise AssertionError("job did not finish")


class StartFolderTests(unittest.TestCase):
    def test_command_line_wins_over_media_root(self) -> None:
        with patch.dict(os.environ, {"MEDIA_ROOT": "/tmp/from-env"}):
            self.assertEqual(start_folder(["/tmp/from-arg"]), Path("/tmp/from-arg"))

    def test_media_root_is_used_when_no_folder_is_passed(self) -> None:
        with patch.dict(os.environ, {"MEDIA_ROOT": "/tmp/pyfree-media"}):
            self.assertEqual(start_folder([]), Path("/tmp/pyfree-media"))

    def test_missing_media_root_leaves_the_last_collection(self) -> None:
        env = {key: value for key, value in os.environ.items() if key != "MEDIA_ROOT"}
        with patch.dict(os.environ, env, clear=True):
            self.assertIsNone(start_folder([]))


class ManualTests(unittest.TestCase):
    def test_manual_lists_the_same_commands_as_tv_help(self) -> None:
        text = manual_text()
        self.assertIn("You can manage your media.yaml contents here.", text)
        self.assertIn("right before you upload", text)
        self.assertIn(
            "You can also run long-running processes using the tv command with a parameter as follows:",
            text,
        )
        self.assertIn("typing tv help", text)
        self.assertIn("clicking Help", text)
        commands = command_help()
        self.assertTrue(text.endswith(commands))
        for name in ("new", "check", "init", "meta", "kaltura", "kaltura-upload", "replace", "segment", "captions", "describe", "all", "qa", "help"):
            self.assertIn(name, commands)
        self.assertIn("positional arguments:", help_text())
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x1b", commands)

    def test_help_html_keeps_tv_help_colors(self) -> None:
        from tvapp.manual import manual_html

        page = manual_html()
        self.assertNotIn("\x1b", page)
        self.assertIn("positional arguments:", page)
        self.assertIn("font-weight:700", page)
        self.assertIn("color:", page)
        self.assertIn("check", page)

    def test_manual_stays_plain_when_python_colors_help(self) -> None:
        with patch.dict(os.environ, {"PYTHON_COLORS": "1"}):
            text = manual_text()
            commands = command_help()
        self.assertNotIn("\x1b", text)
        self.assertNotIn("[1;32m", text)
        self.assertIn("positional arguments:", commands)
        self.assertIn("check", commands)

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
        self.assertEqual(window._help.text.toPlainText().rstrip(), manual_text().rstrip())
        self.assertIn("color:", window._help.text.toHtml())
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

    def test_macos_launcher_bundle_is_named_tsugi_media(self) -> None:
        if os.uname().sysname != "Darwin":
            self.skipTest("macOS launcher bundle")
        with tempfile.TemporaryDirectory() as tmp:
            executable = ensure_macos_launcher(Path(tmp))
            self.assertIsNotNone(executable)
            assert executable is not None
            self.assertTrue(executable.is_file())
            plist = executable.parents[1] / "Info.plist"
            text = plist.read_text(encoding="utf-8")
            self.assertIn("<string>Tsugi Media</string>", text)
            self.assertIn("<string>org.tsugi.media</string>", text)
            self.assertTrue((executable.parents[1] / "Resources" / "tsugi-media.icns").is_file())

    def test_application_icon_is_the_tsugi_mark(self) -> None:
        from PySide6.QtWidgets import QApplication

        self.assertTrue(icon_png().is_file())
        self.assertTrue(icon_dock_png().is_file())
        self.assertTrue(icon_icns().is_file())
        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        icon = application_icon()
        self.assertFalse(icon.isNull())
        self.assertFalse(icon.pixmap(64, 64).isNull())
        from PySide6.QtGui import QImage

        dock = QImage(str(icon_dock_png()))
        self.assertEqual((dock.width(), dock.height()), (1024, 1024))
        self.assertEqual(dock.pixelColor(0, 0).alpha(), 0)
        self.assertGreater(dock.pixelColor(512, 512).alpha(), 0)
        if os.uname().sysname == "Darwin":
            self.assertTrue(set_macos_dock_icon(str(icon_dock_png())))


class StatusColorTests(unittest.TestCase):
    def test_status_column_tints_values_that_are_not_ok(self) -> None:
        from PySide6.QtWidgets import QApplication, QTreeWidgetItem

        from tvapp.qt_bootstrap import apply_theme, theme_colors
        from tvapp.window import _paint_file
        from tvutil.collection import MediaItem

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
            collection = open_collection(folder)
            set_media_archive(collection, str(archive))
            archive.mkdir()
            archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("week/intro.m4v")
            with patch("tvapp.window.QFileDialog.getOpenFileName", return_value=(str(incoming), "")), patch.object(
                window, "_choose_replace_name", return_value="week/lecture.mov"
            ) as choose:
                window.replace_selected()
            choose.assert_called_once_with(
                "lecture.mov",
                "intro.m4v",
                "week/intro.mov",
                "week/lecture.mov",
                adding=True,
                replacing=False,
            )
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Adding week/intro.m4v…")
            _wait_for_job(window, app)
            self.assertIsNone(window._progress)
            self.assertEqual((folder / "week" / "lecture.mov").read_bytes(), b"replacement mov")
            saved = open_collection(folder)
            self.assertIn("week/lecture.mov", saved.folder.entries)
            self.assertEqual(saved.folder.entries["week/lecture.mov"]["title"], "Intro")
            self.assertEqual(saved.folder.entries["week/lecture.mov"]["size"], len(b"replacement mov"))
            self.assertEqual(saved.folder.entries["week/lecture.mov"]["added_at"], date.today().isoformat())
            window.close()

    def test_missing_file_shows_add_video_and_keeps_the_entry(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            incoming = Path(tmp) / "lecture.mov"
            _write_sample(folder)
            incoming.write_bytes(b"found the file")
            window = MainWindow()
            window.show()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("missing.m4v")
            app.processEvents()
            self.assertEqual(window.editor._replace_button.text(), "Add Video…")
            self.assertFalse(window.editor._replace_button.isHidden())
            self.assertEqual(window.act_replace.text(), "Add Video…")
            self.assertTrue(window.act_replace.isEnabled())
            with patch("tvapp.window.QFileDialog.getOpenFileName", return_value=(str(incoming), "")), patch.object(
                window, "_choose_replace_name", return_value="missing.mov"
            ) as choose:
                window.editor._replace_button.click()
            choose.assert_called_once_with(
                "lecture.mov",
                "missing.m4v",
                "missing.mov",
                "lecture.mov",
                adding=True,
                replacing=False,
            )
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Adding missing.m4v…")
            _wait_for_job(window, app)
            self.assertIsNone(window._progress)
            self.assertEqual((folder / "missing.mov").read_bytes(), b"found the file")
            saved = open_collection(folder)
            self.assertEqual(saved.folder.entries["missing.mov"]["title"], "Gone")
            self.assertEqual(saved.folder.entries["missing.mov"]["logical_key"], "missing")
            self.assertEqual(saved.folder.entries["missing.mov"]["size"], len(b"found the file"))
            window.close()

    def test_video_actions_follow_the_file_and_the_archive_folder(self) -> None:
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
            folder.mkdir()
            _write_sample(folder)
            window = MainWindow()
            window.show()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("week/intro.m4v")
            app.processEvents()
            self.assertEqual(window.editor._replace_button.text(), "Replace Video…")
            self.assertFalse(window.editor._replace_button.isHidden())
            self.assertTrue(window.act_replace.isEnabled())
            self.assertTrue(window.editor._archive_button.isHidden())
            self.assertFalse(window.act_archive.isVisible())
            self.assertFalse(window.act_unarchive.isVisible())
            window._select_rel("missing.m4v")
            app.processEvents()
            self.assertEqual(window.editor._replace_button.text(), "Add Video…")
            self.assertFalse(window.editor._replace_button.isHidden())
            self.assertTrue(window.act_replace.isEnabled())
            collection = open_collection(folder)
            set_media_archive(collection, str(archive))
            window.collection.archive_value = str(archive)
            window._select_rel("missing.m4v")
            window._select_rel("week/intro.m4v")
            app.processEvents()
            self.assertTrue(window.editor._archive_button.isHidden())
            self.assertFalse(window.act_archive.isVisible())
            archive.mkdir()
            window._select_rel("missing.m4v")
            window._select_rel("week/intro.m4v")
            app.processEvents()
            self.assertFalse(window.editor._archive_button.isHidden())
            self.assertTrue(window.act_archive.isVisible())
            self.assertTrue(window.act_archive.isEnabled())
            archive_item(window.collection, "week/intro.m4v", when=date(2026, 12, 19))
            window.reload_table(select=["week/intro.m4v"], reveal=False)
            window._select_rel("week/intro.m4v")
            app.processEvents()
            self.assertEqual(window.editor._replace_button.text(), "Add Video…")
            self.assertFalse(window.editor._replace_button.isHidden())
            self.assertFalse(window.editor._unarchive_button.isHidden())
            self.assertTrue(window.act_unarchive.isVisible())
            self.assertTrue(window.act_unarchive.isEnabled())
            window.close()

    def test_replace_swaps_a_live_video(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            incoming = Path(tmp) / "intro.mov"
            _write_sample(folder)
            incoming.write_bytes(b"replacement mov")
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("week/intro.m4v")
            with patch("tvapp.window.QFileDialog.getOpenFileName", return_value=(str(incoming), "")), patch.object(
                window, "_ask", return_value=True
            ):
                window.replace_selected()
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Replacing week/intro.m4v…")
            _wait_for_job(window, app)
            self.assertIsNone(window._progress)
            self.assertEqual((folder / "week" / "intro.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            saved = open_collection(folder)
            self.assertEqual(saved.folder.entries["week/intro.mov"]["title"], "Intro")
            window.close()

    def test_archive_and_unarchive_show_progress(self) -> None:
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
            folder.mkdir()
            archive.mkdir()
            _write_sample(folder)
            (folder / "media.env").write_text(f'export MEDIA_ARCHIVE="{archive}"\n', encoding="utf-8")
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("week/intro.m4v")
            with patch.object(window, "_ask", return_value=True):
                window.archive_selected()
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Archiving week/intro.m4v…")
            _wait_for_job(window, app)
            self.assertIsNone(window._progress)
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            window._select_rel("week/intro.m4v")
            with patch.object(window, "_ask", return_value=True):
                window.unarchive_selected()
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Unarchiving week/intro.m4v…")
            _wait_for_job(window, app)
            self.assertIsNone(window._progress)
            self.assertTrue((folder / "week" / "intro.m4v").is_file())
            window.close()


class MetadataSaveTests(unittest.TestCase):
    def test_refresh_metadata_enables_save(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("week/intro.m4v")
            self.assertFalse(window.act_save.isEnabled())
            window.refresh_selected_metadata()
            _wait_for_job(window, app)
            app.processEvents()
            self.assertTrue(window.act_save.isEnabled())
            self.assertEqual(open_collection(folder).folder.entries["week/intro.m4v"]["sha256"], "abc")
            window.save()
            self.assertFalse(window.act_save.isEnabled())
            self.assertNotEqual(open_collection(folder).folder.entries["week/intro.m4v"]["sha256"], "abc")
            window.close()

    def test_editing_a_title_updates_the_tree_without_reprobing(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("week/intro.m4v")
            with patch("tvutil.catalog.video_problem") as probe:
                window.editor._entry_edits["title"].setText("Renamed")
                app.processEvents()
                probe.assert_not_called()
            self.assertTrue(window.act_save.isEnabled())
            titles: list[str] = []

            def walk(item) -> None:
                if item.data(0, Qt.ItemDataRole.UserRole) == "week/intro.m4v":
                    titles.append(item.text(2))
                for index in range(item.childCount()):
                    walk(item.child(index))

            for index in range(window.tree.topLevelItemCount()):
                walk(window.tree.topLevelItem(index))
            self.assertEqual(titles, ["Renamed"])
            window.save()
            self.assertEqual(
                open_collection(folder).folder.entries["week/intro.m4v"]["title"],
                "Renamed",
            )
            window.close()

    def test_empty_added_at_accepts_typing(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("week/intro.m4v")
            added = window.editor._entry_edits["added_at"]
            created = window.editor._entry_edits["container_creation"]
            youtube = window.editor._entry_edits["youtube_id"]
            self.assertEqual(added.text(), "")
            self.assertFalse(added.isReadOnly())
            self.assertFalse(created.isReadOnly())
            self.assertFalse(youtube.isReadOnly())
            added.setText("2026-12-01")
            youtube.setText("abc123")
            app.processEvents()
            self.assertTrue(window.act_save.isEnabled())
            window.save()
            saved = open_collection(folder).folder.entries["week/intro.m4v"]
            self.assertEqual(saved["added_at"], "2026-12-01")
            self.assertEqual(saved["youtube_id"], "abc123")
            window.close()


class OpenProgressTests(unittest.TestCase):
    def test_open_shows_loading_then_the_inventory(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            window = MainWindow()
            window.open_path(folder, remember=False)
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Loading…")
            self.assertEqual(window.statusBar().currentMessage(), "Loading…")
            _wait_for_job(window, app)
            self.assertIsNone(window._job)
            self.assertIsNone(window._progress)
            self.assertIsNotNone(window.collection)
            self.assertEqual(window.collection.path, folder.resolve())
            self.assertTrue(any(row.rel == "week/intro.m4v" for row in window.rows))
            self.assertEqual(window.statusBar().currentMessage(), f"Opened {folder.resolve()}")
            window.close()


class RefreshProgressTests(unittest.TestCase):
    def test_refresh_shows_refreshing_then_the_inventory(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window.refresh()
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Refreshing…")
            self.assertEqual(window.statusBar().currentMessage(), "Refreshing…")
            _wait_for_job(window, app)
            self.assertIsNone(window._job)
            self.assertIsNone(window._progress)
            self.assertTrue(any(row.rel == "week/intro.m4v" for row in window.rows))
            self.assertEqual(window.statusBar().currentMessage(), "Refreshed from disk")
            window.close()

    def test_revert_and_add_to_manifest_show_progress(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow
        from tvutil.collection import set_entry_field

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            (folder / "new-clip.m4v").write_bytes(b"new")
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("new-clip.m4v")
            window.add_selected()
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Adding to manifest…")
            _wait_for_job(window, app)
            self.assertIn("new-clip.m4v", window.collection.folder.entries)
            set_entry_field(window.collection, "week/intro.m4v", "title", "Changed")
            window._update_chrome()
            with patch.object(window, "_ask", return_value=True):
                window.revert()
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Reverting…")
            _wait_for_job(window, app)
            self.assertEqual(window.collection.folder.entries["week/intro.m4v"]["title"], "Intro")
            window.close()


class ValidateProgressTests(unittest.TestCase):
    def test_validate_shows_started_then_the_result(self) -> None:
        from PySide6.QtWidgets import QApplication, QMessageBox

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            with patch.object(QMessageBox, "information") as info, patch.object(QMessageBox, "warning") as warning:
                window.validate()
                self.assertIsNotNone(window._progress)
                self.assertEqual(window._progress.labelText(), "Checking…")
                self.assertEqual(window.statusBar().currentMessage(), "Checking…")
                self.assertEqual(window.act_validate.text(), "Check")
                _wait_for_job(window, app)
                self.assertIsNone(window._job)
                self.assertIsNone(window._progress)
                self.assertTrue(info.called or warning.called)
                shown = (info.call_args or warning.call_args)[0][2]
                self.assertIn("validated as video", shown)
            window.close()


class FolderFileActionTests(unittest.TestCase):
    def test_collection_can_add_a_folder_and_delete_needs_i_am_sure(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import ROLE_REL, MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            incoming = Path(tmp) / "clip.mov"
            _write_sample(folder)
            incoming.write_bytes(b"clip")
            window = MainWindow()
            window.show()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window.tree.setCurrentItem(window.tree.topLevelItem(0))
            app.processEvents()
            self.assertTrue(window.act_add_folder.isEnabled())
            self.assertTrue(window.act_add_file.isEnabled())
            self.assertFalse(window.editor._add_folder_button.isHidden())
            with patch("tvapp.window.QInputDialog.getText", return_value=("week2", True)):
                window.editor._add_folder_button.click()
            self.assertIsNotNone(window._progress)
            self.assertEqual(window._progress.labelText(), "Scanning…")
            _wait_for_job(window, app)
            self.assertTrue((folder / "week2").is_dir())
            found = []

            def walk(item) -> None:
                if item.data(0, ROLE_REL) == "week2":
                    found.append(item.data(0, ROLE_REL))
                for index in range(item.childCount()):
                    walk(item.child(index))

            walk(window.tree.topLevelItem(0))
            self.assertEqual(found, ["week2"])
            window._select_tree_path("week2")
            app.processEvents()
            self.assertTrue(window.act_add_file.isEnabled())
            self.assertTrue(window.act_delete_folder.isEnabled())
            with patch("tvapp.window.QFileDialog.getOpenFileName", return_value=(str(incoming), "")), patch.object(
                window, "_ask", return_value=True
            ):
                window.add_file_selected()
            _wait_for_job(window, app)
            self.assertEqual((folder / "week2" / "clip.mov").read_bytes(), b"clip")
            window._select_rel("week/intro.m4v")
            with patch("tvapp.window.QInputDialog.getText", return_value=("nope", True)):
                window.delete_file_selected()
            self.assertTrue((folder / "week" / "intro.m4v").is_file())
            with patch("tvapp.window.QInputDialog.getText", return_value=("I am sure", True)):
                window.delete_file_selected()
            _wait_for_job(window, app)
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            self.assertNotIn("week/intro.m4v", open_collection(folder).folder.entries)
            window.close()

    def test_new_collection_opens_the_created_folder(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "pyfree-media"
            window = MainWindow()
            window.show()
            window.create_collection_at(folder)
            _wait_for_job(window, app)
            self.assertIsNotNone(window.collection)
            self.assertEqual(window.collection.path, folder.resolve())
            self.assertTrue((folder / "media.env").is_file())
            self.assertTrue((folder / "media.yaml").is_file())
            self.assertEqual(window.statusBar().currentMessage(), f"Opened {folder.resolve()}")
            window.close()

    def test_generate_captions_asks_before_overwriting_kaltura(self) -> None:
        from PySide6.QtWidgets import QApplication

        from tvapp.qt_bootstrap import apply_theme
        from tvapp.window import MainWindow

        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        apply_theme(app)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "week").mkdir()
            (folder / "week" / "intro.m4v").write_bytes(b"not a video")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  week/intro.m4v:\n"
                "    title: Intro\n"
                "    size: 11\n"
                "    duration: 12\n"
                "    caption_by: kaltura\n"
                "    caption_media_size: 11\n",
                encoding="utf-8",
            )
            captions = folder / "captions" / "week"
            captions.mkdir(parents=True)
            (captions / "intro.vtt").write_text(
                "WEBVTT\n\n00:00:00.000 --> 00:00:10.000\nHello from Kaltura\n",
                encoding="utf-8",
            )
            (captions / "intro.srt").write_text(
                "1\n00:00:00,000 --> 00:00:10,000\nHello from Kaltura\n",
                encoding="utf-8",
            )
            (captions / "intro.txt").write_text("Hello from Kaltura\n", encoding="utf-8")
            window = MainWindow()
            window.open_path(folder, remember=False)
            _wait_for_job(window, app)
            window._select_rel("week/intro.m4v")
            asked: list[str] = []

            def refuse(_title: str, text: str) -> bool:
                asked.append(text)
                return False

            with patch.object(window, "_ask", side_effect=refuse):
                window.make_selected_captions()
            self.assertEqual(len(asked), 1)
            self.assertIn("currently come from Kaltura", asked[0])
            self.assertIn("appear to belong to this recording", asked[0])
            self.assertIn("overwrite captions/", asked[0])
            window.close()
