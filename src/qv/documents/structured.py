"""Specialised JSON inputs and optional visualisations for the tree reader."""

import json
import math
from datetime import datetime
from urllib.parse import urlsplit


def load(text, ext):
    if ext in ("jsonl", "ndjson"):
        rows = []
        for number, line in enumerate(text.splitlines(), 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as error:
                    error.lineno = number
                    raise
        return rows
    if ext == "jsonc":
        from qv.desktop.code_themes import _json

        return _json(text.encode())
    if ext == "json5":
        import json5

        return json5.loads(text)
    return json.loads(text)


def waterfall(doc):
    entries = doc["log"]["entries"]
    rows = []
    for entry in entries[:1000]:
        try:
            request = entry["request"]
            url = urlsplit(request["url"])
            stamp = entry["startedDateTime"]
            # Python 3.10 needs an explicit UTC offset.
            if stamp.endswith("Z"):
                stamp = stamp[:-1] + "+00:00"
            start = datetime.fromisoformat(stamp).timestamp()
            duration = float(entry["time"])
            if not math.isfinite(duration) or duration < 0 or duration > 1e12:
                continue
            rows.append(
                [
                    round(start * 1000),
                    round(duration, 2),
                    str(request["method"])[:16],
                    str(entry["response"]["status"])[:8],
                    ((url.hostname or "") + url.path)[:300],
                ]
            )
        except (
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
        ):
            continue
    rows.sort()
    if rows:
        origin = rows[0][0]
        for row in rows:
            row[0] -= origin
    return rows


def enhance(doc, ext, result):
    # Invalid optional metadata must never take away the JSON tree.
    try:
        if ext == "har":
            result["waterfall"] = waterfall(doc)
        elif ext == "geojson":
            from qv.documents.routes import geojson

            result["map"] = geojson(doc)
    except (
        KeyError,
        IndexError,
        ValueError,
        TypeError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        pass
    return result
