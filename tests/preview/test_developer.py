"""Behaviour of the developer preview worker and its file controls."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QComboBox, QPushButton, QToolTip

from qv.app import window as q
from qv.rendering import renderers
from tests.support.qt import Job, app


class Reader(unittest.TestCase):
    def test_log_pages_keep_the_final_error_and_multibyte_continuations(self):
        from qv.rendering.log_page import read_page

        with tempfile.TemporaryFile() as f:
            content = "INFO old\n" * 40 + "WARN fatigue\nERROR boom\n    at café\n"
            f.write(content.encode())
            f.flush()

            def read(**opts):
                return read_page(f.fileno(), 42, **opts)

            latest = read()
            self.assertEqual(latest["text"], "WARN fatigue\nERROR boom\n    at café\n")
            self.assertNotIn("old", latest["text"])
            previous = read(end=latest["start"])
            self.assertEqual(read(start=previous["end"])["text"], latest["text"])
            self.assertEqual(read(level="Errors")["text"], "ERROR boom\n    at café\n")
            self.assertEqual(read(level="Errors")["errors"], [1])
            self.assertTrue(read(start=0)["text"].startswith("INFO old"))
            f.seek(0)
            f.truncate()
            f.write(("🦉" * 70).encode())
            f.flush()
            chunk = read()
            text = chunk["text"]
            while chunk["start"]:
                chunk = read(end=chunk["start"])
                text = chunk["text"] + text
            self.assertEqual(text, "🦉" * 70)

    def test_utf16_log_preserves_original_decoder(self):
        from qv.rendering.log_page import read_page

        with tempfile.TemporaryFile() as f:
            f.write("ERROR café".encode("utf-16"))
            f.flush()
            self.assertIsNone(read_page(f.fileno(), 1024))


class Preview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        jobs = patch.object(q, "SandboxJob", Job)
        jobs.start()
        self.addCleanup(jobs.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def open(self, name, text):
        path = self.root / name
        path.write_text(text)
        self.w.show_files([str(path)])
        return self.w._render_job.request

    def frame(self, text, **fields):
        self.w._render_job.frame(json.dumps(dict(text=text, **fields)).encode())
        app.processEvents()
        return self.w._shell

    def click(self, label):
        next(b for b in self.w._shell.findChildren(QPushButton) if b.text() == label).click()

    def test_log_opens_on_latest_then_can_page_and_jump_to_error(self):
        job = self.open("system.log", "old\nINFO hi\nERROR bad")
        self.assertEqual(job["log_page"], {})
        self.frame(
            "INFO hi\nERROR bad",
            lexer="Log",
            log_page={"start": 4, "end": 21, "size": 21, "level": "All", "errors": [2]},
        )
        self.click("Next Error")
        self.assertEqual(self.w._code_view.textCursor().blockNumber(), 1)
        self.click("Earlier")
        self.assertEqual(self.w._render_job.request["log_page"], {"end": 4, "level": "All"})

    def test_open_as_can_remember_just_one_filename_and_reset(self):
        from qv.preview import developer

        self.open("Make.custom", "x")
        self.frame("x")
        developer.open_as(self.w, "toml", "name")
        self.assertEqual(self.w._render_job.request["language"], "toml")
        self.assertNotIn("language", self.open("Other.custom", "x"))
        self.assertEqual(self.open("Make.custom", "x")["language"], "toml")
        self.frame("x")
        developer.open_as(self.w, "", "name")
        self.assertNotIn("language", self.open("Make.custom", "x"))

    def test_go_to_opens_folds_and_restores_the_line_when_allowed(self):
        from qv.preview import developer

        with patch.dict(q.SETTINGS, reading_position="on", privacy_mode="off"):
            text = "def run():\n" + ("    step()\n" * 120)
            self.open("demo.py", text)
            self.frame(text, lexer="Python", folds=[[1, 121]], outline=[["F", "run", 1, 0]])
            edit = self.w._code_view
            edit.fold(1)
            with patch("PySide6.QtWidgets.QInputDialog.getInt", return_value=(75, True)):
                developer.go_to(self.w)
            app.processEvents()
            self.assertEqual(edit.textCursor().blockNumber(), 74)
            self.assertTrue(edit.textCursor().block().isVisible())
            self.assertIn("run", edit.scope.text())
            bar = edit.verticalScrollBar()
            saved = bar.value()
            self.assertGreater(saved, 0)
            self.open("other.py", "x")
            self.w.show_files([str(self.root / "demo.py")])
            self.frame(text, lexer="Python")
            self.assertEqual(self.w._code_view.verticalScrollBar().value(), saved)
            with patch.dict(q.SETTINGS, privacy_mode="on"):
                self.w.show_files([str(self.root / "demo.py")])
                self.frame(text, lexer="Python")
                self.assertEqual(self.w._code_view.verticalScrollBar().value(), 0)

    def test_resume_across_launches_is_opt_in_and_private(self):
        from qv.desktop import config
        from qv.preview import developer

        text = "step()\n" * 150
        state = self.root / "state"
        with patch.dict(
            "os.environ", XDG_STATE_HOME=str(state), QUICKVIEW_READING_POSITION="persist"
        ):
            self.assertEqual(config.load()["reading_position"], "persist")
            with patch.dict(q.SETTINGS, reading_position="persist", privacy_mode="off"):
                self.open("secret-name.py", text)
                self.frame(text)
                self.w._code_view.verticalScrollBar().setValue(60)
                developer.remember_position(self.w)
                archive = state / "quickview" / "positions.json"
                saved = archive.read_bytes()
                self.assertNotIn(b"secret-name", saved)
                self.assertNotIn(str(self.root).encode(), saved)
                self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
                path = self.root / "secret-name.py"

                def reopen(mode, private):
                    with patch.dict(q.SETTINGS, reading_position=mode, privacy_mode=private):
                        self.w._positions.clear()
                        self.w.show_files([str(path)])
                        self.frame(text)
                        bar = self.w._code_view.verticalScrollBar()
                        value = bar.value()
                        bar.setValue(36)
                        developer.remember_position(self.w)
                        return value

                for mode, private in (("off", "off"), ("on", "off"), ("persist", "on")):
                    self.assertEqual(reopen(mode, private), 0)
                    self.assertEqual(archive.read_bytes(), saved)
                self.assertEqual(reopen("persist", "off"), 60)
                path.write_text(text + "changed")
                self.assertEqual(reopen("persist", "off"), 0)
                archive.write_bytes(b"broken")
                self.assertEqual(reopen("persist", "off"), 0)

    def test_persistent_positions_are_bounded(self):
        from PySide6.QtWidgets import QPlainTextEdit

        from qv.preview import developer

        view = QPlainTextEdit("step()\n" * 100)
        self.addCleanup(view.deleteLater)
        with (
            patch.dict("os.environ", XDG_STATE_HOME=str(self.root)),
            patch.dict(q.SETTINGS, reading_position="persist", privacy_mode="off"),
        ):
            for i in range(41):
                path = self.root / str(i)
                path.write_text("step()\n" * 100)
                developer.track_position(self.w, view, path, "source")
                view.verticalScrollBar().setValue(i + 10)
                developer.remember_position(self.w)
            records = json.loads((self.root / "quickview" / "positions.json").read_bytes())
            self.assertEqual(len(records), 40)
            self.assertNotIn(10, records.values())
            self.assertIn(50, records.values())

    def test_go_to_timestamp_validates_seconds_and_duration(self):
        from qv.preview.developer import timestamp

        self.assertEqual(timestamp("1:02:03.5", 4000000), 3723500)
        self.assertEqual(timestamp("95", 120000), 95000)
        for value in ("1:60", "-4", "nan", "1:1:1:1", "9000"):
            self.assertIsNone(timestamp(value, 120000))

    def test_individual_patch_files_and_counts(self):
        from tests.documents.test_expanded_previews import read

        content = (
            "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n+new\n--- a/b\n+++ b/b\n@@ -0,0 +1 @@\n+second"
        )
        self.open("x.patch", content)
        self.w._render_job.frame(json.dumps(read("x.patch", content)).encode())
        shell = self.w._shell
        picker = shell.findChild(QComboBox, "patchFile")
        self.assertEqual(picker.count(), 3)
        self.assertIn("+1", picker.itemText(2))
        picker.setCurrentIndex(2)
        view = shell.body().widget(0)
        self.assertTrue(view.isRowHidden(1))
        self.assertFalse(view.isRowHidden(3))

    def test_git_margin_changes_and_deleted_first_line(self):
        from qv.documents.reading import changes

        diff = "@@ -1,4 +1,4 @@\n-a\n b\n-c\n+C\n d\n+e"
        marks = changes(diff)
        self.assertEqual(marks, [[1, "-"], [2, "~"], [4, "+"]])
        self.open("diff.py", "b\nC\nd\ne")
        self.frame("b\nC\nd\ne", lexer="Python")
        edit = self.w._code_view
        edit.set_changes(marks)
        edit.jump_change(1)
        self.assertEqual(edit.textCursor().blockNumber(), 1)
        edit.jump_change(-1)
        self.assertEqual(edit.textCursor().blockNumber(), 0)

    def test_open_as_resets_scope_and_does_not_load_saved_rules_in_privacy_mode(self):
        from qv.preview import developer

        self.open("abc.customsrc", "x")
        self.frame("x")
        developer.open_as(self.w, "python", "extension")
        self.assertEqual(self.open("another.customsrc", "y")["language"], "python")
        with patch.dict(q.SETTINGS, privacy_mode="on"):
            self.assertNotIn("language", self.open("other.customsrc", "z"))
        self.frame("z")
        developer.open_as(self.w, "", "extension")

    def test_language_server_decline_and_private_guards(self):
        from PySide6.QtWidgets import QMessageBox

        from qv.preview import language_server

        self.open("app.py", "pass")
        self.frame("pass", lexer="Python")
        with (
            patch.object(language_server.os, "access", return_value=True),
            patch.object(q, "find_bwrap", return_value="bwrap"),
            patch.object(language_server, "Session") as launch,
            patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as confirm,
        ):
            language_server.start(self.w)
            self.assertIn(str(self.root / "app.py"), confirm.call_args.args[2])
            launch.assert_not_called()
            confirm.return_value = QMessageBox.Yes
            with patch.dict(q.SETTINGS, privacy_mode="on"):
                language_server.start(self.w)
                launch.assert_not_called()
                self.assertEqual(confirm.call_count, 1)


class Languages(unittest.TestCase):
    def test_file_rules_and_override_keep_original_text(self):
        for name, label in [
            ("test.tfvars", "Terraform"),
            ("C.csproj", "XML"),
            (".envrc", "Bash"),
            ("test.glsl", "GLSL"),
            ("project.otio", "JSON"),
            ("Cargo.lock", "TOML"),
            ("Podfile", "Ruby"),
            ("bundle.opml", "XML"),
        ]:
            with self.subTest(name=name):
                self.assertEqual(
                    renderers.highlight_text(io.BytesIO(b"xyz"), name, 1024)["lexer"],
                    label,
                )
        doc = renderers.highlight_text(io.BytesIO(b"x = 4"), "conf.py", 1024, language="toml")
        self.assertEqual(doc["lexer"], "TOML")
        self.assertEqual(doc["text"], "x = 4")


class Assistance(unittest.TestCase):
    def test_language_server_requires_explicit_trust_and_a_sandbox(self):
        from qv.preview import language_server

        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "main.py"
            file.write_text("pass")
            with patch.object(q, "find_bwrap", return_value=None):
                self.assertIsNone(language_server.command(file))
            with patch.object(q, "find_bwrap", return_value="bwrap"):
                command = language_server.command(file)
                self.assertIn("--unshare-all", command)
                self.assertIn("--ro-bind", command)
                self.assertNotIn("--bind", command)
                self.assertEqual(command[-1], "/usr/bin/pylsp")
                self.assertIsNone(language_server.command(file.with_suffix(".txt")))

    def test_semantic_tokens_diagnostics_and_hover_reply(self):
        import sys

        from PySide6.QtTest import QTest

        from qv.preview import language_server

        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "main.py"
            file.write_text("def f(): pass")
            server = Path(directory) / "test_server.py"
            server.write_text(r"""
import json,sys

def reply(**obj):
    data = json.dumps(obj).encode()
    sys.stdout.buffer.write(f"Content-Length: {len(data)}\r\n\r\n".encode()+data)
    sys.stdout.buffer.flush()

while header := sys.stdin.buffer.readline():
    n=int(header.split(b":")[1])
    sys.stdin.buffer.readline()
    req=json.loads(sys.stdin.buffer.read(n))
    if req["method"] == "initialize":
        reply(id=req["id"],result={"capabilities":{"hoverProvider":True,"semanticTokensProvider":{"legend":{"tokenTypes":["function"]},"full":True}}})
    if req["method"] == "textDocument/didOpen":
        doc=req["params"]["textDocument"]
        assert doc["text"]=="def f(): pass"
        reply(method="textDocument/publishDiagnostics", params={"uri":doc["uri"],"diagnostics":[{"message":"warn","severity":2,"range":{"start":{"line":0,"character":4},"end":{"line":0,"character":14}}}]})
    if req["method"] == "textDocument/semanticTokens/full":
        reply(id=req["id"],result={"data":[0,4,1,0,0]})
    if req["method"] == "textDocument/hover":
        reply(id=req["id"],result={"contents":{"kind":"plaintext","value":"function f"}})
""")
            edit = q.views.CodeView(q.theme.load("dark", app.palette(), "amber"))
            edit.setPlainText(file.read_text())
            self.addCleanup(edit.deleteLater)
            session = language_server.Session(edit, file, [sys.executable, str(server)])
            self.addCleanup(session.stop)
            for _ in range(100):
                QTest.qWait(10)
                if len(edit.extraSelections()) == 3:
                    break
            self.assertEqual(len(edit.extraSelections()), 3)
            selections = edit.extraSelections()
            self.assertEqual(selections[-1].cursor.selectedText(), "f(): pass")
            session.hover(edit.textCursor(), edit.mapToGlobal(edit.rect().center()))
            for _ in range(100):
                QTest.qWait(10)
                if "function f" in QToolTip.text():
                    break
            self.assertIn("function f", QToolTip.text())
