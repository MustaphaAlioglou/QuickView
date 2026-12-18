"""Late worker replies and handoffs on the Qt event loop."""
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QIODevice

from qv.app import window as q
from tests.support.qt import Job
from qv.rendering import renderers


class DelayedJob(Job):
    cancelled = False

    def cancel(self):
        self.cancelled = True


def png(image):
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(buffer.data())


class PreviewLifetime(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for guard in (patch.object(q, "SandboxJob", DelayedJob),
                      patch.object(q, "cache_read", return_value=None),
                      patch.object(q, "cache_write")):
            guard.start()
            self.addCleanup(guard.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def open(self, name):
        path = self.root / name
        path.write_text("example")
        self.w.show_files([str(path)])
        return self.w._render_job

    def test_source_fallback_cancels_the_parser_and_keeps_its_warning(self):
        parser = self.open("bad.json")
        parser.frame(b'{"valid":false,"error":"Missing key"}')
        source = self.w._render_job
        self.assertTrue(parser.cancelled)
        parser.done(False, "late failure")
        source.frame(b'{"text":"{"}')
        self.assertEqual(self.w._code_view.toPlainText(), "{")
        self.assertFalse(self.w._shell.banner.isHidden())

    def test_late_frame_and_failure_after_same_file_reopen(self):
        old = self.open("same.txt")
        new = self.open("same.txt")
        self.assertTrue(old.cancelled)
        old.frame(b'{"text":"old"}')
        old.done(False, "too late")
        self.assertIsNone(self.w._code_view)
        new.frame(b'{"text":"new"}')
        self.assertEqual(self.w._code_view.toPlainText(), "new")
        self.w.dismiss()
        self.assertTrue(new.cancelled)

    def test_queued_worker_does_not_retain_cancelled_preview_callbacks(self):
        def receive(*args):
            self.fail("Reply reached a cancelled preview")

        reference = weakref.ref(receive)
        self.w.render_request.start("file.txt", {"op": "text"}, receive, receive)
        task = self.w._render_job
        del receive
        self.w.dismiss()
        task.frame(b"late")
        task.done(False, "late")
        self.assertIsNone(reference())

    def test_failed_search_leaves_page_render_diagnostics_alone(self):
        pages = self.open("book.pdf")
        pages.header = {"count": 1}
        image = q.QImage(32, 48, q.QImage.Format_RGB32)
        image.fill(q.Qt.white)
        pages.frame(png(image))
        self.w.open_find()
        self.w._find_input.setText("query")
        self.w._find_input.returnPressed.emit()
        self.w._find_job.done(False, "timed out")
        self.assertFalse(self.w._preview_error)
        self.assertIs(self.w._render_job, pages)

    def test_page_stream_survives_widget_swap_and_search_cancellation(self):
        pages = self.open("book.pdf")
        pages.header = {"count": 2}
        image = q.QImage(32, 48, q.QImage.Format_RGB32)
        image.fill(q.Qt.red)
        pages.frame(png(image))
        self.w.open_find()
        self.w._find_input.setText("query")
        self.w._find_input.returnPressed.emit()
        search = self.w._find_job
        self.w.close_find()
        self.assertTrue(search.cancelled)
        self.assertFalse(pages.cancelled)
        image.fill(q.Qt.blue)
        pages.frame(png(image))
        pages.done(True, "")
        colours = [label.pixmap().toImage().pixelColor(0, 0) for label in self.w._pdf_labels]
        self.assertEqual(colours, [q.Qt.red, q.Qt.blue])

    def test_image_probe_releases_its_target_on_replacement_and_dismissal(self):
        self.open("picture.png")
        target = q.QObject()
        reference = weakref.ref(target)
        self.w._probe_image_meta(self.w.current_path, target, "", None)
        old = self.w._probe_job
        del target
        replacement = q.QObject()
        self.w._probe_image_meta(self.w.current_path, replacement, "", None)
        self.assertTrue(old.cancelled)
        self.assertIsNone(reference())
        current = self.w._probe_job
        reference = weakref.ref(replacement)
        del replacement
        self.w.dismiss()
        self.assertTrue(current.cancelled)
        self.assertIsNone(reference())
        current.frame(b"{}")
        current.done(False, "late")

    @patch.dict(q.SETTINGS, image_metadata=True)
    def test_reopened_image_keeps_new_camera_and_render_error(self):
        def picture():
            self.open("picture.png")
            self.w._display_image(self.w.current_path, q.QPixmap(40, 30), "40×30")
            return self.w._probe_job

        old = picture()
        current = picture()
        self.w._preview_error = "render warning"
        current.frame(b'{"camera":"New Camera"}')
        old.frame(b'{"camera":"Old Camera"}')
        old.done(False, "late")
        self.assertIs(self.w._probe_job, current)
        current.done(False, "optional")
        labels = [label.text() for label in self.w._shell.inspector.findChildren(q.QLabel)]
        self.assertIn("New Camera", labels)
        self.assertNotIn("Old Camera", labels)
        self.assertEqual(self.w._preview_error, "render warning")

    def test_reopened_pdf_ignores_old_outline_without_cancelling_pages(self):
        self.open("book.pdf")
        old = self.w._toc_job
        pages = self.open("book.pdf")
        current = self.w._toc_job
        self.assertTrue(old.cancelled)
        old.frame(b'[{"title":"old"}]')
        old.done(True, "")
        q.cache_write.assert_not_called()
        self.assertFalse(self.w._toc_entries)
        self.assertIs(self.w._toc_job, current)
        current.done(False, "no outline")
        self.assertFalse(self.w._preview_error)
        self.assertIs(self.w._render_job, pages)
        self.open("another.pdf")
        pending = self.w._toc_job
        self.w.dismiss()
        self.assertTrue(pending.cancelled)
        pending.frame(b'[{"title":"late"}]')
        pending.done(True, "")
        q.cache_write.assert_not_called()

    @patch.object(q, "MEM_CACHE_BYTES", 0)
    def test_truncated_cache_stream_after_reopen_leaves_new_preview_alone(self):
        job = self.open("picture.png")
        image = q.QImage(32, 48, q.QImage.Format_RGB32)
        image.fill(q.Qt.red)
        pixels, job.header = renderers.raw_frame(image)
        job.frame(pixels)
        self.w.dismiss()
        current = self.open("picture.png")
        self.assertIsNotNone(current)
        self.assertFalse(job.cancelled)
        job.frame(png(image)[:24])
        job.done(False, "stream truncated")
        q.cache_write.assert_not_called()
        self.assertIs(self.w._render_job, current)
        self.assertFalse(self.w._preview_error)

    def test_cache_encoding_finishes_without_displacing_new_preview(self):
        job = self.open("picture.png")
        image = q.QImage(32, 48, q.QImage.Format_RGB32)
        image.fill(q.Qt.red)
        pixels, job.header = renderers.raw_frame(image)
        job.frame(pixels)
        self.assertIsNotNone(self.w._shell)
        new = self.open("next.txt")
        self.assertFalse(job.cancelled)
        encoded = png(image)
        job.frame(encoded)
        job.done(True, "")
        q.cache_write.assert_called_once()
        self.assertEqual(q.cache_write.call_args.args[1], encoded)
        self.assertIs(self.w._render_job, new)
