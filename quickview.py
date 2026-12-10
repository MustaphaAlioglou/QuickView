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
                    were passed, otherwise siblings in the same folder);
                    Up / Down instead when navigation_keys = up-down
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
# What the daemon asks the renderers: which engine the workers will use for
# office documents, for the cache key, and the bounds a workbook is held to.
# renderers imports nothing at module level, so this loads no parser here.
from renderers import (
    SHEET_MAX_CELL_CHARS, SHEET_MAX_COLS, SHEET_MAX_ROWS, SHEET_MAX_SHEETS,
    office_suite,
)

from PySide6.QtCore import (
    Qt, QUrl, QEvent, QPoint, QRect, QSize, QObject, QSocketNotifier,
    QThreadPool, QTimer, QFileInfo, QFileSystemWatcher, QMimeDatabase,
    QSettings, QStandardPaths, Signal,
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
    QTabWidget, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
    QGraphicsDropShadowEffect,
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
        QPlainTextEdit {
            background-color: $bg; color: $text_dim;
            border: none; padding: 8px 14px;
            font-family: monospace;
        }
        QLabel { color: $text_dim; }
        QSlider::groove:horizontal {
            height: 4px; background: $slider_groove; border-radius: 2px;
        }
        QSlider::handle:horizontal {
            width: 12px; margin: -4px 0; border-radius: 6px;
            background: $slider_handle;
        }
    """)


# Find highlights. The match the reader is standing on is opaque enough to
# find at a glance; the rest are a soft wash so the text stays legible.
CURRENT_MATCH = QColor(255, 190, 40, 200)
OTHER_MATCH = QColor(255, 220, 90, 90)
# Every highlight is checked on every repaint of a text preview.
TEXT_MAX_MATCHES = 5000


class TextView(QPlainTextEdit):
    """Read-only text whose Ctrl+scroll zoom is remembered across previews."""

    MIN_PT, MAX_PT = 5, 48

    def __init__(self, text: str):
        super().__init__()
        self.setReadOnly(True)
        self.setPlainText(text)
        self.setFrameShape(QFrame.NoFrame)
        # 12px, but in points and not in PANEL_STYLE: Qt's own Ctrl+scroll
        # zoom ignores pixel sizes and cannot override a stylesheet's.
        self._default_pt = 12 * 72 / self.logicalDpiY()
        self._state = QSettings(
            os.path.join(DATA_DIR, "state.ini"), QSettings.IniFormat
        )
        saved = self._state.value("text_pt", self._default_pt, type=float)
        self._set_pt(
            saved if self.MIN_PT <= saved <= self.MAX_PT else self._default_pt
        )

        self.reset_btn = QPushButton(self)
        self.reset_btn.setObjectName("openBtn")
        self.reset_btn.setFocusPolicy(Qt.NoFocus)
        self.reset_btn.clicked.connect(self.reset_zoom)
        self.reset_btn.hide()
        self._reset_timer = QTimer(self)
        self._reset_timer.setSingleShot(True)
        self._reset_timer.setInterval(4000)
        self._reset_timer.timeout.connect(self.reset_btn.hide)

    def _set_pt(self, pt: float):
        font = self.font()
        font.setPointSizeF(pt)
        self.setFont(font)

    def reset_zoom(self):
        self._set_pt(self._default_pt)
        self._state.remove("text_pt")
        self.reset_btn.hide()

    def find_all(self, query: str) -> list:
        """A cursor per match, ignoring case; one over the cap at most."""
        hits = []
        cursor = self.document().find(query)
        while not cursor.isNull() and len(hits) <= TEXT_MAX_MATCHES:
            hits.append(cursor)
            cursor = self.document().find(query, cursor)
        return hits

    def set_matches(self, hits: list, current: int):
        selections = []
        for i, cursor in enumerate(hits):
            sel = QTextEdit.ExtraSelection()
            sel.cursor = cursor
            sel.format.setBackground(
                CURRENT_MATCH if i == current else OTHER_MATCH
            )
            if i == current:
                sel.format.setForeground(Qt.black)
            selections.append(sel)
        self.setExtraSelections(selections)

    def scroll_to(self, hit: QTextCursor):
        cursor = QTextCursor(hit)
        cursor.setPosition(hit.selectionStart())  # no selection over the match
        self.setTextCursor(cursor)
        self.centerCursor()

    def wheelEvent(self, event):
        before = self.font().pointSizeF()
        super().wheelEvent(event)
        pt = self.font().pointSizeF()
        if pt == before:
            return  # an ordinary scroll
        if not self.MIN_PT <= pt <= self.MAX_PT:
            pt = max(self.MIN_PT, min(pt, self.MAX_PT))
            self._set_pt(pt)
        self._state.setValue("text_pt", pt)
        percent = round(100 * pt / self._default_pt)
        self.reset_btn.setText(f"{percent}%  ·  Reset zoom")
        self.reset_btn.adjustSize()
        area = self.viewport().geometry()
        self.reset_btn.move(area.right() - self.reset_btn.width(), area.top())
        self.reset_btn.setVisible(percent != 100)
        self._reset_timer.start()


class ImageLabel(QLabel):
    """Fit decoded pixels to the actual viewport after output assignment."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setContentsMargins(12, 12, 12, 12)

    def paintEvent(self, event):
        pix = self.pixmap()
        if pix is None or pix.isNull():
            return
        source_size = pix.deviceIndependentSize().toSize()
        bounds = self.contentsRect().size().boundedTo(source_size)
        size = source_size.scaled(bounds, Qt.KeepAspectRatio)
        target = QRect(QPoint(), size)
        target.moveCenter(self.contentsRect().center())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(target, pix)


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
            painter.fillRect(
                QRect(x, y, w, h),
                CURRENT_MATCH if i in self._current else OTHER_MATCH,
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
            QTimer.singleShot(0, lambda: handlers["error"](str(exc)))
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
            QTimer.singleShot(0, lambda: handlers["error"](str(exc)))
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
            QTimer.singleShot(0, lambda: handlers["error"](str(exc)))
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
            QTimer.singleShot(0, lambda: self._finish(False, str(exc)))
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
            QTimer.singleShot(0, lambda: self._finish(False, str(exc)))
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

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        # Quick Look puts the close button top left, next to the traffic
        # lights it borrows its colour from; a Plasma window decoration puts
        # it on the right. This is the one part of the theme that is layout
        # rather than paint, which is why it lives here and not in the
        # stylesheet.
        if window.theme["close_side"] == "left":
            order = (self.close_btn, self.toc_btn, None,
                     self.mode_btn, self.open_btn)
        else:
            order = (self.toc_btn, None, self.mode_btn,
                     self.open_btn, self.close_btn)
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
        # kdeglobals stands in for the desktop only when no platform theme
        # gave Qt a palette; otherwise it would override Kvantum or qt6ct.
        self._read_kdeglobals = (self.theme_name == "breeze"
                                 and not theme.qt_follows_desktop())
        self.theme = theme.load(self.theme_name, self._desktop_palette())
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
        self._find_bar = None    # the Ctrl+F row, while the preview has one
        self._find_scroll = None  # the page column's QScrollArea, or the TextView
        self._find_path = None   # the document find is currently bound to
        self._find_op = None     # which search op that document needs
        self._find_hits = []     # page rectangles, or cursors in a TextView
        self._find_of = None     # the query _find_hits belongs to
        self._find_capped = False  # there were more hits than are kept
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
        self._overlay_handle = None
        self._overlay_screen = None
        self._overlay_fit_timer = QTimer(self)
        self._overlay_fit_timer.setSingleShot(True)
        self._overlay_fit_timer.timeout.connect(self._fit_after_screen_change)
        self._placement_pending = False
        self._placement_generation = 0
        self._placement_frame_generation = None
        self._placement_finish_generation = None
        self._pending_preview = None
        self._placement_frame_timer = QTimer(self)
        self._placement_frame_timer.setSingleShot(True)
        self._placement_frame_timer.timeout.connect(self._request_placement_frame)
        self._placement_finish_timer = QTimer(self)
        self._placement_finish_timer.setSingleShot(True)
        self._placement_finish_timer.timeout.connect(self._finish_placement)
        self._placement_fallback_timer = QTimer(self)
        self._placement_fallback_timer.setSingleShot(True)
        self._placement_fallback_timer.timeout.connect(self._reveal_without_ack)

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
        previous_key, next_key = (
            (Qt.Key_Up, Qt.Key_Down)
            if SETTINGS["navigation_keys"] == "up-down"
            else (Qt.Key_Left, Qt.Key_Right)
        )
        self._nav_shortcuts = [
            QShortcut(QKeySequence(keys), self, activated=fn)
            for keys, fn in (
                (Qt.Key_Space, lambda: self.dismiss("space")),
                (Qt.Key_Escape, lambda: self.dismiss("escape")),
                (Qt.Key_Q, lambda: self.dismiss("q")),
                (previous_key, lambda: self.step_sibling(-1)),
                (next_key, lambda: self.step_sibling(+1)),
                (Qt.Key_Return, self.open_externally),
                (Qt.Key_Enter, self.open_externally),
            )
        ]
        QShortcut(
            QKeySequence(Qt.CTRL | Qt.Key_F), self,
            activated=self.open_find,
        )
        QShortcut(
            QKeySequence(Qt.CTRL | Qt.Key_Q), self,
            activated=QApplication.instance().quit,
        )
        # With a desktop plugin, a scheme change reaches the window as an
        # ApplicationPaletteChange (see event()); only kdeglobals needs a watch.
        self._scheme_watcher = None
        if self._read_kdeglobals:
            self._watch_colour_scheme()

    def _desktop_palette(self):
        palette = QApplication.palette()
        if self._read_kdeglobals:
            palette = theme.desktop_palette(palette)
        return palette

    def _watch_colour_scheme(self):
        # Watch the directory too: KDE commonly replaces kdeglobals with a
        # rename, which removes a watch on the old file's inode.
        self._scheme_path = theme.kdeglobals_path()
        self._scheme_watcher = QFileSystemWatcher(self)
        self._scheme_timer = QTimer(self)
        self._scheme_timer.setSingleShot(True)
        self._scheme_timer.setInterval(100)
        self._scheme_timer.timeout.connect(self._scheme_file_settled)
        self._scheme_watcher.fileChanged.connect(self._schedule_theme_refresh)
        self._scheme_watcher.directoryChanged.connect(self._schedule_theme_refresh)
        self._watch_scheme_paths()
        self._scheme_sig = self._scheme_stat()
        self._refresh_theme()

    def _watch_scheme_paths(self):
        # Re-added after kdeglobals is replaced, since the watch went with
        # the old file. Called only when the file moved, not per preview, so
        # a watch the system refuses is not retried on every Space.
        watched = self._scheme_watcher.files() + self._scheme_watcher.directories()
        for path in (os.path.dirname(self._scheme_path), self._scheme_path):
            if os.path.exists(path) and path not in watched:
                self._scheme_watcher.addPath(path)

    def _schedule_theme_refresh(self, _path):
        # Not restarted while pending: another app saving in ~/.config more
        # often than every 100 ms would otherwise hold the refresh off.
        if not self._scheme_timer.isActive():
            self._scheme_timer.start()

    def _scheme_stat(self):
        try:
            st = os.stat(self._scheme_path)
        except OSError:
            return None
        return (st.st_ino, st.st_mtime_ns, st.st_size)

    def _scheme_file_settled(self):
        # The directory watch fires whenever any app saves its settings in
        # ~/.config. Re-read kdeglobals only when it is the file that moved:
        # a replacement changes the inode, an edit the mtime or size. Only
        # this path checks; a palette change or a new preview still refreshes.
        sig = self._scheme_stat()
        if sig == self._scheme_sig:
            return
        self._scheme_sig = sig
        self._watch_scheme_paths()
        self._refresh_theme()

    def _set_theme_style(self, widget, template):
        # Retain the template on the widget so open previews can be repainted
        # without replacing content or losing the selection/scroll position.
        widget.setProperty("quickviewThemeStyle", template.template)
        widget.setStyleSheet(template.substitute(self.theme))

    def _refresh_theme(self):
        if self.theme_name != "breeze":
            return
        values = theme.load("breeze", self._desktop_palette())
        if values == self.theme:
            return
        self.theme = values
        self.setStyleSheet(PANEL_STYLE.substitute(values))
        for widget in self.findChildren(QWidget):
            template = widget.property("quickviewThemeStyle")
            if template:
                widget.setStyleSheet(Template(template).substitute(values))
        if self._toc_sidebar is not None:
            tree = self._toc_sidebar.findChild(QTreeWidget)
            if tree is not None:
                def repaint_numbers(item):
                    item.setForeground(1, QColor(values["text_muted"]))
                    for i in range(item.childCount()):
                        repaint_numbers(item.child(i))
                repaint_numbers(tree.invisibleRootItem())
        for table in self.findChildren(QTableWidget):
            if table.property("quickviewHeaderRow"):
                for col in range(table.columnCount()):
                    item = table.item(0, col)
                    if item is not None:
                        item.setForeground(QColor(values["text_bright"]))
                        item.setBackground(QColor(values["surface_head"]))

    def dismiss(self, reason: str = "request"):
        """Hide the preview but keep the process resident for instant reuse."""
        if self.isVisible():
            log.debug("dismissed (%s)", reason)
        self.clear_content()
        self.hide()
        self._placement_generation += 1
        self._placement_frame_timer.stop()
        self._placement_finish_timer.stop()
        self._placement_fallback_timer.stop()
        self._placement_frame_generation = None
        self._placement_finish_generation = None
        self._pending_preview = None
        self._placement_pending = False
        self.panel.show()
        if QGuiApplication.platformName().startswith("wayland"):
            # Deferred: dismiss() can run inside this window's own event
            # (the close button's click), and destroying it there crashes.
            QTimer.singleShot(0, self._drop_native_window)
        # The next preview starts centred again, whatever this one was
        # dragged to.
        self._panel_pos = None

    def _drop_native_window(self):
        """Clear native output state between previews, keeping workers
        and the decoded-image cache resident."""
        if self.isVisible():
            return  # a new preview opened before this ran
        self.destroy()
        self._overlay_handle = None
        self._overlay_screen = None
        self._overlay_fit_timer.stop()

    def closeEvent(self, event):
        event.ignore()
        self.dismiss("window closed")

    def event(self, event):
        if (event.type() == QEvent.ApplicationPaletteChange
                and getattr(self, "theme_name", None) == "breeze"
                and hasattr(self, "content")):
            self._refresh_theme()
        return super().event(event)

    # ---------------------------------------------------------------- helpers

    def screen_avail(self) -> QSize:
        screen = (self._overlay_screen or self.screen()
                  or QGuiApplication.primaryScreen())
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

    def fit_overlay(self, screen=None):
        """Size the overlay using local dimensions on Wayland."""
        screen = (screen or self._overlay_screen or self.screen()
                  or QGuiApplication.primaryScreen())
        area = screen.availableGeometry()
        if QGuiApplication.platformName().startswith("wayland"):
            self.resize(area.size())
            handle = self.windowHandle()
            if handle is not None and handle.size() != area.size():
                handle.resize(area.size())
        else:
            self.setGeometry(area)
        self._place_panel()

    def _schedule_overlay_fit(self, screen):
        self._overlay_screen = screen
        if (QGuiApplication.platformName().startswith("wayland")
                and self.isVisible() and not self._placement_pending and self.current_path):
            # An already open document also needs its renderer/layout to use
            # the new output, rather than just resizing its outer overlay.
            self._pending_preview = self.current_path
            self.clear_content()
        self._begin_overlay_placement()
        self._overlay_fit_timer.start(0)

    def _begin_overlay_placement(self):
        if QGuiApplication.platformName().startswith("wayland"):
            self._placement_pending = True
            self._placement_generation += 1
            self._placement_frame_timer.stop()
            self._placement_finish_timer.stop()
            self._placement_finish_generation = None
            # Keep any outstanding update's generation until it arrives:
            # QWindow coalesces requests, so an old acknowledgement must be
            # consumed before requesting the new placement frame.
            self.panel.hide()
            self._apply_mask()
            self._placement_fallback_timer.start(300)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._placement_pending and self._placement_frame_generation is None:
            # Queue after this transparent paint is flushed. On Wayland,
            # requestUpdate is paced by that buffer's compositor callback.
            if not self._placement_frame_timer.isActive():
                self._placement_frame_timer.start(0)

    def _request_placement_frame(self):
        handle = self.windowHandle()
        if (not self._placement_pending or not self.isVisible()
                or handle is None or not handle.isExposed()
                or self._overlay_fit_timer.isActive()
                or self._placement_frame_generation is not None):
            return
        self._placement_frame_generation = self._placement_generation
        handle.requestUpdate()

    def _finish_placement(self):
        generation = self._placement_finish_generation
        self._placement_finish_generation = None
        if (not self._placement_pending or not self.isVisible()
                or generation != self._placement_generation):
            return
        handle = self.windowHandle()
        if handle is None or not handle.isExposed() or self._overlay_fit_timer.isActive():
            return
        screen = self._overlay_screen or handle.screen()
        area = screen.availableGeometry()
        if handle.size() != area.size() or self.size() != area.size():
            self.fit_overlay(screen)
            self.update()  # Confirm the corrected geometry with a fresh frame.
            return
        self._overlay_screen = screen
        path = self._pending_preview
        if path is not None:
            self._build_deferred(path)
            if (generation != self._placement_generation
                    or self._pending_preview != path or not self.isVisible()):
                if self._placement_pending and self.isVisible():
                    self.update()
                return
            self._pending_preview = None
        self._place_panel()
        self._placement_frame_timer.stop()
        self._placement_pending = False
        self.panel.show()
        self._apply_mask()

    def _build_deferred(self, path: str):
        # Runs from a timer with the window already mapped and focused: an
        # exception here would leave it invisible, so show an error card.
        try:
            self._build_preview(path)
        except Exception:
            log.exception("preview failed: %s", path)
            self.clear_content()
            self.show_message("Could not preview this file.")

    def _reveal_without_ack(self):
        # shortcut: reveals even if placement may be off; fires only when the
        # compositor never acknowledges a frame, so the preview cannot stay hidden.
        if not self._placement_pending or not self.isVisible():
            return
        log.debug("no frame acknowledgement after 300 ms; revealing anyway")
        self._placement_frame_timer.stop()
        self._placement_finish_timer.stop()
        self._placement_pending = False
        path, self._pending_preview = self._pending_preview, None
        if path is not None:
            self._build_deferred(path)
        self._place_panel()
        self.panel.show()
        self._apply_mask()

    def eventFilter(self, watched, event):
        if watched is self._overlay_handle:
            if (event.type() == QEvent.Expose and self._placement_pending
                    and watched.isExposed()):
                self.update()  # Paint a transparent frame, not a timed guess.
            elif event.type() == QEvent.UpdateRequest:
                generation = self._placement_frame_generation
                self._placement_frame_generation = None
                if self._placement_pending and generation == self._placement_generation:
                    # Deliver pending output/configure events before deciding
                    # whether the acknowledged frame still matches placement.
                    self._placement_finish_generation = generation
                    self._placement_finish_timer.start(0)
                elif self._placement_pending and generation is not None:
                    self.update()  # An old frame cannot release a new preview.
        return super().eventFilter(watched, event)

    def _fit_after_screen_change(self):
        # Qt reports the output after mapping. Remap with the final size
        # already established, so the compositor centers that size rather
        # than retaining the old output's initial placement.
        remap = (self.isVisible()
                 and QGuiApplication.platformName().startswith("wayland"))
        if remap:
            self.hide()
        self.fit_overlay()
        if remap:
            self.show()
            self.raise_()
            self.activateWindow()

    def showEvent(self, event):
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None and handle is not self._overlay_handle:
            handle.screenChanged.connect(self._schedule_overlay_fit)
            handle.installEventFilter(self)
            self._overlay_handle = handle
        self.fit_overlay()

    def _place_panel(self):
        """Lay the panel out inside the overlay: centred unless dragged."""
        left, top, right, bottom = self._margins
        pw = min(self._panel_size.width(), self.width()) - left - right
        ph = min(self._panel_size.height(), self.height()) - top - bottom
        content = self.content.currentWidget()
        pix = content.pixmap() if isinstance(content, ImageLabel) else None
        if pix is not None and not pix.isNull():
            # Room around the image: ImageLabel's 12px padding, the 40px
            # titlebar, and the panel's 1px border plus (1, 0, 1, 1) layout
            # margins. Short of this the image is scaled a few px and blurs.
            pad_w, pad_h = 24 + 4, 24 + 40 + 3
            bounds = QSize(max(int(self.width() * 0.85) - pad_w, 1),
                           max(int(self.height() * 0.85) - pad_h, 1))
            source_size = pix.deviceIndependentSize().toSize()
            size = source_size.scaled(bounds.boundedTo(source_size), Qt.KeepAspectRatio)
            pw = max(min(480, self.width() - left - right), size.width() + pad_w)
            ph = max(min(360, self.height() - top - bottom), size.height() + pad_h)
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
        if self._placement_pending:
            # Keep the transparent placement window from intercepting clicks.
            # An empty QRegion would instead reset the native input mask.
            handle.setMask(QRegion(QRect(-1, -1, 1, 1)))
            return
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
        """Centre within the overlay and forget any drag.

        The compositor places the work-area-sized overlay. Wayland can
        report its global position as (0, 0), so mapping a screen's global
        centre back into the window is unreliable on secondary outputs,
        especially those to the left of or above the primary screen.
        """
        self._panel_pos = None
        target = QPoint(
            (self.width() - self.panel.width()) // 2,
            (self.height() - self.panel.height()) // 2,
        )
        self.panel.move(self._clamped(target))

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
        if self.current_path:
            path = self.current_path
            QDesktopServices.openUrl(
                QUrl(path) if ipc.is_remote_url(path)
                else QUrl.fromLocalFile(path)
            )
            self.dismiss("opened externally")

    def step_sibling(self, delta: int):
        # With a multi-file selection, ← → page through it (like Quick Look
        # on several selected files); otherwise walk the folder's siblings.
        if len(self.selection) > 1:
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
        # A stat, not a parse: catches a scheme change the watch missed
        # without reading kdeglobals on every file switch. A desktop plugin
        # delivers its changes as events and needs nothing here.
        if self._scheme_watcher is not None:
            self._scheme_file_settled()
        self.selection = [
            p if ipc.is_remote_url(p) else os.path.abspath(p)
            for p in resolve_remote_urls(paths)
        ]
        self.sel_index = max(0, min(index, len(self.selection) - 1))
        self.show_file(self.selection[self.sel_index])

    def show_file(self, path: str):
        if not ipc.is_remote_url(path):
            path = os.path.abspath(path)
        if (QGuiApplication.platformName().startswith("wayland")
                and (not self.isVisible() or self._placement_pending)):
            self.current_path = path  # A second invocation can still dismiss it.
            self._pending_preview = path
            self.clear_content()
            self.set_title(os.path.basename(path) or path)
            if not self._placement_pending:
                self._begin_overlay_placement()
        else:
            self._build_preview(path)
        self.fit_overlay()
        self.show()
        self.raise_()
        self.activateWindow()

    def _build_preview(self, path: str):
        # On Wayland this runs only after the transparent frame confirms the
        # assigned output. Every renderer and layout sees the same screen.
        remote = ipc.is_remote_url(path)
        if not remote:
            path = os.path.abspath(path)
        self.current_path = path
        self.clear_content()
        log.info("preview: %s", path)

        name = os.path.basename(path) or path
        self.set_title(name)
        self.titlebar.mode_btn.setVisible(False)  # show_html() re-enables
        self.titlebar.toc_btn.setVisible(False)   # _set_toc() re-enables

        if remote:
            # Only reached when kio-fuse is missing or could not mount it;
            # the log has kio-fuse's own reason.
            self.show_message(
                f"Cannot open a network location:\n{path}\n\n"
                "The share may be unreachable, or kio-fuse is not installed."
            )
        elif not os.path.exists(path):
            self.show_message(f"File not found:\n{path}")
        elif os.path.isdir(path):
            self.show_folder(path)
        else:
            mime = self.mime_db.mimeTypeForFile(path).name()
            ext = os.path.splitext(path)[1].lower()
            # This routing is the sandbox enforcement point. Every branch
            # below hands the file to a jailed worker (show_image, show_pdf,
            # show_anim, show_media) or reads plain bytes (text/fallback).
            # The one exception is HTML, which QtWebEngine parses in its own
            # Chromium renderer sandbox rather than in our jail;
            # QUICKVIEW_STRICT_SANDBOX=1 drops it to the source view for
            # anyone who would rather not rely on that.
            allow_webengine = os.environ.get("QUICKVIEW_STRICT_SANDBOX") != "1"
            if mime in ANIM_MIMES:
                self.show_anim(path)
            elif mime.startswith("image/") or ext in LAYERED_EXTENSIONS:
                self.show_image(path)
            elif mime == "application/pdf" or (
                ext in AI_EXTENSIONS and self.is_pdf(path)
            ):
                self.show_pdf(path)
            elif (
                mime == "text/html" or ext in (".html", ".htm")
            ) and allow_webengine:
                self.show_html(path)
            elif mime.startswith(("video/", "audio/")):
                self.show_media(path, video=mime.startswith("video/"))
            elif mime in EPUB_MIMES or ext in EPUB_EXTENSIONS:
                self.show_epub(path)
            elif mime in ARCHIVE_MIMES or ext in ARCHIVE_EXTENSIONS:
                self.show_archive(path, mime)
            elif mime in SPREADSHEET_MIMES or ext in SPREADSHEET_EXTENSIONS or (
                mime in LEGACY_SPREADSHEET_MIMES and self.office_suite_in_use()
            ):
                self.show_sheets(path, mime)
            elif mime in OFFICE_MIMES or (
                mime in SUITE_ONLY_MIMES and self.office_suite_in_use()
            ):
                self.show_office(path, mime)
            elif mime in MARKDOWN_MIMES or ext in MARKDOWN_EXTENSIONS:
                self.show_markdown(path)
            elif mime.startswith("text/") or ext in TEXT_EXTENSIONS:
                self.show_text(path)
            else:
                self.show_fallback(path, mime)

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
        # Placement is confirmed before decoding, so use this output's
        # bounds without combining dimensions from different monitors.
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
        label = ImageLabel()
        label.setPixmap(pix)
        self.content.addWidget(label)
        self.set_panel_size(pix.width() + 24, pix.height() + 24)
        self.set_title(f"{os.path.basename(path)}  —  {dims}")
        self._prefetch_neighbors()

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
        label = ImageLabel()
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
                        op: str = "pdf", page_w: int = 0):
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
        lay.setSpacing(12)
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
            self._set_theme_style(label, Template("background: $surface_alt;"))
            lay.addWidget(label, 0, Qt.AlignHCenter)
            self._pdf_labels.append(label)
            overlay = MatchOverlay(label)
            overlay.setGeometry(0, 0, w, h)
            self._pdf_overlays.append(overlay)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self._set_theme_style(scroll, Template("background: $bg;"))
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
        self._page_size = (
            int(avail.width() * 0.55), int(avail.height() * 0.85)
        )
        # Built after the panel has a size so the tree is laid out once.
        self._refresh_toc()
        self.titlebar.toc_btn.setVisible(bool(self._toc_entries))
        self.titlebar.toc_btn.setChecked(
            self._toc_open and bool(self._toc_entries)
        )
        self._size_page_view()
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
            btn.setText("Preview")
            self.show_text(path)
            return
        btn.setText("Code")

        avail = self.screen_avail()
        page_w = max(int(avail.width() * 0.55) - 44, 400)
        self._page_scale = scale = self.page_scale()
        try:
            st = os.stat(path)
        except OSError as exc:
            self.show_message(str(exc))
            return

        def page_key(i: int) -> str:
            return cache_key(path, st, page_w, 0, f"md-{BOOK_THEME}{i}@{scale:g}")

        toc_key = cache_key(path, st, page_w, 0, "toc2")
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
        extra = {"name": os.path.basename(path), "theme": BOOK_THEME}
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
        QScrollBar:vertical { background: $bg_alt; border: none; width: 10px; }
        QScrollBar::handle:vertical {
            background: $scroll_handle; border-radius: 5px; min-height: 30px;
        }
        QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
        QScrollBar::add-page, QScrollBar::sub-page { background: none; }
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
        self.titlebar.toc_btn.setVisible(bool(entries))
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
        self._set_theme_style(panel, self.TOC_STYLE)
        panel.setFixedWidth(TOC_WIDTH)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QLabel("Contents")
        head.setObjectName("tocHead")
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
        if self._page_size is None:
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
        """Ctrl+F: reveal the find row, if the preview has one."""
        if self._find_bar is None:
            return  # not searchable (or nothing open) — Ctrl+F does nothing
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
        self._set_theme_style(self._find_input, Template(
            "QLineEdit { background:$surface_alt; color:$text;"
            " border:1px solid $input_border; border-radius:$radius_btn;"
            " padding:5px 8px; }"
        ))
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
        self._set_theme_style(self._find_label, Template("color:$text_faint;"))
        prev_btn = QPushButton("‹")
        next_btn = QPushButton("›")
        close_btn = QPushButton("✕")
        for b, fn in (
            (prev_btn, lambda: self._find_step(-1)),
            (next_btn, lambda: self._find_step(+1)),
            (close_btn, self.close_find),
        ):
            b.setFixedWidth(28)
            self._set_theme_style(b, Template(
                "QPushButton { background:$surface_alt; color:$text;"
                " border:1px solid $input_border;"
                " border-radius:$radius_btn; padding:4px; }"
                "QPushButton:hover { background:$input_hover; }"
            ))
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
        if query and isinstance(self._find_scroll, TextView):
            hits = self._find_scroll.find_all(query)
            self._find_of = query
            self._find_capped = len(hits) > TEXT_MAX_MATCHES
            self._find_hits = hits[:TEXT_MAX_MATCHES]
            self._find_at = -1
            self._find_loose = False  # an earlier PDF search may have set it
            self._find_label.setText("no matches")
            self._paint_matches()
            self._find_step(+1)
            return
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

    def _update_find_label(self, capped: bool = None, loose: bool = None):
        if not self._find_hits:
            return
        if capped is not None:
            self._find_capped = capped
        if loose is not None:
            self._find_loose = loose
        total = f"{len(self._find_hits)}{'+' if self._find_capped else ''}"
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
        if isinstance(self._find_scroll, TextView):
            self._find_scroll.scroll_to(hit)
            return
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
        if isinstance(self._find_scroll, TextView):
            self._find_scroll.set_matches(self._find_hits, self._find_at)
            return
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
        # The placeholder's template goes too, or the next scheme change
        # would paint the grey back behind a rendered page.
        label.setProperty("quickviewThemeStyle", None)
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
            path, total, sizes, op=op, page_w=page_w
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
                    op=op, page_w=page_w,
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
            art.setPixmap(icon.pixmap(128, 128))
            lay.addWidget(art, 1)
            # Audio still needs a frame budget for cover art the decoder may
            # emit; keep it small.
            max_w, max_h = 640, 640

        controls = QHBoxLayout()
        controls.setContentsMargins(14, 0, 14, 0)
        play_btn = QPushButton("⏸")
        play_btn.setObjectName("openBtn")
        slider = SeekSlider(Qt.Horizontal)
        time_lbl = QLabel("0:00 / 0:00")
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
        speed_btn.setFixedSize(MEDIA_BUTTON_W, MEDIA_BUTTON_H)
        mute_btn.setFixedSize(MEDIA_BUTTON_W, MEDIA_BUTTON_H)
        controls.addWidget(play_btn)
        controls.addWidget(slider, 1)
        controls.addWidget(time_lbl)
        controls.addWidget(speed_btn)
        controls.addWidget(mute_btn)
        lay.addLayout(controls)

        self.content.addWidget(wrap)
        if video:
            self.set_panel_size(int(avail.width() * 0.6), int(avail.height() * 0.65))
        else:
            self.set_panel_size(520, 320)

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

        state = {"duration": 0, "playing": True, "rate": 1.0, "muted": False}
        fit_time_lbl()

        def on_frame(img: QImage):
            if surface is None:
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

        play_btn.clicked.connect(toggle)
        mute_btn.clicked.connect(toggle_mute)
        slider.sliderMoved.connect(
            lambda p: self.media.send({"t": "seek", "position": p})
        )

    # ---------------------------------------------------------------- text
    # Text goes through the jail like everything else, for one reason: the
    # highlighter. Pygments lexers are regexes, and a file written to make
    # one backtrack would wedge whichever process runs it — which must not
    # be the one holding the window and the IPC socket. The worker sends
    # back the text plus colour spans; the daemon paints ranges and parses
    # nothing. If the sandbox is unavailable, show_text_direct() below reads
    # the bytes here instead, unhighlighted.

    def show_text(self, path: str):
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
            if doc.get("truncated"):
                text += "\n\n[... truncated ...]"
            self._clear_widgets()
            self._show_text_widget(text, spans, styles)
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
            if truncated:
                text += "\n\n[... truncated ...]"
            self._clear_widgets()
            self._show_text_widget(text)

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

    def _show_text_widget(self, text: str, spans=(), styles=()):
        edit = TextView(text)
        if spans and styles:
            self._paint_spans(edit, spans, styles)
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._find_bar = self._build_find_bar()
        self._find_scroll = edit
        lay.addWidget(self._find_bar)
        lay.addWidget(edit, 1)
        self.content.addWidget(holder)
        self._size_for_text()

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
            btn.setText("Preview")
            self.show_text(path)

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
        self.show_file(path)

    def _show_html_rendered(self, path: str):
        from PySide6.QtWebEngineCore import (
            QWebEnginePage, QWebEngineProfile, QWebEngineSettings,
            QWebEngineUrlRequestInterceptor,
        )
        from PySide6.QtWebEngineWidgets import QWebEngineView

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

        view = QWebEngineView()
        page = QWebEnginePage(self._web_profile, view)
        view.setPage(page)
        view.load(QUrl.fromLocalFile(path))
        self.content.addWidget(view)
        avail = self.screen_avail()
        self.set_panel_size(int(avail.width() * 0.6), int(avail.height() * 0.8))

    def show_folder(self, path: str):
        try:
            entries = sorted(
                (e for e in os.listdir(path) if not e.startswith(".")),
                key=str.lower,
            )
        except OSError as exc:
            self.show_message(str(exc))
            return
        icon = self.icon_provider.icon(QFileIconProvider.IconType.Folder)
        listing = "\n".join(entries[:200])
        if len(entries) > 200:
            listing += f"\n... and {len(entries) - 200} more"

        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        head = QLabel()
        head.setAlignment(Qt.AlignCenter)
        head.setPixmap(icon.pixmap(96, 96))
        sub = QLabel(f"{len(entries)} items")
        sub.setAlignment(Qt.AlignCenter)
        body = TextView(listing)
        lay.addWidget(head)
        lay.addWidget(sub)
        lay.addWidget(body, 1)
        self.content.addWidget(wrap)
        self.set_panel_size(520, 560)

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

    def _show_archive_widget(self, path: str, listing: dict, entries: list):
        rows = []
        for entry in entries:
            try:
                name, size = entry
            except (TypeError, ValueError):
                continue
            rows.append(
                f"{name}    {human_size(size)}" if size else str(name)
            )
        if listing.get("truncated"):
            # count is a floor, not a total, when the lister stopped early —
            # subtracting from it would invent a number.
            if listing.get("count_exact", True):
                rows.append(f"... and {listing.get('count', 0) - len(rows)} more")
            else:
                rows.append("... and more")

        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        head = QLabel()
        head.setAlignment(Qt.AlignCenter)
        # The themed mime icon (a package for archives), falling back to the
        # provider's generic one when the icon theme has nothing.
        mime = self.mime_db.mimeTypeForFile(path)
        themed = QIcon.fromTheme(mime.iconName())
        if themed.isNull():
            themed = QIcon.fromTheme(mime.genericIconName())
        if themed.isNull():
            themed = self.icon_provider.icon(QFileInfo(path))
        head.setPixmap(themed.pixmap(96, 96))
        count = listing.get("count", len(rows))
        exact = listing.get("count_exact", True)
        summary = f"{count} items" if exact else f"{count}+ items"
        if listing.get("total"):
            size = human_size(listing["total"])
            summary += f"  ·  {size} uncompressed" if exact else (
                f"  ·  over {size} uncompressed"
            )
        sub = QLabel(summary)
        sub.setAlignment(Qt.AlignCenter)
        body = TextView("\n".join(rows))
        lay.addWidget(head)
        lay.addWidget(sub)
        lay.addWidget(body, 1)
        self.content.addWidget(wrap)
        self.set_panel_size(640, 620)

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
        QScrollBar:vertical, QScrollBar:horizontal {
            background: $bg; border: none;
        }
        QScrollBar:vertical { width: 10px; }
        QScrollBar:horizontal { height: 10px; }
        QScrollBar::handle {
            background: $scroll_handle; border-radius: 5px; min-height: 30px;
            min-width: 30px;
        }
        QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
        QScrollBar::add-page, QScrollBar::sub-page { background: none; }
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
        self._set_theme_style(wrap, self.SHEET_STYLE)

        status = QLabel()
        self._set_theme_style(status, Template(
            "color:$text_status; font-size:11px; padding:5px 12px;"
            "background-color:$bg;"
        ))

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
        table.setProperty("quickviewHeaderRow", header_row)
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


def resolve_remote_urls(paths: list) -> list:
    """Map smb://, sftp://… URLs to local paths through kio-fuse.

    The service menu asks KIO for local files (%F), so Dolphin normally
    does this itself; this covers a stale service menu from an older
    install and `quickview smb://…` from a terminal. A URL kio-fuse cannot
    mount is left as is, and show_file() explains why it cannot open.
    """
    if not any(ipc.is_remote_url(p) for p in paths):
        return paths
    from PySide6.QtDBus import QDBusConnection, QDBusInterface

    vfs = QDBusInterface(
        "org.kde.KIOFuse", "/org/kde/KIOFuse", "org.kde.KIOFuse.VFS",
        QDBusConnection.sessionBus(),
    )
    # The call blocks the UI, and a host that drops packets would otherwise
    # hold it for D-Bus's 25 s default.
    vfs.setTimeout(10000)
    out = []
    for p in paths:
        if ipc.is_remote_url(p) and vfs.isValid():
            reply = vfs.call("mountUrl", p)
            args = reply.arguments()
            if args and isinstance(args[0], str) and args[0].startswith("/"):
                p = args[0]
            else:
                log.warning("kio-fuse could not mount %s: %s",
                            p, reply.errorMessage())
        out.append(p)
    return out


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
            new_paths = resolve_remote_urls(ipc.decode_request(bytes(buf)))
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
