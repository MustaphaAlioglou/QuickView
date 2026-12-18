"""Opt-in editing of a complete local text file, independent of the preview buffer."""
import codecs
import json
import os
from pathlib import Path
import stat

from PySide6.QtCore import QIODevice, QSaveFile, QStorageInfo, Qt, QTimer, Signal
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut, QSyntaxHighlighter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)


_SYSTEM_FILESYSTEMS = {b"proc", b"sysfs", b"cgroup", b"cgroup2", b"devtmpfs"}
_CHANGED = "The file changed on disk. Use Save As to keep your edits in a new file."


class DraftHighlighter(QSyntaxHighlighter):
    """Paint worker colours on the layout, outside the draft's undo history."""

    def __init__(self, edit, window, request):
        super().__init__(edit)
        self.window = window
        self.request = request
        self.blocks = {}
        self.timer = QTimer(self, singleShot=True, interval=275)
        self.timer.timeout.connect(self.refresh)
        self.setDocument(edit.document())
        edit.document().contentsChange.connect(self.changed)
        self.refresh()

    def stop(self):
        self.document().contentsChange.disconnect(self.changed)
        self.timer.stop()
        self.window.render_request.cancel()

    def changed(self, pos, removed, added):
        if removed or added:
            self.window.render_request.cancel()
            self.timer.start()

    def refresh(self):
        from qv.rendering.renderers import HIGHLIGHT_MAX_BYTES
        doc = self.document()
        if doc.characterCount() - 1 > HIGHLIGHT_MAX_BYTES:
            self.clear_colours()
            return
        data = doc.toRawText().replace("\u2029", "\n").encode()
        # The sandbox opens its own read-only descriptor before start returns.
        try:
            with os.fdopen(os.memfd_create("quickview-draft"), "wb") as draft:
                draft.write(data)
                draft.flush()
                self.window.render_request.start(f"/proc/self/fd/{draft.fileno()}",
                                                 dict(self.request, limit=len(data)),
                                                 self.frame, self.done)
        except OSError:
            self.clear_colours()

    def clear_colours(self):
        if isinstance(self.request.get("shiki_theme"), dict):
            self.parent().setStyleSheet("")
        if self.blocks:
            self.blocks.clear()
            self.rehighlight()

    def done(self, ok, error):
        if not ok:
            self.clear_colours()

    def frame(self, payload):
        try:
            reply = json.loads(payload)
        except (ValueError, RecursionError):
            return
        if not isinstance(reply, dict) or reply.get("engine") == "pending":
            return
        if isinstance(self.request.get("shiki_theme"), dict):
            from qv.desktop.code_themes import editor_style
            style = editor_style(self.request["shiki_theme"]) if reply.get("engine") == "Shiki" else ""
            if self.parent().styleSheet() != style:
                self.parent().setStyleSheet(style)
        self.blocks.clear()
        doc = self.document()
        last = 0
        for start, length, colour in self.window._span_formats(doc, reply.get("spans"), reply.get("styles")):
            if start < last:
                continue
            last = start + length
            block = doc.findBlock(start)
            while block.isValid() and block.position() < last:
                offset = block.position()
                left = max(0, start - offset)
                right = min(block.length() - 1, last - offset)
                if right > left:
                    self.blocks.setdefault(offset, []).append((left, right - left, colour))
                block = block.next()
        self.rehighlight()

    def highlightBlock(self, text):
        for start, length, colour in self.blocks.get(self.currentBlock().position(), ()):
            self.setFormat(start, length, colour)


def _read(path, limit):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Inline editing requires a regular file.")
    # QStorageInfo can block opening a FIFO. Probe the containing directory instead.
    if bytes(QStorageInfo(str(path.parent)).fileSystemType()) in _SYSTEM_FILESYSTEMS:
        raise ValueError("System interfaces cannot be edited inline.")
    with open(path, "rb", opener=lambda name, flags: os.open(
            name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Inline editing requires a regular file with no other links.")
        if info.st_uid != os.geteuid() or not info.st_mode & stat.S_IWUSR or not os.access(path, os.W_OK):
            raise ValueError("Use an external editor for files you do not own or cannot write.")
        if (info.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX)
                or "security.capability" in os.listxattr(source.fileno())):
            raise ValueError("Use an external editor for files with special permissions.")
        data = source.read(limit + 1)
        if len(data) > limit:
            raise ValueError("This file exceeds the text preview limit. Use an external editor.")
        if len(data) != info.st_size:
            raise ValueError("The file size changed or the contents are generated by the system.")
        return info.st_dev, info.st_ino, info.st_ctime_ns, data


def _keep_metadata(path, info, fd):
    # Atomic replacement creates a new inode. Keep the file's group, ACL and tags.
    if info.st_gid != os.fstat(fd).st_gid:
        os.fchown(fd, -1, info.st_gid)
    attrs = os.listxattr(path, follow_symlinks=False)
    acl = "system.posix_acl_access"
    # A directory default ACL can grant extra readers even when the mode matches.
    if acl not in attrs and acl in os.listxattr(fd):
        os.removexattr(fd, acl)
    for key in attrs:
        value = os.getxattr(path, key, follow_symlinks=False)
        if key.startswith("user.") or key == acl:
            os.setxattr(fd, key, value)
        elif value != os.getxattr(fd, key):
            raise ValueError("An inline save would change protected file attributes. Use an external editor.")
    os.fchmod(fd, stat.S_IMODE(info.st_mode))


class InlineEditor(QWidget):
    finished = Signal()
    feedback = Signal(str, str)

    def __init__(self, path, limit_bytes, parent=None, *, preview=None, temporary=False):
        super().__init__(parent)
        self.path = Path(path)
        self.temporary = temporary
        self.saved_path = None
        self.limit = limit_bytes
        self.original = _read(self.path, self.limit) if preview is None else None
        data = self.original[-1] if self.original else b''
        self.bom, self.encoding = b"", "utf-8"
        for bom, encoding in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                              (codecs.BOM_UTF16_BE, "utf-16-be")):
            if data.startswith(bom):
                self.bom, self.encoding = bom, encoding
                break
        try:
            text = data[len(self.bom):].decode(self.encoding)
        except UnicodeError as exc:
            raise ValueError("Use an external editor for this text encoding.") from exc
        self.newline = "\r\n" if "\r\n" in text else "\r" if "\r" in text else "\n"
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName("Edit Source")
        self.editor.setAccessibleDescription("Ctrl+Tab moves to Cancel. Ctrl+S saves. Ctrl+Shift+S saves a copy. Escape cancels.")
        self.editor.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.editor.setPlainText(text)
        if "\0" in text or "\u2029" in text or self._bytes() != data:
            raise ValueError("Use an external editor for binary data or mixed line endings.")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 0, 1, 4)
        layout.setSpacing(0)
        self.setStyleSheet("""
            QPlainTextEdit { border-top: 1px solid rgba(128,128,128,78); }
            #openBtn:!focus { border: 1px solid rgba(128,128,128,78); }
        """)
        bar = QHBoxLayout()
        bar.setContentsMargins(16, 8, 14, 8)
        bar.setSpacing(6)
        status = self._status = QLabel("Editing")
        self.editor.modificationChanged.connect(
            lambda changed: status.setText("Unsaved Changes" if changed else "Editing"))
        bar.addWidget(status, 1)
        encoding = self.encoding.upper()
        ending = {"\n": "LF", "\r": "CR", "\r\n": "CRLF"}[self.newline]
        bar.addWidget(QLabel(f"{encoding}  ·  {ending}"))
        bar.addSpacing(8)
        if preview is not None:
            button = QPushButton("Preview", objectName="openBtn")
            button.clicked.connect(preview)
            bar.addWidget(button)
        for label, key, action in (("Close" if preview is not None else "Cancel", Qt.Key_Escape, self.cancel),
                                   ("Save As…", "Ctrl+Shift+S", self.save_as),
                                   ("Save", QKeySequence.Save, self.save)):
            button = QPushButton(label)
            button.setObjectName("openBtn")
            button.setToolTip(f"{label} ({QKeySequence(key).toString()})")
            button.clicked.connect(action)
            bar.addWidget(button)
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
            if key == Qt.Key_Escape:
                focus = QShortcut(QKeySequence("Ctrl+Tab"), self.editor)
                focus.setContext(Qt.WidgetShortcut)
                focus.activated.connect(button.setFocus)
        layout.addLayout(bar)
        layout.addWidget(self.editor)
        self.setFocusProxy(self.editor)

    @property
    def dirty(self):
        return self.editor.document().isModified()

    def _bytes(self):
        # toPlainText() turns nonbreaking spaces into ordinary spaces.
        text = self.editor.document().toRawText().replace("\u2029", self.newline)
        return self.bom + text.encode(self.encoding)

    def _save(self, *, copy=False):
        copy = copy or self.temporary
        if not copy and not self.dirty:
            return True
        output = QSaveFile(str(self.path))
        try:
            data = self._bytes()
            if len(data) > self.limit:
                raise ValueError("The edited file exceeds the text preview limit. Shorten it or copy your changes.")
            if copy:
                from qv.preview.file_tools import choose_copy
                suggested = (Path.home() / self.path.name if self.temporary else
                             self.path.with_name(f"{self.path.stem} copy{self.path.suffix}"))
                self.saved_path = choose_copy(self, "Save As", suggested, data)
                if not self.saved_path:
                    return False
                self.editor.document().setModified(False)
                return True
            info = self.path.lstat()
            if (info.st_dev, info.st_ino, info.st_ctime_ns) != self.original[:3]:
                raise FileExistsError(_CHANGED)
            if not output.open(QIODevice.WriteOnly) or output.write(data) != len(data):
                raise OSError(output.errorString())
            _keep_metadata(self.path, info, output.handle())
            if _read(self.path, self.limit) != self.original:
                raise FileExistsError(_CHANGED)
            if not output.commit():
                raise OSError(output.errorString())
            self.saved_path = str(self.path)
        except (ValueError, OSError) as exc:
            if output.isOpen():
                output.cancelWriting()
            if isinstance(exc, ValueError):
                self.feedback.emit(f"Save failed — {exc}", "error")
            elif isinstance(exc, FileExistsError):
                self.feedback.emit(exc.strerror or str(exc), "followup")
            elif not copy and isinstance(exc, (FileNotFoundError, NotADirectoryError)):
                self.feedback.emit(_CHANGED, "followup")
            else:
                self.feedback.emit(f"Save failed — {exc.strerror or exc}", "failure")
            return False
        self.editor.document().setModified(False)
        return True

    def save(self):
        if self._save():
            self.finished.emit()

    def save_as(self):
        if self._save(copy=True):
            self.finished.emit()

    def confirm_close(self):
        if not self.dirty:
            return True
        choice = QMessageBox.question(
            self, "Unsaved Changes", "Save your changes before leaving the editor?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel)
        return choice == QMessageBox.Discard or (choice == QMessageBox.Save and self._save())

    def cancel(self):
        if self.confirm_close():
            self.finished.emit()

    def closeEvent(self, event):
        if not self.confirm_close():
            event.ignore()
