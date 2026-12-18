from contextlib import ExitStack
import json
import os
import shutil
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
from qv.desktop import integrations as fm


class Setup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.config, self.data = root / "config", root / "data"
        env = patch.dict(os.environ, XDG_DATA_HOME=str(self.data),
                         XDG_CONFIG_HOME=str(self.config), XDG_DATA_DIRS=str(root))
        env.start()
        self.addCleanup(env.stop)
        self.rc = self.data / "kxmlgui5/dolphin/dolphinui.rc"
        self.rc.parent.mkdir(parents=True)

    def test_dolphin_shortcut_keeps_other_actions_and_can_be_undone(self):
        original = '<gui name="dolphin" version="49"><ActionProperties><Action name="other" shortcut="F3"/></ActionProperties></gui>'
        self.rc.write_text(original)
        for _ in range(2):
            fm.apply({"Dolphin"}, "Space")
        xml = ET.parse(self.rc)
        self.assertEqual(xml.find(".//Action[@name='other']").get("shortcut"), "F3")
        self.assertEqual(xml.find(".//Action[@name='toggle_selection_mode']").get("shortcut"), "")
        self.assertEqual(len(xml.findall(f".//Action[@name='{fm.ACTION}']")), 1)
        self.assertIn("Space", fm.dolphin_shortcuts())
        menu = self.data / "kio/servicemenus/quickview-servicemenu.desktop"
        self.assertTrue(os.access(menu, os.X_OK))
        self.assertIn("%U", menu.read_text())
        fm.apply(set(), "")
        self.assertEqual(self.rc.read_text(), original)
        self.assertFalse(menu.exists())

    def test_conflict_never_overwrites_another_binding(self):
        original = '<gui><ActionProperties><Action name="other" shortcut="F3; Space"/></ActionProperties></gui>'
        self.rc.write_text(original)
        with self.assertRaisesRegex(ValueError, "other"):
            fm.apply({"Dolphin"}, "Space")
        self.assertEqual(self.rc.read_text(), original)

    def test_invalid_recovery_record_never_replaces_dolphin_settings(self):
        fm.apply({"Dolphin"}, "Space")
        state = fm.state()
        record = state["files"][str(self.rc)]
        for key, value in (("original", 5), ("mode", -1), ("mode", 0o10000), ("hash", "")):
            with self.subTest(key=key, value=value):
                damaged = record | {key: value}
                state["files"][str(self.rc)] = damaged
                fm.state_file().write_text(json.dumps(state))
                with self.assertRaisesRegex(ValueError, "integrations.json"):
                    fm.uninstall()
                self.assertEqual(fm.dolphin_shortcuts(), ["Space"])

    def test_pcmanfm_uses_local_capability_without_libfm_scheme_lookup(self):
        action = self.data / "file-manager/actions/quickview.desktop"
        for manager in ("PCManFM", "PCManFM-Qt"):
            with self.subTest(manager=manager):
                fm.apply({manager}, "")
                profile = action.read_text().split("[X-Action-Profile preview]")[1]
                self.assertNotIn("Schemes=", profile)
                self.assertIn("Capabilities=Local;", profile.splitlines())
                self.assertIn(f"Exec={fm.desktop_exec()} %F", profile.splitlines())
        fm.apply(set(), "")
        self.assertFalse(action.exists())

    def test_file_manager_actions_are_reversible_and_quote_local_paths(self):
        managers = set(fm.MANAGERS) - {"Dolphin"}
        thunar = self.config / "Thunar/uca.xml"
        thunar.parent.mkdir(parents=True)
        thunar.write_text("<actions><action><name>My tool</name></action></actions>")
        fm.apply(managers, "Space")
        self.assertEqual(len(ET.parse(thunar).findall("action")), 2)
        self.assertIn("%F", thunar.read_text())
        self.assertIn("space", (thunar.parent / "accels.scm").read_text())
        for rel in ("nautilus/scripts/Quick Look", "file-manager/actions/quickview.desktop",
                    "nemo/actions/quickview.nemo_action", "contractor/quickview.contract",
                    "applications/quickview-open.desktop"):
            self.assertIn("quickview", (self.data / rel).read_text())
        self.assertTrue(os.access(self.config / "caja/scripts/Quick Look", os.X_OK))
        fm.apply(set(), "")
        self.assertEqual(thunar.read_text(), "<actions><action><name>My tool</name></action></actions>")
        self.assertFalse((self.data / "nautilus/scripts/Quick Look").exists())

    @unittest.skipUnless(shutil.which("update-desktop-database"), "needs desktop-file-utils")
    def test_cosmic_rollback_removes_cached_open_with_entry(self):
        cache = self.data / "applications/mimeinfo.cache"
        with ExitStack() as rollback:
            fm.apply({"COSMIC Files"}, "", rollback=rollback)
            self.assertIn("quickview-open.desktop", cache.read_text())
        self.assertNotIn("quickview-open.desktop", cache.read_text())

    @unittest.skipUnless(shutil.which("update-desktop-database"), "needs desktop-file-utils")
    def test_cosmic_rollback_restores_cached_open_with_entry(self):
        cache = self.data / "applications/mimeinfo.cache"
        fm.apply({"COSMIC Files"}, "")
        with ExitStack() as rollback:
            fm.apply(set(), "", rollback=rollback)
            self.assertNotIn("quickview-open.desktop", cache.read_text())
        self.assertIn("quickview-open.desktop", cache.read_text())

    def test_keeps_changes_made_after_install(self):
        fm.apply({"Caja"}, "")
        script = self.config / "caja/scripts/Quick Look"
        script.write_text("custom")
        with self.assertRaises(ValueError):
            fm.apply(set(), "")
        self.assertEqual(script.read_text(), "custom")

    def test_install_settings_launcher_and_undo_only_our_files(self):
        launcher = self.data / "applications/quickview-settings.desktop"
        launcher.parent.mkdir()
        launcher.write_text(fm.launcher_text().replace("Name=Quick View", "Name=QuickView").replace(
            "Icon=quickviewowl\n", "Icon=document-preview\n"))
        fm.install_launcher()
        fm.install_launcher()
        icon = self.data / "icons/hicolor/512x512/apps/quickviewowl.png"
        symbolic = self.data / "icons/hicolor/scalable/apps/quickviewowl-symbolic.svg"
        self.assertTrue(icon.is_file() and symbolic.is_file())
        self.assertIn("Icon=quickviewowl", launcher.read_text().splitlines())
        menu = fm.menu_text().splitlines()
        self.assertIn("Actions=QuickView;", menu)
        self.assertIn("[Desktop Action QuickView]", menu)
        self.assertIn("Name=Quick View", menu)
        self.assertIn(f"Icon={fm.ROOT.parent}/resources/icons/quickview.png", menu)
        self.assertIn(f"Exec={fm.desktop_exec()} %U", menu)
        self.assertIn("--settings", launcher.read_text())
        self.assertIn("--setup", launcher.read_text())
        self.assertIn("Name=Quick View Settings", launcher.read_text())
        self.assertIn("Name=Quick View Setup", launcher.read_text())
        self.assertIn("Name=Quick View", (launcher.parent / "quickview.desktop").read_text().splitlines())
        fm.apply({"Dolphin"}, "Space")
        symbolic.unlink()
        symbolic.write_text("custom")
        fm.uninstall()
        self.assertFalse(icon.is_symlink() or icon.exists())
        self.assertEqual(symbolic.read_text(), "custom")
        self.assertFalse(launcher.exists())
        self.assertFalse(fm.state_file().exists())
        self.assertFalse(self.rc.exists())

    def test_icon_upgrade_leaves_dolphin_settings_and_custom_actions_alone(self):
        for icon in ("quickviewowl", "quickview", "document-preview"):
            with self.subTest(icon=icon):
                self.check_icon_upgrade(icon)

    def check_icon_upgrade(self, icon):
        old = fm.menu_text().replace("Name=Quick View\n", "Name=Quick Look\n").replace(
            f"Icon={fm.ROOT.parent}/resources/icons/quickview.png\n", f"Icon={icon}\n")
        for path, text in fm.desktop_entries().items():
            if path.name != "quickview-scratchpad.desktop":
                fm.atomic_write(path, text.replace("Name=Quick View", "Name=QuickView").replace(
                    "Icon=quickviewowl\n", f"Icon={icon}\n"))
        legacy = self.data / "icons/hicolor/512x512/apps/quickview.png"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.symlink_to(fm.ROOT.parent / "resources/icons/quickview.png")
        with patch.object(fm, "menu_text", return_value=old):
            fm.apply({"Dolphin"}, "Space")
        menu = self.data / "kio/servicemenus/quickview-servicemenu.desktop"
        self.rc.write_text(self.rc.read_text() + "<!-- local -->\n")
        before = self.rc.read_bytes()
        fm.install_launcher()
        self.assertEqual(menu.read_text(), fm.menu_text())
        for path, expected in fm.desktop_entries().items():
            self.assertEqual(path.read_text(), expected)
        self.assertFalse(legacy.is_symlink())
        self.assertEqual(self.rc.read_bytes(), before)
        fm.uninstall()
        self.assertFalse(menu.exists())

    def test_cosmic_open_with_uses_the_app_name(self):
        fm.apply({"COSMIC Files"}, "")
        self.assertIn("Name=Quick View", (self.data / "applications/quickview-open.desktop").read_text().splitlines())

    def test_edited_launchers_and_actions_are_not_migrated(self):
        fm.apply({"Dolphin"}, "Space")
        menu = self.data / "kio/servicemenus/quickview-servicemenu.desktop"
        edited = menu.read_bytes() + b"# local\n"
        menu.write_bytes(edited)
        fm.install_launcher()
        self.assertEqual(menu.read_bytes(), edited)
        launcher = fm.launcher_path()
        custom = launcher.read_bytes().replace(b"\n", b"\r\n")
        launcher.write_bytes(custom)
        with self.assertRaises(ValueError):
            fm.install_launcher()
        self.assertEqual(launcher.read_bytes(), custom)
        menu.write_text(fm.menu_text())
        fm.uninstall()
        self.assertEqual(launcher.read_bytes(), custom)

    def test_dolphin_may_rebuild_xml_while_retaining_our_bindings(self):
        fm.apply({"Dolphin"}, "Space")
        xml = ET.parse(self.rc)
        xml.getroot().set("version", "49")
        ET.SubElement(xml.find("ActionProperties"), "Action", name="unrelated", shortcut="F6")
        xml.write(self.rc)
        fm.apply({"Dolphin"}, "Ctrl+Shift+Space")
        self.assertEqual(fm.dolphin_shortcuts(), ["Ctrl+Shift+Space"])
        fm.uninstall()
        self.assertEqual(ET.parse(self.rc).find(".//Action[@name='unrelated']").get("shortcut"), "F6")
        self.assertFalse(fm.dolphin_shortcuts())

    def test_blocks_kde_global_conflict(self):
        self.config.mkdir()
        (self.config / "kglobalshortcutsrc").write_text("[other]\nrun=Ctrl+Shift+Space,none,Launch\n")
        with self.assertRaisesRegex(ValueError, "other"):
            fm.apply({"Dolphin"}, "Ctrl+Shift+Space")

    def test_menu_only_pauses_preexisting_shortcuts_until_undo(self):
        original = f'<gui><ActionProperties><Action name="{fm.ACTION}" shortcut="Space; Meta+Space"/></ActionProperties></gui>'
        self.rc.write_text(original)
        fm.apply({"Dolphin"}, "Space")
        self.assertEqual(self.rc.read_text(), original)
        for _ in range(2):
            fm.apply({"Dolphin"}, "")
            self.assertFalse(fm.dolphin_shortcuts())
        fm.apply(set(), "")
        self.assertEqual(self.rc.read_text(), original)


if __name__ == "__main__":
    unittest.main()
