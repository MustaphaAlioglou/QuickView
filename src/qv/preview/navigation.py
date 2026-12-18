"""Navigation, search and hover previews for the active view."""

import json
import os
import stat

from PySide6.QtCore import QEvent, QModelIndex, QPersistentModelIndex, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTextEdit,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from qv.preview import views


def search_target(shell):
    view = shell.body() if shell else None
    if isinstance(view, QStackedWidget):
        view = view.currentWidget()
    if isinstance(view, (QPlainTextEdit, QTextEdit, QListWidget, QTableWidget, QTreeWidget)):
        return view
    if view:
        return view.findChild(QTableWidget) or view.findChild(QListWidget, "folderGallery")


def matches(view, query):
    if not query:
        return
    if isinstance(view, (QPlainTextEdit, QTextEdit)):
        cursor = QTextCursor(view.document())
        while True:
            cursor = view.document().find(query, cursor)
            if cursor.isNull():
                return
            yield cursor
    else:
        flags = Qt.MatchContains
        if isinstance(view, QTreeWidget):
            flags |= Qt.MatchRecursive
        columns = view.columnCount() if isinstance(view, QTreeWidget) else 1
        for col in range(columns):
            items = (
                view.findItems(query, flags, col)
                if isinstance(view, QTreeWidget)
                else view.findItems(query, flags)
            )
            for item in items:
                index = (
                    view.indexFromItem(item, col)
                    if isinstance(view, QTreeWidget)
                    else view.indexFromItem(item)
                )
                if isinstance(view, QTableWidget) and view.isRowHidden(index.row()):
                    continue
                yield QPersistentModelIndex(index)


def reveal(view, hit):
    if isinstance(hit, QTextCursor):
        if isinstance(view, (QPlainTextEdit, QTextEdit)) and hit.document() == view.document():
            view.setTextCursor(hit)
            view.ensureCursorVisible()
    elif hit.isValid() and view and hit.model() == view.model():
        index = QModelIndex(hit)
        if isinstance(view, QTreeWidget):
            parent = index.parent()
            while parent.isValid():
                view.expand(parent)
                parent = parent.parent()
        view.setCurrentIndex(index)
        view.scrollTo(index)


class TreeMap(QWidget):
    """Partition the available space by the size of each top-level entry."""

    def __init__(self, open_child, theme):
        super().__init__()
        self.open_child = open_child
        self.theme = theme
        self.tiles = []
        self.setMouseTracking(True)
        self.setAccessibleName("Folder Treemap")
        self.sizes = None

    def set_sizes(self, sizes):
        rows = sorted(((size, name) for name, size in sizes.items() if size), reverse=True)
        self.sizes = rows[:80]
        if len(rows) > 80:
            self.sizes.append((sum(n for n, _ in rows[80:]), None))
        self.update()

    def paintEvent(self, event):
        from qv.preview.views import CATEGORY_COLOUR, category_of, human_size

        self.tiles = []
        painter = QPainter(self)
        painter.setPen(QColor(self.theme["text_dim"]))
        if not self.sizes:
            painter.drawText(
                self.rect(),
                Qt.AlignCenter,
                "Counting…" if self.sizes is None else "No files with content",
            )
            return

        metrics = painter.fontMetrics()
        for rect, size, name in self._tiles(self.rect().adjusted(6, 6, -6, -6), self.sizes):
            tile = rect.adjusted(1, 1, -1, -1)
            if tile.isEmpty():
                continue
            label = name or "Other Files"
            size_text = human_size(size)
            self.tiles.append((tile, name, size_text))
            colour = QColor(CATEGORY_COLOUR[category_of(label)])
            painter.fillRect(tile, colour.darker(215))
            if tile.width() < 40 or tile.height() < metrics.height() + 4:
                continue
            painter.setPen(Qt.white)
            text = metrics.elidedText(label, Qt.ElideMiddle, tile.width() - 14)
            if tile.height() > 48 and metrics.horizontalAdvance(size_text) <= tile.width() - 14:
                text += "\n" + size_text
            painter.drawText(tile, Qt.AlignCenter, text)
        painter.end()

    def _tiles(self, rect, rows):
        if rect.isEmpty():
            return
        if len(rows) == 1:
            yield rect, *rows[0]
            return
        total = sum(n for n, _ in rows)
        partial = 0
        # The final "Other Files" tile can outweigh all named files combined.
        for i, (n, _) in enumerate(rows[:-1], 1):
            partial += n
            if 2 * partial >= total:
                break
        first, second = QRect(rect), QRect(rect)
        if rect.width() >= rect.height():
            first.setWidth(round(rect.width() * partial / total))
            second.setLeft(first.right() + 1)
        else:
            first.setHeight(round(rect.height() * partial / total))
            second.setTop(first.bottom() + 1)
        yield from self._tiles(first, rows[:i])
        yield from self._tiles(second, rows[i:])

    def tile_at(self, pos):
        return next(((name, size) for rect, name, size in self.tiles if rect.contains(pos)), (None, ""))

    def mouseMoveEvent(self, event):
        import html

        name, size = self.tile_at(event.position().toPoint())
        self.setToolTip(html.escape(name or "Other Files") + " · " + size if size else "")

    def mouseDoubleClickEvent(self, event):
        name, _ = self.tile_at(event.position().toPoint())
        if name:
            self.open_child(name)


def breadcrumbs(window, shell, path):
    from pathlib import Path
    from PySide6.QtWidgets import QMenu

    if not path or window._snapshot or window._scratch_path:
        return
    origin = Path(window.archive_origin(path))
    buttons = []

    class PathBar(QFrame):
        def event(self, event):
            if event.type() in (QEvent.Resize, QEvent.LayoutRequest, QEvent.Show) and buttons:
                space = self.width() - 190
                if not shell.zoom.isHidden():
                    space -= shell.zoom.sizeHint().width()
                for button, sep in reversed(buttons):
                    space -= button.sizeHint().width() + 18
                    button.setVisible(space >= 0)
                    sep.setVisible(space >= 0)
                more.setVisible(len(parents) > len(buttons) or buttons[0][0].isHidden())
            return super().event(event)

    bar = shell.path_bar = PathBar()
    bar.setObjectName("pathBar")
    bar.setAccessibleName("Preview Path")
    bar.setFixedHeight(38)
    c = shell.theme
    bar.setStyleSheet(f"""
        #pathBar {{ border-top: 1px solid {c['line']}; background: {c['bg_alt']}; }}
        #pathBar > QPushButton {{ background: transparent; color: {c['text_dim']}; padding: 3px 6px; border: none; }}
        #pathBar > QPushButton:hover, #pathBar > QPushButton:focus {{ color: {c['text']}; background: {c['btn_hover']}; }}
        #pathBar QLabel {{ color: {c['text']}; }}
    """)
    row = QHBoxLayout(bar)
    row.setContentsMargins(10, 2, 16, 2)
    row.setSpacing(3)
    parents = list(reversed(origin.parents))
    folder_icon = views.control_icon("folder", c["accent"])

    def jump(folder):
        window.show_files([str(folder)])

    if parents:
        more = QPushButton("…")
        more.setAccessibleName("Parent Folders")
        menu = QMenu(more)
        for folder in parents:
            menu.addAction(folder_icon, str(folder).replace("&", "&&"), lambda checked=False, p=folder: jump(p))
        more.setMenu(menu)
        row.addWidget(more)
    for folder in parents[-4:]:
        button = QPushButton((folder.name or "/").replace("&", "&&"))
        button.setAccessibleName(str(folder))
        button.setIcon(folder_icon)
        button.setToolTip(str(folder))
        button.setMaximumWidth(145)
        button.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        button.clicked.connect(lambda checked=False, p=folder: jump(p))
        row.addWidget(button)
        separator = QLabel("›")
        row.addWidget(separator)
        buttons.append((button, separator))
    icon = QLabel()
    current = folder_icon if window.current_kind == "folder" else window._file_icon(str(origin))
    icon.setPixmap(current.pixmap(16, 16))
    row.addWidget(icon)
    row.addWidget(views.FitLabel(origin.name or "/"), 1)
    row.addWidget(shell.zoom)
    shell.layout().addWidget(bar)


class FolderPeek(QFrame):
    """A mouse-transparent preview that lives only as long as its folder view."""

    def __init__(self, view, request, artwork, shell=None):
        super().__init__(view if isinstance(view, TreeMap) else view.viewport())
        self.hide()
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.film = shell is not None and shell.current_mode == "Filmstrip"
        self.setObjectName("filmPreview" if self.film else "selectionPreview" if shell is not None else "folderPeek")
        self.setAccessibleName("File Preview")
        self.view = view
        self.request = request
        self.artwork = artwork
        self.destroyed.connect(self.request.cancel)
        self.path = None
        self.delay = QTimer(self, singleShot=True, interval=500)
        self.delay.timeout.connect(self.preview)
        c = request.window.theme
        self.setStyleSheet(f"""
            #{self.objectName()} {{ background: {c['bg_alt']}; border: 1px solid {c['input_border']}; border-radius: 10px; }}
            #{self.objectName()} QLabel {{ color: {c['text']}; background: transparent; border: none; }}
            #{self.objectName()} #excerpt {{ background: {c['bg']}; border-radius: 6px; font: 12px monospace; padding: 6px; }}
            #{self.objectName()} #size {{ color: {c['text_faint']}; }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 9, 9, 9)
        self.content = QLabel()
        self.content.setObjectName("excerpt")
        self.content.setTextFormat(Qt.PlainText)
        self.content.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        layout.addWidget(self.content, 1)
        row = QHBoxLayout()
        self.name = views.FitLabel("")
        self.size_label = QLabel()
        self.size_label.setObjectName("size")
        row.addWidget(self.name, 1)
        row.addWidget(self.size_label)
        layout.addLayout(row)
        self.docked = shell is not None
        if self.docked:
            if not self.film:
                self.setFixedHeight(190)
                self.setFixedWidth(shell.side_width)
                shell.side_resized.connect(self.setFixedWidth)
                shell._side_lay.insertWidget(0, self)
                view.destroyed.connect(self.deleteLater)
                shell.side_toggled.connect(self.toggle_side)
            self.delay.setInterval(180)
            def selected(item, _previous):
                self.reset()
                self.path = request.window._folder_item_path(item)
                if self.path:
                    self.delay.start()
            view.currentItemChanged.connect(selected)
            selected(view.currentItem(), None)
            return
        view.setMouseTracking(True)
        view.installEventFilter(self)
        if isinstance(view, QAbstractItemView):
            view.viewport().installEventFilter(self)
            # Window shortcuts and search can move the selection without a view key event.
            view.selectionModel().currentChanged.connect(self.reset)
            view.verticalScrollBar().valueChanged.connect(self.reset)
            view.horizontalScrollBar().valueChanged.connect(self.reset)
            view.model().layoutChanged.connect(self.reset)

    def toggle_side(self, visible):
        self.setVisible(visible and self.path is not None and not self.delay.isActive())

    def reset(self):
        self.path = None
        self.delay.stop()
        self.request.cancel()
        if self.film:
            self.content.clear()
            self.name.setText("")
            self.size_label.clear()
            self.show()
        else:
            self.hide()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.MouseMove and obj is self.parentWidget():
            pos = event.position().toPoint()
            window = self.request.window
            if isinstance(self.view, TreeMap):
                name, _ = self.view.tile_at(pos)
                path = os.path.join(window.current_path, name) if name else None
            else:
                path = window._folder_item_path(self.view.itemAt(pos))
            if event.buttons() or path != self.path:
                self.reset()
                if path and not event.buttons():
                    self.path = path
                    self.delay.start()
            self.pos_in_view = pos
        elif kind == QEvent.ToolTip and self.path and (self.isVisible() or self.delay.isActive()):
            return True
        elif kind in (QEvent.Leave, QEvent.Hide, QEvent.Resize, QEvent.Wheel, QEvent.MouseButtonPress,
                      QEvent.KeyPress, QEvent.WindowDeactivate):
            self.reset()
        return False

    def preview(self):
        path = self.path
        window = self.request.window
        from qv.app.window import SETTINGS
        from qv.desktop import config
        if not path or (self.docked and (window._folder_view is not self.view or window._shell is None)):
            return
        if config.sensitive(path, SETTINGS):
            return self.reset()
        try:
            info = os.lstat(path)
        except OSError:
            return self.reset()
        if not stat.S_ISREG(info.st_mode):
            return self.reset()
        if not self.docked and not self.position_popup():
            return
        name = os.path.basename(path)
        self.name.setText(name)
        self.size_label.setText(views.human_size(info.st_size))
        self.content.setAlignment(Qt.AlignCenter)
        self.content.setPixmap(window._file_icon(name).pixmap(64, 64))
        self.setVisible(self.film or not self.docked or window._shell.side_btn.isChecked())
        self.raise_()
        self.load(window, path, name)

    def position_popup(self):
        bounds = self.parentWidget().rect().adjusted(6, 6, -6, -6)
        x, y = self.pos_in_view.x(), self.pos_in_view.y()
        anchor = QRect(x, y, 1, 1)
        if isinstance(self.view, QAbstractItemView):
            anchor = self.view.visualItemRect(self.view.itemAt(self.pos_in_view))
        left, right = anchor.left() - bounds.left(), bounds.right() - anchor.right()
        above, below = anchor.top() - bounds.top(), bounds.bottom() - anchor.bottom()
        width, height = min(360, bounds.width()), min(258, bounds.height())
        if max(left, right) >= 368 or (max(above, below) < 180 and max(left, right) >= 180):
            width = min(width, max(left, right) - 8)
            x = anchor.right() + 8 if right >= left else anchor.left() - width - 8
            y = max(bounds.top(), min(y - height // 2, bounds.bottom() - height + 1))
        else:
            height = min(height, max(above, below) - 8)
            x = max(bounds.left(), min(x - width // 2, bounds.right() - width + 1))
            y = anchor.bottom() + 8 if below >= above else anchor.top() - height - 8
        if width < 150 or height < 100:
            return
        self.setGeometry(x, y, width, height)
        return True

    def load(self, window, path, name):
        kind, _ = window.classify(path)
        receive = self.show_image
        if kind in ("image", "svg", "anim"):
            job = dict(op="image", max_w=720, max_h=440, raw=False)
        elif kind in ("pdf", "epub"):
            job = dict(op=kind, name=name, page_w=360, max_pages=1)
        elif kind == "video" or (kind == "audio" and self.artwork):
            job = dict(op="av_info", kind="poster")
        elif kind in ("text", "json", "csv", "html", "markdown", "archive"):
            job = dict(op="archive" if kind == "archive" else "text", name=name, limit=4096)
            receive = self.show_text
        else:
            return
        self.request.start(path, dict(job, hover=True), receive, lambda ok, error: None)

    def show_image(self, data):
        image = QImage.fromData(data)
        if not image.isNull():
            self.content.setPixmap(QPixmap.fromImage(image).scaled(
                self.content.contentsRect().size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def show_text(self, data):
        try:
            doc = json.loads(data)
            if "entries" in doc:
                text = "\n".join(entry[0] for entry in doc["entries"][:16]) or "Empty Archive"
            else:
                text = doc["text"]
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            return
        if isinstance(text, str):
            self.content.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            self.content.setText(text[:4096] or "Empty File")
