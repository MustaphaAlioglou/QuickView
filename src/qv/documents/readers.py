"""Additional document and data readers, used in the sandbox only."""

import base64
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from qv.documents import reading, routes
from qv.images import design_formats
from qv.media import score_formats

BOOKS = {
    ".fb2": "FictionBook",
    ".mobi": "MOBI",
    ".azw": "Kindle",
    ".azw3": "Kindle",
    ".xps": "XPS",
    ".oxps": "OpenXPS",
    ".cbz": "Comic",
    ".cbr": "Comic",
    ".cbt": "Comic",
    ".cb7": "Comic",
    ".djvu": "DjVu",
    ".djv": "DjVu",
}
DIAGRAMS = {
    ".gv": "Graphviz",
    ".dot": "Graphviz",
    ".puml": "PlantUML",
    ".plantuml": "PlantUML",
}
KINDS = {
    **routes.KINDS,
    **reading.KINDS,
    **design_formats.KINDS,
    **score_formats.KINDS,
    **BOOKS,
    **DIAGRAMS,
    ".parquet": "Parquet",
    ".ps": "PostScript",
    ".eps": "EPS",
}


def _run(root, *args):
    subprocess.run(
        args,
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={
            "PATH": "/usr/bin",
            "HOME": str(root),
            "QT_QPA_PLATFORM": "offscreen",
            "PLANTUML_SECURITY_PROFILE": "SANDBOX",
        },
        timeout=9,
        check=True,
    )


def _diagram(source, kind, dest, doc):
    text = source.read_text(errors="replace")[:240000]
    doc["source"] = text
    if kind == "PlantUML":
        if os.access("/usr/bin/plantuml", os.X_OK):
            _run(source.parent, "/usr/bin/plantuml", "-tpng", source)
            return source.with_suffix(".png")
        links = []
        for a, b in re.findall(r"(?m)^\s*([\w.]+)\s*-+>\s*([\w.]+)", text)[:200]:
            links.append(f"{json.dumps(a)} -> {json.dumps(b)};")
        if not links:
            doc["notice"] = "Install PlantUML for a rendered diagram."
            return None
        source.write_text("digraph G {" + "".join(links) + "}")
        doc["notice"] = "Relationship preview. Install PlantUML for the full layout."
    _run(
        source.parent,
        "/usr/bin/dot",
        "-Tpng",
        "-Gsize=14,14",
        "-Gdpi=96",
        "-o",
        dest,
        source,
    )
    return dest


def _comic(fd, name, page, doc):
    from qv.rendering import renderers

    listing = renderers.list_archive(fd, name)
    names = [
        entry[0]
        for entry in listing["entries"]
        if Path(entry[0]).suffix.lower()
        in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
        and not entry[0].startswith("__MACOSX/")
    ]
    names.sort(
        key=lambda n: [
            int(v) if i % 2 else v
            for i, v in enumerate(re.split(r"(\d{1,12})", n.casefold()))
        ]
    )
    if not 0 <= page < len(names):
        raise ValueError("No readable page")
    doc["pages"] = len(names)
    doc["rows"].extend([["Pages", str(len(names))], ["File", names[page]]])
    if listing["truncated"]:
        doc["notice"] = "Page count uses only the listed archive entries."
    return io.BytesIO(renderers.read_archive_member(fd, names[page], limit=24 << 20))


def _book(source, dest, page, doc):
    if source.suffix in (".djvu", ".djv"):
        _run(
            source.parent,
            "/usr/bin/ddjvu",
            "-format=ppm",
            "-size=1400x1400",
            f"-page={page + 1}",
            source,
            dest,
        )
        return
    import pymupdf

    try:
        book = pymupdf.open(source)
    except (RuntimeError, ValueError):
        if not os.access("/usr/bin/ebook-convert", os.X_OK):
            raise
        converted = source.with_suffix(".epub")
        _run(source.parent, "/usr/bin/ebook-convert", source, converted)
        book = pymupdf.open(converted)
    with book:
        if book.is_reflowable:
            book.layout(width=520, height=740, fontsize=13)
        doc["pages"] = len(book)
        sheet = book[page]
        doc["rows"] += [
            [k.title(), str(v)[:200]] for k, v in (book.metadata or {}).items() if v
        ]
        doc["rows"].append(["Pages", str(len(book))])
        scale = 1500 / max(sheet.rect.width, sheet.rect.height, 1)
        sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).save(str(dest))
        doc["source"] = sheet.get_text()[:120000]
        doc["source_title"] = "Text"


def page_size(job):
    return min(250, max(25, int(job.get("page_size", 100))))


def _parquet(source, page, size):
    import duckdb

    with duckdb.connect(
        config={
            "threads": "1",
            "memory_limit": "160MB",
            "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false",
        }
    ) as db:
        db.execute("SET allowed_paths = ?", [[str(source)]])
        db.execute("SET enable_external_access = false")
        query = db.execute("SELECT * FROM read_parquet(?) LIMIT ? OFFSET ?", [str(source), size + 1, page * size])
        cols = query.description[:40]
        rows = [[str(value)[:256] for value in row[:40]] for row in query.fetchall()]
        return dict(
            headers=[c[0][:120] for c in cols],
            rows=rows[:size],
            page_size=size,
            has_next=len(rows) > size,
            schema=[[c[0], str(c[1])] for c in cols],
            notice=f"{size} rows per page, up to 40 columns and 256 characters per cell.",
        )


def decode(fd, job):
    from qv.workers.craft import _copy

    ext = Path(job["name"]).suffix.lower()
    if ext in reading.KINDS:
        return reading.decode(fd, ext)
    if ext in routes.KINDS:
        return routes.decode(fd, ext, job.get("layer",0), job.get("route_colours", "elevation"))
    for reader in (design_formats, score_formats):
        if ext in reader.KINDS:
            return reader.decode(fd, job["name"])
    kind = KINDS[ext]
    page = min(9999, max(0, int(job.get("page", 0))))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / ("document" + ext)
        if kind != "Comic":
            _copy(fd, source)
        if ext == ".parquet":
            return _parquet(source, max(0, int(job.get("page", 0))), page_size(job))
        dest = root / "preview.png"
        doc = dict(headers=["Property", "Value"], rows=[["Format", kind]])
        if ext in DIAGRAMS:
            dest = _diagram(source, kind, dest, doc)
        elif kind == "Comic":
            dest = _comic(fd, job["name"], page, doc)
        elif ext in BOOKS:
            _book(source, dest, page, doc)
        else:
            _run(
                root,
                "/usr/bin/gs",
                "-q",
                "-dSAFER",
                "-dBATCH",
                "-dNOPAUSE",
                "-dEPSCrop",
                "-sDEVICE=png16m",
                "-r115",
                "-dFirstPage=1",
                "-dLastPage=1",
                f"-sOutputFile={dest}",
                source,
            )
            doc["notice"] = "First page"
        if dest:
            from PIL import Image

            with Image.open(
                dest, formats=("PNG", "PPM", "JPEG", "WEBP", "GIF", "BMP")
            ) as image:
                if image.width * image.height > 24000000:
                    raise ValueError("Image too large")
                image.thumbnail((1500, 1500))
                if image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA")
                buf = io.BytesIO()
                image.save(buf, "PNG")
                doc["image_b64"] = base64.b64encode(buf.getvalue()).decode()
        return doc


def font_info(data, axes):
    try:
        from fontTools.ttLib import TTFont

        with TTFont(io.BytesIO(data), fontNumber=0, lazy=True) as font:
            if "fvar" in font:
                for axis in font["fvar"].axes[:32]:
                    axes[str(axis.axisTag)] = [
                        axis.minValue,
                        axis.defaultValue,
                        axis.maxValue,
                    ]
            cmap = font.getBestCmap() or {}
            pairs = (
                sum(
                    len(k.kernTable)
                    for k in font["kern"].kernTables
                    if hasattr(k, "kernTable")
                )
                if "kern" in font
                else 0
            )
            return [
                ["Glyphs", font["maxp"].numGlyphs],
                ["Characters", len(cmap)],
                ["Kerning Pairs", pairs or ("GPOS" if "GPOS" in font else "—")],
                ["Units Per Em", font["head"].unitsPerEm],
            ]
    except Exception:
        return []
