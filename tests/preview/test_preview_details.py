"""The menu describes the result, including cached pages and reader fallbacks."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QMessageBox

from qv.rendering import renderers
from tests.app.test_hidpi import write_pdf
from qv.app import window as q
from tests.support.qt import Job, app


class PreviewDetails(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for guard in (patch.object(q, "SandboxJob", Job), patch.object(q, "cache_read", return_value=None),
                      patch.object(q, "cache_write"), patch("qv.artcraft.craft.installed", return_value=True),
                      patch.dict(q.SETTINGS, enhanced_previews="on", pdf_renderer="pdfcraft")):
            guard.start()
            self.addCleanup(guard.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.pool.shutdown)
        self.addCleanup(self.w.dismiss)

    def details(self):
        class Menu(q.QMenu):
            def exec(self, *args):
                next(a for a in self.actions() if a.text() == "Preview Details").trigger()

        with patch.object(q, "QMenu", Menu), patch.object(QMessageBox, "information") as info:
            self.w.show_options_menu()
            info.assert_called_once()
            return info.call_args.args[2]

    def test_pdf_reports_actual_reader_even_from_cache(self):
        path = self.root / "proof.pdf"
        write_pdf(str(path))
        _, png = next(renderers.render_pdf(str(path), 230, 1))
        self.assertEqual(q.QImage.fromData(png).text("QuickView:Renderer"), "qtpdf")
        with patch.object(q, "cache_read", return_value=png):
            self.w.show_files([str(path)])
            q.SETTINGS["pdf_renderer"] = "builtin"
            details = self.details()
            self.assertIn("Qt PDF", details)
            self.assertIn("PdfCraft", details)
            self.assertIn("fallback", details.lower())

    def test_creative_fallback_is_local_to_one_preview(self):
        path = self.root / "album.fig"
        path.touch()
        self.w.show_files([str(path)])
        q.SETTINGS["creative_projects"] = "off"
        self.w._render_job.done(False, "failed")
        self.assertIn("FigCraft", self.details())
        self.assertIn("fallback", self.details().lower())
        self.w.show_files([str(self.root)])
        self.assertNotIn("FigCraft", self.details())

    def test_unrecognized_cached_reader_does_not_prove_a_failure(self):
        path = self.root / "old.pdf"
        write_pdf(str(path), pages=1)
        _, cached = next(renderers.render_pdf(str(path), 230, 1, renderer="unknown-version"))
        with patch.object(q, "cache_read", return_value=cached):
            self.w.show_files([str(path)])
        details = self.details()
        self.assertIn("Unrecorded reader", details)
        self.assertNotIn("unknown-version", details)
        self.assertNotIn("Fallback", details)

    def test_partial_cache_retains_both_readers_when_render_resumes(self):
        path = self.root / "mixed.pdf"
        write_pdf(str(path))
        _, cached = next(renderers.render_pdf(str(path), 230, 2, renderer="pdfcraft"))
        _, resumed = next(renderers.render_pdf(str(path), 230, 2, start=1))
        with patch.object(q, "cache_read", return_value=cached) as cache:
            self.w.show_files([str(path)])
            cache.return_value = None
            self.assertNotIn("Fallback", self.details())
            app.processEvents()
        q.SETTINGS["pdf_renderer"] = "builtin"
        self.w._render_job.frame(resumed)
        details = self.details()
        self.assertIn("Preview · PdfCraft, Qt PDF", details)
        self.assertIn("Fallback · PdfCraft", details)

    def test_formatted_and_table_report_only_the_current_view(self):
        path = self.root / "prices.xlsx"
        path.touch()
        table = b'{"renderer":"cells","sheets":[{"rows":[["price"]]}]}'
        self.w.show_files([str(path)])
        self.w._render_job.frame(table)
        self.assertIn("Built-in spreadsheet reader", self.details())
        self.assertNotIn("Fallback", self.details())
        self.w._shell.activate_mode("Formatted")
        self.assertIn("Waiting", self.details())
        q.SETTINGS["spreadsheet_renderer"] = "builtin"
        pdf = self.root / "formatted.pdf"
        write_pdf(str(pdf), pages=1)
        _, page = next(renderers.render_pdf(str(pdf), 230, 1, renderer="libreoffice"))
        self.w._render_job.header = {}
        self.w._render_job.frame(page)
        details = self.details()
        self.assertIn("Preview · LibreOffice", details)
        self.assertIn("Fallback · GridCraft", details)
        self.assertNotIn("spreadsheet reader", details)
        self.w._shell.activate_mode("Table")
        self.assertIn("Waiting", self.details())
        self.w._render_job.frame(table)
        self.assertIn("Built-in spreadsheet reader", self.details())
        self.assertNotIn("Fallback", self.details())

    def test_source_reports_finished_highlighter(self):
        path = self.root / "demo.py"
        path.write_text("x=1")
        self.w.show_files([str(path)])
        job = self.w._render_job
        job.frame(b'{"text":"x=1","lexer":"Python","engine":"pending"}')
        job.frame(b'{"engine":"Shiki","styles":[],"spans":[]}')
        self.assertIn("Shiki", self.details())

    def test_legacy_file_advice_reflects_the_attempted_view(self):
        path = self.root / "letter.doc"
        path.touch()
        q.SETTINGS["office_engine"] = "builtin"
        with patch.object(q, "office_suite", return_value="/usr/bin/soffice"):
            self.w.show_files([str(path)])
        q.SETTINGS["office_engine"] = "libreoffice"
        self.assertIn("Built In cannot read", self.details())

    def test_missing_legacy_reader_never_attempted_rendering(self):
        path = self.root / "letter.doc"
        path.touch()
        with patch.dict(q.SETTINGS, office_engine="libreoffice", document_renderer="libreoffice"), \
                patch.object(q, "office_suite", return_value=None), patch("os.access", return_value=False):
            self.w.show_files([str(path)])
        self.assertIsNone(self.w._render_job)
        details = self.details()
        self.assertIn("Install LibreOffice", details)
        self.assertNotIn("Fallback", details)
