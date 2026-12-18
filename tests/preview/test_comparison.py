"""Two selected files open an inline, read-only comparison."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from PySide6.QtGui import QImage, QColor, QPdfWriter, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QPlainTextEdit, QSlider, QTableWidget
from qv.app import window as q
from tests.support.qt import Job, app


class _Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.pool.shutdown)
        self.addCleanup(self.w.dismiss)
        guard = patch.dict(q.SETTINGS, smart_compare="on", close_on_blur="off")
        guard.start()
        self.addCleanup(guard.stop)

    def pair(self, suffix):
        return [str(self.root / (name + suffix)) for name in ("before", "after")]

    def button(self, name):
        return next(b for b in self.w._shell.findChildren(QAbstractButton) if b.text() == name)


class Selection(_Base):
    def test_switch_back_and_return_to_comparison(self):
        pair = self.pair(".py")
        for p in pair:
            Path(p).write_text("sample = True")
        with patch.object(q, "SandboxJob", Job):
            self.w.show_files(pair)
            self.assertEqual(self.w.current_kind, "compare")
            old = self.w._render_job
            self.button("Single").click()
            self.assertEqual(self.w.current_kind, "text")
            self.assertEqual(self.w.current_path, pair[0])
            old.done(False, "too late")
            self.w.step_sibling(1)
            self.assertEqual(self.w.current_path, pair[1])
            actions = dict(item for group in self.w._file_actions(pair[1]) for item in group)
            actions["Compare"]()
            self.assertEqual(self.w.current_kind, "compare")
            self.w.step_sibling(-1)
            self.assertEqual(self.w.current_path, pair[0])
            self.assertEqual(self.w.current_kind, "text")

    def test_disabled_or_incompatible_stays_on_single(self):
        a, b = self.pair(".txt")
        Path(a).write_text("sample")
        Path(b).write_text("sample")
        with patch.object(q, "SandboxJob", Job):
            for paths in ([a, str(self.root)], [a, a], [a, b, a]):
                self.w.show_files(paths)
                self.assertEqual(self.w.current_kind, "text")
            with patch.dict(q.SETTINGS, smart_compare="off"):
                self.w.show_files([a, b])
                self.assertEqual(self.w.current_kind, "text")


@unittest.skipUnless(q.find_bwrap(), "No sandbox")
class Inline(_Base):
    def wait(self):
        for _ in range(400):
            QTest.qWait(25)
            if not self.w._render_job:
                break
        self.assertEqual(self.w.current_kind, "compare")
        self.assertIsNone(self.w._render_job)
        self.assertFalse(self.w._shell.banner.isVisible())
        return self.w._shell.body()

    def test_aligned_code_with_synchronised_scrolling(self):
        pair = self.pair(".py")
        shared = "".join(f"foo{i} = {i}\n" for i in range(100))
        Path(pair[0]).write_text("x = 1\n" + shared)
        Path(pair[1]).write_text("x = 2\nextra = 1\n" + shared)
        self.w.show_files(pair)
        left, right = self.wait().findChildren(QPlainTextEdit)
        self.assertIn("x = 1\n\nfoo0", left.toPlainText())
        self.assertIn("extra = 1", right.toPlainText())
        self.assertTrue(left.isReadOnly())
        self.assertTrue(right.extraSelections())
        left.verticalScrollBar().setValue(12)
        self.assertEqual(right.verticalScrollBar().value(), 12)

    def test_json_keys_not_input_order(self):
        pair = self.pair(".json")
        Path(pair[0]).write_text('{"x":1,"y":2}')
        Path(pair[1]).write_text('{"y":2, "x":1}')
        self.w.show_files(pair)
        left, right = self.wait().findChildren(QPlainTextEdit)
        self.assertEqual(left.toPlainText(), right.toPlainText())
        self.assertFalse(left.extraSelections())

    def test_nested_folder_changes_ignore_links(self):
        pair = list(map(Path, self.pair("")))
        for d in pair:
            (d / "sub").mkdir(parents=True)
            (d / "same").write_text("same")
            (d / "link").symlink_to(self.root)
        (pair[0] / "sub/a").write_text("yo")
        (pair[1] / "sub/a").write_text("hi")
        (pair[0] / "gone").write_text("gone")
        (pair[1] / "new").write_text("new")
        self.w.show_files(pair)
        table = self.wait()
        self.assertIsInstance(table, QTableWidget)
        rows = {table.item(i, 0).text(): table.item(i, 1).text() for i in range(table.rowCount())}
        self.assertEqual(rows["same"], "Identical")
        self.assertEqual(rows["sub/a"], "Modified")
        self.assertEqual(rows["gone"], "Removed")
        self.assertEqual(rows["new"], "Added")
        self.assertFalse(any("link/" in name for name in rows))

    def test_image_modes(self):
        pair = self.pair(".png")
        for p, colour in zip(pair, ("red", "blue")):
            image = QImage(120, 90, QImage.Format_RGB32)
            image.fill(QColor(colour))
            image.save(p)
        self.w.show_files(pair)
        canvas = self.wait()
        for name in ("Slider", "Overlay", "Difference", "Split"):
            self.button(name).click()
            app.processEvents()
            self.assertEqual(canvas.mode, name)
            if name == "Difference":
                self.assertEqual(
                    canvas.grab().toImage().pixelColor(canvas.rect().center()), QColor("magenta")
                )

    def test_pdf_matches_page_number(self):
        pair = self.pair(".pdf")
        for p in pair:
            writer = QPdfWriter(p)
            paint = QPainter(writer)
            paint.drawText(200, 400, "First")
            writer.newPage()
            paint.drawText(200, 400, "Second")
            paint.end()
            del writer
        self.w.show_files(pair)
        self.wait()
        self.button("Next").click()
        self.wait()
        self.assertFalse(self.button("Next").isEnabled())
        self.assertTrue(self.button("Previous").isEnabled())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "No media tools")
    def test_media_comparison_frames_and_streams(self):
        for ext, source in ((".wav", "sine=frequency=440"), (".mp4", "color=blue:size=120x90")):
            pair = self.pair(ext)
            subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", source, "-t", "1", pair[0]],
                check=True,
            )
            shutil.copy(pair[0], pair[1])
            self.w.show_files(pair)
            body = self.wait()
            self.assertGreater(body.findChild(QTableWidget).rowCount(), 2)
            visual = body.findChild(q.QWidget, "pairVisual")
            self.assertEqual(len(visual.images), 2)
            self.assertTrue(all(visual.images))
            if ext == ".mp4":
                self.w._shell.status.findChild(QSlider).setValue(40)
                QTest.qWait(260)
                self.wait()
                self.assertTrue(all(visual.images))


if __name__ == "__main__":
    unittest.main()
