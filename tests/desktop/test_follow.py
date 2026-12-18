import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.app import window as q
from tests.support.qt import Job, app
from PySide6.QtTest import QTest


class Following(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.files = [Path(temp.name, name) for name in ("a.txt", "b.txt", "c.txt")]
        for path in self.files:
            path.write_text("example")
        patcher = patch.object(q, "SandboxJob", Job)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)
        self.w.show_files([str(self.files[1])])
        app.processEvents()

    def test_vertical_keys_and_find(self):
        w = self.w
        QTest.keyClick(w, q.Qt.Key_Up)
        self.assertEqual(w.current_path, str(self.files[0]))
        QTest.keyClick(w, q.Qt.Key_Down)
        self.assertEqual(w.current_path, str(self.files[1]))
        w._render_job.frame(b'{"text":"abc"}')
        w.open_find()
        QTest.keyClick(w._find_input, q.Qt.Key_Up)
        self.assertEqual(w.current_path, str(self.files[1]))

    def test_losing_focus_closes_unless_pinned_or_disabled(self):
        w = self.w
        other = q.QWidget()
        self.addCleanup(other.close)
        for pin, close, visible in ((True, "on", True), (False, "off", True), (False, "on", False)):
            with patch.dict(q.SETTINGS, close_on_blur=close):
                w.set_pinned(pin)
                w.activateWindow()
                QTest.qWait(30)
                other.show()
                other.activateWindow()
                QTest.qWait(380)
                self.assertEqual(w.isVisible(), visible)
                other.hide()

    def test_focus_return_and_dialog_dont_dismiss(self):
        from PySide6.QtWidgets import QDialog
        dialog = QDialog(self.w)
        dialog.setModal(True)
        dialog.show()
        QTest.qWait(350)
        self.assertTrue(self.w.isVisible())
        dialog.close()
        self.w.activateWindow()
        QTest.qWait(350)
        self.assertTrue(self.w.isVisible())

    def test_dolphin_selection_updates_without_requesting_focus(self):
        w = self.w
        w._dolphin_active = True
        with patch.object(w, "activateWindow") as activate:
            w._follow_selection("../file")
            self.assertEqual(w.current_path, str(self.files[1]))
            w._follow_selection(self.files[2].name)
            self.assertEqual(w.current_path, str(self.files[2]))
            activate.assert_not_called()
        self.assertTrue(w.isVisible())

    def test_grid_and_compact_use_dolphins_layout(self):
        from qv.desktop.dolphin_follow import adjacent
        self.assertEqual(adjacent(8, "up", 4, 10, False), 4)
        self.assertEqual(adjacent(3, "down", 4, 10, False), 7)
        self.assertEqual(adjacent(3, "up", 4, 10, False), 3)
        self.assertEqual(adjacent(3, "up", 4, 10, True), 2)
        self.assertEqual(adjacent(5, "down", 1, 10, False), 6)

    def test_originating_dolphin_can_keep_focus_then_lose_it(self):
        self.w._dolphin_active = True
        other = q.QWidget()
        self.addCleanup(other.close)
        other.show()
        other.activateWindow()
        QTest.qWait(380)
        self.assertTrue(self.w.isVisible())
        self.w._dolphin_active = False
        self.w._check_focus()
        self.assertFalse(self.w.isVisible())

    def test_bound_folder_routes_arrows_and_stops_following_on_close(self):
        w = self.w
        w._has_dolphin = True
        folder = self.files[0].parent
        sub = folder / "selected"
        sub.mkdir()
        (folder / "dolphin_follow.py").write_text(
            'print(\'[false, "selected"]\', flush=True)\n'
            'if input() == "up": print(\'[false, "c.txt"]\', flush=True)\n'
            'input()\n')
        with patch.object(q, "DOLPHIN_HELPER", str(folder / "dolphin_follow.py")):
            w.preview_request([str(sub)])
        # Pressing an arrow immediately after Space must still use Dolphin order.
        QTest.keyClick(w, q.Qt.Key_Up)
        for _ in range(60):
            if w.current_path == str(self.files[2]):
                break
            QTest.qWait(10)
        self.assertEqual(w.current_path, str(self.files[2]))
        w.dismiss()
        QTest.qWait(50)
        self.assertFalse(w.isVisible())
        self.assertIsNone(w._dolphin)

    def test_return_from_edit_restores_dolphin_order(self):
        self.w._has_dolphin = True
        folder = self.files[0].parent
        (folder / "dolphin_follow.py").write_text(
            'print(\'[false, "b.txt"]\', flush=True)\n'
            'if input() == "up": print(\'[false, "c.txt"]\', flush=True)\n'
            'input()\n')
        with patch.object(q, "DOLPHIN_HELPER", str(folder / "dolphin_follow.py")):
            self.w.preview_request([str(self.files[1])])
            self.w._edit_inline()
            QTest.keyClick(self.w._editor.editor, q.Qt.Key_Escape)
            self.assertIsNone(self.w._editor)
            QTest.keyClick(self.w, q.Qt.Key_Up)
            for _ in range(60):
                if self.w.current_path == str(self.files[2]):
                    break
                QTest.qWait(10)
            self.assertEqual(self.w.current_path, str(self.files[2]))
        self.w.dismiss()
        QTest.qWait(50)

    def test_opt_out_and_multiple_requests_do_not_bind_dolphin(self):
        w = self.w
        w._has_dolphin = True
        with patch.dict(q.SETTINGS, follow_dolphin="off"):
            w.preview_request([str(self.files[0])])
            self.assertIsNone(w._dolphin)
        w.preview_request([str(f) for f in self.files])
        self.assertIsNone(w._dolphin)


class DolphinScrolling(unittest.TestCase):
    def test_reveal_uses_the_matched_window_and_an_existing_item(self):
        from unittest.mock import Mock
        from qv.desktop.dolphin_follow import reveal
        try:
            from gi.repository import Gio
        except ImportError:
            self.skipTest("PyGObject unavailable")
        frame = Mock()
        frame.get_accessible_id.return_value = "QApplication.Dolphin#2"
        frame.get_process_id.return_value = 123
        get_bus = patch.object(Gio, "bus_get_sync")
        bus = get_bus.start().return_value
        self.addCleanup(get_bus.stop)
        bus.call_sync.return_value = (True,)
        self.assertTrue(reveal(frame, "/tmp/A #1.txt"))
        calls = bus.call_sync.call_args_list
        self.assertEqual([call.args[3] for call in calls], ["isItemVisibleInAnyView", "openFiles"])
        self.assertEqual(calls[1].args[:2], ("org.kde.dolphin-123", "/dolphin/Dolphin_2"))
        self.assertEqual(calls[1].args[4].unpack(), (["file:///tmp/A%20%231.txt"], False))

        bus.reset_mock()
        bus.call_sync.return_value = (False,)
        self.assertFalse(reveal(frame, "/tmp/removed.txt"))
        self.assertEqual(bus.call_sync.call_count, 1)
        frame.get_accessible_id.return_value = "unknown"
        self.assertFalse(reveal(frame, "/tmp/other.txt"))
        self.assertEqual(bus.call_sync.call_count, 1)

    def test_disabled_accessibility_does_not_query_open_windows(self):
        from qv.desktop import dolphin_follow
        with patch.object(dolphin_follow, "desktop_accessibility", return_value=False), \
             patch.object(dolphin_follow, "find_view") as query:
            dolphin_follow.main("/tmp/sample.txt")
            query.assert_not_called()


if __name__ == "__main__":
    unittest.main()
