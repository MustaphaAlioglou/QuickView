"""QuickView controls shared by Settings and Setup."""
import json
from string import Template
import sys

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

from qv.desktop import code_themes
from qv.desktop import theme


class Pairs(QGridLayout):
    """Two label/control pairs per row, keeping the keyboard order left to right."""
    def __init__(self):
        super().__init__()
        self.setColumnStretch(0, 1)
        self.setColumnStretch(1, 1)
        self.setHorizontalSpacing(32)
        self.setVerticalSpacing(5)

    def addRow(self, label, widget):
        row, column = divmod(self.count(), 2)
        field = QHBoxLayout()
        field.setSpacing(6)
        title = QLabel(label)
        title.setWordWrap(True)
        title.setBuddy(widget)
        field.addWidget(title, 1)
        field.addWidget(widget)
        self.addLayout(field, row, column)


class CheckBox(QCheckBox):
    def hitButton(self, point):
        # Include the focus ring and padding in the clickable target.
        return self.rect().contains(point)


class Switch(CheckBox):
    def __init__(self, value):
        super().__init__()
        self.numeric = isinstance(value, int)
        self.setChecked(value in (1, "on"))
        self.setFixedSize(42, 26)
        self.setCursor(Qt.PointingHandCursor)

    def currentData(self):
        return int(self.isChecked()) if self.numeric else self.currentText().lower()

    def currentText(self):
        return "On" if self.isChecked() else "Off"

    def paintEvent(self, event):
        c = self.window().control_colours
        painter = QPainter(self)
        painter.scale(self.width() / 42, self.height() / 26)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.42)
        if self.hasFocus():
            painter.setPen(QColor(c["text"]))
            painter.drawRoundedRect(1, 1, 40, 24, 12, 12)
        painter.setPen(Qt.NoPen)
        fill = QColor(c["active"] if self.isChecked() else c["scroll_handle"])
        painter.setBrush(fill.lighter(115) if self.underMouse() else fill)
        painter.drawRoundedRect(4, 4, 34, 18, 9, 9)
        painter.setBrush(QColor(c["on_active"] if self.isChecked() else theme.accent_ink(fill.name())))
        painter.drawEllipse(22 if self.isChecked() else 6, 6, 14, 14)


class Checks(QTreeWidget):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("Preview Support")
        self.setHeaderLabels(["Component", "Status"])
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.setMinimumHeight(245)

    def populate(self, rows, colours):
        self.clear()
        ok = theme.icon("circle-check", colours["ok"])
        warn = theme.icon("circle-alert", colours["warn"])
        for name, state in rows:
            item = QTreeWidgetItem(self, [name, state])
            item.setToolTip(0, name)
            item.setIcon(1, warn if state == "Unavailable" else ok)

    def filter_missing(self, missing):
        for row in range(self.topLevelItemCount()):
            item = self.topLevelItem(row)
            item.setHidden(missing and item.text(1) != "Unavailable")

    def text(self):
        return "\n".join(f"{item.text(0)}  ·  {item.text(1)}"
                         for item in (self.topLevelItem(i) for i in range(self.topLevelItemCount())))


STYLE = Template("""
QDialog#preferences, QWidget#page, QScrollArea { background: $bg; color: $text; }
QScrollArea { border: 1px solid transparent; }
QScrollArea:focus { border-color: $text_faint; }
QFrame#rail { background: $bg_alt; border-right: 1px solid $line; }
QFrame#header { background: $bg; border-bottom: 1px solid $line; }
QFrame#footer { background: $bg_alt; border-top: 1px solid $line; }
QLabel, QCheckBox { color: $text; background: transparent; }
QCheckBox { border: 1px solid transparent; border-radius: 4px; padding: 3px 4px; min-height: 16px; }
QCheckBox#integration { spacing: 0; padding: 4px; min-height: 14px; }
QCheckBox::indicator:unchecked { width: 12px; height: 12px; border: 1px solid $text_muted; border-radius: 3px; }
QCheckBox::indicator:unchecked:disabled { border-color: $line; }
QCheckBox:hover { background: $tree_hover; }
QLabel#heading { font-size: 20px; font-weight: 600; color: $text_bright; }
QLabel#section { color: $text_bright; font-weight: 600; font-size: 14px; }
QLabel#column { color: $text_soft; font-weight: 600; padding-bottom: 6px; }
QFrame#rule { background: $line; }
QLabel#note, QLabel#pending { color: $text_faint; font-size: 12px; }
QLabel#info { color: $text_soft; font-size: 12px; background: $bg_alt;
    border: 1px solid $line; border-radius: 6px; padding: 8px 10px; }
QLabel#status { color: $text; }
QListWidget, QTreeWidget, QPlainTextEdit { background: $bg_alt; alternate-background-color: $surface_alt;
    border-radius: $radius_btn; border: 1px solid $line; color: $text; selection-background-color: $sel_tree;
    selection-color: $accent_text; }
QListWidget#nav, QListWidget#results { border: none; outline: none; }
QListWidget::item { padding: 4px 9px; min-height: 21px; border: 1px solid transparent; border-radius: $radius_btn; }
QListWidget#nav::item { padding: 0 9px; min-height: 30px; }
QListWidget::item:hover { background: $tree_hover; }
QListWidget::item:selected, QTreeWidget::item:selected { background: $sel_tree; color: $accent_text; }
QListWidget:focus::item:selected { border-color: $text_faint; }
QTreeWidget::item { padding: 2px 8px; }
QHeaderView::section { background: $surface_head; color: $text_soft; border: none;
    padding: 6px 9px; font-weight: 600; }
QComboBox, QSpinBox, QKeySequenceEdit, QLineEdit#search {
    background: $surface_alt; color: $text; border: 1px solid $input_border; border-radius: $radius_btn;
    padding: 1px 7px; min-height: 22px; selection-color: $accent_text; selection-background-color: $sel_tree; }
QLineEdit#search { background: $bg; min-height: 24px; padding: 4px 9px; }
QKeySequenceEdit QLineEdit { background: $surface_alt; color: $text; border: 1px solid $input_border;
    border-radius: $radius_btn; padding: 2px 7px; }
QComboBox { padding-right: 0; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;
    background: transparent; border: none; width: 24px; }
QComboBox::down-arrow { image: url("$icons/chevron-down.svg"); width: 17px; height: 17px; }
QSpinBox { padding: 0px; min-height: 24px; max-height: 24px; }
QSpinBox::up-button, QSpinBox::down-button { subcontrol-origin: padding; background: transparent;
    border: none; width: 24px; height: 24px; }
QSpinBox::up-button { subcontrol-position: center right; }
QSpinBox::down-button { subcontrol-position: center left; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: $btn_hover; }
QSpinBox::up-arrow { image: url("$icons/plus.svg"); width: 15px; height: 15px; }
QSpinBox::down-arrow { image: url("$icons/minus.svg"); width: 15px; height: 15px; }
QComboBox:disabled, QSpinBox:disabled, QCheckBox:disabled, QPushButton:disabled { color: $text_muted; }
QComboBox:hover, QSpinBox:hover { border-color: $scroll_handle; }
QComboBox QAbstractItemView { background: $surface; color: $text; selection-background-color: $sel_tree;
    selection-color: $accent_text; border: 1px solid $border; }
QComboBox QAbstractItemView::item { padding: 0px 5px; min-height: 23px; }
QPushButton { background: $btn; color: $text; border: 1px solid transparent; border-radius: $radius_btn;
    min-height: 22px; padding: 2px 10px; }
QPushButton#primary { background: $active; color: $on_active; font-weight: 600; min-width: 60px; }
QPushButton#reset { background: transparent; color: $text_faint; }
QPushButton:hover, QPushButton#reset:hover, QPushButton:checked { background: $btn_hover; color: $text_bright; }
QPushButton:pressed, QPushButton#primary:hover { border-color: $text_bright; }
QPushButton:checked { background: $active; color: $on_active; }
QPushButton:focus, QPushButton#primary:focus, QPushButton#reset:focus, QComboBox:focus, QSpinBox:focus,
QCheckBox:focus, QKeySequenceEdit QLineEdit:focus, QLineEdit#search:focus, QPlainTextEdit:focus { border-color: $text_faint; }
QPushButton#demo { font-size: 18px; min-height: 200px; border-radius: 12px; background: $bg_alt; }
QPushButton#demo:checked { background: #1c1c1c; color: #ebebeb; }
""")


class ThemeBrowser(QDialog):
    """Search on demand, then choose one colour variant from a VSIX or JSON file."""
    def __init__(self, parent, target="shiki_theme"):
        super().__init__(parent)
        self.target = target
        self.setWindowTitle("App Themes" if target == "panel_theme" else "Syntax Themes")
        self.resize(590, 420)
        self.setObjectName("preferences")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        self.query = QLineEdit()
        self.query.setObjectName("search")
        self.query.setAccessibleName("Search Open VSX")
        self.query.setPlaceholderText("Search Open VSX  ·  Catppuccin, Nord, Dracula…")
        search = QPushButton("Search")
        search.setDefault(True)
        search.clicked.connect(lambda: self.run("search", self.query.text().strip()))
        row = QHBoxLayout()
        row.addWidget(self.query)
        row.addWidget(search)
        layout.addLayout(row)
        self.list = QListWidget()
        self.list.setAccessibleName("Themes")
        layout.addWidget(self.list, 1)
        self.status = QLabel("Search sends your query to Open VSX. Only theme colours are imported.")
        self.status.setObjectName("note")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        local = QPushButton("Import File")
        local.clicked.connect(self.import_file)
        actions.addWidget(local)
        actions.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.choose = QPushButton("Download")
        self.choose.setObjectName("primary")
        self.choose.setEnabled(False)
        self.choose.clicked.connect(self.pick)
        self.list.itemActivated.connect(self.pick)
        actions.addWidget(self.choose)
        layout.addLayout(actions)
        self.job = QProcess(self)
        self.job.finished.connect(self.complete)
        self.job.errorOccurred.connect(self.failed)
        self.finished.connect(lambda: self.job.kill())
        self.timeout = QTimer(self, singleShot=True, interval=20000)
        self.timeout.timeout.connect(self.job.kill)

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Theme", "", "VS Code Themes (*.vsix *.json *.jsonc)")
        if path:
            self.run("file", path)

    def run(self, action, value):
        if self.job.state() != QProcess.NotRunning:
            return
        self.searching = action == "search"
        self.list.clear()
        self.choose.setEnabled(False)
        self.status.setText("Searching Open VSX…" if self.searching else "Reading themes…")
        self.job.start(sys.executable, ["-IS", code_themes.__file__, action, value])
        self.timeout.start()

    def failed(self, error):
        if error == QProcess.FailedToStart:
            self.timeout.stop()
            self.status.setText("Could not start the theme reader.")

    def complete(self, rc, _status):
        self.timeout.stop()
        if rc:
            error = bytes(self.job.readAllStandardError()).decode(errors="replace").strip()
            self.status.setText(error[:200] or "Theme request timed out. Try again.")
            return
        rows = json.loads(bytes(self.job.readAllStandardOutput()))
        for row in rows:
            title, value = row if self.searching else (row["name"] + "  ·  " + row["type"].title(), row)
            item = QListWidgetItem(title, self.list)
            item.setData(Qt.UserRole, value)
        self.list.setCurrentRow(0)
        self.choose.setEnabled(bool(rows))
        self.choose.setText("Download" if self.searching else "Use Theme")
        if self.searching:
            self.status.setText("Choose a pack to see its variants." if rows else "No matching themes.")
        else:
            self.status.setText("Choose a variant to preview. Apply saves it locally.")

    def pick(self):
        if item := self.list.currentItem():
            value = item.data(Qt.UserRole)
            if self.searching:
                self.run("download", value)
            else:
                self.parent().use_theme(value, self.target)
                self.accept()
