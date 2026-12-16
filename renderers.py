#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""Decoders for untrusted files, shared by the jailed worker and the CLI
helpers.

Nothing in here may run in the daemon: every function takes a QIODevice (an
fd the daemon passed over SCM_RIGHTS) or a path and hands it to a Qt parser.
worker.py calls these inside bubblewrap; render.py / render_pdf.py are the
standalone one-shot equivalents kept for debugging and for the no-worker
fallback path.
"""

# PNG quality 80 ≈ zlib level 2: encodes in roughly half the time of the
# default for ~20% larger files — the right trade for a preview a human is
# waiting on. Every encode below uses it.
PNG_QUALITY = 80
# Cache-only, and only for images with no alpha — see encode_cached.
JPEG_QUALITY = 85

# Above this, a file is shown as plain text. Pygments is a regex machine and
# the cost climbs with size: measured here, 83 KiB of Python lexes in 109 ms,
# but 1 MiB takes 1.5 s and yields a quarter of a million tokens — slower
# than the preview it is meant to decorate, and a payload bigger than the
# file itself.
HIGHLIGHT_MAX_BYTES = 256 * 1024

# An archive listing is a preview, not a file manager: enough entries to see
# what is in there, and a count for the rest.
ARCHIVE_MAX_ENTRIES = 5000
ARCHIVE_LIST_BYTES = 8 * 1024 * 1024
# A member pulled out of an archive to preview it. Held in memory in the
# jail and then in a private tmpfs, so it is bounded like everything else.
ARCHIVE_MEMBER_MAX = 256 * 1024 * 1024
# Nothing here decompresses an entry, so a zip bomb is inert — except in the
# office path, which does read one XML member. That read is bounded by this.
OFFICE_MAX_MEMBER_BYTES = 16 * 1024 * 1024
OFFICE_MAX_THUMB_BYTES = 8 * 1024 * 1024
# A rendered page, in pixels. Width comes from the caller (the panel width);
# the ratio is A4's, which is what these documents are written for.
PAGE_RATIO = 297 / 210
# Archive helpers, by absolute path: the jail runs --clearenv, so there is no
# PATH to search, and the user's own PATH may point at a conda build that
# does not exist inside the jail.
ARCHIVE_TOOLS = (
    ("/usr/bin/bsdtar", ["-tf"]),
    ("/usr/bin/7z", ["l", "-slt"]),
    ("/usr/bin/unrar", ["lb"]),
)

# A PDF may declare any page geometry it likes, and the height is derived
# from the requested width: a 1 pt x 10000 pt page asks for a ten-million
# pixel column, i.e. tens of GB of QImage. The jail has no memory limit of
# its own, so the bound has to be here.
PDF_MAX_PAGE_PX = 10000
# A search that matches half the document is not a useful answer, and every
# hit costs a getSelectionAtIndex call and a rectangle on the wire.
PDF_MAX_HITS = 500
# Outline bounds. A generated PDF can carry a bookmark per paragraph, and a
# sidebar with ten thousand rows in it is not a table of contents.
PDF_MAX_OUTLINE = 2000
OUTLINE_MAX_TITLE = 200


def _encode(img, fmt: str = "PNG", quality: int = PNG_QUALITY) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not img.save(buf, fmt, quality):
        raise RuntimeError(f"{fmt} encode failed")
    return bytes(buf.data())


def encode_cached(img, quality=JPEG_QUALITY) -> bytes:
    """Encode a preview for the daemon's disk cache.

    JPEG for photographs: a preview-sized image costs ~24 ms to write and
    ~11 ms to read back against PNG's ~111 and ~37, and lands in a tenth of
    the space, so the fixed cache holds ten times as many previews before
    it starts evicting. The loss at this quality is invisible at preview
    size, and this is a cache — the original is never touched.

    PNG whenever the image really is transparent somewhere, because JPEG
    has no alpha and a transparent logo would come back on a black square.
    Qt writes the "QuickView:OrigSize" tEXt chunk into a JPEG comment
    marker, so the dimensions the cache-hit path reads survive either way.
    """
    if img.hasAlphaChannel() and not _is_opaque(img):
        return _encode(img)
    return _encode(img, "JPG", quality)


def _is_opaque(img) -> bool:
    """Whether every pixel is fully opaque.

    hasAlphaChannel() answers about the *format*, not the pixels, and a
    great many opaque images decode to ARGB32 anyway — screenshots and most
    PNGs among them. Trusting it alone cached those as multi-megabyte PNGs
    when a 200 KB JPEG would do. The scan is ~2 ms on a preview-sized image
    against the ~80 ms PNG encode it avoids, and it runs in the worker
    after the picture is already on screen.
    """
    from PySide6.QtGui import QImage

    if img.format() != QImage.Format.Format_ARGB32:
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
    width, height = img.width(), img.height()
    row_len = width * 4
    stride = img.bytesPerLine()
    data = bytes(img.constBits())
    if stride == row_len:  # no row padding: one slice does the whole image
        return data[3::4].count(0xFF) == width * height
    # Qt pads rows to a 4-byte boundary; the padding is not pixel data and
    # must not be counted, so walk row by row.
    for y in range(height):
        start = y * stride
        if data[start:start + row_len][3::4].count(0xFF) != width:
            return False
    return True


def raw_frame(img) -> tuple:
    """(pixel bytes, geometry) for handing an image over a local socket.

    PNG costs ~100 ms to write and ~30 ms to read back for a preview-sized
    photo — more than the decode it follows — and buys nothing between two
    processes on the same machine. Raw ARGB32 is ~0.4 ms each way. BMP is
    the obvious middle ground and is wrong: Qt's BMP writer drops the alpha
    channel, so transparent PNGs and SVGs would come back opaque.

    The geometry travels beside the bytes because the receiver cannot infer
    stride: Qt pads rows, so bytesPerLine is not always width * 4.
    """
    from PySide6.QtGui import QImage

    if img.format() != QImage.Format.Format_ARGB32:
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
    return bytes(img.constBits()), {
        "w": img.width(), "h": img.height(),
        "stride": img.bytesPerLine(), "fmt": "argb32",
    }


def decode_image(source, max_w: int, max_h: int, *, zoom=False) -> tuple:
    """(QImage, "W×H") — the decode alone, without choosing a wire format.

    Split out of render_image so a caller that wants both the raw pixels
    and an encoded copy (the worker: pixels to show now, a cache entry to
    keep) pays for one decode instead of two.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImageIOHandler, QImageReader

    reader = QImageReader(source)
    reader.setAutoTransform(True)

    # Ask the decoder for a preview-sized image up front instead of decoding
    # full-size and downscaling after: for JPEG this engages libjpeg's DCT
    # scaling and cuts decode time to a fraction. size() only parses the
    # header; it is invalid for formats whose handler can't report it, and
    # those fall back to the decode-then-scale path below.
    orig = None
    size = reader.size()
    if size.isValid():
        # EXIF rotations of 90°/270° swap the displayed axes; fit the box in
        # display orientation, then hand the decoder its pre-rotation size.
        rotated = bool(
            reader.transformation()
            & QImageIOHandler.Transformation.TransformationRotate90
        )
        shown = size.transposed() if rotated else size
        orig = f"{shown.width()}×{shown.height()}"
        vector = zoom and bytes(reader.format()) in (b"svg", b"svgz")
        if vector or shown.width() > max_w or shown.height() > max_h:
            fit = shown.scaled(max_w, max_h, Qt.KeepAspectRatio)
            reader.setScaledSize(fit.transposed() if rotated else fit)

    img = reader.read()
    if img.isNull():
        # Photoshop and Krita files each store a flattened copy of
        # themselves — try that before calling the file unreadable. Routing
        # them through here rather than through branches of their own is
        # what buys them the cache, the prefetch and the titlebar
        # dimensions for free.
        #
        # Whether this runs at all depends on the machine. Qt on its own has
        # no psd/kra handler, but kimageformats adds one (along with xcf,
        # avif, jxl and the raw formats), and a distro PySide6 will load it
        # from /usr/lib/qt6/plugins — a bundled one never can. So on a KDE
        # desktop these files are usually decoded above and the parsers
        # below are the fallback for everyone else. The tests call them
        # directly for that reason; see PsdDecoding.decoded.
        img, orig = _decode_native(source, max_w, max_h)
        if img is None:
            raise RuntimeError(f"unsupported or corrupt: {reader.errorString()}")

    if orig is None:
        orig = f"{img.width()}×{img.height()}"
    if img.width() > max_w or img.height() > max_h:
        img = img.scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img, orig


def render_image(source, max_w: int, max_h: int) -> bytes:
    """Decode one image, downscaled to fit max_w x max_h, as PNG bytes.

    The original dimensions travel along in a "QuickView:OrigSize" tEXt
    chunk. `source` is a path or a QIODevice.
    """
    img, orig = decode_image(source, max_w, max_h)
    img.setText("QuickView:OrigSize", orig)
    return _encode(img)


# --- Photoshop -------------------------------------------------------------
#
# Qt ships no PSD handler, but a .psd carries two preview-shaped things that
# cost nothing next to its layer stack: a flattened composite of the whole
# document ("merged image data", written whenever "Maximize Compatibility"
# is on, which is the default), and a small JPEG thumbnail in the image
# resources. Neither needs a single layer to be parsed, so the expensive
# half of the format is exactly the half a preview can skip.

# A PSD header is four bytes of width, four of height and two of channel
# count, all attacker-chosen; multiplied together they ask for as much
# memory as the file cares to name. The jail has no memory limit of its own,
# so — as with PDF_MAX_PAGE_PX — the bound has to be here.
PSD_MAX_PIXELS = 80_000_000
PSD_MAX_CHANNELS = 56
# Image resources are a linked list walked by length fields. A file can
# describe an arbitrarily long one; a thumbnail is never far in.
PSD_MAX_RESOURCES = 4096
# 8BIM resource ids for the embedded thumbnail. 1033 is the Photoshop 4.0
# one and stores its JPEG with the red and blue channels swapped.
PSD_THUMB_IDS = (1036, 1033)
# A thumbnail is a few tens of KiB. The resource header can claim any size
# up to the file's own, and this one is read into memory whole.
PSD_MAX_THUMB_BYTES = 8 * 1024 * 1024
# The decimated result, before decode_image's smooth scale. Whole-pixel
# strides cannot bring a degenerate canvas — one pixel wide and millions
# tall — inside the requested box, and a 4K box is 8 megapixels, so this
# only ever fires on a shape no preview could show anyway.
PSD_MAX_PREVIEW_PIXELS = 32_000_000
# Colour modes we can turn into pixels. 8 (duotone) is stored as greyscale
# with the ink curves alongside, so it decodes as one. Bitmap (0), Lab (9)
# and multichannel (7) fall through to the thumbnail.
PSD_MODES = {1: "gray", 2: "indexed", 3: "rgb", 4: "cmyk", 8: "gray"}
PSD_MODE_CHANNELS = {"gray": 1, "indexed": 1, "rgb": 3, "cmyk": 4}


class _PsdError(Exception):
    """A malformed or unsupported file. Never escapes _decode_native."""


class _DeviceFile:
    """A read-only Python file object over a QIODevice.

    The worker holds the file as a QFile on the fd the daemon passed, and
    neither zipfile nor the PSD reader below can take one of those. This is
    the adapter, and the reason it exists rather than a read() into a
    BytesIO: a .kra can be half a gigabyte, and only a few hundred KiB of it
    is the preview.
    """

    def __init__(self, dev):
        if not dev.seek(0):
            raise _PsdError("stream is not seekable")
        self._dev = dev

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            return bytes(self._dev.readAll())
        return bytes(self._dev.read(n))

    def seek(self, pos: int, whence: int = 0) -> int:
        if whence == 1:
            pos += int(self._dev.pos())
        elif whence == 2:
            pos += int(self._dev.size())
        self._dev.seek(pos)
        return int(self._dev.pos())

    def tell(self) -> int:
        return int(self._dev.pos())

    def seekable(self) -> bool:
        return True

    def close(self):
        """A no-op: the fd belongs to the caller, not to this wrapper."""


def _stream(source):
    """A file object for either a path or the QIODevice the worker passes."""
    return open(source, "rb") if isinstance(source, str) else _DeviceFile(source)


class _PsdReader:
    """Big-endian reads over a stream, bounded by the real file size.

    Every offset in a PSD comes from a length field in the file itself, so
    each read is checked against the actual size before anything is
    allocated or skipped — a claimed 4 GiB section in a 12 KiB file has to
    fail here rather than after a bytearray of that size.
    """

    def __init__(self, source):
        self._fh = _stream(source)
        self.size = self._fh.seek(0, 2)
        self._fh.seek(0)
        self.pos = 0

    def close(self):
        self._fh.close()

    def seek(self, pos: int):
        if pos < 0 or pos > self.size:
            raise _PsdError(f"offset {pos} outside a {self.size}-byte file")
        self._fh.seek(pos)
        self.pos = pos

    def skip(self, n: int):
        self.seek(self.pos + n)

    def read(self, n: int) -> bytes:
        if n < 0 or self.pos + n > self.size:
            raise _PsdError("read past end of file")
        data = self._fh.read(n)
        if len(data) != n:
            raise _PsdError("short read")
        self.pos += n
        return data

    def uint(self, n: int) -> int:
        return int.from_bytes(self.read(n), "big")


def _psd_header(r) -> dict:
    """Parse the 26-byte file header, or raise."""
    if r.read(4) != b"8BPS":
        raise _PsdError("not a Photoshop file")
    version = r.uint(2)
    if version not in (1, 2):
        raise _PsdError(f"unknown version {version}")
    r.skip(6)  # reserved, must be zero — not worth rejecting a file over
    channels = r.uint(2)
    height = r.uint(4)
    width = r.uint(4)
    depth = r.uint(2)
    mode = r.uint(2)
    if not 1 <= channels <= PSD_MAX_CHANNELS:
        raise _PsdError(f"absurd channel count {channels}")
    if width < 1 or height < 1 or width * height > PSD_MAX_PIXELS:
        raise _PsdError(f"absurd canvas {width}x{height}")
    return {
        # PSB is the same format with the wide fields widened: the layer
        # section's length and the RLE row counts grow, nothing else does.
        "psb": version == 2,
        "channels": channels, "w": width, "h": height,
        "depth": depth, "mode": mode,
    }


def _psd_sections(r, hdr: dict) -> dict:
    """Walk to the image data, collecting what the later stages need.

    Returns the indexed-colour palette, the thumbnail resource and the
    offset of the merged image data. The layer and mask section is skipped
    by its length without being looked at — that is the whole point.
    """
    out = {"palette": b"", "thumb": None, "image": None}

    n = r.uint(4)                       # colour mode data
    if n and n <= 4096:
        # Indexed files keep their 768-byte palette here. Everything else
        # this section is used for (duotone ink curves) we do not need, and
        # a length past the cap is not a palette either way.
        out["palette"] = r.read(n)
    elif n:
        r.skip(n)

    n = r.uint(4)                       # image resources
    end = r.pos + n
    if end > r.size:
        raise _PsdError("image resource section runs past the file")
    for _ in range(PSD_MAX_RESOURCES):
        if r.pos + 12 > end:
            break
        if r.read(4) != b"8BIM":
            break
        res_id = r.uint(2)
        name_len = r.uint(1)
        # Pascal string, padded so the length byte plus the text is even.
        r.skip(name_len + (1 - (name_len & 1)))
        size = r.uint(4)
        if size < 0 or r.pos + size > end:
            break
        if (res_id in PSD_THUMB_IDS and out["thumb"] is None
                and 28 < size <= PSD_MAX_THUMB_BYTES):
            out["thumb"] = (res_id, r.read(size))
        else:
            r.skip(size)
        if size & 1:
            r.skip(1)                   # data is padded to an even length
    r.seek(end)

    n = r.uint(8 if hdr["psb"] else 4)  # layer and mask information
    if r.pos + n > r.size:
        raise _PsdError("layer section runs past the file")
    r.skip(n)
    out["image"] = r.pos
    return out


def _psd_thumbnail(thumb):
    """The embedded JPEG preview, decoded, or None."""
    from PySide6.QtGui import QImage

    res_id, data = thumb
    fmt = int.from_bytes(data[0:4], "big")
    if fmt != 1:                        # 0 is raw RGB, which Photoshop
        return None                     # does not actually write
    img = QImage.fromData(data[28:], "JPEG")
    if img.isNull():
        return None
    # 1033 predates Photoshop 5 and stores the JPEG as BGR.
    return img.rgbSwapped() if res_id == 1033 else img


def _unpack_bits(src: bytes, want: int) -> bytes:
    """PackBits, the run-length coding PSD scanlines use.

    This is the decoder's hot loop — most of a large file's decode time —
    so it is written for the interpreter rather than for the page, and the
    shape was chosen by measurement rather than by eye. Two obvious
    tightenings do not pay: preallocating the output and writing into it by
    slice measures ~70% *slower*, because the bounds arithmetic it then
    needs per opcode costs more than the amortised growth it saves, and a
    memoryview over the source is slower still. What does pay is collecting
    the pieces and joining them once (8-20% over extending a bytearray) and
    keeping the length check out of the loop.

    The worst case is not the biggest file but the busiest one: a scanline
    of dithered or high-frequency two-colour artwork codes as thousands of
    short opcodes rather than dozens of long ones, and costs ~25x a
    photographic row of the same width. Nothing here changes that — it is
    the per-opcode interpreter overhead, and the way out would be a C
    extension this project does not want.
    """
    # With the length check out of the loop the bound has to be restored
    # here, once per scanline. The tight bound is tempting — Photoshop codes
    # `want` bytes in `want` plus one control byte per 128 — but PackBits
    # does not require an encoder to be good at it, and one that emits a
    # literal opcode per byte is suboptimal rather than malformed. Allowing
    # twice the row still caps what the loop can produce at 128x one
    # scanline, a few hundred KiB held for as long as it takes to trim.
    if len(src) > 2 * want + 16:
        raise _PsdError("scanline longer than its own row")
    parts = []
    add = parts.append                  # hoisted: this runs per opcode
    i, n = 0, len(src)
    while i < n:
        b = src[i]
        i += 1
        if b < 128:
            add(src[i:i + b + 1])
            i += b + 1
        elif b > 128:
            add(src[i:i + 1] * (257 - b))
            i += 1
        # 128 is a no-op byte, by the format's definition.
    row = b"".join(parts)
    if len(row) < want:
        raise _PsdError("truncated scanline")
    return row[:want]


def _psd_planes(r, hdr: dict, offset: int, want: int, step: int) -> list:
    """Decode `want` channel planes, keeping every `step`-th row and column.

    The decimation is the reason this is fast. RLE-compressed image data is
    preceded by a table of every scanline's compressed length, so a row can
    be *seeked past* instead of decoded; raw data is a flat grid and indexes
    directly. Either way the cost tracks the size of the preview rather than
    the size of the document, which is the same bargain decode_image already
    strikes with libjpeg's DCT scaling — a 6000x4000 canvas shown in a
    1600 px box decodes about a third of its rows and a third of each one.
    """
    w, h, depth = hdr["w"], hdr["h"], hdr["depth"]
    sample = depth // 8                 # bytes per sample; depth is 8 or 16
    row_bytes = w * sample
    r.seek(offset)
    compression = r.uint(2)

    counts = None
    if compression == 1:
        # h counts per channel, for every channel in the file — including
        # the ones past `want`, which still have to be measured to find
        # where the wanted ones start.
        width_of_count = 4 if hdr["psb"] else 2
        total = hdr["channels"] * h
        raw = r.read(total * width_of_count)
        counts = [
            int.from_bytes(raw[i:i + width_of_count], "big")
            for i in range(0, len(raw), width_of_count)
        ]
    elif compression != 0:
        # 2 and 3 are zlib, which Photoshop writes for layer data but not
        # for the composite. The thumbnail covers the case if it ever does.
        raise _PsdError(f"unsupported compression {compression}")

    base = r.pos
    planes = []
    for ch in range(want):
        plane = bytearray()
        if counts is None:
            start = base + ch * h * row_bytes
            if start + h * row_bytes > r.size:
                raise _PsdError("image data runs past the file")
            for y in range(0, h, step):
                plane += _psd_sample(r, start + y * row_bytes, row_bytes,
                                     sample, step)
        else:
            # Accumulate the row lengths rather than materialising them as a
            # table of offsets: a one-pixel-wide canvas may legally declare
            # tens of millions of rows, and a list that long costs more than
            # the image it indexes. Walking them in order costs nothing —
            # the rows are wanted in order too.
            here = base + sum(counts[:ch * h])
            if here + sum(counts[ch * h:(ch + 1) * h]) > r.size:
                raise _PsdError("scanline table runs past the file")
            for y in range(h):
                length = counts[ch * h + y]
                if y % step == 0:
                    r.seek(here)
                    row = _unpack_bits(r.read(length), row_bytes)
                    plane += _psd_decimate(row, sample, step)
                here += length
        planes.append(plane)
    return planes


def _psd_sample(r, at: int, row_bytes: int, sample: int, step: int) -> bytes:
    r.seek(at)
    return _psd_decimate(r.read(row_bytes), sample, step)


def _psd_decimate(row: bytes, sample: int, step: int) -> bytes:
    """One scanline down to one byte per kept pixel.

    16-bit samples are big-endian, so their high byte is the first of each
    pair and dropping the second is the whole conversion to 8-bit. Both
    steps are strided slices, which run in C — a per-pixel loop here would
    cost more than the decompression it follows.
    """
    if sample == 2:
        row = row[0::2]
    return row[::step] if step > 1 else row


def _psd_image(planes: list, ow: int, oh: int, kind: str, alpha, palette: bytes):
    """Interleave decoded channel planes into a QImage."""
    from PySide6.QtGui import QImage

    npx = ow * oh
    for plane in planes:
        if len(plane) != npx:
            raise _PsdError("channel plane is the wrong size")

    if kind == "indexed":
        if len(palette) < 768:
            raise _PsdError("indexed file with no palette")
        # translate() maps all 256 values in one C pass, which is exactly
        # what a palette lookup is.
        red = planes[0].translate(palette[0:256])
        green = planes[0].translate(palette[256:512])
        blue = planes[0].translate(palette[512:768])
    elif kind == "gray":
        red = green = blue = planes[0]
    else:                               # rgb, and cmyk's C/M/Y
        red, green, blue = planes[0], planes[1], planes[2]

    buf = bytearray(npx * 4)
    # Format_ARGB32 is BGRA in memory on a little-endian machine, and Qt
    # supports no big-endian desktop target. Strided assignment writes each
    # channel in one pass.
    buf[0::4] = blue
    buf[1::4] = green
    buf[2::4] = red
    buf[3::4] = alpha if alpha is not None else b"\xff" * npx
    img = QImage(bytes(buf), ow, oh, ow * 4,
                 QImage.Format.Format_ARGB32).copy()
    if img.isNull():
        raise _PsdError("could not build an image")

    if kind == "cmyk":
        # PSD stores CMYK inverted, so a stored byte is already the amount
        # of light the ink lets through: R = C x K / 255, and so on. That is
        # a multiply blend, which Qt does per pixel in C++ — a Python loop
        # over a few million pixels would cost more than the whole decode.
        from PySide6.QtGui import QPainter

        black = bytearray(npx * 4)
        black[0::4] = planes[3]
        black[1::4] = planes[3]
        black[2::4] = planes[3]
        black[3::4] = b"\xff" * npx
        painter = QPainter(img)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        painter.drawImage(0, 0, QImage(bytes(black), ow, oh, ow * 4,
                                       QImage.Format.Format_ARGB32).copy())
        painter.end()
    return img


def _psd_composite(r, hdr: dict, sections: dict, max_w: int, max_h: int):
    """The flattened merged image, decimated to roughly the box asked for."""
    kind = PSD_MODES.get(hdr["mode"])
    if kind is None:
        raise _PsdError(f"colour mode {hdr['mode']} not supported")
    if hdr["depth"] not in (8, 16):
        # 1-bit bitmaps are packed rather than sampled, and 32-bit files are
        # floating point; neither survives the strided slice above.
        raise _PsdError(f"{hdr['depth']}-bit files not supported")

    need = PSD_MODE_CHANNELS[kind]
    if hdr["channels"] < need:
        raise _PsdError("fewer channels than the colour mode needs")
    # An extra channel on an RGB or greyscale document is transparency,
    # which is worth showing. On CMYK it is more likely a spot colour, and
    # reading a spot plate as alpha would punch holes in the preview.
    want = need + 1 if (hdr["channels"] > need and kind in ("gray", "rgb")) else need

    w, h = hdr["w"], hdr["h"]
    # Decimate by a whole number of pixels — strided slicing is what makes
    # the row cheap — and stop one step short of the target so the smooth
    # scale in decode_image still has pixels to work with. Landing exactly
    # on the box with an integer stride is only possible by accident.
    step = max(1, int(min(w / max(max_w, 1), h / max(max_h, 1))))
    ow, oh = -(-w // step), -(-h // step)
    if ow * oh > PSD_MAX_PREVIEW_PIXELS:
        raise _PsdError(f"{ow}x{oh} is too much preview to build")

    planes = _psd_planes(r, hdr, sections["image"], want, step)
    alpha = planes[need] if want > need else None
    return _psd_image(planes, ow, oh, kind, alpha, sections["palette"])


def _decode_psd(source, max_w: int, max_h: int) -> tuple:
    """(QImage, "W×H") for a Photoshop file, or (None, "").

    The composite is tried first and the embedded thumbnail is the fallback
    — a file saved without "Maximize Compatibility" has no composite at all,
    and a thumbnail at 256 px beats the "unsupported or corrupt" message it
    would otherwise get. Either way the reported dimensions come from the
    header, so the titlebar shows the document's real size and not the
    preview's.
    """
    r = None
    try:
        r = _PsdReader(source)
        hdr = _psd_header(r)
        orig = f"{hdr['w']}×{hdr['h']}"
        sections = _psd_sections(r, hdr)

        img = None
        try:
            img = _psd_composite(r, hdr, sections, max_w, max_h)
        except _PsdError:
            pass
        if img is None and sections["thumb"] is not None:
            img = _psd_thumbnail(sections["thumb"])
        return (img, orig) if img is not None else (None, "")
    except (_PsdError, OSError, ValueError):
        return None, ""
    finally:
        if r is not None:
            r.close()

# --- Krita and OpenRaster --------------------------------------------------

# Both are a zip holding the flattened composite as an ordinary PNG. Krita
# writes mergedimage.png precisely so that a thumbnailer never has to learn
# what a layer is, and OpenRaster's specification requires the same member —
# so one reader covers .kra and .ora, and "decoding" either is reading one
# zip entry.
KRA_MEMBERS = ("mergedimage.png", "preview.png", "previews/preview.png",
               "QuickLook/Thumbnail.png")
# The composite is a PNG, and a PNG's declared size is not what it costs to
# decompress. This bounds the member before it is read, and again after, so
# a lying zip header buys nothing.
KRA_MAX_MERGED_BYTES = 96 * 1024 * 1024


def _drawing_thumbnail(zf, names):
    import xml.etree.ElementTree as ET

    for manifest in ("manifest.xml", "_rels/.rels"):
        if manifest not in names or zf.getinfo(manifest).file_size > 2 * 1024 * 1024:
            continue
        try:
            root = ET.fromstring(zf.read(manifest))
        except ET.ParseError:
            continue
        for entry in root.iter():
            attrs = {k.rsplit("}", 1)[-1].lower(): v for k, v in entry.attrib.items()}
            role = attrs.get("role") or attrs.get("type", "")
            if role.lower().rsplit("/", 1)[-1] == "thumbnail":
                path = (attrs.get("href") or attrs.get("target", "")).lstrip("/")
                if path in names:
                    return path
    return ""


def _decode_kra(source, max_w: int, max_h: int) -> tuple:
    """(QImage, "W×H") for a Krita or OpenRaster file, or (None, "").

    The merged image is preferred and preview.png is the fallback, which is
    what a file saved with the composite turned off leaves behind. Handing
    the member back to decode_image is deliberate: it is a plain PNG, and
    everything that path already does — the scaled read, the orientation,
    the dimensions — should happen to it too.
    """
    import zipfile
    from PySide6.QtCore import QBuffer, QIODevice

    fh = None
    try:
        fh = _stream(source)
        with zipfile.ZipFile(fh) as zf:
            names = set(zf.namelist())
            thumbnails = sorted(n for n in names if n.lower().rsplit("/", 1)[-1] in
                                ("thumbnail.jpg", "thumbnail.png", "thumbnail.jpeg"))
            for member in (*KRA_MEMBERS, _drawing_thumbnail(zf, names), *thumbnails[:8]):
                if member not in names:
                    continue
                if zf.getinfo(member).file_size > KRA_MAX_MERGED_BYTES:
                    continue
                with zf.open(member) as entry:
                    data = entry.read(KRA_MAX_MERGED_BYTES + 1)
                if len(data) > KRA_MAX_MERGED_BYTES or not data.startswith((b"\x89PNG", b"\xff\xd8")):
                    continue        # the header understated it; do not decode
                # setData copies into the buffer's own storage. The
                # QBuffer(QByteArray) overload keeps a *reference* to the
                # array instead, and a temporary passed there is freed while
                # the buffer still points at it — which crashes the worker
                # on the second member rather than on the first.
                buf = QBuffer()
                buf.setData(data)
                buf.open(QIODevice.OpenModeFlag.ReadOnly)
                try:
                    return decode_image(buf, max_w, max_h)
                except RuntimeError:
                    continue        # try preview.png before giving up
    except (zipfile.BadZipFile, _PsdError, OSError, ValueError, EOFError):
        pass
    finally:
        if fh is not None:
            fh.close()
    return None, ""


def _x3f_preview(fh, max_w, max_h):
    """Sigma's section directory points to camera-generated JPEGs."""
    import struct
    from PySide6.QtCore import QBuffer, QIODevice

    end = fh.seek(-4, 2)
    directory = int.from_bytes(fh.read(4), "little")
    if not 0 < directory < end:
        return None, ""
    fh.seek(directory)
    header = fh.read(12)
    count = int.from_bytes(header[8:], "little")
    if header[:4] != b"SECd" or count > 256 or directory + 12 + count * 12 > end:
        return None, ""
    entries = struct.iter_unpack("<II4s", fh.read(12 * count))
    for start, size, kind in sorted(entries, key=lambda e: -e[1]):
        if kind not in (b"IMA2", b"IMAG") or not 28 < size <= 32 * 1024 * 1024:
            continue
        if start + size > directory:
            continue
        fh.seek(start)
        section = fh.read(28)
        if section[:4] != b"SECi" or int.from_bytes(section[12:16], "little") != 18:
            continue
        data = fh.read(size - 28)
        if data.startswith(b"\xff\xd8"):
            buf = QBuffer()
            buf.setData(data)
            buf.open(QIODevice.ReadOnly)
            return decode_image(buf, max_w, max_h)
    return None, ""


def _dwg_preview(fh):
    """Read the preview directory of an AutoCAD drawing, without loading geometry."""
    import struct
    from PySide6.QtGui import QImage

    fh.seek(13)
    offset = int.from_bytes(fh.read(4), "little")
    if offset < 17:
        return None
    fh.seek(offset + 20)
    count = int.from_bytes(fh.read(1), "little")
    entries = fh.read(9 * count)
    if len(entries) != 9 * count:
        return None
    for kind, start, length in struct.iter_unpack("<BII", entries):
        if kind not in (2, 6) or not 40 <= length <= PSD_MAX_THUMB_BYTES:
            continue
        fh.seek(start)
        data = fh.read(length)
        if len(data) != length:
            continue
        if kind == 2:
            # DWG stores a DIB without the BMP file header.
            header = int.from_bytes(data[:4], "little")
            bits = int.from_bytes(data[14:16], "little")
            colours = int.from_bytes(data[32:36], "little") or (1 << bits if bits <= 8 else 0)
            pixels = header + 4 * colours
            if not 40 <= pixels < length:
                continue
            data = struct.pack("<2sIII", b"BM", 14 + length, 0, 14 + pixels) + data
        img = QImage.fromData(data, "BMP" if kind == 2 else "PNG")
        if not img.isNull():
            return img


def _decode_native(source, max_w: int, max_h: int) -> tuple:
    """Formats Qt has no handler for but which carry their own composite.

    Both checks are a header read on a file Qt has already refused, so the
    cost of asking is a few bytes and the cost of being wrong is nothing.
    """
    fh = _stream(source)
    try:
        signature = fh.read(4)
        if signature == b"FOVb":
            return _x3f_preview(fh, max_w, max_h)
        if signature == b"AC10":
            image = _dwg_preview(fh)
            if image is not None:
                return image, f"{image.width()}×{image.height()}"
    finally:
        fh.close()
    img, orig = _decode_psd(source, max_w, max_h)
    if img is None:
        img, orig = _decode_kra(source, max_w, max_h)
    return img, orig

def _open_pdf(source):
    """Load a PDF, raising rather than returning a half-built document."""
    from PySide6.QtPdf import QPdfDocument

    doc = QPdfDocument()
    # The path overload returns an Error; the QIODevice one returns None and
    # reports through error()/status() instead. Ask the document either way.
    err = doc.load(source)
    if err is None:
        err = doc.error()
    if err != QPdfDocument.Error.None_:
        raise RuntimeError(f"pdf load failed: {err}")
    return doc


def _page_px(doc, i: int, page_w: int) -> tuple:
    """(width, height) in pixels for page i rendered at page_w.

    Shared by render_pdf and search_pdf on purpose. Search maps a match's
    bounding rectangle from points into this pixel space, so the two must
    agree exactly — if they drift, every highlight lands in the wrong place,
    and only on the page shapes that hit the clamps below.
    """
    pt = doc.pagePointSize(i)
    w = max(min(page_w, PDF_MAX_PAGE_PX), 1)
    h = max(1, round(w * pt.height() / max(pt.width(), 1)))
    if h > PDF_MAX_PAGE_PX:
        # Absurdly tall page: keep the aspect ratio and let it be narrow
        # rather than allocating by its declared height.
        h = PDF_MAX_PAGE_PX
        w = max(1, round(h * pt.width() / max(pt.height(), 1)))
    return w, h


def _flatten(text: str, drop_spaces: bool = False) -> tuple:
    """Casefold and normalize whitespace, keeping a map back to the original.

    A PDF's text layer breaks lines with \r\n, so a phrase the reader sees
    as continuous ("degree of Master") is not continuous in the string.
    Collapsing every run of whitespace to one space makes the phrase
    findable; the returned list maps each flattened index back to its index
    in `text`, which is what getSelectionAtIndex needs to place the match.

    drop_spaces removes whitespace altogether, for the fallback described in
    search_pdf: some PDFs position their glyphs instead of emitting spaces,
    and Qt's extractor hands those back as "accordingtoyoursoftskills".
    """
    out, back, space = [], [], False
    for i, ch in enumerate(text):
        if ch.isspace():
            if drop_spaces:
                continue
            if out and not space:  # one space per run, never a leading one
                out.append(" ")
                back.append(i)
                space = True
            continue
        space = False
        low = ch.casefold()
        # casefold can expand (ß -> ss); every produced char points at the
        # single source character it came from, so the map stays aligned.
        out.append(low)
        back.extend([i] * len(low))
    while out and out[-1] == " ":
        out.pop()
        back.pop()
    return "".join(out), back


def search_pdf(source, query: str, page_w: int, max_pages: int,
               max_hits: int = PDF_MAX_HITS) -> dict:
    """Case-insensitive substring search, as rectangles in page pixels.

    Returns {"matches": [{"page": n, "rects": [[x, y, w, h], ...]}, ...],
    "capped": bool} — one entry per match, and one rectangle per line it
    spans. The
    daemon holds no PDF parser, so the text extraction and the geometry both
    happen in here and it receives something it can paint directly.

    Only the pages the viewer actually shows are searched: a hit reported on
    page 73 of a document that stops rendering at 50 is worse than silence.
    """
    if not _flatten(query)[0]:
        return {"matches": [], "capped": False}

    doc = _open_pdf(source)
    pages = [doc.getAllText(i).text() for i in range(min(doc.pageCount(),
                                                        max_pages))]
    out = _scan(doc, pages, query, page_w, max_hits, drop_spaces=False)
    # Nothing found and the query has a space in it? Try again ignoring
    # spaces entirely. Qt's getAllText does not always reconstruct the gaps
    # between glyphs, so a page that reads "soft skills" can extract as
    # "softskills" and no amount of whitespace *collapsing* will match it.
    # Only as a fallback, and only for multi-word queries: matching without
    # spaces would otherwise let "the rap" hit "therapy".
    if not out["matches"] and any(c.isspace() for c in query.strip()):
        loose = _scan(doc, pages, query, page_w, max_hits, drop_spaces=True)
        if loose["matches"]:
            loose["loose"] = True
            return loose
    return out


def _scan(doc, pages: list, query: str, page_w: int, max_hits: int,
          drop_spaces: bool) -> dict:
    """One search pass over already-extracted page text."""
    needle = _flatten(query, drop_spaces)[0]
    matches = []
    if not needle:
        return {"matches": [], "capped": False, "loose": False}
    for i, page_text in enumerate(pages):
        hay, back = _flatten(page_text, drop_spaces)
        if not hay:
            continue
        w_px, h_px = _page_px(doc, i, page_w)
        pt = doc.pagePointSize(i)
        sx = w_px / max(pt.width(), 1)
        sy = h_px / max(pt.height(), 1)
        at = hay.find(needle)
        while at != -1:
            # back[] maps flattened offsets to real ones: a phrase broken
            # over a line is contiguous in `hay` but not in the page text.
            start = back[at]
            end = back[at + len(needle) - 1]
            sel = doc.getSelectionAtIndex(i, start, end - start + 1)
            if sel.isValid():
                # bounds(), not boundingRectangle(): a match crossing a line
                # gets one polygon per line, where the single bounding box
                # would be a slab covering both lines and the gap between.
                rects = []
                for poly in sel.bounds():
                    r = poly.boundingRect()
                    rects.append([
                        round(r.x() * sx), round(r.y() * sy),
                        max(1, round(r.width() * sx)),
                        max(1, round(r.height() * sy)),
                    ])
                if rects:
                    matches.append({"page": i, "rects": rects})
                    if len(matches) >= max_hits:
                        return {"matches": matches, "capped": True,
                                "loose": False}
            at = hay.find(needle, at + 1)
    return {"matches": matches, "capped": False, "loose": False}


def render_pdf(source, page_w: int, max_pages: int, start: int = 0,
               scale: float = 1.0):
    """Yield (page_count, png_bytes) for pages start..max_pages-1.

    Every yielded page carries the document's real page count in a
    "QuickView:PageCount" tEXt chunk — it can exceed the number of pages
    streamed when the cap truncates. Pages are yielded one at a time so the
    caller can show page 1 before the rest exist. start skips pages the
    caller already has (a partially cached document resumes there instead
    of re-rendering the prefix).

    scale is the screen's device pixel ratio: the page keeps its page_w
    geometry — the one search and the outline are measured in — but is
    rendered with scale times the pixels, so a 1.5x screen shows it sharp
    instead of stretching it. See _scaled_px.
    """
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QImage, QPainter

    doc = _open_pdf(source)
    total = doc.pageCount()
    count = min(total, max_pages)
    for i in range(max(start, 0), count):
        w, h = _page_px(doc, i, page_w)
        sw, sh, used = _scaled_px(w, h, scale)
        rendered = doc.render(i, QSize(sw, sh))
        if rendered.isNull():
            raise RuntimeError(f"render failed on page {i}")
        # Qt renders onto transparency: a PDF paints its glyphs but almost
        # never its own page background, so the raw image is black text on
        # nothing. Composite it over white to get the sheet of paper the
        # reader expects (and drop the alpha channel while we're at it).
        img = QImage(rendered.size(), QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.white)
        painter = QPainter(img)
        painter.drawImage(0, 0, rendered)
        painter.end()
        img.setText("QuickView:PageCount", str(total))
        img.setText("QuickView:Scale", "%.4f" % used)
        yield count, _encode(img)


def _scaled_px(w: int, h: int, scale: float) -> tuple:
    """(w, h, scale actually used) for a page drawn at a pixel ratio.

    The ratio is clamped to [1, 4] — it comes from the daemon, but it is
    still a number that sizes an allocation — and shrunk further if it
    would take the page past PDF_MAX_PAGE_PX. The ratio used is what the
    page's "QuickView:Scale" chunk records, so the daemon always divides by
    the factor that was really applied rather than the one it asked for.
    """
    try:
        scale = min(max(float(scale), 1.0), 4.0)
    except (TypeError, ValueError):
        scale = 1.0
    # w and h are already within PDF_MAX_PAGE_PX, so this never goes below 1.
    scale = max(1.0, min(scale, PDF_MAX_PAGE_PX / max(w, h, 1)))
    return max(1, round(w * scale)), max(1, round(h * scale)), scale


def pdf_outline(source, page_w: int, max_pages: int,
                max_entries: int = PDF_MAX_OUTLINE) -> list:
    """The document's bookmarks, flattened: [{title, level, page, y}, ...].

    Qt builds the outline as a tree model, which is walked here rather than
    in the daemon: the daemon owns no PDF parser, and shipping a model over
    a socket is not a thing. Entries past the last rendered page are
    dropped — an outline row that cannot scroll anywhere is a dead link.

    y is where on its page the destination sits, in the pixels the page will
    be rendered at. A section is not a page: five subsections of one chapter
    share page 7 of the sample this was built against, and without y all
    five scroll to the same place — which, on a page taller than the window,
    looks like the sidebar doing nothing at all.
    """
    from PySide6.QtCore import QModelIndex
    from PySide6.QtPdf import QPdfBookmarkModel

    doc = _open_pdf(source)
    model = QPdfBookmarkModel()
    model.setDocument(doc)
    role = QPdfBookmarkModel.Role
    limit = min(doc.pageCount(), max_pages)
    out = []

    def walk(parent, level: int):
        for row in range(model.rowCount(parent)):
            if len(out) >= max_entries:
                return
            index = model.index(row, 0, parent)
            title = (model.data(index, role.Title.value) or "").strip()
            try:
                page = int(model.data(index, role.Page.value) or 0)
            except (TypeError, ValueError):
                page = 0
            if title and 0 <= page < limit:
                out.append({
                    "title": title[:OUTLINE_MAX_TITLE],
                    "level": min(level, 5),
                    "page": page,
                    "y": _outline_y(doc, page, page_w,
                                    model.data(index, role.Location.value)),
                })
            walk(index, level + 1)

    walk(QModelIndex(), 0)
    return out


def _outline_y(doc, page: int, page_w: int, location) -> int:
    """A bookmark's destination as an offset down the rendered page.

    The model gives it in points from the top of the page; the daemon
    scrolls in the pixels the page was rendered at.
    """
    if location is None:
        return 0
    _w, h_px = _page_px(doc, page, page_w)
    height_pt = doc.pagePointSize(page).height()
    if height_pt <= 0:
        return 0
    try:
        y_pt = float(location.y())
    except (AttributeError, TypeError, ValueError):
        return 0
    return max(0, min(h_px - 1, round(y_pt * h_px / height_pt)))


def render_anim(source, max_w: int, max_h: int, max_frames: int, max_bytes: int):
    """Yield (frame_count, delay_ms, png_bytes) for an animation.

    Decoding every frame here is what lets the daemon animate a GIF without
    ever running QMovie — it just cycles pixmaps on a timer. Stops early at
    max_frames or once max_bytes of decoded RGB has been produced, so a
    header claiming 100k frames costs bounded memory; the caller falls back
    to a still image when nothing decodes.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QMovie

    movie = QMovie(source)
    if not movie.isValid():
        raise RuntimeError("not a valid animation")
    movie.setCacheMode(QMovie.CacheMode.CacheNone)
    # frameCount() is 0 for formats that don't declare one; treat that as
    # "stream until jumpToNextFrame fails".
    declared = movie.frameCount()
    count = min(declared, max_frames) if declared > 0 else max_frames

    movie.jumpToFrame(0)
    spent = 0
    for i in range(count):
        img = movie.currentImage()
        if img.isNull():
            break
        delay = max(movie.nextFrameDelay(), 10)
        if img.width() > max_w or img.height() > max_h:
            img = img.scaled(
                max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        if i == 0:
            img.setText("QuickView:OrigSize", f"{img.width()}×{img.height()}")
        spent += img.width() * img.height() * 4
        yield count, delay, _encode(img)
        if spent >= max_bytes or not movie.jumpToNextFrame():
            break


# Interpreters whose name is not the lexer's name, or that Pygments has no
# alias for at all. Everything resolvable on its own is deliberately absent:
# bash, sh, zsh, ksh, fish, python, perl, ruby, php, lua, awk, tcl, julia,
# groovy, scala, pwsh, racket, elixir, crystal, raku, ocaml, make, csh, zig.
_SHEBANG_ALIASES = {
    "node": "javascript", "nodejs": "javascript", "bun": "javascript",
    "deno": "typescript", "ts-node": "typescript",
    "dash": "bash", "rscript": "r", "tclsh": "tcl", "wish": "tcl",
    "guile": "scheme", "sbcl": "common-lisp",
    "runhaskell": "haskell", "escript": "erlang",
    "osascript": "applescript",
}

# Names Pygments resolves to something unrelated. "v" is the V language, but
# get_lexer_by_name("v") hands back Verilog — colouring a V script as Verilog
# is worse than leaving it plain.
_SHEBANG_DENY = frozenset({"v"})


OUTLINE_MAX_SYMBOLS = 800


def _outline_kind(ttype) -> str:
    """One letter for a definition token, "" for anything else."""
    from pygments.token import Name

    if ttype in Name.Class:
        return "C"
    if ttype in Name.Function:
        return "f"
    if ttype in Name.Namespace:
        return "N"
    return ""


def text_stats(raw: bytes, text: str) -> dict:
    """Encoding, line endings, indentation and widths of a text file."""
    from collections import Counter

    if raw.startswith(b"\xef\xbb\xbf"):
        encoding = "UTF-8 BOM"
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "UTF-16"
    else:
        try:
            raw.decode("utf-8")
            encoding = "ASCII" if raw.isascii() else "UTF-8"
        except UnicodeDecodeError as exc:
            # A cut at the size limit can split a character; only an error
            # before the last few bytes means the file is not UTF-8.
            encoding = "UTF-8" if exc.start >= len(raw) - 3 else "Not UTF-8"
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    cr = raw.count(b"\r") - crlf
    kinds = [name for name, n in (("CRLF", crlf), ("LF", lf), ("CR", cr)) if n]
    endings = kinds[0] if len(kinds) == 1 else ("Mixed" if kinds else "None")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    longest = max((len(line.expandtabs(4)) for line in lines), default=0)
    tabs = spaces = 0
    steps = Counter()
    previous = 0
    for line in lines:
        if not line.strip():
            continue
        lead = line[:len(line) - len(line.lstrip())]
        if lead.startswith("\t"):
            tabs += 1
        elif lead:
            spaces += 1
        width = len(lead.expandtabs(4))
        if width > previous and not lead.startswith("\t"):
            steps[width - previous] += 1
        previous = width
    if tabs > spaces:
        indent = "Tabs"
    elif steps:
        step = steps.most_common(1)[0][0]
        indent = f"{step} space" + ("" if step == 1 else "s")
    else:
        indent = "None"
    blank = sum(1 for line in lines if not line.strip())
    return {"encoding": encoding, "endings": endings, "lines": len(lines),
            "longest": longest, "indent": indent, "blank_lines": blank,
            "words": len(text.split())}


def _shebang_lexer(text: str):
    """The lexer a `#!` line names, or None.

    Deliberately *not* guess_lexer(): that runs every lexer's analyse_text()
    over the content, which is the slow, regex-heavy surface the filename
    path above exists to avoid — and it is wrong often enough to matter
    (`#!/usr/bin/env node` and `#!/usr/bin/awk -f` both guess "Text only").
    Reading the interpreter's name is exact and costs one split.
    """
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound

    if not text.startswith("#!"):
        return None
    # Capped: the "line" of a minified one-liner can be the whole file, and
    # nothing past a handful of arguments is ever the interpreter.
    line = text.split("\n", 1)[0][2:2 + 200].strip()
    parts = line.split()
    if not parts:
        return None

    prog = parts[0].rsplit("/", 1)[-1]
    if prog == "env":
        # `env -S deno run --allow-net`, `env FOO=bar python3` — the
        # interpreter is the first token that is neither a flag nor an
        # assignment. Without this, every `#!/usr/bin/env x` reads as "env".
        for token in parts[1:]:
            if token.startswith("-") or "=" in token:
                continue
            prog = token.rsplit("/", 1)[-1]
            break
        else:
            return None

    prog = prog.lower()
    if prog in _SHEBANG_DENY:
        return None

    # python3.12 -> python, ruby2.7 -> ruby, node20 -> node -> javascript.
    # The stripped name goes through the alias table too, or a versioned
    # interpreter that needs an alias would miss it.
    stripped = prog.rstrip("0123456789.")
    for candidate in (_SHEBANG_ALIASES.get(prog, prog),
                      _SHEBANG_ALIASES.get(stripped, stripped)):
        if not candidate:
            continue
        try:
            return get_lexer_by_name(candidate, ensurenl=False, stripnl=False)
        except ClassNotFound:
            continue
    return None


def _subtitle_cues(text, ext):
    import html
    import re

    cues = []
    if ext in ("ass", "ssa"):
        for line in text.splitlines():
            if line.lower().startswith("dialogue:"):
                fields = line.split(",", 9)
                if len(fields) == 10:
                    body = re.sub(r"\{[^{}]*\}", "", fields[9])
                    cues.append([fields[1], fields[2], body.replace(r"\N", "\n").replace(r"\n", "\n")])
    else:
        for block in re.split(r"\n[ \t]*\n", text):
            lines = block.strip().splitlines()
            if not lines or lines[0].startswith(("NOTE", "STYLE", "REGION")):
                continue
            for i, line in enumerate(lines[:2]):
                times = line.split()
                if len(times) >= 3 and times[1] == "-->":
                    body = re.sub(r"<[^<>\n]+>", "", "\n".join(lines[i + 1:]))
                    cues.append([times[0], times[2], html.unescape(body)])
                    break
    return cues


def _shiki_spans(text, languages, theme):
    import json
    from pathlib import Path
    import subprocess

    script = Path(__file__).with_name("shiki") / "highlight.mjs"
    try:
        result = subprocess.run(
            ["node", "--max-old-space-size=128", str(script)],
            input=json.dumps({"text": text, "languages": languages, "theme": theme}).encode(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, check=True,
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def highlight_text(source, name: str, limit: int, style_name: str = "one-dark",
                   *, shiki_theme=None, on_preview=None) -> dict:
    """Read a text file and return it with colour spans for its syntax.

    Returns {"text", "truncated", "spans", "styles", "lexer"}. `spans` is a
    list of [start, length, style_index] over the *characters* of "text";
    only tokens that differ from the default colour are listed, and adjacent
    runs sharing a colour are merged, which is what keeps the result far
    smaller than the file.

    This runs in the jail on purpose. Pygments lexers are regexes, and a file
    crafted to make one backtrack would otherwise wedge the daemon that owns
    the window and the IPC socket; in here the worker's watchdog kills it and
    the daemon shows the file unhighlighted.
    """
    ext = name.lower().rsplit(".", 1)[-1]
    binary = ext in ("gguf", "safetensors", "npy", "npz")
    if binary:
        limit = min(limit, 4096)
    if hasattr(source, "read"):
        data = bytes(source.read(limit + 1))
    else:
        with open(source, "rb") as fh:
            data = fh.read(limit + 1)
    if binary or data.startswith(b"bplist00"):
        limit = min(limit, 4096)
        text = "\n".join(f"{i:08x}  {data[i:i+16].hex(' ')}" for i in range(0, min(len(data), limit), 16))
        return {"text": text, "lexer": "Hex", "truncated": len(data) > limit, "limit": limit}
    truncated = len(data) > limit
    raw = data[:limit]
    utf16 = raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    text = raw.decode("utf-16" if utf16 else "utf-8", errors="replace")
    stats = text_stats(raw, text)
    # Normalised here, before anything measures an offset: the daemon's
    # QTextDocument stores "\n" line ends, so lexing "\r\n" text would put
    # every span one character further off with each line.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]

    out = {"text": text, "truncated": truncated, "spans": [], "styles": [],
           "lexer": None, "stats": stats, "outline": []}
    if ext in ("srt", "vtt", "ass", "ssa"):
        out["cues"] = _subtitle_cues(text, ext)
        out["lexer"] = ext.upper()
        return out
    if len(text) > HIGHLIGHT_MAX_BYTES:
        return out
    try:
        from pygments import lex
        from pygments.lexers import get_lexer_by_name, get_lexer_for_filename
        from pygments.styles import get_style_by_name
        from pygments.token import Token
        from pygments.util import ClassNotFound
    except ImportError:
        return out  # highlighting is optional; plain text is a fine preview

    # By filename first. guess_lexer() is never used: it runs every lexer's
    # analyse_text() over the content, which is both slow and a lot more
    # regex surface. ensurenl=False keeps the text identical to what the
    # daemon shows, so the offsets below stay valid.
    try:
        lexer = get_lexer_for_filename(name, ensurenl=False, stripnl=False)
    except ClassNotFound:
        # No usable extension — a personal script like ~/bin/deploy. The
        # text is already read and decoded above, so its `#!` line costs
        # nothing to consult. An extension Pygments *does* know always
        # wins; this only fills the gap where there is none.
        lexer = _shebang_lexer(text)
        if lexer is None:
            lower = name.lower()
            alias = {
                "cts": "ts", "command": "bash", "env": "bash", "jsonc": "json",
                "xcstrings": "json", "har": "json",
                "make": "make", "dockerfile": "docker", "gitignore": "bash",
                "gitattributes": "bash", "editorconfig": "ini", "xcconfig": "ini",
                "strings": "objective-c", "stringsdict": "xml", "entitlements": "xml",
                "plist": "xml", "conf": "ini", "profile": "ini",
            }.get(ext)
            if lower == ".profile" or lower.startswith(".env."):
                alias = "bash"
            elif lower.endswith("rc") or lower in ("kdeglobals", ".gitconfig", "mimeapps.list"):
                alias = "ini"
            if ext in ("log", "crash"):
                from pygments.lexer import RegexLexer

                class Report(RegexLexer):
                    name = "Log" if ext == "log" else "Crash Report"
                    tokens = {"root": [
                        (r"(?i)\b(error|fatal|warning|warn|exception|panic|crashed)\b", Token.Keyword),
                        (r"(?i)\b(debug|info|trace|notice)\b", Token.Name.Builtin),
                        (r"0x[0-9A-Fa-f]+|\d+[-:./\d]*", Token.Number),
                        (r"^\w[^:\n]{0,48}:", Token.Name.Attribute),
                        (r"\w+|\s+|.", Token.Text),
                    ]}
                lexer = Report(ensurenl=False, stripnl=False)
            elif alias:
                lexer = get_lexer_by_name(alias, ensurenl=False, stripnl=False)
            else:
                return out
    try:
        style = get_style_by_name(style_name)
    except ClassNotFound:
        return out  # a style name that does not exist

    default = style.style_for_token(Token.Text).get("color")
    palette, styles, spans = {}, [], []
    outline, comment_lines, code_lines = [], set(), set()
    import_lines = set()
    line_no = 1
    line_start = 0
    # style_for_token() walks the token hierarchy on every call, which costs
    # more than the lexing does; there are only a handful of distinct token
    # types in a file, so ask once each.
    colour_of = {}
    pos = 0
    for ttype, value in lex(text, lexer):
        length = len(value)
        # Outline and comment counts ride on the same pass: the lexer
        # already knows which names are definitions and what is a comment.
        if value.strip():
            if ttype in Token.Comment:
                comment_lines.update(range(line_no, line_no + value.count("\n") + 1))
            else:
                code_lines.add(line_no)
            kind = _outline_kind(ttype)
            indent = len(text[line_start:pos]) - len(text[line_start:pos].lstrip())
            if (ttype in Token.Keyword and value.startswith("[") and value.endswith("]")
                    and lexer.name in ("INI", "Desktop file", "Systemd")
                    and len(outline) < OUTLINE_MAX_SYMBOLS):
                outline.append(["§", value[1:-1][:120], line_no, 0])
            elif kind == "N":
                # Imports are one row, not a row per dotted fragment.
                if indent == 0:
                    import_lines.add(line_no)
            elif kind and len(outline) < OUTLINE_MAX_SYMBOLS:
                outline.append([kind, value.strip()[:120], line_no, indent])
        newlines = value.count("\n")
        if newlines:
            line_no += newlines
            line_start = pos + value.rfind("\n") + 1
        colour = colour_of.get(ttype)
        if colour is None:
            # YAML and some other lexers emit custom subtypes absent from the style.
            token = ttype
            while token.parent is not None and not style.styles_token(token):
                token = token.parent
            colour = colour_of[ttype] = style.style_for_token(token).get("color") or ""
        if colour and colour != default and value.strip():
            index = palette.get(colour)
            if index is None:
                index = palette[colour] = len(styles)
                styles.append("#" + colour)
            if spans and spans[-1][2] == index and spans[-1][0] + spans[-1][1] == pos:
                spans[-1][1] += length  # one run, not two
            else:
                spans.append([pos, length, index])
        pos += length

    out["spans"], out["styles"], out["lexer"] = spans, styles, lexer.name
    if import_lines:
        outline.insert(0, ["I", f"Imports · {len(import_lines)}",
                           min(import_lines), 0])
    out["outline"] = outline
    # A line counts as a comment only when it has nothing else on it.
    stats["comment_lines"] = len(comment_lines - code_lines)
    if "text" in lexer.aliases:
        return out
    out["engine"] = "Pygments"
    if shiki_theme:
        if on_preview:
            on_preview({**out, "spans": [], "styles": [], "engine": "pending"})
        colours = _shiki_spans(text, [*lexer.aliases, ext], shiki_theme)
        if colours and colours.get("spans") and colours.get("styles"):
            out["spans"], out["styles"] = colours["spans"], colours["styles"]
            out["engine"] = "Shiki"
    return out


def _rewound(fd: int):
    """A private, rewound file object over an inherited descriptor."""
    import os

    os.lseek(fd, 0, os.SEEK_SET)
    return os.fdopen(os.dup(fd), "rb")


def _compression(fh):
    import bz2
    import gzip
    import lzma

    fh.seek(0)
    magic = fh.read(6)
    fh.seek(0)
    for signature, codec in ((b"\x1f\x8b", gzip), (b"BZh", bz2), (b"\xfd7zXZ\0", lzma)):
        if magic.startswith(signature):
            return codec


def list_archive(fd: int, name: str, max_entries: int = ARCHIVE_MAX_ENTRIES) -> dict:
    """List an archive's entries without extracting anything.

    Reads headers only — no member is ever decompressed — so an archive that
    expands to terabytes costs nothing here. zip and tar are handled by the
    standard library; everything else (rar, 7z, iso) goes to whichever of
    bsdtar/7z/unrar exists, reading the archive through /dev/fd rather than a
    path, because the jail has the descriptor and no filesystem.
    """
    import os
    import tarfile
    import zipfile
    from extra_formats import DISK_IMAGES

    # count_exact says whether "count" and "total" describe the whole
    # archive. The tar branch stops reading early on a huge member list, and
    # a floor reported as a total is worse than an honest "500+".
    out = {"entries": [], "count": 0, "total": 0, "truncated": False,
           "count_exact": True, "tool": None}
    # Many disk images start with a zero block which tarfile accepts as
    # the end of an empty archive. Let a filesystem reader inspect them.
    if os.path.splitext(name)[1].lower() in DISK_IMAGES:
        return _list_external(fd, out, max_entries)

    with _rewound(fd) as fh:
        if zipfile.is_zipfile(fh):
            fh.seek(0)
            with zipfile.ZipFile(fh) as zf:
                infos = zf.infolist()
                out["tool"] = "zipfile"
                out["format"] = "ZIP"
                methods = {i.compress_type for i in infos if not i.is_dir()}
                out["method"] = ", ".join(sorted(
                    _ZIP_METHODS.get(m, f"method {m}") for m in methods))
                out["comment"] = zf.comment.decode("utf-8", "replace")[:500]
                out["zip64"] = any(
                    i.file_size >= 0xFFFFFFFF or i.compress_size >= 0xFFFFFFFF
                    or i.header_offset >= 0xFFFFFFFF for i in infos)
                out["count"] = len(infos)
                out["total"] = sum(i.file_size for i in infos)
                # [name, size, is_dir, packed, encrypted]
                out["entries"] = [
                    [i.filename, i.file_size, int(i.is_dir()),
                     i.compress_size, int(bool(i.flag_bits & 0x1))]
                    for i in infos[:max_entries]
                ]
                out["truncated"] = len(infos) > max_entries
                return out
        fh.seek(0)
        try:
            with tarfile.open(fileobj=fh, mode="r:*") as tf:
                members = []
                capped = False
                for member in tf:  # streamed: no full scan up front
                    if len(members) >= max_entries * 4:
                        capped = True  # stop before a tar with millions of
                        break          # members costs a full scan
                    members.append(member)
                out["tool"] = "tarfile"
                out["format"] = "TAR"
                compression = getattr(tf, "fileobj", None)
                out["method"] = {
                    "GzipFile": "gzip", "BZ2File": "bzip2", "LZMAFile": "xz",
                }.get(type(compression).__name__, "")
                out["count"] = len(members)
                out["total"] = sum(m.size for m in members)
                out["count_exact"] = not capped
                out["entries"] = [
                    [m.name, m.size, int(m.isdir())]
                    for m in members[:max_entries]
                ]
                out["truncated"] = capped or len(members) > max_entries
                return out
        except tarfile.TarError:
            pass

        if codec := _compression(fh):
            inner = os.path.splitext(os.path.basename(name))[0] or "contents"
            fmt = {"gzip": "Gzip", "bz2": "Bzip2", "lzma": "XZ"}[codec.__name__]
            out.update(entries=[[inner, None, 0]], count=1, total=None,
                       tool=codec.__name__, format=fmt)
            return out

    return _list_external(fd, out, max_entries)


def _list_external(fd, out, max_entries):
    import os
    import subprocess
    from threading import Timer

    for tool, args in ARCHIVE_TOOLS:
        if not os.path.exists(tool):
            continue
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            with subprocess.Popen(
                [tool] + args + ["/dev/fd/%d" % fd],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                pass_fds=(fd,),
            ) as proc:
                # Disk images can contain millions of files. Cap the raw
                # listing as well as the model sent to the preview.
                watchdog = Timer(15, proc.kill)
                watchdog.start()
                try:
                    data = proc.stdout.read(ARCHIVE_LIST_BYTES + 1)
                    capped = len(data) > ARCHIVE_LIST_BYTES
                    if capped:
                        proc.kill()
                        data = data.rpartition(b"\n")[0]
                    proc.wait()
                finally:
                    watchdog.cancel()
        except (OSError, subprocess.SubprocessError):
            continue
        if (proc.returncode != 0 and not capped) or not data:
            continue  # encrypted, corrupt, or a format this tool refuses
        names = _parse_listing(tool, data)
        if not names:
            continue
        out["tool"] = os.path.basename(tool)
        out["count"] = len(names)
        out["entries"] = [list(n) for n in names[:max_entries]]
        sizes = [n[1] for n in names if isinstance(n[1], int)]
        out["total"] = sum(sizes)
        if tool.endswith("7z"):
            out.update(_7z_archive_info(data))
        out["count_exact"] = not capped
        out["truncated"] = capped or len(names) > max_entries
        return out

    raise RuntimeError("no archive lister available for this format")


# How each external tool writes one member to stdout. The archive is read
# through /dev/fd like the listing; "--" keeps a member named "-x" a name.
ARCHIVE_EXTRACTORS = (
    ("/usr/bin/bsdtar", lambda src, name: ["-xOf", src, "--", name]),
    ("/usr/bin/7z", lambda src, name: ["x", "-so", "-y", src, "--", name]),
    ("/usr/bin/unrar", lambda src, name: ["p", "-inul", "-y", src, name]),
)


def read_archive_member(fd: int, member: str,
                        limit: int = ARCHIVE_MEMBER_MAX, *, archive_name="") -> bytes:
    """The bytes of one archive member, for previewing it on its own.

    Nothing is written anywhere in here: the jail has no filesystem to
    write to, so the member comes back as bytes and the daemon decides
    where it lives. Reads stop at limit + 1, so a member that inflates to
    terabytes costs one limit's worth of memory and an error.
    """
    import os
    import tarfile
    import zipfile
    from extra_formats import DISK_IMAGES

    if not member or "\0" in member:
        raise RuntimeError("no member named")

    def capped(fh) -> bytes:
        data = fh.read(limit + 1)
        if len(data) > limit:
            raise RuntimeError("member is too large to preview")
        return data

    if os.path.splitext(archive_name)[1].lower() in DISK_IMAGES:
        return _extract_external(fd, member, capped)

    with _rewound(fd) as fh:
        if zipfile.is_zipfile(fh):
            fh.seek(0)
            with zipfile.ZipFile(fh) as zf:
                with zf.open(member) as src:
                    return capped(src)
        fh.seek(0)
        try:
            with tarfile.open(fileobj=fh, mode="r:*") as tf:
                info = tf.getmember(member)
                if not info.isfile():
                    raise RuntimeError("not a regular file")
                src = tf.extractfile(info)
                if src is None:
                    raise RuntimeError("not a regular file")
                return capped(src)
        except tarfile.TarError:
            pass

        if codec := _compression(fh):
            with codec.open(fh, "rb") as src:
                return capped(src)

    return _extract_external(fd, member, capped)


def _extract_external(fd, member, capped):
    import os
    import subprocess

    for tool, argv in ARCHIVE_EXTRACTORS:
        if not os.path.exists(tool):
            continue
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            proc = subprocess.Popen(
                [tool] + argv("/dev/fd/%d" % fd, member),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                pass_fds=(fd,),
            )
        except OSError:
            continue
        try:
            with proc.stdout:
                data = capped(proc.stdout)
        finally:
            proc.kill()
            proc.wait()
        if data or proc.returncode == 0:
            return data
    raise RuntimeError("no extractor could read this member")


JSON_MAX_BYTES = 16 * 1024 * 1024
JSON_MAX_NODES = 20000
JSON_MAX_STRING = 2000


def _array_header(fh):
    import ast
    import math
    import struct

    if fh.read(6) != b"\x93NUMPY":
        raise ValueError("Missing NumPy signature")
    version, _ = fh.read(2)
    if version not in (1, 2, 3):
        raise ValueError("Unknown NumPy version")
    length = int.from_bytes(fh.read(2 if version == 1 else 4), "little")
    if not 0 < length <= 65536:
        raise ValueError("Invalid array header length")
    # Read the literal header only. Object arrays can contain pickled data.
    meta = ast.literal_eval(fh.read(length).decode("utf-8" if version == 3 else "latin1"))
    dtype, shape = meta["descr"], list(meta["shape"])
    if len(shape) > 64 or not all(type(n) is int and 0 <= n < 2**64 for n in shape):
        raise ValueError("Invalid array shape")
    result = {"Shape": shape, "Data Type": str(dtype), "Order": "Fortran" if meta["fortran_order"] else "C"}
    code = {"i1": "b", "u1": "B", "i2": "h", "u2": "H", "i4": "i", "u4": "I",
            "i8": "q", "u8": "Q", "f2": "e", "f4": "f", "f8": "d", "b1": "?"}
    if isinstance(dtype, str) and dtype[1:] in code:
        fmt = (">" if dtype.startswith(">") else "<") + code[dtype[1:]]
        count = min(32, math.prod(shape))
        if count > 0:
            raw = fh.read(count * struct.calcsize(fmt))
            result["Sample"] = [x for x, in struct.iter_unpack(fmt, raw)]
    return result


def _binary_header(fh, ext):
    import json
    import struct
    import zipfile

    if ext == "npy":
        return _array_header(fh)
    if ext == "npz":
        with zipfile.ZipFile(fh) as zf:
            names = [n for n in zf.namelist() if n.endswith(".npy")]
            arrays = {}
            for name in names[:100]:
                with zf.open(name) as entry:
                    arrays[name] = _array_header(entry)
            return {"Array Count": len(names), "First 100 Arrays" if len(names) > 100 else "Arrays": arrays}
    if ext == "safetensors":
        length = int.from_bytes(fh.read(8), "little")
        if not 0 < length <= JSON_MAX_BYTES:
            raise ValueError("Invalid tensor header length")
        header = json.loads(fh.read(length))
        if not isinstance(header, dict):
            raise ValueError("Invalid tensor header")
        return {"Tensor Count": len(header) - ("__metadata__" in header), "Header": header}

    magic, version, tensors, fields = struct.unpack("<4sIQQ", fh.read(24))
    if magic != b"GGUF" or version not in (2, 3):
        raise ValueError("Unsupported GGUF header")
    def string():
        length, = struct.unpack("<Q", fh.read(8))
        if length > 65536:
            raise ValueError("GGUF metadata string too long")
        return fh.read(length).decode("utf-8", "replace")

    meta = {}
    types = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i",
             6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
    # Token arrays can dwarf the other metadata. Only inspect leading scalars.
    for _ in range(min(fields, 64)):
        key = string()
        kind, = struct.unpack("<I", fh.read(4))
        if kind == 8:
            meta[key] = string()
        elif kind in types:
            fmt = "<" + types[kind]
            meta[key], = struct.unpack(fmt, fh.read(struct.calcsize(fmt)))
        else:
            break
    return {"Version": version, "Tensors": tensors, "Metadata Fields": fields,
            "Metadata Preview": meta}


def json_tree(fd: int, limit: int = JSON_MAX_BYTES,
              max_nodes: int = JSON_MAX_NODES, name: str = "") -> dict:
    """A JSON document as a bounded tree plus counts, for the tree view.

    A node is [type, key, value, child_count, children]: value is the
    scalar (strings cut at JSON_MAX_STRING) or None for a container, and
    children is a list of nodes. The counts describe the whole document;
    the tree stops at max_nodes, and "truncated" says when it did.
    """
    import json

    ext = name.lower().rsplit(".", 1)[-1]
    with _rewound(fd) as fh:
        if ext in ("gguf", "safetensors", "npy", "npz"):
            header = _binary_header(fh, ext)
            return dict(_value_tree(header, max_nodes), format=ext.upper())
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError("too large for the tree view")
    if ext in ("plist", "stringsdict", "entitlements"):
        import plistlib
        return dict(_value_tree(plistlib.loads(data), max_nodes), format="Property List")
    text = data.decode("utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        doc = json.loads(text)
    except ValueError as exc:
        return {"valid": False, "error": exc.msg if hasattr(exc, "msg") else str(exc),
                "line": getattr(exc, "lineno", None),
                "column": getattr(exc, "colno", None)}
    except RecursionError:
        return {"valid": False, "error": "nested too deeply to read"}

    return _value_tree(doc, max_nodes)


def _value_tree(doc, max_nodes):
    def kind(value):
        if isinstance(value, dict):
            return "object"
        if isinstance(value, list):
            return "array"
        if isinstance(value, str):
            return "string"
        if isinstance(value, bool):
            return "boolean"
        if value is None:
            return "null"
        return "number" if isinstance(value, (int, float)) else "string"

    by_type, by_level = {}, {}
    emitted = 0
    truncated = False
    depth = 0
    # Binary plists may reference the same collection more than once.
    seen = set()
    root = [kind(doc), None, None, 0, []]
    stack = [(doc, root, 0)]
    while stack:
        value, node, level = stack.pop()
        t = node[0]
        if t in ("object", "array"):
            if id(value) in seen:
                t = node[0] = "string"
                value = "(shared reference)"
            else:
                seen.add(id(value))
        by_type[t] = by_type.get(t, 0) + 1
        by_level[level] = by_level.get(level, 0) + 1
        depth = max(depth, level)
        if t == "object":
            items = list(value.items())
        elif t == "array":
            items = list(enumerate(value))
        else:
            scalar = value
            if t == "string" and not isinstance(value, str):
                scalar = f"{len(value):,} bytes" if isinstance(value, bytes) else str(value)
            elif t == "string" and len(value) > JSON_MAX_STRING:
                scalar = value[:JSON_MAX_STRING] + "…"
            elif t == "number" and isinstance(value, float) and (
                    value != value or value in (float("inf"), float("-inf"))):
                scalar = str(value)
            node[2] = scalar
            continue
        node[3] = len(items)
        pending = []
        for key, child in items:
            child_node = [kind(child), key, None, 0, []]
            if emitted < max_nodes:
                node[4].append(child_node)
                emitted += 1
            else:
                truncated = True
            pending.append((child, child_node, level + 1))
        # Reversed so the stack pops children in document order; counting
        # carries on past the cap, emitting does not.
        stack.extend(reversed(pending))
    top = len(doc) if isinstance(doc, (dict, list)) else 0
    return {"valid": True, "tree": root, "nodes": sum(by_type.values()),
            "depth": depth, "top": top, "by_type": by_type,
            "by_level": {str(k): v for k, v in by_level.items()},
            "truncated": truncated}


DELIMITED_MAX_BYTES = 16 * 1024 * 1024
DELIMITED_MAX_ROWS = 5000
DELIMITED_MAX_COLS = 200
DELIMITED_MAX_CELL = 500
_DELIMITER_NAMES = {",": "Comma", "\t": "Tab", ";": "Semicolon", "|": "Pipe"}


def table_delimiter(name, sample):
    import csv
    import os
    ext = os.path.splitext(name)[1].lower()
    delimiter = {".tsv": "\t", ".tab": "\t", ".psv": "|"}.get(ext)
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    return delimiter


def table_has_header(sample, rows):
    import csv
    try:
        header = csv.Sniffer().has_header(sample)
    except csv.Error:
        header = False
    if not header and len(rows) > 1:
        # The sniffer only votes on columns whose type it can tell apart;
        # a first row of unique non-numbers over numbers is a header too.
        first = rows[0]
        header = (all(c and not _number(c) for c in first)
                  and any(_number(c) for c in rows[1]))
    return header


def delimited_table(fd: int, name: str) -> dict:
    """CSV/TSV rows plus per-column statistics, for the table view.

    Rows stop at DELIMITED_MAX_ROWS (the count goes on to the end), cells
    are cut at DELIMITED_MAX_CELL, and every statistic is worked out here,
    in the jail, from the rows that were read.
    """
    import csv
    import io

    with _rewound(fd) as fh:
        data = fh.read(DELIMITED_MAX_BYTES + 1)
    clipped = len(data) > DELIMITED_MAX_BYTES
    text = data[:DELIMITED_MAX_BYTES].decode("utf-8-sig", errors="replace")
    if not text.strip():
        raise RuntimeError("empty file")
    sample = text[:65536]
    delimiter = table_delimiter(name, sample)
    csv.field_size_limit(DELIMITED_MAX_BYTES)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows, total = [], 0
    width = 0
    try:
        for row in reader:
            if not row:
                continue
            total += 1
            if len(rows) <= DELIMITED_MAX_ROWS:
                row = [c[:DELIMITED_MAX_CELL] for c in row[:DELIMITED_MAX_COLS]]
                width = max(width, len(row))
                rows.append(row)
    except csv.Error as exc:
        if not rows:
            raise RuntimeError(f"not delimited text: {exc}")
    if not rows:
        raise RuntimeError("no rows")
    header = table_has_header(sample, rows)
    names = rows[0] if header else []
    body = rows[1:] if header else rows
    data_rows = total - (1 if header else 0)
    body = body[:DELIMITED_MAX_ROWS]
    names = [names[i] if i < len(names) and names[i] else f"Column {i + 1}"
             for i in range(width)]
    columns = [_column_stats([r[i] if i < len(r) else "" for r in body])
               for i in range(width)]
    return {"delimiter": _DELIMITER_NAMES.get(delimiter, repr(delimiter)),
            "header": header, "names": names, "rows": body,
            "row_count": data_rows, "truncated": data_rows > len(body) or clipped,
            "columns": columns}


def _number(cell: str):
    cell = cell.strip().replace(",", "") if cell.count(",") and "." in cell else cell.strip()
    if not cell or cell.lower() in ("nan", "inf", "-inf", "infinity"):
        return None
    try:
        return int(cell)
    except ValueError:
        pass
    try:
        return float(cell)
    except ValueError:
        return None


def _date(cell: str):
    import datetime as _dt

    cell = cell.strip()
    if len(cell) < 8 or len(cell) > 32 or not cell[:4].isdigit():
        return None
    try:
        return _dt.datetime.fromisoformat(cell.replace("Z", "+00:00"))
    except ValueError:
        return None


def _column_stats(cells: list) -> dict:
    """Type, range, distinct values and a histogram of one column."""
    filled = [c for c in cells if c.strip()]
    out = {"filled": len(filled), "empty": len(cells) - len(filled),
           "unique": len(set(filled))}
    if not filled:
        out["type"] = "Empty"
        return out
    numbers = [_number(c) for c in filled]
    if all(n is not None for n in numbers):
        is_int = all(isinstance(n, int) for n in numbers)
        out["type"] = "Integer" if is_int else "Decimal"
        values = [float(n) for n in numbers]
        out["min"], out["max"] = min(numbers), max(numbers)
        out["mean"] = sum(values) / len(values)
        out["hist"] = _histogram(values)
        return out
    dates = [_date(c) for c in filled]
    if all(d is not None for d in dates):
        out["type"] = "Date"
        lo, hi = min(dates, key=lambda d: d.timestamp() if d.tzinfo else d.toordinal()), \
            max(dates, key=lambda d: d.timestamp() if d.tzinfo else d.toordinal())
        out["min"], out["max"] = lo.isoformat()[:19], hi.isoformat()[:19]
        out["hist"] = _histogram([d.toordinal() + d.hour / 24 for d in dates])
        return out
    lowered = {c.strip().lower() for c in filled}
    if lowered <= {"true", "false", "yes", "no", "0", "1"} and len(lowered) <= 2:
        out["type"] = "Boolean"
    else:
        out["type"] = "Text"
    from collections import Counter
    common = Counter(filled).most_common(8)
    out["top"] = [[value[:60], count] for value, count in common]
    lengths = [len(c) for c in filled]
    out["min_len"], out["max_len"] = min(lengths), max(lengths)
    return out


def _histogram(values: list, bins: int = 14) -> list:
    lo, hi = min(values), max(values)
    if hi == lo:
        return [len(values)]
    counts = [0] * bins
    span = hi - lo
    for v in values:
        counts[min(int((v - lo) / span * bins), bins - 1)] += 1
    return counts


FFPROBE = "/usr/bin/ffprobe"


def probe_media(fd: int, name: str = "") -> dict:
    """Streams, chapters and container facts of a media file, via ffprobe.

    ffprobe reads the file through /dev/fd like the archive listers do, and
    its JSON is cut down here to the fields the tracks view shows, so the
    daemon never holds more than a few kilobytes of somebody else's tags.
    """
    import json
    import os
    import subprocess

    if not os.path.exists(FFPROBE):
        raise RuntimeError("ffprobe is not installed")
    os.lseek(fd, 0, os.SEEK_SET)
    proc = subprocess.run(
        [FFPROBE, "-v", "error", "-print_format", "json", "-show_format",
         "-show_streams", "-show_chapters", "/dev/fd/%d" % fd],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=(fd,),
        timeout=15,
    )
    if proc.returncode != 0 or not proc.stdout:
        reason = proc.stderr.decode("utf-8", "replace").strip()[-300:]
        raise RuntimeError("ffprobe could not read this file"
                           + (f": {reason}" if reason else ""))
    raw = json.loads(proc.stdout[:8 * 1024 * 1024])

    def text(value, limit=200):
        return str(value)[:limit] if value not in (None, "") else None

    def num(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    streams = []
    for st in (raw.get("streams") or [])[:64]:
        tags = st.get("tags") or {}
        disp = st.get("disposition") or {}
        rate = None
        fr = st.get("avg_frame_rate") or st.get("r_frame_rate")
        if isinstance(fr, str) and "/" in fr:
            a, _, b = fr.partition("/")
            if num(a) and num(b):
                rate = round(num(a) / num(b), 3)
        streams.append({
            "index": st.get("index"),
            "type": text(st.get("codec_type"), 20),
            "codec": text(st.get("codec_long_name") or st.get("codec_name"), 80),
            "codec_id": text(st.get("codec_name"), 40),
            "profile": text(st.get("profile"), 60),
            "language": text(tags.get("language"), 20),
            "title": text(tags.get("title"), 120),
            "width": st.get("width"), "height": st.get("height"),
            "fps": rate,
            "pix_fmt": text(st.get("pix_fmt"), 30),
            "bits": st.get("bits_per_raw_sample") or st.get("bits_per_sample"),
            "color_transfer": text(st.get("color_transfer"), 30),
            "color_primaries": text(st.get("color_primaries"), 30),
            "color_space": text(st.get("color_space"), 30),
            "channels": st.get("channels"),
            "layout": text(st.get("channel_layout"), 40),
            "sample_rate": text(st.get("sample_rate"), 12),
            "bit_rate": text(st.get("bit_rate"), 20),
            "default": bool(disp.get("default")),
            "forced": bool(disp.get("forced")),
            "hearing_impaired": bool(disp.get("hearing_impaired")),
            "commentary": bool(disp.get("comment")),
            "attached_pic": bool(disp.get("attached_pic")),
            "filename": text(tags.get("filename"), 120),
            "mimetype": text(tags.get("mimetype"), 60),
        })
    fmt = raw.get("format") or {}
    formats = (fmt.get("format_name") or "").split(",")
    container = fmt.get("format_long_name") or fmt.get("format_name")
    if "mov" in formats and "mp4" in formats:
        # FFmpeg uses one demuxer name for the entire ISO media family.
        brand = (fmt.get("tags") or {}).get("major_brand", "").strip().lower()
        ext = os.path.splitext(name)[1].lower()
        if brand == "qt":
            container = "MOV"
        elif brand.startswith(("3gp", "3g2")):
            container = brand[:3].upper()
        elif brand in ("m4a", "m4b", "m4v"):
            container = brand.upper()
        elif ext in (".m4a", ".m4b", ".m4v", ".3gp", ".3g2", ".mj2") or (ext == ".mov" and not brand):
            container = ext[1:].upper()
        else:
            container = "MP4"
    elif "matroska" in formats:
        container = "WebM" if name.lower().endswith(".webm") else "Matroska"
    elif "mp3" in formats:
        container = "MP2" if any(s["codec_id"] == "mp2" for s in streams) else "MP3"
    # Combine format tags and the first audio stream's tags (Vorbis/Opus put
    # metadata on the stream rather than the container), normalizing keys.
    merged = {}
    for st in raw.get("streams") or []:
        if st.get("codec_type") == "audio":
            for k, v in (st.get("tags") or {}).items():
                if v not in (None, ""):
                    merged.setdefault(str(k).lower(), str(v))
            break
    for k, v in (fmt.get("tags") or {}).items():
        if v not in (None, ""):
            merged[str(k).lower()] = str(v)

    def tag(*keys, limit=200):
        for k in keys:
            if merged.get(k):
                return text(merged[k], limit)
        return None

    chapters = [
        {"start": num(c.get("start_time")), "end": num(c.get("end_time")),
         "title": text((c.get("tags") or {}).get("title"), 120)}
        for c in (raw.get("chapters") or [])[:200]
    ]
    return {
        "streams": streams, "chapters": chapters,
        "format": text(container, 80),
        "format_name": text(fmt.get("format_name"), 60),
        "duration": num(fmt.get("duration")),
        "bit_rate": text(fmt.get("bit_rate"), 20),
        "title": tag("title"),
        "artist": tag("artist", "album_artist", "albumartist"),
        "album_artist": tag("album_artist", "albumartist"),
        "album": tag("album"),
        "track": tag("track", "tracknumber"),
        "disc": tag("disc", "discnumber"),
        "date": tag("date", "year", "creation_time"),
        "genre": tag("genre"),
        "composer": tag("composer"),
        "publisher": tag("publisher", "label", "organization"),
        "bpm": tag("bpm", "tbpm"),
        "key": tag("initial_key", "initialkey", "tkey", "key"),
        "lyrics": tag("lyrics", "unsyncedlyrics", "uslt",
                      *(key for key in merged if key.startswith(("lyrics-", "lyrics:"))), limit=65536),
        "replaygain": tag("replaygain_track_gain"),
        "encoder": tag("encoder", "encoded_by"),
        "comment": tag("comment", "description", limit=300),
    }


FOLDER_THUMB_MAX_BYTES = 128 * 1024 * 1024
FOLDER_THUMB_MAX = 240


def image_metadata(fd: int, name: str) -> dict:
    """Image dimensions, colour space and EXIF metadata, read in the jail."""
    import os
    from PySide6.QtCore import QFile, QIODevice
    from PySide6.QtGui import QImageReader

    out = {"format": os.path.splitext(name)[1].lstrip(".").upper() or "Image"}
    try:
        from PIL import ExifTags, Image
        with _rewound(fd) as fh:
            with Image.open(fh) as im:
                w, h = im.size
                out["width"] = w
                out["height"] = h
                out["format"] = im.format or out["format"]
                out["mode"] = im.mode
                out["alpha"] = im.mode in ("RGBA", "LA", "PA") or (
                    "transparency" in im.info)
                frames = getattr(im, "n_frames", 1)
                if frames > 1:
                    out["frames"] = frames
                dpi = im.info.get("dpi")
                if isinstance(dpi, (tuple, list)) and len(dpi) >= 2:
                    rx, ry = round(float(dpi[0])), round(float(dpi[1]))
                    if rx > 0 and ry > 0:
                        out["dpi"] = f"{rx} × {ry}" if rx != ry else f"{rx}"
                if "icc_profile" in im.info:
                    out["icc"] = "Embedded"
                    try:
                        import io
                        from PIL import ImageCms
                        prof = ImageCms.ImageCmsProfile(
                            io.BytesIO(im.info["icc_profile"]))
                        desc = ImageCms.getProfileDescription(prof).strip()
                        if desc:
                            out["icc"] = desc[:80]
                    except Exception:
                        pass
                exif = im.getexif()
                if exif:
                    tags = {}
                    for k, v in exif.items():
                        tag = ExifTags.TAGS.get(k, k)
                        tags[tag] = v
                    for ifd_id in (0x8769,):
                        try:
                            for k, v in exif.get_ifd(ifd_id).items():
                                tags[ExifTags.TAGS.get(k, k)] = v
                        except Exception:
                            pass
                    from image_tools import exif_tags
                    out["tags"] = exif_tags(tags)
                    if tags.get("Make") or tags.get("Model"):
                        make = str(tags.get("Make", "")).strip()
                        model = str(tags.get("Model", "")).strip()
                        cam = model if make.lower() in model.lower() else f"{make} {model}".strip()
                        if cam:
                            out["camera"] = cam[:80]
                    if tags.get("LensModel"):
                        out["lens"] = str(tags["LensModel"]).strip()[:80]
                    dt = tags.get("DateTimeOriginal") or tags.get("DateTime")
                    if dt:
                        out["taken"] = str(dt).strip()[:40]
                    exp = tags.get("ExposureTime")
                    if exp is not None:
                        try:
                            val = float(exp)
                            if 0 < val < 1:
                                out["exposure"] = f"1/{round(1 / val)} s"
                            elif val > 0:
                                out["exposure"] = f"{val:g} s"
                        except (TypeError, ValueError, ZeroDivisionError):
                            pass
                    fn = tags.get("FNumber")
                    if fn is not None:
                        try:
                            out["aperture"] = f"f/{float(fn):g}"
                        except (TypeError, ValueError):
                            pass
                    iso = tags.get("ISOSpeedRatings") or tags.get("PhotographicSensitivity")
                    if iso is not None:
                        if isinstance(iso, (tuple, list)) and iso:
                            iso = iso[0]
                        out["iso"] = str(iso)[:20]
                    fl = tags.get("FocalLength")
                    if fl is not None:
                        try:
                            out["focal"] = f"{float(fl):g} mm"
                        except (TypeError, ValueError):
                            pass
                    if tags.get("Software"):
                        out["software"] = str(tags["Software"]).strip()[:80]
                    if tags.get("Artist"):
                        out["artist"] = str(tags["Artist"]).strip()[:80]
                    if tags.get("Copyright"):
                        out["copyright"] = str(tags["Copyright"]).strip()[:100]
                    try:
                        gps = exif.get_ifd(0x8825)
                        if gps and 2 in gps and 4 in gps:
                            def dms(vals, ref):
                                d, m, s = [float(x) for x in vals]
                                deg = d + m / 60.0 + s / 3600.0
                                return f"{deg:.4f}° {ref}"
                            lat = dms(gps[2], gps.get(1, "N"))
                            lon = dms(gps[4], gps.get(3, "E"))
                            out["gps"] = f"{lat}, {lon}"
                    except Exception:
                        pass
                return out
    except Exception:
        pass

    os.lseek(fd, 0, os.SEEK_SET)
    src = QFile()
    if src.open(fd, QIODevice.OpenModeFlag.ReadOnly):
        reader = QImageReader(src)
        reader.setAutoTransform(True)
        sz = reader.size()
        if sz.isValid():
            out["width"] = sz.width()
            out["height"] = sz.height()
        fmt = bytes(reader.format()).decode("ascii", "ignore").upper()
        if fmt:
            out["format"] = fmt
        src.close()
    return out


def folder_thumbs(dir_fd: int, names: list, size: int, quality=JPEG_QUALITY):
    """Yield an encoded thumbnail (or None) for each name in a folder.

    The worker is given the folder as a descriptor and nothing else, so it
    reaches each file relative to that descriptor: a name with a slash in
    it, a symlink, or anything that is not a regular file is refused rather
    than followed out of the folder the user is looking at.
    """
    import os
    import stat

    from PySide6.QtCore import QFile, QIODevice

    size = min(max(int(size), 32), 512)
    for name in list(names)[:FOLDER_THUMB_MAX]:
        if (not isinstance(name, str) or "/" in name or "\0" in name
                or name in ("", ".", "..")):
            yield None
            continue
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                         | os.O_CLOEXEC, dir_fd=dir_fd)
        except OSError:
            yield None
            continue
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > FOLDER_THUMB_MAX_BYTES:
                yield None
                continue
            src = QFile()
            if not src.open(fd, QIODevice.OpenModeFlag.ReadOnly):
                yield None
                continue
            try:
                img, _orig = decode_image(src, size, size)
                yield encode_cached(img, quality)
            except Exception:  # one bad file must not end the batch
                yield None
            finally:
                src.close()
        finally:
            os.close(fd)


def _parse_listing(tool: str, data: bytes) -> list:
    """[(name, size or None, is_dir)] out of a lister's stdout.

    7z's -slt records are locale-independent key = value blocks, so they
    give sizes and folder flags too; bsdtar and unrar give names only, and
    a trailing slash is the one folder hint those carry.
    """
    text = data.decode("utf-8", errors="replace")
    if tool.endswith("7z"):
        out, record = [], {}

        def number(key):
            try:
                return int(record.get(key, ""))
            except ValueError:
                return None

        def flush():
            name = record.get("Path")
            if name:
                folder = record.get("Folder") == "+" or (
                    "D" in record.get("Attributes", "")[:1])
                out.append((name, number("Size"), int(folder),
                            number("Packed Size"),
                            int(record.get("Encrypted") == "+")))

        # The archive's own record comes first, between "--" and a row of
        # dashes; entries follow. Without the -ba flag that hides it, so it
        # is read here for the format and skipped for the listing.
        lines = text.splitlines()
        if "----------" in lines:
            lines = lines[lines.index("----------") + 1:]
        for line in lines:
            if not line.strip():
                flush()
                record = {}
                continue
            key, sep, value = line.partition(" = ")
            if sep:
                record[key.strip()] = value.strip()
        flush()
        return out
    return [(line, None, int(line.endswith("/")), None, 0)
            for line in text.splitlines() if line.strip()]


_ZIP_METHODS = {0: "Stored", 8: "Deflate", 9: "Deflate64", 12: "BZip2",
                14: "LZMA", 93: "Zstandard", 95: "XZ", 98: "PPMd", 99: "AES"}


def _7z_archive_info(data: bytes) -> dict:
    """Format and method from the archive record 7z -slt prints."""
    out = {}
    lines = data.decode("utf-8", "replace").splitlines()
    if "----------" in lines:
        lines = lines[:lines.index("----------")]
    for line in lines:
        key, sep, value = line.partition(" = ")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "Type" and "format" not in out:
            out["format"] = value.upper()
        elif key == "Method" and value and "method" not in out:
            out["method"] = value
        elif key == "Solid" and value == "+":
            out["solid"] = True
    return out


def _legacy_output(fh, kind):
    """Text-only last resort for OLE documents, inside the worker jail."""
    import subprocess
    import tempfile

    command = {".doc": "catdoc", ".ppt": "catppt", ".xls": "xls2csv"}[kind]
    with tempfile.TemporaryDirectory(prefix="qv-legacy-") as tmp:
        src = _stage_office(fh, kind, tmp)
        args = ["/usr/bin/" + command, "-d", "utf-8"]
        if kind == ".xls":
            args.extend(["-b", "\f", "-c", ","])
        with tempfile.TemporaryFile() as out:
            subprocess.run([*args, src], cwd=tmp, timeout=4, check=True,
                           env={"HOME": tmp, "PATH": "/usr/bin:/bin"},
                           stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL)
            out.seek(0)
            return out.read(4 * 1024 * 1024).decode("utf-8", "replace")


def _legacy_sheets(fh):
    import csv
    import io

    sheets = []
    data = _legacy_output(fh, ".xls")
    for index, text in enumerate(data.split("\f", SHEET_MAX_SHEETS + 1)[:SHEET_MAX_SHEETS + 1]):
        grid, clipped = {}, False
        for row, cells in enumerate(csv.reader(io.StringIO(text)), 1):
            if row > SHEET_MAX_ROWS:
                clipped = True
                break
            clipped |= len(cells) > SHEET_MAX_COLS
            for col, value in enumerate(cells[:SHEET_MAX_COLS]):
                if value:
                    clipped |= len(value) > SHEET_MAX_CELL_CHARS
                    grid[row, col] = value[:SHEET_MAX_CELL_CHARS]
        if grid:
            sheets.append(_sheet_payload(f"Sheet {index + 1}", grid, clipped))
    return sheets


def office_preview(fd: int, name: str, limit: int, engine="builtin") -> dict:
    """Preview an OOXML or ODF document without an office suite.

    Decode the embedded thumbnail here so only pixels and extracted text
    reach the daemon.
    """
    import zipfile

    out = {"kind": "empty", "image_b64": None, "text": "", "truncated": False}
    with _rewound(fd) as fh:
        if not zipfile.is_zipfile(fh):
            if engine != "builtin":
                kind = _office_suite_kind(fh)
                if kind in (".doc", ".ppt"):
                    text = _legacy_output(fh, kind)
                    if text.strip():
                        out.update(kind="text", text=text[:limit], truncated=len(text) > limit)
                        return out
            raise RuntimeError("not an office document (no zip container)")
        fh.seek(0)
        with zipfile.ZipFile(fh) as zf:
            names = set(zf.namelist())
            thumb = _embedded_thumbnail(zf, names)
            if thumb is not None:
                import base64

                pixels, geometry = raw_frame(thumb)
                out.update(geometry, kind="image", image_b64=base64.b64encode(pixels).decode("ascii"))
            text = _office_text(zf, names, limit)
            if text:
                out["text"] = text[:limit]
                out["truncated"] = len(text) > limit
                if out["kind"] != "image":
                    out["kind"] = "text"
    if out["kind"] == "empty":
        raise RuntimeError("nothing previewable in this document")
    return out


def _embedded_thumbnail(zf, names):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    for member, kind in (
        ("docProps/thumbnail.jpeg", "jpeg"),
        ("docProps/thumbnail.jpg", "jpeg"),
        ("docProps/thumbnail.png", "png"),
        ("Thumbnails/thumbnail.png", "png"),
    ):
        if member not in names:
            continue
        info = zf.getinfo(member)
        if info.file_size > OFFICE_MAX_THUMB_BYTES:
            continue
        with zf.open(member) as fh:
            img = QImage.fromData(fh.read(OFFICE_MAX_THUMB_BYTES), kind)
        if img.isNull():
            continue
        if max(img.width(), img.height()) > 1024:
            img = img.scaled(1024, 1024, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return img
    return None


def _member_xml(zf, member: str):
    """Parse one zip member as XML, bounded, with entities left unresolved."""
    from xml.etree import ElementTree as ET

    info = zf.getinfo(member)
    if info.file_size > OFFICE_MAX_MEMBER_BYTES:
        raise RuntimeError("%s is implausibly large" % member)
    with zf.open(member) as fh:
        data = fh.read(OFFICE_MAX_MEMBER_BYTES)
    # ET's parser does not expand external entities and caps internal ones,
    # so a billion-laughs document fails here rather than eating the worker.
    return ET.fromstring(data)


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
SS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
ODF_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def _office_text(zf, names, limit: int) -> str:
    if "word/document.xml" in names:
        root = _member_xml(zf, "word/document.xml")
        return "\n".join(
            "".join(node.text or "" for node in para.iter(W + "t"))
            for para in root.iter(W + "p")
        )
    if any(n.startswith("ppt/slides/slide") for n in names):
        slides = sorted(
            n for n in names
            if n.startswith("ppt/slides/slide") and n.endswith(".xml")
        )
        chunks, size = [], 0
        for i, slide in enumerate(slides, 1):
            root = _member_xml(zf, slide)
            body = " ".join(
                node.text or "" for node in root.iter(A + "t")
            ).strip()
            chunks.append("—— slide %d ——\n%s" % (i, body))
            size += len(chunks[-1])
            if size > limit:
                break
        return "\n\n".join(chunks)
    if "xl/workbook.xml" in names:
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = _member_xml(zf, "xl/sharedStrings.xml")
            shared = [
                "".join(node.text or "" for node in item.iter(SS + "t"))
                for item in root.iter(SS + "si")
            ]
        sheets = sorted(
            n for n in names
            if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        rows, size = [], 0
        for sheet in sheets:
            root = _member_xml(zf, sheet)
            for row in root.iter(SS + "row"):
                cells = []
                for cell in row.iter(SS + "c"):
                    value = cell.find(SS + "v")
                    if value is None or value.text is None:
                        cells.append("")
                    elif cell.get("t") == "s":
                        # A shared-string cell should hold an integer index;
                        # a malformed one must cost that cell, not the whole
                        # document's preview.
                        try:
                            index = int(value.text)
                        except ValueError:
                            cells.append("")
                            continue
                        cells.append(
                            shared[index] if 0 <= index < len(shared) else ""
                        )
                    else:
                        cells.append(value.text)
                rows.append("\t".join(cells))
                size += len(rows[-1])
                if size > limit:
                    return "\n".join(rows)
        return "\n".join(rows)
    if "content.xml" in names:  # ODF
        root = _member_xml(zf, "content.xml")
        return "\n".join(
            "".join(node.itertext()).strip()
            for node in root.iter() if node.tag in (ODF_TEXT + "p", ODF_TEXT + "h")
        )
    return ""


def _sheet_info(zf, names):
    """Inspect stored formulas and chart references, never evaluate cells."""
    formulas, charts = [], []
    chart_ns = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
    for title, member in _xlsx_entries(zf, names)[:SHEET_MAX_SHEETS]:
        root = _member_xml(zf, member)
        for cell in root.iter(SS + "c"):
            formula = cell.findtext(SS + "f")
            if formula:
                formulas.append(f"{title[:64]}!{cell.get('r', '')[:20]}   ={formula[:512]}")
            if len(formulas) >= 1000:
                break
        if len(formulas) >= 1000:
            break
    for name in sorted(names):
        if name.startswith("xl/charts/chart") and name.endswith(".xml"):
            root = _member_xml(zf, name)
            title = " ".join(t.text or "" for t in root.iter(A + "t"))
            refs = [t.text[:120] for t in root.iter(chart_ns + "f") if t.text]
            charts.append((title[:160] or f"Chart {len(charts) + 1}")
                          + "\n" + "\n".join(refs[:20]))
            if len(charts) >= 100:
                break
    return {"Formulas": "\n".join(formulas), "Charts": "\n\n".join(charts)}


def _document_info(zf, names, limit):
    outline = []
    if "word/document.xml" in names:
        root = _member_xml(zf, "word/document.xml")
        for para in root.iter(W + "p"):
            style = para.find(W + "pPr/" + W + "pStyle")
            if style is None:
                continue
            name = style.get(W + "val", "").lower()
            if name.startswith(("heading", "title")):
                outline.append("".join(t.text or "" for t in para.iter(W + "t")))
    elif "content.xml" in names:
        root = _member_xml(zf, "content.xml")
        outline = ["".join(h.itertext()) for h in root.iter(ODF_TEXT + "h")]
    return {"Outline": "\n".join(outline)[:limit],
            "Text": _office_text(zf, names, limit)[:limit]}


def office_info(fd: int, engine: str) -> dict:
    """On-demand plain text for a separate view, independent of page rendering."""
    import json
    import tempfile
    import zipfile

    limit = 256 * 1024
    with _rewound(fd) as fh, tempfile.TemporaryDirectory(prefix="qv-info-") as tmp:
        kind = _office_suite_kind(fh, packages=True)
        if kind in (".deckcraft", ".ppt", ".pptx") and engine == "deckcraft":
            path = _craft_convert(fh, kind, engine, "info", tmp)
            with open(path, encoding="utf-8") as fp:
                slides = json.loads(fp.read(4 * 1024 * 1024))["slides"][:500]
            return {"Notes": "\n\n".join(
                f"{i}   {slide.get('title') or 'Slide'}\n{slide['notes']}"
                for i, slide in enumerate(slides, 1) if slide.get("notes"))[:limit]}
        if kind in (".xls", ".xlsb") and engine == "gridcraft":
            path = _craft_convert(fh, kind, engine, "xlsx", tmp)
            with zipfile.ZipFile(path) as zf:
                return _sheet_info(zf, set(zf.namelist()))
        if kind in (".rtf", ".doc") and engine == "wordcraft":
            path = _craft_convert(fh, kind, engine, "md", tmp)
            with open(path, encoding="utf-8", errors="replace") as fp:
                body = fp.read(limit)
            return {"Text": body, "Outline": "\n".join(
                line.lstrip("# ") for line in body.splitlines() if line.startswith("#"))}
        with zipfile.ZipFile(fh) as zf:
            names = set(zf.namelist())
            if kind == ".xlsx":
                return _sheet_info(zf, names)
            return _document_info(zf, names, limit)


def office_pages(fd: int, name: str, page_w: int, max_pages: int, start: int = 0,
                 engine: str = "libreoffice", scale: float = 1.0):
    """Yield (page_count, png_bytes) for an office document, as page images.

    Try the selected Craft reader, then LibreOffice if available.
    The built-in path never starts a converter. When no page can be
    rendered the worker falls back to the embedded thumbnail and text.
    """
    import sys

    for reader in _office_readers(engine):
        sent = False
        try:
            for item in _pages_via_office_suite(fd, page_w, max_pages, start,
                                                scale, reader):
                sent = True
                yield item
            if sent:
                return
        except Exception as exc:
            if sent:
                raise  # pages already out: a fallback would repeat them
            print("office reader %s: %s" % (reader, exc), file=sys.stderr)
    yield from _pages_via_qtextdocument(fd, name, page_w, max_pages, start,
                                        scale)


# Only the distro's own LibreOffice: the jail binds /usr and nothing else,
# so a Flatpak or AppImage copy could not run in here even if it were found.
OFFICE_SUITES = (
    "/usr/bin/soffice",
    "/usr/lib/libreoffice/program/soffice",
    "/usr/lib64/libreoffice/program/soffice",
)
# Inside the daemon's 20 s inactivity watchdog, with room left over for the
# built-in layout to run when this gives up.
OFFICE_SUITE_TIMEOUT = 12
OFFICE_SUITE_MAX_BYTES = 64 * 1024 * 1024


def office_suite() -> str:
    """Path of a LibreOffice the jail can run, or "" when there is none.

    Also asked by the daemon, whose office cache key changes with the answer:
    installing or removing LibreOffice must not leave pages from the other
    engine on screen.
    """
    import os

    for path in OFFICE_SUITES:
        if os.access(path, os.X_OK):
            return path
    return ""


# ODF packages name their type in a "mimetype" member.
_ODF_SUITE_KINDS = {
    b"application/vnd.oasis.opendocument.text": ".odt",
    b"application/vnd.oasis.opendocument.presentation": ".odp",
}
# The legacy binary formats share one container, the OLE2 compound file,
# and differ in the name of the main stream inside it. "Book" is Excel 5/95.
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_OLE_SUITE_KINDS = (
    ("WordDocument", ".doc"),
    ("PowerPoint Document", ".ppt"),
    ("Workbook", ".xls"),
    ("Book", ".xls"),
)


def _office_suite_kind(fh, *, packages=False) -> str:
    """Choose a safe staging extension from content, never a user filename.

    The ordinary path leaves modern workbooks to the grid. Converters
    and metadata readers also handle workbook and DeckCraft packages.
    """
    import zipfile

    fh.seek(0)  # is_zipfile leaves the position at the end before 3.13
    head = fh.read(8)
    fh.seek(0)
    if head[:5] == b"{\\rtf":
        return ".rtf"
    if head == _OLE_MAGIC:
        return _ole_kind(fh.read(OFFICE_SUITE_MAX_BYTES))
    if not zipfile.is_zipfile(fh):
        return ""
    fh.seek(0)
    with zipfile.ZipFile(fh) as zf:
        names = set(zf.namelist())
        if "word/document.xml" in names:
            return ".docx"
        if "ppt/presentation.xml" in names:
            return ".pptx"
        if packages:
            if "xl/workbook.xml" in names:
                return ".xlsx"
            if "xl/workbook.bin" in names:
                return ".xlsb"
        if "mimetype" in names:
            with zf.open("mimetype") as m:
                mime = m.read(64).strip()
            if packages:
                if mime == b"application/vnd.storyteller.deckcraft+zip":
                    return ".deckcraft"
                if mime == b"application/vnd.oasis.opendocument.spreadsheet":
                    return ".ods"
            return _ODF_SUITE_KINDS.get(mime, "")
    return ""


def _ole_kind(data: bytes) -> str:
    """Which legacy format an OLE2 compound file holds, from its directory.

    A directory entry is 128 bytes, aligned to 128 in the file: the name in
    UTF-16, zero-padded, with its byte length (terminator included) at
    offset 64. Requiring all three keeps a stream name that merely occurs in
    the document's text — "PowerPoint Document" typed into a Word file —
    from deciding the format.
    """
    import struct

    for name, kind in _OLE_SUITE_KINDS:
        needle = name.encode("utf-16-le") + b"\0\0"
        size = struct.pack("<H", len(needle))
        at = data.find(needle)
        while at != -1:
            if at % 128 == 0 and data[at + 64:at + 66] == size:
                return kind
            at = data.find(needle, at + 1)
    return ""


_CRAFT_INPUTS = {
    "deckcraft": (".deckcraft", ".pptx", ".ppt"),
    "wordcraft": (".docx", ".doc", ".rtf", ".odt"),
    "gridcraft": (".xls", ".xlsx", ".xlsb", ".ods"),
}


def _office_readers(engine):
    if engine in _CRAFT_INPUTS:
        yield engine
    if engine != "builtin" and office_suite():
        yield "libreoffice"


def _stage_office(fh, kind, tmp):
    import os

    src = os.path.join(tmp, "doc" + kind)
    fh.seek(0)
    with open(src, "wb") as out:
        data = fh.read(OFFICE_SUITE_MAX_BYTES + 1)
        if len(data) > OFFICE_SUITE_MAX_BYTES:
            raise RuntimeError("too large for the office suite")
        out.write(data)
    return src


def _craft_convert(fh, kind, engine, target, tmp):
    """Only worker-selected formats and commands, in the jail's tmpfs."""
    import os
    import subprocess

    if kind not in _CRAFT_INPUTS.get(engine, ()) or target not in ("pdf", "xlsx", "md", "info"):
        raise RuntimeError("unsupported Craft document")
    src = _stage_office(fh, kind, tmp)
    result = os.path.join(tmp, "preview." + target)
    cli = "/usr/bin/" + engine + "-cli"
    args = [cli, "convert", src, result]
    with open(result if target == "info" else os.devnull, "wb") as out:
        if target == "info":
            args = [cli, "info", src]
        subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out,
                       stderr=subprocess.DEVNULL, timeout=6, check=True,
                       cwd=tmp, env={"HOME": tmp, "PATH": "/usr/bin:/bin",
                                     "LANG": "C.UTF-8"})
    if not 0 < os.path.getsize(result) <= OFFICE_SUITE_MAX_BYTES:
        raise RuntimeError("invalid Craft output")
    return result


def _office_convert(fh, kind, reader, target, tmp):
    if reader == "libreoffice":
        if not kind or kind == ".deckcraft":
            raise RuntimeError("unsupported LibreOffice document")
        return _suite_convert(fh, kind, target, tmp)
    return _craft_convert(fh, kind, reader, target, tmp)


def _pages_via_office_suite(fd: int, page_w: int, max_pages: int, start: int = 0,
                            scale: float = 1.0, reader="libreoffice"):
    import tempfile

    with _rewound(fd) as fh:
        kind = _office_suite_kind(fh, packages=True)
        with tempfile.TemporaryDirectory(prefix="qv-office-") as tmp:
            pdf = _office_convert(fh, kind, reader, "pdf", tmp)
            yield from render_pdf(pdf, page_w, max_pages, start, scale)


def _suite_convert(fh, kind: str, target: str, tmp: str) -> str:
    """Convert fh with LibreOffice to target, in tmp; the output's path.

    tmp is a private temporary directory in the jail's tmpfs, which the
    caller removes: it holds a copy of the document (LibreOffice wants a
    path; the jail has only a descriptor), a throwaway user profile, and
    the output. Nothing outlives the worker, and the jail has no network
    for a linked image to be fetched over.
    """
    import os
    import signal
    import subprocess

    soffice = office_suite()
    if not soffice:
        raise RuntimeError("no office suite")
    src = _stage_office(fh, kind, tmp)
    # Its own session, so a timeout can take down the whole tree:
    # soffice is a launcher that forks soffice.bin, and killing only
    # the launcher leaves the converter running.
    proc = subprocess.Popen(
        [soffice, "--headless", "--norestore", "--nologo",
         "--nolockcheck", "--nodefault",
         "-env:UserInstallation=file://" + tmp + "/profile",
         "--convert-to", target, "--outdir", tmp, src],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env={"HOME": tmp, "PATH": "/usr/bin:/bin",
             "SAL_USE_VCLPLUGIN": "svp"},
        start_new_session=True,
    )
    try:
        _out, err = proc.communicate(timeout=OFFICE_SUITE_TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()  # reaps it and closes the stderr pipe
        raise RuntimeError("timed out after %d s" % OFFICE_SUITE_TIMEOUT)
    result = os.path.join(tmp, "doc." + target)
    if not os.path.isfile(result):
        tail = err.decode("utf-8", "replace").strip()[-200:]
        raise RuntimeError("no %s produced (exit %s) %s"
                           % (target.upper(), proc.returncode, tail))
    return result


def _pages_via_qtextdocument(fd: int, name: str, page_w: int, max_pages: int,
                             start: int = 0, scale: float = 1.0):
    import zipfile

    from PySide6.QtCore import QSizeF, QUrl
    from PySide6.QtGui import QImage, QTextDocument

    page_h = int(page_w * PAGE_RATIO)
    with _rewound(fd) as fh:
        if not zipfile.is_zipfile(fh):
            raise RuntimeError("not an office document")
        fh.seek(0)
        with zipfile.ZipFile(fh) as zf:
            names = set(zf.namelist())
            body, images = _office_html(zf, names, page_w)
            if not body:
                raise RuntimeError("no layout for this document type")

            doc = QTextDocument()
            doc.setDocumentMargin(page_w * 0.06)
            for key, data in images.items():
                img = QImage.fromData(data)
                if not img.isNull():
                    doc.addResource(
                        QTextDocument.ResourceType.ImageResource,
                        QUrl(key), img,
                    )
            doc.setHtml(body)
            doc.setPageSize(QSizeF(page_w, page_h))
            count = min(doc.pageCount(), max_pages)
            yield from _document_pages(doc, page_w, page_h, count, start,
                                       scale=scale)


def _document_pages(doc, page_w: int, page_h: int, count: int, start: int,
                    background: str = "#ffffff", scale: float = 1.0,
                    last_h: int = None, page_count: int = None,
                    chunks: dict = None):
    """Yield (count, png) for a laid-out QTextDocument, page by page.

    Shared by the office and EPUB paths: both end up with one long document
    that is sliced into page-sized images here, so a book and a report are
    cut, painted and counted by the same code.
    """
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QPainter

    colour = QColor(background)
    if not colour.isValid():
        colour = QColor("#ffffff")
    # The layout stays at page_w — that is what the headings, chapters and
    # search positions are measured in — and only the painting is scaled,
    # so a 1.5x screen gets the same page with 1.5x the pixels.
    sw, sh, used = _scaled_px(page_w, page_h, scale)
    for index in range(max(start, 0), count):
        # A continuous document (Markdown) ends on a short tile rather than
        # padding the last one out to a full page of empty background.
        tile_h = page_h
        if last_h is not None and index == count - 1:
            tile_h = max(1, min(last_h, page_h))
        tile_sh = max(1, round(sh * tile_h / page_h))
        page = QImage(sw, tile_sh, QImage.Format.Format_RGB32)
        page.fill(colour)
        painter = QPainter(page)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.scale(sw / page_w, sh / page_h)
        painter.translate(0, -index * page_h)
        painter.setClipRect(QRectF(0, index * page_h, page_w, tile_h))
        doc.drawContents(painter, QRectF(0, index * page_h, page_w, tile_h))
        painter.end()
        page.setText("QuickView:PageCount",
                     str(page_count if page_count is not None else doc.pageCount()))
        for key, value in (chunks or {}).items():
            page.setText(key, value)
        page.setText("QuickView:Scale", "%.4f" % used)
        yield count, _encode(page)


def _office_html(zf, names, page_w: int = 900) -> tuple:
    """(html, images) for the document types QTextDocument can lay out."""
    if "word/document.xml" in names:
        return _docx_html(zf, names, page_w)
    if "xl/workbook.xml" in names:
        return _xlsx_html(zf, names), {}
    if "content.xml" in names and "styles.xml" in names and not _odf_deck(zf, names):
        return _odf_html(zf, names)
    return "", {}  # slide decks land here: nothing to lay out, only a thumbnail


def _odf_deck(zf, names) -> bool:
    """An ODF presentation or drawing: frames on a canvas, not running text.

    Read as text it comes out as every text box in a column, which looks
    like a broken document; its embedded thumbnail looks like the deck.
    """
    if "mimetype" not in names:
        return False
    with zf.open("mimetype") as m:
        kind = m.read(64).strip()
    return kind.startswith((b"application/vnd.oasis.opendocument.presentation",
                            b"application/vnd.oasis.opendocument.graphics"))


_HTML_HEAD = (
    "<body style='font-family:serif; font-size:11pt; color:#111;'>"
)


def _escape(text: str) -> str:
    import html

    return html.escape(text or "")


# The built-in .docx layout: what a machine without LibreOffice sees. It is
# an approximation by design — QTextDocument has no floats, no text wrap, no
# headers and no EMF — so the aim is the things it *can* show faithfully:
# image sizes, alignment, indents, run formatting and page breaks.
_DOCX_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_DOCX_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_DOCX_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_DOCX_V = "{urn:schemas-microsoft-com:vml}"
_DOCX_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_DOCX_PAGE_IN = 210 / 25.4  # the page is laid out as A4, 8.27 in wide
# Vector formats Qt has no reader for. Leaving them out is better than the
# empty frame a failed <img> leaves in the layout.
_DOCX_NO_RASTER = (".emf", ".wmf", ".emz", ".wmz", ".svm")
_DOCX_PAGE_BREAK = "\0page\0"


class _DocxContext:
    """What every paragraph needs: the package, its images, and the scale."""

    def __init__(self, zf, names, page_w: int):
        self.zf = zf
        self.images = {}
        self.ppi = page_w / _DOCX_PAGE_IN
        # Room between the margins that _pages_via_qtextdocument sets.
        self.max_img_w = page_w * 0.88 - 8
        self.rels = _docx_rels(zf, names)
        self.styles, self.size_pt, self.font = _docx_styles(zf, names)

    def px(self, inches: float) -> int:
        return max(0, round(inches * self.ppi))


def _docx_rels(zf, names) -> dict:
    """Relationship id -> package member, for the images a run can embed."""
    import posixpath

    rels = {}
    if "word/_rels/document.xml.rels" not in names:
        return rels
    for rel in _member_xml(zf, "word/_rels/document.xml.rels"):
        if rel.get("TargetMode") == "External":
            continue  # a URL: the jail has no network, and wants none
        target = rel.get("Target", "")
        if target.startswith("/"):
            member = target.lstrip("/")
        else:
            member = posixpath.normpath(posixpath.join("word", target))
        if member in names:
            rels[rel.get("Id")] = member
    return rels


def _docx_styles(zf, names) -> tuple:
    """(styleId -> lower-case style name, body size in pt, body font).

    The id is not the name: a Greek or German Word writes ids like "1" or
    "berschrift1" for what styles.xml calls "heading 1", and it is the name
    that is stable across languages. The body size and font come from the
    document defaults, overridden by the default paragraph style, which is
    where Word keeps them.
    """
    out, size, font = {}, 11.0, ""
    if "word/styles.xml" not in names:
        return out, size, font
    root = _member_xml(zf, "word/styles.xml")

    def take(rpr):
        nonlocal size, font
        if rpr is None:
            return
        sz = _docx_val(rpr, W + "sz")
        if sz and sz.isdigit() and 8 <= int(sz) <= 200:
            size = int(sz) / 2
        fonts = rpr.find(W + "rFonts")
        if fonts is not None and (fonts.get(W + "ascii") or fonts.get(W + "hAnsi")):
            font = fonts.get(W + "ascii") or fonts.get(W + "hAnsi")

    take(root.find(W + "docDefaults/" + W + "rPrDefault/" + W + "rPr"))
    for style in root.iter(W + "style"):
        node = style.find(W + "name")
        if node is not None:
            out[style.get(W + "styleId", "")] = (node.get(W + "val") or "").lower()
        if style.get(W + "type") == "paragraph" and style.get(W + "default") in ("1", "true"):
            take(style.find(W + "rPr"))
    return out, size, font


def _docx_outer(node, tag: str):
    """Descendants with this tag, not looking inside a text box.

    A text box's paragraphs are laid out on their own (see _docx_inline);
    reaching into one from the drawing around it would show its pictures,
    and any text box nested in it, a second time.
    """
    for child in node:
        if child.tag == tag:
            yield child
        elif child.tag != W + "txbxContent":
            yield from _docx_outer(child, tag)


def _docx_on(props, tag: str) -> bool:
    """A toggle property: present and not switched off by its w:val."""
    node = props.find(W + tag) if props is not None else None
    if node is None:
        return False
    return node.get(W + "val", "true").lower() not in ("0", "false", "off", "none")


def _docx_val(props, path: str):
    node = props.find(path) if props is not None else None
    return node.get(W + "val") if node is not None else None


def _docx_twips(value, default: float = 0.0) -> float:
    """A twentieth-of-a-point measure, in inches."""
    try:
        return int(value) / 1440
    except (TypeError, ValueError):
        return default


def _docx_html(zf, names, page_w: int = 900) -> tuple:
    ctx = _DocxContext(zf, names, page_w)
    root = _member_xml(zf, "word/document.xml")
    body = root.find(W + "body")
    parts = _docx_blocks(body if body is not None else root, ctx)
    family = "'%s', serif" % ctx.font.replace("'", "") if ctx.font else "serif"
    head = "<body style=\"font-family:%s; font-size:%dpx; color:#111;\">" % (
        family, ctx.px(ctx.size_pt / 72))
    return head + "".join(p for p in parts if p) + "</body>", ctx.images


def _docx_blocks(container, ctx) -> list:
    """Paragraphs and tables, in order, from a body, cell or content control.

    Only direct children: a table's paragraphs belong to its cells, and
    walking every descendant — as this once did — printed each of them twice.
    """
    parts = []
    for block in container:
        if block.tag == W + "p":
            parts.append(_docx_paragraph(block, ctx))
        elif block.tag == W + "tbl":
            parts.append(_docx_table(block, ctx))
        elif block.tag in (W + "sdt", W + "customXml", W + "sdtContent"):
            inner = block.find(W + "sdtContent")
            parts += _docx_blocks(inner if inner is not None else block, ctx)
    return parts


def _docx_inline(node, ctx, pieces: list, boxes: list):
    """Collect a paragraph's runs in reading order.

    Recursive because runs hide inside hyperlinks, tracked insertions and
    content controls. A text box's paragraphs are *not* this paragraph's
    text: they are collected into `boxes` and set after it. Of an
    mc:AlternateContent, only the first choice is read — the fallback is
    the same drawing again, for older readers.
    """
    for child in node:
        tag = child.tag
        if tag == W + "r":
            _docx_run(child, ctx, pieces, boxes)
        elif tag == W + "del" or tag == W + "pPr":
            continue
        elif tag == _DOCX_MC + "AlternateContent":
            choice = child.find(_DOCX_MC + "Choice")
            if choice is not None:
                _docx_inline(choice, ctx, pieces, boxes)
        elif tag == W + "txbxContent":
            boxes += _docx_blocks(child, ctx)
        else:
            _docx_inline(child, ctx, pieces, boxes)


def _docx_run(run, ctx, pieces: list, boxes: list):
    props = run.find(W + "rPr")
    for child in run:
        tag = child.tag
        if tag == W + "t":
            pieces.append(_docx_styled(_escape(child.text), props, ctx))
        elif tag == W + "tab":
            pieces.append("&emsp;&emsp;")
        elif tag in (W + "br", W + "cr"):
            if child.get(W + "type") == "page":
                pieces.append(_DOCX_PAGE_BREAK)
            else:
                pieces.append("<br>")
        elif tag == W + "drawing":
            pieces.append(_docx_drawing(child, ctx))
            for box in _docx_outer(child, W + "txbxContent"):
                boxes += _docx_blocks(box, ctx)
        elif tag == W + "pict":
            pieces.append(_docx_vml(child, ctx))
            for box in _docx_outer(child, W + "txbxContent"):
                boxes += _docx_blocks(box, ctx)
        elif tag == _DOCX_MC + "AlternateContent":
            choice = child.find(_DOCX_MC + "Choice")
            if choice is not None:
                _docx_run(choice, ctx, pieces, boxes)


def _docx_styled(markup: str, props, ctx) -> str:
    if not markup or props is None:
        return markup
    css = []
    size = _docx_val(props, W + "sz")
    if size and size.isdigit():
        css.append("font-size:%dpx" % max(ctx.px(int(size) / 2 / 72), 4))
    colour = _docx_val(props, W + "color")
    if colour and len(colour) == 6 and colour.lower() != "auto":
        css.append("color:#%s" % colour)
    fonts = props.find(W + "rFonts")
    if fonts is not None:
        family = fonts.get(W + "ascii") or fonts.get(W + "hAnsi")
        if family:
            css.append("font-family:'%s'" % family.replace("'", ""))
    if _docx_on(props, "strike") or _docx_on(props, "dstrike"):
        css.append("text-decoration:line-through")
    if css:
        markup = "<span style=\"%s\">%s</span>" % (";".join(css), markup)
    if _docx_on(props, "b"):
        markup = "<b>%s</b>" % markup
    if _docx_on(props, "i"):
        markup = "<i>%s</i>" % markup
    if _docx_on(props, "u"):
        markup = "<u>%s</u>" % markup
    shift = _docx_val(props, W + "vertAlign")
    if shift == "superscript":
        markup = "<sup>%s</sup>" % markup
    elif shift == "subscript":
        markup = "<sub>%s</sub>" % markup
    return markup


def _docx_image(ctx, rel_id, w_in: float, h_in: float) -> str:
    member = ctx.rels.get(rel_id)
    if not member or member.lower().endswith(_DOCX_NO_RASTER):
        return ""
    if not _stash_image(ctx.zf, member, ctx.images):
        return ""
    w, h = ctx.px(w_in), ctx.px(h_in)
    if w <= 0 or h <= 0:
        return "<img src='%s' width='%d'>" % (_escape(member), min(420, ctx.max_img_w))
    if w > ctx.max_img_w:  # wider than the text column: shrink, keep aspect
        h = round(h * ctx.max_img_w / w)
        w = int(ctx.max_img_w)
    return "<img src='%s' width='%d' height='%d'>" % (_escape(member), w, h)


def _docx_drawing(drawing, ctx) -> str:
    """A DrawingML picture, at the size the document gives it.

    wp:extent is in EMUs, 914400 to the inch.
    """
    extent = drawing.find(".//" + _DOCX_WP + "extent")
    w_in = h_in = 0.0
    if extent is not None:
        try:
            w_in = int(extent.get("cx", 0)) / 914400
            h_in = int(extent.get("cy", 0)) / 914400
        except ValueError:
            pass
    out = []
    for blip in _docx_outer(drawing, _DOCX_A + "blip"):
        out.append(_docx_image(ctx, blip.get(_DOCX_R + "embed"), w_in, h_in))
    return "".join(out)


def _docx_vml(pict, ctx) -> str:
    """A legacy VML picture (Word 2003 and older), sized from its style."""
    import re

    out = []
    for shape in _docx_outer(pict, _DOCX_V + "shape"):
        dims = {}
        for key, num, unit in re.findall(
            r"(width|height)\s*:\s*([\d.]+)\s*(pt|in|px)?", shape.get("style", "")
        ):
            scale = {"in": 1.0, "px": 1 / 96}.get(unit, 1 / 72)
            try:
                dims[key] = float(num) * scale
            except ValueError:
                pass
        for data in _docx_outer(shape, _DOCX_V + "imagedata"):
            out.append(_docx_image(
                ctx, data.get(_DOCX_R + "id"),
                dims.get("width", 0.0), dims.get("height", 0.0),
            ))
    return "".join(out)


def _docx_paragraph(para, ctx) -> str:
    props = para.find(W + "pPr")
    style = ctx.styles.get(_docx_val(props, W + "pStyle") or "", "")
    pieces, boxes = [], []
    _docx_inline(para, ctx, pieces, boxes)

    css = []
    align = _docx_val(props, W + "jc")
    css_align = {"center": "center", "right": "right", "end": "right",
                 "both": "justify", "distribute": "justify"}.get(align or "")
    if css_align:
        css.append("text-align:%s" % css_align)
    ind = props.find(W + "ind") if props is not None else None
    numbered = props is not None and props.find(W + "numPr") is not None
    left = 0.0
    if ind is not None:
        left = _docx_twips(ind.get(W + "left") or ind.get(W + "start"))
        first = _docx_twips(ind.get(W + "firstLine"))
        first -= _docx_twips(ind.get(W + "hanging"))
        if first and not numbered:
            css.append("text-indent:%dpx" % ctx.px(first))
    spacing = props.find(W + "spacing") if props is not None else None
    if spacing is not None:
        for side, attr in (("top", "before"), ("bottom", "after")):
            if spacing.get(W + attr) is not None:
                css.append("margin-%s:%dpx" % (side, ctx.px(_docx_twips(spacing.get(W + attr)))))
    if props is not None and _docx_on(props, "pageBreakBefore"):
        css.append("page-break-before:always")

    bullet = numbered or style.startswith("list")
    if bullet:
        level = _docx_val(props, W + "numPr/" + W + "ilvl") or "0"
        depth = int(level) if level.isdigit() else 0
        left = max(left, 0.25 * (depth + 1))
        pieces.insert(0, "•&nbsp;&nbsp;")
    if left:
        css.append("margin-left:%dpx" % ctx.px(left))

    # A page break inside the paragraph splits it: what follows starts a page.
    chunks = "".join(pieces).split(_DOCX_PAGE_BREAK)
    out = []
    for n, body in enumerate(chunks):
        chunk_css = list(css)
        if n:
            chunk_css.append("page-break-before:always")
        out.append(_docx_block(body, style, chunk_css))
    return "".join(out) + "".join(boxes)


def _docx_block(body: str, style: str, css: list) -> str:
    attr = " style=\"%s\"" % ";".join(css) if css else ""
    if not body.strip():
        return "<p%s>&nbsp;</p>" % attr
    if style == "title":
        if not any(c.startswith("text-align") for c in css):
            attr = " style=\"%s\"" % ";".join(css + ["text-align:center"])
        return "<h1%s>%s</h1>" % (attr, body)
    if style.startswith("heading "):
        level = style.rsplit(" ", 1)[-1]
        level = min(int(level), 4) if level.isdigit() else 2
        return "<h%d%s>%s</h%d>" % (level, attr, body, level)
    return "<p%s>%s</p>" % (attr, body)


def _docx_table(table, ctx) -> str:
    rows = []
    for row in table.findall(W + "tr"):
        cells = []
        for cell in row.findall(W + "tc"):
            props = cell.find(W + "tcPr")
            if _docx_val(props, W + "vMerge") == "continue":
                continue  # the cell above spans down into this one
            span = _docx_val(props, W + "gridSpan")
            attr = " colspan='%s'" % span if span and span.isdigit() else ""
            shade = props.find(W + "shd") if props is not None else None
            fill = shade.get(W + "fill") if shade is not None else None
            style = "padding:4px"
            if fill and len(fill) == 6 and fill.lower() != "auto":
                style += ";background-color:#%s" % fill
            inner = "".join(_docx_blocks(cell, ctx))
            cells.append("<td%s style='%s'>%s</td>" % (attr, style, inner))
        rows.append("<tr>%s</tr>" % "".join(cells))
    return (
        "<table border='1' cellspacing='0' width='100%%'>%s</table>"
        % "".join(rows)
    )


def _stash_image(zf, member: str, images: dict) -> bool:
    if member in images:
        return True
    try:
        info = zf.getinfo(member)
    except KeyError:
        return False
    if info.file_size > OFFICE_MAX_THUMB_BYTES:
        return False
    with zf.open(member) as fh:
        images[member] = fh.read(OFFICE_MAX_THUMB_BYTES)
    return True


def _xlsx_html(zf, names) -> str:
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = _member_xml(zf, "xl/sharedStrings.xml")
        shared = [
            "".join(node.text or "" for node in item.iter(SS + "t"))
            for item in root.iter(SS + "si")
        ]
    tables = []
    sheets = sorted(
        n for n in names
        if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
    )
    for number, sheet in enumerate(sheets, 1):
        root = _member_xml(zf, sheet)
        rows = []
        for row in root.iter(SS + "row"):
            cells = []
            for cell in row.iter(SS + "c"):
                value = cell.find(SS + "v")
                if value is None or value.text is None:
                    text = ""
                elif cell.get("t") == "s":
                    try:  # see _office_text: one bad cell, not one bad file
                        index = int(value.text)
                    except ValueError:
                        index = -1
                    text = shared[index] if 0 <= index < len(shared) else ""
                else:
                    text = value.text
                cells.append(
                    "<td style='padding:3px 6px'>%s</td>" % _escape(text)
                )
            rows.append("<tr>%s</tr>" % "".join(cells))
            if len(rows) > 500:  # a preview, not the whole workbook
                break
        if rows:
            tables.append(
                "<h3>Sheet %d</h3><table border='1' cellspacing='0'>%s</table>"
                % (number, "".join(rows))
            )
    return _HTML_HEAD + "".join(tables) + "</body>" if tables else ""


def _odf_html(zf, names) -> tuple:
    ODF_H = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}h"
    ODF_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    images = {}
    root = _member_xml(zf, "content.xml")
    parts = []
    for node in root.iter():
        if node.tag == ODF_TEXT + "p":
            text = _escape("".join(node.itertext()).strip())
            parts.append("<p>%s</p>" % (text or "&nbsp;"))
        elif node.tag == ODF_H:
            parts.append("<h2>%s</h2>" % _escape("".join(node.itertext())))
        elif node.tag == ODF_TABLE + "table":
            rows = []
            for row in node.iter(ODF_TABLE + "table-row"):
                cells = [
                    "<td style='padding:3px 6px'>%s</td>"
                    % _escape("".join(cell.itertext()))
                    for cell in row.iter(ODF_TABLE + "table-cell")
                ]
                rows.append("<tr>%s</tr>" % "".join(cells))
            parts.append(
                "<table border='1' cellspacing='0'>%s</table>" % "".join(rows)
            )
    return _HTML_HEAD + "".join(parts) + "</body>", images


# ------------------------------------------------------------- spreadsheets
# A workbook is a grid, not a page, so it gets a grid: the cells come back as
# text and the daemon puts them in a table with one tab per sheet. The XML
# containers (xlsx/ods) are read here with the standard library alone; a
# legacy .xls is first converted to xlsx by LibreOffice, when there is one.
SHEET_MAX_SHEETS = 24
SHEET_MAX_ROWS = 2000
SHEET_MAX_COLS = 64
SHEET_MAX_CELL_CHARS = 512
# Excel's epoch is 1899-12-30: 1900 is treated as a leap year by the format,
# so counting from the 30th makes the off-by-one come out right for every
# date a preview will ever show.
_EXCEL_EPOCH_ORDINAL = 693594  # date(1899, 12, 30).toordinal()

ODF_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
ODF_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
DOC_REL = (
    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
)


def read_workbook(fd: int, name: str = "", engine: str = "libreoffice") -> dict:
    """Read a spreadsheet's cells as text, sheet by sheet.

    Returns {"sheets": [{"name", "rows", "cols", "align", "clipped"}, ...],
    "clipped": bool}. Every sheet is bounded (rows, columns and the length of
    one cell), so a workbook with a million-row sheet costs the same as a
    small one: the daemon is showing a preview, not opening the file.

    Read XML cells directly. Only convert binary workbooks to xlsx.
    """
    import tempfile
    import zipfile

    with _rewound(fd) as fh:
        binary = not zipfile.is_zipfile(fh)
        if not binary:
            with zipfile.ZipFile(fh) as zf:
                binary = "xl/workbook.bin" in zf.namelist()
        if not binary:
            sheets = _workbook_sheets(fh)
        else:
            kind = _office_suite_kind(fh, packages=True)
            if kind not in (".xls", ".xlsb"):
                raise RuntimeError("not a spreadsheet")
            for reader in _office_readers(engine):
                try:
                    with tempfile.TemporaryDirectory(prefix="qv-office-") as tmp:
                        path = _office_convert(fh, kind, reader, "xlsx", tmp)
                        with open(path, "rb") as xlsx:
                            sheets = _workbook_sheets(xlsx)
                    break
                except Exception:
                    continue
            else:
                if engine == "builtin" or kind != ".xls":
                    raise RuntimeError("no workbook conversion succeeded")
                sheets = _legacy_sheets(fh)

    clipped = len(sheets) > SHEET_MAX_SHEETS
    sheets = sheets[:SHEET_MAX_SHEETS]
    if not any(sheet["rows"] for sheet in sheets):
        raise RuntimeError("no cells to show")
    return {"sheets": sheets, "clipped": clipped}


def _workbook_sheets(fh) -> list:
    """The sheets of an xlsx or ods container."""
    import zipfile

    fh.seek(0)
    with zipfile.ZipFile(fh) as zf:
        names = set(zf.namelist())
        if "xl/workbook.xml" in names:
            return _xlsx_sheets(zf, names)
        if "content.xml" in names:
            return _ods_sheets(zf)
    raise RuntimeError("no spreadsheet part in this container")


def _column_alignment(rows: list, cols: int) -> list:
    """Per column: "r" when its body reads as numbers, "l" otherwise.

    Alignment is decided by column rather than by cell because that is what
    a spreadsheet looks like — one stray text cell in a column of figures
    should not knock a single number out of line. The first row is skipped:
    it is usually a header, and a header is not evidence about the data.
    """
    align = []
    for col in range(cols):
        numbers = other = 0
        for row in rows[1:]:
            text = row[col] if col < len(row) else ""
            if not text:
                continue
            if _looks_numeric(text):
                numbers += 1
            else:
                other += 1
        align.append("r" if numbers > other else "l")
    return align


def _looks_numeric(text: str) -> bool:
    stripped = text.strip().lstrip("+-").replace(",", "")
    for suffix in ("%", "€", "$", "£"):
        stripped = stripped.rstrip(suffix)
    if not stripped:
        return False
    try:
        float(stripped)
    except ValueError:
        return False
    return True


def _sheet_payload(sheet_name: str, grid: dict, clipped: bool) -> dict:
    """Turn {(row, col): text} into a rectangle of rows, trimmed of the
    empty edges a spreadsheet almost always carries around its data."""
    if not grid:
        return {"name": sheet_name, "rows": [], "cols": 0, "align": [],
                "clipped": clipped}
    top = min(r for r, _c in grid)
    bottom = max(r for r, _c in grid)
    left = min(c for _r, c in grid)
    right = max(c for _r, c in grid)
    cols = min(right - left + 1, SHEET_MAX_COLS)
    clipped = clipped or right - left + 1 > cols
    rows = []
    for r in range(top, min(bottom, top + SHEET_MAX_ROWS - 1) + 1):
        rows.append([grid.get((r, left + c), "") for c in range(cols)])
    clipped = clipped or bottom - top + 1 > len(rows)
    return {
        "name": sheet_name,
        "rows": rows,
        "cols": cols,
        "align": _column_alignment(rows, cols),
        "clipped": clipped,
        "first_col": left,   # so the daemon can letter the columns truthfully
        "first_row": top,
    }


def _col_index(ref: str) -> int:
    """"BC12" -> 54. The letters are base-26 with no zero digit."""
    index = 0
    for ch in ref:
        if not ch.isalpha():
            break
        index = index * 26 + (ord(ch.upper()) - 64)
    return index - 1


def _xlsx_sheets(zf, names) -> list:
    """Sheet name and grid per visible worksheet, in workbook order."""
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = _member_xml(zf, "xl/sharedStrings.xml")
        shared = [
            "".join(node.text or "" for node in item.iter(SS + "t"))
            for item in root.iter(SS + "si")
        ]
    formats = _xlsx_formats(zf, names)

    entries = _xlsx_entries(zf, names)
    sheets = []
    for sheet_name, member in entries[:SHEET_MAX_SHEETS]:
        grid, clipped = _xlsx_grid(zf, member, shared, formats)
        sheets.append(_sheet_payload(sheet_name, grid, clipped))
    return sheets


def _xlsx_entries(zf, names):
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        root = _member_xml(zf, "xl/_rels/workbook.xml.rels")
        for rel in root.iter(REL + "Relationship"):
            target = rel.get("Target", "").lstrip("./")
            member = target if target.startswith("xl/") else "xl/" + target
            rels[rel.get("Id")] = member

    entries = []
    book = _member_xml(zf, "xl/workbook.xml")
    for node in book.iter(SS + "sheet"):
        if node.get("state") in ("hidden", "veryHidden"):
            continue  # hidden in Excel, hidden here
        member = rels.get(node.get(DOC_REL + "id"))
        if member in names:
            entries.append((node.get("name") or "Sheet", member))
    if not entries:  # no rels, or a workbook part that lied about them
        entries = [
            (n.rsplit("/", 1)[-1][:-4], n) for n in sorted(
                n for n in names
                if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
            )
        ]

    return entries


def _xlsx_grid(zf, member: str, shared: list, formats: dict) -> tuple:
    """{(row, col): text} for one worksheet, plus whether it was cut short.

    Cells are placed by their own reference rather than by the order they
    appear in: a sparse row omits the empty cells entirely, so counting them
    off would slide every value left of where it belongs.
    """
    root = _member_xml(zf, member)
    grid, clipped = {}, False
    for index, row in enumerate(root.iter(SS + "row")):
        try:
            number = int(row.get("r") or index + 1)
        except ValueError:
            number = index + 1
        for position, cell in enumerate(row.iter(SS + "c")):
            ref = cell.get("r") or ""
            col = _col_index(ref) if ref else position
            if col < 0:
                continue
            text = _xlsx_cell_text(cell, shared, formats)
            if text:
                grid[(number, col)] = text[:SHEET_MAX_CELL_CHARS]
        if len(grid) > SHEET_MAX_ROWS * SHEET_MAX_COLS:
            clipped = True
            break
    return grid, clipped


def _xlsx_cell_text(cell, shared: list, formats: dict) -> str:
    kind = cell.get("t")
    if kind == "inlineStr":
        node = cell.find(SS + "is")
        return "".join(t.text or "" for t in node.iter(SS + "t")) if (
            node is not None
        ) else ""
    value = cell.find(SS + "v")
    if value is None or value.text is None:
        return ""
    raw = value.text
    if kind == "s":
        try:  # see _office_text: one bad cell, not one bad file
            index = int(raw)
        except ValueError:
            return ""
        return shared[index] if 0 <= index < len(shared) else ""
    if kind == "b":
        return "TRUE" if raw.strip() not in ("0", "") else "FALSE"
    if kind in ("str", "e"):
        return raw
    kind, code = formats.get(cell.get("s") or "0", ("", ""))
    if kind == "number":
        formatted = _format_number(raw, code)
        if formatted is not None:
            return formatted
    elif kind:
        formatted = _serial_to_date(raw, kind)
        if formatted:
            return formatted
    return _trim_number(raw)


def _trim_number(raw: str) -> str:
    """15.700000000000001 -> "15.7". Spreadsheets store binary floats and
    print them rounded; showing the stored digits reads as a bug."""
    try:
        number = float(raw)
    except ValueError:
        return raw
    if number == int(number) and abs(number) < 1e15:
        return str(int(number))
    return ("%.10g" % number)


def _format_number(raw: str, code: str):
    """A number as its Excel format code prints it, or None to fall back.

    Covers what workbooks actually use for figures: decimals ("0.00"),
    thousands separators ("#,##0"), percentages ("0.0%"), currency written
    as a literal ("$", "\\ €") or a locale tag ("[$€-408]"), scientific
    notation, and the positive;negative;zero sections that put negatives in
    brackets or a zero as a dash. Conditional sections ("[>100]"),
    fractions and digit layouts such as phone numbers are rarer, and get
    the plain number rather than a guess.
    """
    import re

    try:
        value = float(raw)
    except ValueError:
        return None
    sections = _format_sections(code)
    if not sections or len(sections) > 4:
        return None
    if any(re.search(r"\[[<>=]", sec) for sec in sections):
        return None
    if value < 0 and len(sections) > 1:
        section, value, sign = sections[1], -value, ""
    elif value == 0 and len(sections) > 2:
        section, sign = sections[2], ""
    else:
        section = sections[0]
        sign = "-" if value < 0 else ""
        value = abs(value)
    tokens = _format_tokens(section)
    if tokens is None:
        return None
    # The pattern: one unbroken run of digit placeholders, with literals on
    # either side. Two runs ("000-0000", "# ?/?") is a layout, not a number.
    runs = [i for i, (kind, _t) in enumerate(tokens) if kind == "digits"]
    if not runs:
        if any(kind == "general" for kind, _t in tokens):
            body = _trim_number(repr(value))
        elif any(kind == "text" for kind, _t in tokens):
            return None
        else:
            body = ""  # a section of pure literal, such as a zero as "-"
        runs = None
    elif len(runs) > 1:
        return None
    else:
        pattern = tokens[runs[0]][1]
        percent = sum(t.count("%") for kind, t in tokens if kind == "lit")
        body = _format_digits(value * 100 ** percent, pattern)
        if body is None:
            return None
    out = []
    for i, (kind, text) in enumerate(tokens):
        if runs is not None and i == runs[0]:
            out.append(body)
        elif kind == "lit":
            out.append(text)
        elif kind == "general" and runs is None:
            out.append(body)
    text = "".join(out).strip()
    if runs is None and not any(k == "general" for k, _t in tokens):
        return text
    return sign + text if text else None


def _format_sections(code: str) -> list:
    """Split a format code on the semicolons that are not quoted or escaped."""
    sections, cur, quoted, i = [], [], False, 0
    while i < len(code):
        ch = code[i]
        if ch == "\\" and not quoted and i + 1 < len(code):
            cur.append(code[i:i + 2])
            i += 2
            continue
        if ch == '"':
            quoted = not quoted
        if ch == ";" and not quoted:
            sections.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    sections.append("".join(cur))
    return sections


_FORMAT_DIGITS = set("0#?.,Ee+-")


def _format_tokens(section: str):
    """[(kind, text)] for one section: "lit", "digits", "general", "text".

    Quoted strings, backslash escapes and bracketed currency are literal;
    _x pads with a space the width of x and *x fills with x, both of which
    a preview shows as a single space and nothing. Colours print nothing.
    """
    tokens, i, n = [], 0, len(section)

    def lit(text):
        if tokens and tokens[-1][0] == "lit":
            tokens[-1] = ("lit", tokens[-1][1] + text)
        else:
            tokens.append(("lit", text))

    while i < n:
        ch = section[i]
        if ch == '"':
            end = section.find('"', i + 1)
            end = n if end == -1 else end
            lit(section[i + 1:end])
            i = end + 1
        elif ch == "\\":
            lit(section[i + 1:i + 2])
            i += 2
        elif ch == "_":
            lit(" ")
            i += 2
        elif ch == "*":
            i += 2
        elif ch == "[":
            end = section.find("]", i)
            if end == -1:
                return None
            inner = section[i + 1:end]
            if inner.startswith("$"):
                lit(inner[1:].split("-", 1)[0])  # [$€-408] -> €
            i = end + 1
        elif section[i:i + 7].lower() == "general":
            tokens.append(("general", ""))
            i += 7
        elif ch == "@":
            tokens.append(("text", ""))
            i += 1
        elif ch in "0#?" or (ch in ".," and _digit_near(section, i)):
            start = i
            while i < n and (section[i] in "0#?.," or (
                section[i] in "Ee" and i + 1 < n and section[i + 1] in "+-"
            ) or (section[i] in "+-" and i > start
                  and section[i - 1] in "Ee")):
                i += 1
            tokens.append(("digits", section[start:i]))
        else:
            lit(ch)
            i += 1
    return tokens


def _digit_near(section: str, i: int) -> bool:
    """Is the "." or "," at i part of a number pattern rather than text?"""
    after = section[i + 1:i + 2]
    before = section[i - 1:i] if i else ""
    return after in ("0", "#", "?") or before in ("0", "#", "?")


def _format_digits(value: float, pattern: str):
    """value (already non-negative, and scaled for %) through a digit run."""
    import re
    from decimal import ROUND_HALF_UP, Decimal

    if "E" in pattern.upper():
        mantissa, _e, exponent = re.split(r"([Ee][+-])", pattern, maxsplit=1)
        places = len(mantissa.split(".", 1)[1]) if "." in mantissa else 0
        digits = len(exponent.replace("#", "0"))
        text = "%.*e" % (places, value)
        num, exp = text.split("e")
        exp_val = int(exp)
        plus = "+" in pattern
        exp_sign = "-" if exp_val < 0 else ("+" if plus else "")
        return "%sE%s%0*d" % (num, exp_sign, digits, abs(exp_val))

    int_part, _dot, frac_part = pattern.partition(".")
    # Commas after the last digit scale by a thousand each ("#,##0," = k).
    stripped = int_part.rstrip(",")
    value /= 1000 ** (len(int_part) - len(stripped))
    grouping = "," in stripped
    int_min = stripped.count("0")
    frac_min = frac_part.count("0")
    frac_max = sum(frac_part.count(c) for c in "0#?")
    # Excel rounds half away from zero; Python's % rounds half to even.
    quant = Decimal(1).scaleb(-frac_max)
    number = Decimal(repr(value)).quantize(quant, rounding=ROUND_HALF_UP)
    text = "{:f}".format(number)
    whole, _d, frac = text.partition(".")
    frac = frac.rstrip("0").ljust(frac_min, "0") if frac_max else ""
    if whole == "0" and int_min == 0:
        whole = ""
    whole = whole.rjust(int_min, "0")
    if grouping and whole:
        whole = "{:,}".format(int(whole))
    return whole + ("." + frac if frac else "")


def _serial_to_date(raw: str, style: str) -> str:
    import datetime

    try:
        serial = float(raw)
    except ValueError:
        return ""
    if not 0 < serial < 2958466:  # 1900-01-01 .. 9999-12-31
        return ""
    days = int(serial)
    try:
        day = datetime.date.fromordinal(_EXCEL_EPOCH_ORDINAL + days)
    except (ValueError, OverflowError):
        return ""
    if style == "time":
        seconds = round((serial - days) * 86400)
        return "%02d:%02d:%02d" % (
            seconds // 3600 % 24, seconds // 60 % 60, seconds % 60
        )
    text = day.isoformat()
    if style == "datetime":
        seconds = round((serial - days) * 86400)
        text += " %02d:%02d" % (seconds // 3600 % 24, seconds // 60 % 60)
    return text


# Built-in number formats: the ids a workbook may use without writing the
# code out. 5-8 and 41-44 are locale-dependent currency and accounting
# formats, which the file does not spell out, so they stay General.
_XLSX_BUILTIN_FORMATS = {
    "1": "0", "2": "0.00", "3": "#,##0", "4": "#,##0.00",
    "9": "0%", "10": "0.00%", "11": "0.00E+00",
    "37": "#,##0 ;(#,##0)", "38": "#,##0 ;(#,##0)",
    "39": "#,##0.00;(#,##0.00)", "40": "#,##0.00;(#,##0.00)",
    "48": "##0.0E+0",
}


def _xlsx_formats(zf, names) -> dict:
    """Cell-format index -> (kind, code): how that style's numbers print.

    kind is "date", "datetime" or "time" — a date in xlsx is an ordinary
    number wearing a format, so without this every date in the file shows
    up as a five-digit serial — or "number", with the format code that
    gives a figure its decimals, thousands separators, currency and sign.
    """
    if "xl/styles.xml" not in names:
        return {}
    try:
        root = _member_xml(zf, "xl/styles.xml")
    except Exception:
        return {}
    builtin = {
        **{str(i): "date" for i in (14, 15, 16, 17, 30, 34, 35)},
        **{str(i): "datetime" for i in (22,)},
        **{str(i): "time" for i in (18, 19, 20, 21, 45, 46, 47)},
    }
    codes = dict(_XLSX_BUILTIN_FORMATS)
    for node in root.iter(SS + "numFmt"):
        codes[node.get("numFmtId")] = node.get("formatCode", "")
    formats, index = {}, 0
    for xfs in root.iter(SS + "cellXfs"):
        for xf in xfs.iter(SS + "xf"):
            fmt_id = xf.get("numFmtId", "0")
            kind = builtin.get(fmt_id)
            code = codes.get(fmt_id, "")
            if kind is None and code:
                kind = _classify_format(code) or "number"
            if kind:
                formats[str(index)] = (kind, code)
            index += 1
    return formats


def _classify_format(code: str) -> str:
    """Read a custom number-format code well enough to spot dates.

    Only the date/time letters outside quoted literals matter here; "m" is
    minutes or months depending on its neighbours, which is why a code with
    hours *and* a day is a datetime rather than either alone.
    """
    import re

    body, quoted = [], False
    for ch in code:
        if ch in ('"', "'"):
            quoted = not quoted
        elif not quoted:
            body.append(ch)
    text = "".join(body).lower()
    if "%" in text:
        return ""  # a percentage is a number with a format, not a date
    # Bracketed parts are colours, conditions and currency, not date letters.
    text = re.sub(r"\[[^\]]*\]", "", text)
    has_day = "y" in text or "d" in text
    has_time = "h" in text or "s" in text
    if has_day and has_time:
        return "datetime"
    if has_day:
        return "date"
    if has_time:
        return "time"
    return ""


def _ods_sheets(zf) -> list:
    """Same shape from an OpenDocument spreadsheet.

    ODF writes the displayed text alongside the value and run-length encodes
    repeats, so the text is taken straight from the cell and the repeat
    counts are expanded — bounded, since an empty trailing cell may claim to
    repeat a thousand times.
    """
    root = _member_xml(zf, "content.xml")
    sheets = []
    for table in root.iter(ODF_TABLE + "table"):
        grid, clipped = {}, False
        row_number = 1  # spreadsheets count rows from one, and so does the
        for row in table.iter(ODF_TABLE + "table-row"):  # preview's gutter
            repeat = _int_attr(row, ODF_TABLE + "number-rows-repeated", 1)
            cells, col = [], 0
            for cell in row:
                if cell.tag not in (
                    ODF_TABLE + "table-cell", ODF_TABLE + "covered-table-cell"
                ):
                    continue
                span = _int_attr(cell, ODF_TABLE + "number-columns-repeated", 1)
                text = " ".join(
                    "".join(p.itertext()).strip()
                    for p in cell.iter(ODF_TEXT + "p")
                ).strip()
                if text:
                    for offset in range(min(span, SHEET_MAX_COLS)):
                        cells.append((col + offset, text))
                col += span
                if col > SHEET_MAX_COLS * 4:
                    break
            # A row repeated a thousand times is padding unless it has
            # content, and padding is not worth a thousand rows of preview.
            repeat = min(repeat, 100 if cells else 1)
            for line in range(repeat):
                for column, text in cells:
                    grid[(row_number + line, column)] = (
                        text[:SHEET_MAX_CELL_CHARS]
                    )
            row_number += repeat
            if len(grid) > SHEET_MAX_ROWS * SHEET_MAX_COLS:
                clipped = True
                break
        sheets.append(_sheet_payload(
            table.get(ODF_TABLE + "name") or "Sheet", grid, clipped
        ))
    return sheets


def _int_attr(node, attr: str, default: int) -> int:
    try:
        return max(int(node.get(attr, default)), 1)
    except (TypeError, ValueError):
        return default


# -------------------------------------------------------------------- epub
# An EPUB is a zip of XHTML documents with a reading order and a table of
# contents, which is almost exactly what QTextDocument lays out — so a book
# is previewed by the same page pipeline as an office document, with no
# reader engine anywhere. What the office path cannot do is say *where* a
# chapter starts, and a book without that is a wall of pages: the spine is
# inserted chunk by chunk through a cursor, and the cursor position at each
# chunk's start is what turns the table of contents into page numbers.
# How a book is painted. A preview of a novel is something a person reads
# for minutes rather than glances at, so the page colours are a setting —
# see config.book_theme. Only the page is themed: the panel around it is
# application chrome and stays as it is.
BOOK_THEMES = {
    "paper": {"bg": "#ffffff", "fg": "#141414", "head": "#000000",
              "muted": "#555555"},
    "sepia": {"bg": "#f4ecd8", "fg": "#4a3f35", "head": "#33291f",
              "muted": "#7a6a58"},
    "dark": {"bg": "#1e1e21", "fg": "#d6d6da", "head": "#ffffff",
             "muted": "#9a9aa2"},
    # gruvbox, from the palette itself: bg0/fg1 for the page, bright yellow
    # (dark) and neutral orange (light) for headings, gray for quotations.
    "gruvbox-dark": {"bg": "#282828", "fg": "#ebdbb2", "head": "#fabd2f",
                     "muted": "#a89984"},
    "gruvbox-light": {"bg": "#fbf1c7", "fg": "#3c3836", "head": "#af3a03",
                      "muted": "#7c6f64"},
}
DEFAULT_BOOK_THEME = "paper"

EPUB_MAX_CHARS = 1_500_000     # markup pulled from the spine, total
EPUB_MAX_SPINE_ITEMS = 300
EPUB_MAX_IMAGES = 40
EPUB_MAX_TOC = 500
# Tags QTextDocument understands, mapped from the ones books actually use.
# Anything absent contributes its text and its children but no markup of its
# own — a <section> or a <span> is a container, not something to render.
_EPUB_TAGS = {
    "h1": ("<h2>", "</h2>"), "h2": ("<h2>", "</h2>"),
    "h3": ("<h3>", "</h3>"), "h4": ("<h3>", "</h3>"),
    "h5": ("<h4>", "</h4>"), "h6": ("<h4>", "</h4>"),
    "p": ("<p>", "</p>"), "blockquote": ("<blockquote>", "</blockquote>"),
    "ul": ("<ul>", "</ul>"), "ol": ("<ol>", "</ol>"), "li": ("<li>", "</li>"),
    "b": ("<b>", "</b>"), "strong": ("<b>", "</b>"),
    "i": ("<i>", "</i>"), "em": ("<i>", "</i>"), "u": ("<u>", "</u>"),
    "sup": ("<sup>", "</sup>"), "sub": ("<sub>", "</sub>"),
    "table": ("<table border='1' cellspacing='0' width='100%'>", "</table>"),
    "tr": ("<tr>", "</tr>"), "td": ("<td>", "</td>"), "th": ("<th>", "</th>"),
    "pre": ("<pre>", "</pre>"), "code": ("<code>", "</code>"),
    "hr": ("<hr>", ""), "br": ("<br>", ""),
}
# Never rendered: script and style would print as text, and the navigation
# document is the table of contents, not a chapter.
_EPUB_SKIP = {"script", "style", "head", "svg", "iframe", "object", "video",
              "audio", "nav", "template"}
_HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")


def book_theme(name: str) -> dict:
    """The named palette, or the default. An unknown name is a typo in a
    config file, which must not stop a book from opening."""
    return BOOK_THEMES.get(
        (name or "").strip().lower(), BOOK_THEMES[DEFAULT_BOOK_THEME]
    )


def _book_css(palette: dict) -> str:
    """The document style sheet a themed book is laid out with.

    Selectors rather than a body rule: the spine is inserted as HTML
    fragments through a cursor, and a fragment has no body element for a
    body rule to reach.
    """
    return (
        "p, li, td, th, pre, code { font-family: serif; font-size: 11pt;"
        " color: %(fg)s; }"
        "h1, h2, h3, h4 { font-family: serif; color: %(head)s; }"
        "blockquote { font-family: serif; font-size: 11pt;"
        " color: %(muted)s; }"
        "hr { color: %(muted)s; }"
    ) % palette


def epub_pages(fd: int, name: str, page_w: int, max_pages: int,
               start: int = 0, theme: str = DEFAULT_BOOK_THEME,
               scale: float = 1.0):
    """Yield (info, png_bytes) for a book, as page images.

    info is the same dict on every page — {"count", "chapters", "title"} —
    so the caller can build its sidebar from the first frame it receives
    without waiting for the book to finish rendering.
    """
    page_h = int(page_w * PAGE_RATIO)
    book = _epub_document(fd, page_w, theme)
    doc = book["doc"]
    count = min(doc.pageCount(), max_pages)
    info = {
        "count": count,
        "title": book["title"],
        "chapters": _epub_chapters(
            doc, book["toc"], book["positions"], book["headings"],
            page_h, count,
        ),
    }
    for _n, png in _document_pages(
        doc, page_w, page_h, count, start, book["palette"]["bg"], scale
    ):
        yield info, png


def _epub_document(fd: int, page_w: int, theme: str) -> dict:
    """Lay a book out once: the document, and what was needed to build it.

    Rendering and searching both need the same laid-out document — a match
    rectangle is only meaningful in the layout the pages were painted from —
    so the whole of it lives here rather than in either caller.
    """
    import zipfile

    from PySide6.QtCore import Qt, QSizeF, QUrl
    from PySide6.QtGui import (
        QImage, QTextBlockFormat, QTextCursor, QTextDocument, QTextFormat,
    )

    page_h = int(page_w * PAGE_RATIO)
    with _rewound(fd) as fh:
        if not zipfile.is_zipfile(fh):
            raise RuntimeError("not an epub")
        fh.seek(0)
        with zipfile.ZipFile(fh) as zf:
            names = set(zf.namelist())
            spine, toc, title = _epub_parts(zf, names)
            if not spine:
                raise RuntimeError("no readable spine")

            # Converted before anything is inserted: an image resource has
            # to be registered with the document before the HTML naming it
            # is laid out, and which images a book uses is only known once
            # its markup has been walked.
            wanted = {e["target"] for e in toc if "#" in e["target"]}
            images, headings, chunks, chars = {}, {}, [], 0
            for member in spine[:EPUB_MAX_SPINE_ITEMS]:
                try:
                    part = _epub_chunks(zf, member, images, wanted, headings)
                except Exception as exc:  # noqa: BLE001 — see below
                    # One chapter that will not parse (a broken XHTML file,
                    # an encoding nothing here can read) must cost that
                    # chapter, not the book.
                    print("epub: skipping %s (%s)" % (member, exc),
                          file=_stderr())
                    continue
                for anchor, html in part:
                    if not html.strip():
                        continue
                    chunks.append((anchor, html))
                    chars += len(html)
                if chars > EPUB_MAX_CHARS:
                    break

            palette = book_theme(theme)
            doc = QTextDocument()
            doc.setDefaultStyleSheet(_book_css(palette))
            doc.setDocumentMargin(page_w * 0.06)
            doc.setPageSize(QSizeF(page_w, page_h))
            for key, data in images.items():
                img = QImage.fromData(data)
                if img.isNull():
                    continue
                # Scaled here rather than with a width attribute in the
                # markup: QTextDocument draws an image at its natural size
                # and lets it run off the page, and a book's illustrations
                # are routinely wider than the page they are printed on.
                limit = int(page_w * 0.8)
                if img.width() > limit:
                    img = img.scaledToWidth(limit, Qt.SmoothTransformation)
                doc.addResource(
                    QTextDocument.ResourceType.ImageResource, QUrl(key), img,
                )
            cursor = QTextCursor(doc)
            positions = {}
            for anchor, html in chunks:
                if cursor.position():
                    # A new spine document starts a new page, which is what
                    # a reader does with a chapter and what makes the page
                    # numbers in the sidebar mean something. A chunk split
                    # out of the *middle* of a file (a fragment the table of
                    # contents points at) does not: the book's own author
                    # chose to keep those on one page.
                    fmt = QTextBlockFormat()
                    if "#" not in anchor:
                        fmt.setPageBreakPolicy(
                            QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore
                        )
                    cursor.insertBlock(fmt)
                # setdefault: two chapters may point at the same place (a
                # part title and its first section), and the first one to
                # claim a position is the one the reader means.
                positions.setdefault(anchor, cursor.position())
                cursor.insertHtml(html)
            if not doc.characterCount() > 1:
                raise RuntimeError("nothing to lay out")

            doc.setPageSize(QSizeF(page_w, page_h))
            return {"doc": doc, "positions": positions, "toc": toc,
                    "headings": headings, "title": title, "palette": palette}


def search_epub(fd: int, query: str, page_w: int, max_pages: int,
                theme: str = DEFAULT_BOOK_THEME,
                max_hits: int = PDF_MAX_HITS) -> dict:
    """Case-insensitive search over a book, as rectangles in page pixels.

    The same answer shape as search_pdf, so the daemon paints both with the
    same code: {"matches": [{"page": n, "rects": [[x, y, w, h], ...]}, ...]}.

    The book is laid out again here rather than searched as flat text. A
    rectangle only means something in a layout, and this is the same layout
    the pages were painted from — same width, same style sheet — so a match
    lands where the reader can see it.
    """
    from PySide6.QtGui import QTextDocument

    if not query.strip():
        return {"matches": [], "capped": False}

    page_h = int(page_w * PAGE_RATIO)
    doc = _epub_document(fd, page_w, theme)["doc"]
    # Also forces the layout: a block's lines do not exist until something
    # asks for them, and without them every match measures as no rectangle
    # at all.
    count = min(doc.pageCount(), max_pages)
    matches, at = [], 0
    while True:
        cursor = doc.find(query, at, QTextDocument.FindFlag(0))
        if cursor.isNull():
            break
        # Guard against a zero-width match looping forever on the same spot.
        at = max(cursor.selectionEnd(), cursor.selectionStart() + 1)
        rects = _selection_rects(
            doc, cursor.selectionStart(), cursor.selectionEnd(),
            page_w, page_h, count,
        )
        for page, boxes in rects.items():
            matches.append({"page": page, "rects": boxes})
        if len(matches) >= max_hits:
            return {"matches": matches[:max_hits], "capped": True}
    return {"matches": matches, "capped": False}


def _selection_rects(doc, start: int, end: int, page_w: int, page_h: int,
                     count: int) -> dict:
    """{page: [[x, y, w, h], ...]} for one selection, in page pixels.

    A match that wraps gets one rectangle per line it occupies, the way the
    PDF path does it — a single bounding box would be a slab covering the
    gap between the lines as well.
    """
    layout_of = doc.documentLayout()
    out = {}
    block = doc.findBlock(start)
    while block.isValid() and block.position() < end:
        layout = block.layout()
        # The block's own origin in document coordinates. cursorToX is
        # measured from the *layout*, so without this every rectangle lands
        # one page margin to the left of the words it belongs to.
        origin = layout_of.blockBoundingRect(block).topLeft()
        first = max(start - block.position(), 0)
        last = min(end - block.position(), block.length() - 1)
        line = layout.lineForTextPosition(first)
        if not line.isValid():
            block = block.next()
            continue
        for number in range(line.lineNumber(), layout.lineCount()):
            current = layout.lineAt(number)
            line_start = current.textStart()
            line_end = line_start + current.textLength()
            if line_start >= last:
                break
            begin, finish = max(first, line_start), min(last, line_end)
            if finish <= begin:
                continue
            x1 = origin.x() + current.cursorToX(begin)[0]
            x2 = origin.x() + current.cursorToX(finish)[0]
            y = origin.y() + current.y()
            page = int(y // page_h)
            if not 0 <= page < count:
                continue
            height = current.height()
            y_in_page = y - page * page_h
            # A line sitting on a page boundary is drawn on one page only;
            # clamp rather than paint half a highlight off the bottom.
            height = min(height, page_h - y_in_page)
            if height <= 0:
                continue
            out.setdefault(page, []).append([
                round(min(x1, x2)), round(y_in_page),
                max(1, round(abs(x2 - x1))), max(1, round(height)),
            ])
        block = block.next()
    return out


def _stderr():
    import sys

    return sys.stderr


def _epub_chapters(doc, toc: list, positions: dict, headings: dict,
                   page_h: int, count: int) -> list:
    """Table of contents entries as [{title, level, page}, ...].

    A target that was never laid out (past the size budget, or a file the
    spine does not include) is dropped rather than guessed at, and so is one
    that lands past the last rendered page: a sidebar row that scrolls
    nowhere is worse than no row.
    """
    layout = doc.documentLayout()

    def place(position: int) -> tuple:
        """(page, offset down that page) for a document position."""
        block = doc.findBlock(position)
        if not block.isValid():
            return -1, 0
        top = layout.blockBoundingRect(block).top()
        page = int(top // page_h)
        return page, int(top - page * page_h)

    entries = []
    for entry in toc[:EPUB_MAX_TOC]:
        target = entry["target"]
        position = positions.get(target)
        if position is None:  # a fragment inside a chapter we did not split
            position = positions.get(target.split("#", 1)[0])
        if position is None:
            continue
        page, y = place(position)
        if 0 <= page < count:
            entries.append({
                "title": entry["title"][:OUTLINE_MAX_TITLE],
                "level": min(entry["level"], 5), "page": page, "y": y,
            })
    if entries:
        return entries
    # No usable table of contents — most books have one, but a hand-rolled
    # EPUB may not. The spine still gives a chapter list: each file's first
    # heading, or its name when it has none.
    for member, position in positions.items():
        page, y = place(position)
        if 0 <= page < count:
            entries.append({
                "title": (headings.get(member)
                          or member.rsplit("/", 1)[-1])[:OUTLINE_MAX_TITLE],
                "level": 0, "page": page, "y": y,
            })
    return entries[:EPUB_MAX_TOC]


def _epub_parts(zf, names) -> tuple:
    """(spine members, toc entries, book title) for an open EPUB."""
    import posixpath

    opf = _epub_opf_path(zf, names)
    base = posixpath.dirname(opf)
    root = _member_xml(zf, opf)

    manifest, title = {}, ""
    for node in root.iter():
        tag = _tag(node)
        if tag == "item":
            manifest[node.get("id")] = (
                _zip_path(base, node.get("href", "")),
                node.get("media-type", ""),
                node.get("properties", "") or "",
            )
        elif tag == "title" and not title and node.text:
            title = node.text.strip()[:200]

    spine, toc_id = [], None
    for node in root.iter():
        if _tag(node) != "spine":
            continue
        toc_id = node.get("toc")
        for ref in node:
            if _tag(ref) != "itemref":
                continue
            item = manifest.get(ref.get("idref"))
            # Only the readable documents: a spine may also list an SVG
            # cover, which has no text to lay out.
            if item and item[0] in names and "html" in item[1]:
                spine.append(item[0])
        break

    return spine, _epub_toc(zf, names, manifest, toc_id), title


def _epub_toc(zf, names, manifest: dict, toc_id) -> list:
    """[{title, level, target}, ...] from the EPUB 3 nav doc or the EPUB 2
    NCX, whichever the book carries. Targets are "member" or "member#id"."""
    nav = next(
        (path for path, _media, props in manifest.values()
         if "nav" in props.split() and path in names),
        None,
    )
    if nav:
        try:
            return _epub_nav_toc(zf, nav)
        except Exception as exc:  # noqa: BLE001
            print("epub: unreadable nav (%s)" % exc, file=_stderr())
    ncx = None
    if toc_id and toc_id in manifest:
        ncx = manifest[toc_id][0]
    if ncx is None:
        ncx = next(
            (path for path, media, _props in manifest.values()
             if "dtbncx" in media and path in names),
            None,
        )
    if ncx and ncx in names:
        try:
            return _epub_ncx_toc(zf, ncx)
        except Exception as exc:  # noqa: BLE001
            print("epub: unreadable ncx (%s)" % exc, file=_stderr())
    return []


def _epub_nav_toc(zf, member: str) -> list:
    """EPUB 3: <nav epub:type="toc"><ol><li><a href=…>Title</a>…"""
    import posixpath

    root = _epub_dom(zf, member)
    base = posixpath.dirname(member)
    navs = [n for n in root.iter() if _tag(n) == "nav"]
    chosen = next(
        (n for n in navs
         if "toc" in (n.get("{http://www.idpf.org/2007/ops}type") or "")),
        navs[0] if navs else None,
    )
    if chosen is None:
        return []
    out = []

    def walk(node, level: int):
        for item in node:
            if _tag(item) != "li" or len(out) >= EPUB_MAX_TOC:
                continue
            link = next((c for c in item.iter() if _tag(c) == "a"), None)
            if link is not None and link.get("href"):
                text = " ".join("".join(link.itertext()).split())
                if text:
                    out.append({
                        "title": text, "level": level,
                        "target": _zip_target(base, link.get("href")),
                    })
            for child in item:
                if _tag(child) in ("ol", "ul"):
                    walk(child, level + 1)

    for node in chosen:
        if _tag(node) in ("ol", "ul"):
            walk(node, 0)
    return out


def _epub_ncx_toc(zf, member: str) -> list:
    """EPUB 2: <navMap><navPoint><navLabel><text>…, nested for subsections."""
    import posixpath

    root = _member_xml(zf, member)
    base = posixpath.dirname(member)
    out = []

    def walk(node, level: int):
        for point in node:
            if _tag(point) != "navpoint" or len(out) >= EPUB_MAX_TOC:
                continue
            label = next(
                (c for c in point.iter() if _tag(c) == "text"), None
            )
            content = next(
                (c for c in point.iter() if _tag(c) == "content"), None
            )
            if label is not None and content is not None and content.get("src"):
                text = " ".join("".join(label.itertext()).split())
                if text:
                    out.append({
                        "title": text, "level": level,
                        "target": _zip_target(base, content.get("src")),
                    })
            walk(point, level + 1)

    for node in root.iter():
        if _tag(node) == "navmap":
            walk(node, 0)
            break
    return out


def _epub_opf_path(zf, names) -> str:
    """The package document, from META-INF/container.xml."""
    if "META-INF/container.xml" in names:
        root = _member_xml(zf, "META-INF/container.xml")
        for node in root.iter():
            if _tag(node) == "rootfile" and node.get("full-path") in names:
                return node.get("full-path")
    # A container that does not say (or lies): take the one package
    # document in the archive rather than refusing to open the book.
    opfs = sorted(n for n in names if n.lower().endswith(".opf"))
    if opfs:
        return opfs[0]
    raise RuntimeError("no package document")


def _tag(node) -> str:
    """Local name of an element, namespace and case dropped."""
    tag = node.tag
    if not isinstance(tag, str):  # a comment or a processing instruction
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _zip_path(base: str, href: str) -> str:
    """An href inside the book, as the zip member it names."""
    import posixpath
    import urllib.parse

    href = urllib.parse.unquote((href or "").split("#", 1)[0])
    if not href:
        return ""
    path = posixpath.normpath(posixpath.join(base, href))
    return path.lstrip("./")


def _zip_target(base: str, href: str) -> str:
    """Same, but keeping the fragment: "text/ch1.xhtml#part2"."""
    import urllib.parse

    raw, _, fragment = (href or "").partition("#")
    path = _zip_path(base, raw)
    return path + "#" + urllib.parse.unquote(fragment) if fragment else path


def _epub_dom(zf, member: str):
    """Parse one XHTML member, with HTML named entities resolved first.

    Books are full of &nbsp; and &mdash;, which are HTML entities that no
    XML parser is required to know: left alone they abort the parse of an
    otherwise perfectly good chapter.
    """
    import re
    from html.entities import html5
    from xml.etree import ElementTree as ET

    info = zf.getinfo(member)
    if info.file_size > OFFICE_MAX_MEMBER_BYTES:
        raise RuntimeError("%s is implausibly large" % member)
    with zf.open(member) as fh:
        text = fh.read(OFFICE_MAX_MEMBER_BYTES).decode(
            "utf-8", errors="replace"
        )

    def entity(match):
        name = match.group(1)
        if name in ("amp;", "lt;", "gt;", "quot;", "apos;"):
            return match.group(0)  # XML knows these five
        value = html5.get(name)
        return value if value is not None else ""

    text = re.sub(r"&([a-zA-Z][a-zA-Z0-9]{1,31};)", entity, text)
    # A DOCTYPE pointing at an external DTD is common and harmless, but ET
    # will not fetch it — and must not be asked to, in here.
    return ET.fromstring(text)


def _epub_chunks(zf, member: str, images: dict, wanted: set,
                 headings: dict) -> list:
    """[(anchor, html), ...] for one chapter.

    Normally one chunk per file, anchored on the file itself. A book that
    keeps several chapters in one XHTML document and points its table of
    contents at fragments inside it gets one chunk per referenced id, so
    those entries still land on the page they name rather than at the top of
    the file.
    """
    import posixpath

    root = _epub_dom(zf, member)
    body = next((n for n in root.iter() if _tag(n) == "body"), root)
    base = posixpath.dirname(member)
    chunks, buf, current = [], [], member

    def flush(anchor: str):
        nonlocal current
        chunks.append((current, "".join(buf)))
        buf.clear()
        current = anchor

    def walk(node):
        tag = _tag(node)
        if tag in _EPUB_SKIP:
            return
        ident = node.get("id")
        if ident:
            key = "%s#%s" % (member, ident)
            if key in wanted and buf:
                flush(key)
        if tag == "img" or tag == "image":
            _epub_image(zf, base, node, images, buf)
            return
        open_tag, close_tag = _EPUB_TAGS.get(tag, ("", ""))
        buf.append(open_tag)
        if node.text:
            buf.append(_escape(node.text))
        if tag in _HEADINGS and member not in headings:
            text = " ".join("".join(node.itertext()).split())
            if text:
                headings[member] = text
        for child in node:
            walk(child)
            if child.tail:
                buf.append(_escape(child.tail))
        buf.append(close_tag)

    walk(body)
    flush("")
    return chunks


def _epub_image(zf, base: str, node, images: dict, buf: list):
    """Embed a chapter image, bounded in count and size."""
    href = (
        node.get("src")
        or node.get("{http://www.w3.org/1999/xlink}href")
        or node.get("href")
    )
    member = _zip_path(base, href or "")
    if not member or len(images) >= EPUB_MAX_IMAGES:
        return
    if member not in images and not _stash_image(zf, member, images):
        return
    buf.append("<img src='%s'>" % member)


def markdown_html(fd: int, name: str, theme: str = DEFAULT_BOOK_THEME,
                  code_style: str = "native", *, notes=True, siblings=None) -> dict:
    """Render Markdown to self-contained HTML, for the WebEngine view.

    Returns {"html", "toc", "stats"} where toc is [{title, level, id}, ...].
    Runs in the jail so untrusted Markdown, HTML tags and Pygments regexes
    never touch the daemon.
    """
    import base64
    import html as _html
    import re
    import markdown
    from markdown.extensions.toc import TocExtension

    with _rewound(fd) as fh:
        data = fh.read(MARKDOWN_MAX_BYTES)
    text = data.decode("utf-8", errors="replace")
    if not text.strip():
        raise RuntimeError("empty document")

    base = text_stats(data, text)
    palette = book_theme(theme)

    if notes:
        from notes import Note
        if name.lower().endswith((".mmd", ".mermaid")):
            text = "```mermaid\n" + text + "\n```"
        note = Note(text, siblings or {})
        text = note.text

    # Python-Markdown requires a blank line before a list; GFM allows
    # starting a list immediately after a paragraph line.
    fixed_lines, fence, prev = [], None, ""
    for line in text.splitlines():
        s = line.lstrip()
        if fence is not None:
            fixed_lines.append(line)
            if s.startswith(fence):
                fence = None
            prev = line
            continue
        if s.startswith("```") or s.startswith("~~~"):
            fence = s[:3]
            fixed_lines.append(line)
            prev = line
            continue
        q_cur = re.match(r"^(\s*(?:>\s*)+)(.*)$", line)
        q_prev = re.match(r"^(\s*(?:>\s*)+)(.*)$", prev)
        cur_body = q_cur.group(2) if q_cur else line
        prev_body = q_prev.group(2) if q_prev else prev
        cur_prefix = q_cur.group(1) if q_cur else ""
        is_list = bool(re.match(r"^\s*(?:[-*+]|\d+[.)])\s+\S", cur_body))
        prev_s = prev_body.lstrip()
        prev_is_list = bool(re.match(r"^(?:[-*+]|\d+[.)])\s+", prev_s))
        same_quote = bool(q_cur) == bool(q_prev)
        if (is_list and same_quote and prev_body.strip() and not prev_is_list
                and not prev_s.startswith("#")):
            fixed_lines.append(cur_prefix.rstrip() if cur_prefix else "")
        fixed_lines.append(line)
        prev = line
    text_for_md = "\n".join(fixed_lines)

    md = markdown.Markdown(
        extensions=["fenced_code", "tables", "sane_lists", "footnotes",
                    TocExtension(permalink=False)],
    )
    if notes:
        note.register(md)
    body = md.convert(text_for_md)

    # Flatten nested toc_tokens into [{title, level, id}].
    toc = []

    def walk_toc(tokens):
        for tok in tokens:
            if len(toc) >= EPUB_MAX_TOC:
                return
            toc.append({
                "title": str(tok.get("name", ""))[:OUTLINE_MAX_TITLE],
                "level": max(0, min(int(tok.get("level", 1)) - 1, 5)),
                "id": str(tok.get("id", "")),
            })
            walk_toc(tok.get("children") or [])

    walk_toc(getattr(md, "toc_tokens", None) or [])

    # Strip active/unsafe elements while keeping safe layout HTML (img, p, details, kbd).
    body = re.sub(
        r"<(script|iframe|object|embed|style|meta|link)\b[^>]*>.*?</\1\s*>",
        "", body, flags=re.I | re.S,
    )
    body = re.sub(
        r"<(script|iframe|object|embed|style|meta|link)\b[^>]*/?>",
        "", body, flags=re.I,
    )
    body = re.sub(r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""",
                  "", body, flags=re.I)

    # Highlight fenced code blocks with Pygments and add a copy link.
    pyg_css = ""
    code_bg = _mix(palette["bg"], palette["muted"], 0.14).name()
    try:
        from pygments import highlight
        from pygments.formatters import HtmlFormatter
        from pygments.lexers import get_lexer_by_name
        from pygments.styles import get_style_by_name
        from pygments.util import ClassNotFound

        style_obj = get_style_by_name(code_style)
        if style_obj.background_color:
            code_bg = style_obj.background_color
        formatter = HtmlFormatter(nowrap=True, style=code_style)
        pyg_css = HtmlFormatter(style=code_style).get_style_defs(".highlight")
    except Exception:
        highlight = formatter = get_lexer_by_name = ClassNotFound = None

    def replace_code(match):
        lang = (match.group(1) or "").strip()
        raw_code = _html.unescape(match.group(2))
        if raw_code.endswith("\n"):
            raw_code = raw_code[:-1]
        b64 = base64.urlsafe_b64encode(raw_code.encode("utf-8")).decode("ascii")
        rendered = _html.escape(raw_code)
        if highlight is not None and lang:
            try:
                lexer = get_lexer_by_name(lang, stripall=False)
                rendered = highlight(raw_code, lexer, formatter)
            except ClassNotFound:
                pass
        if notes and lang.lower() == "mermaid":
            return note.placeholder("mermaid", raw_code, f'<pre>{_html.escape(raw_code)}</pre>')
        lang_html = f'<span class="code-lang">{_html.escape(lang)}</span>' if lang else "<span></span>"
        return (
            f'<div class="code-block">'
            f'<div class="code-head">{lang_html}'
            f'<a class="code-copy" href="quickview-copy:{b64}">Copy</a></div>'
            f'<pre class="highlight"><code>{rendered}</code></pre>'
            f'</div>'
        )

    body = re.sub(
        r'<pre><code(?:\s+class="language-([^"]*)")?>(.*?)</code></pre>',
        replace_code, body, flags=re.S,
    )

    # GitHub alerts: > [!NOTE], > [!TIP], > [!IMPORTANT], > [!WARNING], > [!CAUTION]
    alert_labels = {
        "NOTE": ("note", "Note"),
        "TIP": ("tip", "Tip"),
        "IMPORTANT": ("important", "Important"),
        "WARNING": ("warning", "Warning"),
        "CAUTION": ("caution", "Caution"),
    }

    def replace_alert(match):
        kind = match.group(1).upper()
        cls, label = alert_labels.get(kind, (kind.lower(), kind.title()))
        rest = match.group(2)
        return (
            f'<blockquote class="alert alert-{cls}">'
            f'<p class="alert-title">{label}</p>'
            f'<p>{rest}</p>'
        )

    body = re.sub(
        r'<blockquote>\s*<p>\[!([a-z][a-z0-9-]{0,31})\][+-]?\s*(?:<br\s*/?>)?\s*(.*?)</p>',
        replace_alert, body, flags=re.I | re.S,
    )

    # Task lists: <li>[ ] ... and <li>[x] ...
    body = re.sub(
        r'<li>\s*\[ \]\s*',
        '<li class="task"><input type="checkbox" disabled> ', body,
    )
    body = re.sub(
        r'<li>\s*\[[xX]\]\s*',
        '<li class="task"><input type="checkbox" checked disabled> ', body,
    )

    if notes:
        body = note.finish(body, palette)

    # Wrap tables for horizontal scroll on narrow panels.
    body = re.sub(r'<table>(.*?)</table>',
                  r'<div class="table-wrap"><table>\1</table></div>',
                  body, flags=re.S)

    border = _mix(palette["bg"], palette["muted"], 0.30).name()
    inline_bg = _mix(palette["bg"], palette["muted"], 0.18).name()
    row_alt = _mix(palette["bg"], palette["muted"], 0.08).name()
    accent = "#58a6ff" if QColor_lightness(palette["bg"]) < 128 else "#0969da"

    doc_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'">
<style>
:root {{ color-scheme: {"dark" if QColor_lightness(palette["bg"]) < 128 else "light"}; }}
* {{ box-sizing: border-box; }}
body {{
    margin: 0; padding: 28px 36px 40px 36px;
    background: {palette["bg"]}; color: {palette["fg"]};
    font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
    font-size: 15px; line-height: 1.62;
    word-wrap: break-word;
}}
.md-body {{ max-width: 860px; margin: 0 auto; }}
.note-embed {{ white-space: pre-wrap; display: block; padding: 12px; border-left: 3px solid {accent}; background: {row_alt}; }}
.wikilink {{ color: {accent}; }}
math[display="block"] {{ overflow-x: auto; padding: 0.5em; }}
h1, h2, h3, h4, h5, h6 {{
    color: {palette["head"]}; font-weight: 650; line-height: 1.28;
    margin: 1.4em 0 0.55em 0;
}}
h1 {{ font-size: 1.85em; padding-bottom: 0.25em; border-bottom: 1px solid {border}; margin-top: 0.2em; }}
h2 {{ font-size: 1.4em; padding-bottom: 0.2em; border-bottom: 1px solid {border}; }}
h3 {{ font-size: 1.18em; }}
p {{ margin: 0 0 0.9em 0; }}
a {{ color: {accent}; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
img {{ max-width: 100%; height: auto; border-radius: 6px; vertical-align: middle; }}
hr {{ border: none; border-top: 1px solid {border}; margin: 1.5em 0; }}
ul, ol {{ padding-left: 1.6em; margin: 0 0 0.9em 0; }}
li {{ margin: 0.22em 0; }}
li.task {{ list-style: none; margin-left: -1.3em; }}
li.task input {{ margin-right: 0.45em; vertical-align: middle; }}
code {{
    font-family: ui-monospace, "JetBrains Mono", monospace;
    font-size: 0.88em; background: {inline_bg};
    padding: 0.15em 0.4em; border-radius: 5px;
}}
.code-block {{
    background: {code_bg}; border: 1px solid {border};
    border-radius: 8px; margin: 1em 0; overflow: hidden;
}}
.code-head {{
    display: flex; justify-content: space-between; align-items: center;
    padding: 5px 12px; border-bottom: 1px solid {border};
    font-size: 11px; color: {palette["muted"]};
    background: rgba(128, 128, 128, 0.06);
}}
.code-lang {{ font-family: ui-monospace, monospace; text-transform: lowercase; }}
.code-copy {{
    color: {palette["muted"]}; border: 1px solid {border};
    border-radius: 5px; padding: 1px 8px; font-size: 11px;
    text-decoration: none;
}}
.code-copy:hover {{ color: {palette["head"]}; background: rgba(128,128,128,0.12); text-decoration: none; }}
.code-block pre {{
    margin: 0; padding: 12px 14px; overflow-x: auto;
    font-family: ui-monospace, "JetBrains Mono", monospace;
    font-size: 13px; line-height: 1.5; background: transparent;
}}
.code-block pre code {{ background: none; padding: 0; font-size: inherit; }}
blockquote {{
    margin: 1em 0; padding: 0.35em 1em;
    border-left: 3px solid {palette["muted"]}; color: {palette["muted"]};
}}
blockquote p:last-child {{ margin-bottom: 0; }}
blockquote.alert {{
    background: rgba(128, 128, 128, 0.06); border-radius: 0 6px 6px 0;
    padding: 0.65em 1em; color: {palette["fg"]};
}}
blockquote.alert .alert-title {{ font-weight: 650; margin-bottom: 0.35em; }}
blockquote.alert-note {{ border-left-color: #388bfd; }}
blockquote.alert-note .alert-title {{ color: #58a6ff; }}
blockquote.alert-tip {{ border-left-color: #3fb950; }}
blockquote.alert-tip .alert-title {{ color: #3fb950; }}
blockquote.alert-important {{ border-left-color: #a371f7; }}
blockquote.alert-important .alert-title {{ color: #bc8cff; }}
blockquote.alert-warning {{ border-left-color: #d29922; }}
blockquote.alert-warning .alert-title {{ color: #e3b341; }}
blockquote.alert-caution {{ border-left-color: #f85149; }}
blockquote.alert-caution .alert-title {{ color: #ff7b72; }}
.table-wrap {{ overflow-x: auto; margin: 1em 0; border: 1px solid {border}; border-radius: 8px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
th, td {{ padding: 8px 12px; border-bottom: 1px solid {border}; text-align: left; }}
th {{ font-weight: 600; color: {palette["head"]}; background: {row_alt}; }}
tr:last-child td {{ border-bottom: none; }}
tr:nth-child(even) td {{ background: {row_alt}; }}
kbd {{
    font-family: ui-monospace, monospace; font-size: 0.85em;
    padding: 2px 6px; border: 1px solid {border}; border-radius: 4px;
    background: {inline_bg};
}}
::-webkit-scrollbar {{ width: 8px; height: 8px; }}
::-webkit-scrollbar-track {{ background: transparent; }}
::-webkit-scrollbar-thumb {{ background: {palette["muted"]}; border-radius: 4px; }}
{pyg_css}
</style></head><body><div class="md-body">{body}</div></body></html>"""

    plain_words = len(re.sub(r"<[^>]+>", " ", body).split())
    stats = {
        "words": plain_words,
        "encoding": base["encoding"],
        "lines": base["lines"],
        "images": len(re.findall(r"!\[[^\]]*\]\(", text))
        + len(re.findall(r"<img\b", text, re.I)),
        "links": len(re.findall(r"(?<!!)\[[^\]]+\]\(", text)),
        "code_blocks": text.count("```") // 2 + text.count("~~~") // 2,
    }
    result = {"html": doc_html, "toc": toc, "stats": stats}
    if notes:
        result["notes"] = note.info
    return result


def QColor_lightness(hex_colour: str) -> int:
    from PySide6.QtGui import QColor
    return QColor(hex_colour).lightness()


# ---------------------------------------------------------------- markdown
# Qt parses Markdown itself (md4c, behind QTextDocument.setMarkdown), so a
# rendered preview needs no library and no HTML engine — but the parse is a
# parse, and it happens in here rather than in the daemon like every other
# one. What comes back is page images, so Markdown scrolls, caches and
# streams exactly like a PDF.
MARKDOWN_MAX_BYTES = 2 * 1024 * 1024


def markdown_pages(fd: int, name: str, page_w: int, max_pages: int,
                   start: int = 0, theme: str = DEFAULT_BOOK_THEME,
                   scale: float = 1.0, code_style: str = "one-dark"):
    """Yield (info, png_bytes) for a Markdown file, as one continuous strip.

    The document is laid out unpaginated and cut into tiles that butt up
    against each other, so the daemon's page column shows it as a single
    scroll rather than a stack of sheets. Only the last tile is shorter.

    info is {"count", "chapters"} and is the same dict on every tile, like
    the EPUB path: the headings are a property of the layout that produced
    the tiles, so the sidebar can be built from the first frame.
    """
    from PySide6.QtGui import QTextDocument

    import json
    import re

    with _rewound(fd) as fh:
        data = fh.read(MARKDOWN_MAX_BYTES)
    text = data.decode("utf-8", errors="replace")
    if not text.strip():
        raise RuntimeError("empty document")
    base = text_stats(data, text)

    page_h = int(page_w * PAGE_RATIO)
    palette = book_theme(theme)
    doc = QTextDocument()
    doc.setDocumentMargin(page_w * 0.06)
    font = doc.defaultFont()
    font.setPointSize(11)
    doc.setDefaultFont(font)
    # The GitHub dialect is the one people actually write: tables, task
    # lists, strikethrough, fenced code.
    doc.setMarkdown(
        _strip_markdown_html(text),
        QTextDocument.MarkdownFeature.MarkdownDialectGitHub,
    )
    words = len(doc.toPlainText().split())
    stats = {
        "words": words, "encoding": base["encoding"],
        "lines": base["lines"],
        "images": len(re.findall(r"!\[[^\]]*\]\(", text))
        + len(re.findall(r"<img\b", text, re.I)),
        "links": len(re.findall(r"(?<!!)\[[^\]]+\]\(", text)),
        "code_blocks": text.count("```") // 2 + text.count("~~~") // 2,
    }
    _theme_markdown(doc, palette)
    _highlight_markdown_code(doc, code_style)
    _label_markdown_images(doc, palette)
    # setTextWidth, not setPageSize: no page breaks, so nothing is pushed
    # down to avoid straddling a boundary and the tiles join seamlessly.
    doc.setTextWidth(page_w)
    total_h = max(int(doc.size().height() + 0.999), 1)
    count = min(-(-total_h // page_h), max_pages)
    info = {"count": count, "chapters": _markdown_headings(doc, page_h, count)}
    last_h = min(total_h - (count - 1) * page_h, page_h)
    for _n, png in _document_pages(doc, page_w, page_h, count, start,
                                   palette["bg"], scale, last_h=last_h,
                                   page_count=count,
                                   chunks={"QuickView:Stats": json.dumps(stats)}):
        yield info, png


def _highlight_markdown_code(doc, style_name: str):
    """Syntax-colour fenced code blocks with the configured Pygments style.

    Qt imports each line of a fence as its own block, tagged with the
    fence's language. Consecutive tagged lines are joined back into one
    snippet so the lexer sees multi-line constructs (strings, comments),
    and the colours are mapped back onto the blocks they came from. The
    block background is the style's own, so a dark style stays readable
    on a light page and the other way round.
    """
    from PySide6.QtGui import (
        QColor, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat,
    )

    try:
        from pygments import lex
        from pygments.lexers import get_lexer_by_name
        from pygments.styles import get_style_by_name
        from pygments.util import ClassNotFound
    except ImportError:
        return
    try:
        style = get_style_by_name(style_name)
    except ClassNotFound:
        return
    bg = QColor(style.background_color or "#202020")
    default = style.style_for_token(_pygments_text_token()).get("color")
    fg = QColor("#" + default) if default else (
        QColor("#f0f0f0") if bg.lightness() < 128 else QColor("#202020")
    )

    groups, run, lang = [], [], None
    block = doc.begin()
    while block.isValid():
        fmt = block.blockFormat()
        is_code = fmt.nonBreakableLines() or fmt.hasProperty(
            QTextFormat.Property.BlockCodeFence
        )
        this_lang = fmt.property(QTextFormat.Property.BlockCodeLanguage) or ""
        if is_code and run and this_lang == lang:
            run.append(block)
        else:
            if run:
                groups.append((lang, run))
            run, lang = ([block], this_lang) if is_code else ([], None)
        block = block.next()
    if run:
        groups.append((lang, run))

    colour_of = {}
    for lang, blocks in groups:
        starts = [b.position() for b in blocks]
        for b in blocks:
            # setCharFormat per fragment rather than a merge: a merge cannot
            # remove the inline-code background _theme_markdown put there.
            for fragment in _fragments(b):
                span = QTextCursor(doc)
                span.setPosition(fragment.position())
                span.setPosition(fragment.position() + fragment.length(),
                                 QTextCursor.MoveMode.KeepAnchor)
                plain = QTextCharFormat(fragment.charFormat())
                plain.clearBackground()
                plain.setForeground(fg)
                span.setCharFormat(plain)
            bf = QTextBlockFormat(b.blockFormat())
            bf.setBackground(bg)
            bf.setLeftMargin(0)
            bf.setRightMargin(0)
            # Space around each snippet only: two fences in a row would
            # otherwise read as one block in two languages.
            bf.setTopMargin(8 if b is blocks[0] else 0)
            bf.setBottomMargin(8 if b is blocks[-1] else 0)
            QTextCursor(b).setBlockFormat(bf)
        if not lang:
            continue
        try:
            lexer = get_lexer_by_name(lang, ensurenl=False, stripnl=False)
        except ClassNotFound:
            continue
        text = "\n".join(b.text() for b in blocks)
        pos = 0
        cursor = QTextCursor(doc)
        for ttype, value in lex(text, lexer):
            length = len(value)
            spec = colour_of.get(ttype)
            if spec is None:
                s = style.style_for_token(ttype)
                spec = colour_of[ttype] = (s.get("color"), s.get("bold"),
                                           s.get("italic"))
            colour, bold, italic = spec
            if (colour or bold or italic) and value.strip():
                # Map the snippet offset back to the document, one line
                # (block) at a time: a token may span several lines.
                offset = pos
                for part in value.split("\n"):
                    if part:
                        line_no = text.count("\n", 0, offset)
                        col = offset - (text.rfind("\n", 0, offset) + 1)
                        doc_pos = starts[line_no] + col
                        cursor.setPosition(doc_pos)
                        cursor.setPosition(doc_pos + len(part),
                                           QTextCursor.MoveMode.KeepAnchor)
                        cf = QTextCharFormat()
                        if colour:
                            cf.setForeground(QColor("#" + colour))
                        if bold:
                            cf.setFontWeight(700)
                        if italic:
                            cf.setFontItalic(True)
                        cursor.mergeCharFormat(cf)
                    offset += len(part) + 1
            pos += length


def _pygments_text_token():
    from pygments.token import Token
    return Token.Text


def _markdown_headings(doc, page_h: int, count: int) -> list:
    """The document's headings as sidebar entries, with page numbers.

    A Markdown file has no table of contents of its own — its headings are
    the table of contents, which is what every reader that shows one does
    with them. Levels come straight from the hashes, so ## sits under #.
    """
    layout = doc.documentLayout()
    out = []
    block = doc.begin()
    while block.isValid() and len(out) < EPUB_MAX_TOC:
        level = block.blockFormat().headingLevel()
        title = " ".join(block.text().split())
        if level and title:
            top = layout.blockBoundingRect(block).top()
            page = int(top // page_h)
            if 0 <= page < count:
                out.append({
                    "title": title[:OUTLINE_MAX_TITLE],
                    "level": min(level - 1, 5),  # "#" is the top level
                    "page": page,
                    # Where on the page, not just which page: a page is
                    # taller than the window, so a heading halfway down one
                    # must scroll halfway down it.
                    "y": int(top - page * page_h),
                })
        block = block.next()
    return out


def _strip_markdown_html(text: str) -> str:
    """Remove raw HTML tags, outside code, before Qt parses the document.

    Qt hands an HTML block to its own rich-text importer mid-parse, and an
    unbalanced one — a `<p align="center">` wrapping two `<img>` tags is the
    canonical README opening — swallows the rest of the file: this project's
    own README imported as 2,420 characters of the 22,222 it has, with every
    paragraph after the block silently gone. Dropping the tags costs the
    badges and centred images (which could not be loaded in here anyway,
    see _label_markdown_images) and keeps the document.

    Fenced blocks and inline code are left alone: a README that documents
    HTML should still show it.
    """
    import re

    tag = re.compile(r"<[^>\n]{0,300}>")
    out, fence = [], None
    for line in text.splitlines():
        stripped = line.lstrip()
        if fence is not None:
            out.append(line)
            if stripped.startswith(fence):
                fence = None
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[:3]
            out.append(line)
            continue
        # Odd-numbered segments are inside `backticks` and keep their text.
        parts = line.split("`")
        out.append("`".join(
            part if index % 2 else tag.sub("", part)
            for index, part in enumerate(parts)
        ))
    return "\n".join(out)


def _theme_markdown(doc, palette: dict):
    """Recolour a parsed Markdown document to the page palette.

    setMarkdown builds the document directly rather than through the CSS
    engine, so a default style sheet does not reach it — the colours have to
    be merged onto the text afterwards. Without this the document renders in
    whatever the worker's Qt palette happens to be, which on a dark page is
    black text on a dark background.
    """
    from PySide6.QtGui import (
        QColor, QTextBlockFormat, QTextCharFormat, QTextCursor,
        QTextFrameFormat, QTextLength,
    )

    body = QTextCharFormat()
    body.setForeground(QColor(palette["fg"]))
    everything = QTextCursor(doc)
    everything.select(QTextCursor.SelectionType.Document)
    everything.mergeCharFormat(body)

    code_bg = _mix(palette["bg"], palette["muted"], 0.18)
    block = doc.begin()
    while block.isValid():
        fmt = block.blockFormat()
        whole = QTextCursor(block)
        whole.select(QTextCursor.SelectionType.BlockUnderCursor)
        if fmt.nonBreakableLines():
            # Fenced code is imported as unbreakable lines, which a page
            # cannot scroll sideways to show: a long line is simply cut off
            # at the margin. Wrapping it reads slightly wrong; losing half
            # of it reads as a bug.
            wrapped = QTextBlockFormat(fmt)
            wrapped.setNonBreakableLines(False)
            QTextCursor(block).setBlockFormat(wrapped)
        if fmt.headingLevel():
            heading = QTextCharFormat()
            heading.setForeground(QColor(palette["head"]))
            whole.mergeCharFormat(heading)
        elif fmt.leftMargin() > 0 and block.textList() is None:
            # An indented block that is not a list item is a blockquote —
            # the importer marks it with a margin and nothing else.
            quote = QTextCharFormat()
            quote.setForeground(QColor(palette["muted"]))
            quote.setFontItalic(True)
            whole.mergeCharFormat(quote)
        for fragment in _fragments(block):
            char = fragment.charFormat()
            span = QTextCursor(doc)
            span.setPosition(fragment.position())
            span.setPosition(
                fragment.position() + fragment.length(),
                QTextCursor.MoveMode.KeepAnchor,
            )
            if char.isAnchor():
                # Links keep their underline but take the page's accent:
                # Qt's default blue is unreadable on half of these palettes.
                link = QTextCharFormat()
                link.setForeground(QColor(palette["head"]))
                link.setFontUnderline(True)
                span.mergeCharFormat(link)
            elif char.fontFixedPitch():
                code = QTextCharFormat()
                code.setBackground(code_bg)
                span.mergeCharFormat(code)
        block = block.next()

    # Markdown tables arrive with no width of their own and collapse to
    # whatever their content forces, which is unreadable at any page size.
    for frame in doc.rootFrame().childFrames():
        if not hasattr(frame, "columns"):
            continue  # not a table
        table = frame.format().toTableFormat()
        table.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
        table.setCellPadding(6)
        table.setCellSpacing(0)
        table.setBorder(1)
        table.setBorderBrush(QColor(palette["muted"]))
        table.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
        frame.setFormat(table)


def _label_markdown_images(doc, palette: dict):
    """Replace every image with a note naming it.

    A Markdown file's images sit next to it on disk, and the jail has no
    disk — the file arrives as a descriptor and nothing else. Qt would
    resolve those relative paths against the worker's working directory,
    which means an image loads only when the document happens to live
    inside this application's own folder: right for the project's README,
    wrong for every file a person actually previews. Naming the image is
    the honest version of that, and it is the same everywhere.

    Applied after the recolouring above, whose select-all would otherwise
    take the colour back off these labels.
    """
    from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor

    found = []
    block = doc.begin()
    while block.isValid():
        for fragment in _fragments(block):
            if fragment.charFormat().isImageFormat():
                name = fragment.charFormat().toImageFormat().name() or ""
                found.append((fragment.position(), fragment.length(), name))
        block = block.next()

    label = QTextCharFormat()
    label.setForeground(QColor(palette["muted"]))
    label.setFontItalic(True)
    # Back to front: every replacement moves the positions after it.
    for position, length, name in reversed(found):
        cursor = QTextCursor(doc)
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(
            "[image: %s]" % (name.rsplit("/", 1)[-1] or "unnamed"), label
        )


def _fragments(block) -> list:
    """The text fragments of one block, as a list (the iterator is a C++
    one and does not survive the formatting done to what it points at)."""
    out = []
    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        if fragment.isValid():
            out.append(fragment)
        it += 1
    return out


def _mix(base: str, other: str, ratio: float):
    """base blended ratio-of-the-way towards other."""
    from PySide6.QtGui import QColor

    first, second = QColor(base), QColor(other)
    return QColor(
        round(first.red() * (1 - ratio) + second.red() * ratio),
        round(first.green() * (1 - ratio) + second.green() * ratio),
        round(first.blue() * (1 - ratio) + second.blue() * ratio),
    )
