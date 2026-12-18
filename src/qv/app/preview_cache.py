# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

import hashlib
import logging
import os
import stat
import tempfile

log = logging.getLogger("quickview")
PNG_MAGIC = b"\x89PNG"
JPEG_MAGIC = b"\xff\xd8\xff"


def cache_key(
    path: str, st: os.stat_result, max_w: int, max_h: int, variant: str, *, version: int
) -> str:
    raw = (f"{version}\0{path}\0{st.st_dev}\0{st.st_ino}\0{st.st_ctime_ns}"
           f"\0{st.st_mtime_ns}\0{st.st_size}"
           f"\0{max_w}x{max_h}")
    if variant:  # e.g. "pdf3" — page 3 of a PDF at this width
        raw += f"\0{variant}"
    # The .png suffix is part of an opaque key, not a claim about the
    # contents: an image entry is JPEG whenever it has no alpha.
    return hashlib.sha256(raw.encode()).hexdigest() + ".png"


def is_cache_blob(data: bytes) -> bool:
    """Whether a worker frame is an encodable image for the disk cache.

    The image op's cache frame is JPEG for photographs and PNG when the
    image has alpha (see renderers.encode_cached), so both magics count.
    """
    return data[:4] == PNG_MAGIC or data[:3] == JPEG_MAGIC


def png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG's IHDR, without decoding the image."""
    if len(data) < 24 or data[:4] != PNG_MAGIC or data[12:16] != b"IHDR":
        return None
    w = int.from_bytes(data[16:20], "big")
    h = int.from_bytes(data[20:24], "big")
    return (w, h) if w > 0 and h > 0 else None


def read(directory: str, key: str, limit: int, head: int | None = None) -> bytes | None:
    if limit <= 0:
        return None
    fp = os.path.join(directory, key)
    try:
        with os.fdopen(os.open(fp, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fh:
            info = os.fstat(fh.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                return None
            if head is not None:
                return fh.read(head)
            data = fh.read(info.st_size)
            try:
                os.utime(fh.fileno())  # Drop oldest-viewed entries first.
            except OSError:
                pass
    except OSError:
        return None
    return data


def remove(directory: str, key: str):
    try:
        os.unlink(os.path.join(directory, key))
    except OSError:
        pass


def write(directory: str, key: str, png: bytes, limit: int) -> bool:
    if not png or len(png) > limit:
        return False
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as fh:
            try:
                fh.write(png)
                fh.flush()
                os.replace(fh.name, os.path.join(directory, key))
            except OSError:
                os.unlink(fh.name)
                raise
    except OSError as exc:
        log.warning("cache write failed: %s", exc)
        return False
    return True


def prune(directory: str, capacity: int) -> bool:
    entries, total = [], 0
    try:
        with os.scandir(directory) as it:
            for e in it:
                if e.is_file():
                    st = e.stat()
                    entries.append((st.st_mtime, st.st_size, e.path))
                    total += st.st_size
    except OSError as exc:
        log.warning("cache prune failed: %s", exc)
        return False
    entries.sort()
    for _mtime, size, fp in entries:
        if total <= capacity:
            break
        try:
            os.unlink(fp)
            total -= size
        except OSError:
            pass
    return True


def clear(directory: str):
    removed = 0
    try:
        with os.scandir(directory) as it:
            for e in it:
                if e.is_file():
                    os.unlink(e.path)
                    removed += 1
    except OSError:
        pass
    print(f"Cleared {removed} cached previews from {directory}")
