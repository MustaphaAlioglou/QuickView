"""Read-only project overviews. Run in the isolated decoder with just the selected fd."""

import base64
import gzip
import html
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import xml.etree.ElementTree as ET
import zipfile
import zlib
from urllib.parse import unquote

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from qv.rendering.renderers import _encode

PACKAGES = {".sketch": "Sketch", ".procreate": "Procreate", ".dwf": "DWF", ".dwfx": "DWFx"}
KINDS = {
    **PACKAGES,
    ".blend": "Blender",
    ".blend1": "Blender",
    ".fcstd": "FreeCAD",
    ".xcf": "GIMP",
    ".kicad_pcb": "KiCad PCB",
    ".kicad_sch": "KiCad Schematic",
    ".drawio": "draw.io",
    ".dio": "draw.io",
    ".kdenlive": "Kdenlive",
}
LIMIT = 8 * 1024 * 1024
MAX_ROWS = 1000


def _document(headers, rows, stats, *, image=None, source="", notice=""):
    doc = {
        "headers": headers,
        "rows": [[str(cell)[:320] for cell in row] for row in rows[:MAX_ROWS]],
        "stats": [[key, str(value)] for key, value in stats],
    }
    notes = [notice] if notice else []
    if len(rows) > MAX_ROWS:
        notes.append(f"Showing the first {MAX_ROWS} rows.")
    if source:
        doc["source"] = source[: 256 * 1024]
        if len(source) > len(doc["source"]):
            notes.append("Source shortened to 256K characters.")
    if image is not None and not image.isNull():
        if max(image.width(), image.height()) > 1100:
            image = image.scaled(1100, 1100, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        doc["image_b64"] = base64.b64encode(_encode(image)).decode("ascii")
    doc["notice"] = " ".join(notes)
    return doc


def _xml(data):
    if len(data) > LIMIT:
        raise ValueError("Project XML exceeds the 8 MiB preview limit.")
    text = data.decode("utf-8-sig")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.I):
        raise ValueError("XML declarations with entities are unsupported.")
    try:
        return ET.fromstring(text), text
    except ET.ParseError as error:
        raise ValueError("Invalid project XML.") from error


def _freecad(fd):
    image = None
    with os.fdopen(os.dup(fd), "rb") as stream, zipfile.ZipFile(stream) as archive:
        with archive.open("Document.xml") as member:
            root, source = _xml(member.read(LIMIT + 1))
        thumb = "thumbnails/Thumbnail.png"
        if thumb in archive.namelist():
            with archive.open(thumb) as member:
                data = member.read(LIMIT + 1)
            if len(data) <= LIMIT:
                image = QImage.fromData(data, "PNG")
    rows = [[obj.get("name", ""), obj.get("type", "")] for obj in root.findall("./Objects/Object")]
    return _document(
        ["Object", "Type"],
        rows,
        [("Objects", len(rows))],
        image=image,
        source=source,
        notice="Source shows Document.xml.",
    )


def _blender(fd):
    magic = os.pread(fd, 4, 0)
    compression = "None"
    if magic.startswith(b"\x1f\x8b") or magic == b"\x28\xb5\x2f\xfd":
        if magic[0] == 0x1F:
            reader, compression = gzip.open, "gzip"
        else:
            try:
                from compression.zstd import ZstdFile
            except ImportError:
                raise ValueError("Zstandard projects require Python 3.14 or newer.") from None
            reader, compression = ZstdFile, "Zstandard"
        with os.fdopen(os.dup(fd), "rb") as stream:
            stream.seek(0)
            with reader(stream, "rb") as body:
                data = body.read(LIMIT)
    else:
        data = os.pread(fd, LIMIT, 0)
    header = re.match(rb"BLENDER(?:([-_])|17-01)([vV])(\d{3,4})", data)
    if not header:
        raise ValueError("Invalid Blender project header.")
    pointer, order, version = header.groups()
    version = int(version)
    endian = "<" if order == b"v" else ">"
    # Blender 5 extended BHead to 32 bytes and moved length behind the address.
    size = 32 if not pointer else 24 if pointer == b"-" else 20
    length = struct.Struct(endian + ("I" if pointer else "Q"))
    pos = header.end()
    labels = {
        b"OB": "Objects",
        b"ME": "Meshes",
        b"CA": "Cameras",
        b"MA": "Materials",
        b"SC": "Scenes",
        b"LA": "Lights",
        b"IM": "Images",
        b"TX": "Text Blocks",
    }
    counts = {}
    image = None
    for _ in range(50000):
        if pos + size > len(data):
            break
        code = data[pos : pos + 4].strip(b"\0")
        n = length.unpack_from(data, pos + (4 if pointer else 16))[0]
        pos += size
        if code == b"ENDB":
            break
        if code == b"TEST" and n >= 8 and pos + n <= len(data):
            w, h = struct.unpack_from(endian + "ii", data, pos)
            if 0 < w <= 4096 and 0 < h <= 4096 and 8 + w * h * 4 <= n:
                pixels = data[pos + 8 : pos + 8 + w * h * 4]
                raw = QImage(pixels, w, h, QImage.Format_RGBA8888)
                image = raw.flipped(Qt.Vertical) if hasattr(raw, "flipped") else raw.mirrored(False, True)
        if code in labels:
            key = labels[code]
            counts[key] = counts.get(key, 0) + 1
        pos += n
    stats = [("Version", f"{version // 100}.{version % 100:02d}"), ("Compression", compression)]
    return _document(
        ["Property", "Value"],
        stats + list(counts.items()),
        stats,
        image=image,
        notice="Block counts cover the first 8 MiB." if pos >= LIMIT or len(data) == LIMIT else "",
    )


def _xcf(fd):
    data = os.pread(fd, LIMIT, 0)
    if not re.match(rb"gimp xcf (file|v\d{3})\0", data) or len(data) < 34:
        raise ValueError("Invalid GIMP image.")
    version = int(data[10:13]) if data[9] == ord("v") else 0
    width, height, mode = struct.unpack_from(">III", data, 14)
    pos = 30 if version >= 4 else 26
    while pos + 8 <= len(data):
        kind, length = struct.unpack_from(">II", data, pos)
        pos += 8 + length
        if not kind:
            break
    # Pixel tiles can separate layer headers by many MiB. Read just the name and size.
    pointer = struct.Struct(">Q" if version >= 11 else ">I")
    rows = []
    for _ in range(MAX_ROWS + 1):
        if pos + pointer.size > len(data):
            break
        offset = pointer.unpack_from(data, pos)[0]
        pos += pointer.size
        if not offset or offset > os.fstat(fd).st_size:
            break
        layer = os.pread(fd, 336, offset)
        if len(layer) < 16:
            break
        w, h, _, n = struct.unpack_from(">IIII", layer)
        rows.append([layer[16 : 16 + n].rstrip(b"\0").decode("utf8", "replace"), w, h])
    image = None
    if 0 < width * height <= 64000000:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            proc = subprocess.run(
                [
                    "/usr/bin/magick",
                    "-limit",
                    "memory",
                    "192MiB",
                    "-limit",
                    "disk",
                    "0",
                    "xcf:-",
                    "-background",
                    "none",
                    "-flatten",
                    "-thumbnail",
                    "1024x1024>",
                    "-strip",
                    "png:-",
                ],
                stdin=fd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if proc.returncode == 0:
                image = QImage.fromData(proc.stdout, "PNG")
        except (OSError, subprocess.TimeoutExpired):
            pass
    stats = [
        ("Dimensions", f"{width} × {height}"),
        ("Mode", {0: "RGB", 1: "Grayscale", 2: "Indexed"}.get(mode, "Unknown")),
    ]
    return _document(
        ["Layer", "Width", "Height"],
        rows,
        stats,
        image=image,
        notice="Layer overview only. No composite available."
        if not image or image.isNull()
        else "Approximate layer composite.",
    )


def _number(value):
    n = float(value or 0)
    if not math.isfinite(n) or abs(n) > 1e9:
        raise ValueError("Invalid coordinate.")
    return n


def _overview(boxes, lines):
    """Scale a placement diagram, schematic or timeline together to fit one canvas."""
    if not boxes and not lines:
        return None
    points = [p for a, b, _ in lines for p in (a, b)]
    for x, y, w, h, _, _ in boxes:
        points.extend(((x, y), (x + w, y + h)))
    xs, ys = zip(*points)
    left, top = min(xs), min(ys)
    w, h = max(xs) - left, max(ys) - top
    scale = min(1024 / max(1, w), 650 / max(1, h))
    ox, oy = (1100 - w * scale) / 2, (720 - h * scale) / 2

    def point(x, y):
        return QPointF(ox + (x - left) * scale, oy + (y - top) * scale)

    image = QImage(1100, 720, QImage.Format_RGB32)
    image.fill(QColor("#191d24"))
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        for a, b, color in lines:
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(point(*a), point(*b))
        font = painter.font()
        for x, y, bw, bh, label, color in boxes:
            p = point(x, y)
            rect = QRectF(p.x(), p.y(), max(3, bw * scale), max(3, bh * scale))
            painter.setPen(QPen(QColor(color).lighter(145), 1.5))
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(rect, 3, 3)
            if label and rect.width() >= 18 and rect.height() >= 16:
                # The fit view scales this canvas down to about a third of its native size.
                font.setPixelSize(max(12, min(38, int(rect.height() * 0.60), int(rect.width() / 2.5))))
                painter.setFont(font)
                painter.setPen(QColor("#f6f7fa"))
                text = painter.fontMetrics().elidedText(label[:96], Qt.ElideRight, int(rect.width() - 6))
                painter.drawText(rect, Qt.AlignCenter, text)
    finally:
        painter.end()
    return image


def _drawio(root, source):
    diagrams = root.findall("./diagram")
    page = diagrams[0] if diagrams else root
    model = page if page.tag == "mxGraphModel" else page.find("mxGraphModel")
    if model is None and page.tag == "diagram" and page.text:
        payload = page.text.strip()
        if payload.startswith("<"):
            data = payload.encode()
        else:
            stream = zlib.decompressobj(-15)
            data = stream.decompress(base64.b64decode(payload), LIMIT + 1)
            if not stream.eof or len(data) > LIMIT:
                raise ValueError("Invalid or oversized diagram.")
            data = unquote(data.decode()).encode()
        model, _ = _xml(data)
    if model is None or model.tag != "mxGraphModel":
        raise ValueError("Invalid draw.io diagram.")
    rows, links, boxes, centers = [], [], [], {}
    for cell in model.iter("mxCell"):
        if cell.get("edge") == "1":
            if len(links) < 5000:
                links.append((cell.get("source"), cell.get("target")))
            continue
        geo = cell.find("mxGeometry")
        if geo is None or cell.get("vertex") != "1":
            continue
        x, y, w, h = [_number(geo.get(k)) for k in ("x", "y", "width", "height")]
        label = html.unescape(re.sub(r"<[^>]*>", " ", cell.get("value", "")[:512])).strip()
        rows.append([label or cell.get("id", ""), f"{x:g}, {y:g}", f"{w:g} × {h:g}"])
        if len(boxes) < MAX_ROWS:
            centers[cell.get("id", "")] = (x + w / 2, y + h / 2)
            boxes.append((x, y, w, h, label, "#365478"))
    lines = [(centers[a], centers[b], "#91bcec") for a, b in links if a in centers and b in centers]
    return _document(
        ["Shape", "Position", "Size"],
        rows,
        [("Pages", len(diagrams) or 1), ("Shapes", len(rows))],
        image=_overview(boxes, lines),
        source=source,
        notice="First page layout. Shapes and connections are simplified.",
    )


def _sexpr(text):
    """Parse only bounded KiCad lists and atoms. Never evaluate expressions."""
    stack = [[]]
    for i, match in enumerate(re.finditer(r'"(?:\\.|[^"\\])*"|[()]|[^()\s"]+|"', text)):
        if i > 500000 or len(stack) > 96:
            raise ValueError("KiCad drawing exceeds the preview complexity limit.")
        token = match[0]
        if token == "(":
            stack.append([])
        elif token == ")":
            if len(stack) <= 1:
                raise ValueError("Unbalanced KiCad file.")
            group = stack.pop()
            if group:
                stack[-1].append(group)
        elif token == '"':
            raise ValueError("Unterminated KiCad string.")
        else:
            stack[-1].append(token.strip('"'))
    if len(stack) != 1 or len(stack[0]) != 1 or not isinstance(stack[0][0], list):
        raise ValueError("Invalid KiCad file.")
    return stack[0][0]


def _field(group, name):
    return next((item[1:] for item in group if isinstance(item, list) and item[0] == name), [])


def _kicad(source):
    root = _sexpr(source)
    if root[0] not in ("kicad_pcb", "kicad_sch"):
        raise ValueError("Unsupported KiCad document.")
    rows, boxes, lines = [], [], []
    for item in root[1:]:
        if not isinstance(item, list):
            continue
        kind = item[0]
        if kind in ("footprint", "module", "symbol") and len(item) > 1:
            at = _field(item, "at")
            if len(at) < 2:
                continue
            x, y = map(_number, at[:2])
            ref = next(
                (
                    v[2]
                    for v in item
                    if isinstance(v, list)
                    and len(v) >= 3
                    and v[0] in ("property", "fp_text")
                    and v[1] in ("Reference", "reference")
                ),
                "",
            )
            part = (_field(item, "lib_id") or [item[1]])[0]
            rows.append([ref, part, f"{x:g}, {y:g}"])
            if len(boxes) < MAX_ROWS:
                boxes.append((x - 2, y - 1, 4, 2, ref, "#285c55"))
        elif kind in ("segment", "gr_line", "wire", "bus", "gr_rect") and len(lines) < 20000:
            pts = [_field(item, "start"), _field(item, "end")]
            if kind in ("wire", "bus"):
                pts = [p[1:] for p in _field(item, "pts") if isinstance(p, list) and p[0] == "xy"]
            points = [tuple(map(_number, p[:2])) for p in pts if len(p) >= 2]
            if kind == "gr_rect" and len(points) == 2:
                (x, y), (u, v) = points
                points = [(x, y), (x, v), (u, v), (u, y), (x, y)]
            layer = _field(item, "layer")
            color = "#d68175" if layer == ["F.Cu"] else "#7ca9dc" if layer == ["B.Cu"] else "#75d1b7"
            lines.extend((a, b, color) for a, b in zip(points, points[1:]))
    return _document(
        ["Reference", "Part", "Position"],
        rows,
        [("Parts", len(rows)), ("Lines", len(lines))],
        image=_overview(boxes, lines),
        source=source,
        notice="Approximate placement and routing. Symbols and pads are simplified.",
    )


def _kdenlive(root, source):
    if root.tag != "mlt":
        raise ValueError("Invalid Kdenlive project.")
    profile = root.find("profile")
    fps = 25.0
    if profile is not None:
        fps = _number(profile.get("frame_rate_num", 25)) / max(1, _number(profile.get("frame_rate_den", 1)))

    def frames(value):
        if not value or ":" not in value:
            return _number(value)
        h, m, s = value.replace(",", ".").split(":")
        return (_number(h) * 3600 + _number(m) * 60 + _number(s)) * fps

    assets = {
        item.get("id"): item.findtext("property[@name='resource']", "")[:512]
        for item in root
        if item.tag in ("chain", "producer")
    }
    rows, clips = [], []
    tracks = 0
    duration = 0
    for playlist in root.findall("playlist"):
        track = playlist.get("id", "")
        if track in ("main_bin", "bin") or playlist.find("entry") is None:
            continue
        pos = 0
        for child in playlist:
            if child.tag == "blank":
                pos += max(0, frames(child.get("length")))
            if child.tag != "entry":
                continue
            key = child.get("producer", "")
            name = assets.get(key) or key
            length = max(1, frames(child.get("out")) - frames(child.get("in")) + 1)
            rows.append([track, name, f"{pos / max(1, fps):.2f} s", f"{length / max(1, fps):.2f} s"])
            if len(clips) < MAX_ROWS:
                clips.append((pos, tracks, length, Path(name).name))
            pos += length
        tracks += 1
        duration = max(duration, pos)
    colors = ("#3d6296", "#31635a", "#754a69", "#775539")
    boxes = [
        (x / duration * 1000, t * 52, w / duration * 1000, 44, label, colors[t % 4])
        for x, t, w, label in clips
    ]
    if not rows:
        rows = [["", name, "", ""] for name in assets.values() if name]
    return _document(
        ["Playlist", "Asset", "Start", "Duration"],
        rows,
        [("Playlists", tracks), ("Assets", len(assets)), ("Frame Rate", f"{fps:g} fps")],
        image=_overview(boxes, []),
        source=source,
        notice="Playlist overview. Linked media and effects are not loaded.",
    )


def _package(fd, ext):
    import json
    import plistlib
    from PySide6.QtCore import QFile, QIODevice
    from qv.images.decode import _decode_kra

    rows = []
    budget = LIMIT
    with os.fdopen(os.dup(fd), "rb") as stream, zipfile.ZipFile(stream) as archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        for member in members[:MAX_ROWS]:
            name = member.filename
            if member.file_size > budget:
                continue
            if not (
                (ext == ".sketch" and name.startswith("pages/") and name.endswith(".json"))
                or (ext == ".procreate" and name == "Document.archive")
                or (ext in (".dwf", ".dwfx") and name.lower().endswith(("manifest.xml", ".fpage")))
            ):
                continue
            budget -= member.file_size
            try:
                with archive.open(member) as part:
                    data = part.read(member.file_size)
                if ext == ".sketch":
                    page = json.loads(data)
                    rows.append(["Page", page.get("name", name), f"{len(page.get('layers', []))} layers"])
                elif ext == ".procreate":
                    objects = plistlib.loads(data).get("$objects", [])
                    layers = sum(isinstance(obj, dict) and "opacity" in obj for obj in objects)
                    if layers:
                        rows.append(["Layers", "With opacity data", layers])
                else:
                    root, _ = _xml(data)
                    for node in root.iter():
                        if node.tag.rsplit("}", 1)[-1] in ("Section", "FixedPage"):
                            rows.append(
                                ["Sheet", node.get("Title") or node.get("Name") or name, node.get("Type", "")]
                            )
                        if len(rows) >= MAX_ROWS:
                            break
            except (ValueError, KeyError, TypeError, AttributeError, plistlib.InvalidFileException):
                continue
            if len(rows) >= MAX_ROWS:
                break
        rows.extend(["Member", m.filename, f"{m.file_size:,} bytes"] for m in members[:MAX_ROWS])
    source = QFile()
    image = None
    if source.open(fd, QIODevice.ReadOnly):
        image, _ = _decode_kra(source, 1100, 1100)
    return _document(["Type", "Name", "Details"], rows, [("Members", len(members))], image=image)


def decode(fd, name):
    ext = Path(name).suffix.lower()
    if ext in PACKAGES:
        return _package(fd, ext)
    if ext in (".blend", ".blend1"):
        return _blender(fd)
    if ext == ".fcstd":
        return _freecad(fd)
    if ext == ".xcf":
        return _xcf(fd)
    data = os.pread(fd, LIMIT + 1, 0)
    if len(data) > LIMIT:
        raise ValueError("Project exceeds the 8 MiB preview limit.")
    if ext in (".kicad_pcb", ".kicad_sch"):
        return _kicad(data.decode("utf-8-sig"))
    if ext == ".kdenlive":
        return _kdenlive(*_xml(data))
    if ext in (".drawio", ".dio"):
        return _drawio(*_xml(data))
    raise ValueError("Unsupported project type.")
