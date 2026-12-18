"""State which lives across individual file renders in a preview window."""
import os

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer
from PySide6.QtWidgets import QApplication


class LivePreview(QObject):
    """Coalesce writes and reattach after editors replace the original inode."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.watcher = QFileSystemWatcher(self)
        self.timer = QTimer(self, singleShot=True, interval=220)
        self.timer.timeout.connect(self.reload)
        self.watcher.fileChanged.connect(self.changed)
        self.watcher.directoryChanged.connect(self.changed)

    def watch(self, paths=(), *, compare=False):
        self.timer.stop()
        self.compare = compare
        self.missing = [path for path in paths if not os.path.exists(path)]
        previous = self.watcher.files() + self.watcher.directories()
        if previous:
            self.watcher.removePaths(previous)
        if paths:
            self.watcher.addPaths(list({os.path.dirname(p) if p in self.missing else p for p in paths}))

    def changed(self, path):
        if path in {os.path.dirname(p) for p in self.missing} and not any(os.path.exists(p) for p in self.missing):
            return
        self.timer.start()

    def reload(self):
        w = self.window
        if not w.isVisible() or w._editor:
            return
        if QApplication.activePopupWidget() or QApplication.activeModalWidget():
            self.timer.start()
            return
        if w._folder_view:
            w._folder_select = w._folder_item_path(w._folder_view.currentItem())
        w.show_file(w.current_path, activate=False, compare=self.compare)


def remember(history, path):
    if path in history:
        history.remove(path)
    history.insert(0, path)
    del history[20:]


def history_menu(menu, window):
    recent = menu.addMenu("Recent Previews")
    for path in window._history:
        label = (os.path.basename(path) or path).replace("&", "&&")
        action = recent.addAction(label, lambda checked=False, p=path: window.show_files([p]))
        action.setToolTip(path)
        action.setEnabled(os.path.exists(path))
    recent.setToolTipsVisible(True)
    recent.addSeparator()
    recent.addAction("Clear History", window._history.clear)
