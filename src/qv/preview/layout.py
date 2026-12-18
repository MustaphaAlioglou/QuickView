"""Panel and inspector geometry within the full-screen preview overlay."""

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QWidget

from qv.desktop import theme

COLOURS = {
    "image": "#21776d",
    "svg": "#21776d",
    "anim": "#21776d",
    "video": "#794caf",
    "audio": "#ae3c68",
    "pdf": "#b24338",
    "archive": "#926526",
    "folder": "#2669ac",
    "text": "#3267b1",
    "markdown": "#226ca4",
    "json": "#2b7855",
    "csv": "#2b7855",
    "sheets": "#2b7855",
    "epub": "#935029",
    "office": "#395fbf",
}


def format_icon(kind, colours):
    name = {
        "image": "image",
        "anim": "image",
        "svg": "image",
        "audio": "music",
        "video": "activity",
        "folder": "folder",
        "archive": "layers",
        "text": "code-xml",
        "json": "blocks",
        "csv": "blocks",
        "sheets": "blocks",
        "html": "code-xml",
        "compare": "files",
    }.get(kind, "file-text")
    return theme.icon(name, theme.readable(colours["accent"], colours))


def palette(window, values):
    accent = values["accent"]
    if values["format_accents"] == "on":
        accent = COLOURS.get(getattr(window, "current_kind", None), accent)
    from PySide6.QtWidgets import QApplication

    colours = theme.load(window.theme_name, QApplication.palette(), accent)
    if values["high_contrast"] == "on":
        theme.contrast(colours)
    return colours


class PanelGrip(QWidget):
    def __init__(self, window):
        super().__init__(window.panel)
        self.owner = window
        self.setFixedSize(16, 16)
        self.setCursor(Qt.SizeFDiagCursor)
        self.setAccessibleName("Resize Preview")
        self.setToolTip("Drag to resize the preview")
        window.panel.installEventFilter(self)
        self.origin = None

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show):
            self.move(obj.width() - 19, obj.height() - 19)
            self.raise_()
        return False

    def paintEvent(self, event):
        p = QPainter(self)
        p.setPen(QColor(self.owner.theme["text_muted"]))
        for i in (4, 8, 12):
            p.drawLine(i, 14, 14, i)
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.origin = event.globalPosition().toPoint()
            self.size_at_start = self.owner._panel_size
            self.owner._panel_pos = self.owner.panel.pos()

    def mouseMoveEvent(self, event):
        if self.origin is None or not event.buttons() & Qt.LeftButton:
            return
        owner = self.owner
        delta = event.globalPosition().toPoint() - self.origin
        size = self.size_at_start + QSize(delta.x(), delta.y())
        owner._panel_size = size.expandedTo(QSize(528, 416)).boundedTo(owner.size())
        owner._place_panel()
        owner._lock_panel_size = True
        if owner._applied_settings["remember_layout"] == "on":
            owner._panel_sizes[owner.current_kind] = owner._panel_size

    def mouseReleaseEvent(self, event):
        self.origin = None


class Divider(QFrame):
    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        self.setObjectName("inspectorDivider")
        self.setFixedWidth(5)
        self.setCursor(Qt.SplitHCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName("Inspector Width")
        self.setToolTip("Drag to resize or use Left and Right. Double-click to reset.")
        self.start = None

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.start = e.globalPosition().x() + self.shell.side_width

    def mouseDoubleClickEvent(self, e):
        self.start = None
        self.shell.set_side_width(self.shell.initial_width)

    def mouseMoveEvent(self, e):
        if self.start is not None and e.buttons() & Qt.LeftButton:
            self.shell.set_side_width(round(self.start - e.globalPosition().x()))

    def event(self, e):
        if e.type() in (QEvent.ShortcutOverride, QEvent.KeyPress) and e.key() in (
            Qt.Key_Left,
            Qt.Key_Right,
        ):
            e.accept()
            if e.type() == QEvent.KeyPress:
                self.shell.set_side_width(
                    self.shell.side_width + (12 if e.key() == Qt.Key_Left else -12)
                )
            return True
        return super().event(e)


class Transition(QWidget):
    """Fade a bounded snapshot over a freshly selected view."""

    def __init__(self, parent, old, duration):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(old.geometry())
        self.pix = old.grab()
        self.fade = QVariantAnimation(self)
        self.fade.setDuration(duration)
        self.fade.setStartValue(1.0)
        self.fade.setEndValue(0.0)
        self.fade.valueChanged.connect(self.update_frame)
        self.fade.finished.connect(self.deleteLater)
        self.show()
        self.fade.start()

    def update_frame(self, _):
        self.raise_()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setOpacity(self.fade.currentValue())
        p.drawPixmap(QPoint(), self.pix)
        p.end()
