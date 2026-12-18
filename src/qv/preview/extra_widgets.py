"""Qt presentation of bounded data received from the isolated format readers."""

import base64
import math
from itertools import pairwise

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


def _insert_image(cursor, width, height, data, remaining):
    if not (type(width) is int and type(height) is int and
            0 < width <= 960 and 0 < height <= 720 and width * height <= remaining):
        raise ValueError("Invalid image dimensions")
    pixels = base64.b64decode(data, validate=True)
    if len(pixels) != width * height * 4:
        raise ValueError("Invalid image buffer")
    cursor.insertBlock()
    cursor.insertImage(QImage(pixels, width, height, QImage.Format_RGBA8888).copy())
    cursor.insertBlock()
    return remaining - width * height


def notebook(cells, figures=(), executions=(), outline=None):
    # Only decoded worker pixels and plain text enter the document.
    view = QTextBrowser()
    view.setOpenLinks(False)
    view.setReadOnly(True)
    view.document().setDocumentMargin(22)
    cursor = view.textCursor()
    starts = []
    remaining = 3_000_000
    for index, (kind, source, output) in enumerate(cells, 1):
        starts.append(cursor.position())
        if outline is not None:
            title = source.strip().partition("\n")[0].lstrip("# ")[:60] or kind.title()
            outline.addItem(f"{index} · {title}")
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
            count = executions[index-1] if index <= len(executions) else None
            suffix = f"  [{count}]" if type(count) is int else ""
            cursor.insertText(f"Cell {index}{suffix}\n", label)
            cursor.insertText(source.rstrip() + "\n", mono)
            if output:
                cursor.insertText("Output\n", label)
                cursor.insertText(output.rstrip() + "\n", mono)
            for cell, width, height, data in figures[:20]:
                if cell != index:
                    continue
                remaining = _insert_image(cursor, width, height, data, remaining)
        cursor.insertBlock()
    if outline is not None:
        def jump(index):
            target = view.textCursor()
            target.setPosition(starts[index])
            view.setTextCursor(target)
            view.ensureCursorVisible()
        outline.activated.connect(jump)
    return view


class Mesh(QWidget):
    def __init__(self, triangles, colour, colours=(), points=()):
        super().__init__()
        if len(points) > 12000 or len(colours) > 12000 or any(len(face) != 3 for face in triangles):
            raise ValueError("Invalid mesh size")
        vertices = points or [p for face in triangles for p in face]
        if any(len(p) != 3 or any(not -1 <= v <= 1 for v in p) for p in vertices):
            raise ValueError("Invalid coordinates")
        self.points = points
        self.triangles = triangles
        self.wireframe = False
        self.elevation = []
        if points:
            heights = [p[1] for p in points]
            low = min(heights)
            span = max(heights) - low or 1
            self.elevation = [QColor.fromHsv(round(225 - 205 * (h-low)/span), 185, 240) for h in heights]
        self.colour = QColor(colour)
        self.materials = [QColor(c) if c else self.colour for c in colours]
        self.lit = True
        self.light = "studio"
        self.background = "panel"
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
        if self.background == "sky":
            sky = QLinearGradient(0, 0, 0, self.height())
            sky.setColorAt(0, QColor("#395377"))
            sky.setColorAt(1, QColor("#c7dcea"))
            painter.fillRect(self.rect(), sky)
        elif self.background != "panel":
            painter.fillRect(self.rect(), QColor("#faf6ed" if self.background == "ivory" else "#20222a"))
        direction = {"daylight": (0.64, 0.75, 0.16), "soft": (0, 0, 1)}.get(self.light, (-0.3, 0.4, 0.86))
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        scale = min(self.width(), self.height()) * 0.37 * self.zoom
        painter.scale(scale, -scale)
        if self.points:
            colours = self.materials if self.use_materials and len(self.materials) == len(self.points) else self.elevation
            dots = [(rotate(*p),i) for i,p in enumerate(self.points)]
            dots.sort(key=lambda dot: dot[0][2])
            painter.setPen(Qt.NoPen)
            radius = 1.7 / max(scale, 1)
            for (x,y,_), i in dots:
                painter.setBrush(colours[i])
                painter.drawEllipse(QPointF(x,y), radius, radius)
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
            light = abs(direction[0]*nx + direction[1]*ny + direction[2]*nz) / (math.hypot(nx,ny,nz) or 1)
            brightness = 85 + 25*light if self.light == "soft" else 50 + 75*light
            painter.setBrush(colour.lighter(round(brightness)) if self.lit else colour)
            if self.wireframe:
                painter.setBrush(Qt.NoBrush)
            painter.setPen(colour if self.wireframe else colour.darker(170))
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
    sample.setObjectName("fontSample")
    sample.setAccessibleName("Sample Text")
    sample.setClearButtonEnabled(True)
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
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.addWidget(sample)
    layout.addWidget(views.ImageCanvas(pix), 1)
    return page


def body(window, shell, doc, options, reload):
    kind = doc["kind"]
    if kind == "Torrent":
        from PySide6.QtWidgets import QTreeWidget

        from qv.preview.views import SORT_ROLE, SortItem

        tree = QTreeWidget()
        tree.setHeaderLabels(doc["headers"])
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        folders = {}
        for path, size in doc["rows"]:
            parts = path.split("/", 48)
            parent = tree.invisibleRootItem()
            for i, name in enumerate(parts[:-1]):
                key = tuple(parts[:i+1])
                if key not in folders:
                    folders[key] = SortItem(parent, [name, "0"])
                parent = folders[key]
                parent.setText(1, str(int(parent.text(1)) + int(size)))
            leaf = SortItem(parent, [parts[-1], size])
            leaf.setData(1, SORT_ROLE, size.zfill(24))
        # Combined sizes can exceed a signed 64-bit Qt integer.
        for folder in folders.values():
            folder.setData(1, SORT_ROLE, folder.text(1).zfill(24))
        tree.sortItems(1, Qt.DescendingOrder)
        tree.setSortingEnabled(True)
        tree.expandToDepth(0)
        return tree
    if kind == "Notebook":
        outline = QComboBox()
        outline.setAccessibleName("Notebook Cells")
        outline.setMaximumWidth(280)
        shell.bar.add_control(outline)
        return notebook(doc["cells"],doc.get("figures",[]),doc.get("executions",[]),outline)
    if kind in ("3D Model", "Point Cloud"):
        mesh = Mesh(doc.get("triangles", []), window.theme["accent"], doc.get("colours", []), doc.get("points", []))
        for key, value in doc.get("stats", []):
            shell.inspector.kv(key, value)
        presets = QComboBox()
        presets.setObjectName("cameraPreset")
        presets.setAccessibleName("Camera")
        views = {"Three-Quarter": (-0.5, 0.35), "Front": (0,0), "Top": (0,math.pi/2), "Side": (-math.pi/2,0)}
        presets.addItems(list(views))
        presets.setMinimumContentsLength(13)

        def orient(name):
            mesh.yaw, mesh.pitch = views[name]
            mesh.update()

        presets.currentTextChanged.connect(orient)
        presets.textActivated.connect(orient)
        shell.bar.add_control(presets)
        from qv.app.window import SETTINGS
        from qv.preview.data_views import model_controls

        model_controls(shell,mesh,doc,SETTINGS)
        toggles = [] if mesh.points else [("Wireframe", "wireframe")]
        if any(doc.get("colours", [])):
            toggles.append(("RGB" if mesh.points else "Materials", "use_materials"))
        for label, attr in toggles:
            toggle = QPushButton(label)
            toggle.setObjectName("tocBtn")
            toggle.setMinimumHeight(26)
            toggle.setCheckable(True)
            toggle.setChecked(getattr(mesh, attr))

            def change(checked, key=attr):
                setattr(mesh, key, checked)
                mesh.update()

            toggle.toggled.connect(change)
            shell.bar.add_control(toggle)
        button = QPushButton("Reset")
        button.setObjectName("openBtn")
        button.clicked.connect(mesh.reset)
        button.clicked.connect(lambda: presets.setCurrentIndex(0))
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
        tables.currentTextChanged.connect(lambda name: reload(table=name, page=0))
        shell.bar.add_control(tables)
    if "has_next" in doc:
        page = options.get("page", 0)
        shell.status.set_parts([f"Page {page+1:,}", "Sorting applies to this page"])
        for label, delta, enabled in (("Previous", -1, page > 0), ("Next", 1, doc["has_next"])):
            button = QPushButton(label)
            button.setObjectName("databasePager")
            button.setEnabled(bool(enabled))
            button.clicked.connect(lambda _, target=page + delta: reload(page=target))
            shell.bar.add_control(button)
    rows = doc["rows"]
    headers = doc["headers"]
    from qv.preview import data_views

    table = QTableWidget(len(rows), len(headers))
    cell = data_views.NumericItem if kind in ("SQLite", "Parquet") else QTableWidgetItem
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.verticalHeader().setVisible(kind in ("SQLite", "Parquet"))
    if "has_next" in doc:
        table.setVerticalHeaderLabels([str(page * doc.get("page_size", 100) + r + 1) for r in range(len(rows))])
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            item = cell(str(text))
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
        starts = [i for i, row in enumerate(rows) if not row[0] and not row[2]]
        if len(starts) > 1:
            picker = QComboBox()
            picker.setObjectName("patchFile")
            picker.setAccessibleName("Changed File")
            picker.setMaximumWidth(280)
            picker.addItem("All Files")
            starts.append(len(rows))
            for start, end in pairwise(starts):
                changed = [r for r in rows[start + 1:end] if not r[0] or not r[2] or r[1] != r[3]]
                removed = sum(bool(r[0]) for r in changed)
                added = sum(bool(r[2]) for r in changed)
                name = rows[start][3]
                if not name or name == "/dev/null":
                    name = rows[start][1]
                picker.addItem(f"{name}  +{added} −{removed}")

            def choose_file(index):
                for i in range(len(rows)):
                    table.setRowHidden(i, bool(index and not starts[index - 1] <= i < starts[index]))
                table.scrollToTop()

            picker.currentIndexChanged.connect(choose_file)
            shell.bar.add_control(picker)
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
    table.setSortingEnabled(kind not in ("Patch","Environment"))
    if kind in ("SQLite", "Parquet"):
        from qv.app.window import SETTINGS

        data_views.decorate(table, None, SETTINGS)
        data_views.table_controls(shell.inspector,table)
    if kind == "Gettext":
        from qv.preview.data_views import progress

        shell.inspector._add(progress("Translated",sum(r[1]=="Translated" for r in rows),len(rows)))
    if kind == "BibTeX":
        table.setCurrentCell(0, 0)
        copy = QPushButton("Copy Citation Key")
        copy.clicked.connect(lambda: window._copy_text(table.item(table.currentRow(),0).text(), "Key copied"))
        shell.bar.add_control(copy)
    if kind == "Environment":
        reveal = options.get("reveal")
        button = QPushButton("Mask Value" if reveal is not None else "Reveal Value")
        button.setEnabled(bool(rows))
        button.clicked.connect(lambda: reload(reveal=None if reveal is not None else table.currentRow()))
        shell.bar.add_control(button)
        if rows:
            table.setCurrentCell(reveal if reveal is not None and reveal < len(rows) else 0, 0)
        raw = QPushButton("Reveal Source")
        raw.clicked.connect(lambda: window.show_text(window.current_path))
        shell.bar.add_control(raw)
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
        if doc.get("images"):
            from PySide6.QtGui import QTextCursor
            cursor = view.textCursor()
            cursor.movePosition(QTextCursor.End)
            remaining = 3_000_000
            for width, height, data in doc["images"][:4]:
                remaining = _insert_image(cursor, width, height, data, remaining)
        tabs.addTab(view, "Preview")
    if doc.get("image_b64"):
        from qv.artcraft.ui import _preview_pixmap

        pix = _preview_pixmap(doc["image_b64"])
        image = views.ImageView(pix, "", window.theme)
        image.fitted.connect(
            window._zoom_bar(shell.zoom, (1, 800), 100, image.zoom, image.fit)
        )
        from qv.preview.visuals import tracked

        tabs.addTab(tracked(image, doc.get("profile")), "Preview")
        tabs.currentChanged.connect(lambda i: shell.zoom.setVisible(i == 0))
    if layers := doc.get("layers"):
        picker = QComboBox()
        picker.setObjectName("mapLayer")
        picker.setAccessibleName("Track or Map Layer")
        picker.setMaximumWidth(240)
        picker.addItems(layers[:201])
        picker.setCurrentIndex(options.get("layer", 0))
        picker.currentIndexChanged.connect(lambda index: reload(layer=index))
        shell.bar.add_control(picker)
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
    if doc.get("relationships"):
        from qv.preview.data_views import relationships

        tabs.addTab(relationships(doc["relationships"],window.theme), "Relationships")
    if doc.get("source"):
        source = QPlainTextEdit()
        source.setReadOnly(True)
        source.setPlainText(doc["source"][:240000])
        shell.source_tab = tabs.addTab(source, doc.get("source_title", "Source"))
    return tabs
