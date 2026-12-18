"""Privacy, resource limits and diagnostics visible from the desktop."""
import os
from pathlib import Path
import socket
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtTest import QTest

from qv.app import window as q
from tests.support.qt import Job
from qv.desktop import config
from qv.app import settings
from qv.workers import preview as worker


class RuntimeControls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(q.apply_settings, q.SETTINGS)
        for guard in (patch.object(q, "CACHE_DIR", str(self.root / "cache")),
                      patch.object(config, "CONFIG_FILE", str(self.root / "config"))):
            guard.start()
            self.addCleanup(guard.stop)

    def viewer(self):
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.pool.shutdown)
        self.addCleanup(w.dismiss)
        return w

    def test_tray_opens_settings_and_preserves_the_quit_confirmation_path(self):
        w = self.viewer()
        with patch.object(w, "open_settings") as settings_action, patch.object(w, "_quit") as quit_action:
            tray = w.create_tray()
            self.assertFalse(tray.icon().pixmap(22).isNull())
            self.assertEqual(tray.toolTip(), "Quick View")
            tray.activated.emit(tray.ActivationReason.Trigger)
            settings_action.assert_called_once_with()
            actions = {a.text(): a for a in tray.contextMenu().actions()}
            actions["Quit Quick View"].trigger()
            quit_action.assert_called_once()

    def test_tray_has_two_tones_and_two_visible_amber_eyes_at_panel_size(self):
        from qv.desktop.tray import owl

        for text in ('#cccccc', '#232627'):
            for size in (22, 44):
                idle = owl(text, False).pixmap(size).toImage()
                pixels = [(x, y, idle.pixelColor(x, y)) for x in range(size) for y in range(size)
                          if idle.pixelColor(x, y).alpha()]
                inset = 3 * (size // 22)
                for axis in (0, 1):
                    self.assertEqual({p[axis] for p in pixels}, set(range(inset, size - inset)))
                self.assertIn(text, {c.name() for _, _, c in pixels if c.alpha() == 255})
                self.assertTrue(any(c.alpha() == 89 for _, _, c in pixels))
                self.assertNotIn('#feb802', {c.name() for _, _, c in pixels})
                active = owl(text, True).pixmap(size).toImage()
                for start in (0, size // 2):
                    amber = sum(active.pixelColor(x, y).name() == '#feb802'
                                for x in range(start, start + size // 2) for y in range(size))
                    self.assertGreaterEqual(amber, 14 * (size // 22) ** 2)

    def test_tray_tracks_visible_windows_and_saves_dock_choice(self):
        w = self.viewer()
        tray = w.create_tray()
        def lit():
            image = tray.icon().pixmap(44).toImage()
            return any(image.pixelColor(x, y).name() == "#feb802"
                       for y in range(image.height()) for x in range(image.width()))
        self.assertFalse(lit())
        w.show()
        QTest.qWait(10)
        self.assertTrue(lit())
        actions = {a.text(): a for a in tray.contextMenu().actions()}
        self.assertIn("Preview Clipboard", actions)
        choices = {a.text(): a for a in actions["Show In"].menu().actions()}
        choices["Tray Only"].trigger()
        self.assertEqual(config.load(config.CONFIG_FILE)["show_in"], "tray")
        self.assertTrue(tray.isVisible())
        actions["Scratchpad"].trigger()
        w.hide()
        QTest.qWait(10)
        self.assertTrue(lit())
        w.scratchpad.close()
        QTest.qWait(10)
        self.assertFalse(lit())
        choices["Dock Only"].trigger()
        self.assertFalse(tray.isVisible())
        self.assertEqual(config.load(config.CONFIG_FILE)["show_in"], "dock")

    def test_privacy_blocks_log_cache_and_session_history_without_changing_preferences(self):
        w = self.viewer()
        w._history = ["old"]
        w._mem_cache["old"] = object()
        prefs = dict(q.SETTINGS, privacy_mode="on", preview_history="on", preview_cache="on")
        w._pending_settings = prefs
        w._apply_pending_settings()
        self.assertFalse(w._history)
        self.assertFalse(w._mem_cache)
        self.assertEqual(q.SETTINGS["preview_history"], "off")
        self.assertFalse(q.log.isEnabledFor(q.logging.ERROR))
        q.cache_write("preview", b"data")
        self.assertFalse(Path(q.CACHE_DIR).exists())
        self.assertEqual(prefs["preview_history"], "on")
        w._pending_settings = dict(prefs, privacy_mode="off")
        w._apply_pending_settings()
        self.assertTrue(q.log.isEnabledFor(q.logging.ERROR))
        self.assertEqual(q.SETTINGS["preview_history"], "on")
        q.cache_write("preview", b"data")
        self.assertEqual(q.cache_read("preview"), b"data")

    def test_cache_misses_replaced_source_even_when_size_and_mtime_match(self):
        src = self.root / "a"
        src.write_bytes(b"old")
        original = src.stat()
        before = q.cache_key(str(src), original, 20, 20)
        replacement = self.root / "b"
        replacement.write_bytes(b"new")
        replacement.replace(src)
        os.utime(src, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.assertNotEqual(before, q.cache_key(str(src), src.stat(), 20, 20))

    def test_private_mode_switch_also_covers_an_existing_second_window(self):
        w = self.viewer()
        sample = self.root / "secret.txt"
        sample.write_text("sample")
        config.save({"privacy_mode": "off", "preview_history": "on"}, config.CONFIG_FILE)
        with patch.object(q, "SandboxJob", Job), patch("qv.desktop.preview_bus.Preview"):
            w.watch_settings()
            w.show_files([str(sample)])
            second = w.new_window()
            self.addCleanup(second.dismiss)
            self.assertIn(str(sample), second._history)
            second._mem_cache["old"] = object()
            config.save({"privacy_mode": "on"}, config.CONFIG_FILE)
            w._watcher.directoryChanged.emit(str(self.root))
            self.assertFalse(second._mem_cache)
            self.assertFalse(second._history)
            second.show_files([str(sample)])
            self.assertFalse(q.log.isEnabledFor(q.logging.ERROR))
            self.assertFalse(second._history)
            config.save({"privacy_mode": "off"}, config.CONFIG_FILE)
            w._watcher.directoryChanged.emit(str(self.root))
            second.show_files([str(sample)])
            self.assertEqual(second._history, [str(sample)])

    def start_job(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        pool, done = Mock(), Mock()
        pool.take.return_value.sock = a
        pool.take.return_value.err = b""
        job = q.SandboxJob(pool, __file__, {"op": "text"}, None, done)
        self.addCleanup(job.cancel)
        request, fd = worker.recv_request(b)
        os.close(fd)
        return b, job, request, done

    def test_invalid_worker_header_ends_the_job_once(self):
        b, job, _, done = self.start_job()
        b.sendall(struct.pack(">I", 2) + b"[]")
        job._readable()
        job._readable()
        done.assert_called_once_with(False, "malformed worker header")

    def test_search_is_legible_when_desktop_placeholder_matches_the_surface(self):
        from PySide6.QtGui import QPalette, QColor
        from tests.desktop.test_theme import contrast
        app = q.QApplication.instance()
        self.addCleanup(app.setPalette, app.palette())
        for surface, text in [("#1c1c1c", "#ebebeb"), ("#ffffff", "#222222")]:
            palette = app.palette()
            palette.setColor(QPalette.Base, QColor(surface))
            palette.setColor(QPalette.Text, QColor(text))
            palette.setColor(QPalette.PlaceholderText, QColor(surface))
            app.setPalette(palette)
            dialog = settings.Settings()
            self.addCleanup(dialog.deleteLater)
            placeholder = dialog.search.palette().color(QPalette.PlaceholderText)
            self.assertGreaterEqual(contrast(placeholder, surface), 4.5)

    def test_cache_refuses_links_and_oversized_entries(self):
        directory = Path(q.CACHE_DIR)
        directory.mkdir()
        other = self.root / "other"
        other.write_bytes(b"original")
        (directory / "key").symlink_to(other)
        (directory / ".key.tmp").symlink_to(other)
        self.assertIsNone(q.cache_read("key"))
        self.assertIsNone(q.cache_read_head("key"))
        q.cache_write("key", b"new")
        self.assertEqual(other.read_bytes(), b"original")
        with patch.object(q, "MAX_FRAME_BYTES", 2):
            self.assertIsNone(q.cache_read("key"))
            q.cache_write("other", b"too large")
            self.assertFalse((directory / "other").exists())

    def test_oversized_single_pixmap_is_displayed_without_caching(self):
        w = self.viewer()
        with patch.object(q, "MEM_CACHE_BYTES", 100), patch.object(w, "_display_image") as show:
            w._show_decoded("sample.png", "sample", q.QImage(20, 20, q.QImage.Format_RGB32))
            show.assert_called_once()
            self.assertFalse(w._mem_cache)

    def test_job_limits_reach_the_worker_without_raising_existing_caps(self):
        q.apply_settings(dict(q.SETTINGS, worker_memory_mb=1024, worker_timeout_s=4))
        b, job, request, _ = self.start_job()
        self.assertEqual(request["memory_mb"], 1024)
        self.assertEqual(job._watchdog.interval(), 4000)
        QTest.qWait(40)
        worker.send(b, b'{"ok":true,"count":1}')
        job._readable()
        self.assertLess(job._watchdog.interval(), 4000)
        with patch("resource.getrlimit", return_value=(8 << 30, 8 << 30)), patch("resource.setrlimit") as limit:
            worker.limit_memory(request)
            self.assertEqual(limit.call_args.args[1], (1 << 30, 1 << 30))
            worker.limit_memory({"op": "action", "memory_mb": 4096})
            self.assertEqual(limit.call_args.args[1], (2 << 30, 2 << 30))

    def test_private_setup_and_settings_preserve_user_choices(self):
        for setup in (True, False):
            dialog = settings.Settings(setup)
            self.addCleanup(dialog.deleteLater)
            self.assertEqual(dialog.fields["preview_history"].currentData(), "off")
            self.assertEqual(dialog.fields["live_reload"].currentData(), "on")
            privacy = dialog.fields["privacy_mode"]
            privacy.setChecked(True)
            for name in ("preview_history", "preview_cache", "reading_position"):
                self.assertFalse(dialog.fields[name].isEnabled())
                self.assertNotIn(name, dialog.changes())
            self.assertEqual(dialog.changes()["privacy_mode"], "on")
            if not setup:
                self.assertFalse(dialog.log.toPlainText())
                dialog.fields["worker_memory_mb"].setValue(1024)
                dialog.fields["worker_timeout_s"].setValue(6)
                self.assertEqual(dialog.changes()["worker_timeout_s"], 6)
                self.assertEqual(dialog.changes()["worker_memory_mb"], 1024)
            privacy.setChecked(False)
            self.assertTrue(dialog.fields["preview_cache"].isEnabled())
            resume = dialog.fields["reading_position"]
            self.assertTrue(resume.isEnabled())
            self.assertEqual(resume.currentData(), "off")
            resume.setCurrentText("This Session")
            self.assertEqual(dialog.changes()["reading_position"], "on")
            resume.setCurrentText("Across Launches")
            self.assertEqual(dialog.changes()["reading_position"], "persist")

    def test_engine_manager_matches_missing_tools_and_rescans(self):
        for setup in (True, False):
            dialog = settings.Settings(setup)
            self.addCleanup(dialog.deleteLater)
            with patch("qv.preview.engines.engine_groups", return_value={"Media": {"FFprobe": False}}):
                dialog.refresh()
                self.assertIn("FFmpeg", dialog.install_help.text())
                self.assertTrue(dialog.install_help.isHidden())
                dialog.show_help.click()
                self.assertFalse(dialog.install_help.isHidden())
            with patch("qv.preview.engines.engine_groups", return_value={"Media": {"FFprobe": True}}):
                dialog.refresh()
                self.assertNotIn("FFmpeg", dialog.install_help.text())
                self.assertIn("FFprobe", dialog.engine_list.text())

    def test_preview_details_explain_timeout_and_clear_on_next_file(self):
        w = self.viewer()
        path = self.root / "sample.png"
        path.write_bytes(b"invalid")
        with patch.object(q, "SandboxJob", Job), patch.object(settings.QMessageBox, "information") as info:
            w.show_files([str(path)])
            w._render_job.done(False, "timed out: private worker output")
            w._show_preview_details()
            self.assertIn("timed out", info.call_args.args[2])
            self.assertNotIn("private worker output", info.call_args.args[2])
            self.assertIn("Performance", info.call_args.args[2])
            w.show_files([str(self.root)])
            w._show_preview_details()
            self.assertNotIn("timed out", info.call_args.args[2])

    def test_legacy_document_details_distinguish_a_missing_and_disabled_reader(self):
        w = self.viewer()
        path = self.root / "old.doc"
        path.write_bytes(b"invalid")
        with patch.object(settings.QMessageBox, "information") as info, \
                patch.object(q, "office_suite", return_value=""), \
                patch("qv.artcraft.craft.installed", return_value=False), patch("os.access", side_effect=lambda p, *_: str(p) == str(path)):
            w.show_files([str(path)])
            w._show_preview_details()
            self.assertIn("catdoc", info.call_args.args[2])
            self.assertIn("LibreOffice", info.call_args.args[2])
            q.apply_settings(dict(q.SETTINGS, office_engine="builtin"))
            w.show_files([str(path)])
            w._show_preview_details()
            self.assertIn("Automatic", info.call_args.args[2])
            self.assertNotIn("catdoc", info.call_args.args[2])
