"""Edit a bounded preview, replay the same normalised gestures on the worker's original."""

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)


def _background(rgb, tolerance):
    from PIL import Image, ImageChops, ImageDraw, ImageOps

    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, rgb.getpixel((0, 0))))
    r, g, b = diff.split()
    distance = ImageChops.lighter(r, ImageChops.lighter(g, b))
    mask = distance.point(lambda x: 255 if x <= tolerance * 2.55 else 0)
    # Flood a small connectivity map, then intersect with the full-size colour mask.
    sample = mask.copy()
    sample.thumbnail((384, 384), Image.Resampling.NEAREST)
    border = ImageOps.expand(sample, 1, 255)
    ImageDraw.floodfill(border, (0, 0), 128)
    connected = border.crop((1, 1, sample.width + 1, sample.height + 1)).point(
        lambda x: 255 if x == 128 else 0
    )
    return ImageOps.invert(
        ImageChops.darker(mask, connected.resize(mask.size, Image.Resampling.BILINEAR))
    )


def _adjust(image, edits):
    from PIL import Image, ImageChops, ImageEnhance

    rgba = image.convertToFormat(QImage.Format_RGBA8888)
    src = Image.frombuffer(
        "RGBA", (rgba.width(), rgba.height()), rgba.constBits(), "raw", "RGBA", 0, 1
    )
    rgb = src.convert("RGB")
    alpha = src.getchannel("A")
    if edits.get("remove"):
        alpha = ImageChops.darker(alpha, _background(rgb, edits.get("tolerance", 10)))
    for key, enhance in (
        ("brightness", ImageEnhance.Brightness),
        ("contrast", ImageEnhance.Contrast),
        ("saturation", ImageEnhance.Color),
    ):
        if edits.get(key):
            rgb = enhance(rgb).enhance(1 + edits[key] / 100)
    if edits.get("vibrance"):
        saturation = rgb.convert("HSV").getchannel("S")
        vivid = ImageEnhance.Color(rgb).enhance(1 + edits["vibrance"] / 100)
        rgb = Image.composite(rgb, vivid, saturation)
    rgb.putalpha(alpha)
    return QImage(rgb.tobytes(), rgb.width, rgb.height, QImage.Format_RGBA8888).copy()


def _point(rect, xy):
    return QPointF(
        rect.left() + xy[0] * rect.width(), rect.top() + xy[1] * rect.height()
    )


def _marks(painter, rect, marks):
    painter.setRenderHint(QPainter.Antialiasing)
    for tool, colour, points in marks:
        pen = QPen(
            QColor(colour),
            max(1, min(rect.width(), rect.height()) * 0.009),
            Qt.SolidLine,
            Qt.RoundCap,
            Qt.RoundJoin,
        )
        painter.setPen(pen)
        a, b = _point(rect, points[0]), _point(rect, points[-1])
        if tool == "Pen":
            path = QPainterPath(a)
            for point in points[1:]:
                path.lineTo(_point(rect, point))
            painter.drawPath(path)
        elif tool == "Box":
            painter.drawRect(QRectF(a, b).normalized())
        else:
            painter.drawLine(a, b)
            length = max(1, (b - a).manhattanLength())
            delta = (b - a) * min(0.45, pen.widthF() * 6 / length)
            perp = QPointF(-delta.y(), delta.x()) * 0.55
            painter.drawLine(b, b - delta + perp)
            painter.drawLine(b, b - delta - perp)


def render(image, edits):
    result = _adjust(image, edits)
    rect = QRectF(result.rect())
    if edits.get("marks"):
        with QPainter(result) as painter:
            _marks(painter, rect, edits["marks"])
    if crop := edits.get("crop"):
        box = (
            QRectF(_point(rect, crop[:2]), _point(rect, crop[2:]))
            .normalized()
            .toRect()
            .intersected(result.rect())
        )
        if box.isEmpty():
            raise ValueError("Select a larger crop.")
        result = result.copy(box)
    return result


class Canvas(QWidget):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        self.setMinimumSize(280, 210)
        self.setAccessibleName("Image Editing Canvas")
        self.setCursor(Qt.CrossCursor)
        self.points = []
        self.rect_image = QRectF()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#141519"))
        img = self.dialog.preview
        size = img.size().scaled(self.size(), Qt.KeepAspectRatio)
        rect = self.rect_image = QRectF(0, 0, size.width(), size.height())
        rect.moveCenter(QRectF(self.rect()).center())
        p.setClipRect(rect)
        if self.dialog.remove.isChecked() or img.hasAlphaChannel():
            for y in range(0, self.height(), 14):
                for x in range(y // 14 % 2 * 14, self.width(), 28):
                    p.fillRect(x, y, 14, 14, QColor("#383a40"))
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(rect, img)
        _marks(p, rect, self.dialog.edits["marks"])
        crop = self.dialog.edits.get("crop")
        if self.points:
            if self.dialog.tool.currentText() == "Crop":
                crop = self.points[0] + self.points[-1]
            else:
                _marks(p, rect, [self.stroke()])
        if crop:
            selected = QRectF(
                _point(rect, crop[:2]), _point(rect, crop[2:])
            ).normalized()
            shade = QPainterPath()
            shade.addRect(rect)
            shade.addRect(selected)
            p.fillPath(shade, QColor(0, 0, 0, 158))
            p.setPen(QPen(QColor("#ffbe26"), 2))
            p.drawRect(selected)
        p.end()

    def stroke(self):
        return (self.dialog.tool.currentText(), self.dialog.colour, self.points)

    def relative(self, event):
        pos = event.position() - self.rect_image.topLeft()
        return [
            round(min(1, max(0, v)), 5)
            for v in (
                pos.x() / self.rect_image.width(),
                pos.y() / self.rect_image.height(),
            )
        ]

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect_image.contains(
            event.position()
        ):
            self.points = [self.relative(event)]

    def mouseMoveEvent(self, event):
        if self.points:
            if self.dialog.tool.currentText() != "Pen" or len(self.points) >= 1200:
                self.points = (
                    self.points[:1]
                    if self.dialog.tool.currentText() != "Pen"
                    else self.points[:-1]
                )
            self.points.append(self.relative(event))
            self.update()

    def mouseReleaseEvent(self, event):
        if not self.points:
            return
        self.points.append(self.relative(event))
        d = self.dialog
        if d.tool.currentText() == "Crop":
            if all(abs(a - b) > 0.005 for a, b in zip(self.points[0], self.points[-1])):
                d.history.append(d.edits.get("crop"))
                d.edits["crop"] = self.points[0] + self.points[-1]
        elif sum(len(mark[2]) for mark in d.edits["marks"]) + len(self.points) <= 3500:
            d.history.append("mark")
            d.edits["marks"].append(self.stroke())
        else:
            d.hint.setText("Annotation limit reached. Undo a stroke or save a copy.")
        self.points = []
        d.undo.setEnabled(bool(d.history))
        self.update()


class Editor(QScrollArea):
    def __init__(self, window, image):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAccessibleName("Image Adjustments")
        c = window.theme
        self.setStyleSheet(f"""
            QLabel, QCheckBox {{color:{c["text"]};}}
            QPushButton {{background:{c["btn"]}; color:{c["text"]}; border-radius:6px; padding:6px;}}
            QPushButton:hover {{background:{c["btn_hover"]};}}
            QPushButton:disabled {{color:{c["text_muted"]};}}
            QSlider::sub-page:horizontal {{background:{c["accent"]};border-radius:2px;}}
        """)
        self.edits = {"marks": []}
        self.history = []
        self.colour = "#ff633e"
        self.preview = self.base = (
            image.scaled(960, 960, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            if max(image.width(), image.height()) > 960
            else image
        )
        self.canvas = Canvas(self)
        panel = QWidget()
        panel.setObjectName("inspBody")
        self.setWidget(panel)
        side = QVBoxLayout(panel)
        side.addWidget(QLabel("<b>Crop &amp; Annotate</b>"))
        controls = QHBoxLayout()
        side.addLayout(controls)
        self.tool = QComboBox()
        self.tool.setAccessibleName("Drawing Tool")
        self.tool.addItems(["Crop", "Pen", "Arrow", "Box"])
        controls.addWidget(self.tool, 1)
        colour = QPushButton("Colour")
        controls.addWidget(colour)

        def pick():
            value = QColorDialog.getColor(QColor(self.colour), self)
            if value.isValid():
                self.colour = value.name()
                colour.setStyleSheet(f"border-bottom: 3px solid {self.colour}")

        colour.clicked.connect(pick)
        colour.setStyleSheet(f"border-bottom: 3px solid {self.colour}")
        self.undo = QPushButton("Undo Mark or Crop")
        self.undo.setDisabled(True)
        self.undo.clicked.connect(self.revert)
        side.addWidget(self.undo)
        side.addSpacing(10)
        side.addWidget(QLabel("<b>Adjust Colours</b>"))
        self.timer = QTimer(self, interval=55, singleShot=True)
        self.timer.timeout.connect(self.refresh)
        self.remove = QCheckBox("Remove Background")
        self.remove.setToolTip("Remove the top-left colour from connected edges.")
        self.remove.toggled.connect(self.schedule)
        self.sliders = {}
        for label in ("Brightness", "Contrast", "Saturation", "Vibrance", "Tolerance"):
            tolerance = label == "Tolerance"
            if tolerance:
                side.addSpacing(8)
                side.addWidget(self.remove)
            slider = QSlider(Qt.Horizontal)
            slider.setAccessibleName(label)
            slider.setRange(0 if tolerance else -100, 100)
            slider.setValue(10 if tolerance else 0)
            if tolerance:
                slider.setEnabled(False)
                self.remove.toggled.connect(slider.setEnabled)
            self.sliders[label.lower()] = slider
            caption = QLabel(f"{label}    {slider.value()}")
            slider.valueChanged.connect(
                lambda v, n=label, l=caption: l.setText(f"{n}    {v}")
            )
            slider.valueChanged.connect(self.schedule)
            side.addWidget(caption)
            side.addWidget(slider)
        side.addStretch()
        self.hint = QLabel(
            "Drag on the image to crop or annotate. The original stays unchanged."
        )
        self.hint.setWordWrap(True)
        side.addWidget(self.hint)
        buttons = self.buttons = QDialogButtonBox(
            QDialogButtonBox.Cancel | QDialogButtonBox.Reset
        )
        save = buttons.addButton("Save Copy", QDialogButtonBox.AcceptRole)
        save.setStyleSheet(f"background:{c['accent']};color:{c['accent_text']};")
        buttons.button(QDialogButtonBox.Reset).clicked.connect(self.reset)
        side.addWidget(buttons)

    def schedule(self):
        self.edits.update(
            {key: s.value() for key, s in self.sliders.items()},
            remove=self.remove.isChecked(),
        )
        self.timer.start()

    def refresh(self):
        self.preview = _adjust(self.base, self.edits)
        self.canvas.update()

    def revert(self):
        item = self.history.pop()
        if item == "mark":
            self.edits["marks"].pop()
        elif item is None:
            self.edits.pop("crop", None)
        else:
            self.edits["crop"] = item
        self.undo.setEnabled(bool(self.history))
        self.canvas.update()

    def reset(self):
        self.history.clear()
        self.edits = {"marks": []}
        self.undo.setDisabled(True)
        self.remove.setChecked(False)
        for key, slider in self.sliders.items():
            slider.setValue(10 if key == "tolerance" else 0)
        self.schedule()
