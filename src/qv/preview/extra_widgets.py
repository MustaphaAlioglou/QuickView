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
    QDoubleSpinBox,
    QHeaderView,
    QSlider,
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
    def __init__(self, triangles, colour, colours=()):
        super().__init__()
        self.triangles = triangles
        self.colour = QColor(colour)
        self.materials = [QColor(c) if c else self.colour for c in colours]
        self.lit = True
        self.use_materials = True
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

        faces = [
            ([rotate(*p) for p in face], i) for i, face in enumerate(self.triangles)
        ]
        faces.sort(key=lambda face: sum(p[2] for p in face[0]))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        scale = min(self.width(), self.height()) * 0.37 * self.zoom
        painter.scale(scale, -scale)
        for face, index in faces:
            colour = (
                self.materials[index]
                if self.use_materials and index < len(self.materials)
                else self.colour
            )
            (x, y, z), b, c = face
            u, v, w = b[0] - x, b[1] - y, b[2] - z
            a, b, c = c[0] - x, c[1] - y, c[2] - z
            nx, ny, nz = v * c - w * b, w * a - u * c, u * b - v * a
            light = abs(-0.3 * nx + 0.4 * ny + 0.86 * nz) / (
                math.hypot(nx, ny, nz) or 1
            )
            painter.setBrush(
                colour.lighter(round(50 + light * 75)) if self.lit else colour
            )
            painter.setPen(colour.darker(170))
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
    if axes := doc.get("axes"):
        choices = QComboBox()
        choices.setAccessibleName("Variable Axis")
        choices.addItems(list(axes))
        value = QDoubleSpinBox()
        value.setKeyboardTracking(False)
        settings = options.get("axes", {})

        def select(tag):
            low, default, high = axes[tag]
            value.setAccessibleName(tag)
            value.setRange(low, high)
            value.setSingleStep((high - low) / 100)
            value.setValue(settings.get(tag, default))

        choices.currentTextChanged.connect(select)
        choices.setCurrentText(options.get("axis", choices.currentText()))
        select(choices.currentText())

        def apply():
            tag = choices.currentText()
            reload(
                axes={**settings, tag: value.value()}, axis=tag, sample=sample.text()
            )

        button = QPushButton("Apply")
        button.clicked.connect(apply)
        for control in (choices, value, button):
            shell.bar.add_control(control)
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
        mesh = Mesh(doc["triangles"], window.theme["accent"], doc.get("colours", []))
        for label, attr in (("Lighting", "lit"), ("Materials", "use_materials")):
            if attr == "use_materials" and not any(doc.get("colours", [])):
                continue
            toggle = QPushButton(label)
            toggle.setCheckable(True)
            toggle.setChecked(True)

            def change(checked, key=attr):
                setattr(mesh, key, checked)
                mesh.update()

            toggle.toggled.connect(change)
            shell.bar.add_control(toggle)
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
            if kind == "Patch" and row[1] != row[3] and row[c // 2 * 2]:
                item.setBackground(QColor("#553338" if c < 2 else "#234c3a"))
                item.setForeground(QColor("white"))
            table.setItem(r, c, item)
    header = table.horizontalHeader()
    header.setMaximumSectionSize(320)
    table.resizeColumnsToContents()
    header.setMaximumSectionSize(10000)
    header.setStretchLastSection(True)
    if kind == "Patch":
        header.setMinimumSectionSize(32)
        header.setStretchLastSection(False)
        for col in (0, 2):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
            header.setSectionResizeMode(col + 1, QHeaderView.Stretch)
    else:
        header.setMinimumSectionSize(90)
    if kind != "SQLite":
        table.resizeRowsToContents()
    header.setSortIndicator(-1, Qt.AscendingOrder)
    table.setSortingEnabled(kind != "Patch")
    return table


def document_view(window, shell, doc, options, reload):
    from PySide6.QtWidgets import QTabWidget, QPlainTextEdit, QSpinBox
    from qv.preview import views

    tabs = QTabWidget()
    if doc.get("html"):

        class OfflineText(QTextBrowser):
            def loadResource(self, kind, url):
                return None

        view = OfflineText()
        view.setOpenLinks(False)
        view.document().setDocumentMargin(24)
        view.setHtml(doc["html"])
        tabs.addTab(view, "Preview")
    if doc.get("image_b64"):
        from qv.artcraft.ui import _preview_pixmap

        pix = _preview_pixmap(doc["image_b64"])
        image = views.ImageView(pix, "", window.theme)
        image.fitted.connect(
            window._zoom_bar(shell.status, (1, 800), 100, image.zoom, image.fit)
        )
        from qv.preview.visuals import tracked

        tabs.addTab(tracked(image, doc.get("profile")), "Preview")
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
            "Changes"
            if doc["kind"] == "Patch"
            else "Data"
            if "schema" in doc
            else "Details",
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
        shell.source_tab = tabs.addTab(source, doc.get("source_title", "Source"))
    return tabs
