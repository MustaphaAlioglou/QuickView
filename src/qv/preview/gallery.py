"""Gallery tiles, layout choices and timed navigation for folder previews."""

import hashlib
import html
import json
import os
from pathlib import Path

from PySide6.QtCore import QPoint, QProcess, QRect, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QListWidget,
    QSlider,
    QStyle,
    QStyledItemDelegate,
)

from qv.desktop import config
from qv.preview import views

MODES = ("Grid", "List", "Tree", "Treemap", "Sunburst", "Masonry", "Filmstrip")
SIZES = {"S": 50, "M": 100, "L": 150, "XL": 200}
BADGE, DETAIL, CHANGE, ASPECT = range(Qt.UserRole + 30, Qt.UserRole + 34)


def layout(path, settings, save=None):
    default = settings["folder_mode"].title(), settings["folder_zoom"]
    if (
        settings["privacy_mode"] == "on"
        or settings["folder_remember"] != "on"
        or config.sensitive(path, settings)
    ):
        return default
    prefs = QSettings(
        str(Path(config.CONFIG_DIR) / "folder-layouts.ini"), QSettings.IniFormat
    )
    key = hashlib.sha256(os.fsencode(path)).hexdigest()
    if save:
        if not prefs.contains(key):
            keys = prefs.allKeys()
            if len(keys) >= 128:
                prefs.remove(keys[0])
        prefs.setValue(key, f"{save[0]} {save[1]}")
        return
    value = prefs.value(key)
    if isinstance(value, str):
        mode, _, zoom = value.partition(" ")
        if (
            mode in MODES
            and zoom.isascii()
            and zoom.isdigit()
            and len(zoom) <= 3
            and 50 <= int(zoom) <= 200
        ):
            return mode, int(zoom)
    return default


def controls(window, shell, settings, photos):
    slider = shell.zoom.findChild(QSlider)
    sizes = QComboBox()
    sizes.setObjectName("gallerySize")
    sizes.setAccessibleName("Thumbnail Size")
    sizes.setToolTip("Thumbnail Size")
    sizes.addItems(list(SIZES))
    sizes.setPlaceholderText("–")
    sizes.currentTextChanged.connect(
        lambda value: slider.setValue(SIZES[value]) if value else None
    )

    def sync(percent):
        sizes.blockSignals(True)
        sizes.setCurrentIndex(
            next((i for i, v in enumerate(SIZES.values()) if v == percent), -1)
        )
        sizes.blockSignals(False)

    def save():
        if window._shell is shell:
            layout(window.current_path, settings, (shell.current_mode, slider.value()))

    sync(slider.value())
    slider.valueChanged.connect(sync)
    slider.valueChanged.connect(save)
    shell.mode_changed.connect(save)
    shell.zoom.layout().addWidget(sizes)

    def modes(mode):
        sizes.setVisible(mode in ("Grid", "Masonry", "Filmstrip"))

    modes(shell.current_mode)
    shell.mode_changed.connect(modes)
    if len(photos) < 2:
        return
    available = config.secondary_key(settings, "F5") == "F5"
    play = shell.bar.add_button("", "Slideshow (F5)" if available else "Slideshow", checkable=True)
    timer = QTimer(shell, interval=settings["slideshow_seconds"] * 1000)
    timer.setObjectName("slideTimer")

    def advance():
        if window._shell is not shell or shell.current_mode != "Filmstrip":
            timer.stop()
            return
        strip = window._folder_view
        strip.setCurrentRow(
            next((i for i in photos if i > strip.currentRow()), photos[0])
        )

    def toggle(active):
        play.setIcon(
            views.control_icon("pause" if active else "play", window.theme["text"])
        )
        if active:
            if shell.current_mode != "Filmstrip":
                shell.activate_mode("Filmstrip")
            if window._folder_view.currentRow() not in photos:
                advance()
            timer.start()
        else:
            timer.stop()

    toggle(False)
    timer.timeout.connect(advance)
    play.toggled.connect(toggle)
    shell.mode_changed.connect(
        lambda mode: play.setChecked(False) if mode != "Filmstrip" else None
    )
    if available:
        QShortcut(QKeySequence("F5"), shell, activated=play.click)


class Gallery(QListWidget):
    """A standard keyboard-navigable list with variable-height image tiles."""

    def __init__(self, mode, theme, settings):
        super().__init__()
        self.setObjectName("folderGallery")
        self.masonry = mode == "Masonry"
        self.strip = mode == "Filmstrip"
        self.theme = theme
        self.labels = settings["folder_labels"]
        self.badges = settings["folder_badges"] == "on"
        self.covers = (
            settings["folder_covers"] == "on"
            and not settings["sensitive_files"]
            and settings["privacy_mode"] == "off"
        )
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Free if self.masonry else QListWidget.Static)
        self.setDragDropMode(QListWidget.NoDragDrop)
        self.setWrapping(not self.strip)
        self.setUniformItemSizes(not self.masonry)
        self.setItemDelegate(Tile(self))
        self.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setSpacing(0)

    def zoom(self, side):
        self.setIconSize(QSize(side, side))
        self.line = self.fontMetrics().height() + 2
        self.caption = (
            self.line * {"none": 0, "name": 1, "size": 2, "modified": 2}[self.labels]
        )
        if self.masonry and self.labels == "name":
            self.caption += self.line
        self.tile = QSize(side + 24, side + self.caption + 19)
        if not self.masonry:
            self.setGridSize(self.tile)
        if self.strip:
            self.setFixedHeight(self.tile.height() + 35)
        self.scheduleDelayedItemsLayout()

    def doItemsLayout(self):
        super().doItemsLayout()
        if not self.masonry or not hasattr(self, "tile"):
            return
        width = self.tile.width()
        heights = [0] * max(1, self.viewport().width() // width)
        for i in range(self.count()):
            if self.isRowHidden(i):
                continue
            col = min(range(len(heights)), key=heights.__getitem__)
            idx = self.model().index(i, 0)
            self.setPositionForIndex(QPoint(col * width, heights[col]), idx)
            heights[col] += self.sizeHintForIndex(idx).height()
        self.verticalScrollBar().setMaximum(
            max(0, max(heights) - self.viewport().height())
        )

    def thumbnail(self, window, item, img):
        if self.masonry:
            from PySide6.QtGui import QIcon, QPixmap

            item.setIcon(QIcon(QPixmap.fromImage(img)))
            item.setData(ASPECT, max(0.48, min(1.8, img.height() / img.width())))
            self.scheduleDelayedItemsLayout()
        else:
            item.setIcon(window._thumb_icon(img, self.thumb_size))

    def describe(self, item, name, details, folder):
        badge = (
            ("Folder" if folder else (Path(name).suffix[1:8].upper() or "File"))
            if self.badges
            else ""
        )
        if self.masonry:
            item.setData(ASPECT, 0.58 if folder else 0.38)
            if not details and self.labels != "none":
                details = "Folder" if folder else (Path(name).suffix[1:].upper() or "File")
        item.setData(BADGE, badge)
        item.setData(DETAIL, details)
        item.setData(
            Qt.AccessibleDescriptionRole, " · ".join(filter(None, (badge, details)))
        )
        item.setToolTip(html.escape(name))


class Tile(QStyledItemDelegate):
    def sizeHint(self, option, index):
        gallery = self.parent()
        if not hasattr(gallery, "tile"):
            return QSize(136, 148)
        side = gallery.iconSize().width()
        return QSize(
            gallery.tile.width(),
            round(side * (index.data(ASPECT) or 1)) + gallery.caption + 19,
        )

    def paint(self, painter, option, index):
        view = self.parent()
        if not hasattr(view, "tile"):
            return
        c = view.theme
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = option.rect.adjusted(3, 3, -3, -3)
        selected = option.state & QStyle.State_Selected
        if selected or option.state & QStyle.State_MouseOver:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c["sel_tree"] if selected else c["tree_hover"]))
            painter.drawRoundedRect(rect, 7, 7)
        box = rect.adjusted(9, 6, -9, -view.caption - 7)
        pix = index.data(Qt.DecorationRole).pixmap(box.size(), view.devicePixelRatioF())
        target = QRect(
            QPoint(),
            pix.deviceIndependentSize().toSize().scaled(box.size(), Qt.KeepAspectRatio),
        )
        target.moveCenter(box.center())
        painter.drawPixmap(target, pix)
        metrics = painter.fontMetrics()
        if view.caption:
            title = QRect(rect.x() + 3, box.bottom() + 4, rect.width() - 6, view.line)
            painter.setPen(
                QColor(
                    c["accent_text"]
                    if selected
                    else c["text_faint"]
                    if index.data(Qt.ForegroundRole)
                    else c["text"]
                )
            )
            painter.drawText(
                title,
                Qt.AlignCenter,
                metrics.elidedText(index.data(), Qt.ElideMiddle, title.width()),
            )
            if detail := index.data(DETAIL):
                painter.setPen(
                    QColor(c["accent_text"] if selected else c["text_faint"])
                )
                painter.drawText(
                    title.translated(0, view.line),
                    Qt.AlignCenter,
                    metrics.elidedText(detail, Qt.ElideRight, title.width()),
                )
        for i, tag in enumerate((index.data(BADGE), index.data(CHANGE))):
            if tag:
                label = metrics.elidedText(tag, Qt.ElideRight, rect.width() - 18)
                tagbox = QRect(
                    rect.x() + 4,
                    rect.y() + 4 + i * view.line,
                    metrics.horizontalAdvance(label) + 10,
                    view.line,
                )
                painter.fillRect(tagbox, QColor(0, 0, 0, 190))
                painter.setPen(Qt.white)
                painter.drawText(tagbox, Qt.AlignCenter, label)
        painter.restore()


def git_badges(view, path, settings):
    from qv.documents.extra_formats import repository_command

    if (
        settings["folder_git"] != "on"
        or settings["project_preview"] != "on"
        or settings["privacy_mode"] == "on"
    ):
        return
    try:
        cmd = repository_command(path)
    except ValueError:
        return
    proc = QProcess(view)
    proc.setStandardInputFile(QProcess.nullDevice())
    proc.setStandardErrorFile(QProcess.nullDevice())
    view.destroyed.connect(proc.kill)

    def finished(exit_code, _):
        if exit_code:
            return
        try:
            changes = json.loads(bytes(proc.readAllStandardOutput()))["changes"]
        except (ValueError, KeyError, TypeError):
            return
        by_name = {}
        for code, name in changes:
            badge = {
                "??": "Untracked",
                "A": "Added",
                "D": "Deleted",
                "R": "Renamed",
                "U": "Conflict",
            }.get(code.strip(), "Modified")
            by_name[name.split("/")[0]] = badge
        for row in range(view.count()):
            item = view.item(row)
            if badge := by_name.get(item.text()):
                item.setData(CHANGE, badge)
                item.setToolTip(f"{html.escape(item.text())} · {badge}")

    proc.finished.connect(finished)
    proc.start(cmd[0], cmd[1:])
    QTimer.singleShot(8000, proc, proc.kill)
