"""Scratchpad persistence and window controls in an isolated home."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QPushButton

from qv.app.scratchpad import Scratchpad
from qv.app.window import QuickView
from qv.preview.inline_edit import InlineEditor

_app = QApplication.instance() or QApplication([])


class ScratchpadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = directory.name
        environment = patch.dict(os.environ, HOME=home, XDG_DATA_HOME=home + '/data')
        environment.start()
        self.addCleanup(environment.stop)
        self.draft = Path(home) / 'data/quickview/scratchpad.txt'

    def pad(self):
        pad = Scratchpad()
        self.addCleanup(pad.deleteLater)
        return pad

    def test_scratchpad_switches_between_inline_editor_and_full_preview(self):
        viewer = QuickView()
        self.addCleanup(viewer.deleteLater)
        self.addCleanup(viewer.pool.shutdown)
        viewer.open_scratchpad()
        window = viewer.scratchpad
        self.addCleanup(window.close)
        self.assertIsInstance(window, QuickView)
        self.assertIsInstance(window._editor, InlineEditor)
        self.assertIn('#feb802', window.panel.styleSheet().lower())
        QTest.qWait(1000)
        self.assertFalse(self.draft.exists(), 'Highlighting an untouched note must not create a draft')
        window._editor.editor.insertPlainText('preview this note')
        next(b for b in window._editor.findChildren(QPushButton) if b.text() == 'Preview').click()
        self.assertIsNone(window._editor)
        self.assertEqual(self.draft.read_text(), 'preview this note')
        self.assertEqual(window.current_kind, 'text')
        actions = dict(item for group in window._file_actions(window.current_path) for item in group)
        actions['Edit Inline']()
        self.assertIsInstance(window._editor, Scratchpad)
        self.assertEqual(window._editor.editor.toPlainText(), 'preview this note')
        window._editor.editor.insertPlainText('changed ')
        window.close()
        self.assertEqual(self.draft.read_text(), 'changed preview this note')

    def panel(self):
        from qv.desktop.widget import Panel

        viewer = QuickView()
        self.addCleanup(viewer.deleteLater)
        self.addCleanup(viewer.pool.shutdown)
        return Panel(viewer)

    def test_panel_without_editor_rejects_changed_disk_and_accepts_repeated_save(self):
        panel = self.panel()
        self.assertEqual(panel.writeDraft('', 'first'), '')
        self.draft.write_text('external')
        self.assertIn('changed', panel.writeDraft('first', 'second'))
        self.assertEqual(self.draft.read_text(), 'external')
        self.assertEqual(panel.writeDraft('first', 'external'), '')

    def test_first_save_cannot_overwrite_another_writer_at_publication(self):
        pad = self.pad()
        pad.editor.setPlainText('pending')

        def race(publish):
            def collide(source, target):
                self.draft.write_text('external')
                publish(source, target)
            return collide

        with patch.object(os, 'replace', race(os.replace)), patch.object(os, 'link', race(os.link)):
            self.assertFalse(pad.flush())
        self.assertEqual(self.draft.read_text(), 'external')
        self.assertEqual(pad.editor.toPlainText(), 'pending')

    def test_first_save_does_not_replace_a_new_dangling_link(self):
        pad = self.pad()
        pad.editor.setPlainText('pending')
        self.draft.parent.mkdir(parents=True)
        self.draft.symlink_to('missing')
        self.assertFalse(pad.flush())
        self.assertTrue(self.draft.is_symlink())
        self.draft.unlink()
        self.assertTrue(pad.flush())
        self.assertEqual(self.draft.read_text(), 'pending')

    def test_panel_rejects_stale_disk_even_when_editor_matches_and_retries_after_restore(self):
        panel = self.panel()
        self.assertEqual(panel.writeDraft('', 'original'), '')
        panel.openScratchpad()
        self.addCleanup(panel.viewer.scratchpad.close)
        editor = panel.viewer.scratchpad._editor.editor
        editor.setPlainText('pending')
        self.assertEqual(panel.load(), ['', 'pending'])
        self.draft.write_text('external')
        self.assertIn('changed', panel.writeDraft('pending', 'panel'))
        self.assertEqual(self.draft.read_text(), 'external')
        self.assertEqual(editor.toPlainText(), 'pending')
        self.draft.write_text('original')
        self.assertEqual(panel.writeDraft('pending', 'panel'), '')
        editor.setPlainText('next')
        panel.viewer.scratchpad.close()
        self.assertIsNone(panel.viewer.scratchpad)
        self.assertEqual(self.draft.read_text(), 'next')

    def test_panel_and_window_share_the_draft_without_overwriting_newer_edits(self):
        panel = self.panel()
        viewer = panel.viewer
        self.assertEqual(panel.readDraft(), '')
        self.assertEqual(panel.writeDraft('', 'one\n猫'), '')
        self.assertEqual(self.draft.read_text(), 'one\n猫')
        panel.openScratchpad()
        self.addCleanup(viewer.scratchpad.close)
        editor = viewer.scratchpad._editor.editor
        self.assertEqual(editor.toPlainText(), 'one\n猫')
        editor.setPlainText('two')
        self.assertEqual(panel.readDraft(), 'two')
        self.assertIn('changed', panel.writeDraft('one\n猫', 'stale'))
        self.assertEqual(editor.toPlainText(), 'two')
        self.assertEqual(panel.writeDraft('two', 'three'), '')
        self.assertEqual(editor.toPlainText(), 'three')
        self.assertEqual(self.draft.read_text(), 'three')

    def test_blank_until_first_edit_then_private_utf8_draft_survives_restart(self):
        pad = self.pad()
        self.assertEqual(pad.editor.toPlainText(), '')
        self.assertTrue(pad.flush())
        self.assertFalse(self.draft.exists())
        pad.editor.setPlainText('café\n猫\n')
        self.assertTrue(pad.flush())
        self.assertEqual(self.draft.read_bytes(), 'café\n猫\n'.encode())
        self.assertEqual(self.draft.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.pad().editor.toPlainText(), 'café\n猫\n')

    def test_unreadable_draft_is_protected_not_replaced_with_empty_text(self):
        self.draft.parent.mkdir(parents=True)
        self.draft.write_bytes(b'\xff')
        pad = self.pad()
        self.assertTrue(pad.editor.isReadOnly())
        self.assertIn('read', pad.findChild(QLabel).text())
        self.assertTrue(pad.close())
        self.assertEqual(self.draft.read_bytes(), b'\xff')

    def test_binary_draft_cannot_break_open_or_be_overwritten(self):
        self.draft.parent.mkdir(parents=True)
        self.draft.write_bytes(b'old\0note')
        pad = self.pad()
        self.assertTrue(pad.editor.isReadOnly())
        self.assertTrue(pad.close())
        self.assertEqual(self.draft.read_bytes(), b'old\0note')

    def test_external_change_blocks_autosave_preview_and_close_until_restored(self):
        pad = self.pad()
        pad.editor.setPlainText('original')
        self.assertTrue(pad.flush())
        pad.editor.setPlainText('pending')
        self.draft.write_text('external')
        QTest.qWait(800)
        self.assertEqual(self.draft.read_text(), 'external')
        self.assertIn('changed', pad.findChild(QLabel).text())
        self.draft.unlink()
        pad.preview()
        self.assertFalse(pad.close())
        self.assertFalse(self.draft.exists())
        self.assertEqual(pad.editor.toPlainText(), 'pending')
        self.draft.write_text('original')
        self.assertTrue(pad.close())
        self.assertEqual(self.draft.read_text(), 'pending')

    def test_failed_replace_preserves_previous_draft_and_refuses_close_until_retry(self):
        pad = self.pad()
        pad.show()
        pad.editor.setPlainText('previous')
        self.assertTrue(pad.flush())
        pad.editor.setPlainText('pending')
        with patch.object(Path, 'replace', side_effect=OSError('Disk full')):
            self.assertFalse(pad.flush())
            self.assertFalse(pad.close())
            self.assertTrue(pad.isVisible())
            self.assertIn('Disk full', pad.findChild(QLabel).text())
            self.assertEqual(list(self.draft.parent.iterdir()), [self.draft])
            self.assertEqual(self.draft.read_text(), 'previous')
        self.assertTrue(pad.close())
        self.assertEqual(self.draft.read_text(), 'pending')

    def test_edit_burst_autosaves_last_text_including_empty_draft(self):
        pad = self.pad()
        pad.editor.setPlainText('one')
        pad.editor.insertPlainText('two')
        self.assertFalse(self.draft.exists())
        QTest.qWait(800)
        self.assertEqual(self.draft.read_text(), 'twoone')
        pad.editor.clear()
        QTest.qWait(800)
        self.assertEqual(self.draft.read_bytes(), b'')

    def test_ctrl_s_saves_immediately_and_escape_flushes_without_destroying_editor(self):
        pad = self.pad()
        pad.show()
        _app.processEvents()
        pad.editor.insertPlainText('first')
        QTest.keyClick(pad.editor, Qt.Key_S, Qt.ControlModifier)
        self.assertEqual(self.draft.read_text(), 'first')
        pad.editor.insertPlainText(' second')
        QTest.keyClick(pad.editor, Qt.Key_Escape)
        self.assertFalse(pad.isVisible())
        self.assertEqual(self.draft.read_text(), 'first second')
        pad.show()
        self.assertTrue(pad.editor.document().isUndoAvailable())

    def test_save_as_preserves_a_file_created_during_publish(self):
        pad = self.pad()
        pad.editor.setPlainText('pending')
        target = Path.home() / 'notes.txt'
        link = os.link

        def collide(source, destination):
            target.write_text('other')
            link(source, destination)

        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(target), '')), \
                patch.object(os, 'link', collide):
            pad.save_as()
        self.assertEqual(target.read_text(), 'other')
        self.assertIn('Copy not saved', pad.findChild(QLabel).text())
        self.assertEqual(pad.editor.toPlainText(), 'pending')

    def test_save_as_exports_a_snapshot_and_does_not_redirect_future_saves(self):
        pad = self.pad()
        pad.editor.setPlainText('copy')
        target = Path.home() / 'notes.txt'
        button = next(b for b in pad.findChildren(QPushButton) if b.text() == 'Save As…')
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            button.click()
        pad.editor.setPlainText('draft only')
        self.assertTrue(pad.flush())
        self.assertEqual(self.draft.read_text(), 'draft only')
        self.assertEqual(target.read_text(), 'copy')
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(Path.home()), '')):
            button.click()
        self.assertIn('Copy not saved', pad.findChild(QLabel).text())
        self.assertEqual(pad.editor.toPlainText(), 'draft only')
