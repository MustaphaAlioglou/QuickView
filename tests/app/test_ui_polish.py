"""Shared controls in preview windows and Settings."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from tests.desktop.test_theme import _app, contrast
from qv.app import window as quickview
from qv.app.settings import Settings
from qv.desktop import theme
from qv.preview import views


class SharedControls(unittest.TestCase):
    def test_inspector_only_tabs_to_actionable_rows(self):
        hits = []
        shell = views.Shell(theme.QUICKLOOK, "folder")
        self.addCleanup(shell.deleteLater)
        shell.inspector.symbols([("f", "Example", 42, 0, lambda line=42: hits.append(line))])
        shell.inspector.items([(None, "Attachment", "10 MB", None),
                               (None, "Largest", "20 MB", lambda: hits.append("opened"))])
        shell.resize(760, 580)
        shell.show()
        _app.processEvents()
        buttons = shell.inspector.findChildren(QPushButton)
        self.assertEqual([b.accessibleName() for b in buttons], ["Example", "Largest"])
        symbol, item = buttons
        self.assertEqual(QAccessible.queryAccessibleInterface(symbol).role(), QAccessible.Role.Button)
        self.assertTrue(symbol.focusPolicy() & Qt.TabFocus)
        symbol.setFocus()
        QTest.keyClick(symbol, Qt.Key_Space)
        QTest.keyClick(symbol, Qt.Key_Tab)
        self.assertTrue(item.hasFocus())
        QTest.mouseClick(item, Qt.LeftButton)
        self.assertEqual(hits, [42, "opened"])

    def test_custom_accent_text_is_readable_across_themes(self):
        settings = Settings()
        self.addCleanup(settings.deleteLater)
        picker = settings.fields["accent"]
        for accent in ("#ffda21", "#00ff00", "#767676", "#0000ff"):
            with self.subTest(accent=accent), patch.dict(quickview.SETTINGS, accent=accent):
                picker.addItem(accent, accent)
                picker.setCurrentIndex(picker.count() - 1)
                colours = settings.colours()
                self.assertEqual(colours["active"], accent)
                self.assertGreaterEqual(contrast(accent, colours["on_active"]), 4.5)
                window = quickview.QuickView()
                self.addCleanup(window.deleteLater)
                self.assertGreaterEqual(contrast(accent, window.theme["accent_text"]), 4.5)
                panel = theme.load({"type": "dark", "colors": {
                    "button.background": accent, "button.foreground": accent,
                }})
                self.assertGreaterEqual(contrast(accent, panel["accent_text"]), 4.5)
