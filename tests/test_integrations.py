from contextlib import ExitStack
import os
import shutil
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import integrations as fm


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

    def test_keeps_changes_made_after_install(self):
        fm.apply({"Caja"}, "")
        script = self.config / "caja/scripts/Quick Look"
        script.write_text("custom")
        with self.assertRaises(ValueError):
            fm.apply(set(), "")
        self.assertEqual(script.read_text(), "custom")

    def test_install_settings_launcher_and_undo_only_our_files(self):
        fm.install_launcher()
        launcher = self.data / "applications/quickview-settings.desktop"
        self.assertIn("--settings", launcher.read_text())
        self.assertIn("--setup", launcher.read_text())
        self.assertIn("Name=QuickView Setup", launcher.read_text())
        fm.apply({"Dolphin"}, "Space")
        fm.uninstall()
        self.assertFalse(launcher.exists())
        self.assertFalse(fm.state_file().exists())
        self.assertFalse(self.rc.exists())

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
