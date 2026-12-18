import json
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
from qv.app import window as q
from tests.support.qt import Job
from qv.documents import extra_formats


class Source(unittest.TestCase):
    @unittest.skipUnless(
        importlib.util.find_spec("tree_sitter_python")
        and importlib.util.find_spec("tree_sitter"),
        "Tree-sitter Python",
    )
    def test_structure(self):
        from qv.documents import source_info

        source = "import math\nclass Example:\n    def sample(self, x):\n        # TODO check\n        return '#123456'\n"
        doc = dict(text=source)
        source_info.enrich(doc, "demo.py")
        self.assertIn("sample(self", str(doc["symbols"]))
        self.assertIn([2, 5], doc["folds"])
        self.assertIn("math", str(doc["imports"]))
        self.assertIn("TODO", str(doc["tasks"]))
        self.assertIn("#123456", str(doc["colours"]))
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.dismiss)
        w.current_kind = "text"
        w._show_text_widget(
            source, path="/tmp/demo.py", info={**doc, "lexer": "Python"}
        )
        edit = w._code_view
        edit.fold(2)
        self.assertFalse(edit.document().findBlockByNumber(3).isVisible())
        edit.go_to_line(4)
        self.assertTrue(edit.document().findBlockByNumber(3).isVisible())
        w._shell.activate_mode("Structure")
        self.assertTrue(edit.isHidden())

    def test_file_changes_without_symbols_and_malformed_structure(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "plain.py"
            path.write_text("x = 1")
            (path.parent / ".git").mkdir()
            (path.parent / ".git/config").touch()
            w = q.QuickView()
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.dismiss)
            w.current_kind = "text"
            w._show_text_widget(
                "x = 1",
                path=str(path),
                info={
                    "lexer": "Python",
                    "folds": [[1, None]],
                    "symbols": [["x", None, 2, {}]],
                    "imports": "invalid",
                },
            )
            self.assertEqual(
                list(w._shell.available_modes), ["Formatted", "Source", "Changes"]
            )
            self.assertEqual(w._code_view.folds, {})

    def test_real_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)

            def git(*args):
                subprocess.run(
                    [
                        "git",
                        "-c",
                        "user.email=a@example.test",
                        "-c",
                        "user.name=Demo",
                        *args,
                    ],
                    cwd=tmp,
                    check=True,
                    capture_output=True,
                )

            git("init", "-b", "master")
            (path / "demo.py").write_text("one\ntwo\n")
            (path / "README.md").write_text("# Project")
            (path / "requirements.txt").write_text("Pygments\n")
            git("add", ".")
            git("commit", "-m", "Initial")
            git("tag", "v1")
            (path / "demo.py").write_text("one\nthree\n")

            def read(*args):
                result = subprocess.run(
                    extra_formats.repository_command(tmp, *args),
                    capture_output=True,
                    input=b"",
                    timeout=10,
                    check=True,
                )
                return json.loads(result.stdout)

            doc = read()
            self.assertIn("Python", doc["languages"])
            self.assertIn("v1", doc["tags"])
            self.assertIn("Pygments", str(doc["dependencies"]))
            self.assertEqual(doc["readme"], "# Project")
            self.assertIn("demo.py", str(doc["changes"]))
            from PySide6.QtWidgets import QListWidget, QPlainTextEdit
            from PySide6.QtTest import QTest

            w = q.QuickView()
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.dismiss)
            w.current_path = tmp
            shell = w._make_shell(w._file_icon(tmp, is_dir=True))
            extra_formats._present(w, tmp, shell, doc, {})
            tabs = shell.body()
            readme = next(tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i) == "README")
            self.assertEqual(readme.toPlainText(), "# Project")
            tabs.setCurrentIndex(1)
            tabs.findChild(QListWidget).setCurrentRow(0)
            for _ in range(100):
                QTest.qWait(20)
                if any(
                    "+three" in e.toPlainText()
                    for e in tabs.findChildren(QPlainTextEdit)
                ):
                    break
            else:
                self.fail("Selected file changes did not load")
            details = read("demo.py")
            self.assertIn("+three", details["diff"])
            self.assertIn("Demo", details["blame"])
            with self.assertRaises(ValueError):
                read("../secret")


class PDF(unittest.TestCase):
    def preview(self, ocr=True):
        from qv.documents import pdf_info

        jobs = []

        def start(*args):
            job = Job(*args)
            job.cancel = Mock()
            jobs.append(job)
            return job

        jobs_patch = patch.object(q, "SandboxJob", start)
        jobs_patch.start()
        self.addCleanup(jobs_patch.stop)
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.pool.shutdown)
        self.addCleanup(w.dismiss)
        modes = ("Pages", "Grid", "Text", "Details")
        if ocr:
            modes += ("OCR",)
        w.current_path = "/tmp/demo.pdf"
        shell = w._make_shell(w._file_icon(w.current_path), modes)
        page = q.QLabel()
        page.setPixmap(q.QPixmap(100, 150))
        w._pdf_labels = [page]
        pdf_info.attach(w, w.current_path, shell, page, modes)
        return w, jobs

    def test_empty_text_only_recommends_available_ocr(self):
        for enabled in (True, False):
            with self.subTest(ocr=enabled):
                w, jobs = self.preview(ocr=enabled)
                w._shell.activate_mode("Text")
                jobs[0].frame(b'{"text":""}')
                jobs[0].done(True, "")
                message = w._shell.body().currentWidget().toPlainText()
                self.assertIn("No text layer", message)
                self.assertEqual("Try OCR" in message, enabled)

    def test_failed_extraction_is_not_an_empty_text_layer(self):
        from qv.app.settings import make_sample
        from qv.documents import pdf_info

        run = subprocess.run

        def fail_extraction(args, **kwargs):
            if args[0] == "/usr/bin/pdftotext":
                raise subprocess.CalledProcessError(1, args)
            return run(args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.pdf"
            make_sample(path, "Document")
            with path.open("rb") as f, patch("subprocess.run", side_effect=fail_extraction):
                data = pdf_info.inspect(f.fileno(), 1)
        w, jobs = self.preview()
        w._shell.activate_mode("Text")
        jobs[0].frame(json.dumps(data).encode())
        jobs[0].done(True, "")
        message = w._shell.body().currentWidget().toPlainText()
        self.assertIn("Could not extract text", message)
        self.assertNotIn("No text layer", message)

    def test_failed_document_job_clears_the_loading_message(self):
        for frame in (None, b"null"):
            with self.subTest(frame=frame):
                w, jobs = self.preview()
                w._shell.activate_mode("Text")
                if frame is None:
                    jobs[0].done(False, "Timeout")
                else:
                    jobs[0].frame(frame)
                    jobs[0].done(True, "")
                self.assertIn("Could not extract text", w._shell.body().currentWidget().toPlainText())

    def test_document_and_page_load_independently(self):
        from PySide6.QtWidgets import QPlainTextEdit, QPushButton

        for first in ("OCR", "Details"):
            with self.subTest(first=first):
                w, jobs = self.preview()
                stack = w._shell.body()
                switch = w._shell.activate_mode
                if first == "Details":
                    switch("Details")
                switch("OCR")
                panel = stack.currentWidget()
                panel.findChild(QPushButton).click()
                switch("Text")
                text = stack.currentWidget()
                expected = [1, None] if first == "OCR" else [None, 1]
                self.assertEqual([job.request["page"] for job in jobs], expected)
                switch("Details")
                details = stack.currentWidget()
                for job in jobs:
                    if job.request["page"] is None:
                        job.frame(b'{"text":"Document","attachments":["notes.txt"]}')
                    else:
                        job.frame(b'{"words":[[0,0,0.5,0.2,"Scan"]]}')
                    job.done(True, "")
                self.assertEqual(text.toPlainText(), "Document")
                attachments, = details.findItems("Attachments", q.Qt.MatchExactly)
                self.assertEqual(attachments.child(0).text(1), "notes.txt")
                self.assertEqual(panel.findChild(QPlainTextEdit).toPlainText(), "Scan")
                switch("Text")
                self.assertEqual(len(jobs), 2)
                w.dismiss()
                for job in jobs:
                    job.cancel.assert_not_called()

    def test_replacing_a_scan_and_leaving_the_preview_drop_stale_replies(self):
        from PySide6.QtWidgets import QPlainTextEdit, QPushButton

        for leave in ("dismiss", "switch"):
            with self.subTest(leave=leave):
                w, jobs = self.preview()
                stack = w._shell.body()
                w._shell.activate_mode("Text")
                text = stack.currentWidget()
                w._shell.activate_mode("OCR")
                panel = stack.currentWidget()
                read = panel.findChild(QPushButton)
                read.click()
                read.click()
                document, old, current = jobs
                old.cancel.assert_called_once()
                old.frame(b'{"words":[[0,0,0.5,0.2,"Old"]]}')
                old.done(True, "")
                self.assertEqual(panel.findChild(QPlainTextEdit).toPlainText(), "")
                document.cancel.assert_not_called()
                current.cancel.assert_not_called()
                if leave == "dismiss":
                    w.dismiss()
                else:
                    w.show_file(__file__)
                document.cancel.assert_called_once()
                current.cancel.assert_called_once()
                document.frame(b'{"text":"Late"}')
                document.done(True, "")
                current.frame(b'{"words":[[0,0,0.5,0.2,"Late"]]}')
                current.done(True, "")
                self.assertNotIn("Late", text.toPlainText())

    def test_real_document(self):
        from qv.app.settings import make_sample

        try:
            from pypdf import PdfWriter
            from pypdf.annotations import Text
        except ImportError:
            self.skipTest("pypdf missing")
        from qv.documents import pdf_info

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.pdf"
            make_sample(path, "Document")
            writer = PdfWriter(clone_from=str(path))
            writer.add_attachment("sample.txt", b"hello")
            writer.add_annotation(
                page_number=0, annotation=Text(rect=(10, 10, 40, 40), text="Check this")
            )
            target = path.with_name("annotated.pdf")
            writer.write(str(target))
            with target.open("rb") as f:
                data = pdf_info.inspect(f.fileno(), 1)
                self.assertIn("Welcome", data["text"])
                self.assertIn("Check this", str(data["annotations"]))
                self.assertIn("sample.txt", str(data["attachments"]))
                self.assertTrue(data["fonts"])
            w = q.QuickView()
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.dismiss)
            w.current_path = str(target)
            w.current_kind = "pdf"
            w._pdf_begin_view(str(target), 1, [(300, 400)])
            w._pdf_fill_page(0, q.QImage(100, 150, q.QImage.Format_RGB32))
            w._shell.activate_mode("Grid")
            self.assertFalse(w._shell.body().currentWidget().item(0).icon().isNull())


if __name__ == "__main__":
    unittest.main()
