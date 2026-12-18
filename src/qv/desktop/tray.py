"""Resident controls and Plasma task visibility for Quick View windows."""
import configparser
from functools import lru_cache
import os

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QActionGroup, QColor, QIcon, QPainter, QPixmap, QPolygon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from qv.desktop import config, theme

SETTINGS_PREFIX = 'org.quickview.Settings'


def announce_settings(window):
    # Settings runs separately. The bus drops its name even on an abnormal exit.
    try:
        from PySide6.QtDBus import QDBusConnection
    except ImportError:
        return
    QDBusConnection.sessionBus().registerService(SETTINGS_PREFIX + f'.p{os.getpid()}')
    if window.values['show_in'] == 'tray':
        QTimer.singleShot(80, window, lambda: set_skip_taskbar(True))


@lru_cache(maxsize=8)
def owl(ink, active):
    # Papirus panel glyphs use the theme foreground at full and 35% opacity.
    body, fold = QColor(ink), QColor(ink)
    fold.setAlphaF(0.35)
    eye = QColor(theme.AMBER) if active else fold
    icon = QIcon()
    for scale in (1, 2):
        pixmap = QPixmap(22 * scale, 22 * scale)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.scale(scale, scale)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)

        def facet(colour, *points):
            painter.setBrush(colour)
            painter.drawPolygon(QPolygon([QPoint(x, y) for x, y in points]))

        facet(body, (3, 6), (6, 3), (11, 7), (16, 3), (19, 6), (19, 14), (17, 13),
              (18, 17), (14, 16), (11, 19), (8, 16), (4, 17), (5, 13), (3, 14))
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        for _ in range(2):
            facet(eye, (4, 7), (10, 11), (7, 14), (4, 12))
            painter.translate(22, 0)
            painter.scale(-1, 1)
        facet(fold, (9, 14), (11, 12), (13, 14), (11, 17))
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def set_skip_taskbar(skip):
    # Qt.Tool doesn't set skipTaskbar on Plasma Wayland. Like Dolphin follow,
    # use a one-shot KWin script scoped to our own process, never a saved rule.
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusMessage
    except ImportError:
        return False
    bus = QDBusConnection.sessionBus()

    def call(path, interface, method, *args):
        msg = QDBusMessage.createMethodCall('org.kde.KWin', path, 'org.kde.kwin.' + interface, method)
        msg.setArguments(list(args))
        msg.setAutoStartService(False)
        return bus.call(msg, timeout=500)

    try:
        with os.fdopen(os.memfd_create('quickview-dock'), 'w') as script:
            script.write(f'for (const w of workspace.windowList()) if (w.pid === {os.getpid()} '
                         f'&& (w.normalWindow || w.dialog)) w.skipTaskbar = {str(skip).lower()};')
            script.flush()
            reply = call('/Scripting', 'Scripting', 'loadScript', f'/proc/{os.getpid()}/fd/{script.fileno()}')
            if reply.type() != QDBusMessage.ReplyMessage or reply.arguments()[0] < 0:
                return False
            path = f'/Scripting/Script{reply.arguments()[0]}'
            try:
                return call(path, 'Script', 'run').type() == QDBusMessage.ReplyMessage
            finally:
                call(path, 'Script', 'stop')
    except OSError:
        return False


class Tray(QSystemTrayIcon):
    def __init__(self, viewer, mode):
        super().__init__(viewer)
        self.viewer = viewer
        self.setToolTip('Quick View')
        menu = QMenu(viewer)
        menu.addAction('Preview Clipboard', self.preview_clipboard)
        menu.addAction('Scratchpad', viewer.open_scratchpad)
        menu.addSeparator()
        visibility = menu.addMenu('Show In')
        visibility.setEnabled('QUICKVIEW_SHOW_IN' not in os.environ)
        self.choices = QActionGroup(visibility)
        for title, value in theme.SHOW_IN:
            action = visibility.addAction(title)
            action.setData(value)
            action.setCheckable(True)
            self.choices.addAction(action)
        self.choices.triggered.connect(self.save_mode)
        menu.addAction('Quick View Settings', viewer.open_settings)
        menu.addSeparator()
        menu.addAction('Quit Quick View', viewer._quit)
        self.setContextMenu(menu)
        self.activated.connect(self.activate)
        self.mode = None
        self.dock_timer = QTimer(self, singleShot=True, interval=80)
        self.dock_timer.timeout.connect(self.update_dock)
        self.settings_open = False
        self.watch_settings()
        self.watch(viewer)
        self.apply_mode(mode)

    def watch_settings(self):
        try:
            from PySide6.QtDBus import QDBusConnection, QDBusServiceWatcher
        except ImportError:
            return
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            return
        def changed():
            names = bus.interface().registeredServiceNames().value() or []
            self.settings_open = any(name.startswith(SETTINGS_PREFIX) for name in names)
            self.refresh()
        self.settings_watcher = QDBusServiceWatcher(SETTINGS_PREFIX + '*', bus,
                                                   QDBusServiceWatcher.WatchForOwnerChange, self)
        self.settings_watcher.serviceOwnerChanged.connect(changed)
        changed()

    def activate(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.viewer.open_settings()

    def preview_clipboard(self):
        from qv.app.clipboard import preview_clipboard
        preview_clipboard(self.viewer)

    def save_mode(self, action):
        try:
            config.save({'show_in': action.data()}, config.CONFIG_FILE)
        except (OSError, ValueError, configparser.Error) as exc:
            self.apply_mode(self.mode)
            self.showMessage('Quick View', f'Could not save dock preference: {exc}')
            return
        self.apply_mode(action.data())

    def apply_mode(self, mode):
        previous, self.mode = self.mode, mode
        for action in self.choices.actions():
            action.setChecked(action.data() == mode)
        self.setVisible(mode != 'dock')
        if previous != mode and 'tray' in (previous, mode) and self.active():
            self.dock_timer.start()

    def active(self):
        v = self.viewer
        return any(w.isVisible() for w in (v, *v._windows))

    def refresh(self):
        self.setIcon(owl(QApplication.palette().windowText().color().name(), self.settings_open or self.active()))

    def update_dock(self):
        if self.active() and QApplication.platformName() != 'offscreen' and not set_skip_taskbar(self.mode == 'tray'):
            self.showMessage('Quick View', 'Cannot change dock visibility. Tray Only requires KWin scripting.')

    def watch(self, window):
        window.installEventFilter(self)
        self.refresh()
        if window.isVisible() and self.mode == 'tray':
            self.dock_timer.start()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Show, QEvent.Hide, QEvent.ApplicationPaletteChange):
            self.refresh()
            if event.type() == QEvent.Show and self.mode == 'tray':
                self.dock_timer.start()
        return False
