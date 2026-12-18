"""QuickView motion studies. Run python scripts/playground.py [--check]."""

import difflib
import json
import math
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import (
    QColor,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QShortcut,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

A = Qt.AlignCenter
SCENES = {
    "Folder overview": "Select a category to inspect its share of the scan.",
    "Cover flow": "Use Previous / Next or click either side of the artwork.",
    "Media timeline": "Drag across the waveform or adjust the seek control.",
    "Data explorer": "Choose a series and move across the chart to inspect values.",
    "Activity rings": "Inspect independent resource limits.",
    "Image channels": "Toggle channels to isolate their distributions.",
    "Liquid menu": "Open the capsule, then choose a sample action.",
    "Image comparison": "Scrub the divider to compare two colour treatments.",
    "Quick actions": "Switch tools and adjust the active setting.",
    "Search & filters": "Expand search and combine file categories.",
    "Notifications": "Trigger an event or dismiss the capsule.",
    "Permission banner": "Try a one-time decision. No network requests are made.",
    "Loading states": "Replay a transition from placeholder to loaded preview.",
    "Code comparison": "Edit either sample and recompute the line changes.",
    "Profile switcher": "Explore session presets without changing QuickView.",
    "Theme & menu": "Try the theme switch and morphing navigation icon.",
    "Shortcuts": "Press a keycap to try its playground action.",
}
FILES = [
    "Obsidian.flac",
    "Cover.png",
    "Notes.md",
    "Session.wav",
    "Tracks.csv",
    "Booklet.pdf",
]
COLORS = ["#ffc568", "#73d7bc", "#919aff", "#eb8999", "#70bcff"]
DEFAULT = {
    "Theme": "Dark",
    "Accent": "Amber",
    "Motion": "Standard",
    "Duration": 320,
    "Spring": 35,
    "Viscosity": 55,
    "Radius": 16,
    "Spacing": 12,
    "Text size": 14,
    "Surface opacity": 95,
}
CHOICES = {
    "Theme": ["Dark", "Light"],
    "Accent": ["Amber", "Mint", "Iris", "Rose", "Sky"],
    "Motion": ["Off", "Reduced", "Standard", "Expressive"],
}
RANGES = {
    "Duration": (80, 1100),
    "Spring": (0, 100),
    "Viscosity": (0, 100),
    "Radius": (0, 28),
    "Spacing": (6, 20),
    "Text size": (12, 18),
    "Surface opacity": (50, 100),
}


def button(name, fn):
    b = QPushButton(name)
    b.clicked.connect(lambda checked=False: fn())
    return b


def row(layout):
    r = QHBoxLayout()
    layout.addLayout(r)
    return r


def box(layout):
    w = QFrame()
    w.setObjectName("panel")
    v = QVBoxLayout(w)
    v.setContentsMargins(18, 18, 18, 18)
    layout.addWidget(w)
    return v


class ElasticSlider(QSlider):
    """Keep native keyboard and accessibility semantics, animate the paint only."""

    def __init__(self, lab):
        super().__init__(Qt.Horizontal)
        self.lab = lab
        self.setMinimumHeight(42)
        self.stretch = 0.0
        self.spring = QVariantAnimation(self)
        self.spring.valueChanged.connect(self.set_stretch)
        self.sliderPressed.connect(lambda: self.animate(1.0))
        self.sliderReleased.connect(lambda: self.animate(0.0))

    def set_stretch(self, v):
        self.stretch = v
        self.update()

    def animate(self, target):
        self.spring.stop()
        s = self.lab.settings
        if s["Motion"] in ("Reduced", "Off"):
            self.set_stretch(0.0)
            return
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(s["Spring"] / 30)
        self.spring.setEasingCurve(curve)
        self.spring.setDuration(s["Duration"] // 2 if target else s["Duration"])
        self.spring.setStartValue(self.stretch)
        self.spring.setEndValue(target)
        self.spring.start()

    def drag(self, e):
        self.setValue(round(100 * (e.position().x() - 20) / (self.width() - 40)))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self.drag(e)

    def mouseMoveEvent(self, e):
        if self.isSliderDown():
            self.drag(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setSliderDown(False)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            x = 20 + (self.width() - 40) * self.value() / 100
            y = self.height() / 2
            a = self.lab.accent
            r = 4 + 2 * self.stretch
            d = 10 + self.stretch * self.lab.settings["Viscosity"] * 0.085
            p.setPen(Qt.NoPen)
            for width, col in [(self.width() - 40, self.lab.line), (x - 20, a)]:
                p.setBrush(QColor(col))
                p.drawRoundedRect(QRectF(20, y - r, width, 2 * r), r, r)
            p.setPen(
                QPen(QColor(self.lab.fg if self.hasFocus() else self.lab.panel), 2)
            )
            p.drawRoundedRect(QRectF(x - d, y - 10, 2 * d, 20), 10, 10)


class Canvas(QWidget):
    def __init__(self, lab):
        super().__init__()
        self.lab = lab
        self.setMinimumSize(400, 310)
        self.setMouseTracking(True)
        self.anim = QVariantAnimation(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.valueChanged.connect(self.tick)
        self.t = 1.0
        self.hits = []
        self.cursor = None

    def tick(self, t):
        self.t = t
        if self.lab.scene == "Code comparison" and hasattr(self.lab, "fade"):
            self.lab.fade.setOpacity(0.3 + 0.7 * t)
        self.update()

    def replay(self):
        self.anim.stop()
        s = self.lab.settings
        if s["Motion"] == "Off":
            self.tick(1.0)
            return
        self.anim.setDuration(
            min(120, s["Duration"]) if s["Motion"] == "Reduced" else s["Duration"]
        )
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.tick(0.0)
        self.anim.start()

    def mouseMoveEvent(self, e):
        self.cursor = e.position()
        if e.buttons() & Qt.LeftButton and self.lab.scene in (
            "Media timeline",
            "Image comparison",
        ):
            self.seek()
        self.update()

    def leaveEvent(self, e):
        self.cursor = None
        self.update()

    def seek(self):
        if self.lab.scene == "Image comparison":
            self.lab.slider.setValue(round(self.cursor.x() * 100 / self.width()))
            return
        self.lab.slider.setValue(
            round(100 * (self.cursor.x() - 22) / (self.width() - 44))
        )

    def mousePressEvent(self, e):
        self.cursor = e.position()
        if self.lab.scene in ("Media timeline", "Image comparison"):
            self.seek()
        for rect, fn in self.hits:
            if rect.contains(self.cursor):
                fn()
                break

    def paintEvent(self, event):
        start = time.perf_counter()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            self.p = p
            self.hits = []
            self.draw()
        self.lab.paint_ms = (time.perf_counter() - start) * 1000
        if self.t == 1.0 and self.lab.perf.text() == "":
            self.lab.perf.setText(f"Canvas paint   {self.lab.paint_ms:.2f} ms")

    def rect(self, x, y, w, h, c, r=None):
        p = self.p
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c))
        rc = QRectF(x, y, w, h)
        r = self.lab.settings["Radius"] if r is None else r
        p.drawRoundedRect(rc, r, r)
        return rc

    def label(self, x, y, w, h, msg, size=14, col=None, bold=False, align=A):
        p = self.p
        f = p.font()
        f.setPixelSize(size + self.lab.settings["Text size"] - 14)
        f.setBold(bold)
        p.setFont(f)
        p.setPen(QColor(col or self.lab.fg))
        p.drawText(
            QRectF(x, y, w, h),
            align,
            p.fontMetrics().elidedText(str(msg), Qt.ElideRight, int(max(0, w))),
        )

    def arc(self, x, y, r, a, b, col, width):
        self.p.setBrush(Qt.NoBrush)
        self.p.setPen(QPen(QColor(col), width))
        self.p.drawArc(
            QRectF(x - r, y - r, 2 * r, 2 * r), int(1440 - a * 16), int(-b * 16)
        )

    def draw(self):
        l = self.lab
        s = l.settings
        name = l.scene
        w = self.width()
        h = self.height()
        x = w / 2
        y = h / 2
        p = self.p
        c = l.accent
        fg = l.fg
        mut = l.muted
        ink = "#15171b"
        i = l.index
        t = self.t if s["Motion"] != "Reduced" else 1.0
        k = t + math.sin(t * math.pi * 2) * t * (1 - t) * s["Spring"] / 100 * (
            1.8 if s["Motion"] == "Expressive" else 1
        )
        colors = [c] + [v for v in COLORS if v != c]
        if name in ("Folder overview", "Activity rings"):
            folder = name == "Folder overview"
            vals = [42, 28, 18, 12] if folder else [78, 54, 32]
            labels = (
                ["Audio", "Images", "Documents", "Other"]
                if folder
                else ["Cache", "Memory", "Disk"]
            )
            cx = w * 0.255
            r = min(w * 0.18, h * 0.34)
            a = 0
            for j, v in enumerate(vals):
                rad = r if folder else r - j * 23
                if not folder:
                    self.arc(cx, y, rad, 0, 360, l.line, 14)
                self.arc(
                    cx,
                    y,
                    rad,
                    a,
                    max(0, v * 3.6 * t - 2),
                    colors[j],
                    (24 if i == j else 17) if folder else 14,
                )
                if folder:
                    a += v * 3.6
                yy = y - len(vals) * 24 + j * 48
                region = self.rect(
                    w * 0.51, yy, w * 0.49, 42, l.line if i == j else l.panel, 9
                )
                self.hits.append((region, lambda j=j: l.choose(j)))
                self.rect(w * 0.53, yy + 15, 10, 10, colors[j], 4)
                self.label(
                    w * 0.53 + 18,
                    yy,
                    w * 0.47 - 78,
                    42,
                    labels[j],
                    13,
                    fg,
                    False,
                    Qt.AlignLeft | Qt.AlignVCenter,
                )
                self.label(w - 57, yy, 55, 42, f"{v}%", 13, fg, True)
            if folder:
                self.label(
                    0, y - 32, cx * 2, 40, f"{24 * vals[i] * t / 100:.1f}", 25, fg, True
                )
                self.label(0, y + 6, cx * 2, 24, "GB / 24 GB", 12, mut)
            else:
                self.label(0, y - 14, cx * 2, 28, f"{vals[i]}%", 14)
        elif name == "Cover flow":
            titles = ["Orbit", "Monolith", "Afterglow", "Low Tide", "Rift"]
            side = min(h * 0.70, w * 0.52)
            for off in [-2, 2, -1, 1, 0]:
                j = (i + off) % 5
                d = off + l.direction * (1 - k)
                z = side * (1 - 0.14 * min(abs(d), 2))
                left = x + d * side * 0.69 - z / 2
                top = y - z / 2 - 15
                p.save()
                p.translate(left, top)
                p.shear(0, 0.11 * max(-1, min(d, 1)))
                path = QPainterPath()
                path.addRoundedRect(QRectF(0, 0, z, z), s["Radius"], s["Radius"])
                p.setClipPath(path)
                grad = QLinearGradient(0, 0, z, z)
                grad.setColorAt(0, QColor(colors[j]))
                grad.setColorAt(1, QColor("#151531"))
                p.fillPath(path, grad)
                for n in range(25):
                    self.arc(
                        z * 0.72,
                        z * 0.68,
                        z * (0.09 + n * 0.029),
                        0,
                        360,
                        "#88172232",
                        2,
                    )
                self.label(
                    8,
                    z * 0.08,
                    z - 16,
                    40,
                    titles[j].upper(),
                    int(z * 0.096),
                    ink,
                    True,
                )
                if off:
                    p.fillPath(path, QColor("#66000000"))
                p.restore()
            self.label(
                0, y + side / 2, w, 36, f"{i + 1} / 5    ·    {titles[i]}", 15, fg, True
            )
            for d in [-1, 1]:
                self.hits.append(
                    (QRectF(0 if d < 0 else x, 0, x, h), lambda d=d: l.step(d))
                )
        elif name in ("Data explorer", "Image channels", "Media timeline"):
            media = name == "Media timeline"
            image = name == "Image channels"
            n = 100 if media or image else 24
            width = w - 44
            step = width / n
            base = y if media else h - 44
            pos = (
                min(n - 1, max(0, int((self.cursor.x() - 22) / step)))
                if self.cursor
                else n - 1
            )
            for j in range(3) if image else [i]:
                if image and not l.buttons[j].isChecked():
                    continue
                data = [
                    round(
                        85 * math.exp(-(((q - 27 - j * 20) / 19) ** 2))
                        + 6 * math.sin(q) ** 2
                    )
                    if image
                    else int(
                        15
                        + 70 * abs(math.sin(q * 0.18 + j) * math.cos(q * 0.72 + 1))
                        + q % 11
                    )
                    for q in range(n)
                ]
                color = ["#ea6979", "#54ca8a", "#668eff"][j] if image else c
                path = QPainterPath()
                path.moveTo(22, base)
                for q, v in enumerate(data):
                    u = 22 + q * step
                    z = v * t * (h - 124) / 100
                    if media:
                        self.rect(
                            u,
                            y - z / 2,
                            step * 0.7,
                            z,
                            c if q < l.slider.value() else l.line,
                            2,
                        )
                    elif l.mode == "Bars" and not image:
                        self.rect(u, base - z, step * 0.74, z, c, 3)
                    else:
                        path.lineTo(u + step / 2, base - z)
                if not media and (image or l.mode != "Bars"):
                    p.setPen(QPen(QColor(color), 2))
                    p.setBrush(Qt.NoBrush)
                    p.drawPath(path)
                    path.lineTo(w - 22, base)
                    p.fillPath(path, QColor("#35" + color[1:]))
            if media:
                sec = round(258 * l.slider.value() / 100)
                self.label(0, 12, w, 40, "Obsidian   /   04:18", 18, fg, True)
                self.label(
                    0, h - 62, w, 44, f"{sec // 60:02}:{sec % 60:02}", 24, c, True
                )
            elif image:
                self.label(0, 10, w, 40, "Channel distribution", 17)
            else:
                self.label(
                    16,
                    6,
                    w * 0.6,
                    34,
                    ["Throughput · MB/s", "Latency · ms", "CPU · %"][i],
                    15,
                    mut,
                    True,
                    Qt.AlignLeft | Qt.AlignVCenter,
                )
                self.label(
                    16,
                    38,
                    145,
                    36,
                    round(data[pos] * t),
                    28,
                    fg,
                    True,
                    Qt.AlignLeft | Qt.AlignVCenter,
                )
                for q, v in enumerate(data):
                    self.rect(w - 134 + q * 5, 60 - v * 0.38, 3, v * 0.38, c, 1)
                self.label(0, h - 35, w, 30, f"Sample {pos + 1} of 24", 13, mut)
                self.rect(22 + (pos + 0.5) * step, 86, 1, base - 86, mut, 0)
        else:
            self.feedback(w, h, k, t)

    def feedback(self, w, h, k, t):
        l = self.lab
        x = w / 2
        y = h / 2
        c = l.accent
        name = l.scene
        ink = "#14171b"
        if name == "Theme & menu":
            u = k if l.expanded else 1 - k
            self.rect(x - 148, y - 38, 76, 76, l.line)
            self.p.save()
            self.p.translate(x - 110, y)
            for sign in [-1, 1]:
                self.p.save()
                self.p.translate(0, sign * 12 * (1 - u))
                self.p.rotate(sign * 45 * u)
                self.rect(-18, -2, 36, 4, c, 2)
                self.p.restore()
            self.rect(-18 * (1 - u), -2, 36 * (1 - u), 4, c, 2)
            self.p.restore()
            self.hits.append((QRectF(x - 148, y - 38, 76, 76), l.hamburger))
            self.hits.append(
                (self.rect(x + 2, y - 38, 146, 76, l.line, 38), l.switch_theme)
            )
            a = 1 if l.settings["Theme"] == "Light" else 0
            pos = l.old_theme + (a - l.old_theme) * k
            self.rect(x + 10 + pos * 70, y - 30, 60, 60, c, 30)
            if not a:
                self.rect(x + 29 + pos * 70, y - 31, 44, 44, l.line, 22)
            self.label(
                0,
                y + 60,
                w,
                40,
                "Navigation open" if l.expanded else "Navigation closed",
            )
            return
        if name == "Loading states":
            for j, f in enumerate(FILES[:4]):
                yy = y - 114 + j * 58
                self.rect(14, yy, 44, 44, c if t > (j + 1) * 0.21 else l.line, 9)
                if t > (j + 1) * 0.21:
                    self.label(
                        72,
                        yy,
                        w - 85,
                        44,
                        f,
                        15,
                        l.fg,
                        True,
                        Qt.AlignLeft | Qt.AlignVCenter,
                    )
                else:
                    self.rect(74, yy + 12, w * (0.42 + j * 0.08), 18, l.line)
            return
        if name == "Image comparison":
            cut = w * l.slider.value() / 100
            for start, end, pair in [
                (0, cut, ("#c4ccd9", "#454f69")),
                (cut, w, (c, "#475191")),
            ]:
                self.p.save()
                self.p.setClipRect(QRectF(start, 0, end - start, h))
                g = QLinearGradient(0, 0, 0, h)
                g.setColorAt(0, QColor(pair[0]))
                g.setColorAt(1, QColor(pair[1]))
                self.p.fillRect(self.rect(0, 0, w, h, l.line, 0), g)
                self.arc(x, y, min(w, h) * 0.22, 0, 360, "#bcffffff", 26)
                for j in range(4):
                    path = QPainterPath()
                    path.moveTo(0, h)
                    for q in range(w + 1):
                        path.lineTo(
                            q,
                            h
                            * (
                                0.54
                                + j * 0.11
                                + 0.08 * math.sin(q * 0.015 + j)
                                + 0.035 * math.cos(q * 0.04 + j)
                            ),
                        )
                    path.lineTo(w, h)
                    self.p.fillPath(path, QColor("#60131d34"))
                self.p.restore()
            self.rect(cut - 1, 0, 2, h, "#ffffff", 0)
            self.label(4, h - 50, 100, 40, "Original", 14, "#ffffff")
            self.label(w - 104, h - 50, 100, 40, "Adjusted", 14, "#ffffff")
            return
        if name == "Liquid menu":
            u = k if l.opened else 1 - k
            trigger = self.rect(x - 90, y - 121, 180, 50, c, 25)
            self.hits.append((trigger, l.toggle_menu))
            self.label(
                x - 90,
                y - 121,
                180,
                50,
                "×    Close" if l.opened else "☰    Actions",
                15,
                ink,
                True,
            )
            if u > 0:
                z = max(0, min(u, 1))
                neck = (1 - z) * l.settings["Viscosity"]
                self.rect(x - neck / 2, y - 74, neck, 32, c, 8)
                self.rect(x - 128 * z, y - 61 + 12 * z, 256 * z, 165 * z, c)
                if z > 0.85:
                    for j, action in enumerate(
                        ["Open with…", "Pin preview", "Show properties"]
                    ):
                        rc = QRectF(x - 118, y - 42 + j * 50, 236, 47)
                        if self.cursor and rc.contains(self.cursor):
                            self.rect(rc.x(), rc.y(), 236, 47, "#30ffffff")
                        self.label(rc.x(), rc.y(), 236, 47, action, 15, ink)
                        self.hits.append(
                            (rc, lambda action=action: l.toggle_menu(action))
                        )
            return
        if name == "Quick actions":
            xx = x + 100 * (l.previous + (l.index - l.previous) * k - 1)
            spread = l.settings["Viscosity"] * 0.25
            self.rect(x - 150, y - 66, 300, 54, l.line, 27)
            self.rect(
                xx - 44 - spread * (1 - t), y - 61, 88 + 2 * spread * (1 - t), 44, c, 22
            )
            for j, title in enumerate(["Zoom", "Light", "Volume"]):
                rc = QRectF(x - 150 + j * 100, y - 66, 100, 54)
                self.hits.append((rc, lambda j=j: l.choose(j)))
                self.label(
                    rc.x(),
                    rc.y(),
                    100,
                    54,
                    title,
                    13,
                    ink if abs(rc.center().x() - xx) < 48 else l.fg,
                    True,
                )
            path = QPainterPath()
            path.moveTo(xx - 13 - spread, y - 24)
            path.cubicTo(
                xx - spread * 0.3,
                y,
                xx - spread * 0.3,
                y + 20,
                xx - 18 - spread,
                y + 30,
            )
            path.lineTo(xx + 18 + spread, y + 30)
            path.cubicTo(
                xx + spread * 0.3,
                y + 20,
                xx + spread * 0.3,
                y,
                xx + 13 + spread,
                y - 24,
            )
            path.closeSubpath()
            if spread:
                self.p.fillPath(path, QColor(c))
            self.rect(x - 155, y + 22, 310, 60, c, 28)
            self.label(x - 149, y + 22, 298, 60, f"{l.slider.value()}%", 20, ink, True)
            return
        if not l.message:
            return
        width = 60 + (min(w - 22, 380) - 60) * k
        self.rect(x - width / 2, y - 35, width, 70, c, 35)
        if t > 0.53:
            self.label(
                x - width / 2 + 8, y - 32, width - 16, 64, l.message, 16, ink, True
            )
        else:
            for j in range(3):
                self.rect(
                    x - 22 + j * 18, y - 4 + 5 * math.sin(t * 15 + j), 8, 8, ink, 4
                )


class Lab(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("QuickView  /  Component Playground")
        self.resize(1190, 760)
        self.settings = DEFAULT.copy()
        self.fields = {}
        self.paint_ms = 0
        layout = QHBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(14)
        left = box(layout)
        left.parentWidget().setFixedWidth(218)
        left.addWidget(QLabel("QUICKVIEW   /   LAB"))
        self.find = QLineEdit()
        self.find.setPlaceholderText("Filter studies")
        left.addWidget(self.find)
        self.nav = QListWidget()
        self.nav.addItems(list(SCENES))
        left.addWidget(self.nav)
        self.find.textChanged.connect(self.filter)
        left.addWidget(QLabel("Sample data only"))
        center = QVBoxLayout()
        layout.addLayout(center, 1)
        top = row(center)
        self.title = QLabel()
        self.title.setObjectName("heading")
        top.addWidget(self.title, 1)
        top.addWidget(button("PNG", self.capture))
        top.addWidget(button("Replay", self.replay))
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        center.addWidget(self.hint)
        self.stage = box(center)
        center.setStretchFactor(self.stage, 1)
        self.canvas = Canvas(self)
        self.stage.addWidget(self.canvas, 1)
        self.dynamic = QWidget()
        self.stage.addWidget(self.dynamic)
        self.status = QLabel()
        self.pin = QLabel()
        self.pin.setAlignment(A)
        self.pin.setWindowTitle("Pinned reference")
        top.insertWidget(1, button("Pin reference", self.reference))
        self.perf = QLabel()

        center.addWidget(self.status)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(246)
        layout.addWidget(scroll)
        right = QFrame()
        right.setObjectName("panel")
        scroll.setWidget(right)
        self.inspector = QVBoxLayout(right)
        self.inspector.setContentsMargins(14, 16, 14, 16)
        self.inspector.addWidget(QLabel("APPEARANCE"))
        for key, value in DEFAULT.items():
            if key in CHOICES:
                field = QComboBox()
                field.addItems(CHOICES[key])
                field.setCurrentText(value)
                field.currentTextChanged.connect(lambda v, key=key: self.adjust(key, v))
                r = row(self.inspector)
                r.addWidget(QLabel(key))
                r.addWidget(field, 1)
            else:
                field = QSlider(Qt.Horizontal)
                field.setRange(*RANGES[key])
                field.setValue(value)
                label = QLabel(f"{key}    {value}")
                self.inspector.addWidget(label)
                self.inspector.addWidget(field)
                field.valueChanged.connect(
                    lambda v, key=key, label=label: (
                        label.setText(f"{key}    {v}"),
                        self.adjust(key, v),
                    )
                )
            field.setAccessibleName(key)
            self.fields[key] = field
        self.inspector.addWidget(self.perf)
        self.inspector.addStretch()
        r = row(self.inspector)
        r.addWidget(button("Load", self.load))
        r.addWidget(button("Save", self.save))
        self.inspector.addWidget(button("Reset style", lambda: self.apply(DEFAULT)))
        self.nav.currentTextChanged.connect(self.build)
        self.nav.setCurrentRow(0)
        self.style_lab()
        for key, fn in [
            ("Ctrl+R", self.replay),
            ("Ctrl+K", self.find.setFocus),
            ("Ctrl+T", self.theme),
        ]:
            QShortcut(QKeySequence(key), self, activated=fn)

    def filter(self, q):
        for j in range(self.nav.count()):
            item = self.nav.item(j)
            item.setHidden(q.casefold() not in item.text().casefold())

    def theme(self):
        self.fields["Theme"].setCurrentIndex(1 - self.fields["Theme"].currentIndex())

    def adjust(self, key, v):
        self.settings[key] = v
        if key in ["Duration", "Spring", "Motion", "Viscosity"]:
            self.replay()
        else:
            self.style_lab()

    def style_lab(self):
        s = self.settings
        self.accent = COLORS[CHOICES["Accent"].index(s["Accent"])]
        self.bg, self.panel, self.line, self.fg, self.muted = (
            ("#101216", "#1b1e24", "#323741", "#f4f4f6", "#aeb6c5")
            if s["Theme"] == "Dark"
            else ("#e7ebef", "#ffffff", "#dae0e8", "#182030", "#475163")
        )
        self.stage.setSpacing(s["Spacing"])
        r = s["Radius"]
        a = self.accent
        self.setStyleSheet(f"""
  QWidget {{background:{self.bg};color:{self.fg};font-size:{s["Text size"]}px;}}
  QFrame#panel {{background:rgba({QColor(self.panel).red()},{QColor(self.panel).green()},{QColor(self.panel).blue()},{s["Surface opacity"]}%);border-radius:{r}px}}
  QLabel,QListWidget,QSlider,QWidget#dynamic {{background:transparent;border:none}}
  QLabel#heading {{font-size:24px;font-weight:700}}
  QScrollArea {{border:none}}
  QLineEdit,QPlainTextEdit,QPushButton,QComboBox {{background:{self.line};border:1px solid transparent;border-radius:{min(12, r)}px;padding:7px}}
  QPushButton:hover,QPushButton:focus,QLineEdit:focus {{border-color:{a}}}
  QListWidget::item {{padding:{s["Spacing"] // 2 + 3}px 6px;border-radius:{min(10, r)}px}}
  QListWidget::item:selected,QPushButton:checked {{background:{a};color:#17191e}}
  QSlider::groove:horizontal {{height:6px;background:{self.line};border-radius:3px}}
  QSlider::sub-page:horizontal {{background:{a};border-radius:3px}}
  QSlider::handle:horizontal {{background:{a};width:16px;margin:-5px 0;border-radius:8px}}
  """)
        self.canvas.update()

    def apply(self, d):
        if not isinstance(d, dict) or d.keys() != DEFAULT.keys():
            raise ValueError("Unexpected preset keys")
        for k, v in d.items():
            if k in CHOICES:
                if v not in CHOICES[k]:
                    raise ValueError(k)
            elif type(v) != int or not RANGES[k][0] <= v <= RANGES[k][1]:
                raise ValueError(k)
        for k, v in d.items():
            f = self.fields[k]
            f.setCurrentText(v) if k in CHOICES else f.setValue(v)

    def save(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save style", "quickview-style.json", "JSON (*.json)"
        )
        if path:
            try:
                Path(path).write_text(
                    json.dumps(self.settings, indent=2), encoding="utf8"
                )
            except OSError as e:
                QMessageBox.warning(self, "Save failed", str(e))

    def load(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load style", "", "JSON (*.json)")
        if path:
            try:
                self.apply(json.loads(Path(path).read_text(encoding="utf8")))
            except (OSError, ValueError) as e:
                QMessageBox.warning(self, "Invalid style", str(e))

    def replay(self):
        self.perf.clear()
        self.canvas.replay()
        if self.scene == "Code comparison" and self.settings["Motion"] == "Off":
            self.fade.setOpacity(1.0)
        if self.scene == "Code comparison":
            self.compare()

    def choose(self, j):
        self.previous = self.index
        self.index = j
        for n, b in enumerate(self.buttons):
            b.setChecked(n == j)
        if self.scene == "Profile switcher":
            self.message = [
                "Balanced controls",
                "Tree and minimap",
                "Large thumbnails",
                "Artwork and subtitles",
                "Sepia reading",
                "Compact controls",
            ][j]
        self.replay()

    def step(self, d):
        self.direction = d
        self.index = (self.index + d) % 5
        self.replay()

    def notify(self, msg):
        self.message = msg
        self.replay()

    def hamburger(self):
        self.expanded = not self.expanded
        self.old_theme = int(self.settings["Theme"] == "Light")
        self.replay()

    def switch_theme(self):
        self.old_theme = int(self.settings["Theme"] == "Light")
        self.theme()
        self.replay()

    def toggle_menu(self, action=None):
        self.opened = False if action else not self.opened
        self.status.setText(
            "Simulated action  ·  " + action if action else "Sample menu"
        )
        self.replay()

    def reference(self):
        self.pin.setPixmap(self.stage.parentWidget().grab())
        self.pin.setWindowTitle("Reference  /  " + self.scene)
        self.pin.adjustSize()
        self.pin.show()
        self.pin.raise_()

    def closeEvent(self, event):
        self.pin.close()
        super().closeEvent(event)

    def capture(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Capture study", self.scene + ".png", "PNG (*.png)"
        )
        if path and not self.stage.parentWidget().grab().save(path, "PNG"):
            QMessageBox.warning(self, "Capture", "Could not save the image.")

    def copy(self):
        QApplication.clipboard().setText(FILES[0])
        self.notify("✓  Filename copied")

    def compare(self):
        lines = list(
            difflib.ndiff(
                self.before.toPlainText().splitlines(),
                self.after.toPlainText().splitlines(),
            )
        )
        self.diff.setPlainText("\n".join(v for v in lines if not v.startswith("?")))

        highlights = []
        block = self.diff.document().firstBlock()
        while block.isValid():
            mark = block.text()[:1]
            if mark in ("+", "-"):
                selection = QTextEdit.ExtraSelection()
                selection.cursor = QTextCursor(block)
                selection.format.setProperty(QTextFormat.FullWidthSelection, True)
                selection.format.setBackground(
                    QColor("#4047c598" if mark == "+" else "#40ed6471")
                )
                highlights.append(selection)
            block = block.next()
        self.diff.setExtraSelections(highlights)

    def build(self, name):
        if not name:
            return
        self.perf.clear()
        self.canvas.anim.stop()
        self.scene = name
        self.title.setText(name)
        self.hint.setText(SCENES[name])
        self.status.setText("Ctrl+K   Filter      Ctrl+R   Replay      Ctrl+T   Theme")
        self.stage.removeWidget(self.dynamic)
        self.dynamic.hide()
        self.dynamic.deleteLater()
        self.dynamic = QWidget()
        self.dynamic.setObjectName("dynamic")
        self.stage.addWidget(self.dynamic)
        v = QVBoxLayout(self.dynamic)
        v.setContentsMargins(0, 0, 0, 0)
        self.index = self.previous = self.direction = 0
        self.buttons = []
        self.mode = "Area"
        self.message = "Preview ready"
        self.canvas.setVisible(name not in ("Code comparison", "Search & filters"))

        def actions(items):
            r = row(v)
            for title, fn in items:
                r.addWidget(button(title, fn))

        def select(names):
            r = row(v)
            for j, title in enumerate(names):
                if j == 3 and len(names) > 4:
                    r = row(v)
                b = button(title, lambda j=j: self.choose(j))
                b.setCheckable(True)
                b.setChecked(j == 0)
                r.addWidget(b)
                self.buttons.append(b)

        if name == "Folder overview":
            select(["Audio", "Images", "Docs", "Other"])
        elif name == "Activity rings":
            select(["Cache", "Memory", "Disk"])
        elif name == "Cover flow":
            actions(
                [("Previous", lambda: self.step(-1)), ("Next", lambda: self.step(1))]
            )
        elif name == "Liquid menu":
            self.opened = True
            actions(
                [
                    ("Toggle menu", self.toggle_menu),
                    ("Pin", lambda: self.toggle_menu("Pin preview")),
                    ("Properties", lambda: self.toggle_menu("Show properties")),
                ]
            )
        elif name in ("Media timeline", "Quick actions", "Image comparison"):
            self.slider = ElasticSlider(self)
            self.slider.setAccessibleName(name)
            self.slider.setRange(0, 100)
            self.slider.setValue(43)
            self.slider.valueChanged.connect(self.canvas.update)
            v.addWidget(self.slider)
            if name == "Quick actions":
                select(["Zoom", "Light", "Volume"])
        elif name == "Data explorer":
            select(["Throughput", "Latency", "CPU"])

            def switch():
                self.mode = "Area" if self.mode == "Bars" else "Bars"
                self.replay()

            actions([("Switch area / bars", switch)])
        elif name in ("Image channels", "Search & filters"):
            search = name == "Search & filters"
            query = QLineEdit()
            query.setPlaceholderText("Search files…")
            results = QListWidget()

            def refresh():
                if search:
                    results.clear()
                    results.addItems(
                        [
                            f
                            for f, j in zip(FILES, [0, 1, 2, 0, 2, 2])
                            if self.buttons[j].isChecked()
                            and query.text().casefold() in f.casefold()
                        ]
                    )
                self.canvas.update()

            if search:
                animation = QVariantAnimation(query)
                animation.valueChanged.connect(query.setMaximumHeight)

                def toggle_search():
                    animation.stop()
                    target = (
                        0 if query.maximumHeight() > 0 else query.sizeHint().height()
                    )
                    if self.settings["Motion"] in ("Reduced", "Off"):
                        query.setMaximumHeight(target)
                    else:
                        animation.setStartValue(query.height())
                        animation.setEndValue(target)
                        animation.setDuration(self.settings["Duration"])
                        animation.start()
                    if target:
                        query.setFocus()

                actions([("Toggle search", toggle_search)])
                v.addWidget(query)
                query.textChanged.connect(refresh)
            r = row(v)
            for title in (
                ["Audio", "Images", "Documents"] if search else ["Red", "Green", "Blue"]
            ):
                b = button(title, refresh)
                b.setCheckable(True)
                b.setChecked(True)
                r.addWidget(b)
                self.buttons.append(b)
            if search:
                v.addWidget(results)
                refresh()
            else:
                query.deleteLater()
                results.deleteLater()
        elif name == "Notifications":
            actions(
                [
                    ("Copy name", self.copy),
                    ("Error", lambda: self.notify("Preview unavailable")),
                    ("Dismiss", lambda: self.notify("")),
                ]
            )
        elif name == "Permission banner":
            self.message = "Load remote images?"
            actions(
                [
                    ("Keep blocked", lambda: self.notify("Images blocked")),
                    ("Allow once", lambda: self.notify("Allowed for this example")),
                ]
            )
        elif name == "Profile switcher":
            select(
                ["Default", "Developer", "Photographer", "Media", "Reader", "Minimal"]
            )
            self.choose(0)
        elif name == "Theme & menu":
            self.old_theme = int(self.settings["Theme"] == "Light")
            self.expanded = True
            actions([("Menu", self.hamburger), ("Change theme", self.switch_theme)])
        elif name == "Shortcuts":
            self.message = "Keyboard shortcuts"
            actions(
                [
                    ("Ctrl+K", self.find.setFocus),
                    ("Ctrl+R", self.replay),
                    ("Ctrl+T", self.theme),
                ]
            )
        elif name == "Code comparison":
            r = row(v)
            self.before = QPlainTextEdit("def preview(path):\n    return read(path)")
            self.after = QPlainTextEdit(
                "def preview(path):\n    image = decode(path)\n    return image"
            )
            for title, editor in [("Before", self.before), ("After", self.after)]:
                editor.setAccessibleName(title)
                r.addWidget(editor)
            self.diff = QPlainTextEdit()
            self.diff.setReadOnly(True)
            self.fade = QGraphicsOpacityEffect(self.diff)
            self.diff.setGraphicsEffect(self.fade)
            for editor in (self.before, self.after):
                editor.setMaximumBlockCount(400)
            v.addWidget(self.diff)
            actions([("Compare", self.replay)])
        self.replay()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    lab = Lab()
    lab.show()
    if "--check" in sys.argv:
        for theme in CHOICES["Theme"]:
            lab.apply(dict(DEFAULT, Theme=theme, Motion="Off"))
            for j, name in enumerate(SCENES):
                lab.nav.setCurrentRow(j)
                app.processEvents()
                for b in lab.buttons:
                    b.click()
                assert not lab.grab().isNull()
                if name == "Code comparison":
                    assert "+     image" in lab.diff.toPlainText()
                print(theme, name, round(lab.paint_ms, 2))
    else:
        sys.exit(app.exec())
