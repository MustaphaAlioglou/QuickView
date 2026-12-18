"""Read a single log page in the sandbox, without scanning from the start."""

import codecs
import os
import re

_LEVEL = re.compile(
    r"\b(error|fatal|exception|panic|crashed|critical|warn(?:ing)?|info|notice|debug|trace)\b",
    re.IGNORECASE,
)
_ERROR = {"error", "fatal", "exception", "panic", "crashed", "critical"}


def read_page(fd, limit, *, start=None, end=None, level="All"):
    # shortcut: retain ordinary text decoding until log pages support UTF-16 boundaries.
    if os.pread(fd, 2, 0) in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return None
    size = os.fstat(fd).st_size
    if start is None:
        end = size if end is None else min(size, max(0, end))
        start = max(0, end - limit)
        raw = os.pread(fd, end - start, start)
        if start and os.pread(fd, 1, start - 1) != b"\n":
            skip = raw.find(b"\n") + 1
            if not 0 < skip < len(raw):
                # One oversized line. Align the edge to a UTF-8 code point.
                skip = 0
                while skip < min(3, len(raw) - 1) and raw[skip] & 0xC0 == 0x80:
                    skip += 1
            start += skip
            raw = raw[skip:]
    else:
        start = min(size, max(0, start))
        raw = os.pread(fd, limit, start)
        if start + len(raw) < size:
            boundary = raw.rfind(b"\n") + 1
            if boundary:
                raw = raw[:boundary]
            else:
                _, used = codecs.utf_8_decode(raw, "replace", False)
                raw = raw[:used]
        end = start + len(raw)

    displayed, errors = [], []
    include = level == "All"
    lines = raw.decode("utf-8", "replace").splitlines(keepends=True)
    timeline = {}
    for index, line in enumerate(lines):
        match = _LEVEL.search(line[:200])
        if match:
            word = match[1].lower()
            group = (
                "Errors"
                if word in _ERROR
                else "Warnings"
                if word.startswith("warn")
                else "Info"
                if word in ("info", "notice")
                else "Debug"
            )
            include = level in ("All", group)
            if include:
                line_no = len(displayed) + 1
                bin_no = index * 32 // len(lines)
                bucket = timeline.setdefault(bin_no, [line_no, 0, 0, 0, 0])
                if group == "Errors" and not bucket[1]:
                    bucket[0] = line_no
                bucket[("Errors", "Warnings", "Info", "Debug").index(group) + 1] += 1
                if group == "Errors" and len(errors) < 10000:
                    errors.append(line_no)
        if include:
            displayed.append(line)
    return {
        "text": "".join(displayed),
        "start": start,
        "end": end,
        "size": size,
        "errors": errors,
        "timeline": list(timeline.values()),
        "level": level,
    }
