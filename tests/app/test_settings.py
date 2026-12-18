import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QPushButton
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QImage
from PySide6.QtTest import QTest

from qv.desktop import config
from qv.desktop import integrations
from qv.app.settings import Settings, default_manager

app = QApplication.instance() or QApplication([])


class DefaultManager(unittest.TestCase):
    def test_cosmic_desktop_id_requires_the_installed_file_manager(self):
        with patch("qv.app.settings.command", return_value="com.system76.CosmicFiles.desktop"), \
                patch("qv.app.settings.shutil.which") as which:
            which.return_value = "/usr/bin/cosmic-files"
            self.assertEqual(default_manager(), "COSMIC Files")
            which.assert_called_once_with("cosmic-files")
            which.return_value = None
            self.assertIsNone(default_manager())


class SettingsFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "config/quickview/quickview.conf"
        for guard in (patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root / "config"),
                                 XDG_DATA_HOME=str(self.root / "data")),
                      patch.object(config, "CONFIG_FILE", str(self.path)),
                      patch("qv.app.settings.default_manager", return_value="Dolphin")):
            guard.start()
            self.addCleanup(guard.stop)

    def test_dock_preference_and_scratchpad_shortcut_survive_reopening(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.windowTitle(), "Quick View Settings")
        mode = dialog.fields["show_in"]
        self.assertEqual(mode.currentData(), "both")
        mode.setCurrentIndex(mode.findData("tray"))
        dialog.fields["scratchpad_key"].setKeySequence(QKeySequence("Ctrl+Alt+J"))
        dialog.save()
        saved = config.load(self.path)
        self.assertEqual(saved["show_in"], "tray")
        self.assertEqual(saved["scratchpad_key"], "Ctrl+Alt+J")

    def test_compact_code_controls_use_yellow_and_step_from_either_end(self):
        from PySide6.QtCore import QPoint
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.resize(820, 640)
        dialog.nav.setCurrentItem(dialog.nav.findItems("Code", Qt.MatchExactly)[0])
        dialog.show()
        app.processEvents()
        self.assertEqual(dialog.next.grab().toImage().pixelColor(9, 9).name(), "#feb802")
        wrap = dialog.fields["code_wrap"]
        wrap.setChecked(True)
        self.assertEqual(wrap.grab().toImage().pixelColor(14, 12).name(), "#feb802")
        self.assertEqual(wrap.y(), dialog.fields["code_minimap"].y())
        size = dialog.fields["code_size"]
        self.assertEqual(size.y(), dialog.fields["code_indent"].y())
        self.assertLessEqual(dialog.fields["highlighter"].height(), 28)
        self.assertEqual(dialog.pages.currentWidget().verticalScrollBar().maximum(), 0)
        self.assertEqual(dialog.nav.verticalScrollBar().maximum(), 0)
        self.assertGreaterEqual(size.lineEdit().width(), size.fontMetrics().horizontalAdvance(size.text()) + 4)
        value = size.value()
        for x, expected in [(10, value - 1), (size.width() - 10, value)]:
            QTest.mouseClick(size, Qt.LeftButton, pos=QPoint(x, size.height() // 2))
            self.assertEqual(size.value(), expected)
        dialog.reject()

    def test_navigation_icons_and_switches_work_without_an_icon_theme(self):
        from PySide6.QtWidgets import QCheckBox
        from PySide6.QtGui import QIcon
        with patch.object(QIcon, "fromTheme", return_value=QIcon()):
            dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.nav.iconSize().toTuple(), (30, 30))
        images = set()
        for i in range(dialog.nav.count()):
            item = dialog.nav.item(i)
            self.assertIn((120, 120), [size.toTuple() for size in item.icon().availableSizes()], item.text())
            image = item.icon().pixmap(30).toImage()
            self.assertEqual(image.size().toTuple(), (30, 30), item.text())
            self.assertEqual(item.icon().pixmap(30, QIcon.Selected).toImage(), image, item.text())
            images.add(bytes(image.constBits()))
        self.assertEqual(len(images), dialog.nav.count())
        self.assertIsInstance(dialog.fields["live_reload"], QCheckBox)
        dialog.fields["live_reload"].click()
        self.assertEqual(dialog.changes(), {"live_reload": "off"})
        self.assertIn("1", dialog.pending.text())
        dialog.search.setText("Live Reload")
        self.assertEqual(dialog.results.count(), 1)
        self.assertFalse(self.path.exists())

    def test_reset_section_is_staged_and_only_affects_current_preferences(self):
        config.save({"media_volume": 45, "media_autoplay": "off"}, self.path)
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.fields["folder_zoom"].setValue(150)
        dialog.nav.setCurrentItem(dialog.nav.findItems("Media", Qt.MatchExactly)[0])
        dialog.reset.click()
        self.assertEqual(dialog.changes(), {"media_volume": 100, "media_autoplay": "on",
                                            "folder_zoom": 150})
        dialog.reject()
        self.assertEqual(config.load(self.path)["media_volume"], 45)

    def test_sample_can_try_unsaved_settings_without_writing_them(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.fields["image_zoom"].setValue(150)
        with patch("qv.app.window.QuickView") as preview, patch("qv.app.settings.subprocess.Popen"):
            dialog.test_preview("Image")
            window = preview.return_value
            self.assertEqual(window._pending_settings["image_zoom"], 150)
            self.assertTrue(Path(window.show_files.call_args.args[0][0]).exists())
            dialog.test_preview("Folder")
            self.assertGreater(len(list(Path(window.show_files.call_args.args[0][0]).iterdir())), 1)
        self.assertFalse(self.path.exists())

    def test_diagnostics_filter_and_copy_do_not_include_log_contents(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.log.setPlainText("/private/user/file")
        dialog.missing.click()
        table = dialog.checks
        for row in range(table.topLevelItemCount()):
            item = table.topLevelItem(row)
            self.assertEqual(item.isHidden(), item.text(1) != "Unavailable")
        with patch("qv.app.settings.QApplication.clipboard") as clipboard:
            dialog.copy_report.click()
        report = clipboard.return_value.setText.call_args.args[0]
        self.assertIn("Sandbox", report)
        self.assertNotIn("/private/user/file", report)

    def test_search_finds_a_setting_and_keeps_unsaved_values(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.resize(820, 340)
        dialog.show()
        QTest.qWait(15)
        dialog.fields["folder_zoom"].setValue(125)
        dialog.nav.setFocus()
        QTest.keyClick(dialog, Qt.Key_F, Qt.ControlModifier)
        self.assertTrue(dialog.search.hasFocus())
        QTest.keyClicks(dialog.search, "initial ZOOM")
        self.assertEqual(dialog.results.count(), 2)
        QTest.keyClick(dialog.search, Qt.Key_Down)
        QTest.keyClick(dialog.search, Qt.Key_Return)
        self.assertEqual(dialog.nav.currentItem().text(), "Folders")
        self.assertTrue(dialog.fields["folder_zoom"].hasFocus())
        self.assertEqual(dialog.fields["folder_zoom"].value(), 125)
        self.assertFalse(self.path.exists())
        QTest.keyClick(dialog, Qt.Key_F, Qt.ControlModifier)
        QTest.keyClicks(dialog.search, "additional formats")
        QTest.keyClick(dialog.search, Qt.Key_Return)
        app.processEvents()
        self.assertTrue(dialog.fields["extra_readers"].hasFocus())
        self.assertGreater(dialog.pages.currentWidget().verticalScrollBar().value(), 0)
        dialog.next.click()
        self.assertEqual(config.load(self.path)["folder_zoom"], 125)

    def test_search_opens_pages_and_clears_without_saving_or_closing(self):
        wizard = Settings(setup=True)
        self.addCleanup(wizard.deleteLater)
        self.assertFalse(hasattr(wizard, "search"))
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        QTest.qWait(15)
        dialog.search.setFocus()
        QTest.keyClicks(dialog.search, "not a setting")
        QTest.keyClick(dialog.search, Qt.Key_Return)
        self.assertTrue(dialog.isVisible())
        self.assertFalse(self.path.exists())
        QTest.keyClick(dialog.search, Qt.Key_Escape)
        self.assertEqual(dialog.search.text(), "")
        self.assertTrue(dialog.nav.isVisible())
        QTest.keyClicks(dialog.search, "appearance")
        QTest.mouseClick(dialog.results.viewport(), Qt.LeftButton,
                         pos=dialog.results.visualItemRect(dialog.results.item(0)).center())
        self.assertEqual(dialog.nav.currentItem().text(), "Appearance")
        self.assertTrue(dialog.nav.isVisible())
        self.assertFalse(self.path.exists())

    def test_search_locates_options_and_checkboxes_without_toggling(self):
        with patch("qv.app.settings.shiki_installed", return_value=False):
            dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        QTest.qWait(15)
        dialog.search.setText("Shiki")
        QTest.keyClick(dialog.search, Qt.Key_Return)
        self.assertTrue(dialog.fields["highlighter"].hasFocus())
        self.assertEqual(dialog.fields["highlighter"].currentData(), "pygments")
        dialog.search.setText("Dolphin")
        item = dialog.results.findItems("Dolphin\nFile Managers", Qt.MatchExactly)[0]
        dialog.results.setCurrentItem(item)
        QTest.keyClick(dialog.results, Qt.Key_Return)
        self.assertTrue(dialog.managers["Dolphin"].hasFocus())
        self.assertTrue(dialog.managers["Dolphin"].isChecked())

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
        # Search takes space above the left scrollbar. Compare both at the same size and position.
        height = min(left.height(), right.height())
        for bar in (left, right):
            self.assertEqual(bar.width(), 10)
            bar.setFixedHeight(height)
            bar.setRange(0, 100)
            bar.setPageStep(40)
            bar.setValue(30)
        self.assertEqual(left.grab().toImage(), right.grab().toImage())

    def test_setup_is_opt_in_and_settings_reopen_with_the_saved_choices(self):
        dialog = Settings(setup=True)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.windowTitle(), "Quick View Setup")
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

    @patch("qv.app.settings.command", return_value="dolphin 26.12.0")
    @patch("qv.app.settings.shutil.which", return_value="dolphin")
    def test_setup_shortcut_trial_only_runs_after_a_successful_finish(self, *_):
        dialog = Settings(setup=True)
        self.addCleanup(dialog.deleteLater)
        dialog.nav.setCurrentRow(dialog.nav.count() - 1)
        self.assertFalse(dialog.test_dolphin.isChecked())
        dialog.key.setCurrentIndex(dialog.key.findData("Ctrl+Shift+Space"))
        dialog.test_dolphin.setChecked(True)
        with patch("qv.app.settings.subprocess.Popen") as launch, patch("qv.app.settings.QMessageBox.information") as info:
            def during_test(*_):
                path = Path(launch.call_args.args[0][-1])
                self.assertFalse(QImage(str(path)).isNull())
                self.assertEqual(path.name, "QuickView.png")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(list(path.parent.iterdir()), [path])
            info.side_effect = during_test
            with patch("qv.desktop.config.save", side_effect=OSError("read only")):
                dialog.next.click()
            launch.assert_not_called()
            self.assertFalse(integrations.state_file().exists())
            dialog.next.click()
            launch.assert_called_once()
            command = launch.call_args.args[0]
            self.assertEqual(command[:3], ["dolphin", "--new-window", "--select"])
            self.assertFalse(Path(command[-1]).parent.exists())
            self.assertIn("Ctrl+Shift+Space", info.call_args.args[2])
            self.assertEqual(integrations.dolphin_shortcuts(), ["Ctrl+Shift+Space"])
            self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)

    @patch("qv.app.settings.command", return_value="dolphin 26.12.0")
    @patch("qv.app.settings.shutil.which", return_value="dolphin")
    def test_dolphin_trial_is_unavailable_for_menu_only_or_cancelled_setup(self, *_):
        dialog = Settings(setup=True)
        self.addCleanup(dialog.deleteLater)
        dialog.nav.setCurrentRow(dialog.nav.count() - 1)
        dialog.test_dolphin.setChecked(True)
        dialog.key.setCurrentIndex(dialog.key.findData(""))
        self.assertTrue(dialog.test_dolphin.isHidden())
        dialog.key.setCurrentIndex(dialog.key.findData("Space"))
        self.assertFalse(dialog.test_dolphin.isChecked())
        dialog.managers["Dolphin"].setChecked(False)
        self.assertTrue(dialog.test_dolphin.isHidden())
        dialog.managers["Dolphin"].setChecked(True)
        dialog.test_dolphin.setChecked(True)
        with patch("qv.app.settings.subprocess.Popen") as launch:
            dialog.reject()
            launch.assert_not_called()
        self.assertFalse(integrations.state_file().exists())

    @patch("qv.app.settings.command", return_value="dolphin 26.12.0")
    @patch("qv.app.settings.shutil.which", return_value="dolphin")
    def test_settings_tests_only_the_saved_dolphin_key_without_applying(self, *_):
        integrations.apply({"Dolphin"}, "Space")
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.nav.setCurrentRow(2)
        self.assertTrue(dialog.test_dolphin.isEnabled())
        with patch("qv.app.settings.subprocess.Popen") as launch:
            dialog.key.setCurrentIndex(dialog.key.findData("Ctrl+Shift+Space"))
            self.assertFalse(dialog.test_dolphin.isEnabled())
            dialog.test_dolphin.click()
            launch.assert_not_called()
            dialog.key.setCurrentIndex(dialog.key.findData("Space"))
            dialog.test_dolphin.click()
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0][:3], ["dolphin", "--new-window", "--select"])
            path = Path(launch.call_args.args[0][-1])
            self.assertFalse(QImage(str(path)).isNull())
            self.assertIn("Space", dialog.status.text())
            launch.side_effect = OSError("Dolphin failed")
            dialog.test_dolphin.click()
            self.assertIn("Dolphin failed", dialog.status.text())
            self.assertFalse(Path(launch.call_args.args[0][-1]).parent.exists())
            self.assertTrue(path.is_file())
        dialog.reject()
        self.assertFalse(path.parent.exists())
        self.assertFalse(self.path.exists())

    def test_shortcut_trial_keeps_files_added_to_the_open_folder(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        with patch("qv.app.settings.subprocess.Popen") as launch:
            dialog.try_dolphin()
        sample = Path(launch.call_args.args[0][-1])
        self.assertTrue(sample.parent.name.startswith("quickview-test-"))
        other = sample.parent / "keep.txt"
        with other.open("x") as stream:
            stream.write("keep")
        self.addCleanup(sample.parent.rmdir)
        self.addCleanup(other.unlink, missing_ok=True)
        dialog.reject()
        self.assertFalse(sample.exists())
        self.assertEqual(other.read_text(), "keep")

    def test_shortcut_trial_preserves_a_replaced_sample(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        with patch("qv.app.settings.subprocess.Popen") as launch:
            dialog.try_dolphin()
        sample = Path(launch.call_args.args[0][-1])
        self.assertTrue(sample.parent.name.startswith("quickview-test-"))
        self.addCleanup(lambda: sample.parent.exists() and sample.parent.rmdir())
        self.addCleanup(sample.unlink, missing_ok=True)
        sample.write_text("user edit")
        dialog.reject()
        self.assertTrue(sample.is_file())
        self.assertEqual(sample.read_text(), "user edit")

    def test_source_engine_and_theme_are_optional_and_persist(self):
        with patch("qv.app.settings.shiki_installed", return_value=True):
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

    @patch("qv.app.settings.shiki_installed", return_value=True)
    def test_imported_theme_is_staged_until_apply_and_reopens_offline(self, _):
        from qv.desktop import code_themes
        import json
        from tests.desktop.test_code_themes import THEME
        theme, = code_themes.read_themes(json.dumps(THEME).encode())
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.use_theme(theme)
        key = dialog.changes()["shiki_theme"]
        self.assertNotIn("panel_theme", dialog.changes())
        self.assertEqual(dialog.changes()["highlighter"], "shiki")
        self.assertFalse((self.path.parent / "themes").exists())
        dialog.save()
        saved = Settings()
        self.addCleanup(saved.deleteLater)
        self.assertEqual(saved.fields["shiki_theme"].currentData(), key)
        self.assertIn("Sun", saved.fields["shiki_theme"].currentText())
        self.assertEqual(code_themes.resolve(key), theme)
        for file in (self.path.parent / "themes").iterdir():
            file.unlink()
        self.assertIsNone(code_themes.resolve(key))
        repair = Settings()
        self.addCleanup(repair.deleteLater)
        repair.use_theme(theme)
        self.assertIn("Sun", repair.fields["shiki_theme"].currentText())
        self.assertEqual(repair.pending.text(), "1 Unsaved Change")
        self.assertIsNone(code_themes.resolve(key))
        repair.save()
        self.assertEqual(code_themes.resolve(key), theme)

    @unittest.skipUnless(Path("src/shiki/node_modules/shiki").is_dir(), "Optional Shiki")
    def test_code_sample_retains_fallback_when_theme_has_no_matching_rules(self):
        from qv.desktop import code_themes
        import json
        from qv.app.settings import shiki_installed
        from tests.desktop.test_code_themes import THEME
        if not shiki_installed():
            self.skipTest("System Node.js unavailable")
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.nav.setCurrentItem(dialog.nav.findItems("Code", Qt.MatchExactly)[0])
        sample = dialog.code_sample
        original = sample.styleSheet()
        for scope, matches in (("keyword.control.ruby", False), ("keyword", True)):
            rules = [dict(THEME["tokenColors"][0], scope=scope)]
            theme, = code_themes.read_themes(json.dumps(dict(THEME, tokenColors=rules)).encode())
            dialog.use_theme(theme)
            self.assertTrue(dialog.sample_job.waitForFinished(5000))
            self.assertEqual(sample.styleSheet() != original, matches)

    def test_staged_accent_matches_reopened_settings_and_preview(self):
        import json

        from qv.desktop import code_themes
        from qv.app import window as quickview
        from tests.desktop.test_code_themes import THEME

        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        imported, = code_themes.read_themes(json.dumps(THEME).encode())
        dialog.use_theme(imported, "panel_theme")
        picker = dialog.fields["accent"]
        picker.addItem("Lime", "#ccff22")
        picker.setCurrentIndex(picker.count() - 1)
        staged = dialog.colours()
        dialog.save()
        reopened = Settings()
        self.addCleanup(reopened.deleteLater)
        with patch.dict(quickview.SETTINGS, config.load(self.path)):
            window = quickview.QuickView()
            self.addCleanup(window.deleteLater)
            self.addCleanup(window.pool.shutdown)
            for panel in (staged, reopened.colours(), window.theme):
                for role in ("accent", "sel_tree", "sel_table", "slider_handle"):
                    self.assertEqual(panel[role], "#ccff22", role)
                self.assertEqual(panel["accent_text"], "#000000")
                self.assertEqual(panel["line"], staged["line"])
                self.assertNotEqual(panel["line"], panel["bg"])

    def test_vscode_panel_colours_are_independent_and_auto_can_follow_them(self):
        from qv.desktop import code_themes
        import json
        from qv.desktop import theme
        from tests.desktop.test_code_themes import THEME
        data = dict(THEME, colors={**THEME["colors"], "sideBar.background": "#eeeeee",
                                   "button.background": "#531dbc", "input.background": "#fefefe",
                                   "panel.border": "#00000000"})
        imported, = code_themes.read_themes(json.dumps(data).encode())
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        dialog.use_theme(imported, "panel_theme")
        self.assertEqual(set(dialog.changes()), {"panel_theme"})
        panel = dialog.colours()
        self.assertEqual(panel["bg"], "#fafafa")
        self.assertEqual(panel["bg_alt"], "#eeeeee")
        self.assertEqual(panel["active"], "#531dbc")
        self.assertEqual(panel["surface_alt"], "#fefefe")
        self.assertNotEqual(panel["line"], panel["bg"])
        self.assertNotIn("panel.border", imported["colors"])
        dialog.save()
        key = config.load(self.path)["panel_theme"]
        self.assertEqual(theme.load(key)["bg"], "#fafafa")
        self.assertEqual(code_themes.syntax("auto", key, False), imported)
        self.assertEqual(code_themes.syntax("nord", key, False), "nord")
        saved = Settings()
        self.addCleanup(saved.deleteLater)
        self.assertEqual(saved.fields["panel_theme"].currentText(), "Sun")
        self.assertGreaterEqual(saved.fields["shiki_theme"].findData(key), 0)

    @patch("qv.app.settings.shiki_installed", return_value=True)
    def test_import_picker_loads_variants_locally_and_cancel_discards_them(self, _):
        from qv.desktop.settings_ui import ThemeBrowser
        from tests.desktop.test_code_themes import pack
        path = self.root / "example.vsix"
        path.write_bytes(pack())
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        picker = ThemeBrowser(dialog)
        picker.run("file", str(path))
        self.assertTrue(picker.job.waitForFinished(5000))
        self.assertEqual(picker.list.count(), 2, picker.status.text())
        picker.list.setCurrentRow(1)
        picker.choose.click()
        self.assertEqual(dialog.fields["shiki_theme"].currentText(), "Dusk")
        dialog.reject()
        self.assertFalse(self.path.exists())
        self.assertFalse((self.path.parent / "themes").exists())

    def test_uninstalled_shiki_cannot_be_selected(self):
        with patch("qv.app.settings.shiki_installed", return_value=False):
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
        dialog.fields["media_autoplay"].setChecked(False)
        self.assertTrue(dialog.fields["hover_previews"].isChecked())
        dialog.fields["hover_previews"].setChecked(False)
        dialog.fields["folder_mode"].setCurrentIndex(dialog.fields["folder_mode"].findData("tree"))
        dialog.save()
        saved = config.load(self.path)
        self.assertEqual(saved["media_volume"], 64)
        self.assertEqual(saved["media_autoplay"], "off")
        self.assertEqual(saved["hover_previews"], "off")
        self.assertEqual(saved["folder_mode"], "tree")
        self.assertEqual(saved["thumbnail_limit"], 40)
        self.assertEqual(saved["code_size"], 16)
        self.assertEqual(saved["image_zoom"], 175)

    def test_first_preview_uses_pending_colours_on_the_title_bar(self):
        from qv.app import window as q
        from tests.desktop.test_code_themes import THEME
        self.addCleanup(q.apply_settings, q.SETTINGS.copy())
        window = q.QuickView()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.dismiss)
        window._pending_settings = q.SETTINGS | {"panel_theme": dict(THEME, type="light")}
        window.show_files([str(self.root / "missing")])
        app.processEvents()
        self.assertEqual(window.panel.grab().toImage().pixelColor(150, 16).name(), "#fafafa")

    def test_daemon_adopts_new_panel_choice_on_the_next_preview(self):
        from qv.app import window as q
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
        with patch("qv.app.settings.subprocess.Popen") as launch:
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
        with patch("qv.app.settings.startup_state", return_value="enabled"), \
             patch("qv.app.settings.set_startup") as change:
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

    def test_actions_reorder_without_dragging_and_keep_selection(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.nav.setCurrentItem(dialog.nav.findItems("Actions", Qt.MatchExactly)[0])
        dialog.show()
        app.processEvents()
        actions = dialog.action_list
        actions.setFocus()
        actions.setCurrentRow(1)
        item = actions.currentItem()
        QTest.keyClick(actions, Qt.Key_Space)
        QTest.keyClick(actions, Qt.Key_Up, Qt.AltModifier)
        self.assertIs(actions.item(0), item)
        self.assertIs(actions.currentItem(), item)
        self.assertEqual(item.checkState(), Qt.Unchecked)
        self.assertEqual(dialog.pending.text(), "2 Unsaved Changes")
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        self.assertFalse(buttons["Move Up"].isEnabled())
        buttons["Move Down"].click()
        self.assertIs(actions.item(1), item)
        self.assertIs(actions.currentItem(), item)
        self.assertEqual(dialog.pending.text(), "1 Unsaved Change")
        QTest.keyClick(actions, Qt.Key_Down, Qt.AltModifier)
        self.assertIs(actions.item(2), item)
        self.assertIs(actions.currentItem(), item)
        buttons["Move Up"].click()
        self.assertIs(actions.item(1), item)
        self.assertFalse(self.path.exists())

    def test_setup_announces_the_current_step_and_heading_when_advancing(self):
        from PySide6 import QtGui
        if not hasattr(QtGui, "QAccessibleAnnouncementEvent"):
            self.skipTest("This Qt version does not provide announcements")
        with patch.object(QtGui.QAccessible, "isActive", return_value=True), \
                patch.object(QtGui.QAccessible, "updateAccessibility") as announce:
            dialog = Settings(setup=True)
            self.addCleanup(dialog.deleteLater)
            self.addCleanup(dialog.close)
            announce.assert_not_called()
            dialog.show()
            app.processEvents()
            dialog.next.click()
            announce.assert_called_once()
            event, = announce.call_args.args
            self.assertEqual(event.message(), "Step 2 of 7 File Managers")
            announce.reset_mock()
            dialog.back.click()
            announce.assert_called_once()
            event, = announce.call_args.args
            self.assertEqual(event.message(), "Step 1 of 7 Preview Files")

    def test_focusable_panels_and_previews_have_accessible_names(self):
        from PySide6.QtGui import QAccessible
        for setup in (False, True):
            dialog = Settings(setup=setup)
            self.addCleanup(dialog.deleteLater)
            panels = [dialog.pages.widget(i) for i in range(dialog.pages.count())]
            if not setup:
                panels.extend([dialog.action_list, dialog.code_sample])
            for panel in panels:
                with self.subTest(widget=panel):
                    self.assertTrue(QAccessible.queryAccessibleInterface(panel).text(QAccessible.Text.Name))

    def test_get_artcraft_activates_from_keyboard_without_applying_changes(self):
        for setup in (False, True):
            dialog = Settings(setup=setup)
            self.addCleanup(dialog.deleteLater)
            self.addCleanup(dialog.close)
            page = "Preview Support" if setup else "Integrations"
            dialog.nav.setCurrentItem(dialog.nav.findItems(page, Qt.MatchExactly)[0])
            dialog.show()
            app.processEvents()
            link = dialog.artcraft_link
            self.assertTrue(link.focusPolicy() & Qt.TabFocus)
            link.setFocus(Qt.TabFocusReason)
            with patch("PySide6.QtGui.QDesktopServices.openUrl") as open_url:
                QTest.keyClick(link, Qt.Key_Return)
                open_url.assert_called_once()
                self.assertEqual(open_url.call_args.args[0].toString(), "https://getartcraft.com/")
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog.nav.currentItem().text(), page)
            self.assertFalse(self.path.exists())

    def test_focus_is_visible_on_settings_controls(self):
        from PySide6.QtCore import QPoint
        with patch("qv.app.settings.craft.installed", return_value=True):
            dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        app.processEvents()
        for page, field in [("General", dialog.pages.widget(0)),
                            ("Code", dialog.code_sample),
                            ("File Managers", dialog.managers["Dolphin"]),
                            ("Shortcuts", dialog.fields["find_key"]),
                            ("Integrations", next(iter(dialog.integrations.values())))]:
            with self.subTest(page=page):
                dialog.nav.setCurrentItem(dialog.nav.findItems(page, Qt.MatchExactly)[0])
                dialog.nav.setFocus()
                app.processEvents()
                before = field.grab().toImage()
                field.setFocus(Qt.TabFocusReason)
                app.processEvents()
                self.assertNotEqual(field.grab().toImage(), before)
                if page in ("File Managers", "Integrations"):
                    self.assertGreaterEqual(min(field.width(), field.height()), 24)
                    checked = field.isChecked()
                    QTest.mouseClick(field, Qt.LeftButton, pos=QPoint(1, 1))
                    self.assertNotEqual(field.isChecked(), checked)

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
        self.assertIn("Quick View", dialog.code_sample.toPlainText())
        dialog.fields["thumbnail_quality"].setValue(64)
        dialog.save()
        self.assertEqual(config.load(self.path)["thumbnail_quality"], 64)

    def test_follow_and_focus_settings_are_independent(self):
        dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        for key in ("close_on_blur", "follow_dolphin"):
            field = dialog.fields[key]
            self.assertEqual(field.currentData(), "on")
            field.setChecked(False)
        dialog.save()
        for key in ("close_on_blur", "follow_dolphin"):
            self.assertEqual(config.load(self.path)[key], "off")

    def test_setup_navigation_needs_consent_and_applies_only_on_finish(self):
        with patch("qv.app.settings.desktop_accessibility", side_effect=lambda enable=False: enable) as access:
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
            with patch("qv.app.settings.desktop_accessibility", return_value=False) as access:
                dialog = Settings(setup=setup)
                self.addCleanup(dialog.deleteLater)
                if choice != "skip":
                    dialog.enable_access.setChecked(True)
                    if choice == "other":
                        dialog.managers["Dolphin"].setChecked(False)
                    else:
                        field = dialog.fields["follow_dolphin"]
                        field.setChecked(False)
                    self.assertTrue(dialog.enable_access.isHidden())
                dialog.save()
                self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
                self.assertFalse(any(call.kwargs.get("enable") for call in access.call_args_list))

    def test_accessibility_checks_and_office_fallback(self):
        with patch("qv.app.settings.desktop_accessibility", return_value=True) as access, \
             patch("qv.rendering.renderers.office_suite", return_value=""):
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
        with patch("qv.app.settings.desktop_accessibility", return_value=False):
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

    @patch("qv.app.settings.shiki_installed", return_value=True)
    @patch("qv.app.settings.startup_state", return_value="disabled")
    def test_late_failure_restores_changes_and_keeps_import_for_retry(self, *_):
        import json

        from qv.desktop import code_themes
        from tests.desktop.test_code_themes import THEME

        theme, = code_themes.read_themes(json.dumps(THEME).encode())
        integrations.apply({"Dolphin"}, "Space")
        config.save({"pdf_max_pages": 54}, self.path)
        original = self.path.read_bytes()
        startup = []
        with patch("qv.app.settings.desktop_accessibility", return_value=False) as access, \
                patch("qv.app.settings.set_startup", side_effect=startup.append):
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
            dialog.use_theme(theme)
            key = dialog.fields["shiki_theme"].currentData()
            dialog.key.setCurrentIndex(dialog.key.findData("Ctrl+Shift+Space"))
            dialog.startup.setChecked(True)
            dialog.enable_access.setChecked(True)
            dialog.next.click()
            self.assertIn("accessibility", dialog.status.text())
            self.assertFalse(dialog.result())
            self.assertIsNone(code_themes.resolve(key))
            self.assertEqual(self.path.read_bytes(), original)
            self.assertEqual(integrations.state()["shortcut"], "Space")
            self.assertEqual(integrations.dolphin_shortcuts(), ["Space"])
            self.assertEqual(startup, [True, False])

            access.return_value = True
            dialog.next.click()
            self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
            self.assertEqual(code_themes.resolve(key), theme)
            self.assertEqual(config.load(self.path)["shiki_theme"], key)
            self.assertEqual(integrations.dolphin_shortcuts(), ["Ctrl+Shift+Space"])
            self.assertEqual(startup, [True, False, True])

    def test_failed_apply_does_not_leave_shortcuts_when_retrying_without_dolphin(self):
        integrations.apply(set(), "Space")
        config.save({"pdf_max_pages": 54}, self.path)
        with patch("qv.app.settings.desktop_accessibility", return_value=False):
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
        with patch("qv.desktop.config.save", side_effect=OSError("read only")):
            dialog.save()
        self.assertIn("read only", dialog.status.text())
        self.assertEqual(integrations.state()["shortcut"], "Space")
        self.assertEqual(integrations.dolphin_shortcuts(), ["Space"])

    def test_repair_distinguishes_live_actions_from_saved_keys(self):
        integrations.apply({"Dolphin"}, "Space")
        with patch("qv.app.settings.command", return_value="dolphin 26.08.0"), \
             patch("qv.app.settings.shutil.which", return_value="dolphin"):
            dialog = Settings()
        self.addCleanup(dialog.deleteLater)
        windows = [("Documents", "org.kde.dolphin-1", "/dolphin/Dolphin_1", True),
                   ("Downloads", "org.kde.dolphin-2", "/dolphin/Dolphin_2", False)]
        self.assertIn("right-click", dialog.shortcuts.text())
        self.assertIn("Esc", dialog.shortcuts.text())
        with patch("qv.desktop.integrations.dolphin_windows", return_value=windows):
            dialog.repair()
        self.assertIn("Saved shortcut: Space", dialog.shortcuts.text())
        self.assertIn("1 of 2", dialog.shortcuts.text())
        self.assertIn("Quick View", dialog.shortcuts.text())
        button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Dolphin Shortcuts")
        self.assertFalse(button.isHidden())
        with patch("qv.desktop.integrations.open_dolphin_shortcuts") as open_dialog:
            button.click()
            open_dialog.assert_called_once_with("org.kde.dolphin-1", "/dolphin/Dolphin_1")
        dialog.managers["Dolphin"].setChecked(False)
        self.assertTrue(button.isHidden())

    def test_dolphin_recovery_is_visible_during_setup_even_on_26_12(self):
        with patch("qv.app.settings.command", return_value="dolphin 26.12.0"), \
             patch("qv.app.settings.shutil.which", return_value="dolphin"):
            dialog = Settings(setup=True)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("right-click", dialog.shortcuts.text())
        self.assertIn("Esc", dialog.shortcuts.text())
        dialog.key.setCurrentIndex(dialog.key.findData(""))
        self.assertNotIn("Esc", dialog.shortcuts.text())

    def test_integrations_only_list_apps_that_handle_files(self):
        from PySide6.QtWidgets import QLabel
        with patch("qv.artcraft.craft.installed", return_value=True):
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
        self.assertNotIn("Launch", [b.text() for b in dialog.findChildren(QPushButton)])
        labels = [label.text() for label in dialog.findChildren(QLabel)]
        self.assertIn("PdfCraft", labels)
        self.assertNotIn("NoteCraft", labels)

    def test_diagnostics_follow_pending_renderer_and_integration_choices(self):
        with patch("qv.artcraft.craft.installed", return_value=True), patch("qv.rendering.renderers.office_suite", return_value="soffice"):
            dialog = Settings()
            self.addCleanup(dialog.deleteLater)
            dialog.integrations["wordcraft:preview"].click()
            for kind in ("spreadsheet", "presentation"):
                field = dialog.fields[kind + "_renderer"]
                field.setCurrentIndex(field.findData("builtin"))
            dialog.nav.setCurrentItem(dialog.nav.findItems("Diagnostics", Qt.MatchExactly)[0])
            self.assertIn("Office Layout  ·  LibreOffice", dialog.checks.text())
            self.assertNotIn("WordCraft", dialog.checks.text())
            field = dialog.fields["document_renderer"]
            field.setCurrentIndex(field.findData("builtin"))
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Refresh").click()
            self.assertIn("Office Layout  ·  Built In", dialog.checks.text())
            self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
