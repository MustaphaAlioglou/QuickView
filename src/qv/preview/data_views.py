"""Interactive views for bounded tables and structured text."""

import math

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QBrush, QColor, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStyledItemDelegate,
    QTableView,
    QTableWidgetItem,
    QWidget,
)

from qv.preview import views


def split_source(shell, doc, settings):
    source = doc.get("split_source")
    if not isinstance(source, str) or not source:
        return
    button = shell.bar.add_button("Split", "Show Source Beside Preview")
    button.setObjectName("splitSource")
    button.setFixedWidth(button.fontMetrics().horizontalAdvance(button.text()) + 22)
    button.setCheckable(True)
    pane = None

    def toggle(show):
        nonlocal pane
        if pane is None:
            split = QSplitter(Qt.Horizontal)
            split.setChildrenCollapsible(False)
            split.addWidget(shell.body())
            pane = QPlainTextEdit()
            pane.setObjectName("dataSource")
            pane.setAccessibleName("Source")
            pane.setReadOnly(True)
            pane.setLineWrapMode(QPlainTextEdit.NoWrap)
            pane.setPlainText(
                source[:128000]
                + ("\n… [Source truncated]" if len(source) > 128000 else "")
            )
            split.addWidget(pane)
            split.setSizes([450, 300])
            shell.set_body(split)
        pane.setVisible(show)

    button.toggled.connect(toggle)
    # A HAR source can contain cookies and bearer tokens. Always require an explicit reveal.
    if settings["data_view"] == "split" and not doc.get("sensitive_source"):
        button.setChecked(True)


def progress(name, done, total):
    bar = QProgressBar()
    bar.setObjectName("dataProgress")
    bar.setAccessibleName(name)
    bar.setRange(0, max(1, total))
    bar.setValue(done)
    bar.setFormat(f"{name}   %v/{total}")
    return bar


def relationships(edges, theme):
    scene = QGraphicsScene()
    graph = QGraphicsView(scene)
    scene.setParent(graph)
    graph.setAccessibleName("Foreign Keys")
    graph.setBackgroundBrush(QColor(theme["bg"]))
    descriptions = []
    for i, (child, field, parent, key) in enumerate(edges[:100]):
        y = i * 64
        names = [f"{child}.{field}", f"{parent}.{key or 'Primary Key'}"]
        descriptions.append(" → ".join(names))
        for x, name in zip((0, 284), names):
            scene.addRect(
                x,
                y,
                228,
                44,
                QPen(QColor(theme["line"])),
                QBrush(QColor(theme["bg_alt"])),
            )
            label = scene.addSimpleText(
                graph.fontMetrics().elidedText(name, Qt.ElideMiddle, 210)
            )
            label.setToolTip(name.replace("<", "&lt;"))
            label.setBrush(QColor(theme["text"]))
            label.setPos(x + 8, y + 12)
        pen = QPen(QColor(theme["accent"]), 2)
        scene.addLine(228, y + 22, 284, y + 22, pen)
        for dy in (-6, 6):
            scene.addLine(275, y + 22 + dy, 284, y + 22, pen)
    graph.setAccessibleDescription("\n".join(descriptions))
    return graph


def _number(text):
    try:
        n = float(text)
    except (ValueError, TypeError, OverflowError):
        return None
    return n if math.isfinite(n) else None


class NumericItem(QTableWidgetItem):
    def __lt__(self, other):
        left, right = _number(self.text()), _number(other.text())
        if left is None or right is None:
            return super().__lt__(other) if left is right else right is None
        return left < right


class Cells(QStyledItemDelegate):
    def __init__(self, table, columns, settings):
        super().__init__(table)
        self.columns = columns
        self.ranges = {}
        self.numbers = settings["data_numbers"]
        self.colour = {"blue": "#399ae8", "amber": "#e69a25", "violet": "#aa76ff"}.get(
            settings["data_colours"]
        )
        self.hints = settings.get("colour_hints") == "on"

    def initStyleOption(self, style, index):
        super().initStyleOption(style, index)
        column = index.column()
        if not style.text.strip() or (
            getattr(self, "database", False) and style.text == "NULL"
        ):
            if self.colour:
                style.backgroundBrush = QBrush(QColor("#55df6559"))
                if self.hints:
                    style.text = "∅"
            return
        if column >= len(self.columns):
            return
        stats = self.columns[column]
        if stats.get("type") not in ("Decimal", "Integer"):
            return
        n = _number(style.text)
        if n is None:
            return
        if self.numbers == "grouped":
            style.text = (
                f"{int(style.text):,}"
                if style.text.lstrip("+-").isdigit() and style.text.isascii()
                else f"{n:,}"
            )
        elif self.numbers == "scientific":
            style.text = f"{n:.4e}"
        if self.colour:
            low, high = self.ranges.get(column, (stats["min"], stats["max"]))
            if low <= n <= high:
                ratio = (n - low) / (high - low) if high > low else 1
                if math.isfinite(ratio):
                    color = QColor(self.colour)
                    color.setAlpha(28 + round(80 * ratio))
                    style.backgroundBrush = QBrush(color)


class Frozen(QTableView):
    """Overlay pinned columns from the same model, including filtered rows."""

    def __init__(self, table):
        super().__init__(table)
        self.table = table
        self.setObjectName("frozenColumns")
        self.setAccessibleName("Frozen Columns")
        self.setFocusPolicy(Qt.NoFocus)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setFrameShape(QTableView.NoFrame)
        self.setModel(table.model())
        self.setSelectionModel(table.selectionModel())
        self.setItemDelegate(table.itemDelegate())
        self.verticalHeader().hide()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(table.verticalScrollMode())
        self.verticalScrollBar().valueChanged.connect(
            table.verticalScrollBar().setValue
        )
        table.verticalScrollBar().valueChanged.connect(
            self.verticalScrollBar().setValue
        )
        self.verticalHeader().setDefaultSectionSize(
            table.verticalHeader().defaultSectionSize()
        )
        table.verticalHeader().sectionResized.connect(
            lambda i, old, new: self.setRowHeight(i, new)
        )
        header = table.horizontalHeader()
        if isinstance(header, views.StatHeader):
            self.setHorizontalHeader(
                views.StatHeader(header.theme, header.names, header.stats, self)
            )
        self.horizontalHeader().setStretchLastSection(False)
        self.horizontalHeader().sectionClicked.connect(header.sectionClicked.emit)
        self.count = 0
        header.sectionResized.connect(self.position)
        table.viewport().installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.position()
        return False

    def pin(self, count):
        self.count = count
        if count:
            for c in range(self.model().columnCount()):
                self.setColumnHidden(c, c >= count)
            for r in range(self.model().rowCount()):
                self.setRowHidden(r, self.table.isRowHidden(r))
                if not self.table.isRowHidden(r) and self.rowHeight(
                    r
                ) != self.table.rowHeight(r):
                    self.setRowHeight(r, self.table.rowHeight(r))
            self.position()
        self.setVisible(count > 0)

    def position(self):
        if not self.count:
            return
        table = self.table
        width = 0
        for c in range(self.count):
            self.setColumnWidth(c, table.columnWidth(c))
            width += table.columnWidth(c)
        rect = table.viewport().geometry()
        height = table.horizontalHeader().height()
        self.horizontalHeader().setFixedHeight(height)
        self.setGeometry(
            rect.x(),
            rect.y() - height,
            min(width, rect.width() * 2 // 3),
            rect.height() + height,
        )
        self.verticalScrollBar().setValue(table.verticalScrollBar().value())
        self.raise_()


def decorate(table, columns, settings):
    if columns is None:
        # Database metadata doesn't specify which SQLite cells are actually numeric.
        columns = []
        for col in range(table.columnCount()):
            values = [
                table.item(r, col).text()
                for r in range(table.rowCount())
                if table.item(r, col)
            ]
            numbers = [_number(v) for v in values if v not in ("", "NULL")]
            if numbers and None not in numbers:
                columns.append(
                    {"type": "Decimal", "min": min(numbers), "max": max(numbers)}
                )
            else:
                columns.append({})
        database = True
    else:
        database = False
    delegate = Cells(table, columns, settings)
    delegate.database = database
    table.setItemDelegate(delegate)
    table.frozen = Frozen(table)
    table.frozen.pin(min(settings["data_freeze"], max(0, table.columnCount() - 1)))


def table_controls(inspector, table, col=0):
    delegate = table.itemDelegate()
    if table.columnCount() > 1:
        row = QSpinBox()
        row.setRange(0, min(table.columnCount() - 1, 3))
        row.setObjectName("freezeCount")
        row.setAccessibleName("Frozen Columns")
        row.setValue(table.frozen.count)
        row.valueChanged.connect(table.frozen.pin)
        inspector._row(QLabel("Frozen Columns"), row)
    if delegate.database:
        numeric = [i for i, stat in enumerate(delegate.columns) if "min" in stat]
        if not numeric:
            return
        col = numeric[0]
    if not 0 <= col < len(delegate.columns):
        return
    stats = delegate.columns[col]
    if delegate.colour and stats.get("type") in ("Integer", "Decimal"):
        low, high = stats["min"], stats["max"]
        inputs = []
        if delegate.database:
            from PySide6.QtWidgets import QComboBox

            fields = inspector._add(QComboBox())
            fields.setAccessibleName("Highlight Column")
            for i in numeric:
                fields.addItem(table.horizontalHeaderItem(i).text(), i)
        for i, label in enumerate(("Minimum", "Maximum")):
            field = QLineEdit()
            field.setObjectName("range" + label)
            field.setAccessibleName("Highlight " + label)
            field.setPlaceholderText(str((low, high)[i]))
            if col in delegate.ranges:
                field.setText(str(delegate.ranges[col][i]))
            inputs.append(field)
            inspector._row(QLabel("Highlight " + label), field)

        def update():
            values = [
                _number(field.text()) if field.text() else fallback
                for field, fallback in zip(inputs, (low, high))
            ]
            if None not in values:
                delegate.ranges[col] = values
                table.viewport().update()
                table.frozen.viewport().update()

        for field in inputs:
            field.textChanged.connect(update)
        if delegate.database:

            def switch():
                nonlocal col, low, high
                col = fields.currentData()
                low, high = (delegate.columns[col][k] for k in ("min", "max"))
                for i, field in enumerate(inputs):
                    field.blockSignals(True)
                    field.setText(
                        str(delegate.ranges[col][i]) if col in delegate.ranges else ""
                    )
                    field.setPlaceholderText(str((low, high)[i]))
                    field.blockSignals(False)

            fields.currentIndexChanged.connect(switch)
            table.currentCellChanged.connect(
                lambda r, c, *_: (
                    fields.setCurrentIndex(numeric.index(c)) if c in numeric else None
                )
            )
    hist = stats.get("hist") or []
    top = stats.get("top", [])
    if top:
        hist = [n for _, n in top]
    if hist:
        button = inspector._add(QPushButton("Distribution"))
        button.setCheckable(True)
        button.setObjectName("distribution")
        panel = inspector._add(QWidget())
        panel.setObjectName("distributionBars")
        lay = QFormLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        for i, count in enumerate(hist[:20]):
            label = top[i][0][:12] if top else f"Bin {i + 1}"
            if stats.get("type") in ("Integer", "Decimal"):
                lo, hi = stats["min"], stats["max"]
                label = f"{lo + (hi - lo) * i / len(hist):.3g}–{lo + (hi - lo) * (i + 1) / len(hist):.3g}"
            bar = progress(label, count, max(hist))
            bar.setFormat(str(count))
            caption = QLabel()
            caption.setTextFormat(Qt.PlainText)
            caption.setText(label)
            lay.addRow(caption, bar)
        panel.hide()
        button.toggled.connect(panel.setVisible)


def model_controls(shell, mesh, doc, settings):
    import base64

    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtWidgets import QComboBox

    from qv.desktop import config

    inspector = shell.inspector
    inspector.section("Environment")

    def picker(key, name, title):
        box = QComboBox()
        box.setObjectName(name)
        box.setAccessibleName(title)
        for choice in config._CHOICES[key]:
            box.addItem(choice.title(), choice)
        box.setCurrentIndex(box.findData(settings[key]))
        inspector._row(QLabel(title), box)
        return box

    bg = picker("model_background", "modelBackground", "Background")
    if not mesh.points:
        light = picker("model_light", "modelLight", "Lighting")

        def illuminate():
            mesh.light = light.currentData()
            mesh.lit = mesh.light != "unlit"
            mesh.update()

        light.currentIndexChanged.connect(illuminate)
        illuminate()

    def background():
        mesh.background = bg.currentData()
        mesh.update()

    bg.currentIndexChanged.connect(background)
    background()

    materials = doc.get("materials", [])[:100]
    if materials:
        inspector.section("Materials")
        picker = QComboBox()
        picker.setAccessibleName("Material")
        picker.setObjectName("materialPicker")
        for label, colour in materials:
            picker.addItem(label[:100], colour)
        inspector._add(picker)
        swatch = inspector._add(QLabel())

        def choose():
            color = QColor(picker.currentData() or "")
            swatch.setText(
                color.name().upper() if color.isValid() else "No embedded colour"
            )
            swatch.setStyleSheet(
                f"border-left: 14px solid {color.name()}; padding-left: 6px;"
                if color.isValid()
                else ""
            )

        picker.currentIndexChanged.connect(choose)
        choose()

    textures = doc.get("textures", [])[:8]
    if textures:
        inspector.section("Textures")
        box = QComboBox()
        box.setAccessibleName("Texture")
        box.setObjectName("texturePicker")
        pixmaps = []
        for name, info, *sample in textures:
            pix = QPixmap()
            if sample:
                width, height, encoded = sample
                if not (
                    type(width) is int
                    and 0 < width <= 200
                    and type(height) is int
                    and 0 < height <= 160
                ):
                    raise ValueError("Invalid texture dimensions")
                pixels = base64.b64decode(encoded, validate=True)
                if len(pixels) != width * height * 4:
                    raise ValueError("Invalid texture")
                pix = QPixmap.fromImage(
                    QImage(pixels, width, height, QImage.Format_RGBA8888).copy()
                )
            pixmaps.append(pix)
            box.addItem(f"{name} · {info}")
        inspector._add(box)
        label = inspector._add(QLabel())
        label.setObjectName("textureSample")
        label.setAlignment(Qt.AlignCenter)

        def display(i):
            label.setPixmap(pixmaps[i])
            label.setAccessibleName(box.itemText(i))

        box.currentIndexChanged.connect(display)
        display(0)
