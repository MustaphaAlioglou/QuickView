"""Observable navigation and rendering behavior with controlled worker replies."""
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
from PySide6.QtWidgets import QMenu, QAbstractButton
from PySide6.QtGui import QImage
from PySide6.QtCore import QBuffer, QIODevice

from qv.app import window as q
from tests.support.qt import Job, app


class WorkerLifetime(unittest.TestCase):
    def test_queued_failure_does_not_outlive_its_preview(self):
        from unittest.mock import Mock
        pool, done = Mock(), Mock()
        pool.take.return_value = None
        owner = q.QObject()
        q.SandboxJob(pool, "missing", {}, None, done, owner)
        owner.deleteLater()
        app.sendPostedEvents(None, q.QEvent.DeferredDelete)
        app.processEvents()
        done.assert_not_called()


class Navigation(unittest.TestCase):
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

    def file(self, name, data="sample"):
        path = self.root / name
        path.write_text(data)
        return str(path)

    def test_image_zoom_can_pan_and_fit_again(self):
        w = self.w
        path = self.file("picture.png")
        w.show_files([path])
        w._display_image(path, q.QPixmap(400, 300), "400×300")
        app.processEvents()
        shell = w._shell
        view = shell.body()
        zoom = shell.status.findChild(q.QSlider)
        self.assertIsNotNone(zoom)
        self.assertGreater(zoom.x(), shell.status.width() // 2)
        zoom.setValue(400)
        app.processEvents()
        self.assertEqual(view.transform().m11(), 4)
        self.assertGreater(view.horizontalScrollBar().maximum(), 0)
        view.horizontalScrollBar().setValue(250)
        center = view.mapToScene(view.viewport().rect().center())
        zoom.setValue(500)
        self.assertLess((view.mapToScene(view.viewport().rect().center()) - center).manhattanLength(), 1)
        next(b for b in shell.status.findChildren(QAbstractButton) if b.text() == "Fit").click()
        app.processEvents()
        self.assertEqual(view.horizontalScrollBar().maximum(), 0)
        self.assertEqual(view.verticalScrollBar().maximum(), 0)
        self.assertEqual(zoom.value(), round(view.transform().m11() * 100))

    def test_svg_zoom_gets_one_sharper_frame_and_ignores_it_after_navigation(self):
        w = self.w
        path = self.file("icon.svg")
        w.show_files([path])
        w._display_image(path, q.QPixmap(64, 64), "64×64")
        zoom = w._shell.status.findChild(q.QSlider)
        zoom.setValue(300)
        job = w._render_job
        self.assertIsNotNone(job)
        self.assertGreaterEqual(job.request["max_w"], 512)
        zoom.setValue(450)
        self.assertIs(w._render_job, job)
        w.show_files([self.file("next.txt")])
        app.sendPostedEvents(None, q.QEvent.DeferredDelete)
        job.frame(b"late")
        job.done(True, "")
        self.assertEqual(w._render_job.request["op"], "text")

    def test_image_actions_reveal_the_image_from_histogram(self):
        w = self.w
        path = self.file("red.png")
        w.show_files([path])
        w._display_image(path, q.QPixmap(64, 64), "64×64")
        shell = w._shell
        w.selection.append(self.file("blue.png"))
        for label in ("Compare Images", "Change Background", "Copy Colour"):
            with self.subTest(label=label), patch(
                "qv.images.tools.QInputDialog.getItem", return_value=("White", True)
            ):
                shell.activate_mode("Histogram")
                dict(q.image_tools.actions(w, path))[label]()
                self.assertFalse(shell.body().isHidden())
                self.assertEqual(shell.current_mode, "Image")
        self.assertEqual(shell.body().viewport().cursor().shape(), q.Qt.CrossCursor)

    def test_filmstrip_keeps_folder_history_and_visible_hidden_images(self):
        a = self.file("a.png")
        hidden = self.file(".hidden.png")
        w = self.w
        with patch.dict(q.SETTINGS, show_hidden="on", image_filmstrip=True):
            w.show_files([str(self.root)])
            w._folder_view.setCurrentRow(1)
            w.open_externally()
            self.assertEqual(w.current_path, a)
            w._display_image(a, q.QPixmap(64, 64), "64×64")
            strip = w._shell.image_tools.strip
            self.assertIsNotNone(strip)
            strip.itemClicked.emit(strip.item(0))
            self.assertEqual(w.current_path, hidden)
            w.go_back()
            self.assertEqual(w.current_path, str(self.root))
            self.assertEqual(w._folder_view.currentItem().text(), ".hidden.png")

    def test_filmstrip_stays_in_single_view_for_a_pair(self):
        pair = [self.file("a.png"), self.file("b.png")]
        w = self.w
        with patch.dict(q.SETTINGS, smart_compare="on", image_filmstrip=True):
            w.show_files(pair)
            next(b for b in w._shell.findChildren(QAbstractButton) if b.text() == "Single").click()
            w._display_image(pair[0], q.QPixmap(64, 64), "64×64")
            strip = w._shell.image_tools.strip
            zoom = w._shell.status.findChild(q.QSlider)
            zoom.setValue(250)
            strip.itemClicked.emit(strip.item(0))
            self.assertIsNotNone(w._shell)
            self.assertEqual(w._shell.status.findChild(q.QSlider).value(), 250)
            strip.itemClicked.emit(strip.item(1))
            self.assertEqual(w.current_path, pair[1])
            self.assertEqual(w.current_kind, "image")
            w.step_sibling(-1)
            self.assertEqual(w.current_path, pair[0])

    def test_animated_image_keeps_zoom_between_frames(self):
        w = self.w
        path = self.file("movie.gif")
        w.show_files([path])
        frames = [(q.QPixmap(64, 48), 1000) for _ in range(2)]
        w._begin_anim(path, {"frames": frames})
        app.processEvents()
        zoom = w.panel.findChild(q.QSlider)
        self.assertIsNotNone(zoom)
        zoom.setValue(250)
        w.anim_timer.timeout.emit()
        self.assertEqual(w._shell.body().transform().m11(), 2.5)
        self.assertEqual(w._shell.body().item.pixmap().cacheKey(), frames[1][0].cacheKey())

    def test_folder_scan_data_is_released_on_dismissal_or_navigation(self):
        import weakref

        class Sizes(dict):
            pass

        target = self.file("item.txt")
        w = self.w
        for leave in (w.dismiss, lambda: w.show_files([target])):
            with patch.object(q, "QThreadPool"):
                w.show_files([str(self.root)])
            sizes = Sizes({"item.txt": 6})
            reference = weakref.ref(sizes)
            w._folder_scan.done.emit(dict(path=str(self.root), sizes=sizes, total=6,
                                          complete=True, folders=0, by_cat={}, largest=[], newest=[]))
            del sizes
            leave()
            app.sendPostedEvents(None, q.QEvent.DeferredDelete)
            self.assertIsNone(reference())

    def test_folder_zoom_keeps_selection_and_expanded_tree(self):
        self.file("sample.jpg")
        (self.root / "sub").mkdir()
        self.file("sub/item.txt")
        w = self.w
        path = str(self.root)
        w.show_files([path])
        app.processEvents()
        shell = w._shell
        zoom = shell.status.findChild(q.QSlider)
        self.assertIsNotNone(zoom)
        grid = shell.body()
        # A smaller last thumbnail must not dictate the size of every cell.
        grid.item(1).setIcon(q.QIcon(q.QPixmap(64, 64)))
        grid.setCurrentRow(1)
        size = grid.gridSize()
        zoom.setValue(150)
        app.processEvents()
        self.assertGreater(grid.gridSize().width(), size.width())
        self.assertGreater(grid.visualItemRect(grid.item(0)).height(), grid.iconSize().height())
        self.assertEqual(grid.iconSize().width(), 168)
        self.assertGreaterEqual(w._thumb_job.request["size"], 168)
        self.assertEqual(grid.currentRow(), 1)
        for mode in ("List", "Tree"):
            w._set_folder_mode(path, mode)
            app.processEvents()
            view = shell.body()
            first = view.topLevelItem(0)
            if mode == "Tree":
                first.setExpanded(True)
                view.setCurrentItem(first.child(0))
            selected = view.currentItem()
            height = view.visualItemRect(first).height()
            zoom.setValue(75)
            app.processEvents()
            self.assertLess(view.visualItemRect(first).height(), height)
            self.assertIs(view.currentItem(), selected)
            if mode == "Tree":
                self.assertTrue(first.isExpanded())
            zoom.setValue(150)
        w._set_folder_mode(path, "Grid")
        self.assertEqual(shell.body().iconSize().width(), 168)
        next(b for b in shell.status.findChildren(QAbstractButton) if b.text() == "Reset").click()
        self.assertEqual(shell.body().gridSize(), size)

    def test_kde_settings_and_empty_files_are_readable(self):
        w = self.w
        w.show_files([self.file("konsolerc", "[Desktop Entry]\nDefaultProfile=rd.profile")])
        self.assertEqual(w.current_kind, "text")
        self.assertEqual(w._render_job.request["op"], "text")
        w._render_job.frame(b'{"text":"Name=Example","styles":["#abcdef"],"spans":[[0,4,0]]}')
        edit = w._code_view
        cursor = edit.textCursor()
        cursor.setPosition(2)
        for label in ("Source", "Formatted"):
            next(b for b in w._shell.findChildren(QAbstractButton) if b.text() == label).click()
            self.assertEqual(cursor.charFormat().foreground().color().name() == "#abcdef", label == "Formatted")
            self.assertEqual(edit.toPlainText(), "Name=Example")
        w.show_files([self.file("kwinrulesrc", "")])
        self.assertEqual(w.current_kind, "text")
        self.assertEqual(w._render_job.request["op"], "text")
        w._render_job.frame(b'{"text":""}')
        self.assertTrue(any("empty" in label.text().lower() for label in w._shell.findChildren(q.QLabel)))

    def test_sidebar_actions_match_file_and_open_with_is_lazy(self):
        w = self.w
        path = self.file("i" * 45 + ".png")
        with patch.object(w, "_apps_for", return_value=[]) as apps, patch.object(w, "_copy_image") as copy:
            w.show_files([path])
            w._display_image(path, q.QPixmap(80, 80), "80 × 80")
            inspector = w._shell.inspector
            inspector.setVerticalScrollBarPolicy(q.Qt.ScrollBarAlwaysOn)
            inspector.show()
            app.processEvents()
            self.assertLessEqual(inspector.widget().width(), inspector.viewport().width())
            buttons = {b.text(): b for b in w._shell.inspector.findChildren(QAbstractButton)}
            self.assertIn("Copy Image", buttons)
            self.assertIn("Copy File", buttons)
            self.assertNotIn("Edit Text", buttons)
            buttons["Copy Image"].click()
            copy.assert_called_once_with(path)
            apps.assert_not_called()
            buttons["Open With"].menu().aboutToShow.emit()
            apps.assert_called_once_with(path)
        w.show_files([self.file("a.txt")])
        w._render_job.frame(b'{"text":"sample"}')
        buttons = {b.text() for b in w._shell.inspector.findChildren(QAbstractButton)}
        self.assertNotIn("Copy Image", buttons)
        self.assertIn("Copy Contents", buttons)

    def test_sidebar_keeps_dates_and_actions_inside_the_scroll_area(self):
        w = self.w
        w.show_files([self.file("a.txt")])
        w._render_job.frame(b'{"text":"hello"}')
        side = w._shell.inspector
        side.items([(q.QIcon(), "05 - Straight to Jail.mp3", "Dec 10, 10:34 PM", None)] * 10)
        side.kv("Long Property Name", "Long metadata value" * 10)
        side.show()
        for _ in range(3):
            app.processEvents()
        self.assertLessEqual(side.widget().width(), side.viewport().width())
        date = next(l for l in side.findChildren(q.QLabel) if l.text() == "Dec 10, 10:34 PM")
        self.assertGreaterEqual(date.width(), date.sizeHint().width())

    def test_svg_image_and_reopened_source_use_the_same_size(self):
        w = self.w
        path = self.file("small.svg", "<svg/>")
        w.show_files([path])
        w._display_image(path, q.QPixmap(64, 64), "64 × 64")
        size = w._panel_size
        w._toggle_source_if_any()
        w.dismiss()
        w.show_files([path])
        w._render_job.frame(b'{"text":"<svg/>","lexer":"XML"}')
        self.assertEqual(size, w._panel_size)

    def test_svg_switches_to_source_without_affecting_other_images(self):
        w = self.w
        path = self.file("logo.svg", '<svg xmlns="http://www.w3.org/2000/svg"/>')
        w.show_files([path])
        self.assertEqual(w._render_job.request["op"], "image")
        w._display_image(path, q.QPixmap(64, 64), "64 × 64")
        buttons = {b.text(): b for b in w._shell.findChildren(QAbstractButton)}
        self.assertIn("Source", buttons)
        buttons["Source"].click()
        self.assertEqual(w._render_job.request["op"], "text")
        w._render_job.frame(b'{"text":"<svg/>","lexer":"XML"}')
        self.assertEqual(w._code_view.toPlainText(), "<svg/>")
        w._toggle_source_if_any()
        self.assertEqual(w._render_job.request["op"], "image")
        w._toggle_source_if_any()
        w.show_files([self.file("other.png")])
        self.assertEqual(w._render_job.request["op"], "image")

    def test_app_bundle_links_to_formatted_info_without_running_it(self):
        appdir = self.root / "Example.app"
        (appdir / "Contents").mkdir(parents=True)
        info = appdir / "Contents" / "Info.plist"
        info.write_text("<plist><string>Demo</string></plist>")
        w = self.w
        w.show_files([str(appdir)])
        buttons = {b.text(): b for b in w._shell.inspector.findChildren(QAbstractButton)}
        self.assertIn("Bundle Info", buttons)
        buttons["Bundle Info"].click()
        self.assertEqual(w.current_path, str(info))
        self.assertEqual(w._render_job.request["op"], "json")
        w._toggle_source_if_any()
        self.assertEqual(w._render_job.request["op"], "text")

    def test_shiki_only_runs_when_selected_and_reports_the_actual_engine(self):
        w = self.w
        path = self.file("sample.py", "print(42)")
        with patch.dict(q.SETTINGS, highlighter="pygments"):
            w.show_files([path])
            self.assertFalse(w._render_job.request.get("shiki_theme"))
        with patch.dict(q.SETTINGS, highlighter="shiki", shiki_theme="nord"):
            w.show_files([self.file("other.py")])
            job = w._render_job
            self.assertEqual(job.request["shiki_theme"], "nord")
            job.frame(b'{"text":"print(42)", "lexer":"Python", "engine":"Pygments"}')
            labels = [item.text() for item in w._shell.status.findChildren(q.QLabel)]
            self.assertIn("Pygments", labels)

    def test_late_colours_preserve_selection_scroll_and_plain_source(self):
        import json
        w = self.w
        w.show_files([self.file("long.py")])
        job = w._render_job
        text = "def foo():\n    pass\n" * 200
        job.frame(json.dumps({"text": text, "lexer": "Python", "engine": "pending"}).encode())
        app.processEvents()
        edit = w._code_view
        cursor = edit.textCursor()
        cursor.setPosition(0)
        cursor.setPosition(3, q.QTextCursor.KeepAnchor)
        edit.setTextCursor(cursor)
        edit.verticalScrollBar().setValue(35)
        w._toggle_source_if_any()
        job.frame(b'{"engine":"Shiki","styles":["#12ab34"],"spans":[[0,3,0]]}')
        self.assertIs(w._code_view, edit)
        self.assertEqual(edit.textCursor().selectedText(), "def")
        self.assertEqual(edit.verticalScrollBar().value(), 35)
        self.assertNotEqual(cursor.charFormat().foreground().color().name(), "#12ab34")
        w._toggle_source_if_any()
        self.assertEqual(cursor.charFormat().foreground().color().name(), "#12ab34")

    def test_interrupted_shiki_preview_still_shows_readable_text(self):
        w = self.w
        w.show_files([self.file("example.py")])
        job = w._render_job
        job.frame('{"text":"pass","lexer":"Python","engine":"pending"}'.encode())
        job.frame(b'{"engine":"Shiki","styles":[{}],"spans":[["bad",4,0]]}')
        job.done(False, "interrupted")
        app.sendPostedEvents(None, q.QEvent.DeferredDelete)
        self.assertEqual(w._code_view.toPlainText(), "pass")
        labels = [item.text() for item in w._shell.status.findChildren(q.QLabel)]
        self.assertNotIn("Highlighting…", labels)
        self.assertNotIn("Shiki", labels)

    def test_subtitle_cues_switch_to_source(self):
        w = self.w
        for ext in ("srt", "vtt", "ass", "ssa"):
            w.show_files([self.file("captions." + ext)])
            self.assertEqual(w.current_kind, "text")
            w._render_job.frame(b'{"text":"raw", "cues":[["00:00:01,000","00:00:02,100","Hello"]]}')
            tree = w._shell.findChild(q.QTreeWidget)
            self.assertEqual(tree.topLevelItem(0).text(2), "Hello")
            app.processEvents()
            self.assertGreaterEqual(tree.columnWidth(0), tree.fontMetrics().horizontalAdvance("00:00:01,000") + 12)
            w._toggle_source_if_any()
            app.processEvents()
            self.assertTrue(w._code_view.isVisible())
            self.assertEqual(w._code_view.toPlainText(), "raw")

    def test_binary_tree_switches_to_bounded_hex_source(self):
        w = self.w
        for ext in ("gguf", "safetensors", "npy", "npz"):
            path = self.file("data." + ext, "data")
            w.show_files([path])
            self.assertEqual(w._render_job.request["op"], "json")
            self.assertEqual(w._render_job.request["name"], "data." + ext)
            w._toggle_source_if_any()
            from qv.rendering import renderers
            import json
            job = w._render_job
            self.assertEqual(job.request["op"], "text")
            doc = renderers.highlight_text(path, job.request["name"], job.request["limit"])
            job.frame(json.dumps(doc).encode())
            self.assertIn("64 61 74 61", w._code_view.toPlainText())
            w._toggle_source_if_any()

    def test_artwork_reaches_image_decoder_even_when_it_is_a_zip(self):
        for ext in "qoi x3f sketch procreate kra ora dwg dwf dwfx".split():
            with self.subTest(ext=ext):
                self.assertEqual(self.w.classify(self.file("art." + ext, "PK\003\004"))[0], "image")

    def test_design_thumbnail_is_not_offered_as_wallpaper_or_raw_image(self):
        w = self.w
        path = self.file("drawing.dwg")
        w.show_files([path])
        w._display_image(path, q.QPixmap(64, 64), "64 × 64")
        labels = {b.text() for b in w._shell.inspector.findChildren(QAbstractButton)}
        self.assertNotIn("Set Wallpaper", labels)
        self.assertNotIn("Copy Image", labels)
        self.assertIn("Copy File", labels)

    def test_matroska_and_webm(self):
        for ext in ("mkv", "mk3d", "webm", "mka"):
            self.assertEqual(self.w.classify(self.file("a." + ext))[0],
                             "audio" if ext == "mka" else "video")

    def test_packages_and_compressed_files_open_in_archive_browser(self):
        for ext in "zip tar gz tgz bz2 tbz tbz2 xz txz 7z rar jar war apk aab ipa".split():
            with self.subTest(ext=ext):
                self.assertEqual(self.w.classify(self.file("inside." + ext))[0], "archive")

    def archive_listing(self, *names):
        job = self.w._render_job
        self.assertEqual(job.request["op"], "archive")
        job.frame(json.dumps({"entries": [[name] for name in names]}).encode())
        job.done(True, "")
        app.processEvents()
        return self.w._shell.body()

    def extract(self, name, data):
        job = self.w._render_job
        self.assertEqual(job.request.get("member"), name)
        job.frame(data)
        job.done(True, "")
        return Path(self.w.current_path)

    def test_back_twice_from_nested_archive_restores_both_selections(self):
        w = self.w
        outer = self.file("outer.zip")
        w.show_files([outer])
        tree = self.archive_listing("a.txt", "inner.zip")
        tree.setCurrentItem(tree.topLevelItem(1))
        w.open_externally()
        inner = self.extract("inner.zip", b"inner")
        tree = self.archive_listing("b.txt", "leaf.txt")
        tree.setCurrentItem(tree.topLevelItem(1))
        w.open_externally()
        leaf = self.extract("leaf.txt", b"leaf")
        self.assertEqual(w.archive_origin(str(leaf)), outer)
        w.go_back()
        self.assertEqual(w.current_path, str(inner))
        self.assertTrue(inner.is_file())
        self.assertFalse(leaf.exists())
        tree = self.archive_listing("b.txt", "leaf.txt")
        self.assertEqual(tree.currentItem().text(0), "leaf.txt")
        self.assertTrue(w.titlebar.back_btn.isVisible())
        w.go_back()
        self.assertEqual(w.current_path, outer)
        self.assertEqual(w.archive_origin(outer), outer)
        self.assertFalse(inner.exists())
        tree = self.archive_listing("a.txt", "inner.zip")
        self.assertEqual(tree.currentItem().text(0), "inner.zip")
        self.assertFalse(w.titlebar.back_btn.isVisible())

    def test_archive_modes_retain_selected_member_and_clear_old_search(self):
        w = self.w
        w.show_files([self.file("outer.zip")])
        self.archive_listing("a.txt", "folder/b.txt")
        w.open_find()
        w._find_input.setText("b.txt")
        for mode in ("Flat List", "Tree"):
            w._shell.activate_mode(mode)
            self.assertEqual(w._archive_tree.currentItem().data(0, q.Qt.UserRole), "folder/b.txt")
            self.assertTrue(w._find_bar.isHidden())
        app.processEvents()
        w.open_externally()
        self.assertEqual(w._render_job.request["member"], "folder/b.txt")

    def test_document_search_ignores_superseded_and_closed_queries(self):
        w = self.w
        path = self.file("sample.pdf")
        w.show_files([path])
        w._pdf_begin_view(path, 1, [(320, 480)])
        w.open_find()

        def search(term):
            w._find_input.setText(term)
            w._find_input.returnPressed.emit()
            return w._find_job

        first = search("first")
        second = search("second")
        second.frame(b'{"matches":[{"page":0,"rects":[[1,1,3,4]]}]}')
        second.done(True, "")
        first.frame(b'{"matches":[]}')
        first.done(True, "")
        self.assertEqual(w._find_label.text(), "1 / 1")
        w._find_input.clear()
        self.assertEqual(w._find_label.text(), "")
        third = search("third")
        w.close_find()
        third.frame(b'{"matches":[]}')
        third.done(True, "")
        self.assertEqual(w._find_label.text(), "")

    def test_nested_archive_steps_in_each_listing_order_and_releases_old_copies(self):
        w = self.w
        w.show_files([self.file("outer.zip")])
        tree = self.archive_listing("z.txt", "inner.zip", "a.txt")
        tree.sortItems(0, q.Qt.DescendingOrder)
        tree.setCurrentItem(tree.topLevelItem(1))
        w.open_externally()
        inner = self.extract("inner.zip", b"inner")
        self.archive_listing("b.txt", "c.txt")
        w.open_externally()
        first = self.extract("b.txt", b"first")
        w.step_sibling(1)
        second = self.extract("c.txt", b"second")
        self.assertFalse(first.exists())
        self.assertTrue(inner.is_file())
        w.go_back()
        self.assertFalse(second.exists())
        self.archive_listing("b.txt", "c.txt")
        w.step_sibling(1)
        last = self.extract("a.txt", b"last")
        self.assertFalse(inner.exists())
        w.dismiss()
        self.assertFalse(last.exists())

    def test_opening_nested_file_externally_keeps_only_handed_off_copy(self):
        w = self.w
        w.show_files([self.file("outer.zip")])
        self.archive_listing("inner.zip")
        w._member_dir = tempfile.mkdtemp(dir=self.root)
        w.open_externally()
        inner = self.extract("inner.zip", b"inner")
        saved = inner.with_name("saved.txt")
        saved.write_text("saved")
        self.archive_listing("leaf.txt")
        w.open_externally()
        leaf = self.extract("leaf.txt", b"leaf")
        with patch.dict(q.SETTINGS, open_mode="default"), patch.object(
            q.QDesktopServices, "openUrl", return_value=True
        ) as opened:
            w.open_externally()
        self.assertEqual(opened.call_args.args[0].toLocalFile(), str(leaf))
        self.assertFalse(w.isVisible())
        self.assertFalse(inner.exists())
        self.assertEqual(leaf.read_bytes(), b"leaf")
        self.assertEqual(saved.read_text(), "saved")

    def test_dismiss_after_failed_nested_write_removes_temporary_directories(self):
        w = self.w
        w.show_files([self.file("outer.zip")])
        self.archive_listing("inner.zip")
        w.open_externally()
        inner = self.extract("inner.zip", b"inner")
        self.archive_listing("x" * 300)
        w.open_externally()
        job = w._render_job
        job.frame(b"too long a filename")
        with self.assertLogs(q.log, "WARNING"):
            job.done(True, "")
        self.assertEqual(w.current_path, str(inner))
        w.dismiss()
        self.assertFalse(inner.parent.parent.exists())

    def test_dismiss_clears_interrupted_archive_return(self):
        w = self.w
        archive = self.file("outer.zip")
        w.show_files([archive])
        tree = self.archive_listing("a.txt", "b.txt")
        tree.setCurrentItem(tree.topLevelItem(1))
        w.open_externally()
        self.extract("b.txt", b"second")
        w.go_back()
        w.dismiss()
        w.show_files([archive])
        tree = self.archive_listing("a.txt", "b.txt")
        self.assertEqual(tree.currentItem().text(0), "a.txt")

    def test_copy_path_keeps_a_nested_member_after_back(self):
        class Menu(QMenu):
            def exec(self, *args):
                next(a for a in self.actions() if a.text() == "Copy Path").trigger()

        self.addCleanup(app.clipboard().clear)
        w = self.w
        outer = self.file("outer.zip")
        for location in ("sidebar", "menu"):
            with self.subTest(location=location):
                w.show_files([outer])
                w._member_dir = tempfile.mkdtemp(dir=self.root)
                for name in ("inner.zip", "leaf.txt"):
                    self.archive_listing(name)
                    w.open_externally()
                    leaf = self.extract(name, b"leaf")
                w._render_job.frame(b'{"text":"leaf"}')
                if location == "sidebar":
                    w._shell.inspector.findChild(QAbstractButton, "inspCopy").click()
                else:
                    with patch.object(q, "QMenu", Menu):
                        w.show_options_menu()
                self.assertEqual(app.clipboard().text(), str(leaf))
                w.go_back()
                w.dismiss()
                copied = Path(app.clipboard().text())
                self.assertTrue(copied.is_file())
                self.assertEqual(copied.read_bytes(), b"leaf")

    def test_copy_keeps_archive_navigation_and_only_the_handed_off_file(self):
        w = self.w
        archive = self.file("a.zip")
        w.show_files([archive])
        self.archive_listing("a.txt", "b.txt")
        w._member_dir = tempfile.mkdtemp(dir=self.root)
        w.open_externally()
        first = self.extract("a.txt", b"hello")
        self.addCleanup(app.clipboard().clear)
        w._copy_file(str(first))
        url = app.clipboard().mimeData().urls()[0]
        w.step_sibling(1)
        second = self.extract("b.txt", b"next")
        self.assertEqual(second.read_bytes(), b"next")
        w.go_back()
        self.assertEqual(w.current_path, archive)
        w.dismiss()
        self.assertFalse(second.exists())
        self.assertEqual(Path(url.toLocalFile()).read_bytes(), b"hello")

    def test_step_keeps_folder_and_returns_to_current_child(self):
        a, b = self.file("a.txt"), self.file("b.txt")
        w = self.w
        w._folder_mode = "List"
        w.show_files([str(self.root)])
        size = w.panel.size()
        w.open_externally()
        self.assertEqual(w.current_path, a)
        w.step_sibling(1)
        self.assertEqual(w.current_path, b)
        self.assertTrue(w.titlebar.back_btn.isVisible())
        self.assertEqual(w.panel.size(), size)
        w.go_back()
        self.assertEqual(w.current_path, str(self.root))
        self.assertEqual(w._folder_view.currentItem().text(0), "b.txt")
        w.show_files([a])
        self.assertFalse(w.titlebar.back_btn.isVisible())

    def test_back_from_archive_member_returns_through_nested_folders(self):
        sub = self.root / "sub"
        sub.mkdir()
        archive = self.file("sub/data.zip")
        w = self.w
        w.show_files([str(self.root)])
        w.open_externally()
        app.processEvents()
        self.assertEqual(w.current_path, str(sub))
        w.open_externally()
        self.archive_listing("file.txt")
        w.open_externally()
        self.extract("file.txt", b"hello")
        for target in (archive, str(sub), str(self.root)):
            self.assertTrue(w.titlebar.back_btn.isVisible())
            w.titlebar.back_btn.click()
            self.assertEqual(w.current_path, target)
        self.assertFalse(w.titlebar.back_btn.isVisible())

    def test_switching_folder_modes_keeps_selected_file(self):
        self.file("a.txt")
        selected = self.file("b.txt")
        w = self.w
        w.show_files([str(self.root)])
        w._folder_view.setCurrentRow(1)
        for mode in ("List", "Tree", "Treemap", "Grid"):
            w._shell.activate_mode(mode)
            if mode != "Treemap":
                self.assertEqual(w._folder_item_path(w._folder_view.currentItem()), selected)
        app.processEvents()
        w.open_externally()
        self.assertEqual(w.current_path, selected)

    def test_sibling_navigation_respects_show_hidden(self):
        hidden = self.file(".hidden.txt")
        a, b = self.file("a.txt"), self.file("b.txt")
        for setting, first in (("on", hidden), ("off", a)):
            with self.subTest(setting=setting), patch.dict(q.SETTINGS, show_hidden=setting):
                self.w.show_files([b])
                self.assertEqual(self.w._neighbor_paths(), [first, a])
                self.w.step_sibling(1)
                self.assertEqual(self.w.current_path, first)
        with patch.dict(q.SETTINGS, show_hidden="off"):
            self.w.show_files([hidden])
            self.assertEqual(self.w._neighbor_paths(), [a, b])
            self.w.step_sibling(1)
            self.assertEqual(self.w.current_path, a)

    def test_filmstrip_prefetch_and_arrows_share_filename_order(self):
        first, middle, last = (self.file(name) for name in ("a.jpg", "ß.jpg", "z.jpg"))
        self.w.show_files([first])
        self.assertEqual(q.image_tools._neighbours(first), [first, middle, last])
        self.assertEqual(self.w._neighbor_paths(), [middle, last])
        self.w.step_sibling(1)
        self.assertEqual(self.w.current_path, middle)

    def test_nested_member_actions_use_outer_folder(self):
        w = self.w
        outer = self.file("outer.zip")
        w.show_files([outer])
        for name in ("inner.zip", "leaf.zip"):
            self.archive_listing(name)
            w.open_externally()
            self.extract(name, b"zip")
        leaf = w.current_path
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=("", "")) as ask:
            q.file_tools.save_copy(w, leaf, "copy.txt", b"text")
            q.media_tools._export(w, leaf, [], "Convert", "mp3", [])
            self.assertEqual([Path(c.args[2]).parent for c in ask.call_args_list], [self.root] * 2)
        with patch("shutil.which", return_value="/usr/bin/tool"), patch.object(w, "_launch") as launch:
            actions = dict(pair for group in w._file_actions(leaf) for pair in group)
            actions["Show Location"]()
            self.assertEqual(launch.call_args.args[1], outer)
            actions["Extract Here"]()
            args, source = launch.call_args.args
            self.assertEqual((args[args.index("--destination") + 1], source), (str(self.root), leaf))

    def test_specialist_fallback_retries_rendering_after_a_correction(self):
        from PySide6.QtTest import QTest

        w = self.w
        for name, corrected, shortcut in (
            ("example.ipynb", '{"cells":[]}', False),
            ("walk.gpx", '<gpx><wpt lat="1" lon="2"/></gpx>', False),
            ("compose.yaml", "services: {}", True),
            ("diagram.gv", "graph {}", True),
            ("diagram.puml", "@startuml\na -> b\n@enduml", False),
        ):
            with self.subTest(name=name):
                path = self.file(name, "broken")
                w.show_files([path])
                w._render_job.done(False, "failed")
                w._render_job.frame(b'{"text":"broken","lexer":"YAML"}' if name.endswith("yaml")
                                    else b'{"text":"broken"}')
                w._render_job.done(True, "")
                app.processEvents()
                self.assertFalse(w._shell.banner.isHidden())
                Path(path).write_text(corrected)
                if shortcut:
                    QTest.keyClick(w, q.Qt.Key_U, q.Qt.ControlModifier)
                else:
                    buttons = {b.text(): b for b in w._shell.findChildren(QAbstractButton)}
                    self.assertIn("Formatted", buttons)
                    buttons["Formatted"].click()
                self.assertIsNotNone(w._render_job)
                self.assertEqual(w._render_job.request["op"], "extra")
                self.assertEqual(w._render_job.request["name"], name)

    def test_interrupted_fallback_does_not_warn_on_corrected_source(self):
        w = self.w
        path = self.file("fixed.json", "{")
        w.show_files([path])
        w._render_job.frame(b'{"valid":false,"error":"missing key"}')
        interrupted = w._render_job
        w.show_files([self.file("next.txt")])
        Path(path).write_text("{}")
        w.show_files([path])
        w._render_job.frame(b'{"valid":true,"tree":["object",null,null,0,[]]}')
        next(b for b in w._shell.findChildren(QAbstractButton) if b.text() == "Source").click()
        interrupted.frame(b'{"text":"{"}')
        w._render_job.frame(b'{"text":"{}"}')
        self.assertEqual(w._code_view.toPlainText(), "{}")
        self.assertTrue(w._shell.banner.isHidden())

    def test_current_fallback_warning_survives_direct_text_read(self):
        w = self.w
        w.show_files([self.file("invalid.json", "{")])
        w._render_job.frame(b'{"valid":false,"error":"missing key"}')
        with patch.object(q, "QThreadPool"):
            w._render_job.done(False, "unavailable")
        w._active_reader.done.emit(b"{", "")
        self.assertFalse(w._shell.banner.isHidden())
        self.assertTrue(any("missing key" in label.text()
                            for label in w._shell.banner.findChildren(q.QLabel)))

    def test_reopened_file_ignores_an_earlier_read(self):
        a, b = self.file("a.txt"), self.file("b.txt")
        w = self.w
        w.show_files([a])
        with patch.object(q, "QThreadPool"):
            w._render_job.done(False, "unavailable")
        reader = next(iter(w._text_readers))
        w.show_files([b])
        w.show_files([a])
        w._render_job.frame(b'{"text":"new"}')
        reader.done.emit(b"old", "")
        self.assertEqual(w._code_view.toPlainText(), "new")

    def test_fallback_reports_source_and_allows_retry_without_changing_preference(self):
        w = self.w
        labels = []

        class Menu(QMenu):
            def exec(self, *args):
                labels.append(self.actions()[0].text())

        for name, op, mode in (("bad.json", "json", "Tree"),
                               ("empty.csv", "csv", "Table"),
                               ("readme.md", "mdhtml", "Formatted")):
            with self.subTest(name=name), patch.dict(os.environ, QUICKVIEW_STRICT_SANDBOX="0"):
                w.show_files([self.file(name)])
                job = w._render_job
                if op == "json":
                    job.frame(b'{"valid":false,"error":"invalid"}')
                job.done(False, "failed")
                w._render_job.frame(b'{"text":"source"}')
                with patch.object(q, "QMenu", Menu), patch.object(w, "_apps_for", return_value=[]):
                    w.show_options_menu()
                self.assertEqual(labels[-1], "Show Rendered")
                switch = next(b for b in w._shell.findChildren(QAbstractButton) if b.text() == mode)
                switch.click()
                self.assertEqual(w._render_job.request["op"], op)

    def test_cached_book_needs_valid_contents_but_an_empty_list_is_valid(self):
        img = QImage(5, 5, QImage.Format_RGB32)
        img.fill(0)
        img.setText("QuickView:PageCount", "1")
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        self.assertTrue(img.save(buf, "PNG"))
        w = self.w
        for ext in ("epub", "md"):
            path = self.file("book." + ext)
            for toc in (None, b'{', b'{}', b'[]'):
                with self.subTest(ext=ext, toc=toc), patch.dict(
                    os.environ, QUICKVIEW_STRICT_SANDBOX="1"
                ), patch.object(q, "cache_read", side_effect=[toc, bytes(buf.data())]), patch.object(
                    q, "cache_remove"
                ):
                    w.show_files([path])
                    if toc == b'[]':
                        self.assertIsNone(w._render_job)
                        self.assertEqual(len(w._pdf_labels), 1)
                    else:
                        self.assertIsNotNone(w._render_job)


if __name__ == "__main__":
    unittest.main()
