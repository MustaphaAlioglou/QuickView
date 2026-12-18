"""Work that should stop when a preview or its owner goes away."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from qv.app import window as q
from tests.support.qt import app
from tests.preview.test_preview_lifetime import DelayedJob, png
from qv.rendering import renderers


class BackgroundWork(unittest.TestCase):
    def test_folder_scan_stops_in_the_current_directory_on_cancellation(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("one.txt", "two.txt", "three.txt"):
                Path(folder, name).touch()
            scanner = q.FolderScanner(folder)
            with os.scandir(folder) as entries:
                def cancel_after_first_entry():
                    yield next(entries)
                    scanner.cancelled = True
                    yield next(entries)
                    self.fail("Continued reading a cancelled directory")

                with patch.object(os, "scandir") as scan:
                    scan.return_value.__iter__.return_value = cancel_after_first_entry()
                    scanner.run()

    def test_shutdown_cancels_queued_worker_replenishment(self):
        pool = q.WorkerPool()
        with patch.object(pool, "_spawn") as spawn:
            worker = pool.take()
            worker.kill()
            pool.shutdown()
            app.processEvents()
            spawn.assert_called_once()
            self.assertIsNone(pool.take())


class ImagePrefetch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.image = q.QImage(40, 40, q.QImage.Format_RGB32)
        self.image.fill(q.Qt.red)
        for guard in (patch.object(q, "cache_read", return_value=None),
                      patch.object(q, "CACHE_CAP_BYTES", 1 << 20),
                      patch.dict(q.SETTINGS, image_metadata=0, smart_compare="off")):
            guard.start()
            self.addCleanup(guard.stop)
        jobs = patch.object(q, "SandboxJob", side_effect=DelayedJob)
        self.start = jobs.start()
        self.addCleanup(jobs.stop)
        self.window = q.QuickView()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.dismiss)

    def open_images(self, *names):
        paths = [str(self.root / (name + ".png")) for name in names]
        for path in paths:
            if not Path(path).exists():
                self.assertTrue(self.image.save(path))
        self.window.show_files(paths)
        request = self.window._render_job
        pixels, request.header = renderers.raw_frame(self.image)
        request.frame(pixels)
        return self.window._prefetch_job

    def test_two_images_share_one_neighbour(self):
        job = self.open_images("one", "two")
        job.done(False, "unavailable")
        self.assertEqual(self.start.call_count, 2)

    def test_dismiss_cancels_prefetch(self):
        job = self.open_images("one", "two")
        self.window.dismiss()
        self.assertTrue(job.cancelled)

    @patch.object(q, "cache_write")
    def test_navigation_discards_old_queue_but_finishes_cache_write(self, write):
        job = self.open_images("one", "two", "three")
        text = self.root / "next.txt"
        text.write_text("next")
        self.window.show_files([str(text)])
        self.assertFalse(job.cancelled)
        self.start.reset_mock()
        job.frame(png(self.image))
        job.done(True, "")
        write.assert_called_once()
        self.start.assert_not_called()

    @patch.object(q, "cache_write")
    def test_new_selection_reuses_pending_neighbour_and_starts_next(self, write):
        job = self.open_images("one", "two", "three")
        self.open_images("four", "two", "five")
        self.assertFalse(job.cancelled)
        self.start.reset_mock()
        job.frame(png(self.image))
        job.done(True, "")
        write.assert_called_once()
        self.start.assert_called_once()
        self.assertEqual(self.start.call_args.args[1], str(self.root / "five.png"))
