"""Details pane for the collection, a folder, or the selected media item."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from tvutil.collection import (
    ENTRY_BLOCK_FIELDS,
    MediaItem,
    Collection,
    archive_ready,
    archive_root,
    collection_values,
    visible_collection_keys,
    entry_values,
    extra_entry_fields,
    media_env_text,
    set_collection_field,
    set_entry_field,
    set_media_archive,
)

MODE_NONE = "none"
MODE_COLLECTION = "collection"
MODE_FOLDER = "folder"
MODE_ITEM = "item"
LONG_ENTRY_FIELDS = ("title_ai", "tags", "tags_ai", "sha256")
AI_HELP = (
    "Title, description, and tags are the fields Tsugi Video uses. "
    "The first AI draft fills those fields when they are empty. A filename "
    "title counts as empty. After that, the catalog words are not rewritten "
    "automatically. A duration already at the "
    "end of the title or AI title is updated when the video file is replaced "
    "or its length is read again.\n\n"
    "Generate Captions writes the caption files, then drafts AI title, AI description, "
    "and AI tags from the transcript. Later drafts stay in the AI fields. "
    "Copy and paste from those fields when you want to replace the catalog text, then Save."
)
ITEM_LEAD_FIELDS = (
    ("title", "title"),
    ("title_ai", "AI title"),
    ("description", "description"),
    ("description_ai", "AI description"),
    ("tags", "tags"),
    ("tags_ai", "AI tags"),
)
ITEM_META_FIELDS = (
    "logical_key",
    "youtube_id",
    "added_at",
    "container_creation",
    "caption_at",
    "caption_by",
    "caption_source_sha256",
    "ai_caption_sha256",
    "size",
    "duration",
    "caption_media_size",
    "sha256",
    "md5",
    "duration_text",
)
COMPUTED_ENTRY_FIELDS = (
    "size",
    "duration",
    "duration_text",
    "sha256",
    "caption_media_size",
    "caption_source_sha256",
    "ai_caption_sha256",
)
LONG_COLLECTION_FIELDS = (
    "course_hint",
    "extra_tags",
    "extra_description",
    "course_root",
    "media_root",
    "whisper_root",
    "youtube_dir",
    "youtube_playlist",
)


class DetailsEditor(QWidget):
    changed = Signal()
    reveal_requested = Signal()
    reveal_archive_requested = Signal()
    file_activated = Signal(str)
    archive_requested = Signal()
    unarchive_requested = Signal()
    replace_requested = Signal()
    add_folder_requested = Signal()
    add_file_requested = Signal()
    delete_folder_requested = Signal()
    delete_file_requested = Signal()
    metadata_requested = Signal()
    captions_requested = Signal()
    preview_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._collection: Collection | None = None
        self._rel: str | None = None
        self._folder: str | None = None
        self._mode = MODE_NONE
        self._loading = False
        self._collection_edits: dict[str, QLineEdit | QPlainTextEdit] = {}
        self._entry_edits: dict[str, QLineEdit | QPlainTextEdit] = {}
        self._extra_entry_edits: dict[str, QLineEdit | QPlainTextEdit] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setMinimumWidth(420)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        self._body = QVBoxLayout(body)

        self._empty_label = QLabel("Open a collection to inspect a folder or video.")
        self._empty_label.setWordWrap(True)
        self._body.addWidget(self._empty_label)

        self._collection_page = self._build_collection_page()
        self._folder_page = self._build_folder_page()
        self._item_box = self._build_item_page()
        self._body.addWidget(self._collection_page)
        self._body.addWidget(self._folder_page)
        self._body.addWidget(self._item_box)
        self._body.addStretch(1)

        scroll.setWidget(body)
        layout.addWidget(scroll)
        self._show_mode(MODE_NONE)

    def _build_collection_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self._collection_heading = QLabel("Collection")
        self._collection_heading.setProperty("heading", True)
        layout.addWidget(self._collection_heading)
        self._collection_name = QLabel("")
        self._collection_name.setWordWrap(True)
        layout.addWidget(_path_row(self._collection_name, self.reveal_requested.emit, self))
        self._collection_summary = QLabel("")
        self._collection_summary.setWordWrap(True)
        layout.addWidget(self._collection_summary)
        collection_actions = QHBoxLayout()
        self._add_folder_button = QPushButton("Add Folder…")
        self._add_folder_button.clicked.connect(self.add_folder_requested.emit)
        self._add_file_button = QPushButton("Add File…")
        self._add_file_button.clicked.connect(self.add_file_requested.emit)
        collection_actions.addWidget(self._add_folder_button)
        collection_actions.addWidget(self._add_file_button)
        collection_actions.addStretch(1)
        layout.addLayout(collection_actions)

        self._collection_box = QGroupBox("media.yaml")
        collection_layout = QVBoxLayout(self._collection_box)
        self._collection_form_host = QWidget()
        self._collection_form = QFormLayout(self._collection_form_host)
        self._collection_form.setContentsMargins(0, 0, 0, 0)
        _wide_form(self._collection_form)
        collection_layout.addWidget(self._collection_form_host)
        layout.addWidget(self._collection_box)

        archive_box = QGroupBox("Archive folder")
        archive_layout = QVBoxLayout(archive_box)
        archive_note = QLabel(
            "MEDIA_ARCHIVE in media.env. Retired videos move here, keeping the same subfolders."
        )
        archive_note.setWordWrap(True)
        archive_layout.addWidget(archive_note)
        archive_row = QHBoxLayout()
        self._archive_edit = QLineEdit()
        self._archive_edit.setPlaceholderText("../collection-archive")
        self._archive_edit.textChanged.connect(self._archive_changed)
        _expand(self._archive_edit)
        archive_row.addWidget(self._archive_edit, 1)
        browse = QPushButton("Choose…")
        browse.clicked.connect(self._choose_archive)
        archive_row.addWidget(browse)
        archive_layout.addLayout(archive_row)
        self._archive_resolved = QLabel("")
        self._archive_resolved.setWordWrap(True)
        archive_layout.addWidget(_path_row(self._archive_resolved, self.reveal_archive_requested.emit, self))
        layout.addWidget(archive_box)

        env_box = QGroupBox("media.env")
        env_layout = QVBoxLayout(env_box)
        note = QLabel("Shell setup for this collection. MEDIA_ARCHIVE can be edited above.")
        note.setWordWrap(True)
        env_layout.addWidget(note)
        self._media_env = FitPlainTextEdit(read_only=True)
        env_layout.addWidget(self._media_env)
        layout.addWidget(env_box)
        return page

    def _build_folder_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel("Folder")
        heading.setProperty("heading", True)
        layout.addWidget(heading)
        self._folder_name = QLabel("")
        self._folder_name.setWordWrap(True)
        layout.addWidget(_path_row(self._folder_name, self.reveal_requested.emit, self))
        self._folder_summary = QLabel("")
        self._folder_summary.setWordWrap(True)
        layout.addWidget(self._folder_summary)
        folder_actions = QHBoxLayout()
        self._folder_add_file_button = QPushButton("Add File…")
        self._folder_add_file_button.clicked.connect(self.add_file_requested.emit)
        self._delete_folder_button = QPushButton("Delete Folder…")
        self._delete_folder_button.clicked.connect(self.delete_folder_requested.emit)
        folder_actions.addWidget(self._folder_add_file_button)
        folder_actions.addWidget(self._delete_folder_button)
        folder_actions.addStretch(1)
        layout.addLayout(folder_actions)
        files_box = QGroupBox("Videos in this folder")
        files_layout = QVBoxLayout(files_box)
        self._folder_files = QListWidget()
        self._folder_files.itemDoubleClicked.connect(self._folder_file_activated)
        files_layout.addWidget(self._folder_files)
        layout.addWidget(files_box)
        return page

    def _build_item_page(self) -> QGroupBox:
        item_box = QGroupBox("Video")
        item_form = QFormLayout(item_box)
        _wide_form(item_form)
        heading = QLabel("Video")
        heading.setProperty("heading", True)
        item_form.addRow(heading)
        self._rel_label = QLabel("Select a video")
        self._rel_label.setWordWrap(True)
        self._rel_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        item_form.addRow("file", _path_row(self._rel_label, self.reveal_requested.emit, self, button_attr=self))
        self._findings = QLabel("")
        self._findings.setWordWrap(True)
        item_form.addRow("status", self._findings)
        action_row = QWidget()
        action_layout = QHBoxLayout(action_row)
        action_layout.setContentsMargins(0, 0, 0, 0)
        self._archive_button = QPushButton("Archive Video…")
        self._archive_button.clicked.connect(self.archive_requested.emit)
        self._unarchive_button = QPushButton("Unarchive Video…")
        self._unarchive_button.clicked.connect(self.unarchive_requested.emit)
        self._replace_button = QPushButton("Replace Video…")
        self._replace_button.clicked.connect(self.replace_requested.emit)
        self._metadata_button = QPushButton("Refresh Metadata")
        self._metadata_button.clicked.connect(self.metadata_requested.emit)
        self._captions_button = QPushButton("Generate Captions")
        self._captions_button.clicked.connect(self.captions_requested.emit)
        self._preview_button = QPushButton("Preview")
        self._preview_button.clicked.connect(self.preview_requested.emit)
        self._delete_file_button = QPushButton("Delete File…")
        self._delete_file_button.clicked.connect(self.delete_file_requested.emit)
        action_layout.addWidget(self._unarchive_button)
        action_layout.addWidget(self._replace_button)
        action_layout.addWidget(self._metadata_button)
        action_layout.addWidget(self._preview_button)
        action_layout.addWidget(self._captions_button)
        action_layout.addWidget(self._archive_button)
        action_layout.addWidget(self._delete_file_button)
        action_layout.addStretch(1)
        item_form.addRow(action_row)
        self._item_form = item_form
        self._add_entry_field("logical_key")
        for key, label in ITEM_LEAD_FIELDS:
            self._add_entry_field(key, label)
        for key in ITEM_META_FIELDS:
            if key != "logical_key":
                self._add_entry_field(key)
        self._extra_box = QWidget()
        self._extra_form = QFormLayout(self._extra_box)
        self._extra_form.setContentsMargins(0, 0, 0, 0)
        _wide_form(self._extra_form)
        item_form.addRow("Other fields", self._extra_box)
        return item_box

    def _add_entry_field(self, key: str, label: str | None = None) -> None:
        if key in ENTRY_BLOCK_FIELDS:
            edit: QLineEdit | QPlainTextEdit = FitPlainTextEdit()
            edit.textChanged.connect(self._entry_changed)
        elif key in LONG_ENTRY_FIELDS:
            edit = FitPlainTextEdit(read_only=key in COMPUTED_ENTRY_FIELDS)
            if key not in COMPUTED_ENTRY_FIELDS:
                edit.textChanged.connect(self._entry_changed)
        else:
            edit = QLineEdit()
            if key in COMPUTED_ENTRY_FIELDS:
                edit.setReadOnly(True)
            else:
                edit.textChanged.connect(self._entry_changed)
        _expand(edit)
        self._entry_edits[key] = edit
        if key == "title":
            self._item_form.addRow(self._title_label(), edit)
        else:
            self._item_form.addRow(label or key, edit)

    def _title_label(self) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(QLabel("title"))
        button = QToolButton()
        button.setIcon(_info_icon(self))
        button.setToolTip(AI_HELP)
        button.setAccessibleName("About title, description, and tags")
        button.setAutoRaise(True)
        button.clicked.connect(self._show_ai_help)
        layout.addWidget(button)
        layout.addStretch(1)
        return row

    def _show_ai_help(self) -> None:
        QMessageBox.information(self, "Title, description, and tags", AI_HELP)

    def set_collection(self, collection: Collection | None) -> None:
        self.apply_pending()
        self._collection = collection
        self._rel = None
        self._folder = None
        if collection is None:
            self._show_mode(MODE_NONE)
            return
        self._load_collection()

    def show_collection(self, rows: list[MediaItem] | None = None) -> None:
        self.apply_pending()
        self._load_collection(rows)

    def _load_collection(self, rows: list[MediaItem] | None = None) -> None:
        self._rel = None
        self._folder = None
        self._loading = True
        if self._collection is None:
            self._show_mode(MODE_NONE)
            self._loading = False
            return
        self._collection_name.setText(f"{self._collection.name}\n{self._collection.path}")
        self._collection_summary.setText(_summary_text(rows or []))
        self._rebuild_collection()
        self._archive_edit.setText(self._collection.archive_value)
        self._refresh_archive_label()
        env = media_env_text(self._collection)
        self._media_env.setPlainText(env if env else "No media.env in this folder.")
        _fit_text_edits(self._collection_edits.values())
        self._media_env.schedule_fit()
        self._show_mode(MODE_COLLECTION)
        self._loading = False

    def show_folder(self, folder: str, rows: list[MediaItem] | None = None) -> None:
        self.apply_pending()
        self._rel = None
        self._folder = folder
        self._loading = True
        path = self._collection.path / folder if self._collection is not None else folder
        self._folder_name.setText(f"{folder}\n{path}")
        items = rows or []
        self._folder_summary.setText(_summary_text(items))
        self._folder_files.clear()
        for row in items:
            item = QListWidgetItem(f"{_file_name(row.rel)}    {row.status}")
            item.setData(Qt.UserRole, row.rel)
            item.setToolTip(row.rel)
            self._folder_files.addItem(item)
        self._show_mode(MODE_FOLDER)
        self._loading = False

    def show_item(self, rel: str | None, findings: list[str] | None = None, *, apply: bool = True) -> None:
        if apply:
            self.apply_pending()
        self._rel = rel
        self._folder = None
        self._loading = True
        if self._collection is None or rel is None:
            self._clear_entry()
            self._show_mode(MODE_NONE)
            self._loading = False
            return
        self._rel_label.setText(rel)
        self._findings.setText("\n".join(findings or []) or "ok")
        video_exists = (self._collection.path / rel).is_file()
        values = entry_values(self._collection, rel) if rel in self._collection.folder.entries else {}
        archived = (not video_exists) and bool(values.get("archived"))
        in_manifest = rel in self._collection.folder.entries
        missing_slot = (not video_exists) and in_manifest
        has_archive = archive_ready(self._collection)
        self._archive_button.setVisible(video_exists and has_archive)
        self._unarchive_button.setVisible(archived and has_archive)
        self._replace_button.setText("Add Video…" if missing_slot else "Replace Video…")
        self._replace_button.setVisible((video_exists and in_manifest) or missing_slot)
        self._metadata_button.setVisible(video_exists and in_manifest)
        self._preview_button.setVisible(video_exists)
        self._captions_button.setVisible(video_exists and in_manifest)
        if rel not in self._collection.folder.entries:
            self._clear_entry(keep_path=True)
            self._findings.setText("Not in media.yaml. Add it to edit metadata.")
            self._archive_button.setVisible(video_exists and has_archive)
            self._unarchive_button.setVisible(False)
            self._replace_button.setVisible(False)
            self._metadata_button.setVisible(False)
            self._preview_button.setVisible(video_exists)
            self._captions_button.setVisible(False)
            self._show_mode(MODE_ITEM)
            self._loading = False
            return
        values = entry_values(self._collection, rel)
        for key, widget in self._entry_edits.items():
            widget.setEnabled(True)
            _set_text(widget, _display(values.get(key)))
        self._rebuild_extra(extra_entry_fields(self._collection, rel))
        _fit_text_edits(self._entry_edits.values())
        _fit_text_edits(self._extra_entry_edits.values())
        self._show_mode(MODE_ITEM)
        self._loading = False

    def apply_pending(self) -> None:
        if self._loading or self._collection is None:
            return
        if self._mode == MODE_COLLECTION:
            self._collection_changed()
            self._archive_changed()
        elif self._mode == MODE_ITEM:
            self._entry_changed()

    def _show_mode(self, mode: str) -> None:
        self._mode = mode
        self._empty_label.setVisible(mode == MODE_NONE)
        self._collection_page.setVisible(mode == MODE_COLLECTION)
        self._folder_page.setVisible(mode == MODE_FOLDER)
        self._item_box.setVisible(mode == MODE_ITEM)

    def _folder_file_activated(self, item: QListWidgetItem) -> None:
        rel = item.data(Qt.UserRole)
        if rel:
            self.file_activated.emit(str(rel))

    def _rebuild_collection(self) -> None:
        while self._collection_form.rowCount():
            self._collection_form.removeRow(0)
        self._collection_edits = {}
        if self._collection is None:
            return
        values = collection_values(self._collection)
        for key in visible_collection_keys(self._collection):
            if key in LONG_COLLECTION_FIELDS:
                widget: QLineEdit | QPlainTextEdit = FitPlainTextEdit()
                widget.textChanged.connect(self._collection_changed)
            else:
                widget = QLineEdit()
                widget.textChanged.connect(self._collection_changed)
            _expand(widget)
            _set_text(widget, values.get(key, ""))
            self._collection_edits[key] = widget
            self._collection_form.addRow(key, widget)

    def _clear_entry(self, keep_path: bool = False) -> None:
        if not keep_path:
            self._rel_label.setText("Select a video")
            self._findings.setText("")
        for widget in self._entry_edits.values():
            _set_text(widget, "")
            widget.setEnabled(False)
        self._rebuild_extra({})

    def _rebuild_extra(self, extras: dict) -> None:
        while self._extra_form.rowCount():
            self._extra_form.removeRow(0)
        self._extra_entry_edits = {}
        if not extras:
            empty = QLabel("(none)")
            self._extra_form.addRow(empty)
            return
        for key, value in extras.items():
            if isinstance(value, dict):
                label = QLabel(_short(value))
                label.setWordWrap(True)
                self._extra_form.addRow(key, label)
                continue
            text = _display(value)
            if len(text) > 40:
                edit: QLineEdit | QPlainTextEdit = FitPlainTextEdit()
                edit.textChanged.connect(self._entry_changed)
            else:
                edit = QLineEdit(text)
                edit.textChanged.connect(self._entry_changed)
            _expand(edit)
            _set_text(edit, text)
            self._extra_entry_edits[key] = edit
            self._extra_form.addRow(key, edit)

    def _collection_changed(self) -> None:
        if self._loading or self._collection is None or self._mode != MODE_COLLECTION:
            return
        dirty = False
        current = collection_values(self._collection)
        for key, widget in self._collection_edits.items():
            text = _get_text(widget)
            previous = current.get(key, "")
            same = (
                _norm_block(text) == _norm_block(previous)
                if isinstance(widget, QPlainTextEdit)
                else text == previous
            )
            if same:
                continue
            set_collection_field(self._collection, key, text)
            dirty = True
        if dirty:
            self.changed.emit()

    def _archive_changed(self) -> None:
        if self._loading or self._collection is None or self._mode != MODE_COLLECTION:
            return
        text = self._archive_edit.text().strip()
        if text == self._collection.archive_value:
            self._refresh_archive_label()
            return
        set_media_archive(self._collection, text)
        self._refresh_archive_label()
        self.changed.emit()

    def _choose_archive(self) -> None:
        if self._collection is None:
            return
        start = archive_root(self._collection)
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Archive folder",
            str(start if start is not None else self._collection.path.parent),
        )
        if not chosen:
            return
        self._archive_edit.setText(chosen)
        self._archive_changed()

    def _refresh_archive_label(self) -> None:
        if self._collection is None:
            self._archive_resolved.setText("")
            return
        root = archive_root(self._collection)
        if root is None:
            self._archive_resolved.setText("No archive folder set.")
            return
        exists = "exists" if root.is_dir() else "folder is missing"
        self._archive_resolved.setText(f"{root}\n{exists}")

    def _entry_changed(self) -> None:
        if self._loading or self._collection is None or self._rel is None or self._mode != MODE_ITEM:
            return
        if self._rel not in self._collection.folder.entries:
            return
        dirty = False
        values = entry_values(self._collection, self._rel)
        for key, widget in self._entry_edits.items():
            if key in COMPUTED_ENTRY_FIELDS:
                continue
            text = _get_text(widget)
            previous = _display(values.get(key))
            if key in ENTRY_BLOCK_FIELDS or key in LONG_ENTRY_FIELDS:
                if _norm_block(text) == _norm_block(previous):
                    continue
            elif text == previous:
                continue
            set_entry_field(self._collection, self._rel, key, text)
            dirty = True
        extras = extra_entry_fields(self._collection, self._rel)
        for key, widget in self._extra_entry_edits.items():
            text = _get_text(widget)
            previous = _display(extras.get(key))
            if _norm_block(text) == _norm_block(previous):
                continue
            set_entry_field(self._collection, self._rel, key, text)
            dirty = True
        if dirty:
            self.changed.emit()


def _file_name(rel: str) -> str:
    return rel.rsplit("/", 1)[-1]


def _summary_text(rows: list[MediaItem]) -> str:
    if not rows:
        return "No videos in this view."
    problems = sum(1 for row in rows if row.problem)
    missing = sum(1 for row in rows if not row.video_exists)
    undiscovered = sum(1 for row in rows if not row.in_manifest)
    captions = sum(1 for row in rows if row.caption_status in ("missing", "stale"))
    return (
        f"{len(rows)} video{'s' if len(rows) != 1 else ''}, "
        f"{problems} problem{'s' if problems != 1 else ''}, "
        f"{missing} missing file{'s' if missing != 1 else ''}, "
        f"{undiscovered} not in media.yaml, "
        f"{captions} caption note{'s' if captions != 1 else ''}"
    )


def _path_row(label: QLabel, reveal, owner: QWidget, button_attr: DetailsEditor | None = None) -> QWidget:
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    button = QToolButton()
    button.setIcon(_find_icon(owner))
    button.setToolTip("Show in Finder")
    button.setAccessibleName("Show in Finder")
    button.setAutoRaise(True)
    button.clicked.connect(reveal)
    layout.addWidget(label, 1)
    layout.addWidget(button, 0, Qt.AlignTop)
    if button_attr is not None:
        button_attr._reveal_button = button
    return row


def _set_text(widget: QLineEdit | QPlainTextEdit, text: str) -> None:
    if isinstance(widget, QPlainTextEdit):
        if widget.toPlainText() != text:
            widget.setPlainText(text)
        return
    if widget.text() != text:
        widget.setText(text)


def _get_text(widget: QLineEdit | QPlainTextEdit) -> str:
    if isinstance(widget, QPlainTextEdit):
        return widget.toPlainText()
    return widget.text()


def _display(value: object) -> str:
    if value is None:
        return ""
    return str(value)


def _short(value: object) -> str:
    text = _display(value).replace("\n", " ")
    if len(text) > 120:
        return text[:117] + "..."
    return text


def _norm_block(text: str) -> str:
    return text.replace("\r\n", "\n").rstrip("\n")


def _info_icon(widget: QWidget) -> QIcon:
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    color = widget.palette().text().color() if widget.palette().text().color().isValid() else QColor("#333333")
    pen = QPen(color)
    pen.setWidth(1)
    painter.setPen(pen)
    painter.drawEllipse(QPointF(8, 8), 6.5, 6.5)
    painter.setFont(widget.font())
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "i")
    painter.end()
    return QIcon(pixmap)


def _find_icon(widget: QWidget) -> QIcon:
    icon = QIcon.fromTheme("edit-find")
    if not icon.isNull():
        return icon
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(widget.palette().text().color() if widget.palette().text().color().isValid() else QColor("#333333"))
    pen.setWidth(2)
    painter.setPen(pen)
    painter.drawEllipse(QPointF(6.5, 6.5), 4.0, 4.0)
    painter.drawLine(QPointF(9.5, 9.5), QPointF(13.5, 13.5))
    painter.end()
    return QIcon(pixmap)


def _wide_form(form: QFormLayout) -> None:
    form.setRowWrapPolicy(QFormLayout.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)


def _expand(widget: QWidget) -> None:
    widget.setSizePolicy(QSizePolicy.Expanding, widget.sizePolicy().verticalPolicy())
    widget.setMinimumWidth(240)


def _fit_text_edits(widgets) -> None:
    for widget in widgets:
        if isinstance(widget, FitPlainTextEdit):
            widget.schedule_fit()


class FitPlainTextEdit(QPlainTextEdit):
    """Multi-line field that fits its text, with a corner grip to resize."""

    def __init__(self, parent: QWidget | None = None, *, read_only: bool = False) -> None:
        super().__init__(parent)
        self.setReadOnly(read_only)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._user_height: int | None = None
        self._fitting = False
        self._fit_pending = False
        self._last_width = -1
        self._grip = _ResizeGrip(self)
        self.setMinimumHeight(self._line_height())

    def setPlainText(self, text: str) -> None:
        super().setPlainText(text)
        self._user_height = None
        self.schedule_fit()

    def schedule_fit(self) -> None:
        if self._fitting or self._fit_pending or self._user_height is not None:
            return
        self._fit_pending = True
        QTimer.singleShot(0, self._run_scheduled_fit)

    def _run_scheduled_fit(self) -> None:
        self._fit_pending = False
        if not isValid(self):
            return
        self.fit_to_text()

    def fit_to_text(self) -> None:
        if self._fitting:
            return
        self._fitting = True
        try:
            if self._user_height is not None:
                if self.height() != self._user_height:
                    self.setFixedHeight(self._user_height)
                self._last_width = self.width()
                return
            margin = int(self.document().documentMargin())
            # Wrap against the widget width so a flickering scrollbar cannot
            # change the measured text height and start another fit.
            width = max(self.width() - self.frameWidth() * 2 - margin * 2, 40)
            text = self.toPlainText() or " "
            content = self.fontMetrics().boundingRect(
                0,
                0,
                width,
                10000,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                text,
            ).height()
            chrome = self.height() - self.viewport().height()
            if chrome < 8:
                chrome = self.frameWidth() * 2 + margin * 2 + 4
            height = max(int(content + chrome + 6), self._line_height())
            if self.height() != height:
                self.setFixedHeight(height)
            for _ in range(12):
                if self.verticalScrollBar().maximum() == 0:
                    break
                height += 2
                self.setFixedHeight(height)
            self._last_width = self.width()
        finally:
            self._fitting = False
            if isValid(self):
                self._place_grip()

    def set_user_height(self, height: int) -> None:
        self._user_height = max(self._line_height(), height)
        self.setFixedHeight(self._user_height)
        self._place_grip()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_grip()
        # QPlainTextEdit.resizeEvent reports the viewport size, which changes
        # when the vertical scrollbar appears. Only a real widget-width change
        # needs another fit.
        width = self.width()
        if width == self._last_width:
            return
        self._last_width = width
        if not self._fitting:
            self.schedule_fit()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.schedule_fit()

    def _line_height(self) -> int:
        return self.fontMetrics().height() + 14

    def _place_grip(self) -> None:
        size = self._grip.width()
        self._grip.move(max(0, self.width() - size - 2), max(0, self.height() - size - 2))
        self._grip.raise_()


class _ResizeGrip(QWidget):
    def __init__(self, edit: FitPlainTextEdit) -> None:
        super().__init__(edit)
        self._edit = edit
        self._origin_y = 0
        self._origin_height = 0
        self.setFixedSize(14, 14)
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.setToolTip("Drag to resize")

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.palette().mid().color()
        pen = QPen(color)
        pen.setWidth(1)
        painter.setPen(pen)
        for offset in (4, 8, 12):
            painter.drawLine(self.width() - 2, offset, offset, self.height() - 2)
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._origin_y = int(event.globalPosition().y())
        self._origin_height = self._edit.height()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not event.buttons() & Qt.MouseButton.LeftButton:
            return
        delta = int(event.globalPosition().y()) - self._origin_y
        self._edit.set_user_height(self._origin_height + delta)
