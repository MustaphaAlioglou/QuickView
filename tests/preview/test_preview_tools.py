import errno
import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

from PySide6.QtCore import QBuffer
from PySide6.QtTest import QTest

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.app import window as q
from tests.support.qt import Job, app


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

    def record_jobs(self):
        jobs = []

        def start(*args):
            jobs.append(Job(*args))
            return jobs[-1]

        return patch.object(q, "SandboxJob", side_effect=start), jobs

    def test_hover_previews_a_file_without_entering_or_selecting_it(self):
        for name in ("first.txt", "second.txt", "third.txt"):
            (self.root / name).write_text("hello")
        record, jobs = self.record_jobs()
        with record:
            self.w.show_files([str(self.root)])
            app.processEvents()
            grid = self.w._shell.body()
            pos = grid.visualItemRect(grid.item(1)).center()
            QTest.mouseMove(grid.viewport(), pos)
            QTest.qWait(150)
            self.assertFalse(jobs)
            QTest.qWait(450)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].request["name"], "second.txt")
            jobs[0].frame(b'{"text":"<b>literal excerpt</b>"}')
            excerpt = next(label for label in grid.findChildren(q.QLabel)
                           if label.text() == "<b>literal excerpt</b>")
            self.assertEqual(excerpt.textFormat(), q.Qt.PlainText)
            self.assertTrue(excerpt.isVisible())
            self.assertFalse(excerpt.parentWidget().geometry().intersects(grid.visualItemRect(grid.item(1))))
            self.assertEqual(grid.currentRow(), 0)
            self.assertEqual(self.w.current_path, str(self.root))
            QTest.mouseMove(grid.viewport(), grid.visualItemRect(grid.item(2)).center())
            self.assertFalse(excerpt.isVisible())
            jobs[0].frame(b'{"text":"late reply"}')
            self.assertFalse(excerpt.isVisible())
            app.sendEvent(grid.viewport(), q.QEvent(q.QEvent.Leave))
            QTest.qWait(600)
            self.assertEqual(len(jobs), 1)

    def test_grid_navigation_clears_the_hover_preview_under_a_stationary_pointer(self):
        for name in ("a.txt", "b.txt", "c.txt"):
            (self.root / name).write_text(name)
        record, jobs = self.record_jobs()
        with record:
            self.w.show_files([str(self.root)])
            app.processEvents()
            grid = self.w._shell.body()
            QTest.mouseMove(grid.viewport(), grid.visualItemRect(grid.item(2)).center())
            QTest.qWait(600)
            jobs[-1].frame(b'{"text":"excerpt from c"}')
            excerpt = next(label for label in grid.findChildren(q.QLabel)
                           if label.text() == "excerpt from c")
            self.assertTrue(excerpt.isVisible())
            QTest.keyClick(grid, q.Qt.Key_Right)
            self.assertEqual(grid.currentRow(), 1)
            self.assertFalse(excerpt.isVisible())
            jobs[-1].frame(b'{"text":"late result"}')
            self.assertFalse(excerpt.isVisible())

    def test_list_hover_skips_links_and_dismisses_on_scroll(self):
        for i in range(60):
            (self.root / f"sample{i}.txt").write_text("hello")
        (self.root / "link.txt").symlink_to("sample0.txt")
        self.w._folder_mode = "List"
        self.w.show_files([str(self.root)])
        app.processEvents()
        view = self.w._shell.body()
        for row in (0, 1):
            item = view.topLevelItem(row)
            rect = view.visualItemRect(item)
            QTest.mouseMove(view.viewport(), rect.center())
            QTest.qWait(600)
            labels = [l for l in view.findChildren(q.QLabel) if l.isVisible()]
            if row == 0:
                self.assertFalse(labels)
                continue
            self.assertTrue(labels)
            self.assertFalse(labels[0].parentWidget().geometry().intersects(rect))
            view.verticalScrollBar().setValue(2)
            self.assertFalse(any(l.isVisible() for l in labels))

    def test_tree_peek_shows_a_single_page_and_escape_keeps_the_folder(self):
        for name in ("a.pdf", "b.png", "c.mp4", "d.zip"):
            (self.root / name).write_bytes(b"sample")
        self.w._folder_mode = "Tree"
        self.w.show_files([str(self.root)])
        app.processEvents()
        view = self.w._shell.body()
        record, jobs = self.record_jobs()
        with record:
            for row, op in enumerate(("pdf", "image", "av_info", "archive")):
                pos = view.visualItemRect(view.topLevelItem(row)).center()
                QTest.mouseMove(view.viewport(), pos)
                QTest.qWait(600)
                self.assertEqual(len(jobs), row + 1)
                self.assertEqual(jobs[-1].request["op"], op)
                if op == "pdf":
                    self.assertEqual(jobs[-1].request["max_pages"], 1)
                if op == "archive":
                    jobs[-1].frame(b'{"entries":[["readme.txt", 4, 0]]}')
                    self.assertTrue(any(l.text() == "readme.txt" for l in view.findChildren(q.QLabel)))
                else:
                    buf = q.QImage(50, 30, q.QImage.Format_RGB32)
                    buf.fill(q.QColor("red"))
                    png = QBuffer()
                    png.open(QBuffer.WriteOnly)
                    buf.save(png, "PNG")
                    jobs[-1].frame(bytes(png.data()))
                    self.assertTrue(any(l.pixmap().toImage().pixelColor(0, 0).name() == "#ff0000"
                                        for l in view.findChildren(q.QLabel) if not l.pixmap().isNull()))
                QTest.keyClick(view, q.Qt.Key_Escape)
                self.assertTrue(view.isVisible())
                self.assertFalse(any(l.isVisible() for l in view.findChildren(q.QLabel)))

    def test_treemap_peek_follows_file_tiles_and_respects_the_preference(self):
        (self.root / "sample.txt").write_text("hover")
        self.w._folder_mode = "Treemap"
        for mode in ("on", "off"):
            with patch.dict(q.SETTINGS, hover_previews=mode):
                self.w.show_files([str(self.root)])
                app.processEvents()
                view = self.w._shell.body()
                view.set_sizes({"sample.txt": 5})
                view.grab()
                QTest.mouseMove(view, q.QPoint(1, 1))
                QTest.mouseMove(view, view.tiles[0][0].center())
                QTest.qWait(600)
                self.assertEqual(any(l.isVisible() and l.text() == "sample.txt"
                                     for l in view.findChildren(q.QLabel)), mode == "on")
                if mode == "on":
                    QTest.keyClick(self.w.focusWidget() or self.w, q.Qt.Key_Escape)
                    self.assertTrue(self.w.isVisible())
                    self.assertFalse(any(l.isVisible() for l in view.findChildren(q.QLabel)))

    def test_tree_filters_hidden_files_and_stops_at_nested_links(self):
        sub = self.root / "child"
        sub.mkdir()
        (sub / ".hidden").touch()
        (sub / "parent").symlink_to(self.root)
        (self.root / "alias").symlink_to(sub)
        with patch.dict(q.SETTINGS, show_hidden="off"):
            self.w._folder_mode = "Tree"
            self.w.show_files([str(self.root)])
            alias = self.w._shell.body().topLevelItem(0)
            self.assertEqual(alias.text(0), "alias")
            alias.setExpanded(True)
            self.assertEqual(alias.childCount(), 1)
            self.assertEqual(alias.child(0).text(0), "parent")
            self.assertEqual(alias.child(0).childCount(), 0)

    def test_folder_header_reorders_existing_and_expanded_entries(self):
        sub = self.root / "child"
        sub.mkdir()
        for parent in (self.root, sub):
            (parent / "a.txt").write_bytes(b"a" * 12)
            (parent / "b.txt").write_bytes(b"b")
        with patch.dict(q.SETTINGS, folder_sort="name", folder_mode="tree"):
            self.w._folder_mode = "Tree"
            self.w.show_files([str(self.root)])
            app.processEvents()
            view = self.w._folder_view
            header = view.header()
            self.assertEqual(view.topLevelItem(1).text(0), "a.txt")
            QTest.mouseClick(header.viewport(), q.Qt.LeftButton,
                             pos=q.QPoint(header.sectionViewportPosition(1) + 4, 8))
            folder = view.topLevelItem(0)
            self.assertEqual(folder.text(0), "child")
            folder.setExpanded(True)
            app.processEvents()
            self.assertEqual(view.topLevelItem(1).text(0), "b.txt")
            self.assertEqual(folder.child(0).text(0), "b.txt")
            self.assertFalse(folder.child(0).icon(0).isNull())

    def open_yaml(self):
        from qv.rendering import renderers

        with tempfile.TemporaryFile() as file:
            file.write(b"key: value")
            file.flush()
            return self.open("demo.yaml", renderers.json_tree(file.fileno(), name="demo.yaml"))

    def test_sidebar_order_and_overflow(self):
        with patch.dict(q.SETTINGS, action_order="Validate|Minify", disabled_actions="Copy File"):
            shell = self.open_yaml()
            buttons = shell.inspector.findChildren(q.QPushButton, "inspAction")
            labels = [b.text() for b in buttons]
            self.assertEqual(labels[:2], ["Validate", "Minify"])
            self.assertNotIn("Copy File", labels)
            self.assertIn("More Actions", labels)
            self.assertLessEqual(len(labels), 7)
            self.assertTrue(buttons[-1].menu().actions())

    def test_table_filter_and_column_copy(self):
        from qv.preview import file_tools

        table = q.QTableWidget(2, 1)
        table.setItem(0, 0, q.QTableWidgetItem("apple"))
        table.setItem(1, 0, q.QTableWidgetItem("lemon"))
        file_tools.filter_rows(table, "LEMON")
        self.assertTrue(table.isRowHidden(0))
        self.assertEqual(file_tools.column_text(table, 0), "lemon")
        file_tools.filter_rows(table, "")
        self.assertFalse(table.isRowHidden(0))

    def test_subtitle_timeline_follows_seek_and_selection(self):
        cues = [
            ["00:00:01,000", "00:00:02,000", "One"],
            ["00:00:03,000", "00:00:04,000", "Two"],
        ]
        shell = self.open("sample.srt", {"text": "sample", "cues": cues})
        seek = shell.findChild(q.QSlider, "cueTimeline")
        tree = shell.body().findChild(q.QTreeWidget)
        seek.setValue(3400)
        self.assertEqual(tree.currentItem().text(2), "Two")
        tree.setCurrentItem(tree.topLevelItem(0))
        self.assertEqual(seek.value(), 1000)
        shell.activate_mode("Source")
        self.assertTrue(seek.isHidden())

    def test_data_visualisations_keep_json_tree(self):
        from PySide6.QtWidgets import QTabWidget
        from tests.documents.test_expanded_previews import read

        for name, source, title in [
            (
                "walk.geojson",
                '{"type":"LineString","coordinates":[[1,2,10],[3,4,20]]}',
                "Map",
            ),
            (
                "capture.har",
                '{"log":{"entries":[{"startedDateTime":"2025-01-01T00:00:00Z","time":30,"request":{"url":"https://a.test/","method":"GET"},"response":{"status":200}}]}}',
                "Waterfall",
            ),
        ]:
            with self.subTest(name=name):
                shell = self.open(name, read(name, source))
                tabs = shell.body()
                self.assertIsInstance(tabs, QTabWidget)
                self.assertEqual(tabs.tabText(0), title)
                self.assertEqual(tabs.tabText(1), "Tree")
                if title == "Waterfall":
                    waterfall = tabs.widget(0)
                    self.assertGreaterEqual(
                        waterfall.viewport().width()
                        - waterfall.columnViewportPosition(4),
                        60,
                    )
                if title == "Map":
                    slider = tabs.findChild(q.QSlider, "elevationTracker")
                    slider.setValue(slider.maximum())
                    self.assertIn("20 m", slider.accessibleDescription())

    def test_reading_and_patch_views(self):
        from tests.documents.test_expanded_previews import read

        for name, source, title in [
            ("notes.rst", "Title\n=====\n\nBody", "Preview"),
            (
                "work.patch",
                "@@ -1 +1 @@\n-" + "old" * 100 + "\n+" + "new" * 100,
                "Changes",
            ),
        ]:
            shell = self.open(name, read(name, source))
            self.assertEqual(shell.body().tabText(0), title)
            self.assertEqual(shell.body().tabText(1), "Source")
            actions = dict(
                pair
                for group in self.w._file_actions(self.w.current_path)
                for pair in group
            )
            self.assertIn("Edit Inline", actions)
            self.assertIn("Copy Contents", actions)
            self.w._toggle_source_if_any()
            self.assertEqual(shell.body().currentIndex(), 1)
            self.w._toggle_source_if_any()
            self.assertEqual(shell.body().currentIndex(), 0)
            if title == "Changes":
                table = shell.body().widget(0)
                self.assertGreaterEqual(
                    table.viewport().width() - table.columnViewportPosition(3), 80
                )
                self.assertNotEqual(
                    shell.body().widget(0).item(0, 1).background(),
                    shell.body().widget(0).item(0, 3).background(),
                )

    def test_textbundle_folder_uses_reader_and_never_follows_outside_note(self):
        from qv.documents import extra_formats

        note = self.root / "sample.textbundle"
        note.mkdir()
        (note / "text.md").write_text("# Title")
        self.assertEqual(self.w.classify(str(note))[0], "extra")
        fd = os.open(note, os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        self.assertIn("<h1", extra_formats.decode(fd, {"name": note.name})["html"])
        (note / "text.md").unlink()
        (note / "text.md").symlink_to(self.root / "secret")
        (self.root / "secret").write_text("private")
        with self.assertRaises(OSError):
            extra_formats.decode(fd, {"name": note.name})

    def test_extension_sizes_include_nested_files(self):
        (self.root / "one.txt").write_bytes(b"abc")
        (self.root / "nested").mkdir()
        (self.root / "nested" / "two.TXT").write_bytes(b"de")
        scan = q.FolderScanner(str(self.root))
        result = {}
        scan.done.connect(result.update)
        scan.run()
        self.assertEqual(result["extensions"][".txt"], (5, 2))

    def test_largest_archive_members_and_ratio(self):
        shell = self.open(
            "test.zip",
            {
                "entries": [["small", 2, False, 1], ["big", 1000, False, 10]],
                "total": 1002,
            },
        )
        labels = [label.text() for label in shell.inspector.findChildren(q.QLabel)]
        self.assertIn("Largest Files", labels)
        names = [
            label.accessibleName() for label in shell.inspector.findChildren(q.QLabel)
        ]
        self.assertLess(names.index("big"), names.index("small"))
        self.assertIn("Ratio", labels)

    def test_rotation_with_assimp_and_optional_creative_apps(self):
        from qv.artcraft import craft

        with (
            patch.object(craft, "installed", return_value=True),
            patch.object(craft.os, "access", return_value=True),
        ):
            for ext in ("glb", "gltf", "fbx", "3mf"):
                self.assertEqual(craft.renderer("sample." + ext, q.SETTINGS), "builtin")

    def test_packaged_artwork_allows_archive_browsing(self):
        path = self.root / "art.procreate"
        path.touch()
        self.w.show_files([str(path)])
        self.w._display_image(str(path), q.QPixmap(32, 32), "32×32")
        actions = dict(
            pair for group in self.w._file_actions(str(path)) for pair in group
        )
        actions["Package Details"]()
        self.assertEqual(self.w._render_job.request["op"], "extra")
        self.w._render_job.frame(
            b'{"kind":"Procreate","headers":["File"],"rows":[["data"]]}'
        )
        actions = dict(
            pair
            for group in self.w._file_actions(self.w.current_path)
            for pair in group
        )
        actions["Browse Archive"]()
        self.assertEqual(self.w._render_job.request["op"], "archive")

    def test_new_readers_in_engine_scan(self):
        from qv.preview.engines import engine_groups, install_help

        engines = engine_groups(self.root)
        names = set().union(*engines.values())
        self.assertTrue(
            {"Assimp", "Fontconfig", "JSON5", "Docutils", "pylatexenc"} <= names
        )
        self.assertIn("install.sh", install_help(["Docutils", "pylatexenc", "JSON5"]))

    def test_extra_format_routing(self):
        for name in ("data.sqlite", "font.ttf", "demo.ipynb", "walk.gpx", "ride.tcx", "trail.kml", "tour.kmz"):
            (self.root / name).touch()
            self.assertEqual(self.w.classify(str(self.root / name))[0], "extra")

    def test_failed_export_reports_reason_without_private_staging_path(self):
        from qv.preview import file_tools

        target = self.root / "removed" / "copy.txt"
        with (
            patch("qv.preview.file_tools.QFileDialog.getSaveFileName", return_value=(str(target), "")),
            patch.object(self.w, "notify") as notify,
        ):
            self.assertFalse(file_tools.save_copy(self.w, str(self.root / "image.png"), "copy.txt", b"data"))
        notify.assert_called_once_with(f"Save failed — {os.strerror(errno.ENOENT)}", "failure")

    def test_exports_never_replace_existing_files(self):
        from qv.preview import file_tools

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

    def test_treemap_can_draw_an_aggregate_larger_than_all_named_tiles(self):
        view = q.navigation.TreeMap(self.fail, self.w.theme)
        self.addCleanup(view.deleteLater)
        view.resize(1024, 768)
        view.set_sizes({str(i): 1 for i in range(161)})
        view.grab()
        self.assertEqual(len(view.tiles), 81)
        self.assertEqual([size for _, name, size in view.tiles if name is None], ["81 bytes"])

    def test_reopened_folder_ignores_a_queued_scan_from_a_destroyed_sender(self):
        from threading import Thread
        path = self.root / "file"
        path.write_bytes(b"123")
        self.w._folder_mode = "Treemap"
        with patch.object(q, "QThreadPool") as pool:
            self.w.show_files([str(self.root)])
            old = pool.globalInstance().start.call_args.args[0]
            thread = Thread(target=old)
            thread.start()
            thread.join()
            old.__self__.deleteLater()
            app.sendPostedEvents(None, q.QEvent.DeferredDelete)
            path.write_bytes(b"12345678")
            self.w.show_files([str(self.root)])
            app.processEvents()
            pool.globalInstance().start.call_args.args[0]()
            self.assertEqual(self.w._shell.body().sizes, [(8, "file")])

    def test_treemap_sizes_include_nested_files_and_obey_hidden_preference(self):
        folder = self.root / "dir"
        folder.mkdir()
        (folder / "photo").write_bytes(b"123")
        (self.root / ".hidden").write_bytes(b"12345")
        with patch.dict(q.SETTINGS, show_hidden="on"):
            self.w._folder_mode = "Treemap"
            with patch.object(q, "QThreadPool") as pool:
                self.w.show_files([str(self.root)])
                pool.globalInstance().start.call_args.args[0]()
            view = self.w._shell.body()
            self.assertEqual(view.sizes, [(5, ".hidden"), (3, "dir")])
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
        shell = self.open_yaml()
        next(b for b in shell.inspector.findChildren(q.QPushButton) if b.text() == "Minify").click()
        task = self.w._action_job
        self.assertEqual(task.request["action"], "Minify")
        self.open("else.py")
        with patch("qv.preview.file_tools.save_copy") as save:
            task.frame(b"late")
            task.done(True, "")
            save.assert_not_called()

    def test_search_reveals_notebook_text(self):
        from PySide6.QtWidgets import QTextBrowser

        from qv.preview import navigation

        view = QTextBrowser()
        view.setPlainText("Heading\nSample cell")
        navigation.reveal(view, next(navigation.matches(view, "Sample")))
        self.assertEqual(view.textCursor().selectedText(), "Sample")


if __name__ == "__main__":
    unittest.main()
