# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""The furniture the rich views share.

Every view that knows something about its file — a folder, an archive, a
source file, a JSON document — is laid out the same way: a stats bar along
the top (what it is, in numbers, and which way to look at it), the view
itself, an inspector down the right that can be folded away, and a status
line along the bottom. Building that once here keeps them looking like one
application rather than nine.

Nothing in this module reads a file. It is handed numbers and strings that
were worked out in the jail (or, for a folder, from a directory listing)
and only draws them.
"""

import html
import os
from string import Template

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QFrame, QGridLayout, QHeaderView, QHBoxLayout, QLabel,
    QMenu, QPushButton, QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate,
    QStackedLayout, QStyleOptionViewItem, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from qv.desktop.theme import ICONS, icon as control_icon, interface_style
from qv.preview import layout as preview_layout
from qv.preview.code_view import CodeView as CodeView
from qv.preview.image_views import ImageCanvas as ImageCanvas, ImageView as ImageView

SIDE_WIDTH = 270


class PinButton(QPushButton):
    def __init__(self):
        super().__init__()
        self.setObjectName("tocBtn")
        self.setFixedSize(24, 24)
        self.setCheckable(True)
        self.toggled.connect(self._label)
        self._label(False)

    def _label(self, checked):
        action = "Unpin Window" if checked else "Pin Window"
        self.setAccessibleName(action)
        self.setToolTip(action)


class Toast(QLabel):
    colours = {"success": "#12B886", "failure": "#E63B3B", "error": "#FFDA21",
               "followup": "#A88BFA", "info": "#1EACF8"}

    def __init__(self, panel):
        super().__init__(panel)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setTextFormat(Qt.PlainText)
        self.setAlignment(Qt.AlignCenter)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.hide)
        self.hide()
        panel.installEventFilter(self)

    def display(self, note, outcome, theme):
        from PySide6 import QtGui
        self.setAccessibleName(note)
        self.setStyleSheet(
            f"background: {theme['surface']}; color: {theme['text']};"
            f"border: 2px solid {self.colours[outcome]}; border-radius: 10px;"
            "padding: 8px 16px; font-size: 13px; font-weight: 600;")
        self._position()
        self.show()
        self.raise_()
        self.timer.start(4500 if outcome in ("error", "failure", "followup") else 2300)
        if hasattr(QtGui, "QAccessibleAnnouncementEvent") and QtGui.QAccessible.isActive():
            QtGui.QAccessible.updateAccessibility(QtGui.QAccessibleAnnouncementEvent(self, note))

    def _position(self):
        panel = self.parentWidget()
        text = " ".join(self.accessibleName().splitlines())
        available = max(1, panel.width() - 78)
        metrics = self.fontMetrics()
        wrap = metrics.horizontalAdvance(text) > available
        self.setWordWrap(wrap)
        self.setText(metrics.elidedText(text, Qt.ElideRight, 2 * available))
        width = available + 38 if wrap else self.sizeHint().width()
        self.resize(width, self.heightForWidth(width) if wrap else self.sizeHint().height())
        self.move((panel.width() - self.width()) // 2, panel.height() - self.height() - 42)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and not self.isHidden():
            self._position()
        return False

# What a file is, as the folder and archive breakdowns group it. Order is
# the order the legend lists them in when two are the same size.
CATEGORIES = (
    ("Images", "#7b8cf0"),
    ("Video", "#e0884a"),
    ("Audio", "#d9b44a"),
    ("Documents", "#b48ead"),
    ("Code", "#5ec4b6"),
    ("Data", "#e07a9a"),
    ("Archives", "#8fa1b3"),
    ("Folders", "#6aa0d8"),
    ("Other", "#6b6b73"),
)
CATEGORY_COLOUR = dict(CATEGORIES)

_DOC_EXT = {".pdf", ".epub", ".md", ".markdown", ".rst", ".txt", ".doc",
            ".docx", ".odt", ".rtf", ".pages", ".tex", ".ppt", ".pptx",
            ".odp", ".key"}
_DATA_EXT = {".json", ".jsonl", ".csv", ".tsv", ".xml", ".yaml", ".yml",
             ".toml", ".sqlite", ".db", ".parquet", ".xls", ".xlsx", ".ods",
             ".ini", ".conf", ".cfg"}
_CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".rs", ".go", ".c", ".h",
             ".cpp", ".hpp", ".cc", ".java", ".kt", ".swift", ".rb", ".pl",
             ".lua", ".sh", ".bash", ".zsh", ".fish", ".php", ".cs", ".sql",
             ".html", ".htm", ".css", ".scss", ".vue", ".svelte", ".zig",
             ".nim", ".dart", ".r", ".m", ".mm", ".el", ".clj", ".hs",
             ".ex", ".exs", ".erl", ".ml", ".scala", ".nix"}
_ARCHIVE_EXT = {".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".xz", ".bz2",
                ".zst", ".lz", ".lzma", ".iso", ".deb", ".rpm", ".cab",
                ".jar", ".apk", ".appimage", ".dmg"}


def category_of(name: str, mime: str = "", is_dir: bool = False) -> str:
    """Which breakdown bucket a file falls in, from its name and mime type."""
    if is_dir:
        return "Folders"
    ext = os.path.splitext(name)[1].lower()
    if mime.startswith("image/"):
        return "Images"
    if mime.startswith("video/"):
        return "Video"
    if mime.startswith("audio/"):
        return "Audio"
    if ext in _ARCHIVE_EXT:
        return "Archives"
    if ext in _DATA_EXT:
        return "Data"
    if ext in _DOC_EXT or mime in ("application/pdf", "application/epub+zip"):
        return "Documents"
    if ext in _CODE_EXT or mime.startswith("text/x-"):
        return "Code"
    if mime.startswith("text/"):
        return "Documents"
    return "Other"


def archive_folders(rows):
    """Bound the additional tree nodes implied by member names, or use a flat list."""
    folders = set()
    for name, _, is_dir, *_ in rows:
        if name.count("/") > 64:
            return None
        parts = tuple(p for p in name.split("/") if p not in ("", "."))
        if not is_dir:
            parts = parts[:-1]
        while parts and parts not in folders:
            folders.add(parts)
            if len(folders) > 5000:
                return None
            parts = parts[:-1]
    return folders


def human_size(n) -> str:
    if not isinstance(n, (int, float)):
        return ""
    for unit in ("bytes", "kB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            if unit == "bytes":
                return f"{int(n)} bytes"
            return f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
        n /= 1000


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}" + ("" if n == 1 else "s")


STYLE = Template("""
    #infoBar { background-color: $bg; border-bottom: 1px solid $line; }
    #infoIcon {
        background-color: $surface; border: 1px solid $line;
        border-radius: 7px;
    }
    #statCap { color: $text_muted; font-size: 10px; }
    #statVal { color: $text_bright; font-size: 13px; font-weight: 600; }
    #statSep { background-color: $line; }
    #seg {
        background-color: $surface; border: 1px solid $line;
        border-radius: 14px;
    }
    #seg QPushButton {
        background: transparent; color: $text_faint; border: 1px solid transparent;
        border-radius: 11px; padding: 2px 12px; font-size: 12px;
        font-weight: 600;
    }
    #seg QPushButton:hover { color: $text; }
    #seg QPushButton:checked { background-color: $accent; color: $accent_text; }
    QComboBox {
        background: $btn; color: $text; border: 1px solid $line;
        border-radius: $radius_btn; padding: 4px 8px; font-size: 12px;
    }
    QComboBox:hover { background: $btn_hover; }
    QComboBox:focus { border-color: $accent; }
    QComboBox::drop-down { width: 22px; border: none; }
    QComboBox::down-arrow { image: url("@chevron@"); width: 14px; height: 14px; }
    QComboBox#archiveType, QComboBox#archiveEncoding, QComboBox#viewMode {
        padding: 5px 22px 5px 10px; border-radius: 8px;
    }
    QTreeWidget::item:selected, QListWidget::item:selected { background: $sel_tree; color: $accent_text; }
    QComboBox QAbstractItemView::item { padding: 6px 10px; min-height: 18px; }
    #gallerySize { min-width: 42px; border-radius: 8px; padding: 3px 7px; }
    #zoomTools QPushButton { background: $btn; color: $text; border-radius: 7px; padding: 4px 10px; }
    #zoomTools QPushButton:hover { background: $btn_hover; }
    #zoomTools QSlider::groove:horizontal { background: $line; height: 4px; border-radius: 2px; }
    #zoomTools QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
    #zoomTools QSlider::handle:horizontal { width: 12px; margin: -4px 0; border-radius: 6px; background: $accent; }
    #fontSample { border: 1px solid $line; border-radius: 8px; padding: 9px 12px; background: $bg_alt; color: $text; }
    #fontSample:focus { border-color: $accent; }
    QComboBox QAbstractItemView {
        background: $bg; color: $text; border: none;
        selection-background-color: $accent; selection-color: $accent_text;
    }
    #rangeMinimum, #rangeMaximum, #databasePager, #distribution, #splitSource {
        background: $btn; color: $text; border: 1px solid $line;
        border-radius: $radius_btn; padding: 3px 6px;
    }
    #databasePager:disabled { color: $text_faint; }
    #distribution:checked, #splitSource:checked { background: $sel_tree; color: $accent_text; }
    #rangeMinimum:focus, #rangeMaximum:focus, #distribution:focus, #splitSource:focus {
        border-color: $text_dim;
    }
    QProgressBar#dataProgress { color: $text; background: $line; text-align: center;
        border: none; border-radius: 3px; min-height: 16px; font-size: 11px; }
    QProgressBar#dataProgress::chunk { background: $sel_tree; border-radius: 3px; }
    QTreeWidget#dataTree { alternate-background-color: $bg_alt; }
    #barBtn {
        background-color: $btn; color: $text_soft;
        border: 1px solid $line; border-radius: 7px;
        font-size: 13px; padding: 0;
    }
    #barBtn:hover { background-color: $btn_hover; }
    #barBtn:checked { background-color: $btn_hover; color: $text_bright; }

    #banner { border-bottom: 1px solid $line; }
    #banner[kind="warn"] { background-color: $warn_bg; }
    #banner[kind="info"] { background-color: $bg_alt; }
    #banner QLabel { color: $text; font-size: 12px; }
    #bannerNote { color: $text_faint; }

    #statusBar { background-color: $bg; border-top: 1px solid $line; }
    #statusBar QLabel { color: $text_faint; font-size: 11px; }
    #statusBar QPushButton {
        background: $btn; color: $text; border: none; border-radius: 4px;
        padding: 2px 9px; font-size: 11px;
    }
    #statusBar QPushButton:hover { background: $btn_hover; }
    #statusSep { background-color: $line; }

    #inspector { background-color: $bg_alt; border: none;
                 border-left: 1px solid $line; }
    #inspBody { background-color: $bg_alt; }
    #inspHead { color: $text_soft; font-size: 12px; font-weight: 600; border: none;
        padding: 2px 0; text-align: left; background: transparent; }
    #inspHead:hover, #inspHead:focus { color: $text_bright; background: $btn_hover; }
    #inspectorDivider { background: $bg_alt; }
    #inspectorDivider:hover, #inspectorDivider:focus { background: $active; }
    #statBadge { background: $surface_head; color: $text; border: 1px solid $line;
        border-radius: 8px; padding: 3px 7px; font-size: 11px; }
    #inspNote { color: $text_muted; font-size: 11px; }
    #inspKey { color: $text_faint; font-size: 12px; }
    #inspVal { color: $text_bright; font-size: 12px; font-weight: 600; }
    #inspBig { color: $text_bright; font-size: 22px; font-weight: 700; }
    #inspSub { color: $text_faint; font-size: 11px; }
    #inspRule { background-color: $line; }
    #inspCard {
        background-color: $surface; border-radius: 6px;
        color: $text_faint; font-size: 11px; padding: 7px 9px;
    }
    #inspField {
        background-color: $bg; border: 1px solid $line; border-radius: 6px;
        color: $text; font-family: monospace; font-size: 11px;
        padding: 6px 8px;
    }
    #inspItem { background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 0; }
    #inspItem:focus { border-color: $text_dim; }
    #inspItem:hover { background-color: $tree_hover; }
    #inspItem QLabel { background: transparent; }
    #inspBadge {
        background-color: $surface; color: $text_faint; border-radius: 4px;
        font-family: monospace; font-size: 10px; font-weight: 700;
    }
    #inspSym { color: $text; font-size: 12px; }
    #inspLine { color: $text_muted; font-size: 11px; }
    #inspCopy, #inspAction {
        background-color: $btn; border: 1px solid $line; border-radius: 6px;
        color: $text_soft; padding: 0;
    }
    #inspAction { min-height: 26px; font-size: 12px; color: $text; }
    #inspCopy:hover, #inspAction:hover, #inspAction:focus { background-color: $btn_hover; }
    #inspAction:pressed { background-color: $accent; color: $accent_text; }
    #inspAction:disabled { background: $surface; color: $text_faint; }
    #seg QPushButton:focus, #barBtn:focus, #inspAction:focus, #inspCopy:focus {
        border-color: $text_dim;
    }
""".replace("@chevron@", str(ICONS / "chevron-down.svg")))


class Segmented(QFrame):
    """Show exclusive view buttons, or the same choices in a compact menu."""

    def __init__(self, buttons, activate):
        super().__init__()
        self._row = QFrame()
        self._row.setObjectName("seg")
        lay = QHBoxLayout(self._row)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        group = QButtonGroup(self)
        for btn in buttons:
            btn.setCheckable(True)
            group.addButton(btn)
            lay.addWidget(btn)
        group.buttonClicked.connect(lambda button: activate(button.text()))

        self.picker = QComboBox()
        self.picker.setObjectName("viewMode")
        self.picker.setAccessibleName("View")
        self.picker.textActivated.connect(activate)
        stack = QStackedLayout(self)
        stack.addWidget(self._row)
        stack.addWidget(self.picker)

    def fit(self):
        self.layout().setCurrentWidget(
            self.picker if self.picker.count() > 6 or self.width() < self._row.sizeHint().width() else self._row)

    def resizeEvent(self, event):
        self.fit()
        super().resizeEvent(event)

    def event(self, event):
        # Let Qt navigate the button group before file navigation takes the arrows.
        if event.type() == QEvent.ShortcutOverride and self.window().testAttribute(Qt.WA_KeyboardFocusChange):
            keys = (Qt.Key_Left, Qt.Key_Right)
            if self.picker.hasFocus():
                keys += (Qt.Key_Up, Qt.Key_Down, Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter)
            if event.key() in keys:
                event.accept()
                return True
        return super().event(event)


class InfoBar(QFrame):
    """The stats strip: an icon, a row of captioned numbers, then controls."""

    def __init__(self, icon_name: str):
        super().__init__()
        self.setObjectName("infoBar")
        self.metadata = "classic"
        self.setFixedHeight(52)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(0)
        icon = QLabel()
        icon.setObjectName("infoIcon")
        icon.setFixedSize(30, 30)
        icon.setAlignment(Qt.AlignCenter)
        themed = icon_name if isinstance(icon_name, QIcon) else QIcon.fromTheme(icon_name)
        if themed.isNull():
            themed = QIcon.fromTheme("text-x-generic")
        icon.setPixmap(themed.pixmap(18, 18))
        lay.addWidget(icon, 0, Qt.AlignVCenter)
        lay.addSpacing(14)
        self._cells = QHBoxLayout()
        self._cells.setSpacing(12)
        self._stats = []
        self._icon = icon
        lay.addLayout(self._cells)
        lay.addStretch(1)
        self._controls = QHBoxLayout()
        self._controls.setSpacing(8)
        lay.addLayout(self._controls)

    def configure(self, prefs, colours):
        self.metadata = prefs.get("metadata", "classic")
        self._icon.setVisible(prefs.get("show_icons") != "off")
        accent = prefs.get("format_accents") == "on"
        self._icon.setStyleSheet(f"border: 2px solid {colours['accent']};" if accent else "")
        self.setFixedHeight({"compact": 42, "spacious": 64}.get(prefs.get("density"), 52))

    def set_stats(self, stats):
        """stats: [(caption, value)] or [(caption, value, colour)]."""
        while self._cells.count():
            item = self._cells.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._stats.clear()
        captions = []
        for i, stat in enumerate(s for s in stats if s and s[1] not in (None, "")):
            captions.append(f"{stat[0]}  {stat[1]}")
            if self.metadata == "hidden":
                continue
            if self.metadata == "badges":
                badge = QLabel(captions[-1])
                badge.setTextFormat(Qt.PlainText)
                badge.setObjectName("statBadge")
                self._cells.addWidget(badge, 0, Qt.AlignVCenter)
                self._stats.append((badge, None))
                continue
            sep = None
            if i:
                sep = QFrame()
                sep.setObjectName("statSep")
                sep.setFixedSize(1, 26)
                self._cells.addWidget(sep, 0, Qt.AlignVCenter)
            cell = QVBoxLayout()
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(1)
            cap = QLabel(stat[0])
            cap.setObjectName("statCap")
            cap.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            val = QLabel(str(stat[1]))
            val.setObjectName("statVal")
            val.setTextFormat(Qt.PlainText)
            val.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            if len(stat) > 2 and stat[2]:
                val.setStyleSheet(f"color: {stat[2]};")
            cell.addWidget(cap)
            cell.addWidget(val)
            holder = QWidget()
            holder.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            holder.setLayout(cell)
            self._cells.addWidget(holder, 0, Qt.AlignVCenter)
            self._stats.append((holder, sep))
        self.setAccessibleDescription(" · ".join(captions))
        self._icon.setToolTip("\n".join(captions))
        self._fit_stats()

    def _fit_stats(self):
        # Reserve controls at their natural widths, then fit whole cells.
        # All values remain available via the file icon on a narrow screen.
        remaining = (self.contentsRect().width() - self.layout().contentsMargins().left() * 2
                     - self._icon.width() - 14 - self._controls.sizeHint().width() - 12)
        for holder, separator in self._stats:
            remaining -= holder.sizeHint().width() + (25 if separator else 0)
            holder.setVisible(remaining >= 0)
            if separator:
                separator.setVisible(remaining >= 0)

    def event(self, event):
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest, QEvent.Show) and hasattr(self, "_controls"):
            self._fit_stats()
        return super().event(event)

    def add_control(self, widget):
        self._controls.addWidget(widget, 0, Qt.AlignVCenter)

    def add_button(self, text: str, tip: str, checkable: bool = False,
                   first: bool = False):
        btn = QPushButton(text)
        btn.setObjectName("barBtn")
        btn.setAccessibleName(tip)
        btn.setToolTip(tip)
        btn.setFixedSize(30, 26)
        btn.setCheckable(checkable)
        if first:
            self._controls.insertWidget(0, btn, 0, Qt.AlignVCenter)
        else:
            self.add_control(btn)
        return btn


class Banner(QFrame):
    """One line across the top of a view: a warning, or a note."""

    def __init__(self):
        super().__init__()
        self.setObjectName("banner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 7, 14, 7)
        self._icon = QLabel()
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._note = QLabel()
        self._note.setObjectName("bannerNote")
        lay.addWidget(self._icon)
        lay.addSpacing(6)
        lay.addWidget(self._text, 1)
        lay.addWidget(self._note)
        self.hide()

    def show_message(self, text: str, kind: str = "info", note: str = ""):
        self.setProperty("kind", kind)
        self.style().unpolish(self)
        self.style().polish(self)
        name = "dialog-warning" if kind == "warn" else "dialog-information"
        self._icon.setPixmap(QIcon.fromTheme(name).pixmap(16, 16))
        self._text.setText(text)
        self._note.setText(note)
        self.show()


class StatusBar(QFrame):
    """The bottom line: counts on the left, totals on the right."""

    HEIGHT = 28

    def __init__(self):
        super().__init__()
        self.setObjectName("statusBar")
        self.setFixedHeight(self.HEIGHT)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(10)
        self._lay = QHBoxLayout()
        self._lay.setSpacing(10)
        self._lay.addStretch(1)
        row.addLayout(self._lay, 1)

    def set_parts(self, left=(), right=()):
        while self._lay.count():
            item = self._lay.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        self.parts = []
        self.setToolTip("  ·  ".join(str(p) for p in (*left, *right) if p))

        def add(parts):
            for i, part in enumerate(p for p in parts if p):
                sep = None
                if i:
                    sep = QFrame()
                    sep.setObjectName("statusSep")
                    sep.setFixedSize(1, 12)
                    self._lay.addWidget(sep, 0, Qt.AlignVCenter)
                label = QLabel(part)
                label.setTextFormat(Qt.RichText)
                label.setMinimumWidth(0)
                label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                label.setMaximumWidth(label.sizeHint().width() + 2)
                self._lay.addWidget(label, label.maximumWidth())
                self.parts.append((label, sep))

        add(left)
        self._lay.addStretch(1)
        add(right)
        self._fit()
        self.setVisible(bool(left or right))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        if not getattr(self, "parts", None):
            return
        remaining = self.width() - 42
        for i in dict.fromkeys((0, len(self.parts) - 1, *range(len(self.parts)))):
            label, sep = self.parts[i]
            cost = label.maximumWidth() + (21 if sep else 10)
            visible = remaining >= cost
            label.setVisible(visible)
            if sep:
                sep.setVisible(visible)
            if visible:
                remaining -= cost
        for (previous, _), (label, sep) in zip(self.parts, self.parts[1:]):
            if sep:
                sep.setVisible(not previous.isHidden() and not label.isHidden())


class Bar(QWidget):
    """A thin horizontal meter, for counts in a list."""

    def __init__(self, fraction: float, colour: str, track: str, height: int = 4):
        super().__init__()
        self._f = max(0.0, min(float(fraction), 1.0))
        self._colour = QColor(colour)
        self._track = QColor(track)
        self.setFixedHeight(height + 4)
        self.setMinimumWidth(40)
        self._h = height

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        y = (self.height() - self._h) / 2
        r = self._h / 2
        p.setBrush(self._track)
        p.drawRoundedRect(QRectF(0, y, self.width(), self._h), r, r)
        if self._f > 0:
            p.setBrush(self._colour)
            w = max(self.width() * self._f, self._h)
            p.drawRoundedRect(QRectF(0, y, w, self._h), r, r)
        p.end()


class StackBar(QWidget):
    """Proportions of a whole, side by side in one rounded bar."""

    def __init__(self, parts, track: str):
        super().__init__()
        self._parts = [(max(float(v), 0.0), QColor(c)) for v, c in parts]
        self._track = QColor(track)
        self.setFixedHeight(10)

    def paintEvent(self, _event):
        total = sum(v for v, _c in self._parts)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        rect = QRectF(0, 1, self.width(), 8)
        p.setBrush(self._track)
        p.drawRoundedRect(rect, 4, 4)
        if total > 0:
            p.setClipRect(rect)
            from PySide6.QtGui import QPainterPath
            path = QPainterPath()
            path.addRoundedRect(rect, 4, 4)
            p.setClipPath(path)
            x = 0.0
            gap = 2.0
            for value, colour in self._parts:
                w = self.width() * value / total
                if w <= 0:
                    continue
                p.setBrush(colour)
                p.drawRect(QRectF(x, 1, max(w - gap, 1.5), 8))
                x += w
        p.end()


def _item(name, value, callback):
    """Use a native button only for rows that can be activated."""
    if callback is None:
        return QWidget()
    row = QPushButton()
    row.setObjectName("inspItem")
    row.setAccessibleName(name)
    row.setAccessibleDescription(str(value))
    row.setCursor(Qt.PointingHandCursor)
    row.setMinimumHeight(24)
    row.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    # Do not pass Qt's checked state to callbacks that capture a line or path.
    row.clicked.connect(lambda: callback())
    return row


class FitLabel(QLabel):
    """Keep the full text available when a label has to shrink."""

    def __init__(self, text):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text):
        self.setAccessibleName(text)
        self.setToolTip(f"<qt>{html.escape(text)}</qt>" if "<" in text else text)
        self._fit()

    def _fit(self):
        super().setText(self.fontMetrics().elidedText(
            self.accessibleName(), Qt.ElideMiddle, self.contentsRect().width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class Inspector(QScrollArea):
    """The right-hand panel: titled sections of facts about the file."""

    def __init__(self, theme: dict):
        super().__init__()
        self.setObjectName("inspector")
        self.theme = theme
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFixedWidth(SIDE_WIDTH)
        self.setFrameShape(QFrame.NoFrame)
        self._body = QWidget()
        self._body.setObjectName("inspBody")
        self._lay = QVBoxLayout(self._body)
        self._lay.setContentsMargins(16, 14, 16, 14)
        self._lay.setSpacing(6)
        self._lay.addStretch(1)
        self.setWidget(self._body)
        self._section_layout = None
        self._sections = 0

    def clear(self):
        while self._lay.count():
            item = self._lay.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._lay.addStretch(1)
        self._sections = 0
        self._section_layout = None

    def _add(self, widget):
        if self._section_layout is not None:
            self._section_layout.addWidget(widget)
        else:
            self._lay.insertWidget(self._lay.count() - 1, widget)
        return widget

    def _row(self, left, right=None, margins=(0, 1, 0, 1)):
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(*margins)
        lay.setSpacing(8)
        lay.addWidget(left, 1)
        if right is not None:
            lay.addWidget(right)
        return self._add(row)

    def section(self, title: str, note: str = ""):
        self._section_layout = None
        if self._sections:
            self._lay.insertSpacing(self._lay.count() - 1, 8)
            rule = QFrame()
            rule.setObjectName("inspRule")
            rule.setFixedHeight(1)
            self._add(rule)
            self._lay.insertSpacing(self._lay.count() - 1, 8)
        self._sections += 1
        head = QPushButton("▾")
        label = QLabel(title, head)
        label.setTextFormat(Qt.PlainText)
        label.setAttribute(Qt.WA_TransparentForMouseEvents)
        label.setObjectName("inspHead")
        layout = QHBoxLayout(head)
        layout.setContentsMargins(17, 0, 0, 0)
        layout.addWidget(label)
        head.setMinimumHeight(label.sizeHint().height() + 4)
        head.setAccessibleName(title)
        head.setAutoDefault(False)
        head.setCheckable(True)
        head.setChecked(True)
        head.setObjectName("inspHead")
        right = None
        if note:
            right = QLabel(note)
            right.setObjectName("inspNote")
        self._row(head, right, margins=(0, 0, 0, 4))
        group = self._add(QWidget())
        self._section_layout = QVBoxLayout(group)
        self._section_layout.setContentsMargins(0, 0, 0, 0)
        self._section_layout.setSpacing(self._lay.spacing())
        head.toggled.connect(group.setVisible)
        head.toggled.connect(lambda on: head.setText("▾" if on else "▸"))

    def kv(self, key: str, value, colour: str = None):
        k = QLabel(key)
        k.setObjectName("inspKey")
        v = FitLabel(str(value))
        v.setObjectName("inspVal")
        v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if colour:
            v.setStyleSheet(f"color: {colour};")
        row = self._row(k, v)
        row.layout().setStretch(0, 0)
        row.layout().setStretch(1, 1)

    def big(self, value: str, sub: str = ""):
        v = FitLabel(value)
        v.setObjectName("inspBig")
        self._add(v)
        if sub:
            s = QLabel(sub)
            s.setObjectName("inspSub")
            s.setWordWrap(True)
            self._add(s)

    def bars(self, rows, colour: str = None):
        """rows: [(label, count)]; the largest is drawn in the accent."""
        rows = [r for r in rows if r]
        if not rows:
            return
        top = max((r[1] for r in rows), default=0) or 1
        colour = colour or self.theme["accent"]
        for label, count in rows:
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 1, 0, 1)
            lay.setSpacing(10)
            name = FitLabel(label)
            name.setObjectName("inspVal" if count == top else "inspKey")
            name.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            name.setFixedWidth(84)
            lay.addWidget(name)
            lay.addWidget(Bar(count / top, colour if count == top
                              else self.theme["text_muted"],
                              self.theme["line"]), 1)
            num = QLabel(f"{count:,}")
            num.setObjectName("inspVal")
            num.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            num.setMinimumWidth(36)
            lay.addWidget(num)
            self._add(row)

    def stack(self, rows):
        """rows: [(label, amount, shown, colour)], a breakdown of a whole."""
        rows = [r for r in rows if r[1] > 0]
        if not rows:
            return
        self._add(StackBar([(r[1], r[3]) for r in rows], self.theme["line"]))
        self._lay.insertSpacing(self._lay.count() - 1, 4)
        for label, _amount, shown, colour in rows:
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {colour}; font-size: 10px;")
            dot.setFixedWidth(14)
            name = QLabel(label)
            name.setObjectName("inspKey")
            val = QLabel(shown)
            val.setObjectName("inspVal")
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 1, 0, 1)
            lay.setSpacing(6)
            lay.addWidget(dot)
            lay.addWidget(name, 1)
            lay.addWidget(val)
            self._add(row)

    def items(self, rows):
        """rows: [(QIcon or None, name, value, callback or None)]."""
        for icon, name, value, callback in rows:
            row = _item(name, value, callback)
            lay = QHBoxLayout(row)
            lay.setContentsMargins(2, 2, 2, 2)
            lay.setSpacing(8)
            if icon is not None:
                pic = QLabel()
                pic.setPixmap(icon.pixmap(16, 16))
                pic.setFixedWidth(18)
                lay.addWidget(pic)
            label = FitLabel(name)
            label.setObjectName("inspVal")
            val = QLabel(value)
            val.setObjectName("inspKey")
            lay.addWidget(label, 1)
            lay.addWidget(val)
            self._add(row)

    def symbols(self, rows):
        """rows: [(badge, name, right, level, callback)] — an outline."""
        for badge, name, right, level, callback in rows:
            row = _item(name, right, callback)
            lay = QHBoxLayout(row)
            lay.setContentsMargins(2 + 14 * min(level, 4), 1, 2, 1)
            lay.setSpacing(8)
            kind, symbol = {"§": ("Section", "layers"), "f": ("Function", "code-xml"),
                            "F": ("Function", "code-xml"),
                            "C": ("Class", "blocks"), "N": ("Namespace", "folder")}.get(
                                badge, ("Symbol", "file-text"))
            tag = QLabel()
            tag.setObjectName("inspBadge")
            tag.setToolTip(kind)
            tag.setPixmap(control_icon(symbol, self.theme["text"]).pixmap(14))
            tag.setFixedSize(20, 20)
            row.setAccessibleDescription(f"{kind} {right}")
            row.setToolTip(html.escape(f"{kind} · {name}  {right}"))
            tag.setAlignment(Qt.AlignCenter)
            label = FitLabel(name)
            label.setObjectName("inspSym")
            num = QLabel(str(right))
            num.setObjectName("inspLine")
            lay.addWidget(tag)
            lay.addWidget(label, 1)
            lay.addWidget(num)
            self._add(row)

    def card(self, text: str):
        label = QLabel(text)
        label.setObjectName("inspCard")
        label.setWordWrap(True)
        self._add(label)

    def field(self, text: str, on_copy):
        """A monospaced value with a copy button: a path, a selector."""
        box = FitLabel(text)
        box.setObjectName("inspField")
        box.setTextInteractionFlags(Qt.TextSelectableByMouse)
        btn = QPushButton()
        btn.setIcon(control_icon("copy", self.theme["text"]))
        btn.setAccessibleName("Copy")
        btn.setObjectName("inspCopy")
        btn.setFixedSize(30, 28)
        btn.setToolTip("Copy")

        btn.clicked.connect(on_copy)
        self._row(box, btn)

    def file_actions(self, actions, open_menu):
        row = self._add(QWidget())
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setSpacing(6)
        # Keep long action names readable at narrow sidebar widths.
        available = (self.width() - 54) // 2
        font = QFont(self.font())
        font.setPixelSize(12)
        from PySide6.QtGui import QFontMetrics
        metrics = QFontMetrics(font)
        index = 0
        for label, callback in actions[:6]:
            button = QPushButton(label)
            button.setObjectName("inspAction")
            if callback is None:
                button.setMenu(open_menu(button))
            else:
                button.clicked.connect(callback)
            button.setToolTip(label)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            wide = metrics.horizontalAdvance(label) + (26 if callback is None else 10) > available
            if wide:
                index += index % 2
            span = 2 if wide else 1
            grid.addWidget(button, index // 2, index % 2, 1, span)
            index += span
        if len(actions) > 6:
            button = QPushButton("More Actions")
            button.setObjectName("inspAction")
            menu = QMenu(button)
            for label, callback in actions[6:]:
                if callback is None:
                    menu.addMenu(open_menu(menu))
                else:
                    menu.addAction(label).triggered.connect(callback)
            button.setMenu(menu)
            grid.addWidget(button, (index + 1) // 2, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

    def note(self, text: str):
        label = QLabel(text)
        label.setObjectName("inspSub")
        label.setWordWrap(True)
        self._add(label)


class Shell(QWidget):
    """Stats bar, view, inspector and status line, in one widget."""

    mode_changed = Signal(str)
    side_toggled = Signal(bool)
    side_resized = Signal(int)

    def __init__(self, theme: dict, icon_name: str, modes=(), mode=None,
                 side: bool = True, side_open: bool = True, preferences=None):
        super().__init__()
        self.theme = theme
        prefs = preferences or {}
        self.duration = 0 if prefs.get("reduced_motion") == "on" else prefs.get("animation_ms", 0)
        self.setStyleSheet(interface_style(STYLE.substitute(theme), prefs))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.bar = InfoBar(icon_name)
        self.bar.configure(prefs, theme)
        density = prefs.get("density", "comfortable")
        outer.addWidget(self.bar)
        self.banner = Banner()
        outer.addWidget(self.banner)
        middle = QHBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)
        self._body = QVBoxLayout()
        self._body.setContentsMargins(0, 0, 0, 0)
        main = QVBoxLayout()
        main.setSpacing(0)
        main.addLayout(self._body, 1)
        middle.addLayout(main, 1)
        self._side_lay = QVBoxLayout()
        self._side_lay.setContentsMargins(0, 0, 0, 0)
        self.divider = preview_layout.Divider(self)
        middle.addWidget(self.divider)
        middle.addLayout(self._side_lay)
        outer.addLayout(middle, 1)
        self.status = StatusBar()
        self.status.hide()
        main.addWidget(self.status)
        self.zoom = QWidget()
        self.zoom.setObjectName("zoomTools")
        tools = QHBoxLayout(self.zoom)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(6)
        self.zoom.hide()
        outer.addWidget(self.zoom)

        self.segmented = None
        self._modes = {name: QPushButton(name) for name in modes}
        self.current_mode = None
        if modes:
            self.segmented = Segmented(self._modes.values(), self.activate_mode)
            self.bar.add_control(self.segmented)
            self.segmented.picker.addItems(modes)
            if len(modes) > 6:
                self.segmented.setFixedWidth(max(118, self.segmented.picker.sizeHint().width() + 14))
                self.segmented.fit()
            self.set_mode(mode if mode in self._modes else modes[0])
        self.inspector = Inspector(theme)
        self.inspector._lay.setSpacing({"compact": 3, "spacious": 10}.get(density, 6))
        self.initial_width = self.side_width = SIDE_WIDTH
        self._side = self.inspector
        self._side_lay.addWidget(self.inspector)
        self.side_btn = None
        if side:
            self.side_btn = self.bar.add_button("", "Sidebar", checkable=True)
            self.side_btn.setIcon(control_icon("panel-right", theme["text"]))
            self.side_btn.setChecked(side_open)
            self.side_btn.toggled.connect(self._toggle_side)
        self._side.setVisible(side and side_open)
        self.divider.setVisible(side and side_open)

    def set_side_width(self, width):
        self.side_width = max(250, min(460, int(width)))
        self._side.setFixedWidth(self.side_width)
        self.inspector.setFixedWidth(self.side_width)
        self.side_resized.emit(self.side_width)

    @property
    def available_modes(self):
        return tuple(name for name, button in self._modes.items()
                     if not button.isHidden() and button.isEnabled())

    def set_mode_visible(self, mode, visible):
        self._modes[mode].setVisible(visible)
        self.segmented.updateGeometry()
        self.segmented.fit()
        self._sync_modes()

    def set_mode_enabled(self, mode, enabled):
        self._modes[mode].setEnabled(enabled)
        self._sync_modes()

    def _sync_modes(self):
        modes = self.available_modes
        picker = self.segmented.picker
        picker.clear()
        picker.addItems(modes)
        if self.current_mode in modes:
            picker.setCurrentText(self.current_mode)
        elif modes:
            self.activate_mode(modes[0])
        else:
            self.current_mode = None

    def set_mode(self, mode):
        """Synchronise the chooser without asking the preview to switch."""
        if mode not in self.available_modes:
            return False
        self.current_mode = mode
        self._modes[mode].setChecked(True)
        self.segmented.picker.setCurrentText(mode)
        return True

    def activate_mode(self, mode):
        before = self.body()
        if (self.duration and before and mode in self.available_modes and mode != self.current_mode
                and before.isVisible() and before.width()*before.height()*before.devicePixelRatioF()**2 <= 3000000):
            preview_layout.Transition(self, before, self.duration)
        if self.set_mode(mode):
            self.mode_changed.emit(mode)

    def present(self, enabled):
        self.bar.setVisible(not enabled)
        if hasattr(self, "path_bar"):
            self.path_bar.setVisible(not enabled)
        self.status.setFixedHeight(0 if enabled else StatusBar.HEIGHT)
        visible = not enabled and bool(self.side_btn and self.side_btn.isChecked())
        self._side.setVisible(visible)
        self.divider.setVisible(visible)
        self.side_toggled.emit(visible)

    def _toggle_side(self, on: bool):
        self._side.setVisible(on)
        self.divider.setVisible(on)
        self.side_toggled.emit(on)

    def set_body(self, widget):
        while self._body.count():
            item = self._body.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._body.addWidget(widget, 1)

    def body(self):
        item = self._body.itemAt(0) if self._body.count() else None
        return item.widget() if item is not None else None

    def set_side(self, widget):
        """Swap the inspector for another sidebar (a table of contents)."""
        visible = not self.bar.isHidden() and self.side_btn is not None and self.side_btn.isChecked()
        self._side_lay.removeWidget(self._side)
        self._side.hide()
        self._side = widget
        widget.setFixedWidth(self.side_width)
        self._side_lay.addWidget(widget)
        widget.setVisible(visible)


FRACTION_ROLE = Qt.UserRole + 1
WARN_ROLE = Qt.UserRole + 2


class MeterDelegate(QStyledItemDelegate):
    """A column cell drawn as a short bar and a number after it.

    The fraction (0..1) rides on FRACTION_ROLE; a truthy WARN_ROLE paints
    the bar and the number in the warning colour.
    """

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter,
                          widget)
        rect = opt.rect.adjusted(8, 0, -8, 0)
        warn = bool(index.data(WARN_ROLE))
        frac = index.data(FRACTION_ROLE)
        text_w = 64
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if isinstance(frac, (int, float)) and rect.width() > text_w + 30:
            bar_w = rect.width() - text_w - 10
            y = rect.center().y() - 2
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(self.theme["line"]))
            painter.drawRoundedRect(QRectF(rect.left(), y, bar_w, 4), 2, 2)
            painter.setBrush(QColor(self.theme["warn"] if warn
                                    else self.theme["text_muted"]))
            fill = max(min(float(frac), 1.0), 0.0) * bar_w
            if fill > 0:
                painter.drawRoundedRect(QRectF(rect.left(), y, max(fill, 4), 4),
                                        2, 2)
        selected = opt.state & QStyle.StateFlag.State_Selected
        colour = (self.theme["accent_text"] if selected else
                  self.theme["warn"] if warn else self.theme["text_faint"])
        painter.setPen(QColor(colour))
        font = painter.font()
        font.setBold(warn)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter, text)
        painter.restore()

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        return QSize(max(hint.width(), 150), hint.height())


SORT_ROLE = Qt.UserRole + 6   # a number (or tuple) to sort a column by
DIR_ROLE = Qt.UserRole + 7    # truthy for folders, which sort first


class SortItem(QTreeWidgetItem):
    """Sorts by the numbers behind the text, folders before files."""

    def __lt__(self, other):
        tree = self.treeWidget()
        column = tree.sortColumn() if tree is not None else 0
        descending = tree is not None and (
            tree.header().sortIndicatorOrder() == Qt.DescendingOrder)
        mine, theirs = bool(self.data(0, DIR_ROLE)), bool(other.data(0, DIR_ROLE))
        if mine != theirs:
            # Folders first whichever way the column is sorted.
            return mine if not descending else theirs
        a, b = self.data(column, SORT_ROLE), other.data(column, SORT_ROLE)
        if a is not None and b is not None and a != b:
            return a < b
        return self.text(0).lower() < other.text(0).lower()


def short_number(value) -> str:
    if isinstance(value, float):
        if abs(value) >= 1000:
            return f"{value:,.0f}"
        return f"{value:.4g}" if abs(value) < 1 else f"{value:.1f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def short_date(value: str) -> str:
    value = str(value)
    return value[:10] if value.endswith("T00:00:00") or len(value) <= 10 else value.replace("T", " ")[:16]


class StatHeader(QHeaderView):
    """A table's column header with each column's type, range and shape.

    Three lines per column: the name, a one-line summary ("Decimal, 11.5 to
    17.4"), and a small histogram for numbers and dates (or bars for the
    commonest text values) with the range under it.
    """

    HEIGHT = 84
    GLYPH = {"Integer": "#", "Decimal": "#", "Date": "◷", "Text": "Aa",
             "Boolean": "◐", "Empty": "∅"}

    def __init__(self, theme: dict, names: list, stats: list, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.theme = theme
        self.names = names
        self.stats = stats
        self.setSectionsClickable(True)
        self.setHighlightSections(False)
        self.setDefaultAlignment(Qt.AlignLeft)
        self.setMinimumSectionSize(90)
        # The section paint is all custom; the stylesheet's section rule
        # would otherwise draw its own background and text under it.
        self.setStyleSheet("QHeaderView::section { background: transparent;"
                           " border: none; padding: 0; color: transparent; }")

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(hint.width(), self.HEIGHT)

    def sectionSizeFromContents(self, index):
        hint = super().sectionSizeFromContents(index)
        name = self.names[index] if index < len(self.names) else ""
        width = self.fontMetrics().horizontalAdvance(name) + 48
        return QSize(max(hint.width(), width, 130), self.HEIGHT)

    def summary(self, index) -> str:
        st = self.stats[index] if index < len(self.stats) else {}
        kind = st.get("type", "")
        if kind in ("Integer", "Decimal") and "min" in st:
            return f"{kind}, {short_number(st['min'])} to {short_number(st['max'])}"
        if kind == "Date" and "min" in st:
            return f"Date, {short_date(st['min'])} to {short_date(st['max'])}"
        if kind in ("Text", "Boolean"):
            return f"{kind}, {st.get('unique', 0):,} unique"
        return kind

    def paintSection(self, painter, rect, index):
        if not rect.isValid():
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(rect, QColor(self.theme["bg"]))
        painter.setPen(QColor(self.theme["line"]))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        painter.drawLine(rect.topRight(), rect.bottomRight())
        st = self.stats[index] if index < len(self.stats) else {}
        kind = st.get("type", "")
        numeric = kind in ("Integer", "Decimal")
        inner = rect.adjusted(10, 8, -10, -6)
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() + 0.5)
        painter.setFont(font)
        glyph = self.GLYPH.get(kind, "")
        painter.setPen(QColor(self.theme["text_muted"]))
        line = QRect(inner.left(), inner.top(), inner.width(), 18)
        flags = (Qt.AlignRight if numeric else Qt.AlignLeft) | Qt.AlignVCenter
        name = self.names[index] if index < len(self.names) else ""
        metrics = painter.fontMetrics()
        name_w = metrics.horizontalAdvance(name)
        glyph_font = QFont(self.font())
        glyph_font.setPointSizeF(max(glyph_font.pointSizeF() - 1, 7))
        if numeric:
            painter.setPen(QColor(self.theme["text_bright"]))
            painter.drawText(line, flags, metrics.elidedText(
                name, Qt.ElideRight, line.width() - 16))
            painter.setFont(glyph_font)
            painter.setPen(QColor(self.theme["text_muted"]))
            painter.drawText(line.adjusted(0, 0, -min(name_w, line.width() - 16) - 6, 0),
                             flags, glyph)
        else:
            painter.setFont(glyph_font)
            painter.drawText(line, flags, glyph)
            painter.setFont(font)
            painter.setPen(QColor(self.theme["text_bright"]))
            painter.drawText(line.adjusted(20, 0, 0, 0), flags, metrics.elidedText(
                name, Qt.ElideRight, line.width() - 20))
        small = QFont(self.font())
        small.setPointSizeF(max(small.pointSizeF() - 1.5, 7))
        painter.setFont(small)
        painter.setPen(QColor(self.theme["text_faint"]))
        line = QRect(inner.left(), inner.top() + 19, inner.width(), 16)
        painter.drawText(line, flags, painter.fontMetrics().elidedText(
            self.summary(index), Qt.ElideRight, line.width()))
        chart = QRectF(inner.left(), inner.top() + 40, inner.width(), 18)
        hist = st.get("hist")
        bars = None
        if hist:
            bars = hist
        elif st.get("top"):
            bars = [c for _v, c in st["top"]]
        if bars:
            top = max(bars) or 1
            gap = 2.0
            w = (chart.width() - gap * (len(bars) - 1)) / len(bars)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(self.theme["text_muted"]))
            for i, count in enumerate(bars):
                h = max(chart.height() * count / top, 1.5 if count else 0)
                painter.drawRect(QRectF(chart.left() + i * (w + gap),
                                        chart.bottom() - h, max(w, 1), h))
            painter.setPen(QColor(self.theme["text_muted"]))
            low = QRect(int(chart.left()), int(chart.bottom()) + 1,
                        int(chart.width()), 13)
            if "min" in st and kind != "Text":
                fmt = short_date if kind == "Date" else short_number
                painter.drawText(low, Qt.AlignLeft | Qt.AlignVCenter,
                                 fmt(st["min"]))
                painter.drawText(low, Qt.AlignRight | Qt.AlignVCenter,
                                 fmt(st["max"]))
            elif st.get("top"):
                each = {c for _v, c in st["top"]}
                if len(each) == 1:
                    painter.drawText(low, Qt.AlignLeft | Qt.AlignVCenter,
                                     f"{next(iter(each)):,} each")
        painter.restore()
