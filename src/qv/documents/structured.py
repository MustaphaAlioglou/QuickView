"""Specialised JSON inputs and optional visualisations for the tree reader."""

import json
import math
from datetime import datetime
from urllib.parse import urlsplit


def _yaml(text):
    import yaml

    class Loader(yaml.SafeLoader):
        nodes = 0

        def compose_node(self, parent, index):
            self.nodes += 1
            if self.nodes > 50000 or self.check_event(yaml.AliasEvent):
                raise ValueError(
                    "YAML aliases and trees over 50,000 nodes are unsupported"
                )
            return super().compose_node(parent, index)

    try:
        docs = {}
        for i, value in enumerate(yaml.load_all(text, Loader=Loader), 1):
            if i > 200:
                raise ValueError("More than 200 YAML documents")
            docs[f"Document {i}"] = value
        return docs
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        raise json.JSONDecodeError(
            getattr(exc, "problem", None) or "Invalid YAML",
            text,
            mark.index if mark else 0,
        ) from exc


def _xml(text):
    from xml.parsers import expat

    parser = expat.ParserCreate()
    parser.buffer_text = True
    nodes = 0
    stack = [[]]

    def start(name, attrs):
        nonlocal nodes
        nodes += 1 + len(attrs)
        if len(stack) > 100 or nodes > 50000:
            raise ValueError("XML exceeds preview limits")
        children = []
        stack[-1].append(
            {name: {**{"@" + k: v for k, v in attrs.items()}, "content": children}}
        )
        stack.append(children)

    def reject(*_):
        raise ValueError("XML document types are disabled")

    parser.StartDoctypeDeclHandler = reject
    parser.StartElementHandler = start
    parser.EndElementHandler = lambda _: stack.pop()
    parser.CharacterDataHandler = lambda data: (
        stack[-1].append(data) if data.strip() else None
    )
    try:
        parser.Parse(text, True)
    except expat.ExpatError as exc:
        error = ValueError(expat.ErrorString(exc.code))
        error.lineno, error.colno = exc.lineno, exc.offset + 1
        raise error from exc
    return stack[0][0]


def load(text, ext):
    if ext in ("yml", "yaml"):
        return _yaml(text)
    if ext in ("xml", "csproj", "opml"):
        return _xml(text)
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
    totals = {}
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
            host = url.hostname or ""
            response = entry["response"]
            size = response.get("_transferSize", response.get("bodySize"))
            details = []
            if type(size) is int and 0 <= size < 2**63:
                totals[host] = totals.get(host, 0) + size
                details.append(f"{size:,} B")
            times = entry.get("timings")
            phases = []
            if isinstance(times, dict):
                for key, label in (
                    ("blocked", "Blocked"),
                    ("dns", "DNS"),
                    ("connect", "Connect"),
                    ("ssl", "TLS"),
                    ("send", "Send"),
                    ("wait", "Wait"),
                    ("receive", "Receive"),
                ):
                    ms = times.get(key)
                    if type(ms) in (float, int) and 0 <= ms <= 1e12:
                        # HAR includes TLS in connect. Only the non-TLS part is additive.
                        if key == "connect" and type(times.get("ssl")) in (int, float) and 0 <= times["ssl"] <= ms:
                            ms -= times["ssl"]
                        details.append(f"{label} {ms:g} ms")
                        if ms:
                            phases.append([label, ms])
            rows.append(
                [
                    round(start * 1000),
                    round(duration, 2),
                    str(request["method"])[:16],
                    str(entry["response"]["status"])[:8],
                    (host + url.path)[:300],
                    host,
                    details,
                    phases,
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
    rows.sort(key=lambda row: row[0])
    if rows:
        origin = rows[0][0]
        for row in rows:
            row[0] -= origin
            host, details, phases = row[5:]
            if host in totals:
                details.append(f"Host total {totals[host]:,} B")
            row[5:] = [" · ".join([f"Start +{row[0]:,} ms", *details]), phases]
    return rows


def translations(doc):
    from itertools import islice

    strings = list(islice(doc["strings"].items(), 1000))
    languages = sorted({k for _, v in strings for k in v.get("localizations", {})})[:39]
    complete = [0] * len(languages)
    rows = []
    for key, entry in strings:
        row = [key[:200]]
        for i, language in enumerate(languages):
            local = entry.get("localizations", {}).get(language)
            state = (
                "Missing"
                if local is None
                else local.get("stringUnit", {}).get("state", "Review")
            )
            if state == "translated":
                complete[i] += 1
            row.append(str(state)[:30].title())
        rows.append(row)
    return {
        "headers": [f"Key ({doc.get('sourceLanguage', '—')})"]
        + [f"{lang} · {n}/{len(rows)}" for lang, n in zip(languages, complete)],
        "rows": rows,
    }


def enhance(doc, ext, result, route_colours="elevation"):
    # Invalid optional metadata must never take away the JSON tree.
    try:
        if ext in ("yml", "yaml"):
            result.update(format="YAML", documents=len(doc))
        elif ext in ("xml", "csproj", "opml"):
            result["format"] = "XML"
        elif ext == "har":
            result["waterfall"] = waterfall(doc)
        elif ext == "xcstrings":
            result["translations"] = translations(doc)
        elif ext == "geojson":
            from qv.documents.routes import geojson

            result["map"] = geojson(doc, route_colours)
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
