# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""Source and raw text previews with line numbers, folding and a minimap."""

import re

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QTextCursor, QTextFormat, QTextOption
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPlainTextDocumentLayout,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

_MARKERS = {"+": "#39b66b", "-": "#e25e58", "~": "#4b9dea"}
_COLOUR = re.compile(r"#(?:[a-f0-9]{3}|[a-f0-9]{6})\b|\brgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", re.IGNORECASE)


class _SpacedLayout(QPlainTextDocumentLayout):
    # QPlainTextEdit ignores QTextBlockFormat.lineHeight.
    def __init__(self, document, gap):
        super().__init__(document)
        self.gap = gap

    def blockBoundingRect(self, block):
        rect = super().blockBoundingRect(block)
        if block.isVisible():
            rect.adjust(0, 0, 0, self.gap)
        return rect


def configure_font(edit, settings):
    family = settings.get("code_font", "monospace")
    if not all(c.isalnum() or c in " -_." for c in family):
        family = "monospace"
    font = QFont(family)
    font.setStyleHint(QFont.Monospace)
    font.setPixelSize(settings.get("code_size", 12))
    font.setWeight({"medium": QFont.Medium, "bold": QFont.Bold}.get(settings.get("code_weight"), QFont.Normal))
    if hasattr(QFont, "Tag"):
        for tag in ("liga", "calt"):
            font.setFeature(QFont.Tag(tag), int(settings.get("code_ligatures", "on") == "on"))
    elif settings.get("code_ligatures") == "off":
        font.setStyleStrategy(QFont.PreferNoShaping)
    edit.setFont(font)
    doc = edit.document()
    gap = settings.get("code_spacing", 0)
    if gap != getattr(doc.documentLayout(), "gap", 0):
        doc.setDocumentLayout(_SpacedLayout(doc, gap))
    option = doc.defaultTextOption()
    flags = QTextOption.ShowTabsAndSpaces | QTextOption.ShowLineAndParagraphSeparators
    option.setFlags(option.flags() | flags if settings.get("code_invisibles") == "on" else option.flags() & ~flags)
    doc.setDefaultTextOption(option)
    return font


class _Gutter(QWidget):
    def __init__(self, view):
        super().__init__(view)
        self._view = view

    def sizeHint(self):
        return QSize(self._view.gutter_width(), 0)

    def paintEvent(self, event):
        self._view.paint_gutter(event)

    def mousePressEvent(self, event):
        view = self._view
        line = view.cursorForPosition(event.position().toPoint()).blockNumber() + 1
        view.fold(line)


class _Minimap(QWidget):
    def __init__(self, edit):
        super().__init__(edit)
        self.setFixedWidth(64)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Jump to Line")
        edit.verticalScrollBar().valueChanged.connect(self.update_map)

    def update_map(self, *_):
        self.update()

    def paintEvent(self, event):
        edit = self.parent()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(edit.theme["bg_alt"]))
        count = edit.blockCount()
        height = self.height()
        rows = min(count, max(1, height // 2))
        painter.setPen(QColor(edit.theme["text_muted"]))
        for i in range(rows):
            block = edit.document().findBlockByNumber(i * count // rows)
            text = block.text()[:100]
            if text.strip():
                y = i * height // rows
                painter.drawLine(3 + (len(text) - len(text.lstrip())) // 2, y,
                                 4 + len(text) // 2, y)
        start = edit.firstVisibleBlock().blockNumber()
        end = edit.cursorForPosition(edit.viewport().rect().bottomRight()).blockNumber()
        colour = QColor(edit.theme["text"])
        colour.setAlpha(48)
        painter.fillRect(0, start * height // count, self.width(), max(4, (end + 1 - start) * height // count), colour)

        for line, mark in edit.changes.items():
            painter.fillRect(0, (line-1)*height//count, 5, 3, QColor(_MARKERS[mark]))
        for diagnostic in edit.diagnostics:
            painter.fillRect(self.width()-5, diagnostic.cursor.blockNumber()*height//count, 5, 3, QColor("#ed6a65"))

    def mousePressEvent(self, event):
        edit = self.parent()
        line = int(edit.blockCount() * event.position().y() / max(1, self.height()))
        edit.go_to_line(max(1, min(edit.blockCount(), line + 1)))

    mouseMoveEvent = mousePressEvent


class CodeView(QPlainTextEdit):
    """Read-only text with line numbers, for source files and raw views."""

    def __init__(self, theme: dict, settings=None):
        super().__init__()
        self.theme = theme
        settings = settings or {}
        self.setReadOnly(True)
        self.setFrameShape(QFrame.NoFrame)
        self.settings = settings
        font = configure_font(self, settings)
        family = font.family()
        self.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {theme['bg']};"
            f" color: {theme['text_dim']}; border: none;"
            f" padding: 6px 4px; font-size: {font.pixelSize()}px; font-family: '{family}';"
            f" font-weight: {font.weight().value}; }}"
        )
        self.ensurePolished()
        self.setTabStopDistance(settings.get("code_indent", 4) * self.fontMetrics().horizontalAdvance(" "))
        self.semantic = []
        self.diagnostics = []
        self.changes = {}
        self.scope = None
        self.folds = {}
        self.collapsed = set()
        self._gutter = _Gutter(self)
        self.minimap = _Minimap(self)
        self.show_minimap(settings.get("code_minimap") == "on")
        self.blockCountChanged.connect(self._update_width)
        self.updateRequest.connect(self._update_gutter)
        self.cursorPositionChanged.connect(self._mark_line)
        self._update_width()

    def gutter_width(self) -> int:
        digits = max(len(str(max(1, self.blockCount()))), 3)
        return 18 + self.fontMetrics().horizontalAdvance("9") * digits

    def show_minimap(self, show):
        self.minimap.setVisible(show)
        self._update_width()

    def _update_width(self, *_):
        right = 0 if self.minimap.isHidden() else self.minimap.width()
        top = self.scope.height() if self.scope else 0
        self.setViewportMargins(self.gutter_width(), top, right, 0)
        self.minimap.update()

    def pin_scope(self, outline):
        ranges = [(n, self.folds[n], name) for _, name, n, _ in outline if n in self.folds]
        if not ranges:
            return
        ranges.sort()
        self.scope = QLabel(self)
        self.scope.setTextFormat(Qt.PlainText)
        self.scope.setFixedHeight(self.fontMetrics().height() + 10)
        self.scope.setIndent(10)
        self.scope.setStyleSheet(f"color:{self.theme['text_soft']};background:{self.theme['bg_alt']}")
        self.scope.setAccessibleName("Current Scope")
        self.scope.show()
        self._update_width()

        def update():
            line = self.firstVisibleBlock().blockNumber() + 1
            self.scope.setText(" › ".join(name for first, last, name in ranges if first <= line <= last))

        self.verticalScrollBar().valueChanged.connect(update)
        update()

    def _update_gutter(self, rect, dy):
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.minimap.setGeometry(self.viewport().geometry().right() + 1, cr.top(),
                                 self.minimap.width(), cr.height())
        if self.scope:
            self.scope.setGeometry(cr.left(), cr.top(), cr.width(), self.scope.height())
        self._gutter.setGeometry(QRect(cr.left(), self.viewport().geometry().top(),
                                       self.gutter_width(), cr.height()))

    def _mark_line(self):
        sel = QTextEdit.ExtraSelection()
        colour = QColor(self.theme["tree_hover"])
        sel.format.setBackground(colour)
        sel.format.setProperty(QTextFormat.FullWidthSelection, True)
        sel.cursor = self.textCursor()
        sel.cursor.clearSelection()
        selected = [sel] if self.settings.get("code_line", "on") == "on" else []
        if self.settings.get("code_matches") == "on":
            selected.extend(self._pair())
        self.setExtraSelections([*selected, *self.semantic, *self.diagnostics])
        self._gutter.update()
        self.minimap.update()

    def _pair(self):
        doc = self.document()
        cursor = self.textCursor().position()
        pairs = "()[]{}"
        for pos in (cursor, cursor - 1):
            if pos < 0 or (char := doc.characterAt(pos)) not in pairs:
                continue
            step = 1 if pairs.index(char) % 2 == 0 else -1
            close = pairs[pairs.index(char) + step]
            depth = 1
            # shortcut: textual matching within 8 KiB of the cursor, until parsers expose pairs.
            for offset in range(1, 8193):
                other = pos + offset * step
                if not 0 <= other < doc.characterCount() - 1:
                    break
                token = doc.characterAt(other)
                depth += (token == char) - (token == close)
                if not depth:
                    for at in sorted((pos, other)):
                        pair = QTextEdit.ExtraSelection()
                        pair.cursor = QTextCursor(doc)
                        pair.cursor.setPosition(at)
                        pair.cursor.setPosition(at + 1, QTextCursor.KeepAnchor)
                        pair.format.setBackground(QColor(self.theme["sel_tree"]))
                        pair.format.setFontUnderline(True)
                        yield pair
                    return
            break

    def fold(self, line):
        if line not in self.folds:
            return
        self.collapsed.symmetric_difference_update({line})
        self._apply_folds()

    def _apply_folds(self):
        hidden_until = 0
        doc = self.document()
        block = doc.firstBlock()
        while block.isValid():
            number = block.blockNumber() + 1
            visible = number > hidden_until
            if number in self.collapsed:
                hidden_until = max(hidden_until, self.folds[number])
            if visible != block.isVisible():
                block.setVisible(visible)
                block.setLineCount(1 if visible else 0)
            block = block.next()
        doc.markContentsDirty(0, doc.characterCount())
        self.viewport().update()
        self._gutter.update()

    def go_to_line(self, line: int):
        parents = {first for first in self.collapsed if first < line <= self.folds[first]}
        if parents:
            self.collapsed -= parents
            self._apply_folds()
        block = self.document().findBlockByNumber(max(line - 1, 0))
        if not block.isValid():
            return
        cursor = self.textCursor()
        cursor.setPosition(block.position())
        self.setTextCursor(cursor)
        self.centerCursor()

    def paintEvent(self, event):
        super().paintEvent(event)
        rainbow = self.settings.get("code_rainbow") == "on"
        swatches = self.settings.get("code_swatches") == "on"
        if not (self.folds or rainbow or swatches):
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor(self.theme["line"]))
        block = self.firstVisibleBlock()
        step = self.tabStopDistance()
        while block.isValid():
            rect = self.blockBoundingGeometry(block).translated(self.contentOffset())
            if rect.top() > event.rect().bottom():
                break
            if block.isVisible() and rect.bottom() >= event.rect().top():
                text = block.text()[:2048]
                if swatches:
                    for match in _COLOUR.finditer(text):
                        if match[1]:
                            rgb = list(map(int, match.groups()))
                            if max(rgb) > 255:
                                continue
                            colour = QColor(*rgb)
                        else:
                            colour = QColor(match[0])
                        cursor = QTextCursor(block)
                        offset = len(text[:match.start()].encode("utf-16-le")) // 2
                        cursor.setPosition(block.position() + offset)
                        point = self.cursorRect(cursor).bottomLeft()
                        painter.fillRect(point.x(), point.y()-2, 18, 3, colour)
                if not (rainbow or self.folds):
                    block = block.next()
                    continue
                text = text[:128]
                prefix = text[:len(text)-len(text.lstrip())]
                width = self.fontMetrics().horizontalAdvance(prefix.replace("\t", " " * max(1,round(step/self.fontMetrics().horizontalAdvance(" ")))))
                for i in range(min(24, round(width/step))):
                    x = round(self.contentOffset().x()+self.document().documentMargin()+step*i)
                    if rainbow:
                        painter.setPen(QColor.fromHsv((i * 65 + 190) % 360, 135, 190, 180))
                    painter.drawLine(x,round(rect.top()),x,round(rect.bottom()))
            block = block.next()
        painter.end()

    def set_changes(self, marks):
        if isinstance(marks, list):
            for mark in marks[:1000]:
                if (isinstance(mark, list) and len(mark) == 2 and type(mark[0]) is int
                        and 0 <= mark[0] <= self.blockCount() + 1 and mark[1] in ("+", "-", "~")):
                    self.changes[max(1, min(mark[0], self.blockCount()))] = mark[1]
        self.minimap.update()
        self._gutter.setToolTip("Git changes • + Added, − Deleted, ~ Modified")
        self._gutter.update()

    def jump_change(self, direction):
        if self.changes:
            rows = sorted(self.changes, reverse=direction < 0)
            current = self.textCursor().blockNumber() + 1
            self.go_to_line(next((r for r in rows if direction * (r - current) > 0), rows[0]))

    def paint_gutter(self, event):
        p = QPainter(self._gutter)
        p.fillRect(event.rect(), QColor(self.theme["bg"]))
        current = self.textCursor().blockNumber()
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block)
                    .translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        height = self.fontMetrics().height()
        muted = QColor(self.theme["text_muted"])
        bright = QColor(self.theme["text_soft"])
        p.setFont(self.font())
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                p.setPen(bright if number == current else muted)
                if number + 1 in self.folds:
                    p.drawText(0, top, 12, height, Qt.AlignCenter, "›" if number+1 in self.collapsed else "⌄")
                p.drawText(0, top, self._gutter.width() - 10, height,
                           Qt.AlignRight, str(number + 1))
                if mark := self.changes.get(number + 1):
                    p.setPen(QColor(_MARKERS[mark]))
                    p.drawText(self._gutter.width() - 10, top, 10, height, Qt.AlignCenter, mark)
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1
        p.end()
