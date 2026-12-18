"""The inline editor only replaces a complete, unchanged original on explicit save."""
import codecs
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from qv.preview.inline_edit import InlineEditor

app = QApplication.instance() or QApplication([])


class InlineEditing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "Résumé #1.txt"
        self.finished = []
        self.feedback = []

    def edit(self, data=b"hello", limit=1024):
        self.path.write_bytes(data)
        view = InlineEditor(str(self.path), limit)
        self.addCleanup(view.deleteLater)
        view.feedback.connect(lambda text, kind: self.feedback.append((text, kind)))
        view.finished.connect(lambda: self.finished.append(True))
        view.show()
        view.setFocus()
        app.processEvents()
        return view

    def button(self, view, label):
        return next(b for b in view.findChildren(QPushButton) if b.text() == label)

    def test_shortcut_preserves_bom_nonbreaking_spaces_and_line_endings(self):
        for bom, encoding, ending in [(codecs.BOM_UTF8, "utf-8", "\r\n"),
                                      (codecs.BOM_UTF16_LE, "utf-16-le", "\r"),
                                      (codecs.BOM_UTF16_BE, "utf-16-be", "\n"),
                                      (b"", "utf-8", "\n")]:
            with self.subTest(encoding=encoding, ending=ending):
                data = bom + ("café\xa0☕" + ending).encode(encoding)
                view = self.edit(data)
                view.editor.moveCursor(QTextCursor.End)
                QTest.keyClicks(view.editor, "one two")
                QTest.keyClick(view.editor, Qt.Key_Return)
                self.assertTrue(view.dirty)
                self.assertEqual(self.path.read_bytes(), data)
                QTest.keyClick(view.editor, Qt.Key_S, Qt.ControlModifier)
                self.assertEqual(self.path.read_bytes(), data + ("one two" + ending).encode(encoding))
                self.assertFalse(view.dirty)
                self.assertTrue(self.finished.pop())
                view.hide()

    def test_save_preserves_permissions_and_does_not_add_final_newline(self):
        self.path.touch(mode=0o750)
        view = self.edit(b"")
        view.editor.insertPlainText("new")
        self.button(view, "Save").click()
        self.assertEqual(self.path.read_bytes(), b"new")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o750)
        self.assertEqual(self.finished, [True])

    def test_save_keeps_file_manager_tags(self):
        self.path.touch()
        try:
            os.setxattr(self.path, "user.xdg.tags", b"project")
        except OSError:
            self.skipTest("The temporary filesystem lacks extended attributes")
        view = self.edit()
        view.editor.insertPlainText("my ")
        self.button(view, "Save").click()
        self.assertEqual(os.getxattr(self.path, "user.xdg.tags"), b"project")

    def test_save_as_keeps_draft_on_cancel_collision_or_error_and_recovers_after_conflict(self):
        data = codecs.BOM_UTF16_LE + "hello\r\n".encode("utf-16-le")
        view = self.edit(data)
        view.editor.insertPlainText("my ")
        self.path.write_bytes(b"external change")
        link = self.path.with_suffix(".link")
        link.symlink_to(self.path)
        other = self.path.with_suffix(".other")
        other.write_bytes(b"keep")
        for target in ("", self.path, link, other, self.path / "bad"):
            with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(target), "")):
                self.button(view, "Save As…").click()
            self.assertTrue(view.dirty)
            self.assertFalse(self.finished)
            self.assertEqual(self.path.read_bytes(), b"external change")
            self.assertTrue(link.is_symlink())
            self.assertEqual(other.read_bytes(), b"keep")
        copy = self.path.with_suffix(".copy")
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(copy), "")):
            self.button(view, "Save As…").click()
        self.assertEqual(copy.read_bytes(), codecs.BOM_UTF16_LE + "my hello\r\n".encode("utf-16-le"))
        self.assertEqual(self.finished, [True])
        self.assertFalse(view.dirty)

    @unittest.skipUnless(shutil.which("setfacl"), "setfacl is unavailable")
    def test_save_keeps_original_access_under_a_directory_default_acl(self):
        acl = "system.posix_acl_access"
        self.path.touch()
        result = subprocess.run(["setfacl", "-d", "-m", "u:65534:r--", self.path.parent],
                                capture_output=True)
        if result.returncode:
            self.skipTest("The temporary filesystem lacks default ACL support")
        subprocess.run(["setfacl", "-b", self.path], check=True)
        self.path.chmod(0o640)
        for has_acl in (False, True):
            with self.subTest(has_acl=has_acl):
                if has_acl:
                    subprocess.run(["setfacl", "-m", "u:65533:r--", self.path], check=True)
                    expected = os.getxattr(self.path, acl)
                view = self.edit()
                view.editor.insertPlainText("my ")
                self.button(view, "Save").click()
                self.assertEqual(self.path.read_bytes(), b"my hello")
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
                if has_acl:
                    self.assertEqual(os.getxattr(self.path, acl), expected)
                else:
                    self.assertNotIn(acl, os.listxattr(self.path))

    def test_too_large_a_draft_is_left_available(self):
        view = self.edit(limit=5)
        view.editor.insertPlainText("my ")
        self.button(view, "Save").click()
        self.assertEqual(self.feedback[-1][1], "error")
        self.assertEqual(view.editor.toPlainText(), "my hello")
        self.assertEqual(self.path.read_bytes(), b"hello")
        self.assertTrue(view.dirty)

    def test_editor_refuses_read_only_files(self):
        self.path.touch(mode=0o444)
        with self.assertRaises((OSError, ValueError)):
            InlineEditor(self.path, 1024)

    def test_virtual_and_privileged_files_are_not_editable(self):
        self.path.write_text("source")
        self.path.chmod(0o4755)
        for path in (Path("/proc/self/comm"), self.path):
            with self.subTest(path=path), self.assertRaises(ValueError):
                InlineEditor(path, 1024)

    def test_saving_cannot_strip_a_security_label(self):
        view = self.edit()
        view.editor.insertPlainText("new ")
        with patch("qv.preview.inline_edit.os.listxattr", return_value=["security.selinux"]), \
                patch("qv.preview.inline_edit.os.getxattr", side_effect=[b"custom", b"default"]):
            self.button(view, "Save").click()
        self.assertEqual(self.feedback[-1][1], "error")
        self.assertEqual(self.path.read_bytes(), b"hello")
        self.assertTrue(view.dirty)

    def test_file_must_be_exactly_as_long_as_reported(self):
        self.path.write_text("source")
        actual = self.path.stat()
        with patch("qv.preview.inline_edit.os.fstat", return_value=os.stat_result(
                (*actual[:6], 0, *actual[7:]))), self.assertRaises(ValueError):
            InlineEditor(self.path, 1024)

    def test_keyboard_can_reach_all_buttons_without_losing_indentation(self):
        view = self.edit()
        QTest.keyClick(view.editor, Qt.Key_Tab)
        self.assertEqual(view.editor.toPlainText(), "\thello")
        QTest.keyClick(view.editor, Qt.Key_Tab, Qt.ControlModifier)
        self.assertIs(app.focusWidget(), self.button(view, "Cancel"))
        QTest.keyClick(app.focusWidget(), Qt.Key_Tab)
        self.assertIs(app.focusWidget(), self.button(view, "Save As…"))
        QTest.keyClick(app.focusWidget(), Qt.Key_Tab)
        self.assertIs(app.focusWidget(), self.button(view, "Save"))
        self.assertIn("Ctrl+S", app.focusWidget().toolTip())
        QTest.keyClick(app.focusWidget(), Qt.Key_Space)
        self.assertEqual(self.path.read_text(), "\thello")

    def test_cancel_or_escape_requires_permission_to_discard(self):
        view = self.edit()
        view.editor.insertPlainText("new")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            QTest.keyClick(view.editor, Qt.Key_Escape)
            self.assertFalse(view.confirm_close())
            self.assertEqual(self.finished, [])
            self.assertTrue(view.dirty)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
            self.button(view, "Cancel").click()
        self.assertEqual(self.path.read_bytes(), b"hello")
        self.assertEqual(self.finished, [True])

    def test_confirm_close_saves_without_reopening_preview(self):
        view = self.edit()
        view.editor.selectAll()
        view.editor.insertPlainText("new")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Save):
            self.assertTrue(view.confirm_close())
        self.assertEqual(self.finished, [])
        self.assertEqual(self.path.read_bytes(), b"new")

    def test_unsafe_or_lossy_files_are_rejected(self):
        for data in [b"x"*33, b"bad\xff", b"x\x00y", b"mixed\nendings\r\n", "a\u2029b".encode()]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.edit(data, limit=32)
            self.assertEqual(self.path.read_bytes(), data)

    def test_does_not_follow_links_or_open_special_files(self):
        other = self.path.with_suffix(".original")
        other.write_text("original")
        for create in (lambda: self.path.symlink_to(other), lambda: self.path.hardlink_to(other),
                       lambda: os.mkfifo(self.path)):
            create()
            with self.assertRaises((OSError, ValueError)):
                InlineEditor(self.path, 1024)
            self.path.unlink()
        self.assertEqual(other.read_text(), "original")

    def test_external_edits_are_never_replaced_and_user_can_recover_draft(self):
        view = self.edit()
        view.editor.insertPlainText("my ")
        self.path.write_text("other")
        self.button(view, "Save").click()
        self.assertEqual(self.feedback[-1][1], "followup")
        self.assertEqual(self.path.read_text(), "other")
        self.assertEqual(view.editor.toPlainText(), "my hello")
        self.assertTrue(view.dirty)
        self.assertEqual(self.finished, [])

    def test_removed_original_offers_save_as_without_recreating_it(self):
        view = self.edit()
        view.editor.insertPlainText("my ")
        self.path.unlink()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Save):
            self.assertFalse(view.confirm_close())
        message, kind = self.feedback[-1]
        self.assertEqual(kind, "followup")
        self.assertIn("Save As", message)
        self.assertTrue(view.dirty)
        copy = self.path.with_suffix(".copy")
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(copy), "")):
            view.save_as()
        self.assertEqual(copy.read_text(), "my hello")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.finished, [True])

    def test_interrupted_save_preserves_original_and_allows_retry(self):
        view = self.edit()
        view.editor.insertPlainText("my ")
        error = PermissionError(13, "Permission denied", str(self.path))
        with patch("qv.preview.inline_edit.os.fchmod", side_effect=error):
            view.save()
        self.assertEqual(self.path.read_bytes(), b"hello")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertTrue(view.dirty)
        self.assertFalse(self.finished)
        message, kind = self.feedback[-1]
        self.assertEqual(kind, "failure")
        self.assertIn("Permission denied", message)
        self.assertNotIn(str(self.path), message)
        view.save()
        self.assertEqual(self.path.read_text(), "my hello")
        self.assertEqual(self.finished, [True])

    def test_replacing_file_with_symlink_does_not_change_target_or_link(self):
        view = self.edit()
        view.editor.insertPlainText("my ")
        target = self.path.rename(self.path.with_suffix(".renamed"))
        self.path.symlink_to(target)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Save):
            self.assertFalse(view.confirm_close())
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_text(), "hello")
