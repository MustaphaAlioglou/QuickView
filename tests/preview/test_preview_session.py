"""Preview window actions through Qt, with controlled render replies."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox
from qv.app import window as q
from tests.support.qt import Job, app


class Session(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a = self.root / "a.txt"
        self.b = self.root / "b.txt"
        self.a.write_text("first")
        self.b.write_text("second")
        for guard in (patch.object(q, "SandboxJob", Job),
                      patch.dict(q.SETTINGS, live_reload="on", preview_history="on",
                                 close_on_blur="off", privacy_mode="off")):
            guard.start()
            self.addCleanup(guard.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)
        self.w.show_files([str(self.a)])
        self.w._render_job.frame(b'{"text":"first"}')
        app.processEvents()

    def choose(self, name, target=None, sub=None, pos=None):
        chosen = []
        class Menu(q.QMenu):
            def exec(self, pos):
                menu = self
                if sub:
                    menu = next(a.menu() for a in self.actions() if a.text() == sub)
                for action in menu.actions():
                    if action.text() == name:
                        chosen.append(name)
                        action.trigger()
                        break

        with patch.object(q, "QMenu", Menu):
            if target is None:
                self.w.show_options_menu()
            else:
                pos = pos or target.rect().center()
                event = QContextMenuEvent(QContextMenuEvent.Mouse, pos, target.mapToGlobal(pos))
                app.sendEvent(target, event)
        self.assertEqual(chosen, [name])

    def test_context_menu_uses_file_actions_and_preserves_copy(self):
        self.addCleanup(app.clipboard().clear)
        view = self.w._code_view
        view.selectAll()
        self.choose("Copy", view.viewport())
        self.assertEqual(app.clipboard().text(), "first")
        self.choose("Copy Path", view.viewport())
        self.assertEqual(app.clipboard().text(), str(self.a))
        self.assertEqual(self.w.titlebar.title.accessibleName(), self.a.name)
        toast = self.w.toast
        self.assertTrue(toast.isVisible())
        self.assertEqual(toast.text(), "Path copied")
        self.assertIn("#12B886", toast.styleSheet())
        self.assertAlmostEqual(toast.geometry().center().x(), self.w.panel.rect().center().x(), delta=1)
        self.assertGreater(toast.y(), self.w.panel.height() // 2)
        self.assertTrue(toast.testAttribute(q.Qt.WA_TransparentForMouseEvents))
        toast.timer.start(15)
        QTest.qWait(45)
        self.assertFalse(toast.isVisible())

    def test_toast_outcomes_replace_and_clear_on_navigation(self):
        self.w._launch(["/missing/quickview-test-program"], str(self.a))
        toast = self.w.toast
        self.assertIn("#E63B3B", toast.styleSheet())
        self.w._copy_image(str(self.root / "missing.png"))
        self.assertIn("#FFDA21", toast.styleSheet())
        for outcome, colour in (("followup", "#A88BFA"), ("info", "#1EACF8")):
            self.w.notify("<b>" + "long " * 100, outcome)
            self.assertEqual(toast.textFormat(), q.Qt.PlainText)
            self.assertIn(colour, toast.styleSheet())
            self.assertTrue(self.w.panel.rect().contains(toast.geometry()))
        self.w.show_files([str(self.b)])
        self.assertFalse(toast.isVisible())

    def test_short_panel_wraps_save_advice_without_losing_the_next_step(self):
        self.w.set_panel_size(480, 320)
        note = "The file changed on disk. Use Save As to keep your edits in a new file."
        self.w.notify(note, "followup")
        self.assertEqual(self.w.toast.text(), note)
        self.assertTrue(self.w.panel.rect().contains(self.w.toast.geometry()))
        self.assertGreater(self.w.toast.height(), self.w.toast.fontMetrics().height() * 2)

    def test_pin_keeps_button_menu_and_keyboard_in_sync(self):
        pin = self.w.titlebar.pin_btn
        self.assertFalse(pin.isChecked())
        self.assertEqual(pin.accessibleName(), "Pin Window")
        pin.click()
        self.assertTrue(self.w._pinned)
        self.assertEqual(pin.accessibleName(), "Unpin Window")
        self.choose("Pin Window")
        self.assertFalse(pin.isChecked())
        QTest.keySequence(self.w, self.w._keys["pin_key"].key())
        self.assertTrue(pin.isChecked())
        self.assertTrue(self.w._pinned)

    def test_draft_colours_follow_changes_without_editing_the_document(self):
        path = self.root / "sample.py"
        path.write_text("def hello():\n    pass")
        self.w.show_files([str(path)])
        with patch.dict(q.SETTINGS, highlighter="shiki", shiki_theme="nord"):
            self.w._edit_inline()
            self.addCleanup(self._discard_draft)
            edit = self.w._editor.editor
            first = self.w._render_job
            self.assertEqual(first.request["shiki_theme"], "nord")
            self.assertEqual(first.request["name"], path.name)
            first.frame(b'{"engine":"pending"}')
            first.frame(b'{"engine":"Shiki","spans":[[0,3,0],[17,4,0]],"styles":["#12B886"]}')
            block = edit.document().firstBlock()
            formats = block.layout().formats()
            self.assertEqual(formats[0].format.foreground().color().name(), "#12b886")
            self.assertEqual(block.next().layout().formats()[0].start, 4)
            self.assertFalse(edit.document().isModified())
            self.assertFalse(edit.document().isUndoAvailable())
            edit.insertPlainText("# draft\n")
            QTest.qWait(420)
            second = self.w._render_job
            self.assertIsNot(first, second)
            edit.selectAll()
            second.frame(b'{"spans":[[0,7,0],[-1,2,0],[0,500,0]],"styles":["#FFDA21"]}')
            first.frame(b'{"spans":[[0,3,0]],"styles":["#123456"]}')
            self.assertTrue(edit.textCursor().hasSelection())
            self.assertEqual(edit.document().firstBlock().layout().formats()[0].length, 7)
            edit.undo()
            self.assertEqual(edit.toPlainText(), path.read_text())
            self.assertFalse(edit.document().isModified())
            QTest.qWait(420)
            third = self.w._render_job
            self.w._editor.cancel()
            preview = self.w._render_job
            third.frame(b'{"spans":[[0,3,0]],"styles":["#123456"]}')
            QTest.qWait(350)
            self.assertIs(self.w._render_job, preview)

    def test_failed_recolour_drops_stale_colours_and_keeps_the_draft(self):
        self.w._edit_inline()
        self.addCleanup(self._discard_draft)
        edit = self.w._editor.editor
        self.w._render_job.frame(b'{"spans":[[0,3,0]],"styles":["#123456"]}')
        edit.insertPlainText("x")
        QTest.qWait(420)
        self.w._render_job.done(False, "worker unavailable")
        self.assertFalse(edit.document().firstBlock().layout().formats())
        self.assertEqual(edit.toPlainText(), "xfirst")
        self.assertTrue(edit.document().isModified())

    def test_save_as_opens_new_copy_and_leaves_original_untouched(self):
        self.choose("Edit Inline")
        self.assertTrue(self.w.titlebar.pin_btn.isVisible())
        self.assertIn("#feb802", self.w.panel.styleSheet().lower())
        edit = self.w.focusWidget()
        edit.insertPlainText("my ")
        folder = self.root / "other folder"
        folder.mkdir()
        target = folder / "new name.txt"
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            QTest.keyClick(edit, q.Qt.Key_S, q.Qt.ControlModifier | q.Qt.ShiftModifier)
        self.assertEqual(target.read_text(), "my first")
        self.assertEqual(self.a.read_text(), "first")
        self.assertEqual(self.w.selection, [str(target)])
        self.assertEqual(self.w.current_path, str(target))
        self.assertNotIn("#feb802", self.w.panel.styleSheet().lower())
        self.assertEqual(self.w.toast.text(), "Copy saved")
        self.assertTrue(self.w.toast.isVisible())

    def test_inline_edit_owns_keys_and_saves_without_changing_selection(self):
        self.choose("Edit Inline")
        self.assertFalse(self.w.titlebar.open_btn.isVisible())
        self.assertFalse(self.w.titlebar.menu_btn.isVisible())
        edit = self.w.focusWidget()
        edit.selectAll()
        QTest.keyClicks(edit, "q hello")
        QTest.keyClick(edit, q.Qt.Key_Return)
        QTest.keyClicks(edit, "more")
        self.assertEqual(self.a.read_text(), "first")
        QTest.keyClick(edit, q.Qt.Key_S, q.Qt.ControlModifier)
        self.assertEqual(self.a.read_text(), "q hello\nmore")
        self.assertEqual(self.w.toast.text(), "File saved")
        self.assertTrue(self.w.titlebar.open_btn.isVisible())
        self.assertTrue(self.w.titlebar.menu_btn.isVisible())
        self.assertEqual(self.w.current_path, str(self.a))
        self.assertTrue(self.w.isVisible())
        QTest.keyClick(self.w, q.Qt.Key_Right)
        self.assertEqual(self.w.current_path, str(self.b))

    def test_external_changes_and_new_requests_do_not_destroy_an_edit(self):
        self.choose("Edit Inline")
        edit = self.w.focusWidget()
        QTest.keyClicks(edit, "draft")
        self.addCleanup(self._discard_draft)
        self.a.write_text("other writer")
        QTest.qWait(400)
        with patch.object(QMessageBox, "warning") as modal:
            QTest.keyClick(edit, q.Qt.Key_S, q.Qt.ControlModifier)
            modal.assert_not_called()
        self.assertIn("Save As", self.w.toast.text())
        self.assertIn("#A88BFA", self.w.toast.styleSheet())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            self.w.show_files([str(self.b)])
            self.w.close()
        self.assertEqual(self.w.current_path, str(self.a))
        self.assertTrue(edit.isVisible())
        self.assertIn("draft", edit.toPlainText())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
            QTest.keyClick(edit, q.Qt.Key_Escape)
        self.assertEqual(self.a.read_text(), "other writer")

    def _discard_draft(self):
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
            self.w.dismiss()

    def test_save_as_can_copy_unchanged_text_and_avoids_a_late_collision(self):
        import os
        self.choose("Edit Inline")
        target = self.root / "late.txt"
        link = os.link
        def compete(temp, path):
            target.write_text("other")
            return link(temp, path)
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            with patch("qv.preview.file_tools.os.link", compete):
                self.w._editor.save_as()
            self.assertEqual(target.read_text(), "other")
            self.assertFalse(list(self.root.glob(".quickview-*")))
            self.assertIsNotNone(self.w._editor)
            target.unlink()
            self.w._editor.save_as()
        self.assertEqual(target.read_text(), "first")
        self.assertEqual(self.w.current_path, str(target))

    def test_save_as_on_a_volume_without_hardlinks(self):
        import errno
        self.w._edit_inline()
        target = self.root / "on USB.txt"
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(target), "")), \
                patch("qv.preview.file_tools.os.link", side_effect=OSError(errno.EOPNOTSUPP, "No links")):
            self.w._editor.save_as()
        self.assertEqual(target.read_text(), "first")
        self.assertEqual(self.w.current_path, str(target))

    def test_reloading_tracks_atomic_replacements_and_stops_after_dismissal(self):
        for text in ("updated", "updated again"):
            old = self.w._render_job
            tmp = self.root / "replacement"
            tmp.write_text(text)
            tmp.replace(self.a)
            QTest.qWait(420)
            self.assertIsNot(self.w._render_job, old)
        self.a.write_text("one last write")
        self.w.dismiss()
        QTest.qWait(380)
        self.assertFalse(self.w.isVisible())

    def test_disabled_reload_and_history(self):
        with patch.dict(q.SETTINGS, live_reload="off", preview_history="off"):
            self.w.show_files([str(self.b)])
            job = self.w._render_job
            self.b.write_text("updated")
            QTest.qWait(420)
            self.assertIs(self.w._render_job, job)
            self.assertFalse(self.w._history)

    def test_history_navigation_and_clear(self):
        self.w.show_files([str(self.b)])
        self.choose("a.txt", sub="Recent Previews")
        self.assertEqual(self.w.current_path, str(self.a))
        self.choose("Clear History", sub="Recent Previews")
        self.assertFalse(self.w._history)

    def test_new_window_is_independent_and_released_on_close(self):
        self.choose("New Window")
        other, = self.w._windows
        self.assertTrue(other.isVisible())
        self.assertTrue(other._pinned)
        self.w.show_files([str(self.b)])
        self.assertEqual(other.current_path, str(self.a))
        other.close()
        self.assertFalse(self.w._windows)

    def test_presentation_navigates_and_esc_restores_controls(self):
        self.choose("Presentation")
        self.assertTrue(self.w.isFullScreen())
        self.assertFalse(self.w.titlebar.isVisible())
        self.assertFalse(self.w._shell.bar.isVisible())
        QTest.keyClick(self.w, q.Qt.Key_Right)
        self.w._render_job.frame(b'{"text":"second"}')
        self.assertFalse(self.w._shell.bar.isVisible())
        QTest.keyClick(self.w, q.Qt.Key_Escape)
        self.assertTrue(self.w.titlebar.isVisible())
        self.assertTrue(self.w._shell.bar.isVisible())
        self.assertFalse(self.w.isFullScreen())

    def test_fast_export_dialog_does_not_dismiss_its_own_preview(self):
        from PySide6.QtWidgets import QProgressDialog
        with patch.dict(q.SETTINGS, close_on_blur="on"):
            progress = QProgressDialog("Saving", "Cancel", 0, 0, self.w)
            progress.setWindowModality(q.Qt.WindowModal)
            progress.show()
            QTest.qWait(25)
            progress.reset()
            progress.deleteLater()
            QTest.qWait(325)
            self.assertTrue(self.w.isVisible())

    def test_folder_context_copy_uses_clicked_item(self):
        self.addCleanup(app.clipboard().clear)
        self.w.show_files([str(self.root)])
        app.processEvents()
        view = self.w._folder_view
        pos = view.visualItemRect(view.item(1)).center()
        self.choose("Copy Path", view.viewport(), pos=pos)
        self.assertEqual(app.clipboard().text(), str(self.b))

    def test_markdown_presentation_preserves_hidden_chrome_across_renders(self):
        self.choose("Presentation")
        md = self.root / "a.md"
        md.write_text("# Example")
        self.w.show_files([str(md)])
        self.w._clear_widgets()
        self.w._markdown_shell(str(md), q.QWidget(), "{}", 600)
        self.assertFalse(self.w._shell.bar.isVisible())
        self.w.toggle_presentation()
        self.assertTrue(self.w._shell.bar.isVisible())

    def test_secondary_window_cannot_discard_editor_on_quit(self):
        self.choose("Edit Inline")
        QTest.keyClicks(self.w.focusWidget(), "draft")
        other = self.w.new_window(str(self.b))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel), \
                patch.object(app, "quit") as quit:
            other._quit()
            quit.assert_not_called()
        other.close()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
            self.w.dismiss()

    def test_live_reload_survives_delete_then_late_recreation(self):
        self.a.unlink()
        QTest.qWait(420)
        self.assertEqual(self.w.current_kind, "missing")
        with patch("qv.app.settings.show_diagnostics") as details:
            self.choose("Preview Details")
            details.assert_called_once()
        self.a.write_text("restored")
        QTest.qWait(420)
        self.assertEqual(self.w.current_kind, "text")
        self.assertEqual(self.w.current_path, str(self.a))

    def test_compare_survives_late_replacement_of_one_file(self):
        self.w.show_files([str(self.a), str(self.b)])
        self.assertEqual(self.w.current_kind, "compare")
        self.b.unlink()
        QTest.qWait(420)
        self.assertEqual(self.w.current_kind, "text")
        old = self.w._render_job
        self.a.write_text("changed")
        QTest.qWait(420)
        self.assertIsNot(self.w._render_job, old)
        self.b.write_text("back")
        QTest.qWait(420)
        self.assertEqual(self.w.current_kind, "compare")

    def test_switching_to_pinned_window_then_leaving_closes_only_unpinned(self):
        with patch.dict(q.SETTINGS, close_on_blur="on"):
            other = self.w.new_window()
            self.addCleanup(other.dismiss)
            QTest.qWait(400)
            self.assertTrue(self.w.isVisible())
            external = q.QWidget()
            self.addCleanup(external.close)
            external.show()
            external.activateWindow()
            QTest.qWait(400)
            self.assertFalse(self.w.isVisible())
            self.assertTrue(other.isVisible())

    def test_preferences_apply_in_each_existing_window(self):
        old = q.SETTINGS
        self.addCleanup(q.apply_settings, old)
        other = self.w.new_window()
        self.addCleanup(other.dismiss)
        self.w._pending_settings = dict(old, find_key="Ctrl+G", folder_zoom=160)
        for window in (self.w, other):
            window.show_files([str(self.b)])
            self.assertEqual(window._keys["find_key"].key().toString(), "Ctrl+G")
            self.assertEqual(window._folder_zoom, 160)

    def test_inline_edit_in_action_settings_and_ineligible_for_link(self):
        from qv.preview import file_tools
        self.assertIn("Edit Inline", file_tools.LABELS)
        link = self.root / "link.txt"
        link.symlink_to(self.a)
        self.w.show_files([str(link)])
        self.assertNotIn("Edit Inline", dict(pair for group in self.w._file_actions(str(link)) for pair in group))

    def test_recent_previews_are_bounded_and_private_drops_them(self):
        for n in range(22):
            path = self.root / f"{n}.txt"
            path.write_text("example")
            self.w.show_files([str(path)])
        self.assertEqual(len(self.w._history), 20)
        self.assertNotIn(str(self.a), self.w._history)
        with patch.dict(q.SETTINGS, privacy_mode="on"):
            self.w.show_files([str(self.b)])
            self.assertFalse(self.w._history)
