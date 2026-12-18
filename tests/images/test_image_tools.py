"""Image actions, fresh pixels and comparison controls on the Qt event loop."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from qv.images import tools

app = QApplication.instance() or QApplication([])


def encoded():
    image = QImage(12, 6, QImage.Format_ARGB32)
    image.fill(QColor("red"))
    image.setPixelColor(0, 0, QColor("blue"))
    image.setText("Author", "Private")
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    assert image.save(buf, "PNG")
    return bytes(buf.data())


def export(data, **job):
    buf = QBuffer()
    buf.setData(data)
    buf.open(QIODevice.ReadOnly)
    return tools.export(buf, job)


class Exports(unittest.TestCase):
    def test_export_transforms_source_and_leaves_orientation_and_alpha_intact(self):
        raw = encoded()
        rotated = QImage.fromData(export(raw, action="Rotate", angle=90))
        self.assertEqual((rotated.width(), rotated.height()), (6, 12))
        self.assertEqual(rotated.pixelColor(5, 0), QColor("blue"))
        flipped = QImage.fromData(export(raw, action="Flip", axis="Horizontal"))
        self.assertEqual(flipped.pixelColor(11, 0), QColor("blue"))
        resized = QImage.fromData(export(raw, action="Resize", width=24))
        self.assertEqual((resized.width(), resized.height()), (24, 12))
        converted = export(raw, action="Convert", format="JPEG")
        self.assertTrue(converted.startswith(b"\xff\xd8"))
        clean = QImage.fromData(export(raw, action="Remove Metadata"))
        self.assertFalse(clean.text("Author"))
        self.assertEqual(QImage.fromData(raw).text("Author"), "Private")

    def test_svg_export_and_safe_optimisation(self):
        source = b"""<svg xmlns="http://www.w3.org/2000/svg" width="64" height="32">
          <!-- This is a non-rendered comment that can be removed -->
          <rect width="32" height="32" fill="#ff0000"/>
          <text x="40" y="4">  A  B  </text>
        </svg>"""
        small = export(source, action="Optimise")
        self.assertLess(len(small), len(source))
        self.assertIn(b"  A  B  ", small)
        image = QImage.fromData(export(small, action="Export PNG", width=512))
        self.assertEqual((image.width(), image.height()), (512, 256))
        self.assertEqual(image.pixelColor(240, 110), QColor("red"))
        self.assertEqual(image.pixelColor(490, 110).alpha(), 0)
        with self.assertRaises(ValueError):
            export(b'<note>not svg</note>', action="Optimise")

    def test_rejects_oversized_exports(self):
        with self.assertRaises(ValueError):
            export(encoded(), action="Resize", width=99999)


class PendingJob:
    def __init__(self, pool, path, request, frame, done, owner):
        self.path, self.request = path, request
        self.frame, self.done = frame, done
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class ImageTools(unittest.TestCase):
    def setUp(self):
        from qv.app import window as q
        from qv.preview.views import Shell, ImageView
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "1.png")
        Path(self.path).write_bytes(encoded())
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.w.current_path = self.path
        self.w.current_kind = "image"
        self.w.selection = [self.path]
        self.shell = self.w._shell = Shell(self.w.theme, QIcon())
        self.addCleanup(self.shell.deleteLater)
        self.view = ImageView(QPixmap.fromImage(QImage.fromData(encoded())), "12×6", self.w.theme)
        self.shell.set_body(self.view)
        self.shell.resize(800, 500)
        self.shell.show()
        self.shell.status.show()
        self.jobs = []

        def create(*args):
            job = PendingJob(*args)
            self.jobs.append(job)
            return job

        jobs = patch.object(q, "SandboxJob", create)
        jobs.start()
        self.addCleanup(jobs.stop)
        tools.attach(self.w, self.shell, self.view, self.path)
        self.addCleanup(tools.clear, self.shell)
        app.processEvents()

    def actions(self):
        return dict(tools.actions(self.w, self.path))

    def test_palette_and_picker_copy_hex_values(self):
        tools.palette(self.shell.inspector, self.shell)
        button = next(b for b in self.shell.inspector.findChildren(tools.QPushButton)
                      if "#ff0000" in b.toolTip().lower())
        button.click()
        self.assertEqual(app.clipboard().text().lower(), "#ff0000")
        self.view.zoom(800)
        self.actions()["Copy Colour"]()
        QTest.mouseClick(self.view.viewport(), Qt.LeftButton, pos=self.view.mapFromScene(0.5, 0.5))
        self.assertEqual(app.clipboard().text().lower(), "#0000ff")
        self.assertEqual(self.view.dragMode(), self.view.DragMode.ScrollHandDrag)

    def test_background_choice_and_filmstrip_navigate(self):
        with patch.object(tools.QInputDialog, "getItem", return_value=("Checkerboard", True)):
            self.actions()["Change Background"]()
        self.assertFalse(self.view.backgroundBrush().texture().isNull())
        other = Path(self.path).with_name("2.png")
        other.write_bytes(encoded())
        self.actions()["Filmstrip"]()
        strip = self.shell.findChild(tools.QListWidget)
        self.assertEqual(strip.count(), 2)
        self.assertEqual(self.jobs[-1].request["op"], "thumbs")
        self.jobs[-1].frame(encoded())
        self.jobs[-1].frame(encoded())
        with patch.object(self.w, "show_files") as opened:
            strip.itemClicked.emit(strip.item(1))
            opened.assert_called_once_with([str(other)])
        tools.clear(self.shell)
        self.assertTrue(self.jobs[-1].cancelled)

    def test_raster_actions_write_a_separate_copy_after_success(self):
        actions = self.actions()
        self.assertNotIn("Optimise", actions)
        self.assertNotIn("Compare Images", actions)
        actions["Remove Metadata"]()
        job = self.jobs[-1]
        self.assertEqual(job.request["op"], "image_export")
        with patch("qv.preview.file_tools.save_copy") as save:
            job.frame(b"result")
            save.assert_not_called()
            job.done(True, "")
            window, path, name, data = save.call_args.args
            self.assertEqual((window, path, data), (self.w, self.path, b"result"))
            self.assertNotEqual(Path(name).name, "1.png")

    def test_svg_source_actions(self):
        self.w.current_kind = "svg"
        for action in ("Copy SVG", "Export PNG", "Optimise"):
            self.assertIn(action, self.actions())

    def test_failed_export_replaces_progress_with_failure(self):
        self.actions()["Remove Metadata"]()
        self.assertIn("#1EACF8", self.w.toast.styleSheet())
        with patch("PySide6.QtWidgets.QMessageBox.warning") as modal:
            self.jobs[-1].done(False, "Could not read this image")
            modal.assert_not_called()
        self.assertIn("#E63B3B", self.w.toast.styleSheet())
        self.assertIn("Could not read", self.w.toast.accessibleName())

    def test_abandon_export_if_preview_changed_while_choosing_size(self):
        def navigate(*args):
            self.w._shell = None
            return 100, True
        with patch.object(tools.QInputDialog, "getInt", side_effect=navigate):
            self.actions()["Resize"]()
        self.assertFalse(self.jobs)

    def test_picker_cancels_pending_comparison(self):
        other = Path(self.path).with_name("2.png")
        other.write_bytes(encoded())
        self.w.selection.append(str(other))
        self.actions()["Compare Images"]()
        self.actions()["Copy Colour"]()
        self.assertTrue(self.jobs[-1].cancelled)

    def test_draggable_divider_reveals_the_other_image(self):
        from qv.rendering import renderers
        other = str(Path(self.path).with_name("second.png"))
        Path(other).write_bytes(encoded())
        self.w.selection.append(other)
        self.view.zoom(800)
        self.actions()["Compare Images"]()
        job = self.jobs[-1]
        second = QImage(12, 6, QImage.Format_ARGB32)
        second.fill(QColor("green"))
        pixels, job.header = renderers.raw_frame(second)
        job.frame(pixels)
        job.done(True, "")
        app.processEvents()
        point = self.view.mapFromScene(9, 3)
        view = self.view.viewport()
        self.assertEqual(view.grab().toImage().pixelColor(point), QColor("green"))
        QTest.mousePress(view, Qt.LeftButton, pos=self.view.mapFromScene(6, 3))
        QTest.mouseMove(view, self.view.mapFromScene(11, 3))
        QTest.mouseRelease(view, Qt.LeftButton, pos=self.view.mapFromScene(11, 3))
        self.assertEqual(view.grab().toImage().pixelColor(point), QColor("red"))


if __name__ == "__main__":
    unittest.main()
