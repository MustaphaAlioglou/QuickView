"""A drill-down view of the bounded folder scan."""

import html
import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem, QWidget

from qv.preview.views import CATEGORY_COLOUR, category_of, human_size


class Sunburst(QWidget):
    def __init__(self, open_child, theme):
        super().__init__()
        self.open_child = open_child
        self.theme = theme
        self.setAccessibleName("Folder Size by Level")
        self.setMouseTracking(True)
        self.legend = QTreeWidget(self)
        self.legend.setHeaderLabels(["Largest Items", "Size", "Share"])
        self.legend.setRootIsDecorated(False)
        self.legend.header().setStretchLastSection(False)
        self.legend.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.legend.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.legend.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.legend.setMouseTracking(True)
        self.legend.itemEntered.connect(lambda item, _: self.highlight(item.text(0)))
        self.legend.itemActivated.connect(lambda item, _: open_child(item.text(0)))
        self.legend.currentItemChanged.connect(
            lambda item, _: self.highlight(item.text(0) if item else None)
        )
        self.total = None
        self.focused = None
        self.arcs = []

    def set_sizes(self, sizes, levels):
        self.total = sum(sizes.values())
        self.levels = levels
        self.rows = sorted(sizes.items(), key=lambda row: -row[1])
        self.focused = None
        self.legend.clear()
        self.depth = 1 + max(map(len, levels), default=0)
        self.key = {}
        for name, size in self.rows[:200]:
            kind = self.kind((name,))
            share = size * 100 / max(1, self.total)
            item = QTreeWidgetItem(
                self.legend, [name, human_size(size), f"{share:.1f}%"]
            )
            tile = QPixmap(10, 10)
            tile.fill(self.colour(kind))
            item.setIcon(0, QIcon(tile))
            for col in (1, 2):
                item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            item.setToolTip(0, f"{html.escape(name)} · {kind} · {share:.2f}%")
        self.update()

    def kind(self, parts):
        if parts in self.levels:
            return "Folder"
        from qv.app.window import _guess_mime

        return category_of(parts[-1], _guess_mime(parts[-1]))

    def colour(self, kind):
        return QColor(
            self.theme["accent"] if kind == "Folder" else CATEGORY_COLOUR[kind]
        )

    def highlight(self, name):
        self.focused = name
        self.update()

    def paintEvent(self, event):
        area = QRectF(self.rect())
        area.adjust(0, 40, 0, -56)
        centre = area.center()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor(self.theme["text"]))
        self.arcs.clear()
        if not self.total:
            p.drawText(
                area,
                Qt.AlignCenter,
                "Counting…" if self.total is None else "No files with content",
            )
            p.end()
            return
        radius = min(area.width(), area.height()) * 0.46
        hub = max(32, radius * 0.26)
        step = max(1, (radius - hub) / self.depth)

        def ring(depth):
            r = hub + step * depth
            return QRectF(centre.x() - r, centre.y() - r, r * 2, r * 2)

        def draw(rows, parent, start):
            depth = len(parent)
            for name, size in rows:
                span = size * 360 / self.total
                if span >= 0.35:
                    parts = (*parent, name)
                    relative = os.path.join(*parts)
                    kind = self.kind(parts)
                    base = self.colour(kind)
                    self.key[kind] = base
                    arc = QPainterPath()
                    arc.arcMoveTo(ring(depth), start)
                    arc.arcTo(ring(depth), start, -span)
                    arc.arcTo(ring(depth + 1), start - span, span)
                    arc.closeSubpath()
                    p.setPen(QPen(QColor(self.theme["bg"]), 1))
                    p.setBrush(base.darker(100 + depth * 8))
                    p.setOpacity(
                        1
                        if not self.focused
                        or relative == self.focused
                        or relative.startswith(self.focused + os.sep)
                        or self.focused.startswith(relative + os.sep)
                        else 0.34
                    )
                    p.drawPath(arc)
                    self.arcs.append((arc, relative, size))
                    if span >= 42 and step > 46 and depth < 3:
                        import math

                        mid = math.radians(start - span / 2)
                        r = hub + step * (depth + 0.5)
                        width = min(step * 0.87, r * math.radians(span) * 0.7, 156)
                        label = QRectF(
                            centre.x() + r * math.cos(mid) - width / 2,
                            centre.y() - r * math.sin(mid) - 17,
                            width,
                            34,
                        )
                        p.save()
                        p.setClipPath(arc)
                        p.setPen(
                            QColor(
                                "#161616"
                                if p.brush().color().lightness() > 118
                                else "#ffffff"
                            )
                        )
                        p.drawText(
                            label,
                            Qt.AlignCenter,
                            p.fontMetrics().elidedText(name, Qt.ElideMiddle, int(width))
                            + f"\n{span / 3.6:.1f}%",
                        )
                        p.restore()
                    if parts in self.levels:
                        draw(
                            sorted(self.levels[parts].items(), key=lambda row: -row[1]),
                            parts,
                            start,
                        )
                start -= span

        draw(self.rows, (), 90)
        p.setOpacity(1)
        p.setPen(QColor(self.theme["text"]))
        size = next(
            (n for _, name, n in self.arcs if name == self.focused),
            dict(self.rows[:200]).get(self.focused, self.total),
        )
        p.drawText(area, Qt.AlignCenter, human_size(size).replace(" ", "\n"))
        summary = (
            f"{self.focused}   ·   {human_size(size)}   ·   {size * 100 / self.total:.1f}%"
            if self.focused
            else f"{len(self.rows):,} items   ·   {self.depth} levels   ·   Select a sector to open"
        )
        p.drawText(
            QRectF(8, 4, self.width() - 16, 32),
            Qt.AlignCenter,
            p.fontMetrics().elidedText(
                summary, Qt.ElideMiddle, max(1, self.width() - 20)
            ),
        )
        x, y = 14, self.height() - 45
        for name, colour in self.key.items():
            width = p.fontMetrics().horizontalAdvance(name) + 30
            if x + width > self.width():
                x, y = 14, y + 20
            p.setPen(Qt.NoPen)
            p.setBrush(colour)
            p.drawEllipse(QRectF(x, y + 4, 10, 10))
            p.setPen(QColor(self.theme["text"]))
            p.drawText(QRectF(x + 15, y, width - 15, 18), Qt.AlignVCenter, name)
            x += width
        p.end()

    def hit(self, event):
        return next(
            ((name, n) for arc, name, n in self.arcs if arc.contains(event.position())),
            (None, 0),
        )

    def mouseMoveEvent(self, event):
        name, n = self.hit(event)
        self.highlight(name)
        self.setCursor(Qt.PointingHandCursor if name else Qt.ArrowCursor)
        self.setToolTip(
            f"{html.escape(name)} · {human_size(n)} · {n * 100 / self.total:.1f}%"
            if name
            else ""
        )

    def leaveEvent(self, event):
        self.highlight(None)

    def mouseReleaseEvent(self, event):
        name, _ = self.hit(event)
        if name and event.button() == Qt.LeftButton:
            self.open_child(name)
