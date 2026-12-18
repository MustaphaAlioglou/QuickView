"""Bounded, offline reading views and developer reports."""

import html
import io
import json
import os
import re
import stat
import zipfile

KINDS = {
    ".textpack": "TextPack",
    ".textbundle": "TextBundle",
    ".rst": "reStructuredText",
    ".tex": "LaTeX",
    ".crash": "Crash Report",
    ".ips": "Crash Report",
    ".diff": "Patch",
    ".patch": "Patch",
}
LIMIT = 2 << 20


def _note(fd, ext):
    if ext == ".textpack":
        with os.fdopen(os.dup(fd), "rb") as stream, zipfile.ZipFile(stream) as archive:
            for name in archive.namelist():
                parts = name.split("/")
                if len(parts) <= 2 and parts[-1] in (
                    "text.md",
                    "text.markdown",
                    "text.txt",
                ):
                    with archive.open(name) as member:
                        return member.read(LIMIT + 1)
    if ext == ".textbundle":
        for name in ("text.md", "text.markdown", "text.txt"):
            try:
                source = os.open(
                    name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
                )
            except FileNotFoundError:
                continue
            with os.fdopen(source, "rb") as file:
                if stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                    return file.read(LIMIT + 1)
    raise ValueError("No note found")


def _render(text, ext):
    if ext == ".rst":
        from docutils.core import publish_parts

        return publish_parts(
            text,
            writer="html5",
            settings_overrides={
                "file_insertion_enabled": False,
                "raw_enabled": False,
                "doctitle_xform": False,
                "initial_header_level": 1,
                "embed_stylesheet": False,
                "warning_stream": io.StringIO(),
                "report_level": 5,
                "_disable_config": True,
            },
        )["fragment"]
    if ext == ".tex":
        from pylatexenc.latex2text import LatexNodes2Text

        # Convert text and math symbols without invoking TeX or resolving includes.
        plain = LatexNodes2Text().latex_to_text(text)
        lines = []
        for line in plain.splitlines():
            content = html.escape(line.strip())
            if content.startswith("§"):
                level = min(6, len(content) - len(content.lstrip("§")))
                lines.append(f"<h{level}>{content.lstrip('§ ')}</h{level}>")
            elif content:
                lines.append(f"<p>{content}</p>")
        return "".join(lines)
    import markdown

    return markdown.markdown(html.escape(text), extensions=["tables", "fenced_code"])


def _crash(text, ext):
    rows = []
    if ext == ".ips":
        decoder = json.JSONDecoder()
        report, end = decoder.raw_decode(text.lstrip())
        rest = text.lstrip()[end:].strip()
        if rest:
            report.update(json.loads(rest))
        for key in (
            "app_name",
            "procName",
            "osVersion",
            "exception",
            "termination",
            "faultingThread",
        ):
            if key in report:
                rows.append([key, str(report[key])[:500]])
        for index, thread in enumerate(report.get("threads", [])):
            if thread.get("triggered") or index == report.get("faultingThread"):
                rows.extend(
                    [str(i), str(frame.get("symbol") or frame)[:500]]
                    for i, frame in enumerate(thread.get("frames", [])[:200])
                )
                break
    else:
        crashed = False
        for line in text.splitlines():
            if re.match(r"Thread \d+ Crashed", line):
                crashed = True
            elif crashed and not line.strip():
                break
            elif crashed and line[:1].isdigit():
                rows.append(["Frame", line[:500]])
            elif line.startswith(
                (
                    "Process:",
                    "OS Version:",
                    "Exception ",
                    "Termination ",
                    "Crashed Thread:",
                )
            ):
                key, _, value = line.partition(":")
                rows.append([key[:100], value.strip()[:500]])
            if len(rows) >= 250:
                break
    if not rows:
        raise ValueError("No crash details")
    return {"headers": ["Field", "Value"], "rows": rows}


def changes(diff):
    marks = []
    try:
        _patch(diff, marks)
    except ValueError:
        pass
    return marks


def _patch(text, marks=None):
    rows = []
    old = new = None
    old_end = new_end = 0
    removed, added = [], []

    def flush():
        from itertools import zip_longest

        for left, right in zip_longest(removed, added, fillvalue=("", "")):
            if len(rows) >= 1000:
                break
            if marks is not None:
                if left[0] and right[0]:
                    marks.append([int(right[0]), "~"])
                elif right[0]:
                    marks.append([int(right[0]), "+"])
                elif not marks or marks[-1] != [new, "-"]:
                    marks.append([new, "-"])
            rows.append([*left, *right])
        removed.clear()
        added.clear()

    for line in text.splitlines():
        if len(rows) >= 1000:
            break
        if old is not None and old >= old_end and new >= new_end:
            flush()
            old = None
        if line.startswith("diff --git "):
            flush()
            old = None
        elif line.startswith("--- ") and old is None:
            rows.append(["", line[4:300], "", ""])
        elif line.startswith("+++ ") and old is None and rows:
            rows[-1][3] = line[4:300]
        elif match := re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line):
            flush()
            old, old_count, new, new_count = map(int, match.groups("1"))
            old_end, new_end = old + old_count, new + new_count
        elif old is not None:
            if line.startswith("-"):
                removed.append((str(old), line[1:1001]))
                old += 1
            elif line.startswith("+"):
                added.append((str(new), line[1:1001]))
                new += 1
            elif line.startswith(" "):
                flush()
                rows.append([str(old), line[1:1001], str(new), line[1:1001]])
                old += 1
                new += 1
    flush()
    if old is None and not rows:
        raise ValueError("No patch hunks")
    return {
        "headers": ["−", "Before", "+", "After"],
        "rows": rows[:1000],
        "notice": "Up to 1,000 lines, 1,000 characters per side.",
    }


def decode(fd, ext):
    data = (
        _note(fd, ext)
        if ext in (".textpack", ".textbundle")
        else os.pread(fd, LIMIT + 1, 0)
    )
    if len(data) > LIMIT:
        raise ValueError("Document exceeds 2 MiB")
    text = data.decode("utf-8-sig", errors="replace")
    kind = KINDS[ext]
    if kind == "Crash Report":
        doc = _crash(text, ext)
    elif kind == "Patch":
        doc = _patch(text)
    else:
        rendered = _render(text, ext)
        doc = {"html": re.sub(r"<img\b[^>]*>", "", rendered, flags=re.IGNORECASE)}
    doc["source"] = text[:240000]
    if len(text) > 240000:
        doc["source_title"] = "Source (Excerpt)"
    return doc
