#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""Markdown previews for WebEngine and paged Qt rendering in the worker."""

from qv.rendering.document_io import _rewound
from qv.rendering.pages import (
    DEFAULT_BOOK_THEME, EPUB_MAX_TOC, OUTLINE_MAX_TITLE, PAGE_RATIO, _document_pages, book_theme,
)
from qv.rendering.text import text_stats


READING_THEMES = {
    "github": ("#ffffff","#1f2328","#1f2328","#59636e","system-ui","#0969da"),
    "obsidian": ("#222128","#dcd9e7","#c7abff","#a5a1b6","system-ui","#c5a6fc"),
    "paper": ("#f6edda","#433523","#302013","#715d44","serif","#88512d"),
    "editorial": ("#fbfaf7","#292824","#8b3424","#625c54","serif","#a33926"),
    "midnight": ("#111827","#cad6ee","#f0f6ff","#9baac7","system-ui","#88baff"),
    "terminal": ("#101912","#a6deb0","#d5ffd1","#86b997","monospace","#8ce3a1"),
}


def safe_css(css):
    import re

    if not isinstance(css, str) or len(css) > 8192:
        return ""
    # Imported styles are local visual overrides, never markup or resource loads.
    if re.search(r"[<>@\\\x00]|/\*|url\s*\(|image-set\s*\(|expression\s*\(", css, re.I):
        return ""
    return " ".join(css.splitlines()).strip()


def _appearance(theme, code_style, reading):
    import re

    palette = book_theme(theme)
    family = "system-ui"
    accent = "#58a6ff" if QColor_lightness(palette["bg"]) < 128 else "#0969da"
    if preset := READING_THEMES.get(reading.get("markdown_theme")):
        bg, fg, head, muted, family, accent = preset
        palette = dict(bg=bg, fg=fg, head=head, muted=muted)
    font = reading.get("reading_font","theme")
    if font != "theme" and re.fullmatch(r"[\w .-]{1,96}",font):
        family = font
    style = reading.get("markdown_code", "auto")
    return palette, family, accent, code_style if style == "auto" else style


def markdown_html(fd: int, name: str, theme: str = DEFAULT_BOOK_THEME,
                  code_style: str = "native", *, notes=True, siblings=None, reading=None) -> dict:
    """Render Markdown for WebEngine. The view resolves local artwork separately.

    Returns {"html", "toc", "stats"} where toc is [{title, level, id}, ...].
    Runs in the jail so untrusted Markdown, HTML tags and Pygments regexes
    never touch the daemon.
    """
    import base64
    import html as _html
    import re
    import markdown
    from markdown.extensions.toc import TocExtension

    with _rewound(fd) as fh:
        data = fh.read(MARKDOWN_MAX_BYTES)
    text = data.decode("utf-8", errors="replace")
    if not text.strip():
        raise RuntimeError("empty document")

    base = text_stats(data, text)
    reading = reading or {}
    palette, family, accent, code_style = _appearance(theme, code_style, reading)
    heading = reading.get("reading_headings", 100) / 100
    custom = safe_css(reading.get("markdown_css"))
    table = {"grid":"", "simple":"th, td { border-width: 0 0 1px; }"}.get(reading.get("markdown_tables"))

    if notes:
        from qv.documents.notes import Note
        if name.lower().endswith((".mmd", ".mermaid")):
            text = "```mermaid\n" + text + "\n```"
        note = Note(text, siblings or {})
        text = note.text

    # Python-Markdown requires a blank line before a list; GFM allows
    # starting a list immediately after a paragraph line.
    fixed_lines, fence, prev = [], None, ""
    for line in text.splitlines():
        s = line.lstrip()
        if fence is not None:
            fixed_lines.append(line)
            if s.startswith(fence):
                fence = None
            prev = line
            continue
        if s.startswith("```") or s.startswith("~~~"):
            fence = s[:3]
            if name.lower().endswith((".rmd", ".qmd")):
                line = re.sub(r"^(`{3,}|~{3,})\{([\w+.-]+)[^}]*\}\s*$", r"\1\2", line)
            fixed_lines.append(line)
            prev = line
            continue
        if name.lower().endswith((".mdx", ".mdc")):
            line = line.replace("<", "&lt;")
        # GitHub parses Markdown inside disclosures without a markdown attribute.
        line = re.sub(r"^( {0,3}<details(?:\s+open)?)\s*>", r'\1 markdown="1">', line, flags=re.I)
        q_cur = re.match(r"^(\s*(?:>\s*)+)(.*)$", line)
        q_prev = re.match(r"^(\s*(?:>\s*)+)(.*)$", prev)
        cur_body = q_cur.group(2) if q_cur else line
        prev_body = q_prev.group(2) if q_prev else prev
        cur_prefix = q_cur.group(1) if q_cur else ""
        is_list = bool(re.match(r"^\s*(?:[-*+]|\d+[.)])\s+\S", cur_body))
        prev_s = prev_body.lstrip()
        prev_is_list = bool(re.match(r"^(?:[-*+]|\d+[.)])\s+", prev_s))
        same_quote = bool(q_cur) == bool(q_prev)
        if (is_list and same_quote and prev_body.strip() and not prev_is_list
                and not prev_s.startswith("#")):
            fixed_lines.append(cur_prefix.rstrip() if cur_prefix else "")
        fixed_lines.append(line)
        prev = line
    text_for_md = "\n".join(fixed_lines)

    md = markdown.Markdown(
        extensions=["fenced_code", "tables", "sane_lists", "footnotes", "md_in_html", "def_list", "admonition",
                    TocExtension(permalink=False)],
    )
    if notes:
        note.register(md)
    body = md.convert(text_for_md)

    # Flatten nested toc_tokens into [{title, level, id}].
    toc = []

    def walk_toc(tokens):
        for tok in tokens:
            if len(toc) >= EPUB_MAX_TOC:
                return
            toc.append({
                "title": str(tok.get("name", ""))[:OUTLINE_MAX_TITLE],
                "level": max(0, min(int(tok.get("level", 1)) - 1, 5)),
                "id": str(tok.get("id", "")),
            })
            walk_toc(tok.get("children") or [])

    walk_toc(getattr(md, "toc_tokens", None) or [])

    # Strip active/unsafe elements while keeping safe layout HTML (img, p, details, kbd).
    body = re.sub(
        r"<(script|iframe|object|embed|style|meta|link)\b[^>]*>.*?</\1\s*>",
        "", body, flags=re.I | re.S,
    )
    body = re.sub(
        r"<(script|iframe|object|embed|style|meta|link)\b[^>]*/?>",
        "", body, flags=re.I,
    )
    # Restrict attribute removal to tags so escaped examples survive preview and Copy.
    handler = re.compile(r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)
    body = re.sub(r"""<[a-zA-Z](?:[^<>"']|"[^"]*"|'[^']*')*""",
                  lambda tag: handler.sub("", tag[0]), body)

    # Highlight fenced code blocks with Pygments and add a copy link.
    pyg_css = ""
    code_bg = _mix(palette["bg"], palette["muted"], 0.14).name()
    try:
        from pygments import highlight
        from pygments.formatters import HtmlFormatter
        from pygments.lexers import get_lexer_by_name
        from pygments.styles import get_style_by_name
        from pygments.util import ClassNotFound

        style_obj = get_style_by_name(code_style)
        if style_obj.background_color:
            code_bg = style_obj.background_color
        formatter = HtmlFormatter(nowrap=True, style=code_style)
        pyg_css = HtmlFormatter(style=code_style).get_style_defs(".highlight")
    except Exception:
        highlight = formatter = get_lexer_by_name = ClassNotFound = None

    def replace_code(match):
        lang = (match.group(1) or "").strip()
        raw_code = _html.unescape(match.group(2))
        if raw_code.endswith("\n"):
            raw_code = raw_code[:-1]
        b64 = base64.urlsafe_b64encode(raw_code.encode("utf-8")).decode("ascii")
        rendered = _html.escape(raw_code)
        if highlight is not None and lang:
            try:
                lexer = get_lexer_by_name(lang, stripall=False)
                rendered = highlight(raw_code, lexer, formatter)
            except ClassNotFound:
                pass
        if notes and lang.lower() == "mermaid":
            return note.placeholder("mermaid", raw_code, f'<pre>{_html.escape(raw_code)}</pre>')
        if reading.get("sample"):
            return f'<pre class="highlight"><code>{rendered}</code></pre>'
        lang_html = f'<span class="code-lang">{_html.escape(lang)}</span>' if lang else "<span></span>"
        return (
            f'<div class="code-block">'
            f'<div class="code-head">{lang_html}'
            f'<label><input type="checkbox"> Wrap Lines</label>'
            f'<a class="code-copy" href="quickview-copy:{b64}">Copy</a></div>'
            f'<pre class="highlight"><code>{rendered}</code></pre>'
            f'</div>'
        )

    body = re.sub(
        r'<pre><code(?:\s+class="language-([^"]*)")?>(.*?)</code></pre>',
        replace_code, body, flags=re.S,
    )

    # GitHub alerts: > [!NOTE], > [!TIP], > [!IMPORTANT], > [!WARNING], > [!CAUTION]
    alert_labels = {
        "NOTE": ("note", "Note"),
        "TIP": ("tip", "Tip"),
        "IMPORTANT": ("important", "Important"),
        "WARNING": ("warning", "Warning"),
        "CAUTION": ("caution", "Caution"),
    }

    def replace_alert(match):
        kind = match.group(1).upper()
        cls, label = alert_labels.get(kind, (kind.lower(), kind.title()))
        rest = match.group(2)
        return (
            f'<blockquote class="alert alert-{cls}">'
            f'<p class="alert-title">{label}</p>'
            f'<p>{rest}</p>'
        )

    body = re.sub(
        r'<blockquote>\s*<p>\[!([a-z][a-z0-9-]{0,31})\][+-]?\s*(?:<br\s*/?>)?\s*(.*?)</p>',
        replace_alert, body, flags=re.I | re.S,
    )

    # Task lists: <li>[ ] ... and <li>[x] ...
    body = re.sub(
        r'<li>\s*\[ \]\s*',
        '<li class="task"><input type="checkbox" disabled> ', body,
    )
    body = re.sub(
        r'<li>\s*\[[xX]\]\s*',
        '<li class="task"><input type="checkbox" checked disabled> ', body,
    )

    if notes:
        body = note.finish(body, palette)

    # Wrap tables for horizontal scroll on narrow panels.
    body = re.sub(r'<table>(.*?)</table>',
                  r'<div class="table-wrap"><table>\1</table></div>',
                  body, flags=re.S)

    border = _mix(palette["bg"], palette["muted"], 0.30).name()
    inline_bg = _mix(palette["bg"], palette["muted"], 0.18).name()
    row_alt = _mix(palette["bg"], palette["muted"], 0.08).name()
    if table is None:
        table = f"tr:nth-child(even) td {{ background: {row_alt}; }}"

    doc_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'">
<style>
:root {{ color-scheme: {"dark" if QColor_lightness(palette["bg"]) < 128 else "light"}; }}
* {{ box-sizing: border-box; }}
body {{
    margin: 0; padding: clamp(16px, 4vw, 32px);
    background: {palette["bg"]}; color: {palette["fg"]};
    font-family: {family}, sans-serif;
    font-size: {reading.get("reading_size",16)}px; line-height: {reading.get("reading_leading",150)/100:g};
    word-wrap: break-word;
}}
.md-body {{ max-width: {reading.get("reading_width",860)}px; margin: 0 auto; }}
.note-embed {{ white-space: pre-wrap; display: block; padding: 12px; border-left: 3px solid {accent}; background: {row_alt}; }}
.wikilink {{ color: {accent}; }}
math[display="block"] {{ overflow-x: auto; padding: 0.5em; }}
h1, h2, h3, h4, h5, h6 {{
    color: {palette["head"]}; font-weight: 600; line-height: 1.25;
    margin: 24px 0 16px;
}}
h1, h2 {{ padding-bottom: 0.3em; border-bottom: 1px solid {border}; }}
h1 {{ font-size: {2*heading:g}em; }}
h2 {{ font-size: {1.5*heading:g}em; }}
h3 {{ font-size: {1.25*heading:g}em; }}
.md-body > :first-child {{ margin-top: 0; }}
p, details {{ margin: 0 0 {reading.get("reading_gap",16)}px; }}
summary {{ cursor: pointer; }}
details[open] > summary {{ margin-bottom: 16px; }}
a {{ color: {accent}; text-decoration: underline; text-underline-offset: 0.15em; }}
img {{ max-width: 100%; vertical-align: middle; object-fit: contain; }}
img:not([height]) {{ height: auto; }}
a:has(> img:only-child) {{ text-decoration: none; }}
a:has(> img:only-child) + a:has(> img:only-child) {{ margin-inline-start: 4px; }}
hr {{ border: none; border-top: 1px solid {border}; margin: 1.5em 0; }}
ul, ol {{ padding-left: 1.6em; margin: 0 0 0.9em 0; }}
li {{ margin: 0.22em 0; }}
li.task {{ list-style: none; margin-left: -1.3em; }}
li.task input {{ margin-right: 0.45em; vertical-align: middle; }}
code {{
    font-family: ui-monospace, "JetBrains Mono", monospace;
    font-size: 0.88em; background: {inline_bg};
    padding: 0.15em 0.4em; border-radius: 5px;
}}
.code-block {{
    background: {code_bg}; border: 1px solid {border};
    border-radius: 8px; margin: 1em 0; overflow: hidden;
}}
.code-head {{
    display: flex; justify-content: space-between; align-items: center;
    padding: 5px 12px; border-bottom: 1px solid {border};
    font-size: 11px; color: {palette["muted"]};
    background: rgba(128, 128, 128, 0.06);
}}
.code-lang {{ font-family: ui-monospace, monospace; text-transform: lowercase; }}
.code-copy {{
    color: {palette["muted"]}; border: 1px solid {border};
    border-radius: 5px; padding: 1px 8px; font-size: 11px;
    text-decoration: none;
}}
.code-copy:hover {{ color: {palette["head"]}; background: rgba(128,128,128,0.12); text-decoration: none; }}
.code-block pre {{
    margin: 0; padding: 12px 14px; overflow-x: auto;
    font-family: ui-monospace, "JetBrains Mono", monospace;
    font-size: 13px; line-height: 1.5; background: transparent;
}}
.code-block pre code {{ background: none; padding: 0; font-size: inherit; }}
.code-block:has(.code-head input:checked) pre {{ white-space: pre-wrap; overflow-wrap: anywhere; }}
.admonition {{ border-left: 3px solid {accent}; padding: 8px 16px; background: {row_alt}; }}
.admonition-title, dt {{ font-weight: 650; }}
blockquote {{
    margin: 1em 0; padding: 0.35em 1em;
    border-left: 3px solid {palette["muted"]}; color: {palette["muted"]};
}}
blockquote p:last-child {{ margin-bottom: 0; }}
blockquote.alert {{
    background: rgba(128, 128, 128, 0.06); border-radius: 0 6px 6px 0;
    padding: 0.65em 1em; color: {palette["fg"]};
}}
blockquote.alert .alert-title {{ font-weight: 650; margin-bottom: 0.35em; }}
blockquote.alert-note {{ border-left-color: #388bfd; }}
blockquote.alert-note .alert-title {{ color: #58a6ff; }}
blockquote.alert-tip {{ border-left-color: #3fb950; }}
blockquote.alert-tip .alert-title {{ color: #3fb950; }}
blockquote.alert-important {{ border-left-color: #a371f7; }}
blockquote.alert-important .alert-title {{ color: #bc8cff; }}
blockquote.alert-warning {{ border-left-color: #d29922; }}
blockquote.alert-warning .alert-title {{ color: #e3b341; }}
blockquote.alert-caution {{ border-left-color: #f85149; }}
blockquote.alert-caution .alert-title {{ color: #ff7b72; }}
.table-wrap {{ overflow-x: auto; margin: 0 0 16px; }}
table {{ border-collapse: collapse; width: 100%; text-align: left; }}
th, td {{ padding: 6px 13px; border: 1px solid {border}; }}
th {{ font-weight: 600; color: {palette["head"]}; }}
{table}
kbd {{
    font-family: ui-monospace, monospace; font-size: 0.85em;
    padding: 2px 6px; border: 1px solid {border}; border-radius: 4px;
    background: {inline_bg};
}}
::-webkit-scrollbar {{ width: 8px; height: 8px; }}
::-webkit-scrollbar-track {{ background: transparent; }}
::-webkit-scrollbar-thumb {{ background: {palette["muted"]}; border-radius: 4px; }}
{pyg_css}
{custom}
</style></head><body><div class="md-body">{body}</div></body></html>"""

    plain_words = len(re.sub(r"<[^>]+>", " ", body).split())
    stats = {
        "words": plain_words,
        "encoding": base["encoding"],
        "lines": base["lines"],
        "images": len(re.findall(r"!\[[^\]]*\]\(", text))
        + len(re.findall(r"<img\b", text, re.I)),
        "links": len(re.findall(r"(?<!!)\[[^\]]+\]\(", text)),
        "code_blocks": text.count("```") // 2 + text.count("~~~") // 2,
    }
    result = {"html": doc_html, "toc": toc, "stats": stats}
    if notes:
        result["notes"] = note.info
    return result


def QColor_lightness(hex_colour: str) -> int:
    from PySide6.QtGui import QColor
    return QColor(hex_colour).lightness()


# ---------------------------------------------------------------- markdown
# Qt parses Markdown itself (md4c, behind QTextDocument.setMarkdown), so a
# rendered preview needs no library and no HTML engine — but the parse is a
# parse, and it happens in here rather than in the daemon like every other
# one. What comes back is page images, so Markdown scrolls, caches and
# streams exactly like a PDF.
MARKDOWN_MAX_BYTES = 2 * 1024 * 1024


def markdown_pages(fd: int, name: str, page_w: int, max_pages: int,
                   start: int = 0, theme: str = DEFAULT_BOOK_THEME,
                   scale: float = 1.0, code_style: str = "one-dark", *, reading=None):
    """Yield (info, png_bytes) for a Markdown file, as one continuous strip.

    The document is laid out unpaginated and cut into tiles that butt up
    against each other, so the daemon's page column shows it as a single
    scroll rather than a stack of sheets. Only the last tile is shorter.

    info is {"count", "chapters"} and is the same dict on every tile, like
    the EPUB path: the headings are a property of the layout that produced
    the tiles, so the sidebar can be built from the first frame.
    """
    from PySide6.QtGui import QTextDocument

    import json
    import re

    with _rewound(fd) as fh:
        data = fh.read(MARKDOWN_MAX_BYTES)
    text = data.decode("utf-8", errors="replace")
    if not text.strip():
        raise RuntimeError("empty document")
    base = text_stats(data, text)

    page_h = int(page_w * PAGE_RATIO)
    reading = reading or {}
    palette, family, _, code_style = _appearance(theme, code_style, reading)
    doc = QTextDocument()
    doc.setDocumentMargin(max(page_w * 0.06, (page_w - reading.get("reading_width", 860))/2))
    font = doc.defaultFont()
    if family != "system-ui":
        font.setFamily(family)
    if reading:
        font.setPixelSize(reading.get("reading_size", 16))
    else:
        font.setPointSize(11)
    doc.setDefaultFont(font)
    # The GitHub dialect is the one people actually write: tables, task
    # lists, strikethrough, fenced code.
    doc.setMarkdown(
        _strip_markdown_html(text),
        QTextDocument.MarkdownFeature.MarkdownDialectGitHub,
    )
    words = len(doc.toPlainText().split())
    stats = {
        "words": words, "encoding": base["encoding"],
        "lines": base["lines"],
        "images": len(re.findall(r"!\[[^\]]*\]\(", text))
        + len(re.findall(r"<img\b", text, re.I)),
        "links": len(re.findall(r"(?<!!)\[[^\]]+\]\(", text)),
        "code_blocks": text.count("```") // 2 + text.count("~~~") // 2,
    }
    _theme_markdown(doc, palette, reading)
    _highlight_markdown_code(doc, code_style)
    _label_markdown_images(doc, palette)
    # setTextWidth, not setPageSize: no page breaks, so nothing is pushed
    # down to avoid straddling a boundary and the tiles join seamlessly.
    doc.setTextWidth(page_w)
    total_h = max(int(doc.size().height() + 0.999), 1)
    count = min(-(-total_h // page_h), max_pages)
    info = {"count": count, "chapters": _markdown_headings(doc, page_h, count)}
    last_h = min(total_h - (count - 1) * page_h, page_h)
    for _n, png in _document_pages(doc, page_w, page_h, count, start,
                                   palette["bg"], scale, last_h=last_h,
                                   page_count=count,
                                   chunks={"QuickView:Stats": json.dumps(stats)}):
        yield info, png


def _highlight_markdown_code(doc, style_name: str):
    """Syntax-colour fenced code blocks with the configured Pygments style.

    Qt imports each line of a fence as its own block, tagged with the
    fence's language. Consecutive tagged lines are joined back into one
    snippet so the lexer sees multi-line constructs (strings, comments),
    and the colours are mapped back onto the blocks they came from. The
    block background is the style's own, so a dark style stays readable
    on a light page and the other way round.
    """
    from PySide6.QtGui import (
        QColor, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat,
    )

    try:
        from pygments import lex
        from pygments.lexers import get_lexer_by_name
        from pygments.styles import get_style_by_name
        from pygments.util import ClassNotFound
    except ImportError:
        return
    try:
        style = get_style_by_name(style_name)
    except ClassNotFound:
        return
    bg = QColor(style.background_color or "#202020")
    default = style.style_for_token(_pygments_text_token()).get("color")
    fg = QColor("#" + default) if default else (
        QColor("#f0f0f0") if bg.lightness() < 128 else QColor("#202020")
    )

    groups, run, lang = [], [], None
    block = doc.begin()
    while block.isValid():
        fmt = block.blockFormat()
        is_code = fmt.nonBreakableLines() or fmt.hasProperty(
            QTextFormat.Property.BlockCodeFence
        )
        this_lang = fmt.property(QTextFormat.Property.BlockCodeLanguage) or ""
        if is_code and run and this_lang == lang:
            run.append(block)
        else:
            if run:
                groups.append((lang, run))
            run, lang = ([block], this_lang) if is_code else ([], None)
        block = block.next()
    if run:
        groups.append((lang, run))

    colour_of = {}
    for lang, blocks in groups:
        starts = [b.position() for b in blocks]
        for b in blocks:
            # setCharFormat per fragment rather than a merge: a merge cannot
            # remove the inline-code background _theme_markdown put there.
            for fragment in _fragments(b):
                span = QTextCursor(doc)
                span.setPosition(fragment.position())
                span.setPosition(fragment.position() + fragment.length(),
                                 QTextCursor.MoveMode.KeepAnchor)
                plain = QTextCharFormat(fragment.charFormat())
                plain.clearBackground()
                plain.setForeground(fg)
                span.setCharFormat(plain)
            bf = QTextBlockFormat(b.blockFormat())
            bf.setBackground(bg)
            bf.setLeftMargin(0)
            bf.setRightMargin(0)
            # Space around each snippet only: two fences in a row would
            # otherwise read as one block in two languages.
            bf.setTopMargin(8 if b is blocks[0] else 0)
            bf.setBottomMargin(8 if b is blocks[-1] else 0)
            QTextCursor(b).setBlockFormat(bf)
        if not lang:
            continue
        try:
            lexer = get_lexer_by_name(lang, ensurenl=False, stripnl=False)
        except ClassNotFound:
            continue
        text = "\n".join(b.text() for b in blocks)
        pos = 0
        cursor = QTextCursor(doc)
        for ttype, value in lex(text, lexer):
            length = len(value)
            spec = colour_of.get(ttype)
            if spec is None:
                s = style.style_for_token(ttype)
                spec = colour_of[ttype] = (s.get("color"), s.get("bold"),
                                           s.get("italic"))
            colour, bold, italic = spec
            if (colour or bold or italic) and value.strip():
                # Map the snippet offset back to the document, one line
                # (block) at a time: a token may span several lines.
                offset = pos
                for part in value.split("\n"):
                    if part:
                        line_no = text.count("\n", 0, offset)
                        col = offset - (text.rfind("\n", 0, offset) + 1)
                        doc_pos = starts[line_no] + col
                        cursor.setPosition(doc_pos)
                        cursor.setPosition(doc_pos + len(part),
                                           QTextCursor.MoveMode.KeepAnchor)
                        cf = QTextCharFormat()
                        if colour:
                            cf.setForeground(QColor("#" + colour))
                        if bold:
                            cf.setFontWeight(700)
                        if italic:
                            cf.setFontItalic(True)
                        cursor.mergeCharFormat(cf)
                    offset += len(part) + 1
            pos += length


def _pygments_text_token():
    from pygments.token import Token
    return Token.Text


def _markdown_headings(doc, page_h: int, count: int) -> list:
    """The document's headings as sidebar entries, with page numbers.

    A Markdown file has no table of contents of its own — its headings are
    the table of contents, which is what every reader that shows one does
    with them. Levels come straight from the hashes, so ## sits under #.
    """
    layout = doc.documentLayout()
    out = []
    block = doc.begin()
    while block.isValid() and len(out) < EPUB_MAX_TOC:
        level = block.blockFormat().headingLevel()
        title = " ".join(block.text().split())
        if level and title:
            top = layout.blockBoundingRect(block).top()
            page = int(top // page_h)
            if 0 <= page < count:
                out.append({
                    "title": title[:OUTLINE_MAX_TITLE],
                    "level": min(level - 1, 5),  # "#" is the top level
                    "page": page,
                    # Where on the page, not just which page: a page is
                    # taller than the window, so a heading halfway down one
                    # must scroll halfway down it.
                    "y": int(top - page * page_h),
                })
        block = block.next()
    return out


def _strip_markdown_html(text: str) -> str:
    """Remove raw HTML tags, outside code, before Qt parses the document.

    Qt hands an HTML block to its own rich-text importer mid-parse, and an
    unbalanced one — a `<p align="center">` wrapping two `<img>` tags is the
    canonical README opening — swallows the rest of the file: this project's
    own README imported as 2,420 characters of the 22,222 it has, with every
    paragraph after the block silently gone. Dropping the tags costs the
    badges and centred images (which could not be loaded in here anyway,
    see _label_markdown_images) and keeps the document.

    Fenced blocks and inline code are left alone: a README that documents
    HTML should still show it.
    """
    import re

    tag = re.compile(r"<[^>\n]{0,300}>")
    out, fence = [], None
    for line in text.splitlines():
        stripped = line.lstrip()
        if fence is not None:
            out.append(line)
            if stripped.startswith(fence):
                fence = None
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[:3]
            out.append(line)
            continue
        # Odd-numbered segments are inside `backticks` and keep their text.
        parts = line.split("`")
        out.append("`".join(
            part if index % 2 else tag.sub("", part)
            for index, part in enumerate(parts)
        ))
    return "\n".join(out)


def _theme_markdown(doc, palette: dict, reading=None):
    """Recolour a parsed Markdown document to the page palette.

    setMarkdown builds the document directly rather than through the CSS
    engine, so a default style sheet does not reach it — the colours have to
    be merged onto the text afterwards. Without this the document renders in
    whatever the worker's Qt palette happens to be, which on a dark page is
    black text on a dark background.
    """
    from PySide6.QtGui import (
        QColor, QTextBlockFormat, QTextCharFormat, QTextCursor,
        QTextFrameFormat, QTextLength,
    )

    body = QTextCharFormat()
    body.setForeground(QColor(palette["fg"]))
    everything = QTextCursor(doc)
    everything.select(QTextCursor.SelectionType.Document)
    everything.mergeCharFormat(body)

    code_bg = _mix(palette["bg"], palette["muted"], 0.18)
    block = doc.begin()
    while block.isValid():
        fmt = block.blockFormat()
        whole = QTextCursor(block)
        whole.select(QTextCursor.SelectionType.BlockUnderCursor)
        if reading:
            fmt.setLineHeight(reading.get("reading_leading",150), QTextBlockFormat.ProportionalHeight.value)
            if not fmt.nonBreakableLines():
                fmt.setBottomMargin(reading.get("reading_gap",16))
            QTextCursor(block).setBlockFormat(fmt)
        if fmt.nonBreakableLines():
            # Fenced code is imported as unbreakable lines, which a page
            # cannot scroll sideways to show: a long line is simply cut off
            # at the margin. Wrapping it reads slightly wrong; losing half
            # of it reads as a bug.
            wrapped = QTextBlockFormat(fmt)
            wrapped.setNonBreakableLines(False)
            QTextCursor(block).setBlockFormat(wrapped)
        if fmt.headingLevel():
            heading = QTextCharFormat()
            heading.setForeground(QColor(palette["head"]))
            if reading and reading.get("reading_headings",100)!=100:
                factor = {1:2,2:1.5,3:1.25}.get(fmt.headingLevel(),1)
                heading.setFontPointSize(reading.get("reading_size",16)*0.75*factor*reading["reading_headings"]/100)
            whole.mergeCharFormat(heading)
        elif fmt.leftMargin() > 0 and block.textList() is None:
            # An indented block that is not a list item is a blockquote —
            # the importer marks it with a margin and nothing else.
            quote = QTextCharFormat()
            quote.setForeground(QColor(palette["muted"]))
            quote.setFontItalic(True)
            whole.mergeCharFormat(quote)
        for fragment in _fragments(block):
            char = fragment.charFormat()
            span = QTextCursor(doc)
            span.setPosition(fragment.position())
            span.setPosition(
                fragment.position() + fragment.length(),
                QTextCursor.MoveMode.KeepAnchor,
            )
            if char.isAnchor():
                # Links keep their underline but take the page's accent:
                # Qt's default blue is unreadable on half of these palettes.
                link = QTextCharFormat()
                link.setForeground(QColor(palette["head"]))
                link.setFontUnderline(True)
                span.mergeCharFormat(link)
            elif char.fontFixedPitch():
                code = QTextCharFormat()
                code.setBackground(code_bg)
                span.mergeCharFormat(code)
        block = block.next()

    # Markdown tables arrive with no width of their own and collapse to
    # whatever their content forces, which is unreadable at any page size.
    for frame in doc.rootFrame().childFrames():
        if not hasattr(frame, "columns"):
            continue  # not a table
        table = frame.format().toTableFormat()
        table.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
        table.setCellPadding(6)
        table.setCellSpacing(0)
        table.setBorder(1)
        table.setBorderBrush(QColor(palette["muted"]))
        table.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
        frame.setFormat(table)


def _label_markdown_images(doc, palette: dict):
    """Replace every image with a note naming it.

    A Markdown file's images sit next to it on disk, and the jail has no
    disk — the file arrives as a descriptor and nothing else. Qt would
    resolve those relative paths against the worker's working directory,
    which means an image loads only when the document happens to live
    inside this application's own folder: right for the project's README,
    wrong for every file a person actually previews. Naming the image is
    the honest version of that, and it is the same everywhere.

    Applied after the recolouring above, whose select-all would otherwise
    take the colour back off these labels.
    """
    from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor

    found = []
    block = doc.begin()
    while block.isValid():
        for fragment in _fragments(block):
            if fragment.charFormat().isImageFormat():
                name = fragment.charFormat().toImageFormat().name() or ""
                found.append((fragment.position(), fragment.length(), name))
        block = block.next()

    label = QTextCharFormat()
    label.setForeground(QColor(palette["muted"]))
    label.setFontItalic(True)
    # Back to front: every replacement moves the positions after it.
    for position, length, name in reversed(found):
        cursor = QTextCursor(doc)
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(
            "[image: %s]" % (name.rsplit("/", 1)[-1] or "unnamed"), label
        )


def _fragments(block) -> list:
    """The text fragments of one block, as a list (the iterator is a C++
    one and does not survive the formatting done to what it points at)."""
    out = []
    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        if fragment.isValid():
            out.append(fragment)
        it += 1
    return out


def _mix(base: str, other: str, ratio: float):
    """base blended ratio-of-the-way towards other."""
    from PySide6.QtGui import QColor

    first, second = QColor(base), QColor(other)
    return QColor(
        round(first.red() * (1 - ratio) + second.red() * ratio),
        round(first.green() * (1 - ratio) + second.green() * ratio),
        round(first.blue() * (1 - ratio) + second.blue() * ratio),
    )
