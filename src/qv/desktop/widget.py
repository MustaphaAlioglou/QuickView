"""Session bus interface for the optional Plasma scratchpad."""
from PySide6.QtCore import ClassInfo, QObject, Slot

from qv.app.scratchpad import read_draft, save_draft

SERVICE = 'org.quickview.Panel'


@ClassInfo(**{'D-Bus Interface': SERVICE})
class Panel(QObject):
    def __init__(self, viewer):
        super().__init__(viewer)
        self.viewer = viewer

    def _editor(self):
        window = getattr(self.viewer, 'scratchpad', None)
        return window._editor if window else None

    def readDraft(self):
        return read_draft(self._editor())

    @Slot(result='QStringList')
    def load(self):
        try:
            return ['', self.readDraft()]
        except (OSError, ValueError) as exc:
            return [str(exc), '']

    @Slot(str, str, result=str)
    def writeDraft(self, previous, text):
        try:
            save_draft(previous, text, self._editor())
        except (OSError, ValueError) as exc:
            return str(exc)
        return ''

    @Slot()
    def openScratchpad(self):
        self.viewer.open_scratchpad()

    @Slot()
    def previewClipboard(self):
        self.viewer.tray.preview_clipboard()

    @Slot()
    def settings(self):
        self.viewer.open_settings()


def register(viewer):
    try:
        from PySide6.QtDBus import QDBusConnection
    except ImportError:
        return
    bus = QDBusConnection.sessionBus()
    if bus.isConnected() and bus.registerService(SERVICE):
        bus.registerObject('/Panel', Panel(viewer), QDBusConnection.ExportAllSlots)
