"""Inline editing with a persistent, automatically saved draft."""
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QPushButton

from qv.desktop.integrations import data_home
from qv.preview.inline_edit import InlineEditor


def _write(path: Path, data: bytes) -> None:
    # The sibling temp file is private (0600) even before atomic replacement.
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(data)
            output.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def draft_path():
    return data_home() / 'quickview/scratchpad.txt'


def read_draft():
    text = draft_path().read_text(encoding='utf-8')
    if '\0' in text:
        raise ValueError('The draft contains binary data.')
    return text


def save_draft(data):
    path = draft_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write(path, data)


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
            self.editor.setPlainText(read_draft())
            self._status.setText('Draft saved')
        except FileNotFoundError:
            self._status.setText('Draft saves automatically')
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
        name, _ = QFileDialog.getSaveFileName(
            self, 'Save a copy', str(Path.home() / 'Scratchpad.txt'), 'Text files (*.txt);;All files (*)')
        if not name:
            return
        path = Path(name)
        try:
            _write(path, self._bytes())
        except (OSError, UnicodeError) as exc:
            self._status.setText(f'Copy not saved: {exc}')
            return
        self._status.setText(f'Copy saved to {path.name}')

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
            save_draft(self._bytes())
        except (OSError, UnicodeError) as exc:
            self._status.setText(f'Draft not saved. Ctrl+S to retry. {exc}')
            return False
        self._dirty = False
        self.editor.document().setModified(False)
        self._status.setText('Draft saved')
        return True

    save = confirm_close = flush
