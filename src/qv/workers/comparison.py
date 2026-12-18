"""Read exactly two selected descriptors in a disposable renderer process."""

import difflib
import hashlib
import io
import json
import os
import stat
import subprocess

from PySide6.QtCore import QFile, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QPainter

from qv.rendering import renderers


def _diff(fds, job):
    sides = []
    for fd in fds:
        raw = os.pread(fd, 256 * 1024 + 1, 0)
        if len(raw) > 256 * 1024:
            raise ValueError("Each text file must be at most 256 KiB.")
        text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        if job["kind"] == "json":
            data = json.loads(text)
            text = json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2)
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if len(lines) > 3000 or max(map(len, lines)) > 8192 or len(text) > 512 * 1024:
            raise ValueError("This file has too many lines or a line longer than 8,192 characters.")
        sides.append(lines)
    columns = [[], []]
    changes = []
    for tag, i, j, k, end in difflib.SequenceMatcher(None, *sides).get_opcodes():
        height = max(j - i, end - k)
        if tag != "equal":
            changes.append([len(columns[0]), j - i, end - k])
        for aligned, lines in zip(columns, [sides[0][i:j], sides[1][k:end]]):
            aligned.extend(lines)
            aligned.extend([""] * (height - len(lines)))
    docs = []
    for name, lines in zip(job["names"], columns):
        raw = "\n".join(lines).encode()
        doc = renderers.highlight_text(io.BytesIO(raw), name, len(raw), job["style"])
        docs.append({k: doc.get(k, []) for k in ("text", "spans", "styles")})
    return dict(columns=docs, changes=changes)


def _inventory(fd):
    files = {}
    remaining = 64 << 20

    def visit(folder, prefix, depth):
        nonlocal remaining
        with os.scandir(folder) as entries:
            for entry in entries:
                path = prefix + entry.name
                if len(files) >= 2000 or depth > 16 or len(path) > 2048:
                    raise ValueError("Compare folders with up to 2,000 entries and 16 levels each.")
                files[path] = ("Unreadable", None)
                try:
                    attr = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(attr.st_mode):
                        files[path] = ("Link", os.readlink(entry.name, dir_fd=folder))
                    elif stat.S_ISDIR(attr.st_mode):
                        child = os.open(
                            entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=folder
                        )
                        try:
                            visit(child, path + "/", depth + 1)
                        finally:
                            os.close(child)
                        files[path] = ("Folder", "")
                    elif stat.S_ISREG(attr.st_mode):
                        files[path] = (str(attr.st_size) + " B", None)
                        if attr.st_size > remaining:
                            continue
                        child = os.open(
                            entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder
                        )
                        with os.fdopen(child, "rb") as file:
                            if not stat.S_ISREG(os.fstat(child).st_mode):
                                continue
                            remaining -= attr.st_size
                            digest = hashlib.sha256()
                            for block in iter(lambda: file.read(65536), b""):
                                digest.update(block)
                                if file.tell() > attr.st_size:
                                    raise OSError("File changed")
                            files[path] = (str(attr.st_size) + " B", digest.digest())
                except OSError:
                    files[path] = ("Unreadable", None)

    visit(fd, "", 0)
    return files


def _folders(fds):
    a, b = map(_inventory, fds)
    rows = []
    for path in sorted(a.keys() | b.keys()):
        left, right = a.get(path), b.get(path)
        if not left or not right:
            status = "Added" if right else "Removed"
        elif left[0] == "Unreadable" or right[0] == "Unreadable":
            status = "Unchecked"
        elif left[0] == right[0] and (left[1] is None or right[1] is None):
            status = "Unchecked"
        else:
            status = "Identical" if left == right else "Modified"
        rows.append([path, status, left[0] if left else "", right[0] if right else ""])
    rows.sort(key=lambda row: row[1] == "Identical")
    return dict(rows=rows)


def _media(fd, kind, at):
    video = kind == "video"
    w, h = (640, 360) if video else (720, 180)
    os.lseek(fd, 0, os.SEEK_SET)
    seek = ["-ss", str(at)] if video else ["-t", "600"]
    filters = (
        [
            "-map",
            "0:V:0",
            "-vf",
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
        ]
        if video
        else [
            "-filter_complex",
            f"[0:a:0]aformat=sample_rates=8000:channel_layouts=mono,showwavespic=s={w}x{h}:colors=0x79b8ff",
        ]
    )
    try:
        data = subprocess.run(
            [
                "/usr/bin/ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-threads",
                "2",
                "-protocol_whitelist",
                "fd",
                "-fd",
                "0",
                *seek,
                "-i",
                "fd:",
                *filters,
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgba",
                "-f",
                "rawvideo",
                "pipe:1",
            ],
            stdin=fd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).stdout
        if len(data) == w * h * 4:
            return QImage(data, w, h, QImage.Format_RGBA8888).copy()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _media_details(fd, info, kind):
    details = {"Size": str(os.fstat(fd).st_size) + " B"}
    for key in ("title", "artist", "album", "format", "duration", "bit_rate"):
        if info.get(key):
            value = info[key]
            if key == "duration":
                value = f"{value:.2f} s"
            elif key == "bit_rate" and str(value).isdigit():
                value = f"{int(value) / 1000:.0f} kb/s"
            details[key.replace("_", " ").title()] = str(value)
    track = next((s for s in info["streams"] if s["type"] == kind and not s["attached_pic"]), {})
    for key in (
        "codec",
        "profile",
        "width",
        "height",
        "fps",
        "layout",
        "sample_rate",
        "bits",
        "color_transfer",
    ):
        if track.get(key):
            details[key.replace("_", " ").title()] = str(track[key])
    return details


def _visual(fds, job):
    kind, index = job["kind"], job["index"]
    details, images = {}, []
    if kind in ("audio", "video"):
        info = [renderers.probe_media(fd, name) for fd, name in zip(fds, job["names"])]
        duration = min(doc.get("duration") or 0 for doc in info)
        at = max(0, duration - 0.1) * index / 100
        details["seconds"] = round(at, 2)
        for fd, doc in zip(fds, info):
            images.append(_media(fd, kind, at))
        a, b = [_media_details(fd, doc, kind) for fd, doc in zip(fds, info)]
        details["rows"] = [[key, a.get(key, "—"), b.get(key, "—")] for key in dict.fromkeys([*a, *b])]
        return details, images
    for fd in fds:
        src = QFile()
        if not src.open(fd, QIODevice.ReadOnly):
            raise ValueError("Cannot open selection.")
        if kind == "image":
            image, dims = renderers.decode_image(src, 1600, 1600)
            details.setdefault("sizes", []).append(dims)
        else:
            doc = renderers._open_pdf(src)
            details.setdefault("counts", []).append(doc.pageCount())
            image = None
            if index < doc.pageCount():
                size = QSize(*renderers._page_px(doc, index, 1050)).scaled(1050, 1550, Qt.KeepAspectRatio)
                page = doc.render(index, size)
                if page.isNull():
                    raise ValueError("PDF page cannot be rendered.")
                image = QImage(size, QImage.Format_RGB32)
                image.fill(Qt.white)
                painter = QPainter(image)
                painter.drawImage(0, 0, page)
                painter.end()
            del doc
        images.append(image)
    return details, images


def compare(left, right, job):
    fds = (left, right)
    kind = job["kind"]
    if kind == "folder":
        details = _folders(fds)
    elif not all(stat.S_ISREG(os.fstat(fd).st_mode) for fd in fds):
        raise ValueError("Choose regular files.")
    elif kind in ("text", "json"):
        details = _diff(fds, job)
    elif kind in ("pdf", "video", "audio", "image"):
        details, images = _visual(fds, job)
        frames, headers = [], []
        for image in images:
            if image is None:
                headers.append(None)
            else:
                raw, geometry = renderers.raw_frame(image)
                frames.append(raw)
                headers.append(geometry)
        return [json.dumps(dict(details, pixels=headers)).encode(), *frames]
    else:
        raise ValueError("Unsupported comparison.")
    return [json.dumps(details).encode()]
