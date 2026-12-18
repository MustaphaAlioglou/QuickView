import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

from qv.app import window as q
from qv.app.settings import Settings
from qv.desktop import config
from tests.support.qt import Job, app


class Personalise(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for p in [
            patch.object(config, "CONFIG_FILE", str(self.root / "quickview.conf")),
            patch.object(q, "SandboxJob", Job),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def settings(self):
        s = Settings()
        self.addCleanup(s.deleteLater)
        return s

    def window(self):
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.dismiss)
        return w

    def test_profiles_stage_and_roundtrip_actions(self):
        s = self.settings()
        self.assertEqual(s.changes(), {})
        s.profiles.setCurrentText("Developer")
        s.load_profile.click()
        self.assertEqual(s.changes()["code_minimap"], "on")
        s.action_list.item(0).setCheckState(Qt.Unchecked)
        s.fields["sensitive_files"].setText("*.secret")
        from qv.app import profiles

        saved = profiles.snapshot(s)
        self.assertNotIn("trusted_projects", saved)
        self.assertNotIn("sensitive_files", saved)
        path = self.root / "preset.json"
        profiles.write(path, saved)
        self.assertFalse(Path(config.CONFIG_FILE).exists())
        other = self.settings()
        profiles.stage(other, profiles.read(path))
        self.assertEqual(
            other.changes()["disabled_actions"], s.changes()["disabled_actions"]
        )
        self.assertEqual(other.changes()["code_minimap"], "on")
        other.profiles.setCurrentText("Private")
        other.load_profile.click()
        self.assertTrue(other.fields["privacy_mode"].isChecked())
        self.assertFalse(other.fields["reading_position"].isEnabled())
        self.assertFalse(other.fields["preload"].isChecked())

    def test_bad_profiles_never_stage_or_overwrite(self):
        from qv.app import profiles

        path = self.root / "bad.json"
        for key, value in [
            ("worker_timeout_s", 300),
            ("trusted_projects", "/"),
            ("code_font", "oops\n[general]"),
            ("density", "broken"),
        ]:
            path.write_text(json.dumps({key: value}))
            with self.assertRaises(ValueError):
                profiles.read(path)
        with self.assertRaises(FileExistsError):
            profiles.write(path, {"density": "compact"})

    def test_shortcut_conflicts_and_rules(self):
        s = self.settings()
        for key in ("Ctrl+K", "Ctrl+G"):
            s.fields["find_key"].setKeySequence(key)
            values = s.values | s.changes()
            self.assertEqual(values["find_key"], key)
            self.assertNotEqual(config.secondary_key(values, key), key)
        s.fields["find_key"].setKeySequence("Ctrl+F")
        s.fields["reader_rules"].setText("foo=invalid")
        with self.assertRaises(ValueError):
            s.changes()
        s.fields["reader_rules"].setText("*.sample=markdown, report.sample=text")
        self.assertIn("reader_rules", s.changes())

    def test_glob_and_exact_precedence_privacy_and_masking(self):
        files = [
            self.root / name
            for name in ("a.sample", "report.sample", ".env.sample", "secret.sample")
        ]
        for file in files:
            file.write_text("# title")
        with patch.dict(
            q.SETTINGS,
            reader_rules="*.sample=markdown, report.sample=text",
            sensitive_files="secret.*",
            preview_history="on",
        ):
            w = self.window()
            self.assertEqual(
                [w.classify(str(f))[0] for f in files],
                ["markdown", "text", "extra", "protected"],
            )
            w.show_files([str(files[-1])])
            self.assertFalse(w._history)
            self.assertIsNone(w._render_job)

    def test_layout_and_section_controls(self):
        with patch.dict(
            q.SETTINGS,
            inspector_open="off",
            panel_shadow="off",
            density="compact",
            high_contrast="on",
            metadata="badges",
            remember_layout="on",
        ):
            w = self.window()
            w.show_files([str(self.root)])
            shell = w._shell
            self.assertFalse(shell.side_btn.isChecked())
            self.assertFalse(w.panel.graphicsEffect().isEnabled())
            shell.side_btn.click()
            shell.set_side_width(332)
            self.assertEqual(shell.side_width, 332)
            self.assertEqual(shell.theme["text"], "#ffffff")
            self.assertTrue(shell.bar.findChildren(QLabel, "statBadge"))
            inspector = shell.inspector
            inspector.clear()
            inspector.section("Info")
            row = inspector._add(QLabel("Value"))
            inspector.section("Other")
            other = inspector._add(QLabel("Other"))
            app.processEvents()
            head = next(
                button
                for button in inspector.findChildren(QPushButton, "inspHead")
                if button.accessibleName() == "Info"
            )
            head.click()
            self.assertFalse(row.isVisibleTo(inspector))
            self.assertTrue(other.isVisibleTo(inspector))
            head.click()
            self.assertTrue(row.isVisibleTo(inspector))
            w.show_files([str(self.root)])
            self.assertEqual(w._shell.side_width, 332)
            w._shell.present(True)
            self.assertFalse(w._shell.inspector.isVisible())

    def test_view_rules_and_preload(self):
        path = self.root / "abc.zip"
        path.touch()
        with patch.dict(q.SETTINGS, view_rules="*.zip=Flat List", preload="off"):
            w = self.window()
            w.show_files([str(path)])
            w._render_job.frame(b'{"entries":[["a.txt",2]]}')
            QTest.qWait(15)
            self.assertEqual(w._shell.current_mode, "Flat List")
            with patch.object(w, "_neighbor_paths") as neighbours:
                w._prefetch_neighbors()
                neighbours.assert_not_called()

    def test_trusted_roots_do_not_include_other_projects(self):
        from qv.preview import language_server

        source = self.root / "src.py"
        source.touch()
        with patch.dict(q.SETTINGS, trusted_projects=str(self.root / "other")):
            self.assertIsNone(language_server.command(source, self.root))
            self.assertIsNone(language_server.command(source))
        with (
            patch.dict(q.SETTINGS, trusted_projects=str(self.root)),
            patch.object(q, "find_bwrap", return_value="/usr/bin/bwrap"),
        ):
            self.assertIsNotNone(language_server.command(source, self.root))

    def test_source_rule_is_local_and_can_be_overridden(self):
        path = self.root / "notes.json"
        path.write_text("{}")
        with patch.dict(q.SETTINGS, view_rules="notes.json=Source"):
            w = self.window()
            w.show_files([str(path)])
            self.assertTrue(w._showing_source)
            self.assertNotIn("json", w._source_kinds)
            w.toggle_mode()
            w._render_job.frame(b'{"valid":true, "tree":["object",null,null,0,[]]}')
            QTest.qWait(25)
            self.assertFalse(w._showing_source)
            self.assertEqual(w._shell.current_mode, "Tree")

    def test_batch_and_slideshow_respect_local_preferences(self):
        from PySide6.QtGui import QShortcut

        for name in ("one.jpg", "two.jpg", "protected.jpg"):
            (self.root / name).touch()
        with patch.dict(q.SETTINGS, sensitive_files="protected*", find_key="F5"):
            w = self.window()
            w.show_files([str(self.root)])
            self.assertFalse(
                any(
                    k.key().toString() == "F5" for k in w._shell.findChildren(QShortcut)
                )
            )
            path = str(self.root / "one.jpg")
            w.show_files([path, str(self.root / "protected.jpg")])
            self.assertNotIn(
                "Batch Convert",
                [label for group in w._file_actions(path) for label, _ in group],
            )

    def test_high_contrast_controls_and_layout_sample(self):
        s = self.settings()
        s.fields["high_contrast"].setChecked(True)
        switch = s.fields["large_controls"]
        switch.setChecked(False)
        pix = switch.grab().toImage()
        self.assertNotEqual(pix.pixelColor(12, 13), pix.pixelColor(28, 13))
        switch.setChecked(True)
        self.assertGreater(switch.height(), 26)
        field = s.fields["reader_rules"]
        field.ensurePolished()
        self.assertEqual(
            field.palette().text().color().name(), s.control_colours["text"]
        )
        s.fields["metadata"].setCurrentText("Badges")
        self.assertTrue(s.layout_sample.findChildren(QLabel, "statBadge"))
        s.fields["show_icons"].setChecked(False)
        self.assertTrue(s.layout_sample.findChild(QLabel, "infoIcon").isHidden())

    def test_import_rejects_damaged_or_truncated_fields(self):
        from qv.app import profiles

        path = self.root / "invalid.json"
        for key, value in (
            ("markdown_css", "x" * 8193),
            ("reader_rules", "*.notes=markdown," * 300),
            ("code_profiles", '{"Python":{"code_size":100}}'),
            ("code_font", "\ud800"),
        ):
            with self.subTest(key=key):
                path.write_text(json.dumps({key: value}))
                with self.assertRaises(ValueError):
                    profiles.read(path)

    def test_language_override_labels_and_private_preset(self):
        from qv.app import profiles

        s = self.settings()
        value = '{"Python":{"code_weight":"bold"}}'
        profiles.stage(s, {"code_profiles": value})
        self.assertEqual(s.fields["code_profiles"].currentText(), "Python")
        self.assertEqual(s.changes()["code_profiles"], value)
        s.profiles.setCurrentText("Private")
        s.load_profile.click()
        self.assertFalse(s.fields["creative_projects"].isChecked())
