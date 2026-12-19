#!/usr/bin/env python3
"""Standalone widget gallery for qt_bootstrap.

Run from the repository root:

    .venv/bin/python tvapp/examples/gallery.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tvapp.qt_bootstrap import COLORS, apply_theme, set_control_size, set_variant

SOLID = ("primary", "secondary", "success", "danger", "warning", "info", "light", "dark")
OUTLINE = tuple(f"outline-{name}" for name in SOLID)


class GalleryWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("qt_bootstrap gallery")
        self.resize(1100, 760)
        self._mode = "light"
        self._accent = COLORS["primary"]
        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self.setCentralWidget(self._build_body())
        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Light theme")

    def _build_actions(self) -> None:
        self.act_light = QAction("Light", self)
        self.act_light.triggered.connect(lambda: self._set_mode("light"))
        self.act_dark = QAction("Dark", self)
        self.act_dark.triggered.connect(lambda: self._set_mode("dark"))
        self.act_accent = QAction("Reset accent", self)
        self.act_accent.triggered.connect(self._reset_accent)
        self.act_quit = QAction("Quit", self)
        self.act_quit.triggered.connect(self.close)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(self.act_quit)
        theme_menu = self.menuBar().addMenu("Theme")
        theme_menu.addAction(self.act_light)
        theme_menu.addAction(self.act_dark)
        theme_menu.addSeparator()
        theme_menu.addAction(self.act_accent)
        help_menu = self.menuBar().addMenu("Help")
        about = QAction("About", self)
        about.triggered.connect(lambda: self.statusBar().showMessage("qt_bootstrap widget gallery"))
        help_menu.addAction(about)

    def _build_toolbar(self) -> None:
        bar = QToolBar("Gallery")
        bar.setMovable(False)
        bar.addAction(self.act_light)
        bar.addAction(self.act_dark)
        bar.addSeparator()
        accent = QComboBox()
        accent.addItems(["#0d6efd", "#6610f2", "#d63384", "#fd7e14", "#198754"])
        accent.currentTextChanged.connect(self._set_accent)
        bar.addWidget(QLabel(" Accent "))
        bar.addWidget(accent)
        self.addToolBar(bar)

    def _build_body(self) -> QWidget:
        tabs = QTabWidget()
        tabs.addTab(self._buttons_page(), "Buttons")
        tabs.addTab(self._forms_page(), "Forms")
        tabs.addTab(self._tables_page(), "Tables")
        tabs.addTab(self._lists_page(), "Lists")
        tabs.addTab(self._feedback_page(), "Feedback")
        return tabs

    def _buttons_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        solid = QGroupBox("Semantic variants")
        solid_row = QHBoxLayout(solid)
        for name in SOLID:
            button = QPushButton(name.title())
            set_variant(button, name)
            solid_row.addWidget(button)
        layout.addWidget(solid)

        outline = QGroupBox("Outline variants")
        outline_row = QHBoxLayout(outline)
        for name in OUTLINE:
            button = QPushButton(name.replace("outline-", "").title())
            set_variant(button, name)
            outline_row.addWidget(button)
        layout.addWidget(outline)

        sizes = QGroupBox("Sizes")
        size_row = QHBoxLayout(sizes)
        small = QPushButton("Small")
        set_variant(small, "primary")
        set_control_size(small, "sm")
        medium = QPushButton("Default")
        set_variant(medium, "primary")
        large = QPushButton("Large")
        set_variant(large, "primary")
        set_control_size(large, "lg")
        size_row.addWidget(small)
        size_row.addWidget(medium)
        size_row.addWidget(large)
        size_row.addStretch(1)
        layout.addWidget(sizes)

        states = QGroupBox("Default, tool, and disabled")
        state_row = QHBoxLayout(states)
        state_row.addWidget(QPushButton("Default"))
        tool = QToolButton()
        tool.setText("Tool button")
        set_variant(tool, "secondary")
        state_row.addWidget(tool)
        disabled = QPushButton("Disabled")
        set_variant(disabled, "primary")
        disabled.setEnabled(False)
        state_row.addWidget(disabled)
        disabled_outline = QPushButton("Disabled outline")
        set_variant(disabled_outline, "outline-primary")
        disabled_outline.setEnabled(False)
        state_row.addWidget(disabled_outline)
        state_row.addStretch(1)
        layout.addWidget(states)
        layout.addStretch(1)
        return page

    def _forms_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form_box = QGroupBox("Form inputs")
        form = QFormLayout(form_box)
        form.addRow("Line edit", QLineEdit("Course media"))
        placeholder = QLineEdit()
        placeholder.setPlaceholderText("Search key, title, or file")
        form.addRow("Placeholder", placeholder)
        readonly = QLineEdit("Computed value")
        readonly.setReadOnly(True)
        form.addRow("Read only", readonly)
        disabled = QLineEdit("Disabled")
        disabled.setEnabled(False)
        form.addRow("Disabled", disabled)
        combo = QComboBox()
        combo.addItems(["All", "Needs attention", "Archived"])
        form.addRow("Combo box", combo)
        form.addRow("Spin box", QSpinBox())
        double = QDoubleSpinBox()
        double.setValue(12.5)
        form.addRow("Double spin box", double)
        form.addRow("Text edit", QTextEdit("A short description."))
        form.addRow("Plain text", QPlainTextEdit("media.env stays read-only."))
        layout.addWidget(form_box)

        checks = QGroupBox("Checks and radios")
        check_layout = QVBoxLayout(checks)
        enabled = QCheckBox("Include archived videos")
        enabled.setChecked(True)
        check_layout.addWidget(enabled)
        off = QCheckBox("Show missing files")
        check_layout.addWidget(off)
        disabled_check = QCheckBox("Disabled checked")
        disabled_check.setChecked(True)
        disabled_check.setEnabled(False)
        check_layout.addWidget(disabled_check)
        radios = QHBoxLayout()
        first = QRadioButton("Name")
        first.setChecked(True)
        radios.addWidget(first)
        radios.addWidget(QRadioButton("Title"))
        disabled_radio = QRadioButton("Disabled")
        disabled_radio.setEnabled(False)
        radios.addWidget(disabled_radio)
        radios.addStretch(1)
        check_layout.addLayout(radios)
        layout.addWidget(checks)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def _tables_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        table = QTableWidget(6, 4)
        table.setHorizontalHeaderLabels(["Name", "Key", "Title", "Status"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        rows = [
            ("week01.mp4", "week01", "Welcome", "ok"),
            ("week02.mp4", "week02", "Setup", "ok"),
            ("week03.mp4", "week03", "Forms", "missing captions"),
            ("week04.mp4", "week04", "Tables", "archived"),
            ("week05.mp4", "week05", "Themes", "new"),
            ("week06.mp4", "week06", "Deploy", "ok"),
        ]
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        table.selectRow(1)
        layout.addWidget(table)
        return page

    def _lists_page(self) -> QWidget:
        splitter = QSplitter()
        tree = QTreeWidget()
        tree.setHeaderLabels(["Collection", "Status"])
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        root = QTreeWidgetItem(["SX64 Fall", ""])
        folder = QTreeWidgetItem(["Week 12", ""])
        folder.addChild(QTreeWidgetItem(["2026-11-16.m4v", "ok"]))
        folder.addChild(QTreeWidgetItem(["2026-11-17.m4v", "stale captions"]))
        root.addChild(folder)
        tree.addTopLevelItem(root)
        tree.expandAll()
        listing = QListWidget()
        listing.addItems(["Open repository", "Save", "Refresh", "Validate", "Archive"])
        listing.setCurrentRow(1)
        splitter.addWidget(tree)
        splitter.addWidget(listing)
        return splitter

    def _feedback_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        progress_box = QGroupBox("Progress")
        progress_layout = QVBoxLayout(progress_box)
        for name, value in (("primary", 35), ("success", 70), ("warning", 50), ("danger", 90)):
            bar = QProgressBar()
            bar.setValue(value)
            set_variant(bar, name)
            progress_layout.addWidget(QLabel(name.title()))
            progress_layout.addWidget(bar)
        layout.addWidget(progress_box)

        slider_box = QGroupBox("Slider")
        slider_layout = QVBoxLayout(slider_box)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setValue(40)
        slider_layout.addWidget(slider)
        disabled = QSlider(Qt.Orientation.Horizontal)
        disabled.setValue(20)
        disabled.setEnabled(False)
        slider_layout.addWidget(disabled)
        layout.addWidget(slider_box)
        layout.addStretch(1)
        return page

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        apply_theme(QApplication.instance(), mode=mode, accent=self._accent)
        self.statusBar().showMessage(f"{mode.title()} theme")

    def _set_accent(self, accent: str) -> None:
        self._accent = accent
        apply_theme(QApplication.instance(), mode=self._mode, accent=accent)
        self.statusBar().showMessage(f"{self._mode.title()} theme, accent {accent}")

    def _reset_accent(self) -> None:
        self._set_accent(COLORS["primary"])


def main() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = GalleryWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
