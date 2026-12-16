"""Inline comparisons. Both selected inputs are decoded together in the jail."""

import json
import os

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


def kind_for(window):
    if len(window.selection) != 2 or window.selection[0] == window.selection[1]:
        return None
    if not all(os.path.isfile(p) or os.path.isdir(p) for p in window.selection):
        return None
    kinds = {window.classify(p)[0] for p in window.selection}
    if kinds == {"json"}:
        return "json"
    if kinds <= {"text", "json", "csv", "markdown", "html"}:
        return "text"
    if kinds <= {"svg", "image", "anim"}:
        return "image"
    if len(kinds) == 1 and kinds <= {"audio", "video", "pdf", "folder"}:
        return kinds.pop()


def _button(shell, label, callback):
    button = QPushButton(label)
    button.setObjectName("barBtn")
    button.setFixedSize(button.fontMetrics().horizontalAdvance(label) + 24, 26)
    button.clicked.connect(callback)
    shell.bar.add_control(button)
    return button


def _table(headers, rows):
    table = QTableWidget(len(rows), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    table.setAlternatingRowColors(True)
    for i, row in enumerate(rows):
        if len(row) != len(headers):
            raise ValueError
        for j, text in enumerate(row):
            item = QTableWidgetItem(str(text))
            item.setToolTip(str(text))
            table.setItem(i, j, item)
    return table


def _folders(shell, doc):
    rows = doc["rows"]
    table = _table(["Path", "Status", "Left", "Right"], rows)
    table.setAccessibleName("Folder Comparison")
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
    table.setSortingEnabled(True)
    table.sortByColumn(1, Qt.AscendingOrder)
    counts = {}
    for i in range(len(rows)):
        item = table.item(i, 1)
        status = item.text()
        counts[status] = counts.get(status, 0) + 1
        colour = dict(Added="ok", Removed="close_hover", Modified="warn").get(status, "text_muted")
        item.setForeground(QColor(shell.theme[colour]))
    shell.set_body(table)
    shell.bar.set_stats(list(counts.items()) or [("Items", "0")])
    shell.status.set_parts(["Left to right", "Links are compared without following them."])
    if counts.get("Unchecked"):
        shell.banner.show_message(
            "Some files were unreadable or exceeded the 64 MiB content budget per folder.", "info"
        )


def _text(window, shell, doc, kind):
    import quickview as q

    changes = doc["changes"]
    body = QWidget()
    body.setObjectName("splitDiff")
    layout = QHBoxLayout(body)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(1)
    editors = []
    for side, column in enumerate(doc["columns"]):
        edit = QPlainTextEdit()
        edit.setAccessibleName(window.selection[side])
        edit.setReadOnly(True)
        edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        edit.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        font = QFont(q.SETTINGS["code_font"])
        font.setStyleHint(QFont.Monospace)
        font.setPixelSize(q.SETTINGS["code_size"])
        edit.setFont(font)
        edit.setPlainText(column["text"])
        window._paint_spans(edit, column["spans"], column["styles"])
        highlights = []
        for start, left, right in changes:
            for offset in range((left, right)[side]):
                block = edit.document().findBlockByNumber(start + offset)
                if not block.isValid():
                    raise ValueError
                mark = QTextEdit.ExtraSelection()
                mark.cursor = QTextCursor(block)
                colour = QColor("#48be81" if side else "#f55a68")
                colour.setAlpha(60)
                mark.format.setBackground(colour)
                mark.format.setProperty(QTextFormat.FullWidthSelection, True)
                highlights.append(mark)
        edit.setExtraSelections(highlights)
        editors.append(edit)
        layout.addWidget(edit)
    first, second = editors
    for getter in ("verticalScrollBar", "horizontalScrollBar"):
        a, b = getattr(first, getter)(), getattr(second, getter)()
        a.valueChanged.connect(b.setValue)
        b.valueChanged.connect(a.setValue)
    shell.set_body(body)
    shell.bar.set_stats(
        [
            ("Changes", str(len(changes))),
            ("Left", f"−{sum(c[1] for c in changes)}"),
            ("Right", f"+{sum(c[2] for c in changes)}"),
        ]
    )
    note = "JSON sorted by key" if kind == "json" else "Aligned Lines"
    if not changes:
        shell.status.set_parts(["No differences", note])
        return
    position = 0

    def move(delta):
        nonlocal position
        position = (position + delta) % len(changes)
        row = changes[position][0]
        for edit in editors:
            edit.setTextCursor(QTextCursor(edit.document().findBlockByNumber(row)))
            edit.centerCursor()
        shell.status.set_parts([f"Change {position + 1} of {len(changes)}", note])

    _button(shell, "Previous", lambda: move(-1))
    _button(shell, "Next", lambda: move(1))
    move(0)


class _Pair(QWidget):
    def __init__(self, images, theme):
        super().__init__()
        self.setObjectName("pairVisual")
        self.setAccessibleName("Visual Comparison")
        self.mode = "Split"
        self.images = images
        self.theme = theme
        self.slider = None

    def switch(self, mode):
        self.mode = mode
        self.slider.setVisible(mode in ("Slider", "Overlay"))
        self.slider.setAccessibleName("Divider" if mode == "Slider" else "Opacity")
        self.setCursor(Qt.SplitHCursor if mode == "Slider" else Qt.ArrowCursor)
        self.update()

    def mousePressEvent(self, event):
        if self.mode == "Slider" and event.buttons() & Qt.LeftButton:
            self.slider.setValue(round(100 * event.position().x() / max(self.width(), 1)))
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.mode == "Slider":
            self.mousePressEvent(event)
        else:
            super().mouseMoveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor(self.theme["bg"]))
        split = self.mode == "Split"
        width = self.width() // 2 if split else self.width()
        fraction = self.slider.value() / 100 if self.slider else 0.5
        divider = round(self.width() * fraction) if self.mode == "Slider" else width
        for i, image in enumerate(self.images):
            rect = QRect(i * width if split else 0, 0, width, self.height())
            if image is None:
                painter.setPen(QColor(self.theme["text_muted"]))
                painter.drawText(rect, Qt.AlignCenter, "Unavailable")
                continue
            dest = QRect(image.rect())
            dest.setSize(image.size().scaled(rect.size(), Qt.KeepAspectRatio))
            dest.moveCenter(rect.center())
            if i:
                if self.mode == "Slider":
                    painter.setClipRect(divider, 0, width - divider, self.height())
                elif self.mode == "Overlay":
                    painter.setOpacity(fraction)
                elif self.mode == "Difference":
                    painter.setCompositionMode(QPainter.CompositionMode_Difference)
            painter.drawImage(dest, image)
        if split or self.mode == "Slider":
            painter.setClipping(False)
            painter.setPen(QColor(self.theme["line" if split else "text_bright"]))
            painter.drawLine(divider, 0, divider, self.height())
        painter.end()


def _slider(shell, name, value):
    slider = QSlider(Qt.Horizontal)
    slider.setAccessibleName(name)
    slider.setRange(0, 100)
    slider.setFixedWidth(180)
    slider.setValue(value)
    shell.status.layout().addWidget(slider)
    return slider


def _visual(shell, kind, doc, images, update):
    view = _Pair(images, shell.theme)
    if kind in ("video", "audio"):
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(view, 1)
        table = _table(["Property", "Left", "Right"], doc["rows"])
        table.setAccessibleName("Stream Comparison")
        shell.bar.set_stats(
            [("Stream", kind.title()), ("Differences", str(sum(row[1] != row[2] for row in doc["rows"])))]
        )
        for i, row in enumerate(doc["rows"]):
            if row[1] != row[2]:
                table.item(i, 0).setForeground(QColor(shell.theme["warn"]))
        layout.addWidget(table, 1)
        shell.set_body(body)
        if kind == "video":
            slider = _slider(shell, "Time", 0)
            timer = QTimer(slider)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: update(slider.value()))
            slider.valueChanged.connect(lambda: timer.start(180))
        else:
            shell.status.set_parts(["Waveforms", "First 10 minutes"])
    elif kind == "image":
        shell.set_body(view)
        view.slider = _slider(shell, "Divider", 50)
        view.slider.valueChanged.connect(view.update)
        view.slider.hide()
        shell.mode_changed.connect(view.switch)
        shell.status.set_parts(doc["sizes"], ["Preview Resolution"])
    else:
        shell.set_body(view)
    return view


def show(window, kind):
    import quickview as q

    paths = list(window.selection)
    names = [os.path.basename(path) or path for path in paths]
    window.titlebar.title.setText("   ↔   ".join(names))
    modes = ("Split", "Slider", "Overlay", "Difference") if kind == "image" else ()
    shell = window._make_shell(window._file_icon(paths[0]), modes, side=False)
    shell.setStyleSheet(
        shell.styleSheet() + "#splitDiff { background: %(line)s; }"
        "QTableWidget,QPlainTextEdit { background: %(bg)s; alternate-background-color: %(bg_alt)s; "
        "color: %(text)s; selection-background-color: %(accent)s; selection-color: %(accent_text)s;"
        "border: none; gridline-color: %(line)s; }"
        "QHeaderView::section { background: %(bg_alt)s; color: %(text_soft)s; padding: 6px; border: none; }"
        % shell.theme
    )
    _button(shell, "Single", lambda: window.show_file(window.current_path))
    if kind == "pdf":
        prev = _button(shell, "Previous", lambda: load(current - 1))
        next_page = _button(shell, "Next", lambda: load(current + 1))
        prev.setEnabled(False)
        next_page.setEnabled(False)
    current = 0
    visual = None

    def load(index):
        if window._shell is not shell:
            return
        window._cancel_render()
        if not visual:
            shell.status.set_parts(["Comparing…"])
        job = dict(
            op="compare", second_path=paths[1], names=names, kind=kind, index=index, style=q.CODE_STYLE
        )
        frames = []

        def done(ok, error):
            nonlocal visual, current
            if window._shell is not shell or window._render_job is not task:
                return
            window._render_job = None
            shell.status.set_parts([])
            shell.banner.hide()
            try:
                if not ok or not frames or len(frames[0]) > 16 << 20:
                    raise ValueError
                doc = json.loads(frames[0])
                if kind == "folder":
                    _folders(shell, doc)
                elif kind in ("text", "json"):
                    _text(window, shell, doc, kind)
                else:
                    data = iter(frames[1:])
                    images = [
                        q.image_from_raw(next(data), spec) if spec else None for spec in doc["pixels"]
                    ]
                    if len(images) != 2 or any(im is not None and im.isNull() for im in images):
                        raise ValueError
                    if not visual:
                        visual = _visual(shell, kind, doc, images, load)
                    else:
                        visual.images = images
                        visual.update()
                    current = index
                    if kind == "pdf":
                        left, right = doc["counts"]
                        prev.setEnabled(index > 0)
                        next_page.setEnabled(index + 1 < min(max(left, right), q.PDF_MAX_PAGES))
                        shell.bar.set_stats(
                            [("Page", str(index + 1)), ("Left", str(left)), ("Right", str(right))]
                        )
                        shell.status.set_parts(["Matching Pages"])
                    elif kind == "video":
                        shell.status.set_parts([f"Time {doc['seconds']:.2f} s"])
            except (
                TypeError,
                KeyError,
                ValueError,
                AttributeError,
                IndexError,
                StopIteration,
                OverflowError,
                RecursionError,
            ):
                shell.banner.show_message(
                    "Comparison unavailable. Choose Single to browse each file.", "warn"
                )

        task = window._render_job = q.SandboxJob(window.pool, paths[0], job, frames.append, done, window)

    load(0)
