"""Main window: collection list, media tree, and details editor."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSplitter,
    QStatusBar,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tvutil.collection import (
    ArchiveError,
    CaptionError,
    DescribeError,
    ManifestConflict,
    ManifestInvalid,
    MediaItem,
    Collection,
    CollectionError,
    accept_replacements,
    add_discovered,
    add_folder,
    add_video_file,
    archive_item,
    delete_folder,
    delete_video,
    folders_in,
    archive_ready,
    archive_root,
    bootstrap_collection,
    unarchive_item,
    check_report,
    discovered_files,
    inventory,
    is_dirty,
    human_caption_check,
    make_captions,
    missing_files,
    open_collection,
    refresh_metadata,
    reload_collection,
    replace_archived,
    replacement_destinations,
    save_collection,
    validate_save,
    video_path,
    caption_path,
)
from tvapp.qt_bootstrap import theme_colors
from tvapp.editor import DetailsEditor
from tvapp.manual import ABOUT_TITLE, ManualDialog, about_text
from tvapp.preview_server import PreviewServer
from tvutil.preview import preview_url
from tvutil.catalog import title_clock
from tvutil.describe import caption_hash_stale, drafts_broken, drafts_complete

COLUMNS = ("Name", "Key", "Title", "Duration", "Video", "Captions", "In manifest", "Status")
# Modest starting widths. Long names and titles stay elided until the column is dragged.
COLUMN_WIDTHS = (200, 160, 160, 80, 72, 90, 96, 120)
TREE_INDENT = 12
RECENT_LIMIT = 8
ROLE_REL = Qt.UserRole
ROLE_KIND = Qt.UserRole + 1
KIND_COLLECTION = "collection"
KIND_FOLDER = "folder"
KIND_FILE = "file"
COLLECTION_REL = "."

CLEAR_BRUSH = QBrush()


def _status_color(name: str) -> QColor:
    return QColor(theme_colors()[name])


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = QSettings("Tsugi", "TsugiMedia")
        self.collection: Collection | None = None
        self.rows: list[MediaItem] = []
        self._job: _Job | None = None
        self._progress: QProgressDialog | None = None
        self._validate_result: tuple[list[str], list[str], list[str]] | None = None
        self._open_result: tuple[Collection, list[MediaItem], bool] | None = None
        self._opening = False
        self._job_select: list[str] | None = None
        self._job_fail_title: str | None = None
        self._job_rows: list[MediaItem] | None = None
        self._job_collection: Collection | None = None
        self._help: ManualDialog | None = None
        self._preview = PreviewServer()
        self._filling = False
        self._expanded: set[str] = set()
        self._expansion_known = False

        self.setWindowTitle("Tsugi Media")
        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_body()
        self._restore_geometry()
        self._refresh_recent_menu()
        self._update_chrome()

    def _build_actions(self) -> None:
        self.act_new = QAction("New Collection…", self)
        self.act_new.setShortcut("Ctrl+N")
        self.act_new.setToolTip("Create a collection folder with media.env and media.yaml")
        self.act_new.triggered.connect(self.new_collection)

        self.act_open = QAction("Open Collection…", self)
        self.act_open.setShortcut("Ctrl+O")
        self.act_open.triggered.connect(self.choose_collection)

        self.act_save = QAction("Save", self)
        self.act_save.setShortcut("Ctrl+S")
        self.act_save.setToolTip("Save unsaved changes to media.yaml")
        self.act_save.triggered.connect(self.save)

        self.act_revert = QAction("Revert", self)
        self.act_revert.triggered.connect(self.revert)

        self.act_refresh = QAction("Refresh", self)
        self.act_refresh.setShortcut("Ctrl+R")
        self.act_refresh.triggered.connect(self.refresh)

        self.act_validate = QAction("Check", self)
        self.act_validate.triggered.connect(self.validate)

        self.act_add = QAction("Add to Manifest", self)
        self.act_add.triggered.connect(self.add_selected)

        self.act_add_all = QAction("Add All Discovered", self)
        self.act_add_all.triggered.connect(self.add_all_discovered)

        self.act_add_folder = QAction("Add Folder…", self)
        self.act_add_folder.triggered.connect(self.add_folder_selected)

        self.act_add_file = QAction("Add File…", self)
        self.act_add_file.triggered.connect(self.add_file_selected)

        self.act_delete_folder = QAction("Delete Folder…", self)
        self.act_delete_folder.triggered.connect(self.delete_folder_selected)

        self.act_delete_file = QAction("Delete File…", self)
        self.act_delete_file.triggered.connect(self.delete_file_selected)

        self.act_archive = QAction("Archive Video…", self)
        self.act_archive.triggered.connect(self.archive_selected)

        self.act_unarchive = QAction("Unarchive Video…", self)
        self.act_unarchive.triggered.connect(self.unarchive_selected)

        self.act_replace = QAction("Replace Video…", self)
        self.act_replace.triggered.connect(self.replace_selected)

        self.act_metadata = QAction("Refresh Metadata", self)
        self.act_metadata.triggered.connect(self.refresh_selected_metadata)

        self.act_make_captions = QAction("Generate Captions", self)
        self.act_make_captions.triggered.connect(self.make_selected_captions)

        self.act_preview = QAction("Preview", self)
        self.act_preview.setToolTip("Open a browser preview of this video and its caption sources")
        self.act_preview.triggered.connect(self.preview_video)

        self.act_play = QAction("Play Video", self)
        self.act_play.triggered.connect(self.play_video)

        self.act_caption = QAction("Open Caption", self)
        self.act_caption.triggered.connect(self.open_caption)

        self.act_reveal = QAction("Reveal in Finder", self)
        self.act_reveal.triggered.connect(self.reveal)

        self.act_copy_key = QAction("Copy Logical Key", self)
        self.act_copy_key.triggered.connect(self.copy_key)

        self.act_copy_file = QAction("Copy Filename", self)
        self.act_copy_file.triggered.connect(self.copy_filename)

        self.act_expand = QAction("Expand All", self)
        self.act_expand.triggered.connect(self.expand_all)

        self.act_collapse = QAction("Collapse All", self)
        self.act_collapse.triggered.connect(self.collapse_all)

        self.act_quit = QAction("Quit", self)
        self.act_quit.setShortcut("Ctrl+Q")
        self.act_quit.triggered.connect(self.close)

        self.act_help = QAction("Help", self)
        self.act_help.setShortcut("F1")
        self.act_help.setToolTip("Show the media management manual and tv commands")
        self.act_help.triggered.connect(self.show_help)

        self.act_about = QAction("About Tsugi Media", self)
        self.act_about.setMenuRole(QAction.MenuRole.AboutRole)
        self.act_about.triggered.connect(self.show_about)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(self.act_new)
        file_menu.addAction(self.act_open)
        self.recent_menu = file_menu.addMenu("Open Recent")
        file_menu.addSeparator()
        file_menu.addAction(self.act_save)
        file_menu.addAction(self.act_revert)
        file_menu.addSeparator()
        file_menu.addAction(self.act_quit)

        media_menu = self.menuBar().addMenu("Media")
        media_menu.addAction(self.act_refresh)
        media_menu.addAction(self.act_validate)
        media_menu.addSeparator()
        media_menu.addAction(self.act_add)
        media_menu.addAction(self.act_add_all)
        media_menu.addAction(self.act_add_folder)
        media_menu.addAction(self.act_add_file)
        media_menu.addAction(self.act_delete_folder)
        media_menu.addAction(self.act_delete_file)
        media_menu.addAction(self.act_unarchive)
        media_menu.addAction(self.act_replace)
        media_menu.addAction(self.act_metadata)
        media_menu.addAction(self.act_make_captions)
        media_menu.addAction(self.act_archive)
        media_menu.addSeparator()
        media_menu.addAction(self.act_preview)
        media_menu.addAction(self.act_play)
        media_menu.addAction(self.act_caption)
        media_menu.addAction(self.act_reveal)
        media_menu.addSeparator()
        media_menu.addAction(self.act_copy_key)
        media_menu.addAction(self.act_copy_file)
        media_menu.addSeparator()
        media_menu.addAction(self.act_expand)
        media_menu.addAction(self.act_collapse)

        help_menu = self.menuBar().addMenu("Help")
        help_menu.addAction(self.act_help)
        help_menu.addAction(self.act_about)

    def _build_toolbar(self) -> None:
        bar = QToolBar("Main")
        bar.setMovable(False)
        bar.addAction(self.act_open)
        bar.addAction(self.act_save)
        bar.addAction(self.act_revert)
        bar.addAction(self.act_refresh)
        bar.addAction(self.act_validate)
        bar.addAction(self.act_add)
        bar.addAction(self.act_help)
        self.addToolBar(bar)

    def _build_body(self) -> None:
        central = QWidget()
        layout = QVBoxLayout(central)
        header = QHBoxLayout()
        self.collection_label = QLabel("No collection")
        self.collection_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        header.addWidget(self.collection_label, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search key, title, or file")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        header.addWidget(self.search)
        self.filter = QComboBox()
        self.filter.addItems(
            [
                "All",
                "Needs attention",
                "Missing files",
                "Not in manifest",
                "Missing captions",
                "Stale captions",
                "Archived",
            ]
        )
        self.filter.currentIndexChanged.connect(self.apply_filter)
        header.addWidget(self.filter)
        layout.addLayout(header)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(list(COLUMNS))
        self.tree.setSelectionBehavior(QTreeWidget.SelectRows)
        self.tree.setSelectionMode(QTreeWidget.ExtendedSelection)
        self.tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.tree.setSortingEnabled(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setItemsExpandable(True)
        self.tree.setIndentation(TREE_INDENT)
        header = self.tree.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for index, width in enumerate(COLUMN_WIDTHS):
            self.tree.setColumnWidth(index, width)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.itemExpanded.connect(self._remember_expanded)
        self.tree.itemCollapsed.connect(self._remember_collapsed)

        self.editor = DetailsEditor()
        self.editor.changed.connect(self._editor_changed)
        self.editor.reveal_requested.connect(self.reveal)
        self.editor.reveal_archive_requested.connect(self.reveal_archive)
        self.editor.file_activated.connect(self._select_rel)
        self.editor.archive_requested.connect(self.archive_selected)
        self.editor.unarchive_requested.connect(self.unarchive_selected)
        self.editor.replace_requested.connect(self.replace_selected)
        self.editor.metadata_requested.connect(self.refresh_selected_metadata)
        self.editor.captions_requested.connect(self.make_selected_captions)
        self.editor.preview_requested.connect(self.preview_video)
        self.editor.add_folder_requested.connect(self.add_folder_selected)
        self.editor.add_file_requested.connect(self.add_file_selected)
        self.editor.delete_folder_requested.connect(self.delete_folder_selected)
        self.editor.delete_file_requested.connect(self.delete_file_selected)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self.tree)
        self.splitter.addWidget(self.editor)
        self.tree.setMinimumWidth(320)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        layout.addWidget(self.splitter, 1)
        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())

    def show_help(self) -> None:
        if self._help is None:
            self._help = ManualDialog(self)
        self._help.show()
        self._help.raise_()
        self._help.activateWindow()

    def show_about(self) -> None:
        QMessageBox.about(self, ABOUT_TITLE, about_text())

    def _restore_geometry(self) -> None:
        geometry = self.settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                self.resize(screen.availableGeometry().size() * 0.8)
            else:
                self.resize(1200, 760)
        self.splitter.setSizes(self._splitter_sizes())

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._job is not None:
            QMessageBox.information(self, "Still working", "Wait for the current job to finish.")
            event.ignore()
            return
        if not self._confirm_discard():
            event.ignore()
            return
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("splitter", self.splitter.saveState())
        if self.collection is not None:
            self.settings.setValue("last", str(self.collection.path))
        self._preview.stop()
        event.accept()

    def open_last_collection(self) -> None:
        last = self.settings.value("last", "")
        if isinstance(last, str) and last:
            self.open_path(Path(last), remember=False)

    def choose_collection(self) -> None:
        start = str(self.collection.path) if self.collection is not None else str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Open media collection", start)
        if chosen:
            self.open_path(Path(chosen))

    def new_collection(self) -> None:
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        if not self._confirm_discard():
            return
        start = self.collection.path.parent if self.collection is not None else Path.home()
        dialog = NewCollectionDialog(self, start)
        if dialog.exec() != QDialog.Accepted:
            return
        self.create_collection_at(dialog.collection_path())

    def create_collection_at(self, path: Path) -> None:
        try:
            root = bootstrap_collection(path)
        except CollectionError as exc:
            QMessageBox.warning(self, "Cannot create collection", str(exc))
            return
        self.open_path(root)

    def open_path(self, path: Path, *, remember: bool = True) -> None:
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        if not self._confirm_discard():
            return
        self._opening = True
        self._open_result = None

        def work() -> str:
            collection = open_collection(path)
            rows = inventory(collection)
            self._open_result = (collection, rows, remember)
            return f"Opened {collection.path}"

        self.statusBar().showMessage("Loading…")
        self._start_job("Loading…", work, scan=False)

    def _set_collection(
        self,
        collection: Collection,
        *,
        remember: bool,
        rows: list[MediaItem] | None = None,
    ) -> None:
        self.collection = collection
        self.search.clear()
        self.filter.setCurrentIndex(0)
        self._expanded = set()
        self._expansion_known = False
        self.editor.set_collection(collection)
        if rows is None:
            self.reload_table(expand_all=True)
        else:
            self.rows = rows
            self._fill_tree(self._visible_rows(), expand_all=True)
        if remember:
            self._remember(collection.path)
        self._update_chrome()
        self.statusBar().showMessage(f"Opened {collection.path}")

    def save(self) -> None:
        if self.collection is None:
            return
        self.editor.apply_pending()
        errors = validate_save(self.collection)
        if errors:
            QMessageBox.warning(self, "Cannot save", "\n".join(errors))
            return
        try:
            wrote = save_collection(self.collection)
        except ManifestConflict:
            answer = QMessageBox.question(
                self,
                "media.yaml changed",
                "media.yaml changed on disk after it was opened. Overwrite it with this window's copy?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            try:
                wrote = save_collection(self.collection, overwrite=True)
            except ManifestInvalid as exc:
                QMessageBox.warning(self, "Cannot save", str(exc))
                return
        except ManifestInvalid as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        self._selection_changed()
        self._update_chrome()
        if wrote:
            self.statusBar().showMessage(f"Saved {self.collection.name}")
        else:
            self.statusBar().showMessage("No changes to write")

    def revert(self) -> None:
        if self.collection is None:
            return
        if is_dirty(self.collection) and not self._ask(
            "Revert",
            "Discard unsaved changes and reload media.yaml?",
        ):
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        collection = self.collection
        selected = self._selected_rels()

        def work() -> str:
            self._job_collection = reload_collection(collection)
            return "Reverted"

        self._job_select = selected[:1]
        self._job_fail_title = "Cannot revert"
        self.statusBar().showMessage("Reverting…")
        self._start_job("Reverting…", work)

    def refresh(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        self.editor.apply_pending()
        collection = self.collection
        selected = self._selected_rels()

        def work() -> str:
            replaced = accept_replacements(collection)
            if replaced:
                return (
                    f"Found {len(replaced)} replacement video{'s' if len(replaced) != 1 else ''}. "
                    "Metadata refreshed. Save to update media.yaml."
                )
            return "Refreshed from disk"

        self._job_select = selected[:1]
        self.statusBar().showMessage("Refreshing…")
        self._start_job("Refreshing…", work)

    def validate(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        self.editor.apply_pending()
        collection = self.collection
        self._validate_result = None

        def work() -> str:
            errors = validate_save(collection)
            messages, summary = check_report(collection)
            self._validate_result = (errors, messages, summary)
            return "Checking…"

        self.statusBar().showMessage("Checking…")
        self._start_job("Checking…", work)

    def _show_validate_result(self) -> None:
        if self._validate_result is None:
            return
        errors, messages, summary = self._validate_result
        self._validate_result = None
        summary_text = "\n".join(summary)
        if not errors and not messages:
            text = "media.yaml is valid and the catalog matches the files."
            if summary_text:
                text += "\n\n" + summary_text
            QMessageBox.information(self, "Check", text)
            self.statusBar().showMessage("Check passed")
            return
        parts: list[str] = []
        if errors:
            parts.append("Save blocked:\n" + "\n".join(errors))
        if messages:
            parts.append("Check:\n" + "\n".join(messages))
        if summary_text:
            parts.append(summary_text)
        QMessageBox.warning(self, "Check", "\n\n".join(parts))
        self.statusBar().showMessage(f"{len(errors)} save error(s), {len(messages)} check note(s)")

    def add_selected(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        rels = [rel for rel in self._selected_rels() if rel not in self.collection.folder.entries]
        if not rels:
            self.statusBar().showMessage("Select a video that is not in media.yaml")
            return
        self._add(rels)

    def add_all_discovered(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        rels = discovered_files(self.collection)
        if not rels:
            self.statusBar().showMessage("Every video is already in media.yaml")
            return
        self._add(rels)

    def _add(self, rels: list[str]) -> None:
        assert self.collection is not None
        self.editor.apply_pending()
        collection = self.collection

        def work() -> str:
            notes = add_discovered(collection, rels)
            added = sum(1 for line in notes if line.startswith("add "))
            return f"Added {added} to the manifest. Save to write media.yaml."

        self._job_select = rels[:1]
        self.statusBar().showMessage("Adding to manifest…")
        self._start_job("Adding to manifest…", work)

    def add_folder_selected(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        if not self._collection_selected():
            self.statusBar().showMessage("Select the collection to add a folder")
            return
        name, ok = QInputDialog.getText(self, "Add folder", "Folder name:")
        if not ok:
            return
        self.editor.apply_pending()
        try:
            folder = add_folder(self.collection, name)
        except (ArchiveError, OSError) as exc:
            QMessageBox.warning(self, "Cannot add folder", str(exc))
            return
        self._job_select = [folder]
        self.statusBar().showMessage("Scanning…")
        self._start_job("Scanning…", lambda: f"Added folder {folder}")

    def add_file_selected(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        folder = self._add_file_folder()
        if folder is None:
            self.statusBar().showMessage("Select the collection or a folder to add a file")
            return
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            "Add file",
            str(Path.home()),
            "Video files (*.mp4 *.m4v *.mov *.webm *.mkv *.avi *.mpg *.mpeg);;All files (*)",
        )
        if not chosen:
            return
        source = Path(chosen)
        dest = source.name if folder == "" else f"{folder}/{source.name}"
        where = "this collection" if folder == "" else folder
        if not self._ask(
            "Add file",
            f"Copy {source.name} into {where} as {dest}?\n\n"
            "The source file is left where it is. A media.yaml entry is written for the new video.",
        ):
            return
        collection = self.collection

        def work() -> str:
            rel = add_video_file(collection, source, folder=folder)
            self._job_select = [rel]
            return f"Added {rel}. Saved media.yaml."

        self._job_select = [dest]
        self._job_fail_title = "Cannot add file"
        label = f"Adding {dest}…"
        self.statusBar().showMessage(label)
        self._start_job(label, work)

    def delete_folder_selected(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        folder = self._selected_folder()
        if folder is None:
            self.statusBar().showMessage("Select a folder to delete")
            return
        videos = [row.rel for row in self.rows if row.rel == folder or row.rel.startswith(folder + "/")]
        warning = (
            f"Delete folder {folder}?\n\n"
            f"This removes the folder, {len(videos)} video{'s' if len(videos) != 1 else ''}, "
            "their captions, and their media.yaml entries.\n\n"
            "This cannot be undone. Type I am sure to continue."
        )
        if not self._confirm_sure("Delete folder", warning):
            return
        self.editor.apply_pending()
        collection = self.collection
        parent = str(Path(folder).parent).replace("\\", "/")
        select = COLLECTION_REL if parent in ("", ".") else parent

        def work() -> str:
            delete_folder(collection, folder)
            return f"Deleted folder {folder}. Saved media.yaml."

        self._job_select = [select]
        self._job_fail_title = "Cannot delete folder"
        label = f"Deleting {folder}…"
        self.statusBar().showMessage(label)
        self._start_job(label, work)

    def delete_file_selected(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        item = self._current_item()
        if item is None:
            self.statusBar().showMessage("Select a video to delete")
            return
        warning = (
            f"Delete {item.rel}?\n\n"
            "This removes the video file, its captions, and its media.yaml entry.\n"
            f"Title: {item.title or '(none)'}\n"
            f"Logical key: {item.logical_key or '(none)'}\n\n"
            "This cannot be undone. Type I am sure to continue."
        )
        if not self._confirm_sure("Delete file", warning):
            return
        self.editor.apply_pending()
        collection = self.collection
        rel = item.rel
        parent = str(Path(rel).parent).replace("\\", "/")
        select = COLLECTION_REL if parent in ("", ".") else parent

        def work() -> str:
            delete_video(collection, rel)
            return f"Deleted {rel}. Saved media.yaml."

        self._job_select = [select]
        self._job_fail_title = "Cannot delete file"
        label = f"Deleting {rel}…"
        self.statusBar().showMessage(label)
        self._start_job(label, work)

    def archive_selected(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        item = self._current_item()
        if item is None:
            self.statusBar().showMessage("Select a video to archive")
            return
        if not item.video_exists:
            QMessageBox.information(self, "Archive", f"{item.rel} is not in the folder.")
            return
        self.editor.apply_pending()
        if not archive_ready(self.collection):
            QMessageBox.warning(
                self,
                "Archive folder missing",
                "Set MEDIA_ARCHIVE on the collection page, and make that folder first.",
            )
            return
        if not self._ask(
            "Archive video",
            f"Are you sure you want to archive {item.rel}?",
        ):
            return
        collection = self.collection
        rel = item.rel

        def work() -> str:
            moved = archive_item(collection, rel)
            return f"Archived {rel} to {moved.video}. Saved media.yaml."

        self._job_select = [rel]
        self._job_fail_title = "Cannot archive"
        label = f"Archiving {rel}…"
        self.statusBar().showMessage(label)
        self._start_job(label, work)

    def unarchive_selected(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        item = self._current_item()
        if item is None:
            self.statusBar().showMessage("Select an archived video to restore")
            return
        if item.video_status != "archived":
            QMessageBox.information(self, "Unarchive", f"{item.rel} is not an archived slot.")
            return
        if not archive_ready(self.collection):
            QMessageBox.warning(
                self,
                "Archive folder missing",
                "Set MEDIA_ARCHIVE on the collection page, and make that folder first.",
            )
            return
        self.editor.apply_pending()
        if not self._ask(
            "Unarchive video",
            f"Move the archived copy of {item.rel} and its captions back into the collection?\n\n"
            "The live file names come back, and the archived mark is cleared in media.yaml.",
        ):
            return
        collection = self.collection
        rel = item.rel

        def work() -> str:
            restored = unarchive_item(collection, rel)
            return f"Restored {restored.video}. Saved media.yaml."

        self._job_select = [rel]
        self._job_fail_title = "Cannot unarchive"
        label = f"Unarchiving {rel}…"
        self.statusBar().showMessage(label)
        self._start_job(label, work)

    def replace_selected(self) -> None:
        if self.collection is None:
            return
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current job to finish")
            return
        item = self._current_item()
        if item is None:
            self.statusBar().showMessage("Select a video to replace")
            return
        adding = item.in_manifest and not item.video_exists
        replacing = item.in_manifest and item.video_exists
        if not adding and not replacing:
            QMessageBox.information(self, "Replace", f"{item.rel} is not in media.yaml.")
            return
        verb = "Add" if adding else "Replace"
        self.editor.apply_pending()
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            f"{verb} video",
            str(Path.home()),
            "Video files (*.mp4 *.m4v *.mov *.webm *.mkv *.avi *.mpg *.mpeg);;All files (*)",
        )
        if not chosen:
            return
        source = Path(chosen)
        former, original = replacement_destinations(item.rel, source)
        if former != original:
            dest_name = self._choose_replace_name(
                source.name,
                Path(item.rel).name,
                former,
                original,
                adding=adding,
                replacing=replacing,
            )
            if dest_name is None:
                return
        else:
            dest_name = former
            live_note = f"The current file {item.rel} is replaced. " if replacing else ""
            if not self._ask(
                f"{verb} video",
                f"Copy {source.name} into this collection as {dest_name}?\n\n"
                f"{live_note}"
                "The media.yaml entry stays: logical key and description are kept. "
                "A duration already in the title or AI title is updated from the new file. "
                "Size, hash, duration, added_at, and container_creation are refreshed from the new file. "
                "The source file is left where it is.",
            ):
                return
        collection = self.collection
        rel = item.rel

        def work() -> str:
            dest_rel = replace_archived(collection, rel, source, dest_rel=dest_name)
            self._job_select = [dest_rel]
            done = "Added" if adding else "Replaced"
            return f"{done} {rel} as {dest_rel}. Metadata refreshed. Saved media.yaml."

        self._job_select = [dest_name]
        self._job_fail_title = "Cannot add" if adding else "Cannot replace"
        label = f"Adding {rel}…" if adding else f"Replacing {rel}…"
        self.statusBar().showMessage(label)
        self._start_job(label, work)

    def refresh_selected_metadata(self) -> None:
        item = self._selected_live_item("Select a video to refresh metadata")
        if item is None or self.collection is None:
            return
        self.editor.apply_pending()
        rel = item.rel

        def work() -> str:
            assert self.collection is not None
            notes = refresh_metadata(self.collection, rel)
            detail = notes[0] if notes else f"ok    {rel}"
            if is_dirty(self.collection):
                return f"{detail}. Save to write media.yaml."
            return detail

        self._start_job(f"Refreshing metadata for {rel}…", work)

    def make_selected_captions(self) -> None:
        item = self._selected_live_item("Select a video to caption")
        if item is None or self.collection is None:
            return
        self.editor.apply_pending()
        rel = item.rel
        entry = self.collection.folder.entries.get(rel)
        captions_ready = item.caption_status == "present"
        drafts_ready = (
            isinstance(entry, dict)
            and drafts_complete(entry)
            and not drafts_broken(entry)
            and not caption_hash_stale(self.collection.folder, rel, entry)
        )
        force = captions_ready and drafts_ready
        batch = (
            "To generate captions for every video that needs them, run "
            "tv captions whisper --apply, then tv captions adopt --source whisper --apply "
            "in a terminal. The desktop app does not run Ollama."
        )
        human = human_caption_check(self.collection, rel)
        if human is not None:
            label = "Rev" if human.source == "rev" else "Kaltura"
            video_clock = (
                title_clock(human.video_seconds) if human.video_seconds is not None else "unknown"
            )
            caption_clock = (
                title_clock(int(round(human.caption_seconds)))
                if human.caption_seconds is not None
                else "unknown"
            )
            if human.matches:
                prompt = (
                    f"The captions for {rel} currently come from {label}. "
                    f"This video is {video_clock} and those captions run to {caption_clock}, "
                    f"so they appear to belong to this recording.\n\n"
                    f"Generate new Whisper captions and overwrite captions/?\n\n{batch}"
                )
            else:
                prompt = (
                    f"The captions for {rel} currently come from {label}, "
                    f"but the durations do not match. This video is {video_clock} "
                    f"and those captions run to {caption_clock}.\n\n"
                    f"Generate new Whisper captions and overwrite captions/?\n\n{batch}"
                )
            if not self._ask("Generate captions", prompt):
                return
            force = True
        else:
            if force and not self._ask(
                "Generate captions",
                f"{rel} already has captions and AI drafts. Transcribe it again with Whisper, "
                f"apply replacements into captions/, and draft the AI title, description, "
                f"and tags from the new transcript?\n\n{batch}",
            ):
                return
            if captions_ready and not drafts_ready:
                broken = isinstance(entry, dict) and drafts_broken(entry)
                stale = isinstance(entry, dict) and caption_hash_stale(self.collection.folder, rel, entry)
                if broken:
                    prompt = (
                        f"The AI draft for {rel} is broken. Draft it again from the caption transcript?\n\n{batch}"
                    )
                elif stale:
                    prompt = (
                        f"The caption transcript for {rel} changed since the AI draft. "
                        f"Draft the AI title, description, and tags again?\n\n{batch}"
                    )
                else:
                    prompt = (
                        f"{rel} already has captions. Draft the AI title, description, and tags "
                        f"from the transcript?\n\n{batch}"
                    )
                if not self._ask("Generate captions", prompt):
                    return
            elif not captions_ready and not self._ask(
                "Generate captions",
                f"Transcribe {rel} with Whisper, apply replacements into captions/, "
                f"then draft the AI title, description, and tags? "
                f"This can take a few minutes.\n\n{batch}",
            ):
                return

        def work() -> str:
            assert self.collection is not None
            caption = make_captions(self.collection, rel, force=force)
            return f"Wrote {caption}. Saved media.yaml."

        label = f"Generating captions for {rel}…"
        self._start_job(label, work)

    def preview_video(self) -> None:
        path = self._selected_file(video_path)
        if path is None:
            return
        if not path.is_file():
            QMessageBox.warning(self, "Missing video", f"{path} is not in the folder.")
            return
        assert self.collection is not None
        item = self._current_item()
        assert item is not None
        try:
            origin = self._preview.ensure(self.collection.path)
        except OSError as exc:
            QMessageBox.warning(self, "Preview", f"Could not start the preview server: {exc}")
            return
        QDesktopServices.openUrl(QUrl(origin + preview_url(item.rel)))

    def play_video(self) -> None:
        path = self._selected_file(video_path)
        if path is None:
            return
        if not path.is_file():
            QMessageBox.warning(self, "Missing video", f"{path} is not in the folder.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_caption(self) -> None:
        path = self._selected_file(caption_path)
        if path is None:
            return
        if not path.is_file():
            QMessageBox.information(self, "No caption", f"No caption file at {path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def reveal(self) -> None:
        if self.collection is None:
            return
        current = self.tree.currentItem()
        if current is not None and current.data(0, ROLE_KIND) == KIND_COLLECTION:
            target = self.collection.path
            if sys.platform == "darwin":
                subprocess.run(["open", "-R", str(target)], check=False)
                return
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
            return
        folder = self._selected_folder()
        if folder is not None:
            target = self.collection.path / folder
            if sys.platform == "darwin":
                subprocess.run(["open", "-R", str(target)], check=False)
                return
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
            return
        path = self._selected_file(video_path)
        if path is None:
            return
        target = path if path.exists() else path.parent
        if sys.platform == "darwin":
            subprocess.run(["open", "-R", str(target)], check=False)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target if target.is_dir() else target.parent)))

    def reveal_archive(self) -> None:
        if self.collection is None:
            return
        root = archive_root(self.collection)
        if root is None:
            self.statusBar().showMessage("No archive folder set")
            return
        target = root if root.exists() else root.parent
        if sys.platform == "darwin":
            subprocess.run(["open", "-R", str(target)], check=False)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def copy_key(self) -> None:
        item = self._current_item()
        if item is None or not item.logical_key:
            return
        QGuiApplication.clipboard().setText(item.logical_key)
        self.statusBar().showMessage(f"Copied {item.logical_key}")

    def copy_filename(self) -> None:
        item = self._current_item()
        if item is not None:
            QGuiApplication.clipboard().setText(item.rel)
            self.statusBar().showMessage(f"Copied {item.rel}")
            return
        current = self.tree.currentItem()
        if current is not None and current.data(0, ROLE_KIND) == KIND_COLLECTION and self.collection is not None:
            QGuiApplication.clipboard().setText(str(self.collection.path))
            self.statusBar().showMessage(f"Copied {self.collection.path}")
            return
        folder = self._selected_folder()
        if folder:
            QGuiApplication.clipboard().setText(folder)
            self.statusBar().showMessage(f"Copied {folder}")

    def reload_table(
        self,
        select: list[str] | None = None,
        *,
        expand_all: bool = False,
        reveal: bool = True,
    ) -> None:
        if self.collection is None:
            self.rows = []
            self._fill_tree([], select=select, expand_all=expand_all, reveal=reveal)
            return
        self.rows = inventory(self.collection)
        self._fill_tree(self._visible_rows(), select=select, expand_all=expand_all, reveal=reveal)

    def apply_filter(self) -> None:
        selected = self._selected_rels()
        filtering = bool(self.search.text().strip()) or self.filter.currentText() != "All"
        self._fill_tree(self._visible_rows(), select=selected[:1], expand_all=filtering)

    def _visible_rows(self) -> list[MediaItem]:
        needle = self.search.text().strip().casefold()
        mode = self.filter.currentText()
        shown: list[MediaItem] = []
        for row in self.rows:
            if needle and needle not in " ".join((row.logical_key, row.title, row.rel)).casefold():
                continue
            if mode == "Needs attention" and not (row.problem or row.warning or not row.in_manifest):
                continue
            if mode == "Missing files" and row.video_exists:
                continue
            if mode == "Not in manifest" and row.in_manifest:
                continue
            if mode == "Missing captions" and row.caption_status != "missing":
                continue
            if mode == "Stale captions" and row.caption_status != "stale":
                continue
            if mode == "Archived" and row.video_status != "archived":
                continue
            shown.append(row)
        return shown

    def _fill_tree(
        self,
        rows: list[MediaItem],
        select: list[str] | None = None,
        *,
        expand_all: bool = False,
        reveal: bool = True,
    ) -> None:
        self._filling = True
        sorting = self.tree.isSortingEnabled()
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        if self.collection is None:
            self._filling = False
            self._selection_changed()
            return
        folders: dict[str, QTreeWidgetItem] = {}
        root = self._collection_item()
        for row in sorted(rows, key=lambda item: item.rel.casefold()):
            parent = self._folder_item(folders, str(Path(row.rel).parent).replace("\\", "/"), root)
            item = QTreeWidgetItem(_file_values(row))
            item.setData(0, ROLE_REL, row.rel)
            item.setData(0, ROLE_KIND, KIND_FILE)
            _paint_file(item, row)
            if parent is None:
                root.addChild(item)
            else:
                parent.addChild(item)
        if not self.search.text().strip() and self.filter.currentText() == "All":
            for folder in folders_in(self.collection):
                self._folder_item(folders, folder, root)
        self._label_folders(folders, rows)
        self._label_collection(root, rows)
        self.tree.sortItems(0, Qt.AscendingOrder)
        self.tree.setSortingEnabled(sorting)
        if expand_all or not self._expansion_known:
            self.tree.expandAll()
            self._capture_expanded()
        else:
            self._restore_expanded()
        if select:
            self._select_tree_path(select[0], expand=reveal)
        elif self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._filling = False
        self._selection_changed()

    def _splitter_sizes(self) -> list[int]:
        """Open with a 50/50 split between the inventory and the details pane."""
        total = max(self.width(), 900)
        left = total // 2
        return [left, total - left]

    def _collection_item(self) -> QTreeWidgetItem:
        name = self.collection.name if self.collection is not None else "Collection"
        item = QTreeWidgetItem([name])
        item.setData(0, ROLE_REL, COLLECTION_REL)
        item.setData(0, ROLE_KIND, KIND_COLLECTION)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        font = item.font(0)
        font.setBold(True)
        for column in range(len(COLUMNS)):
            item.setFont(column, font)
            item.setForeground(column, self.tree.palette().text())
        item.setToolTip(0, str(self.collection.path) if self.collection is not None else "")
        self.tree.addTopLevelItem(item)
        return item

    def _folder_item(
        self,
        folders: dict[str, QTreeWidgetItem],
        folder: str,
        root: QTreeWidgetItem,
    ) -> QTreeWidgetItem | None:
        if folder in ("", "."):
            return None
        if folder in folders:
            return folders[folder]
        parent_name = str(Path(folder).parent).replace("\\", "/")
        parent = self._folder_item(folders, parent_name, root)
        item = QTreeWidgetItem([Path(folder).name])
        item.setData(0, ROLE_REL, folder)
        item.setData(0, ROLE_KIND, KIND_FOLDER)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        folder_bg = self.tree.palette().alternateBase()
        for column in range(len(COLUMNS)):
            item.setBackground(column, folder_bg)
            item.setForeground(column, self.tree.palette().text())
        if parent is None:
            root.addChild(item)
        else:
            parent.addChild(item)
        folders[folder] = item
        return item

    def expand_all(self) -> None:
        self.tree.expandAll()
        self._capture_expanded()

    def collapse_all(self) -> None:
        self.tree.collapseAll()
        self._expanded = set()
        self._expansion_known = True

    def _label_folders(self, folders: dict[str, QTreeWidgetItem], rows: list[MediaItem]) -> None:
        by_rel = {row.rel: row for row in rows}
        for path, item in folders.items():
            files = [
                by_rel[child]
                for child in _descendant_rels(item)
                if child in by_rel
            ]
            problems = sum(1 for row in files if row.problem)
            warnings = sum(1 for row in files if row.warning or row.caption_status in ("missing", "stale"))
            item.setText(2, f"{len(files)} item{'s' if len(files) != 1 else ''}")
            if problems:
                item.setText(7, f"{problems} problem{'s' if problems != 1 else ''}")
            elif warnings:
                item.setText(7, f"{warnings} caption note{'s' if warnings != 1 else ''}")
                item.setForeground(7, _status_color("status_warn"))
            else:
                item.setText(7, "ok")
                item.setForeground(7, CLEAR_BRUSH)
            if problems:
                item.setForeground(7, _status_color("status_bad"))
            item.setToolTip(0, path)

    def _label_collection(self, root: QTreeWidgetItem, rows: list[MediaItem]) -> None:
        problems = sum(1 for row in rows if row.problem)
        root.setText(2, f"{len(rows)} item{'s' if len(rows) != 1 else ''}")
        if problems:
            root.setText(7, f"{problems} problem{'s' if problems != 1 else ''}")
            root.setForeground(7, _status_color("status_bad"))
        else:
            root.setText(7, "collection")
            root.setForeground(7, CLEAR_BRUSH)

    def _selection_changed(self) -> None:
        if self._filling:
            return
        current = self.tree.currentItem()
        if current is None or self.collection is None:
            self.editor.set_collection(self.collection)
            self._update_archive_actions()
            return
        kind = current.data(0, ROLE_KIND)
        if kind == KIND_COLLECTION:
            self.editor.show_collection(self.rows)
            self._update_archive_actions()
            return
        if kind == KIND_FOLDER:
            folder = str(current.data(0, ROLE_REL))
            self.editor.show_folder(folder, _rows_in_folder(self.rows, folder))
            self._update_archive_actions()
            return
        item = self._current_item()
        if item is None:
            self.editor.show_collection(self.rows)
            self._update_archive_actions()
            return
        self.editor.show_item(item.rel, item.findings, apply=self._job is None)
        self._update_archive_actions()

    def _editor_changed(self) -> None:
        if self.collection is None:
            return
        self.rows = inventory(self.collection, probe=False, previous=self.rows)
        self._refresh_visible_cells()
        self._update_chrome()

    def _refresh_visible_cells(self) -> None:
        by_rel = {row.rel: row for row in self.rows}
        for item in _walk_items(self.tree):
            if item.data(0, ROLE_KIND) != KIND_FILE:
                continue
            row = by_rel.get(item.data(0, ROLE_REL))
            if row is None:
                continue
            values = _file_values(row)
            for column, value in enumerate(values):
                if item.text(column) != value:
                    item.setText(column, value)
            _paint_file(item, row)

    def _context_menu(self, pos) -> None:
        menu = QMenu(self)
        menu.addAction(self.act_preview)
        menu.addAction(self.act_play)
        menu.addAction(self.act_caption)
        menu.addAction(self.act_reveal)
        menu.addSeparator()
        menu.addAction(self.act_add)
        menu.addAction(self.act_add_folder)
        menu.addAction(self.act_add_file)
        menu.addAction(self.act_delete_folder)
        menu.addAction(self.act_delete_file)
        menu.addAction(self.act_unarchive)
        menu.addAction(self.act_replace)
        menu.addAction(self.act_metadata)
        menu.addAction(self.act_make_captions)
        menu.addAction(self.act_archive)
        menu.addSeparator()
        menu.addAction(self.act_copy_key)
        menu.addAction(self.act_copy_file)
        menu.addSeparator()
        menu.addAction(self.act_expand)
        menu.addAction(self.act_collapse)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.data(0, ROLE_KIND) in (KIND_FOLDER, KIND_COLLECTION):
            item.setExpanded(not item.isExpanded())
            return
        self.play_video()

    def _current_item(self) -> MediaItem | None:
        current = self.tree.currentItem()
        if current is None or self.collection is None:
            return None
        if current.data(0, ROLE_KIND) != KIND_FILE:
            return None
        rel = current.data(0, ROLE_REL)
        for row in self.rows:
            if row.rel == rel:
                return row
        return None

    def _selected_folder(self) -> str | None:
        current = self.tree.currentItem()
        if current is None or current.data(0, ROLE_KIND) != KIND_FOLDER:
            return None
        rel = current.data(0, ROLE_REL)
        return str(rel) if rel else None

    def _collection_selected(self) -> bool:
        current = self.tree.currentItem()
        return current is not None and current.data(0, ROLE_KIND) == KIND_COLLECTION

    def _add_file_folder(self) -> str | None:
        if self._collection_selected():
            return ""
        return self._selected_folder()

    def _selected_rels(self) -> list[str]:
        rels: list[str] = []
        for item in self.tree.selectedItems():
            if item.data(0, ROLE_KIND) == KIND_FILE:
                rel = item.data(0, ROLE_REL)
                if rel and rel not in rels:
                    rels.append(rel)
                continue
            for rel in _descendant_rels(item):
                if rel not in rels:
                    rels.append(rel)
        return rels

    def _select_rel(self, rel: str, *, expand: bool = True) -> None:
        self._select_tree_path(rel, expand=expand, kinds=(KIND_FILE,))

    def _select_tree_path(
        self,
        rel: str,
        *,
        expand: bool = True,
        kinds: tuple[str, ...] = (KIND_FILE, KIND_FOLDER, KIND_COLLECTION),
    ) -> None:
        wanted = COLLECTION_REL if rel in ("", COLLECTION_REL) else rel
        for item in _walk_items(self.tree):
            kind = item.data(0, ROLE_KIND)
            if kind not in kinds:
                continue
            if kind == KIND_COLLECTION and wanted == COLLECTION_REL:
                self.tree.setCurrentItem(item)
                return
            if item.data(0, ROLE_REL) == wanted:
                if expand:
                    parent = item.parent()
                    while parent is not None:
                        parent.setExpanded(True)
                        parent = parent.parent()
                    item.setExpanded(True)
                self.tree.setCurrentItem(item)
                return

    def _first_file_item(self) -> QTreeWidgetItem | None:
        for item in _walk_items(self.tree):
            if item.data(0, ROLE_KIND) == KIND_FILE:
                return item
        return None

    def _selected_file(self, which) -> Path | None:
        item = self._current_item()
        if item is None or self.collection is None:
            self.statusBar().showMessage("Select a media item")
            return None
        return which(self.collection, item.rel)

    def _remember_expanded(self, item: QTreeWidgetItem) -> None:
        if self._filling:
            return
        if item.data(0, ROLE_KIND) in (KIND_FOLDER, KIND_COLLECTION):
            self._expanded.add(str(item.data(0, ROLE_REL)))
            self._expansion_known = True

    def _remember_collapsed(self, item: QTreeWidgetItem) -> None:
        if self._filling:
            return
        if item.data(0, ROLE_KIND) in (KIND_FOLDER, KIND_COLLECTION):
            self._expanded.discard(str(item.data(0, ROLE_REL)))
            self._expansion_known = True

    def _capture_expanded(self) -> None:
        self._expanded = {
            str(item.data(0, ROLE_REL))
            for item in _walk_items(self.tree)
            if item.data(0, ROLE_KIND) in (KIND_FOLDER, KIND_COLLECTION) and item.isExpanded()
        }
        self._expansion_known = True

    def _restore_expanded(self) -> None:
        for item in _walk_items(self.tree):
            if item.data(0, ROLE_KIND) in (KIND_FOLDER, KIND_COLLECTION):
                item.setExpanded(str(item.data(0, ROLE_REL)) in self._expanded)

    def _confirm_discard(self) -> bool:
        if self.collection is None or not is_dirty(self.collection):
            return True
        self.editor.apply_pending()
        if not is_dirty(self.collection):
            return True
        answer = QMessageBox.question(
            self,
            "Unsaved changes",
            f"{self.collection.name} has unsaved changes to media.yaml. Discard them?",
            QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        return answer == QMessageBox.Discard

    def _ask(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def _confirm_sure(self, title: str, text: str) -> bool:
        typed, ok = QInputDialog.getText(self, title, text)
        return bool(ok) and typed.strip() == "I am sure"

    def _choose_replace_name(
        self,
        source_name: str,
        old_name: str,
        former: str,
        original: str,
        *,
        adding: bool = False,
        replacing: bool = False,
    ) -> str | None:
        box = QMessageBox(self)
        box.setWindowTitle("Add video" if adding else "Replace video")
        box.setText(
            f"{source_name} does not match the former name {old_name}.\n\n"
            "Which name should the file have in this collection?"
        )
        live_note = f"The current file {old_name} is replaced. " if replacing else ""
        box.setInformativeText(
            f"{live_note}"
            "The media.yaml entry stays: logical key and description are kept. "
            "A duration already in the title or AI title is updated from the new file. "
            "Size, hash, duration, added_at, and container_creation are refreshed from the new file. "
            "The source file is left where it is."
        )
        former_button = box.addButton(f"Use {former}", QMessageBox.AcceptRole)
        original_button = box.addButton(f"Use {original}", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(former_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is former_button:
            return former
        if clicked is original_button:
            return original
        return None

    def _remember(self, path: Path) -> None:
        recent = self._recent()
        text = str(path)
        recent = [item for item in recent if item != text]
        recent.insert(0, text)
        self.settings.setValue("recent", recent[:RECENT_LIMIT])
        self.settings.setValue("last", text)
        self._refresh_recent_menu()

    def _recent(self) -> list[str]:
        stored = self.settings.value("recent", [])
        if isinstance(stored, str):
            return [stored] if stored else []
        if stored is None:
            return []
        return [str(item) for item in stored if str(item)]

    def _refresh_recent_menu(self) -> None:
        self.recent_menu.clear()
        recent = self._recent()
        if not recent:
            empty = self.recent_menu.addAction("(none)")
            empty.setEnabled(False)
            return
        for text in recent:
            action = self.recent_menu.addAction(Path(text).name)
            action.setToolTip(text)
            action.triggered.connect(lambda checked=False, path=text: self.open_path(Path(path)))

    def _update_chrome(self) -> None:
        dirty = self.collection is not None and is_dirty(self.collection)
        if self.collection is None:
            self.setWindowTitle("Tsugi Media")
            self.collection_label.setText("No collection")
            self.statusBar().showMessage("Open a folder that holds media.yaml")
        else:
            mark = " *" if dirty else ""
            self.setWindowTitle(f"{self.collection.name}{mark} — Tsugi Media")
            self.collection_label.setText(f"{self.collection.name}    {self.collection.path}")
            problems = sum(1 for row in self.rows if row.problem)
            warnings = sum(1 for row in self.rows if row.warning or row.caption_status == "missing")
            missing = len(missing_files(self.collection)) if self.collection else 0
            new = len(discovered_files(self.collection)) if self.collection else 0
            state = "unsaved" if dirty else "saved"
            self.statusBar().showMessage(
                f"{len(self.rows)} items, {problems} problems, {warnings} caption notes, "
                f"{missing} missing files, {new} not in manifest, {state}"
            )
        has_collection = self.collection is not None
        busy = self._job is not None
        self.act_save.setEnabled(dirty and not busy)
        self.act_revert.setEnabled(dirty and not busy)
        self.act_revert.setVisible(dirty)
        self.act_refresh.setEnabled(has_collection and not busy)
        self.act_validate.setEnabled(has_collection and not busy)
        self.act_add_all.setEnabled(has_collection and not busy)
        self._update_archive_actions()
        self.act_preview.setEnabled(has_collection)
        self.act_play.setEnabled(has_collection)
        self.act_caption.setEnabled(has_collection)
        self.act_reveal.setEnabled(has_collection)
        self.act_copy_key.setEnabled(has_collection)
        self.act_copy_file.setEnabled(has_collection)
        self.act_expand.setEnabled(has_collection)
        self.act_collapse.setEnabled(has_collection)

    def _selected_live_item(self, message: str) -> MediaItem | None:
        if self.collection is None:
            return None
        if self._job is not None:
            self.statusBar().showMessage("Wait for the current metadata or caption job to finish")
            return None
        item = self._current_item()
        if item is None or not item.video_exists or not item.in_manifest:
            self.statusBar().showMessage(message)
            return None
        return item

    def _start_job(self, label: str, work, *, scan: bool = True) -> None:
        if self._job is not None:
            return
        self._job_rows = None

        def run() -> str:
            message = str(work())
            collection = self._job_collection if self._job_collection is not None else self.collection
            if scan and collection is not None:
                self._job_rows = inventory(collection)
            return message

        self._progress = QProgressDialog(label, None, 0, 0, self)
        self._progress.setWindowTitle("Tsugi Media")
        self._progress.setCancelButton(None)
        self._progress.setMinimumDuration(0)
        self._progress.show()
        job = _Job(run, self)
        self._job = job
        job.finished_ok.connect(self._job_finished)
        job.failed.connect(self._job_failed)
        job.start()
        self._update_archive_actions()

    def _job_finished(self, message: str) -> None:
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        if self._opening:
            self._opening = False
            opened = self._open_result
            self._open_result = None
            self._clear_job()
            if opened is not None:
                collection, rows, remember = opened
                self._set_collection(collection, remember=remember, rows=rows)
            return
        selected = self._job_select or self._selected_rels()[:1]
        self._job_select = None
        self._job_fail_title = None
        if self._job_collection is not None:
            self.collection = self._job_collection
            self._job_collection = None
            self.editor.set_collection(self.collection)
        rows = self._job_rows
        self._job_rows = None
        if rows is None:
            self.reload_table(select=selected, reveal=False)
        else:
            self.rows = rows
            self._fill_tree(self._visible_rows(), select=selected, reveal=False)
        item = self._current_item()
        if item is not None:
            self.editor.show_item(item.rel, item.findings, apply=False)
        self._clear_job()
        self._update_chrome()
        if self._validate_result is not None:
            self._show_validate_result()
            return
        self.statusBar().showMessage(message)

    def _job_failed(self, message: str) -> None:
        opening = self._opening
        fail_title = self._job_fail_title
        self._opening = False
        self._open_result = None
        self._validate_result = None
        self._job_select = None
        self._job_fail_title = None
        self._job_rows = None
        self._job_collection = None
        self._clear_job()
        title = "Cannot open collection" if opening else (fail_title or "Could not finish")
        QMessageBox.warning(self, title, message)
        self._update_chrome()

    def _clear_job(self) -> None:
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        if self._job is not None:
            self._job.wait(1000)
            self._job = None

    def _can_add_to_manifest(self) -> bool:
        if self.collection is None or self._job is not None:
            return False
        current = self.tree.currentItem()
        if current is None or current.data(0, ROLE_KIND) == KIND_COLLECTION:
            return False
        return any(rel not in self.collection.folder.entries for rel in self._selected_rels())

    def _update_archive_actions(self) -> None:
        item = self._current_item()
        has_collection = self.collection is not None
        self.act_add.setEnabled(self._can_add_to_manifest())
        busy = self._job is not None
        on_collection = has_collection and self._collection_selected()
        folder = self._selected_folder()
        self.act_add_folder.setEnabled(on_collection and not busy)
        self.act_add_file.setEnabled(has_collection and (on_collection or folder is not None) and not busy)
        self.act_delete_folder.setEnabled(folder is not None and not busy)
        self.act_delete_file.setEnabled(item is not None and not busy)
        self.editor._add_folder_button.setEnabled(not busy)
        self.editor._add_file_button.setEnabled(not busy)
        self.editor._folder_add_file_button.setEnabled(not busy)
        self.editor._delete_folder_button.setEnabled(not busy)
        self.editor._delete_file_button.setEnabled(not busy)
        has_archive = has_collection and archive_ready(self.collection)
        self.act_archive.setVisible(has_archive)
        self.act_archive.setEnabled(has_archive and item is not None and item.video_exists and not busy)
        adding = item is not None and item.in_manifest and not item.video_exists
        replacing = item is not None and item.in_manifest and item.video_exists
        self.act_unarchive.setVisible(has_archive)
        self.act_unarchive.setEnabled(
            has_archive and item is not None and item.video_status == "archived" and not busy
        )
        self.act_replace.setText("Add Video…" if adding else "Replace Video…")
        self.act_replace.setEnabled(has_collection and (adding or replacing) and not busy)
        self.editor._archive_button.setEnabled(not busy)
        self.editor._unarchive_button.setEnabled(not busy)
        self.editor._replace_button.setEnabled(not busy)
        live = has_collection and item is not None and item.video_exists and item.in_manifest and self._job is None
        self.act_metadata.setEnabled(live)
        self.act_make_captions.setEnabled(live)


class _Job(QThread):
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, work, parent=None) -> None:
        super().__init__(parent)
        self._work = work

    def run(self) -> None:
        try:
            self.finished_ok.emit(str(self._work()))
        except (ArchiveError, CaptionError, DescribeError, ManifestConflict, ManifestInvalid, OSError, CollectionError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(str(exc))


def _rows_in_folder(rows: list[MediaItem], folder: str) -> list[MediaItem]:
    prefix = folder.rstrip("/") + "/"
    return [row for row in rows if row.rel == folder or row.rel.startswith(prefix)]


def _file_values(row: MediaItem) -> list[str]:
    return [
        Path(row.rel).name,
        row.logical_key,
        row.title,
        row.duration_text,
        row.video_status,
        row.caption_status,
        row.manifest_status,
        row.status,
    ]


def _paint_file(item: QTreeWidgetItem, row: MediaItem) -> None:
    for column in range(len(COLUMNS)):
        item.setForeground(column, CLEAR_BRUSH)
        if row.problem:
            item.setBackground(column, _status_color("status_problem"))
        elif row.video_status == "archived":
            item.setBackground(column, _status_color("status_archived"))
        elif not row.in_manifest:
            item.setBackground(column, _status_color("status_new"))
        elif row.warning or row.caption_status in ("missing", "stale"):
            item.setBackground(column, _status_color("status_warning"))
        else:
            item.setBackground(column, CLEAR_BRUSH)
    if not row.video_exists and row.video_status != "archived":
        item.setForeground(4, _status_color("status_bad"))
    if row.caption_status in ("missing", "stale"):
        item.setForeground(5, _status_color("status_warn"))
    if row.status not in ("ok", "archived"):
        tone = "status_bad" if row.problem or not row.video_exists else "status_warn"
        item.setForeground(7, _status_color(tone))
    item.setToolTip(0, row.rel)


def _walk_items(tree: QTreeWidget) -> list[QTreeWidgetItem]:
    found: list[QTreeWidgetItem] = []

    def walk(item: QTreeWidgetItem) -> None:
        found.append(item)
        for index in range(item.childCount()):
            walk(item.child(index))

    for index in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(index))
    return found


def _descendant_rels(item: QTreeWidgetItem) -> list[str]:
    found: list[str] = []
    for index in range(item.childCount()):
        child = item.child(index)
        if child.data(0, ROLE_KIND) == KIND_FILE:
            rel = child.data(0, ROLE_REL)
            if rel:
                found.append(str(rel))
        else:
            found.extend(_descendant_rels(child))
    return found


class NewCollectionDialog(QDialog):
    """Ask for a collection name and the folder that will hold it."""

    def __init__(self, parent: QWidget | None, start: Path) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Collection")
        self._name = QLineEdit()
        self._name.setPlaceholderText("pyfree-media")
        self._parent = QLineEdit(str(start))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        parent_row = QWidget()
        parent_layout = QHBoxLayout(parent_row)
        parent_layout.setContentsMargins(0, 0, 0, 0)
        parent_layout.addWidget(self._parent)
        parent_layout.addWidget(browse)
        form = QFormLayout()
        form.addRow("Name", self._name)
        form.addRow("Parent folder", parent_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        create = buttons.button(QDialogButtonBox.Ok)
        if create is not None:
            create.setText("Create")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self._name.setFocus()

    def collection_path(self) -> Path:
        return Path(self._parent.text().strip()).expanduser() / self._name.text().strip()

    def _browse(self) -> None:
        start = self._parent.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Parent folder", start)
        if chosen:
            self._parent.setText(chosen)

    def _accept(self) -> None:
        name = self._name.text().strip()
        parent = self._parent.text().strip()
        if name == "" or name in {".", ".."} or "/" in name or "\\" in name:
            QMessageBox.warning(self, "New Collection", "Enter a folder name with no slashes.")
            return
        if parent == "":
            QMessageBox.warning(self, "New Collection", "Choose the folder that will hold this collection.")
            return
        self.accept()
