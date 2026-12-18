"""One-shot clipboard previews for the resident tray action."""
import os
from pathlib import Path
import tempfile
import weakref

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication


def _klipper_text():
    # A Wayland tray activation need not grant keyboard focus. Ask for the
    # current text only, never the clipboard history or a previous item.
    try:
        from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage
    except ImportError:
        return ''
    request = QDBusMessage.createMethodCall('org.kde.klipper', '/klipper',
                                            'org.kde.klipper.klipper', 'getClipboardContents')
    request.setAutoStartService(False)
    reply = QDBusConnection.sessionBus().call(request, QDBus.Block, 300)
    args = reply.arguments()
    if reply.type() == QDBusMessage.ReplyMessage and args and isinstance(args[0], str):
        return args[0]
    return ''


class Snapshot:
    """Share a private worker input until the last preview releases it."""

    def __init__(self, image, text):
        runtime = QStandardPaths.writableLocation(QStandardPaths.RuntimeLocation)
        folder = Path(tempfile.mkdtemp(prefix='quickview-', dir=runtime or None))
        path = folder / ('Clipboard.png' if image is not None else 'Clipboard.txt')
        self.path = str(path)
        self.cleanup = weakref.finalize(self, self._remove, path)
        if image is not None:
            if not image.save(self.path, 'PNG'):
                raise OSError('Could not save the clipboard image for preview.')
        else:
            path.write_text(text, encoding='utf-8')

    @staticmethod
    def _remove(path):
        try:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
        except OSError:
            pass  # Never remove exports saved alongside the snapshot.


def preview_clipboard(viewer):
    if viewer._editor:
        return
    if previous := getattr(viewer, 'clipboard_window', None):
        previous.dismiss()
        if previous.isVisible():
            return
    data = QApplication.clipboard().mimeData()
    if data and data.hasUrls():
        local = (url.toLocalFile() for url in data.urls() if url.isLocalFile() and not url.host())
        paths = [path for path in local if os.path.isabs(path)
                 and (os.path.isfile(path) or os.path.isdir(path))]
        if paths:
            viewer.show_files(paths)
            return
    image = data.imageData() if data and data.hasImage() else None
    if not isinstance(image, (QImage, QPixmap)) or image.isNull():
        image = None
    text = data.text() if data and data.hasText() and image is None else ''
    if (not data or not data.formats()) and QApplication.platformName().startswith('wayland'):
        text = _klipper_text()
    window = viewer.clipboard_window = viewer._child_window()
    window.setWindowTitle('Clipboard — Quick View')
    message = 'Nothing to preview. Copy a file, image or text.'
    if image is not None or text:
        try:
            window._snapshot = Snapshot(image, text)
        except (OSError, UnicodeError) as exc:
            message = f'Cannot preview clipboard: {exc}'
        else:
            window.show_files([window._snapshot.path])
            return
    window.set_title('Clipboard')
    window.titlebar.open_btn.hide()
    window.titlebar.menu_btn.hide()
    window.show_message(message)
    window.fit_overlay()
    window.show()
    window.raise_()
    window.activateWindow()
