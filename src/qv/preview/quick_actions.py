"""Search the current preview's actions and review batch image exports."""

import os
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImageWriter
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from qv.preview import file_tools


class ActionSearch(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Quick Actions")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(430, 360)
        self.window_owner = window
        self.source = window.current_path
        self.shell = window._shell
        self.actions = {
            "Copy Path": lambda: window._copy_path(self.source),
            "Preview Details": window._show_preview_details,
            "Quick View Settings": window.open_settings,
        }
        for group in window._file_actions(self.source):
            self.actions.update(group)
        if self.shell:
            for mode in self.shell.available_modes:
                self.actions["View " + mode] = lambda m=mode: self.shell.activate_mode(
                    m
                )
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setObjectName("actionSearch")
        self.search.setPlaceholderText("Find an action or view")
        self.search.setAccessibleName("Find an Action")
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.results = QListWidget()
        self.results.setObjectName("actionResults")
        self.results.setAccessibleName("Available Actions")
        layout.addWidget(self.results)
        self.search.textChanged.connect(self.filter)
        self.search.returnPressed.connect(self.run_selected)
        self.results.itemActivated.connect(self.run_selected)
        self.filter("")

    def filter(self, text):
        words = text.casefold().split()
        self.results.clear()
        self.results.addItems(
            sorted(
                label
                for label in self.actions
                if all(word in label.casefold() for word in words)
            )
        )
        self.results.setCurrentRow(0)

    def eventFilter(self, obj, event):
        if (
            obj is self.search
            and event.type() == QEvent.KeyPress
            and event.key() in (Qt.Key_Up, Qt.Key_Down)
        ):
            step = 1 if event.key() == Qt.Key_Down else -1
            self.results.setCurrentRow(
                max(0, min(self.results.count() - 1, self.results.currentRow() + step))
            )
            return True
        return super().eventFilter(obj, event)

    def run_selected(self):
        item = self.results.currentItem()
        if not item:
            return
        action = self.actions[item.text()]
        self.accept()
        if (
            self.source == self.window_owner.current_path
            and self.window_owner._shell is self.shell
        ):
            action()


def plan_images(paths, directory, suffix):
    result = []
    seen = set()
    for path in paths:
        dest = directory / (path.stem + "." + suffix)
        state = "Ready"
        if path.is_symlink() or not path.is_file():
            state = "Unavailable"
        elif os.path.lexists(dest):
            state = "Already Exists"
        elif dest in seen:
            state = "Duplicate Name"
        else:
            seen.add(dest)
        result.append((path, dest, state))
    return result


def batch_images(window):
    from qv.app.window import SandboxJob

    paths = [Path(name) for name in window.selection]
    shell = window._shell
    dialog = QDialog(window)
    dialog.setWindowTitle("Preview Changes")
    dialog.resize(680, 430)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(18, 18, 18, 18)
    layout.setSpacing(12)
    form = QFormLayout()
    layout.addLayout(form)
    formats = QComboBox()
    available = {
        bytes(f).decode().upper() for f in QImageWriter.supportedImageFormats()
    }
    formats.addItems(
        [fmt for fmt in ("WEBP", "PNG", "JPEG", "TIFF", "BMP") if fmt in available]
    )
    form.addRow("Convert To", formats)
    width = QSpinBox()
    width.setRange(0, 16384)
    width.setSpecialValueText("Keep Dimensions")
    width.setSuffix(" px")
    form.addRow("Width", width)
    folder = QPushButton(str(paths[0].parent).replace("&", "&&"))
    form.addRow("Save To", folder)
    table = QTreeWidget()
    table.setHeaderLabels(["Original", "New Copy", "Status"])
    table.setRootIsDecorated(False)
    table.setAccessibleName("Planned Copies")
    table.setColumnWidth(0, 210)
    table.setColumnWidth(1, 210)
    layout.addWidget(table)
    notice = QLabel()
    layout.addWidget(notice)
    buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
    apply = buttons.addButton("Save Copies", QDialogButtonBox.AcceptRole)
    apply.setObjectName("saveCopies")
    layout.addWidget(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    directory = paths[0].parent
    ready = []

    def update():
        table.clear()
        ready.clear()
        for src, dest, state in plan_images(
            paths, directory, formats.currentText().lower()
        ):
            item = QTreeWidgetItem(table, [src.name, dest.name, state])
            item.setToolTip(0, str(src).replace("<", "&lt;"))
            if state == "Ready":
                ready.append((src, dest))
        notice.setText(
            f"{len(ready)} to save · {len(paths) - len(ready)} skipped · Originals stay unchanged"
        )
        apply.setEnabled(bool(ready) and bool(formats.currentText()))

    def choose():
        nonlocal directory
        name = QFileDialog.getExistingDirectory(
            dialog, "Save Copies To", str(directory)
        )
        if name:
            directory = Path(name)
            folder.setText(name.replace("&", "&&"))
            update()

    folder.clicked.connect(choose)
    formats.currentTextChanged.connect(update)
    update()
    confirmed = dialog.exec()
    job = {"op": "image_export", "action": "Convert", "format": formats.currentText()}
    if width.value():
        job["width"] = width.value()
    dialog.deleteLater()
    if not confirmed or window._shell is not shell:
        return
    if window._action_job:
        window._action_job.cancel()
    queue = iter(ready)
    saved = 0

    def advance():
        pair = next(queue, None)
        if not pair:
            window.notify(
                f"{saved} saved · {len(paths) - saved} skipped or failed",
                "followup" if saved < len(ready) else "info",
            )
            return
        src, dest = pair
        data = bytearray()

        def done(ok, error):
            nonlocal saved
            if window._action_job is not task or window._shell is not shell:
                return
            window._action_job = None
            if ok and data:
                try:
                    file_tools.publish_copy(dest, data)
                    saved += 1
                except OSError:
                    pass
            advance()

        window.notify(f"Converting {src.name}…", "info")
        task = window._action_job = SandboxJob(
            window.pool, str(src), job, data.extend, done, window
        )

    advance()
