"""Inline editing with a persistent, automatically saved draft."""
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QPushButton

from qv.desktop.integrations import data_home
from qv.preview.inline_edit import InlineEditor


CONFLICT = 'Draft changed elsewhere. Copy your edits before reloading.'


def _read(path: Path) -> bytes | None:
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError('The draft is not a regular file.')
            return source.read()
    except FileNotFoundError:
        return None


def _write(path: Path, data: bytes, expected: bytes | None) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The sibling temp file is private (0600) even before atomic replacement.
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(data)
            output.close()
            if expected is None:
                try:
                    os.link(temp, path)
                except FileExistsError as exc:
                    raise ValueError(CONFLICT) from exc
                return
            if _read(path) != expected:
                raise ValueError(CONFLICT)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def draft_path():
    return data_home() / 'quickview/scratchpad.txt'


def _text(data):
    text = (data or b'').decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
    if '\0' in text:
        raise ValueError('The draft contains binary data.')
    return text


def _snapshot(pad):
    if pad is None:
        baseline = _read(draft_path())
        return _text(baseline), baseline
    if pad.editor.isReadOnly():
        raise ValueError('Cannot read scratchpad')
    return pad._bytes().decode('utf-8'), pad._baseline


def read_draft(pad=None):
    return _snapshot(pad)[0]


def save_draft(previous, text, pad=None):
    current, baseline = _snapshot(pad)
    if current != previous and current != text:
        raise ValueError(CONFLICT)
    data = text.encode('utf-8')
    _write(pad.path if pad else draft_path(), data, baseline)
    if pad:
        # Don't discard pending editor changes until the panel write succeeds.
        if current != text:
            pad.editor.setPlainText(text)
        pad._saved(data)


class Scratchpad(InlineEditor):
    def __init__(self):
        path = draft_path()
        super().__init__(path, None, preview=self.preview)
        self.editor.setAccessibleName('Scratchpad')
        self.editor.setAccessibleDescription('Autosaves. Ctrl+Shift+S saves a copy. Escape closes.')
        self._status.setTextFormat(Qt.PlainText)
        self._status.setWordWrap(True)
        self._timer = QTimer(self, singleShot=True, interval=450)
        self._timer.timeout.connect(self.flush)
        self._dirty = False
        try:
            self._baseline = _read(path)
            self.editor.setPlainText(_text(self._baseline))
            self._status.setText('Draft saves automatically' if self._baseline is None else 'Draft saved')
        except (OSError, ValueError) as error:
            self.editor.setReadOnly(True)
            for button in self.findChildren(QPushButton):
                button.setEnabled(button.text() == 'Close')
            self._status.setText(f'Cannot read draft. Editing disabled: {error}')
            return
        self.editor.document().contentsChange.connect(self._changed)

    def preview(self):
        if not self.path.exists():
            self._dirty = True
        if self.flush():
            self.finished.emit()

    def cancel(self):
        self.window().close()

    def save_as(self):
        if self.editor.isReadOnly():
            return
        from qv.preview.file_tools import choose_copy

        try:
            path = choose_copy(self, 'Save As', Path.home() / 'Scratchpad.txt', self._bytes())
        except (OSError, UnicodeError) as exc:
            self._status.setText(f'Copy not saved: {exc}')
            return
        if path:
            self._status.setText(f'Copy saved to {Path(path).name}')

    def _changed(self, position, removed, added):
        if not (removed or added):
            return
        self._dirty = True
        self._status.setText('Unsaved changes')
        self._timer.start()

    def flush(self) -> bool:
        if not self._dirty:
            return True
        self._timer.stop()
        try:
            data = self._bytes()
            _write(self.path, data, self._baseline)
        except (OSError, ValueError) as exc:
            self._status.setText(f'Draft not saved. Ctrl+S to retry. {exc}')
            return False
        self._saved(data)
        return True

    def _saved(self, data):
        self._timer.stop()
        self._baseline = data
        self._dirty = False
        self.editor.document().setModified(False)
        self._status.setText('Draft saved')

    save = confirm_close = flush
