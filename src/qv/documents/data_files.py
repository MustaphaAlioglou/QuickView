"""Read-only summaries for data files. Runs only in the preview worker."""

import json
import re
from urllib.parse import urlsplit


def environment(text, reveal):
    rows = []
    for line in text.splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?([a-zA-Z_][\w.]*)\s*=(.*)", line)
        if match:
            value = match[2][:2048] if len(rows) == reveal else "••••••••"
            rows.append([match[1][:120], value])
            if len(rows) == 1000:
                break
    return {
        "headers": ["Variable", "Value"],
        "rows": rows,
        "notice": "Up to 1,000 single-line assignments. Values stay masked until revealed.",
    }


def _source(value):
    if not value:
        return "Local"
    try:
        url = urlsplit(value)
        if url.hostname:
            return url.hostname[:120]
    except ValueError:
        pass
    return "Path or registry"


def lockfile(name, text):
    rows = []
    if name == "cargo.lock":
        try:
            import tomllib
        except ImportError:
            import tomli as tomllib
        for pkg in tomllib.loads(text).get("package", [])[:1000]:
            rows.append(
                [
                    pkg["name"][:160],
                    pkg["version"][:80],
                    _source(pkg.get("source")),
                    "—",
                ]
            )
    elif name == "package-lock.json":
        packages = json.loads(text)["packages"]
        root = packages.get("", {})
        for path, pkg in packages.items():
            if not path:
                continue
            dep = pkg.get("name") or path.rsplit("node_modules/", 1)[-1]
            direct = path == "node_modules/" + dep and any(
                dep in root.get(key, {})
                for key in (
                    "dependencies",
                    "devDependencies",
                    "optionalDependencies",
                    "peerDependencies",
                )
            )
            rows.append(
                [
                    dep[:160],
                    pkg.get("version", "—")[:80],
                    _source(pkg.get("resolved")),
                    "Direct" if direct else "—",
                ]
            )
            if len(rows) == 1000:
                break
    elif name == "go.sum":
        for line in text.splitlines()[:1000]:
            parts = line.split()
            if len(parts) == 3:
                rows.append([parts[0][:160], parts[1][:80], parts[2][:120], "—"])
    else:
        package = ""
        for line in text.splitlines():
            if line and not line[0].isspace() and line.endswith(":"):
                package = re.split(r"(?<=\w)@", line.strip('"'), maxsplit=1)[0][:160]
            elif package and (m := re.match(r'\s+version:?\s+"?([^"\s]+)', line)):
                if package != "__metadata:":
                    rows.append([package, m[1][:80], "—", "—"])
                package = ""
                if len(rows) == 1000:
                    break
    if not rows:
        raise ValueError("No readable packages")
    return {
        "headers": ["Package", "Version", "Source or Checksum", "Dependency"],
        "rows": rows,
        "source": text[:240000],
        "notice": "Up to 1,000 entries. Source can contain credentials.",
    }


def _v2_files(tree, path=()):
    if len(path) > 48:
        raise ValueError("Torrent path exceeds preview depth")
    for name, entry in tree.items():
        if name:
            yield from _v2_files(entry, (*path, name))
        elif path:
            yield {b"path": path, b"length": entry[b"length"]}
        else:
            raise ValueError("Invalid torrent root")


def torrent(data):
    import bencode2

    metadata = bencode2.bdecode(data)
    info = metadata[b"info"]
    name = info[b"name"].decode("utf-8", "replace")[:200]
    if b"file tree" in info:
        from itertools import islice

        files = list(islice(_v2_files(info[b"file tree"]), 1001))
        prefix = []
    else:
        files = info.get(b"files", [info])
        prefix = [name]
    rows = []
    for entry in files[:1000]:
        length = entry[b"length"]
        if type(length) is not int or not 0 <= length < 2**63:
            raise ValueError("Invalid file length")
        parts = [
            p.decode("utf-8", "replace")[:160] for p in entry.get(b"path", [])[:48]
        ]
        rows.append(["/".join([*prefix, *parts])[:1000], str(length)])
    hosts = set()
    for tier in [
        [metadata.get(b"announce", b"")],
        *metadata.get(b"announce-list", [])[:32],
    ]:
        for raw in tier[:20]:
            try:
                host = urlsplit(raw.decode("utf-8", "replace")).hostname
            except (AttributeError, ValueError):
                continue
            if host:
                hosts.add(host[:120])
    stats = [
        ["Files", "1,000+" if len(files) > 1000 else str(len(files))],
        ["Piece Bytes", str(info.get(b"piece length", "—"))[:30]],
        ["Trackers", str(len(hosts))],
    ]
    return {
        "headers": ["File", "Bytes"],
        "rows": rows,
        "stats": stats,
        "notice": "Metadata only · Up to 1,000 files · "
        + (", ".join(sorted(hosts)[:5]) or "No tracker hosts"),
    }


def bibliography(text):
    from html import escape

    import bibtexparser

    references = []
    rows = []
    for entry in bibtexparser.parse_string(text).entries[:500]:
        fields = {k.lower(): v.value[:400] for k, v in entry.fields_dict.items()}
        title = fields.get("title", "Untitled")
        author, year = fields.get("author", "—"), fields.get("year", "—")
        key = entry.key[:180]
        rows.append([key, title, author, year])
        references.append(
            f"<h3>{escape(title)}</h3><p>{escape(author)} · {escape(year)}</p>"
            f"<p><code>{escape(key)}</code></p><hr>"
        )
    if not rows:
        raise ValueError("No readable references")
    return {
        "html": "".join(references),
        "source": text[:240000],
        "headers": ["Key", "Title", "Author", "Year"],
        "rows": rows,
        "notice": "Up to 500 references. Select a row in Details to copy its citation key.",
    }


def web_archive(data):
    from email import policy
    from email.parser import BytesParser
    from html import escape
    from itertools import islice

    from qv.documents.mail_preview import _PlainHTML

    message = BytesParser(policy=policy.default).parsebytes(data)
    rows = []
    body = ""
    figures = []
    for part in islice(message.walk(), 256):
        if part.is_multipart():
            continue
        kind = part.get_content_type()
        payload = part.get_payload(decode=True) or b""
        rows.append([kind[:100], (part.get_filename() or "")[:200], str(len(payload))])
        if not body and kind in ("text/html", "text/plain"):
            try:
                body = payload[:240000].decode(
                    part.get_content_charset() or "utf-8", "replace"
                )
            except (LookupError, UnicodeError):
                body = payload[:240000].decode("utf-8", "replace")
            if kind == "text/html":
                parser = _PlainHTML()
                parser.feed(body)
                parser.close()
                body = "".join(parser.text).strip()
        if len(figures) < 4 and kind in ("image/jpeg", "image/png") and payload:
            from qv.documents.extra_readers import _figure

            image = _figure(payload)
            if image:
                figures.append(image)
    return {
        "headers": ["Content Type", "Name", "Bytes"],
        "rows": rows,
        "html": "<p>"
        + escape(body or "No readable text").replace("\n", "<br>")
        + "</p>",
        "source": data[:240000].decode("utf-8", "replace"),
        "images": figures,
        "notice": "Offline text and up to 4 embedded images. Scripts and external resources stay blocked.",
    }


def gettext_catalog(text):
    import polib

    # Always pass PO content, even for a one-line file that looks like a path.
    catalog = polib.pofile("#\n" + text, encoding="utf-8")
    language = catalog.metadata.get("Language", "")[:40] or "Status"
    match = re.search(
        r"nplurals\s*=\s*(\d{1,2})", catalog.metadata.get("Plural-Forms", "")
    )
    forms = int(match[1]) if match else 0
    rows = []
    for item in catalog:
        if item.obsolete or not item.msgid:
            continue
        values = (
            list(item.msgstr_plural.values()) if item.msgid_plural else [item.msgstr]
        )
        if "fuzzy" in item.flags:
            status = "Fuzzy"
        elif not any(values):
            status = "Missing"
        elif not all(values) or (
            item.msgid_plural and forms and set(item.msgstr_plural) != set(range(forms))
        ):
            status = "Incomplete"
        else:
            status = "Translated"
        rows.append(
            [
                item.msgid[:512],
                status,
                " · ".join(values)[:512],
                (item.msgctxt or "")[:128],
            ]
        )
        if len(rows) == 2000:
            break
    count = sum(r[1] == "Translated" for r in rows)
    return {
        "headers": ["Message", language, "Translation", "Context"],
        "rows": rows,
        "stats": [
            ["Translated", f"{count}/{len(rows)}"],
            ["Need Review", len(rows) - count],
        ],
        "notice": "First 2,000 active messages. Fuzzy and incomplete plurals need review.",
        "source": text[:240000],
    }
