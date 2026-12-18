"""Shared QApplication and controllable replacement for SandboxJob."""
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])


class Job:
    def __init__(self, pool, path, request, frame, done, owner):
        self.request, self.frame, self.done = request, frame, done

    def cancel(self):
        pass
