import os
import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config


class Engines(unittest.TestCase):
    def test_pdf_tools_match_setup_settings_and_preview(self):
        from tests.test_settings import Settings
        from tests.test_navigation import q
        from PySide6.QtWidgets import QTreeWidget

        dialogs = [Settings(True), Settings(False)]
        for dialog in dialogs:
            self.addCleanup(dialog.deleteLater)
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.dismiss)
        w.current_kind, w.current_path = "pdf", "demo.pdf"
        access = os.access
        tools = {"/usr/bin/tesseract", "/usr/bin/pdftoppm", "/usr/bin/pdfcraft-cli",
                 "/usr/bin/pdftotext"}
        for missing in (*sorted(tools), None):
            def installed(path, *args, **kwargs):
                return str(path) != missing if str(path) in tools else access(path, *args, **kwargs)

            with self.subTest(missing=missing), patch("os.access", side_effect=installed):
                w._pdf_begin_view(w.current_path, 1, [(300, 400)])
                page_ocr = missing not in ("/usr/bin/pdftoppm", "/usr/bin/tesseract")
                buttons = w._shell.segmented.findChildren(q.QPushButton)
                self.assertEqual(any(b.text() == "OCR" and b.isEnabled() and not b.isHidden()
                                     for b in buttons), page_ocr)
                can_read = missing != "/usr/bin/pdftotext"
                self.assertEqual(any(b.text() == "Text" for b in buttons), can_read)
                with patch.object(q, "SandboxJob"):
                    w._shell.mode_changed.emit("Details")
                    self.assertIsInstance(w._shell.body().currentWidget(), QTreeWidget)
                can_export = missing != "/usr/bin/pdftoppm"
                actions = dict(q.file_tools.actions(w, w.current_path))
                self.assertEqual("Export Page" in actions, can_export)
                for dialog in dialogs:
                    dialog.refresh()
                    ready = dialog.engine_list.text().partition("Unavailable")[0]
                    self.assertEqual("OCR" in ready, page_ocr)
                    self.assertEqual("PDF Text" in ready, can_read)
                    reading = "Detected" if can_read else "Unavailable"
                    self.assertIn("PDF Text · pdftotext  ·  " + reading, dialog.checks.text())
                    status = "Detected" if page_ocr else "Unavailable"
                    self.assertIn("Page OCR · pdftoppm + Tesseract  ·  " + status, dialog.checks.text())
                    fallback = "Unavailable" if missing in ("/usr/bin/tesseract", "/usr/bin/pdfcraft-cli") else "Detected"
                    self.assertIn("PdfCraft OCR Fallback · Tesseract  ·  " + fallback, dialog.checks.text())
                    export = "Detected" if can_export else "Unavailable"
                    self.assertIn("PDF Page Export · pdftoppm  ·  " + export, dialog.checks.text())

    def test_default_privacy_and_settings(self):
        from tests.test_settings import Settings

        for setup in (True, False):
            dialog = Settings(setup)
            self.addCleanup(dialog.deleteLater)
            self.assertEqual(dialog.fields["notes_links"].currentData(), "off")
            self.assertEqual(dialog.fields["smart_compare"].currentData(), "on")
            self.assertIn("Ctags", dialog.engine_list.text())
            self.assertIn("PDF", dialog.engine_list.text())
            dialog.fields["code_insights"].setCurrentIndex(1)
            self.assertEqual(dialog.changes()["code_insights"], "off")
            with tempfile.TemporaryDirectory() as tmp:
                path = str(Path(tmp) / "config")
                config.save(dialog.changes(), path)
                self.assertEqual(config.load(path)["code_insights"], "off")


if __name__ == "__main__":
    unittest.main()
