# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""Panel themes.

The point of most of these is the same: every stylesheet has to be fillable
by every theme. A token added to one palette and forgotten in the other
raises at the moment a user opens the thing that uses it, which is exactly
the failure a test should catch instead.
"""

import os
import sys
from pathlib import Path
import unittest

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QAccessible, QColor, QPalette  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton  # noqa: E402

_app = QApplication.instance() or QApplication([sys.argv[0]])

from qv.desktop import config  # noqa: E402
from qv.app import window as quickview  # noqa: E402
from qv.desktop import theme  # noqa: E402
from qv.preview import views  # noqa: E402

THEMES = ("quicklook", "breeze")


def palette_for(name):
    return theme.load(name, QApplication.palette())


def contrast(a, b):
    def luminance(colour):
        rgb = QColor(colour).getRgbF()[:3]
        r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
                   for c in rgb]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


class Palettes(unittest.TestCase):
    def test_scrollbars_stand_out_on_both_surfaces(self):
        for name in THEMES:
            colours = palette_for(name)
            for surface in ("bg", "bg_alt"):
                with self.subTest(theme=name, surface=surface):
                    self.assertGreaterEqual(contrast(colours["scroll_handle"], colours[surface]), 3)

    def test_both_themes_define_exactly_the_same_tokens(self):
        # The one that actually bites: a token added to the default palette
        # and not to breeze fails only when someone opens a spreadsheet.
        keys = [set(palette_for(name)) for name in THEMES]
        self.assertEqual(keys[0], keys[1])

    def test_an_unknown_theme_falls_back_to_the_default(self):
        self.assertEqual(palette_for("nonsense"), theme.QUICKLOOK)

    def test_breeze_without_a_palette_falls_back(self):
        # load() is called before the application exists in some paths.
        self.assertEqual(theme.load("breeze", None), theme.QUICKLOOK)

    def test_every_colour_token_is_a_colour(self):
        from PySide6.QtGui import QColor

        for name in THEMES:
            for key, value in palette_for(name).items():
                if key.startswith("radius") or key == "close_side":
                    continue
                with self.subTest(theme=name, token=key):
                    self.assertTrue(QColor(value).isValid(), f"{key}={value}")

    def test_geometry_tokens_carry_their_units(self):
        for name in THEMES:
            values = palette_for(name)
            for key in ("radius_panel", "radius_btn", "radius_close"):
                self.assertTrue(values[key].endswith("px"), f"{name}.{key}")
            self.assertIn(values["close_side"], ("left", "right"))


class Stylesheets(unittest.TestCase):
    def test_every_stylesheet_fills_from_every_theme(self):
        sheets = {
            "PANEL_STYLE": quickview.PANEL_STYLE,
            "TOC_STYLE": quickview.QuickView.TOC_STYLE,
            "SHEET_STYLE": quickview.QuickView.SHEET_STYLE,
        }
        for name in THEMES:
            values = palette_for(name)
            for label, template in sheets.items():
                with self.subTest(theme=name, sheet=label):
                    css = template.substitute(values)
                    self.assertNotIn("$", css)


class DefaultLook(unittest.TestCase):
    """Quick Look is the default, with desktop colours available on request."""

    def test_dark_panel_has_distinct_surfaces_and_dividers(self):
        values = theme.QUICKLOOK
        self.assertEqual(values["bg"], "#1c1c1c")
        self.assertEqual(values["bg_alt"], "#242424")
        for key in ("btn", "border", "line", "close_bg"):
            self.assertEqual(values[key], "#3b3b3b")
        for key in ("accent", "sel_tree", "sel_table"):
            colour = QColor(values[key])
            self.assertEqual(colour.saturation(), 0)
            self.assertGreater(colour.lightness(), QColor(values["line"]).lightness())
        self.assertEqual(values["close_hover"], "#ff5f57")  # traffic-light red
        self.assertEqual(values["radius_panel"], "12px")
        self.assertEqual(values["close_side"], "left")

    def test_the_default_setting_is_the_default_theme(self):
        self.assertEqual(
            config.load("/nonexistent/quickview.conf")["panel_theme"],
            "quicklook",
        )

    def test_a_typo_in_the_setting_does_not_leave_it_unpainted(self):
        os.environ["QUICKVIEW_PANEL_THEME"] = "breezy"
        self.addCleanup(os.environ.pop, "QUICKVIEW_PANEL_THEME", None)
        self.assertEqual(
            config.load("/nonexistent/quickview.conf")["panel_theme"],
            "quicklook",
        )

    def test_system_themes_with_flat_surfaces_keep_visible_dividers_and_labels(self):
        role = QPalette.ColorRole
        for bg, fg in (("#1c1c1c", "#eeeeee"), ("#fafafa", "#181818")):
            palette = QPalette()
            for surface in (role.Window, role.AlternateBase, role.Mid):
                palette.setColor(surface, QColor(bg))
            palette.setColor(role.WindowText, QColor(fg))
            palette.setColor(QPalette.Disabled, role.WindowText, QColor(bg))
            values = theme.load("breeze", palette)
            self.assertEqual(values["bg"], bg)
            shade = QColor(bg).lightness()
            for key, minimum in (("bg_alt", 8), ("line", 30), ("text_faint", 120)):
                self.assertGreaterEqual(abs(QColor(values[key]).lightness() - shade), minimum)

    def test_the_setting_is_documented_in_the_template_file(self):
        # Both names have to appear, or the file the user is handed on first
        # run does not mention the option at all.
        for name in THEMES:
            self.assertIn(name, config.DEFAULT_FILE)


class BuildsWindows:
    """Builds a QuickView under a named theme. A mixin rather than a base
    TestCase: subclassing a TestCase to reach a helper re-runs every test
    it declares."""

    def build(self, name):
        original = quickview.SETTINGS["panel_theme"]
        quickview.SETTINGS["panel_theme"] = name
        try:
            window = quickview.QuickView()
        finally:
            quickview.SETTINGS["panel_theme"] = original
        self.addCleanup(window.deleteLater)
        return window


class PreviewModes(unittest.TestCase):
    def test_unavailable_modes_cannot_be_selected_until_ready(self):
        shell = views.Shell(palette_for("quicklook"), "audio", ("Play", "Streams", "Lyrics"))
        self.addCleanup(shell.deleteLater)
        changes = []
        shell.mode_changed.connect(changes.append)
        shell.set_mode_visible("Lyrics", False)
        shell.set_mode_enabled("Streams", False)
        self.assertEqual(shell.available_modes, ("Play",))
        shell.activate_mode("Lyrics")
        shell.set_mode("Streams")
        self.assertEqual(shell.current_mode, "Play")
        self.assertEqual(changes, [])
        shell.set_mode_visible("Lyrics", True)
        self.assertEqual(shell.available_modes, ("Play", "Lyrics"))
        shell.activate_mode("Lyrics")
        shell.set_mode_visible("Lyrics", False)
        self.assertEqual(shell.current_mode, "Play")
        self.assertEqual(changes, ["Lyrics", "Play"])

    def test_buttons_and_programmatic_activation_share_selection_and_notify_once(self):
        shell = views.Shell(palette_for("quicklook"), "text-plain", ("Tree", "Source"))
        self.addCleanup(shell.deleteLater)
        changes = []
        shell.mode_changed.connect(lambda name: changes.append((name, shell.current_mode)))
        self.assertEqual(shell.current_mode, "Tree")
        shell.set_mode("Source")
        self.assertEqual(shell.current_mode, "Source")
        self.assertEqual(changes, [])
        tree = next(b for b in shell.bar.findChildren(QPushButton) if b.text() == "Tree")
        tree.click()
        self.assertEqual(changes, [("Tree", "Tree")])
        shell.activate_mode("Source")
        self.assertFalse(tree.isChecked())
        self.assertEqual(changes, [("Tree", "Tree"), ("Source", "Source")])
        shell.activate_mode("Unknown")
        self.assertEqual(shell.current_mode, "Source")
        self.assertEqual(len(changes), 2)


class ThemedWindow(BuildsWindows, unittest.TestCase):
    """The widgets built with .format(**theme) rather than a Template."""

    def test_toast_does_not_replace_the_full_title(self):
        window = self.build("quicklook")
        window.resize(750, 600)
        window.show()
        title = "Very long filename " * 8 + ".csv"
        window.set_title(title)
        window.notify("Could not open " + title, "failure")
        self.assertEqual(window.toast.accessibleName(), "Could not open " + title)
        self.assertEqual(window.titlebar.title.accessibleName(), title)

    def test_pin_sits_next_to_close_on_both_sides(self):
        for name in THEMES:
            bar = self.build(name).titlebar
            layout = bar.layout()
            self.assertEqual(abs(layout.indexOf(bar.close_btn) - layout.indexOf(bar.pin_btn)), 1)

    def test_control_icons_are_independent_of_the_file_theme(self):
        for name in THEMES:
            window = self.build(name)
            bar = window.titlebar
            shell = window._make_shell("text-plain")
            for button in (bar.close_btn, bar.pin_btn, bar.back_btn, bar.toc_btn, bar.menu_btn,
                           shell.side_btn):
                self.assertFalse(button.icon().pixmap(16).isNull(), button.accessibleName())
                self.assertTrue(button.accessibleName())

    def tab_to_sidebar(self):
        window = self.build("quicklook")
        shell = views.Shell(window.theme, "text-plain")
        window.content.addWidget(shell)
        window.resize(750, 600)
        window.show()
        QCoreApplication.processEvents()
        for _ in range(10):
            QTest.keyClick(window.focusWidget(), Qt.Key_Tab)
            if shell.side_btn.hasFocus():
                break
        self.assertTrue(shell.side_btn.hasFocus())
        return window, shell

    def test_tab_reaches_sidebar_and_keyboard_activation_preserves_preview(self):
        window, shell = self.tab_to_sidebar()
        focused = shell.side_btn.grab().toImage()
        edge = focused.pixelColor(focused.width() // 2, 0)
        self.assertGreaterEqual(contrast(edge, window.theme["btn_hover"]), 3)
        QTest.keyClick(shell.side_btn, Qt.Key_Space)
        self.assertTrue(window.isVisible())
        self.assertFalse(shell.inspector.isVisible())
        QTest.keyClick(shell.side_btn, Qt.Key_Return)
        self.assertTrue(shell.inspector.isVisible())
        QTest.keyClick(shell.side_btn, Qt.Key_Tab)
        self.assertFalse(shell.side_btn.hasFocus())
        QTest.mouseClick(shell.side_btn, Qt.LeftButton)
        self.assertTrue(shell.side_btn.hasFocus())
        self.assertFalse(shell.inspector.isVisible())
        QTest.keyClick(window, Qt.Key_Space)
        self.assertFalse(window.isVisible())

    def test_keyboard_can_switch_modes_without_changing_files(self):
        window = self.build("quicklook")
        shell = views.Shell(window.theme, "text-plain", ("Tree", "Source"))
        window.content.addWidget(shell)
        window.resize(750, 600)
        window.show()
        QCoreApplication.processEvents()
        modes = []
        shell.mode_changed.connect(modes.append)
        for _ in range(10):
            QTest.keyClick(window.focusWidget(), Qt.Key_Tab)
            if shell.segmented.isAncestorOf(window.focusWidget()):
                break
        QTest.keyClick(window.focusWidget(), Qt.Key_Right)
        QTest.keyClick(window.focusWidget(), Qt.Key_Left)
        self.assertEqual(modes, ["Source", "Tree"])

    def test_clicking_the_already_tabbed_button_restores_preview_shortcuts(self):
        window, shell = self.tab_to_sidebar()
        QTest.mouseClick(shell.side_btn, Qt.LeftButton)
        QTest.keyClick(shell.side_btn, Qt.Key_Space)
        self.assertFalse(window.isVisible())

    def test_space_still_dismisses_a_fresh_preview(self):
        window = self.build("breeze")
        window.show()
        QCoreApplication.processEvents()
        QTest.keyClick(window, Qt.Key_Space)
        self.assertFalse(window.isVisible())

    def test_icon_controls_announce_their_actions(self):
        window = self.build("quicklook")
        title = window.titlebar
        find = window._build_find_bar()
        self.addCleanup(find.deleteLater)
        shell = views.Shell(window.theme, "text-plain")
        self.addCleanup(shell.deleteLater)
        controls = (title.close_btn, title.toc_btn, title.back_btn, title.menu_btn,
                    shell.side_btn, find.findChild(QLineEdit), *find.findChildren(QPushButton))
        names = [QAccessible.queryAccessibleInterface(c).text(QAccessible.Name) for c in controls]
        self.assertEqual(names, ["Close", "Contents", "Back", "Options", "Sidebar",
                                 "Find in Document", "Previous Match", "Next Match", "Close Find"])

    def test_long_csv_headings_and_values_fit_the_inspector(self):
        shell = views.Shell(palette_for("quicklook"), "text-csv")
        self.addCleanup(shell.deleteLater)
        heading = "Annual Revenue per Business Unit for the Current Year"
        item = "A long product name"
        shell.inspector.big(heading)
        shell.inspector.bars([(item, 150)])
        shell.show()
        for name, value in (("inspBig", heading), ("inspVal", item)):
            label = shell.inspector.findChild(QLabel, name)
            self.assertIn("…", label.text())
            self.assertEqual(label.toolTip(), value)
            self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()), label.width())
        bar = shell.inspector.findChild(views.Bar)
        caption = shell.inspector.findChild(QLabel, "inspVal")
        self.assertFalse(bar.geometry().intersects(caption.geometry()))

    def test_title_keeps_both_ends_and_updates_without_a_resize(self):
        window = self.build("quicklook")
        title = window.titlebar.title
        window.resize(750, 600)
        window.show()
        name = "Report " + "quarterly " * 15 + ".csv"
        window.set_title(name)
        self.assertTrue(title.text().startswith("Report"))
        self.assertTrue(title.text().endswith(".csv"))
        self.assertIn("…", title.text())
        self.assertLessEqual(title.fontMetrics().horizontalAdvance(title.text()), title.width())
        self.assertEqual(title.accessibleName(), name)
        self.assertEqual(title.toolTip(), name)
        window.set_title("<b>Notes.txt")
        self.assertEqual(title.textFormat(), Qt.PlainText)
        self.assertEqual(title.text(), "<b>Notes.txt")
        self.assertNotIn("<b>", title.toolTip())

    def test_the_find_bar_builds_under_both_themes(self):
        for name in THEMES:
            with self.subTest(theme=name):
                self.build(name)._build_find_bar()

    def test_the_close_button_swaps_sides(self):
        left = self.build("quicklook").titlebar
        right = self.build("breeze").titlebar
        self.assertIs(left.layout().itemAt(0).widget(), left.close_btn)
        last = right.layout().count() - 1
        self.assertIs(right.layout().itemAt(last).widget(), right.close_btn)

    def test_the_title_still_takes_the_space_in_both(self):
        for name in THEMES:
            with self.subTest(theme=name):
                bar = self.build(name).titlebar
                stretch = [
                    i for i in range(bar.layout().count())
                    if bar.layout().stretch(i) == 1
                ]
                self.assertEqual(len(stretch), 1)
                self.assertIs(
                    bar.layout().itemAt(stretch[0]).widget(), bar.title
                )


class ASchemeChange(BuildsWindows, unittest.TestCase):
    """The daemon is resident: breeze has to follow a live scheme change."""

    def test_json_and_status_colours_remain_legible_after_switching_schemes(self):
        window = self.build("breeze")
        for bg, text in (("#1c1c1c", "#eeeeee"), ("#efefef", "#171717")):
            palette = QPalette()
            palette.setColor(QPalette.Window, QColor(bg))
            palette.setColor(QPalette.AlternateBase, QColor(bg))
            palette.setColor(QPalette.WindowText, QColor(text))
            self.send_palette_change(window, palette)
            colours = window._code_colours()
            self.assertGreater(len(set(colours.values())), 2)
            for key, colour in dict(colours, ok=window.theme["ok"], warn=window.theme["warn"]).items():
                with self.subTest(bg=bg, key=key):
                    for surface in ("bg", "bg_alt"):
                        self.assertGreaterEqual(contrast(colour, window.theme[surface]), 4.5)

    def send_palette_change(self, window, palette):
        app = QApplication.instance()
        original = app.palette()
        app.setPalette(palette)
        self.addCleanup(app.setPalette, original)
        # Delivered by Qt, not handed to the window directly: the whole
        # question is whether the handler is on the method Qt actually
        # calls, and posting the event by hand answers it the wrong way.
        QCoreApplication.processEvents()

    def dark_palette(self):
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#1b1e20"))
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#fcfcfc"))
        return palette

    def test_breeze_repaints_from_the_new_scheme(self):
        window = self.build("breeze")
        before = window.theme["bg"]
        self.send_palette_change(window, self.dark_palette())
        self.assertNotEqual(window.theme["bg"], before)
        self.assertEqual(window.theme["bg"], "#1b1e20")

    def test_quicklook_ignores_it(self):
        # The whole point of the fixed theme is that it looks the same
        # whatever the desktop is set to.
        window = self.build("quicklook")
        before = dict(window.theme)
        self.send_palette_change(window, self.dark_palette())
        self.assertEqual(window.theme, before)


class IconThemes(BuildsWindows, unittest.TestCase):
    def test_files_render_even_without_a_matching_icon_theme(self):
        from PySide6.QtGui import QIcon
        original = QIcon.themeName()
        self.addCleanup(QIcon.setThemeName, original)
        QIcon.setThemeName("quickview-test-missing")
        window = self.build("breeze")
        for name, folder in (("docs", True), ("unusual.qvunknown", False)):
            self.assertFalse(window._file_icon(name, folder).pixmap(24).isNull())


if __name__ == "__main__":
    unittest.main()
