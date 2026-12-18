"""Optional Office readers must be selected by content and fail closed."""
import io
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.rendering import renderers


class CraftOffice(unittest.TestCase):
    def zipped(self, **members):
        f = tempfile.TemporaryFile()
        self.addCleanup(f.close)
        with zipfile.ZipFile(f, "w") as z:
            for member, body in members.items():
                z.writestr(member, body)
        f.seek(0)
        return f

    @patch("qv.rendering.renderers.office_suite", return_value="")
    @patch("qv.rendering.renderers._legacy_output", return_value='"A","B"\n"1","2"\f"Tea"')
    def test_lightweight_sheet(self, legacy, suite):
        from tests.documents.test_office import ole
        with tempfile.TemporaryFile() as f:
            f.write(ole(["Root Entry", "Workbook"]).getvalue())
            f.flush()
            book = renderers.read_workbook(f.fileno(), "example.xls")
            self.assertEqual(book["renderer"], "legacy")
            self.assertEqual(book["sheets"][0]["rows"][1], ["1", "2"])
            self.assertEqual(book["sheets"][1]["rows"], [["Tea"]])
            with self.assertRaises(RuntimeError):
                renderers.read_workbook(f.fileno(), "example.xls", "builtin")
            legacy.assert_called_once()

    def test_kind_by_content(self):
        f = self.zipped(**{"xl/workbook.xml": "<book/>"})
        self.assertEqual(renderers._office_suite_kind(f, packages=True), ".xlsx")
        self.assertEqual(renderers._office_suite_kind(self.zipped(
            mimetype="application/vnd.storyteller.deckcraft+zip",
            **{"presentation.json": "{}"}), packages=True), ".deckcraft")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                renderers._craft_convert(f, ".xlsx", "wordcraft", "pdf", tmp)
            with self.assertRaises(RuntimeError):
                renderers._craft_convert(f, ".xlsx", "/bin/false", "pdf", tmp)

    @patch("qv.rendering.renderers.office_suite", return_value="/usr/bin/soffice")
    @patch("qv.rendering.renderers._suite_convert", return_value="/fake.pdf")
    @patch("qv.rendering.renderers.render_pdf", return_value=[(1, b"ok")])
    @patch("qv.rendering.renderers._craft_convert", side_effect=RuntimeError("unavailable"))
    def test_fallback(self, craft, pdf, suite, installed):
        f = self.zipped(**{"ppt/presentation.xml": "<presentation/>"})
        self.assertEqual(list(renderers.office_pages(
            f.fileno(), "../../bad", 600, 3, engine="deckcraft")), [(1, b"ok")])
        self.assertEqual(craft.call_args.args[1:4], (".pptx", "deckcraft", "pdf"))
        suite.assert_called_once()

    def test_outline(self):
        f = self.zipped(**{"word/document.xml":
            f'<w:document xmlns:w="{renderers.W[1:-1]}"><w:p>'
            '<w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:t>Budget</w:t>'
            '</w:p><w:p><w:t>May</w:t></w:p></w:document>'})
        data = renderers.office_info(f.fileno(), "builtin")
        self.assertEqual(data["Outline"], "Budget")
        self.assertEqual(data["Text"], "Budget\nMay")

    def test_sheet_insights(self):
        f = self.zipped(**{"xl/workbook.xml": "<book/>",
            "xl/worksheets/sheet1.xml":
            f'<worksheet xmlns="{renderers.SS[1:-1]}"><row>'
            '<c r="C1"><f>A1+B1</f><v>3</v></c></row></worksheet>',
            "xl/charts/chart1.xml":
            f'<chart xmlns:a="{renderers.A[1:-1]}"><a:t>Sales</a:t></chart>'})
        data = renderers.office_info(f.fileno(), "builtin")
        self.assertIn("C1", data["Formulas"])
        self.assertIn("=A1+B1", data["Formulas"])
        self.assertIn("Sales", data["Charts"])

    @unittest.skipUnless(os.access("/usr/bin/wordcraft-cli", os.X_OK), "optional")
    def test_wordcraft(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = renderers._craft_convert(io.BytesIO(b"{\\rtf1\\ansi Hi}"),
                                             ".rtf", "wordcraft", "pdf", tmp)
            with open(path, "rb") as pdf:
                self.assertEqual(pdf.read(4), b"%PDF")


class OfficeUI(unittest.TestCase):
    def setUp(self):
        from qv.app import window as q
        from tests.support.qt import Job
        self.q = q
        settings = patch.dict(q.SETTINGS, enhanced_previews="on")
        settings.start()
        self.addCleanup(settings.stop)
        jobs = patch.object(q, "SandboxJob", Job)
        jobs.start()
        self.addCleanup(jobs.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_adapt_to_suite(self):
        path = os.path.join(self.tmp.name, "slides.deckcraft")
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("presentation.json", "{}")
        with patch("qv.artcraft.craft.renderer", return_value="deckcraft"):
            self.assertEqual(self.w.classify(path)[0], "office")
            self.w.current_path = path
            self.w.current_kind = "office"
            self.w._pdf_begin_view(path, 2, [(320, 240)] * 2, op="office")
            shell = self.w._shell
            shell.activate_mode("Grid")
            self.assertEqual(shell.body().currentWidget().count(), 2)
            shell.activate_mode("Notes")
            self.w._toc_job.frame(b'{"Notes":"Follow Up"}')
            self.assertEqual(shell.body().currentWidget().toPlainText(), "Follow Up")
            shell.activate_mode("Slides")
            self.assertEqual(shell.body().currentIndex(), 0)

    def test_enhancements_disabled(self):
        path = os.path.join(self.tmp.name, "sample.docx")
        self.w.current_path = path
        self.w.current_kind = "office"
        with patch.dict(self.q.SETTINGS, enhanced_previews="off"):
            self.w._pdf_begin_view(path, 1, [(320, 240)], op="office")
        self.assertFalse(self.w._shell.available_modes)

    def test_sheet_modes_and_search(self):
        path = os.path.join(self.tmp.name, "test.xlsx")
        with open(path, "wb"):
            pass
        self.w.current_path = path
        self.w.current_kind = "sheets"
        self.w._show_sheets_widget([{"name": name, "rows": [[name]], "cols": 1}
                                    for name in ("Blue", "Red")], False, path)
        shell = self.w._shell
        shell.findChild(self.q.QTabWidget).setCurrentIndex(1)
        self.assertEqual(self.w._search_target().item(0, 0).text(), "Red")
        shell.activate_mode("Formulas")
        self.w._toc_job.frame(b'{"Formulas":"A1 =2+2"}')
        self.assertEqual(self.w._search_target().toPlainText(), "A1 =2+2")
        shell.activate_mode("Table")
        self.assertEqual(self.w._search_target().item(0, 0).text(), "Red")


if __name__ == "__main__":
    unittest.main()
