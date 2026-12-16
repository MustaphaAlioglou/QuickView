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
    "sel_tree": "#505050",
    "sel_table": "#505050",
    "tree_hover": "#303030",
    "tab_sel": "#3b3b3b",
    "tab_sel_text": "#ffffff",
    # Furniture.
    "scroll_handle": "#555555",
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

    return {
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
        "accent_text": _hex(highlight_text),
        "sel_tree": _hex(highlight),
        "sel_table": _hex(highlight),
        "tree_hover": _hex(_mix(alt, highlight, 0.2)),
        "tab_sel": _hex(base),
        "tab_sel_text": _hex(text),

        "scroll_handle": _hex(_mix(win, text, 0.35)),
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


def load(name: str, palette=None) -> dict:
    """The named theme, falling back to the default one."""
    if name == "breeze" and palette is not None:
        return breeze(palette)
    return dict(QUICKLOOK)
