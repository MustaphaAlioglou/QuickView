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


def _kind(name, mime):
    import readers

    ext = Path(name).suffix.lower()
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
    if ext in (".obj", ".stl"):
        return "3D Model"
    return PACKAGES.get(ext)


def detect(path, mime):
    return _kind(os.path.basename(path), mime) is not None


def _read(fd, limit):
    data = os.pread(fd, limit + 1, 0)
    if len(data) > limit:
        raise ValueError(f"Preview limit is {limit // MIB} MiB.")
    return data


def _sqlite(fd, table):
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
            result = db.execute(f'SELECT * FROM "{quoted}" LIMIT 101')
            headers = [item[0][:100] for item in result.description[:40]]
            rows = []
            for row in result:
                if len(rows) == 100:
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
                "notice": "Read-only snapshot · Up to 200 tables, 100 rows, 40 columns and 256 characters per cell.",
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


def _notebook(data):
    def text(value):
        if isinstance(value, list):
            return "".join(piece for piece in value if isinstance(piece, str))
        return value if isinstance(value, str) else ""

    cells = []
    budget = 256 * 1024
    for cell in json.loads(data)["cells"]:
        if budget <= 0 or len(cells) >= 200:
            break
        kind = cell.get("cell_type")
        if kind not in ("markdown", "code", "raw"):
            continue
        source = text(cell.get("source"))[:budget]
        budget -= len(source)
        output = []
        for item in cell.get("outputs", [])[:20]:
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
        "notice": "Saved text output only · Up to 200 cells and 256 KiB of text.",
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
    import readers

    name = job["name"]
    kind = _kind(name, job.get("mime", ""))
    if kind in readers.KINDS.values():
        doc = readers.decode(fd, job)
    elif kind == "SQLite":
        doc = _sqlite(fd, job.get("table"))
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


def _model(data, ext):
    import struct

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
            if row[0] in (b"v", b"vertex"):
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
        "stats": [["Triangles", len(triangles)]],
        "notice": "First 4,000 triangles." if len(triangles) == limit else "",
    }


def _font(data, job):
    import readers

    import base64
    from hashlib import sha256

    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QRawFont

    key = QFontDatabase.addApplicationFontFromData(data)
    families = QFontDatabase.applicationFontFamilies(key)[:100] if key >= 0 else []
    if not families:
        raise ValueError("Unable to read this font.")
    family = job.get("family") if job.get("family") in families else families[0]
    font = QFont(family)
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
        "font_info": readers.font_info(data),
        "family": family,
        "families": families,
        "digest": sha256(data).hexdigest(),
        "characters": len(chars) if job.get("characters") else 0,
        "stats": [["Families", len(families)]],
        "pixels": base64.b64encode(image.constBits()).decode("ascii"),
    }


def _present(window, path, shell, doc, options):
    from extra_widgets import body

    def reload(**updates):
        show(window, path, **{**options, **updates})

    shell.bar.set_stats([("Format", doc["kind"]), *doc.get("stats", [])])
    shell.inspector.clear()
    shell.inspector.section("Details")
    for key, value in doc.get("font_info", []):
        shell.inspector.kv(key, value)
    if doc["kind"] == "Repository" and "changes" in doc:
        shell.inspector.kv("Contributors", str(doc["contributors"]))
        shell.inspector.kv("Branches", str(len(doc["branches"])))
    elif "rows" in doc:
        shell.inspector.kv("Rows", str(len(doc["rows"])))
    elif "cells" in doc:
        shell.inspector.kv("Cells", str(len(doc["cells"])))
    elif "swatches" in doc:
        shell.inspector.kv("Colours", str(len(doc["swatches"])))
    else:
        shell.inspector.kv("Format", doc["kind"])
    from quickview import SETTINGS

    if (
        doc.get("kind") == "Repository"
        and "changes" in doc
        and SETTINGS["project_preview"] == SETTINGS["enhanced_previews"] == "on"
    ):
        from project_view import overview

        shell.set_body(overview(window, shell, doc))
    else:
        if any(key in doc for key in ("image_b64", "schema", "source")):
            from extra_widgets import document_view

            shell.set_body(document_view(window, shell, doc, options, reload))
        else:
            shell.set_body(body(window, shell, doc, options, reload))
    shell.extra_doc = {k: doc[k] for k in ("kind", "family", "digest") if k in doc}
    shell.extra_options = options
    window._path_actions(shell.inspector, path)
    if doc.get("notice"):
        shell.banner.show_message(doc["notice"])


def show(window, path, **options):
    import quickview as q

    window.clear_content()
    shell = window._make_shell(window._file_icon(path))
    mime = window.mime_db.mimeTypeForFile(path).name()
    job = dict(
        op="extra",
        name=os.path.basename(path),
        mime=mime,
        ink=window.theme["text"],
        **options,
    )
    kind = _kind(job["name"], mime)
    shell.bar.set_stats([("Format", kind)])
    shell.status.set_parts(["Loading…"])

    def frame(data):
        if window._shell is not shell or len(data) > 24 * MIB:
            return
        try:
            doc = json.loads(data)
            if not isinstance(doc, dict) or doc.get("kind") != kind:
                return
            if not all(
                isinstance(doc.get(k, []), list) and len(doc.get(k, [])) <= limit
                for k, limit in (
                    ("rows", 1000),
                    ("headers", 40),
                    ("schema", 1000),
                    ("stats", 40),
                )
            ):
                return
            if not isinstance(doc.get("source", ""), str) or not isinstance(
                doc.get("pages", 0), int
            ):
                return
            if len(doc.get("triangles", [])) > 4000 or len(doc.get("cells", [])) > 200:
                return
            shell.status.set_parts([])
            _present(window, path, shell, doc, options)
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            RecursionError,
            OverflowError,
        ):
            return  # A malformed frame follows the ordinary failure path in done().

    def done(ok, error):
        if window._shell is not shell:
            return
        window._render_job = None
        if not hasattr(shell, "extra_doc"):
            if kind == "Comic":
                window.clear_content()
                window.current_kind = "archive"
                window.show_archive(path, mime)
            elif kind in ("Notebook", "Compose", "Graphviz", "PlantUML"):
                window.clear_content()
                window.show_text(
                    path, warning=("Could not read this document.", "Showing source")
                )
            else:
                shell.status.set_parts([])
                message = f"Could not preview this {kind} file."
                if kind == "DjVu" and not os.access("/usr/bin/ddjvu", os.X_OK):
                    message = "Install DjVuLibre for DjVu previews."
                shell.banner.show_message(message, "warn")
                window._path_actions(shell.inspector, path)

    window._render_job = q.SandboxJob(window.pool, path, job, frame, done, window)


def install_font(path, digest, directory):
    from hashlib import sha256

    path = Path(path)
    with path.open("rb") as src:
        data = _read(src.fileno(), 32 * MIB)
    if sha256(data).hexdigest() != digest or path.suffix.lower() not in FONTS:
        raise ValueError("The file changed. Reopen the preview first.")
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / path.name).open("xb") as out:
        out.write(data)


def _confirm_install(window, path, digest):
    from PySide6.QtCore import QStandardPaths
    from PySide6.QtWidgets import QMessageBox

    directory = (
        Path(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation))
        / "fonts"
    )
    if (
        QMessageBox.question(
            window, "Install Font", "Install this font for your account?"
        )
        != QMessageBox.Yes
    ):
        return
    try:
        install_font(path, digest, directory)
    except FileExistsError:
        window._flash_title("A font with this filename already exists")
    except (OSError, ValueError):
        window._flash_title("Could not install the font")
    else:
        window._flash_title("Font installed")


def actions(window, path):
    shell = window._shell
    doc = getattr(shell, "extra_doc", {})
    kind = doc.get("kind")
    if kind == "Repository":
        return [("Show Folder", lambda: window.show_file(path))]
    if window.current_kind == "folder" and _repository_root(path):
        return [("Repository", lambda: _show_repository(window, path))]
    if kind == "Font":

        def characters():
            show(
                window, path, **{**shell.extra_options, "characters": True, "start": 0}
            )

        buttons = [
            ("Copy Name", lambda: window._copy_text(doc["family"], "Name copied")),
            ("View Characters", characters),
        ]
        if path not in window._member_of:
            buttons.append(
                ("Install Font", lambda: _confirm_install(window, path, doc["digest"]))
            )
        return buttons
    if kind in ("Palette", "Gradient"):

        def copy():
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QListWidget

            item = shell.body().findChild(QListWidget).currentItem()
            if item:
                window._copy_text(item.data(Qt.UserRole), "Colour copied")

        return [("Copy Colour", copy)]
    return []


def _repository_root(path):
    git = Path(path) / ".git"
    config = git / "config"
    return (
        git.is_dir()
        and not git.is_symlink()
        and config.is_file()
        and not config.is_symlink()
    )


def repository_command(path, member=None):
    import quickview as q

    bwrap = q.find_bwrap()
    if member is not None and (
        not member or Path(member).is_absolute() or ".." in Path(member).parts
    ):
        raise ValueError("Invalid repository path.")
    if not bwrap or not _repository_root(path):
        raise ValueError("Repository preview unavailable.")
    # Git can invoke programs from local config. Replace it with empty stdin
    # in the jail and expose only a read-only view of this repository.
    return q.sandbox_flags(bwrap) + [
        "--ro-bind",
        os.path.abspath(path),
        "/work",
        "--ro-bind-data",
        "0",
        "/work/.git/config",
        "--chdir",
        "/work",
        "--setenv",
        "GIT_CONFIG_NOSYSTEM",
        "1",
        "--setenv",
        "GIT_OPTIONAL_LOCKS",
        "0",
        "--",
        "/usr/bin/python3",
        "-I",
        os.path.abspath(__file__),
        "--repository",
        *([member] if member else []),
    ]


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
        return {
            "diff": "\n".join(
                git("diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", member)
            )[:200000],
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
    counts = Counter(
        names.get(Path(p).suffix[1:].lower()) for p in git("ls-files", "-z")
    )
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
    return {
        "kind": "Repository",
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


def _show_repository(window, path):
    from PySide6.QtCore import QProcess, QTimer

    try:
        command = repository_command(path)
    except ValueError as error:
        window._flash_title(str(error))
        return
    window.clear_content()
    shell = window._make_shell(window._file_icon(path, is_dir=True))
    shell.status.set_parts(["Reading repository…"])
    process = QProcess(shell)
    process.setStandardInputFile(QProcess.nullDevice())

    def finished(*_):
        from shiboken6 import isValid

        if (
            not isValid(process)
            or window._shell is not shell
            or hasattr(shell, "extra_doc")
        ):
            return
        shell.status.set_parts([])
        try:
            doc = json.loads(bytes(process.readAllStandardOutput()))
        except ValueError:
            doc = {
                "kind": "Repository",
                "headers": ["Changes"],
                "rows": [],
                "notice": "Could not read this repository.",
            }
        _present(window, path, shell, doc, {})

    process.finished.connect(finished)
    process.errorOccurred.connect(finished)
    process.start(command[0], command[1:])
    QTimer.singleShot(8000, process, process.kill)


if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["--repository"]:
        print(json.dumps(_repository(*sys.argv[2:])))
