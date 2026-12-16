import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_navigation import Job, app, q


class PreviewTools(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        jobs = patch.object(q, "SandboxJob", Job)
        jobs.start()
        self.addCleanup(jobs.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def open(self, name, doc=None):
        path = self.root / name
        path.write_text("hello")
        self.w.show_files([str(path)])
        if doc is not None:
            self.w._render_job.frame(json.dumps(doc).encode())
        app.processEvents()
        return self.w._shell

    def search(self, term):
        self.w.open_find()
        self.assertIsNotNone(self.w._find_bar)
        self.w._find_input.setText(term)
        self.w._find_submit()

    def test_source_search_wraps_and_preserves_case(self):
        shell = self.open("file.py", {"text": "Python\npython", "lexer": "Python"})
        self.search("python")
        self.assertEqual(shell.body().textCursor().selectedText(), "Python")
        self.w._find_step(-1)
        self.assertEqual(shell.body().textCursor().selectedText(), "python")
        self.w.close_find()
        self.assertTrue(self.w._find_bar.isHidden())

    def test_folder_search_and_fullscreen(self):
        (self.root / "a").touch()
        (self.root / "b.txt").touch()
        self.w.show_files([str(self.root)])
        self.search("b.txt")
        self.assertEqual(self.w._folder_view.currentItem().text(), "b.txt")
        self.w.close_find()
        self.w.toggle_fullscreen()
        app.processEvents()
        self.assertEqual(self.w.panel.size(), self.w.size())
        self.w.toggle_fullscreen()
        self.assertLess(self.w.panel.width(), self.w.width())

    def test_sidebar_order_and_overflow(self):
        with patch.dict(q.SETTINGS, action_order="Validate|Minify", disabled_actions="Copy File"):
            shell = self.open("demo.yaml", {"text": "key: value", "lexer": "YAML"})
            buttons = shell.inspector.findChildren(q.QPushButton, "inspAction")
            labels = [b.text() for b in buttons]
            self.assertEqual(labels[:2], ["Validate", "Minify"])
            self.assertNotIn("Copy File", labels)
            self.assertIn("More Actions", labels)
            self.assertLessEqual(len(labels), 7)
            self.assertTrue(buttons[-1].menu().actions())

    def test_table_filter_and_column_copy(self):
        import file_tools

        table = q.QTableWidget(2, 1)
        table.setItem(0, 0, q.QTableWidgetItem("apple"))
        table.setItem(1, 0, q.QTableWidgetItem("lemon"))
        file_tools.filter_rows(table, "LEMON")
        self.assertTrue(table.isRowHidden(0))
        self.assertEqual(file_tools.column_text(table, 0), "lemon")
        file_tools.filter_rows(table, "")
        self.assertFalse(table.isRowHidden(0))

    def test_extra_format_routing(self):
        for name in ("data.sqlite", "font.ttf", "demo.ipynb"):
            (self.root / name).touch()
            self.assertEqual(self.w.classify(str(self.root / name))[0], "extra")

    def test_exports_never_replace_existing_files(self):
        import file_tools

        source = self.root / "file.txt"
        source.write_bytes(b"original")
        with (
            patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(source), "")),
            patch("PySide6.QtWidgets.QMessageBox.warning"),
        ):
            self.assertFalse(file_tools.save_copy(self.w, str(source), "copy.txt", b"changed"))
        self.assertEqual(source.read_bytes(), b"original")
        target = self.root / "copy.txt"
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            self.assertTrue(file_tools.save_copy(self.w, str(source), "copy.txt", b"changed"))
        self.assertEqual(target.read_bytes(), b"changed")

    def test_treemap_sizes_include_nested_files_and_obey_hidden_preference(self):
        folder = self.root / "dir"
        folder.mkdir()
        (folder / "photo").write_bytes(b"123")
        (self.root / ".hidden").write_bytes(b"12345")
        with patch.dict(q.SETTINGS, show_hidden="on"):
            scan = q.FolderScanner(str(self.root))
            results = []
            scan.done.connect(results.append)
            scan.run()
            self.assertEqual(results[0]["sizes"], {"dir": 3, ".hidden": 5})
            self.w._folder_mode = "Treemap"
            self.w.show_files([str(self.root)])
            self.w._folder_scanned(results[0])
            view = self.w._shell.body()
            view.grab()
            self.assertEqual(len(view.tiles), 2)
            self.assertEqual(view.tiles[0][1], ".hidden")
            self.search("dir")
            self.assertEqual(self.w._folder_view.currentItem().text(0), "dir")

    def test_specialist_preferences_and_shortcuts_are_live(self):
        initial = q.SETTINGS
        self.addCleanup(q.apply_settings, initial)
        self.w._pending_settings = dict(
            initial,
            code_size=18,
            code_indent=2,
            code_minimap="on",
            sidebar_width=315,
            accent="#8899aa",
            corner_radius=7,
            find_key="Ctrl+G",
            folder_mode="tree",
            folder_zoom=120,
        )
        shell = self.open("file.py", {"text": "a = 1\n" * 500, "lexer": "Python"})
        self.assertEqual(self.w.theme["radius_panel"], "7px")
        self.assertEqual(self.w.theme["accent"], "#8899aa")
        self.assertEqual(shell.inspector.width(), 315)
        self.assertEqual(self.w._folder_mode, "Tree")
        self.assertEqual(self.w._folder_zoom, 120)
        self.assertEqual(self.w._keys["find_key"].key().toString(), "Ctrl+G")
        edit = shell.body()
        self.assertEqual(edit.font().pixelSize(), 18)
        self.assertAlmostEqual(edit.tabStopDistance(), 2 * edit.fontMetrics().horizontalAdvance(" "))
        self.assertFalse(edit.minimap.isHidden())
        from PySide6.QtTest import QTest

        QTest.mouseClick(edit.minimap, q.Qt.LeftButton)
        self.assertGreater(edit.textCursor().blockNumber(), 200)

    def test_find_tracks_active_spreadsheet_tab(self):
        self.w._show_sheets_widget(
            [{"name": value, "rows": [[value]], "cols": 1} for value in ("First", "Second")], False
        )
        tabs = self.w.content.currentWidget().findChild(q.QTabWidget)
        self.search("First")
        self.assertEqual(tabs.currentWidget().currentItem().text(), "First")
        tabs.setCurrentIndex(1)
        self.search("Second")
        self.assertEqual(tabs.currentWidget().currentItem().text(), "Second")

    def test_discard_queued_actions_after_navigation(self):
        shell = self.open("demo.yaml", {"text": "key: value", "lexer": "YAML"})
        next(b for b in shell.inspector.findChildren(q.QPushButton) if b.text() == "Minify").click()
        task = self.w._action_job
        self.assertEqual(task.request["action"], "Minify")
        self.open("else.py")
        with patch("file_tools.save_copy") as save:
            task.frame(b"late")
            task.done(True, "")
            save.assert_not_called()

    def test_search_reveals_notebook_text(self):
        from PySide6.QtWidgets import QTextBrowser

        import preview_tools

        view = QTextBrowser()
        view.setPlainText("Heading\nSample cell")
        preview_tools.reveal(view, next(preview_tools.matches(view, "Sample")))
        self.assertEqual(view.textCursor().selectedText(), "Sample")


if __name__ == "__main__":
    unittest.main()
