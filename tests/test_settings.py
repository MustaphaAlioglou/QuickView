import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QPushButton
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QImage
from PySide6.QtTest import QTest

import config
import integrations
from settings import Settings

app = QApplication.instance() or QApplication([])


class SettingsFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "config/quickview/quickview.conf"
        for guard in (patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root / "config"),
                                 XDG_DATA_HOME=str(self.root / "data")),
                      patch.object(config, "CONFIG_FILE", str(self.path)),
                      patch("settings.default_manager", return_value="Dolphin")):
            guard.start()
            self.addCleanup(guard.stop)

    def test_renderer_scrollbar_matches_navigation(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.resize(820, 430)
        dialog.nav.setCurrentItem(dialog.nav.findItems("Renderers", Qt.MatchExactly)[0])
        dialog.show()
        app.processEvents()
        left = dialog.nav.verticalScrollBar()
        right = dialog.pages.currentWidget().verticalScrollBar()
        # Match the scroll position and thumb length before comparing the painted controls.
        for bar in (left, right):
            bar.setRange(0, 100)
            bar.setPageStep(40)
            bar.setValue(30)
        self.assertEqual(left.grab().toImage(), right.grab().toImage())

    def test_setup_is_opt_in_and_settings_reopen_with_the_saved_choices(self):
        dialog = Settings(setup=True)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.windowTitle(), "QuickView Setup")
        self.assertEqual(dialog.nav.item(1).text(), "File Managers")
        dialog.nav.setCurrentRow(dialog.nav.count() - 1)
        self.assertEqual(dialog.next.text(), "Finish")
        self.assertTrue(dialog.managers["Dolphin"].isChecked())
        self.assertFalse(self.path.exists())
        self.assertFalse(integrations.dolphin_rc().exists())
        self.assertEqual(dialog.fields["panel_theme"].currentData(), "quicklook")
        dialog.fields["panel_theme"].setCurrentIndex(dialog.fields["panel_theme"].findData("breeze"))
        dialog.fields["pdf_max_pages"].setValue(83)
        dialog.save()
        self.assertEqual(integrations.dolphin_shortcuts(), ["Space"])
        saved = Settings()
        self.addCleanup(saved.deleteLater)
        self.assertEqual(saved.fields["panel_theme"].currentData(), "breeze")
        self.assertEqual(saved.fields["pdf_max_pages"].value(), 83)
        self.assertTrue(saved.managers["Dolphin"].isChecked())
        self.assertTrue(any(b.text() == "Test Preview" for b in saved.findChildren(QPushButton)))

    def test_source_engine_and_theme_are_optional_and_persist(self):
        with patch("settings.shiki_installed", return_value=True):
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
            engine = dialog.fields["highlighter"]
            self.assertEqual(engine.currentData(), "pygments")
            engine.setCurrentIndex(engine.findData("shiki"))
            theme = dialog.fields["shiki_theme"]
            theme.setCurrentIndex(theme.findData("nord"))
            dialog.save()
            saved = Settings()
            self.addCleanup(saved.deleteLater)
            self.assertEqual(saved.fields["highlighter"].currentData(), "shiki")
            self.assertEqual(saved.fields["shiki_theme"].currentData(), "nord")
            self.assertEqual(saved.fields["code_style"].currentData(), "one-dark")

    def test_uninstalled_shiki_cannot_be_selected(self):
        with patch("settings.shiki_installed", return_value=False):
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
            engine = dialog.fields["highlighter"]
            self.assertFalse(engine.model().item(engine.findData("shiki")).isEnabled())
            self.assertTrue(dialog.fields["shiki_theme"].isHidden())

    def test_specialist_settings_survive_reopening(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        for key, value in (("media_volume", 64), ("image_zoom", 175), ("folder_zoom", 125),
                           ("sidebar_width", 310), ("code_size", 16), ("thumbnail_limit", 40)):
            dialog.fields[key].setValue(value)
        dialog.fields["media_autoplay"].setCurrentIndex(dialog.fields["media_autoplay"].findData("off"))
        dialog.fields["folder_mode"].setCurrentIndex(dialog.fields["folder_mode"].findData("tree"))
        dialog.save()
        saved = config.load(self.path)
        self.assertEqual(saved["media_volume"], 64)
        self.assertEqual(saved["media_autoplay"], "off")
        self.assertEqual(saved["folder_mode"], "tree")
        self.assertEqual(saved["thumbnail_limit"], 40)
        self.assertEqual(saved["code_size"], 16)
        self.assertEqual(saved["image_zoom"], 175)

    def test_daemon_adopts_new_panel_choice_on_the_next_preview(self):
        import quickview as q
        from PySide6.QtTest import QTest
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.dismiss)
        initial = q.SETTINGS.copy()
        self.addCleanup(q.apply_settings, initial)
        choice = "breeze" if w.theme_name == "quicklook" else "quicklook"
        self.path.parent.mkdir(parents=True)
        w.watch_settings()
        config.save({"panel_theme": choice}, self.path)
        QTest.qWait(100)
        w.show_files([str(self.root / "missing")])
        self.assertEqual(w.theme_name, choice)
        self.assertEqual(w.titlebar.layout().indexOf(w.titlebar.close_btn) == 0, choice == "quicklook")

    def test_first_apply_installs_the_checked_manager(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.save()
        self.assertEqual(integrations.dolphin_shortcuts(), ["Space"])

    def test_setup_demo_samples_and_conflicts_are_read_only(self):
        self.root.joinpath("config").mkdir()
        self.root.joinpath("config/kglobalshortcutsrc").write_text("[Other]\nkey=Space,none,Action")
        dialog = Settings(setup=True)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual([dialog.nav.item(i).text() for i in range(dialog.nav.count())],
                         ["Welcome", "File Managers", "Shortcuts", "Appearance",
                          "Preview Support", "Test Preview", "Ready"])
        self.assertIn("Other", dialog.shortcuts.text())
        QTest.keyClick(dialog, Qt.Key_Space)
        self.assertTrue(dialog.demo.isChecked())
        QTest.keyClick(dialog, Qt.Key_Space)
        self.assertFalse(dialog.demo.isChecked())
        with patch("settings.subprocess.Popen") as launch:
            for sample in ("Image", "Audio", "Document", "Code"):
                dialog.test_preview(sample)
                path = Path(launch.call_args.args[0][-1])
                if sample == "Image":
                    self.assertFalse(QImage(str(path)).isNull())
                else:
                    self.assertTrue(path.read_bytes().startswith(
                        {"Audio": b"RIFF", "Document": b"%PDF", "Code": b"def "}[sample]))
        self.assertFalse(self.path.exists())
        self.assertFalse(integrations.dolphin_rc().exists())

    def test_custom_keys_validate_and_startup_requires_explicit_change(self):
        with patch("settings.startup_state", return_value="enabled"), \
             patch("settings.set_startup") as change:
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
            for key in ("Q", "Ctrl+Q", "Enter", "Menu"):
                dialog.fields["find_key"].setKeySequence(QKeySequence(key))
                with self.assertRaises(ValueError):
                    dialog.changes()
            self.assertIn("Archive", dialog.checks.text())
            dialog.fields["find_key"].setKeySequence(QKeySequence("F11"))
            dialog.save()
            self.assertIn("F11", dialog.status.text())
            self.assertFalse(self.path.exists())
            dialog.fields["find_key"].setKeySequence(QKeySequence("Ctrl+G"))
            dialog.save()
            change.assert_not_called()
            self.assertEqual(config.load(self.path)["find_key"], "Ctrl+G")
            saved = Settings()
            self.addCleanup(saved.deleteLater)
            saved.startup.setChecked(False)
            saved.save()
            change.assert_called_once_with(False)

    def test_actions_hide_and_reorder_independently(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        actions = dialog.action_list
        first = actions.item(0)
        first.setCheckState(Qt.Unchecked)
        dialog.save()
        values = config.load(self.path)
        self.assertEqual(values["disabled_actions"], first.text())
        self.assertEqual(values["action_order"], "default")
        saved = Settings()
        self.addCleanup(saved.deleteLater)
        self.assertEqual(saved.action_list.item(0).checkState(), Qt.Unchecked)
        top = saved.action_list.takeItem(3)
        saved.action_list.insertItem(0, top)
        saved.save()
        self.assertEqual(config.load(self.path)["action_order"].split("|")[0], top.text())

    def test_preview_samples_follow_appearance_and_font_settings(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        before = dialog.panel_sample.styleSheet()
        dialog.fields["corner_radius"].setValue(25)
        self.assertNotEqual(dialog.panel_sample.styleSheet(), before)
        dialog.fields["code_size"].setValue(17)
        self.assertEqual(dialog.code_sample.font().pixelSize(), 17)
        self.assertIn("QuickView", dialog.code_sample.toPlainText())
        dialog.fields["thumbnail_quality"].setValue(64)
        dialog.save()
        self.assertEqual(config.load(self.path)["thumbnail_quality"], 64)

    def test_follow_and_focus_settings_are_independent(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        for key in ("close_on_blur", "follow_dolphin"):
            field = dialog.fields[key]
            self.assertEqual(field.currentData(), "on")
            field.setCurrentIndex(field.findData("off"))
        dialog.save()
        for key in ("close_on_blur", "follow_dolphin"):
            self.assertEqual(config.load(self.path)[key], "off")

    def test_setup_navigation_needs_consent_and_applies_only_on_finish(self):
        with patch("settings.desktop_accessibility", side_effect=lambda enable=False: enable) as access:
            dialog = Settings(setup=True)
            self.addCleanup(dialog.deleteLater)
            self.assertEqual(dialog.fields["follow_dolphin"].currentData(), "on")
            self.assertEqual(dialog.fields["close_on_blur"].currentData(), "on")
            self.assertFalse(dialog.enable_access.isHidden())
            self.assertFalse(dialog.enable_access.isChecked())
            self.assertIn("other local", dialog.follow_status.text())
            dialog.enable_access.setChecked(True)
            dialog.nav.setCurrentRow(dialog.nav.count() - 1)
            self.assertIn("Enable Desktop Accessibility", dialog.summary.text())
            self.assertIn("Follow Dolphin", dialog.summary.text())
            self.assertNotIn("not assigned", dialog.summary.text())
            self.assertNotIn("Repair", [b.text() for b in dialog.findChildren(QPushButton)])
            self.assertFalse(any(call.kwargs.get("enable") for call in access.call_args_list))
            dialog.save()
            access.assert_called_with(enable=True)
            self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
            self.assertEqual(integrations.dolphin_shortcuts(), ["Space"])

    def test_accessibility_is_optional_and_scoped_to_dolphin(self):
        for setup, choice in [(True, "skip"), (False, "off"), (True, "other")]:
            with patch("settings.desktop_accessibility", return_value=False) as access:
                dialog = Settings(setup=setup)
                self.addCleanup(dialog.deleteLater)
                if choice != "skip":
                    dialog.enable_access.setChecked(True)
                    if choice == "other":
                        dialog.managers["Dolphin"].setChecked(False)
                    else:
                        field = dialog.fields["follow_dolphin"]
                        field.setCurrentIndex(field.findData("off"))
                    self.assertTrue(dialog.enable_access.isHidden())
                dialog.save()
                self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
                self.assertFalse(any(call.kwargs.get("enable") for call in access.call_args_list))

    def test_accessibility_checks_and_office_fallback(self):
        with patch("settings.desktop_accessibility", return_value=True) as access, \
             patch("renderers.office_suite", return_value=""):
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
            self.assertTrue(dialog.enable_access.isHidden())
            self.assertIn("Ready", dialog.follow_status.text())
            self.assertIn("Built In", dialog.checks.text())
            access.side_effect = ValueError("Install PyGObject and AT-SPI.")
            dialog.refresh()
            self.assertIn("PyGObject", dialog.follow_status.text())
            self.assertTrue(dialog.enable_access.isHidden())

    def test_failed_accessibility_change_offers_retry(self):
        with patch("settings.desktop_accessibility", return_value=False):
            dialog = Settings(setup=True)
            self.addCleanup(dialog.deleteLater)
            dialog.enable_access.setChecked(True)
            dialog.save()
            self.assertIn("accessibility", dialog.status.text())
            self.assertNotEqual(dialog.result(), dialog.DialogCode.Accepted)
            self.assertFalse(integrations.state_file().exists())
            self.assertFalse(integrations.dolphin_rc().exists())
            self.assertFalse(self.path.exists())
            dialog.enable_access.setChecked(False)
            dialog.save()
            self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)

    def test_failed_apply_does_not_leave_shortcuts_when_retrying_without_dolphin(self):
        integrations.apply(set(), "Space")
        config.save({"pdf_max_pages": 54}, self.path)
        with patch("settings.desktop_accessibility", return_value=False):
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
            dialog.managers["Dolphin"].setChecked(True)
            dialog.enable_access.setChecked(True)
            dialog.fields["pdf_max_pages"].setValue(99)
            dialog.save()
            self.assertIn("accessibility", dialog.status.text())
            self.assertEqual(config.load(self.path)["pdf_max_pages"], 54)
            dialog.managers["Dolphin"].setChecked(False)
            dialog.save()
            self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
            self.assertEqual(config.load(self.path)["pdf_max_pages"], 99)
        self.assertEqual(integrations.state()["managers"], [])
        self.assertFalse(integrations.dolphin_shortcuts())

    def test_failed_config_save_restores_previous_shortcut(self):
        integrations.apply({"Dolphin"}, "Space")
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.key.setCurrentIndex(dialog.key.findData("Ctrl+Shift+Space"))
        with patch("config.save", side_effect=OSError("read only")):
            dialog.save()
        self.assertIn("read only", dialog.status.text())
        self.assertEqual(integrations.state()["shortcut"], "Space")
        self.assertEqual(integrations.dolphin_shortcuts(), ["Space"])

    def test_repair_distinguishes_live_actions_from_saved_keys(self):
        integrations.apply({"Dolphin"}, "Space")
        with patch("settings.command", return_value="dolphin 26.08.0"), \
             patch("settings.shutil.which", return_value="dolphin"):
            dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        windows = [("Documents", "org.kde.dolphin-1", "/dolphin/Dolphin_1", True),
                   ("Downloads", "org.kde.dolphin-2", "/dolphin/Dolphin_2", False)]
        self.assertIn("right-click", dialog.shortcuts.text())
        self.assertIn("Esc", dialog.shortcuts.text())
        with patch("integrations.dolphin_windows", return_value=windows):
            dialog.repair()
        self.assertIn("Saved shortcut: Space", dialog.shortcuts.text())
        self.assertIn("1 of 2", dialog.shortcuts.text())
        self.assertIn("Quick Look", dialog.shortcuts.text())
        button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Dolphin Shortcuts")
        self.assertFalse(button.isHidden())
        with patch("integrations.open_dolphin_shortcuts") as open_dialog:
            button.click()
            open_dialog.assert_called_once_with("org.kde.dolphin-1", "/dolphin/Dolphin_1")
        dialog.managers["Dolphin"].setChecked(False)
        self.assertTrue(button.isHidden())

    def test_dolphin_recovery_is_visible_during_setup_even_on_26_12(self):
        with patch("settings.command", return_value="dolphin 26.12.0"), \
             patch("settings.shutil.which", return_value="dolphin"):
            dialog = Settings(setup=True)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("right-click", dialog.shortcuts.text())
        self.assertIn("Esc", dialog.shortcuts.text())
        dialog.key.setCurrentIndex(dialog.key.findData(""))
        self.assertNotIn("Esc", dialog.shortcuts.text())

    def test_integrations_only_list_apps_that_handle_files(self):
        from PySide6.QtWidgets import QLabel
        with patch("craft.installed", return_value=True):
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
        self.assertNotIn("Launch", [b.text() for b in dialog.findChildren(QPushButton)])
        labels = [label.text() for label in dialog.findChildren(QLabel)]
        self.assertIn("PdfCraft", labels)
        self.assertNotIn("NoteCraft", labels)


if __name__ == "__main__":
    unittest.main()
