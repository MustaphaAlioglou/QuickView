"""File-specific previews. Only the isolated worker calls decode()."""

import json
import math
import os
import re
from pathlib import Path

DISK_IMAGES = frozenset(
    (".iso", ".dmg", ".img", ".vhd", ".vhdx", ".vdi", ".vmdk", ".qcow2")
)
SQLITE = {".db", ".sqlite", ".sqlite3", ".db3"}
PALETTES = {".gpl", ".ggr", ".pal"}
FONTS = {".ttf", ".otf", ".ttc", ".otc", ".woff", ".woff2"}
PACKAGES = {
    ".deb": "Debian",
    ".rpm": "RPM",
    ".appimage": "AppImage",
    ".flatpak": "Flatpak",
    ".flatpakref": "Flatpak",
    ".flatpakrepo": "Flatpak",
}
MIB = 1024 * 1024


PROJECT_DIRS = {
    **dict.fromkeys(("node_modules", ".venv", "venv", "vendor", "Pods"), "Dependencies"),
    **dict.fromkeys(("target", "build", "dist", "out", ".build"), "Build Outputs"),
    **dict.fromkeys((".cache", ".pytest_cache", ".ruff_cache", "__pycache__", ".mypy_cache"), "Caches"),
    ".git": "Git",
}


def is_environment(name):
    name = name.lower()
    return name.startswith(".env.") or name.endswith(".env")


def _kind(name, mime):
    from qv.documents import readers

    ext = Path(name).suffix.lower()
    if is_environment(name):
        return "Environment"
    if name.lower() in ("cargo.lock", "package-lock.json", "yarn.lock", "go.sum"):
        return "Lockfile"
    if ext in (".mht", ".mhtml"):
        return "Web Archive"
    if ext == ".torrent":
        return "Torrent"
    if ext in (".po", ".pot"):
        return "Gettext"
    if ext == ".bib":
        return "BibTeX"
    if ext in readers.KINDS and not (ext == ".dot" and mime == "application/msword"):
        return readers.KINDS[ext]
    if ext in SQLITE or mime in ("application/vnd.sqlite3", "application/x-sqlite3"):
        return "SQLite"
    if re.fullmatch(r"(?:docker-)?compose(?:[.-][\w.-]+)?\.ya?ml", name.lower()):
        return "Compose"
    if ext == ".ipynb":
        return "Notebook"
    if ext in PALETTES:
        return "Gradient" if ext == ".ggr" else "Palette"
    if ext in FONTS:
        return "Font"
    if ext in (".crt", ".cer", ".der", ".pem"):
        return "Certificate"
    if ext in (".las", ".laz"):
        return "Point Cloud"
    if ext in (".obj", ".stl", ".3mf", ".glb", ".gltf", ".fbx"):
        return "3D Model"
    return PACKAGES.get(ext)


def detect(path, mime):
    return _kind(os.path.basename(path), mime) is not None


def _read(fd, limit):
    data = os.pread(fd, limit + 1, 0)
    if len(data) > limit:
        raise ValueError(f"Preview limit is {limit // MIB} MiB.")
    return data


def _sqlite(fd, table, page, page_size):
    import sqlite3
    import tempfile

    # SQLite resolves /proc/self/fd to a host path invisible inside the jail.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "snapshot.db"
        path.write_bytes(_read(fd, 64 * MIB))
        db = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            if hasattr(db, "setlimit"):
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MIB)
            tables = [
                name
                for (name,) in db.execute(
                    "SELECT name FROM pragma_table_list WHERE type='table' AND schema='main' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name LIMIT 200"
                )
            ]
            if not tables:
                raise ValueError("No readable data tables in this database.")
            current = table if table in tables else tables[0]
            quoted = current.replace('"', '""')
            result = db.execute(f'SELECT * FROM "{quoted}" LIMIT ? OFFSET ?', (page_size + 1, page * page_size))
            headers = [item[0][:100] for item in result.description[:40]]
            rows = []
            has_next = False
            for row in result:
                if len(rows) == page_size:
                    has_next = True
                    break
                rows.append(
                    [
                        "NULL"
                        if value is None
                        else f"{len(value)} bytes"
                        if isinstance(value, bytes)
                        else str(value)[:256]
                        for value in row[:40]
                    ]
                )
            return {
                "tables": tables,
                "page_size": page_size,
                "relationships": [list(r) for r in db.execute(
                    'SELECT t.name, f."from", f."table", f."to" '
                    'FROM sqlite_schema t JOIN pragma_foreign_key_list(t.name) f '
                    "WHERE t.type='table' LIMIT 100"
                )],
                "has_next": has_next,
                "table": current,
                "schema": (
                    [
                        [str(r[1]), str(r[2]) + (" · Primary Key" if r[5] else "")]
                        for r in db.execute(f'PRAGMA table_info("{quoted}")').fetchmany(
                            200
                        )
                    ]
                    + [
                        ["Index", str(r[1])]
                        for r in db.execute(f'PRAGMA index_list("{quoted}")').fetchmany(
                            100
                        )
                    ]
                    + [
                        [str(r[3]), f"→ {r[2]}.{r[4]}"]
                        for r in db.execute(
                            f'PRAGMA foreign_key_list("{quoted}")'
                        ).fetchmany(100)
                    ]
                ),
                "headers": headers,
                "rows": rows,
                "notice": f"Read-only snapshot · {page_size} rows per page, up to 40 columns and 256 characters per cell.",
            }
        finally:
            db.close()


def _compose(data):
    import yaml

    def port(value):
        return str(value)[:32] if isinstance(value, (str, int)) else ""

    def names(items):
        if isinstance(items, dict):
            items = list(items)
        if not isinstance(items, list):
            return ""
        return ", ".join(
            str(x)[:80]
            if isinstance(x, (str, int))
            else port(x.get("published")) + ":" + port(x.get("target"))
            for x in items[:8]
            if isinstance(x, (str, int, dict))
        )

    services = yaml.safe_load(data).get("services", {})
    rows = []
    for name, spec in list(services.items())[:300]:
        if isinstance(spec, dict) and isinstance(name, str):
            image = spec.get("image") or ("Local Build" if "build" in spec else "")
            rows.append(
                [
                    name[:120],
                    image[:180] if isinstance(image, str) else "",
                    names(spec.get("ports")),
                    names(spec.get("depends_on")),
                    names(spec.get("networks")),
                ]
            )
    if not rows:
        raise ValueError("No Compose services found.")
    return {
        "headers": ["Service", "Image", "Ports", "Depends On", "Networks"],
        "rows": rows,
    }


def _figure(raw):
    import base64
    import io

    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG","JPEG")) as image:
            if image.width * image.height > 8_000_000:
                return None
            image.thumbnail((960,720))
            pixels = image.convert("RGBA").tobytes()
            return [image.width,image.height,base64.b64encode(pixels).decode("ascii")]
    except (ValueError,OSError,Image.DecompressionBombError):
        return None


def _notebook(data):
    import base64

    def text(value):
        if isinstance(value, list):
            return "".join(piece for piece in value if isinstance(piece, str))
        return value if isinstance(value, str) else ""

    cells, figures, executions = [], [], []
    remaining = 3_000_000
    budget = 256 * 1024
    for cell in json.loads(data)["cells"]:
        if budget <= 0 or len(cells) >= 200:
            break
        kind = cell.get("cell_type")
        if kind not in ("markdown", "code", "raw"):
            continue
        source = text(cell.get("source"))[:budget]
        budget -= len(source)
        count = cell.get("execution_count")
        executions.append(count if type(count) is int and 0 <= count < 2**31 else None)
        output = []
        for item in cell.get("outputs", [])[:20]:
            media = item.get("data", {})
            encoded = text(media.get("image/png") or media.get("image/jpeg"))
            if encoded and remaining and len(figures) < 20:
                try:
                    image = _figure(base64.b64decode("".join(encoded.split()), validate=True))
                except ValueError:
                    image = None
                if image and image[0] * image[1] <= remaining:
                    figures.append([len(cells) + 1, *image])
                    remaining -= image[0] * image[1]
            saved = text(
                item.get("text")
                or item.get("data", {}).get("text/plain")
                or item.get("evalue")
            )[:budget]
            if saved:
                output.append(saved)
                budget -= len(saved)
        cells.append([kind, source, "\n".join(output)])
    return {
        "cells": cells,
        "figures": figures,
        "executions": executions,
        "notice": "Saved outputs only · Up to 200 cells, 256 KiB of text and 20 images (3 MP total).",
    }


def _palette(data, gradient):
    swatches, stops = [], []
    for line in data.decode("utf-8", "replace").splitlines():
        if len(swatches) >= 512:
            break
        parts = line.split()
        if gradient and len(parts) >= 13:
            try:
                segment = [float(value) for value in parts[:11]]
            except ValueError:
                continue
            if not all(0 <= v <= 1 for v in segment):
                continue
            for pos, i in ((segment[0], 3), (segment[2], 7)):
                colour = "#" + bytes(round(v * 255) for v in segment[i : i + 3]).hex()
                stops.append([pos, colour])
                swatches.append([colour, f"{pos:.0%}"])
        elif (
            not gradient
            and len(parts) >= 3
            and all(
                p.isascii() and p.isdigit() and len(p) <= 3 and int(p) < 256
                for p in parts[:3]
            )
        ):
            colour = "#" + bytes(map(int, parts[:3])).hex()
            swatches.append([colour, " ".join(parts[3:])[:80]])
    if not swatches:
        raise ValueError("No readable RGB swatches in this palette.")
    return {"swatches": swatches, "gradient": stops}


def decode(fd, job):
    from qv.documents import readers

    name = job["name"]
    kind = _kind(name, job.get("mime", ""))
    if kind in readers.KINDS.values():
        doc = readers.decode(fd, job)
    elif kind == "SQLite":
        doc = _sqlite(fd, job.get("table"), max(0, int(job.get("page", 0))), readers.page_size(job))
    elif kind in ("Web Archive", "BibTeX", "Torrent"):
        from qv.documents import data_files

        if kind == "Web Archive":
            doc = data_files.web_archive(_read(fd, 16 * MIB))
        elif kind == "BibTeX":
            doc = data_files.bibliography(_read(fd, 2 * MIB).decode("utf-8-sig", "replace"))
        else:
            doc = data_files.torrent(_read(fd, 8 * MIB))
    elif kind == "Gettext":
        from qv.documents.data_files import gettext_catalog

        doc = gettext_catalog(_read(fd, 2 * MIB).decode("utf-8-sig", "replace"))
    elif kind == "Environment":
        from qv.documents.data_files import environment

        doc = environment(_read(fd, MIB).decode("utf-8-sig", "replace"), job.get("reveal"))
    elif kind == "Lockfile":
        from qv.documents.data_files import lockfile

        doc = lockfile(name.lower(), _read(fd, 8 * MIB).decode("utf-8-sig", "replace"))
    elif kind == "Compose":
        doc = _compose(_read(fd, MIB))
    elif kind == "Notebook":
        doc = _notebook(_read(fd, 8 * MIB))
    elif kind in ("Gradient", "Palette"):
        doc = _palette(_read(fd, MIB), kind == "Gradient")
    elif kind == "Certificate":
        doc = _certificate(_read(fd, MIB))
    elif kind == "Font":
        doc = _font(_read(fd, 32 * MIB), job)
    elif kind == "Point Cloud":
        from qv.documents import point_cloud

        doc = point_cloud.decode(fd)
    elif kind == "3D Model":
        doc = _model(_read(fd, 32 * MIB), Path(name).suffix.lower())
    elif kind in PACKAGES.values():
        doc = _package(fd, Path(name).suffix.lower())
    else:
        raise ValueError("Unknown format.")
    return {"kind": kind, **doc}


def _certificate(data):
    from datetime import datetime, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives.hashes import SHA256

    cert = (
        x509.load_pem_x509_certificate(data)
        if b"-----BEGIN CERTIFICATE" in data
        else x509.load_der_x509_certificate(data)
    )
    if hasattr(cert, "not_valid_after_utc"):
        start, end = cert.not_valid_before_utc, cert.not_valid_after_utc
    else:
        start, end = [
            d.replace(tzinfo=timezone.utc)
            for d in (cert.not_valid_before, cert.not_valid_after)
        ]
    now = datetime.now(timezone.utc)
    status = "Expired" if end < now else "Not Yet Valid" if start > now else "Current"
    rows = [
        ["Subject", cert.subject.rfc4514_string()[:2048]],
        ["Issuer", cert.issuer.rfc4514_string()[:2048]],
        ["Starts", start.isoformat()],
        ["Expires", end.isoformat()],
        ["Serial Number", hex(cert.serial_number)],
        ["SHA-256", cert.fingerprint(SHA256()).hex(":")],
    ]
    return {
        "headers": ["Field", "Value"],
        "rows": rows,
        "stats": [["Dates", status]],
        "notice": "First certificate only. Dates are shown in UTC. Trust and revocation are unchecked.",
    }


def _debian(fd):
    import io
    import tarfile
    from email.parser import BytesHeaderParser

    if os.pread(fd, 8, 0) != b"!<arch>\n":
        raise ValueError("Invalid Debian package.")
    offset = 8
    for _ in range(10):
        header = os.pread(fd, 60, offset)
        if len(header) != 60 or header[-2:] != b"`\n":
            break
        size = int(header[48:58])
        if size <= 0:
            break
        if header.startswith(b"control.tar") and size <= 4 * MIB:
            blob = os.pread(fd, size, offset + 60)
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r|*") as package:
                for index, entry in enumerate(package):
                    if index >= 100 or entry.size > MIB:
                        break
                    if entry.name in ("control", "./control") and entry.isfile():
                        fields = BytesHeaderParser().parsebytes(
                            package.extractfile(entry).read()
                        )
                        return [
                            [k, str(fields[k])[:2048]]
                            for k in (
                                "Package",
                                "Version",
                                "Architecture",
                                "Maintainer",
                                "Description",
                                "Section",
                                "Depends",
                                "Homepage",
                            )
                            if k in fields
                        ]
            break
        offset += 60 + size + (size % 2)
    raise ValueError("No readable package control metadata.")


def _command(args, fd):
    import subprocess

    return subprocess.run(
        args,
        pass_fds=(fd,),
        timeout=8,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ).stdout.decode("utf-8", "replace")


def _package(fd, ext):
    src = f"/proc/self/fd/{fd}"
    if ext == ".deb":
        rows = _debian(fd)
    elif ext == ".rpm":
        fields = (
            "Name",
            "Version",
            "Release",
            "Arch",
            "Summary",
            "License",
            "Vendor",
            "Packager",
            "Group",
            "SourceRPM",
            "BuildHost",
            "OS",
            "URL",
            "Size",
        )
        fmt = "\x1f".join("%{" + key.upper() + "}" for key in fields)
        values = _command(
            ["/usr/bin/rpm", "-qp", "--nosignature", "--nodigest", "--qf", fmt, src], fd
        )
        rows = [[key, value[:2048]] for key, value in zip(fields, values.split("\x1f"))]
    elif ext == ".appimage":
        import subprocess

        header = os.pread(fd, 16 * MIB, 0)
        if header[8:11] != b"AI\x02" or b"hsqs" not in header:
            raise ValueError("No type 2 AppImage payload.")
        # The runtime can contain the same magic string as its appended filesystem.
        from collections import deque

        for match in deque(re.finditer(b"hsqs", header), maxlen=16):
            try:
                with subprocess.Popen(
                    ["/usr/bin/unsquashfs", "-o", str(match.start()), "-ls", src],
                    pass_fds=(fd,),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                ) as process:
                    try:
                        output = process.stdout.read(MIB)
                    finally:
                        process.kill()
                paths = [
                    line.removeprefix("squashfs-root/")[:512]
                    for line in output.decode("utf-8", "replace").splitlines()
                    if line.startswith("squashfs-root/")
                ]
                if paths:
                    return {
                        "headers": ["Contents"],
                        "rows": [[p] for p in paths[:1000]],
                        "notice": "Up to 1,000 paths from the embedded SquashFS. The app was not run.",
                    }
            except FileNotFoundError:
                raise ValueError("Install squashfs-tools to list AppImages.") from None
        raise ValueError("No readable SquashFS payload.")
    elif ext == ".flatpak":
        import gi

        gi.require_version("Flatpak", "1.0")
        from gi.repository import Flatpak, Gio

        bundle = Flatpak.BundleRef.new(Gio.File.new_for_path(src))
        rows = [
            ["Name", bundle.get_name()],
            ["Branch", bundle.get_branch()],
            ["Architecture", bundle.get_arch()],
            ["Commit", bundle.get_commit()],
            ["Installed Bytes", str(bundle.get_installed_size())],
        ]
    else:
        import configparser

        ini = configparser.ConfigParser(interpolation=None)
        ini.read_string(_read(fd, MIB).decode("utf-8-sig"))
        section = ini["Flatpak Ref" if ext == ".flatpakref" else "Flatpak Repo"]
        rows = [
            [k, section[k][:2048]]
            for k in (
                "Name",
                "Title",
                "Branch",
                "Url",
                "Description",
                "Homepage",
                "RuntimeRepo",
                "IsRuntime",
            )
            if k in section
        ]
    if not rows:
        raise ValueError("Missing package metadata.")
    return {
        "headers": ["Field", "Value"],
        "rows": rows,
        "notice": "Package metadata only. Signatures are unchecked.",
    }


def _import_model(data, ext):
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / ("input" + ext)
        source.write_bytes(data)
        subprocess.run(
            ["/usr/bin/assimp", "export", source, "scene.obj", "-fobj", "-ptv", "-tri"],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
            check=True,
        )
        materials = {}
        palette = root / "scene.mtl"
        if palette.exists():
            with palette.open("rb") as file:
                material = b""
                for line in _read(file.fileno(), 2 * MIB).splitlines():
                    if line.startswith(b"newmtl "):
                        material = line[7:].strip()
                    elif line.startswith(b"Kd "):
                        rgb = [
                            max(0, min(255, round(float(v) * 255)))
                            for v in line.split()[1:4]
                        ]
                        if len(rgb) == 3:
                            # Assimp may append a white fallback under the same name.
                            materials.setdefault(material, "#%02x%02x%02x" % tuple(rgb))
        with (root / "scene.obj").open("rb") as file:
            doc = _model(_read(file.fileno(), 32 * MIB), ".obj", materials)
        if ext in (".glb", ".gltf"):
            from qv.documents import mesh_materials
            import struct

            try:
                doc["textures"] = mesh_materials.inspect(data, ext)
            except (ValueError, KeyError, TypeError, RecursionError, AttributeError, struct.error):
                pass  # Optional thumbnails must never prevent a mesh preview.
        return doc


def _model(data, ext, materials=None):
    import struct

    if ext not in (".obj", ".stl"):
        return _import_model(data, ext)
    materials = materials or {}
    colours = []
    colour = None
    triangles = []
    vertices = []
    limit = 4000
    if (
        ext == ".stl"
        and len(data) >= 84
        and 84 + 50 * struct.unpack_from("<I", data, 80)[0] == len(data)
    ):
        for offset in range(84, min(len(data), 84 + 50 * limit), 50):
            triangles.append(
                [struct.unpack_from("<3f", data, offset + i) for i in (12, 24, 36)]
            )
    else:
        import io

        for raw in io.BytesIO(data):
            if len(raw) > 65536 or len(vertices) > 300000:
                raise ValueError("Model exceeds the preview limit.")
            row = raw.partition(b"#")[0].split()
            if not row:
                continue
            if row[0] == b"usemtl":
                material = raw[7:].strip()
                if len(materials) < 100:
                    materials.setdefault(material, None)
                colour = materials.get(material)
            elif row[0] in (b"v", b"vertex"):
                x, y, z = map(float, row[1:4])
                vertices.append((x, y, z))
                if ext == ".stl" and len(vertices) == 3:
                    triangles.append(vertices)
                    vertices = []
            elif row[0] == b"f" and ext == ".obj":
                indices = [int(item.split(b"/")[0]) for item in row[1:]]
                if 0 in indices:
                    raise ValueError("Invalid OBJ face index.")
                polygon = [vertices[n - 1 if n > 0 else n] for n in indices]
                for i in range(2, min(len(polygon), 2 + limit - len(triangles))):
                    triangles.append([polygon[0], polygon[i - 1], polygon[i]])
                    colours.append(colour)
            if len(triangles) >= limit:
                break
    if not triangles:
        raise ValueError("No faces to display.")
    points = [point for face in triangles for point in face]
    if any(not math.isfinite(v) or abs(v) > 1e100 for p in points for v in p):
        raise ValueError("Invalid vertex.")
    bounds = [(min(axis), max(axis)) for axis in zip(*points)]
    centre = [(low + high) / 2 for low, high in bounds]
    span = max(high - low for low, high in bounds) or 1
    return {
        "triangles": [
            [
                [round((v - c) * 2 / span, 6) for v, c in zip(point, centre)]
                for point in face
            ]
            for face in triangles
        ],
        "colours": colours,
        "materials": [[name[:160].decode("utf-8", "replace"), shade]
                      for name, shade in list(materials.items())[:100]],
        "stats": [
            ["Triangles", len(triangles)],
            ["Vertices", len(set(points))],
            ["Materials", len(materials or {})],
            ["Size", " × ".join(f"{hi-lo:.4g}" for lo,hi in bounds)],
        ],
        "notice": "First 4,000 triangles." if len(triangles) == limit else "",
    }


def _font(data, job):
    from qv.documents import readers

    import base64
    from hashlib import sha256

    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QRawFont

    key = QFontDatabase.addApplicationFontFromData(data)
    families = QFontDatabase.applicationFontFamilies(key)[:100] if key >= 0 else []
    if not families:
        raise ValueError("Unable to read this font.")
    family = job.get("family") if job.get("family") in families else families[0]
    axes = {}
    info = readers.font_info(data, axes)
    if os.access("/usr/bin/fc-query", os.X_OK):
        import subprocess
        import tempfile

        try:
            with tempfile.NamedTemporaryFile() as file:
                file.write(data)
                file.flush()
                langs = subprocess.check_output(
                    [
                        "/usr/bin/fc-query",
                        "--index",
                        "0",
                        "--format",
                        "%{lang}",
                        file.name,
                    ],
                    timeout=3,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
            if langs:
                info.append(["Languages", ", ".join(langs.split("|"))[:2000]])
        except (OSError, subprocess.SubprocessError):
            pass
    font = QFont(family)
    if axes and job.get("axes"):
        import io
        from fontTools.ttLib import TTFont
        from fontTools.varLib.instancer import instantiateVariableFont

        values = {
            tag: max(low, min(high, job["axes"].get(tag, default)))
            for tag, (low, default, high) in axes.items()
        }
        # Some Qt backends silently ignore variable axes. Give the rendered
        # instance its own family so a system copy cannot override it.
        with TTFont(io.BytesIO(data), fontNumber=0) as face:
            instantiateVariableFont(face, values, inplace=True)
            for record in face["name"].names:
                if record.nameID in (1, 4, 6, 16):
                    record.string = "QuickViewSpecimen".encode(record.getEncoding())
            face.flavor = None
            buf = io.BytesIO()
            face.save(buf)
        QFontDatabase.removeApplicationFont(key)
        key = QFontDatabase.addApplicationFontFromData(buf.getvalue())
        if key < 0:
            raise ValueError("Cannot render this font variation")
        font = QFont(QFontDatabase.applicationFontFamilies(key)[0])
    font.setStyleStrategy(QFont.NoFontMerging)
    sample = (
        job.get("sample", "")[:160] or "The quick brown fox jumps over the lazy dog"
    )
    image = QImage(1120, 900, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    try:
        painter.setPen(QColor(job.get("ink", "#dcdcdc")))
        if job.get("characters"):
            font.setPixelSize(38)
            painter.setFont(font)
            raw = QRawFont.fromFont(font)
            chars = [
                chr(n)
                for n in range(33, 65536)
                if not 0xD800 <= n < 0xE000
                and chr(n).isprintable()
                and raw.supportsCharacter(n)
            ]
            start = max(0, int(job.get("start", 0)))
            for i, char in enumerate(chars[start : start + 256]):
                painter.drawText(
                    QRect(i % 16 * 70, i // 16 * 56, 70, 56), Qt.AlignCenter, char
                )
        else:
            for y, size, line in [
                (20, 92, "Aa Bb Cc 123"),
                (148, 64, sample),
                (400, 40, sample),
                (
                    610,
                    32,
                    (
                        "ABCDEFGHIJKLMNOPQRSTUVWXYZ\nabcdefghijklmnopqrstuvwxyz\n0123456789  ! ? @ # $ % & *"
                    ),
                ),
            ]:
                font.setPixelSize(size)
                painter.setFont(font)
                painter.drawText(
                    QRect(25, y, 1070, {20: 128, 148: 230, 400: 196, 610: 260}[y]),
                    Qt.TextWrapAnywhere,
                    line,
                )
    finally:
        painter.end()
        QFontDatabase.removeApplicationFont(key)
    return {
        "font_info": info,
        "axes": axes,
        "family": family,
        "families": families,
        "digest": sha256(data).hexdigest(),
        "characters": len(chars) if job.get("characters") else 0,
        "stats": [["Families", len(families)]],
        "pixels": base64.b64encode(image.constBits()).decode("ascii"),
    }


def _repository(member=None):
    import subprocess

    def git(*args):
        cmd = [
            "/usr/bin/git",
            "--no-pager",
            "--literal-pathspecs",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            *args,
        ]
        with subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ) as proc:
            output = proc.stdout.read(MIB)
            if len(output) == MIB:
                proc.kill()
            elif proc.wait() and args[0] == "status":
                raise ValueError("Cannot read the working tree.")
        data = output.decode("utf-8", "replace")
        return data.rstrip("\0").split("\0") if "-z" in args else data.splitlines()

    if member:
        from qv.documents.reading import changes as line_changes
        diff = "\n".join(
            git("diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", member)
        )[:200000]
        return {
            "diff": diff,
            "marks": line_changes(diff),
            "blame": "\n".join(
                git("blame", "--no-textconv", "-L", "1,+500", "--", member)
            )[:100000],
            "history": "\n".join(git("log", "-40", "--oneline", "--", member))[:12000],
        }

    from collections import Counter
    import stat

    def read(name):
        try:
            with os.fdopen(
                os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
            ) as f:
                if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    return f.read(64000).decode("utf-8", "replace")
        except OSError:
            pass
        return ""

    status = git("status", "--porcelain", "-z", "--branch", "--ignore-submodules=all")
    branch = status[0].removeprefix("## ").split("...")[0]
    records = iter(status[1:])
    changes = []
    for line in records:
        changes.append([line[:2], line[3:]])
        if "R" in line[:2] or "C" in line[:2]:
            next(records, None)
        if len(changes) >= 500:
            break
    rows = changes.copy() or [["Status", "Clean"]]
    for commit in git("log", "-10", "--oneline"):
        key, _, subject = commit.partition(" ")
        rows.append([key[:12], subject[:512]])
    languages = {}
    names = dict(
        py="Python",
        js="JavaScript",
        ts="TypeScript",
        tsx="TypeScript",
        rs="Rust",
        go="Go",
        cpp="C++",
        c="C",
        java="Java",
        sh="Shell",
        rb="Ruby",
        kt="Kotlin",
        swift="Swift",
        css="CSS",
        html="HTML",
        cs="C#",
        php="PHP",
        lua="Lua",
        vue="Vue",
    )
    counts = Counter()
    tracked_storage = Counter()
    for filename in git("ls-files", "-z"):
        path = Path(filename)
        counts[names.get(path.suffix[1:].lower())] += 1
        for part in path.parts[:-1]:
            if part in PROJECT_DIRS:
                tracked_storage[PROJECT_DIRS[part]] += 1
                break
    counts.pop(None, None)
    languages.update(counts.most_common(20))
    deps = {}
    for name in (
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "Cargo.toml",
        "go.mod",
        "composer.json",
        "Gemfile",
        "build.gradle",
    ):
        content = read(name)
        if not content:
            continue
        try:
            if name.endswith(".json"):
                data = json.loads(content)
                content = "\n".join(
                    f"{k}  {v}"
                    for section in ("dependencies", "devDependencies", "require")
                    for k, v in data.get(section, {}).items()
                )
            elif name.endswith(".toml"):
                import tomllib

                data = tomllib.loads(content)
                content = "\n".join(
                    map(
                        str,
                        data.get("project", {}).get(
                            "dependencies", data.get("dependencies", {})
                        ),
                    )
                )
        except (ImportError, ValueError, AttributeError, TypeError, RecursionError):
            pass
        deps[name] = content[:8000]
    worktrees = []
    for field in git("worktree", "list", "--porcelain", "-z"):
        if field.startswith("worktree "):
            if len(worktrees) >= 100:
                break
            worktrees.append([field[9:], "Detached"])
        elif field.startswith("branch ") and worktrees:
            worktrees[-1][1] = field[7:].removeprefix("refs/heads/")
    return {
        "kind": "Repository",
        "worktrees": worktrees,
        "tracked_storage": tracked_storage,
        "stats": [
            ["Branch", branch[:64]],
            ["Commits", next(iter(git("rev-list", "--count", "HEAD")), "0")],
            ["Changes", len(changes)],
        ],
        "headers": ["Change / Commit", "Path / Message"],
        "rows": rows,
        "changes": changes,
        "languages": languages,
        "dependencies": deps,
        "readme": read("README.md") or read("readme.md") or read("README"),
        "graph": git("log", "--all", "--graph", "--decorate", "-60", "--oneline")[:120],
        "branches": git("branch", "--list")[:30],
        "tags": git("tag", "--sort=-creatordate")[:20],
        "totals": git("diff", "--shortstat", "--no-ext-diff", "--no-textconv", "HEAD"),
        "contributors": len(set(git("log", "--format=%an", "-2000"))),
        "notice": "Up to 500 changes and 60 commits. Submodules are excluded.",
    }


if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["--repository"]:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        print(json.dumps(_repository(*sys.argv[2:])))
