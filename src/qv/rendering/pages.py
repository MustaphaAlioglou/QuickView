#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""Page geometry, reading palettes and shared QTextDocument rasterization."""

# PNG quality 80 ≈ zlib level 2: encodes in roughly half the time of the
# default for ~20% larger files — the right trade for a preview a human is
# waiting on. Every encode below uses it.
PNG_QUALITY = 80
# A rendered page, in pixels. Width comes from the caller (the panel width);
# the ratio is A4's, which is what these documents are written for.
PAGE_RATIO = 297 / 210

# A PDF may declare any page geometry it likes, and the height is derived
# from the requested width: a 1 pt x 10000 pt page asks for a ten-million
# pixel column, i.e. tens of GB of QImage. The jail has no memory limit of
# its own, so the bound has to be here.
PDF_MAX_PAGE_PX = 10000
# A search that matches half the document is not a useful answer, and every
# hit costs a getSelectionAtIndex call and a rectangle on the wire.
PDF_MAX_HITS = 500
OUTLINE_MAX_TITLE = 200
EPUB_MAX_TOC = 500

# How a book is painted. A preview of a novel is something a person reads
# for minutes rather than glances at, so the page colours are a setting —
# see config.book_theme. Only the page is themed: the panel around it is
# application chrome and stays as it is.
BOOK_THEMES = {
    "paper": {"bg": "#ffffff", "fg": "#141414", "head": "#000000",
              "muted": "#555555"},
    "sepia": {"bg": "#f4ecd8", "fg": "#4a3f35", "head": "#33291f",
              "muted": "#7a6a58"},
    "dark": {"bg": "#1e1e21", "fg": "#d6d6da", "head": "#ffffff",
             "muted": "#9a9aa2"},
    # gruvbox, from the palette itself: bg0/fg1 for the page, bright yellow
    # (dark) and neutral orange (light) for headings, gray for quotations.
    "gruvbox-dark": {"bg": "#282828", "fg": "#ebdbb2", "head": "#fabd2f",
                     "muted": "#a89984"},
    "gruvbox-light": {"bg": "#fbf1c7", "fg": "#3c3836", "head": "#af3a03",
                      "muted": "#7c6f64"},
}
DEFAULT_BOOK_THEME = "paper"


def book_theme(name: str) -> dict:
    """The named palette, or the default. An unknown name is a typo in a
    config file, which must not stop a book from opening."""
    return BOOK_THEMES.get(
        (name or "").strip().lower(), BOOK_THEMES[DEFAULT_BOOK_THEME]
    )


def _encode(img, fmt: str = "PNG", quality: int = PNG_QUALITY) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not img.save(buf, fmt, quality):
        raise RuntimeError(f"{fmt} encode failed")
    return bytes(buf.data())


def _scaled_px(w: int, h: int, scale: float) -> tuple:
    """(w, h, scale actually used) for a page drawn at a pixel ratio.

    The ratio is clamped to [1, 4] — it comes from the daemon, but it is
    still a number that sizes an allocation — and shrunk further if it
    would take the page past PDF_MAX_PAGE_PX. The ratio used is what the
    page's "QuickView:Scale" chunk records, so the daemon always divides by
    the factor that was really applied rather than the one it asked for.
    """
    try:
        scale = min(max(float(scale), 1.0), 4.0)
    except (TypeError, ValueError):
        scale = 1.0
    # w and h are already within PDF_MAX_PAGE_PX, so this never goes below 1.
    scale = max(1.0, min(scale, PDF_MAX_PAGE_PX / max(w, h, 1)))
    return max(1, round(w * scale)), max(1, round(h * scale)), scale


def _document_pages(doc, page_w: int, page_h: int, count: int, start: int,
                    background: str = "#ffffff", scale: float = 1.0,
                    last_h: int = None, page_count: int = None,
                    chunks: dict = None):
    """Yield (count, png) for a laid-out QTextDocument, page by page.

    Shared by the office and EPUB paths: both end up with one long document
    that is sliced into page-sized images here, so a book and a report are
    cut, painted and counted by the same code.
    """
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QPainter

    colour = QColor(background)
    if not colour.isValid():
        colour = QColor("#ffffff")
    # The layout stays at page_w — that is what the headings, chapters and
    # search positions are measured in — and only the painting is scaled,
    # so a 1.5x screen gets the same page with 1.5x the pixels.
    sw, sh, used = _scaled_px(page_w, page_h, scale)
    for index in range(max(start, 0), count):
        # A continuous document (Markdown) ends on a short tile rather than
        # padding the last one out to a full page of empty background.
        tile_h = page_h
        if last_h is not None and index == count - 1:
            tile_h = max(1, min(last_h, page_h))
        tile_sh = max(1, round(sh * tile_h / page_h))
        page = QImage(sw, tile_sh, QImage.Format.Format_RGB32)
        page.fill(colour)
        painter = QPainter(page)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.scale(sw / page_w, sh / page_h)
        painter.translate(0, -index * page_h)
        painter.setClipRect(QRectF(0, index * page_h, page_w, tile_h))
        doc.drawContents(painter, QRectF(0, index * page_h, page_w, tile_h))
        painter.end()
        page.setText("QuickView:PageCount",
                     str(page_count if page_count is not None else doc.pageCount()))
        for key, value in (chunks or {}).items():
            page.setText(key, value)
        page.setText("QuickView:Scale", "%.4f" % used)
        yield count, _encode(page)
