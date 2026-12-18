#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""Panel palettes.

Quick Look uses a fixed dark palette by default.
Breeze follows the desktop through QPalette.
"""

from functools import lru_cache
from pathlib import Path
from string import Template

ARTWORK = Path(__file__).resolve().parents[3] / 'resources' / 'icons'
ICONS = ARTWORK / 'lucide'
APP_ICON = ARTWORK / 'quickview.png'
AMBER = "#feb802"
SHOW_IN = (("Dock and Tray", "both"), ("Dock Only", "dock"), ("Tray Only", "tray"))

SCROLLBARS = Template("""
QScrollBar:vertical {
    background: transparent; width: 10px; margin: 0; border: none;
}
QScrollBar:horizontal {
    background: transparent; height: 10px; margin: 0; border: none;
}
QScrollBar::handle:vertical {
    background: $scroll_handle; border-radius: 3px;
    min-height: 32px; margin: 2px 3px 2px 1px;
}
QScrollBar::handle:horizontal {
    background: $scroll_handle; border-radius: 3px;
    min-width: 32px; margin: 1px 2px 3px 2px;
}
QScrollBar::handle:hover { background: $text_muted; }
QScrollBar::add-line, QScrollBar::sub-line {
    width: 0; height: 0; border: none; background: none;
}
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QAbstractScrollArea::corner { background: transparent; border: none; }
""")

QUICKLOOK = {
    # Surfaces, back to front.
    "bg": "#1c1c1c",            # the panel itself
    "bg_alt": "#242424",        # sidebar, alternating table rows
    "surface": "#2c2c2c",       # menus, table headers, tabs
    "surface_alt": "#292929",   # text inputs, an unrendered page
    "surface_head": "#303030",  # a spreadsheet's own header row
    "border": "#3b3b3b",        # panel and menu outline
    "line": "#3b3b3b",          # gridlines, dividers
    # Text, brightest first.
    "text_bright": "#f5f5f5",
    "text": "#ebebeb",
    "text_dim": "#dedede",
    "text_soft": "#d4d4d4",
    "text_faint": "#b5b5b5",
    "text_head": "#adadad",
    "text_status": "#adadad",
    "text_muted": "#a3a3a3",
    "tree_text": "#d5d5d5",
    "tab_text": "#bdbdbd",
    # Buttons.
    "btn": "#3b3b3b",
    "btn_hover": "#505050",
    "close_bg": "#3b3b3b",
    "close_hover": "#ff5f57",       # the traffic-light red this imitates
    "close_hover_text": "#4b0d0a",
    "input_border": "#3b3b3b",
    "input_hover": "#333333",
    # Selection and accent.
    "accent": "#606060",
    "accent_text": "#ffffff",
    "active": AMBER,
    "on_active": "#1c1c1c",
    "sel_tree": "#505050",
    "sel_table": "#505050",
    "tree_hover": "#303030",
    "tab_sel": "#3b3b3b",
    "tab_sel_text": "#ffffff",
    # Furniture.
    "scroll_handle": "#757575",
    "slider_groove": "#3b3b3b",
    "slider_handle": "#ebebeb",
    # States the rich views flag: an unusual archive member, a valid file.
    "warn": "#e8a33d",
    "warn_bg": "#3a3021",
    "ok": "#5fc47a",
    # Geometry, and where the close button goes. Quick Look puts it top
    # left, which is the one piece of this that is layout rather than paint.
    "radius_panel": "12px",
    "radius_btn": "6px",
    "radius_close": "12px",     # half of the 24px button: a circle
    "close_side": "left",
}


def _hex(colour) -> str:
    return colour.name()


def _mix(a, b, weight: float):
    """`weight` of b over a."""
    from PySide6.QtGui import QColor

    return QColor(
        round(a.red() * (1 - weight) + b.red() * weight),
        round(a.green() * (1 - weight) + b.green() * weight),
        round(a.blue() * (1 - weight) + b.blue() * weight),
    )


def _shift(colour, amount: int, dark: bool):
    """Move a colour away from the background: lighter on a dark scheme."""
    from PySide6.QtGui import QColor

    delta = amount if dark else -amount
    return QColor(
        min(max(colour.red() + delta, 0), 255),
        min(max(colour.green() + delta, 0), 255),
        min(max(colour.blue() + delta, 0), 255),
    )


def _contrast_level(c):
    r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
               for v in c.getRgbF()[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05


def accent_ink(background, preferred="#ffffff"):
    """Preserve the theme's ink when readable, otherwise use the higher-contrast extreme."""
    from PySide6.QtGui import QColor

    bg, fg = _contrast_level(QColor(background)), _contrast_level(QColor(preferred))
    if max(bg, fg) >= 4.5 * min(bg, fg):
        return preferred
    return "#000000" if bg / 0.05 > 1.05 / bg else "#ffffff"


def readable(colour: str, panel: dict) -> str:
    """Keep syntax and status colours readable on the panel and sidebar."""
    from PySide6.QtGui import QColor

    backgrounds = [_contrast_level(QColor(panel[key])) for key in ("bg", "bg_alt")]
    for weight in (0, 0.2, 0.4, 0.6, 0.8):
        ink = _mix(QColor(colour), QColor(panel["text"]), weight)
        level = _contrast_level(ink)
        if all(max(level, bg) >= 4.5 * min(level, bg) for bg in backgrounds):
            return ink.name()
    return panel["text"]


def breeze(palette) -> dict:
    """The palette the desktop is already using.

    Everything is read from QPalette rather than named, so this follows the
    user's Plasma colour scheme — light or dark, and whatever accent they
    picked — instead of being a second hardcoded theme that happens to look
    like today's Breeze.
    """
    from PySide6.QtGui import QColor, QPalette

    role = QPalette.ColorRole

    win = palette.color(role.Window)
    text = palette.color(role.WindowText)
    base = palette.color(role.Base)
    alt = palette.color(role.AlternateBase)
    button = palette.color(role.Button)
    btn_text = palette.color(role.ButtonText)
    highlight = palette.color(role.Highlight)
    highlight_text = palette.color(role.HighlightedText)
    dark = win.lightness() < 128
    # Flat desktop schemes can give Window, Mid and AlternateBase the same colour.
    if abs(alt.lightness() - win.lightness()) < 8:
        alt = _shift(win, 8, dark)
    mid = _mix(win, text, 0.16)
    faint = _mix(win, text, 0.70)

    panel = {
        "bg": _hex(win),
        "bg_alt": _hex(alt),
        "surface": _hex(button),
        "surface_alt": _hex(base),
        "surface_head": _hex(_shift(button, 8, dark)),
        "border": _hex(mid),
        "line": _hex(mid),

        "text_bright": _hex(text),
        "text": _hex(text),
        "text_dim": _hex(text),
        "text_soft": _hex(btn_text),
        "text_faint": _hex(faint),
        "text_head": _hex(faint),
        "text_status": _hex(faint),
        "text_muted": _hex(faint),
        "tree_text": _hex(text),
        "tab_text": _hex(faint),

        "btn": _hex(button),
        # Breeze tints a hovered control towards the accent rather than
        # simply lightening it, which is most of why its buttons feel
        # like Breeze buttons.
        "btn_hover": _hex(_mix(button, highlight, 0.3)),
        "close_bg": _hex(button),
        # Plasma's own close button goes red on hover too; this is Breeze's
        # negative colour rather than the macOS traffic light.
        "close_hover": "#da4453",
        "close_hover_text": "#ffffff",
        "input_border": _hex(mid),
        "input_hover": _hex(_mix(base, highlight, 0.2)),

        "accent": _hex(highlight),
        "accent_text": accent_ink(_hex(highlight), _hex(highlight_text)),
        "active": QUICKLOOK["active"],
        "on_active": QUICKLOOK["on_active"],
        "sel_tree": _hex(highlight),
        "sel_table": _hex(highlight),
        "tree_hover": _hex(_mix(alt, highlight, 0.2)),
        "tab_sel": _hex(base),
        "tab_sel_text": _hex(text),

        "scroll_handle": _hex(_mix(win, text, 0.5)),
        "slider_groove": _hex(mid),
        "slider_handle": _hex(highlight),

        "warn": "#f67400",
        "warn_bg": _hex(_mix(win, QColor("#f67400"), 0.16)),
        "ok": "#27ae60",

        # Breeze is a squarer look than Quick Look's: 3px on controls, a
        # small radius on the window, and the close button on the right
        # where every Plasma window decoration puts it.
        "radius_panel": "6px",
        "radius_btn": "3px",
        "radius_close": "3px",
        "close_side": "right",
    }
    for key in ("warn", "ok"):
        panel[key] = readable(panel[key], panel)
    return panel


def _vscode(data):
    """Map the editor workbench onto the same colour roles as a desktop theme."""
    from PySide6.QtGui import QColor, QPalette
    from qv.desktop.code_themes import editor_colours

    colours = data["colors"]
    bg, fg = editor_colours(data)
    background, text = QColor(bg), QColor(fg)
    sidebar = colours.get("sideBar.background", bg)
    button = colours.get("button.secondaryBackground", _mix(background, text, 0.14).name())
    accent = colours.get("button.background", colours.get("focusBorder", AMBER))
    ink = colours.get("button.foreground", "#ffffff")
    palette = QPalette()
    for role, value in ((QPalette.Window, bg), (QPalette.WindowText, fg),
                        (QPalette.AlternateBase, sidebar), (QPalette.Button, button),
                        (QPalette.Base, colours.get("input.background", button)),
                        (QPalette.ButtonText, fg), (QPalette.Highlight, accent),
                        (QPalette.HighlightedText, ink)):
        palette.setColor(role, QColor(value))
    panel = breeze(palette)
    # Keep QuickView's geometry and visible separators even for borderless themes.
    for key in ("radius_panel", "radius_btn", "radius_close", "close_side"):
        panel[key] = QUICKLOOK[key]
    border = colours.get("panel.border")
    if border and border not in (bg, sidebar):
        panel.update(line=border, border=border)
    panel.update(active=panel["accent"], on_active=panel["accent_text"],
                 input_border=colours.get("input.border", panel["line"]),
                 surface=colours.get("editorWidget.background", button),
                 tree_hover=colours.get("list.hoverBackground", panel["tree_hover"]))
    return panel


def _base(name, palette) -> dict:
    """The named theme, falling back to the default one."""
    if name == "breeze" and palette is not None:
        return breeze(palette)
    if isinstance(name, dict) or (isinstance(name, str) and name.startswith("vs-")):
        from qv.desktop.code_themes import resolve
        data = resolve(name)
        if isinstance(data, dict):
            return _vscode(data)
    return dict(QUICKLOOK)


def load(name, palette=None, accent="system") -> dict:
    """Share selection and control colours across Settings and the preview."""
    panel = _base(name, palette)
    if accent != "system":
        from PySide6.QtGui import QColor
        colour = QColor(accent)
        if colour.isValid():
            fill = colour.name()
            ink = accent_ink(fill)
            panel.update(accent=fill, accent_text=ink, active=fill, on_active=ink,
                         sel_tree=fill, sel_table=fill, slider_handle=fill)
    return panel


@lru_cache(maxsize=128)
def icon(name, colour, selected=None, *, directory=ICONS):
    """Tint bundled controls independently of the user's file icon theme."""
    from PySide6.QtCore import QBuffer, QIODevice, QSize
    from PySide6.QtGui import QIcon, QImageReader, QPixmap

    svg = (directory / (name + ".svg")).read_bytes()
    result = QIcon()
    for mode, ink in ((QIcon.Normal, colour), (QIcon.Selected, selected)):
        if ink:
            buffer = QBuffer()
            buffer.setData(svg.replace(b"currentColor", ink.encode()))
            buffer.open(QIODevice.ReadOnly)
            reader = QImageReader(buffer, b"svg")
            reader.setScaledSize(QSize(48, 48))
            pix = QPixmap.fromImage(reader.read())
            pix.setDevicePixelRatio(2)
            result.addPixmap(pix, mode)
    return result


def contrast(panel):
    from PySide6.QtGui import QColor

    dark = QColor(panel["bg"]).lightness() < 128
    ink, bg = ("#ffffff", "#000000") if dark else ("#000000", "#ffffff")
    for key in panel:
        if key.startswith("text") or key in ("tab_text", "tree_text", "scroll_handle", "border", "line", "input_border"):
            panel[key] = ink
    for key in ("bg", "bg_alt", "surface", "surface_head", "surface_alt", "btn", "btn_hover", "tree_hover"):
        panel[key] = bg
    panel.update(accent=ink, accent_text=bg, sel_tree=ink, sel_table=ink, tab_sel=ink,
                 tab_sel_text=bg, active=ink, on_active=bg, slider_handle=ink)


def interface_font(values):
    from PySide6.QtWidgets import QApplication

    font = QApplication.font()
    if values.get("global_font", "system") != "system":
        font.setFamily(values["global_font"])
    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() * values.get("ui_scale", 100) / 100)
    return font


def interface_style(style, values):
    import re

    scale = values.get("ui_scale", 100) / 100
    if scale != 1:
        style = re.sub(r"font-size: (\d+)px", lambda m: f"font-size: {round(int(m[1])*scale)}px", style)
    if values.get("large_controls") == "on":
        style += "\nQPushButton, QSpinBox, QComboBox, QLineEdit { min-height: 30px; }"
    density = values.get("density")
    if density in ("compact", "spacious"):
        padding = 1 if density == "compact" else 6
        style += f"\nQTreeView::item, QListView::item {{ padding-top: {padding}px; padding-bottom: {padding}px; }}"
    return style
