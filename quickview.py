#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""QuickView — a macOS Quick Look style previewer for KDE.

Usage: quickview <file> [file ...]
       quickview --daemon       run resident (systemd user service does this)
       quickview --clear-cache  empty the disk preview cache

Keys:
  Space / Esc / Q   close the preview
  Left / Right      previous / next file (the selection if several files
                    were passed, otherwise siblings in the same folder)
  Enter             open the file in its default application

A second invocation while a preview is open is forwarded to the running
instance: same file toggles the window closed (like Quick Look), a
different file switches the preview.
"""

import array
import base64
import faulthandler
import hashlib
import html
import json
import logging
import logging.handlers
import mmap
import os
import shutil
import socket
import struct
import subprocess
import sys
from collections import OrderedDict
from string import Template

import config
import ipc
import theme
import views
# What the daemon asks the renderers: which engine the workers will use for
# office documents, for the cache key, and the bounds a workbook is held to.
# renderers imports nothing at module level, so this loads no parser here.
from renderers import (
    SHEET_MAX_CELL_CHARS, SHEET_MAX_COLS, SHEET_MAX_ROWS, SHEET_MAX_SHEETS,
    office_suite,
)

from PySide6.QtCore import (
    Qt, QUrl, QEvent, QPoint, QRect, QSize, QObject, QSocketNotifier,
    QThreadPool, QTimer, QFileInfo, QMimeDatabase, QStandardPaths, Signal,
)
from PySide6.QtGui import (
    QAction, QFont, QGuiApplication, QIcon, QImage, QKeySequence, QRegion,
    QPainter, QPixmap, QShortcut, QColor, QDesktopServices,
    QTextCharFormat, QTextCursor,
)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileIconProvider, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSlider, QStackedLayout, QStyle,
    QStyleOptionSlider, QTableWidget, QTableWidgetItem,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
    QGraphicsDropShadowEffect, QListWidget, QListWidgetItem, QStackedWidget,
)

SOCKET_PATH = ipc.socket_path()
# User settings, read once at startup — see config.py for the file's shape
# and why the surface is deliberately this small.
SETTINGS = config.load()

TEXT_PREVIEW_LIMIT = SETTINGS["text_limit_kb"] * 1024
# Page colours for EPUB books — see renderers.BOOK_THEMES for the palettes.
# The name is passed to the worker (which owns the colours) and folded into
# the page cache key, so switching themes re-renders instead of serving the
# old one's pages back.
BOOK_THEME = SETTINGS["book_theme"]
# Any Pygments style name: dracula, gruvbox-dark, nord, monokai, native…
# one-dark's own background (#282C34) is a shade off the panel's #222226,
# so its palette sits in this panel without recolouring anything.
CODE_STYLE = SETTINGS["code_style"]

# Listed by container, not by application: a preview of any of these is a
# listing of what is inside, never an extraction.
ARCHIVE_MIMES = (
    "application/zip", "application/vnd.rar", "application/x-7z-compressed",
    "application/x-compressed-tar", "application/x-tar", "application/gzip",
    "application/x-xz-compressed-tar", "application/x-bzip-compressed-tar",
    "application/vnd.debian.binary-package", "application/x-cd-image",
)
ARCHIVE_EXTENSIONS = {".zip", ".rar", ".7z", ".tar", ".tgz", ".txz", ".tbz2"}
# OOXML and ODF documents: zip containers full of XML. Shown as pages —
# laid out by LibreOffice in the jail when the system has it, and otherwise
# with the standard library alone. A slide deck is absolutely positioned
# graphics that only an office suite can lay out, so without one it shows
# the thumbnail the deck embeds, with its text a button away.
OFFICE_MIMES = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.oasis.opendocument.text",
    "application/vnd.oasis.opendocument.spreadsheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    "application/vnd.oasis.opendocument.presentation",
)
# The legacy binary formats and RTF, which nothing but an office suite can
# read: shown as pages when LibreOffice is there, and as the metadata card
# when it is not — or when office_engine = builtin turns it off.
SUITE_ONLY_MIMES = (
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/rtf",
    "text/rtf",
)

# Markdown gets both views: rendered pages (Qt's own Markdown parser, run
# in the jail like every other one) and the highlighted source, with the
# titlebar button flipping between them the way it does for HTML.
MARKDOWN_MIMES = ("text/markdown", "text/x-markdown")
JSON_TREE_MAX_NODES = 20000  # renderers.JSON_MAX_NODES; not imported here
JSON_EXTENSIONS = {".json", ".geojson", ".har", ".webmanifest", ".topojson"}
DELIMITED_EXTENSIONS = {".csv", ".tsv", ".tab", ".psv"}
DELIMITED_MIMES = ("text/csv", "text/tab-separated-values")
MARKDOWN_EXTENSIONS = {".md", ".markdown", ".mdown", ".mkd", ".mkdn"}

# Spreadsheets take a different route from the rest of OFFICE_MIMES: a
# workbook is a grid, so it gets a real table with a tab per sheet instead of
# being poured into page images. A file that will not parse as one falls back
# to the office page view, which is why these stay in OFFICE_MIMES too.
SPREADSHEET_MIMES = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel.sheet.macroEnabled.12",
    "application/vnd.oasis.opendocument.spreadsheet",
)
SPREADSHEET_EXTENSIONS = {".xlsx", ".xlsm", ".ods"}
# A legacy .xls gets the grid too, but only through LibreOffice, which
# converts it to xlsx in the jail first; without it, it keeps the card.
LEGACY_SPREADSHEET_MIMES = ("application/vnd.ms-excel",)

# A book is a zip of XHTML with a reading order, which the office page
# pipeline can lay out — see renderers.epub_pages. What it gets on top of a
# document is a table of contents, and the sidebar that lists it.
EPUB_MIMES = ("application/epub+zip",)
EPUB_EXTENSIONS = {".epub"}
# The chapter sidebar, in pixels. The panel grows by this much when the
# sidebar opens rather than squeezing the pages, which are already rendered
# at a fixed width and would only start scrolling sideways.
TOC_WIDTH = 260

# Painting formats Qt cannot read, which renderers.decode_image falls back
# to its own readers for once Qt reports no handler — see _decode_native.
# The extensions are listed because their MIME types are not all image/*
# (a .kra is application/x-krita, a .psb is usually nothing at all), so
# without this they would land on the metadata card rather than in the
# branch that can read them.
LAYERED_EXTENSIONS = {".psd", ".psb", ".kra", ".ora"}
AI_EXTENSIONS = {".ai"}

TEXT_EXTENSIONS = {
    ".txt", ".md", ".rst", ".log", ".ini", ".cfg", ".conf", ".toml",
    ".yaml", ".yml", ".json", ".xml", ".html", ".htm", ".css", ".js",
    ".ts", ".py", ".r", ".sh", ".bash", ".zsh", ".c", ".h", ".cpp",
    ".hpp", ".rs", ".go", ".java", ".kt", ".rb", ".pl", ".lua", ".sql",
    ".csv", ".tsv", ".tex", ".bib", ".desktop", ".service", ".env",
}


APP_DIR = os.path.dirname(os.path.abspath(__file__))
WORKER_HELPER = os.path.join(APP_DIR, "worker.py")
# Cap on rendered pages so a 2000-page (or hostile) PDF can't grind the
# helper for minutes; the title says when the preview is truncated.
PDF_MAX_PAGES = SETTINGS["pdf_max_pages"]
OFFICE_ENGINE = SETTINGS["office_engine"]

CACHE_DIR = os.path.join(
    os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")),
    "quickview", "previews",
)
# Every cache key carries this. Entries are keyed on the source file's
# path, mtime, size and the box it was fitted to — nothing about *how* it
# was rendered — so without a version, changing a renderer would leave the
# old output being served for ever. Bump it whenever a change alters the
# bytes a preview produces. This replaces bumping variant strings by hand,
# which is what the PDF path's "v2" used to be.
CACHE_VERSION = 3

CACHE_CAP_BYTES = SETTINGS["disk_cache_mb"] * 1024 * 1024
# The memory tier holds screen-sized pixmaps (~25 MB each on a 4K display),
# so it must be bounded by bytes, not entry count, in a process that never
# exits.
MEM_CACHE_BYTES = SETTINGS["memory_cache_mb"] * 1024 * 1024

DATA_DIR = os.path.join(
    os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")),
    "quickview",
)
LOG_FILE = os.path.join(DATA_DIR, "quickview.log")
LOG_MAX_BYTES = 5 * 1024 * 1024

PNG_MAGIC = b"\x89PNG"
JPEG_MAGIC = b"\xff\xd8\xff"
# Sanity bound on one frame of a helper's stdout stream. The largest a
# legitimate frame gets is a screen-sized raw image — 21 MB on a 4K panel —
# so anything past this is a broken or hostile helper.
MAX_FRAME_BYTES = 64 * 1024 * 1024
# Frame slots the media worker cycles through in shared memory.
MEDIA_SLOTS = 2
# Playback speeds offered by the speed button, slowest first. The worker
# clamps whatever it is sent; this is only the menu.
PLAYBACK_RATES = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
# The speed and mute buttons, which are sized together so they match. Wide
# enough for "0.25×", which needs 59 px of the 12 px label plus the 28 px
# of padding #openBtn carries.
MEDIA_BUTTON_W = 68
MEDIA_BUTTON_H = 28
# The worker caps frames too, but it is the untrusted side of the socket:
# 512 screen-sized pixmaps is gigabytes of daemon memory, so the frames a
# preview will actually hold are bounded here as well.
# Formats show_file() treats as animations by default: a still WebP would
# otherwise pay a decode round trip to learn it has one frame.
ANIM_MIMES = ("image/gif", "image/apng")
ANIM_MAX_FRAMES = 512
ANIM_MAX_PIXMAP_BYTES = 256 * 1024 * 1024

log = logging.getLogger("quickview")


def setup_logging():
    os.makedirs(DATA_DIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    file_h = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=LOG_MAX_BYTES, backupCount=1
    )
    file_h.setFormatter(fmt)
    err_h = logging.StreamHandler()
    err_h.setFormatter(fmt)
    log.addHandler(file_h)
    log.addHandler(err_h)
    # config.py's _CHOICES guarantees one of error/warning/info/debug, so the
    # attribute is always there; the default is belt and braces.
    log.setLevel(getattr(logging, SETTINGS["log_level"].upper(), logging.INFO))

    # Native crashes (a segfault inside a Qt decoder, etc.) can't be caught
    # by Python's exception machinery — faulthandler dumps a traceback to
    # crash.log on SIGSEGV/SIGABRT/SIGBUS/SIGFPE/SIGILL before exiting.
    crash_fh = open(os.path.join(DATA_DIR, "crash.log"), "a")
    faulthandler.enable(file=crash_fh, all_threads=True)
    sys.excepthook = lambda *exc: log.critical(
        "unhandled exception", exc_info=exc
    )


# ------------------------------------------------------------------ cache
# Two tiers, like macOS quicklookd: decoded pixmaps stay in the daemon's
# memory (see QuickView._mem_cache), and rendered PNGs persist on disk keyed
# by path + mtime + size, so a changed file re-renders and a repeat view of
# an unchanged one skips decoding entirely.

def cache_key(
    path: str, st: os.stat_result, max_w: int, max_h: int, variant: str = ""
) -> str:
    raw = (f"{CACHE_VERSION}\0{path}\0{st.st_mtime_ns}\0{st.st_size}"
           f"\0{max_w}x{max_h}")
    if variant:  # e.g. "pdf3" — page 3 of a PDF at this width
        raw += f"\0{variant}"
    # The .png suffix is part of an opaque key, not a claim about the
    # contents: an image entry is JPEG whenever it has no alpha.
    return hashlib.sha256(raw.encode()).hexdigest() + ".png"


# The panel's own stylesheet. A Template rather than a literal so both
# themes can fill it — see theme.py for the tokens.
PANEL_STYLE = Template("""
        #panel {
            background-color: $bg;
            border-radius: $radius_panel;
            border: 1px solid $border;
        }
        #titleLabel {
            color: $text; font-size: 13px; font-weight: 600;
        }
        #closeBtn {
            background-color: $close_bg; color: $text_soft;
            border: none; border-radius: $radius_close;
            font-size: 11px; font-weight: bold;
        }
        #closeBtn:hover {
            background-color: $close_hover; color: $close_hover_text;
        }
        #openBtn {
            background-color: $btn; color: $text;
            border: none; border-radius: $radius_btn; padding: 4px 14px;
            font-size: 12px;
        }
        #openBtn:hover { background-color: $btn_hover; }
        /* No dropdown arrow on the speed button: the label already says
           what it is set to, and the arrow only steals room from it. */
        #openBtn::menu-indicator { image: none; width: 0; }
        #tocBtn {
            background-color: $btn; color: $text_soft;
            border: none; border-radius: $radius_btn;
            font-size: 12px; font-weight: bold;
        }
        #tocBtn:hover { background-color: $btn_hover; }
        #tocBtn:checked { background-color: $accent; color: $accent_text; }
        /* The speed menu is a popup window, so it takes the desktop
           theme rather than the panel unless it is styled here. */
        QMenu {
            background-color: $surface; color: $text;
            border: 1px solid $border; border-radius: $radius_btn;
            padding: 4px;
        }
        QMenu::item { padding: 4px 24px 4px 24px; border-radius: 4px; }
        QMenu::item:selected { background-color: $btn_hover; }
        QMenu::indicator { width: 12px; height: 12px; left: 6px; }
        QMenu::separator {
            height: 1px; background: $border; margin: 4px 8px;
        }
        QPlainTextEdit {
            background-color: $bg; color: $text_dim;
            border: none; padding: 8px 14px;
            font-family: monospace; font-size: 12px;
        }
        QLabel { color: $text_dim; }
        /* One scrollbar for every view: a thin rounded thumb on no track,
           like the rest of the panel, instead of the desktop style's. */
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
        QHeaderView { background-color: $bg; border: none; }
        QHeaderView::section {
            background-color: $bg; color: $text_faint; border: none;
            border-bottom: 1px solid $line; padding: 5px 8px;
            font-size: 11px; font-weight: 600;
        }
        QTreeView, QListView, QTableView {
            background-color: $bg; color: $tree_text; border: none;
            outline: none; font-size: 12px;
        }
        QTreeView::item { padding: 3px 2px; }
        QTreeView::item:hover, QListView::item:hover {
            background-color: $tree_hover;
        }
        QTreeView::item:selected, QListView::item:selected {
            background-color: $sel_tree; color: $accent_text;
        }
        QToolTip {
            background-color: $surface; color: $text;
            border: 1px solid $border; padding: 4px 6px;
        }
        QSlider::groove:horizontal {
            height: 4px; background: $slider_groove; border-radius: 2px;
        }
        QSlider::handle:horizontal {
            width: 12px; margin: -4px 0; border-radius: 6px;
            background: $slider_handle;
        }
    """)


class SeekSlider(QSlider):
    """A slider that seeks to where you click, not one page nearer to it.

    A QSlider's groove is a page-step control by default: clicking it moves
    the handle a fixed amount towards the cursor, which on a seek bar means
    a click halfway through a film moves it a few seconds and the only way
    to get anywhere is to drag the handle. Every media player treats the
    whole timeline as the target, so this does too.

    The press is turned into a value and the handle moved there *before*
    the base class sees the event, so the handle is under the cursor by the
    time Qt starts its drag — one press then either seeks or begins a drag,
    with no special case for which the user meant.
    """

    def _value_at(self, x: int) -> int:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt,
            QStyle.SubControl.SC_SliderGroove, self,
        )
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt,
            QStyle.SubControl.SC_SliderHandle, self,
        )
        # The handle has width, so the travel is shorter than the groove and
        # the usable span starts half a handle in. Without both corrections
        # a click at either end lands short of the end of the file.
        span = groove.width() - handle.width()
        pos = x - groove.x() - handle.width() // 2
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), pos, max(span, 1)
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.maximum() > self.minimum():
            self.setSliderPosition(self._value_at(int(event.position().x())))
            self.sliderMoved.emit(self.value())
        super().mousePressEvent(event)


class MatchOverlay(QWidget):
    """Translucent highlight boxes drawn over one rendered PDF page.

    Parented to the page's QLabel and sized to it, so the rectangles the
    worker sends — already in page pixels — need no further transform. The
    widget is transparent to clicks so it never swallows a drag on the page
    underneath.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._rects = []
        self._current = ()  # indices of the active match, empty on this page

    def set_matches(self, rects: list, current=None):
        """`current` is the range of indices belonging to the active match."""
        self._rects = rects
        self._current = current or ()
        self.update()

    def paintEvent(self, _event):
        if not self._rects:
            return
        painter = QPainter(self)
        for i, (x, y, w, h) in enumerate(self._rects):
            # The match the reader is standing on is opaque enough to find
            # at a glance; the rest are a soft wash so the page stays legible.
            painter.fillRect(
                QRect(x, y, w, h),
                QColor(255, 190, 40, 200) if i in self._current
                else QColor(255, 220, 90, 90),
            )
        painter.end()


def is_cache_blob(data: bytes) -> bool:
    """Whether a worker frame is an encodable image for the disk cache.

    The image op's cache frame is JPEG for photographs and PNG when the
    image has alpha (see renderers.encode_cached), so both magics count.
    """
    return data[:4] == PNG_MAGIC or data[:3] == JPEG_MAGIC


def png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG's IHDR, without decoding the image."""
    if len(data) < 24 or data[:4] != PNG_MAGIC or data[12:16] != b"IHDR":
        return None
    w = int.from_bytes(data[16:20], "big")
    h = int.from_bytes(data[20:24], "big")
    return (w, h) if w > 0 and h > 0 else None


def image_from_raw(data: bytes, header: dict) -> QImage:
    """Rebuild a QImage from the worker's raw ARGB32 frame.

    The geometry is worker-supplied, and the worker is the process that
    just parsed a hostile file, so it is checked against the buffer before
    Qt is pointed at it: an overlarge stride or a short frame would have
    QImage read past the end of the allocation. Returns a null QImage when
    anything does not line up, which the caller already treats as a failed
    render.
    """
    try:
        w = int(header.get("w", 0))
        h = int(header.get("h", 0))
        stride = int(header.get("stride", 0))
    except (TypeError, ValueError):
        return QImage()
    if header.get("fmt") != "argb32":
        return QImage()
    if w <= 0 or h <= 0 or stride < w * 4:
        return QImage()
    if len(data) < stride * h:
        return QImage()
    # .copy() because the QImage above only borrows `data`, which is a
    # Python object free to be collected the moment this returns.
    return QImage(data, w, h, stride, QImage.Format.Format_ARGB32).copy()


def cache_read_head(key: str, n: int = 24) -> bytes | None:
    """The first n bytes of a cached file — enough for a PNG's IHDR."""
    try:
        with open(os.path.join(CACHE_DIR, key), "rb") as fh:
            return fh.read(n)
    except OSError:
        return None


def cache_read(key: str) -> bytes | None:
    fp = os.path.join(CACHE_DIR, key)
    try:
        with open(fp, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    try:
        os.utime(fp)  # freshen so the pruner drops oldest-viewed first
    except OSError:
        pass  # the data is already read — a failed freshen is no reason to drop it
    return data


def cache_remove(key: str):
    try:
        os.unlink(os.path.join(CACHE_DIR, key))
    except OSError:
        pass


# Rescanning the whole cache dir on every write is O(entries); amortize by
# pruning only after enough new bytes have accumulated to matter. Starting
# at the threshold forces one prune on the first write of a session, which
# also cleans up an over-cap cache left behind by a previous run.
_PRUNE_EVERY_BYTES = CACHE_CAP_BYTES // 8
_unpruned_bytes = _PRUNE_EVERY_BYTES


def cache_write(key: str, png: bytes):
    global _unpruned_bytes
    if CACHE_CAP_BYTES <= 0:
        return  # disk cache turned off in the config file
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = os.path.join(CACHE_DIR, f".{key}.tmp")
        with open(tmp, "wb") as fh:
            fh.write(png)
        os.replace(tmp, os.path.join(CACHE_DIR, key))
    except OSError as exc:
        log.warning("cache write failed: %s", exc)
        return
    _unpruned_bytes += len(png)
    # Reset the counter only after a successful prune — zeroing it before a
    # prune that fails would suppress the next attempt until another
    # _PRUNE_EVERY_BYTES of writes accumulates, leaving an over-cap cache
    # in place for hours on a cache-hit-heavy workload.
    if _unpruned_bytes >= _PRUNE_EVERY_BYTES and prune_cache():
        _unpruned_bytes = 0


def prune_cache() -> bool:
    entries, total = [], 0
    try:
        with os.scandir(CACHE_DIR) as it:
            for e in it:
                if e.is_file():
                    st = e.stat()
                    entries.append((st.st_mtime, st.st_size, e.path))
                    total += st.st_size
    except OSError as exc:
        log.warning("cache prune failed: %s", exc)
        return False
    entries.sort()
    for _mtime, size, fp in entries:
        if total <= CACHE_CAP_BYTES:
            break
        try:
            os.unlink(fp)
            total -= size
        except OSError:
            pass
    return True


def clear_cache():
    removed = 0
    try:
        with os.scandir(CACHE_DIR) as it:
            for e in it:
                if e.is_file():
                    os.unlink(e.path)
                    removed += 1
    except OSError:
        pass
    print(f"Cleared {removed} cached previews from {CACHE_DIR}")


# ---------------------------------------------------------------- sandbox

_warned_no_bwrap = False
_bwrap_path = ...  # ... = not looked up yet; None = not installed


def find_bwrap() -> str | None:
    """shutil.which("bwrap"), resolved once — every render asked before."""
    global _bwrap_path
    if _bwrap_path is ...:
        _bwrap_path = shutil.which("bwrap")
    return _bwrap_path


def _font_binds() -> list:
    """Read-only binds that let Qt find fonts *and* their prebuilt cache.

    Without these the jail has no /etc/fonts, so fontconfig rebuilds its
    index on every single spawn: measured 583 ms vs 148 ms for a one-page
    PDF. /etc/fonts alone is worse than neither (749 ms) — it turns on the
    scan without supplying the cache that makes it cheap — so the config
    is only bound when a cache is there to go with it.
    """
    # The jail runs with --clearenv and HOME=/tmp, so fontconfig looks for
    # a user cache in /tmp/.cache/fontconfig — binding ~/.cache/fontconfig
    # at its real path leaves it invisible in there, which is how a system
    # with no /var/cache/fontconfig ended up with /etc/fonts and no usable
    # cache: the 749 ms worst case above.
    caches = []
    if os.path.isdir("/var/cache/fontconfig"):
        caches.append(("/var/cache/fontconfig", "/var/cache/fontconfig"))
    user = os.path.expanduser("~/.cache/fontconfig")
    if os.path.isdir(user):
        caches.append((user, "/tmp/.cache/fontconfig"))
    if not caches or not os.path.isdir("/etc/fonts"):
        return []
    binds = ["--ro-bind", "/etc/fonts", "/etc/fonts"]
    for src, dest in caches:
        binds += ["--ro-bind", src, dest]
    return binds


def _toplevel_binds() -> list:
    """Recreate the host's /lib, /lib64, /bin, /sbin inside the jail.

    Only /usr is bound, so the loader's own path has to be rebuilt. Where
    these point differs per distro — /lib64 -> usr/lib on Arch, but
    usr/lib64 on Fedora and Debian, where guessing "usr/lib" leaves the
    jail with no ld.so and every helper dies before main() — so copy the
    host's real link target rather than assume one. A distro that never
    merged /usr has these as real directories: bind those read-only.
    """
    flags = []
    for path in ("/lib", "/lib64", "/bin", "/sbin"):
        if os.path.islink(path):
            flags += ["--symlink", os.readlink(path), path]
        elif os.path.isdir(path):
            flags += ["--ro-bind", path, path]
    return flags


def sandbox_flags(bwrap: str) -> list:
    """The jail every helper runs in: read-only /usr + this app dir, no
    network, no writes, no capabilities, its own everything."""
    return [
        bwrap,
        "--ro-bind", "/usr", "/usr",
        *_toplevel_binds(),
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--ro-bind", APP_DIR, APP_DIR,
        *_font_binds(),
        # The loader's cache of where libraries live. Without it a library
        # found only through /etc/ld.so.conf.d (Fedora's pipewire libjack,
        # which ffprobe links) cannot be loaded. A list of paths, no more.
        *(["--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"]
          if os.path.exists("/etc/ld.so.cache") else []),
        "--unshare-all",
        "--cap-drop", "ALL",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--setenv", "QT_QPA_PLATFORM", "offscreen",
        "--setenv", "HOME", "/tmp",
        "--setenv", "XDG_RUNTIME_DIR", "/tmp",
    ]


# --------------------------------------------------------- worker pool
# The jail costs ~3 ms; importing PySide6 in the helper costs ~150 ms. So
# the helper is booted *before* it is needed and parked on a socket, and the
# file reaches it as a file descriptor (SCM_RIGHTS) rather than a bind
# mount — the jail then needs no access to the user's filesystem at all.
#
# Isolation is unchanged from the old throwaway helpers: a worker handles
# one file and exits. What changed is who waits for the boot — a spare, not
# the user.

WORKER_SPARES = 2
JOB_TIMEOUT_MS = 20000
MEDIA_HELPER = os.path.join(APP_DIR, "media_worker.py")


def build_worker_command(fd: int) -> list | None:
    """bwrap command for a warm worker, or None when we must refuse.

    Note what is *not* here: no --ro-bind of any user file. The worker sees
    /usr, this app dir and fonts, and gets its file as a descriptor.
    """
    helper = [sys.executable, WORKER_HELPER, str(fd)]
    bwrap = find_bwrap()
    if bwrap:
        return sandbox_flags(bwrap) + ["--"] + helper
    if os.environ.get("QUICKVIEW_ALLOW_UNSANDBOXED") == "1":
        return helper
    global _warned_no_bwrap
    if not _warned_no_bwrap:
        _warned_no_bwrap = True
        log.warning(
            "bwrap not found — refusing to decode untrusted files "
            "(install bubblewrap, or set QUICKVIEW_ALLOW_UNSANDBOXED=1 "
            "to accept the risk)"
        )
    return None


class Worker:
    """A booted, idle, jailed process waiting for its one job."""

    def __init__(self, proc, sock):
        self.proc = proc
        self.sock = sock
        self.err = bytearray()
        # Drained from the moment it is spawned, not from the moment it is
        # given a job: a spare that chatters during Qt's boot (a broken font
        # cache, QT_LOGGING_RULES) would otherwise fill the 64 KiB pipe
        # buffer and block before it ever reads its request.
        self._errnotifier = QSocketNotifier(
            proc.stderr.fileno(), QSocketNotifier.Type.Read
        )
        self._errnotifier.activated.connect(self._drain_err)

    def _drain_err(self):
        try:
            chunk = os.read(self.proc.stderr.fileno(), 4096)
        except OSError:
            self._errnotifier.setEnabled(False)
            return
        if not chunk:
            self._errnotifier.setEnabled(False)
            return
        # Bounded: a hostile file can make Qt chatter indefinitely and we
        # only ever log the first few hundred characters.
        if len(self.err) < 4096:
            self.err += chunk

    def kill(self):
        self._errnotifier.setEnabled(False)
        for close in (self.sock.close, self.proc.kill):
            try:
                close()
            except OSError:
                pass
        try:
            # Reap it. SIGKILL is already delivered, so this returns at once;
            # skipping the wait would leave one zombie per preview behind in
            # a daemon that runs for weeks.
            self.proc.wait(timeout=2)
        except (subprocess.TimeoutExpired, OSError):
            log.warning("worker %d would not die", self.proc.pid)
        try:
            self.proc.stderr.close()
        except OSError:
            pass


class WorkerPool:
    """Keeps a couple of workers pre-booted so a preview never waits."""

    def __init__(self):
        self._spares = []

    def prime(self):
        """Top the pool back up. Cheap: fork+exec returns immediately and
        the Qt import happens in the child while the user reads."""
        while len(self._spares) < WORKER_SPARES:
            w = self._spawn()
            if w is None:
                return  # refused (no bwrap) — callers fall back
            self._spares.append(w)

    def take(self) -> Worker | None:
        while self._spares:
            w = self._spares.pop(0)
            if w.proc.poll() is None:  # still alive
                QTimer.singleShot(0, self.prime)
                return w
            log.debug("discarding dead spare worker")
            w.kill()
        w = self._spawn()  # pool was empty or stale — pay the boot cost
        QTimer.singleShot(0, self.prime)
        return w

    def shutdown(self):
        for w in self._spares:
            w.kill()
        self._spares.clear()

    def _spawn(self) -> Worker | None:
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        cmd = build_worker_command(child.fileno())
        if cmd is None:
            parent.close()
            child.close()
            return None
        try:
            os.set_inheritable(child.fileno(), True)
            proc = subprocess.Popen(
                cmd,
                pass_fds=(child.fileno(),),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            log.warning("worker spawn failed: %s", exc)
            parent.close()
            child.close()
            return None
        finally:
            child.close()
        return Worker(proc, parent)


def build_media_worker_command(fd: int) -> list | None:
    """Jail for the media player: the standard one plus an audio socket.

    Playing sound is the single capability the media worker has that the
    render workers don't. PipeWire (and its PulseAudio shim) are reached
    through sockets under the real XDG_RUNTIME_DIR, so they are bound into
    the jail's /tmp, which is where its XDG_RUNTIME_DIR points. Everything
    else — the filesystem, the network, the user's files — stays shut off.
    """
    helper = [sys.executable, MEDIA_HELPER, str(fd)]
    bwrap = find_bwrap()
    if not bwrap:
        if os.environ.get("QUICKVIEW_ALLOW_UNSANDBOXED") == "1":
            return helper
        return None
    run_dir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    audio = []
    for name in ("pipewire-0", "pulse"):
        src = os.path.join(run_dir, name)
        if os.path.exists(src):
            audio += ["--ro-bind", src, f"/tmp/{name}"]
    if os.path.isdir("/etc/pipewire"):
        audio += ["--ro-bind", "/etc/pipewire", "/etc/pipewire"]
    if not audio:
        log.warning("no PipeWire/PulseAudio socket found — preview is muted")
    return sandbox_flags(bwrap) + audio + ["--"] + helper


class MediaSession(QObject):
    """A jailed QMediaPlayer, driven over a socket.

    The daemon holds no decoder: it sends transport commands, receives
    status, and blits frames the worker has written into shared memory.
    """

    def __init__(self, window, path, max_w, max_h, handlers):
        super().__init__(window)
        self._handlers = handlers
        self._buf = bytearray()
        self._alive = False
        self._mm = None
        self.slot_bytes = max_w * max_h * 4

        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        cmd = build_media_worker_command(child.fileno())
        if cmd is None:
            parent.close()
            child.close()
            QTimer.singleShot(
                0, lambda: handlers["error"]("sandbox refused (no bwrap)")
            )
            return
        try:
            media_fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        except OSError as exc:
            parent.close()
            child.close()
            reason = str(exc)  # exc is unbound once the except block ends
            QTimer.singleShot(0, lambda: handlers["error"](reason))
            return

        # A memfd is the frame transport: an anonymous shared buffer that
        # crosses the jail as a descriptor, so it works with --unshare-ipc
        # (SysV/POSIX shared memory would not).
        frame_fd = os.memfd_create("quickview-frames")
        os.ftruncate(frame_fd, self.slot_bytes * MEDIA_SLOTS)
        self._mm = mmap.mmap(frame_fd, self.slot_bytes * MEDIA_SLOTS)

        try:
            os.set_inheritable(child.fileno(), True)
            self._proc = subprocess.Popen(
                cmd,
                pass_fds=(child.fileno(),),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            for fd in (media_fd, frame_fd):
                os.close(fd)
            parent.close()
            child.close()
            reason = str(exc)  # exc is unbound once the except block ends
            QTimer.singleShot(0, lambda: handlers["error"](reason))
            return
        finally:
            child.close()

        self._sock = parent
        self._alive = True
        self._notifier = QSocketNotifier(
            parent.fileno(), QSocketNotifier.Type.Read, self
        )
        self._notifier.activated.connect(self._readable)

        job = json.dumps({
            "op": "media", "max_w": max_w, "max_h": max_h,
            "slot_bytes": self.slot_bytes,
        }).encode()
        try:
            parent.sendmsg(
                [struct.pack(">I", len(job))],
                [(
                    socket.SOL_SOCKET, socket.SCM_RIGHTS,
                    array.array("i", [media_fd, frame_fd]),
                )],
            )
            parent.sendall(job)
        except OSError as exc:
            reason = str(exc)  # exc is unbound once the except block ends
            QTimer.singleShot(0, lambda: handlers["error"](reason))
        finally:
            os.close(media_fd)
            os.close(frame_fd)  # the worker and our mmap keep it alive

    # ------------------------------------------------------------ control
    def send(self, msg: dict):
        if not self._alive:
            return
        payload = json.dumps(msg).encode()
        try:
            self._sock.sendall(struct.pack(">I", len(payload)) + payload)
        except OSError:
            self.stop()

    def stop(self):
        if not self._alive:
            return
        self._alive = False
        self._notifier.setEnabled(False)
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            self._proc.kill()
        except OSError:
            pass
        try:
            # Bounded, like Worker.kill(): SIGKILL is already delivered, so
            # this normally returns at once — but a worker wedged in an
            # uninterruptible read on a stalled mount must not take the
            # window, the shortcuts and the IPC socket down with it.
            self._proc.wait(timeout=2)
        except (subprocess.TimeoutExpired, OSError):
            log.warning("media worker %d would not die", self._proc.pid)
        if self._mm is not None:
            self._mm.close()
            self._mm = None

    # ------------------------------------------------------------ reading
    def _readable(self):
        if not self._alive:
            return
        try:
            chunk = self._sock.recv(1 << 16)
        except OSError as exc:
            self._handlers["error"](str(exc))
            self.stop()
            return
        if not chunk:
            self.stop()
            self._handlers["error"]("player exited")
            return
        self._buf += chunk
        while len(self._buf) >= 4:
            (n,) = struct.unpack(">I", self._buf[:4])
            if n > MAX_FRAME_BYTES or len(self._buf) < 4 + n:
                if n > MAX_FRAME_BYTES:
                    self.stop()
                return
            try:
                msg = json.loads(bytes(self._buf[4:4 + n]))
            except ValueError:
                self.stop()
                return
            del self._buf[:4 + n]
            self._dispatch(msg)

    def _dispatch(self, msg: dict):
        kind = msg.get("t")
        if kind == "frame":
            img = self.read_frame(msg)
            if img is not None:
                self._handlers["frame"](img)
        elif kind in self._handlers:
            self._handlers[kind](msg)

    def read_frame(self, msg: dict):
        """Copy one frame out of shared memory as a QImage."""
        if self._mm is None:
            return None
        try:
            slot, w, h = int(msg["slot"]), int(msg["w"]), int(msg["h"])
            stride = int(msg["stride"])
        except (KeyError, TypeError, ValueError):
            return None
        if not 0 <= slot < MEDIA_SLOTS:
            return None  # no such slot to release either
        img = self._copy_frame(slot, w, h, stride)
        # The slot is free for the worker to fill again — either because
        # the pixels are copied out, or because the frame was rejected and
        # there is nothing left to preserve. Until this ack lands, the
        # worker holds off, so a daemon busy with layout can no longer be
        # handed a slot whose contents have already been replaced.
        self.send({"t": "ack", "slot": slot})
        return img

    def _copy_frame(self, slot: int, w: int, h: int, stride: int):
        # The worker is untrusted, so every number is checked before it
        # reaches QImage: a frame claiming w=100000, h=1, stride=4 passes a
        # size check on stride * h alone and then reads far past the slot.
        if w <= 0 or h <= 0:
            return None
        if stride < w * 4:  # Format_RGB32: four bytes a pixel, minimum
            return None
        need = stride * h
        if need <= 0 or need > self.slot_bytes:
            return None
        # Copied, not wrapped: the worker fills this slot again as soon as
        # it is acked, and QImage would still be pointing at it.
        off = slot * self.slot_bytes
        data = bytes(self._mm[off:off + need])
        if len(data) < need:  # a short mmap slice would be read past, too
            return None
        return QImage(data, w, h, stride, QImage.Format.Format_RGB32).copy()


class FileReader(QObject):
    """Reads a bounded slice of a file on a pool thread.

    Only used for the text preview, which parses nothing — but a file on a
    stalled network mount blocks just as hard as a hostile parser, and the
    daemon's socket has to keep answering.

    Deliberately not a QRunnable: the pool touches a runnable again *after*
    run() returns (to check autoDelete), so a reader whose last reference
    was dropped by the daemon in the meantime would be a use-after-free.
    Handing the pool a bound method instead leaves the lifetime to Python —
    the pool's own wrapper holds this object until run() has finished.
    """

    done = Signal(bytes, str)

    def __init__(self, path: str, limit: int):
        super().__init__()
        self._path = path
        self._limit = limit

    def run(self):
        try:
            with open(self._path, "rb") as fh:
                self.done.emit(fh.read(self._limit), "")
        except OSError as exc:
            self.done.emit(b"", str(exc))


class FolderScanner(QObject):
    """Totals for a folder tree, on a pool thread.

    A directory walk parses nothing, but a big tree (or a stalled mount)
    takes seconds, and the listing is on screen long before then: this
    fills in the size and the breakdown when it is done. It stops at a
    budget of entries and time, and says so, rather than walking a whole
    disk because someone pressed Space on /.
    """

    done = Signal(dict)
    MAX_ENTRIES = 60000
    MAX_SECONDS = 2.5

    def __init__(self, path: str):
        super().__init__()
        self._path = path
        self.cancelled = False

    def run(self):
        import heapq
        import time

        start = time.monotonic()
        total = files = folders = seen = 0
        by_cat = {}
        largest, newest = [], []
        complete = True
        stack = [self._path]
        while stack and not self.cancelled:
            folder = stack.pop()
            try:
                it = os.scandir(folder)
            except OSError:
                continue
            with it:
                for entry in it:
                    if entry.name.startswith("."):
                        continue  # the listing leaves them out too
                    seen += 1
                    if seen > self.MAX_ENTRIES or (
                        seen % 512 == 0
                        and time.monotonic() - start > self.MAX_SECONDS
                    ):
                        complete = False
                        stack = []
                        break
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            folders += 1
                            stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    files += 1
                    total += st.st_size
                    cat = views.category_of(entry.name)
                    if cat == "Other":
                        cat = views.category_of(entry.name, _guess_mime(entry.name))
                    size, count = by_cat.get(cat, (0, 0))
                    by_cat[cat] = (size + st.st_size, count + 1)
                    item = (st.st_size, entry.path)
                    if len(largest) < 5:
                        heapq.heappush(largest, item)
                    else:
                        heapq.heappushpop(largest, item)
                    item = (st.st_mtime, entry.path)
                    if len(newest) < 5:
                        heapq.heappush(newest, item)
                    else:
                        heapq.heappushpop(newest, item)
        if self.cancelled:
            return
        self.done.emit({
            "path": self._path, "total": total, "files": files,
            "folders": folders, "complete": complete, "by_cat": by_cat,
            "largest": sorted(largest, reverse=True),
            "newest": sorted(newest, reverse=True),
        })


_MIME_BY_EXT = QMimeDatabase()


def _guess_mime(name: str) -> str:
    """A mime type from the name alone — no read of the file's contents."""
    return _MIME_BY_EXT.mimeTypeForFile(
        name, QMimeDatabase.MatchMode.MatchExtension).name()


def friendly_time(ts: float) -> str:
    import datetime as _dt

    when = _dt.datetime.fromtimestamp(ts)
    now = _dt.datetime.now()
    clock = when.strftime("%-I:%M %p")
    if when.date() == now.date():
        return f"Today, {clock}"
    if (now.date() - when.date()).days == 1:
        return f"Yesterday, {clock}"
    if when.year == now.year:
        return when.strftime("%b %-d, ") + clock
    return when.strftime("%b %-d, %Y")


class SandboxJob(QObject):
    """One file parsed by one jailed worker, asynchronously.

    on_frame(payload) fires per frame as it arrives (so PDF page 1 shows
    while page 2 renders); on_done(ok, error) fires exactly once. Frames are
    length-prefixed the same way the standalone helpers stream them.
    """

    def __init__(self, pool, path, job, on_frame, on_done, parent=None,
                 timeout_ms: int = JOB_TIMEOUT_MS):
        super().__init__(parent)
        self._on_frame = on_frame
        self._on_done = on_done
        self._buf = bytearray()
        self.header = {}  # the worker's reply header: {"ok": ..., "count": N}
        self._header = None
        self._err = bytearray()
        self._done = False
        # Set by the worker's end-of-stream marker. Without it, a worker
        # that dies halfway looks exactly like one that finished.
        self._complete = False
        self._worker = pool.take()
        if self._worker is None:
            QTimer.singleShot(0, lambda: self._finish(False, "sandbox refused"))
            return

        try:
            fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        except OSError as exc:
            self._worker.kill()
            self._worker = None
            # Bound now: Python unbinds exc when the except block ends, so a
            # lambda reading it later raised NameError and never finished.
            reason = str(exc)
            QTimer.singleShot(0, lambda: self._finish(False, reason))
            return

        sock = self._worker.sock
        self._notifier = QSocketNotifier(
            sock.fileno(), QSocketNotifier.Type.Read, self
        )
        self._notifier.activated.connect(self._readable)
        # stderr is drained by the Worker itself, from spawn time.
        # Inactivity watchdog, not a total budget: a 50-page PDF arrives over
        # several seconds, but each frame should come quickly.
        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(
            lambda: self._finish(False, "timed out")
        )
        self._timeout_ms = timeout_ms
        self._watchdog.start(timeout_ms)

        payload = json.dumps(job).encode()
        try:
            sock.sendmsg(
                [struct.pack(">I", len(payload))],
                [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [fd]))],
            )
            sock.sendall(payload)
        except OSError as exc:
            reason = str(exc)
            QTimer.singleShot(0, lambda: self._finish(False, reason))
        finally:
            os.close(fd)  # the worker holds its own copy now

    # ------------------------------------------------------------ reading
    def _readable(self):
        if self._done:
            return
        try:
            chunk = self._worker.sock.recv(1 << 16)
        except OSError as exc:
            self._finish(False, str(exc))
            return
        if not chunk:  # worker exited
            if self._complete:
                self._finish(True)
            elif self._header is None:
                self._finish(False, "worker closed the socket")
            else:
                # Frames arrived but the end marker never did: the worker
                # died partway (a page it could not render, a kill). Saying
                # "ok" here is what let a PDF that stopped at page 7 of 50
                # be reported as a complete render.
                self._finish(False, "worker stopped before finishing")
            return
        self._watchdog.start(self._timeout_ms)
        self._buf += chunk
        while len(self._buf) >= 4:
            (n,) = struct.unpack(">I", self._buf[:4])
            if n > MAX_FRAME_BYTES:
                self._finish(False, f"absurd frame length {n}")
                return
            if len(self._buf) < 4 + n:
                return
            payload = bytes(self._buf[4:4 + n])
            del self._buf[:4 + n]
            if self._header is not None and n == 0:
                self._complete = True  # end-of-stream marker
                continue
            if self._header is None:
                try:
                    self._header = json.loads(payload)
                except ValueError:
                    self._finish(False, "malformed worker header")
                    return
                self.header = self._header
                if not self._header.get("ok"):
                    self._finish(False, self._header.get("error", "failed"))
                    return
                continue
            self._on_frame(payload)

    def _finish(self, ok: bool, error: str = ""):
        if self._done:
            return
        self._done = True
        self.cancel()
        if not ok and self._err:
            error = f"{error}: " + self._err.decode(
                "utf-8", errors="replace"
            ).strip()[:500]
        self._on_done(ok, error)
        # One job object per preview *and* per prefetch would otherwise pile
        # up as children of the window for the life of a daemon that runs
        # for weeks. Queued, so it outlives the callback above.
        self.deleteLater()

    def cancel(self):
        """Stop listening and kill the worker. Safe to call twice."""
        if self._done and self._worker is None:
            return  # already torn down; the C++ side may be gone with it
        self._done = True
        for attr in ("_notifier", "_watchdog"):
            obj = getattr(self, attr, None)
            if obj is not None:
                obj.setEnabled(False) if isinstance(
                    obj, QSocketNotifier
                ) else obj.stop()
        if self._worker is not None:
            self._err = self._worker.err  # collected since it was spawned
            self._worker.kill()
            self._worker = None
        # Also covers a job cancelled from outside, which never reaches
        # _finish. deleteLater() twice is harmless.
        self.deleteLater()


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


class TitleBar(QWidget):
    """Quick Look style header: close button left, centered file name."""

    def __init__(self, window):
        super().__init__()
        self._window = window
        self._drag_from = None    # cursor position where a drag started
        self._drag_origin = None  # panel position at that moment
        self.setFixedHeight(40)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("closeBtn")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.clicked.connect(window.close)

        self.title = QLabel("")
        self.title.setObjectName("titleLabel")
        self.title.setAlignment(Qt.AlignCenter)

        self.open_btn = QPushButton("Open")
        self.open_btn.setObjectName("openBtn")
        self.open_btn.clicked.connect(window.open_externally)

        # Documents with a table of contents: opens the chapter sidebar.
        # Top left, next to the close button, where every reader puts it.
        self.toc_btn = QPushButton("☰")
        self.toc_btn.setObjectName("tocBtn")
        self.toc_btn.setFixedSize(24, 24)
        self.toc_btn.setCheckable(True)
        self.toc_btn.setToolTip("Contents")
        self.toc_btn.clicked.connect(window.toggle_toc)
        self.toc_btn.hide()

        # HTML only: flips between rendered preview and source view.
        self.mode_btn = QPushButton("Code")
        self.mode_btn.setObjectName("openBtn")
        self.mode_btn.clicked.connect(window.toggle_mode)
        self.mode_btn.hide()

        # A file opened from inside an archive: back to the listing.
        self.back_btn = QPushButton("‹")
        self.back_btn.setObjectName("tocBtn")
        self.back_btn.setFixedSize(24, 24)
        self.back_btn.setToolTip("Back (Backspace)")
        self.back_btn.clicked.connect(window.go_back)
        self.back_btn.hide()

        # Actions for whatever kind of file is showing.
        self.menu_btn = QPushButton("⋯")
        self.menu_btn.setObjectName("tocBtn")
        self.menu_btn.setFixedSize(28, 24)
        self.menu_btn.setToolTip("Options (Menu key)")
        self.menu_btn.clicked.connect(window.show_options_menu)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        # Quick Look puts the close button top left, next to the traffic
        # lights it borrows its colour from; a Plasma window decoration puts
        # it on the right. This is the one part of the theme that is layout
        # rather than paint, which is why it lives here and not in the
        # stylesheet.
        if window.theme["close_side"] == "left":
            order = (self.close_btn, self.back_btn, self.toc_btn, None,
                     self.mode_btn, self.open_btn, self.menu_btn)
        else:
            order = (self.back_btn, self.toc_btn, None, self.mode_btn,
                     self.open_btn, self.menu_btn, self.close_btn)
        for widget in order:
            if widget is None:
                lay.addWidget(self.title, 1)   # the stretch, wherever it falls
            else:
                lay.addWidget(widget)

    # The window is a full-screen overlay, so there is nothing for the
    # compositor to move: dragging the titlebar slides the panel inside it.
    # startSystemMove() would be a no-op here (and is ignored outright on
    # Wayland, which is what kept the panel off centre in the first place).
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_from = event.globalPosition().toPoint()
            self._drag_origin = self._window.panel.pos()
            # Accepted, not propagated: the press has to land here for the
            # move events of the drag to follow it.
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_from is not None:
            delta = event.globalPosition().toPoint() - self._drag_from
            self._window.move_panel(self._drag_origin + delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_from = None
        super().mouseReleaseEvent(event)


class QuickView(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Dialog
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("QuickView")

        # Resolved first: the titlebar's layout and every stylesheet below
        # read from it. QApplication.palette() is the running desktop's,
        # which is what "breeze" follows — so this has to happen after the
        # application exists, not at import time with the rest of SETTINGS.
        self.theme_name = SETTINGS["panel_theme"]
        self.theme = theme.load(self.theme_name, QApplication.palette())
        self.mime_db = QMimeDatabase()
        self.icon_provider = QFileIconProvider()
        self.current_path = None
        self.selection = []
        self.sel_index = 0
        self.anim_timer = None
        self.media = None
        self._mem_cache = OrderedDict()  # key -> (pixmap, dims, nbytes)
        self.pool = WorkerPool()
        self._render_job = None
        self._prefetch_job = None
        self._prefetch_queue = []  # (path, key, job) awaiting a warm render
        self._pdf_gen = None  # token invalidating in-flight page appends
        self._pdf_labels = []  # one placeholder per page of the open PDF
        self._pdf_overlays = []  # a MatchOverlay per page, for find results
        self._find_bar = None    # the Ctrl+F row, while a PDF is showing
        self._find_scroll = None  # the page column's QScrollArea
        self._find_path = None   # the document find is currently bound to
        self._find_op = None     # which search op that document needs
        self._find_hits = []     # [[page, x, y, w, h], ...] for the query
        self._find_of = None     # the query _find_hits belongs to
        self._find_loose = False  # hits came from the spaces-ignored pass
        self._find_at = -1       # index into _find_hits
        self._find_page_w = 0    # pixel width the hits were computed for
        self._page_scale = 1.0   # device pixel ratio the page images are for
        self._find_job = None
        self._text_readers = set()  # readers still on a pool thread
        self._html_rendered = True  # HTML mode: rendered page vs. source
        self._md_rendered = True    # Markdown mode: rendered pages vs. source
        self._office_text = False   # office mode: thumbnail vs. extracted text
        self._office_doc = None     # (path, payload) so the toggle is instant
        self._toc_entries = []   # chapters/bookmarks of the open document
        self._toc_sidebar = None  # the tree widget, while one is showing
        self._toc_body = None     # layout it lives in, for a late arrival
        self._toc_open = False    # sidebar shown? remembered across files
        self._toc_job = None      # the PDF outline fetch, while in flight
        self._page_scroll = None  # the page column, for scroll-to-page
        self._page_size = None    # panel size without the sidebar
        self._web_profile = None  # lazy; one hardened profile for all pages
        self.current_kind = None  # which viewer is showing (see classify)
        self._member_of = {}      # extracted temp path -> (archive, member)
        self._member_dir = None   # private tmpfs dir holding those copies
        self._member_job = None   # the extraction in flight, if any
        self._archive_tree = None  # the listing, while an archive shows
        self._archive_return = None  # (archive path, member) to go back to
        self._word_wrap = True    # text views: wrap long lines
        self._archive_files = []  # members in listing order, for ← →
        self._side_open = True    # rich views: inspector shown
        self._folder_mode = "Grid"  # folder view: Grid or List
        self._folder_back = None  # folder a preview was opened from
        self._folder_view = None  # the grid/list, while a folder shows
        self._folder_scan = None  # FolderScanner in flight
        self._thumb_job = None    # folder thumbnails in flight
        self._probe_job = None    # media tracks (ffprobe) in flight
        self._shell = None        # views.Shell of the current rich view
        self._lock_panel_size = False  # keep current panel size across navigation/mode switches
        self._json_mode = "Tree"  # JSON: Tree or Source
        self._csv_mode = "Table"  # delimited text: Table or Source
        self._toc_in_shell = False  # contents live in the shell's sidebar

        self.panel = QFrame(self)
        self.panel.setObjectName("panel")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(40)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 160))
        self.panel.setGraphicsEffect(shadow)

        # Room left around the panel for the drop shadow; the panel is
        # placed inside the overlay by _place_panel(), not by a layout.
        self._margins = (24, 24, 24, 32)  # left, top, right, bottom
        self._panel_size = QSize(520 + 48, 320 + 56 + 40)
        self._panel_pos = None  # None = centred; a point once dragged

        self.titlebar = TitleBar(self)
        self.content = QStackedLayout()
        self.content.setContentsMargins(0, 0, 0, 0)

        panel_lay = QVBoxLayout(self.panel)
        panel_lay.setContentsMargins(1, 0, 1, 1)
        panel_lay.setSpacing(0)
        panel_lay.addWidget(self.titlebar)
        panel_lay.addLayout(self.content, 1)

        # Fully opaque: every colour below is solid, including the ones that
        # used to be white-over-panel blends. WA_TranslucentBackground stays
        # on above — it is what lets the rounded corners and the drop shadow
        # composite against the desktop — but nothing shows through the panel
        # itself any more.
        self.setStyleSheet(PANEL_STYLE.substitute(self.theme))

        # Kept in a list because every one of them is a *single* key, and a
        # QShortcut outranks the key events of a focused child widget: with
        # the find field open, typing a space or a "q" would dismiss the
        # preview and the arrows would switch files. _set_nav_shortcuts()
        # turns them off for exactly as long as that field has focus.
        self._nav_shortcuts = [
            QShortcut(QKeySequence(keys), self, activated=fn)
            for keys, fn in (
                (Qt.Key_Space, lambda: self.dismiss("space")),
                (Qt.Key_Escape, lambda: self.dismiss("escape")),
                (Qt.Key_Q, lambda: self.dismiss("q")),
                (Qt.Key_Left, lambda: self.step_sibling(-1)),
                (Qt.Key_Right, lambda: self.step_sibling(+1)),
                (Qt.Key_Return, self.open_externally),
                (Qt.Key_Enter, self.open_externally),
                (Qt.Key_Backspace, self.go_back),
            )
        ]
        QShortcut(
            QKeySequence(Qt.CTRL | Qt.Key_F), self,
            activated=self.open_find,
        )
        QShortcut(
            QKeySequence(Qt.CTRL | Qt.Key_U), self,
            activated=self._toggle_source_if_any,
        )
        QShortcut(QKeySequence(Qt.Key_Menu), self,
                  activated=self.show_options_menu)

        QShortcut(
            QKeySequence(Qt.CTRL | Qt.Key_Q), self,
            activated=QApplication.instance().quit,
        )

    def dismiss(self, reason: str = "request"):
        """Hide the preview but keep the process resident for instant reuse."""
        if self.isVisible():
            log.debug("dismissed (%s)", reason)
        self._lock_panel_size = False
        self._folder_back = None
        self.clear_content()
        self._drop_members()
        self.hide()
        # The next preview starts centred again, whatever this one was
        # dragged to.
        self._panel_pos = None

    def closeEvent(self, event):
        event.ignore()
        self.dismiss("window closed")

    def event(self, event):
        # Handled here rather than in changeEvent() because changeEvent()
        # never sees it: QWidget.event() consumes ApplicationPaletteChange
        # itself and passes on only the widget-level PaletteChange, which
        # also arrives mid-__init__ and on every stylesheet re-polish.
        #
        # The daemon outlives any number of colour-scheme changes: there is
        # one QuickView for its whole lifetime, so a theme resolved once in
        # __init__ would keep the scheme that happened to be set at login.
        # Only breeze reads the palette, so only breeze has to be redone.
        if (event.type() == QEvent.ApplicationPaletteChange
                and getattr(self, "theme_name", None) == "breeze"):
            self.theme = theme.load("breeze", QApplication.palette())
            # The panel only. Content widgets carry stylesheets built when
            # the preview was made, and the sole way to recolour those is to
            # re-render, which would lose the scroll position, the PDF page,
            # the EPUB chapter. A preview lasts seconds and nobody reaches
            # System Settings past it — the next one is built from the new
            # palette anyway.
            self.setStyleSheet(PANEL_STYLE.substitute(self.theme))
        return super().event(event)

    # ---------------------------------------------------------------- helpers

    def screen_avail(self) -> QSize:
        screen = self.screen() or QGuiApplication.primaryScreen()
        return screen.availableGeometry().size()

    def page_scale(self) -> float:
        """Device pixels per logical pixel, for rendering page images.

        Pages were rendered at their logical width and then stretched by
        the compositor on a scaled screen — 1.25x or 1.5x on a 4K monitor
        — which is what made them blurry next to Okular. The window's own
        ratio is asked first: under Wayland fractional scaling only the
        window knows the exact 1.25; the screen reports it rounded up.
        """
        handle = self.windowHandle()
        ratio = handle.devicePixelRatio() if handle else 0.0
        if ratio <= 0:
            screen = self.screen() or QGuiApplication.primaryScreen()
            ratio = screen.devicePixelRatio() if screen else 1.0
        return round(min(max(ratio, 1.0), 4.0), 2)

    def set_panel_size(self, w: int, h: int):
        if self._lock_panel_size:
            return
        avail = self.screen_avail()
        w = min(max(w, 480), int(avail.width() * 0.85))
        h = min(max(h, 320), int(avail.height() * 0.85))
        # Sizes the panel, not the window: the window is a full-screen
        # overlay, so a preview that grows (a PDF swapping its "Loading…"
        # card for the page column) re-centres instead of drifting away
        # from wherever the compositor first put it.
        self._panel_size = QSize(w + 48, h + 56 + 40)
        self._place_panel()
        # Which caller sized the panel, and against which screen. A preview
        # that opens too small is either a fallback card sized 520x320 or a
        # screen this ran before the window had one.
        log.debug(
            "panel sized %dx%d (panel %dx%d at %d,%d in overlay %dx%d, "
            "screen %dx%d)",
            w, h, self.panel.width(), self.panel.height(),
            self.panel.x(), self.panel.y(), self.width(), self.height(),
            avail.width(), avail.height(),
        )

    def fit_overlay(self):
        """Cover the work area. Only the size lands on Wayland; that is
        enough, because the panel is centred against the screen below."""
        screen = self.screen() or QGuiApplication.primaryScreen()
        self.setGeometry(screen.availableGeometry())

    def _place_panel(self):
        """Lay the panel out inside the overlay: centred unless dragged."""
        left, top, right, bottom = self._margins
        pw = min(self._panel_size.width(), self.width()) - left - right
        ph = min(self._panel_size.height(), self.height()) - top - bottom
        self.panel.resize(max(pw, 1), max(ph, 1))
        if self._panel_pos is None:
            self.center_panel()
        else:
            self.move_panel(self._panel_pos)
        self._apply_mask()

    def _apply_mask(self):
        """Take input only where the panel is.

        The overlay spans the work area so the panel can be positioned
        exactly, but it must not *behave* like a window that size: without
        this mask every click meant for Dolphin lands on the preview
        instead. Masked, the rest of the overlay is not even there as far
        as clicks are concerned — they go to whatever is underneath, as
        they did when the window was panel-sized.
        """
        handle = self.windowHandle()
        if handle is None:
            return  # not created yet; _place_panel runs again after show()
        left, top, right, bottom = self._margins
        # QWindow.setMask(), not QWidget.setMask(): the widget one clips
        # painting as well as input, so shrinking it left the previous,
        # larger panel's pixels on screen with the new panel drawn inside
        # them — a window within a window. The window one is an input hint
        # and nothing more.
        handle.setMask(
            QRegion(
                # Grown by the margins so the drop shadow stays clickable
                # rather than being cut out of the input region.
                self.panel.geometry().adjusted(-left, -top, right, bottom)
            )
        )
        self.clearMask()  # undo any widget-level mask from an older build
        self.update()     # repaint the whole overlay, stale frame included

    def center_panel(self):
        """Centre the panel on the screen itself and forget any drag.

        Centred in global coordinates, not in the overlay: a compositor
        that puts the overlay somewhere other than the work-area origin
        then still leaves the panel dead centre on screen.
        """
        self._panel_pos = None
        screen = self.screen() or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry()
        target = QPoint(
            geo.x() + (geo.width() - self.panel.width()) // 2,
            geo.y() + (geo.height() - self.panel.height()) // 2,
        )
        self.panel.move(self._clamped(self.mapFromGlobal(target)))

    def move_panel(self, pos):
        """Move the panel within the overlay (a titlebar drag)."""
        self._panel_pos = self._clamped(pos)
        self.panel.move(self._panel_pos)

    def _clamped(self, pos) -> QPoint:
        """A panel position kept fully inside the overlay."""
        left, top, right, bottom = self._margins
        return QPoint(
            max(left, min(pos.x(), self.width() - self.panel.width() - right)),
            max(top, min(pos.y(), self.height() - self.panel.height() - bottom)),
        )

    def resizeEvent(self, event):
        # The overlay follows the screen (resolution change, another output).
        super().resizeEvent(event)
        self._place_panel()
        log.debug(
            "overlay %dx%d, panel %dx%d at %d,%d",
            self.width(), self.height(), self.panel.width(),
            self.panel.height(), self.panel.x(), self.panel.y(),
        )

    def _cancel_render(self):
        job = self._render_job
        self._render_job = None
        if job is not None:
            job.cancel()

    def clear_content(self):
        self._cancel_render()
        if self._thumb_job is not None:
            self._thumb_job.cancel()
            self._thumb_job = None
        if self._probe_job is not None:
            self._probe_job.cancel()
            self._probe_job = None
        if self._folder_scan is not None:
            self._folder_scan.cancelled = True
            self._folder_scan = None
        # A table of contents belongs to one document. Cleared here rather
        # than in _clear_widgets(), which also runs mid-render when the
        # page column replaces the loading card — and would throw away a
        # sidebar the worker has already delivered.
        self._toc_entries = []
        if self._toc_job is not None:
            self._toc_job.cancel()
            self._toc_job = None
        if self.media is not None:
            # Killing the worker is the whole teardown: the decoder, the
            # audio stream and the frame buffer all live in that process, so
            # no late signal can reach widgets we are about to destroy.
            self.media.stop()
            self.media.deleteLater()
            self.media = None
        if self.anim_timer is not None:
            self.anim_timer.stop()
            self.anim_timer.deleteLater()
            self.anim_timer = None
        self._clear_widgets()

    def _clear_widgets(self):
        # Widgets only — no process/player teardown. The PDF path swaps its
        # "Loading…" message for the page column while its helper is still
        # streaming, so it must not go through clear_content().
        self._pdf_gen = None
        self._pdf_labels = []  # they are about to be deleted with the view
        self._pdf_overlays = []
        # The sidebar is a child of the view being torn down; the entries
        # themselves belong to the file and are cleared by clear_content().
        self._toc_sidebar = None
        self._toc_body = None
        self._archive_tree = None
        self._folder_view = None
        self._code_view = None
        self._shell = None
        self._toc_in_shell = False
        self._media_controls = None
        self._page_scroll = None
        self._page_size = None
        # The find row is a child of the view being torn down, so drop every
        # reference to it rather than leaving Ctrl+F pointed at a dead widget.
        self._find_bar = None
        self._find_scroll = None
        self._find_path = None
        self._find_op = None
        self._find_hits = []
        self._find_of = None
        self._find_at = -1
        if self._find_job is not None:
            self._find_job.cancel()
            self._find_job = None
        self._set_nav_shortcuts(True)
        while self.content.count():
            w = self.content.takeAt(0).widget()
            if w is not None:
                w.deleteLater()

    def open_externally(self):
        view = self._folder_view
        if view is not None and view.isVisible():
            item = view.currentItem()
            if isinstance(view, QTreeWidget) and view.isRootDecorated() and (
                    item is not None and item.data(0, views.DIR_ROLE)):
                item.setExpanded(not item.isExpanded())
                return
            target = self._folder_item_path(item)
            if target:
                self._open_folder_child(target)
                return
        tree = self._archive_tree
        if tree is not None and tree.isVisible():
            item = tree.currentItem()
            if item is not None and item.data(0, Qt.UserRole):
                self._open_member(item)
                return
            if item is not None and item.childCount():
                item.setExpanded(not item.isExpanded())
                return
        if self.current_path:
            self._keep_member(self.current_path)
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.current_path))
            self.dismiss("opened externally")

    def step_sibling(self, delta: int):
        if self._step_member(delta):
            return
        # In a folder's grid, ← → move through the icons like Dolphin does.
        view = self._folder_view
        if isinstance(view, QListWidget) and view.isVisible() and view.count():
            row = min(max(view.currentRow() + delta, 0), view.count() - 1)
            view.setCurrentRow(row)
            return
        # With a multi-file selection, ← → page through it (like Quick Look
        # on several selected files); otherwise walk the folder's siblings.
        if len(self.selection) > 1:
            self._lock_panel_size = False
            self.sel_index = (self.sel_index + delta) % len(self.selection)
            self.show_file(self.selection[self.sel_index])
            return
        if not self.current_path:
            return
        folder = os.path.dirname(self.current_path) or "."
        try:
            names = sorted(
                (n for n in os.listdir(folder) if not n.startswith(".")),
                key=str.lower,
            )
        except OSError:
            return
        if not names:
            return
        cur = os.path.basename(self.current_path)
        idx = names.index(cur) if cur in names else 0
        nxt = names[(idx + delta) % len(names)]
        self.show_files([os.path.join(folder, nxt)])

    # ---------------------------------------------------------------- preview

    def set_title(self, text: str):
        if len(self.selection) > 1:
            text = f"{text}  ·  {self.sel_index + 1}/{len(self.selection)}"
        self.titlebar.title.setText(text)

    def show_files(self, paths, index: int = 0):
        self._lock_panel_size = False
        self._folder_back = None
        self.selection = [os.path.abspath(p) for p in paths]
        self.sel_index = max(0, min(index, len(self.selection) - 1))
        self.show_file(self.selection[self.sel_index])

    def show_file(self, path: str):
        path = os.path.abspath(path)
        self.current_path = path
        self.clear_content()
        log.info("preview: %s", path)

        name = os.path.basename(path) or path
        self.set_title(name)
        self.titlebar.mode_btn.setVisible(False)  # show_html() re-enables
        self.titlebar.toc_btn.setVisible(False)   # _set_toc() re-enables

        # A member pulled out of an archive keeps its way back; anything
        # else ends that trip and drops the extracted copy.
        member = self._member_of.get(path)
        if member is None:
            self._drop_members()
        else:
            self.set_title(f"{os.path.basename(member[0])}  ›  {name}")
        # Opened from a folder view: back returns there for as long as the
        # preview stays among that folder's children (← → included).
        if self._folder_back and os.path.dirname(path) != self._folder_back:
            self._folder_back = None
        self.titlebar.back_btn.setVisible(
            member is not None or self._folder_back is not None)

        kind, mime = self.classify(path)
        self.current_kind = kind
        # This routing is the sandbox enforcement point. Every branch below
        # hands the file to a jailed worker (show_image, show_pdf,
        # show_anim, show_media) or reads plain bytes (text/fallback). The
        # one exception is HTML, which QtWebEngine parses in its own
        # Chromium renderer sandbox rather than in our jail;
        # QUICKVIEW_STRICT_SANDBOX=1 drops it to the source view (see
        # classify) for anyone who would rather not rely on that.
        if kind == "missing":
            self.show_message(f"File not found:\n{path}")
        elif kind == "folder":
            self.show_folder(path)
        elif kind == "anim":
            self.show_anim(path)
        elif kind == "image":
            self.show_image(path)
        elif kind == "pdf":
            self.show_pdf(path)
        elif kind == "html":
            self.show_html(path)
        elif kind in ("video", "audio"):
            self.show_media(path, video=kind == "video")
        elif kind == "epub":
            self.show_epub(path)
        elif kind == "archive":
            self.show_archive(path, mime)
        elif kind == "sheets":
            self.show_sheets(path, mime)
        elif kind == "office":
            self.show_office(path, mime)
        elif kind == "markdown":
            self.show_markdown(path)
        elif kind == "json":
            self.show_json(path)
        elif kind == "csv":
            self.show_csv(path)
        elif kind == "text":
            self.show_text(path)
        else:
            self.show_fallback(path, mime)

        # Transparent overlay the size of the work area, with the panel
        # centred inside it: the one way to put a preview at a chosen spot
        # under Wayland, which ignores move() outright. Deliberately *not*
        # fullscreen — KWin lowers an inactive fullscreen window below the
        # focused one, so a preview raised without an activation token
        # (from the daemon, not a click) would vanish behind other windows.
        self.fit_overlay()
        self.show()
        self.raise_()
        self.activateWindow()

    def classify(self, path: str) -> tuple:
        """(kind, mime) for a path: which viewer it goes to.

        One place for the routing, so the options menu offers the actions
        of the view that is actually showing.
        """
        if not os.path.exists(path):
            return "missing", ""
        if os.path.isdir(path):
            return "folder", "inode/directory"
        mime = self.mime_db.mimeTypeForFile(path).name()
        ext = os.path.splitext(path)[1].lower()
        allow_webengine = os.environ.get("QUICKVIEW_STRICT_SANDBOX") != "1"
        if mime in ANIM_MIMES:
            return "anim", mime
        if mime.startswith("image/") or ext in LAYERED_EXTENSIONS:
            return "image", mime
        if mime == "application/pdf" or (
            ext in AI_EXTENSIONS and self.is_pdf(path)
        ):
            return "pdf", mime
        if mime == "text/html" or ext in (".html", ".htm"):
            return ("html" if allow_webengine else "text"), mime
        if mime.startswith("video/"):
            return "video", mime
        if mime.startswith("audio/"):
            return "audio", mime
        if mime in EPUB_MIMES or ext in EPUB_EXTENSIONS:
            return "epub", mime
        if mime in ARCHIVE_MIMES or ext in ARCHIVE_EXTENSIONS:
            return "archive", mime
        if mime in SPREADSHEET_MIMES or ext in SPREADSHEET_EXTENSIONS or (
            mime in LEGACY_SPREADSHEET_MIMES and self.office_suite_in_use()
        ):
            return "sheets", mime
        if mime in OFFICE_MIMES or (
            mime in SUITE_ONLY_MIMES and self.office_suite_in_use()
        ):
            return "office", mime
        if mime in MARKDOWN_MIMES or ext in MARKDOWN_EXTENSIONS:
            return "markdown", mime
        if ext in JSON_EXTENSIONS or mime == "application/json" or (
                mime.endswith("+json") and ext not in (".jsonc", ".json5")):
            return "json", mime
        if ext in DELIMITED_EXTENSIONS or mime in DELIMITED_MIMES:
            return "csv", mime
        if mime.startswith("text/") or ext in TEXT_EXTENSIONS:
            return "text", mime
        return "other", mime

    def is_pdf(self, path: str) -> bool:
        """Does this file start with %PDF?

        Illustrator has written PDF-compatible .ai files by default since
        version 9 — the artwork is in there as PDF pages, which the existing
        page view renders for free. Older, PostScript-only .ai files are not,
        and get the metadata card as before. Reading four bytes is a sniff
        rather than a parse, so it does not put a decoder back in the daemon;
        QPdfDocument still runs in the jail like every other one.
        """
        try:
            with open(path, "rb") as fh:
                return fh.read(4) == b"%PDF"
        except OSError:
            return False

    def show_message(self, text: str):
        label = QLabel(text)
        label.setAlignment(Qt.AlignCenter)
        label.setWordWrap(True)
        self.content.addWidget(label)
        self.set_panel_size(520, 320)

    def image_fit_box(self) -> tuple:
        avail = self.screen_avail()
        return int(avail.width() * 0.85) - 48, int(avail.height() * 0.85) - 96

    def show_image(self, path: str):
        max_w, max_h = self.image_fit_box()
        try:
            st = os.stat(path)
        except OSError as exc:
            self.show_message(str(exc))
            return
        key = cache_key(path, st, max_w, max_h)

        hit = self._mem_cache.get(key)
        if hit is not None:
            self._mem_cache.move_to_end(key)
            log.debug("memory cache hit: %s", path)
            pix, dims, _nbytes = hit
            self._display_image(path, pix, dims)
            return

        png = cache_read(key)
        if png is not None:
            img = QImage.fromData(png)
            if not img.isNull():
                log.debug("disk cache hit: %s", path)
                self._show_decoded(path, key, img)
                return
            # A bad entry would otherwise be served on every view until the
            # source file's mtime changes — drop it and fall through to a
            # fresh render.
            log.warning("dropping corrupt cache entry for %s", path)
            cache_remove(key)

        # Decode asynchronously in the jail: a slow or hostile file must not
        # freeze the event loop — keys, the close button and the daemon socket
        # stay live while the worker works.
        self.show_message("Loading preview…")
        # Frame 0 is raw pixels to show, frame 1 the encoded copy to cache
        # — see the worker's module docstring.
        got = {"frames": [], "job": None, "shown": False}

        def on_frame(data: bytes):
            got["frames"].append(data)
            if len(got["frames"]) != 1:
                return  # frame 2 is the cache copy; on_done deals with it
            job = got["job"]
            if job is None or self._render_job is not job:
                return  # superseded
            if path != self.current_path:
                return  # the user moved on while we rendered
            # Painted here rather than in on_done: the pixels are complete
            # the moment they land, and waiting for the worker's cache copy
            # would put that encode back in front of the user.
            img = image_from_raw(data, job.header)
            if img.isNull():
                return  # on_done reports it
            got["shown"] = True
            log.debug("rendered: %s", path)
            # Hand the job off before displaying. _show_decoded clears the
            # panel, clear_content() calls _cancel_render(), and that would
            # kill the worker halfway through the encode this still needs
            # for the cache. Nothing cancels it now; it is parented to the
            # window, finishes in tens of ms and tears itself down.
            self._render_job = None
            self._show_decoded(path, key, img, job.header.get("orig"))

        def on_done(ok: bool, error: str):
            frames = got["frames"]
            if got["shown"]:
                # Not gated on the job still being current: the cache is
                # keyed by path and size, so a frame that lands after the
                # user has moved on is still the right answer for this file.
                # Persisted only once the full stream arrives — a truncated
                # blob behind a valid magic must not become a sticky cache
                # entry. A worker that died after the pixels but before the
                # encode leaves the image on screen and nothing cached.
                if ok and len(frames) > 1 and is_cache_blob(frames[1]):
                    cache_write(key, frames[1])
                else:
                    # The image is on screen either way; say so, or a cache
                    # that silently never fills looks like a fast renderer.
                    log.warning(
                        "not cached: %s (ok=%s frames=%d error=%s)",
                        path, ok, len(frames), error[:200],
                    )
                return
            if self._render_job is not got["job"] or path != self.current_path:
                return  # superseded, or the user moved on while we rendered
            self._render_job = None
            log.warning("render failed: %s (%s)", path, error[:500])
            self.clear_content()
            self.show_fallback(
                path, self.mime_db.mimeTypeForFile(path).name()
            )

        got["job"] = self._render_job = SandboxJob(
            self.pool, path,
            {"op": "image", "max_w": max_w, "max_h": max_h},
            on_frame, on_done, self,
        )

    def _show_decoded(self, path: str, key: str, img: QImage, dims: str = ""):
        """Display a successfully decoded preview and remember its pixmap.

        `dims` comes from the worker's header on a fresh render; the disk
        cache-hit path passes nothing and falls back to the text chunk in
        the cached image.
        """
        dims = dims or img.text("QuickView:OrigSize") or (
            f"{img.width()}×{img.height()}"
        )
        pix = QPixmap.fromImage(img)
        nbytes = pix.width() * pix.height() * max(pix.depth(), 1) // 8
        self._mem_cache.pop(key, None)
        self._mem_cache[key] = (pix, dims, nbytes)
        # The byte total is recomputed from the stored entries rather than
        # tracked in a separate counter: the cache holds a few dozen entries
        # at most, and derived state can't drift in a process that never
        # exits.
        while (
            sum(nb for *_, nb in self._mem_cache.values()) > MEM_CACHE_BYTES
            and len(self._mem_cache) > 1
        ):
            self._mem_cache.popitem(last=False)
        self._display_image(path, pix, dims)

    def _display_image(self, path: str, pix: QPixmap, dims: str):
        self.clear_content()
        shell = views.Shell(self.theme, self._file_icon(path), side=True,
                            side_open=self._side_open)
        shell.side_toggled.connect(lambda on: setattr(self, "_side_open", on))
        self._shell = shell
        canvas = views.ImageCanvas(pix)
        shell.set_body(canvas)
        self.content.addWidget(shell)

        try:
            st = os.stat(path)
            size_str = views.human_size(st.st_size)
        except OSError:
            st, size_str = None, None
        ext = os.path.splitext(path)[1].lstrip(".").upper() or "Image"
        shell.bar.set_stats([
            ("Dimensions", dims),
            ("Format", ext),
            ("Size", size_str),
        ])
        self._populate_image_inspector(path, shell, {}, dims, st)
        if not self._lock_panel_size:
            side_w = views.SIDE_WIDTH if self._side_open else 0
            self.set_panel_size(
                max(pix.width() + 48 + side_w, 720),
                max(pix.height() + 90, 500),
            )
        self.set_title(f"{os.path.basename(path)}  —  {dims}")
        if self.current_kind == "image":
            self._probe_image_meta(path, shell, dims, st)
        self._prefetch_neighbors()

    def _populate_image_inspector(self, path: str, shell, meta: dict,
                                  dims: str, st):
        import math
        insp = shell.inspector
        insp.clear()
        w, h = meta.get("width"), meta.get("height")
        if not (w and h) and "×" in dims:
            parts = dims.split("×")
            try:
                w, h = int(parts[0].strip()), int(parts[1].strip())
            except ValueError:
                w = h = None
        fmt = meta.get("format") or os.path.splitext(path)[1].lstrip(".").upper() or "Image"
        mp = f"{w * h / 1_000_000:.1f} MP" if w and h else None
        shell.bar.set_stats([
            ("Dimensions", f"{w} × {h}" if w and h else dims),
            ("Format", fmt),
            ("Megapixels", mp),
            ("Colour", meta.get("mode")),
            ("Size", views.human_size(st.st_size) if st else None),
        ])
        insp.section("Image")
        insp.kv("Dimensions", f"{w} × {h}" if w and h else dims)
        if w and h:
            g = math.gcd(w, h)
            rw, rh = w // g, h // g
            ratio = f"{rw}:{rh}" if rw <= 32 and rh <= 32 else f"{w / h:.2f}:1"
            insp.kv("Aspect ratio", ratio)
            insp.kv("Megapixels", mp)
        insp.kv("Format", fmt)
        if meta.get("mode"):
            insp.kv("Colour mode", meta["mode"])
        if "alpha" in meta:
            insp.kv("Alpha", "Yes" if meta["alpha"] else "No")
        if meta.get("frames"):
            insp.kv("Frames", f"{meta['frames']:,}")
        if meta.get("dpi"):
            insp.kv("Resolution", f"{meta['dpi']} DPI")
        if meta.get("icc"):
            insp.kv("Colour profile", meta["icc"])

        cam_fields = (
            ("camera", "Camera"), ("lens", "Lens"), ("taken", "Taken"),
            ("exposure", "Exposure"), ("aperture", "Aperture"),
            ("iso", "ISO"), ("focal", "Focal length"), ("gps", "Location"),
        )
        if any(meta.get(k) for k, _ in cam_fields):
            insp.section("Camera")
            for k, label in cam_fields:
                if meta.get(k):
                    insp.kv(label, meta[k])

        insp.section("File")
        if st is not None:
            insp.kv("Size", views.human_size(st.st_size))
            insp.kv("Modified", friendly_time(st.st_mtime))
        for k, label in (("software", "Software"), ("artist", "Artist"),
                         ("copyright", "Copyright")):
            if meta.get(k):
                insp.kv(label, meta[k])
        insp.section("Path")
        insp.field(path, self._flash_title)

    def _probe_image_meta(self, path: str, shell, dims: str, st):
        state = {"job": None}

        def on_frame(payload: bytes):
            if self._probe_job is not state["job"] or path != self.current_path:
                return
            try:
                meta = json.loads(payload)
            except ValueError:
                return
            if isinstance(meta, dict):
                self._populate_image_inspector(path, shell, meta, dims, st)

        def on_done(_ok: bool, _error: str):
            if self._probe_job is state["job"]:
                self._probe_job = None

        state["job"] = self._probe_job = SandboxJob(
            self.pool, path, {"op": "imgmeta", "name": os.path.basename(path)},
            on_frame, on_done, self,
        )

    # ------------------------------------------------------------- prefetch
    # Warm the disk cache for the files ← → would show next, so paging
    # through a folder of photos never waits on a cold decode. Same sandboxed
    # helper, same cache key — show_image() then hits the disk tier.

    def _neighbor_paths(self) -> list:
        if len(self.selection) > 1:
            n = len(self.selection)
            return [
                self.selection[(self.sel_index + d) % n] for d in (1, -1)
            ]
        if not self.current_path:
            return []
        folder = os.path.dirname(self.current_path) or "."
        try:
            names = sorted(
                (n for n in os.listdir(folder) if not n.startswith(".")),
                key=str.lower,
            )
        except OSError:
            return []
        cur = os.path.basename(self.current_path)
        if cur not in names:
            return []
        idx = names.index(cur)
        return [
            os.path.join(folder, names[(idx + d) % len(names)])
            for d in (1, -1)
        ]

    def _prefetch_neighbors(self):
        max_w, max_h = self.image_fit_box()
        queue = []
        for p in self._neighbor_paths():
            if p == self.current_path:
                continue
            mime = self.mime_db.mimeTypeForFile(p).name()
            # Only what show_image() would render: animations take the
            # show_anim() path (whose frames this key is never read for)
            # and everything else has no cache tier to warm.
            if mime in ANIM_MIMES or not (
                mime.startswith("image/")
                or os.path.splitext(p)[1].lower() in LAYERED_EXTENSIONS
            ):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            key = cache_key(p, st, max_w, max_h)
            if key in self._mem_cache or os.path.exists(
                os.path.join(CACHE_DIR, key)
            ):
                continue
            queue.append((p, key, max_w, max_h))
        self._prefetch_queue = queue
        self._start_next_prefetch()

    def _start_next_prefetch(self):
        # One worker at a time, so speculative work never competes with a
        # render the user is actually waiting on for a whole core.
        if self._prefetch_job is not None or not self._prefetch_queue:
            return
        path, key, max_w, max_h = self._prefetch_queue.pop(0)
        got = {"blob": None}

        def on_frame(data: bytes):
            # Only the encoded frame belongs in the cache. "raw": False
            # below means that is the one frame we get, but check rather
            # than trust the frame order — this consumer never displays.
            if is_cache_blob(data):
                got["blob"] = data

        def on_done(ok: bool, _error: str):
            self._prefetch_job = None
            blob = got["blob"]
            if ok and blob:
                log.debug("prefetched: %s", path)
                cache_write(key, blob)
            self._start_next_prefetch()

        self._prefetch_job = SandboxJob(
            self.pool, path,
            # No raw frame: prefetch fills the disk cache and shows nothing,
            # so the pixels would be several megabytes copied to be dropped.
            {"op": "image", "max_w": max_w, "max_h": max_h, "raw": False},
            on_frame, on_done, self,
        )

    # ------------------------------------------------------- animation
    # QMovie decodes an untrusted GIF frame by frame for as long as the
    # window is open, so it never ran in the daemon safely. Instead the
    # jailed worker decodes every frame up front and streams them here as
    # PNGs; playback is then a timer cycling pixmaps the daemon already
    # holds — no animation parser in this process at all.

    def show_anim(self, path: str):
        max_w, max_h = self.image_fit_box()
        self.show_message("Loading preview…")
        state = {"frames": [], "bytes": 0, "job": None}

        def on_frame(payload: bytes):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            if len(payload) < 4:  # the worker is untrusted: no short reads
                return
            delay = struct.unpack(">I", payload[:4])[0]
            img = QImage.fromData(payload[4:])
            if img.isNull():
                return
            pix = QPixmap.fromImage(img)
            state["bytes"] += pix.width() * pix.height() * 4
            state["frames"].append((pix, delay))
            if len(state["frames"]) == 1:
                self._begin_anim(path, state)
            if (
                len(state["frames"]) >= ANIM_MAX_FRAMES
                or state["bytes"] >= ANIM_MAX_PIXMAP_BYTES
            ):
                # Enough: play what we have rather than let a worker that
                # streams for ever fill the daemon's heap.
                log.debug(
                    "animation capped at %d frames: %s",
                    len(state["frames"]), path,
                )
                self._cancel_render()

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            self._render_job = None
            if state["frames"]:
                return  # partial decodes still animate what arrived
            log.warning("animation decode failed: %s (%s)", path, error[:500])
            # Not an animation we can decode — a still frame is still useful.
            self.clear_content()
            self.show_image(path)

        state["job"] = self._render_job = SandboxJob(
            self.pool, path, {"op": "anim", "max_w": max_w, "max_h": max_h},
            on_frame, on_done, self,
        )

    def _begin_anim(self, path: str, state: dict):
        """Show frame 0 and start the cycle; later frames join as they land."""
        label = QLabel()
        label.setAlignment(Qt.AlignCenter)
        pix, _delay = state["frames"][0]
        label.setPixmap(pix)
        self._clear_widgets()
        self.content.addWidget(label)
        self.set_panel_size(pix.width() + 24, pix.height() + 24)

        idx = {"i": 0}
        timer = QTimer(self)
        timer.setSingleShot(True)
        self.anim_timer = timer

        def tick():
            frames = state["frames"]
            if not frames or self.current_path != path:
                return
            idx["i"] = (idx["i"] + 1) % len(frames)
            pix, delay = frames[idx["i"]]
            label.setPixmap(pix)
            timer.start(delay)

        timer.timeout.connect(tick)
        timer.start(state["frames"][0][1])

    # -------------------------------------------------------------- pdf
    # PDFs render out of process like still images: render_pdf.py streams
    # page PNGs from inside the bubblewrap jail and the daemon shows page 1
    # the moment it arrives. Pages land in the disk cache individually, so
    # a repeat view never touches the PDF parser at all.

    def show_pdf(self, path: str):
        avail = self.screen_avail()
        page_w = max(int(avail.width() * 0.55) - 44, 400)
        self._page_scale = scale = self.page_scale()
        try:
            st = os.stat(path)
        except OSError as exc:
            self.show_message(str(exc))
            return

        def page_key(i: int) -> str:
            return cache_key(path, st, page_w, 0, f"pdf{i}@{scale:g}")

        # The bookmarks, for the sidebar. Cached like a page is, because
        # the alternative is a second worker on every open of every PDF —
        # and most of the cost of one is the spawn, not the parse.
        toc_key = cache_key(path, st, page_w, 0, "toc2")
        cached_toc = cache_read(toc_key)
        if cached_toc is not None:
            try:
                self._toc_entries = json.loads(cached_toc)
            except ValueError:
                cache_remove(toc_key)
                cached_toc = None
        if cached_toc is None:
            self._fetch_outline(path, toc_key, page_w)

        png0 = cache_read(page_key(0))
        img0 = QImage.fromData(png0) if png0 is not None else QImage()
        total = 0
        if not img0.isNull():
            try:
                total = int(img0.text("QuickView:PageCount"))
            except ValueError:
                pass
        if total > 0:
            log.debug("disk cache hit (pdf): %s", path)
            self._pdf_show_cached(path, page_key, page_w, total, img0)
        else:
            if png0 is not None:
                cache_remove(page_key(0))
            self._pdf_render(path, page_key, page_w)

    def _pdf_begin_view(self, path: str, total: int, sizes: list,
                        op: str = "pdf", page_w: int = 0, meta: str = ""):
        """Swap in the page column, at its full height from the start.

        Every page gets a placeholder of its real size before any pixels
        arrive, so the scrollable range is final on the first paint. Adding
        pages as they decoded meant the range grew for a second or two, and
        a reader who scrolled in that window was clamped to a two-page
        document and left near the top of a thirty-page one — which looks
        exactly like the view scrolling itself back up.
        """
        self._clear_widgets()
        col = QWidget()
        lay = QVBoxLayout(col)
        lay.setContentsMargins(14, 14, 14, 14)
        # Markdown arrives as tiles of one continuous strip, not sheets:
        # any gap between them would cut lines of text in half visibly.
        lay.setSpacing(0 if op == "markdown" else 12)
        self._pdf_labels = []
        self._pdf_overlays = []
        # Sizes come from the page images, which are in device pixels; the
        # column is laid out in logical ones.
        ratio = self._page_scale
        for w, h in sizes:
            w, h = round(w / ratio), round(h / ratio)
            label = QLabel()
            label.setFixedSize(w, h)
            # An unfilled page, before its render arrives.
            label.setStyleSheet(f"background: {self.theme['surface_alt']};")
            lay.addWidget(label, 0, Qt.AlignHCenter)
            self._pdf_labels.append(label)
            overlay = MatchOverlay(label)
            overlay.setGeometry(0, 0, w, h)
            self._pdf_overlays.append(overlay)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(f"background: {self.theme['bg']};")
        scroll.setWidget(col)
        # Wrapper so the find row can sit above the pages and scroll with
        # neither of them, and the contents sidebar beside both.
        holder = QWidget()
        hlay = QVBoxLayout(holder)
        hlay.setContentsMargins(0, 0, 0, 0)
        hlay.setSpacing(0)
        find_bar = self._build_find_bar()
        hlay.addWidget(find_bar)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(scroll, 1)
        hlay.addLayout(body, 1)
        if op == "markdown":
            self._markdown_shell(path, holder, meta, page_w)
        else:
            self.content.addWidget(holder)
        self._page_scroll = scroll
        self._toc_body = body
        # Find works for documents whose text the jail can locate on a
        # page: a PDF through its text layer, a book through the layout it
        # was rendered from. Office documents share this view but have
        # neither, so for them the row stays hidden.
        self._find_op = {"pdf": "pdfsearch", "epub": "epubsearch"}.get(op)
        if self._find_op:
            self._find_bar = find_bar
            self._find_scroll = scroll
            self._find_path = path
            self._find_page_w = page_w
        else:
            find_bar.hide()
        avail = self.screen_avail()
        self._page_size = None if op == "markdown" else (
            int(avail.width() * 0.55), int(avail.height() * 0.85)
        )
        # Built after the panel has a size so the tree is laid out once.
        self._refresh_toc()
        self.titlebar.toc_btn.setVisible(
            bool(self._toc_entries) and not self._toc_in_shell)
        self.titlebar.toc_btn.setChecked(
            self._toc_open and bool(self._toc_entries)
        )
        self._size_page_view()
        if op == "markdown":
            # Tiles of one scroll: a page count would describe nothing.
            title = os.path.basename(path)
            if total > PDF_MAX_PAGES:
                title += "  —  truncated"
            self.set_title(title)
            return lay
        pages = f"{total} pages"
        if total > PDF_MAX_PAGES:
            pages += f" (showing first {PDF_MAX_PAGES})"
        self.set_title(f"{os.path.basename(path)}  —  {pages}")
        return lay

    # ------------------------------------------------------------ markdown
    # Two views of the same file, on the titlebar button: rendered pages by
    # default, the highlighted source behind "Code". The render goes through
    # the page pipeline — Qt's Markdown parser runs in the jail and the
    # daemon receives page images, exactly as it does for a PDF.

    def show_markdown(self, path: str):
        btn = self.titlebar.mode_btn
        btn.setVisible(True)
        if not self._md_rendered:
            btn.setVisible(False)  # the stats bar has the switch
            self.show_text(path, ("Formatted", "Source"), "Source",
                           lambda m: m == "Formatted" and self.toggle_mode())
            return
        btn.setVisible(False)  # the stats bar has the switch

        if os.environ.get("QUICKVIEW_STRICT_SANDBOX") != "1":
            self._show_markdown_html(path)
            return

        avail = self.screen_avail()
        # A readable measure rather than a fraction of the screen: the page
        # sits beside the contents sidebar, in a panel that fits both.
        page_w = min(max(int(avail.width() * 0.42), 560), 900,
                     int(avail.width() * 0.92) - views.SIDE_WIDTH - 50)
        page_w = max(page_w, 320)
        self._page_scale = scale = self.page_scale()
        try:
            st = os.stat(path)
        except OSError as exc:
            self.show_message(str(exc))
            return

        # "mdc": continuous tiles with highlighted fences. The paged renders
        # cached under the old "md-" keys are a different layout entirely.
        look = f"{BOOK_THEME}-{CODE_STYLE}"

        def page_key(i: int) -> str:
            return cache_key(path, st, page_w, 0, f"mdc-{look}{i}@{scale:g}")

        toc_key = cache_key(path, st, page_w, 0, f"mdctoc-{look}")
        cached_toc = cache_read(toc_key)
        if cached_toc is not None:
            try:
                self._toc_entries = json.loads(cached_toc)
            except ValueError:
                cache_remove(toc_key)
                cached_toc = None

        png0 = cache_read(page_key(0))
        img0 = QImage.fromData(png0) if png0 is not None else QImage()
        total = 0
        if not img0.isNull():
            try:
                total = int(img0.text("QuickView:PageCount"))
            except ValueError:
                pass
        extra = {"name": os.path.basename(path), "theme": BOOK_THEME,
                 "style": CODE_STYLE}
        # Pages and headings are produced together, so a cache holding one
        # without the other is half a preview: re-render instead. The
        # contents entry is written even when a document has no headings at
        # all, so "no entry" means unknown rather than none.
        if total > 0 and cached_toc is not None:
            log.debug("disk cache hit (markdown): %s", path)
            self._pdf_show_cached(
                path, page_key, page_w, total, img0, op="markdown", extra=extra
            )
            return
        if png0 is not None:
            cache_remove(page_key(0))
        self._pdf_render(
            path, page_key, page_w, op="markdown", extra=extra, toc_key=toc_key
        )

    # ---------------------------------------------------------------- json
    # The jail parses (renderers.json_tree) and sends back a bounded tree
    # with its counts; this only lays it out. Source is the code view.

    def _code_colours(self) -> dict:
        """String/number/keyword/key colours from the configured style."""
        cached = getattr(self, "_code_colours_cache", None)
        if cached is not None:
            return cached
        colours = {"string": "#e6a26b", "number": "#e8c66b",
                   "boolean": "#c792ea", "null": "#c792ea",
                   "key": self.theme["text_bright"]}
        try:
            from pygments.styles import get_style_by_name
            from pygments.token import Keyword, Name, Number, String

            style = get_style_by_name(CODE_STYLE)
            for name, token in (("string", String), ("number", Number),
                                ("boolean", Keyword.Constant),
                                ("null", Keyword.Constant)):
                colour = style.style_for_token(token).get("color")
                if colour:
                    colours[name] = "#" + colour
            tag = style.style_for_token(Name.Tag).get("color")
            if tag:
                colours["key"] = "#" + tag
        except Exception:
            pass
        self._code_colours_cache = colours
        return colours

    def show_json(self, path: str):
        if self._json_mode == "Source":
            self.show_text(path, ("Tree", "Source"), "Source",
                           lambda m: self._set_json_mode(path, m))
            return
        self.show_message("Loading preview…")
        self._size_for_text()
        state = {"job": None, "shown": False}

        def on_frame(payload: bytes):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            try:
                doc = json.loads(payload)
            except ValueError:
                return
            if not isinstance(doc, dict):
                return
            state["shown"] = True
            if not doc.get("valid"):
                where = ""
                if doc.get("line"):
                    where = f" at line {doc['line']}, column {doc.get('column')}"
                self._pending_banner = (
                    path, f"Not valid JSON{where}: {doc.get('error', '')}",
                    "showing the source")
                self._clear_widgets()
                self.show_text(path, ("Tree", "Source"), "Source",
                               lambda m: self._set_json_mode(path, m))
                return
            self._clear_widgets()
            self._show_json_tree(path, doc)

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            self._render_job = None
            if not state["shown"]:
                log.debug("json tree unavailable (%s): %s", error[:200], path)
                self._clear_widgets()
                self._pending_banner = (path, "This file is too large or "
                                        "unusual for the tree view.", "")
                self.show_text(path, ("Tree", "Source"), "Source",
                               lambda m: self._set_json_mode(path, m))

        state["job"] = self._render_job = SandboxJob(
            self.pool, path, {"op": "json"}, on_frame, on_done, self,
        )

    def _set_json_mode(self, path: str, mode: str):
        if mode != self._json_mode and path == self.current_path:
            self._json_mode = mode
            self._lock_panel_size = True
            self.show_file(path)

    JSON_TYPE_LABEL = {"object": "Object", "array": "Array", "string": "String",
                       "number": "Number", "boolean": "Boolean", "null": "Null"}

    def _show_json_tree(self, path: str, doc: dict):
        colours = self._code_colours()
        shell = self._make_shell(self._file_icon(path), ("Tree", "Source"),
                                 "Tree")
        shell.mode_changed.connect(lambda m: self._set_json_mode(path, m))
        try:
            size = views.human_size(os.path.getsize(path))
        except OSError:
            size = None
        root = doc.get("tree")
        top = doc.get("top", 0)
        shell.bar.set_stats([
            ("Nodes", f"{doc.get('nodes', 0):,}"),
            ("Depth", doc.get("depth")),
            ("Top-level " + ("keys" if root and root[0] == "object" else "items"),
             f"{top:,}"),
            ("Valid", "✓ Yes", self.theme["ok"]),
            ("Size", size),
        ])
        if doc.get("truncated"):
            shell.banner.show_message(
                f"Only the first {JSON_TREE_MAX_NODES:,} nodes are in the "
                "tree. Source shows the whole file.", "info")

        tree = QTreeWidget()
        tree.setColumnCount(3)
        tree.setHeaderHidden(True)
        tree.setFrameShape(QFrame.NoFrame)
        tree.setUniformRowHeights(True)
        tree.setAnimated(False)
        tree.setIndentation(18)
        header = tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSizeF(max(tree.font().pointSizeF() - 0.5, 8))
        bold = QFont(mono)
        bold.setBold(True)
        faint = QColor(self.theme["text_faint"])
        key_colour = QColor(colours["key"])

        def scalar_text(t, value):
            if t == "string":
                return json.dumps(value, ensure_ascii=False)
            if t == "null":
                return "null"
            if t == "boolean":
                return "true" if value else "false"
            return str(value)

        def add(parent, node, path_parts, level):
            t, key, value, count, children = (node + [None] * 5)[:5]
            if t not in self.JSON_TYPE_LABEL:
                return None
            label = "root" if key is None else (
                f"{key}" if isinstance(key, int) else str(key))
            item = QTreeWidgetItem(parent)
            item.setText(0, f"{label}:" if key is not None else label)
            item.setFont(0, bold)
            item.setForeground(0, key_colour if isinstance(key, str)
                               else faint)
            if t in ("object", "array"):
                unit = "key" if t == "object" else "item"
                preview = ""
                if t == "object" and children:
                    preview = ", ".join(str(c[1]) for c in children[:4])
                    if count > 4:
                        preview += "…"
                elif t == "array" and children and all(
                        c[0] not in ("object", "array") for c in children[:4]):
                    preview = ", ".join(scalar_text(c[0], c[2])
                                        for c in children[:4])
                    if count > 4:
                        preview += "…"
                item.setText(1, f"{views.plural(count or 0, unit)}"
                             + (f"   {preview}" if preview else ""))
                item.setForeground(1, faint)
            else:
                text = scalar_text(t, value)
                item.setText(1, text if len(text) < 300 else text[:300] + "…")
                item.setForeground(1, QColor(colours.get(t, self.theme["text"])))
            item.setFont(1, mono)
            item.setText(2, self.JSON_TYPE_LABEL[t])
            item.setForeground(2, faint)
            item.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            here = path_parts + ([key] if key is not None else [])
            item.setData(0, Qt.UserRole, (t, here, level, count, value))
            for child in children or []:
                if isinstance(child, list):
                    add(item, child, here, level + 1)
            return item

        top_item = add(tree, root, [], 0) if isinstance(root, list) else None
        if top_item is not None:
            if doc.get("nodes", 0) <= 400:
                tree.expandAll()
            else:
                top_item.setExpanded(True)
                for i in range(min(top_item.childCount(), 50)):
                    top_item.child(i).setExpanded(
                        top_item.child(i).childCount() <= 12)
            tree.setCurrentItem(top_item)
        shell.set_body(tree)
        self._json_tree = tree

        insp = shell.inspector
        by_type = doc.get("by_type") or {}
        by_level = doc.get("by_level") or {}

        def select(item):
            data = item.data(0, Qt.UserRole) if item is not None else None
            if not data:
                return
            t, parts, level, count, value = data
            selector = "$" + "".join(
                f"[{p}]" if isinstance(p, int) else (
                    f".{p}" if str(p).isidentifier() else
                    "[" + json.dumps(p, ensure_ascii=False) + "]")
                for p in parts)
            insp.clear()
            insp.section("Selection")
            insp.field(selector, self._flash_title)
            insp.kv("Type", self.JSON_TYPE_LABEL.get(t, t))
            if t in ("object", "array"):
                insp.kv("Keys" if t == "object" else "Items", f"{count:,}")
            else:
                insp.kv("Value", scalar_text(t, value),
                        colours.get(t))
            insp.kv("Level", level)
            parent = item.parent()
            if parent is not None:
                insp.kv("Siblings", f"{parent.childCount() - 1:,}")
            insp.section("Values by type")
            insp.bars([(self.JSON_TYPE_LABEL[k], by_type[k])
                       for k in ("object", "array", "string", "number",
                                 "boolean", "null") if k in by_type])
            insp.section("Nodes by level")
            levels = {}
            for lv, n in by_level.items():
                try:
                    lv = int(lv)
                except ValueError:
                    continue
                name = f"Level {lv}" if lv < 3 else "Level 3+"
                levels[name] = levels.get(name, 0) + n
            insp.bars([(k, levels[k]) for k in sorted(levels)])
            crumbs = " › ".join(["$"] + [str(p) for p in parts])
            shell.status.set_parts([html.escape(crumbs)], ["Valid JSON"])

        tree.currentItemChanged.connect(lambda cur, _prev: select(cur))
        select(tree.currentItem())
        tree.setFocus()

    # ----------------------------------------------------------------- csv
    # Delimited text as a table. The jail reads the rows and works out every
    # column's statistics (renderers.delimited_table); the header draws them.

    def show_csv(self, path: str):
        if self._csv_mode == "Source":
            self.show_text(path, ("Table", "Source"), "Source",
                           lambda m: self._set_csv_mode(path, m))
            return
        self.show_message("Loading preview…")
        self._size_for_text()
        state = {"job": None, "shown": False}

        def on_frame(payload: bytes):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            try:
                doc = json.loads(payload)
                rows, names = doc["rows"], doc["names"]
            except (ValueError, TypeError, KeyError):
                return
            state["shown"] = True
            self._clear_widgets()
            self._show_csv_table(path, doc)

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            self._render_job = None
            if not state["shown"]:
                log.debug("csv table unavailable (%s): %s", error[:200], path)
                self._clear_widgets()
                self.show_text(path, ("Table", "Source"), "Source",
                               lambda m: self._set_csv_mode(path, m))

        state["job"] = self._render_job = SandboxJob(
            self.pool, path, {"op": "csv", "name": os.path.basename(path)},
            on_frame, on_done, self,
        )

    def _set_csv_mode(self, path: str, mode: str):
        if mode != self._csv_mode and path == self.current_path:
            self._csv_mode = mode
            self._lock_panel_size = True
            self.show_file(path)

    def _show_csv_table(self, path: str, doc: dict):
        names = [str(n) for n in doc.get("names") or []]
        rows = doc.get("rows") or []
        columns = [c if isinstance(c, dict) else {} for c in doc.get("columns") or []]
        shell = self._make_shell(self._file_icon(path), ("Table", "Source"),
                                 "Table")
        shell.mode_changed.connect(lambda m: self._set_csv_mode(path, m))
        try:
            size = views.human_size(os.path.getsize(path))
        except OSError:
            size = None
        total = doc.get("row_count", len(rows))
        shell.bar.set_stats([
            ("Rows", f"{total:,}"),
            ("Columns", f"{len(names):,}"),
            ("Delimiter", doc.get("delimiter")),
            ("Header", "Row 1" if doc.get("header") else "None"),
            ("Size", size),
        ])
        if doc.get("truncated"):
            shell.banner.show_message(
                f"Showing the first {len(rows):,} of {total:,} rows. Column "
                "statistics describe those rows.", "info")

        table = QTableWidget(len(rows), len(names))
        header = views.StatHeader(self.theme, names, columns, table)
        table.setHorizontalHeader(header)
        table.setHorizontalHeaderLabels(names)
        table.setFrameShape(QFrame.NoFrame)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.verticalHeader().setDefaultSectionSize(26)
        table.verticalHeader().setMinimumWidth(36)
        table.verticalHeader().setDefaultAlignment(Qt.AlignRight | Qt.AlignVCenter)
        table.setStyleSheet(
            f"QTableWidget {{ background-color: {self.theme['bg']};"
            f" color: {self.theme['text_dim']}; border: none;"
            f" gridline-color: {self.theme['line']}; }}"
            f"QTableWidget::item {{ padding: 0 8px;"
            f" border-bottom: 1px solid {self.theme['line']}; }}"
            f"QTableWidget::item:selected {{ background-color:"
            f" {self.theme['sel_table']}; color: {self.theme['accent_text']}; }}"
            f"QHeaderView::section:vertical {{ color: {self.theme['text_muted']};"
            f" background-color: {self.theme['bg']}; border: none;"
            f" border-bottom: 1px solid {self.theme['line']};"
            f" border-right: 1px solid {self.theme['line']}; padding: 0 6px; }}"
            f"QTableCornerButton::section {{ background-color: {self.theme['bg']};"
            f" border: none; border-right: 1px solid {self.theme['line']};"
            f" border-bottom: 1px solid {self.theme['line']}; }}")
        numeric = [c.get("type") in ("Integer", "Decimal") for c in columns]
        for r, row in enumerate(rows):
            if not isinstance(row, list):
                continue
            for c in range(min(len(row), len(names))):
                item = QTableWidgetItem(str(row[c]))
                if c < len(numeric) and numeric[c]:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                table.setItem(r, c, item)
        table.resizeColumnsToContents()
        for c in range(len(names)):
            wide = 180 if c < len(columns) and columns[c].get("type") == "Date" else 130
            table.setColumnWidth(c, min(max(table.columnWidth(c), wide), 320))
        shell.set_body(table)

        insp = shell.inspector

        def describe(col: int):
            if not 0 <= col < len(names):
                return
            st = columns[col] if col < len(columns) else {}
            insp.clear()
            insp.section("Column", f"{col + 1} of {len(names)}")
            insp.big(names[col], header.summary(col))
            insp.kv("Filled", f"{st.get('filled', 0):,}")
            if st.get("empty"):
                insp.kv("Empty", f"{st['empty']:,}", self.theme["warn"])
            insp.kv("Unique", f"{st.get('unique', 0):,}")
            kind = st.get("type")
            if kind in ("Integer", "Decimal"):
                insp.kv("Minimum", views.short_number(st.get("min")))
                insp.kv("Maximum", views.short_number(st.get("max")))
                insp.kv("Mean", views.short_number(st.get("mean")))
            elif kind == "Date":
                insp.kv("Earliest", views.short_date(st.get("min")))
                insp.kv("Latest", views.short_date(st.get("max")))
            elif st.get("top"):
                insp.kv("Length", f"{st.get('min_len', 0)} to "
                        f"{st.get('max_len', 0)} characters")
                insp.section("Most common")
                insp.bars([(str(v), int(n)) for v, n in st["top"]
                           if isinstance(n, int)])
            insp.section("File")
            insp.kv("Delimiter", doc.get("delimiter"))
            insp.kv("Header row", "Yes" if doc.get("header") else "No")
            insp.kv("Rows", f"{total:,}")

        def moved(row, col, _pr=None, _pc=None):
            describe(col)
            means = []
            st = columns[col] if 0 <= col < len(columns) else {}
            if "mean" in st:
                means.append(f"Mean <b>{html.escape(views.short_number(st['mean']))}</b>")
            shell.status.set_parts(
                [f"<b>{total:,}</b> rows",
                 f"Row {row + 1:,}, <b>{html.escape(names[col])}</b>"
                 if 0 <= col < len(names) else ""], means)

        table.currentCellChanged.connect(moved)
        header.sectionClicked.connect(lambda c: table.setCurrentCell(
            max(table.currentRow(), 0), c))
        if rows and names:
            table.setCurrentCell(0, 0)
        moved(0, 0)
        table.setFocus()

    def _show_markdown_html(self, path: str):
        self.show_message("Loading preview…")
        self._size_for_text()
        state = {"job": None, "shown": False}

        def on_frame(payload: bytes):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            try:
                doc = json.loads(payload)
                _ = doc["html"]
            except (ValueError, TypeError, KeyError):
                return
            state["shown"] = True
            self._clear_widgets()
            self._build_markdown_web(path, doc)

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            self._render_job = None
            if not state["shown"]:
                log.debug("mdhtml unavailable (%s): %s", error[:200], path)
                self._clear_widgets()
                self.show_text(path, ("Formatted", "Source"), "Source",
                               lambda m: m == "Formatted" and self.toggle_mode())

        state["job"] = self._render_job = SandboxJob(
            self.pool, path,
            {"op": "mdhtml", "name": os.path.basename(path),
             "theme": BOOK_THEME, "style": CODE_STYLE},
            on_frame, on_done, self,
        )

    def _build_markdown_web(self, path: str, doc: dict):
        import base64
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript
        from PySide6.QtWebEngineWidgets import QWebEngineView

        outer = self

        class MarkdownPage(QWebEnginePage):
            def acceptNavigationRequest(self, url, nav_type, is_main_frame):
                if url.scheme() == "quickview-copy":
                    raw = url.toString()[len("quickview-copy:"):]
                    try:
                        code = base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8")
                        QApplication.clipboard().setText(code)
                        outer._flash_title("Copied")
                    except Exception:
                        pass
                    return False
                if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                    if url.scheme() == "file":
                        target = url.toLocalFile()
                        frag = url.fragment()
                        if os.path.abspath(target) == os.path.abspath(path) and frag:
                            self.runJavaScript(
                                f"document.getElementById({json.dumps(frag)})"
                                "?.scrollIntoView({behavior:'smooth',block:'start'});",
                                QWebEngineScript.ScriptWorldId.ApplicationWorld,
                            )
                            return False
                        if os.path.exists(target):
                            outer._open_folder_child(target)
                            return False
                    elif url.scheme() in ("http", "https", "mailto"):
                        QDesktopServices.openUrl(url)
                        return False
                    return False
                return True

        view = QWebEngineView()
        page = MarkdownPage(self._ensure_web_profile(), view)
        view.setPage(page)
        view.setHtml(doc["html"], QUrl.fromLocalFile(path))

        shell = views.Shell(self.theme, self._file_icon(path),
                            ("Formatted", "Source"), "Formatted",
                            side=True, side_open=self._side_open)
        shell.side_toggled.connect(lambda on: setattr(self, "_side_open", on))
        shell.mode_changed.connect(
            lambda m: m == "Source" and self.toggle_mode())
        self._shell = shell
        shell.set_body(view)
        self.content.addWidget(shell)

        stats = doc.get("stats") or {}
        words = stats.get("words")
        try:
            size = views.human_size(os.path.getsize(path))
        except OSError:
            size = None
        shell.bar.set_stats([
            ("Words", f"{words:,}" if isinstance(words, int) else None),
            ("Reading time", f"{max(1, round(words / 230))} min"
             if isinstance(words, int) else None),
            ("Images", stats.get("images")),
            ("Encoding", stats.get("encoding")),
            ("Size", size),
        ])

        toc = [e for e in doc.get("toc") or [] if isinstance(e, dict)]
        if toc:
            tree = QTreeWidget()
            tree.setHeaderHidden(True)
            tree.setColumnCount(1)
            tree.setIndentation(12)
            tree.setFocusPolicy(Qt.NoFocus)
            last = {}
            for entry in toc:
                title = str(entry.get("title", "")).strip()
                slug = str(entry.get("id", "")).strip()
                level = max(0, int(entry.get("level", 0)))
                if not title:
                    continue
                parent = next((last[d] for d in range(level - 1, -1, -1)
                               if d in last), None)
                item = QTreeWidgetItem(parent) if parent else QTreeWidgetItem(tree)
                item.setText(0, title)
                item.setToolTip(0, title)
                item.setData(0, Qt.UserRole, slug)
                last[level] = item
                for deeper in [d for d in last if d > level]:
                    del last[deeper]
            tree.expandAll()

            def jump(item, _col=0):
                slug = item.data(0, Qt.UserRole) if item is not None else ""
                if slug:
                    page.runJavaScript(
                        f"document.getElementById({json.dumps(slug)})"
                        "?.scrollIntoView({behavior:'smooth',block:'start'});",
                        QWebEngineScript.ScriptWorldId.ApplicationWorld,
                    )

            tree.itemClicked.connect(jump)
            tree.itemActivated.connect(jump)

            panel = QWidget()
            panel.setStyleSheet(self.TOC_STYLE.substitute(self.theme))
            panel.setFixedWidth(views.SIDE_WIDTH)
            lay = QVBoxLayout(panel)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
            head = QLabel(f"Contents  ·  {views.plural(len(toc), 'heading')}")
            head.setObjectName("tocHead")
            head.setStyleSheet(
                f"color: {self.theme['text_soft']}; font-size: 12px;"
                " font-weight: 600; letter-spacing: 0;"
                " padding: 14px 16px 6px 16px;")
            lay.addWidget(head)
            lay.addWidget(tree, 1)
            shell.set_side(panel)
        else:
            insp = shell.inspector
            insp.section("Document")
            for key, label in (("lines", "Lines"), ("links", "Links"),
                               ("code_blocks", "Code blocks")):
                if isinstance(stats.get(key), int):
                    insp.kv(label, f"{stats[key]:,}")
            insp.note("No headings, so there is no contents list.")
            insp.section("Path")
            insp.field(path, self._flash_title)

        avail = self.screen_avail()
        self.set_panel_size(max(920, int(avail.width() * 0.58)),
                            int(avail.height() * 0.85))

    def _markdown_shell(self, path: str, holder, meta: str, page_w: int):
        try:
            stats = json.loads(meta) if meta else {}
        except ValueError:
            stats = {}
        if not isinstance(stats, dict):
            stats = {}
        shell = views.Shell(self.theme, self._file_icon(path),
                            ("Formatted", "Source"), "Formatted",
                            side=True, side_open=self._side_open)
        shell.side_toggled.connect(lambda on: setattr(self, "_side_open", on))
        shell.mode_changed.connect(
            lambda m: m == "Source" and self.toggle_mode())
        self._shell = shell
        self._toc_in_shell = True
        shell.set_body(holder)
        self.content.addWidget(shell)
        words = stats.get("words")
        try:
            size = views.human_size(os.path.getsize(path))
        except OSError:
            size = None
        shell.bar.set_stats([
            ("Words", f"{words:,}" if isinstance(words, int) else None),
            ("Reading time", f"{max(1, round(words / 230))} min"
             if isinstance(words, int) else None),
            ("Images", stats.get("images")),
            ("Encoding", stats.get("encoding")),
            ("Size", size),
        ])
        images = stats.get("images") or 0
        if images:
            shell.banner.show_message(
                "Images aren't loaded. Previews never read files next to the "
                "document or connect to the internet.", "info",
                views.plural(images, "image"))
        insp = shell.inspector
        insp.section("Document")
        for key, label in (("lines", "Lines"), ("links", "Links"),
                           ("code_blocks", "Code blocks")):
            if isinstance(stats.get(key), int):
                insp.kv(label, f"{stats[key]:,}")
        insp.note("No headings, so there is no contents list.")
        insp.section("Path")
        insp.field(path, self._flash_title)
        avail = self.screen_avail()
        self.set_panel_size(page_w + 28 + 14 + views.SIDE_WIDTH + 2,
                            int(avail.height() * 0.85))

    # ---------------------------------------------------------------- epub
    # A book goes through the page pipeline PDFs and office documents use:
    # the jail lays the spine out as pages and streams them, and the header
    # of that stream carries the table of contents, which is a property of
    # the layout that produced the pages and so can only be computed there.

    def show_epub(self, path: str):
        avail = self.screen_avail()
        page_w = max(int(avail.width() * 0.55) - 44, 400)
        self._page_scale = scale = self.page_scale()
        try:
            st = os.stat(path)
        except OSError as exc:
            self.show_message(str(exc))
            return

        def page_key(i: int) -> str:
            return cache_key(path, st, page_w, 0, f"epub-{BOOK_THEME}{i}@{scale:g}")

        toc_key = cache_key(path, st, page_w, 0, "toc2")
        cached_toc = cache_read(toc_key)
        if cached_toc is not None:
            try:
                self._toc_entries = json.loads(cached_toc)
            except ValueError:
                cache_remove(toc_key)

        png0 = cache_read(page_key(0))
        img0 = QImage.fromData(png0) if png0 is not None else QImage()
        total = 0
        if not img0.isNull():
            try:
                total = int(img0.text("QuickView:PageCount"))
            except ValueError:
                pass
        extra = {"name": os.path.basename(path), "theme": BOOK_THEME}
        # A cached book with no cached contents is a cache from before the
        # sidebar existed (or a pruned entry): re-render rather than show a
        # book with its chapters missing, since the two are produced
        # together and there is no cheaper way to get one back. An empty
        # contents *entry* is an answer, though — see show_markdown.
        if total > 0 and cached_toc is not None:
            log.debug("disk cache hit (epub): %s", path)
            self._pdf_show_cached(
                path, page_key, page_w, total, img0, op="epub", extra=extra
            )
            return
        if png0 is not None:
            cache_remove(page_key(0))
        self._pdf_render(
            path, page_key, page_w, op="epub", extra=extra, toc_key=toc_key,
        )

    # ------------------------------------------------------------ contents
    # One sidebar for two kinds of document: a PDF's bookmarks (op
    # "pdfoutline") and a book's chapters (folded into the "epub" render's
    # header). Both arrive as [{title, level, page}] and are shown by the
    # same tree, so the reader gets the same button in the same corner
    # whichever one is open.

    TOC_STYLE = Template("""
        QWidget { background-color: $bg_alt; }
        #tocHead {
            color: $text_head; font-size: 11px; font-weight: 600;
            padding: 10px 12px 6px 12px; letter-spacing: 1px;
        }
        QTreeWidget {
            background-color: $bg_alt; color: $tree_text; border: none;
            border-right: 1px solid $line; font-size: 12px;
            outline: none; padding: 6px 0;
        }
        QTreeWidget::item { padding: 4px 2px; border-radius: 4px; }
        QTreeWidget::item:hover { background-color: $tree_hover; }
        QTreeWidget::item:selected {
            background-color: $sel_tree; color: $accent_text;
        }
        QTreeWidget::branch { background: transparent; }
    """)

    def _fetch_outline(self, path: str, toc_key: str, page_w: int):
        """Ask the jail for a PDF's bookmarks, alongside the page render.

        page_w goes with the request because a bookmark's destination comes
        back as an offset into the rendered page, which only means anything
        at the width the pages are rendered at.
        """
        if self._toc_job is not None:
            self._toc_job.cancel()
            self._toc_job = None
        got = {"blob": None, "job": None}

        def on_frame(payload: bytes):
            got["blob"] = payload

        def on_done(ok: bool, error: str):
            if self._toc_job is not got["job"]:
                return
            self._toc_job = None
            if not ok:
                log.debug("no outline for %s (%s)", path, error[:200])
                return
            try:
                entries = json.loads(got["blob"] or b"[]")
            except ValueError:
                log.warning("outline worker sent malformed json: %s", path)
                return
            self._set_toc(path, entries, toc_key)

        got["job"] = self._toc_job = SandboxJob(
            self.pool, path,
            {"op": "pdfoutline", "page_w": page_w,
             "max_pages": PDF_MAX_PAGES},
            on_frame, on_done, self,
        )

    def _set_toc(self, path: str, entries: list, toc_key: str = None):
        """Adopt a table of contents, cache it, and show its button."""
        if path != self.current_path:
            return  # the reader moved on while the worker was parsing
        entries = [e for e in entries if isinstance(e, dict)]
        self._toc_entries = entries
        if toc_key:
            # Cached even when empty: that a document has no contents is
            # itself the answer, and one worth not asking for twice.
            cache_write(toc_key, json.dumps(entries).encode())
        self.titlebar.toc_btn.setVisible(bool(entries) and not self._toc_in_shell)
        self.titlebar.toc_btn.setChecked(self._toc_open and bool(entries))
        self._refresh_toc()

    def _refresh_toc(self):
        """Rebuild the sidebar for whatever is in _toc_entries."""
        if self._toc_body is None:
            return  # nothing that can hold a sidebar is showing
        if self._toc_sidebar is not None:
            self._toc_body.removeWidget(self._toc_sidebar)
            self._toc_sidebar.deleteLater()
            self._toc_sidebar = None
        if not self._toc_entries:
            return
        self._toc_sidebar = self._build_toc(self._toc_entries)
        if self._toc_in_shell and self._shell is not None:
            # Markdown: the contents are the shell's sidebar, on the right,
            # shown and hidden by the stats bar's sidebar button.
            self._toc_sidebar.setFixedWidth(views.SIDE_WIDTH)
            self._shell.set_side(self._toc_sidebar)
            return
        self._toc_body.insertWidget(0, self._toc_sidebar)
        self._toc_sidebar.setVisible(self._toc_open)
        self._size_page_view()

    def _build_toc(self, entries: list) -> QWidget:
        tree = QTreeWidget()
        tree.setHeaderHidden(True)
        tree.setColumnCount(2)
        tree.setIndentation(12)
        tree.setFocusPolicy(Qt.NoFocus)  # keys stay with the preview
        # Levels come from the document, so they can skip a step (a level-3
        # bookmark under a level-1 one) or start deep. Each entry hangs off
        # the nearest shallower one that came before it, which is what the
        # document meant however it numbered things.
        last = {}
        for entry in entries:
            title = str(entry.get("title", "")).strip()
            if not title:
                continue
            try:
                page = int(entry.get("page", 0))
                level = max(0, int(entry.get("level", 0)))
            except (TypeError, ValueError):
                continue
            parent = None
            for depth in range(level - 1, -1, -1):
                if depth in last:
                    parent = last[depth]
                    break
            item = QTreeWidgetItem(parent) if parent else QTreeWidgetItem(tree)
            item.setText(0, title)
            item.setText(1, str(page + 1))
            item.setToolTip(0, f"{title}  ·  page {page + 1}")
            item.setForeground(1, QColor(self.theme["text_muted"]))
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            try:
                offset = max(0, int(entry.get("y", 0)))
            except (TypeError, ValueError):
                offset = 0
            item.setData(0, Qt.UserRole, (page, offset))
            last[level] = item
            for deeper in [d for d in last if d > level]:
                del last[deeper]
        tree.expandAll()
        # The page-number column takes what it needs and the titles get the
        # rest. Without turning the last section's stretch off, Qt gives the
        # slack to the numbers and elides every title at half width.
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        tree.itemClicked.connect(self._toc_clicked)
        tree.itemActivated.connect(self._toc_clicked)

        panel = QWidget()
        panel.setStyleSheet(self.TOC_STYLE.substitute(self.theme))
        panel.setFixedWidth(TOC_WIDTH)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QLabel("Contents")
        head.setObjectName("tocHead")
        if self._toc_in_shell:
            # Inside a rich view: one heading style with the inspector, and
            # no page numbers — a continuous document has no pages.
            tree.setColumnHidden(1, True)
            head.setText(f"Contents  ·  {views.plural(len(entries), 'heading')}")
            head.setStyleSheet(
                f"color: {self.theme['text_soft']}; font-size: 12px;"
                " font-weight: 600; letter-spacing: 0;"
                " padding: 14px 16px 6px 16px;")
        lay.addWidget(head)
        lay.addWidget(tree, 1)
        return panel

    def _toc_clicked(self, item, _column: int = 0):
        where = item.data(0, Qt.UserRole)
        if isinstance(where, (tuple, list)) and len(where) == 2:
            self.scroll_to_page(int(where[0]), int(where[1]))

    def toggle_toc(self):
        """The titlebar's ☰ : show or hide the chapter sidebar."""
        self._toc_open = not self._toc_open
        self.titlebar.toc_btn.setChecked(self._toc_open)
        if self._toc_sidebar is not None:
            self._toc_sidebar.setVisible(self._toc_open)
        self._size_page_view()

    def scroll_to_page(self, page: int, offset: int = 0):
        """Put a point on a page at the top of the view.

        offset is how far down that page the entry actually sits. Scrolling
        to the top of the page is not enough: a page here is routinely
        taller than the window (2326 px against 1451 on a 3072x1728 screen),
        so five sections of one chapter would all scroll to the same place
        and clicking any of them would look like nothing happening.
        """
        if self._page_scroll is None or not 0 <= page < len(self._pdf_labels):
            return
        label = self._pdf_labels[page]
        top = label.mapTo(self._page_scroll.widget(), QPoint(0, 0)).y()
        # Never past the end of the page it belongs to.
        top += max(0, min(offset, label.height() - 1))
        bar = self._page_scroll.verticalScrollBar()
        bar.setValue(max(0, top - 14))  # 14 = the column's top margin

    def _size_page_view(self):
        """Size the panel for the page column, plus the sidebar if open."""
        if self._page_size is None or self._lock_panel_size:
            return
        w, h = self._page_size
        showing = self._toc_sidebar is not None and self._toc_open
        self.set_panel_size(w + (TOC_WIDTH if showing else 0), h)

    # ------------------------------------------------------------ find
    # Ctrl+F over a PDF. The daemon owns no parser, so the query goes to a
    # jailed worker (op "pdfsearch") which answers with match rectangles
    # already in page pixels; everything here is navigation and painting.

    def _set_nav_shortcuts(self, on: bool):
        for sc in self._nav_shortcuts:
            sc.setEnabled(on)

    def open_find(self):
        """Ctrl+F: reveal the find row, if a PDF is what is showing."""
        if self._find_bar is None:
            return  # not a PDF (or nothing open) — Ctrl+F does nothing
        self._find_bar.show()
        self._find_input.setFocus()
        self._find_input.selectAll()

    def close_find(self):
        if self._find_bar is None:
            return
        self._find_bar.hide()
        self._set_nav_shortcuts(True)
        self._find_hits = []
        self._find_of = None
        self._find_at = -1
        self._paint_matches()
        self._find_label.setText("")

    def _build_find_bar(self) -> QWidget:
        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 8, 14, 0)
        row.setSpacing(8)
        self._find_input = QLineEdit()
        self._find_input.setPlaceholderText("Find in document…")
        self._find_input.setStyleSheet(
            "QLineEdit {{ background:{surface_alt}; color:{text};"
            " border:1px solid {input_border}; border-radius:{radius_btn};"
            " padding:5px 8px; }}".format(**self.theme)
        )
        # The nav shortcuts are single keys and outrank this field's own key
        # events, so they are off precisely while it holds focus.
        self._find_input.focusInEvent = self._wrap_focus(
            self._find_input.focusInEvent, False
        )
        self._find_input.focusOutEvent = self._wrap_focus(
            self._find_input.focusOutEvent, True
        )
        self._find_input.returnPressed.connect(self._find_submit)
        self._find_input.keyPressEvent = self._find_keys(
            self._find_input.keyPressEvent
        )
        self._find_label = QLabel("")
        self._find_label.setStyleSheet(f"color:{self.theme['text_faint']};")
        prev_btn = QPushButton("‹")
        next_btn = QPushButton("›")
        close_btn = QPushButton("✕")
        for b, fn in (
            (prev_btn, lambda: self._find_step(-1)),
            (next_btn, lambda: self._find_step(+1)),
            (close_btn, self.close_find),
        ):
            b.setFixedWidth(28)
            b.setStyleSheet(
                "QPushButton {{ background:{surface_alt}; color:{text};"
                " border:1px solid {input_border};"
                " border-radius:{radius_btn}; padding:4px; }}"
                "QPushButton:hover {{ background:{input_hover}; }}"
                .format(**self.theme)
            )
            b.setFocusPolicy(Qt.NoFocus)  # never steal focus from the field
            b.clicked.connect(fn)
        row.addWidget(self._find_input, 1)
        row.addWidget(self._find_label)
        row.addWidget(prev_btn)
        row.addWidget(next_btn)
        row.addWidget(close_btn)
        bar.hide()
        return bar

    def _find_keys(self, original):
        """Escape closes the find row; Enter steps, Shift+Enter steps back.

        Escape is handled here rather than by the window shortcut because
        that one is disabled while this field has focus — and it should be:
        the first Escape belongs to the find row, only the second to the
        preview.
        """
        def handler(event):
            if event.key() == Qt.Key_Escape:
                self.close_find()
                self.setFocus()
                return
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if self._find_hits and self._find_input.text() == self._find_of:
                    # Same query as the standing results: step, don't re-run.
                    self._find_step(
                        -1 if event.modifiers() & Qt.ShiftModifier else +1
                    )
                    return
                self._find_submit()
                return
            original(event)
        return handler

    def _wrap_focus(self, original, nav_on: bool):
        def handler(event):
            self._set_nav_shortcuts(nav_on)
            original(event)
        return handler

    def _find_submit(self):
        query = self._find_input.text()
        if not query or self._find_path is None:
            return
        self._find_label.setText("…")
        self._find_of = query
        got = {"blob": None}

        def on_frame(data: bytes):
            got["blob"] = data

        def on_done(ok: bool, error: str):
            self._find_job = None
            try:
                payload = json.loads(got["blob"]) if ok and got["blob"] else {}
            except (ValueError, TypeError):
                payload = {}
            if not ok:
                log.warning("find failed: %s (%s)", self._find_path, error[:200])
            self._find_hits = payload.get("matches", [])
            self._find_at = 0 if self._find_hits else -1
            if not self._find_hits:
                self._find_label.setText("no matches")
            else:
                self._find_scroll_to(self._find_at)
            self._paint_matches()
            self._update_find_label(
                payload.get("capped", False), payload.get("loose", False)
            )

        job = {"op": self._find_op, "query": query,
               "page_w": self._find_page_w, "max_pages": PDF_MAX_PAGES}
        if self._find_op == "epubsearch":
            # The book has to be laid out again to place a match, and a
            # different palette is a different style sheet — so the search
            # is told which one the pages on screen were rendered with.
            job["theme"] = BOOK_THEME
        self._find_job = SandboxJob(
            self.pool, self._find_path, job, on_frame, on_done, self,
        )

    def _update_find_label(self, capped: bool = False, loose: bool = None):
        if not self._find_hits:
            return
        if loose is not None:
            self._find_loose = loose
        total = f"{len(self._find_hits)}{'+' if capped else ''}"
        # "≈" means the exact phrase was not in the text layer and the hits
        # come from the spaces-ignored fallback — the reader should know the
        # match is the renderer's best guess, not a literal one.
        mark = " ≈" if self._find_loose else ""
        self._find_label.setText(f"{self._find_at + 1} / {total}{mark}")

    def _find_step(self, delta: int):
        if not self._find_hits:
            return
        self._find_at = (self._find_at + delta) % len(self._find_hits)
        self._find_scroll_to(self._find_at)
        self._paint_matches()
        self._update_find_label()

    def _find_scroll_to(self, index: int):
        if not (0 <= index < len(self._find_hits)) or self._find_scroll is None:
            return
        hit = self._find_hits[index]
        page, rects = hit.get("page", 0), hit.get("rects") or []
        if not rects or not 0 <= page < len(self._pdf_labels):
            return
        # First rectangle: a match wrapped over a line break has one per
        # line, and the reader wants to land where it starts.
        x, y, w, h = rects[0]
        label = self._pdf_labels[page]
        # Map the match into the scrolled column's coordinates, then ask for
        # it with a generous margin so it lands mid-view rather than jammed
        # against the top edge.
        col = self._find_scroll.widget()
        top_left = label.mapTo(col, QPoint(int(x), int(y)))
        self._find_scroll.ensureVisible(
            top_left.x() + int(w) // 2, top_left.y() + int(h) // 2,
            80, self._find_scroll.viewport().height() // 2,
        )

    def _paint_matches(self):
        """Push the current hits onto each page's overlay.

        One hit can be several rectangles — a phrase that wraps over a line
        break — so the overlay is told the span belonging to the current
        match rather than a single index.
        """
        per_page = {}
        current = {}
        for i, hit in enumerate(self._find_hits):
            page = hit.get("page", 0)
            rects = [tuple(int(v) for v in r) for r in hit.get("rects") or []]
            if not rects:
                continue
            start = len(per_page.setdefault(page, []))
            per_page[page].extend(rects)
            if i == self._find_at:
                current = {page: range(start, start + len(rects))}
        for page, overlay in enumerate(self._pdf_overlays):
            if overlay is None:
                continue
            overlay.set_matches(per_page.get(page, []), current.get(page))

    def _pdf_fill_page(self, i: int, img: QImage):
        """Put a decoded page into its placeholder."""
        if not 0 <= i < len(self._pdf_labels):
            return
        label = self._pdf_labels[i]
        # Shown at logical size with all its pixels: the ratio is the one
        # the worker actually rendered at, read off the page itself.
        try:
            ratio = float(img.text("QuickView:Scale") or 1.0)
        except ValueError:
            ratio = 1.0
        img.setDevicePixelRatio(max(ratio, 1.0))
        size = img.deviceIndependentSize().toSize()
        if label.size() != size:  # an estimate that missed
            label.setFixedSize(size)
            overlay = self._pdf_overlays[i] if i < len(self._pdf_overlays) else None
            if overlay is not None:
                overlay.setGeometry(0, 0, size.width(), size.height())
        label.setPixmap(QPixmap.fromImage(img))
        label.setStyleSheet("")

    def _pdf_show_cached(
        self, path: str, page_key, page_w: int, total: int, img0: QImage,
        op: str = "pdf", extra: dict = None
    ):
        # Fill cached pages one per event-loop turn: page 1 paints
        # immediately and a 50-page reopen never freezes input.
        count = min(total, PDF_MAX_PAGES)
        # Sizes come from the cached PNGs' headers — 24 bytes each, no
        # decode — so the column is the right height before any page is
        # decoded. A page missing from the cache falls back to page 1's
        # size; the resumed render corrects it when it lands.
        fallback = (img0.width(), img0.height())
        sizes = [fallback]
        for i in range(1, count):
            head = cache_read_head(page_key(i))
            sizes.append((head and png_size(head)) or fallback)
        lay = self._pdf_begin_view(
            path, total, sizes, op=op, page_w=page_w,
            meta=img0.text("QuickView:Stats"),
        )
        gen = object()
        self._pdf_gen = gen
        state = {"i": 0}

        def step():
            if self._pdf_gen is not gen:
                return  # the view was cleared under us
            i = state["i"]
            if i >= count:
                return
            img = (
                img0 if i == 0
                else QImage.fromData(cache_read(page_key(i)) or b"")
            )
            if img.isNull():
                # A page is missing (the pruner dropped it, or an earlier
                # render was cut short when the panel closed). Resume the
                # render at that page and keep appending to the view we
                # already built: restarting from page 0 would throw away
                # what is on screen and jump the reader back to the top.
                log.debug("pdf cache incomplete at page %d: %s", i, path)
                self._pdf_gen = None  # stop this stepper; the job takes over
                self._pdf_render(
                    path, page_key, page_w, start=i, lay=lay, op=op, extra=extra
                )
                return
            self._pdf_fill_page(i, img)
            state["i"] = i + 1
            QTimer.singleShot(0, step)

        step()

    def _pdf_render(self, path: str, page_key, page_w: int, start: int = 0,
                    lay=None, op: str = "pdf", extra: dict = None,
                    on_doc=None, toc_key: str = None):
        """Render pages start.. into the view, streaming from the jail.

        With lay given the pages append to an existing page column (a
        resumed partial cache); otherwise the column is created when the
        first page arrives.
        """
        self._cancel_render()
        if lay is None:
            self._clear_widgets()
            self.show_message("Loading preview…")
            self._pdf_labels = []
        # got: frames received, which is what fixes a page's number;
        # shown: pages actually on screen. They differ when a page fails to
        # decode, and the page number must not slide down to fill that gap —
        # caching the next page under the failed page's key would put every
        # later page one position too low, and a cache that wrong looks
        # complete on the next open.
        state = {"got": 0, "shown": 0, "lay": lay, "job": None}

        def on_frame(png: bytes):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            if on_doc is not None and state["job"].header.get("kind") == "doc":
                # Not page images: a thumbnail-and-text payload, which is
                # what a slide deck answers with.
                on_doc(png)
                state["shown"] += 1
                return
            page = start + state["got"]
            state["got"] += 1
            img = QImage.fromData(png)
            if img.isNull():
                # Left uncached, so the next open resumes the render here.
                log.warning("pdf page %d decode failed: %s", page, path)
                return
            if state["lay"] is None:
                try:
                    total = int(img.text("QuickView:PageCount"))
                except ValueError:
                    # No usable tEXt chunk — fall back to what the worker
                    # said it would stream.
                    total = state["job"].header.get("count", page + 1)
                # Page 1's size stands in for the rest until they arrive:
                # pages of one document almost always match, and any that
                # does not is corrected as it lands. What matters is that
                # the column is its full height before the reader scrolls.
                count = min(total, PDF_MAX_PAGES)
                log.debug("pdf first page: %s", path)
                # A book's chapters ride on the render's header: they come
                # out of the same layout pass that produced these pages, so
                # they are here before the view that shows them is built.
                header_toc = state["job"].header.get("toc")
                if header_toc is not None:
                    self._set_toc(path, header_toc, toc_key)
                state["lay"] = self._pdf_begin_view(
                    path, total, [(img.width(), img.height())] * count,
                    op=op, page_w=page_w, meta=img.text("QuickView:Stats"),
                )
            cache_write(page_key(page), png)
            self._pdf_fill_page(page, img)
            state["shown"] += 1

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            self._render_job = None
            if state["shown"] == 0 and start == 0:
                log.warning("%s render failed: %s (%s)", op, path, error[:500])
                self._clear_widgets()
                self.show_fallback(
                    path, self.mime_db.mimeTypeForFile(path).name()
                )
            elif not ok:
                # Keep the pages that made it; just note the truncation.
                log.warning("pdf render truncated: %s (%s)", path, error[:500])

        job = {"op": op, "page_w": page_w, "max_pages": PDF_MAX_PAGES,
               "start": start, "scale": self._page_scale}
        if extra:
            job.update(extra)
        state["job"] = self._render_job = SandboxJob(
            self.pool, path, job, on_frame, on_done, self,
        )

    # ------------------------------------------------------------ media
    # Audio and video are decoded by media_worker.py inside the jail, which
    # also owns the audio clock (so Qt keeps doing A/V sync in there). What
    # arrives here is finished RGB frames in shared memory plus position
    # updates — the daemon runs no demuxer and no codec.

    def show_media(self, path: str, video: bool):
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 8)
        lay.setSpacing(6)

        avail = self.screen_avail()
        if video:
            surface = QLabel()
            surface.setAlignment(Qt.AlignCenter)
            surface.setStyleSheet("background: black;")
            surface.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            lay.addWidget(surface, 1)
            max_w = int(avail.width() * 0.6)
            max_h = int(avail.height() * 0.65)
        else:
            surface = None
            icon = self.icon_provider.icon(QFileInfo(path))
            art = QLabel()
            art.setAlignment(Qt.AlignCenter)
            art.setPixmap(icon.pixmap(144, 144))
            audio_title = QLabel(os.path.basename(path))
            audio_title.setAlignment(Qt.AlignCenter)
            audio_title.setStyleSheet(
                f"color: {self.theme['text_bright']}; font-size: 15px; font-weight: 600;")
            audio_sub = QLabel("")
            audio_sub.setAlignment(Qt.AlignCenter)
            audio_sub.setStyleSheet(
                f"color: {self.theme['text_faint']}; font-size: 12px;")
            audio_box = QWidget()
            abox = QVBoxLayout(audio_box)
            abox.setContentsMargins(24, 24, 24, 12)
            abox.setSpacing(8)
            abox.addStretch(1)
            abox.addWidget(art, 0, Qt.AlignCenter)
            abox.addSpacing(8)
            abox.addWidget(audio_title)
            abox.addWidget(audio_sub)
            abox.addStretch(1)
            lay.addWidget(audio_box, 1)
            # Audio still needs a frame budget for cover art the decoder may
            # emit; keep it small.
            max_w, max_h = 640, 640

        controls = QHBoxLayout()
        controls.setContentsMargins(14, 0, 14, 0)
        play_btn = QPushButton("⏸")
        play_btn.setObjectName("openBtn")
        slider = SeekSlider(Qt.Horizontal)
        time_lbl = QLabel("0:00 / 0:00")
        loop_btn = QPushButton("🔁")
        loop_btn.setObjectName("tocBtn")
        loop_btn.setCheckable(True)
        loop_btn.setToolTip("Loop playback")
        speed_btn = QPushButton("1×")
        speed_btn.setObjectName("openBtn")
        speed_menu = QMenu(speed_btn)
        speed_btn.setMenu(speed_menu)
        mute_btn = QPushButton("🔊")
        mute_btn.setObjectName("openBtn")
        # Sized by hand rather than from sizeHint(). A button's natural
        # height follows the glyphs in its own label, and a pause bar, a
        # text label and an emoji do not agree — left to themselves the
        # three came out 29, 25 and 20 pixels tall in the same row. The
        # hints are not stable either: they report one width before the
        # stylesheet is applied and another after, so measuring at build
        # time gives whichever the timing happens to produce.
        play_btn.setFixedSize(40, MEDIA_BUTTON_H)
        loop_btn.setFixedSize(MEDIA_BUTTON_W, MEDIA_BUTTON_H)
        speed_btn.setFixedSize(MEDIA_BUTTON_W, MEDIA_BUTTON_H)
        mute_btn.setFixedSize(MEDIA_BUTTON_W, MEDIA_BUTTON_H)
        controls.addWidget(play_btn)
        controls.addWidget(slider, 1)
        controls.addWidget(time_lbl)
        controls.addWidget(loop_btn)
        controls.addWidget(speed_btn)
        controls.addWidget(mute_btn)
        lay.addLayout(controls)

        # Playing and the track list share the frame: a stack rather than
        # swapping widgets, so playback carries on behind the list.
        stack = QStackedWidget()
        stack.addWidget(wrap)
        tracks = QLabel("Reading tracks…")
        tracks.setAlignment(Qt.AlignCenter)
        stack.addWidget(tracks)
        shell = self._make_shell(self._file_icon(path), ("Play", "Tracks"),
                                 "Play")
        shell.set_body(stack)
        shell.mode_changed.connect(
            lambda m: stack.setCurrentIndex(1 if m == "Tracks" else 0))
        self._media_stack = stack
        try:
            size = views.human_size(os.path.getsize(path))
        except OSError:
            size = None
        shell.bar.set_stats([("Size", size)])
        if not video:
            self.set_panel_size(820, 520)
        self._probe_media(path, shell, stack)

        def fmt(ms):
            s = max(int(ms), 0) // 1000
            return f"{s // 60}:{s % 60:02d}"

        def fit_time_lbl():
            # The readout follows the handle during a drag, so a clip
            # crossing 9:59 into 10:00 would widen the label, shrink the
            # slider next to it and move the value out from under the
            # cursor. Widened once per duration instead — the position
            # never formats longer than the duration does — which happens
            # before playback starts and never mid-drag. Measured after
            # the panel stylesheet is on, unlike the buttons above.
            longest = f"{fmt(state['duration'])} / {fmt(state['duration'])}"
            time_lbl.setFixedWidth(
                time_lbl.fontMetrics().horizontalAdvance(longest) + 4
            )

        state = {"duration": 0, "playing": True, "rate": 1.0,
                 "muted": False, "loop": False}
        fit_time_lbl()

        def on_frame(img: QImage):
            if surface is None:
                if not img.isNull():
                    pix = QPixmap.fromImage(img).scaled(
                        200, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    art.setPixmap(pix)
                return
            pix = QPixmap.fromImage(img)
            if pix.width() > surface.width() or pix.height() > surface.height():
                pix = pix.scaled(
                    surface.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
            surface.setPixmap(pix)

        def on_meta(msg):
            state["duration"] = msg.get("duration", 0)
            slider.setRange(0, state["duration"])
            fit_time_lbl()

        def on_position(msg):
            p = msg.get("position", 0)
            if slider.isSliderDown():
                # Mid-drag: the player is still reporting where it was, and
                # writing that back would drag the handle out from under the
                # cursor until the seek lands. The readout still follows the
                # handle, so the drag shows where it is going to land.
                p = slider.value()
            else:
                slider.blockSignals(True)
                slider.setValue(p)
                slider.blockSignals(False)
            time_lbl.setText(f"{fmt(p)} / {fmt(state['duration'])}")

        def on_eof(_msg=None):
            if state["loop"]:
                self.media.send({"t": "seek", "position": 0})
                self.media.send({"t": "play"})
                state["playing"] = True
                play_btn.setText("⏸")
                return
            state["playing"] = False
            play_btn.setText("▶")

        def on_error(msg):
            error = msg if isinstance(msg, str) else msg.get("error", "failed")
            log.warning("media playback failed: %s (%s)", path, error[:500])
            if self.current_path != path:
                return
            self.clear_content()
            self.show_fallback(path, self.mime_db.mimeTypeForFile(path).name())

        self.media = MediaSession(
            self, path, max_w, max_h,
            {
                "frame": on_frame, "meta": on_meta, "position": on_position,
                "eof": on_eof, "error": on_error,
            },
        )

        def toggle():
            state["playing"] = not state["playing"]
            self.media.send({"t": "play" if state["playing"] else "pause"})
            play_btn.setText("⏸" if state["playing"] else "▶")

        def set_rate(rate: float):
            state["rate"] = rate
            # %g so 1.0 reads as "1×" and 1.25 keeps its decimals.
            speed_btn.setText(f"{rate:g}×")
            for act in speed_menu.actions():
                act.setChecked(act.data() == rate)
            self.media.send({"t": "rate", "rate": rate})

        for rate in PLAYBACK_RATES:
            action = speed_menu.addAction(f"{rate:g}×")
            action.setCheckable(True)
            action.setChecked(rate == 1.0)
            action.setData(rate)
            action.triggered.connect(
                lambda _checked=False, r=rate: set_rate(r)
            )

        def toggle_mute():
            state["muted"] = not state["muted"]
            mute_btn.setText("🔇" if state["muted"] else "🔊")
            self.media.send({"t": "mute", "muted": state["muted"]})

        def toggle_loop():
            state["loop"] = not state["loop"]
            loop_btn.setChecked(state["loop"])

        play_btn.clicked.connect(toggle)
        loop_btn.clicked.connect(lambda: toggle_loop())
        mute_btn.clicked.connect(toggle_mute)
        slider.sliderMoved.connect(
            lambda p: self.media.send({"t": "seek", "position": p})
        )
        self._media_controls = {
            "toggle": toggle, "toggle_mute": toggle_mute,
            "toggle_loop": toggle_loop, "set_rate": set_rate,
            "state": state, "info": None,
            "set_audio_labels": (
                None if video else (audio_title, audio_sub)),
        }

    # ---------------------------------------------------------------- text
    # Text goes through the jail like everything else, for one reason: the
    # highlighter. Pygments lexers are regexes, and a file written to make
    # one backtrack would wedge whichever process runs it — which must not
    # be the one holding the window and the IPC socket. The worker sends
    # back the text plus colour spans; the daemon paints ranges and parses
    # nothing. If the sandbox is unavailable, show_text_direct() below reads
    # the bytes here instead, unhighlighted.

    LANGUAGE_NAMES = {"und": "Undetermined", "zxx": "None", "mul": "Multiple"}

    def _language(self, code):
        if not code:
            return "Undetermined"
        code = str(code)
        if code in self.LANGUAGE_NAMES:
            return self.LANGUAGE_NAMES[code]
        from PySide6.QtCore import QLocale
        try:
            lang = QLocale.codeToLanguage(code, QLocale.LanguageCodeType.ISO639)
            if lang != QLocale.Language.AnyLanguage:
                return QLocale.languageToString(lang)
        except (AttributeError, TypeError):
            pass
        return code

    @staticmethod
    def _short_codec(name):
        name = str(name or "")
        return name.split(" / ")[0].split(" (")[0] or "Unknown"

    @staticmethod
    def _clock(seconds):
        if not isinstance(seconds, (int, float)) or seconds < 0:
            return ""
        seconds = int(seconds)
        h, rest = divmod(seconds, 3600)
        m, sec = divmod(rest, 60)
        return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"

    def _probe_media(self, path: str, shell, stack):
        """Tracks and container facts, from ffprobe in the jail."""
        state = {"job": None}

        def on_frame(payload: bytes):
            if self._probe_job is not state["job"] or path != self.current_path:
                return
            try:
                info = json.loads(payload)
            except ValueError:
                return
            if isinstance(info, dict):
                self._show_media_info(path, shell, stack, info)

        def on_done(ok: bool, error: str):
            if self._probe_job is state["job"]:
                self._probe_job = None
            if not ok and path == self.current_path:
                log.debug("probe failed (%s): %s", error[:200], path)
                widget = stack.widget(1)
                if isinstance(widget, QLabel):
                    widget.setText("Track details are not available "
                                   "for this file.")

        state["job"] = self._probe_job = SandboxJob(
            self.pool, path, {"op": "probe"}, on_frame, on_done, self,
        )

    def _track_details(self, st: dict) -> str:
        bits = []
        if st.get("type") == "video":
            if st.get("width") and st.get("height"):
                bits.append(f"{st['width']} × {st['height']}")
            if st.get("fps"):
                bits.append(f"{st['fps']:g} fps")
            if st.get("color_transfer") in ("smpte2084", "arib-std-b67"):
                bits.append("HDR (PQ)" if st["color_transfer"] == "smpte2084"
                            else "HDR (HLG)")
            if st.get("bits") and str(st["bits"]).isdigit() and int(st["bits"]) > 8:
                bits.append(f"{st['bits']}-bit")
        elif st.get("type") == "audio":
            layout = st.get("layout") or (f"{st['channels']} ch"
                                          if st.get("channels") else "")
            if layout:
                bits.append({"stereo": "Stereo", "mono": "Mono",
                             "5.1(side)": "5.1", "7.1(wide)": "7.1"}.get(
                                 layout, layout))
            try:
                bits.append(f"{int(st['sample_rate']) / 1000:g} kHz")
            except (TypeError, ValueError, KeyError):
                pass
        if st.get("title"):
            bits.append(st["title"])
        return "  ·  ".join(bits)

    def _show_media_info(self, path: str, shell, stack, info: dict):
        streams = [s for s in info.get("streams") or [] if isinstance(s, dict)]
        chapters = [c for c in info.get("chapters") or [] if isinstance(c, dict)]
        attachments = [s for s in streams if s.get("type") == "attachment"
                       or s.get("attached_pic")]
        tracks = [s for s in streams if s not in attachments]
        duration = info.get("duration")
        try:
            size = views.human_size(os.path.getsize(path))
        except OSError:
            size = None
        container = self._short_codec(info.get("format"))
        shell.bar.set_stats([
            ("Duration", self._clock(duration) or None),
            ("Tracks", len(tracks)),
            ("Chapters", len(chapters) if chapters else None),
            ("Container", container),
            ("Size", size),
        ])
        if self._media_controls is not None:
            self._media_controls["info"] = info
            labels = self._media_controls.get("set_audio_labels")
            if labels is not None:
                title_lbl, sub_lbl = labels
                if info.get("title"):
                    title_lbl.setText(info["title"])
                sub = "  ·  ".join(
                    x for x in (info.get("artist"), info.get("album")) if x)
                sub_lbl.setText(sub)

        tree = QTreeWidget()
        tree.setColumnCount(5)
        tree.setHeaderLabels(["#", "Codec", "Language", "Details", ""])
        tree.setFrameShape(QFrame.NoFrame)
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        header = tree.header()
        header.setStretchLastSection(False)
        for col, mode in ((0, QHeaderView.ResizeToContents),
                          (1, QHeaderView.ResizeToContents),
                          (2, QHeaderView.ResizeToContents),
                          (3, QHeaderView.Stretch),
                          (4, QHeaderView.ResizeToContents)):
            header.setSectionResizeMode(col, mode)
        groups = (("video", "Video"), ("audio", "Audio"),
                  ("subtitle", "Subtitles"), ("data", "Data"))
        bold = QFont(tree.font())
        bold.setBold(True)
        first_track = None
        number = 0
        for kind, title in groups:
            members = [s for s in tracks if s.get("type") == kind]
            if not members:
                continue
            head = QTreeWidgetItem(tree, [f"{title}  {len(members)}"])
            head.setFirstColumnSpanned(True)
            head.setFont(0, bold)
            head.setFlags(Qt.ItemIsEnabled)
            head.setForeground(0, QColor(self.theme["text_bright"]))
            for st in members:
                number += 1
                flags = [name for key, name in (
                    ("default", "Default"), ("forced", "Forced"),
                    ("hearing_impaired", "SDH"), ("commentary", "Commentary"))
                    if st.get(key)]
                item = QTreeWidgetItem(tree, [
                    str(number), self._short_codec(st.get("codec")),
                    self._language(st.get("language")),
                    self._track_details(st), "  ".join(flags)])
                item.setFont(1, bold)
                item.setForeground(2, QColor(self.theme["text_dim"]))
                item.setForeground(3, QColor(self.theme["text_faint"]))
                item.setForeground(4, QColor(self.theme["text_muted"]))
                item.setData(0, Qt.UserRole, (number, st))
                first_track = first_track or item
        old = stack.widget(1)
        stack.removeWidget(old)
        old.deleteLater()
        stack.insertWidget(1, tree)
        if shell.segmented is not None and stack.currentIndex() == 1:
            stack.setCurrentIndex(1)

        insp = shell.inspector

        def describe(item):
            data = item.data(0, Qt.UserRole) if item is not None else None
            insp.clear()
            insp.section("Duration")
            summary = ", ".join(x for x in (
                container, views.plural(len(tracks), "track"),
                views.plural(len(chapters), "chapter") if chapters else "")
                if x)
            insp.big(self._clock(duration) or "—", summary)
            if data:
                n, st = data
                insp.section(f"Track {n}", (st.get("type") or "").title())
                insp.kv("Codec", self._short_codec(st.get("codec")))
                if st.get("codec_id"):
                    insp.kv("Codec ID", st["codec_id"])
                if st.get("profile"):
                    insp.kv("Profile", st["profile"])
                if st.get("title"):
                    insp.kv("Name", st["title"])
                insp.kv("Language", self._language(st.get("language")))
                if st.get("width"):
                    insp.kv("Resolution", f"{st['width']} × {st['height']}")
                if st.get("fps"):
                    insp.kv("Frame rate", f"{st['fps']:g} fps")
                if st.get("pix_fmt"):
                    insp.kv("Pixel format", st["pix_fmt"])
                if st.get("layout") or st.get("channels"):
                    insp.kv("Channels", st.get("layout") or st.get("channels"))
                if st.get("sample_rate"):
                    try:
                        insp.kv("Sample rate",
                                f"{int(st['sample_rate']) / 1000:g} kHz")
                    except ValueError:
                        pass
                if st.get("bit_rate") and str(st["bit_rate"]).isdigit():
                    insp.kv("Bit rate", f"{int(st['bit_rate']) // 1000:,} kb/s")
            insp.section("Container")
            insp.kv("Format", info.get("format") or "—")
            if info.get("bit_rate") and str(info["bit_rate"]).isdigit():
                insp.kv("Bit rate", f"{int(info['bit_rate']) // 1000:,} kb/s")
            meta_fields = (
                ("title", "Title"), ("artist", "Artist"),
                ("album_artist", "Album artist"), ("album", "Album"),
                ("track", "Track"), ("disc", "Disc"),
                ("date", "Date"), ("genre", "Genre"),
                ("composer", "Composer"), ("publisher", "Label"),
                ("bpm", "BPM"), ("replaygain", "ReplayGain"),
                ("encoder", "Encoder"), ("comment", "Comment"),
            )
            if any(info.get(k) for k, _ in meta_fields):
                insp.section("Metadata")
                for key, label in meta_fields:
                    if info.get(key):
                        insp.kv(label, info[key])
            if chapters:
                insp.section("Chapters", str(len(chapters)))
                insp.symbols([
                    ("§", c.get("title") or f"Chapter {i + 1}",
                     self._clock(c.get("start")), 0, None)
                    for i, c in enumerate(chapters[:60])])
            if attachments:
                insp.section("Attachments", str(len(attachments)))
                insp.items([(None, a.get("filename") or a.get("codec") or "cover",
                             a.get("mimetype") or "", None)
                            for a in attachments[:20]])
            if data:
                n, st = data
                shell.status.set_parts(
                    [f"Track <b>{n}</b>",
                     html.escape(self._short_codec(st.get("codec"))),
                     html.escape(self._language(st.get("language")))],
                    [views.plural(len(attachments), "attachment")
                     if attachments else ""])

        tree.currentItemChanged.connect(lambda cur, _p: describe(cur))
        if first_track is not None:
            tree.setCurrentItem(first_track)
        describe(first_track)

    def _copy_media_meta(self, info: dict):
        lines = []
        for key, label in (
            ("title", "Title"), ("artist", "Artist"), ("album", "Album"),
            ("track", "Track"), ("date", "Date"), ("genre", "Genre"),
            ("format", "Format"),
        ):
            if info.get(key):
                lines.append(f"{label}: {info[key]}")
        if info.get("duration"):
            lines.append(f"Duration: {self._clock(info['duration'])}")
        QApplication.clipboard().setText("\n".join(lines))
        self._flash_title("Metadata copied")

    def show_text(self, path: str, modes=(), mode=None, on_mode=None):
        """Source view. modes/on_mode put a Formatted | Source switch in the
        stats bar, for the file types that also have a rendered view."""
        self._text_modes = (modes, mode, on_mode)
        self.show_message("Loading preview…")
        # Size the window now, not when the text lands. show_message() sizes
        # the panel for a short message, and a window that is mapped small
        # and resized a moment later can keep the small size on Wayland —
        # which is what made the first open of a text file look cramped.
        self._size_for_text()
        state = {"job": None, "shown": False}

        def on_frame(payload: bytes):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            try:
                doc = json.loads(payload)
                text = doc["text"]
                spans = doc.get("spans") or []
                styles = doc.get("styles") or []
            except (ValueError, TypeError, KeyError):
                log.warning("text worker sent a malformed payload: %s", path)
                return
            self._clear_widgets()
            self._show_text_widget(text, spans, styles, path=path, info=doc)
            state["shown"] = True

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            self._render_job = None
            if not state["shown"]:
                log.debug(
                    "text worker unavailable (%s) — reading in-process", error[:200]
                )
                self.show_text_direct(path)

        state["job"] = self._render_job = SandboxJob(
            self.pool, path,
            {
                "op": "text", "name": os.path.basename(path),
                "limit": TEXT_PREVIEW_LIMIT, "style": CODE_STYLE,
            },
            on_frame, on_done, self,
        )

    def show_text_direct(self, path: str):
        """The unhighlighted fallback: read the bytes here, off the event
        loop. No parser is involved (plain bytes, capped at 1 MiB), but a
        file on a stalled NFS or FUSE mount would freeze the window and the
        daemon socket with it."""

        def show(data: bytes, error: str):
            if path != self.current_path:
                return  # the user moved on while the read was in flight
            if error:
                self._clear_widgets()
                self.show_message(error)
                return
            truncated = len(data) > TEXT_PREVIEW_LIMIT
            text = data[:TEXT_PREVIEW_LIMIT].decode("utf-8", errors="replace")
            self._clear_widgets()
            self._show_text_widget(text, path=path,
                                   info={"truncated": truncated})

        # Every in-flight reader is held, not just the newest: previewing a
        # second file while the first is still blocked on a stalled mount
        # used to drop the only reference to a running reader.
        reader = FileReader(path, TEXT_PREVIEW_LIMIT + 1)
        reader.done.connect(show)
        reader.done.connect(lambda *_: self._text_readers.discard(reader))
        self._text_readers.add(reader)
        QThreadPool.globalInstance().start(reader.run)

    def _size_for_text(self):
        avail = self.screen_avail()
        self.set_panel_size(int(avail.width() * 0.5), int(avail.height() * 0.75))

    def _show_text_widget(self, text: str, spans=(), styles=(), path=None,
                          info=None):
        if path is None:
            # Text that is not a file of its own (an office document's
            # extracted words): the plain view, no stats to show.
            edit = QPlainTextEdit()
            edit.setReadOnly(True)
            edit.setPlainText(text)
            edit.setFrameShape(QFrame.NoFrame)
            if not self._word_wrap:
                edit.setLineWrapMode(QPlainTextEdit.NoWrap)
            self.content.addWidget(edit)
            self._size_for_text()
            return
        info = info or {}
        modes, mode, on_mode = getattr(self, "_text_modes", ((), None, None))
        self._text_modes = ((), None, None)
        stats = info.get("stats") or {}
        shell = self._make_shell(self._file_icon(path), modes, mode)
        if on_mode is not None:
            shell.mode_changed.connect(on_mode)
        edit = views.CodeView(self.theme)
        edit.setPlainText(text)
        if not self._word_wrap:
            edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        if spans and styles:
            self._paint_spans(edit, spans, styles)
        shell.set_body(edit)
        self._code_view = edit
        wrap = shell.bar.add_button("↵", "Wrap long lines", checkable=True,
                                    first=True)
        wrap.setChecked(self._word_wrap)
        wrap.toggled.connect(lambda on: on != self._word_wrap and self._toggle_wrap())
        self._wrap_btn = wrap

        try:
            st = os.stat(path)
        except OSError:
            st = None
        language = info.get("lexer") or self.mime_db.mimeTypeForFile(
            path).comment()
        lines = stats.get("lines", text.count("\n") + 1)
        shell.bar.set_stats([
            ("Language", language),
            ("Lines", f"{lines:,}"),
            ("Encoding", stats.get("encoding")),
            ("Line endings", stats.get("endings")),
            ("Size", views.human_size(st.st_size) if st else None),
        ])
        pending = getattr(self, "_pending_banner", None)
        self._pending_banner = None
        if pending and pending[0] == path:
            shell.banner.show_message(pending[1], "warn", pending[2])
        elif info.get("truncated"):
            shell.banner.show_message(
                f"Only the first {views.human_size(TEXT_PREVIEW_LIMIT)} is "
                "shown. Open the file to see the rest.", "info")

        insp = shell.inspector
        outline = [o for o in info.get("outline") or []
                   if isinstance(o, list) and len(o) == 4]
        if outline:
            levels = sorted({o[3] for o in outline if isinstance(o[3], int)})
            insp.section("Outline", views.plural(len(outline), "symbol"))
            insp.symbols([
                (str(kind)[:1], str(name), line,
                 levels.index(indent) if indent in levels else 0,
                 (lambda n=line: edit.go_to_line(n)))
                for kind, name, line, indent in outline[:400]
            ])
        insp.section("File")
        if stats.get("indent"):
            insp.kv("Indentation", stats["indent"])
        if stats.get("longest") is not None:
            insp.kv("Longest line", f"{stats['longest']:,} columns")
        if stats.get("comment_lines"):
            insp.kv("Comments", views.plural(stats["comment_lines"], "line"))
        if stats.get("blank_lines") is not None:
            insp.kv("Blank lines", f"{stats['blank_lines']:,}")
        if stats.get("words") is not None:
            insp.kv("Words", f"{stats['words']:,}")
        if st is not None:
            insp.kv("Modified", friendly_time(st.st_mtime))
        insp.section("Path")
        insp.field(path, self._flash_title)

        def where():
            cursor = edit.textCursor()
            shell.status.set_parts(
                [f"Line <b>{cursor.blockNumber() + 1:,}</b>, "
                 f"column {cursor.positionInBlock() + 1}"],
                [language or ""])

        edit.cursorPositionChanged.connect(where)
        where()
        edit.setFocus()

    @staticmethod
    def _paint_spans(edit, spans, styles):
        """Colour [start, length, style] ranges over the document.

        The offsets come from a worker and are applied to a document this
        process built, so they are checked rather than trusted: a bad index
        or a range past the end is skipped, not clamped into something that
        paints the wrong text.
        """
        formats = []
        for colour in styles:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(colour))
            formats.append(fmt)
        doc = edit.document()
        end = doc.characterCount() - 1
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        for span in spans:
            try:
                start, length, index = span
            except (TypeError, ValueError):
                continue
            if not 0 <= index < len(formats):
                continue
            if not 0 <= start < end or length <= 0 or start + length > end:
                continue
            cursor.setPosition(start)
            cursor.setPosition(start + length, QTextCursor.KeepAnchor)
            cursor.setCharFormat(formats[index])
        cursor.endEditBlock()

    # -------------------------------------------------------------- html
    # Rendered with QtWebEngine, hardened for untrusted files: JavaScript
    # and plugins off, every request outside file:/data: blocked before it
    # leaves the process (no phoning home), and an off-the-record profile
    # so nothing persists. Chromium's own multi-process sandbox still wraps
    # the renderer. The titlebar button flips to the plain source view;
    # QUICKVIEW_STRICT_SANDBOX=1 skips rendering entirely (code view only).

    def show_html(self, path: str):
        btn = self.titlebar.mode_btn
        btn.setVisible(True)
        if self._html_rendered:
            btn.setText("Code")
            self._show_html_rendered(path)
        else:
            btn.setVisible(False)  # the stats bar has the switch
            self.show_text(path, ("Rendered", "Source"), "Source",
                           lambda m: m == "Rendered" and self.toggle_mode())

    def toggle_mode(self):
        """The titlebar's second button: HTML rendered/source, office
        thumbnail/text. Which one it means depends on what is open."""
        path = self.current_path
        if not path:
            return
        mime = self.mime_db.mimeTypeForFile(path).name()
        ext = os.path.splitext(path)[1].lower()
        if mime in OFFICE_MIMES:
            self._office_text = not self._office_text
            cached = self._office_doc
            if self._office_text and cached and cached[0] == path:
                self._render_office(path, cached[1])  # no second decode
                return
        elif mime in MARKDOWN_MIMES or ext in MARKDOWN_EXTENSIONS:
            self._md_rendered = not self._md_rendered
        else:
            self._html_rendered = not self._html_rendered
        self._lock_panel_size = True
        self.show_file(path)

    def _ensure_web_profile(self):
        from PySide6.QtWebEngineCore import (
            QWebEngineProfile, QWebEngineSettings,
            QWebEngineUrlRequestInterceptor,
        )

        class LocalOnlyInterceptor(QWebEngineUrlRequestInterceptor):
            def interceptRequest(self, info):
                if info.requestUrl().scheme() not in ("file", "data"):
                    info.block(True)

        if self._web_profile is None:
            # One off-the-record profile for the daemon's lifetime, parented
            # to the window: pages (parented to their view) can never
            # outlive it, which a per-view profile can't guarantee — Qt
            # destroys siblings in creation order and warns "Expect
            # troubles!" when the profile goes first.
            self._web_profile = QWebEngineProfile(self)
            self._web_interceptor = LocalOnlyInterceptor(self._web_profile)
            self._web_profile.setUrlRequestInterceptor(self._web_interceptor)
            settings = self._web_profile.settings()
            for attr in (
                QWebEngineSettings.WebAttribute.JavascriptEnabled,
                QWebEngineSettings.WebAttribute.PluginsEnabled,
                QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,
            ):
                settings.setAttribute(attr, False)
        return self._web_profile

    def _show_html_rendered(self, path: str):
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        view = QWebEngineView()
        page = QWebEnginePage(self._ensure_web_profile(), view)
        view.setPage(page)
        view.load(QUrl.fromLocalFile(path))
        self.content.addWidget(view)
        avail = self.screen_avail()
        self.set_panel_size(int(avail.width() * 0.6), int(avail.height() * 0.8))

    # ------------------------------------------------------------- shells
    # The rich views (folder, archive, source, data) share one frame from
    # views.py: stats along the top, the view, an inspector on the right
    # that stays open or closed across files, a status line at the bottom.

    def _make_shell(self, icon: str, modes=(), mode=None, side=True):
        shell = views.Shell(self.theme, icon, modes, mode, side=side,
                            side_open=self._side_open)
        shell.side_toggled.connect(lambda on: setattr(self, "_side_open", on))
        self._shell = shell
        self.content.addWidget(shell)
        avail = self.screen_avail()
        self.set_panel_size(max(900, int(avail.width() * 0.6)),
                            max(600, int(avail.height() * 0.78)))
        return shell

    def _file_icon(self, name: str, is_dir: bool = False) -> QIcon:
        if is_dir:
            return self.icon_provider.icon(QFileIconProvider.IconType.Folder)
        mime = self.mime_db.mimeTypeForFile(name, QMimeDatabase.MatchExtension)
        icon = QIcon.fromTheme(mime.iconName())
        if icon.isNull():
            icon = QIcon.fromTheme(mime.genericIconName())
        if icon.isNull():
            icon = QIcon.fromTheme("text-x-generic")
        return icon

    # ------------------------------------------------------------- folders

    FOLDER_MAX_LISTED = 5000

    def show_folder(self, path: str):
        entries, hidden = [], 0
        try:
            with os.scandir(path) as it:
                for entry in it:
                    if entry.name.startswith("."):
                        hidden += 1
                        continue
                    try:
                        is_dir = entry.is_dir()
                        st = entry.stat()
                    except OSError:
                        is_dir, st = False, None
                    entries.append((entry.name, is_dir,
                                    st.st_size if st and not is_dir else None,
                                    st.st_mtime if st else 0))
        except OSError as exc:
            self.show_message(str(exc))
            return
        entries.sort(key=lambda e: (not e[1], e[0].lower()))
        listed = entries[:self.FOLDER_MAX_LISTED]
        folders = sum(1 for e in entries if e[1])
        files = len(entries) - folders

        kinds = {}
        for name, is_dir, _size, _mtime in entries:
            ext = os.path.splitext(name)[1].lstrip(".").upper()
            if not is_dir and ext and len(ext) <= 5:
                kinds[ext] = kinds.get(ext, 0) + 1
        top_kinds = ", ".join(k for k, _n in sorted(
            kinds.items(), key=lambda kv: -kv[1])[:3])
        try:
            modified = friendly_time(os.stat(path).st_mtime)
        except OSError:
            modified = ""

        shell = self._make_shell(self._file_icon(path, True),
                                 ("Grid", "List", "Tree"),
                                 self._folder_mode)
        stats = [("Items", f"{len(entries):,}"), ("Folders", f"{folders:,}"),
                 ("Size", "…"), ("Kinds", top_kinds or "—"),
                 ("Modified", modified)]
        shell.bar.set_stats(stats)
        shell.mode_changed.connect(lambda m: self._set_folder_mode(path, m))

        status_left = [f"<b>{len(entries):,}</b> items",
                       views.plural(folders, "folder")]
        if hidden:
            status_left.append(f"{views.plural(hidden, 'hidden item')} not listed")
        if len(entries) > len(listed):
            status_left.append(f"first {len(listed):,} listed")
        shell.status.set_parts(status_left, [])

        self._folder_entries = (path, listed, stats, status_left)
        self._build_folder_body(path)
        self._folder_inspector(path, None)

        scanner = FolderScanner(path)
        scanner.done.connect(self._folder_scanned)
        self._folder_scan = scanner
        QThreadPool.globalInstance().start(scanner.run)

    def _set_folder_mode(self, path: str, mode: str):
        self._folder_mode = mode
        if self.current_path == path and self._shell is not None:
            self._build_folder_body(path)

    def _build_folder_body(self, path: str):
        _p, listed, _stats, _left = self._folder_entries
        shell = self._shell
        if self._thumb_job is not None:
            self._thumb_job.cancel()
            self._thumb_job = None
        back = self._folder_return_name()
        if self._folder_mode in ("List", "Tree"):
            is_tree = self._folder_mode == "Tree"
            view = QTreeWidget()
            view.setColumnCount(4)
            view.setHeaderLabels(["Name", "Size", "Kind", "Modified"])
            view.setRootIsDecorated(is_tree)
            view.setUniformRowHeights(True)
            view.setAnimated(False)
            view.setFrameShape(QFrame.NoFrame)
            header = view.header()
            header.setStretchLastSection(False)
            header.setSectionResizeMode(0, QHeaderView.Stretch)
            for col in (1, 2, 3):
                header.setSectionResizeMode(col, QHeaderView.ResizeToContents)

            def add_entries(parent, base_path, items_list):
                for name, is_dir, size, mtime in items_list:
                    kind = "Folder" if is_dir else self.mime_db.mimeTypeForFile(
                        name, QMimeDatabase.MatchExtension).comment()
                    item = views.SortItem(parent, [
                        name, views.human_size(size) if size is not None else "",
                        kind, friendly_time(mtime) if mtime else ""])
                    item.setData(0, views.DIR_ROLE, is_dir)
                    item.setData(1, views.SORT_ROLE, size or 0)
                    item.setData(2, views.SORT_ROLE, kind.lower())
                    item.setData(3, views.SORT_ROLE, mtime or 0)
                    item.setIcon(0, self._file_icon(name, is_dir))
                    full = os.path.join(base_path, name)
                    item.setData(0, Qt.UserRole, full)
                    item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                    item.setForeground(2, QColor(self.theme["text_faint"]))
                    item.setForeground(3, QColor(self.theme["text_faint"]))
                    if is_tree and is_dir:
                        placeholder = QTreeWidgetItem(item, [""])
                        placeholder.setData(0, Qt.UserRole, None)
                    if parent is view and name == back:
                        view.setCurrentItem(item)

            add_entries(view, path, listed)
            if is_tree:
                def expand_dir(item):
                    if item.childCount() != 1 or item.child(0).data(0, Qt.UserRole) is not None:
                        return
                    item.takeChild(0)
                    subpath = item.data(0, Qt.UserRole)
                    if not subpath or not os.path.isdir(subpath):
                        return
                    sub_entries = []
                    try:
                        with os.scandir(subpath) as it:
                            for entry in it:
                                if entry.name.startswith("."):
                                    continue
                                try:
                                    d = entry.is_dir(follow_symlinks=False)
                                    st = entry.stat(follow_symlinks=False)
                                except OSError:
                                    d, st = False, None
                                sub_entries.append((
                                    entry.name, d,
                                    st.st_size if st and not d else None,
                                    st.st_mtime if st else 0))
                                if len(sub_entries) >= 500:
                                    break
                    except OSError:
                        return
                    sub_entries.sort(key=lambda e: (not e[1], e[0].lower()))
                    add_entries(item, subpath, sub_entries)

                view.itemExpanded.connect(expand_dir)

            view.setSortingEnabled(True)
            view.sortItems(0, Qt.AscendingOrder)
            view.itemDoubleClicked.connect(
                lambda item, _c: (
                    None if (is_tree and item.data(0, views.DIR_ROLE))
                    else self._open_folder_child(item.data(0, Qt.UserRole))))
        else:
            view = QListWidget()
            view.setViewMode(QListWidget.IconMode)
            view.setResizeMode(QListWidget.Adjust)
            view.setMovement(QListWidget.Static)
            view.setUniformItemSizes(True)
            view.setWordWrap(True)
            view.setIconSize(QSize(112, 112))
            view.setGridSize(QSize(136, 148))
            view.setStyleSheet(
                "QListView { padding: 8px; }"
                "QListView::item { border-radius: 8px; }")
            view.setFrameShape(QFrame.NoFrame)
            view.setTextElideMode(Qt.ElideMiddle)
            images = []
            for name, is_dir, size, mtime in listed:
                item = QListWidgetItem(self._file_icon(name, is_dir), name)
                item.setData(Qt.UserRole, os.path.join(path, name))
                item.setToolTip(name)
                view.addItem(item)
                if name == back:
                    view.setCurrentItem(item)
                if not is_dir and _guess_mime(name).startswith("image/"):
                    images.append((name, item))
            view.itemDoubleClicked.connect(
                lambda item: self._open_folder_child(item.data(Qt.UserRole)))
            self._load_folder_thumbs(path, images, view)
        shell.set_body(view)
        if view.currentItem() is None and (
            view.topLevelItemCount() if isinstance(view, QTreeWidget)
            else view.count()
        ):
            view.setCurrentItem(view.topLevelItem(0) if isinstance(
                view, QTreeWidget) else view.item(0))
        elif view.currentItem() is not None:
            view.scrollToItem(view.currentItem())
        self._folder_view = view
        view.setFocus()

    def _folder_item_path(self, item):
        if item is None:
            return None
        if isinstance(item, QTreeWidgetItem):
            return item.data(0, Qt.UserRole)
        return item.data(Qt.UserRole)

    def _folder_return_name(self):
        back = getattr(self, "_folder_select", None)
        self._folder_select = None
        return back

    def _open_folder_child(self, target):
        if not target:
            return
        self._folder_back = os.path.dirname(target)
        self._lock_panel_size = True
        self.selection = [target]
        self.sel_index = 0
        self.show_file(target)

    def _thumb_icon(self, img: QImage) -> QIcon:
        """A thumbnail centred on a square, rounded canvas."""
        side = 112
        dpr = self.devicePixelRatioF() or 1.0
        canvas = QPixmap(int(side * dpr), int(side * dpr))
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(Qt.transparent)
        pix = QPixmap.fromImage(img).scaled(
            int(side * dpr), int(side * dpr), Qt.KeepAspectRatio,
            Qt.SmoothTransformation)
        pix.setDevicePixelRatio(dpr)
        w, h = pix.width() / dpr, pix.height() / dpr
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.Antialiasing)
        from PySide6.QtGui import QPainterPath
        clip = QPainterPath()
        x, y = (side - w) / 2, (side - h) / 2
        clip.addRoundedRect(x, y, w, h, 6, 6)
        painter.setClipPath(clip)
        painter.drawPixmap(int(x), int(y), pix)
        painter.end()
        return QIcon(canvas)

    def _load_folder_thumbs(self, path: str, images: list, view):
        """Cached thumbnails at once; the rest from one jailed batch."""
        size = int(112 * max(self.devicePixelRatioF(), 1.0))
        missing = []
        for name, item in images[:240]:
            full = os.path.join(path, name)
            try:
                key = cache_key(full, os.stat(full), size, size, "thumb")
            except OSError:
                continue
            data = cache_read(key)
            img = QImage.fromData(data) if data else QImage()
            if not img.isNull():
                item.setIcon(self._thumb_icon(img))
            else:
                missing.append((name, item, key))
        if not missing:
            return
        state = {"i": 0, "job": None}

        def on_frame(payload: bytes):
            if self._thumb_job is not state["job"] or self._folder_view is not view:
                return
            i = state["i"]
            state["i"] += 1
            if i >= len(missing) or payload == b"\0":
                return
            _name, item, key = missing[i]
            img = QImage.fromData(payload)
            if img.isNull():
                return
            cache_write(key, payload)
            item.setIcon(self._thumb_icon(img))

        def on_done(ok: bool, error: str):
            if self._thumb_job is state["job"]:
                self._thumb_job = None
            if not ok:
                log.debug("folder thumbnails: %s", error[:200])

        state["job"] = self._thumb_job = SandboxJob(
            self.pool, path,
            {"op": "thumbs", "names": [m[0] for m in missing], "size": size},
            on_frame, on_done, self,
        )

    def _folder_scanned(self, result: dict):
        if result.get("path") != self.current_path or self._shell is None:
            return
        self._folder_scan = None
        path, _listed, stats, left = self._folder_entries
        size = views.human_size(result["total"])
        if not result["complete"]:
            size = "over " + size
        stats = [(c, size if c == "Size" else v) for c, v in stats]
        self._shell.bar.set_stats(stats)
        right = [f"<b>{size}</b> in total"]
        if result["folders"]:
            right.insert(0, f"{result['files']:,} files in "
                         f"{views.plural(result['folders'], 'folder')}")
        self._shell.status.set_parts(left, right)
        self._folder_inspector(path, result)

    def _folder_inspector(self, path: str, scan):
        insp = self._shell.inspector
        insp.clear()
        _p, listed, _stats, _left = self._folder_entries
        if scan is None:
            insp.section("What's inside", "counting…")
            by_cat = {}
            for name, is_dir, size, _m in listed:
                cat = views.category_of(name, _guess_mime(name), is_dir)
                s, n = by_cat.get(cat, (0, 0))
                by_cat[cat] = (s + (size or 0), n + 1)
        else:
            note = "by size" if scan["complete"] else "by size, partial"
            insp.section("What's inside", note)
            by_cat = scan["by_cat"]
        rows = []
        for cat, colour in views.CATEGORIES:
            if cat in by_cat:
                size, count = by_cat[cat]
                shown = (views.human_size(size) if size
                         else views.plural(count, "item"))
                rows.append((f"{cat}  ·  {count:,}", size or count, shown, colour))
        rows.sort(key=lambda r: -r[1])
        if rows:
            insp.stack(rows)
        else:
            insp.note("This folder is empty.")

        def opener(full):
            # A file deeper down opens with back pointing at its own folder.
            return lambda: self._open_folder_child(full)

        if scan is not None and scan["largest"]:
            insp.section("Largest", "files only")
            insp.items([
                (self._file_icon(p), os.path.relpath(p, path),
                 views.human_size(size), opener(p))
                for size, p in scan["largest"]
            ])
        if scan is not None and scan["newest"]:
            insp.section("Newest")
            insp.items([
                (self._file_icon(p), os.path.relpath(p, path),
                 friendly_time(ts).replace("Today, ", ""), opener(p))
                for ts, p in scan["newest"]
            ])
        insp.section("Folder")
        insp.field(path, self._flash_title)

    # ------------------------------------------------------------ archives
    # A listing, not an extraction: the worker reads headers only, so an
    # archive that expands to terabytes costs nothing. zip and tar go through
    # the standard library; rar, 7z and the rest through bsdtar/7z/unrar,
    # which read the archive from /dev/fd — the jail has the descriptor and
    # no filesystem to find a path in.

    def show_archive(self, path: str, mime: str):
        self.show_message("Loading preview…")
        state = {"job": None, "shown": False}

        def on_frame(payload: bytes):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            try:
                listing = json.loads(payload)
                entries = listing["entries"]
            except (ValueError, TypeError, KeyError):
                log.warning("archive worker sent a malformed listing: %s", path)
                return
            self._clear_widgets()
            self._show_archive_widget(path, listing, entries)
            state["shown"] = True

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            self._render_job = None
            if not state["shown"]:
                # Encrypted, corrupt, or a format nothing here can list.
                log.debug("no listing for %s (%s)", path, error[:200])
                self._clear_widgets()
                self.show_fallback(path, mime)

        state["job"] = self._render_job = SandboxJob(
            self.pool, path,
            {"op": "archive", "name": os.path.basename(path)},
            on_frame, on_done, self,
        )

    ARCHIVE_RATIO_WARN = 100        # expanded : packed, per member
    ARCHIVE_RATIO_MIN_SIZE = 1 << 20  # ...and only past a size worth noting

    def _show_archive_widget(self, path: str, listing: dict, entries: list):
        """Stats, a tree (or flat list) of members, and an inspector."""
        rows = []
        for entry in entries:
            if not isinstance(entry, (list, tuple)) or not entry:
                continue
            name = entry[0]
            if not isinstance(name, str) or not name.strip("/"):
                continue
            size = entry[1] if len(entry) > 1 and isinstance(entry[1], int) else None
            is_dir = bool(entry[2]) if len(entry) > 2 else name.endswith("/")
            packed = entry[3] if len(entry) > 3 and isinstance(entry[3], int) else None
            enc = bool(entry[4]) if len(entry) > 4 else False
            rows.append((name, size, is_dir, packed, enc))
        try:
            archive_size = os.path.getsize(path)
        except OSError:
            archive_size = 0
        solid = bool(listing.get("solid"))
        has_packed = not solid and any(
            r[3] is not None for r in rows if not r[2])
        files = [r for r in rows if not r[2]]
        total = listing.get("total") or sum(r[1] or 0 for r in files)
        exact = listing.get("count_exact", True)
        encrypted = sum(1 for r in files if r[4])
        unusual = []
        if has_packed:
            for name, size, _d, packed, _e in files:
                if (size and packed and size >= self.ARCHIVE_RATIO_MIN_SIZE
                        and size / packed >= self.ARCHIVE_RATIO_WARN):
                    unusual.append((name, size, packed))
        unusual.sort(key=lambda u: -u[1] / u[2])
        self._archive_data = {
            "path": path, "rows": rows, "has_packed": has_packed,
            "unusual": {u[0] for u in unusual},
        }

        mime = self.mime_db.mimeTypeForFile(path)
        icon = QIcon.fromTheme(mime.iconName())
        if icon.isNull():
            icon = QIcon.fromTheme("package-x-generic")
        shell = self._make_shell(icon, ("Tree", "Flat list"),
                                 getattr(self, "_archive_mode", "Tree"))
        count = listing.get("count", len(rows))
        fmt = listing.get("format") or os.path.splitext(path)[1].lstrip(".").upper()
        shell.bar.set_stats([
            ("Items", f"{count:,}" if exact else f"{count:,}+"),
            ("Packed", views.human_size(archive_size)),
            ("Expanded", (views.human_size(total) if exact
                          else "over " + views.human_size(total))),
            ("Encrypted", views.plural(encrypted, "entry") if encrypted else None,
             self.theme["warn"]),
            ("Format", fmt),
        ])
        if unusual:
            name, size, packed = unusual[0]
            shell.banner.show_message(
                f"{os.path.basename(name)} expands to {views.human_size(size)} "
                f"from {views.human_size(packed)} ({size / packed:,.0f} : 1). "
                "Files like this can fill a disk when extracted. "
                "Previews never extract anything.",
                "warn", f"{len(unusual) - 1} more" if len(unusual) > 1 else "")
        elif total and archive_size and total / archive_size >= self.ARCHIVE_RATIO_WARN \
                and total >= 100 * self.ARCHIVE_RATIO_MIN_SIZE:
            shell.banner.show_message(
                f"This archive expands to {views.human_size(total)} from "
                f"{views.human_size(archive_size)} "
                f"({total / archive_size:,.0f} : 1). Previews never extract "
                "anything.", "warn")
        shell.mode_changed.connect(self._set_archive_mode)

        left = [f"<b>{count:,}</b> items"]
        if encrypted:
            left.append(f"{encrypted:,} encrypted")
        if unusual:
            left.append(views.plural(len(unusual), "unusual ratio"))
        if listing.get("truncated"):
            left.append(f"first {len(rows):,} listed")
        right = [f"<b>{views.human_size(total)}</b> expanded"]
        if archive_size and total:
            saved = max(0.0, 1 - archive_size / total) * 100
            right.append(f"{views.human_size(archive_size)} packed")
            right.append(f"<b>{saved:.1f}%</b> saved")
        shell.status.set_parts(left, right)

        insp = shell.inspector
        insp.section("Expanded size")
        sub = f"from {views.human_size(archive_size)} packed"
        if archive_size and total and total > archive_size:
            sub += f", {(1 - archive_size / total) * 100:.1f}% saved"
        insp.big(views.human_size(total) or "0 bytes", sub)
        by_cat = {}
        for name, size, _d, packed, _e in files:
            cat = views.category_of(name, _guess_mime(name))
            amount = (packed if has_packed and packed is not None else size) or 0
            a, n = by_cat.get(cat, (0, 0))
            by_cat[cat] = (a + amount, n + 1)
        if by_cat:
            insp.section("What's inside",
                         "by packed size" if has_packed else "by size")
            insp.stack(sorted(
                [(f"{cat}  ·  {by_cat[cat][1]:,}", by_cat[cat][0] or by_cat[cat][1],
                  views.human_size(by_cat[cat][0]), colour)
                 for cat, colour in views.CATEGORIES if cat in by_cat],
                key=lambda r: -r[1]))
        insp.section("Archive")
        insp.kv("Format", ", ".join(x for x in (fmt, listing.get("method")) if x))
        if solid:
            insp.kv("Solid", "Yes")
        if "zip64" in listing:
            insp.kv("ZIP64", "Yes" if listing["zip64"] else "No")
        insp.kv("Entries", f"{count:,}" if exact else f"{count:,}+")
        insp.kv("Files", f"{len(files):,}")
        if encrypted:
            insp.kv("Encrypted", f"{encrypted:,}", self.theme["warn"])
        if listing.get("comment"):
            insp.kv("Comment", listing["comment"].strip())
        insp.kv("Read with", listing.get("tool") or "—")
        insp.card("Double-click or press Enter on a file to preview it. "
                  "Only that file is read, into a private temporary copy; "
                  "nothing is extracted next to the archive.")
        self._build_archive_body()

    def _set_archive_mode(self, mode: str):
        self._archive_mode = mode
        data = getattr(self, "_archive_data", None)
        if data and data["path"] == self.current_path and self._shell is not None:
            self._build_archive_body()

    def _build_archive_body(self):
        data = self._archive_data
        path, rows, has_packed = data["path"], data["rows"], data["has_packed"]
        flat = getattr(self, "_archive_mode", "Tree") == "Flat list"
        tree = QTreeWidget()
        tree.setColumnCount(4)
        tree.setHeaderLabels(["Name", "Size", "Packed", "Saved"])
        tree.setFrameShape(QFrame.NoFrame)
        tree.setUniformRowHeights(True)
        tree.setAnimated(False)
        tree.setRootIsDecorated(not flat)
        tree.setItemDelegateForColumn(3, views.MeterDelegate(self.theme, tree))
        header = tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.resizeSection(3, 170)
        if not has_packed:
            tree.setColumnHidden(2, True)
            tree.setColumnHidden(3, True)

        folder_icon = self.icon_provider.icon(QFileIconProvider.IconType.Folder)
        lock = QIcon.fromTheme("object-locked")
        SIZE, PACKED = Qt.UserRole + 3, Qt.UserRole + 4
        nodes = {}

        def folder(parts: tuple):
            if not parts or flat:
                return tree.invisibleRootItem()
            key = "/".join(parts)
            node = nodes.get(key)
            if node is None:
                node = views.SortItem(folder(parts[:-1]), [parts[-1]])
                node.setIcon(0, folder_icon)
                node.setData(0, views.DIR_ROLE, True)
                node.setData(0, SIZE, 0)
                node.setData(0, PACKED, 0)
                nodes[key] = node
            return node

        for name, size, is_dir, packed, enc in rows:
            parts = tuple(p for p in name.split("/") if p not in ("", "."))
            if not parts:
                continue
            if is_dir:
                if not flat:
                    folder(parts)
                continue
            if not flat and "/".join(parts) in nodes:
                continue
            label = "/".join(parts) if flat else parts[-1]
            item = views.SortItem(folder(parts[:-1]), [label])
            item.setData(0, Qt.UserRole, name)
            item.setData(0, SIZE, size or 0)
            item.setData(0, PACKED, packed if packed is not None else (size or 0))
            item.setIcon(0, lock if enc and not lock.isNull()
                         else self._file_icon(parts[-1]))
            if enc:
                item.setToolTip(0, "Encrypted")
                item.setForeground(0, QColor(self.theme["warn"]))
            if size is None:
                item.setData(0, SIZE, None)
        for key, node in nodes.items():
            parent = node.parent() or tree.invisibleRootItem()
            for i in reversed(range(parent.childCount())):
                twin = parent.child(i)
                if twin is not node and twin.text(0) == node.text(0) and (
                    twin.data(0, Qt.UserRole)
                    and twin.data(0, Qt.UserRole).strip("/") == key
                ):
                    parent.takeChild(i)

        unusual = data["unusual"]

        def fill(item) -> tuple:
            if item.childCount():
                size = packed = 0
                known = True
                for i in range(item.childCount()):
                    s_, p_, k_ = fill(item.child(i))
                    size += s_
                    packed += p_
                    known = known and k_
                item.setData(0, SIZE, size)
                item.setData(0, PACKED, packed)
                item.setToolTip(0, f"{item.childCount()} items")
            size = item.data(0, SIZE)
            packed = item.data(0, PACKED)
            known = size is not None
            item.setData(1, views.SORT_ROLE, size or 0)
            item.setData(2, views.SORT_ROLE, packed or 0)
            if size:
                item.setData(3, views.SORT_ROLE, 1 - (packed or 0) / size)
            item.setText(1, views.human_size(size) if known else "")
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            if has_packed and known:
                item.setText(2, views.human_size(packed))
                item.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
                item.setForeground(2, QColor(self.theme["text_faint"]))
                if size:
                    saved = 1 - packed / size
                    name = item.data(0, Qt.UserRole)
                    if name in unusual:
                        item.setText(3, f"{size / max(packed, 1):,.0f} : 1")
                        item.setData(3, views.WARN_ROLE, True)
                        item.setData(3, views.FRACTION_ROLE, 1.0)
                        for col in (0, 1):
                            item.setForeground(col, QColor(self.theme["warn"]))
                    elif saved <= 0 and not item.childCount():
                        item.setText(3, "Stored")
                        item.setData(3, views.FRACTION_ROLE, 0.0)
                    else:
                        pct = max(saved, 0) * 100
                        item.setText(3, f"{pct:.1f}%" if 99 < pct < 100 else f"{pct:.0f}%")
                        item.setData(3, views.FRACTION_ROLE, max(saved, 0))
            return size or 0, packed or 0, known

        root = tree.invisibleRootItem()
        for i in range(root.childCount()):
            fill(root.child(i))
        tree.setSortingEnabled(True)
        tree.sortItems(0, Qt.AscendingOrder)
        if len(rows) <= 200 and not flat:
            tree.expandAll()
        # Enter reaches open_externally (a window shortcut outranks the
        # tree); a double-click arrives here. Folders expand on their own.
        tree.itemDoubleClicked.connect(lambda item, _col: self._open_member(item))
        if tree.topLevelItemCount():
            tree.setCurrentItem(tree.topLevelItem(0))
        self._shell.set_body(tree)
        self._archive_tree = tree
        # Back from a member lands on the entry it was opened from.
        back = self._archive_return
        self._archive_return = None
        if back and back[0] == path:
            for item in self._iter_tree(tree):
                if item.data(0, Qt.UserRole) == back[1]:
                    tree.setCurrentItem(item)
                    tree.scrollToItem(item)
                    break
        tree.setFocus()

    @staticmethod
    def _iter_tree(tree):
        stack = [tree.invisibleRootItem()]
        while stack:
            node = stack.pop()
            for i in range(node.childCount()):
                child = node.child(i)
                yield child
                stack.append(child)

    # ------------------------------------------------------------- options
    # The titlebar's ⋯ menu. Built fresh on every open from what is showing
    # (current_kind), so it never offers an action the view cannot do.

    def show_options_menu(self):
        path = self.current_path
        if not path or self.current_kind in (None, "missing"):
            return
        kind = self.current_kind
        menu = QMenu(self)
        add = menu.addAction

        # The view's own actions first.
        if kind in ("markdown", "html", "json", "csv"):
            rendered = {"markdown": self._md_rendered,
                        "html": self._html_rendered,
                        "json": self._json_mode != "Source",
                        "csv": self._csv_mode != "Source"}[kind]
            add("Show Source" if rendered else "Show Rendered",
                self._toggle_source_if_any).setShortcut(
                    QKeySequence(Qt.CTRL | Qt.Key_U))
        if kind == "office":
            add("Show Pages" if self._office_text else "Show Text",
                self.toggle_mode)
        if kind in ("pdf", "epub") and self._find_bar is not None:
            add("Find…", self.open_find).setShortcut(
                QKeySequence(Qt.CTRL | Qt.Key_F))
        if self._toc_entries:
            toc = add("Contents Sidebar", self.toggle_toc)
            toc.setCheckable(True)
            toc.setChecked(self.titlebar.toc_btn.isChecked())
        edit = self._text_view()
        if edit is not None:
            wrap = add("Wrap Long Lines", self._toggle_wrap)
            wrap.setCheckable(True)
            wrap.setChecked(self._word_wrap)
        if kind == "archive":
            tree = self._archive_tree
            item = tree.currentItem() if tree is not None else None
            if item is not None and item.data(0, Qt.UserRole):
                add(f"Preview “{item.text(0)}”",
                    lambda: self._open_member(item))
            if tree is not None:
                add("Expand All", tree.expandAll)
                add("Collapse All", tree.collapseAll)
        if kind in ("video", "audio") and getattr(self, "_media_controls", None):
            mc = self._media_controls
            st_m = mc["state"]
            add("Pause" if st_m["playing"] else "Play", mc["toggle"])
            loop_act = add("Loop", mc["toggle_loop"])
            loop_act.setCheckable(True)
            loop_act.setChecked(st_m["loop"])
            mute_act = add("Unmute" if st_m["muted"] else "Mute",
                           mc["toggle_mute"])
            mute_act.setCheckable(True)
            mute_act.setChecked(st_m["muted"])
            spd = menu.addMenu("Playback Speed")
            for rate in PLAYBACK_RATES:
                r_act = spd.addAction(f"{rate:g}×")
                r_act.setCheckable(True)
                r_act.setChecked(st_m["rate"] == rate)
                r_act.triggered.connect(
                    lambda _=False, r=rate: mc["set_rate"](r))
            if mc.get("info"):
                add("Copy Metadata", lambda: self._copy_media_meta(mc["info"]))
        if self._member_of.get(path):
            add("Back to Archive", self.back_to_archive).setShortcut(
                QKeySequence(Qt.Key_Backspace))
        if not menu.isEmpty():
            menu.addSeparator()

        # Things to do with the file.
        add("Open", self.open_externally).setShortcut(QKeySequence(Qt.Key_Return))
        apps = self._apps_for(path)
        if apps:
            sub = menu.addMenu("Open With")
            for name, icon, argv in apps:
                action = sub.addAction(QIcon.fromTheme(icon), name)
                action.triggered.connect(
                    lambda _=False, a=argv: self._launch(a, path))
        is_member = path in self._member_of
        if kind in ("text", "markdown", "html", "json", "csv") and not is_member:
            editor = self._text_editor()
            if editor:
                add("Edit in Text Editor",
                    lambda: self._launch([editor, "%f"], path))
        if kind == "archive" and shutil.which("ark"):
            folder = os.path.dirname(path)
            add("Extract Here", lambda: self._launch(
                ["ark", "--batch", "--autosubfolder",
                 "--destination", folder, "%f"], path))
            add("Extract To…", lambda: self._launch(
                ["ark", "--dialog", "%f"], path))
        if (kind == "image" and not is_member
                and shutil.which("plasma-apply-wallpaperimage")):
            add("Set as Wallpaper", lambda: self._launch(
                ["plasma-apply-wallpaperimage", "%f"], path, dismiss=False,
                note="Wallpaper set"))
        menu.addSeparator()

        if kind in ("text", "markdown", "html", "json", "csv"):
            add("Copy Contents", lambda: self._copy_contents(path))
        if kind == "image":
            add("Copy Image", lambda: self._copy_image(path))
        add("Copy File", lambda: self._copy_file(path))
        add("Copy Path", lambda: self._copy_text(path, "Path copied"))
        menu.addSeparator()

        # Where it lives. A member's copy lives in tmpfs, which is no
        # place to send anyone, so these point at the archive instead.
        real = self._member_of.get(path, (path,))[0]
        if shutil.which("dolphin"):
            add("Show in File Manager", lambda: self._launch(
                ["dolphin", "--select", "%f"], real))
        elif kind != "folder":
            add("Show in File Manager", lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(os.path.dirname(real))))
        terminal = next((t for t in ("konsole", "ghostty", "kitty")
                         if shutil.which(t)), None)
        if terminal:
            here = real if os.path.isdir(real) else os.path.dirname(real)
            argv = {"konsole": ["konsole", "--workdir", here],
                    "ghostty": ["ghostty", f"--working-directory={here}"],
                    "kitty": ["kitty", "--directory", here]}[terminal]
            add("Open Terminal Here", lambda: self._launch(argv, real))

        btn = self.titlebar.menu_btn
        menu.exec(btn.mapToGlobal(QPoint(btn.width() - menu.sizeHint().width(),
                                         btn.height() + 4)))

    def _toggle_source_if_any(self):
        path = self.current_path
        if self.current_kind in ("markdown", "html"):
            self.toggle_mode()
        elif self.current_kind == "json" and path:
            self._set_json_mode(path, "Tree" if self._json_mode == "Source"
                                else "Source")
        elif self.current_kind == "csv" and path:
            self._set_csv_mode(path, "Table" if self._csv_mode == "Source"
                               else "Source")

    def _text_view(self):
        view = getattr(self, "_code_view", None)
        if view is not None and self._shell is not None and view.isVisible():
            return view
        widget = self.content.currentWidget()
        return widget if isinstance(widget, QPlainTextEdit) and (
            self.current_kind in ("text", "markdown", "html", "json", "csv")
        ) else None

    def _toggle_wrap(self):
        self._word_wrap = not self._word_wrap
        btn = getattr(self, "_wrap_btn", None)
        if btn is not None and self._shell is not None:
            try:
                btn.setChecked(self._word_wrap)
            except RuntimeError:
                pass  # the shell it belonged to is gone
        edit = self._text_view()
        if edit is not None:
            edit.setLineWrapMode(
                QPlainTextEdit.WidgetWidth if self._word_wrap
                else QPlainTextEdit.NoWrap
            )

    def _flash_title(self, note: str):
        """A short confirmation in the title, then the title back."""
        label = self.titlebar.title
        before = label.text()
        label.setText(note)
        path = self.current_path
        QTimer.singleShot(1400, lambda: (
            label.setText(before) if self.current_path == path
            and label.text() == note else None))

    def _launch(self, argv: list, path: str, dismiss: bool = True,
                note: str = None):
        """Start an external program detached, %f standing for the file."""
        from PySide6.QtCore import QProcess

        if "%f" in argv:
            self._keep_member(path)
        args = [path if a == "%f" else a for a in argv]
        ok, _pid = QProcess.startDetached(args[0], args[1:],
                                          os.path.dirname(path) or "/")
        if not ok:
            self._flash_title(f"Could not start {args[0]}")
            return
        if note:
            self._flash_title(note)
        if dismiss:
            self.dismiss(f"launched {os.path.basename(args[0])}")

    def _copy_text(self, text: str, note: str):
        QApplication.clipboard().setText(text)
        self._flash_title(note)

    def _copy_file(self, path: str):
        """The file itself, the way a file manager copies it: paste into
        Dolphin to get a copy, into a chat to attach it."""
        from PySide6.QtCore import QMimeData

        self._keep_member(path)
        data = QMimeData()
        url = QUrl.fromLocalFile(path)
        data.setUrls([url])
        data.setData("x-special/gnome-copied-files",
                     b"copy\n" + url.toEncoded())
        QApplication.clipboard().setMimeData(data)
        self._flash_title("File copied")

    def _copy_image(self, path: str):
        """The image's own bytes under its own type, plus the file URL.

        No decode here: the daemon does not parse image formats (that is
        the jail's job), and apps that take a paste read PNG/JPEG bytes
        themselves.
        """
        from PySide6.QtCore import QMimeData

        mime = self.mime_db.mimeTypeForFile(path).name()
        try:
            if os.path.getsize(path) > 64 * 1024 * 1024:
                raise OSError("too large to copy as an image")
            with open(path, "rb") as fh:
                payload = fh.read()
        except OSError as exc:
            self._flash_title(str(exc))
            return
        data = QMimeData()
        data.setData(mime, payload)
        data.setUrls([QUrl.fromLocalFile(path)])
        QApplication.clipboard().setMimeData(data)
        self._flash_title("Image copied")

    def _copy_contents(self, path: str):
        try:
            with open(path, "rb") as fh:
                data = fh.read(TEXT_PREVIEW_LIMIT + 1)
        except OSError as exc:
            self._flash_title(str(exc))
            return
        if len(data) > TEXT_PREVIEW_LIMIT:
            self._flash_title("Too large to copy")
            return
        QApplication.clipboard().setText(data.decode("utf-8", errors="replace"))
        self._flash_title("Contents copied")

    @staticmethod
    def _text_editor():
        for name in (os.environ.get("QUICKVIEW_EDITOR"), "kate", "kwrite",
                     "code", "zeditor", "zed", "gnome-text-editor"):
            if name and shutil.which(name):
                return name
        return None

    def _apps_for(self, path: str) -> list:
        """[(name, icon, argv)] of installed apps that open this type.

        Read from the desktop entries directly — a few hundred small files,
        read only when the menu opens. The default application is first.
        """
        import configparser
        import shlex

        mime = self.mime_db.mimeTypeForFile(path)
        wanted = [mime.name()] + list(mime.allAncestors())
        if os.path.isdir(path):
            wanted = ["inode/directory"]
        dirs = QStandardPaths.standardLocations(
            QStandardPaths.ApplicationsLocation
        ) + ["/var/lib/flatpak/exports/share/applications",
             os.path.expanduser("~/.local/share/flatpak/exports/share/applications")]
        default = None
        try:
            out = subprocess.run(
                ["xdg-mime", "query", "default", mime.name()],
                capture_output=True, text=True, timeout=2,
            ).stdout.strip()
            default = out or None
        except (OSError, subprocess.SubprocessError):
            pass
        seen, found = set(), []
        for folder in dirs:
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            for desktop in names:
                if not desktop.endswith(".desktop") or desktop in seen:
                    continue
                seen.add(desktop)
                parser = configparser.RawConfigParser(strict=False,
                                                      interpolation=None)
                try:
                    parser.read(os.path.join(folder, desktop), encoding="utf-8")
                    entry = parser["Desktop Entry"]
                except (configparser.Error, KeyError, UnicodeDecodeError, OSError):
                    continue
                if entry.get("NoDisplay") == "true" or entry.get("Hidden") == "true":
                    continue
                if entry.get("Terminal") == "true":
                    continue
                types = [t for t in entry.get("MimeType", "").split(";") if t]
                rank = next((i for i, t in enumerate(wanted) if t in types), None)
                if rank is None:
                    continue
                exec_line = entry.get("Exec", "")
                try:
                    words = shlex.split(exec_line)
                except ValueError:
                    continue
                argv = []
                for word in words:
                    if word in ("%f", "%F", "%u", "%U"):
                        argv.append("%f")
                    elif word in ("%i", "%c", "%k"):
                        continue
                    else:
                        argv.append(word.replace("%%", "%"))
                if not argv:
                    continue
                if "%f" not in argv:
                    argv.append("%f")
                name = entry.get("Name", desktop[:-8])
                first = 0 if desktop == default else 1
                found.append(((first, rank, name.lower()), name,
                              entry.get("Icon", ""), argv))
        found.sort(key=lambda f: f[0])
        return [(name, icon, argv) for _key, name, icon, argv in found[:25]]

    # ---------------------------------------------------- archive members
    # Previewing a file inside an archive: the jail reads that one member
    # (renderers.read_archive_member) and hands back bytes; the daemon puts
    # them in a private directory on tmpfs and previews that copy like any
    # other file. Nothing is ever written next to the archive, and the copy
    # goes as soon as the preview moves on.

    def _open_member(self, item):
        member = item.data(0, Qt.UserRole) if item is not None else None
        archive = self.current_path
        if not member or not archive or self.current_kind != "archive":
            return
        # Tree order, so ← → inside a member walk the archive like a folder.
        self._archive_files = [
            i.data(0, Qt.UserRole) for i in self._iter_tree_ordered(
                self._archive_tree)
            if i.data(0, Qt.UserRole)
        ]
        self._extract_member(archive, member)

    def _step_member(self, delta: int) -> bool:
        origin = self._member_of.get(self.current_path or "")
        files = getattr(self, "_archive_files", None) or []
        if origin is None or origin[1] not in files:
            return False
        archive, member = origin
        nxt = files[(files.index(member) + delta) % len(files)]
        self._extract_member(archive, nxt)
        return True

    @staticmethod
    def _iter_tree_ordered(tree):
        """Depth-first in display order (the sorted, expanded order)."""
        def walk(node):
            for i in range(node.childCount()):
                child = node.child(i)
                yield child
                yield from walk(child)
        yield from walk(tree.invisibleRootItem())

    def _extract_member(self, archive: str, member: str):
        self.set_title(f"{os.path.basename(archive)}  ›  "
                       f"{os.path.basename(member)}  (extracting…)")
        chunks = []
        state = {"job": None}

        def on_frame(payload: bytes):
            if self._render_job is state["job"]:
                chunks.append(payload)

        shown_from = self.current_path

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or shown_from != self.current_path:
                return
            self._render_job = None
            if not ok:
                log.warning("member %s of %s: %s", member, archive, error[:300])
                self.set_title(f"{os.path.basename(archive)}  —  "
                               f"could not extract {os.path.basename(member)}")
                return
            target = self._write_member(archive, member, b"".join(chunks))
            if target is None:
                self.set_title(f"{os.path.basename(archive)}  —  "
                               "could not write the extracted file")
                return
            # The copy being replaced goes now, not when the trip ends: a
            # walk through a big archive should not pile up on tmpfs.
            old = self.current_path if shown_from in self._member_of else None
            self._lock_panel_size = True
            self.selection = [target]
            self.sel_index = 0
            self.show_file(target)
            if old and old != target:
                self._member_of.pop(old, None)
                shutil.rmtree(os.path.dirname(old), ignore_errors=True)

        self._cancel_render()
        state["job"] = self._render_job = SandboxJob(
            self.pool, archive, {"op": "member", "member": member},
            on_frame, on_done, self,
        )

    def _write_member(self, archive: str, member: str, data: bytes):
        import tempfile

        if self._member_dir is None:
            base = QStandardPaths.writableLocation(
                QStandardPaths.RuntimeLocation
            ) or None
            try:
                self._member_dir = tempfile.mkdtemp(prefix="quickview-", dir=base)
            except OSError as exc:
                log.warning("no directory for archive members: %s", exc)
                return None
        # The member's own name, minus any path: "../../x" must land here.
        name = os.path.basename(member.rstrip("/")) or "member"
        name = name.replace("\0", "") or "member"
        sub = tempfile.mkdtemp(dir=self._member_dir)
        target = os.path.join(sub, name)
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        except OSError as exc:
            log.warning("writing %s: %s", target, exc)
            return None
        self._member_of[target] = (archive, member)
        return target

    def _keep_member(self, path: str):
        """Hand an extracted copy to another program for good.

        The app it was opened in, or the paste it was copied for, reads it
        after the preview has moved on — which is exactly when the copy
        would be deleted. It is left in the runtime directory instead,
        which is tmpfs and goes at logout.
        """
        if self._member_of.pop(path, None) is not None:
            log.info("extracted copy kept for another app: %s", path)

    def _drop_members(self):
        # Copy by copy rather than the whole directory: one handed to
        # another app (_keep_member) is no longer listed and has to stay.
        for target in self._member_of:
            shutil.rmtree(os.path.dirname(target), ignore_errors=True)
        self._member_of = {}
        if self._member_dir is not None:
            try:
                os.rmdir(self._member_dir)
            except OSError:
                pass  # a kept copy is still in there
            else:
                self._member_dir = None

    def go_back(self):
        if self._member_of.get(self.current_path or ""):
            self.back_to_archive()
            return
        folder = self._folder_back
        if folder and os.path.isdir(folder):
            self._folder_select = os.path.basename(self.current_path or "")
            self._folder_back = None
            self._lock_panel_size = True
            self.selection = [folder]
            self.sel_index = 0
            self.show_file(folder)

    def back_to_archive(self):
        origin = self._member_of.get(self.current_path or "")
        if origin is None:
            return
        archive, member = origin
        self._archive_return = (archive, member)
        self._lock_panel_size = True
        self.selection = [archive]
        self.sel_index = 0
        self.show_file(archive)

    # -------------------------------------------------------------- office
    # OOXML and ODF are zip containers full of XML, so no office suite is
    # needed. When the system has LibreOffice anyway, the worker uses it for
    # documents and slide decks — inside the jail, like every other parser —
    # because only a real layout engine gets them to look like themselves
    # (see renderers.office_pages); the legacy binary formats and RTF come
    # here only then. Without one, the worker lays documents out itself,
    # and for a deck it prefers the thumbnail the authoring application
    # embedded and extracts text when there is none.

    @staticmethod
    def office_suite_in_use() -> bool:
        """Whether office documents go to LibreOffice: installed, not refused."""
        return OFFICE_ENGINE != "builtin" and bool(office_suite())

    def show_office(self, path: str, mime: str):
        # Laid out as pages, cached page by page, and shown by the same code
        # that shows a PDF — a document with pages gets the page view. A
        # slide deck with no LibreOffice to lay it out gets the thumbnail it
        # embeds plus its text instead.
        if self._office_text and self._office_doc and self._office_doc[0] == path:
            self._render_office(path, self._office_doc[1])
            return
        avail = self.screen_avail()
        page_w = max(int(avail.width() * 0.55) - 44, 400)
        self._page_scale = scale = self.page_scale()
        try:
            st = os.stat(path)
        except OSError as exc:
            self.show_message(str(exc))
            return

        # The engine is part of the key: pages laid out by the built-in
        # converter must not outlive a LibreOffice install, or a change of
        # office_engine, or vice versa.
        engine = "lo" if self.office_suite_in_use() else "qt2"

        def page_key(i: int) -> str:
            return cache_key(path, st, page_w, 0, f"off{engine}{i}@{scale:g}")

        def on_doc(payload: bytes):
            try:
                doc = json.loads(payload)
            except ValueError:
                log.warning("office worker sent a malformed payload: %s", path)
                return
            self._office_doc = (path, doc)
            self._render_office(path, doc)

        png0 = cache_read(page_key(0))
        img0 = QImage.fromData(png0) if png0 is not None else QImage()
        total = 0
        if not img0.isNull():
            try:
                total = int(img0.text("QuickView:PageCount"))
            except ValueError:
                pass
        extra = {"name": os.path.basename(path), "limit": TEXT_PREVIEW_LIMIT,
                 "engine": OFFICE_ENGINE}
        if total > 0:
            log.debug("disk cache hit (office): %s", path)
            self._pdf_show_cached(
                path, page_key, page_w, total, img0, op="office", extra=extra
            )
            return
        if png0 is not None:
            cache_remove(page_key(0))
        self._pdf_render(
            path, page_key, page_w, op="office", extra=extra, on_doc=on_doc
        )

    def _render_office(self, path: str, doc: dict):
        """Show the cached payload in whichever mode is selected."""
        image = doc.get("image_b64")
        text = doc.get("text") or ""
        btn = self.titlebar.mode_btn
        # The button only appears when there is something to switch to.
        btn.setVisible(bool(image) and bool(text))
        if image and not self._office_text:
            btn.setText("Text")
            img = QImage.fromData(base64.b64decode(image))
            if not img.isNull():
                max_w, max_h = self.image_fit_box()
                # Embedded thumbnails are small — 256x144 for a PowerPoint
                # deck — and a slide shown at that size reads as a mistake.
                # Enlarge to fill the panel, but never past 3x, beyond which
                # it stops looking like a slide and starts looking like mush.
                scale = min(
                    max_w / img.width(), max_h / img.height(), 3.0
                )
                if scale > 1.0 or img.width() > max_w or img.height() > max_h:
                    img = img.scaled(
                        int(img.width() * min(scale, 3.0)),
                        int(img.height() * min(scale, 3.0)),
                        Qt.KeepAspectRatio, Qt.SmoothTransformation,
                    )
                self._display_image(
                    path, QPixmap.fromImage(img), f"{img.width()}×{img.height()}"
                )
                btn.setVisible(bool(text))
                return
            log.warning("office thumbnail did not decode: %s", path)
        btn.setText("Preview")
        if doc.get("truncated"):
            text += "\n\n[... truncated ...]"
        self._clear_widgets()
        self._show_text_widget(text)
        self.set_title(os.path.basename(path))

    # -------------------------------------------------------- spreadsheets
    # A workbook shown as what it is: a grid per sheet, with the sheet tabs
    # along the bottom the way the authoring application draws them. The
    # cells are parsed in the jail and arrive as text, so nothing here
    # evaluates a formula or touches the file.

    SHEET_CELL_MAX_W = 300
    SHEET_STYLE = Template("""
        QTableWidget {
            background-color: $bg; alternate-background-color: $bg_alt;
            color: $text_dim; gridline-color: $line; border: none;
            font-size: 12px;
        }
        QTableWidget::item { padding: 2px 6px; }
        QTableWidget::item:selected {
            background-color: $sel_table; color: $accent_text;
        }
        QHeaderView { background-color: $surface; }
        QHeaderView::section {
            background-color: $surface; color: $text_faint; border: none;
            border-right: 1px solid $line;
            border-bottom: 1px solid $line;
            padding: 3px 6px; font-size: 11px;
        }
        QTableCornerButton::section {
            background-color: $surface; border: none;
            border-right: 1px solid $line;
            border-bottom: 1px solid $line;
        }
        QTabWidget::pane { border: none; }
        QTabBar { qproperty-drawBase: 0; }
        QTabBar::tab {
            background-color: $surface; color: $tab_text;
            border: 1px solid $line; border-top: none;
            border-bottom-left-radius: $radius_btn;
            border-bottom-right-radius: $radius_btn;
            padding: 4px 14px; margin-right: 3px; font-size: 12px;
        }
        QTabBar::tab:selected {
            background-color: $tab_sel; color: $tab_sel_text;
        }
        QTabBar::tab:hover:!selected { background-color: $line; }
    """)

    def show_sheets(self, path: str, mime: str):
        # A legacy workbook costs a LibreOffice conversion, ~0.6 s, so its
        # grid is kept on disk like a rendered page; a current one parses
        # in milliseconds and is not worth the space.
        key = None
        if mime in LEGACY_SPREADSHEET_MIMES:
            try:
                key = cache_key(path, os.stat(path), 0, 0, "sheets-lo")
            except OSError:
                pass
        cached = cache_read(key) if key else None
        if cached is not None:
            if self._show_workbook(path, cached):
                log.debug("disk cache hit (sheets): %s", path)
                return
            cache_remove(key)

        self.show_message("Loading preview…")
        state = {"job": None, "shown": False}

        def on_frame(payload: bytes):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            if self._show_workbook(path, payload):
                state["shown"] = True
                if key:
                    cache_write(key, payload)

        def on_done(ok: bool, error: str):
            if self._render_job is not state["job"] or path != self.current_path:
                return
            self._render_job = None
            if not state["shown"]:
                # Encrypted, corrupt, or a shape this parser does not know.
                # The office path can still lay it out, or show its thumbnail.
                log.debug("no grid for %s (%s)", path, error[:200])
                self._clear_widgets()
                if mime in OFFICE_MIMES or (
                    mime in SUITE_ONLY_MIMES and self.office_suite_in_use()
                ):
                    self.show_office(path, mime)
                else:
                    self.show_fallback(path, mime)

        state["job"] = self._render_job = SandboxJob(
            self.pool, path,
            {"op": "sheets", "name": os.path.basename(path),
             "engine": OFFICE_ENGINE},
            on_frame, on_done, self,
        )

    def _show_workbook(self, path: str, payload: bytes) -> bool:
        """Show a workbook payload as tabs; False when it is not one.

        The payload is either a worker's answer or a disk cache entry, and
        the cache directory is writable by anything running as this user,
        so both are checked for shape before a widget is built from them.
        """
        try:
            book = json.loads(payload)
        except ValueError:
            book = None
        if not valid_workbook(book):
            log.warning("malformed workbook for %s", path)
            return False
        sheets = [s for s in book["sheets"] if s["rows"]]
        if not sheets:
            return False  # on_done falls back to the page view
        self._clear_widgets()
        self._show_sheets_widget(sheets, book.get("clipped", False))
        return True

    def _show_sheets_widget(self, sheets: list, clipped: bool):
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        wrap.setStyleSheet(self.SHEET_STYLE.substitute(self.theme))

        status = QLabel()
        status.setStyleSheet(
            "color:{text_status}; font-size:11px; padding:5px 12px;"
            "background-color:{bg};".format(**self.theme)
        )

        widths = []
        if len(sheets) == 1:
            table, width = self._sheet_table(sheets[0])
            widths.append(width)
            lay.addWidget(table, 1)
        else:
            tabs = QTabWidget()
            # Tabs at the bottom, as a spreadsheet draws them.
            tabs.setTabPosition(QTabWidget.South)
            tabs.setDocumentMode(True)
            for sheet in sheets:
                table, width = self._sheet_table(sheet)
                widths.append(width)
                tabs.addTab(table, sheet.get("name") or "Sheet")
            # The line under the tabs describes the sheet being looked at,
            # not the first one in the book.
            tabs.currentChanged.connect(
                lambda index: status.setText(
                    self._sheet_summary(sheets, clipped, index)
                )
            )
            lay.addWidget(tabs, 1)

        status.setText(self._sheet_summary(sheets, clipped, 0))
        lay.addWidget(status)

        self.content.addWidget(wrap)
        rows = max(len(sheet["rows"]) for sheet in sheets)
        self.set_panel_size(
            min(max(widths) + 24, 1400),
            min(rows * 24 + 96, 900),
        )

    @staticmethod
    def _sheet_summary(sheets: list, clipped: bool, index: int = 0) -> str:
        sheet = sheets[index] if 0 <= index < len(sheets) else sheets[0]
        parts = []
        if len(sheets) > 1:
            parts.append(f"{len(sheets)} sheets")
        parts.append(
            "%d rows × %d columns" % (len(sheet["rows"]), sheet.get("cols", 0))
        )
        if clipped or sheet.get("clipped"):
            parts.append("preview truncated")
        return "  ·  ".join(parts)

    def _sheet_table(self, sheet: dict):
        """One sheet as a table, plus the width it would like to be.

        Columns keep their spreadsheet letters and rows their real numbers,
        so a cell in the preview is the same cell the user would find in
        Excel — the trimmed-away empty margin included.
        """
        rows = sheet["rows"]
        cols = sheet.get("cols") or (len(rows[0]) if rows else 0)
        align = sheet.get("align") or []
        first_col = int(sheet.get("first_col", 0))
        first_row = int(sheet.get("first_row", 1))

        table = QTableWidget(len(rows), cols)
        table.setHorizontalHeaderLabels(
            [self._column_letters(first_col + c) for c in range(cols)]
        )
        table.setVerticalHeaderLabels(
            [str(first_row + r) for r in range(len(rows))]
        )
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(True)
        table.setWordWrap(False)
        table.setFrameShape(QFrame.NoFrame)
        table.verticalHeader().setDefaultSectionSize(24)

        header_row = self._looks_like_header(rows)
        bold = QFont()
        bold.setBold(True)
        for r, row in enumerate(rows):
            for c in range(cols):
                text = row[c] if c < len(row) else ""
                item = QTableWidgetItem(text)
                if r == 0 and header_row:
                    item.setFont(bold)
                    item.setForeground(QColor(self.theme["text_bright"]))
                    item.setBackground(QColor(self.theme["surface_head"]))
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                elif (align[c] if c < len(align) else "l") == "r":
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                else:
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                table.setItem(r, c, item)

        table.resizeColumnsToContents()
        width = table.verticalHeader().width() + 2
        for c in range(cols):
            # Wide enough to read, never so wide that one paragraph-sized
            # cell pushes every other column off the panel.
            size = min(max(table.columnWidth(c) + 12, 64), self.SHEET_CELL_MAX_W)
            table.setColumnWidth(c, size)
            width += size
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        return table, width

    @staticmethod
    def _looks_like_header(rows: list) -> bool:
        """Row one is a header when it is full of text and there is data
        under it — the shape almost every real workbook has."""
        if len(rows) < 2:
            return False
        first = [cell for cell in rows[0] if cell]
        if len(first) < max(1, len(rows[0]) // 2):
            return False
        return not any(
            cell.replace(".", "", 1).replace("-", "", 1).isdigit()
            for cell in first
        )

    @staticmethod
    def _column_letters(index: int) -> str:
        """0 -> "A", 26 -> "AA"."""
        letters = ""
        index += 1
        while index > 0:
            index, rest = divmod(index - 1, 26)
            letters = chr(65 + rest) + letters
        return letters

    def show_fallback(self, path: str, mime: str):
        info = QFileInfo(path)
        icon = self.icon_provider.icon(info)
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setAlignment(Qt.AlignCenter)
        pic = QLabel()
        pic.setAlignment(Qt.AlignCenter)
        pic.setPixmap(icon.pixmap(128, 128))
        details = QLabel(
            f"<div align='center'>"
            f"<b>{html.escape(info.fileName())}</b><br><br>"
            f"{html.escape(mime)}<br>"
            f"{human_size(info.size())}<br>"
            f"Modified {info.lastModified().toString('yyyy-MM-dd hh:mm')}"
            f"</div>"
        )
        details.setTextFormat(Qt.RichText)
        lay.addWidget(pic)
        lay.addWidget(details)
        self.content.addWidget(wrap)
        self.set_panel_size(520, 360)


def valid_workbook(book) -> bool:
    """Is this the shape renderers.read_workbook returns, within its bounds?

    The table is sized from these numbers, so a payload claiming a billion
    columns must be refused here rather than handed to QTableWidget.
    """
    def count(value, low, high):
        return isinstance(value, int) and not isinstance(value, bool) and (
            low <= value <= high)

    if not isinstance(book, dict) or not isinstance(book.get("sheets"), list):
        return False
    if len(book["sheets"]) > SHEET_MAX_SHEETS:
        return False
    for sheet in book["sheets"]:
        if not isinstance(sheet, dict):
            return False
        rows = sheet.get("rows")
        if not isinstance(rows, list) or len(rows) > SHEET_MAX_ROWS:
            return False
        for row in rows:
            if not isinstance(row, list) or len(row) > SHEET_MAX_COLS:
                return False
            if not all(isinstance(cell, str) and len(cell) <= SHEET_MAX_CELL_CHARS
                       for cell in row):
                return False
        align = sheet.get("align", [])
        if not isinstance(align, list) or not all(isinstance(a, str) for a in align):
            return False
        if not (count(sheet.get("cols", 0), 0, SHEET_MAX_COLS)
                and count(sheet.get("first_col", 0), 0, 16383)
                and count(sheet.get("first_row", 1), 0, 1048576)
                and isinstance(sheet.get("name", ""), str)):
            return False
    return True


def connect_to_daemon() -> QLocalSocket | None:
    sock = QLocalSocket()
    sock.connectToServer(SOCKET_PATH)
    if not sock.waitForConnected(300):
        return None
    return sock


def forward_to_running_instance(paths: list) -> bool:
    sock = connect_to_daemon()
    if sock is None:
        return False
    # Already-normalized absolute paths, sent through the same request
    # format the other clients use; normalize_arg is idempotent on them,
    # so the daemon re-running it is a no-op.
    sock.write(ipc.encode_request(os.getcwd(), paths))
    sock.flush()
    sock.waitForBytesWritten(500)
    sock.disconnectFromServer()
    return True


def daemon_already_running() -> bool:
    sock = connect_to_daemon()
    if sock is None:
        return False
    sock.disconnectFromServer()
    return True


def main():
    args = sys.argv[1:]
    if "--clear-cache" in args:
        clear_cache()
        return 0
    daemon = "--daemon" in args
    args = [a for a in args if a != "--daemon"]

    paths = [ipc.normalize_arg(raw) for raw in args]
    if not paths and not daemon:
        print(__doc__)
        return 1

    # Fail with a clear message instead of letting QApplication abort —
    # e.g. the systemd unit started before the session env was imported,
    # or `systemctl --user start` from an SSH login. RestartSec in the
    # unit paces the retries so this can't trip the start limit.
    if not (
        os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
        or os.environ.get("QT_QPA_PLATFORM")
    ):
        print(
            "quickview: no DISPLAY or WAYLAND_DISPLAY — graphical session "
            "not up yet?",
            file=sys.stderr,
        )
        return 1

    # QtWebEngine (HTML previews) is imported lazily on first use, which Qt
    # only allows if contexts are shareable from the start.
    # Chromium's GPU/Vulkan compositor and Qt Quick's hardware RHI backend
    # fail on Wayland+NVIDIA inside a translucent overlay (leaving
    # WebEngine views blank); software compositing keeps Markdown and HTML
    # visible.
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    QGuiApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    # Draw with Qt's own style, not the desktop's. The panel is painted
    # entirely by the stylesheets below, so a third-party QStyle has nothing
    # to contribute here — but it can still act on the window, and some do:
    # Kvantum reads blurring/blur_translucent from its theme and asks KWin
    # to blur behind any translucent window, which turns the overlay's
    # WA_TranslucentBackground (there for the rounded corners and the drop
    # shadow) into a blur over the whole desktop, and reduce_window_opacity
    # makes the deliberately opaque panel see-through.
    #
    # This only became visible when the installer started preferring a
    # system PySide6: a bundled Qt cannot see /usr/lib/qt6/plugins, so it
    # always fell back to Fusion. Pinning it keeps the two installs
    # identical. Colours are unaffected — panel_theme = breeze follows the
    # Plasma scheme through QApplication.palette(), which the platform
    # theme still provides.
    app.setStyle("Fusion")
    app.setApplicationName("QuickView")
    # Stay resident after the window is dismissed so the next preview is
    # instant — Qt/Python startup only ever happens once.
    app.setQuitOnLastWindowClosed(False)

    # Single instance: forward the paths to a running viewer, which toggles
    # or switches the preview — like pressing Space again in Finder.
    if paths and forward_to_running_instance(paths):
        return 0
    if daemon and not paths and daemon_already_running():
        return 0

    setup_logging()
    log.info("daemon starting (pid %d), logging to %s", os.getpid(), LOG_FILE)
    # A commented template, so the settings are discoverable without going
    # to the README. Only ever created, never rewritten.
    if config.write_default_if_missing():
        log.info("wrote default settings to %s", config.CONFIG_FILE)

    # A name containing '/' makes QLocalServer use it as the literal socket
    # path instead of placing it in QDir::tempPath(), keeping the location
    # independent of TMPDIR and identical to what client.py computes.
    QLocalServer.removeServer(SOCKET_PATH)
    server = QLocalServer()
    if not server.listen(SOCKET_PATH):
        # Without the socket every later invocation spawns another daemon;
        # better to fail loudly and let systemd retry.
        log.error(
            "cannot listen on %s: %s", SOCKET_PATH, server.errorString()
        )
        return 1

    viewer = QuickView()

    def on_connection():
        conn = server.nextPendingConnection()
        if conn is None:
            return
        # A large selection arrives in several chunks; accumulate until the
        # client closes its end (that close is the message framing) instead
        # of acting on the first readyRead and truncating the path list.
        buf = bytearray()

        def on_ready():
            buf.extend(bytes(conn.readAll()))

        def on_done():
            buf.extend(bytes(conn.readAll()))
            conn.deleteLater()
            new_paths = ipc.decode_request(bytes(buf))
            if not new_paths:
                return
            if (
                len(new_paths) == 1
                and viewer.isVisible()
                and viewer.current_path
                # realpath, so re-triggering through a symlink still toggles
                and os.path.realpath(new_paths[0])
                == os.path.realpath(viewer.current_path)
            ):
                viewer.dismiss("same path sent again")
            else:
                viewer.show_files(new_paths)

        conn.readyRead.connect(on_ready)
        conn.disconnected.connect(on_done)

        def on_guard_timeout():
            # The message is incomplete by definition here — detach on_done
            # first so the forced close drops the buffer instead of acting
            # on a truncated path list.
            conn.disconnected.disconnect(on_done)
            conn.abort()
            conn.deleteLater()

        # A client that never closes must not hold the slot open forever;
        # the timer dies with conn, so it can't fire on a deleted socket.
        guard = QTimer(conn)
        guard.setSingleShot(True)
        guard.timeout.connect(on_guard_timeout)
        guard.start(2000)

    server.newConnection.connect(on_connection)
    # Boot the first workers now, while the user is still reaching for the
    # keyboard: the ~150 ms Qt import in the jail is what previews used to
    # wait on, and a resident daemon can pay it ahead of time.
    QTimer.singleShot(0, viewer.pool.prime)
    app.aboutToQuit.connect(viewer.pool.shutdown)
    if paths:
        viewer.show_files(paths)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
