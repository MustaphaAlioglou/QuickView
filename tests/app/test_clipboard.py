"""One-shot clipboard previews, using only synthetic clipboard data."""
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QMimeData, Qt, QUrl
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QPlainTextEdit

from qv.app.clipboard import preview_clipboard
from qv.app.window import QuickView
from qv.preview import views

_app = QApplication.instance() or QApplication([])


class ClipboardPreview(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.viewer = QuickView()
        self.addCleanup(self.viewer.deleteLater)
        self.addCleanup(self.viewer.pool.shutdown)
        self.viewer.show_files = Mock()
        self.data = QMimeData()
        self.clipboard = self.stack.enter_context(patch.object(QApplication, 'clipboard'))
        self.clipboard.return_value.mimeData.return_value = self.data
        self.stack.enter_context(patch.object(QApplication, 'platformName', return_value='offscreen'))

    def tearDown(self):
        window = getattr(self.viewer, 'clipboard_window', None)
        if window:
            window.close()

    def rendered(self):
        window = self.viewer.clipboard_window
        for _ in range(250):
            if window._shell:
                return window
            QTest.qWait(20)
        self.fail('Clipboard preview did not render')

    def test_only_existing_local_files_are_forwarded_in_copy_order(self):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        first, second = root / 'two words.txt', root / 'a.txt'
        first.touch()
        second.touch()
        os.mkfifo(root / 'pipe')
        self.data.setUrls([QUrl.fromLocalFile(str(first)), QUrl('https://example.org/a'),
                           QUrl.fromLocalFile(str(root / 'pipe')),
                           QUrl('file://remote/share/a'), QUrl.fromLocalFile(str(root / 'missing')),
                           QUrl.fromLocalFile(str(second))])
        self.data.setText('alternate text')
        preview_clipboard(self.viewer)
        self.viewer.show_files.assert_called_once_with([str(first), str(second)])
        self.assertIsNone(getattr(self.viewer, 'clipboard_window', None))

    def test_editor_blocks_even_a_clipboard_read(self):
        self.viewer._editor = object()
        preview_clipboard(self.viewer)
        self.clipboard.assert_not_called()
        self.viewer.show_files.assert_not_called()

    def test_literal_text_uses_full_preview_and_inline_save_exports_a_copy(self):
        text = '  <img src="https://example.org/image">\nMore text  '
        self.data.setHtml('<b>not this</b>')
        self.data.setText(text)
        preview_clipboard(self.viewer)
        window = self.rendered()
        self.assertTrue(window.isWindow() and window.isVisible())
        self.assertIn('Quick View', window.windowTitle())
        self.assertIsInstance(window, QuickView)
        field = window.findChild(views.CodeView)
        self.assertTrue(field.isReadOnly())
        self.assertEqual(field.toPlainText(), text)
        snapshot = Path(window.current_path)
        actions = dict(item for group in window._file_actions(window.current_path) for item in group)
        actions['Edit Inline']()
        window._editor.editor.insertPlainText('edited ')
        target = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / 'saved.txt'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            window._editor.save()
        self.assertEqual(target.read_text(), 'edited ' + text)
        self.assertEqual(self.data.text(), text)
        window.dismiss()
        self.assertIsNone(self.viewer.clipboard_window)
        self.assertFalse(snapshot.exists())

    def test_copy_file_still_works_after_closing_the_preview(self):
        self.data.setText('copy this')
        preview_clipboard(self.viewer)
        window = self.rendered()
        window._copy_file(window.current_path)
        copied = self.clipboard.return_value.setMimeData.call_args.args[0]
        window.dismiss()
        self.assertEqual(Path(copied.urls()[0].toLocalFile()).read_text(), 'copy this')

    def test_closing_last_preview_keeps_other_files_in_snapshot_directory(self):
        self.data.setText('temporary')
        preview_clipboard(self.viewer)
        window = self.rendered()
        path = Path(window.current_path)
        copy = path.with_name('export.txt')
        copy.write_text('keep me')
        second = window.new_window()
        window.dismiss()
        self.assertTrue(path.exists())
        second.dismiss()
        self.assertFalse(path.exists())
        self.assertEqual(copy.read_text(), 'keep me')

    def test_image_takes_priority_over_caption_then_unsupported_replaces_it(self):
        image = QImage(1200, 600, QImage.Format_RGB32)
        image.fill(Qt.red)
        self.data.setImageData(image)
        self.data.setText('caption')
        preview_clipboard(self.viewer)
        window = self.rendered()
        self.assertIsInstance(window, QuickView)
        self.assertIsInstance(window._shell.body(), views.ImageView)
        self.assertIn('Histogram', window._shell.available_modes)
        snapshot = Path(window.current_path)
        self.assertEqual(QImage(str(snapshot)).size(), image.size())
        self.data.clear()
        self.data.setHtml('<img src="file:///private">')
        preview_clipboard(self.viewer)
        self.assertFalse(window.isVisible())
        self.assertFalse(snapshot.exists())
        self.assertTrue(any('Nothing to preview' in item.text()
                            for item in self.viewer.clipboard_window.findChildren(QLabel)))
        self.viewer.show_files.assert_not_called()

    @patch('PySide6.QtDBus.QDBusConnection.sessionBus')
    def test_unfocused_wayland_uses_only_klippers_current_contents(self, session_bus):
        QApplication.platformName.return_value = 'wayland'
        self.clipboard.return_value.mimeData.return_value = None
        call = session_bus.return_value.call
        call.side_effect = lambda message, *args: message.createReply('  From Klipper  ')
        preview_clipboard(self.viewer)
        field = self.rendered().findChild(QPlainTextEdit)
        self.assertEqual(field.toPlainText(), '  From Klipper  ')
        call.assert_called_once()
        message = call.call_args.args[0]
        self.assertEqual((message.service(), message.path(), message.interface(), message.member()),
                         ('org.kde.klipper', '/klipper', 'org.kde.klipper.klipper', 'getClipboardContents'))

    @patch('PySide6.QtDBus.QDBusConnection.sessionBus')
    def test_unavailable_klipper_does_not_display_dbus_errors(self, session_bus):
        from PySide6.QtDBus import QDBusMessage
        QApplication.platformName.return_value = 'wayland'
        session_bus.return_value.call.return_value = QDBusMessage.createError('org.test.Error', 'Unavailable')
        preview_clipboard(self.viewer)
        self.assertTrue(any('Nothing to preview' in item.text()
                            for item in self.viewer.clipboard_window.findChildren(QLabel)))
