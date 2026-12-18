#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""Text statistics and markup escaping for document previews."""


def _escape(text: str) -> str:
    import html

    return html.escape(text or "")


def text_stats(raw: bytes, text: str) -> dict:
    """Encoding, line endings, indentation and widths of a text file."""
    from collections import Counter

    if raw.startswith(b"\xef\xbb\xbf"):
        encoding = "UTF-8 BOM"
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "UTF-16"
    else:
        try:
            raw.decode("utf-8")
            encoding = "ASCII" if raw.isascii() else "UTF-8"
        except UnicodeDecodeError as exc:
            # A cut at the size limit can split a character; only an error
            # before the last few bytes means the file is not UTF-8.
            encoding = "UTF-8" if exc.start >= len(raw) - 3 else "Not UTF-8"
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    cr = raw.count(b"\r") - crlf
    kinds = [name for name, n in (("CRLF", crlf), ("LF", lf), ("CR", cr)) if n]
    endings = kinds[0] if len(kinds) == 1 else ("Mixed" if kinds else "None")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    longest = max((len(line.expandtabs(4)) for line in lines), default=0)
    tabs = spaces = 0
    steps = Counter()
    previous = 0
    for line in lines:
        if not line.strip():
            continue
        lead = line[:len(line) - len(line.lstrip())]
        if lead.startswith("\t"):
            tabs += 1
        elif lead:
            spaces += 1
        width = len(lead.expandtabs(4))
        if width > previous and not lead.startswith("\t"):
            steps[width - previous] += 1
        previous = width
    if tabs > spaces:
        indent = "Tabs"
    elif steps:
        step = steps.most_common(1)[0][0]
        indent = f"{step} space" + ("" if step == 1 else "s")
    else:
        indent = "None"
    blank = sum(1 for line in lines if not line.strip())
    return {"encoding": encoding, "endings": endings, "lines": len(lines),
            "longest": longest, "indent": indent, "blank_lines": blank,
            "words": len(text.split())}
