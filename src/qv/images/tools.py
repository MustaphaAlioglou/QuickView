"""Still image exports run in the worker. The viewer handles decoded pixels only."""
from collections import Counter
from functools import partial
from itertools import islice
import os
from pathlib import Path

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QObject, QLineF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush, QColor, QIcon, QImage, QImageWriter, QPainter, QPen, QPixmap, QTransform,
)
from PySide6.QtWidgets import (
    QColorDialog, QGraphicsItem, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QListWidget, QSizePolicy,
    QListWidgetItem, QPushButton, QTableWidget, QTableWidgetItem, QWidget,
)


def _optimise(source):
    from xml.dom.minidom import parseString

    data = bytes(source.read(4 * 1024 * 1024 + 1))
    if len(data) > 4 * 1024 * 1024 or b"<!DOCTYPE" in data:
        raise ValueError("Choose an SVG up to 4 MiB without a document type declaration.")
    doc = parseString(data)
    root = doc.documentElement
    if root.localName != "svg" or doc.doctype:
        raise ValueError("Choose a standalone SVG.")

    def trim(element):
        if element.localName in ("text", "style", "script", "foreignObject") or element.getAttribute("xml:space") == "preserve":
            return
        for child in list(element.childNodes):
            if child.nodeType == child.COMMENT_NODE or (
                    child.nodeType == child.TEXT_NODE and not child.data.strip()):
                element.removeChild(child)
            elif child.nodeType == child.ELEMENT_NODE:
                trim(child)

    trim(root)
    result = doc.toxml(encoding="utf-8")
    if len(result) >= len(data):
        raise ValueError("The SVG is already compact.")
    return result


def export(source, job):
    """Transform the original in the sandbox, never a scaled thumbnail."""
    from qv.rendering.renderers import decode_image

    action = job["action"]
    if action == "Optimise":
        return _optimise(source)

    width = job.get("width")
    if width is not None and not 1 <= width <= 16384:
        raise ValueError("Choose a width from 1 to 16,384 pixels.")
    limit = 16384
    if action == "Export PNG" and width:
        limit = width
    image, dims = decode_image(source, limit, 16384, zoom=action == "Export PNG")
    if image.isNull() or (not width and dims != f"{image.width()}×{image.height()}"):
        raise ValueError("This image exceeds the full-resolution export limit.")
    if action == "Edit":
        from qv.images.adjust import render
        image = render(image, job["edits"])
    elif action == "Rotate":
        image = image.transformed(QTransform().rotate(job["angle"]))
    elif action == "Flip":
        horizontal = job["axis"] == "Horizontal"
        image = image.transformed(QTransform.fromScale(-1, 1) if horizontal else QTransform.fromScale(1, -1))
    elif width:
        height = max(1, round(image.height() * width / image.width()))
        if height > 16384 or width * height > 40_000_000:
            raise ValueError("Choose a smaller size, up to 40 megapixels.")
        image = image.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    fmt = job.get("format", "PNG")
    if action == "Remove Metadata" or (fmt == "JPEG" and image.hasAlphaChannel()):
        clean = QImage(image.size(), QImage.Format_ARGB32)
        clean.fill(Qt.white if fmt == "JPEG" else Qt.transparent)
        painter = QPainter(clean)
        painter.drawImage(0, 0, image)
        painter.end()
        image = clean
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if not image.save(buf, fmt):
        raise ValueError("Could not encode this image.")
    if buf.size() > 64 * 1024 * 1024:
        raise ValueError("The exported copy would exceed 64 MiB. Choose a smaller size.")
    return bytes(buf.data())


def _save(window, path, action, edits=None):
    from qv.preview import file_tools
    from qv.app.window import SandboxJob

    shell = window._shell
    job = {"op": "image_export", "action": action}
    fmt = "SVG" if action == "Optimise" else "PNG"
    if action == "Edit":
        job["edits"] = edits
    elif action in ("Resize", "Export PNG"):
        tools = getattr(window._shell, "image_tools", None)
        width = int(tools.view.sceneRect().width()) if tools else 1024
        job["width"], ok = QInputDialog.getInt(
            window, action, "Width in pixels (keep proportions)", min(width, 16384), 1, 16384)
        if not ok:
            return
    elif action == "Convert":
        formats = {bytes(f).decode().upper() for f in QImageWriter.supportedImageFormats()}
        choices = [f for f in ("PNG", "JPEG", "WEBP", "TIFF", "BMP") if f in formats]
        fmt, ok = QInputDialog.getItem(window, action, "Format", choices, 0, False)
        if not ok:
            return
        job["format"] = fmt
    elif action == "Rotate":
        angles = {"90° Right": 90, "90° Left": -90, "180°": 180}
        choice, ok = QInputDialog.getItem(window, action, "Rotation", list(angles), 0, False)
        if not ok:
            return
        job["angle"] = angles[choice]
    elif action == "Flip":
        job["axis"], ok = QInputDialog.getItem(window, action, "Axis", ["Horizontal", "Vertical"], 0, False)
        if not ok:
            return

    if shell is not window._shell:
        return
    data = bytearray()

    def done(ok, error):
        if window._action_job is not task:
            return
        window._action_job = None
        if not ok or not data:
            window.notify(error[:300] or "Could not create a copy.", "failure")
            return
        suffix = {"Edit": "edited", "Rotate": "rotated", "Flip": "flipped", "Resize": "resized",
                  "Optimise": "optimised", "Remove Metadata": "clean"}.get(action, "copy")
        file_tools.save_copy(window, path, f"{Path(path).stem}-{suffix}.{fmt.lower()}", data)

    if window._action_job:
        window._action_job.cancel()
    window.notify("Preparing copy…", "info")
    task = window._action_job = SandboxJob(window.pool, path, job, data.extend, done, window)


def actions(window, path):
    if window.current_kind not in ("image", "svg"):
        return []
    tools = getattr(window._shell, "image_tools", None)
    result = []
    if window.current_kind == "svg":
        result.extend([("Export PNG", partial(_save, window, path, "Export PNG")),
                       ("Copy SVG", lambda: window._copy_contents(path)),
                       ("Optimise", partial(_save, window, path, "Optimise"))])
    if tools:
        if len(window.selection) == 2 and all(_is_image(p) for p in window.selection):
            result.append(("Compare Images", tools.compare))
        result.extend([("Copy Colour", tools.pick), ("Change Background", tools.background),
                       ("Filmstrip", tools.toggle_strip)])
        result.extend((label, partial(_save, window, path, label))
                      for label in ("Rotate", "Flip", "Resize", "Convert", "Remove Metadata"))
    return result


def _is_image(path):
    from qv.app.window import SETTINGS, _guess_mime
    from qv.desktop import config

    return not config.sensitive(path, SETTINGS) and _guess_mime(path).startswith("image/") and os.path.isfile(path)


def _neighbours(path):
    """Check file type and stat only until the adjacent strip is full."""
    from qv.app.window import _siblings

    entries, index = _siblings(path)
    if index is None:
        return []
    try:
        def nearby(indices):
            for i in indices:
                item = entries[i]
                if not item.is_symlink() and _is_image(item.path):
                    yield item.path

        before = list(islice(nearby(range(index - 1, -1, -1)), 12))
        after = list(islice(nearby(range(index + 1, len(entries))), 12))
        return before[::-1] + [path] + after
    except OSError:
        return []


def attach(window, shell, view, path):
    from qv.app.window import SETTINGS

    tools = shell.image_tools = _ImageTools(window, shell, view, path)
    tools.set_background(SETTINGS["image_background"])
    if window.current_kind == "image":
        edit = shell.bar.add_button("Edit Image", "Crop, Annotate and Adjust Colours")
        edit.setFixedWidth(edit.fontMetrics().horizontalAdvance("Edit Image") + 22)
        def begin():
            from qv.images.adjust import Editor

            if shell.segmented:
                shell.activate_mode("Image")
                shell.segmented.hide()
            was_open = shell.side_btn.isChecked()
            edit.hide()
            shell.side_btn.setChecked(True)
            shell.side_btn.hide()
            shell.zoom.hide()
            view.hide()
            editor = Editor(window, view.item.pixmap().toImage())
            shell._body.addWidget(editor.canvas, 1)
            shell.set_side(editor)

            def finish(save=False):
                editor.canvas.hide()
                editor.canvas.deleteLater()
                shell.set_side(shell.inspector)
                editor.deleteLater()
                shell.side_btn.setChecked(was_open)
                shell.side_btn.show()
                if shell.segmented:
                    shell.segmented.show()
                edit.show()
                view.show()
                shell.zoom.show()
                if save:
                    _save(window, path, "Edit", editor.edits)

            editor.buttons.rejected.connect(finish)
            editor.buttons.accepted.connect(lambda: finish(True))
        edit.clicked.connect(begin)
    if getattr(window, "_filmstrip", SETTINGS["image_filmstrip"]):
        tools.toggle_strip()


class _Histogram(QWidget):
    """RGB distribution of a bounded sample of the already decoded preview."""

    def __init__(self, view, theme):
        super().__init__()
        self.setObjectName("histogram")
        self.setAccessibleName("RGB Histogram")
        self.setMouseTracking(True)
        self.index = None
        self.grid = QColor(theme["text_muted"])
        self.grid.setAlpha(55)
        self.view = view
        self.foreground = QColor(theme["text_bright"])
        self.channels = []

    def showEvent(self, event):
        super().showEvent(event)
        pix = self.view.item.pixmap()
        if max(pix.width(), pix.height()) > 384:
            pix = pix.scaled(384, 384, Qt.KeepAspectRatio)
        image = pix.toImage().convertToFormat(QImage.Format_RGBA8888)
        data = bytes(image.constBits())
        self.channels = [Counter(data[c::4]) for c in range(3)]

    def mouseMoveEvent(self, event):
        self.index = max(0, min(255, round(255 * (event.position().x() - 24) / max(1, self.width() - 48))))
        self.update()

    def leaveEvent(self, event):
        self.index = None
        self.update()

    def paintEvent(self, event):
        import math
        from PySide6.QtGui import QLinearGradient, QPainterPath
        from PySide6.QtCore import QPointF

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(24, 10, -24, -36)
        height, unit = area.height()/3, area.width()/255
        labels = (("Red", "#f16d73"), ("Green", "#4dc790"), ("Blue", "#62a7ff"))
        for row, (counts, (label, colour)) in enumerate(zip(self.channels, labels)):
            top = area.y()+height*row
            box = QRectF(area.x(), top+27, area.width(), height-36)
            p.setPen(Qt.NoPen)
            ink = QColor(colour)
            p.setBrush(ink)
            p.drawEllipse(QPointF(area.x()+5, top+14), 4, 4)
            p.setPen(self.foreground)
            p.drawText(int(area.x()+17), int(top+18), label)
            total = max(1, sum(counts.values()))
            mean = sum(k*v for k, v in counts.items())/total
            detail = (f"Mean  {mean:.1f}    ·    Peak  {max(counts,key=counts.get, default=0)}"
                      if self.index is None else f"Level {self.index}    ·    {counts[self.index]:,} pixels    ·    {counts[self.index]/total:.1%}")
            p.drawText(QRectF(area.x(), top, area.width(), 26), Qt.AlignRight | Qt.AlignVCenter, detail)
            if box.height() < 4:
                continue
            p.setPen(self.grid)
            for i in range(5):
                x = box.left()+box.width()*i/4
                y = box.top()+box.height()*i/4
                p.drawLine(QLineF(x, box.top(), x, box.bottom()))
                p.drawLine(QLineF(box.left(), y, box.right(), y))
            scale = box.height()/math.log1p(max(counts.values(), default=1))
            curve = QPainterPath(box.bottomLeft())
            for index in range(256):
                curve.lineTo(box.left()+index*unit, box.bottom()-math.log1p(counts[index])*scale)
            curve.lineTo(box.bottomRight())
            gradient = QLinearGradient(box.topLeft(), box.bottomLeft())
            ink.setAlpha(185)
            gradient.setColorAt(0, ink)
            ink.setAlpha(28)
            gradient.setColorAt(1, ink)
            p.fillPath(curve, gradient)
            p.strokePath(curve, QPen(QColor(colour), 1.4))
            if self.index is not None:
                x = box.left()+self.index*unit
                p.setPen(self.foreground)
                p.drawLine(QLineF(x, box.top(), x, box.bottom()))
        p.setPen(self.foreground)
        for label, align in (("0", Qt.AlignLeft), ("Sampled RGB · Log Scale", Qt.AlignHCenter), ("255", Qt.AlignRight)):
            p.drawText(self.rect().adjusted(24, 0, -24, -12), align | Qt.AlignBottom, label)
        p.end()


def exif_tags(tags):
    """Keep readable values only. Skip MakerNotes, embedded buffers and IFD offsets."""
    import re
    result = {}
    for name, value in tags.items():
        if not isinstance(name, str) or name in ("ExifOffset", "GPSInfo", "InteroperabilityOffset"):
            continue
        if isinstance(value, (str, int, float)):
            text = str(value)[:512].strip()
            if text:
                result[re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)] = text
        if len(result) >= 128:
            break
    return result


def populate_exif(table, meta):
    fields = (("camera", "Camera"), ("lens", "Lens"), ("taken", "Taken"),
              ("exposure", "Exposure"), ("aperture", "Aperture"), ("iso", "ISO"),
              ("focal", "Focal Length"), ("gps", "Location"), ("artist", "Artist"),
              ("copyright", "Copyright"), ("software", "Software"), ("icc", "Colour Profile"))
    rows = [(label, str(meta[key])) for key, label in fields if meta.get(key)]
    summary = dict(rows)
    rows.extend((label, value) for label, value in sorted(meta.get("tags", {}).items())
                if label not in summary)
    rows = rows or [("EXIF", "No camera metadata available")]
    table.setRowCount(len(rows))
    for row, pair in enumerate(rows):
        for col, text in enumerate(pair):
            table.setItem(row, col, QTableWidgetItem(text))
    table.resizeColumnsToContents()
    table.resizeRowsToContents()


class _Channels(QWidget):
    """Show intensity per channel with a shared scale and no colour tint."""

    def __init__(self, view):
        super().__init__()
        self.view = view
        self.panels = []
        grid = QGridLayout(self)
        for i, name in enumerate(("Red", "Green", "Blue", "Alpha")):
            label = QLabel()
            label.setObjectName(name)
            label.setAccessibleName(name)
            label.setAlignment(Qt.AlignCenter)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            self.panels.append(label)
            row, col = divmod(i, 2)
            grid.addWidget(label, row * 2, col)
            grid.setRowStretch(row * 2, 1)
            grid.addWidget(QLabel(name), row * 2 + 1, col, Qt.AlignCenter)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh()

    def refresh(self):
        pixmap = self.view.item.pixmap()
        width = min(640, max(1, self.width() // 2 - 18))
        height = min(640, max(1, self.height() // 2 - 48))
        image = pixmap.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation).toImage()
        if image.isNull():
            return
        image = image.convertToFormat(QImage.Format_RGBA8888)
        pixels = bytes(image.constBits())
        for i, panel in enumerate(self.panels):
            plane = pixels[i::4]
            result = QImage(plane, image.width(), image.height(), image.width(), QImage.Format_Grayscale8)
            panel.setPixmap(QPixmap.fromImage(result.copy()))


def raw_mode(window, shell, stack, path, mode):
    """Fetch a camera JPEG or EXIF independently of LightCraft's developed image."""
    import json
    from qv.app.window import SandboxJob
    from qv.preview.views import ImageView

    if not hasattr(shell, "raw_pages"):
        shell.raw_pages = {}
        shell.raw_jobs = []
    if mode in shell.raw_pages:
        stack.setCurrentWidget(shell.raw_pages[mode])
        return
    pending = QLabel("Reading camera data…")
    pending.setAlignment(Qt.AlignCenter)
    stack.addWidget(pending)
    shell.raw_pages[mode] = pending
    stack.setCurrentWidget(pending)
    frames = []

    def done(ok, error):
        if window._shell is not shell:
            return
        shell.raw_jobs.remove(job)
        data = frames[0] if ok and frames else None
        pending.setText("No embedded preview available" if mode == "Embedded" else "No EXIF available")
        if not data:
            return
        if mode == "Embedded":
            w, h = int.from_bytes(data[:2], "big"), int.from_bytes(data[2:4], "big")
            if not (0 < w <= 1280 and 0 < h <= 1280 and len(data) == 4 + w * h * 4):
                return
            image = QImage(data[4:], w, h, QImage.Format_RGBA8888)
            panel = ImageView(QPixmap.fromImage(image), "", window.theme)
        else:
            panel = _exif_table()
            populate_exif(panel, json.loads(data))
        stack.addWidget(panel)
        shell.raw_pages[mode] = panel
        if stack.currentWidget() is pending:
            stack.setCurrentWidget(panel)
        stack.removeWidget(pending)
        pending.deleteLater()

    request = dict(op="av_info", kind="embedded" if mode == "Embedded" else "photo")
    job = SandboxJob(window.pool, path, request, frames.append, done, window)
    shell.raw_jobs.append(job)


def _exif_table():
    table = QTableWidget(0, 2)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setHorizontalHeaderLabels(["Property", "Value"])
    table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    table.setStyleSheet("QTableWidget::item { padding: 4px 10px; }")
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().hide()
    table.setShowGrid(False)
    return table


def photo_modes(shell, view):
    chart = _Histogram(view, shell.theme)
    table = shell.exif = _exif_table()
    channels = _Channels(view) if "Channels" in shell.available_modes else None
    for widget in (chart, table, channels):
        if widget is None:
            continue
        shell._body.addWidget(widget, 1)
        widget.hide()

    def change(mode):
        view.setVisible(mode == "Image")
        shell.zoom.setVisible(mode == "Image")
        chart.setVisible(mode == "Histogram")
        if channels:
            channels.setVisible(mode == "Channels")
            if mode == "Channels":
                channels.refresh()
        table.setVisible(mode == "EXIF")
        if mode == "EXIF":
            table.resizeRowsToContents()

    shell.mode_changed.connect(change)


def clear(shell):
    for job in getattr(shell, "raw_jobs", ()):
        job.cancel()
    tools = getattr(shell, "image_tools", None)
    if tools:
        for task in (tools.strip_job, tools.compare_job):
            if task:
                task.cancel()
        shell.image_tools = None


def palette(insp, shell):
    tools = getattr(shell, "image_tools", None)
    if not tools:
        return
    colours = tools.colours
    if not colours:
        return
    insp.section("Palette", "click to copy")
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    for colour in colours:
        button = QPushButton()
        button.setFixedHeight(22)
        button.setToolTip(colour)
        button.setAccessibleName("Copy " + colour)
        button.setStyleSheet(f"background-color: {colour}; border-radius: 4px; border: 1px solid {insp.theme['line']};")
        button.clicked.connect(partial(tools.window._copy_text, colour, "Colour copied"))
        layout.addWidget(button, 1)
    insp._add(row)


def _colours(pix):
    sample = pix.scaled(48, 48, Qt.KeepAspectRatio).toImage()
    counts = Counter()
    for y in range(sample.height()):
        for x in range(sample.width()):
            colour = sample.pixelColor(x, y)
            if colour.alpha() >= 128:
                counts[colour.rgb()] += 1
    colours = []
    seen = set()
    for rgb, _ in counts.most_common():
        band = rgb & 0xE0E0E0
        if band not in seen:
            colours.append(QColor.fromRgb(rgb).name().upper())
            seen.add(band)
            if len(colours) == 6:
                break
    return colours


class _ImageTools(QObject):
    def __init__(self, window, shell, view, path):
        super().__init__(shell)
        self.window, self.shell, self.view, self.path = window, shell, view, path
        self.colours = _colours(view.item.pixmap())
        self.strip = self.strip_job = self.compare_job = self.overlay = None
        self.picking = False
        self.photo_label = QLabel(view.viewport())
        self.photo_label.setObjectName("photoOverlay")
        self.photo_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.photo_label.setTextFormat(Qt.PlainText)
        self.photo_label.setStyleSheet("background: rgba(0,0,0,175); color: white; padding: 6px 10px; border-radius: 4px;")
        self.photo_label.hide()
        view.viewport().installEventFilter(self)

    def set_photo_label(self, meta, dims):
        from qv.app.window import SETTINGS
        parts = [os.path.basename(self.path), dims]
        for field in ("camera", "focal", "exposure", "aperture", "iso"):
            if meta.get(field):
                value = str(meta[field])[:48]
                parts.append("ISO " + value if field == "iso" else value)
        self.photo_label.setText("  ·  ".join(parts).replace("\n", " "))
        self._place_photo_label()
        self.photo_label.setVisible(self.window._fullscreen and SETTINGS["image_overlay"] == "on")

    def _place_photo_label(self):
        area = self.view.viewport().rect().adjusted(12, 12, -12, -12)
        self.photo_label.setMaximumWidth(max(1, area.width()))
        self.photo_label.adjustSize()
        self.photo_label.move(12, max(0, area.bottom() - self.photo_label.height()))

    def _show_image(self):
        if self.view.isHidden():
            self.shell.activate_mode("Image")

    def background(self):
        choices = ["Panel", "Checkerboard", "White", "Black", "Custom"]
        choice, ok = QInputDialog.getItem(self.window, "Change Background", "Background", choices, 0, False)
        if not ok or self.window._shell is not self.shell:
            return
        if choice == "Custom":
            colour = QColorDialog.getColor(parent=self.window, title="Custom Background")
            if not colour.isValid() or self.window._shell is not self.shell:
                return
            self.view.setBackgroundBrush(colour)
        else:
            self.set_background(choice.lower())
        self._show_image()

    def set_background(self, key):
        if key.startswith("checker"):
            from qv.app.window import SETTINGS
            side = SETTINGS["checker_size"]
            a, b = {"neutral": ("#cccccc", "#ffffff"), "dark": ("#232323", "#404040"),
                    "light": ("#ececec", "#ffffff")}[SETTINGS["checker_theme"]]
            tile = QPixmap(2 * side, 2 * side)
            tile.fill(QColor(a))
            painter = QPainter(tile)
            painter.fillRect(0, 0, side, side, QColor(b))
            painter.fillRect(side, side, side, side, QColor(b))
            painter.end()
            self.view.setBackgroundBrush(QBrush(tile))
        else:
            self.view.setBackgroundBrush(QColor(self.window.theme["bg"] if key == "panel" else key))

    def pick(self):
        self._show_image()
        if self.compare_job:
            self.compare_job.cancel()
            self.compare_job = None
        if self.overlay:
            self.stop()
        self.picking = True
        self.view.viewport().setCursor(Qt.CrossCursor)
        self.shell.status.set_parts(["Click a pixel to copy its colour"])

    def stop(self):
        if self.overlay:
            self.view.scene().removeItem(self.overlay)
            self.overlay = None
        self.picking = False
        self.view.viewport().setCursor(Qt.OpenHandCursor)
        self.shell.status.set_parts()
        self.shell.zoom.show()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self._place_photo_label()
        press = event.type() == QEvent.MouseButtonPress
        if self.picking and press:
            if event.button() == Qt.LeftButton:
                item = self.view.item
                pos = item.mapFromScene(self.view.mapToScene(event.position().toPoint()))
                if item.boundingRect().contains(pos):
                    colour = item.pixmap().toImage().pixelColor(int(pos.x()), int(pos.y()))
                    self.window._copy_text(colour.name().upper(), "Colour copied")
            self.stop()
            return True
        if self.overlay and (press or (event.type() == QEvent.MouseMove and event.buttons() & Qt.LeftButton)):
            if press and event.button() != Qt.LeftButton:
                self.stop()
                return True
            self.overlay.divide(self.view.mapToScene(event.position().toPoint()).x())
            return True
        return False

    def toggle_strip(self):
        from qv.app.window import SandboxJob

        if self.strip:
            self.window._filmstrip = self.strip.isHidden()
            self.strip.setVisible(self.window._filmstrip)
            return
        folder = os.path.dirname(self.path)
        multiple = len(self.window.selection) > 1
        if multiple:
            files = [p for p in self.window.selection if _is_image(p)]
        else:
            files = _neighbours(self.path)
        if self.path not in files or len(files) < 2:
            self.window.notify("No neighbouring images", "info")
            return
        first = max(0, files.index(self.path) - 12)
        paths = files[first:first + 25]
        strip = self.strip = QListWidget()
        strip.setAccessibleName("Filmstrip")
        strip.setViewMode(QListWidget.IconMode)
        strip.setFlow(QListWidget.LeftToRight)
        strip.setWrapping(False)
        strip.setMovement(QListWidget.Static)
        strip.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        strip.setIconSize(QSize(56, 56))
        strip.setGridSize(QSize(68, 64))
        strip.setFixedHeight(76)
        self.shell._body.addWidget(strip)
        pending = []
        for path in paths:
            item = QListWidgetItem(self.window._file_icon(path), "", strip)
            item.setToolTip(os.path.basename(path))
            item.setData(Qt.AccessibleTextRole, os.path.basename(path))
            item.setData(Qt.UserRole, path)
            if path == self.path:
                item.setIcon(QIcon(self.view.item.pixmap()))
                strip.setCurrentItem(item)
                strip.scrollToItem(item, QListWidget.PositionAtCenter)
            elif os.path.dirname(path) == folder:
                pending.append(item)

        def open_item(item):
            target = item.data(Qt.UserRole)
            if target == self.path:
                return
            if multiple:
                self.window.step_sibling(self.window.selection.index(target) - self.window.sel_index)
            else:
                self.window._open_sibling(target)

        strip.itemClicked.connect(open_item)
        self.window._filmstrip = True
        if pending:
            request = {"op": "thumbs", "names": [i.toolTip() for i in pending], "size": 112}

            def frame(data):
                if self.window._shell is self.shell and pending:
                    item = pending.pop(0)
                    pix = QPixmap()
                    if data != b"\0" and pix.loadFromData(data):
                        item.setIcon(QIcon(pix))

            def done(ok, error):
                self.strip_job = None

            self.strip_job = SandboxJob(self.window.pool, folder, request, frame, done, self.window)

    def compare(self):
        from qv.app.window import SandboxJob, image_from_raw

        self._show_image()
        if self.overlay:
            self.stop()
            return
        if self.compare_job:
            return
        self.stop()
        other = self.window.selection[1 - self.window.sel_index]
        request = {"op": "image", "max_w": 2048, "max_h": 2048, "zoom": True}

        def frame(data):
            if self.window._shell is not self.shell or self.compare_job is not job:
                return
            image = image_from_raw(data, self.compare_job.header)
            if image.isNull():
                return
            self.overlay = _Comparison(self.view, QPixmap.fromImage(image))
            self.view.scene().addItem(self.overlay)
            self.view.viewport().setCursor(Qt.SplitHCursor)
            self.shell.status.set_parts(["Drag to compare · Right-click to close"])

        def done(ok, error):
            if self.compare_job is not job:
                return
            self.compare_job = None
            if self.window._shell is self.shell and not self.overlay:
                self.window.notify("Could not compare images", "failure")

        job = self.compare_job = SandboxJob(self.window.pool, other, request, frame, done, self.window)


class _Comparison(QGraphicsItem):
    """Clip the second preview to a draggable divider in original image coordinates."""
    def __init__(self, view, pix):
        super().__init__()
        self.view, self.pix = view, pix
        self.rect = view.sceneRect()
        self.target = QRectF(pix.rect())
        self.target.setSize(self.target.size().scaled(self.rect.size(), Qt.KeepAspectRatio))
        self.target.moveCenter(self.rect.center())
        self.xpos = self.rect.center().x()
        self.setZValue(1)

    def boundingRect(self):
        return self.rect

    def divide(self, x):
        self.xpos = min(max(x, 0), self.rect.width())
        self.update()

    def paint(self, painter, option, widget):
        clip = QRectF(self.rect)
        clip.setLeft(self.xpos)
        painter.save()
        painter.setClipRect(clip, Qt.IntersectClip)
        painter.fillRect(clip, self.view.backgroundBrush())
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(self.target, self.pix, QRectF(self.pix.rect()))
        painter.restore()
        painter.setPen(QPen(Qt.black, 0))
        painter.drawLine(QLineF(self.xpos, 0, self.xpos, self.rect.height()))
        painter.setPen(QPen(Qt.white, 0))
        x = self.xpos + 1 / self.view.transform().m11()
        painter.drawLine(QLineF(x, 0, x, self.rect.height()))
