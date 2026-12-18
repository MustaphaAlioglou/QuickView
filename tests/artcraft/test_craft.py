import unittest
from unittest.mock import patch
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.artcraft import craft


class Routing(unittest.TestCase):
    @patch("qv.artcraft.craft.installed", return_value=True)
    def test_office(self, installed):
        for ext, app in [
            ("docx", "wordcraft"),
            ("xlsx", "gridcraft"),
            ("PPTX", "deckcraft"),
        ]:
            self.assertEqual(craft.renderer("a." + ext, {}), app)
            self.assertEqual(
                craft.renderer("a." + ext, {"office_engine": "builtin"}), "builtin"
            )
            self.assertEqual(
                craft.renderer("a." + ext, {"craft_disabled": app + ":preview"}),
                "libreoffice",
            )
        self.assertEqual(
            craft.renderer("a.pptx", {"presentation_renderer": "builtin"}), "builtin"
        )
        self.assertEqual(
            craft.renderer("a.pptx", {"enhanced_previews": "off"}), "libreoffice"
        )
        self.assertEqual(craft.renderer("a.odp", {}), "libreoffice")
        installed.return_value = False
        self.assertEqual(craft.renderer("a.docx", {}), "libreoffice")

    @patch("qv.artcraft.craft.installed", return_value=True)
    def test_optional(self, installed):
        self.assertEqual(craft.renderer("test.svg", {}), "builtin")
        self.assertEqual(
            craft.renderer("test.svg", {"vector_renderer": "vectorcraft"}),
            "vectorcraft",
        )
        self.assertEqual(craft.renderer("test.fig", {}), "figcraft")
        self.assertEqual(
            craft.renderer("test.fig", {"creative_projects": "off"}), "builtin"
        )
        self.assertFalse(
            craft.enabled("figcraft", {"craft_disabled": "figcraft:open"}, "open")
        )
        self.assertFalse(craft.enabled("../sh", {}, "open"))
        self.assertNotEqual(
            craft.cache_key("a.pdf", {}),
            craft.cache_key("a.pdf", {"pdf_renderer": "pdfcraft"}),
        )


class Preview(unittest.TestCase):
    def setUp(self):
        import tempfile
        from qv.app import window as q
        from tests.support.qt import Job

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "art.fig")
        Path(self.path).write_bytes(b"test")
        for guard in (
            patch.object(q, "SandboxJob", Job),
            patch("qv.artcraft.craft.installed", return_value=True),
            patch.object(q, "cache_write"),
            patch.object(q, "cache_read", return_value=None),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def test_layers_and_stale_reply(self):
        self.w.show_file(self.path)
        job = self.w._render_job
        self.assertEqual(job.request["app"], "figcraft")
        job.frame(b'{"layers":["One","Two"],"properties":{"Size":"42"}}')
        job.done(True, "")
        shell = self.w._shell
        shell.activate_mode("Layers")
        self.assertEqual(shell.body().currentWidget().count(), 2)
        self.w.show_file(self.path)
        stale = self.w._render_job
        self.w.show_file(self.path + ".missing")
        stale.done(False, "failed")
        self.assertTrue(self.w.current_path.endswith(".missing"))

    def test_failed_decode_shows_native_file_details(self):
        from PySide6.QtWidgets import QLabel

        self.w.show_file(self.path)
        job = self.w._render_job
        job.frame(b'{"layers":[{}]}')
        job.done(True, "")
        labels = [label.text() for label in self.w._shell.findChildren(QLabel)]
        self.assertIn("Permissions", labels)
        self.assertIn("4 B", labels)
        self.assertIn(self.path, labels)

    def test_project_controls_fit_and_change_page(self):
        from PySide6.QtWidgets import QComboBox

        name = Path(self.path).with_suffix(".designcraft")
        name.write_bytes(b"test")
        self.w.show_file(str(name))
        job = self.w._render_job
        import base64
        import json
        import io
        from PIL import Image

        png = io.BytesIO()
        Image.new("RGB", (50, 50)).save(png, "PNG")
        data = json.loads(
            b'{"artboards":["One","Two"],"layers":["L"],"channels":["R"],"assets":["A"],"properties":{"Width":"320"}}'
        )
        job.frame(
            json.dumps(dict(data, image_b64=base64.b64encode(png.getvalue()).decode()))
        )
        job.done(True, "")
        view = self.w._shell
        from PySide6.QtWidgets import QApplication, QPushButton

        self.w.panel.setFixedSize(680, 540)
        QApplication.processEvents()
        buttons = view.bar.findChildren(QPushButton)
        for button in buttons:
            self.assertGreaterEqual(
                button.width(),
                button.fontMetrics().horizontalAdvance(button.text()) + 4,
            )
        picker = next(
            c for c in view.bar.findChildren(QComboBox) if c.accessibleName() == "Page"
        )
        self.w.panel.setFixedWidth(390)
        QApplication.processEvents()
        chooser = view.bar.findChild(QComboBox, "viewMode")
        self.assertTrue(chooser.isVisible())
        view.activate_mode("Layers")
        self.assertEqual(chooser.currentText(), "Layers")
        self.assertEqual(view.body().currentWidget().item(0).text(), "L")
        self.w.panel.setFixedWidth(1100)
        QApplication.processEvents()
        self.assertFalse(chooser.isVisible())
        self.assertEqual(view.current_mode, "Layers")
        picker.activated.emit(1)
        self.assertEqual(self.w._render_job.request["index"], 1)

    def test_independent_actions(self):
        from qv.artcraft import ui as craft_ui

        edit = craft_ui.actions(
            self.w, self.path, {"craft_disabled": "figcraft:convert"}
        )
        self.assertEqual([item[0] for item in edit], ["FigCraft"])
        convert = craft_ui.actions(
            self.w, self.path, {"craft_disabled": "figcraft:sidebar"}
        )
        self.assertIn("Export Frame", [item[0] for item in convert])
        self.assertNotIn("FigCraft", [item[0] for item in convert])

    def test_desktop_file_handlers(self):
        from qv.app import window as q

        folder = Path(self.path).parent
        path = folder / "test.pdf"
        path.write_bytes(b"%PDF-1.4")
        for name, cmd, flags in [
            ("Reader", "/usr/bin/true", "NoDisplay=true"),
            ("Removed", "/usr/bin/true", "Hidden=true"),
            ("Old", "/gone/old", ""),
            ("Missing", "/usr/bin/true", "TryExec=/gone/reader"),
        ]:
            (folder / (name + ".desktop")).write_text(
                f"[Desktop Entry]\nName={name}\nExec={cmd} %f\nMimeType=application/pdf;\n{flags}\n"
            )
        with patch.object(
            q.QStandardPaths, "standardLocations", return_value=[str(folder)]
        ):
            names = [row[0] for row in self.w._apps_for(str(path))]
        self.assertIn("Reader", names)
        self.assertFalse(set(names) & {"Removed", "Old", "Missing"})

    def test_preferences(self):
        from qv.app.settings import Settings

        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.integrations["figcraft:preview"].setChecked(False)
        dialog.fields["pdf_renderer"].setCurrentIndex(2)
        self.assertIn("figcraft:preview", dialog.changes()["craft_disabled"])
        self.assertEqual(dialog.changes()["pdf_renderer"], "pdfcraft")


class Exports(unittest.TestCase):
    def test_only_supported_conversions(self):
        self.assertEqual(craft.exports("deckcraft", ".pptx")["Export Slide"], ".png")
        self.assertEqual(craft.exports("deckcraft", ".ppt"), {})
        self.assertEqual(craft.exports("pdfcraft", ".exe"), {})

    @unittest.skipUnless(craft.installed("pdfcraft"), "PdfCraft unavailable")
    def test_pdf_sandbox(self):
        from qv.app import window as q
        import tests.support.qt  # noqa: F401 - Initialize QApplication.
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtGui import QImage
        import tempfile
        from qv.app.settings import make_sample

        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.dismiss)
        self.addCleanup(w.pool.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "document.pdf"
            make_sample(path, "Document")
            original = path.read_bytes()

            def run(request):
                loop = QEventLoop()
                result = []
                frames = []

                def done(ok, error):
                    result.append((ok, error))
                    loop.quit()

                q.SandboxJob(w.pool, str(path), request, frames.append, done, w)
                QTimer.singleShot(12000, loop, loop.quit)
                loop.exec()
                self.assertTrue(result and result[0][0], result)
                return frames[0]

            data = run(dict(op="pdf", engine="pdfcraft", page_w=512, max_pages=1))
            image = QImage.fromData(data)
            self.assertEqual(image.width(), 512)
            self.assertEqual(image.text("QuickView:PageCount"), "1")
            for action, options in [
                ("Merge PDFs", dict(merge_path=str(path))),
                ("Split PDF", dict(pages="1")),
                ("Rotate Page", {}),
                ("Optimise PDF", {}),
            ]:
                payload = run(
                    dict(
                        op="craft_export",
                        app="pdfcraft",
                        name=path.name,
                        label=action,
                        index=0,
                        **options,
                    )
                )
                self.assertTrue(payload.startswith(b"%PDF"))
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
