"""Generate the local preview samples used by setup and Settings."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPdfWriter, QPolygon

SAMPLES = {"Image": "png", "Audio": "wav", "Document": "pdf", "Code": "py"}
CODE = 'def welcome(name):\n    return f"Hello, {name}!"\n\nprint(welcome("Quick View"))'


def sample_image():
    image = QImage(960, 600, QImage.Format_RGB32)
    gradient = QLinearGradient(0, 0, 0, 460)
    gradient.setColorAt(0, QColor("#536cb4"))
    gradient.setColorAt(0.68, QColor("#f6ac93"))
    gradient.setColorAt(1, QColor("#ffdcac"))
    painter = QPainter(image)
    painter.fillRect(image.rect(), gradient)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#fff2c9"))
    painter.drawEllipse(580, 150, 166, 166)
    for colour, heights in [
        ("#7e6891", (395, 314, 184, 305, 214, 380, 291, 263, 341)),
        ("#51477b", (202, 261, 387, 344, 408, 382, 320, 395, 419)),
        ("#292b59", (366, 395, 434, 512, 501, 429, 414, 340, 260)),
    ]:
        painter.setBrush(QColor(colour))
        painter.drawPolygon(QPolygon([QPoint(i * 120, y) for i, y in enumerate(heights)]
                                     + [QPoint(960, 600), QPoint(0, 600)]))
    painter.end()
    return image


def make_sample(path, kind):
    if kind == "Code":
        path.write_text(CODE)
    elif kind == "Audio":
        import math
        import wave
        with wave.open(str(path), "wb") as stream:
            stream.setparams((1, 1, 16000, 0, "NONE", ""))
            for tone in (262, 330, 392, 523):
                stream.writeframes(bytes(round(128 + 22 * math.sin(i * math.pi / 8000)
                                               * math.sin(i * math.tau * tone / 16000))
                                         for i in range(8000)))
    elif kind == "Document":
        writer = QPdfWriter(str(path))
        writer.setResolution(96)
        painter = QPainter(writer)
        painter.setFont(QFont("Sans Serif", 24))
        painter.drawText(40, 70, "Welcome to Quick View")
        painter.setFont(QFont("Sans Serif", 13))
        painter.drawText(40, 120, "Try zooming in, then press Space to close this document.")
        painter.end()
    elif not sample_image().save(str(path)):
        raise OSError("Could not generate the image sample.")
