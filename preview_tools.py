"""Navigation across the visible, already decoded preview."""

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QTextCursor
from PySide6.QtWidgets import (
    QListWidget,
    QPlainTextEdit,
    QStackedWidget,
    QTableWidget,
    QTextEdit,
    QTreeWidget,
    QWidget,
)


def search_target(shell):
    view = shell.body() if shell else None
    if isinstance(view, QStackedWidget):
        view = view.currentWidget()
    if isinstance(view, (QPlainTextEdit, QTextEdit, QListWidget, QTableWidget, QTreeWidget)):
        return view
    if view:
        return view.findChild(QTableWidget)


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
        from views import CATEGORY_COLOUR, category_of, human_size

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

        for rect, size, name in self._tiles(self.rect().adjusted(6, 6, -6, -6), self.sizes):
            tile = rect.adjusted(1, 1, -1, -1)
            if tile.isEmpty():
                continue
            label = name or "Other Files"
            self.tiles.append((tile, name, human_size(size)))
            colour = QColor(CATEGORY_COLOUR[category_of(label)])
            painter.fillRect(tile, colour.darker(215))
            metrics = painter.fontMetrics()
            if tile.width() < 40 or tile.height() < metrics.height() + 4:
                continue
            painter.setPen(Qt.white)
            text = metrics.elidedText(label, Qt.ElideMiddle, tile.width() - 14)
            if tile.height() > 48 and metrics.horizontalAdvance(human_size(size)) <= tile.width() - 14:
                text += "\n" + human_size(size)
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
        for i, (n, _) in enumerate(rows, 1):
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

    def mouseMoveEvent(self, event):
        import html

        self.setToolTip(
            next(
                (
                    html.escape(name or "Other Files") + " · " + size
                    for rect, name, size in self.tiles
                    if rect.contains(event.position().toPoint())
                ),
                "",
            )
        )

    def mouseDoubleClickEvent(self, event):
        for rect, name, _ in self.tiles:
            if name and rect.contains(event.position().toPoint()):
                self.open_child(name)
                return
