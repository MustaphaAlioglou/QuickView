"""Presentation checks for the source viewer and reading preferences."""

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from qv.app import window as q
from qv.preview import developer
from qv.rendering.log_page import read_page
from tests.support.qt import app


class Appearance(unittest.TestCase):
    def setUp(self):
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def test_timeline_jumps_to_record_not_traceback(self):
        with tempfile.TemporaryFile() as file:
            file.write(b"INFO Started\nERROR Oops\n  line 1\nWARNING Slow\nDEBUG End\n")
            file.flush()
            page = read_page(file.fileno(), 512)
            self.assertEqual(
                page["timeline"],
                [[1, 0, 0, 1, 0], [2, 1, 0, 0, 0], [4, 0, 1, 0, 0], [5, 0, 0, 0, 1]],
            )
            filtered = read_page(file.fileno(), 512, level="Errors")
            self.assertEqual(filtered["timeline"], [[1, 1, 0, 0, 0]])
        shell = self.w._make_shell(self.w._file_icon("sample.log"))
        edit = q.views.CodeView(self.w.theme)
        edit.setPlainText(page["text"])
        shell.set_body(edit)
        developer.log_controls(self.w, shell, edit, "sample.log", page)
        line = shell.findChild(QWidget, "logTimeline")
        self.assertIsNotNone(line)
        QTest.mouseClick(line, Qt.LeftButton, pos=QPoint(line.width() * 3 // 8, 10))
        self.assertEqual(edit.textCursor().blockNumber(), 1)

    def test_configured_editor_preserves_text_and_highlights_pair_at_cursor(self):
        from PySide6.QtGui import QFont, QTextOption

        values = {
            "code_weight": "bold",
            "code_spacing": 6,
            "code_ligatures": "off",
            "code_invisibles": "on",
            "code_line": "off",
            "code_matches": "on",
            "code_swatches": "on",
        }
        edit = q.views.CodeView(self.w.theme, values)
        self.addCleanup(edit.deleteLater)
        source = "😀 (call[2])\n x = '#ff1200'  # rgb(12, 22, 99)"
        edit.setPlainText(source)
        edit.show()
        app.processEvents()
        self.assertEqual(edit.font().weight(), QFont.Bold)
        if hasattr(QFont, "Tag"):
            self.assertEqual(edit.font().featureValue(QFont.Tag("liga")), 0)
        self.assertTrue(
            edit.document().defaultTextOption().flags() & QTextOption.ShowTabsAndSpaces
        )
        cursor = edit.textCursor()
        cursor.setPosition(3)
        edit.setTextCursor(cursor)
        self.assertEqual(
            [s.cursor.selectedText() for s in edit.extraSelections()], ["(", ")"]
        )
        self.assertGreaterEqual(
            edit.blockBoundingRect(edit.document().firstBlock()).height(),
            edit.fontMetrics().height() + 5,
        )
        self.assertEqual(edit.toPlainText(), source)
        pixels = edit.grab().toImage()
        for colour in ("#ff1200", "#0c1663"):
            self.assertTrue(
                any(
                    pixels.pixelColor(x, y).name() == colour
                    for y in range(pixels.height())
                    for x in range(pixels.width())
                ),
                colour,
            )

    def test_minimap_tracks_git_and_diagnostics(self):
        from PySide6.QtWidgets import QTextEdit

        edit = q.views.CodeView(self.w.theme, {"code_minimap": "on"})
        self.addCleanup(edit.deleteLater)
        edit.setPlainText("one\ntwo\nthree")
        edit.set_changes([[2, "+"]])
        diag = QTextEdit.ExtraSelection()
        diag.cursor = edit.textCursor()
        edit.diagnostics = [diag]
        edit.show()
        app.processEvents()
        pixels = edit.minimap.grab().toImage()
        colours = {
            pixels.pixelColor(x, y).name()
            for y in range(pixels.height())
            for x in range(pixels.width())
        }
        self.assertIn("#39b66b", colours)
        self.assertIn("#ed6a65", colours)
        QTest.mouseClick(
            edit.minimap, Qt.LeftButton, pos=QPoint(3, int(edit.minimap.height() * 0.9))
        )
        self.assertEqual(edit.textCursor().blockNumber(), 2)

    def test_compare_formatting_preserves_ordinary_save_action(self):
        from unittest.mock import patch

        from qv.preview import file_tools
        from tests.support.qt import Job

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(q, "SandboxJob", Job),
        ):
            path = Path(folder) / "demo.py"
            path.write_text("x=1")
            self.w.show_files([str(path)])
            self.w._render_job.frame(b'{"text":"x=1","lexer":"Python"}')
            actions = dict(file_tools.actions(self.w, str(path)))
            self.assertIn("Format Code", actions)
            with patch.object(file_tools, "_report") as compare:
                actions["Compare Formatting"]()
                task = self.w._action_job
                self.assertEqual(task.request["action"], "Format Code")
                task.frame(b"x = 1")
                task.done(True, "")
                self.assertEqual(compare.call_args.args[2:], ("x=1", "x = 1"))
                self.assertEqual(path.read_text(), "x=1")

    def test_language_profile_and_palette_are_isolated(self):
        import json
        from unittest.mock import patch

        from qv.desktop import config
        from tests.support.qt import Job

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(q, "SandboxJob", Job),
        ):
            root = Path(folder)
            path = root / "demo.py"
            path.write_text("print(42)")
            cfg = root / "quickview.conf"
            cfg.write_text(
                '[code]\ncode_light = friendly\ncode_dark = dracula\ncode_profiles = {"Python":{"code_size":23,"code_indent":2,"code_style":"nord","code_weight":"bold","code_spacing":-1,"privacy_mode":"off"}}\n'
            )
            settings = config.load(cfg)
            with patch.dict(q.SETTINGS, settings):
                self.w.show_files([str(path)])
                req = self.w._render_job.request
                self.assertEqual(req["style"], "dracula")
                self.assertEqual(req["styles"], {"Python": "nord"})
                self.w._render_job.frame(
                    json.dumps({"text": "print(42)", "lexer": "Python"}).encode()
                )
                self.assertEqual(self.w._code_view.font().pixelSize(), 23)
                self.assertEqual(self.w._code_view.settings["code_spacing"], 0)
                self.assertEqual(q.SETTINGS["code_size"], 12)
                self.w.theme = dict(self.w.theme, bg="#ffffff")
                self.assertEqual(self.w._text_request(str(path))["style"], "friendly")
                q.SETTINGS["code_profiles"] = "{broken}"
                self.assertNotIn("styles", self.w._text_request(str(path)))

    def test_language_style_reaches_highlighter(self):
        from io import BytesIO

        from qv.rendering.renderers import highlight_text

        source = b"def main():\n    return 42"
        explicit = highlight_text(BytesIO(source), "demo.py", 1024, "nord")
        saved = highlight_text(
            BytesIO(source), "demo.py", 1024, "friendly", styles={"Python": "nord"}
        )
        self.assertEqual(explicit["styles"], saved["styles"])

    def test_settings_editor_compares_themes_and_stages_profiles(self):
        from PySide6.QtWidgets import QPlainTextEdit

        from qv.app.settings import Settings

        settings = Settings()
        self.addCleanup(settings.deleteLater)
        settings.nav.setCurrentItem(settings.nav.findItems("Code", Qt.MatchExactly)[0])
        self.assertEqual(settings.changes(), {})
        settings.fields["code_spacing"].setValue(4)
        settings.fields["code_weight"].setCurrentText("Bold")
        settings.fields["code_light"].setCurrentText("Friendly")
        self.assertEqual(settings.changes()["code_light"], "friendly")
        self.assertEqual(settings.code_sample.font().weight(), q.QFont.Bold)
        self.assertTrue(settings.findChild(QPlainTextEdit, "lightSample").toPlainText())
        self.assertTrue(settings.findChild(QPlainTextEdit, "darkSample").toPlainText())
        settings.search.setText("Rainbow Guides")
        self.assertEqual(settings.results.count(), 1)
        settings.open_result(settings.results.item(0))
        self.assertFalse(settings.fields["code_rainbow"].parentWidget().isHidden())

    def test_markdown_themes_and_css_are_scoped_to_markdown(self):
        from qv.desktop import config
        from qv.rendering import markdown

        with tempfile.TemporaryFile() as source:
            source.write(b"# Reader\n\nA paragraph.\n\n```python\nprint(1)\n```")
            source.flush()
            palettes = set()
            for name in (
                "github",
                "obsidian",
                "paper",
                "editorial",
                "midnight",
                "terminal",
            ):
                self.assertIn(name, config._CHOICES["markdown_theme"])
                options = {
                    "markdown_theme": name,
                    "reading_size": 20,
                    "reading_width": 680,
                    "reading_gap": 12,
                    "reading_headings": 120,
                    "reading_leading": 180,
                    "markdown_tables": "simple",
                    "markdown_css": "h1 { color: #f0c; }",
                    "markdown_code": "nord",
                }
                doc = markdown.markdown_html(
                    source.fileno(), "readme.md", reading=options
                )["html"]
                self.assertIn("max-width: 680px", doc)
                self.assertIn("font-size: 20px; line-height: 1.8", doc)
                self.assertIn("h1 { color: #f0c; }", doc)
                self.assertIn("font-size: 2.4em", doc)
                self.assertIn("border-width: 0 0 1px", doc)
                palettes.add(doc.split("background: ", 1)[1].split(";", 1)[0])
            self.assertEqual(len(palettes), 6)
            for bad in (
                "</style><img src=x>",
                '@import "secret.css";',
                "body {background:url(secret)}",
            ):
                rendered = markdown.markdown_html(
                    source.fileno(), "readme.md", reading={"markdown_css": bad}
                )["html"]
                self.assertNotIn(bad, rendered)

    def test_reading_preferences_reach_both_renderers(self):
        import os
        from unittest.mock import patch

        from tests.support.qt import Job

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(q, "SandboxJob", Job),
            patch.dict(q.SETTINGS, markdown_theme="editorial", reading_width=610),
        ):
            path = Path(folder) / "note.md"
            path.write_text("# Reader")
            for strict in ("1", "0"):
                with patch.dict(os.environ, QUICKVIEW_STRICT_SANDBOX=strict):
                    self.w.show_files([str(path)])
                    self.assertEqual(
                        self.w._render_job.request["reading"]["reading_width"], 610
                    )
                    self.assertEqual(
                        self.w._render_job.request["reading"]["markdown_theme"],
                        "editorial",
                    )

    def test_live_markdown_editor_uses_staged_preferences(self):
        from unittest.mock import patch

        from qv.app.settings import Settings
        from tests.support.qt import Job

        settings = Settings()
        self.addCleanup(settings.deleteLater)
        with patch("qv.app.worker_pool.SandboxJob", Job):
            settings.nav.setCurrentItem(
                settings.nav.findItems("Markdown", Qt.MatchExactly)[0]
            )
            settings.show()
            settings.fields["reading_size"].setValue(18)
            settings.markdown_source.setPlainText("# New Title")
            QTest.qWait(410)
            self.assertEqual(
                settings.markdown_job.request["reading"]["reading_size"], 18
            )
            settings.markdown_job.frame(b'{"html":"<h1>New Title</h1>"}')
            self.assertIn("New Title", settings.markdown_sample.toPlainText())
            self.assertEqual(settings.changes(), {"reading_size": 18})
            settings.reject()

    def test_editor_sample_hides_unsupported_browser_controls(self):
        from qv.rendering import markdown

        with tempfile.TemporaryFile() as source:
            source.write(b"```python\nprint(1)\n```")
            source.flush()
            sample = markdown.markdown_html(
                source.fileno(), "test.md", reading={"sample": True}
            )["html"]
            self.assertNotIn("Wrap Lines", sample)
            self.assertNotIn("quickview-copy:", sample)
            self.assertIn("print", sample)

    def test_language_dialog_reloads_selected_profile(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QComboBox, QPushButton, QSpinBox

        from qv.app.settings import Settings
        from qv.preview.developer import profiles

        settings = Settings()
        self.addCleanup(settings.deleteLater)
        button = next(
            btn
            for btn in settings.findChildren(QPushButton)
            if btn.text() == "Edit Language Overrides"
        )
        actual = []

        def apply():
            dialog = app.activeModalWidget()
            language = dialog.findChild(QComboBox)
            actual.append(language.currentText())
            size = dialog.findChild(QSpinBox)
            actual.append(size.value())
            size.setValue(17)
            dialog.accept()

        for _ in range(2):
            QTimer.singleShot(0, apply)
            button.click()
        self.assertEqual(actual, ["Python", 7, "Python", 17])
        self.assertEqual(
            profiles(settings.changes()["code_profiles"]), {"Python": {"code_size": 17}}
        )

    def test_settings_rejects_nonlocal_styles(self):
        from qv.app.settings import Settings

        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.fields["markdown_css"].setText(
            "body {background:url(https://example.invalid)}"
        )
        with self.assertRaisesRegex(ValueError, "CSS"):
            dialog.changes()
