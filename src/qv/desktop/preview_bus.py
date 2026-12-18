"""Native Space requests from GNOME Files and Nemo on the session bus."""
import logging
from operator import attrgetter
from urllib.parse import urlsplit

from PySide6.QtCore import ClassInfo, QObject, Property, QEvent, Slot

from qv.ipc import protocol as ipc
from qv.desktop import integrations


class Preview(QObject):
    def __init__(self, viewer):
        super().__init__(viewer)
        self.viewer = viewer
        self.registered = {}
        viewer.installEventFilter(self)

    @property
    def Visible(self):
        return self.viewer.isVisible()

    def ShowFile(self, uri, handle, toggle, token=""):
        try:
            url = urlsplit(uri)
        except ValueError:
            return
        if (not uri.startswith("file://") or url.netloc not in ("", "localhost")
                or not url.path.startswith("/")):
            return
        path = ipc.normalize_arg(uri)
        if "\0" in path:
            return
        if toggle and self.Visible and self.viewer.current_path == path:
            self.Close()
        else:
            self.viewer.show_files([path])

    def Close(self):
        if self.Visible:
            self.viewer.dismiss()

    def configure(self, managers):
        from PySide6.QtDBus import QDBusConnection
        bus = QDBusConnection.sessionBus()
        flags = QDBusConnection.RegisterOption
        for manager, name in integrations.PREVIEWERS.items():
            path = "/" + name.replace(".", "/")
            enabled = manager in managers and not integrations.provider(manager)
            if not enabled and name in self.registered:
                bus.unregisterService(name)
                bus.unregisterObject(path)
                self.registered.pop(name)[2].deleteLater()
            if enabled and name not in self.registered:
                interface = name + "2" if manager == "Nautilus" else name
                adapter = (Nautilus if manager == "Nautilus" else Nemo)(self)
                if bus.registerObject(path, adapter,
                                      flags.ExportAllSlots | flags.ExportAllProperties):
                    if bus.registerService(name):
                        self.registered[name] = (path, interface, adapter)
                        continue
                    bus.unregisterObject(path)
                adapter.deleteLater()
                logging.warning("Could not claim %s for QuickView", name)

    def eventFilter(self, obj, event):
        nautilus = self.registered.get(integrations.PREVIEWERS["Nautilus"])
        if nautilus and event.type() in (QEvent.Show, QEvent.Hide):
            from PySide6.QtCore import QMetaType
            from PySide6.QtDBus import QDBusArgument, QDBusConnection, QDBusMessage
            path, interface, _ = nautilus
            signal = QDBusMessage.createSignal(path, "org.freedesktop.DBus.Properties",
                                               "PropertiesChanged")
            # PropertiesChanged requires a string array. An empty Python list gives av.
            invalidated = QDBusArgument()
            invalidated.beginArray(QMetaType.Type.QString.value)
            invalidated.endArray()
            signal.setArguments([interface, {"Visible": event.type() == QEvent.Show}, invalidated])
            QDBusConnection.sessionBus().send(signal)
        return False


@ClassInfo(**{"D-Bus Interface": "org.gnome.NautilusPreviewer2"})
class Nautilus(QObject):
    @property
    def visible(self):
        return self.parent().Visible

    # A Python function held directly by Qt Property keeps the module alive at shutdown.
    Visible = Property(bool, attrgetter("visible"))

    @Slot(str, str, bool, str)
    def ShowFile(self, uri, handle, toggle, token):
        self.parent().ShowFile(uri, handle, toggle, token)

    @Slot()
    def Close(self):
        self.parent().Close()


@ClassInfo(**{"D-Bus Interface": "org.nemo.Preview"})
class Nemo(QObject):
    @Slot(str, int, bool)
    def ShowFile(self, uri, handle, toggle):
        self.parent().ShowFile(uri, handle, toggle)

    @Slot()
    def Close(self):
        self.parent().Close()
