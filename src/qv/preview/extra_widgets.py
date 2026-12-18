"""Qt presentation of bounded data received from the isolated format readers."""

import base64
import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPixmap,
    QPolygonF,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)


def notebook(cells):
    # Insert text only. Saved notebook HTML, scripts, links and embeds stay inert.
    view = QTextBrowser()
    view.setOpenLinks(False)
    view.setReadOnly(True)
    view.document().setDocumentMargin(22)
    cursor = view.textCursor()
    for index, (kind, source, output) in enumerate(cells, 1):
        if kind == "markdown":
            for line in source.splitlines():
                fmt = QTextCharFormat()
                heading = len(line) - len(line.lstrip("#"))
                if 1 <= heading <= 6 and line[heading:].startswith(" "):
                    fmt.setFontWeight(QFont.Bold)
                    fmt.setFontPointSize(max(12, 23 - heading * 2))
                    line = line[heading + 1 :]
                elif line.startswith(("- ", "* ")):
                    line = "•  " + line[2:]
                cursor.insertText(line + "\n", fmt)
        else:
            mono = QTextCharFormat()
            mono.setFontFamilies(["monospace"])
            label = QTextCharFormat()
            label.setFontWeight(QFont.Bold)
            cursor.insertText(f"Cell {index}\n", label)
            cursor.insertText(source.rstrip() + "\n", mono)
            if output:
                cursor.insertText("Output\n", label)
                cursor.insertText(output.rstrip() + "\n", mono)
        cursor.insertBlock()
    return view


class Mesh(QWidget):
    def __init__(self, triangles, colour):
        super().__init__()
        self.triangles = triangles
        self.colour = QColor(colour)
        self.setCursor(Qt.OpenHandCursor)
        self.reset()

    def reset(self):
        self.yaw, self.pitch, self.zoom = -0.5, 0.35, 1
        self.update()

    def mousePressEvent(self, event):
        self.previous = event.position()
        self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            delta = event.position() - self.previous
            self.previous = event.position()
            self.yaw += delta.x() / 110
            self.pitch += delta.y() / 110
            self.update()

    def mouseReleaseEvent(self, event):
        self.setCursor(Qt.OpenHandCursor)

    def wheelEvent(self, event):
        self.zoom = max(
            0.2, min(5, self.zoom * (1.1 if event.angleDelta().y() > 0 else 0.91))
        )
        self.update()

    def paintEvent(self, _event):
        cy, sy = math.cos(self.yaw), math.sin(self.yaw)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)

        def rotate(x, y, z):
            x, z = cy * x + sy * z, cy * z - sy * x
            return x, cp * y - sp * z, cp * z + sp * y

        faces = [[rotate(*p) for p in face] for face in self.triangles]
        faces.sort(key=lambda face: sum(p[2] for p in face))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        scale = min(self.width(), self.height()) * 0.37 * self.zoom
        painter.scale(scale, -scale)
        for face in faces:
            (x, y, z), b, c = face
            u, v, w = b[0] - x, b[1] - y, b[2] - z
            a, b, c = c[0] - x, c[1] - y, c[2] - z
            nx, ny, nz = v * c - w * b, w * a - u * c, u * b - v * a
            light = abs(-0.3 * nx + 0.4 * ny + 0.86 * nz) / (
                math.hypot(nx, ny, nz) or 1
            )
            painter.setBrush(self.colour.lighter(round(50 + light * 75)))
            painter.setPen(self.colour.darker(170))
            pen = painter.pen()
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y, _ in face]))
        painter.end()


def _swatches(window, doc):
    widget = QWidget()
    layout = QVBoxLayout(widget)
    if doc["gradient"]:
        gradient = QLinearGradient(0, 0, 720, 0)
        for fraction, colour in doc["gradient"]:
            gradient.setColorAt(fraction, QColor(colour))
        band = QPixmap(720, 80)
        painter = QPainter(band)
        painter.fillRect(band.rect(), gradient)
        painter.end()
        label = QLabel()
        label.setPixmap(band)
        label.setScaledContents(True)
        label.setFixedHeight(80)
        layout.addWidget(label)
    items = QListWidget()
    for colour, name in doc["swatches"]:
        item = QListWidgetItem(f"   {colour.upper()}    {name}")
        item.setData(Qt.UserRole, colour)
        item.setBackground(QColor(colour))
        item.setForeground(
            QColor("white" if QColor(colour).lightness() < 135 else "black")
        )
        item.setSizeHint(
            item.sizeHint().expandedTo(items.fontMetrics().size(0, "    ")) * 2
        )
        items.addItem(item)
    items.itemClicked.connect(
        lambda item: window._copy_text(item.data(Qt.UserRole), "Colour copied")
    )
    items.setCurrentRow(0)
    layout.addWidget(items)
    return widget


def _font(window, shell, doc, options, reload):
    sample = QLineEdit(options.get("sample", ""))
    sample.focusInEvent = window._wrap_focus(sample.focusInEvent, False)
    sample.focusOutEvent = window._wrap_focus(sample.focusOutEvent, True)
    sample.setPlaceholderText("Type a sample and press Enter")
    sample.setMaxLength(160)
    sample.setMinimumWidth(145)
    sample.returnPressed.connect(lambda: reload(sample=sample.text(), characters=False))
    shell.bar.add_control(sample)
    if len(doc["families"]) > 1:
        families = QComboBox()
        families.addItems(doc["families"])
        families.setCurrentText(doc["family"])
        families.currentTextChanged.connect(lambda name: reload(family=name, start=0))
        shell.bar.add_control(families)
    if doc["characters"]:
        for label, delta in (("Previous", -256), ("Next", 256)):
            target = options.get("start", 0) + delta
            button = QPushButton(label)
            button.setEnabled(0 <= target < doc["characters"])
            button.clicked.connect(lambda _, start=target: reload(start=start))
            shell.bar.add_control(button)
    from qv.preview import views

    # Decoders stay in the jail. The preview is a fixed-size raw ARGB32 buffer.
    data = base64.b64decode(doc["pixels"], validate=True)
    if len(data) != 1120 * 900 * 4:
        raise ValueError("Invalid font specimen")
    pix = QPixmap.fromImage(QImage(data, 1120, 900, QImage.Format_ARGB32).copy())
    shell.inspector.kv("Family", doc["family"])
    return views.ImageCanvas(pix)


def body(window, shell, doc, options, reload):
    kind = doc["kind"]
    if kind == "Notebook":
        return notebook(doc["cells"])
    if kind == "3D Model":
        mesh = Mesh(doc["triangles"], window.theme["accent"])
        button = QPushButton("Reset")
        button.clicked.connect(mesh.reset)
        shell.bar.add_control(button)
        shell.status.set_parts(["Drag to rotate", "Scroll to zoom"])
        return mesh
    if kind == "Font":
        return _font(window, shell, doc, options, reload)
    if kind in ("Palette", "Gradient"):
        shell.status.set_parts(["Click a colour to copy its HEX value"])
        return _swatches(window, doc)
    if kind == "SQLite":
        tables = QComboBox()
        tables.addItems(doc["tables"])
        tables.setCurrentText(doc["table"])
        tables.setMaximumWidth(240)
        tables.currentTextChanged.connect(lambda name: reload(table=name))
        shell.bar.add_control(tables)
    rows = doc["rows"]
    headers = doc["headers"]
    table = QTableWidget(len(rows), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.verticalHeader().setVisible(kind == "SQLite")
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            item = QTableWidgetItem(str(text))
            item.setToolTip(str(text).replace("<", "&lt;"))
            table.setItem(r, c, item)
    header = table.horizontalHeader()
    header.setMaximumSectionSize(320)
    table.resizeColumnsToContents()
    header.setMaximumSectionSize(10000)
    header.setStretchLastSection(True)
    header.setMinimumSectionSize(90)
    if kind != "SQLite":
        table.resizeRowsToContents()
    header.setSortIndicator(-1, Qt.AscendingOrder)
    table.setSortingEnabled(True)
    return table


def document_view(window, shell, doc, options, reload):
    from PySide6.QtWidgets import QTabWidget, QPlainTextEdit, QSpinBox
    from qv.preview import views

    tabs = QTabWidget()
    if doc.get("image_b64"):
        from qv.artcraft.ui import _preview_pixmap

        pix = _preview_pixmap(doc["image_b64"])
        image = views.ImageView(pix, "", window.theme)
        image.fitted.connect(
            window._zoom_bar(shell.status, (1, 800), 100, image.zoom, image.fit)
        )
        tabs.addTab(image, "Preview")
        tabs.currentChanged.connect(lambda i: shell.status.setVisible(i == 0))
    if doc.get("pages", 0) > 1:
        number = QSpinBox()
        number.setAccessibleName("Page")
        number.setRange(1, min(10000, doc["pages"]))
        number.setValue(options.get("page", 0) + 1)
        number.setSuffix(f" / {doc['pages']}")
        number.setKeyboardTracking(False)
        number.valueChanged.connect(lambda n: reload(page=n - 1))
        shell.bar.add_control(number)
    if "rows" in doc:
        tabs.addTab(
            body(window, shell, doc, options, reload),
            "Data" if "schema" in doc else "Details",
        )
    if doc.get("schema"):
        schema = {
            "kind": "Schema",
            "headers": ["Column", "Type / Reference"],
            "rows": doc["schema"],
        }
        tabs.addTab(body(window, shell, schema, options, reload), "Schema")
    if doc.get("source"):
        source = QPlainTextEdit()
        source.setReadOnly(True)
        source.setPlainText(doc["source"][:240000])
        tabs.addTab(source, doc.get("source_title", "Source"))
    return tabs
