#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""Decoders for untrusted files, shared by the jailed worker and the CLI
helpers.

Nothing in here may run in the daemon: every function takes a QIODevice (an
fd the daemon passed over SCM_RIGHTS) or a path and hands it to a Qt parser.
workers/preview.py calls these inside bubblewrap; image.py / pdf.py are the
standalone one-shot equivalents kept for debugging and for the no-worker
fallback path.
"""

from qv.images.decode import decode_image

# Same-name aliases keep the existing renderer API without forwarding calls.
from qv.rendering.document_io import (
    OFFICE_MAX_MEMBER_BYTES as OFFICE_MAX_MEMBER_BYTES, OFFICE_MAX_THUMB_BYTES,
    _member_xml, _rewound, _stash_image,
)
from qv.rendering.epub import (
    EPUB_MAX_CHARS as EPUB_MAX_CHARS, EPUB_MAX_IMAGES as EPUB_MAX_IMAGES,
    EPUB_MAX_SPINE_ITEMS as EPUB_MAX_SPINE_ITEMS,
    _epub_chunks as _epub_chunks, _epub_parts as _epub_parts,
    _zip_path as _zip_path, _zip_target as _zip_target,
    epub_pages as epub_pages, search_epub as search_epub,
)
from qv.rendering.markdown import (
    MARKDOWN_MAX_BYTES as MARKDOWN_MAX_BYTES, QColor_lightness as QColor_lightness,
    _fragments as _fragments, _highlight_markdown_code as _highlight_markdown_code,
    _label_markdown_images as _label_markdown_images, _strip_markdown_html as _strip_markdown_html,
    _theme_markdown as _theme_markdown, markdown_html as markdown_html,
    markdown_pages as markdown_pages,
)
from qv.rendering.pages import (
    BOOK_THEMES as BOOK_THEMES, DEFAULT_BOOK_THEME as DEFAULT_BOOK_THEME,
    EPUB_MAX_TOC as EPUB_MAX_TOC, OUTLINE_MAX_TITLE, PAGE_RATIO, PDF_MAX_HITS,
    PDF_MAX_PAGE_PX, PNG_QUALITY as PNG_QUALITY, _document_pages, _encode, _scaled_px,
    book_theme as book_theme,
)
from qv.rendering.sheets import (
    DOC_REL as DOC_REL, ODF_OFFICE as ODF_OFFICE, ODF_TABLE, ODF_TEXT, REL as REL, SS,
    SHEET_MAX_CELL_CHARS, SHEET_MAX_COLS, SHEET_MAX_ROWS, SHEET_MAX_SHEETS,
    _classify_format as _classify_format, _col_index as _col_index,
    _format_number as _format_number, _sheet_payload, _workbook_sheets, _xlsx_entries,
)
from qv.rendering.text import _escape, text_stats

# Cache-only, and only for images with no alpha — see encode_cached.
JPEG_QUALITY = 85

# Above this, a file is shown as plain text. Pygments is a regex machine and
# the cost climbs with size: measured here, 83 KiB of Python lexes in 109 ms,
# but 1 MiB takes 1.5 s and yields a quarter of a million tokens — slower
# than the preview it is meant to decorate, and a payload bigger than the
# file itself.
HIGHLIGHT_MAX_BYTES = 256 * 1024

# An archive listing is a preview, not a file manager: enough entries to see
# what is in there, and a count for the rest.
ARCHIVE_MAX_ENTRIES = 5000
ARCHIVE_LIST_BYTES = 8 * 1024 * 1024
# A member pulled out of an archive to preview it. Held in memory in the
# jail and then in a private tmpfs, so it is bounded like everything else.
ARCHIVE_MEMBER_MAX = 256 * 1024 * 1024
# Archive helpers, by absolute path: the jail runs --clearenv, so there is no
# PATH to search, and the user's own PATH may point at a conda build that
# does not exist inside the jail.
ARCHIVE_TOOLS = (
    ("/usr/bin/bsdtar", ["-tf"]),
    ("/usr/bin/7z", ["l", "-slt"]),
    ("/usr/bin/unrar", ["lb"]),
)

# Outline bounds. A generated PDF can carry a bookmark per paragraph, and a
# sidebar with ten thousand rows in it is not a table of contents.
PDF_MAX_OUTLINE = 2000


def encode_cached(img, quality=JPEG_QUALITY) -> bytes:
    """Encode a preview for the daemon's disk cache.

    JPEG for photographs: a preview-sized image costs ~24 ms to write and
    ~11 ms to read back against PNG's ~111 and ~37, and lands in a tenth of
    the space, so the fixed cache holds ten times as many previews before
    it starts evicting. The loss at this quality is invisible at preview
    size, and this is a cache — the original is never touched.

    PNG whenever the image really is transparent somewhere, because JPEG
    has no alpha and a transparent logo would come back on a black square.
    Qt writes the "QuickView:OrigSize" tEXt chunk into a JPEG comment
    marker, so the dimensions the cache-hit path reads survive either way.
    """
    if img.hasAlphaChannel() and not _is_opaque(img):
        return _encode(img)
    return _encode(img, "JPG", quality)


def _is_opaque(img) -> bool:
    """Whether every pixel is fully opaque.

    hasAlphaChannel() answers about the *format*, not the pixels, and a
    great many opaque images decode to ARGB32 anyway — screenshots and most
    PNGs among them. Trusting it alone cached those as multi-megabyte PNGs
    when a 200 KB JPEG would do. The scan is ~2 ms on a preview-sized image
    against the ~80 ms PNG encode it avoids, and it runs in the worker
    after the picture is already on screen.
    """
    from PySide6.QtGui import QImage

    if img.format() != QImage.Format.Format_ARGB32:
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
    width, height = img.width(), img.height()
    row_len = width * 4
    stride = img.bytesPerLine()
    data = bytes(img.constBits())
    if stride == row_len:  # no row padding: one slice does the whole image
        return data[3::4].count(0xFF) == width * height
    # Qt pads rows to a 4-byte boundary; the padding is not pixel data and
    # must not be counted, so walk row by row.
    for y in range(height):
        start = y * stride
        if data[start:start + row_len][3::4].count(0xFF) != width:
            return False
    return True


def raw_frame(img) -> tuple:
    """(pixel bytes, geometry) for handing an image over a local socket.

    PNG costs ~100 ms to write and ~30 ms to read back for a preview-sized
    photo — more than the decode it follows — and buys nothing between two
    processes on the same machine. Raw ARGB32 is ~0.4 ms each way. BMP is
    the obvious middle ground and is wrong: Qt's BMP writer drops the alpha
    channel, so transparent PNGs and SVGs would come back opaque.

    The geometry travels beside the bytes because the receiver cannot infer
    stride: Qt pads rows, so bytesPerLine is not always width * 4.
    """
    from PySide6.QtGui import QImage

    if img.format() != QImage.Format.Format_ARGB32:
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
    return bytes(img.constBits()), {
        "w": img.width(), "h": img.height(),
        "stride": img.bytesPerLine(), "fmt": "argb32",
    }


def render_image(source, max_w: int, max_h: int) -> bytes:
    """Decode one image, downscaled to fit max_w x max_h, as PNG bytes.

    The original dimensions travel along in a "QuickView:OrigSize" tEXt
    chunk. `source` is a path or a QIODevice.
    """
    img, orig = decode_image(source, max_w, max_h)
    img.setText("QuickView:OrigSize", orig)
    return _encode(img)


def _open_pdf(source):
    """Load a PDF, raising rather than returning a half-built document."""
    from PySide6.QtPdf import QPdfDocument

    doc = QPdfDocument()
    # The path overload returns an Error; the QIODevice one returns None and
    # reports through error()/status() instead. Ask the document either way.
    err = doc.load(source)
    if err is None:
        err = doc.error()
    if err != QPdfDocument.Error.None_:
        raise RuntimeError(f"pdf load failed: {err}")
    return doc


def _page_px(doc, i: int, page_w: int) -> tuple:
    """(width, height) in pixels for page i rendered at page_w.

    Shared by render_pdf and search_pdf on purpose. Search maps a match's
    bounding rectangle from points into this pixel space, so the two must
    agree exactly — if they drift, every highlight lands in the wrong place,
    and only on the page shapes that hit the clamps below.
    """
    pt = doc.pagePointSize(i)
    w = max(min(page_w, PDF_MAX_PAGE_PX), 1)
    h = max(1, round(w * pt.height() / max(pt.width(), 1)))
    if h > PDF_MAX_PAGE_PX:
        # Absurdly tall page: keep the aspect ratio and let it be narrow
        # rather than allocating by its declared height.
        h = PDF_MAX_PAGE_PX
        w = max(1, round(h * pt.width() / max(pt.height(), 1)))
    return w, h


def _flatten(text: str, drop_spaces: bool = False) -> tuple:
    """Casefold and normalize whitespace, keeping a map back to the original.

    A PDF's text layer breaks lines with \r\n, so a phrase the reader sees
    as continuous ("degree of Master") is not continuous in the string.
    Collapsing every run of whitespace to one space makes the phrase
    findable; the returned list maps each flattened index back to its index
    in `text`, which is what getSelectionAtIndex needs to place the match.

    drop_spaces removes whitespace altogether, for the fallback described in
    search_pdf: some PDFs position their glyphs instead of emitting spaces,
    and Qt's extractor hands those back as "accordingtoyoursoftskills".
    """
    out, back, space = [], [], False
    for i, ch in enumerate(text):
        if ch.isspace():
            if drop_spaces:
                continue
            if out and not space:  # one space per run, never a leading one
                out.append(" ")
                back.append(i)
                space = True
            continue
        space = False
        low = ch.casefold()
        # casefold can expand (ß -> ss); every produced char points at the
        # single source character it came from, so the map stays aligned.
        out.append(low)
        back.extend([i] * len(low))
    while out and out[-1] == " ":
        out.pop()
        back.pop()
    return "".join(out), back


def search_pdf(source, query: str, page_w: int, max_pages: int,
               max_hits: int = PDF_MAX_HITS) -> dict:
    """Case-insensitive substring search, as rectangles in page pixels.

    Returns {"matches": [{"page": n, "rects": [[x, y, w, h], ...]}, ...],
    "capped": bool} — one entry per match, and one rectangle per line it
    spans. The
    daemon holds no PDF parser, so the text extraction and the geometry both
    happen in here and it receives something it can paint directly.

    Only the pages the viewer actually shows are searched: a hit reported on
    page 73 of a document that stops rendering at 50 is worse than silence.
    """
    if not _flatten(query)[0]:
        return {"matches": [], "capped": False}

    doc = _open_pdf(source)
    pages = [doc.getAllText(i).text() for i in range(min(doc.pageCount(),
                                                        max_pages))]
    out = _scan(doc, pages, query, page_w, max_hits, drop_spaces=False)
    # Nothing found and the query has a space in it? Try again ignoring
    # spaces entirely. Qt's getAllText does not always reconstruct the gaps
    # between glyphs, so a page that reads "soft skills" can extract as
    # "softskills" and no amount of whitespace *collapsing* will match it.
    # Only as a fallback, and only for multi-word queries: matching without
    # spaces would otherwise let "the rap" hit "therapy".
    if not out["matches"] and any(c.isspace() for c in query.strip()):
        loose = _scan(doc, pages, query, page_w, max_hits, drop_spaces=True)
        if loose["matches"]:
            loose["loose"] = True
            return loose
    return out


def _scan(doc, pages: list, query: str, page_w: int, max_hits: int,
          drop_spaces: bool) -> dict:
    """One search pass over already-extracted page text."""
    needle = _flatten(query, drop_spaces)[0]
    matches = []
    if not needle:
        return {"matches": [], "capped": False, "loose": False}
    for i, page_text in enumerate(pages):
        hay, back = _flatten(page_text, drop_spaces)
        if not hay:
            continue
        w_px, h_px = _page_px(doc, i, page_w)
        pt = doc.pagePointSize(i)
        sx = w_px / max(pt.width(), 1)
        sy = h_px / max(pt.height(), 1)
        at = hay.find(needle)
        while at != -1:
            # back[] maps flattened offsets to real ones: a phrase broken
            # over a line is contiguous in `hay` but not in the page text.
            start = back[at]
            end = back[at + len(needle) - 1]
            sel = doc.getSelectionAtIndex(i, start, end - start + 1)
            if sel.isValid():
                # bounds(), not boundingRectangle(): a match crossing a line
                # gets one polygon per line, where the single bounding box
                # would be a slab covering both lines and the gap between.
                rects = []
                for poly in sel.bounds():
                    r = poly.boundingRect()
                    rects.append([
                        round(r.x() * sx), round(r.y() * sy),
                        max(1, round(r.width() * sx)),
                        max(1, round(r.height() * sy)),
                    ])
                if rects:
                    matches.append({"page": i, "rects": rects})
                    if len(matches) >= max_hits:
                        return {"matches": matches, "capped": True,
                                "loose": False}
            at = hay.find(needle, at + 1)
    return {"matches": matches, "capped": False, "loose": False}


def render_pdf(source, page_w: int, max_pages: int, start: int = 0,
               scale: float = 1.0, renderer: str = "qtpdf"):
    """Yield (page_count, png_bytes) for pages start..max_pages-1.

    Every yielded page carries the document's real page count in a
    "QuickView:PageCount" tEXt chunk — it can exceed the number of pages
    streamed when the cap truncates. Pages are yielded one at a time so the
    caller can show page 1 before the rest exist. start skips pages the
    caller already has (a partially cached document resumes there instead
    of re-rendering the prefix).

    scale is the screen's device pixel ratio: the page keeps its page_w
    geometry — the one search and the outline are measured in — but is
    rendered with scale times the pixels, so a 1.5x screen shows it sharp
    instead of stretching it. See _scaled_px.
    """
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QImage, QPainter

    doc = _open_pdf(source)
    total = doc.pageCount()
    count = min(total, max_pages)
    for i in range(max(start, 0), count):
        w, h = _page_px(doc, i, page_w)
        sw, sh, used = _scaled_px(w, h, scale)
        rendered = doc.render(i, QSize(sw, sh))
        if rendered.isNull():
            raise RuntimeError(f"render failed on page {i}")
        # Qt renders onto transparency: a PDF paints its glyphs but almost
        # never its own page background, so the raw image is black text on
        # nothing. Composite it over white to get the sheet of paper the
        # reader expects (and drop the alpha channel while we're at it).
        img = QImage(rendered.size(), QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.white)
        painter = QPainter(img)
        painter.drawImage(0, 0, rendered)
        painter.end()
        img.setText("QuickView:PageCount", str(total))
        img.setText("QuickView:Renderer", renderer)
        img.setText("QuickView:Scale", "%.4f" % used)
        yield count, _encode(img)


def pdf_outline(source, page_w: int, max_pages: int,
                max_entries: int = PDF_MAX_OUTLINE) -> list:
    """The document's bookmarks, flattened: [{title, level, page, y}, ...].

    Qt builds the outline as a tree model, which is walked here rather than
    in the daemon: the daemon owns no PDF parser, and shipping a model over
    a socket is not a thing. Entries past the last rendered page are
    dropped — an outline row that cannot scroll anywhere is a dead link.

    y is where on its page the destination sits, in the pixels the page will
    be rendered at. A section is not a page: five subsections of one chapter
    share page 7 of the sample this was built against, and without y all
    five scroll to the same place — which, on a page taller than the window,
    looks like the sidebar doing nothing at all.
    """
    from PySide6.QtCore import QModelIndex
    from PySide6.QtPdf import QPdfBookmarkModel

    doc = _open_pdf(source)
    model = QPdfBookmarkModel()
    model.setDocument(doc)
    role = QPdfBookmarkModel.Role
    limit = min(doc.pageCount(), max_pages)
    out = []

    def walk(parent, level: int):
        for row in range(model.rowCount(parent)):
            if len(out) >= max_entries:
                return
            index = model.index(row, 0, parent)
            title = (model.data(index, role.Title.value) or "").strip()
            try:
                page = int(model.data(index, role.Page.value) or 0)
            except (TypeError, ValueError):
                page = 0
            if title and 0 <= page < limit:
                out.append({
                    "title": title[:OUTLINE_MAX_TITLE],
                    "level": min(level, 5),
                    "page": page,
                    "y": _outline_y(doc, page, page_w,
                                    model.data(index, role.Location.value)),
                })
            walk(index, level + 1)

    walk(QModelIndex(), 0)
    return out


def _outline_y(doc, page: int, page_w: int, location) -> int:
    """A bookmark's destination as an offset down the rendered page.

    The model gives it in points from the top of the page; the daemon
    scrolls in the pixels the page was rendered at.
    """
    if location is None:
        return 0
    _w, h_px = _page_px(doc, page, page_w)
    height_pt = doc.pagePointSize(page).height()
    if height_pt <= 0:
        return 0
    try:
        y_pt = float(location.y())
    except (AttributeError, TypeError, ValueError):
        return 0
    return max(0, min(h_px - 1, round(y_pt * h_px / height_pt)))


def render_anim(source, max_w: int, max_h: int, max_frames: int, max_bytes: int):
    """Yield (frame_count, delay_ms, png_bytes) for an animation.

    Decoding every frame here is what lets the daemon animate a GIF without
    ever running QMovie — it just cycles pixmaps on a timer. Stops early at
    max_frames or once max_bytes of decoded RGB has been produced, so a
    header claiming 100k frames costs bounded memory; the caller falls back
    to a still image when nothing decodes.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QMovie

    movie = QMovie(source)
    if not movie.isValid():
        raise RuntimeError("not a valid animation")
    movie.setCacheMode(QMovie.CacheMode.CacheNone)
    # frameCount() is 0 for formats that don't declare one; treat that as
    # "stream until jumpToNextFrame fails".
    declared = movie.frameCount()
    count = min(declared, max_frames) if declared > 0 else max_frames

    movie.jumpToFrame(0)
    spent = 0
    for i in range(count):
        img = movie.currentImage()
        if img.isNull():
            break
        delay = max(movie.nextFrameDelay(), 10)
        if img.width() > max_w or img.height() > max_h:
            img = img.scaled(
                max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        if i == 0:
            img.setText("QuickView:OrigSize", f"{img.width()}×{img.height()}")
        spent += img.width() * img.height() * 4
        yield count, delay, _encode(img)
        if spent >= max_bytes or not movie.jumpToNextFrame():
            break


# Interpreters whose name is not the lexer's name, or that Pygments has no
# alias for at all. Everything resolvable on its own is deliberately absent:
# bash, sh, zsh, ksh, fish, python, perl, ruby, php, lua, awk, tcl, julia,
# groovy, scala, pwsh, racket, elixir, crystal, raku, ocaml, make, csh, zig.
_SHEBANG_ALIASES = {
    "node": "javascript", "nodejs": "javascript", "bun": "javascript",
    "deno": "typescript", "ts-node": "typescript",
    "dash": "bash", "rscript": "r", "tclsh": "tcl", "wish": "tcl",
    "guile": "scheme", "sbcl": "common-lisp",
    "runhaskell": "haskell", "escript": "erlang",
    "osascript": "applescript",
}

# Names Pygments resolves to something unrelated. "v" is the V language, but
# get_lexer_by_name("v") hands back Verilog — colouring a V script as Verilog
# is worse than leaving it plain.
_SHEBANG_DENY = frozenset({"v"})


OUTLINE_MAX_SYMBOLS = 800


def _outline_kind(ttype) -> str:
    """One letter for a definition token, "" for anything else."""
    from pygments.token import Name

    if ttype in Name.Class:
        return "C"
    if ttype in Name.Function:
        return "f"
    if ttype in Name.Namespace:
        return "N"
    return ""


def _shebang_lexer(text: str):
    """The lexer a `#!` line names, or None.

    Deliberately *not* guess_lexer(): that runs every lexer's analyse_text()
    over the content, which is the slow, regex-heavy surface the filename
    path above exists to avoid — and it is wrong often enough to matter
    (`#!/usr/bin/env node` and `#!/usr/bin/awk -f` both guess "Text only").
    Reading the interpreter's name is exact and costs one split.
    """
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound

    if not text.startswith("#!"):
        return None
    # Capped: the "line" of a minified one-liner can be the whole file, and
    # nothing past a handful of arguments is ever the interpreter.
    line = text.split("\n", 1)[0][2:2 + 200].strip()
    parts = line.split()
    if not parts:
        return None

    prog = parts[0].rsplit("/", 1)[-1]
    if prog == "env":
        # `env -S deno run --allow-net`, `env FOO=bar python3` — the
        # interpreter is the first token that is neither a flag nor an
        # assignment. Without this, every `#!/usr/bin/env x` reads as "env".
        for token in parts[1:]:
            if token.startswith("-") or "=" in token:
                continue
            prog = token.rsplit("/", 1)[-1]
            break
        else:
            return None

    prog = prog.lower()
    if prog in _SHEBANG_DENY:
        return None

    # python3.12 -> python, ruby2.7 -> ruby, node20 -> node -> javascript.
    # The stripped name goes through the alias table too, or a versioned
    # interpreter that needs an alias would miss it.
    stripped = prog.rstrip("0123456789.")
    for candidate in (_SHEBANG_ALIASES.get(prog, prog),
                      _SHEBANG_ALIASES.get(stripped, stripped)):
        if not candidate:
            continue
        try:
            return get_lexer_by_name(candidate, ensurenl=False, stripnl=False)
        except ClassNotFound:
            continue
    return None


def _subtitle_cues(text, ext):
    import html
    import re

    cues = []
    if ext in ("ass", "ssa"):
        for line in text.splitlines():
            if line.lower().startswith("dialogue:"):
                fields = line.split(",", 9)
                if len(fields) == 10:
                    body = re.sub(r"\{[^{}]*\}", "", fields[9])
                    cues.append([fields[1], fields[2], body.replace(r"\N", "\n").replace(r"\n", "\n")])
    else:
        for block in re.split(r"\n[ \t]*\n", text):
            lines = block.strip().splitlines()
            if not lines or lines[0].startswith(("NOTE", "STYLE", "REGION")):
                continue
            for i, line in enumerate(lines[:2]):
                times = line.split()
                if len(times) >= 3 and times[1] == "-->":
                    body = re.sub(r"<[^<>\n]+>", "", "\n".join(lines[i + 1:]))
                    cues.append([times[0], times[2], html.unescape(body)])
                    break
    return cues


def _shiki_spans(text, languages, theme):
    import json
    from pathlib import Path
    import subprocess

    script = Path(__file__).resolve().parents[2] / "shiki" / "highlight.mjs"
    try:
        result = subprocess.run(
            ["node", "--max-old-space-size=128", str(script)],
            input=json.dumps({"text": text, "languages": languages, "theme": theme}).encode(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, check=True,
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def highlight_text(source, name: str, limit: int, style_name: str = "one-dark",
                   *, shiki_theme=None, on_preview=None, excerpt=False, language=None, styles=None) -> dict:
    """Read a text file and return it with colour spans for its syntax.

    Returns {"text", "truncated", "spans", "styles", "lexer"}. `spans` is a
    list of [start, length, style_index] over the *characters* of "text";
    only tokens that differ from the default colour are listed, and adjacent
    runs sharing a colour are merged, which is what keeps the result far
    smaller than the file.

    This runs in the jail on purpose. Pygments lexers are regexes, and a file
    crafted to make one backtrack would otherwise wedge the daemon that owns
    the window and the IPC socket; in here the worker's watchdog kills it and
    the daemon shows the file unhighlighted.
    """
    ext = name.lower().rsplit(".", 1)[-1]
    binary = ext in ("gguf", "safetensors", "npy", "npz")
    if binary:
        limit = min(limit, 4096)
    if hasattr(source, "read"):
        data = bytes(source.read(limit + 1))
    else:
        with open(source, "rb") as fh:
            data = fh.read(limit + 1)
    if binary or data.startswith(b"bplist00"):
        limit = min(limit, 4096)
        text = "\n".join(f"{i:08x}  {data[i:i+16].hex(' ')}" for i in range(0, min(len(data), limit), 16))
        return {"text": text, "lexer": "Hex", "truncated": len(data) > limit, "limit": limit}
    truncated = len(data) > limit
    raw = data[:limit]
    utf16 = raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    text = raw.decode("utf-16" if utf16 else "utf-8", errors="replace")
    stats = None if excerpt else text_stats(raw, text)
    # Normalised here, before anything measures an offset: the daemon's
    # QTextDocument stores "\n" line ends, so lexing "\r\n" text would put
    # every span one character further off with each line.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]
    if excerpt:
        return {"text": text}

    out = {"text": text, "truncated": truncated, "spans": [], "styles": [],
           "lexer": None, "stats": stats, "outline": []}
    if ext in ("srt", "vtt", "ass", "ssa"):
        out["cues"] = _subtitle_cues(text, ext)
        out["lexer"] = ext.upper()
        return out
    if len(text) > HIGHLIGHT_MAX_BYTES:
        return out
    try:
        from pygments import lex
        from pygments.lexers import get_lexer_by_name, get_lexer_for_filename
        from pygments.styles import get_style_by_name
        from pygments.token import Token
        from pygments.util import ClassNotFound
    except ImportError:
        return out  # highlighting is optional; plain text is a fine preview

    # By filename first. guess_lexer() is never used: it runs every lexer's
    # analyse_text() over the content, which is both slow and a lot more
    # regex surface. ensurenl=False keeps the text identical to what the
    # daemon shows, so the offsets below stay valid.
    try:
        if language:
            lexer = get_lexer_by_name(language, ensurenl=False, stripnl=False)
        else:
            lexer = get_lexer_for_filename(name, ensurenl=False, stripnl=False)
        out["match"] = "Open As" if language else "Filename"
    except ClassNotFound:
        # No usable extension — a personal script like ~/bin/deploy. The
        # text is already read and decoded above, so its `#!` line costs
        # nothing to consult. An extension Pygments *does* know always
        # wins; this only fills the gap where there is none.
        lexer = _shebang_lexer(text)
        out["match"] = "Interpreter" if lexer else "File Rule"
        if lexer is None:
            lower = name.lower()
            alias = {
                "cts": "ts", "command": "bash", "env": "bash", "jsonc": "json",
                "xcstrings": "json", "har": "json",
                "tfvars": "terraform", "csproj": "xml", "opml": "xml",
                "otio": "json", "code-workspace": "json", "glsl": "glsl",
                "metal": "cpp", "svelte": "html",
                "make": "make", "dockerfile": "docker", "gitignore": "bash",
                "gitattributes": "bash", "editorconfig": "ini", "xcconfig": "ini",
                "strings": "objective-c", "stringsdict": "xml", "entitlements": "xml",
                "plist": "xml", "conf": "ini", "profile": "ini",
            }.get(ext)
            if lower == "cargo.lock":
                alias = "toml"
            elif lower == "podfile":
                alias = "ruby"
            elif lower in (".profile", ".envrc") or lower.startswith(".env."):
                alias = "bash"
            elif lower.endswith("rc") or lower in ("kdeglobals", ".gitconfig", "mimeapps.list"):
                alias = "ini"
            if ext in ("log", "crash"):
                from pygments.lexer import RegexLexer

                class Report(RegexLexer):
                    name = "Log" if ext == "log" else "Crash Report"
                    tokens = {"root": [
                        (r"(?i)\b(error|fatal|warning|warn|exception|panic|crashed)\b", Token.Keyword),
                        (r"(?i)\b(debug|info|trace|notice)\b", Token.Name.Builtin),
                        (r"0x[0-9A-Fa-f]+|\d+[-:./\d]*", Token.Number),
                        (r"^\w[^:\n]{0,48}:", Token.Name.Attribute),
                        (r"\w+|\s+|.", Token.Text),
                    ]}
                lexer = Report(ensurenl=False, stripnl=False)
            elif alias:
                lexer = get_lexer_by_name(alias, ensurenl=False, stripnl=False)
            else:
                return out
    try:
        style = get_style_by_name((styles or {}).get(lexer.name, style_name))
    except ClassNotFound:
        return out  # a style name that does not exist

    default = style.style_for_token(Token.Text).get("color")
    palette, styles, spans = {}, [], []
    outline, comment_lines, code_lines = [], set(), set()
    import_lines = set()
    line_no = 1
    line_start = 0
    # style_for_token() walks the token hierarchy on every call, which costs
    # more than the lexing does; there are only a handful of distinct token
    # types in a file, so ask once each.
    colour_of = {}
    pos = 0
    for ttype, value in lex(text, lexer):
        length = len(value)
        # Outline and comment counts ride on the same pass: the lexer
        # already knows which names are definitions and what is a comment.
        if value.strip():
            if ttype in Token.Comment:
                comment_lines.update(range(line_no, line_no + value.count("\n") + 1))
            else:
                code_lines.add(line_no)
            kind = _outline_kind(ttype)
            indent = len(text[line_start:pos]) - len(text[line_start:pos].lstrip())
            if (ttype in Token.Keyword and value.startswith("[") and value.endswith("]")
                    and lexer.name in ("INI", "Desktop file", "Systemd")
                    and len(outline) < OUTLINE_MAX_SYMBOLS):
                outline.append(["§", value[1:-1][:120], line_no, 0])
            elif kind == "N":
                # Imports are one row, not a row per dotted fragment.
                if indent == 0:
                    import_lines.add(line_no)
            elif kind and len(outline) < OUTLINE_MAX_SYMBOLS:
                outline.append([kind, value.strip()[:120], line_no, indent])
        newlines = value.count("\n")
        if newlines:
            line_no += newlines
            line_start = pos + value.rfind("\n") + 1
        colour = colour_of.get(ttype)
        if colour is None:
            # YAML and some other lexers emit custom subtypes absent from the style.
            token = ttype
            while token.parent is not None and not style.styles_token(token):
                token = token.parent
            colour = colour_of[ttype] = style.style_for_token(token).get("color") or ""
        if colour and colour != default and value.strip():
            index = palette.get(colour)
            if index is None:
                index = palette[colour] = len(styles)
                styles.append("#" + colour)
            if spans and spans[-1][2] == index and spans[-1][0] + spans[-1][1] == pos:
                spans[-1][1] += length  # one run, not two
            else:
                spans.append([pos, length, index])
        pos += length

    out["spans"], out["styles"], out["lexer"] = spans, styles, lexer.name
    if import_lines:
        outline.insert(0, ["I", f"Imports · {len(import_lines)}",
                           min(import_lines), 0])
    out["outline"] = outline
    # A line counts as a comment only when it has nothing else on it.
    stats["comment_lines"] = len(comment_lines - code_lines)
    if "text" in lexer.aliases:
        return out
    out["engine"] = "Pygments"
    if shiki_theme:
        if on_preview:
            on_preview({**out, "spans": [], "styles": [], "engine": "pending"})
        colours = _shiki_spans(text, lexer.aliases if language else [*lexer.aliases, ext], shiki_theme)
        if colours and colours.get("spans") and colours.get("styles"):
            out["spans"], out["styles"] = colours["spans"], colours["styles"]
            out["engine"] = "Shiki"
    return out


def _compression(fh):
    import bz2
    import gzip
    import lzma

    fh.seek(0)
    magic = fh.read(6)
    fh.seek(0)
    for signature, codec in ((b"\x1f\x8b", gzip), (b"BZh", bz2), (b"\xfd7zXZ\0", lzma)):
        if magic.startswith(signature):
            return codec


def _check_empty_tar(tf, fh):
    import tarfile

    # tarfile stops at one zero block. An empty TAR needs two, followed
    # only by zero blocks. Probe at most one more decompressed record.
    if tf.firstmember is None and tf.fileobj is not fh:
        padding = tf.fileobj.read(tarfile.RECORDSIZE)
        if not padding or len(padding) % tarfile.BLOCKSIZE or any(padding):
            raise tarfile.ReadError("incomplete or nonzero TAR padding")


def list_archive(fd: int, name: str, max_entries: int = ARCHIVE_MAX_ENTRIES, *, password=None) -> dict:
    """List an archive's entries without extracting anything.

    Reads headers only — no member is ever decompressed — so an archive that
    expands to terabytes costs nothing here. zip and tar are handled by the
    standard library; everything else (rar, 7z, iso) goes to whichever of
    bsdtar/7z/unrar exists, reading the archive through /dev/fd rather than a
    path, because the jail has the descriptor and no filesystem.
    """
    import os
    import tarfile
    import zipfile
    from qv.documents.extra_formats import DISK_IMAGES

    # count_exact says whether "count" and "total" describe the whole
    # archive. The tar branch stops reading early on a huge member list, and
    # a floor reported as a total is worse than an honest "500+".
    out = {"entries": [], "count": 0, "total": 0, "truncated": False,
           "count_exact": True, "tool": None}
    # Many disk images start with a zero block which tarfile accepts as
    # the end of an empty archive. Let a filesystem reader inspect them.
    if os.path.splitext(name)[1].lower() in DISK_IMAGES:
        return _list_external(fd, out, max_entries)

    if name.lower().endswith(".tar.lz4"):
        try:
            import libarchive
        except (ImportError, OSError):
            return _list_external(fd, out, max_entries)
        os.lseek(fd, 0, os.SEEK_SET)
        with libarchive.fd_reader(fd, "tar", "lz4") as archive:
            for entry in archive:
                if len(out["entries"]) == max_entries:
                    out.update(truncated=True, count_exact=False)
                    break
                if isinstance(entry.pathname, str):
                    out["entries"].append([entry.pathname, entry.size, int(entry.isdir)])
                    out["total"] += entry.size or 0
        out.update(count=len(out["entries"]), tool="libarchive", format="TAR", method="LZ4")
        return out

    with _rewound(fd) as fh:
        if zipfile.is_zipfile(fh):
            fh.seek(0)
            with zipfile.ZipFile(fh) as zf:
                infos = zf.infolist()
                out["legacy_names"] = [i.filename for i in infos[:max_entries]
                                       if not i.flag_bits & 0x800 and not i.filename.isascii()]
                out["tool"] = "zipfile"
                out["format"] = "ZIP"
                methods = {i.compress_type for i in infos if not i.is_dir()}
                out["method"] = ", ".join(sorted(
                    _ZIP_METHODS.get(m, f"method {m}") for m in methods))
                out["comment"] = zf.comment.decode("utf-8", "replace")[:500]
                out["zip64"] = any(
                    i.file_size >= 0xFFFFFFFF or i.compress_size >= 0xFFFFFFFF
                    or i.header_offset >= 0xFFFFFFFF for i in infos)
                out["count"] = len(infos)
                out["total"] = sum(i.file_size for i in infos)
                # [name, size, is_dir, packed, encrypted]
                out["entries"] = [
                    [i.filename, i.file_size, int(i.is_dir()),
                     i.compress_size, int(bool(i.flag_bits & 0x1))]
                    for i in infos[:max_entries]
                ]
                out["truncated"] = len(infos) > max_entries
                return out
        fh.seek(0)
        try:
            with tarfile.open(fileobj=fh, mode="r:*") as tf:
                _check_empty_tar(tf, fh)
                members = []
                capped = False
                for member in tf:  # streamed: no full scan up front
                    if len(members) >= max_entries * 4:
                        capped = True  # stop before a tar with millions of
                        break          # members costs a full scan
                    members.append(member)
                out["tool"] = "tarfile"
                out["format"] = "TAR"
                compression = getattr(tf, "fileobj", None)
                out["method"] = {
                    "GzipFile": "gzip", "BZ2File": "bzip2", "LZMAFile": "xz",
                }.get(type(compression).__name__, "")
                out["count"] = len(members)
                out["total"] = sum(m.size for m in members)
                out["count_exact"] = not capped
                out["entries"] = [
                    [m.name, m.size, int(m.isdir())]
                    for m in members[:max_entries]
                ]
                out["truncated"] = capped or len(members) > max_entries
                return out
        except tarfile.TarError:
            pass

        if codec := _compression(fh):
            inner = os.path.splitext(os.path.basename(name))[0] or "contents"
            fmt = {"gzip": "Gzip", "bz2": "Bzip2", "lzma": "XZ"}[codec.__name__]
            out.update(entries=[[inner, None, 0]], count=1, total=None,
                       tool=codec.__name__, format=fmt)
            return out

    return _list_external(fd, out, max_entries, password)


def _send_password(proc, password):
    # 7z accepts a single line on stdin. Never expose it in argv or the environment.
    if not proc.stdin:
        return
    try:
        with proc.stdin:
            proc.stdin.write(password.encode() + b"\n")
    except BrokenPipeError:
        pass


def _list_external(fd, out, max_entries, password=None):
    import os
    import subprocess
    from threading import Timer

    for tool, args in ARCHIVE_TOOLS:
        if password and not tool.endswith("7z"):
            continue
        if not os.path.exists(tool):
            continue
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            with subprocess.Popen(
                [tool] + args + ["/dev/fd/%d" % fd],
                stdin=subprocess.PIPE if password else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                pass_fds=(fd,),
            ) as proc:
                _send_password(proc, password)
                # Disk images can contain millions of files. Cap the raw
                # listing as well as the model sent to the preview.
                watchdog = Timer(15, proc.kill)
                watchdog.start()
                try:
                    data = proc.stdout.read(ARCHIVE_LIST_BYTES + 1)
                    capped = len(data) > ARCHIVE_LIST_BYTES
                    if capped:
                        proc.kill()
                        data = data.rpartition(b"\n")[0]
                    proc.wait()
                finally:
                    watchdog.cancel()
        except (OSError, subprocess.SubprocessError):
            continue
        if (proc.returncode != 0 and not capped) or not data:
            if tool.endswith("7z") and b"Enter password" in data:
                return dict(out, locked=True, tool="7z")
            continue  # encrypted, corrupt, or a format this tool refuses
        names = _parse_listing(tool, data)
        if not names:
            continue
        out["tool"] = os.path.basename(tool)
        out["count"] = len(names)
        out["entries"] = [list(n) for n in names[:max_entries]]
        sizes = [n[1] for n in names if isinstance(n[1], int)]
        out["total"] = sum(sizes)
        if tool.endswith("7z"):
            out.update(_7z_archive_info(data))
        out["count_exact"] = not capped
        out["truncated"] = capped or len(names) > max_entries
        return out

    raise RuntimeError("no archive lister available for this format")


# How each external tool writes one member to stdout. The archive is read
# through /dev/fd like the listing; "--" keeps a member named "-x" a name.
ARCHIVE_EXTRACTORS = (
    ("/usr/bin/bsdtar", lambda src, name: ["-xOf", src, "--", name]),
    ("/usr/bin/7z", lambda src, name: ["x", "-so", "-y", "-spd", src, "--", name]),
    ("/usr/bin/unrar", lambda src, name: ["p", "-inul", "-y", src, name]),
)


def read_archive_member(fd: int, member: str,
                        limit: int = ARCHIVE_MEMBER_MAX, *, archive_name="", password=None) -> bytes:
    """The bytes of one archive member, for previewing it on its own.

    Nothing is written anywhere in here: the jail has no filesystem to
    write to, so the member comes back as bytes and the daemon decides
    where it lives. Reads stop at limit + 1, so a member that inflates to
    terabytes costs one limit's worth of memory and an error.
    """
    import os
    import tarfile
    import zipfile
    from qv.documents.extra_formats import DISK_IMAGES

    if not member or "\0" in member:
        raise RuntimeError("no member named")

    def capped(fh) -> bytes:
        data = fh.read(limit + 1)
        if len(data) > limit:
            raise RuntimeError("member is too large to preview")
        return data

    def read_native():
        import libarchive
        os.lseek(fd, 0, os.SEEK_SET)
        with libarchive.fd_reader(fd, passphrase=password) as archive:
            for entry in archive:
                if entry.pathname != member or not entry.isfile or entry.linkpath:
                    continue
                data = bytearray()
                for block in entry.get_blocks():
                    if len(block) + len(data) > limit:
                        raise RuntimeError("member is too large to preview")
                    data.extend(block)
                return bytes(data)
        raise RuntimeError("No readable member")

    if archive_name.lower().endswith(".tar.lz4"):
        try:
            return read_native()
        except (ImportError, OSError):
            return _extract_external(fd, member, capped)
    if os.path.splitext(archive_name)[1].lower() in DISK_IMAGES:
        return _extract_external(fd, member, capped)

    with _rewound(fd) as fh:
        if zipfile.is_zipfile(fh):
            fh.seek(0)
            with zipfile.ZipFile(fh) as zf:
                try:
                    with zf.open(member, pwd=password.encode() if password else None) as src:
                        return capped(src)
                except NotImplementedError:
                    return read_native()
        if password:
            if os.path.exists("/usr/bin/7z"):
                return _extract_external(fd, member, capped, password)
            return read_native()
        fh.seek(0)
        try:
            with tarfile.open(fileobj=fh, mode="r:*") as tf:
                _check_empty_tar(tf, fh)
                info = tf.getmember(member)
                if not info.isfile():
                    raise RuntimeError("not a regular file")
                src = tf.extractfile(info)
                if src is None:
                    raise RuntimeError("not a regular file")
                return capped(src)
        except tarfile.TarError:
            pass

        if codec := _compression(fh):
            with codec.open(fh, "rb") as src:
                return capped(src)

    return _extract_external(fd, member, capped)


def _extract_external(fd, member, capped, password=None):
    import os
    import subprocess

    for tool, argv in ARCHIVE_EXTRACTORS:
        if password and not tool.endswith("7z"):
            continue
        if not os.path.exists(tool):
            continue
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            proc = subprocess.Popen(
                [tool] + argv("/dev/fd/%d" % fd, member),
                stdin=subprocess.PIPE if password else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                pass_fds=(fd,),
            )
        except OSError:
            continue
        try:
            _send_password(proc, password)
            with proc.stdout:
                data = capped(proc.stdout)
            proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if proc.returncode == 0:
            return data
    raise RuntimeError("no extractor could read this member")


JSON_MAX_BYTES = 16 * 1024 * 1024
JSON_MAX_NODES = 20000
JSON_MAX_STRING = 2000


def _array_header(fh):
    import ast
    import math
    import struct

    if fh.read(6) != b"\x93NUMPY":
        raise ValueError("Missing NumPy signature")
    version, _ = fh.read(2)
    if version not in (1, 2, 3):
        raise ValueError("Unknown NumPy version")
    length = int.from_bytes(fh.read(2 if version == 1 else 4), "little")
    if not 0 < length <= 65536:
        raise ValueError("Invalid array header length")
    # Read the literal header only. Object arrays can contain pickled data.
    meta = ast.literal_eval(fh.read(length).decode("utf-8" if version == 3 else "latin1"))
    dtype, shape = meta["descr"], list(meta["shape"])
    if len(shape) > 64 or not all(type(n) is int and 0 <= n < 2**64 for n in shape):
        raise ValueError("Invalid array shape")
    result = {"Shape": shape, "Data Type": str(dtype), "Order": "Fortran" if meta["fortran_order"] else "C"}
    code = {"i1": "b", "u1": "B", "i2": "h", "u2": "H", "i4": "i", "u4": "I",
            "i8": "q", "u8": "Q", "f2": "e", "f4": "f", "f8": "d", "b1": "?"}
    if isinstance(dtype, str) and dtype[1:] in code:
        fmt = (">" if dtype.startswith(">") else "<") + code[dtype[1:]]
        count = min(32, math.prod(shape))
        if count > 0:
            raw = fh.read(count * struct.calcsize(fmt))
            result["Sample"] = [x for x, in struct.iter_unpack(fmt, raw)]
    return result


def _binary_header(fh, ext):
    import json
    import os
    import zipfile

    from qv.documents import tensors

    if ext == "npy":
        return _array_header(fh)
    if ext == "npz":
        with zipfile.ZipFile(fh) as zf:
            names = [n for n in zf.namelist() if n.endswith(".npy")]
            arrays = {}
            for name in names[:100]:
                with zf.open(name) as entry:
                    arrays[name] = _array_header(entry)
            return {"Array Count": len(names), "First 100 Arrays" if len(names) > 100 else "Arrays": arrays}
    if ext == "safetensors":
        length = int.from_bytes(fh.read(8), "little")
        if not 0 < length <= JSON_MAX_BYTES:
            raise ValueError("Invalid tensor header length")
        header = json.loads(fh.read(length))
        if not isinstance(header, dict):
            raise ValueError("Invalid tensor header")
        return tensors.safetensors(header, os.fstat(fh.fileno()).st_size - 8 - length)
    return tensors.gguf(fh, JSON_MAX_BYTES)


def json_tree(fd: int, limit: int = JSON_MAX_BYTES,
              max_nodes: int = JSON_MAX_NODES, name: str = "", route_colours="elevation") -> dict:
    """A JSON document as a bounded tree plus counts, for the tree view.

    A node is [type, key, value, child_count, children]: value is the
    scalar (strings cut at JSON_MAX_STRING) or None for a container, and
    children is a list of nodes. The counts describe the whole document;
    the tree stops at max_nodes, and "truncated" says when it did.
    """
    from qv.documents import structured

    ext = name.lower().rsplit(".", 1)[-1]
    with _rewound(fd) as fh:
        if ext in ("gguf", "safetensors", "npy", "npz"):
            header = _binary_header(fh, ext)
            return dict(_value_tree(header, max_nodes), format=ext.upper())
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError("too large for the tree view")
    if ext in ("plist", "stringsdict", "entitlements"):
        import plistlib
        return dict(_value_tree(plistlib.loads(data), max_nodes), format="Property List")
    text = data.decode("utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        doc = structured.load(text, ext)
    except ValueError as exc:
        return {"valid": False, "error": exc.msg if hasattr(exc, "msg") else str(exc),
                "line": getattr(exc, "lineno", None),
                "column": getattr(exc, "colno", None)}
    except RecursionError:
        return {"valid": False, "error": "nested too deeply to read"}

    result = structured.enhance(doc, ext, _value_tree(doc, max_nodes), route_colours)
    result["split_source"] = text[:128001]
    if ext == "har":
        result["sensitive_source"] = True
    return result


def _value_tree(doc, max_nodes):
    def kind(value):
        if isinstance(value, dict):
            return "object"
        if isinstance(value, list):
            return "array"
        if isinstance(value, str):
            return "string"
        if isinstance(value, bool):
            return "boolean"
        if value is None:
            return "null"
        return "number" if isinstance(value, (int, float)) else "string"

    by_type, by_level = {}, {}
    emitted = 0
    truncated = False
    depth = 0
    # Binary plists may reference the same collection more than once.
    seen = set()
    root = [kind(doc), None, None, 0, []]
    stack = [(doc, root, 0)]
    while stack:
        value, node, level = stack.pop()
        t = node[0]
        if t in ("object", "array"):
            if id(value) in seen:
                t = node[0] = "string"
                value = "(shared reference)"
            else:
                seen.add(id(value))
        by_type[t] = by_type.get(t, 0) + 1
        by_level[level] = by_level.get(level, 0) + 1
        depth = max(depth, level)
        if t == "object":
            items = list(value.items())
        elif t == "array":
            items = list(enumerate(value))
        else:
            scalar = value
            if t == "string" and not isinstance(value, str):
                scalar = f"{len(value):,} bytes" if isinstance(value, bytes) else str(value)
            elif t == "string" and len(value) > JSON_MAX_STRING:
                scalar = value[:JSON_MAX_STRING] + "…"
            elif t == "number" and isinstance(value, float) and (
                    value != value or value in (float("inf"), float("-inf"))):
                scalar = str(value)
            node[2] = scalar
            continue
        node[3] = len(items)
        pending = []
        for key, child in items:
            child_node = [kind(child), key, None, 0, []]
            if emitted < max_nodes:
                node[4].append(child_node)
                emitted += 1
            else:
                truncated = True
            pending.append((child, child_node, level + 1))
        # Reversed so the stack pops children in document order; counting
        # carries on past the cap, emitting does not.
        stack.extend(reversed(pending))
    top = len(doc) if isinstance(doc, (dict, list)) else 0
    return {"valid": True, "tree": root, "nodes": sum(by_type.values()),
            "depth": depth, "top": top, "by_type": by_type,
            "by_level": {str(k): v for k, v in by_level.items()},
            "truncated": truncated}


DELIMITED_MAX_BYTES = 16 * 1024 * 1024
DELIMITED_MAX_ROWS = 5000
DELIMITED_MAX_COLS = 200
DELIMITED_MAX_CELL = 500
_DELIMITER_NAMES = {",": "Comma", "\t": "Tab", ";": "Semicolon", "|": "Pipe"}


def table_delimiter(name, sample):
    import csv
    import os
    ext = os.path.splitext(name)[1].lower()
    delimiter = {".tsv": "\t", ".tab": "\t", ".psv": "|", ".ssv": ";"}.get(ext)
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    return delimiter


def table_has_header(sample, rows):
    import csv
    try:
        header = csv.Sniffer().has_header(sample)
    except csv.Error:
        header = False
    if not header and len(rows) > 1:
        # The sniffer only votes on columns whose type it can tell apart;
        # a first row of unique non-numbers over numbers is a header too.
        first = rows[0]
        header = (all(c and not _number(c) for c in first)
                  and any(_number(c) for c in rows[1]))
    return header


def delimited_table(fd: int, name: str) -> dict:
    """CSV/TSV rows plus per-column statistics, for the table view.

    Rows stop at DELIMITED_MAX_ROWS (the count goes on to the end), cells
    are cut at DELIMITED_MAX_CELL, and every statistic is worked out here,
    in the jail, from the rows that were read.
    """
    import csv
    import io

    with _rewound(fd) as fh:
        data = fh.read(DELIMITED_MAX_BYTES + 1)
    clipped = len(data) > DELIMITED_MAX_BYTES
    text = data[:DELIMITED_MAX_BYTES].decode("utf-8-sig", errors="replace")
    if not text.strip():
        raise RuntimeError("empty file")
    sample = text[:65536]
    delimiter = table_delimiter(name, sample)
    csv.field_size_limit(DELIMITED_MAX_BYTES)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows, total = [], 0
    width = 0
    try:
        for row in reader:
            if not row:
                continue
            total += 1
            if len(rows) <= DELIMITED_MAX_ROWS:
                row = [c[:DELIMITED_MAX_CELL] for c in row[:DELIMITED_MAX_COLS]]
                width = max(width, len(row))
                rows.append(row)
    except csv.Error as exc:
        if not rows:
            raise RuntimeError(f"not delimited text: {exc}")
    if not rows:
        raise RuntimeError("no rows")
    header = table_has_header(sample, rows)
    names = rows[0] if header else []
    body = rows[1:] if header else rows
    data_rows = total - (1 if header else 0)
    body = body[:DELIMITED_MAX_ROWS]
    names = [names[i] if i < len(names) and names[i] else f"Column {i + 1}"
             for i in range(width)]
    columns = [_column_stats([r[i] if i < len(r) else "" for r in body])
               for i in range(width)]
    return {"delimiter": _DELIMITER_NAMES.get(delimiter, repr(delimiter)),
            "header": header, "names": names, "rows": body,
            "row_count": data_rows, "truncated": data_rows > len(body) or clipped,
            "columns": columns, "split_source": text[:128001]}


def _number(cell: str):
    cell = cell.strip().replace(",", "") if cell.count(",") and "." in cell else cell.strip()
    if not cell or cell.lower() in ("nan", "inf", "-inf", "infinity"):
        return None
    try:
        return int(cell)
    except ValueError:
        pass
    try:
        return float(cell)
    except ValueError:
        return None


def _date(cell: str):
    import datetime as _dt

    cell = cell.strip()
    if len(cell) < 8 or len(cell) > 32 or not cell[:4].isdigit():
        return None
    try:
        return _dt.datetime.fromisoformat(cell.replace("Z", "+00:00"))
    except ValueError:
        return None


def _column_stats(cells: list) -> dict:
    """Type, range, distinct values and a histogram of one column."""
    filled = [c for c in cells if c.strip()]
    out = {"filled": len(filled), "empty": len(cells) - len(filled),
           "unique": len(set(filled))}
    if not filled:
        out["type"] = "Empty"
        return out
    import math
    numbers = [_number(c) for c in filled]
    if all(n is not None and abs(n) <= 1e300 and math.isfinite(n) for n in numbers):
        is_int = all(isinstance(n, int) for n in numbers)
        out["type"] = "Integer" if is_int else "Decimal"
        values = [float(n) for n in numbers]
        out["min"], out["max"] = min(numbers), max(numbers)
        out["mean"] = sum(values) / len(values)
        out["hist"] = _histogram(values)
        return out
    dates = [_date(c) for c in filled]
    if all(d is not None for d in dates):
        out["type"] = "Date"
        lo, hi = min(dates, key=lambda d: d.timestamp() if d.tzinfo else d.toordinal()), \
            max(dates, key=lambda d: d.timestamp() if d.tzinfo else d.toordinal())
        out["min"], out["max"] = lo.isoformat()[:19], hi.isoformat()[:19]
        out["hist"] = _histogram([d.toordinal() + d.hour / 24 for d in dates])
        return out
    lowered = {c.strip().lower() for c in filled}
    if lowered <= {"true", "false", "yes", "no", "0", "1"} and len(lowered) <= 2:
        out["type"] = "Boolean"
    else:
        out["type"] = "Text"
    from collections import Counter
    common = Counter(filled).most_common(8)
    out["top"] = [[value[:60], count] for value, count in common]
    lengths = [len(c) for c in filled]
    out["min_len"], out["max_len"] = min(lengths), max(lengths)
    return out


def _histogram(values: list, bins: int = 14) -> list:
    lo, hi = min(values), max(values)
    if hi == lo:
        return [len(values)]
    counts = [0] * bins
    span = hi - lo
    for v in values:
        counts[min(int((v - lo) / span * bins), bins - 1)] += 1
    return counts


FFPROBE = "/usr/bin/ffprobe"


def probe_media(fd: int, name: str = "") -> dict:
    """Streams, chapters and container facts of a media file, via ffprobe.

    ffprobe reads the file through /dev/fd like the archive listers do, and
    its JSON is cut down here to the fields the tracks view shows, so the
    daemon never holds more than a few kilobytes of somebody else's tags.
    """
    import json
    import os
    import subprocess

    if not os.path.exists(FFPROBE):
        raise RuntimeError("ffprobe is not installed")
    os.lseek(fd, 0, os.SEEK_SET)
    proc = subprocess.run(
        [FFPROBE, "-v", "error", "-print_format", "json", "-show_format",
         "-show_streams", "-show_chapters", "/dev/fd/%d" % fd],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=(fd,),
        timeout=15,
    )
    if proc.returncode != 0 or not proc.stdout:
        reason = proc.stderr.decode("utf-8", "replace").strip()[-300:]
        raise RuntimeError("ffprobe could not read this file"
                           + (f": {reason}" if reason else ""))
    raw = json.loads(proc.stdout[:8 * 1024 * 1024])

    def text(value, limit=200):
        return str(value)[:limit] if value not in (None, "") else None

    def num(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    streams = []
    for st in (raw.get("streams") or [])[:64]:
        tags = st.get("tags") or {}
        disp = st.get("disposition") or {}
        rate = None
        fr = st.get("avg_frame_rate") or st.get("r_frame_rate")
        if isinstance(fr, str) and "/" in fr:
            a, _, b = fr.partition("/")
            if num(a) and num(b):
                rate = round(num(a) / num(b), 3)
        streams.append({
            "index": st.get("index"),
            "type": text(st.get("codec_type"), 20),
            "codec": text(st.get("codec_long_name") or st.get("codec_name"), 80),
            "codec_id": text(st.get("codec_name"), 40),
            "profile": text(st.get("profile"), 60),
            "language": text(tags.get("language"), 20),
            "title": text(tags.get("title"), 120),
            "width": st.get("width"), "height": st.get("height"),
            "fps": rate,
            "pix_fmt": text(st.get("pix_fmt"), 30),
            "bits": st.get("bits_per_raw_sample") or st.get("bits_per_sample"),
            "color_transfer": text(st.get("color_transfer"), 30),
            "color_primaries": text(st.get("color_primaries"), 30),
            "color_space": text(st.get("color_space"), 30),
            "channels": st.get("channels"),
            "layout": text(st.get("channel_layout"), 40),
            "sample_rate": text(st.get("sample_rate"), 12),
            "bit_rate": text(st.get("bit_rate"), 20),
            "default": bool(disp.get("default")),
            "forced": bool(disp.get("forced")),
            "hearing_impaired": bool(disp.get("hearing_impaired")),
            "commentary": bool(disp.get("comment")),
            "attached_pic": bool(disp.get("attached_pic")),
            "filename": text(tags.get("filename"), 120),
            "mimetype": text(tags.get("mimetype"), 60),
        })
    fmt = raw.get("format") or {}
    formats = (fmt.get("format_name") or "").split(",")
    container = fmt.get("format_long_name") or fmt.get("format_name")
    if "mov" in formats and "mp4" in formats:
        # FFmpeg uses one demuxer name for the entire ISO media family.
        brand = (fmt.get("tags") or {}).get("major_brand", "").strip().lower()
        ext = os.path.splitext(name)[1].lower()
        if brand == "qt":
            container = "MOV"
        elif brand.startswith(("3gp", "3g2")):
            container = brand[:3].upper()
        elif brand in ("m4a", "m4b", "m4v"):
            container = brand.upper()
        elif ext in (".m4a", ".m4b", ".m4v", ".3gp", ".3g2", ".mj2") or (ext == ".mov" and not brand):
            container = ext[1:].upper()
        else:
            container = "MP4"
    elif "matroska" in formats:
        container = "WebM" if name.lower().endswith(".webm") else "Matroska"
    elif "mp3" in formats:
        container = "MP2" if any(s["codec_id"] == "mp2" for s in streams) else "MP3"
    # Combine format tags and the first audio stream's tags (Vorbis/Opus put
    # metadata on the stream rather than the container), normalizing keys.
    merged = {}
    for st in raw.get("streams") or []:
        if st.get("codec_type") == "audio":
            for k, v in (st.get("tags") or {}).items():
                if v not in (None, ""):
                    merged.setdefault(str(k).lower(), str(v))
            break
    for k, v in (fmt.get("tags") or {}).items():
        if v not in (None, ""):
            merged[str(k).lower()] = str(v)

    def tag(*keys, limit=200):
        for k in keys:
            if merged.get(k):
                return text(merged[k], limit)
        return None

    chapters = [
        {"start": num(c.get("start_time")), "end": num(c.get("end_time")),
         "title": text((c.get("tags") or {}).get("title"), 120)}
        for c in (raw.get("chapters") or [])[:200]
    ]
    return {
        "streams": streams, "chapters": chapters,
        "format": text(container, 80),
        "format_name": text(fmt.get("format_name"), 60),
        "duration": num(fmt.get("duration")),
        "bit_rate": text(fmt.get("bit_rate"), 20),
        "title": tag("title"),
        "artist": tag("artist", "album_artist", "albumartist"),
        "album_artist": tag("album_artist", "albumartist"),
        "album": tag("album"),
        "track": tag("track", "tracknumber"),
        "disc": tag("disc", "discnumber"),
        "date": tag("date", "year", "creation_time"),
        "genre": tag("genre"),
        "composer": tag("composer"),
        "publisher": tag("publisher", "label", "organization"),
        "bpm": tag("bpm", "tbpm"),
        "key": tag("initial_key", "initialkey", "tkey", "key"),
        "lyrics": tag("lyrics", "unsyncedlyrics", "uslt",
                      *(key for key in merged if key.startswith(("lyrics-", "lyrics:"))), limit=65536),
        "replaygain": tag("replaygain_track_gain"),
        "encoder": tag("encoder", "encoded_by"),
        "comment": tag("comment", "description", limit=300),
    }


FOLDER_THUMB_MAX_BYTES = 128 * 1024 * 1024
FOLDER_THUMB_MAX = 240


def image_metadata(fd: int, name: str) -> dict:
    """Image dimensions, colour space and EXIF metadata, read in the jail."""
    import os
    from PySide6.QtCore import QFile, QIODevice
    from PySide6.QtGui import QImageReader

    out = {"format": os.path.splitext(name)[1].lstrip(".").upper() or "Image"}
    try:
        from PIL import ExifTags, Image
        with _rewound(fd) as fh:
            with Image.open(fh) as im:
                w, h = im.size
                out["width"] = w
                out["height"] = h
                out["format"] = im.format or out["format"]
                out["mode"] = im.mode
                out["alpha"] = im.mode in ("RGBA", "LA", "PA") or (
                    "transparency" in im.info)
                frames = getattr(im, "n_frames", 1)
                if frames > 1:
                    out["frames"] = frames
                dpi = im.info.get("dpi")
                if isinstance(dpi, (tuple, list)) and len(dpi) >= 2:
                    rx, ry = round(float(dpi[0])), round(float(dpi[1]))
                    if rx > 0 and ry > 0:
                        out["dpi"] = f"{rx} × {ry}" if rx != ry else f"{rx}"
                if "icc_profile" in im.info:
                    out["icc"] = "Embedded"
                    try:
                        import io
                        from PIL import ImageCms
                        prof = ImageCms.ImageCmsProfile(
                            io.BytesIO(im.info["icc_profile"]))
                        desc = ImageCms.getProfileDescription(prof).strip()
                        if desc:
                            out["icc"] = desc[:80]
                    except Exception:
                        pass
                exif = im.getexif()
                if exif:
                    tags = {}
                    for k, v in exif.items():
                        tag = ExifTags.TAGS.get(k, k)
                        tags[tag] = v
                    for ifd_id in (0x8769,):
                        try:
                            for k, v in exif.get_ifd(ifd_id).items():
                                tags[ExifTags.TAGS.get(k, k)] = v
                        except Exception:
                            pass
                    from qv.images.tools import exif_tags
                    out["tags"] = exif_tags(tags)
                    if tags.get("Make") or tags.get("Model"):
                        make = str(tags.get("Make", "")).strip()
                        model = str(tags.get("Model", "")).strip()
                        cam = model if make.lower() in model.lower() else f"{make} {model}".strip()
                        if cam:
                            out["camera"] = cam[:80]
                    if tags.get("LensModel"):
                        out["lens"] = str(tags["LensModel"]).strip()[:80]
                    dt = tags.get("DateTimeOriginal") or tags.get("DateTime")
                    if dt:
                        out["taken"] = str(dt).strip()[:40]
                    exp = tags.get("ExposureTime")
                    if exp is not None:
                        try:
                            val = float(exp)
                            if 0 < val < 1:
                                out["exposure"] = f"1/{round(1 / val)} s"
                            elif val > 0:
                                out["exposure"] = f"{val:g} s"
                        except (TypeError, ValueError, ZeroDivisionError):
                            pass
                    fn = tags.get("FNumber")
                    if fn is not None:
                        try:
                            out["aperture"] = f"f/{float(fn):g}"
                        except (TypeError, ValueError):
                            pass
                    iso = tags.get("ISOSpeedRatings") or tags.get("PhotographicSensitivity")
                    if iso is not None:
                        if isinstance(iso, (tuple, list)) and iso:
                            iso = iso[0]
                        out["iso"] = str(iso)[:20]
                    fl = tags.get("FocalLength")
                    if fl is not None:
                        try:
                            out["focal"] = f"{float(fl):g} mm"
                        except (TypeError, ValueError):
                            pass
                    if tags.get("Software"):
                        out["software"] = str(tags["Software"]).strip()[:80]
                    if tags.get("Artist"):
                        out["artist"] = str(tags["Artist"]).strip()[:80]
                    if tags.get("Copyright"):
                        out["copyright"] = str(tags["Copyright"]).strip()[:100]
                    try:
                        gps = exif.get_ifd(0x8825)
                        if gps and 2 in gps and 4 in gps:
                            def dms(vals, ref):
                                d, m, s = [float(x) for x in vals]
                                deg = d + m / 60.0 + s / 3600.0
                                return f"{deg:.4f}° {ref}"
                            lat = dms(gps[2], gps.get(1, "N"))
                            lon = dms(gps[4], gps.get(3, "E"))
                            out["gps"] = f"{lat}, {lon}"
                    except Exception:
                        pass
                return out
    except Exception:
        pass

    os.lseek(fd, 0, os.SEEK_SET)
    src = QFile()
    if src.open(fd, QIODevice.OpenModeFlag.ReadOnly):
        reader = QImageReader(src)
        reader.setAutoTransform(True)
        sz = reader.size()
        if sz.isValid():
            out["width"] = sz.width()
            out["height"] = sz.height()
        fmt = bytes(reader.format()).decode("ascii", "ignore").upper()
        if fmt:
            out["format"] = fmt
        src.close()
    return out


def _folder_cover(fd, size, quality):
    """Sample up to four regular photos from the first 128 directory entries."""
    import os
    from itertools import islice
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter

    with os.scandir(fd) as entries:
        names = sorted(e.name for e in islice(entries, 128)
                       if not e.name.startswith(".") and e.name.lower().endswith(
                           (".png", ".webp", ".jpg", ".jpeg", ".gif", ".avif", ".heic"))
                       and e.is_file(follow_symlinks=False))[:4]
    images = [QImage.fromData(blob) for blob in folder_thumbs(fd, names, size // 2, quality) if blob]
    if not images:
        return None
    canvas = QImage(size, size, QImage.Format_ARGB32)
    canvas.fill(Qt.transparent)
    painter = QPainter(canvas)
    side = size if len(images) == 1 else size // 2 - 1
    for i, img in enumerate(images):
        edge = min(img.width(), img.height())
        crop = img.copy((img.width() - edge) // 2, (img.height() - edge) // 2, edge, edge)
        painter.drawImage((i % 2) * (side + 2), (i // 2) * (side + 2),
                          crop.scaled(side, side, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
    painter.end()
    return encode_cached(canvas, quality)


def folder_thumbs(dir_fd: int, names: list, size: int, quality=JPEG_QUALITY, *, covers=False):
    """Yield an encoded thumbnail (or None) for each name in a folder.

    The worker is given the folder as a descriptor and nothing else, so it
    reaches each file relative to that descriptor: a name with a slash in
    it, a symlink, or anything that is not a regular file is refused rather
    than followed out of the folder the user is looking at.
    """
    import os
    import stat

    from PySide6.QtCore import QFile, QIODevice

    size = min(max(int(size), 32), 512)
    for name in list(names)[:FOLDER_THUMB_MAX]:
        if (not isinstance(name, str) or "/" in name or "\0" in name
                or name in ("", ".", "..")):
            yield None
            continue
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                         | os.O_CLOEXEC, dir_fd=dir_fd)
        except OSError:
            yield None
            continue
        try:
            st = os.fstat(fd)
            if covers and stat.S_ISDIR(st.st_mode):
                try:
                    yield _folder_cover(fd, size, quality)
                except OSError:
                    yield None
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_size > FOLDER_THUMB_MAX_BYTES:
                yield None
                continue
            src = QFile()
            if not src.open(fd, QIODevice.OpenModeFlag.ReadOnly):
                yield None
                continue
            try:
                img, _orig = decode_image(src, size, size)
                yield encode_cached(img, quality)
            except Exception:  # one bad file must not end the batch
                yield None
            finally:
                src.close()
        finally:
            os.close(fd)


def _parse_listing(tool: str, data: bytes) -> list:
    """[(name, size or None, is_dir)] out of a lister's stdout.

    7z's -slt records are locale-independent key = value blocks, so they
    give sizes and folder flags too; bsdtar and unrar give names only, and
    a trailing slash is the one folder hint those carry.
    """
    text = data.decode("utf-8", errors="replace")
    if tool.endswith("7z"):
        out, record = [], {}

        def number(key):
            try:
                return int(record.get(key, ""))
            except ValueError:
                return None

        def flush():
            name = record.get("Path")
            if name:
                folder = record.get("Folder") == "+" or (
                    "D" in record.get("Attributes", "")[:1])
                out.append((name, number("Size"), int(folder),
                            number("Packed Size"),
                            int(record.get("Encrypted") == "+")))

        # The archive's own record comes first, between "--" and a row of
        # dashes; entries follow. Without the -ba flag that hides it, so it
        # is read here for the format and skipped for the listing.
        lines = text.splitlines()
        if "----------" in lines:
            lines = lines[lines.index("----------") + 1:]
        for line in lines:
            if not line.strip():
                flush()
                record = {}
                continue
            key, sep, value = line.partition(" = ")
            if sep:
                record[key.strip()] = value.strip()
        flush()
        return out
    return [(line, None, int(line.endswith("/")), None, 0)
            for line in text.splitlines() if line.strip()]


_ZIP_METHODS = {0: "Stored", 8: "Deflate", 9: "Deflate64", 12: "BZip2",
                14: "LZMA", 93: "Zstandard", 95: "XZ", 98: "PPMd", 99: "AES"}


def _7z_archive_info(data: bytes) -> dict:
    """Format and method from the archive record 7z -slt prints."""
    out = {}
    lines = data.decode("utf-8", "replace").splitlines()
    if "----------" in lines:
        lines = lines[:lines.index("----------")]
    for line in lines:
        key, sep, value = line.partition(" = ")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "Type" and "format" not in out:
            out["format"] = value.upper()
        elif key == "Method" and value and "method" not in out:
            out["method"] = value
        elif key == "Solid" and value == "+":
            out["solid"] = True
    return out


def _legacy_output(fh, kind):
    """Text-only last resort for OLE documents, inside the worker jail."""
    import subprocess
    import tempfile

    command = {".doc": "catdoc", ".ppt": "catppt", ".xls": "xls2csv"}[kind]
    with tempfile.TemporaryDirectory(prefix="qv-legacy-") as tmp:
        src = _stage_office(fh, kind, tmp)
        args = ["/usr/bin/" + command, "-d", "utf-8"]
        if kind == ".xls":
            args.extend(["-b", "\f", "-c", ","])
        with tempfile.TemporaryFile() as out:
            subprocess.run([*args, src], cwd=tmp, timeout=4, check=True,
                           env={"HOME": tmp, "PATH": "/usr/bin:/bin"},
                           stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL)
            out.seek(0)
            return out.read(4 * 1024 * 1024).decode("utf-8", "replace")


def _legacy_sheets(fh):
    import csv
    import io

    sheets = []
    data = _legacy_output(fh, ".xls")
    for index, text in enumerate(data.split("\f", SHEET_MAX_SHEETS + 1)[:SHEET_MAX_SHEETS + 1]):
        grid, clipped = {}, False
        for row, cells in enumerate(csv.reader(io.StringIO(text)), 1):
            if row > SHEET_MAX_ROWS:
                clipped = True
                break
            clipped |= len(cells) > SHEET_MAX_COLS
            for col, value in enumerate(cells[:SHEET_MAX_COLS]):
                if value:
                    clipped |= len(value) > SHEET_MAX_CELL_CHARS
                    grid[row, col] = value[:SHEET_MAX_CELL_CHARS]
        if grid:
            sheets.append(_sheet_payload(f"Sheet {index + 1}", grid, clipped))
    return sheets


def office_preview(fd: int, name: str, limit: int, engine="builtin") -> dict:
    """Preview an OOXML or ODF document without an office suite.

    Decode the embedded thumbnail here so only pixels and extracted text
    reach the daemon.
    """
    import zipfile

    out = {"kind": "empty", "image_b64": None, "text": "", "truncated": False}
    with _rewound(fd) as fh:
        if not zipfile.is_zipfile(fh):
            if engine != "builtin":
                kind = _office_suite_kind(fh)
                if kind in (".doc", ".ppt"):
                    text = _legacy_output(fh, kind)
                    if text.strip():
                        out.update(kind="text", text=text[:limit], truncated=len(text) > limit)
                        return out
            raise RuntimeError("not an office document (no zip container)")
        fh.seek(0)
        with zipfile.ZipFile(fh) as zf:
            names = set(zf.namelist())
            thumb = _embedded_thumbnail(zf, names)
            if thumb is not None:
                import base64

                pixels, geometry = raw_frame(thumb)
                out.update(geometry, kind="image", image_b64=base64.b64encode(pixels).decode("ascii"))
            text = _office_text(zf, names, limit)
            if text:
                out["text"] = text[:limit]
                out["truncated"] = len(text) > limit
                if out["kind"] != "image":
                    out["kind"] = "text"
    if out["kind"] == "empty":
        raise RuntimeError("nothing previewable in this document")
    return out


def _embedded_thumbnail(zf, names):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    for member, kind in (
        ("docProps/thumbnail.jpeg", "jpeg"),
        ("docProps/thumbnail.jpg", "jpeg"),
        ("docProps/thumbnail.png", "png"),
        ("Thumbnails/thumbnail.png", "png"),
    ):
        if member not in names:
            continue
        info = zf.getinfo(member)
        if info.file_size > OFFICE_MAX_THUMB_BYTES:
            continue
        with zf.open(member) as fh:
            img = QImage.fromData(fh.read(OFFICE_MAX_THUMB_BYTES), kind)
        if img.isNull():
            continue
        if max(img.width(), img.height()) > 1024:
            img = img.scaled(1024, 1024, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return img
    return None


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _office_text(zf, names, limit: int) -> str:
    if "word/document.xml" in names:
        root = _member_xml(zf, "word/document.xml")
        return "\n".join(
            "".join(node.text or "" for node in para.iter(W + "t"))
            for para in root.iter(W + "p")
        )
    if any(n.startswith("ppt/slides/slide") for n in names):
        slides = sorted(
            n for n in names
            if n.startswith("ppt/slides/slide") and n.endswith(".xml")
        )
        chunks, size = [], 0
        for i, slide in enumerate(slides, 1):
            root = _member_xml(zf, slide)
            body = " ".join(
                node.text or "" for node in root.iter(A + "t")
            ).strip()
            chunks.append("—— slide %d ——\n%s" % (i, body))
            size += len(chunks[-1])
            if size > limit:
                break
        return "\n\n".join(chunks)
    if "xl/workbook.xml" in names:
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = _member_xml(zf, "xl/sharedStrings.xml")
            shared = [
                "".join(node.text or "" for node in item.iter(SS + "t"))
                for item in root.iter(SS + "si")
            ]
        sheets = sorted(
            n for n in names
            if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        rows, size = [], 0
        for sheet in sheets:
            root = _member_xml(zf, sheet)
            for row in root.iter(SS + "row"):
                cells = []
                for cell in row.iter(SS + "c"):
                    value = cell.find(SS + "v")
                    if value is None or value.text is None:
                        cells.append("")
                    elif cell.get("t") == "s":
                        # A shared-string cell should hold an integer index;
                        # a malformed one must cost that cell, not the whole
                        # document's preview.
                        try:
                            index = int(value.text)
                        except ValueError:
                            cells.append("")
                            continue
                        cells.append(
                            shared[index] if 0 <= index < len(shared) else ""
                        )
                    else:
                        cells.append(value.text)
                rows.append("\t".join(cells))
                size += len(rows[-1])
                if size > limit:
                    return "\n".join(rows)
        return "\n".join(rows)
    if "content.xml" in names:  # ODF
        root = _member_xml(zf, "content.xml")
        return "\n".join(
            "".join(node.itertext()).strip()
            for node in root.iter() if node.tag in (ODF_TEXT + "p", ODF_TEXT + "h")
        )
    return ""


def _sheet_info(zf, names):
    """Inspect stored formulas and chart references, never evaluate cells."""
    formulas, charts = [], []
    chart_ns = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
    for title, member in _xlsx_entries(zf, names)[:SHEET_MAX_SHEETS]:
        root = _member_xml(zf, member)
        for cell in root.iter(SS + "c"):
            formula = cell.findtext(SS + "f")
            if formula:
                formulas.append(f"{title[:64]}!{cell.get('r', '')[:20]}   ={formula[:512]}")
            if len(formulas) >= 1000:
                break
        if len(formulas) >= 1000:
            break
    for name in sorted(names):
        if name.startswith("xl/charts/chart") and name.endswith(".xml"):
            root = _member_xml(zf, name)
            title = " ".join(t.text or "" for t in root.iter(A + "t"))
            refs = [t.text[:120] for t in root.iter(chart_ns + "f") if t.text]
            charts.append((title[:160] or f"Chart {len(charts) + 1}")
                          + "\n" + "\n".join(refs[:20]))
            if len(charts) >= 100:
                break
    return {"Formulas": "\n".join(formulas), "Charts": "\n\n".join(charts)}


def _document_info(zf, names, limit):
    outline = []
    if "word/document.xml" in names:
        root = _member_xml(zf, "word/document.xml")
        for para in root.iter(W + "p"):
            style = para.find(W + "pPr/" + W + "pStyle")
            if style is None:
                continue
            name = style.get(W + "val", "").lower()
            if name.startswith(("heading", "title")):
                outline.append("".join(t.text or "" for t in para.iter(W + "t")))
    elif "content.xml" in names:
        root = _member_xml(zf, "content.xml")
        outline = ["".join(h.itertext()) for h in root.iter(ODF_TEXT + "h")]
    return {"Outline": "\n".join(outline)[:limit],
            "Text": _office_text(zf, names, limit)[:limit]}


def office_info(fd: int, engine: str) -> dict:
    """On-demand plain text for a separate view, independent of page rendering."""
    import json
    import tempfile
    import zipfile

    limit = 256 * 1024
    with _rewound(fd) as fh, tempfile.TemporaryDirectory(prefix="qv-info-") as tmp:
        kind = _office_suite_kind(fh, packages=True)
        if kind in (".deckcraft", ".ppt", ".pptx") and engine == "deckcraft":
            path = _craft_convert(fh, kind, engine, "info", tmp)
            with open(path, encoding="utf-8") as fp:
                slides = json.loads(fp.read(4 * 1024 * 1024))["slides"][:500]
            return {"Notes": "\n\n".join(
                f"{i}   {slide.get('title') or 'Slide'}\n{slide['notes']}"
                for i, slide in enumerate(slides, 1) if slide.get("notes"))[:limit]}
        if kind in (".xls", ".xlsb") and engine == "gridcraft":
            path = _craft_convert(fh, kind, engine, "xlsx", tmp)
            with zipfile.ZipFile(path) as zf:
                return _sheet_info(zf, set(zf.namelist()))
        if kind in (".rtf", ".doc") and engine == "wordcraft":
            path = _craft_convert(fh, kind, engine, "md", tmp)
            with open(path, encoding="utf-8", errors="replace") as fp:
                body = fp.read(limit)
            return {"Text": body, "Outline": "\n".join(
                line.lstrip("# ") for line in body.splitlines() if line.startswith("#"))}
        with zipfile.ZipFile(fh) as zf:
            names = set(zf.namelist())
            if kind == ".xlsx":
                return _sheet_info(zf, names)
            return _document_info(zf, names, limit)


def office_pages(fd: int, name: str, page_w: int, max_pages: int, start: int = 0,
                 engine: str = "libreoffice", scale: float = 1.0):
    """Yield (page_count, png_bytes) for an office document, as page images.

    Try the selected Craft reader, then LibreOffice if available.
    The built-in path never starts a converter. When no page can be
    rendered the worker falls back to the embedded thumbnail and text.
    """
    import sys

    for reader in _office_readers(engine):
        sent = False
        try:
            for item in _pages_via_office_suite(fd, page_w, max_pages, start,
                                                scale, reader):
                sent = True
                yield item
            if sent:
                return
        except Exception as exc:
            if sent:
                raise  # pages already out: a fallback would repeat them
            print("office reader %s: %s" % (reader, exc), file=sys.stderr)
    yield from _pages_via_qtextdocument(fd, name, page_w, max_pages, start,
                                        scale)


# Only the distro's own LibreOffice: the jail binds /usr and nothing else,
# so a Flatpak or AppImage copy could not run in here even if it were found.
OFFICE_SUITES = (
    "/usr/bin/soffice",
    "/usr/lib/libreoffice/program/soffice",
    "/usr/lib64/libreoffice/program/soffice",
)
# Inside the daemon's 20 s inactivity watchdog, with room left over for the
# built-in layout to run when this gives up.
OFFICE_SUITE_TIMEOUT = 12
OFFICE_SUITE_MAX_BYTES = 64 * 1024 * 1024


def office_suite() -> str:
    """Path of a LibreOffice the jail can run, or "" when there is none.

    Also asked by the daemon, whose office cache key changes with the answer:
    installing or removing LibreOffice must not leave pages from the other
    engine on screen.
    """
    import os

    for path in OFFICE_SUITES:
        if os.access(path, os.X_OK):
            return path
    return ""


# ODF packages name their type in a "mimetype" member.
_ODF_SUITE_KINDS = {
    b"application/vnd.oasis.opendocument.text": ".odt",
    b"application/vnd.oasis.opendocument.presentation": ".odp",
}
# The legacy binary formats share one container, the OLE2 compound file,
# and differ in the name of the main stream inside it. "Book" is Excel 5/95.
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_OLE_SUITE_KINDS = (
    ("WordDocument", ".doc"),
    ("PowerPoint Document", ".ppt"),
    ("Workbook", ".xls"),
    ("Book", ".xls"),
)


def _office_suite_kind(fh, *, packages=False) -> str:
    """Choose a safe staging extension from content, never a user filename.

    The ordinary path leaves modern workbooks to the grid. Converters
    and metadata readers also handle workbook and DeckCraft packages.
    """
    import zipfile

    fh.seek(0)  # is_zipfile leaves the position at the end before 3.13
    head = fh.read(8)
    fh.seek(0)
    if head[:5] == b"{\\rtf":
        return ".rtf"
    if head == _OLE_MAGIC:
        return _ole_kind(fh.read(OFFICE_SUITE_MAX_BYTES))
    if not zipfile.is_zipfile(fh):
        return ""
    fh.seek(0)
    with zipfile.ZipFile(fh) as zf:
        names = set(zf.namelist())
        if "word/document.xml" in names:
            return ".docx"
        if "ppt/presentation.xml" in names:
            return ".pptx"
        if packages:
            if "xl/workbook.xml" in names:
                return ".xlsx"
            if "xl/workbook.bin" in names:
                return ".xlsb"
        if "mimetype" in names:
            with zf.open("mimetype") as m:
                mime = m.read(64).strip()
            if packages:
                if mime == b"application/vnd.storyteller.deckcraft+zip":
                    return ".deckcraft"
                if mime == b"application/vnd.oasis.opendocument.spreadsheet":
                    return ".ods"
            return _ODF_SUITE_KINDS.get(mime, "")
    return ""


def _ole_kind(data: bytes) -> str:
    """Which legacy format an OLE2 compound file holds, from its directory.

    A directory entry is 128 bytes, aligned to 128 in the file: the name in
    UTF-16, zero-padded, with its byte length (terminator included) at
    offset 64. Requiring all three keeps a stream name that merely occurs in
    the document's text — "PowerPoint Document" typed into a Word file —
    from deciding the format.
    """
    import struct

    for name, kind in _OLE_SUITE_KINDS:
        needle = name.encode("utf-16-le") + b"\0\0"
        size = struct.pack("<H", len(needle))
        at = data.find(needle)
        while at != -1:
            if at % 128 == 0 and data[at + 64:at + 66] == size:
                return kind
            at = data.find(needle, at + 1)
    return ""


_CRAFT_INPUTS = {
    "deckcraft": (".deckcraft", ".pptx", ".ppt"),
    "wordcraft": (".docx", ".doc", ".rtf", ".odt"),
    "gridcraft": (".xls", ".xlsx", ".xlsb", ".ods"),
}


def _office_readers(engine):
    if engine in _CRAFT_INPUTS:
        yield engine
    if engine != "builtin" and office_suite():
        yield "libreoffice"


def _stage_office(fh, kind, tmp):
    import os

    src = os.path.join(tmp, "doc" + kind)
    fh.seek(0)
    with open(src, "wb") as out:
        data = fh.read(OFFICE_SUITE_MAX_BYTES + 1)
        if len(data) > OFFICE_SUITE_MAX_BYTES:
            raise RuntimeError("too large for the office suite")
        out.write(data)
    return src


def _craft_convert(fh, kind, engine, target, tmp):
    """Only worker-selected formats and commands, in the jail's tmpfs."""
    import os
    import subprocess

    if kind not in _CRAFT_INPUTS.get(engine, ()) or target not in ("pdf", "xlsx", "md", "info"):
        raise RuntimeError("unsupported Craft document")
    src = _stage_office(fh, kind, tmp)
    result = os.path.join(tmp, "preview." + target)
    cli = "/usr/bin/" + engine + "-cli"
    args = [cli, "convert", src, result]
    with open(result if target == "info" else os.devnull, "wb") as out:
        if target == "info":
            args = [cli, "info", src]
        subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out,
                       stderr=subprocess.DEVNULL, timeout=6, check=True,
                       cwd=tmp, env={"HOME": tmp, "PATH": "/usr/bin:/bin",
                                     "LANG": "C.UTF-8"})
    if not 0 < os.path.getsize(result) <= OFFICE_SUITE_MAX_BYTES:
        raise RuntimeError("invalid Craft output")
    return result


def _office_convert(fh, kind, reader, target, tmp):
    if reader == "libreoffice":
        if not kind or kind == ".deckcraft":
            raise RuntimeError("unsupported LibreOffice document")
        return _suite_convert(fh, kind, target, tmp)
    return _craft_convert(fh, kind, reader, target, tmp)


def _pages_via_office_suite(fd: int, page_w: int, max_pages: int, start: int = 0,
                            scale: float = 1.0, reader="libreoffice"):
    import tempfile

    with _rewound(fd) as fh:
        kind = _office_suite_kind(fh, packages=True)
        with tempfile.TemporaryDirectory(prefix="qv-office-") as tmp:
            pdf = _office_convert(fh, kind, reader, "pdf", tmp)
            yield from render_pdf(pdf, page_w, max_pages, start, scale, renderer=reader)


def _suite_convert(fh, kind: str, target: str, tmp: str) -> str:
    """Convert fh with LibreOffice to target, in tmp; the output's path.

    tmp is a private temporary directory in the jail's tmpfs, which the
    caller removes: it holds a copy of the document (LibreOffice wants a
    path; the jail has only a descriptor), a throwaway user profile, and
    the output. Nothing outlives the worker, and the jail has no network
    for a linked image to be fetched over.
    """
    import os
    import signal
    import subprocess

    soffice = office_suite()
    if not soffice:
        raise RuntimeError("no office suite")
    src = _stage_office(fh, kind, tmp)
    # Its own session, so a timeout can take down the whole tree:
    # soffice is a launcher that forks soffice.bin, and killing only
    # the launcher leaves the converter running.
    proc = subprocess.Popen(
        [soffice, "--headless", "--norestore", "--nologo",
         "--nolockcheck", "--nodefault",
         "-env:UserInstallation=file://" + tmp + "/profile",
         "--convert-to", target, "--outdir", tmp, src],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env={"HOME": tmp, "PATH": "/usr/bin:/bin",
             "SAL_USE_VCLPLUGIN": "svp"},
        start_new_session=True,
    )
    try:
        _out, err = proc.communicate(timeout=OFFICE_SUITE_TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()  # reaps it and closes the stderr pipe
        raise RuntimeError("timed out after %d s" % OFFICE_SUITE_TIMEOUT)
    result = os.path.join(tmp, "doc." + target)
    if not os.path.isfile(result):
        tail = err.decode("utf-8", "replace").strip()[-200:]
        raise RuntimeError("no %s produced (exit %s) %s"
                           % (target.upper(), proc.returncode, tail))
    return result


def _pages_via_qtextdocument(fd: int, name: str, page_w: int, max_pages: int,
                             start: int = 0, scale: float = 1.0):
    import zipfile

    from PySide6.QtCore import QSizeF, QUrl
    from PySide6.QtGui import QImage, QTextDocument

    page_h = int(page_w * PAGE_RATIO)
    with _rewound(fd) as fh:
        if not zipfile.is_zipfile(fh):
            raise RuntimeError("not an office document")
        fh.seek(0)
        with zipfile.ZipFile(fh) as zf:
            names = set(zf.namelist())
            body, images = _office_html(zf, names, page_w)
            if not body:
                raise RuntimeError("no layout for this document type")

            doc = QTextDocument()
            doc.setDocumentMargin(page_w * 0.06)
            for key, data in images.items():
                img = QImage.fromData(data)
                if not img.isNull():
                    doc.addResource(
                        QTextDocument.ResourceType.ImageResource,
                        QUrl(key), img,
                    )
            doc.setHtml(body)
            doc.setPageSize(QSizeF(page_w, page_h))
            count = min(doc.pageCount(), max_pages)
            yield from _document_pages(doc, page_w, page_h, count, start,
                                       scale=scale, chunks={"QuickView:Renderer": "builtin"})


def _office_html(zf, names, page_w: int = 900) -> tuple:
    """(html, images) for the document types QTextDocument can lay out."""
    if "word/document.xml" in names:
        return _docx_html(zf, names, page_w)
    if "xl/workbook.xml" in names:
        return _xlsx_html(zf, names), {}
    if "content.xml" in names and "styles.xml" in names and not _odf_deck(zf, names):
        return _odf_html(zf, names)
    return "", {}  # slide decks land here: nothing to lay out, only a thumbnail


def _odf_deck(zf, names) -> bool:
    """An ODF presentation or drawing: frames on a canvas, not running text.

    Read as text it comes out as every text box in a column, which looks
    like a broken document; its embedded thumbnail looks like the deck.
    """
    if "mimetype" not in names:
        return False
    with zf.open("mimetype") as m:
        kind = m.read(64).strip()
    return kind.startswith((b"application/vnd.oasis.opendocument.presentation",
                            b"application/vnd.oasis.opendocument.graphics"))


_HTML_HEAD = (
    "<body style='font-family:serif; font-size:11pt; color:#111;'>"
)


# The built-in .docx layout: what a machine without LibreOffice sees. It is
# an approximation by design — QTextDocument has no floats, no text wrap, no
# headers and no EMF — so the aim is the things it *can* show faithfully:
# image sizes, alignment, indents, run formatting and page breaks.
_DOCX_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_DOCX_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_DOCX_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_DOCX_V = "{urn:schemas-microsoft-com:vml}"
_DOCX_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_DOCX_PAGE_IN = 210 / 25.4  # the page is laid out as A4, 8.27 in wide
# Vector formats Qt has no reader for. Leaving them out is better than the
# empty frame a failed <img> leaves in the layout.
_DOCX_NO_RASTER = (".emf", ".wmf", ".emz", ".wmz", ".svm")
_DOCX_PAGE_BREAK = "\0page\0"


class _DocxContext:
    """What every paragraph needs: the package, its images, and the scale."""

    def __init__(self, zf, names, page_w: int):
        self.zf = zf
        self.images = {}
        self.ppi = page_w / _DOCX_PAGE_IN
        # Room between the margins that _pages_via_qtextdocument sets.
        self.max_img_w = page_w * 0.88 - 8
        self.rels = _docx_rels(zf, names)
        self.styles, self.size_pt, self.font = _docx_styles(zf, names)

    def px(self, inches: float) -> int:
        return max(0, round(inches * self.ppi))


def _docx_rels(zf, names) -> dict:
    """Relationship id -> package member, for the images a run can embed."""
    import posixpath

    rels = {}
    if "word/_rels/document.xml.rels" not in names:
        return rels
    for rel in _member_xml(zf, "word/_rels/document.xml.rels"):
        if rel.get("TargetMode") == "External":
            continue  # a URL: the jail has no network, and wants none
        target = rel.get("Target", "")
        if target.startswith("/"):
            member = target.lstrip("/")
        else:
            member = posixpath.normpath(posixpath.join("word", target))
        if member in names:
            rels[rel.get("Id")] = member
    return rels


def _docx_styles(zf, names) -> tuple:
    """(styleId -> lower-case style name, body size in pt, body font).

    The id is not the name: a Greek or German Word writes ids like "1" or
    "berschrift1" for what styles.xml calls "heading 1", and it is the name
    that is stable across languages. The body size and font come from the
    document defaults, overridden by the default paragraph style, which is
    where Word keeps them.
    """
    out, size, font = {}, 11.0, ""
    if "word/styles.xml" not in names:
        return out, size, font
    root = _member_xml(zf, "word/styles.xml")

    def take(rpr):
        nonlocal size, font
        if rpr is None:
            return
        sz = _docx_val(rpr, W + "sz")
        if sz and sz.isdigit() and 8 <= int(sz) <= 200:
            size = int(sz) / 2
        fonts = rpr.find(W + "rFonts")
        if fonts is not None and (fonts.get(W + "ascii") or fonts.get(W + "hAnsi")):
            font = fonts.get(W + "ascii") or fonts.get(W + "hAnsi")

    take(root.find(W + "docDefaults/" + W + "rPrDefault/" + W + "rPr"))
    for style in root.iter(W + "style"):
        node = style.find(W + "name")
        if node is not None:
            out[style.get(W + "styleId", "")] = (node.get(W + "val") or "").lower()
        if style.get(W + "type") == "paragraph" and style.get(W + "default") in ("1", "true"):
            take(style.find(W + "rPr"))
    return out, size, font


def _docx_outer(node, tag: str):
    """Descendants with this tag, not looking inside a text box.

    A text box's paragraphs are laid out on their own (see _docx_inline);
    reaching into one from the drawing around it would show its pictures,
    and any text box nested in it, a second time.
    """
    for child in node:
        if child.tag == tag:
            yield child
        elif child.tag != W + "txbxContent":
            yield from _docx_outer(child, tag)


def _docx_on(props, tag: str) -> bool:
    """A toggle property: present and not switched off by its w:val."""
    node = props.find(W + tag) if props is not None else None
    if node is None:
        return False
    return node.get(W + "val", "true").lower() not in ("0", "false", "off", "none")


def _docx_val(props, path: str):
    node = props.find(path) if props is not None else None
    return node.get(W + "val") if node is not None else None


def _docx_twips(value, default: float = 0.0) -> float:
    """A twentieth-of-a-point measure, in inches."""
    try:
        return int(value) / 1440
    except (TypeError, ValueError):
        return default


def _docx_html(zf, names, page_w: int = 900) -> tuple:
    ctx = _DocxContext(zf, names, page_w)
    root = _member_xml(zf, "word/document.xml")
    body = root.find(W + "body")
    parts = _docx_blocks(body if body is not None else root, ctx)
    family = "'%s', serif" % ctx.font.replace("'", "") if ctx.font else "serif"
    head = "<body style=\"font-family:%s; font-size:%dpx; color:#111;\">" % (
        family, ctx.px(ctx.size_pt / 72))
    return head + "".join(p for p in parts if p) + "</body>", ctx.images


def _docx_blocks(container, ctx) -> list:
    """Paragraphs and tables, in order, from a body, cell or content control.

    Only direct children: a table's paragraphs belong to its cells, and
    walking every descendant — as this once did — printed each of them twice.
    """
    parts = []
    for block in container:
        if block.tag == W + "p":
            parts.append(_docx_paragraph(block, ctx))
        elif block.tag == W + "tbl":
            parts.append(_docx_table(block, ctx))
        elif block.tag in (W + "sdt", W + "customXml", W + "sdtContent"):
            inner = block.find(W + "sdtContent")
            parts += _docx_blocks(inner if inner is not None else block, ctx)
    return parts


def _docx_inline(node, ctx, pieces: list, boxes: list):
    """Collect a paragraph's runs in reading order.

    Recursive because runs hide inside hyperlinks, tracked insertions and
    content controls. A text box's paragraphs are *not* this paragraph's
    text: they are collected into `boxes` and set after it. Of an
    mc:AlternateContent, only the first choice is read — the fallback is
    the same drawing again, for older readers.
    """
    for child in node:
        tag = child.tag
        if tag == W + "r":
            _docx_run(child, ctx, pieces, boxes)
        elif tag == W + "del" or tag == W + "pPr":
            continue
        elif tag == _DOCX_MC + "AlternateContent":
            choice = child.find(_DOCX_MC + "Choice")
            if choice is not None:
                _docx_inline(choice, ctx, pieces, boxes)
        elif tag == W + "txbxContent":
            boxes += _docx_blocks(child, ctx)
        else:
            _docx_inline(child, ctx, pieces, boxes)


def _docx_run(run, ctx, pieces: list, boxes: list):
    props = run.find(W + "rPr")
    for child in run:
        tag = child.tag
        if tag == W + "t":
            pieces.append(_docx_styled(_escape(child.text), props, ctx))
        elif tag == W + "tab":
            pieces.append("&emsp;&emsp;")
        elif tag in (W + "br", W + "cr"):
            if child.get(W + "type") == "page":
                pieces.append(_DOCX_PAGE_BREAK)
            else:
                pieces.append("<br>")
        elif tag == W + "drawing":
            pieces.append(_docx_drawing(child, ctx))
            for box in _docx_outer(child, W + "txbxContent"):
                boxes += _docx_blocks(box, ctx)
        elif tag == W + "pict":
            pieces.append(_docx_vml(child, ctx))
            for box in _docx_outer(child, W + "txbxContent"):
                boxes += _docx_blocks(box, ctx)
        elif tag == _DOCX_MC + "AlternateContent":
            choice = child.find(_DOCX_MC + "Choice")
            if choice is not None:
                _docx_run(choice, ctx, pieces, boxes)


def _docx_styled(markup: str, props, ctx) -> str:
    if not markup or props is None:
        return markup
    css = []
    size = _docx_val(props, W + "sz")
    if size and size.isdigit():
        css.append("font-size:%dpx" % max(ctx.px(int(size) / 2 / 72), 4))
    colour = _docx_val(props, W + "color")
    if colour and len(colour) == 6 and colour.lower() != "auto":
        css.append("color:#%s" % colour)
    fonts = props.find(W + "rFonts")
    if fonts is not None:
        family = fonts.get(W + "ascii") or fonts.get(W + "hAnsi")
        if family:
            css.append("font-family:'%s'" % family.replace("'", ""))
    if _docx_on(props, "strike") or _docx_on(props, "dstrike"):
        css.append("text-decoration:line-through")
    if css:
        markup = "<span style=\"%s\">%s</span>" % (";".join(css), markup)
    if _docx_on(props, "b"):
        markup = "<b>%s</b>" % markup
    if _docx_on(props, "i"):
        markup = "<i>%s</i>" % markup
    if _docx_on(props, "u"):
        markup = "<u>%s</u>" % markup
    shift = _docx_val(props, W + "vertAlign")
    if shift == "superscript":
        markup = "<sup>%s</sup>" % markup
    elif shift == "subscript":
        markup = "<sub>%s</sub>" % markup
    return markup


def _docx_image(ctx, rel_id, w_in: float, h_in: float) -> str:
    member = ctx.rels.get(rel_id)
    if not member or member.lower().endswith(_DOCX_NO_RASTER):
        return ""
    if not _stash_image(ctx.zf, member, ctx.images):
        return ""
    w, h = ctx.px(w_in), ctx.px(h_in)
    if w <= 0 or h <= 0:
        return "<img src='%s' width='%d'>" % (_escape(member), min(420, ctx.max_img_w))
    if w > ctx.max_img_w:  # wider than the text column: shrink, keep aspect
        h = round(h * ctx.max_img_w / w)
        w = int(ctx.max_img_w)
    return "<img src='%s' width='%d' height='%d'>" % (_escape(member), w, h)


def _docx_drawing(drawing, ctx) -> str:
    """A DrawingML picture, at the size the document gives it.

    wp:extent is in EMUs, 914400 to the inch.
    """
    extent = drawing.find(".//" + _DOCX_WP + "extent")
    w_in = h_in = 0.0
    if extent is not None:
        try:
            w_in = int(extent.get("cx", 0)) / 914400
            h_in = int(extent.get("cy", 0)) / 914400
        except ValueError:
            pass
    out = []
    for blip in _docx_outer(drawing, _DOCX_A + "blip"):
        out.append(_docx_image(ctx, blip.get(_DOCX_R + "embed"), w_in, h_in))
    return "".join(out)


def _docx_vml(pict, ctx) -> str:
    """A legacy VML picture (Word 2003 and older), sized from its style."""
    import re

    out = []
    for shape in _docx_outer(pict, _DOCX_V + "shape"):
        dims = {}
        for key, num, unit in re.findall(
            r"(width|height)\s*:\s*([\d.]+)\s*(pt|in|px)?", shape.get("style", "")
        ):
            scale = {"in": 1.0, "px": 1 / 96}.get(unit, 1 / 72)
            try:
                dims[key] = float(num) * scale
            except ValueError:
                pass
        for data in _docx_outer(shape, _DOCX_V + "imagedata"):
            out.append(_docx_image(
                ctx, data.get(_DOCX_R + "id"),
                dims.get("width", 0.0), dims.get("height", 0.0),
            ))
    return "".join(out)


def _docx_paragraph(para, ctx) -> str:
    props = para.find(W + "pPr")
    style = ctx.styles.get(_docx_val(props, W + "pStyle") or "", "")
    pieces, boxes = [], []
    _docx_inline(para, ctx, pieces, boxes)

    css = []
    align = _docx_val(props, W + "jc")
    css_align = {"center": "center", "right": "right", "end": "right",
                 "both": "justify", "distribute": "justify"}.get(align or "")
    if css_align:
        css.append("text-align:%s" % css_align)
    ind = props.find(W + "ind") if props is not None else None
    numbered = props is not None and props.find(W + "numPr") is not None
    left = 0.0
    if ind is not None:
        left = _docx_twips(ind.get(W + "left") or ind.get(W + "start"))
        first = _docx_twips(ind.get(W + "firstLine"))
        first -= _docx_twips(ind.get(W + "hanging"))
        if first and not numbered:
            css.append("text-indent:%dpx" % ctx.px(first))
    spacing = props.find(W + "spacing") if props is not None else None
    if spacing is not None:
        for side, attr in (("top", "before"), ("bottom", "after")):
            if spacing.get(W + attr) is not None:
                css.append("margin-%s:%dpx" % (side, ctx.px(_docx_twips(spacing.get(W + attr)))))
    if props is not None and _docx_on(props, "pageBreakBefore"):
        css.append("page-break-before:always")

    bullet = numbered or style.startswith("list")
    if bullet:
        level = _docx_val(props, W + "numPr/" + W + "ilvl") or "0"
        depth = int(level) if level.isdigit() else 0
        left = max(left, 0.25 * (depth + 1))
        pieces.insert(0, "•&nbsp;&nbsp;")
    if left:
        css.append("margin-left:%dpx" % ctx.px(left))

    # A page break inside the paragraph splits it: what follows starts a page.
    chunks = "".join(pieces).split(_DOCX_PAGE_BREAK)
    out = []
    for n, body in enumerate(chunks):
        chunk_css = list(css)
        if n:
            chunk_css.append("page-break-before:always")
        out.append(_docx_block(body, style, chunk_css))
    return "".join(out) + "".join(boxes)


def _docx_block(body: str, style: str, css: list) -> str:
    attr = " style=\"%s\"" % ";".join(css) if css else ""
    if not body.strip():
        return "<p%s>&nbsp;</p>" % attr
    if style == "title":
        if not any(c.startswith("text-align") for c in css):
            attr = " style=\"%s\"" % ";".join(css + ["text-align:center"])
        return "<h1%s>%s</h1>" % (attr, body)
    if style.startswith("heading "):
        level = style.rsplit(" ", 1)[-1]
        level = min(int(level), 4) if level.isdigit() else 2
        return "<h%d%s>%s</h%d>" % (level, attr, body, level)
    return "<p%s>%s</p>" % (attr, body)


def _docx_table(table, ctx) -> str:
    rows = []
    for row in table.findall(W + "tr"):
        cells = []
        for cell in row.findall(W + "tc"):
            props = cell.find(W + "tcPr")
            if _docx_val(props, W + "vMerge") == "continue":
                continue  # the cell above spans down into this one
            span = _docx_val(props, W + "gridSpan")
            attr = " colspan='%s'" % span if span and span.isdigit() else ""
            shade = props.find(W + "shd") if props is not None else None
            fill = shade.get(W + "fill") if shade is not None else None
            style = "padding:4px"
            if fill and len(fill) == 6 and fill.lower() != "auto":
                style += ";background-color:#%s" % fill
            inner = "".join(_docx_blocks(cell, ctx))
            cells.append("<td%s style='%s'>%s</td>" % (attr, style, inner))
        rows.append("<tr>%s</tr>" % "".join(cells))
    return (
        "<table border='1' cellspacing='0' width='100%%'>%s</table>"
        % "".join(rows)
    )


def _xlsx_html(zf, names) -> str:
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = _member_xml(zf, "xl/sharedStrings.xml")
        shared = [
            "".join(node.text or "" for node in item.iter(SS + "t"))
            for item in root.iter(SS + "si")
        ]
    tables = []
    sheets = sorted(
        n for n in names
        if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
    )
    for number, sheet in enumerate(sheets, 1):
        root = _member_xml(zf, sheet)
        rows = []
        for row in root.iter(SS + "row"):
            cells = []
            for cell in row.iter(SS + "c"):
                value = cell.find(SS + "v")
                if value is None or value.text is None:
                    text = ""
                elif cell.get("t") == "s":
                    try:  # see _office_text: one bad cell, not one bad file
                        index = int(value.text)
                    except ValueError:
                        index = -1
                    text = shared[index] if 0 <= index < len(shared) else ""
                else:
                    text = value.text
                cells.append(
                    "<td style='padding:3px 6px'>%s</td>" % _escape(text)
                )
            rows.append("<tr>%s</tr>" % "".join(cells))
            if len(rows) > 500:  # a preview, not the whole workbook
                break
        if rows:
            tables.append(
                "<h3>Sheet %d</h3><table border='1' cellspacing='0'>%s</table>"
                % (number, "".join(rows))
            )
    return _HTML_HEAD + "".join(tables) + "</body>" if tables else ""


def _odf_html(zf, names) -> tuple:
    ODF_H = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}h"
    images = {}
    root = _member_xml(zf, "content.xml")
    parts = []
    for node in root.iter():
        if node.tag == ODF_TEXT + "p":
            text = _escape("".join(node.itertext()).strip())
            parts.append("<p>%s</p>" % (text or "&nbsp;"))
        elif node.tag == ODF_H:
            parts.append("<h2>%s</h2>" % _escape("".join(node.itertext())))
        elif node.tag == ODF_TABLE + "table":
            rows = []
            for row in node.iter(ODF_TABLE + "table-row"):
                cells = [
                    "<td style='padding:3px 6px'>%s</td>"
                    % _escape("".join(cell.itertext()))
                    for cell in row.iter(ODF_TABLE + "table-cell")
                ]
                rows.append("<tr>%s</tr>" % "".join(cells))
            parts.append(
                "<table border='1' cellspacing='0'>%s</table>" % "".join(rows)
            )
    return _HTML_HEAD + "".join(parts) + "</body>", images


def read_workbook(fd: int, name: str = "", engine: str = "libreoffice") -> dict:
    """Read a spreadsheet's cells as text, sheet by sheet.

    Returns {"sheets": [{"name", "rows", "cols", "align", "clipped"}, ...],
    "clipped": bool}. Every sheet is bounded (rows, columns and the length of
    one cell), so a workbook with a million-row sheet costs the same as a
    small one: the daemon is showing a preview, not opening the file.

    Read XML cells directly. Only convert binary workbooks to xlsx.
    """
    import tempfile
    import zipfile

    reader = "cells"
    with _rewound(fd) as fh:
        binary = not zipfile.is_zipfile(fh)
        if not binary:
            with zipfile.ZipFile(fh) as zf:
                binary = "xl/workbook.bin" in zf.namelist()
        if not binary:
            sheets = _workbook_sheets(fh)
        else:
            kind = _office_suite_kind(fh, packages=True)
            if kind not in (".xls", ".xlsb"):
                raise RuntimeError("not a spreadsheet")
            for reader in _office_readers(engine):
                try:
                    with tempfile.TemporaryDirectory(prefix="qv-office-") as tmp:
                        path = _office_convert(fh, kind, reader, "xlsx", tmp)
                        with open(path, "rb") as xlsx:
                            sheets = _workbook_sheets(xlsx)
                    break
                except Exception:
                    continue
            else:
                if engine == "builtin" or kind != ".xls":
                    raise RuntimeError("no workbook conversion succeeded")
                sheets = _legacy_sheets(fh)
                reader = "legacy"

    clipped = len(sheets) > SHEET_MAX_SHEETS
    sheets = sheets[:SHEET_MAX_SHEETS]
    if not any(sheet["rows"] for sheet in sheets):
        raise RuntimeError("no cells to show")
    return {"sheets": sheets, "clipped": clipped, "renderer": reader}
