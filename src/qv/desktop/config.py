#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""User settings, read from ~/.config/quickview/quickview.conf.

Deliberately small. Everything here is a *preference* — something a person
might reasonably want different. The many other constants in window.py
are safety bounds on untrusted input (frame sizes, frame counts, timeouts);
exposing those would turn a config file into a way to defeat the sandbox's
limits, so they stay in the code.

INI rather than TOML because tomllib is Python 3.11 and this project
supports 3.10. Precedence is environment variable, then file, then default:
the env var stays useful for trying a setting without editing anything.

Settings changes are reloaded by the desktop app. Manual edits also take
effect on:

    systemctl --user restart quickview.service
"""

import configparser
from fnmatch import fnmatchcase
import os

from qv.artcraft import craft

CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
    "quickview",
)
CONFIG_FILE = os.path.join(CONFIG_DIR, "quickview.conf")

# name -> (section, kind, default, env var, minimum, maximum)
# The bounds are there so a typo degrades to something usable instead of a
# daemon that will not start or a cache that eats the disk.
_SETTINGS = {
    "highlighter": ("preview", str, "pygments", "QUICKVIEW_HIGHLIGHTER", None, None),
    "shiki_theme": ("preview", str, "auto", "QUICKVIEW_SHIKI_THEME", None, None),
    "code_style": ("preview", str, "one-dark", "QUICKVIEW_CODE_STYLE",
                   None, None),
    "book_theme": ("preview", str, "paper", "QUICKVIEW_BOOK_THEME",
                   None, None),
    "panel_theme": ("appearance", str, "quicklook", "QUICKVIEW_PANEL_THEME",
                    None, None),
    "text_limit_kb": ("preview", int, 1024, "QUICKVIEW_TEXT_LIMIT_KB",
                      1, 1024 * 64),
    "pdf_max_pages": ("preview", int, 50, "QUICKVIEW_PDF_MAX_PAGES", 1, 2000),
    "office_engine": ("preview", str, "libreoffice", "QUICKVIEW_OFFICE_ENGINE",
                      None, None),
    "log_level": ("logging", str, "info", "QUICKVIEW_LOG_LEVEL", None, None),
    "disk_cache_mb": ("cache", int, 256, "QUICKVIEW_DISK_CACHE_MB", 0, 65536),
    "memory_cache_mb": ("cache", int, 96, "QUICKVIEW_MEMORY_CACHE_MB",
                        8, 8192),
}

# Keep the same file/env precedence for per-view preferences.
for _section, _entries in {
    "engines": {"notes_preview": "on", "notes_links": "off", "smart_compare": "on",
                "project_preview": "on", "code_insights": "on", "photo_insights": "on",
                "pdf_insights": "on", "media_insights": "on", "extra_readers": "on"},
    "renderers": {"enhanced_previews": "on", "preview_cache": "on", "creative_projects": "on",
                  "craft_disabled": "none", **{kind + "_renderer": "auto" for kind in craft.TYPES}},
    "general": {"close_on_blur": "on", "follow_dolphin": "on", "live_reload": "on",
                "privacy_mode": "off", "preview_history": "off", "reading_position": "off", "show_in": "both"},
    "layout": {"inspector_open": "on", "remember_layout": "off", "reading_mode": "off",
               "metadata": "classic", "show_icons": "on", "format_accents": "off",
               "animation_ms": (140, 0, 500), "density": "comfortable", "panel_shadow": "on",
               "opacity": (100, 70, 100), "global_font": "system", "ui_scale": (100, 90, 140)},
    "accessibility": {"high_contrast": "off", "large_controls": "off", "reduced_motion": "off",
                      "colour_hints": "on"},
    "associations": {"reader_rules": "", "view_rules": ""},
    "privacy": {"sensitive_files": "", "trusted_projects": "", "markdown_remote": "off"},
    "performance": {"preload": "on"},
    "limits": {"worker_memory_mb": (0, 0, 4096), "worker_timeout_s": (0, 0, 60)},
    "appearance": {"accent": "system", "icon_theme": "system", "corner_radius": (12, 0, 32),
                   "sidebar_width": (270, 250, 460), "position": "centre", "open_mode": "default"},
    "images": {"image_zoom": (0, 0, 800), "image_background": "panel",
               "image_overlay": "on", "checker_size": (10, 4, 64), "checker_theme": "neutral",
               "image_filmstrip": (0, 0, 1), "image_metadata": (1, 0, 1)},
    "folders": {"folder_mode": "grid", "folder_zoom": (100, 50, 200), "folder_sort": "name",
                "show_hidden": "off", "hover_previews": "on", "folder_preview": "off", "dim_hidden": "on",
                "folder_labels": "name", "folder_badges": "off", "folder_git": "off",
                "folder_covers": "off", "folder_remember": "off", "slideshow_seconds": (4, 1, 60),
                "thumbnail_limit": (240, 0, 240), "thumbnail_quality": (85, 40, 100)},
    "media": {"media_volume": (100, 0, 100), "media_autoplay": "on", "media_loop": "off",
              "media_artwork": "on", "media_subtitles": "off",
              "audio_waveform": "on", "video_thumbnails": "on", "artwork_blur": (0, 0, 40),
              "storyboard_columns": (3, 2, 5), "storyboard_interval": (0, 0, 600),
              "subtitle_size": (17, 10, 40), "subtitle_colour": "white", "subtitle_opacity": (71, 0, 100),
              "subtitle_cps": (20, 5, 60), "subtitle_gap": (10, 1, 120)},
    "markdown": {"markdown_theme": "book", "reading_font": "theme", "reading_size": (16, 10, 32),
                 "reading_width": (860, 360, 1600), "reading_gap": (16, 0, 40),
                 "reading_headings": (100, 75, 160), "reading_leading": (150, 110, 220),
                 "markdown_tables": "striped", "markdown_code": "auto", "markdown_css": ""},
    "code": {"code_size": (12, 8, 30), "code_font": "monospace", "code_indent": (4, 1, 12),
             "code_wrap": "on", "code_minimap": "off", "code_sticky": "on",
             "code_gutter_changes": "on", "log_latest": "on", "log_timeline": "on",
             "code_light": "auto", "code_dark": "auto", "code_weight": "normal",
             "code_spacing": (0, 0, 16), "code_ligatures": "on", "code_rainbow": "off",
             "code_matches": "on", "code_line": "on", "code_invisibles": "off",
             "code_swatches": "on", "code_profiles": "{}"},
    "shortcuts": {"find_key": "Ctrl+F", "fullscreen_key": "F11", "source_key": "Ctrl+U",
                  "pin_key": "Ctrl+Shift+P", "scratchpad_key": "Ctrl+N"},
    "data": {"data_page_size": (100, 25, 250), "data_numbers": "original", "data_colours": "blue",
             "data_view": "table", "data_freeze": (0, 0, 3), "data_depth": "on",
             "model_light": "studio", "model_background": "panel", "route_colours": "elevation"},
    "actions": {"action_order": "default", "disabled_actions": "none"},
}.items():
    for _key, _value in _entries.items():
        _default, _lo, _hi = _value if isinstance(_value, tuple) else (_value, None, None)
        _SETTINGS[_key] = (_section, type(_default), _default, "QUICKVIEW_" + _key.upper(), _lo, _hi)

DEFAULT_FILE = """\
# QuickView settings. To force a reload after manual changes:
#     systemctl --user restart quickview.service
#
# Every value below is the built-in default, shown for reference. Delete a
# line to go back to it. Each one can also be overridden for a single run
# with the matching QUICKVIEW_* environment variable.

[general]
live_reload = on
# both, dock (while open), or tray
show_in = both
# History is held in this session only. Privacy Mode also disables the
# preview caches and QuickView logging without changing saved preferences.
preview_history = off
# Resume reading up to 40 files. on = this session, persist = across launches.
reading_position = off
privacy_mode = off

[limits]
# 0 keeps each worker's built-in limits. Nonzero values can only tighten
# the virtual memory (MiB) and processing time (seconds) limits.
worker_memory_mb = 0
worker_timeout_s = 0

[preview]
# Optional Shiki uses the system Node.js and QuickView's local Shiki install.
# auto follows the panel's VS Code theme or matches built-in panels with GitHub Dark or Light.
highlighter = pygments
shiki_theme = auto

# Pygments style for source files: dracula, gruvbox-dark, nord, monokai,
# native, solarized-dark … anything Pygments ships.
code_style = one-dark

# Page colours for EPUB books: paper, sepia, dark, gruvbox-dark,
# gruvbox-light. Only the page is themed; the panel around it does not
# change.
book_theme = paper

# How much of a text file to read, in KiB. Bigger files are shown
# truncated — the highlighter's cost climbs with length.
text_limit_kb = 1024

# How many pages of a PDF or office document to render at most.
pdf_max_pages = 50

# libreoffice keeps automatic Office routing for existing installations.
# builtin disables all external Office layout and legacy readers.
office_engine = libreoffice

[engines]
notes_preview = on
# Allow same-folder note and image reads for backlinks and embedded content.
notes_links = off
smart_compare = on
project_preview = on
code_insights = on
photo_insights = on
pdf_insights = on
media_insights = on
extra_readers = on

[renderers]
# Automatic tries installed ArtCraft tools for Office and project files.
# Ordinary images, SVG and PDF keep their native views by default.
enhanced_previews = on
creative_projects = on
preview_cache = on
document_renderer = auto
spreadsheet_renderer = auto
presentation_renderer = auto
pdf_renderer = auto
image_renderer = auto
raw_renderer = auto
vector_renderer = auto

[appearance]
# breeze follows the desktop's Qt palette, including its accent colour.
# quicklook keeps a fixed dark panel with the close button on the left.
# Choose a downloaded VS Code theme under Settings → Appearance.
panel_theme = quicklook

[logging]
# How much the daemon writes to ~/.local/share/quickview/quickview.log and
# to the journal (journalctl --user -u quickview).
#
#   error    only failures
#   warning  failures and recoverable problems
#   info     the above, plus one line per preview
#   debug    everything, including cache hits and worker lifecycle
#
# Crash reports are not affected: a native segfault always lands in
# crash.log, whatever this is set to.
log_level = info

[cache]
# Rendered previews kept on disk, in MiB. 0 disables the disk cache.
disk_cache_mb = 256

# Decoded pixmaps kept in memory, in MiB. This is on top of the ~300 MB the
# resident Qt process costs.
memory_cache_mb = 96
"""


# Settings whose value has to be one of a known set. A style name is
# free-form (Pygments owns that list and ships dozens), but a page palette
# is not: an unrecognised one would silently render every book white.
# The palettes themselves live in renderers.BOOK_THEMES, which runs in the
# jail — this is the list a person may type, and a test keeps the two equal.
_CHOICES = {
    **{kind + "_renderer": ("auto", "builtin", app) + (("libreoffice",) if app in craft.OFFICE else ())
       for kind, app in craft.TYPES.items()},
    **{name: ("on", "off") for name, setting in _SETTINGS.items() if setting[2] in ("on", "off")},
    "reading_position": ("off", "on", "persist"),
    "show_in": ("both", "dock", "tray"),
    "density": ("compact", "comfortable", "spacious"),
    "metadata": ("classic", "badges", "hidden"),
    "position": ("centre", "remember"),
    "open_mode": ("default", "choose"),
    "image_background": ("panel", "checker", "white", "black"),
    "checker_theme": ("neutral", "light", "dark"),
    "subtitle_colour": ("white", "yellow", "cyan"),
    "folder_labels": ("name", "size", "modified", "none"),
    "folder_mode": ("grid", "list", "tree", "treemap", "sunburst", "auto", "masonry", "filmstrip"),
    "folder_sort": ("name", "size", "modified", "kind"),
    "data_view": ("table", "split"),
    "data_numbers": ("original", "grouped", "scientific"),
    "data_colours": ("blue", "amber", "violet", "off"),
    "model_light": ("studio", "daylight", "soft", "unlit"),
    "model_background": ("panel", "charcoal", "ivory", "sky"),
    "route_colours": ("elevation", "solid"),
    "highlighter": ("pygments", "shiki"),
    "code_weight": ("normal", "medium", "bold"),
    "markdown_theme": ("book", "github", "obsidian", "paper", "editorial", "midnight", "terminal"),
    "markdown_tables": ("striped", "grid", "simple"),
    "shiki_theme": ("auto", "github-dark", "github-light", "dracula",
                    "nord", "one-dark-pro", "dark-plus", "light-plus"),
    "book_theme": ("paper", "sepia", "dark", "gruvbox-dark", "gruvbox-light"),
    # The panel's own colours. Same reasoning as book_theme: a typo here
    # would otherwise leave the window with no palette at all.
    "panel_theme": ("quicklook", "breeze"),
    # Named levels only, so a typo cannot silence the log entirely — and so
    # setup_logging() can map straight onto the logging module's constants.
    "log_level": ("error", "warning", "info", "debug"),
    # A typo falls back to the default rather than to either engine by
    # accident.
    "office_engine": ("libreoffice", "builtin"),
}


def _clamp(value, low, high):
    if low is not None:
        value = max(low, value)
    if high is not None:
        value = min(high, value)
    return value


def load(path: str = CONFIG_FILE) -> dict:
    """Every setting, resolved. Never raises: bad input falls back."""
    parsed = configparser.ConfigParser(interpolation=None)
    try:
        parsed.read(path, encoding="utf-8")
    except (OSError, UnicodeDecodeError, configparser.Error):
        parsed = configparser.ConfigParser(interpolation=None)  # unreadable or malformed

    out = {}
    for name, (section, kind, default, env, low, high) in _SETTINGS.items():
        raw = os.environ.get(env)
        if raw is None:
            raw = parsed.get(section, name, fallback=None)
        if raw is None:
            out[name] = default
            continue
        raw = raw.strip()
        if kind is int:
            try:
                out[name] = _clamp(int(raw), low, high)
            except ValueError:
                out[name] = default
        else:
            choices = _CHOICES.get(name)
            if name in ("shiki_theme", "panel_theme") and raw.startswith("vs-"):
                from qv.desktop.code_themes import CUSTOM
                if CUSTOM.fullmatch(raw):
                    out[name] = raw
                    continue
            if choices and raw.lower() not in choices:
                out[name] = default  # a typo reads as "the default", not as
                continue             # a book with no colours at all
            out[name] = raw.lower() if choices else (raw or default)
    return out


def secondary_key(values, default):
    assigned = {values[k] for k, spec in _SETTINGS.items() if spec[0] == "shortcuts"}
    return next((key for key in (default, "Ctrl+Alt+" + default[-1], "Ctrl+Shift+" + default[-1])
                 if key not in assigned), "")


def sensitive(path, values):
    patterns = values.get("sensitive_files", "")
    if not patterns:
        return False
    name = os.path.basename(path)
    return any(fnmatchcase(name, part.strip()) for part in patterns.split(",") if part.strip())


def rules(text, *, readers=False):
    result = {}
    for pair in text.split(","):
        if not pair.strip():
            continue
        key, _, value = pair.partition("=")
        key, value = key.strip(), value.strip()
        if (not key or not value or "/" in key or len(key) > 128 or len(value) > 80
                or (readers and value.lower() not in ("text", "json", "csv", "markdown", "archive", "image", "pdf"))):
            raise ValueError("Use filename=reader or *.extension=reader. Check the supported names.")
        result[key] = value.lower() if readers else value
    return result


def association(path, values, key):
    if not values.get(key):
        return None
    name = os.path.basename(path)
    try:
        options = rules(values[key], readers=key == "reader_rules")
    except ValueError:
        return None
    return options.get(name) or next((v for k, v in options.items() if fnmatchcase(name, k)), None)


def runtime_settings(values):
    if values["privacy_mode"] == "on":
        return dict(values, preview_cache="off", preview_history="off", reading_position="off")
    return values


def write_default_if_missing(path: str = CONFIG_FILE) -> bool:
    """Drop a commented template next to the user's other settings.

    Only ever creates; an existing file is never rewritten, so nothing a
    person edited can be lost to an upgrade.
    """
    if os.path.exists(path):
        return False
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(DEFAULT_FILE)
        return True
    except OSError:
        return False  # read-only home, or a race with another daemon


def save(changes, path):
    """Update only the selected preferences, preserving comments and unknown keys."""
    from pathlib import Path
    import re
    from qv.desktop.integrations import atomic_write

    path = Path(path).resolve()
    text = path.read_text() if path.exists() else DEFAULT_FILE
    parsed = configparser.ConfigParser(interpolation=None)
    parsed.read_string(text)
    for key, value in changes.items():
        section = _SETTINGS[key][0]
        if "\n" in str(value) or "\r" in str(value):
            raise ValueError(f"Invalid value for {key}")
        header = re.search(rf"(?m)^\s*\[{section}\][^\n]*", text)
        line = f"{key} = {value}"
        if not header:
            text += f"\n[{section}]\n{line}\n"
            continue
        start = header.end()
        end = text.find("\n[", start)
        if end < 0:
            end = len(text)
        body, count = re.subn(rf"(?im)^[ \t]*{key}[ \t]*[:=].*$",
                              lambda _: line, text[start:end])
        text = text[:start] + (body if count else "\n" + line + body) + text[end:]
    atomic_write(path, text)
